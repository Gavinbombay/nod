/* Cavalier MFD: Command Palette (Cmd/Ctrl+K, /) + Shortcut HUD (?) (v32 REQ-21)
 * Extracted verbatim from app.js into a zero-build ES module. app.js keeps the single source of
 * truth (BAYS, GLOBAL_KEYS, SOCIAL_KEYS, CHAT_KEYS, buildCommands) plus the global key handler and
 * Esc layering, and calls createCommandPalette(ctx) once. Every DOM id is unchanged.
 *
 * v37 (Pass 20): the ? sheet is now the Flight Manual, a 2-column frosted-glass manual grouped
 * into Navigation, Overlays & Spatial, Social & Studio, and Safety & Session. Executable rows run
 * the same buildCommands() action as the palette, but only from a fixed allowlist of safe UI
 * actions: HALT, Lock, posting and approvals are never runnable from here.
 */
export function createCommandPalette(ctx) {
  const {
    state, $, esc, buildCommands, askCavalier, recallMemory, BAYS, GLOBAL_KEYS, SOCIAL_KEYS, CHAT_KEYS,
  } = ctx;

  const palette = { open: false, items: [], sel: 0, returnFocus: null };

  function fuzzyScore(hay, q) {
    let pos = -1;
    let first = -1;
    for (const ch of q) {
      pos = hay.indexOf(ch, pos + 1);
      if (pos === -1) return -1;
      if (first === -1) first = pos;
    }
    return first;
  }

  function filterCommands(query) {
    const q = query.trim().toLowerCase();
    const all = buildCommands();
    if (!q) return all;
    const scored = [];
    all.forEach((c, i) => {
      const sc = fuzzyScore(`${c.label} ${c.hint}`.toLowerCase(), q.replace(/\s+/g, ""));
      if (sc >= 0) scored.push({ c, sc, i });
    });
    scored.sort((a, b) => a.sc - b.sc || a.i - b.i);
    const raw = query.trim();
    const ask = { id: "ask", group: "Ask", label: `Ask Cavalier: ${raw}`, hint: "", keys: [], run: () => askCavalier(raw) };
    const recall = { id: "recall", group: "Ask", label: `Recall: ${raw}`, hint: "", keys: [], run: () => recallMemory(raw) };
    if (!scored.length) return [ask, recall];
    const out = scored.map((x) => x.c);
    if (raw.length >= 2) out.push(ask, recall);
    return out;
  }

  function kbdHtml(keys) {
    return (keys || []).map((k) => `<kbd class="kbd">${esc(k)}</kbd>`).join("");
  }

  function renderPaletteResults() {
    const ul = $("cmd-results");
    if (!ul) return;
    if (palette.sel >= palette.items.length) palette.sel = Math.max(0, palette.items.length - 1);
    ul.innerHTML = palette.items.map((c, i) => `<li class="cmd-row ${i === palette.sel ? "is-selected" : ""}" role="option" id="cmd-opt-${i}" aria-selected="${i === palette.sel}" data-cmd-idx="${i}">
        <span class="cmd-group mono">${esc(c.group)}</span>
        <span class="cmd-label">${esc(c.label)}</span>
        <span class="cmd-keys">${kbdHtml(c.keys)}</span>
      </li>`).join("");
    const inp = $("cmd-input");
    if (inp) inp.setAttribute("aria-activedescendant", palette.items.length ? `cmd-opt-${palette.sel}` : "");
    const selEl = ul.querySelector(".is-selected");
    if (selEl) selEl.scrollIntoView({ block: "nearest" });
  }

  function openPalette() {
    if (!state.authenticated) return;
    closeShortcutHud(false);
    palette.returnFocus = document.activeElement;
    palette.open = true;
    palette.sel = 0;
    const inp = $("cmd-input");
    inp.value = "";
    palette.items = filterCommands("");
    renderPaletteResults();
    $("cmd-palette").classList.remove("hidden");
    inp.focus();
  }

  function closePalette(restoreFocus = true) {
    const el = $("cmd-palette");
    if (!el || el.classList.contains("hidden")) return false;
    el.classList.add("hidden");
    palette.open = false;
    if (restoreFocus && palette.returnFocus && typeof palette.returnFocus.focus === "function" && document.contains(palette.returnFocus)) {
      palette.returnFocus.focus();
    }
    palette.returnFocus = null;
    return true;
  }

  function runPaletteItem(idx) {
    const c = palette.items[idx];
    if (!c) return;
    closePalette(false);
    try {
      c.run();
    } catch (_) {}
  }

  /* v37: commands the Flight Manual may run. Navigation, overlays, rail, spatial and theme only. */
  /* v47: morning-brief only projects a read-only glass card, so the manual may run it too. */
  const MANUAL_SAFE = /^(?:bay-[a-z]+|theme-[a-z-]+|social-studio|studio-gallery|deck-overview|timeline|rail-compact|approval-rail|spatial-mode|morning-brief|@palette)$/;

  function manualKeysHtml(keys) {
    return (keys || []).map((k) => (k === "|"
      ? `<span class="fm-or" aria-hidden="true">/</span>`
      : `<kbd class="kbd fm-kbd">${esc(k)}</kbd>`)).join("");
  }

  function manualRowHtml(r) {
    const keys = r.keys && r.keys.length ? `<span class="fm-keys">${manualKeysHtml(r.keys)}</span>` : "";
    const note = r.note ? `<span class="fm-note mono">${esc(r.note)}</span>` : "";
    const label = `<span class="fm-label">${esc(r.label)}${note}</span>`;
    if (r.cmd && MANUAL_SAFE.test(r.cmd)) {
      const on = r.active ? " is-active" : "";
      return `<button type="button" class="fm-row is-exec${on}" data-fm-cmd="${esc(r.cmd)}" title="Run: ${esc(r.label)}">${label}${keys}<span class="fm-run mono" aria-hidden="true">Run</span></button>`;
    }
    const tone = r.tone ? ` data-tone="${esc(r.tone)}"` : "";
    return `<div class="fm-row"${tone}>${label}${keys}</div>`;
  }

  function manualSections() {
    const cmds = buildCommands();
    const st = state.status || {};
    const halted = Boolean(st.halted);
    const themes = cmds.filter((c) => c.group === "Theme").map((c) => ({
      label: c.label.replace(/^Theme:\s*/, "Theme · "), cmd: c.id, active: /\bactive\b/.test(c.hint || ""),
    }));
    return [
      { id: "nav", title: "Navigation", sub: "Bays, drawers and the composer", rows: [
        ...BAYS.map((b) => ({ keys: [b.key], label: b.label, cmd: `bay-${b.page}` })),
        { keys: ["g", "o"], label: "Deck Overview", cmd: "deck-overview" },
        { keys: ["g", "t"], label: "Mission Timeline", cmd: "timeline" },
        ...CHAT_KEYS.filter((k) => k.keys[0] !== "Esc").map((k) => ({ keys: k.keys, label: `Chat: ${k.label}` })),
      ] },
      { id: "overlay", title: "Overlays & Spatial", sub: "Glass layers over the deck", rows: [
        { keys: ["Cmd/Ctrl", "K", "|", "/"], label: "Command Palette", cmd: "@palette" },
        { keys: ["/", "Enter"], label: "Morning Command Brief", note: "zero LLM", cmd: "morning-brief" },
        { keys: ["b"], label: "Zen Icon Rail", note: "desktop", cmd: "rail-compact" },
        { keys: ["g", "a"], label: "Approval Rail", cmd: "approval-rail" },
        { keys: [], label: "Spatial 3D Mode", note: "Cavalier Core medallion", cmd: "spatial-mode" },
        { keys: ["?"], label: "This Flight Manual" },
        { keys: ["Esc"], label: "Close Overlay / Reset", note: "one layer per press" },
      ] },
      { id: "social", title: "Social & Studio", sub: "Triage, Studio threads and media", rows: [
        { keys: [], label: "Studio Media Gallery", note: "Studio media + charts", cmd: "studio-gallery" },
        { keys: ["Alt", "Up", "|", "Down"], label: "Thread Reorder" },
        { keys: ["Left", "|", "Right"], label: "Lightbox previous / next" },
        ...SOCIAL_KEYS.map((k) => ({ keys: k.keys, label: k.label })),
      ] },
      { id: "safety", title: "Safety & Session", sub: "Read-only here: never triggered from the manual", rows: [
        { keys: [], label: halted ? "Emergency HALT engaged" : "Emergency HALT armed",
          note: halted ? "shipping locked · release from the top bar" : "top bar · stops all shipping", tone: halted ? "halt" : "armed" },
        { keys: [], label: "Lock Deck", note: "rail Lock button · PIN gate" },
        { keys: [], label: "Approval gate", note: "every post and reply waits for you", tone: "armed" },
        ...themes,
      ] },
    ];
  }

  function renderShortcutHud() {
    const body = $("shortcut-hud-body");
    if (!body) return;
    body.classList.add("fm-grid");
    body.innerHTML = manualSections().map((sec) => `<section class="shortcut-group fm-cat" data-fm-cat="${sec.id}" aria-labelledby="fm-cat-${sec.id}">
        <header class="fm-cat-head"><span class="fm-cat-glyph" aria-hidden="true"></span><div><div class="hud-section-label mono" id="fm-cat-${sec.id}">${esc(sec.title)}</div><div class="fm-cat-sub">${esc(sec.sub)}</div></div></header>
        <div class="fm-rows">${sec.rows.map(manualRowHtml).join("")}</div>
      </section>`).join("");
  }

  function runManualCommand(id) {
    if (!MANUAL_SAFE.test(id || "")) return;
    closeShortcutHud();
    if (id === "@palette") { openPalette(); return; }
    const c = buildCommands().find((x) => x.id === id);
    if (!c) return;
    try { c.run(); } catch (_) {}
  }

  function openShortcutHud() {
    if (!state.authenticated) return;
    closePalette(false);
    renderShortcutHud();
    $("shortcut-hud").classList.remove("hidden");
    const c = $("btn-shortcut-close");
    if (c) c.focus();
  }

  function closeShortcutHud() {
    const el = $("shortcut-hud");
    if (!el || el.classList.contains("hidden")) return false;
    el.classList.add("hidden");
    return true;
  }

  function bindPaletteCoreEvents() {
    const inp = $("cmd-input");
    inp.addEventListener("input", () => {
      palette.items = filterCommands(inp.value);
      palette.sel = 0;
      renderPaletteResults();
    });
    inp.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (palette.items.length) palette.sel = (palette.sel + 1) % palette.items.length;
        renderPaletteResults();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (palette.items.length) palette.sel = (palette.sel - 1 + palette.items.length) % palette.items.length;
        renderPaletteResults();
      } else if (e.key === "Enter") {
        e.preventDefault();
        runPaletteItem(palette.sel);
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closePalette(true);
      }
    });
    $("cmd-results").addEventListener("mousemove", (e) => {
      const row = e.target.closest("[data-cmd-idx]");
      if (!row) return;
      const i = Number(row.getAttribute("data-cmd-idx"));
      if (i !== palette.sel) {
        palette.sel = i;
        $("cmd-results").querySelectorAll(".cmd-row").forEach((r, j) => r.classList.toggle("is-selected", j === i));
      }
    });
    $("cmd-results").addEventListener("click", (e) => {
      const row = e.target.closest("[data-cmd-idx]");
      if (row) runPaletteItem(Number(row.getAttribute("data-cmd-idx")));
    });
    $("cmd-palette").addEventListener("mousedown", (e) => {
      if (e.target === $("cmd-palette")) {
        e.preventDefault();
        closePalette(true);
      }
    });
    $("shortcut-hud").addEventListener("mousedown", (e) => {
      if (e.target === $("shortcut-hud")) closeShortcutHud();
    });
    $("btn-shortcut-close").addEventListener("click", () => closeShortcutHud());
    $("shortcut-hud-body").addEventListener("click", (e) => {
      const row = e.target.closest("[data-fm-cmd]");
      if (row) runManualCommand(row.getAttribute("data-fm-cmd"));
    });
    if ($("btn-shortcut-hud")) $("btn-shortcut-hud").addEventListener("click", () => openShortcutHud());
  }

  return {
    palette, filterCommands, kbdHtml, renderPaletteResults, openPalette, closePalette, runPaletteItem,
    renderShortcutHud, openShortcutHud, closeShortcutHud, bindPaletteCoreEvents,
  };
}
