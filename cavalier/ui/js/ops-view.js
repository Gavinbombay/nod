import { api } from "./api.js";
import { on, store } from "./store.js";
import { esc, relTime, toast } from "./util.js";

const TABS = [
  { id: "fleet", label: "Fleet & Hardware" },
  { id: "memory", label: "Memory" },
  { id: "projects", label: "Projects & Hunts" },
  { id: "system", label: "System & Updates" }
];

export function initOpsView(root) {
  let tab = store.opsTab || "fleet";
  let fleet3dOn = false;
  let memory3dOn = false;
  let fleetScene = null;
  let memoryScene = null;
  let memoryQuery = "";
  let memoryTimeMs = null;

  const disposeScenes = () => {
    if (fleetScene) { try { fleetScene.dispose?.(); } catch {} fleetScene = null; }
    if (memoryScene) { try { memoryScene.dispose?.(); } catch {} memoryScene = null; }
  };

  const renderShell = () => {
    root.innerHTML = `
      <div class="ws-header">
        <div class="ws-title-group">
          <h1 class="ws-title">Operations</h1>
          <div class="pill-group" role="tablist" aria-label="Operations tabs">
            ${TABS.map((t) => `<button type="button" class="pill-btn ${tab === t.id ? "is-active" : ""}" data-ops-tab="${t.id}">${esc(t.label)}</button>`).join("")}
          </div>
        </div>
        <div class="ws-actions">
          ${tab === "fleet" ? `<button type="button" class="btn btn-sm ${fleet3dOn ? "btn-primary" : ""}" id="btn-toggle-fleet-3d">${fleet3dOn ? "2D Plates" : "3D Topology"}</button>` : ""}
          ${tab === "memory" ? `<button type="button" class="btn btn-sm ${memory3dOn ? "btn-primary" : ""}" id="btn-toggle-mem-3d">${memory3dOn ? "2D Inspector" : "3D Constellation"}</button>` : ""}
          <button type="button" class="btn btn-sm" id="btn-ops-refresh">Refresh</button>
        </div>
      </div>
      <div class="ws-body" id="ops-body"></div>
    `;

    root.querySelectorAll("[data-ops-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        disposeScenes();
        tab = btn.getAttribute("data-ops-tab");
        store.opsTab = tab;
        renderShell();
        loadTab();
      });
    });

    root.querySelector("#btn-toggle-fleet-3d")?.addEventListener("click", () => {
      fleet3dOn = !fleet3dOn;
      if (!fleet3dOn) disposeScenes();
      renderShell();
      loadTab();
    });

    root.querySelector("#btn-toggle-mem-3d")?.addEventListener("click", () => {
      memory3dOn = !memory3dOn;
      if (!memory3dOn) disposeScenes();
      renderShell();
      loadTab();
    });

    root.querySelector("#btn-ops-refresh")?.addEventListener("click", loadTab);
  };

  const buildFleetTopo = (vitals, jobs) => {
    const workers = Array.isArray(vitals.workers) ? vitals.workers : [];
    const nodes = {};
    const order = [];
    const nucHost = vitals.nuc || vitals.host || {};
    nodes.nuc = {
      key: "nuc",
      label: "Controller",
      kind: "hub",
      host: {
        cpu_pct: nucHost.cpu_pct ?? 0,
        ram_pct: nucHost.ram_pct ?? 0,
        arc_on: Boolean(nucHost.igpu_pct || nucHost.arc_pct),
        npu_on: Boolean(nucHost.npu_pct)
      },
      state: "idle",
      gpus: []
    };
    for (const w of workers) {
      const k = String(w.id || w.name || "").trim();
      if (!k) continue;
      order.push(k);
      nodes[k] = {
        key: k,
        label: w.label || w.name || k,
        kind: w.is_cloud || w.kind === "cloud" ? "cloud" : "local",
        state: String(w.state || w.status || "idle").toLowerCase(),
        gpus: Array.isArray(w.gpus) ? w.gpus : []
      };
    }
    return { order, nodes, jobs_active: Array.isArray(jobs) ? jobs.filter((j) => j.status === "running").length : 0 };
  };

  const loadFleet = async (body) => {
    body.innerHTML = `<div class="muted">Loading fleet vitals and Diffuser jobs...</div>`;
    const [vRes, jRes] = await Promise.all([api("/api/fleet/vitals"), api("/api/fleet/jobs")]);
    const vitals = (vRes.ok && vRes.data) ? vRes.data : {};
    const jobs = (jRes.ok && Array.isArray(jRes.data?.jobs)) ? jRes.data.jobs : (Array.isArray(jRes.data) ? jRes.data : []);
    const gpus = Array.isArray(vitals.gpus) ? vitals.gpus : [];
    const workers = Array.isArray(vitals.workers) ? vitals.workers : [];
    const fmtPct = (v) => (v === null || v === undefined || v === "" || String(v).toLowerCase() === "n/a") ? "n/a" : `${v}%`;
    const colab = vitals.colab || {};
    const runpod = vitals.columbus || vitals.runpod || {};

    const colabCu = colab.balance_cu ?? colab.cu_remaining ?? null;
    const colabFloor = colab.floor_cu ?? 200;
    const rpSpent = runpod.spent_usd ?? null;
    const rpCap = runpod.cap_usd ?? runpod.budget_usd ?? null;

    window.__cavalierTelemetry = {
      ...window.__cavalierTelemetry,
      fleetTopo: buildFleetTopo(vitals, jobs),
      updatedAt: Date.now()
    };

    body.innerHTML = `
      <div class="stack">
        ${fleet3dOn ? `<div class="spatial-stage" id="fleet-3d-stage"><div class="spatial-labels" id="fleet-3d-labels"></div></div>` : ""}

        <div class="grid-3">
          <div class="host-plate">
            <div class="row-between"><strong>Controller (CPU / iGPU / NPU)</strong><span class="chip chip-ok">2D Live</span></div>
            <div class="host-stat-row"><span class="muted">CPU Load</span><span class="mono">${esc(fmtPct(vitals.cpu_pct ?? vitals.nuc?.cpu_pct))}</span></div>
            <div class="host-stat-row"><span class="muted">Memory</span><span class="mono">${esc(fmtPct(vitals.ram_pct ?? vitals.nuc?.ram_pct))}</span></div>
            <div class="host-stat-row"><span class="muted">GPUs Reported</span><span class="mono">${gpus.length}</span></div>
          </div>

          <div class="host-plate">
            <div class="row-between"><strong>Colab Compute Units</strong><span class="chip ${colabCu !== null && Number(colabCu) < colabFloor ? "chip-danger" : "chip-info"}">Floor ${esc(colabFloor)} CU</span></div>
            <div class="kpi-val" style="font-size:20px;">${colabCu !== null ? `${esc(colabCu)} CU` : `<span class="chip chip-warn">unavailable</span>`}</div>
            <div class="muted" style="font-size:12px;">Active sessions: ${esc(colab.active_sessions ?? 0)}</div>
          </div>

          <div class="host-plate">
            <div class="row-between"><strong>RunPod Cloud Cap</strong><span class="chip">${rpCap !== null ? `Cap $${esc(rpCap)}` : "No cap"}</span></div>
            <div class="kpi-val" style="font-size:20px;">${rpSpent !== null ? `$${esc(Number(rpSpent).toFixed(2))}` : `<span class="chip chip-warn">unavailable</span>`}</div>
            <div class="muted" style="font-size:12px;">Human-gated cloud lane</div>
          </div>
        </div>

        <div class="grid-2">
          ${(gpus.length ? gpus : workers).map((g) => {
            const name = g.name || g.label || g.id || "Worker";
            const used = Number(g.vram_used_gb ?? g.vram_used ?? 0);
            const total = Number(g.vram_total_gb ?? g.vram_total ?? 0);
            const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : Number(g.util_pct ?? 0);
            const state = String(g.state || g.status || "online");
            return `
              <div class="host-plate">
                <div class="row-between">
                  <strong>${esc(name)}</strong>
                  <span class="chip ${/busy|run/i.test(state) ? "chip-info" : /drain|off|err/i.test(state) ? "chip-warn" : "chip-ok"}">${esc(state)}</span>
                </div>
                <div class="host-stat-row"><span class="muted">Utilization</span><span class="mono">${esc(fmtPct(g.util_pct ?? g.gpu_util_pct ?? 0))}</span></div>
                <div class="meter"><div class="meter-fill ${pct > 85 ? "is-warn" : "is-ok"}" style="width:${pct}%"></div></div>
                <div class="host-stat-row">
                  <span class="muted">VRAM</span>
                  <span class="mono">${total > 0 ? `${used.toFixed(1)} / ${total.toFixed(1)} GB` : "n/a"}</span>
                </div>
                ${g.temp_c !== undefined ? `<div class="host-stat-row"><span class="muted">Temp / Power</span><span class="mono">${esc(g.temp_c)}C ${g.power_w !== undefined ? `/ ${esc(g.power_w)}W` : ""}</span></div>` : ""}
              </div>
            `;
          }).join("") || `<div class="empty-state"><strong>No GPU worker telemetry</strong>Diffuser workers will appear here once enrolled.</div>`}
        </div>

        <div class="panel">
          <div class="panel-head">
            <h3 class="panel-title">Diffuser Jobs</h3>
            <span class="chip">${jobs.length}</span>
          </div>
          ${jobs.length ? `
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>ID</th><th>Capability</th><th>Worker</th><th>Status</th><th>Updated</th></tr></thead>
                <tbody>
                  ${jobs.slice(0, 18).map((j) => `
                    <tr>
                      <td class="mono">${esc(String(j.id || j.job_id || "").slice(0, 12))}</td>
                      <td class="mono">${esc(j.capability || j.kind || "")}</td>
                      <td>${esc(j.worker || j.worker_id || "")}</td>
                      <td><span class="chip ${/ok|done|suc/i.test(j.status || "") ? "chip-ok" : /fail|err/i.test(j.status || "") ? "chip-danger" : "chip-info"}">${esc(j.status || "queued")}</span></td>
                      <td class="muted mono">${esc(relTime(j.updated_at || j.created_at || ""))}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          ` : `<div class="muted" style="font-size:12px;">No active or recent Diffuser jobs.</div>`}
        </div>
      </div>
    `;

    if (fleet3dOn) {
      const stage = body.querySelector("#fleet-3d-stage");
      if (stage) {
        try {
          const mod = await import("../spatial-fleet.js");
          fleetScene = mod.start({
            wrap: stage,
            telemetry: () => window.__cavalierTelemetry,
            onFallback: () => { toast("WebGL unavailable; staying in 2D mode.", "warn"); fleet3dOn = false; renderShell(); loadTab(); }
          });
        } catch {
          toast("Could not load 3D topology module.", "warn");
          fleet3dOn = false;
        }
      }
    }
  };

  const loadMemory = async (body) => {
    body.innerHTML = `<div class="muted">Loading Thaladex memory...</div>`;
    const [mRes, gRes] = await Promise.all([
      api(`/api/memory${memoryQuery ? `?q=${encodeURIComponent(memoryQuery)}` : ""}`),
      memory3dOn ? api("/api/memory/graph") : Promise.resolve({ ok: false, data: null })
    ]);
    const data = (mRes.ok && mRes.data) ? mRes.data : {};
    const facts = Array.isArray(data.facts) ? data.facts : (Array.isArray(data.items) ? data.items : (Array.isArray(data.results) ? data.results : []));
    const episodes = Array.isArray(data.episodes) ? data.episodes : [];

    body.innerHTML = `
      <div class="stack">
        ${memory3dOn ? `<div class="spatial-stage" id="mem-3d-stage"></div>` : ""}

        <div class="panel panel-tight row" style="flex-wrap:nowrap;">
          <input id="mem-search-input" class="input" type="search" placeholder="Search Thaladex memory facts and episodes..." value="${esc(memoryQuery)}">
          <button type="button" class="btn btn-sm btn-primary" id="btn-mem-search">Search</button>
          <button type="button" class="btn btn-sm" id="btn-mem-clear">Clear</button>
        </div>

        <div class="panel panel-tight row-between">
          <span class="muted" style="font-size:12px;">Bi-temporal filter: ${memoryTimeMs ? esc(new Date(memoryTimeMs).toISOString().slice(0, 10)) : "Live (All)"}</span>
          <div class="row">
            <input type="date" class="input" id="mem-date-filter" style="width:auto;" value="${memoryTimeMs ? new Date(memoryTimeMs).toISOString().slice(0, 10) : ""}">
            <button type="button" class="btn btn-sm btn-ghost" id="btn-mem-date-reset">Live</button>
          </div>
        </div>

        <div class="grid-2">
          <div class="panel stack-sm">
            <div class="panel-head" style="margin-bottom:0;"><h3 class="panel-title">Facts</h3><span class="chip">${facts.length}</span></div>
            ${facts.length ? facts.slice(0, 30).map((f) => `
              <div class="card">
                <div style="font-size:13px;">${esc(f.text || f.fact || f.content || f.summary || "")}</div>
                <div class="row" style="margin-top:6px;">
                  ${f.valid_from ? `<span class="chip mono">from ${esc(String(f.valid_from).slice(0, 10))}</span>` : ""}
                  ${f.valid_until ? `<span class="chip chip-warn mono">until ${esc(String(f.valid_until).slice(0, 10))}</span>` : `<span class="chip chip-ok">active</span>`}
                </div>
              </div>
            `).join("") : `<div class="muted" style="font-size:12px;">No matching facts returned.</div>`}
          </div>
          <div class="panel stack-sm">
            <div class="panel-head" style="margin-bottom:0;"><h3 class="panel-title">Episodes</h3><span class="chip">${episodes.length}</span></div>
            ${episodes.length ? episodes.slice(0, 20).map((ep) => `
              <div class="card">
                <strong>${esc(ep.title || ep.name || ep.id || "Episode")}</strong>
                <div class="muted" style="font-size:12px;margin-top:4px;">${esc(ep.summary || ep.text || "")}</div>
              </div>
            `).join("") : `<div class="muted" style="font-size:12px;">No episodes returned.</div>`}
          </div>
        </div>
      </div>
    `;

    body.querySelector("#btn-mem-search")?.addEventListener("click", () => {
      memoryQuery = (body.querySelector("#mem-search-input")?.value || "").trim();
      loadMemory(body);
    });
    body.querySelector("#btn-mem-clear")?.addEventListener("click", () => { memoryQuery = ""; loadMemory(body); });
    body.querySelector("#mem-search-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { memoryQuery = e.target.value.trim(); loadMemory(body); }
    });
    body.querySelector("#mem-date-filter")?.addEventListener("change", (e) => {
      const v = e.target.value;
      memoryTimeMs = v ? Date.parse(v + "T23:59:59Z") : null;
      if (memoryScene && typeof memoryScene.setTime === "function") memoryScene.setTime(memoryTimeMs);
      loadMemory(body);
    });
    body.querySelector("#btn-mem-date-reset")?.addEventListener("click", () => {
      memoryTimeMs = null;
      if (memoryScene && typeof memoryScene.setTime === "function") memoryScene.setTime(null);
      loadMemory(body);
    });

    if (memory3dOn) {
      const stage = body.querySelector("#mem-3d-stage");
      if (stage) {
        try {
          const mod = await import("../spatial-memory.js");
          memoryScene = mod.start({
            wrap: stage,
            graph: gRes.ok ? gRes.data : null,
            reducedMotion: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches,
            onFallback: () => { toast("WebGL unavailable; staying in 2D inspector.", "warn"); memory3dOn = false; renderShell(); loadTab(); }
          });
          if (memoryTimeMs && typeof memoryScene.setTime === "function") memoryScene.setTime(memoryTimeMs);
        } catch {
          toast("Could not load 3D constellation module.", "warn");
          memory3dOn = false;
        }
      }
    }
  };

  const loadProjects = async (body) => {
    body.innerHTML = `<div class="muted">Loading projects, OSS queue, and hunts...</div>`;
    const [bRes, hRes, ossRes] = await Promise.all([
      api("/api/projects/board"),
      api("/api/social/hunts"),
      api("/api/social/github/priority-replies")
    ]);
    const board = (bRes.ok && bRes.data) ? bRes.data : {};
    const projects = Array.isArray(board.projects) ? board.projects : (Array.isArray(board.items) ? board.items : []);
    const hunts = (hRes.ok && Array.isArray(hRes.data?.items)) ? hRes.data.items : (Array.isArray(hRes.data?.hunts) ? hRes.data.hunts : []);
    const oss = (ossRes.ok && Array.isArray(ossRes.data?.items)) ? ossRes.data.items : [];

    body.innerHTML = `
      <div class="stack">
        <div class="panel">
          <div class="panel-head"><h3 class="panel-title">Streamline Projects Board</h3><span class="chip">${projects.length}</span></div>
          ${projects.length ? `
            <div class="grid-3">
              ${projects.map((p) => `
                <div class="card">
                  <div class="row-between"><strong>${esc(p.name || p.id || "Project")}</strong><span class="chip">${esc(p.status || p.stage || "active")}</span></div>
                  ${p.progress !== undefined ? `<div class="meter" style="margin-top:8px;"><div class="meter-fill is-ok" style="width:${Math.min(100, Number(p.progress) || 0)}%"></div></div>` : ""}
                  <div class="muted" style="font-size:12px;margin-top:6px;">${esc(p.summary || p.next_action || "")}</div>
                </div>
              `).join("")}
            </div>
          ` : `<div class="muted" style="font-size:12px;">No project entries returned.</div>`}
        </div>

        <div class="grid-2">
          <div class="panel stack-sm">
            <div class="panel-head" style="margin-bottom:0;"><h3 class="panel-title">OSS PR Queue</h3><span class="chip">${oss.length}</span></div>
            ${oss.length ? oss.map((q) => `
              <div class="card">
                <strong>${esc(q.repo || q.title || "OSS item")}</strong>
                <div class="muted" style="font-size:12px;">${esc(q.reason || q.status || "Pending review")}</div>
              </div>
            `).join("") : `<div class="muted" style="font-size:12px;">OSS priority queue is clear.</div>`}
          </div>

          <div class="panel stack-sm">
            <div class="panel-head" style="margin-bottom:0;">
              <h3 class="panel-title">Hardware &amp; Grant Hunts</h3>
              <button type="button" class="btn btn-sm" id="btn-run-hunts" ${store.halted ? "disabled" : ""}>Run Now</button>
            </div>
            ${hunts.length ? hunts.slice(0, 12).map((h) => `
              <div class="card row-between">
                <div style="min-width:0;">
                  <strong class="truncate" style="display:block;">${esc(h.title || h.name || "Hunt")}</strong>
                  <div class="muted" style="font-size:11px;">${esc(h.category || h.source || "")} ${h.price ? `| ${esc(h.price)}` : ""}</div>
                </div>
                <span class="chip">${esc(h.status || "open")}</span>
              </div>
            `).join("") : `<div class="muted" style="font-size:12px;">No active hunt findings yet.</div>`}
          </div>
        </div>
      </div>
    `;

    body.querySelector("#btn-run-hunts")?.addEventListener("click", async () => {
      const res = await api("/api/social/hunts/run-now", { method: "POST", body: {} });
      if (!res.ok) toast(res.data?.message || "Hunt trigger failed", "danger");
      else { toast("Hunt sweep triggered", "ok"); loadProjects(body); }
    });
  };

  const loadSystem = async (body) => {
    body.innerHTML = `<div class="muted">Checking Core Fabric health and updates...</div>`;
    const [sRes, uRes] = await Promise.all([api("/api/system"), api("/api/apps/updates")]);
    const sys = (sRes.ok && sRes.data) ? sRes.data : {};
    const updates = (uRes.ok && uRes.data) ? uRes.data : {};
    const services = Array.isArray(sys.services) ? sys.services : (sys.health && typeof sys.health === "object" ? Object.entries(sys.health).map(([k, v]) => ({ name: k, status: typeof v === "string" ? v : (v?.ok ? "ok" : "warn") })) : []);
    const items = Array.isArray(updates.items) ? updates.items : (Array.isArray(updates.targets) ? updates.targets : []);

    body.innerHTML = `
      <div class="stack">
        <div class="panel">
          <div class="panel-head"><h3 class="panel-title">Core Fabric Health</h3><span class="chip">${services.length} services</span></div>
          ${services.length ? `
            <div class="grid-3">
              ${services.map((svc) => {
                const st = String(svc.status || svc.state || "ok");
                const ok = /ok|up|active|run|online/i.test(st);
                return `
                  <div class="card row-between">
                    <span class="mono" style="font-size:12px;">${esc(svc.name || svc.id || "service")}</span>
                    <span class="chip ${ok ? "chip-ok" : "chip-warn"}">${esc(st)}</span>
                  </div>
                `;
              }).join("")}
            </div>
          ` : `<div class="muted" style="font-size:12px;">System service summary unavailable.</div>`}
        </div>

        <div class="panel">
          <div class="panel-head">
            <h3 class="panel-title">Tier 1 / Tier 2 Update Watchdog</h3>
            <button type="button" class="btn btn-sm" id="btn-refresh-updates">Scan Updates</button>
          </div>
          ${items.length ? `
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Component</th><th>Tier</th><th>Current</th><th>Available</th><th>Action</th></tr></thead>
                <tbody>
                  ${items.map((u) => `
                    <tr>
                      <td class="mono">${esc(u.name || u.id || "")}</td>
                      <td><span class="chip">${esc(u.tier || "T2")}</span></td>
                      <td class="mono">${esc(u.current || u.installed || "n/a")}</td>
                      <td class="mono">${esc(u.latest || u.available || "up to date")}</td>
                      <td>${u.update_available ? `<button type="button" class="btn btn-sm" data-upd-run="${esc(u.id || u.name || "")}" ${store.halted ? "disabled" : ""}>Check</button>` : `<span class="chip chip-ok">Current</span>`}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          ` : `<div class="muted" style="font-size:12px;">All monitored components appear current or watchdog has no pending entries.</div>`}
        </div>
      </div>
    `;

    body.querySelector("#btn-refresh-updates")?.addEventListener("click", async () => {
      await api("/api/apps/updates?refresh=1");
      loadSystem(body);
    });
    body.querySelectorAll("[data-upd-run]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const target = btn.getAttribute("data-upd-run");
        const res = await api("/api/apps/updates/run", { method: "POST", body: { target } });
        if (!res.ok) toast(res.data?.message || "Update check failed", "danger");
        else toast(`Checked ${target}`, "ok");
      });
    });
  };

  const loadTab = () => {
    const body = root.querySelector("#ops-body");
    if (!body) return;
    if (tab === "fleet") loadFleet(body);
    else if (tab === "memory") loadMemory(body);
    else if (tab === "projects") loadProjects(body);
    else if (tab === "system") loadSystem(body);
  };

  on("workspace", (ws) => { if (ws !== "ops") disposeScenes(); });
  renderShell();
  return { refresh: () => { renderShell(); loadTab(); } };
}
