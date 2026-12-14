export type FieldName =
  | 'title'
  | 'category'
  | 'subcategory'
  | 'tags'
  | 'status'
  | 'kind'
  | 'value'
  | 'evidence'
  | 'uncertainty'

export const FIELD_NAMES: FieldName[] = [
  'title',
  'category',
  'subcategory',
  'tags',
  'status',
  'kind',
  'value',
  'evidence',
  'uncertainty',
]

export const STATUSES = ['已完成', '部分完成', '计划', '待确认'] as const
export type Status = (typeof STATUSES)[number]

export type Fields = Partial<Record<FieldName, unknown>>
export type Job = 'pending' | 'running' | 'done' | 'failed' | null

export interface Session {
  token: string
  today: string
  demo: boolean
}

export interface Entry {
  id: string
  day: string
  text: string
  revision: number
  best: boolean
  locks: Fields
  stale_locks: string[]
  analysis: Fields | null
  job: Job
  /** 任务未能开始的原因，如 missing_files / disabled / resource_deferred */
  error?: string | null
  created_at: string
  updated_at: string
}

export interface AnalysisRecord {
  id: string
  revision: number
  config_id: string
  result: Fields | null
  created_at: string
  active: boolean
}

export interface Category {
  id: string
  name: string
  parent_id: string | null
  active: boolean
  merged_into: string | null
}

export type DiffState =
  | 'pending'
  | 'locked'
  | 'accepted'
  | 'ignored'
  | 'corrected'
  | 'automatic'
  | 'reverted'
  | 'superseded'

/** 服务端整数 ID；比较时统一 String()，请求时原样回传 */
export type Id = string | number

export interface Difference {
  id: Id
  review_id: string
  entry_id: string
  revision: number
  day: string
  field: string
  old_value: unknown
  new_value: unknown
  evidence: unknown
  uncertainty: unknown
  state: DiffState
  arbitration: unknown
  source: unknown
  history: unknown
}

export interface ReportMeta {
  id: Id
  period: string
  start: string
  end: string
  as_of: string
  version: number
  state: string
  stale: boolean
  created_at: string
  published_at: string | null
}

export interface Stats {
  items: number
  record_days: number
  best: number
  by_status: unknown
  by_category: unknown
  by_tag: unknown
  by_year: unknown
  unreviewed: number
  disputed: number
  longest_streak: number
  ending_streak: number
}

export interface Fact {
  entry_id: string
  revision: number
  day: string
  text: string
  best: boolean
  review_state: string | null
  analysis_id: string | null
  fields: Fields
  evidence: unknown
  disputed_fields: string[]
}

export interface ReportScope {
  start: string
  end: string
  stats: Stats
  facts: Fact[]
  conclusions?: Conclusion[]
}

export interface Conclusion {
  entry_id: string
  revision: number
  day: string
  quote: string
}

export interface Report extends ReportMeta {
  revision_diff?: { added: unknown; removed: unknown; changed: unknown } | null
  view: { period: ReportScope; cumulative: ReportScope }
  quotes?: { id: string; quote: string }[]
  summarized?: boolean
  summary_state?: string | null
}

export interface ModelConfig {
  model: '9b' | 'qwen4'
  thinking: 'off' | 'low' | 'high' | 'xhigh'
  context: 4096 | 8192 | 16384 | 32768
  gpu_layers: number
  cpu_moe: number
  threads: number
  batch: number
  idle_seconds: number
  prompt: 'v1' | 'v2'
}

export interface Profile {
  id: string
  name: string
  config: ModelConfig
}

export interface ModelsState {
  profiles: Profile[]
  routes: { daily: string; review: string; report: string }
  previous: boolean
  enabled: boolean
}

export interface Settings {
  daily: boolean
  time: string
  desktop: boolean
  email: boolean
  recipient: string
  host: string
  port: number
  username: string
  configured: boolean
  verified: boolean
}

export interface Receipt {
  notification_id: Id
  kind: string
  channel: string
  target: string
  state: string
  attempts: number
}

export interface Backup {
  name: string
  created_at: string
  size: number
}
