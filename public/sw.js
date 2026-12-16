// PWA service worker v2 — cache-min: network-first, hanya shell fallback.
const SHELL = ["/login"];
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open("hat-v2").then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== "hat-v2").map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET" || !e.request.url.startsWith(self.location.origin)) return;
  // API jangan pernah jatuh ke shell HTML — pemanggil butuh JSON, bukan halaman login.
  if (new URL(e.request.url).pathname.startsWith("/api/")) return;
  e.respondWith(
    fetch(e.request).catch(() =>
      caches.match(e.request).then((r) => r ?? caches.match("/login")),
    ),
  );
});
