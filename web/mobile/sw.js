/* KeepAWin · 拾成 — 手机端 Service Worker
 * 只缓存应用壳与语言包；/api/ 及任何非 GET 请求一律不经手、不缓存。 */

const CACHE = 'keepawin-shell-v6'
const PREFIX = 'keepawin-shell-'
const CORE = ['/', '/mobile.js', '/mobile.css', '/manifest.webmanifest', '/icon.svg']
const LANG = ['/copy.json']
const SHELL = CORE.concat(LANG)
const TIMEOUT = 3500
const req = (u) => new Request(u, { cache: 'reload', credentials: 'same-origin' })

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(CORE.map(req)).then(() => Promise.allSettled(LANG.map((u) => c.add(req(u))))))
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      // 只清理本应用的旧壳缓存，同源其他应用的缓存不动
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith(PREFIX) && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  )
})

/** 网络优先；超时或离线时退回缓存。只把同源、200 的壳文件写入缓存。 */
async function networkFirst(key) {
  const cache = await caches.open(CACHE)
  const net = fetch(key, { cache: 'no-cache', credentials: 'same-origin' }).then((res) => {
    if (res.ok && res.type === 'basic' && !res.redirected) cache.put(key, res.clone())
    return res
  })
  try {
    return await Promise.race([net, new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), TIMEOUT))])
  } catch {
    const hit = await cache.match(key)
    if (hit) return hit
    return net
  }
}

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api/') || url.pathname === '/api') return
  if (req.mode === 'navigate') {
    event.respondWith(networkFirst('/'))
    return
  }
  const path = url.pathname === '/index.html' ? '/' : url.pathname
  if (SHELL.includes(path) && !url.search) event.respondWith(networkFirst(path))
})
