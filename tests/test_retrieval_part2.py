"""Part 2 retrieval hardening + answer matching: weighted RRF, exact-match guard, normalization."""
import pytest

from app.retrieve import apply_pins, code_tokens, rrf
from app.textnorm import contains, must_include_coverage, normalize, numbers


def test_weighted_rrf():
    out = dict(rrf([["a", "b"], ["b", "a"]], k=10, weights=[2.0, 1.0]))
    assert out["a"] == pytest.approx(2 / 11 + 1 / 12)
    assert out["b"] == pytest.approx(2 / 12 + 1 / 11)
    assert [c for c, _ in rrf([["a", "b"], ["b", "a"]], k=10, weights=[2.0, 1.0])] == ["a", "b"]
    assert [c for c, _ in rrf([["a", "b"], ["b", "a"]], k=10, weights=[1.0, 2.0])] == ["b", "a"]


def test_code_tokens():
    assert code_tokens("What is HLX7-OLE-032?") == ["HLX7-OLE-032"]
    assert code_tokens("form mc-17 and LS-204 or LS-204") == ["mc-17", "LS-204"]
    assert code_tokens("is a 2:2:1 ratio twenty-one CQ-B ok") == []


def test_apply_pins():
    chunks = [{"text": "nothing"}, {"text": "also nothing"}, {"text": "see HLX7-OLE-032 here"},
              {"text": "x"}, {"text": "y"}, {"text": "z"}, {"text": "HLX7-OLE-032 again"}]
    assert apply_pins([0, 1, 3, 4, 5, 2], [("HLX7-OLE-032", 2)], chunks, 5)[0] == 2   # nothing has it -> rank 1
    out = apply_pins([6, 1, 3, 4, 5, 2], [("HLX7-OLE-032", 2)], chunks, 5)
    assert out[:5] == [6, 1, 3, 4, 2]                                                   # else last top-5 slot


def test_exact_match_guard_h14():
    from app.index import Index
    from app.retrieve import Retriever
    idx = Index.load()
    if not idx.chunks:
        pytest.skip("run python -m app.ingest first")
    r = Retriever(idx).search("What is HLX7-OLE-032?", mode="hybrid_rerank", k=5)
    hits = [x for x in r["results"] if "HLX7-OLE-032" in x["text"]]
    assert hits and hits[0]["trace"]["pinned"] == "exact match: HLX7-OLE-032"


def test_crosslingual_route_for_native_script(monkeypatch):
    """The optional route (off by default since Part 3): runs when the ~470 MB model is already downloaded."""
    from pathlib import Path

    from app import config
    from app.index import Index
    from app.retrieve import Retriever
    model = config.CROSSLINGUAL_EMBED_MODEL or "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    hub = Path.home() / ".cache" / "huggingface" / "hub" / ("models--" + model.replace("/", "--"))
    if not config.CROSSLINGUAL_EMBED_MODEL and not hub.exists():
        pytest.skip("optional cross-lingual model not downloaded")
    monkeypatch.setattr(config, "CROSSLINGUAL_EMBED_MODEL", model)
    idx = Index.load()
    r = Retriever(idx).search("தீ எச்சரிக்கை ஒலித்தால் எங்கே கூட வேண்டும்?", mode="hybrid_rerank", k=5)
    assert r["route"] == "cross-lingual" and "rerank_ms" not in r["latency_ms"]   # English CE skipped
    assert any("Yard Gate 5" in x["text"] for x in r["results"])
    en = Retriever(idx).search("where is the fire assembly point", mode="hybrid_rerank", k=5)
    assert en["route"] == "standard" and "rerank_ms" in en["latency_ms"]


@pytest.mark.parametrize("text,phrase", [
    ("Week 12 window +/-5 d", "5 days"), ("1200 operating hours", "1,200"), ("five minutes", "5 min"),
    ("26.5 percent", "26.5%"), ("Rs. 29 per item", "$29"), ("₹45", "$45"), ("24 hrs", "24 hours"),
    ("eleven occupants", "eleven"), ("emergency unblinding", "unblind"), ("40 cm of regolith", "40 centimeters"),
])
def test_normalized_matching(text, phrase):
    assert contains(normalize(text), phrase)


def test_numbers_are_exact():
    assert not contains(normalize("50 mg"), "5")
    assert numbers("a $1,200 fee for five days at 26.5%") == {"1200", "5", "26.5"}
    assert must_include_coverage("Calder Bay enrolled 52", ["Calder Bay", "52", "61"]) == pytest.approx(2 / 3)
