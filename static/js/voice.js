// voice.js: browser-only voice (no AI quota). The mic morphs the composer into a voice bar with a live waveform
// (Web Audio AnalyserNode), the live transcript, a timer and Cancel / Done; auto-send after a short silence; hold
// Space to talk. Read aloud highlights the sentence being spoken and its evidence in the Source Panel, with a small
// floating player (pause / resume / stop / speed). Hands-free mode listens again after an answer is read.
import { $, $$, h, icon, anim, isTyping, reduced, dur } from "./dom.js";
import { settings, setSetting, state } from "./store.js";
import { followEvidence } from "./sources.js";
import { toast } from "./toast.js";

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const SILENCE_MS = 1300;
let C = null;                 // composer api
let rec = null, listening = false, base = "", finalText = "", silenceTimer = null, ptt = false, before = "";
let audio = null, t0 = 0, timerId = 0;
let ui = {};

export const voiceSupported = () => !!SR;

function speechLang() {
  const v = settings.voiceLang;
  if (v && v !== "auto") return v;
  const l = settings.language;
  if (l === "ta") return "ta-IN";
  if (l === "hi") return "hi-IN";
  const n = (navigator.language || "en-IN").toLowerCase();
  if (n.startsWith("ta")) return "ta-IN";
  if (n.startsWith("hi")) return "hi-IN";
  return n.startsWith("en-us") ? "en-US" : "en-IN";
}

export function initVoice(composer) {
  C = composer;
  const canvas = h("canvas.wave", { "aria-hidden": "true" });
  const transcript = h("span.vb-transcript", { "aria-live": "polite" }, "Listening…");
  const timer = h("span.vb-timer.tnum", {}, "0:00");
  const cancel = h("button.btn.btn-sm.btn-ghost", { type: "button", onclick: () => stop(false, true) }, "Cancel");
  const done = h("button.btn.btn-sm.btn-primary", { type: "button", onclick: () => stop(true) }, icon("check"), "Done");
  C.voiceBar.replaceChildren(h("span.vb-rec", { "aria-hidden": "true" }), canvas, transcript, timer, cancel, done);
  ui = { canvas, transcript, timer };
  C.mic.addEventListener("click", toggle);
  if (!SR) C.mic.setAttribute("aria-label", "Voice input (not available in this browser)");

  // hold Space to talk when not typing
  addEventListener("keydown", (e) => {
    if (e.code !== "Space" || e.repeat || !SR || isTyping(e.target) || document.querySelector("dialog[open]") || state.route.name === "lab") return;
    if (e.target.closest?.("button, a, [role='button'], [role='radio']")) return;
    e.preventDefault(); ptt = true; if (!listening) start();
  });
  addEventListener("keyup", (e) => { if (e.code === "Space" && ptt) { ptt = false; if (listening) stop(true); } });
  addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (listening) { stop(false, true); return; }
    if (reading) stopSpeaking();
    if (settings.handsFree && hfActive) { hfActive = false; toast("Hands-free paused. Turn it off in Settings."); }
  });
  if ("speechSynthesis" in window) speechSynthesis.getVoices();
}

export function toggle() {
  if (!SR) { C.showNote("Voice input works in Chrome or Edge. You can keep typing your question here."); return; }
  listening ? stop(true) : start();
}

function start() {
  if (listening || state.generating) return;
  stopSpeaking();
  before = C.value;
  base = before.trim() ? before.trim() + " " : "";
  finalText = "";
  try { rec = new SR(); } catch { C.showNote("Voice input couldn't start in this browser. Typing still works."); return; }
  rec.lang = speechLang(); rec.interimResults = true; rec.continuous = true; rec.maxAlternatives = 1;
  rec.onresult = (ev) => {
    let interim = "";
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const r = ev.results[i];
      if (r.isFinal) finalText += r[0].transcript; else interim += r[0].transcript;
    }
    const text = (base + finalText + interim).replace(/\s+/g, " ").trimStart();
    C.value = text;
    ui.transcript.textContent = text || "Listening…";
    ui.transcript.classList.toggle("has-text", !!text);
    clearTimeout(silenceTimer);
    if (settings.autoSend && !ptt) silenceTimer = setTimeout(() => stop(true), SILENCE_MS);
  };
  rec.onerror = (ev) => {
    const msg = {
      "not-allowed": "Microphone access is blocked. Allow it from the address bar, or keep typing.",
      "service-not-allowed": "Microphone access is blocked. Allow it from the address bar, or keep typing.",
      "no-speech": "We didn't hear anything. Try again, a little closer to the mic.",
      "audio-capture": "No microphone was found. You can keep typing.",
      network: "Voice input needs an internet connection in this browser.",
      "language-not-supported": "This browser can't recognise that language. Pick another one in Settings.",
    }[ev.error];
    if (msg) C.showNote(msg);
    stop(false, ev.error !== "no-speech");
  };
  rec.onend = () => { if (listening) stop(!!finalText.trim() && settings.autoSend); };
  try { rec.start(); } catch { return; }
  listening = true;
  C.el.classList.add("voice-on");
  C.voiceBar.hidden = false;
  anim(C.voiceBar, [{ opacity: 0, transform: "scale(.98)" }, { opacity: 1, transform: "none" }], { duration: dur(2) });
  C.mic.setAttribute("aria-pressed", "true");
  C.mic.setAttribute("aria-label", "Stop voice input");
  ui.transcript.textContent = base.trim() || "Listening…";
  t0 = performance.now();
  ui.timer.textContent = "0:00";
  timerId = setInterval(() => { const s = Math.floor((performance.now() - t0) / 1000); ui.timer.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }, 250);
  startWave();
}

function stop(send, restore = false) {
  if (!listening) return;
  listening = false;
  clearTimeout(silenceTimer); clearInterval(timerId);
  try { rec?.stop(); } catch { /* already stopped */ }
  rec = null;
  C.el.classList.remove("voice-on");
  C.voiceBar.hidden = true;
  C.mic.setAttribute("aria-pressed", "false");
  C.mic.setAttribute("aria-label", "Speak your question");
  stopWave();
  if (restore) { C.value = before; return; }
  if (send && C.value.trim()) C.el.requestSubmit();
  else C.focus();
}

// ------------------------------------------------------------------ waveform: smooth bars in the accent color
async function startWave() {
  const cv = ui.canvas, g = cv.getContext("2d");
  const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
  const N = 36, levels = new Array(N).fill(0);
  let analyser = null, buf = null;
  audio = { raf: 0 };
  if (navigator.mediaDevices?.getUserMedia) {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!listening) { stream.getTracks().forEach((t) => t.stop()); return; }
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      analyser = ctx.createAnalyser(); analyser.fftSize = 256; analyser.smoothingTimeConstant = 0.75;
      ctx.createMediaStreamSource(stream).connect(analyser);
      buf = new Uint8Array(analyser.frequencyBinCount);
      Object.assign(audio, { ctx, stream });
    } catch { /* no level meter: bars breathe gently instead */ }
  }
  const draw = (t) => {
    if (!audio) return;
    const dpr = devicePixelRatio || 1, w = cv.clientWidth, hh = cv.clientHeight;
    if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(hh * dpr); }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, hh);
    if (analyser) analyser.getByteFrequencyData(buf);
    const gap = 3, bw = Math.max(2, (w - gap * (N - 1)) / N);
    for (let i = 0; i < N; i++) {
      let v;
      if (analyser) { const bin = Math.floor(2 + (i / N) * (buf.length * 0.55)); v = buf[bin] / 255; }
      else v = reduced() ? 0.15 : 0.12 + 0.1 * Math.sin(t / 380 + i * 0.5);
      levels[i] += (v - levels[i]) * 0.35;
      const bh = Math.max(3, levels[i] * hh * 0.95);
      g.fillStyle = accent;
      g.globalAlpha = 0.45 + 0.55 * Math.min(1, levels[i] * 1.6);
      const x = i * (bw + gap), y = (hh - bh) / 2;
      g.beginPath(); g.roundRect ? g.roundRect(x, y, bw, bh, bw / 2) : g.rect(x, y, bw, bh); g.fill();
    }
    g.globalAlpha = 1;
    audio.raf = requestAnimationFrame(draw);
  };
  audio.raf = requestAnimationFrame(draw);
}
function stopWave() {
  if (!audio) return;
  cancelAnimationFrame(audio.raf);
  audio.stream?.getTracks().forEach((t) => t.stop());
  audio.ctx?.close().catch(() => {});
  audio = null;
}

// ------------------------------------------------------------------ read aloud
let reading = null, hfActive = true;
const LANG = { en: "en-IN", ta: "ta-IN", hi: "hi-IN", "ta-latn": "en-IN", "hi-latn": "en-IN" };
function pickVoice(lang) {
  const vs = speechSynthesis.getVoices();
  if (settings.voiceName) { const v = vs.find((x) => x.name === settings.voiceName); if (v) return v; }
  const l = lang.toLowerCase();
  return vs.find((v) => v.lang.toLowerCase() === l) || vs.find((v) => v.lang.toLowerCase().startsWith(l.slice(0, 2))) || null;
}

/** Read one answer aloud. answerEl = the rendered .answer; button = the action button pressed. */
export function readAloud(result, answerEl) {
  if (!("speechSynthesis" in window)) { toast("Read aloud isn't available in this browser."); return; }
  if (reading && reading.el === answerEl) { togglePause(); return; }
  stopSpeaking();
  const lang = LANG[(result.language || "en").toLowerCase()] || (/[஀-௿]/.test(result.question) ? "ta-IN" : /[ऀ-ॿ]/.test(result.question) ? "hi-IN" : "en-IN");
  const queue = [];
  const sents = $$(".answer-text .sent, .good-to-know .sent", answerEl);
  const grounded = result.answer?.grounded || [];
  for (const el of sents) {
    const gi = el.dataset.g != null ? +el.dataset.g : null;
    queue.push({ text: el.textContent, el, cite: gi != null ? grounded[gi]?.citations?.[0] : null });
  }
  if (result.answer?.needs_clarification) queue.push({ text: result.answer.needs_clarification });
  if (!queue.length) return;
  if (!pickVoice(lang) && !lang.startsWith("en")) toast("No voice for this language is installed, so your system voice will read it.");
  reading = { queue, i: 0, el: answerEl, result, lang, paused: false };
  hfActive = true;
  player(true);
  next();
}
function next() {
  const r = reading; if (!r) return;
  $$(".sent.speaking", r.el).forEach((x) => x.classList.remove("speaking"));
  if (r.i >= r.queue.length) {
    stopSpeaking();
    if (settings.handsFree && hfActive && SR) setTimeout(() => { if (!reading && !listening) start(); }, 450);
    return;
  }
  const item = r.queue[r.i++];
  const u = new SpeechSynthesisUtterance(item.text);
  u.lang = r.lang; u.voice = pickVoice(r.lang); u.rate = +settings.voiceRate || 1;
  u.onstart = () => {
    item.el?.classList.add("speaking");
    item.el?.scrollIntoView({ block: "nearest", behavior: reduced() ? "auto" : "smooth" });
    if (item.cite) followEvidence(item.cite, r.result);
  };
  u.onend = () => { if (reading === r && !r.paused) next(); };
  u.onerror = () => { if (reading === r) next(); };
  speechSynthesis.speak(u);
}
function togglePause() {
  if (!reading) return;
  reading.paused = !reading.paused;
  reading.paused ? speechSynthesis.pause() : speechSynthesis.resume();
  player(true);
}
export function stopSpeaking() {
  if (!("speechSynthesis" in window)) return;
  const r = reading; reading = null;
  speechSynthesis.cancel();
  if (r) $$(".sent.speaking", r.el).forEach((x) => x.classList.remove("speaking"));
  player(false);
}

function player(show) {
  const p = $("#player");
  if (!show) {
    if (!p.hidden) anim(p, [{ opacity: 1, transform: "translate(-50%, 0)" }, { opacity: 0, transform: "translate(-50%, 12px)" }], { duration: dur(1) }).then(() => { if (!reading) p.hidden = true; });
    return;
  }
  const r = reading;
  const speed = h("select.select.player-speed", { "aria-label": "Reading speed" },
    [0.8, 1, 1.25, 1.5].map((v) => h("option", { value: String(v), selected: +settings.voiceRate === v }, `${v}×`)));
  speed.addEventListener("change", () => setSetting("voiceRate", +speed.value));
  p.replaceChildren(
    h("span.player-wave", { "aria-hidden": "true", class: r.paused ? "paused" : "" }, h("i"), h("i"), h("i"), h("i")),
    h("span.player-label", {}, r.paused ? "Paused" : "Reading aloud"),
    h("button.icon-btn.sm", { type: "button", "aria-label": r.paused ? "Resume" : "Pause", onclick: togglePause }, icon(r.paused ? "play" : "pause")),
    speed,
    h("button.icon-btn.sm", { type: "button", "aria-label": "Stop reading", onclick: stopSpeaking }, icon("stop")));
  if (p.hidden) {
    p.hidden = false;
    anim(p, [{ opacity: 0, transform: "translate(-50%, 16px)" }, { opacity: 1, transform: "translate(-50%, 0)" }], { duration: dur(3) });
  }
}
