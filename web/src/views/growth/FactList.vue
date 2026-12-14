<script setup lang="ts">
import { computed, reactive } from 'vue'
import { Maximize2 } from 'lucide-vue-next'
import StatusChip from '../../components/StatusChip.vue'
import { t } from '../../i18n'
import { excerpt, fmtDay, fmtWeekday } from '../../util'
import { catOf, sortFacts, tagsOf, titleOf, type GFact } from './model'

/** 当日原文：按日期分组；collapsible 时每条可展开/收起全文 */
const props = withDefaults(defineProps<{ facts: GFact[]; collapsible?: boolean; showCurrent?: boolean; showYear?: boolean; dated?: boolean }>(), {
  collapsible: false,
  showCurrent: false,
  showYear: true,
  dated: true,
})
const emit = defineEmits<{ (e: 'current', f: GFact): void }>()

const groups = computed(() => {
  const out: { day: string; items: GFact[] }[] = []
  for (const f of [...props.facts].sort(sortFacts)) {
    const g = out[out.length - 1]
    if (g && g.day === f.day) g.items.push(f)
    else out.push({ day: f.day, items: [f] })
  }
  return out
})
const open = reactive<Record<string, boolean>>({})
const key = (f: GFact) => `${f.entry_id}:${f.revision}`
const isOpen = (f: GFact) => !props.collapsible || !!open[key(f)]
const PEEK = 80
const isLong = (f: GFact) => Array.from((f.text || '').trim()).length > PEEK
/** 独立短标题：与原文相同、或只是原文开头（含截断省略号）时视为没有标题，只显示一次原文 */
const norm = (s: string) => s.replace(/\s+/g, ' ').trim()
function ownTitle(f: GFact): string {
  const ti = norm(titleOf(f)).replace(/(…|\.{3})$/, '').trim()
  return ti && !norm(f.text || '').startsWith(ti) ? titleOf(f) : ''
}
</script>

<template>
  <div class="fl">
    <section v-for="g in groups" :key="g.day" class="fl-day">
      <h3 v-if="dated" class="fl-date">
        <span>{{ fmtDay(g.day, showYear) }}</span><span class="fl-wd">{{ fmtWeekday(g.day) }}</span>
        <span v-if="g.items.length > 1" class="fl-n">{{ t('grItemsCount', { n: g.items.length }) }}</span>
      </h3>
      <article v-for="f in g.items" :key="key(f)" class="fl-item" :class="{ best: f.best }">
        <span v-if="f.best" class="ribbon ribbon-sm" aria-hidden="true" />
        <component
          :is="collapsible ? 'button' : 'div'"
          v-if="ownTitle(f)"
          :type="collapsible ? 'button' : undefined"
          class="fl-title"
          :aria-expanded="collapsible ? isOpen(f) : undefined"
          @click="collapsible && (open[key(f)] = !open[key(f)])"
        >
          {{ ownTitle(f) }}
        </component>
        <!-- 无独立标题：原文本身就是主体，只出现一次 -->
        <template v-else>
          <blockquote class="fl-text fl-lead">{{ isOpen(f) || !isLong(f) ? f.text : excerpt(f.text, PEEK) }}</blockquote>
          <button v-if="collapsible && isLong(f)" type="button" class="link-btn fl-more" :aria-expanded="isOpen(f)" @click="open[key(f)] = !open[key(f)]">
            {{ t(isOpen(f) ? 'collapse' : 'expand') }}
          </button>
        </template>
        <p class="fl-meta">
          <span v-if="f.best" class="chip chip-seal">{{ t('bestBadge') }}</span>
          <span class="chip">{{ catOf(f) || t('grUncategorized') }}</span>
          <StatusChip v-if="f.fields?.status" :status="f.fields.status" />
          <span v-for="tg in tagsOf(f)" :key="tg" class="tag">#{{ tg }}</span>
          <span v-for="p in f.projects || []" :key="String(p.id)" class="chip" :class="p.stale ? 'chip-ochre' : 'chip-slate'">{{ p.name }}<template v-if="p.stage"> · {{ p.stage }}</template></span>
        </p>
        <template v-if="ownTitle(f)">
          <blockquote v-if="isOpen(f)" class="fl-text">{{ f.text }}</blockquote>
          <p v-else class="fl-peek">{{ excerpt(f.text, PEEK) }}</p>
        </template>
        <p v-if="isOpen(f) && showCurrent" class="fl-foot">
          <span class="muted">{{ t('revision') }} {{ f.revision }}</span>
          <button type="button" class="btn btn-sm btn-ghost" @click="emit('current', f)"><Maximize2 :size="13" aria-hidden="true" />{{ t('openCurrentEntry') }}</button>
        </p>
      </article>
    </section>
  </div>
</template>

<style scoped>
.fl {
  display: grid;
  gap: 22px;
}
.fl-date {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  padding-bottom: 6px;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--rule);
  font: 600 15px var(--font-serif);
  letter-spacing: 0.04em;
}
.fl-wd,
.fl-n {
  font: 400 12.5px var(--font-ui);
  color: var(--ink-3);
}
.fl-item {
  position: relative;
  padding: 10px 34px 12px 0;
}
.fl-item + .fl-item {
  border-top: 1px dashed var(--rule);
}
.fl-title {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: none;
  text-align: left;
  font: 500 16px/1.5 var(--font-serif);
  color: var(--ink);
  overflow-wrap: anywhere;
}
button.fl-title {
  cursor: pointer;
}
button.fl-title::after {
  content: ' ＋';
  color: var(--ink-3);
  font-size: 13px;
}
button.fl-title[aria-expanded='true']::after {
  content: ' －';
}
button.fl-title:hover {
  color: var(--leaf);
}
.fl-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 6px;
  margin-top: 6px;
}
.fl-text {
  margin: 10px 0 0;
  padding: 2px 0 2px 14px;
  border-left: 2px solid var(--margin-red);
  font-family: var(--font-serif);
  font-size: 15.5px;
  line-height: 1.95;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  animation: fl-in 0.25s var(--ease);
}
.fl-lead {
  margin-top: 0;
  color: var(--ink);
}
.fl-more {
  display: inline-block;
  margin-top: 4px;
  font-size: 13px;
}
.fl-peek {
  margin-top: 6px;
  color: var(--ink-2);
  font-size: 14px;
  overflow-wrap: anywhere;
}
.fl-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 8px;
  font-size: 12.5px;
}
@keyframes fl-in {
  from {
    opacity: 0;
    transform: translateY(-3px);
  }
}
</style>
