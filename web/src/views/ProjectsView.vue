<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { FolderOpen, Plus, ScrollText, Search } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import LoadState from '../components/LoadState.vue'
import LinkDesk from './projects/LinkDesk.vue'
import ProjectTimeline from './projects/ProjectTimeline.vue'
import RulesPanel from './projects/RulesPanel.vue'
import HistoryLog from './projects/HistoryLog.vue'
import { t } from '../i18n'
import { reducedMotion } from '../motion'
import { app } from '../store'
import { route } from '../router'
import type { Id } from '../types'
import { loadState, mutate, nameTaken, pj, sid } from './projects/model'

const tab = ref<'projects' | 'rules'>(route.value.query.tab === 'rules' && !route.value.query.entry ? 'rules' : 'projects')
const entryParam = computed(() => route.value.query.entry || undefined)

/* 带 ?entry= 进来时总是回到“放入项目”的位置 */
watch(entryParam, (v) => {
  if (v) tab.value = 'projects'
})

/* ── 项目列表 ── */
const selected = ref('')
const filter = ref('')
const newName = ref('')
const newErr = ref('')
const creating = ref(false)
const tlWrap = ref<HTMLElement | null>(null)

const projects = computed(() => pj.state?.projects ?? [])
const shownProjects = computed(() => {
  const f = filter.value.trim().toLowerCase()
  if (!f) return projects.value
  return projects.value.filter((p) => [p.name, ...(p.aliases || [])].some((x) => x.toLowerCase().includes(f)))
})
const current = computed(() => projects.value.find((p) => sid(p.id) === selected.value))

/* 选中的项目被合并或消失时，退回第一个 */
watch(
  projects,
  (list) => {
    if (!list.some((p) => sid(p.id) === selected.value)) selected.value = list.length ? sid(list[0].id) : ''
  },
  { immediate: true },
)

async function selectProject(id: Id, reveal = false) {
  tab.value = 'projects'
  selected.value = sid(id)
  await nextTick()
  const el = tlWrap.value
  if (!el) return
  if (reveal || matchMedia('(max-width: 900px)').matches)
    el.scrollIntoView({ block: 'start', behavior: reducedMotion.value ? 'auto' : 'smooth' })
  el.querySelector<HTMLElement>('h2')?.focus({ preventScroll: true })
}

async function create() {
  const name = newName.value.trim()
  newErr.value = ''
  if (!name) return void (newErr.value = t('prNameRequired'))
  if (nameTaken(name)) return void (newErr.value = t('prNameTaken'))
  creating.value = true
  const ok = await mutate('project_save', { name, aliases: [] }, [])
  creating.value = false
  if (!ok) return
  newName.value = ''
  const p = projects.value.find((x) => x.name === name)
  if (p) selectProject(p.id)
}

/* 空状态的「新建」：把焦点带到名称输入框（窄屏时输入框可能在视口外，focus 会滚动到位） */
const newEl = ref<HTMLInputElement | null>(null)
const focusNew = () => newEl.value?.focus()

const STEP: Record<string, number> = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }
function onListKey(ev: KeyboardEvent) {
  const step = STEP[ev.key]
  if (!step) return
  const btns = Array.from((ev.currentTarget as HTMLElement).querySelectorAll<HTMLElement>('.pl-item'))
  const i = btns.indexOf(document.activeElement as HTMLElement)
  if (i < 0) return
  ev.preventDefault()
  btns[Math.max(0, Math.min(btns.length - 1, i + step))]?.focus()
}

/* 记录在别处被修改后（或重新进入本页）：时间线的“原文已改”标记需要重新读取 */
function refreshAll() {
  for (const k of Object.keys(pj.timelines)) delete pj.timelines[k]
  for (const k of Object.keys(pj.tlBusy)) delete pj.tlBusy[k]
  loadState(!!pj.state)
}
watch(() => app.version, refreshAll)
refreshAll() // 在子组件挂载前清缓存，避免重复请求
</script>

<template>
  <div class="page projects">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">{{ t('prTitle') }}</h1>
        <p class="hint">{{ t('prHint') }}</p>
      </div>
      <div class="seg" role="group" :aria-label="t('prTitle')">
        <button type="button" :aria-pressed="tab === 'projects'" @click="tab = 'projects'">
          <FolderOpen :size="15" aria-hidden="true" />{{ t('prTabProjects') }}
        </button>
        <button type="button" :aria-pressed="tab === 'rules'" @click="tab = 'rules'">
          <ScrollText :size="15" aria-hidden="true" />{{ t('prTabRules') }}
          <span v-if="pj.state?.rules.length" class="tab-n">{{ pj.state.rules.filter((r) => r.enabled).length }}</span>
        </button>
      </div>
    </header>

    <LoadState v-if="pj.status !== 'ok' && !pj.state" :state="pj.status" :error="pj.err" lines @retry="loadState()" />

    <template v-else>
      <!-- 项目 -->
      <div v-show="tab === 'projects'" class="tab-projects">
        <LinkDesk :entry="entryParam" @open-project="selectProject($event, true)" />

        <div class="pgrid">
          <aside class="plist" :aria-label="t('prListTitle')">
            <div class="pl-head">
              <h2 class="sec-title">{{ t('prListTitle') }} <span class="count">{{ projects.length }}</span></h2>
              <p v-if="pj.state?.unique_count" class="pl-unique">{{ t('prUniqueCount', { n: pj.state.unique_count }) }}</p>
            </div>

            <label v-if="projects.length > 8" class="pl-filter">
              <Search :size="14" aria-hidden="true" />
              <span class="sr-only">{{ t('prFilterProjects') }}</span>
              <input v-model="filter" type="search" :placeholder="t('prFilterProjects')" />
            </label>

            <ul v-if="shownProjects.length" class="pl-list" @keydown="onListKey">
              <li v-for="p in shownProjects" :key="sid(p.id)">
                <button
                  type="button"
                  class="pl-item"
                  :class="{ on: sid(p.id) === selected }"
                  :aria-current="sid(p.id) === selected ? 'true' : undefined"
                  @click="selectProject(p.id)"
                >
                  <span class="pl-name">{{ p.name }}</span>
                  <span class="pl-count">{{ p.count }}</span>
                  <span v-if="p.aliases?.length" class="pl-alias">{{ p.aliases.join('、') }}</span>
                </button>
              </li>
            </ul>
            <p v-else-if="projects.length" class="muted pl-none">{{ t('noResults') }}</p>

            <form class="pl-new" @submit.prevent="create">
              <label class="sr-only" for="pr-new">{{ t('prNewProjectName') }}</label>
              <input
                id="pr-new"
                ref="newEl"
                v-model="newName"
                class="input"
                maxlength="40"
                :placeholder="t('prNewProjectName')"
                :aria-invalid="!!newErr"
                @input="newErr = ''"
              />
              <button type="submit" class="btn" :disabled="creating || !newName.trim()" :aria-label="t('prCreate')" :title="t('prCreate')">
                <Plus :size="15" aria-hidden="true" /><span class="pl-new-label">{{ t('prCreate') }}</span>
              </button>
            </form>
            <p v-if="newErr" class="err-text pl-err" role="alert">{{ newErr }}</p>
          </aside>

          <div ref="tlWrap" class="ptl-wrap">
            <ProjectTimeline v-if="current" :project-id="current.id" @merged="selectProject($event, true)" />
            <div v-else class="sheet empty pr-empty">
              <Botanical kind="fern" :width="96" animate />
              <p>{{ t('prEmptyProjects') }}</p>
              <!-- 首次使用：空状态直接把人带到新建输入框 -->
              <button type="button" class="btn btn-leaf pr-empty-go" @click="focusNew"><Plus :size="15" aria-hidden="true" />{{ t('prCreate') }}</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 规则 -->
      <div v-show="tab === 'rules'" class="tab-rules">
        <RulesPanel @to-desk="tab = 'projects'" />
      </div>

      <HistoryLog />
    </template>
  </div>
</template>

<style scoped>
.tab-n {
  min-width: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--leaf-soft);
  color: var(--leaf);
  font: 500 11.5px/18px var(--font-num);
  text-align: center;
}

.pgrid {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 28px;
  align-items: start;
  margin-top: 32px;
}
.ptl-wrap {
  min-width: 0;
  scroll-margin-top: 16px;
}

/* 项目列表 */
.plist {
  position: sticky;
  top: 16px;
  display: grid;
  gap: 10px;
  min-width: 0;
}
.pl-unique {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--ink-3);
}
.pl-filter {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 10px;
  min-height: 34px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: #fffdf8;
  color: var(--ink-3);
}
.pl-filter:focus-within {
  border-color: var(--leaf);
  box-shadow: 0 0 0 3px var(--leaf-soft);
}
.pl-filter input {
  flex: 1;
  min-width: 0;
  min-height: 32px;
  border: 0;
  background: transparent;
  outline: none;
  color: var(--ink);
  font-size: 13.5px;
}
.pl-list {
  display: grid;
  gap: 2px;
  max-height: min(60vh, 560px);
  overflow: auto;
  margin: 0 -4px;
  padding: 2px 4px;
}
.pl-item {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0 10px;
  width: 100%;
  padding: 8px 12px 8px 14px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  color: var(--ink-2);
  transition: background-color 0.15s, color 0.15s;
}
.pl-item:hover {
  background: rgba(251, 248, 241, 0.7);
  color: var(--ink);
}
.pl-item.on {
  background: var(--paper);
  color: var(--ink);
  box-shadow: inset 0 0 0 1px rgba(120, 100, 60, 0.12);
}
.pl-item.on::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: 0 2px 2px 0;
  background: var(--seal);
  animation: mark-in 0.25s var(--ease);
}
@keyframes mark-in {
  from {
    transform: scaleY(0);
  }
}
.pl-name {
  font-family: var(--font-serif);
  font-size: 15px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pl-item.on .pl-name {
  font-weight: 600;
}
.pl-count {
  font: 400 13px/1.9 var(--font-num);
  color: var(--ink-3);
}
.pl-alias {
  grid-column: 1 / -1;
  font-size: 12px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pl-none {
  font-size: 13.5px;
}
.pl-new {
  display: flex;
  gap: 6px;
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px dashed var(--line);
}
.pl-new .input {
  flex: 1;
  min-width: 0;
}
.pl-new .btn {
  padding: 6px 10px;
}
.pl-err {
  font-size: 13px;
}
.pr-empty p {
  max-width: 22em;
}

@media (max-width: 1100px) {
  .pl-new-label {
    display: none;
  }
}
@media (max-width: 900px) {
  .pgrid {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .plist {
    position: static;
  }
  .pl-list {
    display: flex;
    gap: 6px;
    max-height: none;
    overflow-x: auto;
    overscroll-behavior-x: contain;
    padding-bottom: 6px;
  }
  .pl-list li {
    flex: none;
    max-width: 70vw;
  }
  .pl-item {
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 5px 12px;
  }
  .pl-item.on::before {
    display: none;
  }
  .pl-item.on {
    border-color: var(--seal);
    box-shadow: none;
  }
  .pl-alias {
    display: none;
  }
  .pl-new-label {
    display: inline;
  }

  /* 触控目标 */
  .pl-item {
    padding: 9px 14px;
  }
  .pl-filter {
    min-height: 42px;
  }
  .pl-new .input,
  .pl-new .btn,
  .pr-empty-go {
    min-height: 42px;
  }
  .pl-new .input {
    font-size: 16px;
  }
  .page-head .seg button {
    min-height: 40px;
  }
}
</style>
