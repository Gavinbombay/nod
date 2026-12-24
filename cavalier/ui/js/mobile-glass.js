/* v42 REQ-32: Concept 3 handheld optical glass HUD (phone, <= 899px).
 *
 * Pure DOM + CSS: no WebGL on the phone. Everything here reads the shared F0 telemetry
 * store (real fleetTopo / fleetVitals snapshots only) and never paints a synthetic value:
 * the rings stay hidden or show "--" until a fresh live reading lands, and the inline
 * NUC load trace only appears once the spark store holds at least 3 real samples.
 *
 *   top bar pulse chip   live GPU ring + short model name, taps open Deck Overview
 *                        (Deck already carries Timeline, so the old cartridge strip folds in)
 *   chat GPU mini ring   top-right of the glass plate, taps jump to Fleet
 *   debrief pill         collapsed LED pill on phone, tap expands Brief Me / Dismiss
 *   Asks chip            folds the compact quick-ask row behind one chip
 *   Topics / Search      folds the Scout niche chips + custom topic search on phone
 */
const PHONE_MAX = 899;
const LIVE_STATES = ["idle", "busy", "draining"];
const PH_DESK = "Message Cavalier...";
const PH_PHONE = "Command Cavalier...";

export function createMobileGlass(ctx) {
  const { $, esc, telemetryStore, switchPage, sparkStore, sparklineSvg } = ctx;
  const mq = window.matchMedia ? window.matchMedia(`(max-width: ${PHONE_MAX}px)`) : null;
  const phone = () => Boolean(mq && mq.matches);
  const num = (v) => {
    const n = typeof v === "number" ? v : Number(v);
    return v === null || v === undefined || v === "" || !Number.isFinite(n) ? null : n;
  };

  /* Honest fleet reading: average live util across local GPU cards; VRAM pool % as the fallback. */
  function gpuReading() {
    const topo = telemetryStore.get("fleetTopo");
    if (!topo || !topo.fresh || !topo.nodes) return null;
    let uSum = 0, uN = 0, used = 0, total = 0;
    Object.values(topo.nodes).forEach((n) => {
      if (!n || n.kind !== "gpu" || !LIVE_STATES.includes(n.state)) return;
      (n.gpus || []).forEach((c) => { const u = num(c && c.util); if (u !== null) { uSum += u; uN += 1; } });
      if (n.vramTotal) { used += n.vramUsed || 0; total += n.vramTotal; }
    });
    if (uN) return { pct: Math.max(0, Math.min(100, uSum / uN)), unit: "GPU", note: `Average live GPU util across ${uN} local card${uN === 1 ? "" : "s"}` };
    if (total > 0) return { pct: Math.max(0, Math.min(100, (used / total) * 100)), unit: "VRAM", note: `Live VRAM pool ${used.toFixed(1)} of ${total.toFixed(1)} GB` };
    return null;
  }

  function setArc(id, pct) {
    const el = $(id);
    if (el) el.setAttribute("stroke-dasharray", pct === null ? "0 100" : `${pct.toFixed(1)} ${(100 - pct).toFixed(1)}`);
  }

  function renderRings() {
    const r = gpuReading();
    const pct = r ? r.pct : null;
    setArc("mg-pulse-arc", pct);
    setArc("mg-gr-arc", pct);
    const dot = $("mg-pulse-dot");
    if (dot) dot.setAttribute("data-tone", r ? (pct >= 60 ? "hot" : "live") : "off");
    const pulse = $("btn-mobile-pulse");
    if (pulse) {
      const model = ($("mg-pulse-model") && $("mg-pulse-model").getAttribute("data-full")) || "";
      pulse.title = `${r ? `${r.note}: ${Math.round(pct)}%` : "Fleet pulse: waiting for live telemetry"}${model ? ` · Model ${model}` : ""} · Open Deck Overview`;
    }
    const ring = $("chat-gpu-ring");
    if (ring) {
      ring.hidden = !r;
      if (r) {
        $("mg-gr-num").textContent = `${Math.round(pct)}%`;
        $("mg-gr-unit").textContent = r.unit;
        ring.title = `${r.note}: ${Math.round(pct)}%. Open Fleet`;
        ring.setAttribute("aria-label", `${r.unit} ${Math.round(pct)} percent, open Fleet`);
        ring.setAttribute("data-tone", pct >= 60 ? "hot" : "live");
      }
    }
  }

  /* Inline NUC load trace on the empty plate: real sparkStore samples only (>= 3), never decorative. */
  function renderLiveCard() {
    const card = $("mg-live-card");
    if (!card || !sparkStore) return;
    const vals = sparkStore.values("nuc_cpu") || [];
    const v = telemetryStore.get("fleetVitals");
    const host = v && v.host ? v.host : null;
    if (vals.length < 3 || !host) { card.hidden = true; card.setAttribute("data-live", "0"); return; }
    const cpu = num(host.cpu_pct), temp = num(host.temp_c);
    const svg = sparklineSvg(vals, { width: 320, height: 44, label: "NUC CPU", unit: "%", minSpan: 10, floor: 0, ceil: 100, key: "mg_nuc_cpu", capacity: vals.length }).replace("<svg ", '<svg preserveAspectRatio="none" ');
    const bits = ["NUC LOAD", cpu !== null ? `${Math.round(cpu)}% CPU` : "", temp !== null ? `${Math.round(temp)}C` : ""].filter(Boolean);
    $("mg-live-trace").innerHTML = svg;
    $("mg-live-meta").innerHTML = bits.map((b) => `<span>${esc(b)}</span>`).join('<i aria-hidden="true"></i>');
    card.setAttribute("data-live", "1");
    card.hidden = false;
  }

  function syncModel() {
    const src = $("rail-cartridge-note");
    const out = $("mg-pulse-model");
    if (!src || !out) return;
    const full = String(src.textContent || "").trim();
    if (!full || /^probing$/i.test(full)) return;
    const short = full.replace(/^[a-z0-9_-]+\//i, "").replace(/^gpt-\d+(\.\d+)?-/i, "");
    out.textContent = short.length > 11 ? `${short.slice(0, 10)}..` : short;
    out.setAttribute("data-full", full);
    renderRings();
  }

  function syncPlaceholder() {
    const ta = $("chat-input");
    if (!ta) return;
    const cur = ta.getAttribute("placeholder") || "";
    if (cur !== PH_DESK && cur !== PH_PHONE) return;   // a live state (busy, halted) owns it right now
    ta.setAttribute("placeholder", phone() ? PH_PHONE : PH_DESK);
  }

  function toggleOpen(el, btn, force) {
    if (!el) return false;
    const on = typeof force === "boolean" ? force : !el.classList.contains("mg-open");
    el.classList.toggle("mg-open", on);
    if (btn) btn.setAttribute("aria-expanded", String(on));
    return on;
  }

  /* Button semantics on the debrief head only where it actually toggles (phone). */
  function syncDebriefA11y() {
    const strip = $("chat-debrief");
    const head = strip && strip.querySelector(".debrief-head");
    if (!head) return;
    if (phone()) {
      head.setAttribute("role", "button");
      head.setAttribute("tabindex", "0");
      head.setAttribute("aria-expanded", String(strip.classList.contains("mg-open")));
      head.setAttribute("title", "Daily Debrief: tap for Brief Me / Dismiss");
    } else {
      ["role", "tabindex", "aria-expanded", "title"].forEach((a) => head.removeAttribute(a));
    }
  }

  function bindDebrief() {
    const strip = $("chat-debrief");
    const head = strip && strip.querySelector(".debrief-head");
    if (!head) return;
    syncDebriefA11y();
    const flip = () => { if (phone()) toggleOpen(strip, head); };
    head.addEventListener("click", flip);
    head.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); flip(); } });
    ["btn-debrief-brief", "btn-debrief-dismiss"].forEach((id) => {
      const b = $(id);
      if (b) b.addEventListener("click", () => { if (phone()) toggleOpen(strip, head, false); });
    });
  }

  function bindAsks() {
    const btn = $("btn-chat-asks");
    const row = $("chat-starters-row");
    if (!btn || !row) return;
    btn.addEventListener("click", () => toggleOpen(row, btn));
    row.addEventListener("click", (e) => { if (e.target.closest("button")) toggleOpen(row, btn, false); });
  }

  function bindTopics() {
    const btn = $("btn-social-topics");
    const bar = $("social-scout-bar");
    if (!btn || !bar) return;
    btn.addEventListener("click", () => {
      const on = toggleOpen(bar, btn);
      if (on) { const inp = $("social-scout-query-input"); if (inp && !phone()) inp.focus(); }
    });
  }

  function bind() {
    const pulse = $("btn-mobile-pulse");
    const deckBtn = $("btn-deck-mobile");
    if (pulse && deckBtn) {
      pulse.addEventListener("click", () => deckBtn.click());
      if (typeof MutationObserver === "function") {
        new MutationObserver(() => pulse.setAttribute("aria-expanded", deckBtn.getAttribute("aria-expanded") || "false"))
          .observe(deckBtn, { attributes: true, attributeFilter: ["aria-expanded"] });
      }
    }
    const ring = $("chat-gpu-ring");
    if (ring) ring.addEventListener("click", () => switchPage("system"));
    const live = $("mg-live-card");
    if (live) live.addEventListener("click", () => switchPage("system"));
    const note = $("rail-cartridge-note");
    if (note && typeof MutationObserver === "function") {
      new MutationObserver(syncModel).observe(note, { childList: true, characterData: true, subtree: true });
    }
    bindDebrief();
    bindAsks();
    bindTopics();
    telemetryStore.subscribe("fleetTopo", renderRings);
    telemetryStore.subscribe("fleetVitals", renderLiveCard);
    const onMq = () => {
      syncPlaceholder();
      if (!phone()) {
        const st = $("chat-debrief");
        if (st) st.classList.remove("mg-open");
      }
      syncDebriefA11y();
    };
    if (mq) { if (mq.addEventListener) mq.addEventListener("change", onMq); else if (mq.addListener) mq.addListener(onMq); }
    syncPlaceholder();
    syncModel();
    renderRings();
    renderLiveCard();
  }

  return { bind, renderRings, renderLiveCard, isPhone: phone };
}
