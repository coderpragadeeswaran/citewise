"""Chats: one JSON file per chat in data/chats/ (a chat IS an answer session: the engine stores its turns there).

A chat is scoped to one document (doc_id) or to every document (doc_id = "all"). Titles are made LOCALLY from the
first question (no Gemini call); a user rename sets title_source = "user" and is never overwritten.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

ALL = "all"
DEFAULT_TITLE = "New chat"
TITLE_WORDS = 6

_SMALL = {"a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "by", "for", "with", "from", "as",
          "is", "vs", "via", "per", "into", "if"}


def make_title(question: str, max_words: int = TITLE_WORDS) -> str:
    """Local chat title from the first question: trimmed, ~6 words, title-cased (codes, acronyms and non-Latin
    scripts kept as typed)."""
    q = re.sub(r"\s+", " ", (question or "").strip())
    q = re.sub(r"^[\W_]+", "", q)
    if not q:
        return DEFAULT_TITLE
    words = q.split(" ")
    cut = len(words) > max_words
    words = words[:max_words]
    out = []
    for i, w in enumerate(words):
        core = w.strip(".,;:!?\"'()[]")
        if not core:
            continue
        if any(ch.isdigit() for ch in core) or (core.isupper() and len(core) > 1) or not core.isascii() \
                or re.search(r"[A-Z]", core[1:]):
            out.append(w)                                 # LS-204, MC-17, NASA, iPhone, தமிழ்: as typed
        elif i and core.lower() in _SMALL:
            out.append(w.lower())
        else:
            out.append(w[:1].upper() + w[1:].lower() if w[:1].isalpha() else w)
    title = " ".join(out).rstrip(" .,;:!?") or DEFAULT_TITLE
    return title + ("…" if cut else "")


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def summary(chat: dict, docs: dict) -> dict:
    turns = chat.get("turns") or []
    did = chat.get("doc_id") or ALL
    return {"id": chat["id"], "title": chat.get("title") or DEFAULT_TITLE, "doc_id": did,
            "doc_title": "All documents" if did == ALL else (docs.get(did) or {}).get("title", did),
            "turns": len(turns), "created": chat.get("created"),
            "updated": chat.get("updated") or (turns[-1].get("ts") if turns else chat.get("created"))}


def list_chats(store, docs: dict) -> list[dict]:
    out = []
    for f in store.folder.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - skip a broken file
            continue
        if "doc_id" not in d:      # an old Part 2/3 session without a document scope: not a chat
            continue
        d.setdefault("id", f.stem)
        out.append(summary(d, docs))
    return sorted(out, key=lambda c: c.get("updated") or "", reverse=True)


def create_chat(store, doc_id: str) -> dict:
    chat = {"id": store.new_id(), "doc_id": doc_id or ALL, "title": DEFAULT_TITLE, "title_source": "auto",
            "created": now(), "updated": now(), "turns": []}
    store.save(chat)
    return chat


def chats_for_doc(store, doc_id: str) -> list[Path]:
    out = []
    for f in store.folder.glob("*.json"):
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("doc_id") == doc_id:
                out.append(f)
        except Exception:  # noqa: BLE001
            continue
    return out
