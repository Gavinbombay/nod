/* Cavalier MFD: Command Palette (Cmd/Ctrl+K, /) + Shortcut HUD (?) (v72 R8-A)
 * Unified read-only fuzzy search across static commands plus cached (15s TTL, <=60 items)
 * Dossiers (CASE), Blinded Councils (COUNCIL), Receipts (RCPT), Runbooks (RUNBOOK),
 * Fleet Nodes (NODE), and Skills (SKILL) from GET /api/palette/index.
 * Exact ID matches rank strictly above fuzzy names; dynamic items are navigation-only
 * (zero Wake/Sleep/Approve/HALT triggers); renderPaletteResults uses pure createElement/textContent.
 */
const INDEX_TTL_MS = 15000;
const INDEX_MAX_ITEMS = 60;
const ALLOWED_TYPES = new Set(["CASE", "COUNCIL", "RCPT", "RUNBOOK", "NODE", "SKILL"]);

export function createCommandPalette(ctx) {
  const {
    state, $, esc, api, switchPage, buildCommands, askCavalier, recallMemory,
    BAYS, SOCIAL_KEYS, CHAT_KEYS,
  } = ctx;

  const palette = { open: false, items: [], sel: 0, returnFocus: null };
  const dyn = { items: [], fetchedAt: 0, inflight: null };

  function navForRecord(item) {
    const id = String(item.id || "");
    const t = String(item.type || "").toUpperCase();
    const go = typeof switchPage === "function" ? switchPage : () => {};
    if (t === "CASE") {
      return () => {
        go("automations");
        try { window.dispatchEvent(new CustomEvent("cavalier:open-case", { detail: { caseId: id } })); } catch {}
      };
    }
    if (t === "COUNCIL") {
      return () => {
        try { window.dispatchEvent(new CustomEvent("cavalier:open-council", { detail: { councilId: id } })); } catch {}
      };
    }
    if (t === "RUNBOOK") {
      return () => {
        go("automations");
        try { window.dispatchEvent(new CustomEvent("cavalier:open-runbooks", { detail: { runbookId: id } })); } catch {}
      };
    }
    if (t === "RCPT") {
      return () => {
        go("system");
        setTimeout(() => {
          const el = $("fleet-receipts-panel");
          if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "nearest" });
        }, 120);
      };
    }
    if (t === "NODE") {
      return () => { go("system"); };
    }
    if (t === "SKILL") {
      return () => {
        const tgt = String(item.target_tab || "");
        go(tgt === "runs" ? "dispatch" : (tgt || "dispatch"));
        if (String(item.subtab || "") === "cli") {
          const cliTab = document.querySelector('#runs-submodes [data-runs-tab="cli"]');
          if (cliTab) cliTab.click();
        }
      };
    }
    return () => { go("chat"); };
  }

  function normalizeDynamicItems(rawList) {
    if (!Array.isArray(rawList)) return [];
    const out = [];
    for (const raw of rawList) {
      if (out.length >= INDEX_MAX_ITEMS) break;
      if (!raw || typeof raw !== "object") continue;
      if (raw.nav_only !== true) continue;
      const t = String(raw.type || "").toUpperCase();
      if (!ALLOWED_TYPES.has(t)) continue;
      const id = String(raw.id || "").trim();
      if (!id) continue;
      const title = String(raw.title || id).trim();
      const subtitle = String(raw.subtitle || "").trim();
      out.push({
        id: `dyn:${t}:${id}`,
        recordId: id,
        badge: t,
        group: t,
        label: title,
        subtitle: subtitle ? `${id} · ${subtitle}` : id,
        hint: `${id} ${t} ${subtitle}`,
        keys: [],
        dynamic: true,
        nav_only: true,
        run: navForRecord({ ...raw, id, type: t }),
      });
    }
    return out;
  }

  function refreshDynamicIndex(force = false) {
    if (!state.authenticated || typeof api !== "function") return;
    if (!force && dyn.fetchedAt && Date.now() - dyn.fetchedAt < INDEX_TTL_MS) return;
    if (dyn.inflight) return;
    dyn.inflight = api("/api/palette/index")
      .then((res) => {
        if (res && res.ok && res.data && Array.isArray(res.data.items)) {
          dyn.items = normalizeDynamicItems(res.data.items);
          dyn.fetchedAt = Date.now();
          if (palette.open) {
            const inp = $("cmd-input");
            palette.items = filterCommands(inp ? inp.value : "");
            if (palette.sel >= palette.items.length) palette.sel = 0;
            renderPaletteResults();
          }
        }
      })
      .catch(() => {})
      .finally(() => { dyn.inflight = null; });
  }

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

  function rankCommand(c, q, qCompact) {
    const rid = String(c.recordId || "").toLowerCase();
    const lbl = String(c.label || "").toLowerCase();
    const hay = `${rid} ${lbl} ${String(c.hint || "").toLowerCase()} ${String(c.badge || c.group || "").toLowerCase()}`;
    if (rid && (rid === q || rid === qCompact)) return [0, 0];
    if (rid && (rid.startsWith(q) || rid.startsWith(qCompact))) return [1, rid.length];
    if (rid && rid.includes(q)) return [2, rid.indexOf(q)];
    const subIdx = lbl.indexOf(q);
    if (subIdx >= 0) return [3, subIdx];
    const hayIdx = hay.indexOf(q);
    if (hayIdx >= 0) return [4, hayIdx];
    const fz = fuzzyScore(hay, qCompact);
    if (fz >= 0) return [5, fz];
    return null;
  }

  function filterCommands(query) {
    const raw = String(query || "").trim();
    const q = raw.toLowerCase();
    const qCompact = q.replace(/\s+/g, "");
    const staticCmds = buildCommands().map((c) => ({
      ...c,
      badge: c.badge || "CMD",
      recordId: c.recordId || "",
      subtitle: c.subtitle || "",
    }));
    const all = [...staticCmds, ...dyn.items];
    if (!q) return all;
    const scored = [];
    all.forEach((c, i) => {
      const r = rankCommand(c, q, qCompact);
      if (r) scored.push({ c, tier: r[0], sc: r[1], i });
    });
    scored.sort((a, b) => a.tier - b.tier || a.sc - b.sc || a.i - b.i);
    const ask = { id: "ask", badge: "CMD", group: "Ask", label: `Ask Cavalier: ${raw}`, hint: "", keys: [], run: () => askCavalier(raw) };
    const recall = { id: "recall", badge: "CMD", group: "Ask", label: `Recall: ${raw}`, hint: "", keys: [], run: () => recallMemory(raw) };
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
    ul.textContent = "";
    const frag = document.createDocumentFragment();
    palette.items.forEach((c, i) => {
      const li = document.createElement("li");
      li.className = `cmd-row${i === palette.sel ? " is-selected" : ""}`;
      li.setAttribute("role", "option");
      li.id = `cmd-opt-${i}`;
      li.setAttribute("aria-selected", String(i === palette.sel));
      li.setAttribute("data-cmd-idx", String(i));

      const badgeText = String(c.badge || "CMD").toUpperCase();
      const badge = document.createElement("span");
      badge.className = `cmd-group cmd-badge is-${badgeText.toLowerCase()} mono`;
      badge.textContent = badgeText;
      li.appendChild(badge);

      const main = document.createElement("div");
      main.className = "cmd-main";
      const lbl = document.createElement("span");
      lbl.className = "cmd-label";
      lbl.textContent = String(c.label || "");
      main.appendChild(lbl);
      if (c.subtitle) {
        const sub = document.createElement("span");
        sub.className = "cmd-sub mono";
        sub.textContent = String(c.subtitle);
        main.appendChild(sub);
      }
      li.appendChild(main);

      const keysWrap = document.createElement("span");
      keysWrap.className = "cmd-keys";
      (c.keys || []).forEach((k) => {
        const kbd = document.createElement("kbd");
        kbd.className = "kbd";
        kbd.textContent = String(k);
        keysWrap.appendChild(kbd);
      });
      li.appendChild(keysWrap);
      frag.appendChild(li);
    });
    ul.appendChild(frag);
    const inp = $("cmd-input");
    if (inp) inp.setAttribute("aria-activedescendant", palette.items.length ? `cmd-opt-${palette.sel}` : "");
    const selEl = ul.querySelector(".is-selected");
    if (selEl) selEl.scrollIntoView({ block: "nearest" });
  }

  function openPalette() {
    const pg = $("pin-gate");
    if (!state.authenticated || (pg && !pg.classList.contains("hidden"))) return;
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
    refreshDynamicIndex(false);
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
    const pg = $("pin-gate");
    if (!state.authenticated || (pg && !pg.classList.contains("hidden"))) return;
    const c = palette.items[idx];
    if (!c) return;
    if (c.dynamic && c.nav_only !== true) return;
    if (Object.prototype.hasOwnProperty.call(c, "nav_only") && c.nav_only !== true) return;
    closePalette(false);
    try {
      c.run();
    } catch {}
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
    try { c.run(); } catch {}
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
