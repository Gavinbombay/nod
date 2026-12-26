import { getPersona } from "/js/persona-store.js?v=109";
import { createEvidencePicker } from "/js/evidence-picker.js?v=109";
/* Cavalier MFD: Social Triage view (v34 Pass 17, ES module split part 3)
 *
 * Scout, Inbox, Queue and Shipped rendering for the Social desk, extracted verbatim from app.js.
 * v34 adds client-side triage filter pills with live counts and inline Expand / Collapse on long
 * bodies. Filters only change which cards are visible: selection, approval actions and SSE
 * refreshes keep flowing through the same app.js handlers. Nothing here approves, queues or posts
 * on its own; every write is still a human click on an existing, gated action.
 * v43 adds the Playbook subtab pane toggle and honest Replied / Held author badges, both painted
 * by /js/social-hub.js through ctx.getHub().
 */

import { charBudgetHtml, syncCharBudget } from "/js/thread-rail.js?v=109";

export function createSocialTriage(ctx) {
  const {
    state, $, esc, renderRailXPulse, fmtShortEta, fmtRelativeEta, api, showToast, loadSocial,
    refreshStatus, renderStudioDesk, emptyState, relAge, socialFocusEditor, mediaUrlForPath,
    preflightBarShellHtml, queueWorkbenchPreflight, runWorkbenchPreflight, openChatWithContext,
    fmtDelta, askBtnHtml,
  } = ctx;
  const hubApi = () => (typeof ctx.getHub === "function" ? ctx.getHub() : null);
  const pbBadge = (handle) => { const h = hubApi(); return h ? h.playbookBadgeHtml(handle) : ""; };
  /* v47 audit: only real https X links may become an href (never javascript:, data: or file:). */
  const xHref = (u) => (/^https:\/\/(?:www\.)?(?:x\.com|twitter\.com)\/[^\s"'<>]*$/i.test(String(u || "")) ? String(u) : "");

    const SCOUT_MODE_KEY = "cavalier_scout_view_mode";
  let scoutViewMode = "swipe";
  try {
    const savedMode = localStorage.getItem(SCOUT_MODE_KEY);
    if (savedMode === "list" || savedMode === "swipe") scoutViewMode = savedMode;
  } catch {}
  const INBOX_MODE_KEY = "cavalier_inbox_view_mode";
  let inboxViewMode = "swipe";
  try {
    const savedInbox = localStorage.getItem(INBOX_MODE_KEY);
    if (savedInbox === "list" || savedInbox === "swipe") inboxViewMode = savedInbox;
  } catch {}
  const DEFAULT_REPEAT_TARGETS = [];
  let overrideState = { active: false, untilMs: 0, remainingSecs: 0, busy: false, timer: 0, bound: false };
  let swipeKeyBound = false;
  const SWIPE_UNDO_MS = 5000;
  let pendingPass = null;
  const swipeDraftCache = new Map();
  const swipeSourceExpanded = new Set();
  let swipeSourceCopyTimer = 0;
  let swipeKbdLegendOpen = false;

  function clearSwipeSourceState() {
    swipeSourceExpanded.clear();
    swipeKbdLegendOpen = false;
    if (swipeSourceCopyTimer) {
      clearTimeout(swipeSourceCopyTimer);
      swipeSourceCopyTimer = 0;
    }
  }

  function isSwipeTypingTarget(el) {
    if (!el) return false;
    const tag = (el.tagName || "").toLowerCase();
    if (tag === "textarea" || tag === "input" || tag === "select") return true;
    if (el.isContentEditable) return true;
    if (typeof el.closest === "function" && el.closest('[contenteditable="true"], [contenteditable=""]')) return true;
    return false;
  }

  function hasOpenModalOverlay() {
    const ids = ["pin-gate", "cmd-palette", "deck-overview", "shortcut-hud", "queue-audit-modal", "artifact-modal"];
    for (const id of ids) {
      const el = document.getElementById(id);
      if (el && !el.hidden && !el.classList.contains("hidden") && getComputedStyle(el).display !== "none") {
        return true;
      }
    }
    const dialogs = document.querySelectorAll('[role="dialog"]:not(.hidden):not([hidden]), [aria-modal="true"]:not(.hidden):not([hidden])');
    for (const d of dialogs) {
      if (getComputedStyle(d).display !== "none") return true;
    }
    return false;
  }

  function syncSwipeKbdLegendDom() {
    const leg = document.getElementById("swipe-kbd-legend");
    const btn = document.getElementById("btn-swipe-kbd-help");
    if (leg) leg.classList.toggle("hidden", !swipeKbdLegendOpen);
    if (btn) btn.setAttribute("aria-expanded", String(swipeKbdLegendOpen));
  }

  function toggleSwipeKbdLegend() {
    swipeKbdLegendOpen = !swipeKbdLegendOpen;
    syncSwipeKbdLegendDom();
  }

  function mountSwipeKbdLegend(hostEl) {
    if (!hostEl) return;
    hostEl.textContent = "";
    const row = document.createElement("div");
    row.className = "swipe-kbd-bar";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "btn-swipe-kbd-help";
    btn.className = "hw-btn hw-btn-sm swipe-kbd-toggle mono";
    btn.setAttribute("aria-controls", "swipe-kbd-legend");
    btn.setAttribute("aria-expanded", String(swipeKbdLegendOpen));
    btn.textContent = "Keys (?)";
    btn.addEventListener("click", () => {
      toggleSwipeKbdLegend();
    });

    const leg = document.createElement("div");
    leg.id = "swipe-kbd-legend";
    leg.className = swipeKbdLegendOpen ? "swipe-kbd-legend mono" : "swipe-kbd-legend mono hidden";
    leg.setAttribute("role", "note");
    leg.textContent = "E Expand · C Copy · U Undo · Left Pass · ? Help";

    row.appendChild(btn);
    row.appendChild(leg);
    hostEl.appendChild(row);
  }

  async function copyPlainText(text) {
    const val = String(text || "");
    if (!val) return false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(val);
        return true;
      }
    } catch {
      // fall through to textarea fallback
    }
    try {
      const helper = document.createElement("textarea");
      helper.value = val;
      helper.setAttribute("readonly", "");
      helper.className = "sr-only";
      document.body.appendChild(helper);
      helper.select();
      const ok = Boolean(document.execCommand && document.execCommand("copy"));
      helper.remove();
      return ok;
    } catch {
      return false;
    }
  }

  function mountSwipeSourceBox(wrapEl, cur) {
    if (!wrapEl) return;
    wrapEl.textContent = "";
    const fullText = String((cur && cur.source_text) || "");
    const idKey = String((cur && cur.id) || "");
    const isExpanded = swipeSourceExpanded.has(idKey);

    const textEl = document.createElement("div");
    textEl.id = "swipe-source-text";
    textEl.className = isExpanded ? "swipe-source-text is-expanded" : "swipe-source-text is-clamped";
    textEl.textContent = fullText;
    wrapEl.appendChild(textEl);

    const tools = document.createElement("div");
    tools.id = "swipe-source-tools";
    tools.className = "swipe-source-tools";

    const needsToggle = fullText.length > 150 || fullText.includes("\n") || textEl.scrollHeight > textEl.clientHeight + 2;
    if (needsToggle) {
      const expBtn = document.createElement("button");
      expBtn.type = "button";
      expBtn.id = "btn-swipe-source-expand";
      expBtn.className = "hw-btn hw-btn-sm swipe-src-btn mono";
      expBtn.setAttribute("aria-controls", "swipe-source-text");
      expBtn.setAttribute("aria-expanded", String(isExpanded));
      expBtn.textContent = isExpanded ? "Collapse" : "Expand";
      expBtn.addEventListener("click", () => {
        const next = !swipeSourceExpanded.has(idKey);
        if (next) swipeSourceExpanded.add(idKey);
        else swipeSourceExpanded.delete(idKey);
        textEl.classList.toggle("is-expanded", next);
        textEl.classList.toggle("is-clamped", !next);
        expBtn.setAttribute("aria-expanded", String(next));
        expBtn.textContent = next ? "Collapse" : "Expand";
      });
      tools.appendChild(expBtn);
    }

    if (fullText.trim().length > 0) {
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.id = "btn-swipe-source-copy";
      copyBtn.className = "hw-btn hw-btn-sm swipe-src-btn mono";
      copyBtn.setAttribute("aria-label", "Copy source post text");
      copyBtn.textContent = "Copy";

      const statusPill = document.createElement("span");
      statusPill.id = "swipe-source-copy-status";
      statusPill.className = "swipe-copy-pill mono hidden";
      statusPill.setAttribute("role", "status");
      statusPill.setAttribute("aria-live", "polite");

      copyBtn.addEventListener("click", async () => {
        const ok = await copyPlainText(fullText);
        statusPill.textContent = ok ? "Copied" : "Copy failed";
        statusPill.classList.remove("hidden");
        statusPill.classList.toggle("is-fail", !ok);
        if (swipeSourceCopyTimer) clearTimeout(swipeSourceCopyTimer);
        swipeSourceCopyTimer = setTimeout(() => {
          swipeSourceCopyTimer = 0;
          if (statusPill.isConnected) {
            statusPill.textContent = "";
            statusPill.classList.add("hidden");
            statusPill.classList.remove("is-fail");
          }
        }, 2200);
      });

      tools.appendChild(copyBtn);
      tools.appendChild(statusPill);
    }

    if (tools.childElementCount > 0) {
      wrapEl.appendChild(tools);
    }
  }

  function swipeCharTone(len) {
    if (len > 275) return "is-coral";
    if (len > 240) return "is-amber";
    return "is-teal";
  }

  function swipeCharStatusText(len) {
    if (len > 280) return `${len - 280} over 280`;
    if (len > 240) return `${280 - len} left`;
    return `${len} / 280`;
  }

  function hideSwipeUndoBar() {
    const existing = document.getElementById("swipe-undo-bar");
    if (existing) existing.remove();
  }

  function formatPassHandle(item) {
    const raw = String((item && item.author_handle) || "").trim();
    if (!raw) return "card";
    return raw.charAt(0) === "@" ? raw : `@${raw}`;
  }

  function showSwipeUndoBar(entry) {
    hideSwipeUndoBar();
    const bar = document.createElement("div");
    bar.id = "swipe-undo-bar";
    bar.className = "swipe-undo-bar";
    bar.setAttribute("role", "status");
    bar.setAttribute("aria-live", "polite");
    bar.setAttribute("data-swipe-undo-id", String(entry.item.id));

    const row = document.createElement("div");
    row.className = "swipe-undo-row";

    const msg = document.createElement("span");
    msg.className = "swipe-undo-msg mono";
    msg.textContent = `Passed ${formatPassHandle(entry.item)}`;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "btn-swipe-undo";
    btn.className = "hw-btn hw-btn-sm swipe-undo-btn";
    btn.textContent = "Undo";
    btn.addEventListener("click", () => {
      undoPendingPass();
    });

    row.appendChild(msg);
    row.appendChild(btn);

    const track = document.createElement("div");
    track.className = "swipe-undo-track";
    track.setAttribute("aria-hidden", "true");
    const fill = document.createElement("div");
    fill.className = "swipe-undo-fill";
    track.appendChild(fill);

    bar.appendChild(row);
    bar.appendChild(track);
    document.body.appendChild(bar);
  }

  async function commitPendingPass(entry = pendingPass) {
    if (!entry || entry.settled) return false;
    entry.settled = true;
    if (entry.timerId) {
      clearTimeout(entry.timerId);
      entry.timerId = 0;
    }
    if (pendingPass === entry) {
      pendingPass = null;
      hideSwipeUndoBar();
    }
    const id = entry.item.id;
    let ok = false;
    let errMsg = "Could not pass card.";
    try {
      if (entry.lane === "inbox") {
        const r = await api("/api/social/bulk-archive", { method: "POST", body: { ids: [id] } });
        ok = Boolean(r && r.ok && r.data && Number(r.data.archived_count || 0) > 0);
        if (!ok) errMsg = (r && r.data && r.data.message) || "Dismiss failed.";
      } else {
        let res = await api("/api/social/scout/pass", { method: "POST", body: { id } }).catch(() => null);
        if (!res || !res.ok) {
          res = await api(`/api/social/${encodeURIComponent(id)}/archive`, { method: "POST", body: {} }).catch(() => null);
        }
        ok = Boolean(res && res.ok);
        if (!ok) errMsg = (res && res.data && res.data.message) || "Could not pass card.";
      }
    } catch {
      ok = false;
    }
    if (ok) {
      swipeDraftCache.delete(String(id));
      state.socialItems = (state.socialItems || []).filter((it) => String(it.id) !== String(id));
      if (entry.lane === "inbox") {
        await Promise.all([loadSocial(), refreshStatus(true)]);
      } else {
        await loadSocial();
      }
      return true;
    }
    // Restore card and draft if backend commit failed
    if (!(state.socialItems || []).some((it) => String(it.id) === String(id))) {
      const list = Array.isArray(state.socialItems) ? state.socialItems.slice() : [];
      list.splice(Math.min(entry.index, list.length), 0, entry.item);
      state.socialItems = list;
    }
    if (entry.draftText) swipeDraftCache.set(String(id), entry.draftText);
    state.socialSelectedId = id;
    renderSocial();
    showToast(errMsg, true);
    return false;
  }

  function undoPendingPass() {
    if (!pendingPass || pendingPass.settled) return false;
    const entry = pendingPass;
    entry.settled = true;
    if (entry.timerId) {
      clearTimeout(entry.timerId);
      entry.timerId = 0;
    }
    pendingPass = null;
    hideSwipeUndoBar();
    const id = entry.item.id;
    swipeDraftCache.set(String(id), entry.draftText || "");
    const list = Array.isArray(state.socialItems) ? state.socialItems.slice() : [];
    if (!list.some((it) => String(it.id) === String(id))) {
      list.splice(Math.min(entry.index, list.length), 0, entry.item);
      state.socialItems = list;
    }
    state.socialSelectedId = id;
    renderSocial();
    showToast("Restored card and draft.");
    return true;
  }

  function queueDeferredPass(cur, lane, draftText) {
    if (pendingPass && !pendingPass.settled) {
      commitPendingPass(pendingPass);
    }
    const list = Array.isArray(state.socialItems) ? state.socialItems : [];
    const origIdx = list.findIndex((it) => String(it.id) === String(cur.id));
    swipeDraftCache.set(String(cur.id), draftText || "");
    state.socialItems = list.filter((it) => String(it.id) !== String(cur.id));
    state.socialSelectedId = null;
    const entry = {
      item: cur,
      index: origIdx >= 0 ? origIdx : 0,
      lane,
      draftText: draftText || "",
      settled: false,
      timerId: 0,
    };
    pendingPass = entry;
    renderSocial();
    showSwipeUndoBar(entry);
    entry.timerId = setTimeout(() => {
      commitPendingPass(entry);
    }, SWIPE_UNDO_MS);
  }

  window.addEventListener("cavalier:locked", () => {
    if (pendingPass && !pendingPass.settled) {
      pendingPass.settled = true;
      if (pendingPass.timerId) clearTimeout(pendingPass.timerId);
      pendingPass = null;
    }
    swipeDraftCache.clear();
    clearSwipeSourceState();
    hideSwipeUndoBar();
  });

  function fmtOverrideCountdown(secs) {
    const s = Math.max(0, Math.floor(Number(secs) || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
    if (m > 0) return `${m}m ${String(r).padStart(2, "0")}s`;
    return `${r}s`;
  }

  function paintOverridePill() {
    const btn = $("btn-social-window-override");
    const dot = $("social-override-dot");
    const lbl = $("social-override-label");
    if (!btn) return;
    let rem = overrideState.remainingSecs;
    if (overrideState.active && overrideState.untilMs > 0) {
      rem = Math.max(0, Math.round((overrideState.untilMs - Date.now()) / 1000));
      if (rem <= 0) overrideState.active = false;
    }
    const on = Boolean(overrideState.active && rem > 0);
    btn.classList.toggle("is-override-on", on);
    btn.setAttribute("aria-pressed", String(on));
    if (dot) dot.className = `led-dot ${on ? "is-brass" : ""}`;
    if (lbl) lbl.textContent = on ? `Override ${fmtOverrideCountdown(rem)}` : "After-Hours";
    btn.title = on
      ? `X After-Hours Override ACTIVE (${fmtOverrideCountdown(rem)} left). Click to turn off.`
      : "X After-Hours Override OFF. Click to bypass NL sleeping hours for 120m.";
  }

  function syncOverrideFromMeta(meta, xb) {
    const wo = (meta && meta.window_override)
      || (state.status && state.status.window_override)
      || (state.status && state.status.social && state.status.social.window_override)
      || (xb && xb.shaker ? {
          active: Boolean(xb.shaker.window_override_active),
          override_until_utc: xb.shaker.window_override_until_utc || null,
          remaining_seconds: Number(xb.shaker.window_override_remaining_secs || 0),
        } : null);
    if (wo) {
      overrideState.active = Boolean(wo.active);
      overrideState.remainingSecs = Number(wo.remaining_seconds ?? wo.remaining_secs ?? 0);
      overrideState.untilMs = wo.override_until_utc ? Date.parse(wo.override_until_utc) || 0 : (overrideState.active ? Date.now() + overrideState.remainingSecs * 1000 : 0);
    }
    if (!overrideState.timer) {
      overrideState.timer = setInterval(() => {
        if (overrideState.active) paintOverridePill();
      }, 1000);
    }
    if (!overrideState.bound) {
      const btn = $("btn-social-window-override");
      if (btn) {
        overrideState.bound = true;
        btn.addEventListener("click", async () => {
          if (overrideState.busy) return;
          overrideState.busy = true;
          const enable = !overrideState.active;
          try {
            const { ok, data } = await api("/api/social/window-override", {
              method: "POST",
              body: enable ? { enabled: true, minutes: 120 } : { enabled: false },
            });
            if (ok && data && data.ok) {
              const w = data.window_override || data;
              overrideState.active = Boolean(w.active);
              overrideState.remainingSecs = Number(w.remaining_seconds ?? w.remaining_secs ?? (enable ? 7200 : 0));
              overrideState.untilMs = w.override_until_utc ? Date.parse(w.override_until_utc) || 0 : (overrideState.active ? Date.now() + overrideState.remainingSecs * 1000 : 0);
              paintOverridePill();
              showToast(overrideState.active ? "X After-Hours Override active for 120m." : "X After-Hours Override cleared.");
              if (typeof refreshStatus === "function") refreshStatus(true);
            } else {
              showToast((data && (data.message || data.error)) || "Could not update After-Hours Override.", true);
            }
          } catch {
            showToast("After-Hours Override request failed.", true);
          } finally {
            overrideState.busy = false;
          }
        });
      }
    }
    paintOverridePill();
  }

  function isRepeatTargetHandle(handle) {
    const h = String(handle || "").trim().toLowerCase();
    if (!h) return false;
    const norm = h.startsWith("@") ? h : `@${h}`;
    const hub = hubApi();
    const list = (hub && hub.hub && hub.hub.pb && Array.isArray(hub.hub.pb.repeat_targets))
      ? hub.hub.pb.repeat_targets.map((x) => String(x || "").trim().toLowerCase())
      : (getPersona().repeat_targets || DEFAULT_REPEAT_TARGETS);
    return list.includes(norm);
  }

  async function passStaleScout() {
    const res = await api("/api/social/scout/pass-stale", { method: "POST", body: { older_than_hours: 12 } }).catch(() => null);
    if (res && res.ok && res.data) {
      const n = Number(res.data.passed_count || 0);
      showToast(n > 0 ? `Swept ${n} stale scout card${n === 1 ? "" : "s"}.` : "No stale cards older than 12h.");
      await loadSocial();
    } else {
      showToast((res && res.data && res.data.message) || "Pass Stale failed.", true);
    }
  }

  function renderScoutModeBar(count, index) {
    return `<div class="scout-mode-bar">
      <div class="scout-mode-seg" role="group" aria-label="Scout view mode">
        <button type="button" class="scout-mode-btn mono ${scoutViewMode === "swipe" ? "is-active" : ""}" data-scout-mode="swipe">Swipe Deck</button>
        <button type="button" class="scout-mode-btn mono ${scoutViewMode === "list" ? "is-active" : ""}" data-scout-mode="list">List</button>
      </div>
      <div style="display:inline-flex;align-items:center;gap:8px">
        <span class="mono" style="font-size:11px;color:var(--ink-secondary)">${count ? `${index + 1} / ${count}` : "0 cards"}</span>
        <button type="button" class="hw-btn hw-btn-sm" id="btn-scout-pass-stale" title="Pass all untouched Scout cards older than 12 hours">Pass Stale</button>
      </div>
    </div>`;
  }

  function bindScoutModeBar(root) {
    root.querySelectorAll("[data-scout-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = btn.getAttribute("data-scout-mode");
        if (m !== "swipe" && m !== "list") return;
        scoutViewMode = m;
        try { localStorage.setItem(SCOUT_MODE_KEY, m); } catch {}
        renderSocialDesk();
      });
    });
    const staleBtn = root.querySelector("#btn-scout-pass-stale");
    if (staleBtn) {
      staleBtn.addEventListener("click", async () => {
        staleBtn.disabled = true;
        try { await passStaleScout(); } finally { staleBtn.disabled = false; }
      });
    }
  }

  function renderInboxModeBar(count, index) {
    return `<div class="scout-mode-bar">
      <div class="scout-mode-seg" role="group" aria-label="Inbox view mode">
        <button type="button" class="scout-mode-btn mono ${inboxViewMode === "swipe" ? "is-active" : ""}" data-inbox-mode="swipe">Swipe Deck</button>
        <button type="button" class="scout-mode-btn mono ${inboxViewMode === "list" ? "is-active" : ""}" data-inbox-mode="list">List</button>
      </div>
      <span class="mono" style="font-size:11px;color:var(--ink-secondary)">${count ? `${index + 1} / ${count}` : "0 cards"}</span>
    </div>`;
  }

  function bindInboxModeBar(root) {
    root.querySelectorAll("[data-inbox-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = btn.getAttribute("data-inbox-mode");
        if (m !== "swipe" && m !== "list") return;
        inboxViewMode = m;
        try { localStorage.setItem(INBOX_MODE_KEY, m); } catch {}
        renderSocialDesk();
      });
    });
  }

  function renderScoutSwipeDeck(listEl, deskEl, items, lane = "scout") {
    const isInboxLane = lane === "inbox";
    deskEl.classList.add("is-swipe-mode");
    const curIdx = Math.max(0, items.findIndex((i) => i.id === state.socialSelectedId));
    const cur = items[curIdx] || items[0];
    state.socialSelectedId = cur.id;
    const cachedDraft = swipeDraftCache.has(String(cur.id)) ? swipeDraftCache.get(String(cur.id)) : null;
    const activeText = cachedDraft !== null ? cachedDraft : (cur.final_text || cur.proofed_reply || cur.user_reply || "");
    const initTone = swipeCharTone(activeText.length);
    const handle = String(cur.author_handle || "@unknown");
    const repeatHit = isRepeatTargetHandle(handle);
    const ts = cur.created_at_utc ? relAge(cur.created_at_utc) : "";
    const safeSrcUrl = xHref(cur.source_url);
    const srcLink = safeSrcUrl
      ? `<a href="${esc(safeSrcUrl)}" target="_blank" rel="noopener noreferrer" class="mono" style="font-size:11px;color:rgb(var(--holo-a-rgb,103,232,249))">Open post</a>`
      : "";

    const queueRailHtml = `<aside class="mc-queue-rail" aria-label="Queue preview">
      <div class="mc-queue-rail-head mono">${isInboxLane ? "Inbox Queue" : "Scout Queue"} (${items.length})</div>
      ${items.slice(0, 40).map((it) => {
        const ih = String(it.author_handle || "").trim() || getPersona().handle || "@operator";
        const active = String(it.id) === String(cur.id);
        return `<button type="button" class="mc-queue-item${active ? " is-active" : ""}" data-mc-pick="${esc(it.id)}">
          <div class="mc-queue-item-top"><span class="mono">${esc(ih.startsWith("@") ? ih : "@" + ih)}</span>${it.scout_score ? `<span class="muted mono">${esc(it.scout_score)}</span>` : ""}</div>
          <div class="mc-queue-item-snip">${esc(String(it.source_text || "").slice(0, 72))}</div>
        </button>`;
      }).join("")}
    </aside>`;
    listEl.innerHTML = `${isInboxLane ? renderInboxModeBar(items.length, curIdx) : renderScoutModeBar(items.length, curIdx)}
      <div class="mc-swipe-layout">
      ${queueRailHtml}
      <div class="swipe-deck-stage">
        ${items.length > 1 ? `<div class="swipe-stack-ghost" aria-hidden="true"></div>` : ""}
        <article class="swipe-card" id="swipe-active-card" data-swipe-id="${esc(cur.id)}">
          <div class="swipe-stamp swipe-stamp-pass mono" id="swipe-stamp-pass">PASS</div>
          <div class="swipe-stamp swipe-stamp-stage mono" id="swipe-stamp-stage">STAGE</div>
          <div class="swipe-card-grid">
            <div class="swipe-col-source">
              <div class="swipe-card-head">
                <div class="swipe-author-row">
                  <span class="swipe-author mono">${esc(handle)}</span>
                  ${repeatHit ? `<span class="swipe-repeat-badge mono" title="Growth Spy curated repeat-target account">Repeat Target</span>` : ""}
                  ${cur.niche_tag ? `<span class="pill mono">${esc(cur.niche_tag)}</span>` : ""}
                </div>
                <div style="display:inline-flex;align-items:center;gap:8px">
                  ${ts ? `<span class="mono" style="font-size:11px;color:var(--ink-muted)">${esc(ts)}</span>` : ""}
                  ${srcLink}
                </div>
              </div>
              <div class="swipe-source-wrap" id="swipe-source-wrap"></div>
              ${cur.scout_angle ? `<div class="swipe-angle-box"><b>Verified Receipt Angle:</b> ${esc(cur.scout_angle)}</div>` : ""}
            </div>
            <div class="swipe-col-reply">
              <div class="swipe-reply-box">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
                  <span class="hud-section-label mono">Reply Draft (never auto-posts)</span>
                  <div style="display:inline-flex;align-items:center;gap:8px">
                    <span class="mono swipe-char-count ${initTone}" id="swipe-char-count">${activeText.length} / 280</span>
                    <button type="button" class="hw-btn hw-btn-sm" id="${isInboxLane ? "btn-inbox-draft" : "btn-swipe-draft"}">Ask Cavalier to Draft</button>
                  </div>
                </div>
                <textarea id="swipe-reply-input" class="swipe-reply-input" placeholder="Write a specific question or measured rig detail, or tap Ask Cavalier to Draft..." maxlength="600">${esc(activeText)}</textarea>
                <div class="swipe-char-bar" id="swipe-char-bar">
                  <progress id="swipe-char-meter" class="swipe-char-meter ${initTone}" max="280" value="${Math.min(activeText.length, 280)}" aria-label="Reply length out of 280 characters"></progress>
                  <span class="swipe-char-status mono ${initTone}" id="swipe-char-status">${esc(swipeCharStatusText(activeText.length))}</span>
                </div>
                ${preflightBarShellHtml()}
              </div>
              <div class="swipe-actions-bar">
                <button type="button" class="hw-btn swipe-btn-pass" id="btn-swipe-pass" title="Pass and deal next card (Left Arrow)"><span class="swipe-btn-glyph" aria-hidden="true">&larr;</span><span class="swipe-btn-long">Pass (Swipe Left)</span><span class="swipe-btn-short">Pass</span></button>
                ${isInboxLane
                  ? `<button type="button" class="hw-btn" id="btn-swipe-proof" title="Proof this reply with Cavalier"><span class="swipe-btn-long">Proof</span><span class="swipe-btn-short">Proof</span></button>`
                  : `<button type="button" class="hw-btn swipe-btn-ask" id="btn-swipe-ask" title="Ask Cavalier to draft a receipt-backed reply"><span class="swipe-btn-long">Ask Cavalier</span><span class="swipe-btn-short">Ask Cavalier</span></button>`}
                <button type="button" class="hw-btn hw-btn-primary swipe-btn-stage" id="btn-swipe-stage" title="Stage reply to Shaker for review (never auto-posts)"><span class="swipe-btn-long">Stage to Shaker</span><span class="swipe-btn-short">Stage</span><span class="swipe-btn-glyph" aria-hidden="true">&rarr;</span></button>
              </div>
              <div id="swipe-kbd-host" class="swipe-kbd-host"></div>
            </div>
          </div>
        </article>
      </div></div>`;

    listEl.querySelectorAll("[data-mc-pick]").forEach((qb) => {
      qb.addEventListener("click", () => {
        state.socialSelectedId = qb.getAttribute("data-mc-pick");
        renderSocialDesk();
      });
    });

    if (isInboxLane) bindInboxModeBar(listEl);
    else bindScoutModeBar(listEl);

    const card = $("swipe-active-card");
    mountSwipeSourceBox($("swipe-source-wrap"), cur);
    mountSwipeKbdLegend($("swipe-kbd-host"));
    const ta = $("swipe-reply-input");
    const cnt = $("swipe-char-count");
    const draftBtn = $("btn-inbox-draft") || $("btn-swipe-draft");
    const passBtn = $("btn-swipe-pass");
    const stageBtn = $("btn-swipe-stage");

    const charMeter = $("swipe-char-meter");
    const charStatus = $("swipe-char-status");
    const syncSwipeCharBar = (len) => {
      const tone = swipeCharTone(len);
      const tones = ["is-teal", "is-amber", "is-coral"];
      if (cnt) {
        cnt.textContent = `${len} / 280`;
        tones.forEach((t) => cnt.classList.toggle(t, t === tone));
      }
      if (charMeter) {
        charMeter.value = Math.min(len, 280);
        tones.forEach((t) => charMeter.classList.toggle(t, t === tone));
      }
      if (charStatus) {
        charStatus.textContent = swipeCharStatusText(len);
        tones.forEach((t) => charStatus.classList.toggle(t, t === tone));
      }
    };

    const triggerPass = async () => {
      if (!card || card.dataset.busy === "1") return;
      card.dataset.busy = "1";
      card.classList.add("is-fly-left");
      const snapDraft = ta ? ta.value : activeText;
      setTimeout(() => {
        queueDeferredPass(cur, isInboxLane ? "inbox" : "scout", snapDraft);
      }, 170);
    };

    const triggerStage = async () => {
      if (!card || card.dataset.busy === "1") return;
      const txt = (ta && ta.value || "").trim();
      if (!txt) {
        showToast("Write a reply or tap Ask Cavalier to Draft before staging.", true);
        if (ta) ta.focus();
        return;
      }
      card.dataset.busy = "1";
      try {
        await api(`/api/social/${encodeURIComponent(cur.id)}/save-reply`, { method: "POST", body: { user_reply: txt } });
        const res = await api(`/api/social/${encodeURIComponent(cur.id)}/accept`, { method: "POST", body: { final_text: txt, mode: "save" } });
        if (res && res.ok) {
          card.classList.add("is-fly-right");
          showToast("Staged to Shaker for review (not posted).");
          swipeDraftCache.delete(String(cur.id));
          setTimeout(async () => {
            state.socialItems = (state.socialItems || []).filter((it) => String(it.id) !== String(cur.id));
            state.socialSelectedId = null;
            renderSocial();
            await loadSocial();
          }, 180);
        } else {
          card.dataset.busy = "0";
          showToast((res && res.data && res.data.message) || "Could not stage reply.", true);
        }
      } catch {
        card.dataset.busy = "0";
        showToast("Stage to Shaker failed.", true);
      }
    };

    if (ta) {
      syncSwipeCharBar(ta.value.length);
      ta.addEventListener("input", () => {
        swipeDraftCache.set(String(cur.id), ta.value);
        syncSwipeCharBar(ta.value.length);
        if (typeof queueWorkbenchPreflight === "function") queueWorkbenchPreflight(cur, ta.value);
      });
      if (activeText && typeof runWorkbenchPreflight === "function") {
        runWorkbenchPreflight(cur, activeText);
      }
    }
    if (draftBtn) {
      draftBtn.addEventListener("click", async () => {
        draftBtn.disabled = true;
        const orig = draftBtn.textContent;
        draftBtn.textContent = "Drafting...";
        const askB = $("btn-swipe-ask");
        if (askB) { askB.disabled = true; askB.classList.add("is-busy"); }
        try {
          const { ok, data } = await api(`/api/social/${encodeURIComponent(cur.id)}/delta-draft`, { method: "POST", body: {} });
          if (ok && data) {
            const drafted = (data.item && (data.item.proofed_reply || data.item.user_reply || data.item.final_text)) || data.draft || data.reply || "";
            if (drafted && ta) {
              ta.value = drafted;
              swipeDraftCache.set(String(cur.id), drafted);
              syncSwipeCharBar(drafted.length);
              if (typeof runWorkbenchPreflight === "function") runWorkbenchPreflight(cur, drafted);
              showToast("Cavalier drafted a receipt-backed reply.");
            } else {
              await loadSocial();
            }
          } else {
            showToast((data && data.message) || "Draft failed.", true);
          }
        } catch {
          showToast("Draft request failed.", true);
        } finally {
          draftBtn.disabled = false;
          draftBtn.textContent = orig;
          const askE = $("btn-swipe-ask");
          if (askE) { askE.disabled = false; askE.classList.remove("is-busy"); }
        }
      });
    }
    const askBtn = $("btn-swipe-ask");
    if (askBtn && draftBtn) askBtn.addEventListener("click", () => { if (!draftBtn.disabled) draftBtn.click(); });
    const proofBtn = $("btn-swipe-proof");
    if (proofBtn) {
      proofBtn.addEventListener("click", async () => {
        const txt = (ta && ta.value || "").trim();
        if (!txt) {
          showToast("Write a reply before proofing.", true);
          if (ta) ta.focus();
          return;
        }
        proofBtn.disabled = true;
        proofBtn.textContent = "Proofing...";
        try {
          const { ok, data } = await api(`/api/social/${encodeURIComponent(cur.id)}/proof`, { method: "POST", body: { user_reply: txt } });
          if (ok) {
            showToast("Proofed by Cavalier.");
            await loadSocial();
          } else {
            showToast((data && (data.message || data.error)) || "Proof failed.", true);
            if (proofBtn.isConnected) {
              proofBtn.disabled = false;
              proofBtn.textContent = "Proof";
            }
          }
        } catch {
          showToast("Proof failed.", true);
          if (proofBtn.isConnected) {
            proofBtn.disabled = false;
            proofBtn.textContent = "Proof";
          }
        }
      });
    }
    if (passBtn) passBtn.addEventListener("click", triggerPass);
    if (stageBtn) stageBtn.addEventListener("click", triggerStage);

    // v49 tactile drag-to-swipe: touch events on phones, pointer events for mouse/pen.
    // Gestures that start in a textarea/input/button/link/select are ignored, and a gesture
    // that turns out mostly vertical (|dy| > |dx|) is released so the page scrolls naturally.
    if (card) {
      const SWIPE_COMMIT = isInboxLane ? 72 : 75;
      card.style.touchAction = "pan-y";
      let active = false, axis = "", startX = 0, startY = 0, dx = 0, pointerId = null;
      const stampPass = $("swipe-stamp-pass");
      const stampStage = $("swipe-stamp-stage");
      const interactive = (t) => Boolean(t && t.closest && t.closest("textarea, input, button, a, select"));
      const paint = () => {
        const rot = Math.max(-12, Math.min(12, dx * 0.05));
        card.style.transform = `translate3d(${dx}px, ${Math.abs(dx) * 0.035}px, 0) rotate(${rot}deg)`;
        const frac = Math.min(1, Math.abs(dx) / SWIPE_COMMIT);
        card.classList.toggle("is-tilting-left", dx < -18);
        card.classList.toggle("is-tilting-right", dx > 18);
        card.classList.toggle("is-armed", Math.abs(dx) >= SWIPE_COMMIT);
        card.style.setProperty("--swipe-glow", frac.toFixed(3));
        if (stampPass) stampPass.style.opacity = dx < -12 ? String(frac) : "0";
        if (stampStage) stampStage.style.opacity = dx > 12 ? String(frac) : "0";
      };
      const reset = () => {
        card.classList.remove("is-dragging", "is-tilting-left", "is-tilting-right", "is-armed");
        card.style.removeProperty("--swipe-glow");
        if (stampPass) stampPass.style.opacity = "0";
        if (stampStage) stampStage.style.opacity = "0";
      };
      const begin = (x, y) => {
        if (card.dataset.busy === "1") return false;
        active = true; axis = ""; startX = x; startY = y; dx = 0;
        return true;
      };
      const move = (x, y) => {
        if (!active) return false;
        const mx = x - startX, my = y - startY;
        if (!axis) {
          const ax = Math.abs(mx);
          const ay = Math.abs(my);
          if (ax < 14 && ay < 14) return false;
          if (ax > ay * 1.25) axis = "x";
          else if (ay > ax * 1.25) { active = false; return false; }
          else return false;
          card.classList.add("is-dragging");
        }
        dx = mx;
        paint();
        return true;
      };
      const finish = (cancelled) => {
        if (!active) return;
        active = false;
        const wasX = axis === "x";
        axis = "";
        reset();
        if (!wasX) { card.style.transform = ""; return; }
        if (!cancelled && dx <= -SWIPE_COMMIT) { triggerPass(); return; }
        if (!cancelled && dx >= SWIPE_COMMIT) { card.style.transform = ""; triggerStage(); return; }
        card.classList.add("is-springing");
        card.style.transform = "";
        setTimeout(() => card.classList.remove("is-springing"), 420);
      };
      card.addEventListener("touchstart", (e) => {
        if (e.touches.length !== 1 || interactive(e.target)) { active = false; return; }
        const t = e.touches[0];
        begin(t.clientX, t.clientY);
      }, { passive: true });
      card.addEventListener("touchmove", (e) => {
        if (!active || e.touches.length !== 1) return;
        const t = e.touches[0];
        if (move(t.clientX, t.clientY) && e.cancelable) e.preventDefault();
      }, { passive: false });
      card.addEventListener("touchend", () => finish(false));
      card.addEventListener("touchcancel", () => finish(true));
      card.addEventListener("pointerdown", (e) => {
        if (e.pointerType === "touch" || e.button !== 0 || interactive(e.target)) return;
        if (!begin(e.clientX, e.clientY)) return;
        pointerId = e.pointerId;
        try { card.setPointerCapture(e.pointerId); } catch {}
        if (e.cancelable) e.preventDefault();
      });
      card.addEventListener("pointermove", (e) => {
        if (e.pointerType === "touch" || e.pointerId !== pointerId) return;
        if (move(e.clientX, e.clientY) && e.cancelable) e.preventDefault();
      });
      const endPointer = (e, cancelled) => {
        if (e.pointerType === "touch" || e.pointerId !== pointerId) return;
        pointerId = null;
        try { card.releasePointerCapture(e.pointerId); } catch {}
        finish(cancelled);
      };
      card.addEventListener("pointerup", (e) => endPointer(e, false));
      card.addEventListener("pointercancel", (e) => endPointer(e, true));
    }

    if (!swipeKeyBound) {
      swipeKeyBound = true;
      window.addEventListener("keydown", (e) => {
        if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
        const onDeck = (state.socialTab === "scout" && scoutViewMode === "swipe")
          || (state.socialTab === "inbox" && inboxViewMode === "swipe");
        if (state.activePage !== "social" || !onDeck) return;
        if (isSwipeTypingTarget(document.activeElement) || isSwipeTypingTarget(e.target)) return;
        if (hasOpenModalOverlay()) return;
        const k = String(e.key || "");
        if (k === "ArrowLeft") {
          const btn = $("btn-swipe-pass");
          if (btn) { e.preventDefault(); btn.click(); }
          return;
        }
        const kl = k.toLowerCase();
        if (kl === "e") {
          const expBtn = $("btn-swipe-source-expand");
          if (expBtn) {
            e.preventDefault();
            e.stopImmediatePropagation();
            expBtn.click();
          }
          return;
        }
        if (kl === "c") {
          const copyBtn = $("btn-swipe-source-copy");
          if (copyBtn) {
            e.preventDefault();
            e.stopImmediatePropagation();
            copyBtn.click();
          }
          return;
        }
        if (kl === "u") {
          if (pendingPass && !pendingPass.settled) {
            e.preventDefault();
            e.stopImmediatePropagation();
            undoPendingPass();
          }
          return;
        }
        if (k === "?") {
          if ($("swipe-kbd-legend")) {
            e.preventDefault();
            e.stopImmediatePropagation();
            toggleSwipeKbdLegend();
          }
        }
      }, true);
    }
  }

function renderSocial() {
    const meta = state.socialMeta || {};
    const counts = meta.counts || { scout: 0, studio: 0, inbox: 0, saved: 0, queued: 0, shipped: 0 };
    const xb = meta.x_bridge || {};
    const nl = meta.nl || xb.nl || {};
    const armed = Boolean(meta.shaker_armed);

    if ($("social-cnt-scout")) $("social-cnt-scout").textContent = String(counts.scout || 0);
    if ($("social-cnt-studio")) $("social-cnt-studio").textContent = String(counts.studio || 0);
    if ($("social-cnt-inbox")) $("social-cnt-inbox").textContent = String(counts.inbox || 0);
    if ($("social-cnt-queue")) $("social-cnt-queue").textContent = String((counts.saved || 0) + (counts.queued || 0));
    if ($("social-cnt-shipped")) $("social-cnt-shipped").textContent = String(counts.shipped || 0);

    const nlPill = $("social-nl-pill");
    if (nlPill) {
      const hasNl = typeof nl.awake === "boolean";
      const clock = nl.nl_clock || "--:--";
      const nlText = !hasNl ? "NL --:--" : `NL ${clock}`;
      nlPill.innerHTML = `<span class="led-dot ${!hasNl ? "" : nl.awake ? "is-pass" : "is-warn"}"></span><span class="soc-chip-text mono">${esc(nlText)}</span>`;
      nlPill.title = !hasNl
        ? "Newfoundland clock unavailable"
        : nl.awake
          ? `${nlText}. Newfoundland active window: ${nl.wake_nl || ""} to ${nl.sleep_nl || ""}`
          : `NL sleep ${clock}. Next wake around ${nl.next_wake_nl || ""}`;
    }

    renderRailXPulse(xb);
    syncOverrideFromMeta(meta, xb);
        const setKpi = (id, v) => { const n = $(id); if (n) n.textContent = String(v || 0); };
    setKpi("mc-kpi-inbox", counts.inbox || 0);
    setKpi("mc-kpi-scout", counts.scout || 0);
    setKpi("mc-kpi-studio", counts.studio || 0);
    setKpi("mc-kpi-shipped", Number(counts.shipped || 0) + Number(counts.queued || 0));
    document.querySelectorAll("[data-kpi-tab]").forEach((k) => {
      k.classList.toggle("is-active", k.getAttribute("data-kpi-tab") === state.socialTab);
    });
    const xPill = $("social-x-pill");
    if (xPill) {
      const st = xb.online ? (xb.session_state || "UNCHECKED") : "OFFLINE";
      const dotCls = st === "READY" ? "is-pass" : (st === "OFFLINE" || st === "CIRCUIT_OPEN") ? "is-fail" : "is-warn";
      const xText = xb.session_handle || getPersona().handle || "@operator";
      xPill.innerHTML = `<span class="led-dot ${dotCls}"></span><span class="soc-chip-text mono">${esc(xText)}</span>`;
      xPill.title = xb.circuit_reason || `X Bridge session: ${st}`;
    }

    // Shaker chip: only shows a time when a queued item has a stored scheduled timestamp.
    const shDot = $("social-shaker-dot");
    const shLbl = $("social-shaker-label");
    const queuedCount = Number(counts.queued || 0);
    let shDetail = "Shaker off";
    const shVisible = armed ? "Shaker" : "Shaker off";
    if (armed) {
      shDetail = "Shaker armed";
      const nextQueued = (state.socialItems || [])
        .filter((i) => i.status === "QUEUED" && i.scheduled_at_utc && !Number.isNaN(Date.parse(i.scheduled_at_utc)))
        .sort((a, b) => Date.parse(a.scheduled_at_utc) - Date.parse(b.scheduled_at_utc))[0];
      if (queuedCount > 0 && nl.awake === false) {
        shDetail = `Shaker armed, sleeping until ${nl.next_wake_nl || "NL wake"}`;
      } else if (nextQueued) {
        shDetail = `Shaker armed, ${queuedCount} in ${fmtShortEta(nextQueued.scheduled_at_utc)}`;
      } else if (queuedCount > 0) {
        shDetail = `Shaker armed, ${queuedCount} queued`;
      }
    }
    if (shDot) shDot.className = `led-dot ${armed ? "is-brass" : "is-warn"}`;
    if (shLbl) shLbl.textContent = shVisible;
    if ($("btn-social-shaker-toggle")) $("btn-social-shaker-toggle").title = `${shDetail}. Click to ${armed ? "pause" : "arm"} Shaker.`;

    const afOn = Boolean(meta.auto_fetch);
    const afEta = afOn && meta.auto_discover_next_utc ? fmtShortEta(meta.auto_discover_next_utc) : "";
    const afDetail = afOn ? `Auto-Scout on${afEta ? `, next ${afEta}` : ""}` : "Auto-Scout off";
    const afPill = $("social-autoscout-pill");
    if (afPill) {
      const afDot = $("social-autoscout-dot");
      const afLbl = $("social-autoscout-label");
      if (afDot) afDot.className = `led-dot ${afOn ? "is-pass" : ""}`;
      if (afLbl) afLbl.textContent = afOn ? "Auto-Scout" : "Auto-Scout off";
      afPill.title = `${afDetail}${afOn && meta.auto_discover_next_utc ? ` (${fmtRelativeEta(meta.auto_discover_next_utc)})` : ""}. Click to ${afOn ? "pause" : "enable"}.`;
      afPill.setAttribute("aria-pressed", String(afOn));
    }
    const afBtn = $("btn-social-auto-fetch");
    if (afBtn) {
      const nxt = meta.auto_discover_next_utc ? ` (${fmtRelativeEta(meta.auto_discover_next_utc)})` : "";
      afBtn.textContent = afOn ? `Auto-Scout: ON${nxt}` : "Auto-Scout: OFF";
      afBtn.classList.toggle("hw-btn-primary", afOn);
    }

    document.querySelectorAll("[data-social-tab]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-social-tab") === state.socialTab);
    });

    const isDesk = ["scout", "studio", "inbox"].includes(state.socialTab);
    if ($("social-scout-bar")) $("social-scout-bar").classList.toggle("hidden", state.socialTab !== "scout");
    $("social-pane-desk").classList.toggle("hidden", !isDesk);
    $("social-pane-queue").classList.toggle("hidden", state.socialTab !== "queue");
    $("social-pane-shipped").classList.toggle("hidden", state.socialTab !== "shipped");
    if ($("social-pane-playbook")) $("social-pane-playbook").classList.toggle("hidden", state.socialTab !== "playbook");

    const hub = hubApi();
    if (hub) hub.onSocialRender();
    if (state.socialTab === "playbook" && hub) hub.renderPlaybook();
    if (state.socialTab === "scout") renderScoutNiches();
    if (isDesk) renderSocialDesk();
    if (state.socialTab === "queue") renderSocialQueue();
    if (state.socialTab === "shipped") renderSocialShipped();
  }

  function renderScoutNiches() {
    const niches = (state.socialMeta && Array.isArray(state.socialMeta.niches)) ? state.socialMeta.niches : [];
    const chipsEl = $("social-niche-chips");
    if (chipsEl) {
      chipsEl.innerHTML = niches.filter((n) => n.enabled !== false).map((n) =>
        `<button type="button" class="niche-chip mono" data-scout-niche="${esc(n.id)}" title="${esc(n.query)}"><span class="led-dot is-brass"></span>${esc(n.label)}</button>`
      ).join("") || `<span class="mono muted" style="font-size:11px">Open Tools, then Manage Niches to add topics.</span>`;
      chipsEl.querySelectorAll("[data-scout-niche]").forEach((btn) => {
        btn.addEventListener("click", () => runNicheScout({ niche_id: btn.getAttribute("data-scout-niche") }, btn));
      });
    }
    const mgrEl = $("social-niche-manage-list");
    if (mgrEl) {
      mgrEl.innerHTML = niches.map((n, idx) => `
        <div class="niche-manage-row mono">
          <div style="min-width:0;overflow:hidden;text-overflow:ellipsis">
            <strong style="color:var(--ink)">${esc(n.label)}</strong>
            <span class="muted"> · ${esc(n.query)}</span>
          </div>
          <button type="button" class="hw-btn hw-btn-sm" data-niche-del="${idx}">Remove</button>
        </div>
      `).join("");
      mgrEl.querySelectorAll("[data-niche-del]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const i = Number(btn.getAttribute("data-niche-del"));
          const next = niches.filter((_, idx) => idx !== i);
          const { ok } = await api("/api/social/niches", { method: "POST", body: { niches: next } });
          if (ok) { showToast("Niche removed"); await loadSocial(); }
        });
      });
    }
  }

  async function runNicheScout(payload, triggerBtn = null) {
    const origHtml = triggerBtn ? triggerBtn.innerHTML : "";
    if (triggerBtn) { triggerBtn.disabled = true; triggerBtn.textContent = "Scouting..."; }
    const { ok, data } = await api("/api/social/scout", { method: "POST", body: { ...payload, manual_override: true } });
    if (triggerBtn) { triggerBtn.disabled = false; triggerBtn.innerHTML = origHtml; }
    if (ok) {
      const added = (data && data.ingested && data.ingested.added) || 0;
      const found = (data && data.found) || 0;
      showToast(`Scouted "${data.niche_tag || "X"}": ${found} seen, ${added} new posts added.`);
      state.socialTab = "scout";
      await Promise.all([loadSocial(), refreshStatus(true)]);
    } else {
      showToast((data && (data.reason || data.message || data.error)) || "Scout blocked", true);
    }
  }


  /* ============================================================
   * v34 REQ-23: triage filter pills + inline Expand / Collapse
   * Pure client-side views over state.socialItems. A pill click re-renders the card list only,
   * so the open workbench (and any unsaved reply) is never rebuilt by a filter change.
   * ============================================================ */
  const TRIAGE_LONG_CHARS = 240;
  const TRIAGE_KEY = "cavalier.triageFilter";
  const isPendingStatus = (it) => it.status === "INBOX" || it.status === "DRAFTING";
  const TRIAGE_FILTERS = {
    scout: [
      { id: "all", label: "All", test: () => true },
      { id: "top", label: "Top 75+", test: (it) => Number(it.scout_score || 0) >= 75 },
      { id: "proofed", label: "Proofed", test: (it) => it.status === "PROOFED" },
      { id: "new", label: "New", test: (it) => it.status === "INBOX" },
    ],
    inbox: [
      { id: "all", label: "All", test: () => true },
      { id: "pending", label: "Pending", test: isPendingStatus },
      { id: "media", label: "With Media", test: (it) => Boolean(it.media_path) },
      {
        id: "replies", label: "Replies",
        // A reply is anything X threads under a parent: an explicit reply/comment kind, a stored
        // parent URL, or a mention that opens with an @handle (how X renders in-thread replies).
        test: (it) => ["reply", "comment"].includes(String(it.kind || "")) || Boolean(it.parent_url)
          || /^\s*@\w/.test(String(it.source_text || "")),
      },
    ],
  };
  const triage = { filter: { scout: "all", inbox: "all" }, expanded: new Set() };
  try {
    const saved = JSON.parse(localStorage.getItem(TRIAGE_KEY) || "{}");
    ["scout", "inbox"].forEach((lane) => {
      if (TRIAGE_FILTERS[lane].some((f) => f.id === saved[lane])) triage.filter[lane] = saved[lane];
    });
  } catch {}

  function triageActiveDef(lane) {
    const defs = TRIAGE_FILTERS[lane];
    return defs.find((f) => f.id === triage.filter[lane]) || defs[0];
  }
  function setTriageFilter(lane, id) {
    if (!TRIAGE_FILTERS[lane] || !TRIAGE_FILTERS[lane].some((f) => f.id === id)) return;
    triage.filter[lane] = id;
    try { localStorage.setItem(TRIAGE_KEY, JSON.stringify(triage.filter)); } catch {}
    renderSocialDesk({ listOnly: true });
    const pill = $("social-list-col") && $("social-list-col").querySelector(`[data-triage-filter="${id}"]`);
    if (pill) pill.focus({ preventScroll: true });
  }
  function triagePillBarHtml(lane, items) {
    const active = triageActiveDef(lane).id;
    const label = lane === "scout" ? "Filter Scout cards" : "Filter Inbox cards";
    return `<div class="triage-pills" role="group" aria-label="${label}">${TRIAGE_FILTERS[lane].map((f) => {
      const n = items.filter(f.test).length;
      const on = f.id === active;
      return `<button type="button" class="triage-pill mono${on ? " is-active" : ""}" data-triage-filter="${f.id}" aria-pressed="${on}" title="${esc(f.label)}: ${n} card${n === 1 ? "" : "s"}">${esc(f.label)}<span class="triage-pill-count">${n}</span></button>`;
    }).join("")}</div>`;
  }
  /* Body text with an inline Expand / Collapse toggle once it runs past ~240 chars. */
  function triageBodyHtml(id, text, cls) {
    const t = String(text || "");
    const long = t.length > TRIAGE_LONG_CHARS;
    const open = long && triage.expanded.has(id);
    const body = `<div class="${cls}${long ? " is-long" : ""}${open ? " is-expanded" : ""}" data-triage-body="${esc(id)}">${esc(t)}</div>`;
    if (!long) return body;
    return `${body}<button type="button" class="triage-expand mono" data-triage-expand="${esc(id)}" aria-expanded="${open}">${open ? "Collapse" : "Expand"}<span class="triage-expand-chev" aria-hidden="true"></span></button>`;
  }
  function bindTriageExpand(root) {
    root.querySelectorAll("[data-triage-expand]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const id = btn.getAttribute("data-triage-expand");
        const open = !triage.expanded.has(id);
        if (open) triage.expanded.add(id); else triage.expanded.delete(id);
        const scope = btn.parentElement || root;
        scope.querySelectorAll(`[data-triage-body="${CSS.escape(id)}"]`).forEach((b) => b.classList.toggle("is-expanded", open));
        btn.setAttribute("aria-expanded", String(open));
        btn.firstChild.textContent = open ? "Collapse" : "Expand";
      });
      btn.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") e.stopPropagation(); });
    });
  }
  function isVideoMediaUrl(u) {
    return /\.mp4(?:$|\?)/i.test(String(u || ""));
  }
  function triageThumbHtml(it, group) {
    const url = mediaUrlForPath(it.media_path);
    if (!url) return "";
    const name = String(it.media_path).split("/").pop();
    if (isVideoMediaUrl(url)) {
      return `<video class="triage-thumb" src="${esc(url)}" muted playsinline preload="metadata"></video>`;
    }
    return `<img class="triage-thumb" src="${esc(url)}" alt="Attached image ${esc(name)}" loading="lazy" decoding="async" data-lightbox="${esc(group)}" data-lightbox-name="${esc(name)}">`;
  }

  function paintTriageList(listEl, deskEl, items, lane) {
    const isScout = lane === "scout";
    const active = triageActiveDef(lane);
    const visible = items.filter(active.test);
    const rank = new Map(items.map((it, i) => [it.id, i + 1]));
    const selItem = items.find((i) => i.id === state.socialSelectedId) || null;
    const selHidden = selItem && !visible.includes(selItem);
    const showAll = `<button type="button" class="triage-note-btn mono" data-triage-filter="all">Show all</button>`;
    const note = selHidden
      ? `<div class="triage-note mono" role="status"><span>Selected ${esc(selItem.author_handle || "card")} is hidden by "${esc(active.label)}"</span>${showAll}</div>`
      : "";

    const cardsHtml = visible.map((it) => {
      const sel = it.id === state.socialSelectedId;
      const m = it.metrics || {};
      const statBits = [m.replies ? `${m.replies} repl` : "", m.likes ? `${m.likes} likes` : ""].filter(Boolean).join(" · ");
      const head = `<span><strong>${esc(it.author_handle || "Post")}</strong>${pbBadge(it.author_handle)}${statBits ? ` <span class="muted">· ${esc(statBits)}</span>` : ""}</span>`;
      const text = triageBodyHtml(it.id, it.source_text || it.user_reply || "(Empty)", "social-card-text");
      if (!isScout) {
        const badge = `<span class="pill ${it.status === "PROOFED" ? "pill-sage" : ""}">${esc(it.status)}</span>`;
        return `<div class="social-card is-triage ${sel ? "is-selected" : ""}" role="button" tabindex="0" data-social-select="${esc(it.id)}">
          <div class="social-card-head mono">${head}${badge}</div>
          ${text}
          ${triageThumbHtml(it, "inbox")}
          <div class="social-card-actions">
            <button type="button" class="card-act-btn mono" data-triage-draft="${esc(it.id)}">Draft</button>
            <button type="button" class="card-act-btn mono" data-triage-archive="${esc(it.id)}">Archive</button>
            ${it.updated_at || it.created_at ? `<span class="social-card-age mono">${esc(relAge(it.updated_at || it.created_at))}</span>` : ""}
          </div>
        </div>`;
      }
      const badge = it.scout_score
        ? `<span class="pill pill-brass">#${rank.get(it.id)} · ${it.scout_score}</span>`
        : `<span class="pill ${it.status === "PROOFED" ? "pill-sage" : ""}">${esc(it.status)}</span>`;
      // v47: LAYA 140T System-1 read, stored at ingest. Shown only when Laya answered.
      const layaLbl = { builder_signal: "Builder", casual_chatter: "Chatter", spam_or_hype: "Hype" }[it.laya_label] || "";
      const layaChip = layaLbl ? `<span class="pill laya-chip" data-laya="${esc(it.laya_label)}" title="LAYA 140T System-1 read${it.laya_ms ? ` in ${esc(String(it.laya_ms))} ms` : ""}">Laya · ${layaLbl}</span>` : "";
      // Scout cards are a div[role=button] (not <button>) so the Expand toggle can nest validly.
      return `<div class="social-card is-triage is-scout ${sel ? "is-selected" : ""}" role="button" tabindex="0" data-social-select="${esc(it.id)}">
        <div class="social-card-head mono">${head}${layaChip}${badge}</div>
        ${text}
        ${it.scout_angle ? `<div class="social-card-angle">${esc(it.scout_angle)}</div>` : ""}
      </div>`;
    }).join("");
    const emptyHtml = `<div class="triage-empty mono"><span>No ${isScout ? "Scout" : "Inbox"} cards match "${esc(active.label)}".</span>${showAll}</div>`;
    listEl.innerHTML = triagePillBarHtml(lane, items) + note + (visible.length ? cardsHtml : emptyHtml);

    listEl.querySelectorAll("[data-triage-filter]").forEach((b) => {
      b.addEventListener("click", (e) => { e.stopPropagation(); setTriageFilter(lane, b.getAttribute("data-triage-filter")); });
    });
    bindTriageExpand(listEl);
    listEl.querySelectorAll("[data-triage-draft]").forEach((b) => {
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        state.socialSelectedId = b.getAttribute("data-triage-draft");
        renderSocialDesk();
        socialFocusEditor();
      });
    });
    listEl.querySelectorAll("[data-triage-archive]").forEach((b) => {
      b.addEventListener("click", async (e) => {
        e.stopPropagation();
        const id = b.getAttribute("data-triage-archive");
        const it = items.find((x) => x.id === id);
        const raw = String((it && it.author_handle) || "").trim();
        const handle = raw ? (raw.charAt(0) === "@" ? raw : `@${raw}`) : "mention";
        b.disabled = true;
        const { ok, data } = await api("/api/social/bulk-archive", { method: "POST", body: { ids: [id] } });
        if (ok && data && Number(data.archived_count || 0) > 0) {
          showToast(`Dismissed ${handle}`);
          if (state.socialSelectedId === id) state.socialSelectedId = null;
          await Promise.all([loadSocial(), refreshStatus(true)]);
        } else {
          b.disabled = false;
          showToast((data && (data.message || data.error)) || "Archive failed", true);
        }
      });
    });
    listEl.querySelectorAll(".social-card.is-triage").forEach((card) => {
      card.addEventListener("keydown", (e) => {
        if ((e.key === "Enter" || e.key === " ") && e.target === card) {
          e.preventDefault();
          e.stopPropagation();
          card.click();
        }
      });
    });

    listEl.querySelectorAll("[data-social-select]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pickedId = btn.getAttribute("data-social-select");
        state.socialSelectedId = pickedId;
        if (window.innerWidth < 900) deskEl.classList.add("mobile-editing");
        renderSocialDesk();
        // Auto-draft delta reply smoothly if this Scout post has no draft yet
        if (isScout) {
          const picked = items.find((x) => x.id === pickedId);
          const hasText = picked && Boolean(picked.final_text || picked.proofed_reply || picked.user_reply);
          if (picked && !hasText && !state.autoDraftedIds[pickedId]) {
            state.autoDraftedIds[pickedId] = true;
            const dBtn = $("btn-wb-delta");
            if (dBtn) dBtn.click();
          }
        }
      });
    });
  }

  function renderSocialDesk(opts = {}) {
    const tab = state.socialTab;
    const isScout = tab === "scout";
    const isStudio = tab === "studio";
    const deskEl = $("social-pane-desk");
    const listEl = $("social-list-col");
    const wbEl = $("social-workbench");

    let items = [];
    const pendingId = pendingPass && !pendingPass.settled ? String(pendingPass.item.id) : "";
    if (isScout) {
      items = state.socialItems
        .filter((i) => i.kind === "scout" && ["INBOX", "DRAFTING", "PROOFED"].includes(i.status) && String(i.id) !== pendingId)
        .sort((a, b) => Number(b.scout_score || 0) - Number(a.scout_score || 0));
    } else if (isStudio) {
      deskEl.classList.remove("is-swipe-mode");
      const studioItems = state.socialItems
        .filter((i) => (i.kind === "studio" || i.kind === "new_post") && ["INBOX", "DRAFTING", "PROOFED", "SAVED"].includes(i.status));
      renderStudioDesk(studioItems);
      return;
    } else {
      items = state.socialItems
        .filter((i) => !["scout", "studio", "new_post"].includes(i.kind) && ["INBOX", "DRAFTING", "PROOFED"].includes(i.status) && String(i.id) !== pendingId);
    }

    if (!items.length) {
      deskEl.classList.remove("mobile-editing", "is-swipe-mode");
      state.socialDirty = false;
      listEl.innerHTML = isScout
        ? emptyState("No scouted posts yet.", "Tap a niche chip above to pull ranked threads.")
        : emptyState("Inbox is clear.", "Pull fresh @mentions whenever you are ready to reply.", "Pull @Mentions", () => $("btn-social-pull-mentions").click());
      wbEl.innerHTML = `<div style="margin:auto">${emptyState("Nothing selected.", "Pick an item on the left or start one with + New Post.")}</div>`;
      return;
    }

    const lane = isScout ? "scout" : "inbox";
    if (!state.socialSelectedId || !items.some((i) => i.id === state.socialSelectedId)) {
      const firstVisible = items.find(triageActiveDef(lane).test);
      state.socialSelectedId = (firstVisible || items[0]).id;
    }

    const useSwipe = isScout ? scoutViewMode === "swipe" : inboxViewMode === "swipe";
    if (useSwipe) {
      renderScoutSwipeDeck(listEl, deskEl, items, lane);
      return;
    }
    deskEl.classList.remove("is-swipe-mode");
    paintTriageList(listEl, deskEl, items, lane);
    const modeIdx = Math.max(0, items.findIndex((i) => i.id === state.socialSelectedId));
    if (isScout) {
      listEl.insertAdjacentHTML("afterbegin", renderScoutModeBar(items.length, modeIdx));
      bindScoutModeBar(listEl);
    } else {
      listEl.insertAdjacentHTML("afterbegin", renderInboxModeBar(items.length, modeIdx));
      bindInboxModeBar(listEl);
    }
    if (opts.listOnly) return;

    const cur = items.find((i) => i.id === state.socialSelectedId) || items[0];
    const activeText = cur.final_text || cur.proofed_reply || cur.user_reply || "";
    const hasRawDiff = Boolean(cur.user_reply && cur.proofed_reply && cur.user_reply.trim() !== cur.proofed_reply.trim());
    const pf = cur.proof_preflight || null;
    const laya = cur.laya_verdict || null;
    const notes = Array.isArray(cur.proof_notes) ? cur.proof_notes : [];
    const charCap = isStudio ? 4000 : 280;

    const pfLeds = (pf && Array.isArray(pf.checks))
      ? `<div class="wb-led-strip">${pf.checks.map((c) => `<span class="wb-led-pill mono ${c.passed ? "" : "is-fail"}" title="${esc(c.detail || "")}"><span class="led-dot ${c.passed ? "is-pass" : "is-fail"}"></span>${esc(c.label || c.id)}</span>`).join("")}</div>`
      : "";

    const layaChip = (laya && laya.verdict)
      ? `<span class="soc-chip mono"><span class="led-dot ${laya.verdict === "SAFE" ? "is-pass" : "is-warn"}"></span>LAYA ${esc(laya.verdict)}${laya.latency_ms ? " · " + laya.latency_ms + "ms" : ""}</span>`
      : "";

    let topContextHtml = "";
    if (isStudio) {
      const mUrl = mediaUrlForPath(cur.media_path);
      const mediaOpts = [`<option value="">No image attached (text-only post)</option>`]
        .concat((state.socialMedia || []).map((f) =>
          `<option value="${esc(f.path)}" ${cur.media_path === f.path ? "selected" : ""}>${esc(f.name)}</option>`
        )).join("");
      topContextHtml = `
        <div class="form-row-2">
          <input type="text" id="wb-studio-tag" class="mfd-input mono" value="${esc(cur.niche_tag || "")}" placeholder="Series / Thread label (e.g. Thaladex Launch 1/4)">
          <input type="text" id="wb-studio-title" class="mfd-input" value="${esc(cur.source_text || "")}" placeholder="Short post note or title">
        </div>
        <div class="studio-media-card">
          <div class="studio-media-controls">
            <span class="mono muted" style="font-size:11px">16:9 Image (max 1):</span>
            <select id="wb-media-select" class="studio-media-select mono">${mediaOpts}</select>
            <label class="hw-btn hw-btn-sm" style="cursor:pointer">
              Upload PNG/JPG
              <input type="file" id="wb-media-upload" accept="image/png,image/jpeg,image/webp" class="hidden">
            </label>
          </div>
          ${mUrl ? (isVideoMediaUrl(mUrl) ? `<video src="${esc(mUrl)}" controls playsinline preload="metadata" class="studio-media-preview"></video>` : `<img src="${esc(mUrl)}" alt="Attached 16:9 preview" class="studio-media-preview">`) : ""}
        </div>
      `;
    } else {
      topContextHtml = `
        <div class="social-quote-box">
          <div class="social-quote-head mono">
            <span><strong>${esc(cur.author_handle || getPersona().handle || "@operator")}</strong> <span class="muted">· ${esc(cur.niche_tag || cur.kind)}</span></span>
            ${xHref(cur.source_url) ? `<a href="${esc(xHref(cur.source_url))}" target="_blank" rel="noopener" style="color:var(--champagne-soft);text-decoration:none">Open on X <span class="ext-arrow" aria-hidden="true"></span></a>` : ""}
          </div>
          ${triageBodyHtml(`wb-${cur.id}`, cur.source_text || "", "social-quote-body")}
        </div>
        ${cur.scout_angle ? `<div class="scout-angle-banner"><strong class="mono" style="margin-right:6px">ANGLE:</strong>${esc(cur.scout_angle)}</div>` : ""}
      `;
    }

    wbEl.innerHTML = `
      <div class="wb-scroll-body">
        <button type="button" id="btn-wb-mobile-back" class="hw-btn hw-btn-sm wb-mobile-back"><span class="chev chev-left" aria-hidden="true"></span> Back to List</button>
        ${preflightBarShellHtml()}
        ${topContextHtml}

        <div class="wb-composer-card">
          <div class="wb-composer-bar">
            <div class="wb-composer-pills">
              <span class="mono muted" style="font-size:11px">${isStudio ? "POST COPY (X PREMIUM)" : "YOUR REPLY"}</span>
              <span class="soc-chip mono" id="wb-char-pill">${activeText.length} / ${charCap}</span>
              ${layaChip}
            </div>
            <div class="wb-composer-pills">
              ${!isStudio ? `<button type="button" id="btn-wb-delta" class="hw-btn hw-btn-sm">Draft Delta</button><button type="button" id="btn-wb-chat-cavalier" class="hw-btn hw-btn-sm">Chat with Cavalier</button>` : ""}
              <button type="button" id="btn-wb-evidence" class="hw-btn hw-btn-sm" title="Attach a verified Dossier or Blinded Council citation block">Attach Evidence</button>
              <button type="button" id="btn-wb-proof" class="hw-btn hw-btn-sm">Proof with Cavalier</button>
              ${hasRawDiff ? `<button type="button" id="btn-wb-revert" class="hw-btn hw-btn-sm" title="Restore your raw text">Revert</button>` : ""}
            </div>
          </div>
          <div id="wb-evidence-mount" class="ev-picker-mount" hidden></div>
          <textarea id="wb-editor" class="wb-textarea ${isStudio ? "is-studio" : ""}" placeholder="${isStudio ? "Write your X post here (plain English up front, concrete receipts, zero em/en dashes)..." : "Write your reply in your own words, or tap Draft Delta for a Thaladex-backed starter..."}">${esc(activeText)}</textarea>
          ${charBudgetHtml("wb-editor", activeText.length, isStudio ? "Post" : "Reply", charCap)}
        </div>

        ${pfLeds}
        ${notes.length ? `<div class="wb-notes-line mono">Cavalier: ${esc(notes.join(" · "))}</div>` : ""}
      </div>

      <div class="wb-footer-bar">
        <div class="wb-footer-left">
          <button type="button" id="btn-wb-archive" class="hw-btn hw-btn-sm">${isStudio ? "Archive" : "Skip"}</button>
          <button type="button" id="btn-wb-save" class="hw-btn hw-btn-sm">${isStudio ? "Save Draft" : "Save Only"}</button>
        </div>
        <div class="wb-footer-right">
          <span class="mono muted" style="font-size:11px">2-9m random NL delta</span>
          <button type="button" id="btn-wb-queue" class="hw-btn hw-btn-primary">Queue in Shaker</button>
        </div>
      </div>
    `;
    bindTriageExpand(wbEl);

    const ed = $("wb-editor");
    state.socialDirty = false;
    const wbBudget = () => syncCharBudget(wbEl.querySelector('[data-char-budget="wb-editor"]'), ed.value.length, charCap);
    ed.addEventListener("input", () => {
      $("wb-char-pill").textContent = `${ed.value.length} / ${charCap}`;
      wbBudget();
      state.socialDirty = true;
      queueWorkbenchPreflight();
    });
    runWorkbenchPreflight();

    const wbEvidenceBtn = $("btn-wb-evidence");
    const wbEvidenceMount = $("wb-evidence-mount");
    if (wbEvidenceBtn && wbEvidenceMount && ed) {
      const wbEvidencePicker = createEvidencePicker({ api, showToast });
      wbEvidenceBtn.addEventListener("click", () => {
        wbEvidencePicker.toggle(wbEvidenceMount, ed, {
          onInserted: () => { state.socialDirty = true; },
        });
      });
    }

    const backBtn = $("btn-wb-mobile-back");
    if (backBtn) backBtn.addEventListener("click", () => deskEl.classList.remove("mobile-editing"));

    if (isStudio) {
      const selMedia = $("wb-media-select");
      if (selMedia) {
        selMedia.addEventListener("change", async () => {
          await api(`/api/social/${cur.id}/save-reply`, {
            method: "POST",
            body: {
              user_reply: ed.value,
              media_path: selMedia.value,
              niche_tag: $("wb-studio-tag").value.trim(),
              source_text: $("wb-studio-title").value.trim(),
            },
          });
          await loadSocial();
        });
      }
      const upInp = $("wb-media-upload");
      if (upInp) {
        upInp.addEventListener("change", () => {
          const file = upInp.files && upInp.files[0];
          if (!file) return;
          const reader = new FileReader();
          reader.onload = async () => {
            showToast(`Uploading ${file.name}...`);
            const { ok, data } = await api("/api/social/media/upload", {
              method: "POST",
              body: { filename: file.name, data_b64: String(reader.result || "") },
            });
            if (ok && data && data.path) {
              await api(`/api/social/${cur.id}/save-reply`, {
                method: "POST",
                body: {
                  user_reply: ed.value,
                  media_path: data.path,
                  niche_tag: $("wb-studio-tag").value.trim(),
                  source_text: $("wb-studio-title").value.trim(),
                },
              });
              showToast(`Attached ${data.name}`);
              await loadSocial();
            } else {
              showToast((data && data.message) || "Upload failed", true);
            }
          };
          reader.readAsDataURL(file);
        });
      }
    }

    const scChatBtn = $("btn-wb-chat-cavalier");
    if (scChatBtn) {
      scChatBtn.addEventListener("click", () => {
        openChatWithContext({
          kind: "scout_post",
          item_id: cur.id,
          label: `${cur.author_handle || "Post"} (${cur.niche_tag || "Scout"})`,
          returnTab: state.socialTab,
          promptPrefix: `[ACTIVE SCOUT POST id=${cur.id} by ${cur.author_handle} (${cur.source_url || ""})]\nOriginal post: ${cur.source_text}\nAngle: ${cur.scout_angle || ""}\nCurrent draft: ${ed.value}\nUse social_update_post(item_id="${cur.id}", text=...) to save any updated reply directly into 2 Social.\n\n${getPersona().display_name || "Operator"} says: `,
        });
      });
    }
    const deltaBtn = $("btn-wb-delta");
    if (deltaBtn) {
      deltaBtn.addEventListener("click", async () => {
        deltaBtn.disabled = true;
        deltaBtn.textContent = "Drafting...";
        const { ok, data } = await api(`/api/social/${cur.id}/delta-draft`, { method: "POST", body: {} });
        deltaBtn.disabled = false;
        deltaBtn.textContent = "Draft Delta";
        if (ok) { showToast("Delta reply drafted with Thaladex receipts."); await loadSocial(); }
        else showToast((data && data.message) || "Delta draft failed", true);
      });
    }

    $("btn-wb-proof").addEventListener("click", async () => {
      const btn = $("btn-wb-proof");
      btn.disabled = true;
      btn.textContent = "Proofing...";
      const { ok, data } = await api(`/api/social/${cur.id}/proof`, { method: "POST", body: { user_reply: ed.value } });
      btn.disabled = false;
      btn.textContent = "Proof with Cavalier";
      if (ok) { showToast("Proofed by Cavalier + LAYA 140T."); await loadSocial(); }
      else showToast((data && data.message) || "Proof failed", true);
    });

    const revBtn = $("btn-wb-revert");
    if (revBtn) {
      revBtn.addEventListener("click", () => {
        ed.value = cur.user_reply || "";
        $("wb-char-pill").textContent = `${ed.value.length} / ${charCap}`;
        wbBudget();
        queueWorkbenchPreflight();
        showToast("Restored your raw text.");
      });
    }

    $("btn-wb-save").addEventListener("click", async () => {
      const payload = { user_reply: ed.value.trim() };
      if (isStudio) {
        payload.niche_tag = $("wb-studio-tag").value.trim();
        payload.source_text = $("wb-studio-title").value.trim();
        payload.media_path = $("wb-media-select") ? $("wb-media-select").value : (cur.media_path || "");
      }
      const saved = await api(`/api/social/${cur.id}/save-reply`, { method: "POST", body: payload });
      if (!isStudio) {
        await api(`/api/social/${cur.id}/accept`, { method: "POST", body: { final_text: ed.value.trim(), mode: "save" } });
      }
      // v43: soft playbook notes (repeat author, one link, link-drop cap). Advisory only.
      const pbw = saved && saved.data && saved.data.playbook && Array.isArray(saved.data.playbook.warnings) ? saved.data.playbook.warnings : [];
      showToast(pbw.length ? `Saved. Playbook note: ${pbw.map((w) => w.label).join(", ")}. ${pbw[0].detail}` : "Saved safely (not shipping yet).");
      await Promise.all([loadSocial(), refreshStatus(true)]);
    });

    $("btn-wb-queue").addEventListener("click", async () => {
      const txt = ed.value.trim();
      if (!txt) { showToast("Write or draft text first.", true); return; }
      if (isStudio) {
        await api(`/api/social/${cur.id}/save-reply`, {
          method: "POST",
          body: {
            user_reply: txt,
            niche_tag: $("wb-studio-tag").value.trim(),
            source_text: $("wb-studio-title").value.trim(),
            media_path: $("wb-media-select") ? $("wb-media-select").value : (cur.media_path || ""),
          },
        });
      }
      const { ok, data } = await api(`/api/social/${cur.id}/accept`, { method: "POST", body: { final_text: txt, mode: "queue" } });
      if (ok) {
        showToast("Queued in Shaker with randomized NL ETA.");
        state.socialTab = "queue";
        await Promise.all([loadSocial(), refreshStatus(true)]);
      } else {
        showToast((data && data.message) || "Preflight check blocked queueing.", true);
      }
    });

    $("btn-wb-archive").addEventListener("click", async () => {
      const { ok } = await api(`/api/social/${cur.id}/archive`, { method: "POST", body: {} });
      if (ok) {
        deskEl.classList.remove("mobile-editing");
        showToast(isStudio ? "Draft archived" : "Skipped");
        await Promise.all([loadSocial(), refreshStatus(true)]);
      }
    });
  }

  function renderSocialQueue() {
    const queue = state.socialItems
      .filter((i) => ["QUEUED", "SHIPPING", "FAILED"].includes(i.status) || (i.status === "SAVED" && !["studio", "new_post"].includes(i.kind)))
      .sort((a, b) => {
        const rank = (s) => (s === "SHIPPING" ? 0 : s === "QUEUED" ? 1 : s === "SAVED" ? 2 : 3);
        const ra = rank(a.status), rb = rank(b.status);
        if (ra !== rb) return ra - rb;
        const ta = a.scheduled_at_utc || "9999";
        const tb = b.scheduled_at_utc || "9999";
        if (ta !== tb) return ta.localeCompare(tb);
        const pa = String(a.niche_tag || "").match(/\((\d+)\s*\/\s*\d+\)\s*$/);
        const pb = String(b.niche_tag || "").match(/\((\d+)\s*\/\s*\d+\)\s*$/);
        if (pa && pb) return Number(pa[1]) - Number(pb[1]);
        return String(a.id).localeCompare(String(b.id));
      });
    const el = $("social-queue-list");
    if (!queue.length) {
      el.innerHTML = emptyState("Shaker queue is empty.", "Queue a Scout reply or a Studio post and it ships here on a human-paced timer.");
      return;
    }
    // Group queued studio threads so Posts 2..N clearly show sequential verified reply-chain shipping
    const threadGroups = new Map();
    queue.forEach((it) => {
      if (["QUEUED", "SHIPPING"].includes(it.status) && ["studio", "new_post"].includes(it.kind)) {
        const tag = String(it.niche_tag || "");
        const m = tag.match(/^(.*?)\s*\((\d+)\s*\/\s*(\d+)\)\s*$/);
        if (m) {
          const base = m[1].trim().toLowerCase();
          if (!threadGroups.has(base)) threadGroups.set(base, []);
          threadGroups.get(base).push({ id: it.id, num: Number(m[2]), total: Number(m[3]) });
        }
      }
    });
    const linkedMeta = new Map();
    threadGroups.forEach((arr) => {
      if (arr.length >= 2) {
        arr.sort((a, b) => a.num - b.num);
        arr.forEach((entry, pos) => {
          linkedMeta.set(entry.id, { isHead: pos === 0, count: arr.length });
        });
      }
    });

    el.innerHTML = queue.map((it, idx) => {
      const isQueued = it.status === "QUEUED" || it.status === "SHIPPING";
      const lm = linkedMeta.get(it.id);
      const deltaTag = (it.scheduled_delta_secs && (!lm || lm.isHead)) ? ` · +${fmtDelta(it.scheduled_delta_secs)}` : "";
      const etaTag = !isQueued
        ? "Saved (Held)"
        : (lm && !lm.isHead)
          ? "Sequential reply chain (after Post 1)"
          : lm
            ? `${fmtRelativeEta(it.scheduled_at_utc)} · ${lm.count} linked`
            : fmtRelativeEta(it.scheduled_at_utc);
      const mUrl = mediaUrlForPath(it.media_path);
      return `<div class="shaker-item-card">
        <div class="shaker-item-top mono">
          <span>#${idx + 1} · <strong>${esc(it.niche_tag || it.author_handle || getPersona().handle || "@operator")}</strong></span>
          <span style="display:flex;gap:6px;align-items:center">
            <span class="pill ${isQueued ? "pill-brass" : ""}">${esc(it.status)}${esc(deltaTag)}</span>
            <span class="pill pill-sage">${esc(etaTag)}</span>
          </span>
        </div>
        ${it.source_text && !["studio", "new_post"].includes(it.kind) ? `<div class="mono muted" style="font-size:11px">Replying to ${esc(it.author_handle)}: ${esc(it.source_text.slice(0, 140))}</div>` : ""}
        <div class="shaker-item-body">${esc(it.final_text || it.proofed_reply || it.user_reply)}</div>
        ${mUrl ? `<img src="${esc(mUrl)}" alt="Attached 16:9 image" class="studio-media-preview">` : ""}
        ${it.error_message ? `<div class="mono" style="font-size:11px;color:var(--amber)">${esc(it.error_message)}</div>` : ""}
        <div class="shaker-item-actions">
          ${isQueued
            ? `<button type="button" class="hw-btn hw-btn-sm" data-q-hold="${esc(it.id)}">Hold (Pull Back)</button>`
            : `<button type="button" class="hw-btn hw-btn-primary hw-btn-sm" data-q-arm="${esc(it.id)}">Queue in Shaker</button>`}
          <button type="button" class="hw-btn hw-btn-sm" data-q-archive="${esc(it.id)}">Cancel</button>
          ${askBtnHtml("shaker", it.id, it.niche_tag || it.author_handle || "Shaker item")}
        </div>
      </div>`;
    }).join("");

    el.querySelectorAll("[data-q-hold]").forEach((b) => {
      b.addEventListener("click", async () => {
        const { ok } = await api(`/api/social/${b.getAttribute("data-q-hold")}/hold`, { method: "POST", body: {} });
        if (ok) { showToast("Pulled back from Shaker."); await loadSocial(); }
      });
    });
    el.querySelectorAll("[data-q-arm]").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = b.getAttribute("data-q-arm");
        const it = queue.find((x) => x.id === id);
        const { ok, data } = await api(`/api/social/${id}/accept`, {
          method: "POST",
          body: { final_text: (it && (it.final_text || it.proofed_reply || it.user_reply)) || "", mode: "queue" },
        });
        if (ok) { showToast("Queued in Shaker with randomized NL ETA."); await loadSocial(); }
        else showToast((data && data.message) || "Queue blocked", true);
      });
    });
    el.querySelectorAll("[data-q-archive]").forEach((b) => {
      b.addEventListener("click", async () => {
        const { ok } = await api(`/api/social/${b.getAttribute("data-q-archive")}/archive`, { method: "POST", body: {} });
        if (ok) { showToast("Cancelled"); await loadSocial(); }
      });
    });
  }

  /* ============================================================
   * v39 Pass 22: Shipped archive filter pills + live search.
   * Pure client-side views over state.socialItems: filtering never touches server state,
   * and every shipped 16:9 thumbnail stays wired into the Media Lightbox.
   * ============================================================ */
  const SHIPPED_KEY = "cavalier.shippedFilter";
  const THREAD_TAG_RE = /\(\s*\d+\s*\/\s*(\d+)\s*\)\s*$/;
  const isShippedThread = (it) => {
    const m = THREAD_TAG_RE.exec(String(it.niche_tag || ""));
    return Boolean(m && Number(m[1]) > 1);
  };
  const isShippedReply = (it) => {
    const k = String(it.kind || "");
    if (k === "studio" || k === "new_post") return false;
    return Boolean(k) || Boolean(it.parent_url) || /^\s*@\w/.test(String(it.source_text || ""));
  };
  const SHIPPED_FILTERS = [
    { id: "all", label: "All", test: () => true },
    { id: "media", label: "With Media", test: (it) => Boolean(it.media_path) },
    { id: "threads", label: "Threads", test: isShippedThread },
    { id: "replies", label: "Replies", test: isShippedReply },
  ];
  const shippedView = { filter: "all", query: "" };
  try {
    const saved = localStorage.getItem(SHIPPED_KEY);
    if (SHIPPED_FILTERS.some((f) => f.id === saved)) shippedView.filter = saved;
  } catch {}

  function shippedHaystack(it) {
    return [it.final_text, it.proofed_reply, it.user_reply, it.author_handle, it.niche_tag, it.source_text]
      .filter(Boolean).join("\n").toLowerCase();
  }
  function shippedMatchesQuery(it, q) {
    if (!q) return true;
    const hay = shippedHaystack(it);
    return q.split(/\s+/).filter(Boolean).every((t) => hay.includes(t));
  }

  function shippedCardHtml(it) {
    return `<div class="shaker-item-card" data-shipped-id="${esc(it.id)}">
      <div class="shaker-item-top mono">
        <span><strong>${esc(it.niche_tag || it.author_handle || getPersona().handle || "@operator")}</strong></span>
        <span style="display:flex;gap:8px;align-items:center">
          <span class="pill pill-sage">SHIPPED</span>
          <span class="muted">${esc(it.shipped_at_utc || it.updated_at)}</span>
          ${xHref(it.live_url) ? `<a href="${esc(xHref(it.live_url))}" target="_blank" rel="noopener" style="color:var(--champagne-soft);text-decoration:none">Live on X <span class="ext-arrow" aria-hidden="true"></span></a>` : ""}
        </span>
      </div>
      <div class="shaker-item-body">${esc(it.final_text || it.proofed_reply || it.user_reply)}</div>
      ${triageThumbHtml(it, "shipped").replace('class="triage-thumb"', 'class="triage-thumb is-shipped"')}
    </div>`;
  }

  /* Re-renders only the pill counts + result list, so the search input keeps focus and caret. */
  function paintShippedResults(shipped) {
    const bar = $("shipped-filter-bar");
    const res = $("shipped-results");
    if (!bar || !res) return;
    const q = shippedView.query.trim().toLowerCase();
    const matched = shipped.filter((it) => shippedMatchesQuery(it, q));
    const active = SHIPPED_FILTERS.find((f) => f.id === shippedView.filter) || SHIPPED_FILTERS[0];
    bar.querySelectorAll("[data-shipped-filter]").forEach((b) => {
      const f = SHIPPED_FILTERS.find((x) => x.id === b.getAttribute("data-shipped-filter"));
      if (!f) return;
      const n = matched.filter(f.test).length;
      const on = f.id === active.id;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", String(on));
      b.title = `${f.label}: ${n} shipped post${n === 1 ? "" : "s"}${q ? " matching the search" : ""}`;
      const c = b.querySelector(".triage-pill-count");
      if (c) c.textContent = String(n);
    });
    const clear = $("shipped-search-clear");
    if (clear) clear.hidden = !shippedView.query;
    const visible = matched.filter(active.test);
    const status = $("shipped-search-status");
    if (status) status.textContent = `${visible.length} of ${shipped.length} shipped`;
    if (!visible.length) {
      const why = q ? `matching "${esc(shippedView.query.trim())}"` : `in "${esc(active.label)}"`;
      res.innerHTML = `<div class="triage-empty mono"><span>No shipped posts ${why}.</span><button type="button" class="triage-note-btn mono" data-shipped-reset>Show all</button></div>`;
      return;
    }
    res.innerHTML = visible.map(shippedCardHtml).join("");
  }

  function renderSocialShipped() {
    const shipped = state.socialItems.filter((i) => i.status === "SHIPPED");
    const el = $("social-shipped-list");
    if (!shipped.length) {
      el.innerHTML = emptyState("Nothing shipped yet.", "Live X links appear here once Shaker ships a post.");
      return;
    }
    el.setAttribute("data-lightbox-scope", "shipped");
    // The bar is built once and kept across SSE refreshes, so typing is never interrupted.
    if (!$("shipped-filter-bar")) {
      el.innerHTML = `<div class="shipped-toolbar" id="shipped-filter-bar">
        <div class="triage-pills" role="group" aria-label="Filter shipped posts">${SHIPPED_FILTERS.map((f) =>
          `<button type="button" class="triage-pill mono" data-shipped-filter="${f.id}" aria-pressed="false">${esc(f.label)}<span class="triage-pill-count">0</span></button>`).join("")}</div>
        <div class="shipped-search" role="search">
          <span class="shipped-search-glyph" aria-hidden="true"></span>
          <input type="search" id="shipped-search-input" class="shipped-search-input mono" placeholder="Filter shipped posts..." aria-label="Filter shipped posts by text, handle or thread title" autocomplete="off" spellcheck="false">
          <button type="button" class="shipped-search-clear mono" id="shipped-search-clear" aria-label="Clear shipped search" title="Clear search" hidden>x</button>
        </div>
        <span class="shipped-search-status mono" id="shipped-search-status" role="status" aria-live="polite"></span>
      </div>
      <div class="shipped-results" id="shipped-results"></div>`;
      const input = $("shipped-search-input");
      input.value = shippedView.query;
      const current = () => state.socialItems.filter((i) => i.status === "SHIPPED");
      input.addEventListener("input", () => { shippedView.query = input.value; paintShippedResults(current()); });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && input.value) {
          e.preventDefault();
          e.stopPropagation();
          input.value = "";
          shippedView.query = "";
          paintShippedResults(current());
        }
      });
    }
    // Delegated once on the persistent list host (it survives the empty-state swap).
    if (el.dataset.shippedBound !== "1") {
      el.dataset.shippedBound = "1";
      const current = () => state.socialItems.filter((i) => i.status === "SHIPPED");
      el.addEventListener("click", (e) => {
        const input = $("shipped-search-input");
        if (!input) return;
        const pill = e.target.closest("[data-shipped-filter]");
        if (pill) {
          shippedView.filter = pill.getAttribute("data-shipped-filter");
          try { localStorage.setItem(SHIPPED_KEY, shippedView.filter); } catch {}
          paintShippedResults(current());
          return;
        }
        if (e.target.closest("#shipped-search-clear")) {
          input.value = "";
          shippedView.query = "";
          paintShippedResults(current());
          input.focus({ preventScroll: true });
          return;
        }
        if (e.target.closest("[data-shipped-reset]")) {
          input.value = "";
          shippedView.query = "";
          shippedView.filter = "all";
          try { localStorage.setItem(SHIPPED_KEY, "all"); } catch {}
          paintShippedResults(current());
        }
      });
    }
    paintShippedResults(shipped);
  }


  return {
    renderSocial, renderSocialDesk, runNicheScout,
  };
}
