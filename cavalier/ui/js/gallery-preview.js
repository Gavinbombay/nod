import { getPersona, personaInitials } from "/js/persona-store.js?v=101";
/* Cavalier MFD: Studio X Preview + 16:9 Media & Chart Gallery (v25 REQ-14)
 * Live dark-mode X post / thread preview (preview only) and the 16:9 media gallery.
 * Writes go to save-reply (draft) only. Nothing here queues, approves or posts.
 *
 * v29 REQ-18: extracted verbatim from app.js into a zero-build ES module. app.js stays the
 * coordinator: it calls createGalleryPreview(ctx) once with the shared state, the F0 telemetry hooks and
 * the cross-bay helpers it owns, then uses the returned functions under their original names.
 * Every DOM id, data-* hook and toast string is unchanged.
 */
export function createGalleryPreview(ctx) {
  const {
    state, $, esc, api, showToast, mediaUrlForPath, parseThreadMeta, studioDraftItems, draftBody,
    queueWorkbenchPreflight, openAbCompare,
  } = ctx;

  /* ============================================================
   * v25 REQ-14: Creator-grade Studio workbench
   * X Preview (live, preview only), 16:9 Media & Chart Gallery, Split A/B Comparator.
   * Nothing here queues, approves, or posts. Writes go to the local editor or save-reply (draft) only.
   * ============================================================ */
  const RATIO_16_9 = 16 / 9;
  const X_LIMIT = 280;
  const X_WARN_AT = 250;
  try { state.studioPreviewOpen = localStorage.getItem("cavalier.studioPreview") === "1"; } catch (_) { state.studioPreviewOpen = false; }
  state.studioActiveId = null;

  function studioSlot(id) {
    const wb = $("social-workbench");
    if (!wb || !id) return { node: null, ta: null, sel: null };
    return {
      node: wb.querySelector(`.thread-node[data-node-id="${CSS.escape(id)}"]`),
      ta: wb.querySelector(`[data-node-text="${CSS.escape(id)}"]`),
      sel: wb.querySelector(`[data-node-media="${CSS.escape(id)}"]`),
    };
  }

  function studioActiveItem() {
    return studioDraftItems().find((i) => i.id === state.studioActiveId) || null;
  }

  function studioToolsHtml() {
    const n = (state.socialMedia || []).length;
    return `<div class="studio-tools-row" role="toolbar" aria-label="Studio tools">
      <button type="button" id="btn-studio-preview" class="hw-btn hw-btn-sm studio-tool-btn" aria-pressed="${state.studioPreviewOpen ? "true" : "false"}" aria-controls="xpv-wrap" title="Live dark-mode X preview (preview only)">Preview</button>
      <button type="button" id="btn-studio-gallery" class="hw-btn hw-btn-sm studio-tool-btn" title="Media &amp; Chart Gallery: attach 1 single 16:9 image to the active post">Gallery <span class="studio-tool-badge mono" id="studio-gallery-count">${n}</span></button>
      <button type="button" id="btn-studio-compare" class="hw-btn hw-btn-sm studio-tool-btn" title="Split A/B comparator for the active post">Compare A/B</button>
      <span class="studio-tools-target mono muted" id="studio-tools-target"></span>
    </div>`;
  }

  function updateStudioToolsTarget(group) {
    const el = $("studio-tools-target");
    if (!el || !group) return;
    const idx = group.posts.findIndex((p) => p.item.id === state.studioActiveId);
    el.textContent = idx >= 0 ? `Active slot: Post ${idx + 1} of ${group.posts.length}` : "";
  }

  function setStudioActiveSlot(id, group) {
    if (!id || id === state.studioActiveId) return;
    state.studioActiveId = id;
    const wb = $("social-workbench");
    if (wb) {
      wb.querySelectorAll(".thread-node").forEach((n) => n.classList.toggle("is-active-slot", n.getAttribute("data-node-id") === id));
    }
    updateStudioToolsTarget(group);
    renderXPreview();
    if (galleryIsOpen()) renderStudioGallery();
  }

  function bindStudioTools(wbEl, group) {
    updateStudioToolsTarget(group);
    const pick = (e) => {
      const node = e.target && e.target.closest ? e.target.closest(".thread-node[data-node-id]") : null;
      if (node) setStudioActiveSlot(node.getAttribute("data-node-id"), group);
    };
    wbEl.addEventListener("focusin", pick);
    wbEl.addEventListener("pointerdown", pick);
    wbEl.querySelectorAll("[data-node-media]").forEach((sel) => sel.addEventListener("input", queueXPreview));
    const pv = $("btn-studio-preview");
    if (pv) {
      pv.addEventListener("click", () => {
        state.studioPreviewOpen = !state.studioPreviewOpen;
        try { localStorage.setItem("cavalier.studioPreview", state.studioPreviewOpen ? "1" : "0"); } catch (_) {}
        pv.setAttribute("aria-pressed", String(state.studioPreviewOpen));
        const wrap = $("xpv-wrap");
        if (wrap) wrap.classList.toggle("hidden", !state.studioPreviewOpen);
        renderXPreview();
      });
    }
    const gb = $("btn-studio-gallery");
    if (gb) gb.addEventListener("click", () => openStudioGallery());
    const cb = $("btn-studio-compare");
    if (cb) cb.addEventListener("click", () => openAbCompare());
    renderXPreview();
  }

  /* ---------- 1. Live X post / thread preview ---------- */
  let xpvRaf = 0;
  function queueXPreview() {
    if (!state.studioPreviewOpen || xpvRaf) return;
    xpvRaf = requestAnimationFrame(() => { xpvRaf = 0; renderXPreview(); });
  }

  function xRichText(text) {
    const re = /(https?:\/\/[^\s<>"']+|(?:^|(?<=[^\w@]))@[A-Za-z0-9_]{1,15}|(?:^|(?<=[^\w#]))#[A-Za-z0-9_]+)/g;
    const raw = String(text || "");
    let out = "";
    let last = 0;
    let m;
    while ((m = re.exec(raw)) !== null) {
      out += esc(raw.slice(last, m.index));
      const tok = m[0];
      const isUrl = /^https?:/i.test(tok);
      out += `<span class="xpv-link${isUrl ? " is-url" : ""}">${esc(isUrl && tok.length > 34 ? tok.replace(/^https?:\/\//i, "").slice(0, 30) + "..." : tok)}</span>`;
      last = m.index + tok.length;
    }
    out += esc(raw.slice(last));
    return out;
  }

  function xMeterHtml(n) {
    const cls = n > X_LIMIT ? "is-over" : n >= X_WARN_AT ? "is-near" : "";
    const pct = Math.min(100, Math.round((n / X_LIMIT) * 100));
    return `<span class="xpv-meter mono ${cls}" title="Characters vs the 280 single-post budget"><span class="xpv-meter-bar"><span style="width:${pct}%"></span></span>${n} / ${X_LIMIT}</span>`;
  }

  function renderXPreview() {
    const wrap = $("xpv-wrap");
    if (!wrap || !state.studioPreviewOpen) return;
    const wb = $("social-workbench");
    const nodes = wb ? Array.from(wb.querySelectorAll(".thread-node[data-node-id]")) : [];
    if (!nodes.length) { wrap.innerHTML = ""; return; }
    const isThread = nodes.length > 1;
    const posts = nodes.map((node, i) => {
      const id = node.getAttribute("data-node-id");
      const { ta, sel } = studioSlot(id);
      const text = ta ? ta.value : "";
      const mUrl = sel && sel.value ? mediaUrlForPath(sel.value) : "";
      const cur = id === state.studioActiveId;
      const last = i === nodes.length - 1;
      return `<article class="xpv-post${cur && isThread ? " is-current" : ""}${isThread && !last ? " has-next" : ""}" data-xpv-id="${esc(id)}">
        <div class="xpv-gutter">
          <span class="xpv-avatar" aria-hidden="true"><span class="xpv-avatar-mono">${esc(personaInitials())}</span><img src="/cavalier-hero.jpg" alt="" loading="lazy" decoding="async"></span>
          ${isThread && !last ? `<span class="xpv-connector" aria-hidden="true"></span>` : ""}
        </div>
        <div class="xpv-main">
          <header class="xpv-head">
            <strong class="xpv-name">${esc(getPersona().display_name || "Operator")}</strong>
            <span class="xpv-handle">${esc(getPersona().handle || "@operator")}</span>
            <span class="xpv-dot" aria-hidden="true">&middot;</span>
            <span class="xpv-time">Now</span>
            ${isThread ? `<span class="xpv-slot mono">${i + 1}/${nodes.length}</span>` : ""}
          </header>
          <div class="xpv-body">${text.trim() ? xRichText(text) : `<span class="xpv-empty">Empty post</span>`}</div>
          ${mUrl ? `<div class="xpv-media"><img src="${esc(mUrl)}" alt="Attached 16:9 image" loading="lazy" decoding="async"></div>` : ""}
          <footer class="xpv-foot">${xMeterHtml(text.length)}</footer>
        </div>
      </article>`;
    }).join("");
    wrap.innerHTML = `<div class="xpv-card">
      <div class="xpv-card-head mono"><span>X Preview${isThread ? ` · thread of ${nodes.length}` : ""}</span><span class="xpv-badge">Preview only · nothing posts</span></div>
      <div class="xpv-stack">${posts}</div>
    </div>`;
    wrap.querySelectorAll("[data-xpv-id]").forEach((art) => {
      art.addEventListener("click", () => {
        const id = art.getAttribute("data-xpv-id");
        const { ta } = studioSlot(id);
        if (ta) ta.focus({ preventScroll: false });
      });
    });
  }

  /* ---------- 2. 16:9 Media & Chart Gallery ---------- */
  const gallery = { filter: "", dims: {}, loading: false };

  function galleryIsOpen() {
    const el = $("studio-gallery");
    return Boolean(el && !el.classList.contains("hidden"));
  }

  function aspectPill(d) {
    if (!d) return `<span class="pill mono pill-muted gal-aspect">Measuring</span>`;
    if (!d.w || !d.h) return `<span class="pill mono pill-amber gal-aspect">Unreadable</span>`;
    const r = d.w / d.h;
    const off = Math.abs(r - RATIO_16_9) / RATIO_16_9;
    return off <= 0.05
      ? `<span class="pill mono pill-sage gal-aspect" title="Ratio ${r.toFixed(3)}:1">16:9</span>`
      : `<span class="pill mono pill-amber gal-aspect" title="Ratio ${r.toFixed(3)}:1, ${Math.round(off * 100)}% off 16:9. X will crop it.">Not 16:9 (${r.toFixed(2)}:1)</span>`;
  }

  async function refreshGalleryMedia() {
    gallery.loading = true;
    renderStudioGallery();
    const res = await api("/api/social/media");
    gallery.loading = false;
    if (res.ok && res.data && Array.isArray(res.data.files)) state.socialMedia = res.data.files;
    else showToast("Could not load the media library.", true);
    const badge = $("studio-gallery-count");
    if (badge) badge.textContent = String((state.socialMedia || []).length);
    renderStudioGallery();
  }

  function openStudioGallery() {
    const el = $("studio-gallery");
    if (!el) return;
    el.classList.remove("hidden");
    const q = $("gal-search");
    if (q) { q.value = gallery.filter; q.focus(); }
    refreshGalleryMedia();
  }

  function closeStudioGallery() {
    const el = $("studio-gallery");
    if (!el || el.classList.contains("hidden")) return false;
    el.classList.add("hidden");
    const b = $("btn-studio-gallery");
    if (b) b.focus();
    return true;
  }

  function renderStudioGallery() {
    const grid = $("gal-grid");
    if (!grid) return;
    const it = studioActiveItem();
    const target = $("gal-target");
    if (target) {
      if (it) {
        const meta = parseThreadMeta(it);
        const cur = it.media_path ? String(it.media_path).split("/").pop() : "";
        target.textContent = `Attaching to ${meta.key}${meta.total > 1 ? ` (${meta.index}/${meta.total})` : ""}${cur ? ` · current image: ${cur}` : " · no image yet"}`;
      } else {
        target.textContent = "Pick a Studio post first. 1 single 16:9 image per X post.";
      }
    }
    const files = state.socialMedia || [];
    const q = gallery.filter.trim().toLowerCase();
    const shown = q ? files.filter((f) => String(f.name).toLowerCase().includes(q)) : files;
    const cnt = $("gal-count");
    if (cnt) cnt.textContent = q ? `${shown.length} of ${files.length}` : `${files.length} file${files.length === 1 ? "" : "s"}`;
    if (gallery.loading && !files.length) {
      grid.innerHTML = `<div class="gal-empty mono">Loading media library...</div>`;
      return;
    }
    if (!shown.length) {
      grid.innerHTML = `<div class="gal-empty mono">${files.length ? "No filenames match that filter." : "No PNG/JPG charts or slides in the library yet. Drop one on a post or use Upload."}</div>`;
      return;
    }
    grid.innerHTML = shown.map((f) => {
      const url = f.url || mediaUrlForPath(f.path);
      const attachedHere = Boolean(it && it.media_path === f.path);
      const label = !it ? "Attach" : attachedHere ? "Attached" : it.media_path ? "Replace" : "Attach";
      const d = gallery.dims[f.name];
      return `<figure class="gal-card${attachedHere ? " is-attached" : ""}">
        <div class="gal-frame">${attachedHere ? `<span class="gal-attached-tag mono">Attached</span>` : ""}<img class="gal-thumb" src="${esc(url)}" alt="${esc(f.name)}" width="320" height="180" loading="lazy" decoding="async" data-gal-img="${esc(f.name)}" data-gal-path="${esc(f.path)}"></div>
        <figcaption class="gal-meta">
          <span class="gal-name mono" title="${esc(f.name)}">${esc(f.name)}</span>
          <span class="gal-row">
            <span class="gal-dims mono" data-gal-dims="${esc(f.name)}">${d && d.w ? `${d.w}x${d.h}` : "..."}</span>
            <span data-gal-aspect="${esc(f.name)}">${aspectPill(d)}</span>
          </span>
          <button type="button" class="hw-btn hw-btn-sm ${attachedHere ? "" : "hw-btn-primary"} gal-attach" data-gal-attach="${esc(f.path)}" ${!it || attachedHere ? "disabled" : ""}>${label}</button>
        </figcaption>
      </figure>`;
    }).join("");
    grid.querySelectorAll("[data-gal-img]").forEach((img) => {
      const name = img.getAttribute("data-gal-img");
      const paint = () => {
        const d = { w: img.naturalWidth, h: img.naturalHeight };
        gallery.dims[name] = d;
        img.classList.toggle("is-loaded", d.w > 0);
        img.classList.toggle("is-broken", !d.w);
        if (img.parentElement) img.parentElement.classList.toggle("is-broken", !d.w);
        const dimEl = grid.querySelector(`[data-gal-dims="${CSS.escape(name)}"]`);
        const aspEl = grid.querySelector(`[data-gal-aspect="${CSS.escape(name)}"]`);
        if (dimEl) dimEl.textContent = d.w ? `${d.w}x${d.h}` : "?";
        if (aspEl) aspEl.innerHTML = aspectPill(d);
      };
      if (img.complete && img.naturalWidth) paint();
      else {
        img.addEventListener("load", paint, { once: true });
        img.addEventListener("error", () => { gallery.dims[name] = { w: 0, h: 0 }; paint(); }, { once: true });
      }
    });
    grid.querySelectorAll("[data-gal-attach]").forEach((btn) => {
      btn.addEventListener("click", () => galleryAttach(btn.getAttribute("data-gal-attach"), btn));
    });
  }

  async function galleryAttach(mediaPath, btn) {
    const it = studioActiveItem();
    if (!it || !mediaPath) { showToast("Pick a Studio post first.", true); return false; }
    const { node, ta, sel } = studioSlot(it.id);
    const text = ta ? ta.value : draftBody(it);
    const replacing = Boolean(it.media_path);
    if (btn) { btn.disabled = true; btn.textContent = replacing ? "Replacing..." : "Attaching..."; }
    const res = await api(`/api/social/${encodeURIComponent(it.id)}/save-reply`, {
      method: "POST",
      body: { user_reply: text, media_path: mediaPath },
    });
    if (!res.ok) {
      showToast((res.data && res.data.message) || "Attach failed", true);
      renderStudioGallery();
      return false;
    }
    // Swap in place so unsaved edits in other thread slots survive (no full re-render).
    it.media_path = mediaPath;
    if (ta && it.user_reply !== text) it.user_reply = text;
    if (sel) {
      if (!Array.from(sel.options).some((o) => o.value === mediaPath)) {
        const o = document.createElement("option");
        o.value = mediaPath;
        o.textContent = mediaPath.split("/").pop();
        sel.appendChild(o);
      }
      sel.value = mediaPath;
    }
    if (node) {
      const url = mediaUrlForPath(mediaPath);
      let img = node.querySelector(".studio-media-preview");
      if (!img) {
        img = document.createElement("img");
        img.className = "studio-media-preview";
        const ctr = node.querySelector(".studio-media-controls");
        if (ctr) ctr.insertAdjacentElement("afterend", img);
      }
      img.alt = "Attached 16:9 preview";
      img.src = url;
    }
    const name = mediaPath.split("/").pop();
    showToast(`${replacing ? "Replaced image with" : "Attached"} ${name}. Draft saved, nothing posted.`);
    queueWorkbenchPreflight();
    renderXPreview();
    renderStudioGallery();
    return true;
  }

  /* Gallery overlay wiring (split out of the v25 bindStudioV25Overlays). */
  function bindGalleryOverlay() {
    const gal = $("studio-gallery");
    if (!gal) return;
    gal.addEventListener("mousedown", (e) => { if (e.target === gal) { e.preventDefault(); closeStudioGallery(); } });
    gal.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeStudioGallery(); } });
    $("gal-search").addEventListener("input", (e) => { gallery.filter = e.target.value; renderStudioGallery(); });
    $("btn-gal-refresh").addEventListener("click", () => refreshGalleryMedia());
    $("btn-gal-close").addEventListener("click", () => closeStudioGallery());
  }

  return {
    gallery, studioSlot, studioActiveItem, studioToolsHtml, bindStudioTools, queueXPreview,
    renderXPreview, xMeterHtml, openStudioGallery, closeStudioGallery, refreshGalleryMedia,
    renderStudioGallery, galleryIsOpen, bindGalleryOverlay, galleryAttach,
  };
}
