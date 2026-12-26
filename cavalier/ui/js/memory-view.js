/* Cavalier MFD: Memory view (v37 Pass 20, ES module split part 4)
 *
 * Apps -> Memory: Thaladex fact/block rendering, Recall search, Teach, block Edit + History,
 * Nod skills/notes, and the v23 3D Memory Constellation (view toggle, search spotlight, category
 * pills, bi-temporal scrubber, inspector), extracted verbatim from app.js. Every star and tile is
 * read from the live /api/memory payloads; nothing is invented.
 */

export function createMemoryView(ctx) {
  const {
    state, $, emptyState, esc, askBtnHtml, api, showToast, memMap, MEM_VIEW_KEY, spatialIsMobile,
    prefersReducedMotion, spatial, MEM_REASONS, setSpatialMode, switchPage,
  } = ctx;

  /* ============================================================
   * PAGE 5: THALADEX MEMORY INSPECTOR
   * ============================================================ */
  function renderMemory() {
    const d = state.memoryData;
    if (!d) return;
    const snap = d.snapshot || { blocks: [], facts: [], episodes: [], online: false };
    const search = d.search;

    const niceKey = (k) => String(k || "").replace(/^cavalier_/, "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
    $("mem-blocks-meta").textContent = `Thaladex · cavalier · ${(snap.blocks || []).length} blocks · ${snap.latency_ms ?? 0}ms`;

    if (!snap.online) {
      $("mem-blocks-list").innerHTML = emptyState("Thaladex is offline.", snap.error || "No response from the memory service.");
    } else {
      $("mem-blocks-list").innerHTML = (snap.blocks || [])
        .map((b) => {
          const lines = String(b.content || "").split(/\n+/).map((l) => l.replace(/^[-*•]\s*/, "").trim()).filter(Boolean).slice(0, 4);
          return `<div class="mem-tile" data-block-tile="${esc(b.block_key)}">
            <div class="mem-tile-head">
              <span class="mem-tile-title serif">${esc(niceKey(b.block_key))}</span>
              <div style="display:flex;align-items:center;gap:6px">
                <span class="pill pill-brass mono">v${esc(b.version)}</span>
                ${askBtnHtml("block", b.block_key, niceKey(b.block_key))}
                <button type="button" class="hw-btn hw-btn-sm" data-edit-block="${esc(b.block_key)}">Edit</button>
              </div>
            </div>
            <ul class="mem-bullets">${lines.map((l) => `<li>${esc(l.slice(0, 140))}${l.length > 140 ? "..." : ""}</li>`).join("")}</ul>
            <div class="block-editor hidden" data-editor-for="${esc(b.block_key)}" style="display:flex;flex-direction:column;gap:8px;margin-top:6px">
              <textarea class="mfd-textarea" rows="5">${esc(b.content)}</textarea>
              <div style="display:flex;gap:8px">
                <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-save-block="${esc(b.block_key)}">Save to Thaladex</button>
                <button type="button" class="hw-btn hw-btn-sm" data-cancel-block="${esc(b.block_key)}">Cancel</button>
              </div>
            </div>
          </div>`;
        })
        .join("");
    }

    $("mem-blocks-list").querySelectorAll("[data-edit-block]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-edit-block");
        const ed = $("mem-blocks-list").querySelector(`[data-editor-for="${key}"]`);
        if (ed) ed.classList.toggle("hidden");
      });
    });
    $("mem-blocks-list").querySelectorAll("[data-cancel-block]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-cancel-block");
        const ed = $("mem-blocks-list").querySelector(`[data-editor-for="${key}"]`);
        if (ed) ed.classList.add("hidden");
      });
    });
    $("mem-blocks-list").querySelectorAll("[data-save-block]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.getAttribute("data-save-block");
        const ed = $("mem-blocks-list").querySelector(`[data-editor-for="${key}"]`);
        const ta = ed && ed.querySelector("textarea");
        if (!ta) return;
        btn.disabled = true;
        btn.textContent = "Saving...";
        const { ok, data } = await api("/api/memory/block", {
          method: "POST",
          body: { block_key: key, content: ta.value },
        });
        btn.disabled = false;
        btn.textContent = "Save to Thaladex";
        if (ok) {
          showToast(`Updated Thaladex block ${key}`);
          ed.classList.add("hidden");
          loadMemory(state.memoryQuery);
        } else {
          showToast(data.message || "Failed to save block", true);
        }
      });
    });

    const rightList = $("mem-right-list");
    if (search && search.query) {
      $("mem-right-title").textContent = `Recall: "${search.query}"`;
      $("mem-right-meta").textContent = `${(search.hits || []).length} hits · ${search.latency_ms}ms`;
      if (!search.hits || !search.hits.length) {
        const q = search.query;
        rightList.innerHTML = emptyState(`No Thaladex recall for "${q}".`, "", "Teach this instead", () => {
          const t = $("memory-teach-input");
          if (t) { t.value = q; t.scrollIntoView({ block: "center", behavior: "smooth" }); t.focus(); }
        });
      } else {
        rightList.innerHTML = search.hits
          .map((h, hi) => `<div class="mem-tile">
            <div class="mem-tile-head mono" style="font-size:11px">
              <span style="color:var(--champagne-soft)">${esc(h.citation)}</span>
              <span class="mem-tile-tools"><span class="pill pill-brass">${esc(String(h.record_type || "fact"))}</span>${askBtnHtml("hit", String(hi), h.citation || "Recall hit")}</span>
            </div>
            <div class="mem-fact-text">${esc(h.excerpt)}</div>
          </div>`)
          .join("");
      }
      return;
    }

    $("mem-right-title").textContent = "Active Knowledge";
    $("mem-right-meta").textContent = `${(snap.facts || []).length} facts · ${(snap.episodes || []).length} episodes`;
    const factsHtml = (snap.facts || [])
      .map((f) => {
        const confPct = Math.round(Number(f.confidence || 0.9) * 100);
        const parts = String(f.statement || "").split(": ");
        const title = parts.length > 1 ? parts[0] : `Fact #${f.id}`;
        const body = parts.length > 1 ? parts.slice(1).join(": ") : f.statement;
        return `<div class="mem-tile">
          <div class="mem-tile-head">
            <span class="mem-tile-title" style="font-size:14px">${esc(title)}</span>
            <span class="mem-tile-tools"><span class="mono muted" style="font-size:10.5px">#${esc(f.id)}</span>${askBtnHtml("fact", String(f.id), title)}</span>
          </div>
          <div class="mem-fact-text">${esc(body)}</div>
          <div class="conf-bar"><div class="conf-bar-fill" style="width:${confPct}%"></div></div>
        </div>`;
      })
      .join("");
    rightList.innerHTML = factsHtml || emptyState("No knowledge records yet.", "Teach Cavalier a fact above to start.");
  }

  async function loadMemory(query = "") {
    state.memoryQuery = query;
    const qs = query ? `?q=${encodeURIComponent(query)}` : "";
    const { ok, data } = await api(`/api/memory${qs}`);
    if (!ok) return;
    state.memoryData = data;
    renderMemory();
    // v32 REQ-21: Recall (or Clear) drives the 3D constellation search spotlight.
    memMap.query = query;
    applyMemorySpotlight(true);
    // Teach / block edits land here: keep the constellation in step (cheap, deduped).
    if (memMap.core && Date.now() - memMap.fetchedAt > 2000) loadMemoryGraph(true);
  }

  /* ============================================================
   * v23 REQ-12: B3 3D THALADEX MEMORY CONSTELLATION + BI-TEMPORAL TIMELINE
   * Lazily imports spatial-memory.js only in Spatial Mode with "3D Constellation" chosen.
   * ============================================================ */
  const MEM_SCRUB_STEPS = 1000;
  function memViewPref() {
    try {
      const v = localStorage.getItem(MEM_VIEW_KEY);
      if (v === "3d" || v === "2d") return v;
    } catch (_) {}
    return spatialIsMobile() || prefersReducedMotion() ? "2d" : "3d";
  }
  function mem3dWanted() {
    return memMap.view === "3d" && spatial.on && !memMap.paused;
  }
  function renderMemViewToggle() {
    const show3d = mem3dWanted();
    document.querySelectorAll("[data-mem-view]").forEach((b) => {
      const on = (b.getAttribute("data-mem-view") === "3d") === show3d;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    const b3 = document.querySelector('[data-mem-view="3d"]');
    if (b3) {
      b3.title = memMap.paused
        ? `3D paused: ${MEM_REASONS[memMap.paused] || "guardrail"}. Click to retry.`
        : spatial.on ? "Interactive 3D Thaladex memory constellation" : "Turns on Spatial Mode and shows the 3D memory constellation";
    }
  }
  function applyMemoryView() {
    if (!memMap.view) memMap.view = memViewPref();
    renderMemViewToggle();
    const stage = $("mem-3d-stage");
    const block = $("mem-2d-block");
    if (!stage || !block) return;
    const want = mem3dWanted();
    stage.hidden = !want;
    block.hidden = want;
    if (!want) { stopMemoryMap(); return; }
    const onPage = state.activePage === "memory";
    if (onPage) {
      loadMemoryGraph(false);
      startMemoryMap();
    }
    if (memMap.core) memMap.core.setActive(onPage);
    renderMemoryStageMeta();
    renderMemoryInspector();
  }
  /* v32 REQ-21: 3D search spotlight. Recall hit citations map onto graph ids first (fact:N,
   * ep:N, exact citation), then plain text matches on label / text / citation. Ranked best first. */
  function memorySpotlightIds(query) {
    const nodes = (memMap.graph && memMap.graph.nodes) || [];
    const q = String(query || "").trim().toLowerCase();
    if (!q || !nodes.length) return [];
    const have = new Set(nodes.map((n) => n.id));
    const out = [];
    const seen = new Set();
    const push = (id) => { if (id && have.has(id) && !seen.has(id)) { seen.add(id); out.push(id); } };
    const search = state.memoryData && state.memoryData.search;
    const hits = search && String(search.query || "").trim().toLowerCase() === q && Array.isArray(search.hits) ? search.hits : [];
    hits.forEach((h) => {
      const cite = String(h.citation || "");
      const f = /fact:(\d+)/.exec(cite);
      const ep = /episode:(\d+)/.exec(cite);
      if (f) push(`fact:${f[1]}`);
      else if (ep) push(`ep:${ep[1]}`);
      const exact = nodes.find((n) => n.citation && n.citation === cite);
      if (exact) push(exact.id);
    });
    let terms = q.split(/\s+/).filter((t) => t.length >= 2);
    if (!terms.length) terms = [q];
    const scored = [];
    nodes.forEach((n, i) => {
      const hay = `${n.label || ""} ${n.text || ""} ${n.citation || ""}`.toLowerCase();
      let sc = hay.includes(q) ? 10 : 0;
      let all = true;
      terms.forEach((t) => { if (hay.includes(t)) sc += 1; else all = false; });
      if (sc >= 10 || all) scored.push({ id: n.id, sc, i });
    });
    scored.sort((a, b) => b.sc - a.sc || a.i - b.i);
    scored.forEach((x) => push(x.id));
    return out;
  }
  function renderMemorySpotBadge() {
    const b = $("mem-spot-badge");
    if (!b) return;
    const on = Boolean(memMap.query) && memMap.spotCount >= 0;
    b.hidden = !on;
    if (!on) return;
    const n = memMap.spotCount;
    b.textContent = `${n} ${n === 1 ? "match" : "matches"} spotlighted`;
    b.classList.toggle("is-empty", n === 0);
    b.title = `Recall: "${memMap.query}"`;
  }
  function applyMemorySpotlight(focus) {
    const q = String(memMap.query || "").trim();
    const ids = q ? memorySpotlightIds(q) : null;
    memMap.spotCount = ids ? ids.length : -1;
    if (memMap.core && typeof memMap.core.setSpotlight === "function") memMap.core.setSpotlight(ids, focus);
    renderMemorySpotBadge();
  }
  function setMemoryView(view) {
    memMap.view = view === "3d" ? "3d" : "2d";
    memMap.paused = "";
    try { localStorage.setItem(MEM_VIEW_KEY, memMap.view); } catch (_) {}
    if (memMap.view === "3d" && !spatial.on) { setSpatialMode(true); return; }  // startSpatial re-applies
    applyMemoryView();
  }
  function stopMemoryMap() {
    memMap.token++;
    memMap.loading = false;
    if (memMap.core) { try { memMap.core.dispose(); } catch (_) {} }
    memMap.core = null;
    const stage = $("mem-3d-stage");
    if (stage) stage.classList.remove("is-ready");
  }
  function memoryMapFallback(reason) {
    stopMemoryMap();
    memMap.paused = reason || "guardrail";
    applyMemoryView();
    showToast(`3D memory constellation paused, showing 2D cards: ${MEM_REASONS[memMap.paused] || "guardrail tripped"}.`);
  }
  async function startMemoryMap() {
    if (memMap.core || memMap.loading) return;
    const wrap = $("mem-3d-wrap");
    const stage = $("mem-3d-stage");
    if (!wrap || !stage) return;
    memMap.loading = true;
    const token = ++memMap.token;
    let mod;
    try {
      mod = await import("/spatial-memory.js?v=103");
    } catch (_) {
      if (token === memMap.token) { memMap.loading = false; memoryMapFallback("load-failed"); }
      return;
    }
    if (token !== memMap.token) return;
    memMap.loading = false;
    memMap.core = mod.start({
      wrap,
      labels: $("mem-3d-labels"),
      graph: memMap.graph,
      mobile: spatialIsMobile(),
      reducedMotion: prefersReducedMotion(),
      onSelect: (id) => { if (token === memMap.token) selectMemoryNode(id); },
      onReady: () => { if (token === memMap.token) stage.classList.add("is-ready"); },
      onFallback: (reason) => { if (token === memMap.token) memoryMapFallback(reason); },
      onOrbitEnd: () => { if (token === memMap.token) { memMap.orbit = false; syncMemOrbitBtn(); } },
    });
    if (memMap.core) {
      memMap.core.setTime(memMap.timeMs);
      memMap.core.setSelected(memMap.selected);
      memMap.core.setActive(state.activePage === "memory");
      if (memMap.category && typeof memMap.core.setCategoryFilter === "function") memMap.core.setCategoryFilter(memMap.category);
      applyMemorySpotlight(true);
      if (memMap.orbit) setMemOrbit(true);
    }
    syncMemOrbitBtn();
    renderMemoryStageMeta();
  }
  /* v39: cinematic Auto-Orbit toggle for the 3D constellation (mirrors Fleet's Auto-Tour).
   * The 3D core ends the orbit itself on drag, zoom, a node click or Reset View (onOrbitEnd);
   * reduced motion keeps the toggle disabled and the camera still. */
  function setMemOrbit(on) {
    const want = Boolean(on) && !prefersReducedMotion();
    const core = memMap.core;
    memMap.orbit = want && core && typeof core.setAutoOrbit === "function" ? core.setAutoOrbit(true) : false;
    if (!memMap.orbit && core && typeof core.setAutoOrbit === "function") core.setAutoOrbit(false);
    syncMemOrbitBtn();
  }
  function syncMemOrbitBtn() {
    const b = $("btn-mem-autoorbit");
    if (!b) return;
    const reduced = prefersReducedMotion();
    b.disabled = reduced;
    b.classList.toggle("is-active", Boolean(memMap.orbit));
    b.setAttribute("aria-pressed", String(Boolean(memMap.orbit)));
    b.title = reduced
      ? "Auto-Orbit is off while your system asks for reduced motion"
      : "Slow cinematic orbit of the memory constellation. Drag, zoom, a node click or Reset View hands the camera back.";
  }

  /* v35: Memory legend category pills. Compose with Recall spotlight and the time scrubber
   * inside spatial-memory.js (a star stays bright only if it passes every active lens). */
  function setMemoryCategory(cat) {
    memMap.category = cat || "";
    document.querySelectorAll("[data-mem-cat]").forEach((b) => {
      const on = b.getAttribute("data-mem-cat") === memMap.category;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    const legend = document.querySelector("#mem-3d-wrap .fleet-topo-legend");
    if (legend) legend.classList.toggle("has-filter", !!memMap.category);
    if (memMap.core && typeof memMap.core.setCategoryFilter === "function") memMap.core.setCategoryFilter(memMap.category);
  }
  async function loadMemoryGraph(force = false) {
    if (memMap.fetching) return;
    if (!force && memMap.graph && Date.now() - memMap.fetchedAt < 20000) return;
    memMap.fetching = true;
    try {
      const { ok, data } = await api("/api/memory/graph");
      if (ok && data && Array.isArray(data.nodes)) setMemoryGraph(data);
      else if (!memMap.graph) setMemoryGraph({ online: false, error: (data && data.message) || "Memory graph unavailable", nodes: [], edges: [] });
    } catch (_) {
      if (!memMap.graph) setMemoryGraph({ online: false, error: "Memory graph unavailable", nodes: [], edges: [] });
    } finally {
      memMap.fetching = false;
    }
  }
  function setMemoryGraph(g) {
    memMap.fetchedAt = Date.now();
    const sig = (g.online ? "1|" : "0|") + (g.nodes || []).map((n) => `${n.id}:${n.status || ""}:${n.valid_until || ""}:${(n.text || "").length}`).join("|");
    memMap.graph = g;
    if (sig !== memMap.graphSig) {
      memMap.graphSig = sig;
      if (memMap.core) { memMap.core.setGraph(g); memMap.core.setTime(memMap.timeMs); }
      applyMemorySpotlight(false);
    }
    if (memMap.selected && !memNode(memMap.selected)) memMap.selected = "";
    renderMemoryStageMeta();
    renderMemoryInspector();
  }
  function memNode(id) {
    if (!id || !memMap.graph) return null;
    return (memMap.graph.nodes || []).find((n) => n.id === id) || null;
  }
  function memRange() {
    const g = memMap.graph || {};
    const lo = Date.parse(g.min_ts || "");
    const hi = Date.parse(g.max_ts || "");
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
    return { lo, hi: Math.max(lo, hi) };
  }
  function memFmtTs(val) {
    const ms = typeof val === "number" ? val : Date.parse(val || "");
    if (!Number.isFinite(ms)) return "--";
    const d = new Date(ms);
    const mon = d.toLocaleString("en-US", { month: "short", timeZone: "UTC" });
    return `${mon} ${d.getUTCDate()}, ${d.getUTCFullYear()} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")} UTC`;
  }
  function renderMemoryStageMeta() {
    const g = memMap.graph;
    const empty = $("mem-3d-empty");
    const loading = $("mem-3d-loading");
    const tl = $("mem-timeline");
    const count = $("mem-3d-count");
    const scrub = $("mem-scrub");
    const readout = $("mem-scrub-readout");
    const live = $("btn-mem-live");
    if (!empty || !tl) return;
    const nodes = g ? g.nodes || [] : [];
    if (loading) loading.textContent = g ? "" : "Charting Cavalier memory...";
    let msg = "";
    if (g && !g.online) msg = `<div class="mem-3d-empty-title serif">Thaladex is offline.</div><div class="muted">${esc(g.error || "No response from the memory service.")} Nothing is drawn until it answers.</div>`;
    else if (g && !nodes.length) msg = `<div class="mem-3d-empty-title serif">No memories in the cavalier layer yet.</div><div class="muted">Teach Cavalier a fact above and its first star appears here.</div>`;
    empty.innerHTML = msg;
    empty.classList.toggle("hidden", !msg);
    const range = memRange();
    tl.classList.toggle("is-disabled", !range || !nodes.length);
    if (scrub) {
      scrub.disabled = !range || !nodes.length || range.hi === range.lo;
      if (memMap.timeMs === null) scrub.value = String(MEM_SCRUB_STEPS);
      else if (range && range.hi > range.lo) scrub.value = String(Math.round(((memMap.timeMs - range.lo) / (range.hi - range.lo)) * MEM_SCRUB_STEPS));
      scrub.style.setProperty("--fill", `${(Number(scrub.value) / MEM_SCRUB_STEPS) * 100}%`);
    }
    if (live) {
      live.classList.toggle("is-active", memMap.timeMs === null);
      live.setAttribute("aria-pressed", String(memMap.timeMs === null));
    }
    if (readout) readout.textContent = memMap.timeMs === null
      ? (range ? `Live \u00b7 ${memFmtTs(range.lo)} to ${memFmtTs(range.hi)}` : "Live")
      : `As of ${memFmtTs(memMap.timeMs)}`;
    if (count) {
      const c = memMap.core ? memMap.core.counts() : { shown: nodes.length, total: nodes.length };
      count.textContent = nodes.length ? `${c.shown} of ${c.total} stars` : "";
    }
  }
  function setMemoryTime(ms) {
    memMap.timeMs = Number.isFinite(ms) ? ms : null;
    if (memMap.core) memMap.core.setTime(memMap.timeMs);
    renderMemoryStageMeta();
  }
  function onMemoryScrub() {
    const scrub = $("mem-scrub");
    const range = memRange();
    if (!scrub || !range) return;
    const f = Math.max(0, Math.min(1, Number(scrub.value) / MEM_SCRUB_STEPS));
    setMemoryTime(range.lo + (range.hi - range.lo) * f);
  }
  function selectMemoryNode(id) {
    memMap.selected = id && memNode(id) ? id : "";
    if (memMap.selected && memMap.orbit) setMemOrbit(false);   // v39: a node pick ends Auto-Orbit
    if (memMap.core) memMap.core.setSelected(memMap.selected);
    renderMemoryInspector();
  }
  const MEM_KIND_BADGE = {
    block: ["Memory Block", "is-block"],
    episode: ["Episode", "is-episode"],
    fact: ["Fact", "is-fact"],
  };
  function renderMemoryInspector() {
    const el = $("mem-inspector");
    if (!el) return;
    const n = memNode(memMap.selected);
    if (!n) {
      const nodes = (memMap.graph && memMap.graph.nodes) || [];
      const by = (k) => nodes.filter((x) => x.kind === k).length;
      const sup = nodes.filter((x) => x.kind === "fact" && x.status !== "active").length;
      el.innerHTML = `<div class="mem-insp-empty">
        <div class="hud-section-label mono">Memory Inspector</div>
        <div class="muted">Select a star to read it. Drag to orbit, scroll to zoom, and scrub the timeline to watch Cavalier's memory grow.</div>
        ${nodes.length ? `<div class="mem-insp-tally mono">
          <span><i class="lg lg-block"></i>${by("block")} blocks</span>
          <span><i class="lg lg-episode"></i>${by("episode")} episodes</span>
          <span><i class="lg lg-idle"></i>${by("fact") - sup} active facts</span>
          <span><i class="lg lg-superseded"></i>${sup} superseded</span>
        </div>` : ""}
      </div>`;
      return;
    }
    const sup = n.kind === "fact" && n.status && n.status !== "active";
    const [badge, cls] = sup ? ["Superseded Fact", "is-superseded"] : MEM_KIND_BADGE[n.kind] || ["Node", ""];
    const cite = n.citation || n.id;
    const rows = [["Valid from", memFmtTs(n.valid_from)]];
    if (n.kind === "fact") rows.push(["Valid until", n.valid_until ? memFmtTs(n.valid_until) : "Open (still valid)"]);
    if (n.status) rows.push(["Status", n.status]);
    if (n.confidence !== undefined && n.confidence !== null) rows.push(["Confidence", `${Math.round(Number(n.confidence) * 100)}%`]);
    if (n.version) rows.push(["Version", `v${n.version}`]);
    el.innerHTML = `<div class="mem-insp-head">
        <span class="mem-kind-badge mono ${cls}">${esc(badge)}</span>
        <button type="button" class="hw-btn hw-btn-sm mem-insp-close" data-mem-close aria-label="Close inspector">Close</button>
      </div>
      <div class="mem-insp-title serif">${esc(n.label || n.id)}</div>
      <div class="mem-insp-cite mono">${esc(cite)}</div>
      <div class="mem-insp-text">${esc(n.text || "(no text)")}</div>
      <dl class="mem-insp-meta mono">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      <button type="button" class="hw-btn hw-btn-champagne mem-insp-ask" data-ask="memnode" data-ask-key="${esc(n.id)}" title="Ask Cavalier about ${esc(cite)}"><span class="ask-glyph" aria-hidden="true"></span>Ask Cavalier</button>`;
  }

  function recallMemory(text) {
    switchPage("memory");
    const inp = $("memory-search-input");
    if (inp) inp.value = text;
    loadMemory(text);
  }

  async function loadNodMemory() {
    const { ok, data } = await api("/api/nod/memory");
    const meta = $("nod-mem-meta");
    const list = $("nod-mem-list");
    if (!ok || !data || !list) return;
    const skills = data.skills || [];
    const notes = data.notes || [];
    if (meta) meta.textContent = `${skills.length} skills · ${notes.length} notes`;
    const cards = [
      ...skills.map((s) => `<div class="mem-tile">
        <div class="mem-tile-head"><span class="mem-tile-title">${esc(s.name || s.title || "Skill")}</span><span class="pill pill-brass mono">skill</span></div>
        <div class="mem-fact-text">${esc(s.description || s.summary || "")}</div>
      </div>`),
      ...notes.map((n) => `<div class="mem-tile">
        <div class="mem-tile-head"><span class="mem-tile-title">${esc(n.title || n.slug || "Note")}</span><span class="pill mono">${esc(n.area || "note")}</span></div>
        <div class="mem-fact-text">${esc(n.content || n.summary || "")}</div>
      </div>`),
    ];
    list.innerHTML = cards.length ? cards.join("") : emptyState("No Nod skills or notes yet.", "They appear here as Cavalier executes runs.");
  }

  /* v37: Memory search, 3D constellation and Teach wiring (was inline in bindEvents). */
  function bindMemoryEvents() {
    $("memory-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      loadMemory($("memory-search-input").value.trim());
    });
    $("memory-search-clear").addEventListener("click", () => {
      $("memory-search-input").value = "";
      loadMemory("");
    });

    // v23 MEMORY 3D constellation
    document.querySelectorAll("[data-mem-view]").forEach((b) => {
      b.addEventListener("click", () => setMemoryView(b.getAttribute("data-mem-view")));
    });
    const memReset = $("btn-mem-reset-view");
    if (memReset) memReset.addEventListener("click", () => { if (memMap.core) memMap.core.resetView(); setMemOrbit(false); setMemoryCategory(""); });
    const memOrbit = $("btn-mem-autoorbit");
    if (memOrbit) {
      memOrbit.addEventListener("click", () => setMemOrbit(!memMap.orbit));
      syncMemOrbitBtn();
      if (window.matchMedia) {
        const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
        const onMq = () => { if (mq.matches) setMemOrbit(false); else syncMemOrbitBtn(); };
        if (mq.addEventListener) mq.addEventListener("change", onMq);
        else if (mq.addListener) mq.addListener(onMq);
      }
    }
    document.querySelectorAll("[data-mem-cat]").forEach((b) => b.addEventListener("click", () => {
      const cat = b.getAttribute("data-mem-cat") || "";
      setMemoryCategory(memMap.category === cat ? "" : cat);
    }));
    const memLive = $("btn-mem-live");
    if (memLive) memLive.addEventListener("click", () => setMemoryTime(null));
    const memScrub = $("mem-scrub");
    if (memScrub) memScrub.addEventListener("input", onMemoryScrub);
    const memInsp = $("mem-inspector");
    if (memInsp) memInsp.addEventListener("click", (e) => { if (e.target.closest("[data-mem-close]")) selectMemoryNode(""); });
    // Live Teach Cavalier (Thaladex)
    if ($("memory-teach-form")) {
      $("memory-teach-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const inp = $("memory-teach-input");
        const text = inp.value.trim();
        if (!text) return;
        const btn = $("btn-memory-teach");
        btn.disabled = true;
        btn.textContent = "Saving...";
        const { ok, data } = await api("/api/memory/teach", { method: "POST", body: { statement: text } });
        btn.disabled = false;
        btn.textContent = "Teach";
        if (ok) {
          inp.value = "";
          showToast("Saved to Thaladex cavalier memory");
          loadMemory(state.memoryQuery);
        } else {
          showToast((data && data.message) || "Failed to save memory", true);
        }
      });
    }
  }


  return {
    stopMemoryMap, applyMemoryView, loadMemory, loadNodMemory, memNode, recallMemory,
    bindMemoryEvents,
  };
}
