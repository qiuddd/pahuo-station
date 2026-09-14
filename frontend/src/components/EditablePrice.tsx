import { useEffect, useRef, useState } from 'react'
import { InputNumber } from 'antd'
import { useCurrency } from '../utils/currency'

interface Props {
  cents: number | null | undefined
  onSave: (cents: number | null) => void
  placeholder?: string
}

/**
 * 以当前货币编辑、以 CNY 分保存的价格单元格。
 * 换算方向：外币金额 = 人民币金额 × rate（例 ¥15 × 0.2086 = A$3.13）。
 * CNY 模式：元 ↔ 分（×100）
 */
export default function EditablePrice({ cents, onSave, placeholder }: Props) {
  const [editing, setEditing] = useState(false)
  const { currency, rate, symbol, fmt } = useCurrency()

  // 显示值（CNY 分）→ 编辑值（当前货币元）
  const toEditVal = (c: number | null): number | null => {
    if (c == null) return null
    return +(currency === 'CNY' ? c / 100 : (c / 100) * rate).toFixed(2)
  }
  // 编辑值（当前货币元）→ 保存值（CNY 分）
  const toCents = (v: number | null): number | null => {
    if (v === null) return null
    return currency === 'CNY'
      ? Math.round(v * 100)
      : Math.round((v / rate) * 100)
  }

  const [draft, setDraft] = useState<number | null>(toEditVal(cents ?? null))
  const inputRef = useRef<any>(null)

  useEffect(() => {
    if (!editing) setDraft(toEditVal(cents ?? null))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cents, editing, currency, rate])

  useEffect(() => {
    if (editing) setTimeout(() => { inputRef.current?.focus(); inputRef.current?.select() }, 50)
  }, [editing])

  const commit = () => {
    setEditing(false)
    const newCents = toCents(draft)
    if (newCents !== (cents ?? null)) onSave(newCents)
  }

  if (editing) {
    return (
      <InputNumber
        ref={inputRef}
        size="small"
        min={0}
        step={0.1}
        precision={2}
        value={draft}
        placeholder="未定价"
        prefix={symbol}
        onChange={(v) => setDraft(v)}
        onPressEnter={commit}
        onBlur={commit}
        style={{ width: 96 }}
      />
    )
  }
  return (
    <span className="editable-cell num-cell" onClick={() => setEditing(true)}>
      {cents != null ? fmt(cents) : <span style={{ color: 'var(--label-4)' }}>{placeholder || '定价'}</span>}
    </span>
  )
}
