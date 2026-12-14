import { fieldText, parseDay, tagList, toDay } from '../../util'

/* ───────── 接口形状（POST /api/growth） ───────── */

export interface GProjectRef {
  id: string | number
  name: string
  stage: string
  stale: boolean
}
export interface GFact {
  entry_id: string
  revision: number
  day: string
  text: string
  best: boolean
  fields: { title?: unknown; category?: unknown; status?: unknown; tags?: unknown }
  review_state: string | null
  projects?: GProjectRef[]
}
export interface GYear {
  year: number
  items: number
  record_days: number
  cumulative_days: number
  stage: number
}
export interface GProject {
  id: string | number
  name: string
  entry_ids: string[]
  days: number
  items: number
  start: string
  end: string
  span_days: number
}
export interface Growth {
  year: number
  days_in_year: number
  today: string
  as_of: string
  years: GYear[]
  facts: GFact[]
  stats: {
    items: number
    record_days: number
    best: number
    longest_streak: number
    by_category: Record<string, number>
    by_status: unknown
    by_tag: unknown
  }
  cumulative_days: number
  stage: number
  months: { month: number; items: number; record_days: number }[]
  categories: { name: string; items: number; record_days: number }[]
  projects: GProject[]
  anniversary: GFact[]
  is_snapshot: boolean
}

export type Metric = 'items' | 'days'
/** 年轮/日历上一天的标记；ghost = 有记录但不在当前分类筛选内 */
export interface DayMark {
  n: number
  best: boolean
  ghost?: boolean
}
export type PickKind = 'day' | 'category' | 'month' | 'project' | 'tag' | 'best' | 'anniversary'
export interface Pick {
  kind: PickKind
  key: string
}

/** 累计记录日达到这些天数依次进入 1..6 阶段 */
export const STAGE_DAYS = [1, 7, 30, 90, 180, 365]

/* ───────── 事实读取 ───────── */

export const catOf = (f: GFact) => fieldText(f.fields?.category)
export const titleOf = (f: GFact) => fieldText(f.fields?.title)
export const tagsOf = (f: GFact) => tagList(f.fields?.tags)

export function byDay(facts: GFact[]): Map<string, GFact[]> {
  const m = new Map<string, GFact[]>()
  for (const f of facts) {
    let a = m.get(f.day)
    if (!a) m.set(f.day, (a = []))
    a.push(f)
  }
  return m
}

export const sortFacts = (a: GFact, b: GFact) => a.day.localeCompare(b.day) || Number(b.best) - Number(a.best)

/** 一年内某项目阶段的先后变化（相邻相同阶段合并） */
export function projectStages(facts: GFact[], id: string): { stage: string; day: string; stale: boolean }[] {
  const out: { stage: string; day: string; stale: boolean }[] = []
  for (const f of [...facts].sort(sortFacts)) {
    const r = f.projects?.find((x) => String(x.id) === id)
    if (!r || !r.stage) continue
    const last = out[out.length - 1]
    if (last && last.stage === r.stage) continue
    out.push({ stage: r.stage, day: f.day, stale: r.stale })
  }
  return out
}

/** 年轮/日历用的每日标记；filter 为分类名时，不属于该分类的记录日变成 ghost */
export function dayMarks(facts: GFact[], filter: string | null): Record<string, DayMark> {
  const out: Record<string, DayMark> = {}
  for (const f of facts) {
    const m = (out[f.day] ??= { n: 0, best: false, ghost: true })
    if (filter !== null && catOf(f) !== filter) continue
    m.n++
    m.ghost = false
    if (f.best) m.best = true
  }
  for (const m of Object.values(out)) if (m.ghost) m.n = 1
  return out
}

/* ───────── 日期 ───────── */

export function dayIndex(day: string, year: number): number {
  return Math.round((parseDay(day).getTime() - new Date(year, 0, 1).getTime()) / 86400000)
}
export const dayAt = (year: number, i: number) => toDay(new Date(year, 0, 1 + i))
export const monthStartIndex = (year: number, m: number) => dayIndex(toDay(new Date(year, m, 1)), year)

/** 换年时保留真实月日；2 月 29 日落到平年时取 2 月 28 日 */
export function sameDateIn(day: string, year: number): string {
  const m = Number(day.slice(5, 7)) - 1
  const d = Number(day.slice(8, 10))
  const last = new Date(year, m + 1, 0).getDate()
  return toDay(new Date(year, m, Math.min(d, last)))
}

/* ───────── 确定性随机 ───────── */

export function hash(s: string): number {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}
export function rng(seed: number) {
  let a = seed >>> 0 || 1
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/* ───────── 路径 ───────── */

export type Pt = [number, number]
export const r1 = (n: number) => Math.round(n * 10) / 10

/** Catmull-Rom → 三次贝塞尔，闭合 */
export function closedPath(p: Pt[]): string {
  const n = p.length
  let d = `M${r1(p[0][0])} ${r1(p[0][1])}`
  for (let i = 0; i < n; i++) {
    const p0 = p[(i - 1 + n) % n]
    const p1 = p[i]
    const p2 = p[(i + 1) % n]
    const p3 = p[(i + 2) % n]
    d += `C${r1(p1[0] + (p2[0] - p0[0]) / 6)} ${r1(p1[1] + (p2[1] - p0[1]) / 6)} ${r1(p2[0] - (p3[0] - p1[0]) / 6)} ${r1(p2[1] - (p3[1] - p1[1]) / 6)} ${r1(p2[0])} ${r1(p2[1])}`
  }
  return d + 'Z'
}

/** Catmull-Rom → 三次贝塞尔，开放 */
export function openPath(p: Pt[]): string {
  const n = p.length
  if (n < 2) return ''
  let d = `M${r1(p[0][0])} ${r1(p[0][1])}`
  for (let i = 0; i < n - 1; i++) {
    const p0 = p[Math.max(0, i - 1)]
    const p1 = p[i]
    const p2 = p[i + 1]
    const p3 = p[Math.min(n - 1, i + 2)]
    d += `C${r1(p1[0] + (p2[0] - p0[0]) / 6)} ${r1(p1[1] + (p2[1] - p0[1]) / 6)} ${r1(p2[0] - (p3[0] - p1[0]) / 6)} ${r1(p2[1] - (p3[1] - p1[1]) / 6)} ${r1(p2[0])} ${r1(p2[1])}`
  }
  return d
}

/** 手绘年轮：半径随角度平滑起伏 */
export function wobbleRing(cx: number, cy: number, r: number, amp: number, seed: number, n = 72): string {
  const rand = rng(seed)
  const ph = [rand() * 6.28, rand() * 6.28, rand() * 6.28]
  const pts: Pt[] = []
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2
    const rr = r + amp * (0.55 * Math.sin(2 * a + ph[0]) + 0.3 * Math.sin(5 * a + ph[1]) + 0.15 * Math.sin(9 * a + ph[2]))
    pts.push([cx + rr * Math.cos(a), cy + rr * Math.sin(a)])
  }
  return closedPath(pts)
}

/** 叶片：基部在原点，指向 +x */
export function leafD(len: number, wid: number): string {
  return `M0 0C${r1(len * 0.22)} ${r1(-wid)} ${r1(len * 0.7)} ${r1(-wid * 0.9)} ${r1(len)} 0C${r1(len * 0.66)} ${r1(wid * 0.75)} ${r1(len * 0.24)} ${r1(wid * 0.85)} 0 0Z`
}
export const ribD = (len: number) => `M0 0Q${r1(len * 0.5)} ${r1(-len * 0.04)} ${r1(len * 0.86)} 0`
