<script setup lang="ts">
import { ref } from 'vue'
import { Download, TriangleAlert } from 'lucide-vue-next'
import { t } from '../../i18n'
import { download, errMsg } from '../../api'
import { ask, toast, today } from '../../store'

const FORMATS = ['json', 'csv', 'md'] as const
const fmt = ref<(typeof FORMATS)[number]>('json')
const busy = ref(false)
const err = ref('')

async function run() {
  err.value = ''
  const ok = await ask({ title: t('export'), message: t('exportRisk'), detail: fmt.value.toUpperCase(), confirm: t('confirmExport'), danger: true })
  if (!ok) return
  busy.value = true
  try {
    const name = await download('export', { fmt: fmt.value, confirmed: true }, `keepawin-${today()}.${fmt.value}`)
    toast(`${t('exportSuccess')} ${name}`)
  } catch (e) {
    err.value = `${t('exportFailed')} ${errMsg(e)}`
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="sheet panel">
    <h2 class="panel-title" tabindex="-1"><Download :size="18" aria-hidden="true" />{{ t('export') }}</h2>
    <p class="notice notice-warn"><TriangleAlert :size="16" aria-hidden="true" /><span class="grow">{{ t('exportRisk') }}</span></p>
    <form class="ex" @submit.prevent="run">
      <fieldset class="ex-fmt">
        <legend class="label">{{ t('exportFormat') }}</legend>
        <div class="seg">
          <label v-for="f in FORMATS" :key="f" class="ex-opt" :class="{ on: fmt === f }">
            <input v-model="fmt" type="radio" name="export-fmt" :value="f" class="sr-only" />
            {{ f.toUpperCase() }}
          </label>
        </div>
      </fieldset>
      <button type="submit" class="btn btn-primary" :disabled="busy"><Download :size="15" aria-hidden="true" />{{ busy ? t('loading') : t('export') }}</button>
    </form>
    <p v-if="err" class="notice notice-err" role="alert">{{ err }}</p>
  </section>
</template>

<style scoped>
.ex {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 16px;
  margin-top: 16px;
}
.ex-fmt {
  margin: 0;
  padding: 0;
  border: 0;
  display: grid;
  gap: 6px;
}
.ex-fmt .label {
  padding: 0;
  font-size: 13px;
  color: var(--ink-2);
}
.ex-opt {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 4px 16px;
  border-radius: 6px;
  font: 600 13px var(--font-mono);
  color: var(--ink-2);
  cursor: pointer;
}
.ex-opt.on {
  background: var(--paper);
  color: var(--ink);
  box-shadow: 0 1px 2px rgba(60, 45, 20, 0.12);
}
.ex-opt:focus-within {
  outline: 2px solid var(--leaf);
  outline-offset: 1px;
}
.notice + .notice {
  margin-top: 12px;
}
</style>
