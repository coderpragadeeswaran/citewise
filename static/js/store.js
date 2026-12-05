// store.js: app state, a tiny event bus, persisted settings, and the documents / chats / uploads data.
import { api } from "./api.js";

const bus = new EventTarget();
export const on = (type, fn) => { const f = (e) => fn(e.detail); bus.addEventListener(type, f); return () => bus.removeEventListener(type, f); };
export const emit = (type, detail) => bus.dispatchEvent(new CustomEvent(type, { detail }));

export const state = {
  docs: [],            // [{id, title, pages, card, builtin, ...}]
  docMap: {},
  chats: [],           // [{id, title, doc_id, doc_title, turns, created, updated}]
  uploads: new Map(),  // jobId -> {id, file, step, status, docId, chatId}
  hiddenChats: new Set(), // chats pending delete (Undo window)
  chatId: null,
  route: { name: "home" },
  generating: false,
};

// ------------------------------------------------------------------ settings (localStorage)
const KEY = "cw.settings";
const DEFAULTS = {
  theme: "system", textSize: "md", style: "brief", language: "auto",
  voiceLang: "auto", voiceName: "", voiceRate: 1, autoSend: true, handsFree: false,
  sidebarCollapsed: false, sourceWidth: 460,
};
let saved = {};
try { saved = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { saved = {}; }
export const settings = { ...DEFAULTS, ...saved };
export function setSetting(k, v) {
  settings[k] = v;
  try { localStorage.setItem(KEY, JSON.stringify(settings)); } catch { /* private mode */ }
  emit("settings", { key: k, value: v });
}

// ------------------------------------------------------------------ data
export async function loadDocs() {
  const d = await api.docs();
  for (const x of d.docs) x.title = prettyTitle(x.title || x.id);
  state.docs = d.docs;
  state.docMap = Object.fromEntries(d.docs.map((x) => [x.id, x]));
  emit("docs");
  return state.docs;
}
export async function loadChats() {
  const d = await api.chats();
  for (const c of d.chats) c.doc_title = c.doc_title && prettyTitle(c.doc_title);
  state.chats = d.chats;
  emit("chats");
  return state.chats;
}
/** A file-name-like title ("zebra_care_note") reads as a title ("Zebra care note"). */
export function prettyTitle(t) {
  if (!/^[\w.-]+$/.test(t) || !/[_-]/.test(t) || /[A-Z]{2,}-\d/.test(t)) return t;
  const s = t.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}
export const visibleChats = () => state.chats.filter((c) => !state.hiddenChats.has(c.id));
export const docTitle = (id) => (id === "all" || !id ? "All documents" : state.docMap[id]?.title || "Document");

/** Upsert one chat summary locally (after asking, renaming...) without refetching everything. */
export function upsertChat(c) {
  const i = state.chats.findIndex((x) => x.id === c.id);
  if (i >= 0) state.chats[i] = { ...state.chats[i], ...c }; else state.chats.unshift(c);
  state.chats.sort((a, b) => (b.updated || "").localeCompare(a.updated || ""));
  emit("chats");
}

/** Open the most recent chat for a document, or create one. */
export async function chatForDoc(docId) {
  const existing = visibleChats().find((c) => c.doc_id === docId);
  if (existing) return existing;
  const c = await api.createChat(docId);
  upsertChat(c);
  return c;
}

/** A fresh chat for a document; reuses an existing empty one so the list doesn't fill with blanks. */
export async function newChat(docId = "all") {
  const empty = visibleChats().find((c) => c.doc_id === docId && !c.turns);
  if (empty) return empty;
  const c = await api.createChat(docId);
  upsertChat(c);
  return c;
}
