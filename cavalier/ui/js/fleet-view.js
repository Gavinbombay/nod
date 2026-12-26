import { isPreviewableReceipt, previewReceiptArtifact } from "/js/artifact-viewer.js?v=108";
/* Cavalier MFD: Fleet view (v34 Pass 17, ES module split part 3)
 *
 * Page 7 Fleet (2D Fleet Bars, Diffuser/NUC panels, n8n links) and the v21 Fleet 3D
 * Topology model that also feeds the Vitals Ribbon, Jobs list and Node Inspector, extracted
 * verbatim from app.js. Data honesty is unchanged: every bar, ribbon segment and inspector row is
 * read from the shared F0 telemetry store or the live status payload, never invented.
 */

export function createFleetView(ctx) {
  const {
    state, telemetryStore, JOB_ACTIVE_STATES, esc, spark, sparkKeyGpu, askBtnHtml, $, fleetMap,
    emptyState, renderChatGptOAuthHtml, api, showToast, refreshStatus, copyText,
    bindChatGptOAuthEvents, FLEET_VIEW_KEY, spatialIsMobile, prefersReducedMotion, spatial,
    FLEET_REASONS, setSpatialMode, FLEET_STALE_MS, FLEET_RECENT_JOB_MS, FLEET_THERMAL_C,
    FLEET_THERMAL_VRAM, FLEET_BUSY_UTIL, FLEET_HIGH_VRAM, FLEET_VITALS_STALE_MS, sparkStore,
    relAge, nowStamp,
  } = ctx;

  /* ============================================================
   * PAGE 7: FLEET INSTRUMENTS
   * ============================================================ */
  const FLEET_HOSTS = [
    { key: "echo", name: "Echo RTX 3060", short: "Echo", model: "RTX 3060", match: ["echo"], cloud: false },
    { key: "warp", name: "Warp RTX 2070", short: "Warp", model: "RTX 2070", match: ["warp"], cloud: false },
    { key: "a15", name: "A15 RTX 4060", short: "A15", model: "RTX 4060", match: ["a15"], cloud: false },
    { key: "colab", name: "Colab", short: "Colab", model: "", match: ["colab"], cloud: true },
    { key: "columbus", name: "Columbus", short: "Columbus", model: "", match: ["columbus", "runpod"], cloud: true },
  ];
  /* v24 REQ-13: any worker matching this is a cloud lane (outer orbit); every other non-NUC
   * worker is a local host on the inner orbit. No fixed node count anywhere. */
  const FLEET_CLOUD_RE = /colab|columbus|runpod|cloud/;
  /* The RTX 3060 (12 GB) and RTX 2070 (8 GB) physically move between Echo and Warp, so on those
   * rigs each card is identified from its real VRAM size, never from the host name. */
  const FLEET_SWAP_HOSTS = new Set(["echo", "warp"]);
  const FLEET_SWAP_CARDS = [
    { min: 10.5, max: 13.5, model: "RTX 3060" },
    { min: 6.5, max: 9.5, model: "RTX 2070" },
  ];
  /* v38: a lane that finished a real Diffuser job within this window shows a calm conduit pulse. */
  const FLEET_PULSE_RECENT_MS = 2 * 60 * 60 * 1000;

  function fleetHostFor(workerId) {
    const id = String(workerId || "").toLowerCase();
    return FLEET_HOSTS.find((h) => h.match.some((m) => id.includes(m))) || null;
  }
  function fleetIsNuc(workerId) { return String(workerId || "").toLowerCase().includes("nuc"); }
  function fleetIsCloud(workerId) { return !fleetIsNuc(workerId) && FLEET_CLOUD_RE.test(String(workerId || "").toLowerCase()); }
  function fleetLiveWorkers() {
    const st = state.status || (state.systemData || {}).status || {};
    const diff = st.diffuser || (st.services && st.services.diffuser) || {};
    return Array.isArray(diff.workers) ? diff.workers : [];
  }
  function fleetLiveWorker(workerId) {
    const id = String(workerId || "");
    return id ? fleetLiveWorkers().find((w) => String(w.worker_id) === id) || null : null;
  }

  /* v22: NUC lanes and any unknown worker id get a clean display name (never the raw id). */
  const FLEET_EXTRA_NAMES = [
    { name: "NUC Arc 140T", match: ["arc140t", "arc-140t", "arc_140t", "nuc-arc", "nuc-gpu", "laya"] },
    { name: "NUC NPU", match: ["nuc-npu", "npu"] },
    { name: "NUC CPU", match: ["nuc-cpu", "nuc_cpu"] },
  ];
  function prettyWorkerId(id) {
    const parts = String(id || "").toLowerCase().replace(/[-_]?\d{1,3}$/, "").split(/[-_\s]+/).filter(Boolean);
    if (!parts.length) return "Unknown lane";
    return parts.map((t) => {
      const m = t.match(/^(rtx|gtx|rx|arc|a|l|h|t|v)(\d{2,4}[a-z]{0,2})$/);
      if (m) return `${m[1].toUpperCase()} ${m[2].toUpperCase()}`;
      if (/^(nuc|cpu|gpu|npu|tpu|vm|ai)$/.test(t)) return t.toUpperCase();
      return t.charAt(0).toUpperCase() + t.slice(1);
    }).join(" ");
  }
  function fleetDisplayNameStatic(workerId) {
    const h = fleetHostFor(workerId);
    if (h) return h.name;
    const id = String(workerId || "").toLowerCase();
    if (!id) return "Unassigned";
    const extra = FLEET_EXTRA_NAMES.find((x) => x.match.some((m) => id.includes(m)));
    if (extra) return extra.name;
    if (id.includes("nuc")) return "NUC";
    return prettyWorkerId(id);
  }
  /* Friendly name that follows the cards actually installed right now (Echo with the 3060 +
   * 2070 is "Echo · 3060 + 2070", Warp with no card is just "Warp"). */
  function fleetDisplayName(workerId) {
    const w = fleetIsNuc(workerId) ? null : fleetLiveWorker(workerId);
    if (w && !fleetIsCloud(workerId)) {
      const gpus = Array.isArray(w.gpus) ? w.gpus : [];
      if (!gpus.length && String(w.status) === "active") return fleetHostShort(workerId);
      return fleetWorkerTitle(w);
    }
    return fleetDisplayNameStatic(workerId);
  }
  /* Live Colab SKU and CU balance from the same vitals snapshot the ribbon already shows. */
  function fleetColabPlateNote() {
    const live = (fleetVitalsFresh() || {}).colab_cu || null;
    if (!live) return "";
    const accels = Array.isArray(live.accelerators) ? live.accelerators : [];
    const sku = accels[0] ? String(accels[0]) : "";
    const bal = typeof live.balance_cu === "number"
      ? `${Math.round(live.balance_cu)} CU`
      : (fleetNum(live.cu) !== null ? `${Math.round(Number(live.cu))} CU` : "");
    return [sku, bal].filter(Boolean).join(" · ");
  }
  function fleetHostShort(workerId) {
    const h = fleetHostFor(workerId);
    if (h) return h.short;
    const full = prettyWorkerId(workerId);
    // Unknown rigs: drop a card model baked into the worker id ("Newrig RTX 4090" -> "Newrig").
    return full.replace(/\s+(RTX|GTX|RX|ARC)\s+\S+/g, "").trim() || full;
  }

  function fleetNum(v) {
    const n = Number(v);
    return v === null || v === undefined || v === "" || !Number.isFinite(n) ? null : n;
  }
  function fleetGb(v) {
    const n = fleetNum(v);
    if (n === null) return "--";
    return Math.abs(n - Math.round(n)) < 0.15 ? String(Math.round(n)) : n.toFixed(1);
  }

  /* Honest per-card model: swap rigs by VRAM size, fixed rigs by their one known card. */
  function fleetCardModel(workerId, g, count) {
    const h = fleetHostFor(workerId);
    const total = fleetNum(g && g.total_gb);
    if (h && FLEET_SWAP_HOSTS.has(h.key)) {
      const m = total !== null ? FLEET_SWAP_CARDS.find((c) => total >= c.min && total <= c.max) : null;
      return m ? m.model : "";
    }
    return h && h.model && count === 1 ? h.model : "";
  }
  /* "RTX 3060 · 12 GB", "RTX 2070 · 8 GB", or generically "GPU 1 · 24 GB". */
  function fleetCardLabel(workerId, g, idx, count) {
    const model = fleetCardModel(workerId, g, count);
    const total = fleetNum(g && g.total_gb);
    const size = total !== null ? ` · ${fleetGb(total)} GB` : "";
    return model ? `${model}${size}` : `GPU ${idx}${size}`;
  }
  /* Per-card telemetry, largest card first (Echo: the 12 GB 3060, then the 8 GB 2070). */
  function fleetCards(w) {
    const gpus = Array.isArray(w && w.gpus) && w.gpus.length ? w.gpus : (Array.isArray(w && w.gpus_live) ? w.gpus_live : []);
    return gpus.map((g, idx) => {
      const totalGb = fleetNum(g.total_gb) ?? (fleetNum(g.vram_total_mb) !== null ? g.vram_total_mb / 1024 : null);
      const usedGb = fleetNum(g.used_gb) ?? (fleetNum(g.vram_used_mb) !== null ? g.vram_used_mb / 1024 : null);
      return {
        idx,
        label: fleetCardLabel(w.worker_id, { ...g, total_gb: totalGb }, idx, gpus.length),
        model: fleetCardModel(w.worker_id, { ...g, total_gb: totalGb }, gpus.length),
        totalGb, usedGb,
        util: fleetNum(g.util_pct) ?? fleetNum(g.gpu_util_pct),
        frac: usedGb !== null && totalGb ? Math.max(0, Math.min(1, usedGb / totalGb)) : null,
        tempC: fleetNum(g.temp_c),
        powerW: fleetNum(g.power_w),
        powerCapW: fleetNum(g.power_cap_w),
        fanPct: fleetNum(g.fan_pct),
        clockMhz: fleetNum(g.clock_mhz),
      };
    }).sort((a, b) => (b.totalGb || 0) - (a.totalGb || 0) || a.idx - b.idx);
  }
  function fleetWorkerTitle(w) {
    const id = w.worker_id;
    const h = fleetHostFor(id);
    const gpus = Array.isArray(w.gpus) ? w.gpus : [];
    const short = fleetHostShort(id);
    if (fleetIsCloud(id)) return fleetDisplayNameStatic(id);
    if (gpus.length >= 2) {
      const cards = fleetCards(w);
      const models = cards.map((c) => c.model);
      if (models.every(Boolean) && new Set(models).size === models.length) {
        return `${short} · ${models.map((m) => m.replace(/^(RTX|GTX)\s+/, "")).join(" + ")}`;
      }
      return `${short} · ${gpus.length}x GPU`;
    }
    if (gpus.length === 1) {
      const m = fleetCardModel(id, gpus[0], 1);
      if (m) return `${short} ${m}`;
    }
    return h ? h.name : prettyWorkerId(id);
  }
  /* Stable node key per worker: known host key, else a slug; duplicates get -2, -3... */
  function fleetWorkerKeys(workers) {
    const map = new Map();
    const used = new Set(["nuc"]);
    (workers || []).forEach((w) => {
      const id = String(w.worker_id || "");
      if (fleetIsNuc(id)) { map.set(id, "nuc"); return; }
      const h = fleetHostFor(id);
      const base = h ? h.key : (id.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "lane");
      let k = base;
      let i = 2;
      while (used.has(k)) k = `${base}-${i++}`;
      used.add(k);
      map.set(id, k);
    });
    return map;
  }

  function fleetBarHtml(kind, pct, readout, tone, sparkHtml) {
    if (pct === null) {
      return `<div class="fleet-bar-line"><span class="fleet-bar-kind mono">${kind}</span><span class="fleet-bar-nodata mono">no data</span></div>`;
    }
    const w = Math.max(0, Math.min(100, pct));
    return `<div class="fleet-bar-line${sparkHtml ? " has-spark" : ""}"><span class="fleet-bar-kind mono">${kind}</span><span class="fleet-bar-track"><span class="fleet-bar-fill ${tone}" data-bar-fill style="width:${w.toFixed(1)}%"></span></span>${sparkHtml || ""}<span class="fleet-bar-val mono" data-bar-val>${esc(readout)}</span></div>`;
  }

  /* Build keyed GPU telemetry rows. Every value traces to /api/system.
   * v24: a host with 2+ cards renders as ONE Linked Multi-GPU Pod card (pool bar + per-card
   * rows); a local host with 0 cards reads "Standby · 0 GPU"; draining hosts say so. */
  function fleetVramTone(status, pct) {
    return String(status) === "draining" ? "is-amber" : pct !== null && pct > 85 ? "is-crimson" : "is-champagne";
  }
  function fleetCardBarsHtml(c, status, workerId) {
    const pct = c.frac !== null ? c.frac * 100 : null;
    const sv = workerId ? spark(sparkKeyGpu(workerId, c.idx, "vram_pct"), "vram_pct") : "";
    const su = workerId ? spark(sparkKeyGpu(workerId, c.idx, "util_pct"), "util_pct", "emerald") : "";
    return `${fleetBarHtml("VRAM", pct, c.usedGb !== null && c.totalGb ? `${c.usedGb.toFixed(1)} / ${c.totalGb.toFixed(1)} GB` : "--", fleetVramTone(status, pct), sv)}
      ${fleetBarHtml("GPU", c.util, c.util !== null ? `${Math.round(c.util)}%` : "--", "is-emerald", su)}`;
  }
  function fleetPoolOf(cards) {
    let total = 0, used = 0, have = false;
    cards.forEach((c) => { if (c.totalGb && c.usedGb !== null) { total += c.totalGb; used += Math.min(c.totalGb, c.usedGb); have = true; } });
    return have ? { total, used, pct: total ? (used / total) * 100 : null } : null;
  }
  /* v30 REQ-19: live Intel NPU (accel0 sysfs via /api/fleet/vitals). Honest: only real readings. */
  function fleetNpu() {
    const v = fleetVitalsFresh();
    const n = v && v.npu;
    return n && n.available ? n : null;
  }
  function nucNpuSub() {
    const n = fleetNpu();
    if (!n) return "";
    const util = fleetNum(n.util_pct);
    if (util !== null && util > 0) return `Intel NPU 3 · ${Math.round(util)}%`;
    return "NPU Ready";
  }
  function fleetNpuClockText(n) {
    const f = fleetNum(n.freq_mhz);
    return f ? `${Math.round(f)} MHz` : "Clock idle";
  }
  function bgeShort(model) {
    const m = String(model || "");
    return m.startsWith("bge-small") ? "bge-small" : m;
  }
  /* v30: quiet footer pill so 0-GPU and unenrolled local hosts stay visible for diagnostics. */
  function fleetStandbyPillHtml() {
    const workers = fleetLiveWorkers();
    const standby = [];
    const absent = [];
    workers.forEach((w) => {
      const id = String(w.worker_id || "");
      if (fleetIsNuc(id) || fleetIsCloud(id)) return;
      if (Array.isArray(w.gpus) && w.gpus.length) return;
      (String(w.status) === "active" ? standby : absent).push(fleetHostShort(id));
    });
    FLEET_HOSTS.filter((h) => !h.cloud).forEach((h) => {
      if (!workers.some((w) => h.match.some((m) => String(w.worker_id || "").toLowerCase().includes(m)))) absent.push(h.short);
    });
    const parts = [];
    if (standby.length) parts.push(`<span class="fleet-standby-pill mono" title="Enrolled and reachable, reporting 0 local GPUs. Hidden from the 3D map until a GPU reports in."><span class="led-dot"></span>Standby hosts (0 GPU): ${esc(standby.join(", "))}</span>`);
    if (absent.length) parts.push(`<span class="fleet-standby-pill mono is-off" title="Offline or not enrolled in Diffuser. Hidden from the 3D map."><span class="led-dot"></span>Offline / not enrolled: ${esc(absent.join(", "))}</span>`);
    return parts.join("");
  }

  /* ============================================================
   * v50: LIVING AVIONICS INSTRUMENT CLUSTER (2D Fleet)
   * Every card binds to real fields from /api/status (diffuser workers, gpus / gpus_live) and
   * /api/fleet/vitals (gpu_thermals[], gpus[], host, arc, npus[0] / npu). A null reading is "--",
   * never a made-up number.
   * ============================================================ */
  const CL_THERMAL_AMBER = 70;
  const CL_THERMAL_CRIMSON = 82;
  const CL_R = 40;
  const CL_C = 2 * Math.PI * CL_R;
  const CL_SWEEP = 0.75;   /* 270 degree gauge, gap at the bottom */

  function clThermalTone(temp) {
    const t = fleetNum(temp);
    if (t === null) return "is-cyan";
    return t >= CL_THERMAL_CRIMSON ? "is-crimson" : t >= CL_THERMAL_AMBER ? "is-amber" : "is-cyan";
  }
  function clLoadTone(pct, amber = 75, crimson = 92) {
    const n = fleetNum(pct);
    if (n === null) return "is-cyan";
    return n >= crimson ? "is-crimson" : n >= amber ? "is-amber" : "is-cyan";
  }
  /* One animated 270 degree radial arc gauge. pct null -> empty track and "--". */
  function clGaugeHtml(o) {
    const pct = fleetNum(o.pct);
    const frac = pct === null ? 0 : Math.max(0, Math.min(1, pct / 100));
    const track = `${(CL_C * CL_SWEEP).toFixed(2)} ${CL_C.toFixed(2)}`;
    const dash = `${(CL_C * CL_SWEEP * frac).toFixed(2)} ${CL_C.toFixed(2)}`;
    const tone = pct === null ? "is-idle" : (o.tone || "is-cyan");
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const a = (135 + f * 270) * Math.PI / 180;
      const x1 = 50 + Math.cos(a) * 46.5, y1 = 50 + Math.sin(a) * 46.5;
      const x2 = 50 + Math.cos(a) * 49.5, y2 = 50 + Math.sin(a) * 49.5;
      return `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}"/>`;
    }).join("");
    const mini = o.mini ? " is-mini" : "";
    return `<div class="cl-gauge${mini}">
      <svg class="cl-gauge-svg" viewBox="0 0 100 100" role="img" aria-label="${esc(`${o.label} ${o.value}${o.unit || ""}`)}">
        <g class="cl-ticks">${ticks}</g>
        <circle class="cl-track" cx="50" cy="50" r="${CL_R}" stroke-dasharray="${track}" transform="rotate(135 50 50)"/>
        <circle class="cl-arc ${tone}" data-p="a" cx="50" cy="50" r="${CL_R}" stroke-dasharray="${dash}" transform="rotate(135 50 50)"/>
        <text class="cl-val mono" data-p="v" x="50" y="${o.sub ? 49 : 53}" text-anchor="middle">${esc(o.value)}<tspan class="cl-unit" dx="1">${esc(o.unit || "")}</tspan></text>
        ${o.sub ? `<text class="cl-sub mono" data-p="s" x="50" y="63" text-anchor="middle">${esc(o.sub)}</text>` : ""}
      </svg>
      <div class="cl-gauge-label mono">${esc(o.label)}</div>
    </div>`;
  }
  function clPill(label, value, tone) {
    return `<span class="cl-pill mono${tone ? ` ${tone}` : ""}" data-p="pill"><i>${esc(label)}</i><b>${esc(value)}</b></span>`;
  }
  const clInt = (v, unit = "") => { const n = fleetNum(v); return n === null ? "--" : `${Math.round(n)}${unit}`; };
  function clScopeHtml(key, metric, tone) {
    const trace = key ? spark(key, metric, tone) : "";
    return `<div class="cl-scope" aria-hidden="true"><span class="cl-scope-grid"></span><span class="cl-trace" data-p="trace">${trace}</span><span class="cl-scope-sweep"></span></div>`;
  }
  function clCardHtml(c) {
    const load = fleetNum(c.load) === null ? 0 : Math.max(0, Math.min(1, c.load / 100));
    const isStandby = c.kind === "gpu" && (c.state === "draining" || c.state === "offline");
    return `<article class="cl-card is-${esc(c.kind)}${isStandby ? " is-mob-standby" : ""}" data-fleet-key="${esc(c.key)}" data-state="${esc(c.state)}" data-mob-standby="${isStandby ? "1" : "0"}" ${c.holoNode ? `data-holo-node="${esc(c.holoNode)}"` : ""} style="--cl-load:${load.toFixed(2)}">
      <header class="cl-head">
        <span class="cl-led is-${esc(c.state)}" data-p="led" aria-hidden="true"></span>
        <div class="cl-titles"><div class="cl-name" data-p="name">${esc(c.title)}</div><div class="cl-subtitle mono" data-p="sub">${esc(c.subtitle)}</div></div>
        <span class="cl-badge mono ${c.badge ? (c.badgeTone || "") : "is-empty"}" data-p="badge">${esc(c.badge || "")}</span>
        ${c.ask || ""}
      </header>
      <div class="cl-gauges">${c.gauges.map(clGaugeHtml).join("")}</div>
      <div class="cl-pills">${c.pills.map((p) => clPill(p[0], p[1], p[2])).join("")}</div>
      ${c.scope || ""}
    </article>`;
  }

  /* Merge /api/status worker GPUs (gpus_live preferred) with /api/fleet/vitals gpus[] / gpu_thermals[]. */
  function clVitalsGpuFor(workerId, g, idx, count) {
    const v = fleetVitalsFresh();
    if (!v) return null;
    const flat = Array.isArray(v.gpus) ? v.gpus.filter((x) => String(x.worker_id) === String(workerId)) : [];
    if (g && g.uuid) { const hit = flat.find((x) => x.uuid && x.uuid === g.uuid); if (hit) return hit; }
    if (flat.length === count && flat[idx]) return flat[idx];
    if (count === 1) {
      const th = Array.isArray(v.gpu_thermals) ? v.gpu_thermals.find((x) => String(x.worker_id) === String(workerId)) : null;
      return flat[0] || th || null;
    }
    return null;
  }
  const clPick = (...vals) => { for (const v of vals) { const n = fleetNum(v); if (n !== null) return n; } return null; };

  function clGpuCards() {
    const out = [];
    fleetLiveWorkers().forEach((w) => {
      const id = String(w.worker_id || "");
      if (fleetIsNuc(id)) return;
      const rawList = Array.isArray(w.gpus_live) && w.gpus_live.length ? w.gpus_live : (Array.isArray(w.gpus) ? w.gpus : []);
      if (!rawList.length) return;   /* 0-GPU lanes live in the Standby footer pill */
      const status = String(w.status || "unknown");
      const cloud = fleetIsCloud(id);
      const hostLabel = cloud ? fleetDisplayName(id) : (fleetHostShort(id) || fleetDisplayName(id));
      const vh = (fleetVitalsFresh() || {});
      const thermRow = Array.isArray(vh.gpu_thermals) ? vh.gpu_thermals.find((x) => String(x.worker_id) === id) : null;
      const linked = Boolean(w.gpus_linked_active === true || (thermRow && thermRow.gpus_linked_active === true));
      const cards = rawList.map((g, idx) => {
        const vg = clVitalsGpuFor(id, g, idx, rawList.length) || {};
        const totalMb = clPick(g.vram_total_mb, vg.vram_total_mb, fleetNum(g.total_gb) !== null ? g.total_gb * 1024 : null);
        const usedMb = clPick(g.vram_used_mb, vg.vram_used_mb, fleetNum(g.used_gb) !== null ? g.used_gb * 1024 : null);
        return {
          idx, g, status,
          model: fleetCardModel(id, { total_gb: totalMb !== null ? totalMb / 1024 : null }, rawList.length),
          totalMb, usedMb,
          util: clPick(g.gpu_util_pct, g.util_pct, vg.gpu_util_pct, vg.util_pct),
          temp: clPick(g.temp_c, vg.temp_c),
          power: clPick(g.power_w, vg.power_w),
          cap: clPick(g.power_cap_w, vg.power_cap_w),
          fan: clPick(g.fan_pct, vg.fan_pct),
          clock: clPick(g.clock_mhz, vg.clock_mhz),
          name: String(g.name || vg.name || ""),
        };
      }).sort((a, b) => (b.totalMb || 0) - (a.totalMb || 0) || a.idx - b.idx);
      cards.forEach((c) => {
        const sizeGb = c.totalMb !== null ? c.totalMb / 1024 : null;
        const title = c.model ? `${hostLabel} ${c.model}` : (c.name ? `${hostLabel} ${c.name.replace(/^NVIDIA\s+(GeForce\s+)?/i, "")}` : `${hostLabel} GPU ${c.idx + 1}`);
        const vramPct = c.usedMb !== null && c.totalMb ? Math.min(100, (c.usedMb / c.totalMb) * 100) : null;
        const usedGb = c.usedMb !== null ? c.usedMb / 1024 : null;
        const vramSub = usedGb !== null && sizeGb ? `${usedGb.toFixed(1)}/${sizeGb.toFixed(sizeGb >= 10 ? 0 : 1)}G` : "";
        const draining = status === "draining";
        const hot = fleetNum(c.temp) !== null && c.temp >= CL_THERMAL_CRIMSON;
        const state = status === "active" ? (hot ? "hot" : "active") : draining ? "draining" : "offline";
        const gpuKey = sparkKeyGpu(id, c.idx, "util_pct");
        const powerTxt = c.power === null ? "--" : `${Math.round(c.power)} W`;
        const pills = [
          ["PWR", c.cap !== null ? `${powerTxt} / ${Math.round(c.cap)} W` : powerTxt, c.cap !== null && c.power !== null && c.power / c.cap >= 0.95 ? "is-amber" : ""],
          ["CLK", c.clock === null ? "--" : `${Math.round(c.clock)} MHz`],
          ["FAN", clInt(c.fan, "%")],
        ];
        out.push({
          key: `gpu:${id}:${c.idx}`, kind: "gpu", state,
          title, subtitle: [c.model || c.name || "", sizeGb ? `${sizeGb.toFixed(sizeGb >= 10 ? 0 : 1)} GB` : ""].filter(Boolean).join(" · ") || "GPU",
          badge: draining ? "Draining" : linked && rawList.length > 1 ? `Linked · ${rawList.length} GPUs` : "",
          badgeTone: draining ? "is-amber" : "is-gold",
          ask: askBtnHtml("gpu", `${id}|${c.idx}`, title),
          load: c.util,
          holoNode: "",
          gauges: [
            { id: "vram", label: "VRAM", pct: vramPct, value: vramPct === null ? "--" : String(Math.round(vramPct)), unit: vramPct === null ? "" : "%", sub: vramSub, tone: draining ? "is-amber" : vramPct !== null && vramPct >= 90 ? "is-crimson" : vramPct !== null && vramPct >= 80 ? "is-amber" : "is-gold" },
            { id: "util", label: "UTIL", pct: c.util, value: c.util === null ? "--" : String(Math.round(c.util)), unit: c.util === null ? "" : "%", tone: "is-cyan" },
            { id: "temp", label: "THERMAL", pct: c.temp, value: c.temp === null ? "--" : String(Math.round(c.temp)), unit: c.temp === null ? "" : "C", tone: clThermalTone(c.temp) },
          ],
          pills,
          scope: clScopeHtml(gpuKey, "util_pct", ""),
        });
      });
    });
    return out;
  }

  function clArcCard(d) {
    const v = fleetVitalsFresh();
    const arc = (v && v.arc) || null;
    const laya = (d.extras && d.extras.laya) || {};
    const online = Boolean(laya.online || (arc && (arc.laya_online || arc.status === "online" || arc.available)));
    const clock = arc ? clPick(arc.clock_mhz, arc.cur_clock_mhz, arc.freq_mhz) : null;
    const maxClk = arc ? clPick(arc.max_clock_mhz, arc.max_freq_mhz) : null;
    const freqPct = arc ? clPick(arc.freq_pct, clock !== null && maxClk ? (clock / maxClk) * 100 : null) : null;
    const temp = arc ? clPick(arc.temp_c) : null;
    const avg = clPick(laya.avg_ms, arc && arc.laya_latency_ms);
    const infer = clPick(laya.inferences, arc && arc.laya_inferences);
    const latPct = avg === null ? null : Math.min(100, avg);
    return {
      key: "nuc:arc140t", kind: "arc", state: online ? "active" : "offline",
      title: "NUC Arc 140T", subtitle: "LAYA System-1 · iGPU",
      badge: online ? "Online" : "Offline", badgeTone: online ? "is-cyan" : "is-dim",
      ask: askBtnHtml("laya", "arc140t", "NUC Arc 140T"),
      load: freqPct, holoNode: "nuc",
      gauges: [
        { id: "clk", label: "CLOCK", pct: freqPct, value: freqPct === null ? "--" : String(Math.round(freqPct)), unit: freqPct === null ? "" : "%", sub: clock !== null ? `${Math.round(clock)}MHz` : "", tone: "is-gold" },
        { id: "lat", label: "LATENCY", pct: latPct, value: avg === null ? "--" : String(Math.round(avg)), unit: avg === null ? "" : "ms", tone: avg !== null && avg > 80 ? "is-amber" : "is-cyan" },
        { id: "temp", label: "THERMAL", pct: temp, value: temp === null ? "--" : String(Math.round(temp)), unit: temp === null ? "" : "C", tone: clThermalTone(temp) },
      ],
      pills: [
        ["CLK", clock === null ? "--" : `${Math.round(clock)}${maxClk ? ` / ${Math.round(maxClk)}` : ""} MHz`],
        ["AVG", avg === null ? "--" : `${Math.round(avg)} ms`],
        ["CALLS", infer === null ? "--" : String(Math.round(infer))],
      ],
      scope: clScopeHtml("laya_ms", "laya_ms", ""),
    };
  }

  function clNpuCard() {
    const v = fleetVitalsFresh();
    const list = v && Array.isArray(v.npus) ? v.npus : [];
    const n = list.find((x) => x && x.host === "nuc") || list[0] || (v && v.npu) || null;
    const present = Boolean(n && (n.present === true || n.available === true || n.present === undefined));
    const have = Boolean(n && present);
    const active = have && (n.active === true || n.service_active === true);
    const util = have ? clPick(n.util_pct) : null;
    const clock = have ? clPick(n.clock_mhz, n.freq_mhz) : null;
    const maxClk = have ? clPick(n.max_clock_mhz, n.max_freq_mhz) : null;
    const clockPct = clock !== null && maxClk ? Math.min(100, (clock / maxClk) * 100) : null;
    const temp = have ? clPick(n.temp_c) : null;
    const mem = have ? clPick(n.mem_mb) : null;
    return {
      key: "nuc:npu", kind: "npu", state: have ? (active ? "active" : "idle") : "offline",
      title: "NUC Intel NPU 3", subtitle: `${have && fleetNum(n.tops) !== null ? n.tops : 13} TOPS${have && n.model ? ` · ${bgeShort(n.model)}` : ""}`,
      badge: have ? (active ? "Live" : "Stopped") : "Offline", badgeTone: have && active ? "is-cyan" : "is-dim",
      ask: askBtnHtml("npu", "nuc", "NUC Intel NPU 3"),
      load: util, holoNode: "nuc",
      gauges: [
        { id: "util", label: "UTIL", pct: util, value: util === null ? "--" : util.toFixed(util < 10 ? 1 : 0), unit: util === null ? "" : "%", tone: "is-cyan" },
        { id: "clk", label: "CLOCK", pct: clockPct, value: clockPct === null ? "--" : String(Math.round(clockPct)), unit: clockPct === null ? "" : "%", sub: clock !== null ? `${Math.round(clock)}MHz` : "", tone: "is-gold" },
        { id: "temp", label: "THERMAL", pct: temp, value: temp === null ? "--" : String(Math.round(temp)), unit: temp === null ? "" : "C", tone: clThermalTone(temp) },
      ],
      pills: [
        ["MEM", mem === null ? "--" : `${Math.round(mem)} MB`],
        ["CLK", clock === null ? "--" : `${Math.round(clock)}${maxClk ? ` / ${Math.round(maxClk)}` : ""} MHz`],
        ["PWR", have && n.power_state ? String(n.power_state) : "--"],
      ],
      scope: clScopeHtml("nuc_npu", "nuc_npu", "npu"),
    };
  }

  /* NUC Host header strip: four live mini radial gauges (CPU, RAM, NUC temp, NPU). */
  function clHostStripHtml() {
    const v = fleetVitalsFresh();
    const h = (v && v.host) || null;
    const list = v && Array.isArray(v.npus) ? v.npus : [];
    const n = list.find((x) => x && x.host === "nuc") || list[0] || (v && v.npu) || null;
    const cpu = h ? fleetNum(h.cpu_pct) : null;
    const ram = h ? fleetNum(h.ram_pct) : null;
    const temp = h ? fleetNum(h.temp_c) : null;
    const npu = n ? fleetNum(n.util_pct) : null;
    const ramSub = h && fleetNum(h.ram_used_gb) !== null && fleetNum(h.ram_total_gb) !== null ? `${Number(h.ram_used_gb).toFixed(1)}/${Number(h.ram_total_gb).toFixed(0)}G` : "";
    const g = (label, pct, value, unit, tone, sub) => clGaugeHtml({ label, pct, value, unit, tone, sub, mini: true });
    const meta = h && fleetNum(h.load_1m) !== null ? `load ${h.load_1m}${fleetNum(h.ncpu) !== null ? ` / ${h.ncpu} cores` : ""}` : "";
    return `<div class="cl-host-head"><span class="cl-led ${h ? "is-active" : "is-offline"}" data-p="hled" aria-hidden="true"></span><span class="cl-host-title mono">NUC Host</span><span class="cl-host-meta mono" data-p="hmeta">${esc(meta)}</span></div>
      <div class="cl-host-gauges">
        ${g("CPU", cpu, cpu === null ? "--" : String(Math.round(cpu)), cpu === null ? "" : "%", clLoadTone(cpu))}
        ${g("RAM", ram, ram === null ? "--" : String(Math.round(ram)), ram === null ? "" : "%", clLoadTone(ram, 80, 92), ramSub)}
        ${g("NUC TEMP", temp, temp === null ? "--" : String(Math.round(temp)), temp === null ? "" : "C", clThermalTone(temp))}
        ${g("NPU", npu, npu === null ? "--" : String(Math.round(npu)), npu === null ? "" : "%", "is-cyan")}
      </div>`;
  }

  /* Copy only the live bits (arc dashes, tone classes, readouts, scope traces) so CSS transitions
   * animate the gauges instead of the whole card being rebuilt every poll. */
  function clPatch(oldRoot, newRoot) {
    const o = oldRoot.querySelectorAll("[data-p]");
    const f = newRoot.querySelectorAll("[data-p]");
    if (o.length !== f.length) return false;
    for (let i = 0; i < f.length; i += 1) {
      ["class", "stroke-dasharray"].forEach((a) => {
        const nv = f[i].getAttribute(a);
        if (nv !== null && o[i].getAttribute(a) !== nv) o[i].setAttribute(a, nv);
      });
      if (o[i].innerHTML !== f[i].innerHTML) o[i].innerHTML = f[i].innerHTML;
    }
    ["class", "data-state", "data-mob-standby", "style"].forEach((a) => {
      const nv = newRoot.getAttribute(a);
      if (nv !== null && oldRoot.getAttribute(a) !== nv) oldRoot.setAttribute(a, nv);
    });
    return true;
  }

  function renderFleetBars(d) {
    const root = $("fleet-bars-root");
    if (!root) return;
    const cards = clGpuCards(d);
    cards.push(clArcCard(d));
    cards.push(clNpuCard());
    const strip = $("fleet-host-strip");
    if (strip) {
      const html = clHostStripHtml();
      if (strip.getAttribute("data-sig") === "1") {
        const tmp = document.createElement("div");
        tmp.innerHTML = html;
        if (!clPatch(strip, tmp)) strip.innerHTML = html;
      } else { strip.innerHTML = html; strip.setAttribute("data-sig", "1"); }
    }
    const sig = cards.map((c) => c.key).join("|");
    if (root.getAttribute("data-sig") !== sig) {
      root.setAttribute("data-sig", sig);
      root.innerHTML = cards.map(clCardHtml).join("");
      syncMobileStandbySummary();
      return;
    }
    const live = root.querySelectorAll(".cl-card");
    cards.forEach((c, i) => {
      const tmp = document.createElement("div");
      tmp.innerHTML = clCardHtml(c);
      const fresh = tmp.firstElementChild;
      if (!live[i] || !clPatch(live[i], fresh)) { if (live[i]) live[i].replaceWith(fresh); }
    });
  }

  function renderSystem() {
    const d = state.systemData;
    if (!d) return;
    const st = d.status || {};
    const diff = st.diffuser || { workers: [], online: false };
    const nod = st.nod || {};
    const gw = st.gateway || {};
    const sl = st.streamline || { requirements: [] };

    const sub = $("fleet-summary-sub");
    if (sub) sub.textContent = `${diff.active_workers || 0} active lanes · ${(gw.models || []).length} models · Nod ${nod.latency_ms ?? "--"}ms`;

    const gpuWorkers = (diff.workers || []).filter((w) => w.gpus && w.gpus.length && !fleetIsNuc(w.worker_id));
    const cloudWorkers = (diff.workers || []).filter((w) => fleetIsCloud(w.worker_id) && (!w.gpus || !w.gpus.length));

    const dialCards = [];
    gpuWorkers.forEach((w) => {
      w.gpus.forEach((g, idx) => {
        if (fleetNum(g.total_gb) === null) return;
        const used = g.used_gb ?? 0;
        const total = g.total_gb || 1;
        const free = g.free_gb ?? Math.max(0, total - used);
        const pct = Math.min(100, Math.round((used / total) * 100));
        const util = Math.min(100, Math.round(Number(g.util_pct ?? 0)));
        const cOuter = 263.9;
        const offOuter = (cOuter - (cOuter * pct) / 100).toFixed(1);
        const cInner = 207.3;
        const offInner = (cInner - (cInner * util) / 100).toFixed(1);
        const vramColor = w.status === "draining" ? "#F5B841" : pct > 85 ? "#FB7185" : "#DFB977";
        const hostTitle = w.gpus.length > 1 ? `${fleetHostShort(w.worker_id)} · ${fleetCardLabel(w.worker_id, g, idx, w.gpus.length)}` : fleetDisplayName(w.worker_id);
        const statusDot = w.status === "active" ? "dot-pass" : w.status === "draining" ? "dot-warn" : "dot-fail";
        dialCards.push(`
          <div class="flight-dial-card">
            <svg class="dial-svg" viewBox="0 0 106 106" aria-label="${esc(hostTitle)} ${pct}% VRAM">
              <circle cx="53" cy="53" r="42" fill="none" stroke="rgba(255,245,232,0.08)" stroke-width="6"/>
              <circle cx="53" cy="53" r="42" fill="none" stroke="${vramColor}" stroke-width="6" stroke-linecap="round"
                      stroke-dasharray="${cOuter}" stroke-dashoffset="${offOuter}" transform="rotate(-90 53 53)"/>
              <circle cx="53" cy="53" r="33" fill="none" stroke="rgba(255,245,232,0.06)" stroke-width="4"/>
              <circle cx="53" cy="53" r="33" fill="none" stroke="#4ADE80" stroke-width="4" stroke-linecap="round"
                      stroke-dasharray="${cInner}" stroke-dashoffset="${offInner}" transform="rotate(-90 53 53)"/>
              <text x="53" y="51" text-anchor="middle" fill="#F7F2EA" font-size="19" font-weight="600" class="mono">${pct}%</text>
              <text x="53" y="65" text-anchor="middle" fill="#8A7B72" font-size="8.5" class="mono">VRAM</text>
            </svg>
            <div class="dial-meta">
              <div class="dial-host">${esc(hostTitle)}</div>
              <div class="dial-stat-big mono">${used.toFixed(1)} / ${total.toFixed(1)} GB</div>
              <div class="dial-stat-sub mono">${free.toFixed(1)} GB free · ${util}% compute</div>
              <span class="dot-indicator ${statusDot}" style="margin-top:4px">${esc(w.status)}</span>
            </div>
          </div>
        `);
      });
    });

    const cloudChips = cloudWorkers.map((w) => {
      const dotCls = w.status === "active" ? "dot-pass" : w.status === "draining" ? "dot-warn" : "dot-fail";
      const extra = /colab/.test(String(w.worker_id || "").toLowerCase()) ? fleetColabPlateNote() : "";
      const detail = [w.status || "unknown", `${Number(w.capability_count || 0)} caps`, extra].filter(Boolean).join(" · ");
      return `<span class="cloud-lane-chip" title="${esc(fleetDisplayName(w.worker_id))}"><span class="dot-indicator ${dotCls}">${esc(fleetDisplayName(w.worker_id))}</span><span class="muted mono">${esc(detail)}</span></span>`;
    });
    FLEET_HOSTS.filter((h) => h.cloud).forEach((h) => {
      const present = (diff.workers || []).some((w) => h.match.some((m) => String(w.worker_id || "").toLowerCase().includes(m)));
      if (!present) cloudChips.push(`<span class="cloud-lane-chip mono is-absent"><span class="led-dot"></span><span>${esc(h.name)}</span><span class="muted">not enrolled</span></span>`);
    });
    const cloudHtml = cloudChips.join("");

    if (!$("fleet-bars-root")) {
      $("sys-workers-list").innerHTML = `
        <div class="fleet-vitals-ribbon" id="fleet-vitals-ribbon" role="status" aria-label="Fleet vitals and guardrails" hidden></div>
        <div class="fleet-topo-stage" id="fleet-topo-stage" hidden>
          <div class="fleet-topo-view" id="fleet-topo-wrap">
            <div class="fleet-topo-hud">
              <span class="hud-section-label">3D Fleet Topology</span>
              <div class="fleet-cam-presets" role="group" aria-label="Camera presets">
                <button type="button" class="fleet-cam-pill mono is-active" data-fleet-cam="orbit" aria-pressed="true">Orbit</button>
                <button type="button" class="fleet-cam-pill mono" data-fleet-cam="top" aria-pressed="false">Top-Down</button>
                <button type="button" class="fleet-cam-pill mono" data-fleet-cam="focus" aria-pressed="false">Focus Linked</button>
                <button type="button" class="fleet-cam-pill fleet-tour-pill mono" id="btn-fleet-autotour" aria-pressed="false" title="Cinematic orbital fly-through of the live fleet. Drag, zoom, a preset or a node click hands the camera back."><span class="tour-led" aria-hidden="true"></span>Auto-Tour</button>
              </div>
              <span class="fleet-topo-legend mono" role="group" aria-label="Spotlight nodes by category"><button type="button" class="lg-pill" data-fleet-cat="idle" aria-pressed="false" title="Spotlight idle nodes"><i class="lg lg-idle"></i>Idle</button><button type="button" class="lg-pill" data-fleet-cat="busy" aria-pressed="false" title="Spotlight computing nodes"><i class="lg lg-busy"></i>Computing</button><button type="button" class="lg-pill" data-fleet-cat="linked" aria-pressed="false" title="Spotlight linked multi-GPU pods"><i class="lg lg-linked"></i>Linked</button><button type="button" class="lg-pill" data-fleet-cat="drain" aria-pressed="false" title="Spotlight draining nodes"><i class="lg lg-drain"></i>Draining</button><button type="button" class="lg-pill" data-fleet-cat="hot" aria-pressed="false" title="Spotlight nodes with GPU at or above 75C, or VRAM at or above 90%"><i class="lg lg-hot"></i>Thermal / High VRAM</button></span>
            </div>
            <div class="fleet-3d-labels" id="fleet-3d-labels"></div>
            <div class="fleet-topo-loading mono">Loading 3D map...</div>
            <div class="fleet-topo-hint mono">Drag to orbit · Scroll to zoom · Click a node or label</div>
            <button type="button" class="hw-btn hw-btn-sm fleet-topo-reset" id="btn-fleet-reset">Reset View</button>
          </div>
          <aside class="fleet-inspector" id="fleet-inspector" aria-live="polite" aria-label="Node Inspector"></aside>
        </div>
        <div id="fleet-2d-block">
          <div class="hud-section-label" style="margin-bottom:10px">GPUs &amp; NPUs</div>
          <div class="cl-host-strip" id="fleet-host-strip" aria-label="NUC host gauges"></div>
          <div class="fleet-bars fleet-cluster" id="fleet-bars-root"></div>
          <div class="fleet-mob-standby-row" id="fleet-mob-standby-row" hidden></div>
          <div class="hud-section-label" style="margin:18px 0 10px">Cloud Lanes</div>
          <div class="cloud-lanes-row" id="fleet-cloud-root"></div>
          <div class="hud-section-label" style="margin:18px 0 10px">VRAM Dials</div>
          <div class="fleet-dials-row" id="fleet-dials-root"></div>
        </div>
        <div class="fleet-standby-row" id="fleet-standby-root"></div>
        <div class="fleet-power-panel" id="fleet-power-panel"></div>
        <div class="fleet-mob-diag-bar" id="fleet-mob-diag-bar">
          <button type="button" class="hw-btn hw-btn-sm fleet-mob-diag-btn" id="btn-fleet-mob-diag" aria-expanded="false" aria-controls="fleet-diag-sheet">System Diagnostics (Runway &amp; Receipts)</button>
        </div>
        <div class="fleet-diag-sheet" id="fleet-diag-sheet">
          <div class="fleet-runway-panel" id="fleet-runway-panel" aria-live="polite"></div>
          <div class="fleet-receipts-panel" id="fleet-receipts-panel"></div>
        </div>
        <div class="fleet-jobs-head">
          <span class="hud-section-label">Diffuser Jobs</span>
          <span class="mono muted fleet-jobs-sub" id="fleet-jobs-sub"></span>
        </div>
        <div class="fleet-jobs-card" id="fleet-jobs-root"></div>
      `;
      const resetBtn = $("btn-fleet-reset");
      if (resetBtn) resetBtn.addEventListener("click", () => { if (fleetMap.core) fleetMap.core.resetView(); setFleetTour(false); setFleetCamPill("orbit"); setFleetCategory(""); });
      const tourBtn = $("btn-fleet-autotour");
      if (tourBtn) tourBtn.addEventListener("click", () => setFleetTour(!fleetMap.tour));
      syncFleetTourBtn();
      document.querySelectorAll("[data-fleet-cat]").forEach((b) => b.addEventListener("click", () => {
        const cat = b.getAttribute("data-fleet-cat") || "";
        setFleetCategory(fleetMap.category === cat ? "" : cat);
      }));
      document.querySelectorAll("[data-fleet-cam]").forEach((b) => b.addEventListener("click", () => {
        const mode = b.getAttribute("data-fleet-cam");
        setFleetTour(false);
        setFleetCamPill(mode);
        if (fleetMap.core && fleetMap.core.setCameraPreset) fleetMap.core.setCameraPreset(mode);
      }));
      renderFleetInspector();
      renderFleetJobs();
      renderFleetVitalsRibbon();
      renderFleetRunwayPanel();
      loadFleetRunway(false);
      const diagBtn = $("btn-fleet-mob-diag");
      const diagSheet = $("fleet-diag-sheet");
      if (diagBtn && diagSheet && !diagBtn.dataset.bound) {
        diagBtn.dataset.bound = "1";
        diagBtn.addEventListener("click", () => {
          const on = !diagSheet.classList.contains("is-mob-open");
          diagSheet.classList.toggle("is-mob-open", on);
          diagBtn.classList.toggle("is-active", on);
          diagBtn.setAttribute("aria-expanded", String(on));
          diagBtn.textContent = on ? "Hide System Diagnostics" : "System Diagnostics (Runway & Receipts)";
          if (on) loadFleetRunway(false);
        });
      }
      renderPowerPanel();
      renderFleetReceiptsPanel();
      applyFleetView();
    }
    renderFleetBars(d);
    const sbRoot = $("fleet-standby-root");
    if (sbRoot) { const sb = fleetStandbyPillHtml(); sbRoot.innerHTML = sb; sbRoot.hidden = !sb; }
    syncMobileStandbySummary();
    $("fleet-cloud-root").innerHTML = cloudHtml || emptyState("No cloud lanes reported by Diffuser.");
    $("fleet-dials-root").innerHTML = dialCards.join("") || emptyState("No local GPU telemetry available.", diff.online ? "Diffuser reports no GPU workers right now." : "Diffuser is unreachable.");
    renderPowerPanel();

    const cartHtml = (d.cartridges || [])
      .map((c) => {
        const active = c.id === d.active_cartridge;
        const disabled = !c.selectable;
        return `<div class="cartridge-slot ${active ? "is-active" : ""} ${disabled ? "is-disabled" : ""}">
          <div class="cartridge-slot-top">
            <span class="cartridge-slot-name">${esc(c.label)}</span>
            ${
              active
                ? `<span class="pill pill-brass mono">ACTIVE</span>`
                : disabled
                ? `<span class="pill pill-crimson mono">LOCKED</span>`
                : `<button type="button" class="hw-btn hw-btn-sm" data-select-cart="${esc(c.id)}">Load</button>`
            }
          </div>
          <div class="cartridge-slot-hw mono">${esc(c.hardware)}</div>
        </div>`;
      })
      .join("");

    const nodCfg = nod.configuration || {};
    const n8n = (d.extras && d.extras.n8n) || {};
    const linksHtml = `
      <div class="link-tile">
        <div class="link-tile-head mono"><span>NOD HARNESS</span><span class="dot-indicator ${nod.online ? "dot-pass" : "dot-fail"}">${nod.online ? "OK" : "OFF"}</span></div>
        <div class="link-tile-val mono">${nod.latency_ms ?? "--"}ms</div>
        <div class="link-tile-sub mono">${esc(nodCfg.model || "--")} · MCP ${nod.online ? (nodCfg.integrationsReady ? "ready" : "wait") : "--"}</div>
      </div>
      <div class="link-tile">
        <div class="link-tile-head mono"><span>GATEWAY 5828</span><span class="dot-indicator ${gw.online ? "dot-pass" : "dot-fail"}">${gw.online ? "OK" : "OFF"}</span></div>
        <div class="link-tile-val mono">${gw.latency_ms ?? "--"}ms</div>
        <div class="link-tile-sub mono">${(gw.models || []).length} models exposed</div>
      </div>
      <div class="link-tile">
        <div class="link-tile-head mono"><span>DIFFUSER 5820</span><span class="dot-indicator ${diff.online ? "dot-pass" : "dot-fail"}">${diff.online ? "OK" : "OFF"}</span></div>
        <div class="link-tile-val mono">${diff.latency_ms ?? "--"}ms</div>
        <div class="link-tile-sub mono">${diff.active_workers || 0} workers accepting</div>
      </div>
      <div class="link-tile">
        <div class="link-tile-head mono"><span>LAYA 140T</span><span class="dot-indicator ${d.extras && d.extras.laya && d.extras.laya.online ? "dot-pass" : "dot-standby"}">${d.extras && d.extras.laya && d.extras.laya.online ? "GPU" : "STANDBY"}</span></div>
        <div class="link-tile-val mono">${d.extras && d.extras.laya && d.extras.laya.avg_ms != null ? d.extras.laya.avg_ms + "ms" : "--"}</div>
        <div class="link-tile-sub mono">System-1 · Arc 140T (${(d.extras && d.extras.laya && d.extras.laya.inferences) || 0} calls)</div>
      </div>
      <div class="link-tile n8n-card ${n8n.online ? "is-live" : "is-offline"}">
        <div class="link-tile-head mono"><span>N8N WORKFLOWS</span><span class="dot-indicator ${n8n.online ? "dot-pass" : "dot-fail"}">${n8n.online ? "LIVE" : "OFFLINE"}</span></div>
        <div class="link-tile-val mono">${n8n.online && n8n.latency_ms != null ? n8n.latency_ms + "ms" : "--"}</div>
        <div class="n8n-actions">
          <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-n8n-open>Open n8n</button>
          <button type="button" class="hw-btn hw-btn-sm" data-n8n-copy-mcp ${n8n.mcp_endpoint ? "" : "disabled"}>Copy MCP endpoint</button>
        </div>
      </div>
      <div class="link-tile">
        <div class="link-tile-head mono"><span>X BRIDGE / SHAKER</span><span class="dot-indicator ${d.x_bridge && d.x_bridge.online ? (d.x_bridge.session_state === "READY" ? "dot-pass" : "dot-warn") : "dot-fail"}">${d.x_bridge && d.x_bridge.online ? esc(d.x_bridge.session_state || "UP") : "OFF"}</span></div>
        <div class="link-tile-val mono">${d.x_bridge && d.x_bridge.nl ? esc(d.x_bridge.nl.nl_clock) : "--:--"}</div>
        <div class="link-tile-sub mono">${d.x_bridge && d.x_bridge.nl ? (d.x_bridge.nl.awake ? "NL Active" : "NL Sleeping") + " · " + esc(d.x_bridge.session_handle || "1-time login") : "Bridge offline"}</div>
      </div>
      <div class="link-tile">
        <div class="link-tile-head mono"><span>STREAMLINE</span><span class="dot-indicator ${sl.online ? "dot-pass" : "dot-fail"}">${sl.online ? "OK" : "OFF"}</span></div>
        <div class="link-tile-val mono">${(sl.requirements || []).length} REQs</div>
        <div class="link-tile-sub mono">cavalier-nod-mfd</div>
      </div>
    `;

    const reqPips = (sl.requirements || [])
      .map((r) => `<div class="req-pip mono" title="${esc(r.statement)}"><span>${esc(r.req_id)}</span><span class="pill pill-brass">${esc(r.stage)}</span></div>`)
      .join("");

    const auditHtml = (d.audit_log || [])
      .slice(0, 8)
      .map((a) => `<div class="mono" style="font-size:11px;color:var(--ink-secondary)"><span class="muted">${esc(a.ts)}</span> · <span style="color:var(--champagne-soft)">${esc(a.action)}</span> · ${esc(a.detail)}</div>`)
      .join("");

    const capSummary = (diff.workers || [])
      .map((w) => `<div class="mono" style="font-size:11px;color:var(--ink-secondary)"><strong style="color:var(--ink)">${esc(fleetDisplayName(w.worker_id))}</strong>: ${(w.capabilities || []).map((c) => esc(String(c))).join(", ")}</div>`)
      .join("");

    const prevDiag = $("sys-diag-drawer");
    const diagOpen = Boolean(prevDiag && prevDiag.open);
    $("sys-right-pane").innerHTML = `
      <div class="hud-section-label mono" style="margin:18px 0 10px">Model Cartridge Bay</div>
      <div class="cartridge-bay-grid">${cartHtml}</div>
      <div class="oauth-card" id="chatgpt-oauth-panel">${renderChatGptOAuthHtml(d.nod_models)}</div>

      <div class="hud-section-label mono" style="margin:18px 0 10px">Subsystem Links</div>
      <div class="link-matrix-grid">${linksHtml}</div>

      ${reqPips ? `<div class="hud-section-label mono" style="margin:18px 0 10px">Streamline · cavalier-nod-mfd</div><div class="req-strip">${reqPips}</div>` : ""}

      <details class="hud-drawer" id="sys-diag-drawer" style="margin-top:16px" ${diagOpen ? "open" : ""}>
        <summary class="hud-drawer-sum mono">
          <span>Diagnostics, Capabilities &amp; Audit Log</span>
          <span>Inspect <span class="chev chev-down" aria-hidden="true"></span></span>
        </summary>
        <div class="hud-drawer-body">
          ${capSummary}
          <div style="border-top:1px solid var(--hairline-soft);padding-top:8px;display:flex;flex-direction:column;gap:4px">${auditHtml || `<span class="muted mono">No events yet.</span>`}</div>
        </div>
      </details>
    `;

    $("sys-right-pane").querySelectorAll("[data-select-cart]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const cid = btn.getAttribute("data-select-cart");
        const { ok, data } = await api("/api/system/cartridge", { method: "POST", body: { cartridge_id: cid } });
        if (ok) {
          showToast(`Cartridge loaded: ${cid}`);
          await Promise.all([refreshStatus(true), loadSystem(true)]);
        } else {
          showToast(data.message || "Cartridge unavailable", true);
        }
      });
    });
    const openN8n = $("sys-right-pane").querySelector("[data-n8n-open]");
    if (openN8n) openN8n.addEventListener("click", openN8nTab);
    const copyMcp = $("sys-right-pane").querySelector("[data-n8n-copy-mcp]");
    if (copyMcp) {
      copyMcp.addEventListener("click", async () => {
        const ok = await copyText(n8n.mcp_endpoint || "");
        copyMcp.textContent = ok ? "Copied" : "Copy failed";
        setTimeout(() => { copyMcp.textContent = "Copy MCP endpoint"; }, 1200);
      });
    }
    bindChatGptOAuthEvents();
  }

  function openN8nTab() {
    const url = (state.systemData && state.systemData.extras && state.systemData.extras.n8n && state.systemData.extras.n8n.url) || "https://n8n.thaladex.app";
    window.open(url, "_blank", "noopener");
  }

  async function loadSystem(force = false) {
    loadFleetJobs();
    loadFleetVitals();
    loadFleetPower(force);
    loadFleetReceiptsPanel(force);
    const { ok, data } = await api("/api/system" + (force ? "?refresh=1" : ""));
    if (!ok) return;
    state.systemData = data;
    state.status = data.status;
    state.statusFetchedAt = Date.now();
    telemetryStore.publish("status", data.status);
    telemetryStore.publish("system", data);
  }

  /* ============================================================
   * v21 REQ-10: FLEET 3D TOPOLOGY (B2) + LIVE DIFFUSER JOB FLOW
   * One honest model ("fleetTopo") feeds the 3D map, the Node Inspector and Ask.
   * Built only from /api/status, /api/system and /api/fleet/jobs. Friendly names only.
   * ============================================================ */

  function fleetViewPref() {
    try {
      const v = localStorage.getItem(FLEET_VIEW_KEY);
      if (v === "3d" || v === "2d") return v;
    } catch {}
    return spatialIsMobile() || prefersReducedMotion() ? "2d" : "3d";
  }
  function fleet3dWanted() {
    return fleetMap.view === "3d" && spatial.on && !fleetMap.paused;
  }
  function renderFleetViewToggle() {
    const show3d = fleet3dWanted();
    document.querySelectorAll("[data-fleet-view]").forEach((b) => {
      const on = (b.getAttribute("data-fleet-view") === "3d") === show3d;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    const b3 = document.querySelector('[data-fleet-view="3d"]');
    if (b3) {
      b3.title = fleetMap.paused
        ? `3D paused: ${FLEET_REASONS[fleetMap.paused] || "guardrail"}. Click to retry.`
        : spatial.on ? "Interactive 3D fleet topology" : "Turns on Spatial Mode and shows the 3D fleet map";
    }
  }
  function applyFleetView() {
    if (!fleetMap.view) fleetMap.view = fleetViewPref();
    renderFleetViewToggle();
    const stage = $("fleet-topo-stage");
    const block = $("fleet-2d-block");
    if (!stage || !block) return;
    const want = fleet3dWanted();
    stage.hidden = !want;
    block.hidden = want;
    if (!want) { stopFleetMap(); return; }
    if (state.activePage === "system") startFleetMap();
    if (fleetMap.core) fleetMap.core.setActive(state.activePage === "system");
  }
  function setFleetView(view) {
    fleetMap.view = view === "3d" ? "3d" : "2d";
    fleetMap.paused = "";
    try { localStorage.setItem(FLEET_VIEW_KEY, fleetMap.view); } catch {}
    if (fleetMap.view === "3d" && !spatial.on) { setSpatialMode(true); return; }  // startSpatial re-applies
    applyFleetView();
  }
  function stopFleetMap() {
    fleetMap.token++;
    fleetMap.loading = false;
    if (fleetMap.core) { try { fleetMap.core.dispose(); } catch {} }
    fleetMap.core = null;
    const stage = $("fleet-topo-stage");
    if (stage) stage.classList.remove("is-ready");
  }
  function fleetMapFallback(reason) {
    stopFleetMap();
    fleetMap.paused = reason || "guardrail";
    applyFleetView();
    showToast(`3D Fleet map paused, showing 2D bars: ${FLEET_REASONS[fleetMap.paused] || "guardrail tripped"}.`);
  }
  async function startFleetMap() {
    if (fleetMap.core || fleetMap.loading) return;
    const wrap = $("fleet-topo-wrap");
    const stage = $("fleet-topo-stage");
    if (!wrap || !stage) return;
    fleetMap.loading = true;
    const token = ++fleetMap.token;
    let mod;
    try {
      mod = await import("/spatial-fleet.js?v=108");
    } catch {
      if (token === fleetMap.token) { fleetMap.loading = false; fleetMapFallback("load-failed"); }
      return;
    }
    if (token !== fleetMap.token) return;
    fleetMap.loading = false;
    publishFleetTopo();
    fleetMap.core = mod.start({
      wrap,
      labels: $("fleet-3d-labels"),
      telemetry: window.__cavalierTelemetry,
      mobile: spatialIsMobile(),
      onSelect: (key) => { if (token === fleetMap.token) selectFleetNode(key); },
      onReady: () => { if (token === fleetMap.token) stage.classList.add("is-ready"); },
      onFallback: (reason) => { if (token === fleetMap.token) fleetMapFallback(reason); },
      onTourEnd: () => { if (token === fleetMap.token) { fleetMap.tour = false; syncFleetTourBtn(); } },
    });
    if (fleetMap.core) {
      fleetMap.core.setSelected(fleetMap.selected);
      if (fleetMap.category && fleetMap.core.setCategoryFilter) fleetMap.core.setCategoryFilter(fleetMap.category);
      if (fleetMap.tour && fleetMap.core.setAutoTour) fleetMap.tour = fleetMap.core.setAutoTour(true);
      syncFleetTourBtn();
      fleetMap.core.setActive(state.activePage === "system");
    }
  }
  /* v35: interactive legend spotlight. One category at a time; clicking the active pill again
   * (or Reset View) clears it. Survives a 3D map restart because it lives on fleetMap. */
  function setFleetCategory(cat) {
    fleetMap.category = cat || "";
    document.querySelectorAll("[data-fleet-cat]").forEach((b) => {
      const on = b.getAttribute("data-fleet-cat") === fleetMap.category;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    const legend = document.querySelector("#fleet-topo-wrap .fleet-topo-legend");
    if (legend) legend.classList.toggle("has-filter", !!fleetMap.category);
    if (fleetMap.core && fleetMap.core.setCategoryFilter) fleetMap.core.setCategoryFilter(fleetMap.category);
  }
  /* v38: cinematic Auto-Tour toggle. The 3D core ends the tour itself on drag, zoom, a camera
   * preset or a node click (onTourEnd); reduced motion keeps the toggle disabled. */
  function setFleetTour(on) {
    const want = Boolean(on) && !prefersReducedMotion();
    fleetMap.tour = want && fleetMap.core && fleetMap.core.setAutoTour ? fleetMap.core.setAutoTour(true) : false;
    if (!fleetMap.tour && fleetMap.core && fleetMap.core.setAutoTour) fleetMap.core.setAutoTour(false);
    if (fleetMap.tour) setFleetCamPill("");
    syncFleetTourBtn();
  }
  function syncFleetTourBtn() {
    const b = $("btn-fleet-autotour");
    if (!b) return;
    const reduced = prefersReducedMotion();
    b.disabled = reduced;
    b.classList.toggle("is-active", Boolean(fleetMap.tour));
    b.setAttribute("aria-pressed", String(Boolean(fleetMap.tour)));
    b.title = reduced
      ? "Auto-Tour is off while your system asks for reduced motion"
      : "Cinematic orbital fly-through of the live fleet. Drag, zoom, a preset or a node click hands the camera back.";
  }
  function setFleetCamPill(mode) {
    document.querySelectorAll("[data-fleet-cam]").forEach((b) => {
      const on = b.getAttribute("data-fleet-cam") === mode;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", String(on));
    });
  }
  function selectFleetNode(key) {
    if (fleetMap.tour) setFleetTour(false);
    fleetMap.selected = key || "";
    if (fleetMap.core) fleetMap.core.setSelected(fleetMap.selected);
    renderFleetInspector();
  }

  /* Friendly worker names only (never hostnames or addresses). */
  function fleetFriendlyWorker(workerId) { return fleetDisplayName(workerId); }
  function fleetNodeKeyForWorker(workerId) {
    const k = fleetWorkerKeys(fleetLiveWorkers()).get(String(workerId || ""));
    if (k) return k;
    const h = fleetHostFor(workerId);
    if (h) return h.key;
    return fleetIsNuc(workerId) ? "nuc" : "";
  }
  function fmtElapsed(ms) {
    const n = fleetNum(ms);
    if (n === null) return "--";
    if (n < 1000) return `${Math.round(n)}ms`;
    if (n < 60000) return `${(n / 1000).toFixed(1)}s`;
    const secs = Math.round(n / 1000);
    if (secs < 3600) return `${Math.floor(secs / 60)}m ${secs % 60}s`;
    return `${Math.floor(secs / 3600)}h ${Math.floor((secs % 3600) / 60)}m`;
  }
  function jobTone(status) {
    const s = String(status || "").toLowerCase();
    if (JOB_ACTIVE_STATES.has(s)) return "is-warn";
    if (s === "succeeded") return "is-pass";
    if (s === "failed" || s === "timeout" || s === "rejected" || s === "expired") return "is-fail";
    return "";
  }

  /* Compact live stat for the 3D pill labels: "7.4/20 GB", "27%", "Idle", "5 lanes". */
  function fleetMicroStat(node) {
    if (node.state === "offline") return "Offline";
    if (node.state === "draining") return "Draining";
    if (node.state === "standby") return "Standby (0 GPU)";
    const vram = node.vramTotal ? `${node.vramUsed.toFixed(1)}/${node.vramTotal >= 10 ? node.vramTotal.toFixed(0) : node.vramTotal.toFixed(1)} GB` : "";
    if (node.state === "busy") {
      if (node.util !== null && node.util >= 1) return `${Math.round(node.util)}%`;
      if (node.running) return `${node.running} job${node.running > 1 ? "s" : ""}`;
      return vram || "Computing";
    }
    if (node.kind === "cloud") return "Idle";
    return vram || "Idle";
  }

  function buildFleetTopo() {
    const st = state.status || {};
    const diff = st.diffuser || { online: false, workers: [] };
    const workers = Array.isArray(diff.workers) ? diff.workers : [];
    const jobsData = telemetryStore.get("fleetJobs");
    const jobs = jobsData && Array.isArray(jobsData.jobs) ? jobsData.jobs : [];
    const now = Date.now();
    const fresh = Boolean(state.statusFetchedAt) && now - state.statusFetchedAt < FLEET_STALE_MS;
    const nodes = {};
    const keys = fleetWorkerKeys(workers);
    const keyOf = (id) => keys.get(String(id || "")) || fleetNodeKeyForWorker(id);

    const jobsFor = (key) => jobs.filter((j) => keyOf(j.worker_id) === key);
    const flowOf = (list) => list.some((j) => {
      if (JOB_ACTIVE_STATES.has(String(j.status))) return true;
      const done = Date.parse(j.completed_at || "");
      return !Number.isNaN(done) && now - done < FLEET_RECENT_JOB_MS;
    });
    // v38: conduit pulse mode from real job state: "running" while a job is active on the
    // lane, "recent" when one completed within FLEET_PULSE_RECENT_MS, else "" (quiet).
    const pulseOf = (list) => {
      if (list.some((j) => JOB_ACTIVE_STATES.has(String(j.status)))) return "running";
      return list.some((j) => {
        const done = Date.parse(j.completed_at || "");
        return !Number.isNaN(done) && now - done >= 0 && now - done < FLEET_PULSE_RECENT_MS;
      }) ? "recent" : "";
    };
    const rankOf = (id) => { const h = fleetHostFor(id); const i = h ? FLEET_HOSTS.indexOf(h) : -1; return i < 0 ? 99 : i; };
    const entries = [];

    // v24 REQ-13: one node per enrolled worker (NUC workers fold into the hub below).
    workers.forEach((w) => {
      const id = String(w.worker_id || "");
      if (fleetIsNuc(id)) return;
      const key = keyOf(id);
      const cloud = fleetIsCloud(id);
      const cards = fleetCards(w);
      const status = String(w.status || "unknown");
      const vitHost = ((fleetVitalsFresh() || {}).gpu_thermals || []).find((g) => {
        const gh = String(g.host || g.worker_id || "").toLowerCase();
        return gh && (gh === key || gh.includes(key));
      });
      const gpusLinkedActive = Boolean(
        w.gpus_linked_active === true || (vitHost && vitHost.gpus_linked_active === true)
      );
      const linked = !cloud && cards.length >= 2 && gpusLinkedActive;
      const myJobs = jobsFor(key);
      const node = {
        key, name: fleetWorkerTitle(w), short: fleetHostShort(id), kind: cloud ? "cloud" : "gpu",
        mode: cloud ? "cloud" : linked ? "linked" : cards.length >= 2 ? "independent" : cards.length === 1 ? "single" : "nogpu",
        state: "offline", statusText: "Offline", workerStatus: status,
        gpus: cards, gpuCount: cards.length, linked, gpusLinkedActive,
        gpusLinkedReason: String(w.gpus_linked_reason || (vitHost && vitHost.gpus_linked_reason) || ""),
        coCompute: false, badge: "",
        vramFrac: null, vramUsed: null, vramTotal: null, util: null,
        capabilities: Array.from(new Set(w.capabilities || [])), jobs: myJobs.slice(0, 6), running: 0, flow: false, workerIds: [id],
      };
      const pool = fleetPoolOf(cards);
      if (pool) {
        node.vramTotal = pool.total;
        node.vramUsed = pool.used;
        node.vramFrac = pool.total ? pool.used / pool.total : null;
      } else {
        const t = fleetNum(w.vram_total_gb);
        const f = fleetNum(w.live_vram_free_gb) ?? fleetNum(w.vram_free_gb);
        if (t !== null && t > 0 && f !== null) {
          node.vramTotal = t;
          node.vramUsed = Math.max(0, t - Math.min(t, f));
          node.vramFrac = node.vramUsed / t;
        }
      }
      let util = fleetNum(w.gpu_util_pct);
      cards.forEach((c) => { if (c.util !== null) util = Math.max(util ?? 0, c.util); });
      node.util = util;
      // v27: thermal rim only from real telemetry (temp_c >= 75, or VRAM >= 90%).
      let tempC = fleetNum(w.temp_c);
      cards.forEach((c) => {
        if (c.tempC !== null) tempC = Math.max(tempC ?? 0, c.tempC);
        c.thermal = (c.tempC !== null && c.tempC >= FLEET_THERMAL_C) || (c.frac !== null && c.frac >= FLEET_THERMAL_VRAM);
      });
      node.tempC = tempC;
      node.thermal = (tempC !== null && tempC >= FLEET_THERMAL_C) || (node.vramFrac !== null && node.vramFrac >= FLEET_THERMAL_VRAM);
      node.running = myJobs.filter((j) => JOB_ACTIVE_STATES.has(String(j.status))).length;
      const flowing = flowOf(myJobs);
      let pulseMode = pulseOf(myJobs);
      const vramStr = node.vramTotal ? `${node.vramUsed.toFixed(1)}/${fleetGb(node.vramTotal)} GB` : "";
      if (!diff.online) {
        node.state = "offline"; node.statusText = "Offline";
      } else if (status === "draining") {
        // Never "Computing" while draining (for example A15's gaming idle guard).
        node.state = "draining";
        node.statusText = node.running ? `Draining · finishing ${node.running} job${node.running > 1 ? "s" : ""}` : "Draining · not accepting new jobs";
        node.flow = flowing;
      } else if (status === "active") {
        if (!cloud && !cards.length) {
          node.state = "standby";
          node.name = node.short;   // "Warp · Standby (0 GPU)", never "Warp RTX 2070 · Idle"
          node.statusText = "Standby · 0 local GPUs reported";
          node.flow = flowing;
        } else {
          const busy = node.running > 0 || (util !== null && util >= FLEET_BUSY_UTIL) || (node.vramFrac !== null && node.vramFrac >= FLEET_HIGH_VRAM);
          node.state = busy ? "busy" : "idle";
          node.flow = flowing;
          if (node.running) node.statusText = `Computing · ${node.running} job${node.running > 1 ? "s" : ""}`;
          else if (busy && util !== null && util >= FLEET_BUSY_UTIL) node.statusText = `Computing · ${Math.round(util)}%`;
          else if (busy) node.statusText = "High VRAM";
          else node.statusText = vramStr ? `Idle · ${vramStr}` : "Idle";
        }
      } else {
        node.state = "offline"; node.statusText = "Offline";
      }
      if (linked) {
        node.badge = "Linked";
        node.coCompute = true;
        if (node.state === "idle") node.statusText = `Linked · ${vramStr || "no VRAM data"}`;
      } else {
        node.badge = "";
        node.coCompute = false;
      }
      // v41b: Enrich Colab with real live Colab CLI CU balance, burn rate & active GPU tier (H100/G4/G9/L4/A100)
      const colabLive = ((fleetVitalsFresh() || {}).colab_cu) || null;
      if (key === "colab" && colabLive) {
        const accels = Array.isArray(colabLive.accelerators) ? colabLive.accelerators : [];
        const gpuTier = accels[0] || (node.jobs.find((j) => JOB_ACTIVE_STATES.has(String(j.status || "").toLowerCase()))?.capability?.includes("g4") ? "G4 96GB" : node.jobs.find((j) => JOB_ACTIVE_STATES.has(String(j.status || "").toLowerCase()))?.capability?.includes("l4") ? "L4 24GB" : "");
        const balStr = typeof colabLive.balance_cu === "number" ? `${Math.round(colabLive.balance_cu)} CU` : "";
        const rateNum = typeof colabLive.usage_rate_hr === "number" ? colabLive.usage_rate_hr : 0;
        node.colabMeta = colabLive;
        node.colabGpu = gpuTier;
        if (colabLive.state === "live" || node.running > 0) {
          node.state = "busy";
          node.colabLive = true;
          node.name = gpuTier ? `Colab · ${gpuTier}` : "Colab · Live GPU";
          node.short = gpuTier ? `Colab ${gpuTier}` : "Colab Live";
          node.statusText = `LIVE${gpuTier ? " · " + gpuTier : ""}${rateNum > 0 ? " · " + rateNum.toFixed(1) + " CU/hr" : ""}`;
          pulseMode = "live";
        } else if (colabLive.state === "provisioning") {
          node.state = "busy";
          node.colabProvisioning = true;
          node.name = gpuTier ? `Colab · ${gpuTier}` : "Colab";
          node.short = gpuTier ? `Colab ${gpuTier}` : "Colab";
          node.statusText = `Provisioning${gpuTier ? " " + gpuTier : ""}${balStr ? " · " + balStr : ""}`;
          pulseMode = "recent";
        } else if (balStr) {
          node.statusText = `${balStr} · Standby`;
        }
      }
      node.micro = key === "colab" && node.colabLive
        ? `${node.colabGpu || "Cloud GPU"} · ${node.colabMeta && node.colabMeta.usage_rate_hr > 0 ? node.colabMeta.usage_rate_hr.toFixed(1) + " CU/hr" : "LIVE"}`
        : key === "colab" && node.colabProvisioning
          ? `Provisioning ${node.colabGpu || "GPU"}`
          : key === "colab" && node.colabMeta && typeof node.colabMeta.balance_cu === "number"
            ? `${Math.round(node.colabMeta.balance_cu)} CU · Standby`
            : fleetMicroStat(node);

      // v38: only live (idle / busy) lanes carry pulses; draining, standby and offline stay quiet.
      node.pulse = node.state === "idle" || node.state === "busy" ? pulseMode : "";
      // v41b: Hide on-demand Columbus unless actually activated/running; keep local hosts >=1 GPU and Colab.
      const columbusActive = key === "columbus" ? (node.running > 0 || node.state === "busy") : true;
      node.onMap = diff.online && (status === "active" || status === "draining") && (cloud || cards.length >= 1) && columbusActive;
      nodes[key] = node;
      entries.push({ key, rank: rankOf(id) });
    });

    // Known hosts Diffuser does not report: honest dim "Not enrolled" placeholders.
    FLEET_HOSTS.forEach((h) => {
      if (workers.some((w) => !fleetIsNuc(w.worker_id) && fleetHostFor(w.worker_id) === h) || nodes[h.key]) return;
      nodes[h.key] = {
        key: h.key, name: h.cloud ? h.name : h.short, short: h.short, kind: h.cloud ? "cloud" : "gpu", mode: h.cloud ? "cloud" : "single",
        state: "absent", statusText: "Not enrolled", workerStatus: "", micro: "Not enrolled",
        gpus: [], gpuCount: 0, linked: false, coCompute: false, badge: "",
        vramFrac: null, vramUsed: null, vramTotal: null, util: null,
        capabilities: [], jobs: [], running: 0, flow: false, pulse: "", workerIds: [], onMap: false,
      };
      if (h.key === "a15") {
        
      }
      entries.push({ key: h.key, rank: FLEET_HOSTS.indexOf(h) });
    });
    entries.sort((a, b) => a.rank - b.rank || a.key.localeCompare(b.key));

    // NUC core: Nod, Diffuser Router, Thaladex, LAYA 140T.
    const subs = st.subsystems || {};
    const laya = ((state.systemData || {}).extras || {}).laya || {};
    const nucWorkers = workers.filter((w) => fleetIsNuc(w.worker_id));
    const nucCaps = new Set();
    nucWorkers.forEach((w) => (w.capabilities || []).forEach((c) => nucCaps.add(c)));
    const anyRunning = jobs.some((j) => JOB_ACTIVE_STATES.has(String(j.status)));
    const services = [
      { name: "Nod", ok: String((subs.NOD || {}).status) === "ONLINE", detail: (subs.NOD || {}).status || "OFFLINE" },
      { name: "Diffuser Router", ok: Boolean(diff.online), detail: diff.online ? `${diff.active_workers || 0} lanes accepting` : "Offline" },
      { name: "Thaladex", ok: String((subs.THALADEX || {}).status) === "ONLINE", detail: (subs.THALADEX || {}).status || "OFFLINE" },
      { name: "LAYA 140T", ok: Boolean(laya.online), optional: true, detail: laya.online ? (laya.avg_ms != null ? `${laya.avg_ms} ms avg` : "online") : "Optional standby" },
    ];
    const downCount = services.filter((s) => !s.ok).length;
    nodes.nuc = {
      key: "nuc", name: "NUC", kind: "core",
      state: diff.online ? (anyRunning ? "busy" : "idle") : "offline",
      statusText: !diff.online ? "Router offline" : anyRunning ? "Routing live jobs" : downCount ? `${downCount} service${downCount > 1 ? "s" : ""} down` : "All services online",
      workerStatus: diff.online ? "active" : "offline",
      vramFrac: null, vramUsed: null, vramTotal: null, util: null,
      capabilities: Array.from(nucCaps), services,
      jobs: jobs.slice(0, 6), running: jobs.filter((j) => JOB_ACTIVE_STATES.has(String(j.status))).length,
      flow: false, workerIds: nucWorkers.map((w) => w.worker_id),
      micro: diff.online ? `${Number(diff.active_workers || 0)} lane${Number(diff.active_workers || 0) === 1 ? "" : "s"}` : "Router offline",
      host: (fleetVitalsFresh() || {}).host || null,
      npu: fleetNpu(),
      npuSub: nucNpuSub(),
      arc: { online: Boolean(laya.online), avgMs: fleetNum(laya.avg_ms), inferences: Number(laya.inferences || 0) },
      onMap: true,
    };
    // Champagne dispatch pulse: only when a real Diffuser job is running or finished recently.
    const dispatchLive = jobs.some((j) => {
      if (JOB_ACTIVE_STATES.has(String(j.status))) return true;
      const done = Date.parse(j.completed_at || "");
      return !Number.isNaN(done) && now - done < FLEET_RECENT_JOB_MS;
    });
    nodes.nuc.dispatch = dispatchLive;

    // v64: Merge Diffuser Powerd WoL telemetry; sleeping/waking rigs appear on the 3D Holo Radar.
    const powerData = telemetryStore.get("fleetPower");
    const powerNodes = powerData && Array.isArray(powerData.nodes) ? powerData.nodes : [];
    const entryOrder = entries.map((e) => e.key);
    powerNodes.forEach((pn) => {
      if (!pn || !pn.id) return;
      const pid = String(pn.id).toLowerCase();
      const wid = String(pn.worker_id || "");
      const pState = String(pn.state || "").toLowerCase();
      if (pid === "nuc" || fleetIsNuc(wid || pid)) {
        nodes.nuc.power = pn;
        return;
      }
      const matchKey = Object.keys(nodes).find((k) => k === pid || (wid && (nodes[k].workerIds || []).includes(wid))) || pid;
      const existing = nodes[matchKey];
      if (existing) {
        existing.power = pn;
        if ((pState === "sleeping" || pState === "waking") && !existing.onMap) {
          const shortName = existing.short || (fleetHostFor(pid) ? fleetHostFor(pid).short : prettyWorkerId(pid));
          const h = fleetHostFor(pid);
          existing.state = pState;
          existing.onMap = true;
          existing.name = `${shortName} · ${pState === "waking" ? "Waking (WoL)" : "Sleeping (WoL)"}`;
          existing.short = shortName;
          existing.micro = pState === "waking" ? "Waking (WoL)" : "Sleeping (WoL)";
          existing.statusText = pState === "waking" ? "Waking via Wake-on-LAN..." : "Sleeping (WoL ready)";
          if (!existing.gpus || !existing.gpus.length) {
            existing.gpus = [{ idx: 0, label: h ? h.model : "GPU", model: h ? h.model : "GPU", totalGb: null, usedGb: null, util: 0, frac: null, tempC: null, thermal: false }];
            existing.gpuCount = 1;
          }
        }
      } else if (pn.can_wake || pn.can_sleep || wid) {
        const h = fleetHostFor(wid || pid);
        const shortName = h ? h.short : prettyWorkerId(pid);
        const showOnMap = pState === "sleeping" || pState === "waking";
        nodes[matchKey] = {
          key: matchKey,
          name: `${shortName} · ${pState === "waking" ? "Waking (WoL)" : pState === "sleeping" ? "Sleeping (WoL)" : (pn.state || "Power")}`,
          short: shortName,
          kind: "gpu",
          mode: "single",
          state: pState === "waking" ? "waking" : pState === "sleeping" ? "sleeping" : "offline",
          statusText: pState === "waking" ? "Waking via Wake-on-LAN..." : pState === "sleeping" ? "Sleeping (WoL ready)" : String(pn.state || "Standby"),
          workerStatus: pState,
          gpus: [{ idx: 0, label: h ? h.model : "GPU", model: h ? h.model : "GPU", totalGb: null, usedGb: null, util: 0, frac: null, tempC: null, thermal: false }],
          gpuCount: 1, linked: false, coCompute: false, badge: "WoL",
          vramFrac: null, vramUsed: null, vramTotal: null, util: 0,
          capabilities: [], jobs: [], running: 0, flow: false, workerIds: wid ? [wid] : [],
          micro: pState === "waking" ? "Waking (WoL)" : "Sleeping (WoL)",
          pulse: "",
          power: pn,
          onMap: showOnMap,
        };
        if (!entryOrder.includes(matchKey)) entryOrder.push(matchKey);
      }
    });

    return { fresh, builtAt: now, jobsOnline: Boolean(jobsData && jobsData.online), nodes, order: entryOrder };
  }

  function publishFleetTopo() {
    if (!state.status) return;
    telemetryStore.publish("fleetTopo", buildFleetTopo());
  }

  async function loadFleetJobs() {
    try {
      const { ok, data } = await api("/api/fleet/jobs?limit=25");
      telemetryStore.publish("fleetJobs", ok && data ? data : { online: false, jobs: [], error: "unavailable" });
    } catch {
      telemetryStore.publish("fleetJobs", { online: false, jobs: [], error: "unavailable" });
    }
  }

  /* v27 REQ-16: read-only NUC vitals + spend/CU guardrails, fed through F0 so the ribbon,
   * the Node Inspector and the 3D NUC hub all read one snapshot. */
  let lastPowerFetchAt = 0;
  let powerBusyNode = "";
  let powerNotice = null;
  let confirmSleepNode = "";
  let mobStandbyExpanded = false;

  const MOB_STANDBY_POWER_STATES = new Set(["sleeping", "offline", "draining", "standby", "unknown"]);

  function collectMobileStandbyLabels() {
    const seen = new Set();
    const labels = [];
    const add = (rawName, tag) => {
      const name = String(rawName || "").trim();
      if (!name) return;
      const k = name.toLowerCase();
      if (seen.has(k)) return;
      seen.add(k);
      labels.push(tag ? `${name} (${tag})` : name);
    };
    const pData = telemetryStore.get("fleetPower");
    const pNodes = pData && Array.isArray(pData.nodes) ? pData.nodes : [];
    pNodes.forEach((n) => {
      const st = String(n && n.state || "unknown").toLowerCase();
      if (MOB_STANDBY_POWER_STATES.has(st)) {
        add(String(n.id || "").toUpperCase(), st === "sleeping" ? "Sleeping" : st === "draining" ? "Draining" : "Standby");
      }
    });
    const workers = fleetLiveWorkers();
    workers.forEach((w) => {
      const id = String(w.worker_id || "");
      if (fleetIsNuc(id) || fleetIsCloud(id)) return;
      const wSt = String(w.status || "unknown").toLowerCase();
      const gpus = Array.isArray(w.gpus_live) && w.gpus_live.length ? w.gpus_live : (Array.isArray(w.gpus) ? w.gpus : []);
      const shortName = fleetHostShort(id) || fleetDisplayName(id);
      if (!gpus.length) {
        add(shortName, "0 GPU");
      } else if (wSt === "draining" || wSt === "offline") {
        add(shortName, wSt === "draining" ? "Draining" : "Offline");
      }
    });
    FLEET_HOSTS.filter((h) => !h.cloud).forEach((h) => {
      const present = workers.some((w) => h.match.some((m) => String(w.worker_id || "").toLowerCase().includes(m)));
      if (!present) add(h.short, "Offline");
    });
    return labels;
  }

  function syncMobileStandbySummary() {
    const page = $("page-system");
    if (page) page.classList.toggle("is-mob-standby-open", Boolean(mobStandbyExpanded));
    const mount = $("fleet-mob-standby-row");
    if (!mount) return;
    const labels = collectMobileStandbyLabels();
    mount.replaceChildren();
    if (!labels.length) {
      mount.hidden = true;
      return;
    }
    mount.hidden = false;
    const info = document.createElement("div");
    info.className = "fleet-mob-standby-info";
    const dot = document.createElement("span");
    dot.className = "led-dot is-warn";
    dot.setAttribute("aria-hidden", "true");
    const txt = document.createElement("span");
    txt.className = "fleet-mob-standby-text mono";
    const noun = labels.length === 1 ? "standby node" : "standby nodes";
    txt.textContent = `${labels.length} sleeping / ${noun}: ${labels.join(", ")}`;
    info.appendChild(dot);
    info.appendChild(txt);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "btn-fleet-mob-standby";
    btn.className = "hw-btn hw-btn-sm fleet-mob-standby-btn" + (mobStandbyExpanded ? " is-active" : "");
    btn.setAttribute("aria-expanded", String(Boolean(mobStandbyExpanded)));
    btn.textContent = mobStandbyExpanded ? "Collapse" : "Expand";
    btn.addEventListener("click", () => {
      mobStandbyExpanded = !mobStandbyExpanded;
      syncMobileStandbySummary();
    });
    mount.appendChild(info);
    mount.appendChild(btn);
  }

  function fmtPowerSecs(s) {
    const n = fleetNum(s);
    if (n === null || n <= 0) return "";
    if (n < 60) return `${Math.round(n)}s`;
    return `${Math.round(n / 60)}m`;
  }

  function fmtLeaseExpiry(iso) {
    if (!iso) return "";
    const d = new Date(String(iso));
    if (Number.isNaN(d.getTime())) return "";
    return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}Z`;
  }

  function makeFleetPowerIdemKey(act, nodeId) {
    const rnd = Math.random().toString(36).slice(2, 8);
    return `cav-fp-${String(act || "pwr")}-${String(nodeId || "node")}-${Date.now().toString(36)}-${rnd}`;
  }

  function fmtSampleAge(ageSecs) {
    const n = fleetNum(ageSecs);
    if (n === null || n < 0) return "age unknown";
    if (n > 45) return `stale ${Math.round(n)}s`;
    return `${Math.round(n)}s`;
  }

  function fmtFreeGbFromMb(mb) {
    const n = fleetNum(mb);
    if (n === null || n < 0) return "";
    return `${(n / 1024).toFixed(1)} GiB free`;
  }

  function fleetReadinessSpec(p, vitals) {
    const r = (p && p.readiness && typeof p.readiness === "object" ? p.readiness : null)
      || (vitals && vitals.readiness && typeof vitals.readiness === "object" ? vitals.readiness : null);
    if (!r) return { status: "unknown", text: "Readiness UNKNOWN · no sample", gpus: [] };
    const staleAfter = fleetNum(r.stale_after_secs) ?? 45;
    const age = fleetNum(r.sample_age_secs);
    const isStale = Boolean(r.stale) || age === null || age > staleAfter;
    let st = String(r.status || "unknown").toLowerCase();
    if (!["ready", "caution", "hot", "sleeping", "unknown"].includes(st)) st = "unknown";
    if (isStale) st = "unknown";
    const cautionC = fleetNum(r.caution_c) ?? 80;
    const hotC = fleetNum(r.hot_c) ?? 92;
    const lbl = st === "ready" ? "READY"
      : st === "caution" ? `CAUTION >=${cautionC}C`
        : st === "hot" ? `HOT >=${hotC}C`
          : st === "sleeping" ? "SLEEPING"
            : "UNKNOWN";
    return {
      status: st,
      text: `Readiness ${lbl} · ${fmtSampleAge(age)}`,
      gpus: Array.isArray(r.gpus) ? r.gpus : [],
    };
  }

  function nodeReadinessPillHtml(n, fallbackAge) {
    const age = fleetNum(n && n.sample_age_secs != null ? n.sample_age_secs : fallbackAge);
    const stale = Boolean(n && n.stale) || age === null || age > 45;
    let st = String((n && n.readiness) || "").toLowerCase();
    if (!["ready", "caution", "hot", "sleeping", "unknown"].includes(st)) {
      const obs = String((n && (n.observed_state || n.state)) || "unknown").toLowerCase();
      const t = fleetNum(n && n.temp_c);
      if (stale) st = "unknown";
      else if (t !== null && t >= 92) st = "hot";
      else if (t !== null && t >= 80) st = "caution";
      else if (obs === "sleeping") st = "sleeping";
      else if (obs === "awake" || obs === "idle" || obs === "online" || obs === "busy") st = "ready";
      else st = "unknown";
    }
    if (stale) st = "unknown";
    const lbl = st === "ready" ? "READY"
      : st === "caution" ? "CAUTION >=80C"
        : st === "hot" ? "HOT >=92C"
          : st === "sleeping" ? "SLEEPING"
            : "UNKNOWN";
    return `<span class="readiness-pill is-${st} mono">${esc(lbl)} · ${esc(fmtSampleAge(age))}</span>`;
  }

  function fleetThermalGuard(p) {
    const tg = p && p.thermal_guard && typeof p.thermal_guard === "object" ? p.thermal_guard : null;
    const warnC = tg && Number.isFinite(Number(tg.warn_c)) ? Number(tg.warn_c) : 80;
    const hotC = tg && Number.isFinite(Number(tg.hot_c)) ? Number(tg.hot_c) : 92;
    const maxT = tg && tg.max_temp_c != null && Number.isFinite(Number(tg.max_temp_c)) ? Number(tg.max_temp_c) : null;
    let st = tg && tg.status ? String(tg.status).toLowerCase() : "";
    if (!["ok", "warn", "hot"].includes(st)) {
      st = maxT !== null && maxT >= hotC ? "hot" : maxT !== null && maxT >= warnC ? "warn" : "ok";
    }
    const label = st === "hot" ? `HOT >=${hotC}C` : st === "warn" ? `WARN >=${warnC}C` : "OK";
    return { status: st, text: `Thermal ${label}${maxT !== null ? ` · ${Math.round(maxT)}C` : ""}` };
  }

  async function loadFleetPower(force = false) {
    if (!state.authenticated) return;
    if (!force && Date.now() - lastPowerFetchAt < 4000) return;
    lastPowerFetchAt = Date.now();
    try {
      let res = await api("/api/power/status");
      if (!res || !res.ok) res = await api("/api/fleet/power");
      if (res && res.ok && res.data) {
        telemetryStore.publish("fleetPower", res.data);
        if (state.status) telemetryStore.publish("fleetTopo", buildFleetTopo());
        renderPowerPanel();
      }
    } catch {}
  }

  async function runFleetPowerAction(act, nodeId) {
    if (!nodeId || powerBusyNode) return;
    if (act === "sleep" && confirmSleepNode !== nodeId) {
      confirmSleepNode = nodeId;
      renderPowerPanel();
      return;
    }
    confirmSleepNode = "";
    powerBusyNode = nodeId;
    powerNotice = null;
    renderPowerPanel();
    const map = {
      wake: ["/api/power/wake", { node: nodeId, reason: "Interactive session", wait: false }],
      lease: ["/api/power/lease", { node: nodeId, mins: 30, reason: "Operator 30m lease" }],
      unpin: ["/api/power/unpin", { node: nodeId, reason: "Operator released lease" }],
      sleep: ["/api/power/sleep", { node: nodeId, reason: "Operator graceful sleep" }],
    };
    const spec = map[act];
    if (!spec) { powerBusyNode = ""; return; }
    const idemKey = makeFleetPowerIdemKey(act, nodeId);
    try {
      const res = await api(spec[0], { method: "POST", body: spec[1], headers: { "Idempotency-Key": idemKey } });
      if (res && res.ok) {
        const rcptId = res.data && res.data.receipt_id ? ` (${res.data.receipt_id})` : "";
        const msg = `${act.toUpperCase()} sent for ${nodeId}${rcptId}.`;
        powerNotice = { tone: "ok", text: msg };
        showToast(msg);
        await loadFleetPower(true);
        try { window.dispatchEvent(new CustomEvent("cavalier:receipts-updated")); } catch {}
      } else {
        const msg = res && res.status === 423
          ? "HALT is active (423). Release HALT before changing rig power."
          : res && res.status === 403
            ? "Operator PIN session required (403) for power actions."
            : ((res && res.data && (res.data.message || res.data.error)) || `Power action (${act}) failed.`);
        powerNotice = { tone: "error", text: msg };
        showToast(msg, true);
      }
    } catch {
      powerNotice = { tone: "error", text: `Power action (${act}) failed.` };
      showToast(`Power action (${act}) failed.`, true);
    } finally {
      powerBusyNode = "";
      renderPowerPanel();
    }
  }

  function renderPowerPanel() {
    const el = $("fleet-power-panel");
    if (!el) return;
    const p = telemetryStore.get("fleetPower");
    const halted = Boolean(state.status && state.status.halted);
    if (!p || !Array.isArray(p.nodes) || !p.nodes.length) {
      el.innerHTML = `<div class="fp-head"><span class="hud-section-label">Power &amp; Wake-on-LAN</span><span class="pill mono">${p && p.online === false ? "Powerd offline" : "Checking powerd..."}</span></div>`;
      return;
    }
    const tg = fleetThermalGuard(p);
    const fvVitals = telemetryStore.get("fleetVitals");
    const fr = fleetReadinessSpec(p, fvVitals);
    const topAge = p && p.readiness ? p.readiness.sample_age_secs : (fvVitals && fvVitals.readiness ? fvVitals.readiness.sample_age_secs : null);
    const cards = p.nodes.map((n) => {
      const nid = String(n.id || "");
      const st = String(n.state || "unknown").toLowerCase();
      const observed = String(n.observed_state || st || "unknown").toLowerCase();
      const pMode = String(n.power_mode || "");
      const tone = st === "sleeping" ? "amber" : st === "waking" ? "cyan" : (st === "idle" || st === "awake" || st === "online" || st === "busy") ? "emerald" : "muted";
      const leaseTxt = fmtPowerSecs(n.lease_remaining_secs);
      const expTxt = fmtLeaseExpiry(n.lease_expires_at);
      const idleTxt = fmtPowerSecs(n.idle_remaining_secs);
      const pinned = Boolean(n.pinned_awake || Number(n.lease_remaining_secs || 0) > 0);
      const tempNum = n.temp_c != null && Number.isFinite(Number(n.temp_c)) ? Number(n.temp_c) : null;
      const tempSt = tempNum !== null ? (tempNum >= 92 ? "hot" : tempNum >= 80 ? "warn" : "ok") : "";
      const tempPill = tempNum !== null
        ? `<span class="thermal-guard-pill is-${tempSt} mono">${tempSt === "hot" ? "HOT" : tempSt === "warn" ? "CAUTION" : "OK"} ${Math.round(tempNum)}C</span>`
        : "";
      const nodeGpus = fr.gpus.filter((g) => String(g.worker_id || "").toLowerCase().includes(nid.toLowerCase()));
      const gpuChips = nodeGpus.length
        ? `<div class="fp-gpu-vram-row mono">${nodeGpus.map((g) => {
            const freeTxt = fmtFreeGbFromMb(g.vram_free_mb) || "free unknown";
            const gAge = fmtSampleAge(g.sample_age_secs != null ? g.sample_age_secs : topAge);
            const gTemp = fleetNum(g.temp_c) !== null ? ` · ${Math.round(Number(g.temp_c))}C` : "";
            return `<span class="fp-gpu-vram-chip">${esc(g.name || "GPU")}: ${esc(freeTxt)}${esc(gTemp)} · ${esc(gAge)}</span>`;
          }).join("")}</div>`
        : "";
      const metaBits = [
        `observed: ${observed}`,
        pMode ? `mode: ${pMode}` : "",
        leaseTxt ? `Lease ${leaseTxt}${expTxt ? ` (${expTxt})` : ""}` : (pinned ? `Pinned${expTxt ? ` (${expTxt})` : ""}` : ""),
        idleTxt ? `Idle ${idleTxt}` : "",
        n.last_wake_reason ? `Last: ${n.last_wake_reason}` : "",
      ].filter(Boolean);
      const dis = halted || powerBusyNode === nid;
      const confirming = confirmSleepNode === nid;
      const isMobStandby = MOB_STANDBY_POWER_STATES.has(st);
      return `<div class="fp-card${isMobStandby ? " is-mob-standby" : ""}" data-state="${esc(st)}" data-mob-standby="${isMobStandby ? "1" : "0"}">
        <div class="fp-card-top">
          <span class="fp-node-name">${esc(nid.toUpperCase())}</span>
          <div class="fp-card-badges">${nodeReadinessPillHtml(n, topAge)}${tempPill}<span class="mc-badge is-${tone} mono">${esc(st.toUpperCase())}</span></div>
        </div>
        <div class="fp-card-meta mono">${esc(metaBits.join(" · ") || "Managed node")}</div>
        ${gpuChips}
        ${confirming ? `<div class="fp-confirm-row mono" role="alert"><span>Sleep ${esc(nid)}?</span><div class="fp-confirm-btns"><button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-fp-act="sleep" data-fp-node="${esc(nid)}" ${dis ? "disabled" : ""}>Confirm Sleep</button><button type="button" class="hw-btn hw-btn-sm" data-fp-cancel-sleep="1">Cancel</button></div></div>` : ""}
        <div class="fp-card-actions">
          ${n.can_wake || st === "sleeping" ? `<button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-fp-act="wake" data-fp-node="${esc(nid)}" ${dis ? "disabled" : ""}>Wake Rig</button>` : ""}
          ${n.can_lease && st !== "sleeping" ? `<button type="button" class="hw-btn hw-btn-sm" data-fp-act="lease" data-fp-node="${esc(nid)}" ${dis ? "disabled" : ""}>Lease 30m</button>` : ""}
          ${pinned ? `<button type="button" class="hw-btn hw-btn-sm" data-fp-act="unpin" data-fp-node="${esc(nid)}" ${dis ? "disabled" : ""}>Unpin</button>` : ""}
          ${n.can_sleep && st !== "sleeping" && !confirming ? `<button type="button" class="hw-btn hw-btn-sm" data-fp-act="sleep" data-fp-node="${esc(nid)}" ${dis ? "disabled" : ""}>Sleep</button>` : ""}
        </div>
      </div>`;
    }).join("");
    const auditRows = (Array.isArray(p.audit) ? p.audit : []).slice(0, 8).map((a) => `<div class="fp-audit-row mono">
      <span class="fp-audit-node">${esc(a.node || a.target || "--")}</span>
      <span class="fp-audit-act">${esc(a.action || a.event || "--")}</span>
      <span class="fp-audit-reason">${esc(a.reason || "")}</span>
      <span class="fp-audit-res">${esc(a.result || a.outcome || "ok")}</span>
    </div>`).join("");
    el.innerHTML = `<div class="fp-head">
        <div class="fp-head-left">
          <span class="hud-section-label">Power &amp; Wake-on-LAN</span>
          <span class="pill mono">${p.online ? (p.blackout_mode ? "Blackout Active" : "Powerd Online") : "Powerd Offline"}</span>
          <span class="readiness-pill is-${esc(fr.status)} mono" id="fleet-readiness-pill">${esc(fr.text)}</span>
          <span class="thermal-guard-pill is-${esc(tg.status)} mono" id="fleet-thermal-guard">${esc(tg.text)}</span>
        </div>
        <button type="button" class="hw-btn hw-btn-sm" data-fp-refresh="1">Refresh Power</button>
      </div>
      ${powerNotice ? `<div class="mc-auto-flash is-${esc(powerNotice.tone)}" role="status">${esc(powerNotice.text)}</div>` : ""}
      <div class="fp-grid">${cards}</div>
      ${auditRows ? `<details class="mc-trace fp-audit-box"><summary class="mono">Power Audit Log (${(p.audit || []).length} events, sanitized)</summary><div class="fp-audit-list">${auditRows}</div></details>` : ""}`;
    if (!el.__fpBound) {
      el.__fpBound = true;
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-fp-refresh]")) { loadFleetPower(true); return; }
        if (e.target.closest("[data-fp-cancel-sleep]")) { confirmSleepNode = ""; renderPowerPanel(); return; }
        const btn = e.target.closest("[data-fp-act]");
        if (btn) runFleetPowerAction(btn.getAttribute("data-fp-act"), btn.getAttribute("data-fp-node"));
      });
    }
    syncMobileStandbySummary();
  }

  window.addEventListener("cavalier:power-updated", () => loadFleetPower(true));

  let fleetReceiptsList = [];
  let fleetReceiptBusy = "";
  let lastReceiptsFetchAt = 0;

  async function loadFleetReceiptsPanel(force = false) {
    if (!state.authenticated) return;
    if (!force && Date.now() - lastReceiptsFetchAt < 6000) return;
    lastReceiptsFetchAt = Date.now();
    try {
      const { ok, data } = await api("/api/fleet/receipts?limit=8");
      if (ok && data && Array.isArray(data.receipts)) {
        fleetReceiptsList = data.receipts;
        renderFleetReceiptsPanel();
      }
    } catch {}
  }

  async function checkFleetReceiptFromFleet(rid) {
    if (!rid || fleetReceiptBusy) return;
    fleetReceiptBusy = rid;
    renderFleetReceiptsPanel();
    try {
      const res = await api(`/api/fleet/receipts/${encodeURIComponent(rid)}/check`, { method: "POST", body: {} });
      if (res && res.ok && res.data) {
        const u = res.data.receipt || res.data;
        if (u && u.receipt_id) {
          const i = fleetReceiptsList.findIndex((r) => r.receipt_id === u.receipt_id);
          if (i >= 0) fleetReceiptsList[i] = u;
          else fleetReceiptsList.unshift(u);
        }
        showToast(`Receipt ${rid} checked.`);
        try { window.dispatchEvent(new CustomEvent("cavalier:receipts-updated")); } catch {}
      } else {
        showToast((res && res.data && (res.data.message || res.data.error)) || "Receipt lookup failed.", true);
      }
    } finally {
      fleetReceiptBusy = "";
      renderFleetReceiptsPanel();
    }
  }

  const RUNWAY_VRAM_PRESETS_GB = [4, 8, 12, 16, 24];
  const runwayState = {
    seq: 0,
    loaded: false,
    loading: false,
    pendingScroll: false,
    requiredVramGb: "",
    data: null,
    error: "",
  };

  window.addEventListener("cavalier:locked", () => {
    mobStandbyExpanded = false;
    syncMobileStandbySummary();
    runwayState.seq += 1;
    runwayState.loaded = false;
    runwayState.loading = false;
    runwayState.pendingScroll = false;
    runwayState.data = null;
    runwayState.error = "";
    const sheet = $("fleet-diag-sheet");
    if (sheet) sheet.classList.remove("is-mob-open");
    const dBtn = $("btn-fleet-mob-diag");
    if (dBtn) {
      dBtn.classList.remove("is-active");
      dBtn.setAttribute("aria-expanded", "false");
      dBtn.textContent = "System Diagnostics (Runway & Receipts)";
    }
  });

  window.addEventListener("cavalier:open-inspector", (e) => {
    const tgt = e && e.detail && e.detail.target ? String(e.detail.target) : "";
    if (tgt !== "fleet-runway") return;
    if (state && !state.authenticated) return;
    runwayState.pendingScroll = true;
    const sheet = $("fleet-diag-sheet");
    const dBtn = $("btn-fleet-mob-diag");
    if (sheet) sheet.classList.add("is-mob-open");
    if (dBtn) {
      dBtn.classList.add("is-active");
      dBtn.setAttribute("aria-expanded", "true");
      dBtn.textContent = "Hide System Diagnostics";
    }
    const el = $("fleet-runway-panel");
    if (el) {
      loadFleetRunway(true);
      try { el.scrollIntoView({ block: "nearest" }); } catch {}
    }
  });

  function formatRunwayGb(mb) {
    if (mb == null || !Number.isFinite(Number(mb))) return "unknown";
    return `${(Number(mb) / 1024).toFixed(1)} GB`;
  }

  async function loadFleetRunway(force = false) {
    if (!force && (runwayState.loading || runwayState.loaded)) return;
    const mySeq = (runwayState.seq += 1);
    runwayState.loading = true;
    runwayState.error = "";
    renderFleetRunwayPanel();

    const qs = runwayState.requiredVramGb !== ""
      ? `?required_vram_gb=${encodeURIComponent(runwayState.requiredVramGb)}`
      : "";
    try {
      const res = await api(`/api/fleet/runway${qs}`);
      if (mySeq !== runwayState.seq) return;
      runwayState.loading = false;
      if (!res || !res.ok || !res.data) {
        runwayState.error = res && res.status === 401
          ? "Operator unlock required to view cached fleet runway."
          : ((res && res.data && (res.data.message || res.data.error)) || "Cached fleet runway unavailable.");
        renderFleetRunwayPanel();
        return;
      }
      runwayState.loaded = true;
      runwayState.data = res.data;
      renderFleetRunwayPanel();
    } catch {
      if (mySeq !== runwayState.seq) return;
      runwayState.loading = false;
      runwayState.error = "Fleet runway request failed.";
      renderFleetRunwayPanel();
    }
  }

  function renderFleetRunwayPanel() {
    const el = $("fleet-runway-panel");
    if (!el) return;
    el.textContent = "";
    if (runwayState.pendingScroll) {
      runwayState.pendingScroll = false;
      try { el.scrollIntoView({ block: "nearest" }); } catch {}
    }

    const card = document.createElement("div");
    card.className = "frw-card";
    card.setAttribute("data-fleet-runway-card", "1");

    const head = document.createElement("div");
    head.className = "frw-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "frw-title-wrap";
    const ttl = document.createElement("span");
    ttl.className = "hud-section-label frw-title";
    ttl.textContent = "Fleet Runway";
    const sub = document.createElement("span");
    sub.className = "frw-ro-tag mono";
    sub.textContent = "Idle snapshot (won't wake GPUs)";
    titleWrap.appendChild(ttl);
    titleWrap.appendChild(sub);

    const ctrls = document.createElement("div");
    ctrls.className = "frw-controls";

    const d = runwayState.data && typeof runwayState.data === "object" ? runwayState.data : null;
    const tel = d && d.telemetry && typeof d.telemetry === "object" ? d.telemetry : {};
    const rawSt = d ? String(d.status || "unknown").toLowerCase() : "unknown";
    const isStale = Boolean(!d || tel.stale === true || rawSt === "unknown");
    const stKey = d ? (rawSt === "ready" || rawSt === "warn" || rawSt === "hot" || rawSt === "blocked" || rawSt === "sleeping" ? rawSt : "unknown") : "unknown";
    const stPill = document.createElement("span");
    stPill.className = `frw-pill mono is-${stKey}`;
    stPill.setAttribute("data-runway-status", stKey);
    stPill.textContent = runwayState.loading && !d ? "CHECKING" : stKey.toUpperCase();
    ctrls.appendChild(stPill);

    if (d) {
      const agePill = document.createElement("span");
      agePill.className = `frw-age mono${isStale ? " is-stale" : ""}`;
      agePill.setAttribute("data-runway-age", isStale ? "stale" : "fresh");
      const ageVal = tel.gpu_sample_age_secs;
      const staleLimit = (d.thresholds && d.thresholds.stale_sample_secs) || 45;
      agePill.textContent = isStale
        ? `STALE >${Number(staleLimit)}s (unknown)`
        : (ageVal != null && Number.isFinite(Number(ageVal)) ? `Age ${Math.round(Number(ageVal))}s` : "Cached");
      ctrls.appendChild(agePill);
    }

    const sel = document.createElement("select");
    sel.id = "fleet-runway-vram-select";
    sel.className = "mfd-input frw-vram-select mono";
    sel.setAttribute("aria-label", "Check single-GPU VRAM fit");
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = "Check Fit (GB)";
    if (runwayState.requiredVramGb === "") defOpt.selected = true;
    sel.appendChild(defOpt);
    RUNWAY_VRAM_PRESETS_GB.forEach((gb) => {
      const opt = document.createElement("option");
      opt.value = String(gb);
      opt.textContent = `${gb} GB single GPU`;
      if (runwayState.requiredVramGb === String(gb)) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.addEventListener("change", () => {
      runwayState.requiredVramGb = sel.value;
      loadFleetRunway(true);
    });
    ctrls.appendChild(sel);

    const refBtn = document.createElement("button");
    refBtn.type = "button";
    refBtn.id = "btn-fleet-runway-refresh";
    refBtn.className = "hw-btn hw-btn-sm";
    refBtn.textContent = runwayState.loading ? "Checking..." : "Refresh";
    refBtn.disabled = runwayState.loading;
    refBtn.addEventListener("click", () => loadFleetRunway(true));
    ctrls.appendChild(refBtn);

    head.appendChild(titleWrap);
    head.appendChild(ctrls);
    card.appendChild(head);

    if (runwayState.error) {
      const err = document.createElement("div");
      err.className = "frw-note is-error mono";
      err.setAttribute("role", "alert");
      err.textContent = runwayState.error;
      card.appendChild(err);
      el.appendChild(card);
      return;
    }

    if (!d) {
      const ld = document.createElement("div");
      ld.className = "frw-note mono";
      ld.textContent = runwayState.loading ? "Reading cached fleet telemetry..." : "No cached runway snapshot loaded.";
      card.appendChild(ld);
      el.appendChild(card);
      return;
    }

    if (d.halt_active) {
      const haltNote = document.createElement("div");
      haltNote.className = "frw-note is-error mono";
      haltNote.setAttribute("data-runway-halt", "1");
      const hTxt = String(d.halt_reason || "").trim().replace(/_/g, " ");
      haltNote.textContent = hTxt
        ? `HALT active: ${hTxt.charAt(0).toUpperCase() + hTxt.slice(1)}`
        : "HALT active: all launches paused.";
      card.appendChild(haltNote);
    }

    if (d.job_fit && typeof d.job_fit === "object") {
      const jf = d.job_fit;
      const reqGb = jf.required_vram_mb != null ? (Number(jf.required_vram_mb) / 1024).toFixed(0) : runwayState.requiredVramGb;
      const fitBox = document.createElement("div");
      const fits = jf.fits_single_gpu === true;
      fitBox.className = `frw-fit-box mono ${fits ? "is-ok" : "is-no"}`;
      fitBox.setAttribute("data-runway-fit", fits ? "fits" : "no_fit");
      const elig = Array.isArray(jf.eligible_gpu_ids) ? jf.eligible_gpu_ids.map((x) => String(x || "")).filter(Boolean) : [];
      fitBox.textContent = fits
        ? `Fits ${reqGb} GB on single GPU: ${elig.join(", ")}`
        : `No single GPU has ${reqGb} GB free (GPUs cannot pool memory)`;
      card.appendChild(fitBox);
    }

    const gpus = Array.isArray(d.gpus) ? d.gpus.filter((g) => g && typeof g === "object") : [];
    if (gpus.length) {
      const gGrid = document.createElement("div");
      gGrid.className = "frw-gpu-grid";
      gpus.forEach((g) => {
        const row = document.createElement("div");
        const gStale = g.stale === true;
        const gRd = gStale ? "unknown" : String(g.readiness || "unknown").toLowerCase();
        row.className = `frw-gpu-row is-${gRd}`;
        row.setAttribute("data-runway-gpu", String(g.id || g.worker_id || ""));

        const top = document.createElement("div");
        top.className = "frw-gpu-top";
        const nm = document.createElement("span");
        nm.className = "frw-gpu-name";
        nm.textContent = String(g.name || g.id || "GPU");
        const rdBadge = document.createElement("span");
        rdBadge.className = `frw-pill mono is-${gRd}`;
        rdBadge.textContent = gRd.toUpperCase();
        top.appendChild(nm);
        top.appendChild(rdBadge);

        const stats = document.createElement("div");
        stats.className = "frw-gpu-stats mono";
        if (gStale) {
          stats.textContent = "Stale (>45s) | VRAM & temp unknown";
        } else {
          const freeTxt = formatRunwayGb(g.vram_free_mb);
          const totTxt = formatRunwayGb(g.vram_total_mb);
          const tempTxt = g.temp_c != null && Number.isFinite(Number(g.temp_c))
            ? `${Math.round(Number(g.temp_c))} C (${String(g.thermal_status || "ok")})`
            : "temp unknown";
          const obsTxt = String(g.observed_state || "unknown");
          stats.textContent = `${freeTxt} / ${totTxt} free | ${tempTxt} | ${obsTxt}`;
        }

        row.appendChild(top);
        row.appendChild(stats);
        gGrid.appendChild(row);
      });
      card.appendChild(gGrid);
    } else {
      const noGpu = document.createElement("div");
      noGpu.className = "frw-note mono";
      noGpu.textContent = "No cached per-GPU telemetry rows available.";
      card.appendChild(noGpu);
    }

    const colab = d.colab && typeof d.colab === "object" ? d.colab : null;
    if (colab) {
      const cRow = document.createElement("div");
      const floor = Number(colab.floor_cu != null ? colab.floor_cu : 200);
      const cUnknown = colab.stale === true || colab.balance_cu == null;
      const cOk = !cUnknown && colab.above_floor === true;
      cRow.className = `frw-colab-row mono ${cUnknown ? "is-unknown" : cOk ? "is-ok" : "is-low"}`;
      cRow.setAttribute("data-runway-colab", cUnknown ? "unknown" : cOk ? "above_floor" : "below_floor");
      if (cUnknown) {
        cRow.textContent = `Colab CU: unknown (cached sample stale or absent) | floor ${floor} CU`;
      } else if (cOk) {
        cRow.textContent = `Colab CU: ${Number(colab.balance_cu).toFixed(1)} CU (+${Number(colab.headroom_cu || 0).toFixed(1)} CU headroom vs ${floor} CU floor)`;
      } else {
        cRow.textContent = `Colab CU: ${Number(colab.balance_cu).toFixed(1)} CU (below ${floor} CU floor)`;
      }
      card.appendChild(cRow);
    }

    el.appendChild(card);
  }

  function renderFleetReceiptsPanel() {
    const el = $("fleet-receipts-panel");
    if (!el) return;
    if (!fleetReceiptsList.length) { el.innerHTML = ""; return; }
    const cards = fleetReceiptsList.slice(0, 6).map((r) => {
      const rid = String(r.receipt_id || "");
      const st = String(r.status || "outcome_unknown").toLowerCase();
      const tone = st === "accepted" ? "emerald" : st === "rejected" ? "red" : "amber";
      const lbl = st === "accepted" ? "Accepted" : st === "rejected" ? "Rejected" : "Outcome unknown";
      return `<div class="fp-card" data-rcpt="${esc(st)}">
        <div class="fp-card-top">
          <span class="fp-node-name mono">${esc(r.capability || "diffuser")}</span>
          <span class="mc-badge is-${tone} mono">${esc(lbl)}${r.http_status != null ? ` · ${esc(r.http_status)}` : ""}</span>
        </div>
        <div class="fp-card-meta mono">${r.job_id ? `job:${esc(r.job_id)}` : esc(r.idempotency_key || rid)}${r.reason_scrubbed ? ` · ${esc(r.reason_scrubbed)}` : ""}</div>
        ${st === "outcome_unknown" || isPreviewableReceipt(r) ? `<div class="fp-card-actions">${isPreviewableReceipt(r) ? `<button type="button" class="hw-btn hw-btn-sm" data-fr-preview="${esc(rid)}">Preview Artifact</button>` : ""}${st === "outcome_unknown" ? `<button type="button" class="hw-btn hw-btn-sm" data-fr-check="${esc(rid)}" ${fleetReceiptBusy === rid ? "disabled" : ""}>${fleetReceiptBusy === rid ? "Checking..." : "Check Status"}</button>` : ""}</div>` : ""}
      </div>`;
    }).join("");
    el.innerHTML = `<div class="fp-head"><span class="hud-section-label">Fleet Job Receipts</span><button type="button" class="hw-btn hw-btn-sm" data-fr-refresh="1">Refresh Receipts</button></div><div class="fp-grid">${cards}</div>`;
    if (!el.__frBound) {
      el.__frBound = true;
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-fr-refresh]")) { loadFleetReceiptsPanel(true); return; }
        const pv = e.target.closest("[data-fr-preview]");
        if (pv) {
          const rc = fleetReceiptsList.find((x) => String(x.receipt_id || "") === pv.getAttribute("data-fr-preview"));
          if (rc) previewReceiptArtifact(rc);
          return;
        }
        const b = e.target.closest("[data-fr-check]");
        if (b) checkFleetReceiptFromFleet(b.getAttribute("data-fr-check"));
      });
    }
  }

  window.addEventListener("cavalier:receipts-updated", () => loadFleetReceiptsPanel(true));

  async function loadFleetVitals() {
    try {
      const { ok, data } = await api("/api/fleet/vitals");
      if (ok && data && data.host) { telemetryStore.publish("fleetVitals", data); telemetryStore.publish("fleetTopo", buildFleetTopo()); }
    } catch {}
    loadFleetPower(false);
  }
  if (typeof ResizeObserver === "function") {
    const ribbonRO = new ResizeObserver(() => syncRibbonWrap($("fleet-vitals-ribbon")));
    const attachRibbonRO = () => { const r = $("fleet-vitals-ribbon"); if (r && !r.__cavRO) { r.__cavRO = true; ribbonRO.observe(r); } };
    telemetryStore.subscribe("fleetVitals", attachRibbonRO);
    telemetryStore.subscribe("fleetTopo", attachRibbonRO);
  }
  /* v49: the "Linked" legend pill only exists while a host truly reports gpus_linked_active === true,
   * so unlinked Echo cards (RTX 3060 + RTX 2070) never show a false Linked label anywhere. */
  telemetryStore.subscribe("fleetTopo", (topo) => {
    const t = topo || telemetryStore.get("fleetTopo");
    const anyLinked = Boolean(t && t.nodes && Object.values(t.nodes).some((n) => n && n.linked === true && n.gpusLinkedActive === true));
    document.querySelectorAll('[data-fleet-cat="linked"]').forEach((b) => {
      b.hidden = !anyLinked;
      if (!anyLinked && fleetMap.category === "linked") b.setAttribute("aria-pressed", "false");
    });
  });
  function fleetVitalsFresh() {
    return telemetryStore.ageMs("fleetVitals") < FLEET_VITALS_STALE_MS ? telemetryStore.get("fleetVitals") : null;
  }
  function vitalTone(pct, amber = 75, crimson = 90) {
    const n = fleetNum(pct);
    if (n === null) return "";
    return n >= crimson ? "is-crimson" : n >= amber ? "is-amber" : "";
  }
  function fmtUsd(v) {
    const n = fleetNum(v);
    if (n === null) return "--";
    if (n > 0 && n < 0.01) return `$${n.toFixed(4)}`;
    return `$${n.toFixed(2)}`;
  }
  /* Combined local homelab VRAM over every GPU lane that is reporting (cloud lanes excluded). */
  function fleetPoolSummary(topo) {
    if (!topo || !topo.nodes || !topo.fresh) return null;
    let used = 0, total = 0, gpus = 0;
    Object.values(topo.nodes).forEach((n) => {
      if (n.kind !== "gpu" || !n.vramTotal) return;
      if (n.state !== "idle" && n.state !== "busy" && n.state !== "draining") return;
      used += n.vramUsed || 0;
      total += n.vramTotal;
      gpus += Math.max(1, n.gpuCount || 0);
    });
    return total > 0 ? { used, total, gpus, pct: (used / total) * 100 } : null;
  }
  function vitalSegHtml(label, items, tone, title) {
    return `<div class="fv-seg ${tone || ""}" title="${esc(title || label)}">
      <span class="fv-label mono">${esc(label)}</span>
      ${items.map((it) => `<span class="fv-val mono ${it.tone || ""}">${esc(it.text)}</span>${it.spark || ""}`).join("")}
    </div>`;
  }
  /* v33 REQ-22: rail crest heartbeat. Plots only the real nuc_cpu samples already in the spark
   * store; the head dot's beat period follows real CPU load (faster when the NUC works harder). */
  function renderRailHeartbeat() {
    const btn = $("rail-heartbeat");
    if (!btn) return;
    const vals = sparkStore.values("nuc_cpu");
    const v = telemetryStore.get("fleetVitals");
    const h = v && v.host;
    if (!vals.length || !h) { btn.hidden = true; return; }
    btn.hidden = false;
    const W = 132, H = 24, pad = 3;
    const n = vals.length;
    const lo = 0, hi = Math.max(25, Math.ceil(Math.max(...vals) / 25) * 25);
    const step = n > 1 ? W / (sparkStore.capacity - 1) : 0;
    const x0 = n > 1 ? W - step * (n - 1) : W - 1;
    const yOf = (val) => H - pad - ((Math.min(hi, Math.max(lo, val)) - lo) / (hi - lo)) * (H - pad * 2);
    let d = "";
    vals.forEach((val, i) => {
      const x = x0 + step * i;
      const y = yOf(val);
      d += i === 0 ? `M${x.toFixed(1)} ${y.toFixed(1)}` : ` L${x.toFixed(1)} ${y.toFixed(1)}`;
    });
    if (n === 1) d += ` L${W} ${yOf(vals[0]).toFixed(1)}`;
    $("rhb-trace").setAttribute("d", d);
    $("rhb-fill").setAttribute("d", `${d} L${W} ${H} L${x0.toFixed(1)} ${H} Z`);
    const last = vals[n - 1];
    const head = $("rhb-head");
    head.style.top = `${(6 + (yOf(last) / H) * 22).toFixed(1)}px`;
    const fresh = Boolean(fleetVitalsFresh());
    head.style.setProperty("--beat", `${(2.4 - 1.7 * Math.min(1, last / 100)).toFixed(2)}s`);
    btn.classList.toggle("is-stale", !fresh);
    btn.classList.toggle("is-hot", last >= 75);
    $("rhb-val").textContent = `${Math.round(last)}%${fleetNum(h.temp_c) !== null ? ` · ${Math.round(h.temp_c)}C` : ""}`;
    btn.title = `NUC host heartbeat: CPU ${Math.round(last)}% over the last ${n} real sample${n === 1 ? "" : "s"}${fresh ? "" : " (stale)"}. Open Fleet.`;
  }

  function renderFleetVitalsRibbon() {
    const el = $("fleet-vitals-ribbon");
    if (!el) return;
    const v = telemetryStore.get("fleetVitals");
    const segs = [];
    if (v && v.host) {
      const h = v.host;
      const items = [];
      // v31: sparklines only once >= 2 real samples exist (a seed dot on sample 1, never fake history).
      if (fleetNum(h.cpu_pct) !== null) items.push({ text: `CPU ${Math.round(h.cpu_pct)}%`, tone: vitalTone(h.cpu_pct), spark: spark("nuc_cpu", "nuc_cpu") });
      if (fleetNum(h.ram_total_gb) !== null) items.push({ text: `RAM ${Number(h.ram_used_gb).toFixed(1)}/${Number(h.ram_total_gb).toFixed(1)} GB`, tone: vitalTone(h.ram_pct) });
      if (fleetNum(h.temp_c) !== null) items.push({ text: `Temp ${Math.round(h.temp_c)}C`, tone: vitalTone(h.temp_c, 80, 92), spark: spark("nuc_temp", "nuc_temp") });
      if (fleetNum(h.disk_pct) !== null) items.push({ text: `Disk ${Math.round(h.disk_pct)}%`, tone: vitalTone(h.disk_pct) });
      if (items.length) segs.push(vitalSegHtml("NUC Host", items, "", fleetNum(h.load_1m) !== null ? `NUC host vitals · load ${h.load_1m} / ${h.ncpu} cores` : "NUC host vitals"));
    }
    const npu = v && v.npu;
    if (npu && npu.available) {
      const items = [{ text: `${fleetNpuClockText(npu)} · ${Number(npu.mem_mb || 0).toFixed(0)} MB` }];
      if (npu.active) items.push({ text: `${(fleetNum(npu.util_pct) ?? 0).toFixed(1)}%`, tone: "is-npu" });
      else items.push({ text: "embed stopped", tone: "is-dim" });
      segs.push(vitalSegHtml("NPU", items, npu.active ? "is-npu-live" : "", `Intel NPU · ${npu.model} embeddings · ${npu.power_state}${fleetNum(npu.max_freq_mhz) ? ` · max ${npu.max_freq_mhz} MHz` : ""}`));
    }
    const nod = v && v.nod_spend;
    if (nod && nod.available) {
      const t = vitalTone(nod.pct);
      const txt = fleetNum(nod.limit_usd) !== null ? `${fmtUsd(nod.spent_usd)} / ${fmtUsd(nod.limit_usd)}` : fmtUsd(nod.spent_usd);
      segs.push(vitalSegHtml("Nod Spend", [{ text: txt, tone: t }], t, `Nod month spend${nod.pct !== null && nod.pct !== undefined ? ` · ${nod.pct}% of budget` : " · no monthly limit set"}`));
    }
    const col = v && v.columbus;
    if (col && col.available) {
      const t = vitalTone(col.pct);
      segs.push(vitalSegHtml("Columbus", [{ text: `${fmtUsd(col.spent_usd)} / ${fmtUsd(col.cap_usd)}`, tone: t }], t, `Columbus RunPod budget ledger · ${col.pct}% of cap · ${col.runs} runs`));
    }
    const cu = v && v.colab_cu;
    if (cu && cu.available && fleetNum(cu.cu) !== null) {
      const floor = fleetNum(cu.floor_cu) || 200;
      const t = cu.cu < floor ? "is-crimson" : cu.cu < floor * 1.25 ? "is-amber" : "";
      segs.push(vitalSegHtml("Colab CU", [{ text: `${Math.round(cu.cu)} CU`, tone: t }, { text: `${floor} floor`, tone: "is-dim" }], t, "Colab compute units vs the 200 CU floor"));
    }
    const pool = fleetPoolSummary(telemetryStore.get("fleetTopo"));
    if (pool) {
      const t = vitalTone(pool.pct, 85, 95);
      segs.push(vitalSegHtml("GPU Pool", [{ text: `${pool.used.toFixed(1)} / ${pool.total.toFixed(1)} GB VRAM`, tone: t }, { text: `${pool.gpus} GPU${pool.gpus === 1 ? "" : "s"}`, tone: "is-dim" }], t, "Combined homelab VRAM across every reporting local GPU"));
    }
    el.hidden = !segs.length;
    el.classList.toggle("is-stale", !fleetVitalsFresh());
    el.innerHTML = segs.join('<span class="fv-div" aria-hidden="true"></span>');
    syncRibbonWrap(el);
  }
  /* v33 REQ-22: the ribbon wraps to clean rows instead of clipping; dividers that would dangle at a
   * row edge are hidden and the pill radius relaxes once it actually spans 2+ rows. */
  function syncRibbonWrap(el) {
    if (!el || el.hidden) return;
    const segEls = el.querySelectorAll(".fv-seg");
    if (!segEls.length) return;
    el.querySelectorAll(".fv-div").forEach((dv) => dv.classList.remove("is-edge"));
    const top0 = segEls[0].offsetTop;
    let wrapped = false;
    segEls.forEach((sg, i) => {
      if (i === 0) return;
      const prev = segEls[i - 1];
      if (sg.offsetTop > prev.offsetTop + 4) {
        wrapped = true;
        const dv = prev.nextElementSibling;
        if (dv && dv.classList.contains("fv-div")) dv.classList.add("is-edge");
      }
    });
    el.classList.toggle("is-wrapped", wrapped || segEls[segEls.length - 1].offsetTop > top0 + 4);
  }

  function fleetJobRowHtml(j, compact, idx) {
    const s = String(j.status || "unknown");
    const when = j.completed_at ? relAge(j.completed_at) : relAge(j.created_at);
    const row = (extra, attrs, tail) => `<div class="fleet-job-row${compact ? " is-compact" : ""}${extra}"${attrs}>
      <span class="led-dot ${jobTone(s)}" title="${esc(s)}"></span>
      <span class="fleet-job-cap mono" title="${esc(j.capability || "")}">${esc(j.capability || "unknown capability")}</span>
      ${compact ? "" : `<span class="fleet-job-worker">${esc(fleetFriendlyWorker(j.worker_id))}</span>`}
      <span class="fleet-job-status mono">${esc(s)}</span>
      <span class="fleet-job-elapsed mono" title="${esc(when)}">${esc(fmtElapsed(j.elapsed_ms))}</span>
      ${compact ? "" : askBtnHtml("fjob", j.job_id || "", `${j.capability || "this job"} on ${fleetFriendlyWorker(j.worker_id)}`)}${tail}
    </div>`;
    if (compact) return row("", "", "");
    // v36: expandable inline detail drawer, keyed by job ID so it survives periodic refreshes.
    const id = String(j.job_id || "");
    const open = !!id && jobDrawer.open === id;
    const did = `fjd-${idx}`;
    const toggle = id
      ? `<button type="button" class="fleet-job-toggle" data-job-toggle aria-expanded="${open}" aria-controls="${did}" aria-label="Job details" title="${open ? "Hide" : "Show"} job details"><span class="fjt-chev" aria-hidden="true"></span></button>`
      : "";
    return `<div class="fleet-job-item${open ? " is-open" : ""}" data-job-id="${esc(id)}">
      ${row(id ? " is-expandable" : "", "", toggle)}
      ${id ? `<div class="fleet-job-drawer" id="${did}" role="region" aria-label="Job ${esc(id)} details"${open ? "" : " inert"}><div class="fjd-clip"><div class="fjd-inner">${fleetJobDrawerHtml(j)}</div></div></div>` : ""}
    </div>`;
  }

  /* v36: drawer contents. Real /api/fleet/jobs fields only; the error string is scrubbed again in
   * the browser (private IPs, host:port pairs, URLs and absolute paths) on top of the server scrub. */
  const jobDrawer = { open: "" };
  function scrubJobText(v) {
    return String(v == null ? "" : v)
      .replace(/\bhttps?:\/\/\S+/gi, "[url]")
      .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b/g, "[private]")
      .replace(/\b[a-z][a-z0-9-]*(?:\.[a-z0-9-]+)*:\d{2,5}\b/gi, "[host]")
      .replace(/(?:^|(?<=[\s'"(=]))(?:~|\/(?:srv|home|etc|opt|var|usr|tmp|root|mnt|data|run|proc|dev))(?:\/[^\s'")]*)*/g, "[path]")
      .replace(/[\u2013\u2014]/g, "-")
      .slice(0, 200);
  }
  function fmtJobTime(iso) {
    const t = Date.parse(iso || "");
    if (Number.isNaN(t)) return "";
    const d = new Date(t);
    const p2 = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`;
  }
  function fleetJobDrawerHtml(j) {
    const s = String(j.status || "unknown").toLowerCase();
    const tone = jobTone(s);
    const failed = tone === "is-fail";
    const created = fmtJobTime(j.created_at);
    const done = fmtJobTime(j.completed_at);
    const field = (k, v, cls) => `<div class="fjd-field${cls ? " " + cls : ""}"><span class="fjd-k mono">${esc(k)}</span><span class="fjd-v">${v}</span></div>`;
    const rows = [
      field("Capability", `<span class="mono">${esc(j.capability || "unknown")}</span>`),
      field("Worker", esc(fleetFriendlyWorker(j.worker_id) || "Unassigned")),
      field("Status", `<span class="fjd-badge mono ${tone}">${esc(s)}</span>`),
      field("Elapsed", `<span class="mono">${esc(fmtElapsed(j.elapsed_ms))}</span>`),
    ];
    if (created) rows.push(field("Created", `<span class="mono">${esc(created)}</span> <span class="muted">${esc(relAge(j.created_at))}</span>`));
    if (done) rows.push(field("Completed", `<span class="mono">${esc(done)}</span> <span class="muted">${esc(relAge(j.completed_at))}</span>`));
    if (failed && j.error) rows.push(field("Error", `<span class="fjd-err mono">${esc(scrubJobText(j.error))}</span>`, "is-wide"));
    else if (failed) rows.push(field("Error", `<span class="muted">No error detail reported</span>`, "is-wide"));
    return `<div class="fjd-grid">${rows.join("")}</div>
      <div class="fjd-foot">
        <span class="fjd-id mono" title="Job ID">${esc(j.job_id || "")}</span>
        <button type="button" class="fjd-copy mono" data-job-copy="${esc(j.job_id || "")}">Copy Job ID</button>
      </div>`;
  }
  function setJobDrawer(item, open) {
    if (!item) return;
    const btn = item.querySelector("[data-job-toggle]");
    const drawer = item.querySelector(".fleet-job-drawer");
    item.classList.toggle("is-open", open);
    if (btn) { btn.setAttribute("aria-expanded", String(open)); btn.title = `${open ? "Hide" : "Show"} job details`; }
    if (drawer) drawer.inert = !open;
  }
  function toggleJobDrawer(item) {
    const id = item.getAttribute("data-job-id") || "";
    if (!id) return;
    const opening = jobDrawer.open !== id;
    const root = $("fleet-jobs-root");
    if (root) root.querySelectorAll(".fleet-job-item.is-open").forEach((el) => { if (el !== item) setJobDrawer(el, false); });
    jobDrawer.open = opening ? id : "";
    setJobDrawer(item, opening);
  }
  async function copyJobId(btn) {
    const id = btn.getAttribute("data-job-copy") || "";
    if (!id) return;
    let ok = false;
    try { ok = await copyText(id); } catch { ok = false; }
    if (!ok) { showToast("Could not copy the job ID."); return; }
    btn.textContent = "Copied";
    btn.classList.add("is-copied");
    clearTimeout(btn._copyT);
    btn._copyT = setTimeout(() => { btn.textContent = "Copy Job ID"; btn.classList.remove("is-copied"); }, 1600);
  }
  function bindFleetJobsRoot(root) {
    if (!root || root.dataset.jobsBound) return;
    root.dataset.jobsBound = "1";
    root.addEventListener("click", (e) => {
      if (e.target.closest("[data-ask]")) return;   // the Ask button keeps its own delegated handler
      const copy = e.target.closest("[data-job-copy]");
      if (copy) { e.preventDefault(); copyJobId(copy); return; }
      if (e.target.closest(".fleet-job-drawer")) return;   // reading or selecting text inside never collapses it
      const row = e.target.closest(".fleet-job-row.is-expandable");
      if (!row) return;
      if (!e.target.closest("[data-job-toggle]") && window.getSelection && String(window.getSelection()).length) return;
      toggleJobDrawer(row.closest(".fleet-job-item"));
    });
  }

  function renderFleetJobs() {
    const root = $("fleet-jobs-root");
    if (!root) return;
    const d = telemetryStore.get("fleetJobs");
    const sub = $("fleet-jobs-sub");
    if (!d) { root.innerHTML = `<div class="fleet-jobs-empty mono">Loading recent Diffuser jobs...</div>`; return; }
    const jobs = Array.isArray(d.jobs) ? d.jobs : [];
    if (sub) {
      const running = jobs.filter((j) => JOB_ACTIVE_STATES.has(String(j.status))).length;
      sub.textContent = d.online ? `${jobs.length} recent · ${running} running` : "feed offline";
    }
    if (!d.online) {
      root.innerHTML = emptyState("Diffuser job feed is unreachable.", "The router did not answer the read-only jobs query. Fleet bars above still reflect the last worker probe.");
      return;
    }
    if (!jobs.length) {
      root.innerHTML = emptyState("No Diffuser jobs recorded yet.", "Jobs appear here as soon as the router dispatches work to a lane.");
      return;
    }
    bindFleetJobsRoot(root);
    // v36: keep keyboard focus and a just-copied state across the periodic re-render.
    const ae = document.activeElement;
    const focusItem = ae && root.contains(ae) ? ae.closest(".fleet-job-item") : null;
    const focusId = focusItem ? focusItem.getAttribute("data-job-id") : "";
    const focusSel = ae && ae.matches && ae.matches("[data-job-copy]") ? "[data-job-copy]" : ae && ae.matches && ae.matches("[data-job-toggle]") ? "[data-job-toggle]" : "";
    const copiedEl = root.querySelector(".fjd-copy.is-copied");
    const copiedId = copiedEl ? copiedEl.getAttribute("data-job-copy") : "";
    root.innerHTML = jobs.slice(0, 10).map((j, i) => fleetJobRowHtml(j, false, i)).join("");
    if (focusId && focusSel) {
      const it = Array.from(root.querySelectorAll(".fleet-job-item")).find((el) => el.getAttribute("data-job-id") === focusId);
      const el = it && it.querySelector(focusSel);
      if (el) el.focus({ preventScroll: true });
    }
    if (copiedId) {
      const b = Array.from(root.querySelectorAll("[data-job-copy]")).find((el) => el.getAttribute("data-job-copy") === copiedId);
      if (b) { b.textContent = "Copied"; b.classList.add("is-copied"); b._copyT = setTimeout(() => { b.textContent = "Copy Job ID"; b.classList.remove("is-copied"); }, 900); }
    }
  }

  function fleetInspectorGpuHtml(n) {
    const cards = Array.isArray(n.gpus) ? n.gpus : [];
    const vramPct = n.vramFrac !== null && n.vramFrac !== undefined ? n.vramFrac * 100 : null;
    const ws = n.workerStatus;
    if (n.state === "standby") {
      return `<div class="fleet-insp-standby mono">Standby · 0 GPU. This host is enrolled and reachable but reports no local GPUs right now; its map node returns to a GPU core as soon as a card reports in.</div>`;
    }
    if (n.linked && cards.length >= 2) {
      return `<div class="fleet-insp-linked">
          <span class="fleet-link-badge">Linked · ${cards.length} GPUs</span>
        </div>
        <div class="fleet-bar-stack">
          ${fleetBarHtml("Pool", vramPct, n.vramTotal ? `${n.vramUsed.toFixed(1)} / ${n.vramTotal.toFixed(1)} GB` : "--", fleetVramTone(ws, vramPct))}
          ${fleetBarHtml("Peak", n.util, n.util !== null ? `${Math.round(n.util)}%` : "--", "is-emerald")}
        </div>
        <div class="fleet-insp-cards">
          ${cards.map((c) => `<div class="fleet-insp-card">
            <div class="fleet-insp-card-name mono">${esc(c.label)}</div>
            <div class="fleet-bar-stack">${fleetCardBarsHtml(c, ws, (n.workerIds || [])[0])}</div>
          </div>`).join("")}
        </div>`;
    }
    const one = cards.length === 1 ? cards[0] : null;
    const wid = (n.workerIds || [])[0];
    const sv = one && wid ? spark(sparkKeyGpu(wid, one.idx, "vram_pct"), "vram_pct") : "";
    const su = one && wid ? spark(sparkKeyGpu(wid, one.idx, "util_pct"), "util_pct", "emerald") : "";
    return `${one ? `<div class="fleet-insp-card-name mono">${esc(one.label)}</div>` : ""}
      <div class="fleet-bar-stack">
        ${fleetBarHtml("VRAM", vramPct, n.vramTotal ? `${n.vramUsed.toFixed(1)} / ${n.vramTotal.toFixed(1)} GB` : "--", fleetVramTone(ws, vramPct), sv)}
        ${fleetBarHtml("GPU", n.util, n.util !== null ? `${Math.round(n.util)}%` : "--", "is-emerald", su)}
      </div>`;
  }

  function fleetInspectorHostHtml(h) {
    if (!h) return `<div class="fleet-insp-standby mono">NUC host vitals unavailable right now.</div>`;
    const ram = fleetNum(h.ram_total_gb) !== null ? `${Number(h.ram_used_gb).toFixed(1)} / ${Number(h.ram_total_gb).toFixed(1)} GB` : "--";
    const temp = fleetNum(h.temp_c);
    const toneOf = (pct, a = 75, c = 90) => { const t = vitalTone(pct, a, c); return t || "is-champagne"; };
    return `<div class="fleet-bar-stack fleet-insp-host">
        ${fleetBarHtml("CPU", fleetNum(h.cpu_pct), fleetNum(h.cpu_pct) !== null ? `${Math.round(h.cpu_pct)}%` : "--", toneOf(h.cpu_pct), spark("nuc_cpu", "nuc_cpu"))}
        ${fleetBarHtml("RAM", fleetNum(h.ram_pct), ram, toneOf(h.ram_pct))}
        ${temp !== null ? fleetBarHtml("Temp", Math.min(100, temp), `${Math.round(temp)}C`, toneOf(temp, 80, 92), spark("nuc_temp", "nuc_temp")) : ""}
        ${fleetBarHtml("Disk", fleetNum(h.disk_pct), fleetNum(h.disk_pct) !== null ? `${Math.round(h.disk_pct)}%` : "--", toneOf(h.disk_pct))}
      </div>`;
  }

  /* v30 REQ-19: NUC on-die accelerators side by side: Arc 140T (LAYA) and the Intel NPU. */
  function fleetInspectorAccelHtml(n) {
    const arc = n.arc || {};
    const npu = n.npu;
    const arcHtml = `<div class="fleet-insp-accel is-arc">
        <div class="fleet-insp-accel-head mono"><span class="led-dot ${arc.online ? "is-pass" : "is-standby"}"></span>Arc 140T · LAYA</div>
        ${arc.online
          ? fleetBarHtml("Lat", arc.avgMs !== null && arc.avgMs !== undefined ? Math.min(100, arc.avgMs) : null, arc.avgMs != null ? `${arc.avgMs} ms` : "--", arc.avgMs != null && arc.avgMs > 80 ? "is-amber" : "is-emerald", spark("laya_ms", "laya_ms"))
          : `<span class="fleet-bar-nodata mono">Optional standby</span>`}
        <div class="fleet-insp-accel-sub mono">${arc.online ? `${arc.inferences} calls` : "no live reading"}</div>
      </div>`;
    let npuHtml;
    if (npu) {
      const maxF = fleetNum(npu.max_freq_mhz);
      npuHtml = `<div class="fleet-insp-accel is-npu">
        <div class="fleet-insp-accel-head mono"><span class="led-dot ${npu.active ? "is-pass" : "is-fail"}"></span>Intel NPU 3 · 13 TOPS · ${esc(bgeShort(npu.model))}</div>
        ${fleetBarHtml("Util", fleetNum(npu.util_pct) ?? 0, `${(fleetNum(npu.util_pct) ?? 0).toFixed(1)}%`, "is-emerald", spark("nuc_npu", "nuc_npu", "npu"))}
        <div class="fleet-insp-accel-sub mono">${esc(fleetNpuClockText(npu))}${maxF ? ` / ${Math.round(maxF)}` : ""} · ${Number(npu.mem_mb || 0).toFixed(0)} MB · ${esc(npu.power_state || "")}</div>
      </div>`;
    } else {
      npuHtml = `<div class="fleet-insp-accel is-npu is-off"><div class="fleet-insp-accel-head mono"><span class="led-dot"></span>Intel NPU</div><span class="fleet-bar-nodata mono">no NPU reading</span></div>`;
    }
    return `<div class="fleet-insp-accels">${arcHtml}${npuHtml}</div>`;
  }

  function renderFleetInspector() {
    const el = $("fleet-inspector");
    if (!el) return;
    const topo = telemetryStore.get("fleetTopo");
    const n = topo && topo.nodes ? topo.nodes[fleetMap.selected] : null;
    if (!n) {
      el.innerHTML = `<div class="fleet-insp-empty">
        <div class="serif fleet-insp-title">Node Inspector</div>
        <div class="mono muted">Click any node in the map to inspect live VRAM, compute, capabilities and recent Diffuser jobs.</div>
      </div>`;
      return;
    }
    const stale = !topo.fresh;
    const stateCls = stale ? "" : n.state === "idle" ? "is-pass" : n.state === "busy" || n.state === "draining" ? "is-warn" : "is-fail";
    const stateWord = stale ? "stale" : n.state === "absent" ? "not enrolled" : n.state;
    const kindWord = n.kind === "core" ? "Core hub" : n.kind === "cloud" ? "Cloud lane" : n.linked ? "Linked multi-GPU host" : n.state === "standby" ? "Local host · no GPU" : "Local GPU lane";
    const bars = n.kind === "core"
      ? `${fleetInspectorHostHtml(n.host)}${fleetInspectorAccelHtml(n)}<div class="fleet-insp-services">${(n.services || []).map((s) => `<div class="fleet-insp-svc"><span class="led-dot ${s.ok ? "is-pass" : "is-fail"}"></span><span>${esc(s.name)}</span><span class="mono muted">${esc(s.detail)}</span></div>`).join("")}</div>`
      : `${fleetInspectorGpuHtml(n)}`;
    const caps = n.capabilities || [];
    const capHtml = caps.length
      ? caps.slice(0, 8).map((c) => `<span class="fleet-cap-chip mono">${esc(c)}</span>`).join("") + (caps.length > 8 ? `<span class="fleet-cap-chip mono muted">+${caps.length - 8}</span>` : "")
      : `<span class="mono muted">${n.state === "absent" ? "Not enrolled in Diffuser" : "No capabilities reported"}</span>`;
    const jobs = n.jobs || [];
    const jobsHtml = jobs.length
      ? jobs.slice(0, 5).map((j) => fleetJobRowHtml(j, true)).join("")
      : `<span class="mono muted">No recent Diffuser jobs on ${esc(n.name)}.</span>`;
    el.innerHTML = `
      <div class="fleet-insp-head">
        <div>
          <div class="serif fleet-insp-title">${esc(n.name)}</div>
          <div class="mono fleet-insp-sub">${esc(kindWord)} · ${esc(stale ? "No fresh telemetry" : n.statusText)}</div>
        </div>
        <span class="fleet-insp-state mono" data-state="${esc(stale ? "stale" : n.state)}"><span class="led-dot ${stateCls}"></span>${esc(stateWord)}</span>
      </div>
      ${bars}
      <div class="hud-section-label mono">Capabilities</div>
      <div class="fleet-cap-row">${capHtml}</div>
      <div class="hud-section-label">Diffuser Jobs</div>
      <div class="fleet-insp-jobs">${jobsHtml}</div>
      <button type="button" class="hw-btn hw-btn-sm hw-btn-primary fleet-insp-ask" data-ask="fleetnode" data-ask-key="${esc(n.key)}">Ask Cavalier</button>
    `;
  }

  function fleetAskContext(kind, key) {
    const tail = "\n\nOperator asks: ";
    if (kind === "fleetnode") {
      const topo = telemetryStore.get("fleetTopo");
      const n = topo && topo.nodes ? topo.nodes[key] : null;
      if (!n) return null;
      const parts = [`state ${topo.fresh ? n.state : "stale"} (${n.statusText})`];
      if (n.vramTotal) parts.push(`${n.vramUsed.toFixed(1)} of ${n.vramTotal.toFixed(1)} GB VRAM used`);
      if (n.linked && Array.isArray(n.gpus)) {
        parts.push(`linked host, ${n.gpus.length} GPUs: ${n.gpus.map((c) => `${c.label} ${c.usedGb !== null ? c.usedGb.toFixed(1) : "?"} GB used${c.util !== null ? ` ${Math.round(c.util)}%` : ""}`).join("; ")}`);
      }
      if (n.util !== null) parts.push(`${Math.round(n.util)}% compute`);
      if (n.services) parts.push(n.services.map((s) => `${s.name} ${s.ok ? "ok" : "down"}`).join(", "));
      if (n.host) parts.push(`NUC host CPU ${n.host.cpu_pct ?? "?"}%, RAM ${n.host.ram_used_gb ?? "?"}/${n.host.ram_total_gb ?? "?"} GB, disk ${n.host.disk_pct ?? "?"}%${n.host.temp_c != null ? `, ${n.host.temp_c}C` : ""}`);
      if (n.npu) parts.push(`Intel NPU ${n.npu.active ? "embed service active" : "embed service stopped"} (${n.npu.model}), ${n.npu.util_pct}% util, ${n.npu.freq_mhz}/${n.npu.max_freq_mhz} MHz, ${n.npu.mem_mb} MB, power ${n.npu.power_state}`);
      if (n.tempC !== null && n.tempC !== undefined) parts.push(`GPU ${Math.round(n.tempC)}C`);
      const jobs = (n.jobs || []).slice(0, 5).map((j) => `${j.capability} ${j.status} ${fmtElapsed(j.elapsed_ms)}`).join("; ");
      return {
        kind: "ask_fleet_node",
        label: `${n.name} (Fleet map)`,
        returnPage: "system",
        placeholder: `Ask Cavalier about ${n.name}...`,
        promptPrefix: `[ASK ABOUT FLEET NODE: ${n.name}. Live Fleet reading at ${nowStamp()}: ${parts.join(", ")}. Capabilities: ${(n.capabilities || []).slice(0, 12).join(", ") || "none reported"}. Recent Diffuser jobs: ${jobs || "none"}. Check live Diffuser data before answering.]${tail}`,
      };
    }
    if (kind === "fjob") {
      const d = telemetryStore.get("fleetJobs");
      const j = d && Array.isArray(d.jobs) ? d.jobs.find((x) => String(x.job_id) === key) : null;
      if (!j) return null;
      const who = fleetFriendlyWorker(j.worker_id);
      return {
        kind: "ask_fleet_job",
        label: `${j.capability || "Diffuser job"} on ${who}`,
        returnPage: "system",
        placeholder: `Ask Cavalier about this ${j.capability || "Diffuser"} job...`,
        promptPrefix: `[ASK ABOUT DIFFUSER JOB ${j.job_id}: capability ${j.capability}, lane ${who}, status ${j.status}, created ${j.created_at || "unknown"}, ${j.completed_at ? "completed " + j.completed_at : "not completed"}, elapsed ${fmtElapsed(j.elapsed_ms)}${j.error ? ", error " + j.error : ""}. Read-only: do not resubmit or cancel anything.]${tail}`,
      };
    }
    return null;
  }

  /* ============================================================
   * v35: COPY SANITIZED FLEET SNAPSHOT
   * Plain-text diagnostic summary built only from the live telemetry already on screen.
   * Friendly names only; every line is scrubbed of addresses, ports, paths and tokens.
   * ============================================================ */
  function fleetSnapshotScrub(text) {
    return String(text ?? "")
      .replace(/[\u2012-\u2015\u2212]/g, "-")
      .replace(/\b[a-z][a-z0-9+.-]*:\/\/[^\s,;)]+/gi, "[link]")
      .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b/g, "[addr]")
      .replace(/\b(?:localhost|[a-z0-9-]+\.(?:local|lan|internal|home|arpa))(?::\d{1,5})?\b/gi, "[host]")
      .replace(/(^|[\s(=])(?:~|\.{1,2})?\/(?:[\w.@+-]+\/)*[\w.@+-]+\/?/g, "$1[path]")
      .replace(/\b[A-Za-z]:\\[^\s,;]+/g, "[path]")
      .replace(/\b(?:bearer|token|secret|apikey|api_key|password|pin)\s*[:=]\s*\S+/gi, "[redacted]")
      .replace(/\b(?:sk|pk|ghp|gho|ghs|xox[abp]|hf)[-_][A-Za-z0-9_-]{8,}\b/g, "[redacted]")
      .replace(/\b[A-Za-z0-9_-]{32,}\b/g, "[redacted]")
      .replace(/\b[0-9a-f]{20,}\b/gi, "[redacted]")
      .replace(/:(\d{4,5})\b/g, "")
      .replace(/[^\x20-\x7E\n\u00B7]/g, "");
  }
  function fleetSnapshotText() {
    const lines = [];
    const iso = new Date().toISOString();
    lines.push("Cavalier Fleet Snapshot");
    lines.push(`Time (UTC): ${iso.slice(0, 10)} ${iso.slice(11, 19)} UTC`);
    const topo = telemetryStore.get("fleetTopo");
    lines.push(`Telemetry: ${topo && topo.fresh ? "live" : "stale or unavailable"}`);

    const v = fleetVitalsFresh();
    const h = v && v.host;
    if (h) {
      const bits = [];
      if (fleetNum(h.cpu_pct) !== null) bits.push(`CPU ${Math.round(h.cpu_pct)}%`);
      if (fleetNum(h.ram_total_gb) !== null) bits.push(`RAM ${Number(h.ram_used_gb).toFixed(1)}/${Number(h.ram_total_gb).toFixed(1)} GB${fleetNum(h.ram_pct) !== null ? ` (${Math.round(h.ram_pct)}%)` : ""}`);
      if (fleetNum(h.temp_c) !== null) bits.push(`Temp ${Math.round(h.temp_c)}C`);
      if (fleetNum(h.disk_pct) !== null) bits.push(`Disk ${Math.round(h.disk_pct)}%`);
      lines.push(`NUC Host: ${bits.join(" · ") || "no readings"}`);
    } else lines.push("NUC Host: no fresh vitals");

    const npu = v && v.npu;
    if (npu && npu.available) {
      const bits = [npu.active ? "Live" : "Embed stopped"];
      if (npu.active) bits.push(`${(fleetNum(npu.util_pct) ?? 0).toFixed(1)}% util`);
      bits.push(`${Number(npu.mem_mb || 0).toFixed(0)} MB resident`);
      bits.push(fleetNpuClockText(npu));
      if (npu.power_state) bits.push(`power ${npu.power_state}`);
      lines.push(`Intel NPU: ${bits.join(" · ")}`);
    } else lines.push("Intel NPU: not detected");

    const gpuNodes = topo && topo.nodes && topo.fresh
      ? Object.values(topo.nodes).filter((n) => (n.kind === "gpu" || n.kind === "cloud") && (n.state === "idle" || n.state === "busy" || n.state === "draining"))
      : [];
    lines.push(`Active GPU Nodes: ${gpuNodes.length}`);
    gpuNodes.forEach((n) => {
      const bits = [n.state === "busy" ? "computing" : n.state];
      if (n.linked && Array.isArray(n.gpus) && n.gpus.length >= 2) bits.push(`Linked · ${n.gpus.length} GPUs`);
      if (n.vramTotal) bits.push(`VRAM ${Number(n.vramUsed || 0).toFixed(1)}/${Number(n.vramTotal).toFixed(1)} GB`);
      if (fleetNum(n.util) !== null) bits.push(`util ${Math.round(n.util)}%`);
      if (fleetNum(n.tempC) !== null) bits.push(`${Math.round(n.tempC)}C`);
      lines.push(`  - ${n.name || n.key}: ${bits.join(" · ")}`);
    });
    const pool = fleetPoolSummary(topo);
    lines.push(pool
      ? `GPU Pool: ${pool.used.toFixed(1)}/${pool.total.toFixed(1)} GB VRAM (${Math.round(pool.pct)}%) across ${pool.gpus} GPU${pool.gpus === 1 ? "" : "s"}`
      : "GPU Pool: no reporting local GPUs");

    const col = v && v.columbus;
    lines.push(col && col.available
      ? `Columbus Budget: ${fmtUsd(col.spent_usd)} spent / ${fmtUsd(col.cap_usd)} cap${fleetNum(col.pct) !== null ? ` (${col.pct}%)` : ""}${fleetNum(col.runs) !== null ? ` · ${col.runs} runs` : ""}`
      : "Columbus Budget: unavailable");

    const d = telemetryStore.get("fleetJobs");
    const jobs = d && Array.isArray(d.jobs) ? d.jobs : [];
    if (!d || !d.online) lines.push("Diffuser Jobs: feed offline");
    else {
      const tally = {};
      jobs.forEach((j) => { const st = String(j.status || "unknown"); tally[st] = (tally[st] || 0) + 1; });
      const running = jobs.filter((j) => JOB_ACTIVE_STATES.has(String(j.status))).length;
      const parts = Object.keys(tally).sort().map((k) => `${tally[k]} ${k}`);
      lines.push(`Diffuser Jobs: ${jobs.length} recent · ${running} running${parts.length ? ` · ${parts.join(", ")}` : ""}`);
      jobs.slice(0, 5).forEach((j) => {
        lines.push(`  - ${j.capability || "unknown capability"} · ${String(j.status || "unknown")} · ${fmtElapsed(j.elapsed_ms)} · ${fleetFriendlyWorker(j.worker_id)}`);
      });
    }
    return lines.map(fleetSnapshotScrub).join("\n");
  }
  let snapshotTimer = 0;
  async function copyFleetSnapshot() {
    const btn = $("btn-fleet-snapshot");
    let ok = false;
    try { ok = await copyText(fleetSnapshotText()); } catch { ok = false; }
    if (!ok) { showToast("Could not copy the Fleet snapshot.", true); return; }
    if (!btn) return;
    clearTimeout(snapshotTimer);
    btn.classList.add("is-copied");
    btn.textContent = "Copied";
    snapshotTimer = setTimeout(() => {
      btn.classList.remove("is-copied");
      btn.textContent = "Copy Snapshot";
    }, 1800);
  }

  return {
    fleetNum, fleetCards, stopFleetMap, applyFleetView, loadSystem, openN8nTab, loadFleetVitals, loadFleetPower, renderPowerPanel,
    renderSystem, publishFleetTopo, renderFleetJobs, renderFleetInspector, renderFleetVitalsRibbon,
    renderRailHeartbeat, renderFleetBars, fleetAskContext, fleetDisplayName, fleetCardLabel,
    fleetNpu, setFleetView, fleetPoolSummary, copyFleetSnapshot, fleetSnapshotText, selectFleetNode,
  };
}
