"""Part 3 F1: 503 / UNAVAILABLE / "high demand" is transient. It cools a model down for minutes (exponential,
max 10 min), never until the daily reset. Only a real per-day 429 cools down until midnight Pacific."""
import json

import pytest
from pydantic import BaseModel

from app.llm import ModelState, classify_error, next_pacific_midnight, overload_cooldown
from tests.fakes import FakeAPIError, make_llm


class Answer(BaseModel):
    answer: str


OK = json.dumps({"answer": "yes"})
HIGH_DEMAND = ("UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. "
               "Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}")
# a 503 body that mentions quota + daily limits (e.g. a help link) must still be transient
HIGH_DEMAND_QUOTA_WORDS = HIGH_DEMAND + " See https://ai.google.dev/gemini-api/docs/rate-limits for quota per day."


@pytest.mark.parametrize("err", [
    FakeAPIError(503, HIGH_DEMAND), FakeAPIError(503, HIGH_DEMAND_QUOTA_WORDS), FakeAPIError(500, "INTERNAL"),
    Exception("503 UNAVAILABLE. high demand, limit: 0, daily"),            # code only in the message text
    Exception("The model is overloaded. Please try again later."),
])
def test_transient_errors_are_overload(err):
    assert classify_error(err) == "overload"


def test_only_real_daily_429_is_daily_quota():
    daily = FakeAPIError(429, "RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    assert classify_error(daily) == "daily_quota"
    assert classify_error(FakeAPIError(429, "RESOURCE_EXHAUSTED GenerateRequestsPerMinutePerProjectPerModel, "
                                            "retryDelay: '17s'")) == "rate"


def test_overload_cooldown_is_exponential_and_capped():
    lo = [overload_cooldown(n, rng=lambda a, b: a) for n in range(1, 6)]
    hi = [overload_cooldown(n, rng=lambda a, b: b) for n in range(1, 6)]
    assert lo == [120, 240, 480, 600, 600]
    assert 120 <= hi[0] <= 300 and 240 <= hi[1] <= 300 and max(hi) == 600


def test_503_cools_down_minutes_not_until_daily_reset(tmp_path):
    busy = [FakeAPIError(503, HIGH_DEMAND_QUOTA_WORDS) for _ in range(4)]
    llm, clock = make_llm(tmp_path, {"m1": busy, "m2": [OK]})
    r = llm.call("q", schema=Answer)
    assert r.model == "m2"
    m1 = llm.budget()["models"][0]
    assert m1["status"] == "cooling"
    wait = m1["until_epoch"] - clock.t
    assert 120 <= wait <= 150, wait                               # first episode: 2-2.5 min
    assert m1["until_epoch"] < next_pacific_midnight(clock.t)     # never the daily reset


def test_repeated_503_episodes_back_off_then_reset_on_success(tmp_path):
    llm, clock = make_llm(tmp_path, {"m1": [FakeAPIError(503, HIGH_DEMAND)] * 8 + [OK], "m2": [OK, OK, OK]})
    waits = []
    for i in range(2):
        llm.call(f"q{i}", schema=Answer)
        waits.append(llm.budget()["models"][0]["until_epoch"] - clock.t)
        clock.t += waits[-1] + 1                                  # let the cooldown expire
    assert 120 <= waits[0] <= 150 and 240 <= waits[1] <= 300      # exponential
    assert llm.call("q-ok", schema=Answer).model == "m1"          # recovered
    assert llm.state.snapshot()["strikes"] == {}                 # success resets the back-off


def test_legacy_exhausted_record_is_unblocked(tmp_path):
    """State written by the old classifier (no 'kind') may be a mislabeled 503: it no longer blocks the model."""
    st = ModelState(tmp_path / "models.json", clock=lambda: 1000.0)
    (tmp_path / "models.json").write_text(json.dumps({"state": {
        "gemini-3.8-flash": {"status": "exhausted", "until": 99999, "reason": "daily quota reached"},
        "m-real": {"status": "exhausted", "until": 99999, "reason": "daily quota reached", "kind": "daily_quota"}}}))
    s = st.snapshot()["state"]
    assert "gemini-3.8-flash" not in s and s["m-real"]["status"] == "exhausted"
    st.clear("m-real")
    assert st.snapshot()["state"] == {}
