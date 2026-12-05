"""FastAPI endpoints with a fake Gemini: status, ask (+ model/cache metadata), SSE stage order, compare, pages."""
import json

import pytest
from fastapi.testclient import TestClient

from app.answer import Engine, SessionStore
from app.main import create_app
from tests.fakes import answer_json, make_llm, prompt_text, source_blocks


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from app.index import Index
    idx = Index.load()
    if not idx.chunks:
        pytest.skip("run python -m app.ingest first")
    tmp = tmp_path_factory.mktemp("api")

    def responder(model, contents, config):
        p = prompt_text(contents)
        lab = next((k for k, v in source_blocks(p).items() if "$29" in v), "S1")
        return answer_json(grounded=[("The overdraft fee is $29 per item.", [lab])],
                           general=["Overdraft fees are common at banks."])
    llm, _ = make_llm(tmp, models=("m1",), responder=responder)
    eng = Engine(index=idx, llm=llm, sessions=SessionStore(tmp / "sessions"))
    with TestClient(create_app(engine=eng, warm=False, discover=False)) as c:
        yield c


def test_status(client):
    s = client.get("/api/status").json()
    for k in ("active_model", "models", "calls_used_today", "remaining_budget", "cache_hit_rate", "index"):
        assert k in s
    assert s["models"][0]["name"] == "m1" and s["models"][0]["status"] in ("ok", "cooling", "exhausted")


def test_ask_full_json_and_headers(client):
    r = client.post("/api/ask", json={"question": "How much is the overdraft fee?", "style": "brief"})
    assert r.status_code == 200
    d = r.json()
    assert d["llm"]["model"] == "m1" and r.headers["X-Citewise-Model"] == "m1"
    assert r.headers["X-Citewise-Cached"] in ("true", "false")
    assert d["answer"]["grounded"][0]["status"] == "supported"
    sid = d["session_id"]
    assert len(client.get(f"/api/session/{sid}").json()["turns"]) == 1
    assert client.delete(f"/api/session/{sid}").json()["deleted"] is True


def test_sse_event_order(client):
    events = []
    with client.stream("POST", "/api/ask/stream", json={"question": "overdraft fee per item?"}) as r:
        cur = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                cur = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                events.append((cur, json.loads(line.split(":", 1)[1])))
    stages = [d["stage"] for e, d in events if e == "stage" and d["status"] == "done"]
    assert stages == ["understanding", "searching", "fusing", "re-ranking", "writing", "verifying"]
    assert all("ms" in d for e, d in events if e == "stage" and d["status"] == "done")
    kinds = [e for e, _ in events]
    last_stage = max(i for i, k in enumerate(kinds) if k == "stage")
    first_sentence = kinds.index("sentence")
    assert first_sentence > last_stage                           # sentences only after verification
    assert kinds.index("follow_ups") > first_sentence and kinds[-1] == "done"


def test_compare_four_modes_no_gemini(client):
    d = client.post("/api/compare", json={"question": "What is Form MC-17?"}).json()
    assert set(d["modes"]) == {"bm25", "dense", "hybrid", "hybrid_rerank"}
    assert d["llm"]["model"] is None
    assert all(len(m["results"]) == 5 for m in d["modes"].values())


def test_docs_page_and_figure(client):
    docs = client.get("/api/docs").json()["docs"]
    assert {d["id"] for d in docs} >= {"aurora9", "meridian", "helix7", "kestrel_scan"}
    d = client.get("/api/docs/meridian").json()
    assert d["text"] and d["chunks"][0]["char_start"] == 0
    png = client.get("/api/docs/meridian/page/1.png", params={"highlight": "72,72,300,90", "text": "Meridian"})
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    fig = client.get("/api/figures/meridian_fig1.png")
    assert fig.status_code == 200 and fig.headers["content-type"].startswith("image/")
    assert client.get("/api/docs/nope").status_code == 404


def test_inspect_claim(client):
    r = client.post("/api/inspect", json={"claim": "The overdraft fee is $29 per item.", "chunk_id": "meridian_c005",
                                          "other_chunk_ids": ["meridian_c004", "aurora9_c000"]})
    assert r.status_code == 200
    d = r.json()
    assert set(d["thresholds"]) >= {"supported", "weak"}
    assert "evidence" in d["cited"] and "shared_words" in d["cited"] and "status" in d["cited"]
    assert all(o["status"] != "unsupported" for o in d["others"])
    assert client.post("/api/inspect", json={"claim": "x", "chunk_id": "nope"}).status_code == 400


def test_sessions_list_and_pages(client):
    sid = client.post("/api/ask", json={"question": "How much is the overdraft fee?"}).json()["session_id"]
    ss = client.get("/api/sessions").json()["sessions"]
    assert any(s["id"] == sid and s["title"].lower().startswith("how much") for s in ss)
    turn = client.get(f"/api/session/{sid}").json()["turns"][0]
    assert turn["result"]["answer"]["grounded"]                       # saved turns can be re-opened in the UI
    p = client.get("/api/docs/meridian/pages").json()
    assert p["pdf"] and p["count"] >= 1 and p["pages"][0]["width"] > 0


def test_ui_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "citewise" in r.text
    assert client.get("/static/js/main.js").status_code == 200
