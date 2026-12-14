import { FIELD_NAMES, type Entry, type FieldName } from './types'

export const pad = (n: number) => String(n).padStart(2, '0')

export function toDay(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export function parseDay(s: string): Date {
  const [y, m, d] = s.split('-').map(Number)
  return new Date(y, (m || 1) - 1, d || 1)
}

export function addDays(s: string, n: number): string {
  const d = parseDay(s)
  d.setDate(d.getDate() + n)
  return toDay(d)
}

export function mondayOf(s: string): string {
  const d = parseDay(s)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return toDay(d)
}

/** 含首尾的天数 */
export function spanDays(a: string, b: string): number {
  return Math.round((parseDay(b).getTime() - parseDay(a).getTime()) / 86400000) + 1
}

export const isDay = (s: unknown): s is string => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s)

const fmtCache = new Map<string, Intl.DateTimeFormat>()
function fmt(opts: Intl.DateTimeFormatOptions) {
  const k = JSON.stringify(opts)
  let f = fmtCache.get(k)
  if (!f) {
    f = new Intl.DateTimeFormat('zh-CN', opts)
    fmtCache.set(k, f)
  }
  return f
}

export function fmtDay(s: string, withYear = false): string {
  if (!isDay(s)) return s ?? ''
  return fmt(withYear ? { year: 'numeric', month: 'long', day: 'numeric' } : { month: 'long', day: 'numeric' }).format(parseDay(s))
}
export const fmtWeekday = (s: string) => (isDay(s) ? fmt({ weekday: 'long' }).format(parseDay(s)) : '')
export const fmtWeekdayShort = (s: string) => (isDay(s) ? fmt({ weekday: 'narrow' }).format(parseDay(s)) : '')
export const fmtMonthName = (s: string) => fmt({ month: 'long' }).format(parseDay(s.length === 7 ? `${s}-01` : s))
export const fmtMonth = (s: string) => fmt({ year: 'numeric', month: 'long' }).format(parseDay(s.length === 7 ? `${s}-01` : s))

export function fmtRange(a: string, b: string): string {
  if (!isDay(a) || !isDay(b)) return `${a ?? ''} – ${b ?? ''}`
  if (a === b) return fmtDay(a, true)
  return `${fmtDay(a, true)} – ${a.slice(0, 4) === b.slice(0, 4) ? fmtDay(b) : fmtDay(b, true)}`
}

function asDate(iso: string): Date | null {
  if (!iso) return null
  const d = new Date(iso)
  return isNaN(d.getTime()) ? null : d
}
export function fmtTime(iso: string): string {
  const d = asDate(iso)
  return d ? fmt({ hour: '2-digit', minute: '2-digit', hour12: false }).format(d) : ''
}
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return ''
  // 纯日期是归属日，不是 UTC 零点：new Date('2027-01-03') 在西半球会显示成前一天
  if (isDay(iso)) return fmtDay(iso, true)
  const d = asDate(iso)
  return d
    ? fmt({ year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(d)
    : String(iso)
}

export function fmtBytes(n: number): string {
  if (typeof n !== 'number' || !isFinite(n)) return String(n ?? '')
  const u = ['B', 'KB', 'MB', 'GB']
  let i = 0
  let v = n
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024
    i++
  }
  return `${v < 10 && i ? v.toFixed(1) : Math.round(v)} ${u[i]}`
}

export function uuid(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 0x0f) | 0x40
  b[8] = (b[8] & 0x3f) | 0x80
  const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

export type FieldSource = 'lock' | 'analysis' | null

/** 合并展示：locks 优先于 analysis */
export function mergedFields(e: Entry): { values: Record<FieldName, unknown>; source: Record<FieldName, FieldSource> } {
  const values = {} as Record<FieldName, unknown>
  const source = {} as Record<FieldName, FieldSource>
  const locks = e.locks || {}
  for (const f of FIELD_NAMES) {
    if (Object.prototype.hasOwnProperty.call(locks, f)) {
      values[f] = locks[f]
      source[f] = 'lock'
    } else if (e.analysis && e.analysis[f] != null && e.analysis[f] !== '') {
      values[f] = e.analysis[f]
      source[f] = 'analysis'
    } else {
      values[f] = null
      source[f] = null
    }
  }
  return { values, source }
}

export function fieldText(v: unknown): string {
  if (v == null) return ''
  if (Array.isArray(v)) return v.map(fieldText).filter(Boolean).join('、')
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

export function tagList(v: unknown): string[] {
  if (Array.isArray(v)) return v.map((x) => fieldText(x)).filter(Boolean)
  if (typeof v === 'string' && v.trim()) return [v.trim()]
  return []
}

export function toInput(field: string, v: unknown): string {
  if (field === 'tags') return tagList(v).join(', ')
  return fieldText(v)
}

export function fromInput(field: string, s: string): unknown {
  if (field === 'tags') return s.split(/[,，、\n]/).map((x) => x.trim()).filter(Boolean)
  return s.trim()
}

const STATUS_KEY: Record<string, string> = { 已完成: 'completed', 部分完成: 'partial', 计划: 'planned', 待确认: 'unknown' }
const STATUS_CLASS: Record<string, string> = { 已完成: 'done', 部分完成: 'partial', 计划: 'plan', 待确认: 'unknown' }
export const statusKey = (s: unknown) => STATUS_KEY[String(s)] ?? ''
export const statusClass = (s: unknown) => STATUS_CLASS[String(s)] ?? 'unknown'

/** 统计映射规范化：对象 {k:n}、[[k,n]]、[{name|key|label, count|value|n}] 均可 */
export function counts(x: unknown): { key: string; count: number }[] {
  const out: { key: string; count: number }[] = []
  if (Array.isArray(x)) {
    for (const it of x) {
      if (Array.isArray(it)) out.push({ key: String(it[0]), count: Number(it[1]) || 0 })
      else if (it && typeof it === 'object') {
        const o = it as Record<string, unknown>
        const key = o.name ?? o.key ?? o.label ?? o.category ?? o.tag ?? o.year ?? o.status
        const count = o.count ?? o.value ?? o.n ?? o.items
        out.push({ key: String(key ?? ''), count: Number(count) || 0 })
      }
    }
  } else if (x && typeof x === 'object') {
    for (const [k, v] of Object.entries(x as Record<string, unknown>)) out.push({ key: k, count: Number(v) || 0 })
  }
  return out
}

export const charLen = (s: string) => Array.from(s).length
export const isEmail = (s: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s.trim())

export function excerpt(s: string, n = 60): string {
  const a = Array.from((s || '').replace(/\s+/g, ' ').trim())
  return a.length > n ? `${a.slice(0, n).join('')}…` : a.join('')
}

export function byDayDesc(a: Entry, b: Entry) {
  return a.day < b.day ? 1 : a.day > b.day ? -1 : (b.created_at || '').localeCompare(a.created_at || '')
}
