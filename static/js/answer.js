// answer.js: renders one answer block. Key-fact tiles, cited sentences with numbered pills (hover = quote preview,
// click = Source Panel), weak-sentence markers, the trust badge, a collapsible source list, the "Good to know" layer,
// the clarifying question, follow-up chips and the action row (Copy, Read aloud, Share, Retry).
import { $, $$, h, icon, anim, reduced, copyText, dur } from "./dom.js";
import { state, docTitle, emit } from "./store.js";
import { toast } from "./toast.js";

export const GOOD_TO_KNOW = "Good to know · not from your documents";
export const BUSY_MESSAGE = "We're getting a lot of questions right now, so here's what your document says directly.";
const WEAK_TIP = "Couldn't fully confirm this part. The cited page is related, but doesn't say this exactly. Worth a quick look.";

// ------------------------------------------------------------------ citations
const citeKey = (c) => `${c.chunk_id}|${c.pinpoint?.char_start ?? c.pinpoint?.text?.slice(0, 40) ?? c.figure_id ?? ""}`;

/** Number every distinct citation of an answer in reading order -> {list: [{n, cite}], numOf(cite)} */
export function numberCitations(result) {
  const map = new Map(), list = [];
  for (const g of result?.answer?.grounded || []) {
    for (const c of g.citations || []) {
      const k = citeKey(c);
      if (!map.has(k)) { map.set(k, list.length + 1); list.push({ n: list.length + 1, cite: c }); }
    }
  }
  return { list, numOf: (c) => map.get(citeKey(c)) };
}

const pageLabel = (c) => {
  if (c.type === "figure") return c.pinpoint?.page ? `Figure on page ${c.pinpoint.page}` : "Figure";
  return c.pinpoint?.page ? `Page ${c.pinpoint.page}` : "Passage";
};
const quoteOf = (c, max = 240) => {
  const t = (c.pinpoint?.text || "").replace(/\s+/g, " ").trim();
  return t.length > max ? t.slice(0, max - 1).trimEnd() + "…" : t;
};

// ------------------------------------------------------------------ tooltip card (pill previews, weak markers)
let tipFor = null, tipTimer = null;
export function showTip(anchor, content, { wide = false } = {}) {
  const tip = $("#tooltip");
  clearTimeout(tipTimer);
  tipFor = anchor;
  tip.replaceChildren(...(Array.isArray(content) ? content : [content]));
  tip.classList.toggle("wide", wide);
  tip.hidden = false;
  const r = anchor.getBoundingClientRect(), t = tip.getBoundingClientRect();
  let x = r.left + r.width / 2 - t.width / 2, y = r.top - t.height - 10, below = false;
  if (y < 8) { y = r.bottom + 10; below = true; }
  x = Math.max(8, Math.min(innerWidth - t.width - 8, x));
  tip.style.left = `${Math.round(x)}px`; tip.style.top = `${Math.round(y)}px`;
  tip.classList.toggle("below", below);
  anim(tip, [{ opacity: 0, transform: `translateY(${below ? -4 : 4}px) scale(.98)` }, { opacity: 1, transform: "none" }], { duration: dur(1) });
}
export function hideTip(anchor) {
  if (anchor && tipFor !== anchor) return;
  tipTimer = setTimeout(() => { $("#tooltip").hidden = true; tipFor = null; }, 60);
}
addEventListener("scroll", () => { if (tipFor) { $("#tooltip").hidden = true; tipFor = null; } }, true);

function citeTip(cite) {
  return [h("div.tip-head", {}, icon(cite.type === "figure" ? "image" : "doc"), h("span", {}, docTitle(cite.doc_id)), h("span.tip-dot", {}, "·"), h("span", {}, pageLabel(cite))),
    h("p.tip-quote", {}, `“${quoteOf(cite)}”`), h("p.tip-hint", {}, "Click to see it on the page")];
}

function pill(n, cite, result, sentenceEl) {
  const b = h("button.cite-pill.tnum", { type: "button", "data-n": String(n), "aria-label": `Source ${n}: ${docTitle(cite.doc_id)}, ${pageLabel(cite).toLowerCase()}` }, String(n));
  b.addEventListener("mouseenter", () => { showTip(b, citeTip(cite), { wide: true }); sentenceEl?.classList.add("lit"); emit("cite-hover", { pill: b, cite, result }); });
  b.addEventListener("mouseleave", () => { hideTip(b); sentenceEl?.classList.remove("lit"); emit("cite-leave", { pill: b }); });
  b.addEventListener("focus", () => showTip(b, citeTip(cite), { wide: true }));
  b.addEventListener("blur", () => hideTip(b));
  b.addEventListener("click", () => { hideTip(); emit("open-cite", { cite, result, pill: b }); });
  return b;
}

// ------------------------------------------------------------------ key facts
function splitNumber(value) {
  const m = /^(\D{0,4}?)(\d[\d,]*(?:\.\d+)?)(\D*)$/.exec(value.trim());
  if (!m || /[A-Za-z]/.test(m[1].replace(/^(Rs\.?|INR|USD)\s?$/i, ""))) return null;
  const num = parseFloat(m[2].replace(/,/g, ""));
  if (!isFinite(num)) return null;
  const decimals = (m[2].split(".")[1] || "").length;
  return { pre: m[1], num, post: m[3], decimals, commas: m[2].includes(",") };
}
function countUp(el, value, delay) {
  const p = splitNumber(value);
  if (!p || reduced()) { el.textContent = value; return; }
  const fmt = (v) => p.pre + (p.commas ? v.toLocaleString("en-US", { minimumFractionDigits: p.decimals, maximumFractionDigits: p.decimals }) : v.toFixed(p.decimals)) + p.post;
  el.textContent = fmt(0);
  const D = 720;
  setTimeout(() => {
    const t0 = performance.now();
    const step = (t) => {
      const k = Math.min(1, (t - t0) / D), e = 1 - Math.pow(1 - k, 3);
      el.textContent = fmt(p.num * e);
      if (k < 1) requestAnimationFrame(step); else el.textContent = value;
    };
    requestAnimationFrame(step);
  }, delay);
}

// ------------------------------------------------------------------ render
/**
 * renderAnswer(result, {animate, isLast, onAsk(question), onRetry(), onRead(el)}) -> element
 */
export function renderAnswer(result, opts = {}) {
  const { animate = false, isLast = false } = opts;
  const a = result.answer || {};
  const grounded = a.grounded || [];
  const general = (a.general || []).filter((g) => (g.text || "").trim());
  const fallback = !!(result.llm?.fallback || a.banner);
  const { list, numOf } = numberCitations(result);
  const root = h("div.answer", { "data-session": result.session_id || "" });
  let order = 0;
  const reveal = (el, extra = 0) => {
    if (!animate) return el;
    el.classList.add("reveal");
    el.style.animationDelay = `${order++ * 40 + extra}ms`;
    return el;
  };

  if (fallback) root.append(reveal(h("div.note.note-busy", {}, icon("sparkle"), h("p", {}, BUSY_MESSAGE))));

  // key facts (only from verified sentences; the server already filtered them)
  const facts = (a.key_facts || []).slice(0, 3);
  if (facts.length) {
    const row = h("div.facts", { role: "list", "aria-label": "Key facts" });
    facts.forEach((f, i) => {
      const g = grounded[f.sentence];
      const cite = g?.citations?.find((c) => c.label === f.citation) || g?.citations?.[0];
      const val = h("span.fact-value.tnum", {}, f.value);
      const tile = h("button.fact", { type: "button", role: "listitem", "aria-label": `${f.value}: ${f.label}`,
        onclick: () => cite && emit("open-cite", { cite, result, pill: tile }) }, val, h("span.fact-label", {}, f.label));
      row.append(reveal(tile));
      if (animate) countUp(val, f.value, 120 + i * 80); else val.textContent = f.value;
    });
    root.append(row);
  }

  // answer text: grounded sentences with pills; small talk / fallback general text inline (no label)
  const text = h("div.answer-text");
  const paras = [];
  let p = h("p");
  const perPara = grounded.length > 4 ? 3 : 99;
  grounded.forEach((g, gi) => {
    if (gi && gi % perPara === 0) { paras.push(p); p = h("p"); }
    const s = h(`span.sent${g.status === "weak" ? ".weak" : ""}`, { "data-g": String(gi) }, g.text.trim());
    reveal(s);
    p.append(s);
    const pills = h("span.pills");
    for (const c of g.citations || []) pills.append(pill(numOf(c), c, result, s));
    if (g.status === "weak") {
      const wm = h("button.weak-mark", { type: "button", "aria-label": "Couldn't fully confirm this part" }, icon("help"));
      wm.addEventListener("mouseenter", () => showTip(wm, h("p", {}, WEAK_TIP)));
      wm.addEventListener("mouseleave", () => hideTip(wm));
      wm.addEventListener("focus", () => showTip(wm, h("p", {}, WEAK_TIP)));
      wm.addEventListener("blur", () => hideTip(wm));
      wm.addEventListener("click", () => g.citations?.[0] && emit("open-cite", { cite: g.citations[0], result, pill: wm }));
      pills.append(wm);
    }
    if (animate) { pills.classList.add("pop"); pills.style.animationDelay = `${(order - 1) * 40 + 160}ms`; }
    p.append(pills, " ");
  });
  if (grounded.length) paras.push(p);
  const labeled = !!a.general_label && general.length;
  if (!labeled && general.length) {
    const gp = h("p.plain");
    general.forEach((g) => gp.append(reveal(h("span.sent", {}, g.text.trim())), " "));
    paras.push(gp);
  }
  if (paras.length) { text.append(...paras); root.append(text); }

  // trust row + sources
  if (grounded.length) {
    const weak = grounded.some((g) => g.status === "weak");
    const scope = (result.sources || []).length && new Set(result.sources.map((s) => s.doc_id)).size > 1 ? "documents" : "document";
    const anySupported = grounded.some((g) => g.status === "supported");
    const badge = anySupported
      ? h("span.trust", { title: weak ? `Most of this answer was found in your ${scope}. Parts marked with ? couldn't be fully confirmed.` : `Every sentence above was found in your ${scope}.` },
        icon("shield"), `Checked against your ${scope}`)
      : h("span.trust.partial", { title: "The cited pages are related, but don't state this exactly." }, icon("help"), "Couldn't fully confirm this");
    const listEl = h("ol.src-list", { hidden: true },
      list.map(({ n, cite }) => h("li", {}, h("button.src-item", { type: "button", onclick: (e) => emit("open-cite", { cite, result, pill: e.currentTarget }) },
        h("span.src-n.tnum", {}, String(n)),
        h("span.src-body", {}, h("span.src-title", {}, docTitle(cite.doc_id), h("span.src-page", {}, ` · ${pageLabel(cite)}`)),
          cite.pinpoint?.text ? h("span.src-quote", {}, `“${quoteOf(cite, 200)}”`) : null),
        icon("right")))));
    const toggle = h("button.src-toggle", { type: "button", "aria-expanded": "false" }, `Sources (${list.length})`, icon("down"));
    toggle.addEventListener("click", () => {
      const open = toggle.getAttribute("aria-expanded") !== "true";
      toggle.setAttribute("aria-expanded", String(open));
      listEl.hidden = !open;
      if (open) $$("li", listEl).forEach((li, i) => anim(li, [{ opacity: 0, transform: "translateY(-4px)" }, { opacity: 1, transform: "none" }], { duration: dur(2), delay: i * 30 }));
    });
    root.append(reveal(h("div.trust-row", {}, badge, list.length ? toggle : null)), listEl);
  }

  // general knowledge layer
  if (labeled) {
    const blk = h("section.good-to-know", { "aria-label": GOOD_TO_KNOW },
      h("div.gtk-label", {}, icon("bulb"), GOOD_TO_KNOW),
      h("p", {}, general.map((g) => [h("span.sent", {}, g.text.trim()), " "])));
    root.append(reveal(blk, 60));
  }

  // clarifying question
  if (a.needs_clarification) {
    const chips = h("div.chips", {}, (a.clarify_options || []).map((o) => h("button.chip", { type: "button", onclick: () => opts.onAsk?.(o) }, o)));
    root.append(reveal(h("div.note.clarify", {}, icon("help"), h("div", {}, h("p", {}, a.needs_clarification), (a.clarify_options || []).length ? chips : null)), 80));
  }

  // follow-ups (only under the latest answer)
  if (isLast && (a.follow_ups || []).length) root.append(reveal(followUps(a.follow_ups, opts.onAsk), 120));

  // actions
  root.append(actions(result, opts));
  return root;
}

export function followUps(list, onAsk) {
  return h("div.followups", {}, h("h3.fu-h", {}, "Keep exploring"),
    h("div.chips", {}, list.map((q) => h("button.chip.fu", { type: "button", onclick: () => onAsk?.(q) }, h("span", {}, q), icon("right")))));
}

function actions(result, opts) {
  const bar = h("div.actions", { role: "toolbar", "aria-label": "Answer actions" });
  const act = (ic, label, fn, cls = "") => h(`button.icon-btn.sm${cls}`, { type: "button", "aria-label": label, "data-act": ic, onclick: fn,
    onmouseenter: (e) => showTip(e.currentTarget, h("p", {}, label)), onmouseleave: (e) => hideTip(e.currentTarget) }, icon(ic));
  bar.append(
    act("copy", "Copy", async () => { if (await copyText(plainText(result))) toast("Copied"); }),
    act("speaker", "Read aloud", (e) => opts.onRead?.(e.currentTarget)),
    act("share", "Share as Markdown", async () => { if (await copyText(toMarkdown(result))) toast("Copied as Markdown, with sources"); }),
  );
  if (opts.isLast && opts.onRetry) bar.append(act("retry", "Retry", () => opts.onRetry()));
  return bar;
}

// ------------------------------------------------------------------ text exports
export function plainText(result) {
  const a = result.answer || {};
  const g = (a.grounded || []).map((x) => x.text.trim()).join(" ");
  const gen = (a.general || []).map((x) => x.text.trim()).join(" ");
  return [g, gen && a.general_label ? `${GOOD_TO_KNOW}: ${gen}` : gen].filter(Boolean).join("\n\n");
}

export function toMarkdown(result) {
  const a = result.answer || {};
  const { list, numOf } = numberCitations(result);
  const L = [`**${result.question}**`, ""];
  const body = (a.grounded || []).map((g) => g.text.trim() + (g.citations || []).map((c) => ` [${numOf(c)}]`).join("")).join(" ");
  if (body) L.push(body, "");
  const gen = (a.general || []).map((x) => x.text.trim()).join(" ");
  if (gen) { if (a.general_label) L.push(`> **${GOOD_TO_KNOW}**`, `> ${gen}`, ""); else L.push(gen, ""); }
  if (list.length) {
    L.push("**Sources**");
    for (const { n, cite } of list) L.push(`${n}. ${docTitle(cite.doc_id)}, ${pageLabel(cite).toLowerCase()}: “${quoteOf(cite, 300)}”`);
  }
  return L.join("\n").trim() + "\n";
}

export { citeKey, pageLabel, quoteOf };
export const docName = (id) => state.docMap[id]?.title || docTitle(id);
