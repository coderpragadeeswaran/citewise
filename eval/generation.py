"""Generation evaluation (TEST split by default), budget-aware and resumable.

Each question is asked once in a fresh session (style "brief") through the real engine: local retrieval, ONE
Gemini call, local verification. Cached answers are free, so reruns only pay for questions not answered yet.

Metrics
  correctness        normalized must_include coverage over the answer text (grounded + their English renderings +
                     general), answerable questions
  faithfulness       share of grounded sentences that verification labels "supported"
  citation precision share of the model's original citations whose cited source supports the sentence
  auto-correction    share of grounded sentences whose citation was repaired by local verification
  grounding honesty  unanswerable questions: no grounded/cited sentence AND a labeled general-knowledge layer
                     (never refuses, never fakes a citation)
  language match     multilingual questions: the reply is in the user's language and script
"""
from __future__ import annotations

import re
import sys
import time
from collections import defaultdict

from app.textnorm import must_include_coverage, script_of

ROMAN_MARKERS = {
    "ta-Latn": {"enna", "epdi", "eppadi", "irukku", "illa", "venum", "pannanum", "pannunga", "la", "da", "thaan",
                "romba", "aana", "aagum", "sollunga", "unga", "naan", "ungal", "kammi", "kammiya", "irundha"},
    "hi-Latn": {"hai", "hain", "kya", "nahi", "nahin", "ka", "ki", "ke", "se", "mein", "me", "toh", "aap", "aur",
                "kitna", "kitne", "karna", "sakte", "hota", "liye", "par", "tak"},
}


def language_ok(expected: str, text: str, reported: str | None) -> bool:
    sc = script_of(text)
    if expected == "ta":
        return sc == "tamil"
    if expected == "hi":
        return sc == "devanagari"
    if expected in ROMAN_MARKERS:
        words = set(re.findall(r"[a-z]+", text.lower()))
        return sc == "latin" and (len(words & ROMAN_MARKERS[expected]) >= 2
                                  or (reported or "").lower().startswith(expected[:2]) and "latn" in (reported or "").lower())
    return sc == "latin"


def pick(qs: list[dict], limit: int | None) -> list[dict]:
    """Deterministic round-robin over (set, language group, type) so a small --limit still covers every question
    type and the multilingual questions."""
    if not limit or limit >= len(qs):
        return qs
    groups = defaultdict(list)
    for q in qs:
        groups[(q["set"], q.get("language", "en") != "en", q["type"])].append(q)
    keys = sorted(groups)
    out = []
    while len(out) < limit:
        for k in keys:
            if groups[k] and len(out) < limit:
                out.append(groups[k].pop(0))
    return out


def _mean(v):
    v = [x for x in v if x is not None]
    return round(sum(v) / len(v), 3) if v else None


def aggregate(rows: list[dict]) -> dict:
    ans = [r for r in rows if r["type"] != "unanswerable"]
    una = [r for r in rows if r["type"] == "unanswerable"]
    multi = [r for r in rows if r["language"] != "en"]
    return {
        "n": len(rows), "n_answerable": len(ans), "n_unanswerable": len(una),
        "correctness": _mean([r["correctness"] for r in ans]),
        "correctness_grounded_only": _mean([r["correctness_grounded"] for r in ans]),
        "faithfulness": _mean([r["faithfulness"] for r in rows]),
        "citation_precision": _mean([r["citation_precision"] for r in rows]),
        "auto_correction_rate": _mean([r["auto_correction_rate"] for r in rows]),
        "grounding_honesty": _mean([1.0 if r["honest"] else 0.0 for r in una]),
        "language_match": _mean([1.0 if r["language_ok"] else 0.0 for r in multi]),
        "n_multilingual": len(multi),
        "fallback_answers": sum(r["fallback"] for r in rows),
        "second_pass_used": sum(r.get("second_pass", False) for r in rows),
        "second_pass_tried": sum(r.get("second_pass_tried", False) for r in rows),
    }


def run_generation(split="test", types=None, limit=25, sets=("main", "realistic"), force=False, log=print):
    from app.answer import Engine
    from eval.run_eval import load_questions

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    qs = pick(load_questions(types, None, split, sets), limit)
    eng = Engine()
    eng.llm.discover()
    b = eng.llm.budget()
    log(f"Generation eval on {split.upper()}: {len(qs)} questions (limit {limit}); checking the cache...")
    cached = {q["id"]: eng.is_cached(q["question"]) for q in qs}
    est = sum(not c for c in cached.values())
    log(f"Estimated Gemini calls: {est} (+ retries if a model is busy) | {len(qs) - est} cached (free) | "
        f"remaining daily budget: {b['remaining_today']}/{b['daily_limit']} | models usable: "
        f"{sum(m['status'] == 'ok' for m in b['models'])}/{len(b['models'])}")
    room = b["remaining_today"] - 5   # keep a small safety margin
    if est > room and not force:
        keep, n_new = [], 0
        for q in qs:
            if cached[q["id"]] or n_new < max(0, room):
                keep.append(q)
                n_new += not cached[q["id"]]
        log(f"Budget: running {len(keep)} questions now ({n_new} new calls); rerun later for the rest "
            f"(cached answers are free), or pass --yes to ignore the margin.")
        qs = keep
    rows = []
    t0 = time.time()
    for n, q in enumerate(qs, 1):
        r = eng.ask(q["question"], style="brief", save=False)
        a = r["answer"]
        g_text = " ".join([g["text"] + " " + (g.get("english") or "") for g in a["grounded"]])
        all_text = g_text + " " + " ".join(x["text"] for x in a["general"])
        ver = r["verification"]
        reply_text = " ".join([g["text"] for g in a["grounded"]] + [x["text"] for x in a["general"]])
        row = {"id": q["id"], "set": q["set"], "type": q["type"], "language": q.get("language", "en"),
               "question": q["question"], "intent": r["intent"], "reply_language": r["language"],
               "correctness": must_include_coverage(all_text, q["must_include"]) if q["must_include"] else None,
               "correctness_grounded": must_include_coverage(g_text, q["must_include"]) if q["must_include"] else None,
               "faithfulness": r["faithfulness"],
               "citation_precision": (ver["citations_supported"] / ver["citations_in"]) if ver["citations_in"] else None,
               "auto_correction_rate": (ver["auto_corrected"] / ver["grounded_in"]) if ver["grounded_in"] else None,
               "n_grounded": len(a["grounded"]), "n_general": len(a["general"]),
               "n_moved": sum(bool(x.get("warning")) for x in a["general"]),
               "honest": (not a["grounded"]) and bool(a["general"]) and a["general_label"] == "Not from your documents",
               "language_ok": language_ok(q.get("language", "en"), reply_text, r["language"]),
               "model": r["llm"]["model"], "cached": r["llm"]["cached"], "fallback": r["llm"]["fallback"],
               "second_pass": bool(r.get("second_pass") and r["second_pass"].get("used")),
               "second_pass_tried": bool(r.get("second_pass") and r["second_pass"].get("triggered")),
               "translated": (r.get("translation") or {}).get("english"),
               "ms": r["timings_ms"]["total"],
               "answer": {"grounded": [{"text": g["text"], "status": g["status"],
                                        "citations": [c["label"] for c in g["citations"]],
                                        "auto_corrected": g.get("auto_corrected")} for g in a["grounded"]],
                          "general": [x["text"] for x in a["general"]]}}
        rows.append(row)
        log(f"  [{n}/{len(qs)}] {q['id']:4s} {q['type']:12s} {q.get('language', 'en'):7s} "
            f"corr={row['correctness'] if row['correctness'] is None else round(row['correctness'], 2)} "
            f"faith={row['faithfulness']} grounded={row['n_grounded']} general={row['n_general']} "
            f"model={row['model']}{' (cache)' if row['cached'] else ''}{' FALLBACK' if row['fallback'] else ''}")
    by_type, by_set = defaultdict(list), defaultdict(list)
    for r in rows:
        by_type[r["type"]].append(r)
        by_set[r["set"]].append(r)
    rep = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "split": split, "n": len(rows), "limit": limit,
           "estimated_calls": est, "seconds": round(time.time() - t0, 1),
           "overall": aggregate(rows), "by_set": {k: aggregate(v) for k, v in sorted(by_set.items())},
           "by_type": {k: aggregate(v) for k, v in sorted(by_type.items())},
           "budget_after": {k: v for k, v in eng.llm.budget().items() if k in ("used_today", "remaining_today",
                                                                              "active_model", "cache")},
           "rows": rows}
    o = rep["overall"]
    log(f"Overall: correctness {o['correctness']} | faithfulness {o['faithfulness']} | citation precision "
        f"{o['citation_precision']} | auto-correction {o['auto_correction_rate']} | grounding honesty "
        f"{o['grounding_honesty']} | language match {o['language_match']} | fallbacks {o['fallback_answers']}")
    return rep


def generation_markdown(g: dict) -> list[str]:
    def f(v):
        return "-" if v is None else f"{v:.3f}"

    cols = ("correctness", "faithfulness", "citation_precision", "auto_correction_rate", "grounding_honesty",
            "language_match")
    head = "| Slice | n | Correctness | Faithfulness | Citation precision | Auto-correction | Grounding honesty | Language match |"
    L = ["# Generation evaluation", "",
         f"Generated {g['generated_at']} | **split: {g['split'].upper()}** | {g['n']} questions (limit {g['limit']}, "
         f"round-robin over set x language x type) | fallback answers: {g['overall']['fallback_answers']}", "",
         "Correctness = normalized must_include coverage of the answer; faithfulness = share of grounded sentences "
         "verified as supported; citation precision = share of the model's original citations that support their "
         "sentence; auto-correction = share of grounded sentences whose citation was repaired locally; grounding "
         "honesty (unanswerable) = no grounded sentence AND a labeled general-knowledge layer; language match = "
         "reply in the user's language/script (multilingual questions).", "", "## Overall and by set", "", head,
         "|---|---|---|---|---|---|---|---|"]

    def row(name, a):
        return f"| {name} | {a['n']} | " + " | ".join(f(a[c]) for c in cols) + " |"
    L.append(row("all", g["overall"]))
    for k, v in g["by_set"].items():
        L.append(row(k, v))
    L += ["", "## By question type", "", head, "|---|---|---|---|---|---|---|---|"]
    for k, v in g["by_type"].items():
        L.append(row(k, v))
    L += ["", "## Per question", "", "| id | type | lang | correctness | faithfulness | grounded | general | model |",
          "|---|---|---|---|---|---|---|---|"]
    for r in g["rows"]:
        L.append(f"| {r['id']} | {r['type']} | {r['language']} | {f(r['correctness'])} | {f(r['faithfulness'])} | "
                 f"{r['n_grounded']} | {r['n_general']} | {r['model']}{' (cache)' if r['cached'] else ''}"
                 f"{' FALLBACK' if r['fallback'] else ''} |")
    return L
