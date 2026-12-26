const CACHE_NAME = "cavalier-mfd-v109";
const ASSETS = ["/", "/css/tokens.css", "/styles.css", "/css/mission-control.css", "/app.js", "/js/apps-deck.js", "/js/debrief.js", "/js/gallery-preview.js", "/js/diff-compare.js", "/js/sparklines.js", "/js/chat-markdown.js", "/js/approval-rail.js", "/js/command-palette.js", "/js/timeline.js", "/js/thread-rail.js", "/js/deck-overview.js", "/js/fleet-view.js", "/js/social-triage.js", "/js/media-lightbox.js", "/js/chat-view.js", "/js/memory-view.js", "/js/holo-deck.js", "/js/hud-director.js", "/js/hud-kinetics.js", "/js/mobile-glass.js", "/js/persona-store.js", "/js/metrics-panel.js", "/js/chat-capabilities.js", "/js/automations-view.js", "/js/cli-agents-panel.js", "/js/evidence-picker.js", "/js/artifact-viewer.js", "/js/ops-attention.js", "/js/queue-audit-modal.js", "/js/social-hub.js", "/js/oss-worker-panel.js", "/js/schedule-cards.js", "/manifest.json", "/icon.svg", "/cavalier-hero.jpg"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(ASSETS).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

/* Only plain same-origin static assets are ever written to the cache. */
function cacheable(request, response) {
  if (!response || response.status !== 200 || response.type !== "basic") return false;
  if (request.headers.has("Authorization")) return false;
  const cc = (response.headers.get("Cache-Control") || "").toLowerCase();
  if (cc.includes("no-store") || cc.includes("private")) return false;
  if (response.headers.has("Set-Cookie")) return false;
  return true;
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  // SECURITY: never touch API calls, the live socket, other origins or non-GET requests.
  if (event.request.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (url.pathname === "/ws" || url.pathname.startsWith("/ws/")) return;
  // Network-first: always try fresh HTML/CSS/JS, refresh the v66 cache, fall back offline.
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (cacheable(event.request, response)) {
          const copy = response.clone();
          event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy)).catch(() => {}));
        }
        return response;
      })
      .catch(() => caches.match(event.request).then((hit) => hit || (event.request.mode === "navigate" ? caches.match("/") : undefined)))
  );
});

// Alert taps focus the open Cavalier window (or open one). Alerts carry no draft text.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
      for (const client of list) {
        if (new URL(client.url).origin === self.location.origin && "focus" in client) return client.focus();
      }
      return self.clients.openWindow ? self.clients.openWindow("/") : undefined;
    })
  );
});
