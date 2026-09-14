import type { PriceRange } from '../api/types'

export function fmtCents(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return '-'
  return (cents / 100).toFixed(2)
}

export function fmtRange(r: PriceRange | undefined): string {
  if (!r) return '-'
  const { min, max } = r
  if (min === null && max === null) return '-'
  if (min === null) return `≤${fmtCents(max)}`
  if (max === null) return `≥${fmtCents(min)}`
  if (min === max) return fmtCents(min)
  return `${fmtCents(min)}~${fmtCents(max)}`
}

export function fmtMargin(m: number | null | undefined): string {
  if (m === null || m === undefined) return '-'
  return `${(m * 100).toFixed(1)}%`
}

export function yuanToCents(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined || v === '') return null
  const n = typeof v === 'string' ? parseFloat(v) : v
  if (Number.isNaN(n)) return null
  return Math.round(n * 100)
}

/**
 * 利润 / 利润率着色：走设计令牌，红绿只表达「支出 / 收益」这一组语义
 * （红=亏损，橙=收益偏薄，绿=收益正常）；状态不在这里表达，那是胶囊的职责。
 */
export function marginColor(m: number | null | undefined): string | undefined {
  if (m === null || m === undefined) return undefined
  if (m < 0) return 'var(--red-ink)'
  if (m < 0.15) return 'var(--orange-ink)'
  return 'var(--green-ink)'
}

/** 利润率胶囊档位：与 marginColor 同档，颜色由胶囊底色承载 */
export function marginTone(m: number | null | undefined): 'red' | 'orange' | 'green' | 'gray' {
  if (m === null || m === undefined) return 'gray'
  if (m < 0) return 'red'
  if (m < 0.15) return 'orange'
  return 'green'
}
