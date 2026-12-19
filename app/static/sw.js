// Service worker de home-guardian : rend l'appli installable (écran d'accueil Android / iPhone)
// et affiche une page d'attente hors connexion. Les données (/api) ne sont JAMAIS mises en cache :
// elles sont personnelles et doivent toujours être fraîches. L'interface est servie réseau d'abord.
const CACHE = "hg-shell-v2";
const SHELL = ["./", "static/style.css", "static/js/app.js", "static/icons/icon-192.png", "static/favicon.svg"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin || url.pathname.includes("/api/")) return;   // réseau seul
  e.respondWith(
    fetch(req, { cache: "no-cache" }).then(res => {   // jamais le cache HTTP sans revalidation
      if (res.ok && (req.mode === "navigate" || url.pathname.includes("/static/"))) {
        const copy = res.clone();
        caches.open(CACHE).then(c => c.put(req.mode === "navigate" ? "./" : req, copy)).catch(() => {});
      }
      return res;
    }).catch(() => caches.match(req.mode === "navigate" ? "./" : req).then(r => r || new Response(
      "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><body style='font:16px system-ui;background:#0f141a;color:#ccc;display:grid;place-items:center;height:100vh;margin:0'>home-guardian est injoignable pour l'instant.",
      { headers: { "Content-Type": "text/html; charset=utf-8" } })))
  );
});
