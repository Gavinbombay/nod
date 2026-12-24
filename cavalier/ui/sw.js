const CACHE_NAME = "cavalier-workbench-v2";
const SHELL_ASSETS = [
  "/",
  "/index.html",
  "/manifest.json",
  "/icon.svg",
  "/css/tokens.css",
  "/css/workbench.css",
  "/js/app.js",
  "/js/api.js",
  "/js/store.js",
  "/js/util.js",
  "/js/engage-desk.js",
  "/js/social-surfaces.js",
  "/js/metrics-view.js",
  "/js/studio-view.js",
  "/js/preflight-panel.js",
  "/js/diff-compare.js",
  "/js/media-gallery.js",
  "/js/agent-view.js",
  "/js/ops-view.js",
  "/js/approvals-drawer.js",
  "/js/command-palette.js",
  "/js/shortcuts.js"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.ok && res.type === "basic") {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, clone)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req).then((hit) => hit || (req.mode === "navigate" ? caches.match("/") : Response.error())))
  );
});
