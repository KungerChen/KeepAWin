<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../../i18n'
import { fmtRange } from '../../util'
import { dayIndex, monthStartIndex, type GFact, type GProject } from './model'

/** 长期项目：在全年刻度上，一条藤从首日伸到末日，每个记录日长出一片叶 */
const props = defineProps<{
  projects: GProject[]
  facts: GFact[]
  year: number
  days: number
  active: string | null
}>()
const emit = defineEmits<{ (e: 'pick', id: string): void }>()

const pct = (day: string) => (Math.max(0, Math.min(props.days - 1, dayIndex(day, props.year))) / Math.max(1, props.days - 1)) * 100
const ticks = computed(() => Array.from({ length: 12 }, (_, m) => (monthStartIndex(props.year, m) / Math.max(1, props.days - 1)) * 100))

const rows = computed(() => {
  const byId = new Map(props.facts.map((f) => [f.entry_id, f]))
  return [...props.projects]
    .sort((a, b) => b.span_days - a.span_days || b.days - a.days)
    .map((p) => {
      const id = String(p.id)
      const days = [...new Set(p.entry_ids.map((e) => byId.get(e)?.day).filter((d): d is string => !!d))].sort()
      // 取该年内最后一次提到此项目时记下的阶段
      let stage = ''
      let stale = false
      let at = ''
      for (const f of props.facts) {
        const ref = f.projects?.find((x) => String(x.id) === id)
        if (ref && f.day >= at) {
          stage = ref.stage
          stale = ref.stale
          at = f.day
        }
      }
      return { p, id, nodes: days.map((d, i) => ({ d, x: pct(d), up: i % 2 === 0 })), stage, stale, x0: pct(p.start), x1: pct(p.end) }
    })
})
</script>

<template>
  <ul class="pv" :class="{ focusing: active !== null }">
    <li v-for="r in rows" :key="r.id">
      <button type="button" class="pv-row" :class="{ on: active === r.id }" :aria-pressed="active === r.id" @click="emit('pick', r.id)">
        <span class="pv-head">
          <span class="pv-name">{{ r.p.name }}</span>
          <span v-if="r.stage" class="chip" :class="r.stale ? 'chip-ochre' : 'chip-leaf'">{{ r.stage }}<template v-if="r.stale"> · {{ t('grProjectStale') }}</template></span>
        </span>
        <span class="pv-meta">
          <span>{{ fmtRange(r.p.start, r.p.end) }}</span>
          <span>{{ t('grProjectMeta', { days: r.p.days, items: r.p.items, span: r.p.span_days }) }}</span>
        </span>
        <span class="pv-track" aria-hidden="true">
          <i v-for="(x, i) in ticks" :key="i" class="pv-tick" :style="{ left: `${x}%` }" />
          <span class="pv-vine" :style="{ left: `${r.x0}%`, width: `${Math.max(0.4, r.x1 - r.x0)}%` }" />
          <i v-for="n in r.nodes" :key="n.d" class="pv-leaf" :class="{ up: n.up }" :style="{ left: `${n.x}%` }" />
        </span>
      </button>
    </li>
  </ul>
</template>

<style scoped>
.pv {
  display: grid;
  gap: 6px;
}
.pv-row {
  display: grid;
  gap: 4px;
  width: 100%;
  padding: 12px 12px 14px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  transition: background-color 0.15s, opacity 0.2s;
}
.pv-row:hover,
.pv-row.on {
  background: var(--paper-2);
}
.focusing .pv-row:not(.on) {
  opacity: 0.55;
}
.pv-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.pv-name {
  font-family: var(--font-serif);
  font-size: 16px;
  overflow-wrap: anywhere;
}
.pv-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 14px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.pv-track {
  position: relative;
  height: 26px;
  margin-top: 4px;
  border-bottom: 1px solid var(--rule);
}
.pv-tick {
  position: absolute;
  bottom: -1px;
  width: 1px;
  height: 5px;
  background: var(--line);
}
.pv-vine {
  position: absolute;
  bottom: 9px;
  height: 1.6px;
  border-radius: 2px;
  background: var(--leaf-2);
  transform-origin: left;
  animation: pv-grow 0.9s var(--ease) both;
}
.on .pv-vine {
  background: var(--seal);
}
.pv-leaf {
  position: absolute;
  bottom: 9px;
  width: 7px;
  height: 7px;
  margin-left: -1px;
  border-radius: 0 70% 0 70%;
  background: var(--leaf);
  opacity: 0.85;
  transform-origin: 0 100%;
  transform: rotate(10deg);
  animation: pv-pop 0.4s var(--ease) both 0.6s;
}
.pv-leaf:not(.up) {
  transform: rotate(100deg);
}
@keyframes pv-grow {
  from {
    transform: scaleX(0);
  }
}
@keyframes pv-pop {
  from {
    opacity: 0;
  }
}
:root.motion-reduced .pv-vine,
:root.motion-reduced .pv-leaf {
  animation: none;
}
</style>
