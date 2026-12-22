// Lightweight PWA shell service worker: never caches /api/ or sensitive student data.

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.pathname.startsWith("/api/")) {
    return; // Always go directly to network for API & PDF downloads
  }
  event.respondWith(fetch(event.request));
});
