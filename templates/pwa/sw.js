/* Minimal service worker: caches the static shell so the app opens fast on phones.
   Pages and attendance requests always go to the network (attendance must be live). */
const CACHE = "att-static-v1";
self.addEventListener("install", function (e) { self.skipWaiting(); });
self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});
self.addEventListener("fetch", function (e) {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  const isStatic = url.pathname.startsWith("/static/") || url.hostname === "cdn.jsdelivr.net";
  if (!isStatic) return;
  e.respondWith(caches.open(CACHE).then(function (cache) {
    return cache.match(req).then(function (hit) {
      const net = fetch(req).then(function (res) { if (res.ok) cache.put(req, res.clone()); return res; });
      return hit || net;
    });
  }));
});
