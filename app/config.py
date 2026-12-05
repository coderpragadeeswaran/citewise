"""Central configuration: paths, models, env."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
DOCS_DIR = DATA / "docs"
EVAL_DIR = DATA / "eval"
CACHE = DATA / "cache"
GEMINI_CACHE = CACHE / "gemini"
IMAGE_CACHE = CACHE / "images"
DOC_STORE = CACHE / "docs"          # one JSON per ingested document (text, chunks, figures)
EMBED_CACHE = CACHE / "embeddings"  # per-document embedding matrices

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
# fallback chain (free-tier quotas are per model); defaults to GEMINI_MODEL followed by a lite model
GEMINI_MODELS = [m.strip() for m in (os.getenv("GEMINI_MODELS", "") or "").split(",") if m.strip()] or \
    [GEMINI_MODEL] + (["gemini-3.5-flash-lite"] if GEMINI_MODEL != "gemini-3.5-flash-lite" else [])
# Part 2: the chain is every usable model discovered via models.list(); GEMINI_MODELS (if set) only reorders
# preferences (those models go first). GEMINI_MODELS above stays the offline fallback when discovery is impossible.
GEMINI_MODELS_PREFER = [m.strip() for m in (os.getenv("GEMINI_MODELS", "") or "").split(",") if m.strip()] or \
    [GEMINI_MODEL]
GEMINI_RPM = float(os.getenv("GEMINI_RPM", "") or 8)
GEMINI_DAILY_LIMIT = int(os.getenv("GEMINI_DAILY_LIMIT", "") or 200)
GEMINI_MAX_TRIES = 4
GEMINI_TIMEOUT_S = int(os.getenv("GEMINI_TIMEOUT_S", "") or 90)
GEMINI_VISION_BATCH = int(os.getenv("GEMINI_VISION_BATCH", "") or 4)  # figures / scanned pages per vision call
LLM_USAGE_FILE = Path(os.getenv("LLM_USAGE_FILE", "") or (Path(__file__).resolve().parents[1] / "data" / "cache" / "llm_usage.json"))

EMBED_MODEL = os.getenv("EMBED_MODEL", "").strip() or "sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = os.getenv("RERANK_MODEL", "").strip() or "cross-encoder/ms-marco-MiniLM-L-6-v2"
# Optional cross-lingual route: queries in a non-Latin script (Tamil, Devanagari, ...) are ALSO searched with a
# multilingual embedding model (~470 MB download) and fused by RRF. OFF by default since Part 3: such questions are
# translated to English by one tiny cached Gemini call instead (TRANSLATE_QUERIES). Enable with e.g.
# CROSSLINGUAL_EMBED_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
CROSSLINGUAL_EMBED_MODEL = os.getenv("CROSSLINGUAL_EMBED_MODEL", "").strip()
# Part 3 F4: translate non-Latin-script questions to English (cheapest model, cached) and search with both
TRANSLATE_QUERIES = (os.getenv("TRANSLATE_QUERIES", "1").strip().lower() not in ("0", "false", "no", ""))
# Part 3 F3: second-chance retrieval with the model's standalone query
SECOND_PASS_MARGIN = float(os.getenv("SECOND_PASS_MARGIN", "") or 2.0)    # cross-encoder logits
SECOND_PASS_MIN_BUDGET = int(os.getenv("SECOND_PASS_MIN_BUDGET", "") or 20)

RERANK_MAX_LENGTH = int(os.getenv("RERANK_MAX_LENGTH", "") or 256)
# optional runtime override of the tuned re-rank pool (smaller = faster on slow CPUs, e.g. 8)
RERANK_POOL_OVERRIDE = int(os.getenv("RERANK_POOL", "") or 0)

SUPPORTED_EXTS = {".pdf", ".docx", ".md", ".txt"}

# Parameters tuned on the DEV split (eval/tune.py writes app/tuned_params.json; checked in with their dev scores)
TUNED_FILE = Path(__file__).resolve().parent / "tuned_params.json"


def _load_tuned() -> dict:
    import json
    try:
        return json.loads(TUNED_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


TUNED = _load_tuned()
RETRIEVAL = TUNED.get("retrieval", {})     # rrf_k, w_bm25, w_dense, rerank_pool, alpha (+ dev scores)
VERIFY = TUNED.get("verify", {})           # supported / weak cross-encoder thresholds (+ dev scores)
COVERAGE = TUNED.get("coverage", {})       # calibrated top re-rank score threshold (coverage hint for the LLM)

SESSIONS_DIR = DATA / "sessions"         # Part 2-3 sessions (read-only legacy)
CHATS_DIR = DATA / "chats"               # chats = sessions scoped to a document (app/chats.py)
UPLOADS_DIR = DOCS_DIR / "uploads"
CARDS_DIR = CACHE / "cards"                # one cached document card per document
LLM_MODELS_FILE = CACHE / "llm_models.json"  # discovered models, capabilities and persisted model state

# Chunking
CHUNK_MIN_WORDS = 150
CHUNK_MAX_WORDS = 220
HEADING_FLUSH_MIN_WORDS = 120  # start a new chunk at a heading if the current one has at least this many words
CHUNKER_VERSION = "3"

# Images
MIN_IMAGE_PX = 100
SCANNED_PAGE_MAX_CHARS = 30    # a page with fewer text-layer chars than this is treated as scanned


def model_slug(name: str) -> str:
    return name.replace("/", "__").replace(":", "_")
