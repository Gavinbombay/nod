import { api } from "./api.js";
import { detectVideo, esc, safeMediaUrl, toast } from "./util.js";

export function openLightbox({ url, name, aspectLabel }) {
  const modal = document.getElementById("modal-root");
  if (!modal) return;
  const safe = safeMediaUrl(url);
  if (!safe) return;
  const isVid = detectVideo(name || safe);
  modal.hidden = false;
  modal.innerHTML = `
    <div class="modal-dialog modal-dialog-wide" role="dialog" aria-modal="true" aria-label="Media preview">
      <div class="modal-head">
        <div class="row">
          <strong class="truncate">${esc(name || "Media")}</strong>
          ${aspectLabel ? `<span class="chip">${esc(aspectLabel)}</span>` : ""}
        </div>
        <button type="button" class="icon-btn" data-close-modal aria-label="Close">x</button>
      </div>
      <div class="modal-body" style="text-align:center;">
        ${isVid
          ? `<video src="${esc(safe)}" controls style="max-width:100%;max-height:60vh;border-radius:8px;"></video>`
          : `<img src="${esc(safe)}" alt="${esc(name || "Preview")}" style="max-width:100%;max-height:60vh;border-radius:8px;">`}
      </div>
    </div>
  `;
  const close = () => { modal.hidden = true; modal.innerHTML = ""; };
  modal.querySelector("[data-close-modal]")?.addEventListener("click", close);
  modal.onclick = (e) => { if (e.target === modal) close(); };
}

export async function loadMediaList() {
  const res = await api("/api/social/media");
  if (!res.ok || !res.data) return [];
  const items = Array.isArray(res.data.items) ? res.data.items : (Array.isArray(res.data.files) ? res.data.files : []);
  return items.map((m) => {
    const name = m.name || m.filename || "";
    const url = safeMediaUrl(m.url || (name ? `/api/social/media/${encodeURIComponent(name)}` : ""));
    return { name, url, path: m.path || name, size: m.size || 0, aspect: m.aspect || "" };
  }).filter((m) => m.url);
}

export async function renderMediaGallery(container, { selectedPath = "", mode = "post", onSelect }) {
  container.innerHTML = `<div class="muted">Loading media library...</div>`;
  const items = await loadMediaList();

  const render = (list) => {
    container.innerHTML = `
      <div class="stack-sm">
        <div class="row-between">
          <div class="row">
            <span class="chip chip-accent">Rule: max 1 image per X post</span>
            ${mode === "article" ? `<span class="chip chip-info">Cover slot: 5:2 (1500x600)</span>` : ""}
          </div>
          <label class="btn btn-sm">
            Upload Media
            <input type="file" accept="image/*,video/mp4,video/webm" hidden data-media-upload>
          </label>
        </div>
        ${list.length ? `
          <div class="media-grid">
            ${list.map((m) => {
              const selected = selectedPath && (selectedPath === m.path || selectedPath.endsWith("/" + m.name));
              const isVid = detectVideo(m.name);
              const aspectBadge = m.aspect || (mode === "article" ? "5:2" : "16:9");
              return `
                <div class="media-tile ${selected ? "is-selected" : ""} ${mode === "article" ? "is-cover" : ""}">
                  ${isVid
                    ? `<video class="media-thumb" src="${esc(m.url)}" muted preload="metadata"></video>`
                    : `<img class="media-thumb" src="${esc(m.url)}" alt="${esc(m.name)}" loading="lazy">`}
                  <div class="media-meta">
                    <span class="truncate" title="${esc(m.name)}">${esc(m.name)}</span>
                    <span class="chip">${esc(aspectBadge)}</span>
                  </div>
                  <div class="row" style="padding:0 8px 8px;">
                    <button type="button" class="btn btn-sm ${selected ? "btn-primary" : ""}" data-media-pick="${esc(m.name)}">${selected ? "Attached" : "Attach"}</button>
                    <button type="button" class="btn btn-sm btn-ghost" data-media-zoom="${esc(m.name)}">View</button>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
        ` : `<div class="empty-state"><strong>No media uploaded yet</strong>Upload a 16:9 image, 5:2 article cover, or .mp4 clip.</div>`}
      </div>
    `;

    container.querySelectorAll("[data-media-pick]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const name = btn.getAttribute("data-media-pick");
        const found = list.find((x) => x.name === name);
        if (found) onSelect?.(found);
      });
    });

    container.querySelectorAll("[data-media-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const name = btn.getAttribute("data-media-zoom");
        const found = list.find((x) => x.name === name);
        if (found) openLightbox({ url: found.url, name: found.name, aspectLabel: found.aspect || (mode === "article" ? "5:2" : "16:9") });
      });
    });

    container.querySelector("[data-media-upload]")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const safeName = String(file.name || "upload.bin").replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^\.+/, "");
      const up = await api("/api/social/media/upload", {
        method: "POST",
        headers: {
          "X-Filename": safeName || "upload.bin",
          "Content-Type": file.type || "application/octet-stream"
        },
        body: file,
        timeoutMs: 60000
      });
      if (!up.ok) {
        toast(up.data?.message || "Upload failed", "danger");
        return;
      }
      toast("Media uploaded", "ok");
      const fresh = await loadMediaList();
      render(fresh);
      if (up.data?.name || up.data?.path) {
        const found = fresh.find((x) => x.name === up.data.name) || {
          name: up.data.name || file.name,
          path: up.data.path || up.data.name,
          url: safeMediaUrl(up.data.url || "")
        };
        if (found.url) onSelect?.(found);
      }
    });
  };

  render(items);
}
