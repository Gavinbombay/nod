/* Cavalier HUD Kinetics (v50, "play like a game")
 *
 * Two small presentation-only behaviours, both zero layout thrash:
 *
 * 1. Kinetic transition overlay. Every view or layout switch (Chat / Stage / Fleet / Social /
 *    Projects / Deck) fires a "cavalier:kinetic" window event. We answer with a ~180ms radial
 *    reticle sweep plus one optical scanline flash on a pointer-events:none overlay (transform and
 *    opacity only), and a short staggered spring entrance on the panels that just appeared.
 *    prefers-reduced-motion skips all of it.
 *
 * 2. Cursor-tracking specular rim. While the pointer is over an optical glass panel, a thin
 *    highlight follows it via the --mx / --my custom properties. One pointermove listener,
 *    coalesced to a single requestAnimationFrame, one rect read and two style writes per frame.
 *
 * Nothing here touches data, approvals, HALT or keyboard focus.
 */
const GLASS_SELECTOR = ".hdr-card, .cl-card, .cl-host-strip, .hcw-glass, #chat-stage, .hd-bar, .fleet-jobs-card, .deck-ov-panel";
const GO_MS = 420;
const SWEEP_MS = 180;

export function createHudKinetics(ctx = {}) {
  const reduced = typeof ctx.prefersReducedMotion === "function"
    ? ctx.prefersReducedMotion
    : () => Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const root = document.documentElement;
  let overlay = null;
  let sweepTimer = 0;
  let goTimer = 0;
  let lastAt = 0;

  function ensureOverlay() {
    if (overlay && overlay.isConnected) return overlay;
    overlay = document.createElement("div");
    overlay.id = "hud-kinetic";
    overlay.setAttribute("aria-hidden", "true");
    overlay.innerHTML = '<i class="hk-ring"></i><i class="hk-scan"></i>';
    document.body.appendChild(overlay);
    return overlay;
  }

  function play(kind) {
    if (reduced()) return;
    const now = performance.now();
    if (now - lastAt < 60) return;   // one flash per burst of switches
    lastAt = now;
    const el = ensureOverlay();
    el.setAttribute("data-kind", kind || "page");
    el.classList.remove("is-play");
    void el.offsetWidth;
    el.classList.add("is-play");
    clearTimeout(sweepTimer);
    sweepTimer = setTimeout(() => el.classList.remove("is-play"), SWEEP_MS + 60);
    root.classList.add("hk-go");
    root.setAttribute("data-hk", kind || "page");
    clearTimeout(goTimer);
    goTimer = setTimeout(() => { root.classList.remove("hk-go"); root.removeAttribute("data-hk"); }, GO_MS);
  }

  /* ---------- specular rim ---------- */
  let cur = null;
  let pending = null;
  let raf = 0;
  function rimFor(el) {
    let rim = null;
    for (let i = 0; i < el.children.length; i += 1) {
      if (el.children[i].classList && el.children[i].classList.contains("spec-rim")) { rim = el.children[i]; break; }
    }
    if (!rim) {
      if (getComputedStyle(el).position === "static") el.style.position = "relative";
      rim = document.createElement("i");
      rim.className = "spec-rim";
      rim.setAttribute("aria-hidden", "true");
      el.appendChild(rim);
    }
    return rim;
  }
  function flush() {
    raf = 0;
    const p = pending;
    pending = null;
    if (!p) return;
    const glass = p.target && p.target.closest ? p.target.closest(GLASS_SELECTOR) : null;
    if (glass !== cur) {
      if (cur) cur.classList.remove("is-spec-lit");
      cur = glass;
      if (cur) { rimFor(cur); cur.classList.add("is-spec-lit"); }
    }
    if (cur) {
      const r = cur.getBoundingClientRect();
      cur.style.setProperty("--mx", `${(p.x - r.left).toFixed(0)}px`);
      cur.style.setProperty("--my", `${(p.y - r.top).toFixed(0)}px`);
    }
  }
  function onMove(e) {
    if (e.pointerType && e.pointerType !== "mouse" && e.pointerType !== "pen") return;
    pending = { target: e.target, x: e.clientX, y: e.clientY };
    if (!raf) raf = requestAnimationFrame(flush);
  }
  function onLeaveDoc() {
    if (cur) { cur.classList.remove("is-spec-lit"); cur = null; }
    pending = null;
  }

  function bind() {
    window.addEventListener("cavalier:kinetic", (e) => play(e && e.detail && e.detail.kind));
    if (!reduced()) {
      document.addEventListener("pointermove", onMove, { passive: true });
      document.documentElement.addEventListener("pointerleave", onLeaveDoc);
    }
  }
  return { bind, play };
}
