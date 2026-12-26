/* Cavalier CLI Agent Mission Runner & Blinded Council (v66)
 * Bounded dispatch UI for read-only CLI deep dives, isolated git worktree patch diffs,
 * 2-wave blinded adversarial councils (Luna vs Astra), and Diffuser capability probes.
 * Strict CSP, all dynamic text escaped or written via textContent, zero eval.
 */
import { renderUnifiedDiff } from "./diff-compare.js?v=106";
import { isPreviewableReceipt, previewReceiptArtifact } from "./artifact-viewer.js?v=106";

const FALLBACK_AGENTS = [
  { id: "codex-luna-audit", label: "Luna Audit", description: "Read-only security and code investigation", profiles: ["read_only"], available: true },
  { id: "codex-astra-architect", label: "Astra Arch", description: "Read-only architecture and product synthesis", profiles: ["read_only"], available: true },
  { id: "cursor-ultra-inspect", label: "Cursor Ultra", description: "Read-only inspection or isolated worktree patch diff", profiles: ["read_only", "worktree_patch"], available: true },
  { id: "diffuser-fleet-probe", label: "Fleet Probe", description: "Bounded Diffuser fleet capability check with optional auto-wake", profiles: ["read_only"], available: true, supports_auto_wake: true },
];

const AGENT_SHORT_LABELS = {
  "codex-luna-audit": "Luna Audit",
  "codex-astra-architect": "Astra Arch",
  "cursor-ultra-inspect": "Cursor Ultra",
  "diffuser-fleet-probe": "Fleet Probe",
};

function shortAgentLabel(agent) {
  const id = String((agent && agent.id) || "").trim();
  const key = id.toLowerCase();
  if (AGENT_SHORT_LABELS[key]) return AGENT_SHORT_LABELS[key];
  const raw = String((agent && agent.label) || id || "Agent").trim();
  const cleaned = raw
    .replace(/^codex[\s_-]+/i, "")
    .replace(/^diffuser[\s_-]+/i, "")
    .replace(/\barchitect\b/i, "Arch")
    .replace(/\bcapability\b/i, "Fleet")
    .replace(/\binspect\b/i, "")
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || raw;
}

function shortWorkspaceLabel(ws) {
  const raw = String((ws && (ws.label || ws.slug)) || "").trim();
  if (!raw) return "Default";
  const base = raw.split("/").pop() || raw;
  const cleaned = base
    .replace(/[-_](?:public|mirror|repo|workspace)$/i, "")
    .replace(/^cavalier-nod$/i, "cavalier")
    .trim();
  return cleaned || base;
}

const MISSION_TEMPLATES = [
  {
    id: "audit_diff",
    label: "Audit Diff",
    target: "mission",
    agent: "codex-luna-audit",
    profile: "read_only",
    timeoutSecs: 120,
    prompt: "Inspect the current branch diff for security, CSP, and regression risks in 5 concise bullets citing file paths.",
  },
  {
    id: "check_tests",
    label: "Check Tests",
    target: "mission",
    agent: "cursor-ultra-inspect",
    profile: "read_only",
    timeoutSecs: 120,
    prompt: "Inspect test coverage for recently modified modules and list concrete edge cases that should be verified.",
  },
  {
    id: "fleet_probe",
    label: "Fleet Probe",
    target: "mission",
    agent: "diffuser-fleet-probe",
    profile: "read_only",
    timeoutSecs: 60,
    prompt: "Run a read-only Diffuser fleet capability and worker health probe.",
  },
  {
    id: "blinded_council",
    label: "Blinded Council",
    target: "council",
    agent: "codex-luna-audit",
    profile: "read_only",
    timeoutSecs: 120,
    prompt: "Compare two independent proposals for the highest-leverage safety or UX improvement in this workspace, citing exact file paths.",
  },
];

const ACTIVE_STATUSES = new Set(["queued", "running", "waking", "starting", "wave1", "wave1_running", "wave2", "wave2_arbitrating", "arbitrating"]);
const POLL_MS = 1500;

function defaultEsc(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function relAge(ts) {
  const ms = Date.parse(String(ts || ""));
  if (Number.isNaN(ms)) return "";
  const s = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function statusTone(st) {
  const s = String(st || "").toLowerCase();
  if (s === "completed" || s === "ok" || s === "succeeded" || s === "settled") return "emerald";
  if (ACTIVE_STATUSES.has(s)) return "cyan";
  if (s === "cancelled" || s === "canceled") return "amber";
  if (s === "failed" || s === "timed_out" || s === "error") return "red";
  return "muted";
}

function receiptTone(st) {
  const s = String(st || "").toLowerCase();
  if (s === "accepted") return "emerald";
  if (s === "rejected") return "red";
  return "amber";
}

function receiptLabel(st) {
  const s = String(st || "").toLowerCase();
  if (s === "accepted") return "Accepted";
  if (s === "rejected") return "Rejected";
  return "Outcome unknown";
}

function describeCliError(res, fallback) {
  const d = (res && res.data) || {};
  if (res && res.status === 423) return "HALT is active. Release HALT before launching or cancelling CLI missions.";
  if (res && res.status === 403) return "Operator PIN session required for CLI agent dispatch.";
  if (res && res.status === 401) return "Session locked. Unlock Cavalier with your PIN.";
  if (res && res.status === 429) return d.message || "Mission runner is busy (max 2 concurrent runs). Wait or cancel an active run.";
  if (res && res.status === 400) return d.message || "Invalid workspace, profile, or prompt.";
  return d.message || d.error || fallback;
}

function runLogText(run) {
  const stdout = String(run.stdout_excerpt ?? run.output ?? run.stdout ?? run.log ?? "");
  const stderr = String(run.stderr_excerpt ?? run.stderr ?? "");
  const fallback = !stdout && !stderr && run.summary ? String(run.summary) : "";
  const body = stdout || fallback;
  if (body && stderr) return `${body}\n--- stderr ---\n${stderr}`;
  if (stderr) return `--- stderr ---\n${stderr}`;
  return body;
}

function runDiffText(run) {
  return String(run.diff_text ?? run.diff ?? run.git_diff ?? run.patch_diff ?? "");
}

const RUBRIC_LABELS = {
  evidence_citations: "Evidence",
  specificity: "Specificity",
  risk_awareness: "Risk",
  completeness: "Completeness",
};

function normalizeCouncil(raw) {
  if (!raw || typeof raw !== "object") return null;
  const cid = String(raw.council_id || raw.id || "");
  if (!cid) return null;
  const stLow = String(raw.status || "queued").toLowerCase();
  const isDone = stLow === "completed" || stLow === "succeeded" || stLow === "settled";
  const revealMap = isDone && raw.blind_reveal && typeof raw.blind_reveal === "object" ? raw.blind_reveal : {};
  const rawProps = Array.isArray(raw.proposals)
    ? raw.proposals
    : [raw.proposal_a, raw.proposal_b].filter(Boolean);
  const proposals = rawProps.slice(0, 2).map((p, idx) => {
    const o = typeof p === "string" ? { summary: p } : (p || {});
    const slot = String(o.slot || (idx === 0 ? "A" : "B"));
    const rawRubric = o.rubric || o.scores || {};
    const criteria = {};
    let sum = 0;
    let count = 0;
    Object.keys(rawRubric).forEach((k) => {
      if (k === "total" || k === "total_score") return;
      const num = Number(rawRubric[k]);
      if (Number.isFinite(num)) {
        criteria[k] = num;
        sum += num;
        count += 1;
      }
    });
    const total = rawRubric.total ?? o.total_score ?? o.score ?? (count > 0 ? sum : null);
    return {
      slot,
      label: String(o.label || (slot === "B" ? "Proposal B" : "Proposal A")),
      status: String(o.status || ""),
      revealedAgent: revealMap[slot] ? String(revealMap[slot]) : "",
      summary: String(o.summary || o.excerpt || o.content || o.output || ""),
      blindText: String(o.redacted_blind_text || ""),
      scores: criteria,
      total: total != null && Number.isFinite(Number(total)) ? Number(total) : null,
      citations: Array.isArray(o.citations) ? o.citations : (Array.isArray(o.evidence) ? o.evidence : []),
    };
  });

  const arb = raw.arbiter && typeof raw.arbiter === "object" ? raw.arbiter : null;
  let verdictTitle = "";
  let verdictRationale = "";
  if (arb) {
    const wLbl = String(arb.winner_label || (arb.winner_slot === "TIE" ? "Tie" : (arb.winner_slot ? `Proposal ${arb.winner_slot}` : "")));
    const delta = arb.score_delta != null ? ` (delta ${arb.score_delta})` : "";
    const mode = arb.mode ? ` · ${arb.mode}` : "";
    verdictTitle = wLbl ? `Winner: ${wLbl}${delta}${mode}` : "";
    verdictRationale = String(arb.rationale || raw.summary || "");
  } else {
    verdictTitle = String(raw.verdict || raw.winner || raw.recommendation || "");
    verdictRationale = String(raw.summary || "");
  }

  const dissentObj = raw.minority_dissent ?? raw.dissent ?? null;
  const dissentText = typeof dissentObj === "string"
    ? dissentObj
    : (dissentObj && (dissentObj.summary || dissentObj.text || dissentObj.reason)) || "";
  const dissentLabel = dissentObj && typeof dissentObj === "object" && dissentObj.label ? String(dissentObj.label) : "";
  const dissentPoints = dissentObj && typeof dissentObj === "object" && Array.isArray(dissentObj.points)
    ? dissentObj.points
    : [];
  const dissentCites = dissentObj && typeof dissentObj === "object"
    ? (Array.isArray(dissentObj.evidence_citations)
        ? dissentObj.evidence_citations
        : (Array.isArray(dissentObj.citations) ? dissentObj.citations : (Array.isArray(dissentObj.evidence) ? dissentObj.evidence : [])))
    : (Array.isArray(raw.dissent_citations) ? raw.dissent_citations : []);
  const dissentPresent = Boolean(
    (dissentObj && typeof dissentObj === "object" && dissentObj.present)
    || dissentText
    || dissentPoints.length
    || dissentCites.length
  );

  const w1 = raw.wave1_runs && typeof raw.wave1_runs === "object" ? raw.wave1_runs : null;

  return {
    ...raw,
    council_id: cid,
    status: String(raw.status || "QUEUED"),
    wave: String(raw.wave || raw.stage || ""),
    proposals,
    arbiter: arb,
    verdictTitle: String(verdictTitle || ""),
    verdictRationale: String(verdictRationale || ""),
    dissentPresent,
    dissentLabel,
    dissentText: String(dissentText || ""),
    dissentPoints,
    dissentCites,
    wave1Runs: w1,
    digest: String(raw.digest_sha256 || raw.sha256_digest || raw.receipt_sha256 || raw.sha256 || ""),
    case_id: String(raw.case_id || ""),
  };
}

export function createCliAgentsPanel(ctx) {
  const { state, $, api, showToast, switchPage } = ctx;
  const esc = ctx.esc || defaultEsc;

  const st = {
    catalog: null,
    agents: FALLBACK_AGENTS,
    workspaces: [],
    runs: [],
    details: {},
    selectedRunId: "",
    councils: [],
    councilDetails: {},
    selectedCouncilId: "",
    rightMode: "runs",
    selectedAgent: "codex-luna-audit",
    profile: "read_only",
    workspace: "",
    caseIdInput: "",
    autoWake: false,
    timeoutSecs: 120,
    prompt: "",
    lastTemplatePrompt: "",
    templateTarget: "mission",
    activeTemplateId: "",
    pendingTemplate: null,
    busy: false,
    flash: null,
    pollTimer: 0,
    lastLogLen: 0,
    mobOptionsOpen: false,
    bound: false,
  };

  function rootEl() { return $("runs-panel-cli"); }

  function setFlash(text, tone = "info") {
    st.flash = text ? { text, tone } : null;
  }

  function syncBadge() {
    const el = $("cnt-cli-runs");
    if (el) el.textContent = String(st.runs.length + st.councils.length);
  }

  function currentAgentObj() {
    return st.agents.find((a) => a.id === st.selectedAgent) || st.agents[0] || FALLBACK_AGENTS[0];
  }

  function agentSupportsWorktree(agent) {
    const profs = Array.isArray(agent && agent.profiles) ? agent.profiles : ["read_only"];
    return profs.includes("worktree_patch");
  }

  function stopPoll() {
    if (st.pollTimer) { clearInterval(st.pollTimer); st.pollTimer = 0; }
  }

  function ensurePoll() {
    const hasActive = () =>
      st.runs.some((r) => ACTIVE_STATUSES.has(String(r.status || "").toLowerCase()))
      || st.councils.some((c) => ACTIVE_STATUSES.has(String(c.status || "").toLowerCase()));
    if (!hasActive()) { stopPoll(); return; }
    if (st.pollTimer) return;
    st.pollTimer = setInterval(() => {
      if (!state.authenticated || document.hidden) return;
      if (st.runs.some((r) => ACTIVE_STATUSES.has(String(r.status || "").toLowerCase()))) {
        loadRuns({ silent: true });
      }
      if (st.councils.some((c) => ACTIVE_STATUSES.has(String(c.status || "").toLowerCase()))) {
        loadCouncils({ silent: true });
      }
    }, POLL_MS);
  }

  async function loadCatalog() {
    if (!state.authenticated) return;
    const res = await api("/api/cli-agents/catalog");
    if (res && res.ok && res.data) {
      st.catalog = res.data;
      const list = Array.isArray(res.data.agents) && res.data.agents.length ? res.data.agents : FALLBACK_AGENTS;
      st.agents = list;
      const ws = Array.isArray(res.data.workspaces) ? res.data.workspaces : [];
      st.workspaces = ws.map((w) => (typeof w === "string" ? { slug: w, label: w } : { slug: String(w.slug || w.id || w.name || ""), label: String(w.label || w.slug || w.name || "") })).filter((w) => w.slug);
      if (!st.agents.some((a) => a.id === st.selectedAgent)) st.selectedAgent = st.agents[0].id;
      if (!st.workspace && st.workspaces.length) st.workspace = st.workspaces[0].slug;
      const ag = currentAgentObj();
      if (st.profile === "worktree_patch" && !agentSupportsWorktree(ag)) st.profile = "read_only";
    }
    render();
  }

  async function loadRuns(opts = {}) {
    if (!state.authenticated) return;
    const prevRun = st.runs.find((r) => String(r.id || r.run_id || "") === st.selectedRunId);
    const prevWasActive = Boolean(prevRun && ACTIVE_STATUSES.has(String(prevRun.status || "").toLowerCase()));
    const res = await api("/api/cli-agents/runs");
    if (res && res.ok && res.data) {
      st.runs = Array.isArray(res.data.runs) ? res.data.runs : [];
      syncBadge();
      if (!st.selectedRunId && st.runs.length) st.selectedRunId = String(st.runs[0].id || st.runs[0].run_id || "");
      ensurePoll();
      if (st.selectedRunId) {
        const cur = st.runs.find((r) => String(r.id || r.run_id || "") === st.selectedRunId);
        const nowActive = Boolean(cur && ACTIVE_STATUSES.has(String(cur.status || "").toLowerCase()));
        if (!st.details[st.selectedRunId] || nowActive || prevWasActive) {
          await loadRunDetail(st.selectedRunId, { silent: true });
        }
        if (prevWasActive && !nowActive && cur && cur.agent_id === "diffuser-fleet-probe") {
          try { window.dispatchEvent(new CustomEvent("cavalier:receipts-updated")); } catch {}
        }
      }
      render();
    } else if (!opts.silent) {
      setFlash(describeCliError(res, "Could not load CLI agent runs."), "error");
      render();
    }
  }

  async function loadRunDetail(id, opts = {}) {
    if (!id || !state.authenticated) return null;
    const res = await api(`/api/cli-agents/runs/${encodeURIComponent(id)}`);
    if (res && res.ok && res.data) {
      const run = res.data.run || res.data;
      if (run) {
        const rid = String(run.id || run.run_id || id);
        st.details[rid] = run;
        if (!opts.silent) render();
        return run;
      }
    }
    return null;
  }

  async function loadCouncilDetail(id, opts = {}) {
    if (!id || !state.authenticated) return null;
    const res = await api(`/api/cli-agents/councils/${encodeURIComponent(id)}`);
    if (res && res.ok && res.data) {
      const co = normalizeCouncil(res.data.council || res.data);
      if (co) {
        st.councilDetails[co.council_id] = co;
        if (!opts.silent) render();
        return co;
      }
    }
    return null;
  }

  async function loadCouncils(opts = {}) {
    if (!state.authenticated) return;
    const res = await api("/api/cli-agents/councils?limit=25");
    if (res && res.ok && res.data) {
      const rawList = Array.isArray(res.data.councils) ? res.data.councils : (Array.isArray(res.data.items) ? res.data.items : []);
      st.councils = rawList.map(normalizeCouncil).filter(Boolean);
      syncBadge();
      if (!st.selectedCouncilId && st.councils.length) st.selectedCouncilId = st.councils[0].council_id;
      st.councils.forEach((c) => { st.councilDetails[c.council_id] = c; });
      ensurePoll();
      if (st.selectedCouncilId) {
        const cur = st.councils.find((c) => c.council_id === st.selectedCouncilId);
        if (cur && ACTIVE_STATUSES.has(String(cur.status || "").toLowerCase())) {
          await loadCouncilDetail(st.selectedCouncilId, { silent: true });
        }
      }
      if (!opts.silent || st.rightMode === "councils") render();
    }
  }

  function applyFormDraft(spec) {
    if (!spec) return;
    if (spec.agent && st.agents.some((a) => a.id === spec.agent)) st.selectedAgent = spec.agent;
    const ag = currentAgentObj();
    st.profile = spec.profile === "worktree_patch" && agentSupportsWorktree(ag) ? "worktree_patch" : "read_only";
    if (spec.timeoutSecs) st.timeoutSecs = Number(spec.timeoutSecs) || 120;
    if (spec.workspace !== undefined) st.workspace = String(spec.workspace || "");
    if (spec.caseId !== undefined) st.caseIdInput = String(spec.caseId || "");
    st.prompt = String(spec.prompt || "");
    st.lastTemplatePrompt = st.prompt;
    st.templateTarget = spec.target === "council" ? "council" : "mission";
    st.activeTemplateId = String(spec.id || "");
    st.pendingTemplate = null;
    setFlash(`Loaded "${spec.label}" into form (form-fill only; review and click ${st.templateTarget === "council" ? "Blinded Council" : "Launch Mission"}).`, "info");
    render();
  }

  function requestFormDraft(spec) {
    if (!spec) return;
    const curPrompt = String(st.prompt || "").trim();
    const isCustom = Boolean(curPrompt) && curPrompt !== String(st.lastTemplatePrompt || "").trim() && curPrompt !== String(spec.prompt || "").trim();
    if (!isCustom) {
      applyFormDraft(spec);
      return;
    }
    const changes = [];
    if (spec.agent && spec.agent !== st.selectedAgent) changes.push(`Agent -> ${spec.agent}`);
    if (spec.profile && spec.profile !== st.profile) changes.push(`Profile -> ${spec.profile}`);
    if (spec.timeoutSecs && Number(spec.timeoutSecs) !== Number(st.timeoutSecs)) changes.push(`Timeout -> ${spec.timeoutSecs}s`);
    changes.push("Prompt");
    st.pendingTemplate = { spec, changes };
    render();
  }

  async function dispatchRun() {
    if (st.busy) return;
    const prompt = String(st.prompt || "").trim();
    if (!prompt) {
      setFlash("Enter a mission prompt before launching.", "error");
      render();
      return;
    }
    const ag = currentAgentObj();
    const profile = agentSupportsWorktree(ag) ? st.profile : "read_only";
    const body = {
      agent_id: ag.id,
      profile,
      prompt,
      auto_wake: Boolean(st.autoWake),
      timeout_secs: Number(st.timeoutSecs) || 120,
    };
    if (st.workspace) body.workspace_slug = st.workspace;
    const cid = String(st.caseIdInput || "").trim();
    if (cid) body.case_id = cid;
    st.busy = true;
    st.rightMode = "runs";
    setFlash("Launching bounded CLI mission...", "info");
    render();
    try {
      const res = await api("/api/cli-agents/dispatch", { method: "POST", body });
      if (res && res.ok && res.data) {
        const run = res.data.run || res.data;
        const rid = String(run.id || run.run_id || "");
        if (rid) {
          st.selectedRunId = rid;
          st.details[rid] = run;
          st.lastLogLen = 0;
        }
        st.prompt = "";
        setFlash(`Mission ${rid || "dispatched"} started (${ag.label || ag.id}).`, "ok");
        if (showToast) showToast(`CLI mission ${rid || "dispatched"} launched.`);
        if (ag.id === "diffuser-fleet-probe") {
          try { window.dispatchEvent(new CustomEvent("cavalier:receipts-updated")); } catch {}
        }
        await loadRuns({ silent: true });
      } else {
        const msg = describeCliError(res, "Mission dispatch failed.");
        setFlash(msg, "error");
        if (showToast) showToast(msg, true);
      }
    } catch {
      setFlash("Mission dispatch failed.", "error");
    } finally {
      st.busy = false;
      render();
    }
  }

  async function dispatchCouncil() {
    if (st.busy) return;
    const prompt = String(st.prompt || "").trim();
    if (!prompt) {
      setFlash("Enter a prompt for the Blinded Council (Luna vs Astra).", "error");
      render();
      return;
    }
    const body = { prompt, timeout_secs: Number(st.timeoutSecs) || 120 };
    if (st.workspace) body.workspace_slug = st.workspace;
    const cid = String(st.caseIdInput || "").trim();
    if (cid) body.case_id = cid;
    st.busy = true;
    st.rightMode = "councils";
    setFlash("Reserving 2 slots for Wave 1 Blinded Council (Luna vs Astra)...", "info");
    render();
    try {
      const res = await api("/api/cli-agents/council", { method: "POST", body });
      if (res && res.ok && res.data) {
        const c = normalizeCouncil(res.data.council || res.data);
        if (c) {
          st.selectedCouncilId = c.council_id;
          st.councilDetails[c.council_id] = c;
          if (!st.councils.some((x) => x.council_id === c.council_id)) st.councils.unshift(c);
          syncBadge();
          ensurePoll();
        }
        st.prompt = "";
        setFlash(`Blinded Council ${c ? c.council_id : "started"} launched (Wave 1: Luna + Astra).`, "ok");
        if (showToast) showToast(`Blinded Council ${c ? c.council_id : ""} launched.`);
        await loadCouncils({ silent: true });
      } else {
        const msg = describeCliError(res, "Blinded Council launch failed.");
        setFlash(msg, "error");
        if (showToast) showToast(msg, true);
      }
    } catch {
      setFlash("Blinded Council launch failed.", "error");
    } finally {
      st.busy = false;
      render();
    }
  }

  async function cancelRun(id) {
    if (!id || st.busy) return;
    st.busy = true;
    render();
    try {
      const res = await api(`/api/cli-agents/runs/${encodeURIComponent(id)}/cancel`, { method: "POST", body: {} });
      if (res && res.ok) {
        setFlash(`Cancel requested for ${id}.`, "ok");
        if (showToast) showToast(`Cancelled CLI run ${id}.`);
        await loadRuns({ silent: true });
        await loadRunDetail(id, { silent: true });
      } else {
        const msg = describeCliError(res, "Cancel failed.");
        setFlash(msg, "error");
        if (showToast) showToast(msg, true);
      }
    } finally {
      st.busy = false;
      render();
    }
  }

  async function cancelCouncil(id) {
    if (!id || st.busy) return;
    st.busy = true;
    render();
    try {
      const res = await api(`/api/cli-agents/councils/${encodeURIComponent(id)}/cancel`, { method: "POST", body: {} });
      if (res && res.ok) {
        setFlash(`Atomic cancel requested for ${id}.`, "ok");
        if (showToast) showToast(`Cancelled council ${id}.`);
        await loadCouncils({ silent: true });
      } else {
        const msg = describeCliError(res, "Council cancel failed.");
        setFlash(msg, "error");
        if (showToast) showToast(msg, true);
      }
    } finally {
      st.busy = false;
      render();
    }
  }

  function selectedRun() {
    const summary = st.runs.find((r) => String(r.id || r.run_id || "") === st.selectedRunId) || null;
    return st.details[st.selectedRunId] || summary;
  }

  function selectedCouncil() {
    const summary = st.councils.find((c) => c.council_id === st.selectedCouncilId) || null;
    return st.councilDetails[st.selectedCouncilId] || summary;
  }

  function runDetailHtml(run) {
    if (!run) {
      return `<div class="mc-empty"><strong>No CLI mission selected</strong><span>Launch a bounded read-only deep dive, isolated worktree patch, or Blinded Council on the left.</span></div>`;
    }
    const rid = String(run.id || run.run_id || "");
    const status = String(run.status || "unknown");
    const active = ACTIVE_STATUSES.has(status.toLowerCase());
    const logTxt = runLogText(run);
    const diffTxt = runDiffText(run);
    const ms = run.elapsed_ms ?? run.duration_ms;
    const dur = ms != null ? `${(Number(ms) / 1000).toFixed(1)}s` : (run.elapsed_secs != null ? `${Number(run.elapsed_secs).toFixed(1)}s` : "");
    const halted = Boolean(state.status && state.status.halted);
    const rcpt = run.receipt && typeof run.receipt === "object" ? run.receipt : null;
    const rcptHtml = rcpt ? `<div class="mc-card cli-rcpt-inline">
      <div class="mc-card-head">
        <span class="mc-card-title">Fleet Job Receipt · ${esc(rcpt.capability || "diffuser")}</span>
        <span class="mc-badge is-${receiptTone(rcpt.status)} mono">${esc(receiptLabel(rcpt.status))}${rcpt.http_status ? ` (${esc(rcpt.http_status)})` : ""}</span>
      </div>
      <div class="cli-detail-meta mono">${rcpt.job_id ? `job:${esc(rcpt.job_id)} · ` : ""}${rcpt.receipt_id ? esc(rcpt.receipt_id) : ""}${rcpt.reason_scrubbed ? ` · ${esc(rcpt.reason_scrubbed)}` : ""}</div>
      ${isPreviewableReceipt(rcpt) ? `<div class="cli-rcpt-actions"><button type="button" class="hw-btn hw-btn-sm" data-cli-act="preview-artifact" data-id="${esc(String(run.id || run.run_id || ""))}">Preview Artifact</button><span class="mono cli-rcpt-art">${esc(rcpt.artifact_name)}</span></div>` : ""}
    </div>` : "";

    return `<div class="cli-detail-card">
      <div class="cli-detail-head">
        <div>
          <div class="cli-detail-id mono">${esc(rid)}</div>
          <div class="cli-detail-meta mono">${esc(run.agent_id || "")} · ${esc(run.profile || "read_only")}${run.workspace_slug ? ` · ${esc(run.workspace_slug)}` : ""}${dur ? ` · ${esc(dur)}` : ""}</div>
        </div>
        <div class="cli-detail-badges">
          ${active ? `<span class="cli-tail-live mono"><i aria-hidden="true"></i>Live tail (1.5s)</span>` : ""}
          <span class="mc-badge is-${statusTone(status)} mono">${esc(status.toUpperCase())}</span>
          ${run.case_id ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="open-case" data-id="${esc(run.case_id)}">Dossier ${esc(run.case_id)}</button>` : ""}
          <button type="button" class="hw-btn hw-btn-sm" data-cli-act="load-run-form" data-id="${esc(rid)}" title="Copy this mission settings into the form without executing">Load into Form</button>
          ${active ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="cancel-run" data-id="${esc(rid)}" ${halted || st.busy ? "disabled" : ""}>Cancel</button>` : ""}
        </div>
      </div>
      ${run.prompt ? `<div class="cli-prompt-echo"><span class="mc-k mono">Prompt</span><div>${esc(run.prompt)}</div></div>` : ""}
      ${run.error ? `<div class="mc-auto-flash is-error">${esc(run.error)}</div>` : ""}
      ${rcptHtml}
      <details class="mc-trace cli-receipt-box" open>
        <summary class="mono">Redacted Live Output Tail (${logTxt.length} chars)</summary>
        <pre id="cli-live-log" class="cli-log-pre mono"></pre>
      </details>
      ${diffTxt ? `<details class="mc-trace cli-receipt-box" open>
        <summary class="mono">Isolated Worktree Diff Receipt (${diffTxt.length} bytes)</summary>
        <div id="cli-diff-mount" class="cli-diff-mount"></div>
      </details>` : ""}
    </div>`;
  }

  function councilDetailHtml(c) {
    if (!c) {
      return `<div class="mc-empty"><strong>No Blinded Council yet</strong><span>Launch a 2-wave Luna vs Astra council to inspect randomized Proposal A/B rubrics, minority dissent, and SHA-256 receipts.</span></div>`;
    }
    const status = String(c.status || "QUEUED");
    const stLow = status.toLowerCase();
    const active = ACTIVE_STATUSES.has(stLow);
    const w2Active = stLow === "wave2_arbitrating" || stLow === "wave2" || stLow === "arbitrating";
    const w2Done = stLow === "completed" || stLow === "succeeded" || stLow === "settled";
    const w1Done = w2Active || w2Done;
    const halted = Boolean(state.status && state.status.halted);
    return `<div class="cli-detail-card" id="cli-council-detail">
      <div class="cli-detail-head">
        <div>
          <div class="cli-detail-id mono">${esc(c.council_id)}</div>
          <div class="cli-detail-meta mono">2-Wave Blinded Council (Luna vs Astra · read-only)${c.workspace_slug ? ` · ${esc(c.workspace_slug)}` : ""}</div>
        </div>
        <div class="cli-detail-badges">
          ${active ? `<span class="cli-tail-live mono"><i aria-hidden="true"></i>Running</span>` : ""}
          <span class="mc-badge is-${statusTone(status)} mono">${esc(status.toUpperCase())}</span>
          ${w2Done ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="export-council-md" data-id="${esc(c.council_id)}" title="Download scrubbed Markdown council brief (SHA-256 checksummed)">Export Brief .md</button><button type="button" class="hw-btn hw-btn-sm" data-cli-act="export-council-sha" data-id="${esc(c.council_id)}" title="Download companion SHA-256 checksum file">Download .sha256</button>` : ""}
          ${c.case_id ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="open-case" data-id="${esc(c.case_id)}">Dossier ${esc(c.case_id)}</button>` : ""}
          ${active ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="cancel-council" data-id="${esc(c.council_id)}" ${halted || st.busy ? "disabled" : ""}>Cancel Council</button>` : ""}
        </div>
      </div>
      <div class="cli-wave-bar mono" aria-label="Council wave progress">
        <span class="cli-wave-step ${w1Done ? "is-done" : active ? "is-now" : ""}">1. Wave 1 · Luna + Astra</span>
        <span class="cli-wave-step ${w2Done ? "is-done" : w2Active ? "is-now" : ""}">2. Wave 2 · Blinded A/B Rubric</span>
        <span class="cli-wave-step ${w2Done ? "is-done" : ""}">3. SHA-256 Receipt</span>
      </div>
      ${c.digest ? `<div class="udiff-head mono"><span class="mc-k">Receipt Digest</span><span class="udiff-sha" title="${esc(c.digest)}">${esc(c.council_id)} · sha256:${esc(c.digest.slice(0, 16))}</span></div>` : ""}
      <div id="cli-council-mount" class="cli-council-mount"></div>
    </div>`;
  }

  function hydrateCouncilDom(c) {
    const mount = $("cli-council-mount");
    if (!mount || !c) return;
    mount.textContent = "";

    if (c.error) {
      const eb = document.createElement("div");
      eb.className = "cli-dissent-box";
      const ek = document.createElement("span");
      ek.className = "mc-k mono";
      ek.textContent = "Council Error";
      const et = document.createElement("div");
      et.textContent = String(c.error);
      eb.appendChild(ek);
      eb.appendChild(et);
      mount.appendChild(eb);
    }

    if (c.wave1Runs && (c.wave1Runs.luna || c.wave1Runs.astra)) {
      const strip = document.createElement("div");
      strip.className = "cli-rubric-grid mono";
      [["Luna", c.wave1Runs.luna], ["Astra", c.wave1Runs.astra]].forEach(([name, r]) => {
        if (!r) return;
        const chip = document.createElement("span");
        chip.className = "cli-rubric-chip";
        const rSt = String(r.status || "QUEUED").toUpperCase();
        const rId = r.id || r.run_id ? ` (${r.id || r.run_id})` : "";
        chip.textContent = `Wave 1 ${name}: ${rSt}${rId}`;
        strip.appendChild(chip);
      });
      if (strip.childNodes.length) mount.appendChild(strip);
    }

    if (c.verdictTitle || c.verdictRationale) {
      const vb = document.createElement("div");
      vb.className = "cli-verdict-box";
      const vk = document.createElement("span");
      vk.className = "mc-k mono";
      vk.textContent = "Blinded Arbiter Verdict";
      vb.appendChild(vk);
      if (c.verdictTitle) {
        const vh = document.createElement("div");
        vh.className = "mono";
        vh.textContent = c.verdictTitle;
        vb.appendChild(vh);
      }
      if (c.verdictRationale) {
        const vt = document.createElement("div");
        vt.textContent = c.verdictRationale;
        vb.appendChild(vt);
      }
      mount.appendChild(vb);
    }

    if (c.proposals.length) {
      const grid = document.createElement("div");
      grid.className = "cli-prop-grid";
      c.proposals.forEach((p) => {
        const card = document.createElement("div");
        card.className = "cli-prop-card";
        const top = document.createElement("div");
        top.className = "cli-prop-top";
        const lbl = document.createElement("span");
        lbl.className = "cli-prop-label mono";
        lbl.textContent = p.revealedAgent ? `${p.label} (${p.revealedAgent})` : p.label;
        top.appendChild(lbl);
        if (p.total != null) {
          const sc = document.createElement("span");
          sc.className = "mc-badge is-cyan mono";
          sc.textContent = `${p.total}/20`;
          top.appendChild(sc);
        }
        card.appendChild(top);

        const body = document.createElement("div");
        body.className = "cli-prop-body";
        body.textContent = p.summary || "Awaiting Wave 1 output...";
        card.appendChild(body);

        const scoreKeys = Object.keys(p.scores || {});
        if (scoreKeys.length) {
          const rg = document.createElement("div");
          rg.className = "cli-rubric-grid mono";
          scoreKeys.forEach((k) => {
            const chip = document.createElement("span");
            chip.className = "cli-rubric-chip";
            const nice = RUBRIC_LABELS[k] || k;
            chip.textContent = `${nice}: ${p.scores[k]}/5`;
            rg.appendChild(chip);
          });
          card.appendChild(rg);
        }

        if (p.citations.length) {
          const ul = document.createElement("ul");
          ul.className = "mc-list mono";
          p.citations.slice(0, 4).forEach((cite) => {
            const li = document.createElement("li");
            li.textContent = typeof cite === "string" ? cite : String(cite.ref || cite.file || cite.text || "");
            ul.appendChild(li);
          });
          card.appendChild(ul);
        }

        if (p.blindText && p.blindText !== p.summary) {
          const det = document.createElement("details");
          det.className = "mc-trace";
          const sum = document.createElement("summary");
          sum.className = "mono";
          sum.textContent = `Redacted Blinded Proposal (${p.blindText.length} chars)`;
          const pre = document.createElement("pre");
          pre.className = "cli-log-pre mono";
          pre.textContent = p.blindText;
          det.appendChild(sum);
          det.appendChild(pre);
          card.appendChild(det);
        }

        grid.appendChild(card);
      });
      mount.appendChild(grid);
    }

    if (c.dissentPresent) {
      const db = document.createElement("div");
      db.className = "cli-dissent-box";
      const dk = document.createElement("span");
      dk.className = "mc-k mono";
      dk.textContent = c.dissentLabel
        ? `Minority Dissent · ${c.dissentLabel}`
        : "Minority Dissent & Verifiable Evidence";
      db.appendChild(dk);
      if (c.dissentText) {
        const dt = document.createElement("div");
        dt.textContent = c.dissentText;
        db.appendChild(dt);
      }
      if (c.dissentPoints.length) {
        const pl = document.createElement("ul");
        pl.className = "mc-list";
        c.dissentPoints.slice(0, 5).forEach((pt) => {
          const li = document.createElement("li");
          li.textContent = String(pt || "");
          pl.appendChild(li);
        });
        db.appendChild(pl);
      }
      if (c.dissentCites.length) {
        const ul = document.createElement("ul");
        ul.className = "mc-list mono";
        c.dissentCites.slice(0, 6).forEach((cite) => {
          const li = document.createElement("li");
          li.textContent = typeof cite === "string" ? cite : String(cite.ref || cite.file || cite.text || "");
          ul.appendChild(li);
        });
        db.appendChild(ul);
      }
      mount.appendChild(db);
    }
  }

  function hydrateDetailDom(run, prevScroll) {
    if (!run) return;
    const logEl = $("cli-live-log");
    const logTxt = runLogText(run);
    const active = ACTIVE_STATUSES.has(String(run.status || "").toLowerCase());
    if (logEl) {
      logEl.textContent = logTxt || (active ? "Streaming live output..." : "No output captured yet.");
      const grew = logTxt.length > st.lastLogLen;
      st.lastLogLen = logTxt.length;
      if (active && (grew || prevScroll.nearBottom)) {
        logEl.scrollTop = logEl.scrollHeight;
      } else if (!active && prevScroll.top > 0) {
        logEl.scrollTop = prevScroll.top;
      }
    }
    const diffEl = $("cli-diff-mount");
    const diffTxt = runDiffText(run);
    if (diffEl && diffTxt) {
      renderUnifiedDiff(diffEl, diffTxt, {
        diffSha256: run.diff_sha256 || "",
        fileStats: run.diff_files || run.file_stats || [],
        truncated: Boolean(run.diff_truncated),
      });
    }
  }

  function render() {
    const root = rootEl();
    if (!root) return;
    const oldLog = $("cli-live-log");
    const prevScroll = oldLog
      ? { top: oldLog.scrollTop, nearBottom: oldLog.scrollHeight - oldLog.scrollTop - oldLog.clientHeight < 48 }
      : { top: 0, nearBottom: true };

    const ag = currentAgentObj();
    const canWorktree = agentSupportsWorktree(ag);
    const halted = Boolean(state.status && state.status.halted);
    const curRun = selectedRun();
    const curCouncil = selectedCouncil();
    const wsOptions = [
      `<option value="" title="${st.workspaces.length ? "None (fleet probe / default)" : "No configured workspaces"}">${st.workspaces.length ? "Default" : "No workspaces"}</option>`,
      ...st.workspaces.map((w) => {
        const full = String(w.label || w.slug || "");
        const disp = shortWorkspaceLabel(w);
        return `<option value="${esc(w.slug)}" title="${esc(full)}"${w.slug === st.workspace ? " selected" : ""}>${esc(disp)}</option>`;
      }),
    ].join("");
    const runsHtml = st.runs.length ? st.runs.map((r) => {
      const rid = String(r.id || r.run_id || "");
      const status = String(r.status || "unknown");
      const age = relAge(r.created_at || r.started_at);
      return `<button type="button" class="mc-case-item${rid === st.selectedRunId ? " is-active" : ""}" data-cli-act="select-run" data-id="${esc(rid)}">
        <span class="mc-case-item-top"><span class="mono">${esc(rid)}</span><span class="mc-badge is-${statusTone(status)} mono">${esc(status.toUpperCase())}</span></span>
        <span class="mc-case-item-target">${esc(r.agent_id || "")}${r.workspace_slug ? ` · ${esc(r.workspace_slug)}` : ""}</span>
        <span class="mc-case-item-meta mono">${esc(r.profile || "read_only")}${r.case_id ? ` · ${esc(r.case_id)}` : ""}${age ? ` · ${esc(age)}` : ""}</span>
      </button>`;
    }).join("") : `<div class="mc-empty"><strong>No missions yet</strong><span>Choose an agent lane on the left and launch a bounded mission.</span></div>`;

    const councilsHtml = st.councils.length ? st.councils.map((c) => {
      const age = relAge(c.created_at);
      return `<button type="button" class="mc-case-item${c.council_id === st.selectedCouncilId ? " is-active" : ""}" data-cli-act="select-council" data-id="${esc(c.council_id)}">
        <span class="mc-case-item-top"><span class="mono">${esc(c.council_id)}</span><span class="mc-badge is-${statusTone(c.status)} mono">${esc(c.status.toUpperCase())}</span></span>
        <span class="mc-case-item-target">${esc(c.verdictTitle || c.prompt || "Luna vs Astra Blinded Council")}</span>
        <span class="mc-case-item-meta mono">${c.case_id ? `${esc(c.case_id)} · ` : ""}${c.digest ? `sha256:${esc(c.digest.slice(0, 10))}` : "pending"}${age ? ` · ${esc(age)}` : ""}</span>
      </button>`;
    }).join("") : `<div class="mc-empty"><strong>No blinded councils yet</strong><span>Click Blinded Council (Luna vs Astra) on the left to start a 2-wave adversarial review.</span></div>`;

    root.innerHTML = `<div class="cli-runner-grid">
      <div class="hud-stage cli-launch-pane">
        <div class="hud-head">
          <div>
            <h2 class="hud-title serif">CLI Agent Mission Runner</h2>
            <div class="hud-stage-sub mono">Sandboxed agent lanes · Live output &amp; Blinded Council</div>
          </div>
          <button type="button" class="hw-btn hw-btn-sm" data-cli-act="refresh">Refresh</button>
        </div>
        <div class="bay-scroll hud-stage-body cli-form-body">
          <div class="cli-template-bar" role="group" aria-label="Mission templates (form-fill only)">
            ${MISSION_TEMPLATES.map((t) => `<button type="button" class="cli-tpl-pill mono${st.activeTemplateId === t.id ? " is-active" : ""}" data-cli-tpl="${esc(t.id)}" title="Fill form with ${esc(t.label)} preset (never auto-executes)">${esc(t.label)}</button>`).join("")}
          </div>
          ${st.pendingTemplate ? `<div class="fp-confirm-row cli-tpl-confirm mono" role="alert"><span>Overwrite custom prompt with ${esc(st.pendingTemplate.spec.label)}? (${esc(st.pendingTemplate.changes.join(", "))})</span><div class="fp-confirm-btns"><button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-cli-act="confirm-tpl">Apply Template</button><button type="button" class="hw-btn hw-btn-sm" data-cli-act="cancel-tpl">Cancel</button></div></div>` : ""}
          ${st.flash ? `<div class="mc-auto-flash is-${esc(st.flash.tone)}" role="status">${esc(st.flash.text)}</div>` : ""}
          <div class="cli-primary-pair">
            <div class="field-group">
              <label class="field-label" for="cli-agent-select">Agent Lane</label>
              <select id="cli-agent-select" class="mfd-input mono">
                ${st.agents.map((a) => {
                  const full = String(a.label || a.id || "");
                  const disp = shortAgentLabel(a);
                  return `<option value="${esc(a.id)}" title="${esc(full)}"${a.id === ag.id ? " selected" : ""}>${esc(disp)}${a.available === false ? " (off)" : ""}</option>`;
                }).join("")}
              </select>
              <div class="mc-note cli-agent-desc">${esc(ag.description || "")}</div>
            </div>
            <div class="field-group">
              <label class="field-label" for="cli-workspace-select">Workspace</label>
              <select id="cli-workspace-select" class="mfd-input mono">${wsOptions}</select>
            </div>
          </div>
          <button type="button" id="btn-cli-mob-options" class="hw-btn hw-btn-sm cli-mob-opt-toggle" data-cli-act="toggle-options" aria-expanded="${String(st.mobOptionsOpen)}" aria-controls="cli-adv-options">
            <span class="cli-mob-opt-label">Options</span>
            <span class="cli-mob-opt-meta mono">${st.profile === "worktree_patch" ? "Worktree" : "Read-Only"} · ${esc(String(st.timeoutSecs))}s${st.caseIdInput ? ` · ${esc(st.caseIdInput)}` : ""}${st.autoWake ? " · Wake" : ""}</span>
          </button>
          <div id="cli-adv-options" class="cli-adv-options${st.mobOptionsOpen ? " is-mob-open" : ""}">
            <div class="field-group">
              <span class="field-label">Execution Profile</span>
              <div class="cli-profile-seg" role="radiogroup" aria-label="Execution profile">
                <button type="button" role="radio" class="cli-prof-btn${st.profile === "read_only" ? " is-active" : ""}" aria-checked="${st.profile === "read_only"}" data-cli-profile="read_only">Read-Only Deep Dive</button>
                <button type="button" role="radio" class="cli-prof-btn${st.profile === "worktree_patch" ? " is-active" : ""}" aria-checked="${st.profile === "worktree_patch"}" data-cli-profile="worktree_patch" ${canWorktree ? "" : "disabled"} title="${canWorktree ? "Runs inside an ephemeral detached git worktree and captures a bounded git diff" : "Selected lane is read-only"}">Isolated Worktree Patch</button>
              </div>
            </div>
            <div class="cli-meta-row-2">
              <div class="field-group">
                <label class="field-label" for="cli-timeout-select">Timeout</label>
                <select id="cli-timeout-select" class="mfd-input mono">
                  <option value="60"${Number(st.timeoutSecs) === 60 ? " selected" : ""}>60s</option>
                  <option value="120"${Number(st.timeoutSecs) === 120 ? " selected" : ""}>120s</option>
                  <option value="240"${Number(st.timeoutSecs) === 240 ? " selected" : ""}>240s</option>
                </select>
              </div>
              <div class="field-group">
                <label class="field-label" for="cli-case-id-input">Dossier (opt)</label>
                <input type="text" id="cli-case-id-input" class="mfd-input mono" value="${esc(st.caseIdInput)}" placeholder="CASE-...">
              </div>
            </div>
            <label class="cli-check-row">
              <input type="checkbox" id="cli-autowake"${st.autoWake ? " checked" : ""}>
              <span>Auto-Wake GPU via Diffuser Powerd if required</span>
            </label>
          </div>
          <div class="field-group">
            <label class="field-label" for="cli-prompt-input">Mission Prompt</label>
            <textarea id="cli-prompt-input" class="mfd-textarea" rows="3" placeholder="Audit the Wake-on-LAN boundary or launch a blinded Luna vs Astra council...">${esc(st.prompt)}</textarea>
          </div>
          <div class="cli-pf-strip" id="cli-preflight-mount" aria-live="polite"></div>
          <div class="cli-launch-foot">
            <button type="button" id="btn-cli-launch" class="hw-btn ${st.templateTarget === "council" ? "" : "hw-btn-primary"}${st.activeTemplateId && st.templateTarget !== "council" ? " is-recommended" : ""}" data-cli-act="launch" ${halted || st.busy ? "disabled" : ""}>${st.busy ? "Launching..." : "Launch Mission"}</button>
            <button type="button" id="btn-cli-council" class="hw-btn ${st.templateTarget === "council" ? "hw-btn-primary is-recommended" : ""}" data-cli-act="launch-council" ${halted || st.busy ? "disabled" : ""} title="Wave 1 parallel Luna + Astra, Wave 2 blinded A/B rubric + SHA-256 receipt"><span class="cli-council-long">Blinded Council (Luna vs Astra)</span><span class="cli-council-short">Blinded Council</span></button>
          </div>
          <div class="mc-note mono">${halted ? "HALT active: dispatch blocked (423)" : "Operator PIN enforced · Max 2 concurrent runs · Human-gated"}</div>
        </div>
      </div>

      <div class="hud-stage cli-runs-pane">
        <div class="hud-head">
          <div class="cli-right-seg" role="tablist" aria-label="Mission runner views">
            <button type="button" role="tab" class="cli-prof-btn${st.rightMode === "runs" ? " is-active" : ""}" aria-selected="${st.rightMode === "runs"}" data-cli-right="runs">Missions (${st.runs.length})</button>
            <button type="button" role="tab" class="cli-prof-btn${st.rightMode === "councils" ? " is-active" : ""}" aria-selected="${st.rightMode === "councils"}" data-cli-right="councils">Blinded Councils (${st.councils.length})</button>
          </div>
          <button type="button" class="hw-btn hw-btn-sm" data-cli-act="refresh">Sync</button>
        </div>
        <div class="bay-scroll hud-stage-body cli-runs-body">
          <div class="cli-runs-list">${st.rightMode === "councils" ? councilsHtml : runsHtml}</div>
          <div class="cli-detail-wrap">${st.rightMode === "councils" ? councilDetailHtml(curCouncil) : runDetailHtml(curRun)}</div>
        </div>
      </div>
    </div>`;

    if (st.rightMode === "councils") hydrateCouncilDom(curCouncil);
    else hydrateDetailDom(curRun, prevScroll);
    renderMissionPreflightDom();
    loadMissionPreflight(false);
    if (rcptAuditState.pendingOpen) {
      rcptAuditState.pendingOpen = false;
      loadReceiptsAudit(true);
    }
  }

  const pfState = {
    seq: 0,
    loading: false,
    mobSheetOpen: false,
    data: null,
    error: "",
    lastKey: "",
  };

  const rcptAuditState = {
    seq: 0,
    open: false,
    loading: false,
    pendingOpen: false,
    data: null,
    error: "",
  };

  window.addEventListener("cavalier:locked", () => {
    pfState.seq += 1;
    pfState.loading = false;
    pfState.mobSheetOpen = false;
    pfState.data = null;
    pfState.error = "";
    pfState.lastKey = "";

    rcptAuditState.seq += 1;
    rcptAuditState.open = false;
    rcptAuditState.loading = false;
    rcptAuditState.pendingOpen = false;
    rcptAuditState.data = null;
    rcptAuditState.error = "";
  });

  async function loadReceiptsAudit(force = false) {
    if (!force && rcptAuditState.loading) return;
    const mySeq = (rcptAuditState.seq += 1);
    rcptAuditState.open = true;
    rcptAuditState.loading = true;
    rcptAuditState.error = "";
    renderMissionPreflightDom();

    try {
      const res = await api("/api/cli-agents/receipts-audit?limit=50");
      if (mySeq !== rcptAuditState.seq) return;
      rcptAuditState.loading = false;
      if (!res || !res.ok || !res.data) {
        rcptAuditState.data = null;
        rcptAuditState.error = res && res.status === 401
          ? "Unlock required for receipts audit."
          : ((res && res.data && (res.data.message || res.data.error)) || "Receipts audit unavailable.");
        renderMissionPreflightDom();
        return;
      }
      rcptAuditState.data = res.data;
      renderMissionPreflightDom();
    } catch {
      if (mySeq !== rcptAuditState.seq) return;
      rcptAuditState.loading = false;
      rcptAuditState.data = null;
      rcptAuditState.error = "Receipts audit request failed.";
      renderMissionPreflightDom();
    }
  }

  function buildReceiptsAuditStrip() {
    const strip = document.createElement("div");
    strip.className = "cli-rcpt-audit mono";
    strip.setAttribute("role", "region");
    strip.setAttribute("aria-label", "Receipts audit summary");
    strip.setAttribute("data-cli-rcpt-audit", "1");

    const rd = rcptAuditState.data && typeof rcptAuditState.data === "object" ? rcptAuditState.data : null;
    const rawSt = rd ? String(rd.status || "unknown").toLowerCase() : (rcptAuditState.loading ? "checking" : "unknown");
    const stInfo = rawSt === "ok"
      ? { key: "ok", label: "OK", tone: "emerald" }
      : rawSt === "degraded"
        ? { key: "warn", label: "WARN", tone: "amber" }
        : rawSt === "issues_found"
          ? { key: "error", label: "ERROR", tone: "red" }
          : rawSt === "checking"
            ? { key: "checking", label: "AUDITING", tone: "muted" }
            : { key: "unknown", label: "UNKNOWN", tone: "muted" };

    const stEl = document.createElement("span");
    stEl.className = `mc-badge is-${stInfo.tone} mono`;
    stEl.setAttribute("data-cli-rcpt-status", stInfo.key);
    stEl.textContent = `AUDIT ${stInfo.label}`;
    strip.appendChild(stEl);

    if (rcptAuditState.error) {
      const err = document.createElement("span");
      err.className = "cli-pf-err";
      err.setAttribute("role", "alert");
      err.textContent = rcptAuditState.error;
      strip.appendChild(err);
      return strip;
    }

    if (!rd) {
      const ld = document.createElement("span");
      ld.className = "cli-pf-chip";
      ld.textContent = "Checking receipts and artifact SHA-256...";
      strip.appendChild(ld);
      return strip;
    }

    const sm = rd.summary && typeof rd.summary === "object" ? rd.summary : {};
    const sl = rd.active_slots && typeof rd.active_slots === "object" ? rd.active_slots : {};

    const addChip = (statKey, text, extraCls = "") => {
      const sp = document.createElement("span");
      sp.className = `cli-pf-chip${extraCls ? ` ${extraCls}` : ""}`;
      sp.setAttribute("data-cli-rcpt-stat", statKey);
      sp.textContent = text;
      strip.appendChild(sp);
    };

    const runsAud = Number(sm.runs_audited || 0);
    const rcptsAud = Number(sm.receipts_audited || 0);
    const zombies = Number(sm.zombie_runs || 0);
    const orphans = Number(sm.orphan_run_refs || 0) + Number(sm.orphan_case_refs || 0) + Number(sm.orphan_receipt_refs || 0);
    const unkOut = Number(sm.outcome_unknown_receipts || 0);
    const artVer = Number(sm.artifacts_verified || 0);
    const artMis = Number(sm.artifacts_hash_mismatch || 0);
    const artMiss = Number(sm.artifacts_missing || 0);
    const artSym = Number(sm.artifacts_symlink_escapes || 0);
    const artBad = artMis + artMiss + artSym;
    const actCnt = Number(sl.active_count || 0);
    const maxCnt = Number(sl.max_concurrent || 2);
    const slotWarn = sl.slot_overflow === true || sl.slot_mismatch === true;

    addChip("runs_audited", `Runs ${runsAud}`);
    addChip("receipts_audited", `Receipts ${rcptsAud}`);
    addChip("zombie_runs", `Stuck runs ${zombies}`, zombies > 0 ? "is-err" : "");
    addChip("orphans", `Unlinked records ${orphans}`, orphans > 0 ? "is-stale" : "");
    addChip("outcome_unknown_receipts", `Unverified ${unkOut}`, unkOut > 0 ? "is-stale" : "");
    addChip(
      "artifacts",
      `Artifacts ok:${artVer} mis:${artMis} miss:${artMiss} sym:${artSym}`,
      artBad > 0 ? "is-err" : (artVer > 0 ? "is-ok" : ""),
    );
    addChip("active_slots", `Slots ${actCnt}/${maxCnt}`, slotWarn ? "is-err" : "");
    return strip;
  }

  window.addEventListener("cavalier:open-inspector", (e) => {
    const tgt = e && e.detail && e.detail.target ? String(e.detail.target) : "";
    if (tgt !== "receipts-audit") return;
    if (state && !state.authenticated) return;
    const cliTab = document.querySelector("#runs-submodes [data-runs-tab=cli]");
    if (cliTab) cliTab.click();
    const mount = rootEl() && rootEl().querySelector("#cli-preflight-mount");
    pfState.mobSheetOpen = true;
    if (mount) {
      loadReceiptsAudit(true);
      try { mount.scrollIntoView({ block: "nearest" }); } catch {}
    } else {
      rcptAuditState.pendingOpen = true;
      bind();
      render();
      refresh();
    }
  });

  const PREFLIGHT_REASON_LABELS = Object.freeze({
    halt_active: "Paused (HALT active)",
    gpu_cache_stale: "Waiting for GPU metrics",
    telemetry_stale_or_missing: "Waiting for GPU metrics",
    workspace_dirty: "Uncommitted workspace changes",
    invalid_workspace: "Workspace unavailable",
    missing_workspace: "Workspace not found",
    slots_full: "All worker slots busy",
    lane_unavailable: "Selected agent unavailable",
    binary_missing: "Agent binary missing",
    host_thermal_high: "Host temperature high",
    gpu_thermal_high: "GPU temperature high",
  });

  function humanPreflightReason(raw) {
    const key = String(raw || "unavailable").trim().toLowerCase();
    if (Object.prototype.hasOwnProperty.call(PREFLIGHT_REASON_LABELS, key)) {
      return PREFLIGHT_REASON_LABELS[key];
    }
    const clean = key.replace(/_/g, " ").trim();
    return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : "Unavailable";
  }

  async function loadMissionPreflight(force = false) {
    const ws = String(st.workspace || "").trim();
    const lane = String(st.selectedAgent || "").trim();
    const key = `${ws}|${lane}`;
    if (!force && pfState.lastKey === key && (pfState.loading || pfState.data)) return;
    const mySeq = (pfState.seq += 1);
    pfState.loading = true;
    pfState.error = "";
    pfState.lastKey = key;
    renderMissionPreflightDom();

    const params = [];
    if (ws) params.push(`workspace=${encodeURIComponent(ws)}`);
    if (lane) params.push(`lane=${encodeURIComponent(lane)}`);
    const qs = params.length ? `?${params.join("&")}` : "";
    try {
      const res = await api(`/api/projects/mission-preflight${qs}`);
      if (mySeq !== pfState.seq) return;
      pfState.loading = false;
      if (!res || !res.ok || !res.data) {
        pfState.data = null;
        pfState.error = res && res.status === 401
          ? "Unlock required for mission preflight."
          : ((res && res.data && (res.data.message || res.data.error)) || "Mission preflight unavailable.");
        renderMissionPreflightDom();
        return;
      }
      pfState.data = res.data;
      renderMissionPreflightDom();
    } catch {
      if (mySeq !== pfState.seq) return;
      pfState.loading = false;
      pfState.data = null;
      pfState.error = "Mission preflight request failed.";
      renderMissionPreflightDom();
    }
  }

  function renderMissionPreflightDom() {
    const root = rootEl();
    if (!root) return;
    const mount = root.querySelector("#cli-preflight-mount");
    if (!mount) return;
    mount.textContent = "";
    mount.classList.toggle("is-mob-open", pfState.mobSheetOpen);

    const d = pfState.data && typeof pfState.data === "object" ? pfState.data : null;
    const rd = d ? String(d.readiness || "unknown").toLowerCase() : "unknown";
    const tone = rd === "ready" ? "emerald" : rd === "warn" ? "amber" : rd === "blocked" ? "red" : "muted";

    // R31 mobile calm 1-line readiness bar + System Checks toggle (hidden on >=900px desktop)
    const mobBar = document.createElement("div");
    mobBar.className = "cli-pf-mob-bar";
    mobBar.setAttribute("data-cli-pf-mob-bar", "1");
    const mobDot = document.createElement("span");
    mobDot.className = `cli-pf-mob-dot is-${tone}`;
    mobDot.setAttribute("aria-hidden", "true");
    const mobTxt = document.createElement("span");
    mobTxt.className = "cli-pf-mob-text";
    if (pfState.error) {
      mobTxt.textContent = pfState.error;
    } else if (pfState.loading && !d) {
      mobTxt.textContent = "Checking workspace readiness...";
    } else if (d && d.checks && typeof d.checks === "object") {
      const wsInfo = d.checks.workspace || d.checks.git || {};
      const brName = String(wsInfo.branch || "workspace");
      const concInfo = d.checks.concurrency || {};
      const maxSlots = Number(concInfo.max_concurrent || 2);
      const openSlots = Math.max(0, maxSlots - Number(concInfo.active_runs || 0));
      const rdLabel = rd === "ready" ? "Ready" : rd === "warn" ? "Caution" : rd === "blocked" ? "Blocked" : "Checking";
      const slotWord = openSlots === 1 ? "slot" : "slots";
      mobTxt.textContent = `${rdLabel} on ${brName} - ${openSlots} ${slotWord} open`;
    } else {
      mobTxt.textContent = "Workspace checks ready";
    }
    const mobBtn = document.createElement("button");
    mobBtn.type = "button";
    mobBtn.id = "btn-cli-mob-checks";
    mobBtn.className = `hw-btn hw-btn-sm cli-pf-mob-toggle${pfState.mobSheetOpen ? " is-active" : ""}`;
    mobBtn.setAttribute("aria-expanded", String(pfState.mobSheetOpen));
    mobBtn.textContent = pfState.mobSheetOpen ? "Hide Checks" : "System Checks";
    mobBtn.addEventListener("click", () => {
      pfState.mobSheetOpen = !pfState.mobSheetOpen;
      renderMissionPreflightDom();
    });
    mobBar.appendChild(mobDot);
    mobBar.appendChild(mobTxt);
    mobBar.appendChild(mobBtn);
    mount.appendChild(mobBar);

    const bar = document.createElement("div");
    bar.className = "cli-pf-bar mono";
    bar.setAttribute("data-cli-preflight-bar", "1");

    const pill = document.createElement("span");
    pill.className = `mc-badge is-${tone} mono`;
    pill.setAttribute("data-cli-pf-status", rd);
    pill.textContent = pfState.loading && !d ? "CHECKING" : rd.toUpperCase();
    bar.appendChild(pill);

    if (pfState.error) {
      const err = document.createElement("span");
      err.className = "cli-pf-err";
      err.setAttribute("role", "alert");
      err.textContent = pfState.error;
      bar.appendChild(err);
    } else if (d && d.checks && typeof d.checks === "object") {
      const ck = d.checks;
      const ws = ck.workspace && typeof ck.workspace === "object" ? ck.workspace : null;
      if (ws) {
        const wsEl = document.createElement("span");
        wsEl.className = "cli-pf-chip";
        wsEl.setAttribute("data-cli-pf-ws", ws.clean ? "clean" : "dirty");
        if (!ws.valid) {
          wsEl.textContent = `Workspace: ${humanPreflightReason(ws.reason || "invalid_workspace")}`;
        } else if (ws.is_git_repo) {
          const br = String(ws.branch || "git");
          wsEl.textContent = ws.clean
            ? `${br} (clean)`
            : `${br} (${Number(ws.dirty_count || 0)} dirty)`;
        } else {
          wsEl.textContent = "non-git workspace";
        }
        bar.appendChild(wsEl);
      }

      const conc = ck.concurrency && typeof ck.concurrency === "object" ? ck.concurrency : null;
      if (conc) {
        const sEl = document.createElement("span");
        sEl.className = "cli-pf-chip";
        sEl.setAttribute("data-cli-pf-slots", `${Number(conc.active_runs || 0)}/${Number(conc.max_concurrent || 2)}`);
        sEl.textContent = `Slots ${Number(conc.active_runs || 0)}/${Number(conc.max_concurrent || 2)}`;
        bar.appendChild(sEl);
      }

      const lane = ck.lane && typeof ck.lane === "object" ? ck.lane : null;
      if (lane) {
        const lEl = document.createElement("span");
        lEl.className = "cli-pf-chip";
        const bName = String(lane.binary_name || lane.selected || "lane");
        lEl.textContent = lane.binary_executable === false ? `${bName} missing` : `${bName} OK`;
        bar.appendChild(lEl);
      }

      const th = ck.thermal && typeof ck.thermal === "object" ? ck.thermal : null;
      if (th) {
        const gEl = document.createElement("span");
        const gpuStatusRaw = String(th.gpu_thermal_status || "unknown").toLowerCase();
        const gpuStale = th.gpu_cache_stale === true;
        const gpuUnknown = !gpuStale && (gpuStatusRaw === "unknown" || th.gpu_max_temp_c == null || !Number.isFinite(Number(th.gpu_max_temp_c)));
        gEl.className = `cli-pf-chip${gpuStale || gpuUnknown ? " is-stale" : ""}`;
        gEl.setAttribute("data-cli-pf-gpu", gpuStale ? "stale_unknown" : (gpuUnknown ? "unknown" : gpuStatusRaw));
        gEl.textContent = gpuStale
          ? "GPU: STALE >45s / UNKNOWN"
          : (gpuUnknown
            ? "GPU: UNKNOWN"
            : `GPU ${Math.round(Number(th.gpu_max_temp_c))} C (${String(th.gpu_thermal_status || "ok")})`);
        bar.appendChild(gEl);

        if (th.host_cpu_temp_c != null && Number.isFinite(Number(th.host_cpu_temp_c))) {
          const cEl = document.createElement("span");
          cEl.className = "cli-pf-chip";
          cEl.setAttribute("data-cli-pf-cpu", String(th.host_thermal_status || "ok"));
          cEl.textContent = `CPU ${Math.round(Number(th.host_cpu_temp_c))} C`;
          bar.appendChild(cEl);
        }
      }
    }

    const chkBtn = document.createElement("button");
    chkBtn.type = "button";
    chkBtn.id = "btn-cli-preflight-refresh";
    chkBtn.className = "hw-btn hw-btn-sm cli-pf-btn";
    chkBtn.disabled = pfState.loading;
    chkBtn.textContent = pfState.loading ? "Checking..." : "Preflight Check";
    chkBtn.addEventListener("click", () => loadMissionPreflight(true));
    bar.appendChild(chkBtn);

    const audBtn = document.createElement("button");
    audBtn.type = "button";
    audBtn.id = "btn-cli-receipts-audit";
    audBtn.className = `hw-btn hw-btn-sm cli-pf-btn${rcptAuditState.open ? " is-active" : ""}`;
    audBtn.setAttribute("data-cli-rcpt-audit-toggle", "1");
    audBtn.setAttribute("aria-expanded", String(rcptAuditState.open));
    audBtn.disabled = rcptAuditState.loading;
    audBtn.textContent = rcptAuditState.loading ? "Auditing..." : (rcptAuditState.open ? "Hide Audit" : "Receipts Audit");
    audBtn.addEventListener("click", () => {
      if (rcptAuditState.open) {
        rcptAuditState.seq += 1;
        rcptAuditState.open = false;
        rcptAuditState.loading = false;
        renderMissionPreflightDom();
      } else {
        loadReceiptsAudit(true);
      }
    });
    bar.appendChild(audBtn);

    mount.appendChild(bar);

    if (rcptAuditState.open) {
      mount.appendChild(buildReceiptsAuditStrip());
    }

    const reasons = d && Array.isArray(d.blocking_reasons) ? d.blocking_reasons.filter(Boolean) : [];
    const warns = d && Array.isArray(d.warnings) ? d.warnings.filter(Boolean) : [];
    if (reasons.length || warns.length) {
      const note = document.createElement("div");
      note.className = `cli-pf-note mono${reasons.length ? " is-blocked" : " is-warn"}`;
      note.setAttribute("data-cli-pf-reasons", "1");
      note.textContent = reasons.length
        ? `Blocked: ${reasons.map(humanPreflightReason).join(", ")}`
        : `Notice: ${warns.map(humanPreflightReason).join(", ")}`;
      mount.appendChild(note);
    }
  }

  function bind() {
    if (st.bound) return;
    const root = rootEl();
    if (!root) return;
    st.bound = true;
    root.addEventListener("change", (e) => {
      if (e.target.id === "cli-agent-select") {
        st.selectedAgent = e.target.value;
        if (!agentSupportsWorktree(currentAgentObj())) st.profile = "read_only";
        render();
      } else if (e.target.id === "cli-workspace-select") {
        st.workspace = e.target.value;
        loadMissionPreflight(true);
      } else if (e.target.id === "cli-timeout-select") {
        st.timeoutSecs = Number(e.target.value) || 120;
      } else if (e.target.id === "cli-autowake") {
        st.autoWake = Boolean(e.target.checked);
      }
    });
    root.addEventListener("input", (e) => {
      if (e.target.id === "cli-prompt-input") st.prompt = e.target.value;
      else if (e.target.id === "cli-case-id-input") st.caseIdInput = e.target.value;
    });
    root.addEventListener("click", (e) => {
      const rTab = e.target.closest("[data-cli-right]");
      if (rTab) {
        st.rightMode = rTab.getAttribute("data-cli-right") === "councils" ? "councils" : "runs";
        render();
        if (st.rightMode === "councils") loadCouncils({ silent: true });
        return;
      }
      const tplBtn = e.target.closest("[data-cli-tpl]");
      if (tplBtn) {
        const tid = tplBtn.getAttribute("data-cli-tpl") || "";
        const tpl = MISSION_TEMPLATES.find((t) => t.id === tid);
        if (tpl) requestFormDraft(tpl);
        return;
      }
      const prof = e.target.closest("[data-cli-profile]");
      if (prof && !prof.disabled) {
        st.profile = prof.getAttribute("data-cli-profile");
        render();
        return;
      }
      const actEl = e.target.closest("[data-cli-act]");
      if (!actEl) return;
      const act = actEl.getAttribute("data-cli-act");
      const id = actEl.getAttribute("data-id") || "";
      if (act === "preview-artifact") {
        const run = st.details[id] || st.runs.find((r) => String(r.id || r.run_id || "") === id);
        if (run && run.receipt) previewReceiptArtifact(run.receipt);
        return;
      }
      if (act === "confirm-tpl") {
        if (st.pendingTemplate && st.pendingTemplate.spec) applyFormDraft(st.pendingTemplate.spec);
        return;
      }
      if (act === "cancel-tpl") {
        st.pendingTemplate = null;
        render();
        return;
      }
      if (act === "toggle-options") {
        st.mobOptionsOpen = !st.mobOptionsOpen;
        render();
        return;
      }
      if (act === "load-run-form") {
        const run = st.details[id] || st.runs.find((r) => String(r.id || r.run_id || "") === id);
        if (run) {
          requestFormDraft({
            id: `run:${id}`,
            label: `Run ${id}`,
            target: "mission",
            agent: run.agent_id || st.selectedAgent,
            profile: run.profile || "read_only",
            timeoutSecs: run.timeout_secs || 120,
            workspace: run.workspace_slug || st.workspace,
            caseId: run.case_id || "",
            prompt: run.prompt || "",
          });
        }
        return;
      }
      if (act === "launch") dispatchRun();
      else if (act === "launch-council") dispatchCouncil();
      else if (act === "refresh") { loadCatalog(); loadRuns(); loadCouncils({ silent: true }); }
      else if (act === "select-run") { st.selectedRunId = id; st.lastLogLen = 0; render(); loadRunDetail(id); }
      else if (act === "select-council") { st.selectedCouncilId = id; render(); loadCouncilDetail(id); }
      else if (act === "cancel-run") cancelRun(id);
      else if (act === "cancel-council") cancelCouncil(id);
      else if (act === "export-council-md" || act === "export-council-sha") {
        const isSha = act === "export-council-sha";
        const url = `/api/cli-agents/councils/${encodeURIComponent(id)}/brief.md${isSha ? "?format=sha256" : ""}`;
        const fallback = isSha ? `${id}-brief.md.sha256` : `${id}-brief.md`;
        fetch(url, { method: "GET", credentials: "same-origin", cache: "no-store" })
          .then(async (resp) => {
            if (!resp.ok) {
              setFlash(`Council brief export failed (HTTP ${resp.status}).`, "error");
              render();
              return;
            }
            const blob = await resp.blob();
            const cd = String(resp.headers.get("Content-Disposition") || "");
            const m = cd.match(/filename="([A-Za-z0-9_.-]+)"/);
            const fn = m ? m[1] : fallback;
            const sha = String(resp.headers.get("X-Content-SHA256") || "");
            const bUrl = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = bUrl;
            a.download = fn;
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => { try { URL.revokeObjectURL(bUrl); } catch {} }, 1000);
            setFlash(`Downloaded ${fn}${sha ? ` (sha256:${sha.slice(0, 12)})` : ""} · integrity checksummed.`, "ok");
            if (showToast) showToast(`Exported ${fn}`);
            render();
          })
          .catch(() => { setFlash("Council brief export failed.", "error"); render(); });
      }
      else if (act === "open-case") {
        if (typeof switchPage === "function") switchPage("automations");
        try { window.dispatchEvent(new CustomEvent("cavalier:open-case", { detail: { caseId: id } })); } catch {}
      }
    });
    window.addEventListener("cavalier:open-cli-run", (e) => {
      const rid = e && e.detail && e.detail.runId ? String(e.detail.runId) : "";
      if (typeof switchPage === "function") switchPage("dispatch");
      const cliTab = document.querySelector('#runs-submodes [data-runs-tab="cli"]');
      if (cliTab) cliTab.click();
      st.rightMode = "runs";
      if (rid) { st.selectedRunId = rid; st.lastLogLen = 0; }
      loadCatalog();
      loadRuns();
      loadCouncils({ silent: true });
      if (rid) loadRunDetail(rid);
    });
    window.addEventListener("cavalier:open-council", (e) => {
      const cid = e && e.detail && e.detail.councilId ? String(e.detail.councilId) : "";
      if (typeof switchPage === "function") switchPage("dispatch");
      const cliTab = document.querySelector('#runs-submodes [data-runs-tab="cli"]');
      if (cliTab) cliTab.click();
      st.rightMode = "councils";
      if (cid) st.selectedCouncilId = cid;
      loadCatalog();
      loadCouncils();
      if (cid) loadCouncilDetail(cid);
    });
    render();
  }

  function refresh() {
    loadCatalog();
    loadRuns();
    loadCouncils({ silent: true });
  }

  return { bind, refresh, render, loadRuns, loadCatalog, loadCouncils };
}
