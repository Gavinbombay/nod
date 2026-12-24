import { emit, store } from "./store.js";
import { esc } from "./util.js";

const SHORTCUTS = [
  ["Cmd/Ctrl + K", "Open command palette"],
  ["Cmd/Ctrl + S", "Save draft in Studio"],
  ["B", "Collapse or expand navigation rail"],
  ["J / K", "Next / previous item in Engage X stream"],
  ["P", "Pass current item in Engage X stream"],
  ["E", "Focus inline reply composer"],
  ["Alt + Arrow", "Reorder active thread hop in Studio"],
  ["?", "Open keyboard shortcuts sheet"],
  ["Escape", "Close modal or command palette"]
];

export function openShortcutsModal() {
  const modal = document.getElementById("modal-root");
  if (!modal) return;
  modal.hidden = false;
  modal.innerHTML = `
    <div class="modal-dialog" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts">
      <div class="modal-head">
        <strong>Keyboard Shortcuts</strong>
        <button type="button" class="icon-btn" data-close-modal aria-label="Close">x</button>
      </div>
      <div class="modal-body stack-sm">
        ${SHORTCUTS.map(([k, d]) => `
          <div class="row-between" style="padding:6px 0;border-bottom:1px solid var(--border-subtle);">
            <span class="secondary">${esc(d)}</span>
            <kbd class="kbd">${esc(k)}</kbd>
          </div>
        `).join("")}
      </div>
    </div>
  `;
  const close = () => { modal.hidden = true; modal.innerHTML = ""; };
  modal.querySelector("[data-close-modal]")?.addEventListener("click", close);
  modal.onclick = (e) => { if (e.target === modal) close(); };
}

export function bindGlobalShortcuts({ onPalette, onToggleRail }) {
  document.addEventListener("keydown", (e) => {
    const mod = e.metaKey || e.ctrlKey;
    const tag = (e.target?.tagName || "").toLowerCase();
    const editing = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;

    if (e.key === "Escape") {
      const modal = document.getElementById("modal-root");
      if (modal && !modal.hidden) { modal.hidden = true; modal.innerHTML = ""; }
      return;
    }

    if (mod && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (store.authenticated) onPalette?.();
      return;
    }

    if (mod && e.key.toLowerCase() === "s") {
      if (store.authenticated && store.workspace === "studio") {
        e.preventDefault();
        emit("studio:save");
      }
      return;
    }

    if (!store.authenticated || editing || mod || e.altKey) return;

    const k = e.key.toLowerCase();
    if (e.key === "?") { e.preventDefault(); openShortcutsModal(); }
    else if (k === "b") { e.preventDefault(); onToggleRail?.(); }
    else if (store.workspace === "engage" && (k === "j" || k === "k" || k === "p" || k === "e")) {
      e.preventDefault();
      emit("key:engage", k);
    }
  });
}
