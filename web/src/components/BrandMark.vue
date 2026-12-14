<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'

defineProps<{ compact?: boolean }>()
const parts = computed(() => {
  const [en, zh] = t('brand').split('·').map((s) => s.trim())
  return { en: en || t('brand'), zh: zh || '' }
})
</script>

<template>
  <span class="brand" :class="{ compact }">
    <svg class="seal" viewBox="0 0 64 64" width="34" height="34" aria-hidden="true" focusable="false">
      <rect x="2" y="2" width="60" height="60" rx="9" />
      <g>
        <path d="M31 54C30 44 33 34 31 24S30 12 34 9" />
        <path d="M31 44c6-4 12-4 16-9-6-1-12 2-16 9z" />
        <path d="M31.5 33c-6-3-10-3-14-8 6-1 11 2 14 8z" />
        <path d="M31 22c4-4 9-5 11-10-5 0-9 3-11 10z" />
      </g>
    </svg>
    <span v-if="!compact" class="words">
      <span class="zh">{{ parts.zh }}</span>
      <span class="en">{{ parts.en }}</span>
    </span>
  </span>
</template>

<style scoped>
.brand {
  display: inline-flex;
  align-items: center;
  gap: 11px;
}
.seal {
  flex: none;
  transform: rotate(-3deg);
  transition: transform 0.4s var(--ease);
}
.brand:hover .seal {
  transform: rotate(0deg);
}
.seal rect {
  fill: var(--seal);
}
.seal g path {
  fill: none;
  stroke: #fbf5ea;
  stroke-width: 3;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.words {
  display: grid;
  line-height: 1.15;
}
.zh {
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 0.22em;
  color: var(--ink);
}
.en {
  font-family: var(--font-num);
  font-size: 11.5px;
  letter-spacing: 0.14em;
  color: var(--ink-3);
}
</style>
