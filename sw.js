const V = "bs1-v3";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png", "icon-512.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(V).then(c => Promise.allSettled(SHELL.map(u => c.add(u)))));
  self.skipWaiting();
});

self.addEventListener("activate", e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== V).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;

  const store = res => {
    const copy = res.clone();
    caches.open(V).then(c => c.put(req, copy));
    return res;
  };

  if (url.pathname.endsWith(".json")) {
    // data: always try the network first, fall back to the last copy when offline
    e.respondWith(fetch(req).then(store).catch(() => caches.match(req)));
  } else {
    // app files: show the cached copy at once and refresh it in the background
    e.respondWith(
      caches.match(req).then(hit => {
        const net = fetch(req).then(store).catch(() => hit);
        return hit || net;
      })
    );
  }
});
