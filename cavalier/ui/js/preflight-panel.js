import { api } from "./api.js";
import { esc } from "./util.js";

const SLOP_PATTERNS = [
  { re: /\bnot\s+[^.,;:\n]{2,40},\s+it(?:'| i)s\b/i, label: "Contrasting AI cadence" },
  { re: /\blet(?:'s| us)\s+dive\s+in\b/i, label: "Filler opener" },
  { re: /\bdelve\b/i, label: "Overused word: delve" },
  { re: /\bgame[- ]changer\b/i, label: "Hype phrase: game-changer" },
  { re: /\bin today(?:'s|s)\s+fast[- ]paced\b/i, label: "Generic opener" }
];

const CLAIM_RE = /\b\d+(?:\.\d+)?\s*(?:%|x\b|ms\b|GB\b|MB\b|tok\/s\b)|\bv\d+\.\d+(?:\.\d+)?\b/gi;

export function runClientPreflight(text, opts = {}) {
  const body = String(text || "");
  const format = opts.format || "post";
  const attachments = Array.isArray(opts.attachments) ? opts.attachments : [];
  const checks = [];

  const em = (body.match(/\u2014/g) || []).length;
  const en = (body.match(/\u2013/g) || []).length;
  checks.push({
    id: "dashes",
    label: "Zero em/en dashes",
    status: em || en ? "fail" : "pass",
    detail: em || en ? `Found ${em} em dash(es) and ${en} en dash(es). Replace with commas, colons, or hyphens.` : "Clean."
  });

  const leakHit = /10\.0\.0\.|\/srv\/|\/home\/|\b(?:sk|ghp|hf)_[A-Za-z0-9]{16,}/i.test(body);
  checks.push({
    id: "privacy_leaks",
    label: "Privacy & secret leak gate",
    status: leakHit ? "fail" : "pass",
    detail: leakHit ? "Detected private path, LAN IP, or token-shaped string." : "No local paths, LAN IPs, or token shapes detected."
  });

  const aiHit = /\b(?:built|made)\s+with\s+ai\b|\bai\s+(?:crew|team)\b/i.test(body);
  checks.push({
    id: "ai_disclosure",
    label: "Voice attribution gate",
    status: aiHit ? "fail" : "pass",
    detail: aiHit ? "Remove generic AI attribution phrases." : "Clean first-person voice."
  });

  const slopHits = SLOP_PATTERNS.filter((p) => p.re.test(body)).map((p) => p.label);
  checks.push({
    id: "ai_slop",
    label: "AI-slop pattern sweep",
    status: slopHits.length ? "warn" : "pass",
    detail: slopHits.length ? `Flagged: ${slopHits.join(", ")}.` : "No synthetic cadence patterns spotted."
  });

  const claims = body.match(CLAIM_RE) || [];
  checks.push({
    id: "claims_receipts",
    label: "Numeric claims receipt check",
    status: claims.length ? "warn" : "pass",
    detail: claims.length ? `Verify receipt backing for: ${[...new Set(claims)].slice(0, 6).join(", ")}.` : "No unverified numeric claims found."
  });

  const mediaIssues = [];
  if (format === "post" && attachments.length > 1) {
    mediaIssues.push("Attach at most 1 image per X post.");
  }
  if (format === "article" && opts.coverAspectOk === false) {
    mediaIssues.push("X Article cover should be 5:2 (1500x600).");
  }
  checks.push({
    id: "format_media",
    label: "Format & media gate",
    status: mediaIssues.length ? "warn" : "pass",
    detail: mediaIssues.length ? mediaIssues.join(" ") : "Media slot respects format rules."
  });

  const h2Hits = format === "article" ? (body.match(/^##\s+.+$/gm) || []).length : 0;
  checks.push({
    id: "article_headings",
    label: "Article mobile heading safety",
    status: h2Hits ? "warn" : "pass",
    detail: h2Hits ? `Found ${h2Hits} ## heading(s). Use single # headings so mobile dark mode does not flatten them.` : (format === "article" ? "Single # heading hierarchy safe." : "N/A for non-article format.")
  });

  const limit = Number(opts.charLimit || (format === "article" ? 25000 : format === "post" ? 4000 : 280));
  const over = body.length > limit;
  const overFold = format === "post" && body.length > 280 && body.length <= 4000;
  checks.push({
    id: "char_budget",
    label: "Length & fold budget",
    status: over ? "fail" : overFold ? "warn" : "pass",
    detail: `${body.length} / ${limit} chars${overFold ? " (past 280 Show More fold)" : ""}.`
  });

  const hasLink = /https?:\/\//i.test(body);
  checks.push({
    id: "link_discipline",
    label: "Link-drop discipline",
    status: hasLink && opts.isReply ? "warn" : "pass",
    detail: hasLink && opts.isReply ? "Reply contains a link. Verify link-drop cap before queueing." : "Within link-drop guidance."
  });

  const empty = body.trim().length === 0;
  checks.push({
    id: "substance",
    label: "Substance & non-empty draft",
    status: empty ? "warn" : "pass",
    detail: empty ? "Draft text is empty." : `${body.trim().split(/\s+/).length} words ready for review.`
  });

  const failCount = checks.filter((c) => c.status === "fail").length;
  const warnCount = checks.filter((c) => c.status === "warn").length;
  return {
    passed: failCount === 0,
    fail_count: failCount,
    warn_count: warnCount,
    char_count: body.length,
    char_limit: limit,
    checks
  };
}

function normalizeServerChecks(serverPf, localPf) {
  if (!serverPf || !Array.isArray(serverPf.checks) || !serverPf.checks.length) return localPf;
  const mapped = serverPf.checks.map((c, idx) => {
    const rawStatus = String(c.status || c.level || (c.passed === false ? "fail" : "pass")).toLowerCase();
    const status = rawStatus === "fail" || rawStatus === "block" || rawStatus === "error"
      ? "fail"
      : rawStatus === "warn" || rawStatus === "warning"
        ? "warn"
        : "pass";
    return {
      id: c.id || c.code || `chk-${idx}`,
      label: c.label || c.title || c.name || c.id || `Check ${idx + 1}`,
      status,
      detail: c.detail || c.message || c.reason || (status === "pass" ? "Passed." : "Review recommended.")
    };
  });
  const failCount = mapped.filter((c) => c.status === "fail").length;
  const warnCount = mapped.filter((c) => c.status === "warn").length;
  return {
    passed: serverPf.passed !== undefined ? Boolean(serverPf.passed) : failCount === 0,
    fail_count: serverPf.fail_count ?? failCount,
    warn_count: serverPf.warn_count ?? warnCount,
    checks: mapped
  };
}

export function renderPreflightHtml(pf, { compact = false } = {}) {
  const checks = Array.isArray(pf?.checks) ? pf.checks : [];
  const summaryTone = !pf?.passed ? "chip-danger" : (pf?.warn_count > 0 ? "chip-warn" : "chip-ok");
  const summaryText = !pf?.passed
    ? `${pf.fail_count} Blocker${pf.fail_count === 1 ? "" : "s"}`
    : (pf?.warn_count > 0 ? `${pf.warn_count} Warning${pf.warn_count === 1 ? "" : "s"}` : "10/10 Clear");

  if (compact) {
    return `
      <div class="preflight-box">
        <div class="preflight-summary">
          <span>Preflight (${checks.length} checks)</span>
          <span class="chip ${summaryTone}">${esc(summaryText)}</span>
        </div>
        <div class="preflight-strip">
          ${checks.map((c) => {
            const pip = c.status === "fail" ? "pip-danger" : c.status === "warn" ? "pip-warn" : "pip-ok";
            return `<span class="chip" title="${esc(c.detail)}"><span class="pip ${pip}"></span>${esc(c.label.split(" ")[0])}</span>`;
          }).join("")}
        </div>
      </div>
    `;
  }

  return `
    <div class="preflight-box">
      <div class="preflight-summary">
        <span>10-Check Voice, Claims &amp; AI-Slop Preflight</span>
        <span class="chip ${summaryTone}">${esc(summaryText)}</span>
      </div>
      <div>
        ${checks.map((c) => {
          const pip = c.status === "fail" ? "pip-danger" : c.status === "warn" ? "pip-warn" : "pip-ok";
          const open = c.status !== "pass";
          return `
            <div class="pf-row">
              <button type="button" class="pf-row-head" data-pf-toggle="${esc(c.id)}" aria-expanded="${open ? "true" : "false"}">
                <span class="pip ${pip}"></span>
                <span class="pf-row-label">${esc(c.label)}</span>
                <span class="chip ${c.status === "fail" ? "chip-danger" : c.status === "warn" ? "chip-warn" : "chip-ok"}">${esc(c.status.toUpperCase())}</span>
              </button>
              <div class="pf-row-detail" data-pf-detail="${esc(c.id)}" ${open ? "" : "hidden"}>${esc(c.detail)}</div>
            </div>
          `;
        }).join("")}
      </div>
    </div>
  `;
}

export function bindPreflightToggles(container) {
  container.querySelectorAll("[data-pf-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-pf-toggle");
      const detail = container.querySelector(`[data-pf-detail="${CSS.escape(id)}"]`);
      if (!detail) return;
      const nextHidden = !detail.hidden;
      detail.hidden = nextHidden;
      btn.setAttribute("aria-expanded", nextHidden ? "false" : "true");
    });
  });
}

export async function runServerPreflight(text, opts = {}) {
  const local = runClientPreflight(text, opts);
  const payload = {
    text: String(text || ""),
    platform: opts.platform || (opts.format === "article" ? "x_article" : opts.format === "post" ? "x_long" : "x"),
    format_kind: opts.format || "post",
    attachments: Array.isArray(opts.attachments) ? opts.attachments : [],
    target_handle: opts.targetHandle || "",
    is_original: Boolean(opts.isOriginal),
    context_type: opts.contextType || "general"
  };
  const res = await api("/api/preflight", { method: "POST", body: payload, timeoutMs: 10000 });
  if (!res.ok || !res.data) return local;
  return normalizeServerChecks(res.data, local);
}
