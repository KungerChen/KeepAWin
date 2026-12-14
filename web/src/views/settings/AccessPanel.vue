<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ChevronDown, Copy, ExternalLink, Eye, EyeOff, KeyRound, NotebookPen, RotateCw, Send, Smartphone, TriangleAlert, X } from 'lucide-vue-next'
import LoadState from '../../components/LoadState.vue'
import JsonView from '../../components/JsonView.vue'
import { t, tOr } from '../../i18n'
import { call, errMsg } from '../../api'
import { ask, setDirty, toast } from '../../store'
import { fmtDateTime } from '../../util'

/* ───── 折叠分区：默认全部收起，首次展开才读取 ───── */
type Sec = 'mobile' | 'channels' | 'widget'
const SECS = [
  { id: 'mobile' as Sec, icon: Smartphone, title: 'acSecMobile', sub: 'acSecMobileSub' },
  { id: 'channels' as Sec, icon: Send, title: 'acSecChannels', sub: 'acSecChannelsSub' },
  { id: 'widget' as Sec, icon: NotebookPen, title: 'acSecWidget', sub: 'acSecWidgetSub' },
]
const open = reactive<Record<Sec, boolean>>({ mobile: false, channels: false, widget: false })
const seen = reactive<Record<Sec, boolean>>({ mobile: false, channels: false, widget: false })

function toggle(s: Sec) {
  open[s] = !open[s]
  if (!open[s]) {
    if (s === 'mobile') dropCode()
    return
  }
  if (seen[s]) return
  seen[s] = true
  if (s === 'mobile') loadMobile()
  if (s === 'channels') loadChannels()
}

/* ───── 1. 手机设备 ───── */
interface Device {
  device_id: string
  name: string
  write: boolean
  created_at: string
  revoked: boolean
  expired: boolean
}
interface MobileStatus {
  enabled: boolean
  origin: string
  port: number
  devices: Device[]
}

const mobile = ref<MobileStatus | null>(null)
const mState = ref<'loading' | 'ok' | 'error'>('loading')
const mErr = ref('')
const mRefreshing = ref(false)

async function loadMobile(quiet = false) {
  if (quiet) mRefreshing.value = true
  else mState.value = 'loading'
  try {
    const s = await call<MobileStatus>('mobile_status')
    mobile.value = { ...s, devices: s?.devices ?? [] }
    mState.value = 'ok'
  } catch (e) {
    if (!quiet || mState.value !== 'ok') {
      mState.value = 'error'
      mErr.value = errMsg(e)
    } else toast(errMsg(e), 'error')
  } finally {
    mRefreshing.value = false
  }
}

const devState = (d: Device) => (d.revoked ? 'revoked' : d.expired ? 'expired' : 'active')
const DEV_ST: Record<string, string> = { active: 'st-done', expired: 'st-unknown', revoked: 'st-unknown' }
const DEV_LABEL: Record<string, string> = { active: 'acDeviceActive', expired: 'acDeviceExpired', revoked: 'acDeviceRevoked' }

async function copyOrigin() {
  const o = mobile.value?.origin
  if (!o) return
  try {
    await navigator.clipboard.writeText(o)
    toast(t('copied'))
  } catch {
    toast(t('failure'), 'error')
  }
}

/* 配对码：只存在内存里，到期、收起、离开即丢弃，不进 URL */
const writeTier = ref(false)
const pair = ref<{ code: string; origin: string; write: boolean; total: number; deadline: number } | null>(null)
const pairing = ref(false)
const pairErr = ref('')
const pairExpired = ref(false)
const now = ref(Date.now())
let tick: number | undefined
let knownIds: Set<string> | null = null
let ticks = 0
let disposed = false

async function startPair() {
  if (pairing.value) return
  pairing.value = true
  pairErr.value = ''
  pairExpired.value = false
  dropCode()
  try {
    const write = writeTier.value
    const r = await call<{ code: string; expires_in: number; origin: string }>('mobile_pair', { write })
    if (disposed || !open.mobile) return // 请求途中已收起或离开：不再展示
    const total = Math.max(1, Number(r?.expires_in) || 300)
    knownIds = new Set((mobile.value?.devices ?? []).map((d) => d.device_id))
    now.value = Date.now()
    pair.value = { code: String(r?.code ?? ''), origin: r?.origin || mobile.value?.origin || '', write, total, deadline: now.value + total * 1000 }
    tick = window.setInterval(onTick, 1000)
  } catch (e) {
    pairErr.value = errMsg(e)
  } finally {
    pairing.value = false
  }
}

async function onTick() {
  now.value = Date.now()
  const p = pair.value
  if (!p) return
  if (now.value >= p.deadline) {
    dropCode()
    pairExpired.value = true
    return
  }
  // 码在有效期内时每 5 秒轻量刷新一次设备列表，手机配对成功后立即收起配对码
  if (++ticks % 5) return
  await loadMobile(true)
  const fresh = mobile.value?.devices.find((d) => !knownIds?.has(d.device_id) && !d.revoked)
  if (fresh && pair.value === p) {
    dropCode()
    toast(t('acPairDone'))
  }
}

function dropCode() {
  clearInterval(tick)
  tick = undefined
  pair.value = null
  knownIds = null
  ticks = 0
}

const remain = computed(() => (pair.value ? Math.max(0, Math.ceil((pair.value.deadline - now.value) / 1000)) : 0))
const remainText = computed(() => `${Math.floor(remain.value / 60)}:${String(remain.value % 60).padStart(2, '0')}`)
const RING = 2 * Math.PI * 21
const ringOffset = computed(() => (pair.value ? RING * (1 - remain.value / pair.value.total) : RING))

const busyDev = ref<string | null>(null)
async function revokeDevice(d: Device) {
  const ok = await ask({
    title: t('acRevoke'),
    message: t('acRevokeConfirm'),
    detail: d.name || t('acDeviceUnnamed'),
    confirm: t('acRevoke'),
    danger: true,
  })
  if (!ok) return
  busyDev.value = d.device_id
  try {
    await call('mobile_revoke', { device_id: d.device_id })
    toast(t('acRevoked'))
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    busyDev.value = null
    loadMobile(true)
  }
}

/* ───── 2. 外部提醒渠道（需用户自建本机转接服务） ───── */
const CHANNELS = ['webpush', 'wechat', 'sms'] as const
type Channel = (typeof CHANNELS)[number]
type CState = 'unavailable' | 'disabled' | 'fee_unconfirmed' | 'configured'
interface ChannelInfo {
  state: CState
  configured: boolean
  authorized: boolean
  fee_confirmed: boolean
  port: number | null
  recipient: string
  periods: string[]
}
const NONE: ChannelInfo = { state: 'unavailable', configured: false, authorized: false, fee_confirmed: false, port: null, recipient: '', periods: [] }
const STATE_CHIP: Record<CState, string> = { unavailable: 'chip-ghost', disabled: '', fee_unconfirmed: 'chip-ochre', configured: 'chip-leaf' }
const PERIODS = ['daily', 'weekly']

const channels = ref<Partial<Record<Channel, ChannelInfo>>>({})
const cState = ref<'loading' | 'ok' | 'error'>('loading')
const cErr = ref('')
const info = (ch: Channel): ChannelInfo => channels.value[ch] ?? NONE
const periodOptions = (ch: Channel) => [...new Set([...PERIODS, ...(info(ch).periods ?? [])])]

async function loadChannels(quiet = false) {
  if (!quiet) cState.value = 'loading'
  try {
    channels.value = (await call<Partial<Record<Channel, ChannelInfo>>>('channels', {})) ?? {}
    cState.value = 'ok'
  } catch (e) {
    if (!quiet || cState.value !== 'ok') {
      cState.value = 'error'
      cErr.value = errMsg(e)
    } else toast(errMsg(e), 'error')
  }
}

const editing = ref<Channel | null>(null)
const form = reactive({ port: '' as number | string, recipient: '', token: '', authorized: false, fee_confirmed: false, periods: [] as string[] })
const showToken = ref(false)
const formErr = ref('')
const saving = ref(false)
let initial = ''
const snap = () => JSON.stringify([String(form.port), form.recipient, [...form.periods].sort()])

function edit(ch: Channel) {
  const c = info(ch)
  form.port = c.port ?? ''
  form.recipient = c.recipient ?? ''
  form.periods = [...(c.periods ?? [])]
  // 授权与费用每次保存都须重新亲手勾选，绝不沿用或预选
  form.token = ''
  form.authorized = false
  form.fee_confirmed = false
  showToken.value = false
  formErr.value = ''
  initial = snap()
  editing.value = ch
}
function closeEditor() {
  editing.value = null
  form.token = ''
  formErr.value = ''
}

const formDirty = computed(() => !!editing.value && (snap() !== initial || !!form.token || form.authorized || form.fee_confirmed))
watch(formDirty, (v) => setDirty('access', v))

async function saveChannel() {
  const ch = editing.value
  if (!ch || saving.value) return
  formErr.value = ''
  const port = Number(form.port)
  if (!Number.isInteger(port) || port < 1 || port > 65535) return void (formErr.value = t('acPortInvalid'))
  const recipient = form.recipient.trim()
  if (!recipient) return void (formErr.value = t('acRecipientRequired'))
  const body: Record<string, unknown> = {
    channel: ch,
    port,
    recipient,
    authorized: form.authorized,
    fee_confirmed: form.fee_confirmed,
    periods: [...form.periods],
  }
  if (form.token) body.token = form.token
  saving.value = true
  try {
    await call('channel_save', body)
    closeEditor()
    toast(t('acChannelSaved'))
    await loadChannels(true)
  } catch (e) {
    formErr.value = errMsg(e)
  } finally {
    saving.value = false
  }
}

const cBusy = ref<Channel | null>(null)
const checks = reactive<Partial<Record<Channel, { ok: boolean; value: unknown }>>>({})

async function checkChannel(ch: Channel) {
  const ok = await ask({ title: t('acCheck'), message: t('acCheckConfirm'), detail: t(`acChannel_${ch}`), confirm: t('acCheck') })
  if (!ok) return
  cBusy.value = ch
  delete checks[ch]
  try {
    checks[ch] = { ok: true, value: await call('channel_check', { channel: ch }) }
  } catch (e) {
    checks[ch] = { ok: false, value: errMsg(e) }
  } finally {
    cBusy.value = null
    loadChannels(true)
  }
}

async function revokeChannel(ch: Channel) {
  const ok = await ask({ title: t('acRevokeChannel'), message: t('acRevokeChannelConfirm'), detail: t(`acChannel_${ch}`), confirm: t('acRevokeChannel'), danger: true })
  if (!ok) return
  cBusy.value = ch
  try {
    await call('channel_revoke', { channel: ch })
    delete checks[ch]
    if (editing.value === ch) closeEditor()
    toast(t('acChannelRevoked'))
  } catch (e) {
    toast(errMsg(e), 'error')
  } finally {
    cBusy.value = null
    loadChannels(true)
  }
}

/* ───── 3. 桌面速记小窗 ───── */
const blocked = ref(false)
function openWidget() {
  const w = window.open('/widget.html', 'keepawin-widget', 'popup,width=380,height=540')
  blocked.value = !w
  w?.focus()
}

onMounted(() => window.addEventListener('pagehide', dropCode))
onBeforeUnmount(() => {
  disposed = true
  window.removeEventListener('pagehide', dropCode)
  dropCode()
  form.token = ''
  setDirty('access', false)
})
</script>

<template>
  <section id="set-access" class="sheet panel">
    <h2 class="panel-title" tabindex="-1"><KeyRound :size="18" aria-hidden="true" />{{ t('acTitle') }}</h2>
    <p class="panel-hint">{{ t('acHint') }}</p>

    <div class="ac-secs">
      <div v-for="s in SECS" :key="s.id" class="ac-sec" :class="{ open: open[s.id] }">
        <h3 class="ac-h">
          <button
            :id="`ac-h-${s.id}`"
            type="button"
            class="ac-toggle"
            :aria-expanded="open[s.id]"
            :aria-controls="`ac-b-${s.id}`"
            @click="toggle(s.id)"
          >
            <span class="ac-ico" aria-hidden="true"><component :is="s.icon" :size="17" :stroke-width="1.7" /></span>
            <span class="ac-ht">
              <span class="ac-name">{{ t(s.title) }}</span>
              <span class="ac-sub">{{ t(s.sub) }}</span>
            </span>
            <span v-if="s.id === 'mobile' && mobile" class="chip" :class="mobile.enabled ? 'chip-leaf' : 'chip-ghost'">
              {{ mobile.enabled ? t('acMobileOn') : t('acMobileOffChip') }}
            </span>
            <ChevronDown class="ac-chev" :size="16" aria-hidden="true" />
          </button>
        </h3>

        <div :id="`ac-b-${s.id}`" class="ac-body" role="region" :aria-labelledby="`ac-h-${s.id}`" :inert="!open[s.id]">
          <div class="ac-inner">
            <div v-if="seen[s.id]" class="ac-pad">
              <!-- ───── 手机设备 ───── -->
              <template v-if="s.id === 'mobile'">
                <LoadState v-if="mState !== 'ok'" :state="mState" :error="mErr" @retry="loadMobile()" />
                <template v-else-if="mobile">
                  <div v-if="!mobile.enabled" class="notice notice-warn">
                    <TriangleAlert :size="16" aria-hidden="true" />
                    <span class="grow">
                      <strong>{{ t('acMobileOff') }}</strong>
                      <span class="ac-block">{{ t('acMobileOffHow') }}</span>
                    </span>
                  </div>

                  <template v-else>
                    <div class="ac-addr">
                      <span class="ac-label">{{ t('acMobileAddress') }}</span>
                      <code class="ac-origin">{{ mobile.origin }}</code>
                      <button type="button" class="btn-icon" :aria-label="t('copy')" :title="t('copy')" @click="copyOrigin">
                        <Copy :size="15" aria-hidden="true" />
                      </button>
                    </div>

                    <div class="ac-pair">
                      <fieldset class="ac-tiers" :disabled="pairing">
                        <legend class="sub-title">{{ t('acPairTitle') }}</legend>
                        <label class="ac-tier">
                          <input v-model="writeTier" type="radio" name="ac-tier" :value="false" />
                          <span>
                            <span class="ac-tier-name">{{ t('acPairRead') }}</span>
                            <span class="ac-tier-hint">{{ t('acPairReadHint') }}</span>
                          </span>
                        </label>
                        <label class="ac-tier write">
                          <input v-model="writeTier" type="radio" name="ac-tier" :value="true" />
                          <span>
                            <span class="ac-tier-name">{{ t('acPairWrite') }}</span>
                            <span class="ac-tier-hint">{{ t('acPairWriteHint') }}</span>
                          </span>
                        </label>
                      </fieldset>

                      <div class="btn-row">
                        <button type="button" class="btn btn-primary" :disabled="pairing" @click="startPair">
                          <RotateCw v-if="pairing" :size="14" class="spin" aria-hidden="true" />
                          {{ pair ? t('acPairAgain') : t('acPairStart') }}
                        </button>
                      </div>
                      <p v-if="pairErr" class="notice notice-err" role="alert">{{ pairErr }}</p>

                      <Transition name="ac-code">
                        <div v-if="pair" class="ac-code-card" :class="{ urgent: remain <= 30 }">
                          <span class="ac-ring" role="timer" :aria-label="t('acPairExpiresIn', { time: remainText })">
                            <svg viewBox="0 0 48 48" aria-hidden="true">
                              <circle class="track" cx="24" cy="24" r="21" />
                              <circle class="bar" cx="24" cy="24" r="21" :stroke-dasharray="RING" :stroke-dashoffset="ringOffset" />
                            </svg>
                            <span class="ac-ring-num" aria-hidden="true">{{ remainText }}</span>
                          </span>
                          <div class="ac-code-main">
                            <span class="ac-label">
                              {{ t('acPairCode') }}
                              <span class="chip" :class="pair.write ? 'chip-seal' : 'chip-slate'">{{ pair.write ? t('acDeviceWrite') : t('acDeviceRead') }}</span>
                            </span>
                            <output class="ac-code">
                              <span v-for="(c, i) in Array.from(pair.code)" :key="i">{{ c }}</span>
                            </output>
                            <p class="ac-code-how">{{ t('acPairHowTo') }}</p>
                            <code v-if="pair.origin" class="ac-origin sm">{{ pair.origin }}</code>
                          </div>
                          <button type="button" class="btn btn-ghost btn-sm ac-discard" @click="dropCode">
                            <X :size="14" aria-hidden="true" />{{ t('acPairDiscard') }}
                          </button>
                        </div>
                      </Transition>
                      <p v-if="pairExpired && !pair" class="muted ac-small" role="status">{{ t('acPairExpired') }}</p>
                    </div>
                  </template>

                  <div class="sub">
                    <div class="sub-head">
                      <h4 class="sub-title">
                        {{ t('acDevices') }}
                        <span class="ac-count">{{ mobile.devices.length }}</span>
                      </h4>
                      <button
                        type="button"
                        class="btn-icon"
                        :aria-label="t('refresh')"
                        :title="t('refresh')"
                        :disabled="mRefreshing"
                        @click="loadMobile(true)"
                      >
                        <RotateCw :size="15" :class="{ spin: mRefreshing }" aria-hidden="true" />
                      </button>
                    </div>
                    <p v-if="!mobile.devices.length" class="muted ac-small">{{ t('acDevicesEmpty') }}</p>
                    <ul v-else class="ac-devs">
                      <li v-for="d in mobile.devices" :key="d.device_id" class="ac-dev" :class="devState(d)">
                        <span class="ac-dev-main">
                          <span class="ac-dev-name">{{ d.name || t('acDeviceUnnamed') }}</span>
                          <span class="ac-dev-meta">{{ t('acDeviceCreated') }} {{ fmtDateTime(d.created_at) }}</span>
                        </span>
                        <span class="ac-dev-tags">
                          <span class="chip" :class="d.write ? 'chip-seal' : 'chip-slate'">{{ d.write ? t('acDeviceWrite') : t('acDeviceRead') }}</span>
                          <span class="st" :class="DEV_ST[devState(d)]">{{ t(DEV_LABEL[devState(d)]) }}</span>
                        </span>
                        <button
                          v-if="devState(d) !== 'revoked'"
                          type="button"
                          class="btn btn-sm btn-danger"
                          :disabled="busyDev === d.device_id"
                          @click="revokeDevice(d)"
                        >
                          {{ t('acRevoke') }}
                        </button>
                      </li>
                    </ul>
                  </div>
                </template>
              </template>

              <!-- ───── 外部提醒渠道 ───── -->
              <template v-else-if="s.id === 'channels'">
                <div class="notice notice-warn">
                  <TriangleAlert :size="16" aria-hidden="true" />
                  <span class="grow">
                    <strong>{{ t('acChannelsRisk') }}</strong>
                    <span class="ac-block">{{ t('acChannelsLocalOnly') }}</span>
                  </span>
                </div>

                <LoadState v-if="cState !== 'ok'" :state="cState" :error="cErr" @retry="loadChannels()" />
                <ul v-else class="ac-chs">
                  <li v-for="ch in CHANNELS" :key="ch" class="ac-ch" :class="{ editing: editing === ch }">
                    <div class="ac-ch-head">
                      <span class="ac-ch-name">{{ t(`acChannel_${ch}`) }}</span>
                      <span class="chip" :class="STATE_CHIP[info(ch).state]">{{ tOr(`acState_${info(ch).state}`, info(ch).state) }}</span>
                      <span class="ac-spacer" />
                      <span v-if="info(ch).state !== 'unavailable'" class="ac-ch-acts">
                        <button v-if="editing !== ch" type="button" class="btn btn-sm" :disabled="cBusy === ch" @click="edit(ch)">
                          {{ t('acConfigure') }}
                        </button>
                        <button v-if="info(ch).configured" type="button" class="btn btn-sm" :disabled="cBusy === ch || editing === ch" @click="checkChannel(ch)">
                          <RotateCw v-if="cBusy === ch" :size="13" class="spin" aria-hidden="true" />{{ t('acCheck') }}
                        </button>
                        <button v-if="info(ch).configured" type="button" class="btn btn-sm btn-danger" :disabled="cBusy === ch" @click="revokeChannel(ch)">
                          {{ t('acRevokeChannel') }}
                        </button>
                      </span>
                    </div>

                    <p v-if="info(ch).state === 'unavailable'" class="muted ac-small">{{ t('acUnavailableHint') }}</p>
                    <dl v-else-if="info(ch).configured && editing !== ch" class="ac-facts">
                      <dt>{{ t('acPort') }}</dt>
                      <dd class="num">{{ info(ch).port ?? '—' }}</dd>
                      <dt>{{ t('acRecipient') }}</dt>
                      <dd class="mono">{{ info(ch).recipient || '—' }}</dd>
                      <dt>{{ t('acFieldAuthorized') }}</dt>
                      <dd :class="info(ch).authorized ? 'yes' : 'no'">{{ info(ch).authorized ? t('acYes') : t('acNo') }}</dd>
                      <dt>{{ t('acFieldFee') }}</dt>
                      <dd :class="info(ch).fee_confirmed ? 'yes' : 'no'">{{ info(ch).fee_confirmed ? t('acYes') : t('acNo') }}</dd>
                      <dt>{{ t('acPeriods') }}</dt>
                      <dd>{{ info(ch).periods?.length ? info(ch).periods.map((p) => tOr(`acPeriod_${p}`, p)).join('、') : '—' }}</dd>
                    </dl>

                    <Transition name="ac-fold">
                      <form v-if="editing === ch" class="ac-form" @submit.prevent="saveChannel">
                        <fieldset class="ac-fs" :disabled="saving">
                          <div class="ac-grid">
                            <label class="field">
                              <span class="label">{{ t('acPort') }}</span>
                              <input v-model="form.port" type="number" class="input" min="1" max="65535" inputmode="numeric" required />
                              <span class="help">{{ t('acPortHint') }}</span>
                            </label>
                            <label class="field">
                              <span class="label">{{ t('acRecipient') }}</span>
                              <input v-model="form.recipient" class="input" autocomplete="off" spellcheck="false" required />
                              <span class="help">{{ t('acRecipientHint') }}</span>
                            </label>
                            <label class="field span-2">
                              <span class="label">{{ t('acToken') }}</span>
                              <span class="pw">
                                <input
                                  v-model="form.token"
                                  :type="showToken ? 'text' : 'password'"
                                  class="input"
                                  autocomplete="new-password"
                                  spellcheck="false"
                                />
                                <button type="button" class="btn-icon" :aria-label="t('acTokenShow')" :aria-pressed="showToken" @click="showToken = !showToken">
                                  <EyeOff v-if="showToken" :size="15" aria-hidden="true" /><Eye v-else :size="15" aria-hidden="true" />
                                </button>
                              </span>
                              <span class="help">{{ t('acTokenKeep') }}</span>
                            </label>
                          </div>

                          <fieldset class="ac-periods">
                            <legend class="label">{{ t('acPeriods') }}</legend>
                            <label v-for="p in periodOptions(ch)" :key="p" class="check">
                              <input v-model="form.periods" type="checkbox" :value="p" />{{ tOr(`acPeriod_${p}`, p) }}
                            </label>
                          </fieldset>

                          <div class="ac-consent">
                            <label class="check"><input v-model="form.authorized" type="checkbox" />{{ t('acAuthorized') }}</label>
                            <label class="check"><input v-model="form.fee_confirmed" type="checkbox" />{{ t('acFeeConfirmed') }}</label>
                          </div>

                          <p v-if="formErr" class="notice notice-err" role="alert">{{ formErr }}</p>
                          <div class="btn-row">
                            <button type="submit" class="btn btn-primary">{{ saving ? t('saving') : t('acSaveChannel') }}</button>
                            <button type="button" class="btn btn-ghost" @click="closeEditor">{{ t('cancel') }}</button>
                          </div>
                        </fieldset>
                      </form>
                    </Transition>

                    <div v-if="checks[ch]" class="ac-check" role="status">
                      <span class="ac-label">{{ t('acCheckResult') }}</span>
                      <div v-if="checks[ch]!.ok" class="jv-box"><JsonView :value="checks[ch]!.value" /></div>
                      <p v-else class="notice notice-err">{{ checks[ch]!.value }}</p>
                      <p class="muted ac-small">{{ t('acCheckLimit') }}</p>
                    </div>
                  </li>
                </ul>
              </template>

              <!-- ───── 桌面速记小窗 ───── -->
              <template v-else>
                <p class="ac-lead">{{ t('acWidgetLead') }}</p>
                <div class="btn-row">
                  <button type="button" class="btn btn-leaf" @click="openWidget">
                    <ExternalLink :size="15" aria-hidden="true" />{{ t('acWidgetOpen') }}
                  </button>
                  <span class="muted ac-small ac-keys"><kbd>Ctrl</kbd>+<kbd>Enter</kbd>{{ t('acWidgetShortcut') }}</span>
                </div>
                <p v-if="blocked" class="notice notice-warn ac-gap" role="alert">
                  <TriangleAlert :size="16" aria-hidden="true" /><span class="grow">{{ t('acWidgetBlocked') }}</span>
                </p>
              </template>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
/* ───── 折叠分区 ───── */
.ac-secs {
  border-top: 1px dashed var(--line);
}
.ac-sec {
  border-bottom: 1px dashed var(--line);
}
.ac-h {
  margin: 0;
  font: inherit;
}
.ac-toggle {
  display: flex;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding: 14px 8px;
  border: 0;
  border-radius: var(--r);
  background: transparent;
  color: var(--ink);
  text-align: left;
  transition: background-color 0.18s;
}
.ac-toggle:hover {
  background: rgba(244, 239, 228, 0.7);
}
.ac-ico {
  position: relative;
  display: grid;
  place-items: center;
  flex: none;
  width: 36px;
  height: 36px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--paper-2);
  color: var(--seal);
  transition: background-color 0.25s, color 0.25s, border-color 0.25s;
}
/* 折角 */
.ac-ico::after {
  content: '';
  position: absolute;
  top: -1px;
  right: -1px;
  width: 9px;
  height: 9px;
  border-bottom-left-radius: 3px;
  background: linear-gradient(225deg, var(--paper) 50%, var(--line) 50%);
  transition: width 0.25s var(--ease), height 0.25s var(--ease);
}
.open .ac-ico {
  border-color: #c7d4bd;
  background: var(--leaf-soft);
  color: var(--leaf);
}
.open .ac-ico::after,
.ac-toggle:hover .ac-ico::after {
  width: 12px;
  height: 12px;
}
.ac-ht {
  display: grid;
  flex: 1;
  min-width: 0;
}
.ac-name {
  font-family: var(--font-serif);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.04em;
}
.ac-sub {
  color: var(--ink-3);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.ac-chev {
  flex: none;
  color: var(--ink-3);
  transition: transform 0.3s var(--ease);
}
.open .ac-chev {
  transform: rotate(180deg);
}

.ac-body {
  display: grid;
  grid-template-rows: 0fr;
  transition: grid-template-rows 0.34s var(--ease);
}
.open .ac-body {
  grid-template-rows: 1fr;
}
.ac-inner {
  min-height: 0;
  overflow: hidden;
}
.ac-pad {
  display: grid;
  gap: 14px;
  padding: 2px 8px 24px 58px;
  opacity: 0;
  transform: translateY(-6px);
  transition: opacity 0.22s, transform 0.3s var(--ease);
}
.open .ac-pad {
  opacity: 1;
  transform: none;
  transition-delay: 0.06s;
}

/* ───── 通用小件 ───── */
.ac-block {
  display: block;
  margin-top: 2px;
  font-size: 13.5px;
  overflow-wrap: anywhere;
}
.ac-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--ink-3);
  font-size: 12.5px;
  letter-spacing: 0.04em;
}
.ac-small {
  font-size: 13px;
}
.ac-spacer {
  flex: 1;
}
.ac-count {
  margin-left: 6px;
  color: var(--ink-3);
  font: 500 13px var(--font-num);
}
.ac-origin {
  min-width: 0;
  padding: 3px 8px;
  border: 1px solid var(--rule);
  border-radius: 4px;
  background: #fffdf8;
  color: var(--ink);
  font: 13.5px/1.5 var(--font-mono);
  overflow-wrap: anywhere;
}
.ac-origin.sm {
  justify-self: start;
  font-size: 12.5px;
}
.ac-gap {
  margin-top: 4px;
}
.span-2 {
  grid-column: 1 / -1;
}
.pw {
  display: flex;
  gap: 4px;
  align-items: center;
}
.sub {
  margin-top: 6px;
}
.sub-head .sub-title {
  display: flex;
  align-items: baseline;
}

/* ───── 手机：地址 / 授权档 / 配对码 ───── */
.ac-addr {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
}
.ac-pair {
  display: grid;
  gap: 12px;
}
.ac-tiers {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.ac-tiers legend {
  padding: 0;
  margin-bottom: 8px;
}
.ac-tier {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r);
  background: #fffdf8;
  cursor: pointer;
  transition: border-color 0.18s, background-color 0.18s, box-shadow 0.18s;
}
.ac-tier:hover {
  border-color: var(--line-strong);
}
.ac-tier input {
  flex: none;
  margin: 4px 0 0;
  accent-color: var(--leaf);
}
.ac-tier.write input {
  accent-color: var(--seal);
}
.ac-tier:has(input:checked) {
  border-color: #b7c8ab;
  background: #f2f5ec;
}
.ac-tier.write:has(input:checked) {
  border-color: #e2bfb3;
  background: #fbf0ea;
}
.ac-tier:has(input:focus-visible) {
  box-shadow: 0 0 0 3px var(--leaf-soft);
}
.ac-tier-name {
  display: block;
  font-weight: 600;
  font-size: 14px;
}
.ac-tier-hint {
  display: block;
  color: var(--ink-3);
  font-size: 12.5px;
  line-height: 1.55;
}

.ac-code-card {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 18px;
  padding: 16px 18px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-lg);
  background: #fffdf8;
  box-shadow: inset 3px 0 0 var(--leaf);
}
.ac-code-card.urgent {
  box-shadow: inset 3px 0 0 var(--seal);
}
.ac-ring {
  position: relative;
  display: grid;
  place-items: center;
  width: 60px;
  height: 60px;
}
.ac-ring svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  transform: rotate(-90deg);
}
.ac-ring circle {
  fill: none;
  stroke-width: 3;
}
.ac-ring .track {
  stroke: var(--rule);
}
.ac-ring .bar {
  stroke: var(--leaf);
  stroke-linecap: round;
  transition: stroke-dashoffset 1s linear, stroke 0.4s;
}
.urgent .ac-ring .bar {
  stroke: var(--seal);
}
.ac-ring-num {
  font: 600 13px var(--font-num);
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
}
.ac-code-main {
  display: grid;
  gap: 6px;
  min-width: 0;
}
.ac-code {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font: 600 26px/1.2 var(--font-mono);
  color: var(--ink);
  user-select: all;
}
.ac-code span {
  min-width: 0.9em;
  padding: 0 2px 2px;
  border-bottom: 2px solid var(--margin-red);
  text-align: center;
}
.ac-code-how {
  color: var(--ink-2);
  font-size: 13px;
}
.ac-discard {
  align-self: start;
}
.ac-code-enter-active,
.ac-code-leave-active {
  transition: opacity 0.26s, transform 0.32s var(--ease);
}
.ac-code-enter-from {
  opacity: 0;
  transform: translateY(8px) scale(0.985);
}
.ac-code-leave-to {
  opacity: 0;
  transform: scale(0.985);
}

/* ───── 设备列表 ───── */
.ac-devs {
  display: grid;
}
.ac-dev {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  padding: 10px 0;
  border-bottom: 1px solid var(--rule);
}
.ac-dev:last-child {
  border-bottom: 0;
}
.ac-dev-main {
  display: grid;
  flex: 1 1 180px;
  min-width: 0;
}
.ac-dev-name {
  font-weight: 600;
  overflow-wrap: anywhere;
}
.ac-dev-meta {
  color: var(--ink-3);
  font-size: 12.5px;
}
.ac-dev-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ac-dev.revoked .ac-dev-name,
.ac-dev.expired .ac-dev-name {
  color: var(--ink-3);
  font-weight: 500;
}
.ac-dev.revoked .ac-dev-name {
  text-decoration: line-through;
  text-decoration-color: var(--line-strong);
}

/* ───── 渠道 ───── */
.ac-chs {
  display: grid;
}
.ac-ch {
  display: grid;
  gap: 10px;
  padding: 14px 0;
  border-bottom: 1px solid var(--rule);
}
.ac-ch:last-child {
  border-bottom: 0;
}
.ac-ch-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
}
.ac-ch-name {
  font-weight: 600;
  letter-spacing: 0.03em;
}
.ac-ch-acts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ac-facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 3px 16px;
  margin: 0;
  font-size: 13.5px;
}
.ac-facts dt {
  color: var(--ink-3);
}
.ac-facts dd {
  margin: 0;
  min-width: 0;
  overflow-wrap: anywhere;
}
.ac-facts .num {
  font-family: var(--font-num);
}
.ac-facts .mono {
  font-family: var(--font-mono);
  font-size: 12.5px;
}
.ac-facts .yes {
  color: var(--leaf);
}
.ac-facts .no {
  color: var(--ochre);
}
.ac-form {
  padding: 14px 16px 16px;
  border: 1px solid var(--rule);
  border-radius: var(--r);
  background: rgba(244, 239, 228, 0.55);
}
.ac-fs {
  display: grid;
  gap: 14px;
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.ac-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 16px;
}
.ac-periods {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 20px;
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.ac-periods legend {
  width: 100%;
  padding: 0;
  margin-bottom: 4px;
  color: var(--ink-2);
  font-size: 13px;
}
.ac-consent {
  display: grid;
  gap: 8px;
  padding: 10px 12px;
  border-left: 2px solid var(--margin-red);
  background: #fffdf8;
}
.ac-consent .check {
  align-items: flex-start;
  font-size: 13.5px;
}
.ac-consent .check input {
  margin-top: 4px;
  accent-color: var(--seal);
}
.ac-check {
  display: grid;
  gap: 6px;
}
.ac-fold-enter-active,
.ac-fold-leave-active {
  transition: opacity 0.22s, transform 0.28s var(--ease);
}
.ac-fold-enter-from,
.ac-fold-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}

/* ───── 小窗 ───── */
.ac-lead {
  max-width: 38em;
  color: var(--ink-2);
  font-size: 14px;
}
.ac-keys {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.ac-keys kbd:last-of-type {
  margin-right: 4px;
}

@media (max-width: 760px) {
  .ac-toggle {
    gap: 12px;
    padding: 12px 2px;
  }
  .ac-pad {
    padding: 2px 2px 20px;
  }
  .ac-tiers,
  .ac-grid {
    grid-template-columns: 1fr;
  }
  .ac-code-card {
    grid-template-columns: auto minmax(0, 1fr);
    padding: 14px;
    gap: 14px;
  }
  .ac-discard {
    grid-column: 1 / -1;
    justify-self: end;
  }
  .ac-code {
    font-size: 22px;
  }
}
:root.motion-reduced .ac-body,
:root.motion-reduced .ac-pad,
:root.motion-reduced .ac-chev,
:root.motion-reduced .ac-ico,
:root.motion-reduced .ac-ico::after,
:root.motion-reduced .ac-ring .bar {
  transition: none;
}
:root.motion-reduced .ac-pad {
  transform: none;
}
</style>
