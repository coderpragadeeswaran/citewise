"""Answer engine with a fake Gemini (no quota): one call per turn, layer separation, citation repair, quota-out
fallback, follow-up retrieval, small talk. Uses the real ingested index (data/cache/docs)."""
import pytest

from app.answer import GENERAL_LABEL, Engine, SessionStore, is_follow_up, retrieval_query_for
from tests.fakes import FakeAPIError, answer_json, make_llm, prompt_text, source_blocks

FACT = "The minimum opening deposit for a Share Certificate is $1,000."
FAKE = "Share Certificates also include free travel insurance worth $5,000 per trip."
Q = "What is the minimum deposit to open a Share Certificate?"


@pytest.fixture(scope="module")
def index():
    from app.index import Index
    idx = Index.load()
    if not idx.chunks:
        pytest.skip("run python -m app.ingest first")
    return idx


def label_with(prompt, needle):
    return next(lab for lab, txt in source_blocks(prompt).items() if needle in txt)


def label_without(prompt, needle):
    return next(lab for lab, txt in source_blocks(prompt).items() if needle not in txt and lab.startswith("S"))


def engine(index, tmp_path, responder=None, script=None, models=("m1",)):
    llm, _ = make_llm(tmp_path, script=script, models=models, responder=responder)
    return Engine(index=index, llm=llm, sessions=SessionStore(tmp_path / "sessions")), llm


def test_one_call_grounded_and_general_layers(index, tmp_path):
    def responder(model, contents, config):
        p = prompt_text(contents)
        return answer_json(grounded=[(FACT, [label_with(p, "$1,000")])],
                           general=["Certificates are a common way to earn a fixed return."], intent="mixed",
                           standalone="minimum opening deposit share certificate")
    eng, llm = engine(index, tmp_path, responder)
    r = eng.ask(Q, style="brief")
    assert len(llm.client.models.calls) == 1                         # ONE Gemini call per turn
    cfg = llm.client.models.calls[0]["config"]
    assert cfg.response_mime_type == "application/json" and cfg.temperature is None
    g = r["answer"]["grounded"]
    assert len(g) == 1 and g[0]["status"] == "supported" and g[0]["citations"]
    pin = g[0]["citations"][0]["pinpoint"]
    assert "$1,000" in pin["text"] and pin["char_start"] is not None and pin["page"]
    assert pin["boxes"], "PDF evidence should be located with page.search_for()"
    assert r["answer"]["general"][0]["text"].startswith("Certificates")
    assert r["answer"]["general_label"] == GENERAL_LABEL
    assert r["faithfulness"] == 1.0
    assert r["llm"]["model"] == "m1" and r["llm"]["cached"] is False
    # same turn again (fresh session) -> served from the disk cache, still one API call total
    r2 = eng.ask(Q, style="brief")
    assert r2["llm"]["cached"] is True and len(llm.client.models.calls) == 1


def test_citation_repair_and_unsupported_moved_to_general(index, tmp_path):
    def responder(model, contents, config):
        p = prompt_text(contents)
        wrong = label_without(p, "$1,000")
        return answer_json(grounded=[(FACT, [wrong]), (FAKE, [wrong])])
    eng, _ = engine(index, tmp_path, responder)
    r = eng.ask(Q)
    g = r["answer"]["grounded"]
    assert len(g) == 1 and g[0]["auto_corrected"] is True and g[0]["status"] == "supported"
    assert "$1,000" in g[0]["citations"][0]["pinpoint"]["text"]
    moved = [x for x in r["answer"]["general"] if x.get("warning")]
    assert len(moved) == 1 and moved[0]["text"] == FAKE              # never shown with a fake citation
    assert r["faithfulness"] == 0.5
    assert r["verification"]["auto_corrected"] == 1


def test_no_uncited_sentence_in_grounded_layer(index, tmp_path):
    def responder(model, contents, config):
        return answer_json(grounded=[(FACT, []), ("Members can join Meridian.", ["S9"])])   # missing / bogus labels
    eng, _ = engine(index, tmp_path, responder)
    r = eng.ask(Q)
    for g in r["answer"]["grounded"]:
        assert g["citations"] and all(c["status"] in ("supported", "weak") for c in g["citations"])
        assert all(c["label"] in {s["label"] for s in r["sources"]} for c in g["citations"])


def test_quota_out_fallback_is_extractive_cited_and_never_raises(index, tmp_path):
    q = FakeAPIError(429, "RESOURCE_EXHAUSTED quota PerDay")
    eng, llm = engine(index, tmp_path, script={"m1": [q], "m2": [q]}, models=("m1", "m2"))
    r = eng.ask(Q)
    a = r["answer"]
    assert r["llm"]["fallback"] is True
    assert a["banner"] == "We're getting a lot of questions right now, so here's what your document says directly."
    assert a["grounded"], "extractive evidence expected"
    assert all(g["citations"] and g["status"] == "supported" for g in a["grounded"])
    assert any("1,000" in g["text"] for g in a["grounded"])
    # a general-only question still gets a friendly message, no crash
    r2 = eng.ask("hello there")
    assert r2["llm"]["fallback"] is True and (r2["answer"]["grounded"] or r2["answer"]["general"])


def test_follow_up_retrieval_uses_previous_standalone_query(index, tmp_path):
    def responder(model, contents, config):
        p = prompt_text(contents)
        if "and what about for kids" in p.split("QUESTION:")[-1]:
            assert "User: How much is the overdraft fee?" in p          # history is in the one call
            return answer_json(standalone="Youth Saver account fees", intent="follow_up")
        return answer_json(standalone="overdraft fee amount Meridian")
    eng, _ = engine(index, tmp_path, responder)
    r1 = eng.ask("How much is the overdraft fee?")
    r2 = eng.ask("and what about for kids?", session_id=r1["session_id"])
    assert r2["follow_up_detected"] is True
    assert "overdraft fee amount Meridian" in r2["retrieval_query"]
    assert r2["turn"] == 2 and len(eng.sessions.load(r1["session_id"])["turns"]) == 2


def test_follow_up_detection_is_local():
    hist = [{"question": "overdraft fee?", "standalone_query": "overdraft fee"}]
    assert is_follow_up("what about kids?", hist)
    assert is_follow_up("and the second one", hist)
    assert is_follow_up("does it apply on weekends as well, for joint accounts too?", hist)
    assert not is_follow_up("How many crew members can the Wayfarer rover carry on a long traverse?", hist)
    assert not is_follow_up("what about kids?", [])
    assert retrieval_query_for("why?", hist) == ("why? overdraft fee", True)


def test_small_talk_reply_is_unlabeled_chat(index, tmp_path):
    def responder(model, contents, config):
        return answer_json(general=["Hi! Ask me anything about your documents, e.g. fees or the habitat rules."],
                           intent="small_talk", follow_ups=["What is the overdraft fee?", "a?", "b?"])
    eng, _ = engine(index, tmp_path, responder)
    r = eng.ask("hiii")
    assert r["intent"] == "small_talk" and not r["answer"]["grounded"]
    assert r["answer"]["general_label"] is None and r["answer"]["general"]
    assert len(r["answer"]["follow_ups"]) == 3


def test_multilingual_answer_verified_through_english(index, tmp_path):
    tamil = "ஷேர் சர்டிபிகேட் திறக்க குறைந்தபட்ச வைப்பு $1,000."
    def responder(model, contents, config):
        p = prompt_text(contents)
        return answer_json(grounded=[(tamil, [label_with(p, "$1,000")], FACT)], language="ta")
    eng, _ = engine(index, tmp_path, responder)
    r = eng.ask(Q)
    g = r["answer"]["grounded"][0]
    assert g["text"] == tamil and g["status"] == "supported" and r["language"] == "ta"
