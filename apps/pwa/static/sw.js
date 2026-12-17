/* PuspaBot service worker: cache shell rute utama + aset,
 * supaya Mode Demo dan riwayat audit tetap bisa dibuka offline.
 * Data API tidak pernah di-cache (selalu jaringan).
 */
const CACHE = "puspabot-v5";
const SHELL = [
  "/chat",
  "/tasks",
  "/memory",
  "/modules",
  "/settings",
  "/manifest.json",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/icon-maskable-512.png",
  "/static/apple-touch-icon.png",
  "/static/puspa-logo.png",
];
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then(async (cache) => {
        await Promise.allSettled(SHELL.map((path) => cache.add(path)));
        // Precache aset JS/CSS ter-hash Vite: nama file berubah tiap
        // build, jadi temukan dari HTML shell saat install. Tanpa
        // ini kunjungan pertama lalu offline bisa kosong (shell
        // HTML ada, bundle tidak).
        try {
          const html = await (await fetch("/chat")).text();
          const assets = [
            ...new Set(
              [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map(
                (match) => match[1],
              ),
            ),
          ];
          await Promise.allSettled(assets.map((path) => cache.add(path)));
        } catch {
          // Offline saat install: shell statis tetap ter-cache.
        }
      })
      .then(() => self.skipWaiting()),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))),
      )
      .then(() => self.clients.claim()),
  );
});
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/demo/")) return;
  // Aset berversi Vite + statis: cache-first.
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.open(CACHE).then((cache) =>
        cache.match(event.request).then(
          (hit) =>
            hit ||
            fetch(event.request).then((response) => {
              if (response.ok) cache.put(event.request, response.clone());
              return response;
            }),
        ),
      ),
    );
    return;
  }
  // Navigasi halaman: jaringan dulu, jatuh ke shell cache saat offline.
  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE).then((cache) => cache.put(event.request, copy));
          }
          return response;
        })
        .catch(() =>
          caches
            .match(event.request)
            .then((hit) => hit || caches.match("/chat")),
        ),
    );
  }
});
self.addEventListener("push", (event) => {
  const data = event.data ? event.data.text() : "Ada kabar baru dari Puspa.";
  event.waitUntil(self.registration.showNotification("PuspaBot", { body: data }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.openWindow("/chat"));
});
