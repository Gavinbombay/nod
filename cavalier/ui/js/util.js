const ALLOWED_EXTERNAL_HOSTS = new Set([
  "x.com",
  "www.x.com",
  "twitter.com",
  "www.twitter.com",
  "github.com",
  "www.github.com",
  "huggingface.co",
  "www.huggingface.co",
  "gist.github.com"
]);

export function esc(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;")
    .replaceAll("'", "&#39;");
}

export function safeUrl(raw) {
  const s = String(raw ?? "").trim();
  if (!s) return "";
  try {
    const u = new URL(s);
    if (u.protocol !== "https:") return "";
    const host = u.hostname.toLowerCase();
    if (ALLOWED_EXTERNAL_HOSTS.has(host)) return u.href;
    if (host.endsWith(".github.com") || host.endsWith(".huggingface.co")) return u.href;
    return "";
  } catch {
    return "";
  }
}

export function safeMediaUrl(raw) {
  const s = String(raw ?? "").trim();
  if (!s) return "";
  if (s.startsWith("/api/social/media/")) return s;
  return "";
}

export function mediaUrlFromPath(p) {
  const s = String(p ?? "").trim();
  if (!s) return "";
  if (s.startsWith("/api/social/media/")) return s;
  const parts = s.split(/[\\/]/);
  const name = parts[parts.length - 1];
  if (!name || name === "." || name === "..") return "";
  return `/api/social/media/${encodeURIComponent(name)}`;
}

export function initials(name) {
  const s = String(name ?? "").trim().replace(/^@/, "");
  if (!s) return "OP";
  const words = s.split(/\s+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  return s.slice(0, 2).toUpperCase();
}

export function normHandle(h) {
  return String(h ?? "").trim().replace(/^@+/, "").toLowerCase();
}

export function fmtNum(n) {
  if (n === null || n === undefined || n === "" || n === "unavailable") return "unavailable";
  const num = Number(n);
  if (!Number.isFinite(num)) return String(n);
  return num.toLocaleString("en-US");
}

export function fmtDelta(d) {
  if (d === null || d === undefined || d === "" || d === "unavailable") return "unavailable";
  const num = Number(d);
  if (!Number.isFinite(num)) return String(d);
  if (num > 0) return `+${num.toLocaleString("en-US")}`;
  return num.toLocaleString("en-US");
}

export function relTime(iso) {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return String(iso);
  const diff = Math.round((t - Date.now()) / 1000);
  const abs = Math.abs(diff);
  const r = (n, u) => (diff >= 0 ? `in ${n}${u}` : `${n}${u} ago`);
  if (abs < 60) return r(abs, "s");
  if (abs < 3600) return r(Math.round(abs / 60), "m");
  if (abs < 86400) return r(Math.round(abs / 3600), "h");
  return r(Math.round(abs / 86400), "d");
}

export function fmtCountdown(secs) {
  const s = Math.max(0, Math.floor(Number(secs) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m ${String(r).padStart(2, "0")}s`;
  return `${r}s`;
}

export function debounce(fn, ms = 250) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

export function toast(message, tone = "neutral", ms = 3200) {
  const root = document.getElementById("toast-root");
  if (!root) return;
  const node = document.createElement("div");
  const cls = tone === "ok" ? "is-ok" : tone === "warn" ? "is-warn" : tone === "danger" ? "is-danger" : "";
  node.className = `toast ${cls}`.trim();
  node.textContent = String(message ?? "");
  root.appendChild(node);
  setTimeout(() => { node.remove(); }, ms);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(String(text ?? ""));
    toast("Copied to clipboard", "ok", 1800);
    return true;
  } catch {
    toast("Clipboard copy unavailable", "warn", 2200);
    return false;
  }
}

export function detectVideo(pathOrName) {
  return /\.(mp4|mov|webm)$/i.test(String(pathOrName ?? ""));
}

export function renderSafeMarkdown(raw) {
  const src = String(raw ?? "");
  const codeBlocks = [];
  const work = src.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, _lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code>${esc(code.trimEnd())}</code></pre>`);
    return `@@CODEBLOCK_${idx}@@`;
  });

  const lines = work.split(/\r?\n/);
  const out = [];
  let inList = false;

  const inlineFmt = (line) => {
    let s = esc(line);
    s = s.replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`);
    s = s.replace(/\*\*([^*]+)\*\*/g, (_, b) => `<strong>${b}</strong>`);
    return s;
  };

  for (const ln of lines) {
    const trim = ln.trim();
    const cbMatch = /^@@CODEBLOCK_(\d+)@@$/.exec(trim);
    if (cbMatch) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(codeBlocks[Number(cbMatch[1])] || "");
      continue;
    }
    if (/^[-*]\s+/.test(trim)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${inlineFmt(trim.slice(2))}</li>`);
      continue;
    }
    if (inList) { out.push("</ul>"); inList = false; }
    if (!trim) continue;
    if (/^#{1,3}\s+/.test(trim)) {
      out.push(`<p><strong>${inlineFmt(trim.replace(/^#{1,3}\s+/, ""))}</strong></p>`);
    } else {
      out.push(`<p>${inlineFmt(trim)}</p>`);
    }
  }
  if (inList) out.push("</ul>");
  return out.join("");
}

export function extractDraftCandidate(text) {
  const s = String(text ?? "");
  const fence = /```(?:text|draft|post|x|markdown)?\n([\s\S]*?)```/i.exec(s);
  if (fence && fence[1].trim()) return fence[1].trim();
  return s.trim();
}
