import { api } from "./api.js";
import { emit, store } from "./store.js";
import { esc, safeUrl, toast } from "./util.js";

export async function renderGitHubSurface(container) {
  container.innerHTML = `<div class="muted">Loading GitHub repositories...</div>`;
  const [reposRes, queueRes] = await Promise.all([
    api("/api/social/github/repos"),
    api("/api/social/github/priority-replies")
  ]);

  const repos = (reposRes.ok && Array.isArray(reposRes.data?.repos))
    ? reposRes.data.repos
    : (Array.isArray(reposRes.data) ? reposRes.data : []);
  const queueItems = (queueRes.ok && Array.isArray(queueRes.data?.items)) ? queueRes.data.items : [];
  let selectedRepo = repos[0]?.full_name || repos[0]?.name || "";

  const loadRepoDetail = async (name) => {
    selectedRepo = name;
    const detailEl = container.querySelector("#gh-detail");
    if (!detailEl) return;
    container.querySelectorAll("[data-gh-repo]").forEach((b) => {
      b.classList.toggle("is-selected", b.getAttribute("data-gh-repo") === name);
    });
    detailEl.innerHTML = `<div class="muted">Inspecting ${esc(name)}...</div>`;

    const [issuesRes, auditRes] = await Promise.all([
      api(`/api/social/github/issues?repo=${encodeURIComponent(name)}`),
      api(`/api/social/github/audit?repo=${encodeURIComponent(name)}`)
    ]);

    const issues = (issuesRes.ok && Array.isArray(issuesRes.data?.issues))
      ? issuesRes.data.issues
      : (Array.isArray(issuesRes.data?.items) ? issuesRes.data.items : []);
    const audit = auditRes.ok && auditRes.data ? auditRes.data : null;
    const checks = Array.isArray(audit?.checks) ? audit.checks : [];
    const score = audit?.score ?? audit?.passed_count;

    detailEl.innerHTML = `
      <div class="stack">
        <div class="panel">
          <div class="panel-head">
            <div>
              <h3 class="panel-title mono">${esc(name)}</h3>
              <div class="muted" style="font-size:12px;">10-point repository design audit</div>
            </div>
            ${score !== undefined ? `<span class="chip ${Number(score) >= 8 ? "chip-ok" : "chip-warn"} mono">${esc(score)} / ${checks.length || 10}</span>` : `<span class="chip">No audit data</span>`}
          </div>
          ${checks.length ? `
            <div class="grid-2">
              ${checks.map((c) => {
                const ok = Boolean(c.passed ?? c.ok ?? c.status === "pass");
                return `
                  <div class="card" style="padding:8px 10px;">
                    <div class="row-between">
                      <span style="font-size:12px;font-weight:500;">${esc(c.label || c.name || c.id || "Check")}</span>
                      <span class="pip ${ok ? "pip-ok" : "pip-warn"}"></span>
                    </div>
                    ${c.note || c.detail ? `<div class="muted" style="font-size:11px;margin-top:3px;">${esc(c.note || c.detail)}</div>` : ""}
                  </div>
                `;
              }).join("")}
            </div>
          ` : `<div class="muted" style="font-size:12px;">Audit details unavailable for this repo.</div>`}
        </div>

        <div class="panel">
          <div class="panel-head">
            <h3 class="panel-title">Issues &amp; Pull Requests</h3>
            <span class="chip">${issues.length}</span>
          </div>
          ${issues.length ? `
            <div class="stack-sm">
              ${issues.slice(0, 25).map((iss) => {
                const num = iss.number ?? iss.id ?? "";
                const href = safeUrl(iss.html_url || iss.url || "");
                const isPr = Boolean(iss.pull_request || iss.kind === "pr");
                return `
                  <div class="card stack-sm">
                    <div class="row-between">
                      <div class="row">
                        <span class="chip ${isPr ? "chip-info" : "chip-accent"}">${isPr ? "PR" : "Issue"} #${esc(num)}</span>
                        <strong>${esc(iss.title || "Untitled")}</strong>
                      </div>
                      ${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-ghost">Open</a>` : ""}
                    </div>
                    <div class="muted" style="font-size:12px;">${esc(iss.author || iss.user?.login || "unknown")} ${iss.state ? ` | ${esc(iss.state)}` : ""}</div>
                    <div class="row" style="flex-wrap:nowrap;">
                      <input class="input" type="text" placeholder="Stage reply for operator approval..." data-gh-reply-input="${esc(num)}">
                      <button type="button" class="btn btn-sm btn-primary" data-gh-stage="${esc(num)}" data-gh-title="${esc(iss.title || "")}" ${store.halted ? "disabled" : ""}>Stage</button>
                    </div>
                  </div>
                `;
              }).join("")}
            </div>
          ` : `<div class="empty-state"><strong>No open issues or PRs</strong>Repository queue is clear.</div>`}
        </div>
      </div>
    `;

    detailEl.querySelectorAll("[data-gh-stage]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const num = btn.getAttribute("data-gh-stage");
        const title = btn.getAttribute("data-gh-title") || "";
        const inp = detailEl.querySelector(`[data-gh-reply-input="${CSS.escape(num)}"]`);
        const body = (inp?.value || "").trim();
        if (!body) { toast("Write a reply before staging to Approvals.", "warn"); return; }
        const res = await api("/api/social/github/triage", {
          method: "POST",
          body: { repo: name, number: Number(num), title, draft_text: body, action: "stage_reply" }
        });
        if (!res.ok) { toast(res.data?.message || "Could not stage reply", "danger"); return; }
        if (inp) inp.value = "";
        toast("Staged GitHub reply to Approvals drawer", "ok");
        emit("approvals:refresh");
      });
    });
  };

  container.innerHTML = `
    <div class="stack">
      ${queueItems.length ? `
        <div class="panel panel-tight">
          <div class="panel-head" style="margin-bottom:8px;">
            <h3 class="panel-title">Priority OSS Replies</h3>
            <span class="chip chip-accent">${queueItems.length}</span>
          </div>
          <div class="row">
            ${queueItems.slice(0, 6).map((q) => `<span class="chip">${esc(q.repo || q.title || "Item")}</span>`).join("")}
          </div>
        </div>
      ` : ""}
      <div class="engage-layout" style="grid-template-columns:minmax(220px, 0.72fr) minmax(0, 1.5fr);">
        <div class="panel panel-tight stack-sm">
          <div class="panel-head" style="margin-bottom:4px;">
            <h3 class="panel-title">Repositories</h3>
            <span class="chip">${repos.length}</span>
          </div>
          ${repos.length ? repos.map((r) => {
            const name = r.full_name || r.name || "";
            const stars = r.stargazers_count ?? r.stars;
            return `
              <button type="button" class="card ${name === selectedRepo ? "is-selected" : ""}" style="text-align:left;width:100%;" data-gh-repo="${esc(name)}">
                <div class="row-between">
                  <strong class="mono truncate" style="font-size:12px;">${esc(name)}</strong>
                  ${stars !== undefined ? `<span class="chip mono">${esc(stars)}</span>` : ""}
                </div>
                ${r.description ? `<div class="muted truncate" style="font-size:11px;margin-top:3px;">${esc(r.description)}</div>` : ""}
              </button>
            `;
          }).join("") : `<div class="empty-state"><strong>No GitHub repos loaded</strong>Configure GitHub read access in the backend.</div>`}
        </div>
        <div id="gh-detail"></div>
      </div>
    </div>
  `;

  container.querySelectorAll("[data-gh-repo]").forEach((btn) => {
    btn.addEventListener("click", () => loadRepoDetail(btn.getAttribute("data-gh-repo")));
  });
  if (selectedRepo) loadRepoDetail(selectedRepo);
}

export async function renderHuggingFaceSurface(container) {
  container.innerHTML = `<div class="muted">Loading Hugging Face inventory...</div>`;
  const res = await api("/api/social/hf");
  const data = (res.ok && res.data) ? res.data : {};
  const remote = Array.isArray(data.models) ? data.models : (Array.isArray(data.repos) ? data.repos : []);
  const exportsList = Array.isArray(data.local_exports) ? data.local_exports : (Array.isArray(data.exports) ? data.exports : []);
  const firstTarget = remote[0]?.id || remote[0]?.name || exportsList[0]?.name || "";

  const loadAudit = async (target) => {
    const out = container.querySelector("#hf-audit-box");
    if (!out || !target) return;
    out.innerHTML = `<div class="muted">Running model-card audit for ${esc(target)}...</div>`;
    const aRes = await api(`/api/social/hf/audit?target=${encodeURIComponent(target)}`);
    const audit = (aRes.ok && aRes.data) ? aRes.data : {};
    const checks = Array.isArray(audit.checks) ? audit.checks : [];
    out.innerHTML = `
      <div class="panel stack-sm">
        <div class="panel-head" style="margin-bottom:0;">
          <h3 class="panel-title mono">${esc(target)}</h3>
          <span class="chip ${audit.passed ? "chip-ok" : "chip-warn"}">${audit.passed ? "Audit Clear" : "Review Card"}</span>
        </div>
        ${checks.length ? checks.map((c) => {
          const ok = Boolean(c.passed ?? c.ok ?? c.status === "pass");
          return `<div class="row-between" style="font-size:12px;"><span>${esc(c.label || c.name || "Check")}</span><span class="chip ${ok ? "chip-ok" : "chip-warn"}">${ok ? "PASS" : "WARN"}</span></div>`;
        }).join("") : `<div class="muted" style="font-size:12px;">${esc(audit.summary || "No detailed card checks returned.")}</div>`}
      </div>
    `;
  };

  container.innerHTML = `
    <div class="engage-layout">
      <div class="stack">
        <div class="panel stack-sm">
          <div class="panel-head" style="margin-bottom:0;">
            <h3 class="panel-title">Public Hub Repositories</h3>
            <span class="chip">${remote.length}</span>
          </div>
          ${remote.length ? remote.map((m) => {
            const id = m.id || m.name || "";
            const href = safeUrl(m.url || (id ? `https://huggingface.co/${id}` : ""));
            return `
              <div class="card row-between">
                <div>
                  <strong class="mono" style="font-size:12px;">${esc(id)}</strong>
                  <div class="muted" style="font-size:11px;">${m.downloads !== undefined ? `${esc(m.downloads)} downloads` : "Public item"}</div>
                </div>
                <div class="row">
                  <button type="button" class="btn btn-sm" data-hf-audit="${esc(id)}">Audit</button>
                  ${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-ghost">Hub</a>` : ""}
                </div>
              </div>
            `;
          }).join("") : `<div class="empty-state"><strong>No Hugging Face repos</strong>Configure a Hub account to view public models and datasets.</div>`}
        </div>

        <div class="panel stack-sm">
          <div class="panel-head" style="margin-bottom:0;">
            <h3 class="panel-title">Local Export Inventory</h3>
            <span class="chip">${exportsList.length}</span>
          </div>
          ${exportsList.length ? exportsList.map((ex) => `
            <div class="card row-between">
              <div>
                <strong class="mono" style="font-size:12px;">${esc(ex.name || ex.id || "export")}</strong>
                <div class="muted" style="font-size:11px;">${esc(ex.format || ex.size || "staged")}</div>
              </div>
              <button type="button" class="btn btn-sm" data-hf-audit="${esc(ex.name || ex.id || "")}">Audit Card</button>
            </div>
          `).join("") : `<div class="muted" style="font-size:12px;">No local model exports detected.</div>`}
        </div>
      </div>

      <div id="hf-audit-box">
        <div class="empty-state"><strong>Model-card Audit</strong>Select a repository or local export to inspect its README and metadata.</div>
      </div>
    </div>
  `;

  container.querySelectorAll("[data-hf-audit]").forEach((btn) => {
    btn.addEventListener("click", () => loadAudit(btn.getAttribute("data-hf-audit")));
  });
  if (firstTarget) loadAudit(firstTarget);
}
