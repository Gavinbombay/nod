/* Cavalier MFD: Deck Overview (g o) (v33 REQ-22)
 *
 * One frosted bento overlay that shows all 4 bays at a glance: Fleet, Chat, Social and Apps.
 * Data honesty: every number, dot and line is read from the shared F0 Telemetry Store snapshot
 * (status, fleetTopo, fleetVitals, social, timeline, commsPending, chatLive) that the existing
 * pollers and SSE stream already fill. Nothing is fetched here, nothing is invented: a source
 * that has not reported yet renders as "--" or "Waiting for ...", never as a placeholder value.
 * The mini constellation only plots nodes the 3D Fleet map itself plots (node.onMap), so the
 * zero ghost node rule holds here too.
 */
export function createDeckOverview(ctx) {
  const {
    state, $, esc, telemetryStore, relAge, fmtShortEta, fmtClock, spark, fleetNum,
    fleetPoolSummary, studioDraftItems, draftBody, switchPage, openSocialTab,
    openTimelineDrawer, live, api, showToast, openAppsTab,
  } = ctx;

  const deck = { open: false, returnFocus: null, raf: 0, focus: null, focusBusy: false };
  const SOURCES = ["status", "fleetTopo", "fleetVitals", "social", "timeline", "commsPending", "chatLive", "presence"];

  /* ---------- helpers ---------- */
  function stat(label, value, tone, extra, wide) {
    return `<div class="dc-stat${wide ? " is-wide" : ""}"><span class="dc-k">${esc(label)}</span><span class="dc-v mono ${tone || ""}">${esc(value)}</span>${extra || ""}</div>`;
  }
  function toneFor(pct, amber = 75, crimson = 90) {
    const n = fleetNum(pct);
    if (n === null) return "";
    return n >= crimson ? "is-crimson" : n >= amber ? "is-amber" : "";
  }
  /* Markdown to one plain line. `raw` skips the "..." so fitExcerpts() can add the only one. */
  function plain(md, max, raw) {
    const t = String(md || "")
      .replace(/```[\s\S]*?```/g, " [code] ")
      .replace(/[`*_>#~]/g, "")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/(?:\.{3,}|\u2026)+$/, "");   // drop a trailing ellipsis in the source text itself
    if (t.length <= max) return t;
    const cut = t.slice(0, max).trimEnd();
    return raw ? cut : `${cut.replace(/[.,;:!?\s]+$/, "")}...`;
  }
  /* Exact 4-line clamp with a single ASCII "...": binary-search the longest word-boundary prefix
   * whose rendered height fits the box. CSS only caps the height (no -webkit-line-clamp), so the
   * browser never adds its own ellipsis glyph on top of ours. */
  function fitExcerpts(root) {
    root.querySelectorAll("[data-dc-fit]").forEach((el) => {
      const full = el.getAttribute("data-dc-fit") || "";
      el.textContent = full;
      const limit = el.clientHeight;
      if (!limit || el.scrollHeight <= limit + 1) return;
      let lo = 0;
      let hi = full.length;
      while (lo < hi) {
        const mid = Math.ceil((lo + hi) / 2);
        el.textContent = `${full.slice(0, mid).trimEnd()}...`;
        if (el.scrollHeight <= limit + 1) lo = mid; else hi = mid - 1;
      }
      let head = full.slice(0, lo);
      const sp = head.lastIndexOf(" ");
      if (sp > lo * 0.6) head = head.slice(0, sp);
      el.textContent = `${head.replace(/[.,;:!?\s]+$/, "")}...`;
      el.classList.add("is-clamped");
    });
  }
  function corners() {
    return "";
  }
  function cardHead(title, go, key, sub) {
    return `<div class="dc-head">
      <div class="dc-titles"><span class="dc-title serif">${esc(title)}</span>${sub ? `<span class="dc-sub">${sub}</span>` : ""}</div>
      <button type="button" class="dc-jump mono" data-deck-go="${esc(go)}" title="Open ${esc(title)}${key ? ` (${esc(key)})` : ""}">Open${key ? ` <kbd class="kbd">${esc(key)}</kbd>` : ""}</button>
    </div>`;
  }

  /* ---------- Fleet: mini constellation of the real onMap topology ---------- */
  function constellationSvg(topo) {
    const W = 260, H = 132, cx = W / 2, cy = H / 2 + 2;
    const nodes = topo && topo.nodes ? Object.values(topo.nodes) : [];
    const core = nodes.find((n) => n.kind === "core");
    const sats = nodes.filter((n) => n.kind !== "core" && n.onMap);
    const local = sats.filter((n) => n.kind !== "cloud");
    const cloud = sats.filter((n) => n.kind === "cloud");
    const place = (arr, rx, ry, base) => arr.map((n, i) => {
      const a = base + (i * Math.PI * 2) / Math.max(1, arr.length);
      return { n, x: cx + Math.cos(a) * rx, y: cy + Math.sin(a) * ry };
    });
    const isPod = (n) => n.mode === "pod" || Boolean(n.linked);
    const pts = place(local, 62, 34, -Math.PI / 2 + 0.5).concat(place(cloud, 112, 54, -Math.PI / 2 - 0.35));
    const toneOf = (s) => (s === "busy" ? "is-busy" : s === "draining" ? "is-drain" : s === "idle" ? "is-idle" : "is-off");
    const coreState = core ? core.state : "offline";
    const links = pts.map((p) => {
      const mx = (cx + p.x) / 2, my = (cy + p.y) / 2 - (p.n.kind === "cloud" ? 18 : 8);
      return `<path class="dk-link ${p.n.flow ? "is-flow" : ""} ${toneOf(p.n.state)}" d="M${cx.toFixed(1)} ${cy.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${p.x.toFixed(1)} ${p.y.toFixed(1)}"/>`;
    }).join("");
    const dots = pts.map((p) => {
      const r = isPod(p.n) ? 5.4 : p.n.kind === "cloud" ? 3.6 : 4.4;
      const lbl = String(p.n.short || p.n.name || p.n.key).slice(0, 10);
      const ly = p.y > cy ? p.y + r + 10 : p.y - r - 5;
      return `<g class="dk-node ${toneOf(p.n.state)}"><title>${esc(`${p.n.name || p.n.key}: ${p.n.statusText || p.n.state}`)}</title>
        ${isPod(p.n) ? `<circle class="dk-pod-ring" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${(r + 3.2).toFixed(1)}"/>` : ""}
        <circle class="dk-dot" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r}"/>
        <text class="dk-lbl" x="${p.x.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle">${esc(lbl)}</text></g>`;
    }).join("");
    return `<svg class="dk-map" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`Fleet map: NUC hub plus ${sats.length} live node${sats.length === 1 ? "" : "s"}`)}">
      <ellipse class="dk-orbit" cx="${cx}" cy="${cy}" rx="62" ry="34"/>
      ${cloud.length ? `<ellipse class="dk-orbit is-outer" cx="${cx}" cy="${cy}" rx="112" ry="54"/>` : ""}
      ${links}
      <g class="dk-core ${toneOf(coreState === "offline" ? "offline" : coreState)}">
        <rect class="dk-core-body" x="${cx - 9}" y="${cy - 9}" width="18" height="18" rx="3" transform="rotate(45 ${cx} ${cy})"/>
        ${core && core.dispatch ? `<circle class="dk-dispatch" cx="${cx}" cy="${cy}" r="14"/>` : ""}
      </g>
      ${dots}
    </svg>`;
  }

  function fleetCard() {
    const topo = telemetryStore.get("fleetTopo");
    const vit = telemetryStore.get("fleetVitals");
    const nodes = topo && topo.nodes ? Object.values(topo.nodes) : [];
    const core = nodes.find((n) => n.kind === "core");
    const live = nodes.filter((n) => n.kind !== "core" && n.onMap);
    const running = core ? Number(core.running || 0) : 0;
    const h = vit && vit.host;
    const npu = vit && vit.npu;
    const pool = fleetPoolSummary(topo);
    const stats = [];
    if (h && fleetNum(h.cpu_pct) !== null) stats.push(stat("NUC CPU", `${Math.round(h.cpu_pct)}%`, toneFor(h.cpu_pct), spark("nuc_cpu", "nuc_cpu")));
    if (h && fleetNum(h.temp_c) !== null) stats.push(stat("NUC Temp", `${Math.round(h.temp_c)}C`, toneFor(h.temp_c, 80, 92)));
    if (npu && npu.available) stats.push(stat("NPU", npu.active ? `${(fleetNum(npu.util_pct) ?? 0).toFixed(1)}%` : "Idle", npu.active ? "is-gold" : "is-dim"));
    if (pool) stats.push(stat("GPU Pool", `${pool.used.toFixed(1)} / ${pool.total.toFixed(1)} GB VRAM · ${pool.gpus} GPU${pool.gpus === 1 ? "" : "s"}`, toneFor(pool.pct, 85, 95), "", true));
    stats.push(stat("Jobs", topo ? (running ? `${running} running` : "Quiet") : "--", running ? "is-gold" : ""));
    if (!h) stats.push(stat("NUC Host", "Waiting for vitals", "is-dim"));
    const sub = topo ? `${live.length} live node${live.length === 1 ? "" : "s"}${topo.fresh ? "" : " · stale"}` : "Waiting for fleet";
    return `<section class="deck-card dc-fleet" style="--i:0" data-deck-card="system">${corners()}
      ${cardHead("Fleet", "system", "3", esc(sub))}
      <div class="dc-map-wrap">${topo ? constellationSvg(topo) : '<div class="dc-empty mono">Waiting for Diffuser topology...</div>'}</div>
      <div class="dc-stats">${stats.join("")}</div>
    </section>`;
  }

  /* ---------- Chat ---------- */
  function chatCard() {
    const st = state.status || {};
    const subs = st.subsystems || {};
    const nod = String((subs.NOD || {}).status || "");
    const busy = Boolean(state.chatBusy);
    const msgs = Array.isArray(state.chatMessages) ? state.chatMessages : [];
    const lastReply = [...msgs].reverse().find((m) => m && m.role === "cavalier" && m.content);
    const liveNodModel = st.nod_model || (st.nod && st.nod.configuration && st.nod.configuration.model) || "";
    const cart = liveNodModel ? String(liveNodModel).replace(/^[a-z]+\//i, "") : (st.cartridge && st.cartridge.id ? String(st.cartridge.id).replace(/^diffuser\//, "") : "");
    const steps = Number(state.lastLiveStepCount || 0);
    const pulse = busy
      ? `<div class="dc-live mono"><span class="dc-live-dot" aria-hidden="true"></span>Reasoning${steps ? ` · step ${steps}` : ""} · ${esc(fmtClock(Date.now() - (state.chatThinkStartMs || Date.now())))}</div>`
      : "";
    // v34: the relative timestamp sits in its own metadata row (never inside the clamp), and the
    // excerpt is fitted to 4 lines by fitExcerpts() with exactly one ASCII "..." when cut.
    const age = lastReply ? relAge(lastReply.created_at) : "";
    const excerpt = lastReply ? esc(plain(lastReply.content, 900, true)) : "";
    const quote = lastReply
      ? `<figure class="dc-quote-wrap">
          <figcaption class="dc-quote-meta mono"><span>Last reply</span>${age ? `<span class="dc-quote-age">${esc(age)}</span>` : ""}</figcaption>
          <blockquote class="dc-quote" data-dc-fit="${excerpt}">${excerpt}</blockquote>
        </figure>`
      : `<div class="dc-empty mono">No replies in this thread yet.</div>`;
    return `<section class="deck-card dc-chat" style="--i:1" data-deck-card="chat">${corners()}
      ${cardHead("Chat", "chat", "1", esc(nod ? `Nod ${nod.toLowerCase()}` : "Nod --"))}
      ${pulse}
      ${quote}
      <div class="dc-stats dc-stats-row">${stat("Model", cart || "--")}${stat("Thread", `${msgs.length} msg${msgs.length === 1 ? "" : "s"}`)}</div>
    </section>`;
  }

  /* ---------- Social / Studio ---------- */
  function socialCard() {
    const meta = state.socialMeta;
    if (!meta) {
      return `<section class="deck-card dc-social" style="--i:2" data-deck-card="social">${corners()}
        ${cardHead("Social", "social", "2", "Waiting for Social")}<div class="dc-empty mono">Loading Scout, Studio and Shaker...</div></section>`;
    }
    const c = meta.counts || {};
    const chips = [["Scout", c.scout], ["Studio", c.studio], ["Inbox", c.inbox], ["Shaker", (c.saved || 0) + (c.queued || 0)], ["Shipped", c.shipped]]
      .map(([k, v]) => `<span class="dc-chip"><b class="mono">${Number(v || 0)}</b> ${esc(k)}</span>`).join("");
    const drafts = studioDraftItems().slice().sort((a, b) =>
      String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || "")));
    const d = drafts[0];
    const body = d ? draftBody(d) : "";
    const draft = d
      ? `<button type="button" class="dc-draft" data-deck-go="studio" title="Open this draft in Studio">
          <span class="dc-draft-meta mono"><span class="dc-draft-st">${esc(String(d.status || "").toLowerCase())}</span>${esc(relAge(d.updated_at || d.created_at))}</span>
          <span class="dc-draft-body" data-dc-fit="${esc(plain(body || d.source_text || "Untitled draft", 600, true))}">${esc(plain(body || d.source_text || "Untitled draft", 600, true))}</span>
        </button>`
      : `<div class="dc-empty mono">No Studio drafts in progress.</div>`;
    const nl = meta.nl || (meta.x_bridge || {}).nl || {};
    const armed = Boolean(meta.shaker_armed);
    const nextQ = (state.socialItems || [])
      .filter((i) => i.status === "QUEUED" && i.scheduled_at_utc && !Number.isNaN(Date.parse(i.scheduled_at_utc)))
      .sort((a, b) => Date.parse(a.scheduled_at_utc) - Date.parse(b.scheduled_at_utc))[0];
    const shaker = !armed ? "Paused" : nl.awake === false && Number(c.queued || 0) ? "NL sleep" : nextQ ? `next ${fmtShortEta(nextQ.scheduled_at_utc)}` : "Armed";
    const af = meta.auto_fetch ? (meta.auto_discover_next_utc ? `next ${fmtShortEta(meta.auto_discover_next_utc)}` : "On") : "Off";
    const xb = meta.x_bridge || {};
    const xs = xb.online ? String(xb.session_state || "UNCHECKED") : "OFFLINE";
    return `<section class="deck-card dc-social" style="--i:2" data-deck-card="social">${corners()}
      ${cardHead("Social", "social", "2", esc(`X ${xs.toLowerCase()}`))}
      <div class="dc-chips">${chips}</div>
      ${draft}
      <div class="dc-stats dc-stats-row">${stat("Shaker", shaker, armed ? "is-gold" : "is-dim")}${stat("Auto-Scout", af, meta.auto_fetch ? "" : "is-dim")}</div>
    </section>`;
  }

  /* ---------- Apps + signals (approvals, GitHub / Comms, Timeline pulse) ---------- */
  function appsCard() {
    const st = state.status || {};
    const pending = Number(st.pending_comms || 0);
    const items = (telemetryStore.get("timeline") || []).slice(0, 4);
    const subs = st.subsystems || {};
    const links = ["NOD", "DIFFUSER", "THALADEX", "STREAMLINE"].filter((k) => subs[k]).map((k) => {
      const s = String(subs[k].status || "");
      const ok = s === "ONLINE";
      return `<span class="dc-link mono ${ok ? "is-ok" : "is-warn"}" title="${esc(`${k}: ${s || "unknown"}`)}"><span class="dc-link-dot" aria-hidden="true"></span>${esc(k.charAt(0) + k.slice(1).toLowerCase())}</span>`;
    }).join("");
    const feed = items.length
      ? `<ol class="dc-feed">${items.map((i) => `<li class="dc-ev tone-${esc(i.tone || "muted")}"><span class="dc-ev-dot" aria-hidden="true"></span><span class="dc-ev-t">${esc(i.title || "")}</span><span class="dc-ev-age mono">${esc(relAge(i.ts))}</span></li>`).join("")}</ol>`
      : `<div class="dc-empty mono">${telemetryStore.at("timeline") ? "No mission events recorded yet." : "Loading mission events..."}</div>`;
    return `<section class="deck-card dc-apps" style="--i:3" data-deck-card="apps">${corners()}
      ${cardHead("Apps", "apps", "4", "Services, approvals, and activity")}
      ${links ? `<div class="dc-links">${links}</div>` : ""}
      <div class="dc-actions">
        <button type="button" class="dc-act mono" data-deck-go="comms">GitHub / Comms <b class="${pending ? "is-hot" : ""}">${pending}</b></button>
        <button type="button" class="dc-act mono" data-deck-go="timeline">Timeline <kbd class="kbd">g</kbd><kbd class="kbd">t</kbd></button>
      </div>
      ${feed}
    </section>`;
  }

  /* ---------- Focus and daily goals (live /api/focus, fetched when the overlay opens) ---------- */
  async function loadFocusCard() {
    if (!state.authenticated || !api || deck.focusBusy) return;
    deck.focusBusy = true;
    try {
      const { ok, data } = await api("/api/focus");
      if (ok && data) deck.focus = data;
    } catch (_) {
      // locked or offline
    } finally {
      deck.focusBusy = false;
      schedule();
    }
  }
  function focusCard() {
    const d = deck.focus;
    const health = (d && d.focus_health) || {};
    const cap = Number(health.wip_cap || 2);
    const active = d ? Number(health.active_count || 0) : null;
    const sub = active === null ? "Loading focus" : `WIP ${active} / ${cap} cap`;
    const nudge = health.nudges && health.nudges[0] ? `<p class="focus-nudge">${esc(health.nudges[0])}</p>` : "";
    const goals = ((d && d.goals) || []).slice(0, 3);
    const list = d
      ? (goals.length
        ? `<div class="dc-goals">${goals.map((g) => `<label class="goal-row"><input type="checkbox" data-goal-id="${esc(String(g.id))}" ${g.status === "done" ? "checked" : ""}><span>${esc(g.title)}</span></label>`).join("")}</div>`
        : `<div class="dc-empty mono">No daily goals yet.</div>`)
      : `<div class="dc-empty mono">Loading today's goals...</div>`;
    return `<section class="deck-card dc-focus" style="--i:4">${corners()}
      ${cardHead("Focus & Daily Goals", "apps-projects", "", esc(sub))}
      ${nudge}
      ${list}
      <form class="focus-add" data-goal-add>
        <input type="text" name="title" maxlength="180" placeholder="Add a daily goal" aria-label="New daily goal">
        <button type="submit" class="hw-btn hw-btn-sm">Add</button>
      </form>
      <button type="button" class="dc-act mono" data-deck-go="apps-projects">Apps, Projects</button>
    </section>`;
  }

  /* ---------- render + lifecycle ---------- */
  function render() {
    deck.raf = 0;
    if (!deck.open) return;
    const grid = $("deck-ov-grid");
    if (!grid) return;
    const ae = document.activeElement;
    const keep = ae && grid.contains(ae) ? ae.getAttribute("data-deck-go") : null;
    grid.innerHTML = fleetCard() + chatCard() + socialCard() + appsCard() + focusCard();
    fitExcerpts(grid);
    if (keep) {
      const back = grid.querySelector(`[data-deck-go="${keep}"]`);
      if (back) back.focus({ preventScroll: true });
    }
    const sync = $("deck-ov-sync");
    if (sync) {
      const age = state.statusFetchedAt ? Math.max(0, Math.round((Date.now() - state.statusFetchedAt) / 1000)) : null;
      const mode = live && live.mode === "live" ? "Live" : "Poll";
      sync.textContent = age === null ? `${mode} · --` : `${mode} · synced ${age}s ago`;
      sync.classList.toggle("is-live", mode === "Live");
    }
  }
  function schedule() {
    if (!deck.open || deck.raf) return;
    deck.raf = requestAnimationFrame(render);
  }

  function go(target) {
    close(false);
    if (target === "timeline") { openTimelineDrawer(); return; }
    if (target === "studio") { openSocialTab("studio"); return; }
    if (target === "apps-projects") {
      switchPage("apps");
      if (typeof openAppsTab === "function") openAppsTab("projects");
      return;
    }
    switchPage(target);
  }

  function open() {
    if (!state.authenticated) return;
    const el = $("deck-overview");
    if (!el || deck.open) return;
    deck.open = true;
    try { window.dispatchEvent(new CustomEvent("cavalier:kinetic", { detail: { kind: "deck" } })); } catch (_) {}
    deck.returnFocus = document.activeElement;
    el.classList.remove("hidden");
    el.classList.remove("is-entering");
    void el.offsetWidth;
    el.classList.add("is-entering");
    ["btn-deck-overview", "btn-deck-mobile", "softkey-deck"].forEach((id) => { const b = $(id); if (b) b.setAttribute("aria-expanded", "true"); });
    render();
    loadFocusCard();
    const c = $("btn-deck-close");
    if (c) c.focus({ preventScroll: true });
  }
  function close(restore = true) {
    const el = $("deck-overview");
    if (!el || !deck.open) return false;
    deck.open = false;
    el.classList.add("hidden");
    el.classList.remove("is-entering");
    ["btn-deck-overview", "btn-deck-mobile", "softkey-deck"].forEach((id) => { const b = $(id); if (b) b.setAttribute("aria-expanded", "false"); });
    if (restore && deck.returnFocus && typeof deck.returnFocus.focus === "function" && document.contains(deck.returnFocus)) {
      deck.returnFocus.focus({ preventScroll: true });
    }
    deck.returnFocus = null;
    return true;
  }
  function toggle() { if (deck.open) close(true); else open(); }

  function bind() {
    SOURCES.forEach((k) => telemetryStore.subscribe(k, schedule));
    ["btn-deck-overview", "btn-deck-mobile"].forEach((id) => { const b = $(id); if (b) b.addEventListener("click", toggle); });
    const c = $("btn-deck-close");
    if (c) c.addEventListener("click", () => close(true));
    const el = $("deck-overview");
    if (!el) return;
    el.addEventListener("click", (e) => {
      if (e.target === el) { close(true); return; }
      const btn = e.target.closest("[data-deck-go]");
      if (btn) { go(btn.getAttribute("data-deck-go")); return; }
      const card = e.target.closest("[data-deck-card]");
      if (card && !e.target.closest("a, button, input, label, form")) go(card.getAttribute("data-deck-card"));
    });
    // Keep Tab focus inside the overlay while it is open.
    el.addEventListener("keydown", (e) => {
      if (e.key !== "Tab") return;
      const f = Array.from(el.querySelectorAll("button:not([disabled])")).filter((b) => b.offsetParent !== null);
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    el.addEventListener("change", async (e) => {
      const box = e.target.closest("[data-goal-id]");
      if (!box || !api) return;
      const status = box.checked ? "done" : "open";
      try {
        await api(`/api/focus/goals/${encodeURIComponent(box.getAttribute("data-goal-id"))}/update`, { method: "POST", body: { status } });
        await loadFocusCard();
      } catch (_) {
        if (showToast) showToast("Could not update that goal.", true);
      }
    });
    el.addEventListener("submit", async (e) => {
      const form = e.target.closest("[data-goal-add]");
      if (!form || !api) return;
      e.preventDefault();
      const input = form.querySelector("input");
      const title = input ? input.value.trim() : "";
      if (!title) return;
      try {
        const { ok, data } = await api("/api/focus/goals", { method: "POST", body: { title } });
        if (ok && input) input.value = "";
        else if (showToast) showToast((data && data.message) || "Could not add that goal.", true);
        await loadFocusCard();
      } catch (_) {
        if (showToast) showToast("Could not add that goal.", true);
      }
    });
    // The live reasoning clock on the Chat card ticks once a second while it is visible.
    setInterval(() => { if (deck.open && state.chatBusy) schedule(); }, 1000);
  }

  return { deck, open, close, toggle, render: schedule, bind };
}
