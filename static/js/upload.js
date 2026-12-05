// upload.js: add a document. A full-window drop overlay when a file is dragged in, the file picker, and an upload
// card with a progress ring and friendly stages: Uploading -> Reading pages -> Looking at charts and images ->
// Getting it ready. When it's ready, a subtle success animation and the new document's chat opens.
import { $, h, icon, anim, dur } from "./dom.js";
import { api, friendly } from "./api.js";
import { state, emit, loadDocs, loadChats } from "./store.js";
import { go, chatPath } from "./router.js";
import { toastError } from "./toast.js";

const OK_EXT = [".pdf", ".docx", ".txt", ".md"];
const MAX_MB = 40;
const STAGES = [["upload", "Uploading"], ["read", "Reading pages"], ["vision", "Looking at charts and images"], ["ready", "Getting it ready"]];

export function pickFile() { $("#file-input").click(); }

export function initUpload() {
  const input = $("#file-input");
  input.addEventListener("change", () => { const f = input.files?.[0]; input.value = ""; if (f) uploadFile(f); });

  const overlay = $("#drop-overlay");
  overlay.replaceChildren(h("div.drop-card", {}, h("span.drop-ico", {}, icon("upload")), h("p.drop-title", {}, "Drop to add your document"), h("p.muted", {}, "PDF, Word, text or Markdown · up to 40 MB")));
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  addEventListener("dragenter", (e) => {
    if (!hasFiles(e) || state.route.name === "lab") return;
    e.preventDefault();
    if (depth++ === 0) { overlay.hidden = false; anim(overlay, [{ opacity: 0 }, { opacity: 1 }], { duration: dur(1) }); }
  });
  addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } });
  addEventListener("dragleave", (e) => { if (!hasFiles(e)) return; if (--depth <= 0) { depth = 0; hide(); } });
  addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; hide();
    const f = e.dataTransfer.files?.[0];
    if (f) uploadFile(f);
  });
  function hide() { anim(overlay, [{ opacity: 1 }, { opacity: 0 }], { duration: dur(1) }).then(() => { if (!depth) overlay.hidden = true; }); }

  // resume cards for ingestion that was still running when the page was reloaded
  api.jobs().then(({ jobs }) => { for (const j of jobs) if (j.status === "running") track(j.id, j.file, null); }).catch(() => {});
}

/** The home page drop zone (it also accepts a click to browse). */
export function initDropzone(el) {
  el.addEventListener("dragover", (e) => { e.preventDefault(); el.classList.add("over"); });
  el.addEventListener("dragleave", () => el.classList.remove("over"));
  el.addEventListener("drop", () => el.classList.remove("over"));
}

export async function uploadFile(file) {
  const ext = (file.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
  if (!OK_EXT.includes(ext)) { toastError("That file type isn't supported. Try a PDF, Word, text or Markdown file."); return; }
  if (file.size > MAX_MB * 1024 * 1024) { toastError("That file is too large. Files up to 40 MB work best."); return; }
  const card = uploadCard(file.name);
  card.stage("upload", 0.02);
  try {
    const { job_id } = await api.upload(file, (p) => card.stage("upload", 0.02 + p * 0.23));
    track(job_id, file.name, card);
  } catch (e) {
    card.fail(friendly(e));
  }
}

function track(jobId, fileName, card) {
  card = card || uploadCard(fileName);
  const u = { id: jobId, file: fileName, status: "running", docId: null, chatId: null };
  state.uploads.set(jobId, u);
  emit("uploads");
  let creep = 0.25, sawVision = false, misses = 0;
  const tick = async () => {
    let j;
    try { j = await api.job(jobId); misses = 0; } catch {
      if (++misses > 8) { finish(); card.fail("We lost track of this upload. Refresh to check whether it finished."); return; }
      setTimeout(tick, 1500); return;
    }
    u.docId = j.doc_id;
    if (j.status === "running") {
      if (j.step === "vision") { sawVision = true; creep = Math.max(creep, 0.55); card.stage("vision", Math.min(0.8, (creep += 0.02))); }
      else if (j.step === "indexing" || j.step === "card") { creep = Math.max(creep, 0.8); card.stage("ready", Math.min(0.96, (creep += 0.015)), !sawVision); }
      else card.stage("read", Math.min(0.54, (creep += 0.02)));
      setTimeout(tick, 700);
      return;
    }
    finish();
    if (j.status === "done") {
      u.status = "done"; u.chatId = j.chat_id;
      await Promise.all([loadDocs(), loadChats()]).catch(() => {});
      await card.done();
      if (j.chat_id) go(chatPath(j.chat_id));
    } else {
      card.fail("We couldn't read that file. Try another PDF, Word, text or Markdown file.");
    }
  };
  const finish = () => { u.status = "finished"; state.uploads.delete(jobId); emit("uploads"); };
  setTimeout(tick, 400);
}

// ------------------------------------------------------------------ the upload card
function uploadCard(name) {
  const R = 17, L = 2 * Math.PI * R;
  const ring = h("span.uc-ring", { html: `<svg viewBox="0 0 44 44" aria-hidden="true"><circle class="uc-track" cx="22" cy="22" r="${R}"/><circle class="uc-bar" cx="22" cy="22" r="${R}" stroke-dasharray="${L}" stroke-dashoffset="${L}"/></svg>` });
  ring.append(h("span.uc-check", {}, icon("check")));
  const stageEl = h("span.uc-stage", {}, "Uploading");
  const steps = h("ol.uc-steps", { "aria-hidden": "true" }, STAGES.map(([id]) => h("li", { "data-id": id })));
  const close = h("button.icon-btn.sm.uc-close", { type: "button", "aria-label": "Dismiss", hidden: true, onclick: () => remove() }, icon("x"));
  const el = h("div.upload-card", { role: "status", "aria-label": `Adding ${name}` }, ring,
    h("div.uc-body", {}, h("span.uc-name", {}, name), stageEl, steps), close);
  $("#uploads").append(el);
  anim(el, [{ opacity: 0, transform: "translateY(16px) scale(.98)" }, { opacity: 1, transform: "none" }], { duration: dur(3) });
  const bar = el.querySelector(".uc-bar");
  const set = (p) => { bar.style.strokeDashoffset = String(L * (1 - Math.max(0, Math.min(1, p)))); };
  const remove = async () => { await anim(el, [{ opacity: 1 }, { opacity: 0, transform: "translateY(8px) scale(.98)" }], { duration: dur(2) }); el.remove(); };
  return {
    stage(id, p, skipVision = false) {
      const i = STAGES.findIndex(([s]) => s === id);
      stageEl.textContent = STAGES[i][1] + "…";
      [...steps.children].forEach((li, k) => { li.dataset.state = k < i ? "done" : k === i ? "active" : ""; if (skipVision && li.dataset.id === "vision") li.dataset.state = "done"; });
      set(p);
    },
    async done() {
      set(1);
      [...steps.children].forEach((li) => { li.dataset.state = "done"; });
      stageEl.textContent = "Ready. Opening your chat…";
      el.classList.add("is-done");
      await new Promise((r) => setTimeout(r, 650));
      setTimeout(remove, 1800);
    },
    fail(msg) {
      el.classList.add("is-error");
      stageEl.textContent = msg;
      close.hidden = false;
      setTimeout(remove, 12000);
    },
  };
}
