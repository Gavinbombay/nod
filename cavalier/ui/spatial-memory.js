/*
 * Cavalier Spatial Memory (v23, REQ-12): B3 interactive 3D Thaladex memory constellation.
 * Lazily imported by app.js only when Apps -> Memory shows "3D Constellation" and Spatial
 * Mode is on.
 *
 * Data honesty: the only input is the normalized graph from GET /api/memory/graph (the live
 * Thaladex cavalier layer). Nothing is invented: no graph, no stars.
 *
 * Layout (Nocturne Velvet and Champagne Gold):
 *   - Memory blocks: warm champagne anchor stars on a calm inner halo.
 *   - Episodes: faceted velvet-rose hubs on the mid orbit.
 *   - Facts: emerald (active) or muted amber (superseded) points orbiting their parent episode,
 *     joined by hairline "contains" edges drawn as one LineSegments call.
 *
 * Bi-temporal scrub: setTime(ms) reveals facts with valid_from <= ms and hides facts whose
 * valid_until has passed; setTime(null) is "Live (All)".
 *
 * Guardrails: DPR cap (2 desktop, 1.5 mobile), RAF pauses when the Memory page is inactive,
 * the document is hidden or the stage is offscreen, the loop sleeps when nothing moves,
 * zero object allocations inside frame(), frame-time + battery governor, context-loss
 * fallback, and a full dispose().
 *
 * v28 (REQ-17): theme presets recolor the orbit guides, selection marker, block and episode
 * materials and the key / rim / under lights live via the window "cavalier:theme" event
 * (palette on window.__cavalierTheme). Fact status hues (emerald / amber) stay semantic.
 *
 * v32 (REQ-21): Memory Recall search spotlight. setSpotlight(ids) lights every matching star in
 * luminous champagne-gold with a pulsing halo ring, eases non-matching stars to 0.22 opacity
 * (per-instance shader alpha, one extra float attribute per kind mesh) and eases the camera
 * orbit toward the top match. setSpotlight(null) restores full illumination and the prior orbit.
 */
import * as THREE from "/vendor/three.module.js?v=109";

function themeHex(key, fallback) {
  const t = typeof window !== "undefined" ? window.__cavalierTheme : null;
  const v = t && t[key];
  return typeof v === "number" && v >= 0 && v <= 0xFFFFFF ? v : fallback;
}

const COL = {
  champagne: 0xDFB977,
  champagneSoft: 0xEBD09B,
  rose: 0xC2506F,
  roseDeep: 0x8F223D,
  emerald: 0x4ADE80,
  amber: 0xB98A3E,
  ivory: 0xFFF5E8,
  gold: 0xF6D58E,
};
const SPOT_DIM = 0.22;
const MEM_CATEGORIES = ["block", "episode", "fact", "superseded"];
const SPOT_RING_SIZE = 1.35;
const CAM_K = 7;
const CAM_K_SPOT = 2.6;

const BLOCK_R = 1.7;
const EPISODE_R = 4.6;
const ORPHAN_R = 7.2;
const FACT_SHELL_MIN = 0.95;
const FACT_SHELL_MAX = 1.55;
const DEFAULT_YAW = 0.5;
const DEFAULT_PITCH = 0.42;
const PITCH_MIN = -0.9;
const PITCH_MAX = 1.25;
const ZOOM_MIN = 0.45;
const ZOOM_MAX = 2.2;
const SLOW_FRAME_MS = 95;
const SLOW_WINDOW_MS = 8000;
const BATTERY_FLOOR = 0.30;
const ORBIT_SPEED = 0.07;
// v39: cinematic Auto-Orbit. A calm camera yaw (about 70s per revolution) with a slow pitch
// breath around the current tilt; it eases in so toggling on never jolts the view.
const AUTO_ORBIT_SPEED = 0.09;
const AUTO_ORBIT_EASE = 1.6;
const AUTO_ORBIT_PITCH_AMP = 0.05;
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const KIND_SCALE = [0.30, 0.36, 0.11];   // block, episode, fact
const KIND_GLOW = [1.15, 0.95, 0.42];

function glowTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(32, 32, 1, 32, 32, 32);
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.25, "rgba(255,255,255,0.55)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function ringTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  g.strokeStyle = "rgba(255,255,255,0.95)";
  g.shadowColor = "rgba(255,240,200,0.9)";
  g.shadowBlur = 10;
  g.lineWidth = 5;
  g.beginPath();
  g.arc(64, 64, 46, 0, Math.PI * 2);
  g.stroke();
  g.shadowBlur = 0;
  g.lineWidth = 1.5;
  g.strokeStyle = "rgba(255,255,255,0.45)";
  g.beginPath();
  g.arc(64, 64, 56, 0, Math.PI * 2);
  g.stroke();
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/* Per-instance spotlight: aSpot in [0,1] is alpha, (1,2] is alpha 1 plus a champagne-gold mix. */
function spotPatch(mat, uGold) {
  const prev = mat.onBeforeCompile;
  mat.transparent = true;
  mat.onBeforeCompile = (shader, r) => {
    if (typeof prev === "function") prev.call(mat, shader, r);
    shader.uniforms.uSpotGold = uGold;
    shader.vertexShader = "attribute float aSpot;\nvarying float vSpot;\n" + shader.vertexShader.replace(
      "#include <begin_vertex>",
      "#include <begin_vertex>\n vSpot = aSpot;",
    );
    shader.fragmentShader = "uniform vec3 uSpotGold;\nvarying float vSpot;\n" + shader.fragmentShader.replace(
      "#include <dithering_fragment>",
      "#include <dithering_fragment>\n float spotGold = clamp(vSpot - 1.0, 0.0, 1.0);\n gl_FragColor.rgb = mix(gl_FragColor.rgb, uSpotGold * 1.25, spotGold * 0.85);\n gl_FragColor.a *= clamp(vSpot, 0.0, 1.0);",
    );
  };
  mat.customProgramCacheKey = () => "cavalier-mem-spot-v32";
}

function parseTs(ts) {
  if (!ts) return NaN;
  const ms = Date.parse(ts);
  return Number.isFinite(ms) ? ms : NaN;
}

/**
 * start({ wrap, labels, graph, mobile, reducedMotion, onSelect, onReady, onFallback })
 *   -> { dispose, setActive(bool), resetView(), setGraph(graph), setTime(ms|null),
 *        setSelected(id), counts(), setAutoOrbit(bool), isAutoOrbit() }
 * v39: opts.onOrbitEnd() fires when Auto-Orbit stops on its own (drag, zoom, node click,
 * Reset View or reduced motion), so the toolbar toggle can un-press.
 * Never throws: setup failures route to onFallback(reason).
 */
export function start(opts) {
  const wrap = opts.wrap;
  const noop = () => {};
  const onSelect = typeof opts.onSelect === "function" ? opts.onSelect : noop;
  const onReady = typeof opts.onReady === "function" ? opts.onReady : noop;
  const onFallback = typeof opts.onFallback === "function" ? opts.onFallback : noop;
  const onOrbitEnd = typeof opts.onOrbitEnd === "function" ? opts.onOrbitEnd : noop;
  const motion = !opts.reducedMotion;
  const reducedNow = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  let disposed = false;
  let fellBack = false;
  let renderer = null;
  let rafId = 0;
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
    zoom: 1, zoomT: 1,
    dragging: false, dragId: -1, lastX: 0, lastY: 0, moved: 0,
    hover: -1, selected: -1, timeMs: null,
    camK: CAM_K, spotIds: null, spotOn: false, spotHome: null, pulse: 0.5, ringOp: 0,
    // v35: legend category filter ("" = all). Composes with the search spotlight and scrubber.
    category: "",
    // v39: cinematic Auto-Orbit (orbitW eases 0..1 so the spin fades in).
    orbit: false, orbitW: 0, orbitT: 0,
  };

  function endOrbit(notify) {
    if (!live.orbit) return;
    live.orbit = false;
    live.orbitW = 0;
    if (notify) { try { onOrbitEnd(); } catch (_) {} }
  }

  /* Graph state (rebuilt by setGraph; never touched per frame except typed arrays). */
  let G = null;

  const api = {
    dispose() {
      if (disposed) return;
      disposed = true;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
      while (cleanups.length) { try { cleanups.pop()(); } catch (_) {} }
      disposeGraph();
      disposables.forEach((d) => { try { d.dispose(); } catch (_) {} });
      disposables.length = 0;
      if (renderer) {
        try { renderer.dispose(); renderer.forceContextLoss(); } catch (_) {}
        const el = renderer.domElement;
        if (el && el.parentNode) el.parentNode.removeChild(el);
        renderer = null;
      }
      if (pill && pill.parentNode) pill.parentNode.removeChild(pill);
    },
    setActive(on) { live.active = !!on; if (live.active) wake(); else sleep(); },
    resetView() {
      endOrbit(true);
      live.yawT = DEFAULT_YAW; live.pitchT = DEFAULT_PITCH; live.zoomT = 1;
      live.camK = CAM_K; live.spotHome = null;
      wake();
    },
    setGraph(graph) { if (!disposed) { buildGraph(graph); wake(); } },
    setTime(ms) {
      live.timeMs = Number.isFinite(ms) ? ms : null;
      applyTime();
      wake();
    },
    /* v32: ids ranked best first (null clears). Returns how many stars are spotlighted. */
    setSpotlight(ids, focus = true) {
      if (disposed) return 0;
      live.spotIds = Array.isArray(ids) ? ids.slice(0, 400) : null;
      const n = applySpot(focus !== false);
      wake();
      return n;
    },
    spotlightCount() { return G && live.spotOn ? G.spotOrder.length : 0; },
    /* v35: legend category filter: block | episode | fact | superseded ("" clears). */
    setCategoryFilter(cat) {
      if (disposed) return;
      live.category = MEM_CATEGORIES.indexOf(cat) >= 0 ? cat : "";
      applyDimTargets();
      wake();
    },
    setSelected(id) {
      live.selected = G && id && G.index.has(id) ? G.index.get(id) : -1;
      wake();
    },
    counts() { return G ? { shown: G.shown, total: G.n } : { shown: 0, total: 0 }; },
    /* v39: cinematic Auto-Orbit. Returns the applied state (false under reduced motion). */
    setAutoOrbit(on) {
      if (disposed) return false;
      if (!on || !motion || reducedNow()) { endOrbit(false); return false; }
      if (live.orbit) return true;
      live.orbit = true;
      live.orbitW = 0;
      live.orbitT = 0;
      live.camK = CAM_K;
      wake();
      return true;
    },
    isAutoOrbit() { return live.orbit; },
  };

  if (!wrap) { fallback("no-host"); return api; }

  /* ---------- Renderer ---------- */
  const canvas = document.createElement("canvas");
  canvas.className = "mem-3d-canvas";
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "3D Thaladex memory constellation: blocks, episodes and facts");
  try {
    renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
  } catch (_) { renderer = null; }
  if (!renderer || !renderer.getContext()) { fallback("webgl-unavailable"); return api; }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, opts.mobile ? 1.5 : 2));
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  wrap.insertBefore(canvas, wrap.firstChild);

  const labelRoot = opts.labels || wrap;
  const pill = document.createElement("div");
  pill.className = "mem-hover-pill mono";
  pill.setAttribute("aria-hidden", "true");
  labelRoot.appendChild(pill);
  let pillShown = false;
  let pillFor = -1;

  const onLost = (e) => { e.preventDefault(); fallback("webgl-context-lost"); };
  canvas.addEventListener("webglcontextlost", onLost);
  cleanups.push(() => canvas.removeEventListener("webglcontextlost", onLost));

  /* ---------- Scene + lighting ---------- */
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 120);
  let camDist = 17;
  scene.add(new THREE.AmbientLight(0xffffff, 0.5));
  const key = new THREE.DirectionalLight(COL.champagneSoft, 2.0);
  key.position.set(-5, 8, 7);
  scene.add(key);
  const rim = new THREE.DirectionalLight(COL.champagne, 1.3);
  rim.position.set(6, 2, -8);
  scene.add(rim);
  const under = new THREE.PointLight(COL.roseDeep, 16, 22, 1.6);
  under.position.set(0, -3, 0);
  scene.add(under);

  const glowTex = track(glowTexture());
  const C = {
    champagne: new THREE.Color(COL.champagne),
    rose: new THREE.Color(COL.rose),
    emerald: new THREE.Color(COL.emerald),
    amber: new THREE.Color(COL.amber),
    ivory: new THREE.Color(COL.ivory),
    soft: new THREE.Color(COL.champagneSoft),
    roseDeep: new THREE.Color(COL.roseDeep),
    gold: new THREE.Color(COL.gold),
  };
  const uGold = { value: C.gold };
  const guideMats = [];

  /* Faint orbit guides (static, built once). */
  function ring(r, opacity) {
    const pts = [];
    for (let i = 0; i <= 128; i++) {
      const a = (i / 128) * Math.PI * 2;
      pts.push(new THREE.Vector3(Math.cos(a) * r, 0, Math.sin(a) * r));
    }
    const geo = track(new THREE.BufferGeometry().setFromPoints(pts));
    const mat = track(new THREE.LineBasicMaterial({ color: COL.champagne, transparent: true, opacity, depthWrite: false }));
    guideMats.push(mat);
    scene.add(new THREE.Line(geo, mat));
  }
  ring(BLOCK_R, 0.16);
  ring(EPISODE_R, 0.09);

  /* Selection marker: one glow sprite moved onto the selected node. */
  const markMat = track(new THREE.SpriteMaterial({
    map: glowTex, color: COL.champagneSoft, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending,
  }));
  const marker = new THREE.Sprite(markMat);
  marker.scale.setScalar(1.6);
  scene.add(marker);

  /* v32 spotlight halo rings: one additive Points draw over the matched stars. */
  const ringTex = track(ringTexture());
  const ringMat = track(new THREE.PointsMaterial({
    size: SPOT_RING_SIZE, map: ringTex, color: COL.gold, transparent: true, opacity: 0, depthWrite: false,
    blending: THREE.AdditiveBlending, sizeAttenuation: true,
  }));
  let ringGeo = null;
  let ringPts = null;

  /* Shared geometries + materials for the three kinds. */
  const geoBlock = track(new THREE.IcosahedronGeometry(1, 1));
  const geoEpisode = track(new THREE.OctahedronGeometry(1, 0));
  const geoFact = track(new THREE.IcosahedronGeometry(1, 0));
  const matBlock = track(new THREE.MeshStandardMaterial({
    color: COL.champagne, emissive: COL.champagne, emissiveIntensity: 0.55, metalness: 0.55, roughness: 0.32,
  }));
  const matEpisode = track(new THREE.MeshStandardMaterial({
    color: COL.rose, emissive: COL.roseDeep, emissiveIntensity: 0.6, metalness: 0.4, roughness: 0.28, flatShading: true,
  }));
  const matFact = track(new THREE.MeshStandardMaterial({
    color: 0xffffff, emissive: 0x000000, metalness: 0.1, roughness: 0.5,
  }));
  // Fact emissive follows the per-instance color so emerald / amber points read crisp.
  matFact.onBeforeCompile = (shader) => {
    shader.fragmentShader = shader.fragmentShader.replace(
      "#include <emissivemap_fragment>",
      "#include <emissivemap_fragment>\n#ifdef USE_COLOR\n totalEmissiveRadiance += vColor.rgb * 0.75;\n#endif",
    );
  };

  spotPatch(matBlock, uGold);
  spotPatch(matEpisode, uGold);
  spotPatch(matFact, uGold);

  /* Preallocated per-frame temporaries (zero allocations inside frame()). */
  const tmpM = new THREE.Matrix4();
  const tmpQ = new THREE.Quaternion();
  const tmpS = new THREE.Vector3();
  const tmpP = new THREE.Vector3();
  const Y_AXIS = new THREE.Vector3(0, 1, 0);
  const origin = new THREE.Vector3(0, 0, 0);

  function disposeGraph() {
    if (!G) return;
    for (const o of G.objects) {
      scene.remove(o);
      try { if (o.geometry && o.geometry !== geoBlock && o.geometry !== geoEpisode && o.geometry !== geoFact) o.geometry.dispose(); } catch (_) {}
      try { if (o.isInstancedMesh) o.dispose(); } catch (_) {}
      try { if (o.material && o.material !== matBlock && o.material !== matEpisode && o.material !== matFact && o.material !== ringMat) o.material.dispose(); } catch (_) {}
    }
    ringGeo = null;
    ringPts = null;
    G = null;
  }

  function buildGraph(graph) {
    const selId = G && live.selected >= 0 ? G.nodes[live.selected].id : "";
    disposeGraph();
    live.hover = -1;
    pillFor = -1;
    const raw = graph && Array.isArray(graph.nodes) ? graph.nodes : [];
    const nodes = raw.filter((n) => n && n.id && (n.kind === "block" || n.kind === "episode" || n.kind === "fact"));
    const n = nodes.length;
    const index = new Map();
    nodes.forEach((nd, i) => index.set(nd.id, i));

    const kind = new Uint8Array(n);            // 0 block, 1 episode, 2 fact
    const slot = new Int32Array(n);            // instance index inside its kind mesh
    const parent = new Int32Array(n).fill(-1); // fact -> episode node index
    const base = new Float32Array(n * 3);      // rest position (episode / block / orphan)
    const off = new Float32Array(n * 3);       // fact offset from parent before orbit spin
    const pos = new Float32Array(n * 3);       // current world position
    const born = new Float64Array(n);
    const until = new Float64Array(n);
    const superseded = new Uint8Array(n);
    const vis = new Float32Array(n);
    const visT = new Float32Array(n);
    const amber = new Uint8Array(n);       // 1 = fact drawn as superseded at the current time
    const blocks = [], eps = [], facts = [];

    nodes.forEach((nd, i) => {
      kind[i] = nd.kind === "block" ? 0 : nd.kind === "episode" ? 1 : 2;
      born[i] = parseTs(nd.valid_from);
      until[i] = parseTs(nd.valid_until);
      superseded[i] = nd.status && nd.status !== "active" ? 1 : 0;
      if (kind[i] === 0) { slot[i] = blocks.length; blocks.push(i); }
      else if (kind[i] === 1) { slot[i] = eps.length; eps.push(i); }
      else { slot[i] = facts.length; facts.push(i); }
    });

    // Blocks: inner halo.
    blocks.forEach((i, k) => {
      const a = (k / Math.max(1, blocks.length)) * Math.PI * 2 + 0.3;
      base[i * 3] = Math.cos(a) * BLOCK_R;
      base[i * 3 + 1] = Math.sin(k * 1.7) * 0.18;
      base[i * 3 + 2] = Math.sin(a) * BLOCK_R;
    });
    // Episodes: mid orbit, alternating gentle lift.
    eps.forEach((i, k) => {
      const a = (k / Math.max(1, eps.length)) * Math.PI * 2 + 0.9;
      base[i * 3] = Math.cos(a) * EPISODE_R;
      base[i * 3 + 1] = (k % 2 ? -1 : 1) * Math.min(0.7, 0.25 * eps.length);
      base[i * 3 + 2] = Math.sin(a) * EPISODE_R;
    });
    // Facts: Fibonacci shells around their parent episode; orphans on the outer ring.
    const perEp = new Map();
    for (const i of facts) {
      const eid = nodes[i].episode_id;
      const pi = eid !== null && eid !== undefined ? index.get(`ep:${eid}`) : undefined;
      if (pi !== undefined) {
        parent[i] = pi;
        if (!perEp.has(pi)) perEp.set(pi, []);
        perEp.get(pi).push(i);
      }
    }
    perEp.forEach((list) => {
      const m = list.length;
      const shell = Math.min(FACT_SHELL_MAX, FACT_SHELL_MIN + m * 0.02);
      list.forEach((i, k) => {
        const y = 1 - (2 * (k + 0.5)) / m;
        const r = Math.sqrt(Math.max(0, 1 - y * y));
        const th = GOLDEN * k;
        off[i * 3] = Math.cos(th) * r * shell;
        off[i * 3 + 1] = y * shell * 0.8;
        off[i * 3 + 2] = Math.sin(th) * r * shell;
      });
    });
    const orphans = facts.filter((i) => parent[i] < 0);
    orphans.forEach((i, k) => {
      const a = (k / Math.max(1, orphans.length)) * Math.PI * 2;
      base[i * 3] = Math.cos(a) * ORPHAN_R;
      base[i * 3 + 1] = Math.sin(k * 2.3) * 0.5;
      base[i * 3 + 2] = Math.sin(a) * ORPHAN_R;
    });

    const objects = [];
    function mesh(geo, mat, count) {
      const m = new THREE.InstancedMesh(geo, mat, Math.max(1, count));
      m.count = count;
      m.frustumCulled = false;
      m.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      scene.add(m);
      objects.push(m);
      return m;
    }
    const mBlock = mesh(geoBlock, matBlock, blocks.length);
    const mEp = mesh(geoEpisode, matEpisode, eps.length);
    const mFact = mesh(geoFact, matFact, facts.length);
    for (let k = 0; k < facts.length; k++) mFact.setColorAt(k, C.emerald);
    if (mFact.instanceColor) mFact.instanceColor.setUsage(THREE.DynamicDrawUsage);
    const meshes = [mBlock, mEp, mFact];
    const members = [blocks, eps, facts];
    // v32: per-instance spotlight attribute on each shared kind geometry.
    const spotAttrs = [geoBlock, geoEpisode, geoFact].map((geo, k) => {
      const a = new THREE.InstancedBufferAttribute(new Float32Array(Math.max(1, members[k].length)).fill(1), 1);
      a.setUsage(THREE.DynamicDrawUsage);
      geo.setAttribute("aSpot", a);
      return a;
    });

    // Glow halos: one additive Points draw for every node.
    const gGeo = new THREE.BufferGeometry();
    const gPos = new THREE.BufferAttribute(pos, 3).setUsage(THREE.DynamicDrawUsage);
    const gCol = new THREE.BufferAttribute(new Float32Array(n * 3), 3).setUsage(THREE.DynamicDrawUsage);
    gGeo.setAttribute("position", gPos);
    gGeo.setAttribute("color", gCol);
    const gMat = new THREE.PointsMaterial({
      size: 0.95, map: glowTex, vertexColors: true, transparent: true, depthWrite: false,
      blending: THREE.AdditiveBlending, sizeAttenuation: true,
    });
    const glow = new THREE.Points(gGeo, gMat);
    glow.frustumCulled = false;
    scene.add(glow);
    objects.push(glow);

    // Edges: single LineSegments draw call.
    const edgeList = [];
    for (const e of (graph && Array.isArray(graph.edges) ? graph.edges : [])) {
      const a = index.get(e && e.source);
      const b = index.get(e && e.target);
      if (a !== undefined && b !== undefined) edgeList.push(a, b);
    }
    const ne = edgeList.length / 2;
    const ePos = new THREE.BufferAttribute(new Float32Array(Math.max(1, ne) * 6), 3).setUsage(THREE.DynamicDrawUsage);
    const eCol = new THREE.BufferAttribute(new Float32Array(Math.max(1, ne) * 6), 3).setUsage(THREE.DynamicDrawUsage);
    const eGeo = new THREE.BufferGeometry();
    eGeo.setAttribute("position", ePos);
    eGeo.setAttribute("color", eCol);
    eGeo.setDrawRange(0, ne * 2);
    const eMat = new THREE.LineBasicMaterial({
      vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    const lines = new THREE.LineSegments(eGeo, eMat);
    lines.frustumCulled = false;
    scene.add(lines);
    objects.push(lines);

    // v32: spotlight halo rings (positions rewritten only while a spotlight is on).
    ringGeo = new THREE.BufferGeometry();
    const rPos = new THREE.BufferAttribute(new Float32Array(Math.max(1, n) * 3), 3).setUsage(THREE.DynamicDrawUsage);
    ringGeo.setAttribute("position", rPos);
    ringGeo.setDrawRange(0, 0);
    ringPts = new THREE.Points(ringGeo, ringMat);
    ringPts.frustumCulled = false;
    ringPts.renderOrder = 2;
    scene.add(ringPts);
    objects.push(ringPts);

    G = {
      n, nodes, index, kind, slot, parent, base, off, pos, born, until, superseded, vis, visT,
      amber, meshes, members, mFact, gPos, gCol, ePos, eCol, edges: Int32Array.from(edgeList), ne,
      objects, shown: 0,
      spotAttrs, rPos, spot: new Uint8Array(n), spotOrder: [],
      dim: new Float32Array(n).fill(1), dimT: new Float32Array(n).fill(1),
      lit: new Float32Array(n), litT: new Float32Array(n),
    };
    live.selected = selId && index.has(selId) ? index.get(selId) : -1;
    applyTime();
    applySpot(false);
    vis.set(visT); // first paint lands directly; later scrubs fade.
    G.dim.set(G.dimT);
    G.lit.set(G.litT);
    updatePositions(0);
    writeBuffers();
  }

  /* v32: resolve spotlight ids onto the graph, set dim / gold targets, optionally aim the orbit. */
  function applySpot(focus) {
    if (!G) return 0;
    G.spot.fill(0);
    const order = [];
    if (live.spotIds) {
      for (const id of live.spotIds) {
        const i = G.index.get(id);
        if (i !== undefined && !G.spot[i]) { G.spot[i] = 1; order.push(i); }
      }
    }
    G.spotOrder = order;
    const on = order.length > 0;
    live.spotOn = on;
    applyDimTargets();
    if (focus) {
      if (on) {
        if (!live.spotHome) live.spotHome = { yaw: live.yawT, pitch: live.pitchT, zoom: live.zoomT };
        aimAt(order[0]);
      } else if (live.spotHome) {
        live.camK = motion ? CAM_K_SPOT : 20;
        live.yawT = live.spotHome.yaw; live.pitchT = live.spotHome.pitch; live.zoomT = live.spotHome.zoom;
        live.spotHome = null;
      }
    }
    return order.length;
  }

  /* v35: category membership uses the time-aware tone, so "Superseded" follows the scrubber. */
  function catMatch(i) {
    const c = live.category;
    if (!c) return true;
    const k = G.kind[i];
    if (c === "block") return k === 0;
    if (c === "episode") return k === 1;
    if (c === "fact") return k === 2 && !G.amber[i];
    if (c === "superseded") return k === 2 && G.amber[i] === 1;
    return true;
  }
  /* Search spotlight and legend filter compose: a star stays bright only if it passes both. */
  function applyDimTargets() {
    if (!G) return;
    const on = live.spotOn;
    for (let i = 0; i < G.n; i++) {
      const inCat = catMatch(i);
      G.dimT[i] = (on && !G.spot[i]) || !inCat ? SPOT_DIM : 1;
      G.litT[i] = on && G.spot[i] && inCat ? 1 : 0;
    }
  }

  /* Ease the orbit so the top match swings to the front, a little closer. */
  function aimAt(i) {
    const x = G.pos[i * 3], y = G.pos[i * 3 + 1], z = G.pos[i * 3 + 2];
    const r = Math.hypot(x, z);
    if (r > 0.05) {
      const d = Math.atan2(x, z) - live.yawT;
      live.yawT += Math.atan2(Math.sin(d), Math.cos(d));
    }
    live.pitchT = Math.max(PITCH_MIN, Math.min(PITCH_MAX, 0.28 + Math.atan2(y, Math.max(1, r)) * 0.6));
    live.zoomT = Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, r > 5 ? 0.88 : 0.78));
    live.camK = motion ? CAM_K_SPOT : 20;
  }

  /* Recompute per-node reveal targets and fact tones for the current scrub time. */
  function applyTime() {
    if (!G) return;
    const t = live.timeMs;
    let shown = 0;
    for (let i = 0; i < G.n; i++) {
      let v = 1;
      let tone = G.superseded[i] === 1;
      if (t !== null) {
        const b = G.born[i];
        if (Number.isFinite(b) && b > t) v = 0;
        const u = G.until[i];
        if (G.kind[i] === 2 && v) {
          if (Number.isFinite(u)) {
            if (u <= t) v = 0;          // superseded by this point in time
            else tone = false;          // still valid at t
          }
        }
      }
      G.visT[i] = v;
      if (v) shown++;
      G.amber[i] = G.kind[i] === 2 && tone ? 1 : 0;
      if (G.kind[i] === 2) G.mFact.setColorAt(G.slot[i], tone ? C.amber : C.emerald);
    }
    if (G.mFact.instanceColor) G.mFact.instanceColor.needsUpdate = true;
    G.shown = shown;
    if (live.category) applyDimTargets();
  }

  function updatePositions(secs) {
    const { n, kind, parent, base, off, pos } = G;
    const spin = motion ? secs * ORBIT_SPEED : 0;
    for (let i = 0; i < n; i++) {
      const p = parent[i];
      const j = i * 3;
      if (kind[i] === 2 && p >= 0) {
        const a = spin * (1 + (p % 3) * 0.25);
        const c = Math.cos(a), s = Math.sin(a);
        const ox = off[j], oz = off[j + 2];
        pos[j] = base[p * 3] + ox * c - oz * s;
        pos[j + 1] = base[p * 3 + 1] + off[j + 1];
        pos[j + 2] = base[p * 3 + 2] + ox * s + oz * c;
      } else {
        pos[j] = base[j]; pos[j + 1] = base[j + 1]; pos[j + 2] = base[j + 2];
      }
    }
  }

  function writeBuffers() {
    const { n, kind, slot, pos, vis, meshes, gCol, ePos, eCol, edges, ne, amber, dim, lit, spotAttrs } = G;
    const gc = gCol.array;
    const pulse = live.pulse;
    for (let i = 0; i < n; i++) {
      const j = i * 3;
      const k = kind[i];
      const v = vis[i];
      const dm = dim[i];
      const lt = lit[i];
      spotAttrs[k].array[slot[i]] = Math.min(1, dm) + lt;
      const hov = live.hover === i ? 1.35 : 1;
      const sel = live.selected === i ? 1.25 : 1;
      const sc = KIND_SCALE[k] * v * hov * sel;
      tmpP.set(pos[j], pos[j + 1], pos[j + 2]);
      tmpS.set(sc, sc, sc);
      if (k === 1) tmpQ.setFromAxisAngle(Y_AXIS, 0.4 + i * 0.7);  // facet each episode hub differently
      else tmpQ.identity();
      tmpM.compose(tmpP, tmpQ, tmpS);
      meshes[k].setMatrixAt(slot[i], tmpM);
      const tone = k === 0 ? C.champagne : k === 1 ? C.rose : amber[i] ? C.amber : C.emerald;
      const gl = KIND_GLOW[k] * v * (hov > 1 || sel > 1 ? 1.6 : 1) * (amber[i] && !lt ? 0.55 : 1) * dm * (1 + lt * (0.55 + 0.45 * pulse));
      const tr = tone.r + (C.gold.r - tone.r) * lt;
      const tg = tone.g + (C.gold.g - tone.g) * lt;
      const tb = tone.b + (C.gold.b - tone.b) * lt;
      gc[j] = tr * gl; gc[j + 1] = tg * gl; gc[j + 2] = tb * gl;
    }
    for (let m = 0; m < 3; m++) {
      meshes[m].instanceMatrix.needsUpdate = true;
      spotAttrs[m].needsUpdate = true;
    }
    G.gPos.needsUpdate = true;
    gCol.needsUpdate = true;
    const ep = ePos.array, ec = eCol.array;
    for (let e = 0; e < ne; e++) {
      const a = edges[e * 2], b = edges[e * 2 + 1];
      const o = e * 6;
      ep[o] = pos[a * 3]; ep[o + 1] = pos[a * 3 + 1]; ep[o + 2] = pos[a * 3 + 2];
      ep[o + 3] = pos[b * 3]; ep[o + 4] = pos[b * 3 + 1]; ep[o + 5] = pos[b * 3 + 2];
      const hi = live.selected === a || live.selected === b || live.hover === b ? 2.4 : 1;
      const w = Math.min(vis[a], vis[b]) * 0.22 * hi * Math.min(dim[a], dim[b]);
      const tb = amber[b] ? C.amber : C.emerald;
      ec[o] = C.rose.r * w; ec[o + 1] = C.rose.g * w; ec[o + 2] = C.rose.b * w;
      ec[o + 3] = tb.r * w; ec[o + 4] = tb.g * w; ec[o + 5] = tb.b * w;
    }
    ePos.needsUpdate = true;
    eCol.needsUpdate = true;
  }

  /* ---------- Size ---------- */
  function resize() {
    const w = Math.max(120, Math.round(wrap.clientWidth || 600));
    const h = Math.max(160, Math.round(wrap.clientHeight || 400));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camDist = Math.max(15, 9.2 / (Math.tan((camera.fov * Math.PI) / 360) * Math.min(1.4, camera.aspect)));
    camera.updateProjectionMatrix();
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

  /* ---------- Pointer: damped orbit drag, wheel zoom, hover, click ---------- */
  const raycaster = new THREE.Raycaster();
  const ndc = new THREE.Vector2();
  const hits = [];

  function pickAt(clientX, clientY) {
    if (!G) return -1;
    const r = canvas.getBoundingClientRect();
    if (!r.width || !r.height) return -1;
    ndc.set(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
    raycaster.setFromCamera(ndc, camera);
    hits.length = 0;
    for (const m of G.meshes) { m.boundingSphere = null; m.boundingBox = null; }
    raycaster.intersectObjects(G.meshes, false, hits);
    for (const h of hits) {
      const k = G.meshes.indexOf(h.object);
      const i = G.members[k][h.instanceId];
      if (i !== undefined && G.vis[i] > 0.5) return i;
    }
    return -1;
  }

  function setHover(i) {
    if (i === live.hover) return;
    live.hover = i;
    canvas.style.cursor = i >= 0 ? "pointer" : live.dragging ? "grabbing" : "grab";
    wake();
  }

  const onDown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    live.dragging = true;
    live.dragId = e.pointerId;
    live.lastX = e.clientX; live.lastY = e.clientY; live.moved = 0;
    try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    canvas.style.cursor = "grabbing";
    live.camK = CAM_K;
  };
  const onMove = (e) => {
    if (live.dragging && e.pointerId === live.dragId) {
      const dx = e.clientX - live.lastX;
      const dy = e.clientY - live.lastY;
      live.lastX = e.clientX; live.lastY = e.clientY;
      live.moved += Math.abs(dx) + Math.abs(dy);
      if (live.moved > 4) {
        endOrbit(true);   // v39: a drag hands the camera back
        live.yawT -= dx * 0.0085;
        live.pitchT = Math.max(PITCH_MIN, Math.min(PITCH_MAX, live.pitchT + dy * 0.006));
        if (live.hover >= 0) setHover(-1);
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
      const i = pickAt(e.clientX, e.clientY);
      if (i >= 0) endOrbit(true);   // v39: a node click ends Auto-Orbit
      live.selected = i;
      try { onSelect(i >= 0 ? G.nodes[i].id : ""); } catch (_) {}
      wake();
    }
    canvas.style.cursor = live.hover >= 0 ? "pointer" : "grab";
  };
  const onCancel = () => { live.dragging = false; canvas.style.cursor = "grab"; };
  const onLeave = () => { if (!live.dragging) setHover(-1); };
  const onWheel = (e) => {
    e.preventDefault();
    endOrbit(true);   // v39: a zoom ends Auto-Orbit
    const f = Math.exp(Math.max(-0.5, Math.min(0.5, e.deltaY * 0.0012)));
    live.zoomT = Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, live.zoomT * f));
    live.camK = CAM_K;
    wake();
  };
  canvas.style.cursor = "grab";
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("pointercancel", onCancel);
  canvas.addEventListener("pointerleave", onLeave);
  canvas.addEventListener("wheel", onWheel, { passive: false });
  cleanups.push(() => {
    canvas.removeEventListener("pointerdown", onDown);
    canvas.removeEventListener("pointermove", onMove);
    canvas.removeEventListener("pointerup", onUp);
    canvas.removeEventListener("pointercancel", onCancel);
    canvas.removeEventListener("pointerleave", onLeave);
    canvas.removeEventListener("wheel", onWheel);
  });

  /* ---------- Visibility + battery ---------- */
  const onVis = () => { if (document.hidden) sleep(); else wake(); };
  document.addEventListener("visibilitychange", onVis);
  cleanups.push(() => document.removeEventListener("visibilitychange", onVis));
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

  /* ---------- Hover pill (projected HTML, text set only when the target changes) ---------- */
  function layoutPill() {
    const i = live.hover;
    if (!G || i < 0 || G.vis[i] < 0.5) {
      if (pillShown) { pill.classList.remove("is-on"); pillShown = false; }
      return;
    }
    if (pillFor !== i) {
      const nd = G.nodes[i];
      const tag = nd.kind === "block" ? "Block" : nd.kind === "episode" ? "Episode" : (G.amber[i] ? "Superseded" : "Fact");
      pill.textContent = `${tag} · ${String(nd.label || nd.id).slice(0, 64)}`;
      pill.setAttribute("data-kind", nd.kind);
      pillFor = i;
    }
    tmpP.set(G.pos[i * 3], G.pos[i * 3 + 1], G.pos[i * 3 + 2]).project(camera);
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const x = (tmpP.x * 0.5 + 0.5) * w;
    const y = (-tmpP.y * 0.5 + 0.5) * h;
    pill.style.transform = `translate(${Math.round(x)}px, ${Math.round(y - 26)}px) translate(-50%, -100%)`;
    if (!pillShown) { pill.classList.add("is-on"); pillShown = true; }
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
    let animating = false;

    // v39: Auto-Orbit nudges the camera targets; the usual damping keeps the glide smooth.
    if (live.orbit) {
      if (!motion) endOrbit(true);
      else {
        live.orbitW = Math.min(1, live.orbitW + dt / AUTO_ORBIT_EASE);
        const w = live.orbitW * live.orbitW * (3 - 2 * live.orbitW);
        const prevBreath = Math.sin(live.orbitT * 0.21);
        live.orbitT += dt * w;
        live.yawT += AUTO_ORBIT_SPEED * w * dt;
        // Relative pitch breath, so a Recall spotlight framing still holds while orbiting.
        live.pitchT = Math.max(PITCH_MIN, Math.min(PITCH_MAX,
          live.pitchT + AUTO_ORBIT_PITCH_AMP * (Math.sin(live.orbitT * 0.21) - prevBreath)));
        animating = true;
      }
    }

    const ck = live.camK;
    live.yaw = damp(live.yaw, live.yawT, ck, dt);
    live.pitch = damp(live.pitch, live.pitchT, ck, dt);
    live.zoom = damp(live.zoom, live.zoomT, ck + 1, dt);
    if (Math.abs(live.yaw - live.yawT) > 1e-4 || Math.abs(live.pitch - live.pitchT) > 1e-4 || Math.abs(live.zoom - live.zoomT) > 1e-4) animating = true;
    const d = camDist * live.zoom;
    const cp = Math.cos(live.pitch);
    camera.position.set(d * cp * Math.sin(live.yaw), d * Math.sin(live.pitch), d * cp * Math.cos(live.yaw));
    camera.lookAt(origin);

    if (G && G.n) {
      for (let i = 0; i < G.n; i++) {
        const v = G.vis[i], vt = G.visT[i];
        if (v !== vt) {
          const nv = damp(v, vt, 6, dt);
          G.vis[i] = Math.abs(nv - vt) < 0.004 ? vt : nv;
          animating = true;
        }
      }
      // v32 spotlight: ease dim / gold toward targets, pulse while a spotlight is on.
      for (let i = 0; i < G.n; i++) {
        const d0 = G.dim[i], dT = G.dimT[i];
        if (d0 !== dT) {
          const nd = damp(d0, dT, 5, dt);
          G.dim[i] = Math.abs(nd - dT) < 0.004 ? dT : nd;
          animating = true;
        }
        const l0 = G.lit[i], lT = G.litT[i];
        if (l0 !== lT) {
          const nl = damp(l0, lT, 5, dt);
          G.lit[i] = Math.abs(nl - lT) < 0.004 ? lT : nl;
          animating = true;
        }
      }
      live.pulse = live.spotOn && motion ? 0.5 + 0.5 * Math.sin(secs * 2.6) : 0.5;
      if (live.spotOn && motion) animating = true;
      if (motion) animating = true;
      updatePositions(secs);
      writeBuffers();
      // Halo rings follow the visible matched stars.
      const ringT = live.spotOn ? 0.55 + 0.35 * live.pulse : 0;
      live.ringOp = damp(live.ringOp, ringT, 6, dt);
      if (Math.abs(live.ringOp - ringT) > 0.003) animating = true;
      if (ringGeo) {
        let m = 0;
        if (live.ringOp > 0.01) {
          const ra = G.rPos.array;
          for (let q = 0; q < G.spotOrder.length; q++) {
            const i = G.spotOrder[q];
            if (G.vis[i] < 0.5 || G.litT[i] < 0.5) continue;   // v35: no halo on category-dimmed stars
            ra[m * 3] = G.pos[i * 3]; ra[m * 3 + 1] = G.pos[i * 3 + 1]; ra[m * 3 + 2] = G.pos[i * 3 + 2];
            m++;
          }
          G.rPos.needsUpdate = true;
        }
        ringGeo.setDrawRange(0, m);
        ringMat.opacity = live.ringOp;
        ringMat.size = SPOT_RING_SIZE * (1 + 0.22 * live.pulse);
      }
      const s = live.selected;
      const mT = s >= 0 && G.vis[s] > 0.5 ? 0.85 : 0;
      if (s >= 0) {
        marker.position.set(G.pos[s * 3], G.pos[s * 3 + 1], G.pos[s * 3 + 2]);
        marker.scale.setScalar(G.kind[s] === 2 ? 0.9 : 1.7);
      }
      markMat.opacity = damp(markMat.opacity, mT, 8, dt);
      if (Math.abs(markMat.opacity - mT) > 0.003) animating = true;
    } else {
      markMat.opacity = 0;
    }

    renderer.render(scene, camera);
    layoutPill();
    if (!readyFired) { readyFired = true; try { onReady(); } catch (_) {} }
    if (animating && canRun()) rafId = requestAnimationFrame(frame);
    else { lastT = 0; slowSince = 0; }
  }

  resize();
  /* v28: live theme. Instance colors re-derive from C every rendered frame. */
  function applyTheme() {
    C.champagne.setHex(themeHex("accent", COL.champagne));
    C.soft.setHex(themeHex("accentSoft", COL.champagneSoft));
    C.rose.setHex(themeHex("auraLit", COL.rose));
    C.roseDeep.setHex(themeHex("aura", COL.roseDeep));
    key.color.copy(C.soft);
    rim.color.copy(C.champagne);
    under.color.copy(C.roseDeep);
    for (let i = 0; i < guideMats.length; i++) guideMats[i].color.copy(C.champagne);
    markMat.color.copy(C.soft);
    matBlock.color.copy(C.champagne);
    matBlock.emissive.copy(C.champagne);
    matEpisode.color.copy(C.rose);
    matEpisode.emissive.copy(C.roseDeep);
    wake();
  }
  const onTheme = () => { if (!disposed) applyTheme(); };
  window.addEventListener("cavalier:theme", onTheme);
  cleanups.push(() => window.removeEventListener("cavalier:theme", onTheme));

  applyTheme();
  buildGraph(opts.graph || null);
  wake();
  return api;
}
