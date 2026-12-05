"""Document cards: ONE cached Gemini call per document -> 3-line summary, 5 key topics, 6 starter questions
(used by the Part 3 empty state). Stored in data/cache/cards/<doc_id>.json; status "pending" when quota is out
(retry later: python -m app.ingest --cards)."""
from __future__ import annotations

import json
import time

from pydantic import BaseModel

from . import config
from .llm import LLMError, QuotaExhausted, get_llm


class DocCard(BaseModel):
    summary: list[str]
    topics: list[str]
    starter_questions: list[str]

    @classmethod
    def coerce(cls, d):
        if not isinstance(d, dict):
            raise ValueError("card is not a JSON object")
        d = dict(d)
        if isinstance(d.get("summary"), str):
            d["summary"] = [x.strip() for x in d["summary"].split("\n") if x.strip()]
        for k in ("summary", "topics", "starter_questions"):
            d[k] = [str(x) for x in d.get(k) or []]
        return d


CARD_PROMPT = """You are preparing the start screen of a document Q&A app for the document "{title}".
Write, in English:
- "summary": exactly 3 short lines (one sentence each) saying what the document is and what it covers
- "topics": exactly 5 key topics (2-4 words each)
- "starter_questions": exactly 6 short questions a non-expert might ask that THIS document answers (mix of simple facts,
  numbers, rules/exceptions, and at least one about a figure or table if the document has any)

Section headings:
{headings}

Figures:
{figures}

Document text (may be truncated):
{text}
"""


def _path(doc_id: str):
    return config.CARDS_DIR / f"{doc_id}.json"


def load_card(doc_id: str) -> dict | None:
    p = _path(doc_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def card_prompt(doc: dict, chunks: list[dict]) -> str:
    heads = []
    for c in chunks:
        for h in c.get("heading_path", [])[1:]:
            if h not in heads:
                heads.append(h)
    figs = [c["text"].split("\n")[0] for c in chunks if c["type"] == "figure"]
    text = doc.get("text") or "\n".join(c["text"] for c in chunks if c["type"] != "figure")
    return CARD_PROMPT.format(title=doc.get("title", doc.get("doc_id")), headings="\n".join(heads[:40]) or "(none)",
                              figures="\n".join(figs) or "(none)", text=text[:9000])


def make_card(doc: dict, chunks: list[dict], llm=None, log=print) -> dict:
    """ONE (cached) call. Never raises for quota problems: returns a 'pending' record instead."""
    llm = llm or get_llm()
    doc_id = doc["doc_id"]
    rec = {"doc_id": doc_id, "title": doc.get("title"), "doc_hash": doc.get("file_hash"),
           "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        res = llm.call(card_prompt(doc, chunks), schema=DocCard, tag="card")
        card = DocCard.coerce(res.value)
        rec.update(status="done", card={"summary": card["summary"][:3], "topics": card["topics"][:5],
                                        "starter_questions": card["starter_questions"][:6]},
                   model=res.model, cached=res.cached)
    except (QuotaExhausted, LLMError) as e:
        rec.update(status="pending", card=None, error=str(e)[:200])
        log(f"  ! card for {doc_id}: {str(e)[:120]} -> pending (re-run: python -m app.ingest --cards)")
    config.CARDS_DIR.mkdir(parents=True, exist_ok=True)
    _path(doc_id).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def ensure_cards(index, llm=None, log=print, doc_ids=None) -> dict:
    """Make cards for documents that have none yet (or whose file changed). Resumable; cached calls are free."""
    done = {}
    for doc_id, doc in index.docs.items():
        if doc_ids and doc_id not in doc_ids:
            continue
        old = load_card(doc_id)
        if old and old.get("status") == "done" and old.get("doc_hash") == doc.get("file_hash"):
            done[doc_id] = old
            continue
        rec = {**doc, "file_hash": doc.get("file_hash")}
        chunks = [c for c in index.chunks if c["doc_id"] == doc_id]
        done[doc_id] = make_card(rec, chunks, llm, log)
        log(f"  card {doc_id}: {done[doc_id]['status']}")
    return done
