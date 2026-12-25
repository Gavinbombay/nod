/* Cavalier Studio Evidence Composer Picker (v68 R4-C Fork B)
 * Fetches verified Dossiers (CASE-*) and completed Blinded Councils (COUNCIL-*)
 * from GET /api/studio/evidence-sources and inserts citation-pinned snippets via
 * POST /api/studio/evidence-snippet into the active Studio textarea.
 * Strict CSP, 100% DOM createElement + textContent (zero innerHTML), never auto-posts.
 */

function insertIntoTextarea(textarea, snippet) {
  if (!textarea || !snippet) return;
  const text = String(snippet).trim();
  if (!text) return;
  const val = String(textarea.value || "");
  const start = typeof textarea.selectionStart === "number" ? textarea.selectionStart : val.length;
  const end = typeof textarea.selectionEnd === "number" ? textarea.selectionEnd : val.length;
  const before = val.slice(0, start);
  const after = val.slice(end);
  const padBefore = before && !before.endsWith("\n\n") ? (before.endsWith("\n") ? "\n" : "\n\n") : "";
  const padAfter = after && !after.startsWith("\n") ? "\n\n" : "";
  const next = `${before}${padBefore}${text}${padAfter}${after}`;
  textarea.value = next;
  const caret = before.length + padBefore.length + text.length;
  try {
    textarea.focus();
    textarea.setSelectionRange(caret, caret);
  } catch {}
  textarea.dispatchEvent(new Event("input", { bubbles: true }));
}

export function createEvidencePicker({ api, showToast }) {
  let cachedSources = null;
  let fetchedAt = 0;

  async function loadSources(force = false) {
    if (!force && Array.isArray(cachedSources) && Date.now() - fetchedAt < 15000) {
      return { ok: true, sources: cachedSources };
    }
    try {
      const res = await api("/api/studio/evidence-sources?limit=20");
      if (res && res.ok && res.data && Array.isArray(res.data.sources)) {
        cachedSources = res.data.sources;
        fetchedAt = Date.now();
        return { ok: true, sources: cachedSources };
      }
      return {
        ok: false,
        error: (res && res.data && (res.data.message || res.data.error)) || "Could not load evidence sources.",
      };
    } catch {
      return { ok: false, error: "Could not load evidence sources." };
    }
  }

  function renderPanel(mountEl, textareaEl, sources, opts = {}) {
    mountEl.textContent = "";
    const box = document.createElement("div");
    box.className = "ev-picker";

    const head = document.createElement("div");
    head.className = "ev-picker-head";
    const title = document.createElement("span");
    title.className = "ev-picker-title mono";
    title.textContent = "Attach Verified Evidence (Draft Only)";
    head.appendChild(title);

    const actions = document.createElement("div");
    actions.className = "ev-picker-head-actions";
    const refBtn = document.createElement("button");
    refBtn.type = "button";
    refBtn.className = "hw-btn hw-btn-sm";
    refBtn.textContent = "Refresh";
    refBtn.addEventListener("click", () => open(mountEl, textareaEl, { ...opts, force: true }));
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "hw-btn hw-btn-sm";
    closeBtn.textContent = "Close";
    closeBtn.addEventListener("click", () => { mountEl.hidden = true; });
    actions.appendChild(refBtn);
    actions.appendChild(closeBtn);
    head.appendChild(actions);
    box.appendChild(head);

    if (opts.statusText) {
      const st = document.createElement("div");
      st.className = `ev-picker-status mono${opts.isError ? " is-error" : ""}`;
      st.setAttribute("role", "status");
      st.textContent = opts.statusText;
      box.appendChild(st);
    }

    if (!sources || !sources.length) {
      if (!opts.loading) {
        const empty = document.createElement("div");
        empty.className = "ev-picker-empty";
        empty.textContent = "No verified Dossiers or completed Blinded Councils available yet.";
        box.appendChild(empty);
      }
      mountEl.appendChild(box);
      return;
    }

    const list = document.createElement("div");
    list.className = "ev-picker-list";
    sources.forEach((src) => {
      const row = document.createElement("div");
      row.className = "ev-picker-row";

      const meta = document.createElement("div");
      meta.className = "ev-picker-meta";

      const top = document.createElement("div");
      top.className = "ev-picker-top mono";
      const badge = document.createElement("span");
      const isCouncil = String(src.source_type || "").toLowerCase() === "council";
      badge.className = `ev-picker-badge ${isCouncil ? "is-council" : "is-case"}`;
      badge.textContent = isCouncil ? "COUNCIL" : "DOSSIER";
      top.appendChild(badge);

      const idSpan = document.createElement("span");
      idSpan.className = "ev-picker-id";
      idSpan.textContent = String(src.source_id || "");
      top.appendChild(idSpan);

      if (src.digest_prefix) {
        const dig = document.createElement("span");
        dig.className = "ev-picker-digest";
        dig.textContent = `sha256:${String(src.digest_prefix)}`;
        top.appendChild(dig);
      }
      meta.appendChild(top);

      const ttl = document.createElement("div");
      ttl.className = "ev-picker-label";
      ttl.textContent = String(src.title || src.citation_label || src.source_id || "");
      meta.appendChild(ttl);

      if (src.verdict) {
        const vd = document.createElement("div");
        vd.className = "ev-picker-verdict mono";
        vd.textContent = String(src.verdict);
        meta.appendChild(vd);
      }

      const insBtn = document.createElement("button");
      insBtn.type = "button";
      insBtn.className = "hw-btn hw-btn-sm hw-btn-primary ev-insert-btn";
      insBtn.setAttribute("data-ev-insert", String(src.source_id || ""));
      insBtn.textContent = "Insert";
      insBtn.addEventListener("click", async () => {
        insBtn.disabled = true;
        insBtn.textContent = "Inserting...";
        const body = isCouncil
          ? { council_id: String(src.source_id || ""), max_chars: 600 }
          : { case_id: String(src.source_id || ""), max_chars: 600 };
        try {
          const res = await api("/api/studio/evidence-snippet", { method: "POST", body });
          if (res && res.ok && res.data) {
            const d = res.data;
            const snippet = String(d.snippet_text || "").trim()
              || `[${String(d.citation_label || d.source_id || "")}]`;
            insertIntoTextarea(textareaEl, snippet);
            const msg = `Attached ${d.source_id || src.source_id} (${d.digest_prefix || "verified"}). Draft only.`;
            if (showToast) showToast(msg);
            if (typeof opts.onInserted === "function") opts.onInserted(d);
            mountEl.hidden = true;
          } else {
            const errMsg = res && res.status === 409
              ? "Council is still running. Wait until COMPLETED to attach its receipt."
              : ((res && res.data && (res.data.message || res.data.error)) || "Could not fetch evidence snippet.");
            if (showToast) showToast(errMsg, true);
            renderPanel(mountEl, textareaEl, sources, { ...opts, statusText: errMsg, isError: true });
          }
        } catch {
          const errMsg = "Could not fetch evidence snippet.";
          if (showToast) showToast(errMsg, true);
          renderPanel(mountEl, textareaEl, sources, { ...opts, statusText: errMsg, isError: true });
        }
      });

      row.appendChild(meta);
      row.appendChild(insBtn);
      list.appendChild(row);
    });
    box.appendChild(list);
    mountEl.appendChild(box);
  }

  async function open(mountEl, textareaEl, opts = {}) {
    if (!mountEl || !textareaEl) return;
    mountEl.hidden = false;
    renderPanel(mountEl, textareaEl, [], { ...opts, loading: true, statusText: "Loading verified Dossiers and Councils..." });
    const res = await loadSources(Boolean(opts.force));
    if (!res.ok) {
      renderPanel(mountEl, textareaEl, [], { ...opts, statusText: res.error, isError: true });
      return;
    }
    renderPanel(mountEl, textareaEl, res.sources, opts);
  }

  function toggle(mountEl, textareaEl, opts = {}) {
    if (!mountEl || !textareaEl) return;
    if (!mountEl.hidden) {
      mountEl.hidden = true;
      return;
    }
    open(mountEl, textareaEl, opts);
  }

  return { open, toggle, loadSources };
}
