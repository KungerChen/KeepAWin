<script setup lang="ts">
import { LoaderCircle, RotateCw, TriangleAlert } from 'lucide-vue-next'
import { t } from '../i18n'

defineProps<{ state: 'loading' | 'error' | string; error?: string; lines?: boolean }>()
const emit = defineEmits<{ (e: 'retry'): void }>()
</script>

<template>
  <div v-if="state === 'loading'" class="ls" role="status" aria-live="polite">
    <div v-if="lines" class="pulse-lines" aria-hidden="true"><span /><span /><span /></div>
    <span class="loading-line"><LoaderCircle :size="16" class="spin" aria-hidden="true" />{{ t('loading') }}</span>
  </div>
  <div v-else-if="state === 'error'" class="notice notice-err ls-err" role="alert">
    <TriangleAlert :size="16" aria-hidden="true" />
    <span class="grow">
      <strong>{{ t('failure') }}</strong>
      <span v-if="error" class="detail">{{ error }}</span>
    </span>
    <button type="button" class="btn btn-sm" @click="emit('retry')">
      <RotateCw :size="14" aria-hidden="true" />{{ t('retry') }}
    </button>
  </div>
</template>

<style scoped>
.ls {
  padding: 18px 2px;
}
.ls-err {
  align-items: center;
  margin: 12px 0;
}
.detail {
  display: block;
  font-size: 13px;
  color: var(--ink-2);
  overflow-wrap: anywhere;
}
</style>
