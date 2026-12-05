// stream.js: POST /api/ask/stream and read its Server-Sent Events by hand (EventSource can't POST).
import { ApiError } from "./api.js";

/**
 * handlers: { stage(d), found(d), sentence(d), key_facts(d), follow_ups(d), done(result), error(d) }
 * Resolves with the final result (the "done" event); rejects with a friendly ApiError, or AbortError on Stop.
 */
export async function askStream(body, handlers = {}, signal) {
  let r;
  try {
    r = await fetch("/api/ask/stream", {
      method: "POST", signal,
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(body),
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("We can't reach citewise right now. Check that it's still running, then try again.", 0);
  }
  if (!r.ok || !r.body) {
    const msg = r.status === 503 ? "citewise is still getting ready. Try again in a few seconds."
      : r.status === 404 ? "This chat was deleted. Start a new one to keep asking." : "We couldn't start an answer. Please try again.";
    throw new ApiError(msg, r.status);
  }

  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "", result = null, failed = null;
  const dispatch = (block) => {
    let event = "message";
    const data = [];
    for (const line of block.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;            // comments / keep-alive pings
      const i = line.indexOf(":");
      const field = i < 0 ? line : line.slice(0, i);
      const val = i < 0 ? "" : line.slice(i + 1).replace(/^ /, "");
      if (field === "event") event = val;
      else if (field === "data") data.push(val);
    }
    if (!data.length) return;
    let payload;
    try { payload = JSON.parse(data.join("\n")); } catch { return; }
    if (event === "done") result = payload;
    if (event === "error") failed = payload;
    try { handlers[event]?.(payload); } catch (e) { console.warn(e); }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let m;
    while ((m = buf.match(/\r?\n\r?\n/))) {
      dispatch(buf.slice(0, m.index));
      buf = buf.slice(m.index + m[0].length);
    }
  }
  if (buf.trim()) dispatch(buf);
  if (!result) throw new ApiError(failed ? "Something went wrong while answering. Please try again." : "The answer was interrupted. Please try again.", 0);
  return result;
}
