// settings.js: the Settings modal (Appearance, Voice, Answers, Data) and a reusable confirm dialog.
import { $, h, icon, anim, dur } from "./dom.js";
import { api } from "./api.js";
import { settings, setSetting, state, loadChats, emit } from "./store.js";
import { switchTo } from "./theme.js";
import { toast, toastError } from "./toast.js";
import { go } from "./router.js";

export const VOICE_LANGS = [["auto", "Automatic"], ["en-IN", "English (India)"], ["en-US", "English (US)"], ["en-GB", "English (UK)"], ["ta-IN", "தமிழ் (Tamil)"], ["hi-IN", "हिन्दी (Hindi)"]];

/** Open a <dialog> with a scale+fade; returns when closed. Native modal dialogs trap focus and close on Esc. */
export function showModal(dlg) {
  if (!dlg.open) dlg.showModal();
  anim(dlg, [{ opacity: 0, transform: "translateY(8px) scale(.98)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
  return new Promise((res) => dlg.addEventListener("close", res, { once: true }));
}
export async function closeModal(dlg, value = "") {
  if (!dlg.open) return;
  await anim(dlg, [{ opacity: 1 }, { opacity: 0, transform: "translateY(4px) scale(.985)" }], { duration: dur(1) });
  dlg.close(value);
}
// clicking the backdrop closes a modal
for (const d of ["#settings", "#palette", "#confirm"]) {
  const dlg = $(d);
  dlg?.addEventListener("pointerdown", (e) => { if (e.target === dlg) closeModal(dlg, "cancel"); });
  dlg?.addEventListener("cancel", (e) => { e.preventDefault(); closeModal(dlg, "cancel"); });
}

/** confirmDialog({title, body, confirm, danger}) -> Promise<boolean> */
export function confirmDialog({ title, body, confirm = "Confirm", danger = false }) {
  const dlg = $("#confirm");
  const ok = h(`button.btn${danger ? ".btn-danger" : ".btn-primary"}`, { type: "button", onclick: () => closeModal(dlg, "ok") }, confirm);
  dlg.replaceChildren(h("div.modal-body.confirm-body", {},
    h("h2#confirm-title.modal-title", {}, title), body ? h("p.muted", {}, body) : null,
    h("div.modal-actions", {}, h("button.btn", { type: "button", onclick: () => closeModal(dlg, "cancel") }, "Cancel"), ok)));
  const p = showModal(dlg).then(() => dlg.returnValue === "ok");
  requestAnimationFrame(() => ok.focus());
  return p;
}

// ------------------------------------------------------------------ settings modal
function seg(label, options, value, onPick) {
  const g = h("div.seg", { role: "radiogroup", "aria-label": label });
  const draw = (v) => [...g.children].forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === String(v))));
  for (const [v, text, ic] of options) {
    g.append(h("button", { type: "button", role: "radio", "data-v": String(v), onclick: (e) => { draw(v); onPick(v, e.currentTarget); } }, ic ? icon(ic) : null, text));
  }
  draw(value);
  g.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const bs = [...g.children], i = bs.indexOf(document.activeElement);
    const n = bs[(i + (e.key === "ArrowRight" ? 1 : -1) + bs.length) % bs.length];
    n.focus(); n.click();
  });
  return g;
}
const row = (title, desc, control) => h("div.set-row", {}, h("div.set-text", {}, h("div.set-title", {}, title), desc ? h("div.set-desc", {}, desc) : null), control);
function toggle(id, checked, onChange) {
  const input = h("input", { type: "checkbox", id, role: "switch" });
  input.checked = !!checked;
  input.addEventListener("change", () => onChange(input.checked));
  return h("span.switch", {}, input, h("span"));
}

function voiceOptions(sel) {
  const fill = () => {
    const vs = ("speechSynthesis" in window) ? speechSynthesis.getVoices() : [];
    const cur = settings.voiceName;
    sel.replaceChildren(h("option", { value: "" }, "Matches the answer's language"),
      ...vs.map((v) => h("option", { value: v.name, selected: v.name === cur }, `${v.name} (${v.lang})`)));
  };
  fill();
  if ("speechSynthesis" in window) speechSynthesis.addEventListener?.("voiceschanged", fill, { once: true });
}

export function openSettings() {
  const dlg = $("#settings");
  const lang = h("select.select", { "aria-label": "Voice language", onchange: (e) => setSetting("voiceLang", e.target.value) },
    VOICE_LANGS.map(([v, t]) => h("option", { value: v, selected: settings.voiceLang === v }, t)));
  const voice = h("select.select", { "aria-label": "Reading voice", onchange: (e) => setSetting("voiceName", e.target.value) });
  voiceOptions(voice);

  dlg.replaceChildren(
    h("div.modal-head", {}, h("h2#settings-title.modal-title", {}, "Settings"),
      h("button.icon-btn", { type: "button", "aria-label": "Close settings", onclick: () => closeModal(dlg) }, icon("x"))),
    h("div.modal-body.settings-body", {},
      h("section.set-group", { "aria-labelledby": "sg-a" }, h("h3#sg-a.set-h", {}, "Appearance"),
        row("Theme", null, seg("Theme", [["light", "Light", "sun"], ["dark", "Dark", "moon"], ["system", "System", "monitor"]], settings.theme, (v, el) => switchTo(v, el))),
        row("Text size", null, seg("Text size", [["sm", "Small"], ["md", "Default"], ["lg", "Large"]], settings.textSize, (v) => {
          setSetting("textSize", v); document.documentElement.dataset.size = v;
        }))),
      h("section.set-group", { "aria-labelledby": "sg-v" }, h("h3#sg-v.set-h", {}, "Voice"),
        row("Speaking language", "Used when you talk to citewise.", lang),
        row("Reading voice", "Used for Read aloud.", voice),
        row("Reading speed", null, seg("Reading speed", [[0.8, "0.8×"], [1, "1×"], [1.25, "1.25×"], [1.5, "1.5×"]], settings.voiceRate, (v) => setSetting("voiceRate", v))),
        row("Send when I stop talking", "Your question is sent after a short pause.", toggle("set-autosend", settings.autoSend, (v) => setSetting("autoSend", v))),
        row("Hands-free mode", "After reading an answer aloud, citewise listens for your next question. Press Esc to stop.",
          toggle("set-handsfree", settings.handsFree, (v) => setSetting("handsFree", v)))),
      h("section.set-group", { "aria-labelledby": "sg-r" }, h("h3#sg-r.set-h", {}, "Answers"),
        row("Default answer style", "You can still change it for each question.", seg("Default answer style", [["brief", "Brief"], ["detailed", "Detailed"], ["simple", "Simple"]], settings.style, (v) => setSetting("style", v)))),
      h("section.set-group", { "aria-labelledby": "sg-d" }, h("h3#sg-d.set-h", {}, "Data"),
        row("Delete all chats", "Your documents stay. This can't be undone.",
          h("button.btn.btn-sm.danger-outline", { type: "button", onclick: deleteAll }, icon("trash"), "Delete all chats")))),
  );
  showModal(dlg);
  requestAnimationFrame(() => dlg.querySelector(".seg button[aria-checked='true']")?.focus());
}

async function deleteAll() {
  const n = state.chats.length;
  if (!n) { toast("There are no chats to delete."); return; }
  const yes = await confirmDialog({ title: "Delete all chats?", body: `All ${n} chats will be deleted. Your documents stay.`, confirm: "Delete all", danger: true });
  if (!yes) return;
  let failed = 0;
  await Promise.all(state.chats.map((c) => api.deleteChat(c.id).catch(() => { failed++; })));
  await loadChats().catch(() => {});
  emit("chats-cleared");
  if (state.route.name === "chat") go("/", { replace: true });
  if (failed) toastError("Some chats couldn't be deleted. Please try again.");
  else toast("All chats deleted");
}
