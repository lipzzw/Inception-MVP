const CACHE = "inception-shell-v2";
const SHELL = ["/", "/index.html", "/app.js", "/manifest.json"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)));
});

self.addEventListener("fetch", (e) => {
  if (e.request.url.includes("/api/")) return; // nunca cachear dados financeiros
  e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request)));
});
