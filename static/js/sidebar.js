// sidebar.js: brand, New chat (document picker), live chat search, chats grouped by date with rename / delete (+Undo),
// documents with status, footer (theme, settings, upload). Collapses to an icon rail; a drawer on small screens.
import { $, $$, h, icon, logoMark, anim, flip, dur, openMenu, parseTs, isTablet, isMobile, reduced } from "./dom.js";
import { api, friendly } from "./api.js";
import { state, on, emit, settings, setSetting, visibleChats, newChat, chatForDoc, upsertChat, loadChats, loadDocs, docTitle } from "./store.js";
import { go, chatPath } from "./router.js";
import { toast, toastError } from "./toast.js";
import { toggleTheme, resolved } from "./theme.js";
import { openSettings, confirmDialog } from "./settings.js";

const sb = () => $("#sidebar");
let query = "", renaming = null, rendered = new Set(), firstRender = true;
const pendingDeletes = new Map();   // chatId -> commit()

export function initSidebar({ onUpload, onPalette }) {
  const themeBtn = h("button.icon-btn.theme-toggle", { type: "button", "aria-label": "Switch theme", onclick: (e) => toggleTheme(e.currentTarget) });
  const search = h("input", { type: "search", placeholder: "Search chats", "aria-label": "Search chats", autocomplete: "off",
    oninput: (e) => { query = e.target.value.trim().toLowerCase(); renderChats(); } });
  search.addEventListener("keydown", (e) => { if (e.key === "Escape" && search.value) { e.stopPropagation(); search.value = ""; query = ""; renderChats(); } });

  sb().replaceChildren(
    h("div.sb-head", {},
      h("a.brand", { href: "/", "aria-label": "citewise home", onclick: (e) => { e.preventDefault(); closeDrawer(); go("/"); } },
        logoMark(28), h("span.wordmark", {}, "citewise")),
      h("span.spacer"),
      h("button.icon-btn.collapse-btn", { type: "button", "aria-label": "Collapse sidebar", onclick: toggleCollapse }, icon("panel"))),
    h("div.sb-top", {},
      h("button.btn.new-chat", { type: "button", "aria-haspopup": "menu", "aria-label": "New chat", onclick: (e) => pickDocForNewChat(e.currentTarget) },
        icon("plus"), h("span.sb-label", {}, "New chat")),
      h("label.search", {}, icon("search"), search, h("kbd.sb-kbd", { "aria-hidden": "true" }, "Ctrl K")),
      h("button.icon-btn.rail-search", { type: "button", "aria-label": "Search (Ctrl+K)", onclick: onPalette }, icon("search"))),
    h("div.sb-scroll", {},
      h("section.sb-section", { "aria-labelledby": "sb-chats-h" }, h("h2#sb-chats-h.sb-h", {}, "Chats"), h("div.chat-groups#chat-groups")),
      h("section.sb-section", { "aria-labelledby": "sb-docs-h" }, h("h2#sb-docs-h.sb-h", {}, "Documents"), h("ul.doc-list#doc-list"))),
    h("div.sb-foot", {},
      themeBtn,
      h("button.icon-btn", { type: "button", "aria-label": "Settings", onclick: openSettings }, icon("settings")),
      h("span.spacer"),
      h("button.btn.btn-ghost.btn-sm.upload-btn", { type: "button", "aria-label": "Upload a document", onclick: onUpload }, icon("upload"), h("span.sb-label", {}, "Upload"))),
  );
  const drawTheme = () => {
    const dark = resolved() === "dark";
    themeBtn.replaceChildren(icon(dark ? "sun" : "moon"));
    themeBtn.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
  };
  drawTheme();
  on("theme", drawTheme);
  on("chats", renderChats);
  on("docs", renderDocs);
  on("uploads", renderDocs);
  on("route", renderChats);
  on("active-chat", renderChats);
  $("#scrim").addEventListener("click", closeDrawer);
  addEventListener("keydown", (e) => { if (e.key === "Escape" && document.documentElement.classList.contains("drawer-open")) closeDrawer(); });
  // a pending delete still happens if the page is closed during the Undo window
  addEventListener("pagehide", () => { for (const id of pendingDeletes.keys()) api.deleteChat(id, { keepalive: true }).catch(() => {}); });
  renderChats(); renderDocs();
}

// ------------------------------------------------------------------ collapse / drawer
function toggleCollapse() {
  if (isTablet()) { document.documentElement.classList.contains("drawer-open") ? closeDrawer() : openDrawer(); return; }
  const c = !document.documentElement.classList.contains("sb-collapsed");
  document.documentElement.classList.toggle("sb-collapsed", c);
  setSetting("sidebarCollapsed", c);
  syncCollapseLabel();
}
function syncCollapseLabel() {
  const b = $(".collapse-btn", sb()); if (!b) return;
  const rail = isTablet() ? !document.documentElement.classList.contains("drawer-open") : document.documentElement.classList.contains("sb-collapsed");
  b.setAttribute("aria-label", rail ? "Expand sidebar" : "Collapse sidebar");
}
export function openDrawer() {
  document.documentElement.classList.add("drawer-open");
  const s = $("#scrim"); s.hidden = false;
  anim(s, [{ opacity: 0 }, { opacity: 1 }], { duration: dur(2) });
  syncCollapseLabel();
  requestAnimationFrame(() => $(".new-chat", sb())?.focus({ preventScroll: true }));
}
export function closeDrawer() {
  if (!document.documentElement.classList.contains("drawer-open")) return;
  document.documentElement.classList.remove("drawer-open");
  const s = $("#scrim");
  anim(s, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(2) }).then(() => { s.hidden = true; });
  syncCollapseLabel();
}
matchMedia("(max-width: 1100px)").addEventListener("change", () => { closeDrawer(); syncCollapseLabel(); });

// ------------------------------------------------------------------ new chat
export function pickDocForNewChat(trigger) {
  const items = [{ heading: "Ask about" }, { label: "All documents", icon: "layers", run: () => startChat("all") },
    ...state.docs.map((d) => ({ label: d.title, icon: "doc", run: () => startChat(d.id) }))];
  openMenu(trigger, items, { label: "Choose a document", className: "menu-wide" });
}
export async function startChat(docId) {
  try {
    const c = await newChat(docId);
    closeDrawer();
    await go(chatPath(c.id));
    requestAnimationFrame(() => emit("focus-composer"));
  } catch (e) { toastError(friendly(e)); }
}

// ------------------------------------------------------------------ chats list
function groupOf(ts) {
  const d = parseTs(ts), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff <= 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff < 7) return "Previous 7 days";
  return "Older";
}

function renderChats() {
  const box = $("#chat-groups");
  if (!box || renaming) return;
  const list = visibleChats().filter((c) => !query || c.title.toLowerCase().includes(query) || (c.doc_title || "").toLowerCase().includes(query));
  const groups = new Map();
  for (const c of list) {
    const g = groupOf(c.updated || c.created);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(c);
  }
  const order = ["Today", "Yesterday", "Previous 7 days", "Older"];
  const parts = [];
  for (const g of order) {
    if (!groups.has(g)) continue;
    parts.push(h("div.chat-group", {}, h("h3.sb-sub", {}, g), h("ul.chat-list", {}, groups.get(g).map(chatRow))));
  }
  if (!list.length) {
    parts.push(h("p.sb-empty", {}, query ? "No chats match your search." : "Your chats will appear here."));
  }
  const prev = rendered;
  box.replaceChildren(...parts);
  rendered = new Set(list.map((c) => c.id));
  if (!firstRender && !reduced()) {
    for (const row of $$(".chat-row", box)) {
      if (!prev.has(row.dataset.id)) anim(row, [{ opacity: 0, transform: "translateY(-6px)" }, { opacity: 1, transform: "none" }], { duration: dur(3) });
    }
  }
  firstRender = false;
}

function chatRow(c) {
  const active = state.route.name === "chat" && state.route.id === c.id;
  const more = h("button.icon-btn.sm.row-more", { type: "button", "aria-label": `More options for ${c.title}`, "aria-haspopup": "menu", "aria-expanded": "false",
    onclick: (e) => { e.preventDefault(); e.stopPropagation(); chatMenu(e.currentTarget, c); } }, icon("more"));
  return h(`li.chat-row${active ? ".active" : ""}`, { "data-id": c.id },
    h("a.chat-link", { href: chatPath(c.id), "aria-current": active ? "page" : null,
      onclick: (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); closeDrawer(); go(chatPath(c.id)); } },
      h("span.chat-title", {}, c.title),
      h("span.chat-doc", {}, icon(c.doc_id === "all" ? "layers" : "doc"), h("span", {}, c.doc_title || docTitle(c.doc_id)))),
    more);
}

function chatMenu(trigger, c) {
  openMenu(trigger, [
    { label: "Rename", icon: "pencil", run: () => startRename(c) },
    { label: "Delete", icon: "trash", danger: true, run: () => deleteChat(c) },
  ], { label: `Options for ${c.title}`, align: "end" });
}

function startRename(c) {
  const row = $(`.chat-row[data-id="${CSS.escape(c.id)}"]`, sb());
  if (!row) return;
  renaming = c.id;
  const input = h("input.rename-input", { type: "text", value: c.title, "aria-label": "Chat name", maxlength: "120" });
  const link = $(".chat-link", row);
  const title = $(".chat-title", link);
  title.replaceWith(input);
  row.classList.add("renaming");
  input.focus(); input.select();
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true;
    const v = input.value.trim();
    renaming = null;
    if (save && v && v !== c.title) {
      upsertChat({ ...c, title: v });
      emit("chat-renamed", { id: c.id, title: v });
      try { await api.renameChat(c.id, v); } catch (e) { toastError(friendly(e)); loadChats().catch(() => {}); }
    } else renderChats();
  };
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  input.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); });
  input.addEventListener("blur", () => finish(true));
}
export const renameChat = (id) => { const c = state.chats.find((x) => x.id === id); if (c) startRename(c); };

/** Delete with a 6 s Undo window: the row collapses out (FLIP), the API call happens when the window ends. */
export async function deleteChat(c) {
  const box = $("#chat-groups");
  const row = box && $(`.chat-row[data-id="${CSS.escape(c.id)}"]`, box);
  const wasActive = state.route.name === "chat" && state.route.id === c.id;
  if (row) {
    await anim(row, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(-12px) scale(.98)" }], { duration: dur(2) });
    const others = $$(".chat-row, .chat-group > .sb-sub", box).filter((x) => x !== row);
    state.hiddenChats.add(c.id);
    flip(others, () => renderChats());
  } else {
    state.hiddenChats.add(c.id);
    renderChats();
  }
  if (wasActive) go("/");
  let undone = false;
  const commit = async () => {
    if (undone || !pendingDeletes.has(c.id)) return;
    pendingDeletes.delete(c.id);
    try {
      await api.deleteChat(c.id);
      state.chats = state.chats.filter((x) => x.id !== c.id);
    } catch (e) {
      if (e.status !== 404) { toastError("That chat couldn't be deleted. Please try again."); }
    }
    state.hiddenChats.delete(c.id);
    emit("chats");
  };
  pendingDeletes.set(c.id, commit);
  toast("Chat deleted", {
    duration: 6000,
    action: { label: "Undo", run: () => {
      undone = true; pendingDeletes.delete(c.id); state.hiddenChats.delete(c.id);
      renderChats();
      if (wasActive) go(chatPath(c.id));
    } },
    onTimeout: commit, onDismiss: commit,
  });
}

// ------------------------------------------------------------------ documents
function renderDocs() {
  const ul = $("#doc-list");
  if (!ul) return;
  const rows = state.docs.map((d) => {
    const job = [...state.uploads.values()].find((u) => u.docId === d.id && u.status === "running");
    return docRow(d, job);
  });
  for (const u of state.uploads.values()) {
    if (u.status === "running" && !(u.docId && state.docMap[u.docId])) rows.push(docRow({ id: null, title: u.file.replace(/\.[^.]+$/, ""), pages: 0 }, u));
  }
  ul.replaceChildren(...rows);
  if (!rows.length) ul.append(h("li.sb-empty", {}, "No documents yet."));
}

function docRow(d, job) {
  const reading = !!job;
  const meta = reading ? "Reading…" : d.pages ? `${d.pages} ${d.pages === 1 ? "page" : "pages"}` : "Ready";
  const btn = h("button.doc-link", { type: "button", disabled: reading || !d.id, "aria-label": `${d.title}, ${meta}`,
    onclick: async () => { try { const c = await chatForDoc(d.id); closeDrawer(); go(chatPath(c.id)); } catch (e) { toastError(friendly(e)); } } },
    h("span.doc-ico", {}, icon("doc")),
    h("span.doc-text", {}, h("span.doc-name", {}, d.title), h("span.doc-meta", {}, h(`span.dot${reading ? ".reading" : ".ready"}`, { "aria-hidden": "true" }), meta)));
  const li = h("li.doc-row", { "data-doc": d.id || "" }, btn);
  if (d.id && d.builtin === false && !reading) {
    li.append(h("button.icon-btn.sm.row-more", { type: "button", "aria-label": `More options for ${d.title}`, "aria-haspopup": "menu", "aria-expanded": "false",
      onclick: (e) => { e.stopPropagation(); openMenu(e.currentTarget, [{ label: "Delete document", icon: "trash", danger: true, run: () => deleteDoc(d) }], { label: `Options for ${d.title}`, align: "end" }); } },
    icon("more")));
  }
  return li;
}

async function deleteDoc(d) {
  const yes = await confirmDialog({ title: "Delete this document and its chats?", body: `“${d.title}” and every chat about it will be removed. This can't be undone.`, confirm: "Delete", danger: true });
  if (!yes) return;
  const current = state.route.name === "chat" && state.chats.find((c) => c.id === state.route.id)?.doc_id === d.id;
  try {
    await api.deleteDoc(d.id);
    await Promise.all([loadDocs(), loadChats()]);
    if (current) go("/");
    toast("Document deleted");
  } catch (e) { toastError(e.status === 403 ? "Built-in documents can't be deleted." : friendly(e)); }
}

export const isDrawerOpen = () => document.documentElement.classList.contains("drawer-open");
export { syncCollapseLabel };
export const sidebarMobile = isMobile;
