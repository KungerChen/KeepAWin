import raw from '../copy.json'

const copy = raw as Record<string, string>

/**
 * 读取 copy.json 文案。缺失时回退为英文标识键（见 copy-needed.json），
 * 若带变量则把变量值附在键名后，保证界面在文案补齐前仍可用。
 */
export function t(key: string, vars?: Record<string, string | number>): string {
  const s = copy[key]
  if (s === undefined) {
    return vars ? `${key} ${Object.values(vars).join(' ')}` : key
  }
  if (!vars) return s
  return s.replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k]) : m))
}

/** 枚举值文案：有对应键就用，没有就原样显示服务端值。 */
export function tOr(key: string, fallback: string): string {
  return copy[key] ?? fallback
}
