// lab.js: the hidden engineering view at /lab (not linked anywhere in the app). Everything technical lives here:
// X-Ray (how each passage moved through BM25 -> dense -> fusion -> re-rank), Compare (the 4 retrieval modes side by
// side), Evaluation (TEST split numbers from eval/results.json) and System (models, budget, index). No AI calls:
// X-Ray and Compare use /api/compare, which is retrieval only.
import { $, $$, h, icon, logoMark } from "./dom.js";
import { api, friendly } from "./api.js";
import { state, loadDocs } from "./store.js";

const NS = "http://www.w3.org/2000/svg";
const MODES = [["bm25", "BM25", "--series-1"], ["dense", "Dense", "--series-2"], ["hybrid", "Hybrid (RRF)", "--series-3"], ["hybrid_rerank", "Hybrid + re-rank", "--series-4"]];
const TYPE_NAMES = { factual: "factual", numeric: "numbers", exception: "exceptions", multi_hop: "multi-hop", keyword_code: "codes / IDs", figure: "figures", scanned: "scanned", paraphrase: "paraphrase", unanswerable: "unanswerable" };
const f2 = (v) => (v == null ? "–" : (+v).toFixed(2));
const fms = (v) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${(+v).toFixed(v < 10 ? 1 : 0)} ms`);
const s = (tag, attrs = {}, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent?.append(e); return e; };
let tab = "xray", lastQ = "Is a single crew member ever allowed to stand watch alone?", compareData = null;

export async function showLab() {
  document.title = "Lab · citewise";
  if (!state.docs.length) await loadDocs().catch(() => {});
  const root = $("#lab-root");
  const tabs = [["xray", "X-Ray"], ["compare", "Compare"], ["eval", "Evaluation"], ["system", "System"]];
  const nav = h("nav.lab-tabs", { role: "tablist", "aria-label": "Lab views" }, tabs.map(([id, t]) =>
    h("button.lab-tab", { type: "button", role: "tab", "aria-selected": String(id === tab), onclick: () => { tab = id; showLab(); } }, t)));
  const panel = h("section.lab-panel", { role: "tabpanel" });
  root.replaceChildren(h("div.lab", {},
    h("header.lab-head", {}, h("a.brand", { href: "/" }, logoMark(26), h("span.wordmark", {}, "citewise")), h("span.lab-badge", {}, "Lab"),
      h("p.lab-sub", {}, "Engineering view for demos. Not linked from the app."), h("span.spacer"),
      h("a.btn.btn-sm", { href: "/" }, icon("left"), "Back to the app")),
    nav, panel));
  if (tab === "xray") return renderXray(panel);
  if (tab === "compare") return renderCompare(panel);
  if (tab === "eval") return renderEval(panel);
  return renderSystem(panel);
}

function queryForm(panel, onRun) {
  const input = h("input.input.lab-q", { type: "text", value: lastQ, "aria-label": "Question" });
  const form = h("form.lab-form", { onsubmit: (e) => { e.preventDefault(); lastQ = input.value.trim() || lastQ; compareData = null; onRun(); } },
    input, h("button.btn.btn-primary", { type: "submit" }, icon("search"), "Run retrieval"));
  panel.append(form, h("p.lab-note", {}, "Retrieval only (local BM25, MiniLM embeddings, FAISS, RRF and the cross-encoder). No Gemini call."));
}
async function getCompare(k = 15) {
  if (compareData && compareData.k === k && compareData.q === lastQ) return compareData.d;
  const d = await api.compare(lastQ, k);
  compareData = { k, q: lastQ, d };
  return d;
}

// ------------------------------------------------------------------ X-Ray
async function renderXray(panel) {
  queryForm(panel, () => showLab());
  const out = h("div.lab-grid");
  panel.append(out);
  out.append(h("p.muted", {}, "Searching…"));
  let d;
  try { d = await getCompare(15); } catch (e) { out.replaceChildren(h("p.lab-err", {}, friendly(e))); return; }
  const R = d.modes.hybrid_rerank;
  const card1 = h("figure.lab-card", {}, h("h3", {}, "Rank journey of the top 15 passages"),
    h("p.take", {}, "Each line is one passage: its rank in BM25, dense search, the fused list, and after cross-encoder re-ranking. The accent lines are the 5 passages an answer would use."),
    slope(R.results));
  const lat = Object.entries(R.latency_ms || {}).filter(([k]) => k !== "total_ms");
  const card2 = h("figure.lab-card", {}, h("h3", {}, "Where the time went (hybrid + re-rank)"),
    h("p.take", {}, `Total ${fms(R.latency_ms?.total_ms)}. The cross-encoder is the expensive step; everything else takes milliseconds.`),
    bars(lat.map(([k, v]) => [k.replace(/_ms$/, "").replace("_", " "), v]), "--series-4", fms));
  const card3 = h("figure.lab-card.wide", {}, h("h3", {}, "Top 5 after re-ranking"),
    h("table.lab-table", {}, h("thead", {}, h("tr", {}, ["#", "document", "page", "type", "BM25", "dense", "fusion", "re-rank score", "note"].map((x) => h("th", {}, x)))),
      h("tbody", {}, R.results.slice(0, 5).map((r) => h("tr", {}, h("td", {}, r.rank), h("td", {}, state.docMap[r.doc_id]?.title || r.doc_id), h("td", {}, r.page ?? "–"), h("td", {}, r.type),
        h("td", {}, r.trace?.bm25_rank ?? "–"), h("td", {}, r.trace?.dense_rank ?? "–"), h("td", {}, r.trace?.fused_rank ?? "–"), h("td", {}, f2(r.trace?.rerank_score)), h("td", {}, r.trace?.pinned || ""))))));
  out.replaceChildren(card1, card2, card3);
}

function slope(results) {
  const W = 520, top = 30, rowH = 18, rows = 15, H = top + rowH * (rows + 1.5) + 8;
  const cols = [["BM25", "bm25_rank"], ["Dense", "dense_rank"], ["Fusion", "fused_rank"], ["Re-rank", "rank"]];
  const cx = (i) => 40 + i * ((W - 170) / 3);
  const cy = (r) => (r == null || r > rows ? top + rowH * (rows + 0.8) : top + rowH * (r - 1));
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "lab-svg", role: "img", "aria-label": "Rank of each passage across BM25, dense, fusion and re-rank" });
  cols.forEach(([name], i) => {
    s("line", { x1: cx(i), x2: cx(i), y1: top - 10, y2: H - 6, class: "col" }, svg);
    const t = s("text", { x: cx(i), y: 14, "text-anchor": "middle", class: "axis strong" }, svg); t.textContent = name;
  });
  for (const r of [1, 5, 10, 15]) { const t = s("text", { x: 6, y: cy(r) + 4, class: "axis" }, svg); t.textContent = r; }
  const below = s("text", { x: 6, y: cy(99) + 4, class: "axis" }, svg); below.textContent = ">15";
  for (const c of [...results].sort((a, b) => b.rank - a.rank)) {
    const tr = c.trace || {};
    const pts = cols.map(([, k], i) => [cx(i), cy(k === "rank" ? c.rank : tr[k])]);
    const isTop = c.rank <= 5;
    const g = s("g", { class: `row${isTop ? " top" : ""}` }, svg);
    s("path", { d: pts.map((p, i) => `${i ? "L" : "M"}${p[0]},${p[1]}`).join(" "), class: "ln" }, g);
    for (const p of pts) s("circle", { cx: p[0], cy: p[1], r: isTop ? 3 : 2 }, g);
    const t = s("title", {}, g);
    t.textContent = `${state.docMap[c.doc_id]?.title || c.doc_id} p.${c.page ?? "–"}: BM25 ${tr.bm25_rank ?? "–"}, dense ${tr.dense_rank ?? "–"}, fusion ${tr.fused_rank ?? "–"}, final ${c.rank}${tr.pinned ? ` (${tr.pinned})` : ""}\n${c.snippet.slice(0, 120)}…`;
    if (isTop) { const lab = s("text", { x: cx(3) + 10, y: cy(c.rank) + 4, class: "lab-label" }, g); lab.textContent = `${c.doc_id} · ${c.chunk_id.replace(/^.*_/, "")}${tr.pinned ? " 📌" : ""}`; }
  }
  return svg;
}

function bars(rows, color, fmt = f2) {
  const W = 520, rowH = 28, L = 120, H = rows.length * rowH + 10, pw = W - L - 80;
  const max = Math.max(...rows.map(([, v]) => v || 0), 1e-9);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "lab-svg", role: "img", "aria-label": "Bar chart" });
  rows.forEach(([name, v], i) => {
    const y = 6 + i * rowH;
    const t = s("text", { x: L - 10, y: y + 15, "text-anchor": "end", class: "axis" }, svg); t.textContent = name;
    s("rect", { x: L, y: y + 4, width: Math.max(2, (v / max) * pw), height: 16, rx: 4, fill: `var(${color})` }, svg);
    const vt = s("text", { x: L + Math.max(2, (v / max) * pw) + 6, y: y + 16, class: "val" }, svg); vt.textContent = fmt(v);
  });
  return svg;
}

// ------------------------------------------------------------------ Compare
async function renderCompare(panel) {
  queryForm(panel, () => showLab());
  const box = h("div.lab-compare");
  panel.append(box);
  box.append(h("p.muted", {}, "Searching…"));
  let d;
  try { d = await getCompare(5); } catch (e) { box.replaceChildren(h("p.lab-err", {}, friendly(e))); return; }
  const cols = h("div.cmp-cols");
  for (const [m, name, c] of MODES) {
    const r = d.modes[m];
    cols.append(h("div.cmp-col", { style: { "--c": `var(${c})` } }, h("h4", {}, name, h("span.tnum", {}, fms(r.latency_ms?.total_ms))),
      r.results.map((x, i) => h("div.cmp-cell", { "data-cid": x.chunk_id, tabindex: "0", title: x.snippet },
        h("b", {}, `${i + 1}. ${x.doc_id} · ${x.chunk_id.replace(/^.*_/, "")}`), h("span", {}, x.snippet.slice(0, 90) + "…")))));
  }
  const svg = s("svg", { class: "cmp-links", "aria-hidden": "true" });
  box.replaceChildren(svg, cols, h("p.lab-note", {}, "Lines connect the same passage across methods. Hover a cell to trace it."));
  requestAnimationFrame(() => {
    const base = box.getBoundingClientRect();
    const colEls = $$(".cmp-col", cols);
    for (let i = 0; i < colEls.length - 1; i++) {
      for (const a of $$(".cmp-cell", colEls[i])) {
        const b = colEls[i + 1].querySelector(`.cmp-cell[data-cid="${CSS.escape(a.dataset.cid)}"]`); if (!b) continue;
        const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
        const x1 = ra.right - base.left, y1 = ra.top + ra.height / 2 - base.top, x2 = rb.left - base.left, y2 = rb.top + rb.height / 2 - base.top;
        s("path", { d: `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`, "data-cid": a.dataset.cid }, svg);
      }
    }
    const lit = (id, onn) => $$(`[data-cid="${CSS.escape(id)}"]`, box).forEach((e) => e.classList.toggle("lit", onn));
    $$(".cmp-cell", cols).forEach((c) => { c.addEventListener("mouseenter", () => lit(c.dataset.cid, true)); c.addEventListener("mouseleave", () => lit(c.dataset.cid, false)); });
  });
}

// ------------------------------------------------------------------ Evaluation
async function renderEval(panel) {
  panel.append(h("p.muted", {}, "Loading the evaluation…"));
  let d;
  try { d = await api.evalResults(); } catch (e) { panel.replaceChildren(h("p.lab-err", {}, friendly(e), " Run python eval/run_eval.py --retrieval first.")); return; }
  const R = d.retrieval, G = d.generation;
  const cards = [];
  if (R) {
    const m = (k, x) => R.modes[k]?.overall?.[x];
    cards.push(chartCard("Four search methods on the TEST questions",
      `Re-ranking lifts MRR@10 from ${f2(m("bm25", "mrr@10"))} (keyword search) to ${f2(m("hybrid_rerank", "mrr@10"))}, with the evidence in the top 5 for ${Math.round((m("hybrid_rerank", "recall@5") || 0) * 100)}% of questions.`,
      grouped(["R@1", "R@5", "MRR@10", "AnsCov@5"], MODES.map(([k, n, c]) => ({ name: n, color: c, values: ["recall@1", "recall@5", "mrr@10", "answer_cov@5"].map((x) => m(k, x)) })))));
    const sets = Object.keys(R.modes.hybrid_rerank.by_set || {});
    const bs = (k, set) => R.modes[k]?.by_set?.[set]?.["mrr@10"];
    if (sets.length) cards.push(chartCard("Clean questions vs. questions typed like real people",
      `Realistic questions (typos, slang, other words) are harder: MRR ${f2(bs("hybrid_rerank", "realistic"))} vs ${f2(bs("hybrid_rerank", "main"))}.`,
      grouped(sets.map((x) => `${x} (n=${R.modes.hybrid_rerank.by_set[x].n})`), MODES.map(([k, n, c]) => ({ name: n, color: c, values: sets.map((x) => bs(k, x)) })))));
    const types = Object.keys(R.modes.hybrid_rerank.by_type || {});
    const bt = (k, t) => R.modes[k]?.by_type?.[t]?.["mrr@10"];
    if (types.length) cards.push(chartCard("By question type (MRR@10)", "Keyword search vs the full pipeline per question type.",
      grouped(types.map((t) => TYPE_NAMES[t] || t), [MODES[0], MODES[3]].map(([k, n, c]) => ({ name: n, color: c, values: types.map((t) => bt(k, t)) })), true)));
    const lat = MODES.map(([k, n]) => [n, R.modes[k]?.latency_ms?.total_ms?.p50]);
    cards.push(chartCard("Search latency per question (p50)", "The cross-encoder is the price of the accuracy above.", { svg: bars(lat, "--series-4", fms) }));
  }
  if (G) {
    const o = G.overall;
    const items = [["correctness", "Correctness"], ["faithfulness", "Faithfulness"], ["citation_precision", "Citation precision"], ["grounding_honesty", "Grounding honesty"], ["language_match", "Language match"]];
    cards.push(chartCard(`Answer quality (${G.n} TEST questions)`, `${Math.round((o.faithfulness || 0) * 100)}% of grounded sentences verified by the local checker.`,
      { svg: bars(items.map(([k, n]) => [n, o[k]]), "--series-1") }));
  }
  panel.replaceChildren(h("p.lab-note", {}, `All numbers are on the held-out TEST split. Tuning used the dev split only. Generated ${R?.generated_at || ""}.`),
    h("div.lab-grid", {}, cards), h("section.lab-card.wide.lab-notes", {}, h("h3", {}, "Evaluation notes"), md(d.notes || "No notes found in README.md.")));
}
function chartCard(title, take, chart) {
  return h("figure.lab-card", {}, h("h3", {}, title), h("p.take", {}, take), chart.legend || null, chart.svg, chart.table || null);
}
function grouped(groups, series, rotate = false) {
  const W = 520, H = rotate ? 260 : 230, L = 34, B = rotate ? 70 : 34, T = 14, ph = H - B - T, pw = W - L - 6;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "lab-svg", role: "img", "aria-label": series.map((x) => x.name).join(", ") });
  for (const v of [0, 0.25, 0.5, 0.75, 1]) {
    const y = T + ph * (1 - v);
    s("line", { x1: L, x2: W - 6, y1: y, y2: y, class: v ? "grid" : "base" }, svg);
    const t = s("text", { x: L - 6, y: y + 4, "text-anchor": "end", class: "axis" }, svg); t.textContent = v.toFixed(2);
  }
  const gw = pw / groups.length, inner = gw * 0.78, bw = (inner - 2 * (series.length - 1)) / series.length;
  groups.forEach((gname, gi) => {
    const gx = L + gi * gw + (gw - inner) / 2;
    series.forEach((se, si) => {
      const v = se.values[gi]; if (v == null) return;
      const x = gx + si * (bw + 2), y = T + ph * (1 - v);
      const r = s("rect", { x, y, width: bw, height: Math.max(0, T + ph - y), rx: 3, fill: `var(${se.color})` }, svg);
      s("title", {}, r).textContent = `${se.name} · ${gname}: ${(+v).toFixed(3)}`;
    });
    const tx = L + gi * gw + gw / 2;
    const t = s("text", { x: tx, y: T + ph + 16, "text-anchor": rotate ? "end" : "middle", class: "axis", transform: rotate ? `rotate(-32 ${tx} ${T + ph + 16})` : "" }, svg);
    t.textContent = gname;
  });
  const legend = h("div.lab-legend", {}, series.map((se) => h("span", {}, h("i", { style: { background: `var(${se.color})` } }), se.name)));
  const table = h("details.lab-details", {}, h("summary", {}, "Show as table"),
    h("table.lab-table", {}, h("thead", {}, h("tr", {}, h("th", {}, ""), series.map((se) => h("th", {}, se.name)))),
      h("tbody", {}, groups.map((g, gi) => h("tr", {}, h("td", {}, g), series.map((se) => h("td", {}, f2(se.values[gi]))))))));
  return { svg, legend, table };
}
function md(text) {
  const esc = (t) => t.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`(.+?)`/g, "<code>$1</code>");
  const out = h("div.lab-md");
  for (const block of text.split(/\n{2,}/)) {
    const lines = block.split("\n");
    if (lines.every((l) => /^\s*[-*] /.test(l) || /^\s{2,}\S/.test(l))) {
      const ul = h("ul"); let cur = null;
      for (const l of lines) { if (/^\s*[-*] /.test(l)) { cur = h("li", { html: inline(l.replace(/^\s*[-*] /, "")) }); ul.append(cur); } else if (cur) cur.innerHTML += " " + inline(l.trim()); }
      out.append(ul);
    } else if (/^#{2,}\s/.test(block)) out.append(h("h4", { html: inline(block.replace(/^#+\s*/, "")) }));
    else out.append(h("p", { html: inline(block.replace(/\n/g, " ")) }));
  }
  return out;
}

// ------------------------------------------------------------------ System
async function renderSystem(panel) {
  panel.append(h("p.muted", {}, "Loading…"));
  let st;
  try { st = await api.status(); } catch (e) { panel.replaceChildren(h("p.lab-err", {}, friendly(e))); return; }
  const kv = (rows) => h("dl.lab-kv", {}, rows.map(([k, v]) => [h("dt", {}, k), h("dd.tnum", {}, String(v ?? "–"))]));
  panel.replaceChildren(h("div.lab-grid", {},
    h("section.lab-card", {}, h("h3", {}, "Gemini budget"), kv([["active model", st.active_model], ["calls used today", st.calls_used_today], ["remaining today", st.remaining_budget],
      ["cache hit rate today", st.cache_hit_rate == null ? "–" : `${Math.round(st.cache_hit_rate * 100)}%`], ["warm-up", fms(st.warmup_ms)]])),
    h("section.lab-card", {}, h("h3", {}, "Index"), kv(Object.entries(st.index || {}))),
    h("section.lab-card.wide", {}, h("h3", {}, "Model fallback chain"),
      h("table.lab-table", {}, h("thead", {}, h("tr", {}, ["model", "state", "until", "reason"].map((x) => h("th", {}, x)))),
        h("tbody", {}, (st.models || []).map((m) => h("tr", {}, h("td", {}, m.name), h("td", {}, m.status), h("td", {}, m.until || ""), h("td", {}, (m.reason || "").slice(0, 80))))))),
    h("section.lab-card.wide", {}, h("h3", {}, "Retrieval parameters (tuned on dev)"), h("pre.lab-pre", {}, JSON.stringify(st.retrieval_params, null, 1)),
      h("h3", {}, "Verification thresholds"), h("pre.lab-pre", {}, JSON.stringify(st.verify_thresholds)))));
}
