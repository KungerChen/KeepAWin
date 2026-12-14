import { computed, ref } from 'vue'

/**
 * 动效偏好：默认始终开启动效，不读系统 prefers-reduced-motion。
 * 只有用户在设置页勾选「减少动效」时，同源 localStorage 'keepawin:reduced-motion' 存 '1'，<html> 带 .motion-reduced；
 * 其它标签页改动经 storage 事件同步。存储不可用时按缺省（开启动效）处理，选择只在当前页面生效。
 * 模块在被导入时同步初始化，应在应用挂载前导入。
 */
const KEY = 'keepawin:reduced-motion'

function readStored(): boolean {
  try {
    return localStorage.getItem(KEY) === '1'
  } catch {
    return false
  }
}
const reduced = ref(readStored())

const applyRoot = () => document.documentElement.classList.toggle('motion-reduced', reduced.value)
applyRoot()

window.addEventListener('storage', (e) => {
  if (e.key !== null && e.key !== KEY) return
  reduced.value = readStored()
  applyRoot()
})

/** 用户在设置中选择了减少动效 */
export const reducedMotion = computed(() => reduced.value)

export function setReducedMotion(on: boolean) {
  reduced.value = on
  try {
    if (on) localStorage.setItem(KEY, '1')
    else localStorage.removeItem(KEY)
  } catch {
    /* 存储不可用（隐私模式、配额等）时只在当前页面生效 */
  }
  applyRoot()
}
