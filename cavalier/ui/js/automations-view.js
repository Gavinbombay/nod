/* Cavalier Automations & Cases workbench (v62)
 * Living dossiers, quiet heartbeat runbooks, and replay-gated learned rules.
 * Every write is human-gated: Stage computes a byte-bound SHA-256 approval digest and
 * Approve only marks APPROVED_STAGED (dispatch_live=false). Nothing is posted from here.
 */

const KPI_DEFS = [
  { key: "active_runbooks", label: "Active Runbooks", view: "runbooks", tone: "cyan" },
  { key: "open_dossiers", label: "Open Dossiers", view: "dossiers", tone: "amber" },
  { key: "staged_auto_replies", label: "Staged Auto-Replies", view: "dossiers", filter: "STAGED", tone: "violet" },
  { key: "quiet_no_reply_filtered", label: "Quiet NO_REPLY Filtered", view: "runbooks", tone: "emerald" },
];

const VIEWS = [
  { id: "dossiers", label: "Living Dossiers & Auto-Replies", shortLabel: "Dossiers" },
  { id: "runbooks", label: "Heartbeat Runbooks", shortLabel: "Runbooks" },
  { id: "rules", label: "Learned Rules & Replay Gate", shortLabel: "Rules" },
];

const VERDICT_LABEL = {
  REPLY_WITH_RECEIPTS: "Reply with receipts",
  ASK_CLARIFYING_QUESTION: "Ask clarifying question",
  NO_REPLY_STAY_SILENT: "No reply, stay silent",
};

export function esc(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const SAFE_TARGET_RE = /^https:\/\/(?:www\.)?(?:github\.com|x\.com|twitter\.com)\/[A-Za-z0-9_./-]+$/;

export function safeHttpsUrl(raw) {
  const s = String(raw || "").trim();
  if (!s || !SAFE_TARGET_RE.test(s)) return "";
  try {
    const u = new URL(s);
    if (u.protocol !== "https:" || u.username || u.password || u.port) return "";
    return u.href;
  } catch {
    return "";
  }
}

export function parseMaybe(v, fallback = null) {
  if (v === null || v === undefined || v === "") return fallback;
  if (typeof v === "object") return v;
  try { return JSON.parse(String(v)); } catch { return fallback; }
}

export async function mcFetch(path, opts = {}) {
  const init = { method: opts.method || "GET", credentials: "same-origin", headers: { Accept: "application/json" } };
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  let resp;
  try {
    resp = await fetch(path, init);
  } catch {
    return { ok: false, status: 0, data: { error: "network_error", message: "Network error. Check the Cavalier console." } };
  }
  let data = {};
  try { data = await resp.json(); } catch { data = {}; }
  return { ok: resp.ok && data.ok !== false, status: resp.status, data: data || {} };
}

export function describeError(res, fallback = "Request failed.") {
  const d = (res && res.data) || {};
  const code = String(d.error || "");
  if (res && res.status === 423) return "HALT is active. Release HALT before staging, approving, or running pulses.";
  if (res && res.status === 401) return "Session locked. Unlock Cavalier with your PIN to continue.";
  if (res && res.status === 403) return "Operator authorization required for this action.";
  if (code === "stale_or_modified_approval") return "Approval digest is stale or the draft changed. Re-verify and stage again before approving.";
  if (code === "preflight_failed") return "Preflight blocked this draft. Fix the failing checks and stage again.";
  if (code === "replay_required") return "Run a Replay Backtest before activating this rule.";
  if (res && res.status === 409) return d.message || "Conflict: the case changed. Refresh and try again.";
  if (res && res.status === 400) return d.message || "Invalid request. Only github.com and x.com target URLs are allowed.";
  if (res && res.status === 0) return d.message || "Network error.";
  return d.message || fallback;
}

function caseOf(data) {
  if (!data) return null;
  const c = data.case || data.item || (data.id || data.case_id ? data : null);
  if (!c) return null;
  return normalizeCase(c);
}

export function normalizeCase(c) {
  if (!c) return null;
  return {
    ...c,
    id: String(c.id || c.case_id || ""),
    challenge: parseMaybe(c.challenge ?? c.challenge_json, null),
    council: parseMaybe(c.council ?? c.council_json, null),
    tool_trace: parseMaybe(c.tool_trace ?? c.tool_trace_json, []) || [],
    pr_checklist: parseMaybe(c.pr_checklist ?? c.pr_checklist_json, null),
    preflight: parseMaybe(c.preflight ?? c.preflight_json, null),
    evidence_diff: parseMaybe(c.evidence_diff ?? c.evidence_diff_json, null),
    budget: parseMaybe(c.budget ?? c.budget_json, null),
  };
}

function relTime(iso) {
  const t = Date.parse(String(iso || ""));
  if (!Number.isFinite(t)) return "";
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 60) return `${Math.max(0, s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

function statusTone(st) {
  const s = String(st || "").toUpperCase();
  if (s.includes("APPROVED")) return "emerald";
  if (s === "STAGED") return "violet";
  if (s === "NO_REPLY" || s === "SILENCED") return "muted";
  if (s === "ERROR" || s === "FAILED") return "red";
  return "amber";
}

export function verdictBadgeHtml(v) {
  const key = String(v || "").toUpperCase();
  if (!key) return "";
  const tone = key === "REPLY_WITH_RECEIPTS" ? "emerald" : key === "ASK_CLARIFYING_QUESTION" ? "cyan" : key === "NO_REPLY_STAY_SILENT" ? "muted" : "amber";
  return `<span class="mc-badge is-${tone} mono" title="${esc(key)}">${esc(VERDICT_LABEL[key] || key)}</span>`;
}

export function preflightStripHtml(pf) {
  const p = parseMaybe(pf, null);
  const checks = p ? (Array.isArray(p.checks) ? p.checks : (Array.isArray(p.leds) ? p.leds : [])) : [];
  if (!checks.length) return `<div class="mc-pf-strip is-empty mono">Preflight not run yet</div>`;
  const chips = checks.map((c) => {
    const st = String(c.status || (c.passed === false ? "FAIL" : "PASS")).toUpperCase();
    const tone = st === "FAIL" ? "red" : st === "WARN" ? "amber" : "emerald";
    return `<span class="mc-pf-chip is-${tone} mono" title="${esc(c.detail || st)}"><i aria-hidden="true"></i>${esc(c.label || c.id || "check")}</span>`;
  }).join("");
  const passed = p.passed !== undefined ? Boolean(p.passed) : (p.ok !== undefined ? Boolean(p.ok) : !checks.some((c) => String(c.status || "").toUpperCase() === "FAIL" || c.passed === false));
  return `<div class="mc-pf-strip"><span class="mc-badge is-${passed ? "emerald" : "red"} mono">${passed ? "Preflight pass" : "Preflight blocked"}</span>${chips}</div>`;
}

export function evidenceDiffHtml(diff) {
  const d = parseMaybe(diff, null);
  if (!d) return "";
  const nc = Number(d.new_comments || 0);
  const nm = Number(d.new_commits || 0);
  const parts = [];
  if (nc) parts.push(`${nc} new comment${nc === 1 ? "" : "s"}`);
  if (nm) parts.push(`${nm} new commit${nm === 1 ? "" : "s"}`);
  if (d.source_updated_at_changed) parts.push("target updated");
  if (d.already_answered) {
    return `<div class="mc-diff-banner is-warn" role="status"><strong>Already answered upstream.</strong> ${esc(parts.join(", ") || "A maintainer reply landed since this dossier was built.")} Consider staying silent.</div>`;
  }
  if (parts.length) {
    return `<div class="mc-diff-banner is-warn" role="status"><strong>Target changed since investigation:</strong> ${esc(parts.join(", "))}. Stage again before approving.</div>`;
  }
  return `<div class="mc-diff-banner is-ok" role="status">Evidence unchanged since last check${d.checked_at ? ` (${esc(relTime(d.checked_at))})` : ""}.</div>`;
}

export function toolTraceHtml(trace, open = false) {
  const rows = (Array.isArray(trace) ? trace : []).slice(0, 24);
  if (!rows.length) return "";
  const body = rows.map((t, i) => {
    const st = String(t.status || "ok").toLowerCase();
    const tone = st === "ok" || st === "done" || st === "success" ? "emerald" : st === "skipped" ? "muted" : "red";
    const ms = Number(t.ms ?? t.elapsed_ms);
    return `<li class="mc-trace-row">
      <span class="mc-trace-step mono">${esc(t.step ?? i + 1)}</span>
      <span class="mc-trace-tool mono">${esc(t.tool || "probe")}</span>
      <span class="mc-trace-target">${esc(t.target || "")}</span>
      <span class="mc-badge is-${tone} mono">${esc(st)}</span>
      <span class="mc-trace-ms mono">${Number.isFinite(ms) ? `${Math.round(ms)} ms` : ""}</span>
      ${t.summary ? `<span class="mc-trace-sum">${esc(t.summary)}</span>` : ""}
    </li>`;
  }).join("");
  return `<details class="mc-trace"${open ? " open" : ""}><summary class="mono">Tool provenance (${rows.length} step${rows.length === 1 ? "" : "s"})</summary><ol class="mc-trace-list">${body}</ol></details>`;
}

export function renderCaseSummaryHtml(c, opts = {}) {
  if (!c) return `<div class="mc-empty"><strong>No active dossier</strong><span>Paste a GitHub or X URL in Chat, or use /investigate.</span></div>`;
  const href = safeHttpsUrl(c.target_url);
  const target = c.repo ? `${c.repo}${c.number ? `#${c.number}` : ""}` : (c.target_url || "");
  const ch = c.challenge || {};
  return `<div class="mc-case-head">
      <div class="mc-case-id mono">${esc(c.id)}</div>
      <div class="mc-case-badges"><span class="mc-badge is-${statusTone(c.status)} mono">${esc(c.status || "OPEN")}</span>${verdictBadgeHtml(c.verdict)}</div>
    </div>
    <div class="mc-case-target">${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="mono">${esc(target)}</a>` : `<span class="mono">${esc(target)}</span>`}${c.target_kind ? ` <span class="mc-muted mono">${esc(c.target_kind)}</span>` : ""}</div>
    ${evidenceDiffHtml(c.evidence_diff)}
    ${ch.hidden_premise ? `<div class="mc-kv"><span class="mc-k mono">Hidden premise</span><span>${esc(ch.hidden_premise)}</span></div>` : ""}
    ${c.no_reply_reason ? `<div class="mc-kv"><span class="mc-k mono">Stay silent</span><span>${esc(c.no_reply_reason)}</span></div>` : ""}
    ${opts.compact && c.draft_text ? `<div class="mc-draft-preview">${esc(String(c.draft_text).slice(0, 420))}</div>` : ""}
    ${c.approval_digest ? `<div class="mc-digest mono" title="${esc(c.approval_digest)}"><span class="mc-k">SHA-256 approval digest</span><code>${esc(c.approval_digest)}</code></div>` : ""}`;
}

/* ------------------------------------------------------------------ */

const st = {
  root: null,
  view: "dossiers",
  caseFilter: "",
  overview: null,
  cases: [],
  selectedId: "",
  caseDetail: {},
  relatedByCase: {},
  simByRunbook: {},
  drafts: {},
  halted: false,
  loading: false,
  busy: "",
  flash: null,
  bound: false,
};

function flash(msg, tone = "info") {
  st.flash = { msg: String(msg || ""), tone };
  const el = st.root && st.root.querySelector("#mc-auto-flash");
  if (el) {
    el.className = `mc-auto-flash is-${tone}`;
    el.textContent = st.flash.msg;
    el.hidden = !st.flash.msg;
  }
}

function handleFail(res, fallback) {
  if (res && res.status === 423) st.halted = true;
  flash(describeError(res, fallback), "error");
  render();
}

export async function loadOverview() {
  st.loading = true;
  render();
  const res = await mcFetch("/api/automations/overview");
  st.loading = false;
  if (res.ok) {
    st.overview = res.data;
    st.halted = Boolean(res.data.halt_active);
    st.cases = (Array.isArray(res.data.cases) ? res.data.cases : []).map(normalizeCase).filter(Boolean);
    if (!st.selectedId && st.cases.length) st.selectedId = st.cases[0].id;
    const k = res.data.kpis || {};
    const cnt = Number(k.open_dossiers || 0) + Number(k.staged_auto_replies || 0);
    const railB = document.getElementById("badge-automations");
    if (railB) { railB.textContent = String(cnt); railB.classList.toggle("hidden", cnt <= 0); }
    const dockB = document.getElementById("holo-dock-auto-badge");
    if (dockB) { dockB.textContent = String(cnt); dockB.hidden = cnt <= 0; }
    try { window.dispatchEvent(new CustomEvent("cavalier:automations-updated", { detail: { overview: res.data } })); } catch {}
  } else {
    flash(describeError(res, "Automations overview unavailable."), "error");
  }
  render();
  if (st.selectedId) loadCase(st.selectedId);
}

async function loadCases() {
  const q = st.caseFilter ? `?status=${encodeURIComponent(st.caseFilter)}` : "";
  const res = await mcFetch(`/api/automations/cases${q}`);
  if (res.ok) {
    st.cases = (Array.isArray(res.data.cases) ? res.data.cases : []).map(normalizeCase).filter(Boolean);
    render();
  } else {
    handleFail(res, "Could not load cases.");
  }
}

const RELATED_REASON_LABELS = {
  explicit_case_citation: "Explicit case citation",
  shared_target_url: "Shared target URL",
  shared_repo_pr: "Shared repo / PR",
};

async function loadRelatedCases(id) {
  if (!id) return;
  const res = await mcFetch(`/api/automations/cases/${encodeURIComponent(id)}/related?limit=5`);
  if (res.ok && res.data) {
    st.relatedByCase[id] = Array.isArray(res.data.related) ? res.data.related : [];
    if (st.selectedId === id) render();
  }
}

export async function loadCase(id) {
  if (!id) return null;
  const res = await mcFetch(`/api/automations/cases/${encodeURIComponent(id)}`);
  if (res.ok) {
    const c = caseOf(res.data);
    if (c) {
      st.caseDetail[c.id] = c;
      if (st.drafts[c.id] === undefined) st.drafts[c.id] = String(c.draft_text || "");
      render();
      loadRelatedCases(c.id);
      return c;
    }
  } else {
    handleFail(res, "Could not load case.");
  }
  return null;
}

export async function investigateTarget(payload) {
  const res = await mcFetch("/api/automations/investigate", { method: "POST", body: payload });
  if (!res.ok) return { ok: false, error: describeError(res, "Investigation failed."), status: res.status };
  const c = caseOf(res.data);
  if (c) {
    st.caseDetail[c.id] = c;
    st.drafts[c.id] = String(c.draft_text || "");
    st.selectedId = c.id;
  }
  return { ok: true, case: c, caseId: c ? c.id : String(res.data.case_id || "") };
}

export async function reverifyCase(id) {
  const res = await mcFetch(`/api/automations/cases/${encodeURIComponent(id)}/reverify`, { method: "POST", body: {} });
  if (!res.ok) return { ok: false, error: describeError(res, "Re-verify failed."), status: res.status };
  const c = caseOf(res.data) || st.caseDetail[id] || null;
  if (c) {
    if (res.data.evidence_diff) c.evidence_diff = parseMaybe(res.data.evidence_diff, c.evidence_diff);
    st.caseDetail[c.id] = c;
  }
  return { ok: true, case: c };
}

export async function stageCase(id, draftText) {
  const body = draftText !== undefined ? { draft_text: draftText } : {};
  const res = await mcFetch(`/api/automations/cases/${encodeURIComponent(id)}/stage`, { method: "POST", body });
  if (!res.ok) return { ok: false, error: describeError(res, "Stage failed."), status: res.status, data: res.data };
  const c = caseOf(res.data) || st.caseDetail[id] || null;
  if (c) {
    if (res.data.approval_digest) c.approval_digest = res.data.approval_digest;
    if (res.data.preflight) c.preflight = parseMaybe(res.data.preflight, c.preflight);
    st.caseDetail[c.id] = c;
    st.drafts[c.id] = String(c.draft_text || draftText || "");
  }
  return { ok: true, case: c };
}

export async function distillRule(caseId) {
  const res = await mcFetch("/api/automations/rules/distill", { method: "POST", body: { case_id: caseId } });
  if (!res.ok) return { ok: false, error: describeError(res, "Distill failed."), status: res.status };
  return { ok: true, rule: res.data.rule || null };
}

export function openAutomations(caseId) {
  if (caseId) {
    st.selectedId = String(caseId);
    st.view = "dossiers";
  }
  const btn = document.getElementById("softkey-automations");
  if (btn) btn.click();
}

/* ------------------------------------------------------------------ */

function kpiHtml() {
  const k = (st.overview && st.overview.kpis) || {};
  return `<div class="mc-auto-kpis">${KPI_DEFS.map((d) => {
    const v = k[d.key];
    const active = st.view === d.view && (d.filter ? st.caseFilter === d.filter : !st.caseFilter || d.view !== "dossiers");
    return `<button type="button" class="mc-kpi-card${active ? " is-active" : ""}" data-act="kpi" data-view="${d.view}" data-filter="${esc(d.filter || "")}">
      <span class="mc-kpi-label">${esc(d.label)}</span>
      <span class="mc-kpi-num">${v === undefined || v === null ? "--" : esc(v)}</span>
      <span class="mc-kpi-bar is-${d.tone}"></span>
    </button>`;
  }).join("")}</div>`;
}

const CASE_FILTER_CHIPS = [
  { id: "", label: "All" },
  { id: "OPEN", label: "OPEN" },
  { id: "STAGED", label: "STAGED" },
  { id: "APPROVED", label: "APPROVED" },
];

function matchesCaseFilter(c, filter) {
  if (!filter) return true;
  const s = String((c && c.status) || "").toUpperCase();
  if (filter === "APPROVED") return s === "APPROVED" || s === "APPROVED_STAGED";
  return s === filter;
}

function caseListHtml() {
  const list = st.cases.filter((c) => matchesCaseFilter(c, st.caseFilter));
  if (!list.length) {
    const emptyLbl = st.caseFilter ? `No ${st.caseFilter.toLowerCase()} dossiers` : "No dossiers yet";
    return `<div class="mc-empty"><strong>${esc(emptyLbl)}</strong><span>Investigate a GitHub issue or PR URL above, or run a heartbeat pulse.</span></div>`;
  }
  return list.map((c) => {
    const target = c.repo ? `${c.repo}${c.number ? `#${c.number}` : ""}` : (c.target_url || c.target_kind || "");
    return `<button type="button" class="mc-case-item${c.id === st.selectedId ? " is-active" : ""}" data-act="select-case" data-id="${esc(c.id)}">
      <span class="mc-case-item-top"><span class="mono">${esc(c.id)}</span><span class="mc-badge is-${statusTone(c.status)} mono">${esc(c.status || "OPEN")}</span></span>
      <span class="mc-case-item-target">${esc(target)}</span>
      <span class="mc-case-item-meta mono">${esc(VERDICT_LABEL[String(c.verdict || "").toUpperCase()] || c.verdict || "")}${c.updated_at ? ` · ${esc(relTime(c.updated_at))}` : ""}</span>
    </button>`;
  }).join("");
}

function relatedCasesHtml(caseId) {
  const list = Array.isArray(st.relatedByCase[caseId]) ? st.relatedByCase[caseId] : [];
  if (!list.length) return "";
  const rows = list.slice(0, 5).map((item) => {
    const rid = String(item.case_id || "");
    const srcType = String(item.source_type || "case").toLowerCase() === "council" ? "council" : "case";
    const badgeLbl = srcType === "council" ? "COUNCIL" : "CASE";
    const reasonKey = String(item.reason || "");
    const reasonLbl = RELATED_REASON_LABELS[reasonKey] || reasonKey || "Linked evidence";
    const refTxt = item.matched_ref ? ` · ${item.matched_ref}` : "";
    const digTxt = item.digest_prefix ? ` · sha256:${item.digest_prefix}` : "";
    return `<div class="mc-related-row">
      <div class="mc-related-main">
        <div class="mc-related-top mono">
          <span class="ev-picker-badge ${srcType === "council" ? "is-council" : "is-case"}">${badgeLbl}</span>
          <span class="mc-related-id">${esc(rid)}</span>
          <span class="mc-related-meta">${esc(reasonLbl)}${esc(refTxt)}${esc(digTxt)}</span>
        </div>
        ${item.title ? `<div class="mc-related-title">${esc(item.title)}</div>` : ""}
        ${item.cited_passage ? `<div class="mc-related-passage">${esc(item.cited_passage)}</div>` : ""}
      </div>
      <div class="mc-related-btns">
        <button type="button" class="hw-btn hw-btn-sm mc-related-compare" data-act="compare-pair" data-left="${esc(caseId)}" data-right="${esc(rid)}">Compare</button>
        <button type="button" class="hw-btn hw-btn-sm mc-related-open" data-act="open-related" data-id="${esc(rid)}" data-src-type="${esc(srcType)}">Open</button>
      </div>
    </div>`;
  }).join("");
  return `<section class="mc-related-box" id="mc-related-cases" aria-label="Related Earlier Cases">
    <div class="mc-k mono">Related Earlier Cases (${list.length})</div>
    <div class="mc-related-list">${rows}</div>
  </section>`;
}

function comparePickerHtml(caseId) {
  const seen = new Set([caseId]);
  const opts = [];
  const rel = Array.isArray(st.relatedByCase[caseId]) ? st.relatedByCase[caseId] : [];
  rel.forEach((r) => {
    const rid = String(r && r.case_id || "");
    if (!rid || seen.has(rid)) return;
    seen.add(rid);
    opts.push({ id: rid, label: `${rid} (${r.source_type === "council" ? "Council" : "Related"})` });
  });
  (st.cases || []).forEach((other) => {
    const oid = String(other && other.id || "");
    if (!oid || seen.has(oid)) return;
    seen.add(oid);
    opts.push({ id: oid, label: `${oid} · ${String(other.title || other.repo || "Dossier").slice(0, 36)}` });
  });
  if (!opts.length) return "";
  return `<div class="mc-compare-picker">
    <label class="mc-k mono" for="mc-compare-target">Compare With</label>
    <div class="mc-compare-picker-row">
      <select id="mc-compare-target" class="mfd-input mono">${opts.map((o) => `<option value="${esc(o.id)}">${esc(o.label)}</option>`).join("")}</select>
      <button type="button" class="hw-btn hw-btn-sm" data-act="compare-selected" data-id="${esc(caseId)}">Compare</button>
    </div>
  </div>`;
}

function caseDetailHtml() {
  const base = st.cases.find((c) => c.id === st.selectedId) || null;
  const c = st.caseDetail[st.selectedId] || base;
  if (!c) return `<div class="mc-empty"><strong>Select a dossier</strong><span>Case evidence, the premise challenge, and the staged draft appear here.</span></div>`;
  const ch = c.challenge || {};
  const draft = st.drafts[c.id] !== undefined ? st.drafts[c.id] : String(c.draft_text || "");
  const edited = draft !== String(c.draft_text || "");
  const staged = String(c.status || "").toUpperCase() === "STAGED";
  const canApprove = staged && Boolean(c.approval_digest) && !edited && !st.halted;
  const counter = Array.isArray(ch.counterexamples) ? ch.counterexamples : [];
  const unknowns = Array.isArray(ch.unknowns) ? ch.unknowns : [];
  return `<div class="mc-case-detail">
    ${renderCaseSummaryHtml({ ...c, approval_digest: "" })}
    ${counter.length ? `<div class="mc-kv"><span class="mc-k mono">Counterexamples</span><ul class="mc-list">${counter.map((x) => `<li>${esc(typeof x === "string" ? x : (x.text || x.summary || ""))}</li>`).join("")}</ul></div>` : ""}
    ${unknowns.length ? `<div class="mc-kv"><span class="mc-k mono">Unknowns</span><ul class="mc-list">${unknowns.map((x) => `<li>${esc(typeof x === "string" ? x : (x.text || ""))}</li>`).join("")}</ul></div>` : ""}
    ${ch.authentic_addition ? `<div class="mc-addition"><span class="mc-k mono">Authentic addition</span><span>${esc(ch.authentic_addition)}</span></div>` : ""}
    <div id="mc-pr-checklist-mount" class="mc-pr-chk-mount" hidden></div>
    ${toolTraceHtml(c.tool_trace)}
    ${relatedCasesHtml(c.id)}
    <div class="mc-draft-block">
      <label class="mc-k mono" for="mc-case-draft">Draft reply (never auto-posts)</label>
      <textarea id="mc-case-draft" class="mfd-textarea mc-case-draft" rows="6" data-id="${esc(c.id)}" maxlength="4000">${esc(draft)}</textarea>
      <div class="mc-draft-meta mono"><span>${draft.length} chars</span>${edited ? `<span class="mc-warn-text">Edited after staging. Stage again to recompute the digest.</span>` : ""}</div>
      ${preflightStripHtml(c.preflight)}
      <div class="mc-digest mono"><span class="mc-k">SHA-256 approval digest</span><code>${c.approval_digest ? esc(c.approval_digest) : "Not staged yet"}</code></div>
    </div>
    ${comparePickerHtml(c.id)}
    <div class="mc-case-actions">
      <button type="button" class="hw-btn hw-btn-sm" data-act="reverify" data-id="${esc(c.id)}" ${st.busy ? "disabled" : ""}>Re-verify Evidence</button>
      <button type="button" class="hw-btn hw-btn-sm" data-act="cli-deep-dive" data-id="${esc(c.id)}" ${st.busy || st.halted ? "disabled" : ""}>Run CLI Deep Dive</button>
      <button type="button" class="hw-btn hw-btn-sm" data-act="blinded-council" data-id="${esc(c.id)}" ${st.busy || st.halted ? "disabled" : ""}>Blinded Council</button>
      <button type="button" class="hw-btn hw-btn-sm" data-act="export-brief-md" data-id="${esc(c.id)}" ${st.busy ? "disabled" : ""} title="Download scrubbed Markdown evidence brief (SHA-256 checksummed)">Export Brief .md</button>
      <button type="button" class="hw-btn hw-btn-sm" data-act="export-brief-sha" data-id="${esc(c.id)}" ${st.busy ? "disabled" : ""} title="Download companion SHA-256 checksum file for exact .md bytes">Download .sha256</button>
      <button type="button" class="hw-btn hw-btn-sm" data-act="distill" data-id="${esc(c.id)}" ${st.busy || st.halted ? "disabled" : ""}>Distill Rule</button>
      <button type="button" class="hw-btn hw-btn-sm" data-act="stage" data-id="${esc(c.id)}" ${st.busy || st.halted ? "disabled" : ""}>Stage Draft</button>
      <button type="button" class="hw-btn hw-btn-primary hw-btn-sm" data-act="approve" data-id="${esc(c.id)}" ${canApprove && !st.busy ? "" : "disabled"}>Approve Staged</button>
    </div>
    <div class="mc-note mono">Approve verifies HALT, PIN session, preflight, and the exact digest, then marks the case APPROVED_STAGED. Nothing is posted (dispatch_live=false).</div>
  </div>`;
}

function dossiersHtml() {
  return `<form class="mc-investigate" data-act="investigate-form">
      <input type="url" id="mc-investigate-url" class="mfd-input mono" placeholder="https://github.com/owner/repo/issues/123 or https://x.com/handle/status/123" autocomplete="off" inputmode="url">
      <button type="submit" class="hw-btn hw-btn-primary hw-btn-sm" ${st.halted || st.busy ? "disabled" : ""}>Investigate</button>
    </form>
    <div class="mc-auto-split">
      <div class="mc-case-list" aria-label="Dossiers">
        <div class="mc-list-head mono"><span>Dossiers</span>${st.caseFilter ? `<button type="button" class="mc-link-btn mono" data-act="clear-filter">Clear ${esc(st.caseFilter)} filter</button>` : ""}</div>
        <div id="mc-case-filter-chips" class="mc-case-chips" role="tablist" aria-label="Filter dossiers by status"></div>
        ${caseListHtml()}
      </div>
      <div class="mc-case-pane">${caseDetailHtml()}</div>
    </div>`;
}

function simOutcomeTone(out) {
  const s = String(out || "").toLowerCase();
  if (s === "quiet_no_reply") return "muted";
  if (s === "would_stage") return "cyan";
  if (s === "interrupted") return "amber";
  return "muted";
}

function simResultHtml(runbookId) {
  const sim = st.simByRunbook[runbookId];
  if (!sim) return "";
  const out = String(sim.outcome || "quiet_no_reply");
  const before = String(sim.digest_before || "");
  const after = String(sim.digest_after || "");
  const changed = Array.isArray(sim.changed_fields) ? sim.changed_fields : [];
  const trace = Array.isArray(sim.trace) ? sim.trace : [];
  const digestChanged = Boolean(before || after) && before !== after;
  return `<div class="mc-sim-box" data-sim-runbook="${esc(runbookId)}">
    <div class="mc-sim-head">
      <div class="mc-sim-badges mono">
        <span class="mc-badge is-${simOutcomeTone(out)}">${esc(out)}</span>
        ${sim.zero_writes !== false ? `<span class="mc-badge is-emerald">0 DB writes</span>` : ""}
        ${sim.elapsed_ms != null ? `<span class="mc-sim-ms">${esc(String(sim.elapsed_ms))}ms</span>` : ""}
      </div>
      <button type="button" class="mc-link-btn mono" data-act="dismiss-sim" data-id="${esc(runbookId)}">Dismiss</button>
    </div>
    <div class="mc-sim-digest mono">
      <span>Before: <code>${esc(before ? before.slice(0, 12) : "none")}</code></span>
      <span>After: <code>${esc(after ? after.slice(0, 12) : "none")}</code></span>
      ${digestChanged ? `<span class="mc-badge is-amber">digest changed</span>` : `<span class="mc-badge is-muted">digest unchanged</span>`}
    </div>
    ${changed.length ? `<div class="mc-sim-fields mono"><span class="mc-k">Changed</span>${changed.map((f) => `<span class="mc-sim-chip">${esc(String(f))}</span>`).join("")}</div>` : ""}
    ${trace.length ? `<ul class="mc-sim-trace mono">${trace.slice(0, 8).map((t) => `<li><strong>${esc(String(t.step || "step"))}</strong>${t.target ? ` · ${esc(String(t.target))}` : ""}${t.rule ? ` · rule:${esc(String(t.rule))}` : ""}${t.outcome ? ` · ${esc(String(t.outcome))}` : ""}${t.reason ? ` · ${esc(String(t.reason))}` : ""}</li>`).join("")}</ul>` : ""}
  </div>`;
}

function runbooksHtml() {
  const ov = st.overview || {};
  const runbooks = Array.isArray(ov.runbooks) ? ov.runbooks : [];
  const pulses = Array.isArray(ov.pulses) ? ov.pulses : [];
  const rbHtml = runbooks.length ? runbooks.map((r) => {
    const id = String(r.id || r.runbook_id || "");
    const on = Boolean(Number(r.enabled ?? r.active ?? 0)) || r.enabled === true;
    return `<div class="mc-rb-card">
      <div class="mc-rb-head"><span class="mc-rb-name">${esc(r.name || r.title || id)}</span><span class="mc-badge is-${on ? "emerald" : "muted"} mono">${on ? "Enabled" : "Paused"}</span></div>
      <div class="mc-rb-id mono">${esc(id)}</div>
      ${r.description ? `<div class="mc-rb-desc">${esc(r.description)}</div>` : ""}
      <div class="mc-rb-meta mono">${r.schedule || r.cadence ? `<span>${esc(r.schedule || r.cadence)}</span>` : ""}${r.last_pulse_at ? `<span>Last pulse ${esc(relTime(r.last_pulse_at))}</span>` : ""}</div>
      <div class="mc-rb-actions">
        <button type="button" class="hw-btn hw-btn-sm" data-act="schedule-preview" data-id="${esc(id)}" title="Read-only DST-aware next runs preview (0 DB writes)">Next Runs</button>
        <button type="button" class="hw-btn hw-btn-sm" data-act="simulate-runbook" data-id="${esc(id)}" ${st.busy ? "disabled" : ""} title="Zero-write dry-run simulation showing trace and approval digest diff">Simulate (Zero-Write)</button>
        <button type="button" class="hw-btn hw-btn-sm" data-act="toggle-runbook" data-id="${esc(id)}" data-on="${on ? "1" : "0"}" ${st.halted || st.busy ? "disabled" : ""}>${on ? "Pause" : "Enable"}</button>
        <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-act="pulse" data-id="${esc(id)}" ${st.halted || st.busy ? "disabled" : ""}>Run Pulse</button>
      </div>
      ${simResultHtml(id)}
    </div>`;
  }).join("") : `<div class="mc-empty"><strong>No runbooks</strong><span>Seeded heartbeat runbooks appear once the backend migration runs.</span></div>`;
  const logHtml = pulses.length ? `<div class="mc-table-wrap"><table class="mc-table">
      <thead><tr><th>When</th><th>Runbook</th><th>Outcome</th><th>Reason</th><th>Source</th><th>Case</th></tr></thead>
      <tbody>${pulses.slice(0, 60).map((p) => {
        const out = String(p.outcome || "").toUpperCase();
        const tone = out === "SURFACED" ? "amber" : out === "NO_REPLY" ? "muted" : "red";
        const href = safeHttpsUrl(p.source_url);
        return `<tr>
          <td class="mono" data-label="When">${esc(relTime(p.created_at) || p.created_at || "")}</td>
          <td class="mono" data-label="Runbook">${esc(p.runbook_id || "")}</td>
          <td data-label="Outcome"><span class="mc-badge is-${tone} mono">${esc(out || "?")}</span></td>
          <td data-label="Reason">${esc(p.reason || "")}</td>
          <td data-label="Source">${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="mono">Open</a>` : ""}</td>
          <td data-label="Case">${p.case_id ? `<button type="button" class="mc-link-btn mono" data-act="select-case" data-id="${esc(p.case_id)}">${esc(p.case_id)}</button>` : ""}</td>
        </tr>`;
      }).join("")}</tbody></table></div>`
    : `<div class="mc-empty"><strong>No pulses logged</strong><span>Run a pulse to scan read-only. Quiet NO_REPLY outcomes are logged with reasons.</span></div>`;
  return `<div class="mc-section-head"><h3 class="mc-h3">Heartbeat Runbooks</h3><div class="mc-section-btns"><button type="button" class="hw-btn hw-btn-sm" data-act="schedule-preview" data-id="" title="Read-only DST-aware schedule preview across runbooks (0 DB writes)">Next Runs</button><button type="button" class="hw-btn hw-btn-sm" data-act="pulse" data-id="" ${st.halted || st.busy ? "disabled" : ""}>Run All Pulses (dry run)</button></div></div>
    <div class="mc-sched-mount" id="mc-sched-preview-mount" aria-live="polite"></div>
    <div class="mc-rb-grid">${rbHtml}</div>
    <div class="mc-section-head"><h3 class="mc-h3">Pulse Log</h3><span class="mc-muted mono">${pulses.length} entries</span></div>
    ${logHtml}`;
}

function rulesHtml() {
  const rules = Array.isArray(st.overview && st.overview.rules) ? st.overview.rules : [];
  if (!rules.length) {
    return `<div class="mc-section-head"><h3 class="mc-h3">Learned Rules</h3></div><div class="mc-empty"><strong>No learned rules yet</strong><span>Distill a rule from a resolved dossier. Rules stay PROPOSED until a replay backtest runs.</span></div>`;
  }
  return `<div class="mc-section-head"><h3 class="mc-h3">Learned Rules</h3><span class="mc-muted mono">Promotion requires a deterministic replay backtest</span></div>
    <div class="mc-rule-list">${rules.map((r) => {
      const id = String(r.id || "");
      const status = String(r.status || "PROPOSED").toUpperCase();
      const rep = parseMaybe(r.replay_report ?? r.replay_report_json, null);
      const tone = status === "ACTIVE" ? "emerald" : status === "RETIRED" ? "muted" : "amber";
      return `<div class="mc-rule-card">
        <div class="mc-rb-head"><span class="mc-rb-name">${esc(r.title || id)}</span><span class="mc-badge is-${tone} mono">${esc(status)}</span></div>
        <div class="mc-rb-meta mono"><span>${esc(id)}</span>${r.scope ? `<span>${esc(r.scope)}</span>` : ""}${r.action_bias ? `<span>${esc(r.action_bias)}</span>` : ""}${r.source_case_id ? `<span>from ${esc(r.source_case_id)}</span>` : ""}</div>
        ${r.trigger_pattern ? `<div class="mc-kv"><span class="mc-k mono">Trigger</span><code class="mc-code">${esc(r.trigger_pattern)}</code></div>` : ""}
        ${r.rule_text ? `<div class="mc-rb-desc">${esc(r.rule_text)}</div>` : ""}
        ${rep ? `<div class="mc-replay mono">
            <span>Checked <b>${esc(rep.total_checked ?? 0)}</b></span>
            <span>Matched <b>${esc(rep.matched_count ?? 0)}</b></span>
            <span>Would silence <b>${esc(rep.would_silence ?? 0)}</b></span>
            <span>Would surface <b>${esc(rep.would_surface ?? 0)}</b></span>
            ${rep.ran_at ? `<span>${esc(relTime(rep.ran_at))}</span>` : ""}
          </div>` : `<div class="mc-replay is-empty mono">Replay not run yet</div>`}
        <div class="mc-rb-actions">
          <button type="button" class="hw-btn hw-btn-sm" data-act="replay" data-id="${esc(id)}" ${st.halted || st.busy ? "disabled" : ""}>Run Replay Backtest</button>
          <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-act="rule-status" data-id="${esc(id)}" data-status="ACTIVE" ${status === "ACTIVE" || !rep || st.halted || st.busy ? "disabled" : ""} title="${rep ? "Activate this rule" : "Run a replay backtest first"}">Approve Rule</button>
          <button type="button" class="hw-btn hw-btn-sm" data-act="rule-status" data-id="${esc(id)}" data-status="RETIRED" ${status === "RETIRED" || st.halted || st.busy ? "disabled" : ""}>Retire</button>
        </div>
      </div>`;
    }).join("")}</div>`;
}

function hydrateCaseFilterChipsDom() {
  if (!st.root || st.view !== "dossiers") return;
  const mount = st.root.querySelector("#mc-case-filter-chips");
  if (!mount) return;
  mount.textContent = "";
  const frag = document.createDocumentFragment();
  CASE_FILTER_CHIPS.forEach((chip) => {
    const cnt = st.cases.filter((c) => matchesCaseFilter(c, chip.id)).length;
    const active = String(st.caseFilter || "") === chip.id;
    const b = document.createElement("button");
    b.type = "button";
    b.className = `mc-case-chip mono${active ? " is-active" : ""}`;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(active));
    b.setAttribute("data-case-chip", chip.id);
    b.textContent = `${chip.label} (${cnt})`;
    b.addEventListener("click", () => {
      st.caseFilter = chip.id;
      render();
    });
    frag.appendChild(b);
  });
  mount.appendChild(frag);
}

function hydratePrChecklistDom() {
  if (!st.root || st.view !== "dossiers") return;
  const mount = st.root.querySelector("#mc-pr-checklist-mount");
  if (!mount) return;
  const c = st.caseDetail[st.selectedId] || st.cases.find((x) => x.id === st.selectedId);
  const chk = c && c.pr_checklist && typeof c.pr_checklist === "object" ? c.pr_checklist : null;
  const items = chk && Array.isArray(chk.items) ? chk.items : [];
  if (!chk || (!items.length && !chk.diff_truncated)) {
    mount.hidden = true;
    mount.textContent = "";
    return;
  }
  mount.hidden = false;
  mount.textContent = "";

  const sec = document.createElement("section");
  sec.className = "mc-pr-chk";
  sec.setAttribute("aria-label", "PR Review Checklist");

  const head = document.createElement("div");
  head.className = "mc-pr-chk-head";
  const title = document.createElement("span");
  title.className = "mc-k mono";
  title.textContent = "PR Review Checklist (Deterministic)";
  head.appendChild(title);

  const meta = document.createElement("div");
  meta.className = "mc-pr-chk-meta mono";
  if (chk.head_sha) {
    const sha = document.createElement("span");
    sha.className = "mc-badge is-cyan";
    sha.textContent = `head ${String(chk.head_sha).slice(0, 10)}`;
    meta.appendChild(sha);
  }
  if (chk.head_ref && chk.base_ref) {
    const br = document.createElement("span");
    br.className = "mc-pr-chk-branch";
    br.textContent = `${String(chk.head_ref)} -> ${String(chk.base_ref)}`;
    meta.appendChild(br);
  }
  if (chk.files_reviewed_count != null) {
    const fc = document.createElement("span");
    fc.className = "mc-pr-chk-branch";
    fc.textContent = `${Number(chk.files_reviewed_count)} files`;
    meta.appendChild(fc);
  }
  head.appendChild(meta);
  sec.appendChild(head);

  if (chk.diff_truncated) {
    const warn = document.createElement("div");
    warn.className = "mc-pr-chk-warn mono";
    warn.setAttribute("role", "alert");
    warn.textContent = String(chk.truncated_warning || "Truncated diff (>24 KiB): inspect remaining files manually.");
    sec.appendChild(warn);
  }

  if (items.length) {
    const list = document.createElement("div");
    list.className = "mc-pr-chk-list";
    items.forEach((it) => {
      if (!it || typeof it !== "object") return;
      const row = document.createElement("div");
      const sev = String(it.severity || "info").toLowerCase() === "warn" ? "warn" : "info";
      row.className = `mc-pr-chk-row is-${sev}`;

      const top = document.createElement("div");
      top.className = "mc-pr-chk-top";
      const cat = document.createElement("span");
      cat.className = `mc-badge is-${sev === "warn" ? "amber" : "cyan"} mono`;
      cat.textContent = String(it.category || "check").toUpperCase();
      const ttl = document.createElement("span");
      ttl.className = "mc-pr-chk-title";
      ttl.textContent = String(it.title || "");
      top.appendChild(cat);
      top.appendChild(ttl);
      row.appendChild(top);

      if (it.verify) {
        const ver = document.createElement("div");
        ver.className = "mc-pr-chk-verify";
        ver.textContent = String(it.verify);
        row.appendChild(ver);
      }

      const files = Array.isArray(it.files) ? it.files.filter(Boolean) : [];
      if (files.length) {
        const fw = document.createElement("div");
        fw.className = "mc-pr-chk-files mono";
        files.slice(0, 8).forEach((fp) => {
          const chip = document.createElement("code");
          chip.className = "mc-pr-file-chip";
          chip.textContent = String(fp);
          fw.appendChild(chip);
        });
        row.appendChild(fw);
      }
      list.appendChild(row);
    });
    sec.appendChild(list);
  }
  mount.appendChild(sec);
}

function render() {
  if (!st.root) return;
  const ta = st.root.querySelector("#mc-case-draft");
  const hadFocus = ta && document.activeElement === ta;
  const caret = hadFocus ? ta.selectionStart : 0;
  const body = st.view === "runbooks" ? runbooksHtml() : st.view === "rules" ? rulesHtml() : dossiersHtml();
  st.root.innerHTML = `<div class="mc-auto-head">
      <div>
        <h2 class="mc-h2">Automations &amp; Cases</h2>
        <p class="mc-sub">Quiet heartbeats, living dossiers, and replay-gated rules. Nothing posts without your approval.</p>
      </div>
      <div class="mc-auto-head-actions">
        ${st.halted ? `<span class="mc-badge is-red mono">HALT active: writes locked</span>` : ""}
        <button type="button" class="hw-btn hw-btn-sm${digestState.open ? " is-active" : ""}" data-act="readiness-digest" data-mc-digest-toggle="1" aria-expanded="${String(digestState.open)}">${digestState.loading ? "Checking..." : (digestState.open ? "Hide Digest" : "Readiness Digest")}</button>
        <button type="button" class="hw-btn hw-btn-sm" data-act="refresh" ${st.loading ? "disabled" : ""}>${st.loading ? "Loading..." : "Refresh"}</button>
      </div>
    </div>
    <div id="mc-auto-flash" class="mc-auto-flash is-${st.flash ? esc(st.flash.tone) : "info"}" role="status" ${st.flash && st.flash.msg ? "" : "hidden"}>${st.flash ? esc(st.flash.msg) : ""}</div>
    <div class="mc-ops-mob-lead" id="mc-ops-mob-lead" aria-label="Operations triage summary"></div>
    <div class="mc-digest-mount" id="mc-readiness-digest-mount" aria-live="polite"></div>
    ${kpiHtml()}
    <div class="mc-auto-tabs" role="tablist" aria-label="Automations views">${VIEWS.map((v) => `<button type="button" role="tab" class="mc-auto-tab${st.view === v.id ? " is-active" : ""}" aria-selected="${st.view === v.id}" data-act="view" data-view="${v.id}"><span class="mc-tab-long">${esc(v.label)}</span><span class="mc-tab-short">${esc(v.shortLabel)}</span></button>`).join("")}</div>
    <div class="mc-auto-body">${body}</div>`;
  hydrateCaseFilterChipsDom();
  hydratePrChecklistDom();
  hydrateOpsMobileLeadDom();
  hydrateReadinessDigestDom();
  hydrateSchedulePreviewDom();
  if (hadFocus) {
    const nta = st.root.querySelector("#mc-case-draft");
    if (nta) { nta.focus(); try { nta.setSelectionRange(caret, caret); } catch { return; } }
  }
}


const schedState = {
  seq: 0,
  open: false,
  loading: false,
  runbookId: "",
  data: null,
  error: "",
};

const auditState = {
  seq: 0,
  open: false,
  loading: false,
  runbookId: "",
  hours: 24,
  data: null,
  error: "",
};

const healthState = {
  seq: 0,
  open: false,
  loading: false,
  runbookId: "",
  hours: 24,
  data: null,
  error: "",
};

window.addEventListener("cavalier:locked", () => {
  schedState.seq += 1;
  schedState.open = false;
  schedState.loading = false;
  schedState.runbookId = "";
  schedState.data = null;
  schedState.error = "";

  auditState.seq += 1;
  auditState.open = false;
  auditState.loading = false;
  auditState.runbookId = "";
  auditState.data = null;
  auditState.error = "";

  healthState.seq += 1;
  healthState.open = false;
  healthState.loading = false;
  healthState.runbookId = "";
  healthState.data = null;
  healthState.error = "";

  digestState.seq += 1;
  digestState.open = false;
  digestState.loading = false;
  digestState.data = null;
  digestState.error = "";
  opsMobDiag.open = false;
});

const digestState = {
  seq: 0,
  open: false,
  loading: false,
  data: null,
  error: "",
};

const opsMobDiag = {
  open: false,
  tab: "digest",
};

function hydrateOpsMobileLeadDom() {
  if (!st.root) return;
  const host = st.root.querySelector("#mc-ops-mob-lead");
  if (!host) return;
  host.textContent = "";
  const ov = st.overview || {};
  const kpis = ov.kpis || {};
  const rbs = Array.isArray(ov.runbooks) ? ov.runbooks : [];
  const openDossiers = Number(kpis.open_dossiers || 0);
  const stagedReplies = Number(kpis.staged_auto_replies || 0);
  const pausedRbs = rbs.filter((r) => !(Boolean(Number(r.enabled ?? r.active ?? 0)) || r.enabled === true)).length;

  const top = document.createElement("div");
  top.className = "mc-ops-mob-top";

  const stats = document.createElement("div");
  stats.className = "mc-ops-mob-stats";
  const mkStat = (num, lbl) => {
    const sp = document.createElement("span");
    sp.className = "mc-ops-mob-stat";
    sp.textContent = `${num} ${lbl}`;
    return sp;
  };
  stats.appendChild(mkStat(openDossiers, openDossiers === 1 ? "open dossier" : "open dossiers"));
  stats.appendChild(mkStat(stagedReplies, stagedReplies === 1 ? "staged reply" : "staged replies"));
  stats.appendChild(mkStat(pausedRbs, pausedRbs === 1 ? "runbook paused" : "runbooks paused"));

  const diagBtn = document.createElement("button");
  diagBtn.type = "button";
  diagBtn.id = "btn-ops-mob-diag";
  diagBtn.className = `hw-btn hw-btn-sm mc-ops-mob-diag-btn${opsMobDiag.open ? " is-active" : ""}`;
  diagBtn.setAttribute("aria-expanded", String(opsMobDiag.open));
  diagBtn.textContent = opsMobDiag.open ? "Close Diagnostics" : "Diagnostics";
  diagBtn.addEventListener("click", () => {
    opsMobDiag.open = !opsMobDiag.open;
    if (opsMobDiag.open) {
      if (opsMobDiag.tab === "digest" && !digestState.open) loadReadinessDigest();
      else if (opsMobDiag.tab !== "digest") {
        st.view = "runbooks";
        render();
        loadSchedulePreview("");
        if (opsMobDiag.tab === "audit") loadScheduleAudit("");
        else if (opsMobDiag.tab === "health") loadRunbookHealth("");
        return;
      }
    }
    hydrateOpsMobileLeadDom();
  });

  top.appendChild(stats);
  top.appendChild(diagBtn);
  host.appendChild(top);

  if (opsMobDiag.open) {
    const seg = document.createElement("div");
    seg.className = "mc-ops-mob-seg";
    seg.setAttribute("role", "tablist");
    seg.setAttribute("aria-label", "Diagnostics sections");
    const tabs = [
      { id: "digest", label: "Digest" },
      { id: "next", label: "Next Runs" },
      { id: "audit", label: "Audit" },
      { id: "health", label: "Health" },
    ];
    tabs.forEach((t) => {
      const b = document.createElement("button");
      b.type = "button";
      b.role = "tab";
      b.className = `mc-ops-mob-seg-btn${opsMobDiag.tab === t.id ? " is-active" : ""}`;
      b.setAttribute("aria-selected", String(opsMobDiag.tab === t.id));
      b.setAttribute("data-ops-diag-tab", t.id);
      b.textContent = t.label;
      b.addEventListener("click", () => {
        opsMobDiag.tab = t.id;
        if (t.id === "digest") {
          schedState.open = false;
          auditState.open = false;
          healthState.open = false;
          loadReadinessDigest();
          hydrateSchedulePreviewDom();
        } else {
          digestState.open = false;
          hydrateReadinessDigestDom();
          st.view = "runbooks";
          render();
          loadSchedulePreview("");
          if (t.id === "audit") {
            healthState.open = false;
            loadScheduleAudit("");
          } else if (t.id === "health") {
            auditState.open = false;
            loadRunbookHealth("");
          } else {
            auditState.open = false;
            healthState.open = false;
          }
        }
        hydrateOpsMobileLeadDom();
      });
      seg.appendChild(b);
    });
    host.appendChild(seg);
  }
  st.root.classList.toggle("is-ops-mob-diag-open", opsMobDiag.open);
}

const HUMAN_REASON_LABELS = Object.freeze({
  ok: "Healthy",
  halt_active: "Paused (HALT active)",
  external_driver_stalled: "Automation runner paused",
  schedule_missed_or_duplicate: "Missed or repeated runs",
  missed_or_duplicate_runs: "Missed or repeated runs",
  duplicate_executions_detected: "Repeated runs detected",
  telemetry_stale_or_missing: "Waiting for GPU metrics",
  cache_stale: "Waiting for GPU metrics",
  unknown_state: "Status unavailable",
  unverified_schedule: "Status unavailable",
  invalid_schedule: "Status unavailable",
  invalid_cron: "Status unavailable",
  invalid_timezone: "Status unavailable",
  no_recorded_pulses: "No recent runs yet",
  disabled: "Paused",
});

function humanReasonLabel(raw) {
  const key = String(raw || "unknown_state").trim().toLowerCase();
  if (Object.prototype.hasOwnProperty.call(HUMAN_REASON_LABELS, key)) {
    return HUMAN_REASON_LABELS[key];
  }
  const clean = key.replace(/_/g, " ").trim();
  return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : "Status unavailable";
}

function humanOutcomeLabel(raw) {
  const key = String(raw || "").trim().toUpperCase();
  if (key === "SURFACED") return "Sent to queue";
  if (key === "NO_REPLY") return "Quiet (no reply)";
  if (key === "ERROR") return "Failed";
  return humanReasonLabel(key);
}

function digestStatusMeta(raw) {
  const k = String(raw || "unknown").toLowerCase();
  if (k === "ok") return { key: "ok", label: "OK", tone: "emerald" };
  if (k === "warn") return { key: "warn", label: "WARN", tone: "amber" };
  if (k === "degraded") return { key: "degraded", label: "DEGRADED", tone: "amber" };
  if (k === "blocked") return { key: "blocked", label: "BLOCKED", tone: "red" };
  return { key: "unknown", label: "UNKNOWN", tone: "muted" };
}

async function loadReadinessDigest() {
  const mySeq = (digestState.seq += 1);
  digestState.open = true;
  digestState.loading = true;
  digestState.error = "";
  hydrateReadinessDigestDom();

  try {
    const res = await mcFetch("/api/brief/readiness-digest");
    if (mySeq !== digestState.seq) return;
    digestState.loading = false;
    if (!res || !res.ok || !res.data) {
      digestState.data = null;
      digestState.error = res && res.status === 401
        ? "Operator unlock required for readiness digest."
        : ((res && res.data && (res.data.message || res.data.error)) || "Readiness digest unavailable.");
      hydrateReadinessDigestDom();
      return;
    }
    digestState.data = res.data;
    hydrateReadinessDigestDom();
  } catch {
    if (mySeq !== digestState.seq) return;
    digestState.loading = false;
    digestState.data = null;
    digestState.error = "Readiness digest request failed.";
    hydrateReadinessDigestDom();
  }
}

function hydrateReadinessDigestDom() {
  if (!st.root) return;
  const toggleBtn = st.root.querySelector("[data-mc-digest-toggle]");
  if (toggleBtn) {
    toggleBtn.classList.toggle("is-active", digestState.open);
    toggleBtn.setAttribute("aria-expanded", String(digestState.open));
    toggleBtn.textContent = digestState.loading ? "Checking..." : (digestState.open ? "Hide Digest" : "Readiness Digest");
  }
  const mount = st.root.querySelector("#mc-readiness-digest-mount");
  if (!mount) return;
  mount.textContent = "";
  if (!digestState.open) {
    mount.hidden = true;
    return;
  }
  mount.hidden = false;

  const card = document.createElement("div");
  card.className = "mc-digest-card";
  card.setAttribute("role", "region");
  card.setAttribute("aria-label", "Readiness digest");
  card.setAttribute("data-mc-readiness-digest", "1");

  const d = digestState.data && typeof digestState.data === "object" ? digestState.data : null;

  const head = document.createElement("div");
  head.className = "mc-sched-head";
  const left = document.createElement("div");
  left.className = "mc-sched-title-wrap";
  const ttl = document.createElement("span");
  ttl.className = "mc-sched-title mono";
  ttl.textContent = "Readiness Digest";
  left.appendChild(ttl);

  if (d) {
    const meta = digestStatusMeta(d.status);
    const stEl = document.createElement("span");
    stEl.className = `mc-badge is-${meta.tone} mono`;
    stEl.setAttribute("data-mc-digest-status", meta.key);
    stEl.textContent = meta.label;
    left.appendChild(stEl);
  }
  if (d && d.halt_active === true) {
    const hEl = document.createElement("span");
    hEl.className = "mc-badge is-red mono";
    hEl.setAttribute("data-mc-digest-halt", "1");
    hEl.textContent = "HALT active";
    left.appendChild(hEl);
  }
  const ro = document.createElement("span");
  ro.className = "mc-muted mono";
  ro.textContent = "Live schedule";
  left.appendChild(ro);

  const btns = document.createElement("div");
  btns.className = "mc-sched-btns";
  const refBtn = document.createElement("button");
  refBtn.type = "button";
  refBtn.className = "hw-btn hw-btn-sm";
  refBtn.setAttribute("data-mc-digest-refresh", "1");
  refBtn.disabled = digestState.loading;
  refBtn.textContent = digestState.loading ? "Checking..." : "Refresh";
  refBtn.addEventListener("click", () => loadReadinessDigest());

  const clsBtn = document.createElement("button");
  clsBtn.type = "button";
  clsBtn.className = "hw-btn hw-btn-sm";
  clsBtn.setAttribute("data-mc-digest-close", "1");
  clsBtn.textContent = "Close";
  clsBtn.addEventListener("click", () => {
    digestState.seq += 1;
    digestState.open = false;
    digestState.loading = false;
    hydrateReadinessDigestDom();
  });
  btns.appendChild(refBtn);
  btns.appendChild(clsBtn);
  head.appendChild(left);
  head.appendChild(btns);
  card.appendChild(head);

  if (digestState.error) {
    const err = document.createElement("div");
    err.className = "mc-sched-note is-error mono";
    err.setAttribute("role", "alert");
    err.textContent = digestState.error;
    card.appendChild(err);
    mount.appendChild(card);
    return;
  }

  if (!d) {
    const ld = document.createElement("div");
    ld.className = "mc-sched-note mono";
    ld.textContent = "Synthesizing read-only readiness across 4 inspectors...";
    card.appendChild(ld);
    mount.appendChild(card);
    return;
  }

  const reasons = Array.isArray(d.reason_codes) ? d.reason_codes.filter(Boolean) : [];
  if (reasons.length) {
    const rRow = document.createElement("div");
    rRow.className = "mc-digest-reasons mono";
    rRow.setAttribute("data-mc-digest-reasons", "1");
    reasons.forEach((rc) => {
      const chip = document.createElement("span");
      const s = String(rc);
      chip.className = `mc-badge is-${s === "ok" ? "emerald" : s === "halt_active" ? "red" : "amber"} mono`;
      chip.textContent = humanReasonLabel(s);
      rRow.appendChild(chip);
    });
    card.appendChild(rRow);
  }

  const insps = d.inspectors && typeof d.inspectors === "object" ? d.inspectors : {};
  const specs = [
    { key: "fleet_runway", label: "Fleet" },
    { key: "schedule_audit", label: "Schedule" },
    { key: "runbook_health", label: "Runbooks" },
    { key: "receipts_audit", label: "Receipts" },
  ];

  const grid = document.createElement("div");
  grid.className = "mc-digest-pills";
  specs.forEach((sp) => {
    const item = insps[sp.key] && typeof insps[sp.key] === "object" ? insps[sp.key] : {};
    const meta = digestStatusMeta(item.status);
    const cell = document.createElement("div");
    cell.className = `mc-digest-pill is-${meta.key}`;
    cell.setAttribute("data-mc-digest-insp", sp.key);

    const top = document.createElement("div");
    top.className = "mc-digest-pill-top";
    const nm = document.createElement("span");
    nm.className = "mc-digest-pill-name mono";
    nm.textContent = sp.label;
    const bdg = document.createElement("span");
    bdg.className = `mc-badge is-${meta.tone} mono`;
    bdg.setAttribute("data-mc-digest-insp-status", meta.key);
    bdg.textContent = meta.label;
    top.appendChild(nm);
    top.appendChild(bdg);
    cell.appendChild(top);

    const rc = document.createElement("div");
    rc.className = "mc-digest-pill-reason mono";
    rc.textContent = humanReasonLabel(item.reason_code || "unknown_state");
    cell.appendChild(rc);
    grid.appendChild(cell);
  });
  card.appendChild(grid);
  mount.appendChild(card);
}

function formatAwakeAge(secs) {
  if (secs == null || !Number.isFinite(Number(secs))) return "";
  const s = Math.max(0, Math.round(Number(secs)));
  if (s < 60) return `${s}s awake`;
  if (s < 3600) return `${Math.floor(s / 60)}m awake`;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return m > 0 ? `${h}h ${m}m awake` : `${h}h awake`;
}

function healthStatusMeta(raw) {
  const stKey = String(raw || "unknown").toLowerCase();
  if (stKey === "healthy" || stKey === "ok") return { key: "ok", label: "OK", tone: "emerald" };
  if (stKey === "stalled") return { key: "stalled", label: "STALLED", tone: "red" };
  if (stKey === "degraded") return { key: "degraded", label: "DEGRADED", tone: "amber" };
  if (stKey === "halted") return { key: "halted", label: "HALTED", tone: "red" };
  if (stKey === "disabled") return { key: "disabled", label: "DISABLED", tone: "muted" };
  if (stKey === "no_history") return { key: "no_history", label: "NO HISTORY", tone: "muted" };
  return { key: "unknown", label: "UNKNOWN", tone: "amber" };
}

async function loadRunbookHealth(runbookId = "") {
  const mySeq = (healthState.seq += 1);
  healthState.open = true;
  healthState.loading = true;
  healthState.runbookId = String(runbookId || "");
  healthState.error = "";
  hydrateSchedulePreviewDom();

  const qs = healthState.runbookId
    ? `?hours=${healthState.hours}&runbook_id=${encodeURIComponent(healthState.runbookId)}`
    : `?hours=${healthState.hours}`;
  try {
    const res = await mcFetch(`/api/automations/runbook-health${qs}`);
    if (mySeq !== healthState.seq) return;
    healthState.loading = false;
    if (!res || !res.ok || !res.data) {
      healthState.error = res && res.status === 401
        ? "Operator unlock required for runbook health."
        : ((res && res.data && (res.data.message || res.data.error)) || "Runbook health unavailable.");
      hydrateSchedulePreviewDom();
      return;
    }
    healthState.data = res.data;
    hydrateSchedulePreviewDom();
  } catch {
    if (mySeq !== healthState.seq) return;
    healthState.loading = false;
    healthState.error = "Runbook health request failed.";
    hydrateSchedulePreviewDom();
  }
}

function buildRunbookHealthNode() {
  const wrap = document.createElement("div");
  wrap.className = "mc-sched-health";
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Runbook health summary");
  wrap.setAttribute("data-mc-sched-health", "1");

  const hd = healthState.data && typeof healthState.data === "object" ? healthState.data : null;
  const tzName = hd && hd.tz_name ? String(hd.tz_name) : "America/St_Johns";
  const hrs = hd && Number.isFinite(Number(hd.hours)) ? Number(hd.hours) : healthState.hours;

  const hHead = document.createElement("div");
  hHead.className = "mc-sched-audit-head";
  const hLeft = document.createElement("div");
  hLeft.className = "mc-sched-title-wrap";
  const hTitle = document.createElement("span");
  hTitle.className = "mc-sched-audit-title mono";
  hTitle.textContent = healthState.runbookId
    ? `Runbook Health (${hrs}h, ${healthState.runbookId}, ${tzName})`
    : `Runbook Health (${hrs}h, ${tzName})`;
  hLeft.appendChild(hTitle);

  if (hd) {
    const meta = healthStatusMeta(hd.status);
    const stBadge = document.createElement("span");
    stBadge.className = `mc-badge is-${meta.tone} mono`;
    stBadge.setAttribute("data-mc-health-status", meta.key);
    stBadge.textContent = meta.label;
    hLeft.appendChild(stBadge);
  }
  if (hd && hd.halt_active === true) {
    const hBadge = document.createElement("span");
    hBadge.className = "mc-badge is-red mono";
    hBadge.setAttribute("data-mc-health-halt", "1");
    hBadge.textContent = "HALT active";
    hLeft.appendChild(hBadge);
  }

  const roTag = document.createElement("span");
  roTag.className = "mc-muted mono";
  roTag.textContent = "Runbook pulse health";
  hLeft.appendChild(roTag);
  hHead.appendChild(hLeft);
  wrap.appendChild(hHead);

  if (healthState.error) {
    const err = document.createElement("div");
    err.className = "mc-sched-note is-error mono";
    err.setAttribute("role", "alert");
    err.textContent = healthState.error;
    wrap.appendChild(err);
    return wrap;
  }

  if (!hd) {
    const ld = document.createElement("div");
    ld.className = "mc-sched-note mono";
    ld.textContent = "Loading read-only runbook health...";
    wrap.appendChild(ld);
    return wrap;
  }

  const sm = hd.summary && typeof hd.summary === "object" ? hd.summary : {};
  const stats = [
    { key: "stalled", label: "Stalled", val: Number(sm.stalled || 0), tone: Number(sm.stalled || 0) > 0 ? "red" : "muted" },
    { key: "healthy", label: "OK", val: Number(sm.healthy || 0), tone: Number(sm.healthy || 0) > 0 ? "emerald" : "muted" },
    { key: "degraded", label: "Degraded", val: Number(sm.degraded || 0), tone: Number(sm.degraded || 0) > 0 ? "amber" : "muted" },
    { key: "disabled", label: "Disabled", val: Number(sm.disabled || 0), tone: "muted" },
    { key: "no_history", label: "No history", val: Number(sm.no_history || 0), tone: "muted" },
    { key: "unknown", label: "Unknown", val: Number(sm.unknown || 0), tone: Number(sm.unknown || 0) > 0 ? "amber" : "muted" },
    { key: "execution_bursts", label: "Runs", val: Number(sm.execution_bursts || 0), tone: "cyan" },
    { key: "fanout_items", label: "Items", val: Number(sm.fanout_items || 0), tone: "cyan" },
    { key: "duplicate_executions", label: "Repeats", val: Number(sm.duplicate_executions || 0), tone: Number(sm.duplicate_executions || 0) > 0 ? "red" : "emerald" },
  ];

  const sumRow = document.createElement("div");
  sumRow.className = "mc-sched-audit-summary mono";
  stats.forEach((s) => {
    const chip = document.createElement("span");
    chip.className = `mc-badge is-${s.tone} mono`;
    chip.setAttribute("data-mc-health-stat", s.key);
    chip.textContent = `${s.label} ${s.val}`;
    sumRow.appendChild(chip);
  });
  wrap.appendChild(sumRow);

  const rbs = hd.runbook && typeof hd.runbook === "object"
    ? [hd.runbook]
    : (Array.isArray(hd.runbooks) ? hd.runbooks.filter((x) => x && typeof x === "object") : []);

  if (!rbs.length) {
    const emp = document.createElement("div");
    emp.className = "mc-sched-note mono";
    emp.textContent = "No runbooks found for health check.";
    wrap.appendChild(emp);
    return wrap;
  }

  const rbList = document.createElement("div");
  rbList.className = "mc-sched-audit-list";
  rbs.forEach((rb) => {
    const meta = healthStatusMeta(rb.status);
    const row = document.createElement("div");
    row.className = `mc-sched-audit-item is-${meta.key}`;
    row.setAttribute("data-mc-health-rb", String(rb.id || ""));

    const top = document.createElement("div");
    top.className = "mc-sched-item-top";
    const nm = document.createElement("span");
    nm.className = "mc-sched-rb-name mono";
    nm.textContent = String(rb.name || rb.id || "Runbook");

    const badge = document.createElement("span");
    badge.className = `mc-badge is-${meta.tone} mono`;
    badge.setAttribute("data-mc-health-rb-status", meta.key);
    badge.textContent = meta.label;
    top.appendChild(nm);
    top.appendChild(badge);
    row.appendChild(top);

    const pills = document.createElement("div");
    pills.className = "mc-sched-audit-summary mono";

    const bChip = document.createElement("span");
    bChip.className = "mc-badge is-cyan mono";
    bChip.textContent = `Runs ${Number(rb.execution_bursts || 0)}`;
    pills.appendChild(bChip);

    const fChip = document.createElement("span");
    fChip.className = "mc-badge is-cyan mono";
    fChip.textContent = `Items ${Number(rb.fanout_items || 0)}`;
    pills.appendChild(fChip);

    const dVal = Number(rb.duplicate_executions || 0);
    const dChip = document.createElement("span");
    dChip.className = `mc-badge is-${dVal > 0 ? "red" : "emerald"} mono`;
    dChip.textContent = `Repeats ${dVal}`;
    pills.appendChild(dChip);

    const awakeTxt = formatAwakeAge(rb.awake_age_secs);
    if (awakeTxt) {
      const aChip = document.createElement("span");
      aChip.className = `mc-badge is-${meta.key === "stalled" ? "amber" : "muted"} mono`;
      aChip.setAttribute("data-mc-health-awake", "1");
      aChip.textContent = awakeTxt;
      pills.appendChild(aChip);
    }

    if (rb.last_outcome) {
      const oChip = document.createElement("span");
      oChip.className = "mc-badge is-muted mono";
      oChip.setAttribute("data-mc-health-outcome", String(rb.last_outcome));
      oChip.textContent = `Last: ${humanOutcomeLabel(rb.last_outcome)}`;
      pills.appendChild(oChip);
    }
    row.appendChild(pills);

    if (meta.key === "stalled" && rb.reason) {
      const note = document.createElement("div");
      note.className = "mc-sched-note is-warn mono";
      note.textContent = humanReasonLabel(rb.reason);
      row.appendChild(note);
    } else if (meta.key === "no_history") {
      const note = document.createElement("div");
      note.className = "mc-sched-note mono";
      note.textContent = "No recorded pulses in window.";
      row.appendChild(note);
    } else if (meta.key === "unknown") {
      const note = document.createElement("div");
      note.className = "mc-sched-note is-warn mono";
      note.textContent = humanReasonLabel(rb.reason || "unverified_schedule");
      row.appendChild(note);
    }

    rbList.appendChild(row);
  });
  wrap.appendChild(rbList);
  return wrap;
}

async function loadScheduleAudit(runbookId = "") {
  const mySeq = (auditState.seq += 1);
  auditState.open = true;
  auditState.loading = true;
  auditState.runbookId = String(runbookId || "");
  auditState.error = "";
  hydrateSchedulePreviewDom();

  const qs = auditState.runbookId
    ? `?hours=${auditState.hours}&runbook_id=${encodeURIComponent(auditState.runbookId)}`
    : `?hours=${auditState.hours}`;
  try {
    const res = await mcFetch(`/api/automations/schedule-audit${qs}`);
    if (mySeq !== auditState.seq) return;
    auditState.loading = false;
    if (!res || !res.ok || !res.data) {
      auditState.error = res && res.status === 401
        ? "Operator unlock required for schedule audit."
        : ((res && res.data && (res.data.message || res.data.error)) || "Schedule audit unavailable.");
      hydrateSchedulePreviewDom();
      return;
    }
    auditState.data = res.data;
    hydrateSchedulePreviewDom();
  } catch {
    if (mySeq !== auditState.seq) return;
    auditState.loading = false;
    auditState.error = "Schedule audit request failed.";
    hydrateSchedulePreviewDom();
  }
}

function buildScheduleAuditNode() {
  const wrap = document.createElement("div");
  wrap.className = "mc-sched-audit";
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Schedule audit summary");
  wrap.setAttribute("data-mc-sched-audit", "1");

  const ad = auditState.data && typeof auditState.data === "object" ? auditState.data : null;
  const tzName = ad && ad.tz_name ? String(ad.tz_name) : "America/St_Johns";
  const hrs = ad && Number.isFinite(Number(ad.hours)) ? Number(ad.hours) : auditState.hours;
  const overallSt = ad ? String(ad.status || "unknown").toLowerCase() : (auditState.loading ? "loading" : "unknown");

  const aHead = document.createElement("div");
  aHead.className = "mc-sched-audit-head";
  const aLeft = document.createElement("div");
  aLeft.className = "mc-sched-title-wrap";
  const aTitle = document.createElement("span");
  aTitle.className = "mc-sched-audit-title mono";
  aTitle.textContent = auditState.runbookId
    ? `Schedule Audit (${hrs}h, ${auditState.runbookId}, ${tzName})`
    : `Schedule Audit (${hrs}h, ${tzName})`;
  aLeft.appendChild(aTitle);

  if (ad) {
    const stBadge = document.createElement("span");
    const stTone = overallSt === "ok" ? "emerald" : overallSt === "degraded" ? "red" : "amber";
    stBadge.className = `mc-badge is-${stTone} mono`;
    stBadge.setAttribute("data-mc-audit-status", overallSt);
    stBadge.textContent = overallSt.toUpperCase();
    aLeft.appendChild(stBadge);
  }
  if (ad && ad.halt_active === true) {
    const hBadge = document.createElement("span");
    hBadge.className = "mc-badge is-red mono";
    hBadge.setAttribute("data-mc-audit-halt", "1");
    hBadge.textContent = "HALT active";
    aLeft.appendChild(hBadge);
  }

  const roTag = document.createElement("span");
  roTag.className = "mc-muted mono";
  roTag.textContent = "Schedule check";
  aLeft.appendChild(roTag);
  aHead.appendChild(aLeft);
  wrap.appendChild(aHead);

  if (auditState.error) {
    const err = document.createElement("div");
    err.className = "mc-sched-note is-error mono";
    err.setAttribute("role", "alert");
    err.textContent = auditState.error;
    wrap.appendChild(err);
    return wrap;
  }

  if (!ad) {
    const ld = document.createElement("div");
    ld.className = "mc-sched-note mono";
    ld.textContent = "Loading read-only UTC schedule audit...";
    wrap.appendChild(ld);
    return wrap;
  }

  const sm = ad.summary && typeof ad.summary === "object" ? ad.summary : {};
  const stats = [
    { key: "matched", label: "Matched", val: Number(sm.matched || 0), tone: "emerald" },
    { key: "missed", label: "Missed", val: Number(sm.missed || 0), tone: Number(sm.missed || 0) > 0 ? "red" : "muted" },
    { key: "quiet_suppressed", label: "Quiet suppressed", val: Number(sm.quiet_suppressed || 0), tone: "cyan" },
    { key: "halted_suppressed", label: "Halted suppressed", val: Number(sm.halted_suppressed || 0), tone: Number(sm.halted_suppressed || 0) > 0 ? "amber" : "muted" },
    { key: "duplicate_runs", label: "Duplicates", val: Number(sm.duplicate_runs || 0), tone: Number(sm.duplicate_runs || 0) > 0 ? "red" : "muted" },
    { key: "no_history_runbooks", label: "No history", val: Number(sm.no_history_runbooks || 0), tone: "muted" },
    { key: "unknown_runbooks", label: "Unknown", val: Number(sm.unknown_runbooks || 0), tone: Number(sm.unknown_runbooks || 0) > 0 ? "amber" : "muted" },
  ];

  const sumRow = document.createElement("div");
  sumRow.className = "mc-sched-audit-summary mono";
  stats.forEach((s) => {
    const chip = document.createElement("span");
    chip.className = `mc-badge is-${s.tone} mono`;
    chip.setAttribute("data-mc-audit-stat", s.key);
    chip.textContent = `${s.label} ${s.val}`;
    sumRow.appendChild(chip);
  });
  wrap.appendChild(sumRow);

  const rbs = ad.runbook && typeof ad.runbook === "object"
    ? [ad.runbook]
    : (Array.isArray(ad.runbooks) ? ad.runbooks.filter((x) => x && typeof x === "object") : []);

  if (!rbs.length) {
    const emp = document.createElement("div");
    emp.className = "mc-sched-note mono";
    emp.textContent = "No runbooks audited in window.";
    wrap.appendChild(emp);
    return wrap;
  }

  const rbList = document.createElement("div");
  rbList.className = "mc-sched-audit-list";
  rbs.forEach((rb) => {
    const row = document.createElement("div");
    const rSt = String(rb.status || "unknown").toLowerCase();
    row.className = `mc-sched-audit-item is-${rSt}`;
    row.setAttribute("data-mc-audit-rb", String(rb.id || ""));

    const top = document.createElement("div");
    top.className = "mc-sched-item-top";
    const nm = document.createElement("span");
    nm.className = "mc-sched-rb-name mono";
    nm.textContent = String(rb.name || rb.id || "Runbook");

    const badge = document.createElement("span");
    const bTone = rSt === "ok"
      ? "emerald"
      : rSt === "degraded"
        ? "red"
        : (rSt === "unknown" || rSt === "halted")
          ? "amber"
          : rSt === "suppressed"
            ? "cyan"
            : "muted";
    badge.className = `mc-badge is-${bTone} mono`;
    badge.setAttribute("data-mc-audit-rb-status", rSt);
    badge.textContent = rSt.replace(/_/g, " ").toUpperCase();
    top.appendChild(nm);
    top.appendChild(badge);
    row.appendChild(top);

    if (rSt === "no_history") {
      const nh = document.createElement("div");
      nh.className = "mc-sched-note mono";
      nh.textContent = "No recorded pulses in window (0 fabricated misses).";
      row.appendChild(nh);
    } else if (rSt === "unknown") {
      const uk = document.createElement("div");
      uk.className = "mc-sched-note is-warn mono";
      uk.textContent = humanReasonLabel(rb.reason || "unverified_schedule");
      row.appendChild(uk);
    } else {
      const c = rb.counts && typeof rb.counts === "object" ? rb.counts : {};
      const meta = document.createElement("div");
      meta.className = "mc-sched-note mono";
      meta.textContent = `Matched ${Number(c.matched || 0)} | Missed ${Number(c.missed || 0)} | Quiet ${Number(c.quiet_suppressed || 0)} | Halted ${Number(c.halted_suppressed || 0)} | Dups ${Number(c.duplicate_runs || 0)}`;
      row.appendChild(meta);
    }

    const slots = Array.isArray(rb.slots) ? rb.slots.filter((sl) => sl && typeof sl === "object") : [];
    const hasFallBack = slots.some((sl) => Number(sl.fold) === 1);
    const notable = slots.filter((sl) => {
      const aSt = String(sl.audit_status || "").toLowerCase();
      if (aSt === "missed" || aSt === "duplicate") return true;
      if (hasFallBack && (Number(sl.fold) === 0 || Number(sl.fold) === 1)) return true;
      return Number(sl.fold) === 1;
    }).slice(0, 6);

    if (notable.length) {
      const sList = document.createElement("div");
      sList.className = "mc-sched-audit-slots mono";
      notable.forEach((sl) => {
        const sRow = document.createElement("div");
        sRow.className = "mc-sched-audit-slot";
        const tm = document.createElement("span");
        tm.className = "mc-sched-occ-time";
        tm.textContent = String(sl.local_iso || sl.utc_iso || "");
        sRow.appendChild(tm);

        if (sl.utc_offset) {
          const off = document.createElement("span");
          off.className = "mc-badge is-muted mono";
          off.textContent = `${String(sl.utc_offset)}${sl.tz_abbr ? ` ${String(sl.tz_abbr)}` : ""}`.trim();
          sRow.appendChild(off);
        }

        const aSt = String(sl.audit_status || "unknown").toLowerCase();
        const aTone = aSt === "matched"
          ? "emerald"
          : (aSt === "missed" || aSt === "duplicate")
            ? "red"
            : aSt === "quiet_suppressed"
              ? "cyan"
              : "amber";
        const sBadge = document.createElement("span");
        sBadge.className = `mc-badge is-${aTone} mono`;
        sBadge.textContent = aSt.replace(/_/g, " ");
        sRow.appendChild(sBadge);

        if (hasFallBack || Number(sl.fold) === 1) {
          const fVal = Number(sl.fold) === 1 ? 1 : 0;
          const fld = document.createElement("span");
          fld.className = `mc-badge is-${fVal === 1 ? "amber" : "cyan"} mono`;
          fld.setAttribute("data-mc-audit-fold", String(fVal));
          fld.textContent = `DST fold=${fVal}`;
          sRow.appendChild(fld);
        }
        sList.appendChild(sRow);
      });
      row.appendChild(sList);
    }

    rbList.appendChild(row);
  });
  wrap.appendChild(rbList);
  return wrap;
}

async function loadSchedulePreview(runbookId = "") {
  const nextId = String(runbookId || "");
  const scopeChanged = nextId !== schedState.runbookId;
  const mySeq = (schedState.seq += 1);
  schedState.open = true;
  schedState.loading = true;
  schedState.runbookId = nextId;
  schedState.error = "";
  if (scopeChanged) {
    auditState.data = null;
    auditState.error = "";
    if (auditState.open) {
      loadScheduleAudit(nextId);
    }
    healthState.data = null;
    healthState.error = "";
    if (healthState.open) {
      loadRunbookHealth(nextId);
    }
  }
  hydrateSchedulePreviewDom();

  const qs = schedState.runbookId
    ? `?runbook_id=${encodeURIComponent(schedState.runbookId)}&count=4`
    : "?count=4";
  try {
    const res = await mcFetch(`/api/automations/schedule-preview${qs}`);
    if (mySeq !== schedState.seq) return;
    schedState.loading = false;
    if (!res || !res.ok || !res.data) {
      schedState.error = res && res.status === 401
        ? "Operator unlock required for schedule preview."
        : ((res && res.data && (res.data.message || res.data.error)) || "Schedule preview unavailable.");
      hydrateSchedulePreviewDom();
      return;
    }
    schedState.data = res.data;
    hydrateSchedulePreviewDom();
  } catch {
    if (mySeq !== schedState.seq) return;
    schedState.loading = false;
    schedState.error = "Schedule preview request failed.";
    hydrateSchedulePreviewDom();
  }
}

function hydrateSchedulePreviewDom() {
  if (!st.root || st.view !== "runbooks") return;
  const mount = st.root.querySelector("#mc-sched-preview-mount");
  if (!mount) return;
  mount.textContent = "";
  if (!schedState.open) {
    mount.hidden = true;
    return;
  }
  mount.hidden = false;

  const box = document.createElement("div");
  box.className = "mc-sched-drawer";
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", "Next runs schedule preview");
  box.setAttribute("data-mc-sched-preview", "1");

  const d = schedState.data && typeof schedState.data === "object" ? schedState.data : null;
  const tzName = d && d.tz_name ? String(d.tz_name) : "America/St_Johns";

  const head = document.createElement("div");
  head.className = "mc-sched-head";
  const titleWrap = document.createElement("div");
  titleWrap.className = "mc-sched-title-wrap";
  const ttl = document.createElement("span");
  ttl.className = "mc-sched-title mono";
  ttl.textContent = schedState.runbookId
    ? `Next Runs: ${schedState.runbookId} (${tzName})`
    : `Next Runs (${tzName})`;
  const ro = document.createElement("span");
  ro.className = "mc-muted mono";
  ro.textContent = "Live schedule";
  titleWrap.appendChild(ttl);
  titleWrap.appendChild(ro);

  const btns = document.createElement("div");
  btns.className = "mc-sched-btns";

  const audBtn = document.createElement("button");
  audBtn.type = "button";
  audBtn.className = `hw-btn hw-btn-sm${auditState.open ? " is-active" : ""}`;
  audBtn.setAttribute("data-mc-sched-audit-toggle", "1");
  audBtn.setAttribute("aria-expanded", String(auditState.open));
  audBtn.disabled = auditState.loading;
  audBtn.textContent = auditState.loading ? "Auditing..." : (auditState.open ? "Hide Audit" : "Audit (24h)");
  audBtn.addEventListener("click", () => {
    if (auditState.open) {
      auditState.seq += 1;
      auditState.open = false;
      auditState.loading = false;
      hydrateSchedulePreviewDom();
    } else {
      loadScheduleAudit(schedState.runbookId);
    }
  });

  const hlthBtn = document.createElement("button");
  hlthBtn.type = "button";
  hlthBtn.className = `hw-btn hw-btn-sm${healthState.open ? " is-active" : ""}`;
  hlthBtn.setAttribute("data-mc-sched-health-toggle", "1");
  hlthBtn.setAttribute("aria-expanded", String(healthState.open));
  hlthBtn.disabled = healthState.loading;
  hlthBtn.textContent = healthState.loading ? "Checking..." : (healthState.open ? "Hide Health" : "Health");
  hlthBtn.addEventListener("click", () => {
    if (healthState.open) {
      healthState.seq += 1;
      healthState.open = false;
      healthState.loading = false;
      hydrateSchedulePreviewDom();
    } else {
      loadRunbookHealth(schedState.runbookId);
    }
  });

  const refBtn = document.createElement("button");
  refBtn.type = "button";
  refBtn.className = "hw-btn hw-btn-sm";
  refBtn.setAttribute("data-mc-sched-refresh", "1");
  refBtn.disabled = schedState.loading;
  refBtn.textContent = schedState.loading ? "Checking..." : "Refresh";
  refBtn.addEventListener("click", () => {
    loadSchedulePreview(schedState.runbookId);
    if (auditState.open) loadScheduleAudit(schedState.runbookId);
    if (healthState.open) loadRunbookHealth(schedState.runbookId);
  });

  const clsBtn = document.createElement("button");
  clsBtn.type = "button";
  clsBtn.className = "hw-btn hw-btn-sm";
  clsBtn.setAttribute("data-mc-sched-close", "1");
  clsBtn.textContent = "Close";
  clsBtn.addEventListener("click", () => {
    schedState.seq += 1;
    schedState.open = false;
    schedState.loading = false;
    auditState.seq += 1;
    auditState.open = false;
    auditState.loading = false;
    healthState.seq += 1;
    healthState.open = false;
    healthState.loading = false;
    hydrateSchedulePreviewDom();
  });
  btns.appendChild(audBtn);
  btns.appendChild(hlthBtn);
  btns.appendChild(refBtn);
  btns.appendChild(clsBtn);
  head.appendChild(titleWrap);
  head.appendChild(btns);
  box.appendChild(head);

  if (auditState.open) {
    box.appendChild(buildScheduleAuditNode());
  }
  if (healthState.open) {
    box.appendChild(buildRunbookHealthNode());
  }

  if (schedState.error) {
    const err = document.createElement("div");
    err.className = "mc-sched-note is-error mono";
    err.setAttribute("role", "alert");
    err.textContent = schedState.error;
    box.appendChild(err);
    mount.appendChild(box);
    return;
  }

  if (!d) {
    const ld = document.createElement("div");
    ld.className = "mc-sched-note mono";
    ld.textContent = "Loading DST-aware schedule preview...";
    box.appendChild(ld);
    mount.appendChild(box);
    return;
  }

  const dsts = Array.isArray(d.dst_transitions) ? d.dst_transitions.filter((x) => x && typeof x === "object") : [];
  if (dsts.length) {
    const dstRow = document.createElement("div");
    dstRow.className = "mc-sched-dst mono";
    dstRow.setAttribute("data-mc-sched-dst", "1");
    const first = dsts[0];
    dstRow.textContent = `DST ${String(first.kind || "transition")} at ${String(first.at_local_iso || "")} (${String(first.from_offset || "")} -> ${String(first.to_offset || "")})`;
    box.appendChild(dstRow);
  }

  const rbs = d.runbook && typeof d.runbook === "object"
    ? [d.runbook]
    : (Array.isArray(d.runbooks) ? d.runbooks.filter((x) => x && typeof x === "object") : []);

  if (!rbs.length) {
    const emp = document.createElement("div");
    emp.className = "mc-sched-note mono";
    emp.textContent = "No automation runbooks found.";
    box.appendChild(emp);
    mount.appendChild(box);
    return;
  }

  const list = document.createElement("div");
  list.className = "mc-sched-list";
  rbs.forEach((rb) => {
    const item = document.createElement("div");
    const rbSt = String(rb.status || "unknown").toLowerCase();
    item.className = `mc-sched-item is-${rbSt}`;
    item.setAttribute("data-mc-sched-rb", String(rb.id || ""));

    const top = document.createElement("div");
    top.className = "mc-sched-item-top";
    const nm = document.createElement("span");
    nm.className = "mc-sched-rb-name mono";
    nm.textContent = String(rb.name || rb.id || "Runbook");
    const badge = document.createElement("span");
    const bTone = rbSt === "active" ? "emerald" : rbSt === "quiet" ? "cyan" : rbSt === "unknown" ? "amber" : "muted";
    badge.className = `mc-badge is-${bTone} mono`;
    badge.setAttribute("data-mc-sched-status", rbSt);
    badge.textContent = rbSt.toUpperCase();
    top.appendChild(nm);
    top.appendChild(badge);
    item.appendChild(top);

    if (rbSt === "unknown") {
      const unk = document.createElement("div");
      unk.className = "mc-sched-note is-warn mono";
      unk.setAttribute("data-mc-sched-unknown", "1");
      unk.textContent = `${humanReasonLabel(rb.reason || "invalid_schedule")} (no times estimated)`;
      item.appendChild(unk);
    } else if (rbSt === "disabled") {
      const dis = document.createElement("div");
      dis.className = "mc-sched-note mono";
      dis.textContent = "Paused / disabled (0 scheduled runs).";
      item.appendChild(dis);
    } else {
      const occs = Array.isArray(rb.occurrences) ? rb.occurrences.filter((o) => o && typeof o === "object") : [];
      if (!occs.length) {
        const noOcc = document.createElement("div");
        noOcc.className = "mc-sched-note mono";
        noOcc.textContent = "No occurrences within scan window.";
        item.appendChild(noOcc);
      } else {
        const occList = document.createElement("div");
        occList.className = "mc-sched-occs mono";
        occs.forEach((occ) => {
          const row = document.createElement("div");
          row.className = "mc-sched-occ-row";
          const tm = document.createElement("span");
          tm.className = "mc-sched-occ-time";
          tm.textContent = String(occ.local_iso || occ.utc_iso || "");
          const off = document.createElement("span");
          off.className = "mc-badge is-muted mono";
          off.setAttribute("data-mc-sched-offset", String(occ.utc_offset || ""));
          off.textContent = `${String(occ.utc_offset || "")}${occ.tz_abbr ? ` ${String(occ.tz_abbr)}` : ""}`.trim();
          const win = document.createElement("span");
          const wSt = String(occ.status || "quiet").toLowerCase();
          win.className = `mc-badge is-${wSt === "active" ? "emerald" : "cyan"} mono`;
          win.textContent = wSt;
          row.appendChild(tm);
          row.appendChild(off);
          row.appendChild(win);
          if (Number(occ.fold) === 1) {
            const fld = document.createElement("span");
            fld.className = "mc-badge is-amber mono";
            fld.setAttribute("data-mc-sched-fold", "1");
            fld.textContent = "fold=1";
            row.appendChild(fld);
          }
          occList.appendChild(row);
        });
        item.appendChild(occList);
      }
    }
    list.appendChild(item);
  });
  box.appendChild(list);
  mount.appendChild(box);
}

let compareModal = null;

function ensureCompareModal() {
  if (compareModal) return compareModal;
  const root = document.createElement("div");
  root.className = "mc-compare-modal";
  root.id = "mc-compare-modal";
  root.hidden = true;
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-modal", "true");
  root.setAttribute("aria-labelledby", "mc-compare-title");

  const panel = document.createElement("div");
  panel.className = "mc-compare-panel";

  const head = document.createElement("div");
  head.className = "mc-compare-head";
  const titles = document.createElement("div");
  titles.className = "mc-compare-titles";
  const h = document.createElement("div");
  h.className = "mc-compare-title mono";
  h.id = "mc-compare-title";
  h.textContent = "Receipt / Case Compare";
  const sub = document.createElement("div");
  sub.className = "mc-compare-sub mono";
  titles.appendChild(h);
  titles.appendChild(sub);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "hw-btn hw-btn-sm mc-compare-close";
  closeBtn.textContent = "Close";
  head.appendChild(titles);
  head.appendChild(closeBtn);

  const body = document.createElement("div");
  body.className = "mc-compare-body";

  panel.appendChild(head);
  panel.appendChild(body);
  root.appendChild(panel);
  document.body.appendChild(root);

  let reqSeq = 0;
  let lastFocus = null;

  function onKey(e) {
    if (e.key === "Escape" && !root.hidden) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }

  function close() {
    reqSeq += 1;
    root.hidden = true;
    body.textContent = "";
    document.removeEventListener("keydown", onKey, true);
    if (lastFocus && typeof lastFocus.focus === "function") {
      try { lastFocus.focus(); } catch {}
    }
    lastFocus = null;
  }

  closeBtn.addEventListener("click", close);
  root.addEventListener("click", (e) => { if (e.target === root) close(); });
  window.addEventListener("cavalier:locked", () => { if (!root.hidden) close(); });

  function addSideCard(grid, sideLabel, obj) {
    const o = obj && typeof obj === "object" ? obj : {};
    const card = document.createElement("div");
    card.className = "mc-cmp-side";
    const top = document.createElement("div");
    top.className = "mc-cmp-side-top mono";
    const sLbl = document.createElement("span");
    sLbl.className = "mc-k";
    sLbl.textContent = `${sideLabel} · ${String(o.source_type || o.kind || "item").toUpperCase()}`;
    const idEl = document.createElement("span");
    idEl.className = "mc-cmp-id";
    idEl.textContent = String(o.id || o.source_id || o.case_id || o.receipt_id || "unknown");
    top.appendChild(sLbl);
    top.appendChild(idEl);
    card.appendChild(top);

    const ttl = document.createElement("div");
    ttl.className = "mc-cmp-side-title";
    ttl.textContent = String(o.title || o.summary || o.capability || "Untitled");
    card.appendChild(ttl);

    const meta = document.createElement("div");
    meta.className = "mc-cmp-side-meta mono";
    const outcome = String(o.outcome || o.verdict || o.status || "not recorded");
    const dig = String(o.digest_prefix || (o.digest_sha256 ? String(o.digest_sha256).slice(0, 12) : "") || (o.approval_digest ? String(o.approval_digest).slice(0, 12) : "") || "not recorded");
    meta.textContent = `Outcome: ${outcome} · Digest: ${dig}`;
    card.appendChild(meta);
    grid.appendChild(card);
  }

  async function open(leftId, rightId) {
    if (!leftId || !rightId) return;
    reqSeq += 1;
    const mySeq = reqSeq;
    if (root.hidden) {
      lastFocus = document.activeElement;
      root.hidden = false;
      document.addEventListener("keydown", onKey, true);
    }
    sub.textContent = `${leftId} vs ${rightId}`;
    body.textContent = "";
    const loading = document.createElement("div");
    loading.className = "mc-cmp-msg mono";
    loading.setAttribute("role", "status");
    loading.textContent = "Loading side-by-side comparison...";
    body.appendChild(loading);
    closeBtn.focus();

    const url = `/api/automations/compare?left=${encodeURIComponent(leftId)}&right=${encodeURIComponent(rightId)}`;
    const res = await mcFetch(url);
    if (mySeq !== reqSeq) return;
    body.textContent = "";
    if (!res.ok || !res.data) {
      const err = document.createElement("div");
      err.className = "mc-cmp-msg is-error";
      err.setAttribute("role", "alert");
      err.textContent = describeError(res, "Could not compare these records.");
      body.appendChild(err);
      return;
    }
    const d = res.data;

    const badges = document.createElement("div");
    badges.className = "mc-cmp-badges mono";
    const mkBadge = (cls, txt) => {
      const sp = document.createElement("span");
      sp.className = `mc-badge is-${cls}`;
      sp.textContent = txt;
      badges.appendChild(sp);
    };
    mkBadge(d.outcome_changed ? "amber" : "emerald", d.outcome_changed ? "Outcome changed" : "Outcome unchanged");
    mkBadge(d.digest_changed ? "amber" : "emerald", d.digest_changed ? "Digest changed" : "Digest unchanged");
    if (d.rubric_comparable) mkBadge("cyan", "Rubric comparable");
    body.appendChild(badges);

    if (d.summary) {
      const sum = document.createElement("div");
      sum.className = "mc-cmp-summary";
      sum.textContent = String(d.summary);
      body.appendChild(sum);
    }

    const grid = document.createElement("div");
    grid.className = "mc-cmp-grid";
    addSideCard(grid, "Left", d.left);
    addSideCard(grid, "Right", d.right);
    body.appendChild(grid);

    const checks = Array.isArray(d.checks_diff) ? d.checks_diff : [];
    const chkTitle = document.createElement("div");
    chkTitle.className = "mc-k mono mc-cmp-sec-title";
    chkTitle.textContent = `Checks Diff (${checks.length})`;
    body.appendChild(chkTitle);

    if (checks.length) {
      const wrap = document.createElement("div");
      wrap.className = "mc-table-wrap";
      const tbl = document.createElement("table");
      tbl.className = "mc-table mc-cmp-table";
      const thead = document.createElement("thead");
      const htr = document.createElement("tr");
      ["Check", leftId, rightId].forEach((lbl) => {
        const th = document.createElement("th");
        th.className = "mono";
        th.textContent = lbl;
        htr.appendChild(th);
      });
      thead.appendChild(htr);
      tbl.appendChild(thead);
      const tbody = document.createElement("tbody");
      checks.forEach((row) => {
        const tr = document.createElement("tr");
        if (row && row.changed) tr.className = "is-changed";
        const c1 = document.createElement("td");
        c1.className = "mono";
        c1.setAttribute("data-label", "Check");
        c1.textContent = String((row && (row.check || row.name)) || "check");
        const c2 = document.createElement("td");
        c2.className = "mono";
        c2.setAttribute("data-label", String(leftId || "Left"));
        c2.textContent = String((row && row.left_status) || "not recorded");
        const c3 = document.createElement("td");
        c3.className = "mono";
        c3.setAttribute("data-label", String(rightId || "Right"));
        c3.textContent = String((row && row.right_status) || "not recorded");
        tr.appendChild(c1);
        tr.appendChild(c2);
        tr.appendChild(c3);
        tbody.appendChild(tr);
      });
      tbl.appendChild(tbody);
      wrap.appendChild(tbl);
      body.appendChild(wrap);
    } else {
      const emptyChk = document.createElement("div");
      emptyChk.className = "mc-cmp-msg mono";
      emptyChk.textContent = "No check entries recorded on either side.";
      body.appendChild(emptyChk);
    }

    const rDiff = Array.isArray(d.rubric_diff) ? d.rubric_diff : [];
    if (d.rubric_comparable && rDiff.length) {
      const rTitle = document.createElement("div");
      rTitle.className = "mc-k mono mc-cmp-sec-title";
      rTitle.textContent = "Rubric Score Diff";
      body.appendChild(rTitle);
      const rWrap = document.createElement("div");
      rWrap.className = "mc-table-wrap";
      const rTbl = document.createElement("table");
      rTbl.className = "mc-table mc-cmp-table";
      const rHead = document.createElement("thead");
      const rHtr = document.createElement("tr");
      ["Axis", leftId, rightId, "Delta"].forEach((lbl) => {
        const th = document.createElement("th");
        th.className = "mono";
        th.textContent = lbl;
        rHtr.appendChild(th);
      });
      rHead.appendChild(rHtr);
      rTbl.appendChild(rHead);
      const rBody = document.createElement("tbody");
      rDiff.forEach((row) => {
        const tr = document.createElement("tr");
        const lVal = row.left ?? row.left_score;
        const rVal = row.right ?? row.right_score;
        const dVal = row.delta;
        if (dVal != null && Number(dVal) !== 0) tr.className = "is-changed";
        const rLabels = ["Axis", String(leftId || "Left"), String(rightId || "Right"), "Delta"];
        [
          String(row.axis || row.criterion || row.metric || row.name || "axis"),
          lVal != null ? String(lVal) : "not recorded",
          rVal != null ? String(rVal) : "not recorded",
          dVal != null ? (Number(dVal) > 0 ? `+${dVal}` : String(dVal)) : "0",
        ].forEach((txt, idx) => {
          const td = document.createElement("td");
          td.className = "mono";
          td.setAttribute("data-label", rLabels[idx] || "");
          td.textContent = txt;
          tr.appendChild(td);
        });
        rBody.appendChild(tr);
      });
      rTbl.appendChild(rBody);
      rWrap.appendChild(rTbl);
      body.appendChild(rWrap);
    }
  }

  compareModal = { open, close };
  return compareModal;
}

async function downloadBriefFile(url, fallbackName) {
  try {
    const resp = await fetch(url, { method: "GET", credentials: "same-origin", cache: "no-store" });
    if (!resp.ok) {
      let msg = `Export failed (HTTP ${resp.status}).`;
      try {
        const j = await resp.json();
        if (j && (j.message || j.error)) msg = String(j.message || j.error);
      } catch {}
      flash(msg, "error");
      return;
    }
    const blob = await resp.blob();
    const cd = String(resp.headers.get("Content-Disposition") || "");
    const m = cd.match(/filename="([A-Za-z0-9_.-]+)"/);
    const filename = m ? m[1] : fallbackName;
    const sha = String(resp.headers.get("X-Content-SHA256") || "");
    const bUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = bUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => { try { URL.revokeObjectURL(bUrl); } catch {} }, 1000);
    flash(`Downloaded ${filename}${sha ? ` (sha256:${sha.slice(0, 12)})` : ""} · integrity checksummed.`, "ok");
  } catch {
    flash("Brief export failed.", "error");
  }
}

async function runAction(btn) {
  const act = btn.getAttribute("data-act");
  const id = btn.getAttribute("data-id") || "";
  if (act === "refresh") { flash(""); loadOverview(); return; }
  if (act === "view") { st.view = btn.getAttribute("data-view") || "dossiers"; render(); st.root.scrollTop = 0; return; }
  if (act === "kpi") {
    st.view = btn.getAttribute("data-view") || "dossiers";
    st.caseFilter = btn.getAttribute("data-filter") || "";
    render();
    st.root.scrollTop = 0;
    if (st.view === "dossiers") loadCases();
    return;
  }
  if (act === "clear-filter") { st.caseFilter = ""; render(); loadCases(); return; }
  if (act === "select-case") {
    st.selectedId = id;
    st.view = "dossiers";
    render();
    loadCase(id);
    return;
  }
  if (act === "open-related") {
    const srcType = String(btn.getAttribute("data-src-type") || "case").toLowerCase();
    if (srcType === "council") {
      try { window.dispatchEvent(new CustomEvent("cavalier:open-council", { detail: { councilId: id } })); } catch {}
    } else if (id) {
      st.selectedId = id;
      st.view = "dossiers";
      render();
      loadCase(id);
    }
    return;
  }
  if (act === "export-brief-md" && id) {
    await downloadBriefFile(`/api/automations/cases/${encodeURIComponent(id)}/brief.md`, `${id}-brief.md`);
    return;
  }
  if (act === "export-brief-sha" && id) {
    await downloadBriefFile(`/api/automations/cases/${encodeURIComponent(id)}/brief.md?format=sha256`, `${id}-brief.md.sha256`);
    return;
  }
  if (act === "dismiss-sim") {
    delete st.simByRunbook[id];
    render();
    return;
  }
  if (act === "compare-pair") {
    const leftId = btn.getAttribute("data-left") || "";
    const rightId = btn.getAttribute("data-right") || "";
    if (leftId && rightId) ensureCompareModal().open(leftId, rightId);
    return;
  }
  if (act === "compare-selected") {
    const sel = st.root && st.root.querySelector("#mc-compare-target");
    const rightId = sel ? String(sel.value || "") : "";
    if (id && rightId) ensureCompareModal().open(id, rightId);
    return;
  }
  if (st.busy) return;
  st.busy = act;
  render();
  try {
    if (act === "reverify") {
      const r = await reverifyCase(id);
      if (r.ok) flash("Evidence re-verified. Review the temporal diff before staging.", "ok");
      else { if (r.status === 423) st.halted = true; flash(r.error, "error"); }
    } else if (act === "stage") {
      const r = await stageCase(id, st.drafts[id]);
      if (r.ok) flash("Draft staged with a fresh SHA-256 approval digest.", "ok");
      else { if (r.status === 423) st.halted = true; flash(r.error, "error"); }
    } else if (act === "approve") {
      const c = st.caseDetail[id];
      if (!c || !c.approval_digest) { flash("Stage the draft first to compute an approval digest.", "error"); return; }
      const res = await mcFetch(`/api/automations/cases/${encodeURIComponent(id)}/approve`, {
        method: "POST",
        body: { approval_digest: c.approval_digest, final_text: String(c.draft_text || ""), dispatch_live: false },
      });
      if (res.ok) {
        const nc = caseOf(res.data);
        if (nc) st.caseDetail[nc.id] = nc;
        flash("Approved and staged. Nothing was posted (dispatch_live=false).", "ok");
        await loadOverview();
      } else {
        if (res.status === 423) st.halted = true;
        flash(describeError(res, "Approve failed."), "error");
      }
    } else if (act === "cli-deep-dive") {
      const c = st.caseDetail[id] || st.cases.find((x) => x.id === id) || {};
      const target = c.repo ? `${c.repo}${c.number ? `#${c.number}` : ""}` : (c.target_url || id);
      let wsSlug = "";
      try {
        const cat = await mcFetch("/api/cli-agents/catalog");
        if (cat.ok && cat.data && Array.isArray(cat.data.workspaces) && cat.data.workspaces.length) {
          const list = cat.data.workspaces.map((w) => (typeof w === "string" ? w : String(w.slug || w.id || ""))).filter(Boolean);
          const repoLeaf = c.repo ? String(c.repo).split("/").pop().toLowerCase() : "";
          wsSlug = list.find((s) => repoLeaf && s.toLowerCase().includes(repoLeaf)) || list[0] || "";
        }
      } catch { wsSlug = ""; }
      const body = {
        agent_id: "codex-luna-audit",
        profile: "read_only",
        case_id: id,
        prompt: `Run a bounded read-only deep dive for Living Dossier ${id} (${target}). Verify technical claims and summarize concrete receipts.`,
      };
      if (wsSlug) body.workspace_slug = wsSlug;
      const res = await mcFetch("/api/cli-agents/dispatch", { method: "POST", body });
      if (res.ok) {
        const run = res.data.run || res.data || {};
        const rid = String(run.id || run.run_id || "");
        flash(`CLI deep dive ${rid || "dispatched"} linked to ${id}. Receipt attaches to this dossier automatically.`, "ok");
        await loadCase(id);
      } else {
        if (res.status === 423) st.halted = true;
        flash(describeError(res, "CLI deep dive dispatch failed."), "error");
      }
    } else if (act === "blinded-council") {
      const c = st.caseDetail[id] || st.cases.find((x) => x.id === id) || {};
      const target = c.repo ? `${c.repo}${c.number ? `#${c.number}` : ""}` : (c.target_url || id);
      let wsSlug = "";
      try {
        const cat = await mcFetch("/api/cli-agents/catalog");
        if (cat.ok && cat.data && Array.isArray(cat.data.workspaces) && cat.data.workspaces.length) {
          const list = cat.data.workspaces.map((w) => (typeof w === "string" ? w : String(w.slug || w.id || ""))).filter(Boolean);
          const repoLeaf = c.repo ? String(c.repo).split("/").pop().toLowerCase() : "";
          wsSlug = list.find((s) => repoLeaf && s.toLowerCase().includes(repoLeaf)) || list[0] || "";
        }
      } catch { wsSlug = ""; }
      const body = {
        case_id: id,
        prompt: `Run a 2-wave blinded adversarial council (Luna vs Astra) for Living Dossier ${id} (${target}). Score proposals on correctness, security, minimal diff, and rollback safety.`,
      };
      if (wsSlug) body.workspace_slug = wsSlug;
      const res = await mcFetch("/api/cli-agents/council", { method: "POST", body });
      if (res.ok) {
        const co = res.data.council || res.data || {};
        const cid = String(co.council_id || co.id || "");
        flash(`Blinded Council ${cid || "started"} linked to ${id}. Receipt attaches on completion.`, "ok");
        await loadCase(id);
      } else {
        if (res.status === 423) st.halted = true;
        flash(describeError(res, "Blinded Council launch failed."), "error");
      }
    } else if (act === "distill") {
      const r = await distillRule(id);
      if (r.ok) { flash("Rule proposed. Run a replay backtest before activating it.", "ok"); await loadOverview(); st.view = "rules"; }
      else { if (r.status === 423) st.halted = true; flash(r.error, "error"); }
    } else if (act === "readiness-digest") {
      if (digestState.open) {
        digestState.seq += 1;
        digestState.open = false;
        digestState.loading = false;
        hydrateReadinessDigestDom();
      } else {
        await loadReadinessDigest();
      }
    } else if (act === "schedule-preview") {
      await loadSchedulePreview(id);
    } else if (act === "simulate-runbook") {
      const res = await mcFetch(`/api/automations/runbooks/${encodeURIComponent(id)}/simulate`, { method: "POST", body: {} });
      if (res.ok && res.data) {
        st.simByRunbook[id] = res.data;
        flash(`Simulated ${id}: ${String(res.data.outcome || "quiet_no_reply")} (0 DB writes).`, "ok");
      } else {
        flash(describeError(res, "Zero-write simulation failed."), "error");
      }
    } else if (act === "pulse") {
      const body = { dry_run: true };
      if (id) body.runbook_id = id;
      const res = await mcFetch("/api/automations/pulse", { method: "POST", body });
      if (res.ok) {
        const n = Array.isArray(res.data.pulses) ? res.data.pulses.length : Number(res.data.count || 0);
        flash(`Pulse complete (dry run). ${n} item${n === 1 ? "" : "s"} logged.`, "ok");
        await loadOverview();
      } else { if (res.status === 423) st.halted = true; flash(describeError(res, "Pulse failed."), "error"); }
    } else if (act === "toggle-runbook") {
      const on = btn.getAttribute("data-on") === "1";
      const res = await mcFetch("/api/automations/runbooks", { method: "POST", body: { id, enabled: !on } });
      if (res.ok) { flash(on ? "Runbook paused." : "Runbook enabled.", "ok"); await loadOverview(); }
      else { if (res.status === 423) st.halted = true; flash(describeError(res, "Runbook update failed."), "error"); }
    } else if (act === "replay") {
      const res = await mcFetch(`/api/automations/rules/${encodeURIComponent(id)}/replay`, { method: "POST", body: {} });
      if (res.ok) { flash("Replay backtest complete.", "ok"); await loadOverview(); }
      else { if (res.status === 423) st.halted = true; flash(describeError(res, "Replay failed."), "error"); }
    } else if (act === "rule-status") {
      const status = btn.getAttribute("data-status") || "";
      const res = await mcFetch(`/api/automations/rules/${encodeURIComponent(id)}/status`, { method: "POST", body: { status } });
      if (res.ok) { flash(`Rule ${status.toLowerCase()}.`, "ok"); await loadOverview(); }
      else { if (res.status === 423) st.halted = true; flash(describeError(res, "Rule update failed."), "error"); }
    }
  } finally {
    st.busy = "";
    render();
  }
}

function bindRoot() {
  if (!st.root || st.bound) return;
  st.bound = true;
  st.root.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-act]");
    if (!btn || !st.root.contains(btn) || btn.tagName === "FORM") return;
    runAction(btn);
  });
  st.root.addEventListener("submit", async (e) => {
    const form = e.target.closest("[data-act='investigate-form']");
    if (!form) return;
    e.preventDefault();
    const inp = st.root.querySelector("#mc-investigate-url");
    const url = String(inp ? inp.value : "").trim();
    if (!safeHttpsUrl(url)) { flash("Only https github.com issue/PR/repo URLs and x.com status URLs can be investigated.", "error"); return; }
    st.busy = "investigate";
    render();
    const r = await investigateTarget({ target_url: url });
    st.busy = "";
    if (r.ok) { flash(`Dossier ${r.caseId || ""} built from read-only probes.`, "ok"); await loadOverview(); }
    else { if (r.status === 423) st.halted = true; flash(r.error, "error"); render(); }
  });
  st.root.addEventListener("input", (e) => {
    const ta = e.target.closest("#mc-case-draft");
    if (!ta) return;
    const id = ta.getAttribute("data-id");
    st.drafts[id] = ta.value;
    const c = st.caseDetail[id];
    const meta = st.root.querySelector(".mc-draft-meta");
    const edited = c && ta.value !== String(c.draft_text || "");
    if (meta) meta.innerHTML = `<span>${ta.value.length} chars</span>${edited ? `<span class="mc-warn-text">Edited after staging. Stage again to recompute the digest.</span>` : ""}`;
    const ap = st.root.querySelector("[data-act='approve']");
    if (ap && edited) ap.disabled = true;
  });
}

function init() {
  const page = document.getElementById("page-automations");
  st.root = document.getElementById("mc-auto-root");
  if (!page || !st.root) return;
  bindRoot();
  render();
  window.addEventListener("cavalier:open-runbooks", () => {
    st.view = "runbooks";
    render();
    loadOverview();
  });
  window.addEventListener("cavalier:open-inspector", (e) => {
    const tgt = e && e.detail && e.detail.target ? String(e.detail.target) : "";
    if (tgt !== "schedule-audit" && tgt !== "runbook-health") return;
    opsMobDiag.open = true;
    opsMobDiag.tab = tgt === "schedule-audit" ? "audit" : "health";
    st.view = "runbooks";
    render();
    loadSchedulePreview("");
    if (tgt === "schedule-audit") {
      loadScheduleAudit("");
    } else {
      loadRunbookHealth("");
    }
    if (!st.overview) loadOverview();
  });
  window.addEventListener("cavalier:open-case", (e) => {
    const cid = e && e.detail && e.detail.caseId ? String(e.detail.caseId) : "";
    st.view = "dossiers";
    st.caseFilter = "";
    if (cid) st.selectedId = cid;
    if (st.root) st.root.scrollTop = 0;
    render();
    if (cid) loadCase(cid);
  });
  const obs = new MutationObserver(() => {
    if (page.classList.contains("is-active")) { st.root.scrollTop = 0; loadOverview(); }
  });
  obs.observe(page, { attributes: true, attributeFilter: ["class"] });
  if (page.classList.contains("is-active")) loadOverview();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init, { once: true });
else init();
