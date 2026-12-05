// router.js: the URL reflects state (/, /chat/{id}, /lab) through the History API, so refresh and back/forward work.
// Route changes crossfade with the View Transitions API (fallback: a short fade).
import { state } from "./store.js";
import { viewTransition } from "./dom.js";

export function parse(path = location.pathname) {
  const m = /^\/chat\/([A-Za-z0-9_-]{1,64})\/?$/.exec(path);
  if (m) return { name: "chat", id: m[1] };
  if (/^\/lab\/?$/.test(path)) return { name: "lab" };
  return { name: "home" };
}

let handler = async () => {};
/** fn(route) renders a route; it may return a promise (the transition waits for it). */
export const setRouteHandler = (fn) => { handler = fn; };

function render(route, { transition = true } = {}) {
  state.route = route;
  return transition ? viewTransition(() => handler(route)) : Promise.resolve(handler(route));
}

/** Navigate to a path. replace = no new history entry. */
export function go(path, { replace = false, transition = true } = {}) {
  if (path !== location.pathname || replace) history[replace ? "replaceState" : "pushState"]({}, "", path);
  return render(parse(path), { transition });
}

export function initRouter() {
  addEventListener("popstate", () => render(parse()));
  return render(parse(), { transition: false });
}

export const chatPath = (id) => `/chat/${id}`;
