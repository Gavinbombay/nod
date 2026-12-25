/* Cavalier Social Queue Hygiene & Readiness Audit Modal (v78 R14-E + R13-A/B)
 * Fetches read-only GET /api/social/queue-audit?bucket=<all|queue|inbox|scout>
 * and renders interactive Status x Gate intersecting filters, allowlisted
 * privacy_leak_gate category chips, static actionable remediation guidance,
 * and safe remediation checklist copy strictly via createElement/textContent.
 * Zero DB writes, zero auto-post, zero secret or banned-term substring echoes.
 */

const BUCKETS = [
  { id: "all", label: "All Drafts" },
  { id: "queue", label: "Studio / Queue" },
  { id: "inbox", label: "Inbox" },
  { id: "scout", label: "Scout" },
];

const READINESS_META = {
  ready: { label: "READY", pillLabel: "Ready", tone: "emerald" },
  warning: { label: "WARNING", pillLabel: "Warning", tone: "amber" },
  missing_evidence: { label: "MISSING EVIDENCE", pillLabel: "Missing Evidence", tone: "cyan" },
  failed: { label: "FAILED", pillLabel: "Failed", tone: "red" },
};

const STATUS_FILTERS = [
  { id: "all", label: "All", tone: "neutral" },
  { id: "ready", label: "Ready", tone: "emerald" },
  { id: "warning", label: "Warning", tone: "amber" },
  { id: "missing_evidence", label: "Missing Evidence", tone: "cyan" },
  { id: "failed", label: "Failed", tone: "red" },
];

const ALLOWED_PRIVACY_CATEGORIES = new Set([
  "private_ip",
  "local_path",
  "secret_token_shape",
  "mac_address",
  "email_addr",
  "internal_binary_name",
  "persona_banned_term",
  "unknown",
]);

const GATE_REMEDIATION_GUIDE = Object.freeze({
  privacy_leak_gate: "Remove any private network, host path, credential, or persona-restricted identifier before queuing.",
  no_typographic_dashes: "Replace every typographic em or en dash with a comma, colon, or standard ASCII hyphen.",
  dashes: "Replace every typographic em or en dash with a comma, colon, or standard ASCII hyphen.",
  banned_public_phrase: "Rewrite the flagged phrasing to remove banned promotional or internal disclosure wording.",
  ai_disclosure_gate: "Remove prohibited automated-authorship boilerplate and keep copy in direct builder voice.",
  ai_slop_sweep: "Tighten generic filler wording into concrete technical facts and direct phrasing.",
  ai_slop: "Tighten generic filler wording into concrete technical facts and direct phrasing.",
  claims_receipt_sweep: "Attach a verified receipt or evidence link for every numeric claim, or trim unverified numbers.",
  format_media_gate: "Use a single 16:9 image per post (or one 5:2 cover for X Articles) and remove extra media attachments.",
  length_budget: "Trim text to fit the 280-character post budget or split long copy into a reply-chain thread.",
  link_drop_cap: "Reduce external links in this draft or wait until the daily link-drop window resets.",
  target_roster: "Check the reply target handle against your playbook roster and recent reply cadence.",
  voice_anti_hype: "Tone down superlative or hype adjectives and state the measured result plainly.",
  empty_draft: "Write draft body copy before queuing or archive this placeholder entry.",
  media_missing: "Re-attach or regenerate the missing media file inside the approved media workspace.",
  media_path_unsafe: "Select media strictly through the approved media gallery rather than external or symlinked paths.",
  article_cover_missing: "Attach a 5:2 (1500x600) cover image before publishing this X Article.",
  article_cover_aspect: "Replace the article cover with a clean 5:2 (1500x600) aspect-ratio image.",
  article_h2_flattening: "Convert secondary H2 headings to top-level H1 headings so mobile X Articles render section breaks.",
  article_missing_h1: "Add at least one top-level H1 heading to structure the X Article body.",
  media_path: "Verify the attached media asset exists and uses a single 16:9 or 5:2 image format.",
});

const PRIVACY_CATEGORY_GUIDE = Object.freeze({
  private_ip: "Replace any private LAN or loopback IP address with a generic placeholder or remove it.",
  local_path: "Strip local filesystem directories and mount paths so only public repo-relative paths remain.",
  secret_token_shape: "Remove any API key, bearer token, or credential-shaped string immediately and rotate if exposed.",
  mac_address: "Remove hardware MAC addresses from logs, screenshots, and post copy.",
  email_addr: "Remove personal or internal email addresses from public draft text.",
  internal_binary_name: "Replace internal service binary names with the public project name Diffuser.",
  persona_banned_term: "Open the draft in Studio and remove any persona-restricted private names or disallowed terms.",
  unknown: "Inspect the draft in Studio for private identifiers or sensitive strings before queuing.",
});

const DEFAULT_GATE_GUIDE = "Open this draft in Studio and resolve the flagged preflight rule before queuing.";

function getGateGuide(gate) {
  const k = String(gate || "").trim();
  return Object.prototype.hasOwnProperty.call(GATE_REMEDIATION_GUIDE, k)
    ? GATE_REMEDIATION_GUIDE[k]
    : DEFAULT_GATE_GUIDE;
}

function getPrivacyCategoryGuide(cat) {
  const k = String(cat || "").trim().toLowerCase();
  if (!ALLOWED_PRIVACY_CATEGORIES.has(k)) return "";
  return Object.prototype.hasOwnProperty.call(PRIVACY_CATEGORY_GUIDE, k)
    ? PRIVACY_CATEGORY_GUIDE[k]
    : PRIVACY_CATEGORY_GUIDE.unknown;
}

function normalizeReadiness(draft) {
  const k = String((draft && draft.readiness) || "ready").toLowerCase();
  return Object.prototype.hasOwnProperty.call(READINESS_META, k) ? k : "ready";
}

function sanitizePrivacyCategories(raw) {
  if (!Array.isArray(raw)) return [];
  const out = new Set();
  for (const item of raw) {
    const s = String(item || "").trim().toLowerCase();
    if (ALLOWED_PRIVACY_CATEGORIES.has(s)) out.add(s);
  }
  return [...out].sort();
}

function sanitizeId(val) {
  const s = String(val || "").trim().replace(/[\r\n\t[\]]+/g, "").slice(0, 96);
  return s || "unknown";
}

function sanitizeToken(val, fallback) {
  const s = String(val || "").trim().replace(/[^a-zA-Z0-9_.[\]-]/g, "").slice(0, 64);
  return s || fallback;
}

function draftGates(draft) {
  const set = new Set();
  const findings = Array.isArray(draft && draft.findings) ? draft.findings : [];
  for (const f of findings) {
    if (!f || typeof f !== "object") continue;
    const g = String(f.gate || "").trim();
    if (g) set.add(g);
  }
  return set;
}

function collectPrivacyCategoriesFromDrafts(draftList) {
  const cats = new Set();
  for (const d of draftList) {
    const findings = Array.isArray(d && d.findings) ? d.findings : [];
    for (const f of findings) {
      if (!f || typeof f !== "object") continue;
      if (String(f.gate || "").trim() !== "privacy_leak_gate") continue;
      for (const c of sanitizePrivacyCategories(f.categories)) cats.add(c);
    }
  }
  return [...cats].sort();
}

function collectCardGuidance(findings, activeGate) {
  const seen = new Set();
  const rows = [];
  for (const f of findings) {
    if (!f || typeof f !== "object") continue;
    const gate = String(f.gate || "").trim();
    if (!gate) continue;
    if (activeGate !== "all" && gate !== activeGate) continue;
    if (gate === "privacy_leak_gate") {
      const cats = sanitizePrivacyCategories(f.categories);
      if (cats.length) {
        for (const cat of cats) {
          const key = `cat:${cat}`;
          if (seen.has(key)) continue;
          seen.add(key);
          rows.push({ key: cat, isCategory: true, text: getPrivacyCategoryGuide(cat) });
        }
        continue;
      }
    }
    const key = `gate:${gate}`;
    if (seen.has(key)) continue;
    seen.add(key);
    rows.push({ key: sanitizeToken(gate, "gate"), isCategory: false, text: getGateGuide(gate) });
  }
  return rows;
}

function formatChecklistFinding(f) {
  const gate = sanitizeToken(f && f.gate, "gate");
  const field = sanitizeToken(f && f.field, "field");
  const cnt = Math.max(1, Number((f && f.count) || 1) || 1);
  const cats = gate === "privacy_leak_gate" ? sanitizePrivacyCategories(f && f.categories) : [];
  const suffix = cats.length ? `(${cats.join(", ")}, x${cnt})` : `(x${cnt})`;
  return `${gate} \u00b7 ${field} ${suffix}`;
}

function buildFilteredChecklist(filteredDrafts, activeGate) {
  const lines = [];
  for (const d of filteredDrafts) {
    if (!d || typeof d !== "object") continue;
    const id = sanitizeId(d.id);
    const rd = normalizeReadiness(d);
    const rawFindings = Array.isArray(d.findings)
      ? d.findings.filter((f) => f && typeof f === "object")
      : [];
    const scoped = activeGate !== "all"
      ? rawFindings.filter((f) => String(f.gate || "").trim() === activeGate)
      : rawFindings;
    const items = scoped.length ? scoped : rawFindings;
    if (!items.length) {
      lines.push(`- [ ] ${id} [${rd}]: ready (x0)`);
    } else {
      lines.push(`- [ ] ${id} [${rd}]: ${items.map(formatChecklistFinding).join("; ")}`);
    }
  }
  return lines.join("\n");
}

async function copyPlainText(text) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {}
  }
  let ta = null;
  try {
    ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.className = "qa-sr-copy";
    document.body.appendChild(ta);
    ta.select();
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    if (ta && ta.parentNode) ta.parentNode.removeChild(ta);
  }
}

export function createQueueAuditModal({ api, onOpenDraft }) {
  let root = null;
  let bodyEl = null;
  let subEl = null;
  let bucketBarEl = null;
  let closeBtnEl = null;
  let activeBucket = "all";
  let activeStatus = "all";
  let activeGate = "all";
  let lastData = null;
  let copyTimer = null;
  let reqSeq = 0;
  let lastFocus = null;

  function clearCopyTimer() {
    if (copyTimer) {
      window.clearTimeout(copyTimer);
      copyTimer = null;
    }
  }

  function onKey(e) {
    if (e.key === "Escape" && root && !root.hidden) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }

  function close() {
    reqSeq += 1;
    clearCopyTimer();
    if (!root || root.hidden) return false;
    root.hidden = true;
    if (bodyEl) bodyEl.textContent = "";
    document.removeEventListener("keydown", onKey, true);
    if (lastFocus && typeof lastFocus.focus === "function" && document.contains(lastFocus)) {
      try { lastFocus.focus(); } catch {}
    }
    lastFocus = null;
    return true;
  }

  function ensureDom() {
    if (root) return;
    root = document.createElement("div");
    root.className = "qa-modal";
    root.id = "queue-audit-modal";
    root.hidden = true;
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-labelledby", "qa-modal-title");

    const panel = document.createElement("div");
    panel.className = "qa-panel";

    const head = document.createElement("div");
    head.className = "qa-head";
    const titles = document.createElement("div");
    titles.className = "qa-titles";
    const h = document.createElement("div");
    h.className = "qa-title mono";
    h.id = "qa-modal-title";
    h.textContent = "Social Queue Hygiene Audit";
    subEl = document.createElement("div");
    subEl.className = "qa-sub mono";
    subEl.textContent = "Read-only \u00b7 Zero DB writes \u00b7 Zero auto-post";
    titles.appendChild(h);
    titles.appendChild(subEl);

    const headBtns = document.createElement("div");
    headBtns.className = "qa-head-btns";
    const refBtn = document.createElement("button");
    refBtn.type = "button";
    refBtn.className = "hw-btn hw-btn-sm";
    refBtn.textContent = "Refresh";
    refBtn.addEventListener("click", () => loadAudit(activeBucket));
    closeBtnEl = document.createElement("button");
    closeBtnEl.type = "button";
    closeBtnEl.className = "hw-btn hw-btn-sm qa-close-btn";
    closeBtnEl.textContent = "Close";
    closeBtnEl.addEventListener("click", close);
    headBtns.appendChild(refBtn);
    headBtns.appendChild(closeBtnEl);
    head.appendChild(titles);
    head.appendChild(headBtns);

    bucketBarEl = document.createElement("div");
    bucketBarEl.className = "qa-buckets";
    bucketBarEl.setAttribute("role", "tablist");
    bucketBarEl.setAttribute("aria-label", "Audit bucket");

    bodyEl = document.createElement("div");
    bodyEl.className = "qa-body";

    panel.appendChild(head);
    panel.appendChild(bucketBarEl);
    panel.appendChild(bodyEl);
    root.appendChild(panel);
    document.body.appendChild(root);

    root.addEventListener("click", (e) => { if (e.target === root) close(); });
    window.addEventListener("cavalier:locked", () => { if (root && !root.hidden) close(); });
  }

  function renderBuckets() {
    if (!bucketBarEl) return;
    bucketBarEl.textContent = "";
    BUCKETS.forEach((b) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `qa-bucket-btn mono${activeBucket === b.id ? " is-active" : ""}`;
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(activeBucket === b.id));
      btn.setAttribute("data-qa-bucket", b.id);
      btn.textContent = b.label;
      btn.addEventListener("click", () => {
        activeBucket = b.id;
        activeStatus = "all";
        activeGate = "all";
        renderBuckets();
        loadAudit(b.id);
      });
      bucketBarEl.appendChild(btn);
    });
  }

  function renderResults(data) {
    if (!bodyEl) return;
    clearCopyTimer();
    lastData = data;
    bodyEl.textContent = "";
    const sum = data && data.summary && typeof data.summary === "object" ? data.summary : {};
    const drafts = (Array.isArray(data && data.drafts) ? data.drafts : [])
      .filter((d) => d && typeof d === "object");

    const gateSet = new Set();
    if (sum.gate_counts && typeof sum.gate_counts === "object") {
      for (const k of Object.keys(sum.gate_counts)) {
        const g = String(k || "").trim();
        if (g) gateSet.add(g);
      }
    }
    const totalGateDrafts = new Map();
    for (const d of drafts) {
      for (const g of draftGates(d)) {
        gateSet.add(g);
        totalGateDrafts.set(g, (totalGateDrafts.get(g) || 0) + 1);
      }
    }
    if (activeGate !== "all" && !gateSet.has(activeGate)) {
      activeGate = "all";
    }

    const gateMatched = activeGate === "all"
      ? drafts
      : drafts.filter((d) => draftGates(d).has(activeGate));
    const statusCounts = { all: gateMatched.length, ready: 0, warning: 0, missing_evidence: 0, failed: 0 };
    if (drafts.length === 0 && activeGate === "all") {
      statusCounts.ready = Number(sum.ready || 0);
      statusCounts.warning = Number(sum.warning || 0);
      statusCounts.missing_evidence = Number(sum.missing_evidence || 0);
      statusCounts.failed = Number(sum.failed || 0);
      statusCounts.all = statusCounts.ready + statusCounts.warning + statusCounts.missing_evidence + statusCounts.failed;
    } else {
      for (const d of gateMatched) {
        statusCounts[normalizeReadiness(d)] += 1;
      }
    }

    const statusMatched = activeStatus === "all"
      ? drafts
      : drafts.filter((d) => normalizeReadiness(d) === activeStatus);
    const gateCountsInStatus = new Map();
    for (const g of gateSet) gateCountsInStatus.set(g, 0);
    for (const d of statusMatched) {
      for (const g of draftGates(d)) {
        gateCountsInStatus.set(g, (gateCountsInStatus.get(g) || 0) + 1);
      }
    }
    const sortedGates = [...gateSet].sort((a, b) => {
      const diff = (totalGateDrafts.get(b) || 0) - (totalGateDrafts.get(a) || 0);
      return diff !== 0 ? diff : a.localeCompare(b);
    });

    const filteredDrafts = drafts.filter((d) => {
      if (activeStatus !== "all" && normalizeReadiness(d) !== activeStatus) return false;
      if (activeGate !== "all" && !draftGates(d).has(activeGate)) return false;
      return true;
    });

    // 1. Clickable Status filter pills bar
    const summaryBar = document.createElement("div");
    summaryBar.className = "qa-summary mono";
    summaryBar.setAttribute("role", "group");
    summaryBar.setAttribute("aria-label", "Filter by readiness status");
    STATUS_FILTERS.forEach((st) => {
      const btn = document.createElement("button");
      const isActive = activeStatus === st.id;
      btn.type = "button";
      btn.className = `qa-filter-pill is-${st.tone}${isActive ? " is-active" : ""}`;
      btn.setAttribute("aria-pressed", String(isActive));
      btn.setAttribute("data-qa-status", st.id);
      btn.textContent = `${st.label}: ${Number(statusCounts[st.id] || 0)}`;
      btn.addEventListener("click", () => {
        activeStatus = (activeStatus === st.id && st.id !== "all") ? "all" : st.id;
        renderResults(lastData);
      });
      summaryBar.appendChild(btn);
    });
    const note = document.createElement("span");
    note.className = "qa-ro-note";
    const ms = data && data.elapsed_ms != null ? ` \u00b7 ${Number(data.elapsed_ms)}ms` : "";
    note.textContent = `Zero writes / Read-only${ms}`;
    summaryBar.appendChild(note);
    bodyEl.appendChild(summaryBar);

    // 2. Clickable Gate filter chips bar
    if (sortedGates.length > 0) {
      const gateBar = document.createElement("div");
      gateBar.className = "qa-gate-bar mono";
      gateBar.setAttribute("role", "group");
      gateBar.setAttribute("aria-label", "Filter by audit gate");

      const allGateBtn = document.createElement("button");
      allGateBtn.type = "button";
      allGateBtn.className = `qa-gate-chip${activeGate === "all" ? " is-active" : ""}`;
      allGateBtn.setAttribute("aria-pressed", String(activeGate === "all"));
      allGateBtn.setAttribute("data-qa-gate", "all");
      allGateBtn.textContent = `All Gates (${statusMatched.length})`;
      allGateBtn.addEventListener("click", () => {
        activeGate = "all";
        renderResults(lastData);
      });
      gateBar.appendChild(allGateBtn);

      sortedGates.forEach((g) => {
        const isActive = activeGate === g;
        const cnt = drafts.length === 0 && activeStatus === "all"
          ? Number((sum.gate_counts && sum.gate_counts[g]) || 0)
          : Number(gateCountsInStatus.get(g) || 0);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `qa-gate-chip${g === "privacy_leak_gate" ? " is-privacy" : ""}${isActive ? " is-active" : ""}`;
        btn.setAttribute("aria-pressed", String(isActive));
        btn.setAttribute("data-qa-gate", g);
        btn.setAttribute("title", getGateGuide(g));
        btn.textContent = `${g} (${cnt})`;
        btn.addEventListener("click", () => {
          activeGate = activeGate === g ? "all" : g;
          renderResults(lastData);
        });
        gateBar.appendChild(btn);
      });
      bodyEl.appendChild(gateBar);
    }

    // 2b. Static Actionable Rule Remediation Banner for the active gate filter (R14-E)
    if (activeGate !== "all") {
      const safeGateLabel = sanitizeToken(activeGate, "gate");
      const banner = document.createElement("div");
      banner.className = `qa-guide-banner${activeGate === "privacy_leak_gate" ? " is-privacy" : ""}`;
      banner.setAttribute("role", "note");
      banner.setAttribute("data-qa-remediation-banner", "1");
      banner.setAttribute("data-qa-guide-gate", safeGateLabel);

      const mainRow = document.createElement("div");
      mainRow.className = "qa-guide-row";
      const lbl = document.createElement("span");
      lbl.className = "qa-guide-label mono";
      lbl.textContent = `How to fix \u00b7 ${safeGateLabel}`;
      const txt = document.createElement("span");
      txt.className = "qa-guide-text";
      txt.textContent = getGateGuide(activeGate);
      mainRow.appendChild(lbl);
      mainRow.appendChild(txt);
      banner.appendChild(mainRow);

      if (activeGate === "privacy_leak_gate") {
        const activeCats = collectPrivacyCategoriesFromDrafts(
          filteredDrafts.length ? filteredDrafts : gateMatched,
        );
        if (activeCats.length) {
          const catList = document.createElement("div");
          catList.className = "qa-guide-cats";
          activeCats.forEach((cat) => {
            const cRow = document.createElement("div");
            cRow.className = "qa-guide-cat-row";
            cRow.setAttribute("data-qa-guide-cat", cat);
            const cPill = document.createElement("span");
            cPill.className = "qa-cat-chip mono";
            cPill.textContent = cat;
            const cTxt = document.createElement("span");
            cTxt.className = "qa-guide-text";
            cTxt.textContent = getPrivacyCategoryGuide(cat);
            cRow.appendChild(cPill);
            cRow.appendChild(cTxt);
            catList.appendChild(cRow);
          });
          banner.appendChild(catList);
        }
      }
      bodyEl.appendChild(banner);
    }

    // 3. Filter count + Reset + Copy filtered checklist toolbar
    const toolbar = document.createElement("div");
    toolbar.className = "qa-toolbar mono";
    const countNote = document.createElement("span");
    countNote.className = "qa-count-note";
    const isFiltered = activeStatus !== "all" || activeGate !== "all";
    countNote.textContent = isFiltered
      ? `Showing ${filteredDrafts.length} of ${drafts.length} drafts`
      : `Showing ${drafts.length} drafts`;
    toolbar.appendChild(countNote);

    const tbBtns = document.createElement("div");
    tbBtns.className = "qa-toolbar-btns";
    if (isFiltered) {
      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.className = "hw-btn hw-btn-sm";
      resetBtn.setAttribute("data-qa-reset-filters", "1");
      resetBtn.textContent = "Reset filters";
      resetBtn.addEventListener("click", () => {
        activeStatus = "all";
        activeGate = "all";
        renderResults(lastData);
      });
      tbBtns.appendChild(resetBtn);
    }

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "hw-btn hw-btn-sm qa-copy-btn";
    copyBtn.setAttribute("data-qa-copy-checklist", "1");
    copyBtn.textContent = "Copy filtered checklist";
    copyBtn.disabled = filteredDrafts.length === 0;
    copyBtn.addEventListener("click", async () => {
      if (!filteredDrafts.length) return;
      const payload = buildFilteredChecklist(filteredDrafts, activeGate);
      const ok = await copyPlainText(payload);
      clearCopyTimer();
      copyBtn.textContent = ok
        ? `Copied (${filteredDrafts.length})`
        : "Copy unavailable";
      copyTimer = window.setTimeout(() => {
        copyBtn.textContent = "Copy filtered checklist";
        copyTimer = null;
      }, 1800);
    });
    tbBtns.appendChild(copyBtn);
    toolbar.appendChild(tbBtns);
    bodyEl.appendChild(toolbar);

    if (!drafts.length) {
      const empty = document.createElement("div");
      empty.className = "qa-empty mono";
      empty.textContent = "No banked non-shipped drafts in this bucket.";
      bodyEl.appendChild(empty);
      return;
    }

    if (!filteredDrafts.length) {
      const empty = document.createElement("div");
      empty.className = "qa-empty mono";
      empty.textContent = "No drafts match the active status and gate filters.";
      bodyEl.appendChild(empty);
      return;
    }

    const list = document.createElement("div");
    list.className = "qa-draft-list";
    filteredDrafts.forEach((d) => {
      const rdKey = normalizeReadiness(d);
      const rdMeta = READINESS_META[rdKey] || READINESS_META.ready;

      const card = document.createElement("div");
      card.className = `qa-draft-card is-${rdKey}`;
      card.setAttribute("data-qa-draft", String(d.id || ""));

      const top = document.createElement("div");
      top.className = "qa-draft-top";
      const left = document.createElement("div");
      left.className = "qa-draft-meta";
      const idLine = document.createElement("div");
      idLine.className = "qa-draft-id mono";
      idLine.textContent = `${String(d.id || "")} \u00b7 ${String(d.kind || "draft")} \u00b7 ${String(d.status || "")}`;
      const ttl = document.createElement("div");
      ttl.className = "qa-draft-title";
      ttl.textContent = String(d.title || d.id || "Untitled draft");
      left.appendChild(idLine);
      left.appendChild(ttl);

      const right = document.createElement("div");
      right.className = "qa-draft-actions";
      const badge = document.createElement("span");
      badge.className = `mc-badge is-${rdMeta.tone} mono`;
      badge.textContent = rdMeta.label;
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "hw-btn hw-btn-sm";
      openBtn.setAttribute("data-qa-open", String(d.id || ""));
      openBtn.textContent = "Open in Studio";
      openBtn.addEventListener("click", () => {
        close();
        if (typeof onOpenDraft === "function") onOpenDraft(d);
      });
      right.appendChild(badge);
      right.appendChild(openBtn);
      top.appendChild(left);
      top.appendChild(right);
      card.appendChild(top);

      const findings = Array.isArray(d.findings) ? d.findings : [];
      if (findings.length) {
        const fw = document.createElement("div");
        fw.className = "qa-findings mono";
        findings.forEach((f) => {
          if (!f || typeof f !== "object") return;
          const gate = String(f.gate || "gate");
          const fSt = String(f.status || "warning").toLowerCase();
          const fTone = fSt === "failed" ? "red" : fSt === "missing_evidence" ? "cyan" : "amber";
          const chip = document.createElement("span");
          chip.className = `qa-finding-chip is-${fTone}${activeGate !== "all" && activeGate === gate ? " is-matched" : ""}`;
          chip.setAttribute("title", getGateGuide(gate));
          const cnt = f.count != null ? ` (${Number(f.count)})` : "";
          chip.textContent = `${gate} \u00b7 ${String(f.field || "field")} \u00b7 ${fSt}${cnt}`;
          fw.appendChild(chip);

          if (gate === "privacy_leak_gate") {
            const cats = sanitizePrivacyCategories(f.categories);
            cats.forEach((cat) => {
              const catChip = document.createElement("span");
              catChip.className = "qa-cat-chip";
              catChip.setAttribute("data-qa-privacy-cat", cat);
              catChip.setAttribute("title", getPrivacyCategoryGuide(cat));
              catChip.textContent = cat;
              fw.appendChild(catChip);
            });
          }
        });
        card.appendChild(fw);

        const guideRows = collectCardGuidance(findings, activeGate);
        if (guideRows.length) {
          const guideWrap = document.createElement("div");
          guideWrap.className = "qa-card-guide";
          guideWrap.setAttribute("data-qa-card-guide", "1");
          guideRows.forEach((gRow) => {
            const line = document.createElement("div");
            line.className = "qa-card-guide-line";
            const tag = document.createElement("span");
            tag.className = `qa-card-guide-tag mono${gRow.isCategory ? " is-cat" : ""}`;
            tag.textContent = `${gRow.key}:`;
            const body = document.createElement("span");
            body.className = "qa-card-guide-text";
            body.textContent = gRow.text;
            line.appendChild(tag);
            line.appendChild(body);
            guideWrap.appendChild(line);
          });
          card.appendChild(guideWrap);
        }
      }
      list.appendChild(card);
    });
    bodyEl.appendChild(list);
  }

  async function loadAudit(bucket = "all") {
    reqSeq += 1;
    const mySeq = reqSeq;
    clearCopyTimer();
    if (bodyEl) {
      bodyEl.textContent = "";
      const ld = document.createElement("div");
      ld.className = "qa-empty mono";
      ld.setAttribute("role", "status");
      ld.textContent = "Scanning banked drafts read-only...";
      bodyEl.appendChild(ld);
    }
    try {
      const res = await api(`/api/social/queue-audit?bucket=${encodeURIComponent(bucket)}`);
      if (mySeq !== reqSeq) return;
      if (!res || !res.ok || !res.data) {
        if (bodyEl) {
          bodyEl.textContent = "";
          const err = document.createElement("div");
          err.className = "qa-empty is-error mono";
          err.setAttribute("role", "alert");
          err.textContent = (res && res.data && (res.data.message || res.data.error)) || "Queue audit unavailable.";
          bodyEl.appendChild(err);
        }
        return;
      }
      renderResults(res.data);
    } catch {
      if (mySeq !== reqSeq) return;
      if (bodyEl) {
        bodyEl.textContent = "";
        const err = document.createElement("div");
        err.className = "qa-empty is-error mono";
        err.setAttribute("role", "alert");
        err.textContent = "Queue audit request failed.";
        bodyEl.appendChild(err);
      }
    }
  }

  function open(bucket = "all") {
    ensureDom();
    activeBucket = BUCKETS.some((b) => b.id === bucket) ? bucket : "all";
    activeStatus = "all";
    activeGate = "all";
    if (root.hidden) {
      lastFocus = document.activeElement;
      root.hidden = false;
      document.addEventListener("keydown", onKey, true);
    }
    renderBuckets();
    if (closeBtnEl) closeBtnEl.focus();
    loadAudit(activeBucket);
  }

  return { open, close, isOpen: () => Boolean(root && !root.hidden) };
}
