import { normHandle } from "./util.js";

const VALID_THEMES = new Set(["obsidian", "slate", "graphite"]);
const VALID_WORKSPACES = new Set(["engage", "studio", "agent", "ops"]);

const savedTheme = (() => {
  try {
    const t = localStorage.getItem("cavalier.theme");
    return VALID_THEMES.has(t) ? t : "obsidian";
  } catch {
    return "obsidian";
  }
})();

const savedRail = (() => {
  try {
    return localStorage.getItem("cavalier.railCollapsed") === "1";
  } catch {
    return false;
  }
})();

export const store = {
  authenticated: false,
  pinLength: 6,
  halted: false,
  haltReason: "",
  theme: savedTheme,
  railCollapsed: savedRail,
  workspace: "engage",
  engageSurface: "x",
  studioFormat: "post",
  opsTab: "fleet",
  drawerOpen: false,
  activeCartridge: "",
  status: null,
  playbook: null,
  persona: {
    handle: "",
    displayName: "Operator",
    repeatTargets: [],
    repeatTargetSet: new Set()
  },
  socialStatus: null,
  approvalsCount: 0,
  badges: { inbox: 0, scout: 0, studio: 0, saved: 0, queued: 0, shipped: 0 },
  studioSeed: null,
  listeners: new Map()
};

const themePaletteMap = {
  obsidian: { accent: "#c89d54", accentSoft: "#ddb56f", rim: "#d4b071", bg: "#0b0c0e" },
  slate: { accent: "#d1a75e", accentSoft: "#e4bf7c", rim: "#d1a75e", bg: "#090d14" },
  graphite: { accent: "#d6a45b", accentSoft: "#e5b977", rim: "#d6a45b", bg: "#121110" }
};

export function on(event, cb) {
  if (!store.listeners.has(event)) store.listeners.set(event, new Set());
  store.listeners.get(event).add(cb);
  return () => store.listeners.get(event)?.delete(cb);
}

export function emit(event, payload) {
  const set = store.listeners.get(event);
  if (!set) return;
  for (const cb of set) {
    try { cb(payload); } catch (err) { console.error(err); }
  }
}

export function applyTheme(theme) {
  const next = VALID_THEMES.has(theme) ? theme : "obsidian";
  store.theme = next;
  document.documentElement.setAttribute("data-theme", next);
  try { localStorage.setItem("cavalier.theme", next); } catch {}
  window.__cavalierTheme = themePaletteMap[next];
  window.dispatchEvent(new CustomEvent("cavalier:theme", { detail: { id: next, palette: themePaletteMap[next] } }));
  emit("theme", next);
}

export function setWorkspace(ws) {
  if (!VALID_WORKSPACES.has(ws)) return;
  store.workspace = ws;
  emit("workspace", ws);
}

export function updatePersonaFromData(statusData, playbookData) {
  const p = (statusData && statusData.persona) || (playbookData && playbookData.persona) || {};
  const handle = String(p.handle || store.persona.handle || "").trim();
  const displayName = String(p.display_name || p.displayName || store.persona.displayName || "Operator").trim();
  const rawList = (playbookData && Array.isArray(playbookData.repeat_targets))
    ? playbookData.repeat_targets
    : (Array.isArray(p.repeat_targets) ? p.repeat_targets : store.persona.repeatTargets);
  const repeatTargets = rawList.map((h) => String(h || "").trim()).filter(Boolean);
  const repeatTargetSet = new Set(repeatTargets.map(normHandle).filter(Boolean));
  store.persona = { handle, displayName, repeatTargets, repeatTargetSet };
  emit("persona", store.persona);
}

export function isRepeatTarget(handle) {
  const n = normHandle(handle);
  return Boolean(n && store.persona.repeatTargetSet.has(n));
}

export function setHaltState(halted, reason = "") {
  store.halted = Boolean(halted);
  store.haltReason = String(reason || "");
  document.body.classList.toggle("is-halted", store.halted);
  emit("halt", { halted: store.halted, reason: store.haltReason });
}
