<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../../i18n'
import GrowthTree from './GrowthTree.vue'
import type { GYear } from './model'

/** 跨年森林：每一年一棵树，形体取该年末的累计阶段，叶量取当年记录日 */
const props = defineProps<{ years: GYear[]; current: number; locked: boolean; animate: boolean }>()
const emit = defineEmits<{ (e: 'year', y: number): void }>()

const trees = computed(() =>
  [...props.years]
    .sort((a, b) => a.year - b.year)
    .map((y) => {
      const k = y.record_days > 0 ? Math.max(1, Math.min(6, y.stage)) : 0
      const per = k ? Math.ceil(y.record_days / k) : 0
      return { y, branches: Array.from({ length: k }, (_, i) => ({ key: String(i), count: per, fruits: [] as string[] })) }
    }),
)
</script>

<template>
  <ol class="forest">
    <li v-for="(tr, i) in trees" :key="tr.y.year" :style="{ '--i': i }">
      <button
        type="button"
        class="ft"
        :class="{ on: tr.y.year === current }"
        :aria-current="tr.y.year === current ? 'true' : undefined"
        :disabled="locked && tr.y.year !== current"
        @click="tr.y.year !== current && emit('year', tr.y.year)"
      >
        <GrowthTree class="ft-tree" :stage="tr.y.stage" :branches="tr.branches" :seed="tr.y.year * 97" :animate="animate" compact />
        <span class="ft-year">{{ tr.y.year }}</span>
        <span class="ft-stage">{{ t(`grStage${tr.y.stage}`) }}</span>
        <span class="ft-meta">{{ t('grDaysCount', { n: tr.y.record_days }) }} · {{ t('grItemsCount', { n: tr.y.items }) }}</span>
        <span class="ft-meta">{{ t('grCumulativeShort', { n: tr.y.cumulative_days }) }}</span>
      </button>
    </li>
  </ol>
</template>

<style scoped>
.forest {
  display: grid;
  /* auto-fit：年份少时各列均分整行、树长大居中，不再缩在左上角；年份多时仍按 132px 起排 */
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 8px 4px;
  align-items: end;
}
.ft {
  display: grid;
  justify-items: center;
  gap: 1px;
  width: 100%;
  padding: 6px 4px 10px;
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 8px 8px 0 0;
  background: transparent;
  transition: background-color 0.15s, border-color 0.15s;
}
.ft:hover:not(:disabled) {
  background: var(--paper-2);
}
.ft.on {
  border-bottom-color: var(--seal);
  background: linear-gradient(to top, rgba(245, 227, 218, 0.55), transparent 70%);
}
.ft:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}
.ft-tree {
  width: 100%;
  max-width: 230px;
}
.ft-year {
  margin-top: -4px;
  font: 600 18px var(--font-num);
  letter-spacing: 0.04em;
}
.on .ft-year {
  color: var(--seal-ink);
}
.ft-stage {
  font-family: var(--font-hand);
  font-size: 14.5px;
  color: var(--leaf);
}
.ft-meta {
  font-size: 12px;
  color: var(--ink-3);
  text-align: center;
}
</style>
