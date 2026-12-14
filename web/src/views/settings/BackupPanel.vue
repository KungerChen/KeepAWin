<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ArchiveRestore, DatabaseBackup, Eye, EyeOff, RotateCw } from 'lucide-vue-next'
import JsonView from '../../components/JsonView.vue'
import LoadState from '../../components/LoadState.vue'
import { t } from '../../i18n'
import { call, errMsg } from '../../api'
import { app, ask, setDirty, toast } from '../../store'
import type { Backup } from '../../types'
import { charLen, fmtBytes, fmtDateTime } from '../../util'

const MIN = 12

const list = ref<Backup[]>([])
const state = ref<'loading' | 'ok' | 'error'>('loading')
const err = ref('')

async function load() {
  state.value = 'loading'
  try {
    list.value = ((await call<Backup[]>('backups')) ?? []).slice().sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''))
    state.value = 'ok'
  } catch (e) {
    state.value = 'error'
    err.value = errMsg(e)
  }
}

/* ───── 立即备份 ───── */
const recovery = ref('')
const showRec = ref(false)
const backing = ref(false)
const backupResult = ref<unknown>(null)
const backupErr = ref('')
const recShort = computed(() => charLen(recovery.value) < MIN)

/* ───── 自动备份：仅在用户主动勾选后随本次备份开启 ───── */
const autoOpt = ref(false)
const autoOn = ref<boolean | null>(null)
const autoBusy = ref(false)
async function loadAuto() {
  try {
    autoOn.value = (await call<boolean>('auto_backup')) === true
  } catch {
    autoOn.value = null
  }
}
async function autoOff() {
  autoBusy.value = true
  try {
    await call('auto_backup_off')
    toast(t('success'))
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    autoBusy.value = false
    loadAuto()
  }
}

async function backup() {
  backupErr.value = ''
  backupResult.value = null
  if (recShort.value) return void (backupErr.value = t('recoveryTooShort'))
  backing.value = true
  try {
    backupResult.value = await call('backup', { recovery: recovery.value, auto: autoOpt.value === true })
    recovery.value = ''
    autoOpt.value = false
    toast(t('backupSuccess'))
    loadAuto()
    await load()
  } catch (e) {
    backupErr.value = `${t('backupFailed')} ${errMsg(e)}`
  } finally {
    backing.value = false
  }
}

/* ───── 恢复：预览 → 确认 → 恢复 ───── */
const target = ref<Backup | null>(null)
const step = ref<1 | 2 | 3>(1)
const rRecovery = ref('')
const showRRec = ref(false)
const previewing = ref(false)
const previewResult = ref<unknown>(null)
const restoring = ref(false)
const restoreResult = ref<unknown>(null)
const restoreErr = ref('')
/** 恢复写入的新目录（服务端结果中的 path），只如实展示，不推断 */
const restoredPath = computed(() => {
  const r = restoreResult.value as Record<string, unknown> | null
  return r && typeof r.path === 'string' ? r.path : ''
})
/** 仅作为可复制的文本展示，绝不执行。PowerShell 单引号字符串内，直引号与弯引号都要写两遍才是字面量。 */
const launchCmd = computed(() => {
  const p = restoredPath.value
  if (!p || /[\u0000-\u001f]/.test(p)) return ''
  const script = app.session?.demo === true ? 'KeepAWin-Demo.cmd' : 'KeepAWin.cmd'
  return `.\\${script} --data-dir '${p.replace(/['‘’‚‛]/g, '$&$&')}'`
})

function pick(b: Backup) {
  target.value = b
  step.value = 1
  rRecovery.value = ''
  previewResult.value = null
  restoreResult.value = null
  restoreErr.value = ''
}
function cancelRestore() {
  target.value = null
  rRecovery.value = ''
}

async function preview() {
  if (!target.value) return
  restoreErr.value = ''
  if (charLen(rRecovery.value) < MIN) return void (restoreErr.value = t('recoveryTooShort'))
  previewing.value = true
  try {
    previewResult.value = await call('preview', { name: target.value.name, recovery: rRecovery.value })
    step.value = 2
  } catch (e) {
    restoreErr.value = `${t('restoreFailed')} ${errMsg(e)}`
  } finally {
    previewing.value = false
  }
}

async function restore() {
  if (!target.value) return
  const ok = await ask({ title: t('restore'), message: t('confirmRestore'), detail: `${target.value.name}\n${t('restoreNewDir')}`, confirm: t('restore'), danger: true })
  if (!ok) return
  restoring.value = true
  restoreErr.value = ''
  try {
    restoreResult.value = await call('restore', { name: target.value.name, recovery: rRecovery.value, confirmed: true })
    rRecovery.value = ''
    step.value = 3
    toast(t('restoreSuccess'))
  } catch (e) {
    restoreErr.value = `${t('restoreFailed')} ${errMsg(e)}`
  } finally {
    restoring.value = false
  }
}

const dirty = computed(() => !!recovery.value || (!!target.value && step.value < 3 && !!rRecovery.value))
watch(dirty, (v) => setDirty('backup', v))
onBeforeUnmount(() => setDirty('backup', false))

load()
loadAuto()
</script>

<template>
  <section class="sheet panel">
    <h2 class="panel-title" tabindex="-1"><DatabaseBackup :size="18" aria-hidden="true" />{{ t('backup') }}</h2>
    <p class="panel-hint">{{ t('backupHint') }}</p>

    <form class="sub bk-form" @submit.prevent="backup">
      <label class="field grow">
        <span class="label">{{ t('recoveryLabel') }}</span>
        <span class="pw">
          <input
            v-model="recovery"
            :type="showRec ? 'text' : 'password'"
            class="input"
            autocomplete="new-password"
            :minlength="MIN"
            :aria-invalid="!!recovery && recShort"
            aria-describedby="bk-rec-help"
          />
          <button type="button" class="btn-icon" :aria-label="t('showPassword')" :aria-pressed="showRec" @click="showRec = !showRec">
            <EyeOff v-if="showRec" :size="15" aria-hidden="true" /><Eye v-else :size="15" aria-hidden="true" />
          </button>
        </span>
        <span id="bk-rec-help" class="help" :class="{ 'err-text': !!recovery && recShort }">
          {{ t('recoveryTooShort') }} · {{ charLen(recovery) }}/{{ MIN }}
        </span>
      </label>
      <button type="submit" class="btn btn-primary" :disabled="backing || recShort">
        <DatabaseBackup :size="15" aria-hidden="true" />{{ backing ? t('saving') : t('backupNow') }}
      </button>
      <div class="span-all auto-line">
        <label class="check"><input v-model="autoOpt" type="checkbox" aria-describedby="bk-auto-tip" />{{ t('autoBackup') }}</label>
        <span v-if="autoOn" class="chip chip-leaf">{{ t('enabled') }}</span>
        <button v-if="autoOn" type="button" class="btn btn-sm btn-ghost" :disabled="autoBusy" @click="autoOff">{{ t('autoBackupOff') }}</button>
        <span id="bk-auto-tip" class="help auto-tip">{{ t('autoBackupTip') }}</span>
      </div>
      <p v-if="backupErr" class="notice notice-err span-all" role="alert">{{ backupErr }}</p>
      <details v-if="backupResult" class="raw span-all">
        <summary>{{ t('moreDetails') }}</summary>
        <div class="jv-box"><JsonView :value="backupResult" /></div>
      </details>
    </form>

    <div class="sub">
      <div class="sub-head">
        <h3 class="sub-title">{{ t('restore') }}</h3>
        <button type="button" class="btn-icon" :aria-label="t('refresh')" :title="t('refresh')" @click="load"><RotateCw :size="15" aria-hidden="true" /></button>
      </div>
      <p class="panel-hint">{{ t('restoreHint') }}</p>

      <LoadState v-if="state !== 'ok'" :state="state" :error="err" @retry="load" />
      <div v-else-if="!list.length" class="bk-empty">
        <p class="muted">{{ t('emptyBackups') }}</p>
        <p class="help">{{ t('importBackupHint') }}</p>
      </div>
      <ul v-else class="bk-list">
        <li v-for="b in list" :key="b.name" class="bk-item" :class="{ on: target?.name === b.name }">
          <div class="bk-row">
            <span class="bk-name">{{ b.name }}</span>
            <span class="muted">{{ fmtDateTime(b.created_at) }}</span>
            <span class="muted bk-size">{{ fmtBytes(b.size) }}</span>
            <button v-if="target?.name !== b.name" type="button" class="btn btn-sm" @click="pick(b)">
              <ArchiveRestore :size="13" aria-hidden="true" />{{ t('restore') }}
            </button>
          </div>

          <div v-if="target?.name === b.name" class="stepper">
            <ol class="steps" aria-label="restore">
              <li :class="{ on: step === 1, done: step > 1 }" :aria-current="step === 1 ? 'step' : undefined"><span>1</span>{{ t('preview') }}</li>
              <li :class="{ on: step === 2, done: step > 2 }" :aria-current="step === 2 ? 'step' : undefined"><span>2</span>{{ t('confirm') }}</li>
              <li :class="{ on: step === 3 }" :aria-current="step === 3 ? 'step' : undefined"><span>3</span>{{ t('restore') }}</li>
            </ol>

            <form v-if="step === 1" class="st-body" @submit.prevent="preview">
              <label class="field">
                <span class="label">{{ t('recoveryLabel') }}</span>
                <span class="pw">
                  <input v-model="rRecovery" :type="showRRec ? 'text' : 'password'" class="input" autocomplete="off" :minlength="MIN" />
                  <button type="button" class="btn-icon" :aria-label="t('showPassword')" :aria-pressed="showRRec" @click="showRRec = !showRRec">
                    <EyeOff v-if="showRRec" :size="15" aria-hidden="true" /><Eye v-else :size="15" aria-hidden="true" />
                  </button>
                </span>
              </label>
              <div class="btn-row">
                <button type="submit" class="btn btn-primary" :disabled="previewing || charLen(rRecovery) < MIN">{{ previewing ? t('loading') : t('preview') }}</button>
                <button type="button" class="btn" @click="cancelRestore">{{ t('cancel') }}</button>
              </div>
            </form>

            <div v-else-if="step === 2" class="st-body">
              <div class="jv-box"><JsonView :value="previewResult" /></div>
              <p class="notice notice-warn">{{ t('confirmRestore') }} {{ t('restoreNewDir') }}</p>
              <div class="btn-row">
                <button type="button" class="btn btn-danger-solid" :disabled="restoring" @click="restore">{{ restoring ? t('loading') : t('restore') }}</button>
                <button type="button" class="btn" @click="step = 1">{{ t('back') }}</button>
                <button type="button" class="btn btn-ghost" @click="cancelRestore">{{ t('cancel') }}</button>
              </div>
            </div>

            <div v-else class="st-body" aria-live="polite">
              <p class="notice notice-leaf">{{ t('restoreSuccess') }}</p>
              <p v-if="restoredPath" class="restore-path">{{ t('restorePath') }} <code>{{ restoredPath }}</code></p>
              <p v-if="launchCmd" class="restore-launch">{{ t('restoreLaunchHint') }} <code class="launch-cmd">{{ launchCmd }}</code></p>
              <details class="raw">
                <summary>{{ t('moreDetails') }}</summary>
                <div class="jv-box"><JsonView :value="restoreResult" /></div>
              </details>
              <div class="btn-row"><button type="button" class="btn" @click="cancelRestore">{{ t('close') }}</button></div>
            </div>

            <p v-if="restoreErr" class="notice notice-err" role="alert">{{ restoreErr }}</p>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.bk-form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 12px;
}
.bk-form .grow {
  flex: 1 1 260px;
}
.bk-form > .btn {
  margin-top: 25px;
}
.span-all {
  width: 100%;
}
.auto-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
}
.auto-tip {
  width: 100%;
}
.pw {
  display: flex;
  gap: 4px;
  align-items: center;
}
.bk-list {
  display: grid;
  gap: 8px;
}
.bk-item {
  border: 1px solid var(--rule);
  border-radius: var(--r);
  background: #fffdf8;
}
.bk-item.on {
  border-color: var(--line-strong);
}
.bk-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  padding: 10px 14px;
}
.bk-name {
  flex: 1;
  min-width: 160px;
  font-family: var(--font-mono);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.bk-size {
  font-family: var(--font-num);
}
.stepper {
  padding: 4px 14px 16px;
  border-top: 1px dashed var(--line);
}
.steps {
  display: flex;
  gap: 4px;
  margin: 12px 0 14px;
  counter-reset: s;
}
.steps li {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  padding-bottom: 6px;
  border-bottom: 2px solid var(--rule);
  color: var(--ink-3);
  font-size: 13px;
}
.steps li span {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 1px solid var(--line-strong);
  font: 600 11.5px var(--font-num);
}
.steps li.on {
  color: var(--ink);
  border-bottom-color: var(--seal);
}
.steps li.on span {
  background: var(--seal);
  border-color: var(--seal);
  color: #fff;
}
.steps li.done {
  color: var(--leaf);
  border-bottom-color: var(--leaf-2);
}
.steps li.done span {
  border-color: var(--leaf-2);
}
.st-body {
  display: grid;
  gap: 12px;
}
.restore-path code {
  font-family: var(--font-mono);
  font-size: 12.5px;
  overflow-wrap: anywhere;
}
.launch-cmd {
  display: block;
  margin-top: 4px;
  font-family: var(--font-mono);
  font-size: 12.5px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: all;
}
.bk-empty {
  display: grid;
  gap: 4px;
}
.raw summary {
  cursor: pointer;
  font-size: 13px;
  color: var(--ink-3);
}
.raw[open] summary {
  margin-bottom: 8px;
}
.st-body .field {
  max-width: 380px;
}
</style>
