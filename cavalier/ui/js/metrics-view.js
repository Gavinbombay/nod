import { api } from "./api.js";
import { store, updatePersonaFromData } from "./store.js";
import { esc, fmtDelta, fmtNum, relTime, toast } from "./util.js";

function metricValueCell(val) {
  if (val === null || val === undefined || val === "" || val === "unavailable") {
    return `<span class="chip chip-warn">unavailable</span>`;
  }
  return `<span class="mono">${esc(fmtNum(val))}</span>`;
}

function deltaBadge(val) {
  if (val === null || val === undefined || val === "" || val === "unavailable") {
    return `<span class="muted mono">unavailable</span>`;
  }
  const n = Number(val);
  if (!Number.isFinite(n) || n === 0) return `<span class="muted mono">0</span>`;
  const cls = n > 0 ? "chip-ok" : "chip-danger";
  return `<span class="chip ${cls} mono">${esc(fmtDelta(n))}</span>`;
}

export async function renderMetricsView(container) {
  container.innerHTML = `<div class="muted">Loading metrics and playbook...</div>`;

  const [mRes, pbRes] = await Promise.all([
    api("/api/social/metrics"),
    api("/api/social/playbook")
  ]);

  if (pbRes.ok && pbRes.data) {
    store.playbook = pbRes.data;
    updatePersonaFromData(store.status, pbRes.data);
  }

  const metrics = (mRes.ok && mRes.data) ? mRes.data : {};
  const snapshots = Array.isArray(metrics.snapshots) ? metrics.snapshots : (Array.isArray(metrics.history) ? metrics.history : []);
  const latest = metrics.latest || snapshots[0] || {};
  const deltas = metrics.deltas || {};
  const alerts = Array.isArray(metrics.milestone_alerts) ? metrics.milestone_alerts : [];
  const pb = store.playbook || {};
  const receipts = Array.isArray(pb.receipts) ? pb.receipts : [];
  const repeatTargets = store.persona.repeatTargets || [];
  const voiceRules = Array.isArray(pb.voice_rules) ? pb.voice_rules : [];
  const linkCap = Number(pb.link_drop_cap || 2);
  const linkCounts = pb.link_drop_counts || {};
  const linkUsed = Number(linkCounts.today ?? linkCounts.used ?? 0);
  const linkPct = Math.min(100, Math.round((linkUsed / Math.max(1, linkCap)) * 100));

  const xFollowers = latest.x_followers ?? latest.x?.followers ?? "unavailable";
  const ghStars = latest.github_stars ?? latest.github?.stars ?? "unavailable";
  const hfDownloads = latest.hf_downloads ?? latest.hf?.downloads ?? "unavailable";
  const shippedTotal = store.badges?.shipped ?? latest.shipped_count ?? 0;

  container.innerHTML = `
    <div class="stack">
      ${alerts.length ? `
        <div class="panel panel-tight" style="border-color:var(--accent-border);background:var(--accent-soft);">
          <div class="panel-head" style="margin-bottom:6px;">
            <strong style="color:var(--accent-bright);">Milestone Alerts</strong>
            <span class="chip chip-accent">${alerts.length}</span>
          </div>
          <div class="stack-sm">
            ${alerts.map((a) => `<div class="secondary">${esc(typeof a === "string" ? a : (a.message || a.label || JSON.stringify(a)))}</div>`).join("")}
          </div>
        </div>
      ` : ""}

      <div class="row-between">
        <div>
          <h2 class="panel-title" style="font-size:15px;">Quiet Daily Metrics</h2>
          <div class="muted" style="font-size:12px;">Read-only public snapshots. Missing values stay honestly marked unavailable.</div>
        </div>
        <div class="row">
          <button type="button" class="btn btn-sm" id="btn-metrics-export">Export Log</button>
          <button type="button" class="btn btn-sm btn-primary" id="btn-metrics-snapshot" ${store.halted ? "disabled" : ""}>Take Snapshot</button>
        </div>
      </div>

      <div class="grid-4">
        <div class="kpi-card">
          <div class="kpi-label">X Followers</div>
          <div class="kpi-val">${xFollowers === "unavailable" ? `<span class="chip chip-warn">unavailable</span>` : esc(fmtNum(xFollowers))}</div>
          <div class="kpi-delta">${deltaBadge(deltas.x_followers ?? deltas.x?.followers)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">GitHub Stars</div>
          <div class="kpi-val">${ghStars === "unavailable" ? `<span class="chip chip-warn">unavailable</span>` : esc(fmtNum(ghStars))}</div>
          <div class="kpi-delta">${deltaBadge(deltas.github_stars ?? deltas.github?.stars)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">HF Downloads</div>
          <div class="kpi-val">${hfDownloads === "unavailable" ? `<span class="chip chip-warn">unavailable</span>` : esc(fmtNum(hfDownloads))}</div>
          <div class="kpi-delta">${deltaBadge(deltas.hf_downloads ?? deltas.hf?.downloads)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Shipped Items</div>
          <div class="kpi-val">${esc(fmtNum(shippedTotal))}</div>
          <div class="kpi-delta muted">Local queue ledger</div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <h3 class="panel-title">Snapshots History</h3>
          <span class="chip">${snapshots.length} recorded</span>
        </div>
        ${snapshots.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Captured</th>
                  <th>X Followers</th>
                  <th>GitHub Stars</th>
                  <th>HF Downloads</th>
                  <th>Notes</th>
                </tr>
              </thead>
              <tbody>
                ${snapshots.slice(0, 20).map((s) => {
                  const ts = s.captured_at || s.created_at || s.timestamp || "";
                  return `
                    <tr>
                      <td class="mono">${esc(ts ? ts.slice(0, 16).replace("T", " ") : "unknown")} ${ts ? `<span class="muted">(${esc(relTime(ts))})</span>` : ""}</td>
                      <td>${metricValueCell(s.x_followers ?? s.x?.followers)}</td>
                      <td>${metricValueCell(s.github_stars ?? s.github?.stars)}</td>
                      <td>${metricValueCell(s.hf_downloads ?? s.hf?.downloads)}</td>
                      <td class="muted">${esc(s.notes || s.source || "snapshot")}</td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        ` : `<div class="empty-state"><strong>No metric snapshots yet</strong>${mRes.ok ? "Click Take Snapshot to record your first read-only baseline." : "Metrics endpoint unavailable on this backend."}</div>`}
      </div>

      <div class="grid-2">
        <div class="panel stack-sm">
          <div class="panel-head" style="margin-bottom:0;">
            <h3 class="panel-title">Link-Drop Cap &amp; Repeat Targets</h3>
            <span class="chip ${linkUsed >= linkCap ? "chip-danger" : "chip-ok"} mono">${linkUsed} / ${linkCap} today</span>
          </div>
          <div class="meter"><div class="meter-fill ${linkUsed >= linkCap ? "is-danger" : linkUsed > 0 ? "is-warn" : "is-ok"}" style="width:${linkPct}%"></div></div>
          <div class="muted" style="font-size:12px;">Keep self-links rare and grounded in substance.</div>
          <div style="margin-top:8px;">
            <label class="field-label">Repeat-Target Roster (${repeatTargets.length})</label>
            <div class="row" style="margin-bottom:8px;">
              ${repeatTargets.length
                ? repeatTargets.map((h) => `<span class="chip chip-accent mono">${esc(h.startsWith("@") ? h : "@" + h)}</span>`).join("")
                : `<span class="muted" style="font-size:12px;">No repeat targets configured. Add handles below or via persona config.</span>`}
            </div>
            <div class="row" style="flex-wrap:nowrap;">
              <input id="input-repeat-targets" class="input mono" type="text" placeholder="@handle1, @handle2" value="${esc(repeatTargets.join(", "))}">
              <button type="button" class="btn btn-sm" id="btn-save-repeat-targets" ${store.halted ? "disabled" : ""}>Save</button>
            </div>
          </div>
        </div>

        <div class="panel stack-sm">
          <div class="panel-head" style="margin-bottom:0;">
            <h3 class="panel-title">Playbook Rules &amp; Receipts</h3>
            <span class="chip">${receipts.length} receipts</span>
          </div>
          ${voiceRules.length ? `
            <ul style="margin:0;padding-left:18px;font-size:12px;color:var(--text-secondary);">
              ${voiceRules.slice(0, 6).map((r) => `<li>${esc(typeof r === "string" ? r : (r.rule || r.text || ""))}</li>`).join("")}
            </ul>
          ` : `<div class="muted" style="font-size:12px;">No custom playbook rules loaded. Default 10-check preflight applies.</div>`}
          ${receipts.length ? `
            <div class="receipts-drawer">
              <div class="field-label">Verified Benchmark Receipts</div>
              <div class="stack-sm">
                ${receipts.slice(0, 8).map((rc) => `
                  <div style="font-size:12px;">
                    <strong>${esc(rc.claim || rc.label || rc.id || "Receipt")}</strong>
                    ${rc.value ? `<span class="chip chip-ok mono">${esc(rc.value)}</span>` : ""}
                    ${rc.source ? `<span class="muted"> (${esc(rc.source)})</span>` : ""}
                  </div>
                `).join("")}
              </div>
            </div>
          ` : ""}
        </div>
      </div>
    </div>
  `;

  container.querySelector("#btn-metrics-snapshot")?.addEventListener("click", async () => {
    const res = await api("/api/social/metrics/snapshot", { method: "POST", body: {} });
    if (!res.ok) { toast(res.data?.message || "Snapshot failed", "danger"); return; }
    toast("Metrics snapshot recorded", "ok");
    renderMetricsView(container);
  });

  container.querySelector("#btn-metrics-export")?.addEventListener("click", async () => {
    const res = await api("/api/social/metrics/export");
    if (!res.ok) { toast("Metrics export unavailable", "warn"); return; }
    const text = typeof res.data?.markdown === "string" ? res.data.markdown : (res.data?.raw || JSON.stringify(res.data, null, 2));
    const blob = new Blob([text], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "cavalier-metrics.md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("Exported metrics log", "ok");
  });

  container.querySelector("#btn-save-repeat-targets")?.addEventListener("click", async () => {
    const raw = container.querySelector("#input-repeat-targets")?.value || "";
    const list = raw.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean).map((s) => (s.startsWith("@") ? s : "@" + s));
    const res = await api("/api/social/playbook/repeat-targets", { method: "POST", body: { repeat_targets: list } });
    if (!res.ok) { toast(res.data?.message || "Could not update repeat targets", "danger"); return; }
    toast("Repeat targets updated", "ok");
    renderMetricsView(container);
  });
}
