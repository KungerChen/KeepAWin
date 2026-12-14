<script setup lang="ts">
import { computed } from 'vue'
import { Hourglass, LoaderCircle, TriangleAlert } from 'lucide-vue-next'
import { t } from '../i18n'
import type { Job } from '../types'

/** link：缺模型时渲染为指向设置页的链接；外层已是按钮/链接时不要开 */
const props = defineProps<{ job: Job; error?: string | null; link?: boolean }>()

const missing = computed(() => props.job === 'pending' && (props.error === 'missing_files' || props.error === 'disabled'))
const deferred = computed(() => props.job === 'pending' && props.error === 'resource_deferred')
</script>

<template>
  <component
    :is="link ? 'a' : 'span'"
    v-if="missing"
    class="chip chip-ochre job"
    :class="{ 'job-link': link }"
    :href="link ? '#/settings' : undefined"
    :title="t('aiUnavailable')"
  >
    <Hourglass :size="12" aria-hidden="true" />{{ t('modelMissingShort') }}
  </component>
  <span v-else-if="deferred" class="chip chip-ochre job"><Hourglass :size="12" aria-hidden="true" />{{ t('modelBusyShort') }}</span>
  <span v-else-if="job === 'pending'" class="chip chip-ochre job"><Hourglass :size="12" aria-hidden="true" />{{ t('pending') }}</span>
  <span v-else-if="job === 'running'" class="chip chip-slate job"><LoaderCircle :size="12" class="spin" aria-hidden="true" />{{ t('jobRunning') }}</span>
  <span v-else-if="job === 'failed'" class="chip chip-seal job" :title="t('analysisFailed')"><TriangleAlert :size="12" aria-hidden="true" />{{ t('jobFailed') }}</span>
</template>

<style scoped>
.job-link {
  text-decoration: none;
  cursor: pointer;
}
.job-link:hover {
  border-color: var(--line-strong);
}
</style>
