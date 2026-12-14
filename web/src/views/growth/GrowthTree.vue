<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../../i18n'
import { fmtDay } from '../../util'
import { leafD, ribD } from './model'
import { growTree, TREE_H, TREE_W, type BranchIn } from './tree'

/** 成长树：阶段决定形体；领域为枝、记录为叶、最佳为果。compact 用于森林缩略。 */
const props = withDefaults(
  defineProps<{
    stage: number
    branches: (BranchIn & { label?: string })[]
    seed: number
    animate?: boolean
    compact?: boolean
    active?: string | null
    label?: string
  }>(),
  { animate: true, compact: false, active: null, label: '' },
)
const emit = defineEmits<{ (e: 'branch', key: string): void; (e: 'fruit', day: string): void }>()

const COMPACT_CAP = [0, 2, 4, 7, 10, 13, 16]
const tree = computed(() =>
  growTree(props.stage, props.branches, props.seed, props.compact ? { cap: COMPACT_CAP, leafScale: 1.9 } : {}),
)
const labelOf = (key: string) => props.branches.find((b) => b.key === key)?.label ?? key
const countOf = (key: string) => props.branches.find((b) => b.key === key)?.count ?? 0
const interactive = computed(() => !props.compact)

function onKey(ev: KeyboardEvent, fn: () => void) {
  if (ev.key === 'Enter' || ev.key === ' ') {
    ev.preventDefault()
    fn()
  }
}
</script>

<template>
  <svg
    class="gt"
    :class="{ anim: animate, compact, focusing: !!active }"
    :viewBox="`0 0 ${TREE_W} ${TREE_H}`"
    :role="compact ? undefined : 'group'"
    :aria-hidden="compact ? 'true' : undefined"
    :aria-label="compact ? undefined : label"
    focusable="false"
  >
    <path class="ground" :d="tree.ground" pathLength="1" />
    <path class="grass" :d="tree.grass" />

    <!-- 种子：尚未开始的档案也有一个真实的开端 -->
    <g v-if="tree.stage === 0" class="seed" :transform="`translate(${tree.cx} ${tree.baseY - 6})`">
      <ellipse rx="11" ry="7" transform="rotate(-18)" />
      <path d="M-6 1Q0 -5 7 -2" class="seed-line" />
      <path d="M-2 -8q1 -6 5 -9" class="seed-root" pathLength="1" />
    </g>

    <g v-else>
      <path v-for="(d, i) in tree.roots" :key="`r${i}`" class="root" :d="d" pathLength="1" />
      <path class="trunk" :d="tree.trunk" :style="{ transformOrigin: `${tree.cx}px ${tree.baseY}px` }" />
      <path v-for="(d, i) in tree.bark" :key="`b${i}`" class="bark" :d="d" />

      <g
        v-for="b in tree.branches"
        :key="b.key"
        class="br"
        :class="{ on: active === b.key }"
        :tabindex="interactive ? 0 : undefined"
        :role="interactive ? 'button' : undefined"
        :aria-label="interactive ? `${labelOf(b.key)} · ${countOf(b.key)}` : undefined"
        :aria-pressed="interactive ? active === b.key : undefined"
        @click="interactive && emit('branch', b.key)"
        @keydown="interactive && onKey($event, () => emit('branch', b.key))"
      >
        <path v-if="interactive" class="hit" :d="b.d" />
        <path class="limb" :d="b.d" pathLength="1" :style="{ strokeWidth: b.w, '--d': `${b.delay}s` }" />
        <path v-for="(d, i) in b.twigs" :key="i" class="twig" :d="d" pathLength="1" :style="{ '--d': `${b.delay + 0.3}s` }" />
        <g v-for="(l, i) in b.leaves" :key="`l${i}`" :transform="`translate(${l.x} ${l.y}) rotate(${l.a})`">
          <g class="lf" :class="`t${l.tone}`" :style="{ '--d': `${l.delay}s` }">
            <path :d="leafD(l.len, l.wid)" />
            <path class="rib" :d="ribD(l.len)" />
          </g>
        </g>
        <text v-if="b.more > 0 && !compact" class="more" :x="b.tip[0]" :y="b.tip[1] - 12" text-anchor="middle">+{{ b.more }}</text>
      </g>

      <g v-for="(l, i) in tree.crown" :key="`c${i}`" :transform="`translate(${l.x} ${l.y}) rotate(${l.a})`">
        <g class="lf t1" :style="{ '--d': `${l.delay}s` }">
          <path :d="leafD(l.len, l.wid)" />
          <path class="rib" :d="ribD(l.len)" />
        </g>
      </g>

      <template v-for="b in tree.branches" :key="`f${b.key}`">
        <g
          v-for="(f, i) in b.fruits"
          :key="`${f.day}${i}`"
          :transform="`translate(${f.x} ${f.y})`"
          class="fruit-g"
          :tabindex="interactive ? 0 : undefined"
          :role="interactive ? 'button' : undefined"
          :aria-label="interactive ? `${fmtDay(f.day, true)} · ${t('bestBadge')}` : undefined"
          @click="interactive && emit('fruit', f.day)"
          @keydown="interactive && onKey($event, () => emit('fruit', f.day))"
        >
          <g class="fruit" :style="{ '--d': `${f.delay}s` }">
            <path class="stalk" :d="`M${f.sx - f.x} ${f.sy - f.y}Q${(f.sx - f.x) / 2 + 1} ${(f.sy - f.y) / 2} 0 -4.5`" />
            <circle r="4.6" />
            <circle class="shine" r="1.4" cx="-1.4" cy="-1.5" />
            <circle v-if="interactive" class="fhit" r="11" />
          </g>
        </g>
      </template>
    </g>
  </svg>
</template>

<style scoped>
.gt {
  width: 100%;
  height: auto;
  overflow: visible;
}
.ground {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 1.1;
  stroke-linecap: round;
  opacity: 0.6;
}
.grass {
  fill: none;
  stroke: var(--leaf-2);
  stroke-width: 0.9;
  stroke-linecap: round;
  opacity: 0.55;
}
.seed ellipse {
  fill: #d9c9a8;
  stroke: var(--ink-2);
  stroke-width: 1.1;
}
.seed-line {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 0.8;
}
.seed-root {
  fill: none;
  stroke: var(--leaf);
  stroke-width: 1.2;
  stroke-linecap: round;
}
.root {
  fill: none;
  stroke: #6e604c;
  stroke-width: 1.4;
  stroke-linecap: round;
}
.trunk {
  fill: #d6c7a8;
  stroke: #5e5446;
  stroke-width: 1.1;
  stroke-linejoin: round;
}
.compact .trunk {
  stroke-width: 2.2;
}
.bark {
  fill: none;
  stroke: #7d6f5a;
  stroke-width: 0.7;
  stroke-linecap: round;
  opacity: 0.75;
}
.limb,
.twig {
  fill: none;
  stroke: #5e5446;
  stroke-linecap: round;
}
.twig {
  stroke-width: 1;
}
.compact .twig {
  stroke-width: 2;
}
.compact .limb {
  stroke-width: 3px !important;
}
.hit {
  fill: none;
  stroke: transparent;
  stroke-width: 22;
  stroke-linecap: round;
}
.br {
  cursor: pointer;
  outline: none;
  transition: opacity 0.25s;
}
.compact .br {
  cursor: default;
}
.focusing .br:not(.on) {
  opacity: 0.42;
}
.br:focus-visible .hit,
.br:hover .hit {
  stroke: rgba(59, 90, 65, 0.1);
}
.br.on .limb {
  stroke: var(--leaf);
}

.lf path {
  fill: rgba(59, 90, 65, 0.8);
  stroke: #2f4a35;
  stroke-width: 0.55;
}
.lf.t1 path {
  fill: rgba(87, 117, 88, 0.55);
}
.lf.t2 path {
  fill: rgba(122, 92, 20, 0.42);
  stroke: #6b5418;
}
.lf .rib {
  fill: none !important;
  stroke: rgba(240, 236, 220, 0.75) !important;
  stroke-width: 0.5;
}
.compact .lf path {
  stroke-width: 1;
}
.more {
  font: 12px var(--font-num);
  fill: var(--ink-3);
}

.fruit-g {
  cursor: pointer;
  outline: none;
}
.compact .fruit-g {
  cursor: default;
}
.fruit circle {
  fill: var(--seal);
  stroke: var(--seal-ink);
  stroke-width: 0.8;
}
.fruit .shine {
  fill: #fff6ee;
  stroke: none;
  opacity: 0.5;
}
.fruit .fhit {
  fill: transparent;
  stroke: none;
}
.fruit .stalk {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 0.8;
}
.fruit-g:focus-visible .fhit,
.fruit-g:hover .fhit {
  fill: rgba(166, 63, 43, 0.1);
}

/* ── 生长：只在挂载时播放一次 ── */
.anim .ground,
.anim .root,
.anim .seed-root,
.anim .limb,
.anim .twig {
  stroke-dasharray: 1;
  animation: gt-draw 0.9s var(--ease) both;
  animation-delay: var(--d, 0s);
}
.anim .root {
  --d: 0.15s;
}
.anim .seed-root {
  --d: 0.5s;
}
.anim .trunk {
  animation: gt-rise 0.7s var(--ease) both;
}
.anim .bark {
  animation: gt-fade 0.6s ease both 0.5s;
}
.anim .lf,
.anim .fruit {
  animation: gt-pop 0.55s cubic-bezier(0.3, 1.4, 0.5, 1) both;
  animation-delay: var(--d);
}
.anim .more {
  animation: gt-fade 0.5s ease both 1.8s;
}
@keyframes gt-draw {
  from {
    stroke-dashoffset: 1;
  }
  to {
    stroke-dashoffset: 0;
  }
}
@keyframes gt-rise {
  from {
    transform: scaleY(0.05);
  }
}
@keyframes gt-pop {
  from {
    transform: scale(0);
  }
}
@keyframes gt-fade {
  from {
    opacity: 0;
  }
}
:root.motion-reduced .anim * {
  animation: none !important;
}
</style>
