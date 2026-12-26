/* Cavalier MFD: OSS Worker panel (Priority Replies + Monday Brief + Refresh Queue)
 *
 * Modular OSS Worker queue panel. Same factory shape as social-hub.js:
 *
 *   import { createOssWorkerPanel } from "/js/oss-worker-panel.js?v=101";
 *   const oss = createOssWorkerPanel({ api, esc, showToast });
 *   oss.mount(document.getElementById("oss-worker-panel"));
 *
 * Smoked-glass styling uses the MFD tokens (--hub-glass, --hub-line, --hub-acc, --ink*,
 * --amber, --emerald, --crimson) with safe fallbacks, and is injected once as a <style>.
 * Zero external dependencies, no CDN, no inline event handlers.
 *
 * Nothing here posts to GitHub. Approve writes a 000_reply_* item to the paced queue through
 * POST /api/social/github/priority-replies/approve; the submitter ships it in its next pass.
 */

const R = "/api/social/github";
const STYLE_ID = "oss-worker-panel-style";
const DASH_RE = /[\u2013\u2014]/;
const AI_TAG_RE = new RegExp([
  "co-authored-by:\\s*[^\\n]*(claude|anthropic|copilot|chatgpt|openai|codex|cursor|grok|gemini|\\bgpt)",
  "generated\\s+(with|by|using)\\s+\\[?(claude|chatgpt|copilot|codex|cursor|grok|gemini|gpt[-\\w.]*|an?\\s+ai|ai)\\b",
  "\\bas an ai( language model| assistant)?\\b",
  "\\bi'?m an ai\\b",
  "\\bi am an ai\\b",
  "claude\\.(ai|com)/(code|claude-code)",
  "\\[(ai|bot)[- ]?(generated|draft|assisted)\\]",
  "\\b(drafted|written|generated) by (claude|chatgpt|copilot|codex|cursor|grok|gemini)\\b",
].join("|"), "i");
const ROBOT_RE = /\u{1F916}/u;
const SAFE_URL = /^https:\/\/github\.com\//;

const CSS = `
.oss-panel { --oss-acc: var(--hub-acc, 223, 185, 119); --oss-line: var(--hub-line, rgba(223, 185, 119, 0.14));
  --oss-glass: var(--hub-glass, rgba(33, 20, 29, 0.66)); display: flex; flex-direction: column; gap: 12px; }
.oss-card { border: 1px solid var(--oss-line); border-radius: 14px; background: var(--oss-glass); padding: 14px;
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); min-width: 0; }
.oss-head { display: flex; align-items: center; gap: 8px; margin: 0 0 10px; }
.oss-title { margin: 0; font: 600 15px/1.25 var(--font-sans, sans-serif); color: var(--ink, #F7F2EA); }
.oss-sub { font-size: 12px; color: var(--ink-muted, #95867C); }
.oss-head .oss-btn:last-child { margin-left: auto; }
.oss-pill { display: inline-flex; align-items: center; height: 20px; padding: 0 8px; border-radius: 999px;
  border: 1px solid var(--oss-line); font-size: 10.5px; color: var(--ink-secondary, #C5B7AB); white-space: nowrap; }
.oss-pill.is-amber { color: var(--amber, #F5B841); border-color: rgba(245, 184, 65, 0.35); background: var(--amber-tint, rgba(245, 184, 65, 0.14)); }
.oss-pill.is-emerald { color: var(--emerald, #4ADE80); border-color: rgba(74, 222, 128, 0.3); background: var(--emerald-tint, rgba(74, 222, 128, 0.12)); }
.oss-pill.is-cyan { color: #7dd3fc; border-color: rgba(125, 211, 252, 0.3); }
.oss-reply { border-top: 1px solid var(--hairline-soft, rgba(255, 245, 232, 0.075)); padding: 10px 0 2px; }
.oss-reply:first-of-type { border-top: 0; padding-top: 0; }
.oss-meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; color: var(--ink-secondary, #C5B7AB); }
.oss-meta a { color: var(--champagne, #DFB977); text-decoration: none; }
.oss-quote { margin: 8px 0; padding: 8px 10px; border-left: 2px solid rgba(var(--oss-acc), 0.4); border-radius: 0 8px 8px 0;
  background: var(--surface-subtle, rgba(255, 245, 232, 0.035)); font-size: 12.5px; line-height: 1.5;
  color: var(--ink-secondary, #C5B7AB); white-space: pre-wrap; max-height: 160px; overflow: auto; }
.oss-text { width: 100%; box-sizing: border-box; min-height: 96px; resize: vertical; border: 1px solid var(--oss-line);
  border-radius: 10px; background: rgba(0, 0, 0, 0.2); color: var(--ink, #F7F2EA); font: 400 13px/1.45 var(--font-sans, sans-serif); padding: 8px 11px; }
.oss-text:focus { outline: none; border-color: rgba(var(--oss-acc), 0.45); box-shadow: 0 0 0 3px rgba(var(--oss-acc), 0.08); }
.oss-lessons { display: flex; flex-direction: column; gap: 4px; margin: 8px 0; font-size: 12px; color: var(--ink-secondary, #C5B7AB); }
.oss-lessons label { display: flex; gap: 6px; align-items: flex-start; }
.oss-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.oss-btn { display: inline-flex; align-items: center; height: 28px; padding: 0 12px; border: 1px solid var(--oss-line);
  border-radius: 999px; background: rgba(255, 255, 255, 0.03); color: var(--ink-secondary, #C5B7AB);
  font: 500 12px/1 var(--font-sans, sans-serif); cursor: pointer; }
.oss-btn:hover { color: var(--ink, #F7F2EA); background: rgba(255, 255, 255, 0.06); }
.oss-btn:disabled { opacity: 0.55; cursor: default; }
.oss-btn:focus-visible { outline: 2px solid rgba(var(--oss-acc), 0.6); outline-offset: 1px; }
.oss-btn-primary { color: var(--ink, #F7F2EA); border-color: rgba(var(--oss-acc), 0.32); background: rgba(var(--oss-acc), 0.10); }
.oss-btn-ghost { background: transparent; border-color: transparent; }
.oss-err { font-size: 12px; color: var(--crimson, #FB7185); }
.oss-ok { font-size: 12px; color: var(--emerald, #4ADE80); }
.oss-metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; margin: 8px 0; }
.oss-metric { border: 1px solid var(--oss-line); border-radius: 10px; padding: 8px; }
.oss-metric b { display: block; font: 600 18px/1.1 var(--font-sans, sans-serif); color: var(--ink, #F7F2EA); }
.oss-metric span { font-size: 11px; color: var(--ink-muted, #95867C); }
.oss-metric.is-amber b { color: var(--amber, #F5B841); }
.oss-metric.is-emerald b { color: var(--emerald, #4ADE80); }
.oss-items { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; color: var(--ink-secondary, #C5B7AB); }
.oss-md { margin-top: 8px; max-height: 320px; overflow: auto; white-space: pre-wrap; font: 12px/1.5 var(--font-mono, monospace);
  color: var(--ink-secondary, #C5B7AB); background: rgba(0, 0, 0, 0.18); border-radius: 10px; padding: 10px; }
.oss-empty { padding: 16px 8px; text-align: center; font-size: 12.5px; color: var(--ink-muted, #95867C); }
.oss-hidden { display: none !important; }
`;

function defaultEsc(s) {
  return String(s === null || s === undefined ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

async function defaultApi(path, opts = {}) {
  const init = { method: opts.method || "GET", credentials: "same-origin", headers: { Accept: "application/json" } };
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, init);
  let data = {};
  try { data = await resp.json(); } catch (_) { data = {}; }
  return { ok: resp.ok, status: resp.status, data };
}

/** Client-side mirror of the server gate. The server stays authoritative. */
export function lintReply(text) {
  const t = String(text || "");
  const errs = [];
  if (!t.trim()) errs.push("Reply is empty.");
  if (DASH_RE.test(t)) errs.push("Replace em/en dashes with commas, colons, or hyphens.");
  if (AI_TAG_RE.test(t) || ROBOT_RE.test(t)) errs.push("Remove AI attribution tags.");
  return errs;
}

export function createOssWorkerPanel(ctx = {}) {
  const api = ctx.api || defaultApi;
  const esc = ctx.esc || defaultEsc;
  const toast = ctx.showToast || (() => {});
  const st = { replies: null, notify: null, brief: null, refresh: null, busy: {}, drafts: {}, picks: {}, msg: {},
    showMd: false, error: "" };
  let root = null;

  function injectStyle() {
    if (typeof document === "undefined" || document.getElementById(STYLE_ID)) return;
    const el = document.createElement("style");
    el.id = STYLE_ID;
    el.textContent = CSS;
    document.head.appendChild(el);
  }

  const safeUrl = (u) => (SAFE_URL.test(String(u || "")) ? String(u) : "");
  const fmtTime = (iso) => {
    if (!iso) return "not scheduled";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString("en-CA", { timeZone: "America/St_Johns", weekday: "short", hour: "2-digit", minute: "2-digit" }) + " NST";
  };

  async function load() {
    st.error = "";
    const [rp, br, rq] = await Promise.allSettled([
      api(`${R}/priority-replies`), api(`${R}/monday-brief`), api(`${R}/refresh-queue`),
    ]);
    const pick = (r) => (r.status === "fulfilled" && r.value && r.value.ok ? r.value.data : null);
    const rpd = pick(rp);
    st.replies = rpd ? rpd.replies || [] : null;
    st.notify = rpd ? rpd.notification || null : null;
    st.brief = pick(br);
    st.refresh = pick(rq);
    if (!rpd) st.error = "Priority Replies are unavailable (locked, or the worker is offline).";
    for (const r of st.replies || []) {
      if (st.drafts[r.id] === undefined) st.drafts[r.id] = r.draft_reply || "";
      if (!st.picks[r.id]) st.picks[r.id] = new Set();
    }
    render();
  }

  function replyHtml(r) {
    const id = esc(r.id);
    const draft = st.drafts[r.id] || "";
    const errs = lintReply(draft);
    const busy = !!st.busy[r.id];
    const url = safeUrl(r.url);
    const lessons = (r.lessons || []).map((l) => `
      <label><input type="checkbox" data-oss-lesson="${id}" value="${esc(l.id)}" ${st.picks[r.id] && st.picks[r.id].has(l.id) ? "checked" : ""}>
      <span><b>${esc(l.category || "lesson")}</b>: ${esc(l.rule || "")}</span></label>`).join("");
    const msg = st.msg[r.id];
    return `<div class="oss-reply" data-oss-reply="${id}">
      <div class="oss-meta">
        <span class="oss-pill ${r.maintainer ? "is-amber" : ""}">${r.maintainer ? "Maintainer" : "Community"}</span>
        <span class="oss-pill">${esc(r.source === "review" ? "Review" : "Reply")}</span>
        <b>${esc(r.author)}</b> on ${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(r.repo)}#${esc(r.number)}</a>` : `${esc(r.repo)}#${esc(r.number)}`}
        ${r.path ? `<span class="oss-sub">${esc(r.path)}${r.line ? `:${esc(r.line)}` : ""}</span>` : ""}
      </div>
      ${r.thread_title ? `<div class="oss-sub">${esc(r.thread_title)}</div>` : ""}
      <div class="oss-quote">${esc(r.body || r.excerpt || "")}</div>
      <textarea class="oss-text" data-oss-draft="${id}" aria-label="Reply to ${esc(r.author)}" placeholder="Write your reply. Plain engineering voice.">${esc(draft)}</textarea>
      ${lessons ? `<div class="oss-lessons"><span class="oss-sub">Save maintainer lessons</span>${lessons}</div>` : ""}
      <div class="oss-row">
        <button type="button" class="oss-btn oss-btn-primary" data-oss-approve="${id}" ${busy || errs.length ? "disabled" : ""}>Approve</button>
        <button type="button" class="oss-btn" data-oss-edit="${id}" ${busy ? "disabled" : ""}>Edit</button>
        <button type="button" class="oss-btn oss-btn-ghost" data-oss-dismiss="${id}" ${busy ? "disabled" : ""}>Dismiss</button>
        <span class="oss-err" data-oss-lint="${id}">${esc(draft ? errs.join(" ") : "")}</span>
        ${msg ? `<span class="${msg.ok ? "oss-ok" : "oss-err"}">${esc(msg.text)}</span>` : ""}
      </div>
    </div>`;
  }

  function repliesCard() {
    const rows = st.replies;
    const n = rows ? rows.length : 0;
    const nt = st.notify || {};
    const body = rows === null
      ? `<div class="oss-empty">${esc(st.error || "Loading Priority Replies")}</div>`
      : (n ? rows.map(replyHtml).join("") : `<div class="oss-empty">No maintainer replies waiting.</div>`);
    return `<section class="oss-card" aria-label="Priority Replies">
      <div class="oss-head">
        <h3 class="oss-title">Priority Replies</h3>
        <span class="oss-pill ${n ? "is-amber" : "is-emerald"}">${n ? `${n} waiting` : "Clear"}</span>
        <span class="oss-sub">Next notify: ${esc(fmtTime(nt.next_fire_at))}</span>
        <button type="button" class="oss-btn oss-btn-ghost" data-oss-refresh="1">Refresh</button>
      </div>
      ${body}
      <div class="oss-sub" style="margin-top:8px">Approve queues a 000_reply item ahead of new PRs. Nothing is posted from this card.</div>
    </section>`;
  }

  function briefCard() {
    const b = st.brief;
    if (!b) return `<section class="oss-card" aria-label="Monday Brief"><div class="oss-head"><h3 class="oss-title">Monday Engineering Brief</h3></div><div class="oss-empty">Brief unavailable.</div></section>`;
    if (!b.available) return `<section class="oss-card" aria-label="Monday Brief"><div class="oss-head"><h3 class="oss-title">Monday Engineering Brief</h3></div><div class="oss-empty">${esc(b.message || "No brief yet.")}</div></section>`;
    const card = b.card || {};
    const metrics = (card.metrics || []).slice(0, 6).map((m) => `<div class="oss-metric is-${esc(m.tone || "cyan")}"><b>${esc(m.value)}</b><span>${esc(m.label)}</span></div>`).join("");
    const items = (card.items || []).slice(0, 6).map((i) => `<li><span class="oss-pill">${esc(i.badge || "")}</span> <b>${esc(i.label)}</b> ${esc(i.detail || "")}</li>`).join("");
    return `<section class="oss-card" aria-label="Monday Brief">
      <div class="oss-head">
        <h3 class="oss-title">${esc(card.title || "Monday Engineering Brief")}</h3>
        <span class="oss-sub">${esc(b.date || "")}</span>
        <button type="button" class="oss-btn oss-btn-ghost" data-oss-md="1">${st.showMd ? "Hide Markdown" : "Show Markdown"}</button>
      </div>
      ${card.summary ? `<div class="oss-sub">${esc(card.summary)}</div>` : ""}
      ${metrics ? `<div class="oss-metrics">${metrics}</div>` : ""}
      ${items ? `<ul class="oss-items">${items}</ul>` : ""}
      <pre class="oss-md ${st.showMd ? "" : "oss-hidden"}">${esc(b.markdown || "")}</pre>
    </section>`;
  }

  function refreshCard() {
    const q = st.refresh;
    if (!q) return "";
    const items = (q.items || []).slice(0, 8).map((i) => `<li><span class="oss-pill ${i.category === "already_upstream" ? "is-cyan" : "is-amber"}">${esc(i.category)}</span> <b>${esc(i.repo)}</b> ${esc(i.advice)}</li>`).join("");
    return `<section class="oss-card" aria-label="Refresh Queue">
      <div class="oss-head">
        <h3 class="oss-title">Refresh Queue</h3>
        <span class="oss-pill ${q.count ? "is-amber" : "is-emerald"}">${esc(q.needs_refresh)} refresh / ${esc(q.stale)} stale</span>
      </div>
      ${items ? `<ul class="oss-items">${items}</ul>` : `<div class="oss-empty">Nothing held.</div>`}
    </section>`;
  }

  function render() {
    if (!root) return;
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.ossDraft : null;
    root.innerHTML = `<div class="oss-panel">${repliesCard()}${briefCard()}${refreshCard()}</div>`;
    if (focused) {
      const ta = root.querySelector(`[data-oss-draft="${focused.replace(/[^A-Za-z0-9_.-]/g, "")}"]`);
      if (ta) { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }
    }
  }

  async function approve(id) {
    const text = st.drafts[id] || "";
    const errs = lintReply(text);
    if (errs.length) { st.msg[id] = { ok: false, text: errs.join(" ") }; render(); return; }
    const picks = Array.from(st.picks[id] || []);
    st.busy[id] = true; st.msg[id] = null; render();
    try {
      const { ok, data } = await api(`${R}/priority-replies/approve`, { method: "POST", body: { id, body: text, lessons: picks } });
      if (ok && data && data.ok) {
        toast(`Queued ${data.queue_name || "reply"}`);
        delete st.drafts[id];
        await load();
        return;
      }
      st.msg[id] = { ok: false, text: (data && (data.message || data.error)) || "Approve failed. Nothing was queued." };
    } catch (_) {
      st.msg[id] = { ok: false, text: "Approve failed. Nothing was queued." };
    } finally {
      st.busy[id] = false;
    }
    render();
  }

  async function dismiss(id) {
    if (typeof window !== "undefined" && window.confirm && !window.confirm("Dismiss this reply? It will not be queued.")) return;
    st.busy[id] = true; render();
    try {
      const { ok, data } = await api(`${R}/priority-replies/dismiss`, { method: "POST", body: { id, reason: "dismissed in MFD" } });
      if (ok && data && data.ok) { toast("Reply dismissed"); await load(); return; }
      st.msg[id] = { ok: false, text: (data && (data.message || data.error)) || "Dismiss failed." };
    } catch (_) {
      st.msg[id] = { ok: false, text: "Dismiss failed." };
    } finally {
      st.busy[id] = false;
    }
    render();
  }

  function onClick(ev) {
    const t = ev.target.closest("button");
    if (!t || !root.contains(t)) return;
    if (t.dataset.ossApprove) approve(t.dataset.ossApprove);
    else if (t.dataset.ossDismiss) dismiss(t.dataset.ossDismiss);
    else if (t.dataset.ossEdit) {
      const ta = root.querySelector(`[data-oss-draft="${t.dataset.ossEdit.replace(/[^A-Za-z0-9_.-]/g, "")}"]`);
      if (ta) ta.focus();
    } else if (t.dataset.ossRefresh) load();
    else if (t.dataset.ossMd) { st.showMd = !st.showMd; render(); }
  }

  function onInput(ev) {
    const t = ev.target;
    if (t.dataset && t.dataset.ossDraft) {
      const id = t.dataset.ossDraft;
      st.drafts[id] = t.value;
      const errs = lintReply(t.value);
      const lint = root.querySelector(`[data-oss-lint="${id.replace(/[^A-Za-z0-9_.-]/g, "")}"]`);
      if (lint) lint.textContent = errs.join(" ");
      const btn = root.querySelector(`[data-oss-approve="${id.replace(/[^A-Za-z0-9_.-]/g, "")}"]`);
      if (btn) btn.disabled = errs.length > 0 || !!st.busy[id];
    } else if (t.dataset && t.dataset.ossLesson) {
      const set = st.picks[t.dataset.ossLesson] || (st.picks[t.dataset.ossLesson] = new Set());
      if (t.checked) set.add(t.value); else set.delete(t.value);
    }
  }

  function mount(el) {
    if (!el) return;
    injectStyle();
    root = el;
    root.addEventListener("click", onClick);
    root.addEventListener("input", onInput);
    root.addEventListener("change", onInput);
    render();
    load();
  }

  function unmount() {
    if (!root) return;
    root.removeEventListener("click", onClick);
    root.removeEventListener("input", onInput);
    root.removeEventListener("change", onInput);
    root = null;
  }

  return { mount, unmount, load, render, state: st };
}
