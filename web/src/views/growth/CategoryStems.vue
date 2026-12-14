<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../../i18n'
import type { Metric } from './model'

/** 分类：标本签式横茎，长度为该领域的条目数或记录日数 */
const props = defineProps<{
  rows: { name: string; items: number; record_days: number }[]
  metric: Metric
  active: string | null
}>()
const emit = defineEmits<{ (e: 'pick', name: string): void }>()

const list = computed(() => {
  const val = (r: { items: number; record_days: number }) => (props.metric === 'items' ? r.items : r.record_days)
  const rows = props.rows.filter((r) => val(r) > 0).sort((a, b) => val(b) - val(a))
  const max = Math.max(1, ...rows.map(val))
  return rows.map((r, i) => ({ ...r, v: val(r), pct: (val(r) / max) * 100, i }))
})
const label = (name: string) => name || t('grUncategorized')
const unit = (v: number) => (props.metric === 'items' ? t('grItemsCount', { n: v }) : t('grDaysCount', { n: v }))
</script>

<template>
  <ol class="cs" :class="{ focusing: active !== null }">
    <li v-for="r in list" :key="r.name">
      <button
        type="button"
        class="cs-row"
        :class="{ on: active === r.name, none: !r.name }"
        :aria-pressed="active === r.name"
        :aria-label="`${label(r.name)} · ${unit(r.v)}`"
        @click="emit('pick', r.name)"
      >
        <span class="cs-name">{{ label(r.name) }}</span>
        <span class="cs-track" aria-hidden="true">
          <span class="cs-stem" :style="{ width: `${Math.max(2, r.pct)}%`, '--d': `${r.i * 0.06}s` }"><i /></span>
        </span>
        <span class="cs-v">{{ r.v }}</span>
      </button>
    </li>
  </ol>
</template>

<style scoped>
.cs {
  display: grid;
  gap: 2px;
}
.cs-row {
  display: grid;
  grid-template-columns: minmax(5em, 9em) minmax(0, 1fr) 3em;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding: 8px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  transition: background-color 0.15s, opacity 0.2s;
}
.cs-row:hover,
.cs-row.on {
  background: var(--paper-2);
}
.focusing .cs-row:not(.on) {
  opacity: 0.55;
}
.cs-name {
  font-family: var(--font-serif);
  font-size: 15px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.none .cs-name {
  color: var(--ink-3);
  font-style: italic;
}
.cs-track {
  position: relative;
  height: 14px;
  border-bottom: 1px dotted var(--line);
}
.cs-stem {
  position: absolute;
  left: 0;
  bottom: -1px;
  height: 1.6px;
  background: var(--leaf);
  border-radius: 2px;
  transform-origin: left;
  animation: cs-grow 0.8s var(--ease) both;
  animation-delay: var(--d);
}
.cs-stem i {
  position: absolute;
  right: -4px;
  top: -6px;
  width: 8px;
  height: 8px;
  border-radius: 60% 0 60% 0;
  background: var(--leaf-2);
  transform: rotate(-12deg);
}
.on .cs-stem {
  background: var(--seal);
}
.on .cs-stem i {
  background: var(--seal);
}
.cs-v {
  font: 15px var(--font-num);
  text-align: right;
  color: var(--ink-2);
}
@keyframes cs-grow {
  from {
    transform: scaleX(0);
  }
}
:root.motion-reduced .cs-stem {
  animation: none;
}
@media (max-width: 640px) {
  .cs-row {
    grid-template-columns: minmax(4em, 7em) minmax(0, 1fr) 2.6em;
    gap: 10px;
  }
}
</style>
