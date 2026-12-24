/* Cavalier Live HUD Director (v41, Big Pass 2, REQ-31)
 *
 * Cavalier chooses what the operator sees, composed for human eyes. Directives arrive over the
 * live /api/stream SSE as "hud_directive" frames (and hydrate from GET /api/hud/state after
 * unlock), each one of:
 *   present     bring a workspace forward and/or switch the right Context Wing
 *   focus_node  glide a gold + cyan target reticle onto one node of the holo table (+ Fleet 3D)
 *   show_card   project an optical glass card (title, summary, metric tiles, rows, compare split)
 *   show_media  open a Studio media image in the frosted 16:9 Media Lightbox with a caption
 *   clear       release focus back to calm ambient idle
 *
 * While Cavalier is directing, a razor-thin Intent Ribbon glides in at the top centre:
 * "CAVALIER DIRECTED · <reason>" with a 1-click Return that restores the operator's prior view
 * and calls POST /api/hud/clear. Esc does the same.
 *
 * Strictly presentational: nothing in this module approves, queues, posts, triggers n8n or
 * touches HALT, and no directive can steal keyboard focus from what the operator is typing.
 * All strings were sanitized server-side and are escaped again here before rendering.
 */
const MOBILE_MAX = 899;
const KIND_LABEL = { brief: "Brief", telemetry: "Telemetry", compare: "Compare", decision: "Decision", spotlight: "Spotlight" };
const NODE_LABEL = { echo: "Echo", nuc: "NUC", a15: "A15", colab: "Colab", columbus: "Columbus" };
const SURFACE_LABEL = {
  stage: "Holo Stage", chat: "Chat", social: "Social", studio: "Studio", fleet: "Fleet", apps: "Apps", memory: "Memory", deck: "Deck Overview",
};
const WING_LABEL = { studio: "Studio wing", approvals: "Approvals wing", telemetry: "Telemetry wing", apps: "Apps wing" };
const TONES = ["cyan", "emerald", "amber", "rose"];

export function createHudDirector(ctx) {
  const {
    state, $, esc, api, switchPage, openSocialTab, deckOverview, getHolo, mediaLightbox,
    selectFleetNode, getFleetSelected, showToast, prefersReducedMotion,
  } = ctx;

  const hud = {
    seq: 0, directive: null, prior: null, ribbon: null, card: null, media: false, releasing: false, expanded: false,
  };
  const mobileMq = window.matchMedia ? window.matchMedia(`(max-width: ${MOBILE_MAX}px)`) : null;
  const isMobile = () => Boolean(mobileMq && mobileMq.matches);
  const holo = () => (typeof getHolo === "function" ? getHolo() : null);
  const holoOn = () => { const h = holo(); return Boolean(h && h.isOn()); };

  /* ---------------- prior view (restored by Return) ---------------- */
  function capturePrior() {
    if (hud.prior) return;
    const h = holo();
    hud.prior = {
      page: state.activePage || "chat",
      socialTab: state.socialTab || "",
      wing: h && h.getWing ? h.getWing() : "",
      fleetSel: typeof getFleetSelected === "function" ? getFleetSelected() || "" : "",
    };
  }
  function restorePrior() {
    const p = hud.prior;
    hud.prior = null;
    if (!p) return;
    const h = holo();
    if (h && h.setWing && p.wing && h.getWing() !== p.wing) h.setWing(p.wing);
    if (p.page === "social" && p.socialTab) openSocialTab(p.socialTab);
    else if ((state.activePage || "chat") !== p.page) switchPage(p.page);
    if (typeof selectFleetNode === "function") selectFleetNode(p.fleetSel);
  }

  /* ---------------- Intent Ribbon ---------------- */
  function ribbonEl() {
    if (hud.ribbon) return hud.ribbon;
    const el = document.createElement("div");
    el.id = "hud-ribbon";
    el.className = "hdr-ribbon";
    el.hidden = true;
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    el.innerHTML = `<span class="hdr-rb-dot" aria-hidden="true"></span>
      <span class="hdr-rb-tag mono">Cavalier<span class="hdr-rb-tag-x"> directed</span></span>
      <span class="hdr-rb-sep" aria-hidden="true">·</span>
      <span class="hdr-rb-reason" data-hdr-reason></span>
      <button type="button" class="hdr-rb-return mono" data-hdr-return title="Return to your previous view (Esc)">Return <kbd class="kbd">Esc</kbd></button>`;
    el.querySelector("[data-hdr-return]").addEventListener("click", () => returnToOperator());
    el.addEventListener("transitionend", () => syncLeader());
    hud.ribbon = el;
    mountRibbon();
    return el;
  }
  /* Desktop: floats at the top centre. Phone: sits inline at the top of the workspace, so it
   * never covers the top bar (HALT and Lock must always stay reachable). */
  function mountRibbon() {
    const el = hud.ribbon;
    if (!el) return;
    if (isMobile()) {
      const host = cardHost();
      if (host.firstChild !== el) host.insertBefore(el, host.firstChild);
    } else if (el.parentNode !== document.body) {
      document.body.appendChild(el);
    }
  }
  function ribbonText(d) {
    if (d.reason) return d.reason;
    if (d.action === "present") {
      const parts = [];
      if (d.surface) parts.push(SURFACE_LABEL[d.surface] || d.surface);
      if (d.wing_tab) parts.push(WING_LABEL[d.wing_tab] || d.wing_tab);
      return parts.length ? `Showing ${parts.join(" + ")}` : "Showing a view";
    }
    if (d.action === "focus_node") return `Focusing ${NODE_LABEL[d.node_id] || d.node_id}`;
    if (d.action === "show_card") return d.title || "Visual card";
    if (d.action === "show_media") return d.caption || d.filename || "Studio media";
    return "";
  }
  function showRibbon(d) {
    const el = ribbonEl();
    const r = el.querySelector("[data-hdr-reason]");
    r.textContent = ribbonText(d);
    r.title = r.textContent;
    el.setAttribute("data-action", d.action);
    if (el.hidden) {
      el.hidden = false;
      el.classList.remove("is-in");
      if (prefersReducedMotion()) el.classList.add("is-in");
      else requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("is-in")));
    } else {
      // A new directive while one is showing: a quick specular sweep instead of a re-glide.
      el.classList.remove("is-swept");
      void el.offsetWidth;
      el.classList.add("is-swept");
    }
    document.documentElement.classList.add("hud-directed");
  }
  function hideRibbon() {
    document.documentElement.classList.remove("hud-directed");
    if (!hud.ribbon || hud.ribbon.hidden) return;
    const el = hud.ribbon;
    el.classList.remove("is-in", "is-swept");
    const done = () => { if (!el.classList.contains("is-in")) el.hidden = true; };
    if (prefersReducedMotion()) done(); else setTimeout(done, 260);
  }

  /* ---------------- Optical glass card ---------------- */
  function metricHtml(m) {
    const tone = TONES.includes(m.tone) ? m.tone : "cyan";
    const n = Number(String(m.value).replace(/,/g, ""));
    // A real ring only when the value is honestly a percentage; otherwise a quiet corner arc.
    const pct = m.unit === "%" && Number.isFinite(n) && n >= 0 && n <= 100 ? n : null;
    const C = 2 * Math.PI * 15;
    const ring = pct !== null
      ? `<svg class="hdr-m-ring" viewBox="0 0 36 36" aria-hidden="true"><circle class="hdr-m-track" cx="18" cy="18" r="15"/><circle class="hdr-m-arc" cx="18" cy="18" r="15" stroke-dasharray="${((pct / 100) * C).toFixed(2)} ${C.toFixed(2)}"/></svg>`
      : `<svg class="hdr-m-corner" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 22A20 20 0 0 1 22 2"/></svg>`;
    return `<div class="hdr-metric" data-tone="${tone}">
        ${ring}
        <div class="hdr-m-value"><span class="hdr-m-num">${esc(m.value)}</span>${m.unit ? `<span class="hdr-m-unit">${esc(m.unit)}</span>` : ""}</div>
        <div class="hdr-m-label mono">${esc(m.label)}</div>
      </div>`;
  }
  function rowHtml(it) {
    return `<li class="hdr-row">
        <div class="hdr-row-main"><span class="hdr-row-label">${esc(it.label)}</span>${it.badge ? `<span class="hdr-badge mono">${esc(it.badge)}</span>` : ""}</div>
        ${it.detail ? `<div class="hdr-row-detail">${esc(it.detail)}</div>` : ""}
      </li>`;
  }
  function cardHtml(d) {
    const kind = KIND_LABEL[d.kind] ? d.kind : "brief";
    const metrics = Array.isArray(d.metrics) ? d.metrics : [];
    const items = Array.isArray(d.items) ? d.items : [];
    let rows = "";
    if (items.length && kind === "compare" && items.length >= 2) {
      const half = Math.ceil(items.length / 2);
      rows = `<div class="hdr-compare">
          <ul class="hdr-rows">${items.slice(0, half).map(rowHtml).join("")}</ul>
          <span class="hdr-compare-rule" aria-hidden="true"><i>vs</i></span>
          <ul class="hdr-rows">${items.slice(half).map(rowHtml).join("")}</ul>
        </div>`;
    } else if (items.length) {
      rows = `<ul class="hdr-rows">${items.map(rowHtml).join("")}</ul>`;
    }
    const summary = d.summary ? d.summary.split("\n").map((p) => `<p>${esc(p)}</p>`).join("") : "";
    const hint = d.action_hint || (kind === "decision" ? "Your call. Nothing is approved from this card." : "");
    return `<i class="hdr-tick hdr-tl" aria-hidden="true"></i><i class="hdr-tick hdr-tr" aria-hidden="true"></i>
      <i class="hdr-tick hdr-bl" aria-hidden="true"></i><i class="hdr-tick hdr-br" aria-hidden="true"></i>
      <header class="hdr-head">
        <div class="hdr-eyebrow-row">
          <div class="hdr-eyebrow mono"><span class="hdr-eye-dot" aria-hidden="true"></span>Cavalier · ${esc(KIND_LABEL[kind])}</div>
          <button type="button" class="hdr-expand mono" data-hdr-expand aria-pressed="false" title="Expand this card alongside live Chat (Alt+2)">Expand</button>
        </div>
        <h2 class="hdr-title" id="hdr-card-title">${esc(d.title || "")}</h2>
        ${summary ? `<div class="hdr-summary">${summary}</div>` : ""}
      </header>
      ${metrics.length ? `<div class="hdr-metrics" data-n="${metrics.length}">${metrics.map(metricHtml).join("")}</div>` : ""}
      ${rows}
      <footer class="hdr-foot">
        <span class="hdr-hint mono">${esc(hint || "Composed by Cavalier for your eyes · presentational only")}</span>
        <button type="button" class="hdr-close mono" data-hdr-return title="Close and return to your previous view (Esc)">Return <kbd class="kbd">Esc</kbd></button>
      </footer>`;
  }
  function cardHost(force) {
    if (force || isMobile()) {
      let host = $("hud-card-host");
      if (!host) {
        host = document.createElement("div");
        host.id = "hud-card-host";
        host.className = "hdr-card-host";
        const bay = $("instrument-bay");
        if (bay) bay.insertBefore(host, bay.firstChild); else document.body.appendChild(host);
      }
      return host;
    }
    return document.body;
  }
  function showCard(d) {
    closeCard(true);
    const el = document.createElement("section");
    el.className = "hdr-card";
    el.id = "hud-card";
    el.setAttribute("data-kind", KIND_LABEL[d.kind] ? d.kind : "brief");
    el.setAttribute("role", "region");
    el.setAttribute("aria-labelledby", "hdr-card-title");
    el.innerHTML = cardHtml(d);
    el.querySelector("[data-hdr-return]").addEventListener("click", () => returnToOperator());
    const xb = el.querySelector("[data-hdr-expand]");
    if (xb) xb.addEventListener("click", () => toggleExpand());
    el.addEventListener("transitionend", () => syncLeader());
    cardHost().appendChild(el);
    hud.card = el;
    syncExpandUi();
    keepCenterLive();
    document.documentElement.classList.add("hud-card-open");
    if (isMobile()) {
      const bay = $("instrument-bay");
      if (bay) bay.scrollTop = 0;
      el.scrollIntoView({ block: "nearest", behavior: prefersReducedMotion() ? "auto" : "smooth" });
    }
    if (prefersReducedMotion()) el.classList.add("is-in");
    else requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("is-in")));
  }
  /* EXPAND / SPLIT: widen the projected card alongside live Chat, and back to the Stage. */
  function layoutNow() { const h = holo(); return h && h.getLayout ? h.getLayout() : "stage"; }
  function toggleExpand() {
    const h = holo();
    if (!h || !h.setLayout || !holoOn()) return;
    if (layoutNow() === "right") {
      h.setLayout("stage");
      hud.expanded = false;
    } else {
      h.setLayout("right");
      hud.expanded = true;
    }
    syncExpandUi();
    scheduleLeader();
  }
  function syncExpandUi() {
    const el = hud.card;
    if (!el) return;
    const b = el.querySelector("[data-hdr-expand]");
    if (!b) return;
    const usable = holoOn() && !isMobile();
    b.hidden = !usable;
    const on = layoutNow() === "right";
    b.setAttribute("aria-pressed", String(on));
    b.classList.toggle("is-active", on);
    b.textContent = on ? "Split" : "Expand";
    b.title = on ? "Back to the 3D Holo Stage (Alt+2)" : "Expand this card alongside live Chat (Alt+2)";
  }
  /* The 3D reticle stays live while a card projects: gently lean its focus toward the NUC core. */
  function keepCenterLive() {
    const h = holo();
    if (!h || !holoOn() || !hud.card) return;
    if (hud.directive && hud.directive.action !== "show_card") return;
    if (h.focusNode) h.focusNode("nuc");
  }
  function collapseExpand() {
    if (!hud.expanded) return;
    hud.expanded = false;
    const h = holo();
    if (h && h.setLayout && h.getLayout && h.getLayout() === "right") h.setLayout("stage");
  }
  function closeCard(instant) {
    const el = hud.card;
    hud.card = null;
    document.documentElement.classList.remove("hud-card-open");
    collapseExpand();
    if (!el) return;
    if (instant || prefersReducedMotion()) { el.remove(); return; }
    el.classList.remove("is-in");
    el.classList.add("is-out");
    setTimeout(() => el.remove(), 240);
  }
  // A card on a phone lives inline in the workspace; move it if the viewport crosses the line.
  function remountCard() {
    mountRibbon();
    if (!hud.card) return;
    const host = cardHost();
    if (hud.card.parentNode !== host) host.appendChild(hud.card);
  }

  /* ---------------- apply ---------------- */
  function present(d) {
    const h = holo();
    if (d.surface === "stage" || d.surface === "chat") switchPage("chat");
    else if (d.surface === "social") openSocialTab(d.subtab || state.socialTab || "inbox");
    else if (d.surface === "studio") openSocialTab("studio");
    else if (d.surface === "fleet") switchPage("system");
    else if (d.surface === "apps") switchPage("apps");
    else if (d.surface === "memory") switchPage("memory");
    else if (d.surface === "deck") deckOverview.open();
    if (d.wing_tab && h && h.setWing) h.setWing(d.wing_tab);
  }
  function focusNode(key) {
    const h = holo();
    if (typeof selectFleetNode === "function") selectFleetNode(key);
    if (holoOn()) {
      if ((state.activePage || "chat") !== "chat") switchPage("chat");
      const onTable = h.focusNode(key);
      if (!onTable) showToast(`${NODE_LABEL[key] || key} is not on the holo table right now.`);
    } else {
      if (h && h.focusNode) h.focusNode(key);
      if ((state.activePage || "chat") !== "system") switchPage("system");
    }
  }
  function clearFocus() {
    const h = holo();
    if (h && h.focusNode) h.focusNode("");
  }
  function showMedia(d) {
    if (!mediaLightbox || !d.url) return;
    hud.media = true;
    mediaLightbox.open([{ src: d.url, name: d.filename || "image", caption: d.caption || "", path: "", origin: "cavalier", alt: d.caption || d.filename || "Studio media" }], 0);
  }

  function apply(d) {
    if (!d || !d.action) return;
    if (d.action === "clear") { release(); return; }
    capturePrior();
    hud.directive = d;
    // Each directive replaces the previous presentation (one clear thing at a time).
    if (d.action !== "show_card") closeCard(false);
    if (d.action !== "focus_node") clearFocus();
    if (d.action !== "show_media" && hud.media) { hud.media = false; mediaLightbox.close(); }
    if (d.action === "present") present(d);
    else if (d.action === "focus_node") focusNode(d.node_id);
    else if (d.action === "show_card") showCard(d);
    else if (d.action === "show_media") showMedia(d);
    showRibbon(d);
    scheduleLeader();
  }

  /* Lightweight leader from the Intent Ribbon to the surface the directive touched. */
  function leaderTarget() {
    const d = hud.directive;
    if (!d || isMobile() || !holoOn()) return null;
    if (d.action === "focus_node") return document.querySelector("#holo-labels .holo-node-label.is-focused");
    if (d.action === "show_card") return document.querySelector(".hdr-card");
    if (d.action === "present" && d.wing_tab) return document.querySelector(".holo-context-wing");
    return null;
  }
  function clearLeader() {
    const svg = document.getElementById("hud-leader-svg");
    if (svg) svg.remove();
  }
  function ensureLeader() {
    let svg = document.getElementById("hud-leader-svg");
    if (svg) return svg;
    const NS = "http://www.w3.org/2000/svg";
    svg = document.createElementNS(NS, "svg");
    svg.id = "hud-leader-svg";
    svg.setAttribute("aria-hidden", "true");
    const line = document.createElementNS(NS, "line");
    line.id = "hud-leader-line";
    const dot = document.createElementNS(NS, "circle");
    dot.id = "hud-leader-dot";
    dot.setAttribute("r", "3.2");
    svg.appendChild(line);
    svg.appendChild(dot);
    document.body.appendChild(svg);
    return svg;
  }
  function syncLeader() {
    if (document.documentElement.getAttribute("data-hud") !== "holo") { clearLeader(); return; }
    const d = hud.directive;
    const from = document.getElementById("hud-ribbon");
    const to = leaderTarget();
    if (!d || !from || from.hidden || !to) { clearLeader(); return; }
    const a = from.getBoundingClientRect();
    const b = to.getBoundingClientRect();
    if (a.width < 2 || b.width < 2) { clearLeader(); return; }
    const x1 = a.left + a.width / 2;
    const y1 = a.bottom - 1;
    let x2;
    let y2;
    if (d.action === "focus_node") {
      x2 = b.left + b.width / 2;
      y2 = b.top + b.height / 2;
    } else {
      x2 = b.left + Math.min(28, b.width * 0.12);
      y2 = b.top + Math.min(36, b.height * 0.18);
    }
    const svg = ensureLeader();
    const w = Math.max(1, window.innerWidth);
    const h = Math.max(1, window.innerHeight);
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    const line = svg.querySelector("#hud-leader-line");
    const dot = svg.querySelector("#hud-leader-dot");
    line.setAttribute("x1", x1.toFixed(1));
    line.setAttribute("y1", y1.toFixed(1));
    line.setAttribute("x2", x2.toFixed(1));
    line.setAttribute("y2", y2.toFixed(1));
    dot.setAttribute("cx", x2.toFixed(1));
    dot.setAttribute("cy", y2.toFixed(1));
  }
  function scheduleLeader() {
    syncLeader();
    requestAnimationFrame(() => requestAnimationFrame(syncLeader));
  }

  /* Quietly drop Cavalier's presentation (server said clear, or the operator returned). */
  function release() {
    hud.directive = null;
    clearLeader();
    closeCard(false);
    clearFocus();
    if (hud.media) { hud.media = false; if (mediaLightbox.isOpen()) mediaLightbox.close(); }
    hideRibbon();
    restorePrior();
  }

  async function returnToOperator() {
    if (hud.releasing) return;
    const had = Boolean(hud.directive);
    release();
    if (!had) return;
    hud.releasing = true;
    try { await api("/api/hud/clear", { method: "POST", body: {} }); } catch (_) { /* locked: gate handles it */ }
    hud.releasing = false;
  }

  /* ---------------- live feed ---------------- */
  function onFrame(frame) {
    if (!frame || typeof frame !== "object") return;
    const seq = Number(frame.seq) || 0;
    if (seq && seq <= hud.seq) return;   // already applied (sync frames repeat each stream cycle)
    hud.seq = seq || hud.seq;
    if (frame.action === "clear" || !frame.directive) { if (hud.directive) release(); return; }
    if (hud.directive && frame.directive && hud.directive.id === frame.directive.id) return;
    apply(frame.directive);
  }
  async function hydrate() {
    try {
      const { ok, data } = await api("/api/hud/state");
      if (!ok || !data) return;
      onFrame({ seq: data.seq, action: data.active && data.directive ? data.directive.action : "clear", directive: data.active ? data.directive : null });
    } catch (_) { /* locked or offline: the stream will deliver */ }
  }
  function onLock() {
    hud.seq = 0;
    hud.directive = null;
    hud.prior = null;
    closeCard(true);
    clearFocus();
    clearLeader();
    hud.media = false;
    hideRibbon();
  }
  /* Esc while Cavalier is directing returns the view to the operator. */
  function handleEscape() {
    if (!hud.directive) return false;
    returnToOperator();
    return true;
  }
  function onLightboxClose() {
    if (hud.media && hud.directive && hud.directive.action === "show_media") { hud.media = false; returnToOperator(); }
  }
  function bind() {
    if (mobileMq) {
      const fn = () => { remountCard(); syncExpandUi(); scheduleLeader(); };
      if (mobileMq.addEventListener) mobileMq.addEventListener("change", fn); else if (mobileMq.addListener) mobileMq.addListener(fn);
    }
    window.addEventListener("resize", () => { if (hud.directive) syncLeader(); });
    window.addEventListener("cavalier:holo-layout", () => { syncExpandUi(); if (hud.directive) syncLeader(); });
  }

  return {
    bind, hydrate, onFrame, onLock, handleEscape, onLightboxClose, returnToOperator,
    isDirecting: () => Boolean(hud.directive),
  };
}
