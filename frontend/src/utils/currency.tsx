import { createContext, useContext, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { AppSettings } from '../api/types'

type Currency = 'CNY' | 'AUD' | 'USD'

/** 各币种符号与「1 CNY = rate X」的默认汇率（API 不可用时的兜底） */
const SYMBOLS: Record<Currency, string> = { CNY: '¥', AUD: 'A$', USD: '$' }
const FALLBACK_RATES: Record<Currency, number> = { CNY: 1, AUD: 0.2086, USD: 0.1481 }

interface CurrencyCtxValue {
  currency: Currency
  setCurrency: (c: Currency) => void
  /** 1 CNY = rate（当前币种） */
  rate: number
  symbol: string
  /** 分（CNY cents）→ 显示字符串（当前币种） */
  fmt: (cents: number | null | undefined) => string
}

const CurrencyCtx = createContext<CurrencyCtxValue>({
  currency: 'CNY',
  setCurrency: () => undefined,
  rate: 1,
  symbol: '¥',
  fmt: (c) => (c === null || c === undefined ? '-' : `¥${(c / 100).toFixed(2)}`),
})

export function useSettingsData() {
  return useQuery({
    queryKey: ['settings'],
    queryFn: () => api.get<AppSettings>('/api/settings'),
    staleTime: 60_000,
  })
}

export function CurrencyProvider({ children }: { children: ReactNode }) {
  const [currency, setCurrency] = useState<Currency>('CNY')
  const { data } = useSettingsData()

  // 换算方向：外币金额 = 人民币金额 × rate（例：¥15 × 0.2086 = A$3.13）
  const rate = currency === 'AUD'
    ? (data?.exchange_rate || FALLBACK_RATES.AUD)
    : currency === 'USD'
      ? (data?.exchange_rate_usd || FALLBACK_RATES.USD)
      : 1
  const symbol = SYMBOLS[currency]

  const fmt = (cents: number | null | undefined) => {
    if (cents === null || cents === undefined) return '-'
    const yuan = cents / 100
    const shown = currency === 'CNY' ? yuan : yuan * rate
    return `${symbol}${shown.toFixed(2)}`
  }

  return (
    <CurrencyCtx.Provider value={{ currency, setCurrency, rate, symbol, fmt }}>
      {children}
    </CurrencyCtx.Provider>
  )
}

export function useCurrency() {
  return useContext(CurrencyCtx)
}
