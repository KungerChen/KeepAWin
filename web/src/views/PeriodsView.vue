<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Bookmark, ChevronLeft, ChevronRight, FileText, Maximize2, RefreshCw, TriangleAlert } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import LoadState from '../components/LoadState.vue'
import Modal from '../components/Modal.vue'
import StatusChip from '../components/StatusChip.vue'
import ReportPage from './periods/ReportPage.vue'
import { t, tOr } from '../i18n'
import { call, download, errMsg } from '../api'
import { ask, openEntryById, toast, today } from '../store'
import { go, route, type RouteName } from '../router'
import type { Id } from '../types'
import { fieldText, fmtDay, fmtRange, isDay, tagList } from '../util'
import {
  KINDS,
  isKind,
  isPeriodic,
  metaTitle,
  periodEnd,
  periodName,
  periodStart,
  sameId,
  shiftStart,
  toId,
  versionKey,
  type EvidenceReq,
  type ExportFmt,
  type Kind,
  type PFact,
  type PeriodMeta,
  type PeriodReport,
} from './periods/model'

/** 路由名由主框架注册；此处不依赖 RouteName 是否已扩展 */
const HERE = 'periods'
const asRoute = (n: string) => n as RouteName
let alive = true

/* ───── 档案索引 ───── */
const list = ref<PeriodMeta[]>([])
const listState = ref<'loading' | 'ok' | 'error'>('loading')
const listErr = ref('')

async function loadList() {
  if (listState.value !== 'ok') listState.value = 'loading'
  try {
    const r = (await call<PeriodMeta[]>('periods', {})) ?? []
    list.value = r.slice().sort((a, b) => (b.end || '').localeCompare(a.end || '') || (b.version ?? 0) - (a.version ?? 0))
    listState.value = 'ok'
  } catch (e) {
    listState.value = 'error'
    listErr.value = errMsg(e)
  }
}

interface ProjectOpt {
  id: Id
  name: string
  count: number
}
const projects = ref<ProjectOpt[]>([])
const projState = ref<'loading' | 'ok' | 'error'>('loading')
async function loadProjects() {
  projState.value = 'loading'
  try {
    projects.value = (await call<{ projects: ProjectOpt[] }>('projects', {}))?.projects ?? []
    projState.value = 'ok'
  } catch {
    projState.value = 'error'
  }
}
const projectName = (id: unknown) => projects.value.find((p) => sameId(p.id, id))?.name ?? ''
const titleOf = (r: PeriodMeta) => metaTitle(r, projectName(r.project_id))
/**
 * 实际统计截止日。start/end 是完整的日历窗口（年报 end 恒为 12-31），as_of 才是真实截止；
 * 选择器、匹配、重新生成都按它来（period_generate 的截止参数仍叫 end）。缺 as_of 的旧存档退回 end。
 */
const cutoffOf = (r: PeriodMeta) => (isDay(r.as_of?.slice(0, 10)) ? r.as_of.slice(0, 10) : r.end)

/* ───── 取景：周期类型与日期 ───── */
const kind = ref<Kind>('month')
const end = ref(today())
const cStart = ref('')
const pId = ref('')
const pStart = ref('')
/** 翻页方向，仅用于转场：1 下一期，-1 上一期，0 其他 */
const dir = ref(0)

const periodic = computed(() => isPeriodic(kind.value))
const pStartDay = computed(() => (isPeriodic(kind.value) && isDay(end.value) ? periodStart(kind.value, end.value) : ''))
const periodLabel = computed(() => (isPeriodic(kind.value) && pStartDay.value ? periodName(kind.value, pStartDay.value) : ''))
const canNext = computed(() => isPeriodic(kind.value) && isDay(end.value) && shiftStart(kind.value, end.value, 1) <= today())

const selErr = computed(() => {
  if (!isDay(end.value)) return t('peNeedDate')
  if (end.value > today()) return t('peFutureDate')
  if (kind.value === 'custom' && (!isDay(cStart.value) || cStart.value > end.value)) return t('peBadRange')
  if (kind.value === 'project' && !pId.value) return t('pePickProject')
  if (kind.value === 'project' && pStart.value && pStart.value > end.value) return t('peBadRange')
  return ''
})

function setKind(k: Kind) {
  if (k === kind.value) return
  if (k === 'custom' && !isDay(cStart.value)) cStart.value = periodStart('month', isDay(end.value) ? end.value : today())
  if (k === 'project' && !pId.value && projects.value.length) pId.value = String(projects.value[0].id)
  dir.value = 0
  kind.value = k
}
function kindKeys(e: KeyboardEvent) {
  const i = KINDS.indexOf(kind.value)
  const n = KINDS.length
  const next = ({ ArrowLeft: (i - 1 + n) % n, ArrowRight: (i + 1) % n, Home: 0, End: n - 1 } as Record<string, number>)[e.key]
  if (next === undefined) return
  e.preventDefault()
  setKind(KINDS[next])
  nextTick(() => document.getElementById(`pe-tab-${KINDS[next]}`)?.focus())
}
function shift(n: number) {
  if (!isPeriodic(kind.value) || !isDay(end.value)) return
  const s = shiftStart(kind.value, end.value, n)
  if (s > today()) return
  const e = periodEnd(kind.value, s)
  dir.value = n
  end.value = e > today() ? today() : e
}

/* ───── 当前选择对应的存档 ───── */
function matches(r: PeriodMeta): boolean {
  if (r.period !== kind.value || cutoffOf(r) !== end.value) return false
  if (isPeriodic(kind.value)) return r.start === pStartDay.value
  if (kind.value === 'custom') return r.start === cStart.value
  if (kind.value === 'project') return sameId(r.project_id, pId.value) && (!pStart.value || r.start === pStart.value)
  return true
}
const matchesSel = computed(() => (selErr.value ? [] : list.value.filter(matches).sort((a, b) => b.version - a.version)))
/** 同一周期 / 项目在其他截止日的存档 */
const nearby = computed(() => {
  if (selErr.value) return []
  const seen = new Set<string>()
  return list.value
    .filter((r) => {
      if (r.period !== kind.value || matches(r)) return false
      if (isPeriodic(kind.value)) return r.start === pStartDay.value
      if (kind.value === 'custom') return r.start === cStart.value
      if (kind.value === 'project') return sameId(r.project_id, pId.value)
      return true
    })
    .filter((r) => {
      // 同一日历窗口的不同截止日要分开列出
      const k = `${versionKey(r)}|${cutoffOf(r)}`
      if (seen.has(k)) return false
      seen.add(k)
      return true
    })
    .slice(0, 8)
})

const selTitle = computed(() => {
  if (periodic.value) return periodLabel.value
  if (kind.value === 'custom') return isDay(cStart.value) && isDay(end.value) ? fmtRange(cStart.value, end.value) : t('peKind_custom')
  if (kind.value === 'project') return projectName(pId.value) || t('peKind_project')
  return t('peKind_cumulative')
})
const selRange = computed(() => {
  if (!isDay(end.value)) return ''
  if (periodic.value) return fmtRange(pStartDay.value, end.value)
  if (kind.value === 'custom') return ''
  if (kind.value === 'project' && isDay(pStart.value)) return fmtRange(pStart.value, end.value)
  return t('peUntil', { day: fmtDay(end.value, true) })
})

/* ───── 当前快照 ───── */
const cur = ref<PeriodReport | null>(null)
const curState = ref<'idle' | 'loading' | 'error'>('idle')
const curErr = ref('')
const lastId = ref<Id | null>(null)
/** 正在打开、尚未返回的存档元数据 */
const pending = ref<PeriodMeta | null>(null)

async function openReport(id: Id) {
  lastId.value = id
  curState.value = 'loading'
  try {
    const r = await call<PeriodReport>('period_report', { report_id: id })
    if (!alive || !sameId(lastId.value, id)) return
    if (!r || r.id == null) throw new Error()
    show(r)
  } catch (e) {
    if (!alive || !sameId(lastId.value, id)) return
    pending.value = null
    curState.value = 'error'
    curErr.value = errMsg(e)
  }
}
function show(r: PeriodReport) {
  pending.value = null
  cur.value = r
  lastId.value = r.id
  curState.value = 'idle'
  applySelection(r)
  syncUrl(r.id)
}
function openMeta(m: PeriodMeta, d = 0) {
  if (cur.value && sameId(cur.value.id, m.id)) return
  dir.value = d
  pending.value = m
  applySelection(m)
  openReport(m.id)
}
/** 打开某份存档后，取景条随之对齐到它的类型与日期 */
function applySelection(r: PeriodMeta) {
  if (!isKind(r.period)) return
  kind.value = r.period
  if (isDay(cutoffOf(r))) end.value = cutoffOf(r)
  if (r.period === 'custom') cStart.value = r.start
  if (r.period === 'project') {
    pId.value = r.project_id != null ? String(r.project_id) : ''
    if (pStart.value !== r.start) pStart.value = ''
  }
}
function blank() {
  lastId.value = null
  pending.value = null
  cur.value = null
  curState.value = 'idle'
  syncUrl(null)
}
/** 取景变化：已有同选择的存档就翻到它（最新版），没有就留一张空页 */
function autoOpen() {
  if (listState.value !== 'ok') return
  if (cur.value && matches(cur.value)) return
  if (pending.value && matches(pending.value)) return
  const m = matchesSel.value[0]
  if (m) openMeta(m, dir.value)
  else blank()
}
watch(() => [kind.value, end.value, cStart.value, pId.value, pStart.value].join('|'), autoOpen)

/** 深链 /#/periods?id=1；切换快照时同步地址，刷新仍落到同一快照 */
function syncUrl(id: Id | null) {
  if ((route.value.name as string) !== HERE) return
  const query = { ...route.value.query }
  if (id == null) delete query.id
  else query.id = String(id)
  if (query.id === route.value.query.id) return
  const qs = new URLSearchParams(query).toString()
  history.replaceState(null, '', `#/${HERE}${qs ? `?${qs}` : ''}`)
  route.value = { name: asRoute(HERE), query }
}

/* ───── 版本 / 发布 / 导出 / 年度回放 ───── */
const versions = computed<PeriodMeta[]>(() => {
  const c = cur.value
  if (!c) return []
  const k = versionKey(c)
  const m = new Map<string, PeriodMeta>()
  for (const r of list.value) if (versionKey(r) === k) m.set(String(r.id), r)
  m.set(String(c.id), c)
  return [...m.values()].sort((a, b) => a.version - b.version)
})
const canPublish = computed(() => {
  const c = cur.value
  return !!c && c.state === 'draft' && !c.stale && !versions.value.some((v) => v.version > c.version)
})
const curTitle = computed(() => (cur.value ? titleOf(cur.value) : ''))

const publishing = ref(false)
async function publishCur() {
  const c = cur.value
  if (!c || !canPublish.value || publishing.value) return
  const ok = await ask({ title: t('pePublish'), message: t('pePublishRisk'), detail: `${curTitle.value} · ${t('peVersionShort', { n: c.version })}`, confirm: t('pePublish') })
  if (!ok) return
  publishing.value = true
  try {
    const r = await call<PeriodReport>('period_publish', { report_id: c.id })
    if (sameId(lastId.value, c.id)) {
      if (r?.view) cur.value = r
      else await openReport(c.id)
    }
    toast(t('pePublishedToast'))
    loadList()
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    publishing.value = false
  }
}

const exporting = ref<ExportFmt | null>(null)
async function exportCur(fmt: ExportFmt) {
  const c = cur.value
  if (!c || exporting.value) return
  const ok = await ask({
    title: t('peExport'),
    message: t('exportRisk'),
    detail: `${curTitle.value} · ${t('peVersionShort', { n: c.version })} · ${fmt.toUpperCase()}`,
    confirm: t('confirmExport'),
    danger: true,
  })
  if (!ok) return
  exporting.value = fmt
  try {
    const name = await download('period_export', { report_id: c.id, fmt, confirmed: true }, `keepawin-${c.period}-${cutoffOf(c)}-v${c.version}.${fmt}`)
    toast(`${t('exportSuccess')} ${name}`)
  } catch (e) {
    toast(`${t('exportFailed')} ${errMsg(e)}`, 'error')
  } finally {
    exporting.value = null
  }
}

function replay() {
  if (cur.value) go(asRoute('growth'), { id: String(cur.value.id) })
}

/* ───── 生成 ───── */
const publishNow = ref(false)
const generating = ref(false)
const genErr = ref('')

function selBody(): Record<string, unknown> {
  const b: Record<string, unknown> = { period: kind.value, end: end.value }
  if (kind.value === 'custom') b.start = cStart.value
  if (kind.value === 'project') {
    b.project_id = projects.value.find((p) => String(p.id) === pId.value)?.id ?? toId(pId.value)
    if (isDay(pStart.value)) b.start = pStart.value
  }
  return b
}
/** 过期快照重新生成：沿用它自己的范围与截止日，旧版保留 */
function bodyOf(r: PeriodMeta): Record<string, unknown> {
  const b: Record<string, unknown> = { period: r.period, end: cutoffOf(r) }
  if (r.period === 'custom' || r.period === 'project') b.start = r.start
  if (r.period === 'project') b.project_id = r.project_id
  return b
}
async function generate(body = selBody(), publish = publishNow.value) {
  if (generating.value) return
  if (publish) {
    const ok = await ask({ title: t('pePublish'), message: t('pePublishRisk'), detail: selTitle.value, confirm: t('pePublish') })
    if (!ok) return
  }
  generating.value = true
  genErr.value = ''
  try {
    const r = await call<PeriodReport>('period_generate', { ...body, publish })
    if (r && r.id != null) {
      dir.value = 0
      show(r)
    }
    await loadList()
  } catch (e) {
    genErr.value = errMsg(e)
  } finally {
    generating.value = false
  }
}
function submitSel() {
  if (!selErr.value) generate()
}
function regenerate() {
  if (cur.value) generate(bodyOf(cur.value), false)
}
/** 版本印记：打开确切的那一版快照 */
function openVersion(id: Id) {
  const m = versions.value.find((v) => sameId(v.id, id))
  if (m) openMeta(m)
  else openReport(id)
}

/* ───── 证据：冻结的原版本 ───── */
const ev = ref<{ open: boolean; state: 'loading' | 'ok' | 'error'; err: string; fact: PFact | null; req: EvidenceReq | null }>({
  open: false,
  state: 'loading',
  err: '',
  fact: null,
  req: null,
})
let evSeq = 0
function openEvidence(p: { entry_id: string; revision: number; report_id?: Id; version?: number }) {
  const c = cur.value
  if (!c) return
  ev.value = {
    open: true,
    state: 'loading',
    err: '',
    fact: null,
    req: { report_id: p.report_id ?? c.id, entry_id: p.entry_id, revision: p.revision, version: p.version ?? c.version },
  }
  fetchEvidence()
}
async function fetchEvidence() {
  const req = ev.value.req
  if (!req) return
  const seq = ++evSeq
  ev.value.state = 'loading'
  try {
    const f = await call<PFact>('period_evidence', { report_id: req.report_id, entry_id: req.entry_id, revision: req.revision })
    if (seq !== evSeq) return
    if (!f) {
      ev.value.state = 'error'
      ev.value.err = t('peEvidenceMissing')
      return
    }
    ev.value.fact = f
    ev.value.state = 'ok'
  } catch (e) {
    if (seq !== evSeq) return
    ev.value.state = 'error'
    ev.value.err = errMsg(e)
  }
}
function openLiveEntry() {
  const id = ev.value.fact?.entry_id ?? ev.value.req?.entry_id
  const day = ev.value.fact?.day
  ev.value.open = false
  if (id) openEntryById(String(id), day)
}
const EV_FIELDS = ['title', 'category', 'subcategory', 'status', 'tags'] as const
const evFields = computed(() => {
  const f = ev.value.fact?.fields
  if (!f) return []
  return EV_FIELDS.filter((k) => (k === 'tags' ? tagList(f.tags).length > 0 : fieldText(f[k]) !== ''))
})
const reviewLabel = (s: string | null) => (s ? tOr(`reviewState_${s}`, s) : t('unreviewed'))

/* ───── 索引：按当前类型分组，每组展示最新版本 ───── */
const INDEX_STEP = 40
const indexLimit = ref(INDEX_STEP)
const indexGroups = computed(() => {
  const map = new Map<string, { key: string; latest: PeriodMeta; count: number }>()
  for (const r of list.value) {
    if (r.period !== kind.value) continue
    const k = versionKey(r)
    const g = map.get(k)
    if (!g) map.set(k, { key: k, latest: r, count: 1 })
    else {
      g.count++
      if (r.version > g.latest.version) g.latest = r
    }
  }
  return [...map.values()]
})
const indexShown = computed(() => indexGroups.value.slice(0, indexLimit.value))
watch(kind, () => (indexLimit.value = INDEX_STEP))
const curKey = computed(() => (cur.value ? versionKey(cur.value) : ''))
function idxKeys(e: KeyboardEvent) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
  const items = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLButtonElement>('.idx-item')]
  const i = items.indexOf(document.activeElement as HTMLButtonElement)
  if (i < 0) return
  e.preventDefault()
  items[Math.min(items.length - 1, Math.max(0, i + (e.key === 'ArrowDown' ? 1 : -1)))]?.focus()
}

/* ───── 生命周期 ───── */
onMounted(async () => {
  const q = route.value.query.id
  if (q) openReport(toId(q))
  loadProjects()
  await loadList()
  if (q || lastId.value != null || cur.value) return
  const m = matchesSel.value[0] ?? list.value[0]
  if (m) openMeta(m)
})
watch(
  () => route.value.query.id,
  (q) => {
    if ((route.value.name as string) === HERE && q && !sameId(q, lastId.value)) openReport(toId(q))
  },
)
onBeforeUnmount(() => {
  alive = false
})
</script>

<template>
  <div class="page pe-page">
    <header class="pe-head">
      <h1 tabindex="-1">{{ t('peTitle') }}</h1>
    </header>

    <div class="pe-kinds" role="tablist" :aria-label="t('peKinds')" @keydown="kindKeys">
      <button
        v-for="k in KINDS"
        :id="`pe-tab-${k}`"
        :key="k"
        type="button"
        role="tab"
        class="pe-kind"
        :aria-selected="kind === k"
        :tabindex="kind === k ? 0 : -1"
        aria-controls="pe-panel"
        @click="setKind(k)"
      >
        {{ t(`peKind_${k}`) }}
      </button>
    </div>

    <div id="pe-panel" class="pe-layout" role="tabpanel" :aria-labelledby="`pe-tab-${kind}`">
      <aside class="pe-index" aria-labelledby="pe-index-h">
        <h2 id="pe-index-h" class="sec-title">
          {{ t('peIndexTitle') }}<span v-if="listState === 'ok'" class="count">{{ indexGroups.length }}</span>
        </h2>
        <LoadState v-if="listState !== 'ok'" :state="listState" :error="listErr" @retry="loadList" />
        <p v-else-if="!indexGroups.length" class="muted idx-empty">{{ t('peIndexEmpty') }}</p>
        <template v-else>
          <ol class="idx-list" @keydown="idxKeys">
            <li v-for="g in indexShown" :key="g.key">
              <button
                type="button"
                class="idx-item"
                :class="{ on: curKey === g.key }"
                :aria-current="curKey === g.key ? 'true' : undefined"
                @click="openMeta(g.latest)"
              >
                <span class="idx-title">{{ titleOf(g.latest) }}</span>
                <span class="idx-sub">{{ fmtRange(g.latest.start, g.latest.end) }}</span>
                <span class="idx-meta">
                  <span class="idx-state" :class="g.latest.state === 'published' ? 'pub' : 'draft'">
                    {{ t(g.latest.state === 'published' ? 'peStatePublished' : 'peStateDraft') }}
                  </span>
                  <span v-if="g.count > 1">{{ t('peVersionCount', { n: g.count }) }}</span>
                  <span v-if="g.latest.stale" class="idx-stale">{{ t('peStale') }}</span>
                </span>
              </button>
            </li>
          </ol>
          <button v-if="indexGroups.length > indexLimit" type="button" class="btn btn-sm btn-ghost idx-more" @click="indexLimit += INDEX_STEP">
            {{ t('peShowMore', { n: indexGroups.length - indexLimit }) }}
          </button>
        </template>
      </aside>

      <section class="pe-main">
        <form class="pe-picker" @submit.prevent="submitSel">
          <div v-if="periodic" class="pk-pager">
            <button type="button" class="btn-icon" :aria-label="t('pePrevPeriod')" :title="t('pePrevPeriod')" @click="shift(-1)">
              <ChevronLeft :size="18" aria-hidden="true" />
            </button>
            <div class="pk-label" aria-live="polite">
              <Transition name="pk-flip" mode="out-in">
                <strong :key="periodLabel">{{ periodLabel }}</strong>
              </Transition>
              <span class="muted">{{ selRange }}</span>
            </div>
            <button type="button" class="btn-icon" :aria-label="t('peNextPeriod')" :title="t('peNextPeriod')" :disabled="!canNext" @click="shift(1)">
              <ChevronRight :size="18" aria-hidden="true" />
            </button>
          </div>

          <div class="pk-fields">
            <label v-if="kind === 'project'" class="pk-field pk-project">
              <span>{{ t('peProject') }}</span>
              <select v-model="pId" class="select" :disabled="projState === 'loading'">
                <option value="" disabled>{{ projState === 'loading' ? t('peLoading') : t('pePickProject') }}</option>
                <option v-for="p in projects" :key="String(p.id)" :value="String(p.id)">{{ p.name }} · {{ p.count }}</option>
              </select>
            </label>
            <label v-if="kind === 'custom'" class="pk-field">
              <span>{{ t('peStart') }}</span>
              <input v-model="cStart" type="date" class="input" :max="end || today()" :aria-invalid="kind === 'custom' && !!selErr" />
            </label>
            <label v-if="kind === 'project'" class="pk-field">
              <span>{{ t('peStartOptional') }}</span>
              <input v-model="pStart" type="date" class="input" :max="end || today()" />
            </label>
            <label class="pk-field">
              <span>{{ t(periodic ? 'peCutoff' : 'peEnd') }}</span>
              <input v-model="end" type="date" class="input" :max="today()" :aria-invalid="!isDay(end)" />
            </label>
          </div>

          <div class="pk-go">
            <label class="check pk-check"><input v-model="publishNow" type="checkbox" />{{ t('pePublishNow') }}</label>
            <button type="submit" class="btn btn-primary btn-sm" :disabled="generating || !!selErr">
              <RefreshCw v-if="generating" :size="14" class="spin" aria-hidden="true" />
              <FileText v-else :size="14" aria-hidden="true" />{{ t(matchesSel.length ? 'peRegenerate' : 'peGenerate') }}
            </button>
          </div>
          <p v-if="projState === 'error' && kind === 'project'" class="pk-note err-text">
            {{ t('peProjectsFailed') }} <button type="button" class="link-btn" @click="loadProjects">{{ t('retry') }}</button>
          </p>
          <p v-if="generating" class="pk-note muted" role="status">{{ t('peGenerating') }}</p>
          <p v-if="genErr" class="notice notice-err pk-note" role="alert">
            <TriangleAlert :size="15" aria-hidden="true" /><span class="grow">{{ genErr }}</span>
          </p>
        </form>

        <p class="sr-only" role="status">{{ cur ? `${curTitle} ${t('peVersionShort', { n: cur.version })}` : '' }}</p>

        <div class="pe-stage" :class="{ busy: curState === 'loading' && !!cur, 'dir-next': dir > 0, 'dir-prev': dir < 0 }">
          <div v-if="curState === 'loading' && cur" class="pe-progress" aria-hidden="true" />
          <LoadState v-if="curState === 'error'" state="error" :error="curErr" @retry="lastId != null && openReport(lastId)" />
          <LoadState v-else-if="!cur && (curState === 'loading' || listState === 'loading')" state="loading" lines />

          <Transition name="pe-turn" mode="out-in">
            <ReportPage
              v-if="cur"
              :key="String(cur.id)"
              :report="cur"
              :title="curTitle"
              :versions="versions"
              :can-publish="canPublish"
              :publishing="publishing"
              :exporting="exporting"
              :generating="generating"
              @evidence="openEvidence"
              @version="openVersion"
              @publish="publishCur"
              @export="exportCur"
              @regenerate="regenerate"
              @replay="replay"
            />
            <div v-else-if="curState === 'idle' && listState === 'ok'" key="blank" class="sheet pe-blank">
              <p class="blank-kicker">{{ t(`peKind_${kind}`) }}</p>
              <h2 class="blank-title">{{ selTitle }}</h2>
              <p v-if="selRange" class="muted">{{ selRange }}</p>
              <Botanical kind="sprig" :width="64" animate class="blank-leaf" />
              <p class="blank-text">{{ selErr || t('peBlank') }}</p>
              <div v-if="nearby.length" class="blank-near">
                <p class="muted">{{ t('peNearby') }}</p>
                <ul>
                  <li v-for="r in nearby" :key="String(r.id)">
                    <button type="button" class="chip near-chip" @click="openMeta(r)">{{ t('peUntil', { day: fmtDay(cutoffOf(r), true) }) }}</button>
                  </li>
                </ul>
              </div>
            </div>
          </Transition>
        </div>
      </section>
    </div>

    <Modal :open="ev.open" :title="t('peEvidenceTitle')" wide @close="ev.open = false">
      <LoadState v-if="ev.state !== 'ok'" :state="ev.state" :error="ev.err" lines @retry="fetchEvidence" />
      <template v-else-if="ev.fact && ev.req">
        <div class="ev-head">
          <span class="ev-day">{{ fmtDay(ev.fact.day, true) }}</span>
          <span class="chip chip-seal">{{ t('peFrozenIn', { n: ev.req.version }) }}</span>
          <span class="chip">{{ t('peRevisionN', { n: ev.fact.revision }) }}</span>
          <span v-if="ev.fact.best" class="chip chip-seal"><Bookmark :size="11" aria-hidden="true" />{{ t('bestBadge') }}</span>
          <span class="chip" :class="{ 'chip-ochre': !ev.fact.review_state }">{{ reviewLabel(ev.fact.review_state) }}</span>
        </div>
        <blockquote class="ev-text">{{ ev.fact.text }}</blockquote>
        <dl v-if="evFields.length" class="ev-fields">
          <div v-for="k in evFields" :key="k" class="ev-row">
            <dt>{{ t(k) }}</dt>
            <dd>
              <StatusChip v-if="k === 'status'" :status="ev.fact.fields.status" />
              <span v-else-if="k === 'tags'" class="ev-tags">
                <span v-for="tg in tagList(ev.fact.fields.tags)" :key="tg" class="tag">#{{ tg }}</span>
              </span>
              <template v-else>{{ fieldText(ev.fact.fields[k]) }}</template>
            </dd>
          </div>
        </dl>
        <section v-if="ev.fact.projects?.length" class="ev-projects">
          <h3 class="ev-h3">{{ t('peProjects') }}</h3>
          <ul>
            <li v-for="p in ev.fact.projects" :key="String(p.id)">
              <span class="ev-pj-name">{{ p.name }}</span>
              <span v-if="p.stage" class="chip chip-leaf">{{ p.stage }}</span>
              <span v-if="p.stale" class="chip chip-ochre">{{ t('peProjectStale') }}</span>
            </li>
          </ul>
        </section>
      </template>
      <template #foot>
        <button type="button" class="btn" :disabled="!ev.req" @click="openLiveEntry"><Maximize2 :size="14" aria-hidden="true" />{{ t('openCurrentEntry') }}</button>
        <button type="button" class="btn btn-primary" @click="ev.open = false">{{ t('close') }}</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.pe-head {
  margin-bottom: 14px;
}
.pe-head h1 {
  font-family: var(--font-serif);
  font-size: 30px;
  letter-spacing: 0.04em;
}

/* 类型：书脊式标签 */
.pe-kinds {
  display: flex;
  gap: 2px;
  margin-bottom: 26px;
  border-bottom: 1px solid var(--line);
  overflow-x: auto;
  scrollbar-width: none;
}
.pe-kinds::-webkit-scrollbar {
  display: none;
}
.pe-kind {
  position: relative;
  flex: none;
  padding: 8px 14px 10px;
  border: 0;
  background: transparent;
  color: var(--ink-3);
  font-family: var(--font-serif);
  font-size: 15px;
  letter-spacing: 0.06em;
  white-space: nowrap;
  transition: color 0.15s;
}
.pe-kind:hover {
  color: var(--ink);
}
.pe-kind::after {
  content: '';
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: -1px;
  height: 2px;
  background: var(--seal);
  transform: scaleX(0);
  transition: transform 0.25s var(--ease);
}
.pe-kind[aria-selected='true'] {
  color: var(--ink);
}
.pe-kind[aria-selected='true']::after {
  transform: none;
}

.pe-layout {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 32px;
  align-items: start;
}

/* 档案索引 */
.pe-index {
  position: sticky;
  top: 24px;
  min-width: 0;
}
.pe-index .sec-title {
  font-size: 16px;
  margin-bottom: 8px;
}
.idx-empty {
  padding: 6px 2px;
  font-size: 13.5px;
}
.idx-list {
  display: grid;
  gap: 1px;
  max-height: calc(100vh - 220px);
  overflow: auto;
  overscroll-behavior: contain;
  padding-right: 2px;
}
.idx-item {
  display: grid;
  gap: 1px;
  width: 100%;
  padding: 8px 12px;
  border: 0;
  border-left: 2px solid transparent;
  border-radius: 0 6px 6px 0;
  background: transparent;
  text-align: left;
  transition: background-color 0.15s, border-color 0.2s;
}
.idx-item:hover {
  background: rgba(251, 248, 241, 0.7);
}
.idx-item.on {
  background: var(--paper);
  border-left-color: var(--seal);
}
.idx-title {
  font-family: var(--font-serif);
  font-size: 14.5px;
  overflow-wrap: anywhere;
}
.idx-sub {
  font-size: 12px;
  color: var(--ink-3);
}
.idx-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: 11.5px;
  color: var(--ink-3);
}
.idx-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.idx-state::before {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 50%;
  border: 1.5px solid var(--ink-3);
}
.idx-state.pub {
  color: var(--seal-ink);
}
.idx-state.pub::before {
  border-color: var(--seal);
  background: var(--seal);
}
.idx-stale {
  color: var(--ochre);
}
.idx-more {
  margin-top: 6px;
  width: 100%;
}

/* 取景条 */
.pe-main {
  min-width: 0;
}
.pe-picker {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px 20px;
  padding-bottom: 16px;
  margin-bottom: 18px;
  border-bottom: 1px dashed var(--line);
}
.pk-pager {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.pk-label {
  display: grid;
  min-width: 9.5em;
  text-align: center;
  line-height: 1.35;
  word-break: keep-all;
  overflow-wrap: anywhere;
}
.pk-label strong {
  display: block;
  font-family: var(--font-serif);
  font-size: 19px;
  letter-spacing: 0.04em;
}
.pk-label .muted {
  font-size: 12.5px;
}
.pk-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  min-width: 0;
}
.pk-field {
  display: grid;
  gap: 3px;
  flex: 1 1 150px;
  min-width: 0;
  max-width: 190px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.pk-project {
  max-width: 260px;
  flex-basis: 200px;
}
.pk-field .input,
.pk-field .select {
  min-height: 34px;
  font-size: 14px;
}
.pk-go {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  margin-left: auto;
}
.pk-check {
  font-size: 13.5px;
  color: var(--ink-2);
}
.pk-note {
  flex-basis: 100%;
  font-size: 13px;
}

/* 舞台与转场 */
.pe-stage {
  position: relative;
}
.pe-stage.busy > .pe-report {
  opacity: 0.55;
  pointer-events: none;
  transition: opacity 0.2s;
}
.pe-progress {
  position: absolute;
  z-index: 2;
  top: -1px;
  left: 0;
  right: 0;
  height: 2px;
  overflow: hidden;
  border-radius: 2px;
}
.pe-progress::after {
  content: '';
  position: absolute;
  inset: 0;
  width: 40%;
  background: linear-gradient(90deg, transparent, var(--seal), transparent);
  animation: sweep 1.1s ease-in-out infinite;
}
@keyframes sweep {
  from {
    transform: translateX(-100%);
  }
  to {
    transform: translateX(250%);
  }
}
.pe-turn-enter-active,
.pe-turn-leave-active {
  transition: opacity 0.22s var(--ease), transform 0.22s var(--ease);
}
.pe-turn-enter-from {
  opacity: 0;
  transform: translateY(8px);
}
.pe-turn-leave-to {
  opacity: 0;
}
.dir-next .pe-turn-enter-from {
  transform: translateX(26px) rotate(0.3deg);
}
.dir-prev .pe-turn-enter-from {
  transform: translateX(-26px) rotate(-0.3deg);
}
.dir-next .pe-turn-leave-to {
  transform: translateX(-14px);
}
.dir-prev .pe-turn-leave-to {
  transform: translateX(14px);
}
.pk-flip-enter-active,
.pk-flip-leave-active {
  transition: opacity 0.16s, transform 0.16s var(--ease);
}
.pk-flip-enter-from {
  opacity: 0;
  transform: translateY(5px);
}
.pk-flip-leave-to {
  opacity: 0;
  transform: translateY(-5px);
}

/* 空页 */
.pe-blank {
  display: grid;
  justify-items: center;
  gap: 4px;
  padding: 44px 24px 40px;
  text-align: center;
  background-image: repeating-linear-gradient(transparent 0 31px, rgba(218, 209, 191, 0.45) 31px 32px);
  background-position: 0 92px;
}
.blank-kicker {
  font-family: var(--font-hand);
  color: var(--seal);
  letter-spacing: 0.16em;
}
.blank-title {
  font-family: var(--font-serif);
  font-size: 24px;
  letter-spacing: 0.04em;
  overflow-wrap: anywhere;
}
.blank-leaf {
  margin: 18px 0 6px;
}
.blank-text {
  max-width: 26em;
  font-family: var(--font-hand);
  font-size: 16.5px;
  color: var(--ink-2);
}
.blank-near {
  display: grid;
  justify-items: center;
  gap: 6px;
  margin-top: 18px;
  font-size: 13px;
}
.blank-near ul {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px;
}
.near-chip {
  cursor: pointer;
}
.near-chip:hover {
  border-color: var(--leaf-2);
  color: var(--leaf);
}

/* 证据 */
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
  margin: 0 0 16px;
}
.ev-row {
  display: grid;
  grid-template-columns: 6.5em 1fr;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px solid var(--rule);
}
.ev-row dt {
  font-size: 13px;
  color: var(--ink-3);
}
.ev-row dd {
  margin: 0;
  min-width: 0;
  overflow-wrap: anywhere;
}
.ev-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
}
.ev-h3 {
  margin-bottom: 6px;
  font-size: 13.5px;
  color: var(--ink-2);
}
.ev-projects ul {
  display: grid;
  gap: 6px;
}
.ev-projects li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.ev-pj-name {
  font-family: var(--font-serif);
}

@media (max-width: 960px) {
  .pe-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }
  .pe-index {
    position: static;
  }
  .idx-list {
    max-height: 200px;
  }
}
@media (max-width: 760px) {
  .pe-head h1 {
    font-size: 25px;
  }
  .pe-kinds {
    margin-bottom: 18px;
  }
  .pe-kind {
    padding: 8px 10px 10px;
    font-size: 14px;
  }
  .pk-pager {
    width: 100%;
    justify-content: space-between;
  }
  .pk-field {
    max-width: none;
  }
  .pk-project {
    max-width: none;
    flex-basis: 100%;
  }
  .pk-go {
    margin-left: 0;
    width: 100%;
    justify-content: space-between;
  }
  .pe-blank {
    padding: 32px 16px 30px;
  }

  /* 触控目标与窄屏表单：16px 输入避免 iOS 聚焦时放大页面 */
  .pe-kind {
    min-height: 44px;
  }
  .pk-pager .btn-icon {
    width: 40px;
    height: 40px;
  }
  .pk-field .input,
  .pk-field .select {
    min-height: 42px;
    font-size: 16px;
  }
  .pk-check {
    min-height: 40px;
  }
  .pk-go .btn,
  .idx-more {
    min-height: 40px;
  }
  .idx-item {
    padding: 10px 12px;
  }
  .near-chip {
    padding-top: 6px;
    padding-bottom: 6px;
  }
}
:root.motion-reduced .pe-turn-enter-from,
:root.motion-reduced .pe-turn-leave-to,
:root.motion-reduced .pk-flip-enter-from,
:root.motion-reduced .pk-flip-leave-to {
  transform: none !important;
}
:root.motion-reduced .pe-progress::after {
  animation: none;
  width: 100%;
  opacity: 0.5;
}
</style>
