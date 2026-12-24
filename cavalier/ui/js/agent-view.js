import { api } from "./api.js";
import { emit, on, setWorkspace, store } from "./store.js";
import { copyText, esc, extractDraftCandidate, renderSafeMarkdown, toast } from "./util.js";

export function initAgentView(root) {
  let messages = [];
  let brief = null;
  let briefDismissed = false;
  let splitOpen = false;
  let activeJobId = "";
  let liveTrace = "";
  let pollTimer = null;

  const stopPoll = () => { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } };

  const render = () => {
    const canSplit = window.innerWidth >= 1280;
    root.innerHTML = `
      <div class="ws-header">
        <div class="ws-title-group">
          <h1 class="ws-title">Agent</h1>
          <span class="chip chip-accent">Nod Co-Pilot</span>
          ${store.activeCartridge ? `<span class="chip mono">${esc(store.activeCartridge)}</span>` : ""}
        </div>
        <div class="ws-actions">
          ${canSplit ? `<button type="button" class="btn btn-sm ${splitOpen ? "btn-primary" : ""}" id="btn-agent-split">${splitOpen ? "Close Split Studio" : "Split with Studio"}</button>` : ""}
          <button type="button" class="btn btn-sm" id="btn-agent-refresh">Refresh</button>
        </div>
      </div>

      <div class="agent-split ${canSplit && splitOpen ? "is-split" : ""}" style="flex:1;min-height:0;">
        <div class="chat-column">
          <div class="chat-scroll" id="agent-scroll">
            ${brief && !briefDismissed ? `
              <div class="panel" style="border-color:var(--accent-border);">
                <div class="panel-head" style="margin-bottom:6px;">
                  <strong style="color:var(--accent-bright);">Morning Command Brief</strong>
                  <button type="button" class="btn btn-sm btn-ghost" id="btn-dismiss-brief">Dismiss</button>
                </div>
                <div class="chat-md secondary" style="font-size:12px;">
                  ${renderSafeMarkdown(brief.summary || brief.text || (Array.isArray(brief.bullets) ? brief.bullets.map((b) => `- ${b}`).join("\n") : "Brief ready."))}
                </div>
              </div>
            ` : ""}

            ${messages.length ? messages.map((m, idx) => {
              const role = m.role === "user" ? "user" : "assistant";
              return `
                <div class="chat-msg is-${role}">
                  <div class="row-between" style="margin-bottom:4px;font-size:11px;">
                    <span class="muted">${role === "user" ? "You" : "Nod"}</span>
                    ${role === "assistant" ? `
                      <div class="row" style="gap:4px;">
                        <button type="button" class="btn btn-sm btn-ghost" data-copy-msg="${idx}">Copy</button>
                        <button type="button" class="btn btn-sm btn-ghost" data-studio-msg="${idx}">Send to Studio</button>
                      </div>
                    ` : ""}
                  </div>
                  <div class="chat-md">${renderSafeMarkdown(m.content || m.text || "")}</div>
                </div>
              `;
            }).join("") : `<div class="empty-state"><strong>Start a conversation with Nod</strong>Draft posts, inspect receipts, or triage queues in one place.</div>`}

            ${liveTrace ? `<div class="trace-balloon"><span class="pip pip-info"></span><span>${esc(liveTrace)}</span></div>` : ""}
          </div>

          <form class="chat-composer" id="agent-form">
            <textarea id="agent-input" class="textarea" rows="2" placeholder="Ask Nod to draft, check receipts, or summarize queues..." ${store.halted ? "disabled" : ""}></textarea>
            <button type="submit" class="btn btn-primary" ${store.halted || activeJobId ? "disabled" : ""}>Send</button>
          </form>
        </div>

        ${canSplit && splitOpen ? `
          <div class="panel" style="margin:12px 12px 12px 0;overflow-y:auto;" id="agent-split-studio">
            <div class="panel-head"><h3 class="panel-title">Quick Studio Scratchpad</h3><button type="button" class="btn btn-sm" id="btn-open-full-studio">Full Studio</button></div>
            <textarea id="agent-scratch-text" class="textarea" rows="10" placeholder="Send any draft from chat here, then jump into full Studio..."></textarea>
            <div class="row" style="margin-top:8px;">
              <button type="button" class="btn btn-sm btn-primary" id="btn-scratch-to-studio">Push to Full Studio</button>
            </div>
          </div>
        ` : ""}
      </div>
    `;

    const scroll = root.querySelector("#agent-scroll");
    if (scroll) scroll.scrollTop = scroll.scrollHeight;

    root.querySelector("#btn-agent-refresh")?.addEventListener("click", loadAll);
    root.querySelector("#btn-agent-split")?.addEventListener("click", () => { splitOpen = !splitOpen; render(); });
    root.querySelector("#btn-dismiss-brief")?.addEventListener("click", () => { briefDismissed = true; render(); });
    root.querySelector("#btn-open-full-studio")?.addEventListener("click", () => setWorkspace("studio"));
    root.querySelector("#btn-scratch-to-studio")?.addEventListener("click", () => {
      const txt = root.querySelector("#agent-scratch-text")?.value || "";
      store.studioSeed = { format: "post", text: txt };
      emit("studio:seed", store.studioSeed);
      setWorkspace("studio");
    });

    root.querySelectorAll("[data-copy-msg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-copy-msg"));
        copyText(extractDraftCandidate(messages[idx]?.content || messages[idx]?.text || ""));
      });
    });

    root.querySelectorAll("[data-studio-msg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-studio-msg"));
        const draft = extractDraftCandidate(messages[idx]?.content || messages[idx]?.text || "");
        if (splitOpen && root.querySelector("#agent-scratch-text")) {
          root.querySelector("#agent-scratch-text").value = draft;
          toast("Loaded draft into split scratchpad", "ok");
        } else {
          store.studioSeed = { format: "post", text: draft };
          emit("studio:seed", store.studioSeed);
          setWorkspace("studio");
        }
      });
    });

    root.querySelector("#agent-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = root.querySelector("#agent-input");
      const text = (inp?.value || "").trim();
      if (!text || activeJobId) return;
      inp.value = "";
      messages.push({ role: "user", content: text });
      liveTrace = "Dispatching to Nod...";
      render();

      const res = await api("/api/chat", { method: "POST", body: { message: text, text, async: true }, timeoutMs: 30000 });
      if (!res.ok) {
        liveTrace = "";
        toast(res.data?.message || "Chat request failed", "danger");
        render();
        return;
      }

      if (res.data?.reply) {
        messages.push({ role: "assistant", content: res.data.reply });
        liveTrace = "";
        render();
        return;
      }

      activeJobId = res.data?.job_id || "";
      if (!activeJobId) { liveTrace = ""; await loadAll(); return; }

      const started = Date.now();
      stopPoll();
      pollTimer = setInterval(async () => {
        const lr = await api(`/api/chat/live?since_ms=${started}&job_id=${encodeURIComponent(activeJobId)}`);
        if (!lr.ok || !lr.data) return;
        const step = lr.data.active_tool || lr.data.step || lr.data.phase || "";
        liveTrace = step ? `Active tool: ${step}` : "Thinking...";
        if (lr.data.job_status === "done") {
          stopPoll();
          activeJobId = "";
          liveTrace = "";
          if (lr.data.reply) messages.push({ role: "assistant", content: lr.data.reply });
          else await loadAll();
          render();
        } else if (lr.data.job_status === "error") {
          stopPoll();
          activeJobId = "";
          liveTrace = "";
          toast(lr.data.error || "Chat turn failed", "danger");
          render();
        } else {
          const balloon = root.querySelector(".trace-balloon span:last-child");
          if (balloon) balloon.textContent = liveTrace;
        }
      }, 1200);
    });
  };

  const loadAll = async () => {
    const [chatRes, briefRes] = await Promise.all([api("/api/chat"), api("/api/brief/morning")]);
    if (chatRes.ok && chatRes.data) {
      messages = Array.isArray(chatRes.data.messages) ? chatRes.data.messages : [];
      if (chatRes.data.active_cartridge) store.activeCartridge = chatRes.data.active_cartridge;
    }
    if (briefRes.ok && briefRes.data && briefRes.data.available !== false) brief = briefRes.data;
    render();
  };

  on("halt", () => render());
  render();
  return { refresh: loadAll };
}
