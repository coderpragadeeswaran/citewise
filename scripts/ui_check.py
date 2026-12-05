"""Dev-only UI check with Playwright (pip install -r requirements-dev.txt; python -m playwright install chromium).

Drives the running app (python run.py) through functional checks and the 6 screenshot checkpoints, and fails on
console errors or on technical words in the visible UI (outside /lab):

  functional: home, theme toggle, new chat (document picker), ask (real backend; cached answers are free),
              open a source + connector line, rename, delete + Undo, delete for real, command palette, back/forward,
              upload a small PDF -> its chat opens, delete the uploaded document, mobile drawer, /lab renders
  screenshots: 1 home light   2 home dark   3 answered chat + source panel (light)   4 thinking state (dark)
               5 sidebar chat "⋯" menu open   6 mobile 390 px with the source bottom sheet

    python scripts/ui_check.py --url http://127.0.0.1:8000 --out docs/screenshots
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

Q_DOC = "How much is the overdraft fee per item?"        # asked in a Meridian chat (one cached call after the first run)
Q_ALL = "Is a single crew member ever allowed to stand watch alone?"   # TEST eval question: cached for "All documents"
BANNED = re.compile(r"\b(ms|chunks?|bm25|dense|re-?rank\w*|scores?|quota|cached?|cache|gemini\w*|gemma\w*|flash|"
                    r"tokens?|retriev\w*|milliseconds?|faiss|embedding\w*|latency)\b", re.I)

# a fake stream for the "thinking" screenshot: stage events arrive, then the answer never comes (mocked, no AI call)
THINKING_MOCK = r"""
(() => {
  const real = window.fetch;
  window.fetch = (url, opts) => {
    if (String(url).includes('/api/ask/stream')) {
      const enc = new TextEncoder();
      const ev = (e, d) => enc.encode(`event: ${e}\ndata: ${JSON.stringify(d)}\n\n`);
      const steps = [[200, 'stage', {stage:'understanding', status:'start'}], [500, 'stage', {stage:'understanding', status:'done'}],
                     [800, 'found', {pages: 2, passages: 5, documents: 1}], [1100, 'stage', {stage:'writing', status:'start'}]];
      const body = new ReadableStream({ start(c) {
        for (const [t, e, d] of steps) setTimeout(() => { try { c.enqueue(ev(e, d)); } catch (x) {} }, t);
        opts?.signal?.addEventListener('abort', () => c.error(new DOMException('Aborted', 'AbortError')));
      } });
      return Promise.resolve(new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }));
    }
    return real(url, opts);
  };
})();
"""


def wait_server(url, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url + "/api/docs", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(1.5)
    return False


def api(url, path, method="GET", body=None):
    req = urllib.request.Request(url + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def tiny_pdf(path: Path):
    import pymupdf as fitz  # already a citewise dependency
    doc = fitz.open()
    page = doc.new_page()
    text = ("Zebra Care Note\n\nZebras at the Lakeside enclosure are fed hay twice a day, at 7 am and 5 pm.\n"
            "Fresh water is refilled every morning by the keeper on duty.\n"
            "A vet check is booked every 90 days, and any limping zebra is reported within 2 hours.")
    page.insert_textbox(fitz.Rect(72, 72, 520, 760), text, fontsize=12)
    doc.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--out", default="docs/screenshots")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if not wait_server(a.url):
        raise SystemExit("server not reachable")
    from playwright.sync_api import sync_playwright

    errors, fails = [], []

    def check(name, cond, detail=""):
        print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    def visible_text_ok(pg, where):
        txt = pg.evaluate("document.body.innerText")
        bad = sorted({m.group(0) for m in BANNED.finditer(txt)})
        check(f"no technical words visible: {where}", not bad, ", ".join(bad))

    with sync_playwright() as p:
        br = p.chromium.launch()

        def page_for(w, h, theme="light", mobile=False, init=None):
            ctx = br.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if mobile else 1,
                                 is_mobile=mobile, has_touch=mobile, color_scheme=theme)
            ctx.add_init_script(f"localStorage.setItem('cw.settings', JSON.stringify({{theme: '{theme}'}}));")
            if init:
                ctx.add_init_script(init)
            pg = ctx.new_page()
            pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
            pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            return ctx, pg

        def ask(pg, q):
            pg.fill(".composer-input", q)
            pg.keyboard.press("Enter")
            pg.wait_for_selector(".turn .answer", timeout=240000)
            pg.wait_for_timeout(1500)

        # ---------------------------------------------------------------- 1 + 2: home, light and dark
        ctx, pg = page_for(1440, 900, "light")
        pg.goto(a.url, wait_until="networkidle")
        pg.wait_for_selector(".doc-card")
        pg.wait_for_timeout(900)
        check("home shows 4+ document cards", pg.locator(".doc-card").count() >= 4)
        check("page title on home", pg.title().startswith("citewise"))
        visible_text_ok(pg, "home")
        pg.screenshot(path=str(out / "1-home-light.png"))
        # theme toggle (sidebar footer)
        pg.click(".theme-toggle")
        pg.wait_for_timeout(800)
        check("theme toggle switches to dark", pg.evaluate("document.documentElement.dataset.theme") == "dark")
        check("theme is remembered", "dark" in pg.evaluate("localStorage.getItem('cw.settings')"))
        pg.click(".theme-toggle")
        pg.wait_for_timeout(700)
        check("theme toggle back to light", pg.evaluate("document.documentElement.dataset.theme") == "light")
        ctx.close()

        ctx, pg = page_for(1440, 900, "dark")
        pg.goto(a.url, wait_until="networkidle")
        pg.wait_for_selector(".doc-card")
        pg.wait_for_timeout(900)
        pg.screenshot(path=str(out / "2-home-dark.png"))
        ctx.close()
        print("screenshots 1, 2 done")

        # ---------------------------------------------------------------- new chat + ask + source panel (light)
        ctx, pg = page_for(1440, 900, "light")
        pg.goto(a.url, wait_until="networkidle")
        pg.wait_for_selector(".doc-card")
        pg.click(".new-chat")
        pg.wait_for_selector(".menu .menu-item")
        pg.locator(".menu .menu-item", has_text="Meridian").click()
        pg.wait_for_url(re.compile(r"/chat/[A-Za-z0-9_-]+$"))
        pg.wait_for_selector(".starter")
        chat_id = pg.url.rsplit("/", 1)[-1]
        check("new chat opens with 6 starter questions", pg.locator(".starter").count() == 6)
        check("document header card shown", pg.locator(".doc-head-card").count() == 1)
        visible_text_ok(pg, "chat empty state")
        ask(pg, Q_DOC)
        check("answer has grounded sentences", pg.locator(".answer-text .sent").count() >= 1)
        check("answer has citation pills", pg.locator(".cite-pill").count() >= 1)
        check("trust badge in plain words", pg.locator(".trust").count() == 1)
        check("URL is /chat/{id}", pg.url.endswith(f"/chat/{chat_id}"))
        st, d = api(a.url, f"/api/chats/{chat_id}")
        check("turn saved on the server", st == 200 and len(d.get("turns", [])) == 1)
        check("local title from the first question", d.get("title", "").startswith("How Much"), d.get("title"))
        pg.locator(".cite-pill").first.click()
        pg.wait_for_selector(".src-open .page-sheet.loaded", timeout=30000)
        pg.wait_for_timeout(900)
        check("source panel shows the page with a highlight", pg.locator(".page-sheet .hl").count() >= 1)
        pg.locator(".cite-pill").first.hover()
        pg.wait_for_timeout(700)
        check("connector line drawn on pill hover", pg.locator("#connector path").count() == 1)
        visible_text_ok(pg, "answered chat")
        pg.mouse.move(700, 120)
        pg.wait_for_timeout(400)
        pg.locator(".cite-pill").first.hover()
        pg.wait_for_timeout(700)
        pg.screenshot(path=str(out / "3-answer-source-light.png"))
        print("screenshot 3 done")

        # rename (inline) + the ⋯ menu screenshot
        row = pg.locator(f'.chat-row[data-id="{chat_id}"]')
        row.hover()
        row.locator(".row-more").click()
        pg.wait_for_selector(".menu")
        pg.wait_for_timeout(350)
        pg.screenshot(path=str(out / "5-chat-menu.png"))
        print("screenshot 5 done")
        pg.locator(".menu .menu-item", has_text="Rename").click()
        pg.fill(".rename-input", "Overdraft fees")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(600)
        check("rename shows in the sidebar", pg.locator(f'.chat-row[data-id="{chat_id}"] .chat-title').inner_text() == "Overdraft fees")
        check("rename saved on the server", api(a.url, f"/api/chats/{chat_id}")[1].get("title") == "Overdraft fees")
        check("rename shows in the top bar", pg.locator(".tb-title").inner_text() == "Overdraft fees")

        # command palette + back/forward
        pg.keyboard.press("Control+k")
        pg.wait_for_selector("#palette[open] .pal-item")
        pg.keyboard.type("Go home")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".hero")
        check("palette action navigates home", pg.url.rstrip("/") == a.url.rstrip("/"))
        pg.go_back()
        pg.wait_for_selector(".turn .answer")
        check("back button restores the chat", pg.url.endswith(chat_id))
        pg.go_forward()
        pg.wait_for_selector(".hero")
        check("forward button returns home", True)
        pg.reload(wait_until="networkidle")
        pg.goto(f"{a.url}/chat/{chat_id}", wait_until="networkidle")
        pg.wait_for_selector(".turn .answer")
        check("refresh on /chat/{id} re-opens the chat", pg.locator(".turn").count() == 1)

        # delete + Undo, then delete for real (a second, "All documents" chat with a cached question)
        st, c2 = api(a.url, "/api/chats", "POST", {"doc_id": "all"})
        pg.goto(f"{a.url}/chat/{c2['id']}", wait_until="networkidle")
        pg.wait_for_selector(".chat-empty")
        ask(pg, Q_ALL)
        row = pg.locator(f'.chat-row[data-id="{c2["id"]}"]')
        row.hover()
        row.locator(".row-more").click()
        pg.locator(".menu .menu-item", has_text="Delete").click()
        pg.wait_for_selector(".toast .toast-action")
        pg.wait_for_timeout(400)
        check("deleted chat row collapses out", pg.locator(f'.chat-row[data-id="{c2["id"]}"]').count() == 0)
        check("deleting the open chat goes home", pg.locator(".hero").count() == 1)
        pg.click(".toast .toast-action")
        pg.wait_for_timeout(700)
        check("Undo brings the chat back", pg.locator(f'.chat-row[data-id="{c2["id"]}"]').count() == 1)
        check("Undo: chat still on the server", api(a.url, f"/api/chats/{c2['id']}")[0] == 200)
        row = pg.locator(f'.chat-row[data-id="{c2["id"]}"]')
        row.hover()
        row.locator(".row-more").click()
        pg.locator(".menu .menu-item", has_text="Delete").click()
        pg.wait_for_timeout(6800)
        check("delete happens after the Undo window", api(a.url, f"/api/chats/{c2['id']}")[0] == 404)
        check("built-in document is kept", api(a.url, "/api/docs/aurora9")[0] == 200)

        # upload a small PDF -> its chat opens; then delete the uploaded document
        tmp = Path(tempfile.mkdtemp()) / "zebra_care_note.pdf"
        tiny_pdf(tmp)
        pg.set_input_files("#file-input", str(tmp))
        pg.wait_for_selector(".upload-card", timeout=10000)
        pg.wait_for_url(re.compile(r"/chat/"), timeout=240000)
        pg.wait_for_selector(".doc-head-card", timeout=30000)
        pg.wait_for_timeout(600)
        check("upload opens the new document's chat", "zebra" in pg.locator(".dh-title").inner_text().lower(), pg.locator(".dh-title").inner_text())
        docs = api(a.url, "/api/docs")[1]["docs"]
        up = next((d for d in docs if d["id"].startswith("zebra_care_note")), None)
        check("uploaded document is listed (not built-in)", up is not None and up["builtin"] is False)
        if up:
            drow = pg.locator(f'.doc-row[data-doc="{up["id"]}"]')
            drow.hover()
            drow.locator(".row-more").click()
            pg.locator(".menu .menu-item", has_text="Delete document").click()
            pg.wait_for_selector("#confirm[open]")
            check("confirm dialog asks before deleting", "Delete this document and its chats?" in pg.locator("#confirm").inner_text())
            pg.locator("#confirm .btn-danger").click()
            pg.wait_for_timeout(1500)
            check("uploaded document removed", api(a.url, f"/api/docs/{up['id']}")[0] == 404)
            check("its row left the sidebar", pg.locator(f'.doc-row[data-doc="{up["id"]}"]').count() == 0)
            check("its chats were removed", not any(c["doc_id"] == up["id"] for c in api(a.url, "/api/chats")[1]["chats"]))
        ctx.close()

        # ---------------------------------------------------------------- 4: thinking state (dark, mocked stream)
        ctx, pg = page_for(1440, 900, "dark", init=THINKING_MOCK)
        pg.goto(f"{a.url}/chat/{chat_id}", wait_until="networkidle")
        pg.wait_for_selector(".turn .answer")
        pg.fill(".composer-input", "What happens if a payment bounces twice in one month?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector('.step[data-state="active"]')
        pg.wait_for_timeout(2200)
        check("thinking steps use friendly words", "Writing your answer" in pg.locator(".thinking").inner_text())
        check("skeleton placeholders while thinking", pg.locator(".skeleton .sk").count() >= 4)
        check("send turns into Stop", pg.locator(".send-btn.is-stop").count() == 1)
        pg.screenshot(path=str(out / "4-thinking-dark.png"))
        pg.click(".send-btn")
        pg.wait_for_selector(".note-error", timeout=5000)
        check("Stop shows a friendly note with Retry", "Stopped" in pg.locator(".note-error").inner_text())
        ctx.close()
        print("screenshot 4 done")

        # ---------------------------------------------------------------- 6: mobile 390 px, drawer + bottom sheet
        ctx, pg = page_for(390, 844, "light", mobile=True)
        pg.goto(f"{a.url}/chat/{chat_id}", wait_until="networkidle")
        pg.wait_for_selector(".turn .answer")
        pg.click(".menu-btn")
        pg.wait_for_timeout(500)
        check("mobile: drawer opens", pg.evaluate("document.documentElement.classList.contains('drawer-open')"))
        pg.click("#scrim", position={"x": 370, "y": 400})
        pg.wait_for_timeout(500)
        check("mobile: drawer closes on the backdrop", not pg.evaluate("document.documentElement.classList.contains('drawer-open')"))
        pg.locator(".cite-pill").first.click()
        pg.wait_for_selector(".src-open .page-sheet.loaded", timeout=30000)
        pg.wait_for_timeout(1000)
        visible_text_ok(pg, "mobile")
        pg.screenshot(path=str(out / "6-mobile-sheet.png"))
        ctx.close()
        print("screenshot 6 done")

        # ---------------------------------------------------------------- tablet + lab sanity
        ctx, pg = page_for(1024, 768, "light")
        pg.goto(f"{a.url}/chat/{chat_id}", wait_until="networkidle")
        pg.wait_for_selector(".turn .answer")
        w = pg.evaluate("document.querySelector('#sidebar').getBoundingClientRect().width")
        check("tablet: sidebar is the 64px rail", abs(w - 64) < 2, str(w))
        pg.locator(".cite-pill").first.click()
        pg.wait_for_selector(".src-open .page-sheet.loaded", timeout=30000)
        check("tablet: source panel overlays", pg.evaluate("getComputedStyle(document.querySelector('#source-panel')).position") == "fixed")
        pg.goto(f"{a.url}/lab", wait_until="networkidle")
        pg.wait_for_selector(".lab-svg", timeout=60000)
        check("/lab renders the X-Ray chart", pg.locator(".lab-svg").count() >= 1)
        ctx.close()
        br.close()

    print()
    if errors:
        print("console errors:\n  " + "\n  ".join(errors[:20]))
    print(f"{len(fails)} failed checks, {len(errors)} console errors")
    sys.exit(1 if fails or errors else 0)


if __name__ == "__main__":
    main()
