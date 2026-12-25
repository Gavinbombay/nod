/* Cavalier Fleet Receipt Artifact Viewer (v70 R6-A)
 * Opens the exact bytes named by a fleet receipt (GET /api/fleet/receipts/<id>/artifact).
 * Only image/png (<= 10 MiB, 89 50 4E 47 magic) and video/mp4 (<= 32 MiB, "ftyp" box) are shown.
 * Race safe: a monotonic request sequence plus AbortController means a slow MP4 can never
 * overwrite a newer PNG, and every blob: URL is revoked on switch or close.
 * Strict CSP: zero innerHTML, zero inline handlers, all text through textContent.
 */

const LIMITS = { "image/png": 10 * 1024 * 1024, "video/mp4": 32 * 1024 * 1024 };
const ARTIFACT_URL_RE = /^\/api\/fleet\/receipts\/[A-Za-z0-9_.:-]{1,96}\/artifact$/;
const HEX64_RE = /^[a-f0-9]{64}$/;

function mimeForReceipt(r) {
  const m = String((r && r.artifact_mime) || "").toLowerCase();
  if (m === "image/png" || m === "video/mp4") return m;
  const name = String((r && r.artifact_name) || "").toLowerCase();
  if (name.endsWith(".png")) return "image/png";
  if (name.endsWith(".mp4")) return "video/mp4";
  return "";
}

export function isPreviewableReceipt(r) {
  return Boolean(r && r.artifact_name && mimeForReceipt(r) && (r.receipt_id || r.artifact_url));
}

function artifactUrlFor(r) {
  const given = String((r && r.artifact_url) || "");
  if (ARTIFACT_URL_RE.test(given)) return given;
  const rid = String((r && r.receipt_id) || "");
  if (!rid) return "";
  const built = `/api/fleet/receipts/${encodeURIComponent(rid)}/artifact`;
  return ARTIFACT_URL_RE.test(built) ? built : "";
}

function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v >= 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(1)} MiB`;
  if (v >= 1024) return `${Math.round(v / 1024)} KiB`;
  return `${v} B`;
}

function magicOk(mime, bytes) {
  if (!bytes || bytes.length < 12) return false;
  if (mime === "image/png") {
    return bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47
      && bytes[4] === 0x0d && bytes[5] === 0x0a && bytes[6] === 0x1a && bytes[7] === 0x0a;
  }
  if (mime === "video/mp4") {
    return bytes[4] === 0x66 && bytes[5] === 0x74 && bytes[6] === 0x79 && bytes[7] === 0x70;
  }
  return false;
}

async function sha256Hex(buf) {
  if (!globalThis.crypto || !globalThis.crypto.subtle) return "";
  const digest = await globalThis.crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

function describeStatus(status) {
  if (status === 409) return "Artifact digest no longer matches its receipt (409). Refusing to show stale bytes.";
  if (status === 415) return "Artifact type is not an allowed PNG or MP4 (415).";
  if (status === 413) return "Artifact is larger than the preview cap (413).";
  if (status === 404) return "Artifact is no longer available on disk (404).";
  if (status === 403) return "Operator PIN session required (403).";
  if (status === 401) return "Session locked. Unlock Cavalier with your PIN.";
  return `Artifact request failed (HTTP ${status}).`;
}

let viewer = null;

function buildViewer(showToast) {
  const st = { seq: 0, controller: null, blobUrl: "", lastFocus: null };

  const root = document.createElement("div");
  root.className = "artifact-viewer";
  root.id = "artifact-viewer";
  root.hidden = true;
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-modal", "true");
  root.setAttribute("aria-labelledby", "artifact-viewer-title");

  const panel = document.createElement("div");
  panel.className = "artifact-viewer-panel";

  const head = document.createElement("div");
  head.className = "artifact-viewer-head";
  const titleWrap = document.createElement("div");
  titleWrap.className = "artifact-viewer-titles";
  const title = document.createElement("div");
  title.className = "artifact-viewer-title mono";
  title.id = "artifact-viewer-title";
  const sub = document.createElement("div");
  sub.className = "artifact-viewer-sub mono";
  titleWrap.appendChild(title);
  titleWrap.appendChild(sub);
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "hw-btn hw-btn-sm artifact-viewer-close";
  closeBtn.textContent = "Close";
  head.appendChild(titleWrap);
  head.appendChild(closeBtn);

  const badges = document.createElement("div");
  badges.className = "artifact-viewer-badges mono";

  const stage = document.createElement("div");
  stage.className = "artifact-viewer-stage";

  panel.appendChild(head);
  panel.appendChild(badges);
  panel.appendChild(stage);
  root.appendChild(panel);
  document.body.appendChild(root);

  function setBadges(list) {
    badges.textContent = "";
    list.forEach(([tone, text]) => {
      const b = document.createElement("span");
      b.className = `artifact-badge is-${tone}`;
      b.textContent = text;
      badges.appendChild(b);
    });
  }

  function setMessage(text, tone = "info") {
    stage.textContent = "";
    const msg = document.createElement("div");
    msg.className = `artifact-viewer-msg is-${tone}`;
    msg.setAttribute("role", tone === "error" ? "alert" : "status");
    msg.textContent = text;
    stage.appendChild(msg);
  }

  function releaseBlob() {
    if (st.blobUrl) {
      try { URL.revokeObjectURL(st.blobUrl); } catch {}
      st.blobUrl = "";
    }
  }

  function cancelInflight() {
    if (st.controller) {
      try { st.controller.abort(); } catch {}
      st.controller = null;
    }
  }

  function close() {
    st.seq += 1;
    cancelInflight();
    stage.textContent = "";
    releaseBlob();
    root.hidden = true;
    document.removeEventListener("keydown", onKey, true);
    if (st.lastFocus && typeof st.lastFocus.focus === "function") {
      try { st.lastFocus.focus(); } catch {}
    }
    st.lastFocus = null;
  }

  function onKey(e) {
    if (e.key === "Escape" && !root.hidden) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }

  closeBtn.addEventListener("click", close);
  root.addEventListener("click", (e) => { if (e.target === root) close(); });

  async function open(receipt) {
    const mime = mimeForReceipt(receipt);
    const url = artifactUrlFor(receipt);
    const name = String((receipt && receipt.artifact_name) || "artifact");
    const expected = String((receipt && receipt.artifact_sha256) || "").toLowerCase();
    st.seq += 1;
    const mySeq = st.seq;
    cancelInflight();
    stage.textContent = "";
    releaseBlob();

    if (root.hidden) {
      st.lastFocus = document.activeElement;
      root.hidden = false;
      document.addEventListener("keydown", onKey, true);
    }
    title.textContent = name;
    sub.textContent = `${receipt && receipt.receipt_id ? receipt.receipt_id : "receipt"} · ${mime || "unknown type"}`;
    closeBtn.focus();

    if (!mime || !url) {
      setBadges([["red", "Blocked"]]);
      setMessage("This receipt does not name a previewable PNG or MP4 artifact.", "error");
      return;
    }
    setBadges([["muted", mime === "video/mp4" ? "MP4" : "PNG"], ["muted", "Loading"]]);
    setMessage("Loading exact receipt bytes...");

    const controller = new AbortController();
    st.controller = controller;
    try {
      const resp = await fetch(url, {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: controller.signal,
      });
      if (mySeq !== st.seq) return;
      if (!resp.ok) {
        setBadges([["red", `HTTP ${resp.status}`]]);
        setMessage(describeStatus(resp.status), "error");
        return;
      }
      const ctype = String(resp.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase();
      if (ctype !== mime) {
        setBadges([["red", "Type mismatch"]]);
        setMessage(`Server sent ${ctype || "an unknown type"} but the receipt names ${mime}. Not shown.`, "error");
        return;
      }
      const cap = LIMITS[mime];
      const declared = Number(resp.headers.get("Content-Length") || 0);
      if (declared && declared > cap) {
        cancelInflight();
        setBadges([["red", "Too large"]]);
        setMessage(`Artifact is ${fmtBytes(declared)}, above the ${fmtBytes(cap)} preview cap.`, "error");
        return;
      }
      const buf = await resp.arrayBuffer();
      if (mySeq !== st.seq) return;
      if (buf.byteLength > cap) {
        setBadges([["red", "Too large"]]);
        setMessage(`Artifact is ${fmtBytes(buf.byteLength)}, above the ${fmtBytes(cap)} preview cap.`, "error");
        return;
      }
      const head12 = new Uint8Array(buf, 0, Math.min(12, buf.byteLength));
      if (!magicOk(mime, head12)) {
        setBadges([["red", "Bad signature"]]);
        setMessage(`File signature does not match ${mime}. Not shown.`, "error");
        return;
      }
      const headerSha = String(resp.headers.get("X-Artifact-SHA256") || "").toLowerCase();
      const want = HEX64_RE.test(expected) ? expected : (HEX64_RE.test(headerSha) ? headerSha : "");
      let digestBadge = ["amber", "sha256 not recorded"];
      if (want) {
        const got = await sha256Hex(buf);
        if (mySeq !== st.seq) return;
        if (!got) {
          digestBadge = ["amber", "sha256 unchecked (no WebCrypto)"];
        } else if (got !== want) {
          setBadges([["red", "Digest mismatch"]]);
          setMessage("Downloaded bytes do not match the receipt digest. Not shown.", "error");
          return;
        } else {
          digestBadge = ["emerald", `sha256 ${got.slice(0, 12)} verified`];
        }
      }

      const blobUrl = URL.createObjectURL(new Blob([buf], { type: mime }));
      if (mySeq !== st.seq) {
        try { URL.revokeObjectURL(blobUrl); } catch {}
        return;
      }
      st.blobUrl = blobUrl;
      stage.textContent = "";
      let media;
      if (mime === "video/mp4") {
        media = document.createElement("video");
        media.controls = true;
        media.playsInline = true;
        media.setAttribute("playsinline", "");
        media.preload = "metadata";
        media.className = "artifact-viewer-media";
      } else {
        media = document.createElement("img");
        media.alt = `Receipt artifact ${name}`;
        media.decoding = "async";
        media.className = "artifact-viewer-media";
      }
      media.addEventListener("error", () => {
        if (mySeq !== st.seq) return;
        setMessage("The browser could not decode this artifact.", "error");
      });
      media.src = blobUrl;
      stage.appendChild(media);
      setBadges([["muted", mime === "video/mp4" ? "MP4" : "PNG"], ["muted", fmtBytes(buf.byteLength)], ["emerald", "Signature OK"], digestBadge]);
    } catch (err) {
      if (mySeq !== st.seq) return;
      if (err && err.name === "AbortError") return;
      setBadges([["red", "Failed"]]);
      setMessage("Could not load the artifact.", "error");
      if (showToast) showToast("Artifact preview failed.", true);
    } finally {
      if (st.controller === controller) st.controller = null;
    }
  }

  return { open, close, isOpen: () => !root.hidden };
}

export function installArtifactViewer({ showToast } = {}) {
  if (viewer) return viewer;
  viewer = buildViewer(showToast);
  window.addEventListener("cavalier:preview-artifact", (e) => {
    const r = e && e.detail ? e.detail.receipt : null;
    if (r) viewer.open(r);
  });
  window.addEventListener("cavalier:locked", () => { if (viewer.isOpen()) viewer.close(); });
  return viewer;
}

export function previewReceiptArtifact(receipt) {
  try { window.dispatchEvent(new CustomEvent("cavalier:preview-artifact", { detail: { receipt } })); } catch {}
}
