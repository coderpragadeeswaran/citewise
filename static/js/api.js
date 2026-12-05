// api.js: every call to the citewise server, with friendly error messages (never a raw error or stack trace).

export class ApiError extends Error {
  constructor(message, status = 0) { super(message); this.status = status; }
}

const FRIENDLY = {
  0: "We can't reach citewise right now. Check that it's still running, then try again.",
  400: "That didn't work. Please try again.",
  403: "That can't be changed.",
  404: "We couldn't find that. It may have been deleted.",
  413: "That file is too large. Files up to 40 MB work best.",
  503: "citewise is still getting ready. Try again in a few seconds.",
  500: "Something went wrong on our side. Please try again.",
};

export function friendly(err) {
  if (err instanceof ApiError) return err.message;
  if (err && err.name === "AbortError") return "Stopped.";
  return FRIENDLY[0];
}

async function req(path, { method = "GET", body, signal, keepalive } = {}) {
  let r;
  try {
    r = await fetch(path, {
      method, signal, keepalive,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError(FRIENDLY[0], 0);
  }
  if (!r.ok) throw new ApiError(FRIENDLY[r.status] || FRIENDLY[r.status >= 500 ? 500 : 400], r.status);
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r;
}

const enc = encodeURIComponent;

export const api = {
  docs: () => req("/api/docs"),
  doc: (id) => req(`/api/docs/${enc(id)}`),
  pages: (id) => req(`/api/docs/${enc(id)}/pages`),
  deleteDoc: (id) => req(`/api/docs/${enc(id)}`, { method: "DELETE" }),
  pageUrl: (id, n, dpi = 144) => `/api/docs/${enc(id)}/page/${n}.png?dpi=${dpi}`,
  fileUrl: (id) => `/api/docs/${enc(id)}/file`,
  figureUrl: (fid) => `/api/figures/${enc(fid)}.png`,

  chats: () => req("/api/chats"),
  chat: (id) => req(`/api/chats/${enc(id)}`),
  createChat: (doc_id = "all") => req("/api/chats", { method: "POST", body: { doc_id } }),
  renameChat: (id, title) => req(`/api/chats/${enc(id)}`, { method: "PATCH", body: { title } }),
  deleteChat: (id, opts = {}) => req(`/api/chats/${enc(id)}`, { method: "DELETE", ...opts }),

  jobs: () => req("/api/jobs"),
  job: (id) => req(`/api/jobs/${enc(id)}`),

  // dev-only views (/lab)
  status: () => req("/api/status"),
  compare: (question, k = 5) => req("/api/compare", { method: "POST", body: { question, k } }),
  evalResults: () => req("/api/eval"),

  /** Upload with progress (fetch has no upload progress, XHR does). onProgress(0..1). */
  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", "/api/upload");
      x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total); };
      x.onload = () => {
        if (x.status >= 200 && x.status < 300) {
          try { resolve(JSON.parse(x.responseText)); } catch { reject(new ApiError(FRIENDLY[500], 500)); }
        } else if (x.status === 400) {
          reject(new ApiError("That file type isn't supported. Try a PDF, Word, text or Markdown file.", 400));
        } else reject(new ApiError(FRIENDLY[x.status] || FRIENDLY[500], x.status));
      };
      x.onerror = () => reject(new ApiError(FRIENDLY[0], 0));
      const f = new FormData(); f.append("file", file);
      x.send(f);
    });
  },
};

// small memo for things that don't change during a visit (page sizes, document text)
const memo = new Map();
export function cached(key, fn) {
  if (!memo.has(key)) memo.set(key, fn().catch((e) => { memo.delete(key); throw e; }));
  return memo.get(key);
}
export const forget = (prefix) => { for (const k of [...memo.keys()]) if (k.startsWith(prefix)) memo.delete(k); };
