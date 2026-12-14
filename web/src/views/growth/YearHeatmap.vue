<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { t } from '../../i18n'
import { addDays, fmtDay, fmtMonthName, fmtWeekdayShort, mondayOf, toDay } from '../../util'
import type { DayMark, Metric } from './model'

/** 日历热力：十二张小月历；条目数显示浓淡，记录日只显示有无 */
const props = defineProps<{
  year: number
  marks: Record<string, DayMark>
  metric: Metric
  asOf: string
  pointer: string | null
}>()
const emit = defineEmits<{ (e: 'select', day: string): void; (e: 'open', day: string): void }>()

const root = ref<HTMLElement | null>(null)
const first = computed(() => `${props.year}-01-01`)
const last = computed(() => `${props.year}-12-31`)

const months = computed(() =>
  Array.from({ length: 12 }, (_, m) => {
    const start = toDay(new Date(props.year, m, 1))
    const end = toDay(new Date(props.year, m + 1, 0))
    const lead = (new Date(props.year, m, 1).getDay() + 6) % 7
    const days: string[] = []
    let total = 0
    for (let d = start; d <= end; d = addDays(d, 1)) {
      days.push(d)
      const mk = props.marks[d]
      if (mk && !mk.ghost) total += props.metric === 'items' ? mk.n : mk.n > 0 ? 1 : 0
    }
    return { m, name: fmtMonthName(start), lead, days, total }
  }),
)
const weekHead = computed(() => Array.from({ length: 7 }, (_, i) => fmtWeekdayShort(addDays(mondayOf(first.value), i))))

function level(day: string): number {
  const mk = props.marks[day]
  if (!mk || mk.ghost || mk.n <= 0) return 0
  if (props.metric === 'days') return 3
  return mk.n >= 5 ? 4 : mk.n >= 3 ? 3 : mk.n
}
const focusDay = computed(() => (props.pointer && props.pointer.startsWith(String(props.year)) ? props.pointer : first.value))

function label(day: string): string {
  const mk = props.marks[day]
  const n = mk && !mk.ghost ? mk.n : 0
  const parts = [fmtDay(day, true), n ? t('grItemsCount', { n }) : t('grNoRecordShort')]
  if (mk?.best && !mk.ghost) parts.push(t('bestBadge'))
  if (mk?.ghost) parts.push(t('grFilteredOut'))
  return parts.join(' · ')
}

async function onKey(ev: KeyboardEvent, day: string) {
  const step: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }
  let next: string | null = null
  if (ev.key in step) next = addDays(day, step[ev.key])
  else if (ev.key === 'Home') next = `${day.slice(0, 7)}-01`
  else if (ev.key === 'End') next = toDay(new Date(props.year, Number(day.slice(5, 7)), 0))
  else if (ev.key === 'PageUp' || ev.key === 'PageDown') {
    const m = Number(day.slice(5, 7)) - 1 + (ev.key === 'PageUp' ? -1 : 1)
    next = toDay(new Date(props.year, m, Math.min(Number(day.slice(8)), new Date(props.year, m + 1, 0).getDate())))
  }
  if (!next) return
  ev.preventDefault()
  if (next < first.value) next = first.value
  if (next > last.value) next = last.value
  emit('select', next)
  await nextTick()
  root.value?.querySelector<HTMLButtonElement>(`[data-day="${next}"]`)?.focus()
}
function onClick(day: string) {
  emit('select', day)
  const mk = props.marks[day]
  if (mk && mk.n > 0 && !mk.ghost) emit('open', day)
}
</script>

<template>
  <div ref="root" class="hm" :class="`m-${metric}`">
    <section v-for="mo in months" :key="mo.m" class="hm-month" :aria-label="mo.name">
      <h4 class="hm-title">
        <span>{{ mo.name }}</span><span class="hm-total">{{ mo.total || '' }}</span>
      </h4>
      <div class="hm-week" aria-hidden="true">
        <span v-for="(w, i) in weekHead" :key="i">{{ w }}</span>
      </div>
      <div class="hm-grid" role="group" :aria-label="mo.name">
        <span v-for="k in mo.lead" :key="`b${k}`" class="hm-blank" aria-hidden="true" />
        <button
          v-for="d in mo.days"
          :key="d"
          type="button"
          class="hm-cell"
          :class="[`l${level(d)}`, { best: marks[d]?.best && !marks[d]?.ghost, ghost: marks[d]?.ghost, sel: pointer === d, asof: asOf === d, future: d > asOf }]"
          :data-day="d"
          :tabindex="d === focusDay ? 0 : -1"
          :aria-pressed="pointer === d"
          :aria-label="label(d)"
          @click="onClick(d)"
          @keydown="onKey($event, d)"
        />
      </div>
    </section>
  </div>
</template>

<style scoped>
.hm {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 22px 26px;
}
.hm-month {
  min-width: 0;
}
.hm-title {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 4px;
  font: 500 14px var(--font-serif);
  color: var(--ink-2);
  letter-spacing: 0.04em;
}
.hm-total {
  font: 13px var(--font-num);
  color: var(--ink-3);
}
.hm-week,
.hm-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 3px;
}
.hm-week span {
  font-size: 10.5px;
  color: var(--ink-3);
  text-align: center;
  line-height: 1.6;
}
.hm-cell {
  position: relative;
  aspect-ratio: 1;
  min-width: 0;
  padding: 0;
  border: 1px solid var(--rule);
  border-radius: 3px;
  background: #fffdf8;
  transition: background-color 0.2s, transform 0.12s;
}
.hm-cell:hover {
  border-color: var(--line-strong);
  transform: scale(1.12);
  z-index: 1;
}
.hm-cell:focus-visible {
  z-index: 2;
  outline-offset: 1px;
}
.hm-cell.future {
  background: transparent;
  border-style: dashed;
  border-color: var(--rule);
}
.hm-cell.l1 {
  background: #d9e3d2;
  border-color: #c9d6c0;
}
.hm-cell.l2 {
  background: #aec3a5;
  border-color: #9fb795;
}
.hm-cell.l3 {
  background: #789a77;
  border-color: #6c8e6b;
}
.hm-cell.l4 {
  background: var(--leaf);
  border-color: var(--leaf);
}
.hm-cell.ghost::after {
  content: '';
  position: absolute;
  inset: 35%;
  border-radius: 50%;
  background: var(--line-strong);
}
.hm-cell.best::before {
  content: '';
  position: absolute;
  top: -1px;
  right: 18%;
  width: 28%;
  height: 52%;
  background: var(--seal);
  clip-path: polygon(0 0, 100% 0, 100% 100%, 50% 74%, 0 100%);
}
.hm-cell.asof {
  box-shadow: 0 0 0 1.5px var(--leaf);
}
.hm-cell.sel {
  box-shadow: 0 0 0 2px var(--seal);
  z-index: 1;
}
@media (max-width: 1000px) {
  .hm {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .hm {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px 16px;
  }
}
</style>
