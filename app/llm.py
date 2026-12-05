"""The ONLY Gemini caller in citewise (google-genai SDK). Free-tier safe by design.

Model management (Part 2)
- discover(): client.models.list() (not billed) -> every model this key can use for generateContent, excluding
  embedding / TTS / image+video generation / live / audio / agent models. Ranked newest flash -> flash-lite ->
  other usable text models (Gemma, Pro, ...). GEMINI_MODELS in .env, if set, only moves those models to the front.
- Capabilities per model: vision, JSON mode, system instructions. Models without JSON mode / system instructions
  get the instructions and schema inside the prompt, and their JSON is parsed robustly. Capability errors returned
  by the API are learned and remembered.
- 429 / RESOURCE_EXHAUSTED: the model cools down (server retry delay; a daily quota cools down until the daily
  reset at midnight Pacific time) and the next model is tried immediately. 503 / overloaded / 5xx / timeouts are
  TRANSIENT: short backoff + retry (max 4 tries per model), then an exponential cooldown (2-5 min, max 10 min,
  never until the daily reset) and the next model. Only a real per-day 429 cools down until midnight Pacific.
- Model state is persisted to data/cache/llm_models.json, so restarts remember it.
- Calls with required images only go to vision models; optional images (figures attached to an answer) are sent
  to vision models and dropped for the others.

Free-tier safety (Part 1, unchanged)
- Disk cache for every call: data/cache/gemini/<tag>_<sha(model + inputs)>.json. A cached answer from ANY model
  in the chain is reused, so a call is never paid for twice and every run is resumable.
- Client-side rate limiter (GEMINI_RPM, default 8/min) and a daily request counter persisted to
  data/cache/llm_usage.json (GEMINI_DAILY_LIMIT, default 200; the day follows Gemini's Pacific-time reset).
- When nothing is left, raises QuotaExhausted (with .retry_at) so callers degrade gracefully (never crash).
- Never passes temperature / top_p / top_k. Structured calls use JSON output with a schema.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import random
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import config


class LLMError(RuntimeError):
    """Non-retryable error (bad request, invalid key...)."""


class QuotaExhausted(LLMError):
    """All models exhausted / cooling down, daily budget spent, or no API key. Callers must degrade gracefully.
    retry_at: epoch seconds when a model is expected to be usable again (None if unknown)."""

    def __init__(self, msg: str = "", retry_at: float | None = None):
        super().__init__(msg)
        self.retry_at = retry_at


class LLMUnavailable(QuotaExhausted):
    """No GEMINI_API_KEY configured."""


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ============================================================================ Pacific time (no tzdata on Windows)


def _nth_sunday_utc(year: int, month: int, n: int, hour_utc: int) -> float:
    first_wd = calendar.weekday(year, month, 1)              # Monday = 0
    day = 1 + (6 - first_wd) % 7 + 7 * (n - 1)
    return calendar.timegm((year, month, day, hour_utc, 0, 0))


def pacific_offset_hours(ts: float) -> int:
    """UTC offset of US Pacific time at epoch ts (PDT -7 from 2nd Sunday of March 02:00, PST -8 from 1st Sunday
    of November 02:00)."""
    y = time.gmtime(ts).tm_year
    start = _nth_sunday_utc(y, 3, 2, 10)   # 02:00 PST = 10:00 UTC
    end = _nth_sunday_utc(y, 11, 1, 9)     # 02:00 PDT = 09:00 UTC
    return -7 if start <= ts < end else -8


def pacific_date(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts + pacific_offset_hours(ts) * 3600))


def next_pacific_midnight(ts: float) -> float:
    off = pacific_offset_hours(ts)
    local = ts + off * 3600
    cand = (int(local // 86400) + 1) * 86400 - off * 3600
    off2 = pacific_offset_hours(cand)                      # DST switch on the boundary day
    return (int((ts + off2 * 3600) // 86400) + 1) * 86400 - off2 * 3600 if off2 != off else cand


def humanize_wait(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 90:
        return "about a minute"
    if s < 3600:
        return f"about {round(s / 60)} minutes"
    h, m = divmod(round(s / 60), 60)
    return f"about {h} h {m:02d} min" if m else f"about {h} h"


# ============================================================================ model discovery / ranking

_EXCLUDE = ("embedding", "embed", "tts", "image", "imagen", "veo", "live", "audio", "computer-use", "robotics",
            "aqa", "banana", "antigravity", "deep-research", "omni", "learnlm", "-native")


def _version(name: str) -> tuple:
    m = re.search(r"(?:gemini|gemma)-(\d+)(?:\.(\d+))?", name)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def model_caps(name: str) -> dict:
    """Capability guess from the model family (corrected at runtime from API errors)."""
    short = name.split("/")[-1]
    if short.startswith("gemma"):
        return {"vision": False, "json_mode": False, "system": False}
    return {"vision": True, "json_mode": True, "system": True}


def model_tier(short: str) -> int:
    if short.startswith("gemini") and "flash" in short:
        return 1 if "lite" in short else 0
    if short.startswith("gemma"):
        return 2
    return 3


def rank_models(listed: list[tuple[str, list[str]]], prefer: list[str] | None = None) -> list[str]:
    """listed: [(name, supported_actions)] -> usable text models, best first.
    Order: newest flash -> flash-lite -> Gemma -> other (Pro, ...). `prefer` (GEMINI_MODELS) only moves the named
    models to the front, in the given order."""
    cands = []
    for name, actions in listed:
        short = name.split("/")[-1]
        if "generateContent" not in (actions or []) or any(b in short for b in _EXCLUDE):
            continue
        if not (short.startswith("gemini") or short.startswith("gemma")):
            continue
        cands.append(((model_tier(short), tuple(-v for v in _version(short)),
                       "preview" in short or "exp" in short, len(short)), short))
    ranked = [s for _, s in sorted(cands)]
    prefer = [p for p in (prefer or []) if p in ranked]
    return prefer + [m for m in ranked if m not in prefer]


def pick_newest_flash(models: list[tuple[str, list[str]]]) -> str | None:
    """models: [(name, supported_actions)] -> newest flash text model (non-lite, stable preferred)."""
    r = [m for m in rank_models(models) if model_tier(m) == 0]
    return r[0] if r else None


# ============================================================================ error classification

_RETRY_RES = [re.compile(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", re.I),
              re.compile(r"retry in (\d+(?:\.\d+)?)\s*s", re.I),
              re.compile(r"retry after (\d+(?:\.\d+)?)\s*s", re.I)]


def retry_delay_from_error(err: Exception) -> float | None:
    msg = str(err)
    for rx in _RETRY_RES:
        m = rx.search(msg)
        if m:
            return float(m.group(1))
    return None


_OVERLOAD_WORDS = ("unavailable", "deadline", "overloaded", "high demand", "timed out", "timeout", "internal error",
                   "connection", "remote end closed", "try again later")
_DAILY_RE = re.compile(r"per ?day|perday|requests_per_day|daily", re.I)


def _status_code(err: Exception, msg: str) -> int | None:
    code = getattr(err, "code", None)
    if isinstance(code, int):
        return code
    m = re.match(r"\s*(\d{3})\b", msg)
    return int(m.group(1)) if m else None


def classify_error(err: Exception) -> str:
    """-> 'daily_quota' | 'rate' | 'overload' | 'not_found' | 'bad_output' | 'cap_json' | 'cap_system' |
    'cap_vision' | 'fatal'

    Part 3 fix: 5xx / UNAVAILABLE / "high demand" is ALWAYS transient ('overload'), even when the message mentions
    quota or a daily limit (503 bodies can link to the quota docs). Only a real 429 / RESOURCE_EXHAUSTED that names a
    per-day quota is 'daily_quota'."""
    msg = str(err)
    low = msg.lower()
    code = _status_code(err, msg)
    if isinstance(err, (json.JSONDecodeError, ValueError)) and not code:
        return "bad_output"
    if code in (500, 502, 503, 504) or (code != 429 and "resource_exhausted" not in low
                                        and any(s in low for s in _OVERLOAD_WORDS)):
        return "overload"
    if code == 429 or "resource_exhausted" in low:
        return "daily_quota" if _DAILY_RE.search(low) else "rate"
    if "quota" in low:
        return "rate"
    if code == 404 or "not_found" in low or "is not found" in low:
        return "not_found"
    if code == 400 or "invalid_argument" in low:
        if "json mode" in low or "response_mime_type" in low or "response_schema" in low or "mime type" in low:
            return "cap_json"
        if "developer instruction" in low or "system_instruction" in low or "system instruction" in low:
            return "cap_system"
        if "image" in low or "modality" in low or "inline_data" in low:
            return "cap_vision"
    return "fatal"


OVERLOAD_COOLDOWN_S = 120.0
OVERLOAD_COOLDOWN_MAX_S = 600.0


def overload_cooldown(n: int, rng: Callable[[float, float], float] = random.uniform) -> float:
    """Cooldown for the n-th consecutive overload episode of a model: 2-2.5 min, 4-5 min, 8-10 min, then 10 min."""
    base = OVERLOAD_COOLDOWN_S * 2 ** max(0, n - 1)
    return min(OVERLOAD_COOLDOWN_MAX_S, base * rng(1.0, 1.25))


# ============================================================================ robust JSON


def parse_json_loose(text: str) -> Any:
    """Parse JSON from a model reply that may wrap it in prose or ``` fences."""
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON object in model output")
    s = min(starts)
    e = max(t.rfind("}"), t.rfind("]"))
    frag = t[s:e + 1]
    try:
        return json.loads(frag)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", frag))   # trailing commas


def validate_schema(parsed: Any, schema: Any) -> Any:
    """Validate against a pydantic model (fills defaults); raises ValueError on mismatch."""
    if schema is not None and hasattr(schema, "model_validate"):
        try:
            if hasattr(schema, "coerce"):
                parsed = schema.coerce(parsed)
            return schema.model_validate(parsed).model_dump()
        except Exception as e:  # pydantic.ValidationError
            raise ValueError(f"model output does not match schema: {str(e)[:200]}") from e
    return parsed


# ============================================================================ usage / budget


class Usage:
    """Daily counter (Pacific-time day, like Gemini's quota reset), recent request timestamps and cache hit counts,
    persisted to disk (shared by all processes of the project)."""

    def __init__(self, path=None, clock: Callable[[], float] = time.time):
        self.path = path or config.LLM_USAGE_FILE
        self.clock = clock
        self._lock = threading.Lock()

    def _today(self) -> str:
        return pacific_date(self.clock())

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        if d.get("date") != self._today():
            d = {"date": self._today(), "count": 0, "by_model": {}, "recent": d.get("recent", []),
                 "cache_hits": 0, "cache_misses": 0}
        d.setdefault("recent", [])
        d.setdefault("cache_hits", 0)
        d.setdefault("cache_misses", 0)
        d.setdefault("by_model", {})
        return d

    def _write(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def snapshot(self) -> dict:
        with self._lock:
            return self._read()

    def record(self, model: str):
        with self._lock:
            d = self._read()
            d["count"] += 1
            d["by_model"][model] = d["by_model"].get(model, 0) + 1
            now = self.clock()
            d["recent"] = [t for t in d["recent"] if now - t < 60] + [now]
            self._write(d)
            return d

    def record_cache(self, hit: bool):
        with self._lock:
            d = self._read()
            d["cache_hits" if hit else "cache_misses"] += 1
            self._write(d)


class ModelState:
    """Per-model state + capabilities + discovered model list, persisted to data/cache/llm_models.json.
    state[model] = {status: cooling|exhausted|unavailable, until: epoch, reason}"""

    def __init__(self, path=None, clock: Callable[[], float] = time.time):
        self.path = path or config.LLM_MODELS_FILE
        self.clock = clock
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        d.setdefault("discovered", [])
        d.setdefault("discovered_at", 0)
        d.setdefault("caps", {})
        d.setdefault("state", {})
        d.setdefault("strikes", {})
        now = self.clock()
        # expired -> ok. Records written before the Part 3 fix carry no "kind": an "exhausted" one may come from the
        # old classifier mistaking a transient 503 for a daily quota, so it is dropped (a real daily 429 re-marks the
        # model on its first call).
        d["state"] = {m: s for m, s in d["state"].items()
                      if s.get("until", 0) > now and not (s.get("status") == "exhausted" and "kind" not in s)}
        # overload strikes decay after an hour without a new one
        d["strikes"] = {m: s for m, s in d["strikes"].items() if now - s.get("last", 0) < 3600}
        return d

    def _write(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def snapshot(self) -> dict:
        with self._lock:
            return self._read()

    def set(self, model: str, status: str, until: float, reason: str, kind: str = ""):
        with self._lock:
            d = self._read()
            d["state"][model] = {"status": status, "until": until, "reason": reason[:160], "kind": kind or status}
            self._write(d)

    def clear(self, model: str | None = None):
        """Unblock one model (or all): drops its cooldown / exhausted state and overload strikes."""
        with self._lock:
            d = self._read()
            for key in ("state", "strikes"):
                if model is None:
                    d[key] = {}
                else:
                    d[key].pop(model, None)
            self._write(d)

    def strike(self, model: str) -> int:
        """Count one more overload episode for a model -> the episode number (1, 2, 3...)."""
        with self._lock:
            d = self._read()
            n = d["strikes"].get(model, {}).get("n", 0) + 1
            d["strikes"][model] = {"n": n, "last": self.clock()}
            self._write(d)
            return n

    def reset_strikes(self, model: str):
        with self._lock:
            d = self._read()
            if model in d["strikes"]:
                d["strikes"].pop(model)
                self._write(d)

    def set_caps(self, model: str, **caps):
        with self._lock:
            d = self._read()
            d["caps"][model] = {**model_caps(model), **d["caps"].get(model, {}), **caps}
            self._write(d)

    def set_discovered(self, models: list[str]):
        with self._lock:
            d = self._read()
            d["discovered"] = models
            d["discovered_at"] = self.clock()
            self._write(d)


@dataclass
class LLMResult:
    value: Any
    model: str | None
    cached: bool
    ms: float = 0.0
    attempts: list = field(default_factory=list)   # [(model, outcome)]


# ============================================================================ the wrapper


class LLM:
    def __init__(self, api_key: str | None = None, models: list[str] | None = None, rpm: float | None = None,
                 daily_limit: int | None = None, client=None, usage: Usage | None = None, cache_dir=None,
                 sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = print,
                 max_tries: int | None = None, state: ModelState | None = None, caps: dict | None = None):
        self.api_key = api_key if api_key is not None else config.GEMINI_API_KEY
        self._explicit_models = list(models) if models else None   # tests / callers pin the chain
        self.rpm = rpm if rpm is not None else config.GEMINI_RPM
        self.daily_limit = daily_limit if daily_limit is not None else config.GEMINI_DAILY_LIMIT
        self.max_tries = max_tries or config.GEMINI_MAX_TRIES
        self.usage = usage or Usage()
        self.state = state or ModelState(path=(self.usage.path.parent / "llm_models.json") if usage else None,
                                         clock=self.usage.clock)
        self.cache_dir = cache_dir or config.GEMINI_CACHE
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._client = client
        self._sleep = sleep
        self._log = log
        self._caps_override = caps or {}
        self._lock = threading.Lock()
        self.stats = {"cache_hits": 0, "api_calls": 0}
        self._cheap = threading.local()     # per-thread "cheapest models first" flag (see call(cheap=True))

    # ---------------------------------------------------------------- properties
    @property
    def available(self) -> bool:
        return bool(self.api_key)

    @property
    def client(self):
        if self._client is None:
            if not self.available:
                raise LLMUnavailable("GEMINI_API_KEY is not set in .env")
            from google import genai
            from google.genai import types
            self._client = genai.Client(api_key=self.api_key,
                                        http_options=types.HttpOptions(timeout=config.GEMINI_TIMEOUT_S * 1000))
        return self._client

    @property
    def models(self) -> list[str]:
        """The fallback chain, best first."""
        if self._explicit_models is not None:
            chain = list(self._explicit_models)
        else:
            disc = self.state.snapshot()["discovered"]
            if disc:
                pref = [m for m in config.GEMINI_MODELS_PREFER if m in disc]
                chain = pref + [m for m in disc if m not in pref]
            else:
                chain = list(config.GEMINI_MODELS)
        return cheapest_models(chain) if getattr(self._cheap, "active", False) else chain

    def caps(self, model: str) -> dict:
        learned = self.state.snapshot()["caps"].get(model, {})
        return {**model_caps(model), **learned, **self._caps_override.get(model, {})}

    # ---------------------------------------------------------------- discovery
    def discover(self, max_age_s: float = 6 * 3600, force: bool = False) -> list[str]:
        """Refresh the usable-model list via models.list() (free). Keeps the cached list when offline."""
        if self._explicit_models is not None or not self.available:
            return self.models
        snap = self.state.snapshot()
        if not force and snap["discovered"] and self.usage.clock() - snap["discovered_at"] < max_age_s:
            return self.models
        try:
            listed = [(m.name, list(getattr(m, "supported_actions", None) or [])) for m in self.client.models.list()]
            ranked = rank_models(listed)
            if ranked:
                self.state.set_discovered(ranked)
                self._log(f"[llm] discovered {len(ranked)} usable models: {', '.join(ranked)}")
        except Exception as e:  # noqa: BLE001 - offline / bad key: keep what we have
            self._log(f"[llm] model discovery failed ({str(e)[:120]}); using {'cached' if snap['discovered'] else 'configured'} list")
        return self.models

    # ---------------------------------------------------------------- status
    def model_states(self) -> list[dict]:
        snap = self.state.snapshot()
        used = self.usage.snapshot()["by_model"]
        out = []
        for m in self.models:
            st = snap["state"].get(m)
            c = self.caps(m)
            out.append({"name": m, "status": st["status"] if st else "ok",
                        "until": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st["until"])) if st else None,
                        "until_epoch": st["until"] if st else None, "reason": st["reason"] if st else None,
                        "used_today": used.get(m, 0), "vision": c["vision"], "json_mode": c["json_mode"],
                        "system": c["system"]})
        return out

    def budget(self) -> dict:
        """Remaining budget + model states (for logs and /api/status)."""
        d = self.usage.snapshot()
        now = self.usage.clock()
        recent = [t for t in d["recent"] if now - t < 60]
        states = self.model_states()
        active = next((m["name"] for m in states if m["status"] == "ok"), None)
        tot = d["cache_hits"] + d["cache_misses"]
        return {
            "api_key_set": self.available,
            "date": d["date"],
            "daily_limit": self.daily_limit,
            "used_today": d["count"],
            "remaining_today": max(0, self.daily_limit - d["count"]),
            "rpm_limit": self.rpm,
            "requests_last_minute": len(recent),
            "active_model": active,
            "next_daily_reset": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(next_pacific_midnight(now))),
            "models": states,
            "cache": {"hits_today": d["cache_hits"], "misses_today": d["cache_misses"],
                      "hit_rate_today": round(d["cache_hits"] / tot, 3) if tot else None},
            "session": dict(self.stats),
        }

    def budget_line(self) -> str:
        b = self.budget()
        ok = [m["name"] for m in b["models"] if m["status"] == "ok"]
        return (f"Gemini budget: {b['remaining_today']}/{b['daily_limit']} calls left today, "
                f"{b['rpm_limit']:g}/min limit, {len(ok)}/{len(b['models'])} models available"
                + (f" (active: {b['active_model']})" if b["active_model"] else ""))

    def next_available_at(self) -> float | None:
        """Epoch when some model should be usable again (None if one is usable now or nothing is known)."""
        if self.usage.snapshot()["count"] >= self.daily_limit:
            return next_pacific_midnight(self.usage.clock())
        snap = self.state.snapshot()["state"]
        untils = []
        for m in self.models:
            if m not in snap:
                return None
            untils.append(snap[m]["until"])
        return min(untils) if untils else None

    # ---------------------------------------------------------------- cache
    def _key(self, model: str, prompt: str, system: str | None, images, schema_desc) -> str:
        src = json.dumps({"model": model, "prompt": prompt, "system": system,
                          "images": [[_sha(b), mt] for b, mt in images], "schema": schema_desc},
                         sort_keys=True).encode()
        return _sha(src)

    def _cache_path(self, tag: str, key: str):
        return self.cache_dir / f"{tag}_{key[:40]}.json"

    def _images_for(self, model: str, images, policy: str):
        if not images:
            return []
        if self.caps(model)["vision"]:
            return images
        return None if policy == "required" else []

    def _lookup(self, prompt, images, schema, system, tag, policy) -> tuple[Any, str] | None:
        sd = self._schema_desc(schema)
        for m in self.models:
            imgs = self._images_for(m, images, policy)
            if imgs is None:
                continue
            p = self._cache_path(tag, self._key(m, prompt, system, imgs, sd))
            if p.exists():
                rec = json.loads(p.read_text(encoding="utf-8"))
                return (rec["parsed"] if schema is not None else rec["text"]), rec.get("model", m)
        return None

    def cached(self, prompt: str, *, images=None, schema=None, system=None, tag="gen", image_policy="required"):
        """Return the cached result for any model in the chain, or None. Never calls the API."""
        hit = self._lookup(prompt, images or [], schema, system, tag, image_policy)
        return hit[0] if hit else None

    @staticmethod
    def _schema_desc(schema):
        if schema is None:
            return None
        return schema.model_json_schema() if hasattr(schema, "model_json_schema") else schema

    # ---------------------------------------------------------------- rate limit
    def _wait_for_slot(self):
        if self.rpm <= 0:
            return
        while True:
            d = self.usage.snapshot()
            now = self.usage.clock()
            recent = sorted(t for t in d["recent"] if now - t < 60)
            if len(recent) < self.rpm:
                return
            wait = 60 - (now - recent[0]) + 0.2
            self._log(f"[llm] rate limit {self.rpm:g}/min reached, waiting {wait:.1f}s")
            self._sleep(max(0.2, wait))

    # ---------------------------------------------------------------- main call
    def generate(self, prompt: str, *, images: list[tuple[bytes, str]] | None = None, schema: Any = None,
                 system: str | None = None, tag: str = "gen", image_policy: str = "required") -> Any:
        """Cached, rate-limited, retried Gemini call with model fallback. Returns parsed JSON if schema is given,
        else text. Raises QuotaExhausted when nothing is left. See call() for metadata."""
        return self.call(prompt, images=images, schema=schema, system=system, tag=tag,
                         image_policy=image_policy).value

    def call(self, prompt: str, *, images: list[tuple[bytes, str]] | None = None, schema: Any = None,
             system: str | None = None, tag: str = "gen", image_policy: str = "required",
             cheap: bool = False) -> LLMResult:
        """Like generate() but returns LLMResult(value, model, cached, ms, attempts).
        images = [(bytes, mime)]; image_policy 'required' (vision models only) | 'optional' (dropped for others).
        cheap=True tries the cheapest models first (flash-lite, Gemma...): for tiny utility calls (translation)."""
        if cheap:
            self._cheap.active = True
            try:
                return self.call(prompt, images=images, schema=schema, system=system, tag=tag,
                                 image_policy=image_policy)
            finally:
                self._cheap.active = False
        t0 = time.time()
        images = images or []
        hit = self._lookup(prompt, images, schema, system, tag, image_policy)
        if hit is not None:
            self.stats["cache_hits"] += 1
            self.usage.record_cache(True)
            return LLMResult(hit[0], hit[1], True, (time.time() - t0) * 1000)
        if not self.available:
            raise LLMUnavailable("GEMINI_API_KEY is not set in .env")
        self.usage.record_cache(False)
        sd = self._schema_desc(schema)
        attempts: list = []
        last_err: Exception | None = None
        for _round in range(2):
            tried_any = False
            for model in self._chain():
                imgs = self._images_for(model, images, image_policy)
                if imgs is None:
                    continue
                tried_any = True
                outcome, val = self._try_model(model, prompt, system, imgs, schema, tag,
                                               self._key(model, prompt, system, imgs, sd))
                attempts.append((model, outcome))
                if outcome == "ok":
                    return LLMResult(val, model, False, (time.time() - t0) * 1000, attempts)
                last_err = val
            # nothing usable now: wait once if a cooldown ends very soon, else give up
            retry_at = self.next_available_at()
            if _round == 0 and retry_at is not None and retry_at - self.usage.clock() <= 20 and \
                    self.usage.snapshot()["count"] < self.daily_limit:
                self._sleep(max(0.5, retry_at - self.usage.clock() + 0.5))
                continue
            if not tried_any and last_err is None and image_policy == "required" and images:
                raise QuotaExhausted("No vision-capable model is available right now", retry_at)
            break
        raise QuotaExhausted(f"All Gemini models exhausted or unavailable ({str(last_err)[:200]})",
                             self.next_available_at())

    def _chain(self):
        snap = self.state.snapshot()["state"]
        for m in self.models:
            if m not in snap:
                yield m

    def _build(self, model, prompt, system, imgs, schema):
        from google.genai import types

        c = self.caps(model)
        text = prompt
        if system and not c["system"]:
            text = f"INSTRUCTIONS (follow them exactly):\n{system}\n\n---\n\n{prompt}"
        if schema is not None and not c["json_mode"]:
            text += ("\n\nReply with ONLY one JSON object (no prose, no code fences) that matches this JSON schema:\n"
                     + json.dumps(self._schema_desc(schema)))
        parts: list[Any] = []
        for i, (b, mt) in enumerate(imgs, 1):
            if len(imgs) > 1:
                parts.append(f"Image {i}:")
            parts.append(types.Part.from_bytes(data=b, mime_type=mt))
        parts.append(text)
        kw: dict[str, Any] = {}
        if system and c["system"]:
            kw["system_instruction"] = system
        if schema is not None and c["json_mode"]:
            kw["response_mime_type"] = "application/json"
            kw["response_schema"] = schema
        return parts, types.GenerateContentConfig(**kw)   # by policy: no temperature / top_p / top_k

    def _try_model(self, model, prompt, system, imgs, schema, tag, key):
        last = None
        attempt = 0
        while attempt < self.max_tries:
            d = self.usage.snapshot()
            if d["count"] >= self.daily_limit:
                raise QuotaExhausted(f"Daily budget of {self.daily_limit} Gemini calls reached (GEMINI_DAILY_LIMIT)",
                                     next_pacific_midnight(self.usage.clock()))
            self._wait_for_slot()
            parts, cfg = self._build(model, prompt, system, imgs, schema)
            d = self.usage.record(model)
            self.stats["api_calls"] += 1
            t0 = time.time()
            try:
                resp = self.client.models.generate_content(model=model, contents=parts, config=cfg)
                text = resp.text or ""
                parsed = None
                if schema is not None:
                    raw = json.loads(text) if self.caps(model)["json_mode"] else parse_json_loose(text)
                    parsed = validate_schema(raw, schema)
            except Exception as e:  # noqa: BLE001 - classified below
                last = e
                kind = classify_error(e)
                left = max(0, self.daily_limit - d["count"])
                now = self.usage.clock()
                if kind in ("cap_json", "cap_system", "cap_vision"):
                    capname = {"cap_json": "json_mode", "cap_system": "system", "cap_vision": "vision"}[kind]
                    self.state.set_caps(model, **{capname: False})
                    self._log(f"[llm] {model}: no {capname} support -> adapting the request")
                    if kind == "cap_vision" and imgs:
                        return "no_vision", e
                    continue   # same model, adapted request (does not consume a try)
                if kind == "fatal":
                    raise LLMError(f"Gemini rejected the request: {str(e)[:300]}") from e
                if kind == "not_found":
                    self.state.set(model, "unavailable", now + 24 * 3600, "model not found for this key", "not_found")
                    self._log(f"[llm] model {model} not available -> next model")
                    return "not_found", e
                if kind == "daily_quota":
                    until = next_pacific_midnight(now)
                    qid = re.search(r"quotaId\W{0,4}([A-Za-z0-9_-]+)", str(e))
                    self.state.set(model, "exhausted", until,
                                   f"daily quota reached ({qid.group(1) if qid else str(e)[:60]})", "daily_quota")
                    self._log(f"[llm] {model}: daily quota exhausted until {time.strftime('%H:%M', time.localtime(until))} "
                              f"-> next model ({left} local budget left)")
                    return "exhausted", e
                if kind == "rate":
                    hinted = retry_delay_from_error(e) or 60.0
                    self.state.set(model, "cooling", now + hinted, f"rate limited (retry in {hinted:.0f}s)", "rate")
                    self._log(f"[llm] {model}: rate limited, cooling down {hinted:.0f}s -> next model")
                    return "cooling", e
                attempt += 1
                if attempt >= self.max_tries:
                    break
                hinted = retry_delay_from_error(e)
                base = hinted if hinted else min(8.0, 1.0 * (2 ** (attempt - 1)))   # short: 1, 2, 4 s
                delay = base + random.uniform(0, 0.5 * base + 0.5)
                self._log(f"[llm] {model}: {kind} ({str(e)[:80]}) -> retry {attempt + 1}/{self.max_tries} "
                          f"in {delay:.1f}s")
                self._sleep(delay)
                continue
            path = self._cache_path(tag, key)
            path.write_text(json.dumps({"model": model, "tag": tag, "text": text, "parsed": parsed,
                                        "created": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1,
                                       ensure_ascii=False), encoding="utf-8")
            self.state.reset_strikes(model)
            left = max(0, self.daily_limit - d["count"])
            self._log(f"[llm] {tag} via {model} ok in {time.time() - t0:.1f}s | {left}/{self.daily_limit} calls "
                      f"left today")
            return "ok", parsed if schema is not None else text
        # retries used up on overload / bad output: TRANSIENT -> short exponential cooldown (2-5 min, max 10 min),
        # never until the daily reset; then the next model
        n = self.state.strike(model)
        cool = overload_cooldown(n)
        self.state.set(model, "cooling", self.usage.clock() + cool, f"overloaded ({str(last)[:80]})", "overload")
        self._log(f"[llm] {model}: still failing after {self.max_tries} tries -> cooling {cool:.0f}s "
                  f"(episode {n}), next model")
        return "busy", last


_default: LLM | None = None
_default_lock = threading.Lock()


def get_llm() -> LLM:
    global _default
    with _default_lock:
        if _default is None:
            _default = LLM()
        return _default


def budget() -> dict:
    return get_llm().budget()


def cheapest_models(models: list[str]) -> list[str]:
    """The chain reordered cheapest first (flash-lite -> Gemma -> flash -> other) for tiny utility calls."""
    order = {1: 0, 2: 1, 0: 2, 3: 3}
    return sorted(models, key=lambda m: (order[model_tier(m)], models.index(m)))


if __name__ == "__main__":   # python -m app.llm [--unblock MODEL|all]
    import argparse

    ap = argparse.ArgumentParser(description="citewise Gemini wrapper: budget and model state")
    ap.add_argument("--unblock", default="", help="clear the cooldown / exhausted state of a model ('all' = every model)")
    a = ap.parse_args()
    llm = get_llm()
    if a.unblock:
        llm.state.clear(None if a.unblock == "all" else a.unblock)
        print(f"unblocked {a.unblock}")
    print(llm.budget_line())
    for m in llm.model_states():
        print(f"  {m['name']:28s} {m['status']:10s} {m['until'] or ''}  {m['reason'] or ''}")
