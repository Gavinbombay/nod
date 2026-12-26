/* Cavalier Agent Capabilities Row (v62)
 * Mode bar, slash commands, @ context chips, Paste-a-URL ingest, premise challenge cards,
 * 3-angle council rows, tool provenance timeline, probe budget gauge, and the docked
 * Living Dossier. All dynamic content is escaped; no inline handlers.
 */
import {
  esc as escHtml, safeHttpsUrl, parseMaybe, normalizeCase, investigateTarget, loadCase,
  reverifyCase, stageCase, distillRule, openAutomations, renderCaseSummaryHtml,
  verdictBadgeHtml, toolTraceHtml, preflightStripHtml,
} from "./automations-view.js?v=102";

const MODES = [
  { id: "direct", label: "Direct", hint: "Answer directly" },
  { id: "challenge", label: "Challenge", hint: "Challenge the premise before drafting" },
  { id: "investigate", label: "Investigate", hint: "Run bounded read-only probes first" },
  { id: "council", label: "Council", hint: "Investigator, Skeptic, Drafter" },
];

const SLASH = [
  { cmd: "investigate", hint: "Build a living dossier from read-only probes", mode: "investigate" },
  { cmd: "challenge", hint: "Challenge the premise and list counterexamples", mode: "challenge" },
  { cmd: "council", hint: "Investigator, Skeptic, Drafter in 3 passes", mode: "council" },
  { cmd: "autoreply", hint: "Draft a receipt-backed reply for approval" },
  { cmd: "pulse", hint: "Run a quiet heartbeat pulse (dry run)" },
  { cmd: "distill", hint: "Distill a learned rule from the active dossier" },
  { cmd: "brief", hint: "Morning command brief" },
  { cmd: "wake", hint: "Preview Wake-on-LAN status and confirm waking a GPU rig" },
  { cmd: "cli", hint: "Dispatch a bounded read-only CLI agent run" },
];

const CONTEXTS = [
  { id: "repo", hint: "Active GitHub repository" },
  { id: "dossier", hint: "Active living dossier" },
  { id: "draft", hint: "Current Studio draft" },
  { id: "fleet", hint: "Compute fleet telemetry" },
  { id: "memory", hint: "Thaladex memory recall" },
];

const URL_RE = /https:\/\/(?:www\.)?(?:github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+(?:\/(?:issues|pull)\/\d+)?|(?:x|twitter)\.com\/[A-Za-z0-9_]{1,15}\/status\/\d+)/;

export function createChatCapabilities(ctx) {
  const { state, $ } = ctx;
  const esc = ctx.esc || escHtml;
  const toast = (msg, isErr) => { if (ctx.showToast) ctx.showToast(msg, isErr); };

  const cap = {
    mode: "direct",
    chips: [],
    pop: { open: false, kind: "", items: [], idx: 0, start: 0 },
    urlDismissed: "",
    lastBudget: null,
    activeCaseId: "",
    dockOpen: false,
  };
  try {
    const m = localStorage.getItem("cavalier_chat_mode");
    if (MODES.some((x) => x.id === m)) cap.mode = m;
  } catch {
    cap.mode = "direct";
  }

  const safeId = (v) => (/^[A-Za-z0-9_-]{1,64}$/.test(String(v || "")) ? String(v) : "");

  function metaOf(m) {
    if (!m) return null;
    return parseMaybe(m.meta ?? m.meta_json, null);
  }

  /* ---------------- Turn payload ---------------- */
  function turnPayload(fullMsg) {
    const text = String(fullMsg || "").trim();
    const sm = /^\/([a-z]+)\b/.exec(text);
    const def = sm ? SLASH.find((s) => s.cmd === sm[1]) : null;
    const refs = cap.chips.map((c) => (c === "dossier" && cap.activeCaseId ? `@dossier:${cap.activeCaseId}` : `@${c}`));
    const out = { mode: def && def.mode ? def.mode : cap.mode, context_refs: refs };
    if (def) out.slash_command = def.cmd;
    return out;
  }

  /* ---------------- Capability row ---------------- */
  function renderRow() {
    const row = $("chat-cap-row");
    if (!row) return;
    row.innerHTML = `<div class="mc-mode-bar" role="radiogroup" aria-label="Chat mode">${MODES.map((m) => `<button type="button" role="radio" class="mc-mode-btn${cap.mode === m.id ? " is-active" : ""}" aria-checked="${cap.mode === m.id}" data-cap-mode="${m.id}" title="${esc(m.hint)}">${esc(m.label)}</button>`).join("")}</div>
      <div class="mc-ctx-chips" aria-label="Attached context">${cap.chips.map((c) => `<span class="mc-ctx-chip mono">@${esc(c)}${c === "dossier" && cap.activeCaseId ? `:${esc(cap.activeCaseId)}` : ""}<button type="button" class="mc-ctx-x" data-cap-unchip="${esc(c)}" aria-label="Remove @${esc(c)}">x</button></span>`).join("")}
        <button type="button" class="mc-ctx-add mono" data-cap-addctx="1" aria-haspopup="listbox" title="Attach context (@)">@ Context</button>
      </div>
      <button type="button" class="mc-ctx-add mono mc-cap-auto" data-cap-open-auto="1" title="Open Automations and Cases">Automations</button>`;
  }

  function renderBudget() {
    const g = $("chat-budget-gauge");
    if (!g) return;
    const b = cap.lastBudget || {};
    const used = Number(b.probes_used ?? b.probes ?? NaN);
    const max = Number(b.max_probes ?? 8);
    const ms = Number(b.elapsed_ms ?? NaN);
    const tok = Number(b.approx_tokens ?? b.tokens ?? NaN);
    const pct = Number.isFinite(used) && max > 0 ? Math.min(100, Math.round((used / max) * 100)) : 0;
    g.title = "Context and probe budget for the last turn";
    g.innerHTML = `<span class="mc-bg-label">Probes</span><span class="mc-bg-val">${Number.isFinite(used) ? esc(used) : "--"}/${esc(max)}</span><span class="mc-bg-track" aria-hidden="true"><span class="mc-bg-fill" style="width:${pct}%"></span></span><span class="mc-bg-val">${Number.isFinite(ms) ? `${esc(Math.round(ms))} ms` : "-- ms"}</span><span class="mc-bg-val">${Number.isFinite(tok) ? `~${esc(Math.round(tok))} tok` : "~-- tok"}</span>`;
  }

  /* ---------------- Slash / @ popup ---------------- */
  function closePop() {
    cap.pop.open = false;
    const pop = $("chat-slash-pop");
    if (pop) { pop.hidden = true; pop.innerHTML = ""; }
    const inp = $("chat-input");
    if (inp) inp.removeAttribute("aria-activedescendant");
  }

  function renderPop() {
    const pop = $("chat-slash-pop");
    if (!pop) return;
    if (!cap.pop.open || !cap.pop.items.length) { closePop(); return; }
    pop.hidden = false;
    pop.innerHTML = cap.pop.items.map((it, i) => `<button type="button" role="option" id="mc-pop-${i}" class="mc-pop-item${i === cap.pop.idx ? " is-active" : ""}" aria-selected="${i === cap.pop.idx}" data-cap-pick="${i}"><span class="mono">${cap.pop.kind === "slash" ? "/" : "@"}${esc(it.cmd || it.id)}</span><span class="mc-pop-hint">${esc(it.hint)}</span></button>`).join("");
    const inp = $("chat-input");
    if (inp) inp.setAttribute("aria-activedescendant", `mc-pop-${cap.pop.idx}`);
  }

  function updatePopFromInput() {
    const inp = $("chat-input");
    if (!inp) return;
    const v = inp.value;
    const caret = inp.selectionStart ?? v.length;
    const before = v.slice(0, caret);
    const slash = /^\/([a-z]*)$/.exec(before);
    if (slash) {
      const q = slash[1];
      cap.pop = { open: true, kind: "slash", items: SLASH.filter((s) => s.cmd.startsWith(q)), idx: 0, start: 0 };
      renderPop();
      return;
    }
    const at = /(^|\s)@([a-z]*)$/.exec(before);
    if (at) {
      const q = at[2];
      cap.pop = { open: true, kind: "ctx", items: CONTEXTS.filter((c) => c.id.startsWith(q)), idx: 0, start: caret - q.length - 1 };
      renderPop();
      return;
    }
    closePop();
  }

  function pick(i) {
    const it = cap.pop.items[i];
    const inp = $("chat-input");
    if (!it || !inp) { closePop(); return; }
    const v = inp.value;
    const caret = inp.selectionStart ?? v.length;
    if (cap.pop.kind === "slash") {
      inp.value = `/${it.cmd} ${v.slice(caret).replace(/^\S*\s?/, "")}`;
      const pos = it.cmd.length + 2;
      inp.setSelectionRange(pos, pos);
    } else {
      addChip(it.id);
      inp.value = v.slice(0, cap.pop.start) + v.slice(caret);
      inp.setSelectionRange(cap.pop.start, cap.pop.start);
    }
    closePop();
    inp.dispatchEvent(new Event("input", { bubbles: true }));
    inp.focus();
  }

  function addChip(id) {
    if (!CONTEXTS.some((c) => c.id === id) || cap.chips.includes(id)) return;
    cap.chips.push(id);
    renderRow();
  }

  function onKeydown(e) {
    if (!cap.pop.open) return;
    const n = cap.pop.items.length;
    if (e.key === "ArrowDown") { e.preventDefault(); e.stopImmediatePropagation(); cap.pop.idx = (cap.pop.idx + 1) % n; renderPop(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); e.stopImmediatePropagation(); cap.pop.idx = (cap.pop.idx - 1 + n) % n; renderPop(); }
    else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); e.stopImmediatePropagation(); pick(cap.pop.idx); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); closePop(); }
  }

  /* ---------------- Paste-a-URL banner ---------------- */
  function updateUrlBanner() {
    const ban = $("chat-url-banner");
    const inp = $("chat-input");
    if (!ban || !inp) return;
    const m = URL_RE.exec(inp.value || "");
    const url = m ? safeHttpsUrl(m[0]) : "";
    if (!url || url === cap.urlDismissed) { ban.classList.add("hidden"); ban.innerHTML = ""; return; }
    const isGh = /github\.com/.test(url);
    const label = isGh ? url.replace(/^https:\/\/(?:www\.)?github\.com\//, "").replace(/\/(issues|pull)\//, "#") : "X post";
    ban.classList.remove("hidden");
    ban.innerHTML = `<span class="mc-url-dot" aria-hidden="true"></span>
      <span class="mc-url-text">Detected ${isGh ? "GitHub" : "X"} target <b class="mono">${esc(label)}</b>. Investigate builds a read-only living dossier.</span>
      <span class="mc-url-actions"><button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-cap-investigate="${esc(url)}">Investigate</button><button type="button" class="hw-btn hw-btn-sm" data-cap-url-dismiss="${esc(url)}">Dismiss</button></span>`;
  }

  async function runInvestigate(url, btn) {
    if (btn) { btn.disabled = true; btn.textContent = "Investigating..."; }
    const r = await investigateTarget({ target_url: url, mode: "investigate" });
    if (r.ok) {
      cap.urlDismissed = url;
      updateUrlBanner();
      if (safeId(r.caseId)) { cap.activeCaseId = safeId(r.caseId); if (!cap.chips.includes("dossier")) cap.chips.push("dossier"); renderRow(); }
      openDock(r.case || null);
      toast(`Dossier ${safeId(r.caseId)} ready. Review before staging.`);
    } else {
      toast(r.error, true);
      if (btn) { btn.disabled = false; btn.textContent = "Investigate"; }
    }
  }

  /* ---------------- Docked Living Dossier ---------------- */
  function setDock(open) {
    cap.dockOpen = open;
    const dock = $("dossier-dock");
    const split = $("chat-dock-split");
    const btn = $("btn-dock-dossier");
    if (dock) dock.hidden = !open;
    if (split) split.classList.toggle("is-dossier-docked", open);
    if (btn) { btn.setAttribute("aria-pressed", String(open)); btn.classList.toggle("is-active", open); }
  }

  function renderDock(c, msg) {
    const dock = $("dossier-dock");
    if (!dock) return;
    const halted = Boolean(state.status && state.status.halted);
    dock.innerHTML = `<div class="mc-dock-head">
        <span class="mc-dock-title">Living Dossier</span>
        <button type="button" class="hw-btn hw-btn-sm" data-cap-dock-close="1" aria-label="Close dossier">Close</button>
      </div>
      <div class="mc-dock-body">
        ${msg ? `<div class="mc-auto-flash is-${esc(msg.tone)}" role="status">${esc(msg.text)}</div>` : ""}
        ${renderCaseSummaryHtml(c, { compact: true })}
        ${c ? preflightStripHtml(c.preflight) : ""}
        ${c ? toolTraceHtml(c.tool_trace) : ""}
      </div>
      ${c ? `<div class="mc-dock-actions">
        <button type="button" class="hw-btn hw-btn-sm" data-cap-dock-act="reverify" data-id="${esc(c.id)}">Re-verify Evidence</button>
        <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-cap-dock-act="stage" data-id="${esc(c.id)}" ${halted ? "disabled" : ""}>Stage</button>
        <button type="button" class="hw-btn hw-btn-sm" data-cap-dock-act="open" data-id="${esc(c.id)}">Open in Automations</button>
      </div>` : ""}`;
  }

  async function openDock(c, caseId) {
    setDock(true);
    let cur = c ? normalizeCase(c) : null;
    renderDock(cur);
    const id = (cur && cur.id) || caseId || cap.activeCaseId;
    if (id) {
      cap.activeCaseId = id;
      const fresh = await loadCase(id);
      if (fresh) { cur = fresh; renderDock(cur); }
    }
  }

  async function dockAction(act, id, btn) {
    if (act === "open") { setDock(false); openAutomations(id); return; }
    if (btn) btn.disabled = true;
    const r = act === "reverify" ? await reverifyCase(id) : await stageCase(id);
    if (r.ok) renderDock(r.case, { tone: "ok", text: act === "reverify" ? "Evidence re-verified." : "Staged with a fresh approval digest. Approve from Automations." });
    else renderDock(await loadCase(id), { tone: "error", text: r.error });
  }

  /* ---------------- Structured assistant cards ---------------- */
  function renderMetaHtml(m, idx) {
    const meta = metaOf(m);
    if (!meta) return "";
    const parts = [];
    const ch = parseMaybe(meta.challenge, null);
    if (ch && (ch.hidden_premise || ch.verdict || (Array.isArray(ch.options) && ch.options.length))) {
      const counter = Array.isArray(ch.counterexamples) ? ch.counterexamples : [];
      const opts = (Array.isArray(ch.options) ? ch.options : []).slice(0, 3);
      parts.push(`<div class="mc-card mc-challenge">
        <div class="mc-card-head"><span class="mc-card-title">Premise Challenge</span>${verdictBadgeHtml(ch.verdict || meta.verdict)}</div>
        ${ch.hidden_premise ? `<div class="mc-kv"><span class="mc-k mono">Hidden premise</span><span>${esc(ch.hidden_premise)}</span></div>` : ""}
        ${counter.length ? `<div class="mc-kv"><span class="mc-k mono">Counterexamples</span><ul class="mc-list">${counter.slice(0, 5).map((x) => `<li>${esc(typeof x === "string" ? x : (x.text || x.summary || ""))}</li>`).join("")}</ul></div>` : ""}
        ${opts.length ? `<div class="mc-opt-row">${opts.map((o, i) => `<button type="button" class="mc-opt-btn" data-cap-option="${idx}:${i}">${esc(typeof o === "string" ? o : (o.label || o.text || ""))}</button>`).join("")}</div>` : ""}
        ${ch.authentic_addition ? `<div class="mc-addition"><span class="mc-k mono">Authentic addition</span><span>${esc(ch.authentic_addition)}</span></div>` : ""}
      </div>`);
    }
    const council = parseMaybe(meta.council, null);
    if (council) {
      const rows = Array.isArray(council)
        ? council
        : ["investigator", "skeptic", "drafter"].filter((k) => council[k]).map((k) => ({ role: k, ...(typeof council[k] === "string" ? { summary: council[k] } : council[k]) }));
      if (rows.length) {
        parts.push(`<div class="mc-card mc-council"><div class="mc-card-head"><span class="mc-card-title">3-Angle Council</span></div>
          ${rows.slice(0, 3).map((r) => `<div class="mc-council-row"><span class="mc-council-role mono">${esc(String(r.role || r.angle || "").replace(/^./, (s) => s.toUpperCase()))}</span><span class="mc-council-text">${esc(r.summary || r.text || r.output || "")}</span></div>`).join("")}
        </div>`);
      }
    }
    if (meta.no_reply_reason) {
      parts.push(`<div class="mc-card mc-noreply"><span class="mc-badge is-muted mono">NO_REPLY</span><span>${esc(meta.no_reply_reason)}</span></div>`);
    }
    const wol = parseMaybe(meta.wake_preview ?? meta.wol_confirm ?? (meta.action === "wake_confirm" ? meta : null), null);
    if (wol && (wol.node || wol.target)) {
      const node = String(wol.node || wol.target || "");
      const reason = String(wol.reason || "Interactive session");
      const curState = String(wol.state || "sleeping");
      const halted = Boolean(state.status && state.status.halted);
      parts.push(`<div class="mc-card mc-wol-card">
        <div class="mc-card-head"><span class="mc-card-title">Wake-on-LAN Confirmation</span><span class="mc-badge is-amber mono">${esc(curState.toUpperCase())}</span></div>
        <div class="mc-kv"><span class="mc-k mono">Target Rig</span><span>${esc(node)} · ${esc(reason)}</span></div>
        <div class="mc-card-actions">
          <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-cap-act="confirm-wake" data-node="${esc(node)}" data-reason="${esc(reason)}" ${halted ? "disabled" : ""}>Confirm Wake (WoL)</button>
          <button type="button" class="hw-btn hw-btn-sm" data-cap-act="confirm-wake" data-node="${esc(node)}" data-reason="${esc(reason)}" data-lease="60" ${halted ? "disabled" : ""}>Wake + 60m Lease</button>
        </div>
      </div>`);
    }
    const cliRun = parseMaybe(meta.cli_run, null);
    const cliRunId = (cliRun && (cliRun.id || cliRun.run_id)) || meta.run_id || "";
    if (cliRunId) {
      const rStatus = String((cliRun && cliRun.status) || meta.status || "queued");
      const rAgent = String((cliRun && cliRun.agent_id) || meta.agent_id || "cli-agent");
      parts.push(`<div class="mc-card mc-cli-card">
        <div class="mc-card-head"><span class="mc-card-title">CLI Agent Run · ${esc(rAgent)}</span><span class="mc-badge is-cyan mono">${esc(rStatus.toUpperCase())}</span></div>
        <div class="mc-kv"><span class="mc-k mono">Run ID</span><span class="mono">${esc(cliRunId)}</span></div>
        <div class="mc-card-actions"><button type="button" class="speak-btn mono" data-cap-act="open-cli-run" data-id="${esc(cliRunId)}">Inspect in Mission Runner</button></div>
      </div>`);
    }
    const trace = parseMaybe(meta.tool_trace, []);
    const traceLen = Array.isArray(trace) ? trace.length : 0;
    const discParts = [];
    if (meta.preflight) discParts.push(preflightStripHtml(meta.preflight));
    if (traceLen) discParts.push(toolTraceHtml(trace, true));
    if (meta.case_id) {
      const cid = esc(meta.case_id);
      discParts.push(`<div class="mc-card-actions">
        <button type="button" class="speak-btn mono" data-cap-act="dossier" data-id="${cid}">Open Living Dossier</button>
        <button type="button" class="speak-btn mono" data-cap-act="stage" data-id="${cid}" data-idx="${idx}">Stage to Approval Queue</button>
        <button type="button" class="speak-btn mono" data-cap-act="distill" data-id="${cid}">Distill Rule</button>
      </div>`);
    }
    if (discParts.length) {
      const sumBits = [];
      if (traceLen) sumBits.push(`${traceLen} step${traceLen === 1 ? "" : "s"}`);
      if (meta.case_id) sumBits.push("Actions");
      else if (meta.preflight && !traceLen) sumBits.push("Checks");
      const sumLabel = sumBits.join(" · ") || "Details";
      parts.push(`<details class="mc-turn-disclosure" data-cap-disclosure="1">
        <summary class="mc-turn-disc-sum mono"><span class="mc-turn-disc-dot" aria-hidden="true"></span><span>${esc(sumLabel)}</span><span class="mc-turn-disc-chev" aria-hidden="true"></span></summary>
        <div class="mc-turn-disc-body">${discParts.join("")}</div>
      </details>`);
    }
    return parts.length ? `<div class="mc-meta-cards">${parts.join("")}</div>` : "";
  }

  function syncFromMessages() {
    const msgs = Array.isArray(state.chatMessages) ? state.chatMessages : [];
    for (let i = msgs.length - 1; i >= 0; i--) {
      if (msgs[i].role === "operator") continue;
      const meta = metaOf(msgs[i]);
      if (meta) {
        const b = parseMaybe(meta.budget, null);
        if (b) cap.lastBudget = b;
        if (safeId(meta.case_id)) cap.activeCaseId = safeId(meta.case_id);
      }
      break;
    }
    renderBudget();
  }

  /* ---------------- Binding ---------------- */
  function bind() {
    renderRow();
    renderBudget();
    const inp = $("chat-input");
    if (inp) {
      inp.addEventListener("keydown", onKeydown, true);
      inp.addEventListener("input", () => { updatePopFromInput(); updateUrlBanner(); });
      inp.addEventListener("blur", () => setTimeout(closePop, 160));
      inp.addEventListener("paste", () => setTimeout(updateUrlBanner, 0));
    }
    const row = $("chat-cap-row");
    if (row) row.addEventListener("click", (e) => {
      const mb = e.target.closest("[data-cap-mode]");
      if (mb) {
        cap.mode = mb.getAttribute("data-cap-mode");
        try { localStorage.setItem("cavalier_chat_mode", cap.mode); } catch { cap.storageOff = true; }
        renderRow();
        return;
      }
      const un = e.target.closest("[data-cap-unchip]");
      if (un) { cap.chips = cap.chips.filter((c) => c !== un.getAttribute("data-cap-unchip")); renderRow(); return; }
      if (e.target.closest("[data-cap-addctx]")) {
        cap.pop = { open: true, kind: "ctx", items: CONTEXTS.filter((c) => !cap.chips.includes(c.id)), idx: 0, start: (inp && inp.selectionStart) || 0 };
        if (inp) inp.focus();
        renderPop();
        return;
      }
      if (e.target.closest("[data-cap-open-auto]")) openAutomations("");
    });
    const pop = $("chat-slash-pop");
    if (pop) pop.addEventListener("mousedown", (e) => {
      const b = e.target.closest("[data-cap-pick]");
      if (!b) return;
      e.preventDefault();
      if (cap.pop.kind === "ctx" && inp && !/(^|\s)@[a-z]*$/.test(inp.value.slice(0, inp.selectionStart ?? 0))) {
        const it = cap.pop.items[Number(b.getAttribute("data-cap-pick"))];
        if (it) addChip(it.id);
        closePop();
        return;
      }
      pick(Number(b.getAttribute("data-cap-pick")));
    });
    const ban = $("chat-url-banner");
    if (ban) ban.addEventListener("click", (e) => {
      const go = e.target.closest("[data-cap-investigate]");
      if (go) { runInvestigate(go.getAttribute("data-cap-investigate"), go); return; }
      const dis = e.target.closest("[data-cap-url-dismiss]");
      if (dis) { cap.urlDismissed = dis.getAttribute("data-cap-url-dismiss"); updateUrlBanner(); }
    });
    const dockBtn = $("btn-dock-dossier");
    if (dockBtn) dockBtn.addEventListener("click", () => { if (cap.dockOpen) setDock(false); else openDock(null, cap.activeCaseId); });
    const dock = $("dossier-dock");
    if (dock) dock.addEventListener("click", (e) => {
      if (e.target.closest("[data-cap-dock-close]")) { setDock(false); return; }
      const a = e.target.closest("[data-cap-dock-act]");
      if (a) dockAction(a.getAttribute("data-cap-dock-act"), a.getAttribute("data-id"), a);
    });
    const log = $("chat-log");
    if (log) log.addEventListener("click", async (e) => {
      const opt = e.target.closest("[data-cap-option]");
      if (opt) {
        const [mi, oi] = String(opt.getAttribute("data-cap-option")).split(":").map(Number);
        const meta = metaOf(state.chatMessages[mi]);
        const ch = meta && parseMaybe(meta.challenge, null);
        const o = ch && Array.isArray(ch.options) ? ch.options[oi] : null;
        const text = o ? (typeof o === "string" ? o : (o.prompt || o.label || o.text || "")) : "";
        if (text && inp) {
          inp.value = text;
          inp.dispatchEvent(new Event("input", { bubbles: true }));
          const form = $("chat-form");
          if (form && form.requestSubmit) form.requestSubmit();
        }
        return;
      }
      const act = e.target.closest("[data-cap-act]");
      if (!act) return;
      const kind = act.getAttribute("data-cap-act");
      const id = act.getAttribute("data-id");
      if (kind === "dossier") { openDock(null, id); return; }
      if (kind === "open-cli-run") {
        try { window.dispatchEvent(new CustomEvent("cavalier:open-cli-run", { detail: { runId: id || "" } })); } catch {}
        return;
      }
      if (kind === "confirm-wake") {
        const node = act.getAttribute("data-node") || "";
        const reason = act.getAttribute("data-reason") || "Interactive session";
        const leaseMins = Number(act.getAttribute("data-lease") || 0);
        if (!node) return;
        act.disabled = true;
        const body = { node, reason, wait: false };
        if (leaseMins >= 5) body.lease_mins = leaseMins;
        const resp = await fetch("/api/fleet/power/wake", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(body),
        }).catch(() => null);
        act.disabled = false;
        if (resp && resp.ok) {
          toast(`Wake-on-LAN sent to ${node}.`);
          try { window.dispatchEvent(new CustomEvent("cavalier:power-updated", { detail: { node } })); } catch {}
        } else if (resp && resp.status === 423) {
          toast("HALT active (423): Wake-on-LAN blocked.", true);
        } else if (resp && resp.status === 403) {
          toast("Operator PIN session required (403) for Wake-on-LAN.", true);
        } else {
          toast("Wake-on-LAN request failed.", true);
        }
        return;
      }
      if (kind === "stage") {
        act.disabled = true;
        const meta = metaOf(state.chatMessages[Number(act.getAttribute("data-idx"))]);
        const r = await stageCase(id, meta && meta.draft_text ? String(meta.draft_text) : undefined);
        act.disabled = false;
        if (r.ok) { toast("Staged to the approval queue. Nothing was posted."); openDock(r.case, id); }
        else toast(r.error, true);
        return;
      }
      if (kind === "distill") {
        act.disabled = true;
        const r = await distillRule(id);
        act.disabled = false;
        if (r.ok) toast("Rule proposed. Run a replay backtest in Automations before activating.");
        else toast(r.error, true);
      }
    });
  }

  return { bind, turnPayload, renderMetaHtml, syncFromMessages, openDock };
}
