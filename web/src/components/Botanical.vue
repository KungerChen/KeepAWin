<script setup lang="ts">
import { computed } from 'vue'

/** 手绘风植物线描。线条随机性由固定算法生成，避免每次渲染变化。 */
const props = withDefaults(defineProps<{ kind?: 'sprig' | 'seedling' | 'fern' | 'ginkgo'; width?: number; animate?: boolean }>(), {
  kind: 'sprig',
  width: 120,
  animate: false,
})

interface Shape {
  d: string
  leaf?: boolean
  thin?: boolean
}

const f = (n: number) => Math.round(n * 10) / 10

function fern(): Shape[] {
  const P0 = [26, 168]
  const P1 = [40, 72]
  const P2 = [108, 14]
  const at = (t: number) => [
    (1 - t) ** 2 * P0[0] + 2 * (1 - t) * t * P1[0] + t * t * P2[0],
    (1 - t) ** 2 * P0[1] + 2 * (1 - t) * t * P1[1] + t * t * P2[1],
  ]
  const tan = (t: number) => {
    const x = 2 * (1 - t) * (P1[0] - P0[0]) + 2 * t * (P2[0] - P1[0])
    const y = 2 * (1 - t) * (P1[1] - P0[1]) + 2 * t * (P2[1] - P1[1])
    const l = Math.hypot(x, y)
    return [x / l, y / l]
  }
  const out: Shape[] = [{ d: `M${P0[0]} ${P0[1]} Q${P1[0]} ${P1[1]} ${P2[0]} ${P2[1]}` }]
  const n = 11
  for (let i = 1; i <= n; i++) {
    const t = 0.12 + (i / n) * 0.82
    const [px, py] = at(t)
    const [tx, ty] = tan(t)
    const L = 30 * (1 - t * 0.78)
    for (const side of [1, -1]) {
      const a = side * 1.0 + (side > 0 ? 0.08 : -0.04) * (i % 3)
      const dx = tx * Math.cos(a) - ty * Math.sin(a)
      const dy = tx * Math.sin(a) + ty * Math.cos(a)
      const tip = [px + dx * L, py + dy * L]
      const mid = [px + dx * L * 0.5, py + dy * L * 0.5]
      const w = L * 0.2
      const c1 = [mid[0] - dy * w, mid[1] + dx * w]
      const c2 = [mid[0] + dy * w, mid[1] - dx * w]
      out.push({
        d: `M${f(px)} ${f(py)} Q${f(c1[0])} ${f(c1[1])} ${f(tip[0])} ${f(tip[1])} Q${f(c2[0])} ${f(c2[1])} ${f(px)} ${f(py)}Z`,
        leaf: true,
      })
    }
  }
  return out
}

function ginkgo(): Shape[] {
  const out: Shape[] = [
    { d: 'M60 166C61 146 57 124 60 98' },
    {
      d: 'M60 98C44 90 20 72 14 46C26 31 44 25 56 29L60 42L64 29C76 25 94 31 106 46C100 72 76 90 60 98Z',
      leaf: true,
    },
  ]
  for (let k = 0; k < 11; k++) {
    const deg = -128 + (k * 76) / 10
    const r = Math.abs(deg + 90) < 6 ? 50 : 60 - Math.abs(deg + 90) * 0.12
    const a = (deg * Math.PI) / 180
    out.push({ d: `M60 96L${f(60 + r * Math.cos(a))} ${f(96 + r * Math.sin(a))}`, thin: true })
  }
  return out
}

const SPRIG: Shape[] = [
  { d: 'M62 166C59 132 65 102 59 72S53 30 64 8' },
  { d: 'M60 128C71 119 87 119 97 110C86 105 70 110 60 128Z', leaf: true },
  { d: 'M60 128Q78 117 97 110', thin: true },
  { d: 'M61 100C49 93 34 93 25 84C36 79 53 84 61 100Z', leaf: true },
  { d: 'M61 100Q42 88 25 84', thin: true },
  { d: 'M59 74C68 63 83 61 89 50C78 48 64 56 59 74Z', leaf: true },
  { d: 'M59 74Q74 60 89 50', thin: true },
  { d: 'M56 48C46 42 38 34 34 23C45 25 54 34 56 48Z', leaf: true },
  { d: 'M64 8C60 12 60 18 63 21C67 17 67 12 64 8Z', leaf: true },
]

const SEEDLING: Shape[] = [
  { d: 'M10 106C42 101 98 101 130 106', thin: true },
  { d: 'M70 104C70 92 69 80 71 64' },
  { d: 'M71 64C60 51 42 49 31 57C43 68 60 70 71 64Z', leaf: true },
  { d: 'M71 64Q50 56 31 57', thin: true },
  { d: 'M71 64C80 47 98 41 111 45C103 60 86 66 71 64Z', leaf: true },
  { d: 'M71 64Q92 50 111 45', thin: true },
  { d: 'M38 110h6M96 111h9M56 112h3', thin: true },
]

const view = computed(() => {
  switch (props.kind) {
    case 'seedling':
      return { box: '0 0 140 120', shapes: SEEDLING }
    case 'fern':
      return { box: '0 0 130 176', shapes: fern() }
    case 'ginkgo':
      return { box: '0 0 120 172', shapes: ginkgo() }
    default:
      return { box: '0 0 120 172', shapes: SPRIG }
  }
})
const height = computed(() => {
  const [, , w, h] = view.value.box.split(' ').map(Number)
  return Math.round((props.width * h) / w)
})
</script>

<template>
  <svg
    class="botanical"
    :class="{ animate }"
    :viewBox="view.box"
    :width="width"
    :height="height"
    aria-hidden="true"
    focusable="false"
  >
    <path
      v-for="(s, i) in view.shapes"
      :key="i"
      :d="s.d"
      pathLength="1"
      :class="{ leaf: s.leaf, thin: s.thin }"
      :style="{ '--i': i }"
    />
  </svg>
</template>

<style scoped>
.botanical {
  overflow: visible;
}
path {
  fill: none;
  stroke: var(--leaf);
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}
path.leaf {
  fill: rgba(87, 117, 88, 0.14);
}
path.thin {
  stroke-width: 0.9;
  opacity: 0.7;
}
.animate path {
  stroke-dasharray: 1;
  stroke-dashoffset: 1;
  animation: draw 1.3s var(--ease) forwards;
  animation-delay: calc(var(--i) * 70ms);
}
.animate path.leaf {
  fill-opacity: 0;
  animation: draw 1.3s var(--ease) forwards, leaf-fill 0.8s ease forwards;
  animation-delay: calc(var(--i) * 70ms), calc(var(--i) * 70ms + 700ms);
}
@keyframes draw {
  to {
    stroke-dashoffset: 0;
  }
}
@keyframes leaf-fill {
  to {
    fill-opacity: 1;
  }
}
:root.motion-reduced .animate path {
  animation: none;
  stroke-dashoffset: 0;
  fill-opacity: 1;
}
</style>
