/* Quiet Daily Metrics Panel (v56)
 * Renders /api/social/metrics in v53 Optical Holo smoked-glass cards with sparklineSvg trends,
 * Capture Snapshot action, and honest unavailable states. Zero invented numbers.
 */
import { sparklineSvg } from "./sparklines.js?v=103";

function fmtVal(v) {
  if (v === null || v === undefined || v === "" || v === "unavailable") return null;
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return n.toLocaleString("en-US");
}

function fmtDelta(d) {
  if (d === null || d === undefined || d === "" || d === "unavailable") return "";
  const n = Number(d);
  if (!Number.isFinite(n)) return "";
  if (n === 0) return "0";
  return n > 0 ? `+${n.toLocaleString("en-US")}` : n.toLocaleString("en-US");
}

function extractSeries(snapshots, getter) {
  const vals = [];
  for (let i = snapshots.length - 1; i >= 0; i--) {
    const raw = getter(snapshots[i]);
    if (raw === null || raw === undefined || raw === "" || raw === "unavailable") continue;
    const n = Number(raw);
    if (Number.isFinite(n)) vals.push(n);
  }
  return vals.slice(-30);
}

function sparkFor(points, label) {
  if (!points.length) {
    return `<div class="metrics-spark-empty mono muted">No numeric points yet</div>`;
  }
  const svg = sparklineSvg(points, { label, className: "spark metrics-spark" });
  return svg || `<div class="metrics-spark-empty mono muted">No numeric points yet</div>`;
}

export function createMetricsPanel(ctx) {
  const { $, esc, api, showToast, isHalted } = ctx;
  const st = { data: null, loading: false, capturing: false, error: "" };

  async function load(force = false) {
    if (st.loading && !force) return;
    st.loading = true;
    st.error = "";
    render();
    try {
      const { ok, data } = await api("/api/social/metrics?days=30");
      if (ok && data) st.data = data;
      else st.error = (data && data.message) || "Metrics endpoint unavailable";
    } catch {
      st.error = "Unable to reach metrics endpoint";
    } finally {
      st.loading = false;
      render();
    }
  }

  async function capture() {
    if (st.capturing || (isHalted && isHalted())) return;
    st.capturing = true;
    render();
    try {
      const { ok, data } = await api("/api/social/metrics/snapshot", { method: "POST", body: {} });
      if (ok) {
        showToast("Quiet metrics snapshot captured.");
        await load(true);
      } else {
        showToast((data && data.message) || "Snapshot capture failed", true);
      }
    } catch {
      showToast("Snapshot request failed", true);
    } finally {
      st.capturing = false;
      render();
    }
  }

  function render() {
    const el = $("social-pane-metrics");
    if (!el) return;
    const halted = Boolean(isHalted && isHalted());
    const d = st.data || {};
    const snapshots = Array.isArray(d.snapshots) ? d.snapshots : (Array.isArray(d.history) ? d.history : []);
    const latest = d.latest || snapshots[0] || {};
    const deltas = d.deltas || {};
    const alerts = Array.isArray(d.milestone_alerts) ? d.milestone_alerts : [];

    const xVal = latest.x_followers ?? (latest.x && latest.x.followers);
    const ghVal = latest.github_stars ?? (latest.github && latest.github.stars);
    const hfVal = latest.hf_downloads ?? (latest.hf && latest.hf.downloads);
    const xDel = fmtDelta(deltas.x_followers ?? (deltas.x && deltas.x.followers));
    const ghDel = fmtDelta(deltas.github_stars ?? (deltas.github && deltas.github.stars));
    const hfDel = fmtDelta(deltas.hf_downloads ?? (deltas.hf && deltas.hf.downloads));

    const xPts = extractSeries(snapshots, (s) => s.x_followers ?? (s.x && s.x.followers));
    const ghPts = extractSeries(snapshots, (s) => s.github_stars ?? (s.github && s.github.stars));
    const hfPts = extractSeries(snapshots, (s) => s.hf_downloads ?? (s.hf && s.hf.downloads));

    const bannerHtml = alerts.length
      ? `<div class="metrics-banner is-alert">
          <span class="metrics-banner-dot is-alert" aria-hidden="true"></span>
          <div class="metrics-banner-copy">
            <strong class="mono">Milestone crossed</strong>
            <span>${esc(alerts.map((a) => (typeof a === "string" ? a : (a.message || a.label || ""))).filter(Boolean).join(" | "))}</span>
          </div>
        </div>`
      : `<div class="metrics-banner is-calm">
          <span class="metrics-banner-dot" aria-hidden="true"></span>
          <span class="mono">Quiet tracking active - no milestone crossed today</span>
        </div>`;

    const card = (title, rawVal, deltaStr, pts, sourceNote) => {
      const formatted = fmtVal(rawVal);
      return `<article class="hub-card metrics-kpi-card">
        <div class="metrics-kpi-head">
          <span class="hub-section-k mono">${esc(title)}</span>
          ${deltaStr ? `<span class="metrics-delta mono ${deltaStr.startsWith("+") ? "is-pos" : deltaStr.startsWith("-") ? "is-neg" : ""}">${esc(deltaStr)}</span>` : ""}
        </div>
        <div class="metrics-kpi-val mono">${formatted !== null ? esc(formatted) : `<span class="metrics-unavail">unavailable</span>`}</div>
        <div class="metrics-spark-wrap">${sparkFor(pts, title)}</div>
        <div class="metrics-kpi-foot muted mono">${esc(sourceNote)}</div>
      </article>`;
    };

    const rowsHtml = snapshots.slice(0, 30).map((s) => {
      const ts = String(s.captured_at || s.created_at || s.timestamp || "").slice(0, 16).replace("T", " ");
      const cell = (v) => {
        const f = fmtVal(v);
        return f !== null ? `<span class="mono">${esc(f)}</span>` : `<span class="metrics-unavail mono">unavailable</span>`;
      };
      return `<tr>
        <td class="mono">${esc(ts || "unknown")}</td>
        <td>${cell(s.x_followers ?? (s.x && s.x.followers))}</td>
        <td>${cell(s.github_stars ?? (s.github && s.github.stars))}</td>
        <td>${cell(s.hf_downloads ?? (s.hf && s.hf.downloads))}</td>
        <td class="muted">${esc(s.source || s.notes || "snapshot")}</td>
      </tr>`;
    }).join("");

    el.innerHTML = `<div class="metrics-shell">
      <div class="metrics-head-row">
        <div>
          <h3 class="hub-h">Quiet Daily Metrics</h3>
          <div class="hub-sub">30-day read-only snapshots across X, GitHub, and Hugging Face. Missing feeds stay honestly unavailable.</div>
        </div>
        <div class="metrics-head-actions">
          <button type="button" class="hub-btn" id="btn-metrics-refresh" ${st.loading ? "disabled" : ""}>${st.loading ? "Loading..." : "Refresh"}</button>
          <button type="button" class="hub-btn hub-btn-primary" id="btn-metrics-capture" ${st.capturing || halted ? "disabled" : ""}>${st.capturing ? "Capturing..." : "Capture Snapshot"}</button>
        </div>
      </div>
      ${st.error ? `<div class="metrics-banner is-warn"><span class="mono">${esc(st.error)}</span></div>` : bannerHtml}
      <div class="metrics-grid-3">
        ${card("X Followers", xVal, xDel, xPts, "30d public trend")}
        ${card("GitHub Stars", ghVal, ghDel, ghPts, "30d repo sum")}
        ${card("Hugging Face Downloads", hfVal, hfDel, hfPts, "30d Hub downloads")}
      </div>
      <div class="hub-card metrics-history-card">
        <div class="hub-h-row" style="margin-bottom:8px;">
          <h4 class="hub-h" style="font-size:13px;">Snapshot Ledger</h4>
          <span class="hub-sub mono">${snapshots.length} recorded</span>
        </div>
        ${snapshots.length
          ? `<div class="metrics-table-wrap"><table class="metrics-table">
              <thead><tr><th>Captured (UTC)</th><th>X Followers</th><th>GitHub Stars</th><th>HF Downloads</th><th>Source</th></tr></thead>
              <tbody>${rowsHtml}</tbody>
            </table></div>`
          : `<div class="hub-empty"><div class="hub-empty-title">No snapshots captured yet</div><div class="hub-empty-hint">Click Capture Snapshot to log your first read-only baseline.</div></div>`}
      </div>
    </div>`;

    const refBtn = $("btn-metrics-refresh");
    if (refBtn) refBtn.addEventListener("click", () => load(true));
    const capBtn = $("btn-metrics-capture");
    if (capBtn) capBtn.addEventListener("click", capture);
  }

  return { load, render, capture };
}
