/* Cavalier Social Queue Hygiene & Readiness Audit Modal (v79 R16-C + R14-E + R13-A/B)
 * Fetches read-only GET /api/social/queue-audit?bucket=<all|queue|inbox|scout>
 * or ?draft_id=<id> and renders interactive Status x Gate intersecting filters,
 * allowlisted privacy_leak_gate category chips, static actionable remediation guidance,
 * safe remediation checklist copy, and the canonical 4-field SHA-256-bound Studio
 * Hygiene Badge strictly via createElement/textContent.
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

const DRAFT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/;
const SHA256_HEX_RE = /^[a-f0-9]{64}$/;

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

export function normalizeInspectedField(value) {
  return String(value == null ? "" : value)
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n")
    .trim();
}

export function canonicalInspectedJson(articleTitle, body, mediaPath, coverPath) {
  return JSON.stringify([
    normalizeInspectedField(articleTitle),
    normalizeInspectedField(body),
    normalizeInspectedField(mediaPath),
    normalizeInspectedField(coverPath),
  ]);
}

async function computeCanonicalSha256Hex(canonicalJson) {
  if (
    typeof crypto === "undefined" ||
    !crypto ||
    !crypto.subtle ||
    typeof crypto.subtle.digest !== "function" ||
    typeof TextEncoder === "undefined"
  ) {
    return "";
  }
  try {
    const bytes = new TextEncoder().encode(String(canonicalJson || ""));
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    const arr = new Uint8Array(digest);
    let hex = "";
    for (let i = 0; i < arr.length; i += 1) {
      hex += arr[i].toString(16).padStart(2, "0");
    }
    return hex;
  } catch {
    return "";
  }
}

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

function sanitizeDraftId(raw) {
  const s = String(raw || "").trim();
  return DRAFT_ID_RE.test(s) ? s : "";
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

function pickPrimaryFindingGate(findings) {
  if (!Array.isArray(findings) || !findings.length) return "all";
  const valid = findings.filter((f) => f && typeof f === "object" && String(f.gate || "").trim());
  if (!valid.length) return "all";
  const priv = valid.find((f) => String(f.gate).trim() === "privacy_leak_gate");
  if (priv) return "privacy_leak_gate";
  const failed = valid.find((f) => String(f.status || "").toLowerCase() === "failed");
  if (failed) return String(failed.gate).trim();
  const miss = valid.find((f) => String(f.status || "").toLowerCase() === "missing_evidence");
  if (miss) return String(miss.gate).trim();
  return String(valid[0].gate).trim();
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

function fmtSignedDelta(val) {
  const n = Number(val || 0);
  if (!Number.isFinite(n) || n === 0) return "0";
  return n > 0 ? `+${n}` : String(n);
}

function shortSha8(val) {
  return typeof val === "string" && SHA256_HEX_RE.test(val) ? val.slice(0, 8) : "none";
}

function formatReadinessShort(val) {
  if (!val) return "none";
  const k = String(val).trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(READINESS_META, k) ? READINESS_META[k].label : sanitizeToken(k, "unknown");
}

function renderPreflightDiffPanel(diffState, onClose) {
  const wrap = document.createElement("div");
  wrap.className = "qa-diff-panel";
  wrap.setAttribute("data-qa-diff-panel", "1");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Read-only preflight diff");

  const head = document.createElement("div");
  head.className = "qa-diff-head";
  const titleEl = document.createElement("div");
  titleEl.className = "qa-diff-title mono";
  titleEl.textContent = diffState.label || "Preflight Gate Diff";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "hw-btn hw-btn-sm";
  closeBtn.setAttribute("data-qa-diff-close", "1");
  closeBtn.textContent = "Close diff";
  closeBtn.addEventListener("click", onClose);
  head.appendChild(titleEl);
  head.appendChild(closeBtn);
  wrap.appendChild(head);

  if (diffState.loading) {
    const ld = document.createElement("div");
    ld.className = "qa-diff-note mono";
    ld.setAttribute("role", "status");
    ld.textContent = "Comparing gate snapshots read-only...";
    wrap.appendChild(ld);
    return wrap;
  }

  if (diffState.error) {
    const err = document.createElement("div");
    err.className = "qa-diff-note is-error mono";
    err.setAttribute("role", "alert");
    err.textContent = String(diffState.error);
    wrap.appendChild(err);
    return wrap;
  }

  const d = diffState.data && typeof diffState.data === "object" ? diffState.data : null;
  if (!d) return wrap;

  const status = String(d.status || "compared");
  wrap.setAttribute("data-qa-diff-status", status);

  if (status === "no_proofed_snapshot") {
    const notice = document.createElement("div");
    notice.className = "qa-diff-notice mono";
    notice.setAttribute("data-qa-no-snapshot", "1");
    notice.textContent = "No proofed snapshot saved yet. Showing current read-only gates (0 DB writes).";
    wrap.appendChild(notice);
  }

  // Summary transition + deltas + 8-hex SHA row
  const metaRow = document.createElement("div");
  metaRow.className = "qa-diff-meta mono";

  const rdBefore = formatReadinessShort(d.readiness_before);
  const rdAfter = formatReadinessShort(d.readiness_after);
  const dir = String(d.readiness_direction || "unknown").toLowerCase();
  wrap.setAttribute("data-qa-diff-direction", dir);
  const dirTone = dir === "improved" ? "emerald" : dir === "regressed" ? "red" : "muted";

  const rdChip = document.createElement("span");
  rdChip.className = `mc-badge is-${dirTone}`;
  rdChip.setAttribute("data-qa-diff-readiness", `${rdBefore}->${rdAfter}`);
  rdChip.textContent = `${rdBefore} -> ${rdAfter} (${dir})`;
  metaRow.appendChild(rdChip);

  const shaBefore = shortSha8(d.sha256_before || d.sha256_a);
  const shaAfter = shortSha8(d.sha256_after || d.sha256_b);
  const shaChip = document.createElement("span");
  shaChip.className = "qa-diff-stat";
  shaChip.setAttribute("data-qa-diff-sha", `${shaBefore}->${shaAfter}`);
  shaChip.textContent = `sha ${shaBefore} -> ${shaAfter}`;
  metaRow.appendChild(shaChip);

  const charChip = document.createElement("span");
  charChip.className = "qa-diff-stat";
  charChip.textContent = `chars ${fmtSignedDelta(d.char_delta)}`;
  metaRow.appendChild(charChip);

  const claimChip = document.createElement("span");
  claimChip.className = "qa-diff-stat";
  claimChip.textContent = `claims ${fmtSignedDelta(d.claim_delta)}`;
  metaRow.appendChild(claimChip);

  wrap.appendChild(metaRow);

  // Closed allowlist privacy category transitions
  const privFixed = sanitizePrivacyCategories(d.privacy_categories_fixed);
  const privAdded = sanitizePrivacyCategories(d.privacy_categories_added);
  const privAfter = status === "no_proofed_snapshot" ? sanitizePrivacyCategories(d.privacy_categories_after) : [];
  if (privFixed.length || privAdded.length || privAfter.length) {
    const pRow = document.createElement("div");
    pRow.className = "qa-diff-gates mono";
    privFixed.forEach((cat) => {
      const sp = document.createElement("span");
      sp.className = "qa-diff-chip is-fixed";
      sp.setAttribute("data-qa-diff-priv-fixed", cat);
      sp.textContent = `privacy fixed: ${cat}`;
      pRow.appendChild(sp);
    });
    privAdded.forEach((cat) => {
      const sp = document.createElement("span");
      sp.className = "qa-diff-chip is-regressed";
      sp.setAttribute("data-qa-diff-priv-added", cat);
      sp.textContent = `privacy added: ${cat}`;
      pRow.appendChild(sp);
    });
    privAfter.forEach((cat) => {
      const sp = document.createElement("span");
      sp.className = "qa-cat-chip";
      sp.setAttribute("data-qa-diff-priv-current", cat);
      sp.textContent = cat;
      pRow.appendChild(sp);
    });
    wrap.appendChild(pRow);
  }

  // Structured gate groups: fixed (green), regressed (red), unchanged (muted)
  const groups = [
    { key: "fixed", label: "Fixed", cls: "is-fixed", items: Array.isArray(d.fixed_gates) ? d.fixed_gates : [] },
    { key: "regressed", label: "Regressed", cls: "is-regressed", items: Array.isArray(d.regressed_gates) ? d.regressed_gates : [] },
    { key: "unchanged", label: "Unchanged", cls: "is-unchanged", items: Array.isArray(d.unchanged_gates) ? d.unchanged_gates : [] },
  ];
  let totalRows = 0;
  groups.forEach((grp) => {
    const valid = grp.items.filter((g) => g && typeof g === "object");
    if (!valid.length) return;
    totalRows += valid.length;
    const gWrap = document.createElement("div");
    gWrap.className = "qa-diff-gates mono";
    gWrap.setAttribute("data-qa-diff-group", grp.key);
    const gLbl = document.createElement("span");
    gLbl.className = "qa-diff-group-lbl";
    gLbl.textContent = `${grp.label}:`;
    gWrap.appendChild(gLbl);
    valid.forEach((g) => {
      const chip = document.createElement("span");
      chip.className = `qa-diff-chip ${grp.cls}`;
      const gName = sanitizeToken(g.gate, "gate");
      const fName = sanitizeToken(g.field, "field");
      const bSt = g.before_status ? sanitizeToken(g.before_status, "none") : "none";
      const aSt = g.after_status ? sanitizeToken(g.after_status, "none") : "none";
      chip.setAttribute("title", getGateGuide(gName));
      chip.textContent = `${gName} \u00b7 ${fName} (${bSt} -> ${aSt})`;
      gWrap.appendChild(chip);
    });
    wrap.appendChild(gWrap);
  });

  if (totalRows === 0) {
    const cleanNote = document.createElement("div");
    cleanNote.className = "qa-diff-note mono";
    cleanNote.textContent = "No gate findings in either snapshot (0 DB writes).";
    wrap.appendChild(cleanNote);
  }

  return wrap;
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
  let activeDraftId = "";
  let lastData = null;
  let copyTimer = null;
  let reqSeq = 0;
  let diffSeq = 0;
  let pairBarOpen = false;
  let pairDraftA = "";
  let pairDraftB = "";
  let activeDiff = null;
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
    diffSeq += 1;
    activeDiff = null;
    pairBarOpen = false;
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
    refBtn.addEventListener("click", () => loadAudit(activeBucket, activeDraftId));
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
      const isSelected = !activeDraftId && activeBucket === b.id;
      btn.type = "button";
      btn.className = `qa-bucket-btn mono${isSelected ? " is-active" : ""}`;
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", String(isSelected));
      btn.setAttribute("data-qa-bucket", b.id);
      btn.textContent = b.label;
      btn.addEventListener("click", () => {
        activeBucket = b.id;
        activeDraftId = "";
        activeStatus = "all";
        activeGate = "all";
        renderBuckets();
        loadAudit(b.id, "");
      });
      bucketBarEl.appendChild(btn);
    });
  }

  async function loadPreflightDiff(spec) {
    diffSeq += 1;
    const myDiffSeq = diffSeq;
    const isPair = spec && spec.mode === "pair";
    const idA = sanitizeDraftId(isPair ? spec.draftA : spec && spec.draftId);
    const idB = isPair ? sanitizeDraftId(spec.draftB) : "";
    if (!idA || (isPair && !idB)) return;

    const label = isPair
      ? `Pair Diff \u00b7 ${idA} -> ${idB}`
      : `Snapshot Diff \u00b7 ${idA}`;
    activeDiff = { loading: true, label, error: "", data: null };
    if (lastData) renderResults(lastData);

    const url = isPair
      ? `/api/social/preflight-diff?draft_a=${encodeURIComponent(idA)}&draft_b=${encodeURIComponent(idB)}`
      : `/api/social/preflight-diff?draft_id=${encodeURIComponent(idA)}`;
    try {
      const res = await api(url);
      if (myDiffSeq !== diffSeq) return;
      if (!res || !res.ok || !res.data) {
        activeDiff = {
          loading: false,
          label,
          error: (res && res.data && (res.data.message || res.data.error)) || "Preflight diff unavailable.",
          data: null,
        };
      } else {
        activeDiff = { loading: false, label, error: "", data: res.data };
      }
      if (lastData) renderResults(lastData);
    } catch {
      if (myDiffSeq !== diffSeq) return;
      activeDiff = { loading: false, label, error: "Preflight diff request failed.", data: null };
      if (lastData) renderResults(lastData);
    }
  }

  function renderResults(data) {
    if (!bodyEl) return;
    clearCopyTimer();
    lastData = data;
    bodyEl.textContent = "";
    const sum = data && data.summary && typeof data.summary === "object" ? data.summary : {};
    const rawDrafts = Array.isArray(data && data.drafts)
      ? data.drafts
      : (data && data.draft && typeof data.draft === "object" ? [data.draft] : []);
    const drafts = rawDrafts.filter((d) => d && typeof d === "object");

    // Optional scoped draft banner when opened for a single Studio draft
    if (activeDraftId) {
      const scopeBar = document.createElement("div");
      scopeBar.className = "qa-draft-scope-bar mono";
      scopeBar.setAttribute("data-qa-draft-scope", activeDraftId);
      const scopeLbl = document.createElement("span");
      scopeLbl.textContent = `Scoped to draft ${activeDraftId}`;
      const clearScopeBtn = document.createElement("button");
      clearScopeBtn.type = "button";
      clearScopeBtn.className = "hw-btn hw-btn-sm";
      clearScopeBtn.setAttribute("data-qa-clear-draft-scope", "1");
      clearScopeBtn.textContent = "Show all drafts";
      clearScopeBtn.addEventListener("click", () => {
        activeDraftId = "";
        activeStatus = "all";
        activeGate = "all";
        renderBuckets();
        loadAudit(activeBucket, "");
      });
      scopeBar.appendChild(scopeLbl);
      scopeBar.appendChild(clearScopeBtn);
      bodyEl.appendChild(scopeBar);
    }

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

    if (drafts.length >= 2) {
      const cmpBtn = document.createElement("button");
      cmpBtn.type = "button";
      cmpBtn.className = `hw-btn hw-btn-sm${pairBarOpen ? " is-active" : ""}`;
      cmpBtn.setAttribute("data-qa-compare-toggle", "1");
      cmpBtn.setAttribute("aria-expanded", String(pairBarOpen));
      cmpBtn.textContent = "Compare Gates";
      cmpBtn.addEventListener("click", () => {
        pairBarOpen = !pairBarOpen;
        renderResults(lastData);
      });
      tbBtns.appendChild(cmpBtn);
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

    if (pairBarOpen && drafts.length >= 2) {
      const validIds = drafts.map((d) => sanitizeDraftId(d.id)).filter(Boolean);
      if (validIds.length >= 2) {
        if (!validIds.includes(pairDraftA)) pairDraftA = validIds[0];
        if (!validIds.includes(pairDraftB) || pairDraftB === pairDraftA) {
          pairDraftB = validIds.find((x) => x !== pairDraftA) || validIds[1];
        }
        const pairBar = document.createElement("div");
        pairBar.className = "qa-diff-pair-bar mono";
        pairBar.setAttribute("data-qa-diff-pair-bar", "1");

        const mkSel = (selName, curVal, onChg) => {
          const sel = document.createElement("select");
          sel.className = "mfd-input qa-diff-select mono";
          sel.setAttribute("aria-label", selName);
          sel.setAttribute("data-qa-diff-select", selName);
          drafts.forEach((d) => {
            const did = sanitizeDraftId(d.id);
            if (!did) return;
            const opt = document.createElement("option");
            opt.value = did;
            opt.textContent = `${did} (${normalizeReadiness(d)})`;
            if (did === curVal) opt.selected = true;
            sel.appendChild(opt);
          });
          sel.addEventListener("change", () => onChg(sel.value));
          return sel;
        };

        const selA = mkSel("draft_a", pairDraftA, (v) => { pairDraftA = v; });
        const arrow = document.createElement("span");
        arrow.className = "qa-diff-arrow";
        arrow.textContent = "->";
        const selB = mkSel("draft_b", pairDraftB, (v) => { pairDraftB = v; });
        const runBtn = document.createElement("button");
        runBtn.type = "button";
        runBtn.className = "hw-btn hw-btn-sm";
        runBtn.setAttribute("data-qa-diff-run-pair", "1");
        runBtn.textContent = "Compare";
        runBtn.addEventListener("click", () => {
          loadPreflightDiff({ mode: "pair", draftA: pairDraftA, draftB: pairDraftB });
        });
        pairBar.appendChild(selA);
        pairBar.appendChild(arrow);
        pairBar.appendChild(selB);
        pairBar.appendChild(runBtn);
        bodyEl.appendChild(pairBar);
      }
    }

    if (activeDiff) {
      bodyEl.appendChild(
        renderPreflightDiffPanel(activeDiff, () => {
          diffSeq += 1;
          activeDiff = null;
          if (lastData) renderResults(lastData);
        }),
      );
    }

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
      const shaPart = (typeof d.inspected_sha256 === "string" && SHA256_HEX_RE.test(d.inspected_sha256))
        ? ` \u00b7 sha:${d.inspected_sha256.slice(0, 8)}`
        : "";
      idLine.textContent = `${String(d.id || "")} \u00b7 ${String(d.kind || "draft")} \u00b7 ${String(d.status || "")}${shaPart}`;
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
      const diffBtn = document.createElement("button");
      diffBtn.type = "button";
      diffBtn.className = "hw-btn hw-btn-sm";
      diffBtn.setAttribute("data-qa-diff-draft", String(d.id || ""));
      diffBtn.setAttribute("title", "Read-only gate diff against last proofed snapshot (0 DB writes)");
      diffBtn.textContent = "Diff";
      diffBtn.addEventListener("click", () => {
        loadPreflightDiff({ mode: "snapshot", draftId: d.id });
      });
      right.appendChild(badge);
      right.appendChild(diffBtn);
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

  async function loadAudit(bucket = "all", draftId = "") {
    reqSeq += 1;
    const mySeq = reqSeq;
    clearCopyTimer();
    if (bodyEl) {
      bodyEl.textContent = "";
      const ld = document.createElement("div");
      ld.className = "qa-empty mono";
      ld.setAttribute("role", "status");
      ld.textContent = draftId
        ? `Scanning draft ${draftId} read-only...`
        : "Scanning banked drafts read-only...";
      bodyEl.appendChild(ld);
    }
    try {
      const url = draftId
        ? `/api/social/queue-audit?draft_id=${encodeURIComponent(draftId)}`
        : `/api/social/queue-audit?bucket=${encodeURIComponent(bucket)}`;
      const res = await api(url);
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

  function open(bucket = "all", opts = {}) {
    ensureDom();
    const o = opts && typeof opts === "object" ? opts : {};
    activeBucket = BUCKETS.some((b) => b.id === bucket) ? bucket : "all";
    activeDraftId = sanitizeDraftId(o.draftId);
    activeStatus = typeof o.status === "string" && STATUS_FILTERS.some((s) => s.id === o.status)
      ? o.status
      : "all";
    activeGate = typeof o.gate === "string" && o.gate.trim()
      ? o.gate.trim()
      : "all";
    diffSeq += 1;
    activeDiff = null;
    pairBarOpen = false;
    if (root.hidden) {
      lastFocus = document.activeElement;
      root.hidden = false;
      document.addEventListener("keydown", onKey, true);
    }
    renderBuckets();
    if (closeBtnEl) closeBtnEl.focus();
    loadAudit(activeBucket, activeDraftId);
  }

  return { open, close, isOpen: () => Boolean(root && !root.hidden) };
}

/* R17-D1 + R16-C: Batch-Hydrated Canonical 4-Field SHA-256-Bound Studio Hygiene Controller.
 * Hydrates Studio draft badges from ONE read-only GET /api/social/queue-audit?bucket=all
 * call guarded by a monotonic batchSeq counter and cleared on cavalier:locked.
 * Never overwrites active edits ("Stale - Re-check") or newer per-draft checks, and
 * treats missing audit entries or inspected_sha256 mismatches strictly as "unknown".
 */
export function createStudioHygieneController({ api, queueAuditModal, onBatchUpdate }) {
  const entries = new Map();
  const batchById = new Map();
  const batchVerified = new Map();
  let batchSeq = 0;
  let batchHydrated = false;
  let batchInFlight = false;

  function itemCanonicalSnapshot(it) {
    if (!it || typeof it !== "object") return "";
    const body = it.final_text || it.proofed_reply || it.user_reply || "";
    return canonicalInspectedJson(it.article_title, body, it.media_path, it.cover_path);
  }

  function getOrCreateEntry(id) {
    let e = entries.get(id);
    if (!e) {
      e = {
        id,
        seq: 0,
        mountEl: null,
        readFields: null,
        checkedSnapshot: "",
        serverSha: "",
        draft: null,
        state: "checking",
      };
      entries.set(id, e);
    }
    return e;
  }

  function currentSnapshot(entry) {
    if (!entry || typeof entry.readFields !== "function") return "";
    const f = entry.readFields() || {};
    return canonicalInspectedJson(f.article_title, f.body, f.media_path, f.cover_path);
  }

  function renderBadge(entry) {
    if (!entry || !entry.mountEl || !document.contains(entry.mountEl)) return;
    entry.mountEl.textContent = "";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("data-node-hygiene-btn", entry.id);

    if (entry.state === "checking") {
      btn.className = "qa-hygiene-badge mono is-checking";
      btn.setAttribute("data-hygiene-state", "checking");
      btn.disabled = true;
      btn.textContent = "Checking hygiene...";
      entry.mountEl.appendChild(btn);
      return;
    }

    if (entry.state === "stale") {
      btn.className = "qa-hygiene-badge mono is-stale";
      btn.setAttribute("data-hygiene-state", "stale");
      btn.setAttribute(
        "title",
        "Draft changed since last read-only audit snapshot. Save edits and click to re-check.",
      );
      btn.textContent = "Stale - Re-check";
      btn.addEventListener("click", () => checkDraft(entry.id));
      entry.mountEl.appendChild(btn);
      return;
    }

    if (entry.state === "unknown") {
      btn.className = "qa-hygiene-badge mono is-stale";
      btn.setAttribute("data-hygiene-state", "unknown");
      btn.setAttribute(
        "title",
        "Audit status unknown (missing from batch snapshot or hash mismatch). Click to re-check read-only.",
      );
      btn.textContent = "Unknown - Re-check";
      btn.addEventListener("click", () => checkDraft(entry.id));
      entry.mountEl.appendChild(btn);
      return;
    }

    if (entry.state === "unavailable") {
      btn.className = "qa-hygiene-badge mono is-stale";
      btn.setAttribute("data-hygiene-state", "unavailable");
      btn.setAttribute("title", "Read-only hygiene audit unavailable. Click to retry.");
      btn.textContent = "Re-check hygiene";
      btn.addEventListener("click", () => checkDraft(entry.id));
      entry.mountEl.appendChild(btn);
      return;
    }

    const d = entry.draft && typeof entry.draft === "object" ? entry.draft : {};
    const findings = Array.isArray(d.findings)
      ? d.findings.filter((f) => f && typeof f === "object")
      : [];
    const shaShort = (typeof entry.serverSha === "string" && SHA256_HEX_RE.test(entry.serverSha))
      ? entry.serverSha.slice(0, 8)
      : "";
    if (shaShort) btn.setAttribute("data-hygiene-sha", shaShort);

    if (!findings.length) {
      btn.className = "qa-hygiene-badge mono is-clean";
      btn.setAttribute("data-hygiene-state", "no_flags");
      btn.setAttribute(
        "title",
        shaShort
          ? `No flagged categories in read-only audit (sha:${shaShort}). Click to open Queue Audit.`
          : "No flagged categories in read-only audit. Click to open Queue Audit.",
      );
      btn.textContent = "No flagged categories";
      btn.addEventListener("click", () => {
        if (queueAuditModal && typeof queueAuditModal.open === "function") {
          queueAuditModal.open("all", { draftId: entry.id });
        }
      });
      entry.mountEl.appendChild(btn);
      return;
    }

    const rd = normalizeReadiness(d);
    const tone = rd === "failed" ? "failed" : rd === "missing_evidence" ? "missing" : "warn";
    const primaryGate = pickPrimaryFindingGate(findings);
    const privCats = collectPrivacyCategoriesFromDrafts([d]);
    const labelSuffix = privCats.length ? ` \u00b7 ${privCats[0]}` : "";
    const guideTip = privCats.length ? getPrivacyCategoryGuide(privCats[0]) : getGateGuide(primaryGate);

    btn.className = `qa-hygiene-badge mono is-${tone}`;
    btn.setAttribute("data-hygiene-state", "flagged");
    btn.setAttribute("data-hygiene-gate", primaryGate);
    btn.setAttribute("title", `${guideTip} Click to open Queue Audit.`);
    btn.textContent = `${findings.length} flagged${labelSuffix}`;
    btn.addEventListener("click", () => {
      if (queueAuditModal && typeof queueAuditModal.open === "function") {
        queueAuditModal.open("all", { draftId: entry.id, gate: primaryGate });
      }
    });
    entry.mountEl.appendChild(btn);
  }

  async function applyBatchDraftToEntry(entry, auditDraft, expectedSeq, expectedBatchSeq) {
    if (!entry || entry.state === "stale") return;
    if (entry.seq !== expectedSeq || expectedBatchSeq !== batchSeq) return;
    const snap = currentSnapshot(entry);
    if (!auditDraft || typeof auditDraft !== "object") {
      entry.draft = null;
      entry.serverSha = "";
      entry.checkedSnapshot = "";
      entry.state = "unknown";
      renderBadge(entry);
      return;
    }
    const serverSha = (typeof auditDraft.inspected_sha256 === "string" && SHA256_HEX_RE.test(auditDraft.inspected_sha256))
      ? auditDraft.inspected_sha256
      : "";
    if (serverSha) {
      const localSha = await computeCanonicalSha256Hex(snap);
      if (entry.state === "stale" || entry.seq !== expectedSeq || expectedBatchSeq !== batchSeq) return;
      if (currentSnapshot(entry) !== snap) {
        entry.state = "stale";
        renderBadge(entry);
        return;
      }
      if (localSha && localSha !== serverSha) {
        entry.draft = null;
        entry.serverSha = "";
        entry.checkedSnapshot = "";
        entry.state = "unknown";
        renderBadge(entry);
        return;
      }
    }
    entry.draft = auditDraft;
    entry.serverSha = serverSha;
    entry.checkedSnapshot = snap;
    entry.state = "bound";
    renderBadge(entry);
  }

  async function verifyBatchItem(it, myBatchSeq) {
    const id = sanitizeDraftId(it && it.id);
    if (!id) return;
    const d = batchById.get(id);
    if (!d || typeof d !== "object") {
      batchVerified.set(id, { state: "unknown", snapshot: "", serverSha: "" });
      return;
    }
    const snap = itemCanonicalSnapshot(it);
    const serverSha = (typeof d.inspected_sha256 === "string" && SHA256_HEX_RE.test(d.inspected_sha256))
      ? d.inspected_sha256
      : "";
    if (serverSha) {
      const localSha = await computeCanonicalSha256Hex(snap);
      if (myBatchSeq !== batchSeq) return;
      if (localSha && localSha !== serverSha) {
        batchVerified.set(id, { state: "unknown", snapshot: snap, serverSha });
        return;
      }
    }
    const findings = Array.isArray(d.findings)
      ? d.findings.filter((f) => f && typeof f === "object")
      : [];
    batchVerified.set(id, {
      state: findings.length > 0 ? "flagged" : "no_flags",
      snapshot: snap,
      serverSha,
    });
  }

  async function hydrateBatch(studioItems = [], opts = {}) {
    const force = Boolean(opts && opts.force);
    if (!force && (batchHydrated || batchInFlight)) return;
    const myBatchSeq = (batchSeq += 1);
    batchInFlight = true;
    const seqSnapshot = new Map();
    for (const [id, e] of entries.entries()) {
      seqSnapshot.set(id, e.seq);
    }

    try {
      const res = await api("/api/social/queue-audit?bucket=all");
      if (myBatchSeq !== batchSeq) return;
      batchInFlight = false;
      if (!res || !res.ok || !res.data) {
        for (const [id, e] of entries.entries()) {
          if (e.state === "checking" && e.seq === seqSnapshot.get(id)) {
            e.state = "unknown";
            renderBadge(e);
          }
        }
        return;
      }

      batchById.clear();
      batchVerified.clear();
      const rawDrafts = Array.isArray(res.data.drafts) ? res.data.drafts : [];
      for (const d of rawDrafts) {
        if (!d || typeof d !== "object") continue;
        const id = sanitizeDraftId(d.id);
        if (id) batchById.set(id, d);
      }

      const items = Array.isArray(studioItems) ? studioItems : [];
      await Promise.all(items.map((it) => verifyBatchItem(it, myBatchSeq)));
      if (myBatchSeq !== batchSeq) return;

      batchHydrated = true;

      const mountUpdates = [];
      for (const [id, e] of entries.entries()) {
        if (e.state === "stale") continue;
        const prevSeq = seqSnapshot.has(id) ? seqSnapshot.get(id) : e.seq;
        if (e.seq !== prevSeq) continue;
        mountUpdates.push(applyBatchDraftToEntry(e, batchById.get(id) || null, prevSeq, myBatchSeq));
      }
      await Promise.all(mountUpdates);
      if (myBatchSeq !== batchSeq) return;

      if (typeof onBatchUpdate === "function") onBatchUpdate();
    } catch {
      if (myBatchSeq !== batchSeq) return;
      batchInFlight = false;
      for (const [id, e] of entries.entries()) {
        if (e.state === "checking" && e.seq === seqSnapshot.get(id)) {
          e.state = "unknown";
          renderBadge(e);
        }
      }
    }
  }

  async function checkDraft(rawId) {
    const id = sanitizeDraftId(rawId);
    if (!id) return;
    const entry = getOrCreateEntry(id);
    const mySeq = (entry.seq += 1);
    const reqSnapshot = currentSnapshot(entry);
    entry.state = "checking";
    renderBadge(entry);

    try {
      const res = await api(`/api/social/queue-audit?draft_id=${encodeURIComponent(id)}`);
      if (mySeq !== entry.seq) return;
      if (!res || !res.ok || !res.data) {
        entry.state = res && res.status === 404 ? "unknown" : "unavailable";
        renderBadge(entry);
        return;
      }
      const d = (res.data.draft && typeof res.data.draft === "object")
        ? res.data.draft
        : (Array.isArray(res.data.drafts) && res.data.drafts[0] ? res.data.drafts[0] : null);
      if (!d || typeof d !== "object") {
        entry.state = "unknown";
        renderBadge(entry);
        return;
      }

      const serverSha = (typeof d.inspected_sha256 === "string" && SHA256_HEX_RE.test(d.inspected_sha256))
        ? d.inspected_sha256
        : "";
      const liveSnapshot = currentSnapshot(entry);
      if (liveSnapshot !== reqSnapshot) {
        entry.draft = d;
        entry.serverSha = serverSha;
        entry.checkedSnapshot = "";
        entry.state = "stale";
        renderBadge(entry);
        return;
      }

      if (serverSha) {
        const localSha = await computeCanonicalSha256Hex(liveSnapshot);
        if (mySeq !== entry.seq) return;
        if (currentSnapshot(entry) !== liveSnapshot) {
          entry.draft = d;
          entry.serverSha = serverSha;
          entry.checkedSnapshot = "";
          entry.state = "stale";
          renderBadge(entry);
          return;
        }
        if (localSha && localSha !== serverSha) {
          entry.draft = d;
          entry.serverSha = serverSha;
          entry.checkedSnapshot = "";
          entry.state = "stale";
          renderBadge(entry);
          return;
        }
      }

      entry.draft = d;
      entry.serverSha = serverSha;
      entry.checkedSnapshot = liveSnapshot;
      entry.state = "bound";
      batchById.set(id, d);
      const findings = Array.isArray(d.findings)
        ? d.findings.filter((f) => f && typeof f === "object")
        : [];
      batchVerified.set(id, {
        state: findings.length > 0 ? "flagged" : "no_flags",
        snapshot: liveSnapshot,
        serverSha,
      });
      renderBadge(entry);
      if (typeof onBatchUpdate === "function") onBatchUpdate();
    } catch {
      if (mySeq !== entry.seq) return;
      entry.state = "unavailable";
      renderBadge(entry);
    }
  }

  function mountNode(mountEl, rawId, readFields) {
    const id = sanitizeDraftId(rawId);
    if (!mountEl || !id) return;
    const entry = getOrCreateEntry(id);
    entry.mountEl = mountEl;
    entry.readFields = readFields;
    const snap = currentSnapshot(entry);
    if (entry.state === "stale") {
      if (entry.checkedSnapshot && entry.checkedSnapshot === snap && entry.draft) {
        entry.state = "bound";
      }
      renderBadge(entry);
      return;
    }
    if (entry.state === "bound" && entry.checkedSnapshot && entry.checkedSnapshot === snap) {
      renderBadge(entry);
      return;
    }
    if (batchInFlight) {
      entry.state = "checking";
      renderBadge(entry);
      return;
    }
    if (batchHydrated) {
      const mySeq = entry.seq;
      const myBatchSeq = batchSeq;
      entry.state = "checking";
      renderBadge(entry);
      applyBatchDraftToEntry(entry, batchById.get(id) || null, mySeq, myBatchSeq);
      return;
    }
    checkDraft(id);
  }

  function notifyEdited(rawId) {
    const id = sanitizeDraftId(rawId);
    if (!id) return;
    const entry = entries.get(id);
    if (!entry) return;
    // Advance seq so any in-flight check or batch hydration cannot overwrite stale state.
    entry.seq += 1;
    const snap = currentSnapshot(entry);
    if (entry.checkedSnapshot && snap === entry.checkedSnapshot && entry.draft) {
      entry.state = "bound";
    } else {
      entry.state = "stale";
    }
    renderBadge(entry);
    if (typeof onBatchUpdate === "function") onBatchUpdate();
  }

  function getDraftAuditState(it) {
    const id = sanitizeDraftId(it && it.id);
    if (!id) return "unknown";
    const entry = entries.get(id);
    if (entry && entry.mountEl && document.contains(entry.mountEl)) {
      if (entry.state !== "bound" || !entry.draft) return "unknown";
      if (!entry.checkedSnapshot || currentSnapshot(entry) !== entry.checkedSnapshot) return "unknown";
      const f = Array.isArray(entry.draft.findings)
        ? entry.draft.findings.filter((x) => x && typeof x === "object")
        : [];
      return f.length > 0 ? "flagged" : "no_flags";
    }
    const v = batchVerified.get(id);
    if (!v || (v.state !== "flagged" && v.state !== "no_flags")) return "unknown";
    if (v.snapshot !== itemCanonicalSnapshot(it)) return "unknown";
    return v.state;
  }

  function resetAll() {
    batchSeq += 1;
    batchHydrated = false;
    batchInFlight = false;
    batchById.clear();
    batchVerified.clear();
    for (const e of entries.values()) {
      e.seq += 1;
    }
    entries.clear();
  }

  window.addEventListener("cavalier:locked", resetAll);
  function invalidateBatch() {
    batchHydrated = false;
  }

  return { hydrateBatch, invalidateBatch, mountNode, notifyEdited, checkDraft, getDraftAuditState, resetAll };
}
