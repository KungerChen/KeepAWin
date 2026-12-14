<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Activity, Cpu, HardDrive, Plus, RotateCcw, ScanSearch, Trash2 } from 'lucide-vue-next'
import JsonView from '../../components/JsonView.vue'
import LoadState from '../../components/LoadState.vue'
import { t, tOr } from '../../i18n'
import { call, errMsg } from '../../api'
import { ask, setDirty, toast } from '../../store'
import type { ModelConfig, ModelsState, Profile } from '../../types'

const ROUTE_KEYS = ['daily', 'review', 'report'] as const
const THINKING: ModelConfig['thinking'][] = ['off', 'low', 'high', 'xhigh']
const CONTEXTS: ModelConfig['context'][] = [4096, 8192, 16384, 32768]
const NUM_FIELDS = [
  { k: 'gpu_layers', min: 0 },
  { k: 'cpu_moe', min: 0 },
  { k: 'threads', min: 1 },
  { k: 'batch', min: 1 },
  { k: 'idle_seconds', min: 0 },
] as const

const data = ref<ModelsState | null>(null)
const state = ref<'loading' | 'ok' | 'error'>('loading')
const err = ref('')

async function load() {
  state.value = 'loading'
  try {
    data.value = await call<ModelsState>('models')
    resetRoutes()
    state.value = 'ok'
  } catch (e) {
    state.value = 'error'
    err.value = errMsg(e)
  }
}

/* ───── 分工 ───── */
const routes = reactive({ daily: '', review: '', report: '' })
const enabled = ref(false)
const savingRoutes = ref(false)
function resetRoutes() {
  const d = data.value
  if (!d) return
  routes.daily = d.routes?.daily ?? ''
  routes.review = d.routes?.review ?? ''
  routes.report = d.routes?.report ?? ''
  enabled.value = !!d.enabled
}
const routesDirty = computed(() => {
  const d = data.value
  if (!d) return false
  return ROUTE_KEYS.some((k) => routes[k] !== (d.routes?.[k] ?? '')) || enabled.value !== !!d.enabled
})
async function saveRoutes() {
  savingRoutes.value = true
  try {
    await call('model_route', { routes: { ...routes }, enabled: enabled.value })
    toast(t('settingsSaved'))
    await load()
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    savingRoutes.value = false
  }
}
async function rollback() {
  const ok = await ask({ title: t('rollback'), message: t('confirmRollback'), confirm: t('rollback') })
  if (!ok) return
  try {
    await call('model_rollback')
    toast(t('success'))
    await load()
  } catch (e) {
    toast(errMsg(e), 'error')
  }
}

/* ───── 添加 ───── */
const showAdd = ref(false)
const name = ref('')
const addErr = ref('')
const adding = ref(false)
const defaults = (): ModelConfig => ({
  model: 'qwen4',
  thinking: 'off',
  context: 8192,
  gpu_layers: 99,
  cpu_moe: 10,
  threads: 4,
  batch: 512,
  idle_seconds: 300,
  prompt: 'v2',
})
const cfg = reactive<ModelConfig>(defaults())
const is9b = computed(() => cfg.model === '9b')
watch(is9b, (v) => {
  if (v) {
    cfg.thinking = 'off'
    cfg.cpu_moe = 0
  }
})
/** 用户手动切回 qwen4 时恢复建议值；不放进 watch，以免覆盖预填的推荐配置 */
function onModelPick() {
  if (cfg.model === 'qwen4' && cfg.cpu_moe === 0) cfg.cpu_moe = 10
}
const addDirty = computed(() => showAdd.value && (!!name.value.trim() || JSON.stringify(cfg) !== JSON.stringify(defaults())))
watch([routesDirty, addDirty], ([a, b]) => setDirty('models', a || b))
onBeforeUnmount(() => setDirty('models', false))

function validCfg(): string {
  if (!name.value.trim()) return t('modelNameRequired')
  for (const f of NUM_FIELDS) {
    const v = cfg[f.k]
    if (!Number.isInteger(v) || v < f.min) return `${t(`cfg_${f.k}`)}: ≥ ${f.min}`
  }
  if (is9b.value && (cfg.thinking !== 'off' || cfg.cpu_moe !== 0)) return t('model9bLimit')
  return ''
}
async function add() {
  addErr.value = validCfg()
  if (addErr.value) return
  adding.value = true
  try {
    await call('model_add', { name: name.value.trim(), config: { ...cfg } })
    name.value = ''
    Object.assign(cfg, defaults())
    showAdd.value = false
    toast(t('success'))
    await load()
  } catch (e) {
    addErr.value = errMsg(e)
  } finally {
    adding.value = false
  }
}

/* ───── 每个模型 ───── */
interface Recommended {
  config: Partial<ModelConfig>
  profile_id: string | number
  requires_confirmation?: boolean
  quality: unknown
  changes: unknown
}
const outputs = reactive<Record<string, { kind: string; state: 'loading' | 'ok' | 'error'; value: unknown; err: string; rec: Recommended | null }>>({})
function pickRec(v: unknown): Recommended | null {
  const r = (v as { comparison?: { recommended?: Recommended | null } } | null)?.comparison?.recommended
  return r && typeof r === 'object' && r.config && typeof r.config === 'object' ? r : null
}
const cfgLabel = (k: string) => tOr(`cfg_${k}`, k)
const txt = (x: unknown) => (x == null || x === '' ? '—' : typeof x === 'object' ? JSON.stringify(x) : String(x))
/** quality / changes 形状不固定：统一摊平成「标签 · 值 · 原因」行 */
function rows(v: unknown): { label: string; value: string; reason: string }[] {
  if (v == null || v === '') return []
  const one = (label: string, x: unknown) => {
    if (x && typeof x === 'object' && !Array.isArray(x)) {
      const o = x as Record<string, unknown>
      const f = o.field ?? o.key ?? o.name
      const value = 'from' in o || 'to' in o ? `${txt(o.from)} → ${txt(o.to)}` : 'value' in o ? txt(o.value) : 'reason' in o ? '' : txt(o)
      return { label: f != null ? cfgLabel(String(f)) : label, value, reason: o.reason != null ? txt(o.reason) : '' }
    }
    return { label, value: txt(x), reason: '' }
  }
  if (Array.isArray(v)) return v.map((x) => one('', x))
  if (typeof v === 'object') return Object.entries(v as Record<string, unknown>).map(([k, x]) => one(cfgLabel(k), x))
  return [one('', v)]
}
const profileName = (id: unknown) => data.value?.profiles.find((x) => String(x.id) === String(id))?.name ?? String(id ?? '—')
/** 只预填注册表单；注册、切换仍需用户自己点 */
function applyCandidate(rec: Recommended) {
  const next = defaults()
  for (const k of Object.keys(next) as (keyof ModelConfig)[]) if (rec.config[k] != null) (next as unknown as Record<string, unknown>)[k] = rec.config[k]
  Object.assign(cfg, next)
  addErr.value = ''
  showAdd.value = true
}
async function probe(p: Profile, kind: 'capabilities' | 'wizard') {
  outputs[p.id] = { kind, state: 'loading', value: null, err: '', rec: null }
  try {
    outputs[p.id].value = await call(kind, { profile_id: p.id })
    if (kind === 'wizard') outputs[p.id].rec = pickRec(outputs[p.id].value)
    outputs[p.id].state = 'ok'
  } catch (e) {
    outputs[p.id].state = 'error'
    outputs[p.id].err = errMsg(e)
  }
}
async function remove(p: Profile) {
  const ok = await ask({ title: `${t('removeModel')} · ${p.name}`, message: t('confirmRemoveModel'), confirm: t('removeModel'), danger: true })
  if (!ok) return
  try {
    await call('model_remove', { profile_id: p.id })
    delete outputs[p.id]
    toast(t('success'))
    await load()
  } catch (e) {
    toast(errMsg(e), 'error')
  }
}
const usedBy = (id: string) => ROUTE_KEYS.filter((k) => data.value?.routes?.[k] === id)

/* ───── 硬件 ───── */
const hw = ref<{ state: 'idle' | 'loading' | 'ok' | 'error'; value: unknown; err: string }>({ state: 'idle', value: null, err: '' })
async function hardware() {
  hw.value = { state: 'loading', value: null, err: '' }
  try {
    hw.value = { state: 'ok', value: await call('hardware'), err: '' }
  } catch (e) {
    hw.value = { state: 'error', value: null, err: errMsg(e) }
  }
}

load()
</script>

<template>
  <section class="sheet panel">
    <h2 class="panel-title" tabindex="-1"><Cpu :size="18" aria-hidden="true" />{{ t('models') }}</h2>
    <p class="panel-hint">{{ t('modelHint') }}</p>

    <LoadState v-if="state !== 'ok'" :state="state" :error="err" @retry="load" />
    <template v-else-if="data">
      <!-- 分工 -->
      <form class="sub routes" @submit.prevent="saveRoutes">
        <div class="sub-head">
          <h3 class="sub-title">{{ t('modelTasks') }}</h3>
          <label class="switch">
            <input v-model="enabled" type="checkbox" />{{ enabled ? t('enabled') : t('disabled') }}
          </label>
        </div>
        <div class="routes-grid">
          <label v-for="k in ROUTE_KEYS" :key="k" class="field">
            <span class="label">{{ t(`route_${k}`) }}</span>
            <select v-model="routes[k]" class="select" :disabled="!data.profiles.length">
              <option value="">—</option>
              <option v-for="p in data.profiles" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
          </label>
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary" :disabled="!routesDirty || savingRoutes">{{ t('saveSettings') }}</button>
          <button v-if="routesDirty" type="button" class="btn btn-ghost" @click="resetRoutes">{{ t('cancel') }}</button>
          <button v-if="data.previous" type="button" class="btn btn-ghost" @click="rollback"><RotateCcw :size="14" aria-hidden="true" />{{ t('rollback') }}</button>
        </div>
      </form>

      <!-- 列表 -->
      <div class="sub">
        <div class="sub-head">
          <h3 class="sub-title">{{ t('modelSwitch') }}</h3>
          <button type="button" class="btn btn-sm" :aria-expanded="showAdd" @click="showAdd = !showAdd">
            <Plus :size="14" aria-hidden="true" />{{ t('registerModel') }}
          </button>
        </div>

        <form v-if="showAdd" class="add-form" @submit.prevent="add">
          <label class="field span-2">
            <span class="label">{{ t('modelName') }}</span>
            <input v-model="name" class="input" maxlength="60" required />
          </label>
          <label class="field">
            <span class="label">{{ t('cfg_model') }}</span>
            <select v-model="cfg.model" class="select" @change="onModelPick">
              <option value="9b">9b</option>
              <option value="qwen4">qwen4</option>
            </select>
          </label>
          <label class="field">
            <span class="label">{{ t('cfg_thinking') }}</span>
            <select v-model="cfg.thinking" class="select">
              <option v-for="th in THINKING" :key="th" :value="th" :disabled="is9b && th !== 'off'">{{ th }}</option>
            </select>
          </label>
          <label class="field">
            <span class="label">{{ t('cfg_context') }}</span>
            <select v-model.number="cfg.context" class="select">
              <option v-for="c in CONTEXTS" :key="c" :value="c">{{ c }}</option>
            </select>
          </label>
          <label class="field">
            <span class="label">{{ t('cfg_prompt') }}</span>
            <select v-model="cfg.prompt" class="select">
              <option value="v1">v1</option>
              <option value="v2">v2</option>
            </select>
          </label>
          <label v-for="f in NUM_FIELDS" :key="f.k" class="field">
            <span class="label">{{ t(`cfg_${f.k}`) }}</span>
            <input
              v-model.number="cfg[f.k]"
              type="number"
              class="input"
              :min="f.min"
              step="1"
              :disabled="f.k === 'cpu_moe' && is9b"
              inputmode="numeric"
            />
          </label>
          <p v-if="is9b" class="span-all help muted">{{ t('model9bLimit') }}</p>
          <p v-if="addErr" class="span-all err-text" role="alert">{{ addErr }}</p>
          <div class="span-all btn-row">
            <button type="submit" class="btn btn-primary" :disabled="adding">{{ t('registerModel') }}</button>
            <button type="button" class="btn" @click="showAdd = false">{{ t('cancel') }}</button>
          </div>
        </form>

        <p v-if="!data.profiles.length" class="muted hand empty-models">{{ t('emptyModels') }}</p>
        <ul v-else class="profiles">
          <li v-for="p in data.profiles" :key="p.id" class="profile">
            <div class="p-head">
              <strong class="p-name">{{ p.name }}</strong>
              <span v-for="k in usedBy(p.id)" :key="k" class="chip chip-leaf">{{ t(`route_${k}`) }}</span>
            </div>
            <dl class="p-cfg">
              <div v-for="(v, k) in p.config" :key="k">
                <dt>{{ t(`cfg_${k}`) }}</dt>
                <dd>{{ v }}</dd>
              </div>
            </dl>
            <div class="btn-row">
              <button type="button" class="btn btn-sm" @click="probe(p, 'capabilities')"><ScanSearch :size="13" aria-hidden="true" />{{ t('capabilities') }}</button>
              <button type="button" class="btn btn-sm" @click="probe(p, 'wizard')"><Activity :size="13" aria-hidden="true" />{{ t('modelCheck') }}</button>
              <button v-if="p.id !== '9b' && p.id !== 'qwen4' && usedBy(p.id).length === 0" type="button" class="btn btn-sm btn-danger" @click="remove(p)"><Trash2 :size="13" aria-hidden="true" />{{ t('removeModel') }}</button>
            </div>
            <div v-if="outputs[p.id]" class="p-out" aria-live="polite">
              <p class="p-out-title">{{ outputs[p.id].kind === 'wizard' ? t('modelCheck') : t('capabilities') }}</p>
              <LoadState v-if="outputs[p.id].state !== 'ok'" :state="outputs[p.id].state" :error="outputs[p.id].err" @retry="probe(p, outputs[p.id].kind as 'capabilities' | 'wizard')" />
              <div v-else-if="outputs[p.id].kind !== 'wizard'" class="jv-box"><JsonView :value="outputs[p.id].value" /></div>
              <template v-else>
                <div v-if="outputs[p.id].rec" class="rec">
                  <div class="rec-head">
                    <strong>{{ t('recommendProfile') }}</strong>
                    <span v-if="outputs[p.id].rec!.requires_confirmation" class="chip chip-ochre">{{ t('trialOnly') }}</span>
                    <span v-else class="chip chip-leaf">{{ t('verifiedConfig') }}</span>
                    <span class="muted">{{ t('sourceProfile') }} · {{ profileName(outputs[p.id].rec!.profile_id) }}</span>
                  </div>
                  <dl class="p-cfg rec-cfg">
                    <div v-for="(v, k) in outputs[p.id].rec!.config" :key="k" :class="{ changed: String(v) !== String(p.config[k]) }">
                      <dt>{{ cfgLabel(String(k)) }}</dt>
                      <dd>{{ v }}</dd>
                    </div>
                  </dl>
                  <ul v-if="rows(outputs[p.id].rec!.changes).length" class="rec-list">
                    <li v-for="(r, i) in rows(outputs[p.id].rec!.changes)" :key="i">
                      <span v-if="r.label" class="rec-label">{{ r.label }}</span>
                      <span v-if="r.value">{{ r.value }}</span>
                      <span v-if="r.reason" class="muted">{{ t('reason') }}：{{ r.reason }}</span>
                    </li>
                  </ul>
                  <ul v-if="rows(outputs[p.id].rec!.quality).length" class="rec-list">
                    <li v-for="(r, i) in rows(outputs[p.id].rec!.quality)" :key="i">
                      <span v-if="r.label" class="rec-label">{{ r.label }}</span>
                      <span v-if="r.value">{{ r.value }}</span>
                      <span v-if="r.reason" class="muted">{{ t('reason') }}：{{ r.reason }}</span>
                    </li>
                  </ul>
                  <div class="btn-row">
                    <button type="button" class="btn btn-sm" @click="applyCandidate(outputs[p.id].rec!)"><Plus :size="13" aria-hidden="true" />{{ t('applyCandidate') }}</button>
                  </div>
                </div>
                <details class="rec-raw">
                  <summary>{{ t('modelChecks') }}</summary>
                  <div class="jv-box"><JsonView :value="outputs[p.id].value" /></div>
                </details>
              </template>
            </div>
          </li>
        </ul>
      </div>

      <!-- 硬件 -->
      <div class="sub">
        <div class="sub-head">
          <h3 class="sub-title">{{ t('hardware') }}</h3>
          <button type="button" class="btn btn-sm" :disabled="hw.state === 'loading'" @click="hardware">
            <HardDrive :size="14" aria-hidden="true" />{{ t('hardwareCheck') }}
          </button>
        </div>
        <div aria-live="polite">
          <LoadState v-if="hw.state === 'loading' || hw.state === 'error'" :state="hw.state" :error="hw.err" @retry="hardware" />
          <div v-else-if="hw.state === 'ok'" class="jv-box"><JsonView :value="hw.value" /></div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.routes-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}
.add-form {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 18px;
  padding: 16px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r);
  background: #fffdf8;
}
.span-2 {
  grid-column: span 2;
}
.span-all {
  grid-column: 1 / -1;
}
.empty-models {
  padding: 10px 0;
  font-size: 16px;
}
.profiles {
  display: grid;
  gap: 12px;
}
.profile {
  padding: 14px 16px;
  border: 1px solid var(--rule);
  border-radius: var(--r);
  background: #fffdf8;
}
.p-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.p-name {
  font-family: var(--font-serif);
  font-size: 16px;
  margin-right: 4px;
}
.p-cfg {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  margin: 0 0 12px;
  font-size: 13px;
}
.p-cfg div {
  display: flex;
  gap: 6px;
}
.p-cfg dt {
  color: var(--ink-3);
}
.p-cfg dd {
  margin: 0;
  font-family: var(--font-mono);
  font-size: 12.5px;
  padding-top: 1px;
}
.p-out {
  margin-top: 12px;
}
.rec {
  display: grid;
  gap: 10px;
  margin-bottom: 10px;
  padding: 12px 14px;
  border-left: 3px solid var(--leaf-2);
  background: var(--paper-2);
  border-radius: var(--r);
}
.rec-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
}
.rec-cfg {
  margin: 0;
}
.rec-cfg .changed dd {
  color: var(--leaf);
  font-weight: 600;
}
.rec-list {
  display: grid;
  gap: 4px;
  padding-left: 1.2em;
  list-style: disc;
  font-size: 13px;
}
.rec-list li > span + span {
  margin-left: 8px;
}
.rec-label {
  color: var(--ink-3);
}
.rec-raw summary {
  cursor: pointer;
  width: max-content;
  font-size: 13px;
  color: var(--ink-3);
}
.rec-raw[open] summary {
  margin-bottom: 8px;
}
.p-out-title {
  font-size: 12.5px;
  color: var(--ink-3);
  margin-bottom: 6px;
}
@media (max-width: 760px) {
  .routes-grid {
    grid-template-columns: 1fr;
  }
  .add-form {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
