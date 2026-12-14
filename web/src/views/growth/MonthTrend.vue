<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { t } from '../../i18n'
import { fmtMonthName, toDay } from '../../util'
import { leafD, openPath, r1, type Metric, type Pt } from './model'

/** 月度趋势：每月一株茎，高度为当月数值；细线连起各月顶端 */
const props = defineProps<{
  year: number
  months: { month: number; items: number; record_days: number }[]
  metric: Metric
  upto: number
  active: number | null
}>()
const emit = defineEmits<{ (e: 'pick', month: number): void }>()

const box = ref<HTMLElement | null>(null)
const w = ref(640)
let ro: ResizeObserver | null = null
onMounted(() => {
  if (!box.value) return
  w.value = box.value.clientWidth || 640
  ro = new ResizeObserver((es) => {
    const nw = Math.round(es[0].contentRect.width)
    if (nw && nw !== w.value) w.value = nw
  })
  ro.observe(box.value)
})
onBeforeUnmount(() => ro?.disconnect())

const H = 190
const Y0 = 162
const TOP = 34

const vals = computed(() =>
  Array.from({ length: 12 }, (_, i) => {
    const m = props.months.find((x) => x.month === i + 1)
    return m ? (props.metric === 'items' ? m.items : m.record_days) : 0
  }),
)
const max = computed(() => Math.max(1, ...vals.value))
const stems = computed(() => {
  const cw = w.value / 12
  return vals.value.map((v, i) => {
    const x = cw * (i + 0.5)
    const h = (v / max.value) * (Y0 - TOP)
    const lean = ((i % 3) - 1) * 3
    const top: Pt = [x + lean * 0.5, Y0 - h]
    const d = `M${r1(x)} ${Y0}Q${r1(x + lean)} ${r1(Y0 - h / 2)} ${r1(top[0])} ${r1(top[1])}`
    const ly = Y0 - h * 0.5
    return { i, v, x: r1(x), h, d, top, ly: r1(ly), lx: r1(x + lean * 0.75), future: i > props.upto }
  })
})
const curve = computed(() => openPath(stems.value.filter((s) => !s.future).map((s) => s.top)))
const ground = computed(() => `M0 ${Y0}H${w.value}`)
const name = (i: number) => fmtMonthName(toDay(new Date(props.year, i, 1)))
const unit = (v: number) => (props.metric === 'items' ? t('grItemsCount', { n: v }) : t('grDaysCount', { n: v }))
</script>

<template>
  <div ref="box" class="mt">
    <div class="mt-plot">
      <svg :key="`${metric}${year}`" class="mt-svg" :viewBox="`0 0 ${w} ${H}`" :height="H" aria-hidden="true">
        <path class="ground" :d="ground" />
        <path class="curve" :d="curve" pathLength="1" />
        <g v-for="s in stems" :key="s.i" class="stem" :class="{ on: active === s.i + 1, future: s.future }" :style="{ '--d': `${s.i * 0.05}s` }">
          <template v-if="s.v > 0">
            <path class="stalk" :d="s.d" pathLength="1" />
            <g v-if="s.h > 26" :transform="`translate(${s.lx} ${s.ly}) rotate(-38)`"><path class="lf" :d="leafD(11, 4)" /></g>
            <g v-if="s.h > 26" :transform="`translate(${s.lx} ${s.ly + 6}) rotate(-148)`"><path class="lf" :d="leafD(10, 3.6)" /></g>
            <circle class="head" :cx="s.top[0]" :cy="s.top[1]" r="3.6" />
            <text class="val" :x="s.top[0]" :y="s.top[1] - 10" text-anchor="middle">{{ s.v }}</text>
          </template>
          <ellipse v-else class="seed" :cx="s.x" :cy="Y0 - 2" rx="2.6" ry="1.8" />
        </g>
      </svg>
      <div class="mt-cols">
        <button
          v-for="s in stems"
          :key="s.i"
          type="button"
          class="mt-col"
          :aria-pressed="active === s.i + 1"
          :aria-label="`${name(s.i)} · ${unit(s.v)}`"
          @click="emit('pick', s.i + 1)"
        />
      </div>
    </div>
    <div class="mt-labels" aria-hidden="true">
      <span v-for="s in stems" :key="s.i" :class="{ on: active === s.i + 1 }">{{ name(s.i) }}</span>
    </div>
  </div>
</template>

<style scoped>
.mt {
  min-width: 0;
}
.mt-plot {
  position: relative;
}
.mt-svg {
  width: 100%;
  overflow: visible;
}
.ground {
  stroke: var(--ink-3);
  stroke-width: 0.9;
  opacity: 0.6;
}
.curve {
  fill: none;
  stroke: var(--ochre);
  stroke-width: 1;
  stroke-dasharray: 1;
  opacity: 0.55;
}
.stalk {
  fill: none;
  stroke: var(--leaf);
  stroke-width: 1.4;
  stroke-linecap: round;
  stroke-dasharray: 1;
}
.lf {
  fill: rgba(87, 117, 88, 0.45);
  stroke: var(--leaf);
  stroke-width: 0.6;
}
.head {
  fill: var(--leaf-2);
}
.val {
  font: 12px var(--font-num);
  fill: var(--ink-2);
}
.seed {
  fill: var(--line-strong);
}
.stem.future {
  opacity: 0.35;
}
.stem.on .stalk {
  stroke: var(--seal);
}
.stem.on .head {
  fill: var(--seal);
}
.stem.on .val {
  fill: var(--seal-ink);
  font-weight: 600;
}
.mt-cols {
  position: absolute;
  inset: 0;
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
}
.mt-col {
  border: 0;
  border-radius: 6px;
  background: transparent;
  transition: background-color 0.15s;
}
.mt-col:hover,
.mt-col[aria-pressed='true'] {
  background: rgba(226, 233, 217, 0.45);
}
.mt-col:focus-visible {
  outline-offset: -2px;
}
.mt-labels {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  margin-top: 4px;
  text-align: center;
  font-size: 12px;
  color: var(--ink-3);
}
.mt-labels span {
  overflow: hidden;
  white-space: nowrap;
}
.mt-labels .on {
  color: var(--seal-ink);
}

.stalk {
  animation: mt-draw 0.8s var(--ease) both;
  animation-delay: var(--d);
}
.curve {
  animation: mt-draw 1.2s ease both 0.6s;
}
.lf,
.head,
.val {
  animation: mt-fade 0.5s ease both;
  animation-delay: calc(var(--d) + 0.55s);
}
@keyframes mt-draw {
  from {
    stroke-dashoffset: 1;
  }
  to {
    stroke-dashoffset: 0;
  }
}
@keyframes mt-fade {
  from {
    opacity: 0;
  }
}
:root.motion-reduced .mt-svg * {
  animation: none !important;
}
@media (max-width: 640px) {
  .mt-labels {
    font-size: 10.5px;
  }
  .val {
    font-size: 10px;
  }
}
</style>
