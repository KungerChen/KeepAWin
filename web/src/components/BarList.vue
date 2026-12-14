<script setup lang="ts">
import { computed } from 'vue'

/** 原生横向条形图；每行可点击作为筛选 */
const props = defineProps<{
  rows: { key: string; label: string; count: number }[]
  active?: string | null
  tone?: 'leaf' | 'ink'
}>()
const emit = defineEmits<{ (e: 'pick', key: string): void }>()
const max = computed(() => Math.max(1, ...props.rows.map((r) => r.count)))
</script>

<template>
  <ul class="bars" :class="tone || 'leaf'">
    <li v-for="r in rows" :key="r.key">
      <button
        type="button"
        class="bar-row"
        :class="{ on: active === r.key }"
        :aria-pressed="active === r.key"
        @click="emit('pick', r.key)"
      >
        <span class="lbl">{{ r.label }}</span>
        <span class="track" aria-hidden="true"><span class="fill" :style="{ width: `${(r.count / max) * 100}%` }" /></span>
        <span class="n">{{ r.count }}</span>
      </button>
    </li>
  </ul>
</template>

<style scoped>
.bars {
  display: grid;
  gap: 2px;
}
.bar-row {
  display: grid;
  grid-template-columns: minmax(64px, 7.5em) 1fr 2.6em;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 5px 6px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  text-align: left;
  font-size: 13.5px;
}
.bar-row:hover {
  background: var(--paper-2);
}
.bar-row.on {
  background: var(--leaf-soft);
}
.lbl {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-2);
}
.track {
  height: 8px;
  border-radius: 1px 4px 4px 1px;
  background: var(--paper-3);
  overflow: hidden;
}
.fill {
  display: block;
  height: 100%;
  background: var(--leaf-2);
  border-radius: inherit;
  transform-origin: left;
  animation: grow 0.6s var(--ease) both;
}
.ink .fill {
  background: var(--ink-2);
}
.n {
  font: 600 13px var(--font-num);
  text-align: right;
  font-variant-numeric: tabular-nums;
}
@keyframes grow {
  from {
    transform: scaleX(0);
  }
}
</style>
