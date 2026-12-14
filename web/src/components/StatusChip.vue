<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import { fieldText, statusClass, statusKey } from '../util'

const props = defineProps<{ status: unknown }>()
const label = computed(() => {
  const k = statusKey(props.status)
  return k ? t(k) : fieldText(props.status)
})
</script>

<template>
  <span class="st" :class="`st-${statusClass(status)}`">{{ label }}</span>
</template>
