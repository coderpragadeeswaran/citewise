// sources.js: the Source Panel. The real rendered PDF page with highlight boxes over the cited sentence (drawn in
// like a marker stroke), page arrows, zoom and "Open full document"; figures with a lightbox and their extracted
// data; scanned pages with the matched sentence quoted under the image; plain-text documents with the sentence
// marked. Resizable by its edge; a bottom sheet (swipe down to close) on phones. Signature detail: hovering a
// citation pill while the panel is open draws a thin animated line from the pill to the highlight on the page.
import { $, $$, h, icon, anim, reduced, clamp, isMobile, isTablet, dur } from "./dom.js";
import { api, cached, friendly } from "./api.js";
import { state, on, settings, setSetting, docTitle } from "./store.js";
import { citeKey, quoteOf } from "./answer.js";
import { showModal, closeModal } from "./settings.js";

const NS = "http://www.w3.org/2000/svg";
const cur = { docId: null, page: 1, zoom: 1, cite: null, result: null, mode: "page", token: 0 };
let els = {};
const panel = () => $("#source-panel");
const pagesOf = (id) => cached(`pages:${id}`, () => api.pages(id));
const docOf = (id) => cached(`doc:${id}`, () => api.doc(id));

export function initSources() {
  const body = h("div.sp-body", { tabindex: "-1" });
  const title = h("h2.sp-title", {}, "Document");
  const kicker = h("span.sp-kicker", {}, "Source");
  const prev = h("button.icon-btn.sm", { type: "button", "aria-label": "Previous page", onclick: () => goPage(cur.page - 1) }, icon("left"));
  const next = h("button.icon-btn.sm", { type: "button", "aria-label": "Next page", onclick: () => goPage(cur.page + 1) }, icon("right"));
  const pageLbl = h("span.sp-page.tnum", { "aria-live": "polite" }, "");
  const zOut = h("button.icon-btn.sm", { type: "button", "aria-label": "Zoom out", onclick: () => zoom(cur.zoom / 1.25) }, icon("zoomOut"));
  const zIn = h("button.icon-btn.sm", { type: "button", "aria-label": "Zoom in", onclick: () => zoom(cur.zoom * 1.25) }, icon("zoomIn"));
  const zLbl = h("button.sp-zoom.tnum", { type: "button", "aria-label": "Reset zoom", onclick: () => zoom(1) }, "100%");
  const full = h("a.btn.btn-sm.sp-full", { href: "#", target: "_blank", rel: "noopener" }, icon("external"), h("span", {}, "Open full document"));
  const resize = h("div.sp-resize", { role: "separator", "aria-orientation": "vertical", "aria-label": "Resize the source panel", tabindex: "0",
    "aria-valuemin": "340", "aria-valuemax": "900" });
  const handle = h("div.sheet-handle", { "aria-hidden": "true" }, h("span"));
  const head = h("header.sp-head", {}, h("div.sp-titles", {}, kicker, title),
    h("button.icon-btn", { type: "button", "aria-label": "Close the source panel", onclick: () => close() }, icon("x")));
  const nav = h("div.sp-nav", {}, prev, pageLbl, next);
  const zoomGroup = h("div.sp-nav", {}, zOut, zLbl, zIn);
  panel().replaceChildren(h("div.sp-inner", {}, resize, handle, head, body, h("footer.sp-foot", {}, nav, zoomGroup, h("span.spacer"), full)));
  els = { body, title, kicker, prev, next, pageLbl, zOut, zIn, zLbl, full, nav, zoomGroup, resize, handle, head };

  setWidth(settings.sourceWidth || 460);
  initResize(resize);
  initSheetSwipe();
  on("open-cite", ({ cite, result }) => openCite(cite, result));
  on("cite-hover", ({ pill, cite, result }) => hoverConnect(pill, cite, result));
  on("cite-leave", () => clearConnector());
  body.addEventListener("scroll", () => clearConnector(true), { passive: true });
  $("#view").addEventListener("scroll", () => clearConnector(true), { passive: true });
  addEventListener("resize", () => clearConnector(true));
}

// ------------------------------------------------------------------ open / close
export const isOpen = () => document.documentElement.classList.contains("src-open");

export function open() {
  if (isOpen()) return;
  const p = panel();
  p.removeAttribute("inert"); p.setAttribute("aria-hidden", "false");
  document.documentElement.classList.add("src-open");
  $("#app").classList.add("has-panel");
  if (isTablet()) { const s = $("#scrim"); s.hidden = false; s.dataset.for = "sources"; anim(s, [{ opacity: 0 }, { opacity: 1 }], { duration: dur(2) }); }
}
export function close() {
  if (!isOpen()) return;
  clearConnector(true);
  document.documentElement.classList.remove("src-open");
  const p = panel();
  p.setAttribute("aria-hidden", "true"); p.setAttribute("inert", "");
  p.style.removeProperty("--sheet-drag");
  const s = $("#scrim");
  if (s.dataset.for === "sources") { delete s.dataset.for; anim(s, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(2) }).then(() => { if (!s.dataset.for && !document.documentElement.classList.contains("drawer-open")) s.hidden = true; }); }
  setTimeout(() => { if (!isOpen()) $("#app").classList.remove("has-panel"); }, 340);
}
export const toggleDoc = (docId) => (isOpen() ? close() : openDoc(docId || cur.docId, cur.docId === docId ? cur.page : 1));
$("#scrim")?.addEventListener("click", () => { if ($("#scrim").dataset.for === "sources") close(); });

/** Show a citation in the panel. Resolves when the highlight is drawn (for the connector). */
export function openCite(cite, result, { quiet = false } = {}) {
  if (!cite) return Promise.resolve();
  cur.cite = cite; cur.result = result || cur.result;
  if (!quiet || !isOpen()) open();
  if (cite.type === "figure" && cite.figure_id) return renderFigure(cite);
  return renderPage(cite.doc_id, cite.pinpoint?.page || sourceOf(cite)?.page || 1, cite);
}
export function openDoc(docId, page = 1) {
  if (!docId || docId === "all") return Promise.resolve();
  cur.cite = null;
  open();
  return renderPage(docId, page, null);
}
const sourceOf = (cite) => (cur.result?.sources || []).find((s) => s.chunk_id === cite.chunk_id);

// ------------------------------------------------------------------ page view
async function renderPage(docId, page, cite) {
  const token = ++cur.token;
  const body = els.body;
  const newDoc = cur.docId !== docId;
  cur.docId = docId; cur.page = page;
  els.title.textContent = docTitle(docId);
  els.kicker.textContent = cite ? (cite.type === "ocr" ? "Scanned page" : "Cited passage") : "Document";
  let pages;
  try { pages = await pagesOf(docId); } catch (e) { if (token === cur.token) body.replaceChildren(errorBox(friendly(e))); return; }
  if (token !== cur.token) return;
  els.full.href = api.fileUrl(docId) + (pages.pdf ? `#page=${page}` : "");
  if (!pages.pdf || !pages.count) return renderText(docId, cite, token);
  cur.mode = "page";
  page = clamp(page, 1, pages.count); cur.page = page;
  syncNav(pages.count);
  const pg = pages.pages[page - 1];
  const key = `${docId}:${page}`;
  let sheet = $(".page-sheet", body);
  if (!sheet || sheet.dataset.key !== key) {
    sheet = h("div.page-sheet", { "data-key": key, style: { aspectRatio: `${pg.width} / ${pg.height}`, width: `${cur.zoom * 100}%` } });
    const img = h("img.page-img", { alt: `${docTitle(docId)}, page ${page}`, decoding: "async", draggable: "false" });
    const loaded = new Promise((res) => { img.onload = res; img.onerror = res; });
    img.src = api.pageUrl(docId, page);
    img.addEventListener("error", () => sheet.classList.add("failed"));
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "hl-layer"); svg.setAttribute("viewBox", `0 0 ${pg.width} ${pg.height}`); svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    sheet.append(h("div.page-shimmer"), img, svg);
    const wrap = h("div.page-wrap", {}, sheet);
    body.replaceChildren(wrap);
    if (newDoc || !cite) body.scrollTop = 0;
    anim(sheet, [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
    await loaded;
    if (token !== cur.token) return;
    sheet.classList.add("loaded");
  }
  $$(".sp-quote", body).forEach((q) => q.remove());
  drawHighlights(sheet, cite, pg);
  if (cite && (cite.type === "ocr" || pg.scanned) && cite.pinpoint?.text) {
    body.append(h("blockquote.sp-quote", {}, h("span.sp-quote-k", {}, "Matched text on this scanned page"), h("p", {}, `“${quoteOf(cite, 600)}”`)));
  }
  scrollToHighlight(sheet);
}

function drawHighlights(sheet, cite, pg) {
  const svg = $(".hl-layer", sheet);
  svg.replaceChildren();
  const boxes = cite?.pinpoint?.boxes || [];
  if (!cite || !boxes.length || (cite.pinpoint?.page && cite.pinpoint.page !== cur.page)) return;
  const [W, H] = cite.pinpoint.page_size || [pg.width, pg.height];
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  boxes.forEach((b, i) => {
    const [x0, y0, x1, y1] = b;
    const r = document.createElementNS(NS, "rect");
    const pad = 1.5;
    r.setAttribute("x", x0 - pad); r.setAttribute("y", y0 - pad);
    r.setAttribute("width", Math.max(2, x1 - x0 + pad * 2)); r.setAttribute("height", Math.max(2, y1 - y0 + pad * 2));
    r.setAttribute("rx", "2.5");
    r.setAttribute("class", "hl");
    r.style.animationDelay = `${i * 90}ms`;
    svg.append(r);
  });
}

function scrollToHighlight(sheet) {
  const first = $(".hl", sheet);
  if (!first) return;
  requestAnimationFrame(() => {
    const body = els.body, br = body.getBoundingClientRect(), r = first.getBoundingClientRect();
    const top = body.scrollTop + (r.top - br.top) - br.height * 0.3;
    body.scrollTo({ top: Math.max(0, top), behavior: reduced() ? "auto" : "smooth" });
  });
}

function syncNav(count) {
  els.nav.hidden = false; els.zoomGroup.hidden = false;
  els.pageLbl.textContent = `Page ${cur.page} of ${count}`;
  els.prev.disabled = cur.page <= 1; els.next.disabled = cur.page >= count;
  els.zLbl.textContent = `${Math.round(cur.zoom * 100)}%`;
}

async function goPage(n) {
  if (!cur.docId) return;
  const pages = await pagesOf(cur.docId).catch(() => null);
  if (!pages || n < 1 || n > pages.count) return;
  const keep = cur.cite && cur.cite.pinpoint?.page === n ? cur.cite : null;
  renderPage(cur.docId, n, keep);
}

function zoom(z) {
  cur.zoom = clamp(z, 0.6, 2.4);
  const s = $(".page-sheet", els.body);
  if (s) s.style.width = `${cur.zoom * 100}%`;
  els.zLbl.textContent = `${Math.round(cur.zoom * 100)}%`;
  clearConnector(true);
}

// ------------------------------------------------------------------ text documents (DOCX / TXT / MD)
async function renderText(docId, cite, token) {
  cur.mode = "text";
  els.nav.hidden = true; els.zoomGroup.hidden = true;
  let d;
  try { d = await docOf(docId); } catch (e) { if (token === cur.token) els.body.replaceChildren(errorBox(friendly(e))); return; }
  if (token !== cur.token) return;
  const text = d.text || "";
  const s = cite?.pinpoint?.char_start, e = cite?.pinpoint?.char_end;
  const view = h("div.text-view");
  if (s != null && e != null) {
    const from = Math.max(0, text.lastIndexOf("\n\n", Math.max(0, s - 900)));
    const to = Math.min(text.length, (text.indexOf("\n\n", e + 900) + 1 || text.length));
    view.append(paras(text.slice(from, s)), h("mark.hl-text", {}, text.slice(s, e)), paras(text.slice(e, to)));
  } else view.append(paras(text.slice(0, 6000)));
  els.body.replaceChildren(view);
  const m = $(".hl-text", view);
  if (m) requestAnimationFrame(() => m.scrollIntoView({ block: "center", behavior: reduced() ? "auto" : "smooth" }));
}
const paras = (t) => document.createTextNode(t);

// ------------------------------------------------------------------ figures
async function renderFigure(cite) {
  const token = ++cur.token;
  cur.mode = "figure"; cur.docId = cite.doc_id; cur.page = cite.pinpoint?.page || sourceOf(cite)?.page || 1;
  els.title.textContent = docTitle(cite.doc_id);
  els.kicker.textContent = "Figure";
  els.nav.hidden = true; els.zoomGroup.hidden = true;
  els.full.href = api.fileUrl(cite.doc_id) + `#page=${cur.page}`;
  const card = parseFigure(sourceOf(cite)?.text || cite.pinpoint?.text || "");
  const src = api.figureUrl(cite.figure_id);
  const img = h("img", { src, alt: card.title || "Figure", decoding: "async" });
  const imgBtn = h("button.fig-img", { type: "button", "aria-label": "Enlarge the figure", onclick: () => lightbox(src, card.title) }, img, h("span.fig-zoom", {}, icon("expand")));
  const quote = cite.pinpoint?.text;
  const fig = h("figure.fig-view", {}, imgBtn,
    h("figcaption", {},
      card.title ? h("h3.fig-title", {}, card.title) : null,
      quote ? h("p.fig-match", {}, h("span.sp-quote-k", {}, "Cited detail"), h("mark.hl-text", {}, quote)) : null,
      card.desc ? h("p.fig-desc", {}, card.desc) : null,
      card.data.length ? h("dl.fig-data", {}, card.data.map(([k, v]) => [h("dt", {}, k), h("dd.tnum", {}, v)])) : null,
      card.labels.length ? h("div.fig-labels", {}, h("span.sp-quote-k", {}, "Labels in the image"), h("div.chips", {}, card.labels.map((l) => h("span.chip.static", {}, l)))) : null),
    h("button.btn.btn-sm", { type: "button", onclick: () => renderPage(cite.doc_id, cur.page, null) }, icon("doc"), `See it on page ${cur.page}`));
  els.body.replaceChildren(fig);
  els.body.scrollTop = 0;
  anim(fig, [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
  await new Promise((res) => { if (img.complete) res(); else { img.onload = res; img.onerror = res; } });
  if (token !== cur.token) return;
}

function parseFigure(text) {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  const out = { title: "", desc: "", data: [], labels: [] };
  const rest = [];
  for (const l of lines) {
    if (l.startsWith("Data:")) out.data = l.slice(5).split(";").map((x) => x.trim()).filter(Boolean).map((x) => { const i = x.lastIndexOf(":"); return i > 0 ? [x.slice(0, i).trim(), x.slice(i + 1).trim()] : [x, ""]; });
    else if (l.startsWith("Labels:")) out.labels = l.slice(7).split(";").map((x) => x.trim()).filter((x) => x && !/^[\d.,%-]+$/.test(x)).slice(0, 12);
    else rest.push(l);
  }
  out.title = rest[0] || "";
  out.desc = rest.slice(2).join(" ") || rest[1] || "";
  return out;
}

function lightbox(src, caption) {
  const dlg = $("#lightbox");
  const img = h("img", { src, alt: caption || "Figure" });
  let zoomed = false;
  img.addEventListener("click", () => { zoomed = !zoomed; img.classList.toggle("zoomed", zoomed); });
  dlg.replaceChildren(h("div.lb-inner", {}, img, caption ? h("p.lb-cap", {}, caption) : null),
    h("button.icon-btn.lb-close", { type: "button", "aria-label": "Close", onclick: () => closeModal(dlg) }, icon("x")));
  dlg.onclick = (e) => { if (e.target === dlg) closeModal(dlg); };
  dlg.oncancel = (e) => { e.preventDefault(); closeModal(dlg); };
  showModal(dlg);
}

const errorBox = (msg) => h("div.sp-error", {}, icon("doc"), h("p", {}, msg));

// ------------------------------------------------------------------ resize (drag the edge, or arrow keys)
function setWidth(w) {
  const max = Math.min(900, Math.round(innerWidth * 0.62));
  const v = clamp(Math.round(w), 340, Math.max(340, max));
  document.documentElement.style.setProperty("--source-w", `${v}px`);
  els.resize?.setAttribute("aria-valuenow", String(v));
  return v;
}
function initResize(edge) {
  let startX = 0, startW = 0;
  const move = (e) => { setWidth(startW + (startX - e.clientX)); clearConnector(true); };
  const up = () => {
    document.documentElement.classList.remove("resizing");
    removeEventListener("pointermove", move); removeEventListener("pointerup", up);
    setSetting("sourceWidth", parseInt(getComputedStyle(document.documentElement).getPropertyValue("--source-w"), 10));
  };
  edge.addEventListener("pointerdown", (e) => {
    if (isTablet()) return;
    e.preventDefault();
    startX = e.clientX; startW = panel().getBoundingClientRect().width;
    document.documentElement.classList.add("resizing");
    addEventListener("pointermove", move); addEventListener("pointerup", up);
  });
  edge.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const w = panel().getBoundingClientRect().width + (e.key === "ArrowLeft" ? 32 : -32);
    setSetting("sourceWidth", setWidth(w));
  });
}

// ------------------------------------------------------------------ bottom sheet: swipe down to close
function initSheetSwipe() {
  let y0 = null, dy = 0;
  const start = (e) => { if (!isMobile()) return; y0 = e.touches[0].clientY; dy = 0; document.documentElement.classList.add("sheet-dragging"); };
  const move = (e) => {
    if (y0 == null) return;
    dy = Math.max(0, e.touches[0].clientY - y0);
    panel().style.setProperty("--sheet-drag", `${dy}px`);
  };
  const end = () => {
    if (y0 == null) return;
    y0 = null;
    document.documentElement.classList.remove("sheet-dragging");
    if (dy > 110) close(); else panel().style.removeProperty("--sheet-drag");
  };
  for (const el of [els.handle, els.head]) {
    el.addEventListener("touchstart", start, { passive: true });
    el.addEventListener("touchmove", move, { passive: true });
    el.addEventListener("touchend", end);
    el.addEventListener("touchcancel", end);
  }
}

// ------------------------------------------------------------------ connector line (pill -> highlight)
let hoverTimer = null, line = null;
function hoverConnect(pill, cite, result) {
  clearTimeout(hoverTimer);
  if (!isOpen() || reduced() || isTablet()) return;
  const showing = cur.cite && citeKey(cur.cite) === citeKey(cite) && cur.mode !== "text";
  if (showing) { drawConnector(pill); return; }
  hoverTimer = setTimeout(async () => {
    if (!pill.matches(":hover")) return;
    await openCite(cite, result, { quiet: true });
    setTimeout(() => { if (pill.matches(":hover")) drawConnector(pill); }, 260);
  }, 220);
}

function targetRect() {
  if (cur.mode === "figure") return $(".fig-img", els.body)?.getBoundingClientRect();
  const hl = $$(".hl", els.body);
  if (!hl.length) return null;
  const r = hl[0].getBoundingClientRect();
  return r;
}

function drawConnector(pill) {
  clearConnector(true);
  const t = targetRect();
  if (!t) return;
  const body = els.body.getBoundingClientRect();
  if (t.bottom < body.top || t.top > body.bottom) return;        // highlight scrolled out of view
  const p = pill.getBoundingClientRect();
  const x1 = p.right + 2, y1 = p.top + p.height / 2;
  const x2 = Math.max(body.left + 4, t.left - 4), y2 = clamp(t.top + Math.min(t.height, 14) / 2, body.top + 4, body.bottom - 4);
  if (x2 - x1 < 40) return;
  const svg = $("#connector");
  const mx = (x1 + x2) / 2;
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`);
  path.setAttribute("class", "conn-line");
  const dotA = document.createElementNS(NS, "circle"); dotA.setAttribute("cx", x1); dotA.setAttribute("cy", y1); dotA.setAttribute("r", "2.5"); dotA.setAttribute("class", "conn-dot");
  const dotB = document.createElementNS(NS, "circle"); dotB.setAttribute("cx", x2); dotB.setAttribute("cy", y2); dotB.setAttribute("r", "3.5"); dotB.setAttribute("class", "conn-dot end");
  const g = document.createElementNS(NS, "g");
  g.append(path, dotA, dotB);
  svg.append(g);
  const len = path.getTotalLength();
  path.style.strokeDasharray = `${len}`;
  path.style.strokeDashoffset = `${len}`;
  path.animate([{ strokeDashoffset: len }, { strokeDashoffset: 0 }], { duration: 300, easing: "cubic-bezier(.16,1,.3,1)", fill: "forwards" });
  dotB.animate([{ opacity: 0, transform: "scale(.4)" }, { opacity: 1, transform: "none" }], { duration: 220, delay: 220, fill: "both", easing: "cubic-bezier(.34,1.56,.64,1)" });
  line = g;
}
function clearConnector(instant = false) {
  clearTimeout(hoverTimer);
  const g = line; line = null;
  if (!g) return;
  if (instant || reduced()) { g.remove(); return; }
  g.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 160, fill: "forwards" }).finished.then(() => g.remove()).catch(() => g.remove());
}

/** Read-aloud: show the spoken sentence's evidence quietly (desktop only, panel already open or wide screen). */
export function followEvidence(cite, result) {
  if (!cite || isMobile()) return;
  openCite(cite, result, { quiet: isOpen() });
}
export const currentDoc = () => cur.docId;
