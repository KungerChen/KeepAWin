<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { BellRing, CircleCheck, Eye, EyeOff, RotateCw, Send } from 'lucide-vue-next'
import LoadState from '../../components/LoadState.vue'
import { t, tOr } from '../../i18n'
import { call, errMsg } from '../../api'
import { ask, setDirty, toast } from '../../store'
import type { Receipt, Settings } from '../../types'
import { isEmail } from '../../util'

type Editable = Omit<Settings, 'configured' | 'verified'>
const KEYS: (keyof Editable)[] = ['daily', 'time', 'desktop', 'email', 'recipient', 'host', 'port', 'username']

const loaded = ref<Settings | null>(null)
const state = ref<'loading' | 'ok' | 'error'>('loading')
const err = ref('')
const form = reactive<Editable>({ daily: false, time: '21:30', desktop: false, email: false, recipient: '', host: '', port: 465, username: '' })
const password = ref('')
const showPw = ref(false)
const saving = ref(false)
const formErr = ref('')
const testing = ref(false)

const receipts = ref<Receipt[]>([])
const rState = ref<'loading' | 'ok' | 'error'>('loading')
const rErr = ref('')

async function load() {
  state.value = 'loading'
  try {
    const s = await call<Settings>('settings')
    loaded.value = s
    for (const k of KEYS) (form as Record<string, unknown>)[k] = s?.[k] ?? (form as Record<string, unknown>)[k]
    password.value = ''
    state.value = 'ok'
  } catch (e) {
    state.value = 'error'
    err.value = errMsg(e)
  }
}
async function loadReceipts() {
  rState.value = 'loading'
  try {
    receipts.value = (await call<Receipt[]>('receipts')) ?? []
    rState.value = 'ok'
  } catch (e) {
    rState.value = 'error'
    rErr.value = errMsg(e)
  }
}

const dirty = computed(() => {
  const s = loaded.value
  if (!s) return false
  return !!password.value || KEYS.some((k) => form[k] !== s[k])
})
watch(dirty, (v) => setDirty('reminders', v))
onBeforeUnmount(() => setDirty('reminders', false))

const emailInvalid = computed(() => !!form.recipient.trim() && !isEmail(form.recipient))

async function save() {
  formErr.value = ''
  if ((form.email || form.recipient.trim()) && !isEmail(form.recipient)) return void (formErr.value = t('invalidEmail'))
  const port = Number(form.port)
  if (form.email && (!Number.isInteger(port) || port < 1 || port > 65535)) return void (formErr.value = `${t('smtpPort')}: 1–65535`)
  saving.value = true
  try {
    const body: Record<string, unknown> = { ...form, port }
    if (password.value) body.password = password.value
    await call('settings_save', body)
    toast(t('settingsSaved'))
    await load()
  } catch (e) {
    formErr.value = errMsg(e)
  } finally {
    saving.value = false
  }
}

async function testEmail() {
  const s = loaded.value
  if (!s) return
  const ok = await ask({ title: t('testEmail'), message: t('confirmTestEmail'), detail: s.recipient, confirm: t('testEmail') })
  if (!ok) return
  testing.value = true
  try {
    await call('test_email')
    toast(t('testEmailSent'))
    await load()
  } catch (e) {
    toast(`${t('testEmailFailed')} ${errMsg(e)}`, 'error')
  } finally {
    testing.value = false
    loadReceipts()
  }
}

/* ───── 回执未知 / 暂停：重试、标为已核实、取消 ───── */
const DECIDABLE = new Set(['unknown', 'paused'])
const rBusy = ref<string | null>(null)
async function decide(r: Receipt, action: 'retry' | 'confirm' | 'cancel') {
  if (action === 'retry') {
    const ok = await ask({ message: t('notifyRetry'), detail: `${tOr(`channel_${r.channel}`, r.channel)} · ${r.target}`, confirm: t('notifyRetry') })
    if (!ok) return
  }
  rBusy.value = String(r.notification_id)
  try {
    await call('receipt_decision', { notification_id: r.notification_id, action })
    toast(t('success'))
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    rBusy.value = null
    loadReceipts()
  }
}

load()
loadReceipts()
</script>

<template>
  <section class="sheet panel">
    <h2 class="panel-title" tabindex="-1"><BellRing :size="18" aria-hidden="true" />{{ t('reminders') }}</h2>
    <p class="panel-hint">{{ t('dailyReminder') }}</p>

    <LoadState v-if="state !== 'ok'" :state="state" :error="err" @retry="load" />
    <form v-else class="rem" @submit.prevent="save">
      <div class="sub">
        <div class="row-line">
          <label class="switch"><input v-model="form.daily" type="checkbox" />{{ t('dailyReminderToggle') }}</label>
          <label class="field time-field">
            <span class="label">{{ t('reminderTime') }}</span>
            <input v-model="form.time" type="time" class="input" :disabled="!form.daily" required />
          </label>
        </div>
        <div class="row-line">
          <label class="switch"><input v-model="form.desktop" type="checkbox" />{{ t('desktop') }}</label>
          <label class="switch"><input v-model="form.email" type="checkbox" />{{ t('email') }}</label>
        </div>
      </div>

      <fieldset class="sub smtp" :disabled="saving">
        <legend class="sub-title">
          {{ t('email') }}
          <span v-if="loaded?.verified" class="chip chip-leaf"><CircleCheck :size="12" aria-hidden="true" />{{ t('emailVerified') }}</span>
          <span v-else-if="loaded?.configured" class="chip chip-ochre">{{ t('emailNotVerified') }}</span>
          <span v-else class="chip">{{ t('emailNotConfigured') }}</span>
        </legend>
        <div class="smtp-grid">
          <label class="field span-2">
            <span class="label">{{ t('recipient') }}</span>
            <input v-model="form.recipient" type="email" class="input" autocomplete="email" :aria-invalid="emailInvalid" />
            <span v-if="emailInvalid" class="help err-text">{{ t('invalidEmail') }}</span>
          </label>
          <label class="field">
            <span class="label">{{ t('smtpHost') }}</span>
            <input v-model="form.host" class="input" autocomplete="off" spellcheck="false" />
          </label>
          <label class="field">
            <span class="label">{{ t('smtpPort') }}</span>
            <input v-model.number="form.port" type="number" class="input" min="1" max="65535" inputmode="numeric" />
          </label>
          <label class="field">
            <span class="label">{{ t('smtpUsername') }}</span>
            <input v-model="form.username" class="input" autocomplete="off" spellcheck="false" />
          </label>
          <label class="field">
            <span class="label">{{ t('smtpPassword') }}</span>
            <span class="pw">
              <input v-model="password" :type="showPw ? 'text' : 'password'" class="input" autocomplete="new-password" />
              <button type="button" class="btn-icon" :aria-label="t('showPassword')" :aria-pressed="showPw" @click="showPw = !showPw">
                <EyeOff v-if="showPw" :size="15" aria-hidden="true" /><Eye v-else :size="15" aria-hidden="true" />
              </button>
            </span>
            <span class="help">{{ t('passwordKeep') }}</span>
          </label>
        </div>
      </fieldset>

      <p v-if="formErr" class="notice notice-err" role="alert">{{ formErr }}</p>
      <div class="btn-row">
        <button type="submit" class="btn btn-primary" :disabled="!dirty || saving">{{ saving ? t('saving') : t('saveSettings') }}</button>
        <button v-if="dirty" type="button" class="btn btn-ghost" @click="load">{{ t('cancel') }}</button>
        <span class="spacer" />
        <button
          type="button"
          class="btn"
          :disabled="dirty || !loaded?.configured || !loaded?.recipient || testing"
          :title="dirty ? t('saveFirst') : undefined"
          @click="testEmail"
        >
          <Send :size="14" aria-hidden="true" />{{ t('testEmail') }}
        </button>
      </div>
    </form>

    <div class="sub receipts">
      <div class="sub-head">
        <h3 class="sub-title">{{ t('receipts') }}</h3>
        <button type="button" class="btn-icon" :aria-label="t('refresh')" :title="t('refresh')" @click="loadReceipts"><RotateCw :size="15" aria-hidden="true" /></button>
      </div>
      <LoadState v-if="rState !== 'ok'" :state="rState" :error="rErr" @retry="loadReceipts" />
      <p v-else-if="!receipts.length" class="muted">—</p>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th scope="col">{{ t('kind') }}</th>
              <th scope="col">{{ t('receiptChannel') }}</th>
              <th scope="col">{{ t('receiptTarget') }}</th>
              <th scope="col">{{ t('status') }}</th>
              <th scope="col">{{ t('receiptAttempts') }}</th>
              <th scope="col" />
            </tr>
          </thead>
          <tbody>
            <tr v-for="(r, i) in receipts" :key="r.notification_id ?? i">
              <td>{{ tOr(`receiptKind_${r.kind}`, r.kind) }}</td>
              <td>{{ tOr(`channel_${r.channel}`, r.channel) }}</td>
              <td class="target">{{ r.target }}</td>
              <td>{{ tOr(`receiptState_${r.state}`, r.state) }}</td>
              <td class="num">{{ r.attempts }}</td>
              <td>
                <span v-if="DECIDABLE.has(r.state) && r.notification_id != null" class="r-acts">
                  <button type="button" class="btn btn-sm" :disabled="rBusy === String(r.notification_id)" @click="decide(r, 'retry')">{{ t('notifyRetry') }}</button>
                  <button type="button" class="btn btn-sm" :disabled="rBusy === String(r.notification_id)" @click="decide(r, 'confirm')">{{ t('notifyConfirm') }}</button>
                  <button type="button" class="btn btn-sm btn-ghost" :disabled="rBusy === String(r.notification_id)" @click="decide(r, 'cancel')">{{ t('notifyCancel') }}</button>
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</template>

<style scoped>
.rem {
  display: grid;
  gap: 18px;
}
.row-line {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 14px 32px;
}
.row-line + .row-line {
  margin-top: 14px;
}
.time-field {
  width: 140px;
}
.smtp {
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.smtp legend {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0;
  margin-bottom: 12px;
}
.smtp-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 16px;
}
.span-2 {
  grid-column: 1 / -1;
}
.pw {
  display: flex;
  gap: 4px;
  align-items: center;
}
.spacer {
  flex: 1;
}
.table-wrap {
  overflow-x: auto;
}
.target {
  overflow-wrap: anywhere;
}
.num {
  font-family: var(--font-num);
}
.r-acts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
@media (max-width: 760px) {
  .smtp-grid {
    grid-template-columns: 1fr;
  }
}
</style>
