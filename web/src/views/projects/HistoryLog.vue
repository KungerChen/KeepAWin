<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, ChevronDown, History } from 'lucide-vue-next'
import JsonView from '../../components/JsonView.vue'
import { t, tOr } from '../../i18n'
import { fmtDateTime } from '../../util'
import { pj } from './model'

const open = ref(false)
const limit = ref(8)

const items = computed(() => (pj.state?.history ?? []).slice().sort((a, b) => String(b.at).localeCompare(String(a.at))))

type Obj = Record<string, unknown>
const isObj = (v: unknown): v is Obj => !!v && typeof v === 'object' && !Array.isArray(v)

/** 常见对象（项目 / 规则 / 关联）给出一句可读描述；认不出的交给 JsonView */
function brief(v: unknown): string | null {
  if (v == null || v === '') return '—'
  if (typeof v !== 'object') return String(v)
  if (!isObj(v)) return null
  if (typeof v.match === 'string') {
    const head = v.kind === 'ban' || !v.value ? v.match : `${v.match} → ${String(v.value)}`
    const ver = v.version != null ? ` · v${v.version}` : ''
    const off = v.enabled === false ? ` · ${t('disabled')}` : ''
    return `${head}${ver}${off}`
  }
  if (typeof v.name === 'string') {
    const al = Array.isArray(v.aliases) && v.aliases.length ? `（${v.aliases.join('、')}）` : ''
    return `${v.name}${al}`
  }
  if (typeof v.entry_id === 'string' || typeof v.stage === 'string') {
    const parts = [v.stage ? String(v.stage) : '', v.revision != null ? `${t('revision')} ${v.revision}` : ''].filter(Boolean)
    if (parts.length) return parts.join(' · ')
  }
  return null
}
</script>

<template>
  <section class="hlog" aria-labelledby="pr-hlog-h">
    <h2 id="pr-hlog-h" class="hlog-h">
      <button type="button" class="hlog-toggle" :aria-expanded="open" aria-controls="pr-hlog-list" @click="open = !open">
        <History :size="15" aria-hidden="true" />
        <span>{{ t('prHistoryTitle') }}</span>
        <span class="count">{{ items.length }}</span>
        <ChevronDown :size="15" aria-hidden="true" class="hlog-chev" />
      </button>
    </h2>
    <div v-show="open" id="pr-hlog-list">
      <p class="hlog-note">{{ t('prHistoryNote') }}</p>
      <p v-if="!items.length" class="muted hlog-empty">{{ t('emptyHistory') }}</p>
      <ol v-else class="hlog-list">
        <li v-for="(h, i) in items.slice(0, limit)" :key="i" class="hlog-item">
          <div class="hlog-meta">
            <span class="hlog-act">{{ tOr(`prAction_${h.action}`, h.action) }}</span>
            <time class="hlog-at" :datetime="h.at">{{ fmtDateTime(h.at) }}</time>
          </div>
          <div class="hlog-diff">
            <span class="hlog-side before">
              <span class="sr-only">{{ t('before') }}</span>
              <template v-if="brief(h.before) !== null">{{ brief(h.before) }}</template>
              <JsonView v-else :value="h.before" />
            </span>
            <ArrowRight :size="13" aria-hidden="true" class="hlog-arrow" />
            <span class="hlog-side after">
              <span class="sr-only">{{ t('after') }}</span>
              <template v-if="brief(h.after) !== null">{{ brief(h.after) }}</template>
              <JsonView v-else :value="h.after" />
            </span>
          </div>
        </li>
      </ol>
      <button v-if="items.length > limit" type="button" class="btn btn-ghost btn-sm" @click="limit += 20">
        {{ t('prShowMore', { n: items.length - limit }) }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.hlog {
  margin-top: 36px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
.hlog-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 4px 2px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  font-family: var(--font-serif);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--ink-2);
}
.hlog-toggle:hover {
  color: var(--ink);
}
.hlog-toggle .count {
  font: 500 13px var(--font-num);
  color: var(--ink-3);
}
.hlog-chev {
  transition: transform 0.2s var(--ease);
}
.hlog-toggle[aria-expanded='true'] .hlog-chev {
  transform: rotate(180deg);
}
.hlog-note {
  margin: 4px 0 12px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.hlog-empty {
  font-size: 14px;
}
.hlog-list {
  display: grid;
  gap: 6px;
  margin-bottom: 8px;
}
.hlog-item {
  display: grid;
  grid-template-columns: 13em minmax(0, 1fr);
  gap: 4px 16px;
  padding: 8px 12px;
  border-left: 2px solid var(--line);
  background: rgba(251, 248, 241, 0.6);
  font-size: 13.5px;
}
.hlog-meta {
  display: grid;
}
.hlog-act {
  font-weight: 600;
  color: var(--ink-2);
}
.hlog-at {
  font-size: 12px;
  color: var(--ink-3);
}
.hlog-diff {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 4px 10px;
  min-width: 0;
}
.hlog-side {
  min-width: 0;
  overflow-wrap: anywhere;
}
.hlog-side.before {
  color: var(--ink-3);
}
.hlog-arrow {
  margin-top: 5px;
  color: var(--ink-3);
  flex: none;
}
@media (max-width: 760px) {
  .hlog-item {
    grid-template-columns: 1fr;
  }
}
</style>
