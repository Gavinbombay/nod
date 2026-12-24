/* Cavalier MFD: Studio Visual Thread Rail + drag-to-reorder (v32 REQ-21)
 * One frosted chip per post above the Studio thread editors (2+ posts only). Each chip shows
 * the post index, a live ~26 char preview, a 16:9 thumbnail pip and a live preflight dot.
 * Click focuses the post slot (which also moves the X Thread Preview highlight).
 * Reorder via native HTML5 drag on chips, Move Left / Move Right buttons, or Alt+ArrowUp /
 * Alt+ArrowDown on a focused chip. Reorder calls the existing POST /api/social/thread/reorder
 * through app.js's commitReorder only: it never posts, queues or approves anything.
 */
export function createThreadRail(ctx) {
  const { state, esc, mediaUrlForPath } = ctx;

  const PREVIEW_CHARS = 26;
  const rail = { pf: {}, focusId: null, dragId: null };

  function previewText(text) {
    const t = String(text || "").replace(/\s+/g, " ").trim();
    if (!t) return "Empty post";
    return t.length > PREVIEW_CHARS ? `${t.slice(0, PREVIEW_CHARS).trimEnd()}...` : t;
  }

  function bodyOf(it) {
    return it.final_text || it.proofed_reply || it.user_reply || "";
  }

  function pipHtml(mediaPath) {
    const url = mediaUrlForPath(mediaPath);
    return url
      ? `<span class="trail-pip has-img" aria-hidden="true"><img src="${esc(url)}" alt="" loading="lazy" decoding="async"></span>`
      : `<span class="trail-pip is-empty" aria-hidden="true" title="No 16:9 image"></span>`;
  }

  function dotState(id) {
    const s = rail.pf[id];
    if (s === "FAIL") return { cls: "is-fail", label: "preflight fail" };
    if (s === "WARN") return { cls: "is-warn", label: "preflight warn" };
    if (s === "PASS") return { cls: "is-pass", label: "preflight pass" };
    return { cls: "is-pending", label: "preflight pending" };
  }

  function chipHtml(it, idx, total) {
    const id = it.id;
    const active = id === state.studioActiveId;
    const dot = dotState(id);
    return `<li class="trail-item" data-trail-item="${esc(id)}">
      <button type="button" class="trail-chip${active ? " is-active" : ""}" data-trail-id="${esc(id)}" draggable="true"
        aria-current="${active ? "true" : "false"}" aria-describedby="thread-rail-help"
        aria-label="Post ${idx + 1} of ${total}: ${esc(previewText(bodyOf(it)))}, ${dot.label}">
        <span class="trail-idx mono">${idx + 1}/${total}</span>
        ${pipHtml(it.media_path)}
        <span class="trail-text" data-trail-text="${esc(id)}">${esc(previewText(bodyOf(it)))}</span>
        <span class="trail-dot ${dot.cls}" data-trail-dot="${esc(id)}" aria-hidden="true"></span>
      </button>
      <span class="trail-moves">
        <button type="button" class="trail-move" data-trail-move="left" data-trail-for="${esc(id)}" ${idx === 0 ? "disabled" : ""} aria-label="Move post ${idx + 1} left" title="Move left (Alt+ArrowUp)"><span class="chev chev-left" aria-hidden="true"></span></button>
        <button type="button" class="trail-move" data-trail-move="right" data-trail-for="${esc(id)}" ${idx === total - 1 ? "disabled" : ""} aria-label="Move post ${idx + 1} right" title="Move right (Alt+ArrowDown)"><span class="chev chev-right" aria-hidden="true"></span></button>
      </span>
    </li>`;
  }

  /* Rendered by renderStudioDesk right above the post editors; empty for single posts. */
  function threadRailHtml(group) {
    if (!group || group.posts.length < 2) return "";
    const total = group.posts.length;
    return `<nav class="thread-rail" id="thread-rail" aria-label="Thread posts">
      <ol class="trail-list" role="list">${group.posts.map((p, i) => chipHtml(p.item, i, total)).join("")}</ol>
      <span class="sr-only" id="thread-rail-help">Enter focuses the post. Alt+ArrowUp or Alt+ArrowDown reorders. Drag chips to reorder. Reordering never posts or queues.</span>
    </nav>`;
  }

  function syncActive(root) {
    root.querySelectorAll("[data-trail-id]").forEach((c) => {
      const on = c.getAttribute("data-trail-id") === state.studioActiveId;
      c.classList.toggle("is-active", on);
      c.setAttribute("aria-current", on ? "true" : "false");
    });
  }

  /* Map per-post preflight results (DOM order) onto the chips. */
  function setThreadRailPreflight(pfs) {
    const root = document.getElementById("thread-rail");
    const wb = document.getElementById("social-workbench");
    if (!wb || !Array.isArray(pfs)) return;
    const ids = Array.from(wb.querySelectorAll("[data-node-text]")).map((ta) => ta.getAttribute("data-node-text"));
    ids.forEach((id, i) => {
      const pf = pfs[i];
      if (!pf || !Array.isArray(pf.checks)) return;
      const worst = pf.checks.some((c) => c.status === "FAIL") ? "FAIL" : pf.checks.some((c) => c.status === "WARN") ? "WARN" : "PASS";
      rail.pf[id] = worst;
    });
    if (!root) return;
    root.querySelectorAll("[data-trail-dot]").forEach((d) => {
      const id = d.getAttribute("data-trail-dot");
      const st = dotState(id);
      d.className = `trail-dot ${st.cls}`;
      const chip = d.closest("[data-trail-id]");
      if (chip) {
        const lbl = chip.getAttribute("aria-label") || "";
        chip.setAttribute("aria-label", lbl.replace(/, preflight [a-z]+$/, `, ${st.label}`));
      }
    });
  }

  function bindThreadRail(wbEl, group, commitReorder) {
    const root = wbEl.querySelector("#thread-rail");
    if (!root || !group) return;
    const ids = () => group.posts.map((p) => p.item.id);
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const focusSlot = (id) => {
      const node = wbEl.querySelector(`.thread-node[data-node-id="${CSS.escape(id)}"]`);
      const ta = wbEl.querySelector(`[data-node-text="${CSS.escape(id)}"]`);
      if (node) node.scrollIntoView({ block: "center", behavior: reduced ? "auto" : "smooth" });
      // Focusing the textarea fires the Studio focusin picker, which moves the active slot
      // and re-renders the X Thread Preview with this post highlighted.
      if (ta) ta.focus({ preventScroll: true });
      const xp = document.querySelector(`#xpv-wrap [data-xpv-id="${CSS.escape(id)}"]`);
      if (xp && state.studioPreviewOpen) xp.scrollIntoView({ block: "nearest", behavior: reduced ? "auto" : "smooth" });
      syncActive(root);
    };

    const move = async (id, delta) => {
      const order = ids();
      const from = order.indexOf(id);
      const to = from + delta;
      if (from === -1 || to < 0 || to >= order.length) return;
      order.splice(from, 1);
      order.splice(to, 0, id);
      rail.focusId = id;
      await commitReorder(order);
    };

    root.addEventListener("click", (e) => {
      const mv = e.target.closest("[data-trail-move]");
      if (mv) {
        if (mv.disabled) return;
        move(mv.getAttribute("data-trail-for"), mv.getAttribute("data-trail-move") === "left" ? -1 : 1);
        return;
      }
      const chip = e.target.closest("[data-trail-id]");
      if (chip) focusSlot(chip.getAttribute("data-trail-id"));
    });

    root.addEventListener("keydown", (e) => {
      const chip = e.target.closest && e.target.closest("[data-trail-id]");
      if (!chip) return;
      const id = chip.getAttribute("data-trail-id");
      if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
        e.preventDefault();
        e.stopPropagation();
        move(id, e.key === "ArrowUp" ? -1 : 1);
        return;
      }
      if (!e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
        const chips = Array.from(root.querySelectorAll("[data-trail-id]"));
        const i = chips.indexOf(chip);
        const next = chips[i + (e.key === "ArrowLeft" ? -1 : 1)];
        if (next) {
          e.preventDefault();
          next.focus();
        }
      }
    });

    // Native HTML5 drag reorder on chips.
    root.querySelectorAll("[data-trail-id]").forEach((chip) => {
      chip.addEventListener("dragstart", (e) => {
        rail.dragId = chip.getAttribute("data-trail-id");
        chip.classList.add("is-dragging");
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = "move";
          try { e.dataTransfer.setData("text/plain", rail.dragId); } catch (_) {}
        }
      });
      chip.addEventListener("dragend", () => {
        rail.dragId = null;
        root.querySelectorAll(".trail-chip").forEach((c) => c.classList.remove("is-dragging", "is-drag-over"));
      });
      chip.addEventListener("dragover", (e) => {
        if (!rail.dragId) return;
        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
        chip.classList.add("is-drag-over");
      });
      chip.addEventListener("dragleave", () => chip.classList.remove("is-drag-over"));
      chip.addEventListener("drop", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        chip.classList.remove("is-drag-over");
        const src = rail.dragId;
        const target = chip.getAttribute("data-trail-id");
        rail.dragId = null;
        if (!src || !target || src === target) return;
        const order = ids();
        const from = order.indexOf(src);
        const to = order.indexOf(target);
        if (from === -1 || to === -1) return;
        order.splice(from, 1);
        order.splice(to, 0, src);
        rail.focusId = src;
        await commitReorder(order);
      });
    });

    // Live chip text / thumbnail while editing; active chip follows the Studio slot picker.
    // #social-workbench persists across renders, so these delegated listeners bind once and
    // look up the current rail at event time.
    if (wbEl.dataset.trailBound !== "1") {
      wbEl.dataset.trailBound = "1";
      const cur = () => wbEl.querySelector("#thread-rail");
      wbEl.addEventListener("input", (e) => {
        const r = cur();
        const ta = r && e.target.closest && e.target.closest("[data-node-text]");
        if (!ta) return;
        const el = r.querySelector(`[data-trail-text="${CSS.escape(ta.getAttribute("data-node-text"))}"]`);
        if (el) el.textContent = previewText(ta.value);
      });
      wbEl.addEventListener("change", (e) => {
        const r = cur();
        const sel = r && e.target.closest && e.target.closest("[data-node-media]");
        if (!sel) return;
        const chip = r.querySelector(`[data-trail-id="${CSS.escape(sel.getAttribute("data-node-media"))}"]`);
        const pip = chip && chip.querySelector(".trail-pip");
        if (pip) pip.outerHTML = pipHtml(sel.value);
      });
      const follow = () => { const r = cur(); if (r) syncActive(r); };
      wbEl.addEventListener("focusin", follow);
      wbEl.addEventListener("pointerup", follow);
    }

    // After a reorder re-render, keep keyboard focus on the moved chip.
    if (rail.focusId) {
      const back = root.querySelector(`[data-trail-id="${CSS.escape(rail.focusId)}"]`);
      rail.focusId = null;
      if (back) back.focus({ preventScroll: true });
    }
  }

  return { threadRailHtml, bindThreadRail, setThreadRailPreflight };
}

/* v38 Pass 21: Studio gradient budget bar. One 3px frosted track per post, right under its
 * editor, so single posts and every post of a thread each carry their own live budget.
 * v39 Pass 22: calibrated per slot. 280-char reply / short slots keep 0..239 accent,
 * 240..280 amber, over 280 crimson. 4000-char X Premium Studio posts fill against 4000
 * (0..3399 accent, 3400..4000 amber, over 4000 crimson) and carry a hairline notch at the
 * 280-char feed fold, so a long post never turns crimson at 281.
 * Counting matches the existing Studio counter (String length). */
export const CHAR_BUDGET = 280;
export const CHAR_BUDGET_WARN = 240;
export const CHAR_BUDGET_LONG = 4000;
export const CHAR_BUDGET_LONG_WARN = 3400;
export const FEED_FOLD = 280;

function budgetLimits(limit) {
  const long = Number(limit) > CHAR_BUDGET;
  return long
    ? { cap: CHAR_BUDGET_LONG, warn: CHAR_BUDGET_LONG_WARN, long: true }
    : { cap: CHAR_BUDGET, warn: CHAR_BUDGET_WARN, long: false };
}

function budgetState(len, limit) {
  const L = budgetLimits(limit);
  const n = Math.max(0, Number(len) || 0);
  const tone = n > L.cap ? "is-over" : n >= L.warn ? "is-warn" : "is-ok";
  const frac = Math.min(1, n / L.cap);
  let readout = n > L.cap ? `${n} / ${L.cap} · +${n - L.cap} over` : `${n} / ${L.cap}`;
  const folded = L.long && n > FEED_FOLD;
  if (L.long && n <= L.cap) readout += folded ? " · past fold" : " · above fold";
  return { n, tone, frac, readout, folded, ...L };
}

function foldTip(b) {
  return b.folded
    ? `280-char feed fold: past it by ${b.n - FEED_FOLD}, X shows the rest behind "Show more"`
    : `280-char feed fold: fits above "Show more" with ${FEED_FOLD - b.n} to spare`;
}

export function charBudgetHtml(id, len, label, limit = CHAR_BUDGET) {
  const b = budgetState(len, limit);
  const safeId = String(id).replace(/[&<>"']/g, "");
  const safeLabel = String(label || "Post").replace(/[&<>"']/g, "");
  const tip = b.long ? foldTip(b).replace(/"/g, "&quot;") : "";
  const notch = b.long
    ? `<span class="char-budget-fold" style="--fold:${(FEED_FOLD / b.cap).toFixed(4)}" title="${tip}" aria-hidden="true"></span>`
    : "";
  return `<div class="char-budget ${b.tone}${b.long ? " is-long" : ""}${b.folded ? " is-folded" : ""}" data-char-budget="${safeId}" data-char-limit="${b.cap}" style="--cb:${b.frac.toFixed(4)}"${b.long ? ` title="${tip}"` : ""}>
    <div class="char-budget-track" role="progressbar" aria-label="${safeLabel} character budget" aria-valuemin="0" aria-valuemax="${b.cap}" aria-valuenow="${Math.min(b.n, b.cap)}" aria-valuetext="${b.readout}"><span class="char-budget-fill"></span>${notch}</div>
    <span class="char-budget-readout mono" aria-hidden="true">${b.readout}</span>
  </div>`;
}

export function syncCharBudget(el, len, limit) {
  if (!el) return;
  const b = budgetState(len, limit !== undefined ? limit : Number(el.getAttribute("data-char-limit")) || CHAR_BUDGET);
  el.classList.remove("is-ok", "is-warn", "is-over");
  el.classList.add(b.tone);
  el.classList.toggle("is-long", b.long);
  el.classList.toggle("is-folded", b.folded);
  el.setAttribute("data-char-limit", String(b.cap));
  el.style.setProperty("--cb", b.frac.toFixed(4));
  const track = el.querySelector(".char-budget-track");
  if (track) {
    track.setAttribute("aria-valuemax", String(b.cap));
    track.setAttribute("aria-valuenow", String(Math.min(b.n, b.cap)));
    track.setAttribute("aria-valuetext", b.readout);
  }
  if (b.long) {
    const tip = foldTip(b);
    if (el.title !== tip) el.title = tip;
    const notch = el.querySelector(".char-budget-fold");
    if (notch && notch.title !== tip) notch.title = tip;
  }
  const out = el.querySelector(".char-budget-readout");
  if (out && out.textContent !== b.readout) out.textContent = b.readout;
}
