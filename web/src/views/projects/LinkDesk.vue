<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, watchEffect } from 'vue'
import { ArrowLeft, BookOpenText, CalendarRange, Link2, Plus, RefreshCw, Search, TriangleAlert, Unlink, X } from 'lucide-vue-next'
import LoadState from '../../components/LoadState.vue'
import Hl from './Hl.vue'
import { t } from '../../i18n'
import { reducedMotion } from '../../motion'
import { call, errMsg } from '../../api'
import { app, ask, openEntryById, toast, today } from '../../store'
import type { Entry, Id } from '../../types'
import { addDays, byDayDesc, fmtDay, fmtWeekday } from '../../util'
import {
  allTimelinesReady,
  ensureAllTimelines,
  linksOf,
  mutate,
  nameTaken,
  pj,
  sid,
  type Link,
  type Suggestion,
} from './model'

const props = defineProps<{ entry?: string }>()
const emit = defineEmits<{ (e: 'open-project', id: Id): void }>()

/* ── 搜索 ── */
const q = ref('')
const start = ref('')
const end = ref('')
const showDates = ref(false)
const rows = ref<Entry[]>([])
const rowsState = ref<'loading' | 'ok' | 'error'>('loading')
const rowsErr = ref('')
const limit = ref(20)
const qEl = ref<HTMLInputElement | null>(null)
const listEl = ref<HTMLElement | null>(null)
let seq = 0
let qTimer: number | undefined

const isRecent = computed(() => !q.value.trim() && !start.value && !end.value)
const shown = computed(() => rows.value.slice(0, limit.value))

async function search() {
  const my = ++seq
  rowsState.value = 'loading'
  const body: Record<string, string> = {}
  const qq = q.value.trim()
  if (qq) body.q = qq
  if (start.value) body.start = start.value
  if (end.value) body.end = end.value
  if (isRecent.value) {
    body.start = addDays(today(), -13)
    body.end = today()
  }
  try {
    const r = (await call<Entry[]>('entries', body)) ?? []
    if (my !== seq) return
    rows.value = r.slice().sort(byDayDesc)
    limit.value = 20
    rowsState.value = 'ok'
  } catch (e) {
    if (my !== seq) return
    rowsState.value = 'error'
    rowsErr.value = errMsg(e)
  }
}

watch(q, () => {
  clearTimeout(qTimer)
  qTimer = window.setTimeout(search, 280)
})
watch([start, end], () => search())

function clearDates() {
  start.value = ''
  end.value = ''
  showDates.value = false
}

function rowButtons(): HTMLElement[] {
  return Array.from(listEl.value?.querySelectorAll<HTMLElement>('.d-row') ?? [])
}
function focusFirst() {
  rowButtons()[0]?.focus()
}
function onListKey(ev: KeyboardEvent) {
  if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return
  const list = rowButtons()
  const i = list.indexOf(document.activeElement as HTMLElement)
  if (i < 0) return
  ev.preventDefault()
  if (ev.key === 'ArrowUp' && i === 0) return qEl.value?.focus()
  list[Math.max(0, Math.min(list.length - 1, i + (ev.key === 'ArrowDown' ? 1 : -1)))]?.focus()
}

/* ── 当前记录 ── */
const focus = ref<Entry | null>(null)
const focusState = ref<'loading' | 'ok' | 'error'>('ok')
const focusErr = ref('')
const focusEl = ref<HTMLElement | null>(null)
const sugs = ref<Suggestion[] | null>(null)
const sugState = ref<'loading' | 'ok' | 'error'>('ok')
const stage = ref('')
const pick = ref('')
const newName = ref('')
const newErr = ref('')
const busy = ref<string | null>(null)
let lastFocusId = ''

async function loadSuggestions(id: string) {
  sugState.value = 'loading'
  try {
    const r = (await call<Suggestion[]>('project_suggestions', { entry_id: id })) ?? []
    if (focus.value?.id !== id) return
    sugs.value = r
    sugState.value = 'ok'
  } catch {
    if (focus.value?.id === id) sugState.value = 'error'
  }
}

async function focusEntry(e: Entry | string) {
  const id = typeof e === 'string' ? e : e.id
  lastFocusId = id
  focus.value = typeof e === 'string' ? null : e
  focusState.value = typeof e === 'string' ? 'loading' : 'ok'
  sugs.value = null
  stage.value = ''
  pick.value = ''
  newName.value = ''
  newErr.value = ''
  try {
    const fresh = await call<Entry>('entry', { entry_id: id })
    if (lastFocusId !== id) return
    focus.value = fresh
    focusState.value = 'ok'
    loadSuggestions(id)
  } catch (err) {
    if (lastFocusId !== id) return
    if (!focus.value) {
      focusState.value = 'error'
      focusErr.value = errMsg(err)
    } else loadSuggestions(id)
  }
  await nextTick()
  focusEl.value?.focus({ preventScroll: true })
  focusEl.value?.closest('.desk')?.scrollIntoView({ block: 'start', behavior: reducedMotion.value ? 'auto' : 'smooth' })
}

async function unfocus() {
  const id = focus.value?.id
  focus.value = null
  lastFocusId = ''
  focusState.value = 'ok'
  await nextTick()
  const btn = rowButtons().find((b) => b.dataset.id === id)
  ;(btn ?? qEl.value)?.focus()
}

watch(
  () => props.entry,
  (v) => {
    if (v) focusEntry(v)
  },
  { immediate: true },
)

/* 详情里改过原文后刷新当前记录，以便看到“原文已改” */
watch(
  () => app.version,
  async () => {
    const id = focus.value?.id
    if (!id) return search()
    try {
      const fresh = await call<Entry>('entry', { entry_id: id })
      if (focus.value?.id === id) focus.value = fresh
    } catch {
      /* 静默：下次操作再取 */
    }
  },
)

watchEffect(() => {
  if (pj.state && (focus.value || rows.value.length)) ensureAllTimelines()
})

const ready = computed(() => allTimelinesReady())
const links = computed<Link[]>(() => (focus.value ? linksOf(focus.value.id) : []))
const linkedIds = computed(() => new Set(links.value.map((l) => sid(l.project.id))))
const freshSugs = computed(() => (sugs.value ?? []).filter((s) => !linkedIds.value.has(sid(s.id))))
const pickable = computed(() => (pj.state?.projects ?? []).filter((p) => !linkedIds.value.has(sid(p.id))))
const stageOptions = computed(() => {
  const s = new Set<string>()
  for (const tl of Object.values(pj.timelines)) for (const e of tl.entries) if (e.stage) s.add(e.stage)
  return [...s].sort()
})
const isStale = (l: Link) => l.item.stale || (!!focus.value && l.item.confirmed_revision !== focus.value.revision)

async function link(pid: Id, name: string) {
  const f = focus.value
  if (!f) return
  busy.value = `link:${sid(pid)}`
  const ok = await mutate('project_link', { project_id: pid, entry_id: f.id, revision: f.revision, stage: stage.value.trim() }, [pid])
  busy.value = null
  if (ok) {
    toast(t('prLinked', { name }))
    if (sid(pid) === pick.value) pick.value = ''
  }
}

async function linkPicked() {
  const p = pickable.value.find((x) => sid(x.id) === pick.value)
  if (p) await link(p.id, p.name)
}

async function createAndLink() {
  const name = newName.value.trim()
  newErr.value = ''
  if (!name) return void (newErr.value = t('prNameRequired'))
  if (nameTaken(name)) return void (newErr.value = t('prNameTaken'))
  busy.value = 'create'
  const ok = await mutate('project_save', { name, aliases: [] }, [])
  busy.value = null
  if (!ok) return
  const p = pj.state?.projects.find((x) => x.name === name)
  newName.value = ''
  if (p) await link(p.id, p.name)
}

async function refreshLink(l: Link) {
  const f = focus.value
  if (!f) return
  const ok = await ask({
    title: t('prConfirmLatestTitle'),
    message: t('prConfirmLatestMsg', { name: l.project.name }),
    confirm: t('prConfirmLatest'),
  })
  if (!ok) return
  busy.value = `fix:${sid(l.project.id)}`
  if (await mutate('project_link', { project_id: l.project.id, entry_id: f.id, revision: f.revision, stage: l.item.stage || '' }, [l.project.id]))
    toast(t('success'))
  busy.value = null
}

async function unlink(l: Link) {
  const f = focus.value
  if (!f) return
  const ok = await ask({
    title: t('prRemoveTitle'),
    message: t('prRemoveMsg', { name: l.project.name }),
    confirm: t('prRemove'),
    danger: true,
  })
  if (!ok) return
  busy.value = `rm:${sid(l.project.id)}`
  if (await mutate('project_remove', { project_id: l.project.id, entry_id: f.id, revision: f.revision }, [l.project.id]))
    toast(t('prRemoved', { name: l.project.name }))
  busy.value = null
}

const rootEl = ref<HTMLElement | null>(null)

function onGlobalKey(ev: KeyboardEvent) {
  const tag = (ev.target as HTMLElement)?.tagName
  if (!rootEl.value?.offsetParent) return // 所在标签页被隐藏
  if (ev.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) && !app.detail && !app.confirm) {
    ev.preventDefault()
    if (focus.value) unfocus()
    nextTick(() => qEl.value?.focus())
  }
}

onMounted(() => {
  search()
  window.addEventListener('keydown', onGlobalKey)
})
onBeforeUnmount(() => {
  clearTimeout(qTimer)
  window.removeEventListener('keydown', onGlobalKey)
})
</script>

<template>
  <section ref="rootEl" class="sheet desk" aria-labelledby="pr-desk-h">
    <header class="desk-head">
      <h2 id="pr-desk-h" class="sec-title">{{ t('prDeskTitle') }}</h2>
      <span class="chip chip-slate">{{ t('prScopeSingle') }}</span>
    </header>

    <Transition name="swap" mode="out-in">
      <!-- 搜索与近期记录 -->
      <div v-if="!focus && focusState !== 'loading' && focusState !== 'error'" key="list" class="d-list">
        <form class="d-search" role="search" @submit.prevent="search()">
          <label class="d-q">
            <Search :size="16" aria-hidden="true" />
            <span class="sr-only">{{ t('search') }}</span>
            <input ref="qEl" v-model="q" type="search" :placeholder="t('prSearchPlaceholder')" @keydown.down.prevent="focusFirst" />
            <kbd aria-hidden="true">/</kbd>
          </label>
          <button type="button" class="btn btn-ghost btn-sm" :aria-expanded="showDates" aria-controls="pr-dates" @click="showDates = !showDates">
            <CalendarRange :size="15" aria-hidden="true" />{{ t('prDateRange') }}
          </button>
        </form>
        <div v-if="showDates" id="pr-dates" class="d-dates">
          <label class="field">
            <span class="label">{{ t('dateStart') }}</span>
            <input v-model="start" type="date" class="input" :max="end || today()" />
          </label>
          <label class="field">
            <span class="label">{{ t('dateEnd') }}</span>
            <input v-model="end" type="date" class="input" :min="start || undefined" :max="today()" />
          </label>
          <button v-if="start || end" type="button" class="btn btn-ghost btn-sm" @click="clearDates">
            <X :size="14" aria-hidden="true" />{{ t('clearFilters') }}
          </button>
        </div>

        <p class="d-caption" aria-live="polite">
          {{ isRecent ? t('prRecentLabel') : rowsState === 'ok' ? t('prResultCount', { n: rows.length }) : '' }}
        </p>

        <LoadState v-if="rowsState !== 'ok'" :state="rowsState" :error="rowsErr" @retry="search()" />
        <p v-else-if="!rows.length" class="d-empty hand">{{ isRecent ? t('prRecentEmpty') : t('noResults') }}</p>
        <ul v-else ref="listEl" class="d-results" @keydown="onListKey">
          <li v-for="e in shown" :key="e.id">
            <button type="button" class="d-row" :data-id="e.id" @click="focusEntry(e)">
              <span class="d-day">
                <span class="d-day-n">{{ fmtDay(e.day, e.day.slice(0, 4) !== today().slice(0, 4)) }}</span>
                <span class="d-day-w">{{ fmtWeekday(e.day) }}</span>
              </span>
              <span class="d-text"><Hl :text="e.text" :q="q" :n="90" /></span>
              <span class="d-links">
                <template v-if="ready">
                  <span v-for="l in linksOf(e.id)" :key="sid(l.project.id)" class="chip chip-leaf">{{ l.project.name }}</span>
                  <span v-if="!linksOf(e.id).length" class="d-unfiled">{{ t('prUnfiled') }}</span>
                </template>
              </span>
            </button>
          </li>
        </ul>
        <button v-if="rows.length > limit" type="button" class="btn btn-ghost btn-sm d-more" @click="limit += 20">
          {{ t('prShowMore', { n: rows.length - limit }) }}
        </button>
      </div>

      <!-- 载入指定记录 -->
      <div v-else-if="!focus" key="wait" class="d-wait">
        <LoadState :state="focusState" :error="focusErr" @retry="entry && focusEntry(entry)" />
        <button v-if="focusState === 'error'" type="button" class="btn btn-ghost btn-sm" @click="unfocus">
          <ArrowLeft :size="15" aria-hidden="true" />{{ t('prBackToSearch') }}
        </button>
      </div>

      <!-- 当前记录：放入项目 -->
      <div v-else key="focus" class="fc">
        <div class="fc-top">
          <button type="button" class="btn btn-ghost btn-sm" @click="unfocus">
            <ArrowLeft :size="15" aria-hidden="true" />{{ t('prBackToSearch') }}
          </button>
          <span class="fc-date">{{ fmtDay(focus.day, true) }} · {{ fmtWeekday(focus.day) }}</span>
          <span class="chip">{{ t('revision') }} {{ focus.revision }}</span>
          <button type="button" class="btn btn-ghost btn-sm fc-open" @click="openEntryById(focus.id, focus.day)">
            <BookOpenText :size="15" aria-hidden="true" />{{ t('openEvidence') }}
          </button>
        </div>

        <blockquote ref="focusEl" class="fc-text" tabindex="-1" :aria-label="t('prCurrentEntry')">{{ focus.text }}</blockquote>

        <div class="fc-cols">
          <section class="fc-sec" aria-labelledby="pr-in-h">
            <h3 id="pr-in-h" class="fc-h">{{ t('prInProjects') }}</h3>
            <p v-if="!ready" class="loading-line">{{ t('loading') }}</p>
            <p v-else-if="!links.length" class="fc-none hand">{{ t('prNotInAny') }}</p>
            <TransitionGroup v-else tag="ul" name="pop" class="fc-linked">
              <li v-for="l in links" :key="sid(l.project.id)" class="fc-link" :class="{ stale: isStale(l) }">
                <button type="button" class="fc-pname" @click="emit('open-project', l.project.id)">{{ l.project.name }}</button>
                <span v-if="l.item.stage" class="chip chip-ghost">{{ l.item.stage }}</span>
                <span v-if="isStale(l)" class="chip chip-ochre">
                  <TriangleAlert :size="11" aria-hidden="true" />{{ t('prStale', { from: l.item.confirmed_revision, to: focus.revision }) }}
                </span>
                <span class="fc-acts">
                  <button
                    v-if="isStale(l)"
                    type="button"
                    class="btn btn-ghost btn-sm"
                    :disabled="busy === `fix:${sid(l.project.id)}`"
                    @click="refreshLink(l)"
                  >
                    <RefreshCw :size="13" aria-hidden="true" />{{ t('prConfirmLatest') }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    :disabled="busy === `rm:${sid(l.project.id)}`"
                    @click="unlink(l)"
                  >
                    <Unlink :size="13" aria-hidden="true" />{{ t('prRemove') }}
                  </button>
                </span>
              </li>
            </TransitionGroup>
          </section>

          <section class="fc-sec" aria-labelledby="pr-put-h">
            <h3 id="pr-put-h" class="fc-h">{{ t('prPutInto') }}</h3>

            <label class="field fc-stage">
              <span class="label">{{ t('prStageOptional') }}</span>
              <input v-model="stage" class="input" list="pr-stage-opts" maxlength="40" :placeholder="t('prStagePlaceholder')" />
              <datalist id="pr-stage-opts">
                <option v-for="s in stageOptions" :key="s" :value="s" />
              </datalist>
            </label>

            <div class="fc-sugs" aria-live="polite">
              <p class="fc-sub">{{ t('prSuggested') }}</p>
              <p v-if="sugState === 'loading'" class="loading-line">{{ t('loading') }}</p>
              <p v-else-if="sugState === 'error'" class="err-text fc-small">
                {{ t('prSuggestFailed') }}
                <button type="button" class="link-btn" @click="loadSuggestions(focus.id)">{{ t('retry') }}</button>
              </p>
              <p v-else-if="!freshSugs.length" class="muted fc-small">{{ t('prNoSuggestions') }}</p>
              <ul v-else class="sug-list">
                <li v-for="s in freshSugs" :key="sid(s.id)">
                  <button type="button" class="sug" :disabled="busy === `link:${sid(s.id)}`" @click="link(s.id, s.name)">
                    <Link2 :size="14" aria-hidden="true" class="sug-ic" />
                    <span class="sug-name">{{ s.name }}</span>
                    <span v-if="s.reason" class="sug-why">{{ s.reason }}</span>
                  </button>
                </li>
              </ul>
            </div>

            <form v-if="pickable.length" class="fc-row" @submit.prevent="linkPicked">
              <label class="sr-only" for="pr-pick">{{ t('prPickProject') }}</label>
              <select id="pr-pick" v-model="pick" class="select" required>
                <option value="" disabled>{{ t('prPickProject') }}</option>
                <option v-for="p in pickable" :key="sid(p.id)" :value="sid(p.id)">{{ p.name }}</option>
              </select>
              <button type="submit" class="btn btn-leaf" :disabled="!pick || busy === `link:${pick}`">
                <Link2 :size="15" aria-hidden="true" />{{ t('prLinkAction') }}
              </button>
            </form>

            <form class="fc-row" @submit.prevent="createAndLink">
              <label class="sr-only" for="pr-new-inline">{{ t('prNewProjectName') }}</label>
              <input
                id="pr-new-inline"
                v-model="newName"
                class="input"
                maxlength="40"
                :placeholder="t('prNewProjectName')"
                :aria-invalid="!!newErr"
                @input="newErr = ''"
              />
              <button type="submit" class="btn" :disabled="busy === 'create' || !newName.trim()">
                <Plus :size="15" aria-hidden="true" />{{ t('prCreateAndLink') }}
              </button>
            </form>
            <p v-if="newErr" class="err-text fc-small" role="alert">{{ newErr }}</p>
          </section>
        </div>
      </div>
    </Transition>
  </section>
</template>

<style scoped>
.desk {
  padding: 22px 26px 24px;
  scroll-margin-top: 16px;
}
.desk-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

/* 搜索 */
.d-search {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.d-q {
  flex: 1 1 260px;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: #fffdf8;
  color: var(--ink-3);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.d-q:focus-within {
  border-color: var(--leaf);
  box-shadow: 0 0 0 3px var(--leaf-soft);
}
.d-q input {
  flex: 1;
  min-width: 0;
  min-height: 40px;
  border: 0;
  background: transparent;
  outline: none;
  color: var(--ink);
}
.d-dates {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
  margin-top: 12px;
}
.d-dates .field {
  width: 160px;
}
.d-caption {
  margin: 16px 0 6px;
  font-size: 12.5px;
  letter-spacing: 0.06em;
  color: var(--ink-3);
  min-height: 1.4em;
}
.d-empty {
  padding: 14px 0 4px;
  color: var(--ink-2);
  font-size: 16px;
}
.d-results {
  display: grid;
  border-top: 1px solid var(--rule);
}
.d-results li {
  border-bottom: 1px solid var(--rule);
}
.d-row {
  display: grid;
  grid-template-columns: 6.5em minmax(0, 1fr) auto;
  align-items: baseline;
  gap: 4px 16px;
  width: 100%;
  padding: 11px 8px;
  border: 0;
  background: transparent;
  text-align: left;
  border-radius: 4px;
  transition: background-color 0.15s;
}
.d-row:hover {
  background: var(--paper-2);
}
.d-row:focus-visible {
  outline-offset: -2px;
}
.d-day {
  display: grid;
  line-height: 1.3;
}
.d-day-n {
  font-family: var(--font-serif);
  font-size: 14px;
}
.d-day-w {
  font-size: 12px;
  color: var(--ink-3);
}
.d-text {
  font-family: var(--font-serif);
  color: var(--ink-2);
  line-height: 1.75;
  overflow-wrap: anywhere;
}
.d-links {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
  max-width: 220px;
}
.d-unfiled {
  font-size: 12px;
  color: var(--ink-3);
  white-space: nowrap;
}
.d-unfiled::before {
  content: '';
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-right: 5px;
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  vertical-align: 1px;
}
.d-more {
  margin-top: 8px;
}
.d-wait {
  display: grid;
  justify-items: start;
  gap: 8px;
}

/* 当前记录 */
.fc-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: -4px 0 10px -10px;
}
.fc-date {
  font-family: var(--font-serif);
  color: var(--ink-2);
}
.fc-open {
  margin-left: auto;
}
.fc-text {
  margin: 0 0 22px;
  padding: 4px 0 4px 18px;
  border-left: 3px solid var(--margin-red);
  font-family: var(--font-serif);
  font-size: 17px;
  line-height: 1.95;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 16em;
  overflow: auto;
}
.fc-text:focus-visible {
  outline-offset: 4px;
}
.fc-cols {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 28px;
}
.fc-sec {
  display: grid;
  align-content: start;
  gap: 12px;
  min-width: 0;
}
.fc-h {
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.1em;
  color: var(--ink-2);
}
.fc-none {
  color: var(--ink-3);
  font-size: 15.5px;
}
.fc-small {
  font-size: 13px;
}
.fc-linked {
  display: grid;
  gap: 8px;
}
.fc-link {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  padding: 8px 10px 8px 14px;
  border: 1px solid var(--rule);
  border-left: 3px solid var(--leaf-2);
  border-radius: 4px;
  background: #fffdf8;
}
.fc-link.stale {
  border-left-color: var(--ochre);
}
.fc-pname {
  border: 0;
  padding: 0;
  background: none;
  font-family: var(--font-serif);
  font-size: 15.5px;
  font-weight: 600;
  text-align: left;
  color: var(--ink);
  text-decoration: underline transparent;
  text-underline-offset: 4px;
  transition: text-decoration-color 0.15s;
}
.fc-pname:hover {
  text-decoration-color: var(--line-strong);
}
.fc-acts {
  display: flex;
  gap: 2px;
  margin-left: auto;
}
.fc-sub {
  margin-bottom: 6px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.sug-list {
  display: grid;
  gap: 6px;
}
.sug {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: baseline;
  gap: 0 8px;
  width: 100%;
  padding: 8px 12px;
  border: 1px dashed #b9c8ae;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  transition: background-color 0.15s, border-color 0.15s, transform 0.12s var(--ease);
}
.sug:hover:not(:disabled) {
  background: var(--leaf-soft);
  border-style: solid;
  border-color: var(--leaf-2);
}
.sug:active:not(:disabled) {
  transform: translateY(1px);
}
.sug:disabled {
  opacity: 0.5;
}
.sug-ic {
  color: var(--leaf);
  align-self: center;
}
.sug-name {
  font-weight: 600;
  color: var(--leaf);
}
.sug-why {
  grid-column: 2;
  font-size: 12.5px;
  color: var(--ink-3);
  overflow-wrap: anywhere;
}
.fc-row {
  display: flex;
  gap: 8px;
}
.fc-row .select,
.fc-row .input {
  flex: 1;
  min-width: 0;
}

/* 动效 */
.swap-enter-active,
.swap-leave-active {
  transition: opacity 0.18s ease, transform 0.22s var(--ease);
}
.swap-enter-from {
  opacity: 0;
  transform: translateY(6px);
}
.swap-leave-to {
  opacity: 0;
}
.pop-enter-active {
  transition: opacity 0.25s ease, transform 0.3s var(--ease);
}
.pop-leave-active {
  transition: opacity 0.18s ease;
}
.pop-enter-from {
  opacity: 0;
  transform: translateX(-8px);
}
.pop-leave-to {
  opacity: 0;
}
:root.motion-reduced .swap-enter-from,
:root.motion-reduced .pop-enter-from {
  transform: none;
}

@media (max-width: 860px) {
  .fc-cols {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .desk {
    padding: 18px 14px 20px;
  }
  .d-row {
    grid-template-columns: 1fr;
  }
  .d-day {
    display: flex;
    gap: 8px;
    align-items: baseline;
  }
  .d-links {
    justify-content: flex-start;
    max-width: none;
  }
  .d-dates .field {
    width: calc(50% - 5px);
  }
  .fc-top {
    margin-left: -6px;
  }
  .fc-open {
    margin-left: 0;
  }
  .fc-text {
    font-size: 16px;
  }
  .fc-row {
    flex-wrap: wrap;
  }
  .fc-row .btn {
    flex: 1 1 auto;
  }
  .fc-acts {
    margin-left: 0;
    width: 100%;
  }

  /* 触控目标；16px 输入避免 iOS 聚焦时放大页面 */
  .d-q input {
    font-size: 16px;
  }
  .fc-row .select,
  .fc-row .input,
  .fc-row .btn,
  .fc-acts .btn {
    min-height: 42px;
  }
  .fc-row .select,
  .fc-row .input {
    flex-basis: 100%;
    font-size: 16px;
  }
  .fc-pname {
    padding: 6px 0;
  }
  .sug {
    padding: 11px 12px;
  }
}
</style>
