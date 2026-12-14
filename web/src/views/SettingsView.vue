<script setup lang="ts">
import { ShieldCheck } from 'lucide-vue-next'
import Botanical from '../components/Botanical.vue'
import CategoriesPanel from './settings/CategoriesPanel.vue'
import ModelsPanel from './settings/ModelsPanel.vue'
import RemindersPanel from './settings/RemindersPanel.vue'
import BackupPanel from './settings/BackupPanel.vue'
import ExportPanel from './settings/ExportPanel.vue'
import AccessPanel from './settings/AccessPanel.vue'
import { t } from '../i18n'
import { reducedMotion, setReducedMotion } from '../motion'

const SECTIONS = [
  { id: 'set-categories', key: 'categories' },
  { id: 'set-models', key: 'models' },
  { id: 'set-reminders', key: 'reminders' },
  { id: 'set-backup', key: 'backup' },
  { id: 'set-export', key: 'export' },
  { id: 'set-access', key: 'access' },
  { id: 'set-privacy', key: 'privacy' },
]

function jump(id: string) {
  const el = document.getElementById(id)
  if (!el) return
  el.scrollIntoView({ behavior: reducedMotion.value ? 'auto' : 'smooth', block: 'start' })
  el.querySelector<HTMLElement>('h2')?.focus({ preventScroll: true })
}
</script>

<template>
  <div class="page settings">
    <header class="page-head">
      <div>
        <h1 tabindex="-1">{{ t('settingsTitle') }}</h1>
      </div>
      <div class="motion-pref">
        <label class="check">
          <input
            id="reduce-motion"
            type="checkbox"
            :checked="reducedMotion"
            aria-describedby="reduce-motion-hint"
            @change="setReducedMotion(($event.target as HTMLInputElement).checked)"
          />{{ t('reduceMotion') }}
        </label>
        <p id="reduce-motion-hint" class="muted">{{ t('reduceMotionHint') }}</p>
      </div>
    </header>

    <div class="s-layout">
      <nav class="s-nav" :aria-label="t('settingsTitle')">
        <a v-for="s in SECTIONS" :key="s.id" :href="`#/settings`" @click.prevent="jump(s.id)">{{ t(s.key) }}</a>
      </nav>

      <div class="s-body">
        <CategoriesPanel id="set-categories" />
        <ModelsPanel id="set-models" />
        <RemindersPanel id="set-reminders" />
        <BackupPanel id="set-backup" />
        <ExportPanel id="set-export" />
        <AccessPanel id="set-access" />

        <section id="set-privacy" class="sheet panel privacy">
          <h2 class="panel-title" tabindex="-1"><ShieldCheck :size="18" aria-hidden="true" />{{ t('privacy') }}</h2>
          <div class="privacy-body">
            <div>
              <p>{{ t('localOnly') }}</p>
              <p class="muted">{{ t('helpHint') }}</p>
              <p class="muted">{{ t('recoveryHint') }}</p>
            </div>
            <Botanical kind="sprig" :width="70" />
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 减少动效：低调放在标题旁，默认不勾 */
.motion-pref {
  display: grid;
  gap: 2px;
  max-width: 26em;
  font-size: 14px;
  color: var(--ink);
}
/* 说明与勾选框后的文字左对齐 */
.motion-pref .muted {
  padding-left: 24px;
  font-size: 13px;
  line-height: 1.55;
  color: var(--ink-2);
}
.s-layout {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 36px;
  align-items: start;
}
.s-nav {
  position: sticky;
  top: 28px;
  display: grid;
  gap: 2px;
}
.s-nav a {
  padding: 7px 12px;
  border-left: 2px solid var(--line);
  color: var(--ink-2);
  text-decoration: none;
  font-size: 14px;
}
.s-nav a:hover {
  border-left-color: var(--seal);
  color: var(--ink);
}
.s-body {
  display: grid;
  gap: 26px;
  min-width: 0;
}
.privacy-body {
  display: flex;
  justify-content: space-between;
  gap: 24px;
  align-items: flex-end;
}
.privacy-body > div {
  display: grid;
  gap: 8px;
  max-width: 40em;
}
@media (max-width: 900px) {
  .s-layout {
    grid-template-columns: 1fr;
  }
  .s-nav {
    position: static;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .s-nav a {
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 6px 14px;
    font-size: 13.5px;
    background: var(--paper);
  }
  .motion-pref {
    max-width: none;
  }
  .motion-pref .muted {
    padding-left: 26px;
  }
}
</style>
