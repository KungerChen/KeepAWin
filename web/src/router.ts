import { ref } from 'vue'
import { app, confirmLeave, isDirty, setDirty } from './store'

export type RouteName = 'today' | 'archive' | 'review' | 'weekly' | 'settings' | 'projects' | 'growth' | 'periods'
export const ROUTES: RouteName[] = ['today', 'archive', 'review', 'weekly', 'settings', 'projects', 'growth', 'periods']

export interface Route {
  name: RouteName
  query: Record<string, string>
}

function parse(): Route {
  const h = location.hash.replace(/^#\/?/, '')
  const [p, qs] = h.split('?')
  const name = (ROUTES as string[]).includes(p) ? (p as RouteName) : 'today'
  return { name, query: Object.fromEntries(new URLSearchParams(qs || '')) }
}

function hashOf(r: Route): string {
  const qs = new URLSearchParams(r.query).toString()
  return `#/${r.name}${qs ? `?${qs}` : ''}`
}

export const route = ref<Route>(parse())

function commit(next: Route) {
  // 换页时关闭全局记录详情
  if (app.detail) {
    app.detail = null
    setDirty('detail', false)
  }
  route.value = next
}

/* 当前页面的离开前收尾（如今日页带版本检查的暂存）。同步返回 true = 无事可做；结果为 false = 先留在原处 */
type LeaveHook = () => boolean | Promise<boolean>
let leaveHook: LeaveHook | null = null
let checking = false // 已有一次离开在等待收尾或确认：其间的其它切页一律作废，避免双路由竞态和重复提示

/** 注册离开前收尾，返回注销函数（页面卸载时调用） */
export function onLeave(fn: LeaveHook) {
  leaveHook = fn
  return () => {
    if (leaveHook === fn) leaveHook = null
  }
}

/** 能否离开当前页。无需等待时同步返回 true，保持原有的即时切页 */
function mayLeave(): boolean | Promise<boolean> {
  if (checking) return false
  const r = leaveHook ? leaveHook() : true
  if (r === true && !isDirty()) return true
  checking = true
  return (async () => {
    try {
      return (await r) && (await confirmLeave())
    } finally {
      checking = false
    }
  })()
}

export function initRouter() {
  if (!location.hash) history.replaceState(null, '', hashOf(route.value))
  const onChange = async () => {
    const next = parse()
    if (hashOf(next) === hashOf(route.value)) return
    const ok = mayLeave()
    if (ok !== true) {
      history.replaceState(null, '', hashOf(route.value))
      if (!(await ok)) return
      history.replaceState(null, '', hashOf(next))
    }
    commit(next)
  }
  // pushState 产生的条目在后退时可能只触发 popstate，两者都监听并去重
  window.addEventListener('hashchange', onChange)
  window.addEventListener('popstate', onChange)
}

export async function go(name: RouteName, query: Record<string, string> = {}) {
  const next = { name, query }
  if (hashOf(next) === location.hash) return
  if (!(await mayLeave())) return
  history.pushState(null, '', hashOf(next))
  commit(next)
}
