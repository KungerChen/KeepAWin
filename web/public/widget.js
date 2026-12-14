/* KeepAWin · 拾成 — 桌面速记小窗（独立、仅同源本机接口、无外部请求） */
;(() => {
  'use strict'

  // 与打开它的主窗口断开联系，小窗独立运行
  try {
    window.opener = null
  } catch (_) {
    /* 忽略 */
  }

  // 动效默认开启；只有同源偏好 'keepawin:reduced-motion' === '1' 时减少，读不到存储也保持开启
  const MOTION_KEY = 'keepawin:reduced-motion'
  function applyMotionPref() {
    let reduced = false
    try {
      reduced = localStorage.getItem(MOTION_KEY) === '1'
    } catch (_) {
      /* 存储不可用：保持默认动效 */
    }
    document.documentElement.classList.toggle('motion-reduced', reduced)
  }
  applyMotionPref()
  window.addEventListener('storage', (e) => {
    if (e.key === MOTION_KEY || e.key === null) applyMotionPref()
  })

  const $ = (id) => document.getElementById(id)
  const el = {
    main: $('w'),
    ribbon: $('w-ribbon'),
    day: $('w-day'),
    month: $('w-month'),
    week: $('w-week'),
    num: $('w-num'),
    demo: $('w-demo'),
    form: $('w-form'),
    text: $('w-text'),
    status: $('w-status-text'),
    again: $('w-again'),
    app: $('w-app'),
    submit: $('w-submit'),
    submitLabel: $('w-submit-label'),
  }

  /* ───── 文案：从 /widget-copy.json 读取，缺失时回退为键名 ───── */
  let copy = null
  function t(key, vars) {
    const s = copy && copy[key]
    if (typeof s !== 'string') return vars ? key + ' ' + Object.values(vars).join(' ') : key
    if (!vars) return s
    return s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m))
  }
  async function loadCopy() {
    if (copy) return
    try {
      const r = await fetch('/widget-copy.json', { cache: 'no-cache', credentials: 'same-origin' })
      copy = r.ok ? await r.json() : {}
    } catch (_) {
      copy = {}
    }
    document.querySelectorAll('[data-i18n]').forEach((n) => {
      n.textContent = t(n.dataset.i18n)
    })
    document.querySelectorAll('[data-i18n-placeholder]').forEach((n) => {
      n.placeholder = t(n.dataset.i18nPlaceholder)
    })
    document.title = t('acWidgetTitle')
  }

  /* ───── 接口：同源 /api，POST 带 X-KeepAWin 令牌 ───── */
  const st = {
    token: '',
    today: '',
    ready: false,
    busy: false, // 正在提交
    requestId: null, // 同一段文字重试时复用，避免重复记录
    failed: false,
    synced: null, // 服务端草稿内容；null = 未知
    version: undefined, // 草稿版本：字符串 = 确知版本；null = 确知没有草稿；undefined = 未知或有冲突，此时不写
    timer: 0,
    inflight: null,
    again: false,
    lastRefresh: 0,
  }

  class HttpError extends Error {
    constructor(message, status, code) {
      super(message)
      this.status = status
      this.code = code
    }
  }

  async function toError(r) {
    let detail = ''
    let code = ''
    try {
      const j = await r.json()
      if (j && typeof j.detail === 'string') detail = j.detail
      if (j && typeof j.code === 'string') code = j.code
    } catch (_) {
      /* 非 JSON */
    }
    return new HttpError(detail || t('acWidgetFailed') + ' (' + r.status + ')', r.status, code)
  }

  async function getSession() {
    let r
    try {
      r = await fetch('/api/session', { headers: { Accept: 'application/json' }, cache: 'no-store', credentials: 'same-origin' })
    } catch (_) {
      throw new HttpError(t('acWidgetOffline'), 0)
    }
    if (!r.ok) throw await toError(r)
    const s = await r.json()
    st.token = s.token
    el.demo.hidden = !s.demo
    setToday(s.today)
    return s
  }

  function rawPost(action, body, keepalive) {
    return fetch('/api/' + action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-KeepAWin': st.token },
      body: JSON.stringify(body),
      cache: 'no-store',
      credentials: 'same-origin',
      keepalive: !!keepalive,
    })
  }

  async function post(action, body, keepalive) {
    let r
    try {
      r = await rawPost(action, body, keepalive)
    } catch (_) {
      throw new HttpError(t('acWidgetOffline'), 0)
    }
    if (r.status === 401 || r.status === 403) {
      // 令牌可能已轮换：重取会话后重试一次（create 带 request_id，可安全重放）
      try {
        await getSession()
      } catch (_) {
        throw await toError(r)
      }
      try {
        r = await rawPost(action, body, keepalive)
      } catch (_) {
        throw new HttpError(t('acWidgetOffline'), 0)
      }
    }
    if (!r.ok) throw await toError(r)
    const text = await r.text()
    if (!text) return null
    try {
      return JSON.parse(text)
    } catch (_) {
      return text
    }
  }

  /* ───── 日期与今日条数 ───── */
  function setToday(day) {
    if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return
    st.today = day
    const [y, m, d] = day.split('-').map(Number)
    const date = new Date(y, m - 1, d)
    el.day.textContent = String(d)
    el.month.textContent = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'long' }).format(date)
    el.week.textContent = new Intl.DateTimeFormat('zh-CN', { weekday: 'long' }).format(date)
  }

  async function loadCount() {
    const day = st.today
    try {
      const rows = await post('entries', { start: day, end: day })
      if (day !== st.today) return
      setCount(Array.isArray(rows) ? rows.length : 0)
    } catch (_) {
      /* 条数只是参考，读取失败保持原样 */
    }
  }

  let shownCount = null
  function setCount(n) {
    const bump = shownCount !== null && n > shownCount
    shownCount = n
    el.num.textContent = String(n)
    if (bump) replay(el.num, 'bump')
  }

  async function refresh(force) {
    if (!st.ready || st.busy) return
    const now = Date.now()
    if (!force && now - st.lastRefresh < 15000) return
    st.lastRefresh = now
    try {
      await getSession()
    } catch (_) {
      return
    }
    loadCount()
  }

  /* ───── 状态提示 ───── */
  let againFn = null
  function say(msg, kind, action) {
    const cls = kind ? 'is-' + kind : ''
    // 内容未变不重写，免得读屏反复播报自动暂存
    if (!action && el.again.hidden && el.status.textContent === (msg || '') && el.status.className === cls) return
    el.status.textContent = msg || ''
    el.status.className = cls
    againFn = action ? action.run : null
    el.again.hidden = !action
    if (action) el.again.textContent = action.label
  }
  el.again.addEventListener('click', () => {
    const fn = againFn
    if (fn) fn()
  })

  function replay(node, cls) {
    node.classList.remove(cls)
    void node.offsetWidth // 重新触发动画
    node.classList.add(cls)
  }

  /* ───── 草稿：key=widget，输入停顿后暂存到本机服务 ───── */
  const norm = (s) => (s.trim() ? s : '')

  const isConflict = (e) => !!e && e.status === 409 && e.code === 'draft_conflict'

  // 别处有不同的草稿：两边都保留，本窗不再写草稿，只提示并提供“单独记录”
  function conflict() {
    st.version = undefined
    st.synced = null
    say(t('acWidgetConflict'), 'err', { label: t('acWidgetSeparate'), run: () => submit(true) })
  }

  // 返回 true 表示发现冲突（已提示）
  async function loadDraft() {
    try {
      const d = await post('draft', { key: 'widget' })
      const text = d && typeof d.text === 'string' ? norm(d.text) : ''
      // 本窗已有不同内容时不采纳对方版本，免得随后覆盖它
      if (text && el.text.value && text !== norm(el.text.value)) {
        conflict()
        return true
      }
      st.version = d ? d.version : null
      st.synced = text
      if (text && !el.text.value) {
        el.text.value = text
        say(t('acWidgetDraftRestored'))
      }
    } catch (_) {
      st.synced = null
      st.version = undefined
    }
    return false
  }

  function scheduleDraft() {
    clearTimeout(st.timer)
    st.timer = setTimeout(flushDraft, 800)
  }

  async function flushDraft(keepalive) {
    clearTimeout(st.timer)
    if (!st.ready || st.busy) return
    if (st.inflight) {
      st.again = true
      return st.inflight
    }
    const text = norm(el.text.value)
    if (text === st.synced) return
    st.inflight = (async () => {
      try {
        if (st.version === undefined) {
          // 版本未知：先读；读不到或有冲突都不写
          if (await loadDraft()) return
          if (st.version === undefined) throw new HttpError(t('acWidgetDraftFailed'), 0)
          if (text === st.synced) return
        }
        if (text) {
          const d = await post('save_draft', { key: 'widget', text, day: st.today, expected: st.version }, keepalive === true)
          st.version = d.version
        } else {
          await post('clear_draft', { key: 'widget', expected: st.version }, keepalive === true)
          st.version = null
        }
        st.synced = text
        if (!st.failed) say(text ? t('acWidgetDraftSaved') : '', 'muted')
      } catch (e) {
        if (isConflict(e)) conflict()
        else if (!st.failed) say(t('acWidgetDraftFailed'), 'err', { label: t('acWidgetRetry'), run: flushDraft })
      }
    })()
    try {
      await st.inflight
    } finally {
      st.inflight = null
    }
    if (st.again) {
      st.again = false
      return flushDraft()
    }
  }

  /* ───── 提交：防双击；回执确认后才清空；失败保留原文可重试 ───── */
  function setBusy(v) {
    st.busy = v
    el.text.readOnly = v
    el.submit.disabled = v || !st.ready
    el.submit.classList.toggle('is-busy', v)
    el.form.setAttribute('aria-busy', String(v))
  }

  function setSubmitLabel(retry) {
    el.submitLabel.textContent = retry ? t('acWidgetRetry') : t('acWidgetSubmit')
  }

  // separate === true：用户在冲突提示里明确选择“单独记录”，不带草稿键，不动对方草稿
  async function submit(separate) {
    if (st.busy || !st.ready) return
    const text = el.text.value
    if (!text.trim()) {
      say(t('acWidgetEmpty'), 'err')
      el.text.focus()
      return
    }
    clearTimeout(st.timer)
    setBusy(true) // 先占位，挡住连击
    if (st.inflight) await st.inflight // 等草稿写完，避免它在 clear_draft 之后把旧稿写回
    st.requestId = st.requestId || crypto.randomUUID()
    say(t('acWidgetSubmitting'), 'muted')
    const body = { request_id: st.requestId, text, day: st.today, best: false }
    let clash = false
    try {
      if (separate !== true) {
        if (st.version === undefined) clash = await loadDraft()
        if (clash) throw new HttpError(t('acWidgetConflict'), 409)
        if (st.version === undefined) throw new HttpError(t('acWidgetDraftFailed'), 0) // 读不到版本：不提交
        body.draft_key = 'widget'
        body.draft_version = st.version
      }
      await post('create', body)
    } catch (e) {
      st.failed = true
      setBusy(false)
      setSubmitLabel(true)
      if (clash || isConflict(e)) conflict()
      else say((e && e.message) || t('acWidgetFailed'), 'err')
      flushDraft() // 确认失败：原文保留并确保草稿落盘
      return
    }
    // 已收到成功回执
    st.requestId = null
    st.failed = false
    el.text.value = ''
    setBusy(false)
    setSubmitLabel(false)
    say(t('acWidgetDone'), 'ok')
    replay(el.ribbon, 'drop')
    el.text.focus()
    // 草稿已由 create 在同一事务里清理；单独记录时不动草稿，版本保持未知
    st.synced = ''
    if (separate !== true) st.version = null
    loadCount()
  }

  el.form.addEventListener('submit', (ev) => {
    ev.preventDefault()
    submit()
  })
  el.text.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey) && !ev.isComposing) {
      ev.preventDefault()
      submit()
    }
  })
  el.text.addEventListener('input', () => {
    if (st.busy) return
    // 内容变了就是新的一次提交
    st.requestId = null
    if (st.failed) {
      st.failed = false
      setSubmitLabel(false)
    }
    scheduleDraft()
  })

  el.app.addEventListener('click', () => {
    window.open('/', '_blank', 'noopener')
  })

  /* ───── 保持“今天”实时：回到窗口时、以及每分钟 ───── */
  window.addEventListener('focus', () => refresh(false))
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refresh(false)
    else if (st.ready && !st.busy) flushDraft(true)
  })
  setInterval(() => {
    if (document.visibilityState === 'visible') refresh(true)
  }, 60000)

  /* ───── 关闭保护：未同步的文字先提示，并尽量用 keepalive 落盘 ───── */
  const unsynced = () => st.busy || (st.ready && norm(el.text.value) !== st.synced)
  window.addEventListener('beforeunload', (ev) => {
    if (!unsynced()) return
    ev.preventDefault()
    ev.returnValue = ''
  })
  window.addEventListener('pagehide', () => {
    if (st.ready && !st.busy) flushDraft(true)
  })

  /* ───── 启动 ───── */
  async function init() {
    await loadCopy()
    say(t('acWidgetLoading'), 'muted')
    try {
      await getSession()
    } catch (e) {
      say((e && e.message) || t('acWidgetOffline'), 'err', { label: t('acWidgetRetry'), run: init })
      return
    }
    await loadDraft()
    st.ready = true
    st.lastRefresh = Date.now()
    el.text.disabled = false
    el.submit.disabled = false
    el.main.removeAttribute('aria-busy')
    if (el.status.textContent === t('acWidgetLoading')) say('')
    el.text.focus()
    el.text.setSelectionRange(el.text.value.length, el.text.value.length)
    loadCount()
  }

  init()
})()
