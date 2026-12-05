// theme.js: Light (Nordic) / Dark (Midnight) / System. The switch animates as a circular reveal from the button
// (View Transitions API), with a crossfade fallback; reduced motion switches instantly.
import { settings, setSetting, emit } from "./store.js";
import { reduced, anim } from "./dom.js";

const media = matchMedia("(prefers-color-scheme: dark)");
export const resolved = (t = settings.theme) => (t === "system" ? (media.matches ? "dark" : "light") : t);

function apply(t = settings.theme) {
  const r = resolved(t);
  document.documentElement.dataset.theme = r;
  emit("theme", { theme: t, resolved: r });
}

export function initTheme() {
  apply();
  media.addEventListener("change", () => { if (settings.theme === "system") switchTo("system"); });
}

/** Switch theme; `origin` = the element the reveal grows from. */
export function switchTo(theme, origin) {
  const before = resolved();
  const change = () => { setSetting("theme", theme); apply(theme); };
  if (resolved(theme) === before || reduced()) { change(); return; }
  if (!document.startViewTransition) {
    change();
    anim(document.body, [{ opacity: 0.82 }, { opacity: 1 }], { duration: 240, fill: "none" });
    return;
  }
  const r = origin?.getBoundingClientRect();
  const x = r ? r.left + r.width / 2 : innerWidth / 2, y = r ? r.top + r.height / 2 : innerHeight / 2;
  const end = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  document.documentElement.classList.add("theme-vt");
  const t = document.startViewTransition(change);
  t.ready.then(() => {
    document.documentElement.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${end}px at ${x}px ${y}px)`] },
      { duration: 520, easing: "cubic-bezier(.16,1,.3,1)", pseudoElement: "::view-transition-new(root)" });
  }).catch(() => {});
  t.updateCallbackDone.catch(() => {});
  t.finished.catch(() => {}).finally(() => document.documentElement.classList.remove("theme-vt"));
}

/** The sidebar toggle flips between light and dark (leaving "system" if it was on). */
export const toggleTheme = (origin) => switchTo(resolved() === "dark" ? "light" : "dark", origin);
