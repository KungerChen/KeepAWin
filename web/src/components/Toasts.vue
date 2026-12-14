<script setup lang="ts">
import { CircleCheck, Info, TriangleAlert, X } from 'lucide-vue-next'
import { app, dismissToast } from '../store'
import { t } from '../i18n'
</script>

<template>
  <div class="toasts" aria-live="polite" aria-relevant="additions">
    <TransitionGroup name="toast">
      <div v-for="x in app.toasts" :key="x.id" class="toast" :class="x.kind" :role="x.kind === 'error' ? 'alert' : 'status'">
        <TriangleAlert v-if="x.kind === 'error'" :size="16" aria-hidden="true" />
        <Info v-else-if="x.kind === 'info'" :size="16" aria-hidden="true" />
        <CircleCheck v-else :size="16" aria-hidden="true" />
        <span class="msg">{{ x.text }}</span>
        <button type="button" class="x" :aria-label="t('close')" @click="dismissToast(x.id)">
          <X :size="14" aria-hidden="true" />
        </button>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toasts {
  position: fixed;
  /* 桌面端对齐内容区中线（扣除侧栏），不压在侧栏与纸页之间 */
  left: calc(50% + var(--nav-w) / 2);
  bottom: 24px;
  z-index: 60;
  display: grid;
  gap: 8px;
  width: min(460px, calc(100vw - 24px));
  transform: translateX(-50%);
  pointer-events: none;
}
.toast {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 10px 10px 14px;
  border-radius: 8px;
  background: var(--ink);
  color: var(--paper);
  font-size: 14px;
  box-shadow: var(--shadow-pop);
  pointer-events: auto;
}
.toast svg {
  flex: none;
  margin-top: 3px;
}
.toast.ok svg:first-child {
  color: #b9d1b4;
}
.toast.error {
  background: #5c1f16;
}
.msg {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.x {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  opacity: 0.7;
}
.x:hover {
  opacity: 1;
  background: rgba(255, 255, 255, 0.1);
}
.toast-enter-active,
.toast-leave-active {
  transition: opacity 0.22s, transform 0.22s var(--ease);
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateY(8px);
}
@media (max-width: 760px) {
  .toasts {
    left: 50%;
    bottom: calc(76px + env(safe-area-inset-bottom));
  }
  .x {
    width: 32px;
    height: 32px;
    margin: -4px -2px -4px 0;
  }
}
</style>
