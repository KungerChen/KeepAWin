/* KeepAWin · 拾成 — 手机端独立 PWA（无构建、无依赖、无内联脚本）
 *
 * 安全约定：
 * - 记录原文只存在内存与 IndexedDB 的 AES-GCM 密文中（CryptoKey 不可导出）。
 * - 不写 localStorage 明文记录、不打印日志、不缓存 API 响应。
 * - token 只在内存；PIN 只存 PBKDF2 摘要。
 */

// ───────── 常量与状态 ─────────

const LANG = document.documentElement.lang || 'zh-CN'
const TZ = (() => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'
  } catch {
    return 'Asia/Shanghai'
  }
})()
const TABS = ['note', 'recent', 'weekly', 'open', 'me']
const TAB_ICON = { note: 'pen', recent: 'list', weekly: 'calendar', open: 'alert', me: 'user' }
const TAB_KEY = { note: 'mpTabNote', recent: 'mpTabRecent', weekly: 'mpTabWeekly', open: 'mpTabOpen', me: 'mpTabMe' }
const HOLD = new Set(['conflict', 'deleted', 'request_mismatch'])
const CODE_KEY = {
  conflict: 'mpCodeConflict',
  deleted: 'mpCodeDeleted',
  request_mismatch: 'mpCodeRequestMismatch',
  invalid_request: 'mpCodeInvalidRequest',
}
const BATCH = 20
const AUTOLOCK_MS = 60_000
const PIN_ITER = 210_000
const DB_NAME = 'keepawin-phone'
const PREF_VOICE = 'kaw.voice'
const FLAG_REPAIR = 'kaw.repair'
const PREF_MOTION = 'keepawin:reduced-motion'

// 动效默认开启；只有用户主动选择（值为 '1'）才减少，读不到存储也保持开启
function motionReduced() {
  try {
    return localStorage.getItem(PREF_MOTION) === '1'
  } catch {
    return false
  }
}
function applyMotionPref() {
  document.documentElement.classList.toggle('motion-reduced', motionReduced())
}
applyMotionPref()
// 本页当前生效的偏好：存储写入失败时以 html.motion-reduced 为准，直到刷新
const motionOff = () => document.documentElement.classList.contains('motion-reduced')

const S = {
  auth: 'unknown', // unknown | ok | unpaired
  connecting: true,
  net: navigator.onLine,
  session: null,
  sessionDay: '',
  identity: null, // {device_id,name,write,demo}，非机密，存 IndexedDB
  storageOk: true,
  persisted: false,
  hasPin: false,
  locked: false,
  pairOpen: false,
  pairLater: false,
  tab: 'note',
  queue: [],
  leaving: [],
  fresh: '',
  toldLocal: false, // 本轮排队已提示过一次
  syncing: false,
  syncErr: '',
  fails: 0,
  nextTry: 0,
  day: 'today',
  customDay: '',
  recent: { list: null, loading: false, err: null, at: 0, q: '', day: '', seq: 0 },
  weekly: { list: null, loading: false, err: null, at: 0, open: null, detail: null, dLoading: false, dErr: null },
  diffs: { list: null, loading: false, err: null, at: 0 },
  year: yearFresh(),
  voice: 'unknown', // unknown | available | unavailable | denied
  installEvt: null,
  hiddenAt: 0,
  lastDay: '',
  ics: { day: 'SA', time: '20:00' },
}
const UI = {}

// ───────── 文案 ─────────

let COPY = {}
function t(key, vars) {
  const s = COPY[key]
  if (typeof s !== 'string') return vars ? `${key} ${Object.values(vars).join(' ')}` : key
  return vars ? s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m)) : s
}
function tOr(key, fallback) {
  return typeof COPY[key] === 'string' ? COPY[key] : fallback
}
async function loadCopy() {
  try {
    const r = await fetch('/copy.json', { credentials: 'same-origin' })
    if (r.ok) COPY = await r.json()
  } catch {
    /* 离线且无缓存：退回键名 */
  }
}

// ───────── DOM 工具 ─────────

const SVGNS = 'http://www.w3.org/2000/svg'
const ICONS = {
  pen: ['M12 20h9', 'M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z'],
  list: ['M9 6h12', 'M9 12h12', 'M9 18h12', 'M4 6h.01', 'M4 12h.01', 'M4 18h.01'],
  calendar: ['M6 4h12a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z', 'M16 2.5v3', 'M8 2.5v3', 'M4 10h16'],
  alert: ['M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z', 'M12 8v4.5', 'M12 16h.01'],
  user: ['M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z', 'M4 21a8 8 0 0 1 16 0'],
  mic: ['M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Z', 'M19 11a7 7 0 0 1-14 0', 'M12 18v3'],
  check: ['M20 6 9 17l-5-5'],
  cloudOff: ['M3 3l18 18', 'M8 7.2A6 6 0 0 1 17.7 10a4 4 0 0 1 2.8 6.4', 'M5.6 9.6A4.5 4.5 0 0 0 7 18.5h10'],
  refresh: ['M20 12a8 8 0 1 1-2.34-5.66', 'M20 4v5h-5'],
  copy: ['M9 9h11v11H9Z', 'M5 15H4V4h11v1'],
  x: ['M18 6 6 18', 'M6 6l12 12'],
  lock: ['M6 11h12v10H6Z', 'M8.5 11V7.5a3.5 3.5 0 0 1 7 0V11'],
  download: ['M12 4v11', 'M7 10.5l5 5 5-5', 'M5 20h14'],
  bookmark: ['M18 21l-6-4.5L6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2Z'],
  search: ['M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14Z', 'M20 20l-4-4'],
  back: ['M15 18l-6-6 6-6'],
  chevron: ['M9 6l6 6-6 6'],
  spin: ['M21 12a9 9 0 1 1-6.2-8.56'],
  phone: ['M8 2.5h8a2 2 0 0 1 2 2v15a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-15a2 2 0 0 1 2-2Z', 'M11 18h2'],
  link: ['M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1', 'M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1'],
  arrow: ['M5 12h14', 'M13 6l6 6-6 6'],
  stop: ['M7 7h10v10H7Z'],
  play: ['M8 5v14l11-7Z'],
  pause: ['M9 5v14', 'M15 5v14'],
}

function icon(name, size = 20, extra = '') {
  const s = document.createElementNS(SVGNS, 'svg')
  s.setAttribute('viewBox', '0 0 24 24')
  s.setAttribute('width', String(size))
  s.setAttribute('height', String(size))
  s.setAttribute('aria-hidden', 'true')
  s.setAttribute('focusable', 'false')
  s.setAttribute('class', 'ic' + (name === 'spin' ? ' spin' : '') + (extra ? ' ' + extra : ''))
  for (const d of ICONS[name] || []) {
    const p = document.createElementNS(SVGNS, 'path')
    p.setAttribute('d', d)
    s.append(p)
  }
  return s
}

function sealMark(size) {
  const s = document.createElementNS(SVGNS, 'svg')
  s.setAttribute('viewBox', '0 0 64 64')
  s.setAttribute('width', String(size))
  s.setAttribute('height', String(size))
  s.setAttribute('aria-hidden', 'true')
  s.setAttribute('focusable', 'false')
  s.setAttribute('class', 'seal')
  const r = document.createElementNS(SVGNS, 'rect')
  for (const [k, v] of [['x', 2], ['y', 2], ['width', 60], ['height', 60], ['rx', 9]]) r.setAttribute(k, String(v))
  s.append(r)
  for (const d of [
    'M31 54C30 44 33 34 31 24S30 12 34 9',
    'M31 44c6-4 12-4 16-9-6-1-12 2-16 9z',
    'M31.5 33c-6-3-10-3-14-8 6-1 11 2 14 8z',
    'M31 22c4-4 9-5 11-10-5 0-9 3-11 10z',
  ]) {
    const p = document.createElementNS(SVGNS, 'path')
    p.setAttribute('d', d)
    s.append(p)
  }
  return s
}

/** 与桌面 Botanical 'sprig' 同形的墨绿小枝。 */
const SPRIG = [
  ['M62 166C59 132 65 102 59 72S53 30 64 8', ''],
  ['M60 128C71 119 87 119 97 110C86 105 70 110 60 128Z', 'leaf'],
  ['M60 128Q78 117 97 110', 'thin'],
  ['M61 100C49 93 34 93 25 84C36 79 53 84 61 100Z', 'leaf'],
  ['M61 100Q42 88 25 84', 'thin'],
  ['M59 74C68 63 83 61 89 50C78 48 64 56 59 74Z', 'leaf'],
  ['M59 74Q74 60 89 50', 'thin'],
  ['M56 48C46 42 38 34 34 23C45 25 54 34 56 48Z', 'leaf'],
  ['M64 8C60 12 60 18 63 21C67 17 67 12 64 8Z', 'leaf'],
]
function sprig() {
  const s = document.createElementNS(SVGNS, 'svg')
  s.setAttribute('viewBox', '0 0 120 172')
  s.setAttribute('aria-hidden', 'true')
  s.setAttribute('focusable', 'false')
  s.setAttribute('class', 'nh-sprig')
  SPRIG.forEach(([d, c], i) => {
    const p = document.createElementNS(SVGNS, 'path')
    p.setAttribute('d', d)
    p.setAttribute('pathLength', '1')
    if (c) p.setAttribute('class', c)
    p.style.setProperty('--i', String(i))
    s.append(p)
  })
  return s
}

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag)
  if (attrs) {
    for (const k in attrs) {
      const v = attrs[k]
      if (v == null || v === false) continue
      if (k === 'class') el.className = v
      else if (k === 'text') el.textContent = v
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v)
      else if (k === 'value' || k === 'checked' || k === 'disabled' || k === 'hidden') el[k] = v
      else el.setAttribute(k, v === true ? '' : String(v))
    }
  }
  append(el, kids)
  return el
}
function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false || k === '') continue
    el.append(k instanceof Node ? k : String(k))
  }
}
function fill(el, ...kids) {
  el.replaceChildren()
  append(el, kids)
  return el
}
function btn(label, onclick, cls = 'btn btn-sm', ic) {
  return h('button', { type: 'button', class: cls, onclick }, ic && icon(ic, 16), h('span', { text: label }))
}
function notice(kind, msg, ...extra) {
  return h('div', { class: 'notice' + (kind ? ' notice-' + kind : '') }, h('p', { class: 'grow', text: msg }), extra)
}
function errText(e) {
  if (e && e.code === 'network') return t('mpErrNetwork')
  if (e && e.detail) return e.detail
  return t('mpErrGeneric', { code: (e && e.code) || '' })
}
function errNotice(e, retry) {
  return notice('err', errText(e), btn(t('mpRetry'), retry))
}
function skeleton() {
  return h('div', { class: 'pulse-lines', role: 'status' }, h('span', { class: 'sr-only', text: t('mpLoading') }), h('span'), h('span'), h('span'))
}
/** 同一时刻只有一条提示：同文只续时，异文原地替换。落在顶栏日期处，不压队列、按钮与底栏。 */
let toastTimer = 0
function toast(msg, kind = '') {
  const host = UI.toasts
  let el = host.firstElementChild
  if (!el) host.append((el = h('div')))
  el.className = 'toast' + (kind ? ' toast-' + kind : '')
  if (el.textContent !== msg) fill(el, h('span', { text: msg }))
  placeToast()
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    el.classList.add('out')
    toastTimer = setTimeout(() => el.remove(), 320)
  }, 3200)
}
function placeToast() {
  if (!UI.toasts || !UI.toasts.firstChild) return
  const a = UI.top.firstElementChild.getBoundingClientRect()
  const p = UI.pill.getBoundingClientRect()
  Object.assign(UI.toasts.style, { left: a.left + 'px', top: a.top + 'px', minHeight: a.height + 'px', width: Math.max(0, p.left - a.left - 8) + 'px' })
}
const cap = (s) => String(s).charAt(0).toUpperCase() + String(s).slice(1)
const arr = (v) => (Array.isArray(v) ? v : [])

// ───────── 日期 ─────────

const pad = (n) => String(n).padStart(2, '0')
function localDay(d = new Date()) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}
function addDays(iso, n) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10)
}
function today() {
  return S.session && S.session.today && S.sessionDay === localDay() ? S.session.today : localDay()
}
function fmtDay(iso, opts) {
  const [y, m, d] = String(iso || '').split('-').map(Number)
  if (!y || !m || !d) return String(iso || '')
  try {
    return new Intl.DateTimeFormat(LANG, { ...opts, timeZone: 'UTC' }).format(new Date(Date.UTC(y, m - 1, d)))
  } catch {
    return iso
  }
}
function dayLabel(iso) {
  if (!iso) return ''
  const td = today()
  if (iso === td) return t('mpToday')
  if (iso === addDays(td, -1)) return t('mpYesterday')
  return fmtDay(iso, { month: 'long', day: 'numeric', weekday: 'short' })
}
function fmtStamp(v) {
  if (!v) return ''
  if (/^\d{4}-\d{2}-\d{2}$/.test(v)) return fmtDay(v, { month: 'numeric', day: 'numeric' })
  const d = new Date(v)
  if (isNaN(d)) return String(v)
  try {
    return new Intl.DateTimeFormat(LANG, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(d)
  } catch {
    return String(v)
  }
}
const short = (iso) => fmtDay(iso, { month: 'numeric', day: 'numeric' })
const range = (a, b) => t('mpRange', { start: short(a), end: short(b) })

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 15) | 64
  b[8] = (b[8] & 63) | 128
  const x = [...b].map((v) => v.toString(16).padStart(2, '0')).join('')
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`
}

// ───────── 本机存储：IndexedDB + AES-GCM ─────────

let dbp = null
function db() {
  if (!dbp) {
    dbp = new Promise((res, rej) => {
      if (!window.indexedDB) return rej(new Error('idb'))
      const q = indexedDB.open(DB_NAME, 1)
      q.onupgradeneeded = () => {
        const d = q.result
        if (!d.objectStoreNames.contains('meta')) d.createObjectStore('meta')
        if (!d.objectStoreNames.contains('queue')) d.createObjectStore('queue', { keyPath: 'rid' })
      }
      q.onsuccess = () => {
        const d = q.result
        d.onversionchange = () => d.close()
        res(d)
      }
      q.onerror = () => rej(q.error)
    })
    dbp.catch(() => {
      dbp = null
    })
  }
  return dbp
}

/** 事务提交（complete）后才 resolve；写事务要求 strict 持久化。体内不得 await。 */
async function run(store, mode, body) {
  const d = await db()
  return new Promise((res, rej) => {
    let out
    let tr
    try {
      tr = d.transaction(store, mode, mode === 'readwrite' ? { durability: 'strict' } : undefined)
    } catch (e) {
      return rej(e)
    }
    tr.oncomplete = () => res(out)
    tr.onerror = () => rej(tr.error)
    tr.onabort = () => rej(tr.error || new Error('abort'))
    try {
      body(tr, (v) => {
        out = v
      })
    } catch (e) {
      try {
        tr.abort()
      } catch {
        /* 已结束 */
      }
      rej(e)
    }
  })
}
const metaGet = (k) =>
  run('meta', 'readonly', (tr, set) => {
    const q = tr.objectStore('meta').get(k)
    q.onsuccess = () => set(q.result)
  })
const metaPut = (k, v) => run('meta', 'readwrite', (tr) => tr.objectStore('meta').put(v, k))
const metaDel = (k) => run('meta', 'readwrite', (tr) => tr.objectStore('meta').delete(k))

const enc = new TextEncoder()
const dec = new TextDecoder()
let KEY = null

async function getKey() {
  if (KEY) return KEY
  if (!window.crypto || !crypto.subtle) throw new Error('crypto')
  let k = await metaGet('key')
  if (!k) {
    const fresh = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
    k = await run('meta', 'readwrite', (tr, set) => {
      const st = tr.objectStore('meta')
      const q = st.get('key')
      q.onsuccess = () => {
        if (q.result) set(q.result)
        else {
          st.put(fresh, 'key')
          set(fresh)
        }
      }
    })
  }
  KEY = k
  return k
}
async function seal(obj, aad) {
  const key = await getKey()
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: enc.encode(aad) }, key, enc.encode(JSON.stringify(obj)))
  return { iv, ct }
}
async function unseal(rec, aad) {
  const key = await getKey()
  const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: rec.iv, additionalData: enc.encode(aad) }, key, rec.ct)
  return JSON.parse(dec.decode(pt))
}

async function pack(it) {
  const { iv, ct } = await seal({ text: it.text, day: it.day, timezone: it.timezone, current: it.current || null }, 'q:' + it.rid)
  return { rid: it.rid, owner: it.owner, created: it.created, state: it.state, code: it.code || '', iv, ct }
}
/** 先全部加密，再在一个持久事务里写入/删除。 */
async function writeQueue(put = [], del = []) {
  const recs = await Promise.all(put.map(pack))
  await run('queue', 'readwrite', (tr) => {
    const st = tr.objectStore('queue')
    for (const r of recs) st.put(r)
    for (const id of del) st.delete(id)
  })
}
async function loadQueue() {
  try {
    const recs = await run('queue', 'readonly', (tr, set) => {
      const q = tr.objectStore('queue').getAll()
      q.onsuccess = () => set(q.result || [])
    })
    const out = []
    for (const r of recs) {
      const it = { rid: r.rid, owner: r.owner, created: r.created, state: r.state, code: r.code, text: '', day: '', timezone: TZ, current: null, broken: false }
      try {
        Object.assign(it, await unseal(r, 'q:' + r.rid))
      } catch {
        it.broken = true
      }
      out.push(it)
    }
    S.queue = out.sort((a, b) => a.created - b.created)
  } catch {
    S.storageOk = false
  }
}
function newItem(text, day, extra) {
  return { rid: uuid(), owner: S.identity.device_id, created: Date.now(), state: 'pending', code: '', text, day, timezone: TZ, current: null, broken: false, ...extra }
}
const isMine = (it) => !!S.identity && it.owner === S.identity.device_id
function itemKind(it) {
  if (it.broken) return 'broken'
  if (!isMine(it)) return 'foreign'
  return it.state
}
const eligible = () => S.queue.filter((it) => itemKind(it) === 'pending')
const attention = () => S.queue.filter((it) => itemKind(it) !== 'pending').length

// 草稿（同样加密）
let draftTimer = 0
let draftGen = 0
function scheduleDraft() {
  clearTimeout(draftTimer)
  draftTimer = setTimeout(flushDraft, 600)
}
let restoring = false // 恢复草稿期间不落盘：空框的 flush 会把还没读出来的草稿删掉
let dayPicks = 0 // 用户亲手改归属日的次数，恢复草稿时用来判断是否被抢先
async function flushDraft() {
  clearTimeout(draftTimer)
  if (S.locked || !S.storageOk || !UI.ta || restoring) return
  rollDay()
  const gen = ++draftGen
  const text = UI.ta.value
  try {
    if (text.trim()) {
      // day 是归属的绝对日期，恢复时据此回填今天/昨天/自选；旧版草稿只有 text
      const rec = await seal({ text, day: chosenDay() }, 'draft')
      if (gen === draftGen) await metaPut('draft', rec)
    } else await metaDel('draft')
  } catch {
    /* 草稿失败不打扰；正式保存另有提示 */
  }
}
async function clearDraft() {
  clearTimeout(draftTimer)
  draftGen++
  try {
    await metaDel('draft')
  } catch {
    /* 忽略 */
  }
}
async function restoreDraft() {
  if (UI.ta.value) return
  const picks = dayPicks
  let resave = false
  restoring = true
  try {
    const rec = await metaGet('draft')
    if (!rec) return
    const { text, day } = await unseal(rec, 'draft')
    if (text && !UI.ta.value) {
      rollDay() // 框还空着：只对齐“今天”，不做跨午夜钉住
      UI.ta.value = text
      // 等待期间用户已自己选了日期：以用户为准并重存草稿；旧版草稿没有 day：保持当前选择
      if (picks !== dayPicks) resave = true
      else if (day) setDayIso(day)
      autoGrow()
      updateSaveBtn()
      toast(t('mpDraftRestored'))
    }
  } catch {
    /* 忽略 */
  } finally {
    restoring = false
  }
  if (resave) flushDraft()
}

async function askPersist() {
  try {
    if (navigator.storage && navigator.storage.persisted) {
      S.persisted = await navigator.storage.persisted()
      if (!S.persisted && navigator.storage.persist) S.persisted = await navigator.storage.persist()
    }
  } catch {
    /* 忽略 */
  }
}

// ───────── PIN ─────────

async function pinHash(pin, salt, iter) {
  const base = await crypto.subtle.importKey('raw', enc.encode(pin), 'PBKDF2', false, ['deriveBits'])
  return new Uint8Array(await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations: iter }, base, 256))
}
function sameBytes(a, b) {
  if (!a || !b || a.length !== b.length) return false
  let d = 0
  for (let i = 0; i < a.length; i++) d |= a[i] ^ b[i]
  return d === 0
}
/** → 'ok' | 'wrong' | 秒数（锁定等待） */
async function verifyPin(pin) {
  const rec = await metaGet('pin')
  if (!rec) return 'ok'
  const f = (await metaGet('pinFail')) || { count: 0, until: 0 }
  if (Date.now() < f.until) return Math.ceil((f.until - Date.now()) / 1000)
  const ok = sameBytes(await pinHash(pin, rec.salt, rec.iter), rec.hash)
  if (ok) {
    if (f.count) await metaDel('pinFail')
    return 'ok'
  }
  const count = f.count + 1
  const until = count >= 5 ? Date.now() + Math.min(900_000, 30_000 * 2 ** (count - 5)) : 0
  await metaPut('pinFail', { count, until })
  return until ? Math.ceil((until - Date.now()) / 1000) : 'wrong'
}
async function setPin(pin) {
  const salt = crypto.getRandomValues(new Uint8Array(16))
  const hash = await pinHash(pin, salt, PIN_ITER)
  await metaPut('pin', { salt, hash, iter: PIN_ITER })
  await metaDel('pinFail')
}

// ───────── 接口 ─────────

class ApiErr extends Error {
  constructor(code, status = 0, detail = '', body = null) {
    super(code)
    this.code = code
    this.status = status
    this.detail = detail
    this.body = body
  }
}
let TOKEN = ''
let refreshing = null

function setNet(on) {
  if (S.net === on) return
  S.net = on
  renderTop()
}
async function post(name, body) {
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json' }
  if (TOKEN) headers['X-KeepAWin'] = TOKEN
  let r
  try {
    r = await fetch('/api/' + name, {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      cache: 'no-store',
      credentials: 'same-origin',
      referrerPolicy: 'no-referrer',
    })
  } catch {
    setNet(false)
    throw new ApiErr('network')
  }
  setNet(true)
  let data = null
  try {
    const txt = await r.text()
    data = txt ? JSON.parse(txt) : null
  } catch {
    data = null
  }
  return { r, data }
}
function failOf(r, data) {
  const code = (data && typeof data.code === 'string' && data.code) || 'http_' + r.status
  const detail = (data && typeof data.detail === 'string' && data.detail) || ''
  return new ApiErr(code, r.status, detail, data)
}
/** retry=false：401 刷新会话后不重放（sync 用，防止身份变化后把旧身份条目发给新账户）。 */
async function call(name, body = {}, retry = true) {
  let { r, data } = await post(name, body)
  if (r.status === 401) {
    await refreshSession()
    if (!retry) throw new ApiErr('reauth', 401)
    ;({ r, data } = await post(name, body))
    if (r.status === 401) {
      markUnpaired()
      throw failOf(r, data)
    }
  }
  if (!r.ok) throw failOf(r, data)
  return data
}
function refreshSession() {
  if (!refreshing) {
    refreshing = (async () => {
      const { r, data } = await post('session', {})
      if (r.status === 401 || r.status === 403) {
        markUnpaired()
        throw failOf(r, data)
      }
      if (!r.ok || !data || !data.token) throw failOf(r, data)
      await applySession(data)
      return data
    })().finally(() => {
      refreshing = null
    })
  }
  return refreshing
}
function markUnpaired() {
  TOKEN = ''
  S.auth = 'unpaired'
  S.session = null
  yearReset()
  renderAll()
}
async function applySession(s) {
  if (S.locked) return
  TOKEN = String(s.token)
  S.session = {
    device_id: String(s.device_id),
    write: s.write !== false,
    today: s.today,
    demo: !!s.demo,
    name: s.name || '',
    pending_count: Number(s.pending_count) || 0,
  }
  S.sessionDay = localDay()
  S.auth = 'ok'
  S.pairLater = false
  const id = { device_id: S.session.device_id, name: S.session.name, write: S.session.write, demo: S.session.demo }
  const prev = S.identity
  S.identity = id
  if (!prev || prev.device_id !== id.device_id || prev.write !== id.write || prev.name !== id.name || prev.demo !== id.demo) {
    try {
      await metaPut('identity', id)
    } catch {
      /* 身份只用于离线重开，失败不阻断 */
    }
  }
}
const canWrite = () => !S.locked && !!S.identity && S.identity.write !== false
const online = () => S.net && S.auth === 'ok'
function repairFlag() {
  try {
    return !!localStorage.getItem(FLAG_REPAIR)
  } catch {
    return false
  }
}

// ───────── 同步 ─────────

let syncP = null
let leaveTimer = 0
let reauthOnce = false
const payload = (it) => ({ request_id: it.rid, text: it.text, day: it.day, timezone: it.timezone || TZ })

function syncNow(manual = false) {
  if (S.locked) return Promise.resolve()
  if (!syncP) {
    const job = () => doSync(manual)
    const p = navigator.locks && navigator.locks.request ? navigator.locks.request('keepawin-sync', job) : job()
    syncP = Promise.resolve(p)
      .catch(() => {})
      .finally(() => {
        syncP = null
        S.syncing = false
        renderSyncBits()
      })
  }
  return syncP
}
async function doSync(manual) {
  if (S.auth !== 'ok') {
    if (repairFlag()) return
    try {
      await refreshSession()
    } catch (e) {
      if (manual) toast(errText(e), 'err')
      return
    }
  }
  if (S.locked || !S.session || !S.session.write) return
  await loadQueue()
  const todo = eligible()
  if (!todo.length) return renderSyncBits()
  S.syncing = true
  renderSyncBits()
  const gone = []
  try {
    for (let i = 0; i < todo.length; i += BATCH) {
      const batch = todo.slice(i, i + BATCH)
      const res = await call('sync', { items: batch.map(payload) }, false)
      const del = []
      const upd = []
      for (const r of arr(res && res.results)) {
        const it = batch.find((b) => b.rid === (r && r.request_id))
        if (!it) continue
        if (r.ok === true) del.push(it)
        else upd.push({ ...it, state: HOLD.has(r.code) ? 'held' : 'failed', code: String(r.code || ''), current: r.current || null })
      }
      // 回执确认 → 持久事务里清理；之后才更新界面
      await writeQueue(upd, del.map((x) => x.rid))
      const gs = new Set(del.map((x) => x.rid))
      S.queue = S.queue.filter((q) => !gs.has(q.rid)).map((q) => upd.find((u) => u.rid === q.rid) || q)
      gone.push(...del)
      if (S.locked) return
    }
    S.fails = 0
    S.nextTry = 0
    S.syncErr = ''
    reauthOnce = false
  } catch (e) {
    if (e && e.code === 'reauth' && !reauthOnce && S.auth === 'ok') {
      // 会话已刷新：下一轮按新身份重新挑选可上传条目
      reauthOnce = true
      setTimeout(() => syncNow(manual), 0)
      return
    }
    S.fails += 1
    S.nextTry = Date.now() + Math.min(300_000, 15_000 * 2 ** (S.fails - 1))
    S.syncErr = e && e.code === 'network' ? 'network' : String((e && e.code) || 'error')
    if (manual) toast(errText(e), 'err')
  }
  if (gone.length) {
    S.leaving = gone
    clearTimeout(leaveTimer)
    leaveTimer = setTimeout(() => {
      S.leaving = []
      renderQueue()
    }, 1600)
    toast(t('mpSyncedN', { n: gone.length }))
    S.recent.at = 0
    if (S.tab === 'recent') loadRecent()
  }
}
/** 本机存储不可用时的退路：直接上传一条，成功才算保存。 */
async function directSend(it) {
  if (!online()) return false
  try {
    const res = await call('sync', { items: [payload(it)] }, false)
    const r = arr(res && res.results)[0]
    return !!(r && r.ok === true && r.request_id === it.rid)
  } catch {
    return false
  }
}

// ───────── 外壳 ─────────

function buildShell() {
  const app = document.getElementById('app')
  app.className = 'app'

  UI.date = h('div', { class: 'top-date' })
  UI.demo = h('span', { class: 'chip chip-ochre demo', text: t('mpDemo'), hidden: true })
  UI.pill = h('button', { type: 'button', class: 'pill', onclick: onPill })
  UI.top = h('header', { class: 'top' }, h('div', { class: 'top-l' }, sealMark(26), UI.date, UI.demo), UI.pill)

  UI.views = {}
  UI.tabBtns = {}
  UI.badges = {}
  for (const k of TABS) {
    UI.views[k] = h('section', { class: 'view view-' + k, id: 'view-' + k, role: 'tabpanel', 'aria-labelledby': 'tab-' + k, hidden: k !== S.tab })
    UI.badges[k] = h('span', { class: 'badge', hidden: true })
    UI.tabBtns[k] = h(
      'button',
      { type: 'button', role: 'tab', id: 'tab-' + k, 'aria-controls': 'view-' + k, class: 'tab', onclick: () => switchTab(k) },
      h('span', { class: 'tab-ic' }, icon(TAB_ICON[k], 22), UI.badges[k]),
      h('span', { class: 'tab-label', text: t(TAB_KEY[k]) }),
    )
  }
  UI.main = h('main', { class: 'main', id: 'main' }, TABS.map((k) => UI.views[k]))
  UI.tabs = h('nav', { class: 'tabs', role: 'tablist', 'aria-label': t('mpNavLabel'), onkeydown: onTabKey }, TABS.map((k) => UI.tabBtns[k]))
  UI.shell = h('div', { class: 'shell' }, UI.top, UI.main, UI.tabs)

  UI.toasts = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' })
  UI.sheet = h('dialog', { class: 'sheet-dlg', 'aria-labelledby': 'sh-title' })
  UI.ask = h('dialog', { class: 'ask-dlg' })
  for (const d of [UI.sheet, UI.ask]) d.addEventListener('click', (e) => e.target === d && d.close())

  buildGate()
  buildLock()
  buildNote()
  buildRecent()
  fill(app, UI.shell, UI.gate, UI.lock, UI.toasts, UI.sheet, UI.ask)
}

function onTabKey(e) {
  const i = TABS.indexOf(S.tab)
  let n = -1
  if (e.key === 'ArrowRight') n = (i + 1) % TABS.length
  else if (e.key === 'ArrowLeft') n = (i - 1 + TABS.length) % TABS.length
  else if (e.key === 'Home') n = 0
  else if (e.key === 'End') n = TABS.length - 1
  if (n < 0) return
  e.preventDefault()
  switchTab(TABS[n])
  UI.tabBtns[TABS[n]].focus()
}
function switchTab(k) {
  if (S.tab === k) {
    if (k === 'weekly' && S.year.on) closeYears()
    else if (k === 'weekly' && S.weekly.open != null) closeReport()
    return
  }
  yearReset()
  S.tab = k
  for (const x of TABS) UI.views[x].hidden = x !== k
  renderTabs()
  renderView(k)
  loadTab(k)
  window.scrollTo(0, 0)
}
function onPill() {
  if (S.auth === 'unpaired') return openPair()
  switchTab('note')
  const q = document.getElementById('q-title')
  if (q) q.focus()
  else UI.ta.focus()
}

function renderAll() {
  if (!UI.shell) return
  renderTop()
  renderTabs()
  renderGate()
  renderLock()
  renderNote()
  renderView(S.tab)
}
function renderView(k) {
  if (k === 'note') renderNote()
  else if (k === 'recent') renderRecent()
  else if (k === 'weekly') renderWeekly()
  else if (k === 'open') renderDiffs()
  else if (k === 'me') renderMe()
}
function renderSyncBits() {
  renderTop()
  renderTabs()
  renderQueue()
}

function renderTop() {
  if (!UI.pill) return
  const td = today()
  fill(UI.date, h('span', { class: 'td-main', text: fmtDay(td, { month: 'long', day: 'numeric' }) }), h('span', { class: 'td-sub', text: fmtDay(td, { weekday: 'long' }) }))
  UI.demo.hidden = !(S.identity && S.identity.demo)
  const n = S.queue.length
  let cls
  let ic
  let label
  if (S.locked) {
    cls = 'off'
    ic = 'lock'
    label = t('mpStatusLocked')
  } else if (S.auth === 'unpaired') {
    cls = 'warn'
    ic = 'link'
    label = t('mpStatusUnpaired')
  } else if (!S.net || S.auth !== 'ok') {
    cls = 'off'
    ic = 'cloudOff'
    label = n ? t('mpStatusOfflineN', { n }) : t('mpStatusOffline')
  } else if (S.syncing) {
    cls = 'busy'
    ic = 'spin'
    label = t('mpStatusSyncing')
  } else if (n) {
    cls = 'local'
    ic = 'phone'
    label = t('mpStatusLocalN', { n })
  } else {
    cls = 'ok'
    ic = 'check'
    label = t('mpStatusSynced')
  }
  UI.pill.className = 'pill pill-' + cls
  fill(UI.pill, icon(ic, 15), h('span', { text: label }))
  placeToast()
}
function renderTabs() {
  if (!UI.tabBtns) return
  for (const k of TABS) {
    const b = UI.tabBtns[k]
    const on = k === S.tab
    b.setAttribute('aria-selected', String(on))
    b.tabIndex = on ? 0 : -1
    const n = k === 'note' ? attention() : k === 'open' ? openCount() : 0
    UI.badges[k].textContent = n ? (n > 99 ? '99+' : String(n)) : ''
    UI.badges[k].hidden = !n
  }
}
function openCount() {
  if (S.diffs.list) return S.diffs.list.filter((d) => d.state === 'pending').length
  return (S.session && S.session.pending_count) || 0
}
function setInert() {
  const gate = !UI.gate.hidden
  UI.shell.inert = gate || S.locked
  UI.gate.inert = S.locked
}

// ───────── 配对 ─────────

function buildGate() {
  UI.gateNote = h('div', { class: 'gate-note' })
  UI.code = h('input', {
    class: 'input input-code',
    id: 'pair-code',
    inputmode: 'numeric',
    autocomplete: 'one-time-code',
    maxlength: 10,
    pattern: '[0-9]{10}',
    required: true,
    oninput: (e) => {
      const v = e.target.value.replace(/\D/g, '').slice(0, 10)
      if (v !== e.target.value) e.target.value = v
    },
  })
  UI.pname = h('input', { class: 'input', id: 'pair-name', maxlength: 40, autocomplete: 'off', required: true })
  UI.pairErr = h('p', { class: 'form-err', role: 'alert' })
  UI.pairBtn = h('button', { type: 'submit', class: 'btn btn-primary btn-block' }, h('span', { text: t('mpPairSubmit') }))
  UI.pairLaterBtn = btn(t('mpPairLater'), () => {
    S.pairLater = true
    S.pairOpen = false
    renderAll()
  }, 'btn btn-ghost btn-block')
  UI.pairCancelBtn = btn(t('mpCancel'), () => {
    S.pairOpen = false
    renderAll()
  }, 'btn btn-ghost btn-block')
  UI.pairForm = h(
    'form',
    { class: 'stack', onsubmit: onPair, novalidate: true },
    h('label', { class: 'field', for: 'pair-code' }, h('span', { class: 'label', text: t('mpPairCode') })),
    UI.code,
    h('label', { class: 'field', for: 'pair-name' }, h('span', { class: 'label', text: t('mpPairName') })),
    UI.pname,
    UI.pairErr,
    UI.pairBtn,
  )
  UI.gate = h(
    'div',
    { class: 'gate', hidden: true, role: 'region', 'aria-labelledby': 'gate-title' },
    h('div', { class: 'gate-in' }, sealMark(52), h('h1', { class: 'gate-title', id: 'gate-title', text: t('mpPairTitle') }), h('p', { class: 'gate-hint', text: t('mpPairHint') }), UI.gateNote, UI.pairForm, UI.pairLaterBtn, UI.pairCancelBtn),
  )
}
function openPair() {
  S.pairOpen = true
  renderAll()
  UI.code.focus()
}
function renderGate() {
  if (!UI.gate) return
  const show = !S.locked && (S.pairOpen || (S.auth === 'unpaired' && !(S.pairLater && S.identity)) || (!S.identity && S.auth !== 'ok'))
  const was = !UI.gate.hidden
  UI.gate.hidden = !show
  setInert()
  if (!show) return
  const first = !S.identity && S.auth === 'unknown'
  const notes = []
  if (first && S.connecting) notes.push(h('p', { class: 'loading-line' }, icon('spin', 16), h('span', { text: t('mpConnecting') })))
  else if (!S.net) notes.push(notice('warn', t('mpPairNeedNetwork'), btn(t('mpRetry'), connect)))
  else if (S.identity && S.auth === 'unpaired') notes.push(notice('warn', t('mpPairRevoked')))
  const held = S.queue.length
  if (held && S.identity) notes.push(h('p', { class: 'gate-held', text: t('mpPairHeldInfo', { n: held }) }))
  fill(UI.gateNote, notes)
  UI.pairForm.hidden = first && S.connecting
  UI.pairLaterBtn.hidden = !(S.identity && !S.pairOpen && S.auth === 'unpaired')
  UI.pairCancelBtn.hidden = !(S.pairOpen && S.identity)
  if (!UI.pname.value && S.identity && S.identity.name) UI.pname.value = S.identity.name
  if (!was && !UI.pairForm.hidden) setTimeout(() => UI.code.focus(), 30)
}
async function onPair(e) {
  e.preventDefault()
  const code = UI.code.value.trim()
  const name = UI.pname.value.trim()
  UI.pairErr.textContent = ''
  if (!/^\d{10}$/.test(code)) {
    UI.pairErr.textContent = t('mpPairCodeInvalid')
    UI.code.setAttribute('aria-invalid', 'true')
    return UI.code.focus()
  }
  UI.code.removeAttribute('aria-invalid')
  if (!name) {
    UI.pairErr.textContent = t('mpPairNameRequired')
    return UI.pname.focus()
  }
  UI.pairBtn.disabled = true
  try {
    const { r, data } = await post('pair', { code, name })
    if (!r.ok || !data || !data.token) throw failOf(r, data)
    await applySession(data)
    try {
      localStorage.removeItem(FLAG_REPAIR)
    } catch {
      /* 忽略 */
    }
    UI.code.value = ''
    S.pairOpen = false
    toast(t('mpPaired'))
    renderAll()
    syncNow()
    loadTab(S.tab)
  } catch (err) {
    UI.pairErr.textContent = errText(err)
  } finally {
    UI.pairBtn.disabled = false
  }
}

// ───────── 锁屏 ─────────

function buildLock() {
  UI.pin = h('input', { class: 'input input-pin', id: 'lock-pin', type: 'password', inputmode: 'numeric', autocomplete: 'off', maxlength: 8, 'aria-label': t('mpPinLabel') })
  UI.lockErr = h('p', { class: 'form-err', role: 'alert' })
  UI.unlockBtn = h('button', { type: 'submit', class: 'btn btn-primary btn-block' }, icon('lock', 16), h('span', { text: t('mpUnlock') }))
  UI.lock = h(
    'div',
    { class: 'lock', hidden: true, role: 'region', 'aria-labelledby': 'lock-title' },
    h(
      'div',
      { class: 'gate-in' },
      sealMark(52),
      h('h1', { class: 'gate-title', id: 'lock-title', text: t('mpLockTitle') }),
      h('form', { class: 'stack', onsubmit: onUnlock }, UI.pin, UI.lockErr, UI.unlockBtn),
      btn(t('mpForgotPin'), resetDevice, 'btn btn-ghost btn-block'),
    ),
  )
}
function renderLock() {
  if (!UI.lock) return
  const was = !UI.lock.hidden
  UI.lock.hidden = !S.locked
  setInert()
  if (S.locked && !was) setTimeout(() => UI.pin.focus(), 30)
}
async function lock() {
  if (!S.hasPin || S.locked) return
  await flushDraft()
  S.locked = true
  stopVoice(true)
  TOKEN = ''
  S.auth = 'unknown'
  S.session = null
  UI.ta.value = ''
  autoGrow()
  S.queue = []
  S.leaving = []
  S.recent = { ...S.recent, list: null, at: 0, q: '', day: '', seq: S.recent.seq + 1, loading: false }
  UI.rq.value = ''
  UI.rday.value = ''
  S.weekly = { ...S.weekly, list: null, at: 0, open: null, detail: null }
  yearReset()
  S.diffs = { ...S.diffs, list: null, at: 0 }
  for (const d of [UI.sheet, UI.ask]) if (d.open) d.close()
  fill(UI.recentList)
  fill(UI.views.weekly)
  fill(UI.views.open)
  renderAll()
}
async function onUnlock(e) {
  e.preventDefault()
  const pin = UI.pin.value
  UI.lockErr.textContent = ''
  if (!/^\d{4,8}$/.test(pin)) {
    UI.lockErr.textContent = t('mpPinFormat')
    return
  }
  UI.unlockBtn.disabled = true
  let res
  try {
    res = await verifyPin(pin)
  } catch {
    res = 'wrong'
  }
  UI.unlockBtn.disabled = false
  if (res === 'ok') {
    UI.pin.value = ''
    S.locked = false
    renderLock()
    await enter()
    return
  }
  UI.pin.value = ''
  UI.lockErr.textContent = res === 'wrong' ? t('mpPinWrong') : t('mpPinWait', { s: res })
  UI.pin.focus()
}
async function resetDevice() {
  if (!(await ask(t('mpResetConfirm'), t('mpResetAction'), true))) return
  try {
    localStorage.setItem(FLAG_REPAIR, '1')
  } catch {
    /* 忽略 */
  }
  try {
    ;(await db()).close()
  } catch {
    /* 忽略 */
  }
  dbp = null
  KEY = null
  await new Promise((res) => {
    const q = indexedDB.deleteDatabase(DB_NAME)
    q.onsuccess = q.onerror = q.onblocked = () => res()
  })
  location.reload()
}

// ───────── 记一件 ─────────

function buildNote() {
  const v = UI.views.note
  UI.noteNotices = h('div', { class: 'notices' })
  UI.queue = h('section', { class: 'queue', hidden: true, 'aria-labelledby': 'q-title' })

  UI.dToday = h('button', { type: 'button', class: 'dchip', onclick: () => userDay('today') })
  UI.dYest = h('button', { type: 'button', class: 'dchip', onclick: () => userDay('yesterday') })
  UI.dPickText = h('span')
  UI.dateInput = h('input', {
    type: 'date',
    class: 'dchip-input',
    'aria-label': t('mpDayPick'),
    onchange: (e) => {
      const val = e.target.value
      if (val && val <= today()) {
        S.customDay = val
        userDay('pick')
      } else {
        e.target.value = ''
        userDay('today')
      }
    },
  })
  UI.dPick = h('label', { class: 'dchip dchip-pick' }, icon('calendar', 15), UI.dPickText, UI.dateInput)
  UI.dayRow = h('div', { class: 'day-row', role: 'group', 'aria-label': t('mpDayLabel') }, UI.dToday, UI.dYest, UI.dPick)

  UI.voiceBox = h('div', { class: 'voice', hidden: true })
  UI.ta = h('textarea', {
    class: 'ta',
    id: 'compose',
    rows: 3,
    'aria-labelledby': 'compose-title',
    'aria-keyshortcuts': 'Control+Enter Meta+Enter',
    placeholder: t('mpComposePlaceholder'),
    oninput: () => {
      autoGrow()
      scheduleDraft()
      updateSaveBtn()
    },
    onkeydown: (e) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault()
        saveNote()
      }
    },
  })
  UI.mic = h('button', { type: 'button', class: 'mic', hidden: true, 'aria-pressed': 'false', 'aria-label': t('mpVoiceStart'), onclick: toggleVoice }, icon('mic', 22))
  UI.saveLabel = h('span', { text: t('mpSave') })
  // 按下时不抢输入框焦点：否则 focusout 会在按下与抬起之间切换 body.typing（标签栏/吸底位置），把按钮从指针下挪走
  UI.save = h('button', { type: 'submit', class: 'save', onmousedown: (e) => e.preventDefault() }, icon('check', 20), UI.saveLabel)
  UI.saveFail = h('div', { class: 'save-fail', hidden: true, role: 'alert' })

  UI.composer = h(
    'form',
    { class: 'composer', onsubmit: (e) => (e.preventDefault(), saveNote()) },
    h('h2', { class: 'ask-q', id: 'compose-title', text: t('mpComposeQuestion') }),
    UI.dayRow,
    UI.voiceBox,
    h('div', { class: 'paper' }, UI.ta),
    UI.saveFail,
    h('div', { class: 'c-acts' }, UI.mic, UI.save),
  )
  // 空白时的页眉：手写日期注记 + 墨绿小枝（纯装饰，读屏跳过）
  UI.heroDay = h('span', { class: 'nh-day' })
  UI.heroSub = h('span', { class: 'nh-sub' })
  UI.heroWk = h('span', { class: 'nh-wk' })
  UI.hero = h('div', { class: 'note-hero', 'aria-hidden': 'true' }, h('div', { class: 'nh-date' }, UI.heroDay, UI.heroSub, UI.heroWk), sprig())
  fill(v, UI.noteNotices, UI.queue, h('div', { class: 'note-spacer' }, UI.hero), UI.composer)
}
function renderHero() {
  const td = today()
  UI.heroDay.textContent = String(Number(td.slice(8, 10)))
  UI.heroSub.textContent = fmtDay(td, { year: 'numeric', month: 'long' })
  UI.heroWk.textContent = fmtDay(td, { weekday: 'long' })
}

function chosenDay() {
  if (S.day === 'yesterday') return addDays(today(), -1)
  if (S.day === 'pick' && S.customDay) return S.customDay
  return today()
}
function pickDay(k) {
  S.day = k
  if (k !== 'pick') UI.dateInput.value = ''
  updateDayRow()
}
/** 用户亲手改归属日：即使没改字也立刻重存草稿，草稿里的日期才跟得上。 */
function userDay(k) {
  dayPicks++
  pickDay(k)
  flushDraft()
}
/** 按绝对日期回填归属日：今天 / 昨天 / 自选；非法或未来日期按今天。 */
function setDayIso(iso) {
  const td = today()
  S.customDay = ''
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso) || iso >= td) return pickDay('today')
  if (iso === addDays(td, -1)) return pickDay('yesterday')
  S.customDay = iso
  UI.dateInput.value = iso
  pickDay('pick')
}
/** 本地日期翻页：框里有字时把归属日钉在翻页前的绝对日期（今天→昨天…），空框则跟随新的一天。 */
function rollDay() {
  const td = localDay()
  if (td === S.lastDay) return
  const base = S.session && S.session.today && S.sessionDay === S.lastDay ? S.session.today : S.lastDay
  const was = S.day === 'yesterday' ? addDays(base, -1) : S.day === 'pick' && S.customDay ? S.customDay : base
  S.lastDay = td
  if (UI.ta.value.trim()) setDayIso(was)
  renderTop()
  updateDayRow()
}
function updateDayRow() {
  const td = today()
  UI.dateInput.max = td
  UI.dToday.textContent = t('mpDayToday')
  UI.dYest.textContent = t('mpDayYesterday')
  UI.dToday.setAttribute('aria-pressed', String(S.day === 'today'))
  UI.dYest.setAttribute('aria-pressed', String(S.day === 'yesterday'))
  UI.dPick.classList.toggle('on', S.day === 'pick')
  UI.dPickText.textContent = S.day === 'pick' && S.customDay ? short(S.customDay) : t('mpDayPick')
  renderHero()
}
function autoGrow() {
  const ta = UI.ta
  const vh = (window.visualViewport && window.visualViewport.height) || window.innerHeight
  ta.style.height = 'auto'
  ta.style.height = Math.min(ta.scrollHeight + 2, Math.round(vh * 0.42)) + 'px'
}
let saving = false
function updateSaveBtn() {
  UI.save.disabled = saving || !canWrite() || !UI.ta.value.trim()
  UI.save.classList.toggle('busy', saving)
  UI.saveLabel.textContent = saving ? t('mpSaving') : t('mpSave')
}

function renderNote() {
  if (!UI.noteNotices) return
  const ns = []
  if (!S.storageOk) ns.push(notice('err', t('mpStorageUnavailable')))
  if (S.identity && S.identity.write === false) ns.push(notice('warn', t('mpReadOnly')))
  if (S.auth === 'unpaired' && S.identity) ns.push(notice('warn', t('mpUnpairedBanner'), btn(t('mpPairAction'), openPair)))
  fill(UI.noteNotices, ns)
  UI.ta.disabled = !canWrite()
  updateDayRow()
  updateSaveBtn()
  renderVoiceTools()
  renderQueue()
}

function codeLabel(code) {
  return CODE_KEY[code] ? t(CODE_KEY[code]) : t('mpCodeOther', { code: code || '' })
}
function renderQueue() {
  if (!UI.queue) return
  const items = [...S.queue].reverse()
  const empty = !items.length && !S.leaving.length
  UI.hero.hidden = !empty
  if (empty) {
    S.toldLocal = false
    UI.queue.hidden = true
    fill(UI.queue)
    return
  }
  const had = UI.queue.contains(document.activeElement)
  UI.queue.hidden = false
  const elig = eligible().length
  const head = h(
    'div',
    { class: 'q-head' },
    h('h2', { class: 'q-title', id: 'q-title', tabindex: '-1' }, h('span', { text: t('mpQueueTitle') }), h('span', { class: 'count' + (S.fresh ? ' bump' : ''), text: String(items.length) })),
    elig > 0 &&
      h(
        'button',
        { type: 'button', class: 'btn btn-sm btn-ghost', disabled: S.syncing, onclick: () => syncNow(true) },
        icon(S.syncing ? 'spin' : 'refresh', 15),
        h('span', { text: t(S.syncing ? 'mpSyncing' : 'mpRetryNow') }),
      ),
  )
  const sub = []
  if (elig && S.syncErr) sub.push(h('p', { class: 'q-err', text: S.syncErr === 'network' ? t('mpSyncErrNetwork') : t('mpSyncErr', { code: S.syncErr }) }))
  else if (elig && S.auth !== 'ok') sub.push(h('p', { class: 'q-sub', text: t('mpQueueWaiting') }))
  // 风险说明只在队列区稳定展示一行，不随每次保存弹出
  if (elig && S.storageOk && !S.persisted) sub.push(h('p', { class: 'q-sub q-risk', text: t('mpStorageBestEffort') }))
  if (items.some((it) => itemKind(it) === 'foreign')) sub.push(h('p', { class: 'q-sub', text: t('mpForeignHint') }))
  fill(UI.queue, head, sub, h('ul', { class: 'q-list' }, S.leaving.map((it) => queueCard(it, true)), items.map((it) => queueCard(it, false))))
  if (had && !UI.queue.contains(document.activeElement)) document.getElementById('q-title').focus()
  if (S.fresh) {
    const f = S.fresh
    setTimeout(() => {
      if (S.fresh === f) S.fresh = ''
    }, 900)
  }
}
function queueCard(it, gone) {
  const kind = gone ? 'gone' : itemKind(it)
  const label = {
    gone: t('mpItemSynced'),
    pending: S.syncing ? t('mpItemSyncing') : t('mpItemLocal'),
    held: codeLabel(it.code),
    failed: codeLabel(it.code),
    foreign: t('mpItemForeign'),
    broken: t('mpItemUnreadable'),
  }[kind]
  const stIcon = { gone: 'check', pending: S.syncing ? 'spin' : 'phone', held: 'alert', failed: 'alert', foreign: 'link', broken: 'alert' }[kind]
  const a = (key, fn, cls = '') => h('button', { type: 'button', class: 'qa' + (cls ? ' qa-' + cls : ''), onclick: fn, text: t(key) })
  const copy = a('mpCopy', () => copyText(it.text))
  const acts = []
  if (kind === 'pending') acts.push(copy, a('mpDelete', () => discardItem(it, 'mpDeleteLocalConfirm'), 'danger'))
  else if (kind === 'held') acts.push(a('mpSaveAsNew', () => requeue(it, true), 'primary'), copy, a('mpDiscard', () => discardItem(it, 'mpDiscardConfirm'), 'danger'))
  else if (kind === 'failed') acts.push(a('mpRetry', () => requeue(it, false), 'primary'), copy, a('mpDiscard', () => discardItem(it, 'mpDiscardConfirm'), 'danger'))
  else if (kind === 'foreign') {
    if (online() && S.session.write) acts.push(a('mpAdopt', () => adopt(it), 'primary'))
    acts.push(copy, a('mpDiscard', () => discardItem(it, 'mpDiscardConfirm'), 'danger'))
  } else if (kind === 'broken') acts.push(a('mpDiscard', () => discardItem(it, 'mpDiscardConfirm'), 'danger'))

  let detail = null
  if (kind === 'held' && it.current) {
    detail = h('details', { class: 'q-current' }, h('summary', { text: t('mpServerVersion') }), h('p', { text: it.current.text || '' }))
  } else if (kind === 'held' && it.code === 'deleted') detail = h('p', { class: 'q-sub', text: t('mpServerDeleted') })

  return h(
    'li',
    { class: `q-card q-${kind}` + (S.fresh === it.rid ? ' fresh' : '') },
    h('div', { class: 'q-meta' }, h('span', { class: 'q-state' }, icon(stIcon, 14), h('span', { text: label })), h('span', { class: 'q-day', text: dayLabel(it.day) })),
    !it.broken && h('p', { class: 'q-text', text: it.text }),
    detail,
    acts.length > 0 && h('div', { class: 'q-acts' }, acts),
  )
}

async function saveNote() {
  const raw = UI.ta.value
  const text = raw.trim()
  if (!text || saving || !canWrite()) return
  saving = true
  updateSaveBtn()
  UI.saveFail.hidden = true
  rollDay()
  const it = newItem(text, chosenDay())
  let stored = false
  if (S.storageOk) {
    try {
      await writeQueue([it])
      stored = true
    } catch {
      stored = false
    }
  }
  if (!stored) {
    const sent = await directSend(it)
    saving = false
    if (sent) {
      afterSaved(raw)
      toast(t('mpSavedDirect'))
    } else {
      updateSaveBtn()
      showSaveFail()
    }
    return
  }
  // 事务已 durable 提交，才展示“仅在手机”
  S.queue = S.queue.filter((q) => q.rid !== it.rid).concat(it)
  S.fresh = it.rid
  saving = false
  // 清空输入框与新卡片入队在同一同步段内完成，看到框被清空时布局已是终态
  afterSaved(raw)
  renderSyncBits()
  // 本轮排队只提示一次；之后靠队列数量与卡片上的“仅在手机”印记
  if (!S.toldLocal) {
    S.toldLocal = true
    toast(t('mpSavedLocal'))
  }
  if (!S.persisted) askPersist()
  syncNow()
}
/** 只移走已保存的那段文字；保存期间又写下的内容留在框里并照常存草稿。 */
function afterSaved(raw) {
  const cur = UI.ta.value
  UI.ta.value = cur === raw ? '' : cur.startsWith(raw) ? cur.slice(raw.length).trimStart() : cur
  autoGrow()
  S.customDay = ''
  pickDay('today')
  updateSaveBtn()
  if (UI.ta.value.trim()) flushDraft()
  else clearDraft()
}
function showSaveFail() {
  fill(
    UI.saveFail,
    h('div', { class: 'notice notice-err' }, h('div', { class: 'grow' }, h('p', { class: 'sf-title', text: t('mpSaveFailed') }), h('p', { class: 'sf-risk', text: t('mpSaveFailRisk') }))),
    h('div', { class: 'btn-row' }, btn(t('mpCopyText'), () => copyText(UI.ta.value), 'btn btn-sm', 'copy'), btn(t('mpRetrySave'), saveNote, 'btn btn-sm btn-primary', 'refresh')),
  )
  UI.saveFail.hidden = false
}

/** 持久事务里用 next 替换 oldIt（同 rid 则覆盖），成功后才改内存。 */
async function replaceItem(oldIt, next) {
  const del = oldIt && (!next || next.rid !== oldIt.rid) ? [oldIt.rid] : []
  try {
    await writeQueue(next ? [next] : [], del)
  } catch {
    toast(t('mpStorageFailed'), 'err')
    return false
  }
  S.queue = S.queue.filter((q) => q.rid !== (oldIt && oldIt.rid) && q.rid !== (next && next.rid))
  if (next) S.queue.push(next)
  renderSyncBits()
  return true
}
async function requeue(it, asNew) {
  const next = asNew ? newItem(it.text, it.day) : { ...it, state: 'pending', code: '', current: null }
  if (await replaceItem(it, next)) syncNow(true)
}
async function adopt(it) {
  if (!(await ask(t('mpAdoptConfirm', { name: (S.identity && S.identity.name) || '' }), t('mpAdopt')))) return
  if (await replaceItem(it, newItem(it.text, it.day))) syncNow(true)
}
async function discardItem(it, confirmKey) {
  if (!(await ask(t(confirmKey), t('mpDiscard'), true))) return
  if (await replaceItem(it, null)) toast(t('mpDiscarded'))
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    toast(t('mpCopied'))
    return
  } catch {
    /* 退回 execCommand */
  }
  const host = (document.activeElement && document.activeElement.closest && document.activeElement.closest('dialog')) || document.body
  const ta = h('textarea', { class: 'sr-only', readonly: true })
  ta.value = text
  host.append(ta)
  ta.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  ta.remove()
  toast(ok ? t('mpCopied') : t('mpCopyFailed'), ok ? '' : 'err')
}

// ───────── 语音（仅本机识别） ─────────

const SR = window.SpeechRecognition || window.webkitSpeechRecognition
const V = { rec: null, on: false, final: '', interim: '' }

async function probeVoice() {
  S.voice = 'unavailable'
  if (!SR || typeof SR.available !== 'function' || !('processLocally' in SR.prototype)) return
  try {
    const st = await SR.available({ langs: [LANG], processLocally: true })
    if (st === 'available') S.voice = 'available'
  } catch {
    S.voice = 'unavailable'
  }
}
function voicePref() {
  try {
    return localStorage.getItem(PREF_VOICE) !== '0'
  } catch {
    return true
  }
}
function renderVoiceTools() {
  UI.mic.hidden = !(S.voice === 'available' && voicePref() && canWrite())
  UI.mic.setAttribute('aria-pressed', String(V.on))
  UI.mic.setAttribute('aria-label', t(V.on ? 'mpVoiceStop' : 'mpVoiceStart'))
  UI.mic.classList.toggle('on', V.on)
  renderVoiceBox()
}
function renderVoiceBox() {
  const show = V.on || !!V.final || !!V.interim
  UI.voiceBox.hidden = !show
  if (!show) return fill(UI.voiceBox)
  fill(
    UI.voiceBox,
    h('div', { class: 'vc-head' }, h('span', { class: 'vc-dot' + (V.on ? ' on' : '') }), h('span', { text: t(V.on ? 'mpVoiceListening' : 'mpVoicePreview') })),
    h('p', { class: 'vc-text' }, V.final, V.interim && h('span', { class: 'vc-interim', text: V.interim })),
    h(
      'div',
      { class: 'vc-acts' },
      V.on
        ? btn(t('mpVoiceStop'), () => stopVoice(false), 'btn btn-sm', 'stop')
        : [btn(t('mpVoiceDiscard'), discardVoice, 'btn btn-sm btn-ghost'), V.final && btn(t('mpVoiceInsert'), insertVoice, 'btn btn-sm btn-leaf', 'check')],
    ),
  )
}
function toggleVoice() {
  if (V.on) return stopVoice(false)
  if (S.voice !== 'available') return voiceFallback('unavailable')
  let r
  try {
    r = new SR()
    r.lang = LANG
    r.processLocally = true
    r.interimResults = true
    r.continuous = true
    r.maxAlternatives = 1
  } catch {
    return voiceFallback('unavailable')
  }
  // 严格：无法确认仅本机处理就不启动
  if (r.processLocally !== true) return voiceFallback('unavailable')
  V.final = ''
  V.interim = ''
  r.onresult = (e) => {
    let fin = ''
    let inter = ''
    for (let i = 0; i < e.results.length; i++) {
      const res = e.results[i]
      if (res.isFinal) fin += res[0].transcript
      else inter += res[0].transcript
    }
    V.final = fin
    V.interim = inter
    renderVoiceBox()
  }
  r.onerror = (e) => {
    const c = e.error
    if (c === 'not-allowed' || c === 'service-not-allowed') voiceFallback('denied')
    else if (c === 'language-not-supported' || c === 'network') voiceFallback('unavailable')
    else if (c === 'no-speech') toast(t('mpVoiceNoSpeech'))
  }
  r.onend = () => {
    V.rec = null
    V.on = false
    V.interim = ''
    renderVoiceTools()
  }
  try {
    r.start()
  } catch {
    return voiceFallback('unavailable')
  }
  V.rec = r
  V.on = true
  renderVoiceTools()
}
function stopVoice(discard) {
  if (V.rec) {
    try {
      discard ? V.rec.abort() : V.rec.stop()
    } catch {
      /* 已停止 */
    }
  }
  if (discard) {
    V.rec = null
    V.on = false
    V.final = ''
    V.interim = ''
    if (UI.mic) renderVoiceTools()
  }
}
function voiceFallback(kind) {
  stopVoice(true)
  S.voice = kind
  renderVoiceTools()
  toast(t(kind === 'denied' ? 'mpVoiceDenied' : 'mpVoiceUnavailable'), 'err')
  UI.ta.focus()
  if (S.tab === 'me') renderMe()
}
function discardVoice() {
  stopVoice(true)
  UI.ta.focus()
}
function insertVoice() {
  const add = V.final.trim()
  stopVoice(true)
  if (!add) return
  const cur = UI.ta.value
  UI.ta.value = cur && !/\s$/.test(cur) ? cur + '\n' + add : cur + add
  autoGrow()
  updateSaveBtn()
  scheduleDraft()
  UI.ta.focus()
  UI.ta.setSelectionRange(UI.ta.value.length, UI.ta.value.length)
}

// ───────── 读取类视图通用 ─────────

function blockedNotice(slot) {
  if (S.auth === 'unpaired') return notice('warn', t('mpNeedPair'), btn(t('mpPairAction'), openPair))
  if (!online()) return notice(slot.list ? '' : 'warn', slot.list ? t('mpShowingOffline') : t('mpNeedNetwork'), btn(t('mpRetry'), connect))
  return null
}
async function load(slot, fn, paint) {
  if (slot.loading || !online()) return paint()
  slot.loading = true
  slot.err = null
  paint()
  try {
    slot.list = arr(await fn())
    slot.at = Date.now()
  } catch (e) {
    slot.err = e
  } finally {
    slot.loading = false
    if (!S.locked) {
      paint()
      renderTabs()
    }
  }
}
function loadTab(k) {
  if (S.locked || !online()) return renderView(k)
  const stale = (slot) => Date.now() - slot.at > 60_000
  if (k === 'recent' && stale(S.recent)) loadRecent()
  else if (k === 'weekly' && stale(S.weekly)) loadReports()
  else if (k === 'open' && stale(S.diffs)) loadDiffs()
}

// ───────── 近况 ─────────

let searchTimer = 0
function buildRecent() {
  const v = UI.views.recent
  UI.rq = h('input', {
    type: 'search',
    class: 'input search-input',
    enterkeyhint: 'search',
    placeholder: t('mpSearchPlaceholder'),
    'aria-label': t('mpSearchLabel'),
    oninput: () => {
      clearTimeout(searchTimer)
      searchTimer = setTimeout(runSearch, 450)
    },
  })
  UI.rday = h('input', { type: 'date', class: 'input date-input', 'aria-label': t('mpFilterDay'), onchange: runSearch })
  UI.recentList = h('div', { class: 'recent-list', 'aria-live': 'polite', 'aria-busy': 'false' })
  fill(
    v,
    h('div', { class: 'v-head' }, h('h2', { class: 'v-title', text: t('mpRecentTitle') })),
    h('form', { class: 'search', role: 'search', onsubmit: (e) => (e.preventDefault(), runSearch()) }, h('span', { class: 'search-ic' }, icon('search', 18)), UI.rq, UI.rday),
    UI.recentList,
  )
}
function runSearch() {
  clearTimeout(searchTimer)
  const q = UI.rq.value.trim()
  const d = UI.rday.value
  if (q === S.recent.q && d === S.recent.day && S.recent.list) return
  S.recent.q = q
  S.recent.day = d
  loadRecent()
}
/** 搜索条件可能在加载中变化：只采用最后一次请求的结果。 */
async function loadRecent() {
  const s = S.recent
  if (!online()) return renderRecent()
  const seq = ++s.seq
  s.loading = true
  s.err = null
  renderRecent()
  let list = null
  let err = null
  try {
    list = arr(await call('entries', { day: s.day || undefined, q: s.q || undefined }))
  } catch (e) {
    err = e
  }
  if (seq !== s.seq || S.locked) return
  if (list) {
    s.list = list
    s.at = Date.now()
  }
  s.err = err
  s.loading = false
  renderRecent()
}
function groupByDay(list) {
  const m = new Map()
  for (const e of list) {
    if (!m.has(e.day)) m.set(e.day, [])
    m.get(e.day).push(e)
  }
  return [...m]
}
function entryCard(e) {
  return h(
    'button',
    { type: 'button', class: 'entry' + (e.best ? ' is-best' : ''), onclick: () => openEntry(e) },
    e.best && h('span', { class: 'ribbon-m', 'aria-hidden': 'true' }),
    e.best && h('span', { class: 'sr-only', text: t('mpBestMark') }),
    h('span', { class: 'entry-text', text: e.text }),
  )
}
function renderRecent() {
  const s = S.recent
  const box = UI.recentList
  if (!box) return
  box.setAttribute('aria-busy', String(s.loading))
  const blocked = blockedNotice(s)
  if (!s.list) {
    if (blocked) return fill(box, blocked)
    if (s.err) return fill(box, errNotice(s.err, loadRecent))
    return fill(box, skeleton())
  }
  const filtered = !!(s.q || s.day)
  const body = s.list.length
    ? groupByDay(s.list).map(([day, items]) =>
        h('section', { class: 'day-group' }, h('h3', { class: 'day-h', text: dayLabel(day) }), h('ul', { class: 'entries' }, items.map((e) => h('li', null, entryCard(e))))),
      )
    : h('p', { class: 'empty-line', text: filtered ? t('mpRecentNoMatch') : t('mpRecentEmpty') })
  fill(
    box,
    blocked,
    s.err && errNotice(s.err, loadRecent),
    filtered && h('div', { class: 'filter-row' }, h('span', { class: 'muted', text: t('mpResultsN', { n: s.list.length }) }), btn(t('mpClearFilter'), clearFilter, 'link-btn')),
    s.loading && h('div', { class: 'thin-load', role: 'status' }, h('span', { class: 'sr-only', text: t('mpLoading') })),
    body,
  )
}
function clearFilter() {
  UI.rq.value = ''
  UI.rday.value = ''
  runSearch()
  UI.rq.focus()
}
function replaceEntry(e) {
  if (!S.recent.list || !e) return
  S.recent.list = S.recent.list.map((x) => (String(x.id) === String(e.id) ? e : x))
  renderRecent()
}
function removeEntry(id) {
  if (!S.recent.list) return
  S.recent.list = S.recent.list.filter((x) => String(x.id) !== String(id))
  renderRecent()
}

// ───────── 单条记录面板 ─────────

function openSheet(title, body, foot) {
  const d = UI.sheet
  fill(
    d,
    h(
      'div',
      { class: 'sh' },
      h('div', { class: 'sh-grip', 'aria-hidden': 'true' }),
      h('header', { class: 'sh-head' }, h('h2', { class: 'sh-title', id: 'sh-title', text: title }), h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('mpClose'), onclick: () => d.close() }, icon('x', 20))),
      h('div', { class: 'sh-body' }, body),
      foot && h('footer', { class: 'sh-foot' }, foot),
    ),
  )
  if (!d.open) d.showModal()
}
function ask(message, okLabel, danger = false) {
  return new Promise((res) => {
    const d = UI.ask
    fill(
      d,
      h(
        'form',
        { method: 'dialog', class: 'ask' },
        h('p', { class: 'ask-msg', text: message }),
        h(
          'div',
          { class: 'ask-row' },
          h('button', { value: 'no', class: 'btn', text: t('mpCancel'), autofocus: true }),
          h('button', { value: 'yes', class: danger ? 'btn btn-danger-solid' : 'btn btn-primary', text: okLabel }),
        ),
      ),
    )
    d.returnValue = ''
    d.onclose = () => res(d.returnValue === 'yes')
    d.showModal()
  })
}

function openEntry(entry) {
  let cur = entry
  let mode = 'view'
  let busy = false
  let err = ''
  let conflict = null
  let dText = ''
  let dDay = ''

  const canAct = () => online() && S.session.write
  const paint = (focusSel) => {
    let body
    let foot
    if (mode === 'view') {
      body = [
        h('div', { class: 'entry-sheet' + (cur.best ? ' is-best' : '') }, cur.best && h('span', { class: 'ribbon-m big', 'aria-hidden': 'true' }), h('p', { class: 'entry-full', text: cur.text })),
        !canAct() && h('p', { class: 'muted small', text: t('mpNeedNetworkShort') }),
      ]
      foot = [
        h(
          'button',
          { type: 'button', class: 'btn' + (cur.best ? ' btn-seal' : ''), 'aria-pressed': String(!!cur.best), disabled: !canAct() || busy, onclick: toggleBest },
          icon(busy ? 'spin' : 'bookmark', 16),
          h('span', { text: t(cur.best ? 'mpBestOn' : 'mpBestOff') }),
        ),
        h('span', { class: 'spacer' }),
        h(
          'button',
          {
            type: 'button',
            class: 'btn btn-primary',
            disabled: !canAct() || busy,
            onclick: () => {
              mode = 'edit'
              dText = cur.text
              dDay = cur.day
              err = ''
              paint('#edit-ta')
            },
          },
          icon('pen', 16),
          h('span', { text: t('mpEdit') }),
        ),
      ]
    } else if (mode === 'edit') {
      body = h(
        'div',
        { class: 'stack' },
        h('label', { class: 'label', for: 'edit-ta', text: t('mpEditText') }),
        h('textarea', { class: 'ta ta-edit', id: 'edit-ta', rows: 6, value: dText, oninput: (e) => (dText = e.target.value) }),
        h('label', { class: 'label', for: 'edit-day', text: t('mpEditDay') }),
        h('input', { class: 'input', id: 'edit-day', type: 'date', max: today(), value: dDay, onchange: (e) => (dDay = e.target.value) }),
        err && h('p', { class: 'form-err', role: 'alert', text: err }),
      )
      foot = [
        btn(t('mpCancel'), () => {
          mode = 'view'
          paint()
        }, 'btn btn-ghost'),
        h('span', { class: 'spacer' }),
        h('button', { type: 'button', class: 'btn btn-primary', disabled: busy, onclick: saveEdit }, icon(busy ? 'spin' : 'check', 16), h('span', { text: t('mpSaveEdit') })),
      ]
    } else {
      body = [
        notice('warn', t(conflict.code === 'deleted' ? 'mpEditDeleted' : 'mpEditConflict')),
        conflict.current &&
          h('section', { class: 'cmp' }, h('h3', { class: 'cmp-h', text: t('mpServerVersion') }), h('p', { class: 'cmp-text', text: conflict.current.text }), h('p', { class: 'cmp-day', text: dayLabel(conflict.current.day) })),
        h('section', { class: 'cmp cmp-mine' }, h('h3', { class: 'cmp-h', text: t('mpMyVersion') }), h('p', { class: 'cmp-text', text: conflict.text }), h('p', { class: 'cmp-day', text: dayLabel(conflict.day) })),
      ]
      foot = [
        btn(t('mpDiscardMine'), discardMine, 'btn btn-ghost'),
        btn(t('mpCopy'), () => copyText(conflict.text), 'btn', 'copy'),
        h('span', { class: 'spacer' }),
        btn(t('mpKeepConflict'), () => keepMine(true), 'btn'),
        btn(t('mpSaveAsNew'), () => keepMine(false), 'btn btn-primary'),
      ]
    }
    openSheet(dayLabel(cur.day), body, foot)
    if (focusSel) {
      const el = UI.sheet.querySelector(focusSel)
      if (el) el.focus()
    }
  }

  const stale = (e) => {
    const current = e.body && e.body.current
    if (e.status === 409 && current) {
      cur = current
      replaceEntry(current)
      toast(t('mpStaleRefreshed'))
    } else if (e.status === 409 && e.code === 'deleted') {
      removeEntry(cur.id)
      UI.sheet.close()
      toast(t('mpEntryGone'))
      return true
    } else toast(errText(e), 'err')
    return false
  }

  async function toggleBest() {
    busy = true
    paint()
    try {
      const e = await call('best', { entry_id: cur.id, revision: cur.revision, stamp: cur.stamp, best: !cur.best })
      cur = e
      toast(t(e.best ? 'mpBestSet' : 'mpBestCleared'))
      S.recent.at = 0
      loadRecent()
    } catch (e) {
      if (stale(e)) return
    }
    busy = false
    if (UI.sheet.open) paint()
  }
  async function saveEdit() {
    const text = dText.trim()
    if (!text) {
      err = t('mpEditEmpty')
      return paint('#edit-ta')
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(dDay) || dDay > today()) {
      err = t('mpEditDayInvalid')
      return paint('#edit-day')
    }
    busy = true
    err = ''
    paint()
    try {
      const e = await call('edit', { entry_id: cur.id, revision: cur.revision, stamp: cur.stamp, text, day: dDay })
      cur = e
      mode = 'view'
      toast(t('mpEdited'))
      S.recent.at = 0
      loadRecent()
    } catch (e) {
      if (e.status === 409 && (e.code === 'conflict' || e.code === 'deleted')) {
        conflict = { code: e.code, current: (e.body && e.body.current) || null, text, day: dDay }
        mode = 'conflict'
      } else err = errText(e)
    }
    busy = false
    if (UI.sheet.open) paint(mode === 'edit' ? '#edit-ta' : null)
  }
  function discardMine() {
    if (conflict.current) {
      cur = conflict.current
      replaceEntry(cur)
      mode = 'view'
      conflict = null
      paint()
    } else {
      removeEntry(cur.id)
      UI.sheet.close()
    }
  }
  async function keepMine(hold) {
    if (!canWrite()) return
    const it = hold ? newItem(conflict.text, conflict.day, { state: 'held', code: conflict.code, current: conflict.current }) : newItem(conflict.text, conflict.day)
    try {
      await writeQueue([it])
    } catch {
      toast(t('mpStorageFailed'), 'err')
      return
    }
    S.queue.push(it)
    S.fresh = it.rid
    UI.sheet.close()
    renderSyncBits()
    toast(t(hold ? 'mpKeptConflict' : 'mpSavedLocal'))
    if (!hold) syncNow()
  }

  paint()
}

// ───────── 周报 ─────────

function loadReports() {
  return load(S.weekly, () => call('reports', {}), renderWeekly)
}
async function openReport(id) {
  const s = S.weekly
  s.open = id
  s.detail = null
  s.dErr = null
  s.dLoading = true
  renderWeekly()
  focusViewHead()
  try {
    const d = await call('report', { report_id: id })
    if (s.open === id) s.detail = d
  } catch (e) {
    if (s.open === id) s.dErr = e
  } finally {
    s.dLoading = false
    if (s.open === id && !S.locked) {
      renderWeekly()
      focusViewHead()
    }
  }
}
function closeReport() {
  const id = S.weekly.open
  S.weekly.open = null
  S.weekly.detail = null
  renderWeekly()
  const row = UI.views.weekly.querySelector(`[data-rid="${CSS.escape(String(id))}"]`)
  if (row) row.focus()
}
function focusViewHead() {
  const el = UI.views.weekly.querySelector('.v-title')
  if (el) el.focus()
}
function renderWeekly() {
  const v = UI.views.weekly
  const s = S.weekly
  if (S.year.on) return renderYear()
  if (s.open != null) return renderReport()
  const blocked = blockedNotice(s)
  const head = h(
    'div',
    { class: 'v-head' },
    h('h2', { class: 'v-title', tabindex: '-1', text: t('mpWeeklyTitle') }),
    online() && h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('mpRefresh'), disabled: s.loading, onclick: loadReports }, icon(s.loading ? 'spin' : 'refresh', 18)),
  )
  const entry = h('button', { type: 'button', class: 'yr-entry', id: 'yr-entry', onclick: openYears }, icon('calendar', 18), h('span', { text: t('mpPlayYear') }), icon('chevron', 16))
  if (!s.list) return fill(v, head, entry, blocked || (s.err ? errNotice(s.err, loadReports) : skeleton()))
  fill(
    v,
    head,
    entry,
    blocked,
    s.err && errNotice(s.err, loadReports),
    s.list.length
      ? h(
          'ul',
          { class: 'reports' },
          s.list.map((r) =>
            h(
              'li',
              null,
              h(
                'button',
                { type: 'button', class: 'report-row', 'data-rid': String(r.id), disabled: !online(), onclick: () => openReport(r.id) },
                h('span', { class: 'rr-main' }, h('span', { class: 'rr-range', text: range(r.start, r.end) }), h('span', { class: 'rr-meta', text: t('mpReportMeta', { version: r.version, asOf: fmtStamp(r.as_of) }) })),
                icon('chevron', 18),
              ),
            ),
          ),
        )
      : h('p', { class: 'empty-line', text: t('mpWeeklyEmpty') }),
  )
}
function pairs(v) {
  if (!v) return []
  if (Array.isArray(v)) {
    return v.map((x) => {
      if (Array.isArray(x)) return [String(x[0]), Number(x[1]) || 0]
      if (x && typeof x === 'object') return [String(x.name ?? x.key ?? x.category ?? x.status ?? x.label ?? ''), Number(x.count ?? x.n ?? x.value ?? x.items ?? 0) || 0]
      return [String(x), 0]
    })
  }
  if (typeof v === 'object') return Object.entries(v).map(([k, n]) => [k, typeof n === 'number' ? n : Number(n && n.count) || 0])
  return []
}
function stClass(s) {
  return { 已完成: 'st-done', 部分完成: 'st-partial', 计划: 'st-plan', done: 'st-done', partial: 'st-partial', plan: 'st-plan' }[s] || 'st-unknown'
}
function bars(title, data, status) {
  const rows = pairs(data)
    .filter(([k]) => k)
    .sort((a, b) => b[1] - a[1])
  if (!rows.length) return null
  const max = Math.max(1, ...rows.map((r) => r[1]))
  return h(
    'section',
    { class: 'bars' },
    h('h3', { class: 'sub-h', text: title }),
    h(
      'ul',
      null,
      rows.map(([k, n], i) => {
        const f = h('span', { class: 'bar-fill' + (status ? ' ' + stClass(k) : '') })
        f.style.setProperty('--w', String(n / max))
        f.style.setProperty('--i', String(i))
        return h('li', { class: 'bar' }, h('span', { class: 'bar-k', text: k }), h('span', { class: 'bar-track' }, f), h('span', { class: 'bar-n', text: String(n) }))
      }),
    ),
  )
}
function renderReport() {
  const v = UI.views.weekly
  const s = S.weekly
  const d = s.detail
  const back = h('button', { type: 'button', class: 'back-btn', onclick: closeReport }, icon('back', 18), h('span', { text: t('mpBack') }))
  if (!d) {
    return fill(v, back, h('h2', { class: 'v-title', tabindex: '-1', text: t('mpWeeklyTitle') }), s.dErr ? errNotice(s.dErr, () => openReport(s.open)) : skeleton())
  }
  const st = d.stats || {}
  const tiles = [
    ['mpStatItems', st.items],
    ['mpStatDays', st.record_days],
    ['mpStatBest', st.best],
    ['mpStatStreak', st.longest_streak],
    ['mpStatUnreviewed', st.unreviewed],
    ['mpStatDisputed', st.disputed],
  ]
  const facts = arr(d.facts)
  fill(
    v,
    back,
    h('div', { class: 'rp-head' }, h('h2', { class: 'v-title', tabindex: '-1', text: range(d.start, d.end) }), h('p', { class: 'rp-meta', text: t('mpReportMeta', { version: d.version, asOf: fmtStamp(d.as_of) }) })),
    h('dl', { class: 'tiles' }, tiles.map(([k, n]) => h('div', { class: 'tile' }, h('dt', { text: t(k) }), h('dd', { text: n == null ? '—' : String(n) })))),
    d.truncated && notice('', t('mpReportTruncated')),
    bars(t('mpByStatus'), st.by_status, true),
    bars(t('mpByCategory'), st.by_category, false),
    h(
      'section',
      { class: 'facts' },
      h('h3', { class: 'sub-h', text: t('mpFactsN', { n: facts.length }) }),
      facts.length
        ? h(
            'ul',
            { class: 'fact-list' },
            facts.map((f) =>
              h(
                'li',
                { class: 'fact' + (f.best ? ' is-best' : '') },
                f.best && h('span', { class: 'ribbon-m', 'aria-hidden': 'true' }),
                f.best && h('span', { class: 'sr-only', text: t('mpBestMark') }),
                h('div', { class: 'fact-meta' }, h('span', { class: 'fact-day', text: dayLabel(f.day) }), f.status && h('span', { class: 'st ' + stClass(f.status), text: String(f.status) }), f.category && h('span', { class: 'chip chip-leaf', text: String(f.category) })),
                h('p', { class: 'fact-text', text: f.text || '' }),
              ),
            ),
          )
        : h('p', { class: 'empty-line', text: t('mpFactsEmpty') }),
    ),
  )
}

// ───────── 年度回放（点开才拉取；不缓存；离开/锁定/解绑即清空计时与正文） ─────────

let yearTimer = 0
function yearFresh() {
  return { on: false, list: null, loading: false, err: null, at: 0, open: null, detail: null, dErr: null, step: 0, dir: 0, playing: false, static: false }
}
function yearReset() {
  clearTimeout(yearTimer)
  S.year = yearFresh()
}
function loadYears() {
  return load(S.year, () => call('years', {}), renderWeekly)
}
function openYears() {
  yearReset()
  S.year.on = true
  loadYears()
  focusViewHead()
}
function closeYears() {
  yearReset()
  renderWeekly()
  const b = document.getElementById('yr-entry')
  if (b) b.focus()
}
async function openYear(id) {
  const y = S.year
  clearTimeout(yearTimer)
  Object.assign(y, { open: id, detail: null, dErr: null, step: 0, dir: 0, playing: false, static: false })
  renderWeekly()
  focusViewHead()
  let d = null
  let err = null
  try {
    d = await call('year', { report_id: id })
  } catch (e) {
    err = e
  }
  if (S.year !== y || y.open !== id || S.locked) return
  y.detail = d
  y.dErr = err
  // 有样本卡时：减少动效 → 默认静态；否则仅在前台从总览自动播放（按 yearTick 推进）
  if (d && arr(d.slides).length) {
    if (motionOff()) y.static = true
    else if (document.visibilityState === 'visible') y.playing = true
  }
  yearTick()
  focusViewHead()
}
function closeYear() {
  const y = S.year
  const id = y.open
  clearTimeout(yearTimer)
  Object.assign(y, { open: null, detail: null, dErr: null, playing: false, static: false })
  renderWeekly()
  const row = UI.views.weekly.querySelector(`[data-yid="${CSS.escape(String(id))}"]`)
  if (row) row.focus()
  else focusViewHead()
}
/** 年度实际截至日：as_of 可为日期或时间戳（按本机日历取日）；缺失/无法解析回退 end，且不超过 end。 */
function yearUntil(d) {
  const v = d.as_of
  let day = ''
  if (/^\d{4}-\d{2}-\d{2}$/.test(String(v || ''))) day = v
  else if (v && !isNaN(new Date(v))) day = localDay(new Date(v))
  return day && !(d.end && day > d.end) ? day : d.end
}
const yearLast = () => arr(S.year.detail && S.year.detail.slides).length
/** 第 0 步是总览，第 i 步是第 i 张样本卡；正文越长停留越久。 */
function yearMs(y) {
  const s = arr(y.detail && y.detail.slides)[y.step - 1]
  return s ? Math.min(14_000, 5_000 + String(s.text || '').length * 70) : 6_000
}
function yearTick() {
  const y = S.year
  clearTimeout(yearTimer)
  if (y.playing) yearTimer = setTimeout(() => (y.step < yearLast() ? yearGo(y.step + 1) : yearPlay(false)), yearMs(y))
  renderWeekly()
}
function yearGo(n) {
  const y = S.year
  const to = Math.max(0, Math.min(yearLast(), n))
  y.dir = Math.sign(to - y.step)
  y.step = to
  yearTick()
}
function yearPlay(on) {
  S.year.playing = on
  S.year.dir = 0
  yearTick()
}
function yearReplay() {
  S.year.static = false
  S.year.playing = true
  yearGo(0)
}
function yearSkip() {
  S.year.playing = false
  yearGo(yearLast())
}
function yearStatic() {
  S.year.playing = false
  S.year.static = true
  S.year.dir = 0
  yearTick()
}
/** 重绘后把焦点还给同一个控件（按钮会被重建）。 */
function yearPaint(...kids) {
  const v = UI.views.weekly
  const a = v.contains(document.activeElement) ? document.activeElement.dataset.act : ''
  fill(v, ...kids)
  if (!a) return
  const el = v.querySelector(`[data-act="${a}"]:not(:disabled)`) || v.querySelector('[data-act="toggle"]')
  if (el) el.focus()
}
function yearCtl(act, label, onclick, cls, ic) {
  const b = btn(label, onclick, cls, ic)
  b.dataset.act = act
  return b
}
function yearCard(s) {
  return h(
    'article',
    { class: 'yr-card yr-slide' + (s.best ? ' is-best' : '') },
    s.best && h('span', { class: 'ribbon-m big', 'aria-hidden': 'true' }),
    h('p', { class: 'yr-month', text: fmtDay(s.day, { month: 'long' }) }),
    h(
      'div',
      { class: 'yr-meta' },
      h('span', { class: 'fact-day', text: fmtDay(s.day, { year: 'numeric', month: 'long', day: 'numeric', weekday: 'short' }) }),
      s.category && h('span', { class: 'chip chip-leaf', text: String(s.category) }),
      s.best && h('span', { class: 'chip chip-ochre', text: t('mpBestMark') }),
    ),
    h('p', { class: 'yr-text', text: s.text || '' }),
  )
}
function renderYear() {
  const v = UI.views.weekly
  const y = S.year
  if (y.open != null) return renderYearPlayer()
  const blocked = blockedNotice(y)
  const top = [
    h('button', { type: 'button', class: 'back-btn', onclick: closeYears }, icon('back', 18), h('span', { text: t('mpReturnToWeeks') })),
    h(
      'div',
      { class: 'v-head' },
      h('h2', { class: 'v-title', tabindex: '-1', text: t('mpYears') }),
      online() && h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('mpRefresh'), disabled: y.loading, onclick: loadYears }, icon(y.loading ? 'spin' : 'refresh', 18)),
    ),
  ]
  if (!y.list) return fill(v, top, blocked || (y.err ? errNotice(y.err, loadYears) : skeleton()))
  fill(
    v,
    top,
    blocked,
    y.err && errNotice(y.err, loadYears),
    y.list.length
      ? [
          h('p', { class: 'v-sub', text: t('mpYearPick') }),
          h(
            'ul',
            { class: 'reports' },
            y.list.map((r) =>
              h(
                'li',
                null,
                h(
                  'button',
                  { type: 'button', class: 'report-row', 'data-yid': String(r.id), disabled: !online(), onclick: () => openYear(r.id) },
                  h('span', { class: 'rr-main' }, h('span', { class: 'rr-range yr-year', text: String(r.year) }), h('span', { class: 'rr-meta', text: t('mpReportMeta', { version: r.version, asOf: fmtStamp(r.as_of) }) })),
                  icon('chevron', 18),
                ),
              ),
            ),
          ),
        ]
      : h('p', { class: 'empty-line', text: t('mpNoYears') }),
  )
}
function renderYearPlayer() {
  const v = UI.views.weekly
  const y = S.year
  const d = y.detail
  const back = h('button', { type: 'button', class: 'back-btn', onclick: closeYear }, icon('back', 18), h('span', { text: t('mpBack') }))
  if (!d) return fill(v, back, h('h2', { class: 'v-title', tabindex: '-1', text: t('mpYears') }), y.dErr ? errNotice(y.dErr, () => openYear(y.open)) : skeleton())
  const slides = arr(d.slides)
  const n = slides.length
  // 统计只取冻结的 stats，不用 slides.length 推导
  const st = d.stats || {}
  const num = (x) => (x == null ? '—' : String(x))
  const over = h(
    'div',
    { class: 'yr-card yr-over' },
    sealMark(40),
    h('p', { class: 'yr-big', text: t('mpYearSummary', { items: num(st.items), days: num(st.record_days), best: num(st.best) }) }),
    h('p', { class: 'yr-src', text: t('mpReportMeta', { version: d.version, asOf: fmtStamp(d.as_of) }) }),
  )
  const head = [
    back,
    h('div', { class: 'rp-head' }, h('h2', { class: 'v-title', tabindex: '-1', text: t('mpYearHeadline', { year: d.year }) }), h('p', { class: 'rp-meta', text: range(d.start, yearUntil(d)) })),
    d.filtered && notice('', t('mpFiltered')),
    d.truncated && notice('', tOr('mpYearTruncated', t('mpReportTruncated'))),
  ]
  if (y.static || !n) {
    return yearPaint(
      head,
      over,
      n > 0 && h('ul', { class: 'yr-list' }, slides.map((s) => h('li', null, yearCard(s)))),
      n > 0 && h('div', { class: 'yr-ctl' }, yearCtl('toggle', t('mpReplay'), yearReplay, 'btn btn-primary yr-main', 'refresh')),
    )
  }
  const dir = y.dir
  y.dir = 0
  const cur = y.step === 0 ? over : yearCard(slides[y.step - 1])
  if (dir) cur.classList.add(dir > 0 ? 'yr-in-next' : 'yr-in-prev')
  const segs = []
  for (let i = 0; i <= n; i++) {
    const on = i === y.step
    const seg = h('span', { class: 'yr-seg' + (i < y.step ? ' done' : on ? ' on' + (y.playing ? ' run' : '') : '') }, h('i'))
    if (on && y.playing) seg.style.setProperty('--dur', yearMs(y) + 'ms')
    segs.push(seg)
  }
  const atEnd = y.step >= n
  const main = y.playing
    ? yearCtl('toggle', t('mpPause'), () => yearPlay(false), 'btn btn-primary yr-main', 'pause')
    : atEnd
      ? yearCtl('toggle', t('mpReplay'), yearReplay, 'btn btn-primary yr-main', 'refresh')
      : yearCtl('toggle', t('mpPlay'), () => yearPlay(true), 'btn btn-primary yr-main', 'play')
  const step = (act, key, ic, to, off) =>
    h('button', { type: 'button', class: 'icon-btn yr-step', 'data-act': act, 'aria-label': t(key), title: t(key), disabled: off, onclick: () => yearGo(to) }, icon(ic, 22))
  const skip = yearCtl('skip', t('mpSkip'), yearSkip, 'link-btn', null)
  skip.disabled = atEnd
  yearPaint(
    head,
    h('div', { class: 'yr-prog' }, h('div', { class: 'yr-segs', 'aria-hidden': 'true' }, segs), h('span', { class: 'yr-count', text: y.step ? `${y.step} / ${n}` : '' })),
    h('div', { class: 'yr-stage' }, cur),
    h('div', { class: 'yr-ctl' }, step('prev', 'mpPrev', 'back', y.step - 1, y.step === 0), main, step('next', 'mpNext', 'chevron', y.step + 1, atEnd)),
    h('div', { class: 'yr-sub' }, skip, yearCtl('static', t('mpStatic'), yearStatic, 'link-btn', null)),
  )
}

// ───────── 未决 ─────────

function loadDiffs() {
  return load(S.diffs, () => call('differences', {}), renderDiffs)
}
function show(v) {
  if (v == null || v === '') return '—'
  if (typeof v === 'string') return v
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  if (Array.isArray(v)) return v.length ? v.map(show).join('、') : '—'
  if (typeof v === 'object') {
    if (typeof v.text === 'string') return v.text
    if (typeof v.quote === 'string') return v.quote
    try {
      return JSON.stringify(v)
    } catch {
      return '—'
    }
  }
  return String(v)
}
async function openDiffEntry(d, el) {
  el.disabled = true
  try {
    const list = arr(await call('entries', { day: d.day }))
    const e = list.find((x) => String(x.id) === String(d.entry_id))
    if (e) openEntry(e)
    else toast(t('mpEntryGone'))
  } catch (e) {
    toast(errText(e), 'err')
  } finally {
    el.disabled = false
  }
}
function renderDiffs() {
  const v = UI.views.open
  const s = S.diffs
  const blocked = blockedNotice(s)
  const head = h(
    'div',
    { class: 'v-head' },
    h('h2', { class: 'v-title', text: t('mpOpenTitle') }),
    online() && h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('mpRefresh'), disabled: s.loading, onclick: loadDiffs }, icon(s.loading ? 'spin' : 'refresh', 18)),
  )
  if (!s.list) return fill(v, head, blocked || (s.err ? errNotice(s.err, loadDiffs) : skeleton()))
  fill(
    v,
    head,
    blocked,
    s.err && errNotice(s.err, loadDiffs),
    s.list.length
      ? [
          h('p', { class: 'v-sub', text: t('mpOpenHint') }),
          h(
            'ul',
            { class: 'diffs' },
            s.list.map((d) => {
              const view = h('button', { type: 'button', class: 'link-btn', text: t('mpViewEntry'), disabled: !online() })
              view.addEventListener('click', () => openDiffEntry(d, view))
              return h(
                'li',
                { class: 'diff diff-' + d.state },
                h(
                  'div',
                  { class: 'diff-top' },
                  h('span', { class: 'diff-day', text: dayLabel(d.day) }),
                  h('span', { class: 'diff-field', text: tOr('mpField' + cap(d.field), String(d.field)) }),
                  h('span', { class: 'chip ' + (d.state === 'locked' ? 'chip-slate' : 'chip-ochre'), text: tOr('mpDiffState' + cap(d.state), String(d.state)) }),
                ),
                h(
                  'div',
                  { class: 'diff-vals' },
                  h('del', { class: 'dv-old' }, h('span', { class: 'sr-only', text: t('mpDiffOld') }), show(d.old_value)),
                  icon('arrow', 16, 'dv-arrow'),
                  h('ins', { class: 'dv-new' }, h('span', { class: 'sr-only', text: t('mpDiffNew') }), show(d.new_value)),
                ),
                d.evidence != null && d.evidence !== '' && h('blockquote', { class: 'diff-ev', text: show(d.evidence) }),
                h('div', { class: 'diff-foot' }, d.source != null && d.source !== '' && h('span', { class: 'diff-src', text: t('mpDiffSource', { source: show(d.source) }) }), view),
              )
            }),
          ),
        ]
      : h('p', { class: 'empty-line', text: t('mpOpenEmpty') }),
  )
}

// ───────── 我 ─────────

const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true
const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

function card(titleKey, ...kids) {
  return h('section', { class: 'card' }, h('h2', { class: 'card-h', text: t(titleKey) }), kids)
}
function renderMe() {
  const v = UI.views.me
  if (!v) return
  const id = S.identity
  const stateKey = S.auth === 'ok' ? 'mpDeviceOnline' : S.auth === 'unpaired' ? 'mpDeviceUnpaired' : 'mpDeviceOffline'

  const device = card(
    'mpDeviceTitle',
    h(
      'dl',
      { class: 'kv' },
      h('dt', { text: t('mpDeviceName') }),
      h('dd', { text: (id && id.name) || '—' }),
      h('dt', { text: t('mpDeviceState') }),
      h('dd', { text: t(stateKey) }),
      id && id.write === false && [h('dt', { text: t('mpDeviceAccess') }), h('dd', { text: t('mpReadOnlyShort') })],
    ),
    h('div', { class: 'btn-row' }, btn(t('mpRepair'), openPair, 'btn btn-sm', 'link')),
  )

  let inst
  if (standalone()) inst = h('p', { class: 'muted', text: t('mpInstalled') })
  else if (S.installEvt)
    inst = btn(t('mpInstallAction'), async () => {
      const e = S.installEvt
      S.installEvt = null
      try {
        await e.prompt()
        await e.userChoice
      } catch {
        /* 用户取消 */
      }
      renderMe()
    }, 'btn btn-primary', 'download')
  else if (isIOS()) inst = h('p', { class: 'muted', text: t('mpInstallIos') })
  else inst = h('p', { class: 'muted', text: t('mpInstallBrowser') })
  const install = card('mpInstallTitle', inst)

  const segBtns = ['SA', 'SU'].map((c) =>
    h('button', { type: 'button', 'aria-pressed': String(S.ics.day === c), text: t(c === 'SA' ? 'mpSaturday' : 'mpSunday') }),
  )
  segBtns.forEach((b, i) =>
    b.addEventListener('click', () => {
      S.ics.day = i ? 'SU' : 'SA'
      segBtns.forEach((x, j) => x.setAttribute('aria-pressed', String(i === j)))
    }),
  )
  const reminder = card(
    'mpReminderTitle',
    h('p', { class: 'card-sub', text: t('mpReminderHint') }),
    h(
      'div',
      { class: 'rem-row' },
      h('div', { class: 'seg', role: 'group', 'aria-label': t('mpReminderDay') }, segBtns),
      h('input', { type: 'time', class: 'input input-time', value: S.ics.time, 'aria-label': t('mpReminderTime'), onchange: (e) => (S.ics.time = e.target.value || '20:00') }),
    ),
    h('div', { class: 'btn-row' }, btn(t('mpReminderDownload'), downloadIcs, 'btn btn-sm', 'download')),
  )

  const lockCard = card(
    'mpLockSettingsTitle',
    h('p', { class: 'card-sub', text: t(S.hasPin ? 'mpLockOn' : 'mpLockOff') }),
    h(
      'div',
      { class: 'btn-row' },
      S.hasPin
        ? [btn(t('mpLockNow'), lock, 'btn btn-sm btn-primary', 'lock'), btn(t('mpPinChange'), () => openPinSheet('change')), btn(t('mpPinOff'), () => openPinSheet('off'), 'btn btn-sm btn-danger')]
        : btn(t('mpPinSet'), () => openPinSheet('set'), 'btn btn-sm btn-primary', 'lock'),
    ),
  )

  let voiceBody
  if (S.voice === 'available') {
    const box = h('input', { type: 'checkbox', checked: voicePref() })
    box.addEventListener('change', () => {
      try {
        localStorage.setItem(PREF_VOICE, box.checked ? '1' : '0')
      } catch {
        /* 忽略 */
      }
      if (!box.checked) stopVoice(true)
      renderVoiceTools()
    })
    voiceBody = h('label', { class: 'switch' }, box, h('span', { text: t('mpVoiceToggle') }))
  } else {
    voiceBody = h('p', { class: 'muted', text: t(S.voice === 'unknown' ? 'mpVoiceChecking' : S.voice === 'denied' ? 'mpVoiceDeniedShort' : 'mpVoiceUnsupported') })
  }
  const voice = card('mpVoiceTitle', voiceBody)

  const motionBox = h('input', { type: 'checkbox', id: 'reduce-motion', checked: motionOff(), 'aria-describedby': 'reduce-motion-hint' })
  motionBox.addEventListener('change', () => {
    try {
      if (motionBox.checked) localStorage.setItem(PREF_MOTION, '1')
      else localStorage.removeItem(PREF_MOTION)
    } catch {
      /* 忽略：本次会话仍按勾选生效 */
    }
    document.documentElement.classList.toggle('motion-reduced', motionBox.checked)
  })
  const motion = h(
    'section',
    { class: 'card' },
    h('label', { class: 'switch' }, motionBox, h('span', { text: t('mpReduceMotion') })),
    h('p', { class: 'card-sub', id: 'reduce-motion-hint', text: t('mpReduceMotionHint') }),
  )

  const storage = card(
    'mpStorageTitle',
    !S.storageOk && notice('err', t('mpStorageUnavailable')),
    h('p', { class: 'card-sub', text: t('mpStorageQueued', { n: S.queue.length }) }),
    h('p', { class: 'card-sub', text: t(S.persisted ? 'mpStoragePersisted' : 'mpStorageBestEffort') }),
    !S.persisted &&
      S.storageOk &&
      h(
        'div',
        { class: 'btn-row' },
        btn(t('mpStoragePersist'), async () => {
          await askPersist()
          renderMe()
        }),
      ),
  )
  fill(v, h('div', { class: 'v-head' }, h('h2', { class: 'v-title', text: t('mpMeTitle') })), device, reminder, install, lockCard, voice, motion, storage)
}

function openPinSheet(mode) {
  const field = (id, key) => [
    h('label', { class: 'label', for: id, text: t(key) }),
    h('input', { class: 'input input-pin', id, type: 'password', inputmode: 'numeric', autocomplete: 'off', maxlength: 8 }),
  ]
  const err = h('p', { class: 'form-err', role: 'alert' })
  const submit = h('button', { type: 'submit', class: mode === 'off' ? 'btn btn-danger-solid' : 'btn btn-primary', text: t(mode === 'off' ? 'mpPinOff' : 'mpPinSave') })
  const form = h(
    'form',
    { class: 'stack', novalidate: true },
    mode !== 'set' && field('pin-cur', 'mpPinCurrent'),
    mode !== 'off' && [field('pin-new', 'mpPinNew'), field('pin-rep', 'mpPinRepeat')],
    err,
    h('div', { class: 'btn-row end' }, submit),
  )
  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    const val = (id) => {
      const el = form.querySelector('#' + id)
      return el ? el.value : ''
    }
    err.textContent = ''
    const cur = val('pin-cur')
    const n1 = val('pin-new')
    const n2 = val('pin-rep')
    if (mode !== 'set' && !/^\d{4,8}$/.test(cur)) return (err.textContent = t('mpPinFormat'))
    if (mode !== 'off') {
      if (!/^\d{4,8}$/.test(n1)) return (err.textContent = t('mpPinFormat'))
      if (n1 !== n2) return (err.textContent = t('mpPinMismatch'))
    }
    submit.disabled = true
    try {
      if (mode !== 'set') {
        const r = await verifyPin(cur)
        if (r !== 'ok') {
          err.textContent = r === 'wrong' ? t('mpPinWrong') : t('mpPinWait', { s: r })
          return
        }
      }
      if (mode === 'off') {
        await metaDel('pin')
        S.hasPin = false
      } else {
        await setPin(n1)
        S.hasPin = true
      }
      UI.sheet.close()
      toast(t(mode === 'off' ? 'mpPinRemoved' : 'mpPinSaved'))
      renderMe()
    } catch {
      err.textContent = t('mpStorageFailed')
    } finally {
      submit.disabled = false
    }
  })
  openSheet(t(mode === 'set' ? 'mpPinSetTitle' : mode === 'change' ? 'mpPinChangeTitle' : 'mpPinOffTitle'), form)
  const first = form.querySelector('input')
  if (first) first.focus()
}

// 本地生成 .ics（每周提醒，不发任何网络请求）
function icsEsc(s) {
  return String(s).replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n')
}
function icsFold(line) {
  const out = []
  let cur = ''
  let bytes = 0
  for (const ch of line) {
    const b = enc.encode(ch).length
    if (bytes + b > 75) {
      out.push(cur)
      cur = ' '
      bytes = 1
    }
    cur += ch
    bytes += b
  }
  out.push(cur)
  return out.join('\r\n')
}
function downloadIcs() {
  const [hh, mm] = (S.ics.time || '20:00').split(':').map(Number)
  const now = new Date()
  const target = S.ics.day === 'SU' ? 0 : 6
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + ((target - now.getDay() + 7) % 7))
  const start = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}T${pad(hh || 0)}${pad(mm || 0)}00`
  const stamp = now.toISOString().replace(/[-:]/g, '').replace(/\.\d+/, '')
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//KeepAWin//Phone//ZH',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    'BEGIN:VEVENT',
    `UID:${uuid()}@keepawin.local`,
    `DTSTAMP:${stamp}`,
    `DTSTART:${start}`,
    'DURATION:PT15M',
    `RRULE:FREQ=WEEKLY;BYDAY=${S.ics.day}`,
    `SUMMARY:${icsEsc(t('mpIcsSummary'))}`,
    `DESCRIPTION:${icsEsc(t('mpIcsDescription'))}`,
    'TRANSP:TRANSPARENT',
    'BEGIN:VALARM',
    'ACTION:DISPLAY',
    `DESCRIPTION:${icsEsc(t('mpIcsSummary'))}`,
    'TRIGGER:PT0M',
    'END:VALARM',
    'END:VEVENT',
    'END:VCALENDAR',
  ]
  const blob = new Blob([lines.map(icsFold).join('\r\n') + '\r\n'], { type: 'text/calendar;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = h('a', { href: url, download: 'keepawin-weekend.ics', rel: 'noopener' })
  document.body.append(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 5000)
  toast(t('mpIcsSaved'))
}

// ───────── 生命周期 ─────────

async function connect() {
  if (S.locked) return
  if (repairFlag()) {
    S.auth = 'unpaired'
    S.connecting = false
    return renderAll()
  }
  if (S.auth !== 'ok') {
    S.connecting = true
    renderGate()
    try {
      await refreshSession()
    } catch {
      /* 网络或未配对：界面据状态呈现 */
    }
    S.connecting = false
  }
  renderAll()
  if (S.auth === 'ok') {
    syncNow()
    loadTab(S.tab)
  }
}
async function enter() {
  S.locked = false
  await loadQueue()
  await restoreDraft()
  renderAll()
  autoGrow()
  connect()
}
function onVisibility() {
  if (document.visibilityState === 'hidden') {
    S.hiddenAt = Date.now()
    flushDraft()
    if (S.year.playing) yearPlay(false)
    return
  }
  if (S.locked) return
  rollDay()
  if (S.hasPin && S.hiddenAt && Date.now() - S.hiddenAt >= AUTOLOCK_MS) return lock()
  loadQueue().then(() => {
    renderSyncBits()
    connect()
  })
}
function tick() {
  if (S.locked || document.visibilityState !== 'visible') return
  rollDay()
  if (S.syncing || !navigator.onLine || Date.now() < S.nextTry || !eligible().length) return
  syncNow()
}
function isTextField(el) {
  if (!el || el.closest('dialog')) return false
  return el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && /^(text|search|password|tel|number)$/.test(el.type))
}
function bindGlobal() {
  window.addEventListener('online', () => {
    setNet(true)
    if (!S.locked) connect()
  })
  window.addEventListener('offline', () => setNet(false))
  // 同源其它页改了动效偏好：只同步 html 类与开关，不碰队列等数据
  window.addEventListener('storage', (e) => {
    if (e.key !== PREF_MOTION && e.key !== null) return
    applyMotionPref()
    const b = document.getElementById('reduce-motion')
    if (b) b.checked = motionOff()
  })
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener('pagehide', () => {
    flushDraft()
    if (S.year.on) {
      yearReset()
      renderWeekly()
    }
  })
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault()
    S.installEvt = e
    if (S.tab === 'me') renderMe()
  })
  window.addEventListener('appinstalled', () => {
    S.installEvt = null
    if (S.tab === 'me') renderMe()
  })
  document.addEventListener('focusin', (e) => document.body.classList.toggle('typing', isTextField(e.target)))
  document.addEventListener('focusout', () =>
    setTimeout(() => {
      if (!isTextField(document.activeElement)) document.body.classList.remove('typing')
    }, 0),
  )
  window.addEventListener('resize', () => {
    if (UI.ta) autoGrow()
    placeToast()
  })
  // 软键盘只缩可视视口时（Android Chrome / iOS），把被键盘挡住的高度给 CSS，让记录框贴在键盘上方
  const vv = window.visualViewport
  if (vv) {
    const kb = () => {
      const px = Math.abs(vv.scale - 1) < 0.01 ? Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop)) : 0
      document.documentElement.style.setProperty('--kb', px + 'px')
    }
    vv.addEventListener('resize', kb)
    vv.addEventListener('scroll', kb)
  }
  setInterval(tick, 20_000)
}
function registerSW() {
  if (!('serviceWorker' in navigator)) return
  navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {})
}

async function boot() {
  await loadCopy()
  document.title = t('mpAppTitle')
  buildShell()
  bindGlobal()
  registerSW()
  S.lastDay = localDay()
  probeVoice().then(() => {
    renderVoiceTools()
    if (S.tab === 'me') renderMe()
  })
  try {
    await getKey()
    S.identity = (await metaGet('identity')) || null
    S.hasPin = !!(await metaGet('pin'))
  } catch {
    S.storageOk = false
  }
  try {
    if (navigator.storage && navigator.storage.persisted) S.persisted = await navigator.storage.persisted()
  } catch {
    /* 忽略 */
  }
  if (S.hasPin) {
    S.locked = true
    return renderAll()
  }
  await enter()
}

boot()
