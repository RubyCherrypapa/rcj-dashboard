/* RCJ 루체파파 주문현황판 — 오프라인 껍데기 캐시 (v2)
   · 화면 파일은 네트워크 우선(업데이트가 바로 반영), 실패 시 캐시로 엽니다.
   · data.enc.json 은 암호문이라 캐시해도 안전합니다. */
const CACHE = 'rcj-dashboard-v3';
const SHELL = [
  './',
  './index.html',
  './assets/style.css',
  './assets/app.js',
  './assets/logo.jpg',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== location.origin) return; // 중계 서버 호출은 건드리지 않습니다.
  if (event.request.method !== 'GET') return;

  event.respondWith(
    fetch(event.request)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(event.request, copy));
        }
        return res;
      })
      .catch(() => caches.match(event.request).then((hit) => hit || caches.match('./index.html')))
  );
});
