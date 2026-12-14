<script setup lang="ts">
import { computed, useId } from 'vue'
import { t } from '../i18n'
import { app } from '../store'
import { STATUSES } from '../types'
import { statusKey } from '../util'

/** 单个分析字段的文本编辑（tags 用逗号分隔） */
const props = defineProps<{ field: string; label?: string }>()
const model = defineModel<string>({ required: true })
const listId = useId()
const catNames = computed(() => {
  const src = props.field === 'subcategory' ? app.categories.filter((c) => c.parent_id) : app.categories.filter((c) => !c.parent_id)
  return src.filter((c) => c.active && !c.merged_into).map((c) => c.name)
})
const long = computed(() => ['evidence', 'uncertainty', 'value'].includes(props.field))
</script>

<template>
  <select v-if="field === 'status'" v-model="model" class="select" :aria-label="label || t(field)">
    <option value="">—</option>
    <option v-for="s in STATUSES" :key="s" :value="s">{{ t(statusKey(s)) }}</option>
  </select>
  <textarea v-else-if="long" v-model="model" class="textarea" rows="2" :aria-label="label || t(field)" />
  <template v-else-if="field === 'category' || field === 'subcategory'">
    <input v-model="model" class="input" :list="listId" :aria-label="label || t(field)" />
    <datalist :id="listId">
      <option v-for="n in catNames" :key="n" :value="n" />
    </datalist>
  </template>
  <input v-else v-model="model" class="input" :aria-label="label || t(field)" />
</template>
