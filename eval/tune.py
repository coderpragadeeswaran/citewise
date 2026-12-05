"""Parameter tuning on the DEV split only (never test). Writes app/tuned_params.json with the dev scores.

    python eval/tune.py                # everything: retrieval -> coverage -> verify
    python eval/tune.py --only retrieval|coverage|verify

retrieval (A3/A5):
  1. weighted RRF: grid over (rrf_k, w_bm25, w_dense) maximizing dev MRR@10 of the hybrid mode
  2. final score = alpha * rerank_norm + (1 - alpha) * fusion_norm over the re-rank pool; alpha = 1 is plain
     weighted-RRF + re-rank. Whichever alpha wins on dev MRR@10 (pool 20) is kept.
  3. re-rank pool: the smallest k in (5, 8, 10, 12, 15, 20) whose dev MRR@10 and Recall@5 do not drop vs 20
  (exact-match pins are applied exactly as at runtime)
coverage: calibrated threshold on the top re-rank score separating answerable from unanswerable dev questions
  (balanced accuracy); used only as a hint to the LLM, never to refuse.
verify (B3): supported / weak cross-encoder thresholds for (claim, evidence sentence): claims = dev gold answers,
  positives = best unit of the evidence source, negatives = best unit of retrieved non-evidence sources.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from eval.run_eval import evidence_hits, load_questions, score_question  # noqa: E402

POOLS = (5, 8, 10, 12, 15, 20)


def hash_text(t: str) -> str:
    import hashlib
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:12]
ALPHAS = tuple(round(a * 0.1, 1) for a in range(11))
GRID_K = (10, 30, 60, 100)
GRID_WB = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0)
GRID_WD = (0.5, 1.0, 1.5, 2.0)


def load_tuned() -> dict:
    try:
        return json.loads(config.TUNED_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_tuned(d: dict):
    config.TUNED_FILE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    print(f"Wrote {config.TUNED_FILE}")


CE_CACHE = config.CACHE / "tune_ce_scores.json"


class Prepared:
    """Per-question BM25/dense candidate lists and cross-encoder scores (computed once, cached on disk)."""

    def __init__(self, retr, qs):
        from app.retrieve import rerank_scores
        disk = json.loads(CE_CACHE.read_text(encoding="utf-8")) if CE_CACHE.exists() else {}

        self.retr, self.qs = retr, qs
        self.chunks = retr.index.chunks
        self.data = []
        t = time.time()
        for n, q in enumerate(qs, 1):
            bm = retr.bm25_search(q["question"], 30)
            dn = retr.dense_search(q["question"], 30)
            cand = list(dict.fromkeys([i for i, _ in bm] + [i for i, _ in dn]))
            keys = [f"{config.RERANK_MODEL}|{config.RERANK_MAX_LENGTH}|{q['question']}|{self.chunks[i]['id']}|"
                    f"{hash_text(self.chunks[i].get('index_text', ''))}" for i in cand]
            todo = [i for i, k in zip(cand, keys) if k not in disk]
            if todo:
                new = rerank_scores(q["question"], [self.chunks[i].get("index_text", self.chunks[i]["text"])
                                                    for i in todo], keys=[self.chunks[i]["id"] for i in todo])
                for i, v in zip(todo, new):
                    disk[keys[cand.index(i)]] = v
            sc = [disk[k] for k in keys]
            self.data.append({"bm": [i for i, _ in bm], "dn": [i for i, _ in dn], "ce": dict(zip(cand, sc)),
                              "pins": retr.exact_matches(q["question"], bm)})
            if n % 10 == 0:
                print(f"  prepared {n}/{len(qs)} questions ({time.time() - t:.0f}s)", flush=True)
        CE_CACHE.write_text(json.dumps(disk), encoding="utf-8")

    def rank(self, d, P, mode):
        from app.retrieve import _minmax, apply_pins, rrf

        fused = rrf([[str(i) for i in d["bm"]], [str(i) for i in d["dn"]]], k=P["rrf_k"],
                    weights=[P["w_bm25"], P["w_dense"]])
        ranked = [int(s) for s, _ in fused]
        fs = {int(s): v for s, v in fused}
        if mode == "hybrid_rerank":
            pool = ranked[: P["rerank_pool"]]
            ce = [d["ce"][i] for i in pool]
            rn, fn = _minmax(ce), _minmax([fs[i] for i in pool])
            fin = [P["alpha"] * a + (1 - P["alpha"]) * b for a, b in zip(rn, fn)]
            order = sorted(zip(pool, fin, ce), key=lambda x: (-x[1], -x[2]))
            ranked = [i for i, _, _ in order] + ranked[len(pool):]
        if P.get("pin_exact", True):
            ranked = apply_pins(ranked, d["pins"], self.chunks, 5)
        return ranked

    def evaluate(self, P, mode="hybrid_rerank"):
        rows = []
        for q, d in zip(self.qs, self.data):
            ranked = self.rank(d, P, mode)[:10]
            res = [{**self.chunks[i], "chunk_id": self.chunks[i]["id"]} for i in ranked]
            rows.append(score_question(res, q["evidence"], q.get("must_include")))
        n = len(rows)
        return {m: round(sum(r[m] for r in rows) / n, 4) for m in ("mrr@10", "recall@1", "recall@5", "answer_cov@5")}


def _pick(rows: dict, floor_r5: float):
    """Best dev MRR@10 among configs that do not lose Recall@5 vs the baseline; ties -> higher R@5, then the
    config closest to the defaults (equal weights, k=60, alpha=1)."""
    ok = {c: m for c, m in rows.items() if m["recall@5"] >= floor_r5 - 1e-9} or rows

    def key(c):
        k, wb, wd = c[:3]
        a = c[3] if len(c) > 3 else 1.0
        return (ok[c]["mrr@10"], ok[c]["recall@5"], -abs(wb / wd - 1), -abs(k - 60) / 100, a)
    return max(ok, key=key)


def tune_retrieval(tuned: dict):
    from app.index import Index
    from app.retrieve import Retriever, warm_up

    qs = [q for q in load_questions(split="dev") if q["type"] != "unanswerable"]
    print(f"Retrieval tuning on DEV: {len(qs)} answerable questions")
    idx = Index.load()
    warm_up(idx)
    prep = Prepared(Retriever(idx), qs)
    base = {"rrf_k": 60, "w_bm25": 1.0, "w_dense": 1.0, "rerank_pool": 20, "alpha": 1.0, "pin_exact": True}
    grid = list(itertools.product(GRID_K, GRID_WB, GRID_WD))

    # 1. hybrid: weighted RRF
    equal = prep.evaluate(base, "hybrid")
    hyb = {c: prep.evaluate({**base, "rrf_k": c[0], "w_bm25": c[1], "w_dense": c[2]}, "hybrid") for c in grid}
    hc = _pick(hyb, equal["recall@5"])
    hybrid = {"rrf_k": hc[0], "w_bm25": hc[1], "w_dense": hc[2]}
    print(f"  hybrid equal-weight RRF : {equal}")
    print(f"  hybrid weighted RRF     : {hyb[hc]}  <- {hybrid}")

    # 2. hybrid_rerank: fusion weights + alpha jointly at pool 20 (alpha = 1: plain re-rank; < 1: blended score)
    ref = prep.evaluate(base, "hybrid_rerank")
    rr = {}
    for c in grid:
        for a in ALPHAS:
            rr[c + (a,)] = prep.evaluate({**base, "rrf_k": c[0], "w_bm25": c[1], "w_dense": c[2], "alpha": a})
    plain = {c: m for c, m in rr.items() if c[3] == 1.0}
    best_plain = _pick(plain, ref["recall@5"])
    best_any = _pick(rr, ref["recall@5"])
    choice = "blend" if rr[best_any]["mrr@10"] > rr[best_plain]["mrr@10"] + 1e-9 else "rerank_only"
    rc = best_any if choice == "blend" else best_plain
    print(f"  rerank, equal RRF, pool 20       : {ref}")
    print(f"  weighted RRF + rerank (alpha=1)  : {rr[best_plain]}  <- {best_plain}")
    print(f"  weighted RRF + blended score     : {rr[best_any]}  <- {best_any}")
    print(f"  -> {choice}")
    fus = {"rrf_k": rc[0], "w_bm25": rc[1], "w_dense": rc[2], "alpha": rc[3]}

    # 3. smallest re-rank pool with no drop vs 20
    pool_rows = {p: prep.evaluate({**base, **fus, "rerank_pool": p}) for p in POOLS}
    r20 = pool_rows[20]
    pool = next(p for p in POOLS if pool_rows[p]["mrr@10"] >= r20["mrr@10"] - 1e-9
                and pool_rows[p]["recall@5"] >= r20["recall@5"] - 1e-9)
    print("  pool sweep: " + ", ".join(f"{p}:{pool_rows[p]['mrr@10']:.3f}/R5 {pool_rows[p]['recall@5']:.3f}"
                                       for p in POOLS) + f"  -> {pool}")
    no_pin = prep.evaluate({**base, **fus, "rerank_pool": pool, "pin_exact": False})
    part1 = prep.evaluate({**base, "pin_exact": False})
    alpha_curve = {str(a): rr[rc[:3] + (a,)]["mrr@10"] for a in ALPHAS}
    tuned["retrieval"] = {
        "hybrid": hybrid,
        "hybrid_rerank": {**fus, "rerank_pool": pool},
        "candidates": 30, "pin_exact": True,
        "selected_by": "dev MRR@10, subject to no Recall@5 loss vs equal-weight RRF; smallest pool with no drop vs 20",
        "fusion_choice": choice, "tuned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dev": {"n": len(qs), "part1_settings": part1, "hybrid_equal_rrf": equal, "hybrid_weighted_rrf": hyb[hc],
                "rerank_equal_rrf_pool20": ref, "rerank_weighted_alpha1": rr[best_plain],
                "rerank_weighted_blend": rr[best_any], "alpha_curve_mrr": alpha_curve,
                "rerank_pool_sweep": {str(p): pool_rows[p] for p in POOLS},
                "final": pool_rows[pool], "final_without_exact_pin": no_pin},
    }
    config.RETRIEVAL.clear()
    config.RETRIEVAL.update(tuned["retrieval"])


def tune_coverage(tuned: dict):
    from app.index import Index
    from app.retrieve import Retriever, warm_up

    qs = load_questions(split="dev")
    idx = Index.load()
    warm_up(idx)
    retr = Retriever(idx)
    pos, neg = [], []
    for q in qs:
        r = retr.search(q["question"], mode="hybrid_rerank", k=5)
        top = max((x["trace"]["rerank_score"] for x in r["results"] if x["trace"]["rerank_score"] is not None),
                  default=-20.0)
        (neg if q["type"] == "unanswerable" else pos).append(top)
    best = None
    for t in sorted(set(pos + neg)):
        tpr = sum(p >= t for p in pos) / len(pos)
        tnr = sum(n < t for n in neg) / len(neg)
        if best is None or (tpr + tnr) / 2 > best[0]:
            best = ((tpr + tnr) / 2, t, tpr, tnr)
    # threshold halfway between the chosen score and the next lower observed score
    lower = max([x for x in pos + neg if x < best[1]], default=best[1] - 1)
    thr = round((best[1] + lower) / 2, 3)
    tuned["coverage"] = {"threshold": thr, "selected_by": "dev balanced accuracy (answerable vs unanswerable)",
                         "dev": {"n_answerable": len(pos), "n_unanswerable": len(neg),
                                 "balanced_accuracy": round(best[0], 3), "tpr": round(best[2], 3),
                                 "tnr": round(best[3], 3),
                                 "answerable_top_score_median": sorted(pos)[len(pos) // 2],
                                 "unanswerable_top_score_median": sorted(neg)[len(neg) // 2]}}
    print(f"Coverage threshold (dev): {tuned['coverage']}")


def tune_verify(tuned: dict):
    from app import verify
    from app.index import Index
    from app.retrieve import Retriever, warm_up
    from app.textnorm import contains, normalize

    qs = [q for q in load_questions(split="dev") if q["type"] != "unanswerable"]
    idx = Index.load()
    warm_up(idx)
    retr = Retriever(idx)
    pos, neg = [], []
    for q in qs:
        r = retr.search(q["question"], mode="hybrid_rerank", k=5)
        sources = [{**x, "label": f"S{i}"} for i, x in enumerate(r["results"], 1)]
        ev_chunks = {x["chunk_id"] for x in r["results"] if evidence_hits(x, q["evidence"])}
        scorer = verify.SourceScorer(idx, sources)
        claim = q["gold_answer"]
        for s in sources:
            b = scorer.best(claim, s["label"])
            if s["chunk_id"] in ev_chunks:
                if s["type"] == "figure":   # the figure must actually carry a must_include fact
                    if not any(contains(normalize(s["text"]), m) for m in q["must_include"]):
                        continue
                pos.append(b["score"])
            else:
                neg.append(b["score"])
    cand = sorted(set(pos + neg))

    def f1(t):
        tp = sum(p >= t for p in pos)
        fp = sum(n >= t for n in neg)
        prec = tp / (tp + fp) if tp + fp else 0
        rec = tp / len(pos)
        return (2 * prec * rec / (prec + rec) if prec + rec else 0), prec, rec

    # supported: best F1 among thresholds with precision >= 0.9 (fall back to best F1)
    scored = [(f1(t), t) for t in cand]
    ok = [x for x in scored if x[0][1] >= 0.9]
    (fs, ps, rs), ts = max(ok or scored, key=lambda x: (x[0][0], x[1]))
    # weak: keeps 95% of true evidence (below it a sentence is unsupported)
    wpos = sorted(pos)
    tw = wpos[max(0, int(0.05 * len(wpos)) - 1)] if wpos else ts - 3
    tw = round(min(tw, ts - 0.5), 3)
    tuned["verify"] = {"supported": round(ts, 3), "weak": tw,
                       "selected_by": "dev: supported = best F1 with precision >= 0.9; weak = 95% recall of true evidence",
                       "dev": {"positives": len(pos), "negatives": len(neg), "supported_f1": round(fs, 3),
                               "supported_precision": round(ps, 3), "supported_recall": round(rs, 3),
                               "negatives_above_weak": round(sum(n >= tw for n in neg) / max(1, len(neg)), 3)}}
    print(f"Verify thresholds (dev): {tuned['verify']}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["retrieval", "coverage", "verify"])
    a = ap.parse_args()
    tuned = load_tuned()
    if a.only in (None, "retrieval"):
        tune_retrieval(tuned)
        save_tuned(tuned)
    if a.only in (None, "coverage"):
        tune_coverage(tuned)
        save_tuned(tuned)
    if a.only in (None, "verify"):
        tune_verify(tuned)
        save_tuned(tuned)


if __name__ == "__main__":
    main()
