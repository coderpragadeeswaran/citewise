"""citewise API (FastAPI).

    uvicorn app.main:app --port 8000

GET  /api/status                      active model, every model's state, calls used today, budget, cache hit rate
GET  /api/docs                        documents (+ card status)
GET  /api/docs/{id}                   text, pages, chunks with char offsets, figures, card
GET  /api/docs/{id}/page/{n}.png      rendered PDF page; ?highlight=x0,y0,x1,y1;... (PDF points) and/or ?text=...
GET  /api/figures/{id}.png            figure image
POST /api/upload                      multipart file -> background ingestion job
GET  /api/jobs/{id}                   job progress
POST /api/ask                         {question, session_id?, style?: brief|detailed|simple, doc_ids?} -> full JSON
POST /api/ask/stream                  same body -> SSE: stage events (understanding, searching, fusing, re-ranking,
                                      writing, verifying) with real timings, then each verified sentence, follow-ups, done
POST /api/compare                     {question, doc_ids?, k?} -> the 4 retrieval modes side by side (no Gemini)
GET  /api/eval                        eval/results.json
GET  /api/session/{id} | DELETE /api/session/{id}
GET  /api/sessions                    case files: past sessions (id, title = first question, turns, updated)
POST /api/inspect                     {claim, chunk_id, other_chunk_ids?} -> claim inspector evidence (local, no Gemini)
GET  /api/docs/{id}/pages             page sizes in PDF points (client-side highlight overlays)
GET  /api/chats | POST /api/chats {doc_id}            chats (data/chats/), each scoped to a document or "all"
GET  /api/chats/{id} | PATCH {title} | DELETE        one chat (turns) / rename / delete (never deletes a document)
DELETE /api/docs/{id}                 uploaded documents only (403 for built-in): index, cached files and its chats
GET  /api/jobs                        running + recent ingestion jobs
GET  /, /chat/{id}, /lab              the web app (static/); /lab is the hidden engineering view
Every response carries X-Citewise-Model / X-Citewise-Cached headers; answer bodies also carry an "llm" object.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from . import config

MAX_UPLOAD_MB = 40


class AskBody(BaseModel):
    question: str
    chat_id: str | None = None
    session_id: str | None = None
    style: str = "brief"
    doc_ids: list[str] | None = None
    language: str | None = None        # "auto" / None, or en | ta | hi (reply language chosen in the UI)
    replace_last: bool = False         # Retry: drop the chat's last turn first, then answer it again


class InspectBody(BaseModel):
    claim: str
    chunk_id: str
    other_chunk_ids: list[str] | None = None


class ChatCreate(BaseModel):
    doc_id: str = "all"


class ChatPatch(BaseModel):
    title: str


class CompareBody(BaseModel):
    question: str
    doc_ids: list[str] | None = None
    k: int = 5


def _resp(body, model=None, cached=None, status=200):
    return JSONResponse(body, status_code=status,
                        headers={"X-Citewise-Model": str(model or "none"),
                                 "X-Citewise-Cached": "n/a" if cached is None else str(bool(cached)).lower()})


class State:
    def __init__(self):
        self.engine = None
        self.jobs: dict[str, dict] = {}
        self.warmup_ms = None
        self.started = time.time()
        self.lock = threading.Lock()


def create_app(engine=None, warm: bool = True, discover: bool = True) -> FastAPI:
    st = State()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from .answer import Engine
        from .retrieve import warm_up

        st.engine = engine or Engine()
        if warm:
            st.warmup_ms = round(await asyncio.to_thread(warm_up, st.engine.index), 1)
        if discover:
            await asyncio.to_thread(st.engine.llm.discover)
        yield

    app = FastAPI(title="citewise", version="2.0", lifespan=lifespan)
    app.state.citewise = st

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Citewise-Model", "none")
        resp.headers.setdefault("X-Citewise-Cached", "n/a")
        return resp

    def E():
        if st.engine is None:
            raise HTTPException(503, "starting up")
        return st.engine

    # ---------------------------------------------------------------- status
    @app.get("/api/status")
    def status():
        e = E()
        from . import verify
        b = e.llm.budget()
        return _resp({"ok": True, "uptime_s": round(time.time() - st.started), "warmup_ms": st.warmup_ms,
                      "llm": b, "active_model": b["active_model"], "calls_used_today": b["used_today"],
                      "remaining_budget": b["remaining_today"], "cache_hit_rate": b["cache"]["hit_rate_today"],
                      "models": b["models"], "index": e.index.stats(),
                      "retrieval_params": e.retriever.params, "verify_thresholds": verify.thresholds(),
                      "coverage_threshold": config.COVERAGE.get("threshold"),
                      "jobs_running": sum(j["status"] == "running" for j in st.jobs.values())})

    # ---------------------------------------------------------------- documents
    @app.get("/api/docs")
    def docs():
        e = E()
        from .cards import load_card
        out = []
        for did, d in e.index.docs.items():
            chunks = [c for c in e.index.chunks if c["doc_id"] == did]
            card = load_card(did)
            out.append({"id": did, "title": d.get("title"), "source_path": d.get("source_path"),
                        "pages": len(d.get("pages") or []), "chunks": len(chunks),
                        "figures": sum(c["type"] == "figure" for c in chunks),
                        "ocr_chunks": sum(c["type"] == "ocr" for c in chunks), "pending": d.get("pending"),
                        "card_status": card["status"] if card else "missing",
                        "card": card.get("card") if card else None, "builtin": not _is_uploaded(d)})
        return _resp({"docs": out})

    def _doc(doc_id):
        e = E()
        if doc_id not in e.index.docs:
            raise HTTPException(404, f"unknown document '{doc_id}'")
        return e, e.index.docs[doc_id]

    @app.get("/api/docs/{doc_id}")
    def doc(doc_id: str):
        e, d = _doc(doc_id)
        from .cards import load_card
        card = load_card(doc_id)
        chunks = [{k: c.get(k) for k in ("id", "type", "page", "page_end", "char_start", "char_end", "heading_path",
                                         "text", "sentences", "figure_id", "status")}
                  for c in e.index.chunks if c["doc_id"] == doc_id]
        return _resp({"id": doc_id, "title": d.get("title"), "source_path": d.get("source_path"),
                      "text": d.get("text"), "pages": d.get("pages"), "chunks": chunks,
                      "figures": [{**f, "image_url": f"/api/figures/{f['figure_id']}.png"} for f in d.get("figures") or []],
                      "scanned_pages": d.get("scanned_pages"), "card": card},
                     model=(card or {}).get("model"), cached=(card or {}).get("cached"))

    @app.get("/api/docs/{doc_id}/pages")
    def doc_pages(doc_id: str):
        from . import pdfloc
        _, d = _doc(doc_id)
        src = d.get("source_path")
        sizes = pdfloc.page_sizes(src) if pdfloc.is_pdf(src) else []
        scanned = {p.get("page") for p in d.get("scanned_pages") or []}
        return _resp({"id": doc_id, "pdf": pdfloc.is_pdf(src), "count": len(sizes),
                      "pages": [{"n": i, "width": w, "height": h, "scanned": i in scanned}
                                for i, (w, h) in enumerate(sizes, 1)]})

    @app.get("/api/docs/{doc_id}/file")
    def doc_file(doc_id: str):
        """The original document file ("Open full document")."""
        from fastapi.responses import FileResponse
        _, d = _doc(doc_id)
        p = Path(d.get("source_path") or "")
        p = p if p.is_absolute() else config.ROOT / p
        if not p.is_file():
            raise HTTPException(404, "the original file is not available")
        media = {".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
                 ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
        return FileResponse(p, media_type=media.get(p.suffix.lower(), "application/octet-stream"),
                            headers={"Content-Disposition": f'inline; filename="{p.name}"'})

    @app.get("/api/docs/{doc_id}/page/{n}.png")
    def page_png(doc_id: str, n: int, highlight: str = Query("", description="x0,y0,x1,y1;..."),
                 text: str = Query("", description="also highlight this text (search_for)"), dpi: int = 110):
        from . import pdfloc
        _, d = _doc(doc_id)
        src = d.get("source_path")
        if not pdfloc.is_pdf(src):
            raise HTTPException(400, "page rendering is only available for PDF documents")
        if not 1 <= n <= pdfloc.page_count(src):
            raise HTTPException(404, "page out of range")
        boxes = []
        for part in filter(None, highlight.split(";")):
            try:
                v = [float(x) for x in part.split(",")]
                if len(v) == 4:
                    boxes.append(v)
            except ValueError:
                raise HTTPException(400, "highlight must be x0,y0,x1,y1;...")
        if text:
            boxes += pdfloc.find_text_boxes(src, n, text)["boxes"]
        png = pdfloc.render_page(src, n, boxes, dpi=max(50, min(dpi, 220)))
        return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/figures/{fig_id}.png")
    def figure(fig_id: str):
        e = E()
        c = e.index.chunks[e.index.pos[fig_id]] if fig_id in e.index.pos else None
        if not c or c["type"] != "figure" or not c.get("image_path"):
            raise HTTPException(404, "unknown figure")
        p = Path(c["image_path"])
        p = p if p.is_absolute() else config.ROOT / p
        if not p.exists():
            raise HTTPException(404, "figure image missing")
        ext = p.suffix.lower().lstrip(".")
        return Response(p.read_bytes(), media_type="image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}")

    # ---------------------------------------------------------------- upload + jobs
    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...)):
        e = E()
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename or "upload").name).strip("._") or "upload"
        if Path(name).suffix.lower() not in config.SUPPORTED_EXTS:
            raise HTTPException(400, f"supported types: {', '.join(sorted(config.SUPPORTED_EXTS))}")
        data = await file.read()
        if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(413, f"file larger than {MAX_UPLOAD_MB} MB")
        dest = config.UPLOADS_DIR / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "file": name, "status": "running", "progress": [], "doc_id": None, "error": None,
               "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "step": "queued", "chat_id": None}
        st.jobs[jid] = job
        threading.Thread(target=_ingest_job, args=(e, job, dest), daemon=True).start()
        return _resp({"job_id": jid, "status_url": f"/api/jobs/{jid}"})

    def _ingest_job(e, job, path):
        from .cards import ensure_cards
        from .ingest import ingest_file

        def log(msg):
            msg = str(msg)
            job["progress"].append({"t": time.strftime("%H:%M:%S"), "msg": msg})
            if "vision batch" in msg or "OCR batch" in msg:
                job["step"] = "vision"          # "Looking at charts and images"
        try:
            job["step"] = "ingesting"
            rec = ingest_file(path, use_vision=True, log=log)
            job["doc_id"] = rec["doc_id"]
            job["step"] = "indexing"
            e.index.add_document(rec)
            job["step"] = "card"
            ensure_cards(e.index, e.llm, log=log, doc_ids=[rec["doc_id"]])
            from .chats import create_chat
            job["chat_id"] = create_chat(e.sessions, rec["doc_id"])["id"]
            job.update(status="done", step="done", pending=rec.get("pending"))
        except Exception as ex:  # noqa: BLE001 - reported through the job, never crashes the app
            print(f"[upload] {type(ex).__name__}: {str(ex)[:300]}")
            job.update(status="error", step="error", error=f"{type(ex).__name__}: {str(ex)[:300]}")

    @app.get("/api/jobs")
    def jobs_list():
        return _resp({"jobs": sorted(st.jobs.values(), key=lambda j: j["started"], reverse=True)[:20]})

    @app.get("/api/jobs/{jid}")
    def jobs(jid: str):
        if jid not in st.jobs:
            raise HTTPException(404, "unknown job")
        return _resp(st.jobs[jid])

    # ---------------------------------------------------------------- ask
    def _scope(e, body: AskBody) -> tuple[str | None, list[str] | None]:
        """chat_id -> (session id, document scope). A chat's document decides the scope unless doc_ids is given."""
        if not body.chat_id:
            return body.session_id, body.doc_ids
        chat = _chat(e, body.chat_id)
        if body.replace_last and chat.get("turns"):
            chat["turns"].pop()
            e.sessions.save(chat)
        did = chat.get("doc_id") or "all"
        if body.doc_ids:
            return body.chat_id, body.doc_ids
        return body.chat_id, (None if did == "all" or did not in e.index.docs else [did])

    @app.post("/api/ask")
    def ask(body: AskBody):
        e = E()
        sid, scope = _scope(e, body)
        r = e.ask(body.question, session_id=sid, style=body.style, doc_ids=scope, lang=body.language)
        return _resp(r, model=r["llm"]["model"], cached=r["llm"]["cached"])

    @app.post("/api/ask/stream")
    async def ask_stream(body: AskBody):
        from sse_starlette.sse import EventSourceResponse

        e = E()
        sid, scope = _scope(e, body)
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()

        def on_event(kind, data):
            loop.call_soon_threadsafe(q.put_nowait, (kind, data))

        def work():
            try:
                e.ask(body.question, session_id=sid, style=body.style, doc_ids=scope, on_event=on_event,
                      lang=body.language)
            except Exception as ex:  # noqa: BLE001 - the UI shows a friendly message; details go to the log only
                print(f"[ask/stream] {type(ex).__name__}: {str(ex)[:300]}")
                on_event("error", {"error": "Something went wrong while answering. Please try again."})
            finally:
                on_event("_end", {})

        async def gen():
            t = threading.Thread(target=work, daemon=True)
            t.start()
            while True:
                kind, data = await q.get()
                if kind == "_end":
                    break
                yield {"event": kind, "data": json.dumps(data, ensure_ascii=False, default=str)}

        return EventSourceResponse(gen())

    # ---------------------------------------------------------------- compare / eval / sessions
    @app.post("/api/compare")
    def compare(body: CompareBody):
        e = E()
        from .retrieve import MODES
        out = {}
        for m in MODES:
            r = e.retriever.search(body.question, mode=m, k=max(1, min(body.k, 20)), doc_ids=body.doc_ids)
            out[m] = {"latency_ms": r["latency_ms"],
                      "results": [{k: x.get(k) for k in ("rank", "chunk_id", "doc_id", "type", "page", "score",
                                                         "trace", "figure_id")} | {"snippet": x["text"][:240]}
                                  for x in r["results"]]}
        return _resp({"question": body.question, "params": e.retriever.params, "modes": out,
                      "llm": {"model": None, "cached": None}})

    @app.get("/api/eval")
    def eval_results():
        p = config.ROOT / "eval" / "results.json"
        if not p.exists():
            raise HTTPException(404, "no eval results yet: python eval/run_eval.py --retrieval")
        d = json.loads(p.read_text(encoding="utf-8"))
        d["notes"] = _readme_section("Evaluation notes")
        return _resp(d)

    @app.post("/api/inspect")
    def inspect(body: InspectBody):
        """Claim inspector: the claim vs its cited chunk's best evidence sentence, shared words, support score with
        the thresholds, and which other retrieved chunks also support it. Local cross-encoder only."""
        e = E()
        from .textnorm import content_words
        from .verify import SourceScorer, label_for, thresholds

        ids = [body.chunk_id] + [c for c in (body.other_chunk_ids or []) if c != body.chunk_id][:6]
        ids = [c for c in ids if c in e.index.pos]
        if not ids or not body.claim.strip():
            raise HTTPException(400, "claim and a known chunk_id are required")
        srcs = [{"label": f"X{i}", "chunk_id": c} for i, c in enumerate(ids)]
        sc = SourceScorer(e.index, srcs)
        cw = content_words(body.claim)
        out = []
        for s in srcs:
            r = sc.best(body.claim, s["label"])
            ch = sc.chunk(s["label"])
            unit = (r.get("unit") or {}).get("text") or ""
            out.append({"chunk_id": s["chunk_id"], "doc_id": ch["doc_id"], "page": ch.get("page"),
                        "type": ch["type"], "heading_path": ch.get("heading_path"),
                        "doc_title": e.index.docs.get(ch["doc_id"], {}).get("title"),
                        "evidence": unit, "score": round(r["score"], 3),
                        "status": label_for(r["score"], r["numbers_ok"]),
                        "numbers_ok": r["numbers_ok"], "missing_numbers": r.get("missing_numbers") or [],
                        "shared_words": sorted(cw & content_words(unit))})
        return _resp({"claim": body.claim, "claim_words": sorted(cw), "thresholds": thresholds(),
                      "cited": out[0], "others": [o for o in out[1:] if o["status"] != "unsupported"],
                      "llm": {"model": None, "cached": None}})

    @app.get("/api/sessions")
    def list_sessions():
        e = E()
        out = []
        for f in sorted(e.sessions.folder.glob("*.json"), key=lambda x: -x.stat().st_mtime)[:100]:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - skip a broken file
                continue
            turns = d.get("turns") or []
            if not turns:
                continue
            out.append({"id": d.get("id", f.stem), "title": d.get("title") or turns[0].get("question", "")[:80],
                        "turns": len(turns), "created": d.get("created"), "updated": turns[-1].get("ts")})
        return _resp({"sessions": out})

    @app.get("/api/session/{sid}")
    def get_session(sid: str):
        e = E()
        try:
            return _resp(e.sessions.load(sid))
        except ValueError:
            raise HTTPException(400, "invalid session id")

    @app.delete("/api/session/{sid}")
    def delete_session(sid: str):
        e = E()
        try:
            return _resp({"deleted": e.sessions.delete(sid), "session_id": sid})
        except ValueError:
            raise HTTPException(400, "invalid session id")

    # ---------------------------------------------------------------- chats
    def _chat(e, cid: str) -> dict:
        try:
            p = e.sessions._path(cid)
        except ValueError:
            raise HTTPException(400, "invalid chat id")
        if not p.exists():
            raise HTTPException(404, "unknown chat")
        d = json.loads(p.read_text(encoding="utf-8"))
        d.setdefault("doc_id", "all")
        return d

    @app.get("/api/chats")
    def chats_list():
        from .chats import list_chats
        e = E()
        return _resp({"chats": list_chats(e.sessions, e.index.docs)})

    @app.post("/api/chats")
    def chats_create(body: ChatCreate):
        from .chats import ALL, create_chat, summary
        e = E()
        did = body.doc_id or ALL
        if did != ALL and did not in e.index.docs:
            raise HTTPException(404, f"unknown document '{did}'")
        return _resp(summary(create_chat(e.sessions, did), e.index.docs))

    @app.get("/api/chats/{cid}")
    def chats_get(cid: str):
        from .chats import summary
        e = E()
        d = _chat(e, cid)
        return _resp({**summary(d, e.index.docs), "turns": d.get("turns") or []})

    @app.patch("/api/chats/{cid}")
    def chats_rename(cid: str, body: ChatPatch):
        from .chats import summary
        e = E()
        d = _chat(e, cid)
        title = re.sub(r"\s+", " ", body.title or "").strip()[:120]
        if not title:
            raise HTTPException(400, "title can't be empty")
        d.update(title=title, title_source="user")
        e.sessions.save(d)
        return _resp(summary(d, e.index.docs))

    @app.delete("/api/chats/{cid}")
    def chats_delete(cid: str):
        e = E()
        _chat(e, cid)
        return _resp({"deleted": e.sessions.delete(cid), "id": cid})

    @app.delete("/api/docs/{doc_id}")
    def docs_delete(doc_id: str):
        e, d = _doc(doc_id)
        if not _is_uploaded(d):
            raise HTTPException(403, "built-in documents can't be deleted")
        return _resp(_delete_document(e, doc_id))

    @app.get("/api")
    def api_index():
        return _resp({"app": "citewise", "endpoints": [r.path for r in app.routes if r.path.startswith("/api")]})

    static = config.ROOT / "static"
    if static.exists():
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        def ui():
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

        # client-side routes (History API): refresh and deep links serve the same app shell
        app.get("/")(ui)
        app.get("/lab")(ui)

        @app.get("/chat/{cid}")
        def ui_chat(cid: str):
            return ui()

        @app.get("/favicon.ico")
        def favicon():
            return FileResponse(static / "favicon.svg", media_type="image/svg+xml")

        app.mount("/static", StaticFiles(directory=static), name="static")

    return app


def _is_uploaded(d: dict) -> bool:
    """Uploaded documents live under data/docs/uploads/; everything else is a built-in document."""
    src = d.get("source_path")
    if not src:
        return False
    p = Path(src)
    p = p if p.is_absolute() else config.ROOT / p
    try:
        p.resolve().relative_to(config.UPLOADS_DIR.resolve())
        return True
    except ValueError:
        return False


def _delete_document(e, doc_id: str) -> dict:
    """Remove an uploaded document everywhere: BM25 + FAISS index, stored record, embeddings, images, card, the
    uploaded file, and its chats."""
    import shutil

    from .chats import chats_for_doc

    d = e.index.docs[doc_id]
    src = Path(d.get("source_path") or "")
    src = src if src.is_absolute() else config.ROOT / src
    e.index.remove_document(doc_id)
    removed = []
    for p in [config.DOC_STORE / f"{doc_id}.json", config.CARDS_DIR / f"{doc_id}.json",
              *config.EMBED_CACHE.glob(f"*/{doc_id}_*.npy")]:
        if p.exists():
            p.unlink()
            removed.append(p.name)
    img = config.IMAGE_CACHE / doc_id
    if img.is_dir():
        shutil.rmtree(img, ignore_errors=True)
        removed.append(f"images/{doc_id}")
    try:
        src.resolve().relative_to(config.UPLOADS_DIR.resolve())
        if src.exists():
            src.unlink()
            removed.append(src.name)
    except ValueError:
        pass
    chats = chats_for_doc(e.sessions, doc_id)
    for f in chats:
        f.unlink(missing_ok=True)
    return {"deleted": True, "id": doc_id, "chats_deleted": len(chats), "files_removed": len(removed)}


def _readme_section(title: str) -> str:
    """The Markdown body of a '## <title>' section in README.md ('' if absent)."""
    p = config.ROOT / "README.md"
    if not p.exists():
        return ""
    text = p.read_text(encoding="utf-8")
    m = re.search(r"^##\s+" + re.escape(title) + r"\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


app = create_app()
