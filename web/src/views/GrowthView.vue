<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Archive, ChevronLeft, ChevronRight, Play, RefreshCw } from 'lucide-vue-next'
import LoadState from '../components/LoadState.vue'
import Modal from '../components/Modal.vue'
import { t } from '../i18n'
import { reducedMotion } from '../motion'
import { call, errMsg } from '../api'
import { app, openEntryById, toast } from '../store'
import { go, route, type RouteName } from '../router'
import { excerpt, fmtDay, fmtMonth, fmtWeekday } from '../util'
import RingChart from './growth/RingChart.vue'
import GrowthTree from './growth/GrowthTree.vue'
import YearForest from './growth/YearForest.vue'
import MonthTrend from './growth/MonthTrend.vue'
import CategoryStems from './growth/CategoryStems.vue'
import YearHeatmap from './growth/YearHeatmap.vue'
import ProjectVines from './growth/ProjectVines.vue'
import FactList from './growth/FactList.vue'
import YearReplay from './growth/YearReplay.vue'
import {
  byDay,
  catOf,
  dayAt,
  dayIndex,
  dayMarks,
  sameDateIn,
  STAGE_DAYS,
  tagsOf,
  titleOf,
  type GFact,
  type Growth,
  type Metric,
  type Pick,
} from './growth/model'

const ROUTE = 'growth' as RouteName

/* ───────── 读取 ───────── */
const data = ref<Growth | null>(null)
const state = ref<'loading' | 'ok' | 'error'>('loading')
const err = ref('')
const busy = ref(false)
let seq = 0
let alive = true

const reportId = computed(() => (route.value.name === ROUTE ? (route.value.query.id ?? '') : ''))
const toId = (q: string): number | string => (/^\d+$/.test(q) ? Number(q) : q)
/** 冻结报告：年份锁定，所有内容都来自归档事实 */
const snapshot = computed(() => !!reportId.value || !!data.value?.is_snapshot)

function normalize(r: Growth): Growth {
  return {
    ...r,
    years: r.years ?? [],
    facts: r.facts ?? [],
    months: r.months ?? [],
    categories: r.categories ?? [],
    projects: r.projects ?? [],
    anniversary: r.anniversary ?? [],
    stats: { items: 0, record_days: 0, best: 0, longest_streak: 0, by_category: {}, by_status: {}, by_tag: {}, ...(r.stats ?? {}) },
  }
}

let wantPointer: string | null = null
async function load(year?: number) {
  const my = ++seq
  busy.value = true
  if (!data.value) state.value = 'loading'
  try {
    const body: Record<string, unknown> = {}
    if (reportId.value) body.report_id = toId(reportId.value)
    else if (year != null) body.year = year
    const r = await call<Growth>('growth', body)
    if (!alive || my !== seq) return
    data.value = normalize(r)
    state.value = 'ok'
    placePointer()
  } catch (e) {
    if (!alive || my !== seq) return
    if (data.value) toast(errMsg(e), 'error')
    else {
      err.value = errMsg(e)
      state.value = 'error'
    }
  } finally {
    if (my === seq) busy.value = false
  }
}
const retry = () => load(data.value?.year)

/* ───────── 年份 ───────── */
const year = computed(() => data.value?.year ?? 0)
const N = computed(() => data.value?.days_in_year ?? 365)
const yearList = computed(() => {
  const ys = (data.value?.years ?? []).map((y) => y.year)
  if (year.value && !ys.includes(year.value)) ys.push(year.value)
  return [...new Set(ys)].sort((a, b) => a - b)
})
const prevYear = computed(() => [...yearList.value].reverse().find((y) => y < year.value) ?? null)
const nextYear = computed(() => yearList.value.find((y) => y > year.value) ?? null)

function pickYear(y: number | null) {
  if (y == null || snapshot.value || y === year.value) return
  if (pointer.value) wantPointer = sameDateIn(pointer.value, y)
  catFilter.value = null
  load(y)
}

/** 冻结 → 实时：清掉 query.id，按同一年读取实时数据 */
function toLive() {
  const y = year.value
  const query = { ...route.value.query }
  delete query.id
  const qs = new URLSearchParams(query).toString()
  history.replaceState(null, '', `#/growth${qs ? `?${qs}` : ''}`)
  route.value = { name: ROUTE, query }
  load(y || undefined)
}

/* ───────── 日期指针 ───────── */
const pointer = ref('')
const facts = computed<GFact[]>(() => data.value?.facts ?? [])
const dayMap = computed(() => byDay(facts.value))

function placePointer() {
  const d = data.value
  if (!d) return
  const inYear = (s: string | null) => !!s && s.slice(0, 4) === String(d.year)
  if (inYear(wantPointer)) pointer.value = wantPointer!
  else if (inYear(pointer.value) && !wantPointer) return
  else if (inYear(d.as_of)) pointer.value = d.as_of
  else {
    const days = [...dayMap.value.keys()].sort()
    pointer.value = days[days.length - 1] ?? `${d.year}-01-01`
  }
  wantPointer = null
}

const catFilter = ref<string | null>(null)
const marks = computed(() => dayMarks(facts.value, catFilter.value))
const recordDays = computed(() =>
  Object.entries(marks.value)
    .filter(([, m]) => m.n > 0 && !m.ghost)
    .map(([d]) => d)
    .sort(),
)
const pointerFacts = computed(() => dayMap.value.get(pointer.value) ?? [])
const pointerIdx = computed(() => (pointer.value ? dayIndex(pointer.value, year.value) : 0))
const prevRecord = computed(() => [...recordDays.value].reverse().find((d) => d < pointer.value) ?? null)
const nextRecord = computed(() => recordDays.value.find((d) => d > pointer.value) ?? null)
const isFuture = computed(() => !!data.value && pointer.value > data.value.as_of)

const dayCountText = (n: number) => (n ? t('grItemsCount', { n }) : t('grNoRecordShort'))
const scrubText = computed(() => `${fmtDay(pointer.value, true)} · ${dayCountText(pointerFacts.value.length)}`)
function onScrub(ev: Event) {
  const v = Number((ev.target as HTMLInputElement).value)
  pointer.value = dayAt(year.value, v - 1)
}

const filterChips = computed(() =>
  [...(data.value?.categories ?? [])]
    .filter((c) => c.items > 0)
    .sort((a, b) => b.items - a.items)
    .slice(0, 8),
)
const catLabel = (name: string) => name || t('grUncategorized')

/* ───────── 视图切换 ───────── */
type MainView = 'ring' | 'tree' | 'forest'
type SubView = 'month' | 'category' | 'calendar'
const MAIN: MainView[] = ['ring', 'tree', 'forest']
const SUB: SubView[] = ['month', 'category', 'calendar']
const mainView = ref<MainView>('ring')
const subView = ref<SubView>('month')
const metric = ref<Metric>('items')

function tabKey<T extends string>(ev: KeyboardEvent, ids: T[], cur: T, set: (v: T) => void) {
  const i = ids.indexOf(cur)
  const n = ev.key === 'ArrowRight' ? (i + 1) % ids.length : ev.key === 'ArrowLeft' ? (i - 1 + ids.length) % ids.length : ev.key === 'Home' ? 0 : ev.key === 'End' ? ids.length - 1 : -1
  if (n < 0) return
  ev.preventDefault()
  const list = ev.currentTarget as HTMLElement
  set(ids[n])
  nextTick(() => list.querySelector<HTMLElement>(`[data-tab="${ids[n]}"]`)?.focus())
}

/* ───────── 成长树 ───────── */
const stage = computed(() => data.value?.stage ?? 0)
const treeBranches = computed(() => {
  const best = new Map<string, string[]>()
  for (const f of facts.value) if (f.best) best.set(catOf(f), [...(best.get(catOf(f)) ?? []), f.day])
  return [...(data.value?.categories ?? [])]
    .filter((c) => c.items > 0)
    .sort((a, b) => b.items - a.items)
    .slice(0, 12)
    .map((c) => ({ key: c.name, label: catLabel(c.name), count: c.items, fruits: [...new Set(best.get(c.name) ?? [])].sort() }))
})
const hiddenBranches = computed(() => Math.max(0, (data.value?.categories ?? []).filter((c) => c.items > 0).length - 12))
const nextStage = computed(() => {
  const s = stage.value
  if (s >= 6) return null
  const need = STAGE_DAYS[s]
  const have = data.value?.cumulative_days ?? 0
  const from = s > 0 ? STAGE_DAYS[s - 1] : 0
  return { need, left: Math.max(0, need - have), pct: Math.min(100, Math.max(0, ((have - from) / Math.max(1, need - from)) * 100)) }
})

/* ───────── 月度 / 分类 / 日历 ───────── */
const monthRows = computed(() => {
  if (catFilter.value === null) return data.value?.months ?? []
  const out = Array.from({ length: 12 }, (_, i) => ({ month: i + 1, items: 0, record_days: 0, days: new Set<string>() }))
  for (const f of facts.value) {
    if (catOf(f) !== catFilter.value) continue
    const m = out[Number(f.day.slice(5, 7)) - 1]
    m.items++
    m.days.add(f.day)
  }
  return out.map((m) => ({ month: m.month, items: m.items, record_days: m.days.size }))
})
const uptoMonth = computed(() => {
  const d = data.value
  if (!d) return 11
  return d.as_of.slice(0, 4) === String(d.year) ? Number(d.as_of.slice(5, 7)) - 1 : 11
})

/* ───────── 那年今日 ───────── */
const anniv = computed(() => {
  const g = new Map<string, GFact[]>()
  for (const f of data.value?.anniversary ?? []) {
    const y = f.day.slice(0, 4)
    g.set(y, [...(g.get(y) ?? []), f])
  }
  const cur = Number((data.value?.as_of ?? '').slice(0, 4))
  return [...g.entries()].sort((a, b) => b[0].localeCompare(a[0])).map(([y, items]) => ({ y, ago: cur - Number(y), items }))
})

/* ───────── 未察觉的积累：分散在多个月、从未集中出现的标签 ───────── */
const quiet = computed(() => {
  const m = new Map<string, { days: Set<string>; months: Map<number, Set<string>>; items: number }>()
  for (const f of facts.value) {
    for (const tg of tagsOf(f)) {
      let r = m.get(tg)
      if (!r) m.set(tg, (r = { days: new Set(), months: new Map(), items: 0 }))
      r.items++
      r.days.add(f.day)
      const mo = Number(f.day.slice(5, 7))
      if (!r.months.has(mo)) r.months.set(mo, new Set())
      r.months.get(mo)!.add(f.day)
    }
  }
  return [...m.entries()]
    .map(([tag, r]) => ({ tag, days: r.days.size, items: r.items, months: [...r.months.keys()], peak: Math.max(...[...r.months.values()].map((s) => s.size)) }))
    .filter((r) => r.days >= 3 && r.months.length >= 2 && r.peak <= Math.ceil(r.days * 0.6))
    .sort((a, b) => b.months.length - a.months.length || b.days - a.days)
    .slice(0, 8)
})

/* ───────── 详情：由日 / 类别 / 月份 / 项目 / 标签查原文 ───────── */
const detail = ref<Pick | null>(null)
const openPick = (kind: Pick['kind'], key: string) => (detail.value = { kind, key })
const detailFacts = computed<GFact[]>(() => {
  const p = detail.value
  if (!p) return []
  switch (p.kind) {
    case 'day':
      return dayMap.value.get(p.key) ?? []
    case 'category':
      return facts.value.filter((f) => catOf(f) === p.key)
    case 'month':
      return facts.value.filter((f) => Number(f.day.slice(5, 7)) === Number(p.key))
    case 'project': {
      const pr = data.value?.projects.find((x) => String(x.id) === p.key)
      const ids = new Set(pr?.entry_ids ?? [])
      return facts.value.filter((f) => ids.has(f.entry_id) || f.projects?.some((x) => String(x.id) === p.key))
    }
    case 'tag':
      return facts.value.filter((f) => tagsOf(f).includes(p.key))
    case 'best':
      return facts.value.filter((f) => f.best)
    case 'anniversary':
      return (data.value?.anniversary ?? []).filter((f) => !p.key || f.day.startsWith(p.key))
  }
  return []
})
const detailTitle = computed(() => {
  const p = detail.value
  if (!p) return ''
  switch (p.kind) {
    case 'day':
      return `${fmtDay(p.key, true)} ${fmtWeekday(p.key)}`
    case 'category':
      return catLabel(p.key)
    case 'month':
      return fmtMonth(`${year.value}-${String(p.key).padStart(2, '0')}`)
    case 'project':
      return data.value?.projects.find((x) => String(x.id) === p.key)?.name ?? ''
    case 'tag':
      return `#${p.key}`
    case 'best':
      return t('grBestDays')
    default:
      return t('grAnnivTitle')
  }
})
const detailDays = computed(() => new Set(detailFacts.value.map((f) => f.day)).size)
function detailStep(dir: -1 | 1) {
  const p = detail.value
  if (p?.kind !== 'day') return
  const all = [...dayMap.value.keys()].sort()
  const next = dir < 0 ? [...all].reverse().find((d) => d < p.key) : all.find((d) => d > p.key)
  if (next) {
    detail.value = { kind: 'day', key: next }
    pointer.value = next
  }
}
const detailNav = computed(() => {
  const p = detail.value
  if (p?.kind !== 'day') return null
  const all = [...dayMap.value.keys()].sort()
  return { prev: all.some((d) => d < p.key), next: all.some((d) => d > p.key) }
})
function openCurrent(f: GFact) {
  detail.value = null
  openEntryById(f.entry_id, f.day)
}

/* ───────── 回放 ───────── */
const replay = ref(false)
const scrubEl = ref<HTMLInputElement | null>(null)
async function closeReplay(toRing: boolean) {
  replay.value = false
  if (!toRing) return
  mainView.value = 'ring'
  await nextTick()
  scrubEl.value?.scrollIntoView({ block: 'center', behavior: reduced.value ? 'auto' : 'smooth' })
  scrubEl.value?.focus({ preventScroll: true })
}

/* ───────── 动效偏好：默认开启，仅当用户在设置中选择减少动效；切换时以 key 重挂载重绘年轮 / 树 / 森林 ───────── */
const reduced = reducedMotion

/* ───────── 概况 ───────── */
const hasAnything = computed(() => facts.value.length > 0 || (data.value?.years ?? []).some((y) => y.items > 0))
const otherYears = computed(() => (data.value?.years ?? []).filter((y) => y.items > 0 && y.year !== year.value).sort((a, b) => b.year - a.year))
const ringLabel = computed(() => t('grRingAria', { year: year.value, days: data.value?.stats.record_days ?? 0, total: N.value }))

onMounted(() => {
  load()
})
onBeforeUnmount(() => {
  alive = false
})
watch(reportId, (id, old) => {
  if (route.value.name === ROUTE && id !== old && id) load()
})
/* 记录增删改后静默刷新；冻结报告不随当前内容变化 */
watch(
  () => app.version,
  () => {
    if (!snapshot.value && data.value) load(data.value.year)
  },
)
</script>

<template>
  <div class="page growth">
    <header class="gr-head">
      <div class="gr-titles">
        <p class="gr-kicker">{{ t('grKicker') }}</p>
        <h1 tabindex="-1">{{ t('grTitle') }}</h1>
        <p v-if="data" class="gr-asof">{{ t('grAsOf', { date: fmtDay(data.as_of, true) }) }}</p>
      </div>
      <div v-if="data" class="gr-tools">
        <div class="gr-year" role="group" :aria-label="t('grYearLabel')">
          <button type="button" class="btn-icon" :disabled="snapshot || prevYear === null || busy" :aria-label="t('grPrevYear')" :title="t('grPrevYear')" @click="pickYear(prevYear)">
            <ChevronLeft :size="18" aria-hidden="true" />
          </button>
          <label class="gr-year-sel">
            <span class="sr-only">{{ t('grYearLabel') }}</span>
            <select class="select" :value="year" :disabled="snapshot || busy" @change="pickYear(Number(($event.target as HTMLSelectElement).value))">
              <option v-for="y in yearList" :key="y" :value="y">{{ y }}</option>
            </select>
          </label>
          <button type="button" class="btn-icon" :disabled="snapshot || nextYear === null || busy" :aria-label="t('grNextYear')" :title="t('grNextYear')" @click="pickYear(nextYear)">
            <ChevronRight :size="18" aria-hidden="true" />
          </button>
        </div>
        <button v-if="hasAnything" type="button" class="btn btn-seal" @click="replay = true"><Play :size="15" aria-hidden="true" />{{ t('grReplayOpen') }}</button>
      </div>
    </header>

    <LoadState v-if="state !== 'ok'" :state="state" :error="err" lines @retry="retry" />

    <template v-else-if="data">
      <div v-if="snapshot" class="notice notice-warn gr-snap">
        <Archive :size="16" aria-hidden="true" />
        <span class="grow">{{ t('grSnapshotNote', { year: data.year, date: fmtDay(data.as_of, true) }) }}</span>
        <button type="button" class="btn btn-sm" @click="toLive"><RefreshCw :size="13" aria-hidden="true" />{{ t('grSwitchLive') }}</button>
      </div>

      <!-- 空档案：一粒真实的种子 -->
      <section v-if="!hasAnything" class="sheet gr-begin">
        <GrowthTree :key="String(reduced)" class="gr-begin-seed" :stage="0" :branches="[]" :seed="1" :animate="!reduced" compact />
        <h2 class="gr-begin-title">{{ t('grEmptyTitle') }}</h2>
        <p class="gr-begin-body">{{ t('grEmptyBody', { date: fmtDay(data.today, true) }) }}</p>
        <button type="button" class="btn btn-leaf" @click="go('today')">{{ t('grEmptyWrite') }}</button>
      </section>

      <template v-else>
        <dl class="gr-line" :class="{ dim: busy }">
          <div class="gl-main">
            <dt>{{ t('recordDays') }}</dt>
            <dd>
              <b>{{ data.stats.record_days }}</b><small>/ {{ data.days_in_year }}</small>
            </dd>
          </div>
          <div>
            <dt>{{ t('statItems') }}</dt>
            <dd><b>{{ data.stats.items }}</b></dd>
          </div>
          <div>
            <dt>{{ t('statLongestStreak') }}</dt>
            <dd><b>{{ data.stats.longest_streak }}</b></dd>
          </div>
          <div>
            <dt>{{ t('statBest') }}</dt>
            <dd>
              <button v-if="data.stats.best" type="button" class="gl-link seal" @click="openPick('best', '')">{{ data.stats.best }}</button>
              <b v-else>0</b>
            </dd>
          </div>
          <div>
            <dt>{{ t('grCumulative') }}</dt>
            <dd><b>{{ data.cumulative_days }}</b></dd>
          </div>
        </dl>

        <!-- ═════ 主舞台 ═════ -->
        <section class="sheet gr-stage" :class="{ dim: busy }">
          <div class="gr-tabs seg" role="tablist" :aria-label="t('grViewLabel')" @keydown="tabKey($event, MAIN, mainView, (v) => (mainView = v))">
            <button
              v-for="v in MAIN"
              :id="`gr-tab-${v}`"
              :key="v"
              type="button"
              role="tab"
              :data-tab="v"
              :aria-selected="mainView === v"
              aria-controls="gr-main-panel"
              :tabindex="mainView === v ? 0 : -1"
              @click="mainView = v"
            >
              {{ t(`grView_${v}`) }}
            </button>
          </div>

          <div id="gr-main-panel" role="tabpanel" :aria-labelledby="`gr-tab-${mainView}`" class="gr-panel">
            <!-- 年轮 -->
            <div v-if="mainView === 'ring'" class="ring-layout">
              <figure class="ring-fig">
                <RingChart
                  :key="`${year}-${reduced}`"
                  :year="year"
                  :days="N"
                  :as-of="data.as_of"
                  :marks="marks"
                  :years="data.years"
                  :pointer="pointer"
                  :animate="!reduced"
                  :locked="snapshot"
                  :label="ringLabel"
                  @pointer="pointer = $event"
                  @year="pickYear"
                />
                <figcaption class="legend">
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="7" r="2.4" class="lg-dot" /></svg>{{ t('grLegendRecord') }}</span>
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="11" r="2" class="lg-dot" /><circle cx="7" cy="6" r="2" class="lg-dot" /><circle cx="7" cy="1.5" r="1.5" class="lg-dot" /></svg>{{ t('grLegendMulti') }}</span>
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="8" r="3.6" class="lg-fruit" /></svg>{{ t('grLegendBest') }}</span>
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><path d="M1 10Q7 6 13 10" class="lg-blank" /></svg>{{ t('grLegendBlank') }}</span>
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><path d="M7 11l-4 -7h8Z" class="lg-asof" /></svg>{{ t('grLegendAsOf') }}</span>
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><path d="M4 1h6v8l-3 -2l-3 2Z" class="lg-fruit" /><path d="M7 9V14" class="lg-needle" /></svg>{{ t('grLegendPointer') }}</span>
                  <span><svg viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="7" r="6" class="lg-wood" /><circle cx="7" cy="7" r="3.4" class="lg-wood" /></svg>{{ t('grLegendRings') }}</span>
                  <span v-if="catFilter !== null"><svg viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="7" r="2" class="lg-ghost" /></svg>{{ t('grLegendGhost') }}</span>
                </figcaption>
              </figure>

              <aside class="day-panel">
                <div v-if="filterChips.length > 1" class="chips" role="group" :aria-label="t('grFilterLabel')">
                  <button type="button" class="chip chip-btn" :aria-pressed="catFilter === null" @click="catFilter = null">{{ t('grFilterAll') }}</button>
                  <button v-for="c in filterChips" :key="c.name" type="button" class="chip chip-btn" :aria-pressed="catFilter === c.name" @click="catFilter = catFilter === c.name ? null : c.name">
                    {{ catLabel(c.name) }}
                  </button>
                </div>

                <p class="dp-date">
                  <span class="dp-d">{{ fmtDay(pointer) }}</span><span class="dp-wd">{{ fmtWeekday(pointer) }}</span>
                </p>
                <p class="dp-count">
                  <template v-if="pointerFacts.length">{{ t('grItemsCount', { n: pointerFacts.length }) }}</template>
                  <template v-else-if="isFuture">{{ t('grDayFuture') }}</template>
                  <template v-else>{{ t('grDayBlank') }}</template>
                </p>

                <FactList v-if="pointerFacts.length" :key="pointer" class="dp-list" :facts="pointerFacts" collapsible :dated="false" />
                <button v-if="pointerFacts.length" type="button" class="btn btn-sm dp-open" @click="openPick('day', pointer)">{{ t('grOpenDay') }}</button>

                <div class="dp-ctl">
                  <label class="scrub">
                    <span class="scrub-label">{{ t('grScrubLabel') }}</span>
                    <input
                      ref="scrubEl"
                      type="range"
                      min="1"
                      :max="N"
                      :value="pointerIdx + 1"
                      :aria-valuetext="scrubText"
                      @input="onScrub"
                    />
                  </label>
                  <div class="btn-row">
                    <button type="button" class="btn btn-sm" :disabled="!prevRecord" @click="prevRecord && (pointer = prevRecord)"><ChevronLeft :size="14" aria-hidden="true" />{{ t('grPrevRecord') }}</button>
                    <button type="button" class="btn btn-sm" :disabled="!nextRecord" @click="nextRecord && (pointer = nextRecord)">{{ t('grNextRecord') }}<ChevronRight :size="14" aria-hidden="true" /></button>
                  </div>
                  <p class="dp-hint muted">{{ t('grRingHint') }}</p>
                </div>

                <div v-if="!facts.length" class="dp-empty">
                  <p>{{ t('grYearEmpty', { year }) }}</p>
                  <div v-if="otherYears.length && !snapshot" class="btn-row">
                    <button v-for="y in otherYears" :key="y.year" type="button" class="btn btn-sm" @click="pickYear(y.year)">{{ y.year }}</button>
                  </div>
                </div>
              </aside>
            </div>

            <!-- 成长树 -->
            <div v-else-if="mainView === 'tree'" class="tree-layout">
              <div class="tree-fig">
                <GrowthTree
                  :key="`${year}-${stage}-${reduced}`"
                  :stage="stage"
                  :branches="treeBranches"
                  :seed="year"
                  :animate="!reduced"
                  :active="null"
                  :label="t('grTreeAria', { stage: t(`grStage${stage}`), branches: treeBranches.length })"
                  @branch="openPick('category', $event)"
                  @fruit="openPick('day', $event)"
                />
              </div>
              <aside class="tree-side">
                <p class="ts-stage">{{ t(`grStage${stage}`) }}</p>
                <p class="ts-desc">{{ t(`grStageDesc${stage}`) }}</p>
                <ol class="stages" :aria-label="t('grStagesLabel')">
                  <li v-for="(d, i) in STAGE_DAYS" :key="d" :class="{ reached: stage >= i + 1, cur: stage === i + 1 }">
                    <i aria-hidden="true" /><span class="st-name">{{ t(`grStage${i + 1}`) }}</span><span class="st-days">{{ t('grDaysCount', { n: d }) }}</span>
                  </li>
                </ol>
                <p v-if="nextStage" class="ts-next">
                  <span class="ts-bar" aria-hidden="true"><span :style="{ width: `${nextStage.pct}%` }" /></span>
                  {{ t('grNextStage', { n: nextStage.left, stage: t(`grStage${stage + 1}`) }) }}
                </p>
                <p class="ts-note muted">{{ t('grTreeNote') }}</p>
                <h3 class="ts-h">{{ t('grBranches') }}</h3>
                <ul class="ts-branches">
                  <li v-for="b in treeBranches" :key="b.key">
                    <button type="button" class="ts-b" @click="openPick('category', b.key)">
                      <span>{{ b.label }}</span>
                      <span class="ts-n">{{ b.count }}<template v-if="b.fruits.length"> · <i class="ts-fruit" :aria-label="t('bestBadge')" />{{ b.fruits.length }}</template></span>
                    </button>
                  </li>
                </ul>
                <p v-if="hiddenBranches" class="muted ts-more">{{ t('grBranchesMore', { n: hiddenBranches }) }}</p>
              </aside>
            </div>

            <!-- 森林 -->
            <div v-else class="forest-layout">
              <p class="muted forest-note">{{ t('grForestNote') }}</p>
              <YearForest :key="String(reduced)" :years="data.years" :current="year" :locked="snapshot" :animate="!reduced" @year="pickYear" />
            </div>
          </div>
        </section>

        <!-- ═════ 模式：月度 / 分类 / 日历 ═════ -->
        <section v-if="facts.length" class="sheet gr-patterns" :class="{ dim: busy }">
          <div class="pt-head">
            <div class="gr-tabs seg" role="tablist" :aria-label="t('grPatternLabel')" @keydown="tabKey($event, SUB, subView, (v) => (subView = v))">
              <button
                v-for="v in SUB"
                :id="`gr-sub-${v}`"
                :key="v"
                type="button"
                role="tab"
                :data-tab="v"
                :aria-selected="subView === v"
                aria-controls="gr-sub-panel"
                :tabindex="subView === v ? 0 : -1"
                @click="subView = v"
              >
                {{ t(`grView_${v}`) }}
              </button>
            </div>
            <div class="seg metric" role="group" :aria-label="t('grMetricLabel')">
              <button type="button" :aria-pressed="metric === 'items'" @click="metric = 'items'">{{ t('grMetricItems') }}</button>
              <button type="button" :aria-pressed="metric === 'days'" @click="metric = 'days'">{{ t('grMetricDays') }}</button>
            </div>
          </div>
          <p v-if="catFilter !== null && subView !== 'category'" class="pt-filter">
            {{ t('grFilteredBy', { name: catLabel(catFilter) }) }}
            <button type="button" class="link-btn" @click="catFilter = null">{{ t('grFilterClear') }}</button>
          </p>
          <div id="gr-sub-panel" role="tabpanel" :aria-labelledby="`gr-sub-${subView}`" class="pt-panel">
            <MonthTrend v-if="subView === 'month'" :year="year" :months="monthRows" :metric="metric" :upto="uptoMonth" :active="detail?.kind === 'month' ? Number(detail.key) : null" @pick="openPick('month', String($event))" />
            <CategoryStems v-else-if="subView === 'category'" :rows="data.categories" :metric="metric" :active="detail?.kind === 'category' ? detail.key : null" @pick="openPick('category', $event)" />
            <YearHeatmap v-else :year="year" :marks="marks" :metric="metric" :as-of="data.as_of" :pointer="pointer" @select="pointer = $event" @open="openPick('day', $event)" />
          </div>
        </section>

        <!-- ═════ 札记：那年今日 / 未察觉的积累 / 长期项目 ═════ -->
        <section class="sheet gr-notes" :class="{ dim: busy }">
          <div class="notes-grid">
            <section class="note">
              <h2 class="note-h">{{ t('grAnnivTitle') }}<span class="note-sub">{{ fmtDay(data.as_of) }}</span></h2>
              <p v-if="!anniv.length" class="note-empty">{{ t('grAnnivEmpty') }}</p>
              <ul v-else class="anniv">
                <li v-for="g in anniv" :key="g.y">
                  <button type="button" class="anniv-b" @click="openPick('anniversary', g.y)">
                    <span class="anniv-y">{{ g.y }}<small v-if="g.ago > 0">{{ t('grYearsAgo', { n: g.ago }) }}</small></span>
                    <span class="anniv-t">{{ titleOf(g.items[0]) || excerpt(g.items[0].text, 60) }}</span>
                    <span v-if="g.items.length > 1" class="anniv-n">{{ t('grItemsCount', { n: g.items.length }) }}</span>
                  </button>
                </li>
              </ul>
            </section>

            <section class="note">
              <h2 class="note-h">{{ t('grQuietTitle') }}</h2>
              <p class="note-lead muted">{{ t('grQuietLead') }}</p>
              <p v-if="!quiet.length" class="note-empty">{{ t('grQuietEmpty') }}</p>
              <ul v-else class="quiet">
                <li v-for="q in quiet" :key="q.tag">
                  <button type="button" class="quiet-b" @click="openPick('tag', q.tag)">
                    <span class="quiet-tag">#{{ q.tag }}</span>
                    <span class="quiet-months" aria-hidden="true">
                      <i v-for="m in 12" :key="m" :class="{ on: q.months.includes(m) }" />
                    </span>
                    <span class="quiet-meta">{{ t('grQuietMeta', { days: q.days, months: q.months.length }) }}</span>
                  </button>
                </li>
              </ul>
            </section>
          </div>

          <section class="note note-wide">
            <h2 class="note-h">{{ t('grProjectsTitle') }}</h2>
            <p v-if="!data.projects.length" class="note-empty">{{ t('grProjectsEmpty') }}</p>
            <ProjectVines
              v-else
              :projects="data.projects"
              :facts="facts"
              :year="year"
              :days="N"
              :active="detail?.kind === 'project' ? detail.key : null"
              @pick="openPick('project', $event)"
            />
          </section>
        </section>
      </template>

      <Modal :open="!!detail" :title="detailTitle" wide @close="detail = null">
        <p class="dt-sum muted">
          {{ t('grDetailCount', { items: detailFacts.length, days: detailDays }) }}
          <span v-if="snapshot" class="chip chip-ochre">{{ t('grSnapshotBadge') }}</span>
        </p>
        <p v-if="!detailFacts.length" class="muted">{{ t('grDetailEmpty') }}</p>
        <FactList v-else :facts="detailFacts" :show-year="detail?.kind === 'anniversary'" show-current @current="openCurrent" />
        <template #foot>
          <template v-if="detailNav">
            <button type="button" class="btn btn-sm" :disabled="!detailNav.prev" @click="detailStep(-1)"><ChevronLeft :size="14" aria-hidden="true" />{{ t('grPrevRecord') }}</button>
            <button type="button" class="btn btn-sm" :disabled="!detailNav.next" @click="detailStep(1)">{{ t('grNextRecord') }}<ChevronRight :size="14" aria-hidden="true" /></button>
            <span class="spacer" />
          </template>
          <button type="button" class="btn btn-primary" @click="detail = null">{{ t('close') }}</button>
        </template>
      </Modal>

      <YearReplay
        :open="replay"
        :data="data"
        :locked="snapshot"
        :loading="busy"
        :suspended="!!detail"
        :reduced="reduced"
        @close="closeReplay"
        @year="pickYear"
        @evidence="detail = $event"
      />
    </template>
  </div>
</template>

<style scoped>
.gr-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px 24px;
  flex-wrap: wrap;
  margin-bottom: 22px;
}
.gr-kicker {
  font-family: var(--font-hand);
  color: var(--seal);
  letter-spacing: 0.18em;
}
.gr-titles h1 {
  font-family: var(--font-serif);
  font-size: 30px;
  letter-spacing: 0.06em;
}
.gr-asof {
  margin-top: 2px;
  font-size: 13px;
  color: var(--ink-3);
}
.gr-tools {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.gr-year {
  display: flex;
  align-items: center;
  gap: 2px;
}
.gr-year-sel .select {
  width: auto;
  font: 600 16px var(--font-num);
  letter-spacing: 0.04em;
}
.gr-snap {
  align-items: center;
  margin-bottom: 18px;
}
.dim {
  opacity: 0.6;
  transition: opacity 0.2s;
  pointer-events: none;
}

/* ── 概况一行：排印而非卡片 ── */
.gr-line {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px 34px;
  margin: 0 0 22px;
  padding: 0 4px;
}
.gr-line div {
  display: flex;
  flex-direction: column-reverse;
}
.gr-line dt {
  font-size: 12.5px;
  color: var(--ink-3);
}
.gr-line dd {
  margin: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-family: var(--font-num);
  font-variant-numeric: lining-nums tabular-nums;
}
.gr-line b,
.gl-link {
  font-weight: 400;
  font-size: 28px;
  line-height: 1.1;
}
.gl-main b {
  font-size: 44px;
  color: var(--leaf);
}
.gr-line small {
  font-size: 15px;
  color: var(--ink-3);
}
.gl-link {
  padding: 0 3px;
  margin: 0 -3px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  font-family: var(--font-num);
  text-decoration: underline dotted 1px;
  text-underline-offset: 6px;
}
.gl-link.seal {
  color: var(--seal);
}
.gl-link:hover {
  background: var(--seal-soft);
}

/* ── 主舞台 ── */
.gr-stage {
  padding: 22px 28px 30px;
}
.gr-tabs button {
  min-height: 32px;
  padding: 4px 16px;
  letter-spacing: 0.08em;
}
.gr-panel {
  margin-top: 18px;
}
.ring-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(260px, 1fr);
  gap: 28px;
  align-items: start;
}
.ring-fig {
  margin: 0;
  min-width: 0;
}
.ring-fig > :first-child {
  max-width: 620px;
  margin: 0 auto;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 4px 14px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--ink-3);
}
.legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.legend svg {
  width: 14px;
  height: 14px;
  overflow: visible;
}
.lg-dot {
  fill: var(--leaf);
}
.lg-fruit {
  fill: var(--seal);
}
.lg-blank {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 1;
}
.lg-asof {
  fill: var(--leaf);
}
.lg-needle {
  stroke: var(--seal);
  stroke-width: 1.2;
}
.lg-wood {
  fill: #efe5cf;
  stroke: #7d6849;
  stroke-width: 0.9;
}
.lg-ghost {
  fill: var(--line-strong);
}

.day-panel {
  display: grid;
  gap: 10px;
  min-width: 0;
  padding-top: 6px;
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-bottom: 12px;
  border-bottom: 1px dashed var(--line);
}
.chip-btn {
  cursor: pointer;
  max-width: 12em;
  overflow: hidden;
  text-overflow: ellipsis;
}
.chip-btn:hover {
  border-color: var(--line-strong);
}
.chip-btn[aria-pressed='true'] {
  background: var(--leaf);
  border-color: var(--leaf);
  color: #fbfaf4;
}
.dp-date {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-top: 4px;
}
.dp-d {
  font: 600 26px var(--font-serif);
  letter-spacing: 0.04em;
}
.dp-wd {
  color: var(--ink-3);
  font-size: 14px;
}
.dp-count {
  margin-top: -6px;
  font-family: var(--font-hand);
  font-size: 16px;
  color: var(--leaf);
}
.dp-list {
  max-height: 340px;
  overflow: auto;
  padding-right: 4px;
}
.dp-open {
  justify-self: start;
}
.dp-ctl {
  display: grid;
  gap: 10px;
  margin-top: 6px;
  padding-top: 14px;
  border-top: 1px dashed var(--line);
}
.scrub {
  display: grid;
  gap: 4px;
}
.scrub-label {
  font-size: 12.5px;
  color: var(--ink-3);
}
.scrub input {
  width: 100%;
  accent-color: var(--seal);
  min-height: 28px;
}
.dp-hint {
  font-size: 12px;
}
.dp-empty {
  display: grid;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--r);
  background: var(--paper-2);
  font-family: var(--font-hand);
  font-size: 15.5px;
}

/* ── 树 ── */
.tree-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(250px, 1fr);
  gap: 28px;
  align-items: start;
}
.tree-fig {
  min-width: 0;
  max-width: 640px;
  margin: 0 auto;
  width: 100%;
}
.tree-side {
  display: grid;
  gap: 10px;
  min-width: 0;
}
.ts-stage {
  font: 600 26px var(--font-serif);
  letter-spacing: 0.06em;
  color: var(--leaf);
}
.ts-desc {
  font-family: var(--font-hand);
  font-size: 16px;
  color: var(--ink-2);
  line-height: 1.8;
}
.stages {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  margin-top: 6px;
}
.stages li {
  position: relative;
  display: grid;
  justify-items: center;
  gap: 2px;
  padding-top: 16px;
  text-align: center;
}
.stages li::before {
  content: '';
  position: absolute;
  top: 5px;
  left: 0;
  right: 0;
  height: 1.5px;
  background: var(--line);
}
.stages li.reached::before {
  background: var(--leaf-2);
}
.stages li:first-child::before {
  left: 50%;
}
.stages li:last-child::before {
  right: 50%;
}
.stages i {
  position: absolute;
  top: 1px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 1.5px solid var(--line-strong);
  background: var(--paper);
}
.stages .reached i {
  border-color: var(--leaf);
  background: var(--leaf-2);
}
.stages .cur i {
  width: 14px;
  height: 14px;
  top: -1px;
  border-color: var(--seal);
  background: var(--seal);
  box-shadow: 0 0 0 3px var(--seal-soft);
}
.st-name {
  font-size: 12px;
  line-height: 1.3;
  color: var(--ink-2);
  overflow-wrap: anywhere;
}
.st-days {
  font: 11px var(--font-num);
  color: var(--ink-3);
}
.ts-next {
  display: grid;
  gap: 6px;
  font-size: 13.5px;
  color: var(--ink-2);
}
.ts-bar {
  display: block;
  height: 3px;
  border-radius: 3px;
  background: var(--rule);
  overflow: hidden;
}
.ts-bar span {
  display: block;
  height: 100%;
  background: var(--leaf-2);
  border-radius: 3px;
  transition: width 0.6s var(--ease);
}
.ts-note {
  font-size: 12.5px;
}
.ts-h {
  margin-top: 8px;
  font-size: 13px;
  letter-spacing: 0.1em;
  color: var(--ink-3);
  font-weight: 500;
}
.ts-branches {
  display: grid;
}
.ts-b {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 6px 6px;
  border: 0;
  border-bottom: 1px solid var(--rule);
  background: transparent;
  text-align: left;
  font-family: var(--font-serif);
}
.ts-b:hover {
  background: var(--paper-2);
}
.ts-n {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font: 14px var(--font-num);
  color: var(--ink-3);
}
.ts-fruit {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--seal);
}
.ts-more {
  font-size: 12.5px;
}

.forest-note {
  margin-bottom: 12px;
  font-size: 13px;
}

/* ── 模式 ── */
.gr-patterns {
  margin-top: 26px;
  padding: 22px 28px 26px;
}
.pt-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.metric button {
  font-size: 12.5px;
}
.pt-filter {
  margin-top: 12px;
  font-size: 13px;
  color: var(--ink-2);
}
.pt-panel {
  margin-top: 20px;
}

/* ── 札记 ── */
.gr-notes {
  margin-top: 26px;
  padding: 26px 28px 28px;
}
.notes-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 24px 40px;
}
.note-wide {
  margin-top: 28px;
  padding-top: 24px;
  border-top: 1px dashed var(--line);
}
.note-h {
  display: flex;
  align-items: baseline;
  gap: 10px;
  font-family: var(--font-serif);
  font-size: 18px;
  letter-spacing: 0.05em;
}
.note-sub {
  font: 400 13px var(--font-ui);
  color: var(--ink-3);
}
.note-lead {
  margin-top: 2px;
  font-size: 13px;
}
.note-empty {
  margin-top: 10px;
  font-family: var(--font-hand);
  font-size: 15.5px;
  color: var(--ink-3);
}
.anniv,
.quiet {
  display: grid;
  margin-top: 10px;
}
.anniv-b,
.quiet-b {
  display: grid;
  gap: 2px 12px;
  width: 100%;
  padding: 10px 6px;
  border: 0;
  border-bottom: 1px solid var(--rule);
  background: transparent;
  text-align: left;
}
.anniv-b:hover,
.quiet-b:hover {
  background: var(--paper-2);
}
.anniv-b {
  grid-template-columns: 5.2em minmax(0, 1fr);
}
.anniv-y {
  grid-row: span 2;
  display: grid;
  font: 18px var(--font-num);
  color: var(--seal-ink);
}
.anniv-y small {
  font: 11.5px var(--font-ui);
  color: var(--ink-3);
}
.anniv-t {
  font-family: var(--font-serif);
  overflow-wrap: anywhere;
}
.anniv-n {
  font-size: 12px;
  color: var(--ink-3);
}
.quiet-b {
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
}
.quiet-tag {
  color: var(--leaf);
  font-family: var(--font-serif);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.quiet-months {
  display: flex;
  gap: 3px;
}
.quiet-months i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  border: 1px solid var(--line);
}
.quiet-months i.on {
  border-color: var(--leaf-2);
  background: var(--leaf-2);
}
.quiet-meta {
  grid-column: 1 / -1;
  font-size: 12px;
  color: var(--ink-3);
}

/* ── 空档案 ── */
.gr-begin {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 40px 24px 48px;
  text-align: center;
}
.gr-begin-seed {
  width: min(320px, 80vw);
  margin-bottom: -10px;
}
.gr-begin-title {
  font-family: var(--font-serif);
  font-size: 22px;
  letter-spacing: 0.06em;
}
.gr-begin-body {
  max-width: 28em;
  font-family: var(--font-hand);
  font-size: 17px;
  line-height: 1.85;
  color: var(--ink-2);
}

.dt-sum {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  font-size: 13px;
}

@media (max-width: 960px) {
  .ring-layout,
  .tree-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .notes-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .dp-list {
    max-height: none;
  }
}
@media (max-width: 760px) {
  .gr-titles h1 {
    font-size: 25px;
  }
  .gr-stage,
  .gr-patterns,
  .gr-notes {
    padding: 16px 14px 20px;
  }
  .gr-tabs {
    display: flex;
    width: 100%;
  }
  .gr-tabs button {
    flex: 1;
    justify-content: center;
    padding: 4px 6px;
  }
  .gr-line {
    gap: 8px 22px;
  }
  .gl-main b {
    font-size: 36px;
  }
  .gr-line b,
  .gl-link {
    font-size: 22px;
  }
  .stages .st-name {
    font-size: 11px;
  }

  /* 图例收成一行、可横向滑动：当日记录紧跟年轮，不被四行图例挤到折叠线以下 */
  .legend {
    flex-wrap: nowrap;
    justify-content: flex-start;
    gap: 0 14px;
    padding: 2px 28px 4px 2px;
    overflow-x: auto;
    scrollbar-width: none;
    -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 28px), transparent);
    mask-image: linear-gradient(to right, #000 calc(100% - 28px), transparent);
  }
  .legend::-webkit-scrollbar {
    display: none;
  }
  .legend span {
    flex: none;
    white-space: nowrap;
  }

  /* 触控目标 */
  .gr-tabs button,
  .metric button {
    min-height: 40px;
  }
  .gr-year .btn-icon {
    width: 40px;
    height: 40px;
  }
  .gr-year-sel .select {
    min-height: 40px;
  }
  .chip-btn {
    padding-top: 6px;
    padding-bottom: 6px;
  }
  .scrub input {
    min-height: 40px;
  }
  .dp-open,
  .dp-ctl .btn,
  .dp-empty .btn {
    min-height: 40px;
  }
  .dp-ctl .btn {
    flex: 1;
    justify-content: center;
  }
  .ts-b {
    padding: 11px 6px;
  }
}
</style>
