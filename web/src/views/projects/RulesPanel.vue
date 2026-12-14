<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ArrowRight, Eye, Pencil, ScrollText, TriangleAlert, X } from 'lucide-vue-next'
import Hl from './Hl.vue'
import { t } from '../../i18n'
import { reducedMotion } from '../../motion'
import { call, errMsg } from '../../api'
import { app, ask, loadCategories, openEntryById, setDirty, toast } from '../../store'
import type { Id } from '../../types'
import { fmtDay } from '../../util'
import { RULE_KINDS, mutate, pj, projectById, sid, type Rule, type RuleKind, type RulePreview } from './model'

const emit = defineEmits<{ (e: 'to-desk'): void }>()

if (app.categoriesState === 'idle' || app.categoriesState === 'error') loadCategories()

/* ── 表单 ── */
const kind = ref<RuleKind>('category')
const match = ref('')
const value = ref('')
const projectId = ref('')
const reason = ref('')
const editing = ref<Rule | null>(null)
const formErr = ref('')
const formEl = ref<HTMLElement | null>(null)
const matchEl = ref<HTMLInputElement | null>(null)

const needsValue = computed(() => kind.value !== 'ban')
const textKind = computed(() => kind.value === 'category' || kind.value === 'example')

const parentNames = computed(() => {
  const names = app.categories.filter((c) => !c.parent_id && c.active && !c.merged_into).map((c) => c.name)
  if (kind.value === 'category' && value.value && !names.includes(value.value)) names.unshift(value.value)
  return names
})

function body() {
  const b: Record<string, unknown> = {
    kind: kind.value,
    match: match.value.trim(),
    value: needsValue.value ? value.value.trim() : '',
    reason: reason.value.trim(),
  }
  if (kind.value === 'category' && projectId.value) {
    const p = projectById(projectId.value)
    if (p) b.project_id = p.id
  }
  if (editing.value) b.rule_id = editing.value.id
  return b
}
const sig = computed(() => JSON.stringify(body()))

/* 切换类型时清掉与该类型不相容的值 */
watch(kind, (k, old) => {
  if ((old === 'category') !== (k === 'category')) value.value = ''
  if (k !== 'category') projectId.value = ''
  formErr.value = ''
})

function validate(): string {
  if (!match.value.trim()) return t('prRuleMatchRequired')
  if (needsValue.value && !value.value.trim()) return t('prRuleValueRequired')
  if (kind.value === 'alias' && value.value.trim() === match.value.trim()) return t('prRuleAliasSame')
  return ''
}

/* ── 预览 ── */
const preview = ref<RulePreview | null>(null)
const previewSig = ref('')
const pState = ref<'idle' | 'loading' | 'error'>('idle')
const pErr = ref('')
const busy = ref<string | null>(null)
const fresh = computed(() => !!preview.value && previewSig.value === sig.value)

async function doPreview() {
  formErr.value = validate()
  if (formErr.value) return
  const s = sig.value
  pState.value = 'loading'
  try {
    preview.value = await call<RulePreview>('rule_preview', body())
    previewSig.value = s
    pState.value = 'idle'
  } catch (e) {
    pState.value = 'error'
    pErr.value = errMsg(e)
  }
}

function summary(r: { kind: RuleKind; match: string; value: string; project_id?: Id | null }): string {
  const p = r.project_id != null && r.project_id !== '' ? projectById(r.project_id)?.name ?? sid(r.project_id) : ''
  const s = t(`prRuleSummary_${r.kind}`, { match: r.match, value: r.value })
  return p ? `${s} · ${t('prRuleOnlyProject', { name: p })}` : s
}

async function doConfirm() {
  const pv = preview.value
  if (!pv || !fresh.value) return
  const n = pv.conflicts?.length ?? 0
  const ok = await ask({
    title: editing.value ? t('prRuleConfirmEditTitle', { v: editing.value.version + 1 }) : t('prRuleConfirmTitle'),
    message: n ? t('prRuleConfirmMsgConflicts', { n: pv.count, c: n }) : t('prRuleConfirmMsg', { n: pv.count }),
    detail: summary({ kind: kind.value, match: match.value.trim(), value: needsValue.value ? value.value.trim() : '', project_id: projectId.value || null }),
    confirm: t('prRuleConfirmAction'),
  })
  if (!ok) return
  busy.value = 'confirm'
  const done = await mutate('rule_confirm', { token: pv.token, confirmed: true }, [])
  busy.value = null
  if (done) {
    toast(editing.value ? t('prRuleUpdated') : t('prRuleCreated'))
    reset()
  }
}

function reset() {
  editing.value = null
  match.value = ''
  value.value = ''
  projectId.value = ''
  reason.value = ''
  preview.value = null
  previewSig.value = ''
  pState.value = 'idle'
  formErr.value = ''
}

async function cancelForm() {
  if (dirty.value) {
    const ok = await ask({ message: t('unsavedChanges'), confirm: t('discardChanges'), cancel: t('keepEditing'), danger: true })
    if (!ok) return
  }
  reset()
}

async function startEdit(r: Rule) {
  if (dirty.value) {
    const ok = await ask({ message: t('unsavedChanges'), confirm: t('discardChanges'), cancel: t('keepEditing'), danger: true })
    if (!ok) return
  }
  reset()
  kind.value = r.kind
  await nextTick() // 让 kind 的 watch 先跑完，再填值
  editing.value = r
  match.value = r.match
  value.value = r.value
  projectId.value = r.project_id != null ? sid(r.project_id) : ''
  reason.value = r.reason
  await nextTick()
  formEl.value?.scrollIntoView({ block: 'start', behavior: reducedMotion.value ? 'auto' : 'smooth' })
  matchEl.value?.focus({ preventScroll: true })
}

const dirty = computed(() => {
  const r = editing.value
  if (r) return match.value !== r.match || value.value !== r.value || reason.value !== r.reason || projectId.value !== (r.project_id != null ? sid(r.project_id) : '')
  return !!(match.value.trim() || value.value.trim() || reason.value.trim())
})
watch(dirty, (v) => setDirty('projectRules', v))
onBeforeUnmount(() => setDirty('projectRules', false))

/* ── 规则列表 ── */
const groups = computed(() => {
  const rules = pj.state?.rules ?? []
  return RULE_KINDS.map((k) => ({
    kind: k,
    rules: rules.filter((r) => r.kind === k).sort((a, b) => Number(b.enabled) - Number(a.enabled)),
  })).filter((g) => g.rules.length)
})

async function toggle(r: Rule) {
  const on = !r.enabled
  const ok = await ask({
    title: on ? t('prRuleEnableTitle') : t('prRuleDisableTitle'),
    message: on ? t('prRuleEnableMsg') : t('prRuleDisableMsg'),
    detail: summary(r),
    confirm: on ? t('enable') : t('disable'),
    danger: !on,
  })
  if (!ok) return
  busy.value = `tg:${sid(r.id)}`
  if (await mutate('rule_toggle', { rule_id: r.id, version: r.version, enabled: on, confirmed: true }, [])) toast(on ? t('prRuleEnabled') : t('prRuleDisabled'))
  busy.value = null
}

const isEditing = (r: Rule) => !!editing.value && sid(editing.value.id) === sid(r.id)
</script>

<template>
  <div class="rules">
    <!-- 规则表单 -->
    <section ref="formEl" class="sheet r-form" aria-labelledby="pr-rf-h">
      <header class="r-form-head">
        <h2 id="pr-rf-h" class="sec-title">{{ editing ? t('prRuleEditTitle') : t('prRuleNewTitle') }}</h2>
        <span class="chip chip-seal">{{ t('prScopeFuture') }}</span>
      </header>
      <p class="r-scope">
        {{ t('prScopeFutureNote') }}
        <button type="button" class="link-btn" @click="emit('to-desk')">{{ t('prScopeGoSingle') }}</button>
      </p>

      <p v-if="editing" class="notice notice-leaf r-editing">
        <Pencil :size="14" aria-hidden="true" />
        <span class="grow">{{ t('prRuleEditingNote', { v: editing.version, next: editing.version + 1 }) }}</span>
      </p>

      <form class="r-fields" @submit.prevent="fresh ? doConfirm() : doPreview()">
        <fieldset class="r-kinds" :disabled="!!editing">
          <legend class="label">{{ t('prRuleKind') }}</legend>
          <label v-for="k in RULE_KINDS" :key="k" class="r-kind" :class="{ on: kind === k }">
            <input v-model="kind" type="radio" name="pr-kind" :value="k" />
            <span class="r-kind-name">{{ t(`prKind_${k}`) }}</span>
            <span class="r-kind-hint">{{ t(`prKindHint_${k}`) }}</span>
          </label>
        </fieldset>

        <div class="r-pair">
          <label class="field">
            <span class="label">{{ t(`prMatch_${kind}`) }}</span>
            <input ref="matchEl" v-model="match" class="input" maxlength="80" :placeholder="t(`prMatchPh_${kind}`)" @input="formErr = ''" />
          </label>
          <ArrowRight v-if="needsValue && kind !== 'example'" :size="16" class="r-arrow" aria-hidden="true" />
          <label v-if="kind === 'category'" class="field">
            <span class="label">{{ t('prValue_category') }}</span>
            <select v-model="value" class="select" @change="formErr = ''">
              <option value="" disabled>{{ t('prValuePh_category') }}</option>
              <option v-for="n in parentNames" :key="n" :value="n">{{ n }}</option>
            </select>
          </label>
          <label v-else-if="kind === 'alias'" class="field">
            <span class="label">{{ t('prValue_alias') }}</span>
            <input v-model="value" class="input" maxlength="40" :placeholder="t('prValuePh_alias')" @input="formErr = ''" />
          </label>
        </div>

        <label v-if="kind === 'example'" class="field">
          <span class="label">{{ t('prValue_example') }}</span>
          <textarea v-model="value" class="textarea" rows="3" maxlength="400" :placeholder="t('prValuePh_example')" @input="formErr = ''" />
        </label>

        <label v-if="kind === 'category'" class="field r-proj">
          <span class="label">{{ t('prRuleProjectCond') }}</span>
          <select v-model="projectId" class="select">
            <option value="">{{ t('prAnyProject') }}</option>
            <option v-for="p in pj.state?.projects ?? []" :key="sid(p.id)" :value="sid(p.id)">{{ p.name }}</option>
          </select>
        </label>

        <label class="field">
          <span class="label">{{ t('reason') }}</span>
          <textarea v-model="reason" class="textarea" rows="2" maxlength="200" :placeholder="t('prReasonPh')" />
        </label>

        <p v-if="formErr" class="err-text r-err" role="alert">{{ formErr }}</p>

        <div class="btn-row">
          <button type="button" class="btn" :class="{ 'btn-primary': !fresh }" :disabled="pState === 'loading'" @click="doPreview">
            <Eye :size="15" aria-hidden="true" />{{ preview ? t('prPreviewAgain') : t('prPreviewAction') }}
          </button>
          <button v-if="preview" type="submit" class="btn btn-leaf" :disabled="!fresh || busy === 'confirm'">
            {{ t('prRuleConfirmAction') }}
          </button>
          <span class="spacer" />
          <button v-if="editing || dirty" type="button" class="btn btn-ghost" @click="cancelForm">
            <X :size="15" aria-hidden="true" />{{ editing ? t('prRuleCancelEdit') : t('prRuleClear') }}
          </button>
        </div>
      </form>

      <!-- 预览 -->
      <div class="r-preview" aria-live="polite">
        <p v-if="pState === 'loading'" class="loading-line">{{ t('loading') }}</p>
        <p v-else-if="pState === 'error'" class="notice notice-err">
          <TriangleAlert :size="15" aria-hidden="true" /><span class="grow">{{ pErr }}</span>
        </p>
        <Transition name="fade">
          <div v-if="preview && pState === 'idle'" class="pv" :class="{ outdated: !fresh }">
            <p v-if="!fresh" class="notice notice-warn pv-outdated">
              <TriangleAlert :size="15" aria-hidden="true" /><span class="grow">{{ t('prPreviewOutdated') }}</span>
            </p>
            <p class="pv-count">{{ t('prPreviewCount', { n: preview.count }) }}</p>
            <p class="pv-note">{{ t('prPreviewNote') }}</p>
            <ul v-if="preview.matches?.length" class="pv-list">
              <li v-for="m in preview.matches" :key="m.id">
                <button type="button" class="pv-row" @click="openEntryById(m.id, m.day)">
                  <span class="pv-day">{{ fmtDay(m.day, true) }}</span>
                  <span class="pv-text"><Hl :text="m.text" :q="textKind ? match : ''" :n="110" /></span>
                </button>
              </li>
            </ul>

            <div v-if="preview.conflicts?.length" class="pv-conf">
              <p class="pv-conf-h"><TriangleAlert :size="14" aria-hidden="true" />{{ t('prConflicts', { n: preview.conflicts.length }) }}</p>
              <ul>
                <li v-for="c in preview.conflicts" :key="`${sid(c.id)}-${c.version}`" class="pv-conf-row">
                  <span>{{ summary(c) }}</span>
                  <span class="chip">v{{ c.version }}</span>
                  <span v-if="!c.enabled" class="chip">{{ t('disabled') }}</span>
                </li>
              </ul>
              <p class="pv-conf-note">{{ t('prConflictsNote') }}</p>
            </div>
            <!-- 条件改动后旧结果不再代表当前条件，不宣称“无冲突” -->
            <p v-else-if="fresh" class="pv-noconf">{{ t('prNoConflicts') }}</p>
          </div>
        </Transition>
      </div>
    </section>

    <!-- 已有规则 -->
    <section class="r-list" aria-labelledby="pr-rl-h">
      <h2 id="pr-rl-h" class="sec-title">
        {{ t('prRulesTitle') }} <span class="count">{{ pj.state?.rules.length ?? 0 }}</span>
      </h2>
      <div v-if="!groups.length" class="r-empty">
        <ScrollText :size="22" aria-hidden="true" />
        <p class="hand">{{ t('prRulesEmpty') }}</p>
      </div>
      <section v-for="g in groups" :key="g.kind" class="r-group">
        <h3 class="r-group-h">{{ t(`prKind_${g.kind}`) }} <span class="count">{{ g.rules.length }}</span></h3>
        <TransitionGroup tag="ul" name="fade" class="r-items">
          <li v-for="r in g.rules" :key="sid(r.id)" class="r-item" :class="{ off: !r.enabled, cur: isEditing(r) }">
            <label class="switch r-switch">
              <input
                type="checkbox"
                :checked="r.enabled"
                :disabled="busy === `tg:${sid(r.id)}`"
                :aria-label="r.enabled ? t('disable') : t('enable')"
                @click.prevent="toggle(r)"
              />
            </label>
            <div class="r-body">
              <p class="r-line">
                <span class="r-match">{{ r.match }}</span>
                <template v-if="r.kind !== 'ban'">
                  <ArrowRight :size="13" aria-hidden="true" class="r-line-arrow" />
                  <span class="r-value">{{ r.value }}</span>
                </template>
              </p>
              <p class="r-meta">
                <span class="chip">v{{ r.version }}</span>
                <span v-if="r.project_id != null && r.project_id !== ''" class="chip chip-leaf">
                  {{ t('prRuleOnlyProject', { name: projectById(r.project_id)?.name ?? sid(r.project_id) }) }}
                </span>
                <span v-if="!r.enabled" class="chip">{{ t('disabled') }}</span>
                <span v-if="r.reason" class="r-reason">{{ r.reason }}</span>
              </p>
            </div>
            <button type="button" class="btn btn-ghost btn-sm r-edit" :aria-pressed="isEditing(r)" @click="startEdit(r)">
              <Pencil :size="13" aria-hidden="true" />{{ t('prRuleEdit') }}
            </button>
          </li>
        </TransitionGroup>
      </section>
    </section>
  </div>
</template>

<style scoped>
.rules {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr);
  gap: 28px;
  align-items: start;
}
.r-form {
  padding: 22px 26px 24px;
  scroll-margin-top: 16px;
}
.r-form-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.r-scope {
  margin: 8px 0 16px;
  font-size: 13.5px;
  color: var(--ink-2);
}
.r-scope .link-btn {
  margin-left: 4px;
  font-size: 13.5px;
}
.r-editing {
  margin-bottom: 16px;
  align-items: center;
}
.r-fields {
  display: grid;
  gap: 14px;
}
.r-kinds {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.r-kinds legend {
  margin-bottom: 6px;
  padding: 0;
  font-size: 13px;
  color: var(--ink-2);
}
.r-kinds:disabled .r-kind:not(.on) {
  opacity: 0.45;
}
.r-kind {
  position: relative;
  display: grid;
  gap: 2px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r);
  background: #fffdf8;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s, box-shadow 0.15s;
}
.r-kind:hover {
  border-color: var(--line-strong);
}
.r-kind.on {
  border-color: var(--leaf-2);
  background: #f3f6ee;
  box-shadow: inset 3px 0 0 var(--leaf-2);
}
.r-kind input {
  position: absolute;
  opacity: 0;
  pointer-events: none;
}
.r-kind:has(input:focus-visible) {
  outline: 2px solid var(--leaf);
  outline-offset: 2px;
}
.r-kind-name {
  font-weight: 600;
  font-size: 14px;
}
.r-kind.on .r-kind-name {
  color: var(--leaf);
}
.r-kind-hint {
  font-size: 12.5px;
  color: var(--ink-3);
  line-height: 1.5;
}
.r-pair {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: end;
  gap: 10px;
}
.r-pair > .field:only-child {
  grid-column: 1 / -1;
}
.r-arrow {
  margin-bottom: 10px;
  color: var(--ink-3);
}
.r-proj {
  max-width: 320px;
}
.r-err {
  font-size: 13.5px;
}

/* 预览 */
.r-preview:not(:empty) {
  margin-top: 18px;
}
.pv {
  padding-top: 16px;
  border-top: 1px dashed var(--line);
  transition: opacity 0.2s;
}
.pv.outdated .pv-list,
.pv.outdated .pv-count,
.pv.outdated .pv-conf {
  opacity: 0.55;
}
.pv-outdated {
  margin-bottom: 12px;
}
.pv-count {
  font-size: 15px;
  font-weight: 600;
  color: var(--leaf);
  overflow-wrap: anywhere;
}
.pv-note {
  margin: 4px 0 10px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.pv-list {
  display: grid;
  border-top: 1px solid var(--rule);
  max-height: 320px;
  overflow: auto;
}
.pv-list li {
  border-bottom: 1px solid var(--rule);
}
.pv-row {
  display: grid;
  gap: 2px;
  width: 100%;
  padding: 8px 6px;
  border: 0;
  background: transparent;
  text-align: left;
  border-radius: 4px;
}
.pv-row:hover {
  background: var(--paper-2);
}
.pv-row:focus-visible {
  outline-offset: -2px;
}
.pv-day {
  font-size: 12px;
  color: var(--ink-3);
}
.pv-text {
  font-family: var(--font-serif);
  font-size: 14.5px;
  color: var(--ink-2);
  overflow-wrap: anywhere;
}
.pv-conf {
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid #e4d2a4;
  border-radius: var(--r);
  background: #faf3df;
  color: #5e4610;
}
.pv-conf-h {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  font-weight: 600;
  font-size: 14px;
}
.pv-conf ul {
  display: grid;
  gap: 4px;
}
.pv-conf-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  overflow-wrap: anywhere;
}
.pv-conf-note {
  margin-top: 8px;
  font-size: 12.5px;
}
.pv-noconf {
  margin-top: 12px;
  font-size: 12.5px;
  color: var(--leaf);
}

/* 列表 */
.r-list {
  min-width: 0;
}
.r-list > .sec-title {
  margin: 4px 0 14px;
}
.r-empty {
  display: grid;
  justify-items: start;
  gap: 8px;
  padding: 10px 0;
  color: var(--ink-3);
}
.r-empty p {
  font-size: 16px;
  color: var(--ink-2);
}
.r-group + .r-group {
  margin-top: 20px;
}
.r-group-h {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 13px;
  letter-spacing: 0.1em;
  color: var(--ink-2);
}
.r-group-h .count {
  font: 500 12.5px var(--font-num);
  color: var(--ink-3);
}
.r-items {
  display: grid;
  gap: 8px;
}
.r-item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: start;
  gap: 12px;
  padding: 12px 10px 12px 14px;
  border: 1px solid rgba(120, 100, 60, 0.13);
  border-radius: 4px;
  background: var(--paper);
  transition: box-shadow 0.18s, border-color 0.18s, opacity 0.18s;
}
.r-item:hover {
  box-shadow: 0 10px 24px -18px rgba(70, 50, 20, 0.45);
}
.r-item.off {
  background: transparent;
}
.r-item.off .r-body {
  opacity: 0.6;
}
.r-item.cur {
  border-color: var(--leaf-2);
  box-shadow: inset 3px 0 0 var(--leaf-2);
}
.r-switch {
  padding-top: 3px;
}
.r-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  font-family: var(--font-serif);
  font-size: 15px;
  overflow-wrap: anywhere;
}
.r-match {
  padding: 0 6px;
  border-radius: 3px;
  background: var(--paper-3);
}
.r-line-arrow {
  color: var(--ink-3);
}
.r-value {
  font-weight: 600;
  min-width: 0;
}
.r-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  margin-top: 6px;
}
.r-reason {
  font-size: 12.5px;
  color: var(--ink-3);
  overflow-wrap: anywhere;
}

.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.2s ease;
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}

@media (max-width: 980px) {
  .rules {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .r-form {
    padding: 18px 14px 20px;
  }
  .r-kinds {
    grid-template-columns: 1fr;
  }
  .r-pair {
    grid-template-columns: 1fr;
  }
  .r-arrow {
    display: none;
  }
  .r-proj {
    max-width: none;
  }
  .r-item {
    grid-template-columns: auto minmax(0, 1fr);
  }
  .r-edit {
    grid-column: 2;
    justify-self: start;
    margin-left: -8px;
    min-height: 40px;
  }
  .r-fields .btn {
    min-height: 42px;
  }
  .pv-row {
    padding: 11px 6px;
  }
}
</style>
