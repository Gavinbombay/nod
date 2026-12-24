import { emit, setHaltState } from "./store.js";

export async function api(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const headers = { ...opts.headers };
  let body = opts.body;
  if (body !== undefined && body !== null && typeof body === "object" && !(body instanceof FormData) && !(body instanceof Blob) && !(body instanceof ArrayBuffer) && !ArrayBuffer.isView(body)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }

  const controller = new AbortController();
  const timeoutMs = Number(opts.timeoutMs) || 25000;
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(path, {
      method,
      headers,
      body,
      credentials: "same-origin",
      signal: controller.signal
    });
    const ct = res.headers.get("content-type") || "";
    let data = null;
    if (ct.includes("application/json")) {
      data = await res.json().catch(() => null);
    } else {
      const txt = await res.text().catch(() => "");
      data = txt ? { raw: txt } : null;
    }

    if (res.status === 401 && !opts.ignoreAuth && !path.startsWith("/api/auth/")) {
      emit("auth:required", data);
    }
    if (res.status === 423) {
      setHaltState(true, (data && (data.message || data.reason)) || "HALT active.");
    }
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    return { ok: false, status: 0, data: { error: "network_error", message: String(err?.message || err) } };
  } finally {
    clearTimeout(timer);
  }
}

export function connectEventStream({ onEvent, onState }) {
  let es = null;
  let closed = false;
  let retryTimer = null;
  let openedOnce = false;

  const open = () => {
    if (closed) return;
    try {
      es = new EventSource("/api/stream", { withCredentials: true });
      es.onopen = () => { openedOnce = true; onState?.("live"); };
      es.onmessage = (ev) => {
        try { onEvent?.(JSON.parse(ev.data)); } catch {}
      };
      es.addEventListener("status", (ev) => {
        try { onEvent?.({ type: "status", payload: JSON.parse(ev.data) }); } catch {}
      });
      es.addEventListener("timeline", (ev) => {
        try { onEvent?.({ type: "timeline", payload: JSON.parse(ev.data) }); } catch {}
      });
      es.onerror = () => {
        if (es) { es.close(); es = null; }
        if (!openedOnce) {
          closed = true;
          onState?.("offline");
          return;
        }
        onState?.("reconnecting");
        if (!closed) {
          clearTimeout(retryTimer);
          retryTimer = setTimeout(open, 4000);
        }
      };
    } catch {
      onState?.("offline");
    }
  };

  open();
  return () => {
    closed = true;
    clearTimeout(retryTimer);
    if (es) es.close();
  };
}
