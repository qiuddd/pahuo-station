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

export function marginColor(m: number | null | undefined): string | undefined {
  if (m === null || m === undefined) return undefined
  if (m < 0) return '#cf1322'
  if (m < 0.15) return '#d46b08'
  return '#389e0d'
}
