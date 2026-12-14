<script setup lang="ts">
/* 纯本机语音听写：只在用户点击后检测；只接受 processLocally 且语言已就绪的引擎；
   结果只在内存里预览，用户点“填入”才交给父组件，不录音、不下载、不上传、不持久化 */
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { LoaderCircle, Mic, Square } from 'lucide-vue-next'
import { t } from '../i18n'

defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ insert: [text: string] }>()

interface Rec {
  lang: string
  continuous: boolean
  interimResults: boolean
  processLocally?: boolean
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onerror: ((e: { error: string }) => void) | null
  onend: (() => void) | null
  start(): void
  stop(): void
  abort(): void
}
interface RecCtor {
  new (): Rec
  prototype: object
  available?: (o: { langs: string[]; processLocally: boolean }) => Promise<string>
}

const checking = ref(false)
const listening = ref(false)
const preview = ref('')
const msg = ref('')
const btn = ref<HTMLButtonElement | null>(null)
let rec: Rec | null = null
let seq = 0 // 每次终止都递增，旧会话的异步回调据此作废
let dead = false

function kill() {
  seq++
  checking.value = false
  listening.value = false
  const r = rec
  rec = null
  if (!r) return
  r.onresult = r.onerror = r.onend = null
  try {
    r.abort()
  } catch {
    /* 已结束 */
  }
}

async function start() {
  msg.value = ''
  const w = window as unknown as Record<string, RecCtor | undefined>
  const Ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition
  if (!Ctor || typeof Ctor.available !== 'function' || !('processLocally' in Ctor.prototype)) {
    msg.value = t('mpVoiceUnsupported')
    return
  }
  const my = ++seq
  checking.value = true
  let status = ''
  try {
    status = await Ctor.available({ langs: ['zh-CN'], processLocally: true })
  } catch {
    /* 视为不可用 */
  }
  if (my !== seq || dead || document.hidden) return
  checking.value = false
  if (status !== 'available') {
    msg.value = t('mpVoiceUnavailable')
    return
  }
  const r = new Ctor()
  r.processLocally = true
  if (r.processLocally !== true) {
    msg.value = t('mpVoiceUnavailable')
    return
  }
  r.lang = 'zh-CN'
  r.continuous = true
  r.interimResults = true
  const base = preview.value
  r.onresult = (e) => {
    if (r !== rec) return
    preview.value = base + Array.from(e.results, (x) => x[0]?.transcript ?? '').join('')
  }
  r.onerror = (e) => {
    if (r !== rec) return
    msg.value =
      e.error === 'not-allowed' || e.error === 'service-not-allowed'
        ? t('mpVoiceDenied')
        : e.error === 'no-speech'
          ? t('mpVoiceNoSpeech')
          : t('mpVoiceUnavailable')
  }
  r.onend = () => {
    if (r !== rec) return
    rec = null
    listening.value = false
    if (!msg.value && !preview.value.trim()) msg.value = t('mpVoiceNoSpeech')
  }
  rec = r
  try {
    r.start()
    listening.value = true
  } catch {
    rec = null
    msg.value = t('mpVoiceUnavailable')
  }
}

function toggle() {
  if (checking.value) return
  if (listening.value) rec?.stop() // 让最后一段结果落地，onend 收尾
  else start()
}

function insert() {
  const s = preview.value.trim()
  if (!s) return
  emit('insert', s)
  preview.value = ''
  msg.value = ''
}
function discard() {
  preview.value = ''
  msg.value = ''
  btn.value?.focus()
}

function onVis() {
  if (document.hidden) kill()
}
onMounted(() => document.addEventListener('visibilitychange', onVis))
onBeforeUnmount(() => {
  dead = true
  document.removeEventListener('visibilitychange', onVis)
  kill()
})
</script>

<template>
  <div class="voice">
    <button
      id="voice-toggle"
      ref="btn"
      type="button"
      class="btn-icon voice-btn"
      :class="{ on: listening }"
      :aria-label="listening ? t('mpVoiceStop') : t('mpVoiceStart')"
      :title="listening ? t('mpVoiceStop') : t('mpVoiceStart')"
      :aria-busy="checking || undefined"
      @click="toggle"
    >
      <LoaderCircle v-if="checking" :size="16" class="spin" aria-hidden="true" />
      <Square v-else-if="listening" :size="13" aria-hidden="true" />
      <Mic v-else :size="16" aria-hidden="true" />
    </button>

    <div v-if="listening || preview || msg" id="voice-panel" class="voice-panel" role="group" :aria-label="t('mpVoiceTitle')">
      <p v-if="msg" id="voice-msg" class="err-text" role="alert">{{ msg }}</p>
      <p v-if="listening" class="muted v-cap" role="status">{{ t('mpVoiceListening') }}</p>
      <template v-if="preview">
        <p class="muted v-cap">{{ t('mpVoicePreview') }}</p>
        <p id="voice-preview" class="v-text">{{ preview }}</p>
      </template>
      <div v-if="preview && !listening" class="btn-row">
        <button id="voice-insert" type="button" class="btn btn-sm" :disabled="disabled" @click="insert">{{ t('mpVoiceInsert') }}</button>
        <button id="voice-discard" type="button" class="btn btn-ghost btn-sm" @click="discard">{{ t('mpVoiceDiscard') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 根节点不占盒子：按钮与面板直接成为父级按钮栏的 flex 子项，面板整行排在栏首 */
.voice {
  display: contents;
}
.voice-btn {
  flex: none;
  color: var(--ink-3);
}
.voice-btn.on {
  color: var(--seal);
  background: var(--seal-soft);
}
.voice-panel {
  order: -1;
  flex-basis: 100%;
  min-width: 0;
  display: grid;
  gap: 6px;
  padding: 8px 12px;
  border-left: 3px solid var(--line);
  background: rgba(255, 255, 255, 0.5);
  font-size: 13.5px;
}
.v-cap {
  font-size: 12.5px;
}
.v-text {
  font-family: var(--font-hand);
  font-size: 16px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
