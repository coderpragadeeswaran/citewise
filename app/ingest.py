"""Multimodal ingestion: PDF / DOCX / MD / TXT -> blocks -> sentence-aware chunks (+ figure & OCR chunks).

Usage (PowerShell):
    python -m app.ingest                 # ingest every file in data/docs (vision if a Gemini key is set)
    python -m app.ingest path\\to\\file.pdf
    python -m app.ingest --no-vision     # text only; figures/scanned pages marked "pending vision"
    python -m app.ingest --vision        # process pending figures + scanned pages of already-ingested docs
    python -m app.ingest --force         # re-ingest even if the file is unchanged
    python -m app.ingest --cards         # make missing document cards (summary/topics/starter questions)

Each document is stored as data/cache/docs/<doc_id>.json with:
    text   - the full document text (all offsets point into this string)
    pages  - [{page, start, end}]
    chunks - text/ocr chunks (char_start/char_end into text, per-sentence offsets) and figure chunks
    figures, scanned_pages - with vision status ("done" | "pending_vision")
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import config

# ============================================================================ data model


@dataclass
class Block:
    text: str
    kind: str = "para"            # heading | para | caption
    level: int = 0                # heading level (1 = title)
    page: int | None = None
    page_end: int | None = None
    source: str = "text"          # text | ocr
    start: int = 0                # offsets into the document text (filled by assemble)
    end: int = 0


@dataclass
class RawImage:
    data: bytes
    ext: str
    width: int
    height: int
    page: int | None
    caption: str = ""
    fig_num: int | None = None


@dataclass
class ScannedPage:
    page: int
    png: bytes


@dataclass
class Loaded:
    title: str
    blocks: list[Block] = field(default_factory=list)
    images: list[RawImage] = field(default_factory=list)
    scanned: list[ScannedPage] = field(default_factory=list)


# ============================================================================ Gemini schemas


class FigureCard(BaseModel):
    figure_type: Literal["chart", "diagram", "table", "photo", "other"]
    title: str
    caption: str               # detailed description of what the figure shows
    text_labels: list[str]     # ALL readable text / labels in the image
    data_points: list[str]     # every extracted value as a short self-contained sentence/phrase


class OcrBlock(BaseModel):
    kind: Literal["heading", "paragraph", "list_item"]
    level: int                 # heading level 1-3 (0 for non-headings)
    text: str


class FigureCardItem(FigureCard):
    image_number: int          # 1-based position of the image in the request


class FigureBatch(BaseModel):
    figures: list[FigureCardItem]


class OcrPageItem(BaseModel):
    image_number: int
    blocks: list[OcrBlock]


class OcrBatch(BaseModel):
    pages: list[OcrPageItem]


FIGURE_BATCH_PROMPT = """You are indexing {n} figure image(s) from the document "{title}" so they can be found by search
and cited. The images are labeled Image 1..{n} in order. Printed captions found next to each image:
{captions}

Return JSON with one entry in "figures" per image (image_number = its label number), each a figure card:
- figure_type: chart, diagram, table, photo or other
- title: the figure's own title text if visible, else a short title
- caption: a detailed, specific description of what the figure shows (2-5 sentences)
- text_labels: EVERY piece of readable text in the image (titles, axis labels, tick labels, legend, box text,
  cell text, annotations), verbatim
- data_points: every value the figure communicates, each as a short self-contained phrase with units, e.g.
  "Unit B output: 12.5 liters per hour", "dashed threshold line at 80 percent", "step 2 -> step 3 if check passes".
  For tables, one entry per row with all its cells. For flowcharts/diagrams, one entry per box and per arrow/condition.
Be exact with numbers; never invent values that are not visible."""

OCR_BATCH_PROMPT = """These {n} image(s) are scanned pages of the document "{title}" ({labels}).
Transcribe ALL text on each page exactly as printed, in reading order. Do not summarize or correct wording.
Return JSON with one entry in "pages" per image (image_number = its label number) containing blocks:
each heading as kind="heading" with level (1 = document title, 2 = section, 3 = subsection), each paragraph as
kind="paragraph" (level 0), each bullet as kind="list_item" (level 0). Join lines of the same paragraph with
single spaces."""


# ============================================================================ helpers


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def doc_id_for(path: Path) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", path.stem).strip("_").lower()


def join_lines(lines: list[str]) -> str:
    """Join PDF lines of one paragraph. A line ending in a hyphen after an alnum char is joined without a
    space (keeps codes like LS-204 intact when wrapped); otherwise lines are joined with one space."""
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if not out:
            out = ln
        elif out.endswith("-") and len(out) > 1 and out[-2].isalnum():
            out += ln
        else:
            out += " " + ln
    return re.sub(r"[ \t]+", " ", unicodedata.normalize("NFKC", out))


FIG_RE = re.compile(r"^\s*(?:Figure|Fig\.)\s*(\d+)", re.I)

# ============================================================================ loaders


def load_pdf(path: Path) -> Loaded:
    import pymupdf

    doc = pymupdf.open(path)
    title = (doc.metadata or {}).get("title") or path.stem

    # pass 1: font-size statistics -> body size and heading sizes
    size_chars: dict[float, int] = {}
    page_dicts = []
    for page in doc:
        d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_LIGATURES)
        page_dicts.append(d)
        for b in d["blocks"]:
            if b.get("type") != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    s = round(sp["size"], 1)
                    size_chars[s] = size_chars.get(s, 0) + len(sp["text"].strip())
    body = max(size_chars, key=size_chars.get) if size_chars else 10.0
    heading_sizes = sorted({s for s in size_chars if s > body * 1.1}, reverse=True)
    level_of = {s: i + 1 for i, s in enumerate(heading_sizes[:3])}

    out = Loaded(title=title)
    for pno, (page, d) in enumerate(zip(doc, page_dicts), start=1):
        text_chars = len(page.get_text().strip())
        if text_chars < config.SCANNED_PAGE_MAX_CHARS:
            if page.get_images() or text_chars == 0:
                pix = page.get_pixmap(dpi=200)
                out.scanned.append(ScannedPage(page=pno, png=pix.tobytes("png")))
            continue

        text_blocks = []
        for b in d["blocks"]:
            if b.get("type") != 0:
                continue
            lines = ["".join(sp["text"] for sp in ln["spans"]) for ln in b["lines"]]
            txt = join_lines(lines)
            if not txt:
                continue
            sizes = [round(sp["size"], 1) for ln in b["lines"] for sp in ln["spans"] if sp["text"].strip()]
            size = max(set(sizes), key=sizes.count) if sizes else body
            text_blocks.append((b["bbox"], txt, size))
            if size in level_of and len(txt) < 200:
                blk = Block(txt, "heading", level_of[size], pno, pno)
            elif FIG_RE.match(txt):
                blk = Block(txt, "caption", 0, pno, pno)
            else:
                blk = Block(txt, "para", 0, pno, pno)
            # merge a paragraph that continues across a page break
            prev = out.blocks[-1] if out.blocks else None
            if (blk.kind == "para" and prev is not None and prev.kind == "para" and prev.page_end == pno - 1
                    and not re.search(r"[.!?:;\"')]$", prev.text) and txt[:1].islower()):
                prev.text = prev.text + " " + txt
                prev.page_end = pno
            else:
                out.blocks.append(blk)

        # embedded images + their captions (first "Figure N" text block just below the image)
        for img in page.get_images(full=True):
            xref = img[0]
            try:
                info = doc.extract_image(xref)
            except Exception:
                continue
            w, h = info.get("width", 0), info.get("height", 0)
            if w < config.MIN_IMAGE_PX or h < config.MIN_IMAGE_PX:
                continue  # tiny / decorative
            caption, num = "", None
            rects = page.get_image_rects(xref)
            if rects:
                r = rects[0]
                below = sorted([(bb[1], t) for bb, t, _ in text_blocks if bb[1] >= r.y1 - 3 and bb[1] - r.y1 < 80],
                               key=lambda x: x[0])
                for _, t in below:
                    m = FIG_RE.match(t)
                    if m:
                        caption, num = t, int(m.group(1))
                        break
            out.images.append(RawImage(info["image"], info.get("ext", "png"), w, h, pno, caption, num))
    doc.close()
    return out


def load_docx(path: Path) -> Loaded:
    import docx

    d = docx.Document(str(path))
    title = d.core_properties.title or path.stem
    out = Loaded(title=title)
    for p in d.paragraphs:
        txt = re.sub(r"\s+", " ", p.text).strip()
        if not txt:
            continue
        style = (p.style.name if p.style is not None else "") or ""
        m = re.match(r"Heading\s*(\d)", style)
        if style == "Title":
            out.blocks.append(Block(txt, "heading", 1))
        elif m:
            out.blocks.append(Block(txt, "heading", min(3, int(m.group(1)) + 1)))
        elif FIG_RE.match(txt):
            out.blocks.append(Block(txt, "caption"))
        else:
            out.blocks.append(Block(txt, "para"))
    captions = [b.text for b in out.blocks if b.kind == "caption"]
    k = 0
    for rel in d.part.rels.values():
        if "image" not in rel.reltype:
            continue
        blob = rel.target_part.blob
        w, h = _png_jpeg_size(blob)
        if w and (w < config.MIN_IMAGE_PX or h < config.MIN_IMAGE_PX):
            continue
        cap = captions[k] if k < len(captions) else ""
        m = FIG_RE.match(cap)
        ext = Path(rel.target_ref).suffix.lstrip(".") or "png"
        out.images.append(RawImage(blob, ext, w or 0, h or 0, None, cap, int(m.group(1)) if m else None))
        k += 1
    return out


def _png_jpeg_size(b: bytes) -> tuple[int, int]:
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    if b[:2] == b"\xff\xd8":
        i = 2
        while i < len(b) - 9:
            if b[i] != 0xFF:
                i += 1
                continue
            marker = b[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
            i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
    return 0, 0


IMG_MD_RE = re.compile(r"^!\[(?P<alt>[^\]]*)\]\((?P<src>[^)]+)\)\s*$")


def load_markdown(path: Path, plain: bool = False) -> Loaded:
    raw = path.read_text(encoding="utf-8", errors="replace")
    out = Loaded(title=path.stem)
    para: list[str] = []

    def flush():
        if para:
            txt = " ".join(para).strip()
            out.blocks.append(Block(txt, "caption" if FIG_RE.match(txt) else "para"))
            para.clear()

    for line in raw.splitlines():
        s = line.strip()
        if not s:
            flush()
            continue
        if plain:
            para.append(s)
            continue
        m = IMG_MD_RE.match(s)
        if m:
            flush()
            src = (path.parent / m["src"]).resolve()
            if src.exists():
                data = src.read_bytes()
                w, h = _png_jpeg_size(data)
                if not w or (w >= config.MIN_IMAGE_PX and h >= config.MIN_IMAGE_PX):
                    fm = FIG_RE.match(m["alt"])
                    out.images.append(RawImage(data, src.suffix.lstrip("."), w, h, None, m["alt"],
                                               int(fm.group(1)) if fm else None))
            if m["alt"]:
                out.blocks.append(Block(m["alt"], "caption"))
            continue
        hm = re.match(r"^(#{1,6})\s+(.*)$", s)
        if hm:
            flush()
            out.blocks.append(Block(hm.group(2).strip(), "heading", min(3, len(hm.group(1)))))
            continue
        if re.match(r"^[-*+]\s+", s) or re.match(r"^\d+[.)]\s+", s):
            flush()
            out.blocks.append(Block(re.sub(r"^[-*+]\s+", "", s), "para"))
            continue
        para.append(s)
    flush()
    h1 = next((b for b in out.blocks if b.kind == "heading" and b.level == 1), None)
    if h1:
        out.title = h1.text
    return out


def load_file(path: Path) -> Loaded:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return load_pdf(path)
    if ext == ".docx":
        return load_docx(path)
    if ext == ".md":
        return load_markdown(path)
    if ext == ".txt":
        return load_markdown(path, plain=True)
    raise ValueError(f"Unsupported file type: {path}")


# ============================================================================ sentences & chunks

ABBREV = {"e.g.", "i.e.", "dr.", "no.", "vs.", "approx.", "a.m.", "p.m.", "st.", "mr.", "ms.", "mrs.", "etc.",
          "fig.", "inc.", "ltd.", "co.", "u.s.", "jr.", "sr."}
SENT_END = re.compile(r"[.!?]+[\"')\]]*\s+")


def split_sentences(text: str) -> list[tuple[int, int]]:
    """Return (start, end) spans of sentences inside text (end exclusive, trailing whitespace excluded)."""
    spans, start = [], 0
    for m in SENT_END.finditer(text):
        nxt = text[m.end():m.end() + 1]
        if not nxt or not (nxt.isupper() or nxt.isdigit() or nxt in "\"'(["):
            continue
        prev_word = text[:m.start() + 1].split()[-1].lower() if text[:m.start() + 1].split() else ""
        if prev_word in ABBREV:
            continue
        end = m.end()
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start:
            spans.append((start, end))
        start = m.end()
    end = len(text.rstrip())
    if end > start:
        spans.append((start, end))
    return spans


def assemble(blocks: list[Block]) -> tuple[str, list[dict]]:
    """Concatenate blocks into the document text (blocks separated by a blank line); fill offsets."""
    parts, pos, pages = [], 0, {}
    for i, b in enumerate(blocks):
        if i:
            parts.append("\n\n")
            pos += 2
        b.start, b.end = pos, pos + len(b.text)
        parts.append(b.text)
        pos = b.end
        if b.page is not None:
            for p in range(b.page, (b.page_end or b.page) + 1):
                rng = pages.setdefault(p, [b.start, b.end])
                rng[0], rng[1] = min(rng[0], b.start), max(rng[1], b.end)
    page_list = [{"page": p, "start": s, "end": e} for p, (s, e) in sorted(pages.items())]
    return "".join(parts), page_list


def _words(s: str) -> int:
    return len(s.split())


def chunk_blocks(doc_id: str, title: str, text: str, blocks: list[Block]) -> list[dict]:
    """Sentence-aware chunks of ~150-220 words with 1-sentence overlap and a contextual heading header."""
    sents = []  # each: dict(start, end, words, block, heading)
    path: list[tuple[int, str]] = []  # (level, text)
    for bi, b in enumerate(blocks):
        if b.kind == "heading":
            path = [p for p in path if p[0] < b.level] + [(b.level, b.text)]
            sents.append({"start": b.start, "end": b.end, "words": _words(b.text), "block": bi,
                          "heading": True, "path": [t for _, t in path]})
            continue
        for s, e in split_sentences(b.text):
            sents.append({"start": b.start + s, "end": b.start + e, "words": _words(b.text[s:e]), "block": bi,
                          "heading": False, "path": [t for _, t in path]})

    chunks: list[dict] = []
    cur: list[dict] = []

    def flush():
        body = [s for s in cur if not s["heading"]]
        if not body:
            return
        first, last = cur[0], cur[-1]
        b0, b1 = blocks[first["block"]], blocks[last["block"]]
        # path = headings in force at the first body sentence (leading heading lines belong to it)
        hp = list(body[0]["path"])
        if not hp or hp[0] != title:
            hp = [title] + [h for h in hp if h != title]
        raw = text[first["start"]:last["end"]]
        after = cur[cur.index(body[0]):]
        inner = [text[s["start"]:s["end"]] for s in after if s["heading"]]
        header = " > ".join(hp) + (" | also: " + "; ".join(inner) if inner else "")
        n = len(chunks)
        src = "ocr" if b0.source == "ocr" else "text"
        chunks.append({
            "id": f"{doc_id}_c{n:03d}", "doc_id": doc_id, "type": src, "source": src,
            "page": b0.page, "page_end": b1.page_end or b1.page,
            "char_start": first["start"], "char_end": last["end"],
            "heading_path": hp, "text": raw,
            "index_text": " > ".join(hp) + "\n" + raw,
            "sentences": [[s["start"], s["end"]] for s in cur],
            "n_words": _words(raw),
        })

    words = 0
    for s in sents:
        if s["heading"]:
            if words >= config.HEADING_FLUSH_MIN_WORDS:
                flush()
                cur, words = [], 0
            cur.append(s)
            words += s["words"]
            continue
        if words >= config.CHUNK_MIN_WORDS and words + s["words"] > config.CHUNK_MAX_WORDS:
            flush()
            last = cur[-1]
            cur = [] if last["heading"] else [last]  # 1-sentence overlap
            words = sum(x["words"] for x in cur)
        cur.append(s)
        words += s["words"]
    flush()
    return chunks


# ============================================================================ figures & OCR (batched vision)


def figure_card_text(card: dict) -> str:
    lines = [f"{card.get('title', '')}".strip(), card.get("caption", "").strip()]
    if card.get("data_points"):
        lines.append("Data: " + "; ".join(card["data_points"]))
    if card.get("text_labels"):
        lines.append("Labels: " + "; ".join(card["text_labels"]))
    return "\n".join(x for x in lines if x)


def _relpath(p: Path) -> str:
    p = Path(p).resolve()
    return (str(p.relative_to(config.ROOT)) if p.is_relative_to(config.ROOT) else str(p)).replace("\\", "/")


def _mime(ext: str) -> str:
    ext = ext.lower()
    return "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"


def _batches(items: list, n: int) -> list[list]:
    n = max(1, n)
    return [items[i:i + n] for i in range(0, len(items), n)]


def describe_figures(llm, title: str, imgs: list[RawImage]) -> list[dict | None]:
    """ONE vision call for a batch of figures. Returns a card (or None if missing) per input image."""
    caps = "\n".join(f"- Image {i}: printed caption: {im.caption or '(none)'}" for i, im in enumerate(imgs, 1))
    prompt = FIGURE_BATCH_PROMPT.format(title=title, n=len(imgs), captions=caps)
    res = llm.generate(prompt, images=[(im.data, _mime(im.ext)) for im in imgs], schema=FigureBatch, tag="figures")
    by_num = {int(c.get("image_number", 0)): c for c in res.get("figures", [])}
    if len(imgs) == 1 and not by_num.get(1) and res.get("figures"):
        by_num = {1: res["figures"][0]}
    return [by_num.get(i) for i in range(1, len(imgs) + 1)]


def ocr_pages(llm, title: str, pages: list[ScannedPage]) -> dict[int, list[Block]]:
    """ONE vision call for a batch of scanned pages -> {page_number: blocks}."""
    labels = ", ".join(f"Image {i} = page {sp.page}" for i, sp in enumerate(pages, 1))
    res = llm.generate(OCR_BATCH_PROMPT.format(title=title, n=len(pages), labels=labels),
                       images=[(sp.png, "image/png") for sp in pages], schema=OcrBatch, tag="ocr")
    out: dict[int, list[Block]] = {}
    items = res.get("pages", [])
    if len(pages) == 1 and len(items) == 1:
        items[0]["image_number"] = 1
    for item in items:
        i = int(item.get("image_number", 0))
        if not 1 <= i <= len(pages):
            continue
        pno = pages[i - 1].page
        blocks = []
        for ob in item.get("blocks", []):
            txt = re.sub(r"\s+", " ", ob.get("text", "")).strip()
            if not txt:
                continue
            if ob.get("kind") == "heading":
                blocks.append(Block(txt, "heading", max(1, min(3, int(ob.get("level") or 2))), pno, pno, "ocr"))
            else:
                blocks.append(Block(txt, "caption" if FIG_RE.match(txt) else "para", 0, pno, pno, "ocr"))
        out[pno] = blocks
    return out


# ============================================================================ document pipeline


def ingest_file(path: Path, use_vision: bool = True, log=print) -> dict:
    """Load, (optionally) run batched vision on figures + scanned pages, chunk, and store the document record.
    Never crashes on Gemini problems: anything not processed stays 'pending_vision'."""
    from .llm import LLMError, QuotaExhausted, get_llm

    path = Path(path)
    doc_id = doc_id_for(path)
    t0 = time.time()
    loaded = load_file(path)
    llm = get_llm()
    vision = use_vision and llm.available
    log(f"[{doc_id}] {path.name}: {len(loaded.blocks)} text blocks, {len(loaded.images)} images, "
        f"{len(loaded.scanned)} scanned pages (vision={'on' if vision else 'off'})")

    def run_vision(what: str, fn):
        nonlocal vision
        if not vision:
            return None
        try:
            return fn()
        except QuotaExhausted as e:  # stop vision for this doc, keep ingesting
            log(f"  ! {what}: {e} -> left as pending vision (re-run later: python -m app.ingest --vision)")
            vision = False
        except LLMError as e:
            log(f"  ! {what}: {e} -> left as pending vision")
        except Exception as e:  # noqa: BLE001 - never crash ingestion
            log(f"  ! {what} failed: {e} -> left as pending vision")
        return None

    # --- scanned pages -> OCR blocks (batched), inserted in page order
    ocr_by_page: dict[int, list[Block]] = {}
    for bi, batch in enumerate(_batches(loaded.scanned, config.GEMINI_VISION_BATCH), 1):
        if vision:
            log(f"  OCR batch {bi}: pages {[sp.page for sp in batch]}")
        res = run_vision(f"OCR pages {[sp.page for sp in batch]}", lambda b=batch: ocr_pages(llm, loaded.title, b))
        if res:
            ocr_by_page.update(res)
    scanned_meta = [{"page": sp.page, "status": "done" if sp.page in ocr_by_page else "pending_vision"}
                    for sp in loaded.scanned]
    ocr_blocks = [b for p in sorted(ocr_by_page) for b in ocr_by_page[p]]
    blocks = sorted(loaded.blocks + ocr_blocks, key=lambda b: (b.page or 0)) if ocr_blocks else loaded.blocks
    h1 = next((b for b in blocks if b.kind == "heading" and b.level == 1), None)
    title = (h1.text if h1 else loaded.title) or loaded.title

    text, pages = assemble(blocks)
    chunks = chunk_blocks(doc_id, title, text, blocks)

    # --- figures: ids from captions, cards from batched vision calls
    img_dir = config.IMAGE_CACHE / doc_id
    img_dir.mkdir(parents=True, exist_ok=True)
    caption_path = {}
    for c in chunks:  # heading path of the chunk that contains each caption
        for s, e in c["sentences"]:
            m = FIG_RE.match(text[s:e])
            if m:
                caption_path.setdefault(int(m.group(1)), c["heading_path"])
    fig_ids, used = [], set()
    for k, img in enumerate(loaded.images, 1):
        fig_ids.append(f"{doc_id}_fig{img.fig_num}" if img.fig_num and img.fig_num not in used else f"{doc_id}_img{k}")
        if img.fig_num:
            used.add(img.fig_num)
    cards: list[dict | None] = [None] * len(loaded.images)
    for bi, idxs in enumerate(_batches(list(range(len(loaded.images))), config.GEMINI_VISION_BATCH), 1):
        if vision:
            log(f"  vision batch {bi}: {[fig_ids[i] for i in idxs]}")
        res = run_vision(f"vision {[fig_ids[i] for i in idxs]}",
                         lambda ii=idxs: describe_figures(llm, title, [loaded.images[i] for i in ii]))
        if res:
            for i, card in zip(idxs, res):
                cards[i] = card

    figures = []
    for img, fig_id, card in zip(loaded.images, fig_ids, cards):
        fname = f"{fig_id}.{img.ext}"
        (img_dir / fname).write_bytes(img.data)
        status = "done" if card else "pending_vision"
        hp = caption_path.get(img.fig_num) or [title]
        body = (img.caption or fig_id) + "\n"
        body += figure_card_text(card) if card else "[figure pending vision analysis]"
        figures.append({"figure_id": fig_id, "page": img.page, "caption": img.caption, "status": status,
                        "image_path": _relpath(img_dir / fname),
                        "width": img.width, "height": img.height, "card": card})
        chunks.append({
            "id": fig_id, "doc_id": doc_id, "type": "figure", "source": "vision" if card else "caption",
            "page": img.page, "page_end": img.page, "char_start": None, "char_end": None,
            "heading_path": hp, "text": body, "index_text": " > ".join(hp) + "\n" + body,
            "sentences": [], "n_words": _words(body), "figure_id": fig_id,
            "image_path": figures[-1]["image_path"], "status": status,
        })

    record = {
        "doc_id": doc_id, "title": title, "source_path": str(path.resolve().relative_to(config.ROOT)
                                                            if path.resolve().is_relative_to(config.ROOT) else path),
        "file_hash": file_hash(path), "chunker_version": config.CHUNKER_VERSION,
        "ingested_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "text": text, "pages": pages, "chunks": chunks, "figures": figures, "scanned_pages": scanned_meta,
        "pending": {"figures": sum(f["status"] != "done" for f in figures),
                    "scanned_pages": sum(s["status"] != "done" for s in scanned_meta)},
    }
    config.DOC_STORE.mkdir(parents=True, exist_ok=True)
    (config.DOC_STORE / f"{doc_id}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    n_text = sum(c["type"] != "figure" for c in chunks)
    log(f"[{doc_id}] -> {n_text} text/ocr chunks, {len(figures)} figure chunks, "
        f"pending vision: {record['pending']['figures']} figures / {record['pending']['scanned_pages']} pages "
        f"({time.time() - t0:.1f}s)")
    return record


def load_record(doc_id: str) -> dict | None:
    p = config.DOC_STORE / f"{doc_id}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def list_source_files(folder: Path = config.DOCS_DIR) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in config.SUPPORTED_EXTS)


def needs_ingest(path: Path, want_vision: bool) -> bool:
    rec = load_record(doc_id_for(path))
    if rec is None or rec.get("file_hash") != file_hash(path) or rec.get("chunker_version") != config.CHUNKER_VERSION:
        return True
    pending = rec.get("pending", {})
    return bool(want_vision and (pending.get("figures") or pending.get("scanned_pages")))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Ingest documents into citewise")
    ap.add_argument("paths", nargs="*", help="files to ingest (default: every file in data/docs)")
    ap.add_argument("--vision", action="store_true", help="process pending figures / scanned pages with Gemini")
    ap.add_argument("--no-vision", action="store_true", help="text only; mark images as pending vision")
    ap.add_argument("--force", action="store_true", help="re-ingest even if unchanged")
    ap.add_argument("--cards", action="store_true", help="only make missing document cards (one Gemini call per doc)")
    args = ap.parse_args(argv)

    from .llm import get_llm
    llm = get_llm()
    llm.discover()
    if args.cards:
        from .cards import ensure_cards
        from .index import Index
        if not llm.available:
            print("ERROR: --cards needs GEMINI_API_KEY in .env")
            return 2
        print(llm.budget_line())
        ensure_cards(Index.load())
        print(llm.budget_line())
        return 0
    use_vision = not args.no_vision
    if args.vision and not llm.available:
        print("ERROR: --vision needs GEMINI_API_KEY in .env")
        return 2
    if use_vision and not llm.available:
        print("No GEMINI_API_KEY found: ingesting text only; images/scanned pages marked 'pending vision'.")
        print("Add the key to .env and run:  python -m app.ingest --vision")
    if use_vision and llm.available:
        print(llm.budget_line())

    files = [Path(p) for p in args.paths] if args.paths else list_source_files()
    if args.vision and not args.paths:  # only docs that have pending vision work (resumable)
        files = [p for p in files if needs_ingest(p, True)]
        if not files:
            print("Nothing pending vision.")
    todo = [p for p in files if args.force or needs_ingest(p, use_vision and llm.available)]
    skipped = len(files) - len(todo)
    print(f"Ingesting {len(todo)} file(s)" + (f" ({skipped} unchanged, skipped)" if skipped else ""))
    for i, p in enumerate(todo, 1):
        print(f"--- ({i}/{len(todo)}) {p.name}")
        try:
            ingest_file(p, use_vision=use_vision)
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the run
            print(f"  ! failed to ingest {p.name}: {e}")
    if use_vision and llm.available:
        st = llm.stats
        print(f"{llm.budget_line()} | this run: {st['api_calls']} API calls, {st['cache_hits']} cache hits")

    # warm the embedding cache so the API starts fast
    from .index import Index
    idx = Index.load(verbose=True)
    s = idx.stats()
    print(f"Index ready: {s['documents']} docs, {s['chunks']} chunks "
          f"({s['figure_chunks']} figure, {s['ocr_chunks']} ocr), pending vision: {s['pending_vision']}")
    if todo and use_vision and llm.available:   # one cached card call per (new or changed) document
        from .cards import ensure_cards
        ensure_cards(idx, doc_ids=[doc_id_for(p) for p in todo])
    return 0


if __name__ == "__main__":
    sys.exit(main())
