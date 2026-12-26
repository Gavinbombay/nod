import { getPersona, xStatusUrl } from "/js/persona-store.js?v=104";
import { createMetricsPanel } from "/js/metrics-panel.js?v=104";
import { createOssWorkerPanel } from "/js/oss-worker-panel.js?v=104";
/* Cavalier MFD: Multi-Platform Social Hub (v45 REQ-35)
 *
 * Platform switcher (X | GitHub | Hugging Face | Hunts) for the Social page, plus:
 *  - X Playbook subtab: verified receipt cards (Copy Stat, Use in Studio), skip-list and
 *    link-drop cap status, and the Held / Posted / Passed log from the reply playbook.
 *  - Honest Replied / Held badges for Scout and Inbox cards whose author is in the playbook.
 *  - GitHub manager: filterable repo list, inspector, open issues and PRs with an inline
 *    Draft Reply composer that stages into Comms (Waiting Approval), and a design audit.
 *  - Hugging Face manager: Hub status, local distilled exports with a model-card audit, and
 *    the local Hub cache footprint.
 *
 *  - Hunts: ranked hardware prospects, a morning schedule strip, and a Lemonade checklist.
 *    Nothing here enters a giveaway. Status changes are operator records only.
 *
 * Nothing here posts, comments, likes, or approves. "Use in Studio" creates a Studio draft, and
 * "Send to Approval Gate" stages a PENDING Comms item that still needs the operator's Approve.
 */

const PLATFORMS = ["x", "github", "hf", "hunts", "metrics"];
const PB_TTL_MS = 120000;
const HUB_TTL_MS = 300000;
const SAFE_URL = /^https:\/\/(x\.com|github\.com|huggingface\.co)\//;

export function createSocialHub(ctx) {
  const { state, $, esc, api, showToast, copyText, loadSocial, relAge, switchPage } = ctx;

  const metricsPanel = createMetricsPanel({ $, esc, api, showToast, isHalted: () => Boolean(ctx.state && ctx.state.status && ctx.state.status.halted) });
  const hub = {
    platform: PLATFORMS.includes(localStorage.getItem("cavalier_social_platform")) ? localStorage.getItem("cavalier_social_platform") : "x",
    pb: null, pbAt: 0, pbBusy: false, pbLogFilter: "all", pbOpenRow: -1, pbSkipOpen: false,
    gh: { repos: null, at: 0, busy: false, error: "", query: "", selected: "", overview: {}, ovBusy: "", audit: {}, auditBusy: "",
      issueState: "open", closed: {}, composer: "", sending: false, inspecting: false },
    hf: { data: null, at: 0, busy: false, audits: {}, auditBusy: "", cacheOpen: false },
    hunts: { data: null, at: 0, busy: false, error: "", filter: "all", formOpen: false, saving: false, scheduleBusy: false },
  };
  state.socialHub = hub;

  const safeUrl = (u) => (SAFE_URL.test(String(u || "")) ? String(u) : "");
  const fmtInt = (n) => Number(n || 0).toLocaleString("en-US");
  const fmtMib = (n) => {
    const v = Number(n || 0);
    return v >= 1024 ? `${(v / 1024).toFixed(1)} GiB` : `${v.toFixed(v >= 100 ? 0 : 1)} MiB`;
  };
  const statusDot = (st) => `<span class="hub-dot is-${esc(String(st || "").toLowerCase())}" aria-hidden="true"></span>`;
  const calm = (title, hint = "") => `<div class="hub-empty"><div class="hub-empty-title">${esc(title)}</div>${hint ? `<div class="hub-empty-hint">${esc(hint)}</div>` : ""}</div>`;
  const normHandle = (h) => String(h || "").trim().toLowerCase().replace(/^@/, "").replace(/[^a-z0-9_]/g, "");

  /* ------------------------------------------------------------------
   * Playbook data + card badges
   * ------------------------------------------------------------------ */
  async function ensurePlaybook(force = false) {
    if (hub.pbBusy) return;
    if (!force && hub.pb && Date.now() - hub.pbAt < PB_TTL_MS) return;
    hub.pbBusy = true;
    const first = !hub.pb;
    try {
      const { ok, data } = await api(`/api/social/playbook${force ? "?refresh=1" : ""}`);
      if (ok && data) {
        hub.pb = data;
        if (ctx.onPlaybook) ctx.onPlaybook(data);
        hub.pbAt = Date.now();
        if (first || force) ctx.rerender();
      }
    } catch (_) {
      /* locked or offline: badges simply stay off */
    } finally {
      hub.pbBusy = false;
    }
  }

  function playbookBadgeHtml(handle) {
    const pb = hub.pb;
    if (!pb || !pb.author_history) return "";
    const h = normHandle(handle);
    const rec = h && pb.author_history[h];
    if (!rec) return "";
    const st = String(rec.status || "");
    const map = { posted: ["Replied", "is-replied"], skip_list: ["Replied", "is-replied"], held: ["Held", "is-held"], passed: ["Passed", "is-passed"] };
    const [label, cls] = map[st] || ["Logged", "is-passed"];
    const tip = `Playbook: ${label}${rec.date ? ` on ${rec.date}` : ""}. ${rec.notes || ""}`.trim();
    return `<span class="pb-badge ${cls}" title="${esc(tip)}">${label}</span>`;
  }

  /* ------------------------------------------------------------------
   * Platform switcher
   * ------------------------------------------------------------------ */
  function setPlatform(p) {
    if (!PLATFORMS.includes(p)) return;
    hub.platform = p;
    try { localStorage.setItem("cavalier_social_platform", p); } catch (_) {}
    renderPlatform();
  }

  function paintSwitchCounts() {
    const counts = (state.socialMeta && state.socialMeta.counts) || {};
    const xCount = Number(counts.scout || 0) + Number(counts.inbox || 0);
    const set = (id, v) => { const el = $(id); if (el) { el.textContent = v === null ? "" : String(v); el.classList.toggle("hidden", v === null); } };
    set("hub-cnt-x", xCount);
    set("hub-cnt-github", hub.gh.repos ? hub.gh.repos.length : null);
    set("hub-cnt-hf", hub.hf.data ? (hub.hf.data.local_exports || []).length : null);
    const huntCounts = hub.hunts.data && hub.hunts.data.counts;
    set("hub-cnt-hunts", huntCounts ? Number(huntCounts.active || 0) : null);
    const pbCnt = $("social-cnt-playbook");
    if (pbCnt) pbCnt.textContent = hub.pb ? String((hub.pb.receipts || []).length) : "0";
  }

  function renderPlatform() {
    const shell = document.querySelector("#page-social .social-shell");
    if (shell) shell.setAttribute("data-platform", hub.platform);
    document.querySelectorAll("[data-hub-platform]").forEach((b) => {
      const on = b.getAttribute("data-hub-platform") === hub.platform;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("social-pane-github").classList.toggle("hidden", hub.platform !== "github");
    $("social-pane-hf").classList.toggle("hidden", hub.platform !== "hf");
    const huntsPane = $("social-pane-hunts");
    if (huntsPane) huntsPane.classList.toggle("hidden", hub.platform !== "hunts");
    const metricsPane = $("social-pane-metrics");
    if (metricsPane) metricsPane.classList.toggle("hidden", hub.platform !== "metrics");
    paintSwitchCounts();
    if (hub.platform === "github") openGithub();
    if (hub.platform === "hf") { renderHf(); loadHf(false); }
    if (hub.platform === "hunts") { renderHunts(); loadHunts(false); }
    if (hub.platform === "metrics") { metricsPanel.render(); metricsPanel.load(false); }
  }

  /* Called by social-triage after every renderSocial (X view). */
  function onSocialRender() {
    ensurePlaybook(false);
    paintSwitchCounts();
    const shell = document.querySelector("#page-social .social-shell");
    if (shell && shell.getAttribute("data-platform") !== hub.platform) renderPlatform();
    // Quiet background counts for the switcher badges (cached server-side for 60s).
    if (!hub.gh.repos && !hub.gh.busy && !hub.gh.error) loadRepos(false);
    if (!hub.hf.data && !hub.hf.busy) loadHf(false);
    if (!hub.hunts.data && !hub.hunts.busy) loadHunts(false);
    syncHalt();
  }

  /* ------------------------------------------------------------------
   * X Playbook subtab
   * ------------------------------------------------------------------ */
  function renderPlaybook() {
    const el = $("social-pane-playbook");
    if (!el) return;
    const pb = hub.pb;
    if (!pb) {
      el.innerHTML = calm("Loading the reply playbook", "Receipts, skip list and log are read straight from the playbook bundle.");
      ensurePlaybook(false);
      return;
    }
    if (!pb.loaded) {
      el.innerHTML = calm("Playbook bundle not found", "Scout and Inbox keep working; badges and receipts appear once the bundle is readable.");
      return;
    }
    const c = pb.counts || {};
    const drops = Object.entries(pb.link_drop_counts || {});
    const cap = Number(pb.link_drop_cap || 3);
    const capRows = drops.map(([url, d]) => {
      const n = Number(d.count || 0);
      const segs = Array.from({ length: cap }, (_, i) => `<i class="${i < n ? "is-on" : ""}"></i>`).join("");
      return `<a class="pb-cap ${d.at_cap ? "is-full" : ""}" href="${esc(safeUrl(url))}" target="_blank" rel="noopener noreferrer" title="${esc(url)}">
        <span class="pb-cap-name">${esc(d.title || "Linked post")}</span>
        <span class="pb-cap-meter" aria-hidden="true">${segs}</span>
        <span class="pb-cap-num mono">${n}/${cap}</span>
        ${d.at_cap ? `<span class="pb-cap-flag">At Cap</span>` : ""}
      </a>`;
    }).join("") || `<div class="hub-muted">No link drops logged yet.</div>`;

    const skips = pb.skip_authors || [];
    const shownSkips = hub.pbSkipOpen ? skips : skips.slice(0, 14);
    const skipHtml = shownSkips.map((h) => {
      const r = (pb.author_history || {})[h] || {};
      return `<span class="pb-handle mono" title="${esc(`${r.status || ""} ${r.date || ""}`.trim())}">@${esc(h)}</span>`;
    }).join("") + (skips.length > 14 ? `<button type="button" class="hub-link-btn" data-pb-skip-toggle>${hub.pbSkipOpen ? "Show Less" : `Show All ${skips.length}`}</button>` : "");

    const receipts = (pb.receipts || []).map((r, ri) => `
      <article class="pb-receipt">
        <header class="pb-receipt-head">
          <div class="pb-receipt-title">${esc(r.title)}</div>
          <div class="pb-receipt-meta">${esc(r.posted_at)}</div>
        </header>
        ${r.summary ? `<p class="pb-receipt-sum">${esc(r.summary)}</p>` : ""}
        <ul class="pb-stats">
          ${(r.bullets || []).slice(0, 5).map((b, bi) => `<li><button type="button" class="pb-stat" data-pb-copy="${ri}:${bi}" title="Copy this stat"><span class="pb-stat-text">${esc(b)}</span><span class="pb-stat-copy">Copy Stat</span></button></li>`).join("")}
        </ul>
        ${(r.caveats || []).length || (r.do_not_claim || []).length ? `<div class="pb-caveats"><span class="pb-caveats-label">Do Not Claim</span> ${esc([...(r.caveats || []), ...(r.do_not_claim || [])].slice(0, 3).join(" "))}</div>` : ""}
        <footer class="pb-receipt-foot">
          <button type="button" class="hub-btn hub-btn-primary" data-pb-studio="${ri}">Use in Studio</button>
          <button type="button" class="hub-btn" data-pb-copylink="${ri}">Copy Link</button>
          <a class="hub-btn hub-btn-ghost" href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener noreferrer">Open Post</a>
        </footer>
      </article>`).join("");

    const filters = [["all", "All", (pb.log_entries || []).length], ["posted", "Posted", c.posted || 0], ["held", "Held", c.held || 0], ["passed", "Passed", c.passed || 0]];
    const rows = (pb.log_entries || []).map((e, i) => ({ e, i })).filter(({ e }) => hub.pbLogFilter === "all" || e.status === hub.pbLogFilter);
    const titleFor = (url) => ((pb.link_drop_counts || {})[url] || {}).title || (pb.receipts || []).find((r) => r.url === url)?.title || "";
    const logHtml = rows.map(({ e, i }) => {
      const open = hub.pbOpenRow === i;
      return `<div class="pb-log-row ${open ? "is-open" : ""}">
        <button type="button" class="pb-log-main" data-pb-row="${i}" aria-expanded="${open}">
          <span class="pb-log-date mono">${esc(String(e.date_nst || "").slice(0, 10))}</span>
          <span class="pb-log-author mono">@${esc(e.author)}</span>
          <span class="pb-status is-${esc(e.status)}">${esc(e.status ? e.status[0].toUpperCase() + e.status.slice(1) : "")}</span>
          <span class="pb-log-link">${esc(titleFor(e.linked_post_url) || (e.linked_post_url ? "Linked post" : "No link"))}</span>
        </button>
        ${open ? `<div class="pb-log-detail">
          ${e.final_text ? `<div class="pb-log-text">${esc(e.final_text)}</div>` : ""}
          ${e.notes ? `<div class="pb-log-notes">${esc(e.notes)}</div>` : ""}
          <div class="pb-log-links">
            ${safeUrl(e.target_url) ? `<a href="${esc(safeUrl(e.target_url))}" target="_blank" rel="noopener noreferrer">Target Post</a>` : ""}
            ${e.posted_reply_id ? `<a href="${esc(xStatusUrl(getPersona().handle, e.posted_reply_id))}" target="_blank" rel="noopener noreferrer">Posted Reply</a>` : ""}
          </div>
        </div>` : ""}
      </div>`;
    }).join("") || `<div class="hub-muted" style="padding:12px 4px">Nothing logged for this filter.</div>`;

    const gsRules = Array.isArray(pb.growth_spy_rules) ? pb.growth_spy_rules : [];
    const repTargets = Array.isArray(pb.repeat_targets) ? pb.repeat_targets : [];
    const gsHtml = (gsRules.length || repTargets.length) ? `<section class="pb-section" style="margin-bottom:14px">
      <div class="pb-sec-head"><h3 class="pb-sec-title">Growth Spy Playbook &amp; Repeat Targets</h3><span class="mono" style="font-size:11px;color:var(--ink-muted)">${repTargets.length} targets</span></div>
      ${repTargets.length ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 10px">${repTargets.map((h) => `<span class="swipe-repeat-badge mono">${esc(h)}</span>`).join("")}</div>` : ""}
      ${gsRules.length ? `<ol style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;font-size:12.5px;color:var(--ink-secondary)">${gsRules.map((r) => `<li>${esc(r)}</li>`).join("")}</ol>` : ""}
    </section>` : "";
    el.innerHTML = `${gsHtml}
      <div class="pb-head">
        <div class="pb-head-title">
          <h3 class="hub-h">Reply Playbook</h3>
          <span class="hub-sub">Bundle ${esc(pb.bundle_date || "")}</span>
        </div>
        <div class="pb-head-stats">
          <span class="hub-stat"><b class="mono">${c.posted || 0}</b> Posted</span>
          <span class="hub-stat"><b class="mono">${c.held || 0}</b> Held</span>
          <span class="hub-stat"><b class="mono">${c.passed || 0}</b> Passed</span>
          <button type="button" class="hub-btn" data-pb-refresh>Refresh</button>
        </div>
      </div>
      <div class="pb-grid">
        <section class="pb-col pb-col-receipts" aria-label="Verified receipts">
          <div class="hub-section-label">Verified Receipts <span class="mono">${(pb.receipts || []).length}</span></div>
          ${receipts || calm("No receipts parsed")}
        </section>
        <section class="pb-col pb-col-side">
          <div class="hub-card">
            <div class="hub-section-label">Link-Drop Cap</div>
            <div class="pb-caps">${capRows}</div>
          </div>
          <div class="hub-card">
            <div class="hub-section-label">Author Skip List <span class="mono">${skips.length}</span></div>
            <div class="pb-skips">${skipHtml || `<span class="hub-muted">Empty</span>`}</div>
          </div>
          <div class="hub-card pb-log">
            <div class="pb-log-head">
              <div class="hub-section-label">Reply Log</div>
              <div class="hub-seg-mini" role="tablist">
                ${filters.map(([k, l, n]) => `<button type="button" class="${hub.pbLogFilter === k ? "is-active" : ""}" data-pb-filter="${k}">${l} <span class="mono">${n}</span></button>`).join("")}
              </div>
            </div>
            <div class="pb-log-list">${logHtml}</div>
          </div>
          <div class="hub-card">
            <div class="hub-section-label">House Rules</div>
            <ul class="pb-rules">${(pb.voice_rules || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
          </div>
        </section>
      </div>`;
  }

  async function useInStudio(r) {
    const stat = (r.bullets || [])[0] || r.title;
    const { ok, data } = await api("/api/social/new", {
      method: "POST",
      body: { kind: "studio", niche_tag: `Receipt: ${r.title}`.slice(0, 60), source_text: r.title, user_reply: `${stat}\n\n${r.url}` },
    });
    if (ok && data && data.item) {
      state.socialTab = "studio";
      state.socialSelectedId = data.item.id;
      state.studioSelectedThread = data.item.niche_tag || "";
      showToast("Studio draft ready. One link, edit freely, nothing ships until you queue it.");
      await loadSocial();
    } else {
      showToast((data && (data.message || data.error)) || "Could not create the Studio draft", true);
    }
  }

  function bindPlaybook() {
    const el = $("social-pane-playbook");
    if (!el || el.dataset.bound) return;
    el.dataset.bound = "1";
    el.addEventListener("click", async (e) => {
      const t = e.target.closest("button, a");
      if (!t || !hub.pb) return;
      const rec = (i) => (hub.pb.receipts || [])[Number(i)];
      if (t.hasAttribute("data-pb-copy")) {
        const [ri, bi] = t.getAttribute("data-pb-copy").split(":");
        const r = rec(ri);
        const txt = r && (r.bullets || [])[Number(bi)];
        if (txt && (await copyText(txt))) {
          t.classList.add("is-copied");
          setTimeout(() => t.classList.remove("is-copied"), 1200);
          showToast("Stat copied.");
        }
      } else if (t.hasAttribute("data-pb-copylink")) {
        const r = rec(t.getAttribute("data-pb-copylink"));
        if (r && (await copyText(r.url))) showToast("Link copied. One link per reply.");
      } else if (t.hasAttribute("data-pb-studio")) {
        const r = rec(t.getAttribute("data-pb-studio"));
        if (r) { t.disabled = true; await useInStudio(r); t.disabled = false; }
      } else if (t.hasAttribute("data-pb-filter")) {
        hub.pbLogFilter = t.getAttribute("data-pb-filter");
        hub.pbOpenRow = -1;
        renderPlaybook();
      } else if (t.hasAttribute("data-pb-row")) {
        const i = Number(t.getAttribute("data-pb-row"));
        hub.pbOpenRow = hub.pbOpenRow === i ? -1 : i;
        renderPlaybook();
      } else if (t.hasAttribute("data-pb-skip-toggle")) {
        hub.pbSkipOpen = !hub.pbSkipOpen;
        renderPlaybook();
      } else if (t.hasAttribute("data-pb-refresh")) {
        t.disabled = true;
        await ensurePlaybook(true);
        renderPlaybook();
      }
    });
  }

  /* ------------------------------------------------------------------
   * GitHub
   * ------------------------------------------------------------------ */
  async function loadRepos(force) {
    const g = hub.gh;
    if (g.busy) return;
    if (!force && g.repos && Date.now() - g.at < HUB_TTL_MS) return;
    g.busy = true;
    if (hub.platform === "github") renderGithub();
    try {
      const { ok, data } = await api(`/api/social/github/repos${force ? "?refresh=1" : ""}`);
      if (ok && data && data.online) {
        g.repos = data.repos || [];
        g.error = "";
        g.at = Date.now();
        if (!g.selected && g.repos.length && window.innerWidth >= 900) g.selected = g.repos[0].name;
      } else {
        g.error = (data && data.error) || "GitHub is unreachable right now.";
      }
    } catch (_) {
      g.error = "GitHub is unreachable right now.";
    } finally {
      g.busy = false;
    }
    paintSwitchCounts();
    if (hub.platform === "github") {
      renderGithub();
      if (g.selected) loadOverview(g.selected, false);
    }
  }

  async function openGithub() {
    renderGithub();
    await loadRepos(false);
    const g = hub.gh;
    if (!g.selected && g.repos && g.repos.length && window.innerWidth >= 900) g.selected = g.repos[0].name;
    if (g.selected && hub.platform === "github") { renderGithub(); loadOverview(g.selected, false); }
  }

  async function loadOverview(name, force) {
    const g = hub.gh;
    if (!name || g.ovBusy === name) return;
    if (!force && g.overview[name] && g.overview[name].ok) return;
    g.ovBusy = name;
    renderInspector();
    try {
      const { data } = await api(`/api/social/github/repo?name=${encodeURIComponent(name)}${force ? "&refresh=1" : ""}`);
      g.overview[name] = data || { ok: false, error: "No response" };
    } catch (_) {
      g.overview[name] = { ok: false, error: "Unreachable" };
    } finally {
      g.ovBusy = "";
    }
    if (g.selected === name) renderInspector();
  }

  async function loadClosed(name) {
    const g = hub.gh;
    if (g.closed[name]) return;
    g.closed[name] = { loading: true, items: [] };
    renderInspector();
    try {
      const { data } = await api(`/api/social/github/issues?repo=${encodeURIComponent(name)}&state=closed&kind=all`);
      g.closed[name] = { loading: false, items: (data && data.items) || [], error: data && data.ok === false ? (data.error || "Unavailable") : "" };
    } catch (_) {
      g.closed[name] = { loading: false, items: [], error: "Unreachable" };
    }
    if (g.selected === name) renderInspector();
  }

  async function runAudit(name) {
    const g = hub.gh;
    if (g.auditBusy) return;
    g.auditBusy = name;
    renderInspector();
    try {
      const { data } = await api(`/api/social/github/audit?repo=${encodeURIComponent(name)}`);
      g.audit[name] = data || { ok: false };
    } catch (_) {
      g.audit[name] = { ok: false, error: "Unreachable" };
    } finally {
      g.auditBusy = "";
    }
    if (g.selected === name) renderInspector();
  }

  function repoRowHtml(r) {
    const sel = r.name === hub.gh.selected;
    const vis = String(r.visibility || "").toLowerCase();
    return `<button type="button" class="gh-repo ${sel ? "is-selected" : ""}" data-gh-repo="${esc(r.name)}" aria-pressed="${sel}">
      <span class="gh-repo-top">
        <span class="gh-repo-name">${esc(r.name)}</span>
        <span class="hub-pill ${vis === "public" ? "is-public" : ""}">${vis === "public" ? "Public" : vis === "internal" ? "Internal" : "Private"}</span>
      </span>
      ${r.description ? `<span class="gh-repo-desc">${esc(r.description)}</span>` : ""}
      <span class="gh-repo-meta">
        ${r.language ? `<span>${esc(r.language)}</span>` : ""}
        <span><span class="mono">${fmtInt(r.stars)}</span> ${Number(r.stars) === 1 ? "Star" : "Stars"}</span>
        ${r.updated_at ? `<span>Updated ${esc(relAge(r.updated_at))}</span>` : ""}
        ${r.archived ? `<span>Archived</span>` : ""}
      </span>
    </button>`;
  }

  const ossPanel = createOssWorkerPanel({ api, esc, showToast });
  let ghSubTab = "repos"; // "repos" | "worker"

  function syncGhSubTab(el) {
    if (!el) return;
    const shell = el.querySelector(".gh-shell");
    const host = el.querySelector("#oss-worker-panel");
    const bar = el.querySelector("#gh-subtab-bar");
    if (bar) {
      bar.querySelectorAll("[data-gh-subtab]").forEach((btn) => {
        const active = btn.getAttribute("data-gh-subtab") === ghSubTab;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", active ? "true" : "false");
      });
    }
    if (shell) shell.classList.toggle("hidden", ghSubTab !== "repos");
    if (host) {
      host.classList.toggle("hidden", ghSubTab !== "worker");
      if (ghSubTab === "worker") ossPanel.mount(host);
    }
  }

  function ensureGhSubTabs(el) {
    if (!el) return;
    if (!el.querySelector("#gh-subtab-bar")) {
      const bar = document.createElement("div");
      bar.id = "gh-subtab-bar";
      bar.style.cssText = "display:flex;gap:6px;margin:0 0 10px 0;flex:0 0 auto;";
      bar.innerHTML = `
        <button type="button" class="hub-seg is-active" data-gh-subtab="repos" aria-selected="true" style="height:28px;padding:0 10px;font-size:11.5px;">Repos</button>
        <button type="button" class="hub-seg" data-gh-subtab="worker" aria-selected="false" style="height:28px;padding:0 10px;font-size:11.5px;">OSS Worker</button>
        <button type="button" class="hub-seg mc-gh-auto" data-open-automations="1" style="height:28px;padding:0 10px;font-size:11.5px;" title="Living dossiers and heartbeat runbooks">Automations</button>
      `;
      bar.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-open-automations]")) { if (switchPage) switchPage("automations"); return; }
        const btn = ev.target.closest("[data-gh-subtab]");
        if (!btn) return;
        ghSubTab = btn.getAttribute("data-gh-subtab") || "repos";
        syncGhSubTab(el);
      });
      el.prepend(bar);
    }
    if (!el.querySelector("#oss-worker-panel")) {
      const host = document.createElement("div");
      host.id = "oss-worker-panel";
      host.className = "bay-scroll hidden";
      host.style.cssText = "flex:1 1 auto;min-height:0;overflow-y:auto;padding-right:2px;";
      el.appendChild(host);
    }
    syncGhSubTab(el);
  }

  function renderGithub() {
    const el = $("social-pane-github");
    if (!el) return;
    const g = hub.gh;
    if (!el.querySelector(".gh-shell")) {
      el.innerHTML = `<div class="gh-shell">
        <aside class="gh-list-col">
          <div class="gh-list-head">
            <div class="hub-h-row"><h3 class="hub-h">${esc(getPersona().github_owner || getPersona().display_name || "GitHub")}</h3><span class="hub-sub" id="gh-repo-count"></span>
              <button type="button" class="hub-btn hub-btn-ghost" data-gh-refresh title="Refresh repositories">Refresh</button></div>
            <input type="search" class="hub-input" id="gh-repo-search" placeholder="Search repositories" autocomplete="off" spellcheck="false">
          </div>
          <div class="gh-repo-list" id="gh-repo-list"></div>
        </aside>
        <section class="gh-inspector" id="gh-inspector" aria-live="polite"></section>
      </div>`;
      const search = $("gh-repo-search");
      search.value = g.query;
      search.addEventListener("input", () => { g.query = search.value; paintRepoList(); });
    }
    el.querySelector(".gh-shell").classList.toggle("is-inspecting", g.inspecting);
    paintRepoList();
    renderInspector();
    ensureGhSubTabs(el);
  }

  function paintRepoList() {
    const g = hub.gh;
    const list = $("gh-repo-list");
    if (!list) return;
    const cnt = $("gh-repo-count");
    if (cnt) cnt.textContent = g.repos ? `${g.repos.length} Repos` : "";
    if (!g.repos) {
      list.innerHTML = g.error ? calm("GitHub is offline", "The bridge could not list repositories. Try Refresh in a moment.") : `<div class="hub-skel"></div><div class="hub-skel"></div><div class="hub-skel"></div>`;
      return;
    }
    const q = g.query.trim().toLowerCase();
    const rows = g.repos.filter((r) => !q || `${r.name} ${r.description} ${r.language}`.toLowerCase().includes(q));
    list.innerHTML = rows.map(repoRowHtml).join("") || calm("No matching repositories");
  }

  function issueRowHtml(it, repo) {
    const key = `${it.kind}:${it.number}`;
    const open = hub.gh.composer === key;
    return `<div class="gh-issue ${open ? "is-composing" : ""}">
      <div class="gh-issue-main">
        <span class="hub-pill">${it.kind === "pr" ? "PR" : "Issue"}</span>
        <a class="gh-issue-title" href="${esc(safeUrl(it.url))}" target="_blank" rel="noopener noreferrer"><span class="mono">#${it.number}</span> ${esc(it.title)}</a>
        <span class="gh-issue-meta">${it.author ? `<span class="mono">@${esc(it.author)}</span>` : ""}${it.created_at ? ` · ${esc(relAge(it.created_at))}` : ""}</span>
        ${it.state === "OPEN" ? `<button type="button" class="hub-btn" data-gh-compose="${esc(key)}">${open ? "Close" : "Draft Reply"}</button>` : `<span class="hub-pill">${esc(it.state === "MERGED" ? "Merged" : "Closed")}</span>`}
      </div>
      ${open ? `<div class="gh-composer">
        <textarea class="hub-textarea" id="gh-draft" rows="4" maxlength="4000" placeholder="Reply to @${esc(it.author || "author")} in your own words"></textarea>
        <div class="gh-composer-foot">
          <span class="hub-muted">Lands in Comms as Waiting Approval. Nothing posts until you approve it there.</span>
          <button type="button" class="hub-btn hub-btn-primary" data-gh-send="${esc(key)}" ${hub.gh.sending ? "disabled" : ""}>${hub.gh.sending ? "Staging..." : "Send to Approval Gate"}</button>
        </div>
      </div>` : ""}
    </div>`;
  }

  function renderInspector() {
    const el = $("gh-inspector");
    if (!el) return;
    const g = hub.gh;
    const name = g.selected;
    if (!name) {
      el.innerHTML = calm("Pick a repository", "Inspect its About, releases, open issues and PRs, and run the design audit.");
      return;
    }
    const repo = (g.repos || []).find((r) => r.name === name) || { name };
    const ov = g.overview[name];
    const back = `<button type="button" class="hub-btn hub-btn-ghost gh-back" data-gh-back>Back to Repos</button>`;
    if (!ov || g.ovBusy === name) {
      el.innerHTML = `${back}<div class="gh-insp-head"><h3 class="hub-h">${esc(name)}</h3></div><div class="hub-skel"></div><div class="hub-skel"></div>`;
      return;
    }
    if (!ov.ok) {
      el.innerHTML = `${back}<div class="gh-insp-head"><h3 class="hub-h">${esc(name)}</h3></div>${calm("Could not load this repository", ov.error || "Try again in a moment.")}`;
      return;
    }
    const issues = g.issueState === "open"
      ? [...(ov.open_issues || []), ...(ov.open_prs || [])]
      : ((g.closed[name] || {}).items || []);
    const closedState = g.closed[name] || {};
    const audit = g.audit[name];
    const vis = String(ov.visibility || repo.visibility || "").toLowerCase();
    const auditHtml = g.auditBusy === name
      ? `<div class="hub-muted">Auditing against the repo design rules...</div>`
      : audit
        ? (audit.ok
          ? `<div class="gh-audit-sum"><span>${statusDot("pass")}<b class="mono">${audit.summary.pass}</b> Pass</span><span>${statusDot("warn")}<b class="mono">${audit.summary.warn}</b> Warn</span><span>${statusDot("fail")}<b class="mono">${audit.summary.fail}</b> Fail</span></div>
             <div class="hub-checks">${(audit.checks || []).map((c) => `<div class="hub-check">${statusDot(c.status)}<span class="hub-check-name">${esc(c.name)}</span><span class="hub-check-detail">${esc(c.detail)}</span></div>`).join("")}</div>`
          : calm("Audit unavailable", audit.error || "Try again in a moment."))
        : `<div class="hub-muted">Checks About metadata, required docs, badges, root hygiene and README brand rules.</div>`;

    el.innerHTML = `${back}
      <div class="gh-insp-head">
        <div class="gh-insp-title">
          <h3 class="hub-h">${esc(name)}</h3>
          <span class="hub-pill ${vis === "public" ? "is-public" : ""}">${vis === "public" ? "Public" : "Private"}</span>
        </div>
        <div class="gh-insp-actions">
          <a class="hub-btn hub-btn-ghost" href="${esc(safeUrl(ov.url))}" target="_blank" rel="noopener noreferrer">Open on GitHub</a>
          <button type="button" class="hub-btn hub-btn-primary" data-gh-audit ${g.auditBusy ? "disabled" : ""}>Run Design Audit</button>
        </div>
      </div>
      <p class="gh-about">${esc(ov.description || "No About description yet.")}</p>
      ${(ov.topics || []).length ? `<div class="gh-topics">${ov.topics.map((t) => `<span class="hub-chip">${esc(t)}</span>`).join("")}</div>` : ""}
      <div class="gh-facts">
        <div><span class="hub-fact-label">Latest Release</span><span class="mono">${esc(ov.latest_release || "None")}</span></div>
        <div><span class="hub-fact-label">Last Push</span><span>${esc(relAge(ov.pushed_at) || "Unknown")}</span></div>
        <div><span class="hub-fact-label">Stars</span><span class="mono">${fmtInt(ov.stars)}</span></div>
        <div><span class="hub-fact-label">Branch</span><span class="mono">${esc(ov.default_branch || "main")}</span></div>
      </div>
      <div class="gh-split">
        <div class="hub-card">
          <div class="pb-log-head">
            <div class="hub-section-label">Issues &amp; PRs</div>
            <div class="hub-seg-mini">
              <button type="button" class="${g.issueState === "open" ? "is-active" : ""}" data-gh-state="open">Open <span class="mono">${(ov.open_issues || []).length + (ov.open_prs || []).length}</span></button>
              <button type="button" class="${g.issueState === "closed" ? "is-active" : ""}" data-gh-state="closed">Closed</button>
            </div>
          </div>
          ${g.issueState === "closed" && closedState.loading ? `<div class="hub-skel"></div>` : issues.length ? issues.map((it) => issueRowHtml(it, name)).join("") : calm(g.issueState === "open" ? "No open issues or PRs" : "No closed issues or PRs", g.issueState === "open" ? "Nothing waiting on you here." : (closedState.error || ""))}
        </div>
        <div class="hub-card">
          <div class="hub-section-label">Recent Commits</div>
          ${(ov.recent_commits || []).slice(0, 4).map((c) => `<div class="gh-commit"><span class="mono gh-sha">${esc(c.sha)}</span><span class="gh-commit-msg">${esc(c.message)}</span><span class="hub-muted">${esc(relAge(c.date))}</span></div>`).join("") || `<div class="hub-muted">No commits returned.</div>`}
        </div>
      </div>
      <div class="hub-card gh-audit">
        <div class="hub-section-label">Design Audit</div>
        ${auditHtml}
      </div>`;
  }

  async function sendTriage(key) {
    const g = hub.gh;
    const name = g.selected;
    const ov = g.overview[name] || {};
    const [kind, num] = key.split(":");
    const all = [...(ov.open_issues || []), ...(ov.open_prs || [])];
    const it = all.find((x) => x.kind === kind && String(x.number) === num);
    const ta = $("gh-draft");
    const text = ta ? ta.value.trim() : "";
    if (!it || !text) { showToast("Write the reply first.", true); return; }
    g.sending = true;
    const btn = document.querySelector(`[data-gh-send="${CSS.escape(key)}"]`);
    if (btn) { btn.disabled = true; btn.textContent = "Staging..."; }
    try {
      const { ok, data } = await api("/api/social/github/triage", {
        method: "POST",
        body: { repo: name, number: Number(num), kind, draft_reply: text, author: it.author || "", title: it.title || "" },
      });
      if (ok && data && data.ok) {
        g.composer = "";
        showToast("Staged in Comms. Waiting for your approval.", false, { label: "Open Comms", run: () => switchPage("comms") });
        renderInspector();
      } else {
        showToast((data && (data.message || data.error)) || "Could not stage the reply", true);
      }
    } finally {
      g.sending = false;
      const b2 = document.querySelector(`[data-gh-send="${CSS.escape(key)}"]`);
      if (b2) { b2.disabled = false; b2.textContent = "Send to Approval Gate"; }
    }
  }

  function bindGithub() {
    const el = $("social-pane-github");
    if (!el || el.dataset.bound) return;
    el.dataset.bound = "1";
    el.addEventListener("click", (e) => {
      const t = e.target.closest("button");
      if (!t) return;
      const g = hub.gh;
      if (t.hasAttribute("data-gh-repo")) {
        g.selected = t.getAttribute("data-gh-repo");
        g.composer = "";
        g.issueState = "open";
        g.inspecting = true;
        renderGithub();
        loadOverview(g.selected, false);
        if (window.innerWidth < 900) el.scrollTop = 0;
      } else if (t.hasAttribute("data-gh-back")) {
        g.inspecting = false;
        renderGithub();
      } else if (t.hasAttribute("data-gh-refresh")) {
        g.overview = {}; g.closed = {};
        loadRepos(true);
      } else if (t.hasAttribute("data-gh-audit")) {
        runAudit(g.selected);
      } else if (t.hasAttribute("data-gh-state")) {
        g.issueState = t.getAttribute("data-gh-state");
        g.composer = "";
        if (g.issueState === "closed") loadClosed(g.selected);
        renderInspector();
      } else if (t.hasAttribute("data-gh-compose")) {
        const k = t.getAttribute("data-gh-compose");
        g.composer = g.composer === k ? "" : k;
        renderInspector();
        const ta = $("gh-draft");
        if (ta) ta.focus();
      } else if (t.hasAttribute("data-gh-send")) {
        sendTriage(t.getAttribute("data-gh-send"));
      }
    });
  }

  /* ------------------------------------------------------------------
   * Hugging Face
   * ------------------------------------------------------------------ */
  async function loadHf(force) {
    const h = hub.hf;
    if (h.busy) return;
    if (!force && h.data && Date.now() - h.at < HUB_TTL_MS) return;
    h.busy = true;
    if (hub.platform === "hf") renderHf();
    try {
      const { ok, data } = await api(`/api/social/hf${force ? "?refresh=1" : ""}`);
      if (ok && data) { h.data = data; h.at = Date.now(); }
    } catch (_) {
      /* keep the last good snapshot */
    } finally {
      h.busy = false;
    }
    paintSwitchCounts();
    if (hub.platform === "hf") renderHf();
  }

  async function runHfAudit(name) {
    const h = hub.hf;
    if (h.audits[name] && !h.audits[name].loading) { delete h.audits[name]; renderHf(); return; }
    h.audits[name] = { loading: true };
    renderHf();
    try {
      const { data } = await api(`/api/social/hf/audit?target=${encodeURIComponent(name)}`);
      h.audits[name] = data || { ok: false, checks: [] };
    } catch (_) {
      h.audits[name] = { ok: false, checks: [], message: "Unreachable" };
    }
    renderHf();
  }

  function hubListHtml(label, items, emptyHint) {
    return `<div class="hub-card hf-hub-col">
      <div class="hub-section-label">${label} <span class="mono">${items.length}</span></div>
      ${items.length ? items.map((m) => `<a class="hf-hub-item" href="${esc(safeUrl(m.url))}" target="_blank" rel="noopener noreferrer">
          <span class="hf-hub-id mono">${esc(m.id)}</span>
          <span class="hf-hub-meta"><span class="mono">${fmtInt(m.downloads)}</span> downloads · <span class="mono">${fmtInt(m.likes)}</span> likes${m.lastModified ? ` · ${esc(relAge(m.lastModified))}` : ""}${m.private ? " · Private" : ""}</span>
        </a>`).join("") : `<div class="hub-muted">${esc(emptyHint)}</div>`}
    </div>`;
  }

  function renderHf() {
    const el = $("social-pane-hf");
    if (!el) return;
    const h = hub.hf;
    const d = h.data;
    if (!d) {
      el.innerHTML = `<div class="hf-head"><h3 class="hub-h">Hugging Face</h3></div><div class="hub-skel"></div><div class="hub-skel"></div>`;
      return;
    }
    const hubd = d.hub || {};
    const token = d.auth_mode === "token_connected";
    const nPub = (hubd.models || []).length + (hubd.datasets || []).length + (hubd.spaces || []).length;
    const exportsHtml = (d.local_exports || []).map((x) => {
      const a = h.audits[x.name];
      let auditHtml = "";
      if (a && a.loading) auditHtml = `<div class="hf-audit"><div class="hub-muted">Auditing model card...</div></div>`;
      else if (a) {
        auditHtml = `<div class="hf-audit">
          ${a.checks && a.checks.length ? `<div class="hf-audit-score"><span class="mono">${Number(a.score || 0)}</span><span class="hub-muted">/ 100 Card Score</span>
            <span class="gh-audit-sum"><span>${statusDot("pass")}<b class="mono">${a.summary.pass}</b></span><span>${statusDot("warn")}<b class="mono">${a.summary.warn}</b></span><span>${statusDot("fail")}<b class="mono">${a.summary.fail}</b></span></span></div>
          <div class="hub-checks">${a.checks.map((c) => `<div class="hub-check">${statusDot(c.status)}<span class="hub-check-name">${esc(c.name)}</span><span class="hub-check-detail">${esc(c.detail)}</span></div>`).join("")}</div>`
          : `<div class="hub-muted">${esc(a.message || "Audit unavailable.")}</div>`}
        </div>`;
      }
      return `<div class="hf-export ${a && !a.loading ? "is-open" : ""}">
        <div class="hf-export-row">
          <span class="hf-export-name mono">${esc(x.name)}</span>
          <span class="hf-formats">${(x.formats || []).map((f) => `<span class="hub-chip">${esc(f === "OpenVINO IR" ? "OpenVINO" : f)}</span>`).join("")}</span>
          <span class="hf-size mono">${fmtMib(x.size_mib)}</span>
          <span class="hub-pill ${x.has_readme ? "is-public" : "is-muted"}">${x.has_readme ? "Card" : "No Card"}</span>
          <button type="button" class="hub-btn" data-hf-audit="${esc(x.name)}" aria-expanded="${Boolean(a && !a.loading)}">${a && !a.loading ? "Hide Audit" : "Audit Model Card"}</button>
        </div>
        ${auditHtml}
      </div>`;
    }).join("") || calm("No local exports found", "Distilled exports appear here once they land in the export folder.");

    const cache = d.local_cache || [];
    el.innerHTML = `
      <div class="hf-head">
        <div class="hf-head-id">
          <h3 class="hub-h">${esc(d.owner || getPersona().hf_owner || getPersona().display_name || "Account")}</h3>
          <span class="hub-pill ${token ? "is-public" : ""}">${token ? "Token Connected" : "Public Read-Only"}</span>
          <span class="hub-sub">${statusDot(hubd.online ? "pass" : "warn")}${hubd.online ? "Hub Online" : "Hub Unreachable"}</span>
        </div>
        <button type="button" class="hub-btn" data-hf-refresh ${h.busy ? "disabled" : ""}>${h.busy ? "Refreshing..." : "Refresh"}</button>
      </div>
      ${nPub === 0 ? `<div class="hub-card hf-empty-strip">
        <div class="hf-empty-counts"><span class="hub-stat"><b class="mono">0</b> Models</span><span class="hub-stat"><b class="mono">0</b> Datasets</span><span class="hub-stat"><b class="mono">0</b> Spaces</span></div>
        <div class="hub-muted">Nothing published on the Hub yet. When an export is ready, audit its model card below first so it ships clean.</div>
      </div>` : `<div class="hf-hub-grid">
        ${hubListHtml("Models", hubd.models || [], "No public models yet.")}
        ${hubListHtml("Datasets", hubd.datasets || [], "No public datasets yet.")}
        ${hubListHtml("Spaces", hubd.spaces || [], "No public spaces yet.")}
      </div>`}
      <div class="hub-card hf-exports">
        <div class="pb-log-head">
          <div class="hub-section-label">Local Distilled Exports <span class="mono">${(d.local_exports || []).length}</span></div>
          <span class="hub-sub mono">${fmtMib((d.totals || {}).exports_mib)}</span>
        </div>
        ${exportsHtml}
      </div>
      <div class="hub-card hf-cache">
        <button type="button" class="hf-cache-strip" data-hf-cache aria-expanded="${h.cacheOpen}">
          <span class="hub-section-label" style="margin:0">Local HF Cache</span>
          <span class="hub-stat"><b class="mono">${cache.length}</b> Repos</span>
          <span class="hub-stat"><b class="mono">${fmtMib((d.totals || {}).cache_mib)}</b> On Disk</span>
          <span class="hf-cache-toggle">${h.cacheOpen ? "Hide" : "Show"}</span>
        </button>
        ${h.cacheOpen ? `<div class="hf-cache-list">${cache.map((c) => `<div class="hf-cache-row"><span class="mono hf-cache-id">${esc(c.repo_id)}</span><span class="hub-muted">${c.snapshots} snapshot${c.snapshots === 1 ? "" : "s"}</span><span class="mono hf-size">${fmtMib(c.size_mib)}</span></div>`).join("") || `<div class="hub-muted">Cache is empty.</div>`}</div>` : ""}
      </div>`;
  }

  function bindHf() {
    const el = $("social-pane-hf");
    if (!el || el.dataset.bound) return;
    el.dataset.bound = "1";
    el.addEventListener("click", (e) => {
      const t = e.target.closest("button");
      if (!t) return;
      if (t.hasAttribute("data-hf-audit")) runHfAudit(t.getAttribute("data-hf-audit"));
      else if (t.hasAttribute("data-hf-refresh")) loadHf(true);
      else if (t.hasAttribute("data-hf-cache")) { hub.hf.cacheOpen = !hub.hf.cacheOpen; renderHf(); }
    });
  }

  /* ------------------------------------------------------------------
   * Hunts (hardware prospects). Tracking only: nothing is entered from here.
   * ------------------------------------------------------------------ */
  const HUNT_TTL_MS = 20000;
  const HUNT_FIELDS = ["title", "category", "prize", "deadline_nst", "eligibility", "official_url", "rules_url", "identity_track", "next_step", "blocker", "niche_fit"];
  const HUNT_CAT = { challenge: "Challenge", giveaway: "Giveaway", grant: "Grant", watch: "Watch" };
  const HUNT_TRACK = { personal: "Personal", brand: "Public Brand", public_persona: "Public Brand" };
  const HUNT_STATUS = [
    ["new", "New"],
    ["watching", "Watching"],
    ["needs_account", "Needs Account"],
    ["ready", "Ready to Enter"],
    ["entered", "Entered"],
    ["won", "Won"],
    ["passed", "Passed"],
  ];
  const HUNT_FILTERS = [
    ["all", "All"],
    ["needs_action", "Needs Action"],
    ["watching", "Watching"],
    ["entered", "Entered"],
    ["passed", "Passed"],
  ];

  const httpsUrl = (u) => (/^https:\/\/\S+$/.test(String(u || "")) ? String(u) : "");
  const huntHalted = () => Boolean(state.status && state.status.halted);

  function fmtNl(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    try {
      return `${new Intl.DateTimeFormat("en-CA", {
        timeZone: "America/St_Johns",
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
        hour12: true,
      }).format(d)} NL`;
    } catch (_) {
      return "";
    }
  }

  function huntVisible(status, filter) {
    if (filter === "needs_action") return status === "new" || status === "needs_account" || status === "ready";
    if (filter === "watching") return status === "watching";
    if (filter === "entered") return status === "entered" || status === "won";
    if (filter === "passed") return status === "passed";
    return true;
  }

  function readHuntDraft(root) {
    const form = root && root.querySelector("#hunt-add-form");
    if (!form) return null;
    const draft = {};
    HUNT_FIELDS.forEach((key) => {
      const field = form.elements.namedItem(key);
      draft[key] = field ? String(field.value || "") : "";
    });
    return draft;
  }

  function writeHuntDraft(root, draft) {
    const form = root && root.querySelector("#hunt-add-form");
    if (!form || !draft) return;
    HUNT_FIELDS.forEach((key) => {
      const field = form.elements.namedItem(key);
      if (field && draft[key] != null) field.value = draft[key];
    });
  }

  async function loadHunts(force = false) {
    const h = hub.hunts;
    if (h.busy) return;
    if (!force && h.data && Date.now() - h.at < HUNT_TTL_MS) return;
    h.busy = true;
    const pane = $("social-pane-hunts");
    const draft = readHuntDraft(pane);
    try {
      const { ok, data } = await api("/api/social/hunts");
      if (ok && data) {
        h.data = data;
        h.at = Date.now();
        h.error = "";
      } else {
        h.error = (data && (data.message || data.error)) || "Hardware hunts are unavailable right now.";
      }
    } catch (_) {
      h.error = h.data ? "" : "Hardware hunts are unavailable right now.";
    } finally {
      h.busy = false;
      paintSwitchCounts();
      if (hub.platform === "hunts") {
        renderHunts();
        writeHuntDraft($("social-pane-hunts"), draft);
      }
    }
  }

  function lemonadeHtml(spec) {
    const steps = (spec && spec.steps) || [];
    const checks = (spec && spec.checks) || [];
    const stepHtml = steps.map((step) => {
      const title = esc(step.title || "Step");
      const detail = step.detail ? `<span>${esc(step.detail)}</span>` : "";
      return `<li><b>${title}</b>${detail}</li>`;
    }).join("");
    const checkHtml = checks.map((item) => `<li>${esc(typeof item === "string" ? item : (item.label || ""))}</li>`).join("");
    return `<details class="hunt-lemon">
      <summary>Lemonade Benchmark Checklist</summary>
      <div class="hunt-lemon-body">
        ${stepHtml ? `<ol class="hunt-steps">${stepHtml}</ol>` : ""}
        ${checkHtml ? `<ul class="hunt-checks">${checkHtml}</ul>` : ""}
      </div>
    </details>`;
  }

  function huntCard(op, spec) {
    const cat = HUNT_CAT[op.category] || "Giveaway";
    const track = HUNT_TRACK[op.identity_track] || "Personal";
    const verified = Number(op.rules_verified) === 1;
    const official = httpsUrl(op.official_url);
    const options = HUNT_STATUS.map(([value, label]) => `<option value="${value}"${value === op.status ? " selected" : ""}>${label}</option>`).join("");
    const blocker = op.blocker ? `<p class="hunt-blocker"><span>Blocker</span> ${esc(op.blocker)}</p>` : "";
    const lemon = op.slug === "amd-lemonade-challenge" ? lemonadeHtml(spec) : "";
    return `<article class="hunt-card">
      <header class="hunt-card-head">
        <span class="hunt-rank mono">Rank #${Number(op.rank) || 0}</span>
        <h3 class="hunt-title">${esc(op.title || "Untitled prospect")}</h3>
      </header>
      <div class="hunt-pills">
        <span class="hub-pill">${esc(cat)}</span>
        <span class="hub-pill">${esc(track)}</span>
        <span class="hub-pill ${verified ? "is-verified" : "is-unverified"}">${verified ? "Rules Verified" : "Unverified"}</span>
      </div>
      <dl class="hunt-facts">
        <div><dt>Deadline</dt><dd>${esc(op.deadline_nst || "No deadline yet")}</dd></div>
        <div><dt>Prize</dt><dd>${esc(op.prize || "Prize not listed")}</dd></div>
        <div><dt>Eligibility</dt><dd>${esc(op.eligibility || "Eligibility not confirmed")}</dd></div>
      </dl>
      ${blocker}
      ${op.next_step ? `<p class="hunt-next"><span>Next Step</span> ${esc(op.next_step)}</p>` : ""}
      <footer class="hunt-foot">
        ${official ? `<a class="hub-btn hub-btn-ghost" href="${esc(official)}" target="_blank" rel="noopener noreferrer">Official Page</a>` : `<span class="hub-muted">No Official Page Yet</span>`}
        <label class="hunt-status-label">Status
          <select class="hunt-status" data-hunt-status="${Number(op.id)}" aria-label="Status for ${esc(op.title || "prospect")}">${options}</select>
        </label>
      </footer>
      ${lemon}
    </article>`;
  }

  function renderHunts() {
    const el = $("social-pane-hunts");
    if (!el) return;
    const draft = readHuntDraft(el);
    const h = hub.hunts;
    const data = h.data;
    if (!data && h.busy) {
      el.innerHTML = `<div class="hunt-wrap"><div class="hub-skel"></div><div class="hub-skel"></div></div>`;
      return;
    }
    if (!data) {
      el.innerHTML = calm("Hardware hunts are offline", h.error || "The prospect list will load when the desk is reachable.");
      return;
    }
    const pack = data.schedule || {};
    const sched = pack.schedule || null;
    const connected = Boolean(pack.connected);
    let dot = "is-muted";
    let stateLabel = "Not Scheduled";
    let toggleLabel = "Enable";
    if (!connected) {
      stateLabel = "Nod Offline";
      toggleLabel = "Enable";
    } else if (sched && sched.enabled) {
      dot = "is-pass";
      stateLabel = "Enabled";
      toggleLabel = "Pause";
    } else if (sched) {
      dot = "is-warn";
      stateLabel = "Paused";
      toggleLabel = "Enable";
    }
    const next = sched && sched.nextRun ? fmtNl(sched.nextRun) : "";
    const last = (pack.recent_runs || [])[0];
    const lastLine = last && last.status ? `Last run ${esc(String(last.status))}` : "";
    const halted = huntHalted();
    const counts = data.counts || {};
    const filters = HUNT_FILTERS.map(([id, label]) => {
      const n = id === "all" ? counts.all : counts[id];
      const num = Number.isFinite(Number(n)) ? `<span class="mono">${Number(n)}</span>` : "";
      return `<button type="button" class="hunt-filter${h.filter === id ? " is-active" : ""}" data-hunt-filter="${id}">${label} ${num}</button>`;
    }).join("");
    const rows = (data.opportunities || []).filter((op) => huntVisible(String(op.status || ""), h.filter));
    const cards = rows.map((op) => huntCard(op, data.lemonade_spec)).join("") || calm("Nothing in this filter", "Try All to see the full shortlist.");
    const form = h.formOpen ? `<form class="hunt-form" id="hunt-add-form">
      <label>Title <input class="hub-input" name="title" maxlength="180" required placeholder="Prospect title"></label>
      <label>Category <select class="hunt-status" name="category"><option value="giveaway">Giveaway</option><option value="challenge">Challenge</option><option value="grant">Grant</option><option value="watch">Watch</option></select></label>
      <label>Prize <input class="hub-input" name="prize" maxlength="240" placeholder="Prize"></label>
      <label>Deadline <input class="hub-input" name="deadline_nst" maxlength="160" placeholder="NST deadline"></label>
      <label class="hunt-span">Eligibility <input class="hub-input" name="eligibility" maxlength="400" placeholder="Canada / NL eligibility"></label>
      <label>Official URL <input class="hub-input" name="official_url" maxlength="500" placeholder="https://"></label>
      <label>Rules URL <input class="hub-input" name="rules_url" maxlength="500" placeholder="https://"></label>
      <label>Identity <select class="hunt-status" name="identity_track"><option value="personal">Personal</option><option value="public_persona">Public Brand</option></select></label>
      <label>Next Step <input class="hub-input" name="next_step" maxlength="500" placeholder="Next step"></label>
      <label class="hunt-span">Blocker <input class="hub-input" name="blocker" maxlength="500" placeholder="What is in the way"></label>
      <label class="hunt-span">Niche Fit <input class="hub-input" name="niche_fit" maxlength="400" placeholder="Why this fits"></label>
      <div class="hunt-form-actions hunt-span">
        <button type="submit" class="hub-btn hub-btn-primary" ${h.saving ? "disabled" : ""}>Save Prospect</button>
        <span class="hub-muted">Saves as New. Nothing is entered.</span>
      </div>
    </form>` : "";
    el.innerHTML = `<div class="hunt-wrap">
      <section class="hunt-strip" aria-label="Morning hunt schedule">
        <div class="hunt-strip-main">
          <span class="hub-dot ${dot}" aria-hidden="true"></span>
          <div class="hunt-strip-copy">
            <h3 class="hunt-strip-title">Daily Morning Hunt · 8:30 AM NST</h3>
            <p class="hunt-strip-meta">${esc(stateLabel)}${next ? ` · Next run ${esc(next)}` : ""}${lastLine ? ` · ${lastLine}` : ""}</p>
          </div>
        </div>
        <div class="hunt-strip-actions">
          <button type="button" class="hub-btn" id="hunt-toggle" ${h.scheduleBusy ? "disabled" : ""}>${toggleLabel}</button>
          <button type="button" class="hub-btn hub-btn-primary" id="hunt-run-now" ${(halted || h.scheduleBusy) ? "disabled" : ""}>Run Hunt Now</button>
        </div>
        <p class="hunt-halt-note${halted ? "" : " hidden"}" id="hunt-halt-note">HALT is active. Run Hunt Now stays off until HALT is released.</p>
      </section>
      <div class="hunt-tools">
        <div class="hunt-filters" role="tablist" aria-label="Prospect filters">${filters}</div>
        <button type="button" class="hub-btn" id="hunt-add-toggle">${h.formOpen ? "Close" : "+ Add Prospect"}</button>
      </div>
      ${form}
      <div class="hunt-grid">${cards}</div>
    </div>`;
    writeHuntDraft(el, draft);
  }

  async function toggleHuntSchedule() {
    const pack = (hub.hunts.data && hub.hunts.data.schedule) || {};
    const sched = pack.schedule;
    const enabled = !(sched && sched.enabled);
    hub.hunts.scheduleBusy = true;
    renderHunts();
    try {
      const { ok, data } = await api("/api/social/hunts/schedule", { method: "POST", body: { enabled } });
      if (!ok) showToast((data && data.message) || "Could not update the morning hunt.");
      else showToast(enabled ? "Morning hunt enabled." : "Morning hunt paused.");
    } catch (_) {
      return;
    } finally {
      hub.hunts.scheduleBusy = false;
    }
    await loadHunts(true);
  }

  async function runHuntNow() {
    if (huntHalted()) {
      showToast("HALT is active. Release HALT before running the hunt.");
      syncHalt();
      return;
    }
    hub.hunts.scheduleBusy = true;
    renderHunts();
    try {
      const { ok, status, data } = await api("/api/social/hunts/run-now", { method: "POST", body: {} });
      if (status === 423) showToast("HALT is active. Release HALT before running the hunt.");
      else if (!ok) showToast((data && data.message) || "Could not start the morning hunt.");
      else showToast("Morning hunt started. Nothing is entered until you approve it.");
    } catch (_) {
      return;
    } finally {
      hub.hunts.scheduleBusy = false;
    }
    await loadHunts(true);
  }

  async function saveHuntStatus(id, status) {
    try {
      const { ok, data } = await api(`/api/social/hunts/${id}/update`, { method: "POST", body: { status } });
      if (!ok) {
        showToast((data && data.message) || "Could not save that status.");
        await loadHunts(true);
        return;
      }
      if (hub.hunts.data && Array.isArray(hub.hunts.data.opportunities)) {
        const row = hub.hunts.data.opportunities.find((op) => Number(op.id) === Number(id));
        if (row) row.status = status;
        if (data && data.opportunity) {
          const idx = hub.hunts.data.opportunities.findIndex((op) => Number(op.id) === Number(id));
          if (idx >= 0) hub.hunts.data.opportunities[idx] = data.opportunity;
        }
      }
      showToast("Status saved.");
      renderHunts();
    } catch (_) {}
  }

  async function submitHuntForm(form) {
    const body = { status: "new", rules_verified: false };
    HUNT_FIELDS.forEach((key) => {
      const field = form.elements.namedItem(key);
      body[key] = field ? String(field.value || "").trim() : "";
    });
    if (!body.title) {
      showToast("Add a title first.");
      return;
    }
    hub.hunts.saving = true;
    renderHunts();
    try {
      const { ok, data } = await api("/api/social/hunts", { method: "POST", body });
      if (!ok) {
        showToast((data && data.message) || "Could not save that prospect.");
        return;
      }
      hub.hunts.formOpen = false;
      showToast("Prospect saved as New. Nothing was entered.");
      await loadHunts(true);
    } catch (_) {
      /* locked */
    } finally {
      hub.hunts.saving = false;
      if (hub.platform === "hunts") renderHunts();
    }
  }

  function bindHunts() {
    const el = $("social-pane-hunts");
    if (!el || el.dataset.bound) return;
    el.dataset.bound = "1";
    el.addEventListener("click", (e) => {
      const btn = e.target.closest("button");
      if (!btn || !el.contains(btn)) return;
      if (btn.id === "hunt-add-toggle") {
        hub.hunts.formOpen = !hub.hunts.formOpen;
        renderHunts();
      } else if (btn.hasAttribute("data-hunt-filter")) {
        hub.hunts.filter = btn.getAttribute("data-hunt-filter") || "all";
        renderHunts();
      } else if (btn.id === "hunt-toggle") {
        toggleHuntSchedule();
      } else if (btn.id === "hunt-run-now") {
        runHuntNow();
      }
    });
    el.addEventListener("change", (e) => {
      const sel = e.target.closest("[data-hunt-status]");
      if (!sel) return;
      saveHuntStatus(sel.getAttribute("data-hunt-status"), sel.value);
    });
    el.addEventListener("submit", (e) => {
      const form = e.target.closest("#hunt-add-form");
      if (!form) return;
      e.preventDefault();
      submitHuntForm(form);
    });
  }

  function syncHalt() {
    if (hub.platform !== "hunts") return;
    const halted = huntHalted();
    const btn = $("hunt-run-now");
    const note = $("hunt-halt-note");
    if (btn) btn.disabled = halted || hub.hunts.scheduleBusy;
    if (note) note.classList.toggle("hidden", !halted);
    if (hub.platform === "metrics") metricsPanel.render();
  }

  /* ------------------------------------------------------------------
   * Boot
   * ------------------------------------------------------------------ */
  function bind() {
    const sw = $("social-platform-switch");
    if (sw && !sw.dataset.bound) {
      sw.dataset.bound = "1";
      sw.addEventListener("click", (e) => {
        const b = e.target.closest("[data-hub-platform]");
        if (b) setPlatform(b.getAttribute("data-hub-platform"));
      });
    }
    bindPlaybook();
    bindGithub();
    bindHf();
    bindHunts();
  }

  return { bind, onSocialRender, renderPlaybook, playbookBadgeHtml, setPlatform, renderPlatform, ensurePlaybook, syncHalt, getPlaybook: () => hub.pb };
}
