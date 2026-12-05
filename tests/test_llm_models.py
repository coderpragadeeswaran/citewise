"""Part 2 model management, offline with a fake client: discovery + ranking, capabilities, JSON robustness,
cooldowns persisted across restarts, daily reset at Pacific midnight, vision routing."""
import calendar
import json

import pytest
from pydantic import BaseModel

from app.llm import (QuotaExhausted, next_pacific_midnight, pacific_date, pacific_offset_hours, parse_json_loose,
                     rank_models)
from tests.fakes import FakeAPIError, FakeModelInfo, make_llm


class Answer(BaseModel):
    answer: str


OK = json.dumps({"answer": "yes"})


def test_rank_models_filters_and_orders():
    listed = [(f"models/{n}", ["generateContent"]) for n in (
        "gemini-2.5-flash", "gemini-2.5-pro", "gemma-4-31b-it", "gemini-2.5-flash-lite", "gemini-2.5-flash-image",
        "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3-pro-image",
        "gemini-nano-banana-2.1", "gemini-omni-flash-preview", "deep-research-preview-04-2026",
        "antigravity-preview-latest", "gemini-2.5-flash-preview-tts", "gemini-live-2.5-flash")]
    listed.append(("models/gemini-embedding-001", ["embedContent"]))
    r = rank_models(listed)
    assert r == ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-2.5-flash",          # newest flash first
                 "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite",  # then flash-lite
                 "gemma-4-31b-it",                                                    # then other text models
                 "gemini-2.5-pro"]
    # GEMINI_MODELS only reorders preferences
    assert rank_models(listed, prefer=["gemini-3.5-flash-lite", "not-a-model"])[:2] == ["gemini-3.5-flash-lite",
                                                                                         "gemini-3.8-flash"]


def test_discovery_builds_chain(tmp_path):
    listed = [FakeModelInfo("models/gemini-3.5-flash"), FakeModelInfo("models/gemma-4-31b-it"),
              FakeModelInfo("models/gemini-embedding-001", ["embedContent"])]
    llm, _ = make_llm(tmp_path, models=None, listed=listed)
    assert llm.discover(force=True) == ["gemini-3.5-flash", "gemma-4-31b-it"]
    st = {m["name"]: m for m in llm.budget()["models"]}
    assert st["gemini-3.5-flash"]["vision"] and st["gemini-3.5-flash"]["json_mode"]
    assert not st["gemma-4-31b-it"]["json_mode"] and not st["gemma-4-31b-it"]["system"]


def test_json_parsing_robust():
    assert parse_json_loose('Sure! ```json\n{"answer": "yes"}\n```') == {"answer": "yes"}
    assert parse_json_loose('blah {"a": [1, 2,], } trailing') == {"a": [1, 2]}
    with pytest.raises(ValueError):
        parse_json_loose("no json here")


def test_model_without_json_mode_gets_schema_in_prompt(tmp_path):
    llm, _ = make_llm(tmp_path, {"gemma-x": ['Here you go:\n```json\n{"answer": "yes"}\n```']}, models=["gemma-x"])
    r = llm.call("q", schema=Answer, system="be nice")
    assert r.value == {"answer": "yes"} and r.model == "gemma-x" and not r.cached
    call = llm.client.models.calls[0]
    assert call["config"].response_mime_type is None and call["config"].system_instruction is None
    text = call["contents"][-1]
    assert "be nice" in text and "JSON schema" in text   # instructions + schema moved into the prompt


def test_bad_json_is_retried_then_parsed(tmp_path):
    llm, clock = make_llm(tmp_path, {"m1": ["{not json", '{"wrong": 1}', OK]})
    assert llm.generate("q", schema=Answer) == {"answer": "yes"}
    assert [c["model"] for c in llm.client.models.calls] == ["m1", "m1", "m1"]   # bad output -> retry same model
    assert len(clock.slept) == 2


def test_capability_error_is_learned(tmp_path):
    err = FakeAPIError(400, "INVALID_ARGUMENT: JSON mode is not enabled for models/m1")
    llm, _ = make_llm(tmp_path, {"m1": [err, '```{"answer": "yes"}```']}, models=["m1"])
    assert llm.generate("q", schema=Answer) == {"answer": "yes"}
    assert llm.caps("m1")["json_mode"] is False
    assert llm.client.models.calls[1]["config"].response_mime_type is None


def test_rate_limit_cools_down_and_moves_on_immediately(tmp_path):
    err = FakeAPIError(429, "RESOURCE_EXHAUSTED per minute. Please retry in 40s.")
    llm, clock = make_llm(tmp_path, {"m1": [err], "m2": [OK]})
    assert llm.generate("q", schema=Answer) == {"answer": "yes"}
    assert clock.slept == []                                    # no waiting: straight to the next model
    m1 = llm.budget()["models"][0]
    assert m1["status"] == "cooling" and m1["until_epoch"] == pytest.approx(clock.t + 40)
    assert llm.budget()["active_model"] == "m2"
    # a restart (new instance, same state file) still skips m1 ...
    llm2, _ = make_llm(tmp_path, {"m2": [OK]}, clock=clock)
    llm2.generate("q2", schema=Answer)
    assert [c["model"] for c in llm2.client.models.calls] == ["m2"]
    # ... until the cooldown has passed
    clock.t += 41
    assert llm2.budget()["models"][0]["status"] == "ok"


def test_daily_quota_cools_down_until_pacific_midnight(tmp_path):
    q = FakeAPIError(429, "RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    llm, clock = make_llm(tmp_path, {"m1": [q], "m2": [OK]})
    llm.generate("q", schema=Answer)
    m1 = llm.budget()["models"][0]
    assert m1["status"] == "exhausted" and m1["until_epoch"] == next_pacific_midnight(clock.t)


def test_overload_then_short_cooldown(tmp_path):
    busy = [FakeAPIError(503, "UNAVAILABLE high demand") for _ in range(4)]
    llm, clock = make_llm(tmp_path, {"m1": busy, "m2": [OK]})
    llm.generate("q", schema=Answer)
    assert all(d < 10 for d in clock.slept)                      # short backoff
    assert llm.budget()["models"][0]["status"] == "cooling"


def test_all_cooling_raises_with_retry_time(tmp_path):
    q = FakeAPIError(429, "RESOURCE_EXHAUSTED quota PerDay")
    llm, clock = make_llm(tmp_path, {"m1": [q], "m2": [q]})
    with pytest.raises(QuotaExhausted) as ei:
        llm.generate("q", schema=Answer)
    assert ei.value.retry_at == next_pacific_midnight(clock.t)
    assert llm.next_available_at() == ei.value.retry_at


def test_vision_calls_only_go_to_vision_models(tmp_path):
    llm, _ = make_llm(tmp_path, {"m2": [OK]}, models=["gemma-x", "m2"])
    llm.generate("describe", images=[(b"png", "image/png")], schema=Answer)
    assert [c["model"] for c in llm.client.models.calls] == ["m2"]
    # optional images: a text-only model is used, without the image
    llm2, _ = make_llm(tmp_path / "b", {"gemma-x": [OK]}, models=["gemma-x"])
    r = llm2.call("answer", images=[(b"png", "image/png")], schema=Answer, image_policy="optional")
    assert r.model == "gemma-x" and len(llm2.client.models.calls[0]["contents"]) == 1


def test_cached_call_reports_model_and_hit_rate(tmp_path):
    llm, _ = make_llm(tmp_path, {"m1": [OK]})
    a = llm.call("q", schema=Answer)
    b = llm.call("q", schema=Answer)
    assert (a.cached, b.cached, b.model) == (False, True, "m1")
    assert llm.budget()["cache"]["hit_rate_today"] == 0.5


def test_pacific_time():
    winter = calendar.timegm((2026, 1, 15, 12, 0, 0))
    summer = calendar.timegm((2026, 7, 15, 12, 0, 0))
    assert pacific_offset_hours(winter) == -8 and pacific_offset_hours(summer) == -7
    # 2026-12-01 05:00 UTC is still Nov 30 in California; the reset is 08:00 UTC on Dec 1
    t = calendar.timegm((2026, 12, 1, 5, 0, 0))
    assert pacific_date(t) == "2026-11-30"
    assert next_pacific_midnight(t) == calendar.timegm((2026, 12, 1, 8, 0, 0))
    assert next_pacific_midnight(summer) == calendar.timegm((2026, 7, 16, 7, 0, 0))
