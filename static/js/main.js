// main.js: boot. Theme, sidebar, conversation, source panel, uploads, global shortcuts, then the router.
import { $, h, logoMark, isTyping, closePopover } from "./dom.js";
import { state, emit, loadDocs, loadChats } from "./store.js";
import { initRouter, setRouteHandler, go } from "./router.js";
import { initTheme } from "./theme.js";
import { initSidebar, closeDrawer, syncCollapseLabel } from "./sidebar.js";
import { initChat, showHome, showChat, composer } from "./chat.js";
import { initSources, isOpen as sourceOpen, close as closeSource } from "./sources.js";
import { initUpload, pickFile } from "./upload.js";
import { openPalette } from "./palette.js";
import { toastError } from "./toast.js";

initTheme();
initSources();
initSidebar({ onUpload: pickFile, onPalette: openPalette });
syncCollapseLabel();
initChat();
initUpload();

// ------------------------------------------------------------------ routes
let labMod = null;
setRouteHandler(async (route) => {
  const lab = route.name === "lab";
  document.documentElement.classList.toggle("is-lab", lab);
  $("#lab-root").hidden = !lab;
  closePopover();
  emit("route", route);
  if (lab) {
    labMod = labMod || await import("./lab.js");
    return labMod.showLab();
  }
  if (route.name === "chat") return showChat(route.id);
  return showHome();
});

// ------------------------------------------------------------------ global shortcuts
addEventListener("keydown", (e) => {
  if (state.route.name === "lab") return;
  const mod = e.ctrlKey || e.metaKey;
  if (mod && (e.key === "k" || e.key === "K")) { e.preventDefault(); openPalette(); return; }
  if (document.querySelector("dialog[open]")) return;
  if (e.key === "/" && !isTyping(e.target)) { e.preventDefault(); composer()?.focus(); return; }
  if (e.key === "Escape") {
    if (document.querySelector(".menu")) return;           // the menu handles its own Esc
    if (document.documentElement.classList.contains("drawer-open")) { closeDrawer(); return; }
    if (sourceOpen() && !isTyping(e.target)) { closeSource(); return; }
  }
});

// ------------------------------------------------------------------ start (waits politely while the server warms up)
async function boot() {
  for (let i = 0; ; i++) {
    try {
      await Promise.all([loadDocs(), loadChats()]);
      break;
    } catch (e) {
      if (i === 0) showWarming();
      if (i > 60) { toastError("We can't reach citewise right now. Check that it's still running, then refresh."); return; }
      await new Promise((r) => setTimeout(r, 1500));
    }
  }
  $(".warming")?.remove();
  await initRouter();
}
function showWarming() {
  $("#view").replaceChildren(h("div.warming", { role: "status" }, logoMark(40), h("p", {}, "Getting citewise ready…"), h("span.warming-bar", {}, h("i"))));
}
boot();
export { go };
