"""The answering engine: sessions, local follow-up retrieval, ONE Gemini call per turn, local verification.

Per turn:
1. understanding (local): load the session; if the question is short or refers back (it / that / those /
   the second one / what about ...), retrieval uses the question + the previous turn's standalone query
2. searching -> fusing -> re-ranking (local): hybrid_rerank top-5, labeled [S1].. (text) and [F1].. (figures)
3. writing: ONE Gemini call gets the last 6 turns, the question, the 5 sources (figure images attached when the
   model supports vision), a coverage hint (calibrated re-rank threshold: a hint, never a refusal) and the answer
   style; it returns JSON with intent, standalone_query, language, grounded [{text, english, citations}],
   general [{text}], follow_ups and needs_clarification. The reply is in the user's language.
4. verifying (local, app/verify.py): every grounded sentence is checked against its cited source; citations are
   repaired or the sentence is moved to the general layer. Faithfulness is returned per answer.
If every model is exhausted (or the call fails), the answer is a local extractive answer from the top re-ranked
sentences, still cited and verified, with a banner saying when full answers return. Nothing here ever raises to
the caller for an LLM problem.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from pydantic import BaseModel

from . import config
from .llm import LLMError, QuotaExhausted, get_llm, humanize_wait
from .textnorm import content_words, script_of

STYLES = {
    "brief": "brief: answer in 1-3 short sentences, only the essentials.",
    "detailed": "detailed: a thorough answer that includes the relevant conditions, exceptions and numbers.",
    "simple": "explain simply: plain everyday words for a non-expert, short sentences, explain any jargon.",
}
GENERAL_LABEL = "Not from your documents"
FALLBACK_BANNER = "We're getting a lot of questions right now, so here's what your document says directly."
MAX_KEY_FACTS = 3
HISTORY_TURNS = 6
# optional reply language picked in the UI (None / "auto" = the user's own language, rule 8 of the system prompt)
REPLY_LANGUAGES = {"en": "English", "ta": "Tamil (Tamil script)", "hi": "Hindi (Devanagari script)"}


# ============================================================================ output schema (one call)


class GroundedSentence(BaseModel):
    text: str
    english: str
    citations: list[str]


class GeneralSentence(BaseModel):
    text: str


class KeyFact(BaseModel):
    value: str
    label: str


class AnswerOut(BaseModel):
    """The answer schema of Parts 2-3. Kept unchanged so answers cached with it stay reusable (see _generate)."""
    intent: str
    standalone_query: str
    language: str
    grounded: list[GroundedSentence]
    general: list[GeneralSentence]
    follow_ups: list[str]
    needs_clarification: str
    clarify_options: list[str]

    @classmethod
    def coerce(cls, d):
        """Lenient repair of a model reply before validation (models without JSON mode)."""
        if not isinstance(d, dict):
            raise ValueError("answer is not a JSON object")
        d = dict(d)
        d.setdefault("intent", "doc_question")
        d.setdefault("standalone_query", "")
        d.setdefault("language", "en")
        d["grounded"] = [g if isinstance(g, dict) else {"text": str(g)} for g in d.get("grounded") or []]
        for g in d["grounded"]:
            g.setdefault("text", "")
            g.setdefault("english", g["text"])
            c = g.get("citations") or []
            g["citations"] = [c] if isinstance(c, str) else list(c)
        d["general"] = [g if isinstance(g, dict) else {"text": str(g)} for g in d.get("general") or []]
        d["follow_ups"] = [str(x) for x in d.get("follow_ups") or []]
        d["needs_clarification"] = d.get("needs_clarification") or ""
        d["clarify_options"] = [str(x) for x in d.get("clarify_options") or [] if str(x).strip()][:4]
        d["key_facts"] = [{"value": str(k.get("value", "")).strip(), "label": str(k.get("label", "")).strip()}
                          for k in d.get("key_facts") or [] if isinstance(k, dict)]
        return d


class AnswerOutFacts(AnswerOut):
    """The current answer schema: + key_facts (1-3 big-number tiles), produced in the SAME single call."""
    key_facts: list[KeyFact]


SYSTEM_V1 = f"""You are citewise, a friendly assistant that answers questions about the user's own documents.
You always reply with ONE JSON object that follows the response schema.

How to answer
0. LIBRARY lists the documents loaded in the app (title, short summary, topics). It tells you the user's domain.
   Domain first: read every question in the context of these documents BEFORE any other reading. Informal, slang or
   ambiguous words usually mean something in these documents (e.g. "the boss" in a habitat operations manual = the
   Habitat Commander, "knocked out" = incapacitated, "the pill" in a trial protocol = the study drug, "my card" in a
   bank handbook = the member's debit/credit card). Use that interpretation for "standalone_query" and the answer.
1. SOURCES are passages retrieved from the user's documents, labeled [S1], [S2]... (text) and [F1], [F2]... (figures:
   a text description is given, and the figure image is attached when available). Use them wherever they contain
   the answer.
2. "grounded": sentences that state ONLY facts found in the sources. Each grounded sentence lists in "citations" the
   labels of the source(s) that support it, e.g. ["S2"] or ["F1"]. Never put general knowledge, advice or guesses
   into a grounded sentence; never write citation markers inside the text. One fact per sentence is best.
   "english" = the same grounded sentence in English (identical to "text" when you answer in English); it is used to
   check the citation against the English sources.
3. "general": general-knowledge sentences for whatever the sources do NOT cover (the user sees them under the label
   "{GENERAL_LABEL}", without citations). If the sources do not answer the question, first say briefly (in general)
   that the documents don't cover it, then still give a helpful general answer. If they answer only part of it,
   answer that part in grounded and add the missing part in general. Never refuse, and never invent facts about the
   user's documents (their numbers, names or rules) in general.
4. Small talk (greetings, thanks, chit-chat): intent "small_talk", a short friendly reply in "general" that also
   nudges the user toward what their documents can answer; "grounded" stays empty.
5. Ambiguous question: if the question is ambiguous or slangy AND the sources do not clearly answer your
   domain reading of it (coverage hint low/uncertain), do NOT write a long off-domain general answer. Give your best
   guess in the documents' domain (grounded if the sources support it, else ONE short general sentence such as "If
   you mean the Habitat Commander in the Aurora-9 manual, ..."), and put ONE short clarifying question in
   "needs_clarification" with 2-4 very short one-click replies in "clarify_options" (e.g. ["Yes, the Habitat
   Commander", "No, my manager at work"]). Otherwise "needs_clarification" = "" and "clarify_options" = [].
6. Use the conversation history to resolve follow-ups ("it", "that one", "what about kids?"). "standalone_query" =
   the user's question rewritten as a self-contained English search query in the documents' own vocabulary (e.g.
   "who takes command if the Habitat Commander is incapacitated").
7. "intent": doc_question | follow_up | small_talk | general | mixed (mixed = partly from the documents, partly
   general knowledge).
8. Language: reply in the user's language AND script: Tamil script -> Tamil, Hindi (Devanagari) -> Hindi, Tamil or Hindi
   written in English letters (Tanglish / Hinglish) -> the same romanized mix, English -> English. Keep numbers,
   units, codes and names exactly as in the sources. "language" = en | ta | hi | ta-Latn | hi-Latn | other ISO code.
9. "follow_ups": exactly 3 short questions, in the user's language, that the SOURCES can answer.
10. The coverage hint is an automatic estimate from the search engine; the actual content of the sources wins."""

SYSTEM = SYSTEM_V1 + """
11. "key_facts": 0-3 of the most important numbers, amounts, dates, durations, codes or names that your GROUNDED
   sentences state (never from general sentences). "value" = the exact value as written in that grounded sentence
   (e.g. "$29", "14 days", "70.3 kPa", "MC-17"), at most 4 words; "label" = what it is, 2-5 words in the user's
   language (e.g. "overdraft fee per item"). Use [] for small talk, general-only answers, or when no value stands out."""


# ============================================================================ sessions


class SessionStore:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or config.CHATS_DIR
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, sid: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sid or ""):
            raise ValueError("invalid session id")
        return self.folder / f"{sid}.json"

    def load(self, sid: str) -> dict:
        p = self._path(sid)
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return {"id": sid, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "turns": []}

    def save(self, s: dict):
        with self._lock:
            p = self._path(s["id"])
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(p)

    def delete(self, sid: str) -> bool:
        p = self._path(sid)
        if p.exists():
            p.unlink()
            return True
        return False

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:16]


# ============================================================================ follow-up handling (retrieval only)

_REF_WORDS = {
    # English
    "it", "its", "that", "those", "this", "these", "they", "them", "their", "there", "he", "she", "his", "her",
    "one", "ones", "same", "also", "too", "else", "then", "former", "latter",
    # romanized Tamil / Hindi
    "adhu", "athu", "idhu", "ithu", "andha", "antha", "indha", "avanga", "uska", "uski", "uske", "iska", "iski",
    "iske", "woh", "wo", "ye", "yeh", "unka", "inka", "aur",
}
_REF_PHRASES = ("what about", "how about", "and for", "and if", "and what", "and how", "the second", "the first",
                "the other", "the last", "the third", "same for", "what if", "how come", "why is that",
                "அது", "அந்த", "இது", "அவை", "அதன்", "वो", "वह", "उस", "इस", "इसके", "उसके", "और")
SHORT_WORDS = 5


def is_follow_up(question: str, history: list[dict]) -> bool:
    """Local (no Gemini) check used ONLY to build the retrieval query."""
    if not history:
        return False
    q = question.lower().strip()
    words = re.findall(r"[\w'-]+", q)
    if len(words) <= SHORT_WORDS:
        return True
    if any(p in q for p in _REF_PHRASES):
        return True
    return any(w in _REF_WORDS for w in words[:6])


def retrieval_query_for(question: str, history: list[dict]) -> tuple[str, bool]:
    if is_follow_up(question, history):
        prev = history[-1].get("standalone_query") or history[-1].get("question", "")
        if prev and prev.lower() not in question.lower():
            return f"{question} {prev}", True
    return question, False


# ============================================================================ prompt


def _source_label(results: list[dict]) -> list[dict]:
    s = f = 0
    out = []
    for r in results:
        if r["type"] == "figure":
            f += 1
            lab = f"F{f}"
        else:
            s += 1
            lab = f"S{s}"
        out.append({**r, "label": lab})
    return out


def coverage_signal(results: list[dict]) -> dict:
    thr = float(config.COVERAGE.get("threshold", 0.0))
    scores = [r["trace"].get("rerank_score") for r in results if r["trace"].get("rerank_score") is not None]
    top = max(scores) if scores else None
    # the dev calibration showed casual questions often score low even when answerable -> a wide "uncertain" band
    if top is None:
        level = "unknown"
    elif top >= thr:
        level = "high"
    elif top >= thr - 5:
        level = "uncertain"
    else:
        level = "low"
    return {"top_score": top, "threshold": thr, "level": level}


_COVERAGE_TEXT = {
    "high": "the documents very likely contain the answer",
    "uncertain": "the search engine is unsure; read the sources carefully, they may answer it fully, partly or not at all",
    "low": "the documents may not contain the answer (check the sources anyway)",
    "unknown": "no re-ranking signal available",
}


def library_text(docs: dict, doc_ids: list[str] | None = None) -> str:
    """Compact document cards (title, 3-line summary, topics) for the answer prompt: the model's domain context."""
    from .cards import load_card

    L = []
    for did, d in docs.items():
        if doc_ids and did not in doc_ids:
            continue
        card = (load_card(did) or {}).get("card") or {}
        summary = " ".join(card.get("summary") or [])
        topics = "; ".join(card.get("topics") or [])
        L.append(f"- \"{d.get('title', did)}\"" + (f": {summary}" if summary else "")
                 + (f" Topics: {topics}." if topics else ""))
    return "\n".join(L) or "(no documents loaded)"


def build_prompt(question: str, history: list[dict], sources: list[dict], docs: dict, style: str,
                 coverage: dict, image_labels: dict[str, int], library: str = "", lang: str | None = None) -> str:
    L = ["LIBRARY (documents loaded in the app):", library or library_text(docs), "",
         "CONVERSATION SO FAR (oldest first):"]
    turns = history[-HISTORY_TURNS:]
    if not turns:
        L.append("(this is the first message)")
    for t in turns:
        L.append(f"User: {t['question']}")
        L.append(f"Assistant: {t.get('answer_text', '')[:500]}")
    L += ["", f"ANSWER STYLE: {STYLES.get(style, STYLES['brief'])}"]
    if lang in REPLY_LANGUAGES:     # only when chosen, so "auto" prompts (and their cache keys) are unchanged
        L += [f"REPLY LANGUAGE: {REPLY_LANGUAGES[lang]}. The user chose it: write every text field (grounded, "
              f"general, follow_ups, clarification, key_facts labels) in it, whatever the question's language."]
    L += ["",
          f"COVERAGE HINT: best passage re-rank score "
          f"{coverage['top_score'] if coverage['top_score'] is not None else 'n/a'} vs calibrated threshold "
          f"{coverage['threshold']}: {_COVERAGE_TEXT[coverage['level']]}.", "", "SOURCES:"]
    if not sources:
        L.append("(no passages were retrieved)")
    for s in sources:
        title = docs.get(s["doc_id"], {}).get("title", s["doc_id"])
        where = " > ".join(s.get("heading_path") or [title])
        page = f", page {s['page']}" if s.get("page") else ""
        if s["type"] == "figure":
            img = f" (image attached as Image {image_labels[s['label']]})" if s["label"] in image_labels else ""
            L.append(f"[{s['label']}] figure in \"{title}\"{page}{img}; section: {where}")
        else:
            L.append(f"[{s['label']}] \"{title}\"{page}; section: {where}")
        L.append(s["text"].strip())
        L.append("")
    L += [f"QUESTION: {question}"]
    return "\n".join(L)


def _image_bytes(path: str | None) -> tuple[bytes, str] | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = config.ROOT / p
    if not p.exists():
        return None
    ext = p.suffix.lower().lstrip(".")
    return p.read_bytes(), ("image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}")


# ============================================================================ key facts


def _norm_value(v: str) -> str:
    from .textnorm import normalize
    return normalize(v).replace(" ", "")


def verified_key_facts(facts: list[dict], grounded: list[dict], limit: int = MAX_KEY_FACTS) -> list[dict]:
    """Keep only key facts whose value appears in a SUPPORTED (verified) grounded sentence; attach that sentence's
    index and best citation. Anything else (general-knowledge numbers, invented values) is dropped."""
    from .textnorm import numbers

    out, seen = [], set()
    for f in facts:
        value, label = (f.get("value") or "").strip(), (f.get("label") or "").strip()
        if not value or not label or len(value) > 32 or len(label) > 60:
            continue
        nv, nums = _norm_value(value), numbers(value)
        for i, g in enumerate(grounded):
            if g.get("status") != "supported" or not g.get("citations"):
                continue
            hit = False
            for t in filter(None, (g.get("text"), g.get("english"))):
                if (nv and nv in _norm_value(t)) or (nums and nums <= numbers(t)):
                    hit = True
                    break
            if hit and nv not in seen:
                seen.add(nv)
                c = g["citations"][0]
                out.append({"value": value, "label": label, "sentence": i, "citation": c["label"],
                            "chunk_id": c["chunk_id"]})
                break
        if len(out) >= limit:
            break
    return out


# ============================================================================ engine


def _slim_result(r: dict) -> dict:
    """What a saved turn keeps for re-opening a session in the UI (everything but the X-Ray candidate pool)."""
    return {k: v for k, v in r.items() if k not in ("xray",)}


XRAY_POOL = 15       # candidates kept per turn for the X-Ray view (the answer itself uses the top 5)


def _top_rerank(sources: list[dict]) -> float | None:
    v = [s["trace"].get("rerank_score") for s in sources if s.get("trace", {}).get("rerank_score") is not None]
    return max(v) if v else None


def query_differs(a: str, b: str, max_overlap: float = 0.6) -> bool:
    """Do two queries differ meaningfully? Jaccard overlap of their content words below max_overlap."""
    wa, wb = content_words(a or ""), content_words(b or "")
    if not wa:
        return False
    return len(wa & wb) / len(wa | wb) < max_overlap


def _xray(ret: dict) -> dict:
    return {"query": ret.get("query"), "extra_queries": ret.get("extra_queries") or [], "route": ret.get("route"),
            "latency_ms": ret.get("latency_ms", {}), "params": ret.get("params"),
            "candidates": [{"rank": r["rank"], "chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "type": r["type"],
                            "page": r.get("page"), "snippet": r["text"][:160], "trace": r.get("trace")}
                           for r in ret.get("results", [])]}


class Engine:
    def __init__(self, index=None, llm=None, sessions: SessionStore | None = None, retriever=None):
        from .index import Index
        from .retrieve import Retriever

        self.index = index if index is not None else Index.load()
        self.retriever = retriever or Retriever(self.index)
        self.llm = llm or get_llm()
        self.sessions = sessions or SessionStore()

    # ---------------------------------------------------------------- public
    def ask(self, question: str, session_id: str | None = None, style: str = "brief",
            doc_ids: list[str] | None = None, on_event: Callable[[str, dict], None] | None = None,
            save: bool = True, lang: str | None = None) -> dict:
        from .translate import to_english
        from .verify import verify_answer

        t_all = time.perf_counter()
        timings: dict[str, float] = {}
        emit = on_event or (lambda *_: None)
        style = style if style in STYLES else "brief"
        lang = lang if lang in REPLY_LANGUAGES else None
        question = (question or "").strip()
        sid = session_id or SessionStore.new_id()

        # 1. understanding (local; non-Latin scripts: + one tiny cached translation call, the only exception to
        #    the one-call rule)
        emit("stage", {"stage": "understanding", "status": "start"})
        t = time.perf_counter()
        session = self.sessions.load(sid)
        history = session["turns"]
        translation = to_english(question, self.llm) if question else None
        base_q = translation["english"] if translation else question
        rq, follow = retrieval_query_for(base_q, history)
        extra = [question] if translation else []
        timings["understanding"] = (time.perf_counter() - t) * 1000
        emit("stage", {"stage": "understanding", "status": "done", "ms": round(timings["understanding"], 1),
                       "follow_up": follow, "retrieval_query": rq,
                       "translated_query": translation["english"] if translation else None})

        # 2. retrieval (local)
        ret = self._retrieve(rq, extra, doc_ids, timings, emit) if question else \
            {"results": [], "latency_ms": {}, "query": rq}
        sources = _source_label(ret["results"][:5])
        coverage = coverage_signal(sources)
        library = library_text(self.index.docs, doc_ids)
        emit("found", {"pages": len({(s["doc_id"], s.get("page")) for s in sources if s.get("page")}),
                       "passages": len(sources), "documents": len({s["doc_id"] for s in sources})})

        # 3. writing: ONE Gemini call (or the local extractive fallback)
        emit("stage", {"stage": "writing", "status": "start"})
        t = time.perf_counter()
        out, llm_meta = self._write(question, history, sources, style, coverage, library, lang)
        timings["writing"] = (time.perf_counter() - t) * 1000
        emit("stage", {"stage": "writing", "status": "done", "ms": round(timings["writing"], 1),
                       "model": llm_meta["model"], "cached": llm_meta["cached"], "fallback": llm_meta["fallback"]})

        # 4. verifying (local)
        emit("stage", {"stage": "verifying", "status": "start"})
        t = time.perf_counter()
        if out is None:
            out, banner = self._fallback(question, rq, sources, llm_meta.get("retry_at"))
            llm_meta["banner"] = banner
        ver = verify_answer(self.index, out["grounded"], sources)
        timings["verifying"] = (time.perf_counter() - t) * 1000
        emit("stage", {"stage": "verifying", "status": "done", "ms": round(timings["verifying"], 1),
                       "faithfulness": ver["faithfulness"]})

        # 5. second-chance retrieval (only when nothing was grounded and the model's query is clearly different)
        second = self._second_pass(question, history, style, doc_ids, rq, out, ver, sources, llm_meta, library,
                                   timings, emit, lang)
        xray2 = None
        if second and second.get("used"):
            st = second.pop("_state")
            out, sources, coverage, ver, xray2 = st["out"], st["sources"], st["coverage"], st["ver"], st["xray"]
            llm_meta = {**st["llm_meta"], "first_model": llm_meta.get("model")}
        elif second:
            second.pop("_state", None)

        general = [{"text": g["text"]} for g in out["general"] if g.get("text", "").strip()]
        general += [{"text": m["text"], "warning": m["warning"]} for m in ver["moved_to_general"]]
        is_chat = out.get("intent") == "small_talk"
        answer = {
            "grounded": ver["grounded"],
            "general": general,
            "general_label": None if (is_chat or llm_meta["fallback"]) else (GENERAL_LABEL if general else None),
            "needs_clarification": out.get("needs_clarification") or None,
            "clarify_options": (out.get("clarify_options") or [])[:4] if out.get("needs_clarification") else [],
            "follow_ups": [f for f in out.get("follow_ups") or [] if f.strip()][:3],
            "banner": llm_meta["banner"],
            "key_facts": verified_key_facts(out.get("key_facts") or [], ver["grounded"]),
        }
        for g in answer["grounded"]:
            emit("sentence", {"layer": "grounded", **g})
        for g in answer["general"]:
            emit("sentence", {"layer": "general", "label": answer["general_label"], **g})
        emit("key_facts", {"key_facts": answer["key_facts"]})
        emit("follow_ups", {"follow_ups": answer["follow_ups"], "needs_clarification": answer["needs_clarification"],
                            "clarify_options": answer["clarify_options"]})

        timings["total"] = (time.perf_counter() - t_all) * 1000
        docs = self.index.docs
        result = {
            "session_id": sid, "turn": len(history) + 1, "question": question, "style": style,
            "intent": out.get("intent"), "language": out.get("language"),
            "standalone_query": out.get("standalone_query") or rq, "retrieval_query": rq,
            "translation": translation, "follow_up_detected": follow, "answer": answer,
            "faithfulness": ver["faithfulness"], "verification": ver["stats"] | {"thresholds": ver["thresholds"]},
            "coverage": coverage, "second_pass": second,
            "sources": [{"label": s["label"], "chunk_id": s["chunk_id"], "doc_id": s["doc_id"],
                         "doc_title": docs.get(s["doc_id"], {}).get("title", s["doc_id"]), "type": s["type"],
                         "page": s.get("page"), "heading_path": s.get("heading_path"), "text": s["text"],
                         "char_start": s.get("char_start"), "char_end": s.get("char_end"),
                         "figure_id": s.get("figure_id"),
                         "image_url": f"/api/figures/{s['figure_id']}.png" if s.get("figure_id") else None,
                         "score": s.get("score"), "trace": s.get("trace")} for s in sources],
            "xray": {"first": _xray(ret), "second": xray2},
            "llm": {k: v for k, v in llm_meta.items() if k != "retry_at"},
            "timings_ms": {k: round(v, 1) for k, v in timings.items()},
        }
        if save:
            session["turns"].append({
                "question": question, "retrieval_query": rq, "standalone_query": result["standalone_query"],
                "intent": result["intent"], "language": result["language"], "style": style,
                "answer_text": " ".join([g["text"] for g in answer["grounded"]] + [g["text"] for g in general]),
                "sources": [s["chunk_id"] for s in sources], "model": llm_meta["model"],
                "fallback": llm_meta["fallback"], "faithfulness": ver["faithfulness"],
                "second_pass": bool(second and second.get("used")),
                "result": _slim_result(result),
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
            from .chats import DEFAULT_TITLE, make_title
            if session.get("title_source") != "user" and (not session.get("title") or session["title"] == DEFAULT_TITLE):
                session["title"] = make_title(question)
                session["title_source"] = "auto"
            session["updated"] = session["turns"][-1]["ts"]
            self.sessions.save(session)
        emit("done", result)
        return result

    def is_cached(self, question: str, style: str = "brief", doc_ids=None, history=None) -> bool:
        """Would this (first) turn be served from the disk cache? Local only: used for budget estimates."""
        from .translate import cached_english, needs_translation
        base = question
        extra = []
        if needs_translation(question):
            base = cached_english(question, self.llm)
            if base is None:
                return False
            extra = [question]
        rq, _ = retrieval_query_for(base, history or [])
        sources = _source_label(self.retriever.search(rq, mode="hybrid_rerank", k=5, doc_ids=doc_ids,
                                                      extra_queries=extra)["results"])
        prompt, images = self._prepare(question, history or [], sources, style, coverage_signal(sources),
                                       library_text(self.index.docs, doc_ids))
        return self.llm.cached(prompt, system=SYSTEM, schema=AnswerOutFacts, images=images, image_policy="optional",
                               tag="answer") is not None or self._legacy_hit(prompt, images) is not None

    # ---------------------------------------------------------------- internals
    def _retrieve(self, rq, extra, doc_ids, timings, emit):
        stage_order = ["searching", "fusing", "re-ranking"]
        n_docs = len(doc_ids) if doc_ids else len(self.index.docs)
        pool = self.retriever.params["hybrid_rerank"]["rerank_pool"]
        emit("stage", {"stage": "searching", "status": "start", "docs": n_docs})

        def on_stage(name, ms):
            timings[name] = ms
            emit("stage", {"stage": name, "status": "done", "ms": round(ms, 1)})
            nxt = stage_order.index(name) + 1 if name in stage_order else None
            if nxt is not None and nxt < len(stage_order):
                emit("stage", {"stage": stage_order[nxt], "status": "start",
                               **({"passages": pool} if stage_order[nxt] == "re-ranking" else {})})

        return self.retriever.search(rq, mode="hybrid_rerank", k=XRAY_POOL, doc_ids=doc_ids, on_stage=on_stage,
                                     extra_queries=extra)

    def _write(self, question, history, sources, style, coverage, library, lang=None):
        meta = {"model": None, "cached": False, "fallback": False, "banner": None, "error": None}
        try:
            out, res = self._generate(question, history, sources, style, coverage, library, lang)
            meta.update(model=res.model, cached=res.cached, ms=round(res.ms, 1))
        except (QuotaExhausted, LLMError) as e:
            out = None
            meta.update(fallback=True, error=type(e).__name__, retry_at=getattr(e, "retry_at", None))
        except Exception as e:  # noqa: BLE001 - never show a raw error
            out = None
            meta.update(fallback=True, error=f"{type(e).__name__}: {str(e)[:120]}")
        return out, meta

    def _second_pass(self, question, history, style, doc_ids, rq, out, ver, sources, llm_meta, library,
                     timings, emit, lang=None) -> dict | None:
        """Second-chance retrieval. Runs only if the grounded layer is empty, the intent is a document question /
        follow-up and the model's standalone_query differs meaningfully from what was searched. Re-retrieves with
        it; only if the new top re-rank score beats the old one by SECOND_PASS_MARGIN makes ONE more answer call.
        Skipped when the remaining daily budget is below SECOND_PASS_MIN_BUDGET."""
        from .verify import verify_answer

        sq = (out.get("standalone_query") or "").strip()
        if llm_meta.get("fallback") or ver["grounded"] or out.get("intent") not in ("doc_question", "follow_up") \
                or not sq:
            return None
        if not query_differs(sq, rq):
            return {"triggered": False, "used": False, "query": sq, "reason": "the model's query matches the search"}
        left = self.llm.budget()["remaining_today"]
        if left < config.SECOND_PASS_MIN_BUDGET:
            return {"triggered": False, "used": False, "query": sq,
                    "reason": f"daily budget low ({left} < {config.SECOND_PASS_MIN_BUDGET})"}
        emit("stage", {"stage": "second pass", "status": "start", "query": sq})
        t = time.perf_counter()
        ret2 = self.retriever.search(sq, mode="hybrid_rerank", k=XRAY_POOL, doc_ids=doc_ids)
        sources2 = _source_label(ret2["results"][:5])
        old_top, new_top = _top_rerank(sources), _top_rerank(sources2)
        margin = config.SECOND_PASS_MARGIN
        info = {"triggered": True, "used": False, "query": sq, "old_top": old_top, "new_top": new_top,
                "margin": margin, "second_call": False}
        same = {s["chunk_id"] for s in sources2} == {s["chunk_id"] for s in sources}
        if new_top is None or same or (old_top is not None and new_top < old_top + margin):
            info["reason"] = "no clearly better passages"
        else:
            cov2 = coverage_signal(sources2)
            out2, meta2 = self._write(question, history, sources2, style, cov2, library, lang)
            info["second_call"] = not meta2["fallback"]
            if out2 is None:
                info["reason"] = "second answer call unavailable"
            else:
                ver2 = verify_answer(self.index, out2["grounded"], sources2)
                if ver2["grounded"]:
                    info.update(used=True, reason="better passages found with the model's query")
                    info["_state"] = {"out": out2, "sources": sources2, "coverage": cov2, "ver": ver2,
                                      "llm_meta": meta2, "xray": _xray(ret2)}
                else:
                    info["reason"] = "second answer had no verified sentence"
        timings["second pass"] = (time.perf_counter() - t) * 1000
        emit("stage", {"stage": "second pass", "status": "done", "ms": round(timings["second pass"], 1),
                       **{k: v for k, v in info.items() if k != "_state"}})
        return info

    def _prepare(self, question, history, sources, style, coverage, library="", lang=None):
        images, image_labels = [], {}
        for s in sources:
            if s["type"] == "figure":
                b = _image_bytes(s.get("image_path"))
                if b:
                    images.append(b)
                    image_labels[s["label"]] = len(images)
        return build_prompt(question, history, sources, self.index.docs, style, coverage, image_labels,
                            library, lang), images

    def _legacy_hit(self, prompt, images):
        """An identical answer call cached with the Part 2-3 schema (no key_facts) -> (value, model) or None.
        Reusing it keeps the rule "never pay for the same call twice" across the schema change; such answers just
        have no key-fact tiles."""
        lookup = getattr(self.llm, "_lookup", None)
        if lookup is None or self.llm.cached(prompt, system=SYSTEM, schema=AnswerOutFacts, images=images,
                                             image_policy="optional", tag="answer") is not None:
            return None
        return lookup(prompt, images or [], AnswerOut, SYSTEM_V1, "answer", "optional")

    def _generate(self, question, history, sources, style, coverage, library="", lang=None):
        from types import SimpleNamespace

        prompt, images = self._prepare(question, history, sources, style, coverage, library, lang)
        legacy = self._legacy_hit(prompt, images)
        if legacy is not None:
            res = SimpleNamespace(value=legacy[0], model=legacy[1], cached=True, ms=0.0)
        else:
            res = self.llm.call(prompt, system=SYSTEM, schema=AnswerOutFacts, images=images, image_policy="optional",
                                tag="answer")
        out = AnswerOut.coerce(res.value)
        return out, res

    def _fallback(self, question: str, rq: str, sources: list[dict], retry_at: float | None):
        """Local extractive answer from the top re-ranked sentences (no Gemini)."""
        from .retrieve import rerank_scores
        from .verify import units_for

        when = retry_at or self.llm.next_available_at()
        wait = humanize_wait(when - time.time()) if when else "a while"
        banner = FALLBACK_BANNER
        cands = []
        for s in sources[:3]:
            ch = self.index.chunk(s["chunk_id"]) if s["chunk_id"] in self.index.pos else s
            for u in units_for(ch, self.index.docs.get(ch["doc_id"])):
                cands.append((s["label"], u["text"]))
        picked = []
        if cands and content_words(question):
            if script_of(question) == "latin":
                sc = rerank_scores(rq, [t for _, t in cands], keys=[f"fb:{lab}:{t[:80]}" for lab, t in cands])
                ranked = sorted(zip(sc, cands), key=lambda x: -x[0])
                picked = [c for s, c in ranked if s >= 0.0][:3]
            else:   # the English cross-encoder cannot read this script: show the best passage's lead sentences
                lab = sources[0]["label"]
                picked = [c for c in cands if c[0] == lab][:2]
        grounded = [{"text": t, "english": t, "citations": [lab]} for lab, t in picked]
        general = []
        if not grounded:
            general = [{"text": f"We're getting a lot of questions right now, and I couldn't find a passage in your "
                                f"documents that answers this directly. Please try again in {wait}."}]
        out = {"intent": "doc_question" if grounded else "general", "standalone_query": rq, "language": "en",
               "grounded": grounded, "general": general, "follow_ups": self._starter_questions(sources),
               "needs_clarification": "", "clarify_options": []}
        return out, banner

    def _starter_questions(self, sources) -> list[str]:
        from .cards import load_card
        for s in sources[:1]:
            card = load_card(s["doc_id"])
            if card and card.get("card"):
                return card["card"].get("starter_questions", [])[:3]
        return []
