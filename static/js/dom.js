// dom.js: tiny DOM helpers shared by every module (element builder, icons, motion helpers, formatting).

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/** h("div.card#id", {attrs, onclick, html}, ...children) */
export function h(spec, attrs = {}, ...kids) {
  const m = /^([a-z0-9-]+)?((?:[.#][\w-]+)*)$/i.exec(spec) || [];
  const el = document.createElement(m[1] || "div");
  for (const part of (m[2] || "").match(/[.#][\w-]+/g) || []) {
    if (part[0] === ".") el.classList.add(part.slice(1)); else el.id = part.slice(1);
  }
  if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) { kids.unshift(attrs); attrs = {}; }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "html") el.innerHTML = v;
    else if (k === "text") el.textContent = v;
    else if (k === "class") el.className += " " + v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  append(el, kids);
  return el;
}
function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

// ------------------------------------------------------------------ icons (24px stroke icons, drawn for citewise)
const P = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  chat: '<path d="M21 14.5a2 2 0 0 1-2 2H8l-4.5 4V5a2 2 0 0 1 2-2H19a2 2 0 0 1 2 2z"/>',
  doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>',
  layers: '<path d="m12 3 9 4.5-9 4.5-9-4.5z"/><path d="m3 12 9 4.5 9-4.5M3 16.5 12 21l9-4.5"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M6.3 17.7l-1.4 1.4M19.1 4.9l-1.4 1.4"/>',
  moon: '<path d="M20.5 13.2A8.5 8.5 0 1 1 10.8 3.5a6.6 6.6 0 0 0 9.7 9.7z"/>',
  monitor: '<rect x="2.5" y="3.5" width="19" height="13" rx="2"/><path d="M8 20.5h8M12 16.5v4"/>',
  settings: '<path d="M4 20v-6M4 10V4M12 20v-8M12 8V4M20 20v-4M20 12V4M1.5 14h5M9.5 8h5M17.5 16h5"/>',
  upload: '<path d="M21 15v3.5a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 18.5V15"/><path d="m17 8-5-5-5 5M12 3v12"/>',
  more: '<circle cx="5" cy="12" r="1.2" fill="currentColor"/><circle cx="12" cy="12" r="1.2" fill="currentColor"/><circle cx="19" cy="12" r="1.2" fill="currentColor"/>',
  pencil: '<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/>',
  trash: '<path d="M3 6h18M8 6V4.5A1.5 1.5 0 0 1 9.5 3h5A1.5 1.5 0 0 1 16 4.5V6M18.5 6l-.8 13.1a2 2 0 0 1-2 1.9H8.3a2 2 0 0 1-2-1.9L5.5 6M10 11v5M14 11v5"/>',
  left: '<path d="m15 18-6-6 6-6"/>',
  right: '<path d="m9 18 6-6-6-6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  panel: '<rect x="3" y="3.5" width="18" height="17" rx="2.5"/><path d="M9.5 3.5v17"/>',
  panelRight: '<rect x="3" y="3.5" width="18" height="17" rx="2.5"/><path d="M14.5 3.5v17"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  copy: '<rect x="9" y="9" width="12" height="12" rx="2.5"/><path d="M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5"/>',
  speaker: '<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
  share: '<path d="M4 12v6.5A2.5 2.5 0 0 0 6.5 21h11a2.5 2.5 0 0 0 2.5-2.5V12"/><path d="m16 6-4-4-4 4M12 2v13"/>',
  retry: '<path d="M3 12a9 9 0 1 0 2.8-6.5L3 8"/><path d="M3 3v5h5"/>',
  mic: '<rect x="9" y="2.5" width="6" height="12" rx="3"/><path d="M19 10.5a7 7 0 0 1-14 0M12 17.5v4"/>',
  send: '<path d="M12 19V5M5.5 11.5 12 5l6.5 6.5"/>',
  stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none"/>',
  clip: '<path d="m20.5 11.5-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  shield: '<path d="M12 21.5s7.5-3.6 7.5-9.5V5.3L12 2.5 4.5 5.3V12c0 5.9 7.5 9.5 7.5 9.5z"/><path d="m8.8 11.8 2.2 2.2 4.2-4.3"/>',
  help: '<circle cx="12" cy="12" r="9.5"/><path d="M9.3 9.2a2.8 2.8 0 0 1 5.4 1c0 1.9-2.7 2.6-2.7 2.6M12 16.8h.01"/>',
  zoomIn: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M11 8v6M8 11h6"/>',
  zoomOut: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6"/>',
  external: '<path d="M14 3h7v7M10 14 21 3M19 14v4.5a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 3 18.5v-11A2.5 2.5 0 0 1 5.5 5H10"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2.5"/><circle cx="9" cy="9" r="1.8"/><path d="m21 15-4.6-4.6L6 21"/>',
  bulb: '<path d="M9 18h6M10 21.5h4M12 2.5a6.5 6.5 0 0 0-3.8 11.8c.5.4.8 1 .8 1.6V16h6v-.1c0-.6.3-1.2.8-1.6A6.5 6.5 0 0 0 12 2.5z"/>',
  arrowDown: '<path d="M12 5v14M18.5 12.5 12 19l-6.5-6.5"/>',
  pause: '<path d="M9 5v14M15 5v14"/>',
  play: '<path d="M7.5 4.5v15l12-7.5z" fill="currentColor" stroke="none"/>',
  menu: '<path d="M4 6.5h16M4 12h16M4 17.5h16"/>',
  globe: '<circle cx="12" cy="12" r="9.5"/><path d="M2.5 12h19M12 2.5c2.5 2.6 3.8 5.8 3.8 9.5s-1.3 6.9-3.8 9.5c-2.5-2.6-3.8-5.8-3.8-9.5S9.5 5.1 12 2.5z"/>',
  expand: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
  sparkle: '<path d="M12 3.5 13.8 9a2 2 0 0 0 1.2 1.2l5.5 1.8-5.5 1.8a2 2 0 0 0-1.2 1.2L12 20.5 10.2 15A2 2 0 0 0 9 13.8L3.5 12 9 10.2A2 2 0 0 0 10.2 9z"/>',
  wave: '<path d="M3 12h2M7 8v8M11 5v14M15 9v6M19 11v2"/>',
  book: '<path d="M4 19V5.5A2.5 2.5 0 0 1 6.5 3H20v14H6.5A2.5 2.5 0 0 0 4 19.5 2.5 2.5 0 0 0 6.5 22H20"/>',
};

export function icon(name, size) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("fill", "none");
  s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", "1.8");
  s.setAttribute("stroke-linecap", "round");
  s.setAttribute("stroke-linejoin", "round");
  s.setAttribute("aria-hidden", "true");
  s.classList.add("i", `i-${name}`);
  if (size) { s.setAttribute("width", size); s.setAttribute("height", size); }
  s.innerHTML = P[name] || "";
  return s;
}

/** The citewise mark: a rounded accent square with a "c" and a small dot. */
export function logoMark(size = 28) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 32 32");
  s.setAttribute("width", size); s.setAttribute("height", size);
  s.setAttribute("aria-hidden", "true");
  s.classList.add("logo-mark");
  s.innerHTML = '<rect width="32" height="32" rx="9" class="lm-bg"/>' +
    '<path d="M19.6 11.2a6.4 6.4 0 1 0 0 9.6" fill="none" class="lm-fg" stroke-width="3.2" stroke-linecap="round"/>' +
    '<circle cx="23.4" cy="16" r="2.2" class="lm-dot"/>';
  return s;
}

// ------------------------------------------------------------------ motion
const mq = matchMedia("(prefers-reduced-motion: reduce)");
export const reduced = () => mq.matches;
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
export const ease = { out: () => css("--ease-out") || "ease-out", spring: () => css("--ease-spring") || "ease-out" };
export const dur = (n) => (reduced() ? 1 : parseInt(css(`--dur-${n}`), 10) || 200);

/** Web Animations helper that respects reduced motion. Resolves when finished. */
export function anim(el, frames, opts = {}) {
  if (!el || reduced() || !el.animate) return Promise.resolve();
  const a = el.animate(frames, { duration: dur(2), easing: ease.out(), fill: "both", ...opts });
  return a.finished.catch(() => {}).then(() => a);
}

/** FLIP: record positions of `items`, run `mutate`, then animate every item from its old to its new place. */
export function flip(items, mutate) {
  const first = new Map(items.map((el) => [el, el.getBoundingClientRect()]));
  mutate();
  if (reduced()) return;
  for (const [el, r] of first) {
    if (!el.isConnected) continue;
    const n = el.getBoundingClientRect();
    const dy = r.top - n.top, dx = r.left - n.left;
    if (!dy && !dx) continue;
    el.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: dur(3), easing: ease.out() });
  }
}

/** View Transitions API with a crossfade fallback. */
export function viewTransition(update, { fallback = true } = {}) {
  if (reduced()) { update(); return Promise.resolve(); }
  if (document.startViewTransition) {
    const t = document.startViewTransition(update);
    t.ready.catch(() => {});                 // a newer transition may skip this one: that's fine
    t.updateCallbackDone.catch(() => {});
    return t.finished.catch(() => {});
  }
  update();
  if (fallback) anim(document.body, [{ opacity: 0.86 }, { opacity: 1 }], { duration: dur(2), fill: "none" });
  return Promise.resolve();
}

// ------------------------------------------------------------------ misc
export const debounce = (fn, ms = 150) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
export const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
export const isTyping = (t) => !!(t && (t.closest?.("input, textarea, select, [contenteditable='true']") || t.isContentEditable));
export const isMobile = () => matchMedia("(max-width: 720px)").matches;
export const isTablet = () => matchMedia("(max-width: 1100px)").matches;
export const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch {
    const ta = h("textarea", { style: { position: "fixed", opacity: "0" } }); ta.value = text;
    document.body.append(ta); ta.select();
    let ok = false; try { ok = document.execCommand("copy"); } catch { /* ignore */ }
    ta.remove(); return ok;
  }
}

/** Parse the server's local "YYYY-MM-DDTHH:MM:SS" timestamps. */
export const parseTs = (s) => (s ? new Date(s.replace(" ", "T")) : new Date(0));

/** Popover/menu positioning next to a trigger, kept inside the viewport. */
export function placeNear(pop, trigger, { align = "start", side = "bottom", gap = 6 } = {}) {
  const r = trigger.getBoundingClientRect();
  pop.style.left = "0px"; pop.style.top = "0px";
  const p = pop.getBoundingClientRect();
  let x = align === "end" ? r.right - p.width : r.left;
  let y = side === "top" ? r.top - p.height - gap : r.bottom + gap;
  if (y + p.height > innerHeight - 8) y = r.top - p.height - gap;
  if (y < 8) y = 8;
  x = clamp(x, 8, innerWidth - p.width - 8);
  pop.style.left = `${Math.round(x)}px`; pop.style.top = `${Math.round(y)}px`;
  pop.style.transformOrigin = `${r.left + r.width / 2 - x}px ${y > r.top ? "0" : "100%"}`;
}

// ------------------------------------------------------------------ menus / popovers
let openPop = null;
export const closePopover = () => openPop?.close();

/**
 * openMenu(trigger, items, {label, align}) — items: [{label, icon, run, danger, checked, hint, disabled}] or
 * {heading: "text"} or {sep: true}. Keyboard: arrows, Home/End, Enter/Space, Esc (focus returns to the trigger).
 */
export function openMenu(trigger, items, { label = "Menu", align = "start", side = "bottom", className = "" } = {}) {
  if (openPop?.trigger === trigger) { openPop.close(); return null; }
  openPop?.close(true);
  const menu = h(`div.menu${className ? "." + className : ""}`, { role: "menu", "aria-label": label });
  const btns = [];
  for (const it of items) {
    if (it.heading) { menu.append(h("div.menu-h", { role: "presentation" }, it.heading)); continue; }
    if (it.sep) { menu.append(h("div.menu-sep", { role: "separator" })); continue; }
    const b = h(`button.menu-item${it.danger ? ".danger" : ""}`, {
      type: "button", role: it.checked != null ? "menuitemradio" : "menuitem", tabindex: "-1",
      "aria-checked": it.checked != null ? String(!!it.checked) : null, disabled: it.disabled,
      onclick: () => { close(); it.run?.(); },
    }, it.icon ? icon(it.icon) : null, h("span.menu-label", {}, it.label), it.hint ? h("span.menu-hint", {}, it.hint) : null,
    it.checked ? icon("check") : null);
    btns.push(b); menu.append(b);
  }
  document.body.append(menu);
  placeNear(menu, trigger, { align, side });
  trigger.setAttribute("aria-expanded", "true");
  anim(menu, [{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "none" }], { duration: dur(1) });
  const focusAt = (i) => btns[(i + btns.length) % btns.length]?.focus();
  const startAt = Math.max(0, btns.findIndex((b) => b.getAttribute("aria-checked") === "true"));
  requestAnimationFrame(() => focusAt(startAt));
  const onKey = (e) => {
    const i = btns.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); focusAt(i + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); focusAt(i - 1); }
    else if (e.key === "Home") { e.preventDefault(); focusAt(0); }
    else if (e.key === "End") { e.preventDefault(); focusAt(-1); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === "Tab") close(true);
  };
  const onDown = (e) => { if (!menu.contains(e.target) && !trigger.contains(e.target)) close(true); };
  const onScroll = (e) => { if (!menu.contains(e.target)) close(true); };
  menu.addEventListener("keydown", onKey);
  setTimeout(() => { addEventListener("pointerdown", onDown, true); addEventListener("scroll", onScroll, true); addEventListener("resize", onScroll); });
  let done = false;
  function close(silent = false) {
    if (done) return; done = true;
    removeEventListener("pointerdown", onDown, true); removeEventListener("scroll", onScroll, true); removeEventListener("resize", onScroll);
    trigger.setAttribute("aria-expanded", "false");
    if (!silent) trigger.focus({ preventScroll: true });
    if (openPop?.menu === menu) openPop = null;
    anim(menu, [{ opacity: 1 }, { opacity: 0, transform: "scale(.97)" }], { duration: 110 }).then(() => menu.remove());
  }
  openPop = { menu, trigger, close };
  return openPop;
}
