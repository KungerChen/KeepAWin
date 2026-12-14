<script lang="ts">
/* 上一个今日页实例卸载时的收尾暂存；新实例先等它落地再读草稿，免得读到旧稿和旧版本号 */
let leaving: Promise<void> = Promise.resolve()
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Bookmark, CalendarDays, Check, LoaderCircle, Maximize2, Pencil, RotateCcw, RotateCw, Trash2, TriangleAlert, X } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import EntryMeta from '../components/EntryMeta.vue'
import LoadState from '../components/LoadState.vue'
import LocalSpeech from '../components/LocalSpeech.vue'
import { t } from '../i18n'
import { ApiError, call, errMsg } from '../api'
import { app, ask, bump, openEntry, setDirty, toast, today } from '../store'
import { go, onLeave, route } from '../router'
import type { Entry } from '../types'
import { addDays, excerpt, fieldText, fmtDay, fmtMonthName, fmtTime, fmtWeekday, isDay, mergedFields, uuid } from '../util'

interface Body {
  text: string
  day: string
}
interface Draft extends Body {
  version: string
}

const todayStr = computed(() => today())
const qDay = route.value.query.day
/* URL 明确指定的过去日期：补录页，日期以 URL 为准，草稿独立存放，不与普通今日的草稿互相覆盖 */
const pinned = isDay(qDay) && qDay < todayStr.value ? qDay : null
const draftKey = pinned ? `day:${pinned}` : 'new'
const day = ref(pinned ?? todayStr.value)
const text = ref('')
const ta = ref<HTMLTextAreaElement | null>(null)

/* ───── 草稿：所有写入都带上最近确知的服务端版本号（CAS），版本不符由服务端拒绝，交用户选择 ───── */
const draftReady = ref(false)
const draftState = ref<'idle' | 'saving' | 'saved' | 'failed' | 'conflict'>('idle')
const conflict = ref<{ draft: Draft | null } | null>(null) // draft 为 null：对方已把草稿清空
const restored = ref(false)
let server: Draft | null | undefined = undefined // 最近确知的服务端草稿；undefined = 未知（读取失败或回执丢失）
/* 回执丢失的那次写入：base 是当时带的版本号，sent 是写入内容（null = 清除草稿）。对齐时据此认出自己的写入 */
let pending: { base: string | null; sent: Body | null } | null = null
let timer: number | undefined
let inflight: Promise<void> | null = null
let again = false

function norm(d: unknown): Draft | null {
  if (!d || typeof d !== 'object') return null
  const o = d as Partial<Draft>
  if (typeof o.version !== 'string') return null
  return { text: typeof o.text === 'string' ? o.text : '', day: isDay(o.day) ? o.day : todayStr.value, version: o.version }
}
const hasText = (d: Body | null | undefined) => !!d && !!d.text.trim()
/** 服务端草稿 d 的内容是否就是 b（b 为空白即“没有草稿”） */
function matches(d: Draft | null | undefined, b: Body | null) {
  return b && hasText(b) ? !!d && d.text === b.text && d.day === b.day : !hasText(d)
}
const current = (): Body => ({ text: text.value, day: day.value })
const isConflict = (e: unknown) => e instanceof ApiError && e.code === 'draft_conflict'
const pull = async () => norm(await call('draft', { key: draftKey }))

function adopt(d: Draft) {
  text.value = d.text
  if (!pinned) day.value = d.day > todayStr.value ? todayStr.value : d.day
  restored.value = true
}

async function loadDraft() {
  await leaving
  try {
    const d = await pull()
    server = d
    if (d && hasText(d)) adopt(d)
  } catch {
    server = undefined
  }
  draftReady.value = true
  await nextTick()
  grow()
}

function raise(d: Draft | null) {
  pending = null
  conflict.value = { draft: d }
  draftState.value = 'conflict'
}

/** 写入被服务端以版本不符拒绝：拉取对方草稿并提示，本窗口文稿原样保留。拉取失败返回 false，留待下次重试 */
async function refuse(): Promise<boolean> {
  try {
    raise(await pull())
    return true
  } catch {
    return false
  }
}

/**
 * 服务端状态未知时重新对齐（读取失败时抛出）。
 * 服务端稿与本窗口一致、是自己那次回执丢失的写入、或那次写入根本没落地，就认领版本继续；否则交用户选择并返回 false。
 */
async function resync(): Promise<boolean> {
  const d = await pull()
  const p = pending
  if (matches(d, current()) || (p ? (d?.version ?? null) === p.base || matches(d, p.sent) : !hasText(d))) {
    server = d
    pending = null
    return true
  }
  raise(d)
  return false
}

function schedule() {
  if (!draftReady.value || conflict.value) return
  clearTimeout(timer)
  timer = window.setTimeout(flush, 900)
}

async function flush(): Promise<void> {
  clearTimeout(timer)
  if (!draftReady.value || conflict.value || saveState.value === 'saving') return
  if (inflight) {
    again = true
    return inflight
  }
  inflight = (async () => {
    const snap = current()
    const sent = hasText(snap) ? snap : null
    const settled = () => {
      if (server === undefined || !matches(server, snap)) return false
      draftState.value = sent ? 'saved' : 'idle'
      return true
    }
    if (settled()) return
    draftState.value = 'saving'
    try {
      if (server === undefined && !(await resync())) return
      if (settled()) return
      const base = server?.version ?? null
      try {
        if (sent) {
          const d = norm(await call('save_draft', { key: draftKey, day: sent.day, text: sent.text, expected: base }))
          if (!d) throw new Error('bad draft receipt')
          server = d
        } else {
          await call('clear_draft', { key: draftKey, expected: base })
          server = null
        }
      } catch (e) {
        // 不是明确的版本冲突：这次写入是否落地未知，下次先对齐再写
        if (!isConflict(e)) {
          pending = { base, sent }
          server = undefined
        }
        throw e
      }
      draftState.value = sent ? 'saved' : 'idle'
    } catch (e) {
      if (!(isConflict(e) && (await refuse()))) draftState.value = 'failed'
    }
  })()
  try {
    await inflight
  } finally {
    inflight = null
  }
  if (again) {
    again = false
    return flush()
  }
}

/* 冲突只由用户显式二选一解除；选完以对方草稿的版本为新基准，之后再被改动仍会被服务端拒绝并重新提示 */
function useServerDraft() {
  const c = conflict.value
  if (!c) return
  const d = c.draft
  server = d
  conflict.value = null
  if (d && hasText(d)) {
    adopt(d)
    draftState.value = 'saved'
  } else {
    text.value = ''
    restored.value = false
    draftState.value = 'idle'
  }
  nextTick(grow)
}
async function keepMine() {
  const c = conflict.value
  if (!c) return
  server = c.draft
  conflict.value = null
  draftState.value = 'idle'
  await flush()
}

/* ───── 保存记录 ───── */
const saveState = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
const saveErr = ref('')
const emptyErr = ref(false)
let requestId: string | null = null
let lastBest = false

watch([text, day], () => {
  if (saveState.value !== 'saving') {
    requestId = null // 内容变了就是新的一次提交
    if (saveState.value !== 'idle' && text.value) {
      saveState.value = 'idle'
      emptyErr.value = false
    }
  }
  schedule()
})

async function submit(best: boolean) {
  // 草稿冲突未由用户解决前不允许归档：否则会连同对方的草稿一起清掉
  if (saveState.value === 'saving' || !draftReady.value || conflict.value) return
  if (!text.value.trim()) {
    saveState.value = 'error'
    emptyErr.value = true
    saveErr.value = t('emptyEntryError')
    ta.value?.focus()
    return
  }
  clearTimeout(timer)
  lastBest = best
  requestId ??= uuid()
  saveState.value = 'saving'
  emptyErr.value = false
  saveErr.value = ''
  // 等在途的草稿暂存落地：它可能刚发现冲突，也可能留下未知版本需要先对齐
  if (inflight) await inflight
  let base: string | null = null
  let posted = false
  try {
    if (!conflict.value && server === undefined) await resync()
    if (conflict.value) {
      saveState.value = 'idle'
      return
    }
    base = server?.version ?? null
    posted = true
    // 服务端在同一事务里核对草稿版本并清理草稿，之后不再另行 clear_draft
    await call('create', { day: day.value, text: text.value, best, request_id: requestId, draft_key: draftKey, draft_version: base })
    server = null
    pending = null
    draftState.value = 'idle'
    prevIds = new Set(list.value.map((e) => e.id))
    requestId = null
    text.value = ''
    if (carried && day.value === carried) day.value = todayStr.value
    carried = null
    lastSavedBest.value = best
    saveState.value = 'saved'
    restored.value = false
    bump()
    await nextTick()
    grow()
    ta.value?.focus()
  } catch (e) {
    if (isConflict(e) && (await refuse())) {
      saveState.value = 'idle'
      return
    }
    saveState.value = 'error'
    saveErr.value = errMsg(e)
    if (!posted) return // 对齐草稿版本时读取失败，尚未提交，重试即可
    if (e instanceof ApiError && e.status) schedule() // 服务端明确拒绝、没有落库：确保草稿仍保存在服务端
    else {
      // 回执丢失：记录可能已建、草稿可能已被清理。先不写草稿，重试或下次暂存时对齐（重试沿用同一 request_id）
      pending = { base, sent: null }
      server = undefined
    }
  }
}

function onKey(ev: KeyboardEvent) {
  // 输入法合成中的回车是在选字，不是提交
  if (ev.isComposing || ev.keyCode === 229) return
  if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) {
    ev.preventDefault()
    submit(ev.shiftKey)
  }
}

/* 本机听写确认后：插到光标（有选区则插在选区末尾，不覆盖手写内容），之后照常走草稿暂存 */
async function insertVoice(s: string) {
  const el = ta.value
  if (!el || !draftReady.value || saveState.value === 'saving') return
  const v = text.value
  const at = Math.min(el.selectionEnd ?? v.length, v.length)
  text.value = v.slice(0, at) + s + v.slice(at)
  await nextTick()
  grow()
  el.focus()
  el.setSelectionRange(at + s.length, at + s.length)
}

function grow() {
  const el = ta.value
  if (!el) return
  el.style.height = 'auto'
  // 最小行数交给 CSS min-height，这里只跟随内容长高
  el.style.height = `${el.scrollHeight}px`
}

// server 不是响应式变量，这里必须每次现算
const unsynced = () => !matches(server, current())
watch(
  () => (draftState.value === 'failed' || draftState.value === 'conflict') && !!text.value.trim(),
  (v) => setDirty('today', v),
)
function onUnload(ev: BeforeUnloadEvent) {
  if (unsynced() && text.value.trim()) {
    ev.preventDefault()
    ev.returnValue = ''
  }
}

/* 路由离开前：趁本实例还在，先把未同步的文稿带版本检查暂存一次，冲突/失败能当场显示而不是卸载后才发现 */
const stuck = () => !!conflict.value || (draftState.value === 'failed' && !!text.value.trim())
function beforeLeave(): boolean | Promise<boolean> {
  if (saveState.value === 'saving') return false // 保存记录中不切页
  // 已提示过的冲突/失败不再偷偷写，交 confirmLeave 让用户决定
  if (!draftReady.value || conflict.value || app.dirty.today) return true
  if (!inflight && !unsynced()) return true
  return (async () => {
    // 等待期间又打了字就再暂存一轮，直到追平、出错或用户开始保存记录
    do await flush()
    while (draftState.value !== 'failed' && !conflict.value && saveState.value !== 'saving' && unsynced())
    return saveState.value !== 'saving' && !stuck()
  })()
}
let offLeave: (() => void) | undefined

/* ───── 当日记录 ───── */
const list = ref<Entry[]>([])
const listState = ref<'loading' | 'ok' | 'error'>('loading')
const listErr = ref('')
const busy = ref<string | null>(null)
let poll: number | undefined
/* 刚归档的那条：只用来加一道短促笔触，不影响保存流程 */
const fresh = ref<Set<string>>(new Set())
let prevIds: Set<string> | null = null
let freshTimer: number | undefined

async function loadList(quiet = false) {
  const d = day.value
  if (!quiet) listState.value = 'loading'
  try {
    const rows = (await call<Entry[]>('entries', { start: d, end: d })) ?? []
    if (d !== day.value) return
    list.value = rows.slice().sort((a, b) => (a.created_at || '').localeCompare(b.created_at || ''))
    listState.value = 'ok'
    if (prevIds) {
      const before = prevIds
      prevIds = null
      fresh.value = new Set(rows.filter((e) => !before.has(e.id)).map((e) => e.id))
      clearTimeout(freshTimer)
      freshTimer = window.setTimeout(() => (fresh.value = new Set()), 1800)
    }
  } catch (e) {
    if (!quiet || listState.value !== 'ok') {
      listState.value = 'error'
      listErr.value = errMsg(e)
    }
  }
  clearTimeout(poll)
  if (list.value.some((e) => e.job === 'pending' || e.job === 'running')) poll = window.setTimeout(() => loadList(true), 4000)
}

watch(day, () => loadList())
watch(
  () => app.version,
  () => loadList(true),
)

const hasBest = computed(() => list.value.some((e) => e.best))

async function setBest(e: Entry, best: boolean) {
  busy.value = e.id
  try {
    await call('best', { entry_id: e.id, best })
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}
async function remove(e: Entry) {
  const ok = await ask({ message: t('confirmDelete'), detail: excerpt(e.text, 80), confirm: t('delete'), danger: true })
  if (!ok) return
  busy.value = e.id
  try {
    await call('delete', { entry_id: e.id, revision: e.revision })
    toast(t('success'))
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}

/* ───── 展示 ───── */
const isBackfill = computed(() => day.value !== todayStr.value)
const dayNum = computed(() => Number(day.value.slice(8)))
// 日期已在页眉大字写明，这里不再重复整串日期
const listTitle = computed(() => (isBackfill.value ? t('dayListTitle') : t('today')))
const lastSavedBest = ref(false)
const titleOf = (e: Entry) => fieldText(mergedFields(e).values.title)

/* 跨午夜：原为当日且空白的记录框随新的一天走；有草稿的保留其归属日，用户自选的补录日期不动 */
let carried: string | null = null // 因草稿留在旧日的日期，草稿保存后回到当日
watch(todayStr, (now, prev) => {
  if (day.value !== prev) return
  if (!text.value.trim() && !conflict.value && saveState.value !== 'saving') day.value = now
  else carried = prev
})

function onDayInput(ev: Event) {
  const v = (ev.target as HTMLInputElement).value
  if (isDay(v) && v <= todayStr.value) day.value = v
}
/* 补录页的“今日”回到普通今日页（读回 'new' 草稿，本页草稿留在自己的 key 下）；普通页只是把日期拨回今天 */
function backToToday() {
  if (pinned) go('today')
  else day.value = todayStr.value
}

/* 页眉大字日期本身就是选择器：点它打开原生日历，键盘可 Tab 到隐藏的日期框直接输入 */
const dayInput = ref<HTMLInputElement | null>(null)
function openPicker() {
  const el = dayInput.value
  if (!el || el.disabled) return
  el.focus()
  try {
    el.showPicker?.()
  } catch {
    /* 不支持 showPicker 时保留焦点，可直接键入 */
  }
}

onMounted(() => {
  loadDraft()
  loadList()
  window.addEventListener('beforeunload', onUnload)
  offLeave = onLeave(beforeLeave)
})
onBeforeUnmount(() => {
  offLeave?.()
  window.removeEventListener('beforeunload', onUnload)
  clearTimeout(poll)
  clearTimeout(freshTimer)
  clearTimeout(timer)
  // 暂存失败后经 confirmLeave 选了放弃（脏标记已被清掉）：不再写回
  const dropped = draftState.value === 'failed' && !!text.value.trim() && !app.dirty.today
  setDirty('today', false)
  if (draftReady.value && !conflict.value && !dropped && unsynced()) leaving = flush().catch(() => {})
})
</script>

<template>
  <div class="page page-narrow today">
    <article class="sheet today-sheet" :class="{ backfill: isBackfill }">
      <span class="margin-line" aria-hidden="true" />
      <Botanical class="corner-sprig" kind="sprig" :width="64" animate />

      <header class="t-head">
        <label class="date-block" :title="t('changeDay')" @click.prevent="openPicker">
          <span class="date-num">{{ dayNum }}</span>
          <span class="date-meta">
            <span class="date-month">{{ fmtMonthName(day) }} · {{ day.slice(0, 4) }}</span>
            <span class="date-week">{{ fmtWeekday(day) }}<CalendarDays :size="15" class="date-ico" aria-hidden="true" /></span>
          </span>
          <span class="sr-only">{{ t('entryDay') }}</span>
          <input
            ref="dayInput"
            class="day-input"
            type="date"
            :value="day"
            :max="todayStr"
            :disabled="saveState === 'saving'"
            @change="onDayInput"
            @keydown.enter.prevent="openPicker"
          />
        </label>
        <div v-if="isBackfill" class="day-pick">
          <span class="chip chip-seal">{{ t('backfill') }}</span>
          <button type="button" class="btn btn-ghost btn-sm" @click="backToToday">{{ t('today') }}</button>
        </div>
        <button v-else type="button" class="btn btn-ghost btn-sm day-jump" :disabled="saveState === 'saving'" @click="day = addDays(todayStr, -1)">
          {{ t('yesterday') }}
        </button>
      </header>

      <h1 class="question" tabindex="-1">{{ t('todayQuestion') }}</h1>

      <div v-if="conflict" class="notice notice-warn t-notice" role="alert">
        <TriangleAlert :size="16" aria-hidden="true" />
        <div class="grow">
          <p>{{ t('draftConflict') }}</p>
          <blockquote v-if="conflict.draft && conflict.draft.text.trim()" class="conflict-quote">
            <span class="muted">{{ fmtDay(conflict.draft.day, true) }}</span>
            {{ excerpt(conflict.draft.text, 120) }}
          </blockquote>
          <div class="btn-row">
            <button type="button" class="btn btn-sm" @click="useServerDraft">{{ t('useDraft') }}</button>
            <button type="button" class="btn btn-sm btn-primary" @click="keepMine">{{ t('keepCurrent') }}</button>
          </div>
        </div>
      </div>
      <p v-else-if="restored" class="notice notice-leaf t-notice" role="status">
        <RotateCcw :size="15" aria-hidden="true" />
        <span class="grow">{{ t('draftRestored') }}</span>
        <button type="button" class="btn-icon x-sm" :aria-label="t('close')" @click="restored = false"><X :size="14" aria-hidden="true" /></button>
      </p>

      <div class="writer" :class="{ saving: saveState === 'saving', loading: !draftReady }">
        <label for="entry-text" class="sr-only">{{ t('todayQuestion') }}</label>
        <textarea
          id="entry-text"
          ref="ta"
          v-model="text"
          :placeholder="draftReady ? t('entryPlaceholder') : ''"
          :readonly="!draftReady || saveState === 'saving'"
          :aria-busy="!draftReady || saveState === 'saving'"
          :aria-invalid="emptyErr || undefined"
          aria-describedby="writer-status"
          spellcheck="false"
          @input="grow"
          @keydown="onKey"
        />
      </div>

      <footer class="writer-bar">
        <LocalSpeech :disabled="!draftReady || saveState === 'saving'" @insert="insertVoice" />
        <div id="writer-status" class="w-status" aria-live="polite">
          <span v-if="!draftReady" class="loading-line"><LoaderCircle :size="14" class="spin" aria-hidden="true" />{{ t('loading') }}</span>
          <span v-else-if="saveState === 'saving'" class="loading-line"><LoaderCircle :size="14" class="spin" aria-hidden="true" />{{ t('saving') }}</span>
          <span v-else-if="saveState === 'error' && emptyErr" class="err-text">{{ saveErr }}</span>
          <span v-else-if="saveState === 'error'" class="w-err" role="alert">
            <span class="err-text">{{ t('failedSave') }}</span>
            <span class="muted w-detail">{{ saveErr }}</span>
            <button type="button" class="link-btn" @click="submit(lastBest)">{{ t('retry') }}</button>
          </span>
          <span v-else-if="saveState === 'saved'" class="w-ok" :class="{ best: lastSavedBest }">
            <span class="stamp" aria-hidden="true"><Bookmark v-if="lastSavedBest" :size="12" /><Check v-else :size="12" /></span>{{ t('saved') }}
          </span>
          <span v-else-if="draftState === 'saving'" class="muted">{{ t('draftSaving') }}</span>
          <span v-else-if="draftState === 'failed'" class="w-err">
            <span class="err-text">{{ t('draftSaveFailed') }}</span>
            <button type="button" class="link-btn" @click="flush">{{ t('retry') }}</button>
          </span>
          <span v-else-if="draftState === 'saved'" class="muted">{{ t('draftSaved') }}</span>
          <span v-else class="muted kbd-hint"><kbd>Ctrl</kbd>+<kbd>Enter</kbd> {{ t('save') }}</span>
        </div>
        <div class="w-actions">
          <button type="button" class="btn" :disabled="!draftReady || saveState === 'saving' || !!conflict" @click="submit(false)">{{ t('save') }}</button>
          <button type="button" class="btn btn-seal" :disabled="!draftReady || saveState === 'saving' || !!conflict" @click="submit(true)">
            <Bookmark :size="15" aria-hidden="true" />{{ t('saveBest') }}
          </button>
        </div>
      </footer>
    </article>

    <section class="day-list" aria-labelledby="day-list-title">
      <h2 id="day-list-title" class="sec-title">
        {{ listTitle }}
        <span v-if="listState === 'ok' && list.length" class="count">{{ list.length }}</span>
      </h2>

      <LoadState v-if="listState !== 'ok'" :state="listState" :error="listErr" lines @retry="loadList()" />

      <div v-else-if="!list.length" class="empty empty-day">
        <Botanical kind="sprig" :width="92" animate />
        <p>{{ t('emptyToday') }}</p>
      </div>

      <TransitionGroup v-else tag="ol" name="card" class="stack">
        <li v-for="e in list" :key="e.id" class="card" :class="{ best: e.best, fresh: fresh.has(e.id) }">
          <span v-if="e.best" class="ribbon" role="img" :aria-label="t('bestBadge')" :title="t('bestBadge')" />
          <div class="card-top">
            <time class="card-time" :datetime="e.created_at">{{ fmtTime(e.created_at) }}</time>
          </div>
          <p v-if="titleOf(e)" class="card-title">{{ titleOf(e) }}</p>
          <p class="card-text">{{ e.text }}</p>
          <div class="card-foot">
            <EntryMeta :entry="e" />
            <div class="card-actions">
              <button v-if="e.best" type="button" class="btn btn-ghost btn-sm" :disabled="busy === e.id" @click="setBest(e, false)">
                {{ t('unbest') }}
              </button>
              <button v-else type="button" class="btn btn-ghost btn-sm best-btn" :disabled="busy === e.id" @click="setBest(e, true)">
                <Bookmark :size="13" aria-hidden="true" />{{ hasBest ? t('changeBest') : t('chooseBest') }}
              </button>
              <button type="button" class="btn-icon" :title="t('edit')" :aria-label="t('edit')" @click="openEntry(e, true)">
                <Pencil :size="15" aria-hidden="true" />
              </button>
              <button type="button" class="btn-icon" :title="t('expand')" :aria-label="t('expand')" @click="openEntry(e)">
                <Maximize2 :size="15" aria-hidden="true" />
              </button>
              <button type="button" class="btn-icon danger" :title="t('delete')" :aria-label="t('delete')" :disabled="busy === e.id" @click="remove(e)">
                <Trash2 :size="15" aria-hidden="true" />
              </button>
            </div>
          </div>
          <p v-if="e.job === 'failed'" class="card-warn">
            <TriangleAlert :size="13" aria-hidden="true" />{{ t('analysisFailed') }}
            <button type="button" class="link-btn" @click="openEntry(e)"><RotateCw :size="12" aria-hidden="true" />{{ t('reanalyze') }}</button>
          </p>
        </li>
      </TransitionGroup>
    </section>
  </div>
</template>

<style scoped>
.today {
  padding-top: 48px;
}
.today-sheet {
  padding: 40px 48px 26px 88px;
  overflow: hidden;
}
.margin-line {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 60px;
  width: 1px;
  background: var(--margin-red);
  box-shadow: 3px 0 0 rgba(227, 184, 170, 0.45);
}
.corner-sprig {
  position: absolute;
  top: 18px;
  right: 22px;
  opacity: 0.55;
  transform: rotate(14deg);
  pointer-events: none;
}
.backfill .margin-line {
  background: var(--line-strong);
  box-shadow: 3px 0 0 rgba(185, 173, 149, 0.4);
}

.t-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
  padding-right: 70px;
}
.date-block {
  position: relative;
  display: flex;
  align-items: center;
  gap: 14px;
  margin: -6px -10px;
  padding: 6px 10px;
  border-radius: var(--r);
  cursor: pointer;
  transition: background-color 0.18s;
}
.date-block:hover {
  background: rgba(239, 232, 218, 0.55);
}
.date-block:focus-within {
  outline: 2px solid var(--leaf);
  outline-offset: 2px;
}
.date-ico {
  display: inline-block;
  margin-left: 8px;
  vertical-align: -2px;
  color: var(--ink-2);
}
/* 保留原生日期框以便键盘与读屏，视觉上由页眉大字代替 */
.day-input {
  position: absolute;
  left: 10px;
  bottom: 4px;
  width: 1px;
  height: 1px;
  padding: 0;
  border: 0;
  opacity: 0;
  pointer-events: none;
}
.date-num {
  font: 400 64px/0.9 var(--font-num);
  color: var(--ink);
  letter-spacing: -0.02em;
  font-variant-numeric: lining-nums;
}
.date-meta {
  display: grid;
  gap: 2px;
  padding-left: 14px;
  border-left: 1px solid var(--line);
}
.date-month {
  font-family: var(--font-serif);
  font-size: 15px;
  letter-spacing: 0.12em;
  color: var(--ink-2);
}
.date-week {
  font-family: var(--font-hand);
  font-size: 16px;
  color: var(--seal);
  letter-spacing: 0.1em;
}
.day-pick {
  display: flex;
  align-items: center;
  gap: 8px;
}

.question {
  margin: 34px 0 14px;
  font-family: var(--font-serif);
  font-size: 22px;
  font-weight: 600;
  line-height: 1.55;
  letter-spacing: 0.04em;
  outline: none;
}
.t-notice {
  margin-bottom: 12px;
}
.conflict-quote {
  margin: 8px 0 10px;
  padding: 8px 12px;
  border-left: 3px solid #e4d2a4;
  background: rgba(255, 255, 255, 0.5);
  color: var(--ink-2);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.conflict-quote .muted {
  display: block;
  font-size: 12.5px;
}
.x-sm {
  width: 26px;
  height: 26px;
  margin: -3px -6px -3px 0;
}

.writer {
  --lh: 32px;
  position: relative;
}
/* 横线随焦点略微加深：像笔落到纸面时格线才“显”出来；正文用楷体，归档后的卡片用宋体印刷 */
.writer textarea {
  --rule-c: var(--rule);
  display: block;
  width: 100%;
  min-height: calc(var(--lh) * 5);
  padding: 2px 0 var(--lh);
  border: 0;
  resize: none;
  overflow: hidden;
  background-color: transparent;
  background-image: linear-gradient(to bottom, transparent calc(var(--lh) - 1px), var(--rule-c) calc(var(--lh) - 1px));
  background-size: 100% var(--lh);
  background-attachment: local;
  font-family: var(--font-hand);
  font-size: 19px;
  line-height: var(--lh);
  color: var(--ink);
  caret-color: var(--seal);
  outline: none;
}
.writer textarea:focus {
  --rule-c: #ddd3bf;
}
.writer textarea::placeholder {
  color: #7d7567;
  font-family: var(--font-hand);
}
.writer textarea:focus-visible {
  outline: none;
}
.writer::after {
  content: '';
  position: absolute;
  left: -28px;
  top: 8px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--seal);
  opacity: 0;
  transition: opacity 0.25s;
}
.writer:focus-within::after {
  opacity: 0.85;
}
.writer.saving textarea {
  color: var(--ink-3);
}
.writer.loading textarea {
  animation: pulse 1.4s ease-in-out infinite;
}

.writer-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-top: 6px;
  padding-top: 12px;
}
.w-status {
  flex: 1;
  min-width: 200px;
  font-size: 13.5px;
}
.w-err,
.w-ok {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
}
.w-ok {
  color: var(--leaf);
  gap: 8px;
  font-family: var(--font-hand);
  font-size: 15px;
}
.w-ok.best {
  color: var(--seal-ink);
}
/* 保存成功：一枚小印章按下去，0.36s 后静止，不推迟任何操作 */
.stamp {
  display: inline-grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border: 1.5px solid currentColor;
  border-radius: 4px;
  transform: rotate(-8deg);
  animation: stamp 0.36s cubic-bezier(0.3, 1.4, 0.5, 1);
}
@keyframes stamp {
  0% {
    opacity: 0;
    transform: rotate(-8deg) scale(1.7);
  }
  60% {
    opacity: 1;
    transform: rotate(-8deg) scale(0.92);
  }
}
.w-detail {
  font-size: 12.5px;
}
.kbd-hint {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
}
.w-actions {
  display: flex;
  gap: 8px;
}

.day-list {
  margin-top: 46px;
}
.day-list .sec-title {
  margin-bottom: 14px;
  padding-left: 4px;
}
.empty-day {
  padding-top: 26px;
}
.stack {
  display: grid;
  gap: 14px;
}
.card {
  position: relative;
  padding: 18px 22px 14px;
  background: var(--paper);
  border: 1px solid rgba(120, 100, 60, 0.13);
  border-radius: 3px;
  box-shadow: 0 1px 0 rgba(70, 55, 30, 0.04);
  transition: box-shadow 0.2s, transform 0.2s var(--ease);
}
.card:hover {
  box-shadow: 0 10px 24px -18px rgba(70, 50, 20, 0.45);
}
.card.best {
  border-color: #e3c4b8;
  background: #fdf8f2;
}
.card-top {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 4px;
}
.card-time {
  font: 500 12.5px var(--font-num);
  color: var(--ink-3);
  letter-spacing: 0.04em;
}
.card-title {
  font-family: var(--font-serif);
  font-weight: 600;
  font-size: 15.5px;
  margin-bottom: 2px;
  padding-right: 34px;
}
.card-text {
  font-family: var(--font-serif);
  font-size: 16px;
  line-height: 1.85;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding-right: 34px;
}
.card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 12px;
}
.card-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-left: auto;
}
.best-btn {
  color: var(--seal-ink);
}
.btn-icon.danger:hover {
  color: var(--danger);
  background: var(--seal-soft);
}
.card-warn {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  font-size: 13px;
  color: var(--ochre);
}
.card-warn .link-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.card-enter-active {
  transition: opacity 0.4s, transform 0.4s var(--ease);
}
.card-enter-from {
  opacity: 0;
  transform: translateY(-14px) scale(0.985);
}
/* 归档进列表：左缘一笔墨线自上而下画出，随后淡去 */
.card.fresh::before {
  content: '';
  position: absolute;
  left: -1px;
  top: 10px;
  bottom: 10px;
  width: 3px;
  border-radius: 2px;
  background: var(--leaf-2);
  transform-origin: top;
  animation: ink-stroke 1.6s var(--ease) forwards;
  pointer-events: none;
}
.card.best.fresh::before {
  background: var(--seal);
}
@keyframes ink-stroke {
  0% {
    transform: scaleY(0);
    opacity: 1;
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
.card-leave-active {
  transition: opacity 0.2s;
}
.card-leave-to {
  opacity: 0;
}

@media (max-width: 760px) {
  .today {
    padding-top: 16px;
  }
  .today-sheet {
    padding: 24px 18px 18px 36px;
  }
  .margin-line {
    left: 22px;
  }
  .corner-sprig {
    width: 44px;
    height: auto;
    right: 8px;
    top: 10px;
  }
  .t-head {
    padding-right: 36px;
  }
  .date-num {
    font-size: 50px;
  }
  .question {
    margin-top: 24px;
    font-size: 19px;
  }
  .writer {
    --lh: 30px;
  }
  .writer textarea {
    font-size: 17.5px;
  }
  .writer::after {
    left: -18px;
  }
  .writer-bar {
    gap: 8px;
  }
  .kbd-hint {
    display: none;
  }
  .w-actions {
    width: 100%;
  }
  .w-actions .btn {
    flex: 1;
  }
  .card {
    padding: 16px 16px 12px;
  }
  /* 标签与操作各占一行：操作不再被标签挤到换行中间 */
  .card-actions {
    width: 100%;
    justify-content: flex-end;
    padding-top: 6px;
    border-top: 1px dashed var(--rule);
  }
  .card-actions .btn-sm {
    margin-right: auto;
  }
}
</style>
