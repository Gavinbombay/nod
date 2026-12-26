/* Cavalier MFD: Mission Ticker + Mission Timeline Drawer (A3, v32 REQ-21)
 * Extracted verbatim from app.js into a zero-build ES module. The SSE "timeline" handler in app.js
 * still feeds mergeTimeline(), and the ticker/drawer render from the "timeline" store key only.
 * Every DOM id and data-tl-* hook is unchanged.
 */
export function createTimeline(ctx) {
  const {
    state, $, esc, api, relAge, telemetryStore, live, ALL_BAYS, closeApprovalRail, syncAlertsButton,
    railOpenItem, openSocialTab, switchPage,
  } = ctx;

  /* ---------- A3: Mission Ticker + Timeline Drawer ---------- */
  const timeline = { items: [], filter: "all", open: false, loadedAt: 0, returnFocus: null };
  const TL_FILTERS = {
    all: () => true,
    social: (i) => i.kind === "social",
    approval: (i) => i.kind === "approval",
    system: (i) => i.kind === "system",
  };

  function mergeTimeline(items, replace) {
    const map = new Map();
    if (!replace) timeline.items.forEach((i) => map.set(i.id, i));
    items.forEach((i) => {
      if (i && i.id) map.set(i.id, i);
    });
    timeline.items = Array.from(map.values())
      .sort((a, b) => String(b.ts || "").localeCompare(String(a.ts || "")))
      .slice(0, 120);
    telemetryStore.publish("timeline", timeline.items);
  }

  async function loadTimeline() {
    if (!state.authenticated) return;
    try {
      const { ok, data } = await api("/api/timeline?limit=60");
      if (ok && data && Array.isArray(data.items)) {
        timeline.loadedAt = Date.now();
        mergeTimeline(data.items, true);
      }
    } catch (_) {}
  }

  function bayLabel(page) {
    const b = ALL_BAYS.find((x) => x.page === page);
    return b ? b.label : (page || "");
  }

  const TICKER_VERDICT_LABELS = Object.freeze({
    ASK_CLARIFYING_QUESTION: "Needs clarification",
    ASK_CLARIFYING_QUESTIONS: "Needs clarification",
    REPLY_WITH_RECEIPTS: "Reply with receipts",
    NO_REPLY_STAY_SILENT: "Quiet (no reply)",
    NO_REPLY: "Quiet (no reply)",
    SURFACED: "Sent to queue",
    APPROVED_STAGED: "Approved (staged)",
    EXTERNAL_DRIVER_STALLED: "Automation runner paused",
  });

  function humanizeTickerDetail(raw) {
    let s = String(raw || "").trim();
    if (!s) return "";
    s = s.replace(/(?:Fetched\s+\d+,\s*)?new=(\d+),\s*drafted=(\d+)/gi, (_m, nNew, nDraft) => {
      const a = Number(nNew || 0);
      const b = Number(nDraft || 0);
      if (a === 0 && b === 0) return "No new posts";
      return `${a} new, ${b} drafted`;
    });
    s = s.replace(/\bverdict=([A-Z0-9_]+)\b/g, (_m, code) => {
      if (Object.prototype.hasOwnProperty.call(TICKER_VERDICT_LABELS, code)) {
        return TICKER_VERDICT_LABELS[code];
      }
      const clean = code.toLowerCase().replace(/_/g, " ").trim();
      return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : "";
    });
    s = s.replace(/\b([A-Z]{2,}(?:_[A-Z0-9]+)+)\b/g, (_m, code) => {
      if (Object.prototype.hasOwnProperty.call(TICKER_VERDICT_LABELS, code)) {
        return TICKER_VERDICT_LABELS[code];
      }
      const clean = code.toLowerCase().replace(/_/g, " ").trim();
      return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : code;
    });
    return s;
  }

  let tickerSig = "";
  function renderTicker() {
    const dot = $("ticker-dot");
    if (!dot) return;
    const mode = live.mode;
    dot.setAttribute("data-mode", mode);
    const modeEl = $("ticker-mode");
    modeEl.textContent = mode === "live" ? "LIVE" : (mode === "poll" ? "POLL" : "SYNC");
    modeEl.className = "ticker-mode mono" + (mode === "live" ? " is-live" : (mode === "poll" ? " is-poll" : ""));
    const txt = $("ticker-text");
    const age = $("ticker-age");
    const latest = timeline.items[0];
    if (!latest) {
      const msg = telemetryStore.at("timeline") ? "No mission events recorded yet" : "Loading mission events...";
      if (tickerSig !== msg) {
        tickerSig = msg;
        txt.textContent = msg;
        txt.removeAttribute("title");
      }
      age.textContent = "";
      return;
    }
    const cleanDetail = humanizeTickerDetail(latest.detail);
    const sig = `${latest.id}|${latest.title}|${cleanDetail}`;
    if (sig !== tickerSig) {
      tickerSig = sig;
      txt.innerHTML = `<span class="ticker-title">${esc(latest.title)}</span>${cleanDetail ? `<span class="ticker-detail"> · ${esc(cleanDetail)}</span>` : ""}`;
      txt.title = cleanDetail ? `${latest.title}: ${cleanDetail}` : latest.title;
    }
    age.textContent = relAge(latest.ts);
  }

  function tlDayLabel(ts) {
    const t = new Date(ts || "");
    if (Number.isNaN(t.getTime())) return "Earlier";
    const today = new Date();
    const startOf = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const diff = Math.round((startOf(today) - startOf(t)) / 86400000);
    if (diff <= 0) return "Today";
    if (diff === 1) return "Yesterday";
    return t.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  }

  function renderTimelineSub() {
    const sub = $("timeline-sub");
    if (!sub) return;
    const n = timeline.items.length;
    const feed = live.mode === "live" ? "live stream" : "polling fallback";
    sub.textContent = telemetryStore.at("timeline") ? `${n} recent event${n === 1 ? "" : "s"} · ${feed}` : "Loading real events...";
  }

  function renderTimelineDrawer() {
    const body = $("timeline-body");
    if (!body) return;
    renderTimelineSub();
    const chips = $("timeline-chips");
    if (chips) {
      chips.querySelectorAll("[data-tl-filter]").forEach((c) => {
        const f = c.getAttribute("data-tl-filter");
        const on = f === timeline.filter;
        c.classList.toggle("is-active", on);
        c.setAttribute("aria-selected", String(on));
      });
    }
    const focusedId = document.activeElement && document.activeElement.getAttribute
      ? document.activeElement.getAttribute("data-tl-id") : null;
    const rows = timeline.items.filter(TL_FILTERS[timeline.filter] || TL_FILTERS.all);
    if (!rows.length) {
      body.innerHTML = `<div class="tl-empty">${telemetryStore.at("timeline") ? "No events in this filter yet." : "Loading real events..."}</div>`;
      return;
    }
    let lastDay = "";
    const html = [];
    rows.forEach((i) => {
      const day = tlDayLabel(i.ts);
      if (day !== lastDay) {
        lastDay = day;
        html.push(`<div class="tl-day mono">${esc(day)}</div>`);
      }
      const tone = ["pass", "brass", "warn", "fail"].includes(i.tone) ? i.tone : "neutral";
      html.push(`<button type="button" class="tl-row" data-tl-id="${esc(i.id)}" title="Open in ${esc(bayLabel(i.bay))}">
        <span class="tl-dot" data-tone="${tone}" aria-hidden="true"></span>
        <span class="tl-title">${esc(i.title)}</span>
        <span class="tl-age mono" data-ts="${esc(i.ts)}">${esc(relAge(i.ts))}</span>
        <span class="tl-meta"><span class="tl-bay mono">${esc(bayLabel(i.bay))}</span><span class="tl-detail">${esc(i.detail || "")}</span></span>
      </button>`);
    });
    body.innerHTML = html.join("");
    if (focusedId) {
      const again = Array.from(body.querySelectorAll("[data-tl-id]")).find((b) => b.getAttribute("data-tl-id") === focusedId);
      if (again) again.focus();
    }
  }

  function refreshTimelineAges() {
    const body = $("timeline-body");
    if (!body) return;
    body.querySelectorAll(".tl-age[data-ts]").forEach((el) => {
      const v = relAge(el.getAttribute("data-ts"));
      if (el.textContent !== v) el.textContent = v;
    });
  }

  function setTimelineExpanded(on) {
    ["ticker-main", "btn-ticker-timeline", "btn-timeline-mobile"].forEach((id) => {
      const b = $(id);
      if (b) b.setAttribute("aria-expanded", String(on));
    });
  }

  function openTimelineDrawer() {
    if (!state.authenticated) return;
    const d = $("timeline-drawer");
    if (!d) return;
    closeApprovalRail();
    if (!timeline.open) timeline.returnFocus = document.activeElement;
    timeline.open = true;
    d.classList.add("is-open");
    d.removeAttribute("inert");
    d.setAttribute("aria-hidden", "false");
    setTimelineExpanded(true);
    renderTimelineDrawer();
    syncAlertsButton();
    if (Date.now() - timeline.loadedAt > 20000) loadTimeline();
    const c = $("btn-timeline-close");
    if (c) c.focus();
  }

  function closeTimelineDrawer(restoreFocus = true) {
    const d = $("timeline-drawer");
    if (!d || !timeline.open) return false;
    timeline.open = false;
    d.classList.remove("is-open");
    d.setAttribute("inert", "");
    d.setAttribute("aria-hidden", "true");
    setTimelineExpanded(false);
    const back = timeline.returnFocus;
    timeline.returnFocus = null;
    if (restoreFocus && back && document.contains(back) && typeof back.focus === "function") back.focus();
    return true;
  }

  function toggleTimelineDrawer() {
    if (timeline.open) closeTimelineDrawer();
    else openTimelineDrawer();
  }

  const SOCIAL_QUEUE_ACTIONS = ["SOCIAL_SHAKER_QUEUE", "SOCIAL_POST_NOW", "SOCIAL_SHIPPING", "SOCIAL_THREAD_SHIPPING", "SOCIAL_HELD_SAFE", "SOCIAL_HOLD"];

  function openTimelineItem(id) {
    const ev = timeline.items.find((i) => i.id === id);
    if (!ev) return;
    closeTimelineDrawer(false);
    const item = String(ev.item_id || "");
    const action = String(ev.action || "");
    if (ev.bay === "social") {
      if (ev.id.startsWith("mention-") && item) { railOpenItem("mention", item); return; }
      if (ev.id.startsWith("ship-") || action === "SOCIAL_SHIPPED" || action === "SOCIAL_THREAD_SHIPPED") { openSocialTab("shipped"); return; }
      if (SOCIAL_QUEUE_ACTIONS.includes(action)) { openSocialTab("queue"); return; }
      if (action === "SOCIAL_SCOUT") { openSocialTab("scout"); return; }
      if (action.startsWith("SOCIAL_AUTO_DISCOVER")) { openSocialTab(item === "mentions" ? "inbox" : "scout"); return; }
      switchPage("social");
      return;
    }
    if (ev.bay === "comms" && action === "COMMS_INGEST" && item) { railOpenItem("comms", item); return; }
    const page = ALL_BAYS.some((b) => b.page === ev.bay) ? ev.bay : "system";
    switchPage(page);
  }

  function bindTimelineCoreEvents() {
    const on = (id, fn) => {
      const el = $(id);
      if (el) el.addEventListener("click", fn);
    };
    on("ticker-main", () => toggleTimelineDrawer());
    on("btn-ticker-timeline", () => toggleTimelineDrawer());
    on("btn-timeline-mobile", () => toggleTimelineDrawer());
    on("btn-timeline-close", () => closeTimelineDrawer());
    on("btn-timeline-refresh", () => loadTimeline());
    const chips = $("timeline-chips");
    if (chips) {
      chips.addEventListener("click", (e) => {
        const c = e.target.closest("[data-tl-filter]");
        if (!c) return;
        timeline.filter = c.getAttribute("data-tl-filter") || "all";
        renderTimelineDrawer();
      });
    }
    const body = $("timeline-body");
    if (body) {
      body.addEventListener("click", (e) => {
        const row = e.target.closest("[data-tl-id]");
        if (row) openTimelineItem(row.getAttribute("data-tl-id"));
      });
    }
  }

  return {
    timeline, mergeTimeline, loadTimeline, bayLabel, renderTicker, renderTimelineSub, renderTimelineDrawer,
    refreshTimelineAges, openTimelineDrawer, closeTimelineDrawer, toggleTimelineDrawer, openTimelineItem,
    bindTimelineCoreEvents,
  };
}
