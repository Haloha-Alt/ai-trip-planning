/* v3.0 / D2 离线 PWA —— 只缓存"应用壳 + 最近一次行程"，不缓存任何密钥。
 *
 * 三条纪律：
 *  1. 页面壳 cache-first：断网也能把界面打开；
 *  2. /api/* network-only：离线时明确回 503 + offline 标记，绝不拿旧数据冒充新结果；
 *  3. 最近一次行程由页面用 SAVE_PLAN 消息存进来，离线时 GET_LAST_PLAN 取回，
 *     前端必须显式标"离线 · 上次结果"，不许静默当成实时规划。
 */
const CACHE = 'trip-planner-v4.18-subscribe';  // bump：v4.18 放票时刻数据化 + 日历订阅链接
const SHELL = [
  '/', '/v3/', '/v3/index.html',
  '/guide.html', '/agent-chat.html', '/features.html', '/manifest.webmanifest',
  '/icon-192.png', '/icon-512.png'
];
const LAST_KEY = '/__last_plan__';

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE)
      .then((c) => Promise.all(SHELL.map((u) => c.add(u).catch(() => null))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('message', (e) => {
  const data = e.data || {};
  if (data.type === 'SAVE_PLAN' && data.plan) {
    e.waitUntil(
      caches.open(CACHE).then((c) => c.put(
        new Request(LAST_KEY),
        new Response(JSON.stringify(data.plan), {
          headers: { 'Content-Type': 'application/json' }
        })
      ))
    );
  }
  if (data.type === 'GET_LAST_PLAN') {
    e.waitUntil(
      caches.open(CACHE)
        .then((c) => c.match(new Request(LAST_KEY)))
        .then((r) => (r ? r.json() : null))
        .then((plan) => {
          if (e.source && e.source.postMessage) {
            e.source.postMessage({ type: 'LAST_PLAN', plan: plan });
          }
        })
    );
  }
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  let url;
  try { url = new URL(req.url); } catch (_) { return; }
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/api/')) {
    e.respondWith(
      fetch(req).catch(() => new Response(
        JSON.stringify({ ok: false, offline: true,
                         error: '离线中：无法生成新行程，页面显示的是上次结果' }),
        { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
      ))
    );
    return;
  }

  // 3D 沙盘：**network-first**。它的 js / 数据迭代很快，cache-first 会让浏览器
  // 一直跑旧脚本（旧脚本 + 新数据 = 各种莫名报错），必须优先拿网络上的新版本。
  if (url.pathname.startsWith('/campus3d/')) {
    e.respondWith(
      fetch(req).then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => null);
        }
        return res;
      }).catch(() => caches.match(req).then((hit) => hit || caches.match('/index.html')))
    );
    return;
  }

  e.respondWith(
    caches.match(req).then((hit) => {
      if (hit) return hit;
      return fetch(req).then((res) => {
        // 只顺手缓存同源的静态壳，别把接口响应塞进来
        if (res && res.ok && (SHELL.includes(url.pathname)
                              || /\.(png|css|js|webmanifest)$/.test(url.pathname))) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return res;
      }).catch(() => caches.match('/index.html'));
    })
  );
});
