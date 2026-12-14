<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Bookmark, ChevronLeft, ChevronRight, Download, FileText, Maximize2, Quote, RefreshCw, Send, TriangleAlert, X } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import BarList from '../components/BarList.vue'
import JsonView from '../components/JsonView.vue'
import LoadState from '../components/LoadState.vue'
import Modal from '../components/Modal.vue'
import StatusChip from '../components/StatusChip.vue'
import { t, tOr } from '../i18n'
import { reducedMotion } from '../motion'
import { call, download, errMsg } from '../api'
import { ask, openEntryById, toast, today } from '../store'
import { route } from '../router'
import { FIELD_NAMES, STATUSES, type Conclusion, type Fact, type Id, type Report, type ReportMeta, type ReportScope, type Stats } from '../types'
import { addDays, counts, excerpt, fieldText, fmtDateTime, fmtDay, fmtRange, mondayOf, statusClass, statusKey, tagList } from '../util'

const PENDING_STATES = new Set(['pending', 'queued', 'running', 'generating'])
const SUMMARY_PENDING = new Set(['pending', 'queued', 'running'])
/** 2s × 90 ≈ 3 分钟；演示/AI 关闭时摘要可能一直不动，到上限即停 */
const POLL_MS = 2000
const POLL_MAX = 90
const UNREVIEWED = new Set(['', 'unreviewed', 'pending', 'none'])
/** 服务端 ID 为整数、路由参数为字符串：只比较字符串形式，不改原值 */
const sameId = (a: unknown, b: unknown) => a != null && b != null && String(a) === String(b)
const toId = (q: string): Id => (/^\d+$/.test(q) ? Number(q) : q)

/* ───── 列表 ───── */
const list = ref<ReportMeta[]>([])
const listState = ref<'loading' | 'ok' | 'error'>('loading')
const listErr = ref('')

async function loadList() {
  listState.value = 'loading'
  try {
    const r = (await call<ReportMeta[]>('reports')) ?? []
    list.value = r.slice().sort((a, b) => (b.end || '').localeCompare(a.end || '') || (b.version ?? 0) - (a.version ?? 0))
    listState.value = 'ok'
  } catch (e) {
    listState.value = 'error'
    listErr.value = errMsg(e)
  }
}

/* ───── 当前周报 ───── */
const cur = ref<Report | null>(null)
const curState = ref<'idle' | 'loading' | 'error'>('idle')
const curErr = ref('')
const lastId = ref<Id | null>(null)
let poll: number | undefined
let polls = 0
let alive = true
const pollGaveUp = ref(false)

const isPending = (r: Report | null) => !!r && (PENDING_STATES.has(String(r.state)) || SUMMARY_PENDING.has(String(r.summary_state ?? '')))
const summaryBusy = computed(() => SUMMARY_PENDING.has(String(cur.value?.summary_state ?? '')))
const summaryFailed = computed(() => cur.value?.summary_state === 'failed')
const retrying = ref(false)

async function openReport(id: Id) {
  lastId.value = id
  curState.value = 'loading'
  clearTimeout(poll)
  try {
    const r = await call<Report>('report', { report_id: id })
    if (!sameId(lastId.value, id)) return // 期间已切到别的快照
    show(r)
    curState.value = 'idle'
  } catch (e) {
    if (!sameId(lastId.value, id)) return
    curState.value = 'error'
    curErr.value = errMsg(e)
  }
}

/** 新打开一份快照：重置筛选与轮询计数 */
function show(r: Report) {
  cur.value = r
  filter.value = null
  polls = 0
  pollGaveUp.value = false
  schedule()
}
function schedule() {
  clearTimeout(poll)
  if (!alive || !isPending(cur.value)) return
  if (polls >= POLL_MAX) return void (pollGaveUp.value = true)
  polls++
  const id = cur.value!.id
  poll = window.setTimeout(() => refreshCurrent(id), POLL_MS)
}
/** 只刷新仍处于打开状态的那份快照，不动筛选 */
async function refreshCurrent(id: Id) {
  try {
    const r = await call<Report>('report', { report_id: id })
    if (!alive || !sameId(lastId.value, id)) return
    cur.value = r
    if (!isPending(r)) loadList()
  } catch {
    /* 网络抖动：计入次数后继续 */
  }
  if (sameId(lastId.value, id)) schedule()
}
/** failed：显式请服务端重排该快照的摘要；仍在排队但轮询到上限：只重新开始轮询 */
async function retrySummary() {
  const c = cur.value
  if (!c || retrying.value) return
  if (c.summary_state === 'failed') {
    retrying.value = true
    try {
      await call('retry_summary', { report_id: c.id })
    } catch (e) {
      toast(errMsg(e), 'error')
      return
    } finally {
      retrying.value = false
    }
  }
  polls = 0
  pollGaveUp.value = false
  refreshCurrent(c.id)
}

/** 深链接 /#/weekly?id=xx；用户切换快照时同步地址，刷新或再次点通知仍落到正确快照 */
function syncUrl(id: Id) {
  if (route.value.name !== 'weekly' || sameId(route.value.query.id, id)) return
  const query = { ...route.value.query, id: String(id) }
  history.replaceState(null, '', `#/weekly?${new URLSearchParams(query)}`)
  route.value = { name: 'weekly', query }
}
function pick(id: Id) {
  syncUrl(id)
  openReport(id)
}

/* ───── 发布草稿 ───── */
const publishing = ref(false)
const isLatest = computed(() => {
  const c = cur.value
  if (!c || listState.value !== 'ok') return false
  return !list.value.some((r) => r.start === c.start && r.end === c.end && (r.version ?? 0) > (c.version ?? 0))
})
const canPublish = computed(() => cur.value?.state === 'draft' && !cur.value.stale && isLatest.value)
async function publishCurrent() {
  const c = cur.value
  if (!c || !canPublish.value) return
  publishing.value = true
  try {
    await call('publish', { report_id: c.id })
    toast(t('success'))
    polls = 0
    pollGaveUp.value = false
    await refreshCurrent(c.id)
    if (isPending(cur.value)) loadList() // 未结束时 refreshCurrent 不会刷新列表
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    publishing.value = false
  }
}

/* ───── 单周导出：先确认范围与明文风险，再下载 ───── */
const EXPORT_FMTS = ['md', 'svg', 'pdf'] as const
const exporting = ref<string | null>(null)
async function exportReport(fmt: (typeof EXPORT_FMTS)[number]) {
  const c = cur.value
  if (!c || exporting.value) return
  const ok = await ask({
    title: t('exportReport'),
    message: t('exportRisk'),
    detail: `${fmtRange(c.start, c.end)} · ${t('reportVersion', { n: c.version })} · ${fmt.toUpperCase()}`,
    confirm: t('confirmExport'),
    danger: true,
  })
  if (!ok) return
  exporting.value = fmt
  try {
    const name = await download('report_export', { report_id: c.id, fmt, confirmed: true }, `keepawin-${c.start}_${c.end}-v${c.version}.${fmt}`)
    toast(`${t('exportSuccess')} ${name}`)
  } catch (e) {
    toast(`${t('exportFailed')} ${errMsg(e)}`, 'error')
  } finally {
    exporting.value = null
  }
}

/** 尊重减少动态偏好：滚动定位不做平滑动画 */
const scrollBehavior = (): ScrollBehavior => (reducedMotion.value ? 'auto' : 'smooth')

/* ───── 生成 ───── */
const weekStart = ref(mondayOf(today()))
const mode = ref<'full' | 'toDate'>('toDate')
const publish = ref(false)
const generating = ref(false)
const genErr = ref('')

const containsToday = computed(() => weekStart.value <= today() && today() <= addDays(weekStart.value, 6))
const genEnd = computed(() => (containsToday.value && mode.value === 'toDate' ? today() : addDays(weekStart.value, 6)))
const weekLabel = computed(() => {
  const m = mondayOf(today())
  if (weekStart.value === m) return t('thisWeek')
  if (weekStart.value === addDays(m, -7)) return t('lastWeek')
  return fmtRange(weekStart.value, addDays(weekStart.value, 6))
})
function shiftWeek(n: number) {
  const next = addDays(weekStart.value, n * 7)
  if (next > today()) return
  weekStart.value = next
}

async function generate(start = weekStart.value, end = genEnd.value) {
  generating.value = true
  genErr.value = ''
  try {
    const r = await call<Report>('generate', { start, end, publish: publish.value })
    if (r && r.id != null) {
      lastId.value = r.id
      syncUrl(r.id)
      show(r)
    }
    curState.value = 'idle'
    await loadList()
  } catch (e) {
    genErr.value = errMsg(e)
  } finally {
    generating.value = false
  }
}

/* ───── 视图 ───── */
const scopeName = ref<'period' | 'cumulative'>('period')
const scope = computed<ReportScope | null>(() => cur.value?.view?.[scopeName.value] ?? null)
const stats = computed<Partial<Stats>>(() => scope.value?.stats ?? {})
const facts = computed<Fact[]>(() => scope.value?.facts ?? [])
const num = (v: unknown) => (typeof v === 'number' && isFinite(v) ? v : Number(v) || 0)

type FilterKind = 'status' | 'category' | 'tag' | 'year' | 'best' | 'disputed' | 'unreviewed'
const filter = ref<{ kind: FilterKind; key: string } | null>(null)
const factsEl = ref<HTMLElement | null>(null)

function setFilter(kind: FilterKind, key = '') {
  filter.value = filter.value && filter.value.kind === kind && filter.value.key === key ? null : { kind, key }
  nextTick(() => factsEl.value?.scrollIntoView({ behavior: scrollBehavior(), block: 'start' }))
}
/** 统计数点开来源：有对应筛选的按筛选，其余清除筛选并跳到全部事实 */
function showSources(kind?: FilterKind) {
  if (kind) return setFilter(kind)
  filter.value = null
  nextTick(() => factsEl.value?.scrollIntoView({ behavior: scrollBehavior(), block: 'start' }))
}
/** 筛选变化时让清单重新入场，看得出列表确实换了一批 */
const filterKey = computed(() => (filter.value ? `${filter.value.kind}:${filter.value.key}` : 'all'))
const filterLabel = computed(() => {
  const f = filter.value
  if (!f) return ''
  switch (f.kind) {
    case 'status':
      return statusKey(f.key) ? t(statusKey(f.key)) : f.key
    case 'category':
      return `${t('category')} · ${f.key}`
    case 'tag':
      return `#${f.key}`
    case 'year':
      return f.key
    case 'best':
      return t('statBest')
    case 'disputed':
      return t('statDisputed')
    default:
      return t('unreviewed')
  }
})

const isDisputed = (f: Fact) => Array.isArray(f.disputed_fields) && f.disputed_fields.length > 0
const isUnreviewed = (f: Fact) => UNREVIEWED.has(String(f.review_state ?? ''))

const shownFacts = computed(() => {
  const f = filter.value
  if (!f) return facts.value
  return facts.value.filter((x) => {
    switch (f.kind) {
      case 'status':
        return fieldText(x.fields?.status) === f.key
      case 'category':
        return fieldText(x.fields?.category) === f.key
      case 'tag':
        return tagList(x.fields?.tags).includes(f.key)
      case 'year':
        return x.day?.startsWith(f.key)
      case 'best':
        return x.best
      case 'disputed':
        return isDisputed(x)
      default:
        return isUnreviewed(x)
    }
  })
})

const factGroups = computed(() => {
  const order = [...STATUSES, '']
  const map = new Map<string, Fact[]>()
  for (const f of shownFacts.value) {
    const s = fieldText(f.fields?.status)
    const k = (STATUSES as readonly string[]).includes(s) ? s : ''
    if (!map.has(k)) map.set(k, [])
    map.get(k)!.push(f)
  }
  return order.filter((k) => map.has(k)).map((k) => ({ status: k, items: map.get(k)!.sort((a, b) => a.day.localeCompare(b.day)) }))
})

const statusRows = computed(() => {
  const c = counts(stats.value.by_status)
  const total = c.reduce((s, x) => s + x.count, 0) || 1
  const ordered = [...STATUSES.map((s) => c.find((x) => x.key === s)).filter(Boolean), ...c.filter((x) => !(STATUSES as readonly string[]).includes(x.key))] as {
    key: string
    count: number
  }[]
  return ordered.filter((x) => x.count > 0).map((x) => ({ ...x, pct: (x.count / total) * 100 }))
})
const catRows = computed(() =>
  counts(stats.value.by_category)
    .filter((x) => x.count > 0)
    .sort((a, b) => b.count - a.count)
    .slice(0, 10)
    .map((x) => ({ key: x.key, label: x.key || '—', count: x.count })),
)
const tagRows = computed(() =>
  counts(stats.value.by_tag)
    .filter((x) => x.count > 0)
    .sort((a, b) => b.count - a.count)
    .slice(0, 24),
)
const yearRows = computed(() =>
  counts(stats.value.by_year)
    .filter((x) => x.count > 0)
    .sort((a, b) => a.key.localeCompare(b.key))
    .map((x) => ({ key: x.key, label: x.key, count: x.count })),
)

const ledger = computed(() => [
  { key: 'statItems', v: num(stats.value.items) },
  { key: 'recordDays', v: num(stats.value.record_days) },
  { key: 'statBest', v: num(stats.value.best), f: 'best' as FilterKind },
  { key: 'statLongestStreak', v: num(stats.value.longest_streak) },
  { key: 'statEndingStreak', v: num(stats.value.ending_streak) },
  { key: 'unreviewed', v: num(stats.value.unreviewed), f: 'unreviewed' as FilterKind, warn: true },
  { key: 'statDisputed', v: num(stats.value.disputed), f: 'disputed' as FilterKind, warn: true },
])

/* ───── 修订差异 ───── */
const diffParts = computed(() => {
  const d = cur.value?.revision_diff
  if (!d) return []
  return (['added', 'removed', 'changed'] as const)
    .map((k) => {
      const v = (d as Record<string, unknown>)[k]
      const items = Array.isArray(v) ? v : []
      const n = Array.isArray(v) ? v.length : num(v)
      return { k, n, items }
    })
    .filter((x) => x.n > 0)
})
const DIFF_KEY = { added: 'diffAdded', removed: 'diffRemoved', changed: 'diffChanged' } as const
function diffItemText(it: unknown): string {
  if (it && typeof it === 'object') {
    const o = it as Record<string, unknown>
    const day = typeof o.day === 'string' ? `${fmtDay(o.day)} ` : ''
    if (typeof o.text === 'string') return day + excerpt(o.text, 48)
    if (o.fields && typeof o.fields === 'object') return day + fieldText((o.fields as Record<string, unknown>).title)
    if (typeof o.entry_id === 'string' || typeof o.entry_id === 'number') {
      const f = findFact(o.entry_id)
      return f ? `${fmtDay(f.day)} ${excerpt(f.text, 48)}` : day + o.entry_id
    }
    return JSON.stringify(o)
  }
  const f = typeof it === 'string' || typeof it === 'number' ? findFact(it) : null
  return f ? `${fmtDay(f.day)} ${excerpt(f.text, 48)}` : String(it)
}

/* ───── 摘要引用 ───── */
function findFact(id: Id): Fact | null {
  const v = cur.value?.view
  if (!v) return null
  for (const s of [v.period, v.cumulative]) {
    const f = s?.facts?.find((x) => sameId(x.entry_id, id) || sameId(x.analysis_id, id))
    if (f) return f
  }
  return null
}
/** AI 摘要未生成时回退到 view.period.conclusions 原文节选 */
const conclusions = computed<Conclusion[]>(() => (cur.value?.quotes?.length ? [] : (cur.value?.view?.period?.conclusions ?? [])))
function openConclusion(c: Conclusion) {
  const f = findFact(c.entry_id)
  const base = { entry_id: c.entry_id, revision: c.revision, day: c.day, text: c.quote, fields: {}, disputed_fields: [] } as unknown as Fact
  openEvidence(f && f.revision === c.revision ? f : base)
}

/* ───── 原版本查证 ───── */
const ev = ref<{ open: boolean; state: 'loading' | 'ok' | 'error'; err: string; fact: Fact | null; base: Fact | null }>({
  open: false,
  state: 'loading',
  err: '',
  fact: null,
  base: null,
})
async function openEvidence(f: Fact) {
  ev.value = { open: true, state: 'loading', err: '', fact: null, base: f }
  await fetchEvidence()
}
async function fetchEvidence() {
  const base = ev.value.base
  if (!cur.value || !base) return
  ev.value.state = 'loading'
  try {
    const fact = await call<Fact>('evidence', { report_id: cur.value.id, entry_id: base.entry_id, revision: base.revision })
    ev.value.fact = fact ?? base
    ev.value.state = 'ok'
  } catch (e) {
    ev.value.state = 'error'
    ev.value.err = errMsg(e)
  }
}
function openCurrentEntry() {
  const f = ev.value.fact ?? ev.value.base
  ev.value.open = false
  if (f) openEntryById(f.entry_id)
}
const evFields = computed(() => {
  const f = ev.value.fact
  if (!f?.fields) return []
  return FIELD_NAMES.filter((k) => f.fields[k] != null && f.fields[k] !== '')
})

const reviewLabel = (s: string | null) => (s ? tOr(`reviewState_${s}`, t('unknown')) : t('unreviewed'))
const reportStateLabel = (s: string) => tOr(`reportState_${s}`, t('unknown'))

onMounted(async () => {
  const q = route.value.query.id
  if (q) openReport(toId(q)) // 深链接：直接查指定快照，不回落到第一份
  await loadList()
  if (!q && lastId.value === null && list.value.length) openReport(list.value[0].id)
})
watch(
  () => route.value.query.id,
  (q) => {
    if (route.value.name === 'weekly' && q && !sameId(q, lastId.value)) openReport(toId(q))
  },
)
onBeforeUnmount(() => {
  alive = false
  clearTimeout(poll)
})
</script>

<template>
  <div class="page weekly">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">{{ t('weeklyTitle') }}</h1>
      </div>
    </header>

    <div class="w-layout">
      <!-- 侧栏：生成 + 往期 -->
      <aside class="w-side">
        <form class="sheet gen" @submit.prevent="generate()">
          <div class="week-nav">
            <button type="button" class="btn-icon" :aria-label="t('lastWeek')" @click="shiftWeek(-1)"><ChevronLeft :size="17" aria-hidden="true" /></button>
            <div class="week-label" aria-live="polite">
              <strong>{{ weekLabel }}</strong>
              <span class="muted">{{ fmtRange(weekStart, genEnd) }}</span>
            </div>
            <button type="button" class="btn-icon" :aria-label="t('nextWeek')" :disabled="addDays(weekStart, 7) > today()" @click="shiftWeek(1)">
              <ChevronRight :size="17" aria-hidden="true" />
            </button>
          </div>
          <div v-if="containsToday" class="seg gen-mode" role="group">
            <button type="button" :aria-pressed="mode === 'toDate'" @click="mode = 'toDate'">{{ t('weekToDate') }}</button>
            <button type="button" :aria-pressed="mode === 'full'" @click="mode = 'full'">{{ t('fullWeek') }}</button>
          </div>
          <label class="check"><input v-model="publish" type="checkbox" />{{ t('publish') }}</label>
          <button type="submit" class="btn btn-primary" :disabled="generating">
            <RefreshCw v-if="generating" :size="15" class="spin" aria-hidden="true" />
            <FileText v-else :size="15" aria-hidden="true" />{{ t('makeReport') }}
          </button>
          <p v-if="generating" class="muted gen-note" role="status">{{ t('reportGenerating') }}</p>
          <p v-if="genErr" class="notice notice-err gen-note" role="alert">
            <span class="grow"><strong>{{ t('reportFailed') }}</strong><br />{{ genErr }}</span>
          </p>
        </form>

        <section class="past">
          <h2 class="sec-title">{{ t('reportsList') }}</h2>
          <LoadState v-if="listState !== 'ok'" :state="listState" :error="listErr" @retry="loadList" />
          <p v-else-if="!list.length" class="muted past-empty">—</p>
          <ul v-else class="past-list">
            <li v-for="r in list" :key="r.id">
              <button type="button" class="past-item" :class="{ on: sameId(cur?.id, r.id) }" :aria-current="sameId(cur?.id, r.id) ? 'true' : undefined" @click="pick(r.id)">
                <span class="past-range">{{ fmtRange(r.start, r.end) }}</span>
                <span class="past-meta">
                  <span>{{ t('reportVersion', { n: r.version }) }}</span>
                  <span v-if="r.state" class="chip" :class="{ 'chip-leaf': !!r.published_at }">{{ reportStateLabel(r.state) }}</span>
                  <span v-if="r.stale" class="chip chip-ochre">{{ t('stale') }}</span>
                </span>
              </button>
            </li>
          </ul>
        </section>
      </aside>

      <!-- 正文 -->
      <section class="w-main" aria-live="polite">
        <LoadState v-if="curState === 'loading' || curState === 'error'" :state="curState" :error="curErr" lines @retry="lastId !== null && openReport(lastId)" />

        <div v-else-if="!cur" class="sheet empty w-empty">
          <Botanical kind="ginkgo" :width="96" animate />
          <p>{{ t('emptyReport') }}</p>
        </div>

        <article v-else :key="String(cur.id)" class="sheet report">
          <header class="rp-head">
            <h2 class="rp-title">{{ fmtRange(cur.start, cur.end) }}</h2>
            <p class="rp-meta">
              <span>{{ t('reportVersion', { n: cur.version }) }}</span>
              <span v-if="cur.state" :class="{ 'rp-pending': PENDING_STATES.has(cur.state) }">{{ reportStateLabel(cur.state) }}</span>
              <span v-if="cur.summarized">{{ t('summarized') }}</span>
              <span v-if="cur.as_of">{{ t('asOf') }} {{ fmtDateTime(cur.as_of) }}</span>
              <span v-if="cur.published_at">{{ t('publishedAt') }} {{ fmtDateTime(cur.published_at) }}</span>
            </p>
            <div class="rp-actions">
              <button v-if="cur.state === 'draft'" type="button" class="btn btn-sm btn-primary" :disabled="!canPublish || publishing" @click="publishCurrent">
                <Send :size="13" aria-hidden="true" />{{ t('publishSnapshot') }}
              </button>
              <div class="rp-export" role="group" :aria-label="t('exportReport')">
                <Download :size="14" class="rp-export-ico" aria-hidden="true" />
                <span class="rp-export-label">{{ t('exportReport') }}</span>
                <button
                  v-for="f in EXPORT_FMTS"
                  :key="f"
                  type="button"
                  class="btn btn-sm rp-export-btn"
                  :disabled="!!exporting"
                  :aria-label="`${t('exportReport')} ${f.toUpperCase()}`"
                  @click="exportReport(f)"
                >
                  <RefreshCw v-if="exporting === f" :size="12" class="spin" aria-hidden="true" />{{ f.toUpperCase() }}
                </button>
              </div>
            </div>
          </header>

          <div v-if="cur.stale" class="notice notice-warn rp-block">
            <TriangleAlert :size="16" aria-hidden="true" />
            <span class="grow">{{ t('staleHint') }}</span>
            <button type="button" class="btn btn-sm" :disabled="generating" @click="generate(cur.start, cur.end)">
              <RefreshCw :size="13" :class="{ spin: generating }" aria-hidden="true" />{{ t('makeReport') }}
            </button>
          </div>

          <section v-if="diffParts.length" class="rp-block rp-diff">
            <h3 class="rp-h3">{{ t('revisionDiff') }}</h3>
            <div class="diff-row">
              <details v-for="p in diffParts" :key="p.k" class="diff-part" :class="p.k">
                <summary>
                  <span class="diff-n">{{ p.n }}</span>{{ t(DIFF_KEY[p.k]) }}
                </summary>
                <ul v-if="p.items.length">
                  <li v-for="(it, i) in p.items" :key="i">{{ diffItemText(it) }}</li>
                </ul>
              </details>
            </div>
          </section>

          <div class="seg rp-scope" role="tablist" :aria-label="t('period')">
            <button type="button" role="tab" :aria-selected="scopeName === 'period'" @click="scopeName = 'period'; filter = null">
              {{ t('period') }}
              <span v-if="cur.view?.period" class="muted scope-range">{{ fmtRange(cur.view.period.start, cur.view.period.end) }}</span>
            </button>
            <button type="button" role="tab" :aria-selected="scopeName === 'cumulative'" @click="scopeName = 'cumulative'; filter = null">
              {{ t('cumulative') }}
              <span v-if="cur.view?.cumulative" class="muted scope-range">{{ fmtRange(cur.view.cumulative.start, cur.view.cumulative.end) }}</span>
            </button>
          </div>

          <template v-if="scope">
            <dl :key="`ledger-${scopeName}`" class="ledger">
              <div v-for="(l, li) in ledger" :key="l.key" class="lg" :class="{ warn: l.warn && l.v > 0 }" :style="{ '--i': li }">
                <dt>{{ t(l.key) }}</dt>
                <dd>
                  <button
                    v-if="l.v > 0"
                    type="button"
                    class="lg-num lg-btn"
                    :aria-pressed="l.f ? filter?.kind === l.f : undefined"
                    :aria-label="`${t(l.key)} ${l.v}`"
                    @click="showSources(l.f)"
                  >
                    {{ l.v }}
                  </button>
                  <span v-else class="lg-num">{{ l.v }}</span>
                </dd>
              </div>
            </dl>

            <div :key="`charts-${scopeName}`" class="charts">
              <section v-if="statusRows.length" class="chart chart-wide">
                <h3 class="rp-h3">{{ t('status') }}</h3>
                <div class="stack-bar" role="group" :aria-label="t('status')">
                  <button
                    v-for="(s, si) in statusRows"
                    :key="s.key"
                    type="button"
                    class="seg-part"
                    :class="`p-${statusClass(s.key)}`"
                    :style="{ flexGrow: s.pct, '--i': si }"
                    :aria-pressed="filter?.kind === 'status' && filter.key === s.key"
                    :aria-label="`${statusKey(s.key) ? t(statusKey(s.key)) : s.key} ${s.count}`"
                    @click="setFilter('status', s.key)"
                  />
                </div>
                <ul class="legend">
                  <li v-for="s in statusRows" :key="s.key">
                    <button type="button" class="legend-item" :aria-pressed="filter?.kind === 'status' && filter.key === s.key" @click="setFilter('status', s.key)">
                      <StatusChip :status="s.key" /><span class="lg-count">{{ s.count }}</span>
                    </button>
                  </li>
                </ul>
              </section>

              <section v-if="catRows.length" class="chart">
                <h3 class="rp-h3">{{ t('category') }}</h3>
                <BarList :rows="catRows" :active="filter?.kind === 'category' ? filter.key : null" @pick="setFilter('category', $event)" />
              </section>

              <section v-if="tagRows.length" class="chart">
                <h3 class="rp-h3">{{ t('tags') }}</h3>
                <div class="tag-cloud">
                  <button
                    v-for="tg in tagRows"
                    :key="tg.key"
                    type="button"
                    class="tag-btn"
                    :aria-pressed="filter?.kind === 'tag' && filter.key === tg.key"
                    @click="setFilter('tag', tg.key)"
                  >
                    #{{ tg.key }} <span>{{ tg.count }}</span>
                  </button>
                </div>
              </section>

              <section v-if="yearRows.length > 1 || (scopeName === 'cumulative' && yearRows.length)" class="chart">
                <h3 class="rp-h3">{{ t('byYear') }}</h3>
                <BarList :rows="yearRows" tone="ink" :active="filter?.kind === 'year' ? filter.key : null" @pick="setFilter('year', $event)" />
              </section>
            </div>

            <section v-if="cur.quotes?.length || conclusions.length || summaryBusy || summaryFailed" class="rp-block quotes">
              <h3 class="rp-h3"><Quote :size="15" aria-hidden="true" />{{ t('summaryTitle') }}</h3>
              <p v-if="summaryBusy || summaryFailed" class="muted sum-note" role="status">
                <template v-if="summaryBusy"><RefreshCw v-if="!pollGaveUp" :size="13" class="spin" aria-hidden="true" />{{ t('summaryPending') }}</template>
                <template v-else><TriangleAlert :size="13" aria-hidden="true" />{{ t('failure') }}</template>
                <button v-if="summaryFailed || pollGaveUp" type="button" class="btn btn-sm" :disabled="retrying" @click="retrySummary">
                  <RefreshCw :size="13" :class="{ spin: retrying }" aria-hidden="true" />{{ t('retrySummary') }}
                </button>
              </p>
              <ol v-if="!cur.quotes?.length" class="quote-list">
                <li v-for="c in conclusions" :key="`${c.entry_id}:${c.revision}`">
                  <button type="button" class="quote quote-link" @click="openConclusion(c)">
                    <span class="q-text">{{ c.quote }}</span>
                    <span class="q-src">{{ fmtDay(c.day) }} · {{ t('openEvidence') }}</span>
                  </button>
                </li>
              </ol>
              <ol v-else class="quote-list">
                <li v-for="q in cur.quotes" :key="q.id">
                  <button v-if="findFact(q.id)" type="button" class="quote quote-link" @click="openEvidence(findFact(q.id)!)">
                    <span class="q-text">{{ q.quote }}</span>
                    <span class="q-src">{{ fmtDay(findFact(q.id)!.day) }} · {{ t('openEvidence') }}</span>
                  </button>
                  <p v-else class="quote"><span class="q-text">{{ q.quote }}</span></p>
                </li>
              </ol>
            </section>

            <section ref="factsEl" class="rp-block facts" :aria-label="t('factsTitle')">
              <div class="facts-head">
                <h3 class="rp-h3">{{ t('factsTitle') }} <span class="count muted">{{ shownFacts.length }}</span></h3>
                <button v-if="filter" type="button" class="chip chip-leaf filter-chip" @click="filter = null">
                  {{ filterLabel }} <X :size="12" aria-hidden="true" /><span class="sr-only">{{ t('clearFilters') }}</span>
                </button>
              </div>
              <p v-if="!shownFacts.length" class="muted">{{ t('noFacts') }}</p>
              <div :key="`${scopeName}|${filterKey}`" class="fact-groups">
              <div v-for="g in factGroups" :key="g.status || 'other'" class="fact-group" :class="`g-${statusClass(g.status)}`">
                <h4 class="fg-title">
                  <StatusChip v-if="g.status" :status="g.status" />
                  <span v-else class="st st-unknown">{{ t('unknown') }}</span>
                  <span class="muted">{{ g.items.length }}</span>
                </h4>
                <ul class="fact-list">
                  <li v-for="f in g.items" :key="`${f.entry_id}:${f.revision}`">
                    <button type="button" class="fact" :class="{ disputed: isDisputed(f) }" @click="openEvidence(f)">
                      <span class="fact-day">{{ fmtDay(f.day) }}</span>
                      <span class="fact-body">
                        <span class="fact-title">{{ fieldText(f.fields?.title) || excerpt(f.text, 70) }}</span>
                        <span class="fact-meta">
                          <span v-if="f.fields?.category" class="chip">{{ fieldText(f.fields.category) }}</span>
                          <span v-if="isUnreviewed(f)" class="chip chip-ochre">{{ reviewLabel(f.review_state) }}</span>
                          <span v-if="isDisputed(f)" class="chip chip-seal">
                            <TriangleAlert :size="11" aria-hidden="true" />{{ t('disputed') }} · {{ f.disputed_fields.map((x) => t(x)).join('、') }}
                          </span>
                          <span class="muted rev">{{ t('revision') }} {{ f.revision }}</span>
                        </span>
                      </span>
                      <Bookmark v-if="f.best" :size="14" class="fact-best" :aria-label="t('bestBadge')" />
                    </button>
                  </li>
                </ul>
              </div>
              </div>
            </section>
          </template>
        </article>
      </section>
    </div>

    <Modal :open="ev.open" :title="t('openEvidence')" wide @close="ev.open = false">
      <LoadState v-if="ev.state !== 'ok'" :state="ev.state" :error="ev.err" lines @retry="fetchEvidence" />
      <template v-else-if="ev.fact">
        <div class="ev-head">
          <span class="ev-day">{{ fmtDay(ev.fact.day, true) }}</span>
          <span class="chip">{{ t('revision') }} {{ ev.fact.revision }}</span>
          <span v-if="ev.fact.best" class="chip chip-seal"><Bookmark :size="11" aria-hidden="true" />{{ t('bestBadge') }}</span>
          <span class="chip" :class="{ 'chip-ochre': isUnreviewed(ev.fact) }">{{ reviewLabel(ev.fact.review_state) }}</span>
        </div>
        <blockquote class="ev-text">{{ ev.fact.text }}</blockquote>
        <dl v-if="evFields.length" class="ev-fields">
          <div v-for="k in evFields" :key="k" class="ev-row" :class="{ disputed: ev.fact.disputed_fields?.includes(k) }">
            <dt>{{ t(k) }}<TriangleAlert v-if="ev.fact.disputed_fields?.includes(k)" :size="12" :aria-label="t('disputed')" /></dt>
            <dd>
              <StatusChip v-if="k === 'status'" :status="ev.fact.fields[k]" />
              <template v-else>{{ fieldText(ev.fact.fields[k]) }}</template>
            </dd>
          </div>
        </dl>
        <section v-if="ev.fact.evidence != null && ev.fact.evidence !== ''" class="ev-evidence">
          <h3 class="rp-h3">{{ t('evidence') }}</h3>
          <JsonView v-if="typeof ev.fact.evidence === 'object'" :value="ev.fact.evidence" />
          <p v-else>{{ fieldText(ev.fact.evidence) }}</p>
        </section>
        <p v-if="ev.fact.analysis_id" class="muted ev-aid">{{ ev.fact.analysis_id }}</p>
      </template>
      <template #foot>
        <button type="button" class="btn" @click="openCurrentEntry"><Maximize2 :size="14" aria-hidden="true" />{{ t('openCurrentEntry') }}</button>
        <button type="button" class="btn btn-primary" @click="ev.open = false">{{ t('close') }}</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.w-layout {
  display: grid;
  grid-template-columns: 292px minmax(0, 1fr);
  gap: 32px;
  align-items: start;
}
.w-side {
  position: sticky;
  top: 24px;
  display: grid;
  gap: 28px;
}
.gen {
  display: grid;
  gap: 14px;
  padding: 16px 18px 18px;
}
.week-nav {
  display: flex;
  align-items: center;
  gap: 4px;
}
.week-label {
  flex: 1;
  display: grid;
  text-align: center;
  line-height: 1.4;
  /* 中文日期只在“–”两侧空格处换行，避免末尾“日”单独成行 */
  word-break: keep-all;
  overflow-wrap: anywhere;
}
.week-label strong {
  font-family: var(--font-serif);
  font-size: 16px;
}
.week-label .muted {
  font-size: 12.5px;
}
.gen-mode {
  width: 100%;
}
.gen-mode button {
  flex: 1;
  justify-content: center;
}
.gen-note {
  font-size: 13px;
}
.past .sec-title {
  font-size: 16px;
  margin-bottom: 8px;
}
.past-empty {
  padding: 6px 2px;
}
.past-list {
  display: grid;
  gap: 2px;
  max-height: 46vh;
  overflow: auto;
}
.past-item {
  display: grid;
  gap: 2px;
  width: 100%;
  padding: 9px 12px;
  border: 0;
  border-left: 2px solid transparent;
  border-radius: 0 6px 6px 0;
  background: transparent;
  text-align: left;
}
.past-item:hover {
  background: rgba(251, 248, 241, 0.7);
}
.past-item.on {
  background: var(--paper);
  border-left-color: var(--seal);
}
.past-range {
  font-family: var(--font-serif);
  font-size: 14.5px;
}
.past-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  font-size: 12px;
  color: var(--ink-3);
}
.past-meta .chip {
  font-size: 11.5px;
  line-height: 17px;
}

.w-empty {
  padding: 72px 20px;
}

.report {
  padding: 34px 40px 40px;
}
.rp-title {
  font-family: var(--font-serif);
  font-size: 28px;
  letter-spacing: 0.04em;
  word-break: keep-all;
  overflow-wrap: anywhere;
}
/* 版本、状态、时间合成一行细字，不再拆成一排小标签 */
.rp-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  margin-top: 8px;
  font-size: 13px;
  color: var(--ink-3);
}
.rp-meta > span + span::before {
  content: '·';
  margin: 0 8px;
  color: var(--line-strong);
}
.rp-pending {
  color: var(--ochre);
  font-weight: 600;
}
.rp-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 16px;
  margin-top: 14px;
}
.rp-export {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}
.rp-export-ico {
  color: var(--ink-3);
}
.rp-export-label {
  margin-right: 2px;
  font-size: 13px;
  color: var(--ink-2);
}
.rp-export-btn {
  min-width: 52px;
  font: 600 12px var(--font-mono);
  letter-spacing: 0.04em;
}
.rp-head {
  padding-bottom: 20px;
  border-bottom: 2px solid var(--ink);
  position: relative;
}
.rp-head::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: -6px;
  height: 1px;
  background: var(--ink);
}
.rp-block {
  margin-top: 22px;
}
.rp-h3 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 10px;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: var(--ink-2);
}
.diff-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.diff-part {
  min-width: 140px;
  padding: 8px 12px;
  border: 1px solid var(--rule);
  border-radius: var(--r);
  background: #fffdf8;
  font-size: 13.5px;
}
.diff-part summary {
  cursor: pointer;
}
.diff-n {
  font: 600 18px var(--font-num);
  margin-right: 6px;
}
.added .diff-n {
  color: var(--leaf);
}
.removed .diff-n {
  color: var(--danger);
}
.changed .diff-n {
  color: var(--ochre);
}
.diff-part ul {
  margin-top: 6px;
  display: grid;
  gap: 3px;
  color: var(--ink-2);
}
.rp-scope {
  margin-top: 26px;
}
.scope-range {
  font-size: 12px;
}

.ledger {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  margin: 22px 0 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.lg {
  display: flex;
  flex-direction: column-reverse;
  gap: 2px;
  min-width: 0;
  padding: 14px 10px 12px;
  animation: rise 0.36s var(--ease) backwards;
  animation-delay: calc(var(--i, 0) * 40ms);
}
@keyframes rise {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
}
.lg + .lg {
  border-left: 1px solid var(--rule);
}
.lg dt {
  font-size: 12px;
  color: var(--ink-3);
  line-height: 1.35;
  overflow-wrap: anywhere;
}
.lg dd {
  margin: 0;
}
.lg-num {
  font: 400 30px/1.1 var(--font-num);
  font-variant-numeric: lining-nums tabular-nums;
  color: var(--ink);
}
.lg.warn .lg-num {
  color: var(--ochre);
}
.lg-btn {
  padding: 0 4px;
  margin-left: -4px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  text-decoration: underline dotted 1px;
  text-underline-offset: 5px;
}
.lg-btn:hover,
.lg-btn[aria-pressed='true'] {
  background: var(--paper-3);
}

.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 26px 32px;
  margin-top: 26px;
}
.chart-wide {
  grid-column: 1 / -1;
}
.stack-bar {
  display: flex;
  gap: 2px;
  height: 14px;
}
.seg-part {
  flex-basis: 0;
  min-width: 8px;
  padding: 0;
  border: 0;
  border-radius: 2px;
  transition: filter 0.15s, transform 0.15s;
  /* 依次铺开，读得出“各状态占多少” */
  transform-origin: left;
  animation: seg-in 0.5s var(--ease) backwards;
  animation-delay: calc(120ms + var(--i, 0) * 90ms);
}
@keyframes seg-in {
  from {
    transform: scaleX(0);
  }
}
.seg-part:hover {
  transform: scaleY(1.25);
}
.seg-part[aria-pressed='true'] {
  outline: 2px solid var(--ink);
  outline-offset: 2px;
}
.p-done {
  background: var(--leaf);
}
.p-partial {
  background: #c49a37;
}
.p-plan {
  background: repeating-linear-gradient(135deg, var(--slate) 0 3px, #9fb4c1 3px 6px);
}
.p-unknown {
  background: #c7bfb0;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin-top: 10px;
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 4px;
  border: 0;
  border-radius: 999px;
  background: transparent;
}
.legend-item[aria-pressed='true'] {
  outline: 1.5px solid var(--ink-3);
}
.lg-count {
  font: 600 14px var(--font-num);
}
.tag-cloud {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.tag-btn {
  padding: 2px 10px;
  border: 1px solid var(--rule);
  border-radius: 999px;
  background: #fffdf8;
  color: var(--leaf);
  font-size: 13px;
}
.tag-btn span {
  color: var(--ink-3);
  font-family: var(--font-num);
  margin-left: 2px;
}
.tag-btn:hover {
  border-color: var(--leaf-2);
}
.tag-btn[aria-pressed='true'] {
  background: var(--leaf-soft);
  border-color: var(--leaf);
}

.quotes {
  margin-top: 32px;
  padding-top: 22px;
  border-top: 1px dashed var(--line);
}
.quote-list {
  display: grid;
  gap: 10px;
}
.sum-note {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13px;
}
.quote {
  display: grid;
  gap: 4px;
  width: 100%;
  padding: 10px 16px;
  border: 0;
  border-left: 3px solid var(--leaf-2);
  background: #f7f5ec;
  text-align: left;
}
.quote-link:hover {
  background: var(--leaf-soft);
}
.q-text {
  font-family: var(--font-serif);
  font-size: 15.5px;
  line-height: 1.85;
}
.q-src {
  font-size: 12.5px;
  color: var(--leaf);
}

.facts {
  margin-top: 32px;
  padding-top: 22px;
  border-top: 1px dashed var(--line);
  scroll-margin-top: 20px;
}
.facts-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.filter-chip {
  cursor: pointer;
}
.fact-groups {
  animation: rise 0.3s var(--ease);
}
.fact-group + .fact-group {
  margin-top: 18px;
}
.fg-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 500;
}
.fact-list {
  display: grid;
}
.fact {
  display: grid;
  grid-template-columns: 4.6em minmax(0, 1fr) auto;
  gap: 12px;
  align-items: start;
  width: 100%;
  padding: 10px 8px;
  border: 0;
  border-bottom: 1px solid var(--rule);
  background: transparent;
  text-align: left;
}
.fact:hover {
  background: var(--paper-2);
}
.fact-day {
  font-size: 13px;
  color: var(--ink-3);
  padding-top: 2px;
}
.fact-body {
  display: grid;
  gap: 4px;
  min-width: 0;
}
.fact-title {
  font-family: var(--font-serif);
  font-size: 15px;
  overflow-wrap: anywhere;
}
.g-plan .fact-title {
  color: var(--slate);
}
.g-plan .fact-title::before {
  content: '○ ';
}
.g-done .fact-title::before {
  content: '✓ ';
  color: var(--leaf);
}
.fact.disputed .fact-title {
  text-decoration: underline wavy rgba(166, 63, 43, 0.55) 1px;
  text-underline-offset: 4px;
}
.fact-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.rev {
  font-size: 12px;
}
.fact-best {
  color: var(--seal);
  margin-top: 4px;
}

.ev-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.ev-day {
  font-family: var(--font-serif);
  color: var(--ink-2);
}
.ev-text {
  margin: 14px 0 18px;
  padding: 4px 0 4px 16px;
  border-left: 3px solid var(--margin-red);
  font-family: var(--font-serif);
  font-size: 17px;
  line-height: 1.95;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ev-fields {
  margin: 0 0 18px;
}
.ev-row {
  display: grid;
  grid-template-columns: 6.5em 1fr;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px solid var(--rule);
}
.ev-row dt {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  color: var(--ink-3);
}
.ev-row dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.ev-row.disputed {
  background: var(--seal-soft);
}
.ev-row.disputed dt {
  color: var(--seal-ink);
}
.ev-evidence {
  padding: 12px 14px;
  background: var(--paper-2);
  border-radius: var(--r);
}
.ev-aid {
  margin-top: 12px;
  font-family: var(--font-mono);
  font-size: 12px;
}

@media (max-width: 1080px) {
  .ledger {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
  .lg:nth-child(5) {
    border-left: 0;
  }
  .lg:nth-child(n + 5) {
    border-top: 1px solid var(--rule);
  }
}
@media (max-width: 960px) {
  .w-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  /* 窄屏先读报告，生成与往期放在后面 */
  .w-side {
    position: static;
    order: 2;
  }
  .past-list {
    max-height: 220px;
  }
}
@media (max-width: 760px) {
  .report {
    padding: 22px 16px 26px;
  }
  .rp-title {
    font-size: 22px;
  }
  .rp-export {
    margin-left: 0;
    flex-wrap: wrap;
  }
  .charts {
    grid-template-columns: minmax(0, 1fr);
  }
  .ledger {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .lg:nth-child(n) {
    border-left: 0;
    border-top: 0;
  }
  .lg-num {
    font-size: 24px;
  }
  .fact {
    grid-template-columns: 1fr auto;
  }
  .fact-day {
    grid-column: 1 / -1;
    padding: 0;
  }
  .rp-scope {
    display: flex;
  }
  .rp-scope button {
    flex: 1;
    flex-direction: column;
    gap: 0;
  }
}
</style>
