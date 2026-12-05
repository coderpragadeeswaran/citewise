// toast.js: small messages that slide up from the bottom, optionally with an action (e.g. Undo).
import { $, h, icon, anim, dur } from "./dom.js";

/**
 * toast("Chat deleted", { action: { label: "Undo", run }, duration: 6000, onTimeout, tone: "error" })
 * Returns { close(), el }.
 */
export function toast(message, opts = {}) {
  const box = $("#toasts");
  const { action, duration = action ? 6000 : 3600, onTimeout, tone } = opts;
  let timer = null, closed = false;
  const bar = action ? h("span.toast-bar", { style: { animationDuration: `${duration}ms` } }) : null;
  const el = h(`div.toast${tone ? `.toast-${tone}` : ""}`, { role: tone === "error" ? "alert" : "status" },
    tone === "error" ? icon("help") : null,
    h("span.toast-msg", {}, message),
    action ? h("button.toast-action", { type: "button", onclick: () => { action.run(); close(true); } }, action.label) : null,
    h("button.icon-btn.sm.toast-x", { type: "button", "aria-label": "Dismiss", onclick: () => close(false) }, icon("x")),
    bar);
  box.append(el);
  while (box.children.length > 3) box.firstElementChild.remove();
  anim(el, [{ opacity: 0, transform: "translateY(16px) scale(.98)" }, { opacity: 1, transform: "none" }], { duration: dur(3) });
  timer = setTimeout(() => { if (!closed) { onTimeout?.(); close(false); } }, duration);

  async function close(viaAction) {
    if (closed) return;
    closed = true;
    clearTimeout(timer);
    if (!viaAction && action && opts.onDismiss) opts.onDismiss();
    await anim(el, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(10px) scale(.98)" }], { duration: dur(1) });
    el.remove();
  }
  return { close, el };
}

export const toastError = (message) => toast(message, { tone: "error", duration: 5200 });
