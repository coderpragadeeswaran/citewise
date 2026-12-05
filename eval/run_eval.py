"""Evaluation.

    python eval/run_eval.py --retrieval                    # TEST split, main + realistic sets, 4 modes + Part 1 baseline
    python eval/run_eval.py --retrieval --split dev        # dev split (what tuning sees)
    python eval/run_eval.py --generate [--limit 25] [--types figure,scanned] [--set realistic]   # Gemini, TEST split
    python eval/run_eval.py --retrieval --types keyword_code --limit 5                          # small subsets

Relevance: a retrieved chunk is relevant to an evidence item if it contains the evidence string
(case/whitespace-normalized) or is the evidence figure chunk (figure id).
Retrieval metrics (answerable questions only):
  Recall@k   = share of a question's evidence items covered by the top-k chunks (averaged over questions)
  MRR@10     = 1 / rank of the first relevant chunk within the top 10 (0 if none)
  AnswerCov@5 = share of must_include facts found in the top-5 chunk text after normalization (app/textnorm.py:
               case, punctuation, unit synonyms d/day/days, hrs/hours, %, number words, thousand separators, ₹/Rs/INR/$)
Final numbers are reported on the TEST split only (data/eval/splits.json). Tuning lives in eval/tune.py (DEV only).
Writes eval/results.json + eval/results.md (subset runs write results_subset.*).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.textnorm import must_include_coverage, normalize  # noqa: E402

KS = (1, 3, 5)
TYPE_ORDER = ["factual", "numeric", "exception", "multi_hop", "paraphrase", "keyword_code", "figure", "scanned",
              "unanswerable"]
FIG_ID = re.compile(r"^[a-z0-9_]+_fig\d+$")
SET_FILES = {"main": "questions.jsonl", "realistic": "questions_realistic.jsonl"}
OUT = ROOT / "eval"


def norm(s: str) -> str:
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[‐-―]", "-", s)
    return re.sub(r"\s+", " ", s).strip()


def evidence_hits(chunk: dict, evidence: list[str]) -> set[int]:
    """Indices of evidence items this chunk satisfies."""
    hits = set()
    txt = None
    for j, ev in enumerate(evidence):
        if FIG_ID.match(ev):
            if chunk.get("figure_id") == ev or chunk.get("chunk_id") == ev or chunk.get("id") == ev:
                hits.add(j)
        else:
            if txt is None:
                txt = norm(chunk["text"])
            if norm(ev) in txt:
                hits.add(j)
    return hits


def score_question(results: list[dict], evidence: list[str], must_include: list[str] | None = None) -> dict:
    per_rank = [evidence_hits(r, evidence) for r in results]
    out = {"answer_cov@5": must_include_coverage(" ".join(r["text"] for r in results[:5]), must_include or [])}
    for k in KS:
        covered = set().union(*per_rank[:k]) if per_rank[:k] else set()
        out[f"recall@{k}"] = len(covered) / len(evidence)
    first = next((i + 1 for i, h in enumerate(per_rank[:10]) if h), None)
    out["mrr@10"] = 1.0 / first if first else 0.0
    out["first_relevant_rank"] = first
    return out


# ============================================================================ questions + splits


def load_splits() -> dict:
    p = config.EVAL_DIR / "splits.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def load_questions(types: list[str] | None = None, limit: int | None = None, split: str = "all",
                   sets: tuple[str, ...] = ("main", "realistic")) -> list[dict]:
    qs = []
    for s in sets:
        p = config.EVAL_DIR / SET_FILES[s]
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                q = json.loads(line)
                q["set"] = s
                q.setdefault("language", "en")
                qs.append(q)
    if split in ("dev", "test"):
        ids = set(load_splits().get(split, []))
        if not ids:
            raise SystemExit("data/eval/splits.json missing: run python scripts/make_splits.py")
        qs = [q for q in qs if q["id"] in ids]
    if types:
        qs = [q for q in qs if q["type"] in types]
    return qs[:limit] if limit else qs


# ============================================================================ retrieval eval


def pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    v = sorted(vals)
    i = min(len(v) - 1, max(0, round(p / 100 * (len(v) - 1))))
    return round(v[i], 1)


def aggregate(rows: list[dict]) -> dict:
    def mean(rs, key):
        return round(sum(r[key] for r in rs) / len(rs), 4) if rs else None

    metrics = [f"recall@{k}" for k in KS] + ["mrr@10", "answer_cov@5"]
    by_type, by_set = defaultdict(list), defaultdict(list)
    for r in rows:
        by_type[r["type"]].append(r)
        by_set[r["set"]].append(r)
    return {
        "overall": {m: mean(rows, m) for m in metrics} | {"n": len(rows)},
        "by_set": {s: ({m: mean(v, m) for m in metrics} | {"n": len(v)}) for s, v in sorted(by_set.items())},
        "by_type": {t: ({m: mean(by_type[t], m) for m in metrics} | {"n": len(by_type[t])})
                    for t in TYPE_ORDER if t in by_type},
    }


def translations(questions: list[dict], log=print) -> dict[str, str]:
    """Part 3 F4: English translations of non-Latin-script questions (one tiny cached Gemini call each, the same
    path the app uses). Quota out -> the original question is searched alone."""
    from app.llm import get_llm
    from app.translate import needs_translation, to_english

    todo = [q for q in questions if needs_translation(q["question"])]
    if not todo:
        return {}
    llm = get_llm()
    out = {}
    for q in todo:
        tr = to_english(q["question"], llm)
        if tr:
            out[q["id"]] = tr["english"]
    log(f"  translated {len(out)}/{len(todo)} non-Latin-script questions (cached calls are free)")
    return out


def run_modes(retr, questions: list[dict], modes: dict[str, tuple[str, dict | None]], log=print) -> dict:
    """modes: label -> (mode, params override). Returns {label: {...aggregates, latency, rows}}."""
    answerable = [q for q in questions if q["type"] != "unanswerable"]
    out = {}
    from app.retrieve import _rerank_cache
    trans = translations(answerable, log)
    for label, (mode, params) in modes.items():
        _rerank_cache.clear()   # cold cache per mode, so latency is not flattered by earlier modes
        rows, lat = [], defaultdict(list)
        use_tr = (params or {}).get("translate", True)
        for q in answerable:
            en = trans.get(q["id"]) if use_tr else None
            res = retr.search(en or q["question"], mode=mode, k=10, params=params,
                              extra_queries=[q["question"]] if en else None)
            sc = score_question(res["results"], q["evidence"], q.get("must_include"))
            for kk, v in res["latency_ms"].items():
                lat[kk].append(v)
            rows.append({"id": q["id"], "set": q["set"], "type": q["type"], "language": q.get("language", "en"),
                         **sc, "top5": [r["chunk_id"] for r in res["results"][:5]],
                         "pinned": [r["chunk_id"] for r in res["results"][:5] if r["trace"].get("pinned")],
                         "translated": en})
        agg = aggregate(rows)
        agg["latency_ms"] = {kk: {"p50": pct(v, 50), "p95": pct(v, 95), "mean": round(sum(v) / len(v), 1)}
                             for kk, v in lat.items()}
        agg["rows"] = rows
        out[label] = agg
        o = agg["overall"]
        log(f"  {label:22s} R@1 {o['recall@1']:.3f}  R@3 {o['recall@3']:.3f}  R@5 {o['recall@5']:.3f}  "
            f"MRR@10 {o['mrr@10']:.3f}  AnsCov@5 {o['answer_cov@5']:.3f}  p50 {agg['latency_ms']['total_ms']['p50']} ms")
    return out


def run_retrieval(mode_names: list[str], split: str, types=None, limit=None, baseline: bool = True) -> dict:
    from app.index import Index
    from app.retrieve import PART1_PARAMS, Retriever, warm_up

    qs = load_questions(types, limit, split)
    idx = Index.load()
    retr = Retriever(idx)
    stats = idx.stats()
    warm_up(idx)
    retr.search("warm up", mode="hybrid_rerank", k=5)
    n_ans = sum(q["type"] != "unanswerable" for q in qs)
    print(f"Index: {stats}")
    print(f"Split '{split}': {len(qs)} questions, {n_ans} answerable "
          f"(main {sum(q['set'] == 'main' and q['type'] != 'unanswerable' for q in qs)}, "
          f"realistic {sum(q['set'] == 'realistic' and q['type'] != 'unanswerable' for q in qs)})")
    print(f"Params: {retr.params}")
    modes = {m: (m, None) for m in mode_names}
    if baseline and "hybrid_rerank" in mode_names:
        modes["part1_hybrid_rerank"] = ("hybrid_rerank", PART1_PARAMS)
    res = run_modes(retr, qs, modes)
    return {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "split": split, "index": stats,
            "params": retr.params, "part1_params": PART1_PARAMS, "n_questions": n_ans,
            "filters": {"types": types, "limit": limit}, "modes": res}


# ============================================================================ results files


def load_results(stem="results") -> dict:
    p = OUT / f"{stem}.json"
    if not p.exists():
        return {}
    d = json.loads(p.read_text(encoding="utf-8"))
    if "modes" in d and "retrieval" not in d:      # Part 1 flat format
        d = {"retrieval_part1": d}
    return d


def save_results(d: dict, stem="results"):
    (OUT / f"{stem}.json").write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    (OUT / f"{stem}.md").write_text(render_markdown(d), encoding="utf-8")
    print(f"Wrote {OUT / (stem + '.json')} and {OUT / (stem + '.md')}")


def _f(v):
    return "-" if v is None else f"{v:.3f}"


def retrieval_markdown(r: dict) -> list[str]:
    s = r["index"]
    modes = list(r["modes"])
    L = ["# Retrieval evaluation", "",
         f"Generated {r['generated_at']} | **split: {r['split'].upper()}** | {r['n_questions']} answerable questions | "
         f"{s['documents']} docs, {s['chunks']} chunks ({s['figure_chunks']} figure, {s['ocr_chunks']} OCR) | "
         f"embeddings `{s['embed_model']}`", "",
         f"Tuned params (dev split): `{json.dumps(r['params'])}`  ",
         f"`part1_hybrid_rerank` = Part 1 settings on the same split: `{json.dumps(r['part1_params'])}`", "",
         "Recall@k = share of evidence items in the top-k; MRR@10 = reciprocal rank of the first relevant chunk; "
         "AnswerCov@5 = share of must_include facts in the top-5 text after normalization; p50 = median end-to-end "
         "retrieval latency on CPU.", ""]

    def table(title, pick):
        rows = ["", f"## {title}", "", "| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |",
                "|---|---|---|---|---|---|---|---|"]
        for m in modes:
            o = pick(r["modes"][m])
            if not o:
                continue
            rows.append(f"| {m} | {o['n']} | {_f(o['recall@1'])} | {_f(o['recall@3'])} | {_f(o['recall@5'])} | "
                        f"{_f(o['mrr@10'])} | {_f(o['answer_cov@5'])} | {r['modes'][m]['latency_ms']['total_ms']['p50']} |")
        return rows

    L += table("Main set", lambda a: a["by_set"].get("main"))
    L += table("Realistic-user set", lambda a: a["by_set"].get("realistic"))
    L += table("Combined (main + realistic)", lambda a: a["overall"])
    for metric, title in (("mrr@10", "MRR@10"), ("recall@5", "Recall@5")):
        L += ["", f"## {title} by question type (combined)", "",
              "| Type | n | " + " | ".join(modes) + " |", "|---|---|" + "---|" * len(modes)]
        types = r["modes"][modes[0]]["by_type"]
        for t in types:
            L.append(f"| {t} | {types[t]['n']} | " + " | ".join(_f(r["modes"][m]["by_type"][t][metric])
                                                         for m in modes) + " |")
    if "hybrid_rerank" in r["modes"]:
        lat = r["modes"]["hybrid_rerank"]["latency_ms"]
        L += ["", "## Latency per stage (hybrid_rerank, CPU)", "", "| Stage | p50 ms | p95 ms |", "|---|---|---|"]
        for kk in ("bm25_ms", "dense_ms", "fusion_ms", "rerank_ms", "total_ms"):
            if kk in lat:
                L.append(f"| {kk[:-3]} | {lat[kk]['p50']} | {lat[kk]['p95']} |")
        rows = r["modes"]["hybrid_rerank"]["rows"]
        miss = [x["id"] for x in rows if x["recall@5"] < 1]
        pinned = [x["id"] for x in rows if x["pinned"]]
        L += ["", f"Incomplete Recall@5 under hybrid_rerank: {', '.join(miss) or 'none'}  ",
              f"Questions where an exact-match pin is in the top-5: {', '.join(pinned) or 'none'}"]
    return L


def render_markdown(d: dict) -> str:
    L = []
    if "retrieval" in d:
        L += retrieval_markdown(d["retrieval"])
    if "generation" in d:
        from eval.generation import generation_markdown
        L += [""] + generation_markdown(d["generation"])
    return "\n".join(L) + "\n"


# ============================================================================ CLI


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from app.retrieve import MODES
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieval", action="store_true", help="retrieval evaluation (local, no Gemini)")
    ap.add_argument("--generate", action="store_true", help="answer-generation evaluation (Gemini, budget-aware)")
    ap.add_argument("--split", default="test", choices=["test", "dev", "all"])
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--types", default="", help="comma-separated question types, e.g. figure,scanned")
    ap.add_argument("--set", default="", choices=["", "main", "realistic"], help="only one question set")
    ap.add_argument("--limit", type=int, default=None, help="only the first N (filtered) questions")
    ap.add_argument("--yes", action="store_true", help="--generate: run even if the estimate exceeds the budget")
    args = ap.parse_args()
    types = [t.strip() for t in args.types.split(",") if t.strip()] or None
    if not (args.retrieval or args.generate):
        ap.error("specify --retrieval and/or --generate")
    if args.retrieval:
        subset = bool(types or args.limit or args.split != "test")
        stem = "results_subset" if subset else "results"   # subsets / dev runs never overwrite the TEST results
        rep = run_retrieval([m.strip() for m in args.modes.split(",") if m.strip()], args.split, types, args.limit)
        d = load_results(stem)
        d["retrieval"] = rep
        save_results(d, stem)
    if args.generate:
        from eval.generation import run_generation
        sets = (args.set,) if args.set else ("main", "realistic")
        limit = args.limit if args.limit is not None else 25
        rep = run_generation(split=args.split, types=types, limit=limit, sets=sets, force=args.yes)
        if rep is not None:
            d = load_results("results")
            d["generation"] = rep
            save_results(d, "results")


if __name__ == "__main__":
    main()
