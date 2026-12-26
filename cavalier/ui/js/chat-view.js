/* Cavalier MFD: Chat view (v37 Pass 20, ES module split part 4)
 *
 * Page 4 Direct Operator Chat: thread rendering, live thinking balloon, message actions (Copy,
 * Send to Studio, Apply diff), Jump-to-latest, wait queue, composer + quick-ask chips, chat
 * context banner and the shared Ask Cavalier context builder, extracted verbatim from app.js.
 * The live balloon only animates while /api/chat/live reports busy; nothing is invented.
 */
import { renderChatMarkdown, bindCodeCopy, bindBubbleCopy, chatPlainText } from "/js/chat-markdown.js?v=105";
import { createChatCapabilities } from "/js/chat-capabilities.js?v=105";

export function createChatView(ctx) {
  const {
    state, esc, $, api, showToast, switchPage, copyText, emptyState, telemetryStore,
    flashPresenceStep, applyPresence, dockWide, setStudioDocked, dockSelectThread,
    prefersReducedMotion,
  } = ctx;
  /* Late-bound: declared after this factory runs in app.js, so resolved through ctx.late() at call time. */
  const openApplyDiff = (...a) => ctx.late().openApplyDiff(...a);
  const fleetAskContext = (...a) => ctx.late().fleetAskContext(...a);
  const fleetDisplayName = (...a) => ctx.late().fleetDisplayName(...a);
  const fleetCardLabel = (...a) => ctx.late().fleetCardLabel(...a);
  const fleetNum = (...a) => ctx.late().fleetNum(...a);
  const fleetNpu = (...a) => ctx.late().fleetNpu(...a);
  const memNode = (...a) => ctx.late().memNode(...a);

  /* ============================================================
   * PAGE 4: DIRECT OPERATOR CHAT
   * ============================================================ */
  state.chatBusy = false;
  state.chatWaitQueue = [];
  const caps = createChatCapabilities({ state, $, esc, showToast });
  state.chatLiveThink = null;
  state.chatThinkStartMs = 0;
  let chatThinkTimer = null;

  /* v31 REQ-20: renderChatMarkdown now lives in /js/chat-markdown.js (code frames + Copy). */

  function renderThinkingBalloonHtml(th, durationMs, idx = -1) {
    if (!th || typeof th !== "object") return "";
    const steps = Array.isArray(th.steps) ? th.steps.filter(Boolean) : [];
    const interim = Array.isArray(th.interim) ? th.interim.filter(Boolean) : [];
    if (!steps.length && !interim.length && !th.title) return "";
    const secs = ((th.duration_ms || durationMs || 0) / 1000).toFixed(1);
    const labelParts = [];
    if (th.title) labelParts.push(th.title);
    else labelParts.push("Thought");
    if (steps.length) labelParts.push(`${steps.length} ${steps.length === 1 ? "step" : "steps"}`);
    if (Number(secs) > 0) labelParts.push(`${secs}s`);
    const stepsHtml = steps.map((s) =>
      `<div class="chat-think-step"><span class="led-dot is-pass" style="margin-top:4px;flex:none"></span><span>${esc(s)}</span></div>`
    ).join("");
    const interimHtml = interim.map((n) =>
      `<div class="chat-think-interim">${esc(n)}</div>`
    ).join("");
    return `<details class="chat-think-balloon" data-balloon-idx="${idx}"><summary class="mono"><span class="led-dot is-brass"></span><span>${esc(labelParts.join(" · "))}</span><span class="chat-think-chevron" aria-hidden="true"></span></summary><div class="chat-think-body">${stepsHtml}${interimHtml}</div></details>`;
  }

  const CHAT_STARTERS = [
    {
      id: "fleet",
      label: "Check GPU fleet",
      prompt: "Check the Diffuser fleet: list each worker, its status, VRAM free and anything draining or offline.",
    },
    {
      id: "services",
      label: "Check n8n and services",
      prompt: "Check n8n health and the NUC services Cavalier depends on (Nod, Diffuser, Thaladex, Streamline, X Bridge, LAYA 140T). Report only what is down or degraded.",
    },
    {
      id: "threads",
      label: "Review banked threads",
      prompt: "Review my banked Studio threads: what is ready to approve, what needs a 16:9 image, and what fails preflight.",
    },
    {
      id: "inbox",
      label: "Triage Inbox mentions",
      prompt: "Triage the Social Inbox @mentions: rank by signal, flag anything that needs my reply today, and draft nothing until I pick.",
    },
  ];

  function nodOffline() {
    const st = state.status;
    return Boolean(st && st.nod && st.nod.online === false);
  }

  function renderChatStartersHtml() {
    const off = nodOffline();
    return CHAT_STARTERS.map((c) => {
      const attrs = off ? `disabled title="Nod offline"` : `title="${esc(c.prompt)} (Shift+click to edit first)"`;
      return `<button type="button" class="starter-chip" data-starter="${esc(c.id)}" ${attrs}><span class="starter-dot" aria-hidden="true"></span><span>${esc(c.label)}</span></button>`;
    }).join("");
  }

  function syncChatStarters() {
    const row = $("chat-starters-row");
    if (row) {
      const msgs = state.chatMessages || [];
      let show = false;
      if (msgs.length && !state.chatBusy) {
        const last = msgs[msgs.length - 1];
        const t = Date.parse((last && last.created_at) || "");
        show = !Number.isNaN(t) && Date.now() - t > 30 * 60 * 1000;
      }
      row.classList.toggle("hidden", !show);
      if (show) row.innerHTML = renderChatStartersHtml();
      else row.innerHTML = "";
    }
    const hero = document.querySelector("#chat-log .chat-starters");
    if (hero) hero.innerHTML = renderChatStartersHtml();
  }

  function submitChatPrompt(fullMsg, displayMsg) {
    if (state.chatBusy) {
      state.chatWaitQueue.push({ full: fullMsg, display: displayMsg });
      renderChatWaitRow();
      return;
    }
    executeChatTurn(fullMsg, displayMsg);
  }

  function fmtClock(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    const m = Math.floor(total / 60);
    return `${m}:${String(total % 60).padStart(2, "0")}`;
  }

  function chatNearBottom(el) {
    return el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  }

  /* Live balloon body. Dots animate ONLY while /api/chat/live reports busy: true. */
  function liveThinkInnerHtml() {
    const live = state.chatLiveThink;
    const timer = `<span class="chat-think-timer mono">${fmtClock(Date.now() - (state.chatThinkStartMs || Date.now()))}</span>`;
    if (!live) {
      return `<div class="chat-think-live-head mono"><span class="led-dot"></span><strong>Sending to Nod</strong>${timer}</div>`;
    }
    if (live.online === false) {
      return `<div class="chat-think-live-head mono"><span class="led-dot"></span><strong>Waiting on reply</strong>${timer}</div><div class="chat-think-offline mono">Nod live feed unavailable</div>`;
    }
    const busy = Boolean(live.busy);
    const task = live.active_task || null;
    const title = task && task.title ? task.title : busy ? "Thinking" : "Waiting on reply";
    const steps = task && Array.isArray(task.steps) ? task.steps.filter(Boolean) : [];
    const stepIdx = task && Number.isFinite(Number(task.step_index)) ? Number(task.step_index) : 0;
    const isTool = live.doing === "tool";
    const pills = steps.map((stp, i) => {
      const cls = i < stepIdx ? "is-done" : i === stepIdx ? "is-active" : "is-pending";
      const check = i < stepIdx ? `<span class="tool-pill-check" aria-hidden="true"></span>` : "";
      const tag = i === stepIdx && isTool ? `<span class="tool-pill-tag">Tool</span>` : "";
      return `<span class="tool-pill ${cls}" title="${esc(stp)}">${check}${tag}<span class="tool-pill-text">${esc(stp)}</span></span>`;
    }).join("");
    const nowLine = task && task.now ? task.now : "";
    const indicator = busy
      ? `<span class="think-dots" aria-hidden="true"><i></i><i></i><i></i></span>`
      : `<span class="led-dot"></span>`;
    return `<div class="chat-think-live-head mono">${indicator}<strong>${esc(title)}</strong>${timer}</div>`
      + (pills ? `<div class="tool-pill-row">${pills}</div>` : "")
      + (nowLine ? `<div class="chat-think-interim">${esc(nowLine)}</div>` : "");
  }

  /* Updates ONLY the #chat-live-think node; history is never re-rendered by the poll. */
  function renderLiveThinkNode(stickOverride) {
    const log = $("chat-log");
    if (!log) return;
    let node = $("chat-live-think");
    if (!state.chatBusy) {
      if (node) node.remove();
      return;
    }
    const stick = stickOverride !== undefined ? stickOverride : chatNearBottom(log);
    if (!node) {
      node = document.createElement("div");
      node.id = "chat-live-think";
      node.className = "chat-turn is-cavalier";
      node.innerHTML = `<div class="chat-think-live"></div>`;
      log.appendChild(node);
    }
    node.firstElementChild.innerHTML = liveThinkInnerHtml();
    if (stick) log.scrollTop = log.scrollHeight;
    updateChatScrollJump();
  }

  function renderChatWaitRow() {
    const row = $("chat-wait-row");
    const latestBtn = $("btn-chat-latest");
    if (!row) return;
    const q = state.chatWaitQueue || [];
    if (!q.length) {
      row.classList.add("hidden");
      row.innerHTML = "";
      return;
    }
    row.classList.remove("hidden");
    if (latestBtn) setChatJumpShown(latestBtn, false);
    row.innerHTML = q.map((item, idx) =>
      `<div class="chat-wait-chip mono"><span class="led-dot is-brass"></span><span>Queued: ${esc(item.display.slice(0, 56))}${item.display.length > 56 ? "..." : ""}</span><button type="button" data-wait-drop="${idx}" title="Dismiss" aria-label="Dismiss queued message"><span class="x-mark" aria-hidden="true"></span></button></div>`
    ).join("");
    row.querySelectorAll("[data-wait-drop]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = Number(btn.getAttribute("data-wait-drop"));
        state.chatWaitQueue.splice(i, 1);
        renderChatWaitRow();
      });
    });
  }

  /* v36: frosted "Jump to latest" pill. Shown once the operator is > CHAT_JUMP_PX above the
   * bottom of the thread; it fades in and out (is-shown) instead of snapping via .hidden. */
  const CHAT_JUMP_PX = 160;
  function setChatJumpShown(btn, on) {
    btn.classList.remove("hidden");
    if (btn.classList.contains("is-shown") === on) return;
    btn.classList.toggle("is-shown", on);
    btn.setAttribute("aria-hidden", String(!on));
    btn.tabIndex = on ? 0 : -1;
    if (!on && document.activeElement === btn) { const ta = $("chat-input"); if (ta) ta.focus({ preventScroll: true }); }
  }
  function updateChatScrollJump() {
    const el = $("chat-log");
    const btn = $("btn-chat-latest");
    if (!el || !btn) return;
    if (state.chatWaitQueue && state.chatWaitQueue.length) {
      setChatJumpShown(btn, false);
      return;
    }
    /* v42: never on an empty or short thread (the empty hero + quick-ask chips own that space),
     * only once the log genuinely overflows AND the operator has scrolled up. */
    const empty = !(state.chatMessages && state.chatMessages.length) || Boolean(el.querySelector(".chat-empty-hero"));
    if (empty || el.scrollHeight <= el.clientHeight + 80) {
      setChatJumpShown(btn, false);
      return;
    }
    const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
    setChatJumpShown(btn, dist > CHAT_JUMP_PX);
  }
  function chatTimeHtml(m) {
    const t = Date.parse((m && m.created_at) || "");
    if (Number.isNaN(t)) return "";
    const d = new Date(t);
    const p2 = (n) => String(n).padStart(2, "0");
    const full = `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`;
    return `<time class="chat-msg-time mono" datetime="${esc(new Date(t).toISOString())}" title="${esc(full)}">${p2(d.getHours())}:${p2(d.getMinutes())}</time>`;
  }

  function renderChatMessages(opts = {}) {
    const el = $("chat-log");
    if (!el) return;
    const stick = Boolean(opts.forceScroll) || chatNearBottom(el);
    const openIdx = new Set();
    el.querySelectorAll("details.chat-think-balloon[open]").forEach((d) => openIdx.add(d.getAttribute("data-balloon-idx")));

    if (!state.chatMessages.length && !state.chatBusy) {
      el.innerHTML = `<div class="chat-empty-hero"><div class="hero-crest-halo hero-crest-md"><img src="/cavalier-hero.jpg" alt="Cavalier" class="hero-crest-img" width="84" height="84"></div><div class="serif" style="font-size:21px;color:var(--ink)">Direct channel open.</div><div style="font-size:13px;max-width:360px">Ask Cavalier to rewrite a thread, check Diffuser or Thaladex, or run a Studio task.</div><div class="chat-starters" aria-label="Quick asks">${renderChatStartersHtml()}</div></div>`;
      renderChatWaitRow();
      syncChatStarters();
      updateChatScrollJump();
      return;
    }
    const itemsHtml = state.chatMessages.map((m, idx) => {
      const isOp = m.role === "operator";
      const cls = isOp ? "is-operator" : "is-cavalier";
      const thinkHtml = (!isOp && m.thinking) ? renderThinkingBalloonHtml(m.thinking, m.latency_ms, idx) : "";
      const metaParts = [];
      if (!isOp) {
        if (m.model) metaParts.push(m.model);
        else if (m.backend) metaParts.push(m.backend);
        if (m.latency_ms != null && m.latency_ms > 0) metaParts.push(`${(m.latency_ms / 1000).toFixed(1)}s`);
      }
      const actionsHtml = m.role === "cavalier"
        ? `<span class="chat-msg-actions"><button type="button" class="speak-btn mono" data-copy-idx="${idx}">Copy</button><button type="button" class="speak-btn mono" data-studio-idx="${idx}" title="Save as a Studio draft. Nothing is posted.">To Studio</button><button type="button" class="speak-btn mono dock-apply-btn" data-apply-idx="${idx}" title="Preview a word diff against the docked Studio draft. Nothing is saved or posted.">Apply to draft</button></span>`
        : "";
      const timeHtml = chatTimeHtml(m);
      const footHtml = (!isOp && (metaParts.length || actionsHtml || timeHtml))
        ? `<div class="chat-msg-foot mono">${timeHtml}<span class="chat-msg-meta">${esc(metaParts.join(" · "))}</span>${actionsHtml}</div>`
        : "";
      // v36: quiet corner Copy pill on every Cavalier bubble (plain text, flashes green Copied).
      const bubbleCopy = !isOp && m.content
        ? `<button type="button" class="chat-bubble-copy mono" data-bubble-copy="${idx}" aria-label="Copy reply as plain text" title="Copy reply"><span class="cbc-glyph" aria-hidden="true"></span><span class="cbc-label">Copy</span></button>`
        : "";
      return `<div class="chat-turn ${cls}">${thinkHtml}<div class="chat-msg ${cls}">${bubbleCopy}${isOp ? timeHtml : ""}<div class="chat-msg-body">${renderChatMarkdown(m.content)}</div>${isOp ? "" : caps.renderMetaHtml(m, idx)}</div>${footHtml}</div>`;
    }).join("");

    el.innerHTML = itemsHtml;
    if (openIdx.size) {
      el.querySelectorAll("details.chat-think-balloon").forEach((d) => {
        if (openIdx.has(d.getAttribute("data-balloon-idx"))) d.open = true;
      });
    }
    if (state.chatBusy) renderLiveThinkNode(false);
    if (stick) el.scrollTop = el.scrollHeight;
    renderChatWaitRow();
    syncChatStarters();
    updateChatScrollJump();
  }

  function plainDraftText(md) {
    let t = String(md || "").replace(/\r\n/g, "\n");
    t = t.replace(/\*\*([^*\n]+)\*\*/g, "$1").replace(/__([^_\n]+)__/g, "$1");
    t = t.replace(/(^|[\s(])\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?=[\s.,!?;:)]|$)/gm, "$1$2");
    t = t.replace(/(^|[\s(])_([^\s_][^_\n]*?[^\s_]|[^\s_])_(?=[\s.,!?;:)]|$)/gm, "$1$2");
    return t.trim();
  }

  async function sendReplyToStudio(msg, btn) {
    const text = plainDraftText(msg && msg.content);
    if (!text) return;
    const firstLine = (text.split("\n").find((l) => l.trim()) || "").trim().slice(0, 80);
    btn.disabled = true;
    let res = { ok: false, data: {} };
    try {
      res = await api("/api/social/new", {
        method: "POST",
        body: {
          kind: "studio",
          niche_tag: state.chatContext ? state.chatContext.label : "From Chat",
          source_text: firstLine,
          user_reply: text,
        },
      });
    } catch {}
    btn.disabled = false;
    const { ok, data } = res;
    if (ok && data && data.item) {
      const item = data.item;
      btn.textContent = "Saved";
      setTimeout(() => { btn.textContent = "To Studio"; }, 1600);
      showToast("Saved to Studio as a draft. Nothing posted.", false, {
        label: "Open",
        run: () => {
          state.socialTab = "studio";
          state.socialSelectedId = item.id;
          state.studioSelectedThread = item.niche_tag || null;
          switchPage("social");
        },
      });
    } else {
      showToast((data && data.message) || "Could not save to Studio", true);
    }
  }

  function bindChatLogActions() {
    const log = $("chat-log");
    if (!log) return;
    log.addEventListener("click", async (e) => {
      const copyBtn = e.target.closest("[data-copy-idx]");
      if (copyBtn) {
        const msg = state.chatMessages[Number(copyBtn.getAttribute("data-copy-idx"))];
        if (!msg) return;
        const ok = await copyText(msg.content);
        copyBtn.textContent = ok ? "Copied" : "Copy failed";
        setTimeout(() => { copyBtn.textContent = "Copy"; }, 1200);
        return;
      }
      const studioBtn = e.target.closest("[data-studio-idx]");
      if (studioBtn) {
        const msg = state.chatMessages[Number(studioBtn.getAttribute("data-studio-idx"))];
        if (msg) sendReplyToStudio(msg, studioBtn);
        return;
      }
      const applyBtn = e.target.closest("[data-apply-idx]");
      if (applyBtn) {
        const msg = state.chatMessages[Number(applyBtn.getAttribute("data-apply-idx"))];
        if (msg) openApplyDiff(msg);
      }
    });
  }


  function renderChatTelemetry() {
    const st = state.status;
    const pane = $("chat-telemetry-pane");
    if (!st) {
      pane.innerHTML = emptyState("Waiting for the first status probe.");
      return;
    }
    const nod = st.nod || {};
    const gw = st.gateway || {};
    const nodOk = Boolean(nod.online);
    const gwOk = Boolean(gw.online);
    const activeModel = st.nod_model || st.active_cartridge || "model unknown";
    const cavalier = (state.chatMessages || []).slice().reverse().find((m) => m && m.role !== "operator");
    const replyBits = [];
    if (cavalier) {
      if (cavalier.model) replyBits.push(String(cavalier.model));
      else if (cavalier.backend) replyBits.push(String(cavalier.backend));
      if (cavalier.latency_ms != null && cavalier.latency_ms > 0) replyBits.push(`${(Number(cavalier.latency_ms) / 1000).toFixed(1)}s`);
    }
    const replyCell = !cavalier ? "No reply yet" : (replyBits.length ? esc(replyBits.join(" · ")) : "Clock on the turn");
    const routePill = $("chat-route-meta");
    if (routePill) {
      routePill.textContent = state.chatBusy
        ? `${activeModel} · Thinking...`
        : nodOk
          ? `${activeModel} · Ready`
          : `Nod offline · ${st.active_cartridge || "model unknown"}`;
      routePill.className = `pill ${state.chatBusy ? "pill-brass" : nodOk ? "pill-sage" : "pill-amber"} mono`;
    }

    pane.innerHTML = `
      <div class="sub-panel">
        <div class="sub-panel-head mono"><span>ACTIVE ROUTING PATH</span></div>
        <table class="kv-table mono">
          <tr><td>PRIMARY</td><td><span class="pill ${nodOk ? "pill-sage" : "pill-offline"}">${nodOk ? "NOD ONLINE" : "NOD OFFLINE"}</span> ${nod.latency_ms != null ? nod.latency_ms + "ms" : ""}</td></tr>
          <tr><td>MODEL</td><td>${esc(activeModel)}</td></tr>
          <tr><td>LAST REPLY</td><td>${replyCell}</td></tr>
          <tr><td>BACKUP</td><td><span class="pill ${gwOk ? "pill-sage" : "pill-crimson"}">${gwOk ? "DIFFUSER READY" : "OFFLINE"}</span></td></tr>
          <tr><td>PUBLISH GATE</td><td><span class="pill pill-sage">APPROVAL ENFORCED</span></td></tr>
        </table>
      </div>
      <div class="sub-panel">
        <div class="sub-panel-head mono"><span>BRAND CONTEXT INJECTION</span></div>
        <div class="sub-panel-body" style="font-size:12.5px;color:var(--parchment)">
          Cavalier reads live rules from Thaladex layer <span class="mono" style="color:var(--brass)">cavalier</span>: zero em/en dashes, Diffuser naming, single 16:9 X media rule, bug-only art policy, and zero secret leaks.
        </div>
      </div>
    `;
  }

  async function loadChat() {
    const { ok, data } = await api("/api/chat");
    if (!ok) return;
    if (!state.chatBusy) {
      state.chatMessages = data.messages || [];
      caps.syncFromMessages();
      renderChatMessages({ forceScroll: true });
    }
    renderChatTelemetry();
  }

  let chatClockTimer = null;
  function startLiveThinkPoll() {
    stopLiveThinkPoll();
    state.chatThinkStartMs = Date.now();
    state.chatLiveThink = null;
    state.lastLiveStepCount = 0;
    state.chatJobPollAt = 0;
    const tick = async () => {
      if (!state.chatBusy) return;
      // The async job loop already polls /api/chat/live; reuse its frames instead of a duplicate fetch.
      if (Date.now() - state.chatJobPollAt < 2500) return;
      try {
        const { ok, data } = await api(`/api/chat/live?since_ms=${state.chatThinkStartMs || 0}`);
        if (ok && data) state.chatLiveThink = data;
      } catch {}
      if (!state.chatBusy) return;
      telemetryStore.publish("chatLive", state.chatLiveThink);
    };
    tick();
    chatThinkTimer = setInterval(tick, 1200);
    chatClockTimer = setInterval(() => {
      const t = document.querySelector("#chat-live-think .chat-think-timer");
      if (t) t.textContent = fmtClock(Date.now() - (state.chatThinkStartMs || Date.now()));
    }, 250);
  }

  /* Hook already called by the async job loop in executeChatTurn after each
   * /api/chat/live?job_id=... frame. It only forwards the frame into F0. */
  function updateLiveThinkingBalloon() {
    state.chatJobPollAt = Date.now();
    telemetryStore.publish("chatLive", state.chatLiveThink);
  }

  function onChatLiveFrame(lt) {
    if (!state.chatBusy) return;
    const n = lt && lt.active_task && Array.isArray(lt.active_task.steps) ? lt.active_task.steps.length : 0;
    if (n > state.lastLiveStepCount) flashPresenceStep();
    state.lastLiveStepCount = n;
    applyPresence();
    renderLiveThinkNode();
  }

  function stopLiveThinkPoll() {
    if (chatThinkTimer) {
      clearInterval(chatThinkTimer);
      chatThinkTimer = null;
    }
    if (chatClockTimer) {
      clearInterval(chatClockTimer);
      chatClockTimer = null;
    }
    state.chatLiveThink = null;
  }

  function syncStopButton() {
    const stopBtn = $("btn-chat-stop");
    if (!stopBtn) return;
    const busy = Boolean(state.chatBusy);
    stopBtn.hidden = !busy;
    stopBtn.classList.toggle("is-streaming", busy);
  }

  async function executeChatTurn(fullMsg, displayMsg) {
    const btn = $("btn-chat-send");
    state.chatBusy = true;
    syncStopButton();
    if (btn) btn.textContent = "Queue";
    renderChatTelemetry();

    state.chatMessages.push({
      role: "operator",
      content: displayMsg,
      created_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
    });
    startLiveThinkPoll();
    renderChatMessages({ forceScroll: true });
    applyPresence();

    try {
      const { ok, data } = await api("/api/chat", {
        method: "POST",
        body: { message: fullMsg, display_message: displayMsg, async: true, ...caps.turnPayload(fullMsg) },
      });
      if (ok && data && data.pending && data.job_id) {
        const jobId = data.job_id;
        let finalReply = null;
        let jobErr = "";
        const deadline = Date.now() + 195000;
        while (Date.now() < deadline && state.chatBusy && state.authenticated) {
          await new Promise((r) => setTimeout(r, 1100));
          const poll = await api(`/api/chat/live?since_ms=${state.chatThinkStartMs || 0}&job_id=${encodeURIComponent(jobId)}`);
          if (poll.ok && poll.data) {
            state.chatLiveThink = poll.data;
            if (typeof updateLiveThinkingBalloon === "function") updateLiveThinkingBalloon();
            if (poll.data.job_status === "done" && poll.data.reply) {
              finalReply = poll.data.reply;
              break;
            }
            if (poll.data.job_status === "error") {
              jobErr = poll.data.error || "Chat turn failed";
              break;
            }
          }
        }
        stopLiveThinkPoll();
        state.chatBusy = false;
        if (finalReply) {
          state.chatMessages.push(finalReply);
        } else if (jobErr) {
          showToast(jobErr, true);
        } else {
          // Reload chat history in case reply finished right at boundary
          await loadChat();
        }
      } else {
        stopLiveThinkPoll();
        state.chatBusy = false;
        if (ok && data && data.reply) {
          state.chatMessages.push(data.reply);
        } else {
          showToast((data && data.message) || "Chat send failed", true);
        }
      }
    } catch (err) {
      if (!(err && err.message === "Locked")) showToast("Chat send failed", true);
    } finally {
      stopLiveThinkPoll();
      state.chatBusy = false;
      syncStopButton();
      if (btn) btn.textContent = "Send";
      caps.syncFromMessages();
      renderChatMessages();
      renderChatTelemetry();
      applyPresence();
    }

    // Drain next queued follow-up automatically (wait-queue rule)
    if (state.chatWaitQueue.length && state.authenticated) {
      const next = state.chatWaitQueue.shift();
      renderChatWaitRow();
      await executeChatTurn(next.full, next.display);
    }
  }

  async function sendChat(evt) {
    if (evt) evt.preventDefault();
    const input = $("chat-input");
    const msg = input.value.trim();
    if (!msg) return;

    input.value = "";
    input.style.height = "auto";
    const fullMsg = state.chatContext ? (state.chatContext.promptPrefix + msg) : msg;

    if (state.chatBusy) {
      state.chatWaitQueue.push({ full: fullMsg, display: msg });
      renderChatWaitRow();
      input.focus();
      return;
    }
    await executeChatTurn(fullMsg, msg);
    input.focus();
  }

  /* v33 REQ-22: Chat reasoning bar. Lit only by the real chatBusy flag; the settled
   * fill advances with each real Nod step reported by /api/chat/live (never on a timer). */
  let reasonWasOn = false;
  let reasonDoneTimer = null;
  function syncReasoningBar() {
    const bar = $("chat-reason-bar");
    if (!bar) return;
    const on = Boolean(state.chatBusy);
    const fill = $("crb-fill");
    if (on) {
      clearTimeout(reasonDoneTimer);
      bar.classList.remove("is-done");
      bar.classList.add("is-on");
      const n = Number(state.lastLiveStepCount || 0);
      if (fill) fill.style.setProperty("--crb", String(0.08 + 0.84 * (1 - Math.exp(-n / 4))));
    } else if (reasonWasOn) {
      bar.classList.add("is-done");
      if (fill) fill.style.setProperty("--crb", "1");
      clearTimeout(reasonDoneTimer);
      reasonDoneTimer = setTimeout(() => {
        bar.classList.remove("is-on", "is-done");
        if (fill) fill.style.setProperty("--crb", "0");
      }, 700);
    }
    reasonWasOn = on;
  }

  function updateChatContextBanner() {
    const el = $("chat-context-banner");
    const lbl = $("chat-ctx-label");
    if (!el || !lbl) return;
    if (!state.chatContext) {
      el.classList.add("hidden");
      return;
    }
    lbl.textContent = `Working with Cavalier on: ${state.chatContext.label}`;
    const back = $("btn-chat-back-social");
    if (back) {
      const bay = state.chatContext.returnPage && state.chatContext.returnPage !== "social"
        ? ctx.late().ALL_BAYS.find((b) => b.page === state.chatContext.returnPage)
        : null;
      back.textContent = bay ? `Back to ${bay.label}` : "View in Social";
    }
    el.classList.remove("hidden");
  }

  function openChatWithContext(ctx) {
    state.chatContext = ctx;
    updateChatContextBanner();
    switchPage("chat");
    const inp = $("chat-input");
    if (inp) {
      inp.placeholder = ctx.placeholder || `Ask Cavalier to rewrite, reorder, shift tone, or generate a slide for ${ctx.label}...`;
      inp.focus();
    }
    // A1: arriving from Studio on a wide screen offers the side-by-side dock.
    if (ctx.kind === "studio_thread" && !state.studioDocked && dockWide()) {
      const dockBtn = $("btn-chat-dock");
      if (dockBtn) dockBtn.classList.add("is-offer");
      showToast(`Loaded "${ctx.label}" into Cavalier Chat.`, false, {
        label: "Dock Studio",
        run: () => setStudioDocked(true, { threadKey: ctx.thread_key }),
      });
      return;
    }
    if (ctx.kind === "studio_thread" && state.studioDocked) {
      dockSelectThread(ctx.thread_key);
    }
    showToast(`Loaded "${ctx.label}" into Cavalier Chat.`);
  }

  async function askCavalier(text) {
    switchPage("chat");
    if (!state.chatBusy) await loadChat();
    submitChatPrompt(text, text);
  }

  /* ---------- A7: contextual Ask Cavalier ---------- */
  function askBtnHtml(kind, key, label) {
    return `<button type="button" class="ask-btn mono" data-ask="${esc(kind)}" data-ask-key="${esc(key)}" title="Ask Cavalier about ${esc(label || "this")}"><span class="ask-glyph" aria-hidden="true"></span>Ask</button>`;
  }

  function clip(str, n) {
    const t = String(str ?? "").replace(/\s+/g, " ").trim();
    return t.length > n ? `${t.slice(0, n)}...` : t;
  }

  function nowStamp() {
    return new Date().toISOString().replace(/\.\d+Z$/, "Z");
  }

  function askContextFor(kind, key) {
    if (kind === "fleetnode" || kind === "fjob") return fleetAskContext(kind, key);
    const tail = "\n\nOperator asks: ";
    if (kind === "gpu") {
      const cut = key.lastIndexOf("|");
      const wid = key.slice(0, cut);
      const gi = Number(key.slice(cut + 1));
      const workers = (((state.systemData || {}).status || {}).diffuser || {}).workers || [];
      const w = workers.find((x) => String(x.worker_id) === wid);
      const g = w && Array.isArray(w.gpus) ? w.gpus[gi] : null;
      if (!w || !g) return null;
      const name = w.gpus.length > 1 ? `${fleetDisplayName(wid)} (${fleetCardLabel(wid, g, gi, w.gpus.length)})` : fleetDisplayName(wid);
      const used = fleetNum(g.used_gb);
      const total = fleetNum(g.total_gb);
      const util = fleetNum(g.util_pct);
      const vram = used !== null && total !== null ? `${used.toFixed(1)} of ${total.toFixed(1)} GB VRAM used` : "VRAM not reported";
      const comp = util !== null ? `${Math.round(util)}% compute` : "compute not reported";
      return {
        kind: "ask_gpu",
        label: name,
        returnPage: "system",
        placeholder: `Ask Cavalier about ${name}...`,
        promptPrefix: `[ASK ABOUT DIFFUSER GPU: ${name} (worker ${wid}). Live Fleet reading at ${nowStamp()}: status ${w.status || "unknown"}, ${vram}, ${comp}. Check live Diffuser data before answering.]${tail}`,
      };
    }
    if (kind === "npu") {
      const n = fleetNpu();
      return {
        kind: "ask_npu",
        label: "NUC Intel NPU",
        returnPage: "system",
        placeholder: "Ask Cavalier about the NUC Intel NPU...",
        promptPrefix: `[ASK ABOUT NUC INTEL NPU (Thaladex and Crew Memory embeddings). Live Fleet reading at ${nowStamp()}: ${n ? `embed service ${n.active ? "active" : "stopped"}, model ${n.model}, ${n.util_pct}% util, clock ${n.freq_mhz}/${n.max_freq_mhz} MHz, ${n.mem_mb} MB resident, power state ${n.power_state}` : "no NPU telemetry available"}. Read-only: do not restart the embed service.]${tail}`,
      };
    }
    if (kind === "laya") {
      const laya = ((state.systemData || {}).extras || {}).laya || {};
      return {
        kind: "ask_laya",
        label: "NUC Arc 140T (LAYA 140T)",
        returnPage: "system",
        placeholder: "Ask Cavalier about the NUC Arc 140T...",
        promptPrefix: `[ASK ABOUT NUC ARC 140T (LAYA System-1). Live Fleet reading at ${nowStamp()}: ${laya.online ? "online" : "offline"}, avg latency ${laya.avg_ms != null ? laya.avg_ms + " ms" : "not reported"}, ${Number(laya.inferences || 0)} calls.]${tail}`,
      };
    }
    if (kind === "memnode") {
      const n = memNode(key);
      if (!n) return null;
      const cite = n.citation || n.id;
      const when = `valid_from ${n.valid_from || "unknown"}${n.valid_until ? `, valid_until ${n.valid_until}` : ""}, status ${n.status || "active"}`;
      return {
        kind: "ask_memory_node",
        label: `Thaladex ${cite}`,
        returnPage: "memory",
        placeholder: `Ask Cavalier about ${cite}...`,
        promptPrefix: `[ASK ABOUT THALADEX ${String(n.kind || "node").toUpperCase()} ${cite} in layer cavalier (${when})]\n${String(n.text || "").slice(0, 1500)}${tail}`,
      };
    }
    const snap = (state.memoryData && state.memoryData.snapshot) || {};
    if (kind === "block") {
      const b = (snap.blocks || []).find((x) => String(x.block_key) === key);
      if (!b) return null;
      return {
        kind: "ask_memory_block",
        label: `Thaladex block ${b.block_key}`,
        returnPage: "memory",
        placeholder: `Ask Cavalier about the ${b.block_key} memory block...`,
        promptPrefix: `[ASK ABOUT THALADEX MEMORY BLOCK: ${b.block_key} v${b.version} in layer cavalier]\n${String(b.content || "").slice(0, 1500)}${tail}`,
      };
    }
    if (kind === "fact") {
      const f = (snap.facts || []).find((x) => String(x.id) === key);
      if (!f) return null;
      return {
        kind: "ask_memory_fact",
        label: `Thaladex fact #${f.id}`,
        returnPage: "memory",
        placeholder: `Ask Cavalier about fact #${f.id}...`,
        promptPrefix: `[ASK ABOUT THALADEX FACT #${f.id} (confidence ${Math.round(Number(f.confidence || 0) * 100)}%)]\n${String(f.statement || "").slice(0, 1500)}${tail}`,
      };
    }
    if (kind === "hit") {
      const hits = (state.memoryData && state.memoryData.search && state.memoryData.search.hits) || [];
      const h = hits[Number(key)];
      if (!h) return null;
      return {
        kind: "ask_memory_hit",
        label: `Thaladex ${h.citation || "recall hit"}`,
        returnPage: "memory",
        placeholder: "Ask Cavalier about this recall hit...",
        promptPrefix: `[ASK ABOUT THALADEX RECALL HIT ${h.citation || ""} (${h.record_type || "fact"})]\n${String(h.excerpt || "").slice(0, 1500)}${tail}`,
      };
    }
    const runs = state.nodRuns || { scheds: [], tasks: [] };
    if (kind === "sched") {
      const sc = (runs.scheds || []).find((x) => String(x.id) === key);
      if (!sc) return null;
      return {
        kind: "ask_nod_schedule",
        label: `Nod schedule "${sc.title || sc.id}"`,
        returnPage: "dispatch",
        placeholder: `Ask Cavalier about the "${sc.title || sc.id}" schedule...`,
        promptPrefix: `[ASK ABOUT NOD SCHEDULE id=${sc.id}: "${sc.title || ""}", ${sc.enabled ? "active" : "paused"}, ${sc.cron || sc.runAt || "no cron"} ${sc.timeZone || "UTC"}]\nPrompt: ${String(sc.prompt || "").slice(0, 1200)}${tail}`,
      };
    }
    if (kind === "task") {
      const t = (runs.tasks || []).find((x) => String(x.id) === key);
      if (!t) return null;
      return {
        kind: "ask_nod_task",
        label: `Nod task "${t.title || t.id}"`,
        returnPage: "dispatch",
        placeholder: `Ask Cavalier about the "${t.title || t.id}" task...`,
        promptPrefix: `[ASK ABOUT NOD TASK id=${t.id}: "${t.title || ""}", status ${t.status || "unknown"}]\n${String(t.summary || t.prompt || "").slice(0, 1200)}${tail}`,
      };
    }
    if (kind === "shaker") {
      const it = (state.socialItems || []).find((x) => String(x.id) === key);
      if (!it) return null;
      const body = it.final_text || it.proofed_reply || it.user_reply || "";
      return {
        kind: "ask_shaker_item",
        label: `Shaker item ${it.niche_tag || it.id}`,
        returnPage: "social",
        returnTab: "queue",
        placeholder: "Ask Cavalier about this Shaker item...",
        promptPrefix: `[ASK ABOUT SHAKER QUEUE ITEM id=${it.id}: status ${it.status}, ${it.scheduled_at_utc ? "scheduled " + it.scheduled_at_utc : "no stored schedule"}${it.media_path ? ", has a 16:9 image" : ", no image"}. Advice only: do not queue, ship or approve anything.]\nText: ${String(body).slice(0, 1200)}${tail}`,
      };
    }
    return null;
  }

  function handleAskClick(btn) {
    const ctx = askContextFor(btn.getAttribute("data-ask"), btn.getAttribute("data-ask-key") || "");
    if (!ctx) {
      showToast("That item changed since it was drawn. Refresh and try again.", true);
      return;
    }
    openChatWithContext(ctx);
  }

  /* v37: Chat composer, log, Jump-to-latest, Stop, Reset and context banner wiring (was inline in bindEvents). */
  function bindChatEvents() {
    caps.bind();
    $("chat-form").addEventListener("submit", sendChat);
    $("chat-input").addEventListener("input", () => {
      const ta = $("chat-input");
      ta.style.height = "auto";
      ta.style.height = Math.min(ta.scrollHeight, 140) + "px";
    });
    if ($("chat-log")) $("chat-log").addEventListener("scroll", updateChatScrollJump);
    if ($("chat-log")) bindCodeCopy($("chat-log"), copyText);
    if ($("chat-log")) {
      bindBubbleCopy($("chat-log"), copyText, (idx) => {
        const m = state.chatMessages[idx];
        return m && m.role !== "operator" ? chatPlainText(m.content) : "";
      });
    }
    if ($("btn-chat-latest")) {
      const jb = $("btn-chat-latest");
      jb.setAttribute("aria-hidden", "true");
      jb.tabIndex = -1;
      jb.addEventListener("click", () => {
        const el = $("chat-log");
        if (el) el.scrollTo({ top: el.scrollHeight, behavior: prefersReducedMotion() ? "auto" : "smooth" });
        updateChatScrollJump();
      });
    }
    $("chat-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChat();
      }
    });

    // Chat Stop & Reset Thread
    syncStopButton();
    if ($("btn-chat-stop")) {
      $("btn-chat-stop").addEventListener("click", async () => {
        const { ok } = await api("/api/nod/thread/stop", { method: "POST", body: {} });
        showToast(ok ? "Stop signal sent to Nod" : "No active turn to stop", !ok);
      });
    }
    if ($("btn-chat-reset")) {
      $("btn-chat-reset").addEventListener("click", async () => {
        const { ok } = await api("/api/nod/conversation/reset", { method: "POST", body: {} });
        showToast(ok ? "Started fresh Nod conversation" : "Reset failed", !ok);
      });
    }
    if ($("btn-chat-ctx-clear")) {
      $("btn-chat-ctx-clear").addEventListener("click", () => {
        state.chatContext = null;
        updateChatContextBanner();
        if ($("chat-input")) $("chat-input").placeholder = (window.matchMedia && window.matchMedia("(max-width: 899px)").matches) ? "Command Cavalier..." : "Message Cavalier...";
      });
    }
    if ($("btn-chat-back-social")) {
      $("btn-chat-back-social").addEventListener("click", () => {
        const ctx = state.chatContext;
        if (ctx && ctx.returnPage && ctx.returnPage !== "social") {
          switchPage(ctx.returnPage);
          return;
        }
        if (ctx && ctx.returnTab) state.socialTab = ctx.returnTab;
        switchPage("social");
      });
    }
  }


  return {
    syncChatStarters, syncReasoningBar, loadChat, askBtnHtml, nowStamp, openChatWithContext,
    executeChatTurn, renderChatWaitRow, askCavalier, CHAT_STARTERS, submitChatPrompt,
    renderChatTelemetry, onChatLiveFrame, clip, plainDraftText, updateChatContextBanner,
    handleAskClick, bindChatLogActions, bindChatEvents, fmtClock,
  };
}
