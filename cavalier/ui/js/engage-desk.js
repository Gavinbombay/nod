import { api } from "./api.js";
import { renderMetricsView } from "./metrics-view.js";
import { bindPreflightToggles, renderPreflightHtml, runClientPreflight, runServerPreflight } from "./preflight-panel.js";
import { renderGitHubSurface, renderHuggingFaceSurface } from "./social-surfaces.js";
import { emit, isRepeatTarget, on, setWorkspace, store } from "./store.js";
import { debounce, esc, relTime, safeUrl, toast } from "./util.js";

const STREAM_LABELS = [
  { id: "inbox", label: "Inbox & Mentions" },
  { id: "scout", label: "Scout" },
  { id: "queue", label: "Shaker Queue" },
  { id: "shipped", label: "Shipped Archive" }
];

export function initEngageDesk(root) {
  let surface = store.engageSurface || "x";
  let bucket = "inbox";
  let viewMode = "list";
  let items = [];
  let selectedId = "";
  let swipeIndex = 0;
  let draftText = "";
  let lastPreflight = runClientPreflight("", { format: "reply", isReply: true, charLimit: 280 });
  let receiptsOpen = false;
  let scoutNiche = "";

  const updateShell = () => {
    root.innerHTML = `
      <div class="ws-header">
        <div class="ws-title-group">
          <h1 class="ws-title">Engage</h1>
          <div class="pill-group" role="tablist" aria-label="Social surfaces">
            <button type="button" class="pill-btn ${surface === "x" ? "is-active" : ""}" data-surface="x">X</button>
            <button type="button" class="pill-btn ${surface === "github" ? "is-active" : ""}" data-surface="github">GitHub</button>
            <button type="button" class="pill-btn ${surface === "hf" ? "is-active" : ""}" data-surface="hf">Hugging Face</button>
            <button type="button" class="pill-btn ${surface === "metrics" ? "is-active" : ""}" data-surface="metrics">Metrics &amp; Playbook</button>
          </div>
        </div>
        <div class="ws-actions" id="engage-top-actions">
          ${surface === "x" ? `
            <button type="button" class="btn btn-sm" id="btn-engage-scout" ${store.halted ? "disabled" : ""}>Run Scout</button>
            <button type="button" class="btn btn-sm" id="btn-engage-pass-stale" ${bucket === "scout" && !store.halted ? "" : "hidden"}>Pass Stale</button>
            <button type="button" class="btn btn-sm" id="btn-engage-refresh">Refresh</button>
          ` : `<button type="button" class="btn btn-sm" id="btn-engage-refresh">Refresh</button>`}
        </div>
      </div>
      <div class="ws-body" id="engage-body"></div>
    `;

    root.querySelectorAll("[data-surface]").forEach((btn) => {
      btn.addEventListener("click", () => {
        surface = btn.getAttribute("data-surface");
        store.engageSurface = surface;
        updateShell();
        loadActiveSurface();
      });
    });

    root.querySelector("#btn-engage-refresh")?.addEventListener("click", () => loadActiveSurface());
    root.querySelector("#btn-engage-scout")?.addEventListener("click", async () => {
      const res = await api("/api/social/scout", { method: "POST", body: { niche: scoutNiche } });
      if (!res.ok) toast(res.data?.message || "Scout failed", "danger");
      else { toast("Scout completed", "ok"); bucket = "scout"; loadXStream(); }
    });
    root.querySelector("#btn-engage-pass-stale")?.addEventListener("click", async () => {
      const res = await api("/api/social/scout/pass-stale", { method: "POST", body: { older_than_hours: 12 } });
      if (!res.ok) toast(res.data?.message || "Pass stale failed", "danger");
      else { toast(`Passed ${res.data?.passed_count ?? res.data?.count ?? 0} stale items`, "ok"); loadXStream(); }
    });
  };

  const getSelected = () => items.find((x) => x.id === selectedId) || items[swipeIndex] || items[0] || null;

  const authorBadges = (item) => {
    const out = [];
    const handle = item.author_handle || item.handle || "";
    if (isRepeatTarget(handle)) out.push(`<span class="chip chip-accent">Repeat Target</span>`);
    if (item.status === "SHIPPED") out.push(`<span class="chip chip-ok">Replied</span>`);
    else if (item.status === "SAVED") out.push(`<span class="chip chip-warn">Held</span>`);
    else if (item.status === "QUEUED") out.push(`<span class="chip chip-info">Queued</span>`);
    else if (item.status === "PROOFED") out.push(`<span class="chip chip-ok">Proofed</span>`);
    if (item.scout_score) out.push(`<span class="chip mono">Score ${esc(item.scout_score)}</span>`);
    return out.join("");
  };

  const runLivePf = debounce(async () => {
    const item = getSelected();
    lastPreflight = await runServerPreflight(draftText, {
      format: "reply",
      platform: "x",
      charLimit: 280,
      isReply: true,
      targetHandle: item?.author_handle || ""
    });
    const host = root.querySelector("#engage-pf-strip");
    if (host) {
      host.innerHTML = renderPreflightHtml(lastPreflight, { compact: true });
      bindPreflightToggles(host);
    }
  }, 300);

  const loadXStream = async () => {
    const body = root.querySelector("#engage-body");
    if (!body) return;
    const res = await api(`/api/social?bucket=${encodeURIComponent(bucket)}`);
    if (!res.ok || !res.data) {
      body.innerHTML = `<div class="empty-state"><strong>Unable to load X stream</strong>${esc(res.data?.message || "Check connection and authentication.")}</div>`;
      return;
    }
    store.socialStatus = res.data;
    if (res.data.counts) {
      store.badges = { ...store.badges, ...res.data.counts };
      emit("badges", store.badges);
    }
    items = Array.isArray(res.data.items) ? res.data.items : [];
    if (!items.some((x) => x.id === selectedId)) {
      selectedId = items[0]?.id || "";
      swipeIndex = 0;
    }
    const sel = getSelected();
    if (sel) {
      draftText = String(sel.final_text || sel.proofed_reply || sel.user_reply || "");
      lastPreflight = runClientPreflight(draftText, { format: "reply", isReply: true, charLimit: 280 });
    }
    paintXStream();
  };

  const paintXStream = () => {
    const body = root.querySelector("#engage-body");
    if (!body) return;
    const c = store.badges || {};
    const sel = getSelected();
    const receipts = Array.isArray(store.playbook?.receipts) ? store.playbook.receipts : [];

    const streamCounts = { inbox: c.inbox || 0, scout: c.scout || 0, queue: (c.queued || 0) + (c.saved || 0), shipped: c.shipped || 0 };
    const staleBtn = root.querySelector("#btn-engage-pass-stale");
    if (staleBtn) staleBtn.hidden = !(bucket === "scout" && !store.halted);

    const listHtml = items.length ? items.map((it) => {
      const url = safeUrl(it.source_url || it.post_url || it.url || "");
      const active = sel && it.id === sel.id;
      return `
        <article class="card ${active ? "is-selected" : ""}" data-x-select="${esc(it.id)}" style="cursor:pointer;">
          <div class="social-card-head">
            <div style="min-width:0;">
              <div class="row" style="gap:6px;">
                <span class="social-author">${esc(it.author_name || it.author_handle || "Unknown")}</span>
                <span class="social-handle">${esc(it.author_handle || "")}</span>
                ${authorBadges(it)}
              </div>
              <div class="muted mono" style="font-size:11px;">${esc(relTime(it.created_at || it.updated_at || it.scheduled_at_utc || ""))} ${it.niche_tag ? `| ${esc(it.niche_tag)}` : ""}</div>
            </div>
            ${url ? `<a class="btn btn-sm btn-ghost" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Post</a>` : ""}
          </div>
          <div class="social-body">${esc(it.source_text || it.final_text || "(No source text)")}</div>
          <div class="row">
            ${bucket === "scout" ? `<button type="button" class="btn btn-sm" data-x-pass="${esc(it.id)}" ${store.halted ? "disabled" : ""}>Pass</button>` : ""}
            ${it.status === "QUEUED" ? `<button type="button" class="btn btn-sm" data-x-hold="${esc(it.id)}">Hold</button>` : ""}
            <button type="button" class="btn btn-sm btn-ghost" data-x-archive="${esc(it.id)}">Archive</button>
          </div>
        </article>
      `;
    }).join("") : `<div class="empty-state"><strong>Nothing in ${esc(STREAM_LABELS.find((l) => l.id === bucket)?.label || bucket)}</strong>Run Scout or switch stream pills to review items.</div>`;

    const swipeHtml = sel ? `
      <div class="swipe-stage">
        <div class="row-between muted mono" style="font-size:11px;">
          <span>Card ${swipeIndex + 1} of ${items.length}</span>
          <span>Keys: J/K next/prev | P pass | E focus draft</span>
        </div>
        <article class="swipe-card">
          <div class="social-card-head">
            <div>
              <div class="row">
                <span class="social-author">${esc(sel.author_name || sel.author_handle || "Unknown")}</span>
                <span class="social-handle">${esc(sel.author_handle || "")}</span>
                ${authorBadges(sel)}
              </div>
              <div class="muted mono" style="font-size:11px;margin-top:2px;">${esc(relTime(sel.created_at || sel.updated_at || ""))}</div>
            </div>
            ${safeUrl(sel.source_url || sel.post_url || "") ? `<a class="btn btn-sm" href="${esc(safeUrl(sel.source_url || sel.post_url || ""))}" target="_blank" rel="noopener noreferrer">Open on X</a>` : ""}
          </div>
          <div class="social-body" style="font-size:15px;color:var(--text-primary);margin:14px 0;">${esc(sel.source_text || sel.final_text || "(No source text)")}</div>
          <div class="swipe-actions">
            <div class="row">
              <button type="button" class="btn btn-sm" id="btn-swipe-prev">Prev (K)</button>
              <button type="button" class="btn btn-sm" id="btn-swipe-next">Next (J)</button>
            </div>
            <div class="row">
              <button type="button" class="btn btn-sm btn-danger" data-x-pass="${esc(sel.id)}" ${store.halted ? "disabled" : ""}>Pass (P)</button>
              <button type="button" class="btn btn-sm" id="btn-swipe-draft" ${store.halted ? "disabled" : ""}>Ask Draft</button>
              <button type="button" class="btn btn-sm btn-primary" id="btn-swipe-studio">Open in Studio</button>
            </div>
          </div>
        </article>
      </div>
    ` : `<div class="empty-state"><strong>Queue cleared</strong>No cards left to triage in this stream.</div>`;

    const pct = Math.min(100, Math.round((draftText.length / 280) * 100));

    body.innerHTML = `
      <div class="engage-toolbar">
        <div class="pill-group" role="tablist" aria-label="X streams">
          ${STREAM_LABELS.map((s) => `
            <button type="button" class="pill-btn ${bucket === s.id ? "is-active" : ""}" data-bucket="${s.id}">
              <span>${esc(s.label)}</span>
              <span class="pill-count">${streamCounts[s.id] ?? 0}</span>
            </button>
          `).join("")}
        </div>
        <div class="row">
          <div class="pill-group" role="group" aria-label="View mode">
            <button type="button" class="pill-btn ${viewMode === "list" ? "is-active" : ""}" data-mode="list">List</button>
            <button type="button" class="pill-btn ${viewMode === "swipe" ? "is-active" : ""}" data-mode="swipe">Swipe Card</button>
          </div>
        </div>
      </div>

      <div class="engage-layout">
        <div class="stack">${viewMode === "swipe" ? swipeHtml : listHtml}</div>

        <aside class="panel composer-box" aria-label="Inline reply composer">
          <div class="panel-head" style="margin-bottom:0;">
            <div>
              <h3 class="panel-title">Reply Composer</h3>
              <div class="muted mono" style="font-size:11px;">${sel ? `Target: ${esc(sel.author_handle || sel.id)}` : "Select an item"}</div>
            </div>
            <button type="button" class="btn btn-sm" id="btn-toggle-receipts">Receipts (${receipts.length})</button>
          </div>

          ${receiptsOpen ? `
            <div class="receipts-drawer">
              <div class="field-label">Verified Receipts</div>
              ${receipts.length ? receipts.slice(0, 8).map((rc) => `
                <div class="row-between" style="font-size:12px;margin-bottom:4px;">
                  <span>${esc(rc.claim || rc.label || rc.id || "Receipt")}</span>
                  <span class="chip chip-ok mono">${esc(rc.value || "verified")}</span>
                </div>
              `).join("") : `<div class="muted" style="font-size:12px;">No verified receipts loaded from persona config.</div>`}
            </div>
          ` : ""}

          <div>
            <textarea id="engage-reply-input" class="textarea" rows="5" maxlength="4000" placeholder="Write a sharp, grounded reply..." ${sel ? "" : "disabled"}>${esc(draftText)}</textarea>
            <div class="char-bar" style="margin-top:6px;">
              <div class="char-progress-wrap">
                <div class="meter-fill ${draftText.length > 280 ? "is-danger" : draftText.length > 240 ? "is-warn" : "is-ok"}" style="width:${pct}%"></div>
              </div>
              <span class="mono">${draftText.length} / 280</span>
            </div>
          </div>

          <div id="engage-pf-strip">${renderPreflightHtml(lastPreflight, { compact: true })}</div>

          <div class="row-between">
            <div class="row">
              <button type="button" class="btn btn-sm" id="btn-engage-ask-draft" ${!sel || store.halted ? "disabled" : ""}>Ask Draft</button>
              <button type="button" class="btn btn-sm" id="btn-engage-to-studio" ${!sel ? "disabled" : ""}>Studio</button>
            </div>
            <div class="row">
              <button type="button" class="btn btn-sm" id="btn-engage-save" ${!sel ? "disabled" : ""}>Save Draft</button>
              <button type="button" class="btn btn-sm btn-primary" id="btn-engage-queue" ${!sel || store.halted || !lastPreflight.passed ? "disabled" : ""}>Queue in Shaker</button>
            </div>
          </div>
          <div class="muted" style="font-size:11px;">Human-gated: Save Draft and Queue in Shaker never auto-post immediately.</div>
        </aside>
      </div>
    `;

    body.querySelectorAll("[data-bucket]").forEach((btn) => {
      btn.addEventListener("click", () => {
        bucket = btn.getAttribute("data-bucket");
        selectedId = "";
        swipeIndex = 0;
        loadXStream();
      });
    });

    body.querySelectorAll("[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => { viewMode = btn.getAttribute("data-mode"); paintXStream(); });
    });

    body.querySelectorAll("[data-x-select]").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("button, a")) return;
        selectedId = card.getAttribute("data-x-select");
        swipeIndex = Math.max(0, items.findIndex((x) => x.id === selectedId));
        const next = getSelected();
        draftText = String(next?.final_text || next?.proofed_reply || next?.user_reply || "");
        lastPreflight = runClientPreflight(draftText, { format: "reply", isReply: true, charLimit: 280 });
        paintXStream();
      });
    });

    body.querySelectorAll("[data-x-pass]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-x-pass");
        const res = await api("/api/social/scout/pass", { method: "POST", body: { id } });
        if (!res.ok) toast(res.data?.message || "Pass failed", "danger");
        else { toast("Passed item", "ok"); loadXStream(); }
      });
    });

    body.querySelectorAll("[data-x-hold]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-x-hold");
        const res = await api(`/api/social/${encodeURIComponent(id)}/hold`, { method: "POST", body: {} });
        if (!res.ok) toast(res.data?.message || "Hold failed", "danger");
        else { toast("Pulled back to Saved", "ok"); loadXStream(); }
      });
    });

    body.querySelectorAll("[data-x-archive]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-x-archive");
        const res = await api(`/api/social/${encodeURIComponent(id)}/archive`, { method: "POST", body: {} });
        if (!res.ok) toast(res.data?.message || "Archive failed", "danger");
        else { toast("Archived", "ok"); loadXStream(); }
      });
    });

    body.querySelector("#btn-swipe-prev")?.addEventListener("click", () => {
      if (!items.length) return;
      swipeIndex = (swipeIndex - 1 + items.length) % items.length;
      selectedId = items[swipeIndex].id;
      draftText = String(items[swipeIndex].final_text || items[swipeIndex].user_reply || "");
      paintXStream();
    });

    body.querySelector("#btn-swipe-next")?.addEventListener("click", () => {
      if (!items.length) return;
      swipeIndex = (swipeIndex + 1) % items.length;
      selectedId = items[swipeIndex].id;
      draftText = String(items[swipeIndex].final_text || items[swipeIndex].user_reply || "");
      paintXStream();
    });

    body.querySelector("#btn-toggle-receipts")?.addEventListener("click", () => {
      receiptsOpen = !receiptsOpen;
      paintXStream();
    });

    body.querySelector("#engage-reply-input")?.addEventListener("input", (e) => {
      draftText = e.target.value;
      const pctNext = Math.min(100, Math.round((draftText.length / 280) * 100));
      const fill = body.querySelector(".char-progress-wrap .meter-fill");
      if (fill) {
        fill.style.width = `${pctNext}%`;
        fill.className = `meter-fill ${draftText.length > 280 ? "is-danger" : draftText.length > 240 ? "is-warn" : "is-ok"}`;
      }
      const counter = body.querySelector(".char-bar .mono");
      if (counter) counter.textContent = `${draftText.length} / 280`;
      lastPreflight = runClientPreflight(draftText, { format: "reply", isReply: true, charLimit: 280 });
      const pfHost = body.querySelector("#engage-pf-strip");
      if (pfHost) pfHost.innerHTML = renderPreflightHtml(lastPreflight, { compact: true });
      const qBtn = body.querySelector("#btn-engage-queue");
      if (qBtn) qBtn.disabled = !sel || store.halted || !lastPreflight.passed;
      runLivePf();
    });

    const askDraft = async () => {
      if (!sel) return;
      toast("Generating draft...", "neutral", 1800);
      const res = await api(`/api/social/${encodeURIComponent(sel.id)}/delta-draft`, { method: "POST", body: {} });
      if (!res.ok) { toast(res.data?.message || "Draft generation failed", "danger"); return; }
      draftText = String(res.data?.item?.final_text || res.data?.item?.proofed_reply || draftText);
      toast("Draft ready for review", "ok");
      loadXStream();
    };
    body.querySelector("#btn-engage-ask-draft")?.addEventListener("click", askDraft);
    body.querySelector("#btn-swipe-draft")?.addEventListener("click", askDraft);

    const openInStudio = () => {
      if (!sel) return;
      store.studioSeed = {
        format: "post",
        text: draftText || sel.final_text || sel.user_reply || "",
        targetHandle: sel.author_handle || "",
        itemId: sel.id
      };
      emit("studio:seed", store.studioSeed);
      setWorkspace("studio");
    };
    body.querySelector("#btn-engage-to-studio")?.addEventListener("click", openInStudio);
    body.querySelector("#btn-swipe-studio")?.addEventListener("click", openInStudio);

    body.querySelector("#btn-engage-save")?.addEventListener("click", async () => {
      if (!sel) return;
      const res = await api(`/api/social/${encodeURIComponent(sel.id)}/save-reply`, { method: "POST", body: { user_reply: draftText } });
      if (!res.ok) toast(res.data?.message || "Save failed", "danger");
      else { toast("Draft saved", "ok"); loadXStream(); }
    });

    body.querySelector("#btn-engage-queue")?.addEventListener("click", async () => {
      if (!sel) return;
      const res = await api(`/api/social/${encodeURIComponent(sel.id)}/approve`, { method: "POST", body: { mode: "queue", final_text: draftText } });
      if (!res.ok) toast(res.data?.message || "Queue failed", "danger");
      else { toast("Queued in Shaker", "ok"); loadXStream(); }
    });
  };

  const loadActiveSurface = () => {
    const body = root.querySelector("#engage-body");
    if (!body) return;
    if (surface === "x") loadXStream();
    else if (surface === "github") renderGitHubSurface(body);
    else if (surface === "hf") renderHuggingFaceSurface(body);
    else if (surface === "metrics") renderMetricsView(body);
  };

  on("key:engage", (key) => {
    if (store.workspace !== "engage" || surface !== "x" || !items.length) return;
    if (key === "j") {
      swipeIndex = (swipeIndex + 1) % items.length;
      selectedId = items[swipeIndex].id;
      draftText = String(items[swipeIndex].final_text || items[swipeIndex].user_reply || "");
      paintXStream();
    } else if (key === "k") {
      swipeIndex = (swipeIndex - 1 + items.length) % items.length;
      selectedId = items[swipeIndex].id;
      draftText = String(items[swipeIndex].final_text || items[swipeIndex].user_reply || "");
      paintXStream();
    } else if (key === "p") {
      const sel = getSelected();
      if (sel && !store.halted) {
        api("/api/social/scout/pass", { method: "POST", body: { id: sel.id } }).then((res) => {
          if (res.ok) { toast("Passed item", "ok"); loadXStream(); }
        });
      }
    } else if (key === "e") {
      root.querySelector("#engage-reply-input")?.focus();
    }
  });

  on("engage:refresh", () => {
    if (store.authenticated && store.workspace === "engage") loadActiveSurface();
  });

  on("halt", () => updateShell());
  on("persona", () => { if (surface === "x") paintXStream(); });

  updateShell();
  return { refresh: () => { updateShell(); loadActiveSurface(); } };
}
