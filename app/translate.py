"""Part 3 F4: query translation for questions written in a non-Latin script (Tamil, Hindi/Devanagari, ...).

The documents and both local rankers (BM25, MiniLM bi-encoder, ms-marco cross-encoder) are English, so a Tamil or
Hindi question barely matches anything. One tiny Gemini call (cheapest model first, disk-cached like every call)
turns it into an English search query; retrieval then searches with the English query AND the original (both
lists are fused by RRF, the cross-encoder re-ranks against the English one).

This is the ONLY exception to the one-Gemini-call-per-turn rule, and it only happens for non-Latin scripts.
If no model is available the original question is searched alone (graceful degradation, never an error).
"""
from __future__ import annotations

from pydantic import BaseModel

from . import config
from .llm import LLMError, QuotaExhausted
from .textnorm import script_of


class Translation(BaseModel):
    english: str

    @classmethod
    def coerce(cls, d):
        if isinstance(d, str):
            return {"english": d}
        if not isinstance(d, dict):
            raise ValueError("translation is not a JSON object")
        return {"english": str(d.get("english") or d.get("translation") or "")}


PROMPT = """Translate this question into English, as a short self-contained search query.
Keep numbers, units, codes, names and product names exactly as written. Do not answer it.
Reply with JSON: {{"english": "..."}}

Question: {q}"""


def needs_translation(question: str) -> bool:
    return bool(config.TRANSLATE_QUERIES) and bool((question or "").strip()) and script_of(question) != "latin"


def to_english(question: str, llm) -> dict | None:
    """-> {"english", "model", "cached", "ms"} or None (no translation needed / possible)."""
    if not needs_translation(question):
        return None
    try:
        res = llm.call(PROMPT.format(q=question.strip()), schema=Translation, tag="translate", cheap=True)
    except (QuotaExhausted, LLMError):
        return None
    english = (Translation.coerce(res.value).get("english") or "").strip()
    if not english or script_of(english) != "latin":
        return None
    return {"english": english, "model": res.model, "cached": res.cached, "ms": round(res.ms, 1)}


def cached_english(question: str, llm) -> str | None:
    """The cached translation (never calls the API), or None."""
    v = llm.cached(PROMPT.format(q=question.strip()), schema=Translation, tag="translate")
    e = (Translation.coerce(v).get("english") or "").strip() if v is not None else ""
    return e if e and script_of(e) == "latin" else None
