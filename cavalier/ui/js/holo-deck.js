import { getPersona } from "/js/persona-store.js?v=107";
import { loadOps, onOpsChange, opsAttentionHtml, handleOpsClick, getOps } from "/js/ops-attention.js?v=107";
import { isPreviewableReceipt, previewReceiptArtifact } from "/js/artifact-viewer.js?v=107";
/* Cavalier Optical Holo Stage (v40, Pass 23)
 *
 * The flagship desktop HUD (>= 1180px, HUD Mode "holo", the default there):
 *   - A deep midnight void, and an Optical Holographic Glass Table in the
 *     centre: a crisp SVG compass reticle (degree marks, tick arcs, rotating gold arcs), HTML
 *     node labels, a live Radial VRAM Ring Gauge, and the lazily loaded WebGL scene
 *     (/spatial-holo.js) with the NUC core, the sculpted dual-GPU Echo rig and the cloud cores.
 *   - The live Chat bay restyled as the left curved translucent glass wing (same DOM, same IDs).
 *   - A right curved glass Context Wing (Social / Studio, Approvals / Scout, Telemetry,
 *     Apps / Memory) with a 1-click Expand into the full workspace.
 *   - One floating glass command dock at the bottom with a compact Command trigger and a quiet
 *     status whisper (nodes live, active model, real Nod latency, approval gate).
 * Every other bay (Social, Fleet, Apps, Memory, Comms, Runs) opens as a full workspace over the
 * holographic backdrop; Chat (key 1) or Esc returns to the Stage. Nothing is hidden or removed:
 * the classic rail + annunciator stay in the DOM and come back with HUD Mode "classic".
 *
 * Data honesty (F0): everything drawn here comes from the shared telemetry store (fleetTopo,
 * fleetVitals, status, social). Waveforms plot only real samples collected since page load;
 * with no samples a series says so. Nothing here approves, queues or posts anything.
 */
const HUD_KEY = "cavalier_hud_mode_v3";
const WING_KEY = "cavalier_holo_wing";
const HOLO_MIN_W = 1180;
const R_FRAC = 0.46;            // compass radius as a fraction of min(stage w, h); shared with the 3D scene
const SERIES_CAP = 60;
const COALESCE_MS = 1500;
const WING_TABS = [
  { id: "dossiers", label: "Dossiers & Heartbeats", short: "Dossiers" },
  { id: "approvals", label: "Approvals / Scout", short: "Approvals" },
  { id: "studio", label: "Social / Studio", short: "Studio" },
  { id: "projects", label: "Projects & AGY", short: "Projects" },
  { id: "telemetry", label: "Telemetry", short: "Telemetry" },
];
/* Node slots on the table, degrees counter-clockwise from 3 o'clock (y up), radius in R units. */
const RIG_SLOTS = [30, -34, -146, 150, 180, 0];
const WOL_REASONS = ["Interactive session", "Media/Music job", "Benchmark"];
const CLOUD_SLOTS = [126, 78, -90, 198, -12];
const RIG_RADIUS = 0.62;
const CLOUD_RADIUS = 0.65;

/* Keep these factors aligned with cloudLook() in spatial-holo.js. */
function cloudScale(sku) {
  const s = String(sku || "");
  if (/H100/i.test(s)) return 1.28;
  if (/G4|G9|A100/i.test(s)) return 1.05;
  if (/L4/i.test(s)) return 0.82;
  return 1;
}

function seriesStore() {
  const map = new Map();
  return {
    push(key, v, at = Date.now()) {
      const n = typeof v === "number" ? v : Number(v);
      if (v === null || v === undefined || v === "" || !Number.isFinite(n)) return;
      let arr = map.get(key);
      if (!arr) { arr = []; map.set(key, arr); }
      const lastS = arr[arr.length - 1];
      if (lastS && at - lastS.t < COALESCE_MS) { lastS.v = n; lastS.t = at; return; }
      arr.push({ v: n, t: at });
      if (arr.length > SERIES_CAP) arr.splice(0, arr.length - SERIES_CAP);
    },
    values(key) { const a = map.get(key); return a ? a.map((s) => s.v) : []; },
    last(key) { const a = map.get(key); return a && a.length ? a[a.length - 1].v : null; },
  };
}

export function createHoloDeck(ctx) {
  const {
    state, $, esc, telemetryStore, subscribe, switchPage, openSocialTab, submitChatPrompt,
    openPalette, openShortcutHud, deckOverview, toggleApprovalRail, setCockpitTheme, THEMES,
    getActiveTheme, showToast, studioDraftItems, draftBody, parseThreadMeta, mediaUrlForPath,
    spatial, onHoloChange, prefersReducedMotion, relAge, projectMorningBrief,
    api, openAppsTab,
  } = ctx;

  const mq = window.matchMedia ? window.matchMedia(`(min-width: ${HOLO_MIN_W}px)`) : null;
  const series = seriesStore();
  const holo = {
    pref: "holo", on: false, wing: "telemetry", wingChosen: false, core: null, token: 0, loading: false,
    paused: "", model: null, built: false, lastSig: "", focus: "", directorKey: "", hoverKey: "",
    layout: "stage", projectsData: null, projectsLoading: false, projectsFailedAt: 0, arenaData: null,
    autoData: null, autoLoading: false, autoFetchedAt: 0, autoFailedAt: 0, autoPulsing: false,
    selectedNode: "", wolReason: "Interactive session", wolLease60: false, wolBusy: false, wolAlert: null, wolPollTimer: 0, wolPollLeft: 0,
    receipts: [], receiptsLoading: false, receiptsFetchedAt: 0, receiptsFailedAt: 0, receiptCheckingId: "",
    expandedPreviews: new Set(), previewTexts: new Map(), copiedPreviewId: "", copiedPreviewStatus: "", copiedTimer: 0,
  };
  try {
    const p = localStorage.getItem(HUD_KEY);
    if (p === "holo" || p === "classic") holo.pref = p;
    const w = localStorage.getItem(WING_KEY);
    if (WING_TABS.some((t) => t.id === w)) { holo.wing = w; holo.wingChosen = true; }
  } catch {}

  const num = (v) => { const n = typeof v === "number" ? v : Number(v); return v === null || v === undefined || v === "" || !Number.isFinite(n) ? null : n; };
  const gb = (v) => (v >= 10 ? v.toFixed(0) : v.toFixed(1));

  function wide() { return !mq || mq.matches; }
  function holoActive() { return holo.pref === "holo" && wide(); }

  /* ---------------- HUD mode ---------------- */
  function applyHudMode(opts = {}) {
    const on = holoActive();
    const changed = on !== holo.on;
    holo.on = on;
    const root = document.documentElement;
    if (on) root.setAttribute("data-hud", "holo");
    else root.removeAttribute("data-hud");
    syncExpanded();
    renderHudToggle();
    if (changed) {
      try { onHoloChange(on); } catch {}
      if (on) { renderAll(); startStage(); }
      else {
        stopStage();
        try { window.dispatchEvent(new CustomEvent("cavalier:holo-layout")); } catch {}
      }
    }
    if (opts.toast) showToast(holo.pref === "holo" ? (on ? "HUD: Optical Holo Stage." : "Optical Holo Stage needs a window at least 1180px wide.") : "HUD: Classic cockpit.");
  }
  function setHudMode(mode, opts = {}) {
    holo.pref = mode === "classic" ? "classic" : "holo";
    try { localStorage.setItem(HUD_KEY, holo.pref); } catch {}
    applyHudMode(opts);
  }
  function toggleHudMode(opts = {}) { setHudMode(holo.pref === "holo" ? "classic" : "holo", opts); }
  function renderHudToggle() {
    const row = $("rail-hud-toggle");
    if (row) {
      row.setAttribute("aria-checked", String(holo.pref === "holo"));
      row.setAttribute("data-mode", holo.pref);
      row.title = holo.pref === "holo"
        ? (wide() ? "HUD Mode: Optical Holo Stage. Click for the Classic cockpit." : "HUD Mode: Optical Holo (shows at 1180px and wider). Click for Classic.")
        : "HUD Mode: Classic cockpit. Click for the Optical Holo Stage.";
    }
    const b = $("holo-dock-hud");
    if (b) b.setAttribute("aria-pressed", String(holo.on));
  }
  function syncLayoutUi() {
    const shell = $("mfd-shell");
    const lay = holo.layout || "stage";
    if (shell) {
      shell.classList.toggle("is-layout-chat", lay === "chat");
      shell.classList.toggle("is-layout-right", lay === "right");
    }
    const map = { "hd-lay-chat": "chat", "hd-lay-stage": "stage", "hd-lay-right": "right" };
    Object.entries(map).forEach(([id, mode]) => {
      const el = $(id);
      if (!el) return;
      const on = lay === mode;
      el.classList.toggle("is-active", on);
      el.setAttribute("aria-pressed", String(on));
    });
    const cBtn = $("btn-holo-expand-chat");
    if (cBtn) {
      const on = lay === "chat";
      cBtn.classList.toggle("is-active", on);
      cBtn.setAttribute("aria-pressed", String(on));
      cBtn.textContent = on ? "Restore" : "Expand";
    }
    const rBtn = $("holo-wing-expand-split");
    if (rBtn) {
      const on = lay === "right";
      rBtn.classList.toggle("is-active", on);
      rBtn.setAttribute("aria-pressed", String(on));
      rBtn.textContent = on ? "Restore" : "Split";
    }
    document.documentElement.setAttribute("data-hud-layout", lay);
    try { window.dispatchEvent(new CustomEvent("cavalier:holo-layout")); } catch {}
    if (holo.core && typeof holo.core.setPaused === "function") {
      const page = state.activePage || "chat";
      holo.core.setPaused(!holo.on || page !== "chat" || lay !== "stage");
    }
  }
  function setHoloLayout(mode, opts = {}) {
    const next = (mode === "chat" || mode === "right") ? mode : "stage";
    if (state.activePage !== "chat" && next !== "stage") {
      switchPage("chat");
    }
    const layoutChanged = holo.layout !== next;
    holo.layout = next;
    if (layoutChanged) { try { window.dispatchEvent(new CustomEvent("cavalier:kinetic", { detail: { kind: "layout" } })); } catch {} }
    syncLayoutUi();
    if (next === "right" && holo.wing === "projects") loadProjectsWing();
    if (next === "right" && holo.wing === "dossiers") loadAutomationsWing();
    if (opts.toast) {
      showToast(next === "chat" ? "Chat expanded. 3D Holo paused." : next === "right" ? "Right frame expanded alongside Chat." : "3D Holo centerpiece restored.");
    }
  }
  function syncExpanded() {
    const shell = $("mfd-shell");
    if (!shell) return;
    const page = state.activePage || "chat";
    const expanded = holo.on && page !== "chat";
    shell.classList.toggle("is-holo-expanded", expanded);
    shell.classList.toggle("is-holo-stage", holo.on && !expanded);
    syncLayoutUi();
    if (holo.core) holo.core.setActive(holo.on && !expanded);
    document.querySelectorAll("[data-holo-nav]").forEach((b) => {
      const parent = { comms: "social", dispatch: "apps", memory: "apps" }[page] || page;
      const on = holo.on && b.getAttribute("data-holo-nav") === parent;
      b.classList.toggle("is-active", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
  }
  function onPage() { syncExpanded(); }
  /* Esc (after every overlay is closed) returns an expanded workspace to the Stage. */
  function returnToStage() {
    if (!holo.on || (state.activePage || "chat") === "chat") return false;
    switchPage("chat");
    return true;
  }

  /* ---------------- 3D table (lazy) ---------------- */
  function want3d() { return holo.on && spatial.on && !holo.paused; }
  function stopStage() {
    holo.token++;
    holo.loading = false;
    if (holo.core) { try { holo.core.dispose(); } catch {} }
    holo.core = null;
    const st = $("holo-stage");
    if (st) st.classList.remove("is-3d");
  }
  async function startStage() {
    const st = $("holo-stage");
    const host = $("holo-canvas-host");
    if (!st || !host) return;
    if (!want3d()) { stopStage(); return; }
    if (holo.core || holo.loading) return;
    holo.loading = true;
    const token = ++holo.token;
    let mod;
    try {
      mod = await import("/spatial-holo.js?v=107");
    } catch {
      if (token === holo.token) { holo.loading = false; holo.paused = "load-failed"; showToast("3D holo table paused, showing the 2D reticle: the 3D module failed to load.", true); }
      return;
    }
    if (token !== holo.token) return;
    holo.loading = false;
    holo.core = mod.start({
      host, rFrac: R_FRAC,
      onReady: () => { if (token === holo.token) st.classList.add("is-3d"); },
      onFallback: (reason) => {
        if (token !== holo.token) return;
        holo.core = null;
        holo.paused = reason || "guardrail";
        st.classList.remove("is-3d");
        showToast("3D holo table paused, showing the 2D reticle.", true);
      },
    });
    if (holo.core) {
      holo.core.setModel(holo.model);
      if (holo.focus && holo.core.setFocus) holo.core.setFocus(holo.focus);
      syncExpanded();
    }
  }
  /* Spatial Mode on/off follows through to the table (2D keeps the crisp reticle + glyphs). */
  function onSpatialChange() {
    if (!holo.on) return;
    holo.paused = "";
    if (want3d()) startStage(); else stopStage();
  }

  /* ---------------- Holo model from fleetTopo ---------------- */
  function buildModel() {
    const topo = telemetryStore.get("fleetTopo");
    if (!topo || !topo.nodes) return null;
    const stale = !topo.fresh;
    const nodes = [];
    const nuc = topo.nodes.nuc || {};
    const npu = nuc.npu || null;
    const npuUtil = npu ? num(npu.util_pct) : null;
    nodes.push({
      key: "nuc", kind: "core", x: 0, y: 0, name: "NUC", sku: "",
      state: stale ? "stale" : nuc.state || "offline",
      micro: nuc.npuSub || (npu ? (npuUtil !== null && npuUtil > 0 ? `Intel NPU 3 · ${Math.round(npuUtil)}%` : "NPU Ready") : ""),
      statusText: nuc.statusText || "",
      arcOn: Boolean(nuc.arc && nuc.arc.online),
      npuOn: Boolean(npu),
      npuHot: Boolean(npuUtil !== null && npuUtil > 0),
      pulse: "",
    });
    const order = Array.isArray(topo.order) ? topo.order : Object.keys(topo.nodes);
    let ri = 0, ci = 0;
    order.forEach((key) => {
      const n = topo.nodes[key];
      if (!n || key === "nuc" || !n.onMap) return;   // 0-GPU standby hosts (Warp) never reach the table
      const cloud = n.kind === "cloud";
      const cards = (n.gpus || []).map((c) => ({
        util: num(c.util),
        /* Real 0..1 VRAM fraction, or null. spatial-holo hides the liquid column when this is not finite. */
        frac: num(c.frac),
        tempC: num(c.tempC), model: c.model || "",
        usedGb: num(c.usedGb), totalGb: num(c.totalGb),
        thermal: Boolean(c.thermal), busy: (num(c.util) || 0) >= 15,
      }));
      /* Honest Echo topology: when gpus_linked_active is false, render each GPU as a separate independent node. */
      if (!cloud && cards.length >= 2 && !n.linked) {
        cards.forEach((c, idx) => {
          const deg = RIG_SLOTS[ri++ % RIG_SLOTS.length];
          const rad = (deg * Math.PI) / 180;
          const dist = deg === -90 ? 0.6 : RIG_RADIUS;
          const vramTxt = c.usedGb !== null && c.totalGb !== null && c.totalGb > 0
            ? `${c.usedGb.toFixed(1)}/${gb(c.totalGb)} GB` : "";
          const micro = [vramTxt, c.util !== null ? `${Math.round(c.util)}%` : "", c.tempC !== null ? `${Math.round(c.tempC)}C` : ""].filter(Boolean).join(" · ") || "Idle";
          nodes.push({
            key: `${key}:gpu${idx}`, parentKey: key, kind: "rig",
            x: Math.cos(rad) * dist, y: Math.sin(rad) * dist,
            name: `${n.short || n.name || key} · ${c.model || `GPU ${idx + 1}`}`,
            short: `${n.short || key} ${c.model || `GPU ${idx + 1}`}`, sku: "",
            state: stale ? "stale" : (n.state === "busy" && !c.busy ? "idle" : n.state),
            micro, statusText: micro,
            cards: [c], coCompute: false, thermal: Boolean(c.thermal),
            pulse: stale ? "" : n.pulse || "", linked: false,
            size: 0.84, xdna: false, xdnaOn: false,
            power: n.power || null, powerNodeId: (n.power && n.power.id) || key,
          });
        });
        return;
      }
      const deg = cloud ? CLOUD_SLOTS[ci++ % CLOUD_SLOTS.length] : RIG_SLOTS[ri++ % RIG_SLOTS.length];
      const rad = (deg * Math.PI) / 180;
      const dist = cloud ? CLOUD_RADIUS : deg === -90 ? 0.6 : RIG_RADIUS;
      /* Colab stays a cloud orb. sku is the real tier string (or ""). No synthetic util or frac. */
      const sku = n.colabGpu || "";
      nodes.push({
        key, kind: cloud ? "cloud" : "rig", x: Math.cos(rad) * dist, y: Math.sin(rad) * dist,
        name: n.name || n.short || key, short: n.short || n.name || key, sku,
        state: stale ? "stale" : n.state, micro: n.micro || "", statusText: n.statusText || "",
        cards: cloud ? [] : cards, coCompute: Boolean(n.linked && n.coCompute), thermal: Boolean(n.thermal),
        pulse: stale ? "" : n.pulse || "", linked: Boolean(n.linked),
        size: cloud ? cloudScale(sku) : (cards.length >= 2 && n.linked ? 1 : 0.85),
        xdna: false,
        xdnaOn: false,
        power: n.power || null,
        powerNodeId: (n.power && n.power.id) || key,
      });
    });
    // Radial VRAM Ring Gauge: live local GPU lanes only (cloud lanes excluded).
    let used = 0, total = 0;
    Object.values(topo.nodes).forEach((n) => {
      if (n.kind !== "gpu" || !n.vramTotal) return;
      if (!["idle", "busy", "draining"].includes(n.state)) return;
      used += n.vramUsed || 0; total += n.vramTotal;
    });
    return { nodes, stale, vram: total > 0 && !stale ? { used, total } : null, builtAt: topo.builtAt };
  }
  function onTopo() {
    const topo = telemetryStore.get("fleetTopo");
    if (topo && topo.fresh && topo.nodes) {
      // Honest rolling telemetry: one sample per real snapshot (coalesced within 1.5s).
      let used = 0, total = 0, maxTemp = null;
      Object.values(topo.nodes).forEach((n) => {
        if (n.kind !== "gpu" || !["idle", "busy", "draining"].includes(n.state)) return;
        if (n.vramTotal) { used += n.vramUsed || 0; total += n.vramTotal; }
        (n.gpus || []).forEach((c) => { const t = num(c.tempC); if (t !== null) maxTemp = Math.max(maxTemp ?? -1, t); });
      });
      if (total > 0) series.push("vram", (used / total) * 100);
      if (maxTemp !== null) series.push("gpu_temp", maxTemp);
    }
    holo.model = buildModel();
    if (holo.core) holo.core.setModel(holo.model);
    if (!holo.on) return;
    renderTable();
    renderWhisper();
    if (holo.wing === "telemetry") renderWing(); else renderMiniTelemetry();
  }
  function onVitals(v) {
    const t = v && v.host ? num(v.host.temp_c) : null;
    if (t !== null) series.push("nuc_temp", t);
    if (holo.on) { if (holo.wing === "telemetry") renderWing(); else renderMiniTelemetry(); }
  }

  /* ---------------- Reticle, labels, VRAM gauge ---------------- */
  function reticleSvg() {
    // viewBox in R = 100 units. Degree marks every 30, ticks every 5, rotating gold arcs.
    const out = [];
    const pol = (deg, r) => {
      const a = ((deg - 90) * Math.PI) / 180;   // 0 degrees at 12 o'clock, clockwise
      return [Math.cos(a) * r, Math.sin(a) * r];
    };
    const arc = (r, d0, d1) => {
      const [x0, y0] = pol(d0, r), [x1, y1] = pol(d1, r);
      return `M ${x0.toFixed(2)} ${y0.toFixed(2)} A ${r} ${r} 0 ${d1 - d0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
    };
    out.push(`<circle class="hr-void" r="104"/>`);
    out.push(`<circle class="hr-ring hr-outer" r="104"/>`);
    out.push(`<circle class="hr-ring hr-outer2" r="101.5"/>`);
    let ticks = "";
    for (let d = 0; d < 360; d += 2.5) {
      const major = d % 30 === 0, mid = d % 10 === 0;
      if (major && d % 30 === 0) continue;
      const len = mid ? 3.2 : 1.6;
      const [x0, y0] = pol(d, 98.6), [x1, y1] = pol(d, 98.6 - len);
      ticks += `M${x0.toFixed(2)} ${y0.toFixed(2)}L${x1.toFixed(2)} ${y1.toFixed(2)}`;
    }
    out.push(`<path class="hr-ticks" d="${ticks}"/>`);
    let majors = "";
    for (let d = 0; d < 360; d += 30) {
      const [x0, y0] = pol(d, 99.5), [x1, y1] = pol(d, 93.2);
      majors += `M${x0.toFixed(2)} ${y0.toFixed(2)}L${x1.toFixed(2)} ${y1.toFixed(2)}`;
    }
    out.push(`<path class="hr-majors" d="${majors}"/>`);
    for (let d = 0; d < 360; d += 30) {
      const [x, y] = pol(d, 88.6);
      const txt = d === 0 ? "000" : String(d);
      out.push(`<text class="hr-deg" x="${x.toFixed(2)}" y="${y.toFixed(2)}" transform="rotate(${d} ${x.toFixed(2)} ${y.toFixed(2)})">${txt}</text>`);
    }
    out.push(`<circle class="hr-ring hr-mid" r="83"/>`);
    out.push(`<circle class="hr-ring hr-inner" r="62"/>`);
    out.push(`<circle class="hr-ring hr-dash" r="38"/>`);
    out.push(`<path class="hr-cross" d="M-104 0H-66M66 0H104M0 -104V-66M0 66V104"/>`);
    out.push(`<circle class="hr-ring hr-core-guide" r="22"/>`);
    // The rotating arcs live in their own SVG layers so they turn on the compositor (no repaint).
    const vb = 'viewBox="-112 -112 224 224" aria-hidden="true" focusable="false"';
    const spinA = `<svg class="holo-reticle-svg hr-spin hr-spin-a" ${vb}><path class="hr-gold" d="${arc(80, 200, 330)}"/><path class="hr-gold" d="${arc(80, 20, 150)}"/><path class="hr-gold-dim" d="${arc(80, 160, 190)}"/></svg>`;
    const spinB = `<svg class="holo-reticle-svg hr-spin hr-spin-b" ${vb}><path class="hr-cyan-arc" d="${arc(76, 100, 250)}"/><path class="hr-cyan-arc" d="${arc(76, 285, 345)}"/><path class="hr-cyan-arc" d="${arc(76, 10, 60)}"/></svg>`;
    return `<svg class="holo-reticle-svg hr-base" ${vb}>${out.join("")}</svg>${spinA}${spinB}`;
  }
  function stageMetrics() {
    const host = $("holo-stage");
    if (!host) return null;
    const r = host.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    return { w: r.width, h: r.height, cx: r.width / 2, cy: r.height / 2, R: Math.min(r.width, r.height) * R_FRAC };
  }
  function layoutReticle() {
    const m = stageMetrics();
    const ret = $("holo-reticle");
    if (!m || !ret) return;
    // viewBox is 224 units for 2 x 112; R maps to 100 units.
    const size = (m.R / 100) * 224;
    ret.style.width = `${size}px`;
    ret.style.height = `${size}px`;
    ret.style.left = `${m.cx - size / 2}px`;
    ret.style.top = `${m.cy - size / 2}px`;
    const labels = $("holo-labels");
    if (labels) labels.style.setProperty("--holo-r", `${m.R}px`);
  }
  function renderTable() {
    const layer = $("holo-labels");
    const m = stageMetrics();
    if (!layer || !m) return;
    layoutReticle();
    const model = holo.model;
    const nodes = model ? model.nodes : [];
    const html = nodes.map((n) => {
      const px = m.cx + n.x * m.R;
      const py = m.cy - n.y * m.R;
      const sc = n.size || 1;
      // Anchor every non-core node radially clear of its 3D wireframe/orb; keep core label cleanly below the orb rings.
      const above = n.kind !== "core" && n.y >= 0.12;
      const clear = (n.kind === "rig" ? 0.275 : 0.165) * sc * m.R + 10;
      const ly = n.kind === "core"
        ? (m.cy + 0.215 * m.R)
        : (above ? (py - clear) : (py + clear));
      const glyphR = (n.kind === "core" ? 0.1 : n.kind === "rig" ? 0.2 * sc : 0.06 * sc) * m.R;
      const title = n.kind === "core" ? "NUC" : n.kind === "rig" ? rigTitle(n) : n.short;
      const sub = n.kind === "core" ? (n.micro || "") : (n.micro || "");
      const st = n.state || "offline";
      const glyph = `<span class="holo-glyph holo-glyph-${n.kind}" data-state="${esc(st)}" style="left:${px.toFixed(1)}px;top:${py.toFixed(1)}px;width:${(glyphR * 2).toFixed(1)}px;height:${(glyphR * 2).toFixed(1)}px" aria-hidden="true">${n.kind === "rig" ? '<i class="hg-card"></i><i class="hg-card"></i>' : ""}</span>`;
      const focused = holo.focus === n.key;
      const fR = (n.kind === "core" ? 0.22 : n.kind === "rig" ? 0.3 * sc : 0.17 * sc) * m.R * 2.7;
      const ring = focused ? `<span class="holo-focus" style="left:${px.toFixed(1)}px;top:${py.toFixed(1)}px;width:${fR.toFixed(1)}px;height:${fR.toFixed(1)}px" aria-hidden="true"><i class="hf-ring"></i><i class="hf-dash"></i><i class="hf-ticks"></i></span>` : "";
      const label = ring + `<button type="button" class="holo-node-label is-${n.kind}${above ? " is-above" : ""}${focused ? " is-focused" : ""}" data-holo-node="${esc(n.key)}" data-state="${esc(st)}" style="left:${px.toFixed(1)}px;top:${ly.toFixed(1)}px" title="${esc(`${title}: ${n.statusText || st}. Open Fleet.`)}">
          <span class="hnl-name">${esc(title)}</span>${sub ? `<span class="hnl-sub mono">${esc(sub)}</span>` : ""}
        </button>`;
      return glyph + label;
    }).join("");
    layer.innerHTML = html;
    if (!nodes.length) layer.insertAdjacentHTML("beforeend", `<div class="holo-empty mono" style="left:${m.cx}px;top:${m.cy + m.R * 0.25}px">Waiting for live fleet telemetry</div>`);
    try { window.dispatchEvent(new CustomEvent("cavalier:holo-layout")); } catch {}
  }
  function rigTitle(n) {
    const models = (n.cards || []).map((c) => String(c.model || "").replace(/^(RTX|GTX)\s+/, "")).filter(Boolean);
    if (models.length >= 2) return `${n.short} ${models.join("+")}`;
    return n.name;
  }

  /* ---------------- Waveforms (real samples only) ---------------- */
  function wavePath(vals, w, h, lo, hi) {
    if (!vals.length) return { line: "", fill: "", lastX: 0, lastY: 0 };
    const span = Math.max(hi - lo, 1e-6);
    const n = vals.length;
    const padL = 4;
    const xMax = w - 8;
    const step = n > 1 ? (xMax - padL) / (SERIES_CAP - 1) : 0;
    const x0 = n > 1 ? xMax - step * (n - 1) : xMax;
    const pts = vals.map((v, i) => [x0 + i * step, h - 3 - ((Math.max(lo, Math.min(hi, v)) - lo) / span) * (h - 8)]);
    if (n === 1) {
      const [x, y] = pts[0];
      /* One sample is a point. A dashed horizon across the plot would look like a trace we do not have. */
      return { line: "", fill: "", lead: "", lastX: x, lastY: y, flat: true };
    }
    let d = `M${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
    for (let i = 1; i < n; i++) {
      const [xa, ya] = pts[i - 1], [xb, yb] = pts[i];
      const mx = (xa + xb) / 2;
      d += `C${mx.toFixed(1)} ${ya.toFixed(1)} ${mx.toFixed(1)} ${yb.toFixed(1)} ${xb.toFixed(1)} ${yb.toFixed(1)}`;
    }
    const fill = `${d}L${pts[n - 1][0].toFixed(1)} ${h}L${pts[0][0].toFixed(1)} ${h}Z`;
    // Window not full yet: a dashed hairline marks "history pending" (it is not data).
    const lead = x0 > 1 ? `M0 ${pts[0][1].toFixed(1)}H${x0.toFixed(1)}` : "";
    return { line: d, fill, lead, lastX: pts[n - 1][0], lastY: pts[n - 1][1] };
  }
  function waveHtml(id, label, unit, key, tone, h, opts = {}) {
    const vals = series.values(key);
    const w = 300;
    let lo = opts.floor ?? 0, hi = opts.ceil ?? 100;
    if (vals.length && opts.auto) {
      const mn = Math.min(...vals), mx = Math.max(...vals);
      const pad = Math.max(opts.minSpan || 6, mx - mn) / 2;
      const mid = (mn + mx) / 2;
      lo = Math.max(opts.floor ?? -Infinity, mid - pad - 1); hi = mid + pad + 1;
    }
    const p = wavePath(vals, w, h, lo, hi);
    const last = series.last(key);
    const grid = [0.25, 0.5, 0.75].map((f) => `<path class="hw-grid" d="M0 ${(h * f).toFixed(1)}H${w}"/>`).join("");
    const body = vals.length
      ? `${p.lead ? `<path class="hw-lead" d="${p.lead}"/>` : ""}${p.fill ? `<path class="hw-fill" d="${p.fill}" fill="url(#${id}-grad)"/>` : ""}${p.line ? `<path class="hw-line-glow" d="${p.line}"/><path class="hw-line" d="${p.line}"/>` : ""}<circle class="hw-head" cx="${p.lastX.toFixed(1)}" cy="${p.lastY.toFixed(1)}" r="2.6"/>`
      : "";
    return `<div class="holo-wave ${tone}" data-wave="${esc(key)}">
        <div class="hw-head-row"><span class="hw-label mono">${esc(label)}</span><span class="hw-val mono">${last !== null ? `${Math.round(last)}${unit}` : "--"}</span></div>
        <svg class="hw-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
          <defs><linearGradient id="${id}-grad" x1="0" y1="0" x2="0" y2="1"><stop offset="0" class="hw-stop-a"/><stop offset="1" class="hw-stop-b"/></linearGradient></defs>
          ${grid}${body}
        </svg>
        ${vals.length ? `<div class="hw-foot mono">${vals.length} live sample${vals.length === 1 ? "" : "s"}${opts.note ? ` · ${esc(opts.note)}` : ""}</div>` : `<div class="hw-foot mono">${esc(opts.empty || "Waiting for the first live sample")}</div>`}
      </div>`;
  }
  function tempSeriesKey() {
    if (series.values("gpu_temp").length) return { key: "gpu_temp", label: "GPU TEMP", note: "hottest live card" };
    return { key: "nuc_temp", label: "NUC TEMP", note: "NUC package" };
  }
  function telemetryWavesHtml(big) {
    const t = tempSeriesKey();
    const h = big ? 78 : 46;
    return waveHtml(big ? "hwv-big" : "hwv-mini", "VRAM", "%", "vram", "is-cyan", h, { floor: 0, ceil: 100, note: "local GPU pool", empty: "No live GPU VRAM samples yet" })
      + waveHtml(big ? "hwt-big" : "hwt-mini", t.label, " C", t.key, "is-gold", h, { auto: true, minSpan: 8, floor: 0, note: t.note, empty: "No live temperature samples yet" });
  }
  function renderMiniTelemetry() {
    const el = $("holo-wing-mini");
    if (!el) return;
    const show = holo.wing !== "telemetry";
    el.hidden = !show;
    if (show) el.innerHTML = `<div class="hcw-section-label">Live Telemetry</div>${telemetryWavesHtml(false)}`;
  }

  /* ---------------- Right Context Wing ---------------- */
  function renderWingTabs() {
    const tabs = $("holo-wing-tabs");
    if (!tabs) return;
    tabs.innerHTML = WING_TABS.map((t) => `<button type="button" class="hcw-tab mono${t.id === holo.wing ? " is-active" : ""}" role="tab" aria-selected="${t.id === holo.wing}" data-holo-wing="${t.id}" title="${esc(t.label)}">${esc(t.short)}</button>`).join("");
    const title = $("holo-wing-title");
    const cur = WING_TABS.find((t) => t.id === holo.wing);
    if (title && cur) title.textContent = cur.label;
  }
  function latestDraft() {
    const items = studioDraftItems ? studioDraftItems() : [];
    return items.slice().sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")))[0] || null;
  }
  function studioWingHtml() {
    const it = latestDraft();
    const sc = ((state.status || {}).social_counts) || {};
    const items = state.socialItems || [];
    const drafts = studioDraftItems ? studioDraftItems().length : 0;
    const queued = items.filter((i) => i.status === "QUEUED").length;
    const stats = `<div class="hcw-stats">
        <span class="hcw-stat"><b class="mono">${drafts}</b><i>Drafts</i></span>
        <span class="hcw-stat"><b class="mono">${Number(sc.inbox || 0)}</b><i>Inbox</i></span>
        <span class="hcw-stat"><b class="mono">${queued}</b><i>Shaker</i></span>
      </div>`;
    if (!it) {
      return `<div class="hcw-eyebrow mono">Post Composer</div>
        <div class="hcw-empty">No Studio draft in progress. Start one and it shows here live, with a quick preview.</div>
        ${stats}
        <div class="hcw-actions"><button type="button" class="hcw-btn is-primary" data-holo-act="new-post">+ New Post</button><button type="button" class="hcw-btn" data-holo-act="open-studio">Open Studio</button></div>`;
    }
    const meta = parseThreadMeta ? parseThreadMeta(it) : { key: "Draft", index: 1, total: 1 };
    const body = draftBody ? draftBody(it) : "";
    const mediaRaw = String(it.media_path || "");
    const media = mediaRaw && mediaUrlForPath ? mediaUrlForPath(mediaRaw) : "";
    const isVideo = /\.(mp4|webm|mov|m4v)(\?|$)/i.test(mediaRaw) || /\.(mp4|webm|mov|m4v)(\?|$)/i.test(media);
    const isImg = Boolean(media) && !isVideo && (/\.(png|jpe?g|webp|gif|avif|svg)(\?|$)/i.test(mediaRaw) || /\.(png|jpe?g|webp|gif|avif|svg)(\?|$)/i.test(media));
    const mediaHtml = isVideo
      ? `<div class="hcw-pv-video mono">Video attached</div>`
      : isImg
        ? `<img class="hcw-pv-media" src="${esc(media)}" alt="" loading="lazy" decoding="async" data-lightbox="holo-preview" data-lightbox-name="Attached media">`
        : "";
    const age = relAge && it.updated_at ? relAge(it.updated_at) : "";
    if (body) holo.previewTexts.set(String(it.id || ""), body);
    const len = body.length;
    return `<div class="hcw-eyebrow mono">Post Composer · ${esc(it.status || "")}</div>
      <div class="hcw-draft-title">${esc(meta.key)}${meta.total > 1 ? ` <span class="mono">(${meta.index}/${meta.total})</span>` : ""}</div>
      <article class="hcw-preview" aria-label="Quick preview of the latest Studio draft">
        <header class="hcw-pv-head"><img src="/cavalier-hero.jpg" alt="" width="26" height="26"><span class="hcw-pv-name">${esc(getPersona().display_name || "Operator")}</span><span class="hcw-pv-handle mono">${esc(getPersona().handle || "@operator")}</span></header>
        <div class="hcw-pv-text" data-holo-pv-body="${esc(it.id)}">${body ? "" : '<span class="muted">Empty draft</span>'}</div>
        <div class="hcw-pv-tools" data-holo-pv-tools="${esc(it.id)}"></div>
        ${mediaHtml}
        <footer class="hcw-pv-foot mono"><span>${len} chars</span>${age ? `<span>${esc(age)}</span>` : ""}<span class="hcw-gate">Approval required</span></footer>
      </article>
      ${stats}
      <div class="hcw-actions"><button type="button" class="hcw-btn is-primary" data-holo-act="edit-draft" data-holo-id="${esc(it.id)}">Edit in Studio</button><button type="button" class="hcw-btn" data-holo-act="attach-evidence" data-holo-id="${esc(it.id)}">Attach Evidence</button><button type="button" class="hcw-btn" data-holo-act="new-post">+ New</button></div>`;
  }
  function approvalsWingHtml() {
    const st = state.status || {};
    const sc = st.social_counts || {};
    const items = state.socialItems || [];
    const mentions = items.filter((i) => !["scout", "studio", "new_post"].includes(i.kind) && ["INBOX", "DRAFTING", "PROOFED"].includes(i.status));
    const proofed = items.filter((i) => ["scout", "studio", "new_post"].includes(i.kind) && i.status === "PROOFED");
    const scouts = items.filter((i) => i.kind === "scout" && ["INBOX", "DRAFTING", "PROOFED"].includes(i.status))
      .sort((a, b) => Number(b.scout_score || 0) - Number(a.scout_score || 0));
    const ns = telemetryStore.get("nodState");
    const nodAppr = telemetryStore.get("nodApprovals");
    const nod = (ns && Array.isArray(ns.verificationRequests) ? ns.verificationRequests.length : 0) + (Array.isArray(nodAppr) ? nodAppr.length : 0);
    const rows = [
      { k: "GitHub / Comms", v: Number(st.pending_comms || 0), act: "comms" },
      { k: "Inbox mentions", v: mentions.length || Number(sc.inbox || 0), act: "inbox" },
      { k: "Proofed drafts", v: proofed.length, act: "studio" },
      { k: "Scout candidates", v: scouts.length || Number(sc.scout || 0), act: "scout" },
      { k: "Nod requests", v: nod, act: "rail" },
    ];
    const list = scouts.slice(0, 3).map((i) => {
      const sid = String(i.id || "");
      const srcTxt = String(i.source_text || "").trim();
      if (srcTxt) holo.previewTexts.set(sid, srcTxt);
      return `<div class="hcw-item hcw-item-card" data-holo-scout-id="${esc(sid)}">
        <button type="button" class="hcw-item-open" data-holo-act="scout-item" data-holo-id="${esc(sid)}">
          <span class="hcw-item-head mono"><span>${esc(i.author_handle || "@unknown")}</span>${i.scout_score != null ? `<span class="hcw-score">${esc(String(Math.round(Number(i.scout_score) || 0)))}</span>` : ""}</span>
          ${i.scout_angle ? `<span class="hcw-item-angle">${esc(String(i.scout_angle))}</span>` : ""}
        </button>
        <div class="hcw-item-text" data-holo-pv-body="${esc(sid)}"></div>
        <div class="hcw-pv-tools is-compact" data-holo-pv-tools="${esc(sid)}"></div>
      </div>`;
    }).join("");
    return `<div class="hcw-eyebrow mono">Waiting on you · nothing ships without your OK</div>
      <div class="hcw-rows">${rows.map((r) => `<button type="button" class="hcw-row${r.v ? " has-items" : ""}" data-holo-act="appr-${r.act}"><span>${esc(r.k)}</span><b class="mono">${r.v}</b></button>`).join("")}</div>
      ${list ? `<div class="hcw-section-label mono">Top Scout picks</div><div class="hcw-list">${list}</div>` : ""}
      <div class="hcw-actions"><button type="button" class="hcw-btn is-primary" data-holo-act="open-rail">Open Approval Rail</button><button type="button" class="hcw-btn" data-holo-act="open-scout">Scout</button></div>`;
  }
  function npuWingRows() {
    const v = telemetryStore.get("fleetVitals");
    const nucLive = v && v.npu && v.npu.available ? v.npu : null;
    const focusCls = (key) => (holo.focus && holo.focus === key ? " is-focused" : "");
    let nucVals = "Waiting for a live reading";
    if (nucLive) {
      const util = num(nucLive.util_pct);
      const freq = num(nucLive.freq_mhz);
      const mem = num(nucLive.mem_mb);
      const model = String(nucLive.model || "").startsWith("bge-small") ? "bge-small" : (nucLive.model || "bge-small");
      nucVals = `${util !== null ? util.toFixed(1) + "%" : "--"} · ${freq !== null ? Math.round(freq) + " MHz" : "--"} · ${mem !== null ? Math.round(mem) + " MB" : "--"} · ${model} · ${nucLive.active ? "Live" : "Stopped"}`;
    }
    return `<button type="button" class="hcw-gpu${focusCls("nuc")}" data-holo-node="nuc" title="NUC Intel NPU 3. Lock the table reticle. Click to open Fleet.">
        <span class="hcw-gpu-name">NUC · Intel NPU 3 (13 TOPS)</span>
        <span class="hcw-gpu-vals mono">${esc(nucVals)}</span>
      </button>`;
  }
  function fmtWolSecs(sec) {
    const n = num(sec);
    if (n === null || n <= 0) return "";
    return n < 60 ? `${Math.round(n)}s` : `${Math.round(n / 60)}m`;
  }
  function stopWolPoll() {
    if (holo.wolPollTimer) { clearInterval(holo.wolPollTimer); holo.wolPollTimer = 0; }
    holo.wolPollLeft = 0;
  }
  function startWolTransitionPoll(nodeId) {
    stopWolPoll();
    holo.wolPollLeft = 10;
    holo.wolPollTimer = setInterval(() => {
      if (!state.authenticated || !holo.wolPollLeft) { stopWolPoll(); return; }
      holo.wolPollLeft -= 1;
      try { window.dispatchEvent(new CustomEvent("cavalier:power-updated", { detail: { node: nodeId } })); } catch {}
      const pd = telemetryStore.get("fleetPower");
      const pn = pd && Array.isArray(pd.nodes) ? pd.nodes.find((x) => String(x.id || "").toLowerCase() === String(nodeId).toLowerCase()) : null;
      const st = pn ? String(pn.state || "").toLowerCase() : "";
      if (st === "idle" || st === "awake" || st === "online" || st === "busy") stopWolPoll();
    }, 3000);
  }
  function makePowerIdemKey(act, nodeId) {
    const rnd = Math.random().toString(36).slice(2, 8);
    return `cav-${String(act || "pwr")}-${String(nodeId || "node")}-${Date.now().toString(36)}-${rnd}`;
  }
  function fmtExpiryClock(iso) {
    if (!iso) return "";
    const d = new Date(String(iso));
    if (Number.isNaN(d.getTime())) return "";
    return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}Z`;
  }
  function fmtAgeSecs(s) {
    const n = num(s);
    if (n === null || n < 0) return "age unknown";
    if (n > 45) return `stale ${Math.round(n)}s`;
    return `${Math.round(n)}s`;
  }
  function holoReadinessSpec(powerData, vitals) {
    const r = (powerData && powerData.readiness && typeof powerData.readiness === "object" ? powerData.readiness : null)
      || (vitals && vitals.readiness && typeof vitals.readiness === "object" ? vitals.readiness : null);
    if (!r) return { status: "unknown", text: "UNKNOWN · no sample", ageSecs: null, gpus: [] };
    const staleAfter = num(r.stale_after_secs) ?? 45;
    const age = num(r.sample_age_secs);
    const stale = Boolean(r.stale) || age === null || age > staleAfter;
    let st = String(r.status || "unknown").toLowerCase();
    if (!["ready", "caution", "hot", "sleeping", "unknown"].includes(st)) st = "unknown";
    if (stale) st = "unknown";
    const cC = num(r.caution_c) ?? 80;
    const hC = num(r.hot_c) ?? 92;
    const lbl = st === "ready" ? "READY"
      : st === "caution" ? `CAUTION >=${cC}C`
        : st === "hot" ? `HOT >=${hC}C`
          : st === "sleeping" ? "SLEEPING"
            : "UNKNOWN";
    return { status: st, text: `${lbl} · ${fmtAgeSecs(age)}`, ageSecs: age, gpus: Array.isArray(r.gpus) ? r.gpus : [] };
  }
  function thermalGuardSpec(powerData, topo, vitals) {
    const tg = powerData && powerData.thermal_guard && typeof powerData.thermal_guard === "object"
      ? powerData.thermal_guard : null;
    const warnC = tg && Number.isFinite(Number(tg.warn_c)) ? Number(tg.warn_c) : 80;
    const hotC = tg && Number.isFinite(Number(tg.hot_c)) ? Number(tg.hot_c) : 92;
    let maxT = tg && tg.max_temp_c != null && Number.isFinite(Number(tg.max_temp_c)) ? Number(tg.max_temp_c) : null;
    if (maxT === null) {
      const temps = [];
      if (vitals && vitals.host && Number.isFinite(Number(vitals.host.temp_c))) temps.push(Number(vitals.host.temp_c));
      if (topo && topo.nodes) {
        Object.values(topo.nodes).forEach((n) => {
          (n && n.gpus || []).forEach((g) => {
            if (g && g.tempC != null && Number.isFinite(Number(g.tempC))) temps.push(Number(g.tempC));
          });
        });
      }
      if (temps.length) maxT = Math.max(...temps);
    }
    let st = tg && tg.status ? String(tg.status).toLowerCase() : "";
    if (!["ok", "warn", "hot"].includes(st)) {
      st = maxT !== null && maxT >= hotC ? "hot" : maxT !== null && maxT >= warnC ? "warn" : "ok";
    }
    const label = st === "hot"
      ? `HOT >=${hotC}C`
      : st === "warn"
        ? `WARN >=${warnC}C`
        : "OK";
    const tempTxt = maxT !== null ? ` · ${Math.round(maxT)}C` : "";
    return { status: st, maxTempC: maxT, warnC, hotC, text: `Thermal ${label}${tempTxt}` };
  }
  function nodeThermalPillHtml(pNode, modelNode, fn) {
    const rawT = pNode && pNode.temp_c != null ? Number(pNode.temp_c)
      : (modelNode && Array.isArray(modelNode.cards) && modelNode.cards[0] && modelNode.cards[0].tempC != null ? Number(modelNode.cards[0].tempC)
        : (fn && Array.isArray(fn.gpus) && fn.gpus[0] && fn.gpus[0].tempC != null ? Number(fn.gpus[0].tempC) : null));
    if (rawT === null || !Number.isFinite(rawT)) return "";
    const st = rawT >= 92 ? "hot" : rawT >= 80 ? "warn" : "ok";
    const lbl = st === "hot" ? `HOT ${Math.round(rawT)}C` : st === "warn" ? `WARN ${Math.round(rawT)}C` : `OK ${Math.round(rawT)}C`;
    return `<span class="thermal-guard-pill is-${st} mono">${esc(lbl)}</span>`;
  }
  async function runHoloPowerAction(act, nodeId) {
    if (!nodeId || holo.wolBusy || typeof api !== "function") return;
    if (act === "wol-sleep" && holo.confirmSleepNode !== nodeId) {
      holo.confirmSleepNode = nodeId;
      renderWing();
      return;
    }
    holo.confirmSleepNode = "";
    holo.wolBusy = true;
    holo.wolAlert = null;
    renderWing();
    const reason = holo.wolReason || "Interactive session";
    let path = "";
    let body = {};
    if (act === "wol-wake") {
      path = "/api/power/wake";
      body = { node: nodeId, reason, wait: false };
      if (holo.wolLease60) body.lease_mins = 30;
    } else if (act === "wol-lease") {
      path = "/api/power/lease";
      body = { node: nodeId, mins: 30, reason };
    } else if (act === "wol-unpin") {
      path = "/api/power/unpin";
      body = { node: nodeId, reason: "Operator released lease" };
    } else if (act === "wol-sleep") {
      path = "/api/power/sleep";
      body = { node: nodeId, reason };
    }
    const idemKey = makePowerIdemKey(act, nodeId);
    try {
      const res = await api(path, { method: "POST", body, headers: { "Idempotency-Key": idemKey } });
      if (res && res.ok) {
        const rcptId = res.data && res.data.receipt_id ? ` (${res.data.receipt_id})` : "";
        const msg = act === "wol-wake"
          ? `Wake-on-LAN sent to ${nodeId} (${reason})${rcptId}.`
          : act === "wol-lease"
            ? `Lease 30m active on ${nodeId}${rcptId}.`
            : act === "wol-unpin"
              ? `Lease unpinned on ${nodeId}${rcptId}.`
              : `Graceful sleep requested for ${nodeId}${rcptId}.`;
        holo.wolAlert = { tone: "ok", text: msg };
        showToast(msg);
        try { window.dispatchEvent(new CustomEvent("cavalier:power-updated", { detail: { node: nodeId } })); } catch {}
        try { window.dispatchEvent(new CustomEvent("cavalier:receipts-updated")); } catch {}
        if (act === "wol-wake") startWolTransitionPoll(nodeId);
      } else {
        const msg = res && res.status === 423
          ? "HALT active (423): power actions are blocked until HALT is released."
          : res && res.status === 403
            ? "Operator PIN session required (403) for power actions."
            : ((res && res.data && (res.data.message || res.data.error)) || "Power request failed.");
        holo.wolAlert = { tone: "error", text: msg };
        showToast(msg, true);
      }
    } catch {
      holo.wolAlert = { tone: "error", text: "Power request failed." };
      showToast("Power request failed.", true);
    } finally {
      holo.wolBusy = false;
      if (holo.on && holo.wing === "telemetry") renderWing();
    }
  }
  function nodeActionCardHtml(focusKey, fn, modelNode, pNode) {
    const title = (modelNode && modelNode.name) || (fn && (fn.name || fn.short)) || focusKey;
    const nodeState = String((pNode && pNode.state) || (modelNode && modelNode.state) || (fn && fn.state) || "unknown").toLowerCase();
    const sub = (modelNode && modelNode.statusText) || (fn && fn.statusText) || nodeState;
    const nodeId = String((pNode && pNode.id) || (modelNode && modelNode.powerNodeId) || String(focusKey).split(":")[0]).toLowerCase();
    const halted = Boolean(state.status && state.status.halted);
    const leaseTxt = pNode ? fmtWolSecs(pNode.lease_remaining_secs) : "";
    const expTxt = pNode ? fmtExpiryClock(pNode.lease_expires_at) : "";
    const idleTxt = pNode ? fmtWolSecs(pNode.idle_remaining_secs) : "";
    const pinned = Boolean(pNode && (pNode.pinned_awake || Number(pNode.lease_remaining_secs || 0) > 0));
    const canWake = Boolean(pNode && (pNode.can_wake || nodeState === "sleeping"));
    const canLease = Boolean(pNode && pNode.can_lease && nodeState !== "sleeping");
    const canUnpin = pinned;
    const canSleep = Boolean(pNode && pNode.can_sleep && nodeState !== "sleeping");
    const hasPowerControls = canWake || canLease || canUnpin || canSleep;
    const confirmingSleep = holo.confirmSleepNode === nodeId;
    const reasonPills = hasPowerControls ? `<div class="hcw-reason-pills" role="group" aria-label="Wake reason">
      ${WOL_REASONS.map((r) => `<button type="button" class="hcw-reason-pill mono${holo.wolReason === r ? " is-active" : ""}" data-holo-wol-reason="${esc(r)}">${esc(r)}</button>`).join("")}
    </div>` : "";
    const leaseToggle = canWake ? `<label class="hcw-lease-opt mono"><input type="checkbox" data-holo-wol-lease="1"${holo.wolLease60 ? " checked" : ""}><span>Attach 30m Lease on wake</span></label>` : "";
    const dis = halted || holo.wolBusy;
    return `<div class="hcw-focus hcw-node-card" data-node="${esc(focusKey)}" data-state="${esc(nodeState)}">
      <div class="hcw-node-card-top">
        <span class="hcw-eyebrow mono"><span class="hcw-focus-dot" aria-hidden="true"></span>Node Action Card</span>
        <div class="hcw-node-badges">
          ${nodeThermalPillHtml(pNode, modelNode, fn)}
          <span class="hcw-pill mono" data-status="${esc(nodeState.toUpperCase())}">${esc(nodeState.toUpperCase())}</span>
        </div>
      </div>
      <div class="hcw-focus-name">${esc(title)}</div>
      <div class="hcw-focus-sub mono">${esc(sub)}${pNode && pNode.observed_state ? ` · observed: ${esc(pNode.observed_state)}` : ""}${pNode && pNode.power_mode ? ` · mode: ${esc(pNode.power_mode)}` : ""}${pNode && pNode.sample_age_secs != null ? ` · ${esc(fmtAgeSecs(pNode.sample_age_secs))}` : ""}${leaseTxt ? ` · Lease ${esc(leaseTxt)}` : (pinned ? " · Pinned" : "")}${expTxt ? ` (until ${esc(expTxt)})` : ""}${idleTxt ? ` · Idle ${esc(idleTxt)}` : ""}</div>
      ${holo.wolAlert ? `<div class="hcw-wol-alert is-${esc(holo.wolAlert.tone)}" role="status">${esc(holo.wolAlert.text)}</div>` : ""}
      ${reasonPills}
      ${leaseToggle}
      ${confirmingSleep ? `<div class="fp-confirm-row mono" role="alert"><span>Confirm graceful sleep for ${esc(nodeId)}?</span><div class="fp-confirm-btns"><button type="button" class="hcw-btn is-primary" data-holo-act="wol-sleep" data-holo-node-id="${esc(nodeId)}" ${dis ? "disabled" : ""}>Confirm Sleep</button><button type="button" class="hcw-btn" data-holo-act="wol-sleep-cancel">Cancel</button></div></div>` : ""}
      <div class="hcw-node-actions">
        ${canWake ? `<button type="button" class="hcw-btn is-primary" data-holo-act="wol-wake" data-holo-node-id="${esc(nodeId)}" ${dis ? "disabled" : ""}>${holo.wolBusy ? "Waking..." : "Wake Rig (WoL)"}</button>` : ""}
        ${canLease ? `<button type="button" class="hcw-btn" data-holo-act="wol-lease" data-holo-node-id="${esc(nodeId)}" ${dis ? "disabled" : ""}>Lease 30m</button>` : ""}
        ${canUnpin ? `<button type="button" class="hcw-btn" data-holo-act="wol-unpin" data-holo-node-id="${esc(nodeId)}" ${dis ? "disabled" : ""}>Unpin</button>` : ""}
        ${canSleep && !confirmingSleep ? `<button type="button" class="hcw-btn" data-holo-act="wol-sleep" data-holo-node-id="${esc(nodeId)}" ${dis ? "disabled" : ""}>Sleep</button>` : ""}
        <button type="button" class="hcw-btn" data-holo-act="open-fleet">Open Fleet</button>
        <button type="button" class="hcw-btn" data-holo-act="clear-node">Close</button>
      </div>
    </div>`;
  }
  async function loadFleetReceipts(force = false) {
    if (!state.authenticated || holo.receiptsLoading || typeof api !== "function") return;
    const now = Date.now();
    if (!force && holo.receiptsFetchedAt && now - holo.receiptsFetchedAt < 20000) return;
    if (!force && holo.receiptsFailedAt && now - holo.receiptsFailedAt < 15000) return;
    holo.receiptsLoading = true;
    try {
      const res = await api("/api/fleet/receipts?limit=6");
      if (res && res.ok && res.data) {
        holo.receipts = Array.isArray(res.data.receipts) ? res.data.receipts : [];
        holo.receiptsFetchedAt = Date.now();
        holo.receiptsFailedAt = 0;
        if (holo.on && holo.wing === "telemetry") renderWing();
      } else {
        holo.receiptsFailedAt = Date.now();
      }
    } catch {
      holo.receiptsFailedAt = Date.now();
    } finally {
      holo.receiptsLoading = false;
    }
  }
  async function checkFleetReceipt(receiptId) {
    if (!receiptId || !state.authenticated || holo.receiptCheckingId || typeof api !== "function") return;
    holo.receiptCheckingId = receiptId;
    if (holo.on && holo.wing === "telemetry") renderWing();
    try {
      const res = await api(`/api/fleet/receipts/${encodeURIComponent(receiptId)}/check`, { method: "POST", body: {} });
      if (res && res.ok && res.data) {
        const updated = res.data.receipt || res.data;
        if (updated && updated.receipt_id) {
          const idx = holo.receipts.findIndex((r) => r.receipt_id === updated.receipt_id);
          if (idx >= 0) holo.receipts[idx] = updated;
          else holo.receipts.unshift(updated);
        }
        showToast(`Receipt ${receiptId}: ${String((updated && updated.status) || "checked").replace(/_/g, " ")}.`);
        try { window.dispatchEvent(new CustomEvent("cavalier:receipts-updated")); } catch {}
      } else {
        showToast((res && res.data && (res.data.message || res.data.error)) || "Receipt status lookup failed.", true);
      }
    } catch {
      showToast("Receipt status lookup failed.", true);
    } finally {
      holo.receiptCheckingId = "";
      if (holo.on && holo.wing === "telemetry") renderWing();
    }
  }
  function fleetReceiptsCardHtml() {
    if (!state.authenticated) return "";
    if (!holo.receiptsFetchedAt && !holo.receiptsLoading && !holo.receiptsFailedAt) loadFleetReceipts();
    if (!holo.receipts.length) return "";
    const rows = holo.receipts.slice(0, 3).map((r) => {
      const rid = String(r.receipt_id || "");
      const st = String(r.status || "outcome_unknown").toLowerCase();
      const lbl = st === "accepted" ? "Accepted" : st === "rejected" ? "Rejected" : "Outcome unknown";
      const code = r.http_status != null ? `HTTP ${r.http_status}` : "";
      const age = relAge && r.created_at ? relAge(r.created_at) : "";
      const checking = holo.receiptCheckingId === rid;
      return `<div class="hcw-rcpt" data-rcpt="${esc(st)}">
        <div class="hcw-rcpt-top">
          <span class="hcw-rcpt-cap mono">${esc(r.capability || "diffuser")}</span>
          <span class="hcw-rcpt-pill mono" data-rcpt="${esc(st)}">${esc(lbl)}${code ? ` · ${esc(code)}` : ""}</span>
        </div>
        ${r.reason_scrubbed ? `<div class="hcw-rcpt-reason">${esc(r.reason_scrubbed)}</div>` : ""}
        <div class="hcw-rcpt-foot mono">
          <span>${r.job_id ? esc(r.job_id) : esc(r.idempotency_key || rid)}${age ? ` · ${esc(age)}` : ""}</span>
          ${isPreviewableReceipt(r) ? `<button type="button" class="hcw-rcpt-check mono" data-holo-act="preview-artifact" data-holo-id="${esc(rid)}">Preview Artifact</button>` : ""}
          ${st === "outcome_unknown" ? `<button type="button" class="hcw-rcpt-check mono" data-holo-act="check-receipt" data-holo-id="${esc(rid)}" ${checking ? "disabled" : ""}>${checking ? "Checking..." : "Check Status"}</button>` : ""}
        </div>
      </div>`;
    }).join("");
    return `<div class="hcw-section-label">Fleet Job Receipts</div><div class="hcw-receipts">${rows}</div>`;
  }
  function telemetryWingHtml() {
    const topo = telemetryStore.get("fleetTopo");
    const cards = [];
    if (topo && topo.nodes) {
      (topo.order || []).forEach((k) => {
        const n = topo.nodes[k];
        if (!n || !n.onMap || n.kind !== "gpu") return;
        (n.gpus || []).forEach((c) => cards.push({ host: n.short, key: k, c }));
      });
    }
    const v = telemetryStore.get("fleetVitals");
    const h = v && v.host ? v.host : null;
    const rows = cards.map(({ host, key, c }) => {
      const util = num(c.util), t = num(c.tempC);
      const frac = num(c.frac);
      return `<button type="button" class="hcw-gpu${holo.focus && holo.focus === key ? " is-focused" : ""}" data-holo-node="${esc(key)}" title="${esc(host)}: lock the table reticle. Click to open Fleet.">
          <span class="hcw-gpu-name">${esc(host)} · ${esc(c.model || c.label || "GPU")}</span>
          <span class="hcw-gpu-bar" aria-hidden="true"><i style="width:${frac !== null ? Math.round(frac * 100) : 0}%"></i></span>
          <span class="hcw-gpu-vals mono">${c.usedGb != null && c.totalGb ? `${Number(c.usedGb).toFixed(1)}/${gb(Number(c.totalGb))} GB` : "--"} · ${util !== null ? `${Math.round(util)}%` : "--"} · ${t !== null ? `${Math.round(t)} C` : "--"}</span>
        </button>`;
    }).join("");
    const focusKey = holo.selectedNode || holo.focus;
    const baseKey = focusKey ? String(focusKey).split(":")[0] : "";
    const fn = baseKey && topo && topo.nodes ? topo.nodes[baseKey] : null;
    const modelNode = focusKey && holo.model && Array.isArray(holo.model.nodes)
      ? holo.model.nodes.find((x) => x.key === focusKey || x.parentKey === baseKey)
      : null;
    const powerData = telemetryStore.get("fleetPower");
    const powerNodes = powerData && Array.isArray(powerData.nodes) ? powerData.nodes : [];
    const pNode = (fn && fn.power) || (modelNode && modelNode.power) || powerNodes.find((p) => String(p.id || "").toLowerCase() === baseKey) || null;
    const focusHtml = focusKey ? nodeActionCardHtml(focusKey, fn, modelNode, pNode) : "";
    const tg = thermalGuardSpec(powerData, topo, v);
    const rd = holoReadinessSpec(powerData, v);
    const perGpuFree = rd.gpus.length
      ? `<div class="hcw-free-vram mono">${rd.gpus.map((g) => {
          const fm = num(g.vram_free_mb);
          const fTxt = fm !== null ? `${(fm / 1024).toFixed(1)} GiB free` : "free unknown";
          const gT = num(g.temp_c);
          const gAge = fmtAgeSecs(g.sample_age_secs != null ? g.sample_age_secs : rd.ageSecs);
          return `<span class="fp-gpu-vram-chip">${esc(g.name || "GPU")}: ${esc(fTxt)}${gT !== null ? ` · ${Math.round(gT)}C` : ""} · ${esc(gAge)}</span>`;
        }).join("")}</div>`
      : "";
    return `${focusHtml}<div class="hcw-tel-head"><span class="hcw-eyebrow">Live Telemetry</span><div class="hcw-tel-pills"><span class="readiness-pill is-${esc(rd.status)} mono" id="holo-readiness-pill">${esc(rd.text)}</span><span class="thermal-guard-pill is-${esc(tg.status)} mono" id="holo-thermal-guard">${esc(tg.text)}</span></div></div>
      ${perGpuFree}
      ${telemetryWavesHtml(true)}
      <div class="hcw-section-label">GPUs &amp; NPUs</div>
      <div class="hcw-gpus">${rows}${npuWingRows() || '<div class="hcw-empty">No live GPU card telemetry right now.</div>'}</div>
      ${h ? `<div class="hcw-nuc mono">NUC · CPU ${num(h.cpu_pct) !== null ? Math.round(h.cpu_pct) + "%" : "--"} · RAM ${num(h.ram_pct) !== null ? Math.round(h.ram_pct) + "%" : "--"} · ${num(h.temp_c) !== null ? Math.round(h.temp_c) + " C" : "-- C"}</div>` : ""}
      ${fleetReceiptsCardHtml()}
      <div class="hcw-actions"><button type="button" class="hcw-btn is-primary" data-holo-act="open-fleet">Fleet Inspector</button></div>`;
  }
  async function loadProjectsWing(force = false) {
    if (!state.authenticated) return;
    if (typeof api !== "function") return;
    if (holo.projectsLoading) return;
    if (!force && holo.projectsData && Date.now() - (holo.projectsFetchedAt || 0) < 20000) return;
    if (!force && holo.projectsFailedAt && Date.now() - holo.projectsFailedAt < 15000) return;
    holo.projectsLoading = true;
    let gotData = false;
    try {
      const [projRes, arenaRes] = await Promise.all([
        api("/api/projects/board").catch(() => (state.authenticated ? api("/api/focus").catch(() => null) : null)),
        api("/api/arena/summary").catch(() => ({ ok: false, data: null })),
      ]);
      if (projRes && projRes.ok && projRes.data) {
        holo.projectsData = projRes.data;
        holo.projectsFetchedAt = Date.now();
        holo.projectsFailedAt = 0;
        gotData = true;
      } else {
        holo.projectsFailedAt = Date.now();
      }
      if (arenaRes && arenaRes.ok && arenaRes.data) {
        holo.arenaData = arenaRes.data;
      }
    } catch {
      holo.projectsFailedAt = Date.now();
    } finally {
      holo.projectsLoading = false;
      if (state.authenticated && holo.on && holo.wing === "projects" && gotData) renderWing();
    }
  }
  function projectsWingHtml() {
    if (!state.authenticated) {
      return `<div class="hcw-eyebrow mono">Projects &amp; AGY Progress</div><div class="hcw-empty">Unlock Cavalier to load Streamline board and AGY reports.</div>`;
    }
    const d = holo.projectsData;
    const arena = holo.arenaData;
    if (!d) {
      if (!holo.projectsLoading && (!holo.projectsFailedAt || Date.now() - holo.projectsFailedAt > 15000)) loadProjectsWing();
      return `<div class="hcw-eyebrow mono">Projects &amp; AGY Progress</div><div class="hcw-empty">Loading Streamline board and AGY reports...</div>`;
    }
    const projects = Array.isArray(d.projects) ? d.projects : [];
    const reports = Array.isArray(d.agy_reports) ? d.agy_reports : [];
    const projCards = projects.slice(0, 8).map((p) => {
      const s = p.stages || {};
      const stages = ["D", "I", "T", "A", "L"].map((k) => `<span class="hcw-stage-pill mono">${k}:${Number(s[k] || 0)}</span>`).join("");
      return `<div class="hcw-proj-card">
        <div class="hcw-proj-top">
          <span class="hcw-proj-name">${esc(p.title || p.project_id)}</span>
          <span class="pill mono">${esc(p.priority || "P1")} · ${esc(p.lane || "active")}</span>
        </div>
        <div class="hcw-proj-stages">${stages}</div>
      </div>`;
    }).join("") || `<div class="hcw-empty">No active Streamline projects reported.</div>`;
    const reportCards = reports.slice(0, 5).map((r) => `<div class="hcw-proj-card">
      <div class="hcw-proj-top">
        <span class="hcw-proj-name">${esc(r.title || r.filename || "AGY Report")}</span>
        <span class="mono" style="font-size:10px;opacity:0.78">${esc(r.date || "")}</span>
      </div>
      <div style="font-size:12px;color:var(--ink-secondary);margin-top:4px;line-height:1.45">${esc(String(r.summary || "").slice(0, 220))}</div>
    </div>`).join("") || `<div class="hcw-empty">No recent AGY progress reports found.</div>`;
    const arenaHtml = arena ? `<div class="hcw-proj-card" style="margin-top:10px">
      <div class="hcw-proj-top">
        <span class="hcw-proj-name">Benchmark Arena</span>
        <span class="pill mono">${arena.online ? "ONLINE" : "OFFLINE"}</span>
      </div>
      <div class="hcw-proj-stages">
        <span class="hcw-stage-pill mono">Suites: ${(arena.suites || []).length}</span>
        <span class="hcw-stage-pill mono">Runs: ${(arena.recent_runs || []).length}</span>
      </div>
    </div>` : "";
    return `<div class="hcw-eyebrow mono" style="display:flex;justify-content:space-between;align-items:center">
        <span>Streamline Projects (${projects.length})</span>
        <button type="button" class="hcw-expand mono" data-holo-act="refresh-projects">Refresh</button>
      </div>
      ${projCards}
      <div class="hcw-eyebrow mono" style="margin-top:12px">AGY Progress Reports (${reports.length})</div>
      ${reportCards}
      ${arenaHtml}
      <div class="hcw-tiles" style="margin-top:10px">
        <button type="button" class="hcw-tile" data-holo-act="open-projects"><b>Open Full Projects Board</b><i>Lanes, AGY reports &amp; Arena</i></button>
      </div>`;
  }
  function syncAutoBadge(overview) {
    const k = (overview && overview.kpis) || {};
    const cnt = Number(k.open_dossiers || 0) + Number(k.staged_auto_replies || 0);
    const dockB = $("holo-dock-auto-badge");
    if (dockB) { dockB.textContent = String(cnt); dockB.hidden = cnt <= 0; }
    const railB = $("badge-automations");
    if (railB) { railB.textContent = String(cnt); railB.classList.toggle("hidden", cnt <= 0); }
  }
  async function loadAutomationsWing(force = false) {
    if (!state.authenticated || holo.autoLoading || typeof api !== "function") return;
    const now = Date.now();
    if (!force && holo.autoData && now - holo.autoFetchedAt < 20000) return;
    if (!force && holo.autoFailedAt && now - holo.autoFailedAt < 15000) return;
    holo.autoLoading = true;
    let gotData = false;
    try {
      const res = await api("/api/automations/overview");
      if (res && res.ok && res.data) {
        holo.autoData = res.data;
        holo.autoFetchedAt = Date.now();
        holo.autoFailedAt = 0;
        syncAutoBadge(res.data);
        gotData = true;
      } else {
        holo.autoFailedAt = Date.now();
      }
    } catch {
      holo.autoFailedAt = Date.now();
    } finally {
      holo.autoLoading = false;
      if (state.authenticated && holo.on && holo.wing === "dossiers" && gotData) renderWing();
    }
  }
  async function runDryPulseFromWing() {
    if (!state.authenticated || holo.autoPulsing || typeof api !== "function") return;
    if (state.status && state.status.halted) { showToast("HALT is active. Release HALT first.", true); return; }
    const ov = holo.autoData || {};
    const runbooks = Array.isArray(ov.runbooks) ? ov.runbooks : [];
    const target = runbooks.find((r) => Boolean(Number(r.enabled ?? r.active ?? 0)) || r.enabled === true) || runbooks[0];
    const rbId = target ? String(target.id || target.runbook_id || "") : "";
    if (!rbId) { showToast("No runbooks available for dry pulse.", true); return; }
    holo.autoPulsing = true;
    renderWing();
    try {
      const res = await api(`/api/automations/runbooks/${encodeURIComponent(rbId)}/pulse`, { method: "POST", body: { dry_run: true } });
      if (res && res.ok) {
        const out = String((res.data && res.data.outcome) || "OK");
        showToast(`Dry pulse (${rbId}): ${out}`);
        await loadAutomationsWing(true);
      } else {
        showToast((res && res.data && res.data.message) || "Dry pulse failed.", true);
      }
    } catch {
      showToast("Dry pulse failed.", true);
    } finally {
      holo.autoPulsing = false;
      if (holo.on && holo.wing === "dossiers") renderWing();
    }
  }
  function dossiersWingHtml() {
    if (!state.authenticated) {
      return `<div class="hcw-eyebrow mono">Dossiers &amp; Heartbeats</div><div class="hcw-empty">Unlock Cavalier to inspect living dossiers and quiet heartbeats.</div>`;
    }
    if (!getOps()) loadOps(false);
    const opsBlock = getOps() ? opsAttentionHtml(esc) : "";
    const ov = holo.autoData;
    if (!ov) {
      if (!holo.autoLoading && (!holo.autoFailedAt || Date.now() - holo.autoFailedAt > 15000)) loadAutomationsWing();
      return `${opsBlock}<div class="hcw-eyebrow mono">Dossiers &amp; Heartbeats</div><div class="hcw-empty">Loading living dossiers and heartbeat pulses...</div>`;
    }
    const k = ov.kpis || {};
    const cases = Array.isArray(ov.cases) ? ov.cases : [];
    const pulses = Array.isArray(ov.pulses) ? ov.pulses : [];
    const activeCases = cases.filter((c) => ["OPEN", "STAGED", "APPROVED_STAGED"].includes(String(c.status || "").toUpperCase()));
    const shownCases = (activeCases.length ? activeCases : cases).slice(0, 4);
    const halted = Boolean(ov.halt_active || (state.status && state.status.halted));
    const stats = `<div class="hcw-kpi-grid">
      <div class="hcw-kpi"><b class="mono">${Number(k.active_runbooks || 0)}</b><i>Runbooks</i></div>
      <div class="hcw-kpi"><b class="mono">${Number(k.open_dossiers || 0)}</b><i>Open</i></div>
      <div class="hcw-kpi"><b class="mono">${Number(k.staged_auto_replies || 0)}</b><i>Staged</i></div>
      <div class="hcw-kpi"><b class="mono">${Number(k.quiet_no_reply_filtered || 0)}</b><i>NO_REPLY</i></div>
    </div>`;
    const caseCards = shownCases.length ? shownCases.map((c) => {
      const cid = String(c.id || c.case_id || "");
      const st = String(c.status || "OPEN").toUpperCase();
      const target = c.repo ? `${c.repo}${c.number ? `#${c.number}` : ""}` : (c.target_url || c.target_kind || "Investigation");
      const verdict = String(c.verdict || "").replace(/_/g, " ");
      return `<button type="button" class="hcw-case-card" data-holo-act="open-case" data-holo-id="${esc(cid)}">
        <span class="hcw-case-top"><span class="hcw-case-id mono">${esc(cid)}</span><span class="hcw-pill mono" data-status="${esc(st)}">${esc(st)}</span></span>
        <span class="hcw-case-target">${esc(target)}</span>
        ${verdict ? `<span class="hcw-case-meta mono">${esc(verdict)}</span>` : ""}
      </button>`;
    }).join("") : `<div class="hcw-empty">No living dossiers yet. Paste a GitHub or X URL in Chat or run a dry pulse.</div>`;
    const pulseRows = pulses.slice(0, 3).map((p) => {
      const out = String(p.outcome || "NO_REPLY").toUpperCase();
      const age = relAge && (p.created_at || p.ran_at) ? relAge(p.created_at || p.ran_at) : "";
      return `<div class="hcw-pulse-row">
        <span class="hcw-pulse-name">${esc(p.runbook_name || p.runbook_id || "Heartbeat")}</span>
        <span class="hcw-pill mono" data-status="${esc(out)}">${esc(out)}</span>
        ${age ? `<span class="hcw-pulse-age mono">${esc(age)}</span>` : ""}
      </div>`;
    }).join("") || `<div class="hcw-empty">No heartbeat pulses recorded yet.</div>`;
    return `${opsBlock}<div class="hcw-eyebrow mono" style="display:flex;justify-content:space-between;align-items:center">
        <span>Living Dossiers (${cases.length})</span>
        <button type="button" class="hcw-expand mono" data-holo-act="refresh-dossiers">Refresh</button>
      </div>
      ${stats}
      <div class="hcw-case-list">${caseCards}</div>
      <div class="hcw-eyebrow mono" style="margin-top:6px">Recent Heartbeats</div>
      <div class="hcw-pulse-list">${pulseRows}</div>
      <div class="hcw-actions hcw-dossiers-actions">
        <button type="button" class="hcw-btn is-primary" data-holo-act="run-dry-pulse" ${halted || holo.autoPulsing ? "disabled" : ""}>${holo.autoPulsing ? "Pulsing..." : "Run Dry Pulse"}</button>
        <button type="button" class="hcw-btn" data-holo-act="open-automations">Open Automations</button>
      </div>`;
  }
  onOpsChange(() => { if (holo.on && holo.wing === "dossiers") renderWing(); });
  function clearHoloPreviewState() {
    holo.expandedPreviews.clear();
    holo.previewTexts.clear();
    holo.copiedPreviewId = "";
    holo.copiedPreviewStatus = "";
    if (holo.copiedTimer) { clearTimeout(holo.copiedTimer); holo.copiedTimer = 0; }
  }
  function mountHoloPreviewTools(wingBody) {
    if (!wingBody) return;
    wingBody.querySelectorAll("[data-holo-pv-body]").forEach((el) => {
      const pid = String(el.getAttribute("data-holo-pv-body") || "");
      const fullText = holo.previewTexts.get(pid);
      if (!fullText) return;
      el.textContent = fullText;
      el.classList.toggle("is-expanded", holo.expandedPreviews.has(pid));
    });
    wingBody.querySelectorAll("[data-holo-pv-tools]").forEach((toolsEl) => {
      toolsEl.replaceChildren();
      const pid = String(toolsEl.getAttribute("data-holo-pv-tools") || "");
      const fullText = holo.previewTexts.get(pid) || "";
      if (!fullText) { toolsEl.hidden = true; return; }
      toolsEl.hidden = false;
      const isCompact = toolsEl.classList.contains("is-compact");
      const isExpanded = holo.expandedPreviews.has(pid);
      const card = toolsEl.parentElement;
      const bodyEl = card ? card.querySelector("[data-holo-pv-body]") : null;
      const overflowed = Boolean(bodyEl && bodyEl.clientHeight > 0 && bodyEl.scrollHeight > bodyEl.clientHeight + 2);
      const lineCount = fullText.split("\n").length;
      const isTruncated = isExpanded || overflowed || fullText.length > (isCompact ? 105 : 220) || lineCount > (isCompact ? 2 : 5);
      if (isTruncated) {
        const expBtn = document.createElement("button");
        expBtn.type = "button";
        expBtn.className = "hcw-pv-tool-btn mono";
        expBtn.setAttribute("data-holo-pv-expand", pid);
        expBtn.setAttribute("aria-expanded", String(isExpanded));
        expBtn.textContent = isExpanded ? "Collapse" : "Expand";
        toolsEl.appendChild(expBtn);
      }
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "hcw-pv-tool-btn mono";
      copyBtn.setAttribute("data-holo-pv-copy", pid);
      copyBtn.setAttribute("aria-label", "Copy preview text");
      copyBtn.textContent = "Copy";
      toolsEl.appendChild(copyBtn);
      if (holo.copiedPreviewId === pid) {
        const pill = document.createElement("span");
        pill.className = "hcw-copy-pill mono" + (holo.copiedPreviewStatus === "failed" ? " is-err" : "");
        pill.setAttribute("role", "status");
        pill.setAttribute("aria-live", "polite");
        pill.textContent = holo.copiedPreviewStatus === "failed" ? "Copy failed" : "Copied";
        toolsEl.appendChild(pill);
      }
    });
  }
  async function copyHoloPreviewText(pid) {
    const fullText = holo.previewTexts.get(String(pid || "")) || "";
    if (!fullText) return;
    let copied = false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(fullText);
        copied = true;
      }
    } catch {
      copied = false;
    }
    if (!copied) {
      try {
        const ta = document.createElement("textarea");
        ta.value = fullText;
        ta.setAttribute("readonly", "");
        ta.className = "sr-only";
        document.body.appendChild(ta);
        ta.select();
        copied = Boolean(document.execCommand && document.execCommand("copy"));
        ta.remove();
      } catch {
        copied = false;
      }
    }
    holo.copiedPreviewId = String(pid || "");
    holo.copiedPreviewStatus = copied ? "copied" : "failed";
    if (holo.copiedTimer) clearTimeout(holo.copiedTimer);
    holo.copiedTimer = setTimeout(() => {
      holo.copiedTimer = 0;
      if (holo.copiedPreviewId === String(pid || "")) {
        holo.copiedPreviewId = "";
        holo.copiedPreviewStatus = "";
        mountHoloPreviewTools($("holo-wing-body"));
      }
    }, 2200);
    mountHoloPreviewTools($("holo-wing-body"));
  }
  function renderWing() {
    const body = $("holo-wing-body");
    if (!body || !holo.on) return;
    const scroll = body.scrollTop;
    holo.previewTexts.clear();
    body.innerHTML = holo.wing === "dossiers" ? dossiersWingHtml()
      : holo.wing === "projects" ? projectsWingHtml()
      : holo.wing === "studio" ? studioWingHtml()
      : holo.wing === "approvals" ? approvalsWingHtml()
      : telemetryWingHtml();
    mountHoloPreviewTools(body);
    body.scrollTop = scroll;
    renderMiniTelemetry();
  }
  function setWing(id) {
    if (!WING_TABS.some((t) => t.id === id)) return;
    holo.wingChosen = true;
    holo.wing = id;
    try { localStorage.setItem(WING_KEY, id); } catch {}
    renderWingTabs();
    renderWing();
    if (id === "projects") loadProjectsWing();
    else if (id === "dossiers") loadAutomationsWing();
  }
  /* Until the operator (or a directive) picks a tab, a live Studio draft opens that wing. */
  function applyImplicitWing() {
    if (holo.wingChosen) return false;
    const next = latestDraft() ? "studio" : "telemetry";
    if (next === holo.wing) return false;
    holo.wing = next;
    return true;
  }
  function expandWing() {
    if (holo.wing === "dossiers") switchPage("automations");
    else if (holo.wing === "projects") { switchPage("apps"); if (typeof openAppsTab === "function") openAppsTab("projects"); }
    else if (holo.wing === "studio") openSocialTab("studio");
    else if (holo.wing === "approvals") openSocialTab("scout");
    else switchPage("system");
  }

  /* ---------------- Dock + whisper + crest ---------------- */
  function renderWhisper() {
    const el = $("holo-whisper");
    if (!el) return;
    const st = state.status || null;
    const topo = telemetryStore.get("fleetTopo");
    let live = 0;
    if (topo && topo.nodes && topo.fresh) {
      Object.values(topo.nodes).forEach((n) => { if (n.onMap && ["idle", "busy"].includes(n.state)) live += 1; });
    }
    const nodModel = st && (st.nod_model || (st.nod && st.nod.configuration && st.nod.configuration.model));
    const model = nodModel ? String(nodModel).replace(/^[a-z]+\//i, "")
      : st && st.cartridge && st.cartridge.id ? String(st.cartridge.id).replace(/^diffuser\//, "") : "";
    const nod = st && st.subsystems ? st.subsystems.NOD || null : null;
    const lat = nod ? num(nod.latency_ms) : null;
    const halted = Boolean(st && st.halted);
    const age = state.statusFetchedAt ? Math.max(0, Math.round((Date.now() - state.statusFetchedAt) / 1000)) : null;
    const parts = [
      `<span class="hwh-i"><span class="hwh-dot${live ? " is-on" : ""}" aria-hidden="true"></span>${live} node${live === 1 ? "" : "s"} live</span>`,
      model ? `<span class="hwh-i" title="Active model">${esc(model)}</span>` : "",
      lat !== null ? `<span class="hwh-i" title="Nod link latency (live)">Nod ${Math.round(lat)} ms</span>` : "",
      halted ? `<span class="hwh-i is-halt">HALT engaged</span>` : `<span class="hwh-i is-gate" title="Nothing posts to X or GitHub without your explicit approval">Approval enforced</span>`,
      age !== null ? `<span class="hwh-i hwh-age">sync ${age}s</span>` : "",
    ].filter(Boolean);
    el.innerHTML = parts.join('<span class="hwh-sep" aria-hidden="true">·</span>');
    const hb = $("holo-dock-halt");
    if (hb) { hb.classList.toggle("is-active", halted); hb.setAttribute("aria-pressed", String(halted)); const l = hb.querySelector(".hd-label"); if (l) l.textContent = halted ? "Halted" : "Halt"; }
    // Approval count mirror on the Social trigger (read after the rail badge renders).
    setTimeout(() => {
      const src = $("approval-rail-badge");
      const dst = $("holo-dock-social-badge");
      if (!src || !dst) return;
      const on = !src.classList.contains("hidden") && src.textContent.trim() !== "0";
      dst.textContent = src.textContent;
      dst.hidden = !on;
    }, 0);
  }
  function renderCrest() {
    const word = $("rail-phase-word");
    const pill = $("rail-status-pill");
    const w = $("holo-crest-state");
    const crest = $("holo-wing-crest");
    if (w && word) w.textContent = word.textContent || "Connecting";
    if (crest && pill) crest.setAttribute("data-tone", pill.getAttribute("data-tone") || "idle");
  }
  function cycleTheme() {
    const ids = Object.keys(THEMES);
    const cur = getActiveTheme();
    const next = ids[(ids.indexOf(cur) + 1) % ids.length];
    setCockpitTheme(next, { toast: true });
    renderThemeBtn();
  }
  function renderThemeBtn() {
    const b = $("holo-dock-theme");
    if (!b) return;
    const t = THEMES[getActiveTheme()];
    b.title = `Theme: ${t ? t.label : ""}. Click for the next preset.`;
    b.setAttribute("data-theme-now", getActiveTheme());
  }

  function renderAll() {
    if (!holo.on) return;
    holo.model = buildModel();
    applyImplicitWing();
    renderTable();
    renderWingTabs();
    renderWing();
    renderWhisper();
    renderCrest();
    renderThemeBtn();
  }

  /* ---------------- Events ---------------- */
  function submitQuick(e) {
    if (e) e.preventDefault();
    const inp = $("holo-quick-input");
    if (!inp) return;
    const v = inp.value.trim();
    if (!v) return;
    if (v.startsWith("/")) {
      inp.value = "";
      openPalette();
      const ci = $("cmd-input");
      if (ci) { ci.value = v.slice(1).trim(); ci.dispatchEvent(new Event("input", { bubbles: true })); }
      return;
    }
    inp.value = "";
    if ((state.activePage || "chat") !== "chat") switchPage("chat");
    submitChatPrompt(v, v);
  }
  function bind() {
    const ret = $("holo-reticle");
    if (ret) ret.innerHTML = reticleSvg();
    const dock = $("holo-dock");
    if (dock) {
      dock.addEventListener("click", (e) => {
        const layBtn = e.target.closest("[data-holo-layout]");
        if (layBtn) {
          setHoloLayout(layBtn.getAttribute("data-holo-layout"), { toast: false });
          return;
        }
        const nav = e.target.closest("[data-holo-nav]");
        if (nav) { switchPage(nav.getAttribute("data-holo-nav")); return; }
        const b = e.target.closest("[data-holo-dock]");
        if (!b) return;
        const act = b.getAttribute("data-holo-dock");
        if (act === "projects") {
          setWing("projects");
          setHoloLayout("right");
          loadProjectsWing(true);
        }
        else if (act === "deck") deckOverview.open();
        else if (act === "brief") { if (typeof projectMorningBrief === "function") projectMorningBrief(); }
        else if (act === "halt") { const h = $("btn-halt"); if (h) h.click(); }
        else if (act === "lock") { const l = $("btn-lock"); if (l) l.click(); }
        else if (act === "theme") cycleTheme();
        else if (act === "keys") openShortcutHud();
        else if (act === "hud") toggleHudMode({ toast: true });
      });
    }
    const form = $("holo-quick-form");
    if (form) {
      form.addEventListener("submit", submitQuick);
      form.addEventListener("click", (e) => {
        const inp = $("holo-quick-input");
        if (!inp || inp.value.trim()) return;
        if (e.target && e.target.closest && e.target.closest("button")) return;
        e.preventDefault();
        openPalette();
      });
    }
    const qi = $("holo-quick-input");
    if (qi) {
      qi.addEventListener("keydown", (e) => {
        if (e.key === "/" && !qi.value) { e.preventDefault(); openPalette(); }
        else if (e.key === "Escape") { e.preventDefault(); qi.blur(); }
      });
    }
    const wing = $("holo-context-wing");
    if (wing) {
      wing.addEventListener("mouseover", (e) => {
        const row = e.target.closest(".hcw-gpu[data-holo-node]");
        if (!row || !wing.contains(row)) return;
        const rel = e.relatedTarget;
        if (rel && row.contains(rel)) return;
        const key = row.getAttribute("data-holo-node") || "";
        holo.hoverKey = key;
        setFocus(key);
      });
      wing.addEventListener("mouseout", (e) => {
        const row = e.target.closest(".hcw-gpu[data-holo-node]");
        if (!row || !wing.contains(row)) return;
        const rel = e.relatedTarget;
        if (rel && row.contains(rel)) return;
        const key = row.getAttribute("data-holo-node") || "";
        if (holo.hoverKey !== key) return;
        holo.hoverKey = "";
        if (directorOwnsFocus()) setFocus(holo.directorKey || "");
        else setFocus("");
      });
      wing.addEventListener("change", (e) => {
        if (e.target && e.target.matches("[data-holo-wol-lease]")) {
          holo.wolLease60 = Boolean(e.target.checked);
        }
      });
      wing.addEventListener("click", (e) => {
        const pvExp = e.target.closest("[data-holo-pv-expand]");
        if (pvExp) {
          e.stopPropagation();
          const pid = String(pvExp.getAttribute("data-holo-pv-expand") || "");
          if (pid) {
            if (holo.expandedPreviews.has(pid)) holo.expandedPreviews.delete(pid);
            else holo.expandedPreviews.add(pid);
            mountHoloPreviewTools($("holo-wing-body"));
          }
          return;
        }
        const pvCopy = e.target.closest("[data-holo-pv-copy]");
        if (pvCopy) {
          e.stopPropagation();
          const pid = String(pvCopy.getAttribute("data-holo-pv-copy") || "");
          if (pid) copyHoloPreviewText(pid);
          return;
        }
        const opsBtn = e.target.closest("[data-ops-act]");
        if (opsBtn) { handleOpsClick(opsBtn); return; }
        const reasonBtn = e.target.closest("[data-holo-wol-reason]");
        if (reasonBtn) {
          holo.wolReason = reasonBtn.getAttribute("data-holo-wol-reason") || "Interactive session";
          renderWing();
          return;
        }
        const gpu = e.target.closest(".hcw-gpu[data-holo-node]");
        if (gpu) {
          const gk = gpu.getAttribute("data-holo-node") || "";
          holo.selectedNode = gk;
          holo.wolAlert = null;
          setFocus(gk);
          renderWing();
          return;
        }
        const tab = e.target.closest("[data-holo-wing]");
        if (tab) { setWing(tab.getAttribute("data-holo-wing")); return; }
        if (e.target.closest("#holo-wing-expand-split")) {
          setHoloLayout(holo.layout === "right" ? "stage" : "right");
          return;
        }
        if (e.target.closest("#holo-wing-expand")) { expandWing(); return; }
        const a = e.target.closest("[data-holo-act]");
        if (!a) return;
        const act = a.getAttribute("data-holo-act");
        const id = a.getAttribute("data-holo-id");
        if (act === "new-post") { openSocialTab("studio"); const b = $("btn-social-new-post"); if (b && !b.disabled) b.click(); }
        else if (act === "open-studio") openSocialTab("studio");
        else if (act === "edit-draft") {
          const it = (state.socialItems || []).find((i) => i.id === id);
          if (it && parseThreadMeta) state.studioSelectedThread = parseThreadMeta(it).key;
          if (id) state.socialSelectedId = id;
          openSocialTab("studio");
        } else if (act === "scout-item") { if (id) state.socialSelectedId = id; openSocialTab("scout"); }
        else if (act === "open-rail" || act === "appr-rail") toggleApprovalRail();
        else if (act === "open-scout" || act === "appr-scout") openSocialTab("scout");
        else if (act === "appr-inbox") openSocialTab("inbox");
        else if (act === "appr-studio") openSocialTab("studio");
        else if (act === "appr-comms") switchPage("comms");
        else if (act === "wol-wake" || act === "wol-lease" || act === "wol-unpin" || act === "wol-sleep") {
          runHoloPowerAction(act, a.getAttribute("data-holo-node-id") || "");
        }
        else if (act === "wol-sleep-cancel") { holo.confirmSleepNode = ""; renderWing(); }
        else if (act === "attach-evidence") {
          const it = (state.socialItems || []).find((i) => i.id === id);
          if (it && parseThreadMeta) state.studioSelectedThread = parseThreadMeta(it).key;
          if (id) state.socialSelectedId = id;
          openSocialTab("studio");
          setTimeout(() => {
            const evBtn = document.querySelector("[data-node-evidence]") || $("btn-wb-evidence");
            if (evBtn) evBtn.click();
          }, 120);
        }
        else if (act === "clear-node") { holo.selectedNode = ""; holo.confirmSleepNode = ""; holo.wolAlert = null; setFocus(""); renderWing(); }
        else if (act === "check-receipt") checkFleetReceipt(id || "");
        else if (act === "preview-artifact") {
          const rc = holo.receipts.find((x) => String(x.receipt_id || "") === String(id || ""));
          if (rc) previewReceiptArtifact(rc);
        }
        else if (act === "open-fleet") switchPage("system");
        else if (act === "open-projects") { switchPage("apps"); if (typeof openAppsTab === "function") openAppsTab("projects"); }
        else if (act === "refresh-projects") { loadProjectsWing(true); }
        else if (act === "open-case") {
          switchPage("automations");
          try { window.dispatchEvent(new CustomEvent("cavalier:open-case", { detail: { caseId: id || "" } })); } catch {}
        }
        else if (act === "open-automations") switchPage("automations");
        else if (act === "run-dry-pulse") runDryPulseFromWing();
        else if (act === "refresh-dossiers") loadAutomationsWing(true);
        else if (act === "open-apps") switchPage("apps");
        else if (act === "open-runs") switchPage("dispatch");
        else if (act === "open-memory") switchPage("memory");
      });
      wing.addEventListener("keydown", (e) => {
        const tab = e.target.closest("[data-holo-wing]");
        if (!tab || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
        e.preventDefault();
        const i = WING_TABS.findIndex((t) => t.id === holo.wing);
        const next = WING_TABS[(i + (e.key === "ArrowRight" ? 1 : -1) + WING_TABS.length) % WING_TABS.length].id;
        setWing(next);
        const nb = wing.querySelector(`[data-holo-wing="${next}"]`);
        if (nb) nb.focus();
      });
    }
    const labels = $("holo-labels");
    if (labels) labels.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-holo-node]");
      if (!btn) return;
      const key = btn.getAttribute("data-holo-node") || "";
      if (!key) return;
      holo.selectedNode = key;
      holo.wolAlert = null;
      setFocus(key);
      setWing("telemetry");
    });
    const back = $("holo-return");
    if (back) back.addEventListener("click", () => switchPage("chat"));
    const hudRow = $("rail-hud-toggle");
    if (hudRow) hudRow.addEventListener("click", () => toggleHudMode({ toast: true }));

    subscribe("fleetTopo", onTopo);
    subscribe("fleetVitals", onVitals);
    subscribe("fleetPower", () => { if (holo.on && holo.wing === "telemetry") renderWing(); });
    const chatExpBtn = $("btn-holo-expand-chat");
    if (chatExpBtn) {
      chatExpBtn.addEventListener("click", () => {
        setHoloLayout(holo.layout === "chat" ? "stage" : "chat");
      });
    }
    window.addEventListener("keydown", (e) => {
      if (!holo.on || !e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === "1") { e.preventDefault(); setHoloLayout(holo.layout === "chat" ? "stage" : "chat"); }
      else if (e.key === "2") { e.preventDefault(); setHoloLayout(holo.layout === "right" ? "stage" : "right"); }
      else if (e.key === "0" || e.key.toLowerCase() === "h") { e.preventDefault(); setHoloLayout("stage"); }
    });
    subscribe("status", () => { if (holo.on) { renderWhisper(); renderCrest(); if (holo.wing === "apps" || holo.wing === "approvals" || holo.wing === "projects") renderWing(); } });
    subscribe("presence", () => { if (holo.on) renderCrest(); });
    subscribe("social", () => {
      if (!holo.on) return;
      const changed = applyImplicitWing();
      if (changed) renderWingTabs();
      if (changed || holo.wing === "studio" || holo.wing === "approvals") renderWing();
    });
    subscribe("nodState", () => { if (holo.on && holo.wing === "approvals") renderWing(); });
    window.addEventListener("cavalier:theme", () => { if (holo.core) holo.core.setTheme(); renderThemeBtn(); });
    window.addEventListener("cavalier:locked", () => clearHoloPreviewState());
    window.addEventListener("cavalier:receipts-updated", () => loadFleetReceipts(true));
    window.addEventListener("cavalier:automations-updated", (e) => {
      const ov = e && e.detail && e.detail.overview ? e.detail.overview : null;
      if (!ov) return;
      holo.autoData = ov;
      holo.autoFetchedAt = Date.now();
      syncAutoBadge(ov);
      if (holo.on && holo.wing === "dossiers") renderWing();
    });
    if (mq) {
      const onMq = () => applyHudMode();
      if (mq.addEventListener) mq.addEventListener("change", onMq); else if (mq.addListener) mq.addListener(onMq);
    }
    let rz = 0;
    window.addEventListener("resize", () => {
      if (rz) return;
      rz = requestAnimationFrame(() => { rz = 0; if (holo.on) renderTable(); });
    });
    // The sync age in the whisper refreshes every 5 seconds while the Stage is visible.
    setInterval(() => { if (state.authenticated && holo.on && !document.hidden) renderWhisper(); }, 5000);
    if (prefersReducedMotion()) document.documentElement.classList.add("holo-reduced");
    applyHudMode();
  }

  function directorOwnsFocus() {
    if (!document.documentElement.classList.contains("hud-directed")) return false;
    const rib = $("hud-ribbon");
    if (!rib || rib.hidden) return false;
    return rib.getAttribute("data-action") === "focus_node";
  }
  /* Hover and the HUD Director both drive the same reticle. Hover never writes directorKey. */
  function setFocus(key) {
    const next = key ? String(key) : "";
    const changed = holo.focus !== next;
    holo.focus = next;
    if (holo.core && holo.core.setFocus) holo.core.setFocus(holo.focus);
    if (holo.on && changed) renderTable();
    document.querySelectorAll("#holo-context-wing .hcw-gpu").forEach((el) => {
      el.classList.toggle("is-focused", el.getAttribute("data-holo-node") === holo.focus);
    });
  }

  return {
    bind, onPage, returnToStage, toggleHudMode, setHudMode, applyHudMode, holoActive, onSpatialChange,
    isOn: () => holo.on, hudPref: () => holo.pref,
    /* v41 REQ-31: HUD Director hooks (presentational only). */
    getWing: () => holo.wing,
    setWing,
    setLayout: (mode, opts) => setHoloLayout(mode, opts || {}),
    getLayout: () => holo.layout || "stage",
    focusNode(key) {
      const k = key ? String(key) : "";
      holo.directorKey = k;
      setFocus(k);
      if (holo.on && holo.wing === "telemetry") renderWing();
      const model = holo.model;
      return Boolean(k && model && model.nodes.some((n) => n.key === k));
    },
    onUnlock: () => {
      loadAutomationsWing();
      loadFleetReceipts();
      if (holo.on) { renderAll(); if (want3d()) startStage(); }
    },
  };
}
