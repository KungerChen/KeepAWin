<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch, watchEffect } from 'vue'
import { ArrowRight, BookOpenText, Combine, Milestone, Pencil, RefreshCw, TriangleAlert, Unlink, X } from 'lucide-vue-next'
import LoadState from '../../components/LoadState.vue'
import { t } from '../../i18n'
import { ask, openEntryById, setDirty, toast } from '../../store'
import type { Id } from '../../types'
import { fmtMonth, fmtRange, fmtWeekday } from '../../util'
import { loadTimeline, mutate, nameTaken, pj, projectById, sid, type TLEntry } from './model'

const props = defineProps<{ projectId: Id }>()
const emit = defineEmits<{ (e: 'merged', target: Id): void }>()

const key = computed(() => sid(props.projectId))
const project = computed(() => projectById(props.projectId))
const tl = computed(() => pj.timelines[key.value])
const tlState = computed(() => (tl.value ? 'ok' : pj.tlBusy[key.value] === 'error' ? 'error' : 'loading'))

watchEffect(() => {
  const k = key.value
  if (!pj.timelines[k] && !pj.tlBusy[k]) loadTimeline(props.projectId)
})

const vFocus = { mounted: (el: HTMLElement) => el.focus() }

/* ── 时间线 ── */
const newestFirst = ref(false)
const expanded = ref(new Set<string>())

interface Row extends TLEntry {
  newStage: boolean
}
const ordered = computed<Row[]>(() => {
  const list = (tl.value?.entries ?? []).slice().sort((a, b) => (a.day < b.day ? -1 : a.day > b.day ? 1 : 0))
  let prev = ''
  const rows = list.map((e) => {
    const s = (e.stage || '').trim()
    const r = { ...e, newStage: !!s && s !== prev }
    if (s) prev = s
    return r
  })
  return newestFirst.value ? rows.reverse() : rows
})
const months = computed(() => {
  const out: { key: string; days: { day: string; items: Row[] }[] }[] = []
  for (const e of ordered.value) {
    const mk = e.day.slice(0, 7)
    let m = out[out.length - 1]
    if (!m || m.key !== mk) out.push((m = { key: mk, days: [] }))
    let d = m.days[m.days.length - 1]
    if (!d || d.day !== e.day) m.days.push((d = { day: e.day, items: [] }))
    d.items.push(e)
  }
  return out
})
const stages = computed(() => {
  const s: string[] = []
  for (const e of (tl.value?.entries ?? []).slice().sort((a, b) => (a.day < b.day ? -1 : 1)))
    if (e.stage && !s.includes(e.stage)) s.push(e.stage)
  return s
})
const span = computed(() => {
  const days = (tl.value?.entries ?? []).map((e) => e.day).sort()
  return days.length ? fmtRange(days[0], days[days.length - 1]) : ''
})
const staleCount = computed(() => (tl.value?.entries ?? []).filter((e) => e.stale).length)

function toggleExpand(id: string) {
  const s = new Set(expanded.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  expanded.value = s
}
const longText = (s: string) => Array.from(s || '').length > 140

/* ── 阶段编辑（单条） ── */
const stageFor = ref<string | null>(null)
const stageVal = ref('')
const busy = ref<string | null>(null)

function startStage(e: TLEntry) {
  stageFor.value = e.id
  stageVal.value = e.stage || ''
}
async function saveStage(e: TLEntry) {
  const v = stageVal.value.trim()
  if (v === (e.stage || '')) return void (stageFor.value = null)
  busy.value = `stage:${e.id}`
  const ok = await mutate('project_link', { project_id: props.projectId, entry_id: e.id, revision: e.revision, stage: v }, [props.projectId])
  busy.value = null
  if (ok) {
    stageFor.value = null
    toast(t('prStageSaved'))
  }
}

async function confirmLatest(e: TLEntry) {
  const ok = await ask({
    title: t('prConfirmLatestTitle'),
    message: t('prConfirmLatestMsg', { name: project.value?.name ?? '' }),
    confirm: t('prConfirmLatest'),
  })
  if (!ok) return
  busy.value = `fix:${e.id}`
  if (await mutate('project_link', { project_id: props.projectId, entry_id: e.id, revision: e.revision, stage: e.stage || '' }, [props.projectId]))
    toast(t('success'))
  busy.value = null
}

async function remove(e: TLEntry) {
  const name = project.value?.name ?? ''
  const ok = await ask({ title: t('prRemoveTitle'), message: t('prRemoveMsg', { name }), confirm: t('prRemove'), danger: true })
  if (!ok) return
  busy.value = `rm:${e.id}`
  if (await mutate('project_remove', { project_id: props.projectId, entry_id: e.id, revision: e.revision }, [props.projectId]))
    toast(t('prRemoved', { name }))
  busy.value = null
}

/* ── 改名 / 别名 ── */
const editing = ref(false)
const eName = ref('')
const eAliases = ref<string[]>([])
const aliasInput = ref('')
const editErr = ref('')

function startEdit() {
  const p = project.value
  if (!p) return
  merging.value = false
  eName.value = p.name
  eAliases.value = [...(p.aliases || [])]
  aliasInput.value = ''
  editErr.value = ''
  editing.value = true
}
function addAlias() {
  const parts = aliasInput.value.split(/[,，、]/).map((x) => x.trim()).filter(Boolean)
  for (const a of parts) if (!eAliases.value.includes(a) && a !== eName.value.trim()) eAliases.value.push(a)
  aliasInput.value = ''
}
function onAliasKey(ev: KeyboardEvent) {
  if (ev.key === 'Enter' || ev.key === ',' || ev.key === '，') {
    if (aliasInput.value.trim()) {
      ev.preventDefault()
      addAlias()
    }
  } else if (ev.key === 'Backspace' && !aliasInput.value && eAliases.value.length) {
    eAliases.value.pop()
  }
}
async function saveEdit() {
  const p = project.value
  if (!p) return
  addAlias()
  const name = eName.value.trim()
  editErr.value = ''
  if (!name) return void (editErr.value = t('prNameRequired'))
  const clash = [name, ...eAliases.value].find((x) => nameTaken(x, p.id))
  if (clash) return void (editErr.value = t('prNameTakenBy', { name: clash }))
  busy.value = 'edit'
  const ok = await mutate('project_save', { project_id: p.id, name, aliases: eAliases.value }, [p.id])
  busy.value = null
  if (ok) {
    editing.value = false
    toast(t('saved'))
  }
}

/* ── 合并 ── */
const merging = ref(false)
const mergeTarget = ref('')
const mergeOptions = computed(() => (pj.state?.projects ?? []).filter((p) => sid(p.id) !== key.value))

function startMerge() {
  editing.value = false
  mergeTarget.value = ''
  merging.value = true
}
async function doMerge() {
  const from = project.value
  const to = mergeOptions.value.find((p) => sid(p.id) === mergeTarget.value)
  if (!from || !to) return
  const ok = await ask({
    title: t('prMergeTitle'),
    message: t('prMergeMsg', { from: from.name, to: to.name }),
    detail: t('prMergeDetail', { n: from.count }),
    confirm: t('prMergeAction'),
    danger: true,
  })
  if (!ok) return
  busy.value = 'merge'
  const done = await mutate('project_merge', { project_id: from.id, target_id: to.id, confirmed: true }, [from.id, to.id])
  busy.value = null
  if (done) {
    merging.value = false
    toast(t('prMerged', { to: to.name }))
    emit('merged', to.id)
  }
}

/* ── 脏状态 ── */
const dirty = computed(() => {
  const p = project.value
  if (editing.value && p && (eName.value.trim() !== p.name || aliasInput.value.trim() || eAliases.value.join('\u0001') !== (p.aliases || []).join('\u0001')))
    return true
  if (stageFor.value) {
    const e = tl.value?.entries.find((x) => x.id === stageFor.value)
    if (e && stageVal.value.trim() !== (e.stage || '')) return true
  }
  return false
})
watch(dirty, (v) => setDirty('projectTimeline', v))
onBeforeUnmount(() => setDirty('projectTimeline', false))

async function cancelEdit() {
  if (dirty.value && editing.value) {
    const ok = await ask({ message: t('unsavedChanges'), confirm: t('discardChanges'), cancel: t('keepEditing'), danger: true })
    if (!ok) return
  }
  editing.value = false
}

/* 切换项目时收起未完成的表单 */
watch(key, () => {
  editing.value = false
  merging.value = false
  stageFor.value = null
  expanded.value = new Set()
})
</script>

<template>
  <section v-if="project" class="sheet ptl" :aria-labelledby="`pr-p-${key}`">
    <header class="ptl-head">
      <template v-if="!editing">
        <div class="ptl-title">
          <h2 :id="`pr-p-${key}`" tabindex="-1">{{ project.name }}</h2>
          <ul v-if="project.aliases?.length" class="ptl-aliases" :aria-label="t('prAliases')">
            <li v-for="a in project.aliases" :key="a" class="chip chip-ghost">{{ a }}</li>
          </ul>
        </div>
        <div class="ptl-acts">
          <button type="button" class="btn btn-ghost btn-sm" @click="startEdit"><Pencil :size="14" aria-hidden="true" />{{ t('prEditName') }}</button>
          <button v-if="mergeOptions.length" type="button" class="btn btn-ghost btn-sm" :aria-expanded="merging" @click="merging ? (merging = false) : startMerge()">
            <Combine :size="14" aria-hidden="true" />{{ t('merge') }}
          </button>
        </div>
      </template>

      <!-- 改名与别名 -->
      <form v-else class="ptl-edit" @submit.prevent="saveEdit" @keydown.esc.prevent="cancelEdit">
        <h2 :id="`pr-p-${key}`" class="sr-only">{{ project.name }}</h2>
        <label class="field">
          <span class="label">{{ t('prProjectName') }}</span>
          <input v-model="eName" v-focus class="input ptl-name-in" maxlength="40" :aria-invalid="!!editErr" @input="editErr = ''" />
        </label>
        <div class="field">
          <label class="label" for="pr-alias-in">{{ t('prAliases') }}</label>
          <div class="alias-box" @click="($event.currentTarget as HTMLElement).querySelector('input')?.focus()">
            <span v-for="(a, i) in eAliases" :key="a" class="chip">
              {{ a }}
              <button type="button" class="alias-x" :aria-label="t('prRemoveAlias', { name: a })" @click.stop="eAliases.splice(i, 1)">
                <X :size="11" aria-hidden="true" />
              </button>
            </span>
            <input id="pr-alias-in" v-model="aliasInput" class="alias-in" maxlength="40" :placeholder="t('prAliasPlaceholder')" @keydown="onAliasKey" @blur="addAlias" />
          </div>
          <span class="help">{{ t('prAliasHelp') }}</span>
        </div>
        <p v-if="editErr" class="err-text ptl-err" role="alert">{{ editErr }}</p>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary btn-sm" :disabled="busy === 'edit'">{{ busy === 'edit' ? t('saving') : t('save') }}</button>
          <button type="button" class="btn btn-sm" @click="cancelEdit">{{ t('cancel') }}</button>
        </div>
      </form>
    </header>

    <!-- 合并 -->
    <Transition name="fold">
      <form v-if="merging" class="ptl-merge" @submit.prevent="doMerge" @keydown.esc.prevent="merging = false">
        <span class="ptl-merge-from">{{ project.name }}</span>
        <ArrowRight :size="15" aria-hidden="true" />
        <label class="sr-only" for="pr-merge-to">{{ t('mergeInto') }}</label>
        <select id="pr-merge-to" v-model="mergeTarget" v-focus class="select" required>
          <option value="" disabled>{{ t('mergeInto') }}</option>
          <option v-for="p in mergeOptions" :key="sid(p.id)" :value="sid(p.id)">{{ p.name }}</option>
        </select>
        <button type="submit" class="btn btn-sm btn-danger" :disabled="!mergeTarget || busy === 'merge'">{{ t('prMergeAction') }}</button>
        <button type="button" class="btn btn-sm btn-ghost" @click="merging = false">{{ t('cancel') }}</button>
        <p class="ptl-merge-note">{{ t('prMergeNote') }}</p>
      </form>
    </Transition>

    <div v-if="tl && tl.entries.length" class="ptl-summary">
      <span>{{ span }}</span>
      <span>{{ t('prEntryCount', { n: tl.entries.length }) }}</span>
      <span v-if="stages.length">{{ t('prStageCount', { n: stages.length }) }}</span>
      <span v-if="staleCount" class="chip chip-ochre"><TriangleAlert :size="11" aria-hidden="true" />{{ t('prStaleCount', { n: staleCount }) }}</span>
      <div class="seg ptl-order" role="group" :aria-label="t('prOrder')">
        <button type="button" :aria-pressed="!newestFirst" @click="newestFirst = false">{{ t('prOrderOldest') }}</button>
        <button type="button" :aria-pressed="newestFirst" @click="newestFirst = true">{{ t('prOrderNewest') }}</button>
      </div>
    </div>

    <LoadState v-if="tlState !== 'ok'" :state="tlState" lines @retry="loadTimeline(projectId, true)" />
    <p v-else-if="!tl?.entries.length" class="ptl-empty hand">{{ t('prTimelineEmpty') }}</p>

    <div v-else class="ptl-body">
      <section v-for="m in months" :key="m.key" class="ptl-month">
        <h3 class="ptl-month-h">{{ fmtMonth(m.key) }}</h3>
        <div v-for="d in m.days" :key="d.day" class="ptl-day">
          <div class="ptl-day-head">
            <span class="ptl-day-n">{{ Number(d.day.slice(8)) }}</span>
            <span class="ptl-day-w">{{ fmtWeekday(d.day) }}</span>
          </div>
          <ul class="ptl-items">
            <li v-for="e in d.items" :key="e.id" class="ptl-item" :class="{ stale: e.stale }">
              <p v-if="e.newStage && !newestFirst" class="ptl-stage-mark"><Milestone :size="13" aria-hidden="true" />{{ e.stage }}</p>

              <p class="ptl-text" :class="{ clamp: longText(e.text) && !expanded.has(e.id) }">{{ e.text }}</p>
              <button v-if="longText(e.text)" type="button" class="link-btn ptl-more" :aria-expanded="expanded.has(e.id)" @click="toggleExpand(e.id)">
                {{ expanded.has(e.id) ? t('collapse') : t('expand') }}
              </button>

              <div class="ptl-meta">
                <form v-if="stageFor === e.id" class="ptl-stage-form" @submit.prevent="saveStage(e)" @keydown.esc.prevent="stageFor = null">
                  <label class="sr-only" :for="`pr-st-${e.id}`">{{ t('prStage') }}</label>
                  <input
                    :id="`pr-st-${e.id}`"
                    v-model="stageVal"
                    v-focus
                    class="input"
                    maxlength="40"
                    :list="`pr-st-list-${key}`"
                    :placeholder="t('prStagePlaceholder')"
                  />
                  <button type="submit" class="btn btn-sm btn-primary" :disabled="busy === `stage:${e.id}`">{{ t('save') }}</button>
                  <button type="button" class="btn btn-sm btn-ghost" @click="stageFor = null">{{ t('cancel') }}</button>
                  <p v-if="e.stale" class="ptl-stage-note">{{ t('prStageConfirmsLatest') }}</p>
                </form>
                <button v-else type="button" class="ptl-stage" :class="{ empty: !e.stage }" :title="t('prEditStage')" @click="startStage(e)">
                  <Milestone :size="12" aria-hidden="true" />{{ e.stage || t('prAddStage') }}
                  <span class="sr-only">{{ t('prEditStage') }}</span>
                </button>

                <span v-if="e.stale" class="chip chip-ochre">
                  <TriangleAlert :size="11" aria-hidden="true" />{{ t('prStale', { from: e.confirmed_revision, to: e.revision }) }}
                </span>

                <span class="ptl-acts">
                  <button type="button" class="btn btn-ghost btn-sm" @click="openEntryById(e.id, e.day)">
                    <BookOpenText :size="13" aria-hidden="true" />{{ t('openEvidence') }}
                  </button>
                  <button v-if="e.stale" type="button" class="btn btn-ghost btn-sm" :disabled="busy === `fix:${e.id}`" @click="confirmLatest(e)">
                    <RefreshCw :size="13" aria-hidden="true" />{{ t('prConfirmLatest') }}
                  </button>
                  <button type="button" class="btn btn-ghost btn-sm" :disabled="busy === `rm:${e.id}`" @click="remove(e)">
                    <Unlink :size="13" aria-hidden="true" />{{ t('prRemove') }}
                  </button>
                </span>
              </div>
            </li>
          </ul>
        </div>
      </section>
      <datalist :id="`pr-st-list-${key}`">
        <option v-for="s in stages" :key="s" :value="s" />
      </datalist>
    </div>
  </section>
</template>

<style scoped>
.ptl {
  padding: 24px 28px 28px;
  min-width: 0;
}
.ptl-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px 16px;
}
.ptl-title {
  min-width: 0;
}
.ptl-title h2 {
  font-family: var(--font-serif);
  font-size: 24px;
  letter-spacing: 0.04em;
  overflow-wrap: anywhere;
  outline: none;
}
.ptl-aliases {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.ptl-acts {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
}
.ptl-edit {
  display: grid;
  gap: 12px;
  width: 100%;
}
.ptl-name-in {
  font-family: var(--font-serif);
  font-size: 17px;
}
.alias-box {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-height: 38px;
  padding: 5px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r);
  background: #fffdf8;
  cursor: text;
}
.alias-box:focus-within {
  border-color: var(--leaf);
  box-shadow: 0 0 0 3px var(--leaf-soft);
}
.alias-x {
  display: inline-grid;
  place-items: center;
  width: 16px;
  height: 16px;
  margin-right: -4px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--ink-3);
}
.alias-x:hover {
  background: var(--paper-3);
  color: var(--ink);
}
.alias-in {
  flex: 1 1 8em;
  min-width: 6em;
  border: 0;
  background: transparent;
  outline: none;
  min-height: 26px;
}
.ptl-err {
  font-size: 13.5px;
}

.ptl-merge {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid #e2bfb3;
  border-radius: var(--r);
  background: #fcf3ee;
}
.ptl-merge-from {
  font-family: var(--font-serif);
  font-weight: 600;
}
.ptl-merge .select {
  width: auto;
  min-width: 10em;
  max-width: 100%;
  min-height: 32px;
}
.ptl-merge-note {
  width: 100%;
  font-size: 12.5px;
  color: var(--seal-ink);
}

.ptl-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 14px;
  margin: 16px 0 6px;
  padding-bottom: 14px;
  border-bottom: 1px dashed var(--line);
  font-size: 13px;
  color: var(--ink-3);
}
.ptl-order {
  margin-left: auto;
}
.ptl-order button {
  min-height: 26px;
  padding: 2px 10px;
  font-size: 12.5px;
}
.ptl-empty {
  padding: 26px 0 10px;
  color: var(--ink-2);
  font-size: 16px;
}

/* 时间线 */
.ptl-month + .ptl-month {
  margin-top: 22px;
}
.ptl-month-h {
  margin: 14px 0 8px;
  font-family: var(--font-serif);
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--ink-2);
}
.ptl-day {
  display: grid;
  grid-template-columns: 58px minmax(0, 1fr);
  gap: 16px;
}
.ptl-day-head {
  position: relative;
  display: grid;
  justify-items: end;
  align-content: start;
  padding: 12px 14px 0 0;
  border-right: 1px solid var(--line);
}
.ptl-day-head::after {
  content: '';
  position: absolute;
  right: -4px;
  top: 21px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--paper);
  border: 1.5px solid var(--leaf-2);
}
.ptl-day-n {
  font: 400 24px/1 var(--font-num);
}
.ptl-day-w {
  margin-top: 4px;
  font-size: 12px;
  color: var(--ink-3);
}
.ptl-items {
  display: grid;
  gap: 4px;
  padding: 6px 0 14px;
}
.ptl-item {
  position: relative;
  padding: 6px 0 10px;
  animation: rise 0.32s var(--ease) both;
}
.ptl-item + .ptl-item {
  border-top: 1px solid var(--rule);
  padding-top: 12px;
}
.ptl-stage-mark {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  padding: 1px 10px 1px 8px;
  border-radius: 0 999px 999px 0;
  background: var(--seal-soft);
  color: var(--seal-ink);
  font-size: 12.5px;
  font-weight: 600;
  letter-spacing: 0.06em;
  box-shadow: inset 3px 0 0 var(--seal);
}
.ptl-text {
  font-family: var(--font-serif);
  font-size: 15.5px;
  line-height: 1.85;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ptl-text.clamp {
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.ptl-more {
  margin-top: 2px;
  font-size: 13px;
}
.ptl-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin-top: 8px;
}
.ptl-stage {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 26px;
  padding: 1px 10px;
  border: 1px solid #c7d4bd;
  border-radius: 999px;
  background: var(--leaf-soft);
  color: var(--leaf);
  font-size: 12.5px;
  transition: border-color 0.15s, background-color 0.15s;
}
.ptl-stage:hover {
  border-color: var(--leaf-2);
}
.ptl-stage.empty {
  border-style: dashed;
  border-color: var(--line-strong);
  background: transparent;
  color: var(--ink-3);
}
.ptl-stage-form {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.ptl-stage-form .input {
  width: 13em;
  max-width: 100%;
  min-height: 30px;
}
.ptl-stage-note {
  width: 100%;
  font-size: 12.5px;
  color: var(--ochre);
}
.ptl-acts {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  margin-left: auto;
  opacity: 0.72;
  transition: opacity 0.15s;
}
.ptl-item:hover .ptl-acts,
.ptl-item:focus-within .ptl-acts {
  opacity: 1;
}

@keyframes rise {
  from {
    opacity: 0;
    transform: translateY(4px);
  }
}
.fold-enter-active,
.fold-leave-active {
  transition: opacity 0.18s ease, transform 0.22s var(--ease);
}
.fold-enter-from,
.fold-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
:root.motion-reduced .ptl-item {
  animation: none;
}
:root.motion-reduced .fold-enter-from,
:root.motion-reduced .fold-leave-to {
  transform: none;
}

@media (max-width: 760px) {
  .ptl {
    padding: 18px 14px 20px;
  }
  .ptl-title h2 {
    font-size: 21px;
  }
  .ptl-order {
    margin-left: 0;
  }
  .ptl-day {
    grid-template-columns: 1fr;
    gap: 0;
  }
  .ptl-day-head {
    display: flex;
    align-items: baseline;
    gap: 8px;
    padding: 8px 0 0;
    border: 0;
  }
  .ptl-day-head::after {
    display: none;
  }
  .ptl-day-n {
    font-size: 20px;
  }
  .ptl-acts {
    opacity: 1;
    margin-left: -8px;
    width: 100%;
  }

  /* 触控目标 */
  .ptl-acts .btn,
  .ptl-stage-form .btn {
    min-height: 40px;
  }
  .ptl-order button {
    min-height: 38px;
    padding: 2px 14px;
  }
  .ptl-stage {
    min-height: 36px;
    padding: 1px 14px;
  }
  .ptl-stage-form .input {
    min-height: 40px;
    font-size: 16px;
  }
  .alias-x {
    width: 28px;
    height: 28px;
  }
  .alias-in {
    min-height: 36px;
    font-size: 16px;
  }
}
</style>
