import { applyTheme, emit, setWorkspace, store } from "./store.js";
import { esc } from "./util.js";

export function openCommandPalette({ onLock, onToggleHalt, onToggleApprovals, onToggleOverride }) {
  const modal = document.getElementById("modal-root");
  if (!modal) return;

  const commands = [
    { id: "ws-engage", label: "Go to Engage (X / GitHub / HF / Metrics)", group: "Navigate", run: () => setWorkspace("engage") },
    { id: "ws-studio", label: "Go to Studio Composer", group: "Navigate", run: () => setWorkspace("studio") },
    { id: "ws-agent", label: "Go to Agent (Nod Co-Pilot)", group: "Navigate", run: () => setWorkspace("agent") },
    { id: "ws-ops", label: "Go to Operations (Fleet / Memory / Hunts)", group: "Navigate", run: () => setWorkspace("ops") },
    { id: "toggle-approvals", label: "Toggle Approvals & Timeline Drawer", group: "Actions", run: () => onToggleApprovals?.() },
    { id: "toggle-override", label: "Toggle Shaker After-Hours Override", group: "Safety", run: () => onToggleOverride?.() },
    { id: "toggle-halt", label: store.halted ? "Release HALT Kill-Switch" : "Engage HALT Kill-Switch", group: "Safety", run: () => onToggleHalt?.() },
    { id: "theme-obsidian", label: "Theme: Obsidian Carbon", group: "Theme", run: () => applyTheme("obsidian") },
    { id: "theme-slate", label: "Theme: Midnight Slate", group: "Theme", run: () => applyTheme("slate") },
    { id: "theme-graphite", label: "Theme: Warm Graphite", group: "Theme", run: () => applyTheme("graphite") },
    { id: "lock", label: "Lock Workbench (PIN Gate)", group: "Safety", run: () => onLock?.() },
    { id: "refresh-engage", label: "Refresh Current View", group: "Actions", run: () => emit("engage:refresh") }
  ];

  let query = "";
  let idx = 0;
  const close = () => { modal.hidden = true; modal.innerHTML = ""; };

  const draw = () => {
    const q = query.trim().toLowerCase();
    const list = q ? commands.filter((c) => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q)) : commands;
    if (idx >= list.length) idx = 0;

    modal.hidden = false;
    modal.innerHTML = `
      <div class="modal-dialog" role="dialog" aria-modal="true" aria-label="Command palette">
        <div class="modal-head" style="padding:10px 12px;">
          <input id="palette-input" class="input" type="text" placeholder="Type a command or workspace..." value="${esc(query)}" autofocus>
        </div>
        <div class="modal-body" style="padding:8px;">
          ${list.length ? list.map((c, i) => `
            <button type="button" class="palette-item ${i === idx ? "is-active" : ""}" data-cmd-idx="${i}">
              <span>${esc(c.label)}</span>
              <span class="chip">${esc(c.group)}</span>
            </button>
          `).join("") : `<div class="muted" style="padding:12px;text-align:center;">No matching commands.</div>`}
        </div>
      </div>
    `;

    const inp = modal.querySelector("#palette-input");
    inp?.focus();
    inp?.setSelectionRange(query.length, query.length);
    inp?.addEventListener("input", (e) => { query = e.target.value; idx = 0; draw(); });
    inp?.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); close(); }
      else if (e.key === "ArrowDown") { e.preventDefault(); idx = (idx + 1) % Math.max(1, list.length); draw(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); idx = (idx - 1 + Math.max(1, list.length)) % Math.max(1, list.length); draw(); }
      else if (e.key === "Enter" && list[idx]) { e.preventDefault(); close(); list[idx].run(); }
    });
    modal.querySelectorAll("[data-cmd-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = list[Number(btn.getAttribute("data-cmd-idx"))];
        close();
        picked?.run();
      });
    });
    modal.onclick = (e) => { if (e.target === modal) close(); };
  };
  draw();
}
