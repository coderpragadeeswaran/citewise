"""Local citation verification (no Gemini).

For every grounded sentence of an answer:
1. candidate evidence units = sentences of each retrieved source (text/OCR chunks: the chunk's sentence spans, with
   exact document char offsets; figure chunks: the lines / data points of the figure card)
2. a bi-encoder (MiniLM) prefilter picks the closest units, the cross-encoder scores (claim, unit); the best unit of
   a cited source is the PINPOINT evidence (exact source sentence + char offsets; for PDFs also page + bounding boxes)
   and a weak best unit is retried merged with its neighbour sentence (claims that combine two sentences)
3. labels: supported (score >= T_supported) / weak (>= T_weak) / unsupported; a number in the claim that does not
   occur in the cited source caps the label at weak. Thresholds are tuned on the DEV split (eval/tune.py).
4. citation repair: if the cited source does not support the sentence but another retrieved source strongly does,
   the citation is reassigned and marked "auto-corrected"; if nothing supports it, the sentence is moved to the
   general layer with a warning (never shown with a fake citation).
Faithfulness = share of grounded sentences that end up supported.
Non-English answers are verified through the English rendering the model returns with each grounded sentence.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict

import numpy as np

from . import config, pdfloc
from .index import embed
from .retrieve import rerank_scores
from .textnorm import numbers

T_SUPPORTED = float(config.VERIFY.get("supported", 2.0))
T_WEAK = float(config.VERIFY.get("weak", -2.0))
REPAIR_MARGIN = 1.0       # another source must beat the cited one by this much (and be >= T_SUPPORTED)
PREFILTER = 4             # units per source sent to the cross-encoder

_emb_cache: OrderedDict = OrderedDict()
_emb_lock = threading.Lock()


def thresholds() -> dict:
    return {"supported": T_SUPPORTED, "weak": T_WEAK}


def _embed_cached(texts: list[str]) -> np.ndarray:
    missing = []
    with _emb_lock:
        for t in texts:
            if t not in _emb_cache:
                missing.append(t)
    if missing:
        vecs = embed(list(dict.fromkeys(missing)))
        with _emb_lock:
            for t, v in zip(dict.fromkeys(missing), vecs):
                _emb_cache[t] = v
            while len(_emb_cache) > 20000:
                _emb_cache.popitem(last=False)
    with _emb_lock:
        return np.stack([_emb_cache[t] for t in texts]) if texts else np.zeros((0, 384), dtype="float32")


# ============================================================================ evidence units


def units_for(chunk: dict, doc: dict | None) -> list[dict]:
    """Sentence-level evidence units of a chunk. Text/OCR: exact doc char offsets. Figure: card lines."""
    units = []
    if chunk["type"] == "figure":
        for line in chunk["text"].split("\n"):
            line = line.strip()
            if not line or line.startswith("Labels:"):
                continue
            if line.startswith("Data:"):
                for dp in line[5:].split(";"):
                    if dp.strip():
                        units.append({"text": dp.strip(), "start": None, "end": None})
            else:
                for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", line):
                    if s.strip():
                        units.append({"text": s.strip(), "start": None, "end": None})
        return units
    text = (doc or {}).get("text")
    spans = chunk.get("sentences") or []
    if text and spans:
        for s, e in spans:
            st = text[s:e].strip()
            if len(st.split()) >= 3:
                units.append({"text": re.sub(r"\s+", " ", st), "start": s, "end": e})
    if not units:
        for s in re.split(r"(?<=[.!?])\s+", chunk["text"]):
            if len(s.split()) >= 3:
                units.append({"text": s.strip(), "start": None, "end": None})
    return units


def _page_of(doc: dict, offset: int | None, default):
    if offset is None:
        return default
    for p in doc.get("pages") or []:
        if p["start"] <= offset <= p["end"]:
            return p["page"]
    return default


def locate(index, chunk: dict, unit: dict) -> dict:
    """Pinpoint record for one evidence unit: text, char offsets, page, PDF boxes."""
    doc = index.docs.get(chunk["doc_id"], {})
    src = doc.get("source_path")
    if chunk["type"] == "figure":
        figs = [f for f in doc.get("figures") or [] if f.get("page") == chunk.get("page")]
        ordinal = next((i for i, f in enumerate(figs) if f["figure_id"] == chunk.get("figure_id")), 0)
        loc = pdfloc.figure_box(src, chunk.get("page"), ordinal)
    else:
        page = _page_of(doc, unit.get("start"), chunk.get("page"))
        loc = pdfloc.find_text_boxes(src, page, unit["text"])
    return {"text": unit["text"], "char_start": unit.get("start"), "char_end": unit.get("end"),
            "page": loc["page"], "boxes": loc["boxes"], "page_size": loc["page_size"], "locate": loc["method"],
            "figure_id": chunk.get("figure_id")}


# ============================================================================ scoring


class SourceScorer:
    """Scores claims against retrieved sources; caches units and embeddings per source."""

    def __init__(self, index, sources: list[dict]):
        self.index = index
        self.sources = {s["label"]: s for s in sources}
        self._units: dict[str, list[dict]] = {}

    def chunk(self, label: str) -> dict:
        s = self.sources[label]
        return self.index.chunk(s["chunk_id"]) if s["chunk_id"] in self.index.pos else s

    def units(self, label: str) -> list[dict]:
        if label not in self._units:
            c = self.chunk(label)
            self._units[label] = units_for(c, self.index.docs.get(c["doc_id"]))
        return self._units[label]

    def best(self, claim: str, label: str) -> dict:
        """Best evidence unit of one source for a claim -> {score, unit, numbers_ok}."""
        units = self.units(label)
        if not units:
            return {"score": -99.0, "unit": None, "numbers_ok": False}
        texts = [u["text"] for u in units]
        if len(units) > PREFILTER:
            qv = _embed_cached([claim])[0]
            sims = _embed_cached(texts) @ qv
            keep = sorted(np.argsort(-sims)[:PREFILTER].tolist())
        else:
            keep = list(range(len(units)))
        cand = [units[i] for i in keep]
        scores = rerank_scores(claim, [u["text"] for u in cand], keys=[f"u:{label}:{u['text'][:80]}" for u in cand])
        j = int(np.argmax(scores))
        best_u, best_s = cand[j], scores[j]
        if best_s < T_SUPPORTED:   # claim may merge two adjacent sentences
            i = units.index(best_u)
            merged = []
            for a, b in ((i - 1, i), (i, i + 1)):
                if 0 <= a and b < len(units):
                    ua, ub = units[a], units[b]
                    merged.append({"text": ua["text"] + " " + ub["text"], "start": ua["start"], "end": ub["end"]})
            if merged:
                ms = rerank_scores(claim, [m["text"] for m in merged], keys=[f"m:{label}:{m['text'][:80]}" for m in merged])
                k = int(np.argmax(ms))
                if ms[k] > best_s:
                    best_u, best_s = merged[k], ms[k]
        c = self.chunk(label)
        claim_nums = numbers(claim)
        src_nums = numbers(c["text"])
        return {"score": float(best_s), "unit": best_u, "numbers_ok": claim_nums <= src_nums,
                "missing_numbers": sorted(claim_nums - src_nums)}


def label_for(score: float, numbers_ok: bool) -> str:
    if score >= T_SUPPORTED:
        return "supported" if numbers_ok else "weak"
    if score >= T_WEAK:
        return "weak"
    return "unsupported"


# ============================================================================ answer verification


def verify_answer(index, grounded: list[dict], sources: list[dict]) -> dict:
    """grounded: [{text, english?, citations: [label,...]}]; sources: retrieved results with 'label'.
    Returns verified grounded sentences, sentences moved to the general layer, and faithfulness."""
    scorer = SourceScorer(index, sources)
    labels = list(scorer.sources)
    out, moved = [], []
    n_orig_cites = n_orig_ok = 0
    for g in grounded:
        claim = (g.get("english") or g.get("text") or "").strip()
        if not claim:
            continue
        cited = [c.strip().strip("[]") for c in g.get("citations") or []]
        valid = [c for c in dict.fromkeys(cited) if c in scorer.sources]
        res = {lab: scorer.best(claim, lab) for lab in valid}
        n_orig_cites += len(cited)
        n_orig_ok += sum(1 for lab in valid if label_for(res[lab]["score"], res[lab]["numbers_ok"]) == "supported")
        kept = [lab for lab in valid if label_for(res[lab]["score"], res[lab]["numbers_ok"]) != "unsupported"]
        best_cited = max((res[lab]["score"] for lab in kept), default=-99.0)
        status = max((label_for(res[lab]["score"], res[lab]["numbers_ok"]) for lab in kept),
                     key=["unsupported", "weak", "supported"].index, default="unsupported")
        auto = False
        if status != "supported":
            # citation repair: does another retrieved source strongly support the sentence?
            others = {lab: scorer.best(claim, lab) for lab in labels if lab not in valid}
            strong = [(r["score"], lab) for lab, r in others.items()
                      if label_for(r["score"], r["numbers_ok"]) == "supported" and r["score"] >= best_cited + REPAIR_MARGIN]
            if strong:
                _, lab = max(strong)
                res[lab] = others[lab]
                kept, status, auto = [lab], "supported", True
        if status == "unsupported" or not kept:
            moved.append({"text": g.get("text", ""), "english": g.get("english"),
                          "warning": "Moved here: no retrieved passage supports this sentence, so it is shown without "
                                     "a citation.", "original_citations": cited})
            out.append({"text": g.get("text", ""), "status": "unsupported", "moved": True, "citations": [],
                        "original_citations": cited})
            continue
        cits = []
        for lab in kept:
            r = res[lab]
            ch = scorer.chunk(lab)
            cits.append({"label": lab, "chunk_id": ch["id"], "doc_id": ch["doc_id"], "type": ch["type"],
                         "figure_id": ch.get("figure_id"), "score": round(r["score"], 3),
                         "status": label_for(r["score"], r["numbers_ok"]),
                         "missing_numbers": r.get("missing_numbers") or [],
                         "pinpoint": locate(index, ch, r["unit"])})
        cits.sort(key=lambda c: -c["score"])
        out.append({"text": g.get("text", ""), "english": g.get("english"), "status": status,
                    "auto_corrected": auto, "original_citations": cited, "citations": cits, "moved": False})
    n = len(out)
    supported = sum(o["status"] == "supported" for o in out)
    return {
        "grounded": [o for o in out if not o["moved"]],
        "moved_to_general": moved,
        "faithfulness": round(supported / n, 3) if n else None,
        "stats": {"grounded_in": n, "supported": supported, "weak": sum(o["status"] == "weak" for o in out),
                  "unsupported": sum(o["status"] == "unsupported" for o in out),
                  "auto_corrected": sum(bool(o.get("auto_corrected")) for o in out),
                  "citations_in": n_orig_cites, "citations_supported": n_orig_ok},
        "thresholds": thresholds(),
    }
