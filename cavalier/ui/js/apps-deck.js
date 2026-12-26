import { getPersona } from "/js/persona-store.js?v=104";
/* Cavalier MFD: Apps Command Deck (v26 REQ-15)
 * GitHub repository grid (read-only audit / issues handoff into Chat) and the n8n
 * cavalier-safe one-click trigger deck. HALT-aware; never pushes, posts or approves.
 *
 * v29 REQ-18: extracted verbatim from app.js into a zero-build ES module. app.js stays the
 * coordinator: it calls createAppsDeck(ctx) once with the shared state, the F0 telemetry hooks and
 * the cross-bay helpers it owns, then uses the returned functions under their original names.
 * Every DOM id, data-* hook and toast string is unchanged.
 */
export function createAppsDeck(ctx) {
  const {
    state, $, esc, api, relAge, showToast, subscribe, openChatWithContext, openN8nTab,
  } = ctx;
  const copyText = typeof ctx.copyText === "function" ? ctx.copyText : null;
  const jumpToBay = typeof ctx.jumpToBay === "function" ? ctx.jumpToBay : () => {};

  /* ============================================================
   * v38 Pass 21: CORE FABRIC STRIP (Apps > Connected)
   * Four live health cards built only from the /api/status subsystems Cavalier already
   * polls (status, latency_ms, age_secs). Nothing is invented: a card with no latency shows
   * its freshness age, an unreported subsystem shows Offline. Click jumps to the matching bay.
   * ============================================================ */
  const FABRIC = [
    { key: "NOD", name: "Nod", bay: "chat", bayLabel: "Chat" },
    { key: "DIFFUSER", name: "Diffuser", bay: "fleet", bayLabel: "Fleet" },
    { key: "THALADEX", name: "Thaladex", bay: "memory", bayLabel: "Memory" },
    { key: "STREAMLINE", name: "Streamline", bay: "timeline", bayLabel: "Timeline" },
  ];
  const FABRIC_STATUS = {
    ONLINE: { cls: "is-on", label: "Online" },
    DEGRADED: { cls: "is-deg", label: "Degraded" },
    STALE: { cls: "is-deg", label: "Stale" },
  };

  function fabricAge(secs) {
    const n = Math.max(0, Math.round(Number(secs) || 0));
    if (n < 60) return `${n}s ago`;
    if (n < 3600) return `${Math.floor(n / 60)}m ago`;
    return `${Math.floor(n / 3600)}h ago`;
  }

  function fabricActive(f, st) {
    if (f.key === "DIFFUSER") {
      const diff = st.diffuser || {};
      if (diff.online) {
        const lanes = Number(diff.active_workers || 0);
        return `${lanes} lane${lanes === 1 ? "" : "s"} accepting`;
      }
    }
    return `Open ${f.bayLabel}`;
  }

  function renderCoreFabric() {
    const grid = $("core-fabric-grid");
    const meta = $("core-fabric-meta");
    if (!grid) return;
    const st = state.status;
    if (!st) {
      if (meta) meta.textContent = "Waiting for live status...";
      if (!grid.childElementCount) {
        grid.innerHTML = FABRIC.map((f) => `<div class="fabric-card is-pending"><span class="fabric-dot" aria-hidden="true"></span><span class="fabric-name">${esc(f.name)}</span><span class="fabric-metric mono">--</span></div>`).join("");
      }
      return;
    }
    const subs = st.subsystems || {};
    const elapsed = state.statusFetchedAt ? Math.max(0, Math.round((Date.now() - state.statusFetchedAt) / 1000)) : 0;
    let online = 0;
    grid.innerHTML = FABRIC.map((f) => {
      const s = subs[f.key] || null;
      const code = s ? String(s.status || "OFFLINE") : "OFFLINE";
      const tone = FABRIC_STATUS[code] || { cls: "is-off", label: code === "OFFLINE" ? "Offline" : code.charAt(0) + code.slice(1).toLowerCase() };
      if (code === "ONLINE") online++;
      const lat = s && s.latency_ms != null && isFinite(Number(s.latency_ms)) ? Math.round(Number(s.latency_ms)) : null;
      const age = s && s.age_secs != null ? Number(s.age_secs) + elapsed : null;
      const metric = !s ? "no signal" : lat !== null && code !== "OFFLINE" ? `${lat} ms` : age !== null ? fabricAge(age) : "--";
      const fresh = s && age !== null && lat !== null ? ` · ${fabricAge(age)}` : "";
      const label = `${f.name}: ${tone.label}, ${metric}${fresh}. Open ${f.bayLabel}.`;
      return `<button type="button" class="fabric-card ${tone.cls}" data-fabric-jump="${esc(f.bay)}" aria-label="${esc(label)}" title="${esc(label)}">
        <span class="fabric-top"><span class="fabric-dot" aria-hidden="true"></span><span class="fabric-name">${esc(f.name)}</span><span class="fabric-state mono">${esc(tone.label)}</span></span>
        <span class="fabric-metric mono">${esc(metric)}<span class="fabric-fresh">${esc(fresh)}</span></span>
        <span class="fabric-active mono">${esc(fabricActive(f, st))}<span class="chev chev-right" aria-hidden="true"></span></span>
      </button>`;
    }).join("");
    if (meta) meta.textContent = `${online}/${FABRIC.length} online${st.halted ? " · HALT engaged" : ""}`;
  }

  /* ============================================================
   * v26 REQ-15: APPS COMMAND DECK (GitHub repos + n8n safe trigger)
   * ============================================================ */
  const appsDeck = { gh: null, ghFilter: "all", ghLoading: false, n8n: null, n8nLoading: false, running: new Set() };
  const N8N_SAFE_TIP = "Add tag 'cavalier-safe' in n8n to enable one-click trigger";

  function deckIsHalted() {
    return Boolean(state.status && state.status.halted);
  }

  function renderGithubDeck() {
    const grid = $("gh-repo-grid");
    const meta = $("gh-deck-meta");
    if (!grid || !meta) return;
    const d = appsDeck.gh;
    if (!d) {
      meta.textContent = appsDeck.ghLoading ? "Loading repositories..." : "Repositories not loaded yet.";
      grid.innerHTML = "";
      return;
    }
    if (!d.online) {
      meta.textContent = "GitHub bridge offline. Refresh to retry.";
      grid.innerHTML = `<div class="deck-empty">GitHub repositories are unavailable right now${d.error ? ` (${esc(d.error)})` : ""}.</div>`;
      return;
    }
    const repos = (d.repos || []).filter((r) => appsDeck.ghFilter === "all" || r.visibility === appsDeck.ghFilter);
    const pub = (d.repos || []).filter((r) => r.visibility === "PUBLIC").length;
    const priv = (d.repos || []).length - pub;
    meta.textContent = `${(d.repos || []).length} repos · ${pub} public · ${priv} private${d.cached ? " · cached" : ""}`;
    if (!repos.length) {
      grid.innerHTML = `<div class="deck-empty">No ${appsDeck.ghFilter === "all" ? "" : appsDeck.ghFilter.toLowerCase() + " "}repositories to show.</div>`;
      return;
    }
    grid.innerHTML = repos.map((r) => {
      const isPub = r.visibility === "PUBLIC";
      const stats = [
        r.language ? esc(r.language) : "",
        `Stars ${Number(r.stars) || 0}`,
        `Forks ${Number(r.forks) || 0}`,
        r.updated_at ? `Updated ${esc(relAge(r.updated_at))}` : "",
        r.archived ? "Archived" : "",
      ].filter(Boolean).map((s) => `<span>${s}</span>`).join("");
      return `<article class="deck-card${r.archived ? " is-archived" : ""}">
        <div class="deck-card-top">
          <span class="deck-card-name" title="${esc(r.name)}">${esc(r.name)}</span>
          <span class="vis-pill mono${isPub ? " is-public" : ""}">${isPub ? "PUBLIC" : "PRIVATE"}</span>
        </div>
        <div class="deck-card-desc">${esc(r.description || "No description yet.")}</div>
        <div class="deck-card-stats mono">${stats}</div>
        <div class="deck-card-actions">
          <button type="button" class="hw-btn hw-btn-sm hw-btn-champagne" data-gh-act="audit" data-gh-repo="${esc(r.name)}">Audit Repo</button>
          <button type="button" class="hw-btn hw-btn-sm" data-gh-act="issues" data-gh-repo="${esc(r.name)}">Issues</button>
          <a class="hw-btn hw-btn-sm" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer" title="Open on GitHub">GitHub ↗</a>
        </div>
      </article>`;
    }).join("");
  }

  async function loadGithubDeck(force = false) {
    if (appsDeck.ghLoading) return;
    appsDeck.ghLoading = true;
    if (!appsDeck.gh) renderGithubDeck();
    try {
      const { ok, data } = await api("/api/apps/github" + (force ? "?refresh=1" : ""));
      appsDeck.gh = ok && data ? data : { online: false, repos: [], error: (data && data.error) || "request_failed" };
    } catch (_) {
      // locked or network error: leave the previous snapshot
    } finally {
      appsDeck.ghLoading = false;
      renderGithubDeck();
    }
  }

  function githubChatAction(act, repo) {
    if (!repo) return;
    if (act === "audit") {
      openChatWithContext({
        kind: "github_repo",
        label: `Audit ${repo}`,
        returnPage: "apps",
        placeholder: `Press Enter to audit ${(getPersona().github_owner || 'owner')}/${repo}, or add focus notes...`,
        promptPrefix: `[GITHUB REPO AUDIT: ${(getPersona().github_owner || 'owner')}/${repo}. Run the github_audit_repo_checklist tool on repo "${repo}" and summarize pass/fail items against github-repo-design with the top 3 fixes. Read-only: do not push, open PRs, or post anything.]\n`,
      });
    } else {
      openChatWithContext({
        kind: "github_repo",
        label: `Issues on ${repo}`,
        returnPage: "apps",
        placeholder: `Press Enter to review open issues and PRs on ${(getPersona().github_owner || 'owner')}/${repo}...`,
        promptPrefix: `[GITHUB ISSUES REVIEW: ${(getPersona().github_owner || 'owner')}/${repo}. Use github_list_issues for kind "issue" and kind "pr" (state open) on repo "${repo}" and summarize what needs attention first. Read-only: any reply drafts go to 1 Comms for approval, never post directly.]\n`,
      });
    }
  }

  function renderN8nDeck() {
    const grid = $("n8n-wf-grid");
    const meta = $("n8n-deck-meta");
    const chip = $("n8n-chip");
    if (!grid || !meta || !chip) return;
    const d = appsDeck.n8n;
    if (!d) {
      chip.textContent = "--";
      chip.className = "deck-chip mono";
      meta.textContent = appsDeck.n8nLoading ? "Loading workflows..." : "Workflows not loaded yet.";
      grid.innerHTML = "";
      return;
    }
    chip.textContent = d.online ? "LIVE" : "OFFLINE";
    chip.className = `deck-chip mono ${d.online ? "is-live" : "is-off"}`;
    const wfs = d.workflows || [];
    const halted = deckIsHalted();
    const safeCount = wfs.filter((w) => w.cavalier_safe).length;
    meta.textContent = d.online
      ? `${wfs.length} workflow${wfs.length === 1 ? "" : "s"} · ${safeCount} cavalier-safe${halted ? " · HALT engaged, triggers blocked" : ""}`
      : "n8n is offline on the NUC.";
    if (!d.online) {
      grid.innerHTML = `<div class="deck-empty"><span>n8n is not responding right now.</span><button type="button" class="hw-btn hw-btn-sm" data-n8n-open="1">Open n8n</button></div>`;
      return;
    }
    if (!wfs.length) {
      const why = d.source === "none" ? " Cavalier has no read access to workflow metadata yet." : "";
      grid.innerHTML = `<div class="deck-empty"><span>n8n is online with no workflows configured yet.${esc(why)}</span><button type="button" class="hw-btn hw-btn-sm hw-btn-champagne" data-n8n-open="1">Open n8n</button></div>`;
      return;
    }
    grid.innerHTML = wfs.map((w) => {
      const running = appsDeck.running.has(w.id);
      const canRun = w.cavalier_safe && !halted && !running;
      const tip = !w.cavalier_safe ? N8N_SAFE_TIP : halted ? "HALT is engaged; release HALT to trigger workflows" : "Trigger this workflow now";
      const tags = (w.tags || []).map((t) => `<span class="wf-tag mono${t.toLowerCase() === "cavalier-safe" ? " is-safe" : ""}">${esc(t)}</span>`).join("");
      return `<article class="deck-card">
        <div class="deck-card-top">
          <span class="wf-led${w.active ? " is-on" : ""}" title="${w.active ? "Active" : "Inactive"}"></span>
          <span class="deck-card-name" title="${esc(w.name)}">${esc(w.name)}</span>
        </div>
        <div class="wf-tags">${tags || `<span class="wf-tag mono">untagged</span>`}</div>
        <div class="deck-card-stats mono"><span>${w.active ? "Active" : "Inactive"}</span>${w.updated_at ? `<span>Updated ${esc(relAge(w.updated_at))}</span>` : ""}</div>
        <div class="deck-card-actions">
          <span title="${esc(tip)}"><button type="button" class="hw-btn hw-btn-sm hw-btn-champagne" data-n8n-run="${esc(w.id)}" ${canRun ? "" : "disabled"} aria-label="Run ${esc(w.name)}">${running ? "Running..." : "Run"}</button></span>
        </div>
      </article>`;
    }).join("");
  }

  async function loadN8nDeck() {
    if (appsDeck.n8nLoading) return;
    appsDeck.n8nLoading = true;
    if (!appsDeck.n8n) renderN8nDeck();
    try {
      const { ok, data } = await api("/api/apps/n8n");
      appsDeck.n8n = ok && data ? data : { online: false, workflows: [] };
    } catch (_) {
      // locked or network error
    } finally {
      appsDeck.n8nLoading = false;
      renderN8nDeck();
    }
  }

  async function runN8nWorkflow(wid) {
    const wf = ((appsDeck.n8n && appsDeck.n8n.workflows) || []).find((w) => w.id === wid);
    if (!wf || !wf.cavalier_safe || deckIsHalted() || appsDeck.running.has(wid)) return;
    appsDeck.running.add(wid);
    renderN8nDeck();
    try {
      const { ok, status, data } = await api("/api/apps/n8n/trigger", { method: "POST", body: { workflow_id: wid } });
      if (ok) showToast(`n8n workflow "${wf.name}" triggered.`);
      else if (status === 423) showToast("HALT is engaged. Release HALT before triggering workflows.", true);
      else if (status === 403) showToast(N8N_SAFE_TIP + ".", true);
      else showToast((data && (data.message || data.error)) || `Trigger failed (HTTP ${status}).`, true);
    } catch (_) {
      // locked
    } finally {
      appsDeck.running.delete(wid);
      renderN8nDeck();
    }
  }

  function loadAppsDeck(force = false) {
    loadGithubDeck(force);
    loadN8nDeck();
    loadFocus();
    loadUpdates(force);
  }

  /* v46 Projects board, Updates watchdog, and the MCP diet pill. */
  const focusState = { data: null, loading: false, saving: false };
  const updateState = { data: null, loading: false, running: "" };
  const LANE_LABEL = {
    active: "Active",
    blocked: "Blocked on Me",
    next: "Up Next",
    watching: "Watching",
    shipped: "Shipped",
  };
  const LANE_ORDER = ["active", "blocked", "next", "watching", "shipped"];

  function paintMcpDiet(data) {
    const el = $("mcp-diet-pill");
    if (!el) return;
    const mode = data && data.mcp_mode;
    const count = data && data.exposed_tool_count;
    if (mode === "compact" && Number(count) === 6) {
      el.textContent = "MCP Context Diet: 6 facade tools · B70 Ready";
      return;
    }
    if (mode && count != null) {
      el.textContent = `MCP Context Diet: ${count} tools · ${mode}`;
      return;
    }
    el.textContent = "MCP Context Diet: 6 facade tools · B70 Ready";
  }

  function stageLine(p) {
    const s = p.stages || {};
    return ["D", "I", "T", "A", "L"].map((k) => `${k} ${Number(s[k] || 0)}`).join(" / ");
  }

  /* v49: D / I / T / A / L stage chips (real Streamline counts only; a zero stage reads dim). */
  const STAGE_NAME = { D: "Design", I: "Implement", T: "Test", A: "Accept", L: "Lessons" };
  function stageChips(p) {
    const s = p.stages || {};
    return `<div class="proj-stages" role="list" aria-label="Streamline stages">${["D", "I", "T", "A", "L"].map((k) => {
      const n = Number(s[k] || 0);
      return `<span class="proj-stage${n > 0 ? " is-on" : ""}" role="listitem" title="${esc(`${STAGE_NAME[k]}: ${n}`)}"><b>${k}</b><span class="mono">${Number.isFinite(n) ? n : "--"}</span></span>`;
    }).join("")}</div>`;
  }

  function kickoffText(p) {
    return [
      `AGY kickoff: ${p.title || p.project_id}`,
      `Project: ${p.project_id}`,
      `Lane: ${p.lane}  Priority: ${p.priority}  Owner: ${p.owner_lane}`,
      `Streamline state: ${p.state || "unknown"}`,
      `Stages: ${stageLine(p)}`,
      p.blocker ? `Blocker: ${p.blocker}` : "Blocker: none",
      "Rules: one primary bet plus one secondary track. Subtract before adding. Ship finished output.",
    ].join("\n");
  }

  function renderProjects() {
    const root = $("projects-board");
    const meta = $("projects-meta");
    if (!root) return;
    const d = focusState.data;
    if (!d) {
      root.innerHTML = `<div class="mono muted">${focusState.loading ? "Loading the priority board..." : "Projects not loaded yet."}</div>`;
      return;
    }
    const health = d.focus_health || {};
    if (meta) {
      meta.textContent = d.streamline_online
        ? `${(d.projects || []).length} projects · WIP ${Number(health.active_count || 0)} / ${Number(health.wip_cap || 2)}`
        : "Streamline project list is unavailable";
      meta.classList.toggle("is-over-cap", Boolean(health.wip_over_cap));
    }
    const nudges = (health.nudges || []).map((n) => `<p class="focus-nudge">${esc(n)}</p>`).join("");
    const lanes = LANE_ORDER.map((lane) => {
      const rows = (d.projects || []).filter((p) => p.lane === lane);
      const body = rows.length
        ? rows.map((p) => `<div class="proj-row" data-lane="${esc(lane)}">
            <div class="proj-main">
              <div class="proj-title-row">
                <span class="proj-title">${esc(p.title || p.project_id)}</span>
                ${lane === "active" ? `<span class="proj-wip-pill mono" title="Counts toward the WIP cap">WIP</span>` : ""}
                ${p.priority ? `<span class="proj-prio mono" data-prio="${esc(p.priority)}">${esc(p.priority)}</span>` : ""}
              </div>
              ${stageChips(p)}
              <span class="proj-meta mono">${esc(p.state || "")}${p.blocker ? ` · ${esc(p.blocker)}` : ""}</span>
            </div>
            <div class="proj-controls">
              <select data-proj-field="priority" data-proj-id="${esc(p.project_id)}" aria-label="Priority for ${esc(p.title || p.project_id)}">
                ${["P0", "P1", "P2"].map((v) => `<option value="${v}"${p.priority === v ? " selected" : ""}>${v}</option>`).join("")}
              </select>
              <select data-proj-field="lane" data-proj-id="${esc(p.project_id)}" aria-label="Lane for ${esc(p.title || p.project_id)}">
                ${LANE_ORDER.map((v) => `<option value="${v}"${p.lane === v ? " selected" : ""}>${esc(LANE_LABEL[v])}</option>`).join("")}
              </select>
              <button type="button" class="hw-btn hw-btn-sm" data-kickoff="${esc(p.project_id)}">Copy AGY Kickoff</button>
            </div>
          </div>`).join("")
        : `<div class="mono muted">Nothing in this lane.</div>`;
      return `<section class="focus-lane"><h3 class="focus-lane-title">${esc(LANE_LABEL[lane])}</h3>${body}</section>`;
    }).join("");
    const reports = Array.isArray(d.agy_reports) ? d.agy_reports : [];
    const reportsHtml = `<section class="agy-reports-section">
      <h3 class="focus-lane-title">AGY Progress Reports <span class="mono" style="opacity:0.75">(${reports.length})</span></h3>
      ${reports.length ? `<div class="agy-report-list">${reports.slice(0, 8).map((r) => `<article class="agy-report-card">
        <div class="agy-report-head">
          <span class="agy-report-title">${esc(r.title || r.filename || "AGY Report")}</span>
          <span class="agy-report-date mono">${esc(r.date || "")}</span>
        </div>
        ${r.filename && r.filename !== r.title ? `<div class="agy-report-file mono">${esc(r.filename)}</div>` : ""}
        <div class="agy-report-summary">${esc(r.summary || "")}</div>
      </article>`).join("")}</div>` : `<div class="mono muted">No recent AGY progress reports found.</div>`}
    </section>`;
    root.innerHTML = `${nudges}${lanes}${reportsHtml}`;
    renderArenaQuickCard();
  }

  const arenaState = { data: null, loading: false, running: false };

  function renderArenaQuickCard() {
    const el = $("arena-quick-card");
    if (!el) return;
    const d = arenaState.data;
    if (!d) {
      el.innerHTML = `<div class="arena-qc-head"><span class="arena-qc-title">Benchmark Arena</span><span class="mono muted">${arenaState.loading ? "Loading..." : "Idle"}</span></div>`;
      return;
    }
    const online = Boolean(d.online);
    const suites = Array.isArray(d.suites) ? d.suites : [];
    const engines = Array.isArray(d.engines) ? d.engines : [];
    const runs = Array.isArray(d.recent_runs) ? d.recent_runs : [];
    const lb = Array.isArray(d.leaderboard) ? d.leaderboard : [];
    const top = lb[0] ? String(lb[0].model || lb[0].engine || lb[0].name || "Top entry") : "No entries";
    const halted = deckIsHalted();
    const firstSuite = suites[0] ? String(suites[0].id || suites[0].suite_id || suites[0].name || "smoke") : "smoke";
    el.innerHTML = `<div class="arena-qc-head">
      <div class="arena-qc-title">
        <span class="led-dot ${online ? "is-pass" : "is-warn"}"></span>
        <span>GB Benchmark Arena</span>
        <span class="pill mono">${online ? "ONLINE" : "OFFLINE"}</span>
      </div>
      <div class="arena-qc-actions">
        <button type="button" class="hw-btn hw-btn-sm" data-arena-act="inspect">Inspect in Chat</button>
        <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-arena-act="run" data-arena-suite="${esc(firstSuite)}" ${(!online || halted || arenaState.running) ? "disabled" : ""}>${arenaState.running ? "Starting..." : "Run Suite"}</button>
      </div>
    </div>
    <div class="arena-qc-stats">
      <div class="arena-qc-stat"><span class="arena-qc-k">Suites</span><span class="arena-qc-v mono">${suites.length}</span></div>
      <div class="arena-qc-stat"><span class="arena-qc-k">Engines</span><span class="arena-qc-v mono">${engines.length}</span></div>
      <div class="arena-qc-stat"><span class="arena-qc-k">Recent Runs</span><span class="arena-qc-v mono">${runs.length}</span></div>
      <div class="arena-qc-stat"><span class="arena-qc-k">Leader</span><span class="arena-qc-v mono">${esc(top)}</span></div>
    </div>`;
  }

  async function loadArenaSummary() {
    if (!state.authenticated) return;
    if (arenaState.loading) return;
    arenaState.loading = true;
    renderArenaQuickCard();
    try {
      const { ok, data } = await api("/api/arena/summary");
      if (ok && data) arenaState.data = data;
    } catch (_) {
      // locked or offline
    } finally {
      arenaState.loading = false;
      renderArenaQuickCard();
    }
  }

  async function triggerArenaRun(suiteId) {
    if (arenaState.running || deckIsHalted()) return;
    arenaState.running = true;
    renderArenaQuickCard();
    try {
      const { ok, data } = await api("/api/arena/run", {
        method: "POST",
        body: { suite_id: suiteId || "smoke", family: "llm", gate_level: 1 },
      });
      if (ok && data && data.ok) {
        showToast("Benchmark Arena run queued.");
        await loadArenaSummary();
      } else {
        showToast((data && (data.message || data.error)) || "Arena run could not start.", true);
      }
    } catch (_) {
      showToast("Arena run request failed.", true);
    } finally {
      arenaState.running = false;
      renderArenaQuickCard();
    }
  }

  async function loadFocus() {
    if (!state.authenticated) return;
    if (focusState.loading) return;
    focusState.loading = true;
    if (!focusState.data) renderProjects();
    try {
      let res = await api("/api/projects/board").catch(() => null);
      if (!res || !res.ok || !res.data) res = await api("/api/focus");
      if (res && res.ok && res.data) focusState.data = res.data;
    } catch (_) {
      // locked or offline
    } finally {
      focusState.loading = false;
      renderProjects();
    }
    loadArenaSummary();
  }

  async function saveProject(id, field, value) {
    const row = ((focusState.data && focusState.data.projects) || []).find((p) => p.project_id === id);
    if (!row || focusState.saving) return;
    focusState.saving = true;
    const body = {
      lane: field === "lane" ? value : row.lane,
      priority: field === "priority" ? value : row.priority,
      owner_lane: row.owner_lane || "agy",
      blocker: row.blocker || "",
    };
    try {
      const { ok, data } = await api(`/api/focus/projects/${encodeURIComponent(id)}`, { method: "POST", body });
      if (ok) await loadFocus();
      else showToast((data && data.message) || "Could not save that lane.", true);
    } catch (_) {
      showToast("Could not save that lane.", true);
    } finally {
      focusState.saving = false;
    }
  }

  function renderUpdates() {
    const root = $("updates-board");
    const meta = $("updates-meta");
    if (!root) return;
    const d = updateState.data;
    paintMcpDiet(d);
    if (!d) {
      root.innerHTML = `<div class="mono muted">${updateState.loading ? "Loading the update watch..." : "Updates not loaded yet."}</div>`;
      return;
    }
    const halted = deckIsHalted();
    if (meta) meta.textContent = d.cached ? "Cached scan · refresh to look again" : "Fresh scan";
    const tier1 = (d.tier1 || []).map((row) => {
      const ver = row.installed ? row.installed : "not reachable";
      const latest = row.latest ? ` · latest ${row.latest}` : "";
      const drift = row.drift === true ? " · update available" : row.drift === false ? " · current" : "";
      const running = updateState.running === row.id;
      const btn = row.runnable
        ? `<button type="button" class="hw-btn hw-btn-sm hw-btn-champagne" data-upd-run="${esc(row.id)}" ${halted || running ? "disabled" : ""}>${running ? "Updating..." : "Update"}</button>`
        : `<span class="mono muted">Check only</span>`;
      return `<div class="upd-row">
        <div class="upd-main"><span class="upd-name">${esc(row.label)}</span><span class="upd-meta mono">${esc(ver)}${esc(latest)}${esc(drift)}</span></div>
        <div class="upd-actions">${btn}</div>
      </div>`;
    }).join("");
    const t2 = d.tier2 || {};
    const n8n = t2.n8n || {};
    const nod = t2.cavalier_nod || {};
    const n8nLine = n8n.installed
      ? `${n8n.installed}${n8n.latest ? ` installed, registry ${n8n.latest}` : ""}${n8n.drift ? " · drift" : n8n.drift === false ? " · matched" : ""}`
      : "version not readable";
    const services = (t2.services || []).map((s) => {
      const note = s.attention ? " · needs a look" : "";
      return `<div class="upd-row"><div class="upd-main"><span class="upd-name">${esc(s.label)}</span><span class="upd-meta mono">${esc(s.state || "unknown")}${esc(note)}</span></div></div>`;
    }).join("");
    const plan = (t2.guided_plan || []).map((step) => `<div class="upd-row"><span class="upd-meta">${esc(step)}</span></div>`).join("");
    const disk = (d.hygiene && d.hygiene.disk) || {};
    const tmp = (d.hygiene && d.hygiene.tmp_staging) || {};
    const diskLine = disk.pct == null ? "Disk reading unavailable" : `${disk.pct}% used · ${disk.free_gib} GiB free${disk.warn ? " · at or above 80%" : ""}`;
    const tmpLine = `${Number(tmp.count || 0)} folder${Number(tmp.count) === 1 ? "" : "s"} · ${Number(tmp.total_mib || 0)} MiB${tmp.partial ? " · partial walk" : ""}`;
    root.innerHTML = `
      <section class="upd-plate"><h3 class="upd-plate-title">Tier 1 CLIs</h3>${tier1 || '<div class="mono muted">No CLI readings.</div>'}${halted ? '<p class="focus-nudge">HALT is engaged. The Update button stays locked.</p>' : ""}</section>
      <section class="upd-plate"><h3 class="upd-plate-title">Tier 2 Services</h3>
        <div class="upd-row"><div class="upd-main"><span class="upd-name">n8n</span><span class="upd-meta mono">${esc(n8nLine)}</span></div></div>
        <div class="upd-row"><div class="upd-main"><span class="upd-name">Cavalier Nod</span><span class="upd-meta mono">${esc(nod.installed || "version not readable")} · ${esc(nod.state || "unknown")}</span></div></div>
        ${services}
        ${plan}
      </section>
      <section class="upd-plate"><h3 class="upd-plate-title">System Hygiene</h3>
        <div class="upd-row"><div class="upd-main"><span class="upd-name">NUC disk</span><span class="upd-meta mono">${esc(diskLine)}</span></div></div>
        <div class="upd-row"><div class="upd-main"><span class="upd-name">/tmp staging</span><span class="upd-meta mono">${esc(tmpLine)}</span></div></div>
      </section>`;
  }

  async function loadUpdates(force = false) {
    if (updateState.loading) return;
    updateState.loading = true;
    if (!updateState.data) renderUpdates();
    try {
      const { ok, data } = await api("/api/apps/updates" + (force ? "?refresh=1" : ""));
      if (ok && data) updateState.data = data;
    } catch (_) {
      // locked or offline
    } finally {
      updateState.loading = false;
      renderUpdates();
    }
  }

  async function runSafeUpdate(id) {
    if (!id || updateState.running || deckIsHalted()) {
      if (deckIsHalted()) showToast("HALT is engaged. Release HALT before a CLI update.", true);
      return;
    }
    updateState.running = id;
    renderUpdates();
    try {
      const { ok, status, data } = await api("/api/apps/updates/run", { method: "POST", body: { target: id } });
      if (status === 423) showToast("HALT is engaged. Release HALT before a CLI update.", true);
      else if (ok) showToast(`${id} update finished.`);
      else showToast((data && (data.message || data.error)) || "Update did not run.", true);
    } catch (_) {
      showToast("Update did not run.", true);
    } finally {
      updateState.running = "";
      await loadUpdates(true);
    }
  }

  function openAppsTab(tab) {
    const btn = document.querySelector(`#apps-submodes [data-apps-tab="${tab}"]`);
    if (btn) btn.click();
    if (tab === "projects") loadFocus();
    if (tab === "updates" || tab === "trust") loadUpdates(false);
  }

  function bindAppsDeckEvents() {
    const ghDeck = $("gh-deck");
    if (ghDeck) {
      ghDeck.addEventListener("click", (e) => {
        const f = e.target.closest("[data-gh-filter]");
        if (f) {
          appsDeck.ghFilter = f.getAttribute("data-gh-filter");
          ghDeck.querySelectorAll("[data-gh-filter]").forEach((b) => b.classList.toggle("is-active", b === f));
          renderGithubDeck();
          return;
        }
        const a = e.target.closest("[data-gh-act]");
        if (a) githubChatAction(a.getAttribute("data-gh-act"), a.getAttribute("data-gh-repo"));
      });
    }
    if ($("btn-gh-refresh")) $("btn-gh-refresh").addEventListener("click", () => loadGithubDeck(true));
    if ($("btn-n8n-refresh")) $("btn-n8n-refresh").addEventListener("click", () => loadN8nDeck());
    if ($("btn-n8n-open")) $("btn-n8n-open").addEventListener("click", openN8nTab);
    const n8nDeck = $("n8n-deck");
    if (n8nDeck) {
      n8nDeck.addEventListener("click", (e) => {
        if (e.target.closest("[data-n8n-open]")) { openN8nTab(); return; }
        const r = e.target.closest("[data-n8n-run]");
        if (r && !r.disabled) runN8nWorkflow(r.getAttribute("data-n8n-run"));
      });
    }
    subscribe("status", () => { if (appsDeck.n8n) renderN8nDeck(); renderCoreFabric(); if (updateState.data) renderUpdates(); });
    const projects = $("projects-board");
    if (projects) {
      projects.addEventListener("change", (e) => {
        const sel = e.target.closest("[data-proj-id]");
        if (!sel) return;
        saveProject(sel.getAttribute("data-proj-id"), sel.getAttribute("data-proj-field"), sel.value);
      });
      projects.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-kickoff]");
        if (!btn) return;
        const id = btn.getAttribute("data-kickoff");
        const row = ((focusState.data && focusState.data.projects) || []).find((p) => p.project_id === id);
        if (!row) return;
        const text = kickoffText(row);
        try {
          if (copyText) await copyText(text);
          else if (navigator.clipboard) await navigator.clipboard.writeText(text);
          showToast("AGY kickoff copied.");
        } catch (_) {
          showToast("Could not copy the kickoff.", true);
        }
      });
    }
    if ($("btn-projects-refresh")) $("btn-projects-refresh").addEventListener("click", () => loadFocus());
    const arenaEl = $("arena-quick-card");
    if (arenaEl) {
      arenaEl.addEventListener("click", (e) => {
        const b = e.target.closest("[data-arena-act]");
        if (!b || b.disabled) return;
        const act = b.getAttribute("data-arena-act");
        if (act === "run") triggerArenaRun(b.getAttribute("data-arena-suite") || "smoke");
        else if (act === "inspect" && typeof openChatWithContext === "function") {
          openChatWithContext({
            badge: "Benchmark Arena",
            promptPrefix: "Summarize current GB Benchmark Arena health, leaderboard, and recent runs using arena_status and arena_leaderboard.\n\nOperator says: ",
          });
        }
      });
    }
    const updates = $("updates-board");
    if (updates) {
      updates.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-upd-run]");
        if (btn && !btn.disabled) runSafeUpdate(btn.getAttribute("data-upd-run"));
      });
    }
    if ($("btn-updates-refresh")) $("btn-updates-refresh").addEventListener("click", () => loadUpdates(true));
    const appsNav = $("apps-submodes");
    if (appsNav) {
      appsNav.addEventListener("click", (e) => {
        const b = e.target.closest("[data-apps-tab]");
        if (!b) return;
        const tab = b.getAttribute("data-apps-tab");
        if (tab === "projects") loadFocus();
        if (tab === "updates" || tab === "trust") loadUpdates(false);
      });
    }
    const fabric = $("core-fabric-grid");
    if (fabric) {
      fabric.addEventListener("click", (e) => {
        const b = e.target.closest("[data-fabric-jump]");
        if (b) jumpToBay(b.getAttribute("data-fabric-jump"));
      });
      // Freshness ages tick between status pushes, only while the strip is on screen.
      setInterval(() => { if (state.authenticated && fabric.offsetParent !== null && !document.hidden) renderCoreFabric(); }, 5000);
    }
    renderCoreFabric();
  }

  return {
    appsDeck, bindAppsDeckEvents, loadAppsDeck, loadGithubDeck, loadN8nDeck, renderGithubDeck,
    renderN8nDeck, renderCoreFabric, openAppsTab, loadFocus, focusState,
  };
}
