<script setup lang="ts">
import { nextTick, onMounted, ref, useId, watch } from 'vue'
import { X } from 'lucide-vue-next'
import { t } from '../i18n'

const props = defineProps<{ open: boolean; title: string; wide?: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const el = ref<HTMLDialogElement | null>(null)
const id = useId()
let opener: HTMLElement | null = null
let downOnBackdrop = false

async function sync() {
  await nextTick()
  const d = el.value
  if (!d) return
  if (props.open && !d.open) {
    opener = document.activeElement as HTMLElement | null
    d.showModal()
    await nextTick()
    const target = d.querySelector<HTMLElement>('[data-autofocus]') ?? d.querySelector<HTMLElement>('.dlg-body')
    target?.focus()
  } else if (!props.open && d.open) {
    d.close()
    if (opener && document.contains(opener)) opener.focus()
  }
}

watch(() => props.open, sync)
onMounted(sync)

function onCancel(ev: Event) {
  ev.preventDefault()
  emit('close')
}
// 浏览器在连续 Esc 时可能强制关闭对话框；若父级仍要求打开（例如未保存而被拦截），重新打开
function onNativeClose() {
  if (!props.open) return
  const d = el.value
  if (d && !d.open) d.showModal()
  emit('close')
}
function onDown(ev: MouseEvent) {
  downOnBackdrop = ev.target === el.value
}
function onUp(ev: MouseEvent) {
  if (downOnBackdrop && ev.target === el.value) emit('close')
  downOnBackdrop = false
}
</script>

<template>
  <dialog
    ref="el"
    class="dlg"
    :class="{ wide }"
    :aria-labelledby="id"
    @cancel="onCancel"
    @close="onNativeClose"
    @mousedown="onDown"
    @mouseup="onUp"
  >
    <template v-if="open">
      <header class="dlg-head">
        <h2 :id="id">{{ title }}</h2>
        <slot name="head" />
        <button type="button" class="btn-icon" :aria-label="t('close')" :title="t('close')" @click="emit('close')">
          <X :size="18" aria-hidden="true" />
        </button>
      </header>
      <div class="dlg-body" tabindex="-1"><slot /></div>
      <footer v-if="$slots.foot" class="dlg-foot"><slot name="foot" /></footer>
    </template>
  </dialog>
</template>
