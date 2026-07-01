/*
 * Service Worker для Среды
 *
 * Стратегии:
 *   - Навигации (HTML) и API/Socket.IO → network-first, чтобы код обновлялся сразу,
 *     а Flask отдавал свежие шаблоны и не было залипания старых интерфейсов.
 *   - Статика (/static/*.css|js|svg|png|jpg|webp|woff2|json) → stale-while-revalidate.
 *     Пользователь видит мгновенно из кеша, а в фоне подтягивается обновление.
 *   - Иконки в /static/icons/ → cache-first (они редко меняются).
 *
 * Версионирование:
 *   - SW_VERSION — bump при любом изменении этого файла.
 *   - На activate чистим ВСЕ старые `sreda-*` кеши, чтобы не накапливалось.
 *
 * Update flow:
 *   - skipWaiting() в install — новый SW становится активным сразу после загрузки.
 *   - clients.claim() в activate — контроль над уже открытыми вкладками.
 *   - postMessage({type:'SKIP_WAITING'}) — ручной триггер из страницы при показе тоста «доступно обновление».
 */

const SW_VERSION = 'v7-2026-05-29-chatfix2';
const STATIC_CACHE = `sreda-static-${SW_VERSION}`;
const RUNTIME_CACHE = `sreda-runtime-${SW_VERSION}`;
const ICONS_CACHE = `sreda-icons-${SW_VERSION}`;

const PRECACHE_URLS = [
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

const NETWORK_TIMEOUT_MS = 4000;

// ---------- helpers ----------

const isHTMLRequest = (req) =>
  req.mode === 'navigate' ||
  (req.method === 'GET' && (req.headers.get('accept') || '').includes('text/html'));

const isAPIRequest = (url) =>
  url.pathname.startsWith('/api/') ||
  url.pathname.startsWith('/socket.io/') ||
  url.pathname.startsWith('/events') ||
  url.pathname.startsWith('/stream');

const isIconRequest = (url) => url.pathname.startsWith('/static/icons/');

const isStaticAsset = (url) => {
  if (!url.pathname.startsWith('/static/')) return false;
  return /\.(?:css|js|mjs|svg|png|jpg|jpeg|webp|gif|ico|woff|woff2|ttf|otf|json)$/.test(url.pathname);
};

const sameOrigin = (url) => url.origin === self.location.origin;

function timeoutPromise(ms) {
  return new Promise((_, reject) => setTimeout(() => reject(new Error('sw-network-timeout')), ms));
}

// network-first: с таймаутом, при фейле — отдаём кеш
async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    const fresh = await Promise.race([fetch(request), timeoutPromise(NETWORK_TIMEOUT_MS)]);
    if (fresh && fresh.ok && request.method === 'GET') {
      cache.put(request, fresh.clone()).catch(() => {});
    }
    return fresh;
  } catch (_) {
    const cached = await cache.match(request, { ignoreSearch: false });
    if (cached) return cached;
    // оффлайн-фоллбек для навигаций
    if (isHTMLRequest(request)) {
      const fallback = await cache.match('/');
      if (fallback) return fallback;
    }
    return new Response(
      JSON.stringify({ error: 'offline', detail: 'Среда сейчас недоступна (нет сети)' }),
      { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
    );
  }
}

// stale-while-revalidate: возвращаем кеш мгновенно, обновляем в фоне
async function staleWhileRevalidate(request, cacheName) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  const networkPromise = fetch(request)
    .then((response) => {
      if (response && response.ok) cache.put(request, response.clone()).catch(() => {});
      return response;
    })
    .catch(() => null);
  return cached || (await networkPromise) || new Response('', { status: 504 });
}

// cache-first: только если совсем редкоменяющийся ресурс
async function cacheFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  if (cached) return cached;
  const fresh = await fetch(request);
  if (fresh && fresh.ok) cache.put(request, fresh.clone()).catch(() => {});
  return fresh;
}

// ---------- install ----------

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(STATIC_CACHE);
      // preload без падения всей установки, если какой-то файл 404
      await Promise.all(
        PRECACHE_URLS.map((url) =>
          fetch(url, { cache: 'reload' })
            .then((res) => (res && res.ok ? cache.put(url, res) : null))
            .catch(() => null)
        )
      );
      await self.skipWaiting();
    })()
  );
});

// ---------- activate ----------

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      const currentCaches = new Set([STATIC_CACHE, RUNTIME_CACHE, ICONS_CACHE]);
      await Promise.all(
        keys
          .filter((k) => k.startsWith('sreda-') && !currentCaches.has(k))
          .map((k) => caches.delete(k))
      );
      // включаем navigationPreload, если доступно — ускоряет network-first навигаций
      if (self.registration.navigationPreload) {
        try { await self.registration.navigationPreload.enable(); } catch (_) {}
      }
      await self.clients.claim();
      // оповестим страницы — могут показать тост «обновлено»
      const clientsList = await self.clients.matchAll({ type: 'window' });
      for (const client of clientsList) {
        client.postMessage({ type: 'SW_ACTIVATED', version: SW_VERSION });
      }
    })()
  );
});

// ---------- fetch ----------

self.addEventListener('fetch', (event) => {
  const { request } = event;

  if (request.method !== 'GET') return;
  const url = new URL(request.url);

  if (!sameOrigin(url)) return;
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return;

  // API и Socket.IO — только сеть, без кеша
  if (isAPIRequest(url)) {
    event.respondWith(
      fetch(request).catch(
        () =>
          new Response(
            JSON.stringify({ error: 'offline' }),
            { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
          )
      )
    );
    return;
  }

  // Навигации (HTML) — network-first, с поддержкой navigationPreload
  if (isHTMLRequest(request)) {
    event.respondWith(
      (async () => {
        try {
          const preload = event.preloadResponse ? await event.preloadResponse : null;
          if (preload) {
            const cache = await caches.open(RUNTIME_CACHE);
            cache.put(request, preload.clone()).catch(() => {});
            return preload;
          }
        } catch (_) {}
        return networkFirst(request, RUNTIME_CACHE);
      })()
    );
    return;
  }

  if (isIconRequest(url)) {
    event.respondWith(cacheFirst(request, ICONS_CACHE));
    return;
  }

  if (isStaticAsset(url)) {
    event.respondWith(staleWhileRevalidate(request, STATIC_CACHE));
    return;
  }

  // всё остальное — обычный fetch
});

// ---------- messages ----------

self.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  } else if (data.type === 'PING') {
    event.source && event.source.postMessage({ type: 'PONG', version: SW_VERSION });
  } else if (data.type === 'CLEAR_CACHES') {
    event.waitUntil(
      (async () => {
        const keys = await caches.keys();
        await Promise.all(keys.filter((k) => k.startsWith('sreda-')).map((k) => caches.delete(k)));
        const clientsList = await self.clients.matchAll({ type: 'window' });
        for (const client of clientsList) client.postMessage({ type: 'CACHES_CLEARED' });
      })()
    );
  }
});
