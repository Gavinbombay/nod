/* Cavalier CLI Agent Mission Runner (v64)
 * Bounded dispatch UI for read-only CLI deep dives, isolated git worktree patch diffs,
 * and Diffuser capability probes. Strict CSP, all dynamic text escaped, zero eval.
 */

const FALLBACK_AGENTS = [
  { id: "codex-luna-audit", label: "Codex Luna Audit", description: "Read-only security and code investigation", profiles: ["read_only"], available: true },
  { id: "codex-astra-architect", label: "Codex Astra Architect", description: "Read-only architecture and product synthesis", profiles: ["read_only"], available: true },
  { id: "cursor-ultra-inspect", label: "Cursor Ultra Inspect", description: "Read-only inspection or isolated worktree patch diff", profiles: ["read_only", "worktree_patch"], available: true },
  { id: "diffuser-fleet-probe", label: "Diffuser Capability Probe", description: "Bounded Diffuser fleet capability check with optional auto-wake", profiles: ["read_only"], available: true, supports_auto_wake: true },
];

const ACTIVE_STATUSES = new Set(["queued", "running", "waking", "starting"]);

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
  if (s === "completed" || s === "ok" || s === "succeeded") return "emerald";
  if (s === "running" || s === "queued" || s === "waking") return "cyan";
  if (s === "cancelled" || s === "canceled") return "amber";
  if (s === "failed" || s === "timed_out" || s === "error") return "red";
  return "muted";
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

function formatDiffLines(diffText, esc) {
  return String(diffText || "").split("\n").map((line) => {
    const cls = line.startsWith("+++") || line.startsWith("---")
      ? "cli-diff-meta"
      : line.startsWith("@@")
        ? "cli-diff-hunk"
        : line.startsWith("+")
          ? "cli-diff-add"
          : line.startsWith("-")
            ? "cli-diff-del"
            : "";
    return `<span class="cli-diff-line ${cls}">${esc(line)}</span>`;
  }).join("\n");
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
    selectedAgent: "codex-luna-audit",
    profile: "read_only",
    workspace: "",
    autoWake: false,
    timeoutSecs: 120,
    prompt: "",
    busy: false,
    flash: null,
    pollTimer: 0,
    bound: false,
  };

  function rootEl() { return $("runs-panel-cli"); }

  function setFlash(text, tone = "info") {
    st.flash = text ? { text, tone } : null;
  }

  function syncBadge() {
    const el = $("cnt-cli-runs");
    if (el) el.textContent = String(st.runs.length);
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
    const hasActive = st.runs.some((r) => ACTIVE_STATUSES.has(String(r.status || "").toLowerCase()));
    if (!hasActive) { stopPoll(); return; }
    if (st.pollTimer) return;
    st.pollTimer = setInterval(() => {
      if (!state.authenticated || document.hidden) return;
      loadRuns({ silent: true });
    }, 2500);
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
    const res = await api("/api/cli-agents/runs");
    if (res && res.ok && res.data) {
      st.runs = Array.isArray(res.data.runs) ? res.data.runs : [];
      syncBadge();
      if (!st.selectedRunId && st.runs.length) st.selectedRunId = String(st.runs[0].id || st.runs[0].run_id || "");
      ensurePoll();
      if (st.selectedRunId) {
        const cur = st.runs.find((r) => String(r.id || r.run_id || "") === st.selectedRunId);
        if (!st.details[st.selectedRunId] || (cur && ACTIVE_STATUSES.has(String(cur.status || "").toLowerCase()))) {
          await loadRunDetail(st.selectedRunId, { silent: true });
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
    st.busy = true;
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
        }
        st.prompt = "";
        setFlash(`Mission ${rid || "dispatched"} started (${ag.label || ag.id}).`, "ok");
        if (showToast) showToast(`CLI mission ${rid || "dispatched"} launched.`);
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

  function runDetailHtml() {
    const summary = st.runs.find((r) => String(r.id || r.run_id || "") === st.selectedRunId) || null;
    const run = st.details[st.selectedRunId] || summary;
    if (!run) {
      return `<div class="mc-empty"><strong>No CLI mission selected</strong><span>Launch a bounded read-only deep dive or isolated worktree patch to inspect logs and git diffs here.</span></div>`;
    }
    const rid = String(run.id || run.run_id || "");
    const status = String(run.status || "unknown");
    const active = ACTIVE_STATUSES.has(status.toLowerCase());
    const output = String(run.output || run.stdout || run.log || run.summary || "");
    const stderr = String(run.stderr || "");
    const diff = String(run.diff || run.git_diff || run.patch_diff || "");
    const dur = run.duration_ms != null ? `${(Number(run.duration_ms) / 1000).toFixed(1)}s` : (run.elapsed_secs != null ? `${Number(run.elapsed_secs).toFixed(1)}s` : "");
    const halted = Boolean(state.status && state.status.halted);
    return `<div class="cli-detail-card">
      <div class="cli-detail-head">
        <div>
          <div class="cli-detail-id mono">${esc(rid)}</div>
          <div class="cli-detail-meta mono">${esc(run.agent_id || "")} · ${esc(run.profile || "read_only")}${run.workspace_slug ? ` · ${esc(run.workspace_slug)}` : ""}${dur ? ` · ${esc(dur)}` : ""}</div>
        </div>
        <div class="cli-detail-badges">
          <span class="mc-badge is-${statusTone(status)} mono">${esc(status.toUpperCase())}</span>
          ${run.case_id ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="open-case" data-id="${esc(run.case_id)}">Dossier ${esc(run.case_id)}</button>` : ""}
          ${active ? `<button type="button" class="hw-btn hw-btn-sm" data-cli-act="cancel-run" data-id="${esc(rid)}" ${halted || st.busy ? "disabled" : ""}>Cancel</button>` : ""}
        </div>
      </div>
      ${run.prompt ? `<div class="cli-prompt-echo"><span class="mc-k mono">Prompt</span><div>${esc(run.prompt)}</div></div>` : ""}
      ${run.error ? `<div class="mc-auto-flash is-error">${esc(run.error)}</div>` : ""}
      <details class="mc-trace cli-receipt-box" open>
        <summary class="mono">Sanitized Output Log (${output.length} chars)</summary>
        <pre class="cli-log-pre mono">${output ? esc(output) : "No output captured yet."}${stderr ? `\n--- stderr ---\n${esc(stderr)}` : ""}</pre>
      </details>
      ${diff ? `<details class="mc-trace cli-receipt-box" open>
        <summary class="mono">Isolated Worktree Diff Receipt (${diff.length} bytes)</summary>
        <pre class="cli-diff-pre mono">${formatDiffLines(diff, esc)}</pre>
      </details>` : ""}
    </div>`;
  }

  function render() {
    const root = rootEl();
    if (!root) return;
    const ag = currentAgentObj();
    const canWorktree = agentSupportsWorktree(ag);
    const halted = Boolean(state.status && state.status.halted);
    const wsOptions = [
      `<option value="">${st.workspaces.length ? "None (fleet probe / default)" : "No configured workspaces"}</option>`,
      ...st.workspaces.map((w) => `<option value="${esc(w.slug)}"${w.slug === st.workspace ? " selected" : ""}>${esc(w.label)}</option>`),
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

    root.innerHTML = `<div class="cli-runner-grid">
      <div class="hud-stage cli-launch-pane">
        <div class="hud-head">
          <div>
            <h2 class="hud-title serif">CLI Agent Mission Runner</h2>
            <div class="hud-stage-sub mono">Bounded shell=False lanes · Read-only or isolated worktree diff</div>
          </div>
          <button type="button" class="hw-btn hw-btn-sm" data-cli-act="refresh">Refresh</button>
        </div>
        <div class="bay-scroll hud-stage-body cli-form-body">
          ${st.flash ? `<div class="mc-auto-flash is-${esc(st.flash.tone)}" role="status">${esc(st.flash.text)}</div>` : ""}
          <div class="field-group">
            <label class="field-label" for="cli-agent-select">Agent Lane</label>
            <select id="cli-agent-select" class="mfd-input mono">
              ${st.agents.map((a) => `<option value="${esc(a.id)}"${a.id === ag.id ? " selected" : ""}>${esc(a.label || a.id)}${a.available === false ? " (unavailable)" : ""}</option>`).join("")}
            </select>
            <div class="mc-note">${esc(ag.description || "")}</div>
          </div>
          <div class="field-group">
            <span class="field-label">Execution Profile</span>
            <div class="cli-profile-seg" role="radiogroup" aria-label="Execution profile">
              <button type="button" role="radio" class="cli-prof-btn${st.profile === "read_only" ? " is-active" : ""}" aria-checked="${st.profile === "read_only"}" data-cli-profile="read_only">Read-Only Deep Dive</button>
              <button type="button" role="radio" class="cli-prof-btn${st.profile === "worktree_patch" ? " is-active" : ""}" aria-checked="${st.profile === "worktree_patch"}" data-cli-profile="worktree_patch" ${canWorktree ? "" : "disabled"} title="${canWorktree ? "Runs inside an ephemeral detached git worktree and captures a bounded git diff" : "Selected lane is read-only"}">Isolated Worktree Patch</button>
            </div>
          </div>
          <div class="form-row-2">
            <div class="field-group">
              <label class="field-label" for="cli-workspace-select">Workspace</label>
              <select id="cli-workspace-select" class="mfd-input mono">${wsOptions}</select>
            </div>
            <div class="field-group">
              <label class="field-label" for="cli-timeout-select">Timeout</label>
              <select id="cli-timeout-select" class="mfd-input mono">
                <option value="60"${Number(st.timeoutSecs) === 60 ? " selected" : ""}>60s</option>
                <option value="120"${Number(st.timeoutSecs) === 120 ? " selected" : ""}>120s</option>
                <option value="240"${Number(st.timeoutSecs) === 240 ? " selected" : ""}>240s</option>
              </select>
            </div>
          </div>
          <label class="cli-check-row">
            <input type="checkbox" id="cli-autowake"${st.autoWake ? " checked" : ""}>
            <span>Auto-Wake GPU via Diffuser Powerd if required</span>
          </label>
          <div class="field-group">
            <label class="field-label" for="cli-prompt-input">Mission Prompt</label>
            <textarea id="cli-prompt-input" class="mfd-textarea" rows="5" placeholder="Audit the Wake-on-LAN boundary or propose a focused worktree patch...">${esc(st.prompt)}</textarea>
          </div>
          <div class="cli-launch-foot">
            <button type="button" id="btn-cli-launch" class="hw-btn hw-btn-primary" data-cli-act="launch" ${halted || st.busy ? "disabled" : ""}>${st.busy ? "Launching..." : "Launch Mission"}</button>
            <span class="mc-note mono">${halted ? "HALT active: dispatch blocked (423)" : "Operator PIN enforced · Max 2 concurrent runs"}</span>
          </div>
        </div>
      </div>

      <div class="hud-stage cli-runs-pane">
        <div class="hud-head">
          <div>
            <h2 class="hud-title serif">Missions &amp; Receipts</h2>
            <div class="hud-stage-sub mono">${st.runs.length} recorded run${st.runs.length === 1 ? "" : "s"}</div>
          </div>
          <button type="button" class="hw-btn hw-btn-sm" data-cli-act="refresh">Sync</button>
        </div>
        <div class="bay-scroll hud-stage-body cli-runs-body">
          <div class="cli-runs-list">${runsHtml}</div>
          <div class="cli-detail-wrap">${runDetailHtml()}</div>
        </div>
      </div>
    </div>`;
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
      } else if (e.target.id === "cli-timeout-select") {
        st.timeoutSecs = Number(e.target.value) || 120;
      } else if (e.target.id === "cli-autowake") {
        st.autoWake = Boolean(e.target.checked);
      }
    });
    root.addEventListener("input", (e) => {
      if (e.target.id === "cli-prompt-input") st.prompt = e.target.value;
    });
    root.addEventListener("click", (e) => {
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
      if (act === "launch") dispatchRun();
      else if (act === "refresh") { loadCatalog(); loadRuns(); }
      else if (act === "select-run") { st.selectedRunId = id; render(); loadRunDetail(id); }
      else if (act === "cancel-run") cancelRun(id);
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
      if (rid) st.selectedRunId = rid;
      loadCatalog();
      loadRuns();
      if (rid) loadRunDetail(rid);
    });
    render();
  }

  function refresh() {
    loadCatalog();
    loadRuns();
  }

  return { bind, refresh, render, loadRuns, loadCatalog };
}
