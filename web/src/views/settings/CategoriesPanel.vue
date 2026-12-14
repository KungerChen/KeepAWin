<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ArrowRight, Combine, Pencil, Plus, Tags } from 'lucide-vue-next'
import LoadState from '../../components/LoadState.vue'
import { t } from '../../i18n'
import { call, errMsg } from '../../api'
import { app, ask, loadCategories, setDirty, toast } from '../../store'
import type { Category } from '../../types'

const newName = ref('')
const newParent = ref('')
const addErr = ref('')
const adding = ref(false)

const renaming = ref<string | null>(null)
const renameVal = ref('')
const merging = ref<string | null>(null)
const mergeTarget = ref('')
const busy = ref<string | null>(null)
const vFocus = { mounted: (el: HTMLElement) => el.focus() }

if (app.categoriesState === 'idle' || app.categoriesState === 'error') loadCategories()

const byId = computed(() => Object.fromEntries(app.categories.map((c) => [c.id, c])))
const tree = computed(() => {
  const roots = app.categories.filter((c) => !c.parent_id || !byId.value[c.parent_id])
  return roots.map((r) => ({ node: r, children: app.categories.filter((c) => c.parent_id === r.id) }))
})
const parentOptions = computed(() => app.categories.filter((c) => !c.parent_id && c.active && !c.merged_into))
const mergeOptions = (c: Category) => app.categories.filter((x) => x.id !== c.id && x.active && !x.merged_into)

const nameTaken = (name: string, except?: string) =>
  app.categories.some((c) => c.id !== except && !c.merged_into && c.name.trim() === name.trim())

const dirty = computed(() => !!newName.value.trim() || (renaming.value !== null && renameVal.value !== byId.value[renaming.value]?.name))
watch(dirty, (v) => setDirty('categories', v))
onBeforeUnmount(() => setDirty('categories', false))

async function add() {
  addErr.value = ''
  const name = newName.value.trim()
  if (!name) return void (addErr.value = t('categoryRequired'))
  if (nameTaken(name)) return void (addErr.value = t('categoryExists'))
  adding.value = true
  try {
    await call('add_category', newParent.value ? { name, parent_id: newParent.value } : { name })
    newName.value = ''
    await loadCategories()
    toast(t('success'))
  } catch (e) {
    addErr.value = errMsg(e)
  } finally {
    adding.value = false
  }
}

async function update(c: Category, patch: Record<string, unknown>) {
  busy.value = c.id
  try {
    await call('category', { category_id: c.id, ...patch })
    await loadCategories()
    return true
  } catch (e) {
    toast(errMsg(e), 'error')
    return false
  } finally {
    busy.value = null
  }
}

function startRename(c: Category) {
  merging.value = null
  renaming.value = c.id
  renameVal.value = c.name
}
async function commitRename(c: Category) {
  const name = renameVal.value.trim()
  if (!name) return toast(t('categoryRequired'), 'error')
  if (name === c.name) return void (renaming.value = null)
  if (nameTaken(name, c.id)) return toast(t('categoryExists'), 'error')
  if (await update(c, { name })) renaming.value = null
}

function startMerge(c: Category) {
  renaming.value = null
  merging.value = c.id
  mergeTarget.value = ''
}
async function commitMerge(c: Category) {
  const target = byId.value[mergeTarget.value]
  if (!target) return
  const ok = await ask({ message: `${c.name} → ${target.name}`, title: t('merge'), confirm: t('merge') })
  if (!ok) return
  if (await update(c, { merge_into: target.id })) merging.value = null
}
</script>

<template>
  <section class="sheet panel">
    <h2 class="panel-title" tabindex="-1"><Tags :size="18" aria-hidden="true" />{{ t('categories') }}</h2>

    <form class="cat-add" @submit.prevent="add">
      <label class="field grow">
        <span class="label">{{ t('addCategory') }}</span>
        <input v-model="newName" class="input" maxlength="40" :aria-invalid="!!addErr" @input="addErr = ''" />
      </label>
      <label class="field">
        <span class="label">{{ t('parentCategory') }}</span>
        <select v-model="newParent" class="select">
          <option value="">{{ t('noParent') }}</option>
          <option v-for="p in parentOptions" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
      </label>
      <button type="submit" class="btn btn-primary" :disabled="adding"><Plus :size="15" aria-hidden="true" />{{ t('addCategory') }}</button>
      <p v-if="addErr" class="err-text cat-err" role="alert">{{ addErr }}</p>
    </form>

    <LoadState v-if="app.categoriesState === 'loading' && !app.categories.length" state="loading" />
    <LoadState v-else-if="app.categoriesState === 'error' && !app.categories.length" state="error" @retry="loadCategories" />
    <p v-else-if="!app.categories.length" class="muted hand cat-empty">{{ t('emptyCategories') }}</p>

    <ul v-else class="cat-tree">
      <li v-for="g in tree" :key="g.node.id">
        <template v-for="c in [g.node, ...g.children]" :key="c.id">
          <div class="cat-row" :class="{ child: c.id !== g.node.id, off: !c.active || c.merged_into }">
            <form v-if="renaming === c.id" class="cat-inline" @submit.prevent="commitRename(c)">
              <input v-model="renameVal" class="input" :aria-label="t('rename')" maxlength="40" v-focus @keydown.esc="!$event.isComposing && (renaming = null)" />
              <button type="submit" class="btn btn-sm btn-primary" :disabled="busy === c.id">{{ t('confirm') }}</button>
              <button type="button" class="btn btn-sm" @click="renaming = null">{{ t('cancel') }}</button>
            </form>
            <form v-else-if="merging === c.id" class="cat-inline" @submit.prevent="commitMerge(c)">
              <span class="cat-name">{{ c.name }}</span>
              <ArrowRight :size="14" aria-hidden="true" />
              <select v-model="mergeTarget" class="select" :aria-label="t('mergeInto')" required>
                <option value="" disabled>{{ t('mergeInto') }}</option>
                <option v-for="o in mergeOptions(c)" :key="o.id" :value="o.id">{{ o.name }}</option>
              </select>
              <button type="submit" class="btn btn-sm btn-primary" :disabled="!mergeTarget || busy === c.id">{{ t('merge') }}</button>
              <button type="button" class="btn btn-sm" @click="merging = null">{{ t('cancel') }}</button>
            </form>
            <template v-else>
              <span class="cat-name">{{ c.name }}</span>
              <span v-if="c.merged_into" class="chip"><Combine :size="11" aria-hidden="true" />{{ byId[c.merged_into]?.name ?? c.merged_into }}</span>
              <span v-else-if="!c.active" class="chip">{{ t('disabled') }}</span>
              <span class="cat-actions">
                <template v-if="!c.merged_into">
                  <button type="button" class="btn btn-ghost btn-sm" @click="startRename(c)"><Pencil :size="13" aria-hidden="true" />{{ t('rename') }}</button>
                  <button type="button" class="btn btn-ghost btn-sm" :disabled="busy === c.id" @click="update(c, { active: !c.active })">
                    {{ c.active ? t('disable') : t('enable') }}
                  </button>
                  <button v-if="c.active" type="button" class="btn btn-ghost btn-sm" @click="startMerge(c)">
                    <Combine :size="13" aria-hidden="true" />{{ t('merge') }}
                  </button>
                </template>
              </span>
            </template>
          </div>
        </template>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.cat-add {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
  margin-bottom: 20px;
}
.cat-add .grow {
  flex: 1 1 200px;
}
.cat-add .field:not(.grow) {
  width: 170px;
}
.cat-err {
  width: 100%;
  font-size: 13.5px;
}
.cat-empty {
  padding: 12px 0;
  font-size: 16px;
}
.cat-tree {
  display: grid;
  border-top: 1px solid var(--rule);
}
.cat-tree > li {
  border-bottom: 1px solid var(--rule);
  padding: 4px 0;
}
.cat-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 2px 4px;
}
.cat-row.child {
  padding-left: 30px;
  position: relative;
}
.cat-row.child::before {
  content: '';
  position: absolute;
  left: 12px;
  top: 0;
  bottom: 50%;
  width: 10px;
  border-left: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.cat-row.off .cat-name {
  color: var(--ink-3);
  text-decoration: line-through;
  text-decoration-color: var(--line-strong);
}
.cat-name {
  font-weight: 500;
}
.cat-row:not(.child) .cat-name {
  font-family: var(--font-serif);
  font-size: 15.5px;
}
.cat-actions {
  display: flex;
  gap: 2px;
  margin-left: auto;
}
.cat-inline {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  width: 100%;
}
.cat-inline .input,
.cat-inline .select {
  width: 220px;
  min-height: 32px;
}
@media (max-width: 760px) {
  .cat-add .field:not(.grow) {
    width: 100%;
  }
  .cat-actions {
    width: 100%;
    margin-left: 0;
  }
}
</style>
