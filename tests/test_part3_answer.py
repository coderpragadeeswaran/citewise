"""Part 3 F2-F4 with a fake Gemini (no quota) on the real index:
F2 domain-aware prompt (document cards + domain-first rule, clarifying question with one-click options),
F3 second-chance retrieval with the model's standalone query, F4 translation of non-Latin-script questions."""
import json

import pytest

from app import config
from app.answer import SYSTEM, Engine, SessionStore, query_differs
from tests.fakes import answer_json, make_llm, prompt_text, source_blocks

BOSS = "what happens if the boss gets knocked out"
STANDALONE = "who takes command if the Habitat Commander is incapacitated"
RULE = "If the Habitat Commander is incapacitated, command passes first to the Systems Engineer and then to the Life Support Officer."


@pytest.fixture(scope="module")
def index():
    from app.index import Index
    idx = Index.load()
    if not idx.chunks:
        pytest.skip("run python -m app.ingest first")
    return idx


def engine(index, tmp_path, responder, models=("m1",), daily=50):
    llm, _ = make_llm(tmp_path, models=models, responder=responder, daily=daily)
    return Engine(index=index, llm=llm, sessions=SessionStore(tmp_path / "sessions")), llm


def boss_responder(model, contents, config):
    """First call: weak sources -> best guess + clarifying question. Second call (sources from the standalone
    query): the rule is in the sources -> grounded answer."""
    p = prompt_text(contents)
    lab = next((lab for lab, t in source_blocks(p).items() if "incapacitated" in t), None)
    if lab is None:
        return answer_json(grounded=[], general=["If you mean the Habitat Commander in the Aurora-9 manual, the "
                                                 "manual has a succession rule."],
                           standalone=STANDALONE, clarify="Do you mean the Habitat Commander on Aurora-9?",
                           intent="doc_question")
    d = json.loads(answer_json(grounded=[(RULE, [lab])], standalone=STANDALONE, intent="doc_question"))
    return json.dumps(d)


def test_domain_prompt_has_cards_and_rule(index, tmp_path):
    eng, llm = engine(index, tmp_path, boss_responder)
    eng.ask(BOSS)
    p = prompt_text(llm.client.models.calls[0]["contents"])
    lib = p.split("CONVERSATION SO FAR", 1)[0]
    assert lib.startswith("LIBRARY") and "Aurora-9 Lunar Habitat Operations Manual" in lib
    assert "Topics:" in lib and "Crew Roles" in lib          # compact cards: summary + topics
    assert "Domain first" in SYSTEM and "the boss" in SYSTEM and "clarify_options" in SYSTEM


def test_boss_knocked_out_regression(index, tmp_path):
    """Weak retrieval + slang: the first answer is a domain guess with a clarifying question; the second pass
    with the model's standalone query finds the succession rule and grounds it."""
    eng, llm = engine(index, tmp_path, boss_responder)
    r = eng.ask(BOSS)
    sp = r["second_pass"]
    assert sp["triggered"] and sp["used"] and sp["second_call"]
    assert sp["new_top"] >= sp["old_top"] + config.SECOND_PASS_MARGIN
    assert len(llm.client.models.calls) == 2                  # exactly ONE extra answer call
    g = r["answer"]["grounded"]
    assert g and g[0]["status"] == "supported" and g[0]["citations"][0]["chunk_id"] == "aurora9_c003"
    assert r["xray"]["second"]["query"] == STANDALONE
    assert "second pass" in r["timings_ms"]


def test_clarifying_question_with_options_when_nothing_better(index, tmp_path):
    def responder(model, contents, config):
        d = json.loads(answer_json(grounded=[], general=["If you mean the Habitat Commander, ..."],
                                   standalone="boss knocked out", clarify="Do you mean the Habitat Commander?"))
        d["clarify_options"] = ["Yes, the Habitat Commander", "No, my manager at work"]
        return json.dumps(d)
    eng, llm = engine(index, tmp_path, responder)
    r = eng.ask(BOSS)
    a = r["answer"]
    assert a["needs_clarification"] and a["clarify_options"] == ["Yes, the Habitat Commander", "No, my manager at work"]
    assert len(llm.client.models.calls) == 1                  # standalone ~ searched query -> no second pass
    assert r["second_pass"]["triggered"] is False


def test_second_pass_skipped_on_low_budget(index, tmp_path):
    eng, llm = engine(index, tmp_path, boss_responder, daily=config.SECOND_PASS_MIN_BUDGET + 0)
    llm.usage.record("m1")                                   # remaining = limit - 1 < SECOND_PASS_MIN_BUDGET
    r = eng.ask(BOSS)
    assert r["second_pass"]["triggered"] is False and "budget" in r["second_pass"]["reason"]
    assert len(llm.client.models.calls) == 1


def test_no_second_pass_when_grounded(index, tmp_path):
    def responder(model, contents, config):
        p = prompt_text(contents)
        lab = next(lab for lab, t in source_blocks(p).items() if "incapacitated" in t)
        return answer_json(grounded=[(RULE, [lab])], standalone="something else entirely different words")
    eng, llm = engine(index, tmp_path, responder)
    r = eng.ask(STANDALONE)
    assert r["second_pass"] is None and len(llm.client.models.calls) == 1


def test_query_differs():
    assert query_differs(STANDALONE, BOSS)
    assert not query_differs("minimum deposit share certificate", "What is the minimum deposit for a share certificate?")


def test_tamil_question_is_translated_on_cheapest_model(index, tmp_path):
    q = "குறைந்தபட்ச வைப்புத்தொகை எவ்வளவு, பங்கு சான்றிதழ் திறக்க?"
    seen = []

    def responder(model, contents, config):
        p = prompt_text(contents)
        seen.append((model, "Translate this question" in p))
        if "Translate this question" in p:
            return json.dumps({"english": "minimum deposit to open a Share Certificate"})
        lab = next(lab for lab, t in source_blocks(p).items() if "$1,000" in t)
        return answer_json(grounded=[("குறைந்தபட்சம் $1,000.", [lab],
                                      "The minimum opening deposit for a Share Certificate is $1,000.")],
                           language="ta")
    eng, llm = engine(index, tmp_path, responder, models=("gemini-3.8-flash", "gemini-3.5-flash-lite"))
    r = eng.ask(q)
    assert seen[0] == ("gemini-3.5-flash-lite", True)        # tiny call, cheapest model first
    assert seen[1] == ("gemini-3.8-flash", False)            # the answer keeps the normal chain
    assert r["translation"]["english"] == "minimum deposit to open a Share Certificate"
    assert r["retrieval_query"] == "minimum deposit to open a Share Certificate"
    assert r["xray"]["first"]["extra_queries"] == [q]         # the original is searched too
    assert r["answer"]["grounded"][0]["status"] == "supported"
    # cached: asking again costs nothing
    n = len(llm.client.models.calls)
    eng.ask(q)
    assert len(llm.client.models.calls) == n


def test_latin_question_is_not_translated(index, tmp_path):
    eng, llm = engine(index, tmp_path, lambda m, c, k: answer_json(general=["hi"], intent="small_talk"))
    r = eng.ask("hello there")
    assert r["translation"] is None and len(llm.client.models.calls) == 1


def test_crosslingual_model_off_by_default():
    import importlib
    import os
    if "CROSSLINGUAL_EMBED_MODEL" in os.environ:
        pytest.skip("overridden in this environment")
    assert importlib.reload(config).CROSSLINGUAL_EMBED_MODEL == ""
