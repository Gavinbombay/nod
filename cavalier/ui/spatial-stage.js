/*
 * Cavalier Spatial Stage (v22, REQ-11): shared 3D glass-hub backdrop.
 * Lazily imported by app.js only when Spatial Mode is ON. 2D mode never loads this file and
 * creates zero WebGL contexts; it keeps the crisp CSS velvet backdrop.
 *
 * One fixed, full-viewport canvas sits behind #mfd-shell (z-index 0, pointer-events none).
 * The scene is architectural, not sci-fi: a perspective hairline floor grid with concentric
 * radar rings receding into velvet darkness, a horizon light field, and a few faint floating
 * ring ribbons. Champagne hairlines stay at 0.10 to 0.18 opacity.
 *
 * Data honesty (F0): hue, intensity and motion read only from window.__cavalierTelemetry.
 *   idle (fresh status)   calm velvet, soft champagne/emerald horizon, slow ribbon drift
 *   thinking              warm golden-amber horizon lift, slightly livelier drift
 *   shipping              champagne sheen pulse rolling out across the floor rings
 *   waiting / degraded    static champagne / dim amber, no motion
 *   halt / fault          calm static crimson tint, zero ambient motion
 *   unknown / stale       dim neutral, still
 *
 * Camera: each primary bay (chat, social, system/Fleet, apps) owns a distinct subtle yaw and
 * elevation. setBay() eases between them over ~450ms so the glass panels glide through one
 * space. Pointer parallax is damped and capped at 3 degrees.
 *
 * v35 (Pass 18): parallax is now a heavily damped micro-offset (<= 1.6 deg plus a tiny camera
 * translation) and only runs on a fine desktop pointer: never with prefers-reduced-motion,
 * never on coarse / touch pointers, and never outside Spatial 3D mode. A dedicated HALT
 * channel (status.halted) eases the sky bloom, horizon and ribbons toward a restrained crimson
 * whisper while HALT is armed, then interpolates back to the active theme palette.
 *
 * v28 (REQ-17): setLocked(true) puts the stage in a telemetry-free locked state for the PIN
 * gate: presence is ignored entirely and the horizon only breathes softly in the theme accent.
 * Theme presets arrive on the window "cavalier:theme" event (palette on window.__cavalierTheme)
 * and recolor the floor grid, sky, horizon and ribbons live with zero reload.
 *
 * Guardrails: DPR capped at 1.5, ambient-only frames throttled to ~30fps, the loop sleeps
 * when nothing moves, pauses when document.hidden, zero allocations inside frame(), frame-time
 * + battery governor, context-loss fallback, and a full dispose().
 */
import * as THREE from "/vendor/three.module.js?v=108";

const COL = {
  void: 0x090609,
  velvetDeep: 0x130B12,
  velvet: 0x8F223D,
  champagne: 0xDFB977,
  champagneSoft: 0xEBD09B,
  emerald: 0x4ADE80,
  amber: 0xF5B841,
  crimson: 0xFB7185,
  neutral: 0xFFF5E8,
};

/* v28: live theme palette (published by app.js). Falls back to Nocturne Velvet. */
function themeHex(key, fallback) {
  const t = typeof window !== "undefined" ? window.__cavalierTheme : null;
  const v = t && t[key];
  return typeof v === "number" && v >= 0 && v <= 0xFFFFFF ? v : fallback;
}
const LOCK_BREATH_RATE = 0.0011;  // ~5.7s calm breathing cycle while the PIN gate is up

/* Distinct subtle angle per primary bay (radians). Order matches softkeys 1 to 4. */
const BAYS = {
  chat: { yaw: -0.20, pitch: -0.105, x: -0.9 },
  social: { yaw: -0.07, pitch: -0.085, x: -0.3 },
  system: { yaw: 0.07, pitch: -0.150, x: 0.3 },
  apps: { yaw: 0.20, pitch: -0.095, x: 0.9 },
};
const PAN_MS = 180;                             // v50 kinetic: bay pans snap in ~180ms (was 450ms)
const MAX_PARALLAX = (1.6 * Math.PI) / 180;   // v35: tighter, luxury-glass depth (was 3 deg)
const PARALLAX_POS_X = 0.12;                   // v35: camera micro-offset in world units
const PARALLAX_POS_Y = 0.05;
const PARALLAX_DAMP = 7.5;                     // v35: heavily damped (was 4.5)
const HALT_DAMP = 1.8;                         // v35: ~1.2s ease into and out of the HALT whisper
const HALT_AURA = 0x6E1A2C;                    // restrained deep crimson for the sky bloom
const HALT_AURA_MIX = 0.55;
const HALT_RIBBON_MIX = 0.38;
const HALT_HORIZON_LIFT = 0.012;
const DPR_CAP = 1.5;
const STATUS_FRESH_MS = 30000;
const AMBIENT_FRAME_MS = 33;      // ambient drift renders at ~30fps; pans and parallax run full rate
const SLOW_FRAME_MS = 95;
const SLOW_WINDOW_MS = 8000;
const BATTERY_FLOOR = 0.30;
const CAM_Y = 2.15;
const CAM_Z = 8.5;

const FLOOR_VERT = /* glsl */`
varying vec3 vW;
void main() {
  vec4 w = modelMatrix * vec4(position, 1.0);
  vW = w.xyz;
  gl_Position = projectionMatrix * viewMatrix * w;
}`;

const FLOOR_FRAG = /* glsl */`
uniform vec3 uLine;
uniform vec3 uTint;
uniform float uGrid;
uniform float uTintAmt;
uniform float uSheen;
uniform float uSheenR;
varying vec3 vW;

float hair(float coord) {
  float fw = max(fwidth(coord), 1e-4);
  float d = abs(fract(coord - 0.5) - 0.5) / fw;
  // Fade lines out as they compress toward the horizon to avoid moire shimmer.
  return (1.0 - min(d, 1.0)) * (1.0 - smoothstep(0.18, 0.55, fw));
}

void main() {
  vec2 p = vW.xz;
  float r = length(p);
  float grid = max(hair(p.x / 2.4), hair(p.y / 2.4)) * 0.62;
  float rings = hair(r / 4.0);
  float fade = 1.0 - smoothstep(7.0, 52.0, r);
  float lines = max(grid, rings) * fade;

  // Horizon light pooling on the far floor, tinted by live presence.
  float pool = smoothstep(14.0, 44.0, r) * (1.0 - smoothstep(48.0, 70.0, r));
  // Shipping sheen: one soft band rolling outward across the rings.
  float sheen = exp(-pow((r - uSheenR) / 1.6, 2.0)) * uSheen * fade;

  vec3 col = mix(uLine, uTint, 0.28) * lines * uGrid
           + uTint * pool * uTintAmt * 0.03
           + uLine * sheen * 0.22;
  float a = clamp(lines * uGrid + pool * uTintAmt * 0.03 + sheen * 0.22, 0.0, 1.0);
  gl_FragColor = vec4(col / max(a, 1e-4), a);
  #include <colorspace_fragment>
}`;

const SKY_VERT = /* glsl */`
varying vec3 vDir;
void main() {
  vDir = normalize(position);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}`;

const SKY_FRAG = /* glsl */`
uniform vec3 uVoid;
uniform vec3 uDeep;
uniform vec3 uVelvet;
uniform vec3 uTint;
uniform float uTintAmt;
uniform float uHorizon;
varying vec3 vDir;

float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }

void main() {
  float h = vDir.y;
  vec3 col = mix(uDeep, uVoid, smoothstep(0.0, 0.55, h));
  col = mix(col, uVoid, smoothstep(0.0, -0.35, h));
  // Front-facing velvet bloom so yaw pans read as moving through a lit space.
  float front = pow(max(0.0, dot(normalize(vDir.xz + 1e-4), vec2(0.0, -1.0))), 3.0);
  col += uVelvet * front * 0.022 * exp(-pow(h / 0.22, 2.0));
  // Horizon light field.
  float band = exp(-pow((h - uHorizon) / 0.085, 2.0));
  float halo = exp(-pow((h - uHorizon) / 0.20, 2.0));
  col += uTint * uTintAmt * (band * 0.040 + halo * 0.010) * (0.55 + 0.45 * front);
  // Sub-LSB dither kills gradient banding on 8-bit panels.
  col += (hash(gl_FragCoord.xy) - 0.5) / 255.0;
  gl_FragColor = vec4(col, 1.0);
  #include <colorspace_fragment>
}`;

const RIBBON_FRAG = /* glsl */`
uniform vec3 uColor;
uniform float uOpacity;
uniform float uPhase;
uniform float uRadius;
varying vec3 vW;
void main() {
  vec2 p = vW.xz;
  float ang = atan(p.y, p.x);
  float d = abs(mod(ang - uPhase + 3.14159265, 6.2831853) - 3.14159265);
  float glint = exp(-pow(d / 0.55, 2.0));
  float across = 1.0 - abs(length(p) - uRadius) / 0.05;
  float a = clamp(across, 0.0, 1.0) * uOpacity * (0.35 + 0.65 * glint);
  gl_FragColor = vec4(uColor, a);
  #include <colorspace_fragment>
}`;

/* v50 radar sweep ring: a glowing beam with a trailing wedge that rolls around the floor rings.
 * Its angle only advances with live presence drift (same honesty rule as the ribbons), so it rests
 * still in halt / fault / stale. */
const RADAR_FRAG = /* glsl */`
uniform vec3 uColor;
uniform vec3 uBeam;
uniform float uAngle;
uniform float uOpacity;
uniform float uRadius;
varying vec3 vW;
void main() {
  vec2 p = vW.xz;
  float r = length(p);
  float ang = atan(p.y, p.x);
  float d = mod(uAngle - ang, 6.2831853);
  float trail = exp(-d * 1.4) * step(d, 3.8);
  float beam = exp(-d * d * 700.0);
  float edge = 1.0 - smoothstep(uRadius * 0.94, uRadius, r);
  float core = smoothstep(uRadius * 0.12, uRadius * 0.22, r);
  float ring = exp(-pow((r - uRadius * 0.96) / 0.09, 2.0)) * 0.5;
  float a = (trail * 0.2 + beam * 0.55 + ring * 0.45) * edge * core * uOpacity;
  gl_FragColor = vec4(mix(uColor, uBeam, beam) * a, a);
  #include <colorspace_fragment>
}`;

const RIBBONS = [
  { r: 13.5, y: 1.2, tilt: 0.05, speed: 0.040, base: 0.10 },
  { r: 21.0, y: 2.6, tilt: -0.04, speed: -0.028, base: 0.08 },
  { r: 30.0, y: 4.4, tilt: 0.03, speed: 0.020, base: 0.06 },
];

/**
 * start({ telemetry, bay, mobile, reducedMotion, onReady, onFallback })
 *   -> { dispose, setBay(name) }
 * Never throws: setup failures route to onFallback(reason).
 */
export function start(opts) {
  const bridge = opts.telemetry;
  const noop = () => {};
  const onReady = typeof opts.onReady === "function" ? opts.onReady : noop;
  const onFallback = typeof opts.onFallback === "function" ? opts.onFallback : noop;
  const reduced = !!opts.reducedMotion;
  let locked = !!opts.locked;
  const lockBreath = opts.lockBreath !== false && !reduced;   // desktop only, never reduced motion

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
    presence: "unknown",
    bay: BAYS[opts.bay] ? opts.bay : "chat",
    yaw: 0, pitch: 0, x: 0,
    fromYaw: 0, fromPitch: 0, fromX: 0,
    toYaw: 0, toPitch: 0, toX: 0,
    panStart: -1,
    px: 0, py: 0, pxT: 0, pyT: 0,
    halt: 0, haltT: 0,
    phase: 0, sheenR: 0, step: 0,
    lastRender: 0,
  };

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
    },
    setLocked(on) {
      if (disposed) return;
      const next = !!on;
      if (next === locked) return;
      locked = next;
      readPresence();
    },
    setTheme() { if (!disposed) applyTheme(); },
    setBay(name) {
      if (disposed || !BAYS[name] || name === live.bay) return;
      live.bay = name;
      const b = BAYS[name];
      if (reduced) {
        live.yaw = live.toYaw = b.yaw; live.pitch = live.toPitch = b.pitch; live.x = live.toX = b.x;
        live.panStart = -1;
      } else {
        live.fromYaw = live.yaw; live.fromPitch = live.pitch; live.fromX = live.x;
        live.toYaw = b.yaw; live.toPitch = b.pitch; live.toX = b.x;
        live.panStart = 0; // stamped with the next frame time
      }
      wake();
    },
  };

  if (!bridge) { fallback("no-host"); return api; }

  /* ---------- Renderer (fails soft) ---------- */
  const canvas = document.createElement("canvas");
  canvas.id = "spatial-stage-canvas";
  canvas.className = "spatial-stage-canvas";
  canvas.setAttribute("aria-hidden", "true");
  try {
    renderer = new THREE.WebGLRenderer({
      canvas, alpha: false, antialias: false, powerPreference: "low-power", preserveDrawingBuffer: false,
    });
  } catch (_) { renderer = null; }
  if (!renderer || !renderer.getContext()) { fallback("webgl-unavailable"); return api; }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, DPR_CAP));
  renderer.setClearColor(COL.void, 1);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  document.body.insertBefore(canvas, document.body.firstChild);

  const onLost = (e) => { e.preventDefault(); fallback("webgl-context-lost"); };
  canvas.addEventListener("webglcontextlost", onLost);
  cleanups.push(() => canvas.removeEventListener("webglcontextlost", onLost));

  /* ---------- Scene ---------- */
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 200);
  camera.rotation.order = "YXZ";

  const C = {
    champagne: new THREE.Color(COL.champagne),
    soft: new THREE.Color(COL.champagneSoft),
    emerald: new THREE.Color(COL.emerald),
    amber: new THREE.Color(COL.amber),
    crimson: new THREE.Color(COL.crimson),
    neutral: new THREE.Color(COL.neutral),
    idleTint: new THREE.Color(COL.champagne).lerp(new THREE.Color(COL.emerald), 0.32),
    // v35: theme base colours for the HALT blend (refreshed by applyTheme).
    baseVelvet: new THREE.Color(COL.velvet),
    haltAura: new THREE.Color(HALT_AURA),
  };

  const tintTarget = new THREE.Color(COL.neutral);
  const T = { tintAmt: 0.12, grid: 0.10, horizon: 0.02, drift: 0, sheen: 0, ribbon: 0.5 };
  const U = { tintAmt: 0.12, grid: 0.10, horizon: 0.02, ribbon: 0.5 };

  const floorU = {
    uLine: { value: new THREE.Color(COL.champagne) },
    uTint: { value: new THREE.Color(COL.neutral) },
    uGrid: { value: U.grid },
    uTintAmt: { value: U.tintAmt },
    uSheen: { value: 0 },
    uSheenR: { value: 0 },
  };
  const floorMat = track(new THREE.ShaderMaterial({
    uniforms: floorU, vertexShader: FLOOR_VERT, fragmentShader: FLOOR_FRAG,
    transparent: true, depthWrite: false,
  }));
  const floorGeo = track(new THREE.PlaneGeometry(150, 150, 1, 1));
  const floor = new THREE.Mesh(floorGeo, floorMat);
  floor.rotation.x = -Math.PI / 2;
  floor.renderOrder = 1;
  scene.add(floor);

  const skyU = {
    uVoid: { value: new THREE.Color(COL.void) },
    uDeep: { value: new THREE.Color(COL.velvetDeep) },
    uVelvet: { value: new THREE.Color(COL.velvet) },
    uTint: floorU.uTint,          // shared reference: one tint drives floor and sky
    uTintAmt: floorU.uTintAmt,
    uHorizon: { value: U.horizon },
  };
  const skyMat = track(new THREE.ShaderMaterial({
    uniforms: skyU, vertexShader: SKY_VERT, fragmentShader: SKY_FRAG,
    side: THREE.BackSide, depthWrite: false, depthTest: false,
  }));
  const sky = new THREE.Mesh(track(new THREE.SphereGeometry(120, 48, 24)), skyMat);
  sky.renderOrder = 0;
  scene.add(sky);

  const ribbons = [];
  for (let i = 0; i < RIBBONS.length; i++) {
    const R = RIBBONS[i];
    const u = {
      uColor: { value: new THREE.Color(COL.champagneSoft) },
      uOpacity: { value: R.base },
      uPhase: { value: i * 2.1 },
      uRadius: { value: R.r },
    };
    const mat = track(new THREE.ShaderMaterial({
      uniforms: u, vertexShader: FLOOR_VERT, fragmentShader: RIBBON_FRAG,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
    }));
    const geo = track(new THREE.RingGeometry(R.r - 0.06, R.r + 0.06, 220, 1));
    const m = new THREE.Mesh(geo, mat);
    m.rotation.x = -Math.PI / 2 + R.tilt;
    m.position.y = R.y;
    m.renderOrder = 2;
    scene.add(m);
    ribbons.push({ R, u, base: R.base, offset: i * 2.1 });
  }

  const radarU = {
    uColor: { value: new THREE.Color(COL.champagneSoft) },
    uBeam: { value: new THREE.Color(COL.emerald) },
    uAngle: { value: 0 }, uOpacity: { value: 0.0 }, uRadius: { value: 9.0 },
  };
  {
    const radarMat = track(new THREE.ShaderMaterial({
      uniforms: radarU, vertexShader: FLOOR_VERT, fragmentShader: RADAR_FRAG,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
    }));
    const radar = new THREE.Mesh(track(new THREE.PlaneGeometry(19, 19, 1, 1)), radarMat);
    radar.rotation.x = -Math.PI / 2;
    radar.position.y = 0.03;
    radar.renderOrder = 2;
    scene.add(radar);
  }

  // Snap the camera to the opening bay (no pan on first paint).
  {
    const b = BAYS[live.bay];
    live.yaw = live.toYaw = b.yaw;
    live.pitch = live.toPitch = b.pitch;
    live.x = live.toX = b.x;
  }

  /* ---------- Size ---------- */
  function resize() {
    const w = Math.max(1, window.innerWidth);
    const h = Math.max(1, window.innerHeight);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    wake(true);
  }
  window.addEventListener("resize", resize, { passive: true });
  cleanups.push(() => window.removeEventListener("resize", resize));
  /* v31 REQ-20: Compact Rail toggles reflow the shell; follow it with a ResizeObserver. */
  if ("ResizeObserver" in window) {
    let roRaf = 0;
    const ro = new ResizeObserver(() => {
      if (roRaf) return;
      roRaf = requestAnimationFrame(() => { roRaf = 0; resize(); });
    });
    ro.observe(document.documentElement);
    cleanups.push(() => { ro.disconnect(); if (roRaf) cancelAnimationFrame(roRaf); });
  }

  /* ---------- v28 live theme ---------- */
  function applyTheme() {
    C.champagne.setHex(themeHex("accent", COL.champagne));
    C.soft.setHex(themeHex("accentSoft", COL.champagneSoft));
    C.idleTint.copy(C.champagne).lerp(C.emerald, 0.32);
    floorU.uLine.value.copy(C.champagne);
    const v = themeHex("void", COL.void);
    skyU.uVoid.value.setHex(v);
    skyU.uDeep.value.setHex(themeHex("deep", COL.velvetDeep));
    C.baseVelvet.setHex(themeHex("aura", COL.velvet));
    applyHaltBlend();
    renderer.setClearColor(v, 1);
    readPresence();
  }
  const onTheme = () => { if (!disposed) applyTheme(); };
  window.addEventListener("cavalier:theme", onTheme);
  cleanups.push(() => window.removeEventListener("cavalier:theme", onTheme));

  /* ---------- v35: HALT whisper (theme base -> restrained crimson, eased) ---------- */
  function applyHaltBlend() {
    const k = live.halt;
    skyU.uVelvet.value.copy(C.baseVelvet).lerp(C.haltAura, HALT_AURA_MIX * k);
    for (let i = 0; i < ribbons.length; i++) ribbons[i].u.uColor.value.copy(C.soft).lerp(C.crimson, HALT_RIBBON_MIX * k);
  }
  function readHalt() {
    if (locked) { live.haltT = 0; return; }
    const st = bridge.get("status");
    live.haltT = st && (st.halted || String(st.state || "") === "HALT") ? 1 : 0;
  }

  /* ---------- Live presence binding ---------- */
  function readPresence() {
    readHalt();
    if (locked) {
      // Zero telemetry while locked: presence and status are never read here.
      live.presence = "locked";
      T.sheen = 0;
      tintTarget.copy(C.soft);
      T.tintAmt = 0.34; T.grid = 0.12; T.horizon = 0.03; T.drift = lockBreath ? 0.3 : 0; T.ribbon = 0.7;
      wake(true);
      return;
    }
    const p = bridge.get("presence");
    live.presence = typeof p === "string" && p ? p : "unknown";
    const fresh = bridge.ageMs("status") < STATUS_FRESH_MS;
    const s = live.presence;
    T.sheen = 0;
    if (s === "halt" || s === "fault") {
      tintTarget.copy(C.crimson); T.tintAmt = 0.42; T.grid = 0.12; T.horizon = 0.02; T.drift = 0; T.ribbon = 0.42;
    } else if (s === "thinking") {
      tintTarget.copy(C.amber); T.tintAmt = 0.85; T.grid = 0.15; T.horizon = 0.075; T.drift = 1.5; T.ribbon = 1.15;
    } else if (s === "shipping") {
      tintTarget.copy(C.soft); T.tintAmt = 0.75; T.grid = 0.16; T.horizon = 0.05; T.drift = 1.0; T.sheen = 1; T.ribbon = 1.1;
    } else if (s === "waiting") {
      tintTarget.copy(C.champagne); T.tintAmt = 0.6; T.grid = 0.14; T.horizon = 0.04; T.drift = 0; T.ribbon = 0.9;
    } else if (s === "degraded") {
      tintTarget.copy(C.amber); T.tintAmt = 0.32; T.grid = 0.12; T.horizon = 0.025; T.drift = 0; T.ribbon = 0.6;
    } else if (s === "idle" && fresh) {
      tintTarget.copy(C.idleTint); T.tintAmt = 0.55; T.grid = 0.13; T.horizon = 0.035; T.drift = 0.6; T.ribbon = 0.9;
    } else {
      tintTarget.copy(C.neutral); T.tintAmt = 0.16; T.grid = 0.10; T.horizon = 0.02; T.drift = 0; T.ribbon = 0.45;
    }
    wake(true);
  }
  cleanups.push(bridge.subscribe("presence", readPresence));
  cleanups.push(bridge.subscribe("status", readPresence));
  cleanups.push(bridge.subscribe("presenceStep", () => {
    if (live.presence === "thinking" && !reduced) { live.step = 1; wake(true); }
  }));

  /* ---------- Pointer parallax (v35: heavily damped micro-offset, fine pointer only) ---------- */
  const mqReduce = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const mqCoarse = window.matchMedia ? window.matchMedia("(pointer: coarse)") : null;
  function parallaxAllowed() {
    if (reduced || (mqReduce && mqReduce.matches) || (mqCoarse && mqCoarse.matches)) return false;
    // Spatial 2D never loads this file, but guard anyway: only while the 3D stage is live.
    const sp = document.documentElement.getAttribute("data-spatial");
    return sp === null || sp === "on";
  }
  const onMqChange = () => { if (!parallaxAllowed()) { live.pxT = 0; live.pyT = 0; wake(true); } };
  [mqReduce, mqCoarse].forEach((mq) => {
    if (!mq) return;
    if (mq.addEventListener) mq.addEventListener("change", onMqChange);
    else if (mq.addListener) mq.addListener(onMqChange);
    cleanups.push(() => {
      if (mq.removeEventListener) mq.removeEventListener("change", onMqChange);
      else if (mq.removeListener) mq.removeListener(onMqChange);
    });
  });
  const onMove = (e) => {
    if (e.pointerType === "touch" || !parallaxAllowed()) {
      if (live.pxT || live.pyT) { live.pxT = 0; live.pyT = 0; wake(true); }
      return;
    }
    const w = window.innerWidth || 1;
    const h = window.innerHeight || 1;
    live.pxT = Math.max(-1, Math.min(1, (e.clientX / w) * 2 - 1)) * MAX_PARALLAX;
    live.pyT = Math.max(-1, Math.min(1, (e.clientY / h) * 2 - 1)) * MAX_PARALLAX * 0.6;
    wake(true);
  };
  const onLeave = () => { live.pxT = 0; live.pyT = 0; wake(true); };
  window.addEventListener("pointermove", onMove, { passive: true });
  document.documentElement.addEventListener("pointerleave", onLeave, { passive: true });
  cleanups.push(() => {
    window.removeEventListener("pointermove", onMove);
    document.documentElement.removeEventListener("pointerleave", onLeave);
  });

  /* ---------- Visibility + battery ---------- */
  const onVis = () => { if (document.hidden) sleep(); else wake(true); };
  document.addEventListener("visibilitychange", onVis);
  cleanups.push(() => document.removeEventListener("visibilitychange", onVis));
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
  let forceRender = true;

  function sleep() {
    if (rafId) cancelAnimationFrame(rafId);
    rafId = 0; lastT = 0; slowSince = 0;
  }
  function wake(force) {
    if (force) forceRender = true;
    if (disposed || rafId || document.hidden) return;
    lastT = 0; slowSince = 0;
    rafId = requestAnimationFrame(frame);
  }
  function damp(cur, target, k, dt) { return cur + (target - cur) * (1 - Math.exp(-k * dt)); }
  function easeInOut(f) { return 1 - Math.pow(1 - f, 3); }   // v50: ease-out cubic, leaves instantly and lands softly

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

    let urgent = forceRender;   // needs a full-rate render this frame
    let ambient = false;        // only slow drift: ~30fps is plenty
    forceRender = false;

    // Bay pan: eased lerp over PAN_MS.
    if (live.panStart === 0) live.panStart = t;
    if (live.panStart > 0) {
      const f = Math.min(1, (t - live.panStart) / PAN_MS);
      const e = easeInOut(f);
      live.yaw = live.fromYaw + (live.toYaw - live.fromYaw) * e;
      live.pitch = live.fromPitch + (live.toPitch - live.fromPitch) * e;
      live.x = live.fromX + (live.toX - live.fromX) * e;
      if (f >= 1) live.panStart = -1;
      urgent = true;
    }

    // Parallax (frozen at rest in halt/fault: zero motion).
    const still = live.presence === "halt" || live.presence === "fault";
    const pxT = still ? 0 : live.pxT;
    const pyT = still ? 0 : live.pyT;
    live.px = damp(live.px, pxT, PARALLAX_DAMP, dt);
    live.py = damp(live.py, pyT, PARALLAX_DAMP, dt);
    if (Math.abs(live.px - pxT) > 1e-4 || Math.abs(live.py - pyT) > 1e-4) urgent = true;
    else { live.px = pxT; live.py = pyT; }

    // v35: HALT whisper eases in and out (colour only; no added motion).
    if (Math.abs(live.halt - live.haltT) > 0.002) {
      live.halt = damp(live.halt, live.haltT, HALT_DAMP, dt);
      ambient = true;
    } else live.halt = live.haltT;
    applyHaltBlend();

    // Presence uniforms ease to their targets.
    const kc = 1 - Math.exp(-3.2 * dt);
    floorU.uTint.value.lerp(tintTarget, kc);
    U.tintAmt = damp(U.tintAmt, T.tintAmt, 3.2, dt);
    U.grid = damp(U.grid, T.grid, 3.2, dt);
    U.horizon = damp(U.horizon, T.horizon + live.step * 0.03, 3.2, dt);
    U.ribbon = damp(U.ribbon, T.ribbon, 3.2, dt);
    if (Math.abs(U.tintAmt - T.tintAmt) > 0.002 || Math.abs(U.grid - T.grid) > 0.001 ||
        Math.abs(U.horizon - T.horizon) > 0.0005 || Math.abs(U.ribbon - T.ribbon) > 0.002) ambient = true;
    if (live.step > 0.002) { live.step = damp(live.step, 0, 4, dt); ambient = true; } else live.step = 0;
    // v28: soft breathing behind the locked PIN gate (theme accent only, no telemetry).
    const breath = locked && lockBreath ? Math.sin(t * LOCK_BREATH_RATE) : 0;
    if (locked && lockBreath) ambient = true;
    floorU.uTintAmt.value = U.tintAmt * (1 + 0.24 * breath);
    floorU.uGrid.value = U.grid * (1 + 0.10 * breath);
    skyU.uHorizon.value = U.horizon + 0.008 * breath + HALT_HORIZON_LIFT * live.halt;

    // Ambient drift (honest: only while presence is live, never in halt/fault/stale).
    const drift = reduced ? 0 : T.drift;
    if (drift > 0) {
      live.phase += dt * drift;
      ambient = true;
    }
    for (let i = 0; i < ribbons.length; i++) {
      const rb = ribbons[i];
      rb.u.uPhase.value = rb.offset + live.phase * rb.R.speed * 6.0;
      rb.u.uOpacity.value = rb.base * U.ribbon;
    }
    radarU.uAngle.value = -live.phase * 2.2;
    radarU.uOpacity.value = U.ribbon * 0.55;
    radarU.uColor.value.copy(floorU.uTint.value);
    if (T.sheen > 0 && !reduced) {
      live.sheenR = (live.sheenR + dt * 11.0) % 56.0;
      floorU.uSheen.value = damp(floorU.uSheen.value, 1, 3, dt);
      ambient = true;
    } else if (floorU.uSheen.value > 0.002) {
      floorU.uSheen.value = damp(floorU.uSheen.value, 0, 4, dt);
      ambient = true;
    } else floorU.uSheen.value = 0;
    floorU.uSheenR.value = live.sheenR;

    const doRender = urgent || !live.lastRender || t - live.lastRender >= AMBIENT_FRAME_MS;
    if (doRender) {
      // v35: tiny positional micro-offset rides with the rotation for glass-depth parallax.
      const pxN = live.px / MAX_PARALLAX;
      const pyN = live.py / (MAX_PARALLAX * 0.6);
      camera.position.set(live.x + pxN * PARALLAX_POS_X, CAM_Y - pyN * PARALLAX_POS_Y, CAM_Z);
      camera.rotation.y = live.yaw + live.px * -1;
      camera.rotation.x = live.pitch + live.py * -1;
      renderer.render(scene, camera);
      live.lastRender = t;
      if (!readyFired) { readyFired = true; try { onReady(); } catch (_) {} }
    }

    if ((urgent || ambient) && !document.hidden) rafId = requestAnimationFrame(frame);
    else { lastT = 0; slowSince = 0; live.lastRender = 0; }
  }

  resize();
  applyTheme();
  return api;
}
