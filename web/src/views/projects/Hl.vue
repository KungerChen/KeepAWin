<script setup lang="ts">
import { computed } from 'vue'
import { hitParts } from './model'

const props = defineProps<{ text: string; q?: string; n?: number }>()
const parts = computed(() => hitParts(props.text, props.q ?? '', props.n))
</script>

<template>
  <span class="hl"><template v-for="(p, i) in parts" :key="i"><mark v-if="p.hit">{{ p.s }}</mark><template v-else>{{ p.s }}</template></template></span>
</template>

<style scoped>
mark {
  padding: 0 1px;
  border-radius: 2px;
  background: linear-gradient(transparent 55%, var(--ochre-soft) 55%);
  color: inherit;
}
</style>
