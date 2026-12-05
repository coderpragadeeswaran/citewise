// chat.js: the main column. Home (hero, composer, document cards, drop zone), a document chat's empty state
// (document card + starter questions), and the conversation: question headings, a "thinking" checklist mapped from
// the server's stage events, skeleton placeholders, the streamed answer, Stop / Retry, and "Jump to latest".
import { $, $$, h, icon, logoMark, anim, flip, reduced, dur, isMobile, plural, debounce } from "./dom.js";
import { api, friendly } from "./api.js";
import { state, on, emit, docTitle, newChat, chatForDoc, loadChats, upsertChat, settings } from "./store.js";
import { go, chatPath } from "./router.js";
import { askStream } from "./stream.js";
import { renderAnswer, plainText } from "./answer.js";
import { createComposer } from "./composer.js";
import { initVoice, readAloud, stopSpeaking } from "./voice.js";
import * as sources from "./sources.js";
import { toast, toastError } from "./toast.js";
import { openDrawer } from "./sidebar.js";
import { pickFile, initDropzone } from "./upload.js";

let C = null;                    // the composer
let chat = null;                 // the open chat {id, title, doc_id, doc_title, turns}
let abort = null;
const view = () => $("#view");

export function initChat() {
  C = createComposer({ onSend: (q, o) => send(q, o), onStop: stopAnswer, onAttach: pickFile });
  initVoice(C);
  on("focus-composer", () => C.focus());
  on("chat-renamed", ({ id, title }) => { if (chat?.id === id) { chat.title = title; drawTopbar(); document.title = `${title} · citewise`; } });
  on("docs", () => { if (state.route.name === "home") renderHomeDocs(); else if (chat && !chat.turns.length) renderEmpty(); });
  const jump = $("#jump");
  jump.replaceChildren(icon("arrowDown"), h("span", {}, "Jump to latest"));
  jump.addEventListener("click", () => scrollToEnd(true));
  view().addEventListener("scroll", debounce(syncJump, 60), { passive: true });
}
export const composer = () => C;

// ------------------------------------------------------------------ topbar
function topbar(kind) {
  const bar = $("#topbar");
  const menu = h("button.icon-btn.menu-btn", { type: "button", "aria-label": "Open menu", onclick: openDrawer }, icon("menu"));
  if (kind === "home") { bar.replaceChildren(menu, h("span.spacer")); return; }
  drawTopbar();
}
function drawTopbar() {
  if (!chat) return;
  const bar = $("#topbar");
  const menu = h("button.icon-btn.menu-btn", { type: "button", "aria-label": "Open menu", onclick: openDrawer }, icon("menu"));
  const isAll = chat.doc_id === "all";
  const docBtn = isAll ? h("span.doc-chip.static", {}, icon("layers"), h("span", {}, "All documents"))
    : h("button.doc-chip", { type: "button", "aria-label": `Open ${docTitle(chat.doc_id)}`, onclick: () => sources.toggleDoc(chat.doc_id) }, icon("doc"), h("span", {}, docTitle(chat.doc_id)));
  bar.replaceChildren(menu,
    h("div.tb-titles", {}, h("h1.tb-title", {}, chat.title || "New chat"), docBtn),
    h("span.spacer"),
    isAll ? null : h("button.icon-btn", { type: "button", "aria-label": "Show the document", onclick: () => sources.toggleDoc(chat.doc_id) }, icon("panelRight")));
}

// ------------------------------------------------------------------ home
export function showHome() {
  stopAnswer(true);
  chat = null; state.chatId = null;
  document.documentElement.classList.add("is-home");
  document.title = "citewise · Ask your documents";
  sources.close();
  topbar("home");
  const slot = h("div.hero-composer");
  const home = h("div.home", {},
    h("div.hero-bg", { "aria-hidden": "true" }, h("span.blob.b1"), h("span.blob.b2"), h("span.blob.b3")),
    h("section.hero", { "aria-labelledby": "hero-h" },
      h("div.hero-mark", {}, logoMark(40)),
      h("h1#hero-h.hero-title", {}, "What would you like to know?"),
      h("p.hero-sub", {}, "Ask in your own words. Every answer is checked against the page it came from."),
      slot),
    h("section.home-docs", { "aria-labelledby": "docs-h" },
      h("div.section-head", {}, h("h2#docs-h", {}, "Your documents"), h("span.muted.tnum#docs-count")),
      h("div.doc-grid#doc-grid")),
    dropzone());
  view().replaceChildren(home);
  view().scrollTop = 0;
  C.mount(slot, { home: true });
  renderHomeDocs();
  emit("active-chat");
  $("#jump").hidden = true;
}

function renderHomeDocs() {
  const grid = $("#doc-grid");
  if (!grid) return;
  $("#docs-count").textContent = state.docs.length ? plural(state.docs.length, "document") : "";
  grid.replaceChildren(...state.docs.map((d, i) => {
    const card = d.card || {};
    const summary = (card.summary || []).slice(0, 2).join(" ") || "Ask anything about this document.";
    const qs = (card.starter_questions || []).slice(0, 2);
    const open = async () => { try { const c = await chatForDoc(d.id); go(chatPath(c.id)); } catch (e) { toastError(friendly(e)); } };
    const el = h("article.doc-card", { style: { animationDelay: `${i * 50}ms` } },
      h("button.doc-card-main", { type: "button", onclick: open, "aria-label": `Open ${d.title}` },
        h("span.doc-card-ico", {}, icon("doc")),
        h("h3.doc-card-title", {}, d.title),
        h("p.doc-card-sum", {}, summary),
        h("span.doc-card-meta.tnum", {}, d.pages ? plural(d.pages, "page") : "Document")),
      qs.length ? h("div.doc-card-qs", {}, qs.map((q) => h("button.q-link", { type: "button", onclick: () => askIn(d.id, q) }, icon("right"), h("span", {}, q)))) : null);
    return el;
  }));
}

function dropzone() {
  const dz = h("section.dropzone", { "aria-label": "Add a document" },
    h("span.dz-ico", {}, icon("upload")),
    h("div", {}, h("p.dz-title", {}, "Add your own document"),
      h("p.muted", {}, "Drop a PDF, Word, text or Markdown file here, or ", h("button.link-btn", { type: "button", onclick: pickFile }, "browse"), ".")));
  initDropzone(dz);
  return dz;
}

async function askIn(docId, q) {
  try {
    const c = await newChat(docId);
    await go(chatPath(c.id));
    ask(q);
  } catch (e) { toastError(friendly(e)); }
}

// ------------------------------------------------------------------ chat
export async function showChat(id) {
  stopAnswer(true);
  document.documentElement.classList.remove("is-home");
  let d;
  try {
    d = await Promise.race([api.chat(id), new Promise((r) => setTimeout(() => r(null), 280))]);
    if (d === null) { renderLoading(); d = await api.chat(id); }
  } catch (e) {
    toast(e.status === 404 ? "That chat isn't available anymore." : friendly(e));
    go("/", { replace: true, transition: false });
    return;
  }
  if (state.route.name !== "chat" || state.route.id !== id) return;
  if (chat?.doc_id !== d.doc_id) sources.close();
  chat = d; state.chatId = id;
  document.title = `${chat.title || "New chat"} · citewise`;
  topbar("chat");
  const conv = h("div.conv#conv");
  view().replaceChildren(conv);
  if (!chat.turns.length) renderEmpty();
  else chat.turns.forEach((t, i) => conv.append(savedTurn(t, i === chat.turns.length - 1)));
  C.mount($("#dock-slot"));
  emit("active-chat");
  requestAnimationFrame(() => { scrollToEnd(false); syncJump(); });
}

function renderLoading() {
  view().replaceChildren(h("div.conv", {}, h("div.skeleton.page-skel", { "aria-hidden": "true" }, h("span.sk.sk-line", { style: { width: "55%", height: "22px" } }), h("span.sk.sk-line"), h("span.sk.sk-line", { style: { width: "80%" } }))));
}

function renderEmpty() {
  const conv = $("#conv");
  if (!conv || !chat) return;
  const isAll = chat.doc_id === "all";
  const d = state.docMap[chat.doc_id];
  let header, starters;
  if (isAll) {
    header = h("header.doc-head-card", {},
      h("span.dh-ico", {}, icon("layers")),
      h("div.dh-body", {}, h("p.dh-kicker", {}, "Asking across"), h("h2.dh-title", {}, "All documents"),
        h("p.dh-sum", {}, "Questions here search every document at once, and each answer shows exactly which document and page it came from."),
        h("div.chips", {}, state.docs.map((x) => h("span.chip.static", {}, icon("doc"), x.title)))));
    starters = state.docs.flatMap((x) => (x.card?.starter_questions || []).slice(0, 2)).slice(0, 6);
  } else {
    const card = d?.card || {};
    header = h("header.doc-head-card", {},
      h("span.dh-ico", {}, icon("doc")),
      h("div.dh-body", {}, h("p.dh-kicker.tnum", {}, d?.pages ? plural(d.pages, "page") : "Document"),
        h("h2.dh-title", {}, d?.title || docTitle(chat.doc_id)),
        (card.summary || []).length ? h("p.dh-sum", {}, card.summary.join(" ")) : null,
        (card.topics || []).length ? h("div.chips", {}, card.topics.map((t) => h("span.chip.static", {}, t))) : null),
      h("button.btn.btn-sm.dh-open", { type: "button", onclick: () => sources.openDoc(chat.doc_id, 1) }, icon("book"), "Open document"));
    starters = (card.starter_questions || []).slice(0, 6);
  }
  const grid = starters.length ? h("div.starter-grid", {}, starters.map((q, i) =>
    h("button.starter", { type: "button", style: { animationDelay: `${120 + i * 45}ms` }, onclick: () => ask(q) }, h("span", {}, q), icon("right")))) : null;
  conv.replaceChildren(h("div.chat-empty", {}, header, grid ? h("h3.starter-h", {}, "Try asking") : null, grid));
}

function savedTurn(t, isLast) {
  const turn = turnShell(t.question);
  const body = $(".turn-body", turn);
  const result = t.result || { question: t.question, answer: { grounded: [], general: [{ text: t.answer_text || "" }] } };
  result.question = result.question || t.question;
  body.append(h("div.answer-wrap", {}, renderAnswer(result, answerOpts(result, turn, isLast))));
  return turn;
}

function turnShell(question) {
  return h("article.turn", {}, h("h2.q-heading", {}, question), h("div.turn-body"));
}

function answerOpts(result, turn, isLast) {
  return {
    isLast,
    onAsk: (q) => ask(q),
    onRetry: () => retry(turn, result.question),
    onRead: () => readAloud(result, $(".answer", turn)),
  };
}

// ------------------------------------------------------------------ asking
async function send(q, opts) {
  if (state.generating) return;
  if (state.route.name === "home" || !chat) {
    try {
      const c = await newChat(opts.scope || "all");
      C.clear();
      await go(chatPath(c.id));
    } catch (e) { toastError(friendly(e)); return; }
  }
  ask(q, opts);
}

export async function ask(question, { replaceLast = false } = {}) {
  if (state.generating || !chat || !question.trim()) return;
  stopSpeaking();
  const conv = $("#conv");
  const myChat = chat;
  state.generating = true;
  C.setGenerating(true);
  C.clear();

  // the empty state and old follow-up chips leave; the new question appears instantly
  const empty = $(".chat-empty", conv);
  if (empty) { await anim(empty, [{ opacity: 1 }, { opacity: 0, transform: "translateY(-6px)" }], { duration: dur(1) }); empty.remove(); }
  for (const fu of $$(".followups", conv)) { anim(fu, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(1) }).then(() => fu.remove()); }
  $$(".actions [data-act='retry']", conv).forEach((b) => b.remove());

  const turn = turnShell(question);
  turn.classList.add("live");
  conv.append(turn);
  sizeLatest(turn);
  anim($(".q-heading", turn), [{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
  scrollToTurn(turn);
  const body = $(".turn-body", turn);
  const think = thinking(myChat.doc_id === "all");
  const wrap = h("div.answer-wrap", {}, skeleton());
  body.append(think.el, wrap);
  $("#live").textContent = "Working on your answer…";

  abort = new AbortController();
  const ctrl = abort;
  const style = C.style, language = C.language;
  try {
    const result = await askStream({ question, chat_id: myChat.id, style, language, replace_last: replaceLast }, {
      stage: (d) => think.stage(d),
      found: (d) => think.found(d),
    }, ctrl.signal);
    await think.finish();
    if (chat !== myChat) return;
    await reveal(turn, think.el, wrap, result);
    $("#live").textContent = `Answer ready. ${plainText(result).slice(0, 400)}`;
    chat.turns.push({ question, result });
    loadChats().then(() => {
      const s = state.chats.find((c) => c.id === myChat.id);
      if (s && chat === myChat && s.title !== chat.title) { chat.title = s.title; drawTopbar(); document.title = `${s.title} · citewise`; }
    }).catch(() => {});
  } catch (e) {
    think.stop();
    if (chat !== myChat) return;
    const stopped = e.name === "AbortError";
    await failTurn(turn, think.el, wrap, stopped ? "Stopped. Ask again whenever you're ready." : friendly(e), question);
    $("#live").textContent = stopped ? "Stopped." : friendly(e);
  } finally {
    if (abort === ctrl) abort = null;
    state.generating = false;
    C.setGenerating(false);
    turn.classList.remove("live");
    if (!isMobile()) C.focus();
  }
}

function stopAnswer(silent) {
  if (!abort) return;
  abort.abort();
  abort = null;
  if (silent) { state.generating = false; C?.setGenerating(false); }
}

async function retry(turn, question) {
  if (state.generating) return;
  // replace the saved turn only if the server already has it (a stopped answer may still be finishing)
  let replace = false;
  try { const d = await api.chat(chat.id); replace = d.turns.length > 0 && d.turns[d.turns.length - 1].question === question; } catch { /* ask anyway */ }
  if (replace && chat.turns.length) chat.turns.pop();
  await anim(turn, [{ opacity: 1 }, { opacity: 0, transform: "translateY(-4px)" }], { duration: dur(1) });
  turn.remove();
  ask(question, { replaceLast: replace });
}

async function reveal(turn, thinkEl, wrap, result) {
  // the checklist fades away; the answer block slides up into its place (FLIP, transform only)
  await anim(thinkEl, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(1) });
  const sk = $(".skeleton", wrap);
  const before = wrap.getBoundingClientRect().top;
  thinkEl.remove();
  const ans = renderAnswer(result, { ...answerOpts(result, turn, true), animate: true });
  if (sk) sk.classList.add("leaving");
  wrap.append(ans);
  const after = wrap.getBoundingClientRect().top;
  if (!reduced() && before !== after) wrap.animate([{ transform: `translateY(${before - after}px)` }, { transform: "none" }], { duration: dur(3), easing: "cubic-bezier(.16,1,.3,1)" });
  if (sk) anim(sk, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(2) }).then(() => sk.remove());
  syncJump();
}

async function failTurn(turn, thinkEl, wrap, message, question) {
  await anim(thinkEl, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(1) });
  thinkEl.remove();
  const note = h("div.note.note-error", { role: "status" }, icon("help"), h("p", {}, message),
    h("button.btn.btn-sm", { type: "button", onclick: () => retry(turn, question) }, icon("retry"), "Retry"));
  wrap.replaceChildren(note);
  anim(note, [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
}

function skeleton() {
  return h("div.skeleton", { "aria-hidden": "true" },
    h("div.sk-tiles", {}, h("span.sk.sk-tile"), h("span.sk.sk-tile")),
    h("span.sk.sk-line", { style: { width: "96%" } }), h("span.sk.sk-line", { style: { width: "88%" } }), h("span.sk.sk-line", { style: { width: "62%" } }));
}

// ------------------------------------------------------------------ thinking checklist (friendly names only)
function thinking(all) {
  const steps = [
    ["understand", "Understanding your question"],
    ["search", all ? "Searching your documents" : "Searching your document"],
    ["found", "Finding the right pages"],
    ["write", "Writing your answer"],
    ["verify", "Double-checking it against the pages"],
  ];
  const items = new Map();
  const list = h("ol.steps");
  const el = h("div.thinking", { role: "status", "aria-label": "Working on your answer" }, list);
  const add = (id, text, after) => {
    const li = h("li.step", { "data-state": "pending" },
      h("span.step-mark", { "aria-hidden": "true" }, h("span.step-dot"), icon("check")),
      h("span.step-text", {}, text));
    if (after && items.get(after)) items.get(after).after(li); else list.append(li);
    items.set(id, li);
    return li;
  };
  steps.forEach(([id, t]) => add(id, t));
  // transitions are queued with a minimum gap so every step is seen, even for instant (cached) answers
  const queue = [];
  let running = false, stopped = false;
  const GAP = reduced() ? 0 : 230;
  const push = (fn) => { queue.push(fn); if (!running) drain(); };
  async function drain() {
    running = true;
    while (queue.length && !stopped) {
      queue.shift()();
      await new Promise((r) => setTimeout(r, GAP));
    }
    running = false;
    waiters.splice(0).forEach((r) => r());
  }
  const waiters = [];
  const set = (id, s, text) => push(() => {
    const li = items.get(id); if (!li) return;
    if (li.dataset.state === "done" && s !== "done") return;
    li.dataset.state = s;
    if (text) $(".step-text", li).textContent = text;
  });
  const activate = (id) => set(id, "active");
  const complete = (id, text) => set(id, "done", text);
  activate("understand");
  return {
    el,
    stage(d) {
      const k = `${d.stage}:${d.status}`;
      if (k === "understanding:done") { complete("understand"); activate("search"); }
      else if (k === "writing:start") { complete("search"); complete("found"); activate("write"); }
      else if (k === "writing:done") complete("write");
      else if (k === "verifying:start") activate("verify");
      else if (k === "verifying:done") complete("verify");
      else if (k === "second pass:start") { push(() => { if (!items.has("second")) add("second", "Taking a second look at your document", "verify"); }); activate("second"); }
      else if (k === "second pass:done") complete("second", "Took a second look at your document");
    },
    found(d) {
      const text = d.pages ? `Found ${plural(d.pages, "relevant page")}` : d.passages ? `Found ${plural(d.passages, "relevant section")}` : "Looked through everything";
      complete("search"); activate("found"); complete("found", text);
    },
    finish() {
      for (const id of items.keys()) complete(id);
      return new Promise((r) => { if (!running && !queue.length) r(); else waiters.push(r); });
    },
    stop() { stopped = true; queue.length = 0; },
  };
}

// ------------------------------------------------------------------ scrolling
function sizeLatest(turn) {
  $$(".turn.latest", $("#conv")).forEach((t) => { t.classList.remove("latest"); t.style.minHeight = ""; });
  turn.classList.add("latest");
  turn.style.minHeight = `${Math.max(0, view().clientHeight - 180)}px`;
}
function scrollToTurn(turn) {
  requestAnimationFrame(() => {
    const v = view();
    const top = turn.getBoundingClientRect().top - v.getBoundingClientRect().top + v.scrollTop - 8;
    v.scrollTo({ top: Math.max(0, top), behavior: reduced() ? "auto" : "smooth" });
  });
}
function scrollToEnd(smooth) {
  const v = view();
  v.scrollTo({ top: v.scrollHeight, behavior: smooth && !reduced() ? "smooth" : "auto" });
}
function syncJump() {
  const v = view(), j = $("#jump");
  const far = state.route.name === "chat" && v.scrollHeight - v.scrollTop - v.clientHeight > 320;
  if (far === !j.hidden) return;
  if (far) { j.hidden = false; anim(j, [{ opacity: 0, transform: "translate(-50%, 8px)" }, { opacity: 1, transform: "translate(-50%, 0)" }], { duration: dur(2) }); }
  else anim(j, [{ opacity: 1, transform: "translate(-50%, 0)" }, { opacity: 0, transform: "translate(-50%, 8px)" }], { duration: dur(1) }).then(() => { j.hidden = true; });
}
addEventListener("resize", debounce(() => { const t = $(".turn.latest"); if (t) t.style.minHeight = `${Math.max(0, view().clientHeight - 180)}px`; }, 120));

export const currentChat = () => chat;
