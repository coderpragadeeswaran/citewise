// composer.js: the floating composer. Auto-growing textarea, attach, answer style (Brief / Detailed / Simple), reply
// language (Auto / English / தமிழ் / हिन्दी), mic, and a send button that becomes Stop while an answer is written.
// One instance moves between the home hero and the conversation dock, so typed text and voice state survive.
import { h, icon, openMenu, anim, dur } from "./dom.js";
import { settings, setSetting, state, on, docTitle } from "./store.js";

export const LANGS = [["auto", "Auto", "Reply in the language I write in"], ["en", "English", ""], ["ta", "தமிழ்", "Tamil"], ["hi", "हिन्दी", "Hindi"]];
const STYLES = [["brief", "Brief"], ["detailed", "Detailed"], ["simple", "Simple"]];

export function createComposer({ onSend, onStop, onAttach, onMic }) {
  let style = settings.style, lang = settings.language, scope = "all", generating = false;

  const ta = h("textarea.composer-input", { rows: "1", placeholder: "Ask anything about your documents…", "aria-label": "Your question", enterkeyhint: "send", spellcheck: "true" });
  const send = h("button.send-btn", { type: "submit", "aria-label": "Send", disabled: true }, icon("send"));
  const mic = h("button.icon-btn.mic-btn", { type: "button", "aria-label": "Speak your question", onclick: () => onMic?.() }, icon("mic"));
  const attach = h("button.icon-btn", { type: "button", "aria-label": "Add a document", onclick: () => onAttach?.() }, icon("clip"));
  const styleGroup = h("div.style-pills", { role: "radiogroup", "aria-label": "Answer style" },
    STYLES.map(([v, t]) => h("button.pill-btn", { type: "button", role: "radio", "data-v": v, "aria-checked": String(v === style), onclick: () => setStyle(v) }, t)));
  styleGroup.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const i = STYLES.findIndex(([v]) => v === style);
    setStyle(STYLES[(i + (e.key === "ArrowRight" ? 1 : -1) + STYLES.length) % STYLES.length][0]);
    styleGroup.querySelector("[aria-checked='true']")?.focus();
  });
  const langBtn = h("button.pill-btn.lang-btn", { type: "button", "aria-haspopup": "menu", "aria-expanded": "false",
    onclick: (e) => openMenu(e.currentTarget, LANGS.map(([v, t, hint]) => ({ label: t, hint, checked: v === lang, run: () => setLang(v) })), { label: "Reply language", side: "top" }) });
  const scopeBtn = h("button.scope-btn", { type: "button", "aria-haspopup": "menu", "aria-expanded": "false", hidden: true,
    onclick: (e) => openMenu(e.currentTarget, [{ heading: "Ask about" }, { label: "All documents", icon: "layers", checked: scope === "all", run: () => setScope("all") },
      ...state.docs.map((d) => ({ label: d.title, icon: "doc", checked: scope === d.id, run: () => setScope(d.id) }))], { label: "Choose a document", className: "menu-wide" }) });
  const note = h("p.composer-note", { role: "status", hidden: true });
  const voiceBar = h("div.voice-bar", { hidden: true });

  const form = h("form.composer", { "aria-label": "Ask a question", novalidate: true },
    h("div.composer-main", {}, ta, voiceBar),
    h("div.composer-row", {}, attach, styleGroup, langBtn, scopeBtn, h("span.spacer"), mic, send),
    note);

  function drawLang() {
    const l = LANGS.find(([v]) => v === lang) || LANGS[0];
    langBtn.replaceChildren(icon("globe"), h("span", {}, l[1]));
    langBtn.setAttribute("aria-label", `Reply language: ${l[1]}`);
  }
  function drawScope() {
    scopeBtn.replaceChildren(icon(scope === "all" ? "layers" : "doc"), h("span", {}, docTitle(scope)), icon("down"));
    scopeBtn.setAttribute("aria-label", `Ask about: ${docTitle(scope)}`);
  }
  function setStyle(v) { style = v; styleGroup.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === v))); }
  function setLang(v) { lang = v; setSetting("language", v); drawLang(); }
  function setScope(v) { scope = v; drawScope(); }
  drawLang(); drawScope();
  on("settings", ({ key, value }) => { if (key === "style") setStyle(value); });
  on("docs", drawScope);

  const grow = () => {
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`;
    send.disabled = !generating && !ta.value.trim();
  };
  ta.addEventListener("input", grow);
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (generating) { onStop?.(); return; }
    const q = ta.value.trim();
    if (!q) return;
    onSend(q, { style, language: lang, scope });
  });

  return {
    el: form, ta, mic, voiceBar, note,
    get value() { return ta.value; },
    set value(v) { ta.value = v; grow(); },
    clear() { ta.value = ""; grow(); },
    focus() { ta.focus({ preventScroll: true }); },
    mount(slot, { home = false } = {}) {
      if (form.parentElement !== slot) slot.append(form);
      form.classList.toggle("is-home", home);
      scopeBtn.hidden = !home;
      ta.placeholder = home ? "Ask anything about your documents…" : "Ask a follow-up…";
      requestAnimationFrame(grow);
    },
    setGenerating(on_) {
      generating = on_;
      send.replaceChildren(icon(on_ ? "stop" : "send"));
      send.setAttribute("aria-label", on_ ? "Stop" : "Send");
      send.classList.toggle("is-stop", on_);
      grow();
    },
    setScope,
    get scope() { return scope; },
    get style() { return style; },
    get language() { return lang; },
    showNote(text, ms = 6000) {
      note.textContent = text; note.hidden = false;
      anim(note, [{ opacity: 0, transform: "translateY(-4px)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
      clearTimeout(note._t);
      if (ms) note._t = setTimeout(() => { note.hidden = true; }, ms);
    },
  };
}
