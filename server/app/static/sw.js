/* Service worker do Painel (checklist 1.6). Escopo /app/ (definido pelo caminho do arquivo).
   Estratégia decidida com o usuário:
     - SHELL (HTML/CSS/JS/manifest/ícones): cache-first → instalável e abre offline.
     - API (/admin/login, /devices, /devices/{id}/config): NUNCA cacheada.
       POST/PUT saem cedo por método; os GET de API não estão sob /app/, então
       não são interceptados e vão direto à rede.
   Bump de CACHE troca o shell num deploy (o activate limpa as versões antigas). */

const CACHE = "robot-pwa-v1";
const SHELL = [
  "/app/",
  "/app/index.html",
  "/app/styles.css",
  "/app/app.js",
  "/app/manifest.webmanifest",
  "/app/icons/icon-192.png",
  "/app/icons/icon-512.png",
  "/app/icons/icon-512-maskable.png",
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
  if (req.method !== "GET") return; // login (POST) e save (PUT) vão à rede intocados
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return; // terceiros: rede
  if (!url.pathname.startsWith("/app/")) return;    // GET de API (/devices, ...): rede, nunca cache
  // Shell sob /app/: cache-first, com fallback à rede (e cache do que vier novo).
  event.respondWith(
    caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res && res.ok && res.type === "basic") {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy));
      }
      return res;
    }))
  );
});
