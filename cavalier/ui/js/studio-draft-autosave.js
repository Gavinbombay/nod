/* Cavalier Studio Composer Draft Auto-Save & Per-Post 280-Char Meter (v106)
 * Pure DOM (zero innerHTML, zero inline styles), bounded <= 16 KiB UTF-8 localStorage cache,
 * strictly wiped on cavalier:locked and explicit Discard / Clear or successful Save/Queue/Post.
 */

export const STUDIO_DRAFT_KEY = "cavalier_studio_draft_v1";
export const STUDIO_DRAFT_MAX_BYTES = 16384;
const SAVE_DEBOUNCE_MS = 350;

let debounceTimer = 0;
let lockBound = false;

function utf8Bytes(str) {
  try {
    return new TextEncoder().encode(String(str || "")).length;
  } catch {
    return String(str || "").length * 2;
  }
}

export function studio280Tone(len) {
  const n = Number(len) || 0;
  if (n > 275) return "is-coral";
  if (n > 240) return "is-amber";
  return "is-teal";
}

export function studio280StatusText(len) {
  const n = Math.max(0, Math.floor(Number(len) || 0));
  if (n > 280) return `${n - 280} over 280`;
  if (n > 240) return `${280 - n} left`;
  return `${n} / 280`;
}

export function clearStudioDraftStorage() {
  if (debounceTimer) {
    clearTimeout(debounceTimer);
    debounceTimer = 0;
  }
  try {
    localStorage.removeItem(STUDIO_DRAFT_KEY);
  } catch {
    // ignore storage errors
  }
}

export function bindStudioDraftLockGuard() {
  if (lockBound) return;
  lockBound = true;
  window.addEventListener("cavalier:locked", () => {
    clearStudioDraftStorage();
    const pill = document.getElementById("studio-draft-pill");
    if (pill) pill.classList.add("hidden");
    const clr = document.getElementById("btn-studio-draft-clear");
    if (clr) clr.classList.add("hidden");
    const ban = document.getElementById("studio-draft-banner");
    if (ban) ban.remove();
  });
}

export function loadStudioDraft() {
  try {
    const raw = localStorage.getItem(STUDIO_DRAFT_KEY);
    if (!raw || utf8Bytes(raw) > STUDIO_DRAFT_MAX_BYTES) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || parsed.v !== 1) return null;
    const threadKey = typeof parsed.thread_key === "string" ? parsed.thread_key.slice(0, 160) : "";
    const postsIn = parsed.posts && typeof parsed.posts === "object" ? parsed.posts : null;
    if (!threadKey || !postsIn) return null;
    const posts = {};
    let count = 0;
    for (const [pid, val] of Object.entries(postsIn)) {
      if (count >= 25) break;
      const safeId = String(pid || "").trim().slice(0, 80);
      if (!safeId || !val || typeof val !== "object") continue;
      const text = typeof val.text === "string" ? val.text.slice(0, 4200) : "";
      const title = typeof val.article_title === "string" ? val.article_title.slice(0, 240) : "";
      posts[safeId] = { text, article_title: title };
      count += 1;
    }
    if (count === 0) return null;
    return {
      v: 1,
      saved_at: Number(parsed.saved_at) || 0,
      thread_key: threadKey,
      posts,
    };
  } catch {
    return null;
  }
}

export function saveStudioDraftNow(threadKey, postsMap) {
  const safeKey = String(threadKey || "").trim().slice(0, 160);
  if (!safeKey || !postsMap || typeof postsMap !== "object") return false;
  const cleanPosts = {};
  let hasContent = false;
  let count = 0;
  for (const [pid, val] of Object.entries(postsMap)) {
    if (count >= 25) break;
    const safeId = String(pid || "").trim().slice(0, 80);
    if (!safeId || !val || typeof val !== "object") continue;
    const text = typeof val.text === "string" ? val.text.slice(0, 4200) : "";
    const title = typeof val.article_title === "string" ? val.article_title.slice(0, 240) : "";
    if (text.trim() || title.trim()) hasContent = true;
    cleanPosts[safeId] = { text, article_title: title };
    count += 1;
  }
  if (!hasContent || count === 0) {
    clearStudioDraftStorage();
    return false;
  }
  const payload = {
    v: 1,
    saved_at: Date.now(),
    thread_key: safeKey,
    posts: cleanPosts,
  };
  let serialized = JSON.stringify(payload);
  // Enforce strict <= 16 KiB UTF-8 cap by trimming text safely if needed
  if (utf8Bytes(serialized) > STUDIO_DRAFT_MAX_BYTES) {
    const keys = Object.keys(cleanPosts);
    for (const k of keys) {
      cleanPosts[k].text = cleanPosts[k].text.slice(0, 1000);
      cleanPosts[k].article_title = cleanPosts[k].article_title.slice(0, 120);
      serialized = JSON.stringify(payload);
      if (utf8Bytes(serialized) <= STUDIO_DRAFT_MAX_BYTES) break;
    }
    if (utf8Bytes(serialized) > STUDIO_DRAFT_MAX_BYTES) return false;
  }
  try {
    localStorage.setItem(STUDIO_DRAFT_KEY, serialized);
    return true;
  } catch {
    return false;
  }
}

export function scheduleStudioDraftSave(threadKey, readPostsFn, onSaved) {
  if (debounceTimer) clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => {
    debounceTimer = 0;
    const map = typeof readPostsFn === "function" ? readPostsFn() : null;
    const ok = saveStudioDraftNow(threadKey, map);
    if (typeof onSaved === "function") onSaved(ok);
  }, SAVE_DEBOUNCE_MS);
}

export function clearStudioDraftForThread(threadKey) {
  const cur = loadStudioDraft();
  if (!cur || cur.thread_key === String(threadKey || "").trim()) {
    clearStudioDraftStorage();
  }
}

export function mountStudio280Meter(hostEl, postId, initialLen) {
  if (!hostEl) return null;
  hostEl.textContent = "";
  const len = Math.max(0, Math.floor(Number(initialLen) || 0));
  const tone = studio280Tone(len);

  const row = document.createElement("div");
  row.className = "studio-280-bar";
  row.setAttribute("data-studio-280-bar", String(postId));

  const prog = document.createElement("progress");
  prog.className = `studio-280-meter ${tone}`;
  prog.max = 280;
  prog.value = Math.min(len, 280);
  prog.setAttribute("data-studio-280-meter", String(postId));
  prog.setAttribute("aria-label", "Post character count out of 280");

  const status = document.createElement("span");
  status.className = `studio-280-status mono ${tone}`;
  status.setAttribute("data-studio-280-status", String(postId));
  status.textContent = studio280StatusText(len);

  row.appendChild(prog);
  row.appendChild(status);
  hostEl.appendChild(row);
  return row;
}

export function syncStudio280Meter(wbEl, postId, len) {
  if (!wbEl) return;
  const n = Math.max(0, Math.floor(Number(len) || 0));
  const tone = studio280Tone(n);
  const tones = ["is-teal", "is-amber", "is-coral"];
  const prog = wbEl.querySelector(`[data-studio-280-meter="${postId}"]`);
  const status = wbEl.querySelector(`[data-studio-280-status="${postId}"]`);
  if (prog) {
    prog.value = Math.min(n, 280);
    tones.forEach((t) => prog.classList.toggle(t, t === tone));
  }
  if (status) {
    status.textContent = studio280StatusText(n);
    tones.forEach((t) => status.classList.toggle(t, t === tone));
  }
}

export function mountStudioDraftControls(hostEl, opts) {
  if (!hostEl || !opts) return null;
  bindStudioDraftLockGuard();
  hostEl.textContent = "";

  const { threadKey, baselinePosts, onRestore, onDiscard } = opts;
  const saved = loadStudioDraft();
  const hasRestorable = Boolean(
    saved
    && saved.thread_key === String(threadKey || "").trim()
    && Object.keys(saved.posts).some((pid) => {
      const base = baselinePosts[pid];
      if (!base) return false;
      const sv = saved.posts[pid];
      return (sv.text !== base.text) || (sv.article_title !== base.article_title);
    })
  );

  const wrap = document.createElement("div");
  wrap.className = "studio-draft-wrap";

  const statusRow = document.createElement("div");
  statusRow.id = "studio-draft-status-row";
  statusRow.className = "studio-draft-status-row";

  const pill = document.createElement("span");
  pill.id = "studio-draft-pill";
  pill.className = hasRestorable ? "studio-draft-pill mono" : "studio-draft-pill mono hidden";
  pill.setAttribute("role", "status");
  pill.setAttribute("aria-live", "polite");
  pill.textContent = "Draft Saved";

  const clearBtn = document.createElement("button");
  clearBtn.type = "button";
  clearBtn.id = "btn-studio-draft-clear";
  clearBtn.className = hasRestorable ? "hw-btn hw-btn-sm studio-draft-btn mono" : "hw-btn hw-btn-sm studio-draft-btn mono hidden";
  clearBtn.textContent = "Discard";
  clearBtn.addEventListener("click", () => {
    clearStudioDraftStorage();
    pill.classList.add("hidden");
    clearBtn.classList.add("hidden");
    const ban = document.getElementById("studio-draft-banner");
    if (ban) ban.remove();
    if (typeof onDiscard === "function") onDiscard();
  });

  statusRow.appendChild(pill);
  statusRow.appendChild(clearBtn);
  wrap.appendChild(statusRow);

  if (hasRestorable) {
    const banner = document.createElement("div");
    banner.id = "studio-draft-banner";
    banner.className = "studio-draft-banner";
    banner.setAttribute("role", "status");
    banner.setAttribute("aria-live", "polite");

    const msg = document.createElement("span");
    msg.className = "studio-draft-msg";
    msg.textContent = "Local draft saved for this thread. Restore your edits or discard?";

    const acts = document.createElement("div");
    acts.className = "studio-draft-actions";

    const restoreBtn = document.createElement("button");
    restoreBtn.type = "button";
    restoreBtn.id = "btn-studio-draft-restore";
    restoreBtn.className = "hw-btn hw-btn-sm hw-btn-primary studio-draft-btn";
    restoreBtn.textContent = "Restore Draft";
    restoreBtn.addEventListener("click", () => {
      if (typeof onRestore === "function") onRestore(saved.posts);
      banner.remove();
      pill.classList.remove("hidden");
      clearBtn.classList.remove("hidden");
    });

    const discBtn = document.createElement("button");
    discBtn.type = "button";
    discBtn.id = "btn-studio-draft-discard";
    discBtn.className = "hw-btn hw-btn-sm studio-draft-btn";
    discBtn.textContent = "Discard";
    discBtn.addEventListener("click", () => {
      clearStudioDraftStorage();
      banner.remove();
      pill.classList.add("hidden");
      clearBtn.classList.add("hidden");
      if (typeof onDiscard === "function") onDiscard();
    });

    acts.appendChild(restoreBtn);
    acts.appendChild(discBtn);
    banner.appendChild(msg);
    banner.appendChild(acts);
    wrap.appendChild(banner);
  }

  hostEl.appendChild(wrap);
  return {
    markSaved(active) {
      pill.classList.toggle("hidden", !active);
      clearBtn.classList.toggle("hidden", !active);
    },
  };
}
