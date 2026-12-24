/* Dynamic Operator Persona Store (v56)
 * Hydrates handle, display_name, github_owner, hf_owner, repeat_targets, and brand_rules
 * strictly from /api/status (data.persona + data.x_bridge) and /api/social/playbook.
 * Safe generic defaults are used when unconfigured.
 */

const DEFAULTS = {
  handle: "@operator",
  display_name: "Operator",
  github_owner: "",
  hf_owner: "",
  repeat_targets: [],
  brand_rules: {},
};

let current = { ...DEFAULTS };
const listeners = new Set();

function cleanHandle(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s.startsWith("@") ? s : `@${s}`;
}

export function getPersona() {
  return current;
}

export function onPersonaChange(fn) {
  if (typeof fn === "function") listeners.add(fn);
  return () => listeners.delete(fn);
}

export function personaInitials(nameOverride) {
  const src = String(nameOverride || current.display_name || current.handle || "OP")
    .trim()
    .replace(/^@+/, "");
  const parts = src.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (src.slice(0, 2) || "OP").toUpperCase();
}

export function hydratePersona(statusData, playbookData) {
  const p = (statusData && statusData.persona) || (playbookData && playbookData.persona) || {};
  const xb = (statusData && statusData.x_bridge) || {};
  const nextHandle = cleanHandle(p.handle || xb.session_handle || current.handle || DEFAULTS.handle) || DEFAULTS.handle;
  const nextName = String(p.display_name || p.displayName || current.display_name || DEFAULTS.display_name).trim() || DEFAULTS.display_name;
  const nextGh = String(p.github_owner || p.githubOwner || current.github_owner || "").trim();
  const nextHf = String(p.hf_owner || p.hfOwner || current.hf_owner || "").trim();
  const rawTargets = (playbookData && Array.isArray(playbookData.repeat_targets))
    ? playbookData.repeat_targets
    : (Array.isArray(p.repeat_targets) ? p.repeat_targets : current.repeat_targets);
  const nextTargets = rawTargets.map(cleanHandle).filter(Boolean);
  const nextRules = (p.brand_rules && typeof p.brand_rules === "object") ? p.brand_rules : current.brand_rules;

  current = {
    handle: nextHandle,
    display_name: nextName,
    github_owner: nextGh,
    hf_owner: nextHf,
    repeat_targets: nextTargets,
    brand_rules: nextRules,
  };

  try { window.__cavalierPersona = current; } catch {}
  applyPersonaToDom();
  listeners.forEach((fn) => {
    try { fn(current); } catch {}
  });
  return current;
}

export function applyPersonaToDom() {
  const p = current;
  const xPillText = document.querySelector("#social-x-pill .soc-chip-text");
  if (xPillText && (!xPillText.textContent || xPillText.textContent === "@operator" || xPillText.dataset.auto === "1")) {
    xPillText.textContent = p.handle;
    xPillText.dataset.auto = "1";
  }
  const syncBtn = document.getElementById("btn-social-sync-live");
  if (syncBtn) syncBtn.title = `Sync live ${p.handle} posts to block duplicates`;
  const dispTarget = document.getElementById("disp-target");
  if (dispTarget && (!dispTarget.value || dispTarget.dataset.auto === "1")) {
    dispTarget.value = p.handle;
    dispTarget.dataset.auto = "1";
  }
  document.querySelectorAll(".deck-owner").forEach((el) => {
    el.textContent = p.github_owner || p.display_name || "GitHub";
  });
  const vaultLbl = document.getElementById("vault-label");
  if (vaultLbl) vaultLbl.placeholder = `Label (e.g. GitHub ${p.github_owner || p.display_name || "Account"})`;
  const railX = document.getElementById("rail-x-pulse");
  if (railX && !railX.dataset.liveTitle) {
    railX.title = `${p.handle} X session. Open Social.`;
  }
}

export function xStatusUrl(handle, statusId) {
  const h = String(handle || current.handle || "operator").trim().replace(/^@+/, "").replace(/[^A-Za-z0-9_]/g, "");
  const sid = String(statusId || "").trim().replace(/[^0-9]/g, "");
  if (!h || !sid) return "";
  return `https://x.com/${h}/status/${sid}`;
}
