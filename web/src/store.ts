import { reactive } from 'vue'
import type { Category, Entry, Session } from './types'
import { call, errMsg } from './api'
import { t } from './i18n'
import { toDay } from './util'

export interface Toast {
  id: number
  text: string
  kind: 'ok' | 'error' | 'info'
}

export interface ConfirmOpts {
  title?: string
  message: string
  detail?: string
  confirm?: string
  cancel?: string
  danger?: boolean
}

export const app = reactive({
  session: null as Session | null,
  categories: [] as Category[],
  categoriesState: 'idle' as 'idle' | 'loading' | 'ok' | 'error',
  toasts: [] as Toast[],
  confirm: null as (ConfirmOpts & { resolve: (v: boolean) => void }) | null,
  detail: null as { entry: Entry; edit: boolean } | null,
  dirty: {} as Record<string, boolean>,
  /** 记录发生变化时递增，各视图据此静默刷新 */
  version: 0,
})

export function today(): string {
  return app.session?.today ?? toDay(new Date())
}

let toastSeq = 0
export function toast(text: string, kind: Toast['kind'] = 'ok') {
  const id = ++toastSeq
  app.toasts.push({ id, text, kind })
  if (app.toasts.length > 4) app.toasts.shift()
  setTimeout(() => dismissToast(id), kind === 'error' ? 8000 : 4200)
}
export function dismissToast(id: number) {
  const i = app.toasts.findIndex((x) => x.id === id)
  if (i >= 0) app.toasts.splice(i, 1)
}

export function ask(opts: ConfirmOpts): Promise<boolean> {
  app.confirm?.resolve(false)
  return new Promise((resolve) => {
    app.confirm = { ...opts, resolve }
  })
}

export function setDirty(key: string, v: boolean) {
  if (v) app.dirty[key] = true
  else delete app.dirty[key]
}
export const isDirty = () => Object.keys(app.dirty).length > 0

export async function confirmLeave(): Promise<boolean> {
  if (!isDirty()) return true
  const ok = await ask({
    message: t('unsavedChanges'),
    confirm: t('discardChanges'),
    cancel: t('keepEditing'),
    danger: true,
  })
  if (ok) for (const k of Object.keys(app.dirty)) delete app.dirty[k]
  return ok
}

export const bump = () => {
  app.version++
}

export async function loadCategories() {
  app.categoriesState = 'loading'
  try {
    app.categories = (await call<Category[]>('categories')) ?? []
    app.categoriesState = 'ok'
  } catch (e) {
    app.categoriesState = 'error'
    toast(errMsg(e), 'error')
  }
}

export function openEntry(entry: Entry, edit = false) {
  app.detail = { entry: { ...entry }, edit }
}

/** 没有单条读取接口：按日期取当天记录再定位 */
export async function openEntryById(id: string, day?: string) {
  try {
    const rows = (await call<Entry[]>('entries', day ? { start: day, end: day } : {})) ?? []
    const found = rows.find((r) => r.id === id)
    if (found) openEntry(found)
    else if (day) await openEntryById(id)
    else toast(t('noResults'), 'info')
  } catch (e) {
    toast(errMsg(e), 'error')
  }
}
