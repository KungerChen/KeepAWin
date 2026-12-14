<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { Check, Eye, EyeOff, Gavel, Maximize2, PenLine, Play, RotateCcw, Undo2, X } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import FieldInput from '../components/FieldInput.vue'
import JsonView from '../components/JsonView.vue'
import LoadState from '../components/LoadState.vue'
import StatusChip from '../components/StatusChip.vue'
import { t, tOr } from '../i18n'
import { call, errMsg } from '../api'
import { app, ask, bump, openEntry, openEntryById, toast, today } from '../store'
import type { DiffState, Difference, Entry } from '../types'
import { addDays, counts, fieldText, fmtDateTime, fmtDay, fmtRange, fmtWeekday, fromInput, isDay, spanDays, toInput } from '../util'

const DIFF_STATES: DiffState[] = ['pending', 'locked', 'accepted', 'ignored', 'corrected', 'automatic', 'reverted', 'superseded']
const UNDOABLE = new Set<string>(['accepted', 'ignored', 'corrected', 'automatic'])
const ACTIVE_TASK = new Set(['pending', 'queued', 'running', 'started'])

const end = ref(today())
const start = ref(addDays(today(), -6))
const formErr = ref('')
const queuing = ref(false)

const diffs = ref<Difference[]>([])
const tasks = ref<Record<string, unknown>[]>([])
const entries = ref<Record<string, Entry>>({})
const state = ref<'loading' | 'ok' | 'error'>('loading')
const err = ref('')
const filter = ref<'' | DiffState>('')
const blind = ref(false)
const revealed = reactive(new Set<string>())
const busy = ref<string | null>(null)
const correcting = ref<string | null>(null)
const correctVal = ref('')
/** 刚处理完的差异：短暂描一笔，确认操作落在了哪一条 */
const just = ref<string | null>(null)
let justTimer: number | undefined
let poll: number | undefined

const rangeErr = computed(() => {
  if (!isDay(start.value) || !isDay(end.value)) return ''
  if (start.value > end.value) return t('rangeInvalid')
  if (spanDays(start.value, end.value) > 7) return t('reviewTooLong')
  return ''
})

async function load(quiet = false) {
  if (!quiet) state.value = 'loading'
  try {
    const [d, r] = await Promise.all([call<Difference[]>('differences'), call<Record<string, unknown>[]>('reviews')])
    diffs.value = d ?? []
    tasks.value = Array.isArray(r) ? r : []
    await loadEntries()
    state.value = 'ok'
  } catch (e) {
    if (!quiet || state.value !== 'ok') {
      state.value = 'error'
      err.value = errMsg(e)
    }
  }
  clearTimeout(poll)
  if (tasks.value.some((x) => ACTIVE_TASK.has(String(x.state ?? x.status ?? '')))) poll = window.setTimeout(() => load(true), 5000)
}

async function loadEntries() {
  const days = diffs.value.map((d) => d.day).filter(isDay).sort()
  if (!days.length) {
    entries.value = {}
    return
  }
  try {
    const rows = (await call<Entry[]>('entries', { start: days[0], end: days[days.length - 1] })) ?? []
    entries.value = Object.fromEntries(rows.map((e) => [e.id, e]))
  } catch {
    /* 原文读取失败时仍可复核差异，原文处显示占位 */
  }
}

watch(
  () => app.version,
  () => load(true),
)

async function queue() {
  formErr.value = ''
  if (rangeErr.value) {
    formErr.value = rangeErr.value
    return
  }
  queuing.value = true
  try {
    await call('review', { start: start.value, end: end.value })
    toast(t('reviewQueued'), 'info')
    await load(true)
  } catch (e) {
    formErr.value = errMsg(e)
  } finally {
    queuing.value = false
  }
}

const visible = computed(() => (filter.value ? diffs.value.filter((d) => d.state === filter.value) : diffs.value))
const pendingCount = computed(() => diffs.value.filter((d) => d.state === 'pending').length)

/** 措辞类字段：差异多为说法不同，默认收起；其余（分类、状态、标签、类型等）影响统计，优先展示 */
const WORDING = new Set(['title', 'value', 'evidence', 'uncertainty'])
const byPending = (a: Difference, b: Difference) => Number(b.state === 'pending') - Number(a.state === 'pending')

const groups = computed(() => {
  const map = new Map<string, { entryId: string; day: string; items: Difference[] }>()
  for (const d of visible.value) {
    let g = map.get(d.entry_id)
    if (!g) map.set(d.entry_id, (g = { entryId: d.entry_id, day: d.day, items: [] }))
    g.items.push(d)
  }
  return [...map.values()]
    .map((g) => {
      const key = g.items.filter((d) => !WORDING.has(d.field)).sort(byPending)
      const wording = g.items.filter((d) => WORDING.has(d.field)).sort(byPending)
      return { ...g, key, wording, wordingPending: wording.filter((d) => d.state === 'pending').length }
    })
    .sort((a, b) => (a.day < b.day ? 1 : a.day > b.day ? -1 : 0))
})

const hidden = (d: Difference) => blind.value && d.state === 'pending' && !revealed.has(String(d.id))

/* ───── 同文只出现一次：依据/来源若就是原文或其片段，只在原文里划出，不再逐条重复 ───── */
const norm = (s: string) => s.replace(/\s+/g, ' ').trim()
const textOf = (v: unknown) => (typeof v === 'string' || typeof v === 'number' ? norm(String(v)) : '')
function inOriginal(entryId: string, v: unknown) {
  const s = textOf(v)
  const e = entries.value[entryId]
  return !!s && !!e && norm(e.text).includes(s)
}
/** 原文中被引用为依据的片段（隐去建议时不标，避免泄露） */
function quoteParts(g: { entryId: string; items: Difference[] }) {
  const e = entries.value[g.entryId]
  if (!e) return []
  const text = e.text
  const mask = new Array<boolean>(text.length).fill(false)
  for (const d of g.items) {
    if (hidden(d)) continue
    for (const v of [d.evidence, d.source]) {
      const s = typeof v === 'string' ? v.trim() : ''
      if (s.length < 2 || norm(s) === norm(text)) continue
      for (let i = text.indexOf(s); i >= 0; i = text.indexOf(s, i + s.length)) mask.fill(true, i, i + s.length)
    }
  }
  const parts: { s: string; m: boolean }[] = []
  for (let i = 0; i < text.length; i++) {
    const last = parts[parts.length - 1]
    if (last && last.m === mask[i]) last.s += text[i]
    else parts.push({ s: text[i], m: mask[i] })
  }
  return parts
}
/** 每条差异真正需要单独看的补充说明：去掉空值、与原文重复、彼此重复的项；对象放进“技术细节” */
function notesOf(d: Difference) {
  const seen = new Set<string>()
  const plain: { k: string; v: string }[] = []
  const raw: { k: string; v: unknown }[] = []
  for (const k of ['evidence', 'uncertainty', 'source'] as const) {
    const v = d[k]
    if (isEmpty(v)) continue
    if (isObj(v)) {
      raw.push({ k, v })
      continue
    }
    const s = textOf(v)
    if (!s || seen.has(s) || (k !== 'uncertainty' && inOriginal(d.entry_id, v))) continue
    seen.add(s)
    plain.push({ k, v: fieldText(v) })
  }
  return { plain, raw }
}

async function resolve(d: Difference, action: 'accept' | 'ignore' | 'undo' | 'correct', value?: unknown) {
  busy.value = String(d.id)
  try {
    await call('resolve', value === undefined ? { difference_id: d.id, action } : { difference_id: d.id, action, value })
    correcting.value = null
    bump()
    await load(true)
    just.value = String(d.id)
    clearTimeout(justTimer)
    justTimer = window.setTimeout(() => (just.value = null), 1400)
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    busy.value = null
  }
}
async function arbitrate(d: Difference) {
  busy.value = String(d.id)
  try {
    await call('arbitrate', { difference_id: d.id })
    await load(true)
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    busy.value = null
  }
}
function startCorrect(d: Difference) {
  correcting.value = String(d.id)
  correctVal.value = toInput(d.field, hidden(d) ? d.old_value : d.new_value)
}

// 未收录的服务端状态不直接露出英文枚举
const stateLabel = (s: string) => tOr(`diffState_${s}`, t('unknown'))
const taskLabel = (s: unknown) => tOr(`taskState_${s}`, t('unknown'))
const stateClass = (s: string) =>
  s === 'pending' ? 'chip-ochre' : s === 'accepted' || s === 'corrected' || s === 'automatic' ? 'chip-leaf' : s === 'locked' ? 'chip-slate' : ''
const isEmpty = (v: unknown) => v == null || v === '' || (Array.isArray(v) && !v.length) || (typeof v === 'object' && !Array.isArray(v) && !Object.keys(v as object).length)
const isObj = (v: unknown) => !!v && typeof v === 'object'
const taskField = (x: Record<string, unknown>, k: string) => (x[k] == null ? '' : String(x[k]))
const taskCounts = (x: Record<string, unknown>) => counts(x.counts).filter((c) => c.count > 0)
/** 批次里仍有确定性自动修正时才可整体撤回 */
const canUndoAuto = (x: Record<string, unknown>) => taskCounts(x).some((c) => c.key === 'automatic')

async function undoAutomatic(x: Record<string, unknown>) {
  const jobId = x.job_id ?? x.id
  if (jobId == null) return
  const ok = await ask({ message: t('rollbackDedupe'), detail: isDay(x.start) && isDay(x.end) ? fmtRange(String(x.start), String(x.end)) : undefined, confirm: t('rollbackDedupe') })
  if (!ok) return
  busy.value = `job:${jobId}`
  try {
    await call('undo_automatic', { job_id: jobId })
    toast(t('success'))
    bump()
    await load(true)
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    busy.value = null
  }
}

/* ───── 自动去重开关 ───── */
const autoDedup = ref<boolean | null>(null)
async function loadAutoDedup() {
  try {
    autoDedup.value = (await call<boolean>('get_auto_dedup')) === true
  } catch {
    autoDedup.value = null
  }
}
async function setAutoDedup(ev: Event) {
  const box = ev.target as HTMLInputElement
  const enabled = box.checked
  try {
    await call('set_auto_dedup', { enabled })
    autoDedup.value = enabled
  } catch (e) {
    box.checked = !enabled // 失败时复位勾选，避免界面与服务端不一致
    toast(errMsg(e), 'error')
  }
}

function openOriginal(g: { entryId: string; day: string }) {
  const e = entries.value[g.entryId]
  if (e) openEntry(e)
  else openEntryById(g.entryId, g.day)
}

onMounted(() => {
  load()
  loadAutoDedup()
})
onBeforeUnmount(() => {
  clearTimeout(poll)
  clearTimeout(justTimer)
})
</script>

<template>
  <div class="page review">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">{{ t('reviewTitle') }}</h1>
        <p class="hint">{{ t('reviewHint') }}</p>
      </div>
    </header>

    <div class="r-layout">
      <div class="r-main">
        <form class="sheet r-form" @submit.prevent="queue">
          <span class="r-form-label">{{ t('reviewRange') }}</span>
          <label class="field">
            <span class="label">{{ t('dateStart') }}</span>
            <input v-model="start" type="date" class="input" :max="end" required :aria-invalid="!!rangeErr" />
          </label>
          <span class="r-dash" aria-hidden="true">—</span>
          <label class="field">
            <span class="label">{{ t('dateEnd') }}</span>
            <input v-model="end" type="date" class="input" :min="start" :max="today()" required :aria-invalid="!!rangeErr" />
          </label>
          <button type="submit" class="btn btn-primary" :disabled="queuing || !!rangeErr">
            <Play :size="14" aria-hidden="true" />{{ t('reviewNow') }}
          </button>
          <p v-if="formErr || rangeErr" class="r-form-err err-text" role="alert">{{ formErr || rangeErr }}</p>
        </form>

        <div class="r-tools">
          <span class="r-count">
            <strong>{{ pendingCount }}</strong> {{ stateLabel('pending') }}
          </span>
          <label class="field r-filter">
            <span class="sr-only">{{ t('status') }}</span>
            <select v-model="filter" class="select">
              <option value="">{{ t('allStatus') }}</option>
              <option v-for="s in DIFF_STATES" :key="s" :value="s">{{ stateLabel(s) }}</option>
            </select>
          </label>
          <label class="switch">
            <input v-model="blind" type="checkbox" />
            <EyeOff :size="15" aria-hidden="true" />{{ t('blindReview') }}
          </label>
        </div>

        <LoadState v-if="state !== 'ok'" :state="state" :error="err" lines @retry="load()" />

        <div v-else-if="!groups.length" class="empty sheet r-empty">
          <Botanical kind="fern" :width="96" animate />
          <p>{{ t('emptyReview') }}</p>
        </div>

        <ol v-else class="r-groups">
          <li v-for="g in groups" :key="g.entryId" class="sheet r-group">
            <header class="g-head">
              <span class="g-day">{{ fmtDay(g.day, true) }} · {{ fmtWeekday(g.day) }}</span>
              <button type="button" class="btn btn-ghost btn-sm" @click="openOriginal(g)">
                <Maximize2 :size="13" aria-hidden="true" />{{ t('openEntry') }}
              </button>
            </header>
            <blockquote class="g-text">
              <template v-if="entries[g.entryId]">
                <template v-for="(p, pi) in quoteParts(g)" :key="pi"><mark v-if="p.m" class="ev-mark">{{ p.s }}</mark><template v-else>{{ p.s }}</template></template>
              </template>
              <span v-else class="muted">—</span>
            </blockquote>

            <template v-for="sec in [{ w: false, items: g.key }, { w: true, items: g.wording }]" :key="sec.w ? 'w' : 'k'">
            <component
              :is="sec.w ? 'details' : 'div'"
              v-if="sec.items.length"
              class="d-sec"
              :class="{ wording: sec.w }"
              :open="sec.w ? !g.key.length || undefined : undefined"
            >
            <summary v-if="sec.w" class="d-sum">
              <span class="d-sum-title">{{ t('wordingDiffs') }}</span>
              <span class="muted">{{ [...new Set(sec.items.map((d) => t(d.field)))].join('、') }}</span>
              <span v-if="g.wordingPending" class="chip chip-ochre">{{ stateLabel('pending') }} {{ g.wordingPending }}</span>
            </summary>
            <ul class="d-list">
              <li v-for="d in sec.items" :key="d.id" class="d-item" :class="[`s-${d.state}`, { just: just === String(d.id) }]">
                <div class="d-top">
                  <span class="d-field">{{ t(d.field) }}</span>
                  <span class="chip" :class="stateClass(d.state)">{{ stateLabel(d.state) }}</span>
                  <span v-if="entries[g.entryId] && entries[g.entryId].revision !== d.revision" class="chip chip-ochre">
                    {{ t('revision') }} {{ d.revision }} · {{ t('stale') }}
                  </span>
                </div>

                <div class="d-compare">
                  <div class="d-col">
                    <span class="d-cap">{{ t('before') }}</span>
                    <span class="d-val old">
                      <StatusChip v-if="d.field === 'status' && !isEmpty(d.old_value)" :status="d.old_value" />
                      <template v-else>{{ isEmpty(d.old_value) ? '—' : fieldText(d.old_value) }}</template>
                    </span>
                  </div>
                  <span class="d-arrow" aria-hidden="true">→</span>
                  <div class="d-col">
                    <span class="d-cap">{{ t('after') }}</span>
                    <button v-if="hidden(d)" type="button" class="btn btn-sm" @click="revealed.add(String(d.id))">
                      <Eye :size="13" aria-hidden="true" />{{ t('showSuggestion') }}
                    </button>
                    <span v-else class="d-val new">
                      <StatusChip v-if="d.field === 'status' && !isEmpty(d.new_value)" :status="d.new_value" />
                      <template v-else>{{ isEmpty(d.new_value) ? '—' : fieldText(d.new_value) }}</template>
                    </span>
                  </div>
                </div>

                <template v-for="nt in hidden(d) ? [] : [notesOf(d)]" :key="'n'">
                  <dl v-if="nt.plain.length" class="d-notes">
                    <template v-for="n in nt.plain" :key="n.k">
                      <dt>{{ t(n.k) }}</dt>
                      <dd>{{ n.v }}</dd>
                    </template>
                  </dl>
                  <details v-if="nt.raw.length" class="d-history">
                    <summary>{{ t('moreDetails') }}</summary>
                    <div v-for="n in nt.raw" :key="n.k" class="d-raw">
                      <span class="d-cap">{{ t(n.k) }}</span>
                      <JsonView :value="n.v" />
                    </div>
                  </details>
                </template>

                <div v-if="!isEmpty(d.arbitration)" class="d-arb">
                  <span class="d-cap"><Gavel :size="12" aria-hidden="true" />{{ t('arbitrationResult') }}</span>
                  <JsonView v-if="isObj(d.arbitration)" :value="d.arbitration" />
                  <span v-else>{{ fieldText(d.arbitration) }}</span>
                </div>

                <form v-if="correcting === String(d.id)" class="d-correct" @submit.prevent="resolve(d, 'correct', fromInput(d.field, correctVal))">
                  <FieldInput v-model="correctVal" :field="d.field" :label="`${t('correct')} · ${t(d.field)}`" />
                  <div class="btn-row">
                    <button type="submit" class="btn btn-sm btn-primary" :disabled="busy === String(d.id)">{{ t('correct') }}</button>
                    <button type="button" class="btn btn-sm" @click="correcting = null">{{ t('cancel') }}</button>
                  </div>
                </form>

                <div v-else class="d-actions">
                  <template v-if="d.state === 'pending'">
                    <button type="button" class="btn btn-sm btn-leaf" :disabled="busy === String(d.id)" @click="resolve(d, 'accept')">
                      <Check :size="13" aria-hidden="true" />{{ t('accept') }}
                    </button>
                    <button type="button" class="btn btn-sm" :disabled="busy === String(d.id)" @click="resolve(d, 'ignore')">
                      <X :size="13" aria-hidden="true" />{{ t('ignore') }}
                    </button>
                    <button type="button" class="btn btn-sm" :disabled="busy === String(d.id)" @click="startCorrect(d)">
                      <PenLine :size="13" aria-hidden="true" />{{ t('correct') }}
                    </button>
                    <button type="button" class="btn btn-sm btn-ghost" :disabled="busy === String(d.id)" @click="arbitrate(d)">
                      <Gavel :size="13" aria-hidden="true" />{{ t('arbitrate') }}
                    </button>
                  </template>
                  <button v-else-if="UNDOABLE.has(d.state)" type="button" class="btn btn-sm btn-ghost" :disabled="busy === String(d.id)" @click="resolve(d, 'undo')">
                    <Undo2 :size="13" aria-hidden="true" />{{ t('undo') }}
                  </button>
                  <span v-else-if="d.state === 'locked'" class="muted d-lockhint">{{ t('lockedHint') }}</span>
                </div>

                <details v-if="!isEmpty(d.history)" class="d-history">
                  <summary>{{ t('history') }}</summary>
                  <JsonView :value="d.history" />
                </details>
              </li>
            </ul>
            </component>
            </template>
          </li>
        </ol>
      </div>

      <aside class="r-aside" :aria-label="t('reviewTasks')">
        <h2 class="sec-title">{{ t('reviewTasks') }}</h2>
        <label v-if="autoDedup !== null" class="switch r-dedupe">
          <input type="checkbox" :checked="autoDedup" @change="setAutoDedup" />{{ t('enableDedupe') }}
        </label>
        <p v-if="state === 'ok' && !tasks.length" class="muted r-notask">{{ t('emptyReviewTasks') }}</p>
        <ul class="tasks">
          <li v-for="(x, i) in tasks" :key="taskField(x, 'id') || i" class="task">
            <template v-if="isDay(x.start) && isDay(x.end)">
              <span class="task-range">{{ fmtRange(String(x.start), String(x.end)) }}</span>
              <span class="task-meta">
                <span v-if="x.state ?? x.status" class="chip" :class="{ 'chip-ochre': ACTIVE_TASK.has(String(x.state ?? x.status)) }">
                  {{ taskLabel(x.state ?? x.status) }}
                </span>
                <template v-else>
                  <span v-for="c in taskCounts(x)" :key="c.key" class="chip" :class="stateClass(c.key)">{{ stateLabel(c.key) }} {{ c.count }}</span>
                </template>
                <span v-if="x.created_at" class="muted">{{ fmtDateTime(String(x.created_at)) }}</span>
              </span>
              <button
                v-if="canUndoAuto(x)"
                type="button"
                class="btn btn-sm btn-ghost task-undo"
                :disabled="busy === `job:${x.job_id ?? x.id}`"
                @click="undoAutomatic(x)"
              >
                <RotateCcw :size="13" aria-hidden="true" />{{ t('rollbackDedupe') }}
              </button>
            </template>
            <template v-else>
              <span class="task-meta">
                <span v-if="x.state ?? x.status" class="chip">{{ taskLabel(x.state ?? x.status) }}</span>
                <span v-if="x.created_at" class="muted">{{ fmtDateTime(String(x.created_at)) }}</span>
              </span>
              <details class="d-history">
                <summary>{{ t('moreDetails') }}</summary>
                <JsonView :value="x" />
              </details>
            </template>
          </li>
        </ul>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.r-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: 32px;
  align-items: start;
}
.r-form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
  padding: 18px 22px;
}
.r-form-label {
  align-self: center;
  margin-right: 6px;
  font-family: var(--font-serif);
  font-weight: 600;
}
.r-form .field {
  width: 160px;
}
.r-dash {
  padding-bottom: 7px;
  color: var(--ink-3);
}
.r-form-err {
  width: 100%;
  font-size: 13.5px;
}
.r-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  margin: 26px 0 16px;
}
.r-count {
  margin-right: auto;
  color: var(--ink-2);
}
.r-count strong {
  font: 600 22px var(--font-num);
  color: var(--ochre);
  margin-right: 4px;
}
.r-filter {
  width: 150px;
}
.r-empty {
  padding: 56px 20px;
}
.r-groups {
  display: grid;
  gap: 18px;
}
.r-group {
  padding: 18px 22px 8px;
}
.g-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.g-day {
  font-family: var(--font-serif);
  color: var(--ink-2);
}
.g-text {
  margin: 8px 0 12px;
  padding: 4px 0 4px 14px;
  border-left: 3px solid var(--margin-red);
  font-family: var(--font-serif);
  font-size: 15.5px;
  line-height: 1.85;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ev-mark {
  background: linear-gradient(to top, rgba(87, 117, 88, 0.2) 38%, transparent 38%);
  color: inherit;
  padding: 0 1px;
}
.d-list {
  display: grid;
}
.d-item {
  position: relative;
  padding: 14px 0;
  border-top: 1px solid var(--rule);
}
.d-item.just::before {
  content: '';
  position: absolute;
  left: -12px;
  top: 14px;
  bottom: 14px;
  width: 3px;
  border-radius: 2px;
  background: var(--leaf-2);
  transform-origin: top;
  animation: ink-stroke 1.4s var(--ease) forwards;
}
.d-item.s-ignored.just::before,
.d-item.s-reverted.just::before {
  background: var(--line-strong);
}
@keyframes ink-stroke {
  0% {
    transform: scaleY(0);
  }
  35% {
    transform: scaleY(1);
    opacity: 1;
  }
  100% {
    transform: scaleY(1);
    opacity: 0;
  }
}
/* 措辞差异：收起成一行摘要，展开后与关键差异同样可采纳/忽略/撤销 */
.d-sec.wording {
  border-top: 1px dashed var(--line);
}
.d-sum {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  padding: 12px 0;
  cursor: pointer;
  font-size: 13.5px;
  list-style: none;
}
.d-sum::-webkit-details-marker {
  display: none;
}
.d-sum::before {
  content: '';
  width: 6px;
  height: 6px;
  border-right: 1.5px solid var(--ink-3);
  border-bottom: 1.5px solid var(--ink-3);
  transform: rotate(-45deg);
  transition: transform 0.2s var(--ease);
}
.d-sec[open] > .d-sum::before {
  transform: rotate(45deg);
}
.d-sum-title {
  font-weight: 600;
  color: var(--ink-2);
}
.d-sec.wording[open] > .d-list {
  animation: unfold 0.24s var(--ease);
}
@keyframes unfold {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }
}
.d-raw {
  display: grid;
  gap: 4px;
  margin-bottom: 8px;
}
.d-item.s-reverted,
.d-item.s-superseded {
  opacity: 0.62;
}
.d-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.d-field {
  font-weight: 600;
  font-size: 14px;
}
.d-compare {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.d-col {
  display: grid;
  gap: 4px;
  justify-items: start;
  min-width: 0;
}
.d-cap {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--ink-3);
  letter-spacing: 0.06em;
}
.d-val {
  overflow-wrap: anywhere;
}
.d-val.old {
  color: var(--ink-2);
}
.s-pending .d-val.old {
  text-decoration: line-through;
  text-decoration-color: rgba(166, 63, 43, 0.45);
}
.d-val.new {
  font-weight: 500;
}
.d-arrow {
  padding-top: 20px;
  color: var(--ink-3);
}
.d-notes {
  display: grid;
  grid-template-columns: 5.5em 1fr;
  gap: 3px 12px;
  margin: 10px 0 0;
  padding: 8px 12px;
  background: var(--paper-2);
  border-radius: var(--r);
  font-size: 13.5px;
}
.d-notes dt {
  color: var(--ink-3);
}
.d-notes dd {
  margin: 0;
  min-width: 0;
  overflow-wrap: anywhere;
}
.d-arb {
  display: grid;
  gap: 4px;
  margin-top: 10px;
  padding: 8px 12px;
  border-left: 2px solid var(--slate);
  font-size: 13.5px;
}
.d-actions,
.d-correct {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 12px;
}
.d-correct {
  display: grid;
  max-width: 460px;
}
.d-lockhint {
  font-size: 13px;
}
.d-history {
  margin-top: 10px;
  font-size: 13px;
}
.d-history summary {
  cursor: pointer;
  color: var(--ink-3);
  width: max-content;
}
.d-history[open] summary {
  margin-bottom: 8px;
}

.r-aside {
  position: sticky;
  top: 24px;
}
.r-aside .sec-title {
  font-size: 16px;
  margin-bottom: 10px;
}
.r-notask {
  font-size: 13.5px;
}
.r-dedupe {
  margin-bottom: 12px;
  font-size: 13.5px;
}
.task-undo {
  justify-self: start;
}
.tasks {
  display: grid;
  gap: 8px;
}
.task {
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid var(--rule);
  border-radius: var(--r);
  background: rgba(251, 248, 241, 0.6);
  font-size: 13.5px;
}
.task-range {
  font-family: var(--font-serif);
}
.task-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  font-size: 12.5px;
}

@media (max-width: 1000px) {
  .r-layout {
    grid-template-columns: 1fr;
  }
  /* 窄屏先处理差异，任务记录放到后面 */
  .r-aside {
    position: static;
  }
}
@media (max-width: 760px) {
  .r-form {
    padding: 14px;
  }
  .r-form .field {
    width: calc(50% - 20px);
  }
  .r-group {
    padding: 14px 14px 4px;
  }
  .d-compare {
    grid-template-columns: 1fr;
  }
  .d-arrow {
    display: none;
  }
}
</style>
