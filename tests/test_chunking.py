"""Chunk offsets must map back to the exact source text."""
import json

import pytest

from app import config
from app.ingest import (Block, assemble, chunk_blocks, join_lines, load_docx, load_file, load_markdown, load_pdf,
                        split_sentences)

DOCS = config.DOCS_DIR


def _check_offsets(text, chunks):
    assert chunks, "no chunks produced"
    for c in chunks:
        assert text[c["char_start"]:c["char_end"]] == c["text"]
        assert c["index_text"].endswith(c["text"])
        prev_end = c["char_start"]
        for s, e in c["sentences"]:
            assert c["char_start"] <= s < e <= c["char_end"]
            assert s >= prev_end or s == c["char_start"]
            assert text[s:e].strip() == text[s:e]  # sentence spans are trimmed
            prev_end = e
    # consecutive chunks overlap by at most one sentence
    for a, b in zip(chunks, chunks[1:]):
        shared = set(map(tuple, a["sentences"])) & set(map(tuple, b["sentences"]))
        assert len(shared) <= 1


@pytest.mark.parametrize("name", ["aurora9.pdf", "meridian.pdf", "helix7.pdf"])
def test_pdf_chunk_offsets_exact(name):
    loaded = load_pdf(DOCS / name)
    text, pages = assemble(loaded.blocks)
    chunks = chunk_blocks("t", loaded.title, text, loaded.blocks)
    _check_offsets(text, chunks)
    # pages cover the text and every chunk has a page number
    assert pages[0]["page"] == 1
    assert all(c["page"] is not None and c["page_end"] >= c["page"] for c in chunks)
    # chunk sizes ~150-220 words (sections can end a chunk early; one long sentence can overflow slightly)
    sizes = [c["n_words"] for c in chunks[:-1]]
    assert max(sizes) <= config.CHUNK_MAX_WORDS + 60
    assert sum(sizes) / len(sizes) >= 120
    # heading path ("contextual chunk header") starts with the document title
    assert all(c["heading_path"][0] == loaded.title for c in chunks)
    assert all(c["index_text"].startswith(loaded.title) for c in chunks)


def test_pdf_text_has_no_ligatures_and_keeps_codes():
    loaded = load_pdf(DOCS / "aurora9.pdf")
    text, _ = assemble(loaded.blocks)
    assert "ﬁ" not in text and "ﬂ" not in text
    assert "Valve LS-204 must never be closed while FSP-1 is operating above 10 percent output." in text


def test_markdown_offsets_and_headings(tmp_path):
    md = tmp_path / "doc.md"
    md.write_text("# My Title\n\n## 1. Intro\n\nFirst sentence here. Second one, e.g. with an abbreviation. "
                  "Pressure is 70.3 kPa.\n\n### 1.1 Detail\n\n- bullet one is here.\n- bullet two.\n\n"
                  + "Long paragraph sentence number filler words go here. " * 40 + "\n", encoding="utf-8")
    loaded = load_markdown(md)
    assert loaded.title == "My Title"
    text, _ = assemble(loaded.blocks)
    chunks = chunk_blocks("d", loaded.title, text, loaded.blocks)
    _check_offsets(text, chunks)
    assert chunks[0]["heading_path"][:2] == ["My Title", "1. Intro"]
    assert len(chunks) >= 2


def test_docx_and_txt(tmp_path):
    import docx

    d = docx.Document()
    d.add_heading("Docx Title", level=0)
    d.add_heading("Section A", level=1)
    d.add_paragraph("Valve LS-204 is checked weekly. The second sentence follows.")
    p = tmp_path / "x.docx"
    d.save(p)
    loaded = load_docx(p)
    text, _ = assemble(loaded.blocks)
    chunks = chunk_blocks("x", "Docx Title", text, loaded.blocks)
    _check_offsets(text, chunks)
    assert chunks[0]["heading_path"] == ["Docx Title", "Section A"]

    t = tmp_path / "y.txt"
    t.write_text("Para one. Still para one.\n\nPara two is here.", encoding="utf-8")
    loaded = load_file(t)
    text, _ = assemble(loaded.blocks)
    _check_offsets(text, chunk_blocks("y", "y", text, loaded.blocks))


def test_join_lines_keeps_wrapped_codes():
    assert join_lines(["Valve LS-", "204 must stay open"]) == "Valve LS-204 must stay open"
    assert join_lines(["one line", "next line"]) == "one line next line"


def test_sentence_split():
    t = "Pressure is 70.3 kPa. Use e.g. a wrench. Open 8 a.m. to 8 p.m. daily. Done!"
    spans = [t[s:e] for s, e in split_sentences(t)]
    assert spans == ["Pressure is 70.3 kPa.", "Use e.g. a wrench.", "Open 8 a.m. to 8 p.m. daily.", "Done!"]


def test_heading_blocks_do_not_become_chunks_alone():
    blocks = [Block("Title", "heading", 1), Block("Sec", "heading", 2), Block("Body text here.")]
    text, _ = assemble(blocks)
    chunks = chunk_blocks("z", "Title", text, blocks)
    assert len(chunks) == 1 and chunks[0]["text"].endswith("Body text here.")


def test_figures_extracted_with_caption_ids():
    loaded = load_pdf(DOCS / "aurora9.pdf")
    nums = sorted(i.fig_num for i in loaded.images)
    assert nums == [1, 2, 3, 4]
    assert all(i.width >= 100 and i.height >= 100 for i in loaded.images)


def test_scanned_pdf_detected():
    loaded = load_pdf(DOCS / "kestrel_scan.pdf")
    assert not loaded.blocks and len(loaded.scanned) == 1


def test_stored_records_offsets():
    recs = list(config.DOC_STORE.glob("*.json"))
    if not recs:
        pytest.skip("no ingested documents yet")
    for p in recs:
        r = json.loads(p.read_text(encoding="utf-8"))
        text_chunks = [c for c in r["chunks"] if c["type"] != "figure"]
        for c in text_chunks:
            assert r["text"][c["char_start"]:c["char_end"]] == c["text"]
