/* Cavalier MFD: right-edge Approval Notification Rail (A6, v32 REQ-21)
 * Extracted verbatim from app.js into a zero-build ES module. The rail never approves, queues or
 * ships: Open routes to the owning bay, Hold/Dismiss call the existing routes. Every DOM id,
 * data-rail-* hook and toast string is unchanged.
 */
export function createApprovalRail(ctx) {
  const {
    state, $, esc, api, clip, relAge, showToast, telemetryStore, parseThreadMeta, draftBody, switchPage,
    loadComms, loadNodVerifications, loadSocial, socialEditing, refreshStatus, dock, closeTimelineDrawer,
  } = ctx;

  /* ---------- A6: Approval Rail (never approves, queues or ships) ---------- */
  function railSocialBuckets() {
    const items = state.socialItems || [];
    const mentions = items.filter((i) => !["scout", "studio", "new_post"].includes(i.kind) && ["INBOX", "DRAFTING", "PROOFED"].includes(i.status));
    const proofed = items.filter((i) => ["scout", "studio", "new_post"].includes(i.kind) && i.status === "PROOFED");
    return { mentions, proofed };
  }

  function nodVerifications() {
    const ns = telemetryStore.get("nodState");
    return (ns && Array.isArray(ns.verificationRequests)) ? ns.verificationRequests : [];
  }

  function nodPendingApprovals() {
    const list = telemetryStore.get("nodApprovals");
    return Array.isArray(list) ? list : [];
  }

  function renderApprovalBadge() {
    const badge = $("approval-rail-badge");
    const btn = $("btn-approval-rail");
    if (!badge || !btn) return;
    const st = state.status || {};
    const comms = Number(st.pending_comms || 0);
    const inbox = Number((st.social_counts && st.social_counts.inbox) || 0);
    const proofed = telemetryStore.at("social") ? railSocialBuckets().proofed.length : 0;
    const nod = nodVerifications().length + nodPendingApprovals().length;
    const total = comms + inbox + proofed + nod;
    badge.textContent = total > 99 ? "99+" : String(total);
    badge.classList.toggle("hidden", total === 0);
    btn.classList.toggle("has-items", total > 0);
    btn.title = `Approval Rail (g a): ${comms} Comms waiting, ${inbox} Inbox mentions, ${proofed} proofed drafts, ${nod} Nod approvals`;
  }

  function railCardHtml(c) {
    const acts = c.actions.map((a) => `<button type="button" class="hw-btn hw-btn-sm ${a.cls || (a.primary ? "hw-btn-champagne" : "")}" data-rail-act="${esc(a.act)}" data-rail-kind="${esc(c.kind)}" data-rail-id="${esc(c.id)}">${esc(a.label)}</button>`).join("");
    return `<article class="rail-card" data-rail-card="${esc(c.kind)}:${esc(c.id)}">
        <div class="rail-card-head mono"><span class="rail-card-tag ${esc(c.tone || "")}">${esc(c.tag)}</span>${c.age ? `<span class="rail-card-age">${esc(c.age)}</span>` : ""}</div>
        <div class="rail-card-title">${esc(c.title)}</div>
        ${c.body ? `<div class="rail-card-body">${esc(c.body)}</div>` : ""}
        <div class="rail-card-actions">${acts}</div>
      </article>`;
  }

  function railSectionHtml(title, cards, loaded, emptyText) {
    const count = loaded ? String(cards.length) : "--";
    const inner = !loaded
      ? `<div class="rail-empty mono">Loading live data...</div>`
      : cards.length
        ? cards.map(railCardHtml).join("")
        : `<div class="rail-empty mono">${esc(emptyText)}</div>`;
    return `<section class="rail-section"><div class="rail-section-head hud-section-label mono"><span>${esc(title)}</span><span class="rail-count">${count}</span></div>${inner}</section>`;
  }

  function renderApprovalRail() {
    const body = $("approval-rail-body");
    if (!body) return;
    const commsLoaded = telemetryStore.at("commsPending") > 0;
    const socialLoaded = telemetryStore.at("social") > 0;
    const nodLoaded = telemetryStore.at("nodState") > 0 || telemetryStore.at("nodApprovals") > 0;
    const comms = (telemetryStore.get("commsPending") || []).filter((i) => i.status === "PENDING");
    const { mentions, proofed } = railSocialBuckets();
    const nod = nodVerifications();
    const nodAppr = nodPendingApprovals();

    const commsCards = comms.map((i) => ({
      kind: "comms",
      id: i.id,
      tag: `Comms · ${i.platform === "github" ? "GitHub" : i.platform === "youtube" ? "YouTube" : "X"}`,
      tone: "is-amber",
      title: i.author_handle || i.id,
      body: clip(i.draft_text || i.source_body, 140),
      age: relAge(i.updated_at || i.created_at),
      actions: [{ act: "open", label: "Open", primary: true }, { act: "hold", label: "Hold" }, { act: "dismiss", label: "Dismiss" }],
    }));
    const mentionCards = mentions.map((i) => ({
      kind: "mention",
      id: i.id,
      tag: i.status === "PROOFED" ? "Inbox · Proofed" : "Inbox · Mention",
      tone: i.status === "PROOFED" ? "is-sage" : "is-brass",
      title: i.author_handle || "Mention",
      body: clip(i.source_text || i.user_reply, 140),
      age: relAge(i.updated_at || i.created_at),
      actions: [{ act: "open", label: "Open", primary: true }, { act: "dismiss", label: "Dismiss" }],
    }));
    const proofedCards = proofed.map((i) => ({
      kind: i.kind === "scout" ? "scout" : "studio",
      id: i.id,
      tag: i.kind === "scout" ? "Scout · Proofed" : "Studio · Proofed",
      tone: "is-sage",
      title: i.kind === "scout" ? (i.author_handle || "Scout reply") : parseThreadMeta(i).key,
      body: clip(draftBody(i), 140),
      age: relAge(i.updated_at || i.created_at),
      actions: [{ act: "open", label: "Open to review", primary: true }],
    }));
    const nodApprovalCards = nodAppr.map((a) => ({
      kind: "nod-approval",
      id: String(a.id || a.approval_id || ""),
      tag: `Nod · ${a.tool_name || a.toolName || a.kind || "Approval"}`,
      tone: "is-champagne",
      title: a.title || a.summary || a.tool_name || a.toolName || "Pending Nod action",
      body: clip(a.reason || a.description || a.command || a.summary || "", 180),
      age: relAge(a.created_at || a.createdAt || ""),
      actions: [
        { act: "nod-approve", label: "Approve", cls: "hw-btn-approve" },
        { act: "nod-reject", label: "Reject", cls: "hw-btn-reject" },
      ],
    })).filter((c) => c.id);
    const nodCards = nod.map((r) => ({
      kind: "nod",
      id: r.id,
      tag: "Nod · Verification",
      tone: "is-champagne",
      title: r.title || "Nod approval request",
      body: clip(r.summary || "", 160),
      age: "",
      actions: [{ act: "open", label: "Open", primary: true }, { act: "dismiss", label: "Dismiss" }],
    }));

    const allLoaded = commsLoaded && socialLoaded && nodLoaded;
    const total = nodApprovalCards.length + commsCards.length + mentionCards.length + proofedCards.length + nodCards.length;
    const swipeable = commsCards.length + mentionCards.length + nodCards.length;
    const sub = $("approval-rail-sub");
    if (sub) {
      sub.textContent = !allLoaded
        ? "Syncing live sources..."
        : total
          ? (swipeable ? `${total} waiting on you. Swipe left to dismiss` : `${total} waiting on you`)
          : "All clear";
    }

    body.innerHTML =
      railSectionHtml("Nod Pending Approvals", nodApprovalCards, nodLoaded, "No pending Nod approvals.")
      + railSectionHtml("Comms waiting", commsCards, commsLoaded, "No Comms drafts waiting.")
      + railSectionHtml("Social Inbox", mentionCards, socialLoaded, "Inbox is clear.")
      + railSectionHtml("Proofed, ready to review", proofedCards, socialLoaded, "No proofed drafts waiting.")
      + railSectionHtml("Nod verifications", nodCards, nodLoaded, "No Nod verification requests.");
  }

  async function fetchRailComms() {
    try {
      const { ok, data } = await api("/api/comms?status=PENDING");
      if (ok && data) telemetryStore.publish("commsPending", data.items || []);
    } catch (_) {}
  }

  async function fetchNodApprovals() {
    try {
      const { ok, data } = await api("/api/nod/approvals");
      if (ok && data) {
        const list = Array.isArray(data) ? data : (data.approvals || data.items || []);
        telemetryStore.publish("nodApprovals", list);
        renderApprovalBadge();
        if (state.railOpen) renderApprovalRail();
      }
    } catch (_) {}
  }

  /* Refresh rail sources through the existing pollers only when stale or out of sync. */
  function railMaybeRefreshSources(force = false) {
    const pendingNow = Number((state.status && state.status.pending_comms) || 0);
    const commsList = telemetryStore.get("commsPending");
    const commsStale = telemetryStore.ageMs("commsPending") > 30000;
    if (force || commsStale || !commsList || commsList.filter((i) => i.status === "PENDING").length !== pendingNow) {
      if (state.activePage === "comms" && state.commsFilter === "PENDING") loadComms();
      else fetchRailComms();
    }
    if (force || telemetryStore.ageMs("nodState") > 30000) loadNodVerifications();
    if (force || telemetryStore.ageMs("nodApprovals") > 15000) fetchNodApprovals();
    if ((force || telemetryStore.ageMs("social") > 30000) && !socialEditing() && !dock.dirty) loadSocial();
  }

  function openApprovalRail() {
    if (!state.authenticated) return;
    const rail = $("approval-rail");
    if (!rail) return;
    closeTimelineDrawer(false);
    state.railOpen = true;
    rail.classList.add("is-open");
    rail.removeAttribute("inert");
    rail.setAttribute("aria-hidden", "false");
    $("btn-approval-rail").setAttribute("aria-expanded", "true");
    renderApprovalRail();
    railMaybeRefreshSources(true);
    const c = $("btn-rail-close");
    if (c) c.focus();
  }

  function closeApprovalRail() {
    const rail = $("approval-rail");
    if (!rail || !state.railOpen) return false;
    state.railOpen = false;
    rail.classList.remove("is-open");
    rail.setAttribute("inert", "");
    rail.setAttribute("aria-hidden", "true");
    const btn = $("btn-approval-rail");
    if (btn) {
      btn.setAttribute("aria-expanded", "false");
      if (rail.contains(document.activeElement)) btn.focus();
    }
    return true;
  }

  function toggleApprovalRail() {
    if (state.railOpen) closeApprovalRail();
    else openApprovalRail();
  }

  function railOpenItem(kind, id) {
    if (kind === "comms") {
      state.commsFilter = "PENDING";
      state.selectedCommsId = id;
      const f = $("comms-filters");
      if (f) f.querySelectorAll(".filter-tab").forEach((t) => t.classList.toggle("is-active", t.dataset.status === "PENDING"));
      switchPage("comms");
      if (window.innerWidth < 900) $("comms-split").classList.add("mobile-inspecting");
    } else if (kind === "mention") {
      state.socialTab = "inbox";
      state.socialSelectedId = id;
      switchPage("social");
      if (window.innerWidth < 900) $("social-pane-desk").classList.add("mobile-editing");
    } else if (kind === "scout") {
      state.socialTab = "scout";
      state.socialSelectedId = id;
      switchPage("social");
      if (window.innerWidth < 900) $("social-pane-desk").classList.add("mobile-editing");
    } else if (kind === "studio") {
      const it = (state.socialItems || []).find((x) => x.id === id);
      state.socialTab = "studio";
      state.socialSelectedId = id;
      if (it) state.studioSelectedThread = parseThreadMeta(it).key;
      switchPage("social");
      if (window.innerWidth < 900) $("social-pane-desk").classList.add("mobile-editing");
    } else if (kind === "nod") {
      switchPage("comms");
      const bar = $("nod-verifications-bar");
      if (bar) bar.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    if (window.innerWidth < 900) closeApprovalRail();
  }

  async function railAction(btn) {
    const act = btn.getAttribute("data-rail-act");
    const kind = btn.getAttribute("data-rail-kind");
    const id = btn.getAttribute("data-rail-id");
    if (act === "open") {
      railOpenItem(kind, id);
      return;
    }
    btn.disabled = true;
    let ok = false;
    let msg = "";
    try {
      if (kind === "comms" && (act === "hold" || act === "dismiss")) {
        const r = await api(`/api/comms/${encodeURIComponent(id)}/${act}`, { method: "POST", body: {} });
        ok = r.ok;
        msg = ok ? (act === "hold" ? `${id} placed on hold` : `${id} dismissed`) : "Action failed";
        if (ok) {
          await fetchRailComms();
          refreshStatus(true);
          if (state.activePage === "comms") loadComms();
        }
      } else if (kind === "mention" && act === "dismiss") {
        const it = (state.socialItems || []).find((x) => x.id === id);
        const raw = String((it && it.author_handle) || "").trim();
        const handle = raw ? (raw.charAt(0) === "@" ? raw : `@${raw}`) : "mention";
        const r = await api("/api/social/bulk-archive", { method: "POST", body: { ids: [id] } });
        ok = r.ok && r.data && Number(r.data.archived_count || 0) > 0;
        msg = ok ? `Dismissed ${handle}` : ((r.data && (r.data.message || r.data.error)) || "Dismiss failed");
        if (ok) await Promise.all([loadSocial(), refreshStatus(true)]);
      } else if (kind === "nod-approval" && (act === "nod-approve" || act === "nod-reject")) {
        const verb = act === "nod-approve" ? "approve" : "reject";
        const r = await api(`/api/nod/approvals/${encodeURIComponent(id)}/${verb}`, { method: "POST", body: {} });
        ok = r.ok;
        msg = ok
          ? (verb === "approve" ? "Nod approval granted" : "Nod approval rejected")
          : ((r.data && (r.data.error || r.data.message)) || "Nod approval action failed");
        if (ok) await Promise.all([fetchNodApprovals(), loadNodVerifications(), refreshStatus(true)]);
      } else if (kind === "nod" && act === "dismiss") {
        const r = await api(`/api/nod/interactions/${encodeURIComponent(id)}/dismiss`, { method: "POST", body: {} });
        ok = r.ok;
        msg = ok ? "Nod request dismissed" : "Dismiss failed";
        if (ok) await loadNodVerifications();
      }
    } catch (_) {
      msg = "Action failed";
    }
    btn.disabled = false;
    if (msg) showToast(msg, !ok);
  }

  function bindApprovalRailEvents() {
    const railBtn = $("btn-approval-rail");
    if (railBtn) railBtn.addEventListener("click", toggleApprovalRail);
    const railClose = $("btn-rail-close");
    if (railClose) railClose.addEventListener("click", () => closeApprovalRail());
    const railRefresh = $("btn-rail-refresh");
    if (railRefresh) railRefresh.addEventListener("click", () => { refreshStatus(true); railMaybeRefreshSources(true); });
    const railBody = $("approval-rail-body");
    if (railBody) {
      let blockRailClick = false;
      railBody.addEventListener("click", (e) => {
        if (blockRailClick) {
          e.preventDefault();
          e.stopPropagation();
          return;
        }
        const b = e.target.closest("[data-rail-act]");
        if (b && !b.disabled) railAction(b);
      });
      let swCard = null;
      let swX = 0;
      let swY = 0;
      let swDx = 0;
      let swDy = 0;
      let swActive = false;
      let swTouch = false;
      let swPointer = null;
      const startSwipe = (card, x, y, isTouch) => {
        if (!card || card.classList.contains("is-swipe-out")) return false;
        if (!card.querySelector("[data-rail-act=\"dismiss\"]")) return false;
        swCard = card;
        swX = x;
        swY = y;
        swDx = 0;
        swDy = 0;
        swActive = false;
        swTouch = isTouch;
        return true;
      };
      const moveSwipe = (x, y, ev) => {
        if (!swCard) return false;
        const dx = x - swX;
        const dy = y - swY;
        swDx = dx;
        swDy = dy;
        if (!swActive) {
          const ax = Math.abs(dx);
          const ay = Math.abs(dy);
          if (ax > 14 && ax > ay * 1.25 && dx < 0) {
            swActive = true;
            swCard.classList.add("is-swipe-tracking", "is-swiping-dismiss");
          } else if (ay > 14 && ay > ax * 1.25) {
            swCard.classList.remove("is-swipe-tracking", "is-swiping-dismiss");
            swCard = null;
            swActive = false;
            return false;
          } else {
            return false;
          }
        }
        if (ev && ev.cancelable) ev.preventDefault();
        swCard.style.transform = `translateX(${Math.min(0, dx)}px)`;
        return true;
      };
      const endSwipe = (cancelled) => {
        if (!swCard) return;
        const card = swCard;
        const dx = swDx;
        const wasActive = swActive;
        swCard = null;
        swActive = false;
        swPointer = null;
        card.classList.remove("is-swipe-tracking");
        if (!wasActive) return;
        blockRailClick = true;
        setTimeout(() => { blockRailClick = false; }, 450);
        if (!cancelled && dx <= -72) {
          card.classList.add("is-swiping-dismiss", "is-swipe-out");
          void card.offsetWidth;
          card.style.transform = "translateX(-120%)";
          card.style.opacity = "0";
          const dismissBtn = card.querySelector("[data-rail-act=\"dismiss\"]");
          if (dismissBtn && !dismissBtn.disabled) {
            railAction(dismissBtn).then(() => {
              if (!card.isConnected) return;
              card.style.transform = "";
              card.style.opacity = "";
              card.classList.remove("is-swiping-dismiss", "is-swipe-out");
            });
          }
          return;
        }
        card.style.transform = "";
        card.classList.remove("is-swiping-dismiss", "is-swipe-out");
      };
      railBody.addEventListener("touchstart", (e) => {
        if (e.touches.length !== 1) return;
        if (e.target.closest("button, a, input, textarea, select")) return;
        startSwipe(e.target.closest(".rail-card"), e.touches[0].clientX, e.touches[0].clientY, true);
      }, { passive: true });
      railBody.addEventListener("touchmove", (e) => {
        if (!swTouch || !swCard || e.touches.length !== 1) return;
        moveSwipe(e.touches[0].clientX, e.touches[0].clientY, e);
      }, { passive: false });
      railBody.addEventListener("touchend", () => {
        if (!swTouch) return;
        swTouch = false;
        endSwipe(false);
      });
      railBody.addEventListener("touchcancel", () => {
        if (!swTouch) return;
        swTouch = false;
        endSwipe(true);
      });
      railBody.addEventListener("pointerdown", (e) => {
        if (e.pointerType === "touch" || e.button !== 0) return;
        if (e.target.closest("button, a, input, textarea, select")) return;
        if (!startSwipe(e.target.closest(".rail-card"), e.clientX, e.clientY, false)) return;
        swPointer = e.pointerId;
        try { railBody.setPointerCapture(e.pointerId); } catch (_) {}
      });
      railBody.addEventListener("pointermove", (e) => {
        if (swTouch || !swCard || e.pointerId !== swPointer) return;
        moveSwipe(e.clientX, e.clientY, e);
      });
      const endPointer = (e, cancelled) => {
        if (swTouch || e.pointerId !== swPointer) return;
        try { railBody.releasePointerCapture(e.pointerId); } catch (_) {}
        endSwipe(cancelled);
      };
      railBody.addEventListener("pointerup", (e) => endPointer(e, false));
      railBody.addEventListener("pointercancel", (e) => endPointer(e, true));
    }
  }

  return {
    railSocialBuckets, nodVerifications, renderApprovalBadge, renderApprovalRail, fetchRailComms,
    railMaybeRefreshSources, openApprovalRail, closeApprovalRail, toggleApprovalRail, railOpenItem,
    railAction, bindApprovalRailEvents,
  };
}
