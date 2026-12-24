/* Cavalier MFD: Frosted-glass 16:9 Media Lightbox (v34 Pass 17, REQ-24)
 *
 * Zero-dependency ES module. Clicking any image or chart thumbnail in Studio preview, the Studio
 * Media Gallery, Inbox cards or Shipped cards opens the full-resolution file in a frosted 16:9
 * stage (object-fit: contain, max 92vw x 82vh) with a caption bar: filename, natural pixel
 * dimensions once loaded, an aspect ratio pill and Copy Filename.
 *
 * "Attach to Studio" only appears when the image came from the Media Gallery and a Studio draft is
 * open. It reuses the gallery's draft-only save-reply path: it never queues, approves or posts.
 *
 * Accessibility: role="dialog" + aria-modal, focus moves in on open and returns on close, Tab is
 * trapped inside, Escape and backdrop click close, Left / Right step through the active
 * collection when it holds more than one image. While open, keys never reach global shortcuts.
 */

/* Thumbnails the lightbox owns. Extra sites opt in with data-lightbox="<group>". */
const THUMB_SELECTOR = [
  "img[data-lightbox]",
  "img.studio-media-preview",
  "img.gal-thumb",
  ".xpv-media img",
].join(", ");

/* The collection is every lightbox image inside the nearest of these containers. */
const SCOPE_SELECTOR = [
  "[data-lightbox-scope]",
  "#gal-grid",
  "#social-workbench",
  "#social-list-col",
  "#social-queue-list",
  "#social-shipped-list",
].join(", ");

const NAMED_RATIOS = [
  [16 / 9, "16:9"], [9 / 16, "9:16"], [4 / 3, "4:3"], [3 / 4, "3:4"], [3 / 2, "3:2"],
  [2 / 3, "2:3"], [1, "1:1"], [21 / 9, "21:9"], [4 / 5, "4:5"], [5 / 4, "5:4"], [1.91, "1.91:1"],
];

function gcd(a, b) { return b ? gcd(b, a % b) : a; }

export function aspectLabel(w, h) {
  if (!w || !h) return "";
  const r = w / h;
  const hit = NAMED_RATIOS.find(([v]) => Math.abs(r - v) / v < 0.012);
  if (hit) return hit[1];
  const g = gcd(w, h);
  const a = w / g;
  const b = h / g;
  return a <= 50 && b <= 50 ? `${a}:${b}` : `${r.toFixed(2)}:1`;
}

function fileNameFromUrl(src) {
  try {
    const path = new URL(src, window.location.href).pathname;
    return decodeURIComponent(path.split("/").pop() || "") || "image";
  } catch (_) {
    return String(src || "").split("?")[0].split("/").pop() || "image";
  }
}

export function createMediaLightbox(ctx = {}) {
  const { copyText, showToast, resolveActions, onClose } = ctx;
  const lb = { el: null, items: [], index: 0, returnFocus: null, token: 0, bound: false };

  /* ---------- collection ---------- */
  function itemFromImg(img) {
    const src = img.currentSrc || img.src || img.getAttribute("src") || "";
    const name = img.getAttribute("data-lightbox-name") || img.getAttribute("data-gal-img") || fileNameFromUrl(src);
    return {
      src,
      name,
      path: img.getAttribute("data-gal-path") || "",
      origin: img.classList.contains("gal-thumb") ? "gallery" : (img.getAttribute("data-lightbox") || "preview"),
      alt: img.getAttribute("alt") || name,
    };
  }
  function isUsable(img) {
    if (!img || !(img.currentSrc || img.getAttribute("src"))) return false;
    return !(img.complete && img.naturalWidth === 0);   // skip broken thumbnails
  }
  function collectionFor(img) {
    const scope = img.closest(SCOPE_SELECTOR);
    const imgs = scope ? Array.from(scope.querySelectorAll(THUMB_SELECTOR)).filter(isUsable) : [img];
    if (!imgs.includes(img)) imgs.unshift(img);
    const seen = new Set();
    const items = [];
    let index = 0;
    imgs.forEach((node) => {
      const it = itemFromImg(node);
      if (!it.src || seen.has(it.src)) { if (node === img) index = items.findIndex((x) => x.src === it.src); return; }
      seen.add(it.src);
      if (node === img) index = items.length;
      items.push(it);
    });
    return { items, index: Math.max(0, index) };
  }

  /* ---------- DOM ---------- */
  function build() {
    if (lb.el) return lb.el;
    const el = document.createElement("div");
    el.id = "media-lightbox";
    el.className = "lb-overlay";
    el.hidden = true;
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.setAttribute("aria-labelledby", "lb-name");
    el.setAttribute("aria-describedby", "lb-meta");
    el.innerHTML = `
      <div class="lb-panel">
        <div class="lb-stage" data-lb-stage>
          <i class="lb-corner lb-tl" aria-hidden="true"></i><i class="lb-corner lb-tr" aria-hidden="true"></i>
          <i class="lb-corner lb-bl" aria-hidden="true"></i><i class="lb-corner lb-br" aria-hidden="true"></i>
          <button type="button" class="lb-nav lb-prev" data-lb-prev aria-label="Previous image"><span class="chev chev-left" aria-hidden="true"></span></button>
          <img class="lb-img" data-lb-img alt="" decoding="async">
          <div class="lb-loading mono" data-lb-loading aria-hidden="true">Loading full resolution...</div>
          <button type="button" class="lb-nav lb-next" data-lb-next aria-label="Next image"><span class="chev chev-right" aria-hidden="true"></span></button>
        </div>
        <div class="lb-caption">
          <div class="lb-caption-main">
            <span class="lb-note" data-lb-note hidden></span>
            <span class="lb-name mono" id="lb-name" data-lb-name></span>
            <span class="lb-meta mono" id="lb-meta">
              <span class="lb-dims" data-lb-dims>-- x --</span>
              <span class="pill lb-aspect" data-lb-aspect hidden></span>
              <span class="lb-index" data-lb-index hidden></span>
            </span>
          </div>
          <div class="lb-actions">
            <button type="button" class="hw-btn hw-btn-sm" data-lb-copy>Copy Filename</button>
            <button type="button" class="hw-btn hw-btn-sm hw-btn-primary" data-lb-attach hidden>Attach to Studio</button>
            <button type="button" class="hw-btn hw-btn-sm" data-lb-close>Close <kbd class="kbd">Esc</kbd></button>
          </div>
        </div>
      </div>`;
    document.body.appendChild(el);
    lb.el = el;

    el.addEventListener("click", (e) => {
      // Backdrop click closes: the dimmed overlay itself or the empty stage around the image.
      if (e.target === el || e.target.hasAttribute("data-lb-stage") || e.target.classList.contains("lb-panel")) close();
    });
    q("[data-lb-close]").addEventListener("click", () => close());
    q("[data-lb-prev]").addEventListener("click", () => step(-1));
    q("[data-lb-next]").addEventListener("click", () => step(1));
    q("[data-lb-copy]").addEventListener("click", async () => {
      const it = lb.items[lb.index];
      if (!it) return;
      const ok = copyText ? await copyText(it.name) : false;
      if (showToast) showToast(ok ? `Copied ${it.name}` : "Copy failed", !ok);
    });
    q("[data-lb-attach]").addEventListener("click", async () => {
      const it = lb.items[lb.index];
      const act = it && resolveActions ? resolveActions(it) : null;
      if (!act || !act.attach || act.attach.attached) return;
      const btn = q("[data-lb-attach]");
      btn.disabled = true;
      btn.textContent = "Attaching...";
      const ok = await act.attach.run();
      if (lb.items[lb.index] === it) paintActions();
      if (ok === false) btn.disabled = false;
    });
    return el;
  }
  function q(sel) { return lb.el.querySelector(sel); }

  function paintActions() {
    const it = lb.items[lb.index];
    const btn = q("[data-lb-attach]");
    const act = it && resolveActions ? resolveActions(it) : null;
    const attach = act && act.attach;
    btn.hidden = !attach;
    if (!attach) return;
    btn.disabled = Boolean(attach.attached);
    btn.textContent = attach.attached ? "Attached to Studio" : (attach.label || "Attach to Studio");
    btn.title = attach.title || "Attach to the open Studio draft. Saves the draft only, nothing is posted.";
  }

  function show() {
    const it = lb.items[lb.index];
    if (!it) return;
    const token = ++lb.token;
    const img = q("[data-lb-img]");
    const multi = lb.items.length > 1;
    lb.el.classList.add("is-loading");
    lb.el.classList.remove("is-broken");
    // v41: a caption (e.g. from Cavalier's HUD Director) reads above the filename.
    q("[data-lb-note]").hidden = !it.caption;
    q("[data-lb-note]").textContent = it.caption || "";
    q("[data-lb-name]").textContent = it.name;
    q("[data-lb-name]").title = it.name;
    q("[data-lb-dims]").textContent = "-- x --";
    q("[data-lb-aspect]").hidden = true;
    q("[data-lb-index]").hidden = !multi;
    q("[data-lb-index]").textContent = `${lb.index + 1} / ${lb.items.length}`;
    q("[data-lb-prev]").hidden = !multi;
    q("[data-lb-next]").hidden = !multi;
    paintActions();

    const done = () => {
      if (token !== lb.token) return;   // a newer image was requested while this one loaded
      const w = img.naturalWidth;
      const h = img.naturalHeight;
      lb.el.classList.remove("is-loading");
      lb.el.classList.toggle("is-broken", !w);
      q("[data-lb-dims]").textContent = w ? `${w} x ${h} px` : "Image unavailable";
      const label = aspectLabel(w, h);
      const pill = q("[data-lb-aspect]");
      pill.hidden = !label;
      pill.textContent = label;
      pill.className = `pill lb-aspect ${label === "16:9" ? "pill-sage" : "pill-amber"}`;
      pill.title = label === "16:9" ? "16:9: matches the X single-image rule" : `${label}: X posts expect a single 16:9 image`;
    };
    img.onload = done;
    img.onerror = done;
    img.alt = it.alt;
    img.src = it.src;
    if (img.complete && img.naturalWidth) done();
  }

  function step(delta) {
    if (lb.items.length < 2) return;
    lb.index = (lb.index + delta + lb.items.length) % lb.items.length;
    show();
  }

  function open(items, index = 0) {
    if (!items || !items.length) return;
    build();
    lb.items = items;
    lb.index = Math.min(Math.max(0, index), items.length - 1);
    if (!isOpen()) lb.returnFocus = document.activeElement;
    lb.el.hidden = false;
    document.documentElement.classList.add("lb-open");
    requestAnimationFrame(() => lb.el.classList.add("is-open"));
    show();
    q("[data-lb-close]").focus({ preventScroll: true });
  }

  function close() {
    if (!isOpen()) return;
    lb.token++;
    lb.el.classList.remove("is-open", "is-loading", "is-broken");
    lb.el.hidden = true;
    document.documentElement.classList.remove("lb-open");
    const img = q("[data-lb-img]");
    img.removeAttribute("src");
    const back = lb.returnFocus;
    lb.returnFocus = null;
    if (back && document.contains(back) && typeof back.focus === "function") back.focus({ preventScroll: true });
    if (typeof onClose === "function") { try { onClose(); } catch (_) {} }
  }

  function isOpen() { return Boolean(lb.el && !lb.el.hidden); }

  function openFromImg(img) {
    if (!isUsable(img)) return false;
    const { items, index } = collectionFor(img);
    open(items, index);
    return true;
  }

  /* ---------- keyboard: owns every key while open ---------- */
  function onKey(e) {
    if (!isOpen()) {
      // Focused thumbnails open with Enter / Space like a button.
      if ((e.key === "Enter" || e.key === " ") && e.target && e.target.matches && e.target.matches(THUMB_SELECTOR)) {
        e.preventDefault();
        e.stopPropagation();
        openFromImg(e.target);
      }
      return;
    }
    e.stopPropagation();   // never let global shortcuts, palette or bay keys fire underneath
    if (e.key === "Escape") { e.preventDefault(); close(); return; }
    if (e.key === "ArrowLeft" && lb.items.length > 1) { e.preventDefault(); step(-1); return; }
    if (e.key === "ArrowRight" && lb.items.length > 1) { e.preventDefault(); step(1); return; }
    if (e.key === "Tab") {
      const f = Array.from(lb.el.querySelectorAll("button")).filter((b) => !b.hidden && !b.disabled);
      if (!f.length) { e.preventDefault(); return; }
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && (i <= 0)) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (i === -1 || i === f.length - 1)) { e.preventDefault(); f[0].focus(); }
    }
  }

  /* ---------- thumbnails: focusable + labelled as they render ---------- */
  function decorate(root) {
    const list = root.matches && root.matches(THUMB_SELECTOR) ? [root] : (root.querySelectorAll ? root.querySelectorAll(THUMB_SELECTOR) : []);
    list.forEach((img) => {
      if (img.closest("#media-lightbox") || img.hasAttribute("data-lb-ready")) return;
      img.setAttribute("data-lb-ready", "");
      img.setAttribute("tabindex", "0");
      img.setAttribute("role", "button");
      const name = img.getAttribute("data-lightbox-name") || img.getAttribute("data-gal-img") || fileNameFromUrl(img.getAttribute("src") || "");
      img.setAttribute("aria-label", `Open ${name} in the media viewer`);
      img.classList.add("lb-zoomable");
    });
  }

  function bind() {
    if (lb.bound) return;
    lb.bound = true;
    // Capture phase: a thumbnail inside a selectable card opens the viewer without also
    // selecting the card, and global key handlers never see keys while the viewer is open.
    document.addEventListener("click", (e) => {
      const img = e.target && e.target.closest ? e.target.closest(THUMB_SELECTOR) : null;
      if (!img || img.closest("#media-lightbox")) return;
      if (openFromImg(img)) { e.preventDefault(); e.stopPropagation(); }
    }, true);
    window.addEventListener("keydown", onKey, true);
    decorate(document.body);
    if (typeof MutationObserver === "function") {
      new MutationObserver((muts) => {
        muts.forEach((m) => m.addedNodes.forEach((n) => { if (n.nodeType === 1) decorate(n); }));
      }).observe(document.body, { childList: true, subtree: true });
    }
  }

  return { open, close, isOpen, bind, openFromImg };
}
