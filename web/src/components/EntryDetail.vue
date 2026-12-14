<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Bookmark, FolderOpen, History, Lock, LockOpen, Pencil, RefreshCw, Sparkles, Trash2, TriangleAlert } from 'lucide-vue-next'
import Modal from './Modal.vue'
import JobBadge from './JobBadge.vue'
import StatusChip from './StatusChip.vue'
import FieldInput from './FieldInput.vue'
import JsonView from './JsonView.vue'
import LoadState from './LoadState.vue'
import { t } from '../i18n'
import { call, errMsg } from '../api'
import { app, ask, bump, setDirty, toast, today } from '../store'
import { go } from '../router'
import { FIELD_NAMES, type AnalysisRecord, type Entry, type FieldName } from '../types'
import { fieldText, fmtDateTime, fmtDay, fmtWeekday, fromInput, mergedFields, tagList, toInput } from '../util'

const entry = ref<Entry | null>(null)
const editing = ref(false)
const eText = ref('')
const eDay = ref('')
const eBest = ref(false)
const editErr = ref('')
const busy = ref<string | null>(null)

const lockField = ref<FieldName | null>(null)
const lockVal = ref('')

const tab = ref<'' | 'history' | 'analysis'>('')
const hist = ref<Record<string, unknown>[] | null>(null)
const ahist = ref<AnalysisRecord[] | null>(null)
const tabState = ref<'loading' | 'error' | 'ok'>('ok')
const tabErr = ref('')

let poll: number | undefined

function resetEdit() {
  const e = entry.value
  if (!e) return
  eText.value = e.text
  eDay.value = e.day
  eBest.value = e.best
  editErr.value = ''
}

watch(
  () => app.detail,
  (v) => {
    clearTimeout(poll)
    if (!v) {
      entry.value = null
      return
    }
    entry.value = v.entry
    editing.value = v.edit
    lockField.value = null
    tab.value = ''
    hist.value = null
    ahist.value = null
    resetEdit()
    schedulePoll()
  },
  { immediate: true },
)

const merged = computed(() => (entry.value ? mergedFields(entry.value) : null))
const title = computed(() => {
  const ti = merged.value?.values.title
  return ti ? fieldText(ti) : entry.value ? fmtDay(entry.value.day, true) : ''
})
const dirty = computed(() => {
  const e = entry.value
  if (!e) return false
  if (editing.value && (eText.value !== e.text || eDay.value !== e.day || eBest.value !== e.best)) return true
  if (lockField.value && lockVal.value !== toInput(lockField.value, merged.value?.values[lockField.value])) return true
  return false
})
watch(dirty, (v) => setDirty('detail', v))

async function refresh(dayHint?: string) {
  const e = entry.value
  if (!e) return
  const day = dayHint ?? e.day
  try {
    const rows = (await call<Entry[]>('entries', { start: day, end: day })) ?? []
    const found = rows.find((r) => r.id === e.id)
    const cur = entry.value
    if (found && cur?.id === found.id) {
      // 编辑中冻结版本号与正文字段：别处的改动不能悄悄变成本次保存的基准，保存时由服务端按冻结的 revision 判冲突
      entry.value = editing.value ? { ...found, revision: cur.revision, text: cur.text, day: cur.day, best: cur.best } : found
      if (!editing.value) resetEdit()
    }
  } catch {
    /* 详情刷新失败不打断用户；下次操作会再试 */
  }
  schedulePoll()
}

function schedulePoll() {
  clearTimeout(poll)
  const j = entry.value?.job
  if (j === 'pending' || j === 'running') poll = window.setTimeout(() => refresh(), 4000)
}
onBeforeUnmount(() => clearTimeout(poll))

async function close() {
  if (dirty.value) {
    const ok = await ask({ message: t('unsavedChanges'), confirm: t('discardChanges'), cancel: t('keepEditing'), danger: true })
    if (!ok) return
  }
  setDirty('detail', false)
  app.detail = null
}

function startEdit() {
  resetEdit()
  editing.value = true
}
async function cancelEdit() {
  const e = entry.value
  if (e && (eText.value !== e.text || eDay.value !== e.day || eBest.value !== e.best)) {
    const ok = await ask({ message: t('unsavedChanges'), confirm: t('discardChanges'), cancel: t('keepEditing'), danger: true })
    if (!ok) return
  }
  editing.value = false
  resetEdit()
  // 退出编辑后才接受服务端最新版本
  await refresh()
}

async function saveEdit() {
  const e = entry.value
  if (!e) return
  if (!eText.value.trim()) {
    editErr.value = t('emptyEntryError')
    return
  }
  busy.value = 'edit'
  editErr.value = ''
  try {
    await call('edit', { entry_id: e.id, revision: e.revision, text: eText.value, day: eDay.value, best: eBest.value })
    editing.value = false
    await refresh(eDay.value)
    resetEdit()
    toast(t('saved'))
    bump()
  } catch (err) {
    editErr.value = errMsg(err)
  } finally {
    busy.value = null
  }
}

async function toggleBest() {
  const e = entry.value
  if (!e) return
  busy.value = 'best'
  try {
    await call('best', { entry_id: e.id, best: !e.best })
    await refresh()
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}

async function reanalyze() {
  const e = entry.value
  if (!e) return
  busy.value = 'reanalyze'
  try {
    await call('reanalyze', { entry_ids: [e.id] })
    toast(t('analysisPending'), 'info')
    await refresh()
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}

async function remove() {
  const e = entry.value
  if (!e) return
  const ok = await ask({ message: t('confirmDelete'), confirm: t('delete'), danger: true })
  if (!ok) return
  busy.value = 'delete'
  try {
    await call('delete', { entry_id: e.id, revision: e.revision })
    setDirty('detail', false)
    app.detail = null
    toast(t('success'))
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}

function startLock(f: FieldName) {
  lockField.value = f
  lockVal.value = toInput(f, merged.value?.values[f])
}
async function doLock() {
  const e = entry.value
  const f = lockField.value
  if (!e || !f) return
  busy.value = `lock:${f}`
  try {
    await call('lock', { entry_id: e.id, field: f, value: fromInput(f, lockVal.value) })
    lockField.value = null
    await refresh()
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}
async function doUnlock(f: FieldName) {
  const e = entry.value
  if (!e) return
  busy.value = `unlock:${f}`
  try {
    await call('unlock', { entry_id: e.id, field: f })
    await refresh()
    bump()
  } catch (err) {
    toast(errMsg(err), 'error')
  } finally {
    busy.value = null
  }
}

async function openTab(x: 'history' | 'analysis') {
  if (tab.value === x) {
    tab.value = ''
    return
  }
  tab.value = x
  await loadTab()
}
async function loadTab() {
  const e = entry.value
  if (!e || !tab.value) return
  tabState.value = 'loading'
  try {
    if (tab.value === 'history') hist.value = (await call<Record<string, unknown>[]>('history', { entry_id: e.id })) ?? []
    else ahist.value = (await call<AnalysisRecord[]>('analysis_history', { entry_id: e.id })) ?? []
    tabState.value = 'ok'
  } catch (err) {
    tabState.value = 'error'
    tabErr.value = errMsg(err)
  }
}

const projectHref = computed(() => (entry.value ? `#/projects?${new URLSearchParams({ entry: entry.value.id })}` : '#/projects'))
/** 去项目页关联本条；走 go()，有未保存改动时照常先确认，不绕过脏状态 */
function linkProject(ev: MouseEvent) {
  const e = entry.value
  if (!e || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button !== 0) return
  ev.preventDefault()
  go('projects', { entry: e.id })
}

const isStale = (f: string) => !!entry.value?.stale_locks?.includes(f)
const hasLock = computed(() => !!merged.value && FIELD_NAMES.some((f) => merged.value!.source[f] === 'lock'))
const hasAnyField = computed(() => !!merged.value && FIELD_NAMES.some((f) => merged.value!.source[f]))
const resultFields = (r: unknown) =>
  r && typeof r === 'object' ? FIELD_NAMES.filter((f) => (r as Record<string, unknown>)[f] != null && (r as Record<string, unknown>)[f] !== '') : []
</script>

<template>
  <Modal :open="!!entry" :title="title" wide @close="close">
    <template v-if="entry && merged">
      <div class="d-head">
        <span class="d-date">
          <!-- 无标题时弹层标题已是日期，这里只补星期 -->
          <template v-if="merged.values.title">{{ fmtDay(entry.day, true) }} · </template>{{ fmtWeekday(entry.day) }}
        </span>
        <span class="chip">{{ t('revision') }} {{ entry.revision }}</span>
        <span v-if="entry.best" class="chip chip-seal"><Bookmark :size="12" aria-hidden="true" />{{ t('bestBadge') }}</span>
        <JobBadge :job="entry.job" :error="entry.error" />
        <!-- 编辑中也可点；离开前由 go() 统一询问是否放弃改动 -->
        <a class="btn btn-ghost btn-sm d-project" :href="projectHref" @click="linkProject">
          <FolderOpen :size="14" aria-hidden="true" />{{ t('linkProject') }}
        </a>
      </div>

      <form v-if="editing" class="d-edit" @submit.prevent="saveEdit">
        <label class="sr-only" for="d-edit-text">{{ t('edit') }}</label>
        <textarea id="d-edit-text" v-model="eText" class="textarea d-textarea" rows="6" data-autofocus />
        <div class="d-edit-row">
          <label class="field">
            <span class="label">{{ t('entryDay') }}</span>
            <input v-model="eDay" type="date" class="input" :max="today()" required />
          </label>
          <label class="check"><input v-model="eBest" type="checkbox" />{{ t('bestBadge') }}</label>
        </div>
        <p v-if="editErr" class="notice notice-err" role="alert">{{ editErr }}</p>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary" :disabled="busy === 'edit'">{{ busy === 'edit' ? t('saving') : t('saveChanges') }}</button>
          <button type="button" class="btn" @click="cancelEdit">{{ t('cancel') }}</button>
        </div>
      </form>
      <div v-else class="d-text">{{ entry.text }}</div>

      <p v-if="entry.job === 'pending' || entry.job === 'running'" class="notice notice-leaf d-note">
        <Sparkles :size="15" aria-hidden="true" />{{
          entry.job === 'pending' && (entry.error === 'missing_files' || entry.error === 'disabled') ? t('aiUnavailable') : t('analysisPending')
        }}
      </p>
      <p v-else-if="entry.job === 'failed'" class="notice notice-warn d-note">
        <TriangleAlert :size="15" aria-hidden="true" />{{ t('analysisFailed') }}
      </p>

      <section class="d-fields" :aria-label="t('analysisFields')">
        <h3 class="sec-title">{{ t('analysisFields') }}</h3>
        <p v-if="!hasAnyField" class="muted d-none">{{ t('noAnalysis') }}</p>
        <dl class="f-grid">
          <div v-for="f in FIELD_NAMES" :key="f" class="f-row" :class="{ locked: merged.source[f] === 'lock', stale: isStale(f) }">
            <dt>
              {{ t(f) }}
              <Lock v-if="merged.source[f] === 'lock'" :size="12" class="f-lock" :aria-label="t('lockedHint')" />
            </dt>
            <dd>
              <form v-if="lockField === f" class="f-lockform" @submit.prevent="doLock">
                <FieldInput v-model="lockVal" :field="f" />
                <div class="btn-row">
                  <button type="submit" class="btn btn-sm btn-primary" :disabled="busy === `lock:${f}`">
                    <Lock :size="13" aria-hidden="true" />{{ t('lock') }}
                  </button>
                  <button type="button" class="btn btn-sm" @click="lockField = null">{{ t('cancel') }}</button>
                </div>
              </form>
              <template v-else>
                <span class="f-val">
                  <StatusChip v-if="f === 'status' && merged.values[f]" :status="merged.values[f]" />
                  <template v-else-if="f === 'tags' && tagList(merged.values[f]).length">
                    <span v-for="tg in tagList(merged.values[f])" :key="tg" class="tag">#{{ tg }}</span>
                  </template>
                  <template v-else-if="fieldText(merged.values[f])">{{ fieldText(merged.values[f]) }}</template>
                  <span v-else class="muted">—</span>
                </span>
                <span v-if="isStale(f)" class="f-stale"><TriangleAlert :size="12" aria-hidden="true" />{{ t('staleLock') }}</span>
              </template>
            </dd>
            <div v-if="lockField !== f" class="f-act">
              <button
                v-if="merged.source[f] === 'lock'"
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="busy === `unlock:${f}`"
                @click="doUnlock(f)"
              >
                <LockOpen :size="13" aria-hidden="true" />{{ t('unlock') }}
              </button>
              <button type="button" class="btn btn-ghost btn-sm" @click="startLock(f)">
                <Pencil :size="13" aria-hidden="true" />{{ merged.source[f] === 'lock' ? t('correct') : t('lock') }}
              </button>
            </div>
          </div>
        </dl>
        <p v-if="hasLock" class="d-lockhint muted"><Lock :size="12" aria-hidden="true" />{{ t('lockedHint') }}</p>
      </section>

      <div class="d-tabs" role="group">
        <button type="button" class="btn btn-sm" :aria-expanded="tab === 'history'" @click="openTab('history')">
          <History :size="14" aria-hidden="true" />{{ t('history') }}
        </button>
        <button type="button" class="btn btn-sm" :aria-expanded="tab === 'analysis'" @click="openTab('analysis')">
          <Sparkles :size="14" aria-hidden="true" />{{ t('analysisHistory') }}
        </button>
      </div>

      <section v-if="tab" class="d-tabpanel">
        <LoadState v-if="tabState !== 'ok'" :state="tabState" :error="tabErr" @retry="loadTab" />
        <template v-else-if="tab === 'history'">
          <p v-if="!hist?.length" class="muted">{{ t('emptyHistory') }}</p>
          <ol v-else class="h-list">
            <li v-for="(h, i) in hist" :key="i" class="h-item">
              <div class="h-meta">
                <span v-if="h.revision != null" class="chip">{{ t('revision') }} {{ h.revision }}</span>
                <span v-if="h.day">{{ fmtDay(String(h.day), true) }}</span>
                <span v-if="h.created_at || h.updated_at" class="muted">{{ fmtDateTime(String(h.created_at || h.updated_at)) }}</span>
                <span v-if="h.best" class="chip chip-seal"><Bookmark :size="11" aria-hidden="true" />{{ t('bestBadge') }}</span>
              </div>
              <p v-if="typeof h.text === 'string'" class="h-text">{{ h.text }}</p>
              <JsonView v-else :value="h" />
            </li>
          </ol>
        </template>
        <template v-else>
          <p v-if="!ahist?.length" class="muted">{{ t('emptyHistory') }}</p>
          <ol v-else class="h-list">
            <li v-for="a in ahist" :key="a.id" class="h-item" :class="{ active: a.active }">
              <div class="h-meta">
                <span class="chip">{{ t('revision') }} {{ a.revision }}</span>
                <span v-if="a.active" class="chip chip-leaf">{{ t('activeAnalysis') }}</span>
                <span class="muted mono">{{ a.config_id }}</span>
                <span class="muted">{{ fmtDateTime(a.created_at) }}</span>
              </div>
              <dl v-if="resultFields(a.result).length" class="a-fields">
                <template v-for="f in resultFields(a.result)" :key="f">
                  <dt>{{ t(f) }}</dt>
                  <dd>{{ fieldText((a.result as Record<string, unknown>)[f]) }}</dd>
                </template>
              </dl>
              <JsonView v-else :value="a.result" />
            </li>
          </ol>
        </template>
      </section>
    </template>

    <template #foot>
      <template v-if="entry && !editing">
        <button type="button" class="btn btn-danger" :disabled="busy === 'delete'" @click="remove">
          <Trash2 :size="15" aria-hidden="true" />{{ t('delete') }}
        </button>
        <span class="spacer" />
        <button type="button" class="btn" :disabled="busy === 'reanalyze'" @click="reanalyze">
          <RefreshCw :size="15" :class="{ spin: busy === 'reanalyze' }" aria-hidden="true" />{{ t('reanalyze') }}
        </button>
        <button type="button" class="btn" :disabled="busy === 'best'" @click="toggleBest">
          <Bookmark :size="15" aria-hidden="true" />{{ entry.best ? t('unbest') : t('chooseBest') }}
        </button>
        <button type="button" class="btn btn-primary" @click="startEdit">
          <Pencil :size="15" aria-hidden="true" />{{ t('edit') }}
        </button>
      </template>
    </template>
  </Modal>
</template>

<style scoped>
.d-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
}
.d-date {
  font-family: var(--font-serif);
  color: var(--ink-2);
  margin-right: 4px;
}
.d-project {
  margin-left: auto;
  color: var(--leaf);
  text-decoration: none;
}
.d-text {
  padding: 4px 0 18px;
  font-family: var(--font-serif);
  font-size: 17px;
  line-height: 1.95;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.d-edit {
  display: grid;
  gap: 12px;
  margin-bottom: 18px;
}
.d-textarea {
  font-family: var(--font-serif);
  font-size: 16px;
  min-height: 140px;
}
.d-edit-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 18px;
}
.d-edit-row .field {
  width: 190px;
}
.d-note {
  margin-bottom: 18px;
}
.d-fields {
  padding-top: 18px;
  border-top: 1px dashed var(--line);
}
.d-fields .sec-title {
  margin-bottom: 10px;
}
.d-none {
  margin-bottom: 8px;
  font-size: 14px;
}
.f-grid {
  margin: 0;
}
.f-row {
  display: grid;
  grid-template-columns: 6.5em 1fr auto;
  gap: 4px 14px;
  align-items: start;
  padding: 8px 0;
  border-bottom: 1px solid var(--rule);
}
.f-row dt {
  display: flex;
  align-items: center;
  gap: 5px;
  padding-top: 4px;
  font-size: 13px;
  color: var(--ink-3);
}
.f-row.locked dt {
  color: var(--leaf);
}
.f-lock {
  color: var(--leaf);
}
.f-row dd {
  margin: 0;
  min-width: 0;
  padding-top: 2px;
}
.f-val {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  overflow-wrap: anywhere;
}
.f-stale {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--ochre);
}
.f-act {
  display: flex;
  gap: 2px;
}
.f-lockform {
  display: grid;
  gap: 8px;
}
.d-lockhint {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  font-size: 12.5px;
}
.d-tabs {
  display: flex;
  gap: 8px;
  margin-top: 22px;
}
.d-tabs [aria-expanded='true'] {
  background: var(--paper-3);
  border-color: var(--ink-3);
}
.d-tabpanel {
  margin-top: 12px;
}
.h-list {
  display: grid;
  gap: 10px;
}
.h-item {
  padding: 10px 14px;
  border-left: 2px solid var(--line);
  background: #fffdf8;
}
.h-item.active {
  border-left-color: var(--leaf);
}
.h-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  margin-bottom: 6px;
}
.mono {
  font-family: var(--font-mono);
  font-size: 12px;
}
.h-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: var(--font-serif);
}
.a-fields {
  display: grid;
  grid-template-columns: 6em 1fr;
  gap: 2px 12px;
  margin: 0;
  font-size: 13.5px;
}
.a-fields dt {
  color: var(--ink-3);
}
.a-fields dd {
  margin: 0;
  overflow-wrap: anywhere;
}
@media (max-width: 760px) {
  .f-row {
    grid-template-columns: 5em 1fr;
  }
  .f-act {
    grid-column: 2;
  }
}
</style>
