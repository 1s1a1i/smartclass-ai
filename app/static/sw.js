// Caches the application shell only. Pages, API responses and student data are never cached.
const CACHE = "smartclass-shell-v1";
const SHELL = ["/static/css/app.css", "/static/js/app.js", "/static/icons/icon.svg", "/static/manifest.json"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))));
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin) return;
  if (!url.pathname.startsWith("/static/")) return; // dynamic pages always go to the network
  event.respondWith(caches.match(event.request).then((hit) => hit || fetch(event.request)));
});
