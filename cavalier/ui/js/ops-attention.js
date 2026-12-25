/* Cavalier Operations & Attention (v70 R6-B Fork B)
 * Read-only view of the Morning Brief "ops" section (GET /api/brief/morning): stale dossiers,
 * pending SHA-256 approvals, quiet NO_REPLY skips, sleeping WoL nodes and the thermal guard.
 * Every item is a 1-tap deep link into Automations or Fleet. Nothing here mutates anything.
 */

const CACHE_MS = 60000;
const FAIL_BACKOFF_MS = 20000;

let cfg = null;
const st = { ops: null, fetchedAt: 0, failedAt: 0, inflight: null, listeners: new Set() };

function num(v) {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

function fmtAge(h) {
  const n = Number(h);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 48) return `${Math.round(n)}h`;
  return `${Math.round(n / 24)}d`;
}

function normalizeOps(raw) {
  if (!raw || typeof raw !== "object") return null;
  const tgRaw = raw.thermal_guard && typeof raw.thermal_guard === "object" ? raw.thermal_guard : {};
  let tgStatus = String(tgRaw.status || "").toLowerCase();
  if (!["ok", "warn", "hot"].includes(tgStatus)) tgStatus = "ok";
  const maxT = tgRaw.max_temp_c != null && Number.isFinite(Number(tgRaw.max_temp_c)) ? Number(tgRaw.max_temp_c) : null;
  return {
    openDossiers: num(raw.open_dossiers_count),
    staged: num(raw.staged_approvals_count),
    stale: Array.isArray(raw.stale_dossiers) ? raw.stale_dossiers.filter((d) => d && d.case_id).slice(0, 10) : [],
    skips: num(raw.quiet_no_reply_skips),
    sleeping: Array.isArray(raw.sleeping_nodes) ? raw.sleeping_nodes.filter((n) => n && n.id).slice(0, 8) : [],
    thermal: {
      status: tgStatus,
      maxTempC: maxT,
      warnC: Number.isFinite(Number(tgRaw.warn_c)) ? Number(tgRaw.warn_c) : 80,
      hotC: Number.isFinite(Number(tgRaw.hot_c)) ? Number(tgRaw.hot_c) : 92,
    },
  };
}

function notify() {
  st.listeners.forEach((fn) => { try { fn(st.ops); } catch {} });
}

export function initOpsAttention(options) {
  cfg = options || null;
}

export function onOpsChange(fn) {
  if (typeof fn === "function") st.listeners.add(fn);
}

export function getOps() {
  return st.ops;
}

export async function loadOps(force = false) {
  if (!cfg || typeof cfg.api !== "function") return null;
  if (cfg.isAuthed && !cfg.isAuthed()) return null;
  const now = Date.now();
  if (!force && st.ops && now - st.fetchedAt < CACHE_MS) return st.ops;
  if (!force && st.failedAt && now - st.failedAt < FAIL_BACKOFF_MS) return st.ops;
  if (st.inflight) return st.inflight;
  st.inflight = (async () => {
    try {
      const res = await cfg.api("/api/brief/morning");
      if (res && res.ok && res.data && res.data.ops) {
        st.ops = normalizeOps(res.data.ops);
        st.fetchedAt = Date.now();
        st.failedAt = 0;
        notify();
      } else {
        st.failedAt = Date.now();
      }
    } catch {
      st.failedAt = Date.now();
    } finally {
      st.inflight = null;
    }
    return st.ops;
  })();
  return st.inflight;
}

function thermalText(t) {
  const lbl = t.status === "hot" ? `HOT >=${t.hotC}C` : t.status === "warn" ? `WARN >=${t.warnC}C` : "OK";
  return `Thermal ${lbl}${t.maxTempC !== null ? ` · ${Math.round(t.maxTempC)}C` : ""}`;
}

export function opsAttentionHtml(esc, opts = {}) {
  const o = st.ops;
  if (!o) return "";
  const compact = Boolean(opts.compact);
  const chip = (act, label, value, tone, extra = "") => `<button type="button" class="ops-chip is-${tone}" data-ops-act="${act}"${extra}>
      <span class="ops-chip-v mono">${esc(String(value))}</span><span class="ops-chip-k">${esc(label)}</span>
    </button>`;
  const firstStale = o.stale[0] ? ` data-ops-id="${esc(String(o.stale[0].case_id))}"` : "";
  const chips = [
    chip("stale", "Stale Dossiers", o.stale.length, o.stale.length ? "amber" : "muted", firstStale),
    chip("approvals", "Pending Approvals", o.staged, o.staged ? "cyan" : "muted"),
    chip("skips", "Quiet NO_REPLY Skips", o.skips, "muted"),
    chip("sleeping", "Sleeping WoL Nodes", o.sleeping.length, o.sleeping.length ? "amber" : "muted"),
  ].join("");
  const thermal = `<button type="button" class="thermal-guard-pill is-${esc(o.thermal.status)} mono ops-thermal" data-ops-act="thermal">${esc(thermalText(o.thermal))}</button>`;
  if (compact) {
    return `<div class="ops-att is-compact" aria-label="Operations and Attention">
      <div class="ops-att-head"><span class="ops-att-title mono">Operations &amp; Attention</span>${thermal}</div>
      <div class="ops-chips">${chips}</div>
    </div>`;
  }
  const staleRows = o.stale.slice(0, 4).map((d) => {
    const age = fmtAge(d.age_hours);
    return `<button type="button" class="ops-row" data-ops-act="case" data-ops-id="${esc(String(d.case_id))}">
        <span class="ops-row-top mono"><span class="ops-row-id">${esc(String(d.case_id))}</span><span class="ops-row-meta">${esc(String(d.status || "OPEN"))}${age ? ` · ${esc(age)} old` : ""}</span></span>
        ${d.title ? `<span class="ops-row-title">${esc(String(d.title))}</span>` : ""}
      </button>`;
  }).join("");
  const nodeRows = o.sleeping.slice(0, 4).map((n) => `<button type="button" class="ops-row" data-ops-act="node" data-ops-id="${esc(String(n.id))}">
        <span class="ops-row-top mono"><span class="ops-row-id">${esc(String(n.id).toUpperCase())}</span><span class="ops-row-meta">${esc(String(n.state || "sleeping"))}${n.role ? ` · ${esc(String(n.role))}` : ""}${n.can_wake ? " · WoL ready" : ""}</span></span>
      </button>`).join("");
  const calm = !o.stale.length && !o.staged && !o.sleeping.length && o.thermal.status === "ok";
  return `<section class="ops-att" aria-label="Operations and Attention">
      <div class="ops-att-head"><span class="ops-att-title mono">Operations &amp; Attention</span>${thermal}</div>
      <div class="ops-chips">${chips}</div>
      ${staleRows ? `<div class="ops-list"><div class="ops-list-k mono">Stale Dossiers (&gt;24h)</div>${staleRows}</div>` : ""}
      ${nodeRows ? `<div class="ops-list"><div class="ops-list-k mono">Sleeping WoL Nodes</div>${nodeRows}</div>` : ""}
      ${calm ? `<div class="ops-calm mono">All clear: no stale dossiers, approvals, sleeping rigs or thermal alerts.</div>` : ""}
    </section>`;
}

export function handleOpsClick(el) {
  if (!el || !cfg) return false;
  const act = el.getAttribute("data-ops-act") || "";
  const id = el.getAttribute("data-ops-id") || "";
  const go = typeof cfg.switchPage === "function" ? cfg.switchPage : () => {};
  if (act === "case" || (act === "stale" && id)) {
    go("automations");
    try { window.dispatchEvent(new CustomEvent("cavalier:open-case", { detail: { caseId: id } })); } catch {}
    return true;
  }
  if (act === "stale" || act === "approvals" || act === "skips") {
    go("automations");
    return true;
  }
  if (act === "sleeping" || act === "node" || act === "thermal") {
    go("system");
    return true;
  }
  return false;
}
