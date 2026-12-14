<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'

/** 原生条图：每列是一个时间段的条数；细墨线为段内累计走势。列可点击筛选，方向键在列间移动。 */
const props = defineProps<{
  buckets: { key: string; label: string; count: number }[]
  active: string | null
  label: string
}>()
const emit = defineEmits<{ (e: 'pick', key: string): void }>()

const max = computed(() => Math.max(1, ...props.buckets.map((b) => b.count)))
const total = computed(() => props.buckets.reduce((s, b) => s + b.count, 0))
const line = computed(() => {
  const n = props.buckets.length
  if (!n || !total.value) return ''
  let run = 0
  return props.buckets
    .map((b, i) => {
      run += b.count
      return `${(((i + 0.5) / n) * 100).toFixed(2)},${(40 - (run / total.value) * 37).toFixed(2)}`
    })
    .join(' ')
})

const focusIdx = ref(0)
const cols = ref<HTMLButtonElement[]>([])
watch(
  () => props.buckets,
  (b) => {
    const a = b.findIndex((x) => x.key === props.active)
    focusIdx.value = a >= 0 ? a : Math.max(0, b.findIndex((x) => x.count > 0))
  },
  { immediate: true },
)
function move(ev: KeyboardEvent) {
  const n = props.buckets.length
  const step = ({ ArrowLeft: -1, ArrowRight: 1, Home: -n, End: n } as Record<string, number>)[ev.key]
  if (!step) return
  ev.preventDefault()
  focusIdx.value = Math.min(n - 1, Math.max(0, focusIdx.value + step))
  nextTick(() => cols.value[focusIdx.value]?.focus())
}
</script>

<template>
  <div class="tb">
    <div class="tb-plot">
      <svg v-if="line" class="tb-line" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true" focusable="false">
        <polyline :points="line" vector-effect="non-scaling-stroke" />
      </svg>
      <div class="tb-cols" role="group" :aria-label="label" @keydown="move">
        <button
          v-for="(b, i) in buckets"
          :key="b.key"
          ref="cols"
          type="button"
          class="tb-col"
          :class="{ on: active === b.key, zero: !b.count }"
          :tabindex="i === focusIdx ? 0 : -1"
          :aria-pressed="active === b.key"
          :aria-label="`${b.label} ${b.count}`"
          :title="`${b.label} · ${b.count}`"
          :aria-disabled="b.count ? undefined : 'true'"
          @focus="focusIdx = i"
          @click="b.count && emit('pick', b.key)"
        >
          <span class="tb-bar" :style="{ height: `${Math.max(b.count ? 6 : 2, (b.count / max) * 100)}%`, '--i': i }" />
        </button>
      </div>
    </div>
    <div v-if="buckets.length" class="tb-axis" aria-hidden="true">
      <span>{{ buckets[0].label }}</span>
      <span v-if="buckets.length > 1">{{ buckets[buckets.length - 1].label }}</span>
    </div>
  </div>
</template>

<style scoped>
.tb-plot {
  position: relative;
  height: 92px;
  border-bottom: 1px solid var(--line-strong);
}
.tb-line {
  position: absolute;
  inset: 4px 0 0;
  width: 100%;
  height: calc(100% - 4px);
  overflow: visible;
  pointer-events: none;
  z-index: 1;
  animation: tb-reveal 0.9s 0.15s var(--ease) both;
}
.tb-line polyline {
  fill: none;
  stroke: var(--seal);
  stroke-width: 1.25;
  stroke-linejoin: round;
  opacity: 0.75;
}
.tb-cols {
  display: flex;
  align-items: flex-end;
  gap: 2px;
  height: 100%;
}
.tb-col {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  display: flex;
  align-items: flex-end;
  padding: 0;
  border: 0;
  border-radius: 2px 2px 0 0;
  background: transparent;
}
.tb-col.zero {
  cursor: default;
}
.tb-col:not(.zero):hover {
  background: var(--paper-2);
}
.tb-bar {
  display: block;
  width: 100%;
  border-radius: 2px 2px 0 0;
  background: var(--leaf-2);
  opacity: 0.78;
  transform-origin: bottom;
  animation: tb-rise 0.5s var(--ease) both;
  animation-delay: calc(min(var(--i), 30) * 12ms);
  transition: opacity 0.15s, background-color 0.15s;
}
.tb-col.zero .tb-bar {
  background: var(--rule);
  opacity: 1;
}
.tb-col:not(.zero):hover .tb-bar {
  opacity: 1;
}
.tb-col.on .tb-bar {
  background: var(--leaf);
  opacity: 1;
}
.tb-col.on {
  background: var(--leaf-soft);
}
.tb-axis {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--ink-3);
}
@keyframes tb-rise {
  from {
    transform: scaleY(0);
  }
}
@keyframes tb-reveal {
  from {
    clip-path: inset(0 100% 0 0);
  }
}
</style>
