<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ChevronLeft, ChevronRight } from 'lucide-vue-next'
import { t } from '../i18n'
import { addDays, fmtDay, fmtMonth, fmtWeekdayShort, mondayOf, parseDay, toDay } from '../util'

const props = defineProps<{
  month: string // YYYY-MM
  marks: Record<string, { n: number; best: boolean }>
  selected: string | null
  today: string
}>()
const emit = defineEmits<{ (e: 'update:month', v: string): void; (e: 'select', v: string): void }>()

const grid = ref<HTMLElement | null>(null)

const cells = computed(() => {
  const first = `${props.month}-01`
  const start = mondayOf(first)
  const d = parseDay(first)
  d.setMonth(d.getMonth() + 1)
  d.setDate(0)
  const last = toDay(d)
  const out: { day: string; inMonth: boolean }[] = []
  let cur = start
  while (cur <= last || out.length % 7 !== 0) {
    out.push({ day: cur, inMonth: cur.slice(0, 7) === props.month })
    cur = addDays(cur, 1)
  }
  return out
})

const weekHead = computed(() => cells.value.slice(0, 7).map((c) => fmtWeekdayShort(c.day)))

function monthOffset(ym: string, n: number): string {
  const d = parseDay(`${ym}-01`)
  d.setMonth(d.getMonth() + n)
  return toDay(d).slice(0, 7)
}

/** 指定月份里的同一“日”，超出则钳制到该月最后一天（10-31 → 09-30） */
function dayInMonth(ym: string, dom: number): string {
  const d = parseDay(`${ym}-01`)
  d.setMonth(d.getMonth() + 1)
  d.setDate(0)
  return `${ym}-${String(Math.min(dom, d.getDate())).padStart(2, '0')}`
}

/* 翻月时选中日跟着走，标题与下方当日列表保持一致；焦点留在翻月按钮上 */
function shiftMonth(n: number) {
  const ym = monthOffset(props.month, n)
  emit('update:month', ym)
  emit('select', dayInMonth(ym, Number((props.selected ?? focusDay.value).slice(8))))
}

const focusDay = computed(() => {
  if (props.selected && props.selected.slice(0, 7) === props.month) return props.selected
  if (props.today.slice(0, 7) === props.month) return props.today
  return `${props.month}-01`
})

async function onKey(ev: KeyboardEvent, day: string) {
  const step: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }
  let next: string | null = null
  if (ev.key in step) next = addDays(day, step[ev.key])
  else if (ev.key === 'Home') next = mondayOf(day)
  else if (ev.key === 'End') next = addDays(mondayOf(day), 6)
  else if (ev.key === 'PageUp' || ev.key === 'PageDown') {
    next = dayInMonth(monthOffset(day.slice(0, 7), ev.key === 'PageUp' ? -1 : 1), Number(day.slice(8)))
  }
  if (!next) return
  ev.preventDefault()
  if (next.slice(0, 7) !== props.month) emit('update:month', next.slice(0, 7))
  emit('select', next)
  await nextTick()
  grid.value?.querySelector<HTMLButtonElement>(`[data-day="${next}"]`)?.focus({ preventScroll: true })
}
</script>

<template>
  <div class="cal">
    <div class="cal-head">
      <button type="button" class="btn-icon" :aria-label="t('prevMonth')" @click="shiftMonth(-1)">
        <ChevronLeft :size="18" aria-hidden="true" />
      </button>
      <h3 class="cal-title" aria-live="polite">{{ fmtMonth(month) }}</h3>
      <button type="button" class="btn-icon" :aria-label="t('nextMonth')" @click="shiftMonth(1)">
        <ChevronRight :size="18" aria-hidden="true" />
      </button>
    </div>
    <div class="cal-week" aria-hidden="true">
      <span v-for="(w, i) in weekHead" :key="i">{{ w }}</span>
    </div>
    <div ref="grid" class="cal-grid" role="group" :aria-label="fmtMonth(month)">
      <button
        v-for="c in cells"
        :key="c.day"
        type="button"
        class="cal-cell"
        :class="{
          out: !c.inMonth,
          has: marks[c.day]?.n,
          sel: selected === c.day,
          today: today === c.day,
          future: c.day > today,
        }"
        :data-day="c.day"
        :tabindex="c.day === focusDay ? 0 : -1"
        :aria-pressed="selected === c.day"
        :aria-label="`${fmtDay(c.day, true)}${marks[c.day]?.n ? ` · ${marks[c.day].n}` : ''}${marks[c.day]?.best ? ` · ${t('bestBadge')}` : ''}`"
        @click="emit('select', c.day)"
        @keydown="onKey($event, c.day)"
      >
        <span class="num">{{ Number(c.day.slice(8)) }}</span>
        <span v-if="marks[c.day]?.n" class="dots" aria-hidden="true">
          <i v-for="k in Math.min(marks[c.day].n, 4)" :key="k" />
        </span>
        <span v-if="marks[c.day]?.best" class="mini-ribbon" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.cal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.cal-title {
  font-family: var(--font-serif);
  font-size: 18px;
  letter-spacing: 0.06em;
}
.cal-week,
.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
}
.cal-week span {
  padding: 4px 0 8px;
  text-align: center;
  font-size: 12px;
  color: var(--ink-3);
}
.cal-grid {
  border-top: 1px solid var(--rule);
  border-left: 1px solid var(--rule);
}
.cal-cell {
  position: relative;
  display: grid;
  align-content: space-between;
  justify-items: start;
  min-height: 74px;
  padding: 7px 8px 8px;
  border: 0;
  border-right: 1px solid var(--rule);
  border-bottom: 1px solid var(--rule);
  background: var(--paper);
  text-align: left;
  transition: background-color 0.15s;
}
.cal-cell:hover {
  background: var(--paper-2);
}
.cal-cell:focus-visible {
  outline-offset: -2px;
  z-index: 1;
}
.cal-cell.out {
  background: transparent;
}
.cal-cell.out .num {
  color: #a59c8c;
}
.cal-cell.future .num {
  color: #a59c8c;
}
.num {
  font: 500 15px/1 var(--font-num);
  color: var(--ink-2);
}
.cal-cell.has .num {
  color: var(--ink);
  font-weight: 700;
}
.cal-cell.today .num {
  display: inline-grid;
  place-items: center;
  min-width: 24px;
  height: 24px;
  margin: -4px 0 0 -4px;
  border-radius: 50%;
  border: 1.5px solid var(--leaf);
  color: var(--leaf);
}
.cal-cell.sel {
  background: var(--leaf-soft);
  box-shadow: inset 0 0 0 1.5px var(--leaf);
}
.dots {
  display: flex;
  gap: 3px;
}
.dots i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--leaf-2);
}
.mini-ribbon {
  position: absolute;
  top: -1px;
  right: 9px;
  width: 8px;
  height: 18px;
  background: var(--seal);
  clip-path: polygon(0 0, 100% 0, 100% 100%, 50% 76%, 0 100%);
}
@media (max-width: 760px) {
  .cal-cell {
    min-height: 52px;
    padding: 5px;
  }
  .dots i {
    width: 5px;
    height: 5px;
  }
}
</style>
