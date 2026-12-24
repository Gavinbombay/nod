import { initAgentView } from "./agent-view.js";
import { api, connectEventStream } from "./api.js";
import { initApprovalsDrawer } from "./approvals-drawer.js";
import { openCommandPalette } from "./command-palette.js";
import { initEngageDesk } from "./engage-desk.js";
import { initOpsView } from "./ops-view.js";
import { bindGlobalShortcuts, openShortcutsModal } from "./shortcuts.js";
import { applyTheme, emit, on, setHaltState, setWorkspace, store, updatePersonaFromData } from "./store.js";
import { initStudioView } from "./studio-view.js";
import { fmtCountdown, initials, toast } from "./util.js";

const pinGate = document.getElementById("pin-gate");
const pinDots = document.getElementById("pin-dots");
const pinError = document.getElementById("pin-error");
const pinLockout = document.getElementById("pin-lockout");
const appShell = document.getElementById("app-shell");
const leftRail = document.getElementById("left-rail");
const drawerEl = document.getElementById("approvals-drawer");

let pinBuf = "";
let unlocking = false;
let lockoutTimer = null;
let overrideTimer = null;
let overrideSecs = 0;
let stopStream = null;
let engageCtrl = null;
let studioCtrl = null;
let agentCtrl = null;
let opsCtrl = null;
let approvalsCtrl = null;

function renderPinDots() {
  const len = Math.max(4, Math.min(8, Number(store.pinLength) || 6));
  pinDots.innerHTML = Array.from({ length: len }, (_, i) => `<span class="pin-dot ${i < pinBuf.length ? "is-filled" : ""}"></span>`).join("");
}

function setPinLockout(seconds) {
  clearInterval(lockoutTimer);
  let left = Math.max(0, Math.floor(seconds));
  const keys = pinGate.querySelectorAll(".pin-key");
  if (!left) { pinLockout.hidden = true; keys.forEach((k) => { k.disabled = false; }); return; }
  keys.forEach((k) => { k.disabled = true; });
  pinLockout.hidden = false;
  pinLockout.textContent = `Locked out. Retry in ${fmtCountdown(left)}.`;
  lockoutTimer = setInterval(() => {
    left--;
    if (left <= 0) {
      clearInterval(lockoutTimer);
      pinLockout.hidden = true;
      keys.forEach((k) => { k.disabled = false; });
    } else {
      pinLockout.textContent = `Locked out. Retry in ${fmtCountdown(left)}.`;
    }
  }, 1000);
}

function formatPinError(data) {
  if (data?.message) return String(data.message);
  if (data?.error === "pin_not_configured") return "Operator PIN is not configured on server.";
  if (data?.error === "locked_out") return "Too many attempts. Locked out.";
  return "Invalid PIN.";
}

async function submitPin() {
  if (unlocking || !pinBuf.length) return;
  unlocking = true;
  pinError.hidden = true;
  const attempt = pinBuf;
  const submitBtn = document.getElementById("btn-pin-submit");
  if (submitBtn) submitBtn.disabled = true;
  try {
    const res = await api("/api/auth/unlock", { method: "POST", body: { pin: attempt }, ignoreAuth: true });
    pinBuf = "";
    renderPinDots();
    if (!res.ok || !(res.data?.unlocked || res.data?.authenticated)) {
      pinError.textContent = formatPinError(res.data);
      pinError.hidden = false;
      const rem = res.data?.lockout_remaining ?? res.data?.retry_after_secs;
      if (rem) setPinLockout(rem);
      return;
    }
    await enterUnlocked();
  } finally {
    unlocking = false;
    if (submitBtn) submitBtn.disabled = false;
  }
}

function showLocked(msg = "") {
  store.authenticated = false;
  if (stopStream) { stopStream(); stopStream = null; }
  appShell.hidden = true;
  pinGate.hidden = false;
  pinBuf = "";
  renderPinDots();
  if (msg) { pinError.textContent = msg; pinError.hidden = false; }
  else pinError.hidden = true;
}

function paintPersona() {
  const name = store.persona.displayName || "Operator";
  const handle = store.persona.handle || "";
  document.getElementById("rail-display-name").textContent = name;
  document.getElementById("rail-handle").textContent = handle;
  document.getElementById("rail-avatar").textContent = initials(name || handle);
}

function paintHalt() {
  const banner = document.getElementById("halt-banner");
  const text = document.getElementById("halt-banner-text");
  const btn = document.getElementById("btn-halt");
  banner.hidden = !store.halted;
  if (store.halted) {
    text.textContent = store.haltReason || "HALT active. Outbound mutations and publishing are locked.";
    btn.classList.add("is-active");
    btn.textContent = "HALTED";
  } else {
    btn.classList.remove("is-active");
    btn.textContent = "HALT";
  }
}

function paintPacing() {
  const st = store.socialStatus || {};
  const ov = st.window_override || {};
  const pip = document.getElementById("pacing-pip");
  const label = document.getElementById("pacing-label");
  const delta = document.getElementById("pacing-delta");
  const ovEl = document.getElementById("pacing-override");

  const awake = Boolean(st.nl?.awake ?? st.window_active ?? true);
  const armed = Boolean(st.shaker_armed);
  pip.className = `pip ${store.halted ? "pip-danger" : (armed && (awake || ov.active) ? "pip-ok" : "pip-warn")}`;
  const fullTxt = store.halted ? "Halted" : (awake ? "Shaker Active" : "Sleeping");
  const shortTxt = store.halted ? "Halted" : (awake ? "Active" : "Sleep");
  label.innerHTML = `<span class="pacing-text-full">${fullTxt}</span><span class="pacing-text-short">${shortTxt}</span>`;
  delta.textContent = st.next_delta_secs ? fmtCountdown(st.next_delta_secs) : "";

  clearInterval(overrideTimer);
  overrideSecs = Math.max(0, Math.floor(Number(ov.remaining_seconds ?? ov.remaining_secs ?? 0)));
  if (ov.active && overrideSecs > 0) {
    ovEl.hidden = false;
    ovEl.textContent = `OVR ${fmtCountdown(overrideSecs)}`;
    overrideTimer = setInterval(() => {
      overrideSecs--;
      if (overrideSecs <= 0) { clearInterval(overrideTimer); ovEl.hidden = true; refreshStatus(); }
      else ovEl.textContent = `OVR ${fmtCountdown(overrideSecs)}`;
    }, 1000);
  } else {
    ovEl.hidden = true;
  }
}

function paintBadges() {
  const b = store.badges || {};
  const eng = (b.inbox || 0) + (b.scout || 0);
  const engEl = document.getElementById("rail-badge-engage");
  engEl.hidden = !eng;
  engEl.textContent = String(eng);
  const stuEl = document.getElementById("rail-badge-studio");
  stuEl.hidden = !(b.studio || 0);
  stuEl.textContent = String(b.studio || 0);
}

async function refreshStatus() {
  const [stRes, socRes, pbRes] = await Promise.all([
    api("/api/status"),
    api("/api/social/status"),
    api("/api/social/playbook")
  ]);

  if (stRes.ok && stRes.data) {
    store.status = stRes.data;
    const cart = stRes.data.active_cartridge || stRes.data.model || "";
    if (cart) {
      store.activeCartridge = cart;
      document.getElementById("model-pill-label").textContent = cart;
      document.getElementById("model-pip").className = cart === "Unavailable" ? "pip pip-warn" : "pip pip-ok";
    }
    setHaltState(Boolean(stRes.data.halted), stRes.data.halt_reason || "");
  }

  if (socRes.ok && socRes.data) {
    store.socialStatus = socRes.data;
    if (socRes.data.counts) { store.badges = { ...store.badges, ...socRes.data.counts }; paintBadges(); }
  }

  if (pbRes.ok && pbRes.data) store.playbook = pbRes.data;
  updatePersonaFromData(store.status, store.playbook);
  paintPersona();
  paintPacing();
}

function mountWorkspacePanels() {
  if (!engageCtrl) engageCtrl = initEngageDesk(document.getElementById("ws-engage"));
  if (!studioCtrl) studioCtrl = initStudioView(document.getElementById("ws-studio"));
  if (!agentCtrl) agentCtrl = initAgentView(document.getElementById("ws-agent"));
  if (!opsCtrl) opsCtrl = initOpsView(document.getElementById("ws-ops"));
  if (!approvalsCtrl) approvalsCtrl = initApprovalsDrawer(drawerEl);
}

function activateWorkspace(ws) {
  document.querySelectorAll("[data-ws-panel]").forEach((el) => {
    const match = el.getAttribute("data-ws-panel") === ws;
    el.hidden = !match;
    el.classList.toggle("is-active", match);
  });
  document.querySelectorAll("[data-ws]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-ws") === ws);
  });
  if (ws === "engage") engageCtrl?.refresh();
  else if (ws === "studio") studioCtrl?.refresh();
  else if (ws === "agent") agentCtrl?.refresh();
  else if (ws === "ops") opsCtrl?.refresh();
}

async function toggleHalt() {
  const next = !store.halted;
  const res = await api("/api/halt", { method: "POST", body: { halted: next, reason: next ? "Operator engaged HALT" : "" } });
  if (!res.ok) { toast(res.data?.message || "Could not toggle HALT", "danger"); return; }
  setHaltState(Boolean(res.data?.halted ?? next), res.data?.reason || "");
  toast(store.halted ? "HALT engaged. Mutations locked." : "HALT released.", store.halted ? "danger" : "ok");
  refreshStatus();
}

async function toggleOverride() {
  if (store.halted) { toast("Release HALT first.", "warn"); return; }
  const active = Boolean(store.socialStatus?.window_override?.active);
  const res = await api("/api/social/window-override", { method: "POST", body: { enabled: !active, minutes: 120 } });
  if (!res.ok) { toast(res.data?.message || "Override update failed", "danger"); return; }
  toast(!active ? "After-hours override enabled (2h)" : "After-hours override cleared", "ok");
  refreshStatus();
}

function toggleRail() {
  store.railCollapsed = !store.railCollapsed;
  leftRail.classList.toggle("is-collapsed", store.railCollapsed);
  try { localStorage.setItem("cavalier.railCollapsed", store.railCollapsed ? "1" : "0"); } catch {}
}

function toggleApprovals() {
  store.drawerOpen = !store.drawerOpen;
  drawerEl.hidden = !store.drawerOpen;
  if (store.drawerOpen) approvalsCtrl?.refresh();
}

async function enterUnlocked() {
  store.authenticated = true;
  pinGate.hidden = true;
  appShell.hidden = false;
  leftRail.classList.toggle("is-collapsed", store.railCollapsed);
  mountWorkspacePanels();
  await refreshStatus();
  approvalsCtrl?.refresh();
  activateWorkspace(store.workspace);

  if (stopStream) stopStream();
  stopStream = connectEventStream({
    onState: (s) => {
      document.getElementById("sse-pip").className = `pip ${s === "live" ? "pip-ok" : s === "reconnecting" ? "pip-warn" : "pip-danger"}`;
      document.getElementById("sse-label").textContent = s === "live" ? "Live" : s === "reconnecting" ? "Syncing" : "Offline";
    },
    onEvent: (ev) => {
      if (ev?.type === "status") refreshStatus();
      else if (ev?.type === "timeline") emit("approvals:refresh");
    }
  });
}

function bindShellEvents() {
  pinGate.querySelectorAll("[data-pin-key]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const d = btn.getAttribute("data-pin-key");
      const maxLen = Math.max(4, Math.min(8, Number(store.pinLength) || 6));
      if (pinBuf.length >= maxLen) return;
      pinBuf += d;
      renderPinDots();
      if (pinBuf.length >= maxLen) submitPin();
    });
  });

  pinGate.querySelector("[data-pin-action='clear']")?.addEventListener("click", () => { pinBuf = ""; renderPinDots(); });
  pinGate.querySelector("[data-pin-action='back']")?.addEventListener("click", () => { pinBuf = pinBuf.slice(0, -1); renderPinDots(); });
  pinGate.querySelector("[data-pin-action='submit']")?.addEventListener("click", () => { if (pinBuf.length >= 4) submitPin(); });

  document.addEventListener("keydown", (e) => {
    if (store.authenticated || pinGate.hidden) return;
    if (/^\d$/.test(e.key)) {
      const maxLen = Math.max(4, Math.min(8, Number(store.pinLength) || 6));
      if (pinBuf.length < maxLen) {
        pinBuf += e.key;
        renderPinDots();
        if (pinBuf.length >= maxLen) submitPin();
      }
    } else if (e.key === "Backspace") { pinBuf = pinBuf.slice(0, -1); renderPinDots(); }
    else if (e.key === "Enter" && pinBuf.length >= 4) submitPin();
  });

  document.getElementById("btn-rail-toggle")?.addEventListener("click", toggleRail);
  document.getElementById("btn-halt")?.addEventListener("click", toggleHalt);
  document.getElementById("btn-halt-release")?.addEventListener("click", toggleHalt);
  document.getElementById("btn-pacing-pill")?.addEventListener("click", toggleOverride);
  document.getElementById("btn-approvals-toggle")?.addEventListener("click", toggleApprovals);
  document.getElementById("btn-shortcuts")?.addEventListener("click", openShortcutsModal);
  document.getElementById("btn-model-pill")?.addEventListener("click", () => setWorkspace("ops"));
  document.getElementById("btn-palette")?.addEventListener("click", () => openCommandPalette({
    onLock: async () => { await api("/api/auth/lock", { method: "POST" }); showLocked(); },
    onToggleHalt: toggleHalt,
    onToggleApprovals: toggleApprovals,
    onToggleOverride: toggleOverride
  }));

  document.getElementById("btn-lock")?.addEventListener("click", async () => {
    await api("/api/auth/lock", { method: "POST" });
    showLocked();
  });

  const themeBtn = document.getElementById("btn-theme");
  const themeMenu = document.getElementById("theme-popover");
  themeBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    themeMenu.hidden = !themeMenu.hidden;
    themeMenu.querySelectorAll("[data-theme-choice]").forEach((it) => {
      it.classList.toggle("is-active", it.getAttribute("data-theme-choice") === store.theme);
    });
  });
  themeMenu?.querySelectorAll("[data-theme-choice]").forEach((it) => {
    it.addEventListener("click", () => { applyTheme(it.getAttribute("data-theme-choice")); themeMenu.hidden = true; });
  });
  document.addEventListener("click", () => { if (themeMenu && !themeMenu.hidden) themeMenu.hidden = true; });

  document.querySelectorAll("[data-ws]").forEach((btn) => {
    btn.addEventListener("click", () => setWorkspace(btn.getAttribute("data-ws")));
  });

  on("workspace", (ws) => activateWorkspace(ws));
  on("halt", paintHalt);
  on("badges", paintBadges);
  on("approvals:count", (count) => {
    const badge = document.getElementById("approvals-badge");
    badge.hidden = !count;
    badge.textContent = String(count);
  });
  on("auth:required", () => showLocked("Session expired. Re-enter PIN."));

  bindGlobalShortcuts({
    onPalette: () => openCommandPalette({
      onLock: async () => { await api("/api/auth/lock", { method: "POST" }); showLocked(); },
      onToggleHalt: toggleHalt,
      onToggleApprovals: toggleApprovals,
      onToggleOverride: toggleOverride
    }),
    onToggleRail: toggleRail
  });
}

async function boot() {
  applyTheme(store.theme);
  bindShellEvents();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("./sw.js").catch(() => {});
  const st = await api("/api/auth/status", { ignoreAuth: true });
  if (st.ok && st.data) {
    store.pinLength = Math.max(4, Math.min(8, Number(st.data.pin_length) || 6));
    if (st.data.unlocked || st.data.authenticated) { await enterUnlocked(); return; }
  }
  renderPinDots();
  showLocked();
  if (st.ok && st.data?.lockout_remaining) setPinLockout(st.data.lockout_remaining);
}

boot();
