import type { Id, Stats } from '../../types'
import { t } from '../../i18n'
import { fmtMonth, fmtRange, pad, parseDay, toDay } from '../../util'

export const KINDS = ['month', 'quarter', 'half', 'year', 'custom', 'project', 'cumulative'] as const
export type Kind = (typeof KINDS)[number]
export type Periodic = 'month' | 'quarter' | 'half' | 'year'
export type ExportFmt = 'pdf' | 'md' | 'svg'

const SPAN: Record<Periodic, number> = { month: 1, quarter: 3, half: 6, year: 12 }
export const isPeriodic = (k: string): k is Periodic => Object.prototype.hasOwnProperty.call(SPAN, k)
export const isKind = (k: unknown): k is Kind => (KINDS as readonly unknown[]).includes(k)

export interface PeriodMeta {
  id: Id
  period: string
  start: string
  end: string
  as_of: string
  project_id?: Id | null
  version: number
  state: string
  stale: boolean
  published_at?: string | null
}

export interface PProjectRef {
  id: Id
  name: string
  stage: string | null
  stale: boolean
}
export interface PFact {
  entry_id: string
  revision: number
  day: string
  text: string
  best: boolean
  review_state: string | null
  fields: { title?: unknown; category?: unknown; subcategory?: unknown; status?: unknown; tags?: unknown }
  projects?: PProjectRef[]
}
export interface PConclusion {
  entry_id: string
  revision: number
  day: string
  quote: string
}
export interface PProject {
  id: Id
  name: string
  entry_ids: string[]
  days: number
  start: string
  end: string
}
export interface PeriodReport extends PeriodMeta {
  state: 'draft' | 'published'
  revision_diff?: { added: unknown; removed: unknown; changed: unknown } | null
  view: {
    period: { facts: PFact[]; stats: Partial<Stats>; conclusions?: PConclusion[] }
    cumulative: { facts: PFact[]; stats: Partial<Stats> }
    projects?: PProject[]
  }
}

export interface EvidenceReq {
  report_id: Id
  entry_id: string
  revision: number
  version: number
}

/** 服务端 ID 可能是整数，路由参数是字符串：统一按字符串比较 */
export const sameId = (a: unknown, b: unknown) => a != null && b != null && a !== '' && b !== '' && String(a) === String(b)
export const toId = (q: string): Id => (/^\d+$/.test(q) ? Number(q) : q)

/** 同一份报告的各个版本共享此键 */
export const versionKey = (r: PeriodMeta) => [r.period, r.start, r.end, r.project_id ?? ''].join('|')

export function periodStart(kind: Periodic, day: string): string {
  const [y, m] = day.split('-').map(Number)
  const n = SPAN[kind]
  return `${y}-${pad(Math.floor((m - 1) / n) * n + 1)}-01`
}
export function periodEnd(kind: Periodic, day: string): string {
  const d = parseDay(periodStart(kind, day))
  d.setMonth(d.getMonth() + SPAN[kind])
  d.setDate(0)
  return toDay(d)
}
/** 相邻周期的起始日 */
export function shiftStart(kind: Periodic, day: string, n: number): string {
  const d = parseDay(periodStart(kind, day))
  d.setMonth(d.getMonth() + n * SPAN[kind])
  return toDay(d)
}

export function periodName(kind: Periodic, start: string): string {
  const year = start.slice(0, 4)
  const m = Number(start.slice(5, 7))
  switch (kind) {
    case 'month':
      return fmtMonth(start)
    case 'quarter':
      return t('peQuarterName', { year, n: Math.floor((m - 1) / 3) + 1 })
    case 'half':
      return t(m <= 6 ? 'peHalfFirst' : 'peHalfSecond', { year })
    default:
      return t('peYearName', { year })
  }
}

export function metaTitle(r: PeriodMeta, projectName?: string): string {
  if (isPeriodic(r.period)) return periodName(r.period, r.start)
  if (r.period === 'project') return projectName || t('peKind_project')
  if (r.period === 'cumulative') return t('peKind_cumulative')
  return fmtRange(r.start, r.end)
}
