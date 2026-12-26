/*
 * Cavalier Spatial Core (v20, REQ-9 / B1)
 * Lazily imported by app.js only when Spatial Mode is ON, so 2D mode pays zero WebGL cost.
 *
 * Data honesty (F0): every visual reads from the shared telemetry bridge
 * (window.__cavalierTelemetry). Missing or stale telemetry renders dim and still.
 * Nothing here animates without a live field behind it.
 *
 * Guardrails: DPR cap, RAF pause when hidden or offscreen, render loop sleeps when the
 * scene is static, battery + frame-time governor, WebGL context-loss fallback, and a
 * full dispose() so toggling 3D off and on never leaks contexts.
 *
 * v28 (REQ-17): theme presets recolor the specular rim, key light and shipping sweep live via
 * the window "cavalier:theme" event (palette on window.__cavalierTheme).
 *
 * v37 (Pass 20): live deck mood via setMood(mood) and the F0 "mood" key. An outer orbital tick
 * arc and an inner pulse ring ease their colour and angular velocity between four moods:
 * ready (calm accent orbit), thinking (champagne acceleration + inner pulse), attention (warm
 * amber whisper) and halted (restrained crimson tint, slowed orbit). Rotation only runs while a
 * live field backs it, and stops entirely under prefers-reduced-motion.
 */
import * as THREE from "/vendor/three.module.js?v=102";

const PALETTE = {
  champagne: 0xDFB977,
  champagneSoft: 0xEBD09B,
  emerald: 0x4ADE80,
  amber: 0xF5B841,
  crimson: 0xFB7185,
  velvet: 0x8F223D,
  neutral: 0xFFF5E8,
};

function themeHex(key, fallback) {
  const t = typeof window !== "undefined" ? window.__cavalierTheme : null;
  const v = t && t[key];
  return typeof v === "number" && v >= 0 && v <= 0xFFFFFF ? v : fallback;
}
const THEME_SETTLE_FRAMES = 30;

const LINKS = ["NOD", "DIFFUSER", "THALADEX", "STREAMLINE"];
/* Arc placement mirrors the 2D SVG ring: Nod top right, Streamline top left,
 * Thaladex bottom left, Diffuser bottom right (radians, counterclockwise from +x). */
const ARC_START = { NOD: 0.21, STREAMLINE: 1.68, THALADEX: 3.35, DIFFUSER: 4.82 };
const ARC_LEN = 1.25;

const STATUS_FRESH_MS = 30000;   // presence "idle" breath only while status is fresh
const SIGNAL_STALE_MS = 90000;   // arcs and GPU ring go dim beyond this
const MAX_TILT = (8 * Math.PI) / 180;
const BASE_TILT_X = -0.32;       // gentle forward tilt of the orbital plane
const SLOW_FRAME_MS = 95;
const SLOW_WINDOW_MS = 8000;
const BATTERY_FLOOR = 0.30;
const GPU_SEGMENTS = 128;
const TICK_COUNT = 72;
/* Mood targets: omega = orbit angular velocity (rad/s), mix = blend from the ready hue toward the
 * mood hue, op = tick arc opacity, pulse = inner pulse ring strength. */
const MOODS = {
  ready: { omega: 0.14, op: 0.6, pulse: 0 },
  thinking: { omega: 0.85, op: 0.9, pulse: 1 },
  attention: { omega: 0.14, op: 0.78, pulse: 0 },
  halted: { omega: 0.035, op: 0.66, pulse: 0 },
};
const MOOD_EASE = 1.6;   // colour + velocity lerp rate: slow, organic transitions

function radialTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(64, 64, 8, 64, 64, 64);
  grad.addColorStop(0, "rgba(255,255,255,0.9)");
  grad.addColorStop(0.45, "rgba(255,255,255,0.35)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/**
 * start({ wrap, hero, telemetry, mobile, onReady, onFallback }) -> { dispose }
 * Throws nothing: any setup failure is routed to onFallback(reason).
 */
export function start(opts) {
  const wrap = opts.wrap;
  const hero = opts.hero || wrap;
  const bridge = opts.telemetry;
  const onReady = typeof opts.onReady === "function" ? opts.onReady : () => {};
  const onFallback = typeof opts.onFallback === "function" ? opts.onFallback : () => {};

  let disposed = false;
  let fellBack = false;
  const cleanups = [];
  const disposables = [];
  let renderer = null;
  let rafId = 0;

  function fallback(reason) {
    if (disposed || fellBack) return;
    fellBack = true;
    api.dispose();
    try { onFallback(reason); } catch (_) {}
  }

  let pausedByRail = false;
  const api = {
    /* v37: ready | thinking | attention | halted. Unknown values settle to ready. */
    setMood(mood) {
      if (disposed) return;
      const m = MOODS[mood] ? mood : "ready";
      if (m === live.mood) return;
      live.mood = m;
      wake();
    },
    /* v31 REQ-20: Compact Rail pauses the medallion (zero GPU) and wakes it on expand. */
    setPaused(on) {
      if (disposed) return;
      pausedByRail = Boolean(on);
      if (pausedByRail) sleep(); else wake();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
      while (cleanups.length) {
        try { cleanups.pop()(); } catch (_) {}
      }
      disposables.forEach((d) => { try { d.dispose(); } catch (_) {} });
      disposables.length = 0;
      if (renderer) {
        try { renderer.dispose(); renderer.forceContextLoss(); } catch (_) {}
        const el = renderer.domElement;
        if (el && el.parentNode) el.parentNode.removeChild(el);
        renderer = null;
      }
    },
  };

  if (!wrap || !bridge) {
    fallback("no-host");
    return api;
  }

  /* ---------- Renderer (fails soft) ---------- */
  const canvas = document.createElement("canvas");
  canvas.id = "rail-core-canvas";
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "Cavalier crest with live link telemetry");
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      alpha: true,
      antialias: true,
      powerPreference: "low-power",
      preserveDrawingBuffer: false,
    });
  } catch (_) {
    renderer = null;
  }
  if (!renderer || !renderer.getContext()) {
    fallback("webgl-unavailable");
    return api;
  }
  const dpr = Math.min(window.devicePixelRatio || 1, opts.mobile ? 1.5 : 2);
  const size = Math.max(64, Math.round(wrap.clientWidth || 120));
  renderer.setPixelRatio(dpr);
  renderer.setSize(size, size, false);
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  wrap.insertBefore(canvas, wrap.firstChild);

  const onLost = (e) => { e.preventDefault(); fallback("webgl-context-lost"); };
  canvas.addEventListener("webglcontextlost", onLost);
  cleanups.push(() => canvas.removeEventListener("webglcontextlost", onLost));

  /* ---------- Scene ---------- */
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(28, 1, 0.1, 20);
  camera.position.set(0, 0, 5);
  camera.lookAt(0, 0, 0);

  scene.add(new THREE.AmbientLight(0xffffff, 0.55));
  const key = new THREE.DirectionalLight(PALETTE.champagneSoft, 2.2);
  key.position.set(-1.6, 2.2, 3);
  scene.add(key);

  const rig = new THREE.Group();           // parallax target
  scene.add(rig);
  const orbit = new THREE.Group();         // tilted orbital plane (arcs + GPU ring)
  orbit.rotation.x = BASE_TILT_X;
  rig.add(orbit);
  const medal = new THREE.Group();         // medallion sits slightly less tilted
  medal.rotation.x = BASE_TILT_X * 0.35;
  rig.add(medal);

  function track(obj) { disposables.push(obj); return obj; }

  // Breathing glow (presence-driven only)
  const glowTex = track(radialTexture());
  const glowMat = track(new THREE.MeshBasicMaterial({
    map: glowTex, color: PALETTE.neutral, transparent: true, opacity: 0, depthWrite: false,
  }));
  const glow = new THREE.Mesh(track(new THREE.PlaneGeometry(2.5, 2.5)), glowMat);
  glow.position.z = -0.08;
  medal.add(glow);

  // Medallion disc with crest texture
  const crestMat = track(new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0 }));
  const loader = new THREE.TextureLoader();
  let crestReady = false;
  loader.load("/cavalier-hero.jpg", (tex) => {
    if (disposed) { tex.dispose(); return; }
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = Math.min(4, renderer.capabilities.getMaxAnisotropy());
    track(tex);
    crestMat.map = tex;
    crestMat.opacity = 1;
    crestMat.needsUpdate = true;
    crestReady = true;
    wake();
  }, undefined, () => fallback("crest-texture"));
  const disc = new THREE.Mesh(track(new THREE.CircleGeometry(0.84, 72)), crestMat);
  medal.add(disc);

  // Specular champagne rim
  const rimMat = track(new THREE.MeshStandardMaterial({
    color: PALETTE.champagne, metalness: 0.88, roughness: 0.3, emissive: PALETTE.champagne, emissiveIntensity: 0.08,
  }));
  const rim = new THREE.Mesh(track(new THREE.TorusGeometry(0.855, 0.024, 14, 96)), rimMat);
  medal.add(rim);

  // Halt / fault warning ring (static)
  const warnMat = track(new THREE.MeshBasicMaterial({ color: PALETTE.crimson, transparent: true, opacity: 0.9 }));
  const warn = new THREE.Mesh(track(new THREE.TorusGeometry(0.93, 0.018, 10, 96)), warnMat);
  warn.visible = false;
  medal.add(warn);

  // Shipping sweep (short champagne arc that rotates only while shipping is live)
  const sweepMat = track(new THREE.MeshBasicMaterial({ color: PALETTE.champagneSoft, transparent: true, opacity: 0.85 }));
  const sweep = new THREE.Mesh(track(new THREE.TorusGeometry(0.93, 0.014, 8, 48, 0.9)), sweepMat);
  sweep.visible = false;
  medal.add(sweep);

  // 4 link arcs
  const arcGeo = track(new THREE.TorusGeometry(1.0, 0.026, 10, 64, ARC_LEN));
  const arcs = {};
  LINKS.forEach((name) => {
    const mat = track(new THREE.MeshBasicMaterial({ color: PALETTE.neutral, transparent: true, opacity: 0.12 }));
    const m = new THREE.Mesh(arcGeo, mat);
    m.rotation.z = ARC_START[name];
    orbit.add(m);
    arcs[name] = { mat, color: new THREE.Color(PALETTE.neutral), opacity: 0.12 };
  });

  // Outer GPU load ring: neutral hairline track + flat load band whose sweep tracks util
  const gpuTrackMat = track(new THREE.MeshBasicMaterial({ color: PALETTE.neutral, transparent: true, opacity: 0.08, side: THREE.DoubleSide }));
  orbit.add(new THREE.Mesh(track(new THREE.RingGeometry(1.115, 1.125, 128, 1)), gpuTrackMat));
  const gpuGeo = track(new THREE.RingGeometry(1.1, 1.14, GPU_SEGMENTS, 1, Math.PI / 2, Math.PI * 2));
  gpuGeo.setDrawRange(0, 0);
  const gpuMat = track(new THREE.MeshBasicMaterial({ color: PALETTE.champagne, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false }));
  const gpuBand = new THREE.Mesh(gpuGeo, gpuMat);
  gpuBand.scale.x = -1; // sweep clockwise from 12 o'clock
  orbit.add(gpuBand);

  // v37: outer orbital tick arc (comet-tail fade via vertex brightness, additive glow)
  const tickPos = new Float32Array(TICK_COUNT * 6);
  const tickCol = new Float32Array(TICK_COUNT * 6);
  for (let i = 0; i < TICK_COUNT; i++) {
    const a = (i / TICK_COUNT) * Math.PI * 2;
    const long = i % 6 === 0;
    const r0 = long ? 1.158 : 1.168;
    const r1 = 1.192;
    const c = Math.cos(a), s = Math.sin(a);
    tickPos.set([c * r0, s * r0, 0, c * r1, s * r1, 0], i * 6);
    const f = 0.2 + 0.8 * Math.pow(1 - i / TICK_COUNT, 1.5);
    tickCol.set([f, f, f, f, f, f], i * 6);
  }
  const tickGeo = track(new THREE.BufferGeometry());
  tickGeo.setAttribute("position", new THREE.BufferAttribute(tickPos, 3));
  tickGeo.setAttribute("color", new THREE.BufferAttribute(tickCol, 3));
  const tickMat = track(new THREE.LineBasicMaterial({
    color: PALETTE.emerald, vertexColors: true, transparent: true, opacity: 0, depthWrite: false,
    blending: THREE.AdditiveBlending,
  }));
  const ticks = new THREE.LineSegments(tickGeo, tickMat);
  orbit.add(ticks);

  // v37: crisp inner pulse ring (thinking only), expands off the medallion rim and fades
  const pulseMat = track(new THREE.MeshBasicMaterial({
    color: PALETTE.champagneSoft, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide,
  }));
  const pulse = new THREE.Mesh(track(new THREE.RingGeometry(0.862, 0.874, 96, 1)), pulseMat);
  pulse.position.z = 0.012;
  pulse.visible = false;
  medal.add(pulse);

  const reduceMq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const onReduce = () => wake();
  if (reduceMq && reduceMq.addEventListener) {
    reduceMq.addEventListener("change", onReduce);
    cleanups.push(() => reduceMq.removeEventListener("change", onReduce));
  }

  /* ---------- Live state (preallocated, zero per-frame allocation) ---------- */
  const C = {
    neutral: new THREE.Color(PALETTE.neutral),
    emerald: new THREE.Color(PALETTE.emerald),
    amber: new THREE.Color(PALETTE.amber),
    crimson: new THREE.Color(PALETTE.crimson),
    velvet: new THREE.Color(PALETTE.velvet),
    champagne: new THREE.Color(PALETTE.champagne),
    champagneSoft: new THREE.Color(PALETTE.champagneSoft),
    white: new THREE.Color(0xffffff),
    flash: new THREE.Color(1.28, 1.2, 1.06),
  };
  const glowTarget = new THREE.Color(PALETTE.neutral);
  const rimTarget = new THREE.Color(PALETTE.champagne);
  const tickTarget = new THREE.Color(PALETTE.emerald);
  const live = {
    presence: "unknown",
    flash: 0,
    gpuTarget: 0,
    gpuCurrent: 0,
    gpuSignal: false,
    tiltX: 0, tiltY: 0, curX: 0, curY: 0,
    visible: true,
    battery: false,
    themeFrames: 0,
    mood: "ready",
    omega: 0,
    pulseAmt: 0,
  };

  /* v28: live theme. Static materials take the palette directly; per-frame targets
   * (rim, glow, arcs) ease to the new hues over a short settle window. */
  function applyTheme() {
    C.champagne.setHex(themeHex("accent", PALETTE.champagne));
    C.champagneSoft.setHex(themeHex("accentSoft", PALETTE.champagneSoft));
    C.velvet.setHex(themeHex("auraRing", PALETTE.velvet));
    rimMat.emissive.copy(C.champagne);
    key.color.copy(C.champagneSoft);
    sweepMat.color.copy(C.champagneSoft);
    live.themeFrames = THEME_SETTLE_FRAMES;
  }
  const onTheme = () => { if (!disposed) { applyTheme(); readAll(); } };
  window.addEventListener("cavalier:theme", onTheme);
  cleanups.push(() => window.removeEventListener("cavalier:theme", onTheme));

  function statusFresh(ms) { return bridge.ageMs("status") < ms; }

  function readLinks() {
    const st = bridge.get("status");
    const subs = st && st.subsystems;
    const signal = !!subs && statusFresh(SIGNAL_STALE_MS);
    for (let i = 0; i < LINKS.length; i++) {
      const name = LINKS[i];
      const a = arcs[name];
      const s = signal ? String((subs[name] || {}).status || "OFFLINE") : "";
      if (s === "ONLINE") { a.color.copy(C.emerald); a.opacity = 0.92; }
      else if (s === "DEGRADED" || s === "STALE") { a.color.copy(C.amber); a.opacity = 0.85; }
      else if (s) { a.color.copy(C.velvet); a.opacity = 0.55; }
      else { a.color.copy(C.neutral); a.opacity = 0.12; }
    }
  }

  function readGpu() {
    const st = bridge.get("status");
    const workers = st && st.diffuser && Array.isArray(st.diffuser.workers) ? st.diffuser.workers : null;
    let sum = 0;
    let n = 0;
    if (workers && statusFresh(SIGNAL_STALE_MS)) {
      for (let i = 0; i < workers.length; i++) {
        const gpus = Array.isArray(workers[i].gpus) ? workers[i].gpus : [];
        for (let j = 0; j < gpus.length; j++) {
          const u = Number(gpus[j].util_pct);
          if (gpus[j].util_pct != null && Number.isFinite(u)) { sum += Math.max(0, Math.min(100, u)); n++; }
        }
      }
    }
    live.gpuSignal = n > 0;
    live.gpuTarget = n ? sum / n / 100 : 0;
  }

  function readPresence() {
    const p = bridge.get("presence");
    live.presence = typeof p === "string" && p ? p : "unknown";
  }

  function readAll() {
    readPresence();
    const m = bridge.get("mood");
    if (typeof m === "string" && m) api.setMood(m);
    readLinks();
    readGpu();
    wake();
  }

  cleanups.push(bridge.subscribe("status", readAll));
  cleanups.push(bridge.subscribe("presence", readAll));
  cleanups.push(bridge.subscribe("mood", (m) => api.setMood(m)));
  cleanups.push(bridge.subscribe("presenceStep", () => {
    if (live.presence === "thinking") { live.flash = 1; wake(); }
  }));

  /* ---------- Pointer parallax (damped, <= 8 deg) ---------- */
  const onMove = (e) => {
    const r = hero.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const nx = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width) * 2 - 1));
    const ny = Math.max(-1, Math.min(1, ((e.clientY - r.top) / r.height) * 2 - 1));
    live.tiltY = nx * MAX_TILT;
    live.tiltX = ny * MAX_TILT;
    wake();
  };
  const onLeave = () => { live.tiltX = 0; live.tiltY = 0; wake(); };
  hero.addEventListener("pointermove", onMove, { passive: true });
  hero.addEventListener("pointerleave", onLeave, { passive: true });
  cleanups.push(() => {
    hero.removeEventListener("pointermove", onMove);
    hero.removeEventListener("pointerleave", onLeave);
  });

  /* ---------- Visibility: hidden tab or offscreen rail pauses all GPU work ---------- */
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

  /* ---------- Battery guardrail ---------- */
  if (navigator.getBattery) {
    navigator.getBattery().then((bat) => {
      if (disposed) return;
      const check = () => {
        if (!bat.charging && bat.level < BATTERY_FLOOR) fallback("battery-low");
      };
      bat.addEventListener("levelchange", check);
      bat.addEventListener("chargingchange", check);
      cleanups.push(() => {
        bat.removeEventListener("levelchange", check);
        bat.removeEventListener("chargingchange", check);
      });
      check();
    }).catch(() => {});
  }

  /* ---------- Frame loop with 60fps governor ---------- */
  let lastT = 0;
  let avgFrame = 16.7;
  let slowSince = 0;
  let readyFired = false;

  function sleep() {
    if (rafId) cancelAnimationFrame(rafId);
    rafId = 0;
    lastT = 0;
    slowSince = 0;
  }

  function wake() {
    if (disposed || rafId || pausedByRail || document.hidden || !live.visible) return;
    lastT = 0;
    slowSince = 0;
    rafId = requestAnimationFrame(frame);
  }

  function damp(cur, target, k, dt) {
    return cur + (target - cur) * (1 - Math.exp(-k * dt));
  }

  function frame(t) {
    rafId = 0;
    if (disposed) return;
    const dt = lastT ? Math.min(0.1, (t - lastT) / 1000) : 1 / 60;

    // Governor: rolling frame time above 20ms for 3 continuous seconds falls back to 2D.
    if (lastT) {
      const _fdt = t - lastT; if (_fdt > 0 && _fdt < 120) avgFrame += (_fdt - avgFrame) * 0.1;
      if (avgFrame > SLOW_FRAME_MS) {
        if (!slowSince) slowSince = t;
        else if (t - slowSince > SLOW_WINDOW_MS) { fallback("frame-budget"); return; }
      } else {
        slowSince = 0;
      }
    }
    lastT = t;

    const p = live.presence;
    const secs = t / 1000;
    let animating = false;

    // Presence glow + rim
    let glowOpacity = 0.0;
    warn.visible = false;
    sweep.visible = false;
    rimTarget.copy(C.champagne);
    if (p === "halt" || p === "fault") {
      glowTarget.copy(C.crimson);
      rimTarget.copy(C.velvet);
      glowOpacity = 0.32;
      warn.visible = true;
    } else if (p === "thinking") {
      glowTarget.copy(C.amber);
      glowOpacity = 0.34 + 0.2 * (0.5 + 0.5 * Math.sin(secs * 3.4));
      animating = true;
    } else if (p === "shipping") {
      glowTarget.copy(C.champagneSoft);
      glowOpacity = 0.38;
      sweep.visible = true;
      sweep.rotation.z = -secs * 1.6;
      animating = true;
    } else if (p === "waiting") {
      glowTarget.copy(C.champagne);
      rimTarget.copy(C.champagneSoft);
      glowOpacity = 0.42;
    } else if (p === "idle" && statusFresh(STATUS_FRESH_MS)) {
      glowTarget.lerpColors(C.emerald, C.champagne, 0.5 + 0.5 * Math.sin(secs * 0.37));
      glowOpacity = 0.18 + 0.1 * (0.5 + 0.5 * Math.sin(secs * 0.9));
      animating = true;
    } else if (p === "degraded") {
      glowTarget.copy(C.amber);
      glowOpacity = 0.14;
    } else {
      glowTarget.copy(C.neutral); // unknown / stale: dim and still
      glowOpacity = 0.05;
    }

    // Step flash (real Nod step only), decays quickly
    if (live.flash > 0.002) {
      live.flash = damp(live.flash, 0, 7, dt);
      glowOpacity += 0.35 * live.flash;
      crestMat.color.lerpColors(C.white, C.flash, live.flash);
      animating = true;
    } else if (live.flash !== 0) {
      live.flash = 0;
      crestMat.color.copy(C.white);
    }
    const dimCrest = p === "unknown" || p === "stale";
    if (crestReady) crestMat.opacity = dimCrest ? 0.72 : 1;

    glowMat.color.lerp(glowTarget, 1 - Math.exp(-8 * dt));
    glowMat.opacity = damp(glowMat.opacity, Math.min(0.75, glowOpacity), 8, dt);
    rimMat.color.lerp(rimTarget, 1 - Math.exp(-8 * dt));
    if (live.themeFrames > 0) { live.themeFrames--; animating = true; }
    if (Math.abs(glowMat.opacity - Math.min(0.75, glowOpacity)) > 0.003) animating = true;

    // Link arcs ease to their live colour
    for (let i = 0; i < LINKS.length; i++) {
      const a = arcs[LINKS[i]];
      a.mat.color.lerp(a.color, 1 - Math.exp(-8 * dt));
      a.mat.opacity = damp(a.mat.opacity, a.opacity, 8, dt);
      if (Math.abs(a.mat.opacity - a.opacity) > 0.003) animating = true;
    }

    // GPU band: sweep follows real aggregate util; neutral hairline when 0% or no signal
    const target = live.gpuSignal ? live.gpuTarget : 0;
    live.gpuCurrent = damp(live.gpuCurrent, target, 5, dt);
    if (Math.abs(live.gpuCurrent - target) > 0.002) animating = true;
    else live.gpuCurrent = target;
    const segs = Math.round(live.gpuCurrent * GPU_SEGMENTS);
    gpuGeo.setDrawRange(0, segs * 6);
    gpuMat.opacity = segs ? 0.28 + 0.6 * live.gpuCurrent : 0;
    gpuMat.color.copy(live.gpuCurrent > 0.85 ? C.amber : C.champagne);

    // v37 mood: tick arc hue + angular velocity + inner pulse, all eased (never snapped).
    const reduce = Boolean(reduceMq && reduceMq.matches);
    const mood = live.mood;
    const md = MOODS[mood] || MOODS.ready;
    // Rotation needs a live field: fresh status, or a real chatBusy turn for thinking.
    const backed = mood === "thinking" || statusFresh(STATUS_FRESH_MS);
    if (mood === "thinking") tickTarget.copy(C.champagne);
    else if (mood === "halted") tickTarget.lerpColors(C.neutral, C.crimson, 0.62);
    else if (mood === "attention") tickTarget.lerpColors(C.champagne, C.amber, 0.7 + 0.2 * (reduce ? 0.5 : 0.5 + 0.5 * Math.sin(secs * 0.8)));
    else tickTarget.lerpColors(C.emerald, C.champagne, 0.32);
    const ease = 1 - Math.exp(-MOOD_EASE * dt);
    tickMat.color.lerp(tickTarget, ease);
    const omegaT = reduce || !backed ? 0 : md.omega;
    live.omega = damp(live.omega, omegaT, MOOD_EASE, dt);
    if (Math.abs(live.omega) < 1e-4 && omegaT === 0) live.omega = 0;
    ticks.rotation.z = (ticks.rotation.z - live.omega * dt) % (Math.PI * 2);
    const opT = backed ? md.op : md.op * 0.35;
    tickMat.opacity = damp(tickMat.opacity, opT, MOOD_EASE * 2, dt);
    live.pulseAmt = damp(live.pulseAmt, md.pulse, MOOD_EASE * 2, dt);
    if (live.pulseAmt > 0.004) {
      pulse.visible = true;
      pulseMat.color.copy(C.champagneSoft);
      if (reduce) {
        pulse.scale.setScalar(1.045);
        pulseMat.opacity = 0.32 * live.pulseAmt;
      } else {
        const ph = (secs / 1.5) % 1;
        pulse.scale.setScalar(1 + 0.13 * ph);
        pulseMat.opacity = 0.6 * live.pulseAmt * Math.pow(1 - ph, 1.6);
        animating = true;
      }
    } else {
      pulse.visible = false;
      live.pulseAmt = 0;
    }
    if (live.omega !== 0) animating = true;
    if (Math.abs(tickMat.opacity - opT) > 0.003) animating = true;
    if (Math.abs(tickMat.color.r - tickTarget.r) + Math.abs(tickMat.color.g - tickTarget.g) + Math.abs(tickMat.color.b - tickTarget.b) > 0.004) animating = true;

    // Parallax
    live.curX = damp(live.curX, live.tiltX, 6, dt);
    live.curY = damp(live.curY, live.tiltY, 6, dt);
    if (Math.abs(live.curX - live.tiltX) > 1e-4 || Math.abs(live.curY - live.tiltY) > 1e-4) animating = true;
    rig.rotation.x = live.curX;
    rig.rotation.y = live.curY;

    renderer.render(scene, camera);
    if (!readyFired && crestReady) {
      readyFired = true;
      try { onReady(); } catch (_) {}
    }

    // Sleep when the scene is still (halt, waiting, stale): zero idle GPU burn.
    if ((animating || !crestReady) && !pausedByRail && !document.hidden && live.visible) {
      rafId = requestAnimationFrame(frame);
    } else {
      lastT = 0;
      slowSince = 0;
    }
  }

  applyTheme();
  live.themeFrames = 0;
  readAll();
  return api;
}
