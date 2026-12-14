<script setup lang="ts">
import { computed } from 'vue'
import Modal from './Modal.vue'
import { app } from '../store'
import { t } from '../i18n'

const c = computed(() => app.confirm)
function done(v: boolean) {
  const cur = app.confirm
  app.confirm = null
  cur?.resolve(v)
}
</script>

<template>
  <Modal :open="!!c" :title="c?.title || t('confirm')" @close="done(false)">
    <template v-if="c">
      <p class="confirm-msg">{{ c.message }}</p>
      <p v-if="c.detail" class="confirm-detail">{{ c.detail }}</p>
    </template>
    <template #foot>
      <button type="button" class="btn" data-autofocus @click="done(false)">{{ c?.cancel || t('cancel') }}</button>
      <button type="button" class="btn" :class="c?.danger ? 'btn-danger-solid' : 'btn-primary'" @click="done(true)">
        {{ c?.confirm || t('confirm') }}
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.confirm-msg {
  font-size: 15.5px;
  line-height: 1.8;
}
.confirm-detail {
  margin-top: 12px;
  padding: 10px 12px;
  border-left: 3px solid var(--line-strong);
  background: var(--paper-2);
  color: var(--ink-2);
  font-size: 14px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
