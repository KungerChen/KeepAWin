import { reactive } from 'vue'
import { call, errMsg } from '../../api'
import { toast } from '../../store'
import type { Id } from '../../types'

export interface Project {
  id: Id
  name: string
  aliases: string[]
  count: number
}

export type RuleKind = 'category' | 'alias' | 'ban' | 'example'
export const RULE_KINDS: RuleKind[] = ['category', 'alias', 'ban', 'example']

export interface Rule {
  id: Id
  version: number
  enabled: boolean
  kind: RuleKind
  project_id: Id | null
  match: string
  value: string
  reason: string
}

export interface HistoryItem {
  action: string
  before: unknown
  after: unknown
  at: string
}

export interface PState {
  projects: Project[]
  rules: Rule[]
  history: HistoryItem[]
  unique_count: number
}

export interface TLEntry {
  id: string
  revision: number
  text: string
  day: string
  stage: string
  confirmed_revision: number
  stale: boolean
}

export interface Timeline {
  project: Project
  entries: TLEntry[]
}

export interface Suggestion {
  id: Id
  name: string
  reason: string
}

export interface RulePreview {
  token: string
  rule: Rule
  count: number
  matches: { id: string; day: string; text: string }[]
  conflicts: Rule[]
}

export const sid = (x: Id | null | undefined) => (x == null ? '' : String(x))

export const pj = reactive({
  state: null as PState | null,
  status: 'loading' as 'loading' | 'ok' | 'error',
  err: '',
  /** project_id → 时间线缓存；变更后按项目失效 */
  timelines: {} as Record<string, Timeline>,
  /** 正在读取或读取失败的时间线，避免重复请求 */
  tlBusy: {} as Record<string, 'loading' | 'error'>,
})

export function projectById(id: Id | null | undefined): Project | undefined {
  const k = sid(id)
  return pj.state?.projects.find((p) => sid(p.id) === k)
}

export async function loadState(quiet = false) {
  if (!quiet || !pj.state) pj.status = 'loading'
  try {
    pj.state = await call<PState>('projects', {})
    pj.status = 'ok'
  } catch (e) {
    if (pj.state) toast(errMsg(e), 'error')
    else {
      pj.status = 'error'
      pj.err = errMsg(e)
    }
  }
}

export async function loadTimeline(pid: Id, force = false): Promise<Timeline | null> {
  const k = sid(pid)
  if (!force && (pj.timelines[k] || pj.tlBusy[k] === 'loading')) return pj.timelines[k] ?? null
  pj.tlBusy[k] = 'loading'
  try {
    const tl = await call<Timeline>('project_timeline', { project_id: pid })
    pj.timelines[k] = tl
    delete pj.tlBusy[k]
    return tl
  } catch {
    pj.tlBusy[k] = 'error'
    return null
  }
}

/** 载入全部项目时间线（用于判断某条记录已在哪些项目里） */
export function ensureAllTimelines() {
  for (const p of pj.state?.projects ?? []) {
    const k = sid(p.id)
    if (!pj.timelines[k] && !pj.tlBusy[k]) loadTimeline(p.id)
  }
}

/** 调用返回 state 的写接口；成功后让受影响项目的时间线失效 */
export async function mutate(action: string, body: object, touched: Id[]): Promise<boolean> {
  try {
    const s = await call<PState>(action, body)
    if (s) pj.state = s
    const alive = new Set((pj.state?.projects ?? []).map((p) => sid(p.id)))
    for (const id of touched) {
      delete pj.timelines[sid(id)]
      delete pj.tlBusy[sid(id)]
    }
    for (const k of Object.keys(pj.timelines)) if (!alive.has(k)) delete pj.timelines[k]
    return true
  } catch (e) {
    toast(errMsg(e), 'error')
    return false
  }
}

export interface Link {
  project: Project
  item: TLEntry
}

/** 某条记录当前所在的项目（依据已载入的时间线） */
export function linksOf(entryId: string): Link[] {
  const out: Link[] = []
  for (const p of pj.state?.projects ?? []) {
    const item = pj.timelines[sid(p.id)]?.entries.find((e) => e.id === entryId)
    if (item) out.push({ project: p, item })
  }
  return out
}

export const allTimelinesReady = () => (pj.state?.projects ?? []).every((p) => !!pj.timelines[sid(p.id)])

/** 名称或别名是否已被其他项目占用 */
export function nameTaken(name: string, exceptId?: Id): boolean {
  const n = name.trim().toLowerCase()
  if (!n) return false
  return (pj.state?.projects ?? []).some(
    (p) => sid(p.id) !== sid(exceptId) && [p.name, ...(p.aliases || [])].some((x) => x.trim().toLowerCase() === n),
  )
}

/** 把原文切成命中 / 未命中片段，供 <mark> 高亮；n 给定时截取命中附近 */
export function hitParts(text: string, needle: string, n?: number): { s: string; hit: boolean }[] {
  let src = (text || '').replace(/\s+/g, ' ').trim()
  const q = (needle || '').trim()
  const low = src.toLowerCase()
  const at = q ? low.indexOf(q.toLowerCase()) : -1
  if (n && Array.from(src).length > n) {
    const chars = Array.from(src)
    let from = 0
    if (at > 0) {
      const atChar = Array.from(src.slice(0, at)).length
      from = Math.max(0, atChar - Math.floor(n / 3))
    }
    const cut = chars.slice(from, from + n).join('')
    src = `${from > 0 ? '…' : ''}${cut}${from + n < chars.length ? '…' : ''}`
  }
  if (!q) return [{ s: src, hit: false }]
  const out: { s: string; hit: boolean }[] = []
  const l = src.toLowerCase()
  const ql = q.toLowerCase()
  let i = 0
  for (;;) {
    const j = l.indexOf(ql, i)
    if (j < 0) break
    if (j > i) out.push({ s: src.slice(i, j), hit: false })
    out.push({ s: src.slice(j, j + q.length), hit: true })
    i = j + q.length
  }
  if (i < src.length) out.push({ s: src.slice(i), hit: false })
  return out
}
