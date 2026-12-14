<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Bookmark, ChevronLeft, ChevronRight, Download, History, RefreshCw, Send, TriangleAlert, X } from 'lucide-vue-next'
import Botanical from '../../components/Botanical.vue'
import BarList from '../../components/BarList.vue'
import StatusChip from '../../components/StatusChip.vue'
import TrendBars from './TrendBars.vue'
import { t, tOr } from '../../i18n'
import { reducedMotion } from '../../motion'
import { STATUSES, type Id } from '../../types'
import { addDays, counts, excerpt, fieldText, fmtDateTime, fmtDay, fmtMonth, fmtRange, isDay, pad, parseDay, spanDays, statusClass, statusKey } from '../../util'
import { sameId, type ExportFmt, type PFact, type PeriodMeta, type PeriodReport } from './model'

const props = defineProps<{
  report: PeriodReport
  title: string
  versions: PeriodMeta[]
  canPublish: boolean
  publishing: boolean
  exporting: ExportFmt | null
  generating: boolean
}>()
const emit = defineEmits<{
  (e: 'evidence', p: { entry_id: string; revision: number; report_id?: Id; version?: number }): void
  (e: 'version', id: Id): void
  (e: 'publish'): void
  (e: 'export', fmt: ExportFmt): void
  (e: 'regenerate'): void
  (e: 'replay'): void
}>()

const FMTS: ExportFmt[] = ['pdf', 'md', 'svg']
const PAGE = 50
const LIMIT = 100
const UNREVIEWED = new Set(['', 'unreviewed', 'pending', 'none'])
const num = (v: unknown) => (typeof v === 'number' && isFinite(v) ? v : Number(v) || 0)
const reduced = () => reducedMotion.value

/* ───── 范围 ───── */
const scopeName = ref<'period' | 'cumulative'>('period')
const view = computed(() => props.report.view)
const scope = computed(() => view.value?.[scopeName.value])
const facts = computed<PFact[]>(() => scope.value?.facts ?? [])
const stats = computed(() => scope.value?.stats ?? {})
const pStats = computed(() => view.value?.period?.stats ?? {})
const cStats = computed(() => view.value?.cumulative?.stats ?? {})
const isEmpty = computed(
  () => !num(pStats.value.items) && !num(cStats.value.items) && !view.value?.period?.facts?.length && !view.value?.cumulative?.facts?.length,
)

/* ───── 账页：本期 / 累计 ───── */
type FK = 'status' | 'category' | 'project' | 'bucket' | 'best' | 'unreviewed'
const METRICS: { k: string; key: string; f?: FK; warn?: boolean }[] = [
  { k: 'items', key: 'peStatItems' },
  { k: 'record_days', key: 'peStatDays' },
  { k: 'best', key: 'peStatBest', f: 'best' },
  { k: 'longest_streak', key: 'peStatLongest' },
  { k: 'ending_streak', key: 'peStatEnding' },
  { k: 'unreviewed', key: 'peStatUnreviewed', f: 'unreviewed', warn: true },
]
const ledger = computed(() =>
  METRICS.map((m) => ({
    ...m,
    p: num((pStats.value as Record<string, unknown>)[m.k]),
    c: num((cStats.value as Record<string, unknown>)[m.k]),
  })),
)

/** 实际统计截止日：end 是完整日历窗口的末日，as_of 之后的日子尚未发生，不画进趋势与时间轴 */
const asOfDay = computed(() => {
  const d = props.report.as_of?.slice(0, 10)
  return isDay(d) ? d : props.report.end
})

/* ───── 趋势：按日 / 月 / 年分桶 ───── */
const scopeRange = computed<[string, string]>(() => {
  const r = props.report
  let lo = scopeName.value === 'period' ? r.start : ''
  if (!isDay(lo)) lo = ''
  if (scopeName.value === 'cumulative' || !lo) for (const f of facts.value) if (isDay(f.day) && (!lo || f.day < lo)) lo = f.day
  return [lo, asOfDay.value]
})
const buckets = computed(() => {
  const [a, b] = scopeRange.value
  if (!isDay(a) || !isDay(b) || a > b) return []
  const n = spanDays(a, b)
  const len = n <= 62 ? 10 : n <= 1100 ? 7 : 4
  const tally = new Map<string, number>()
  for (const f of facts.value) {
    const k = f.day?.slice(0, len)
    if (k) tally.set(k, (tally.get(k) ?? 0) + 1)
  }
  const keys: string[] = []
  if (len === 10) for (let d = a; d <= b; d = addDays(d, 1)) keys.push(d)
  else if (len === 7) {
    let y = Number(a.slice(0, 4))
    let m = Number(a.slice(5, 7))
    const last = b.slice(0, 7)
    for (let k = `${y}-${pad(m)}`; ; k = `${y}-${pad(m)}`) {
      keys.push(k)
      if (k >= last) break
      if (++m > 12) {
        m = 1
        y++
      }
    }
  } else for (let y = Number(a.slice(0, 4)); y <= Number(b.slice(0, 4)); y++) keys.push(String(y))
  return keys.map((k) => ({ key: k, count: tally.get(k) ?? 0, label: len === 10 ? fmtDay(k) : len === 7 ? fmtMonth(k) : k }))
})
const bucketLabel = (k: string) => buckets.value.find((b) => b.key === k)?.label ?? k

/* ───── 状态 / 主类 ───── */
const statusRows = computed(() => {
  const c = counts(stats.value.by_status).filter((x) => x.count > 0)
  const total = c.reduce((s, x) => s + x.count, 0) || 1
  const known = STATUSES as readonly string[]
  const firstKnown = known.map((s) => c.find((x) => x.key === s)).filter((x): x is { key: string; count: number } => !!x)
  return [...firstKnown, ...c.filter((x) => !known.includes(x.key))].map((x) => ({
    ...x,
    pct: (x.count / total) * 100,
  }))
})
const statusLabel = (s: string) => (statusKey(s) ? t(statusKey(s)) : s)
const catRows = computed(() =>
  counts(stats.value.by_category)
    .filter((x) => x.count > 0)
    .sort((a, b) => b.count - a.count)
    .slice(0, 6)
    .map((x) => ({ key: x.key, label: x.key || '—', count: x.count })),
)

/* ───── 项目进度 ───── */
const projectView = computed(() => {
  const list = view.value?.projects ?? []
  const all = view.value?.cumulative?.facts?.length ? view.value.cumulative.facts : (view.value?.period?.facts ?? [])
  let lo = isDay(props.report.start) ? props.report.start : asOfDay.value
  let hi = asOfDay.value
  for (const p of list) {
    if (isDay(p.start) && p.start < lo) lo = p.start
    if (isDay(p.end) && p.end > hi) hi = p.end
  }
  const t0 = parseDay(lo).getTime()
  const span = Math.max(86400000, parseDay(hi).getTime() - t0)
  const pos = (d: string) => (isDay(d) ? ((parseDay(d).getTime() - t0) / span) * 100 : 0)
  const rows = list.map((p) => {
    const ids = new Set((p.entry_ids ?? []).map(String))
    let stage = ''
    let stale = false
    let latest = ''
    for (const f of all) {
      const ref = f.projects?.find((x) => sameId(x.id, p.id))
      if (ref && f.day >= latest) {
        latest = f.day
        stage = ref.stage ?? ''
        stale = !!ref.stale
      }
    }
    const left = pos(p.start)
    return {
      ...p,
      key: String(p.id),
      ids,
      stage,
      stale,
      n: facts.value.filter((f) => ids.has(String(f.entry_id))).length,
      left,
      width: Math.max(1.2, pos(p.end) - left),
    }
  })
  const bl = isDay(props.report.start) ? pos(props.report.start) : 0
  return { rows, band: { left: bl, width: Math.max(0.8, 100 - bl) } }
})

/* ───── 筛选与分页 ───── */
const filter = ref<{ kind: FK; key: string; label: string } | null>(null)
const page = ref(1)
const factsEl = ref<HTMLElement | null>(null)
const isUnreviewed = (f: PFact) => UNREVIEWED.has(String(f.review_state ?? ''))

function toFacts() {
  nextTick(() => factsEl.value?.scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'start' }))
}
function setFilter(kind: FK, key: string, label: string, scopeTo?: 'period') {
  const switching = !!scopeTo && scopeName.value !== scopeTo
  const same = !switching && isOn(kind, key)
  if (switching) scopeName.value = scopeTo!
  // 切换范围时 watch 会先清空筛选，再在下一拍设新筛选
  nextTick(() => {
    filter.value = same ? null : { kind, key, label }
    page.value = 1
    toFacts()
  })
}
const isOn = (kind: FK, key = '') => filter.value?.kind === kind && filter.value.key === key
watch(scopeName, () => {
  filter.value = null
  page.value = 1
})

const shown = computed(() => {
  const f = filter.value
  let out = facts.value
  if (f) {
    const proj = f.kind === 'project' ? projectView.value.rows.find((p) => p.key === f.key) : null
    out = out.filter((x) => {
      switch (f.kind) {
        case 'status':
          return fieldText(x.fields?.status) === f.key
        case 'category':
          return fieldText(x.fields?.category) === f.key
        case 'project':
          return !!proj && (proj.ids.has(String(x.entry_id)) || !!x.projects?.some((p) => sameId(p.id, f.key)))
        case 'bucket':
          return x.day?.startsWith(f.key)
        case 'best':
          return x.best
        default:
          return isUnreviewed(x)
      }
    })
  }
  return out.slice().sort((a, b) => (a.day || '').localeCompare(b.day || ''))
})
const paged = computed(() => shown.value.length > LIMIT)
const pages = computed(() => Math.max(1, Math.ceil(shown.value.length / PAGE)))
const from = computed(() => (paged.value ? (page.value - 1) * PAGE : 0))
const visible = computed(() => (paged.value ? shown.value.slice(from.value, from.value + PAGE) : shown.value))
const groups = computed(() => {
  const map = new Map<string, PFact[]>()
  for (const f of visible.value) {
    const k = (f.day || '').slice(0, 7)
    if (!map.has(k)) map.set(k, [])
    map.get(k)!.push(f)
  }
  return [...map].map(([k, items]) => ({ k, items }))
})
function turn(n: number) {
  page.value = Math.min(pages.value, Math.max(1, page.value + n))
  toFacts()
}

/* ───── 修订差异（相对上一版） ───── */
const prevVersion = computed(
  () =>
    props.versions
      .filter((v) => v.version < props.report.version)
      .sort((a, b) => b.version - a.version)[0] ?? null,
)
function findFact(id: unknown): PFact | null {
  for (const s of [view.value?.period, view.value?.cumulative]) {
    const f = s?.facts?.find((x) => sameId(x.entry_id, id))
    if (f) return f
  }
  return null
}
interface DiffItem {
  label: string
  entry_id: string | null
  revision: number | null
}
function normDiff(it: unknown, removed: boolean): DiffItem {
  let id: unknown = it
  let rev: unknown = null
  let day = ''
  let text = ''
  if (it && typeof it === 'object') {
    const o = it as Record<string, unknown>
    id = o.entry_id
    rev = o.revision
    day = typeof o.day === 'string' ? o.day : ''
    text = typeof o.text === 'string' ? o.text : typeof o.quote === 'string' ? o.quote : fieldText((o.fields as Record<string, unknown> | undefined)?.title)
  }
  const entry_id = typeof id === 'string' || typeof id === 'number' ? String(id) : null
  const f = entry_id && !removed ? findFact(entry_id) : null
  if (f) {
    day ||= f.day
    text ||= fieldText(f.fields?.title) || f.text
    rev ??= f.revision
  }
  const label = `${day ? `${fmtDay(day)} ` : ''}${text ? excerpt(text, 46) : (entry_id ?? JSON.stringify(it))}`
  return { label, entry_id, revision: typeof rev === 'number' ? rev : rev != null && rev !== '' ? Number(rev) || null : null }
}
const DIFF_KEY = { added: 'diffAdded', removed: 'diffRemoved', changed: 'diffChanged' } as const
const diffParts = computed(() => {
  const d = props.report.revision_diff
  if (!d) return []
  return (['added', 'removed', 'changed'] as const)
    .map((k) => {
      const v = (d as Record<string, unknown>)[k]
      const items = Array.isArray(v) ? v.map((x) => normDiff(x, k === 'removed')) : []
      return { k, n: Array.isArray(v) ? v.length : num(v), items }
    })
    .filter((x) => x.n > 0)
})
const diffOpenable = (k: string, it: DiffItem) => !!it.entry_id && it.revision != null && (k !== 'removed' || !!prevVersion.value)
function openDiff(k: string, it: DiffItem) {
  if (!diffOpenable(k, it)) return
  const p = k === 'removed' ? prevVersion.value : null
  emit('evidence', { entry_id: it.entry_id!, revision: it.revision!, report_id: p?.id, version: p?.version })
}

/* ───── 最想留住的原文 ───── */
const conclusions = computed(() => view.value?.period?.conclusions ?? [])

const reviewLabel = (s: string | null) => (s ? tOr(`reviewState_${s}`, s) : t('unreviewed'))
const kindLabel = computed(() => tOr(`peKind_${props.report.period}`, props.report.period))
</script>

<template>
  <article class="sheet pe-report" :aria-label="title">
    <header class="rp-head">
      <div class="rp-head-main">
        <p class="rp-kicker">{{ kindLabel }}</p>
        <h2 class="rp-title" tabindex="-1">{{ title }}</h2>
        <p class="rp-range">
          {{ fmtRange(report.start, report.end) }}
          <span v-if="report.as_of" class="muted">· {{ t('peAsOf', { time: fmtDateTime(report.as_of) }) }}</span>
        </p>
      </div>
      <div class="rp-stamps">
        <span class="stamp" :class="report.state === 'published' ? 'stamp-pub' : 'stamp-draft'">
          {{ t(report.state === 'published' ? 'peStatePublished' : 'peStateDraft') }}
        </span>
        <span v-if="report.stale" class="stamp stamp-stale">{{ t('peStale') }}</span>
      </div>
    </header>

    <div class="rp-bar">
      <div class="vers" role="group" :aria-label="t('peVersions')">
        <span class="vers-lbl">{{ t('peVersions') }}</span>
        <button
          v-for="v in versions"
          :key="String(v.id)"
          type="button"
          class="ver"
          :class="{ on: sameId(v.id, report.id), pub: v.state === 'published', stale: v.stale }"
          :aria-current="sameId(v.id, report.id) ? 'true' : undefined"
          :title="`${t(v.state === 'published' ? 'peStatePublished' : 'peStateDraft')}${v.stale ? ` · ${t('peStale')}` : ''}`"
          @click="!sameId(v.id, report.id) && emit('version', v.id)"
        >
          {{ t('peVersionShort', { n: v.version }) }}
        </button>
      </div>
      <div class="rp-actions">
        <button v-if="report.period === 'year'" type="button" class="btn btn-sm btn-ghost rp-replay" @click="emit('replay')">
          <History :size="14" aria-hidden="true" />{{ t('peReplay') }}
        </button>
        <button v-if="report.state === 'draft'" type="button" class="btn btn-sm btn-seal" :disabled="!canPublish || publishing" @click="emit('publish')">
          <RefreshCw v-if="publishing" :size="13" class="spin" aria-hidden="true" />
          <Send v-else :size="13" aria-hidden="true" />{{ t('pePublish') }}
        </button>
        <div class="exp" role="group" :aria-label="t('peExport')">
          <Download :size="13" class="exp-ic" aria-hidden="true" />
          <button
            v-for="f in FMTS"
            :key="f"
            type="button"
            class="exp-btn"
            :disabled="!!exporting"
            :aria-label="`${t('peExport')} ${f.toUpperCase()}`"
            @click="emit('export', f)"
          >
            <RefreshCw v-if="exporting === f" :size="11" class="spin" aria-hidden="true" />{{ f.toUpperCase() }}
          </button>
        </div>
      </div>
    </div>
    <p v-if="report.state === 'draft' && !canPublish && !report.stale" class="muted rp-note">{{ t('peNotLatestDraft') }}</p>

    <div v-if="report.stale" class="notice notice-warn rp-block" role="status">
      <TriangleAlert :size="16" aria-hidden="true" />
      <span class="grow">{{ t('peStaleHint') }}</span>
      <button type="button" class="btn btn-sm" :disabled="generating" @click="emit('regenerate')">
        <RefreshCw :size="13" :class="{ spin: generating }" aria-hidden="true" />{{ t('peRegenerate') }}
      </button>
    </div>

    <section v-if="diffParts.length" class="rp-block rp-diff">
      <h3 class="rp-h3">{{ prevVersion ? t('peDiffSince', { n: prevVersion.version }) : t('peDiffTitle') }}</h3>
      <div class="diff-row">
        <details v-for="p in diffParts" :key="p.k" class="diff-part" :class="p.k">
          <summary><span class="diff-n">{{ p.n }}</span>{{ t(DIFF_KEY[p.k]) }}</summary>
          <ul v-if="p.items.length">
            <li v-for="(it, i) in p.items" :key="i">
              <button v-if="diffOpenable(p.k, it)" type="button" class="link-btn diff-link" @click="openDiff(p.k, it)">{{ it.label }}</button>
              <span v-else>{{ it.label }}</span>
            </li>
          </ul>
        </details>
      </div>
    </section>

    <div v-if="isEmpty" class="rp-empty">
      <Botanical kind="seedling" :width="84" animate />
      <p>{{ t('peEmptyReport') }}</p>
    </div>

    <template v-else>
      <dl class="ledger">
        <div v-for="l in ledger" :key="l.k" class="lg" :class="{ warn: l.warn && l.p > 0 }">
          <dt>{{ t(l.key) }}</dt>
          <dd>
            <button
              v-if="l.f && l.p > 0"
              type="button"
              class="lg-num lg-btn"
              :aria-pressed="scopeName === 'period' && isOn(l.f)"
              :aria-label="`${t(l.key)} ${l.p}`"
              @click="setFilter(l.f, '', t(l.key), 'period')"
            >
              {{ l.p }}
            </button>
            <span v-else class="lg-num">{{ l.p }}</span>
            <span class="lg-cum">{{ t('peCumShort', { n: l.c }) }}</span>
          </dd>
        </div>
      </dl>

      <div class="seg rp-scope" role="tablist" :aria-label="t('peScope')">
        <button type="button" role="tab" :aria-selected="scopeName === 'period'" @click="scopeName = 'period'">{{ t('peScopePeriod') }}</button>
        <button type="button" role="tab" :aria-selected="scopeName === 'cumulative'" @click="scopeName = 'cumulative'">{{ t('peScopeCumulative') }}</button>
      </div>

      <div :key="scopeName" class="rp-grid">
        <section v-if="buckets.length > 1" class="rp-sec rp-wide">
          <h3 class="rp-h3">{{ t('peTrend') }}</h3>
          <TrendBars
            :buckets="buckets"
            :active="filter?.kind === 'bucket' ? filter.key : null"
            :label="t('peTrend')"
            @pick="(k) => setFilter('bucket', k, bucketLabel(k))"
          />
        </section>

        <section v-if="statusRows.length" class="rp-sec">
          <h3 class="rp-h3">{{ t('status') }}</h3>
          <div class="stack-bar" role="group" :aria-label="t('status')">
            <button
              v-for="s in statusRows"
              :key="s.key"
              type="button"
              class="seg-part"
              :class="`p-${statusClass(s.key)}`"
              :style="{ flexGrow: s.pct }"
              :aria-pressed="isOn('status', s.key)"
              :aria-label="`${statusLabel(s.key)} ${s.count}`"
              @click="setFilter('status', s.key, statusLabel(s.key))"
            />
          </div>
          <ul class="legend">
            <li v-for="s in statusRows" :key="s.key">
              <button type="button" class="legend-item" :aria-pressed="isOn('status', s.key)" @click="setFilter('status', s.key, statusLabel(s.key))">
                <StatusChip :status="s.key" /><span class="lg-count">{{ s.count }}</span>
              </button>
            </li>
          </ul>
        </section>

        <section v-if="catRows.length" class="rp-sec">
          <h3 class="rp-h3">{{ t('peMainCategory') }}</h3>
          <BarList :rows="catRows" :active="filter?.kind === 'category' ? filter.key : null" @pick="(k) => setFilter('category', k, k || '—')" />
        </section>
      </div>

      <section v-if="projectView.rows.length" class="rp-block rp-projects">
        <h3 class="rp-h3">{{ t('peProjects') }}</h3>
        <ul class="pj-list">
          <li v-for="p in projectView.rows" :key="p.key">
            <button type="button" class="pj" :aria-pressed="isOn('project', p.key)" @click="setFilter('project', p.key, p.name)">
              <span class="pj-name">{{ p.name }}</span>
              <span class="pj-meta">
                <span v-if="p.stage" class="chip chip-leaf">{{ p.stage }}</span>
                <span v-if="p.stale" class="chip chip-ochre">{{ t('peProjectStale') }}</span>
                <span class="muted">{{ t('peProjectMeta', { days: p.days, n: p.n }) }}</span>
              </span>
              <span class="pj-track" aria-hidden="true">
                <span class="pj-band" :style="{ left: `${projectView.band.left}%`, width: `${projectView.band.width}%` }" />
                <span class="pj-seg" :style="{ left: `${p.left}%`, width: `${p.width}%` }" />
              </span>
              <span class="pj-range muted">{{ fmtRange(p.start, p.end) }}</span>
            </button>
          </li>
        </ul>
      </section>

      <section v-if="conclusions.length" class="rp-block rp-keep">
        <h3 class="rp-h3">{{ t('peKeepTitle') }}</h3>
        <ol class="keep-list">
          <li v-for="c in conclusions" :key="`${c.entry_id}:${c.revision}`">
            <button type="button" class="keep" @click="emit('evidence', { entry_id: c.entry_id, revision: c.revision })">
              <span class="keep-text">{{ c.quote }}</span>
              <span class="keep-src">{{ fmtDay(c.day, true) }} · {{ t('peRevisionN', { n: c.revision }) }} · {{ t('peOpenEvidence') }}</span>
            </button>
          </li>
        </ol>
      </section>

      <section ref="factsEl" class="rp-block rp-facts" :aria-label="t('peRecords')">
        <div class="facts-head">
          <h3 class="rp-h3">{{ t('peRecords') }} <span class="count muted">{{ shown.length }}</span></h3>
          <button v-if="filter" type="button" class="chip chip-leaf filter-chip" @click="filter = null; page = 1">
            {{ filter.label }} <X :size="12" aria-hidden="true" /><span class="sr-only">{{ t('peClearFilter') }}</span>
          </button>
        </div>
        <p v-if="paged" class="muted facts-range">{{ t('peShowingRange', { from: from + 1, to: from + visible.length, total: shown.length }) }}</p>
        <p v-if="!shown.length" class="muted facts-none">{{ t('peNoRecords') }}</p>

        <div v-for="g in groups" :key="g.k" class="fact-group">
          <h4 v-if="groups.length > 1 || scopeName === 'cumulative'" class="fg-title">{{ g.k ? fmtMonth(g.k) : '—' }}</h4>
          <ul class="fact-list">
            <li v-for="f in g.items" :key="`${f.entry_id}:${f.revision}`">
              <button type="button" class="fact" @click="emit('evidence', { entry_id: f.entry_id, revision: f.revision })">
                <span class="fact-day">{{ fmtDay(f.day) }}</span>
                <span class="fact-body">
                  <span class="fact-title">{{ fieldText(f.fields?.title) || excerpt(f.text, 70) }}</span>
                  <span class="fact-meta">
                    <StatusChip v-if="f.fields?.status" :status="f.fields.status" />
                    <span v-if="f.fields?.category" class="chip">{{ fieldText(f.fields.category) }}</span>
                    <span v-for="pr in f.projects ?? []" :key="String(pr.id)" class="chip" :class="pr.stale ? 'chip-ochre' : 'chip-slate'">
                      {{ pr.name }}<template v-if="pr.stage"> · {{ pr.stage }}</template>
                    </span>
                    <span v-if="isUnreviewed(f)" class="chip chip-ochre">{{ reviewLabel(f.review_state) }}</span>
                    <span class="muted rev">{{ t('peRevisionN', { n: f.revision }) }}</span>
                  </span>
                </span>
                <Bookmark v-if="f.best" :size="14" class="fact-best" :aria-label="t('bestBadge')" />
              </button>
            </li>
          </ul>
        </div>

        <nav v-if="paged" class="rp-pager" :aria-label="t('pePages')">
          <button type="button" class="btn btn-sm" :disabled="page <= 1" @click="turn(-1)">
            <ChevronLeft :size="14" aria-hidden="true" />{{ t('pePrevPage') }}
          </button>
          <span class="pager-n" aria-live="polite">{{ t('pePageOf', { page, pages }) }}</span>
          <button type="button" class="btn btn-sm" :disabled="page >= pages" @click="turn(1)">
            {{ t('peNextPage') }}<ChevronRight :size="14" aria-hidden="true" />
          </button>
        </nav>
      </section>
    </template>
  </article>
</template>

<style scoped>
.pe-report {
  padding: 30px 38px 36px;
}
.rp-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 18px;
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
.rp-head-main {
  min-width: 0;
}
.rp-kicker {
  font-family: var(--font-hand);
  color: var(--seal);
  letter-spacing: 0.16em;
}
.rp-title {
  margin-top: 2px;
  font-family: var(--font-serif);
  font-size: 28px;
  letter-spacing: 0.04em;
  overflow-wrap: anywhere;
}
.rp-range {
  margin-top: 4px;
  font-size: 13.5px;
  color: var(--ink-2);
}

/* 印记 */
.rp-stamps {
  display: grid;
  justify-items: end;
  gap: 6px;
  flex: none;
}
.stamp {
  display: inline-block;
  padding: 3px 10px;
  border: 2px solid currentColor;
  border-radius: 4px;
  font-family: var(--font-hand);
  font-size: 15px;
  letter-spacing: 0.18em;
  line-height: 1.4;
  transform: rotate(-5deg);
  animation: stamp-in 0.38s var(--ease) both;
}
.stamp-pub {
  color: var(--seal);
  box-shadow: inset 0 0 0 1px currentColor;
  background: rgba(245, 227, 218, 0.4);
}
.stamp-draft {
  color: var(--ink-3);
  border-style: dashed;
}
.stamp-stale {
  color: var(--ochre);
  font-size: 13px;
  transform: rotate(3deg);
  animation-delay: 0.08s;
}
@keyframes stamp-in {
  from {
    opacity: 0;
    transform: rotate(-5deg) scale(1.25);
  }
}

.rp-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  margin-top: 18px;
}
.vers {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.vers-lbl {
  margin-right: 4px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.ver {
  position: relative;
  min-width: 34px;
  padding: 1px 8px;
  border: 1px solid var(--line);
  border-radius: 4px;
  background: transparent;
  font: 500 13px var(--font-num);
  color: var(--ink-2);
  transition: background-color 0.15s, border-color 0.15s;
}
.ver:hover {
  border-color: var(--line-strong);
  background: var(--paper-2);
}
.ver.pub {
  border-color: #e2bfb3;
  color: var(--seal-ink);
}
.ver.stale {
  text-decoration: line-through 1px rgba(122, 92, 20, 0.6);
}
.ver.on {
  background: var(--ink);
  border-color: var(--ink);
  color: var(--paper);
  cursor: default;
}
.ver.on.pub {
  background: var(--seal);
  border-color: var(--seal);
}
.rp-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
/* 年报通往年轮回放的入口：朱红描边，比导出等次要操作醒目，但不抢「发布」 */
.rp-replay {
  border-color: #e2bfb3;
  color: var(--seal-ink);
}
.rp-replay:hover:not(:disabled) {
  border-color: var(--seal);
  background: var(--seal-soft);
  color: var(--seal-ink);
}
.exp {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px 2px 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r);
}
.exp-ic {
  margin-right: 2px;
  color: var(--ink-3);
}
.exp-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  min-height: 26px;
  padding: 2px 8px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  font: 500 12px var(--font-mono);
  color: var(--ink-2);
}
.exp-btn:hover:not(:disabled) {
  background: var(--paper-2);
  color: var(--ink);
}
.exp-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.rp-note {
  margin-top: 8px;
  font-size: 13px;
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

/* 差异 */
.diff-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.diff-part {
  min-width: 140px;
  max-width: 100%;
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
  display: grid;
  gap: 3px;
  margin-top: 6px;
  max-height: 240px;
  overflow: auto;
  color: var(--ink-2);
}
.removed li {
  text-decoration: line-through 1px rgba(155, 47, 34, 0.45);
}
.diff-link {
  text-align: left;
  overflow-wrap: anywhere;
}

.rp-empty {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 48px 16px 36px;
  text-align: center;
  color: var(--ink-2);
}
.rp-empty p {
  font-family: var(--font-hand);
  font-size: 17px;
}

/* 账页 */
.ledger {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  margin: 24px 0 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.lg {
  display: flex;
  flex-direction: column-reverse;
  justify-content: flex-end;
  gap: 2px;
  min-width: 0;
  padding: 12px 10px 10px;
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
  display: grid;
  justify-items: start;
  margin: 0;
}
.lg-num {
  font: 400 28px/1.1 var(--font-num);
  font-variant-numeric: lining-nums tabular-nums;
  color: var(--ink);
}
/* 首项是本期主数字，其余为辅 */
.lg:first-child:not(.warn) .lg-num {
  color: var(--leaf);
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
.lg-cum {
  font-size: 12px;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}

.rp-scope {
  margin-top: 22px;
}
.rp-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 24px 32px;
  margin-top: 20px;
  animation: fade-up 0.32s var(--ease) both;
}
.rp-wide {
  grid-column: 1 / -1;
}
.rp-sec {
  min-width: 0;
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
  transition: transform 0.15s;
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
  gap: 6px 14px;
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

/* 项目进度 */
.rp-projects {
  padding-top: 20px;
  border-top: 1px dashed var(--line);
}
.pj-list {
  display: grid;
  gap: 2px;
}
.pj {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-areas:
    'name meta'
    'track track'
    'range range';
  gap: 4px 12px;
  width: 100%;
  padding: 9px 8px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  text-align: left;
}
.pj:hover {
  background: var(--paper-2);
}
.pj[aria-pressed='true'] {
  background: var(--slate-soft);
}
.pj-name {
  grid-area: name;
  font-family: var(--font-serif);
  font-size: 15px;
  overflow-wrap: anywhere;
}
.pj-meta {
  grid-area: meta;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}
.pj-track {
  grid-area: track;
  position: relative;
  height: 8px;
  border-radius: 4px;
  background: var(--paper-3);
  overflow: hidden;
}
.pj-band {
  position: absolute;
  top: 0;
  bottom: 0;
  background: repeating-linear-gradient(135deg, rgba(166, 63, 43, 0.12) 0 2px, transparent 2px 5px);
}
.pj-seg {
  position: absolute;
  top: 1px;
  bottom: 1px;
  border-radius: 3px;
  background: var(--slate);
  transform-origin: left;
  animation: grow-x 0.6s var(--ease) both;
}
.pj-range {
  grid-area: range;
  font-size: 12px;
}

/* 留住的原文 */
.rp-keep {
  padding-top: 20px;
  border-top: 1px dashed var(--line);
}
.keep-list {
  display: grid;
  gap: 10px;
}
.keep {
  position: relative;
  display: grid;
  gap: 4px;
  width: 100%;
  padding: 12px 34px 12px 18px;
  border: 0;
  border-left: 3px solid var(--margin-red);
  background: #f8f4ea;
  text-align: left;
  transition: background-color 0.15s;
}
.keep::after {
  content: '';
  position: absolute;
  top: -3px;
  right: 12px;
  width: 9px;
  height: 22px;
  background: var(--seal);
  clip-path: polygon(0 0, 100% 0, 100% 100%, 50% 78%, 0 100%);
  opacity: 0.85;
}
.keep:hover {
  background: var(--seal-soft);
}
.keep-text {
  font-family: var(--font-serif);
  font-size: 16px;
  line-height: 1.9;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.keep-src {
  font-size: 12.5px;
  color: var(--seal-ink);
}

/* 所有记录 */
.rp-facts {
  padding-top: 20px;
  border-top: 1px dashed var(--line);
  scroll-margin-top: 20px;
}
.facts-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.facts-head .count {
  font: 500 13px var(--font-num);
}
.filter-chip {
  cursor: pointer;
  max-width: 60%;
  overflow: hidden;
  text-overflow: ellipsis;
}
.facts-range,
.facts-none {
  font-size: 13px;
  margin-bottom: 6px;
}
.fact-group + .fact-group {
  margin-top: 16px;
}
.fg-title {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 4px 8px;
  background: var(--paper);
  font-family: var(--font-serif);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-3);
  border-bottom: 1px solid var(--line);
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
  padding: 9px 8px;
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
.fact-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.fact-meta .chip {
  white-space: normal;
  overflow-wrap: anywhere;
}
.rev {
  font-size: 12px;
}
.fact-best {
  color: var(--seal);
  margin-top: 4px;
}
.rp-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  margin-top: 16px;
}
.pager-n {
  font: 500 13.5px var(--font-num);
  color: var(--ink-2);
}

@keyframes fade-up {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
}
@keyframes grow-x {
  from {
    transform: scaleX(0);
  }
}

@media (max-width: 1080px) {
  .ledger {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .lg:nth-child(4) {
    border-left: 0;
  }
  .lg:nth-child(n + 4) {
    border-top: 1px solid var(--rule);
  }
}
@media (max-width: 760px) {
  .pe-report {
    padding: 22px 16px 26px;
  }
  .rp-title {
    font-size: 22px;
  }
  .rp-head {
    flex-wrap: wrap;
  }
  .rp-stamps {
    display: flex;
    justify-items: start;
  }
  .rp-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .lg-num {
    font-size: 23px;
  }
  .pj {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas: 'name' 'meta' 'track' 'range';
  }
  .pj-meta {
    justify-content: flex-start;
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
    justify-content: center;
    min-height: 40px;
  }

  /* 触控目标 */
  .ver {
    min-width: 44px;
    min-height: 36px;
  }
  .vers {
    gap: 6px;
  }
  .rp-actions .btn,
  .rp-block .btn,
  .rp-pager .btn {
    min-height: 40px;
  }
  .exp-btn {
    min-height: 36px;
    padding: 2px 12px;
  }
  .lg-btn {
    padding: 4px 6px;
    margin: -4px 0 -4px -6px;
  }
  .stack-bar {
    height: 22px;
  }
  .legend-item {
    min-height: 36px;
    padding: 4px 8px;
  }
  .diff-part summary {
    padding: 5px 0;
  }
  .filter-chip {
    padding-top: 6px;
    padding-bottom: 6px;
  }
}
.pj:focus-visible,
.keep:focus-visible,
.fact:focus-visible {
  outline-offset: -2px;
}
:root.motion-reduced .stamp,
:root.motion-reduced .rp-grid,
:root.motion-reduced .pj-seg {
  animation: none;
}
</style>
