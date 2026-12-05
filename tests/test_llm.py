"""Free-tier safety of the Gemini wrapper, tested offline with a fake client (no network, no quota used)."""
import json

import pytest
from pydantic import BaseModel

from app.llm import (LLM, LLMError, LLMUnavailable, QuotaExhausted, Usage, classify_error, pick_newest_flash,
                     retry_delay_from_error)


class FakeAPIError(Exception):
    def __init__(self, code, msg):
        super().__init__(f"{code} {msg}")
        self.code = code


class FakeResp:
    def __init__(self, text):
        self.text = text


class FakeModels:
    def __init__(self, script):
        self.script = script  # model -> list of outcomes (Exception or text), consumed in order
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append({"model": model, "config": config, "contents": contents})
        seq = self.script.get(model, [])
        out = seq.pop(0) if seq else FakeAPIError(404, "NOT_FOUND model")
        if isinstance(out, Exception):
            raise out
        return FakeResp(out)

    def list(self):
        return []


class FakeClient:
    def __init__(self, script):
        self.models = FakeModels(script)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, d):
        self.slept.append(d)
        self.t += d


class Answer(BaseModel):
    answer: str


def make(tmp_path, script, models=("m1", "m2"), rpm=100, daily=50, key="k"):
    clock = Clock()
    llm = LLM(api_key=key, models=list(models), rpm=rpm, daily_limit=daily, client=FakeClient(script),
              usage=Usage(tmp_path / "usage.json", clock=clock), cache_dir=tmp_path / "cache",
              sleep=clock.sleep, log=lambda *_: None)
    return llm, clock


OK = json.dumps({"answer": "yes"})


def test_cache_prevents_second_call(tmp_path):
    llm, _ = make(tmp_path, {"m1": [OK]})
    assert llm.generate("q", schema=Answer) == {"answer": "yes"}
    assert llm.generate("q", schema=Answer) == {"answer": "yes"}   # script is empty now: must come from cache
    assert len(llm.client.models.calls) == 1
    assert llm.stats == {"cache_hits": 1, "api_calls": 1}
    # a fresh instance (new process) also hits the disk cache
    llm2, _ = make(tmp_path, {})
    assert llm2.generate("q", schema=Answer) == {"answer": "yes"}


def test_no_sampling_params_and_json_mode(tmp_path):
    llm, _ = make(tmp_path, {"m1": [OK]})
    llm.generate("q", schema=Answer)
    cfg = llm.client.models.calls[0]["config"]
    assert cfg.temperature is None and cfg.top_p is None and cfg.top_k is None
    assert cfg.response_mime_type == "application/json"


def test_rate_limit_retry_honors_server_delay(tmp_path):
    err = FakeAPIError(429, "RESOURCE_EXHAUSTED. Please retry in 7s. {'retryDelay': '7s'}")
    llm, clock = make(tmp_path, {"m1": [err, OK]})
    assert llm.generate("q", schema=Answer)["answer"] == "yes"
    assert len(clock.slept) == 1 and 7 <= clock.slept[0] <= 7 * 1.5 + 1  # delay + jitter


def test_overload_backoff_then_next_model(tmp_path):
    busy = [FakeAPIError(503, "UNAVAILABLE high demand") for _ in range(4)]
    llm, clock = make(tmp_path, {"m1": busy, "m2": [OK]})
    assert llm.generate("q", schema=Answer)["answer"] == "yes"
    calls = [c["model"] for c in llm.client.models.calls]
    assert calls == ["m1"] * 4 + ["m2"]  # max 4 tries per model
    assert len(clock.slept) == 3 and clock.slept[0] < clock.slept[-1]  # exponential


def test_daily_quota_moves_to_next_model_and_is_remembered(tmp_path):
    q = FakeAPIError(429, "RESOURCE_EXHAUSTED: Quota exceeded for metric generate_content_free_tier_requests, "
                          "limit: 0, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    llm, _ = make(tmp_path, {"m1": [q], "m2": [OK, OK]})
    assert llm.generate("q1", schema=Answer)["answer"] == "yes"
    assert llm.budget()["models"][0]["status"] == "exhausted"
    llm.generate("q2", schema=Answer)
    assert [c["model"] for c in llm.client.models.calls] == ["m1", "m2", "m2"]  # m1 not retried


def test_all_models_exhausted_raises_quota(tmp_path):
    q = FakeAPIError(429, "RESOURCE_EXHAUSTED quota PerDay")
    llm, _ = make(tmp_path, {"m1": [q], "m2": [q]})
    with pytest.raises(QuotaExhausted):
        llm.generate("q", schema=Answer)


def test_daily_budget_is_enforced_locally(tmp_path):
    llm, _ = make(tmp_path, {"m1": [OK, OK, OK]}, daily=2)
    llm.generate("a", schema=Answer)
    llm.generate("b", schema=Answer)
    with pytest.raises(QuotaExhausted):
        llm.generate("c", schema=Answer)
    assert len(llm.client.models.calls) == 2
    b = llm.budget()
    assert b["used_today"] == 2 and b["remaining_today"] == 0


def test_rpm_limiter_waits(tmp_path):
    llm, clock = make(tmp_path, {"m1": [OK, OK, OK]}, rpm=2)
    llm.generate("a", schema=Answer)
    llm.generate("b", schema=Answer)
    assert clock.slept == []
    llm.generate("c", schema=Answer)  # third request inside the same minute -> must wait
    assert clock.slept and clock.slept[0] >= 59


def test_fatal_error_not_retried(tmp_path):
    llm, _ = make(tmp_path, {"m1": [FakeAPIError(400, "INVALID_ARGUMENT bad schema")]})
    with pytest.raises(LLMError):
        llm.generate("q", schema=Answer)
    assert len(llm.client.models.calls) == 1


def test_no_key_raises_unavailable(tmp_path):
    llm, _ = make(tmp_path, {}, key="")
    with pytest.raises(LLMUnavailable):
        llm.generate("q")
    assert isinstance(LLMUnavailable("x"), QuotaExhausted)  # callers degrade the same way


def test_helpers():
    assert retry_delay_from_error(Exception("... 'retryDelay': '23s' ...")) == 23
    assert retry_delay_from_error(Exception("Please retry in 4.5s.")) == 4.5
    assert retry_delay_from_error(Exception("nothing")) is None
    assert classify_error(FakeAPIError(503, "UNAVAILABLE")) == "overload"
    assert classify_error(FakeAPIError(429, "RESOURCE_EXHAUSTED per minute")) == "rate"
    assert classify_error(FakeAPIError(429, "quotaId: GenerateRequestsPerDayPerProjectPerModel")) == "daily_quota"
    assert classify_error(FakeAPIError(404, "NOT_FOUND")) == "not_found"
    assert classify_error(FakeAPIError(400, "INVALID_ARGUMENT")) == "fatal"
    assert pick_newest_flash([("models/gemini-2.5-flash", ["generateContent"]),
                              ("models/gemini-3.5-flash-lite", ["generateContent"]),
                              ("models/gemini-3.5-flash", ["generateContent"]),
                              ("models/gemini-3.6-flash-image", ["generateContent"])]) == "gemini-3.5-flash"


def test_ingest_degrades_without_vision(tmp_path, monkeypatch):
    """With every model exhausted, ingestion still succeeds and marks figures pending."""
    from app import ingest, llm as llm_mod

    q = FakeAPIError(429, "RESOURCE_EXHAUSTED quota PerDay")
    fake, _ = make(tmp_path, {"m1": [q], "m2": [q]})
    monkeypatch.setattr(llm_mod, "_default", fake)
    monkeypatch.setattr(ingest.config, "DOC_STORE", tmp_path / "docs")
    monkeypatch.setattr(ingest.config, "IMAGE_CACHE", tmp_path / "images")
    rec = ingest.ingest_file(ingest.config.DOCS_DIR / "aurora9.pdf", use_vision=True, log=lambda *_: None)
    assert rec["pending"]["figures"] == 4
    assert all(f["status"] == "pending_vision" for f in rec["figures"])
    assert len(fake.client.models.calls) == 2  # one batched call per model, then vision stops for the doc
