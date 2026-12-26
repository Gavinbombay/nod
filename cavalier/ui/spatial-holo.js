/*
 * Cavalier Optical Holo Table (v40, Pass 23; v41 HUD Director focus reticle): the 3D centerpiece of the Optical Holo Stage.
 * Lazily imported by js/holo-deck.js only when HUD Mode is "holo" (desktop >= 1180px) and
 * Spatial Mode is on. Otherwise the stage keeps its crisp SVG reticle + CSS node glyphs.
 *
 * Data honesty (F0): this file draws only the "holo model" holo-deck.js derives from the shared
 * fleetTopo snapshot (built from /api/status, /api/system, /api/fleet/jobs, /api/fleet/vitals).
 *   - Fan spin on each sculpted GPU card scales with that card's real util_pct (still at 0 / null).
 *   - The braided gold link ring and the P2P sync beam only animate while the linked cards are
 *     honestly co-computing (node.coCompute) or a real job is running on the rig.
 *   - Filament beads only travel while Diffuser reports a running or recent job on that lane.
 *   - Offline / stale nodes render dim slate and still. 0-GPU standby hosts never reach this file.
 * Friendly names only: no hostnames, worker ids or addresses are drawn here.
 *
 * Geometry: an orthographic camera maps one world unit per CSS pixel, and the whole scene is
 * modelled in compass-radius units (R = 1) under a root group scaled by the live radius, so the
 * HTML reticle, labels and VRAM gauge in holo-deck.js line up with every mesh exactly.
 *
 * v49 alive pass: breathing key / rim / fill light (uBreath), a resting Lissajous light drift,
 * three depth-layered mote groups with spring-damped pointer parallax (root itself never rotates),
 * and setPaused() fully cancels the rAF loop while the stage is tucked (Alt+1 / Alt+2).
 *
 * v41j lighting: fresnel rims use the camera view direction, and a soft pointer light (uLight)
 * puts a wide specular on the glass and GPU shrouds. root is never rotated, so the HTML labels
 * stay pixel-locked to the cages. Local rig cards grow a liquid VRAM column from real frac only.
 *
 * Guardrails: DPR capped at 1.5, frame loop sleeps while inactive (workspace expanded, tab
 * hidden), reduced motion renders single still frames on data change only, a frame-time
 * governor drops to a still frame (never a crash), context-loss fallback, and full dispose().
 */
import * as THREE from "/vendor/three.module.js?v=109";

const DPR_CAP = 1.5;
const SLOW_FRAME_MS = 95;
const SLOW_WINDOW_MS = 8000;
const TAU = Math.PI * 2;

function hexOf(v, fallback) { return typeof v === "number" && Number.isFinite(v) ? v : fallback; }

function glowTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  const grd = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grd.addColorStop(0, "rgba(255,255,255,1)");
  grd.addColorStop(0.18, "rgba(255,255,255,0.55)");
  grd.addColorStop(0.45, "rgba(255,255,255,0.16)");
  grd.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grd;
  g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

const FRESNEL_VERT = /* glsl */`
  varying vec3 vN;
  varying vec3 vView;
  void main() {
    vec4 worldPos = modelMatrix * vec4(position, 1.0);
    vN = normalize(mat3(modelMatrix) * normal);
    vView = normalize(cameraPosition - worldPos.xyz);
    gl_Position = projectionMatrix * viewMatrix * worldPos;
  }`;
const FRESNEL_FRAG = /* glsl */`
  uniform vec3 uColor;
  uniform float uPower;
  uniform float uBase;
  uniform float uGain;
  uniform vec2 uLight;
  uniform float uBreath;
  varying vec3 vN;
  varying vec3 vView;
  void main() {
    vec3 N = normalize(vN);
    vec3 V = normalize(vView);
    float f = 1.0 - abs(dot(N, V));
    // v49 breathing optics: rim gain, key specular and a soft counter fill all swell together.
    float rim = pow(clamp(f, 0.0, 1.0), uPower) * uGain * (0.93 + 0.14 * uBreath);
    float a = uBase + rim;
    vec3 L = normalize(vec3(uLight.x, uLight.y, 0.85));
    float spec = pow(max(dot(N, L), 0.0), 1.8) * (0.2 + 0.06 * uBreath);
    vec3 F = normalize(vec3(-uLight.x * 0.6, -0.55, 0.9));
    float fill = pow(max(dot(N, F), 0.0), 2.4) * 0.055;
    float sheen = pow(clamp(f, 0.0, 1.0), 5.0) * spec * 1.6;
    vec3 col = uColor * (a + spec * 0.85 + fill) + vec3(spec * 0.12 + sheen * 0.35);
    gl_FragColor = vec4(col, clamp(a + spec * 0.15 + fill * 0.5, 0.0, 1.0));
  }`;

/* ---------- v50 custom GLSL craft ----------
 * 1. CORE_*   volumetric Fresnel energy core on the NUC orb: layered flowing noise, a hot centre,
 *             rim glow and a breathing pulse whose rate and depth follow the NUC's real CPU / NPU load.
 * 2. RADAR_*  compass sweep ring with a glowing trail (screen-space polar maths, no derivatives).
 * 3. CONDUIT_* GPU-animated energy motes riding the quadratic conduit from the NUC to a node. The
 *             vertex shader evaluates the Bezier itself, so the CPU only writes a handful of uniforms.
 * 4. RIPPLE_* click shockwave rings.
 * All use plain GLSL ES 1.00 constructs (float literals, no derivatives) so they compile on WebGL1 and 2. */
const CORE_VERT = /* glsl */`
  varying vec3 vN;
  varying vec3 vView;
  varying vec3 vP;
  void main() {
    vP = position;
    vec4 worldPos = modelMatrix * vec4(position, 1.0);
    vN = normalize(mat3(modelMatrix) * normal);
    vView = normalize(cameraPosition - worldPos.xyz);
    gl_Position = projectionMatrix * viewMatrix * worldPos;
  }`;
const CORE_FRAG = /* glsl */`
  uniform vec3 uColA;
  uniform vec3 uColB;
  uniform float uTime;
  uniform float uPhase;
  uniform float uLoad;
  uniform float uAlive;
  varying vec3 vN;
  varying vec3 vView;
  varying vec3 vP;
  float hash3(vec3 p) {
    p = fract(p * 0.3183099 + vec3(0.1, 0.2, 0.3));
    p *= 17.0;
    return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
  }
  float vnoise(vec3 x) {
    vec3 i = floor(x);
    vec3 f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    float n000 = hash3(i);
    float n100 = hash3(i + vec3(1.0, 0.0, 0.0));
    float n010 = hash3(i + vec3(0.0, 1.0, 0.0));
    float n110 = hash3(i + vec3(1.0, 1.0, 0.0));
    float n001 = hash3(i + vec3(0.0, 0.0, 1.0));
    float n101 = hash3(i + vec3(1.0, 0.0, 1.0));
    float n011 = hash3(i + vec3(0.0, 1.0, 1.0));
    float n111 = hash3(i + vec3(1.0, 1.0, 1.0));
    return mix(mix(mix(n000, n100, f.x), mix(n010, n110, f.x), f.y),
               mix(mix(n001, n101, f.x), mix(n011, n111, f.x), f.y), f.z);
  }
  void main() {
    vec3 N = normalize(vN);
    vec3 V = normalize(vView);
    float ndv = clamp(abs(dot(N, V)), 0.0, 1.0);
    float fres = pow(1.0 - ndv, 2.2);
    // Flowing energy: two noise octaves advected in opposite directions through the volume.
    vec3 q = normalize(vP) * (3.2 + 2.0 * uLoad);
    float flow = 0.6 * vnoise(q + vec3(0.0, uTime * 0.55, uTime * 0.2))
               + 0.4 * vnoise(q * 2.1 - vec3(uTime * 0.4, 0.0, uTime * 0.3));
    float pulse = 0.5 + 0.5 * sin(uPhase);
    float depthAmp = 0.35 + 0.65 * uLoad;
    float hot = pow(ndv, 3.0) * (0.55 + 0.45 * pulse * depthAmp);
    float swirl = smoothstep(0.35, 0.9, flow) * (0.35 + 0.65 * ndv);
    float rim = fres * (0.7 + 0.5 * pulse * depthAmp);
    vec3 col = uColA * (rim * 0.95 + swirl * 0.55) + uColB * (hot * 0.85 + swirl * 0.2 * uLoad);
    float a = clamp((rim * 0.8 + swirl * 0.4 + hot * 0.6) * uAlive, 0.0, 0.92);
    gl_FragColor = vec4(col * uAlive, a);
  }`;

const RADAR_VERT = /* glsl */`
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }`;
const RADAR_FRAG = /* glsl */`
  uniform vec3 uColA;
  uniform vec3 uColB;
  uniform float uAngle;
  uniform float uOpacity;
  uniform float uExtent;
  varying vec2 vUv;
  void main() {
    vec2 p = (vUv - 0.5) * 2.0 * uExtent;
    float r = length(p);
    float ang = atan(p.y, p.x);
    float d = mod(uAngle - ang, 6.2831853);
    float trail = exp(-d * 1.55) * step(d, 3.6);
    float line = exp(-d * d * 900.0);
    float inner = smoothstep(0.17, 0.24, r);
    float outer = 1.0 - smoothstep(0.985, 1.0, r);
    float mask = inner * outer;
    float rings = 0.0;
    rings += exp(-pow((r - 0.34) / 0.004, 2.0));
    rings += exp(-pow((r - 0.58) / 0.004, 2.0));
    rings += exp(-pow((r - 0.8) / 0.004, 2.0));
    float spokes = exp(-pow(abs(sin(ang * 6.0)) * 28.0, 2.0)) * 0.35;
    float grid = (rings * 0.55 + spokes * smoothstep(0.2, 0.9, r)) * 0.22;
    vec3 col = uColA * (trail * 0.34 + grid) + uColB * line * 0.9;
    float a = (trail * 0.2 + line * 0.5 + grid) * mask * uOpacity;
    gl_FragColor = vec4(col * mask * uOpacity, a);
  }`;

const CONDUIT_VERT = /* glsl */`
  attribute float aPhase;
  attribute float aSeed;
  uniform vec3 uA;
  uniform vec3 uM;
  uniform vec3 uB;
  uniform float uTime;
  uniform float uSpeed;
  uniform float uSize;
  uniform float uAct;
  varying float vA;
  varying float vHead;
  vec3 bez(float t) {
    float u = 1.0 - t;
    return u * u * uA + 2.0 * u * t * uM + t * t * uB;
  }
  void main() {
    float t = fract(aPhase + uTime * uSpeed * (0.65 + 0.7 * aSeed));
    vec3 p = bez(t);
    vec3 tang = normalize(bez(min(t + 0.01, 1.0)) - bez(max(t - 0.01, 0.0)) + vec3(0.0001));
    vec3 nrm = vec3(-tang.y, tang.x, 0.0);
    p += nrm * (aSeed - 0.5) * 0.045 * sin(3.14159265 * t) * (1.0 + 0.4 * sin(uTime * 3.0 + aSeed * 40.0));
    p.z += 0.02;
    float env = sin(3.14159265 * t);
    vA = env * uAct;
    vHead = t;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
    gl_PointSize = uSize * (0.55 + 0.9 * aSeed) * (0.4 + 0.8 * env);
  }`;
const CONDUIT_FRAG = /* glsl */`
  uniform vec3 uColA;
  uniform vec3 uColB;
  varying float vA;
  varying float vHead;
  void main() {
    vec2 c = gl_PointCoord - 0.5;
    float d = length(c);
    float soft = smoothstep(0.5, 0.0, d);
    float core = smoothstep(0.2, 0.0, d);
    vec3 col = mix(uColA, uColB, vHead) * (0.55 + 0.9 * core);
    float a = soft * vA;
    gl_FragColor = vec4(col * a, a);
  }`;

const RIPPLE_VERT = /* glsl */`
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }`;
const RIPPLE_FRAG = /* glsl */`
  uniform vec3 uCol;
  uniform float uProg;
  varying vec2 vUv;
  void main() {
    vec2 p = (vUv - 0.5) * 2.0;
    float r = length(p);
    float w = 0.045 + 0.05 * uProg;
    float ring = exp(-pow((r - uProg) / w, 2.0));
    float echo = exp(-pow((r - uProg * 0.78) / 0.11, 2.0)) * 0.3;
    float fade = pow(1.0 - uProg, 1.6);
    float a = (ring + echo) * fade * (1.0 - smoothstep(0.96, 1.0, r));
    gl_FragColor = vec4(uCol * a, a);
  }`;

export function start(opts) {
  const host = opts.host;
  const rFrac = typeof opts.rFrac === "number" ? opts.rFrac : 0.46;
  const noop = () => {};
  const onReady = typeof opts.onReady === "function" ? opts.onReady : noop;
  const onFallback = typeof opts.onFallback === "function" ? opts.onFallback : noop;
  const reduceMq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const reduced = () => !!(reduceMq && reduceMq.matches);

  let disposed = false;
  let fellBack = false;
  let renderer = null;
  let rafId = 0;
  let active = true;
  let still = false;          // frame governor tripped: still frames only
  let readyFired = false;
  const cleanups = [];
  const disposables = [];
  const track = (o) => { disposables.push(o); return o; };

  const api = {
    dispose() {
      if (disposed) return;
      disposed = true;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
      while (cleanups.length) { try { cleanups.pop()(); } catch (_) {} }
      clearNodes();
      disposeBag(focus.bag);
      disposables.forEach((d) => { try { d.dispose(); } catch (_) {} });
      disposables.length = 0;
      if (renderer) {
        try { renderer.dispose(); renderer.forceContextLoss(); } catch (_) {}
        const el = renderer.domElement;
        if (el && el.parentNode) el.parentNode.removeChild(el);
        renderer = null;
      }
    },
    setActive(on) { slowSince = 0; last = 0; still = false; if (host) host.classList.remove('is-still');
      if (disposed) return;
      active = !!on;
      if (host) host.dataset.loop = active ? "running" : "paused";
      if (!active) { pointer.tx = 0; pointer.ty = 0; }
      if (!active && rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      if (active) wake(true);
    },
    setPaused(paused) { api.setActive(!paused); },
    setModel(m) {
      if (disposed) return;
      model = m || null;
      syncNodes();
      wake(true);
    },
    setTheme() { if (!disposed) { applyTheme(); wake(true); } },
    /* v41 REQ-31: HUD Director target reticle on one node ("" clears). Presentational only. */
    setFocus(key) {
      if (disposed) return;
      focus.key = key ? String(key) : "";
      focus.t = 0;
      placeFocus();
      wake(true);
    },
    /* v50: shockwave ripple on a node (click feedback). */
    pulse(key) {
      const nd = key ? nodes.get(String(key)) : null;
      if (nd && nd.m) ripple(nd.m.x, nd.m.y, nd.m.kind === "core" ? 0.34 : 0.3, true);
    },
    resize() { if (!disposed) { resize(); wake(true); } },
    isStill() { return still; },
  };
  function fallback(reason) {
    if (disposed || fellBack) return;
    fellBack = true;
    api.dispose();
    try { onFallback(reason); } catch (_) {}
  }
  if (!host) { fallback("no-host"); return api; }

  /* ---------- Renderer (fails soft) ---------- */
  const canvas = document.createElement("canvas");
  canvas.className = "holo-canvas";
  canvas.setAttribute("aria-hidden", "true");
  try {
    renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "high-performance", preserveDrawingBuffer: false });
  } catch (_) { renderer = null; }
  if (!renderer || !renderer.getContext()) { fallback("webgl-unavailable"); return api; }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, DPR_CAP));
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  host.appendChild(canvas);
  const onLost = (e) => { e.preventDefault(); fallback("webgl-context-lost"); };
  canvas.addEventListener("webglcontextlost", onLost);
  cleanups.push(() => canvas.removeEventListener("webglcontextlost", onLost));

  const scene = new THREE.Scene();
  // Depth is modelled in R units and scaled with x / y, so the frustum must stay deep at any radius.
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -100000, 100000);
  camera.position.set(0, 0, 10000);
  const root = new THREE.Group();
  scene.add(root);

  /* v49 living optical craft. root is NEVER rotated (HTML labels stay pixel-locked to the meshes),
   * so parallax lives on a separate decorative group: depth-layered light motes that drift on slow
   * orbits and slide with a damped spring as the pointer moves over #holo-stage, then settle home. */
  const breathU = { value: 0.5 };
  const pointer = { tx: 0, ty: 0, x: 0, y: 0, vx: 0, vy: 0 };
  const fx = new THREE.Group();
  root.add(fx);
  function moteLayer(n, rMin, rMax, z0, z1, size, opacity, seed) {
    const pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const a = ((i + seed) * 2.3999632) % TAU;
      const rad = rMin + Math.sqrt((i + 0.5) / n) * (rMax - rMin);
      pos[i * 3] = Math.cos(a) * rad;
      pos[i * 3 + 1] = Math.sin(a) * rad;
      pos[i * 3 + 2] = z0 + (((i + seed) * 37) % 100) / 100 * (z1 - z0);
    }
    const geo = track(new THREE.BufferGeometry());
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    const mat = track(new THREE.PointsMaterial({
      color: 0x67E8F9, size, transparent: true, opacity, sizeAttenuation: true,
      depthWrite: false, blending: THREE.AdditiveBlending,
    }));
    const pts = new THREE.Points(geo, mat);
    const g = new THREE.Group();
    g.add(pts);
    fx.add(g);
    return { g, pts, mat, base: opacity };
  }
  // far haze, mid dust, near bright motes (depth sets parallax travel and drift speed)
  const motes = [
    Object.assign(moteLayer(110, 0.3, 1.32, -0.34, -0.2, 0.011, 0.16, 3), { depth: 0.010, spin: 0.011, phase: 0.0 }),
    Object.assign(moteLayer(64, 0.22, 1.18, -0.16, 0.02, 0.017, 0.26, 11), { depth: 0.022, spin: -0.017, phase: 2.1 }),
    Object.assign(moteLayer(22, 0.4, 1.1, 0.04, 0.2, 0.026, 0.34, 29), { depth: 0.042, spin: 0.026, phase: 4.2 }),
  ];
  /* v50 kinetic: omega ~20 rad/s, damping ratio ~0.97, so the parallax settles in about 200ms (was ~0.8s). */
  const SPRING_K = 420, SPRING_C = 40;
  /* v50 shared GLSL uniforms: one clock for every shader, and the NUC load (0..1) read from live telemetry. */
  const timeU = { value: 0 };
  const loadU = { value: 0 };
  let loadTarget = 0;
  let loadPoll = 0;
  let corePhase = 0;
  function readNucLoad() {
    try {
      const tl = window.__cavalierTelemetry;
      if (!tl || typeof tl.get !== "function") return 0;
      if (typeof tl.ageMs === "function" && tl.ageMs("fleetVitals") > 90000) return 0;
      const v = tl.get("fleetVitals");
      if (!v) return 0;
      const cpu = Number(v.host && v.host.cpu_pct);
      const npuObj = (Array.isArray(v.npus) && v.npus[0]) || v.npu || {};
      const npu = Number(npuObj.util_pct);
      const a = Number.isFinite(cpu) ? cpu : 0;
      const b = Number.isFinite(npu) ? npu : 0;
      return Math.max(0, Math.min(1, Math.max(a, b) / 100));
    } catch (_) { return 0; }
  }

  /* ---------- Palette (theme-aware; holo = sapphire-ice cyan + champagne gold) ---------- */
  const C = {
    a: new THREE.Color(0x67e8f9),      // primary vector line
    a2: new THREE.Color(0x38bdf8),     // deep sapphire
    b: new THREE.Color(0xf0c274),      // warm champagne gold
    teal: new THREE.Color(0x34d3b4),
    amber: new THREE.Color(0xf5b841),
    rose: new THREE.Color(0xfb7185),
    slate: new THREE.Color(0x64748b),
    white: new THREE.Color(0xe6fbff),
  };
  /* Pointer light in stage space (-1..1). Home is the resting angle when the pointer is outside. */
  const uLight = new THREE.Vector2(0.22, 0.35);
  const lightTarget = new THREE.Vector2(0.22, 0.35);
  let pointerOver = false;
  let floorMat = null;
  function applyTheme() {
    const t = window.__cavalierTheme || {};
    C.a.setHex(hexOf(t.holoA, hexOf(t.accent, 0x67e8f9)));
    C.a2.setHex(hexOf(t.holoA2, hexOf(t.auraLit, 0x38bdf8)));
    C.b.setHex(hexOf(t.holoB, hexOf(t.accentSoft, 0xf0c274)));
    if (floorMat) floorMat.color.copy(C.a);
    recolor();
  }
  const onTheme = () => { applyTheme(); wake(true); };
  window.addEventListener("cavalier:theme", onTheme);
  cleanups.push(() => window.removeEventListener("cavalier:theme", onTheme));

  const glowTex = track(glowTexture());

  /* ---------- Material factories (tracked per node so rebuilds never leak) ---------- */
  function lineMat(color, opacity, bag) {
    const m = new THREE.LineBasicMaterial({ color: color.clone(), transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false });
    bag.push(m);
    return m;
  }
  function glassMat(color, base, gain, power, bag) {
    const m = new THREE.ShaderMaterial({
      uniforms: {
        uColor: { value: color.clone() },
        uPower: { value: power },
        uBase: { value: base },
        uGain: { value: gain },
        uLight: { value: uLight },
        uBreath: breathU,
      },
      vertexShader: FRESNEL_VERT, fragmentShader: FRESNEL_FRAG,
      transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide,
    });
    bag.push(m);
    return m;
  }
  function fillMat(color, opacity, bag) {
    const m = new THREE.MeshBasicMaterial({ color: color.clone(), transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
    bag.push(m);
    return m;
  }
  /* One optical floor under the compass. Local radius 1.05 becomes 1.05 * R pixels because root is scaled by R. */
  {
    const floorGeo = track(new THREE.CircleGeometry(1.05, 80));
    floorMat = new THREE.MeshBasicMaterial({
      color: C.a.clone(), transparent: true, opacity: 0.035,
      blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide,
    });
    track(floorMat);
    const floor = new THREE.Mesh(floorGeo, floorMat);
    floor.position.z = -0.55;
    floor.renderOrder = -1;
    root.add(floor);
  }
  /* v50 radar / compass sweep ring: rotating beam with a glowing trail, sitting just above the floor. */
  const radarU = {
    uColA: { value: C.a.clone() }, uColB: { value: C.b.clone() },
    uAngle: { value: 0 }, uOpacity: { value: 0.85 }, uExtent: { value: 1.1 },
  };
  {
    const radarMat = track(new THREE.ShaderMaterial({
      uniforms: radarU, vertexShader: RADAR_VERT, fragmentShader: RADAR_FRAG,
      transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide,
    }));
    const radar = new THREE.Mesh(track(new THREE.PlaneGeometry(2.2, 2.2)), radarMat);
    radar.position.z = -0.3;
    radar.renderOrder = 0;
    root.add(radar);
  }
  function glow(color, size, opacity, bag) {
    const m = new THREE.SpriteMaterial({ map: glowTex, color: color.clone(), transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false });
    bag.push(m);
    const s = new THREE.Sprite(m);
    s.scale.set(size, size, 1);
    s.userData.glowBase = size;
    return s;
  }
  function circlePts(r, n, z = 0, wobble = null) {
    const pts = [];
    for (let i = 0; i <= n; i++) {
      const a = (i / n) * TAU;
      const rr = wobble ? r + wobble(a) : r;
      pts.push(new THREE.Vector3(Math.cos(a) * rr, Math.sin(a) * rr, z));
    }
    return pts;
  }
  function lineFrom(pts, mat, bag) {
    const g = new THREE.BufferGeometry().setFromPoints(pts);
    bag.push(g);
    return new THREE.Line(g, mat);
  }
  function segsFrom(pts, mat, bag) {
    const g = new THREE.BufferGeometry().setFromPoints(pts);
    bag.push(g);
    return new THREE.LineSegments(g, mat);
  }
  function edgesOf(geo, mat, bag) {
    const e = new THREE.EdgesGeometry(geo, 12);
    bag.push(geo, e);
    return new THREE.LineSegments(e, mat);
  }
  /* Lat / long wire globe (crisp, no triangle diagonals). */
  function wireGlobe(r, merid, paral, mat, bag) {
    const g = new THREE.Group();
    for (let i = 0; i < merid; i++) {
      const ring = lineFrom(circlePts(r, 48), mat, bag);
      ring.rotation.y = (i / merid) * Math.PI;
      g.add(ring);
    }
    for (let j = 1; j < paral; j++) {
      const lat = -Math.PI / 2 + (j / paral) * Math.PI;
      const ring = lineFrom(circlePts(r * Math.cos(lat), 48), mat, bag);
      ring.rotation.x = Math.PI / 2;
      ring.position.y = r * Math.sin(lat);
      g.add(ring);
    }
    return g;
  }

  /* ---------- Node builders (unit radius space) ---------- */
  let model = null;
  const nodes = new Map();   // key -> { group, bag, kind, sig, parts }

  function buildCore(n) {
    const bag = [];
    const g = new THREE.Group();
    const r = 0.1;
    const halo = glow(C.a, r * 7.5, 0.34, bag); halo.position.z = -0.4; g.add(halo);
    const haloB = glow(C.b, r * 4.6, 0.18, bag); haloB.position.z = -0.39; g.add(haloB);
    const glass = new THREE.Mesh(track(new THREE.SphereGeometry(r, 40, 28)), glassMat(C.a, 0.035, 0.95, 2.4, bag));
    g.add(glass);
    // v50 volumetric Fresnel energy core (breath follows the real NUC CPU / NPU load).
    const energyU = {
      uColA: { value: C.a.clone() }, uColB: { value: C.b.clone() },
      uTime: timeU, uPhase: { value: corePhase }, uLoad: loadU, uAlive: { value: 1 },
    };
    const energyMat = new THREE.ShaderMaterial({
      uniforms: energyU, vertexShader: CORE_VERT, fragmentShader: CORE_FRAG,
      transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.FrontSide,
    });
    bag.push(energyMat);
    const energyGeo = new THREE.SphereGeometry(r * 1.18, 48, 32);
    bag.push(energyGeo);
    const energy = new THREE.Mesh(energyGeo, energyMat);
    g.add(energy);
    const globeMat = lineMat(C.a, 0.5, bag);
    const globe = wireGlobe(r * 0.985, 7, 6, globeMat, bag);
    g.add(globe);
    const ico = edgesOf(new THREE.IcosahedronGeometry(r * 1.09, 1), lineMat(C.b, 0.22, bag), bag);
    g.add(ico);
    const ringA = lineFrom(circlePts(r * 1.32, 96), lineMat(C.a, 0.55, bag), bag); g.add(ringA);
    const ringB = lineFrom(circlePts(r * 1.52, 128), lineMat(C.b, 0.75, bag), bag); g.add(ringB);
    const ringBTicks = [];
    for (let i = 0; i < 36; i++) {
      const a = (i / 36) * TAU;
      const r0 = r * 1.52, r1 = r * (i % 3 === 0 ? 1.6 : 1.56);
      ringBTicks.push(new THREE.Vector3(Math.cos(a) * r0, Math.sin(a) * r0, 0), new THREE.Vector3(Math.cos(a) * r1, Math.sin(a) * r1, 0));
    }
    const ticks = segsFrom(ringBTicks, lineMat(C.b, 0.45, bag), bag); g.add(ticks);
    // Accelerator crown: Arc 140T (teal facet) + Intel NPU (gold prism) on a tilted orbit.
    const orbit = new THREE.Group();
    orbit.rotation.x = 1.15; orbit.rotation.z = 0.35;
    const track1 = lineFrom(circlePts(r * 1.95, 96), lineMat(C.a, 0.28, bag), bag);
    orbit.add(track1);
    const arc = new THREE.Group();
    arc.add(edgesOf(new THREE.OctahedronGeometry(r * 0.2, 0), lineMat(C.teal, 0.95, bag), bag));
    arc.add(new THREE.Mesh(track(new THREE.OctahedronGeometry(r * 0.2, 0)), glassMat(C.teal, 0.06, 0.9, 1.6, bag)));
    const arcGlow = glow(C.teal, r * 1.4, 0.4, bag); arc.add(arcGlow);
    const npu = new THREE.Group();
    npu.add(edgesOf(new THREE.CylinderGeometry(r * 0.15, r * 0.15, r * 0.3, 6), lineMat(C.b, 0.95, bag), bag));
    npu.add(new THREE.Mesh(track(new THREE.CylinderGeometry(r * 0.15, r * 0.15, r * 0.3, 6)), glassMat(C.b, 0.06, 0.9, 1.6, bag)));
    const npuGlow = glow(C.b, r * 1.4, 0.4, bag); npu.add(npuGlow);
    orbit.add(arc, npu);
    g.add(orbit);
    return {
      group: g, bag, kind: "core",
      parts: { glass, energy, energyU, globe, globeMat, ico, ringA, ringB, ticks, orbit, arc, npu, arcGlow, npuGlow, halo, haloB, r },
    };
  }

  /* One sculpted twin-fan GPU card (length 1 in card units, then scaled). */
  function buildCard(bag, primary, accent) {
    const L = 1, H = 0.42, T = 0.1;
    const card = new THREE.Group();
    const bodyGeo = new THREE.BoxGeometry(L, H, T);
    const body = new THREE.Mesh(bodyGeo, fillMat(primary, 0.075, bag));
    bag.push(bodyGeo);
    card.add(body);
    const edgeMat = lineMat(primary, 0.95, bag);
    card.add(edgesOf(new THREE.BoxGeometry(L, H, T), edgeMat, bag));
    // Shroud facets on the fan face: inset frame + angular cut lines.
    const z = T / 2 + 0.002;
    const shroud = [
      [-0.47, 0.18], [0.47, 0.18], [0.47, 0.18], [0.47, -0.18], [0.47, -0.18], [-0.47, -0.18], [-0.47, -0.18], [-0.47, 0.18],
      [-0.02, 0.18], [0.02, 0.12], [0.02, 0.12], [0.02, -0.12], [0.02, -0.12], [-0.02, -0.18],
      [0.43, 0.18], [0.47, 0.13], [-0.43, -0.18], [-0.47, -0.13],
    ].map(([x, y]) => new THREE.Vector3(x, y, z));
    const shroudMat = lineMat(primary, 0.55, bag);
    card.add(segsFrom(shroud, shroudMat, bag));
    /* Glass skin on the shroud face so uLight can graze a real normal. Lines stay etched on top. */
    const plateGeo = new THREE.PlaneGeometry(0.9, 0.32);
    bag.push(plateGeo);
    const shroudPlate = new THREE.Mesh(plateGeo, glassMat(primary, 0.03, 0.42, 2.1, bag));
    shroudPlate.position.z = z - 0.001;
    card.add(shroudPlate);
    /* Liquid VRAM column, tucked in the gap between the fans and behind the shroud face.
       Height is applied in recolor from a finite card.frac. Hidden until then. */
    const COL_H = 0.32;
    const liqGeo = new THREE.BoxGeometry(0.07, COL_H, 0.05);
    bag.push(liqGeo);
    const liquid = new THREE.Mesh(liqGeo, fillMat(C.a, 0.35, bag));
    liquid.position.set(0, 0, 0.01);
    liquid.visible = false;
    liquid.userData.fullH = COL_H;
    liquid.userData.bottom = -0.17;
    card.add(liquid);
    // Twin fans: housing rings, hub, swept blades (blades spin from real util).
    const fans = [];
    [-0.235, 0.235].forEach((fx) => {
      const housing = lineFrom(circlePts(0.162, 56, z + 0.004), lineMat(primary, 0.85, bag), bag);
      housing.position.x = fx;
      card.add(housing);
      const inner = lineFrom(circlePts(0.142, 48, z + 0.004), lineMat(primary, 0.35, bag), bag);
      inner.position.x = fx;
      card.add(inner);
      const fan = new THREE.Group();
      fan.position.set(fx, 0, z + 0.006);
      const bladePts = [];
      const blades = 9;
      for (let i = 0; i < blades; i++) {
        const a0 = (i / blades) * TAU;
        let prev = null;
        for (let s = 0; s <= 5; s++) {
          const t = s / 5;
          const rr = 0.036 + t * 0.1;
          const a = a0 + t * 0.85;
          const p = new THREE.Vector3(Math.cos(a) * rr, Math.sin(a) * rr, 0);
          if (prev) bladePts.push(prev, p);
          prev = p;
        }
      }
      fan.add(segsFrom(bladePts, lineMat(C.white, 0.6, bag), bag));
      fan.add(lineFrom(circlePts(0.034, 24), lineMat(accent, 0.95, bag), bag));
      const disc = new THREE.Mesh(track(new THREE.CircleGeometry(0.15, 40)), fillMat(primary, 0.06, bag));
      disc.position.z = -0.002;
      fan.add(disc);
      card.add(fan);
      fans.push(fan);
    });
    // Heatsink fins along the top edge (champagne hairlines).
    const fins = [];
    for (let i = 0; i < 14; i++) {
      const x = -0.42 + i * 0.065;
      fins.push(new THREE.Vector3(x, H / 2, -T / 2 + 0.012), new THREE.Vector3(x, H / 2, T / 2 - 0.012));
    }
    card.add(segsFrom(fins, lineMat(accent, 0.45, bag), bag));
    // PCIe bracket (gold) with vent slots.
    const brGeo = new THREE.BoxGeometry(0.03, H * 1.18, T * 1.5);
    const bracket = edgesOf(brGeo, lineMat(accent, 0.9, bag), bag);
    bracket.position.set(-L / 2 - 0.022, -0.012, 0);
    card.add(bracket);
    const vents = [];
    for (let i = 0; i < 5; i++) {
      const y = -0.16 + i * 0.07;
      vents.push(new THREE.Vector3(-L / 2 - 0.022, y, T * 0.7), new THREE.Vector3(-L / 2 - 0.022, y + 0.04, T * 0.7));
    }
    card.add(segsFrom(vents, lineMat(accent, 0.6, bag), bag));
    // PCIe gold edge fingers along the bottom edge.
    const fingers = [];
    for (let i = 0; i < 22; i++) {
      const x = -0.26 + i * 0.024;
      fingers.push(new THREE.Vector3(x, -H / 2 - 0.004, 0), new THREE.Vector3(x, -H / 2 - 0.05, 0));
    }
    card.add(segsFrom(fingers, lineMat(accent, 0.75, bag), bag));
    // Power connector block on the top edge.
    const pw = edgesOf(new THREE.BoxGeometry(0.1, 0.045, 0.06), lineMat(accent, 0.85, bag), bag);
    pw.position.set(0.3, H / 2 + 0.024, 0);
    card.add(pw);
    // Status strip LED along the shroud spine (lit tone from telemetry).
    const ledMat = lineMat(primary, 0.9, bag);
    const led = lineFrom([new THREE.Vector3(-0.4, -0.2, z + 0.004), new THREE.Vector3(0.4, -0.2, z + 0.004)], ledMat, bag);
    card.add(led);
    return { card, fans, edgeMat, shroudMat, ledMat, body, liquid, shroudPlate };
  }

  function buildRig(n) {
    const bag = [];
    const g = new THREE.Group();
    const cards = Array.isArray(n.cards) && n.cards.length ? n.cards.slice(0, 4) : [{}];
    const halo = glow(C.a, 0.62, 0.22, bag); halo.position.z = -0.4; g.add(halo);
    const haloB = glow(C.b, 0.5, 0.12, bag); haloB.position.z = -0.39; g.add(haloB);
    // Precision rings around the rig: cyan instrument ring + braided gold link ring.
    const ringR = 0.205;
    const ringA = lineFrom(circlePts(ringR, 128), lineMat(C.a, 0.6, bag), bag); g.add(ringA);
    const braidMat1 = lineMat(C.b, 0.85, bag);
    const braidMat2 = lineMat(C.b, 0.55, bag);
    const braid1 = lineFrom(circlePts(ringR + 0.016, 480, 0, (a) => Math.sin(a * 44) * 0.0032), braidMat1, bag);
    const braid2 = lineFrom(circlePts(ringR + 0.016, 480, 0, (a) => -Math.sin(a * 44) * 0.0032), braidMat2, bag);
    const rimMat = lineMat(C.rose, 0, bag);
    const rim = lineFrom(circlePts(ringR + 0.032, 128), rimMat, bag);
    g.add(rim);
    const isLinkedInit = Boolean(n.linked && cards.length >= 2);
    braid1.visible = isLinkedInit;
    braid2.visible = isLinkedInit;
    g.add(braid1, braid2);
    const tickPts = [];
    for (let i = 0; i < 60; i++) {
      const a = (i / 60) * TAU;
      const r0 = ringR - 0.004, r1 = ringR - (i % 5 === 0 ? 0.02 : 0.011);
      tickPts.push(new THREE.Vector3(Math.cos(a) * r0, Math.sin(a) * r0, 0), new THREE.Vector3(Math.cos(a) * r1, Math.sin(a) * r1, 0));
    }
    g.add(segsFrom(tickPts, lineMat(C.a, 0.4, bag), bag));
    // Sculpted dual / multi GPU blade rig in isometric attitude. The table floor is the shared disc under root.
    const rig = new THREE.Group();
    const scale = cards.length >= 2 ? 0.3 : 0.31;
    rig.scale.setScalar(scale);
    const built = [];
    const k = cards.length;
    cards.forEach((c, i) => {
      const off = k === 1 ? 0 : (i - (k - 1) / 2);
      const b = buildCard(bag, C.a, C.b);
      b.card.position.set(off * 0.2, -off * 0.3, -off * 0.42);
      rig.add(b.card);
      built.push(b);
    });
    // P2P bridge (gold) across the card tops + sync beam through the card spines.
    let beam = null, bead = null, bridge = null;
    if (k >= 2) {
      const first = built[0].card.position, last = built[k - 1].card.position;
      const bPts = [];
      [-0.08, 0.08].forEach((dx) => {
        bPts.push(new THREE.Vector3(first.x + 0.12 + dx, first.y + 0.24, first.z), new THREE.Vector3(last.x + 0.12 + dx, last.y + 0.24, last.z));
      });
      bridge = segsFrom(bPts, lineMat(C.b, 0.95, bag), bag);
      rig.add(bridge);
      beam = lineFrom([new THREE.Vector3(first.x, first.y, first.z), new THREE.Vector3(last.x, last.y, last.z)], lineMat(C.b, 0.35, bag), bag);
      rig.add(beam);
      bead = glow(C.b, 0.34, 0.0, bag);
      rig.add(bead);
      bridge.visible = isLinkedInit;
      beam.visible = isLinkedInit;
      bead.visible = isLinkedInit;
    }
    rig.rotation.set(-0.42, -0.62, 0.08);
    g.add(rig);
    // A15 carries a gold XDNA prism beside the 4060. Lit only when the worker is online.
    let xdna = null;
    let xdnaGlow = null;
    if (n.xdna) {
      xdna = new THREE.Group();
      xdna.add(edgesOf(new THREE.CylinderGeometry(0.018, 0.018, 0.042, 6), lineMat(C.b, 0.95, bag), bag));
      xdna.add(new THREE.Mesh(track(new THREE.CylinderGeometry(0.018, 0.018, 0.042, 6)), glassMat(C.b, 0.08, 0.9, 1.6, bag)));
      xdnaGlow = glow(C.b, 0.16, 0.12, bag);
      xdna.add(xdnaGlow);
      xdna.position.set(0.18, 0.16, 0.04);
      g.add(xdna);
    }
    g.scale.setScalar(typeof n.size === "number" ? n.size : 1);
    return { group: g, bag, kind: "rig", parts: { rig, built, ringA, braid1, braid2, braidMat1, braidMat2, rimMat, halo, haloB, beam, bead, bridge, k, xdna, xdnaGlow } };
  }

  /* SKU scale and glass stay aligned with cloudScale() in holo-deck.js.
   * Empty or unknown sku keeps the original orb. Offline and stale are slate in recolor(). */
  function cloudLook(sku) {
    const s = String(sku || "");
    if (/H100/i.test(s)) return { tier: "h100", scale: 1.28, glass: "a", ring: "b", ringOp: 0.9, haloMul: 1.45, haloOp: 0.4, extra: false };
    if (/G4|G9|A100/i.test(s)) return { tier: "mid", scale: 1.05, glass: "a", ring: "b", ringOp: 0.55, haloMul: 1, haloOp: 0.26, extra: true };
    if (/L4/i.test(s)) return { tier: "l4", scale: 0.82, glass: "teal", ring: "teal", ringOp: 0.72, haloMul: 0.9, haloOp: 0.22, extra: false };
    return { tier: "", scale: 1, glass: "a", ring: "b", ringOp: 0.55, haloMul: 1, haloOp: 0.26, extra: false };
  }
  function tokenColor(token) {
    if (token === "teal") return C.teal;
    if (token === "b") return C.b;
    return C.a;
  }
  function buildCloud(n) {
    const bag = [];
    const g = new THREE.Group();
    const look = cloudLook(n.sku);
    const r = 0.06;
    const glassToken = look.glass;
    const halo = glow(tokenColor(glassToken), r * 6.5 * look.haloMul, look.haloOp, bag);
    halo.position.z = -0.4;
    g.add(halo);
    const glass = new THREE.Mesh(track(new THREE.SphereGeometry(r, 32, 24)), glassMat(tokenColor(glassToken), 0.03, 0.9, 2.2, bag));
    g.add(glass);
    const globeMat = lineMat(tokenColor(glassToken), 0.55, bag);
    const globe = wireGlobe(r * 0.99, 6, 5, globeMat, bag);
    g.add(globe);
    const orbits = [];
    const orbitRows = look.tier === "l4"
      ? [[1.05, 0.3, "teal", 0.65], [1.3, -0.65, "teal", 0.4], [0.5, 1.1, "teal", 0.28]]
      : [[1.05, 0.3, "b", 0.7], [1.3, -0.65, "a", 0.55], [0.5, 1.1, "a", 0.35]];
    orbitRows.forEach(([rx, rz, token, op], i) => {
      const o = lineFrom(circlePts(r * (1.38 + i * 0.16), 72), lineMat(tokenColor(token), op, bag), bag);
      o.rotation.set(rx, 0, rz);
      o.userData.tone = token;
      g.add(o);
      orbits.push(o);
    });
    if (look.extra) {
      const token = "a";
      const extra = lineFrom(circlePts(r * 1.78, 80), lineMat(tokenColor(token), 0.5, bag), bag);
      extra.rotation.set(1.15, 0.35, -0.85);
      extra.userData.tone = token;
      g.add(extra);
      orbits.push(extra);
    }
    const moonToken = look.tier === "l4" ? "teal" : "b";
    const moon = glow(tokenColor(moonToken), r * 0.9, 0.85, bag);
    moon.userData.tone = moonToken;
    g.add(moon);
    const ring = lineFrom(circlePts(r * 2.05, 96), lineMat(tokenColor(look.ring), look.ringOp, bag), bag);
    g.add(ring);
    const ring2 = lineFrom(circlePts(r * 2.3, 96), lineMat(tokenColor(glassToken), 0.22, bag), bag);
    g.add(ring2);
    g.scale.setScalar(typeof n.size === "number" && n.size > 0 ? n.size : look.scale);
    return { group: g, bag, kind: "cloud", parts: { glass, globe, globeMat, orbits, moon, ring, ring2, halo, r } };
  }

  /* Curved energy filament (3 strands) from the NUC rim to a node rim + travelling beads. */
  function buildLink(to, fromR, toR) {
    const bag = [];
    const g = new THREE.Group();
    const len = Math.hypot(to.x, to.y) || 1;
    const ux = to.x / len, uy = to.y / len;
    const px = -uy, py = ux;
    const a = new THREE.Vector3(ux * fromR, uy * fromR, -0.1);
    const b = new THREE.Vector3(to.x - ux * toR, to.y - uy * toR, -0.1);
    const strands = [];
    [[0.1, 1], [0.16, 0.55], [0.04, 0.5]].forEach(([bend, op], i) => {
      const mid = new THREE.Vector3((a.x + b.x) / 2 + px * bend * len * (i === 2 ? -1 : 1), (a.y + b.y) / 2 + py * bend * len * (i === 2 ? -1 : 1), -0.1);
      const curve = new THREE.QuadraticBezierCurve3(a, mid, b);
      const pts = curve.getPoints(48);
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const cols = new Float32Array(pts.length * 3);
      geo.setAttribute("color", new THREE.BufferAttribute(cols, 3));
      bag.push(geo);
      const mat = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: op, blending: THREE.AdditiveBlending, depthWrite: false });
      bag.push(mat);
      const line = new THREE.Line(geo, mat);
      g.add(line);
      strands.push({ curve, geo, mat, base: op });
    });
    const beads = [];
    for (let i = 0; i < 3; i++) {
      const s = glow(C.b, 0.035, 0, bag);
      g.add(s);
      beads.push(s);
    }
    // v50 GPU-animated conduit motes: the vertex shader walks the Bezier, so there is no per-frame buffer upload.
    const q = strands[0].curve;
    const N = 28;
    const pos = new Float32Array(N * 3);
    const ph = new Float32Array(N);
    const sd = new Float32Array(N);
    for (let i = 0; i < N; i++) { ph[i] = i / N; sd[i] = ((i * 7919) % 97) / 97; }
    const pgeo = new THREE.BufferGeometry();
    pgeo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    pgeo.setAttribute("aPhase", new THREE.BufferAttribute(ph, 1));
    pgeo.setAttribute("aSeed", new THREE.BufferAttribute(sd, 1));
    bag.push(pgeo);
    const pu = {
      uA: { value: q.v0.clone() }, uM: { value: q.v1.clone() }, uB: { value: q.v2.clone() },
      uTime: timeU, uSpeed: { value: 0.3 }, uSize: { value: 6 * (renderer ? renderer.getPixelRatio() : 1) }, uAct: { value: 0 },
      uColA: { value: C.a.clone() }, uColB: { value: C.b.clone() },
    };
    const pmat = new THREE.ShaderMaterial({
      uniforms: pu, vertexShader: CONDUIT_VERT, fragmentShader: CONDUIT_FRAG,
      transparent: true, blending: THREE.AdditiveBlending, depthWrite: false,
    });
    bag.push(pmat);
    const pts = new THREE.Points(pgeo, pmat);
    pts.frustumCulled = false;
    g.add(pts);
    return { group: g, bag, strands, beads, particles: { u: pu, pts } };
  }
  function paintLink(l, tone) {
    const c0 = tone === "dim" ? C.slate : C.a;
    const c1 = tone === "dim" ? C.slate : C.b;
    l.strands.forEach((s) => {
      const attr = s.geo.getAttribute("color");
      const n = attr.count;
      for (let i = 0; i < n; i++) {
        const t = i / (n - 1);
        const fade = 0.62 + 0.38 * Math.sin(Math.PI * t);
        const r = c0.r + (c1.r - c0.r) * t, gg = c0.g + (c1.g - c0.g) * t, bb = c0.b + (c1.b - c0.b) * t;
        attr.setXYZ(i, r * fade, gg * fade, bb * fade);
      }
      attr.needsUpdate = true;
      s.mat.opacity = tone === "dim" ? s.base * 0.35 : s.base;
    });
  }

  /* ---------- v41 HUD Director focus reticle (built once, parked hidden) ----------
   * Gold outer ring with 4 chamfer ticks, a counter-rotating dashed cyan ring and a soft halo.
   * It glides in (scale 1.9 -> 1) when Cavalier focuses a node, then breathes gently. */
  const focus = { key: "", t: 0, group: null, bag: [], gold: null, cyan: null, halo: null, ticks: null, r: 0.2 };
  function buildFocus() {
    const bag = focus.bag;
    const g = new THREE.Group();
    const goldMat = lineMat(C.b, 0.95, bag);
    const cyanMat = lineMat(C.a, 0.8, bag);
    const tickMat = lineMat(C.b, 1, bag);
    const gold = new THREE.Group();
    gold.add(lineFrom(circlePts(1, 96), goldMat, bag));
    const tk = [];
    for (let i = 0; i < 4; i++) {
      const a = (i / 4) * TAU + Math.PI / 4;
      tk.push(new THREE.Vector3(Math.cos(a) * 1.08, Math.sin(a) * 1.08, 0), new THREE.Vector3(Math.cos(a) * 1.2, Math.sin(a) * 1.2, 0));
      const a1 = a - 0.16, a2 = a + 0.16;
      tk.push(new THREE.Vector3(Math.cos(a1) * 1.08, Math.sin(a1) * 1.08, 0), new THREE.Vector3(Math.cos(a2) * 1.08, Math.sin(a2) * 1.08, 0));
    }
    const ticks = segsFrom(tk, tickMat, bag);
    gold.add(ticks);
    const cy = [];
    const N = 36;
    for (let i = 0; i < N; i++) {
      const a1 = (i / N) * TAU, a2 = a1 + (TAU / N) * 0.55;
      cy.push(new THREE.Vector3(Math.cos(a1) * 0.84, Math.sin(a1) * 0.84, 0), new THREE.Vector3(Math.cos(a2) * 0.84, Math.sin(a2) * 0.84, 0));
    }
    const cyan = segsFrom(cy, cyanMat, bag);
    const halo = glow(C.b, 3.4, 0.28, bag);
    g.add(halo, gold, cyan);
    g.visible = false;
    root.add(g);
    Object.assign(focus, { group: g, gold, cyan, halo, ticks, goldMat, cyanMat, tickMat });
  }
  function placeFocus() {
    if (!focus.group) buildFocus();
    const n = focus.key ? nodes.get(focus.key) : null;
    const m = n && n.m;
    if (!m) { focus.group.visible = false; return; }
    focus.r = m.kind === "core" ? 0.22 : m.kind === "rig" ? 0.3 * (m.size || 1) : 0.17 * (m.size || 1);
    focus.group.position.set(m.x, m.y, 0.05);
    focus.group.visible = true;
    paintFocus();
  }
  function paintFocus() {
    if (!focus.group) return;
    focus.goldMat.color.copy(C.b);
    focus.tickMat.color.copy(C.b);
    focus.cyanMat.color.copy(C.a);
    focus.halo.material.color.copy(C.b);
  }
  function animateFocus(dt) {
    if (!focus.group || !focus.group.visible) return;
    focus.t += dt;
    const intro = Math.min(1, focus.t / 0.2);
    const ease = 1 - Math.pow(1 - intro, 3);
    const breathe = 1 + Math.sin(clock * 2.4) * 0.035;
    const s = focus.r * (2.3 - 1.3 * ease) * breathe;
    focus.group.scale.setScalar(s);
    focus.gold.rotation.z = -focus.t * 0.35 + (1 - ease) * 1.6;
    focus.cyan.rotation.z = focus.t * 0.6;
    focus.goldMat.opacity = 0.95 * ease;
    focus.tickMat.opacity = ease;
    focus.cyanMat.opacity = 0.78 * ease;
    focus.halo.material.opacity = (0.2 + Math.sin(clock * 2.4) * 0.06) * ease;
  }

  /* ---------- v50 click shockwave ripples (pooled, shader-drawn rings) ---------- */
  const ripples = [];
  {
    const rg = track(new THREE.PlaneGeometry(2, 2));
    for (let i = 0; i < 5; i++) {
      const u = { uCol: { value: C.a.clone() }, uProg: { value: 0 } };
      const mat = track(new THREE.ShaderMaterial({
        uniforms: u, vertexShader: RIPPLE_VERT, fragmentShader: RIPPLE_FRAG,
        transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide,
      }));
      const mesh = new THREE.Mesh(rg, mat);
      mesh.visible = false;
      mesh.renderOrder = 3;
      root.add(mesh);
      ripples.push({ mesh, u, t: -1, life: 0.7, size: 0.3 });
    }
  }
  function ripple(x, y, size, gold) {
    if (disposed || reduced()) return;
    const rp = ripples.find((r) => r.t < 0) || ripples[0];
    rp.t = 0; rp.size = size;
    rp.mesh.position.set(x, y, 0.08);
    rp.u.uCol.value.copy(gold ? C.b : C.a);
    rp.u.uProg.value = 0;
    rp.mesh.scale.setScalar(size);
    rp.mesh.visible = true;
    wake(true);
  }
  function animateRipples(dt) {
    ripples.forEach((rp) => {
      if (rp.t < 0) return;
      rp.t += dt;
      const pr = rp.t / rp.life;
      if (pr >= 1) { rp.t = -1; rp.mesh.visible = false; return; }
      rp.u.uProg.value = 1 - Math.pow(1 - pr, 2.2);
    });
  }

  function disposeBag(bag) { bag.forEach((d) => { try { d.dispose(); } catch (_) {} }); bag.length = 0; }
  function clearNodes() {
    nodes.forEach((n) => {
      root.remove(n.group);
      disposeBag(n.bag);
      if (n.link) { root.remove(n.link.group); disposeBag(n.link.bag); }
    });
    nodes.clear();
  }

  function shapeSig(n) {
    return `${n.kind}|${n.sku || ""}|${n.kind === "rig" ? (n.cards || []).length : 0}|${n.xdna ? 1 : 0}|${n.x.toFixed(3)},${n.y.toFixed(3)}|${n.size || 1}`;
  }
  function syncNodes() {
    const want = new Map();
    ((model && model.nodes) || []).forEach((n) => want.set(n.key, n));
    nodes.forEach((n, key) => {
      const m = want.get(key);
      if (!m || shapeSig(m) !== n.sig) {
        root.remove(n.group); disposeBag(n.bag);
        if (n.link) { root.remove(n.link.group); disposeBag(n.link.bag); }
        nodes.delete(key);
      }
    });
    want.forEach((m, key) => {
      let n = nodes.get(key);
      if (!n) {
        n = m.kind === "core" ? buildCore(m) : m.kind === "rig" ? buildRig(m) : buildCloud(m);
        n.sig = shapeSig(m);
        n.group.position.set(m.x, m.y, 0);
        root.add(n.group);
        if (m.kind !== "core") {
          const toR = (m.kind === "rig" ? 0.23 : 0.13) * (m.size || 1);
          n.link = buildLink(new THREE.Vector3(m.x, m.y, 0), 0.16, toR);
          root.add(n.link.group);
        }
        nodes.set(key, n);
      }
      n.m = m;
    });
    recolor();
    if (focus.key) placeFocus();
  }

  /* Thermal (real temp_c >= 75 or VRAM >= 90%) never repaints the glass: it lights a rose rim,
   * the card's status strip and a warm halo, so the rig keeps its optical palette. */
  function toneColor(m, primary) {
    const st = m.state;
    if (st === "offline" || st === "stale") return C.slate;
    if (st === "draining" || st === "sleeping") return C.amber;
    if (st === "waking") return C.b;
    return primary;
  }
  function recolor() {
    nodes.forEach((n) => {
      const m = n.m || {};
      const dim = m.state === "offline" || m.state === "stale";
      const P = n.parts;
      if (n.kind === "core") {
        P.glass.material.uniforms.uColor.value.copy(dim ? C.slate : C.a);
        P.globeMat.color.copy(dim ? C.slate : C.a);
        P.ringA.material.color.copy(dim ? C.slate : C.a);
        P.ringB.material.color.copy(dim ? C.slate : C.b);
        P.ticks.material.color.copy(dim ? C.slate : C.b);
        P.ico.material.color.copy(C.b);
        P.halo.material.color.copy(dim ? C.slate : C.a);
        P.haloB.material.color.copy(C.b);
        P.halo.material.opacity = dim ? 0.12 : 0.34;
        P.arc.visible = true; P.npu.visible = true;
        P.arcGlow.material.opacity = m.arcOn ? 0.55 : 0.08;
        P.npuGlow.material.opacity = m.npuHot ? 0.55 : (m.npuOn ? 0.22 : 0.08);
      } else if (n.kind === "rig") {
        const col = toneColor(m, C.a);
        P.built.forEach((b, i) => {
          const card = (m.cards || [])[i] || {};
          const cc = dim ? C.slate : col;
          b.edgeMat.color.copy(cc);
          b.shroudMat.color.copy(cc);
          b.body.material.color.copy(cc);
          b.ledMat.color.copy(!dim && card.thermal ? C.rose : card.busy ? C.b : cc);
          b.ledMat.opacity = !dim && (card.busy || card.thermal) ? 1 : 0.45;
          if (b.shroudPlate) b.shroudPlate.material.uniforms.uColor.value.copy(cc);
          /* Liquid column: real frac only. Null, missing, or NaN hides it. Rose only when this card is thermal. */
          if (b.liquid) {
            const frac = card.frac;
            const fracOk = typeof frac === "number" && Number.isFinite(frac);
            if (!fracOk) {
              b.liquid.visible = false;
            } else {
              const f = Math.max(0, Math.min(1, frac));
              const s = 0.12 + 0.85 * f;
              const fullH = b.liquid.userData.fullH;
              const bottom = b.liquid.userData.bottom;
              b.liquid.visible = true;
              b.liquid.scale.y = s;
              b.liquid.position.y = bottom + (fullH * s) / 2;
              b.liquid.material.color.copy(card.thermal ? C.rose : C.a);
              b.liquid.material.opacity = 0.35;
            }
          }
        });
        const sleeping = m.state === "sleeping";
        const waking = m.state === "waking";
        P.ringA.material.color.copy(dim ? C.slate : sleeping ? C.amber : waking ? C.b : C.a);
        P.braidMat1.color.copy(dim ? C.slate : sleeping ? C.amber : C.b);
        P.braidMat2.color.copy(dim ? C.slate : sleeping ? C.amber : C.b);
        P.halo.material.color.copy(col);
        P.halo.material.opacity = dim ? 0.08 : sleeping ? 0.16 : (m.state === "busy" || waking) ? 0.32 : 0.22;
        if (P.xdna) P.xdna.visible = true;
        if (P.xdnaGlow) P.xdnaGlow.material.opacity = !dim && !sleeping && m.xdnaOn ? 0.55 : 0.1;
        P.rimMat.color.copy(sleeping ? C.amber : C.rose);
        P.rimMat.opacity = !dim && m.thermal ? 0.75 : sleeping ? 0.52 : waking ? 0.38 : 0;
        P.haloB.material.color.copy(!dim && m.thermal ? C.rose : sleeping ? C.amber : C.b);
        P.haloB.material.opacity = m.coCompute || m.state === "busy" || waking ? 0.24 : 0.1;
      } else {
        const look = cloudLook(m.sku);
        const col = toneColor(m, tokenColor(look.glass));
        P.glass.material.uniforms.uColor.value.copy(col);
        P.globeMat.color.copy(col);
        P.halo.material.color.copy(col);
        P.halo.material.opacity = dim ? 0.08 : look.haloOp;
        P.ring.material.color.copy(dim ? C.slate : tokenColor(look.ring));
        P.ring.material.opacity = dim ? 0.28 : look.ringOp;
        if (P.ring2) P.ring2.material.color.copy(dim ? C.slate : tokenColor(look.glass));
        (P.orbits || []).forEach((o) => {
          const token = o.userData && o.userData.tone ? o.userData.tone : "a";
          if (o.material) o.material.color.copy(dim ? C.slate : tokenColor(token));
        });
        if (P.moon && P.moon.material) {
          const token = P.moon.userData && P.moon.userData.tone ? P.moon.userData.tone : "b";
          P.moon.material.color.copy(dim ? C.slate : tokenColor(token));
        }
        P.moon.visible = !dim;
      }
      if (n.link) paintLink(n.link, dim ? "dim" : "lit");
    });
    paintFocus();
  }

  /* ---------- Size ---------- */
  let W = 0, H = 0, R = 1;
  function resize() {
    const r = host.getBoundingClientRect();
    W = Math.max(1, Math.round(r.width));
    H = Math.max(1, Math.round(r.height));
    R = Math.min(W, H) * rFrac;
    renderer.setSize(W, H, false);
    canvas.style.width = W + "px";
    canvas.style.height = H + "px";
    camera.left = -W / 2; camera.right = W / 2; camera.top = H / 2; camera.bottom = -H / 2;
    camera.updateProjectionMatrix();
    root.scale.setScalar(R);
  }
  resize();
  if (typeof ResizeObserver === "function") {
    let roRaf = 0;
    const ro = new ResizeObserver(() => {
      if (roRaf) return;
      roRaf = requestAnimationFrame(() => { roRaf = 0; resize(); wake(true); });
    });
    ro.observe(host);
    cleanups.push(() => { ro.disconnect(); if (roRaf) cancelAnimationFrame(roRaf); });
  }
  const onVis = () => { if (!document.hidden) wake(true); };
  document.addEventListener("visibilitychange", onVis);
  cleanups.push(() => document.removeEventListener("visibilitychange", onVis));

  /* Pointer over #holo-stage drives uLight. Outside the stage, or with reduced motion, the light rests. */
  const stageEl = host.closest ? host.closest("#holo-stage") : null;
  function pointerToLight(e) {
    if (reduced() || !stageEl) { pointerOver = false; return; }
    const r = stageEl.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) { pointerOver = false; return; }
    const nx = ((e.clientX - r.left) / r.width) * 2 - 1;
    const ny = -(((e.clientY - r.top) / r.height) * 2 - 1);
    if (nx < -1 || nx > 1 || ny < -1 || ny > 1) { pointerOver = false; return; }
    pointerOver = true;
    lightTarget.set(Math.max(-1, Math.min(1, nx)), Math.max(-1, Math.min(1, ny)));
    if (active) { pointer.tx = Math.max(-1, Math.min(1, nx)); pointer.ty = Math.max(-1, Math.min(1, ny)); }
    wake(true);
  }
  function pointerDown(e) {
    if (reduced() || !active || !stageEl) return;
    if (typeof e.button === "number" && e.button !== 0) return;
    const hr = host.getBoundingClientRect();
    const lab = e.target && e.target.closest ? e.target.closest("[data-holo-node]") : null;
    const key = lab ? lab.getAttribute("data-holo-node") : "";
    const nd = key ? nodes.get(key) : null;
    if (nd && nd.m) { ripple(nd.m.x, nd.m.y, nd.m.kind === "core" ? 0.34 : 0.3, true); return; }
    const x = (e.clientX - hr.left - W / 2) / R;
    const y = -(e.clientY - hr.top - H / 2) / R;
    if (Math.hypot(x, y) > 1.25) return;
    ripple(x, y, 0.36, false);
  }
  function pointerLeft() {
    pointerOver = false;
    pointer.tx = 0; pointer.ty = 0;
    if (!reduced()) wake(true);
  }
  if (stageEl) {
    stageEl.addEventListener("pointermove", pointerToLight);
    stageEl.addEventListener("pointerleave", pointerLeft);
    stageEl.addEventListener("pointerdown", pointerDown);
    cleanups.push(() => {
      stageEl.removeEventListener("pointerdown", pointerDown);
      stageEl.removeEventListener("pointermove", pointerToLight);
      stageEl.removeEventListener("pointerleave", pointerLeft);
    });
  }

  /* ---------- Frame loop ---------- */
  let last = 0;
  let clock = 0;
  let slowSince = 0;
  const v3 = new THREE.Vector3();
  function wake(force) {
    if (disposed || rafId) return;
    if (force) needsFrame = true;
    rafId = requestAnimationFrame(frame);
  }
  let needsFrame = true;
  function animate(dt) {
    const tt = clock;
    if (reduced()) lightTarget.set(0.22, 0.35);
    // At rest the key light drifts on a slow Lissajous so the glass sheen never sits frozen.
    else if (!pointerOver) lightTarget.set(0.22 + Math.sin(tt * 0.21) * 0.08, 0.35 + Math.cos(tt * 0.17) * 0.06);
    breathU.value = reduced() ? 0.5 : 0.5 + 0.5 * Math.sin(tt * 0.62);
    const damp = dt > 0 ? (1 - Math.exp(-dt * 16)) : 1;
    uLight.lerp(lightTarget, damp);
    const t = clock;
    // v50 shared shader clock + live NUC load (CPU or NPU, whichever is higher) smoothed at ~3/s.
    timeU.value = clock;
    loadPoll -= dt;
    if (loadPoll <= 0) { loadPoll = 0.5; loadTarget = readNucLoad(); }
    loadU.value += (loadTarget - loadU.value) * (dt > 0 ? Math.min(1, dt * 3) : 1);
    corePhase += dt * (1.1 + 2.6 * loadU.value);
    radarU.uColA.value.copy(C.a);
    radarU.uColB.value.copy(C.b);
    radarU.uAngle.value = -clock * 0.9;
    function liftGlow(sprite, active, phase) {
      if (!sprite) return;
      const base = sprite.userData.glowBase;
      if (!(base > 0)) return;
      const lift = active ? 1.13 + Math.sin(t * 1.45 + phase) * 0.025 : 1;
      sprite.scale.setScalar(base * lift);
    }
    nodes.forEach((n) => {
      const m = n.m || {};
      const P = n.parts;
      const lit = !(m.state === "offline" || m.state === "stale");
      if (n.kind === "core") {
        const k = lit ? (m.state === "busy" ? 1.6 : 1) : 0;
        P.globe.rotation.y += dt * 0.32 * k;
        P.globe.rotation.x = 0.35;
        P.ico.rotation.y -= dt * 0.12 * k;
        P.ico.rotation.x += dt * 0.05 * k;
        P.ringB.rotation.z += dt * 0.05 * k;
        P.ticks.rotation.z += dt * 0.05 * k;
        const oa = t * 0.45;
        P.arc.position.set(Math.cos(oa) * P.r * 1.95, Math.sin(oa) * P.r * 1.95, 0);
        P.npu.position.set(Math.cos(oa + Math.PI) * P.r * 1.95, Math.sin(oa + Math.PI) * P.r * 1.95, 0);
        P.arc.rotation.y += dt * 0.9 * k; P.npu.rotation.y -= dt * 0.7 * k;
        P.npu.rotation.x = 0.4;
        const breathe = 1 + Math.sin(t * 1.4) * 0.05 * k;
        const coreLift = lit && m.state === "busy" ? 1.13 + Math.sin(t * 1.45) * 0.025 : 1;
        P.halo.scale.setScalar(P.r * 7.5 * breathe * coreLift);
        P.energyU.uPhase.value = corePhase;
        P.energyU.uAlive.value = lit ? 1 : 0.12;
        P.energyU.uColA.value.copy(C.a);
        P.energyU.uColB.value.copy(C.b);
      } else if (n.kind === "rig") {
        P.rig.rotation.y = -0.62 + Math.sin(t * 0.35) * 0.14;
        P.rig.rotation.x = -0.42 + Math.sin(t * 0.27) * 0.04;
        P.built.forEach((b, i) => {
          const card = (m.cards || [])[i] || {};
          const util = lit && typeof card.util === "number" ? Math.max(0, Math.min(100, card.util)) : 0;
          // Real util drives fan speed: 0% still, 100% ~ 3 rev/s.
          const w = util > 0 ? (0.6 + util * 0.18) : 0;
          b.fans.forEach((f, j) => { f.rotation.z -= dt * w * (j ? 1.04 : 1); });
        });
        const isLinked = Boolean(m.linked && (m.cards || []).length >= 2);
        const linked = lit && isLinked;
        P.braid1.visible = isLinked;
        P.braid2.visible = isLinked;
        if (P.bridge) P.bridge.visible = isLinked;
        if (P.beam) P.beam.visible = isLinked;
        if (P.bead) P.bead.visible = isLinked;
        if (isLinked) {
          const bw = linked ? 0.35 : 0.04;
          P.braid1.rotation.z += dt * bw;
          P.braid2.rotation.z -= dt * bw;
          if (P.bead && P.beam) {
            if (linked) {
              const pos = P.beam.geometry.getAttribute("position");
              const ph = (t * 0.8) % 1;
              const pp = ph < 0.5 ? ph * 2 : 2 - ph * 2;
              v3.set(pos.getX(0) + (pos.getX(1) - pos.getX(0)) * pp, pos.getY(0) + (pos.getY(1) - pos.getY(0)) * pp, pos.getZ(0) + (pos.getZ(1) - pos.getZ(0)) * pp);
              P.bead.position.copy(v3);
              P.bead.material.opacity = 0.95;
              P.beam.material.opacity = 0.75;
            } else {
              P.bead.material.opacity = 0;
              P.beam.material.opacity = 0.3;
            }
          }
        }
        liftGlow(P.halo, lit && (m.state === "busy" || m.state === "waking" || isLinked), 0);
      } else {
        const k = lit ? 1 : 0;
        P.globe.rotation.y += dt * 0.4 * k;
        P.globe.rotation.x = 0.4;
        P.orbits.forEach((o, i) => { o.rotation.z += dt * (0.25 + i * 0.12) * (i % 2 ? -1 : 1) * k; });
        const ma = t * 0.9 + (n.sig.length % 7);
        P.moon.position.set(Math.cos(ma) * P.r * 1.55, Math.sin(ma) * P.r * 0.55, 0);
        liftGlow(P.halo, lit && (m.state === "busy" || m.pulse === "running"), 1.2);
      }
      if (n.link) {
        const mode = lit ? m.pulse : "";
        n.link.beads.forEach((b, i) => {
          if (!mode) { b.material.opacity = 0; return; }
          const speed = mode === "running" ? 0.55 : 0.16;
          const ph = (t * speed + i / n.link.beads.length) % 1;
          if (mode === "recent" && i > 0) { b.material.opacity = 0; return; }
          n.link.strands[0].curve.getPoint(ph, v3);
          b.position.copy(v3);
          b.material.opacity = Math.sin(Math.PI * ph) * (mode === "running" ? 1 : 0.7);
        });
        // v50 conduit motes: strong while the lane computes or runs a job, faint after a recent job, off when idle.
        const pu = n.link.particles && n.link.particles.u;
        if (pu) {
          const running = lit && (mode === "running" || m.state === "busy");
          const tgt = running ? 1 : (lit && mode === "recent") ? 0.5 : 0;
          pu.uAct.value += (tgt - pu.uAct.value) * (dt > 0 ? Math.min(1, dt * 8) : 1);
          pu.uSpeed.value = running ? 0.5 : 0.18;
          pu.uColA.value.copy(C.a);
          pu.uColB.value.copy(C.b);
        }
      }
    });
    // v49 damped spring parallax (semi-implicit Euler, sub-stepped so a long frame never overshoots)
    if (dt > 0) {
      let left = dt;
      while (left > 0) {
        const h = Math.min(left, 1 / 120);
        pointer.vx += (SPRING_K * (pointer.tx - pointer.x) - SPRING_C * pointer.vx) * h;
        pointer.vy += (SPRING_K * (pointer.ty - pointer.y) - SPRING_C * pointer.vy) * h;
        pointer.x += pointer.vx * h;
        pointer.y += pointer.vy * h;
        left -= h;
      }
    }
    motes.forEach((L, i) => {
      L.g.position.set(pointer.x * L.depth, pointer.y * L.depth, 0);
      L.pts.rotation.z = t * L.spin;
      L.pts.position.set(Math.sin(t * 0.13 + L.phase) * 0.012, Math.cos(t * 0.11 + L.phase) * 0.01, 0);
      L.mat.opacity = L.base * (0.72 + 0.28 * Math.sin(t * (0.55 + i * 0.17) + L.phase));
    });
    animateFocus(dt);
    animateRipples(dt);
  }
  function frame(now) {
    rafId = 0;
    if (disposed) return;
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 0.016;
    const frameMs = last ? now - last : 16;
    last = now;
    const moving = active && !document.hidden && !reduced() && !still;
    if (moving) {
      clock += dt;
      animate(dt);
      if (active && !document.hidden && frameMs > SLOW_FRAME_MS && frameMs < 140) {
        if (!slowSince) slowSince = now;
        else if (now - slowSince > SLOW_WINDOW_MS) { still = true; host.classList.add("is-still"); }
      } else slowSince = 0;
    } else if (needsFrame) {
      if (focus.group && focus.group.visible) focus.t = Math.max(focus.t, 0.2);   // still frames show the settled reticle
      animate(0);
    }
    if (moving || needsFrame) {
      needsFrame = false;
      renderer.render(scene, camera);
      if (!readyFired) { readyFired = true; try { onReady(); } catch (_) {} }
    }
    if (moving) rafId = requestAnimationFrame(frame);
    else last = 0;
  }

  applyTheme();
  wake(true);
  return api;
}
