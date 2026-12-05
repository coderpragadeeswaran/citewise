"""Chats (data/chats/), chat-scoped asking, local titles, key facts, and deleting uploaded documents (index removal)."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import config
from app.answer import Engine, SessionStore, verified_key_facts
from app.chats import make_title
from app.main import create_app
from tests.fakes import prompt_text, source_blocks


def _answer(grounded, general=(), key_facts=(), follow_ups=("q1?", "q2?", "q3?")):
    return json.dumps({"intent": "doc_question", "standalone_query": "", "language": "en",
                       "grounded": [{"text": t, "english": t, "citations": list(c)} for t, c in grounded],
                       "general": [{"text": t} for t in general], "follow_ups": list(follow_ups),
                       "needs_clarification": "", "clarify_options": [],
                       "key_facts": [{"value": v, "label": lab} for v, lab in key_facts]})


CARD = json.dumps({"summary": ["A tiny test note.", "It covers zebra feeding.", "Nothing else."],
                   "topics": ["zebras", "feeding", "hay", "water", "schedule"],
                   "starter_questions": ["How often are zebras fed?"] * 6})


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    from app.index import Index
    idx = Index.load()
    if not idx.chunks:
        pytest.skip("run python -m app.ingest first")
    tmp = tmp_path_factory.mktemp("chats")
    from tests.fakes import make_llm

    def responder(model, contents, cfg):
        p = prompt_text(contents)
        if "preparing the start screen" in p:
            return CARD
        blocks = source_blocks(p)
        lab = next((k for k, v in blocks.items() if "$29" in v), None)
        if lab:
            return _answer([("The overdraft fee is $29 per item.", [lab])], ["Fees vary between banks."],
                           key_facts=[("$29", "overdraft fee per item"), ("$99", "invented number")])
        zl = next((k for k, v in blocks.items() if "zebra" in v.lower()), "S1")
        return _answer([("Zebras are fed hay twice a day.", [zl])])
    llm, _ = make_llm(tmp, models=("m1",), responder=responder)
    store = SessionStore(tmp / "chats")
    eng = Engine(index=idx, llm=llm, sessions=store)
    mp = pytest.MonkeyPatch()
    for name in ("UPLOADS_DIR", "CARDS_DIR"):
        mp.setattr(config, name, tmp / name.lower())
    # uploads get their own doc store / images, embeddings stay in the shared cache (keyed by content hash)
    mp.setattr(config, "DOC_STORE", tmp / "docstore")
    mp.setattr(config, "IMAGE_CACHE", tmp / "images")
    with TestClient(create_app(engine=eng, warm=False, discover=False)) as c:
        yield c, eng, tmp
    mp.undo()


def test_make_title_is_local_and_tidy():
    assert make_title("how much is the overdraft fee?") == "How Much is the Overdraft Fee"
    assert make_title("  what does form MC-17 do for the crew on day 3") == "What Does Form MC-17 Do for…"
    assert make_title("") == "New chat"
    assert make_title("அதிகபட்ச கட்டணம் என்ன?").startswith("அதிகபட்ச")


def test_chat_crud(env):
    c, eng, _ = env
    r = c.post("/api/chats", json={"doc_id": "meridian"})
    assert r.status_code == 200
    chat = r.json()
    assert chat["doc_id"] == "meridian" and chat["title"] == "New chat" and chat["turns"] == 0
    assert any(x["id"] == chat["id"] for x in c.get("/api/chats").json()["chats"])
    got = c.get(f"/api/chats/{chat['id']}").json()
    assert got["turns"] == [] and got["doc_title"].startswith("Meridian")
    r = c.patch(f"/api/chats/{chat['id']}", json={"title": "  My fee questions "})
    assert r.json()["title"] == "My fee questions"
    assert c.patch(f"/api/chats/{chat['id']}", json={"title": "   "}).status_code == 400
    assert c.post("/api/chats", json={"doc_id": "nope"}).status_code == 404
    assert c.get("/api/chats/does-not-exist").status_code == 404
    assert c.get("/api/chats/bad id!").status_code in (400, 404)
    # deleting a chat on a built-in document never deletes the document
    assert c.delete(f"/api/chats/{chat['id']}").json()["deleted"] is True
    assert c.get(f"/api/chats/{chat['id']}").status_code == 404
    assert "meridian" in eng.index.docs
    assert c.delete(f"/api/chats/{chat['id']}").status_code == 404


def _stream(c, body):
    events, cur = [], None
    with c.stream("POST", "/api/ask/stream", json=body) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("event:"):
                cur = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                events.append((cur, json.loads(line.split(":", 1)[1])))
    return events


def test_stream_with_chat_saves_turns_scope_and_title(env):
    c, _, _ = env
    chat = c.post("/api/chats", json={"doc_id": "meridian"}).json()
    events = _stream(c, {"question": "how much is the overdraft fee?", "chat_id": chat["id"]})
    done = next(d for e, d in events if e == "done")
    assert done["session_id"] == chat["id"]
    assert {s["doc_id"] for s in done["sources"]} == {"meridian"}             # the chat's document scope
    kf = next(d for e, d in events if e == "key_facts")["key_facts"]
    assert [k["value"] for k in kf] == ["$29"]                                   # invented $99 is dropped
    got = c.get(f"/api/chats/{chat['id']}").json()
    assert len(got["turns"]) == 1 and got["title"] == "How Much is the Overdraft Fee"
    assert got["turns"][0]["result"]["answer"]["key_facts"][0]["citation"]
    # a user rename is kept on later turns
    c.patch(f"/api/chats/{chat['id']}", json={"title": "Fees"})
    _stream(c, {"question": "and per item?", "chat_id": chat["id"]})
    got = c.get(f"/api/chats/{chat['id']}").json()
    assert got["title"] == "Fees" and len(got["turns"]) == 2
    # unknown chat -> 404, never a crash
    assert c.post("/api/ask", json={"question": "hi", "chat_id": "nochat"}).status_code == 404


def test_verified_key_facts_only_from_supported_sentences():
    g = [{"text": "The fee is $29 per item.", "status": "supported",
          "citations": [{"label": "S1", "chunk_id": "c1"}]},
         {"text": "Checks clear in 5 days.", "status": "weak", "citations": [{"label": "S2", "chunk_id": "c2"}]}]
    out = verified_key_facts([{"value": "$29", "label": "fee"}, {"value": "5 days", "label": "clearing"},
                              {"value": "", "label": "x"}, {"value": "29 dollars", "label": "dup"}], g)
    assert [k["value"] for k in out] == ["$29"] and out[0]["citation"] == "S1"


def test_builtin_doc_cannot_be_deleted(env):
    c, eng, _ = env
    assert c.delete("/api/docs/meridian").status_code == 403
    assert "meridian" in eng.index.docs
    assert c.delete("/api/docs/nope").status_code == 404
    assert next(d for d in c.get("/api/docs").json()["docs"] if d["id"] == "meridian")["builtin"] is True


def test_upload_creates_chat_then_delete_removes_everything(env):
    c, eng, tmp = env
    n_chunks, n_bm25, n_faiss = len(eng.index.chunks), len(eng.index.tokens), eng.index.faiss.ntotal
    body = ("Zebra feeding schedule. " * 3 + "\n\nZebras are fed hay twice a day, at 7 am and 5 pm. "
            "Fresh water is refilled every morning by the keeper on duty. " * 4)
    r = c.post("/api/upload", files={"file": ("zebra_note.txt", body.encode(), "text/plain")})
    assert r.status_code == 200
    jid = r.json()["job_id"]
    for _ in range(300):
        job = c.get(f"/api/jobs/{jid}").json()
        if job["status"] != "running":
            break
        time.sleep(0.2)
    assert job["status"] == "done", job
    did, cid = job["doc_id"], job["chat_id"]
    assert did == "zebra_note" and cid
    assert any(j["id"] == jid for j in c.get("/api/jobs").json()["jobs"])
    chat = c.get(f"/api/chats/{cid}").json()
    assert chat["doc_id"] == did and chat["turns"] == []
    d = next(x for x in c.get("/api/docs").json()["docs"] if x["id"] == did)
    assert d["builtin"] is False
    assert len(eng.index.chunks) > n_chunks and eng.index.faiss.ntotal > n_faiss
    # the upload is searchable, scoped to its chat
    r = c.post("/api/ask", json={"question": "how often are the zebras fed?", "chat_id": cid}).json()
    assert {s["doc_id"] for s in r["sources"]} == {did}
    extra = c.post("/api/chats", json={"doc_id": did}).json()["id"]

    r = c.delete(f"/api/docs/{did}")
    assert r.status_code == 200 and r.json()["chats_deleted"] == 2
    assert did not in eng.index.docs
    assert len(eng.index.chunks) == n_chunks and len(eng.index.tokens) == n_bm25 and eng.index.faiss.ntotal == n_faiss
    assert all(ch["doc_id"] != did for ch in eng.index.chunks)
    hits = eng.retriever.search("zebras fed hay twice a day", mode="hybrid_rerank", k=5)["results"]
    assert all(h["doc_id"] != did for h in hits)
    assert not (config.DOC_STORE / f"{did}.json").exists()
    assert not (config.UPLOADS_DIR / "zebra_note.txt").exists()
    assert not list(config.EMBED_CACHE.glob(f"*/{did}_*.npy"))
    assert c.get(f"/api/chats/{cid}").status_code == 404 and c.get(f"/api/chats/{extra}").status_code == 404
    assert c.get(f"/api/docs/{did}").status_code == 404


def test_spa_routes_serve_the_app(env):
    c, _, _ = env
    for path in ("/", "/lab", "/chat/abc123"):
        r = c.get(path)
        assert r.status_code == 200 and "citewise" in r.text
    assert c.get("/favicon.ico").status_code == 200


def test_found_event_retry_language_and_file(env):
    c, eng, _ = env
    chat = c.post("/api/chats", json={"doc_id": "meridian"}).json()["id"]
    events = _stream(c, {"question": "how much is the overdraft fee?", "chat_id": chat})
    found = next(d for e, d in events if e == "found")
    assert found["pages"] >= 1 and found["passages"] >= 1
    kinds = [e for e, _ in events]
    assert kinds.index("found") < kinds.index("sentence")
    # Retry replaces the last turn instead of adding one
    r = c.post("/api/ask", json={"question": "how much is the overdraft fee?", "chat_id": chat, "replace_last": True})
    assert r.status_code == 200 and len(c.get(f"/api/chats/{chat}").json()["turns"]) == 1
    # a chosen reply language reaches the prompt; "auto" leaves the prompt (and its cache key) unchanged
    calls = eng.llm.client.models.calls
    c.post("/api/ask", json={"question": "what is the overdraft fee", "chat_id": chat, "language": "ta"})
    assert "REPLY LANGUAGE: Tamil" in prompt_text(calls[-1]["contents"])
    c.post("/api/ask", json={"question": "what is the late fee", "chat_id": chat, "language": "auto"})
    assert "REPLY LANGUAGE" not in prompt_text(calls[-1]["contents"])
    f = c.get("/api/docs/meridian/file")
    assert f.status_code == 200 and f.headers["content-type"] == "application/pdf" and f.content[:4] == b"%PDF"
