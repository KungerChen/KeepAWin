<script setup lang="ts">
defineOptions({ name: 'JsonView' })
defineProps<{ value: unknown }>()

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
</script>

<template>
  <span v-if="value === null || value === undefined || value === ''" class="jv-null">—</span>
  <span v-else-if="typeof value === 'boolean'" class="jv-bool" :class="value ? 'yes' : 'no'">{{ value ? '✓' : '✕' }} {{ String(value) }}</span>
  <span v-else-if="Array.isArray(value)" class="jv-list-wrap">
    <span v-if="!value.length" class="jv-null">[ ]</span>
    <ul v-else class="jv-list">
      <li v-for="(v, i) in value" :key="i"><JsonView :value="v" /></li>
    </ul>
  </span>
  <dl v-else-if="isObj(value)" class="jv-obj">
    <template v-for="(v, k) in value" :key="k">
      <dt>{{ k }}</dt>
      <dd><JsonView :value="v" /></dd>
    </template>
  </dl>
  <span v-else class="jv-scalar">{{ String(value) }}</span>
</template>
