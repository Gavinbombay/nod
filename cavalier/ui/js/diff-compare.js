/* Cavalier MFD: Split A/B Comparator + Apply-to-draft word diff (v25 REQ-14 / v17 A1)
 * LCS word diff, A/B variant preflight, merge, and the docked Apply-to-draft diff modal.
 * Writes go to the local editor or save-reply (draft) only. Nothing queues, approves or posts.
 *
 * v29 REQ-18: extracted verbatim from app.js into a zero-build ES module. app.js stays the
 * coordinator: it calls createDiffCompare(ctx) once with the shared state, the F0 telemetry hooks and
 * the cross-bay helpers it owns, then uses the returned functions under their original names.
 * Every DOM id, data-* hook and toast string is unchanged.
 */
export function createDiffCompare(ctx) {
  const {
    state, $, esc, api, showToast, renderPreflightLights, parseThreadMeta, draftBody,
    plainDraftText, studioSlot, studioActiveItem, xMeterHtml, dock, dockWide, dockItem,
    markDockDirty, dockCharUpdate, queueDockPreflight,
  } = ctx;

  /* ---------- 3. Split A/B draft comparator ---------- */
  const ab = { itemId: null, seq: { a: 0, b: 0 }, timers: { a: 0, b: 0 }, diffTimer: 0, mergedTouched: false };

  function abIsOpen() {
    const el = $("ab-compare");
    return Boolean(el && !el.classList.contains("hidden"));
  }

  function openAbCompare() {
    const it = studioActiveItem();
    if (!it) { showToast("Pick a Studio post first.", true); return; }
    const { ta } = studioSlot(it.id);
    const live = ta ? ta.value : draftBody(it);
    const a = it.user_reply || live;
    const proofed = String(it.proofed_reply || "");
    const b = proofed.trim() && proofed.trim() !== a.trim() ? proofed : a;
    ab.itemId = it.id;
    ab.mergedTouched = false;
    const meta = parseThreadMeta(it);
    $("ab-sub").textContent = `${meta.key}${meta.total > 1 ? ` (${meta.index}/${meta.total})` : ""} · B seeded from ${b === proofed && proofed.trim() !== a.trim() ? "the proofed reply" : "a copy of A, ready for an alternate hook"}`;
    $("ab-text-a").value = a;
    $("ab-text-b").value = b;
    $("ab-text-m").value = b;
    $("ab-compare").classList.remove("hidden");
    refreshAbDiff();
    runAbPreflight("a");
    runAbPreflight("b");
    $("ab-text-b").focus();
  }

  function closeAbCompare() {
    const el = $("ab-compare");
    if (!el || el.classList.contains("hidden")) return false;
    el.classList.add("hidden");
    ab.itemId = null;
    clearTimeout(ab.timers.a); clearTimeout(ab.timers.b); clearTimeout(ab.diffTimer);
    ab.seq.a++; ab.seq.b++;
    const b = $("btn-studio-compare");
    if (b) b.focus();
    return true;
  }

  function refreshAbDiff() {
    const a = $("ab-text-a").value;
    const b = $("ab-text-b").value;
    const d = wordDiff(a, b);
    $("ab-diff-a").innerHTML = a.trim() ? diffSegHtml(d.left) : `<span class="muted mono">Empty</span>`;
    $("ab-diff-b").innerHTML = b.trim() ? diffSegHtml(d.right) : `<span class="muted mono">Empty</span>`;
    $("ab-stats").textContent = d.changed ? `${d.changed} word${d.changed === 1 ? "" : "s"} changed` : "Identical";
    abCharLine("a"); abCharLine("b"); abCharLine("m");
  }

  function abCharLine(side) {
    const ta = $(`ab-text-${side}`);
    const el = $(`ab-chars-${side}`);
    if (ta && el) el.innerHTML = xMeterHtml(ta.value.length);
  }

  function queueAbPreflight(side) {
    clearTimeout(ab.timers[side]);
    ab.timers[side] = setTimeout(() => runAbPreflight(side), 350);
  }

  async function runAbPreflight(side) {
    const out = $(`ab-pf-${side}`);
    const ta = $(`ab-text-${side}`);
    if (!out || !ta || !abIsOpen()) return;
    const it = studioActiveItem();
    const { sel } = studioSlot(ab.itemId);
    const media = sel ? sel.value : (it && it.media_path) || "";
    const seq = ++ab.seq[side];
    out.innerHTML = `<span class="mono muted ab-pf-run">Preflight running...</span>`;
    let res;
    try {
      res = await api("/api/preflight", {
        method: "POST",
        body: { text: ta.value, platform: "x_long", attachments: media ? [{ name: media, aspect: "16:9" }] : [], context_type: "general" },
      });
    } catch { res = { ok: false }; }
    if (seq !== ab.seq[side] || !abIsOpen()) return;
    if (!res.ok || !res.data || !Array.isArray(res.data.checks)) {
      out.innerHTML = `<span class="mono ab-pf-sum is-warn">Preflight unavailable</span>`;
      return;
    }
    const checks = res.data.checks;
    const fails = checks.filter((c) => c.status === "FAIL").length;
    const warns = checks.filter((c) => c.status === "WARN").length;
    const cls = fails ? "is-fail" : warns ? "is-warn" : "is-pass";
    const sum = fails ? `${fails} fail` : warns ? `${warns} warn` : `${checks.length}/${checks.length} pass`;
    const notes = checks.filter((c) => c.status !== "PASS").map((c) => `${c.label || c.id}: ${c.detail || c.status}`);
    out.innerHTML = `<span class="annunciator-lights pf-led-lights">${renderPreflightLights({ checks })}</span>
      <span class="mono ab-pf-sum ${cls}">${sum}</span>
      ${notes.length ? `<div class="ab-pf-notes mono">${esc(notes.join(" | "))}</div>` : ""}`;
  }

  async function abCommit(text, mode) {
    const it = studioActiveItem();
    const { ta } = studioSlot(ab.itemId);
    if (!it || it.id !== ab.itemId || !ta) {
      closeAbCompare();
      showToast("The active Studio post changed. Open Compare A/B again.", true);
      return;
    }
    ta.value = text;
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    if (mode === "save") {
      const { sel } = studioSlot(it.id);
      const res = await api(`/api/social/${encodeURIComponent(it.id)}/save-reply`, {
        method: "POST",
        body: { user_reply: text, media_path: sel ? sel.value : (it.media_path || "") },
      });
      if (!res.ok) { showToast((res.data && res.data.message) || "Save failed. Text is in the editor.", true); return; }
      it.user_reply = text;
      state.socialDirty = false;
    }
    closeAbCompare();
    ta.focus();
    showToast(mode === "save"
      ? "Merged draft saved to Studio. Not queued, not posted. Preflight reran."
      : `Variant ${mode.toUpperCase()} written to the editor. Not saved, not posted. Preflight reran.`);
  }

  /* A/B overlay wiring (split out of the v25 bindStudioV25Overlays). */
  function bindAbOverlay() {
    const cmp = $("ab-compare");
    if (!cmp) return;
    cmp.addEventListener("mousedown", (e) => { if (e.target === cmp) { e.preventDefault(); closeAbCompare(); } });
    cmp.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeAbCompare(); } });
    ["a", "b"].forEach((side) => {
      $(`ab-text-${side}`).addEventListener("input", () => {
        clearTimeout(ab.diffTimer);
        ab.diffTimer = setTimeout(refreshAbDiff, 120);
        if (side === "b" && !ab.mergedTouched) $("ab-text-m").value = $("ab-text-b").value;
        queueAbPreflight(side);
      });
    });
    $("ab-text-m").addEventListener("input", () => { ab.mergedTouched = true; abCharLine("m"); });
    $("btn-ab-keep-a").addEventListener("click", () => abCommit($("ab-text-a").value, "a"));
    $("btn-ab-keep-b").addEventListener("click", () => abCommit($("ab-text-b").value, "b"));
    $("btn-ab-save").addEventListener("click", () => abCommit($("ab-text-m").value, "save"));
    $("btn-ab-cancel").addEventListener("click", () => closeAbCompare());
  }

  /* ---------- A1: Apply to draft with inline word diff ---------- */
  const applyState = { itemId: null, proposed: "" };

  function proposedDraftFrom(content) {
    const raw = String(content || "");
    const fence = raw.match(/```[a-zA-Z0-9_-]*\n([\s\S]*?)```/);
    if (fence && fence[1].trim()) return fence[1].trim();
    return plainDraftText(raw);
  }

  function wordDiff(a, b) {
    const A = String(a).split(/(\s+)/).filter((t) => t !== "");
    const B = String(b).split(/(\s+)/).filter((t) => t !== "");
    const n = A.length;
    const m = B.length;
    if (n * m > 1600000) {
      return { left: [{ t: "del", s: a }], right: [{ t: "ins", s: b }], changed: n + m };
    }
    const w = m + 1;
    const dp = new Uint32Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        dp[i * w + j] = A[i] === B[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1]);
      }
    }
    const left = [];
    const right = [];
    let changed = 0;
    const push = (arr, t, s) => {
      const last = arr[arr.length - 1];
      if (last && last.t === t) last.s += s;
      else arr.push({ t, s });
    };
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (A[i] === B[j]) {
        push(left, "eq", A[i]);
        push(right, "eq", B[j]);
        i++; j++;
      } else if (dp[(i + 1) * w + j] >= dp[i * w + j + 1]) {
        push(left, "del", A[i]);
        if (/\S/.test(A[i])) changed++;
        i++;
      } else {
        push(right, "ins", B[j]);
        if (/\S/.test(B[j])) changed++;
        j++;
      }
    }
    for (; i < n; i++) { push(left, "del", A[i]); if (/\S/.test(A[i])) changed++; }
    for (; j < m; j++) { push(right, "ins", B[j]); if (/\S/.test(B[j])) changed++; }
    return { left, right, changed };
  }

  function diffSegHtml(segs) {
    return segs.map((sg) => sg.t === "eq" ? esc(sg.s) : `<span class="diff-${sg.t}">${esc(sg.s)}</span>`).join("");
  }

  function openApplyDiff(msg) {
    if (!state.studioDocked || !dockWide()) {
      showToast("Dock Studio first (1280px or wider) to apply a reply to a draft.", true);
      return;
    }
    const it = dockItem();
    const ed = $("dock-editor");
    if (!it || !ed) {
      showToast("Pick a Studio draft in the docked pane first.", true);
      return;
    }
    const proposed = proposedDraftFrom(msg.content);
    if (!proposed) return;
    const current = ed.value;
    const d = wordDiff(current, proposed);
    applyState.itemId = it.id;
    applyState.proposed = proposed;
    $("apply-diff-current").innerHTML = current.trim() ? diffSegHtml(d.left) : `<span class="muted mono">Empty draft</span>`;
    $("apply-diff-proposed").innerHTML = diffSegHtml(d.right);
    $("apply-diff-sub").textContent = `${parseThreadMeta(it).key} · ${current.length} to ${proposed.length} chars`;
    $("apply-diff-stats").textContent = d.changed ? `${d.changed} words changed` : "No changes";
    $("apply-diff-modal").classList.remove("hidden");
    const ok = $("btn-apply-confirm");
    if (ok) ok.focus();
  }

  function closeApplyDiff() {
    const el = $("apply-diff-modal");
    if (!el || el.classList.contains("hidden")) return false;
    el.classList.add("hidden");
    applyState.itemId = null;
    applyState.proposed = "";
    return true;
  }

  function confirmApplyDiff() {
    const ed = $("dock-editor");
    if (!ed || dock.itemId !== applyState.itemId) {
      closeApplyDiff();
      showToast("The docked draft changed. Open the diff again.", true);
      return;
    }
    ed.value = applyState.proposed;
    closeApplyDiff();
    markDockDirty(true);
    dockCharUpdate();
    queueDockPreflight();
    ed.focus();
    showToast("Applied to the docked editor. Not saved, not posted. Check preflight, then Save.");
  }

  return {
    ab, applyState, wordDiff, diffSegHtml, proposedDraftFrom, openAbCompare, closeAbCompare,
    refreshAbDiff, bindAbOverlay, openApplyDiff, closeApplyDiff, confirmApplyDiff,
  };
}

/* ==========================================================================
 * v65 R1-D: SAFE UNIFIED DIFF PARSER & DOM RENDERER
 * Strictly uses document.createElement and textContent (zero raw innerHTML).
 * ========================================================================== */

export function parseUnifiedDiff(diffText) {
  const raw = String(diffText || "");
  if (!raw.trim()) return { files: [], totalAdd: 0, totalDel: 0 };
  const lines = raw.split("\n");
  const files = [];
  let cur = null;

  const ensureFile = (name) => {
    cur = { file: name || "patch", added: 0, removed: 0, isNew: false, lines: [] };
    files.push(cur);
    return cur;
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.startsWith("diff --git ")) {
      const m = /^diff --git a\/(.+?) b\/(.+)$/.exec(line);
      ensureFile(m ? m[2] : line.slice(11).trim());
      cur.lines.push({ kind: "meta", text: line });
      continue;
    }
    if (!cur && (line.startsWith("--- ") || line.startsWith("+++ ") || line.startsWith("@@ "))) {
      ensureFile("patch");
    }
    if (!cur) continue;
    if (line.startsWith("new file mode")) {
      cur.isNew = true;
      cur.lines.push({ kind: "meta", text: line });
    } else if (line.startsWith("--- ")) {
      if (line.trim() === "--- /dev/null") cur.isNew = true;
      cur.lines.push({ kind: "meta", text: line });
    } else if (line.startsWith("+++ ")) {
      const target = line.slice(4).trim().replace(/^b\//, "");
      if (target && target !== "/dev/null" && (cur.file === "patch" || !cur.file)) cur.file = target;
      cur.lines.push({ kind: "meta", text: line });
    } else if (line.startsWith("@@")) {
      cur.lines.push({ kind: "hunk", text: line });
    } else if (line.startsWith("+")) {
      cur.added += 1;
      cur.lines.push({ kind: "add", text: line });
    } else if (line.startsWith("-")) {
      cur.removed += 1;
      cur.lines.push({ kind: "del", text: line });
    } else {
      cur.lines.push({ kind: "ctx", text: line });
    }
  }
  const totalAdd = files.reduce((s, f) => s + f.added, 0);
  const totalDel = files.reduce((s, f) => s + f.removed, 0);
  return { files, totalAdd, totalDel };
}

export function renderUnifiedDiff(container, diffText, opts = {}) {
  if (!container) return;
  container.textContent = "";
  const parsed = parseUnifiedDiff(diffText);
  const backendFiles = Array.isArray(opts.fileStats) ? opts.fileStats : [];
  if (!parsed.files.length && !backendFiles.length) return;

  const wrap = document.createElement("div");
  wrap.className = "udiff-wrap";

  const head = document.createElement("div");
  head.className = "udiff-head mono";
  const fileCount = parsed.files.length || backendFiles.length;
  const totalAdd = parsed.files.length
    ? parsed.totalAdd
    : backendFiles.reduce((s, f) => s + Number(f.added || f.additions || 0), 0);
  const totalDel = parsed.files.length
    ? parsed.totalDel
    : backendFiles.reduce((s, f) => s + Number(f.removed || f.deletions || 0), 0);

  const summary = document.createElement("span");
  summary.className = "udiff-summary";
  summary.textContent = `${fileCount} file${fileCount === 1 ? "" : "s"}`;
  head.appendChild(summary);

  const addBadge = document.createElement("span");
  addBadge.className = "udiff-stat-add";
  addBadge.textContent = `+${totalAdd}`;
  head.appendChild(addBadge);

  const delBadge = document.createElement("span");
  delBadge.className = "udiff-stat-del";
  delBadge.textContent = `-${totalDel}`;
  head.appendChild(delBadge);

  if (opts.truncated) {
    const tr = document.createElement("span");
    tr.className = "udiff-trunc";
    tr.textContent = "truncated (64 KiB cap)";
    head.appendChild(tr);
  }

  const sha = String(opts.diffSha256 || "").trim();
  if (sha) {
    const shaEl = document.createElement("span");
    shaEl.className = "udiff-sha";
    shaEl.title = `SHA-256: ${sha}`;
    shaEl.textContent = `sha256:${sha.slice(0, 16)}`;
    head.appendChild(shaEl);
  }
  wrap.appendChild(head);

  const list = parsed.files.length ? parsed.files : backendFiles.map((f) => ({
    file: String(f.file || f.path || "file"),
    added: Number(f.added || f.additions || 0),
    removed: Number(f.removed || f.deletions || 0),
    isNew: Boolean(f.is_new || f.status === "A"),
    lines: [],
  }));

  list.forEach((f) => {
    const det = document.createElement("details");
    det.className = "udiff-file";
    det.open = true;

    const sum = document.createElement("summary");
    sum.className = "udiff-file-head mono";

    const nameEl = document.createElement("span");
    nameEl.className = "udiff-file-name";
    nameEl.textContent = f.file;
    sum.appendChild(nameEl);

    if (f.isNew) {
      const np = document.createElement("span");
      np.className = "udiff-new-pill";
      np.textContent = "NEW";
      sum.appendChild(np);
    }

    const stats = document.createElement("span");
    stats.className = "udiff-file-stats";
    const fa = document.createElement("span");
    fa.className = "udiff-stat-add";
    fa.textContent = `+${f.added}`;
    const fd = document.createElement("span");
    fd.className = "udiff-stat-del";
    fd.textContent = `-${f.removed}`;
    stats.appendChild(fa);
    stats.appendChild(fd);
    sum.appendChild(stats);
    det.appendChild(sum);

    if (f.lines.length) {
      const pre = document.createElement("pre");
      pre.className = "udiff-pre mono";
      f.lines.forEach((ln, idx) => {
        const span = document.createElement("span");
        span.className = `cli-diff-line cli-diff-${ln.kind}`;
        span.textContent = ln.text;
        pre.appendChild(span);
        if (idx < f.lines.length - 1) pre.appendChild(document.createTextNode("\n"));
      });
      det.appendChild(pre);
    }
    wrap.appendChild(det);
  });

  container.appendChild(wrap);
}
