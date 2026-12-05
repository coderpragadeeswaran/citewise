"""Search index: BM25 (rank_bm25) + FAISS IndexFlatIP over normalized sentence-transformer embeddings.

Embeddings are cached per document in data/cache/embeddings/<model>/<doc_id>_<hash>.npy where the hash covers
the document file hash and every chunk's index text (so vision updates invalidate correctly).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time

import numpy as np

from . import config

# ============================================================================ tokenization

STOPWORDS = set("""a an the and or but if of to in on at by for with from as is are was were be been being this that
these those it its into than then there their them they he she we you your our i me my do does did done not no so
such can could would should will shall may might must have has had having what which who whom whose when where why
how all any each other about over under up down out also only per via""".split())

# words with internal - . / ' are kept as one token (LS-204, MC-17, 70.3, mL/min); parts are added too
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-./'][a-z0-9]+)*")


def _stem(t: str) -> str:
    if t.isalpha() and len(t) > 4:
        if t.endswith("ies"):
            return t[:-3] + "y"
        if t.endswith("s") and not t.endswith(("ss", "us", "is")):
            return t[:-1]
    return t


def tokenize(text: str) -> list[str]:
    """Lowercase tokenization that keeps codes like LS-204 / MC-17 / SAE-2 intact (and also emits their parts)."""
    out: list[str] = []
    for tok in _TOKEN_RE.findall(text.lower()):
        tok = re.sub(r"'s$", "", tok)
        if re.search(r"[-./']", tok):
            out.append(tok)  # the full code
            if not re.fullmatch(r"\d+(?:\.\d+)?", tok):  # decimals stay whole
                for part in re.split(r"[-./']", tok):
                    if part and part not in STOPWORDS:
                        out.append(_stem(part))
        elif tok not in STOPWORDS:
            out.append(_stem(tok))
    return out


# ============================================================================ models (lazy singletons)

_lock = threading.Lock()
_embedders: dict[str, object] = {}
_rerankers: dict[str, object] = {}


def get_embedder(name: str | None = None):
    name = name or config.EMBED_MODEL
    with _lock:
        if name not in _embedders:
            from sentence_transformers import SentenceTransformer
            _embedders[name] = SentenceTransformer(name, device="cpu")
        return _embedders[name]


def get_reranker(name: str | None = None):
    name = name or config.RERANK_MODEL
    with _lock:
        if name not in _rerankers:
            import os

            import torch
            from sentence_transformers import CrossEncoder
            torch.set_num_threads(os.cpu_count() or 4)  # cross-encoder is the CPU hot spot; use every core
            _rerankers[name] = CrossEncoder(name, device="cpu", max_length=config.RERANK_MAX_LENGTH)
        return _rerankers[name]


def embed(texts: list[str], model_name: str | None = None, batch_size: int = 32) -> np.ndarray:
    if not texts:
        return np.zeros((0, 384), dtype="float32")
    m = get_embedder(model_name)
    v = m.encode(texts, batch_size=batch_size, normalize_embeddings=True, convert_to_numpy=True,
                 show_progress_bar=False)
    return np.asarray(v, dtype="float32")


# ============================================================================ index


class Index:
    def __init__(self, embed_model: str | None = None):
        self.embed_model = embed_model or config.EMBED_MODEL
        self.chunks: list[dict] = []
        self.pos: dict[str, int] = {}
        self.docs: dict[str, dict] = {}       # doc_id -> {title, pages, text, figures, pending, ...}
        self.emb = np.zeros((0, 0), dtype="float32")
        self.faiss = None
        self.bm25 = None
        self.tokens: list[list[str]] = []
        self._lock = threading.RLock()
        self._xl = None   # (model, chunk count, faiss index) for the cross-lingual route, built lazily

    # ---------------------------------------------------------------- persistence
    @classmethod
    def load(cls, embed_model: str | None = None, verbose: bool = False) -> "Index":
        idx = cls(embed_model)
        if config.DOC_STORE.exists():
            for p in sorted(config.DOC_STORE.glob("*.json")):
                rec = json.loads(p.read_text(encoding="utf-8"))
                idx._add_record(rec, rebuild=False, verbose=verbose)
        idx._rebuild()
        return idx

    @classmethod
    def from_chunks(cls, chunks: list[dict], embed_model: str | None = None) -> "Index":
        """Build an in-memory index from raw chunks (used by tests)."""
        idx = cls(embed_model)
        for c in chunks:
            idx.docs.setdefault(c["doc_id"], {"doc_id": c["doc_id"], "title": c["doc_id"]})
        idx.chunks = list(chunks)
        idx.emb = embed([c.get("index_text", c["text"]) for c in chunks], idx.embed_model)
        idx._rebuild()
        return idx

    def _embeddings_for(self, rec: dict, verbose: bool = False) -> np.ndarray:
        texts = [c["index_text"] for c in rec["chunks"]]
        h = hashlib.sha256((rec.get("file_hash", "") + "\x00" + "\x00".join(texts)).encode()).hexdigest()[:16]
        d = config.EMBED_CACHE / config.model_slug(self.embed_model)
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{rec['doc_id']}_{h}.npy"
        if path.exists():
            return np.load(path)
        t0 = time.time()
        if verbose:
            print(f"  embedding {len(texts)} chunks of '{rec['doc_id']}' with {self.embed_model}...")
        v = embed(texts, self.embed_model)
        for old in d.glob(f"{rec['doc_id']}_*.npy"):
            old.unlink()
        np.save(path, v)
        if verbose:
            print(f"  done ({time.time() - t0:.1f}s)")
        return v

    def _add_record(self, rec: dict, rebuild: bool = True, verbose: bool = False):
        with self._lock:
            if rec["doc_id"] in self.docs:
                self._remove(rec["doc_id"])
            v = self._embeddings_for(rec, verbose)
            meta = {k: rec[k] for k in ("doc_id", "title", "source_path", "file_hash", "pages", "figures",
                                        "scanned_pages", "pending", "text", "ingested_at") if k in rec}
            self.docs[rec["doc_id"]] = meta
            self.chunks.extend(rec["chunks"])
            self.emb = v if self.emb.size == 0 else np.vstack([self.emb, v])
            if rebuild:
                self._rebuild()

    def add_document(self, rec: dict, verbose: bool = False):
        """Live add (or replace) one ingested document record."""
        self._add_record(rec, rebuild=True, verbose=verbose)

    def remove_document(self, doc_id: str):
        with self._lock:
            self._remove(doc_id)
            self._xl = None
            self._rebuild()

    def _remove(self, doc_id: str):
        keep = [i for i, c in enumerate(self.chunks) if c["doc_id"] != doc_id]
        self.chunks = [self.chunks[i] for i in keep]
        self.emb = self.emb[keep] if self.emb.size else self.emb
        self.docs.pop(doc_id, None)

    def _rebuild(self):
        import faiss
        from rank_bm25 import BM25Okapi

        with self._lock:
            self.pos = {c["id"]: i for i, c in enumerate(self.chunks)}
            self.tokens = [tokenize(c.get("index_text", c["text"])) for c in self.chunks]
            self.bm25 = BM25Okapi(self.tokens) if self.chunks else None
            dim = self.emb.shape[1] if self.emb.size else get_embedder(self.embed_model).get_sentence_embedding_dimension()
            self.faiss = faiss.IndexFlatIP(dim)
            if self.emb.size:
                self.faiss.add(np.ascontiguousarray(self.emb, dtype="float32"))

    def _cached_matrix(self, model: str, doc_id: str, texts: list[str], kind: str) -> np.ndarray:
        d = config.EMBED_CACHE / config.model_slug(model)
        d.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256("|".join(texts).encode()).hexdigest()[:16]
        path = d / f"{doc_id}_{kind}_{h}.npy"
        if path.exists():
            return np.load(path)
        v = embed(texts, model) if texts else np.zeros((0, 384), dtype="float32")
        for old in d.glob(f"{doc_id}_{kind}_*.npy"):
            old.unlink()
        np.save(path, v)
        return v

    def crosslingual(self, model: str):
        """Multilingual embeddings for the cross-lingual route, built lazily and cached per document on disk:
        (FAISS index over chunks, sentence matrix, sentence -> chunk position). Paraphrase-multilingual models are
        trained on sentence pairs, so sentence-level matches complement chunk-level ones."""
        import faiss

        from .verify import units_for

        with self._lock:
            if self._xl and self._xl[0] == model and self._xl[1] == len(self.chunks):
                return self._xl[2:]
            cmats, smats, owner = [], [], []
            for doc_id in dict.fromkeys(c["doc_id"] for c in self.chunks):
                pos = [i for i, c in enumerate(self.chunks) if c["doc_id"] == doc_id]
                cmats.append(self._cached_matrix(model, doc_id, [self.chunks[i].get("index_text", self.chunks[i]["text"])
                                                                 for i in pos], "chunks"))
                sents = []
                for i in pos:
                    for u in units_for(self.chunks[i], self.docs.get(doc_id)):
                        sents.append(u["text"])
                        owner.append(i)
                smats.append(self._cached_matrix(model, doc_id, sents, "sents"))
            cm = np.vstack(cmats) if cmats else np.zeros((0, 384), dtype="float32")
            ix = faiss.IndexFlatIP(cm.shape[1])
            if len(cm):
                ix.add(np.ascontiguousarray(cm, dtype="float32"))
            sm = np.vstack(smats) if smats else np.zeros((0, cm.shape[1]), dtype="float32")
            self._xl = (model, len(self.chunks), ix, sm, np.array(owner, dtype="int64"))
            return self._xl[2:]

    # ---------------------------------------------------------------- info
    def stats(self) -> dict:
        return {
            "documents": len(self.docs),
            "chunks": len(self.chunks),
            "figure_chunks": sum(c["type"] == "figure" for c in self.chunks),
            "ocr_chunks": sum(c["type"] == "ocr" for c in self.chunks),
            "pending_vision": sum((d.get("pending") or {}).get("figures", 0) + (d.get("pending") or {}).get("scanned_pages", 0)
                                  for d in self.docs.values()),
            "embed_model": self.embed_model,
        }

    def chunk(self, chunk_id: str) -> dict:
        return self.chunks[self.pos[chunk_id]]
