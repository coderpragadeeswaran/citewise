"""Retrieval: bm25 | dense | hybrid (weighted RRF over BM25 top-30 + dense top-30) | hybrid_rerank (cross-encoder).

Part 2 hardening (all parameters tuned on the DEV split, see eval/tune.py and app/tuned_params.json):
- weighted RRF: score(d) = w_bm25 / (k + rank_bm25) + w_dense / (k + rank_dense)
- hybrid_rerank: cross-encoder over the fused top-`rerank_pool`; final score is
  alpha * rerank_norm + (1 - alpha) * fusion_norm (min-max normalized inside the pool; alpha = 1 -> pure rerank)
- exact-match guard: an ID-like token in the query (letters + digits + hyphens: HLX7-OLE-032, LS-204, MC-17) whose
  exact form BM25 finds in a chunk guarantees that chunk a slot in the top-5 (trace: pinned = "exact match: X")
- (query, chunk) -> cross-encoder score LRU cache; models are loaded + warmed up at app startup (warm_up()).

Every result carries a full trace (bm25/dense/fused/rerank rank + score, chunk type, pinned) and per-stage latency.
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from typing import Callable, Iterable

import numpy as np

from . import config
from .index import Index, embed, get_reranker, tokenize
from .textnorm import script_of

MODES = ("bm25", "dense", "hybrid", "hybrid_rerank")
RRF_K = 60
CANDIDATES = 30
RERANK_POOL = 20   # Part 1 default; the tuned value lives in config.RETRIEVAL["rerank_pool"]

# ID-like tokens: at least one letter, at least one digit, joined by hyphens
CODE_RE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9-]*[0-9])(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+"
                     r"(?![A-Za-z0-9])")


def code_tokens(query: str) -> list[str]:
    seen, out = set(), []
    for m in CODE_RE.findall(query):
        if m.upper() not in seen:
            seen.add(m.upper())
            out.append(m)
    return out[:3]


def _has_exact(text: str, token: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9-])" + re.escape(token) + r"(?![A-Za-z0-9]|-[A-Za-z0-9])", text, re.I) is not None


def rrf(rank_lists: Iterable[list[str]], k: int = RRF_K, weights: list[float] | None = None) -> list[tuple[str, float]]:
    """(Weighted) Reciprocal Rank Fusion. rank_lists: lists of ids, best first.
    score(d) = sum_i w_i / (k + rank_i(d)), rank from 1. Ties broken by first appearance."""
    scores: dict[str, float] = {}
    order: dict[str, int] = {}
    n = 0
    for li, lst in enumerate(rank_lists):
        w = 1.0 if weights is None else float(weights[li])
        for r, cid in enumerate(lst, start=1):
            scores[cid] = scores.get(cid, 0.0) + w / (k + r)
            if cid not in order:
                order[cid] = n
                n += 1
    return sorted(scores.items(), key=lambda kv: (-kv[1], order[kv[0]]))


def apply_pins(ranked: list[int], pins: list[tuple[str, int]], chunks: list[dict], slot: int = 5) -> list[int]:
    """Guarantee each exact-match chunk a place in the top-`slot`. If nothing in the top-`slot` contains the ID the
    user typed, the pinned chunk goes to rank 1; otherwise it takes the last top-`slot` place."""
    ranked = list(ranked)
    for tok, i in pins:
        top = ranked[:slot]
        if i in top:
            continue
        if i in ranked:
            ranked.remove(i)
        if not any(_has_exact(chunks[j]["text"], tok) for j in top):
            ranked.insert(0, i)
        else:
            ranked.insert(slot - 1, i)
    return ranked


def _minmax(v: list[float]) -> list[float]:
    if not v:
        return []
    lo, hi = min(v), max(v)
    return [1.0 if hi - lo < 1e-12 else (x - lo) / (hi - lo) for x in v]


def default_params(mode: str = "hybrid_rerank") -> dict:
    """Retrieval parameters for a mode: values tuned on the dev split (config.RETRIEVAL[mode]), else Part 1 defaults.
    hybrid and hybrid_rerank have their own fusion weights (the best fused ranking is not the best re-rank pool)."""
    t = config.RETRIEVAL
    m = t.get(mode, {}) if isinstance(t.get(mode), dict) else {}
    pool = config.RERANK_POOL_OVERRIDE or m.get("rerank_pool", RERANK_POOL)
    return {"rrf_k": m.get("rrf_k", RRF_K), "w_bm25": m.get("w_bm25", 1.0), "w_dense": m.get("w_dense", 1.0),
            "rerank_pool": pool, "alpha": m.get("alpha", 1.0),
            "candidates": t.get("candidates", CANDIDATES), "pin_exact": t.get("pin_exact", True),
            "crosslingual": bool(config.CROSSLINGUAL_EMBED_MODEL)}


PART1_PARAMS = {"rrf_k": 60, "w_bm25": 1.0, "w_dense": 1.0, "rerank_pool": 20, "alpha": 1.0, "candidates": 30,
                "pin_exact": False, "crosslingual": False, "translate": False}


class RerankCache:
    """Thread-safe LRU of (query, chunk_id, text hash) -> cross-encoder score."""

    def __init__(self, size: int = 20000):
        self.size = size
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key):
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                self.hits += 1
                return self._d[key]
            self.misses += 1
            return None

    def clear(self):
        with self._lock:
            self._d.clear()

    def put(self, key, val):
        with self._lock:
            self._d[key] = val
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)


_rerank_cache = RerankCache()


def rerank_scores(query: str, texts: list[str], keys: list[str] | None = None, batch_size: int = 32) -> list[float]:
    """Batched cross-encoder scores for (query, text) pairs, through the LRU cache."""
    keys = keys or texts
    out: list[float | None] = []
    todo = []
    for i, (t, k) in enumerate(zip(texts, keys)):
        ck = (query, k, hash(t))
        s = _rerank_cache.get(ck)
        out.append(s)
        if s is None:
            todo.append((i, ck, t))
    if todo:
        ce = get_reranker()
        pred = ce.predict([(query, t) for _, _, t in todo], batch_size=batch_size, show_progress_bar=False)
        for (i, ck, _), s in zip(todo, pred):
            out[i] = float(s)
            _rerank_cache.put(ck, float(s))
    return [float(x) for x in out]


def warm_up(index: Index | None = None):
    """Load embedding + cross-encoder models and run one tiny inference so the first query is fast."""
    t = time.perf_counter()
    embed(["warm up"], index.embed_model if index else None)
    # a realistic batch (full pool of long chunks), so torch's thread pool and kernels are warm for real queries
    texts = [c.get("index_text", c["text"]) for c in (index.chunks[:16] if index is not None else [])] or ["warm up"]
    for _ in range(2):
        get_reranker().predict([("how long does the warm up take", t) for t in texts], batch_size=32,
                               show_progress_bar=False)
    if index is not None and config.CROSSLINGUAL_EMBED_MODEL:
        index.crosslingual(config.CROSSLINGUAL_EMBED_MODEL)
        embed(["warm up"], config.CROSSLINGUAL_EMBED_MODEL)
    return (time.perf_counter() - t) * 1000


class Retriever:
    def __init__(self, index: Index, params: dict | None = None):
        self.index = index
        self.overrides = dict(params or {})

    @property
    def params(self) -> dict:
        """Effective parameters per hybrid mode (for /api/status and reports)."""
        return {m: {**default_params(m), **self.overrides} for m in ("hybrid", "hybrid_rerank")}

    # ---------------------------------------------------------------- stages
    def _mask(self, doc_ids) -> np.ndarray | None:
        if not doc_ids:
            return None
        ds = set(doc_ids)
        return np.array([c["doc_id"] in ds for c in self.index.chunks], dtype=bool)

    def bm25_search(self, query: str, n: int, mask=None) -> list[tuple[int, float]]:
        if self.index.bm25 is None:
            return []
        q = tokenize(query)
        if not q:
            return []
        scores = np.asarray(self.index.bm25.get_scores(q), dtype="float64")
        if mask is not None:
            scores = np.where(mask, scores, -np.inf)
        top = np.argsort(-scores)[:n]
        return [(int(i), float(scores[i])) for i in top if scores[i] > 0]

    def dense_search(self, query: str, n: int, mask=None) -> list[tuple[int, float]]:
        ix = self.index.faiss
        if ix is None or ix.ntotal == 0:
            return []
        qv = embed([query], self.index.embed_model)
        k = ix.ntotal if mask is not None else min(n, ix.ntotal)
        D, I = ix.search(qv, k)
        out = []
        for i, s in zip(I[0], D[0]):
            if i < 0 or (mask is not None and not mask[i]):
                continue
            out.append((int(i), float(s)))
            if len(out) >= n:
                break
        return out

    def crosslingual_search(self, query: str, n: int, mask=None) -> tuple[list, list]:
        """Multilingual dense search: (chunk-level hits, sentence-level hits mapped to their chunk)."""
        model = config.CROSSLINGUAL_EMBED_MODEL
        ix, sent_m, owner = self.index.crosslingual(model)
        if ix.ntotal == 0:
            return [], []
        qv = embed([query], model)
        D, I = ix.search(qv, ix.ntotal if mask is not None else min(n, ix.ntotal))
        chunk_hits = [(int(i), float(s)) for i, s in zip(I[0], D[0]) if i >= 0 and (mask is None or mask[i])][:n]
        sent_hits, seen = [], set()
        if len(sent_m):
            sims = sent_m @ qv[0]
            for j in np.argsort(-sims):
                i = int(owner[j])
                if i in seen or (mask is not None and not mask[i]):
                    continue
                seen.add(i)
                sent_hits.append((i, float(sims[j])))
                if len(sent_hits) >= n:
                    break
        return chunk_hits, sent_hits

    @staticmethod
    def is_latin(query: str) -> bool:
        return script_of(query) == "latin"

    @staticmethod
    def is_crosslingual(query: str) -> bool:
        return bool(config.CROSSLINGUAL_EMBED_MODEL) and script_of(query) not in ("latin",)

    def exact_matches(self, query: str, bm: list[tuple[int, float]]) -> list[tuple[str, int]]:
        """[(token, chunk index)] for ID-like query tokens: the best BM25 chunk containing the exact token.
        Only rare tokens count as IDs (in at most max(3, 5%) of chunks): product names such as "Aurora-9" that
        appear everywhere are not pinned."""
        out = []
        limit = max(3, int(0.05 * len(self.index.chunks)))
        titles = " ".join(str(d.get("title", "")) for d in self.index.docs.values())
        for tok in code_tokens(query):
            if re.fullmatch(r"\d+-[A-Za-z]+", tok) or _has_exact(titles, tok):
                continue   # "30-day", "6-month": number-unit words; "Aurora-9", "HELIX-7": document names
            df = sum(1 for c in self.index.chunks if _has_exact(c["text"], tok))
            if df > limit:
                continue
            for i, _ in bm:
                if _has_exact(self.index.chunks[i]["text"], tok):
                    out.append((tok, i))
                    break
        return out

    # ---------------------------------------------------------------- main entry
    def search(self, query: str, mode: str = "hybrid_rerank", k: int = 5, doc_ids: list[str] | None = None,
               params: dict | None = None, on_stage: Callable[[str, float], None] | None = None,
               extra_queries: list[str] | None = None) -> dict:
        """extra_queries (hybrid modes): more phrasings of the same question (e.g. the original Tamil/Hindi text
        next to its English translation in `query`). Their BM25 + dense lists join the RRF fusion; the
        cross-encoder re-ranks against `query`."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        P = {**default_params(mode), **self.overrides, **(params or {})}
        candidates = int(P["candidates"])
        t_all = time.perf_counter()
        lat: dict[str, float] = {}
        mask = self._mask(doc_ids)
        chunks = self.index.chunks
        info: dict[int, dict] = {}

        def rec(i: int) -> dict:
            return info.setdefault(i, {"bm25_rank": None, "bm25_score": None, "dense_rank": None,
                                       "dense_score": None, "fused_rank": None, "fused_score": None,
                                       "rerank_rank": None, "rerank_score": None, "final_score": None,
                                       "xl_rank": None, "xl_sentence_rank": None, "pinned": None})

        def stage(name, ms):
            if on_stage:
                on_stage(name, ms)

        bm, dn = [], []
        t_search = time.perf_counter()
        if mode in ("bm25", "hybrid", "hybrid_rerank"):
            t = time.perf_counter()
            bm = self.bm25_search(query, candidates if mode != "bm25" else max(k, candidates), mask)
            lat["bm25_ms"] = (time.perf_counter() - t) * 1000
            for r, (i, s) in enumerate(bm, 1):
                rec(i).update(bm25_rank=r, bm25_score=round(s, 4))
        if mode in ("dense", "hybrid", "hybrid_rerank"):
            t = time.perf_counter()
            dn = self.dense_search(query, candidates if mode != "dense" else max(k, candidates), mask)
            lat["dense_ms"] = (time.perf_counter() - t) * 1000
            for r, (i, s) in enumerate(dn, 1):
                rec(i).update(dense_rank=r, dense_score=round(s, 4))
        extra = [q for q in (extra_queries or []) if q and q.strip() and q != query]             if mode in ("hybrid", "hybrid_rerank") else []
        extra_lists = []
        for eq in extra:
            t = time.perf_counter()
            ebm = self.bm25_search(eq, candidates, mask)
            edn = self.dense_search(eq, candidates, mask) if script_of(eq) == "latin" else []
            extra_lists.append((ebm, edn))
            lat["extra_query_ms"] = lat.get("extra_query_ms", 0.0) + (time.perf_counter() - t) * 1000
        xl, xs = [], []
        xq = next((q for q in [query] + extra if self.is_crosslingual(q)), None)
        route = "cross-lingual" if (mode in ("hybrid", "hybrid_rerank") and P.get("crosslingual", True)
                                   and xq is not None) else "standard"
        if route == "cross-lingual":
            t = time.perf_counter()
            xl, xs = self.crosslingual_search(xq, candidates, mask)
            lat["crosslingual_ms"] = (time.perf_counter() - t) * 1000
            for r, (i, s) in enumerate(xl, 1):
                rec(i).update(xl_rank=r)
            for r, (i, s) in enumerate(xs, 1):
                rec(i).update(xl_sentence_rank=r)
        stage("searching", (time.perf_counter() - t_search) * 1000)

        if mode == "bm25":
            ranked = [i for i, _ in bm]
        elif mode == "dense":
            ranked = [i for i, _ in dn]
        else:
            t = time.perf_counter()
            lists = [[str(i) for i, _ in bm], [str(i) for i, _ in dn]]
            weights = [P["w_bm25"], P["w_dense"]]
            for ebm, edn in extra_lists:   # other phrasings (original-language question) join the fusion
                lists += [[str(i) for i, _ in ebm], [str(i) for i, _ in edn]]
                weights += [P["w_bm25"], P["w_dense"]]
            if xl or xs:   # cross-lingual route: multilingual chunk- and sentence-level lists join the fusion
                lists += [[str(i) for i, _ in xl], [str(i) for i, _ in xs]]
                weights += [P["w_dense"], P["w_dense"]]
            fused = rrf(lists, k=int(P["rrf_k"]), weights=weights)
            ranked = []
            fscore = {}
            for r, (sid, s) in enumerate(fused, 1):
                i = int(sid)
                rec(i).update(fused_rank=r, fused_score=round(s, 6), final_score=round(s, 6))
                fscore[i] = s
                ranked.append(i)
            lat["fusion_ms"] = (time.perf_counter() - t) * 1000
            stage("fusing", lat["fusion_ms"])
            if mode == "hybrid_rerank" and ranked and route == "cross-lingual" and not self.is_latin(query):
                stage("re-ranking", 0.0)   # the English cross-encoder cannot read this script: fused order is final
            elif mode == "hybrid_rerank" and ranked:
                pool = ranked[: int(P["rerank_pool"])]
                t = time.perf_counter()
                scores = rerank_scores(query, [chunks[i].get("index_text", chunks[i]["text"]) for i in pool],
                                       keys=[chunks[i]["id"] for i in pool])
                lat["rerank_ms"] = (time.perf_counter() - t) * 1000
                for r, (i, s) in enumerate(sorted(zip(pool, scores), key=lambda x: -x[1]), 1):
                    rec(i).update(rerank_rank=r, rerank_score=round(s, 4))
                alpha = float(P["alpha"])
                rn, fn = _minmax(scores), _minmax([fscore[i] for i in pool])
                final = [alpha * a + (1 - alpha) * b for a, b in zip(rn, fn)]
                order = sorted(zip(pool, final, scores), key=lambda x: (-x[1], -x[2]))
                for i, f, _ in order:
                    rec(i)["final_score"] = round(f, 4)
                ranked = [i for i, _, _ in order] + ranked[len(pool):]
                stage("re-ranking", lat["rerank_ms"])

            # exact-match guard (hybrid modes): an exact ID hit always gets a top-5 slot
            if P.get("pin_exact", True):
                pins = self.exact_matches(" ".join([query] + extra), bm + [x for ebm, _ in extra_lists for x in ebm])
                ranked = apply_pins(ranked, pins, chunks, min(k, 5))
                for tok, i in pins:
                    rec(i)["pinned"] = f"exact match: {tok}"

        results = []
        for i in ranked[:k]:
            c = chunks[i]
            tr = rec(i)
            final = tr["final_score"] if mode in ("hybrid", "hybrid_rerank") else (
                tr["bm25_score"] if mode == "bm25" else tr["dense_score"])
            results.append({
                "chunk_id": c["id"], "doc_id": c["doc_id"], "type": c["type"], "page": c.get("page"),
                "page_end": c.get("page_end"), "heading_path": c.get("heading_path", []), "text": c["text"],
                "char_start": c.get("char_start"), "char_end": c.get("char_end"),
                "figure_id": c.get("figure_id"), "image_path": c.get("image_path"),
                "score": final, "rank": len(results) + 1, "trace": {"chunk_type": c["type"], **tr},
            })
        lat["total_ms"] = (time.perf_counter() - t_all) * 1000
        return {"query": query, "extra_queries": extra, "mode": mode, "k": k, "doc_filter": doc_ids or None,
                "route": route,
                "params": {kk: P[kk] for kk in ("rrf_k", "w_bm25", "w_dense", "rerank_pool", "alpha", "pin_exact")},
                "latency_ms": {kk: round(v, 2) for kk, v in lat.items()},
                "candidates": {"bm25": len(bm), "dense": len(dn), "crosslingual": len(xl) + len(xs)}, "results": results}
