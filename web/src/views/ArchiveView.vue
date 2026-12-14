<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { CalendarDays, FilePenLine, ListTree, RefreshCw, Search, X } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import EntryMeta from '../components/EntryMeta.vue'
import LoadState from '../components/LoadState.vue'
import MonthCalendar from '../components/MonthCalendar.vue'
import { t } from '../i18n'
import { call, errMsg } from '../api'
import { app, bump, openEntry, toast, today } from '../store'
import { go, route } from '../router'
import type { Entry } from '../types'
import { byDayDesc, excerpt, fieldText, fmtDay, fmtMonth, fmtWeekday, mergedFields, parseDay } from '../util'

const q = ref('')
const start = ref('')
const end = ref('')
const category = ref('')
const mode = ref<'timeline' | 'calendar'>(route.value.query.view === 'calendar' ? 'calendar' : 'timeline')

const rows = ref<Entry[]>([])
const state = ref<'loading' | 'ok' | 'error'>('loading')
const err = ref('')
const selected = reactive(new Set<string>())
const busy = ref(false)
const month = ref(today().slice(0, 7))
const pickDay = ref<string | null>(today())
const searchEl = ref<HTMLInputElement | null>(null)

let seq = 0
let poll: number | undefined
let qTimer: number | undefined

const hasFilters = computed(() => !!(q.value.trim() || start.value || end.value || category.value))

async function load(quiet = false) {
  const my = ++seq
  if (!quiet) state.value = 'loading'
  const body: Record<string, string> = {}
  if (q.value.trim()) body.q = q.value.trim()
  if (start.value) body.start = start.value
  if (end.value) body.end = end.value
  if (category.value) body.category = category.value
  try {
    const r = (await call<Entry[]>('entries', body)) ?? []
    if (my !== seq) return
    rows.value = r.slice().sort(byDayDesc)
    state.value = 'ok'
    const ids = new Set(r.map((e) => e.id))
    for (const id of [...selected]) if (!ids.has(id)) selected.delete(id)
    if (!quiet) jumpToHit()
  } catch (e) {
    if (my !== seq) return
    if (!quiet || state.value !== 'ok') {
      state.value = 'error'
      err.value = errMsg(e)
    }
  }
  clearTimeout(poll)
  if (rows.value.some((e) => e.job === 'pending' || e.job === 'running')) poll = window.setTimeout(() => load(true), 5000)
}

watch(q, () => {
  clearTimeout(qTimer)
  qTimer = window.setTimeout(() => load(), 280)
})
watch([start, end, category], () => load())
watch(
  () => app.version,
  () => load(true),
)

function clearFilters() {
  q.value = ''
  start.value = ''
  end.value = ''
  category.value = ''
}

/* 时间线分组：月 → 日 */
const groups = computed(() => {
  const months: { key: string; days: { day: string; entries: Entry[] }[] }[] = []
  for (const e of rows.value) {
    const mk = e.day.slice(0, 7)
    let m = months[months.length - 1]
    if (!m || m.key !== mk) months.push((m = { key: mk, days: [] }))
    let d = m.days[m.days.length - 1]
    if (!d || d.day !== e.day) m.days.push((d = { day: e.day, entries: [] }))
    d.entries.push(e)
  }
  return months
})

const marks = computed(() => {
  const out: Record<string, { n: number; best: boolean }> = {}
  for (const e of rows.value) {
    const m = (out[e.day] ??= { n: 0, best: false })
    m.n++
    if (e.best) m.best = true
  }
  return out
})
const dayEntries = computed(() => (pickDay.value ? rows.value.filter((e) => e.day === pickDay.value) : []))

/* 日历 + 筛选：当前选中日没有命中时，跳到最近的命中日并切到它所在的月份。
   只在筛选变化（非静默加载）和切到日历时调用；后台刷新、手动翻月不会触发。 */
function jumpToHit() {
  if (mode.value !== 'calendar' || !hasFilters.value || !rows.value.length) return
  const cur = pickDay.value ?? `${month.value}-01`
  if (marks.value[cur]) return
  const at = parseDay(cur).getTime()
  let best = rows.value[0].day
  let gap = Infinity
  for (const day of Object.keys(marks.value)) {
    const g = Math.abs(parseDay(day).getTime() - at)
    if (g < gap) {
      gap = g
      best = day
    }
  }
  pickDay.value = best
  month.value = best.slice(0, 7)
}
watch(mode, jumpToHit)

const catOptions = computed(() => {
  const act = app.categories.filter((c) => c.active && !c.merged_into)
  const roots = act.filter((c) => !c.parent_id)
  const out: { name: string; depth: number }[] = []
  for (const r of roots) {
    out.push({ name: r.name, depth: 0 })
    for (const c of act.filter((x) => x.parent_id === r.id)) out.push({ name: c.name, depth: 1 })
  }
  for (const c of act) if (c.parent_id && !roots.some((r) => r.id === c.parent_id)) out.push({ name: c.name, depth: 0 })
  return out
})

function toggle(id: string) {
  if (selected.has(id)) selected.delete(id)
  else selected.add(id)
}
function selectAll() {
  for (const e of mode.value === 'calendar' ? dayEntries.value : rows.value) selected.add(e.id)
}
async function reanalyze() {
  if (!selected.size) return
  busy.value = true
  try {
    await call('reanalyze', { entry_ids: [...selected] })
    toast(t('analysisPending'), 'info')
    selected.clear()
    bump()
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    busy.value = false
  }
}

const titleOf = (e: Entry) => fieldText(mergedFields(e).values.title)

function onGlobalKey(ev: KeyboardEvent) {
  const tag = (ev.target as HTMLElement)?.tagName
  if (ev.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) && !app.detail && !app.confirm) {
    ev.preventDefault()
    searchEl.value?.focus()
  }
}

onMounted(() => {
  load()
  window.addEventListener('keydown', onGlobalKey)
})
onBeforeUnmount(() => {
  clearTimeout(poll)
  clearTimeout(qTimer)
  window.removeEventListener('keydown', onGlobalKey)
})
</script>

<template>
  <div class="page archive">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">{{ t('archiveTitle') }}</h1>
        <p class="hint">{{ t('archiveHint') }}</p>
      </div>
      <div class="seg" role="group" :aria-label="t('archiveTitle')">
        <button type="button" :aria-pressed="mode === 'timeline'" @click="mode = 'timeline'">
          <ListTree :size="15" aria-hidden="true" />{{ t('timeline') }}
        </button>
        <button type="button" :aria-pressed="mode === 'calendar'" @click="mode = 'calendar'">
          <CalendarDays :size="15" aria-hidden="true" />{{ t('calendar') }}
        </button>
      </div>
    </header>

    <form class="filters" role="search" @submit.prevent="load()">
      <label class="f-search">
        <Search :size="16" aria-hidden="true" />
        <span class="sr-only">{{ t('search') }}</span>
        <input ref="searchEl" v-model="q" type="search" :placeholder="t('searchPlaceholder')" />
        <kbd aria-hidden="true">/</kbd>
      </label>
      <label class="field f-date">
        <span class="label">{{ t('dateStart') }}</span>
        <input v-model="start" type="date" class="input" :max="end || today()" />
      </label>
      <label class="field f-date">
        <span class="label">{{ t('dateEnd') }}</span>
        <input v-model="end" type="date" class="input" :min="start || undefined" :max="today()" />
      </label>
      <label class="field f-cat">
        <span class="label">{{ t('category') }}</span>
        <select v-model="category" class="select">
          <option value="">{{ t('allCategories') }}</option>
          <option v-for="c in catOptions" :key="c.name + c.depth" :value="c.name">{{ c.depth ? '— ' : '' }}{{ c.name }}</option>
        </select>
      </label>
      <button v-if="hasFilters" type="button" class="btn btn-ghost f-clear" @click="clearFilters">
        <X :size="15" aria-hidden="true" />{{ t('clearFilters') }}
      </button>
    </form>

    <LoadState v-if="state !== 'ok'" :state="state" :error="err" lines @retry="load()" />

    <!-- 日历 -->
    <div v-else-if="mode === 'calendar'" class="cal-layout">
      <section class="sheet cal-sheet">
        <MonthCalendar v-model:month="month" :marks="marks" :selected="pickDay" :today="today()" @select="pickDay = $event" />
      </section>
      <section class="cal-day" aria-live="polite">
        <template v-if="pickDay">
          <h2 class="sec-title">{{ fmtDay(pickDay, true) }} <span class="count">{{ fmtWeekday(pickDay) }}</span></h2>
          <ul v-if="dayEntries.length" class="tl-entries">
            <li v-for="e in dayEntries" :key="e.id" class="tl-entry" :class="{ best: e.best, sel: selected.has(e.id) }">
              <input type="checkbox" class="tl-check" :checked="selected.has(e.id)" :aria-label="excerpt(e.text, 30)" @change="toggle(e.id)" />
              <button type="button" class="tl-body" @click="openEntry(e)">
                <span v-if="titleOf(e)" class="tl-title">{{ titleOf(e) }}</span>
                <span class="tl-text">{{ e.text }}</span>
                <EntryMeta :entry="e" plain />
              </button>
              <span v-if="e.best" class="ribbon ribbon-sm" :title="t('bestBadge')" />
            </li>
          </ul>
          <div v-else class="cal-empty">
            <p class="muted">{{ hasFilters ? t('noResults') : t('emptyDay') }}</p>
            <button v-if="pickDay <= today()" type="button" class="btn btn-sm" @click="go('today', pickDay === today() ? {} : { day: pickDay })">
              <FilePenLine :size="14" aria-hidden="true" />{{ pickDay === today() ? t('navToday') : t('backfillThisDay') }}
            </button>
          </div>
        </template>
      </section>
    </div>

    <!-- 空 -->
    <div v-else-if="!rows.length" class="empty sheet empty-sheet">
      <Botanical :kind="hasFilters ? 'fern' : 'seedling'" :width="hasFilters ? 90 : 150" animate />
      <p>{{ hasFilters ? t('noResults') : t('emptyArchive') }}</p>
      <button v-if="hasFilters" type="button" class="btn" @click="clearFilters">{{ t('clearFilters') }}</button>
      <button v-else type="button" class="btn btn-primary" @click="go('today')">
        <FilePenLine :size="15" aria-hidden="true" />{{ t('navToday') }}
      </button>
    </div>

    <!-- 时间线 -->
    <div v-else class="timeline">
      <section v-for="m in groups" :key="m.key" class="tl-month">
        <h2 class="tl-month-title">{{ fmtMonth(m.key) }}</h2>
        <div v-for="d in m.days" :key="d.day" class="tl-day">
          <div class="tl-day-head">
            <span class="tl-day-num">{{ Number(d.day.slice(8)) }}</span>
            <span class="tl-day-week">{{ fmtWeekday(d.day) }}</span>
          </div>
          <ul class="tl-entries">
            <li v-for="e in d.entries" :key="e.id" class="tl-entry" :class="{ best: e.best, sel: selected.has(e.id) }">
              <input type="checkbox" class="tl-check" :checked="selected.has(e.id)" :aria-label="excerpt(e.text, 30)" @change="toggle(e.id)" />
              <button type="button" class="tl-body" @click="openEntry(e)">
                <span v-if="titleOf(e)" class="tl-title">{{ titleOf(e) }}</span>
                <span class="tl-text">{{ e.text }}</span>
                <EntryMeta :entry="e" plain />
              </button>
              <span v-if="e.best" class="ribbon ribbon-sm" :title="t('bestBadge')" />
            </li>
          </ul>
        </div>
      </section>
    </div>

    <Transition name="bar">
      <div v-if="selected.size" class="select-bar" role="region" :aria-label="t('selectedCount', { n: selected.size })">
        <span class="sb-count">{{ t('selectedCount', { n: selected.size }) }}</span>
        <button type="button" class="btn btn-ghost btn-sm" @click="selectAll">{{ t('selectAll') }}</button>
        <button type="button" class="btn btn-ghost btn-sm" @click="selected.clear()">{{ t('clearSelection') }}</button>
        <button type="button" class="btn btn-leaf btn-sm" :disabled="busy" @click="reanalyze">
          <RefreshCw :size="14" :class="{ spin: busy }" aria-hidden="true" />{{ t('reanalyze') }}
        </button>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
  margin-bottom: 30px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--line);
}
.f-search {
  flex: 1 1 280px;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 40px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: #fffdf8;
  color: var(--ink-3);
}
.f-search:focus-within {
  border-color: var(--leaf);
  box-shadow: 0 0 0 3px var(--leaf-soft);
}
.f-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  outline: none;
  color: var(--ink);
  min-height: 38px;
}
.f-date {
  width: 158px;
}
.f-cat {
  width: 170px;
}

/* 时间线 */
.tl-month + .tl-month {
  margin-top: 40px;
}
.tl-month-title {
  position: sticky;
  top: 0;
  z-index: 2;
  margin-bottom: 14px;
  padding: 10px 0 8px;
  font-family: var(--font-serif);
  font-size: 20px;
  letter-spacing: 0.1em;
  background: var(--desk);
  border-bottom: 1px solid rgba(120, 100, 60, 0.1);
}
.tl-day {
  display: grid;
  grid-template-columns: 82px minmax(0, 1fr);
  gap: 18px;
  padding: 6px 0 18px;
}
.tl-day-head {
  position: relative;
  display: grid;
  justify-items: end;
  align-content: start;
  padding-top: 10px;
  padding-right: 18px;
  border-right: 1px solid var(--line);
}
.tl-day-head::after {
  content: '';
  position: absolute;
  right: -4px;
  top: 20px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--desk);
  border: 1.5px solid var(--leaf-2);
}
.tl-day-num {
  font: 400 28px/1 var(--font-num);
}
.tl-day-week {
  font-size: 12.5px;
  color: var(--ink-3);
  margin-top: 4px;
}
.tl-entries {
  display: grid;
  gap: 10px;
}
.tl-entry {
  position: relative;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 0 0 0 14px;
  background: var(--paper);
  border: 1px solid rgba(120, 100, 60, 0.13);
  border-radius: 3px;
  transition: box-shadow 0.18s, border-color 0.18s;
}
.tl-entry:hover {
  box-shadow: 0 10px 24px -18px rgba(70, 50, 20, 0.45);
}
.tl-entry.sel {
  border-color: var(--leaf-2);
  box-shadow: inset 3px 0 0 var(--leaf-2);
}
.tl-entry.best {
  background: #fdf8f2;
}
.tl-check {
  flex: none;
  width: 16px;
  height: 16px;
  margin: 18px 0 0;
  accent-color: var(--leaf);
  cursor: pointer;
}
.tl-body {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 6px;
  padding: 14px 40px 14px 2px;
  border: 0;
  background: transparent;
  text-align: left;
  border-radius: 3px;
}
.tl-body:focus-visible {
  outline-offset: -2px;
}
.tl-title {
  font-family: var(--font-serif);
  font-weight: 600;
  font-size: 15.5px;
}
.tl-text {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-family: var(--font-serif);
  font-size: 15px;
  line-height: 1.8;
  color: var(--ink-2);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* 日历 */
.cal-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 28px;
  align-items: start;
}
.cal-sheet {
  padding: 18px 20px 22px;
}
.cal-day .sec-title {
  margin: 6px 0 14px;
}
.cal-empty {
  display: grid;
  justify-items: start;
  gap: 12px;
  padding: 18px 0;
}

.empty-sheet {
  padding: 64px 20px 56px;
}

/* 批量栏 */
.select-bar {
  position: fixed;
  left: calc(50% + var(--nav-w) / 2);
  bottom: 22px;
  z-index: 20;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 8px 8px 18px;
  border-radius: 999px;
  background: var(--ink);
  color: var(--paper);
  box-shadow: var(--shadow-pop);
  transform: translateX(-50%);
}
.select-bar .btn-ghost {
  color: #e8e1d3;
}
.select-bar .btn-ghost:hover {
  background: rgba(255, 255, 255, 0.1);
  color: #fff;
}
.sb-count {
  margin-right: 8px;
  font-size: 14px;
  white-space: nowrap;
}
.bar-enter-active,
.bar-leave-active {
  transition: opacity 0.2s, transform 0.25s var(--ease);
}
.bar-enter-from,
.bar-leave-to {
  opacity: 0;
  transform: translate(-50%, 12px);
}

@media (max-width: 900px) {
  .cal-layout {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .f-date,
  .f-cat {
    width: calc(50% - 6px);
  }
  .f-cat {
    width: 100%;
  }
  .tl-day {
    grid-template-columns: 1fr;
    gap: 6px;
  }
  .tl-day-head {
    display: flex;
    align-items: baseline;
    gap: 8px;
    justify-items: start;
    padding: 0;
    border: 0;
  }
  .tl-day-head::after {
    display: none;
  }
  .tl-day-num {
    font-size: 22px;
  }
  .cal-sheet {
    padding: 12px;
  }
  .select-bar {
    left: 50%;
    bottom: calc(72px + env(safe-area-inset-bottom));
    max-width: calc(100vw - 16px);
    flex-wrap: wrap;
    justify-content: center;
    border-radius: 16px;
  }
}
</style>
