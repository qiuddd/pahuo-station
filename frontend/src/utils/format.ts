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

/* ── V2.1：平台方案的币种展示 ──────────────────────────────────
   金额一律以 CNY 分存储（红线）；方案币种只影响展示。
   v21 用方案自己的币种格式化，不动全局币种上下文——同一个抽屉里
   切到 eBay 看 A$、切回小红书看 ¥ 才不会互相干扰。
   ─────────────────────────────────────────────────────────── */

export const CURRENCY_SYMBOLS: Record<string, string> = {
  CNY: '¥', AUD: 'A$', USD: '$',
}

export interface RateSource {
  exchange_rate?: number
  exchange_rate_usd?: number
}

/** 1 CNY = x 目标币种（汇率缺失时回落到内置近似值，与 currency.tsx 口径一致） */
export function currencyRate(currency: string, settings?: RateSource): number {
  if (!currency || currency === 'CNY') return 1
  if (currency === 'AUD') return settings?.exchange_rate ?? 0.2086
  if (currency === 'USD') return settings?.exchange_rate_usd ?? 0.1481
  return 1
}

/** CNY 分 → 方案币种展示（带符号，例：A$3.13） */
export function planFmt(
  cents: number | null | undefined,
  currency: string | undefined,
  settings?: RateSource,
): string {
  const cur = currency || 'CNY'
  const sym = CURRENCY_SYMBOLS[cur] ?? ''
  if (cents === null || cents === undefined) return '-'
  return `${sym}${((cents / 100) * currencyRate(cur, settings)).toFixed(2)}`
}

/** 方案币种下的数值 → CNY 分（编辑保存用） */
export function planToCents(
  value: number | string | null | undefined,
  currency: string | undefined,
  settings?: RateSource,
): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = typeof value === 'string' ? parseFloat(value) : value
  if (Number.isNaN(n)) return null
  const rate = currencyRate(currency || 'CNY', settings)
  if (rate <= 0) return null
  return Math.round((n / rate) * 100)
}

/** 就绪度分数档位：>=80 好、>=50 橙、其余红、null 灰 */
export function readyTone(score: number | null | undefined): 'good' | 'warn' | 'bad' | 'none' {
  if (score === null || score === undefined) return 'none'
  if (score >= 80) return 'good'
  if (score >= 50) return 'warn'
  return 'bad'
}
