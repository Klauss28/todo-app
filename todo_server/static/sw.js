// Service worker: lets the app shell (page, script, styles, icons) open without a connection.
// Network first, so a running server always delivers the newest version; the cache is only a fallback.
// API calls (/api/...) are never cached: tasks always come from the server.
const CACHE = "todo-shell-v2";
const SHELL = [
  "/",
  "/static/app.js",
  "/static/app.css",
  "/static/manifest.webmanifest",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const key = url.pathname;  // "/?code=..." (back from sign-in) still maps to "/"
  if (!SHELL.includes(key)) return; // API, /oauth/*, /mcp, /docs, /health: straight to the network
  if (key === "/" && url.search) {   // never store a page URL that carries a sign-in code
    event.respondWith(fetch(req).catch(() => caches.match("/").then((hit) => hit || Response.error())));
    return;
  }

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(key, copy));
        }
        return res;
      })
      .catch(() => caches.match(key).then((hit) => hit || Response.error()))
  );
});
