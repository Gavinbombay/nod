/*
 * Cavalier Spatial Fleet (v24, REQ-13): interactive 3D homelab topology map, v2 (dynamic + linked pods).
 * Lazily imported by app.js only when the Fleet tab shows "3D Map" and Spatial Mode is on.
 *
 * Data honesty (F0): the only input is the "fleetTopo" snapshot app.js publishes to the
 * shared telemetry bridge (built from /api/status, /api/system and /api/fleet/jobs).
 * Offline, absent or stale nodes render dim slate and still. Data-packet trails only travel
 * a conduit while Diffuser reports a running or recent job on that worker (v38: brisk while a
 * job is running, a calm periodic pulse for jobs finished within ~2 h). The NUC
 * gyroscope rings only spin while the router is carrying live jobs.
 *
 * v1 upgrades over v0:
 *   - Crisp HTML glass pill labels inside #fleet-3d-labels, projected with vector.project()
 *     and run through a deterministic 2D collision-nudge pass every rendered frame so no two
 *     labels overlap from any orbit angle.
 *   - Octagonal NUC hub with dual counter-rotating champagne gyroscope rings and warm rim light.
 *   - Chamfered GPU cores with a segmented VRAM collar and a vertical telemetry aura scaled
 *     from real util_pct and vram_used / vram_total.
 *   - Double-beveled octahedron cloud beacons seated on a glowing orbital ring.
 *   - Multi-bead directional packet trails from NUC to busy workers.
 *
 * v2 (v24, REQ-13): scalable dynamic topology + Linked Multi-GPU pods.
 *   - Nodes are built from every Diffuser worker app.js publishes (topo.order), never from a
 *     fixed list. N local workers sit evenly on the inner orbit, cloud lanes on the outer
 *     dashed orbit (innerRadius + 2.2); radii and camera distance re-frame as rigs enroll.
 *   - A node is rebuilt (old meshes, materials and pod geometries disposed) whenever its
 *     shape changes, for example a card moving from Warp into Echo and back.
 *   - gpus.length >= 2: a Linked Multi-GPU Pod (k sub-cores sized by total_gb, each with its
 *     own 12-segment VRAM collar and util aura, a chamfered champagne-velvet P2P chassis ring
 *     with braided hairline, twin-beam P2P bridges and bidirectional sync beads). The chassis
 *     warms to gold and counter-rotates only while the cards are honestly co-computing.
 *   - Honest states: Draining (muted amber-rose), Standby with 0 GPUs (v24 to v29 only: ghost wireframe core; v30 removes 0-GPU hosts from the map
 *     and empty card slot), Offline (dim slate).
 *
 * Friendly names only: no hostnames, worker ids or addresses are drawn here.
 *
 * v27 (REQ-16): Fleet v2 visual polish.
 *   - The NUC hub breathes with real host load: pulse speed and warmth follow the cpu_pct /
 *     ram_pct that app.js folds into fleetTopo.nodes.nuc.host from /api/fleet/vitals.
 *   - Thermal rim: a subtle rose tint on a GPU core's halo (and per pod card) only when real
 *     telemetry says temp_c >= 75 or VRAM >= 90% (app.js decides, this file only draws).
 *   - Wheel / pinch zoom clamped to [ZOOM_MIN, ZOOM_MAX], captured only while the pointer is
 *     over the 3D canvas; at either clamp the wheel falls through to normal page scroll.
 *
 * v28 (REQ-17): theme presets recolor the orbital rings, guides, edges, gyroscopes, seats and
 * key / rim / under lights live via the window "cavalier:theme" event (palette on
 * window.__cavalierTheme). Status hues (emerald / amber / rose / slate) stay semantic.
 *
 * v30 (REQ-19): Fleet Topology v3 "Second Opinion".
 *   - Zero ghost nodes: only local hosts with >= 1 live GPU (active or draining) and active /
 *     draining cloud lanes are drawn (app.js sets node.onMap). A 0-GPU host such as Warp with
 *     its card lent to Echo is simply absent and glides back in the moment a GPU reports.
 *   - NUC tri-core hub: two micro-satellites orbit the octagonal core on a crown track, a
 *     teal-emerald Arc 140T facet (LAYA status) and a champagne-gold Intel NPU prism whose
 *     pulse follows the real accel0 clock and utilization from /api/fleet/vitals.
 *   - Curved conduits: every link is a quadratic Bezier tube. Local GPU conduits arc low
 *     (peak ~0.45); cloud lanes arch high overhead (peak ~1.75) from the NUC crown, so a cloud
 *     link can never read as passing through a local node. Cloud lanes are placed by
 *     bisecting the largest angular gaps between local nodes.
 *   - Orbital degree ticks, elevation drop-stems from floating cloud beacons to their floor
 *     shadow ring, a champagne dispatch pulse ring while a real Diffuser job is running or
 *     recent, and camera presets (Orbit, Top-Down, Focus Linked).
 *
 * v38 (Pass 21): Cinematic Auto-Tour + real-job conduit energy pulses.
 *   - setAutoTour(on): a slow orbital fly-through that glides the look target between the
 *     lit nodes actually on the map (NUC tri-core, linked pods, active local / cloud lanes;
 *     0-GPU standby hosts are never on the map). It ends the instant the operator drags,
 *     zooms, picks a camera preset or clicks a node, and never runs under
 *     prefers-reduced-motion (onTourEnd tells app.js so the toggle un-presses).
 *   - Conduit pulses follow node.pulse from app.js (real /api/fleet/jobs + worker state):
 *     "running" = brisk bidirectional champagne / emerald packets, "recent" = a calm
 *     periodic single pulse (job finished within ~2 h), "" = steady conduit, zero traffic.
 *     Pulses freeze (hidden) under prefers-reduced-motion.
 *
 * Guardrails: DPR cap (2 desktop, 1.5 mobile), RAF pauses when the Fleet tab is inactive,
 * the document is hidden or the stage is offscreen, the loop sleeps when nothing moves,
 * zero object allocations inside frame(), frame-time + battery governor, context-loss
 * fallback, and a full dispose().
 */
import * as THREE from "/vendor/three.module.js?v=103";

function themeHex(key, fallback) {
  const t = typeof window !== "undefined" ? window.__cavalierTheme : null;
  const v = t && t[key];
  return typeof v === "number" && v >= 0 && v <= 0xFFFFFF ? v : fallback;
}

const COL = {
  champagne: 0xDFB977,
  champagneSoft: 0xEBD09B,
  emerald: 0x4ADE80,
  amber: 0xF5B841,
  slate: 0x5B6472,
  velvet: 0x8F223D,
  ivory: 0xFFF5E8,
  graphite: 0x2A2128,
  rose: 0xD98C7A,      // Draining: muted amber-rose
  ghost: 0x8C96A6,     // Standby (0 GPU): cool translucent ghost
  gold: 0xF2C46D,      // Linked pod sync beads + co-compute chassis glow
};

const INNER_BASE = 3.2;            // inner (local) orbit radius for up to 4 local workers
const INNER_STEP = 0.45;           // gentle growth per local worker past 4
const CLOUD_GAP = 2.2;             // outer cloud orbit = inner + CLOUD_GAP
const BASE_OUTER = INNER_BASE + CLOUD_GAP;
const LOCAL_BASE = Math.PI * 0.5;
const CLOUD_BASE = Math.PI * 0.18;
const LABEL_DROP = { core: -1.75, gpu: -1.0, single: -1.0, pod: -1.45, cloud: -0.5 };
const POD_COLLAR_SEGMENTS = 12;
const POD_BEADS = 3;
const MAX_POD_CARDS = 4;
const CARD_BUSY_UTIL = 15;

const CLOUD_Y = 1.05;               // v30: cloud beacons float above their shadow ring
const CORE_CROWN_Y = 0.62;          // conduits leave the NUC from its crown
const LOCAL_PEAK = 0.45;            // low arc to local GPU hosts
const CLOUD_PEAK = 1.75;            // high overhead arch to cloud lanes
const CONDUIT_SEGS = 44;
const SAT_R = 1.04;                 // NUC satellite crown track radius
const SAT_Y = 0.9;
const ARC_TEAL = 0x34D3B4;
const PULSE_SECS = 2.6;             // dispatch ring period
const TOP_PITCH = 1.42;
const FOCUS_ZOOM = 0.5;
const FOCUS_PITCH = 0.62;

const STALE_MS = 90000;
const VITALS_STALE_MS = 45000;      // v36: matches app.js FLEET_VITALS_STALE_MS (three missed polls)
const DEFAULT_YAW = 0.42;
const DEFAULT_PITCH = 0.5;
const PITCH_MIN = 0.16;
const PITCH_MAX = 1.42;              // v30: drag reaches the Top-Down blueprint view
const ZOOM_MIN = 0.62;              // v27: closest wheel zoom (fraction of auto-framed distance)
const ZOOM_MAX = 1.45;              // v27: farthest wheel zoom
const SLOW_FRAME_MS = 95;
const SLOW_WINDOW_MS = 8000;
const BATTERY_FLOOR = 0.30;
const COLLAR_SEGMENTS = 16;
const TRAILS_PER_LINK = 3;
const BEADS_PER_TRAIL = 4;
const LABEL_GAP = 6;
// v38: cinematic Auto-Tour + conduit pulse tuning.
const TOUR_DWELL = 7.5;             // seconds framing each stop
const TOUR_YAW_SPEED = 0.085;       // rad/s slow orbital drift
const TOUR_PITCH = 0.46;
const TOUR_PITCH_SWAY = 0.1;
const TOUR_GLIDE_K = 0.9;           // soft damping for look target + zoom while touring
const TOUR_NODE_ZOOM = 0.74;
const TOUR_LOOK_BLEND = 0.62;       // how far the look target leans toward the framed node
const PULSE_RUN_SPEED = 0.62;       // brisk running-job packets (cycles/s)
const PULSE_RECENT_PERIOD = 5.5;    // calm recent-activity pulse period (s)
const PULSE_RECENT_TRAVEL = 1.9;    // seconds one recent pulse takes to cross the conduit

function glowTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(32, 32, 2, 32, 32, 32);
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.35, "rgba(255,255,255,0.45)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/* v33 REQ-22: lock-on reticle texture. Four chamfered corner brackets, a hairline ring and
 * cardinal ticks, drawn once in white so the sprite can be tinted from the theme palette. */
function reticleTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d");
  g.strokeStyle = "rgba(255,255,255,1)";
  g.lineCap = "round";
  g.lineJoin = "round";
  // Corner brackets with a 45-degree chamfer at each elbow.
  g.lineWidth = 7;
  const m = 30, L = 46, ch = 12, e = 256 - m;
  [[m, m, 1, 1], [e, m, -1, 1], [m, e, 1, -1], [e, e, -1, -1]].forEach(([x, y, sx, sy]) => {
    g.beginPath();
    g.moveTo(x + sx * L, y);
    g.lineTo(x + sx * ch, y);
    g.lineTo(x, y + sy * ch);
    g.lineTo(x, y + sy * L);
    g.stroke();
  });
  // Hairline ring with four gaps and cardinal ticks.
  g.lineWidth = 2.2;
  g.globalAlpha = 0.6;
  for (let q = 0; q < 4; q++) {
    const a0 = q * Math.PI / 2 + 0.22;
    g.beginPath();
    g.arc(128, 128, 76, a0, a0 + Math.PI / 2 - 0.44);
    g.stroke();
  }
  g.globalAlpha = 0.9;
  g.lineWidth = 3;
  [[128, 46, 128, 60], [128, 196, 128, 210], [46, 128, 60, 128], [196, 128, 210, 128]].forEach(([a, b, x, y]) => {
    g.beginPath(); g.moveTo(a, b); g.lineTo(x, y); g.stroke();
  });
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/* Chamfered square block: an extruded octagon with a 1-segment bevel (crisp chamfer). */
function chamferedCore(size, height, chamfer) {
  const s = size / 2;
  const c = chamfer;
  const shape = new THREE.Shape();
  shape.moveTo(-s + c, -s);
  shape.lineTo(s - c, -s);
  shape.lineTo(s, -s + c);
  shape.lineTo(s, s - c);
  shape.lineTo(s - c, s);
  shape.lineTo(-s + c, s);
  shape.lineTo(-s, s - c);
  shape.lineTo(-s, -s + c);
  shape.closePath();
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: height, bevelEnabled: true, bevelThickness: 0.05, bevelSize: 0.05, bevelSegments: 1, curveSegments: 1,
  });
  geo.rotateX(-Math.PI / 2);
  geo.center();
  geo.computeVertexNormals();
  return geo;
}

const AURA_VERT = /* glsl */`
varying float vH;
void main() {
  vH = uv.y;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}`;
const AURA_FRAG = /* glsl */`
uniform vec3 uColor;
uniform float uOpacity;
varying float vH;
void main() {
  float a = pow(1.0 - vH, 1.6) * uOpacity;
  gl_FragColor = vec4(uColor, a);
  #include <colorspace_fragment>
}`;

/**
 * start({ wrap, labels, telemetry, mobile, onSelect, onReady, onFallback })
 *   -> { dispose, setActive(bool), resetView(), setSelected(key), setCameraPreset(mode), setCategoryFilter(cat) }
 * Never throws: setup failures route to onFallback(reason).
 */
// v35: legend spotlight categories and the dimmed opacity for non-matching nodes.
const FLEET_CATEGORIES = ["idle", "busy", "linked", "drain", "hot"];
const SPOT_DIM = 0.22;

export function start(opts) {
  const wrap = opts.wrap;
  const bridge = opts.telemetry;
  const noop = () => {};
  const onSelect = typeof opts.onSelect === "function" ? opts.onSelect : noop;
  const onReady = typeof opts.onReady === "function" ? opts.onReady : noop;
  const onFallback = typeof opts.onFallback === "function" ? opts.onFallback : noop;
  const onTourEnd = typeof opts.onTourEnd === "function" ? opts.onTourEnd : noop;
  const reduceMq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  function reducedMotion() { return !!(reduceMq && reduceMq.matches); }

  let disposed = false;
  let fellBack = false;
  let renderer = null;
  let rafId = 0;
  let labelRoot = null;
  let ownLabelRoot = false;
  let tip = null;   // v36: hover HUD telemetry tooltip (built after the renderer is up)
  const cleanups = [];
  const disposables = [];
  function track(o) { disposables.push(o); return o; }

  function fallback(reason) {
    if (disposed || fellBack) return;
    fellBack = true;
    api.dispose();
    try { onFallback(reason); } catch (_) {}
  }

  const live = {
    active: true, visible: true,
    yaw: DEFAULT_YAW, pitch: DEFAULT_PITCH, yawT: DEFAULT_YAW, pitchT: DEFAULT_PITCH,
    dragging: false, dragId: -1, lastX: 0, lastY: 0, moved: 0,
    hover: "", selected: "", coreLive: false, coreBusy: false, stale: true,
    zoom: 1, zoomT: 1, nucLoad: null,
    labelsDirty: true,
    // v30: camera look target (damped) + Focus Linked follow key.
    lookX: 0, lookY: 0, lookZ: 0, lookXT: 0, lookYT: 0, lookZT: 0, focusKey: "",
    // v30: NUC accelerators + dispatch (from fleetTopo.nodes.nuc only).
    arcOn: false, npuOn: false, npuUtil: 0, npuClock: 0, npuAvail: false, dispatch: false, pulseT0: 0,
    // v35: legend category spotlight ("" = show all at full clarity).
    category: "",
    // v38: Auto-Tour state (tourKey "" = wide establishing shot of the whole fleet).
    tour: false, tourT: 0, tourIdx: 0, tourKey: "",
  };
  function wrapAngle(a) { return Math.atan2(Math.sin(a), Math.cos(a)); }
  // v38: lit nodes worth framing, in map order. Only nodes on the map exist in `list`.
  function tourStops() {
    const out = [""];
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      const s = n.st.state;
      if (s === "idle" || s === "busy") out.push(n.key);
    }
    return out;
  }
  function nextTourStop() {
    const stops = tourStops();
    live.tourIdx = (live.tourIdx + 1) % stops.length;
    live.tourKey = stops[live.tourIdx];
    live.tourT = 0;
  }
  function endTour(notify) {
    if (!live.tour) return;
    live.tour = false;
    live.tourKey = "";
    if (notify) { try { onTourEnd(); } catch (_) {} }
  }

  const api = {
    dispose() {
      if (disposed) return;
      disposed = true;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
      while (cleanups.length) { try { cleanups.pop()(); } catch (_) {} }
      disposables.forEach((d) => { try { d.dispose(); } catch (_) {} });
      disposables.length = 0;
      if (renderer) {
        try { renderer.dispose(); renderer.forceContextLoss(); } catch (_) {}
        const el = renderer.domElement;
        if (el && el.parentNode) el.parentNode.removeChild(el);
        renderer = null;
      }
      if (labelRoot) {
        if (ownLabelRoot && labelRoot.parentNode) labelRoot.parentNode.removeChild(labelRoot);
        else labelRoot.textContent = "";
      }
    },
    setActive(on) { live.active = !!on; if (live.active) { live.labelsDirty = true; wake(); } else { hideTip(); sleep(); } },
    resetView() { api.setCameraPreset("orbit"); },
    setCameraPreset(mode) {
      if (disposed) return;
      endTour(true);   // v38: any explicit camera preset ends the cinematic tour
      live.focusKey = "";
      live.lookXT = 0; live.lookYT = 0; live.lookZT = 0;
      if (mode === "top") {
        live.pitchT = TOP_PITCH;
        live.zoomT = 1.02;
      } else if (mode === "focus") {
        // Echo's Linked pod first, else the first lit local GPU, else the NUC hub.
        let target = null;
        for (let i = 0; i < list.length && !target; i++) if (list[i].mode === "pod") target = list[i];
        for (let i = 0; i < list.length && !target; i++) {
          const n = list[i];
          if (n.kind === "gpu" && (n.st.state === "idle" || n.st.state === "busy")) target = n;
        }
        for (let i = 0; i < list.length && !target; i++) if (list[i].kind === "gpu") target = list[i];
        if (target) {
          live.focusKey = target.key;
          live.yawT = live.yaw + wrapAngle(Math.atan2(target.tPos.x, target.tPos.z) - live.yaw);
          live.pitchT = FOCUS_PITCH;
          live.zoomT = FOCUS_ZOOM;
        } else {
          live.pitchT = DEFAULT_PITCH;
          live.zoomT = 0.7;
        }
      } else {
        live.yawT = live.yaw + wrapAngle(DEFAULT_YAW - live.yaw);
        live.pitchT = DEFAULT_PITCH;
        live.zoomT = 1;
      }
      live.labelsDirty = true;
      wake();
    },
    setSelected(key) { live.selected = key ? String(key) : ""; if (renderer) syncPillClasses(); wake(); },
    // v38: cinematic Auto-Tour. Returns the applied state (false under reduced motion).
    setAutoTour(on) {
      if (disposed) return false;
      if (!on || reducedMotion()) { endTour(false); wake(); return false; }
      if (live.tour) return true;
      live.tour = true;
      live.focusKey = "";
      live.tourIdx = 0;
      live.tourKey = "";
      live.tourT = 0;
      live.labelsDirty = true;
      wake();
      return true;
    },
    isAutoTour() { return live.tour; },
    // v35: spotlight one legend category (idle | busy | linked | drain | hot); "" clears.
    setCategoryFilter(cat) {
      const c = FLEET_CATEGORIES.indexOf(cat) >= 0 ? cat : "";
      live.category = c;
      if (renderer) syncPillClasses();
      wake();
    },
  };

  if (!wrap || !bridge) { fallback("no-host"); return api; }

  /* ---------- Renderer ---------- */
  const canvas = document.createElement("canvas");
  canvas.className = "fleet-topo-canvas";
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "3D fleet topology: NUC core hub with every enrolled local GPU host and cloud lane");
  try {
    renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
  } catch (_) { renderer = null; }
  if (!renderer || !renderer.getContext()) { fallback("webgl-unavailable"); return api; }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, opts.mobile ? 1.5 : 2));
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  wrap.insertBefore(canvas, wrap.firstChild);

  labelRoot = opts.labels || wrap.querySelector("#fleet-3d-labels");
  if (!labelRoot) {
    labelRoot = document.createElement("div");
    labelRoot.id = "fleet-3d-labels";
    labelRoot.className = "fleet-3d-labels";
    wrap.appendChild(labelRoot);
    ownLabelRoot = true;
  }
  labelRoot.textContent = "";

  /* ---------- v36: hover HUD target telemetry tooltip ----------
   * Desktop fine pointer only. Reads ONLY what is already in state: the fleetTopo node app.js
   * published (name, state, VRAM, util, NUC host + NPU) and, for Columbus, the budget ledger in
   * fleetVitals. Never blocks clicks (pointer-events: none) and hides on leave, drag or click. */
  const tipFine = !opts.mobile && typeof window.matchMedia === "function"
    ? window.matchMedia("(hover: hover) and (pointer: fine)") : null;
  tip = document.createElement("div");
  tip.className = "fleet-hover-tip";
  tip.setAttribute("aria-hidden", "true");
  tip.hidden = true;
  wrap.appendChild(tip);
  cleanups.push(() => { if (tip && tip.parentNode) tip.parentNode.removeChild(tip); tip = null; });
  const tipState = { key: "", muted: "", sig: "", w: 0, h: 0, x: -9999, y: -9999, fresh: false };
  const tipProj = new THREE.Vector3();

  const onLost = (e) => { e.preventDefault(); fallback("webgl-context-lost"); };
  canvas.addEventListener("webglcontextlost", onLost);
  cleanups.push(() => canvas.removeEventListener("webglcontextlost", onLost));

  /* ---------- Scene + lighting ---------- */
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 80);
  let camDist = 15;
  scene.add(new THREE.AmbientLight(0xffffff, 0.42));
  const key = new THREE.DirectionalLight(COL.champagneSoft, 2.1);
  key.position.set(-4, 8, 6);
  scene.add(key);
  const warmRim = new THREE.DirectionalLight(COL.champagne, 1.6);   // warm specular rim from behind
  warmRim.position.set(5, 3.5, -7);
  scene.add(warmRim);
  const under = new THREE.PointLight(COL.velvet, 14, 18, 1.6);
  under.position.set(0, -2.5, 0);
  scene.add(under);

  const glowTex = track(glowTexture());
  /* v33 REQ-22: one shared lock-on reticle sprite, parked hidden until a node is selected. */
  const reticleMat = track(new THREE.SpriteMaterial({
    map: track(reticleTexture()), color: COL.champagneSoft, transparent: true, opacity: 0,
    depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending,
  }));
  const reticle = new THREE.Sprite(reticleMat);
  reticle.visible = false;
  reticle.renderOrder = 10;
  scene.add(reticle);
  const lock = { node: null, k: 1, rot: 0, op: 0 };
  const C = {
    champagne: new THREE.Color(COL.champagne),
    soft: new THREE.Color(COL.champagneSoft),
    emerald: new THREE.Color(COL.emerald),
    amber: new THREE.Color(COL.amber),
    slate: new THREE.Color(COL.slate),
    ivory: new THREE.Color(COL.ivory),
    rose: new THREE.Color(COL.rose),
    ghost: new THREE.Color(COL.ghost),
    gold: new THREE.Color(COL.gold),
    velvet: new THREE.Color(COL.velvet),
  };
  // v28: seed the live theme before any material is built from C.
  C.champagne.setHex(themeHex("accent", COL.champagne));
  C.soft.setHex(themeHex("accentSoft", COL.champagneSoft));
  C.velvet.setHex(themeHex("aura", COL.velvet));
  key.color.copy(C.soft);
  warmRim.color.copy(C.champagne);
  under.color.copy(C.velvet);

  /* ---------- Orbit guides ---------- */
  function circlePoints(r) {
    const pts = [];
    for (let i = 0; i <= 160; i++) {
      const a = (i / 160) * Math.PI * 2;
      pts.push(new THREE.Vector3(Math.cos(a) * r, 0, Math.sin(a) * r));
    }
    return pts;
  }
  const innerGuide = new THREE.Line(
    track(new THREE.BufferGeometry().setFromPoints(circlePoints(1))),
    track(new THREE.LineBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.16 })),
  );
  scene.add(innerGuide);
  // Crisp glowing orbital ring the cloud beacons sit on.
  const orbitMat = track(new THREE.MeshBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.38, depthWrite: false }));
  const orbitRing = new THREE.Mesh(new THREE.TorusGeometry(BASE_OUTER, 0.014, 6, 220), orbitMat);
  orbitRing.rotation.x = Math.PI / 2;
  scene.add(orbitRing);
  const orbitGlowMat = track(new THREE.MeshBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.07, depthWrite: false, blending: THREE.AdditiveBlending }));
  const orbitGlow = new THREE.Mesh(new THREE.TorusGeometry(BASE_OUTER, 0.07, 6, 220), orbitGlowMat);
  orbitGlow.rotation.x = Math.PI / 2;
  scene.add(orbitGlow);
  innerGuide.scale.set(INNER_BASE, 1, INNER_BASE);
  // v30: holographic orbital degree ticks on the cloud ring (every 15 deg, long every 45 deg).
  const tickMat = track(new THREE.LineBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.3, depthWrite: false }));
  const ticks = new THREE.LineSegments(new THREE.BufferGeometry(), tickMat);
  scene.add(ticks);
  function buildTicks(r) {
    const pts = [];
    for (let d = 0; d < 360; d += 15) {
      const a = (d * Math.PI) / 180;
      const long = d % 45 === 0;
      const r0 = r + 0.1;
      const r1 = r + (long ? 0.42 : 0.24);
      pts.push(new THREE.Vector3(Math.cos(a) * r0, 0, Math.sin(a) * r0), new THREE.Vector3(Math.cos(a) * r1, 0, Math.sin(a) * r1));
    }
    const old = ticks.geometry;
    ticks.geometry = new THREE.BufferGeometry().setFromPoints(pts);
    old.dispose();
  }
  cleanups.push(() => { try { ticks.geometry.dispose(); } catch (_) {} });
  // Orbit geometries are rebuilt when the radius changes; dispose whichever is current.
  cleanups.push(() => { try { orbitRing.geometry.dispose(); orbitGlow.geometry.dispose(); } catch (_) {} });

  /* ---------- Shared geometries (built once, shared by every node) ---------- */
  const gPlinth = track(new THREE.CylinderGeometry(1.12, 1.2, 0.2, 8, 1));
  const gBody = track(new THREE.CylinderGeometry(0.74, 0.86, 0.82, 8, 1));
  const gCap = track(new THREE.CylinderGeometry(0.46, 0.6, 0.2, 8, 1));
  const gCoreEdges = track(new THREE.EdgesGeometry(gBody, 20));
  const gGyroA = track(new THREE.TorusGeometry(1.55, 0.011, 6, 160));
  const gGyroB = track(new THREE.TorusGeometry(1.34, 0.011, 6, 160));
  const gGpu = track(chamferedCore(0.72, 0.36, 0.16));
  const gGpuEdges = track(new THREE.EdgesGeometry(gGpu, 25));
  const segArc = (Math.PI * 2) / COLLAR_SEGMENTS;
  const gCollarSeg = track(new THREE.TorusGeometry(0.66, 0.035, 6, 10, segArc * 0.72));
  const podSegArc = (Math.PI * 2) / POD_COLLAR_SEGMENTS;
  const gPodCollarSeg = track(new THREE.TorusGeometry(0.62, 0.04, 6, 10, podSegArc * 0.74));
  const gAura = track(new THREE.CylinderGeometry(0.3, 0.42, 1, 28, 1, true));
  gAura.translate(0, 0.5, 0);
  const gPodBase = track(new THREE.CylinderGeometry(1, 1.06, 0.08, 8, 1));
  const gCloudOuter = track(new THREE.OctahedronGeometry(0.42, 0));
  const gCloudInner = track(new THREE.OctahedronGeometry(0.27, 0));
  const gCloudEdges = track(new THREE.EdgesGeometry(gCloudOuter));
  const gSeat = track(new THREE.TorusGeometry(0.52, 0.012, 6, 64));
  const gPick = track(new THREE.SphereGeometry(0.85, 12, 8));
  const gConduit = track(new THREE.CylinderGeometry(0.028, 0.028, 1, 8, 1, true));
  // v30 shared pieces: cloud drop-stem, NUC satellites, crown track and dispatch ring.
  const gStem = track(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 1, 0)]));
  const gSatArc = track(new THREE.IcosahedronGeometry(0.15, 0));
  const gSatNpu = track(new THREE.OctahedronGeometry(0.15, 0));
  gSatNpu.scale(0.8, 1.7, 0.8);
  const gSatTrack = track(new THREE.TorusGeometry(SAT_R, 0.006, 4, 128));
  const gPulse = track(new THREE.RingGeometry(0.95, 1.0, 96));
  gPulse.rotateX(-Math.PI / 2);
  const pickMat = track(new THREE.MeshBasicMaterial({ colorWrite: false, depthWrite: false, transparent: true, opacity: 0 }));
  const edgeMat = track(new THREE.LineBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.55 }));

  const corePos = new THREE.Vector3(0, 0, 0);
  const UP = new THREE.Vector3(0, 1, 0);
  const tmpV = new THREE.Vector3();
  const nodes = {};          // key -> node
  const list = [];           // ordered node list (rebuilt only when the node set changes)
  const pickables = [];
  const geom = { inner: INNER_BASE, outer: INNER_BASE + CLOUD_GAP, outerBuilt: 0 };

  /* ---------- Dynamic node construction ----------
   * Every node owns its own materials, sprites and pod geometries in n.res, so a node can be
   * removed (worker unenrolled, card moved to another rig) with zero leaks. */
  function nodeMat(n, metal, rough) {
    return n.own(new THREE.MeshStandardMaterial({
      color: COL.slate, emissive: COL.slate, emissiveIntensity: 0.15,
      metalness: metal, roughness: rough, flatShading: true, transparent: true, opacity: 0.55,
    }));
  }

  // v35: each node owns a clone of the edge material so the legend spotlight can dim it alone.
  function nodeEdgeMat(n) {
    if (!n.edgeMat) n.edgeMat = n.own(edgeMat.clone());
    return n.edgeMat;
  }

  function auraFor(n, parent, y) {
    const auraU = { uColor: { value: new THREE.Color(COL.champagne) }, uOpacity: { value: 0 } };
    const auraMat = n.own(new THREE.ShaderMaterial({
      uniforms: auraU, vertexShader: AURA_VERT, fragmentShader: AURA_FRAG,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
    }));
    const aura = new THREE.Mesh(gAura, auraMat);
    aura.position.y = y;
    aura.scale.y = 0.05;
    parent.add(aura);
    return { aura, auraU };
  }

  function buildCore(n) {
    const plinth = new THREE.Mesh(gPlinth, n.mat);
    plinth.position.y = -0.52;
    const core = new THREE.Mesh(gBody, n.mat);
    const cap = new THREE.Mesh(gCap, n.mat);
    cap.position.y = 0.51;
    const edges = new THREE.LineSegments(gCoreEdges, nodeEdgeMat(n));
    n.body.add(plinth, core, cap, edges);
    const gyroMat = n.own(new THREE.MeshStandardMaterial({
      color: C.champagne, emissive: C.champagne, emissiveIntensity: 0.45,
      metalness: 0.9, roughness: 0.22, transparent: true, opacity: 0.7,
    }));
    const gyroA = new THREE.Mesh(gGyroA, gyroMat);
    gyroA.rotation.x = Math.PI / 2 - 0.24;
    const gyroB = new THREE.Mesh(gGyroB, gyroMat);
    gyroB.rotation.x = Math.PI / 2 + 0.36;
    gyroB.rotation.y = 0.5;
    n.group.add(gyroA, gyroB);
    n.gyroA = gyroA; n.gyroB = gyroB; n.gyroMat = gyroMat;

    // v30 tri-core: crown track + Arc 140T facet + Intel NPU prism orbiting the hub.
    n.satTrackMat = n.own(new THREE.MeshBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.22, depthWrite: false }));
    const trackRing = new THREE.Mesh(gSatTrack, n.satTrackMat);
    trackRing.rotation.x = Math.PI / 2;
    trackRing.position.y = SAT_Y;
    n.group.add(trackRing);
    n.arcMat = n.own(new THREE.MeshStandardMaterial({
      color: ARC_TEAL, emissive: ARC_TEAL, emissiveIntensity: 0.2, metalness: 0.7, roughness: 0.25, flatShading: true, transparent: true, opacity: 0.5,
    }));
    n.npuMat = n.own(new THREE.MeshStandardMaterial({
      color: COL.gold, emissive: COL.gold, emissiveIntensity: 0.2, metalness: 0.85, roughness: 0.18, flatShading: true, transparent: true, opacity: 0.5,
    }));
    n.arcSat = new THREE.Mesh(gSatArc, n.arcMat);
    n.npuSat = new THREE.Mesh(gSatNpu, n.npuMat);
    const glowMat = (hex) => n.own(new THREE.SpriteMaterial({ map: glowTex, color: hex, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending }));
    n.arcGlow = new THREE.Sprite(glowMat(ARC_TEAL));
    n.npuGlow = new THREE.Sprite(glowMat(COL.gold));
    n.arcGlow.scale.set(0.7, 0.7, 1);
    n.npuGlow.scale.set(0.8, 0.8, 1);
    n.group.add(n.arcSat, n.npuSat, n.arcGlow, n.npuGlow);
    n.satAngle = 0.4;

    // Dispatch pulse ring on the floor plane (only while a real job is running or recent).
    n.dispatchMat = n.own(new THREE.MeshBasicMaterial({ color: C.champagne, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide }));
    n.dispatchRing = new THREE.Mesh(gPulse, n.dispatchMat);
    n.dispatchRing.position.y = -0.6;
    n.dispatchRing.visible = false;
    n.group.add(n.dispatchRing);
  }

  function buildSingle(n) {
    const core = new THREE.Mesh(gGpu, n.mat);
    const edges = new THREE.LineSegments(gGpuEdges, nodeEdgeMat(n));
    n.body.add(core, edges);
    // Segmented VRAM collar: lit segments == round(vram_used / vram_total * N).
    const collarLit = n.own(new THREE.MeshBasicMaterial({ color: COL.champagne, transparent: true, opacity: 0.95 }));
    const collarDim = n.own(new THREE.MeshBasicMaterial({ color: COL.ivory, transparent: true, opacity: 0.1, depthWrite: false }));
    const collar = [];
    for (let s = 0; s < COLLAR_SEGMENTS; s++) {
      const seg = new THREE.Mesh(gCollarSeg, collarDim);
      seg.rotation.x = Math.PI / 2;
      seg.rotation.z = -Math.PI / 2 + s * segArc + segArc * 0.14;
      n.group.add(seg);
      collar.push(seg);
    }
    n.collar = collar; n.collarLit = collarLit; n.collarDim = collarDim;
    const a = auraFor(n, n.group, 0.22);
    n.aura = a.aura; n.auraU = a.auraU;
  }

  /* Braided hairline: two phase-opposed strands weaving around a ring of radius r. */
  function braidStrand(r, phase, amp, twists) {
    const pts = [];
    const steps = 288;
    for (let i = 0; i <= steps; i++) {
      const a = (i / steps) * Math.PI * 2;
      const w = Math.sin(a * twists + phase);
      const rr = r + w * amp;
      pts.push(new THREE.Vector3(Math.cos(a) * rr, Math.cos(a * twists + phase) * amp, Math.sin(a) * rr));
    }
    return new THREE.BufferGeometry().setFromPoints(pts);
  }

  /* Linked Multi-GPU Pod: k sculpted sub-cores (sized by real total_gb), each with its own
   * 12-segment VRAM collar and util aura, seated in a chamfered champagne-velvet P2P chassis
   * ring with a braided hairline, and joined by twin-beam P2P bridges carrying sync beads. */
  function buildPod(n, spec) {
    const k = spec.cards.length;
    const podR = k === 2 ? 0.5 : k === 3 ? 0.6 : 0.7;
    const maxGb = spec.cards.reduce((m, c) => Math.max(m, c.totalGb || 0), 0) || 1;
    const chassisR = podR + 0.56;
    n.podR = podR;

    // Low status plinth carries the node tint (n.mat), so the shared colour logic applies.
    const base = new THREE.Mesh(gPodBase, n.mat);
    base.scale.set(chassisR * 0.94, 1, chassisR * 0.94);
    base.position.y = -0.3;
    n.body.add(base);

    // Chamfered chassis ring: 4 radial segments give a crisp diamond (chamfered) section.
    n.chassisMat = n.own(new THREE.MeshStandardMaterial({
      color: COL.champagne, emissive: COL.velvet, emissiveIntensity: 0.3,
      metalness: 0.86, roughness: 0.34, flatShading: true, transparent: true, opacity: 0.9,
    }));
    const chassis = new THREE.Mesh(n.own(new THREE.TorusGeometry(chassisR, 0.065, 4, 96)), n.chassisMat);
    chassis.rotation.x = Math.PI / 2;
    chassis.position.y = -0.16;
    n.group.add(chassis);
    n.chassis = chassis;
    n.braidMat = n.own(new THREE.LineBasicMaterial({ color: COL.champagneSoft, transparent: true, opacity: 0.5 }));
    const braid = new THREE.Group();
    braid.add(
      new THREE.Line(n.own(braidStrand(chassisR + 0.16, 0, 0.028, 22)), n.braidMat),
      new THREE.Line(n.own(braidStrand(chassisR + 0.16, Math.PI, 0.028, 22)), n.braidMat),
    );
    braid.position.y = -0.16;
    n.group.add(braid);
    n.braid = braid;

    n.cards = [];
    for (let i = 0; i < k; i++) {
      const a = k === 2 ? (i === 0 ? Math.PI : 0) : -Math.PI / 2 + (i / k) * Math.PI * 2;
      const sub = new THREE.Group();
      sub.position.set(Math.cos(a) * podR, 0, Math.sin(a) * podR);
      const gb = spec.cards[i].totalGb || maxGb;
      const sc = 0.66 * (0.8 + 0.2 * Math.sqrt(gb / maxGb));
      sub.scale.setScalar(sc);
      n.body.add(sub);
      const mat = nodeMat(n, 0.8, 0.3);
      const core = new THREE.Mesh(gGpu, mat);
      const edges = new THREE.LineSegments(gGpuEdges, nodeEdgeMat(n));
      sub.add(core, edges);
      const collarLit = n.own(new THREE.MeshBasicMaterial({ color: COL.champagne, transparent: true, opacity: 0.95 }));
      const collarDim = n.own(new THREE.MeshBasicMaterial({ color: COL.ivory, transparent: true, opacity: 0.1, depthWrite: false }));
      const collar = [];
      for (let s = 0; s < POD_COLLAR_SEGMENTS; s++) {
        const seg = new THREE.Mesh(gPodCollarSeg, collarDim);
        seg.rotation.x = Math.PI / 2;
        seg.rotation.z = -Math.PI / 2 + s * podSegArc + podSegArc * 0.13;
        sub.add(seg);
        collar.push(seg);
      }
      const au = auraFor(n, sub, 0.22);
      n.cards.push({
        sub, mat, collar, collarLit, collarDim, collarCur: 0, collarShown: -1, thermal: false,
        aura: au.aura, auraU: au.auraU, auraH: 0.05,
        tColor: new THREE.Color(COL.slate), tOpacity: 0.55,
        frac: null, util: null,
      });
    }

    // P2P bridges: one pair for 2 cards, a closed ring of neighbour pairs for 3 or 4.
    n.bridgeMat = n.own(new THREE.MeshBasicMaterial({ color: COL.champagne, transparent: true, opacity: 0.1, depthWrite: false, blending: THREE.AdditiveBlending }));
    n.beams = [];
    const pairs = k === 2 ? 1 : k;
    for (let p = 0; p < pairs; p++) {
      const A = n.cards[p].sub.position;
      const B = n.cards[(p + 1) % k].sub.position;
      const dir = new THREE.Vector3().subVectors(B, A);
      const len = dir.length();
      dir.normalize();
      const perp = new THREE.Vector3(-dir.z, 0, dir.x).multiplyScalar(0.075);
      for (let side = 0; side < 2; side++) {
        const sign = side === 0 ? 1 : -1;
        const from = new THREE.Vector3().copy(A).addScaledVector(perp, sign);
        const to = new THREE.Vector3().copy(B).addScaledVector(perp, sign);
        from.y = to.y = 0.04;
        const beam = new THREE.Mesh(gConduit, n.bridgeMat);
        beam.position.lerpVectors(from, to, 0.5);
        beam.scale.set(0.6, len, 0.6);
        beam.quaternion.setFromUnitVectors(UP, dir);
        n.body.add(beam);
        // Bidirectional sync: beam 0 carries A -> B, beam 1 carries B -> A.
        const beads = [];
        for (let b = 0; b < POD_BEADS; b++) {
          const s = new THREE.Sprite(n.own(new THREE.SpriteMaterial({
            map: glowTex, color: COL.gold, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending,
          })));
          s.visible = false;
          n.body.add(s);
          beads.push(s);
        }
        n.beams.push({ from: side === 0 ? from : to, to: side === 0 ? to : from, beads, off: p * 0.37 + side * 0.5 });
      }
    }
  }

  function buildCloud(n) {
    const outer = new THREE.Mesh(gCloudOuter, n.mat);
    const edges = new THREE.LineSegments(gCloudEdges, nodeEdgeMat(n));
    edges.scale.setScalar(1.06);
    const innerMat = n.own(new THREE.MeshBasicMaterial({ color: COL.slate, transparent: true, opacity: 0.35, blending: THREE.AdditiveBlending, depthWrite: false }));
    const inner = new THREE.Mesh(gCloudInner, innerMat);
    n.body.add(outer, edges, inner);
    n.body.position.y = CLOUD_Y;
    // v30 elevation drop-stem from the floating beacon to its floor shadow ring.
    n.stemMat = n.own(new THREE.LineBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.3, depthWrite: false }));
    const stem = new THREE.Line(gStem, n.stemMat);
    stem.scale.y = CLOUD_Y - 0.42;
    n.group.add(stem);
    const seatMat = n.own(new THREE.MeshBasicMaterial({ color: C.champagne, transparent: true, opacity: 0.35, depthWrite: false }));
    const seat = new THREE.Mesh(gSeat, seatMat);
    seat.rotation.x = Math.PI / 2;
    n.group.add(seat);
    n.inner = inner; n.innerMat = innerMat; n.seat = seat; n.seatMat = seatMat;
  }

  function makeNode(spec, idx) {
    const group = new THREE.Group();
    const world = new THREE.Group();   // conduit + packet beads live in world space
    const body = new THREE.Group();    // scaled on hover/select
    group.add(body);
    scene.add(group);
    scene.add(world);
    const res = [];
    const n = {
      key: spec.key, kind: spec.kind, mode: spec.mode, sig: spec.sig, group, world, body,
      pos: group.position, tPos: new THREE.Vector3(), placed: false, phase: idx * 1.37 + spec.key.length * 0.53,
      res, own(o) { res.push(o); return o; },
      mat: null,
      st: { state: "absent", vramFrac: null, util: null, flow: false, pulse: "", name: "", micro: "", badge: "", co: false, thermal: false },
      tColor: new THREE.Color(COL.slate), tOpacity: 0.55, tGlow: 0, pulse: false,
      halo: null, pick: null,
      gyroA: null, gyroB: null, gyroMat: null,
      collar: null, collarLit: null, collarDim: null, collarCur: 0, collarShown: -1,
      aura: null, auraU: null, auraH: 0.05,
      satTrackMat: null, arcMat: null, npuMat: null, arcSat: null, npuSat: null, arcGlow: null, npuGlow: null, satAngle: 0,
      dispatchMat: null, dispatchRing: null, stemMat: null,
      linkLen: 0, linkY0: 0, linkY2: 0, linkCY: 0,
      cards: null, beams: null, chassis: null, chassisMat: null, braid: null, braidMat: null, bridgeMat: null, podR: 0, coAmt: 0,
      inner: null, innerMat: null, seat: null, seatMat: null,
      link: null, linkMat: null, tLink: null, tLinkOpacity: 0.1, beads: null,
      pill: null, pillName: null, pillStat: null, pillBadge: null, pillText: "", pillW: 0, pillH: 0,
      edgeMat: null, spot: 1, dimmed: false,
      sx: 0, sy: 0, lx: -9999, ly: -9999, drop: LABEL_DROP[spec.mode] || LABEL_DROP[spec.kind] || -1,
      parentKey: spec.parentKey || "", gpuIndex: typeof spec.gpuIndex === "number" ? spec.gpuIndex : -1,
    };
    const isCloud = spec.kind === "cloud";
    n.mat = nodeMat(n, isCloud ? 0.55 : 0.78, spec.kind === "gpu" ? 0.32 : 0.26);
    if (spec.kind === "core") buildCore(n);
    else if (isCloud) buildCloud(n);
    else if (spec.mode === "pod") buildPod(n, spec);
    else buildSingle(n);

    const halo = new THREE.Sprite(n.own(new THREE.SpriteMaterial({
      map: glowTex, color: COL.slate, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending,
    })));
    const haloScale = spec.kind === "core" ? 3.8 : spec.mode === "pod" ? 3.1 : 2.0;
    halo.scale.set(haloScale, haloScale, 1);
    if (isCloud) halo.position.y = CLOUD_Y;
    group.add(halo);
    n.halo = halo;

    const pick = new THREE.Mesh(gPick, pickMat);
    pick.userData.nodeKey = spec.key;
    if (spec.kind === "core") pick.scale.setScalar(1.4);
    if (spec.mode === "pod") pick.scale.setScalar(1.45);
    if (isCloud) pick.position.y = CLOUD_Y - 0.1;
    group.add(pick);
    pickables.push(pick);
    n.pick = pick;

    if (spec.kind !== "core") {
      n.linkMat = n.own(new THREE.MeshBasicMaterial({ color: COL.slate, transparent: true, opacity: 0.12, depthWrite: false, blending: THREE.AdditiveBlending }));
      // v30: curved Bezier conduit, geometry owned per node (rebuilt only when its length changes).
      n.linkY0 = isCloud ? CORE_CROWN_Y : 0.12;
      n.linkY2 = isCloud ? CLOUD_Y - 0.3 : 0.0;
      n.linkCY = 2 * (isCloud ? CLOUD_PEAK : LOCAL_PEAK) - 0.5 * (n.linkY0 + n.linkY2);
      n.link = new THREE.Mesh(new THREE.BufferGeometry(), n.linkMat);
      world.add(n.link);
      n.tLink = new THREE.Color(COL.slate);
      n.beads = [];
      for (let tr = 0; tr < TRAILS_PER_LINK; tr++) {
        for (let b = 0; b < BEADS_PER_TRAIL; b++) {
          const s = new THREE.Sprite(n.own(new THREE.SpriteMaterial({
            map: glowTex, color: COL.amber, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending,
          })));
          const sc = 0.42 * (1 - b * 0.2);
          s.scale.set(sc, sc, 1);
          s.visible = false;
          s.userData.trail = tr;
          s.userData.bead = b;
          world.add(s);
          n.beads.push(s);
        }
      }
    }

    // HTML glass pill label (button: keyboard + click selects the node).
    const pill = document.createElement("button");
    pill.type = "button";
    pill.className = "fleet-pill";
    pill.setAttribute("data-node", spec.key);
    pill.setAttribute("data-kind", spec.kind);
    pill.setAttribute("data-mode", spec.mode);
    const nm = document.createElement("span");
    nm.className = "fp-name";
    const sep = document.createElement("span");
    sep.className = "fp-sep";
    sep.setAttribute("aria-hidden", "true");
    sep.textContent = "·";
    const stat = document.createElement("span");
    stat.className = "fp-stat mono";
    const badge = document.createElement("span");
    badge.className = "fp-badge mono";
    badge.hidden = true;
    pill.append(nm, sep, stat, badge);
    labelRoot.appendChild(pill);
    n.pill = pill; n.pillName = nm; n.pillStat = stat; n.pillBadge = badge;
    return n;
  }

  function removeNode(n) {
    scene.remove(n.group);
    scene.remove(n.world);
    const pi = pickables.indexOf(n.pick);
    if (pi >= 0) pickables.splice(pi, 1);
    if (n.pill && n.pill.parentNode) n.pill.parentNode.removeChild(n.pill);
    for (let i = 0; i < n.res.length; i++) { try { n.res[i].dispose(); } catch (_) {} }
    n.res.length = 0;
    if (n.link) { try { n.link.geometry.dispose(); } catch (_) {} }
    delete nodes[n.key];
  }
  cleanups.push(() => { for (let i = list.length - 1; i >= 0; i--) removeNode(list[i]); list.length = 0; });

  /* ---------- Dynamic orbit layout ----------
   * N local workers sit evenly on the inner orbit (angle = base + i * 2PI / N); the inner radius
   * grows gently past 4 nodes (and enough to keep linked pods from touching), the cloud orbit
   * stays innerRadius + CLOUD_GAP, and the camera distance re-frames to fit. */
  function relayout() {
    const locals = [];
    const clouds = [];
    let anyPod = false;
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      if (n.kind === "gpu") { locals.push(n); if (n.mode === "pod") anyPod = true; } else if (n.kind === "cloud") clouds.push(n);
    }
    const N = locals.length;
    const M = clouds.length;
    let inner = INNER_BASE + Math.max(0, N - 4) * INNER_STEP;
    if (N > 1) inner = Math.max(inner, (anyPod ? 3.1 : 2.6) / (2 * Math.sin(Math.PI / N)));
    const outer = inner + CLOUD_GAP;
    geom.inner = inner;
    geom.outer = outer;
    for (let i = 0; i < N; i++) {
      const a = LOCAL_BASE + i * ((Math.PI * 2) / N);
      locals[i].tPos.set(Math.cos(a) * inner, 0, Math.sin(a) * inner);
    }
    // v30: cloud lanes bisect the largest angular gaps between local nodes, so no cloud
    // beacon ever sits directly behind a local host along the same bearing.
    const TAU = Math.PI * 2;
    const cloudAngles = [];
    if (!N) {
      for (let j = 0; j < M; j++) cloudAngles.push(CLOUD_BASE + j * (TAU / Math.max(1, M)));
    } else {
      const gaps = [];
      for (let i = 0; i < N; i++) gaps.push({ start: LOCAL_BASE + i * (TAU / N), size: TAU / N });
      for (let j = 0; j < M; j++) {
        let best = 0;
        for (let g = 1; g < gaps.length; g++) if (gaps[g].size > gaps[best].size + 1e-6) best = g;
        const gp = gaps[best];
        const half = gp.size / 2;
        cloudAngles.push(gp.start + half);
        gaps.splice(best, 1, { start: gp.start, size: half }, { start: gp.start + half, size: half });
      }
    }
    for (let j = 0; j < M; j++) {
      const a = cloudAngles[j];
      clouds[j].tPos.set(Math.cos(a) * outer, 0, Math.sin(a) * outer);
    }
    for (let i = 0; i < list.length; i++) ensureLinkGeo(list[i], list[i].tPos.length());
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      if (!n.placed) { n.pos.copy(n.tPos); n.placed = true; placeLink(n); }
    }
    innerGuide.scale.set(inner, 1, inner);
    if (Math.abs(geom.outerBuilt - outer) > 1e-3) {
      const oldA = orbitRing.geometry;
      const oldB = orbitGlow.geometry;
      orbitRing.geometry = new THREE.TorusGeometry(outer, 0.014, 6, 220);
      orbitGlow.geometry = new THREE.TorusGeometry(outer, 0.07, 6, 220);
      oldA.dispose();
      oldB.dispose();
      buildTicks(outer);
      geom.outerBuilt = outer;
    }
    resize();
  }

  /* Bezier conduit in a canonical frame: NUC at the origin, the node at (L, y2, 0). Rebuilt
   * only when the settled orbit length changes (relayout), never per frame. */
  function ensureLinkGeo(n, L) {
    if (!n.link || L < 1e-3 || Math.abs(L - n.linkLen) < 0.05) return;
    const curve = new THREE.QuadraticBezierCurve3(
      new THREE.Vector3(0, n.linkY0, 0),
      new THREE.Vector3(L / 2, n.linkCY, 0),
      new THREE.Vector3(L, n.linkY2, 0),
    );
    const old = n.link.geometry;
    n.link.geometry = new THREE.TubeGeometry(curve, CONDUIT_SEGS, n.kind === "cloud" ? 0.022 : 0.028, 6, false);
    old.dispose();
    n.linkLen = L;
  }

  /* Orient the conduit toward the node's current bearing; scale x while it glides. */
  function placeLink(n) {
    if (!n.link) return;
    const len = Math.hypot(n.pos.x, n.pos.z);
    if (len < 1e-4) return;
    if (!n.linkLen) ensureLinkGeo(n, len);
    n.link.rotation.y = Math.atan2(-n.pos.z, n.pos.x);
    n.link.scale.x = len / n.linkLen;
  }

  /* Reconcile the scene with the published node set: drop removed or re-shaped nodes (for
   * example Echo going from 2 cards back to 1), create new ones, keep everything else. */
  function syncNodes(specs) {
    let changed = false;
    const wanted = {};
    for (let i = 0; i < specs.length; i++) wanted[specs[i].key] = specs[i];
    for (let i = list.length - 1; i >= 0; i--) {
      const n = list[i];
      const sp = wanted[n.key];
      if (!sp || sp.sig !== n.sig) {
        const keepPos = sp ? n.pos.clone() : null;
        removeNode(n);
        list.splice(i, 1);
        if (keepPos) wanted[n.key].keepPos = keepPos;
        changed = true;
      }
    }
    const next = [];
    for (let i = 0; i < specs.length; i++) {
      const sp = specs[i];
      let n = nodes[sp.key];
      if (!n) {
        n = makeNode(sp, i);
        if (sp.keepPos) { n.pos.copy(sp.keepPos); n.placed = true; placeLink(n); }
        nodes[sp.key] = n;
        changed = true;
      }
      next.push(n);
    }
    for (let i = 0; i < next.length; i++) if (list[i] !== next[i]) { changed = true; break; }
    if (!changed) return;
    list.length = 0;
    for (let i = 0; i < next.length; i++) list.push(next[i]);
    if (live.hover && !nodes[live.hover]) live.hover = "";
    order.length = list.length;
    placedArr.length = list.length;
    live.labelsDirty = true;
    relayout();
    syncPillClasses();
  }

  /* ---------- Pill labels ---------- */
  function syncPillClasses() {
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      n.pill.classList.toggle("is-selected", live.selected === n.key);
      n.pill.classList.toggle("is-hover", live.hover === n.key);
      n.dimmed = !!live.category && !nodeMatchesCategory(n, live.category);
      n.pill.classList.toggle("is-dimmed", n.dimmed);
    }
  }

  /* v35: legend category membership, derived only from the live node state readTopo() set. */
  function nodeMatchesCategory(n, cat) {
    const s = n.st.state;
    if (cat === "idle") return s === "idle";
    if (cat === "busy") return s === "busy";
    if (cat === "drain") return s === "draining";
    if (cat === "linked") return n.mode === "pod" || !!n.st.co;
    if (cat === "hot") {
      if (n.st.thermal) return true;
      if (n.st.vramFrac !== null && n.st.vramFrac >= 0.9) return true;
      if (n.cards) for (let c = 0; c < n.cards.length; c++) if (n.cards[c].thermal) return true;
      return false;
    }
    return true;
  }

  /* v35: render-time spotlight. Every material a node owns is scaled by its damped spot factor
   * just for this draw, then restored, so the per-frame opacity logic above never compounds. */
  const spotStash = [];
  function applySpotlight() {
    spotStash.length = 0;
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      const k = n.spot;
      if (k > 0.999) continue;
      const res = n.res;
      for (let r = 0; r < res.length; r++) {
        const m = res[r];
        if (!m || !m.isMaterial) continue;
        if (m.isShaderMaterial) {
          const u = m.uniforms && m.uniforms.uOpacity;
          if (u) { spotStash.push(u, u.value); u.value *= k; }
        } else {
          spotStash.push(m, m.opacity);
          m.opacity *= k;
        }
      }
    }
  }
  function restoreSpotlight() {
    for (let i = 0; i < spotStash.length; i += 2) {
      const o = spotStash[i];
      if (o.isMaterial) o.opacity = spotStash[i + 1];
      else o.value = spotStash[i + 1];
    }
    spotStash.length = 0;
  }

  function updatePill(n) {
    const name = n.st.name || n.key;
    const micro = n.st.micro || "";
    const badge = n.st.badge || "";
    const text = `${name}|${micro}|${badge}|${n.st.state}|${n.st.co ? 1 : 0}`;
    if (text === n.pillText) return;
    n.pillText = text;
    n.pillName.textContent = name;
    n.pillStat.textContent = micro;
    n.pillBadge.textContent = badge;
    n.pillBadge.hidden = !badge;
    n.pill.setAttribute("data-state", n.st.state);
    n.pill.classList.toggle("is-cocompute", !!n.st.co);
    n.pill.setAttribute("aria-label", [name, micro, badge].filter(Boolean).join(", "));
    live.labelsDirty = true;   // re-measure on next layout
  }

  function measurePills() {
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      n.pillW = n.pill.offsetWidth || 120;
      n.pillH = n.pill.offsetHeight || 22;
    }
    live.labelsDirty = false;
  }

  const onPillClick = (e) => {
    const btn = e.target && e.target.closest ? e.target.closest(".fleet-pill") : null;
    if (!btn) return;
    const k = btn.getAttribute("data-node");
    if (!nodes[k]) return;
    endTour(true);   // v38: clicking a node takes the camera back from the tour
    live.selected = k;
    tipState.muted = k;   // v36: click dismisses the HUD tooltip until the pointer moves on
    hideTip();
    syncPillClasses();
    const targetKey = (nodes[k] && nodes[k].parentKey) || k;
    try { onSelect(targetKey); } catch (_) {}
    wake();
  };
  const onPillOver = (e) => {
    const btn = e.target && e.target.closest ? e.target.closest(".fleet-pill") : null;
    setHover(btn ? btn.getAttribute("data-node") || "" : "");
  };
  const onPillOut = () => { if (!live.dragging) setHover(""); };
  labelRoot.addEventListener("click", onPillClick);
  labelRoot.addEventListener("pointerover", onPillOver);
  labelRoot.addEventListener("pointerleave", onPillOut);
  cleanups.push(() => {
    labelRoot.removeEventListener("click", onPillClick);
    labelRoot.removeEventListener("pointerover", onPillOver);
    labelRoot.removeEventListener("pointerleave", onPillOut);
  });

  /* Deterministic 2D collision nudge: order array (resized only when the node set changes),
   * insertion sort by projected y (ties broken by list index), then each pill is pushed
   * straight down until it clears every pill already placed. Pushing is monotonic, so the pass
   * always terminates and the result never overlaps. */
  const order = [];
  const placedArr = [];
  const proj = new THREE.Vector3();

  function layoutLabels() {
    if (live.labelsDirty) measurePills();
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    const L = list.length;
    for (let i = 0; i < L; i++) {
      const n = list[i];
      proj.set(n.pos.x, n.pos.y + n.drop, n.pos.z);
      proj.project(camera);
      n.sx = (proj.x * 0.5 + 0.5) * w;
      n.sy = (-proj.y * 0.5 + 0.5) * h;
      order[i] = i;
    }
    for (let i = 1; i < L; i++) {
      const v = order[i];
      const vy = list[v].sy;
      let j = i - 1;
      while (j >= 0) {
        const u = order[j];
        const uy = list[u].sy;
        if (uy > vy || (uy === vy && u > v)) { order[j + 1] = u; j--; } else break;
      }
      order[j + 1] = v;
    }
    let count = 0;
    for (let i = 0; i < L; i++) {
      const n = list[order[i]];
      let moved = true;
      while (moved) {
        moved = false;
        for (let j = 0; j < count; j++) {
          const p = placedArr[j];
          const dx = Math.abs(n.sx - p.sx);
          const minX = (n.pillW + p.pillW) / 2 + LABEL_GAP;
          const minY = (n.pillH + p.pillH) / 2 + LABEL_GAP * 0.5;
          if (dx < minX && n.sy < p.sy + minY && n.sy > p.sy - minY) {
            n.sy = p.sy + minY;
            moved = true;
          }
        }
      }
      placedArr[count++] = n;
    }
    for (let i = 0; i < L; i++) {
      const n = list[i];
      const x = Math.round(n.sx - n.pillW / 2);
      const y = Math.round(n.sy - n.pillH / 2);
      if (x !== n.lx || y !== n.ly) {
        n.lx = x; n.ly = y;
        n.pill.style.transform = `translate3d(${x}px,${y}px,0)`;
      }
    }
    for (let j = 0; j < count; j++) placedArr[j] = null;
    if (tipState.key) placeTip();
  }

  /* ---------- Live binding (fleetTopo only) ---------- */
  function specsFrom(topo) {
    const specs = [{ key: "nuc", kind: "core", mode: "core", sig: "core" }];
    if (!topo || !topo.nodes) return specs;
    const keys = Array.isArray(topo.order) ? topo.order : Object.keys(topo.nodes);
    for (let i = 0; i < keys.length; i++) {
      const src = topo.nodes[keys[i]];
      if (!src || src.kind === "core" || keys[i] === "nuc") continue;
      if (src.onMap === false) continue;   // v30: zero ghost nodes (0-GPU, offline, not enrolled)
      const kind = src.kind === "cloud" ? "cloud" : "gpu";
      const gpus = Array.isArray(src.gpus) ? src.gpus : [];
      let mode = kind;
      let cards = null;
      if (kind === "gpu") {
        if (gpus.length >= 2 && src.linked === true) {
          mode = "pod";
          cards = gpus.slice(0, MAX_POD_CARDS).map((g) => ({ totalGb: typeof g.totalGb === "number" ? g.totalGb : 0 }));
          const sig = `${kind}:${mode}:${cards.map((c) => Math.round(c.totalGb)).join(",")}`;
          specs.push({ key: String(keys[i]), kind, mode, sig, cards });
          continue;
        }
        if (gpus.length >= 2 && !src.linked) {
          const count = Math.min(gpus.length, MAX_POD_CARDS);
          for (let gIdx = 0; gIdx < count; gIdx++) {
            const g = gpus[gIdx] || {};
            const subKey = `${keys[i]}:gpu${gIdx}`;
            const sig = `gpu:single:${Math.round(typeof g.totalGb === "number" ? g.totalGb : 0)}`;
            specs.push({ key: subKey, parentKey: String(keys[i]), gpuIndex: gIdx, kind: "gpu", mode: "single", sig, cards: null });
          }
          continue;
        }
        mode = "single";
      }
      const sig = `${kind}:${mode}${cards ? ":" + cards.map((c) => Math.round(c.totalGb)).join(",") : ""}`;
      specs.push({ key: String(keys[i]), kind, mode, sig, cards });
    }
    return specs;
  }

  function readTopo() {
    const topo = bridge.get("fleetTopo");
    const stale = !topo || !topo.nodes || bridge.ageMs("fleetTopo") > STALE_MS || topo.fresh === false;
    live.stale = stale;
    // Keep the last known shape while stale; only reshape on fresh data.
    if (!stale || !list.length) syncNodes(specsFrom(topo));
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      const srcKey = n.parentKey || n.key;
      const src = topo && topo.nodes ? topo.nodes[srcKey] : null;
      const card = (n.parentKey && src && Array.isArray(src.gpus)) ? (src.gpus[n.gpuIndex] || null) : null;
      const st = n.st;
      st.name = card
        ? `${(src && (src.short || src.name)) || srcKey} · ${card.model || `GPU ${n.gpuIndex + 1}`}`
        : ((src && src.name) || n.key);
      st.badge = "";
      st.co = false;
      st.thermal = false;
      if (!src || stale) {
        st.state = stale && src ? "stale" : "absent";
        st.micro = stale && src ? "Stale" : "Not enrolled";
        st.vramFrac = null; st.util = null; st.flow = false; st.pulse = "";
      } else if (card) {
        const cUtil = typeof card.util === "number" && isFinite(card.util) ? Math.max(0, Math.min(100, card.util)) : null;
        const cFrac = typeof card.frac === "number" && isFinite(card.frac) ? Math.max(0, Math.min(1, card.frac)) : null;
        const hostState = String(src.state || "offline");
        const cBusy = hostState === "busy" && (cUtil !== null ? cUtil >= CARD_BUSY_UTIL : true);
        st.state = (hostState === "idle" || hostState === "busy") ? (cBusy ? "busy" : "idle") : hostState;
        const vramTxt = typeof card.usedGb === "number" && typeof card.totalGb === "number" && card.totalGb > 0
          ? `${card.usedGb.toFixed(1)}/${card.totalGb >= 10 ? card.totalGb.toFixed(0) : card.totalGb.toFixed(1)} GB`
          : "";
        const utilTxt = cUtil !== null ? `${Math.round(cUtil)}%` : "";
        const tempTxt = typeof card.tempC === "number" && isFinite(card.tempC) ? `${Math.round(card.tempC)}C` : "";
        st.micro = [vramTxt, utilTxt, tempTxt].filter(Boolean).join(" · ") || (st.state === "idle" ? "Idle" : st.state);
        st.badge = "";
        st.co = false;
        st.vramFrac = cFrac;
        st.util = cUtil;
        st.flow = !!src.flow && (st.state === "idle" || st.state === "busy" || st.state === "draining");
        const pm = typeof src.pulse === "string" ? src.pulse : (src.flow ? "running" : "");
        st.pulse = (pm === "running" || pm === "recent") && (st.state === "idle" || st.state === "busy") ? pm : "";
        st.thermal = !!card.thermal && st.state !== "offline" && st.state !== "absent";
      } else {
        st.state = String(src.state || "offline");
        st.micro = String(src.micro || src.statusText || "");
        st.badge = src.linked ? String(src.badge || "") : "";
        st.co = !!src.linked && !!src.coCompute;
        st.vramFrac = typeof src.vramFrac === "number" && isFinite(src.vramFrac) ? Math.max(0, Math.min(1, src.vramFrac)) : null;
        st.util = typeof src.util === "number" && isFinite(src.util) ? Math.max(0, Math.min(100, src.util)) : null;
        st.flow = !!src.flow && (st.state === "idle" || st.state === "busy" || st.state === "draining");
        const pm = typeof src.pulse === "string" ? src.pulse : (src.flow ? "running" : "");
        st.pulse = (pm === "running" || pm === "recent") && (st.state === "idle" || st.state === "busy") ? pm : "";
        st.thermal = !!src.thermal && st.state !== "offline" && st.state !== "absent";
      }
      const s = st.state;
      const lit0 = s === "idle" || s === "busy";
      n.pulse = s === "busy";
      if (s === "idle") { n.tColor.copy(C.emerald); n.tOpacity = 0.95; n.tGlow = 0.3; }
      else if (s === "busy") { n.tColor.copy(C.amber); n.tOpacity = 0.98; n.tGlow = 0.42; }
      else if (s === "draining") { n.tColor.copy(C.rose); n.tOpacity = 0.72; n.tGlow = 0.14; }
      else if (s === "standby") { n.tColor.copy(C.ghost); n.tOpacity = 0.14; n.tGlow = 0.04; }
      else { n.tColor.copy(C.slate); n.tOpacity = 0.42; n.tGlow = 0.0; }
      if (n.kind === "core" && (s === "idle" || s === "busy")) {
        n.tColor.lerp(C.champagne, 0.72);
        // v27: warmth tracks real NUC host load (null when vitals are unavailable or stale).
        const h = !stale && src ? src.host : null;
        const cpu = h && typeof h.cpu_pct === "number" && isFinite(h.cpu_pct) ? h.cpu_pct : null;
        const ram = h && typeof h.ram_pct === "number" && isFinite(h.ram_pct) ? h.ram_pct : null;
        live.nucLoad = cpu === null && ram === null ? null
          : Math.max(0, Math.min(1, ((cpu ?? ram) * 0.65 + (ram ?? cpu) * 0.35) / 100));
        if (live.nucLoad !== null) n.tColor.lerp(C.amber, 0.38 * live.nucLoad);
      } else if (n.kind === "core") live.nucLoad = null;
      if (n.mode === "pod") { n.tColor.lerp(C.champagne, lit0 ? 0.7 : 0.3); n.tOpacity = lit0 ? 0.36 : 0.22; }
      if (n.link) {
        if (s === "idle" || s === "busy") { n.tLink.copy(s === "busy" ? C.amber : C.emerald); n.tLinkOpacity = s === "busy" ? 0.5 : 0.32; }
        else if (s === "draining") { n.tLink.copy(C.rose); n.tLinkOpacity = 0.18; }
        else { n.tLink.copy(C.slate); n.tLinkOpacity = s === "standby" ? 0.06 : 0.08; }
      }
      if (n.cards) {
        const gpus = !stale && src && Array.isArray(src.gpus) ? src.gpus : null;
        const lit = s === "idle" || s === "busy";
        for (let c = 0; c < n.cards.length; c++) {
          const card = n.cards[c];
          const g = gpus ? gpus[c] : null;
          card.frac = g && typeof g.frac === "number" && isFinite(g.frac) ? Math.max(0, Math.min(1, g.frac)) : null;
          card.util = g && typeof g.util === "number" && isFinite(g.util) ? Math.max(0, Math.min(100, g.util)) : null;
          card.thermal = !!(g && g.thermal);
          if (lit) {
            const hot = card.util !== null && card.util >= CARD_BUSY_UTIL;
            card.tColor.copy(hot ? C.amber : C.emerald);
            if (card.thermal) card.tColor.lerp(C.rose, 0.35);
            card.tOpacity = 0.96;
          } else if (s === "draining") { card.tColor.copy(C.rose); card.tOpacity = 0.72; }
          else { card.tColor.copy(C.slate); card.tOpacity = 0.42; }
        }
      }
      updatePill(n);
      if (n.pill) n.pill.classList.toggle("is-thermal", st.thermal);
    }
    const nsrc = !stale && topo && topo.nodes ? topo.nodes.nuc : null;
    const npu = nsrc && nsrc.npu ? nsrc.npu : null;
    live.npuAvail = !!npu;
    live.npuOn = !!(npu && npu.active);
    live.npuUtil = npu && typeof npu.util_pct === "number" && isFinite(npu.util_pct) ? Math.max(0, Math.min(100, npu.util_pct)) / 100 : 0;
    live.npuClock = npu && npu.max_freq_mhz > 0 && typeof npu.freq_mhz === "number" ? Math.max(0, Math.min(1, npu.freq_mhz / npu.max_freq_mhz)) : 0;
    live.arcOn = !!(nsrc && nsrc.arc && nsrc.arc.online);
    const disp = !!(nsrc && nsrc.dispatch);
    if (disp && !live.dispatch) live.pulseT0 = -1;   // restart the ring on the next frame
    live.dispatch = disp;
    const nuc = nodes.nuc;
    const ns = nuc ? nuc.st.state : "absent";
    live.coreLive = !stale && (ns === "idle" || ns === "busy");
    live.coreBusy = !stale && ns === "busy";
    if (live.category) syncPillClasses();   // v35: membership follows live state
    if (tipState.key) syncTip();             // v36: live tooltip values follow fleetTopo
    wake();
  }

  cleanups.push(bridge.subscribe("fleetTopo", readTopo));

  /* ---------- v28 live theme ---------- */
  function applyTheme() {
    C.champagne.setHex(themeHex("accent", COL.champagne));
    C.soft.setHex(themeHex("accentSoft", COL.champagneSoft));
    C.velvet.setHex(themeHex("aura", COL.velvet));
    key.color.copy(C.soft);
    warmRim.color.copy(C.champagne);
    under.color.copy(C.velvet);
    innerGuide.material.color.copy(C.champagne);
    orbitMat.color.copy(C.champagne);
    orbitGlowMat.color.copy(C.champagne);
    edgeMat.color.copy(C.champagne);
    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      if (n.edgeMat) n.edgeMat.color.copy(C.champagne);
      if (n.gyroMat) { n.gyroMat.color.copy(C.champagne); n.gyroMat.emissive.copy(C.champagne); }
      if (n.seatMat) n.seatMat.color.copy(C.champagne);
      if (n.satTrackMat) n.satTrackMat.color.copy(C.champagne);
      if (n.dispatchMat) n.dispatchMat.color.copy(C.champagne);
      if (n.stemMat) n.stemMat.color.copy(C.champagne);
    }
    tickMat.color.copy(C.champagne);
    readTopo();   // re-derives champagne-tinted node targets and wakes the loop
  }
  const onTheme = () => { if (!disposed) applyTheme(); };
  window.addEventListener("cavalier:theme", onTheme);
  cleanups.push(() => window.removeEventListener("cavalier:theme", onTheme));

  /* ---------- Size ---------- */
  function resize() {
    const w = Math.max(120, Math.round(wrap.clientWidth || 600));
    const h = Math.max(160, Math.round(wrap.clientHeight || 360));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    // Auto-frame: scale the v1 framing by how far the cloud orbit has grown.
    const grow = Math.max(1, geom.outer / BASE_OUTER);
    camDist = Math.max(13.5 * grow, (6.8 * grow) / (Math.tan((camera.fov * Math.PI) / 360) * camera.aspect));
    camera.far = Math.max(80, camDist * 3);
    camera.updateProjectionMatrix();
    live.labelsDirty = true;
    wake();
  }
  if ("ResizeObserver" in window) {
    const ro = new ResizeObserver(resize);
    ro.observe(wrap);
    cleanups.push(() => ro.disconnect());
  } else {
    window.addEventListener("resize", resize);
    cleanups.push(() => window.removeEventListener("resize", resize));
  }

  /* ---------- Pointer: damped orbit drag, hover, click ---------- */
  const raycaster = new THREE.Raycaster();
  const ndc = new THREE.Vector2();
  const hits = [];

  function pickAt(clientX, clientY) {
    const r = canvas.getBoundingClientRect();
    if (!r.width || !r.height) return "";
    ndc.set(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
    raycaster.setFromCamera(ndc, camera);
    hits.length = 0;
    raycaster.intersectObjects(pickables, false, hits);
    return hits.length ? hits[0].object.userData.nodeKey : "";
  }

  function setHover(k) {
    if (k === live.hover) return;
    live.hover = k;
    if (k !== tipState.muted) tipState.muted = "";
    canvas.style.cursor = k ? "pointer" : live.dragging ? "grabbing" : "grab";
    syncPillClasses();
    syncTip();
    wake();
  }

  /* ---------- v36: hover tooltip model + placement ---------- */
  function tipEsc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function tipNum(v) { return typeof v === "number" && isFinite(v) ? v : null; }
  function tipGb(v) { return v >= 10 ? v.toFixed(0) : v.toFixed(1); }
  function tipUsd(v) { return v > 0 && v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`; }
  function tipBadge(src, n) {
    if (live.stale) return { text: "Stale", tone: "off" };
    const s = n.st.state;
    if (s === "busy") return { text: "Computing", tone: "busy" };
    if (s === "draining") return { text: "Draining", tone: "drain" };
    if (s === "idle") return src && src.linked ? { text: "Linked", tone: "linked" } : { text: "Idle", tone: "idle" };
    if (s === "standby") return { text: "Standby", tone: "off" };
    return { text: s === "absent" ? "Not enrolled" : "Offline", tone: "off" };
  }
  function tipBar(label, frac, value, tone) {
    const pct = frac === null ? 0 : Math.round(Math.max(0, Math.min(1, frac)) * 100);
    return `<div class="fht-row"><span class="fht-k">${tipEsc(label)}</span><span class="fht-v mono">${tipEsc(value)}</span></div>`
      + `<div class="fht-bar${tone ? " is-" + tone : ""}"><i style="width:${pct}%"></i></div>`;
  }
  function tipRow(label, value, tone) {
    return `<div class="fht-row"><span class="fht-k">${tipEsc(label)}</span><span class="fht-v mono${tone ? " is-" + tone : ""}">${tipEsc(value)}</span></div>`;
  }
  function tipHtml(key) {
    const n = nodes[key];
    if (!n) return "";
    const topo = bridge.get("fleetTopo");
    const srcKey = n.parentKey || key;
    const src = topo && topo.nodes ? topo.nodes[srcKey] : null;
    const b = tipBadge(n.parentKey ? { ...src, linked: false } : src, n);
    const name = n.parentKey ? (n.st.name || key) : ((src && src.name) || n.st.name || key);
    let body = "";
    const fresh = !live.stale && !!src;
    if (n.kind === "core") {
      const h = fresh ? src.host : null;
      const cpu = h ? tipNum(h.cpu_pct) : null;
      const temp = h ? tipNum(h.temp_c) : null;
      if (cpu !== null) body += tipBar("CPU", cpu / 100, `${Math.round(cpu)}%`, cpu >= 90 ? "hot" : cpu >= 75 ? "warm" : "");
      if (temp !== null) body += tipRow("Temp", `${Math.round(temp)}C`, temp >= 92 ? "hot" : temp >= 80 ? "warm" : "");
      if (cpu === null && temp === null) body += tipRow("Host", "Vitals unavailable", "dim");
      const npu = fresh ? src.npu : null;
      if (!npu) body += tipRow("NPU", "Not detected", "dim");
      else if (npu.active) {
        const u = tipNum(npu.util_pct);
        body += tipRow("NPU", u !== null ? `Active · ${u.toFixed(1)}%` : "Active", "npu");
      } else body += tipRow("NPU", "Embed stopped", "dim");
    } else {
      const isColumbus = /columbus/i.test(`${key} ${name}`);
      if (isColumbus) {
        const v = bridge.ageMs("fleetVitals") < VITALS_STALE_MS ? bridge.get("fleetVitals") : null;
        const col = v && v.columbus && v.columbus.available ? v.columbus : null;
        const spent = col ? tipNum(col.spent_usd) : null;
        const cap = col ? tipNum(col.cap_usd) : null;
        if (spent !== null && cap !== null && cap > 0) {
          const frac = spent / cap;
          body += tipBar("Budget", frac, `${tipUsd(spent)} / ${tipUsd(cap)}`, frac >= 0.9 ? "hot" : frac >= 0.75 ? "warm" : "");
        } else body += tipRow("Budget", "Ledger unavailable", "dim");
      }
      const used = fresh ? tipNum(src.vramUsed) : null;
      const total = fresh ? tipNum(src.vramTotal) : null;
      if (used !== null && total !== null && total > 0) {
        const frac = used / total;
        body += tipBar("VRAM", frac, `${used.toFixed(1)} / ${tipGb(total)} GB`, frac >= 0.9 ? "hot" : frac >= 0.75 ? "warm" : "");
      } else if (!isColumbus) body += tipRow("VRAM", "No live data", "dim");
      const util = fresh ? tipNum(src.util) : null;
      if (util !== null) body += tipRow("GPU util", `${Math.round(util)}%`, util >= 90 ? "hot" : "");
      else if (!isColumbus) body += tipRow("GPU util", "--", "dim");
    }
    return `<div class="fht-head"><span class="fht-name">${tipEsc(name)}</span>`
      + `<span class="fht-badge mono" data-tone="${b.tone}">${tipEsc(b.text)}</span></div>`
      + `<div class="fht-body">${body}</div>`
      + `<div class="fht-foot mono">Click to inspect</div>`;
  }
  function tipWanted() {
    return !!(tip && live.hover && nodes[live.hover] && live.active && !live.dragging
      && tipState.muted !== live.hover && tipFine && tipFine.matches);
  }
  function hideTip() {
    if (!tip || !tipState.key) return;
    tipState.key = "";
    tip.classList.remove("is-on");
    tip.hidden = true;
  }
  /* Rebuild content only when the readable text changes, then place it on the next frame. */
  function syncTip() {
    if (!tipWanted()) { hideTip(); return; }
    const html = tipHtml(live.hover);
    const fresh = tipState.key !== live.hover;
    if (html !== tipState.sig || fresh) {
      tipState.sig = html;
      tip.innerHTML = html;
      tip.hidden = false;
      tipState.w = tip.offsetWidth || 200;
      tipState.h = tip.offsetHeight || 100;
    }
    if (fresh) {
      tipState.key = live.hover;
      tipState.fresh = true;
      tip.hidden = false;
      placeTip();
    }
  }
  function placeTip() {
    if (!tip || !tipState.key) return;
    const n = nodes[tipState.key];
    if (!n) { hideTip(); return; }
    const W = canvas.clientWidth, H = canvas.clientHeight;
    tipProj.set(n.pos.x, n.pos.y + (n.kind === "cloud" ? CLOUD_Y : n.kind === "core" ? 0.45 : 0.3), n.pos.z);
    tipProj.project(camera);
    const ax = (tipProj.x * 0.5 + 0.5) * W;
    const ay = (-tipProj.y * 0.5 + 0.5) * H;
    const off = n.kind === "core" ? 52 : n.mode === "pod" ? 46 : 32;
    const w = tipState.w, h = tipState.h, pad = 8;
    let x = ax + off;
    if (x + w > W - pad) x = ax - off - w;          // flip left near the right edge
    x = Math.max(pad, Math.min(W - w - pad, x));
    let y = Math.max(pad, Math.min(H - h - pad, ay - h / 2));
    x = Math.round(x); y = Math.round(y);
    if (x === tipState.x && y === tipState.y && !tipState.fresh) return;
    tipState.x = x; tipState.y = y;
    if (tipState.fresh) {
      tipState.fresh = false;
      tip.classList.add("is-instant");
      tip.style.transform = `translate3d(${x}px,${y}px,0)`;
      void tip.offsetWidth;   // commit the jump before re-enabling the glide
      tip.classList.remove("is-instant");
      tip.classList.add("is-on");
    } else tip.style.transform = `translate3d(${x}px,${y}px,0)`;
  }

  const onDown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    endTour(true);   // v38: a drag or node click ends the Auto-Tour instantly
    live.dragging = true;
    live.dragId = e.pointerId;
    live.lastX = e.clientX; live.lastY = e.clientY; live.moved = 0;
    try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    canvas.style.cursor = "grabbing";
    if (live.hover) tipState.muted = live.hover;   // v36: click or drag dismisses the HUD tooltip
    hideTip();
  };
  const onMove = (e) => {
    if (live.dragging && e.pointerId === live.dragId) {
      const dx = e.clientX - live.lastX;
      const dy = e.clientY - live.lastY;
      live.lastX = e.clientX; live.lastY = e.clientY;
      live.moved += Math.abs(dx) + Math.abs(dy);
      if (live.moved > 4) {
        live.yawT -= dx * 0.0085;
        live.pitchT = Math.max(PITCH_MIN, Math.min(PITCH_MAX, live.pitchT + dy * 0.006));
        if (live.hover) setHover("");
        wake();
      }
      return;
    }
    if (e.pointerType === "mouse") setHover(pickAt(e.clientX, e.clientY));
  };
  const onUp = (e) => {
    if (!live.dragging || e.pointerId !== live.dragId) return;
    live.dragging = false;
    try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
    if (live.moved <= 4) {
      const k = pickAt(e.clientX, e.clientY);
      if (k) {
        live.selected = k;
        syncPillClasses();
        const targetKey = (nodes[k] && nodes[k].parentKey) || k;
    try { onSelect(targetKey); } catch (_) {}
        wake();
      }
    }
    canvas.style.cursor = live.hover ? "pointer" : "grab";
  };
  const onCancel = () => { live.dragging = false; canvas.style.cursor = "grab"; };
  const onLeave = () => { if (!live.dragging) setHover(""); };
  // v27: clamped wheel / pinch zoom, captured only while the pointer is over the canvas or a pill.
  // At either clamp the event is left alone so the page keeps scrolling naturally.
  const onWheel = (e) => {
    if (!e.ctrlKey && Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
    const dy = Math.max(-240, Math.min(240, e.deltaY * unit));
    const lo = Math.min(ZOOM_MIN, live.zoomT);
    const next = Math.max(lo, Math.min(ZOOM_MAX, live.zoomT * Math.exp(dy * (e.ctrlKey ? 0.006 : 0.0016))));
    if (Math.abs(next - live.zoomT) < 1e-4) return;
    e.preventDefault();
    endTour(true);   // v38: a zoom ends the Auto-Tour
    live.zoomT = next;
    wake();
  };
  canvas.addEventListener("wheel", onWheel, { passive: false });
  labelRoot.addEventListener("wheel", onWheel, { passive: false });
  const wheelRoot = labelRoot;
  cleanups.push(() => {
    canvas.removeEventListener("wheel", onWheel);
    wheelRoot.removeEventListener("wheel", onWheel);
  });
  canvas.style.cursor = "grab";
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("pointercancel", onCancel);
  canvas.addEventListener("pointerleave", onLeave);
  cleanups.push(() => {
    canvas.removeEventListener("pointerdown", onDown);
    canvas.removeEventListener("pointermove", onMove);
    canvas.removeEventListener("pointerup", onUp);
    canvas.removeEventListener("pointercancel", onCancel);
    canvas.removeEventListener("pointerleave", onLeave);
  });

  /* ---------- Visibility + battery ---------- */
  const onVis = () => { if (document.hidden) sleep(); else wake(); };
  document.addEventListener("visibilitychange", onVis);
  cleanups.push(() => document.removeEventListener("visibilitychange", onVis));
  // v38: switching on prefers-reduced-motion mid-session ends the tour and freezes pulses.
  if (reduceMq) {
    const onReduce = () => { if (reducedMotion()) endTour(true); wake(); };
    if (reduceMq.addEventListener) reduceMq.addEventListener("change", onReduce);
    else if (reduceMq.addListener) reduceMq.addListener(onReduce);
    cleanups.push(() => {
      if (reduceMq.removeEventListener) reduceMq.removeEventListener("change", onReduce);
      else if (reduceMq.removeListener) reduceMq.removeListener(onReduce);
    });
  }
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver((entries) => {
      live.visible = entries[entries.length - 1].isIntersecting;
      if (live.visible) wake(); else sleep();
    });
    io.observe(wrap);
    cleanups.push(() => io.disconnect());
  }
  if (navigator.getBattery) {
    navigator.getBattery().then((bat) => {
      if (disposed) return;
      const check = () => { if (!bat.charging && bat.level < BATTERY_FLOOR) fallback("battery-low"); };
      bat.addEventListener("levelchange", check);
      bat.addEventListener("chargingchange", check);
      cleanups.push(() => {
        bat.removeEventListener("levelchange", check);
        bat.removeEventListener("chargingchange", check);
      });
      check();
    }).catch(() => {});
  }

  /* ---------- Frame loop ---------- */
  let lastT = 0;
  let avgFrame = 16.7;
  let slowSince = 0;
  let readyFired = false;

  function canRun() { return !disposed && live.active && live.visible && !document.hidden; }
  function sleep() {
    if (rafId) cancelAnimationFrame(rafId);
    rafId = 0; lastT = 0; slowSince = 0;
  }
  function wake() {
    if (rafId || !canRun()) return;
    lastT = 0; slowSince = 0;
    rafId = requestAnimationFrame(frame);
  }
  function damp(cur, target, k, dt) { return cur + (target - cur) * (1 - Math.exp(-k * dt)); }

  function frame(t) {
    rafId = 0;
    if (disposed) return;
    const dt = lastT ? Math.min(0.1, (t - lastT) / 1000) : 1 / 60;
    if (lastT) {
      const _fdt = t - lastT; if (_fdt > 0 && _fdt < 120) avgFrame += (_fdt - avgFrame) * 0.1;
      if (avgFrame > SLOW_FRAME_MS) {
        if (!slowSince) slowSince = t;
        else if (t - slowSince > SLOW_WINDOW_MS) { fallback("frame-budget"); return; }
      } else slowSince = 0;
    }
    lastT = t;
    const secs = t / 1000;
    const reduceMotionNow = reducedMotion();   // v38: freezes conduit pulses
    const kc = 1 - Math.exp(-7 * dt);
    let animating = false;

    // v38: cinematic Auto-Tour drives the camera targets; the usual damping makes it glide.
    const touring = live.tour;
    if (touring) {
      live.tourT += dt;
      let tn = live.tourKey ? nodes[live.tourKey] : null;
      if (live.tourT > TOUR_DWELL || (live.tourKey && (!tn || (tn.st.state !== "idle" && tn.st.state !== "busy")))) {
        nextTourStop();
        tn = live.tourKey ? nodes[live.tourKey] : null;
      }
      live.yawT += dt * TOUR_YAW_SPEED;
      live.pitchT = TOUR_PITCH + TOUR_PITCH_SWAY * Math.sin(secs * 0.19);
      if (tn) {
        live.lookXT = tn.pos.x * TOUR_LOOK_BLEND;
        live.lookYT = tn.kind === "cloud" ? CLOUD_Y * 0.5 : 0.1;
        live.lookZT = tn.pos.z * TOUR_LOOK_BLEND;
        live.zoomT = tn.kind === "core" ? 0.82 : tn.kind === "cloud" ? 0.9 : TOUR_NODE_ZOOM;
      } else {
        live.lookXT = 0; live.lookYT = 0; live.lookZT = 0;
        live.zoomT = 1.02;
      }
      live.labelsDirty = true;
      animating = true;
    }
    // Camera orbit (damped)
    live.yaw = damp(live.yaw, live.yawT, 7, dt);
    live.pitch = damp(live.pitch, live.pitchT, touring ? 1.4 : 7, dt);
    live.zoom = damp(live.zoom, live.zoomT, touring ? TOUR_GLIDE_K : 8, dt);
    if (Math.abs(live.zoom - live.zoomT) > 1e-4) { animating = true; live.labelsDirty = true; } else live.zoom = live.zoomT;
    if (Math.abs(live.yaw - live.yawT) > 1e-4 || Math.abs(live.pitch - live.pitchT) > 1e-4) animating = true;
    // v30: damped look target (Focus Linked follows its node while the fleet re-flows).
    const fn = live.focusKey ? nodes[live.focusKey] : null;
    if (live.focusKey && !fn) { live.focusKey = ""; live.lookXT = live.lookYT = live.lookZT = 0; }
    if (fn) { live.lookXT = fn.pos.x; live.lookYT = 0.1; live.lookZT = fn.pos.z; }
    const lookK = touring ? TOUR_GLIDE_K : 6;
    live.lookX = damp(live.lookX, live.lookXT, lookK, dt);
    live.lookY = damp(live.lookY, live.lookYT, lookK, dt);
    live.lookZ = damp(live.lookZ, live.lookZT, lookK, dt);
    if (Math.abs(live.lookX - live.lookXT) + Math.abs(live.lookY - live.lookYT) + Math.abs(live.lookZ - live.lookZT) > 1e-3) { animating = true; live.labelsDirty = true; }
    const cp = Math.cos(live.pitch);
    const dist = camDist * live.zoom;
    camera.position.set(live.lookX + dist * cp * Math.sin(live.yaw), live.lookY + dist * Math.sin(live.pitch), live.lookZ + dist * cp * Math.cos(live.yaw));
    tmpV.set(live.lookX, live.lookY, live.lookZ);
    camera.lookAt(tmpV);

    orbitMat.opacity = live.stale ? 0.16 : 0.38;
    orbitGlowMat.opacity = live.stale ? 0.02 : 0.07;
    tickMat.opacity = live.stale ? 0.1 : 0.26 + 0.14 * Math.min(1, Math.max(0, (live.pitch - DEFAULT_PITCH) / (TOP_PITCH - DEFAULT_PITCH)));

    for (let i = 0; i < list.length; i++) {
      const n = list[i];
      // Glide to a new orbit slot when the fleet grows or shrinks (conduit follows).
      if (n.pos.distanceToSquared(n.tPos) > 1e-6) {
        n.pos.x = damp(n.pos.x, n.tPos.x, 4, dt);
        n.pos.z = damp(n.pos.z, n.tPos.z, 4, dt);
        if (n.pos.distanceToSquared(n.tPos) < 1e-6) n.pos.copy(n.tPos);
        placeLink(n);
        animating = true;
      }
      const sel = live.selected === n.key;
      const hov = live.hover === n.key;
      const s = n.st.state;
      const lit = s === "idle" || s === "busy";
      const spotT = n.dimmed ? SPOT_DIM : 1;
      n.spot = damp(n.spot, spotT, 6, dt);
      if (Math.abs(n.spot - spotT) > 0.003) animating = true; else n.spot = spotT;
      n.mat.color.lerp(n.tColor, kc);
      n.mat.emissive.lerp(n.tColor, kc);
      n.mat.opacity = damp(n.mat.opacity, n.tOpacity, 7, dt);
      let ei = n.tGlow * 0.9 + (hov ? 0.25 : 0) + (sel ? 0.2 : 0);
      let glow = n.tGlow + (sel ? 0.18 : 0) + (hov ? 0.12 : 0);
      if (n.kind === "core" && lit && live.nucLoad !== null && !live.stale) {
        // v27: inner pulse speed and depth follow real NUC host load.
        const L = live.nucLoad;
        const w = 0.5 + 0.5 * Math.sin(secs * (0.9 + 2.6 * L) + n.phase);
        ei += (0.08 + 0.22 * L) * w + (n.pulse ? 0.1 : 0);
        glow += (0.05 + 0.12 * L) * w;
        animating = true;
      } else if (n.pulse) {
        const w = 0.5 + 0.5 * Math.sin(secs * 3.1 + n.phase);
        ei += 0.3 * w;
        glow += 0.2 * w;
        animating = true;
      }
      if (n.st.thermal) glow += 0.1;
      n.mat.emissiveIntensity = damp(n.mat.emissiveIntensity, ei, 9, dt);
      n.halo.material.color.copy(n.mat.emissive);
      if (n.st.thermal) n.halo.material.color.lerp(C.rose, 0.6);   // v27 thermal rim tint
      n.halo.material.opacity = damp(n.halo.material.opacity, glow, 7, dt);
      if (Math.abs(n.mat.opacity - n.tOpacity) > 0.003 || Math.abs(n.halo.material.opacity - glow) > 0.003) animating = true;
      const scT = hov || sel ? 1.1 : 1;
      const sc = damp(n.body.scale.x, scT, 10, dt);
      n.body.scale.setScalar(sc);
      if (Math.abs(sc - scT) > 1e-3) animating = true;

      if (n.gyroA) {
        // Gyroscope rings counter-rotate only while the router carries live jobs.
        n.gyroMat.opacity = damp(n.gyroMat.opacity, live.coreLive ? 0.8 : 0.24, 6, dt);
        n.gyroMat.emissiveIntensity = live.coreBusy ? 0.6 : 0.35;
        if (live.coreBusy) {
          n.gyroA.rotation.z = secs * 0.32;
          n.gyroB.rotation.z = -secs * 0.44;
          animating = true;
        }
        if (Math.abs(n.gyroMat.opacity - (live.coreLive ? 0.8 : 0.24)) > 0.003) animating = true;
      }

      if (n.arcSat) {
        // Tri-core satellites orbit only while at least one accelerator is honestly live.
        const anyLive = !live.stale && (live.arcOn || live.npuOn);
        if (anyLive) { n.satAngle += dt * (0.22 + 0.5 * live.npuUtil); animating = true; }
        const a = n.satAngle;
        const bob = anyLive ? 0.04 * Math.sin(secs * 1.3) : 0;
        n.arcSat.position.set(Math.cos(a) * SAT_R, SAT_Y + bob, Math.sin(a) * SAT_R);
        n.npuSat.position.set(Math.cos(a + Math.PI) * SAT_R, SAT_Y - bob, Math.sin(a + Math.PI) * SAT_R);
        n.arcGlow.position.copy(n.arcSat.position);
        n.npuGlow.position.copy(n.npuSat.position);
        n.arcSat.rotation.y = a * 1.6;
        n.npuSat.rotation.y = -a * 2.1;
        const arcLit = !live.stale && live.arcOn;
        n.arcMat.opacity = arcLit ? 0.95 : 0.35;
        n.arcMat.emissiveIntensity = arcLit ? 0.55 : 0.08;
        n.arcGlow.material.opacity = arcLit ? 0.32 : 0;
        // NPU prism: pulse speed from real clock, depth from real utilization.
        const npuLit = !live.stale && live.npuOn;
        const w = npuLit ? 0.5 + 0.5 * Math.sin(secs * (0.8 + 2.4 * live.npuClock) + n.phase) : 0;
        n.npuMat.color.copy(C.gold).lerp(C.champagne, 0.35);
        n.npuMat.emissive.copy(C.gold);
        n.npuMat.opacity = npuLit ? 0.96 : live.npuAvail ? 0.5 : 0.25;
        n.npuMat.emissiveIntensity = npuLit ? 0.35 + (0.2 + 0.5 * live.npuUtil) * w : 0.06;
        n.npuGlow.material.opacity = npuLit ? 0.18 + (0.15 + 0.35 * live.npuUtil) * w : 0;
        n.satTrackMat.opacity = anyLive ? 0.24 : 0.08;
      }

      if (n.dispatchRing) {
        const on = live.dispatch && !live.stale;
        if (on) {
          if (live.pulseT0 < 0) live.pulseT0 = secs;
          const f = ((secs - live.pulseT0) % PULSE_SECS) / PULSE_SECS;
          const r = 1.2 + f * (geom.inner + 0.6);
          n.dispatchRing.visible = true;
          n.dispatchRing.scale.set(r, 1, r);
          n.dispatchMat.opacity = 0.42 * (1 - f) * Math.min(1, f * 6);
          animating = true;
        } else if (n.dispatchRing.visible) {
          n.dispatchRing.visible = false;
          n.dispatchMat.opacity = 0;
        }
      }

      if (n.collar) {
        const target = n.st.vramFrac === null ? 0 : n.st.vramFrac;
        n.collarCur = damp(n.collarCur, target, 5, dt);
        if (Math.abs(n.collarCur - target) > 0.002) animating = true; else n.collarCur = target;
        const on = n.st.vramFrac === null ? 0 : Math.max(target > 0 ? 1 : 0, Math.round(n.collarCur * COLLAR_SEGMENTS));
        if (on !== n.collarShown) {
          n.collarShown = on;
          for (let c = 0; c < COLLAR_SEGMENTS; c++) n.collar[c].material = c < on ? n.collarLit : n.collarDim;
        }
        n.collarLit.color.copy(n.collarCur > 0.85 ? C.amber : lit ? C.champagne : s === "draining" ? C.rose : C.slate);
        n.collarDim.opacity = n.st.vramFrac === null ? 0.04 : 0.12;

        // Aura: height from util_pct (0 to 100 => 0.08 to 2.08), opacity from VRAM fraction.
        const util = n.st.util === null ? 0 : n.st.util / 100;
        const hT = lit ? 0.08 + util * 2.0 : 0.05;
        n.auraH = damp(n.auraH, hT, 4, dt);
        if (Math.abs(n.auraH - hT) > 0.002) animating = true; else n.auraH = hT;
        n.aura.scale.y = n.auraH;
        const vf = n.st.vramFrac === null ? 0 : n.st.vramFrac;
        n.auraU.uColor.value.copy(s === "busy" ? C.amber : C.champagne);
        n.auraU.uOpacity.value = lit ? 0.10 + vf * 0.28 : 0;
      }


      if (n.cards) {
        // Linked Multi-GPU Pod: per-card tint, 12-segment collar and util aura.
        for (let c = 0; c < n.cards.length; c++) {
          const card = n.cards[c];
          card.mat.color.lerp(card.tColor, kc);
          card.mat.emissive.lerp(card.tColor, kc);
          card.mat.opacity = damp(card.mat.opacity, card.tOpacity, 7, dt);
          const hot = card.util !== null && card.util >= CARD_BUSY_UTIL;
          let cei = lit ? (hot ? 0.42 : 0.28) : 0.1;
          if (lit && hot) { cei += 0.25 * (0.5 + 0.5 * Math.sin(secs * 3.1 + n.phase + c)); animating = true; }
          card.mat.emissiveIntensity = damp(card.mat.emissiveIntensity, cei + (sel || hov ? 0.12 : 0), 9, dt);
          if (Math.abs(card.mat.opacity - card.tOpacity) > 0.003) animating = true;
          const ft = card.frac === null ? 0 : card.frac;
          card.collarCur = damp(card.collarCur, ft, 5, dt);
          if (Math.abs(card.collarCur - ft) > 0.002) animating = true; else card.collarCur = ft;
          const on = card.frac === null ? 0 : Math.max(ft > 0 ? 1 : 0, Math.round(card.collarCur * POD_COLLAR_SEGMENTS));
          if (on !== card.collarShown) {
            card.collarShown = on;
            for (let q = 0; q < POD_COLLAR_SEGMENTS; q++) card.collar[q].material = q < on ? card.collarLit : card.collarDim;
          }
          card.collarLit.color.copy(card.collarCur > 0.85 ? C.amber : lit ? C.champagne : s === "draining" ? C.rose : C.slate);
          card.collarDim.opacity = card.frac === null ? 0.04 : 0.12;
          const cu = card.util === null ? 0 : card.util / 100;
          const ch = lit ? 0.08 + cu * 1.7 : 0.05;
          card.auraH = damp(card.auraH, ch, 4, dt);
          if (Math.abs(card.auraH - ch) > 0.002) animating = true; else card.auraH = ch;
          card.aura.scale.y = card.auraH;
          card.auraU.uColor.value.copy(hot ? C.amber : C.champagne);
          card.auraU.uOpacity.value = lit ? 0.1 + ft * 0.3 : 0;
        }
        // P2P chassis: warm gold + gentle counter-rotation only while honestly co-computing.
        const co = lit && n.st.co;
        n.coAmt = damp(n.coAmt, co ? 1 : 0, 3, dt);
        if (Math.abs(n.coAmt - (co ? 1 : 0)) > 0.002) animating = true;
        const ca = n.coAmt;
        n.chassisMat.color.copy(lit ? C.champagne : s === "draining" ? C.rose : C.slate).lerp(C.gold, ca);
        n.chassisMat.emissive.copy(lit ? C.champagne : C.slate).lerp(C.gold, ca);
        n.chassisMat.emissiveIntensity = lit ? 0.22 + 0.55 * ca + (ca > 0.01 ? 0.12 * ca * Math.sin(secs * 1.6 + n.phase) : 0) : 0.06;
        n.chassisMat.opacity = lit ? 0.92 : 0.5;
        n.braidMat.color.copy(lit ? C.soft : C.slate).lerp(C.gold, ca);
        n.braidMat.opacity = lit ? 0.42 + 0.4 * ca : 0.14;
        if (ca > 0.002) {
          n.chassis.rotation.z += dt * 0.22 * ca;
          n.braid.rotation.y -= dt * 0.3 * ca;
          animating = true;
        }
        n.bridgeMat.color.copy(lit ? C.champagne : C.slate).lerp(C.gold, ca);
        n.bridgeMat.opacity = lit ? 0.26 + 0.34 * ca : s === "draining" ? 0.1 : 0.05;
        const speed = 0.32 + 0.38 * ca;
        for (let bm = 0; bm < n.beams.length; bm++) {
          const beam = n.beams[bm];
          for (let b = 0; b < beam.beads.length; b++) {
            const sp = beam.beads[b];
            if (!lit) { sp.visible = false; continue; }
            const f = (secs * speed + beam.off + b / beam.beads.length) % 1;
            sp.visible = true;
            sp.position.lerpVectors(beam.from, beam.to, f);
            const bsc = 0.16 + 0.1 * ca;
            sp.scale.set(bsc, bsc, 1);
            sp.material.color.copy(C.soft).lerp(C.gold, ca);
            sp.material.opacity = Math.sin(Math.PI * f) * (0.45 + 0.5 * ca);
            animating = true;
          }
        }
      }

      if (n.inner) {
        n.innerMat.color.copy(n.tColor);
        n.seatMat.color.copy(lit ? n.tColor : C.slate);
        n.seatMat.opacity = lit ? 0.55 : 0.18;
        if (lit) {
          const w = 0.5 + 0.5 * Math.sin(secs * 2.2 + n.phase);
          n.innerMat.opacity = 0.35 + 0.45 * w;
          n.body.rotation.y = secs * 0.35;
          n.body.position.y = CLOUD_Y + 0.05 * Math.sin(secs * 1.4 + n.phase);
          animating = true;
        } else {
          n.innerMat.opacity = 0.12;
        }
        n.stemMat.opacity = lit ? 0.42 : 0.14;
      }

      if (n.link) {
        n.linkMat.color.lerp(n.tLink, kc);
        const lT = n.tLinkOpacity + (sel ? 0.12 : 0);
        n.linkMat.opacity = damp(n.linkMat.opacity, lT, 7, dt);
        if (Math.abs(n.linkMat.opacity - lT) > 0.003) animating = true;
        // v38: real-job energy pulses. "running" = brisk bidirectional packets (outbound
        // champagne, return emerald); "recent" = one calm pulse every PULSE_RECENT_PERIOD s;
        // "" or reduced motion = steady conduit with zero traffic.
        const beads = n.beads;
        const pmode = reduceMotionNow ? "" : n.st.pulse;
        if (pmode === "recent" && n.linkMat) {
          // Gentle conduit breath in step with the recent pulse (no allocation).
          n.linkMat.opacity += 0.05 * Math.max(0, Math.sin(Math.PI * Math.min(1, ((secs + n.phase) % PULSE_RECENT_PERIOD) / PULSE_RECENT_TRAVEL)));
        }
        for (let b = 0; b < beads.length; b++) {
          const sp = beads[b];
          if (!pmode) { if (sp.visible) sp.visible = false; continue; }
          const tr = sp.userData.trail;
          const bi = sp.userData.bead;
          let f;
          let op;
          let back = false;
          if (pmode === "running") {
            // Trail 0 and 2 travel NUC -> worker, trail 1 returns worker -> NUC.
            back = tr === 1;
            const head = (secs * PULSE_RUN_SPEED + tr / TRAILS_PER_LINK - bi * 0.03 + 2) % 1;
            f = back ? 1 - head : head;
            op = Math.sin(Math.PI * head) * (1 - bi * 0.2);
          } else {
            // One calm outbound pulse per period, trail 0 only.
            if (tr !== 0) { if (sp.visible) sp.visible = false; continue; }
            const ph = ((secs + n.phase) % PULSE_RECENT_PERIOD) / PULSE_RECENT_TRAVEL - bi * 0.045;
            if (ph < 0 || ph > 1) { if (sp.visible) sp.visible = false; continue; }
            f = ph;
            op = Math.sin(Math.PI * ph) * (0.55 - bi * 0.11);
          }
          sp.visible = true;
          // Quadratic Bezier (no allocation): NUC crown -> peak -> node, matching the tube.
          const ia = (1 - f) * (1 - f);
          const ib = 2 * f * (1 - f);
          const ic = f * f;
          sp.position.set(
            ib * n.pos.x * 0.5 + ic * n.pos.x,
            ia * n.linkY0 + ib * n.linkCY + ic * n.linkY2,
            ib * n.pos.z * 0.5 + ic * n.pos.z,
          );
          const bs = (pmode === "running" ? 0.46 : 0.34) * (1 - bi * 0.2);
          sp.scale.set(bs, bs, 1);
          if (pmode === "running") sp.material.color.copy(back ? C.emerald : C.soft);
          else sp.material.color.copy(C.champagne);
          sp.material.opacity = Math.max(0, op);
        }
        if (pmode) animating = true;
      }
    }

    // v33 REQ-22: lock-on reticle. Snaps in from wide + rotated, settles square, then rests
    // (no idle animation, so the RAF loop can still sleep once the lock completes).
    {
      const sn = live.selected ? nodes[live.selected] || null : null;
      if (sn !== lock.node) {
        lock.node = sn;
        if (sn) { lock.k = 1.85; lock.rot = 0.78; lock.op = 0; }
      }
      const opT = sn ? (live.stale ? 0.35 : 0.85) : 0;
      lock.op = damp(lock.op, opT, sn ? 9 : 12, dt);
      if (sn) {
        lock.k = damp(lock.k, 1, 9, dt);
        lock.rot = damp(lock.rot, 0, 8, dt);
        const base = sn.kind === "core" ? 2.5 : sn.mode === "pod" ? 2.15 : sn.kind === "cloud" ? 1.35 : 1.55;
        const sc = base * lock.k;
        reticle.position.set(sn.pos.x, sn.kind === "cloud" ? CLOUD_Y : sn.kind === "core" ? 0.3 : 0.28, sn.pos.z);
        reticle.scale.set(sc, sc, 1);
        reticleMat.rotation = lock.rot;
        if (Math.abs(lock.k - 1) > 1e-3 || Math.abs(lock.rot) > 1e-3) animating = true;
        else { lock.k = 1; lock.rot = 0; }
      }
      reticleMat.color.copy(sn && sn.st.thermal ? C.rose : C.soft);
      reticleMat.opacity = lock.op;
      reticle.visible = lock.op > 0.004;
      if (Math.abs(lock.op - opT) > 0.004) animating = true;
    }

    applySpotlight();
    renderer.render(scene, camera);
    restoreSpotlight();
    layoutLabels();
    if (!readyFired) { readyFired = true; try { onReady(); } catch (_) {} }
    if (animating && canRun()) rafId = requestAnimationFrame(frame);
    else { lastT = 0; slowSince = 0; }
  }

  resize();
  readTopo();
  return api;
}
