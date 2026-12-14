<script setup lang="ts">
import { computed } from 'vue'
import { Lock } from 'lucide-vue-next'
import { t } from '../i18n'
import type { Entry } from '../types'
import { fieldText, mergedFields, tagList } from '../util'
import StatusChip from './StatusChip.vue'
import JobBadge from './JobBadge.vue'

/** plain：外层已可点击（如整张卡片是按钮）时传入，内部不再渲染链接 */
const props = withDefaults(defineProps<{ entry: Entry; maxTags?: number; plain?: boolean }>(), { maxTags: 4 })
const m = computed(() => mergedFields(props.entry).values)
const tags = computed(() => tagList(m.value.tags))
const locked = computed(() => Object.keys(props.entry.locks || {}).length > 0)
</script>

<template>
  <span class="meta">
    <StatusChip v-if="m.status" :status="m.status" />
    <span v-if="m.category" class="chip">
      {{ fieldText(m.category) }}<template v-if="m.subcategory"> · {{ fieldText(m.subcategory) }}</template>
    </span>
    <span v-for="tg in tags.slice(0, maxTags)" :key="tg" class="tag">#{{ tg }}</span>
    <span v-if="tags.length > maxTags" class="tag muted">+{{ tags.length - maxTags }}</span>
    <JobBadge :job="entry.job" :error="entry.error" :link="!plain" />
    <span v-if="locked" class="chip chip-ghost" :title="t('lockedHint')">
      <Lock :size="11" aria-hidden="true" /><span class="sr-only">{{ t('lockedHint') }}</span>
    </span>
  </span>
</template>

<style scoped>
.meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}
</style>
