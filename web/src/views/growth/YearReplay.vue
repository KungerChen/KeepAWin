<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight, CircleDot, List, LoaderCircle, Pause, Play, RotateCcw, X } from 'lucide-vue-next'
import { t } from '../../i18n'
import { excerpt, fmtDay, fmtMonth, fmtRange, toDay } from '../../util'
import RingChart from './RingChart.vue'
import { dayMarks, projectStages, titleOf, type GFact, type Growth, type Pick } from './model'

/**
 * 年度回放：数字 → 关键日 → 项目阶段 → 代表月 → 回到年轮。
 * 播放计时用 JS 记录已播时长，进度条只是同步的 CSS 动画；查看证据时暂停，关闭后回到原进度。
 */
const props = defineProps<{
  open: boolean
  data: Growth
  locked: boolean
  loading: boolean
  suspended: boolean
  reduced: boolean
}>()
const emit = defineEmits<{
  (e: 'close', toRing: boolean): void
  (e: 'year', y: number): void
  (e: 'evidence', p: Pick): void
}>()

type SceneId = 'numbers' | 'days' | 'projects' | 'month' | 'ring' | 'empty'
const DUR: Record<SceneId, number> = { numbers: 7000, days: 10000, projects: 9000, month: 8500, ring: 9000, empty: 6000 }

const d = computed(() => props.data)
const facts = computed(() => d.value.facts)

/* ── 场景素材（全部来自所选年的真实事实） ── */
const keyDays = computed(() => {
  const best = facts.value.filter((f) => f.best).sort((a, b) => a.day.localeCompare(b.day))
  let picked: GFact[]
  if (best.length) {
    const n = Math.min(4, best.length)
    picked = Array.from({ length: n }, (_, i) => best[Math.round((i * (best.length - 1)) / Math.max(1, n - 1))])
    picked = [...new Map(picked.map((f) => [f.entry_id, f])).values()]
  } else {
    const per = new Map<string, GFact[]>()
    for (const f of facts.value) per.set(f.day, [...(per.get(f.day) ?? []), f])
    picked = [...per.values()]
      .sort((a, b) => b.length - a.length || a[0].day.localeCompare(b[0].day))
      .slice(0, 3)
      .map((g) => g[0])
      .sort((a, b) => a.day.localeCompare(b.day))
  }
  return picked.map((f) => ({ f, n: facts.value.filter((x) => x.day === f.day).length }))
})
/** 独立短标题：与原文相同、或只是原文开头（含截断省略号）时视为没有标题，只显示一次原文 */
const norm = (s: string) => s.replace(/\s+/g, ' ').trim()
function ownTitle(f: GFact): string {
  const ti = norm(titleOf(f)).replace(/(…|\.{3})$/, '').trim()
  return ti && !norm(f.text || '').startsWith(ti) ? titleOf(f) : ''
}
const KD_PEEK = 90
const kdLong = (f: GFact) => Array.from((f.text || '').trim()).length > KD_PEEK
/** 展开长原文时暂停，读完用「继续」接着播 */
const kdOpen = ref<string | null>(null)
function kdToggle(id: string) {
  kdOpen.value = kdOpen.value === id ? null : id
  if (kdOpen.value) pause()
}

const projects = computed(() =>
  [...d.value.projects]
    .sort((a, b) => b.days - a.days || b.span_days - a.span_days)
    .slice(0, 3)
    .map((p) => ({ p, stages: projectStages(facts.value, String(p.id)) })),
)

const repMonth = computed(() => {
  const ms = [...d.value.months].filter((m) => m.record_days > 0).sort((a, b) => b.record_days - a.record_days || b.items - a.items)
  const m = ms[0]
  if (!m) return null
  const prefix = `${d.value.year}-${String(m.month).padStart(2, '0')}`
  const inMonth = facts.value.filter((f) => f.day.startsWith(prefix)).sort((a, b) => a.day.localeCompare(b.day))
  const quote = inMonth.find((f) => f.best) ?? inMonth[0] ?? null
  const marks = dayMarks(inMonth, null)
  const first = new Date(d.value.year, m.month - 1, 1)
  const last = new Date(d.value.year, m.month, 0).getDate()
  const cells = Array.from({ length: last }, (_, i) => toDay(new Date(d.value.year, m.month - 1, i + 1)))
  return { m, prefix, quote, marks, cells, lead: (first.getDay() + 6) % 7 }
})

const marks = computed(() => dayMarks(facts.value, null))

const scenes = computed<SceneId[]>(() => {
  if (!facts.value.length) return ['empty']
  const s: SceneId[] = ['numbers']
  if (keyDays.value.length) s.push('days')
  if (projects.value.length) s.push('projects')
  if (repMonth.value) s.push('month')
  s.push('ring')
  return s
})

/* ── 计时 ── */
const idx = ref(0)
const playing = ref(false)
const elapsed = ref(0)
const runKey = ref(0)
const ended = ref(false)
const staticMode = ref(false)
/** 本轮回放中用户明确点了「逐幕播放」：只在这一轮局部放行动效，切静态或关闭即撤销 */
const chosen = ref(false)
const still = computed(() => props.reduced && !chosen.value)
let runStart = 0
let timer: number | undefined
let resumeAfter = false

const scene = computed<SceneId>(() => scenes.value[Math.min(idx.value, scenes.value.length - 1)])
const dur = computed(() => DUR[scene.value])

function arm() {
  clearTimeout(timer)
  runStart = performance.now()
  timer = window.setTimeout(advance, Math.max(0, dur.value - elapsed.value))
}
function play() {
  if (playing.value || staticMode.value) return
  if (ended.value) return restart(true)
  playing.value = true
  arm()
}
function pause() {
  if (!playing.value) return
  elapsed.value = Math.min(dur.value, elapsed.value + performance.now() - runStart)
  playing.value = false
  clearTimeout(timer)
}
const toggle = () => (playing.value ? pause() : play())
function goTo(i: number) {
  clearTimeout(timer)
  idx.value = Math.max(0, Math.min(scenes.value.length - 1, i))
  kdOpen.value = null
  elapsed.value = 0
  ended.value = false
  runKey.value++
  startCount()
  if (playing.value) arm()
}
function advance() {
  if (idx.value < scenes.value.length - 1) return goTo(idx.value + 1)
  elapsed.value = dur.value
  playing.value = false
  ended.value = true
}
function restart(autoplay = playing.value) {
  playing.value = autoplay && !staticMode.value
  goTo(0)
}
function setStatic(v: boolean) {
  if (!v) {
    // 明确选择逐幕播放：已在播放则不打断；否则从当前幕立即开始
    chosen.value = true
    if (!staticMode.value) return play()
    staticMode.value = false
    playing.value = true
    goTo(idx.value)
    // 底部按钮随静态页脚一起被替换时，把焦点交给新的播放 / 暂停按钮
    nextTick(() => {
      if (!dlg.value?.contains(document.activeElement)) playBtn.value?.focus()
    })
    return
  }
  pause()
  chosen.value = false
  staticMode.value = true
  cancelAnimationFrame(raf)
  k.value = 1
}

/* ── 数字逐渐长出来 ── */
const k = ref(1)
let raf = 0
function startCount() {
  cancelAnimationFrame(raf)
  if (still.value || staticMode.value || scene.value !== 'numbers') return void (k.value = 1)
  const t0 = performance.now()
  k.value = 0
  const step = (now: number) => {
    const x = Math.min(1, (now - t0) / 1300)
    k.value = 1 - (1 - x) ** 3
    if (x < 1) raf = requestAnimationFrame(step)
  }
  raf = requestAnimationFrame(step)
}
const num = (v: number) => Math.round((Number(v) || 0) * k.value)

/* ── 打开 / 关闭 ── */
const dlg = ref<HTMLDialogElement | null>(null)
const playBtn = ref<HTMLButtonElement | null>(null)
watch(
  () => props.open,
  async (o) => {
    await nextTick()
    const el = dlg.value
    if (!el) return
    if (o && !el.open) {
      el.showModal()
      chosen.value = false
      staticMode.value = props.reduced
      playing.value = !props.reduced
      ended.value = false
      goTo(0)
      await nextTick()
      playBtn.value?.focus()
    } else if (!o && el.open) {
      pause()
      cancelAnimationFrame(raf)
      chosen.value = false
      el.close()
    }
  },
  { immediate: true },
)
/* 播放中用户改为减少动效（如另一标签页的设置）：未明确选择逐幕播放的默认播放转为静态 */
watch(
  () => props.reduced,
  (r) => {
    if (r && props.open && !chosen.value && !staticMode.value) setStatic(true)
  },
)
function onCancel(ev: Event) {
  ev.preventDefault()
  emit('close', false)
}

/* 换年：重新从第一幕开始，保持播放状态 */
watch(
  () => [d.value.year, d.value.as_of, d.value.facts.length],
  () => {
    if (props.open) goTo(0)
  },
)
/* 查看证据时暂停，回来后接着播 */
watch(
  () => props.suspended || props.loading,
  (s) => {
    if (s) {
      resumeAfter = playing.value
      pause()
    } else if (resumeAfter) {
      resumeAfter = false
      play()
    }
  },
)

function onKey(ev: KeyboardEvent) {
  const tag = (ev.target as HTMLElement)?.tagName
  if (tag === 'SELECT' || tag === 'INPUT') return
  if (ev.key === ' ' && tag !== 'BUTTON') {
    ev.preventDefault()
    toggle()
  } else if (ev.key === 'ArrowRight' && !staticMode.value) {
    ev.preventDefault()
    goTo(idx.value + 1)
  } else if (ev.key === 'ArrowLeft' && !staticMode.value) {
    ev.preventDefault()
    goTo(idx.value - 1)
  } else if (ev.key === 'Home' && !staticMode.value) {
    ev.preventDefault()
    restart()
  }
}

function evidence(p: Pick) {
  emit('evidence', p)
}
onBeforeUnmount(() => {
  clearTimeout(timer)
  cancelAnimationFrame(raf)
})

const yearOptions = computed(() => {
  const ys = d.value.years.filter((y) => y.items > 0 || y.year === d.value.year).map((y) => y.year)
  if (!ys.includes(d.value.year)) ys.push(d.value.year)
  return ys.sort((a, b) => b - a)
})
const stageName = computed(() => t(`grStage${d.value.stage}`))
const visible = computed(() => (staticMode.value ? scenes.value : [scene.value]))
const sceneTitle = (s: SceneId) => t(`grRpScene_${s}`)
const fillStyle = computed(() => ({
  animationDuration: `${dur.value}ms`,
  animationDelay: `-${Math.round(elapsed.value)}ms`,
  animationPlayState: playing.value ? 'running' : 'paused',
}))
</script>

<template>
  <dialog ref="dlg" class="rp" :class="{ 'motion-local': !still }" :aria-label="t('grRpTitle')" @cancel="onCancel" @keydown="onKey">
    <template v-if="open">
      <header class="rp-top">
        <div class="rp-id">
          <span class="rp-kicker">{{ t('grRpTitle') }}</span>
          <label class="rp-year">
            <span class="sr-only">{{ t('grRpYear') }}</span>
            <select class="select" :value="d.year" :disabled="locked || loading" @change="emit('year', Number(($event.target as HTMLSelectElement).value))">
              <option v-for="y in yearOptions" :key="y" :value="y">{{ y }}</option>
            </select>
          </label>
          <LoaderCircle v-if="loading" :size="16" class="spin muted" :aria-label="t('loading')" />
        </div>
        <div class="rp-mode seg" role="group" :aria-label="t('grRpModeLabel')">
          <button type="button" :aria-pressed="!staticMode" @click="setStatic(false)"><CircleDot :size="14" aria-hidden="true" />{{ t('grRpPlayMode') }}</button>
          <button type="button" :aria-pressed="staticMode" @click="setStatic(true)"><List :size="14" aria-hidden="true" />{{ t('grRpStatic') }}</button>
        </div>
        <button type="button" class="btn-icon" :aria-label="t('close')" :title="t('close')" @click="emit('close', false)"><X :size="19" aria-hidden="true" /></button>
      </header>

      <nav v-if="!staticMode" class="rp-bar" :aria-label="t('grRpProgress')">
        <button
          v-for="(s, i) in scenes"
          :key="s"
          type="button"
          class="rp-seg"
          :class="{ done: i < idx || (i === idx && ended), cur: i === idx && !ended }"
          :aria-current="i === idx ? 'step' : undefined"
          :aria-label="`${i + 1} / ${scenes.length} · ${sceneTitle(s)}`"
          @click="goTo(i)"
        >
          <span v-if="i === idx && !ended && !still" :key="runKey" class="rp-fill" :style="fillStyle" />
        </button>
      </nav>

      <main class="rp-stage" :class="{ static: staticMode }" aria-live="polite">
        <section v-for="s in visible" :key="`${s}${staticMode ? '' : runKey}`" class="sc" :class="`sc-${s}`" :aria-label="sceneTitle(s)">
          <p class="sc-kicker">{{ sceneTitle(s) }}</p>

          <!-- 数字 -->
          <template v-if="s === 'numbers'">
            <h2 class="sc-lead">{{ t('grRpNumbersLead', { year: d.year }) }}</h2>
            <dl class="nums">
              <div class="num-main">
                <dt>{{ t('recordDays') }}</dt>
                <dd><b>{{ num(d.stats.record_days) }}</b><small>/ {{ d.days_in_year }}</small></dd>
              </div>
              <div>
                <dt>{{ t('statItems') }}</dt>
                <dd><b>{{ num(d.stats.items) }}</b></dd>
              </div>
              <div>
                <dt>{{ t('statLongestStreak') }}</dt>
                <dd><b>{{ num(d.stats.longest_streak) }}</b></dd>
              </div>
              <div>
                <dt>{{ t('statBest') }}</dt>
                <dd><b class="seal">{{ num(d.stats.best) }}</b></dd>
              </div>
            </dl>
            <p class="sc-note">{{ t('grRpCumulative', { n: d.cumulative_days, stage: stageName }) }}</p>
          </template>

          <!-- 关键日 -->
          <template v-else-if="s === 'days'">
            <h2 class="sc-lead">{{ t(keyDays.some((x) => x.f.best) ? 'grRpDaysLeadBest' : 'grRpDaysLeadBusy') }}</h2>
            <ol class="kd">
              <li v-for="(x, i) in keyDays" :key="x.f.entry_id" :style="{ '--i': i }">
                <span class="kd-date">{{ fmtDay(x.f.day) }}</span>
                <span v-if="ownTitle(x.f)" class="kd-title">{{ ownTitle(x.f) }}</span>
                <!-- 文字与按钮之间不留模板空白，避免 pre-wrap 下多出空格 -->
                <span class="kd-text" :class="{ 'kd-solo': !ownTitle(x.f), 'kd-full': kdOpen === x.f.entry_id }"
                  >{{ kdOpen === x.f.entry_id ? x.f.text.trim() : excerpt(x.f.text, KD_PEEK)
                  }}<button
                    v-if="kdLong(x.f)"
                    type="button"
                    class="link-btn kd-more"
                    :aria-expanded="kdOpen === x.f.entry_id"
                    @click="kdToggle(x.f.entry_id)"
                  >{{ t(kdOpen === x.f.entry_id ? 'collapse' : 'expand') }}</button></span
                >
                <button type="button" class="link-btn kd-ev" @click="evidence({ kind: 'day', key: x.f.day })">
                  {{ t('grRpEvidence') }}<template v-if="x.n > 1"> · {{ t('grItemsCount', { n: x.n }) }}</template>
                </button>
              </li>
            </ol>
          </template>

          <!-- 项目阶段 -->
          <template v-else-if="s === 'projects'">
            <h2 class="sc-lead">{{ t('grRpProjectsLead') }}</h2>
            <ul class="pj">
              <li v-for="(x, i) in projects" :key="String(x.p.id)" :style="{ '--i': i }">
                <div class="pj-head">
                  <span class="pj-name">{{ x.p.name }}</span>
                  <span class="pj-range">{{ fmtRange(x.p.start, x.p.end) }} · {{ t('grDaysCount', { n: x.p.days }) }}</span>
                </div>
                <ol v-if="x.stages.length" class="pj-stages">
                  <li v-for="(st, j) in x.stages" :key="j" :class="{ stale: st.stale }" :style="{ '--j': j }">
                    <i aria-hidden="true" /><span class="pj-st">{{ st.stage }}</span><span class="pj-day">{{ fmtDay(st.day) }}</span>
                  </li>
                </ol>
                <button type="button" class="link-btn" @click="evidence({ kind: 'project', key: String(x.p.id) })">{{ t('grRpEvidence') }}</button>
              </li>
            </ul>
          </template>

          <!-- 代表月 -->
          <template v-else-if="s === 'month' && repMonth">
            <h2 class="sc-lead">{{ t('grRpMonthLead', { month: fmtMonth(repMonth.prefix), days: repMonth.m.record_days, items: repMonth.m.items }) }}</h2>
            <div class="mo">
              <div class="mo-cal" aria-hidden="true">
                <span v-for="b in repMonth.lead" :key="`b${b}`" />
                <span
                  v-for="(c, i) in repMonth.cells"
                  :key="c"
                  class="mo-c"
                  :class="{ has: repMonth.marks[c]?.n, best: repMonth.marks[c]?.best }"
                  :style="{ '--i': i }"
                />
              </div>
              <figure v-if="repMonth.quote" class="mo-q">
                <blockquote>{{ excerpt(repMonth.quote.text, 140) }}</blockquote>
                <figcaption>
                  {{ fmtDay(repMonth.quote.day) }}
                  <button type="button" class="link-btn" @click="evidence({ kind: 'day', key: repMonth.quote.day })">{{ t('grRpEvidence') }}</button>
                  <button type="button" class="link-btn" @click="evidence({ kind: 'month', key: String(repMonth.m.month) })">{{ t('grRpWholeMonth') }}</button>
                </figcaption>
              </figure>
            </div>
          </template>

          <!-- 回到年轮 -->
          <template v-else-if="s === 'ring'">
            <h2 class="sc-lead">{{ t('grRpRingLead', { year: d.year, days: d.stats.record_days }) }}</h2>
            <div class="rg">
              <RingChart
                :year="d.year"
                :days="d.days_in_year"
                :as-of="d.as_of"
                :marks="marks"
                :years="d.years"
                :animate="!still && !staticMode"
                :interactive="false"
                :label="t('grRingAria', { year: d.year, days: d.stats.record_days, total: d.days_in_year })"
              />
            </div>
            <button type="button" class="btn btn-leaf rg-back" @click="emit('close', true)">{{ t('grRpBackToRing') }}</button>
          </template>

          <template v-else-if="s === 'empty'">
            <h2 class="sc-lead">{{ t('grRpEmpty', { year: d.year }) }}</h2>
          </template>
        </section>
      </main>

      <footer v-if="!staticMode" class="rp-ctl">
        <button type="button" class="btn-icon" :disabled="idx === 0" :aria-label="t('grRpPrev')" :title="t('grRpPrev')" @click="goTo(idx - 1)"><ChevronLeft :size="20" aria-hidden="true" /></button>
        <button ref="playBtn" type="button" class="btn btn-primary rp-play" :aria-pressed="playing" @click="toggle">
          <Pause v-if="playing" :size="16" aria-hidden="true" /><Play v-else :size="16" aria-hidden="true" />
          {{ playing ? t('grRpPause') : ended ? t('grRpReplay') : t('grRpPlay') }}
        </button>
        <button type="button" class="btn-icon" :disabled="idx >= scenes.length - 1" :aria-label="t('grRpNext')" :title="t('grRpNext')" @click="goTo(idx + 1)"><ChevronRight :size="20" aria-hidden="true" /></button>
        <button type="button" class="btn btn-ghost btn-sm" @click="restart()"><RotateCcw :size="14" aria-hidden="true" />{{ t('grRpRestart') }}</button>
        <p class="rp-keys muted">{{ t('grRpKeys') }}</p>
      </footer>
      <footer v-else class="rp-ctl">
        <button ref="playBtn" type="button" class="btn btn-primary" @click="setStatic(false)"><Play :size="16" aria-hidden="true" />{{ t('grRpPlayMode') }}</button>
      </footer>
    </template>
  </dialog>
</template>

<style scoped>
.rp {
  width: min(1000px, 100vw);
  max-width: 100vw;
  height: min(860px, 100dvh);
  max-height: 100dvh;
  padding: 0;
  border: 1px solid rgba(120, 100, 60, 0.18);
  border-radius: var(--r-lg);
  background: var(--paper);
  color: var(--ink);
  box-shadow: var(--shadow-pop);
  overflow: hidden;
}
.rp[open] {
  display: flex;
  flex-direction: column;
  animation: rp-in 0.35s var(--ease);
}
.rp::backdrop {
  background: rgba(36, 33, 29, 0.5);
}
@keyframes rp-in {
  from {
    opacity: 0;
    transform: scale(0.98);
  }
}
.rp-top {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 14px 10px 24px;
}
.rp-id {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 0;
}
.rp-kicker {
  font-family: var(--font-hand);
  font-size: 17px;
  color: var(--seal);
  letter-spacing: 0.12em;
  white-space: nowrap;
}
.rp-year .select {
  width: auto;
  min-height: 32px;
  padding: 3px 28px 3px 10px;
  font: 600 15px var(--font-num);
}
.rp-bar {
  display: flex;
  gap: 4px;
  padding: 0 24px;
}
.rp-seg {
  position: relative;
  flex: 1;
  height: 14px;
  padding: 0;
  border: 0;
  background: transparent;
}
.rp-seg::before {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  top: 6px;
  height: 2px;
  border-radius: 2px;
  background: var(--rule);
}
.rp-seg.done::before {
  background: var(--leaf-2);
}
.rp-seg.cur::before {
  background: #cfd9c6;
}
.rp-fill {
  position: absolute;
  left: 0;
  right: 0;
  top: 6px;
  height: 2px;
  border-radius: 2px;
  background: var(--leaf);
  transform-origin: left;
  animation-name: rp-fill;
  animation-timing-function: linear;
  animation-fill-mode: both;
}
@keyframes rp-fill {
  from {
    transform: scaleX(0);
  }
  to {
    transform: scaleX(1);
  }
}

.rp-stage {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 28px 48px 20px;
  overscroll-behavior: contain;
}
.rp-stage:not(.static) {
  display: grid;
  align-content: center;
}
.rp-stage.static .sc + .sc {
  margin-top: 40px;
  padding-top: 32px;
  border-top: 1px dashed var(--line);
}
.sc {
  max-width: 760px;
  margin: 0 auto;
  width: 100%;
  animation: sc-in 0.6s var(--ease) both;
}
.static .sc {
  animation: none;
}
@keyframes sc-in {
  from {
    opacity: 0;
    transform: translateY(10px);
  }
}
.sc-kicker {
  font-size: 12.5px;
  letter-spacing: 0.2em;
  color: var(--ink-3);
}
.sc-lead {
  margin: 6px 0 22px;
  font-family: var(--font-serif);
  font-size: clamp(21px, 3.2vw, 30px);
  line-height: 1.45;
  letter-spacing: 0.03em;
  overflow-wrap: anywhere;
}
.sc-note {
  margin-top: 22px;
  font-family: var(--font-hand);
  font-size: 17px;
  color: var(--leaf);
}

.nums {
  display: grid;
  grid-template-columns: 1.6fr repeat(3, 1fr);
  gap: 18px;
  margin: 0;
  align-items: end;
}
.nums div {
  display: flex;
  flex-direction: column-reverse;
  gap: 2px;
  padding-top: 10px;
  border-top: 1px solid var(--ink);
}
.nums dt {
  font-size: 13px;
  color: var(--ink-3);
}
.nums dd {
  margin: 0;
  font-family: var(--font-num);
  font-variant-numeric: lining-nums tabular-nums;
}
.nums b {
  font-weight: 400;
  font-size: clamp(34px, 5vw, 46px);
  line-height: 1;
}
.num-main b {
  font-size: clamp(54px, 9vw, 88px);
  color: var(--leaf);
}
.nums small {
  margin-left: 6px;
  font-size: 18px;
  color: var(--ink-3);
}
.nums .seal {
  color: var(--seal);
}

.kd {
  display: grid;
  gap: 14px;
}
.kd li {
  display: grid;
  grid-template-columns: 6em minmax(0, 1fr);
  gap: 2px 18px;
  padding: 12px 0;
  border-bottom: 1px solid var(--rule);
  animation: sc-in 0.5s var(--ease) both;
  animation-delay: calc(0.25s + var(--i) * 0.35s);
}
.kd-date {
  grid-row: span 3;
  font: 18px var(--font-serif);
  color: var(--seal-ink);
}
.kd-title {
  font: 500 17px var(--font-serif);
  overflow-wrap: anywhere;
}
.kd-text {
  color: var(--ink-2);
  font-size: 14px;
  overflow-wrap: anywhere;
}
.kd-solo {
  color: var(--ink);
  font: 17px/1.7 var(--font-serif);
}
.kd-full {
  white-space: pre-wrap;
}
.kd-more {
  margin-left: 6px;
  font: 13px var(--font-ui);
  white-space: nowrap;
}
.kd-ev {
  justify-self: start;
  font-size: 13px;
}

.pj {
  display: grid;
  gap: 22px;
}
.pj > li {
  animation: sc-in 0.5s var(--ease) both;
  animation-delay: calc(0.2s + var(--i) * 0.4s);
}
.pj-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 14px;
}
.pj-name {
  font: 600 18px var(--font-serif);
}
.pj-range {
  font-size: 13px;
  color: var(--ink-3);
}
.pj-stages {
  position: relative;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 0;
  margin: 12px 0 8px;
}
.pj-stages li {
  position: relative;
  display: grid;
  gap: 0;
  padding: 14px 22px 0 0;
  min-width: 7em;
  animation: sc-in 0.45s var(--ease) both;
  animation-delay: calc(0.5s + var(--i) * 0.4s + var(--j) * 0.25s);
}
.pj-stages li::before {
  content: '';
  position: absolute;
  left: 4px;
  right: 0;
  top: 5px;
  height: 1.5px;
  background: var(--leaf-2);
}
.pj-stages li:last-child::before {
  right: auto;
  width: 0;
}
.pj-stages i {
  position: absolute;
  left: 0;
  top: 1px;
  width: 9px;
  height: 9px;
  border-radius: 0 70% 0 70%;
  background: var(--leaf);
}
.pj-stages li.stale i {
  background: var(--ochre);
}
.pj-st {
  font-family: var(--font-hand);
  font-size: 16px;
}
.pj-day {
  font-size: 12px;
  color: var(--ink-3);
}

.mo {
  display: grid;
  grid-template-columns: minmax(0, 220px) minmax(0, 1fr);
  gap: 32px;
  align-items: center;
}
.mo-cal {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 7px;
}
.mo-cal span {
  aspect-ratio: 1;
}
.mo-c {
  border-radius: 50%;
  border: 1px dashed var(--line);
}
.mo-c.has {
  border: 0;
  background: var(--leaf-2);
  animation: mo-pop 0.4s cubic-bezier(0.3, 1.5, 0.5, 1) both;
  animation-delay: calc(0.3s + var(--i) * 0.04s);
}
.mo-c.best {
  background: var(--seal);
}
@keyframes mo-pop {
  from {
    transform: scale(0);
  }
}
.mo-q {
  margin: 0;
}
.mo-q blockquote {
  margin: 0;
  padding-left: 16px;
  border-left: 2px solid var(--margin-red);
  font: 17px/1.95 var(--font-serif);
  overflow-wrap: anywhere;
}
.mo-q figcaption {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-top: 10px;
  padding-left: 18px;
  font-size: 13px;
  color: var(--ink-3);
}

.rg {
  width: min(460px, 100%);
  margin: 0 auto;
}
.rg-back {
  display: flex;
  margin: 12px auto 0;
}

.rp-ctl {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px 10px;
  padding: 12px 20px calc(14px + env(safe-area-inset-bottom));
  border-top: 1px solid var(--rule);
  background: var(--paper-2);
}
.rp-play {
  min-width: 8.5em;
}
.rp-keys {
  flex-basis: 100%;
  text-align: center;
  font-size: 12px;
}

@media (max-width: 760px) {
  .rp {
    width: 100vw;
    height: 100dvh;
    border-radius: 0;
    border: 0;
  }
  .rp-top {
    padding: 10px 8px 8px 16px;
  }
  .rp-mode button {
    padding: 4px 8px;
  }
  .rp-bar {
    padding: 0 16px;
  }
  .rp-stage {
    padding: 20px 18px 16px;
  }
  .nums {
    grid-template-columns: repeat(3, 1fr);
  }
  .num-main {
    grid-column: 1 / -1;
  }
  .kd li {
    grid-template-columns: minmax(0, 1fr);
  }
  .kd-date {
    grid-row: auto;
    font-size: 15px;
  }
  .mo {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }
  .mo-cal {
    max-width: 240px;
  }
  .rp-keys {
    display: none;
  }

  /* 触控目标：进度段可点区域加高（线条位置随之下移），底部控制加大 */
  .rp-seg {
    height: 30px;
  }
  .rp-seg::before,
  .rp-fill {
    top: 14px;
  }
  .rp-mode button {
    min-height: 38px;
  }
  .rp-top .btn-icon,
  .rp-ctl .btn-icon {
    width: 44px;
    height: 44px;
  }
  .rp-ctl .btn {
    min-height: 44px;
  }
  .rp-year .select {
    min-height: 38px;
  }
  .kd-ev,
  .pj .link-btn,
  .mo-q .link-btn {
    padding: 8px 0;
  }
}
@media (max-width: 420px) {
  .rp-kicker {
    display: none;
  }
}
/* .motion-local：动效偏好允许，或本轮明确选择了逐幕播放 */
:root.motion-reduced .rp:not(.motion-local) *,
:root.motion-reduced .rp[open]:not(.motion-local) {
  animation: none !important;
}
</style>
