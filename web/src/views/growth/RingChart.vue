<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { fmtMonthName, toDay } from '../../util'
import { dayAt, dayIndex, monthStartIndex, r1, rng, wobbleRing, type DayMark, type GYear } from './model'

/**
 * 成就年轮：最外一圈按真实年份逐日排布 365/366 个位置，缺记的日子保持留白；
 * 内圈是此前每一年的木质年轮，宽度随当年记录日数变化。
 */
const props = withDefaults(
  defineProps<{
    year: number
    days: number
    asOf: string
    marks: Record<string, DayMark>
    years: GYear[]
    pointer?: string | null
    animate?: boolean
    interactive?: boolean
    locked?: boolean
    label: string
  }>(),
  { pointer: null, animate: true, interactive: true, locked: false },
)
const emit = defineEmits<{ (e: 'pointer', day: string): void; (e: 'year', y: number): void }>()

const C = 320
const R = 226
const PITH = 9
const BAND_OUT = R - 28
const rad = (i: number, N: number) => (i / N) * Math.PI * 2 - Math.PI / 2
const polar = (a: number, r: number) => [r1(C + r * Math.cos(a)), r1(C + r * Math.sin(a))] as const

/* ── 内圈：往年年轮 ── */
const bands = computed(() => {
  const list = props.years.filter((y) => y.year <= props.year).sort((a, b) => a.year - b.year)
  if (!list.some((y) => y.year === props.year)) {
    const rd = Object.values(props.marks).filter((m) => m.n > 0 && !m.ghost).length
    list.push({ year: props.year, items: 0, record_days: rd, cumulative_days: 0, stage: 0 })
  }
  const w = list.map((y) => 0.45 + (Math.min(366, y.record_days) / 366) * 1.6)
  const sum = w.reduce((a, b) => a + b, 0)
  let r = PITH
  return list.map((y, i) => {
    const inner = r
    r += ((BAND_OUT - PITH) * w[i]) / sum
    const seed = y.year * 131
    const grain: string[] = []
    const k = Math.floor((r - inner) / 7)
    for (let g = 1; g <= k; g++) grain.push(wobbleRing(C, C, inner + ((r - inner) * g) / (k + 1), 1 + inner * 0.012, seed + g, 60))
    return {
      year: y.year,
      days: y.record_days,
      inner,
      outer: r,
      d: wobbleRing(C, C, r, 1.2 + r * 0.016, seed, 84),
      late: wobbleRing(C, C, r - 2.2, 1.2 + r * 0.016, seed, 84),
      grain,
      current: y.year === props.year,
      i,
    }
  })
})

const rays = computed(() => {
  const rand = rng(props.year * 17 + 3)
  const out: string[] = []
  for (let i = 0; i < 18; i++) {
    const a = rand() * Math.PI * 2
    const r0 = 14 + rand() * 40
    const r2 = BAND_OUT - 4 - rand() * 30
    const bend = (rand() - 0.5) * 0.05
    const [x0, y0] = polar(a, r0)
    const [xm, ym] = polar(a + bend, (r0 + r2) / 2)
    const [x2, y2] = polar(a, r2)
    out.push(`M${x0} ${y0}Q${xm} ${ym} ${x2} ${y2}`)
  }
  return out
})

/* ── 外圈：日 ── */
const N = computed(() => props.days)
const baseline = computed(() => wobbleRing(C, C, R, 0.9, props.year, 96))
const baseline2 = computed(() => wobbleRing(C, C, R + 1.6, 1.1, props.year + 1, 96))

const asOfIdx = computed(() => (props.asOf.slice(0, 4) === String(props.year) ? dayIndex(props.asOf, props.year) : -1))
const futureArc = computed(() => {
  const i = asOfIdx.value
  if (i < 0 || i >= N.value - 1) return ''
  const a0 = rad(i + 1, N.value)
  const a1 = rad(N.value, N.value)
  const [x0, y0] = polar(a0, R)
  const [x1, y1] = polar(a1, R)
  const large = a1 - a0 > Math.PI ? 1 : 0
  return `M${x0} ${y0}A${R} ${R} 0 ${large} 1 ${x1} ${y1}`
})
const past = computed(() => props.asOf.slice(0, 4) > String(props.year))

const months = computed(() =>
  Array.from({ length: 12 }, (_, m) => {
    const i0 = monthStartIndex(props.year, m)
    const i1 = m === 11 ? N.value : monthStartIndex(props.year, m + 1)
    const a = rad(i0, N.value)
    const am = rad((i0 + i1) / 2, N.value)
    const [x1, y1] = polar(a, R - 7)
    const [x2, y2] = polar(a, R + 46)
    const [lx, ly] = polar(am, R + 64)
    return { m, line: `M${x1} ${y1}L${x2} ${y2}`, lx, ly, name: fmtMonthName(toDay(new Date(props.year, m, 1))) }
  }),
)

const dots = computed(() => {
  const out: { day: string; deg: number; n: number; best: boolean; ghost: boolean; delay: number }[] = []
  for (const [day, m] of Object.entries(props.marks)) {
    if (day.slice(0, 4) !== String(props.year) || m.n <= 0) continue
    const i = dayIndex(day, props.year)
    out.push({ day, deg: r1((360 * (i + 0.5)) / N.value), n: Math.min(5, m.n), best: m.best, ghost: !!m.ghost, delay: r1(0.55 + (i / N.value) * 1.3) })
  }
  return out
})
const DOT0 = R + 9
const STEP = 6.4

/* ── 指针：累计角度，跨年末不倒转 ── */
const needleDeg = ref(0)
function aimNeedle() {
  if (!props.pointer || props.pointer.slice(0, 4) !== String(props.year)) return
  const target = (360 * (dayIndex(props.pointer, props.year) + 0.5)) / N.value
  const cur = needleDeg.value
  const base = target + 360 * Math.round((cur - target) / 360)
  needleDeg.value = r1(base)
}
watch(() => [props.pointer, props.year, props.days], aimNeedle, { immediate: true })
const hasPointer = computed(() => !!props.pointer && props.pointer.slice(0, 4) === String(props.year))

/* ── 指针交互：沿外圈点选或拖动，内圈点选年份 ── */
const svg = ref<SVGSVGElement | null>(null)
const hover = ref<number | null>(null)
let dragging = false

function locate(ev: PointerEvent) {
  const box = svg.value!.getBoundingClientRect()
  const k = 640 / box.width
  const x = (ev.clientX - box.left) * k - C
  const y = (ev.clientY - box.top) * k - C
  const r = Math.hypot(x, y)
  let a = Math.atan2(y, x) + Math.PI / 2
  if (a < 0) a += Math.PI * 2
  const i = Math.min(N.value - 1, Math.floor((a / (Math.PI * 2)) * N.value))
  return { r, i }
}
function onDown(ev: PointerEvent) {
  if (!props.interactive || ev.button > 0) return
  const { r, i } = locate(ev)
  if (r >= BAND_OUT - 2 && r <= R + 80) {
    dragging = true
    svg.value!.setPointerCapture(ev.pointerId)
    emit('pointer', dayAt(props.year, i))
  } else if (r < BAND_OUT - 2 && !props.locked) {
    const b = bands.value.find((x) => r >= x.inner && r < x.outer)
    if (b && b.year !== props.year) emit('year', b.year)
  }
}
function onMove(ev: PointerEvent) {
  if (!props.interactive) return
  const { r, i } = locate(ev)
  if (dragging) {
    const d = dayAt(props.year, i)
    if (d !== props.pointer) emit('pointer', d)
    return
  }
  hover.value = ev.pointerType === 'mouse' && r >= BAND_OUT - 2 && r <= R + 80 ? i : null
}
function onUp() {
  dragging = false
}
const hoverDeg = computed(() => (hover.value == null ? 0 : r1((360 * (hover.value + 0.5)) / N.value)))

/* 入场动画结束后撤掉 anim，之后筛选引起的增减不再逐个延迟出现 */
const settled = ref(!props.animate)
let st: number | undefined
onMounted(() => {
  if (!settled.value) st = window.setTimeout(() => (settled.value = true), 2400)
})
onBeforeUnmount(() => clearTimeout(st))
</script>

<template>
  <svg
    ref="svg"
    class="ring"
    :class="{ anim: !settled, motion: animate, interactive, locked }"
    viewBox="0 0 640 640"
    role="img"
    :aria-label="label"
    @pointerdown="onDown"
    @pointermove="onMove"
    @pointerup="onUp"
    @pointercancel="onUp"
    @pointerleave="hover = null"
  >
    <!-- 木质横截面 -->
    <g class="wood" aria-hidden="true">
      <g v-for="b in [...bands].reverse()" :key="b.year" class="band" :class="{ cur: b.current, odd: b.i % 2 === 1 }" :style="{ '--d': `${b.i * 0.12}s` }">
        <path class="band-fill" :d="b.d">
          <title>{{ b.year }} · {{ b.days }}</title>
        </path>
        <path v-for="(g, gi) in b.grain" :key="gi" class="grain" :d="g" />
        <path class="late" :d="b.late" />
        <path class="edge" :d="b.d" pathLength="1" />
      </g>
      <path v-for="(d, i) in rays" :key="`ray${i}`" class="ray" :d="d" />
      <circle class="pith" :cx="C" :cy="C" r="3.6" />
    </g>

    <!-- 月份 -->
    <g class="months" aria-hidden="true">
      <path v-for="m in months" :key="m.m" class="mtick" :d="m.line" />
      <text v-for="m in months" :key="`t${m.m}`" class="mname" :x="m.lx" :y="m.ly" text-anchor="middle" dominant-baseline="central">{{ m.name }}</text>
    </g>

    <!-- 日 -->
    <path class="base" :d="baseline" pathLength="1" aria-hidden="true" />
    <path class="base2" :d="baseline2" aria-hidden="true" />
    <path v-if="futureArc && !past" class="future" :d="futureArc" aria-hidden="true" />

    <g class="days" aria-hidden="true">
      <g v-for="d in dots" :key="d.day" :transform="`rotate(${d.deg} ${C} ${C})`">
        <g class="pop" :class="{ ghost: d.ghost }" :style="{ '--d': `${d.delay}s` }">
          <path class="tick" :d="`M${C} ${C - R + 1}V${C - R - 4}`" />
          <template v-if="d.ghost">
            <circle :cx="C" :cy="C - DOT0" r="1.6" />
          </template>
          <template v-else>
            <circle v-for="k in d.n" :key="k" :cx="C" :cy="C - DOT0 - (k - 1) * STEP" r="1.95" />
            <g v-if="d.best" class="fruit">
              <path :d="`M${C} ${C - DOT0 - (d.n - 1) * STEP - 2}V${C - DOT0 - (d.n - 1) * STEP - 6}`" />
              <circle :cx="C" :cy="C - DOT0 - (d.n - 1) * STEP - 9.4" r="3.4" />
            </g>
          </template>
        </g>
      </g>
    </g>

    <!-- 截至日 -->
    <g v-if="asOfIdx >= 0" class="asof" aria-hidden="true" :transform="`rotate(${(360 * (asOfIdx + 0.5)) / days} ${C} ${C})`">
      <path :d="`M${C} ${C - R + 6}l-4.2 -7.4h8.4Z`" />
    </g>

    <!-- 悬停与日期指针 -->
    <g v-if="hover !== null" class="ghost-needle" aria-hidden="true" :transform="`rotate(${hoverDeg} ${C} ${C})`">
      <path :d="`M${C} ${C - R + 18}V${C - R - 44}`" />
    </g>
    <g v-if="hasPointer" class="needle" aria-hidden="true" :style="{ transform: `rotate(${needleDeg}deg)` }">
      <path class="n-line" :d="`M${C} ${C - R + 22}V${C - R - 46}`" />
      <circle class="n-knob" :cx="C" :cy="C - R" r="3.2" />
      <path class="n-tab" :d="`M${C - 5} ${C - R - 62}h10v13l-5 -3.6l-5 3.6Z`" />
    </g>
  </svg>
</template>

<style scoped>
.ring {
  width: 100%;
  height: auto;
  overflow: visible;
  user-select: none;
  -webkit-user-select: none;
}
.ring.interactive {
  cursor: crosshair;
  touch-action: pan-y;
}

.band-fill {
  fill: #efe5cf;
}
.band.odd .band-fill {
  fill: #ebdfc5;
}
.band.cur .band-fill {
  fill: #e9ead6;
}
.interactive:not(.locked) .band:not(.cur) .band-fill {
  cursor: pointer;
}
.interactive:not(.locked) .band:not(.cur):hover .band-fill {
  fill: #e4ddc4;
}
.grain {
  fill: none;
  stroke: #b9a47c;
  stroke-width: 0.45;
  opacity: 0.45;
}
.late {
  fill: none;
  stroke: #a38b63;
  stroke-width: 0.6;
  opacity: 0.55;
}
.edge {
  fill: none;
  stroke: #7d6849;
  stroke-width: 1.15;
  opacity: 0.85;
}
.band.cur .edge {
  stroke: var(--leaf);
  opacity: 0.7;
}
.ray {
  fill: none;
  stroke: #b59f78;
  stroke-width: 0.5;
  opacity: 0.4;
}
.pith {
  fill: #9a8462;
}

.mtick {
  stroke: var(--line-strong);
  stroke-width: 0.8;
}
.mname {
  font: 13px var(--font-serif);
  fill: var(--ink-2);
  letter-spacing: 0.04em;
}
.base {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 0.95;
}
.base2 {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 0.5;
  opacity: 0.35;
}
.future {
  fill: none;
  stroke: var(--paper);
  stroke-width: 3.4;
  stroke-dasharray: 1.5 4;
}

.pop .tick {
  stroke: var(--leaf-2);
  stroke-width: 1;
}
.pop circle {
  fill: var(--leaf);
}
.pop.ghost circle {
  fill: var(--line-strong);
}
.pop.ghost .tick {
  stroke: var(--line);
}
.fruit path {
  stroke: var(--ink-3);
  stroke-width: 0.8;
}
.fruit circle {
  fill: var(--seal);
}
.asof path {
  fill: var(--leaf);
}
.ghost-needle path {
  stroke: var(--ink-3);
  stroke-width: 0.8;
  stroke-dasharray: 2 3;
}
.needle {
  transform-box: view-box;
  transform-origin: 320px 320px;
  transition: transform 0.38s var(--ease);
}
.n-line {
  stroke: var(--seal);
  stroke-width: 1.3;
}
.n-knob {
  fill: var(--paper);
  stroke: var(--seal);
  stroke-width: 1.3;
}
.n-tab {
  fill: var(--seal);
}

/* ── 年轮绘制：由内向外描线，再沿一年顺序冒出记录 ── */
.anim .edge,
.anim .base {
  stroke-dasharray: 1;
  animation: rc-draw 1.1s var(--ease) both;
  animation-delay: var(--d, 0.3s);
}
.anim .band-fill,
.anim .grain,
.anim .late {
  animation: rc-fade 0.8s ease both;
  animation-delay: var(--d, 0s);
}
.anim .ray,
.anim .months {
  animation: rc-fade 1s ease both 0.6s;
}
.anim .pop {
  animation: rc-pop 0.45s var(--ease) both;
  animation-delay: var(--d);
}
.anim .needle {
  animation: rc-fade 0.5s ease both 1.9s;
}
@keyframes rc-draw {
  from {
    stroke-dashoffset: 1;
  }
  to {
    stroke-dashoffset: 0;
  }
}
@keyframes rc-fade {
  from {
    opacity: 0;
  }
}
@keyframes rc-pop {
  from {
    opacity: 0;
    transform: translateY(5px);
  }
}
/* 手机上整图缩到约一半，月份名按视框单位放大，保持约 10px 可读 */
@media (max-width: 760px) {
  .mname {
    font-size: 20px;
  }
}
/* animate 由调用方按动效偏好（含回放局部放行）给出；为真时不再按应用内减少动效压掉 */
:root.motion-reduced .ring:not(.motion) * {
  animation: none !important;
  transition: none !important;
}
</style>
