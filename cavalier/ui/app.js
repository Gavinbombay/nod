import { hydratePersona, getPersona } from "/js/persona-store.js?v=108";
/* Cavalier MFD Frontend Controller (Zero-dependency Vanilla JS, zero-build ES modules) */
import { createAppsDeck } from "/js/apps-deck.js?v=108";
import { createDebrief } from "/js/debrief.js?v=108";
import { createGalleryPreview } from "/js/gallery-preview.js?v=108";
import { createDiffCompare } from "/js/diff-compare.js?v=108";
import { createSparkStore, sparkSlot, sparklineSvg } from "/js/sparklines.js?v=108";
import { createMobileGlass } from "/js/mobile-glass.js?v=108";
import { createApprovalRail } from "/js/approval-rail.js?v=108";
import { createCommandPalette } from "/js/command-palette.js?v=108";
import { createTimeline } from "/js/timeline.js?v=108";
import { createThreadRail, charBudgetHtml, syncCharBudget } from "/js/thread-rail.js?v=108";
import { mountStudio280Meter, syncStudio280Meter, mountStudioDraftControls, scheduleStudioDraftSave, clearStudioDraftForThread, bindStudioDraftLockGuard } from "/js/studio-draft-autosave.js?v=108";
import { createDeckOverview } from "/js/deck-overview.js?v=108";
import { createFleetView } from "/js/fleet-view.js?v=108";
import { createSocialTriage } from "/js/social-triage.js?v=108";
import { createMediaLightbox } from "/js/media-lightbox.js?v=108";
import { createChatView } from "/js/chat-view.js?v=108";
import { createMemoryView } from "/js/memory-view.js?v=108";
import { createHoloDeck } from "/js/holo-deck.js?v=108";
import { createHudDirector } from "/js/hud-director.js?v=108";
import { createHudKinetics } from "/js/hud-kinetics.js?v=108";
import { createSocialHub } from "/js/social-hub.js?v=108";
import { createCliAgentsPanel } from "/js/cli-agents-panel.js?v=108";
import { createEvidencePicker } from "/js/evidence-picker.js?v=108";
import { installArtifactViewer } from "/js/artifact-viewer.js?v=108";
import { initOpsAttention } from "/js/ops-attention.js?v=108";
import { createQueueAuditModal, createStudioHygieneController } from "/js/queue-audit-modal.js?v=108";
(() => {
  "use strict";

  const state = {
    authenticated: false,
    pinLength: 6,
    pinBuffer: "",
    activePage: "chat",
    appsDockTab: "projects",
    status: null,
    statusFetchedAt: 0,
    commsFilter: "PENDING",
    commsItems: [],
    commsCounts: { PENDING: 0, STAGED: 0, HELD: 0, DISMISSED: 0, ALL: 0 },
    selectedCommsId: null,
    dispatchItems: [],
    chatMessages: [],
    memoryData: null,
    memoryQuery: "",
    systemData: null,
    pollTimer: null,
    vitalsTimer: null,
    clockTimer: null,
    preflightTimers: {},
    toastTimer: null,
    socialTab: "scout",
    socialItems: [],
    socialSelectedId: null,
    socialMeta: null,
    oauthFlow: null,
    socialMedia: [],
    autoDraftedIds: {},
    studioSelectedThread: null,
    chatContext: null,
    bayTimer: null,
    bayTimerPage: "",
    socialDirty: false,
    presence: "",
    lastLiveStepCount: 0,
    chatJobPollAt: 0,
    studioDocked: false,
    railOpen: false,
    nodRuns: null,
    telemetry: null,
  };

  /* ============================================================
   * F0: SHARED TELEMETRY STORE
   * One in-memory snapshot per source, fed only by the existing pollers
   * (/api/status, /api/system, /api/social, /api/chat/live, comms, nod state).
   * Widgets subscribe(key, fn) instead of fetching, so a future SSE feed can
   * publish into the same keys without touching any widget.
   * ============================================================ */
  const telemetryStore = (() => {
    const data = {};
    const stamps = {};
    const subs = new Map();
    return {
      data,
      get(key) { return data[key]; },
      at(key) { return stamps[key] || 0; },
      ageMs(key) { return stamps[key] ? Date.now() - stamps[key] : Infinity; },
      publish(key, value) {
        data[key] = value;
        stamps[key] = Date.now();
        (subs.get(key) || []).slice().forEach((fn) => {
          try { fn(value, key); } catch (_) {}
        });
      },
      subscribe(key, fn) {
        if (!subs.has(key)) subs.set(key, []);
        subs.get(key).push(fn);
        return () => {
          const arr = subs.get(key) || [];
          const i = arr.indexOf(fn);
          if (i !== -1) arr.splice(i, 1);
        };
      },
    };
  })();
  state.telemetry = telemetryStore.data;
  const subscribe = (key, fn) => telemetryStore.subscribe(key, fn);

  /* v31 REQ-20: honest rolling sparkline history (last 36 live samples per series).
   * Fed ONLY when real /api/fleet/vitals and /api/system payloads land in F0. Registered
   * before any widget subscriber so every render already sees the newest sample. */
  const sparkStore = createSparkStore(36);
  const SPARK_OPTS = {
    nuc_cpu: { label: "NUC CPU", unit: "%", minSpan: 10, floor: 0, ceil: 100 },
    nuc_temp: { label: "NUC Temp", unit: "C", minSpan: 6, floor: 0 },
    nuc_npu: { label: "Intel NPU", unit: "%", minSpan: 10, floor: 0, ceil: 100 },
    laya_ms: { label: "LAYA latency", unit: " ms", minSpan: 10, floor: 0 },
    vram_pct: { label: "VRAM", unit: "%", minSpan: 10, floor: 0, ceil: 100 },
    util_pct: { label: "GPU util", unit: "%", minSpan: 10, floor: 0, ceil: 100 },
  };
  function sparkKeyGpu(workerId, idx, metric) { return `gpu:${workerId}|${idx}:${metric}`; }
  function spark(key, metric, tone) {
    return sparkSlot(sparkStore, key, { ...(SPARK_OPTS[metric] || {}), tone: tone || "" });
  }
  telemetryStore.subscribe("fleetVitals", (v) => {
    if (!v) return;
    const at = Date.now();
    const h = v.host || null;
    if (h) {
      sparkStore.push("nuc_cpu", fleetNum(h.cpu_pct), at);
      sparkStore.push("nuc_temp", fleetNum(h.temp_c), at);
    }
    if (v.npu && v.npu.available) sparkStore.push("nuc_npu", fleetNum(v.npu.util_pct), at);
  });
  telemetryStore.subscribe("system", (d) => {
    if (!d) return;
    const at = Date.now();
    const laya = (d.extras && d.extras.laya) || null;
    if (laya && laya.online) sparkStore.push("laya_ms", fleetNum(laya.avg_ms), at);
    const workers = (d.status && d.status.diffuser && d.status.diffuser.workers) || [];
    workers.forEach((w) => {
      const st = String(w.status || "");
      if (st !== "active" && st !== "draining") return;
      const id = String(w.worker_id || "");
      fleetCards(w).forEach((c) => {
        if (c.frac !== null) sparkStore.push(sparkKeyGpu(id, c.idx, "vram_pct"), c.frac * 100, at);
        if (c.util !== null) sparkStore.push(sparkKeyGpu(id, c.idx, "util_pct"), c.util, at);
      });
    });
  });
  /* v20: read-only bridge so the lazily loaded Spatial Core reads the same F0 snapshot. */
  window.__cavalierTelemetry = Object.freeze({
    get: (key) => telemetryStore.get(key),
    at: (key) => telemetryStore.at(key),
    ageMs: (key) => telemetryStore.ageMs(key),
    subscribe: (key, fn) => telemetryStore.subscribe(key, fn),
  });

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, isError = false, action = null) {
    const el = $("mfd-toast");
    el.textContent = "";
    const txt = document.createElement("span");
    txt.textContent = msg;
    el.appendChild(txt);
    if (action && action.label && typeof action.run === "function") {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "toast-action mono";
      b.textContent = action.label;
      b.addEventListener("click", () => {
        el.classList.add("hidden");
        action.run();
      });
      el.appendChild(b);
    }
    el.classList.toggle("is-error", isError);
    el.classList.toggle("has-action", Boolean(action));
    el.classList.remove("hidden");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), action ? 6500 : 3400);
  }

  async function copyText(text) {
    const val = String(text ?? "");
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(val);
        return true;
      }
    } catch (_) {}
    try {
      const ta = document.createElement("textarea");
      ta.value = val;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-1000px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, val.length);
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (_) {
      return false;
    }
  }

  function isTypingTarget(el) {
    const node = el || document.activeElement;
    if (!node) return false;
    const tag = node.tagName || "";
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(node.isContentEditable);
  }

  /* Shared actionable empty state: calm sentence case copy, at most one action. */
  const emptyActions = new Map();
  function emptyState(title, hint = "", actionLabel = "", actionFn = null) {
    let btn = "";
    if (actionLabel && typeof actionFn === "function") {
      const key = `${actionLabel}|${title}`.slice(0, 120);
      emptyActions.set(key, actionFn);
      btn = `<button type="button" class="hw-btn hw-btn-sm hw-btn-primary empty-state-action" data-empty-action="${esc(key)}">${esc(actionLabel)}</button>`;
    }
    return `<div class="empty-state empty-state-card is-calm-empty"><div class="empty-state-title">${esc(title)}</div>${hint ? `<div class="empty-state-hint">${esc(hint)}</div>` : ""}${btn}</div>`;
  }

  function relAge(iso) {
    const t = Date.parse(iso || "");
    if (Number.isNaN(t)) return "";
    const secs = Math.max(0, Math.round((Date.now() - t) / 1000));
    if (secs < 60) return "just now";
    if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
    if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`;
    return `${Math.floor(secs / 86400)}d ago`;
  }


  /* v62: CSP-safe broken media guard (script-src 'self' blocks inline onerror). */
  document.addEventListener("error", (ev) => {
    const t = ev.target;
    if (!(t instanceof HTMLImageElement)) return;
    if (!t.classList.contains("studio-media-preview") && !t.classList.contains("hcw-pv-media")) return;
    const wrap = t.closest(".studio-media-wrap");
    if (wrap) wrap.hidden = true;
    else t.hidden = true;
  }, true);

  async function api(path, opts = {}) {
    const fetchOpts = {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    };
    if (opts.headers && typeof opts.headers === "object") {
      Object.assign(fetchOpts.headers, opts.headers);
    }
    if (opts.body !== undefined) {
      fetchOpts.headers["Content-Type"] = "application/json";
      fetchOpts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, fetchOpts);
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (resp.status === 401 && !path.startsWith("/api/auth/")) {
      if (state.authenticated) {
        enterLockedState("SESSION EXPIRED OR LOCKED");
      }
      throw new Error("Locked");
    }
    return { ok: resp.ok, status: resp.status, data };
  }

  /* ============================================================
   * PIN LOCK GATE
   * ============================================================ */
  function renderPinSlots(isError = false) {
    const bay = $("pin-slots");
    const slots = bay.querySelectorAll(".pin-slot");
    slots.forEach((slot, idx) => {
      slot.classList.toggle("is-filled", idx < state.pinBuffer.length);
      slot.classList.toggle("is-error", isError);
    });
    bay.classList.toggle("has-input", state.pinBuffer.length > 0 && !isError);
  }

  /* v28 REQ-17: 280ms spatial glass unlock. The monolith scales up and dissolves while the
   * deck resolves into focus; prefers-reduced-motion (or a session restore) swaps instantly.
   * The shared stage leaves its telemetry-free locked state only after a verified unlock. */
  let unlockTimer = 0;
  const UNLOCK_MS = 380;
  function revealDeck(animate) {
    const gate = $("pin-gate");
    const shell = $("mfd-shell");
    clearTimeout(unlockTimer);
    if (holoDeck && typeof holoDeck.applyHudMode === "function") holoDeck.applyHudMode();
    if (spatial.stage && spatial.stage.setLocked) spatial.stage.setLocked(false);
    if (!animate || prefersReducedMotion()) {
      gate.classList.remove("is-unlocking");
      gate.classList.add("hidden");
      shell.classList.remove("is-locked", "deck-resolve");
      return;
    }
    gate.classList.add("is-unlocking");
    shell.classList.add("deck-resolve");
    void shell.offsetWidth;
    shell.classList.remove("is-locked");
    unlockTimer = setTimeout(() => {
      gate.classList.add("hidden");
      gate.classList.remove("is-unlocking");
      shell.classList.remove("deck-resolve");
    }, UNLOCK_MS + 20);
  }

  function setPinStatus(text, cls = "") {
    const el = $("pin-status");
    el.textContent = text;
    el.className = "pin-status mono" + (cls ? " " + cls : "");
  }

  function enterLockedState(msg = "ENTER 6-DIGIT OPERATOR PIN", forceClear = false) {
    const gateEl = $("pin-gate");
    const alreadyLockedWithInput = !forceClear && !state.authenticated && gateEl && !gateEl.classList.contains("hidden") && state.pinBuffer.length > 0;
    state.authenticated = false;
    try { if (typeof artifactViewer !== "undefined" && artifactViewer && artifactViewer.isOpen()) artifactViewer.close(); } catch {}
    if (!alreadyLockedWithInput) {
      state.pinBuffer = "";
    }
    stopFleetMap();
    stopMemoryMap();
    memMap.graph = null;
    memMap.graphSig = "";
    memMap.fetchedAt = 0;
    memMap.selected = "";
    clearInterval(state.pollTimer);
    state.pollTimer = null;
    clearInterval(state.vitalsTimer);
    state.vitalsTimer = null;
    stopBayPoll();
    closePalette(false);
    try { deckOverview.close(false); } catch (_) {}
    closeShortcutHud(false);
    closeApplyDiff();
    closeApprovalRail();
    closeTimelineDrawer(false);
    stopLiveStream();
    setLiveMode("off");
    if (hudDirector) hudDirector.onLock();
    alerts.baseline = null;
    clearTimeout(unlockTimer);
    if (spatial.stage && spatial.stage.setLocked) spatial.stage.setLocked(true);
    $("mfd-shell").classList.remove("deck-resolve");
    $("mfd-shell").classList.add("is-locked");
    $("pin-gate").classList.remove("hidden", "is-unlocking");
    renderPinSlots(false);
    setPinStatus(msg);
  }

  async function submitPin() {
    if (state.pinBuffer.length < 4) {
      setPinStatus("ENTER FULL OPERATOR PIN", "is-error");
      return;
    }
    setPinStatus("VERIFYING PIN...", "");
    const { ok, data } = await api("/api/auth/unlock", {
      method: "POST",
      body: { pin: state.pinBuffer },
    });
    if (!ok || !data.authenticated) {
      renderPinSlots(true);
      setPinStatus((data.message || "PIN REJECTED").toUpperCase(), "is-error");
      state.pinBuffer = "";
      setTimeout(() => renderPinSlots(false), 550);
      return;
    }
    state.authenticated = true;
    state.pinBuffer = "";
    setPinStatus("ACCESS GRANTED", "is-ok");
    revealDeck(true);
    await bootAuthenticatedMFD();
  }

  function handlePinKey(key) {
    if (state.authenticated) return;
    if (key === "CLR") {
      state.pinBuffer = "";
      renderPinSlots(false);
      setPinStatus("ENTER 6-DIGIT OPERATOR PIN");
      return;
    }
    if (key === "ENT") {
      submitPin();
      return;
    }
    if (/^\d$/.test(key) && state.pinBuffer.length < state.pinLength) {
      state.pinBuffer += key;
      renderPinSlots(false);
      setPinStatus("PIN INPUT: " + state.pinBuffer.length + "/" + state.pinLength);
      if (state.pinBuffer.length === state.pinLength) {
        submitPin();
      }
    }
  }

  /* ============================================================
   * TOP ANNUNCIATOR & SUBSYSTEM TELEMETRY
   * ============================================================ */
  function renderSubsystemChips(subsystems, elapsedSec) {
    const order = ["NOD", "DIFFUSER", "THALADEX", "STREAMLINE"];
    const html = order
      .map((name) => {
        const s = (subsystems && subsystems[name]) || { name, status: "OFFLINE", age_secs: 0, latency_ms: null, detail: "unreachable" };
        const age = Number(s.age_secs || 0) + elapsedSec;
        const st = s.status || "OFFLINE";
        const cls = st === "ONLINE" ? "" : st === "DEGRADED" || st === "STALE" ? "is-degraded" : "is-offline";
        const readout = st === "OFFLINE" ? "OFFLINE" : st === "DEGRADED" ? "DEG" : age + "s";
        const tip = `${name}: ${st}${s.latency_ms != null ? " (" + s.latency_ms + "ms)" : ""} | ${s.detail || s.error || ""}`;
        return `<span class="sub-chip ${cls}" title="${esc(tip)}"><span class="sub-dot"></span><span>${name}</span><span class="sub-age">${esc(readout)}</span></span>`;
      })
      .join("");
    $("desktop-subsystems").innerHTML = html;
    const mobSub = $("mobile-subsystems");
    if (mobSub) mobSub.innerHTML = html;
    const arcMap = {
      NOD: "ring-arc-nod",
      DIFFUSER: "ring-arc-diffuser",
      THALADEX: "ring-arc-thaladex",
      STREAMLINE: "ring-arc-streamline",
    };
    order.forEach((name) => {
      const arc = $(arcMap[name]);
      if (!arc) return;
      const st = ((subsystems && subsystems[name]) || {}).status || "OFFLINE";
      arc.setAttribute("class", "ring-arc " + (st === "ONLINE" ? "is-on" : st === "DEGRADED" || st === "STALE" ? "is-deg" : "is-off"));
    });
  }

  function humanPhaseLabel(code) {
    const map = {
      HALT: "Halt Active",
      FAILED: "System Fault",
      BLOCKED: "Blocked",
      DEGRADED: "Degraded",
      STALE: "Stale Signal",
      WAITING_OPERATOR: "Waiting Approval",
      ACTIVE: "Active",
      IDLE: "Standing By",
    };
    return map[code] || code || "Standing By";
  }

  /* v19: one Social count (Inbox + pending GitHub / Comms), Comms mirrors, Fleet worker pill. */
  function renderNavBadges(st) {
    const pending = Number(st.pending_comms || 0);
    const inbox = Number((st.social_counts && st.social_counts.inbox) || 0);
    const socBadge = $("badge-social");
    if (socBadge) {
      const sc = inbox + pending;
      socBadge.textContent = sc > 99 ? "99+" : String(sc);
      socBadge.classList.toggle("hidden", sc === 0);
      socBadge.title = `${inbox} Inbox + ${pending} GitHub / Comms pending`;
    }
    const badge = $("badge-comms");
    if (badge) {
      badge.textContent = String(pending);
      badge.classList.toggle("is-hot", pending > 0);
    }
    document.querySelectorAll(".fam-comms-mirror").forEach((el) => {
      el.textContent = String(pending);
      el.classList.toggle("is-hot", pending > 0);
    });
    const fleet = $("badge-fleet");
    const diff = st.diffuser;
    if (fleet && diff && Array.isArray(diff.workers)) {
      const total = diff.workers.length;
      const online = diff.workers.filter((w) => String(w.status || "").toLowerCase() === "active").length;
      fleet.textContent = `${online}/${total}`;
      fleet.classList.toggle("hidden", total === 0);
      fleet.setAttribute("data-tone", !diff.online || online === 0 ? "off" : online < total ? "warn" : "ok");
      fleet.title = diff.online ? `${online} of ${total} Diffuser workers online` : "Diffuser unreachable";
    }
  }

  const RAIL_PRESENCE = {
    idle: ["Ready", "ok"],
    waiting: ["Waiting", "warn"],
    thinking: ["Thinking", "warn"],
    shipping: ["Shipping", "warn"],
    degraded: ["Degraded", "warn"],
    halt: ["Halted", "fail"],
    fault: ["Fault", "fail"],
  };

  function renderRailPresence(p) {
    const pill = $("rail-status-pill");
    const word = $("rail-phase-word");
    if (!pill || !word) return;
    const [label, tone] = RAIL_PRESENCE[p] || ["Ready", "ok"];
    word.textContent = label;
    pill.setAttribute("data-tone", tone);
    const st = state.status;
    pill.title = st ? (st.state_detail || st.state || label) : label;
  }

  function renderTopAnnunciator() {
    const st = state.status;
    if (!st) return;

    const shell = $("mfd-shell");
    if (shell) shell.setAttribute("data-state", st.state || "IDLE");

    const rawModelIssue = st.model_issue || (st.nod && (st.nod.model_issue || (st.nod.configuration && st.nod.configuration.modelIssue))) || null;
    const issueMsg = rawModelIssue ? (typeof rawModelIssue === "string" ? rawModelIssue : (rawModelIssue.reason || rawModelIssue.message || "Model degraded")) : "";
    const label = issueMsg ? "Model Issue" : humanPhaseLabel(st.state);
    const pill = $("primary-state-pill");
    const pillText = $("primary-state-text");
    if (pillText) pillText.textContent = label;
    else pill.textContent = label;
    pill.setAttribute("data-state", issueMsg ? "DEGRADED" : st.state);
    pill.classList.toggle("has-model-issue", Boolean(issueMsg));
    pill.title = issueMsg ? `Model issue: ${issueMsg}` : (st.state_detail || st.state);

    let cartNote = "Cartridge unknown";
    if (st.cartridge && st.cartridge.id) {
      const shortModel = String(st.cartridge.id).replace(/^diffuser\//, "");
      const tier = st.cartridge.tier === "onboarding_transition" ? "onboarding" : "active";
      cartNote = `${shortModel} · ${tier}`;
    }

    const bannerText = st.cartridge && st.cartridge.tier === "onboarding_transition"
      ? "8B Onboarding · Human Approval Required"
      : (st.cartridge_banner || "8B Onboarding · Human Approval Required");
    const cartPill = $("cartridge-pill");
    const nodModel = st.nod_model || (st.nod && st.nod.configuration && st.nod.configuration.model);
    const isOauthModel = Boolean(nodModel && !String(nodModel).startsWith("diffuser/"));
    cartPill.textContent = isOauthModel ? `${nodModel} · OAuth Bridge · Approval Enforced` : bannerText;
    cartPill.title = isOauthModel ? `Nod active model: ${nodModel} (local 8B backup ready)` : (st.cartridge ? `${st.cartridge.label} (${st.cartridge.hardware})` : "");
    const railNote = $("rail-cartridge-note");
    if (railNote) {
      const cleanModel = isOauthModel
        ? String(nodModel).replace(/^[a-z]+\//i, "")
        : (st.cartridge && st.cartridge.id ? String(st.cartridge.id).replace(/^diffuser\//, "") : "No model");
      railNote.textContent = cleanModel;
      railNote.title = isOauthModel ? `Nod active model: ${nodModel}` : cartNote;
    }
    const mobCart = $("mobile-cartridge-pill");
    const mobModel = isOauthModel ? nodModel : (st.cartridge && st.cartridge.label ? st.cartridge.label : cartNote);
    if (mobCart) mobCart.innerHTML = `<span class="dot-indicator dot-champagne">${esc(label)}</span><span class="mobile-model-name" title="${esc(mobModel)}">${esc(mobModel)}</span>`;

    const halted = Boolean(st.halted);
    $("top-annunciator").classList.toggle("is-halted", halted);
    $("btn-halt").classList.toggle("is-active", halted);
    $("btn-halt").setAttribute("aria-pressed", String(halted));
    $("btn-halt-label").textContent = halted ? "Halted" : "Halt";
    $("halt-banner").classList.toggle("hidden", !halted);

    const pending = Number(st.pending_comms || 0);
    renderNavBadges(st);

    const elapsed = state.statusFetchedAt ? Math.max(0, Math.floor((Date.now() - state.statusFetchedAt) / 1000)) : 0;
    renderSubsystemChips(st.subsystems, elapsed);
    renderSyncReadout();

    // Reflect HALT lock on action keys
    const approveBtn = $("act-approve");
    if (approveBtn) {
      approveBtn.disabled = halted || !state.selectedCommsId;
    }
    const stageBtn = $("btn-stage-dispatch");
    if (stageBtn) {
      stageBtn.disabled = halted;
    }
    applyPresence();
    syncChatStarters();
  }

  /* ============================================================
   * CAVALIER PRESENCE HALO (EVERY STATE MAPS TO A LIVE FIELD)
   * ============================================================ */
  const PRESENCE_FRESH_MS = 30000;
  function computePresence() {
    const st = state.status;
    if (!st) return "unknown";
    const code = String(st.state || "");
    if (st.halted || code === "HALT") return "halt";
    if (code === "FAILED" || code === "BLOCKED") return "fault";
    if (code === "DEGRADED" || code === "STALE") return "degraded";
    const sc = st.social_counts || {};
    const shippingNow = Number(sc.shipping || 0) > 0
      || (Array.isArray(state.socialItems) && state.socialItems.some((i) => i.status === "SHIPPING"));
    if (shippingNow) return "shipping";
    if (state.chatBusy || (state.chatLiveThink && state.chatLiveThink.busy)) return "thinking";
    if (code === "WAITING_OPERATOR") return "waiting";
    const fresh = state.statusFetchedAt && (Date.now() - state.statusFetchedAt) < PRESENCE_FRESH_MS;
    return fresh ? "idle" : "stale";
  }

  function applyPresence() {
    const shell = $("mfd-shell");
    if (!shell) return;
    syncReasoningBar();
    const p = computePresence();
    renderRailPresence(p);
    /* v37: Spatial Core mood, live fields only. */
    const st = state.status || {}, sc = st.social_counts || {};
    const mood = p === "halt" ? "halted"
      : state.chatBusy || (state.chatLiveThink && state.chatLiveThink.busy) ? "thinking"
      : Number(st.pending_comms || 0) + Number(sc.inbox || 0) + Number(sc.scout || 0) > 0 ? "attention" : "ready";
    if (mood !== state.mood) { state.mood = mood; shell.setAttribute("data-mood", mood); telemetryStore.publish("mood", mood); }
    if (p === state.presence) return;
    state.presence = p;
    shell.setAttribute("data-presence", p);
    telemetryStore.publish("presence", p);
  }

  let stepFlashTimer = null;
  function flashPresenceStep() {
    const shell = $("mfd-shell");
    if (!shell) return;
    shell.classList.remove("is-step");
    void shell.offsetWidth;
    shell.classList.add("is-step");
    clearTimeout(stepFlashTimer);
    stepFlashTimer = setTimeout(() => shell.classList.remove("is-step"), 450);
    telemetryStore.publish("presenceStep", Date.now());
  }

  /* ============================================================
   * v20 REQ-9: SPATIAL MODE (B1 3D core + B4 bay transitions)
   * The WebGL module is imported only when Spatial Mode is ON, so 2D pays zero.
   * Preference lives in localStorage; guardrail fallbacks pause 3D for the session
   * without overwriting the operator's saved choice.
   * ============================================================ */
  const SPATIAL_KEY = "cavalier_spatial_mode";

  /* v28 REQ-17: Curated dark-glass cockpit theme presets. CSS reads html[data-theme]; the
   * 3D modules read window.__cavalierTheme and recolor live on the "cavalier:theme" event. */
  const THEME_KEY = "cavalier_theme_v3";
  const DEFAULT_THEME = "holo";
  /* v63: Optical Holo (sapphire-ice cyan + warm champagne gold on a deep midnight void) is the
   * flagship default; Mission Control stays one click away as a clean secondary preset. */
  const THEMES = {
    "holo": {
      label: "Optical Holo", meta: "#05080F",
      void: 0x03060C, deep: 0x07101C, aura: 0x0E4A6B, auraRing: 0x38BDF8, auraLit: 0x38BDF8,
      accent: 0x67E8F9, accentSoft: 0xF0C274,
      holoA: 0x67E8F9, holoA2: 0x38BDF8, holoB: 0xF0C274,
    },
    "mission": {
      label: "Mission Control", meta: "#0D1015",
      void: 0x0D1015, deep: 0x101318, aura: 0x2E2419, auraRing: 0xFFC176, auraLit: 0xFFC176,
      accent: 0xFFC176, accentSoft: 0xFFD6A0,
      holoA: 0x75D8EF, holoA2: 0x75D8EF, holoB: 0xFFC176,
    },
    "nocturne-velvet": {
      label: "Nocturne Velvet", meta: "#110C12",
      void: 0x090609, deep: 0x130B12, aura: 0x8F223D, auraRing: 0x8F223D, auraLit: 0xC2506F,
      accent: 0xDFB977, accentSoft: 0xEBD09B,
    },
    "obsidian-slate": {
      label: "Obsidian Slate", meta: "#0B0F15",
      void: 0x07090D, deep: 0x0C1320, aura: 0x1E3A5F, auraRing: 0x4A78A8, auraLit: 0x4A78A8,
      accent: 0xCBD5E1, accentSoft: 0x93C5FD,
    },
    "midnight-amber": {
      label: "Midnight Amber", meta: "#120E0A",
      void: 0x0B0907, deep: 0x160E08, aura: 0x5C2E14, auraRing: 0xA65A2E, auraLit: 0xA65A2E,
      accent: 0xF59E0B, accentSoft: 0xFCD34D,
    },
  };
  let activeTheme = DEFAULT_THEME;
  function savedTheme() {
    try {
      const t = localStorage.getItem(THEME_KEY);
      if (t && Object.prototype.hasOwnProperty.call(THEMES, t)) return t;
    } catch (_) {}
    return DEFAULT_THEME;
  }
  function renderThemeSwatches() {
    document.querySelectorAll(".theme-swatch[data-theme-id]").forEach((b) => {
      const on = b.getAttribute("data-theme-id") === activeTheme;
      b.setAttribute("aria-checked", String(on));
      b.tabIndex = on ? 0 : -1;
    });
  }
  function setCockpitTheme(id, opts = {}) {
    if (!Object.prototype.hasOwnProperty.call(THEMES, id)) id = DEFAULT_THEME;
    const changed = id !== activeTheme;
    activeTheme = id;
    const t = THEMES[id];
    document.documentElement.setAttribute("data-theme", id);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", t.meta);
    window.__cavalierTheme = Object.freeze(Object.assign({ id }, t));
    if (opts.persist !== false) {
      try { localStorage.setItem(THEME_KEY, id); } catch (_) {}
    }
    renderThemeSwatches();
    if (changed || opts.broadcast) {
      try { window.dispatchEvent(new CustomEvent("cavalier:theme", { detail: { id } })); } catch (_) {}
    }
    if (changed && opts.toast) showToast(`Theme: ${t.label}`);
  }
  function initTheme() {
    activeTheme = "";
    setCockpitTheme(savedTheme(), { persist: false });
    const row = $("rail-theme-row");
    if (!row) return;
    row.addEventListener("click", (e) => {
      const b = e.target.closest(".theme-swatch[data-theme-id]");
      if (b) setCockpitTheme(b.getAttribute("data-theme-id"), { toast: true });
    });
    row.addEventListener("keydown", (e) => {
      if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
      const ids = Object.keys(THEMES);
      const step = e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 1;
      const next = ids[(ids.indexOf(activeTheme) + step + ids.length) % ids.length];
      e.preventDefault();
      setCockpitTheme(next, { toast: true });
      const b = row.querySelector(`.theme-swatch[data-theme-id="${next}"]`);
      if (b) b.focus();
    });
  }
  const SPATIAL_REASONS = {
    "webgl-unavailable": "WebGL is unavailable here",
    "webgl-context-lost": "the graphics context was lost",
    "battery-low": "battery is below 30% and discharging",
    "frame-budget": "frames ran slow for 3 seconds",
    "crest-texture": "the crest texture failed to load",
    "load-failed": "the 3D module failed to load",
    "no-host": "the rail hero is unavailable",
  };
  const STAGE_REASONS = Object.assign({}, SPATIAL_REASONS, { "no-host": "the telemetry bridge is unavailable" });
  const spatial = { on: false, core: null, stage: null, token: 0, paused: "" };
  /* v40: Optical Holo Stage controller (js/holo-deck.js), created in init(). */
  let holoDeck = null;
  let cliAgentsPanel = null;
  let hudDirector = null;   // v41 REQ-31 Live HUD Director (js/hud-director.js)
  function holoOn() { return Boolean(holoDeck && holoDeck.isOn()); }
  /* v21 Fleet 3D map state (declared early: spatial on/off and lock reference it). */
  const FLEET_VIEW_KEY = "cavalier_fleet_view";
  const FLEET_REASONS = Object.assign({}, SPATIAL_REASONS, { "no-host": "the Fleet stage is unavailable" });
  const FLEET_STALE_MS = 90000;
  const FLEET_RECENT_JOB_MS = 120000;
  const FLEET_BUSY_UTIL = 15;
  const FLEET_HIGH_VRAM = 0.85;
  const FLEET_THERMAL_C = 75;          // v27: GPU thermal rim threshold (real temp_c only)
  const FLEET_THERMAL_VRAM = 0.9;      // v27: sustained high VRAM also tints the rim
  const FLEET_VITALS_STALE_MS = 45000; // three missed 15s polls
  const JOB_ACTIVE_STATES = new Set(["running", "queued", "pending", "assigned", "dispatched", "accepted", "leased", "submitted"]);
  const fleetMap = { view: "", core: null, token: 0, paused: "", selected: "", loading: false, category: "", tour: false };
  /* v23 REQ-12: Memory 3D constellation state (declared early: spatial on/off and lock reference it). */
  const MEM_VIEW_KEY = "cavalier_memory_view";
  const MEM_REASONS = Object.assign({}, SPATIAL_REASONS, { "no-host": "the Memory stage is unavailable" });
  const memMap = {
    view: "", core: null, token: 0, paused: "", selected: "", loading: false,
    graph: null, graphSig: "", fetching: false, fetchedAt: 0, timeMs: null,
    query: "", spotCount: -1, category: "", orbit: false,
  };
  function prefersReducedMotion() {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }
  function spatialIsMobile() { return window.innerWidth < 900; }
  function spatialPreference() {
    try {
      const v = localStorage.getItem(SPATIAL_KEY);
      if (v === "on") return true;
      if (v === "off") return false;
    } catch (_) {}
    return !spatialIsMobile() && !prefersReducedMotion();
  }
  function renderSpatialToggle() {
    const btn = $("rail-spatial-toggle");
    if (!btn) return;
    btn.setAttribute("aria-checked", String(spatial.on));
    if (holoDeck) holoDeck.onSpatialChange();
    btn.setAttribute("data-mode", spatial.on ? "3d" : "2d");
    const paused = !spatial.on && spatial.paused;
    btn.setAttribute("data-paused", paused ? "true" : "false");
    btn.title = paused
      ? `3D paused: ${SPATIAL_REASONS[spatial.paused] || "guardrail"}. Click to retry.`
      : spatial.on ? "Spatial Mode on. Click for 2D." : "Spatial Mode off. Click for 3D.";
  }
  /* v22 REQ-11: shared 3D glass-hub backdrop stage behind #mfd-shell. Loaded only in
   * Spatial Mode; a stage guardrail trip only drops the backdrop to the CSS velvet. */
  function stopSpatialStage() {
    if (spatial.stage) { try { spatial.stage.dispose(); } catch (_) {} }
    spatial.stage = null;
    document.documentElement.removeAttribute("data-spatial");
  }
  function spatialStageFallback(reason) {
    stopSpatialStage();
    showToast(`3D backdrop paused, showing the flat velvet: ${STAGE_REASONS[reason] || "guardrail tripped"}.`);
  }
  async function startSpatialStage(token) {
    if (holoOn()) return;   // v40: the Optical Holo Stage owns the backdrop while it is up
    let mod;
    try {
      mod = await import("/spatial-stage.js?v=108");
    } catch (_) {
      if (token === spatial.token) spatialStageFallback("load-failed");
      return;
    }
    if (token !== spatial.token || spatial.stage || holoOn()) return;
    spatial.stage = mod.start({
      telemetry: window.__cavalierTelemetry,
      bay: navParent(state.activePage || "chat"),
      mobile: spatialIsMobile(),
      reducedMotion: prefersReducedMotion(),
      locked: !state.authenticated,
      lockBreath: !spatialIsMobile(),
      onReady: () => { if (token === spatial.token) document.documentElement.setAttribute("data-spatial", "on"); },
      onFallback: (reason) => { if (token === spatial.token) spatialStageFallback(reason); },
    });
  }
  function stopSpatial() {
    spatial.token++;
    stopSpatialStage();
    if (spatial.core) { try { spatial.core.dispose(); } catch (_) {} }
    spatial.core = null;
    spatial.on = false;
    const shell = $("mfd-shell");
    if (shell) shell.classList.remove("is-spatial", "is-spatial-ready");
    renderSpatialToggle();
    applyFleetView();
    applyMemoryView();
  }
  function spatialFallback(reason) {
    stopSpatial();
    spatial.paused = reason || "guardrail";
    renderSpatialToggle();
    showToast(`3D paused, showing 2D: ${SPATIAL_REASONS[spatial.paused] || "guardrail tripped"}.`);
  }
  async function startSpatial() {
    if (spatial.on) return;
    const shell = $("mfd-shell");
    const hero = $("rail-hero");
    const wrap = hero && hero.querySelector(".hero-ring-wrap");
    spatial.on = true;
    spatial.paused = "";
    const token = ++spatial.token;
    if (shell) shell.classList.add("is-spatial");
    renderSpatialToggle();
    applyFleetView();
    applyMemoryView();
    startSpatialStage(token);
    let mod;
    try {
      mod = await import("/spatial-core.js?v=108");
    } catch (_) {
      if (token === spatial.token) spatialFallback("load-failed");
      return;
    }
    if (token !== spatial.token) return;
    spatial.core = mod.start({
      wrap,
      hero,
      telemetry: window.__cavalierTelemetry,
      mobile: spatialIsMobile(),
      onReady: () => { if (token === spatial.token && shell) shell.classList.add("is-spatial-ready"); },
      onFallback: (reason) => { if (token === spatial.token) spatialFallback(reason); },
    });
    if (spatial.core && typeof spatial.core.setPaused === "function" && (railCompactActive() || holoOn())) {
      try { spatial.core.setPaused(true); } catch (_) {}
    }
  }
  /* v40: entering the Optical Holo Stage hides the rail + velvet backdrop, so their WebGL work
   * sleeps; leaving it restores both exactly as Spatial Mode had them. */
  function onHoloChange(on) {
    if (on) stopSpatialStage();
    else if (spatial.on && !spatial.stage) startSpatialStage(spatial.token);
    if (spatial.core && typeof spatial.core.setPaused === "function") {
      try { spatial.core.setPaused(on || railCompactActive()); } catch (_) {}
    }
    if (!on && spatial.stage) spatial.stage.setBay(navParent(state.activePage || "chat"));
  }
  function setSpatialMode(on, persist = true) {
    if (persist) {
      try { localStorage.setItem(SPATIAL_KEY, on ? "on" : "off"); } catch (_) {}
    }
    if (on) startSpatial();
    else { spatial.paused = ""; stopSpatial(); }
  }
  function toggleSpatialMode() { setSpatialMode(!spatial.on); }

  /* v31 REQ-20: Collapsible Zen Icon Rail (desktop >= 900px). 236px rail folds into a 68px
   * icon-only glass dock. Persisted; inert on mobile. The 3D medallion sleeps while folded. */
  const RAIL_COMPACT_KEY = "cavalier_rail_compact";
  const railWideMq = window.matchMedia ? window.matchMedia("(min-width: 900px)") : null;
  let railCompactPref = false;
  try { railCompactPref = localStorage.getItem(RAIL_COMPACT_KEY) === "1"; } catch (_) {}
  function railCompactActive() { return railCompactPref && (!railWideMq || railWideMq.matches); }
  function applyRailCompact() {
    const shell = $("mfd-shell");
    const on = railCompactActive();
    if (shell) shell.classList.toggle("is-rail-compact", on);
    const btn = $("btn-rail-compact");
    if (btn) {
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.setAttribute("aria-label", on ? "Expand rail (b)" : "Collapse rail (b)");
      btn.title = on ? "Expand rail (b)" : "Collapse rail (b)";
    }
    if (spatial.core && typeof spatial.core.setPaused === "function") {
      try { spatial.core.setPaused(on || holoOn()); } catch (_) {}
    }
  }
  function setRailCompact(on, opts = {}) {
    railCompactPref = Boolean(on);
    try { localStorage.setItem(RAIL_COMPACT_KEY, railCompactPref ? "1" : "0"); } catch (_) {}
    applyRailCompact();
    if (opts.toast) showToast(railCompactPref ? "Compact rail on." : "Full rail restored.");
  }
  function toggleRailCompact(opts = {}) {
    if (railWideMq && !railWideMq.matches) {
      if (opts.toast) showToast("Compact rail is a desktop view (900px and wider).", true);
      return;
    }
    setRailCompact(!railCompactPref, opts);
  }
  function initRailCompact() {
    const btn = $("btn-rail-compact");
    if (btn) btn.addEventListener("click", () => toggleRailCompact());
    if (railWideMq) {
      const onMq = () => applyRailCompact();
      if (railWideMq.addEventListener) railWideMq.addEventListener("change", onMq);
      else if (railWideMq.addListener) railWideMq.addListener(onMq);
    }
    applyRailCompact();
  }
  function initSpatialMode() {
    const btn = $("rail-spatial-toggle");
    if (btn) btn.addEventListener("click", toggleSpatialMode);
    renderSpatialToggle();
    if (spatialPreference()) startSpatial();
  }

  /* B4: crisp 220ms glass-bay entrance. Pure CSS on .mfd-page; never blocks input. */
  const BAY_ORDER = ["chat", "social", "system", "apps"];
  function playBayTransition(fromPage, toPage) {
    if (!spatial.on || prefersReducedMotion() || fromPage === toPage) return;
    const sec = document.querySelector(`.mfd-page[data-page="${toPage}"]`);
    if (!sec) return;
    const a = BAY_ORDER.indexOf(navParent(fromPage));
    const b = BAY_ORDER.indexOf(navParent(toPage));
    const dir = a === -1 || b === -1 || a === b ? 0 : b > a ? 1 : -1;
    sec.style.setProperty("--bay-dir", String(dir));
    sec.classList.remove("bay-enter");
    void sec.offsetWidth;
    sec.classList.add("bay-enter");
    const done = () => { sec.classList.remove("bay-enter"); sec.removeEventListener("animationend", done); };
    sec.addEventListener("animationend", done);
    setTimeout(done, 400);
  }

  async function refreshStatus(force = false) {
    try {
      const { ok, data } = await api("/api/status" + (force ? "?refresh=1" : ""));
      if (!ok) return;
      state.status = data;
      state.statusFetchedAt = Date.now();
      hydratePersona(data, socialHub && socialHub.getPlaybook ? socialHub.getPlaybook() : null);
      telemetryStore.publish("status", data);
    } catch (_) {}
  }

  async function toggleHalt(desired) {
    const nextVal = desired !== undefined ? desired : !(state.status && state.status.halted);
    const { ok, data } = await api("/api/halt", {
      method: "POST",
      body: {
        halted: nextVal,
        reason: nextVal ? "Operator engaged MFD HALT kill-switch" : "",
      },
    });
    if (ok) {
      showToast(data.halted ? "HALT ENGAGED: ALL STAGING BLOCKED" : "HALT RELEASED: NORMAL GATING RESTORED", data.halted);
      await refreshStatus(true);
      if (socialHub && socialHub.syncHalt) socialHub.syncHalt();
      if (state.activePage === "system") loadSystem(true);
    }
  }

  /* ============================================================
   * MODE NAVIGATION (7 SOFTKEYS + KEYS 1-7, CHAT CONTEXT BANNER)
   * ============================================================ */

  /* Bay-scoped gentle polling: Fleet every 15s, Social every 30s, paused when hidden. */
  function stopBayPoll() {
    if (state.bayTimer) clearInterval(state.bayTimer);
    state.bayTimer = null;
    state.bayTimerPage = "";
  }

  function socialEditing() {
    const page = $("page-social");
    const ae = document.activeElement;
    if (page && ae && page.contains(ae) && isTypingTarget(ae)) return true;
    return Boolean(state.socialDirty);
  }

  function fleetEditing() {
    const page = $("page-system");
    const ae = document.activeElement;
    if (page && ae && page.contains(ae) && isTypingTarget(ae)) return true;
    return Boolean(state.oauthFlow);
  }

  function startBayPoll(page) {
    if (state.bayTimerPage === page && state.bayTimer) return;
    stopBayPoll();
    let ms = 0;
    let fn = null;
    if (page === "system") {
      ms = 15000;
      fn = () => { if (!fleetEditing()) loadSystem(false); };
    } else if (page === "social") {
      ms = 30000;
      fn = () => { if (!socialEditing()) loadSocial(); };
    }
    if (!fn) return;
    state.bayTimerPage = page;
    state.bayTimer = setInterval(() => {
      if (!state.authenticated || document.hidden || state.activePage !== page) return;
      fn();
    }, ms);
  }

  /* v19: 4 primary tabs. Comms lives under Social; Runs and Memory live under Apps. */
  const NAV_PARENT = { comms: "social", dispatch: "apps", memory: "apps" };
  function navParent(page) { return NAV_PARENT[page] || page; }

  const MC_BC_LABELS = {
    chat: "Agent Chat",
    social: "Social Desk",
    comms: "Approvals & Comms",
    apps: "Projects & Apps",
    dispatch: "Runs & Dispatch",
    memory: "Memory Inspector",
    system: "Compute Fleet",
    automations: "Automations & Cases",
  };

  function dismissBriefOverlay() {
    try {
      if (hudDirector && hudDirector.isDirecting && hudDirector.isDirecting()) {
        hudDirector.handleEscape();
      }
    } catch {}
    const svg = document.getElementById("hud-leader-svg");
    if (svg) svg.remove();
    const rib = document.getElementById("hud-ribbon");
    if (rib) rib.hidden = true;
  }

  function switchPage(page) {
    dismissBriefOverlay();
    const prevPage = state.activePage;
    state.activePage = page;
    const bc = $("mc-bc-cur");
    if (bc) bc.textContent = MC_BC_LABELS[page] || page;
    startBayPoll(page);
    const parent = navParent(page);
    const activeAppsId = state.appsDockTab === "deck-bay" ? "softkey-deck-bay" : "softkey-projects";
    document.querySelectorAll(".softkey").forEach((btn) => {
      const on = btn.dataset.page === parent && (parent !== "apps" || btn.id === activeAppsId);
      btn.classList.toggle("is-active", on);
      if (on) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    document.querySelectorAll(".apps-seg[data-family-page]").forEach((b) => {
      const on = b.getAttribute("data-family-page") === page;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    document.querySelectorAll(".mfd-page").forEach((sec) => {
      sec.classList.toggle("is-active", sec.dataset.page === page);
    });
    playBayTransition(prevPage, page);
    if (prevPage !== page) { try { window.dispatchEvent(new CustomEvent("cavalier:kinetic", { detail: { kind: "page" } })); } catch (_) {} }
    if (holoDeck) holoDeck.onPage(page);
    if (spatial.stage) spatial.stage.setBay(parent);
    if (page === "system") applyFleetView();
    else if (fleetMap.core) fleetMap.core.setActive(false);
    if (page === "memory") applyMemoryView();
    else if (memMap.core) memMap.core.setActive(false);
    if (page === "comms") {
      loadComms();
      loadNodVerifications();
    }
    if (page === "social") loadSocial();
    if (page === "dispatch") {
      loadDispatches();
      runDispatchPreflight();
      loadNodRuns();
      if (cliAgentsPanel) cliAgentsPanel.refresh();
    }
    if (page === "chat") loadChat();
    if (page === "memory") {
      loadMemory(state.memoryQuery);
      loadNodMemory();
    }
    if (page === "apps") { loadNodWorkspace(); loadAppsDeck(false); }
    if (page === "system") loadSystem(false);
  }

  /* ============================================================
   * PAGE 1: COMMS TRIAGE
   * ============================================================ */
  function platformBadge(plat) {
    const p = (plat || "x").toUpperCase();
    const cls = p === "X" ? "pill-brass" : p === "GITHUB" ? "pill-sage" : "pill-amber";
    return `<span class="pill ${cls}">${esc(p)}</span>`;
  }

  function statusBadge(st) {
    if (st === "PENDING") return `<span class="pill pill-amber">WAITING_OP</span>`;
    if (st === "STAGED") return `<span class="pill pill-sage">STAGED DRY-RUN</span>`;
    if (st === "HELD") return `<span class="pill">HELD</span>`;
    return `<span class="pill pill-offline">DISMISSED</span>`;
  }

  function renderPreflightRows(pf) {
    if (!pf || !pf.checks) return "";
    return pf.checks
      .map((c) => {
        const cls = c.status === "FAIL" ? "pf-fail" : c.status === "WARN" ? "pf-warn" : "";
        return `<div class="pf-row ${cls}">
          <span class="mono pf-status-${esc(c.status)}">${esc(c.status)}</span>
          <span class="mono pf-name">${esc(c.label)}</span>
          <span class="pf-detail">${esc(c.detail)}</span>
        </div>`;
      })
      .join("");
  }

  const PF_SHORT_LABELS = {
    no_typographic_dashes: "Dashes",
    router_naming: "Diffuser",
    agent_identity_guard: "Identity",
    x_media_rule: "16:9",
    bug_art_guard: "Bug Art",
    char_limit: "Length",
    secret_and_ip_guard: "Secrets",
    voice_guard: "Voice",
    ["gav" + "in_voice_guard"]: "Voice",
    ai_slop_sweep: "AI-Slop",
    claims_receipts: "Receipts",
    claims_receipt_sweep: "Receipts",
    x_article_cover: "5:2 Cover",
    x_article_heading: "H1 Mobile",
    link_drop_cap: "Links",
    duplicate_guard: "Dup Check",
    laya_verdict: "LAYA",
  };

  function renderPreflightLights(pf) {
    const checks = (pf && pf.checks) || [];
    if (!checks.length) {
      return `<span class="pf-not-run mono">Preflight not run yet</span>`;
    }
    return checks
      .map((c) => {
        const cls = c.status === "FAIL" ? "is-fail" : c.status === "WARN" ? "is-warn" : "";
        const lbl = PF_SHORT_LABELS[c.id] || c.label || c.id;
        return `<div class="hud-light ${cls}" title="${esc(c.detail || "")}"><span class="hud-light-led"></span><span>${esc(lbl)}</span></div>`;
      })
      .join("");
  }

  function renderCommsQueue() {
    $("cnt-pending").textContent = String(state.commsCounts.PENDING || 0);
    $("cnt-staged").textContent = String(state.commsCounts.STAGED || 0);
    $("cnt-held").textContent = String(state.commsCounts.HELD || 0);
    $("cnt-all").textContent = String(state.commsCounts.ALL || 0);
    const hasSamples = state.commsItems.some((i) => i.is_sample);
    const csBtn = $("btn-clear-samples");
    if (csBtn) csBtn.classList.toggle("hidden", !hasSamples);

    const list = $("comms-queue-list");
    if (!state.commsItems.length) {
      list.innerHTML = state.commsFilter === "PENDING"
        ? emptyState("Nothing waiting for approval.", "New Cavalier drafts land here for review.", "Open Social Inbox", () => {
            state.socialTab = "inbox";
            switchPage("social");
          })
        : emptyState(state.commsFilter === "ALL" ? "No Comms items yet." : `No ${state.commsFilter.toLowerCase()} items.`);
      return;
    }

    list.innerHTML = state.commsItems
      .map((item) => {
        const selected = item.id === state.selectedCommsId ? "is-selected" : "";
        const pf = item.preflight || {};
        const pfDot = pf.passed
          ? `<span class="dot-indicator dot-pass">Pass</span>`
          : `<span class="dot-indicator dot-fail">${pf.fail_count || 1} Checks</span>`;
        const platLabel = item.platform === "x" ? "X" : item.platform === "github" ? "GitHub" : "YouTube";
        const footMeta = item.is_sample ? `${item.id} · Onboarding Sample` : `${item.id} · Live`;
        const stMeta = item.status === "STAGED"
          ? `<span class="dot-indicator dot-pass">Staged</span>`
          : item.status === "HELD"
          ? `<span class="dot-indicator dot-warn">Held</span>`
          : item.status === "DISMISSED"
          ? `<span class="muted">Dismissed</span>`
          : `<span class="dot-indicator dot-champagne">Awaiting Review</span>`;
        return `<div class="queue-item ${selected}" data-id="${esc(item.id)}">
          <div class="queue-item-top">
            <div class="queue-item-author-row">
              <span class="queue-item-author">${esc(item.author_handle)}</span>
              <span class="queue-item-plat">${esc(platLabel)} · ${esc(item.source_ref)}</span>
            </div>
            ${pfDot}
          </div>
          <div class="queue-item-excerpt">${esc(item.source_body)}</div>
          <div class="queue-item-foot mono">
            <span>${esc(footMeta)}</span>
            ${stMeta}
          </div>
        </div>`;
      })
      .join("");

    list.querySelectorAll(".queue-item").forEach((row) => {
      row.addEventListener("click", () => {
        state.selectedCommsId = row.dataset.id;
        $("comms-split").classList.add("mobile-inspecting");
        renderCommsQueue();
        renderCommsInspector();
      });
    });
  }

  function renderCommsInspector() {
    const item = state.commsItems.find((i) => i.id === state.selectedCommsId);
    const body = $("comms-inspector-body");
    const bezel = $("comms-action-bezel");
    const stBox = $("comms-stage-status");

    if (!item) {
      $("comms-insp-title").textContent = "Select a signal";
      $("comms-insp-meta").textContent = "";
      if (stBox) stBox.innerHTML = "";
      body.innerHTML = emptyState("No signal selected.", "Pick an item on the left to review and approve Cavalier drafts.");
      bezel.querySelectorAll("button").forEach((b) => (b.disabled = true));
      return;
    }

    const platName = item.platform === "x" ? "X" : item.platform === "github" ? "GitHub" : "YouTube";
    $("comms-insp-title").textContent = item.author_handle;
    $("comms-insp-meta").textContent = `${platName} · ${item.source_ref} · ${item.id}`;

    const attStr = (item.attachments || []).map((a) => a.name).join(", ");
    const pf = item.preflight || { passed: false, severity: "FAIL", char_count: 0, char_limit: 280, checks: [] };
    if (stBox) {
      stBox.innerHTML = pf.passed
        ? `<span class="dot-indicator dot-pass">Preflight Pass</span>`
        : `<span class="dot-indicator dot-fail">${pf.fail_count || 1} Brand Checks</span>`;
    }

    const provCount = (item.provenance || []).length;
    const provHtml = provCount
      ? item.provenance
          .map((p) => `<div class="prov-row"><span class="prov-cite mono">${esc(p.citation)}</span><span class="prov-text">${esc(p.summary)}</span></div>`)
          .join("")
      : `<div class="prov-text muted">No matching Thaladex records.</div>`;

    const receiptHtml = item.approval_receipt
      ? `<div class="inline-telemetry mono">Staged Dry-Run · ${esc(item.approval_receipt.receipt_id)} · ${esc(item.approval_receipt.cartridge_id)}</div>`
      : "";

    body.innerHTML = `
      <div class="signal-card">
        <div class="signal-card-text">${esc(item.source_body)}</div>
        <div class="signal-card-meta mono">
          <span>${item.is_sample ? "Onboarding Sample" : "Live Signal"}</span>
          <span>${esc(item.status)}</span>
        </div>
      </div>

      ${receiptHtml}

      <div class="annunciator-lights" id="insp-pf-lights">${renderPreflightLights(pf)}</div>

      <div class="field-group">
        <div class="field-label-row">
          <label class="field-label" for="insp-draft-text">Cavalier Reply Draft</label>
          <span class="mono muted" id="insp-char-count">${pf.char_count} / ${pf.char_limit}</span>
        </div>
        <textarea id="insp-draft-text" class="mfd-textarea mfd-textarea-hero" rows="4">${esc(item.draft_text || "")}</textarea>
      </div>

      <details class="hud-drawer">
        <summary class="hud-drawer-sum mono">
          <span>Thaladex Recall (${provCount} citations)</span>
          <span>Inspect <span class="chev chev-down" aria-hidden="true"></span></span>
        </summary>
        <div class="hud-drawer-body">${provHtml}</div>
      </details>

      <details class="hud-drawer">
        <summary class="hud-drawer-sum mono">
          <span>Media, Policy &amp; Preflight Log</span>
          <span>${attStr ? esc(attStr) : "None"} <span class="chev chev-down" aria-hidden="true"></span></span>
        </summary>
        <div class="hud-drawer-body">
          <div class="form-row-2">
            <input type="text" id="insp-attachments" class="mfd-input mono" value="${esc(attStr)}" placeholder="e.g. charts/diffuser-16x9.png">
            <select id="insp-context" class="mfd-select">
              <option value="general" ${item.context_type === "general" ? "selected" : ""}>General</option>
              <option value="win" ${item.context_type === "win" ? "selected" : ""}>Win / Launch</option>
              <option value="bug" ${item.context_type === "bug" ? "selected" : ""}>Bug / Gag</option>
            </select>
          </div>
          <div id="insp-pf-list" class="preflight-grid">${renderPreflightRows(pf)}</div>
        </div>
      </details>
    `;

    const halted = Boolean(state.status && state.status.halted);
    $("act-approve").disabled = halted;
    $("act-edit").disabled = false;
    $("act-hold").disabled = false;
    $("act-hold").textContent = item.status === "HELD" ? "Resume" : "Hold";
    $("act-dismiss").disabled = false;

    const draftEl = $("insp-draft-text");
    const attEl = $("insp-attachments");
    const ctxEl = $("insp-context");
    let pfTimer = null;
    const liveCheck = () => {
      clearTimeout(pfTimer);
      pfTimer = setTimeout(async () => {
        const atts = (attEl.value || "").split(",").map((s) => s.trim()).filter(Boolean).map((name) => ({ name, aspect: "16:9" }));
        const { ok, data } = await api("/api/preflight", {
          method: "POST",
          body: { text: draftEl.value, platform: item.platform, attachments: atts, context_type: ctxEl.value },
        });
        if (!ok) return;
        const cEl = $("insp-char-count");
        if (cEl) cEl.textContent = `${data.char_count} / ${data.char_limit}`;
        const lEl = $("insp-pf-lights");
        if (lEl) lEl.innerHTML = renderPreflightLights(data);
        const pEl = $("insp-pf-list");
        if (pEl) pEl.innerHTML = renderPreflightRows(data);
        if (stBox) {
          stBox.innerHTML = data.passed
            ? `<span class="dot-indicator dot-pass">Preflight Pass</span>`
            : `<span class="dot-indicator dot-fail">${data.fail_count || 1} Brand Checks</span>`;
        }
      }, 220);
    };
    draftEl.addEventListener("input", liveCheck);
    attEl.addEventListener("input", liveCheck);
    ctxEl.addEventListener("change", liveCheck);
  }

  async function loadComms() {
    const { ok, data } = await api(`/api/comms?status=${encodeURIComponent(state.commsFilter)}`);
    if (!ok) return;
    state.commsItems = data.items || [];
    state.commsCounts = data.counts || state.commsCounts;
    if (state.commsFilter === "PENDING") telemetryStore.publish("commsPending", state.commsItems);
    if (!state.commsItems.some((i) => i.id === state.selectedCommsId)) {
      state.selectedCommsId = state.commsItems.length ? state.commsItems[0].id : null;
    }
    renderCommsQueue();
    renderCommsInspector();
  }

  async function handleCommsAction(action) {
    const item = state.commsItems.find((i) => i.id === state.selectedCommsId);
    if (!item) return;

    const draftVal = $("insp-draft-input") ? $("insp-draft-input").value : item.draft_text;
    const attVal = $("insp-att-input") ? $("insp-att-input").value : "";
    const ctxVal = $("insp-ctx-select") ? $("insp-ctx-select").value : item.context_type;

    if (action === "edit") {
      const { ok, data } = await api(`/api/comms/${encodeURIComponent(item.id)}/edit`, {
        method: "POST",
        body: { draft_text: draftVal, attachments: attVal, context_type: ctxVal },
      });
      if (ok) {
        showToast(`DRAFT SAVED FOR ${item.id}`);
        await loadComms();
        if ($("insp-draft-input")) $("insp-draft-input").focus();
      } else {
        showToast(data.message || "Failed to save draft", true);
      }
      return;
    }

    if (action === "approve") {
      const { ok, data } = await api(`/api/comms/${encodeURIComponent(item.id)}/approve`, {
        method: "POST",
        body: { draft_text: draftVal, attachments: attVal, context_type: ctxVal },
      });
      if (ok) {
        showToast(`STAGED DRY-RUN RECEIPT ${data.receipt.receipt_id} (NO AUTO-POST)`);
        await Promise.all([loadComms(), refreshStatus(true)]);
      } else {
        showToast(data.message || "Approval blocked", true);
      }
      return;
    }

    if (action === "hold") {
      const target = item.status === "HELD" ? "reopen" : "hold";
      const { ok } = await api(`/api/comms/${encodeURIComponent(item.id)}/${target}`, { method: "POST", body: {} });
      if (ok) {
        showToast(target === "reopen" ? `${item.id} RETURNED TO PENDING` : `${item.id} PLACED ON HOLD`);
        await Promise.all([loadComms(), refreshStatus(true)]);
      }
      return;
    }

    if (action === "dismiss") {
      const { ok } = await api(`/api/comms/${encodeURIComponent(item.id)}/dismiss`, { method: "POST", body: {} });
      if (ok) {
        showToast(`${item.id} DISMISSED`);
        await Promise.all([loadComms(), refreshStatus(true)]);
      }
    }
  }

  /* ============================================================
   * PAGE 3: RUNS (DISPATCH COMPOSER & STAGED QUEUE)
   * ============================================================ */
  function collectDispatchAttachments() {
    const raw = $("disp-attachments").value.trim();
    const aspect = $("disp-aspect").value || "16:9";
    if (!raw) return [];
    return raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .map((name) => ({ name, aspect }));
  }

  async function runDispatchPreflight() {
    const text = $("disp-body").value;
    const platform = $("disp-platform").value;
    const context_type = $("disp-context").value;
    const attachments = collectDispatchAttachments();
    const { ok, data } = await api("/api/preflight", {
      method: "POST",
      body: { text, platform, attachments, context_type },
    });
    if (!ok) return;
    $("disp-char-readout").textContent = `${data.char_count} / ${data.char_limit}`;
    const b = $("disp-preflight-badge");
    b.textContent = data.severity;
    b.className = "pill " + (data.severity === "PASS" ? "pill-sage" : data.severity === "WARN" ? "pill-amber" : "pill-crimson");
    const dLights = $("disp-preflight-lights");
    if (dLights) dLights.innerHTML = renderPreflightLights(data);
    $("disp-preflight-list").innerHTML = renderPreflightRows(data);
  }

  async function draftWithCavalier() {
    const prompt = $("disp-ai-prompt").value.trim();
    if (!prompt) {
      showToast("ENTER A BRIEF FOR CAVALIER (8B) FIRST", true);
      $("disp-ai-prompt").focus();
      return;
    }
    const btn = $("btn-ai-draft");
    btn.disabled = true;
    btn.textContent = "DRAFTING (8B)...";
    const meta = $("disp-ai-meta");
    meta.textContent = "ROUTING TO DIFFUSER GATEWAY (diffuser/qwen3-8b)...";
    meta.classList.remove("hidden");

    try {
      const { ok, data } = await api("/api/dispatch/draft", {
        method: "POST",
        body: {
          prompt,
          platform: $("disp-platform").value,
          context_type: $("disp-context").value,
          attachments: collectDispatchAttachments(),
        },
      });
      if (!ok) {
        meta.textContent = `DRAFT ERROR (${data.backend || "gateway"}): ${data.message || "Unavailable"}`;
        showToast(data.message || "Draft request failed", true);
        return;
      }
      $("disp-body").value = data.draft || "";
      meta.textContent = `BACKEND: ${data.backend} | MODEL: ${data.model} | LATENCY: ${data.latency_ms}ms | PREFLIGHT: ${data.preflight ? data.preflight.severity : "?"}`;
      await runDispatchPreflight();
      showToast(`DRAFT READY (${data.latency_ms}ms)`);
    } finally {
      btn.disabled = false;
      btn.textContent = "DRAFT WITH CAVALIER (8B)";
    }
  }

  async function stageDispatch() {
    const { ok, data } = await api("/api/dispatch", {
      method: "POST",
      body: {
        platform: $("disp-platform").value,
        context_type: $("disp-context").value,
        target_ref: $("disp-target").value.trim() || "Outbound",
        body: $("disp-body").value,
        attachments: collectDispatchAttachments(),
        schedule_mode: "STAGE_DRY_RUN",
      },
    });
    if (!ok) {
      showToast(data.message || "Unable to stage dispatch", true);
      return;
    }
    showToast(`STAGED DRY-RUN RECEIPT ${data.item.receipt_id}`);
    $("disp-body").value = "";
    $("disp-attachments").value = "";
    await Promise.all([loadDispatches(), runDispatchPreflight()]);
  }

  async function loadDispatches() {
    const { ok, data } = await api("/api/dispatch");
    if (!ok) return;
    state.dispatchItems = data.items || [];
    const activeCount = state.dispatchItems.filter((i) => i.status !== "CANCELLED").length;
    $("dispatch-count-meta").textContent = `${activeCount} STAGED / ${state.dispatchItems.length} TOTAL`;
    [$("badge-dispatch"), ...document.querySelectorAll(".fam-dispatch-mirror")].forEach((b) => {
      if (!b) return;
      b.textContent = String(activeCount);
      b.classList.toggle("hidden", activeCount === 0);
    });

    const list = $("dispatch-queue-list");
    if (!state.dispatchItems.length) {
      list.innerHTML = emptyState("No staged dispatch receipts yet.", "Approve a Comms item or stage one from the composer.");
      return;
    }
    list.innerHTML = state.dispatchItems
      .map((d) => {
        const stCls = d.status === "CANCELLED" ? "pill-offline" : "pill-sage";
        return `<div class="dispatch-row">
          <div class="dispatch-row-head">
            <div class="queue-item-badges">
              <span class="mono muted" style="font-size:10.5px">${esc(d.id)}</span>
              ${platformBadge(d.platform)}
              <span class="pill ${stCls}">${esc(d.status)}</span>
              <span class="pill pill-amber">${esc(d.receipt_id)}</span>
            </div>
            ${d.status !== "CANCELLED" ? `<button type="button" class="hw-btn hw-btn-sm mono" data-cancel-dispatch="${esc(d.id)}">CANCEL</button>` : ""}
          </div>
          <div class="mono muted" style="font-size:10.5px;margin-bottom:5px">${esc(d.target_ref)} | CARTRIDGE: ${esc(d.cartridge_id)}</div>
          <div class="dispatch-row-body">${esc(d.body)}</div>
          <div class="dispatch-row-foot mono">
            <span>ATTACHMENTS: ${(d.attachments || []).length}</span>
            <span>${esc(d.created_at)}</span>
          </div>
        </div>`;
      })
      .join("");

    list.querySelectorAll("[data-cancel-dispatch]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-cancel-dispatch");
        const { ok: cok } = await api(`/api/dispatch/${encodeURIComponent(id)}/cancel`, { method: "POST", body: {} });
        if (cok) {
          showToast(`DISPATCH ${id} CANCELLED`);
          loadDispatches();
        }
      });
    });
  }

  /* createChatView: see /js/chat-view.js */
  const {
    syncChatStarters, syncReasoningBar, loadChat, askBtnHtml, nowStamp, openChatWithContext,
    executeChatTurn, renderChatWaitRow, askCavalier, CHAT_STARTERS, submitChatPrompt,
    renderChatTelemetry, onChatLiveFrame, clip, plainDraftText, updateChatContextBanner,
    handleAskClick, bindChatLogActions, bindChatEvents, fmtClock,
  } = createChatView({
    state, esc, $, api, showToast, switchPage, copyText, emptyState, telemetryStore,
    flashPresenceStep, applyPresence, dockWide, setStudioDocked, dockSelectThread,
    prefersReducedMotion,
    late: () => ({
      openApplyDiff, ALL_BAYS, fleetAskContext, fleetDisplayName, fleetCardLabel, fleetNum,
      fleetNpu, memNode,
    }),
  });
  /* createMemoryView: see /js/memory-view.js */
  const {
    stopMemoryMap, applyMemoryView, loadMemory, loadNodMemory, memNode, recallMemory,
    bindMemoryEvents,
  } = createMemoryView({
    state, $, emptyState, esc, askBtnHtml, api, showToast, memMap, MEM_VIEW_KEY, spatialIsMobile,
    prefersReducedMotion, spatial, MEM_REASONS, setSpatialMode, switchPage,
  });
  /* createFleetView: see /js/fleet-view.js */
  const {
    fleetNum, fleetCards, stopFleetMap, applyFleetView, loadSystem, openN8nTab, loadFleetVitals, loadFleetPower,
    renderSystem, publishFleetTopo, renderFleetJobs, renderFleetInspector, renderFleetVitalsRibbon,
    renderRailHeartbeat, renderFleetBars, fleetAskContext, fleetDisplayName, fleetCardLabel,
    fleetNpu, setFleetView, fleetPoolSummary, copyFleetSnapshot, selectFleetNode,
  } = createFleetView({
    state, telemetryStore, JOB_ACTIVE_STATES, esc, spark, sparkKeyGpu, askBtnHtml, $, fleetMap,
    emptyState, renderChatGptOAuthHtml, api, showToast, refreshStatus, copyText,
    bindChatGptOAuthEvents, FLEET_VIEW_KEY, spatialIsMobile, prefersReducedMotion, spatial,
    FLEET_REASONS, setSpatialMode, FLEET_STALE_MS, FLEET_RECENT_JOB_MS, FLEET_THERMAL_C,
    FLEET_THERMAL_VRAM, FLEET_BUSY_UTIL, FLEET_HIGH_VRAM, FLEET_VITALS_STALE_MS, sparkStore,
    relAge, nowStamp,
  });
  /* ============================================================
   * BOOT & EVENT WIRING
   * ============================================================ */

  /* ============================================================
   * v4 NATIVE NOD CONTROLLERS (APPROVALS, SCHEDULES, APPS, VAULT, TRUST)
   * ============================================================ */
  async function loadNodVerifications() {
    const { ok, data } = await api("/api/nod/state");
    if (!ok || !data) return;
    telemetryStore.publish("nodState", data);
    const bar = $("nod-verifications-bar");
    if (!bar) return;
    const reqs = data.verificationRequests || [];
    if (!reqs.length) {
      bar.classList.add("hidden");
      bar.innerHTML = "";
      return;
    }
    bar.classList.remove("hidden");
    bar.innerHTML = reqs
      .map((r) => `<div class="nod-verify-row">
        <div>
          <span class="dot-indicator dot-champagne">Nod Approval Request</span>
          <div style="font-size:13px;margin-top:2px">${esc(r.summary || r.title || r.id)}</div>
        </div>
        <div style="display:flex;gap:8px">
          <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-nod-approve="${esc(r.id)}">Approve</button>
          <button type="button" class="hw-btn hw-btn-sm" data-nod-dismiss="${esc(r.id)}">Dismiss</button>
        </div>
      </div>`)
      .join("");
    bar.querySelectorAll("[data-nod-approve]").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = b.getAttribute("data-nod-approve");
        const { ok: aok } = await api(`/api/nod/interactions/${encodeURIComponent(id)}/select`, { method: "POST", body: { choice: "approve" } });
        showToast(aok ? "Nod approval sent" : "Approval failed", !aok);
        loadNodVerifications();
      });
    });
    bar.querySelectorAll("[data-nod-dismiss]").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = b.getAttribute("data-nod-dismiss");
        const { ok: dok } = await api(`/api/nod/interactions/${encodeURIComponent(id)}/dismiss`, { method: "POST", body: {} });
        showToast(dok ? "Nod request dismissed" : "Dismiss failed", !dok);
        loadNodVerifications();
      });
    });
  }

  async function loadNodRuns() {
    const { ok, data } = await api("/api/nod/runs");
    if (!ok || !data) return;
    const scheds = data.schedules || [];
    const runs = data.runs || [];
    const tasks = data.tasks || [];
    state.nodRuns = { scheds, runs, tasks };
    const cs = $("cnt-schedules");
    if (cs) cs.textContent = String(scheds.length);
    const ct = $("cnt-tasks");
    if (ct) ct.textContent = String(tasks.filter((t) => t.status === "running" || t.status === "queued").length);

    const sEl = $("nod-schedules-list");
    if (sEl) {
      sEl.innerHTML = scheds.length
        ? scheds
            .map((s) => `<div class="mem-tile">
              <div class="mem-tile-head">
                <span class="mem-tile-title">${esc(s.title)}</span>
                <span class="dot-indicator ${s.enabled ? "dot-pass" : "dot-warn"}">${s.enabled ? "Active" : "Paused"}</span>
              </div>
              <div class="mono muted" style="font-size:11px">${esc(s.cron || s.runAt || "")} · ${esc(s.timeZone || "UTC")}</div>
              <div class="mem-fact-text">${esc(s.prompt)}</div>
              <div class="tile-actions">
                <button type="button" class="hw-btn hw-btn-sm hw-btn-champagne" data-run-sched="${esc(s.id)}">Run Now</button>
                <button type="button" class="hw-btn hw-btn-sm" data-toggle-sched="${esc(s.id)}" data-enabled="${s.enabled ? "1" : "0"}">${s.enabled ? "Pause" : "Resume"}</button>
                <button type="button" class="hw-btn hw-btn-sm" data-del-sched="${esc(s.id)}">Delete</button>
                ${askBtnHtml("sched", s.id, s.title)}
              </div>
            </div>`)
            .join("")
        : emptyState("No Nod schedules yet.", "Recurring checks and drafts run on the NUC once created.", "New schedule", () => {
            const t = $("sched-title");
            if (t) { t.scrollIntoView({ block: "center", behavior: "smooth" }); t.focus(); }
          });

      sEl.querySelectorAll("[data-run-sched]").forEach((b) => {
        b.addEventListener("click", async () => {
          const id = b.getAttribute("data-run-sched");
          const { ok: rok } = await api(`/api/nod/schedules/${encodeURIComponent(id)}/run`, { method: "POST", body: {} });
          showToast(rok ? "Schedule triggered" : "Failed to trigger schedule", !rok);
          loadNodRuns();
        });
      });
      sEl.querySelectorAll("[data-toggle-sched]").forEach((b) => {
        b.addEventListener("click", async () => {
          const id = b.getAttribute("data-toggle-sched");
          const en = b.getAttribute("data-enabled") === "1";
          const { ok: tok } = await api(`/api/nod/schedules/${encodeURIComponent(id)}`, { method: "PATCH", body: { enabled: !en } });
          showToast(tok ? (en ? "Schedule paused" : "Schedule resumed") : "Update failed", !tok);
          loadNodRuns();
        });
      });
      sEl.querySelectorAll("[data-del-sched]").forEach((b) => {
        b.addEventListener("click", async () => {
          const id = b.getAttribute("data-del-sched");
          const { ok: dok } = await api(`/api/nod/schedules/${encodeURIComponent(id)}`, { method: "DELETE" });
          showToast(dok ? "Schedule deleted" : "Delete failed", !dok);
          loadNodRuns();
        });
      });
    }

    const rEl = $("nod-runs-list");
    if (rEl) {
      rEl.innerHTML = runs.length
        ? runs.slice(0, 8).map((r) => `<div class="mem-tile">
            <div class="mem-tile-head">
              <span class="mono" style="font-size:12px">${esc(r.title || r.scheduleTitle || r.id)}</span>
              <span class="pill pill-brass mono">${esc(r.status || "done")}</span>
            </div>
            <div class="mono muted" style="font-size:11px">${esc(r.createdAt || r.startedAt || "")}</div>
          </div>`).join("")
        : emptyState("No schedule runs recorded yet.");
    }

    const tEl = $("nod-tasks-list");
    if (tEl) {
      tEl.innerHTML = tasks.length
        ? tasks.map((t) => `<div class="mem-tile">
            <div class="mem-tile-head">
              <span class="mem-tile-title">${esc(t.title || t.id)}</span>
              <span class="pill pill-brass mono">${esc(t.status || "active")}</span>
            </div>
            <div class="mem-fact-text">${esc(t.summary || t.prompt || "")}</div>
            <div class="tile-actions">${t.status === "running" ? `<button type="button" class="hw-btn hw-btn-sm" data-stop-task="${esc(t.id)}">Stop</button>` : ""}${askBtnHtml("task", t.id, t.title || t.id)}</div>
          </div>`).join("")
        : emptyState("Nod is not running any background tasks.");
      tEl.querySelectorAll("[data-stop-task]").forEach((b) => {
        b.addEventListener("click", async () => {
          const id = b.getAttribute("data-stop-task");
          const { ok: sok } = await api(`/api/nod/tasks/${encodeURIComponent(id)}/stop`, { method: "POST", body: {} });
          showToast(sok ? "Task stopped" : "Stop failed", !sok);
          loadNodRuns();
        });
      });
    }
  }

  async function loadNodWorkspace() {
    const { ok, data } = await api("/api/nod/workspace");
    if (!ok || !data) return;

    // 1. MCP Servers
    const mcpEl = $("nod-mcp-list");
    const mcps = data.mcp_servers || [];
    if (mcpEl) {
      mcpEl.innerHTML = mcps.length
        ? mcps.map((m) => `<div class="link-tile">
            <div class="link-tile-head mono"><span>MCP SERVER</span><span class="dot-indicator dot-champagne">Registered</span></div>
            <div class="link-tile-val" style="font-size:17px">${esc(m.name)}</div>
            <div class="link-tile-sub mono">${esc(m.url)}</div>
          </div>`).join("")
        : emptyState("No MCP servers registered in Nod.", "", "Register one", () => {
            const n = $("mcp-name");
            if (n) { n.scrollIntoView({ block: "center", behavior: "smooth" }); n.focus(); }
          });
    }

    // 2. Messaging Channels
    const chEl = $("nod-channels-list");
    const chs = (data.channels && data.channels.channels) || [];
    if (chEl) {
      chEl.innerHTML = chs.length
        ? chs.map((c) => `<span class="cloud-lane-chip mono">
            <span class="dot-indicator ${c.status === "connected" ? "dot-pass" : "dot-warn"}">${esc(c.provider)}</span>
            <span class="muted">${esc(c.status)}</span>
          </span>`).join("")
        : emptyState("No messaging channels reported by Nod.");
    }

    // 3. App Catalog
    const appEl = $("nod-apps-grid");
    const apps = data.apps || [];
    if (appEl) {
      appEl.innerHTML = apps.length ? "" : emptyState("No apps reported by Nod.");
      appEl.innerHTML += apps.map((a) => `<div class="mem-tile">
        <div class="mem-tile-head">
          <span class="mem-tile-title">${esc(a.name || a.slug)}</span>
          <span class="dot-indicator ${a.status === "connected" ? "dot-pass" : "dot-warn"}">${esc(a.status || "disconnected")}</span>
        </div>
        <div class="mem-fact-text">${esc(a.description || "")}</div>
        <div class="tile-actions">
          <button type="button" class="hw-btn hw-btn-sm ${a.status === "connected" ? "" : "hw-btn-champagne"}" data-connect-app="${esc(a.slug)}">${a.status === "connected" ? "Reconnect" : "Connect"}</button>
        </div>
      </div>`).join("");
      appEl.querySelectorAll("[data-connect-app]").forEach((b) => {
        b.addEventListener("click", async () => {
          const slug = b.getAttribute("data-connect-app");
          b.disabled = true;
          const { ok: cok, data: cdata } = await api(`/api/nod/apps/${encodeURIComponent(slug)}/connect`, { method: "POST", body: {} });
          b.disabled = false;
          if (cok && cdata && cdata.url) {
            window.open(cdata.url, "_blank", "noopener");
            showToast(`Opened OAuth connect flow for ${slug}`);
          } else {
            showToast((cdata && (cdata.message || cdata.error)) || `OAuth provider not configured for ${slug} yet`, !cok);
          }
        });
      });
    }

    // 4. Vault
    const vList = data.vault || [];
    const cv = $("cnt-vault");
    if (cv) cv.textContent = String(vList.length);
    const vEl = $("nod-vault-list");
    if (vEl) {
      vEl.innerHTML = vList.length
        ? vList.map((v) => `<div class="mem-tile">
            <div class="mem-tile-head">
              <span class="mem-tile-title">${esc(v.label || v.origin)}</span>
              <span class="pill pill-brass mono">encrypted</span>
            </div>
            <div class="mono muted" style="font-size:11px">${esc(v.origin || "")} · ${esc(v.username || "")}</div>
            <div class="tile-actions">
              <button type="button" class="hw-btn hw-btn-sm" data-del-vault="${esc(v.id)}">Remove</button>
            </div>
          </div>`).join("")
        : emptyState("Vault is empty.", "Store a login above so Nod can authenticate without exposing secrets to the model.");
      vEl.querySelectorAll("[data-del-vault]").forEach((b) => {
        b.addEventListener("click", async () => {
          const id = b.getAttribute("data-del-vault");
          const { ok: dok } = await api(`/api/nod/vault/${encodeURIComponent(id)}`, { method: "DELETE" });
          showToast(dok ? "Vault entry removed" : "Remove failed", !dok);
          loadNodWorkspace();
        });
      });
    }

    // 5. Trust & Preferences
    const tr = data.trust || {};
    const pr = data.preferences || {};
    const tDials = $("nod-trust-dials");
    if (tDials) {
      tDials.innerHTML = `
        <div class="link-tile">
          <div class="link-tile-head mono"><span>WEEK ACTIONS</span><span class="dot-indicator dot-pass">LIVE</span></div>
          <div class="link-tile-val mono">${Number((tr.week && tr.week.actions) || 0)}</div>
          <div class="link-tile-sub mono">${Number((tr.week && tr.week.things) || 0)} tasks handled</div>
        </div>
        <div class="link-tile">
          <div class="link-tile-head mono"><span>MONTH SPEND</span><span class="dot-indicator dot-champagne">LOCAL</span></div>
          <div class="link-tile-val mono">$${Number((tr.month && tr.month.spentUsd) || 0).toFixed(2)}</div>
          <div class="link-tile-sub mono">Diffuser local inference</div>
        </div>
        <div class="link-tile">
          <div class="link-tile-head mono"><span>PROACTIVE</span><span class="dot-indicator ${pr.proactivePaused ? "dot-warn" : "dot-pass"}">${pr.proactivePaused ? "PAUSED" : "ARMED"}</span></div>
          <div class="link-tile-val mono">${pr.proactivePaused ? "Paused" : "Active"}</div>
          <div class="link-tile-sub mono">Quiet ${esc(pr.quietStart || "22:00")} to ${esc(pr.quietEnd || "08:00")}</div>
        </div>
      `;
    }
    if ($("pref-proactive-paused")) $("pref-proactive-paused").checked = Boolean(pr.proactivePaused);
    if ($("pref-quiet-hours")) $("pref-quiet-hours").checked = Boolean(pr.quietHoursEnabled);
    if ($("pref-quiet-start")) $("pref-quiet-start").value = pr.quietStart || "22:00";
    if ($("pref-quiet-end")) $("pref-quiet-end").value = pr.quietEnd || "08:00";
    if ($("pref-rules")) $("pref-rules").value = pr.rules || "";
  }

  /* v29 REQ-18: Apps Command Deck (GitHub repos + n8n safe trigger) lives in js/apps-deck.js. */
  const {
    appsDeck, bindAppsDeckEvents, loadAppsDeck, loadGithubDeck, loadN8nDeck, renderGithubDeck,
    renderN8nDeck, openAppsTab,
  } = createAppsDeck({
    state, $, esc, api, relAge, showToast, subscribe, openChatWithContext, openN8nTab, copyText,
    // v38: Core Fabric Strip click-to-jump (resolved at click time, after every bay is wired).
    jumpToBay: (bay) => {
      if (bay === "timeline") { openTimelineDrawer(); return; }
      switchPage(bay === "fleet" ? "system" : bay === "memory" ? "memory" : "chat");
    },
  });

  /* v70 R6-A/R6-B: race-safe receipt artifact viewer + read-only Operations & Attention feed. */
  const artifactViewer = installArtifactViewer({ showToast });
  initOpsAttention({ api, switchPage, isAuthed: () => Boolean(state.authenticated) });
  const queueAuditModal = createQueueAuditModal({
    api,
    onOpenDraft: (d) => {
      if (!d || !d.id) return;
      const item = (state.socialItems || []).find((x) => String(x.id) === String(d.id));
      const kind = String((item && item.kind) || d.kind || "studio").toLowerCase();
      const stName = String((item && item.status) || d.status || "").toUpperCase();
      if (stName === "QUEUED") state.socialTab = "queue";
      else if (kind === "studio" || kind === "new_post") {
        state.socialTab = "studio";
        if (item) {
          const meta = parseThreadMeta(item);
          if (meta && meta.key) state.studioSelectedThread = meta.key;
        }
      } else if (kind === "scout") state.socialTab = "scout";
      else state.socialTab = "inbox";
      state.socialSelectedId = String(d.id);
      switchPage("social");
      if (socialHub && socialHub.setPlatform) socialHub.setPlatform("x");
      renderSocial();
    },
  });
  let lastStudioGroups = [];
  let lastStudioItems = [];
  const studioHygiene = createStudioHygieneController({
    api,
    queueAuditModal,
    onBatchUpdate: () => {
      if (state.socialTab !== "studio") return;
      const bar = $("studio-filter-bar");
      if (bar && lastStudioGroups.length) {
        const curQ = String(state.studioQuery || "").trim().toLowerCase();
        STUDIO_FILTER_CHIPS.forEach((ch) => {
          const b = bar.querySelector(`[data-studio-filter="${ch.id}"]`);
          if (!b) return;
          const cnt = lastStudioGroups.filter((g) => studioGroupMatchesFilter(g, ch.id) && studioGroupMatchesQuery(g, curQ)).length;
          b.textContent = `${ch.label} (${cnt})`;
        });
      }
      if (state.studioFilter === "flagged" && !state.socialDirty && lastStudioItems.length) {
        renderStudioDesk(lastStudioItems);
      }
    },
  });
  if ($("btn-studio-queue-audit")) {
    $("btn-studio-queue-audit").addEventListener("click", () => queueAuditModal.open("all"));
  }

  /* v29 REQ-18: Morning Daily Debrief lives in js/debrief.js. */
  const {
    debrief, bindDebriefEvents, initDebrief, showDailyDebrief, dismissDailyDebrief, renderDebrief,
    projectMorningBrief,
  } = createDebrief({
    state, $, api, showToast, subscribe, telemetryStore, switchPage, executeChatTurn,
    renderChatWaitRow, getHud: () => hudDirector,
  });

  async function bootAuthenticatedMFD() {
    await Promise.all([refreshStatus(true), loadComms(), loadDispatches()]);
    clearInterval(state.pollTimer);
    state.pollTimer = setInterval(() => {
      // Fallback only: skip redundant polls while the live stream is healthy.
      if (state.authenticated && !liveHealthy()) refreshStatus(false);
    }, 8000);
    // v33 REQ-22: the rail heartbeat + Deck Overview read NUC vitals on every bay. Fleet already
    // polls them every 15s, so this light read-only poll only runs while another bay is active.
    clearInterval(state.vitalsTimer);
    state.vitalsTimer = setInterval(() => {
      if (!state.authenticated || document.hidden) return;
      if (holoOn() && state.activePage === "chat") {
        loadFleetVitals();
        loadSystem(false);
      } else if (state.activePage !== "system") {
        loadFleetVitals();
      }
    }, 6000);
    if (holoOn() && state.activePage === "chat") {
      loadSystem(false);
    }
    if (state.activePage !== "system") loadFleetVitals();
    if (typeof loadFleetPower === "function") loadFleetPower(true);
    setLiveMode("poll");
    startLiveStream();
    if (hudDirector) hudDirector.hydrate();
    loadTimeline();
    syncAlertsButton();
    switchPage(state.activePage);
    if (holoDeck && typeof holoDeck.onUnlock === "function") holoDeck.onUnlock();
    if (state.activePage !== "social") loadSocial();
    initDebrief();
  }

  function startClock() {
    const tick = () => {
      const now = new Date();
      $("clock-utc").textContent = now.toISOString().slice(11, 19) + "Z";
      if (state.authenticated && state.status) {
        const elapsed = state.statusFetchedAt ? Math.max(0, Math.floor((Date.now() - state.statusFetchedAt) / 1000)) : 0;
        renderSubsystemChips(state.status.subsystems, elapsed);
        renderSyncReadout();
        applyPresence();
        renderTicker();
        if (timeline.open) refreshTimelineAges();
      }
    };
    tick();
    state.clockTimer = setInterval(tick, 1000);
  }

  /* ============================================================
   * CHATGPT OAUTH (TERRA / LUNA) IN FLEET CARTRIDGE BAY
   * ============================================================ */
  function renderChatGptOAuthHtml(nodModels) {
    const conns = (nodModels && Array.isArray(nodModels.connections)) ? nodModels.connections : [];
    const sel = (nodModels && nodModels.selection) ? nodModels.selection : null;
    const openaiConn = conns.find((c) => c.provider === "openai" && c.status === "connected");
    const flow = state.oauthFlow;

    if (openaiConn) {
      const models = Array.isArray(openaiConn.models) ? openaiConn.models : [];
      const pills = models.slice(0, 12).map((m) => {
        const mid = m.id || m.modelId || String(m);
        const mname = m.name || mid;
        const isSel = sel && sel.connectionId === openaiConn.id && sel.modelId === mid;
        return `<button type="button" class="hw-btn hw-btn-sm ${isSel ? "hw-btn-primary" : ""}" data-nod-select-model="${esc(mid)}" data-nod-conn-id="${esc(openaiConn.id)}">${esc(mname)}${isSel ? " · ACTIVE" : ""}</button>`;
      }).join("");
      return `
        <div class="social-step-head">
          <div>
            <div class="hud-section-label mono" style="margin:0">ChatGPT OAuth Connected (Pre-B70 Bridge)</div>
            <div class="mono muted" style="font-size:11px;margin-top:2px">Active Nod model: <strong style="color:var(--champagne)">${esc((sel && sel.modelId) || "default")}</strong> · Pick Terra or Luna below</div>
          </div>
          <span class="pill pill-sage mono">OAUTH LIVE</span>
        </div>
        <div class="oauth-models-row">${pills || `<span class="muted mono" style="font-size:11px">Connected. Refresh to list models.</span>`}</div>
      `;
    }

    return `
      <div class="social-step-head">
        <div>
          <div class="hud-section-label mono" style="margin:0">ChatGPT OAuth Bridge (Terra / Luna Until B70 Returns)</div>
          <div class="mono muted" style="font-size:11px;margin-top:2px">Uses Nod's native OpenAI OAuth path. Sign in once, then pick Terra or Luna with 1 click.</div>
        </div>
        <button type="button" class="hw-btn hw-btn-primary hw-btn-sm" id="btn-start-chatgpt-oauth">${flow ? "Restart OAuth" : "Connect ChatGPT OAuth"}</button>
      </div>
      ${flow && flow.url ? `
        <div style="display:flex;flex-direction:column;gap:8px;border-top:1px solid var(--hairline-soft);padding-top:10px">
          <div class="mono" style="font-size:11.5px;color:var(--ink-secondary)">
            1. Open official OpenAI sign-in: <a href="${esc(flow.url)}" target="_blank" rel="noopener" class="hw-btn hw-btn-sm" style="display:inline-flex;margin-left:6px;text-decoration:none">Sign in with ChatGPT <span class="ext-arrow" aria-hidden="true"></span></a>
          </div>
          <div class="mono" style="font-size:11.5px;color:var(--ink-secondary)">
            2. After approving, copy the redirected <code style="color:var(--champagne)">http://localhost:1455/auth/callback?...</code> URL from your browser address bar and paste it below:
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <input type="url" id="input-chatgpt-oauth-callback" class="mfd-input mono" style="flex:1;min-width:220px" placeholder="Paste http://localhost:1455/auth/callback?code=...&state=...">
            <button type="button" id="btn-complete-chatgpt-oauth" class="hw-btn hw-btn-primary hw-btn-sm">Complete OAuth</button>
          </div>
        </div>
      ` : ""}
    `;
  }

  function bindChatGptOAuthEvents() {
    const btnStart = $("btn-start-chatgpt-oauth");
    if (btnStart) {
      btnStart.addEventListener("click", async () => {
        btnStart.disabled = true;
        const { ok, data } = await api("/api/nod/models/oauth", { method: "POST", body: { provider: "openai" } });
        btnStart.disabled = false;
        if (ok && data && data.url) {
          state.oauthFlow = data;
          showToast("ChatGPT OAuth started. Open Sign-In link and paste callback URL.");
          renderSystem();
        } else {
          showToast((data && (data.error || data.message)) || "Could not start ChatGPT OAuth", true);
        }
      });
    }
    const btnComp = $("btn-complete-chatgpt-oauth");
    if (btnComp) {
      btnComp.addEventListener("click", async () => {
        const inp = $("input-chatgpt-oauth-callback");
        const cbUrl = (inp && inp.value || "").trim();
        if (!cbUrl) {
          showToast("Paste the full callback URL first.", true);
          return;
        }
        btnComp.disabled = true;
        const { ok, data } = await api("/api/nod/models/oauth/complete", { method: "POST", body: { url: cbUrl } });
        btnComp.disabled = false;
        if (ok) {
          state.oauthFlow = null;
          showToast("ChatGPT OAuth connected! Select Terra or Luna below.");
          await loadSystem(true);
        } else {
          showToast((data && (data.error || data.message)) || "OAuth completion failed", true);
        }
      });
    }
    document.querySelectorAll("[data-nod-select-model]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const modelId = btn.getAttribute("data-nod-select-model");
        const connectionId = btn.getAttribute("data-nod-conn-id");
        const { ok, data } = await api("/api/nod/models/selection", {
          method: "PUT",
          body: { connectionId, modelId, effort: "medium" },
        });
        if (ok) {
          showToast(`Nod model switched to ${modelId}`);
          await loadSystem(true);
        } else {
          showToast((data && (data.error || data.message)) || "Model switch failed", true);
        }
      });
    });
  }

  /* ============================================================
   * PAGE 2: SOCIAL DESK (SCOUT, POST STUDIO, INBOX, SHAKER, SHIPPED)
   * ============================================================ */
  function fmtDelta(secs) {
    const s = Math.max(0, Number(secs) || 0);
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m > 0 ? `${m}m ${String(r).padStart(2, "0")}s` : `${r}s`;
  }

  function fmtRelativeEta(isoUtc) {
    if (!isoUtc) return "Saved (Held)";
    const t = Date.parse(isoUtc);
    if (Number.isNaN(t)) return isoUtc;
    const diff = Math.round((t - Date.now()) / 1000);
    const nlTime = new Date(t).toLocaleTimeString("en-CA", {
      timeZone: "America/St_Johns",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    if (diff <= 0) return `Due now (${nlTime} NL)`;
    if (diff < 3600) return `in ${fmtDelta(diff)} (${nlTime} NL)`;
    const hrs = Math.floor(diff / 3600);
    const mins = Math.floor((diff % 3600) / 60);
    return `in ${hrs}h ${mins}m (${nlTime} NL)`;
  }

  function fmtShortEta(isoUtc) {
    const t = Date.parse(isoUtc || "");
    if (Number.isNaN(t)) return "";
    const diff = Math.round((t - Date.now()) / 1000);
    if (diff <= 0) return "due now";
    if (diff < 3600) return `${Math.max(1, Math.round(diff / 60))}m`;
    return `${Math.floor(diff / 3600)}h ${Math.floor((diff % 3600) / 60)}m`;
  }

  function mediaUrlForPath(mediaPath) {
    const raw = String(mediaPath || "").trim();
    if (!raw || raw.toLowerCase() === "none" || raw === "null") return "";
    const parts = String(mediaPath).split("/");
    const name = parts[parts.length - 1];
    return name ? `/api/social/media/${encodeURIComponent(name)}` : "";
  }

  function renderRailXPulse(xb) {
    const dot = $("rail-x-dot");
    const txt = $("rail-x-text");
    const row = $("rail-x-pulse");
    if (!dot || !txt) return;
    const st = xb && xb.online ? (xb.session_state || "UNCHECKED") : "OFFLINE";
    const ready = st === "READY";
    const tone = ready ? "ok" : (st === "OFFLINE" || st === "CIRCUIT_OPEN") ? "fail" : "warn";
    dot.setAttribute("data-tone", tone);
    txt.textContent = ready ? "Ready" : st === "OFFLINE" ? "Offline" : "Needs Login";
    if (row) { row.dataset.liveTitle = "1"; row.title = `${(xb && xb.session_handle) || getPersona().handle || "@operator"} X session: ${st}. Open Social.`; }
  }

  async function loadSocial() {
    const [socRes, medRes] = await Promise.all([
      api("/api/social"),
      api("/api/social/media"),
    ]);
    if (medRes.ok && medRes.data && Array.isArray(medRes.data.files)) {
      state.socialMedia = medRes.data.files;
    }
    if (!socRes.ok || !socRes.data) return;
    state.socialItems = socRes.data.items || [];
    studioHygiene.invalidateBatch();
    state.socialMeta = socRes.data;
    renderSocial();
    telemetryStore.publish("social", { items: state.socialItems, meta: state.socialMeta, media: state.socialMedia });
  }

  async function toggleAutoScout() {
    const cur = Boolean(state.socialMeta && state.socialMeta.auto_fetch);
    const { ok } = await api("/api/social/shaker", { method: "POST", body: { auto_fetch: !cur } });
    if (ok) {
      showToast(!cur ? "Auto-Scout enabled (gentle 42 to 88 min NL-hours sweeps)." : "Auto-Scout paused.");
      await loadSocial();
    }
  }

  /* v43 createSocialHub: see /js/social-hub.js (X Playbook, GitHub, Hugging Face) */
  const socialHub = createSocialHub({
    state, $, esc, api, showToast, copyText, loadSocial, relAge,
    switchPage: (p) => switchPage(p),
    rerender: () => renderSocial(),
    onPlaybook: (pb) => hydratePersona(state.status, pb),
  });

  /* createSocialTriage: see /js/social-triage.js */
  const {
    renderSocial, renderSocialDesk, runNicheScout,
  } = createSocialTriage({
    state, $, esc, renderRailXPulse, fmtShortEta, fmtRelativeEta, api, showToast, loadSocial,
    refreshStatus, renderStudioDesk, emptyState, relAge, socialFocusEditor, mediaUrlForPath,
    preflightBarShellHtml, queueWorkbenchPreflight, runWorkbenchPreflight, openChatWithContext,
    fmtDelta, askBtnHtml, getHub: () => socialHub,
  });
  function parseThreadMeta(item) {
    const tag = String(item.niche_tag || "Standalone Post").trim();
    const m = tag.match(/^(.*?)\s*\((\d+)\s*\/\s*(\d+)\)\s*$/);
    if (m) {
      return { key: m[1].trim() || "Thread", index: Number(m[2]), total: Number(m[3]) };
    }
    return { key: tag || item.id, index: 1, total: 1 };
  }

  function groupStudioThreads(studioItems) {
    const map = new Map();
    for (const it of studioItems) {
      const meta = parseThreadMeta(it);
      if (!map.has(meta.key)) map.set(meta.key, { key: meta.key, posts: [] });
      map.get(meta.key).posts.push({ item: it, order: meta.index });
    }
    const groups = Array.from(map.values());
    for (const g of groups) {
      g.posts.sort((a, b) => a.order - b.order || String(a.item.created_at).localeCompare(String(b.item.created_at)));
    }
    return groups;
  }

  /* v32 REQ-21: Studio Visual Thread Rail (chips, drag + Alt+Arrow reorder) lives in js/thread-rail.js. */
  const { threadRailHtml, bindThreadRail, setThreadRailPreflight } = createThreadRail({ state, esc, mediaUrlForPath });

  /* ---------- Workbench preflight LED bar (live /api/preflight, per-post pips) ---------- */
  let wbPfTimer = null;
  let wbPfSeq = 0;
  state.pfBarOpen = false;

  function studioInitialPfMeta(group) {
    const posts = group && Array.isArray(group.posts) ? group.posts : [];
    if (!posts.length) return { cls: "is-checking", text: "Checking..." };
    let flaggedCount = 0;
    let cleanCount = 0;
    let storedFails = 0;
    let storedWarns = 0;
    for (const p of posts) {
      const it = p && p.item ? p.item : null;
      if (!it) continue;
      const st = studioHygiene.getDraftAuditState(it);
      if (st === "flagged") flaggedCount += 1;
      else if (st === "no_flags") cleanCount += 1;
      const pf = it.proof_preflight;
      const list = pf ? (Array.isArray(pf.checks) ? pf.checks : (Array.isArray(pf.leds) ? pf.leds : [])) : [];
      for (const c of list) {
        const cs = String(c.status || (c.passed === false ? "FAIL" : "PASS")).toUpperCase();
        if (cs === "FAIL") storedFails += 1;
        else if (cs === "WARN") storedWarns += 1;
      }
    }
    if (flaggedCount > 0) return { cls: "is-fail", text: `${flaggedCount} flagged` };
    if (storedFails > 0) return { cls: "is-fail", text: `${storedFails} fail` };
    if (storedWarns > 0) return { cls: "is-warn", text: `${storedWarns} warn` };
    if (cleanCount === posts.length) return { cls: "is-pass", text: "Ready" };
    return { cls: "is-checking", text: "Checking..." };
  }

  function preflightBarShellHtml(initMeta = null) {
    const meta = initMeta && typeof initMeta === "object"
      ? initMeta
      : { cls: "is-checking", text: "Checking..." };
    const cls = esc(String(meta.cls || "is-checking"));
    const txt = esc(String(meta.text || "Checking..."));
    return `<div class="preflight-led-bar" id="pf-led-bar"><button type="button" class="pf-led-toggle" aria-expanded="false" title="Preflight gate status"><span class="pf-mobile-title mono">Preflight Gates</span><span class="pf-led-summary mono ${cls}">${txt}</span></button></div>`;
  }

  function activeStudioFormat(item) {
    return (item && item.format_kind === "x_article") ? "x_article" : "post";
  }

  function articleHeadingStatus(text) {
    const src = String(text || "");
    const h1 = (src.match(/^#\s+.+$/gm) || []).length;
    const h2 = (src.match(/^##\s+.+$/gm) || []).length;
    if (h2 > 0) return { cls: "is-warn", text: `## warns mobile (${h2})` };
    if (h1 > 0) return { cls: "is-pass", text: `# H1 mobile safe (${h1})` };
    return { cls: "is-neutral", text: "Add # headings" };
  }

  function probeCoverBadge(imgEl, badgeEl) {
    if (!imgEl || !badgeEl) return;
    const apply = () => {
      if (!imgEl.naturalWidth || !imgEl.naturalHeight) return;
      const ratio = imgEl.naturalWidth / imgEl.naturalHeight;
      const ok = Math.abs(ratio - 2.5) <= 0.08 && imgEl.naturalWidth >= 1200;
      badgeEl.textContent = `${imgEl.naturalWidth}x${imgEl.naturalHeight} (${ratio.toFixed(2)}:1) ${ok ? "5:2 OK" : "Use 1500x600"}`;
      badgeEl.classList.toggle("is-pass", ok);
      badgeEl.classList.toggle("is-warn", !ok);
    };
    if (imgEl.complete) apply();
    else imgEl.addEventListener("load", apply, { once: true });
  }

  function collectWorkbenchPosts() {
    const wb = $("social-workbench");
    if (!wb) return [];
    const threadTas = wb.querySelectorAll("[data-node-text]");
    if (threadTas.length) {
      return Array.from(threadTas).map((ta) => {
        const id = ta.getAttribute("data-node-text");
        const sel = wb.querySelector(`[data-node-media="${id}"]`);
        const card = ta.closest("[data-node-id]"); const fmt = (card && card.getAttribute("data-format-kind")) || "post"; const titleEl = card ? card.querySelector("[data-node-article-title]") : null; return { text: ta.value, media: sel ? sel.value : "", platform: fmt === "x_article" ? "x_article" : "x_long", format_kind: fmt, article_title: titleEl ? titleEl.value : "", cover_path: fmt === "x_article" && sel ? sel.value : "" };
      });
    }
    const ed = $("wb-editor");
    if (!ed) return [];
    const sel = $("wb-media-select");
    return [{ text: ed.value, media: sel ? sel.value : "", platform: ed.classList.contains("is-studio") ? "x_long" : "x" }];
  }

  function pfRank(st) {
    return st === "FAIL" ? 2 : st === "WARN" ? 1 : 0;
  }

  function renderWorkbenchPfBar(pfs) {
    const bar = $("pf-led-bar");
    if (!bar) return;
    const order = [];
    const merged = {};
    pfs.forEach((pf, pi) => {
      pf.checks.forEach((c) => {
        if (!merged[c.id]) {
          merged[c.id] = { id: c.id, label: c.label, status: "PASS", detail: c.detail, notes: [] };
          order.push(c.id);
        }
        const m = merged[c.id];
        if (pfRank(c.status) > pfRank(m.status)) {
          m.status = c.status;
          m.detail = c.detail;
        }
        if (c.status !== "PASS") m.notes.push(pfs.length > 1 ? `Post ${pi + 1}: ${c.detail}` : c.detail);
      });
    });
    const checks = order.map((id) => ({ ...merged[id], detail: merged[id].notes.join(" | ") || merged[id].detail }));
    const fails = checks.filter((c) => c.status === "FAIL").length;
    const warns = checks.filter((c) => c.status === "WARN").length;
    const sumCls = fails ? "is-fail" : warns ? "is-warn" : "is-pass";
    const sumText = fails ? `${fails} fail` : warns ? `${warns} warn` : `${checks.length}/${checks.length} pass`;
    const pips = pfs.length > 1
      ? `<div class="pf-pip-row">${pfs.map((pf, i) => {
          const worst = pf.checks.reduce((acc, c) => Math.max(acc, pfRank(c.status)), 0);
          const cls = worst === 2 ? "is-fail" : worst === 1 ? "is-warn" : "is-pass";
          return `<span class="pf-pip mono ${cls}"><span class="led-dot ${cls}"></span>Post ${i + 1} ${worst === 2 ? "fail" : worst === 1 ? "warn" : "pass"}</span>`;
        }).join("")}</div>`
      : "";
    bar.innerHTML = `
      <button type="button" class="pf-led-toggle" aria-expanded="${state.pfBarOpen ? "true" : "false"}" title="Show preflight details">
        <span class="pf-mobile-title mono">Preflight Gates</span>
        <span class="annunciator-lights pf-led-lights">${renderPreflightLights({ checks })}</span>
        <span class="pf-led-summary mono ${sumCls}">${sumText}</span>
      </button>
      ${pips}
      <div class="pf-led-detail preflight-grid ${state.pfBarOpen ? "" : "hidden"}">${renderPreflightRows({ checks })}</div>`;
    const tgl = bar.querySelector(".pf-led-toggle");
    if (tgl) {
      tgl.addEventListener("click", () => {
        state.pfBarOpen = !state.pfBarOpen;
        tgl.setAttribute("aria-expanded", String(state.pfBarOpen));
        const det = bar.querySelector(".pf-led-detail");
        if (det) det.classList.toggle("hidden", !state.pfBarOpen);
      });
    }
  }

  async function runWorkbenchPreflight() {
    if (!$("pf-led-bar")) return;
    const posts = collectWorkbenchPosts();
    if (!posts.length) return;
    const seq = ++wbPfSeq;
    let results;
    try {
      results = await Promise.all(posts.map((p) => api("/api/preflight", {
        method: "POST",
        body: {
          text: p.text,
          platform: p.platform,
          format_kind: p.format_kind || "post",
          article_title: p.article_title || "",
          cover_path: p.cover_path || "",
          attachments: p.media ? [{ name: p.media, aspect: p.format_kind === "x_article" ? "5:2" : "16:9" }] : [],
          context_type: "general",
        },
      })));
    } catch (_) {
      return;
    }
    if (seq !== wbPfSeq || !$("pf-led-bar")) return;
    const pfs = results.map((r) => (r.ok && r.data && (Array.isArray(r.data.checks) || Array.isArray(r.data.leds)) ? { ...r.data, checks: Array.isArray(r.data.checks) ? r.data.checks : r.data.leds } : null));
    if (pfs.some((x) => !x)) return;
    renderWorkbenchPfBar(pfs);
    setThreadRailPreflight(pfs);
  }

  function queueWorkbenchPreflight() {
    clearTimeout(wbPfTimer);
    wbPfTimer = setTimeout(runWorkbenchPreflight, 150);
  }

  /* v39: Studio originals are X Premium long posts (4000); anything else stays a 280 short slot. */
  function studioCharCap(it) {
    return it && it.kind && !["studio", "new_post"].includes(String(it.kind)) ? 280 : 4000;
  }

  function studioGroupMeta(g) {
    const posts = g.posts.map((p) => p.item);
    const bodies = posts.map((it) => it.final_text || it.proofed_reply || it.user_reply || "");
    const imgCount = posts.filter((it) => Boolean(it.media_path)).length;
    const pills = [];
    if (posts.length > 1) {
      pills.push(`<span class="pill pill-brass">${posts.length} posts</span>`);
    } else {
      const n = bodies[0].length;
      pills.push(`<span class="pill ${n > 280 ? "pill-amber" : ""}" title="Characters vs the 280-char feed fold (Studio posts allow up to 4000)">${n} / 280</span>`);
    }
    if (imgCount === posts.length) pills.push(`<span class="pill pill-sage">16:9</span>`);
    else if (imgCount > 0) pills.push(`<span class="pill pill-amber" title="Posts with a 16:9 image">${imgCount}/${posts.length} 16:9</span>`);
    else pills.push(`<span class="pill pill-muted">No image</span>`);
    const allProofed = posts.every((it) => it.status === "PROOFED");
    const status = allProofed ? "PROOFED" : (posts.find((it) => it.status !== "PROOFED") || posts[0]).status;
    pills.push(`<span class="pill ${allProofed ? "pill-sage" : ""}">${esc(status || "SAVED")}</span>`);
    const latest = posts.map((it) => it.updated_at || it.created_at || "").sort().pop();
    const age = relAge(latest);
    return `<div class="social-card-meta mono">${pills.join("")}${age ? `<span class="social-card-age">${esc(age)}</span>` : ""}</div>`;
  }

  const STUDIO_FILTER_CHIPS = [
    { id: "all", label: "All" },
    { id: "flagged", label: "Flagged" },
    { id: "drafting", label: "Drafting" },
    { id: "proofed", label: "Proofed" },
    { id: "media", label: "Media" },
    { id: "article", label: "Article" },
    { id: "warn", label: "Rule Warn" },
  ];

  function studioGroupMatchesFilter(g, f) {
    if (!f || f === "all") return true;
    const items = (g.posts || []).map((p) => p.item);
    if (f === "flagged") return items.some((it) => studioHygiene.getDraftAuditState(it) === "flagged");
    if (f === "drafting") return items.some((it) => ["DRAFTING", "INBOX", "SAVED"].includes(String(it.status || "").toUpperCase()));
    if (f === "proofed") return items.some((it) => String(it.status || "").toUpperCase() === "PROOFED");
    if (f === "media") return items.some((it) => Boolean(String(it.media_path || "").trim()));
    if (f === "article") return items.some((it) => String(it.content_format || "").toLowerCase() === "article" || String(it.niche_tag || "").startsWith("ARTICLE:"));
    if (f === "warn") {
      return items.some((it) => {
        const pf = it.proof_preflight;
        const list = pf ? (Array.isArray(pf.checks) ? pf.checks : (Array.isArray(pf.leds) ? pf.leds : [])) : [];
        return list.some((c) => {
          const s = String(c.status || (c.passed === false ? "FAIL" : "PASS")).toUpperCase();
          return s === "WARN" || s === "FAIL";
        });
      });
    }
    return true;
  }

  function studioGroupMatchesQuery(g, q) {
    if (!q) return true;
    const hay = [
      g.key,
      ...(g.posts || []).map((p) => {
        const it = p.item || {};
        return `${it.niche_tag || ""} ${it.status || ""} ${it.author_handle || ""} ${it.final_text || ""} ${it.proofed_reply || ""} ${it.user_reply || ""}`;
      }),
    ].join(" ").toLowerCase();
    return hay.includes(q);
  }

  function renderStudioDesk(studioItems) {
    const deskEl = $("social-pane-desk");
    const listEl = $("social-list-col");
    const wbEl = $("social-workbench");

    if (!studioItems.length) {
      deskEl.classList.remove("mobile-editing");
      state.socialDirty = false;
      listEl.innerHTML = emptyState("No Studio drafts yet.", "Start a fresh post or thread whenever you have something to share.", "+ New Post", () => $("btn-social-new-post").click());
      wbEl.innerHTML = `<div style="margin:auto">${emptyState("Nothing to edit yet.", "Pick a draft on the left or start one with + New Post.")}</div>`;
      return;
    }

    lastStudioItems = studioItems;
    const allGroups = groupStudioThreads(studioItems);
    lastStudioGroups = allGroups;
    studioHygiene.hydrateBatch(studioItems);
    if ($("social-cnt-studio")) $("social-cnt-studio").textContent = String(allGroups.length);

    const curQ = String(state.studioQuery || "").trim().toLowerCase();
    const curF = String(state.studioFilter || "all");
    const groups = allGroups.filter((g) => studioGroupMatchesFilter(g, curF) && studioGroupMatchesQuery(g, curQ));

    // Preserve selection whenever it remains visible after filter changes
    if (groups.length && (!state.studioSelectedThread || !groups.some((g) => g.key === state.studioSelectedThread))) {
      state.studioSelectedThread = groups[0].key;
    }

    const prevQInput = listEl.querySelector("#studio-filter-q");
    const hadQFocus = Boolean(prevQInput && document.activeElement === prevQInput);
    const qCaret = hadQFocus ? prevQInput.selectionStart : 0;

    listEl.textContent = "";
    const bar = document.createElement("div");
    bar.className = "studio-filter-bar";
    bar.id = "studio-filter-bar";

    const qInput = document.createElement("input");
    qInput.type = "search";
    qInput.id = "studio-filter-q";
    qInput.className = "mfd-input studio-filter-q mono";
    qInput.placeholder = "Filter drafts, threads, tags...";
    qInput.setAttribute("aria-label", "Filter Studio drafts");
    qInput.value = String(state.studioQuery || "");
    qInput.addEventListener("input", () => {
      state.studioQuery = qInput.value;
      renderStudioDesk(studioItems);
    });
    bar.appendChild(qInput);

    const chipRow = document.createElement("div");
    chipRow.className = "studio-filter-chips";
    chipRow.setAttribute("role", "tablist");
    chipRow.setAttribute("aria-label", "Filter Studio drafts by status or rule");
    STUDIO_FILTER_CHIPS.forEach((ch) => {
      const cnt = allGroups.filter((g) => studioGroupMatchesFilter(g, ch.id) && studioGroupMatchesQuery(g, curQ)).length;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `studio-fchip mono${curF === ch.id ? " is-active" : ""}`;
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(curF === ch.id));
      btn.setAttribute("data-studio-filter", ch.id);
      btn.textContent = `${ch.label} (${cnt})`;
      btn.addEventListener("click", () => {
        state.studioFilter = ch.id;
        renderStudioDesk(studioItems);
      });
      chipRow.appendChild(btn);
    });
    bar.appendChild(chipRow);
    listEl.appendChild(bar);

    const cardsWrap = document.createElement("div");
    cardsWrap.className = "studio-list-cards";
    if (!groups.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state-card is-calm-empty studio-filter-empty";
      const msg = document.createElement("div");
      msg.className = "empty-state-hint";
      msg.textContent = "No drafts match this filter.";
      const clr = document.createElement("button");
      clr.type = "button";
      clr.className = "hw-btn hw-btn-sm hw-btn-primary empty-state-action";
      clr.textContent = "Clear Filter";
      clr.addEventListener("click", () => {
        state.studioQuery = "";
        state.studioFilter = "all";
        renderStudioDesk(studioItems);
      });
      empty.appendChild(msg);
      empty.appendChild(clr);
      cardsWrap.appendChild(empty);
      listEl.appendChild(cardsWrap);
      if (hadQFocus) {
        qInput.focus();
        try { qInput.setSelectionRange(qCaret, qCaret); } catch {}
      }
      return;
    }

    cardsWrap.innerHTML = groups.map((g) => {
      const sel = g.key === state.studioSelectedThread;
      const firstBody = g.posts[0].item.final_text || g.posts[0].item.proofed_reply || g.posts[0].item.user_reply || "";
      return `<button type="button" class="social-card ${sel ? "is-selected" : ""}" data-studio-thread="${esc(g.key)}">
        <div class="social-card-head mono">
          <strong class="social-card-title">${esc(g.key)}</strong>
        </div>
        ${firstBody
          ? `<div class="social-card-text">${esc(firstBody.slice(0, 140))}</div>`
          : `<div class="social-card-text is-empty">Empty draft, press Enter to write</div>`}
        ${studioGroupMeta(g)}
      </button>`;
    }).join("");
    listEl.appendChild(cardsWrap);

    if (hadQFocus) {
      qInput.focus();
      try { qInput.setSelectionRange(qCaret, qCaret); } catch {}
    }

    cardsWrap.querySelectorAll("[data-studio-thread]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetKey = btn.getAttribute("data-studio-thread");
        const sameDirty = Boolean(state.socialDirty && targetKey === state.studioSelectedThread);
        state.studioListScrollTop = listEl ? listEl.scrollTop : 0;
        state.studioSelectedThread = targetKey;
        if (window.innerWidth < 900) deskEl.classList.add("mobile-editing");
        if (!sameDirty) renderStudioDesk(studioItems);
      });
    });

    const activeGroup = groups.find((g) => g.key === state.studioSelectedThread) || groups[0];
    const totalPosts = activeGroup.posts.length;
    if (!state.studioActiveId || !activeGroup.posts.some((p) => p.item.id === state.studioActiveId)) {
      state.studioActiveId = activeGroup.posts[0].item.id;
    }

    const nodesHtml = activeGroup.posts.map((entry, idx) => {
      const it = entry.item;
      const body = it.final_text || it.proofed_reply || it.user_reply || "";
      const mUrl = mediaUrlForPath(it.media_path);
      const mediaOpts = [`<option value="">No image (text-only)</option>`]
        .concat((state.socialMedia || []).map((f) =>
          `<option value="${esc(f.path)}" ${it.media_path === f.path ? "selected" : ""}>${esc(f.name)}</option>`
        )).join("");
      const pf = it.proof_preflight || null;
      const laya = it.laya_verdict || null;
      const pfList = pf ? (Array.isArray(pf.checks) ? pf.checks : (Array.isArray(pf.leds) ? pf.leds : [])) : [];
      const pfLeds = pfList.length
        ? `<div class="wb-led-strip">${pfList.map((c) => { const st = String(c.status || (c.passed === false ? "FAIL" : "PASS")).toUpperCase(); const cls = st === "FAIL" ? "is-fail" : st === "WARN" ? "is-warn" : ""; const dot = st === "FAIL" ? "is-fail" : st === "WARN" ? "is-warn" : "is-pass"; return `<details class="wb-led-chip-wrap"><summary class="wb-led-pill mono ${cls}" title="${esc(c.detail || "")}"><span class="led-dot ${dot}"></span>${esc(PF_SHORT_LABELS[c.id] || c.label || c.id)}</summary><div class="wb-led-detail">${esc(c.detail || "OK")}</div></details>`; }).join("")}</div>`
        : "";
      const layaChip = (laya && laya.verdict)
        ? `<span class="soc-chip mono"><span class="led-dot ${laya.verdict === "SAFE" ? "is-pass" : "is-warn"}"></span>LAYA ${esc(laya.verdict)}</span>`
        : "";
      const fmtKind = activeStudioFormat(it);
      const isArticle = fmtKind === "x_article";
      const artTitle = String(it.article_title || "");
      const hStat = isArticle ? articleHeadingStatus(body) : null;

      return `
        <div class="thread-node${it.id === state.studioActiveId ? " is-active-slot" : ""}${isArticle ? " is-article-mode" : ""}" data-node-id="${esc(it.id)}" data-format-kind="${esc(fmtKind)}" draggable="true">
          <div class="thread-node-num mono" title="Drag to reorder">${idx + 1}</div>
          <div class="thread-card">
            <div class="thread-card-head">
              <div class="wb-composer-pills">
                <span class="thread-drag-handle mono" title="Drag post to reorder">::</span>
                <strong class="mono" style="font-size:11.5px;color:var(--champagne-soft)">Post ${idx + 1} of ${totalPosts}</strong>
                <span class="muted" style="font-size:11.5px">${esc(it.source_text || "")}</span>
                <span class="soc-chip mono" data-node-chars="${esc(it.id)}">${body.length} / 4000</span>
                <span class="qa-hygiene-mount" data-node-hygiene-mount="${esc(it.id)}"></span>
                ${layaChip}
              </div>
              <div class="wb-composer-pills">
                ${totalPosts > 1 ? `
                  <button type="button" class="hw-btn hw-btn-sm thread-move-btn mono" data-node-move="${esc(it.id)}" data-move-dir="top" ${idx === 0 ? "disabled" : ""} title="Make Opener (#1)">#1</button>
                  <button type="button" class="hw-btn hw-btn-sm thread-move-btn mono" data-node-move="${esc(it.id)}" data-move-dir="up" ${idx === 0 ? "disabled" : ""} title="Move Up">Up</button>
                  <button type="button" class="hw-btn hw-btn-sm thread-move-btn mono" data-node-move="${esc(it.id)}" data-move-dir="down" ${idx === totalPosts - 1 ? "disabled" : ""} title="Move Down">Dn</button>
                ` : ""}
                <button type="button" class="hw-btn hw-btn-sm" data-node-proof="${esc(it.id)}">Proof</button>
                <button type="button" class="hw-btn hw-btn-sm" data-node-queue="${esc(it.id)}">Queue Post</button>
                <button type="button" class="hw-btn hw-btn-sm" data-node-del="${esc(it.id)}">Remove</button>
              </div>
            </div>
            <div class="thread-card-body">
              <div class="studio-format-row">
                <div class="hub-switch-bar studio-fmt-seg" role="group" aria-label="Post format">
                  <button type="button" class="hub-seg${!isArticle ? " is-active" : ""}" data-node-fmt="${esc(it.id)}" data-fmt-val="post">Post / Thread</button>
                  <button type="button" class="hub-seg${isArticle ? " is-active" : ""}" data-node-fmt="${esc(it.id)}" data-fmt-val="x_article">X Article</button>
                </div>
                ${isArticle ? `<span class="soc-chip mono studio-h1-chip ${esc(hStat.cls)}" data-node-h1="${esc(it.id)}">${esc(hStat.text)}</span>` : ""}
              </div>
              ${isArticle ? `<div class="studio-article-meta">
                <input type="text" class="mfd-input studio-article-title" data-node-article-title="${esc(it.id)}" value="${esc(artTitle)}" placeholder="X Article Title (1500x600 5:2 cover recommended)">
              </div>` : ""}
              <div class="studio-media-controls">
                <span class="mono muted" style="font-size:11px">${isArticle ? "5:2 Cover:" : "16:9 Image:"}</span>
                <select class="studio-media-select mono" data-node-media="${esc(it.id)}">${mediaOpts}</select>
                <label class="hw-btn hw-btn-sm" style="cursor:pointer">
                  Upload
                  <input type="file" accept="image/png,image/jpeg,image/webp" class="hidden" data-node-upload="${esc(it.id)}">
                </label>
                <button type="button" class="hw-btn hw-btn-sm" data-node-gen-slide="${esc(it.id)}" title="Generate a 16:9 branded slide from this post">Generate Slide</button>
                <button type="button" class="hw-btn hw-btn-sm" data-node-evidence="${esc(it.id)}" title="Attach a verified Dossier or Blinded Council citation block">Attach Evidence</button>
              </div>
              ${mUrl ? `<div class="studio-media-wrap"><img src="${esc(mUrl)}" alt="Post ${idx + 1} media preview" class="studio-media-preview${isArticle ? " is-cover-5x2" : ""}" data-node-cover-img="${esc(it.id)}">${isArticle ? `<span class="soc-chip mono studio-cover-badge" data-node-cover-badge="${esc(it.id)}">Checking 5:2...</span>` : ""}</div>` : ""}
              <div class="ev-picker-mount" data-node-evidence-mount="${esc(it.id)}" hidden></div>
              <textarea class="thread-textarea" data-node-text="${esc(it.id)}" rows="${Math.min(10, Math.max(4, Math.ceil(body.length / 85) + 1))}" placeholder="Write Post ${idx + 1}...">${esc(body)}</textarea>
              <div class="studio-280-mount" data-studio-280-mount="${esc(it.id)}"></div>
              ${charBudgetHtml(it.id, body.length, `Post ${idx + 1} of ${totalPosts}`, studioCharCap(it))}
              ${pfLeds}
            </div>
          </div>
        </div>
      `;
    }).join("");

    wbEl.innerHTML = `
      <div class="wb-scroll-body">
        <button type="button" id="btn-wb-mobile-back" class="hw-btn hw-btn-sm wb-mobile-back"><span class="chev chev-left" aria-hidden="true"></span> All Drafts</button>
        ${preflightBarShellHtml(studioInitialPfMeta(activeGroup))}
        <div class="thread-header-banner">
          <div>
            <h3 class="serif" style="margin:0;font-size:20px;color:var(--ink)">${esc(activeGroup.key)}</h3>
            <div class="mono muted" style="font-size:11px;margin-top:2px">${totalPosts} ${totalPosts === 1 ? "post" : "posts in succession"} · 1 single 16:9 image per post · human-paced Shaker shipping</div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <button type="button" id="btn-thread-chat-cavalier" class="hw-btn hw-btn-primary hw-btn-sm">Chat with Cavalier</button>
            <button type="button" id="btn-thread-add-post" class="hw-btn hw-btn-sm">+ Add Post ${totalPosts + 1}</button>
          </div>
        </div>
        <div id="studio-draft-bar-host" class="studio-draft-bar-host"></div>
        ${studioToolsHtml()}
        <div class="xpv-wrap ${state.studioPreviewOpen ? "" : "hidden"}" id="xpv-wrap" aria-live="off"></div>
        ${threadRailHtml(activeGroup)}
        <div class="thread-stack">${nodesHtml}</div>
      </div>

      <div class="wb-footer-bar">
        <div class="wb-footer-left">
          <button type="button" id="btn-thread-save-all" class="hw-btn hw-btn-sm">Save All</button>
          <button type="button" id="btn-thread-proof-all" class="hw-btn hw-btn-sm">Proof All</button>
          <button type="button" id="btn-thread-chat-footer" class="hw-btn hw-btn-sm" style="border-color:var(--champagne);color:var(--champagne-soft)">Chat with Cavalier</button>
        </div>
        <div class="wb-footer-right">
          <span class="mono muted" style="font-size:11px">Sequential verified reply chain (1 post at a time)</span>
          <button type="button" id="btn-thread-queue-all" class="hw-btn hw-btn-sm">Queue in Shaker</button>
          <button type="button" id="btn-thread-post-now" class="hw-btn hw-btn-primary">Post Thread Now</button>
        </div>
      </div>
    `;

    const backBtn = $("btn-wb-mobile-back");
    if (backBtn) backBtn.addEventListener("click", () => {
      deskEl.classList.remove("mobile-editing");
      if (listEl && typeof state.studioListScrollTop === "number") {
        listEl.scrollTop = state.studioListScrollTop;
      }
    });

    const getNodeText = (id) => {
      const ta = wbEl.querySelector(`[data-node-text="${id}"]`);
      return ta ? ta.value : "";
    };
    const getNodeMedia = (id) => {
      const sel = wbEl.querySelector(`[data-node-media="${id}"]`);
      return sel ? sel.value : "";
    };

    async function commitReorder(newOrderedIds) {
      const edits = {};
      for (const entry of activeGroup.posts) {
        const eid = entry.item.id;
        edits[eid] = { user_reply: getNodeText(eid), media_path: getNodeMedia(eid) };
      }
      const { ok, data } = await api("/api/social/thread/reorder", {
        method: "POST",
        body: { thread_key: activeGroup.key, ordered_ids: newOrderedIds, edits },
      });
      if (ok) {
        showToast("Thread order updated.");
        await loadSocial();
      } else {
        showToast((data && data.message) || "Reorder failed", true);
      }
    }

    const threadEvidencePicker = createEvidencePicker({ api, showToast });
    wbEl.querySelectorAll("[data-node-evidence]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-node-evidence") || "";
        const mount = wbEl.querySelector(`[data-node-evidence-mount="${id}"]`);
        const ta = wbEl.querySelector(`[data-node-text="${id}"]`);
        if (mount && ta) {
          threadEvidencePicker.toggle(mount, ta, {
            onInserted: () => { state.socialDirty = true; studioHygiene.notifyEdited(id); },
          });
        }
      });
    });

    wbEl.querySelectorAll("[data-node-move]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-node-move");
        const dir = btn.getAttribute("data-move-dir");
        const ids = activeGroup.posts.map((p) => p.item.id);
        const curIdx = ids.indexOf(id);
        if (curIdx === -1) return;
        ids.splice(curIdx, 1);
        if (dir === "top") ids.unshift(id);
        else if (dir === "up") ids.splice(Math.max(0, curIdx - 1), 0, id);
        else if (dir === "down") ids.splice(Math.min(ids.length, curIdx + 1), 0, id);
        await commitReorder(ids);
      });
    });

    let draggedNodeId = null;
    wbEl.querySelectorAll(".thread-node[draggable='true']").forEach((node) => {
      node.addEventListener("dragstart", (e) => {
        if (e.target && (e.target.tagName === "TEXTAREA" || e.target.tagName === "INPUT" || e.target.tagName === "SELECT")) {
          e.preventDefault();
          return;
        }
        draggedNodeId = node.getAttribute("data-node-id");
        node.classList.add("is-dragging");
        if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      });
      node.addEventListener("dragend", () => {
        draggedNodeId = null;
        wbEl.querySelectorAll(".thread-node").forEach((n) => n.classList.remove("is-dragging", "is-drag-over"));
      });
      node.addEventListener("dragover", (e) => {
        if (!draggedNodeId) return;
        e.preventDefault();
        node.classList.add("is-drag-over");
      });
      node.addEventListener("dragleave", () => {
        node.classList.remove("is-drag-over");
      });
      node.addEventListener("drop", async (e) => {
        e.preventDefault();
        node.classList.remove("is-drag-over");
        const targetId = node.getAttribute("data-node-id");
        if (!draggedNodeId || !targetId || draggedNodeId === targetId) return;
        const ids = activeGroup.posts.map((p) => p.item.id);
        const fromIdx = ids.indexOf(draggedNodeId);
        const toIdx = ids.indexOf(targetId);
        if (fromIdx === -1 || toIdx === -1) return;
        ids.splice(fromIdx, 1);
        ids.splice(toIdx, 0, draggedNodeId);
        await commitReorder(ids);
      });
    });

    state.socialDirty = false;
    bindStudioDraftLockGuard();
    const baselinePosts = {};
    activeGroup.posts.forEach((entry) => {
      const it = entry.item;
      const baseBody = it.final_text || it.proofed_reply || it.user_reply || "";
      baselinePosts[String(it.id)] = {
        text: baseBody,
        article_title: String(it.article_title || ""),
      };
      const m280 = wbEl.querySelector(`[data-studio-280-mount="${it.id}"]`);
      if (m280) mountStudio280Meter(m280, it.id, baseBody.length);
    });
    const collectStudioDraftPosts = () => {
      const out = {};
      activeGroup.posts.forEach((entry) => {
        const eid = String(entry.item.id);
        const taEl = wbEl.querySelector(`[data-node-text="${eid}"]`);
        const tiEl = wbEl.querySelector(`[data-node-article-title="${eid}"]`);
        out[eid] = {
          text: taEl ? taEl.value : "",
          article_title: tiEl ? tiEl.value : "",
        };
      });
      return out;
    };
    const draftCtrl = mountStudioDraftControls($("studio-draft-bar-host"), {
      threadKey: activeGroup.key,
      baselinePosts,
      onRestore: (savedPosts) => {
        Object.entries(savedPosts).forEach(([pid, val]) => {
          const taEl = wbEl.querySelector(`[data-node-text="${pid}"]`);
          const tiEl = wbEl.querySelector(`[data-node-article-title="${pid}"]`);
          if (taEl && typeof val.text === "string") {
            taEl.value = val.text;
            taEl.dispatchEvent(new Event("input", { bubbles: true }));
          }
          if (tiEl && typeof val.article_title === "string") {
            tiEl.value = val.article_title;
            tiEl.dispatchEvent(new Event("input", { bubbles: true }));
          }
        });
        showToast("Restored local Studio draft.");
      },
      onDiscard: () => {
        Object.entries(baselinePosts).forEach(([pid, base]) => {
          const taEl = wbEl.querySelector(`[data-node-text="${pid}"]`);
          const tiEl = wbEl.querySelector(`[data-node-article-title="${pid}"]`);
          if (taEl) {
            taEl.value = base.text;
            const pill = wbEl.querySelector(`[data-node-chars="${pid}"]`);
            if (pill) pill.textContent = `${base.text.length} / 4000`;
            syncCharBudget(wbEl.querySelector(`[data-char-budget="${pid}"]`), base.text.length);
            syncStudio280Meter(wbEl, pid, base.text.length);
          }
          if (tiEl) tiEl.value = base.article_title;
        });
        state.socialDirty = false;
        queueWorkbenchPreflight();
        queueXPreview();
        showToast("Local draft discarded.");
      },
    });
    const queueStudioAutosave = () => {
      scheduleStudioDraftSave(activeGroup.key, collectStudioDraftPosts, (savedOk) => {
        if (draftCtrl) draftCtrl.markSaved(Boolean(savedOk));
      });
    };
    wbEl.querySelectorAll("[data-node-text]").forEach((ta) => {
      ta.addEventListener("input", () => {
        const id = ta.getAttribute("data-node-text");
        const hEl = wbEl.querySelector(`[data-node-h1="${id}"]`); if (hEl) { const hs = articleHeadingStatus(ta.value); hEl.textContent = hs.text; hEl.className = `soc-chip mono studio-h1-chip ${hs.cls}`; }
        const pill = wbEl.querySelector(`[data-node-chars="${id}"]`);
        if (pill) pill.textContent = `${ta.value.length} / 4000`;
        syncCharBudget(wbEl.querySelector(`[data-char-budget="${id}"]`), ta.value.length);
        syncStudio280Meter(wbEl, id, ta.value.length);
        state.socialDirty = true;
        studioHygiene.notifyEdited(id);
        queueStudioAutosave();
        queueWorkbenchPreflight();
        queueXPreview();
      });
    });
    runWorkbenchPreflight();
    bindStudioTools(wbEl, activeGroup);
    bindThreadRail(wbEl, activeGroup, commitReorder);

    const getNodeFormat = (id) => {
      const node = wbEl.querySelector(`[data-node-id="${id}"]`);
      return (node && node.getAttribute("data-format-kind")) || "post";
    };
    const getNodeArticleTitle = (id) => {
      const inp = wbEl.querySelector(`[data-node-article-title="${id}"]`);
      return inp ? inp.value : "";
    };
    const getNodeMetaPayload = (id) => {
      const fmt = getNodeFormat(id);
      const med = getNodeMedia(id);
      return {
        format_kind: fmt,
        article_title: fmt === "x_article" ? getNodeArticleTitle(id) : "",
        cover_path: fmt === "x_article" ? med : "",
      };
    };
    wbEl.querySelectorAll("[data-node-cover-img]").forEach((img) => {
      const id = img.getAttribute("data-node-cover-img");
      probeCoverBadge(img, wbEl.querySelector(`[data-node-cover-badge="${id}"]`));
    });
    wbEl.querySelectorAll("[data-node-article-title]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const id = inp.getAttribute("data-node-article-title");
        state.socialDirty = true;
        studioHygiene.notifyEdited(id);
        queueStudioAutosave();
        queueWorkbenchPreflight();
      });
    });
    activeGroup.posts.forEach((entry) => {
      const it = entry.item;
      const mEl = wbEl.querySelector(`[data-node-hygiene-mount="${it.id}"]`);
      if (!mEl) return;
      studioHygiene.mountNode(mEl, it.id, () => {
        const fmt = getNodeFormat(it.id);
        const ta = wbEl.querySelector(`[data-node-text="${it.id}"]`);
        const titleEl = wbEl.querySelector(`[data-node-article-title="${it.id}"]`);
        const sel = wbEl.querySelector(`[data-node-media="${it.id}"]`);
        const mediaTouched = Boolean(sel && sel.dataset.hygieneTouched === "1");
        const medVal = mediaTouched ? (sel ? sel.value : "") : ((sel && sel.value) || it.media_path || "");
        const covVal = fmt === "x_article"
          ? (mediaTouched ? (sel ? sel.value : "") : (it.cover_path || medVal || ""))
          : (it.cover_path || "");
        return {
          article_title: titleEl ? titleEl.value : (it.article_title || ""),
          body: ta ? ta.value : (it.final_text || it.proofed_reply || it.user_reply || ""),
          media_path: medVal,
          cover_path: covVal,
        };
      });
    });
    wbEl.querySelectorAll("[data-node-fmt]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-node-fmt");
        const val = btn.getAttribute("data-fmt-val") || "post";
        const med = getNodeMedia(id);
        await api(`/api/social/${id}/save-reply`, {
          method: "POST",
          body: { user_reply: getNodeText(id), media_path: med, format_kind: val, article_title: val === "x_article" ? getNodeArticleTitle(id) : "", cover_path: val === "x_article" ? med : "" },
        });
        await loadSocial();
      });
    });
    wbEl.querySelectorAll("[data-node-media]").forEach((sel) => {
      sel.addEventListener("change", async () => {
        const id = sel.getAttribute("data-node-media");
        sel.dataset.hygieneTouched = "1";
        studioHygiene.notifyEdited(id);
        await api(`/api/social/${id}/save-reply`, { method: "POST", body: { user_reply: getNodeText(id), media_path: sel.value, ...getNodeMetaPayload(id) } });
        await loadSocial();
      });
    });

    wbEl.querySelectorAll("[data-node-upload]").forEach((inp) => {
      inp.addEventListener("change", () => {
        const id = inp.getAttribute("data-node-upload");
        const file = inp.files && inp.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = async () => {
          showToast(`Uploading ${file.name}...`);
          const { ok, data } = await api("/api/social/media/upload", {
            method: "POST",
            body: { filename: file.name, data_b64: String(reader.result || "") },
          });
          if (ok && data && data.path) {
            await api(`/api/social/${id}/save-reply`, { method: "POST", body: { user_reply: getNodeText(id), media_path: data.path } });
            showToast(`Attached ${data.name}`);
            await loadSocial();
          } else {
            showToast((data && data.message) || "Upload failed", true);
          }
        };
        reader.readAsDataURL(file);
      });
    });

    wbEl.querySelectorAll("[data-node-gen-slide]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-node-gen-slide");
        btn.disabled = true; btn.textContent = "Rendering Slide...";
        const { ok, data } = await api(`/api/social/${id}/generate-slide`, {
          method: "POST",
          body: { user_reply: getNodeText(id) },
        });
        btn.disabled = false; btn.textContent = "Generate Slide";
        if (ok && data && data.slide) {
          showToast(`Rendered branded 16:9 slide: ${data.slide.filename}`);
          await loadSocial();
        } else {
          showToast((data && data.message) || "Slide render failed", true);
        }
      });
    });

    wbEl.querySelectorAll("[data-node-proof]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-node-proof");
        btn.disabled = true; btn.textContent = "Proofing...";
        const { ok, data } = await api(`/api/social/${id}/proof`, { method: "POST", body: { user_reply: getNodeText(id) } });
        btn.disabled = false; btn.textContent = "Proof";
        if (ok) { showToast("Post proofed by Cavalier + LAYA 140T."); await loadSocial(); }
        else showToast((data && data.message) || "Proof failed", true);
      });
    });

    wbEl.querySelectorAll("[data-node-queue]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-node-queue");
        const txt = getNodeText(id).trim();
        await api(`/api/social/${id}/save-reply`, { method: "POST", body: { user_reply: txt, media_path: getNodeMedia(id) } });
        const { ok, data } = await api(`/api/social/${id}/accept`, { method: "POST", body: { final_text: txt, mode: "queue" } });
        if (ok) { showToast("Post queued in Shaker."); await Promise.all([loadSocial(), refreshStatus(true)]); }
        else showToast((data && data.message) || "Preflight blocked queue", true);
      });
    });

    wbEl.querySelectorAll("[data-node-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-node-del");
        const { ok } = await api(`/api/social/${id}/archive`, { method: "POST", body: {} });
        if (ok) { showToast("Post removed from thread"); await loadSocial(); }
      });
    });

    $("btn-thread-chat-cavalier").addEventListener("click", () => {
      const summary = activeGroup.posts.map((e, i) => {
        const txt = getNodeText(e.item.id).slice(0, 500);
        const med = getNodeMedia(e.item.id).split("/").pop() || "none";
        return `Post ${i + 1} (id=${e.item.id}, image=${med}): ${txt}`;
      }).join("\n\n");
      openChatWithContext({
        kind: "studio_thread",
        thread_key: activeGroup.key,
        label: `${activeGroup.key} (${totalPosts} posts)`,
        returnTab: "studio",
        promptPrefix: `[ACTIVE STUDIO THREAD: "${activeGroup.key}" - use your social_update_post, social_reorder_thread, social_create_post, social_generate_slide MCP tools to apply edits live into 2 Social -> Studio when ${getPersona().display_name || "Operator"} asks!]\n${summary}\n\n${getPersona().display_name || "Operator"} says: `,
      });
    });

    $("btn-thread-chat-footer").addEventListener("click", () => {
      const topBtn = $("btn-thread-chat-cavalier");
      if (topBtn) topBtn.click();
    });
    $("btn-thread-add-post").addEventListener("click", async () => {
      const nextNum = totalPosts + 1;
      // Normalize existing posts' tags to (i / nextNum) and create the new post
      for (let i = 0; i < activeGroup.posts.length; i++) {
        const pid = activeGroup.posts[i].item.id;
        await api(`/api/social/${pid}/save-reply`, {
          method: "POST",
          body: { user_reply: getNodeText(pid), media_path: getNodeMedia(pid), niche_tag: `${activeGroup.key} (${i + 1}/${nextNum})` },
        });
      }
      await api("/api/social/new", {
        method: "POST",
        body: { kind: "studio", niche_tag: `${activeGroup.key} (${nextNum}/${nextNum})`, source_text: `Post ${nextNum}`, user_reply: "" },
      });
      showToast(`Added Post ${nextNum} to ${activeGroup.key}`);
      await loadSocial();
    });

    $("btn-thread-save-all").addEventListener("click", async () => {
      for (const entry of activeGroup.posts) {
        const id = entry.item.id;
        await api(`/api/social/${id}/save-reply`, { method: "POST", body: { user_reply: getNodeText(id), media_path: getNodeMedia(id), ...getNodeMetaPayload(id) } });
      }
      clearStudioDraftForThread(activeGroup.key);
      if (draftCtrl) draftCtrl.markSaved(false);
      showToast(`Saved all ${totalPosts} post(s) in ${activeGroup.key}.`);
      await loadSocial();
    });

    $("btn-thread-proof-all").addEventListener("click", async () => {
      const btn = $("btn-thread-proof-all");
      btn.disabled = true; btn.textContent = "Proofing Thread...";
      for (const entry of activeGroup.posts) {
        const id = entry.item.id;
        const txt = getNodeText(id).trim();
        if (txt) await api(`/api/social/${id}/proof`, { method: "POST", body: { user_reply: txt } });
      }
      btn.disabled = false; btn.textContent = "Proof All with Cavalier";
      showToast(`Proofed all ${totalPosts} post(s).`);
      await loadSocial();
    });

    async function submitThread(mode) {
      let queued = 0;
      let firstErr = "";
      for (let i = 0; i < activeGroup.posts.length; i++) {
        const entry = activeGroup.posts[i];
        const id = entry.item.id;
        const txt = getNodeText(id).trim();
        if (!txt) continue;
        await api(`/api/social/${id}/save-reply`, { method: "POST", body: { user_reply: txt, media_path: getNodeMedia(id) } });
        const body = mode === "now"
          ? { final_text: txt, mode: "now", offset_secs: 3 + i }
          : { final_text: txt, mode: "queue" };
        const { ok, data } = await api(`/api/social/${id}/accept`, { method: "POST", body });
        if (ok) queued += 1;
        else if (!firstErr && data && data.message) firstErr = data.message;
      }
      if (queued > 0) {
        showToast(
          mode === "now"
            ? `Shipping ${queued} post(s) sequentially as a verified reply chain.`
            : `Queued ${queued} post(s) in Shaker (ships as a sequential verified reply chain).`
        );
        state.socialTab = "queue";
        await Promise.all([loadSocial(), refreshStatus(true)]);
      } else {
        showToast(firstErr || "No valid posts queued. Check the preflight LEDs.", true);
      }
    }
    $("btn-thread-queue-all").addEventListener("click", () => submitThread("queue"));
    $("btn-thread-post-now").addEventListener("click", () => submitThread("now"));
  }

  /* ---------- 2 Social keyboard navigation (never approves, queues or ships) ---------- */
  const SOCIAL_TABS = ["scout", "studio", "inbox", "queue", "shipped", "playbook"];

  function socialCards() {
    const list = $("social-list-col");
    return list ? Array.from(list.querySelectorAll("[data-social-select], [data-studio-thread]")) : [];
  }

  function socialMove(delta) {
    if (!["scout", "studio", "inbox"].includes(state.socialTab)) return;
    const cards = socialCards();
    if (!cards.length) return;
    let idx = cards.findIndex((c) => c.classList.contains("is-selected"));
    idx = idx === -1 ? 0 : (idx + delta + cards.length) % cards.length;
    const c = cards[idx];
    if (c.hasAttribute("data-studio-thread")) state.studioSelectedThread = c.getAttribute("data-studio-thread");
    else state.socialSelectedId = c.getAttribute("data-social-select");
    renderSocialDesk();
    const sel = $("social-list-col").querySelector(".is-selected");
    if (sel) sel.scrollIntoView({ block: "nearest" });
  }

  function socialCycleTab(delta) {
    const i = SOCIAL_TABS.indexOf(state.socialTab);
    state.socialTab = SOCIAL_TABS[((i === -1 ? 0 : i) + delta + SOCIAL_TABS.length) % SOCIAL_TABS.length];
    $("social-pane-desk").classList.remove("mobile-editing");
    renderSocial();
  }

  function socialFocusEditor() {
    const wb = $("social-workbench");
    const ta = $("wb-editor") || (wb && wb.querySelector(".thread-textarea"));
    if (!ta) return false;
    if (window.innerWidth < 900) $("social-pane-desk").classList.add("mobile-editing");
    ta.focus();
    return true;
  }

  function socialProof() {
    const b = $("btn-wb-proof") || $("btn-thread-proof-all");
    if (b && !b.disabled) b.click();
  }

  const SOCIAL_KEYS = [
    { keys: ["j"], label: "Next card", run: () => socialMove(1) },
    { keys: ["k"], label: "Previous card", run: () => socialMove(-1) },
    { keys: ["]"], label: "Next subtab", run: () => socialCycleTab(1) },
    { keys: ["["], label: "Previous subtab", run: () => socialCycleTab(-1) },
    { keys: ["Enter", "e"], label: "Write in the editor", run: () => socialFocusEditor() },
    { keys: ["p"], label: "Proof selected (never ships)", run: socialProof },
    { keys: ["Esc"], label: "Leave the editor", run: null },
  ];

  function syncMobileSocialHeader() {
    const hdr = $("social-mob-header");
    if (!hdr) return;
    const shell = document.querySelector("#page-social .social-shell");
    const plat = (shell && shell.getAttribute("data-platform")) || "x";
    const tab = String(state.socialTab || "scout");
    const primaryTabs = new Set(["inbox", "scout", "studio"]);
    const isPrimary = plat === "x" && primaryTabs.has(tab);
    hdr.querySelectorAll("[data-mob-social-tab]").forEach((b) => {
      const on = plat === "x" && b.getAttribute("data-mob-social-tab") === tab;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    const moreBtn = $("btn-social-mob-more");
    if (moreBtn) moreBtn.classList.toggle("is-active", !isPrimary);
    const activeModeBtn = document.querySelector("#social-list-col [data-scout-mode].is-active, #social-list-col [data-inbox-mode].is-active");
    const curMode = activeModeBtn
      ? (activeModeBtn.getAttribute("data-scout-mode") || activeModeBtn.getAttribute("data-inbox-mode") || "swipe")
      : "swipe";
    const showSeg = plat === "x" && (tab === "scout" || tab === "inbox");
    const seg = hdr.querySelector(".social-mob-seg");
    if (seg) seg.classList.toggle("is-muted", !showSeg);
    hdr.querySelectorAll("[data-mob-view-mode]").forEach((b) => {
      const on = b.getAttribute("data-mob-view-mode") === curMode;
      b.classList.toggle("is-active", on);
      b.disabled = !showSeg;
    });
  }

  function closeMobileSocialSheets() {
    const m1 = $("social-mob-more-sheet");
    const m2 = $("social-mob-overflow-sheet");
    if (m1) m1.classList.add("hidden");
    if (m2) m2.classList.add("hidden");
    const b1 = $("btn-social-mob-more");
    const b2 = $("btn-social-mob-overflow");
    if (b1) b1.setAttribute("aria-expanded", "false");
    if (b2) b2.setAttribute("aria-expanded", "false");
  }

  function bindSocialEvents() {
    socialHub.bind();
    $("social-subtabs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-social-tab]");
      if (!btn) return;
      state.socialTab = btn.getAttribute("data-social-tab");
      $("social-pane-desk").classList.remove("mobile-editing");
      renderSocial();
      syncMobileSocialHeader();
    });

    const mobHdr = $("social-mob-header");
    if (mobHdr && !mobHdr.dataset.bound) {
      mobHdr.dataset.bound = "1";
      mobHdr.addEventListener("click", (e) => {
        const tabBtn = e.target.closest("[data-mob-social-tab]");
        if (tabBtn) {
          closeMobileSocialSheets();
          const xPlat = document.querySelector('#social-platform-switch [data-hub-platform="x"]');
          if (xPlat) xPlat.click();
          const targetTab = tabBtn.getAttribute("data-mob-social-tab");
          const realTab = document.querySelector(`#social-subtabs [data-social-tab="${targetTab}"]`);
          if (realTab) realTab.click();
          syncMobileSocialHeader();
          return;
        }
        const moreTab = e.target.closest("[data-mob-more-tab]");
        if (moreTab) {
          closeMobileSocialSheets();
          const xPlat = document.querySelector('#social-platform-switch [data-hub-platform="x"]');
          if (xPlat) xPlat.click();
          const targetTab = moreTab.getAttribute("data-mob-more-tab");
          const realTab = document.querySelector(`#social-subtabs [data-social-tab="${targetTab}"]`);
          if (realTab) realTab.click();
          syncMobileSocialHeader();
          return;
        }
        const morePlat = e.target.closest("[data-mob-more-platform]");
        if (morePlat) {
          closeMobileSocialSheets();
          const p = morePlat.getAttribute("data-mob-more-platform");
          const realPlat = document.querySelector(`#social-platform-switch [data-hub-platform="${p}"]`);
          if (realPlat) realPlat.click();
          syncMobileSocialHeader();
          return;
        }
        const modeBtn = e.target.closest("[data-mob-view-mode]");
        if (modeBtn) {
          const m = modeBtn.getAttribute("data-mob-view-mode");
          const realMode = document.querySelector(`#social-list-col [data-scout-mode="${m}"], #social-list-col [data-inbox-mode="${m}"]`);
          if (realMode) realMode.click();
          syncMobileSocialHeader();
          return;
        }
        const ovAct = e.target.closest("[data-mob-overflow-act]");
        if (ovAct) {
          closeMobileSocialSheets();
          const act = ovAct.getAttribute("data-mob-overflow-act");
          if (act === "topics" && $("btn-social-topics")) $("btn-social-topics").click();
          else if (act === "queue-audit" && $("btn-studio-queue-audit")) $("btn-studio-queue-audit").click();
          else if (act === "tools" && $("btn-social-tools-toggle")) $("btn-social-tools-toggle").click();
          return;
        }
        if (e.target.closest("#btn-social-mob-new-post")) {
          closeMobileSocialSheets();
          if ($("btn-social-new-post")) $("btn-social-new-post").click();
          syncMobileSocialHeader();
          return;
        }
        if (e.target.closest("#btn-social-mob-more")) {
          const sheet = $("social-mob-more-sheet");
          const wasHidden = sheet && sheet.classList.contains("hidden");
          closeMobileSocialSheets();
          if (sheet && wasHidden) {
            sheet.classList.remove("hidden");
            $("btn-social-mob-more").setAttribute("aria-expanded", "true");
          }
          return;
        }
        if (e.target.closest("#btn-social-mob-overflow")) {
          const sheet = $("social-mob-overflow-sheet");
          const wasHidden = sheet && sheet.classList.contains("hidden");
          closeMobileSocialSheets();
          if (sheet && wasHidden) {
            sheet.classList.remove("hidden");
            $("btn-social-mob-overflow").setAttribute("aria-expanded", "true");
          }
        }
      });
      window.addEventListener("cavalier:locked", closeMobileSocialSheets);
      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") closeMobileSocialSheets();
      });
    }

    $("btn-social-tools-toggle").addEventListener("click", () => {
      $("social-tools-drawer").classList.toggle("hidden");
    });

    $("btn-social-check-x").addEventListener("click", async () => {
      const btn = $("btn-social-check-x");
      btn.disabled = true;
      btn.textContent = "Checking...";
      const { data } = await api("/api/social/session-check", { method: "POST", body: {} });
      btn.disabled = false;
      btn.textContent = "Check X Login";
      showToast(data && data.ok ? `X Ready (${data.handle || getPersona().handle || "@operator"})` : ((data && data.reason) || "X login required"), !(data && data.ok));
      await loadSocial();
    });

    const syncLiveBtn = $("btn-social-sync-live");
    if (syncLiveBtn) {
      syncLiveBtn.addEventListener("click", async () => {
        syncLiveBtn.disabled = true; syncLiveBtn.textContent = "Syncing...";
        const { ok, data } = await api("/api/social/sync-live-posts", { method: "POST", body: {} });
        syncLiveBtn.disabled = false; syncLiveBtn.textContent = "Sync Live X";
        if (ok) showToast(`Synced ${(data && data.synced) || 0} live ${getPersona().handle || "@operator"} post(s) for duplicate guard.`);
        else showToast((data && (data.reason || data.error)) || "Sync blocked", true);
      });
    }

    if ($("btn-social-auto-fetch")) $("btn-social-auto-fetch").addEventListener("click", toggleAutoScout);
    if ($("social-autoscout-pill")) $("social-autoscout-pill").addEventListener("click", toggleAutoScout);
    $("btn-social-pull-mentions").addEventListener("click", async () => {
      const btn = $("btn-social-pull-mentions");
      btn.disabled = true;
      btn.textContent = "Pulling...";
      const { ok, data } = await api("/api/social/fetch", { method: "POST", body: { mode: "mentions", manual_override: true } });
      btn.disabled = false;
      btn.textContent = "Pull @Mentions";
      if (ok) {
        const add = (data && data.ingested && data.ingested.added) || 0;
        showToast(`Pulled ${add} new mention(s).`);
        state.socialTab = "inbox";
        await loadSocial();
      } else {
        showToast((data && (data.reason || data.error)) || "Fetch blocked", true);
      }
    });

    $("social-fetch-url-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = $("social-fetch-url-input");
      const url = (inp.value || "").trim();
      if (!url) return;
      const btn = $("btn-social-fetch-url");
      btn.disabled = true;
      btn.textContent = "Pulling...";
      const { ok, data } = await api("/api/social/fetch", { method: "POST", body: { mode: "tweet_comments", url, manual_override: true } });
      btn.disabled = false;
      btn.textContent = "Pull Replies";
      if (ok) {
        const add = (data && data.ingested && data.ingested.added) || 0;
        inp.value = "";
        showToast(`Pulled ${add} thread reply(s) into Inbox.`);
        state.socialTab = "inbox";
        await loadSocial();
      } else {
        showToast((data && (data.reason || data.error)) || "Could not pull replies", true);
      }
    });

    $("btn-social-shaker-toggle").addEventListener("click", async () => {
      const curArmed = Boolean(state.socialMeta && state.socialMeta.shaker_armed);
      const { ok } = await api("/api/social/shaker", { method: "POST", body: { armed: !curArmed } });
      if (ok) {
        showToast(!curArmed ? "Shaker Armed (NL active hours enforced)" : "Shaker Paused");
        await loadSocial();
      }
    });

    $("btn-social-reshake").addEventListener("click", async () => {
      const { ok } = await api("/api/social/shaker", { method: "POST", body: { reshake: true } });
      if (ok) { showToast("Reshaked timers with fresh random deltas."); await loadSocial(); }
    });

    $("btn-social-new-post").addEventListener("click", async () => {
      const { ok, data } = await api("/api/social/new", {
        method: "POST",
        body: { kind: "studio", format_kind: "post", article_title: "", cover_path: "", niche_tag: "New X Post", source_text: "Untitled Draft", user_reply: "" },
      });
      if (ok && data && data.item) {
        state.socialTab = "studio";
        state.socialSelectedId = data.item.id;
        state.studioSelectedThread = data.item.niche_tag || "New X Post";
        if (window.innerWidth < 900) $("social-pane-desk").classList.add("mobile-editing");
        showToast("New Studio draft ready.");
        await loadSocial();
      }
    });

    $("social-scout-custom-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = $("social-scout-query-input");
      const q = (inp.value || "").trim();
      const btn = $("btn-social-scout-run");
      await runNicheScout(q ? { query: q, niche_tag: q.slice(0, 36) } : {}, btn);
      if (q) inp.value = "";
    });

    $("btn-social-niche-edit").addEventListener("click", () => {
      $("social-niche-editor").classList.toggle("hidden");
    });

    $("social-niche-add-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const label = $("niche-add-label").value.trim();
      const query = $("niche-add-query").value.trim();
      if (!label || !query) { showToast("Enter both niche name and query.", true); return; }
      const existing = (state.socialMeta && Array.isArray(state.socialMeta.niches)) ? state.socialMeta.niches.slice() : [];
      existing.push({ id: "niche-" + Date.now().toString(36), label, query, mode: "top", enabled: true });
      const { ok } = await api("/api/social/niches", { method: "POST", body: { niches: existing } });
      if (ok) {
        $("niche-add-label").value = "";
        $("niche-add-query").value = "";
        showToast(`Added niche: ${label}`);
        await loadSocial();
      }
    });
  }

  /* ============================================================
   * COMMAND PALETTE (Cmd/Ctrl+K, /) + SHORTCUT HUD (?) + ESC LAYERING
   * Single source of truth: BAYS + COMMANDS + SOCIAL_KEYS drive the
   * key handler, the palette, and the HUD, so they can never drift.
   * ============================================================ */
  const BAYS = [
    { key: "1", page: "chat", label: "Chat" },
    { key: "2", page: "social", label: "Social" },
    { key: "3", page: "system", label: "Fleet" },
    { key: "4", page: "apps", label: "Apps" },
    { key: "6", page: "automations", label: "Automations" },
    { key: "7", page: "dispatch", label: "Deck / CLI Runner" },
  ];
  // Sub-views keep their own pages and DOM IDs; nav highlights the parent tab.
  const SUB_BAYS = [
    { page: "comms", label: "GitHub / Comms", parent: "social" },
    { page: "dispatch", label: "Runs", parent: "apps" },
    { page: "memory", label: "Memory", parent: "apps" },
  ];
  const ALL_BAYS = BAYS.concat(SUB_BAYS);

  const GLOBAL_KEYS = [
    { keys: ["Ctrl/Cmd", "K"], label: "Command palette (works while typing)" },
    { keys: ["/"], label: "Command palette" },
    { keys: ["?"], label: "This shortcut sheet" },
    { keys: ["g", "a"], label: "Toggle Approval Rail" },
    { keys: ["g", "t"], label: "Open Mission Timeline" },
    { keys: ["g", "o"], label: "Deck Overview (all 4 bays at a glance)" },
    { keys: ["b"], label: "Toggle Compact Rail (desktop)" },
    { keys: ["Esc"], label: "Close the top overlay, one per press" },
  ];

  const CHAT_KEYS = [
    { keys: ["Enter"], label: "Send (queues while Cavalier is busy)" },
    { keys: ["Shift", "Enter"], label: "New line" },
    { keys: ["Esc"], label: "Leave the composer" },
  ];

  function openSocialTab(tab) {
    state.socialTab = tab;
    $("social-pane-desk").classList.remove("mobile-editing");
    switchPage("social");
  }

  function clickIfPresent(id, page, tab) {
    return () => {
      if (tab) openSocialTab(tab);
      else if (page) switchPage(page);
      const b = $(id);
      if (b && !b.disabled) b.click();
    };
  }

  function openInspector(target, pageName) {
    const pg = $("pin-gate");
    if (!state.authenticated || (pg && !pg.classList.contains("hidden"))) return;
    switchPage(pageName);
    if (pageName === "dispatch") {
      const cliTab = document.querySelector("#runs-submodes [data-runs-tab=cli]");
      if (cliTab) cliTab.click();
    }
    try {
      window.dispatchEvent(new CustomEvent("cavalier:open-inspector", { detail: { target } }));
    } catch {}
  }

  function buildCommands() {
    const halted = Boolean(state.status && state.status.halted);
    const cmds = BAYS.map((b) => ({
      id: `bay-${b.page}`,
      group: "Bays",
      label: `Go to ${b.label}`,
      hint: `bay ${b.key}`,
      keys: [b.key],
      run: () => switchPage(b.page),
    }));
    // v47: first row, so "/" then Enter summons the Unified Morning Command Brief from anywhere.
    cmds.unshift({ id: "morning-brief", group: "Brief", label: "Morning Command Brief", hint: "brief me morning focus wip hunts updates social queue hud card zero llm", keys: ["/", "Enter"], run: () => projectMorningBrief() });
    cmds.push(
      { id: "github-approvals", group: "Bays", label: "GitHub Approvals", hint: "social comms github issue pr outbound approve queue", keys: [], run: () => switchPage("comms") },
      { id: "runs", group: "Bays", label: "Runs", hint: "apps dispatch schedules nod tasks", keys: [], run: () => switchPage("dispatch") },
      { id: "memory", group: "Bays", label: "Memory", hint: "apps thaladex recall teach skills", keys: [], run: () => switchPage("memory") },
      { id: "timeline-jump", group: "Bays", label: "Timeline", hint: "mission ticker events drawer", keys: ["g", "t"], run: () => openTimelineDrawer() },
    );
    [["scout", "Scout"], ["studio", "Studio"], ["inbox", "Inbox"], ["queue", "Shaker queue"], ["shipped", "Shipped"]].forEach(([tab, lbl]) => {
      cmds.push({ id: `social-${tab}`, group: "Social", label: `Social: ${lbl}`, hint: "social tab", keys: [], run: () => openSocialTab(tab) });
    });
    cmds.push(
      { id: "studio-gallery", group: "Social", label: "Studio Media Gallery", hint: "media images charts", keys: [], run: () => { openSocialTab("studio"); openStudioGallery(); } },
      { id: "new-post", group: "Social", label: "New Post", hint: "studio draft", keys: [], run: clickIfPresent("btn-social-new-post", "social") },
      { id: "pull-mentions", group: "Social", label: "Pull @Mentions", hint: "inbox fetch", keys: [], run: clickIfPresent("btn-social-pull-mentions", "social") },
      { id: "check-x", group: "Social", label: "Check X Login", hint: "x bridge session", keys: [], run: clickIfPresent("btn-social-check-x", "social") },
      { id: "sync-live", group: "Social", label: "Sync Live X", hint: "duplicate guard", keys: [], run: clickIfPresent("btn-social-sync-live", "social") },
      { id: "chat-new", group: "Chat", label: "New Thread", hint: "fresh nod conversation", keys: [], run: clickIfPresent("btn-chat-reset", "chat") },
      { id: "daily-debrief", group: "Chat", label: "Show Daily Debrief", hint: "morning brief shipped waiting fleet pulse today", keys: [], run: () => showDailyDebrief() },
      { id: "chat-stop", group: "Chat", label: "Stop Nod turn", hint: "chat stop", keys: [], run: clickIfPresent("btn-chat-stop", "chat") },
      { id: "approval-rail", group: "Global", label: "Toggle Approval Rail", hint: "inbox ok pending waiting operator", keys: ["g", "a"], run: () => toggleApprovalRail() },
      { id: "deck-overview", group: "Global", label: "Deck Overview", hint: "mission control bento summary all bays fleet chat social apps glance hud", keys: ["g", "o"], run: () => deckOverview.open() },
      { id: "timeline", group: "Global", label: "Open Mission Timeline", hint: "ticker events history feed", keys: ["g", "t"], run: () => openTimelineDrawer() },
      { id: "rail-compact", group: "Global", label: "Toggle Compact Rail", hint: `${railCompactPref ? "on" : "off"} collapse expand sidebar icon dock zen widescreen`, keys: ["b"], run: () => toggleRailCompact({ toast: true }) },
      { id: "hud-mode", group: "Global", label: holoDeck && holoDeck.hudPref() === "holo" ? "HUD Mode: Classic cockpit" : "HUD Mode: Optical Holo Stage", hint: "hud holo optical stage classic rail glass wings dock layout 1180px", keys: [], run: () => { if (holoDeck) holoDeck.toggleHudMode({ toast: true }); } },
      { id: "holo-stage", group: "Global", label: "Return to Holo Stage", hint: "optical holo stage fleet table compass chat wing", keys: [], run: () => { if (holoDeck && holoDeck.hudPref() === "classic") holoDeck.setHudMode("holo", { toast: true }); switchPage("chat"); } },
      { id: "spatial-mode", group: "Global", label: "Toggle Spatial Mode", hint: `${spatial.on ? "3d on" : "2d"} webgl three cavalier core orbital ring`, keys: [], run: () => toggleSpatialMode() },
      ...Object.keys(THEMES).map((tid) => ({
        id: `theme-${tid}`, group: "Theme", label: `Theme: ${THEMES[tid].label}`,
        hint: `${tid === activeTheme ? "active" : ""} cockpit color preset dark glass appearance`, keys: [],
        run: () => setCockpitTheme(tid, { toast: true }),
      })),
      { id: "alerts", group: "Global", label: "Toggle Alerts", hint: `${alertsEnabled() ? "on" : "off"} browser notifications quiet hours`, keys: [], run: () => toggleAlerts() },
      { id: "dock-studio", group: "Chat", label: state.studioDocked ? "Undock Studio" : "Dock Studio", hint: "split chat studio side by side 1280px", keys: [], run: () => { switchPage("chat"); if (!dockWide()) { showToast("Dock Studio needs a window at least 1280px wide.", true); return; } setStudioDocked(!state.studioDocked); } },
      { id: "nav-fleet-runway", badge: "NAV", group: "Inspectors", label: "Fleet Runway", hint: "fleet runway vram gpu fit thermal", keys: [], nav_only: true, run: () => openInspector("fleet-runway", "system") },
      { id: "nav-schedule-audit", badge: "NAV", group: "Inspectors", label: "Schedule Audit", hint: "automations schedule audit dst fold missed", keys: [], nav_only: true, run: () => openInspector("schedule-audit", "automations") },
      { id: "nav-runbook-health", badge: "NAV", group: "Inspectors", label: "Runbook Health", hint: "automations runbook health stalled bursts fanout", keys: [], nav_only: true, run: () => openInspector("runbook-health", "automations") },
      { id: "nav-receipts-audit", badge: "NAV", group: "Inspectors", label: "Receipts Audit", hint: "projects cli receipts audit artifacts sha256", keys: [], nav_only: true, run: () => openInspector("receipts-audit", "dispatch") },
      { id: "fleet-refresh", group: "Fleet", label: "Refresh Fleet", hint: "diffuser gpu telemetry", keys: [], run: () => { switchPage("system"); loadSystem(true); } },
      { id: "github-repos", group: "Apps", label: "GitHub Repositories", hint: "apps repos audit issues github", keys: [], run: () => { switchPage("apps"); loadGithubDeck(true); } },
      { id: "n8n-open", group: "Fleet", label: "Open n8n", hint: "workflows", keys: [], run: openN8nTab },
      { id: "halt", group: "Safety", label: halted ? "Release HALT" : "Engage HALT", hint: "kill switch", keys: [], run: () => toggleHalt(!halted) },
      { id: "lock", group: "Safety", label: "Lock", hint: "pin gate", keys: [], run: () => $("btn-lock").click() },
      { id: "shortcuts", group: "Help", label: "Keyboard shortcuts", hint: "help ?", keys: ["?"], run: () => openShortcutHud() },
    );
    return cmds;
  }

  /* v32 REQ-21: palette + shortcut HUD engine lives in js/command-palette.js. */
  const {
    palette, filterCommands, kbdHtml, renderPaletteResults, openPalette, closePalette, runPaletteItem,
    renderShortcutHud, openShortcutHud, closeShortcutHud, bindPaletteCoreEvents,
  } = createCommandPalette({
    state, $, esc, api, switchPage, buildCommands, askCavalier, recallMemory, BAYS, GLOBAL_KEYS, SOCIAL_KEYS, CHAT_KEYS,
  });

  /* One overlay per Esc press: palette, HUD, apply diff, approval rail, timeline drawer, then mobile inspectors. */
  function closeTopOverlay() {
    if (closePalette(true)) return true;
    if (closeShortcutHud()) return true;
    if (deckOverview.close(true)) return true;
    if (closeApplyDiff()) return true;
    if (closeAbCompare()) return true;
    if (closeStudioGallery()) return true;
    if (closeApprovalRail()) return true;
    if (closeTimelineDrawer()) return true;
    const comms = $("comms-split");
    if (state.activePage === "comms" && comms && comms.classList.contains("mobile-inspecting")) {
      comms.classList.remove("mobile-inspecting");
      return true;
    }
    const desk = $("social-pane-desk");
    if (state.activePage === "social" && desk && desk.classList.contains("mobile-editing")) {
      desk.classList.remove("mobile-editing");
      return true;
    }
    // v41: while Cavalier is directing the HUD, Esc returns the view to the operator first.
    if (hudDirector && hudDirector.handleEscape()) return true;
    // v40: with nothing else open, Esc folds an expanded workspace back to the Optical Holo Stage.
    if (holoDeck && holoDeck.returnToStage()) return true;
    return false;
  }

  let gChordAt = 0;
  function handleAuthedKeydown(e) {
    const pinGate = $("pin-gate");
    if (!state.authenticated || (pinGate && !pinGate.classList.contains("hidden"))) return;
    const key = e.key;
    const mod = e.metaKey || e.ctrlKey;
    if (mod && !e.altKey && (key === "k" || key === "K")) {
      e.preventDefault();
      if (palette.open) closePalette(true);
      else openPalette();
      return;
    }
    if (palette.open) return; // palette input owns its keys

    const ae = document.activeElement;
    if (isTypingTarget(ae)) {
      if (key === "Escape") {
        const inChat = ae.closest && ae.closest("#chat-form");
        const inSocial = ae.closest && (ae.closest("#social-workbench") || ae.closest("#studio-dock"));
        if (inChat || inSocial) {
          e.preventDefault();
          ae.blur();
        }
      }
      return;
    }
    if (mod || e.altKey) return;

    if (key === "Escape") {
      if (closeTopOverlay()) e.preventDefault();
      return;
    }
    if (key === "?") {
      e.preventDefault();
      if (!closeShortcutHud()) openShortcutHud();
      return;
    }
    if (!$("shortcut-hud").classList.contains("hidden")) return;
    if (gChordAt && Date.now() - gChordAt < 1200) {
      gChordAt = 0;
      if (key === "a" || key === "A") {
        e.preventDefault();
        toggleApprovalRail();
        return;
      }
      if (key === "t" || key === "T") {
        e.preventDefault();
        deckOverview.close(false);
        toggleTimelineDrawer();
        return;
      }
      if (key === "o" || key === "O") {
        e.preventDefault();
        deckOverview.toggle();
        return;
      }
    }
    if (key === "g") {
      gChordAt = Date.now();
      e.preventDefault();
      return;
    }
    if (key === "/") {
      e.preventDefault();
      openPalette();
      return;
    }
    if (key === "b" || key === "B") {
      e.preventDefault();
      toggleRailCompact();
      return;
    }
    const bay = BAYS.find((b) => b.key === key);
    if (bay) {
      e.preventDefault();
      deckOverview.close(false);
      switchPage(bay.page);
      if (bay.key === "7") {
        const cliTab = document.querySelector('#runs-submodes [data-runs-tab="cli"]');
        if (cliTab) cliTab.click();
      }
      return;
    }
    if (state.activePage === "social") {
      // Do not hijack Enter when a real button or link has focus.
      if (key === "Enter" && ae && ae !== document.body && (ae.tagName === "BUTTON" || ae.tagName === "A" || ae.tagName === "SUMMARY")) return;
      const entry = SOCIAL_KEYS.find((k) => k.run && k.keys.includes(key));
      if (entry) {
        e.preventDefault();
        entry.run();
      }
    }
  }

  function bindPaletteEvents() {
    bindPaletteCoreEvents();

    // Shared delegated actions: empty-state buttons and chat starter chips.
    document.addEventListener("click", (e) => {
      const emptyBtn = e.target.closest("[data-empty-action]");
      if (emptyBtn) {
        const fn = emptyActions.get(emptyBtn.getAttribute("data-empty-action"));
        if (fn) fn();
        return;
      }
      const chip = e.target.closest("[data-starter]");
      if (chip && !chip.disabled) {
        const c = CHAT_STARTERS.find((x) => x.id === chip.getAttribute("data-starter"));
        if (!c) return;
        if (e.shiftKey) {
          const inp2 = $("chat-input");
          inp2.value = c.prompt;
          inp2.style.height = "auto";
          inp2.style.height = Math.min(inp2.scrollHeight, 140) + "px";
          inp2.focus();
          return;
        }
        submitChatPrompt(c.prompt, c.label);
      }
    });
  }

  /* ============================================================
   * v17 INTERACTIVE GLASS-PANEL WORKSPACE (SLICE 1)
   * F0 subscriptions, A1 docked Studio + Apply diff, C2 image dropzone,
   * A6 Approval Rail, A7 contextual Ask. Reuses existing routes only.
   * ============================================================ */

  function wireTelemetrySubscriptions() {
    // Presence Halo, annunciator and rail badge follow /api/status (and /api/system's status block).
    subscribe("status", () => {
      renderTopAnnunciator();
      if (state.activePage === "chat") renderChatTelemetry();
      renderApprovalBadge();
      if (state.railOpen) railMaybeRefreshSources();
    });
    subscribe("chatLive", onChatLiveFrame);
    subscribe("social", () => {
      applyPresence();
      renderApprovalBadge();
      if (state.railOpen) renderApprovalRail();
      if (state.studioDocked) renderStudioDock(false);
    });
    // Fleet telemetry bars and dials render from the shared /api/system snapshot.
    subscribe("system", () => renderSystem());
    // v21: one fleetTopo model feeds the 3D map, inspector and Ask; jobs feed the strip.
    subscribe("status", () => publishFleetTopo());
    subscribe("system", () => publishFleetTopo());
    subscribe("fleetJobs", () => { publishFleetTopo(); renderFleetJobs(); });
    subscribe("fleetTopo", () => { renderFleetInspector(); renderFleetVitalsRibbon(); });
    subscribe("fleetVitals", renderRailHeartbeat);
    subscribe("fleetVitals", () => { publishFleetTopo(); renderFleetVitalsRibbon(); if (state.systemData && $("fleet-bars-root")) renderFleetBars(state.systemData); });
    subscribe("commsPending", () => {
      renderApprovalBadge();
      if (state.railOpen) renderApprovalRail();
    });
    subscribe("nodState", () => {
      renderApprovalBadge();
      if (state.railOpen) renderApprovalRail();
    });
    // v18: alerts compare real count deltas; ticker and drawer follow the timeline key.
    subscribe("status", (st) => checkAlerts(st));
    subscribe("timeline", () => {
      renderTicker();
      if (timeline.open) renderTimelineDrawer();
    });
  }

  /* ---------- A1: docked Studio workbench (>= 1280px) ---------- */
  const DOCK_MQ = window.matchMedia ? window.matchMedia("(min-width: 1280px)") : null;
  const dock = { itemId: null, dirty: false, pfTimer: null, pfSeq: 0 };

  function dockWide() {
    return DOCK_MQ ? DOCK_MQ.matches : window.innerWidth >= 1280;
  }

  function studioDraftItems() {
    return (state.socialItems || []).filter((i) =>
      (i.kind === "studio" || i.kind === "new_post") && ["INBOX", "DRAFTING", "PROOFED", "SAVED"].includes(i.status));
  }

  function draftBody(it) {
    return (it && (it.final_text || it.proofed_reply || it.user_reply)) || "";
  }

  function dockItem() {
    return studioDraftItems().find((i) => i.id === dock.itemId) || null;
  }

  function setStudioDocked(on, opts = {}) {
    state.studioDocked = Boolean(on);
    try { localStorage.setItem("cavalier.dockStudio", on ? "1" : "0"); } catch (_) {}
    const split = $("chat-dock-split");
    if (split) split.classList.toggle("is-docked", state.studioDocked);
    const btn = $("btn-chat-dock");
    if (btn) {
      btn.classList.remove("is-offer");
      btn.setAttribute("aria-pressed", String(state.studioDocked));
      const lbl = btn.querySelector(".dock-btn-label");
      if (lbl) lbl.textContent = state.studioDocked ? "Undock Studio" : "Dock Studio";
    }
    if (!state.studioDocked) {
      dock.dirty = false;
      return;
    }
    if (opts.threadKey) dockSelectThread(opts.threadKey, true);
    else if (state.chatContext && state.chatContext.kind === "studio_thread") dockSelectThread(state.chatContext.thread_key, true);
    renderStudioDock(true);
    // First dock in a session: pull Studio drafts through the existing Social poller.
    if (!telemetryStore.at("social") || telemetryStore.ageMs("social") > 30000) loadSocial();
  }

  function dockSelectThread(threadKey, silent = false) {
    if (!threadKey) return;
    const group = groupStudioThreads(studioDraftItems()).find((g) => g.key === threadKey);
    if (!group) return;
    if (dock.dirty && dock.itemId !== group.posts[0].item.id && !silent) {
      if (!window.confirm("Discard unsaved edits in the docked draft?")) return;
    }
    dock.itemId = group.posts[0].item.id;
    dock.dirty = false;
    if (state.studioDocked) renderStudioDock(true);
  }

  function dockOptionsHtml(groups) {
    return groups.map((g) => {
      const opts = g.posts.map((p, i) => {
        const it = p.item;
        const label = g.posts.length > 1 ? `Post ${i + 1} of ${g.posts.length}: ` : "";
        const preview = clip(draftBody(it) || it.source_text || "Empty draft", 48);
        return `<option value="${esc(it.id)}" ${it.id === dock.itemId ? "selected" : ""}>${esc(label + preview)}</option>`;
      }).join("");
      return `<optgroup label="${esc(g.key)}">${opts}</optgroup>`;
    }).join("");
  }

  function dockHeadHtml(selectHtml) {
    return `<div class="dock-head">
        <div class="dock-head-row">
          <div class="dock-title-wrap">
            <span class="hud-section-label mono">Studio Workbench</span>
            <span class="dock-sub mono">Save and Proof only. Nothing ships from here.</span>
          </div>
          <button type="button" class="hw-btn hw-btn-sm" data-dock-action="close" title="Undock Studio">Undock</button>
        </div>
        ${selectHtml}
      </div>`;
  }

  function renderStudioDock(force = false) {
    const pane = $("studio-dock");
    if (!pane || !state.studioDocked) return;
    if (!telemetryStore.at("social")) {
      pane.innerHTML = dockHeadHtml("") + `<div class="dock-body">${emptyState("Loading Studio drafts...")}</div>`;
      return;
    }
    const items = studioDraftItems();
    if (!items.length) {
      dock.itemId = null;
      dock.dirty = false;
      pane.innerHTML = dockHeadHtml("") + `<div class="dock-body">${emptyState("No Studio drafts yet.", "Start a post in 2 Social, then pick it here.", "Open Studio", () => openSocialTab("studio"))}</div>`;
      return;
    }
    const groups = groupStudioThreads(items);
    if (!items.some((i) => i.id === dock.itemId)) {
      dock.itemId = groups[0].posts[0].item.id;
      dock.dirty = false;
      force = true;
    }
    // Unsaved edits win: only refresh the picker, never the editor.
    if (dock.dirty && !force && $("dock-editor")) {
      const sel = $("dock-post-select");
      if (sel) sel.innerHTML = dockOptionsHtml(groups);
      return;
    }
    const it = dockItem();
    const body = draftBody(it);
    const group = groups.find((g) => g.posts.some((p) => p.item.id === it.id));
    const pos = group ? group.posts.findIndex((p) => p.item.id === it.id) + 1 : 1;
    const total = group ? group.posts.length : 1;
    const mUrl = mediaUrlForPath(it.media_path);
    const mediaOpts = [`<option value="">No image (text-only)</option>`]
      .concat((state.socialMedia || []).map((f) => `<option value="${esc(f.path)}" ${it.media_path === f.path ? "selected" : ""}>${esc(f.name)}</option>`))
      .join("");
    const notes = Array.isArray(it.proof_notes) ? it.proof_notes : [];
    const age = relAge(it.updated_at || it.created_at);
    const editorFocused = document.activeElement && document.activeElement.id === "dock-editor";
    pane.innerHTML = dockHeadHtml(`<select id="dock-post-select" class="mfd-select mono dock-select" aria-label="Pick a Studio draft">${dockOptionsHtml(groups)}</select>`) + `
      <div class="dock-body bay-scroll">
        <div class="dock-meta mono">
          <span class="pill ${it.status === "PROOFED" ? "pill-sage" : ""}">${esc(it.status || "SAVED")}</span>
          <span class="pill" id="dock-char-pill">${body.length} / ${total > 1 ? 4000 : 280}</span>
          ${it.media_path ? `<span class="pill pill-sage">16:9</span>` : `<span class="pill pill-muted">No image</span>`}
          ${total > 1 ? `<span class="pill pill-brass">Post ${pos} of ${total}</span>` : ""}
          ${age ? `<span class="social-card-age">${esc(age)}</span>` : ""}
        </div>
        <div class="dock-pf">
          <div class="annunciator-lights dock-pf-lights" id="dock-pf-lights"><span class="pf-not-run mono">Preflight not run yet</span></div>
          <span class="pf-led-summary mono" id="dock-pf-summary"></span>
        </div>
        <div class="dock-media studio-media-controls">
          <span class="mono muted" style="font-size:11px">16:9 Image:</span>
          <select id="dock-media-select" class="studio-media-select mono" aria-label="Attached image">${mediaOpts}</select>
        </div>
        ${mUrl ? `<img src="${esc(mUrl)}" alt="Attached 16:9 preview" class="studio-media-preview dock-media-preview">` : ""}
        <textarea id="dock-editor" class="mfd-textarea dock-editor" placeholder="Write the post here, or use Apply to draft on a Cavalier reply...">${esc(body)}</textarea>
        ${notes.length ? `<div class="wb-notes-line mono">Cavalier: ${esc(notes.join(" · "))}</div>` : ""}
      </div>
      <div class="dock-foot">
        <button type="button" class="hw-btn hw-btn-sm" data-dock-action="save">Save</button>
        <button type="button" class="hw-btn hw-btn-sm hw-btn-champagne" data-dock-action="proof">Proof</button>
        <span class="dock-dirty mono" id="dock-dirty">${dock.dirty ? "Unsaved edits" : ""}</span>
        <button type="button" class="hw-btn hw-btn-sm" data-dock-action="open">Open in Studio</button>
      </div>`;
    if (editorFocused) {
      const ed = $("dock-editor");
      if (ed) ed.focus();
    }
    runDockPreflight();
  }

  function markDockDirty(on) {
    dock.dirty = on;
    const d = $("dock-dirty");
    if (d) d.textContent = on ? "Unsaved edits" : "";
  }

  function dockCharUpdate() {
    const ed = $("dock-editor");
    const pill = $("dock-char-pill");
    if (!ed || !pill) return;
    const cap = pill.textContent.split("/")[1] || " 280";
    pill.textContent = `${ed.value.length} /${cap}`;
  }

  async function runDockPreflight() {
    const ed = $("dock-editor");
    if (!ed) return;
    const seq = ++dock.pfSeq;
    const media = $("dock-media-select") ? $("dock-media-select").value : "";
    let res;
    try {
      res = await api("/api/preflight", {
        method: "POST",
        body: { text: ed.value, platform: "x_long", attachments: media ? [{ name: media, aspect: "16:9" }] : [], context_type: "general" },
      });
    } catch (_) {
      return;
    }
    if (seq !== dock.pfSeq || !res.ok || !res.data || !Array.isArray(res.data.checks)) return;
    const lights = $("dock-pf-lights");
    const sum = $("dock-pf-summary");
    if (lights) lights.innerHTML = renderPreflightLights(res.data);
    if (sum) {
      const checks = res.data.checks;
      const fails = checks.filter((c) => c.status === "FAIL").length;
      const warns = checks.filter((c) => c.status === "WARN").length;
      sum.className = `pf-led-summary mono ${fails ? "is-fail" : warns ? "is-warn" : "is-pass"}`;
      sum.textContent = fails ? `${fails} fail` : warns ? `${warns} warn` : `${checks.length}/${checks.length} pass`;
    }
  }

  function queueDockPreflight() {
    clearTimeout(dock.pfTimer);
    dock.pfTimer = setTimeout(runDockPreflight, 150);
  }

  async function dockAction(action, btn) {
    if (action === "close") {
      if (dock.dirty && !window.confirm("Undock and discard unsaved edits in the docked draft?")) return;
      setStudioDocked(false);
      return;
    }
    const it = dockItem();
    if (!it) return;
    if (action === "open") {
      state.socialTab = "studio";
      state.studioSelectedThread = parseThreadMeta(it).key;
      state.socialSelectedId = it.id;
      switchPage("social");
      return;
    }
    const ed = $("dock-editor");
    const text = ed ? ed.value : draftBody(it);
    const media = $("dock-media-select") ? $("dock-media-select").value : (it.media_path || "");
    const orig = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = action === "proof" ? "Proofing..." : "Saving..."; }
    let res = { ok: false, data: {} };
    try {
      if (action === "save") {
        res = await api(`/api/social/${encodeURIComponent(it.id)}/save-reply`, { method: "POST", body: { user_reply: text, media_path: media } });
      } else if (action === "proof") {
        await api(`/api/social/${encodeURIComponent(it.id)}/save-reply`, { method: "POST", body: { user_reply: text, media_path: media } });
        res = await api(`/api/social/${encodeURIComponent(it.id)}/proof`, { method: "POST", body: { user_reply: text } });
      }
    } catch (_) {}
    if (btn) { btn.disabled = false; btn.textContent = orig; }
    if (res.ok) {
      markDockDirty(false);
      showToast(action === "proof" ? "Proofed by Cavalier + LAYA 140T. Nothing posted." : "Draft saved. Nothing posted.");
      await loadSocial();
    } else {
      showToast((res.data && res.data.message) || (action === "proof" ? "Proof failed" : "Save failed"), true);
    }
  }

  /* v29 REQ-18: Studio X Preview + 16:9 Media Gallery live in js/gallery-preview.js.
   * openAbCompare is passed lazily: the diff-compare module is created just below. */
  const {
    gallery, studioSlot, studioActiveItem, studioToolsHtml, bindStudioTools, queueXPreview,
    renderXPreview, xMeterHtml, openStudioGallery, closeStudioGallery, refreshGalleryMedia,
    renderStudioGallery, galleryIsOpen, bindGalleryOverlay, galleryAttach,
  } = createGalleryPreview({
    state, $, esc, api, showToast, mediaUrlForPath, parseThreadMeta, studioDraftItems, draftBody,
    queueWorkbenchPreflight, openAbCompare: () => openAbCompare(),
  });

  /* v34 REQ-24: frosted 16:9 Media Lightbox lives in js/media-lightbox.js. "Attach to Studio" is
   * offered only for Media Gallery images while a Studio draft is open, and saves the draft only. */
  const mediaLightbox = createMediaLightbox({
    copyText,
    showToast,
    onClose: () => { if (hudDirector) hudDirector.onLightboxClose(); },
    resolveActions: (item) => {
      if (item.origin !== "gallery" || !item.path) return null;
      const draft = studioActiveItem();
      if (!draft) return null;
      return { attach: { attached: draft.media_path === item.path, run: () => galleryAttach(item.path, null) } };
    },
  });

  /* v29 REQ-18: Split A/B comparator + Apply-to-draft word diff live in js/diff-compare.js. */
  const {
    ab, applyState, wordDiff, diffSegHtml, proposedDraftFrom, openAbCompare, closeAbCompare,
    refreshAbDiff, bindAbOverlay, openApplyDiff, closeApplyDiff, confirmApplyDiff,
  } = createDiffCompare({
    state, $, esc, api, showToast, renderPreflightLights, parseThreadMeta, draftBody,
    plainDraftText, studioSlot, studioActiveItem, xMeterHtml, dock, dockWide, dockItem,
    markDockDirty, dockCharUpdate, queueDockPreflight,
  });

  function bindStudioV25Overlays() {
    bindGalleryOverlay();
    bindAbOverlay();
  }

  /* ---------- C2: drag-and-drop 16:9 image dropzone ---------- */
  const IMG_TYPES = ["image/png", "image/jpeg", "image/webp"];
  const RATIO_16_9 = 16 / 9;

  function dragHasFiles(e) {
    const types = e.dataTransfer && e.dataTransfer.types;
    return Boolean(types && Array.from(types).includes("Files"));
  }

  function readAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ""));
      r.onerror = () => reject(new Error("read failed"));
      r.readAsDataURL(file);
    });
  }

  function imageDims(dataUrl) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve({ w: img.naturalWidth, h: img.naturalHeight });
      img.onerror = () => reject(new Error("decode failed"));
      img.src = dataUrl;
    });
  }

  function uniqueMediaName(name) {
    const taken = new Set((state.socialMedia || []).map((f) => String(f.name)));
    if (!taken.has(name)) return name;
    const dot = name.lastIndexOf(".");
    const base = dot > 0 ? name.slice(0, dot) : name;
    const ext = dot > 0 ? name.slice(dot) : ".png";
    const stamp = new Date().toISOString().replace(/[^0-9]/g, "").slice(0, 14);
    return `${base}-${stamp}${ext}`;
  }

  /* Resolve which Studio post a drop lands on. Returns { item, getText } or null. */
  function dropTargetPost(zone, evt) {
    if (zone === "dock") {
      const it = dockItem();
      if (!it) return null;
      return { item: it, getText: () => ($("dock-editor") ? $("dock-editor").value : draftBody(it)) };
    }
    if (zone === "studio") {
      const wb = $("social-workbench");
      const node = evt.target && evt.target.closest ? evt.target.closest("[data-node-id]") : null;
      let id = node ? node.getAttribute("data-node-id") : "";
      if (!id && wb) {
        const nodes = Array.from(wb.querySelectorAll("[data-node-id]"));
        const items = studioDraftItems();
        const firstFree = nodes.find((n) => {
          const it = items.find((x) => x.id === n.getAttribute("data-node-id"));
          return it && !it.media_path;
        });
        id = (firstFree || nodes[0] || { getAttribute: () => "" }).getAttribute("data-node-id");
      }
      const it = studioDraftItems().find((x) => x.id === id);
      if (!it) return null;
      return {
        item: it,
        getText: () => {
          const ta = wb && wb.querySelector(`[data-node-text="${id}"]`);
          return ta ? ta.value : draftBody(it);
        },
      };
    }
    return null;
  }

  async function handleImageDrop(file, zone, evt) {
    const name = String(file.name || "image.png");
    const okType = IMG_TYPES.includes(file.type) || /\.(png|jpe?g|webp)$/i.test(name);
    if (!okType) {
      showToast("Only PNG, JPG, or WEBP images can be attached.", true);
      return;
    }
    if (file.size > 8 * 1024 * 1024) {
      showToast("Image must be under 8 MiB.", true);
      return;
    }
    let dataUrl = "";
    let dims = null;
    try {
      dataUrl = await readAsDataUrl(file);
      dims = await imageDims(dataUrl);
    } catch (_) {
      showToast("Could not read that image.", true);
      return;
    }
    const ratio = dims.h ? dims.w / dims.h : 0;
    const is169 = ratio > 0 && Math.abs(ratio - RATIO_16_9) / RATIO_16_9 <= 0.03;
    if (!is169) {
      const go = window.confirm(`${name} is ${dims.w}x${dims.h} (ratio ${ratio.toFixed(2)}:1), not 16:9 (1.78:1). X will crop it and preflight may flag it.\n\nUpload anyway?`);
      if (!go) return;
    }

    let target = null;
    if (zone !== "chat") {
      target = dropTargetPost(zone, evt);
      if (!target) {
        showToast("Pick a Studio draft first, then drop the image on it.", true);
        return;
      }
      if (target.item.media_path) {
        const cur = String(target.item.media_path).split("/").pop();
        if (!window.confirm(`This post already has an image (${cur}). X posts carry 1 image. Replace it with ${name}?`)) return;
      }
    }

    const upName = uniqueMediaName(name.replace(/[^A-Za-z0-9._-]/g, "-"));
    showToast(`Uploading ${upName} (${dims.w}x${dims.h}${is169 ? ", 16:9" : ""})...`);
    let up = { ok: false, data: {} };
    try {
      up = await api("/api/social/media/upload", { method: "POST", body: { filename: upName, data_b64: dataUrl } });
    } catch (_) {}
    if (!up.ok || !up.data || !up.data.path) {
      showToast((up.data && up.data.message) || "Upload failed", true);
      return;
    }
    const saved = up.data;

    if (zone === "chat") {
      const note = `[ATTACHED IMAGE: ${saved.name}, ${dims.w}x${dims.h}, ${is169 ? "16:9" : "NOT 16:9, ratio " + ratio.toFixed(2)}. Saved in the Studio media library as ${saved.name}. Attach it to a Studio post only when ${getPersona().display_name || "Operator"} asks.]`;
      const ctx = state.chatContext;
      if (ctx) {
        state.chatContext = { ...ctx, label: `${ctx.label} + ${saved.name}`, promptPrefix: `${note}\n${ctx.promptPrefix}` };
      } else {
        state.chatContext = {
          kind: "chat_image",
          label: `Image ${saved.name}`,
          returnTab: "studio",
          promptPrefix: `${note}\n\n${getPersona().display_name || "Operator"} says: `,
        };
      }
      updateChatContextBanner();
      const inp = $("chat-input");
      if (inp) inp.focus();
      showToast(`Saved ${saved.name} to the media library and pinned it to this chat.`);
      await loadSocial();
      return;
    }

    const res = await api(`/api/social/${encodeURIComponent(target.item.id)}/save-reply`, {
      method: "POST",
      body: { user_reply: target.getText(), media_path: saved.path },
    });
    if (!res.ok) {
      showToast((res.data && res.data.message) || "Uploaded, but attaching to the post failed", true);
      await loadSocial();
      return;
    }
    if (zone === "dock") markDockDirty(false);
    showToast(`Attached ${saved.name} to ${parseThreadMeta(target.item).key}${is169 ? " (16:9)" : " (not 16:9)"}. Nothing posted.`);
    await loadSocial();
  }

  function bindDropzone(el, zone, armed) {
    if (!el) return;
    el.classList.add("drop-host");
    let depth = 0;
    const overlay = () => {
      let ov = el.querySelector(":scope > .dropzone-overlay");
      if (!ov) {
        ov = document.createElement("div");
        ov.className = "dropzone-overlay";
        ov.setAttribute("aria-hidden", "true");
        ov.innerHTML = `<div class="dropzone-card"><span class="dropzone-glyph"></span><strong>Drop 16:9 image to upload and attach</strong><span class="mono">${zone === "chat" ? "Saved to the media library and pinned to this chat" : "PNG, JPG or WEBP · 1 image per X post"}</span></div>`;
        el.appendChild(ov);
      }
      return ov;
    };
    const disarm = () => {
      depth = 0;
      el.classList.remove("is-drop-armed");
      const ov = el.querySelector(":scope > .dropzone-overlay");
      if (ov) ov.remove();
    };
    el.addEventListener("dragenter", (e) => {
      if (!dragHasFiles(e) || !armed()) return;
      e.preventDefault();
      depth += 1;
      overlay();
      el.classList.add("is-drop-armed");
    });
    el.addEventListener("dragover", (e) => {
      if (!dragHasFiles(e) || !armed()) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    });
    el.addEventListener("dragleave", (e) => {
      if (!dragHasFiles(e)) return;
      depth = Math.max(0, depth - 1);
      if (!depth) disarm();
    });
    el.addEventListener("drop", (e) => {
      if (!dragHasFiles(e) || !armed()) return;
      e.preventDefault();
      e.stopPropagation();
      disarm();
      const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
      if (!files.length) return;
      if (files.length > 1) showToast("1 image per X post: using the first file only.");
      handleImageDrop(files[0], zone, e);
    });
  }

  /* v32 REQ-21: A6 Approval Rail (never approves, queues or ships) lives in js/approval-rail.js. */
  const {
    railSocialBuckets, nodVerifications, renderApprovalBadge, renderApprovalRail, fetchRailComms,
    railMaybeRefreshSources, openApprovalRail, closeApprovalRail, toggleApprovalRail, railOpenItem,
    railAction, bindApprovalRailEvents,
  } = createApprovalRail({
    state, $, esc, api, clip, relAge, showToast, telemetryStore, parseThreadMeta, draftBody, switchPage,
    loadComms, loadNodVerifications, loadSocial, socialEditing, refreshStatus, dock,
    closeTimelineDrawer: (...a) => closeTimelineDrawer(...a),
  });

  /* ---------- Event wiring for all v17 panels ---------- */
  function bindGlassPanelEvents() {
    // A6 rail (js/approval-rail.js)
    bindApprovalRailEvents();

    // A7 Ask buttons (delegated, works on every re-render)
    document.addEventListener("click", (e) => {
      const ask = e.target.closest("[data-ask]");
      if (!ask) return;
      e.preventDefault();
      e.stopPropagation();
      handleAskClick(ask);
    });

    // A1 dock toggle, pane actions, picker and editor
    const dockBtn = $("btn-chat-dock");
    if (dockBtn) {
      dockBtn.addEventListener("click", () => {
        if (state.studioDocked && dock.dirty && !window.confirm("Undock and discard unsaved edits in the docked draft?")) return;
        setStudioDocked(!state.studioDocked);
      });
    }
    const pane = $("studio-dock");
    if (pane) {
      pane.addEventListener("click", (e) => {
        const b = e.target.closest("[data-dock-action]");
        if (b && !b.disabled) dockAction(b.getAttribute("data-dock-action"), b);
      });
      pane.addEventListener("change", async (e) => {
        if (e.target.id === "dock-post-select") {
          const next = e.target.value;
          if (dock.dirty && !window.confirm("Discard unsaved edits in the docked draft?")) {
            e.target.value = dock.itemId;
            return;
          }
          dock.itemId = next;
          dock.dirty = false;
          renderStudioDock(true);
        } else if (e.target.id === "dock-media-select") {
          const it = dockItem();
          if (!it) return;
          if (e.target.value && it.media_path && it.media_path !== e.target.value
            && !window.confirm("X posts carry 1 image. Replace the current image?")) {
            e.target.value = it.media_path;
            return;
          }
          const ed = $("dock-editor");
          const r = await api(`/api/social/${encodeURIComponent(it.id)}/save-reply`, {
            method: "POST",
            body: { user_reply: ed ? ed.value : draftBody(it), media_path: e.target.value },
          });
          if (r.ok) {
            markDockDirty(false);
            await loadSocial();
          } else {
            showToast((r.data && r.data.message) || "Could not change the image", true);
          }
        }
      });
      pane.addEventListener("input", (e) => {
        if (e.target.id !== "dock-editor") return;
        markDockDirty(true);
        dockCharUpdate();
        queueDockPreflight();
      });
    }
    try {
      if (localStorage.getItem("cavalier.dockStudio") === "1") setStudioDocked(true);
    } catch (_) {}

    bindStudioV25Overlays();
    // A1 apply diff modal
    if ($("btn-apply-confirm")) $("btn-apply-confirm").addEventListener("click", confirmApplyDiff);
    if ($("btn-apply-cancel")) $("btn-apply-cancel").addEventListener("click", () => closeApplyDiff());
    const modal = $("apply-diff-modal");
    if (modal) {
      modal.addEventListener("mousedown", (e) => {
        if (e.target === modal) {
          e.preventDefault();
          closeApplyDiff();
        }
      });
    }

    // C2 dropzones: Studio workbench (Studio tab only), docked pane, Chat stage
    bindDropzone($("social-workbench"), "studio", () => state.authenticated && state.socialTab === "studio" && Boolean(document.querySelector("#social-workbench [data-node-id]")));
    bindDropzone($("studio-dock"), "dock", () => state.authenticated && state.studioDocked && Boolean(dockItem()));
    bindDropzone($("chat-stage"), "chat", () => state.authenticated);
    // Never let a stray file drop navigate the cockpit away.
    window.addEventListener("dragover", (e) => { if (dragHasFiles(e)) e.preventDefault(); });
    window.addEventListener("drop", (e) => { if (dragHasFiles(e)) e.preventDefault(); });
  }

  function bindEvents() {
    // PIN keypad
    let lastTouchKeyTs = 0;
    $("pin-keypad").addEventListener("touchend", (e) => {
      const btn = e.target.closest("[data-key]");
      if (!btn) return;
      e.preventDefault();
      lastTouchKeyTs = Date.now();
      handlePinKey(btn.dataset.key);
    }, { passive: false });
    $("pin-keypad").addEventListener("click", (e) => {
      if (Date.now() - lastTouchKeyTs < 400) return;
      const btn = e.target.closest("[data-key]");
      if (btn) handlePinKey(btn.dataset.key);
    });

    // Global keyboard (PIN gate, palette, HUD, 1-7 bay keys, Social keys)
    window.addEventListener("keydown", (e) => {
      if (!state.authenticated) {
        if (/^\d$/.test(e.key)) {
          e.preventDefault();
          handlePinKey(e.key);
        } else if (e.key === "Backspace") {
          e.preventDefault();
          state.pinBuffer = state.pinBuffer.slice(0, -1);
          renderPinSlots(false);
        } else if (e.key === "Escape") {
          e.preventDefault();
          handlePinKey("CLR");
        } else if (e.key === "Enter") {
          e.preventDefault();
          handlePinKey("ENT");
        }
        return;
      }

      handleAuthedKeydown(e);
    });

    // Softkeys
    bindSocialEvents();
    bindPaletteEvents();
    bindChatLogActions();
    $("softkey-nav").addEventListener("click", (e) => {
      const btn = e.target.closest(".softkey");
      if (!btn) return;
      // v53 unified 5-bay nav: Chat | Social | Projects | Fleet | Deck
      const mtab = btn.dataset.mobileTab;
      if (mtab === "deck") { deckOverview.open(); return; }
      if (mtab === "projects") {
        dismissBriefOverlay();
        state.appsDockTab = "projects";
        switchPage("apps");
        openAppsTab("projects");
        const bc = $("mc-bc-cur"); if (bc) bc.textContent = "Projects Board";
        return;
      }
      if (mtab === "deck-bay") {
        dismissBriefOverlay();
        state.appsDockTab = "deck-bay";
        switchPage("apps");
        openAppsTab("integrations");
        const bc = $("mc-bc-cur"); if (bc) bc.textContent = "Apps & Ecosystem";
        return;
      }
      if (btn.dataset.page) switchPage(btn.dataset.page);
    });
    // v19 family sub-views: Social > GitHub / Comms, Apps > Connected | Runs | Memory.
    document.addEventListener("click", (e) => {
      const fam = e.target.closest("[data-family-page]");
      if (fam) {
        switchPage(fam.getAttribute("data-family-page"));
        return;
      }
      const jump = e.target.closest("[data-social-jump]");
      if (jump) openSocialTab(jump.getAttribute("data-social-jump"));
    });
    if ($("rail-x-pulse")) $("rail-x-pulse").addEventListener("click", () => switchPage("social"));
    if ($("rail-sync-pulse")) $("rail-sync-pulse").addEventListener("click", () => openTimelineDrawer());
    if ($("btn-rail-palette")) $("btn-rail-palette").addEventListener("click", () => openPalette());
    if ($("btn-mc-search")) $("btn-mc-search").addEventListener("click", () => openPalette());
    if ($("btn-mc-brief")) $("btn-mc-brief").addEventListener("click", () => {
      const b = document.getElementById("btn-daily-brief") || document.getElementById("btn-brief-morning");
      if (b) b.click();
      else { switchPage("chat"); showToast("Opening Agent Chat for briefing."); }
    });
    document.querySelectorAll("[data-mc-jump]").forEach((btn) => {
      btn.addEventListener("click", () => {
        dismissBriefOverlay();
        const tgt = btn.getAttribute("data-mc-jump");
        switchPage("social");
        if (tgt === "metrics") {
          if (socialHub && socialHub.setPlatform) socialHub.setPlatform("metrics");
        } else {
          if (socialHub && socialHub.setPlatform) socialHub.setPlatform("x");
          state.socialTab = tgt;
          renderSocial();
        }
      });
    });
    document.querySelectorAll("[data-kpi-tab]").forEach((card) => {
      card.addEventListener("click", () => {
        const tgt = card.getAttribute("data-kpi-tab");
        if (socialHub && socialHub.setPlatform) socialHub.setPlatform("x");
        state.socialTab = tgt;
        renderSocial();
      });
    });
    const palKbd = $("rail-palette-kbd");
    if (palKbd && !/Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || "")) palKbd.textContent = "Ctrl K";

    // Top controls
    $("btn-halt").addEventListener("click", () => toggleHalt());
    $("btn-halt-release").addEventListener("click", () => toggleHalt(false));
    $("btn-lock").addEventListener("click", async () => {
      await api("/api/auth/lock", { method: "POST", body: {} });
      enterLockedState("MFD LOCKED BY OPERATOR", true);
    });

    // COMMS filters & actions
    $("comms-filters").addEventListener("click", (e) => {
      const btn = e.target.closest(".filter-tab");
      if (!btn) return;
      state.commsFilter = btn.dataset.status;
      $("comms-filters").querySelectorAll(".filter-tab").forEach((t) => t.classList.toggle("is-active", t === btn));
      loadComms();
    });
    $("comms-mobile-back").addEventListener("click", () => {
      $("comms-split").classList.remove("mobile-inspecting");
    });
    $("act-approve").addEventListener("click", () => handleCommsAction("approve"));
    $("act-edit").addEventListener("click", () => handleCommsAction("edit"));
    $("act-hold").addEventListener("click", () => handleCommsAction("hold"));
    $("act-dismiss").addEventListener("click", () => handleCommsAction("dismiss"));

    // DISPATCH composer
    const debouncedDispPf = () => {
      clearTimeout(state.preflightTimers.dispatch);
      state.preflightTimers.dispatch = setTimeout(runDispatchPreflight, 150);
    };
    $("disp-body").addEventListener("input", debouncedDispPf);
    $("disp-platform").addEventListener("change", runDispatchPreflight);
    $("disp-context").addEventListener("change", runDispatchPreflight);
    $("disp-attachments").addEventListener("input", debouncedDispPf);
    $("disp-aspect").addEventListener("change", runDispatchPreflight);
    $("btn-ai-draft").addEventListener("click", draftWithCavalier);
    $("btn-stage-dispatch").addEventListener("click", stageDispatch);
    $("btn-clear-dispatch").addEventListener("click", () => {
      $("disp-body").value = "";
      $("disp-attachments").value = "";
      $("disp-ai-prompt").value = "";
      $("disp-ai-meta").classList.add("hidden");
      runDispatchPreflight();
    });

    // SYSTEM
    $("btn-sys-refresh").addEventListener("click", () => loadSystem(true));
    if ($("btn-fleet-snapshot")) $("btn-fleet-snapshot").addEventListener("click", () => copyFleetSnapshot());
    document.querySelectorAll("[data-fleet-view]").forEach((b) => {
      b.addEventListener("click", () => setFleetView(b.getAttribute("data-fleet-view")));
    });
  
    // v4 Submode switchers (Runs & Apps)
    const runsNav = $("runs-submodes");
    if (runsNav) {
      runsNav.addEventListener("click", (e) => {
        const b = e.target.closest("[data-runs-tab]");
        if (!b) return;
        const tab = b.getAttribute("data-runs-tab");
        runsNav.querySelectorAll("[data-runs-tab]").forEach((x) => x.classList.toggle("is-active", x === b));
        document.querySelectorAll("[data-runs-panel]").forEach((p) => p.classList.toggle("is-active", p.getAttribute("data-runs-panel") === tab));
        if (tab === "cli") { if (cliAgentsPanel) cliAgentsPanel.refresh(); }
        else if (tab !== "compose") loadNodRuns();
      });
    }
    const appsNav = $("apps-submodes");
    if (appsNav) {
      appsNav.addEventListener("click", (e) => {
        const b = e.target.closest("[data-apps-tab]");
        if (!b) return;
        const tab = b.getAttribute("data-apps-tab");
        appsNav.querySelectorAll("[data-apps-tab]").forEach((x) => x.classList.toggle("is-active", x === b));
        document.querySelectorAll("[data-apps-panel]").forEach((p) => p.classList.toggle("is-active", p.getAttribute("data-apps-panel") === tab));
      });
    }

    // Clear Onboarding Samples
    if ($("btn-clear-samples")) {
      $("btn-clear-samples").addEventListener("click", async () => {
        const { ok, data } = await api("/api/comms/clear-samples", { method: "POST", body: {} });
        if (ok) {
          showToast(`Removed ${data.deleted || 0} onboarding samples`);
          state.selectedCommsId = null;
          loadComms();
          refreshStatus(true);
        }
      });
    }

    // Schedule cron presets & create form
    document.querySelectorAll("[data-cron]").forEach((b) => {
      b.addEventListener("click", () => {
        if ($("sched-cron")) $("sched-cron").value = b.getAttribute("data-cron");
      });
    });
    if ($("sched-create-form")) {
      $("sched-create-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
        const { ok, data } = await api("/api/nod/schedules", {
          method: "POST",
          body: {
            kind: "recurring",
            title: $("sched-title").value.trim(),
            cron: $("sched-cron").value.trim(),
            prompt: $("sched-prompt").value.trim(),
            timeZone: tz,
          },
        });
        if (ok) {
          showToast("Schedule created in Nod");
          $("sched-title").value = "";
          $("sched-prompt").value = "";
          loadNodRuns();
        } else {
          showToast((data && (data.message || data.error)) || "Failed to create schedule", true);
        }
      });
    }
    if ($("btn-sched-refresh")) $("btn-sched-refresh").addEventListener("click", loadNodRuns);
    if ($("btn-tasks-refresh")) $("btn-tasks-refresh").addEventListener("click", loadNodRuns);
    if ($("btn-apps-refresh")) $("btn-apps-refresh").addEventListener("click", () => { loadNodWorkspace(); loadAppsDeck(true); });
    bindAppsDeckEvents();
    const ghManage = $("btn-gh-manage-social");
    if (ghManage) ghManage.addEventListener("click", () => {
      socialHub.setPlatform("github");
      switchPage("social");
    });
    bindDebriefEvents();
    // CHAT
    bindChatEvents();
    // MEMORY
    bindMemoryEvents();

    // Add MCP Server to Nod
    if ($("mcp-add-form")) {
      $("mcp-add-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const { ok, data } = await api("/api/nod/apps/mcp", {
          method: "POST",
          body: {
            name: $("mcp-name").value.trim(),
            endpoint: $("mcp-url").value.trim(),
            auth: $("mcp-auth").value,
          },
        });
        if (ok) {
          showToast("MCP server registered in Nod");
          $("mcp-name").value = "";
          $("mcp-url").value = "";
          loadNodWorkspace();
        } else {
          showToast((data && (data.message || data.error)) || "Could not register MCP server", true);
        }
      });
    }

    // Store Encrypted Vault Login
    if ($("vault-add-form")) {
      $("vault-add-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const { ok, data } = await api("/api/nod/vault", {
          method: "POST",
          body: {
            kind: "login",
            label: $("vault-label").value.trim(),
            origin: $("vault-origin").value.trim(),
            username: $("vault-user").value.trim(),
            password: $("vault-pass").value,
          },
        });
        $("vault-pass").value = "";
        if (ok) {
          showToast("Stored in Nod encrypted vault");
          $("vault-label").value = "";
          $("vault-origin").value = "";
          $("vault-user").value = "";
          loadNodWorkspace();
        } else {
          showToast((data && (data.message || data.error)) || "Vault save failed", true);
        }
      });
    }

    // Save Nod Autonomy / Quiet Hours Preferences
    if ($("prefs-form")) {
      $("prefs-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const { ok, data } = await api("/api/nod/preferences", {
          method: "PATCH",
          body: {
            proactivePaused: $("pref-proactive-paused").checked,
            quietHoursEnabled: $("pref-quiet-hours").checked,
            quietStart: $("pref-quiet-start").value.trim() || "22:00",
            quietEnd: $("pref-quiet-end").value.trim() || "08:00",
            rules: $("pref-rules").value,
          },
        });
        showToast(ok ? "Nod preferences saved" : ((data && data.message) || "Save failed"), !ok);
        if (ok) loadNodWorkspace();
      });
    }

  }

  /* ============================================================
   * v18 SLICE 2: LIVE STREAM, MISSION TICKER + TIMELINE, ALERTS
   * F1: GET /api/stream feeds telemetryStore ("status", "timeline").
   *     Each server cycle closes cleanly at ~22s with retry 2500, so
   *     EventSource reconnects before Beacon's 30s proxy timeout.
   *     The 8s /api/status poller only runs while the stream is unhealthy.
   * A3: ticker and drawer render from the "timeline" store key only.
   * C1: opt-in alerts from real count deltas, quiet hours respected,
   *     title plus category or handle only, never draft text.
   * ============================================================ */
  const LIVE_STALE_MS = 15000;  // no frame for this long means the stream is not healthy
  const LIVE_GRACE_MS = 7000;   // planned cycle reconnects land well inside this
  const LIVE_RETRY_MS = 30000;  // retry the stream after falling back to polling
  const live = { es: null, mode: "off", lastFrameAt: 0, graceTimer: null, retryTimer: null };

  function liveHealthy() {
    return live.mode === "live" && Date.now() - live.lastFrameAt < LIVE_STALE_MS;
  }

  function setLiveMode(mode) {
    if (live.mode === mode) return;
    live.mode = mode;
    renderSyncReadout();
    renderTicker();
    if (timeline.open) renderTimelineSub();
  }

  function liveFrame() {
    live.lastFrameAt = Date.now();
    clearTimeout(live.graceTimer);
    live.graceTimer = null;
    setLiveMode("live");
  }

  function parseFrame(ev) {
    try { return JSON.parse(ev.data); } catch (_) { return null; }
  }

  function startLiveStream() {
    clearTimeout(live.retryTimer);
    live.retryTimer = null;
    if (!state.authenticated || document.hidden || live.es) return;
    if (typeof window.EventSource !== "function") {
      setLiveMode("poll");
      return;
    }
    let es;
    try {
      es = new EventSource("/api/stream");
    } catch (_) {
      fallBackToPoll();
      return;
    }
    live.es = es;
    es.addEventListener("status", (ev) => {
      const data = parseFrame(ev);
      if (!data || typeof data !== "object") return;
      liveFrame();
      state.status = data;
      state.statusFetchedAt = Date.now();
      hydratePersona(data, socialHub && socialHub.getPlaybook ? socialHub.getPlaybook() : null);
      telemetryStore.publish("status", data);
      if (socialHub && socialHub.syncHalt) socialHub.syncHalt();
    });
    es.addEventListener("pulse", (ev) => {
      // The server re-verified an unchanged snapshot just now; carry its fresh probe ages.
      const data = parseFrame(ev);
      liveFrame();
      if (!state.status) return;
      const subs = state.status.subsystems || {};
      const ages = (data && data.ages) || {};
      Object.keys(ages).forEach((k) => {
        if (subs[k] && Number.isFinite(Number(ages[k]))) subs[k].age_secs = Number(ages[k]);
      });
      state.statusFetchedAt = Date.now();
    });
    es.addEventListener("timeline", (ev) => {
      const data = parseFrame(ev);
      liveFrame();
      if (data && Array.isArray(data.items)) mergeTimeline(data.items, false);
    });
    // v41 REQ-31: Cavalier's Live HUD Director (presentational only), pushed the moment it lands.
    es.addEventListener("hud_directive", (ev) => {
      const data = parseFrame(ev);
      liveFrame();
      if (hudDirector) hudDirector.onFrame(data);
    });
    es.addEventListener("cycle", () => {
      live.lastFrameAt = Date.now();
    });
    es.onerror = () => {
      if (live.es !== es) return;
      if (es.readyState === 2) {
        // CLOSED: locked session or a non-stream reply. Poll instead (a 401 there locks the gate).
        fallBackToPoll();
        return;
      }
      // CONNECTING: the normal end of a ~22s cycle; the browser reconnects after retry 2500.
      if (!live.graceTimer) {
        live.graceTimer = setTimeout(() => {
          live.graceTimer = null;
          if (live.es === es && Date.now() - live.lastFrameAt > LIVE_GRACE_MS) fallBackToPoll();
        }, LIVE_GRACE_MS);
      }
    };
  }

  function stopLiveStream() {
    clearTimeout(live.graceTimer);
    live.graceTimer = null;
    clearTimeout(live.retryTimer);
    live.retryTimer = null;
    if (live.es) {
      try { live.es.close(); } catch (_) {}
      live.es = null;
    }
  }

  function fallBackToPoll() {
    stopLiveStream();
    setLiveMode("poll");
    if (!state.authenticated) return;
    refreshStatus(false);
    live.retryTimer = setTimeout(startLiveStream, LIVE_RETRY_MS);
  }

  function onVisibilityChange() {
    if (!state.authenticated) return;
    if (document.hidden) {
      // Hidden tabs hold no stream; the 8s fallback poller keeps alerts working.
      stopLiveStream();
      setLiveMode("poll");
    } else {
      refreshStatus(false);
      startLiveStream();
      loadTimeline();
    }
  }

  let syncReadoutHtml = "";
  function renderSyncReadout() {
    const el = $("probe-age");
    if (!el) return;
    const dot = $("rail-sync-dot");
    let html = "Sync --s";
    let tone = "off";
    if (state.authenticated && state.status) {
      const elapsed = state.statusFetchedAt ? Math.max(0, Math.floor((Date.now() - state.statusFetchedAt) / 1000)) : 0;
      if (live.mode === "live") {
        html = `<span class="sync-mode is-live" title="Live stream connected">LIVE</span> ${elapsed}s`;
        tone = "ok";
      } else {
        html = `<span class="sync-mode is-poll" title="Polling /api/status every 8s">SYNC</span> ${elapsed}s`;
        tone = "warn";
      }
    }
    if (dot) dot.setAttribute("data-tone", tone);
    if (html === syncReadoutHtml) return;
    syncReadoutHtml = html;
    el.innerHTML = html;
  }

  /* v32 REQ-21: A3 Mission Ticker + Timeline Drawer live in js/timeline.js. */
  const {
    timeline, mergeTimeline, loadTimeline, bayLabel, renderTicker, renderTimelineSub, renderTimelineDrawer,
    refreshTimelineAges, openTimelineDrawer, closeTimelineDrawer, toggleTimelineDrawer, openTimelineItem,
    bindTimelineCoreEvents,
  } = createTimeline({
    state, $, esc, api, relAge, telemetryStore, live, ALL_BAYS, closeApprovalRail, syncAlertsButton,
    railOpenItem, openSocialTab, switchPage,
  });

  /* v33 REQ-22: Deck Overview (g o) lives in js/deck-overview.js and reads F0 only. */
  const deckOverview = createDeckOverview({
    state, $, esc, telemetryStore, relAge, fmtShortEta, fmtClock, spark, fleetNum,
    fleetPoolSummary, studioDraftItems, draftBody, switchPage, openSocialTab,
    openTimelineDrawer, live, api, showToast, openAppsTab,
  });

  /* ---------- C1: quiet-hours-aware browser / PWA alerts ---------- */
  const ALERTS_KEY = "cavalier_alerts_enabled";
  const alerts = { baseline: null };

  function alertsSupported() {
    return typeof window.Notification === "function";
  }

  function alertsPref() {
    try { return localStorage.getItem(ALERTS_KEY) === "1"; } catch (_) { return false; }
  }

  function setAlertsPref(on) {
    try { localStorage.setItem(ALERTS_KEY, on ? "1" : "0"); } catch (_) {}
  }

  function alertsEnabled() {
    return alertsSupported() && Notification.permission === "granted" && alertsPref();
  }

  function syncAlertsButton() {
    const b = $("btn-alerts-toggle");
    if (!b) return;
    const on = alertsEnabled();
    b.textContent = `Alerts: ${on ? "ON" : "OFF"}`;
    b.setAttribute("aria-pressed", String(on));
    if (!alertsSupported()) b.title = "This browser does not support notifications";
    else if (Notification.permission === "denied") b.title = "Notifications are blocked for this site in browser settings";
    else b.title = "Browser alerts for new mentions, shipped posts, Comms approvals and HALT. Silent during Newfoundland quiet hours.";
  }

  async function toggleAlerts() {
    if (!alertsSupported()) {
      showToast("This browser does not support notifications.", true);
      syncAlertsButton();
      return;
    }
    if (alertsEnabled()) {
      setAlertsPref(false);
      syncAlertsButton();
      showToast("Alerts off.");
      return;
    }
    let perm = Notification.permission;
    if (perm === "default") {
      try { perm = await Notification.requestPermission(); } catch (_) { perm = Notification.permission; }
    }
    if (perm !== "granted") {
      setAlertsPref(false);
      syncAlertsButton();
      showToast("Notifications are blocked for this site. Allow them in browser settings to turn Alerts on.", true);
      return;
    }
    setAlertsPref(true);
    syncAlertsButton();
    const nl = state.status && state.status.nl;
    showToast(nl && nl.awake === false
      ? `Alerts on. Quiet hours now, alerts resume after ${nl.wake_nl || "wake"}.`
      : "Alerts on: new mentions, shipped posts, Comms approvals and HALT.");
  }

  function alertSnapshot(st) {
    const sc = st.social_counts;
    return {
      inbox: sc ? Number(sc.inbox || 0) : null,
      shipped: sc ? Number(sc.shipped || 0) : null,
      pending: st.pending_comms !== undefined ? Number(st.pending_comms || 0) : null,
      halted: Boolean(st.halted),
    };
  }

  function recentMentionHandle() {
    const m = timeline.items.find((i) => i.id.startsWith("mention-"));
    if (!m) return "";
    const t = Date.parse(m.ts || "");
    if (Number.isNaN(t) || Date.now() - t > 10 * 60 * 1000) return "";
    const hit = /(@[A-Za-z0-9_]{1,30})/.exec(m.title || "");
    return hit ? hit[1] : "";
  }

  function fireAlert(title, body, tag) {
    // Privacy-safe by construction: title plus category or handle only.
    const opts = { body, tag, icon: "/icon.svg", badge: "/icon.svg", renotify: true, data: { url: "/" } };
    const plain = () => {
      try {
        const n = new Notification(title, opts);
        n.onclick = () => { window.focus(); n.close(); };
      } catch (_) {}
    };
    if (navigator.serviceWorker && navigator.serviceWorker.getRegistration) {
      navigator.serviceWorker.getRegistration()
        .then((reg) => (reg && reg.showNotification ? reg.showNotification(title, opts) : plain()))
        .catch(plain);
    } else {
      plain();
    }
  }

  function checkAlerts(st) {
    if (!st || typeof st !== "object") return;
    const cur = alertSnapshot(st);
    const prev = alerts.baseline || {};
    // Keep the last known value for fields this snapshot does not carry (e.g. /api/system status).
    const merged = {
      inbox: cur.inbox !== null ? cur.inbox : (prev.inbox ?? null),
      shipped: cur.shipped !== null ? cur.shipped : (prev.shipped ?? null),
      pending: cur.pending !== null ? cur.pending : (prev.pending ?? null),
      halted: cur.halted,
    };
    const hadBaseline = Boolean(alerts.baseline);
    alerts.baseline = merged;
    if (!hadBaseline || !alertsEnabled()) return;
    if (st.nl && st.nl.awake === false) return; // Newfoundland quiet hours
    if (merged.halted && !prev.halted) fireAlert("Cavalier: HALT engaged", "Safety: approvals and dispatch blocked", "cavalier-halt");
    if (cur.inbox !== null && prev.inbox !== null && prev.inbox !== undefined && cur.inbox > prev.inbox) {
      const n = cur.inbox - prev.inbox;
      const handle = n === 1 ? recentMentionHandle() : "";
      fireAlert("Cavalier: new @mention", handle ? `Social Inbox: ${handle}` : `Social Inbox: ${n} new`, "cavalier-mention");
    }
    if (cur.shipped !== null && prev.shipped !== null && prev.shipped !== undefined && cur.shipped > prev.shipped) {
      fireAlert("Cavalier: post shipped", "Social: shipped to X", "cavalier-shipped");
    }
    if (cur.pending !== null && prev.pending !== null && prev.pending !== undefined && cur.pending > prev.pending) {
      const n = cur.pending - prev.pending;
      fireAlert("Cavalier: approval needed", `Comms: ${n} new item${n === 1 ? "" : "s"} waiting`, "cavalier-comms");
    }
  }

  function bindTimelineEvents() {
    const on = (id, fn) => {
      const el = $(id);
      if (el) el.addEventListener("click", fn);
    };
    bindTimelineCoreEvents();
    on("btn-alerts-toggle", () => toggleAlerts());
    document.addEventListener("visibilitychange", onVisibilityChange);
    syncAlertsButton();
  }

  async function init() {
    initTheme();
    wireTelemetrySubscriptions();
    initSpatialMode();
    initRailCompact();
    bindEvents();
    bindGlassPanelEvents();
    bindTimelineEvents();
    deckOverview.bind();
    mediaLightbox.bind();
    holoDeck = createHoloDeck({
      state, $, esc, telemetryStore, subscribe, switchPage, openSocialTab, submitChatPrompt,
      openPalette, openShortcutHud, deckOverview, toggleApprovalRail, setCockpitTheme, THEMES,
      getActiveTheme: () => activeTheme, showToast, studioDraftItems, draftBody, parseThreadMeta,
      mediaUrlForPath, spatial, onHoloChange, prefersReducedMotion, relAge, projectMorningBrief,
      api, openAppsTab,
    });
    holoDeck.bind();
    cliAgentsPanel = createCliAgentsPanel({ state, $, esc, api, showToast, switchPage });
    cliAgentsPanel.bind();
    hudDirector = createHudDirector({
      state, $, esc, api, switchPage, openSocialTab, deckOverview, getHolo: () => holoDeck, mediaLightbox,
      selectFleetNode, getFleetSelected: () => fleetMap.selected, showToast, prefersReducedMotion,
    });
    hudDirector.bind();
    /* v50: kinetic transition overlay + cursor-tracking specular rim (presentation only). */
    try { createHudKinetics({ prefersReducedMotion }).bind(); } catch (e) { console.warn("hud kinetics", e); }
    /* v42 REQ-32: Concept 3 handheld glass HUD (phone only; CSS hides every hook on desktop). */
    try { createMobileGlass({ $, esc, telemetryStore, switchPage, sparkStore, sparklineSvg }).bind(); } catch (e) { console.warn("mobile glass", e); }
    startClock();
    if ("serviceWorker" in navigator) {
      /* v49: ask the browser to re-check /sw.js right away so iPhone Safari / the installed PWA
       * picks up a new build without waiting a day. If an older worker was already controlling
       * this page, reload exactly once when the new one takes over (flag-guarded, never loops),
       * and never while the operator has an unsent draft in the composer. */
      const hadController = Boolean(navigator.serviceWorker.controller);
      let swReloaded = false;
      navigator.serviceWorker.addEventListener("controllerchange", () => {
        if (!hadController || swReloaded) return;
        swReloaded = true;
        const draft = $("chat-input");
        if (draft && String(draft.value || "").trim()) {
          showToast("Cavalier updated. Reload when convenient to finish the upgrade.");
          return;
        }
        try { window.location.reload(); } catch (_) {}
      });
      navigator.serviceWorker.register("/sw.js")
        .then((reg) => { if (reg && typeof reg.update === "function") reg.update().catch(() => {}); })
        .catch(() => {});
    }
    try {
      const { ok, data } = await api("/api/auth/status");
      if (ok && data.pin_length) state.pinLength = data.pin_length;
      if (ok && data.authenticated) {
        state.authenticated = true;
        revealDeck(false);
        await bootAuthenticatedMFD();
      } else {
        enterLockedState("ENTER 6-DIGIT OPERATOR PIN");
      }
    } catch (_) {
      enterLockedState("ENTER 6-DIGIT OPERATOR PIN");
    }
  }

  init();
})();
