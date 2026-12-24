import { api } from "./api.js";
import { emit, on, store } from "./store.js";
import { esc, relTime, toast } from "./util.js";

export function initApprovalsDrawer(drawerEl) {
  let activeTab = "queue";

  const render = async () => {
    if (!store.authenticated) return;
    const [commsRes, nodRes, tlRes] = await Promise.all([
      api("/api/comms"),
      api("/api/nod/approvals"),
      api("/api/timeline?limit=30")
    ]);

    const comms = (commsRes.ok && Array.isArray(commsRes.data?.items)) ? commsRes.data.items.filter((x) => !["APPROVED", "DISMISSED", "SENT"].includes(String(x.status || "").toUpperCase())) : [];
    const nodRaw = nodRes.ok && nodRes.data ? nodRes.data : {};
    const nodItems = Array.isArray(nodRaw.approvals) ? nodRaw.approvals : (Array.isArray(nodRaw.items) ? nodRaw.items : (Array.isArray(nodRaw) ? nodRaw : []));
    const timeline = (tlRes.ok && Array.isArray(tlRes.data?.items)) ? tlRes.data.items : [];

    const total = comms.length + nodItems.length;
    store.approvalsCount = total;
    emit("approvals:count", total);

    drawerEl.innerHTML = `
      <div class="drawer-head">
        <div class="row">
          <strong>Approvals &amp; Timeline</strong>
          <span class="chip ${total ? "chip-accent" : ""} mono">${total}</span>
        </div>
        <button type="button" class="icon-btn" id="btn-drawer-close" aria-label="Close drawer">x</button>
      </div>
      <div style="padding:8px 12px;border-bottom:1px solid var(--border-subtle);">
        <div class="pill-group" style="width:100%;">
          <button type="button" class="pill-btn ${activeTab === "queue" ? "is-active" : ""}" style="flex:1;justify-content:center;" data-dr-tab="queue">Waiting (${total})</button>
          <button type="button" class="pill-btn ${activeTab === "timeline" ? "is-active" : ""}" style="flex:1;justify-content:center;" data-dr-tab="timeline">Timeline</button>
        </div>
      </div>
      <div class="drawer-body">
        ${activeTab === "queue" ? `
          ${!total ? `<div class="empty-state"><strong>Queue clear</strong>No items waiting for operator approval.</div>` : ""}
          ${nodItems.map((n) => {
            const id = n.id || n.approval_id || "";
            return `
              <div class="card stack-sm">
                <div class="row-between">
                  <span class="chip chip-info">Nod Tool</span>
                  <span class="muted mono" style="font-size:11px;">${esc(relTime(n.created_at || ""))}</span>
                </div>
                <strong>${esc(n.tool_name || n.title || n.action || "Approval request")}</strong>
                <div class="muted" style="font-size:12px;">${esc(n.summary || n.reason || n.description || "")}</div>
                <div class="row">
                  <button type="button" class="btn btn-sm btn-ok" data-nod-act="approve" data-nod-id="${esc(id)}" ${store.halted ? "disabled" : ""}>Approve</button>
                  <button type="button" class="btn btn-sm btn-danger" data-nod-act="reject" data-nod-id="${esc(id)}">Reject</button>
                </div>
              </div>
            `;
          }).join("")}
          ${comms.map((c) => `
            <div class="card stack-sm">
              <div class="row-between">
                <span class="chip chip-accent">${esc(String(c.platform || "draft").toUpperCase())}</span>
                <span class="chip">${esc(c.status || "PENDING")}</span>
              </div>
              <div style="font-size:12px;white-space:pre-wrap;">${esc(c.draft_text || c.source_body || "")}</div>
              <div class="row">
                <button type="button" class="btn btn-sm btn-ok" data-comms-act="approve" data-comms-id="${esc(c.id)}" ${store.halted ? "disabled" : ""}>Approve</button>
                <button type="button" class="btn btn-sm" data-comms-act="hold" data-comms-id="${esc(c.id)}">Hold</button>
                <button type="button" class="btn btn-sm btn-ghost" data-comms-act="dismiss" data-comms-id="${esc(c.id)}">Dismiss</button>
              </div>
            </div>
          `).join("")}
        ` : `
          ${timeline.length ? timeline.map((t) => `
            <div class="card" style="padding:8px 10px;">
              <div class="row-between">
                <strong style="font-size:11px;" class="mono">${esc(t.event || t.action || t.type || "EVENT")}</strong>
                <span class="muted mono" style="font-size:10px;">${esc(relTime(t.created_at || t.timestamp || ""))}</span>
              </div>
              <div class="secondary" style="font-size:12px;margin-top:3px;">${esc(t.detail || t.message || t.summary || "")}</div>
            </div>
          `).join("") : `<div class="muted" style="font-size:12px;">No timeline entries recorded yet.</div>`}
        `}
      </div>
    `;

    drawerEl.querySelector("#btn-drawer-close")?.addEventListener("click", () => {
      store.drawerOpen = false;
      drawerEl.hidden = true;
    });
    drawerEl.querySelectorAll("[data-dr-tab]").forEach((btn) => {
      btn.addEventListener("click", () => { activeTab = btn.getAttribute("data-dr-tab"); render(); });
    });
    drawerEl.querySelectorAll("[data-nod-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-nod-id");
        const act = btn.getAttribute("data-nod-act");
        const res = await api(`/api/nod/approvals/${encodeURIComponent(id)}/decide`, { method: "POST", body: { decision: act, approved: act === "approve" } });
        if (!res.ok) toast(res.data?.message || "Approval action failed", "danger");
        else { toast(`Nod request ${act}d`, "ok"); render(); }
      });
    });
    drawerEl.querySelectorAll("[data-comms-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-comms-id");
        const act = btn.getAttribute("data-comms-act");
        const res = await api(`/api/comms/${encodeURIComponent(id)}/${act}`, { method: "POST", body: {} });
        if (!res.ok) toast(res.data?.message || "Action failed", "danger");
        else { toast(`Item ${act}d`, "ok"); render(); }
      });
    });
  };

  on("approvals:refresh", () => render());
  on("halt", () => { if (!drawerEl.hidden) render(); });
  return { refresh: render };
}
