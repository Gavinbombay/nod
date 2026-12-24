import { api } from "./api.js";
import { renderDiffComparator } from "./diff-compare.js";
import { renderMediaGallery } from "./media-gallery.js";
import { bindPreflightToggles, renderPreflightHtml, runClientPreflight, runServerPreflight } from "./preflight-panel.js";
import { emit, on, store } from "./store.js";
import { debounce, detectVideo, esc, initials, mediaUrlFromPath, safeMediaUrl, toast } from "./util.js";

const FORMATS = [
  { id: "post", label: "Post" },
  { id: "thread", label: "Reply-Chain Thread" },
  { id: "article", label: "X Article (5:2)" },
  { id: "video", label: "Video (.mp4)" }
];

export function initStudioView(root) {
  let format = store.studioFormat || "post";
  let posts = [""];
  let activeIdx = 0;
  let articleTitle = "";
  let articleBody = "";
  let coverMedia = null;
  let coverAspectOk = null;
  let coverDims = "";
  let attachedMedia = null;
  let altDraft = "";
  let activeDrawer = "";
  let linkedItemId = "";
  let dragIdx = -1;
  let publishArmed = false;
  let armTimer = null;
  let lastPf = runClientPreflight("", { format: "post" });

  const getCurrentText = () => (format === "article" ? articleBody : format === "thread" ? posts.join("\n\n---\n\n") : (posts[0] || ""));
  const getPreviewText = () => (format === "article" ? articleBody : (posts[activeIdx] || ""));

  const schedulePf = debounce(async () => {
    const atts = [];
    if (format === "article" && coverMedia) atts.push({ name: coverMedia.name, aspect: "5:2" });
    else if (attachedMedia) atts.push({ name: attachedMedia.name, aspect: "16:9" });

    lastPf = await runServerPreflight(format === "article" ? `${articleTitle}\n${articleBody}`.trim() : getCurrentText(), {
      format,
      platform: format === "article" ? "x_article" : format === "post" ? "x_long" : "x",
      attachments: atts,
      coverAspectOk,
      isOriginal: true
    });
    const host = root.querySelector("#studio-pf-host");
    if (host) {
      host.innerHTML = renderPreflightHtml(lastPf);
      bindPreflightToggles(host);
    }
    const qBtn = root.querySelector("#btn-studio-queue");
    const pBtn = root.querySelector("#btn-studio-publish");
    if (qBtn) qBtn.disabled = store.halted || !lastPf.passed;
    if (pBtn) pBtn.disabled = store.halted || !lastPf.passed;
  }, 320);

  const renderArticlePreviewBody = (txt) => {
    return String(txt || "").split(/\r?\n/).map((line) => {
      if (/^##\s+/.test(line)) {
        return `<div class="x-article-h2-warn">${esc(line.replace(/^##\s+/, ""))} <span class="chip chip-warn">flattened on mobile</span></div>`;
      }
      if (/^#\s+/.test(line)) {
        return `<div class="x-article-h1">${esc(line.replace(/^#\s+/, ""))}</div>`;
      }
      if (!line.trim()) return `<div style="height:8px;"></div>`;
      return `<p style="margin:0 0 8px;">${esc(line)}</p>`;
    }).join("");
  };

  const renderPreviewHtml = () => {
    const displayName = store.persona.displayName || "Operator";
    const handle = store.persona.handle || "@operator";
    const av = initials(displayName || handle);
    const mediaSrc = safeMediaUrl(attachedMedia?.url || mediaUrlFromPath(attachedMedia?.path || ""));
    const coverSrc = safeMediaUrl(coverMedia?.url || mediaUrlFromPath(coverMedia?.path || ""));

    if (format === "article") {
      return `
        <div class="x-preview">
          <div class="x-preview-header">
            <span class="x-avatar">${esc(av)}</span>
            <div>
              <div class="x-name">${esc(displayName)}</div>
              <div class="x-handle">${esc(handle)} | Mobile Article Preview</div>
            </div>
          </div>
          ${coverSrc ? `<img class="x-article-cover" src="${esc(coverSrc)}" alt="Article cover">` : `<div class="cover-slot" style="margin-bottom:12px;"><span class="muted">5:2 Cover Slot (1500x600)</span></div>`}
          <h3 class="x-article-title">${esc(articleTitle || "Untitled X Article")}</h3>
          <div>${articleBody ? renderArticlePreviewBody(articleBody) : `<span class="x-handle">Start drafting with single # headings for dark-mode mobile fidelity.</span>`}</div>
        </div>
      `;
    }

    if (format === "thread") {
      return `
        <div class="x-preview">
          ${posts.map((txt, idx) => `
            <div>
              <div class="x-preview-header" style="margin-bottom:6px;">
                <span class="x-avatar">${esc(av)}</span>
                <div>
                  <div class="x-name">${esc(displayName)} <span class="x-handle">(${idx + 1}/${posts.length})</span></div>
                  <div class="x-handle">${esc(handle)} | Reply-chain hop ${idx + 1}</div>
                </div>
              </div>
              <div class="x-text" style="padding-left:48px;">${esc(txt || "Empty hop...")}</div>
              ${idx === 0 && mediaSrc ? `<div class="x-media" style="margin-left:48px;width:auto;">${detectVideo(attachedMedia?.name || mediaSrc) ? `<video src="${esc(mediaSrc)}" controls></video>` : `<img src="${esc(mediaSrc)}" alt="Attached media">`}</div>` : ""}
              ${idx < posts.length - 1 ? `<div class="x-thread-connector"></div>` : ""}
            </div>
          `).join("")}
          <div class="x-metrics-bar"><span>Sequential reply chain</span><span>1 hop verified before next</span></div>
        </div>
      `;
    }

    return `
      <div class="x-preview">
        <div class="x-preview-header">
          <span class="x-avatar">${esc(av)}</span>
          <div>
            <div class="x-name">${esc(displayName)}</div>
            <div class="x-handle">${esc(handle)}</div>
          </div>
        </div>
        <div class="x-text">${esc(posts[0] || "Draft preview appears here...")}</div>
        ${mediaSrc ? `
          <div class="x-media">
            ${format === "video" || detectVideo(attachedMedia?.name || mediaSrc)
              ? `<video src="${esc(mediaSrc)}" controls></video>`
              : `<img src="${esc(mediaSrc)}" alt="Post attachment">`}
          </div>
        ` : ""}
        <div class="x-metrics-bar">
          <span>Reply</span><span>Repost</span><span>Like</span><span>Bookmark</span>
        </div>
      </div>
    `;
  };

  const render = () => {
    const bodyText = getPreviewText();
    const limit = format === "post" ? 4000 : format === "article" ? 25000 : 280;
    const pct = Math.min(100, Math.round((bodyText.length / limit) * 100));
    const foldPct = format === "post" ? Math.round((280 / 4000) * 100) : 0;
    const h2Count = format === "article" ? (articleBody.match(/^##\s+.+$/gm) || []).length : 0;

    const atts = [];
    if (format === "article" && coverMedia) atts.push({ name: coverMedia.name, aspect: "5:2" });
    else if (attachedMedia) atts.push({ name: attachedMedia.name, aspect: "16:9" });
    lastPf = runClientPreflight(format === "article" ? `${articleTitle}\n${articleBody}`.trim() : getCurrentText(), {
      format,
      attachments: atts,
      coverAspectOk,
      charLimit: limit
    });

    root.innerHTML = `
      <div class="ws-header">
        <div class="ws-title-group">
          <h1 class="ws-title">Studio</h1>
          <div class="pill-group" role="tablist" aria-label="Studio format">
            ${FORMATS.map((f) => `<button type="button" class="pill-btn ${format === f.id ? "is-active" : ""}" data-st-format="${f.id}">${esc(f.label)}</button>`).join("")}
          </div>
        </div>
        <div class="ws-actions">
          <button type="button" class="btn btn-sm ${activeDrawer === "diff" ? "btn-primary" : ""}" data-st-drawer="diff">A/B Diff</button>
          <button type="button" class="btn btn-sm ${activeDrawer === "media" ? "btn-primary" : ""}" data-st-drawer="media">Media Gallery</button>
        </div>
      </div>

      <div class="ws-body">
        <div class="studio-layout">
          <div class="stack">
            ${format === "article" ? `
              <div class="panel stack-sm">
                <div class="panel-head" style="margin-bottom:0;">
                  <h3 class="panel-title">X Article Editor</h3>
                  ${coverDims ? `<span class="chip ${coverAspectOk ? "chip-ok" : "chip-warn"} mono">${esc(coverDims)}</span>` : `<span class="chip">Target 1500x600 (5:2)</span>`}
                </div>
                <div class="cover-slot" id="studio-cover-slot">
                  ${coverMedia?.url
                    ? `<img src="${esc(safeMediaUrl(coverMedia.url))}" alt="Article cover" id="studio-cover-img">`
                    : `<span class="muted">Attach a 5:2 banner from Media Gallery</span>`}
                </div>
                <div class="row">
                  <button type="button" class="btn btn-sm" id="btn-pick-cover">Choose 5:2 Cover</button>
                  ${coverMedia ? `<button type="button" class="btn btn-sm btn-ghost" id="btn-clear-cover">Remove</button>` : ""}
                </div>
                <div>
                  <label class="field-label">Article Title</label>
                  <input id="studio-article-title" class="input" type="text" placeholder="Clear, concrete headline..." value="${esc(articleTitle)}">
                </div>
                <div>
                  <div class="row-between" style="margin-bottom:5px;">
                    <label class="field-label" style="margin:0;">Article Body (use # for headings)</label>
                    <button type="button" class="btn btn-sm" id="btn-insert-h1">Insert # Heading</button>
                  </div>
                  ${h2Count ? `<div class="chip chip-warn" style="margin-bottom:6px;">Warning: ${h2Count} ## heading(s) flatten on mobile dark mode. Use # instead.</div>` : ""}
                  <textarea id="studio-article-body" class="textarea" rows="12" placeholder="# Section heading&#10;&#10;Write your grounded technical article...">${esc(articleBody)}</textarea>
                </div>
              </div>
            ` : `
              <div class="panel stack-sm">
                <div class="panel-head" style="margin-bottom:0;">
                  <h3 class="panel-title">${format === "thread" ? "Sequential Reply-Chain Rail" : format === "video" ? "Video Post Composer (.mp4)" : "Post Composer"}</h3>
                  ${format === "thread" ? `<button type="button" class="btn btn-sm" id="btn-add-hop">+ Add Hop</button>` : ""}
                </div>

                ${format === "thread" ? `
                  <div class="thread-rail" id="thread-rail">
                    ${posts.map((txt, idx) => `
                      <div class="thread-node ${idx === activeIdx ? "is-active" : ""}" draggable="true" data-hop-idx="${idx}">
                        <span class="thread-index">${idx + 1}</span>
                        <div style="flex:1;min-width:0;">
                          <div class="muted" style="font-size:12px;">${esc(txt.slice(0, 96) || "Empty hop...")}</div>
                          <div class="row" style="margin-top:6px;">
                            <span class="chip mono">${txt.length} / 280</span>
                            <button type="button" class="btn btn-sm btn-ghost" data-hop-up="${idx}" ${idx === 0 ? "disabled" : ""} title="Alt+Up">Up</button>
                            <button type="button" class="btn btn-sm btn-ghost" data-hop-down="${idx}" ${idx === posts.length - 1 ? "disabled" : ""} title="Alt+Down">Down</button>
                            ${posts.length > 1 ? `<button type="button" class="btn btn-sm btn-ghost" data-hop-del="${idx}">Remove</button>` : ""}
                          </div>
                        </div>
                      </div>
                    `).join("")}
                  </div>
                ` : ""}

                <div>
                  <label class="field-label">${format === "thread" ? `Hop ${activeIdx + 1} Copy` : "Post Copy"}</label>
                  <textarea id="studio-main-input" class="textarea" rows="7" placeholder="${format === "video" ? "Caption for your .mp4 clip..." : "Write a direct, grounded post..."}">${esc(posts[activeIdx] || "")}</textarea>
                  <div class="char-bar" style="margin-top:6px;">
                    <div class="char-progress-wrap">
                      <div class="meter-fill ${bodyText.length > limit ? "is-danger" : (format === "post" && bodyText.length > 280 ? "is-warn" : "is-ok")}" style="width:${pct}%"></div>
                      ${foldPct ? `<span class="char-fold-notch" style="left:${foldPct}%" title="280-char fold"></span>` : ""}
                    </div>
                    <span class="mono">${bodyText.length} / ${limit}${format === "post" ? " (fold 280)" : ""}</span>
                  </div>
                </div>

                <div class="row-between">
                  <div class="row">
                    <button type="button" class="btn btn-sm" id="btn-studio-media-pick">${attachedMedia ? "Change Media" : "Attach Media (max 1)"}</button>
                    ${attachedMedia ? `<span class="chip chip-ok truncate" style="max-width:180px;">${esc(attachedMedia.name)}</span><button type="button" class="btn btn-sm btn-ghost" id="btn-studio-media-clear">Clear</button>` : ""}
                  </div>
                </div>
              </div>
            `}

            ${activeDrawer === "diff" ? `<div class="panel"><div class="panel-head"><h3 class="panel-title">Split A/B Draft Comparator</h3><button type="button" class="btn btn-sm btn-ghost" data-st-drawer="">Close</button></div><div id="studio-diff-host"></div></div>` : ""}
            ${activeDrawer === "media" ? `<div class="panel"><div class="panel-head"><h3 class="panel-title">Media &amp; Chart Gallery</h3><button type="button" class="btn btn-sm btn-ghost" data-st-drawer="">Close</button></div><div id="studio-media-host"></div></div>` : ""}

            <div class="panel panel-tight row-between">
              <div class="muted" style="font-size:12px;">Shortcut: Cmd/Ctrl+S saves draft locally.</div>
              <div class="row">
                <button type="button" class="btn btn-sm" id="btn-studio-save">Save Draft</button>
                <button type="button" class="btn btn-sm" id="btn-studio-queue" ${store.halted || !lastPf.passed ? "disabled" : ""}>Queue in Shaker</button>
                <button type="button" class="btn btn-sm ${publishArmed ? "btn-danger" : "btn-primary"}" id="btn-studio-publish" ${store.halted || !lastPf.passed ? "disabled" : ""}>${publishArmed ? "Confirm Publish" : "Publish Now"}</button>
              </div>
            </div>
          </div>

          <div class="stack">
            <div id="studio-preview-host">${renderPreviewHtml()}</div>
            <div id="studio-pf-host">${renderPreflightHtml(lastPf)}</div>
          </div>
        </div>
      </div>
    `;

    bindEvents();
    checkCoverAspect();
    schedulePf();
  };

  const checkCoverAspect = () => {
    const img = root.querySelector("#studio-cover-img");
    if (!img) return;
    const inspect = () => {
      if (!img.naturalWidth || !img.naturalHeight) return;
      const ratio = img.naturalWidth / img.naturalHeight;
      coverAspectOk = Math.abs(ratio - 2.5) <= 0.12;
      coverDims = `${img.naturalWidth}x${img.naturalHeight} (${ratio.toFixed(2)}:1)`;
      schedulePf();
    };
    if (img.complete) inspect();
    else img.addEventListener("load", inspect, { once: true });
  };

  const updatePreviewOnly = () => {
    const host = root.querySelector("#studio-preview-host");
    if (host) host.innerHTML = renderPreviewHtml();
  };

  const persistStudio = async (mode) => {
    const text = format === "article" ? articleBody : (format === "thread" ? posts[0] : posts[0]);
    if (!String(text || "").trim()) { toast("Write draft content before saving.", "warn"); return; }
    const payload = {
      platform: "x",
      kind: "studio",
      format_kind: format,
      user_reply: format === "thread" ? posts.join("\n\n---\n\n") : text,
      final_text: format === "thread" ? posts.join("\n\n---\n\n") : text,
      article_title: format === "article" ? articleTitle : "",
      cover_path: format === "article" ? (coverMedia?.path || "") : "",
      media_path: format === "article" ? (coverMedia?.path || "") : (attachedMedia?.path || ""),
      thread_posts: format === "thread" ? posts : undefined
    };

    let itemId = linkedItemId;
    if (!itemId) {
      const created = await api("/api/social/new", { method: "POST", body: payload });
      if (!created.ok) { toast(created.data?.message || "Failed to save draft", "danger"); return; }
      itemId = created.data?.item?.id || created.data?.id || "";
      linkedItemId = itemId;
    } else {
      const upd = await api(`/api/social/${encodeURIComponent(itemId)}/save-reply`, { method: "POST", body: payload });
      if (!upd.ok) { toast(upd.data?.message || "Failed to update draft", "danger"); return; }
    }

    if (mode === "save") { toast("Draft saved in Studio", "ok"); return; }
    if (!itemId) { toast("Saved, but missing item ID to queue.", "warn"); return; }
    if (mode === "now") {
      if (!publishArmed) {
        publishArmed = true;
        clearTimeout(armTimer);
        const btn = root.querySelector("#btn-studio-publish");
        if (btn) { btn.textContent = "Confirm Publish"; btn.classList.remove("btn-primary"); btn.classList.add("btn-danger"); }
        toast("Click Confirm Publish within 5s to stage immediate publish.", "warn", 4500);
        armTimer = setTimeout(() => {
          publishArmed = false;
          const b = root.querySelector("#btn-studio-publish");
          if (b) { b.textContent = "Publish Now"; b.classList.remove("btn-danger"); b.classList.add("btn-primary"); }
        }, 5000);
        return;
      }
      publishArmed = false;
      clearTimeout(armTimer);
    }

    const acc = await api(`/api/social/${encodeURIComponent(itemId)}/approve`, {
      method: "POST",
      body: { mode: mode === "now" ? "now" : "queue", final_text: payload.final_text }
    });
    if (!acc.ok) { toast(acc.data?.message || "Action blocked", "danger"); return; }
    toast(mode === "now" ? "Staged for immediate publish" : "Queued in Shaker", "ok");
    emit("engage:refresh");
  };

  const bindEvents = () => {
    bindPreflightToggles(root);

    root.querySelectorAll("[data-st-format]").forEach((btn) => {
      btn.addEventListener("click", () => { format = btn.getAttribute("data-st-format"); store.studioFormat = format; render(); });
    });

    root.querySelectorAll("[data-st-drawer]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.getAttribute("data-st-drawer");
        activeDrawer = activeDrawer === next ? "" : next;
        render();
      });
    });

    root.querySelector("#btn-studio-media-pick")?.addEventListener("click", () => { activeDrawer = "media"; render(); });
    root.querySelector("#btn-pick-cover")?.addEventListener("click", () => { activeDrawer = "media"; render(); });
    root.querySelector("#btn-clear-cover")?.addEventListener("click", () => { coverMedia = null; coverAspectOk = null; coverDims = ""; render(); });
    root.querySelector("#btn-studio-media-clear")?.addEventListener("click", () => { attachedMedia = null; render(); });

    const diffHost = root.querySelector("#studio-diff-host");
    if (diffHost) {
      renderDiffComparator(diffHost, {
        draftA: format === "article" ? articleBody : (posts[activeIdx] || ""),
        draftB: altDraft,
        onApply: (chosen) => {
          altDraft = format === "article" ? articleBody : (posts[activeIdx] || "");
          if (format === "article") articleBody = chosen;
          else posts[activeIdx] = chosen;
          activeDrawer = "";
          render();
          toast("Applied draft from comparator", "ok");
        }
      });
    }

    const mediaHost = root.querySelector("#studio-media-host");
    if (mediaHost) {
      renderMediaGallery(mediaHost, {
        selectedPath: format === "article" ? (coverMedia?.path || "") : (attachedMedia?.path || ""),
        mode: format === "article" ? "article" : "post",
        onSelect: (m) => {
          if (format === "article") { coverMedia = m; coverAspectOk = null; coverDims = ""; }
          else attachedMedia = m;
          toast(`Attached ${m.name}`, "ok");
          render();
        }
      });
    }

    root.querySelector("#studio-main-input")?.addEventListener("input", (e) => {
      posts[activeIdx] = e.target.value;
      updatePreviewOnly();
      schedulePf();
      const counter = root.querySelector(".char-bar .mono");
      const limit = format === "post" ? 4000 : 280;
      if (counter) counter.textContent = `${posts[activeIdx].length} / ${limit}${format === "post" ? " (fold 280)" : ""}`;
      const fill = root.querySelector(".char-progress-wrap .meter-fill");
      if (fill) {
        const p = Math.min(100, Math.round((posts[activeIdx].length / limit) * 100));
        fill.style.width = `${p}%`;
        fill.className = `meter-fill ${posts[activeIdx].length > limit ? "is-danger" : (format === "post" && posts[activeIdx].length > 280 ? "is-warn" : "is-ok")}`;
      }
    });

    root.querySelector("#studio-main-input")?.addEventListener("keydown", (e) => {
      if (format === "thread" && e.altKey && e.key === "ArrowUp" && activeIdx > 0) {
        e.preventDefault();
        [posts[activeIdx - 1], posts[activeIdx]] = [posts[activeIdx], posts[activeIdx - 1]];
        activeIdx--;
        render();
      } else if (format === "thread" && e.altKey && e.key === "ArrowDown" && activeIdx < posts.length - 1) {
        e.preventDefault();
        [posts[activeIdx + 1], posts[activeIdx]] = [posts[activeIdx], posts[activeIdx + 1]];
        activeIdx++;
        render();
      }
    });

    root.querySelector("#studio-article-title")?.addEventListener("input", (e) => {
      articleTitle = e.target.value;
      updatePreviewOnly();
      schedulePf();
    });

    root.querySelector("#studio-article-body")?.addEventListener("input", (e) => {
      articleBody = e.target.value;
      updatePreviewOnly();
      schedulePf();
    });

    root.querySelector("#btn-insert-h1")?.addEventListener("click", () => {
      const ta = root.querySelector("#studio-article-body");
      if (!ta) return;
      const start = ta.selectionStart || articleBody.length;
      const insert = (start > 0 && articleBody[start - 1] !== "\n" ? "\n\n" : "") + "# Heading\n";
      articleBody = articleBody.slice(0, start) + insert + articleBody.slice(start);
      render();
    });

    root.querySelector("#btn-add-hop")?.addEventListener("click", () => {
      posts.push("");
      activeIdx = posts.length - 1;
      render();
    });

    root.querySelectorAll("[data-hop-idx]").forEach((node) => {
      const idx = Number(node.getAttribute("data-hop-idx"));
      node.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        activeIdx = idx;
        render();
      });
      node.addEventListener("dragstart", () => { dragIdx = idx; });
      node.addEventListener("dragover", (e) => { e.preventDefault(); node.classList.add("is-drag-over"); });
      node.addEventListener("dragleave", () => node.classList.remove("is-drag-over"));
      node.addEventListener("drop", (e) => {
        e.preventDefault();
        node.classList.remove("is-drag-over");
        if (dragIdx < 0 || dragIdx === idx) return;
        const [moved] = posts.splice(dragIdx, 1);
        posts.splice(idx, 0, moved);
        activeIdx = idx;
        dragIdx = -1;
        render();
      });
    });

    root.querySelectorAll("[data-hop-up]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-hop-up"));
        if (idx <= 0) return;
        [posts[idx - 1], posts[idx]] = [posts[idx], posts[idx - 1]];
        activeIdx = idx - 1;
        render();
      });
    });

    root.querySelectorAll("[data-hop-down]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-hop-down"));
        if (idx >= posts.length - 1) return;
        [posts[idx + 1], posts[idx]] = [posts[idx], posts[idx + 1]];
        activeIdx = idx + 1;
        render();
      });
    });

    root.querySelectorAll("[data-hop-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-hop-del"));
        if (posts.length <= 1) return;
        posts.splice(idx, 1);
        activeIdx = Math.max(0, Math.min(activeIdx, posts.length - 1));
        render();
      });
    });

    root.querySelector("#btn-studio-save")?.addEventListener("click", () => persistStudio("save"));
    root.querySelector("#btn-studio-queue")?.addEventListener("click", () => persistStudio("queue"));
    root.querySelector("#btn-studio-publish")?.addEventListener("click", () => persistStudio("now"));
  };

  on("studio:seed", (seed) => {
    if (!seed) return;
    format = seed.format || "post";
    store.studioFormat = format;
    if (format === "article") articleBody = String(seed.text || "");
    else { posts = [String(seed.text || "")]; activeIdx = 0; }
    linkedItemId = seed.itemId || "";
    render();
  });

  on("studio:save", () => { if (store.workspace === "studio") persistStudio("save"); });
  on("halt", () => render());

  render();
  return { refresh: () => render() };
}
