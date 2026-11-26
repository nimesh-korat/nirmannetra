/* Service worker: the field app opens and works with no network.
 * App shell = cache-first. /api/works/ & /api/my-results/ = network-first with cache fallback.
 * Photo uploads are NOT cached here — they live in IndexedDB and are retried by app.js.
 */
const CACHE = "nirmaannetra-v5";
const SHELL = [
  "/field/",
  "/static/vendor/bootstrap.min.css",
  "/static/vendor/bi/bootstrap-icons.min.css",
  "/static/vendor/bi/fonts/bootstrap-icons.woff2",
  "/static/field/field.css",
  "/static/field/i18n.js",
  "/static/field/app.js",
  "/static/field/icon.svg",
  "/manifest.webmanifest",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => Promise.all(SHELL.map((u) => c.add(u).catch(() => null)))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  const networkFirst = url.pathname === "/field/" || url.pathname.startsWith("/api/works") || url.pathname.startsWith("/api/my-results") || url.pathname.startsWith("/api/history");
  if (networkFirst) {
    e.respondWith(fetch(e.request).then((r) => {
      if (r.ok && !r.redirected) { const cp = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, cp)); }
      return r;
    }).catch(() => caches.match(e.request)));
    return;
  }
  // photos & thumbnails: cache-first so the history can be viewed in the village without network
  if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/media/")) {
    e.respondWith(caches.match(e.request).then((m) => m || fetch(e.request).then((r) => {
      const cp = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, cp)); return r;
    })));
  }
});
