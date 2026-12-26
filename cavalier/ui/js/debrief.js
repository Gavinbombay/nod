import { getPersona } from "/js/persona-store.js?v=102";
import { loadOps, onOpsChange, opsAttentionHtml, handleOpsClick, getOps } from "/js/ops-attention.js?v=102";
/* Cavalier MFD: Morning Daily Debrief (v26 REQ-15 C5)
 * Live telemetry only, zero LLM calls on load. Dismissal is stored per local day.
 * "Brief me" hands a read-only prompt to Chat; nothing is approved, queued or posted.
 *
 * v29 REQ-18: extracted verbatim from app.js into a zero-build ES module. app.js stays the
 * coordinator: it calls createDebrief(ctx) once with the shared state, the F0 telemetry hooks and
 * the cross-bay helpers it owns, then uses the returned functions under their original names.
 * Every DOM id, data-* hook and toast string is unchanged.
 *
 * v47: "Brief Me" now projects the Unified Morning Command Brief (POST /api/brief/morning/project)
 * straight into the HUD Director glass card: a live, zero-LLM read of Focus, Hunts, Updates and
 * the Social queue. If the projection cannot be reached, the original Chat text briefing runs.
 */
export function createDebrief(ctx) {
  const {
    state, $, api, showToast, subscribe, telemetryStore, switchPage, executeChatTurn,
    renderChatWaitRow, getHud,
  } = ctx;

  /* ============================================================
   * v26 REQ-15 C5: MORNING DAILY DEBRIEF (live telemetry only, zero LLM on load)
   * ============================================================ */
  const debrief = { timeline: [], timelineAt: 0, forced: false };

  function debriefDayKey() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `cavalier_debrief_dismissed_${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  function debriefDismissedToday() {
    try { return localStorage.getItem(debriefDayKey()) === "1"; } catch (_) { return false; }
  }

  function debriefNumbers() {
    const st = state.status || {};
    const cutoff = Date.now() - 24 * 3600 * 1000;
    const shipped = (debrief.timeline || []).filter((e) => {
      const isShip = String(e.id || "").startsWith("ship-") || e.action === "SOCIAL_SHIPPED" || e.action === "SOCIAL_THREAD_SHIPPED";
      const t = Date.parse(e.ts || "");
      return isShip && Number.isFinite(t) && t >= cutoff;
    }).length;
    const socialMeta = (telemetryStore.get("social") || {}).meta || state.socialMeta || null;
    const counts = (socialMeta && socialMeta.counts) || null;
    const inbox = counts ? Number(counts.inbox) || 0 : null;
    const scout = counts ? Number(counts.scout) || 0 : null;
    const comms = Number(st.pending_comms) || 0;
    const waiting = counts ? inbox + scout + comms : null;
    const dif = st.diffuser || {};
    const workers = Array.isArray(dif.workers) ? dif.workers : [];
    const online = workers.filter((w) => !/offline|stale|dead|lost/i.test(String(w.status || ""))).length;
    const linked = workers.filter((w) => Array.isArray(w.gpus) && w.gpus.length >= 2 && !/offline|stale/i.test(String(w.status || "")));
    return {
      shipped, waiting, inbox, scout, comms,
      fleetOnline: online, fleetTotal: workers.length, fleetUp: Boolean(dif.online),
      linkedNote: linked.length ? `Linked: ${linked.map((w) => { const id = String(w.worker_id || "").toLowerCase(); const nm = id.includes("echo") ? "Echo 3060+2070" : id.includes("warp") ? "Warp" : id.includes("a15") ? "A15" : String(w.worker_id || "Host"); return `${nm} (${w.gpus.length}x GPU)`; }).join(", ")}` : "",
      halted: Boolean(st.halted),
    };
  }

  function renderDebrief() {
    const el = $("chat-debrief");
    if (!el) return;
    const show = state.authenticated && (debrief.forced || !debriefDismissedToday());
    el.classList.toggle("hidden", !show);
    if (!show) return;
    const n = debriefNumbers();
    const dateEl = $("debrief-date");
    if (dateEl) dateEl.textContent = new Date().toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
    $("debrief-shipped").textContent = debrief.timelineAt ? String(n.shipped) : "--";
    $("debrief-waiting").textContent = n.waiting === null ? "--" : String(n.waiting);
    $("debrief-waiting-note").textContent = n.waiting === null ? "Syncing Social..." : `Inbox ${n.inbox} · Scout ${n.scout} · Comms ${n.comms}`;
    $("debrief-fleet").textContent = state.status ? `${n.fleetOnline}/${n.fleetTotal}` : "--";
    const fleetNote = $("debrief-fleet-note");
    fleetNote.textContent = !state.status ? "" : !n.fleetUp ? "Diffuser offline" : (n.linkedNote || (n.halted ? "HALT engaged" : "workers online"));
    fleetNote.title = fleetNote.textContent;
    const opsEl = $("debrief-ops");
    if (opsEl) {
      const opsHtml = getOps() ? opsAttentionHtml(escText, { compact: true }) : "";
      opsEl.hidden = !opsHtml;
      if (opsEl.__opsHtml !== opsHtml) {
        opsEl.innerHTML = opsHtml;
        opsEl.__opsHtml = opsHtml;
      }
    }
  }

  function escText(v) {
    return String(v ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  async function loadDebriefTimeline() {
    try {
      const { ok, data } = await api("/api/timeline?limit=120");
      if (ok && data) {
        debrief.timeline = data.items || [];
        debrief.timelineAt = Date.now();
      }
    } catch (_) {}
    renderDebrief();
  }

  function showDailyDebrief() {
    debrief.forced = true;
    switchPage("chat");
    renderDebrief();
    loadDebriefTimeline();
    loadOps(true);
  }

  function dismissDailyDebrief() {
    debrief.forced = false;
    try { localStorage.setItem(debriefDayKey(), "1"); } catch (_) {}
    renderDebrief();
  }

  async function briefMe() {
    const n = debriefNumbers();
    const facts = [
      `24h shipped to X: ${n.shipped}`,
      `Waiting for OK: ${n.waiting === null ? "unknown" : n.waiting} (Inbox ${n.inbox ?? "?"}, Scout ${n.scout ?? "?"}, GitHub/Comms ${n.comms})`,
      `Fleet: ${n.fleetOnline}/${n.fleetTotal} workers${n.fleetUp ? "" : ", Diffuser offline"}${n.linkedNote ? `, ${n.linkedNote}` : ""}`,
      `HALT: ${n.halted ? "engaged" : "released"}`,
    ].join("; ");
    const fullMsg = `[MORNING DAILY DEBRIEF. Live telemetry: ${facts}. Give ${getPersona().display_name || 'Operator'} a crisp read-only morning briefing: what shipped, what is waiting in priority order, fleet health, and the single best next move. Read-only: do not approve, queue, post, trigger or dispatch anything.]\nBrief me.`;
    const display = "Brief me on this morning.";
    switchPage("chat");
    if (state.chatBusy) {
      state.chatWaitQueue.push({ full: fullMsg, display });
      renderChatWaitRow();
      showToast("Briefing queued behind the current turn.");
      return;
    }
    await executeChatTurn(fullMsg, display);
  }

  /* v47: Unified Morning Command Brief, projected into the HUD Director card. */
  let projecting = false;
  async function projectMorningBrief(opts = {}) {
    if (projecting) return false;
    projecting = true;
    const btn = $("btn-debrief-brief");
    if (btn) { btn.disabled = true; btn.setAttribute("aria-busy", "true"); }
    try {
      const { ok, data } = await api("/api/brief/morning/project", { method: "POST", body: {} });
      if (!ok || !data || !data.directive) throw new Error((data && data.error) || "brief_unavailable");
      if ((state.activePage || "chat") !== "chat") switchPage("chat");
      // Apply at once from the response; the SSE copy of the same seq is then a no-op.
      const hud = typeof getHud === "function" ? getHud() : null;
      if (hud) hud.onFrame({ seq: data.seq, action: data.action || "show_card", directive: data.directive });
      return true;
    } catch (err) {
      if (String((err && err.message) || "") === "Locked") return false;
      if (opts.fallback !== false) {
        showToast("Brief card unavailable. Asking Cavalier in Chat instead.", true);
        await briefMe();
      } else {
        showToast("Morning Command Brief is unavailable right now.", true);
      }
      return false;
    } finally {
      projecting = false;
      if (btn) { btn.disabled = false; btn.removeAttribute("aria-busy"); }
    }
  }

  function bindDebriefEvents() {
    if ($("btn-debrief-dismiss")) $("btn-debrief-dismiss").addEventListener("click", dismissDailyDebrief);
    if ($("btn-debrief-brief")) $("btn-debrief-brief").addEventListener("click", () => projectMorningBrief());
    subscribe("status", () => renderDebrief());
    subscribe("social", () => renderDebrief());
    onOpsChange(() => renderDebrief());
    const opsEl = $("debrief-ops");
    if (opsEl) {
      opsEl.addEventListener("click", (e) => {
        const b = e.target.closest("[data-ops-act]");
        if (b && handleOpsClick(b)) e.stopPropagation();
      });
    }
  }

  function initDebrief() {
    renderDebrief();
    if (debrief.forced || !debriefDismissedToday()) loadDebriefTimeline();
    loadOps(false);
  }

  return {
    debrief, bindDebriefEvents, initDebrief, showDailyDebrief, dismissDailyDebrief, renderDebrief,
    projectMorningBrief, briefMe,
  };
}
