// palette.js: the command palette (Ctrl+K). Search chats, documents and actions; arrows move, Enter runs, Esc closes.
import { $, h, icon } from "./dom.js";
import { state, visibleChats, chatForDoc } from "./store.js";
import { go, chatPath } from "./router.js";
import { showModal, closeModal, openSettings } from "./settings.js";
import { toggleTheme } from "./theme.js";
import { pickFile } from "./upload.js";
import { pickDocForNewChat, startChat } from "./sidebar.js";

let items = [], active = 0;

export function openPalette() {
  const dlg = $("#palette");
  if (dlg.open) return;
  const input = h("input.pal-input", { type: "text", placeholder: "Search chats, documents and actions…", "aria-label": "Search", autocomplete: "off",
    role: "combobox", "aria-expanded": "true", "aria-controls": "pal-list", "aria-autocomplete": "list" });
  const list = h("div.pal-list#pal-list", { role: "listbox", "aria-label": "Results" });
  dlg.replaceChildren(h("div.pal-head", {}, icon("search"), input, h("kbd", {}, "Esc")), list,
    h("div.pal-foot", {}, h("span", {}, h("kbd", {}, "↑"), h("kbd", {}, "↓"), " to move"), h("span", {}, h("kbd", {}, "Enter"), " to open")));
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    const actions = [
      { group: "Actions", label: "New chat", icon: "plus", hint: "All documents", run: () => startChat("all") },
      { group: "Actions", label: "Upload a document", icon: "upload", run: pickFile },
      { group: "Actions", label: "Toggle theme", icon: "moon", run: () => toggleTheme($(".theme-toggle")) },
      { group: "Actions", label: "Settings", icon: "settings", run: openSettings },
      { group: "Actions", label: "Go home", icon: "layers", run: () => go("/") },
    ];
    const chats = visibleChats().map((c) => ({ group: "Chats", label: c.title, hint: c.doc_title, icon: "chat", run: () => go(chatPath(c.id)) }));
    const docs = state.docs.map((d) => ({ group: "Documents", label: d.title, hint: d.pages ? `${d.pages} pages` : "", icon: "doc",
      run: async () => { const c = await chatForDoc(d.id); go(chatPath(c.id)); } }));
    const match = (x) => !q || x.label.toLowerCase().includes(q) || (x.hint || "").toLowerCase().includes(q);
    items = [...actions.filter(match), ...chats.filter(match).slice(0, q ? 12 : 6), ...docs.filter(match)];
    active = Math.min(active, Math.max(0, items.length - 1));
    list.replaceChildren();
    let g = null;
    items.forEach((it, i) => {
      if (it.group !== g) { g = it.group; list.append(h("div.pal-group", { role: "presentation" }, g)); }
      list.append(h("div.pal-item", { role: "option", id: `pal-${i}`, "aria-selected": String(i === active),
        onclick: () => run(i), onmousemove: () => { if (active !== i) { active = i; mark(); } } },
        icon(it.icon), h("span.pal-label", {}, it.label), it.hint ? h("span.pal-hint", {}, it.hint) : null));
    });
    if (!items.length) list.append(h("p.pal-empty", {}, "Nothing matches. Try other words."));
    input.setAttribute("aria-activedescendant", items.length ? `pal-${active}` : "");
  };
  const mark = () => {
    list.querySelectorAll(".pal-item").forEach((el, i) => el.setAttribute("aria-selected", String(i === active)));
    input.setAttribute("aria-activedescendant", `pal-${active}`);
    list.querySelector(`#pal-${active}`)?.scrollIntoView({ block: "nearest" });
  };
  const run = async (i) => { const it = items[i]; if (!it) return; await closeModal(dlg); it.run(); };
  input.addEventListener("input", () => { active = 0; draw(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); active = (active + 1) % Math.max(1, items.length); mark(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); active = (active - 1 + items.length) % Math.max(1, items.length); mark(); }
    else if (e.key === "Enter") { e.preventDefault(); run(active); }
  });
  active = 0;
  draw();
  showModal(dlg);
  requestAnimationFrame(() => input.focus());
}
export { pickDocForNewChat };
