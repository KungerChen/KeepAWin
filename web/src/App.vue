<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type Component } from 'vue'
import { Archive, BookOpenText, ClipboardCheck, Ellipsis, FilePenLine, FolderOpen, Settings2, Sprout, RotateCw } from 'lucide-vue-next'
import BrandMark from './components/BrandMark.vue'
import Botanical from './components/Botanical.vue'
import ConfirmHost from './components/ConfirmHost.vue'
import Toasts from './components/Toasts.vue'
import EntryDetail from './components/EntryDetail.vue'
import TodayView from './views/TodayView.vue'
import ArchiveView from './views/ArchiveView.vue'
import ReviewView from './views/ReviewView.vue'
import WeeklyView from './views/WeeklyView.vue'
import SettingsView from './views/SettingsView.vue'
import ProjectsView from './views/ProjectsView.vue'
import GrowthView from './views/GrowthView.vue'
import PeriodsView from './views/PeriodsView.vue'
import { t } from './i18n'
import { errMsg, fetchSession, setSessionHandler } from './api'
import { app, isDirty, loadCategories } from './store'
import { go, route, type RouteName } from './router'
import { toDay } from './util'

type NavItem = { name: RouteName; key: string; icon: Component }
/** 窄屏底栏常驻四项，其余收进“更多”；宽屏侧栏按同一顺序完整列出 */
const NAV_MAIN: NavItem[] = [
  { name: 'today', key: 'navToday', icon: FilePenLine },
  { name: 'archive', key: 'navArchive', icon: Archive },
  { name: 'review', key: 'navReview', icon: ClipboardCheck },
  { name: 'weekly', key: 'navRecap', icon: BookOpenText },
]
const NAV_MORE: NavItem[] = [
  { name: 'projects', key: 'navProjects', icon: FolderOpen },
  { name: 'growth', key: 'navGrowth', icon: Sprout },
  { name: 'settings', key: 'navSettings', icon: Settings2 },
]
const VIEWS: Record<RouteName, Component> = {
  today: TodayView,
  archive: ArchiveView,
  review: ReviewView,
  weekly: WeeklyView,
  settings: SettingsView,
  projects: ProjectsView,
  growth: GrowthView,
  periods: PeriodsView,
}

/** 周报与多周期共用“回顾”一项 */
const isOn = (n: RouteName) => route.value.name === n || (n === 'weekly' && route.value.name === 'periods')
const isRecap = computed(() => route.value.name === 'weekly' || route.value.name === 'periods')

const moreOpen = ref(false)
const moreEl = ref<HTMLElement | null>(null)
const moreOn = computed(() => NAV_MORE.some((n) => isOn(n.name)))
function onDocDown(ev: Event) {
  if (moreOpen.value && moreEl.value && !moreEl.value.contains(ev.target as Node)) moreOpen.value = false
}
function onMoreKey(ev: KeyboardEvent) {
  if (ev.key !== 'Escape' || !moreOpen.value) return
  moreOpen.value = false
  moreEl.value?.querySelector<HTMLElement>('.nav-more-btn')?.focus()
}

const boot = ref<'loading' | 'ok' | 'error'>('loading')
const bootErr = ref('')
const main = ref<HTMLElement | null>(null)

setSessionHandler((s) => {
  app.session = s
})

async function start() {
  boot.value = 'loading'
  try {
    await fetchSession()
    boot.value = 'ok'
    loadCategories()
  } catch (e) {
    bootErr.value = errMsg(e)
    boot.value = 'error'
  }
}

const view = computed(() => VIEWS[route.value.name])
/** 今日页的补录日期决定它读写哪份草稿，日期变了要重挂；其他页面只按路由名 */
const viewKey = computed(() => (route.value.name === 'today' ? `today:${route.value.query.day ?? ''}` : route.value.name))

watch(
  () => route.value.name,
  async () => {
    moreOpen.value = false
    await nextTick()
    window.scrollTo({ top: 0 })
    main.value?.querySelector<HTMLElement>('h1')?.focus({ preventScroll: true })
  },
)

function onBeforeUnload(ev: BeforeUnloadEvent) {
  if (isDirty()) {
    ev.preventDefault()
    ev.returnValue = ''
  }
}

/* 跨午夜：本机自然日变化或标签页回到前台时重新取会话，刷新 app.session.today；失败静默，下次再试 */
let seenDay = toDay(new Date())
let syncing = false
let dayTick: number | undefined
async function syncToday() {
  if (boot.value !== 'ok' || syncing) return
  syncing = true
  const d = toDay(new Date())
  try {
    await fetchSession()
    seenDay = d
  } catch {
    /* 网络不通时保留原会话 */
  } finally {
    syncing = false
  }
}
function onVisibility() {
  if (document.visibilityState === 'visible') syncToday()
}
function onTick() {
  if (toDay(new Date()) !== seenDay) syncToday()
}

function nav(ev: MouseEvent, name: RouteName) {
  if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button !== 0) return
  ev.preventDefault()
  moreOpen.value = false
  go(name)
}

onMounted(() => {
  start()
  window.addEventListener('beforeunload', onBeforeUnload)
  document.addEventListener('visibilitychange', onVisibility)
  document.addEventListener('pointerdown', onDocDown)
  document.addEventListener('keydown', onMoreKey)
  dayTick = window.setInterval(onTick, 60000)
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', onBeforeUnload)
  document.removeEventListener('visibilitychange', onVisibility)
  document.removeEventListener('pointerdown', onDocDown)
  document.removeEventListener('keydown', onMoreKey)
  clearInterval(dayTick)
})
</script>

<template>
  <a class="skip-link" href="#main" @click.prevent="main?.focus()">{{ t('skipToContent') }}</a>

  <div v-if="boot !== 'ok'" class="boot">
    <BrandMark />
    <template v-if="boot === 'loading'">
      <p class="boot-line" role="status">{{ t('loading') }}</p>
    </template>
    <template v-else>
      <Botanical kind="seedling" :width="150" />
      <p class="boot-err" role="alert">{{ t('sessionFailed') }}</p>
      <p class="muted boot-detail">{{ bootErr }}</p>
      <button type="button" class="btn btn-primary" @click="start"><RotateCw :size="15" aria-hidden="true" />{{ t('retry') }}</button>
    </template>
  </div>

  <div v-else class="shell">
    <aside class="side">
      <a class="side-brand" href="#/today" @click="nav($event, 'today')"><BrandMark /></a>
      <nav ref="moreEl" class="nav" :aria-label="t('mainNav')">
        <a
          v-for="n in NAV_MAIN"
          :key="n.name"
          :href="`#/${n.name}`"
          class="nav-item"
          :class="{ on: isOn(n.name) }"
          :aria-current="isOn(n.name) ? 'page' : undefined"
          @click="nav($event, n.name)"
        >
          <component :is="n.icon" :size="18" :stroke-width="1.7" aria-hidden="true" />
          <span>{{ t(n.key) }}</span>
        </a>
        <button
          type="button"
          class="nav-more-btn"
          :class="{ on: moreOn, open: moreOpen }"
          :aria-expanded="moreOpen"
          aria-controls="nav-more"
          @click="moreOpen = !moreOpen"
        >
          <Ellipsis :size="18" :stroke-width="1.7" aria-hidden="true" />
          <span>{{ t('navMore') }}</span>
        </button>
        <div id="nav-more" class="nav-more" :class="{ open: moreOpen }">
          <a
            v-for="n in NAV_MORE"
            :key="n.name"
            :href="`#/${n.name}`"
            class="nav-item"
            :class="{ on: isOn(n.name) }"
            :aria-current="isOn(n.name) ? 'page' : undefined"
            @click="nav($event, n.name)"
          >
            <component :is="n.icon" :size="18" :stroke-width="1.7" aria-hidden="true" />
            <span>{{ t(n.key) }}</span>
          </a>
        </div>
      </nav>
      <div class="side-foot">
        <span v-if="app.session?.demo" class="chip chip-ochre">{{ t('demoMode') }}</span>
        <p class="tagline">{{ t('tagline') }}</p>
      </div>
    </aside>

    <main id="main" ref="main" class="main" tabindex="-1">
      <p v-if="app.session?.demo" class="demo-bar"><span class="chip chip-ochre">{{ t('demoMode') }}</span></p>
      <nav v-if="isRecap" class="recap-switch" :aria-label="t('navRecap')">
        <a
          v-for="r in (['weekly', 'periods'] as const)"
          :key="r"
          :href="`#/${r}`"
          class="recap-tab"
          :aria-current="route.name === r ? 'page' : undefined"
          @click="nav($event, r)"
        >
          {{ t(r === 'weekly' ? 'navWeekly' : 'navPeriods') }}
        </a>
      </nav>
      <div :key="viewKey" class="view" :class="{ 'view-recap': isRecap }">
        <component :is="view" />
      </div>
    </main>
  </div>

  <EntryDetail />
  <ConfirmHost />
  <Toasts />
</template>

<style scoped>
.boot {
  display: grid;
  place-items: center;
  align-content: center;
  gap: 18px;
  min-height: 100vh;
  padding: 24px;
  text-align: center;
}
.boot-line {
  color: var(--ink-3);
  animation: pulse 1.4s ease-in-out infinite;
}
.boot-err {
  font-family: var(--font-hand);
  font-size: 18px;
}
.boot-detail {
  max-width: 36em;
  font-size: 13.5px;
  overflow-wrap: anywhere;
}

.shell {
  display: grid;
  grid-template-columns: var(--nav-w) minmax(0, 1fr);
  min-height: 100vh;
}
.side {
  position: sticky;
  top: 0;
  display: flex;
  flex-direction: column;
  gap: 34px;
  height: 100vh;
  padding: 30px 0 26px 24px;
  border-right: 1px solid rgba(120, 100, 60, 0.12);
}
.side-brand {
  display: inline-flex;
  color: inherit;
  text-decoration: none;
  border-radius: 6px;
  align-self: flex-start;
}
.nav {
  display: grid;
  gap: 2px;
}
.nav-more {
  display: grid;
  gap: 2px;
}
.nav-item,
.nav-more-btn {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 14px;
  margin-right: -1px;
  border-radius: 6px 0 0 6px;
  color: var(--ink-2);
  text-decoration: none;
  font-size: 15px;
  letter-spacing: 0.08em;
  transition: background-color 0.18s, color 0.18s;
}
.nav-more-btn {
  display: none;
}
.nav-item:hover {
  background: rgba(251, 248, 241, 0.55);
  color: var(--ink);
}
.nav-item.on {
  background: var(--paper);
  color: var(--ink);
  font-weight: 600;
  box-shadow: inset 0 0 0 1px rgba(120, 100, 60, 0.1);
}
.nav-item.on::before {
  content: '';
  position: absolute;
  left: -24px;
  top: 50%;
  width: 18px;
  height: 10px;
  margin-top: -5px;
  background: var(--seal);
  clip-path: polygon(0 0, 100% 0, 78% 50%, 100% 100%, 0 100%);
  animation: tab-in 0.3s var(--ease);
}
.nav-item.on svg {
  color: var(--seal);
}
@keyframes tab-in {
  from {
    transform: translateX(-100%);
  }
}
.side-foot {
  margin-top: auto;
  padding-right: 22px;
  display: grid;
  gap: 10px;
  justify-items: start;
}
.tagline {
  font-family: var(--font-hand);
  font-size: 14px;
  line-height: 1.8;
  color: var(--ink-3);
}
.main {
  min-width: 0;
  outline: none;
}
.demo-bar {
  display: none;
}

/* 换页：纸页轻轻落下，不阻塞交互 */
.view {
  animation: view-in 0.26s var(--ease);
}
@keyframes view-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
}

/* 回顾：周报 / 多周期 两张页签 */
.recap-switch {
  display: flex;
  gap: 4px;
  max-width: 1120px;
  margin: 0 auto;
  padding: 26px 40px 0;
}
.recap-tab {
  position: relative;
  padding: 7px 16px 8px;
  border: 1px solid transparent;
  border-bottom: 0;
  border-radius: 4px 4px 0 0;
  color: var(--ink-2);
  text-decoration: none;
  font-family: var(--font-serif);
  font-size: 15px;
  letter-spacing: 0.06em;
  transition: background-color 0.18s, color 0.18s;
}
.recap-tab:hover {
  color: var(--ink);
  background: rgba(251, 248, 241, 0.5);
}
.recap-tab[aria-current='page'] {
  background: var(--paper);
  border-color: rgba(120, 100, 60, 0.14);
  color: var(--ink);
  font-weight: 600;
}
.recap-tab[aria-current='page']::before {
  content: '';
  position: absolute;
  left: 12px;
  right: 12px;
  top: -1px;
  height: 2px;
  background: var(--seal);
  transform-origin: left;
  animation: tab-line 0.3s var(--ease);
}
@keyframes tab-line {
  from {
    transform: scaleX(0);
  }
}
.view-recap > :deep(.page) {
  padding-top: 22px;
}

@media (max-width: 760px) {
  .shell {
    display: block;
  }
  .recap-switch {
    padding: 14px 16px 0;
  }
  .view-recap > :deep(.page) {
    padding-top: 16px;
  }
  .side {
    position: fixed;
    top: auto;
    bottom: 0;
    left: 0;
    right: 0;
    z-index: 30;
    height: auto;
    padding: 0 0 env(safe-area-inset-bottom);
    border: 0;
    border-top: 1px solid var(--line);
    background: rgba(251, 248, 241, 0.97);
    backdrop-filter: blur(6px);
  }
  .side-brand,
  .side-foot {
    display: none;
  }
  .nav {
    grid-template-columns: repeat(5, 1fr);
  }
  .nav > .nav-item,
  .nav-more-btn {
    flex-direction: column;
    gap: 2px;
    padding: 8px 2px 7px;
    margin: 0;
    border-radius: 0;
    font-size: 11.5px;
    letter-spacing: 0.04em;
  }
  .nav-more-btn {
    display: flex;
    border: 0;
    background: transparent;
  }
  .nav-more-btn.open {
    color: var(--ink);
    background: var(--paper-2);
  }
  /* “更多”浮层：贴在底栏右上方的一张小纸条 */
  .nav-more {
    position: absolute;
    right: 8px;
    bottom: calc(100% + 6px);
    min-width: 168px;
    padding: 6px;
    border: 1px solid rgba(120, 100, 60, 0.18);
    border-radius: 8px;
    background: var(--paper);
    box-shadow: var(--shadow-pop);
    transform-origin: bottom right;
  }
  .nav-more:not(.open) {
    display: none;
  }
  .nav-more.open {
    animation: more-in 0.2s var(--ease);
  }
  @keyframes more-in {
    from {
      opacity: 0;
      transform: translateY(6px) scale(0.97);
    }
  }
  .nav-more .nav-item {
    margin: 0;
    padding: 10px 12px;
    border-radius: 6px;
    font-size: 15px;
  }
  .nav-more .nav-item.on {
    background: var(--paper-2);
  }
  .nav-more .nav-item.on::before {
    display: none;
  }
  .nav > .nav-item.on,
  .nav-more-btn.on {
    background: transparent;
    box-shadow: none;
  }
  .nav-more-btn.on {
    color: var(--ink);
    font-weight: 600;
  }
  .nav-more-btn.on svg {
    color: var(--seal);
  }
  .nav > .nav-item.on::before {
    left: 50%;
    top: 0;
    width: 22px;
    height: 4px;
    margin: 0 0 0 -11px;
    clip-path: none;
    border-radius: 0 0 3px 3px;
  }
  .demo-bar {
    display: block;
    padding: 10px 16px 0;
  }
}
</style>
