/* Cavalier Social Queue Hygiene & Readiness Audit Modal (v76 R12-B Fork B)
 * Fetches read-only GET /api/social/queue-audit?bucket=<all|queue|inbox|scout>
 * and renders summary pills + per-draft findings strictly via createElement/textContent.
 * Zero DB writes, zero auto-post, zero secret substring echoes.
 */

const BUCKETS = [
  { id: "all", label: "All Drafts" },
  { id: "queue", label: "Studio / Queue" },
  { id: "inbox", label: "Inbox" },
  { id: "scout", label: "Scout" },
];

const READINESS_META = {
  ready: { label: "READY", tone: "emerald" },
  warning: { label: "WARNING", tone: "amber" },
  missing_evidence: { label: "MISSING EVIDENCE", tone: "cyan" },
  failed: { label: "FAILED", tone: "red" },
};

export function createQueueAuditModal({ api, onOpenDraft }) {
  let root = null;
  let bodyEl = null;
  let subEl = null;
  let bucketBarEl = null;
  let closeBtnEl = null;
  let activeBucket = "all";
  let reqSeq = 0;
  let lastFocus = null;

  function onKey(e) {
    if (e.key === "Escape" && root && !root.hidden) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }

  function close() {
    reqSeq += 1;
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
    subEl.textContent = "Read-only · Zero DB writes · Zero auto-post";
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
        renderBuckets();
        loadAudit(b.id);
      });
      bucketBarEl.appendChild(btn);
    });
  }

  function renderResults(data) {
    if (!bodyEl) return;
    bodyEl.textContent = "";
    const sum = data && data.summary && typeof data.summary === "object" ? data.summary : {};
    const drafts = Array.isArray(data && data.drafts) ? data.drafts : [];

    const summaryBar = document.createElement("div");
    summaryBar.className = "qa-summary mono";
    const mkPill = (cls, text) => {
      const sp = document.createElement("span");
      sp.className = `mc-badge is-${cls}`;
      sp.textContent = text;
      summaryBar.appendChild(sp);
    };
    mkPill("emerald", `Ready: ${Number(sum.ready || 0)}`);
    mkPill("amber", `Warning: ${Number(sum.warning || 0)}`);
    mkPill("cyan", `Missing Evidence: ${Number(sum.missing_evidence || 0)}`);
    mkPill("red", `Failed: ${Number(sum.failed || 0)}`);
    const note = document.createElement("span");
    note.className = "qa-ro-note";
    const ms = data && data.elapsed_ms != null ? ` · ${Number(data.elapsed_ms)}ms` : "";
    note.textContent = `Zero writes / Read-only${ms}`;
    summaryBar.appendChild(note);
    bodyEl.appendChild(summaryBar);

    if (!drafts.length) {
      const empty = document.createElement("div");
      empty.className = "qa-empty mono";
      empty.textContent = "No banked non-shipped drafts in this bucket.";
      bodyEl.appendChild(empty);
      return;
    }

    const list = document.createElement("div");
    list.className = "qa-draft-list";
    drafts.forEach((d) => {
      if (!d || typeof d !== "object") return;
      const rdKey = String(d.readiness || "ready").toLowerCase();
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
      idLine.textContent = `${String(d.id || "")} · ${String(d.kind || "draft")} · ${String(d.status || "")}`;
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
          const fSt = String(f.status || "warning").toLowerCase();
          const fTone = fSt === "failed" ? "red" : fSt === "missing_evidence" ? "cyan" : "amber";
          const chip = document.createElement("span");
          chip.className = `qa-finding-chip is-${fTone}`;
          const cnt = f.count != null ? ` (${Number(f.count)})` : "";
          chip.textContent = `${String(f.gate || "gate")} · ${String(f.field || "field")} · ${fSt}${cnt}`;
          fw.appendChild(chip);
        });
        card.appendChild(fw);
      }
      list.appendChild(card);
    });
    bodyEl.appendChild(list);
  }

  async function loadAudit(bucket = "all") {
    reqSeq += 1;
    const mySeq = reqSeq;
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
