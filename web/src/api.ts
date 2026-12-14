import type { Session } from './types'
import { t } from './i18n'

export class ApiError extends Error {
  code: string
  status: number
  constructor(message: string, code = '', status = 0) {
    super(message)
    this.code = code
    this.status = status
  }
}

let token = ''
let onSession: ((s: Session) => void) | null = null
let refreshing: Promise<Session> | null = null

export function setSessionHandler(fn: (s: Session) => void) {
  onSession = fn
}

async function toError(r: Response): Promise<ApiError> {
  let detail = ''
  let code = ''
  try {
    const j = await r.json()
    if (j && typeof j.detail === 'string') detail = j.detail
    if (j && typeof j.code === 'string') code = j.code
  } catch {
    /* 非 JSON 错误体 */
  }
  return new ApiError(detail || `${t('failure')} (${r.status})`, code, r.status)
}

export async function fetchSession(): Promise<Session> {
  let r: Response
  try {
    r = await fetch('/api/session', {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError(t('networkError'), 'network')
  }
  if (!r.ok) throw await toError(r)
  const s = (await r.json()) as Session
  token = s.token
  onSession?.(s)
  return s
}

async function post(action: string, body: object): Promise<Response> {
  try {
    return await fetch(`/api/${action}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        'X-KeepAWin': token,
      },
      body: JSON.stringify(body),
      cache: 'no-store',
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError(t('networkError'), 'network')
  }
}

async function send(action: string, body: object): Promise<Response> {
  let r = await post(action, body)
  if (r.status === 401 || r.status === 403) {
    // 令牌可能已轮换：重新取一次会话后重试一次（create 带 request_id，可安全重放）
    try {
      refreshing ??= fetchSession()
      await refreshing
    } catch {
      throw await toError(r)
    } finally {
      refreshing = null
    }
    r = await post(action, body)
  }
  if (!r.ok) throw await toError(r)
  return r
}

export async function call<T = unknown>(action: string, body: object = {}): Promise<T> {
  const r = await send(action, body)
  const text = await r.text()
  if (!text) return null as T
  try {
    return JSON.parse(text) as T
  } catch {
    return text as unknown as T
  }
}

function filenameFrom(header: string | null): string | null {
  if (!header) return null
  const star = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(header)
  if (star) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ''))
    } catch {
      /* fallthrough */
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(header)
  return plain ? plain[1].trim() : null
}

/** 以二进制下载响应，返回保存的文件名。 */
export async function download(action: string, body: object, fallbackName: string): Promise<string> {
  const r = await send(action, body)
  const blob = await r.blob()
  const name = filenameFrom(r.headers.get('Content-Disposition')) || fallbackName
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
  return name
}

export function errMsg(e: unknown): string {
  if (e instanceof ApiError) return e.message
  return t('failure')
}
