import { Tag } from 'antd'
import { SALE_STATUS_LABELS } from '../api/types'

const STATUS_COLOR: Record<string, string> = {
  unlisted: 'default',
  listed: 'green',
  delisted: 'red',
  paused: 'orange',
  out_of_stock: 'volcano',
}

/** 状态胶囊（规范：高 21px / 圆角 999 / 左侧 5px 圆点 / 文字用同色系 -ink） */
export default function StatusTag({ status }: { status: string }) {
  return (
    <Tag className="pill-dot" color={STATUS_COLOR[status] || 'default'}>
      {SALE_STATUS_LABELS[status] || status}
    </Tag>
  )
}

export const STOCK_STATUS = {
  in_stock: { color: 'green', text: '有货' },
  low_stock: { color: 'orange', text: '低库存' },
  out_of_stock: { color: 'red', text: '缺货' },
  unknown: { color: 'default', text: '未知' },
} as const

export function StockTag({ status, stock, compact }: {
  status: string
  stock: number | null
  /** 紧凑形态：不显示数字（旁边已有输入框），只留「低库存 / 缺货」字样 */
  compact?: boolean
}) {
  const conf = STOCK_STATUS[status as keyof typeof STOCK_STATUS] || STOCK_STATUS.unknown
  const label = compact
    ? conf.text
    : `${stock ?? '?'}${conf.text !== '有货' && stock !== null ? ` · ${conf.text}` : ''}`
  // 有货 / 未知走中性文本：库存本身不是异常状态，铺满绿胶囊会让表格变成调色板；
  // 只有低库存、缺货才用状态胶囊（规范：颜色归语义）
  if (status !== 'low_stock' && status !== 'out_of_stock') {
    return <span className={`num-cell stock-calm${stock == null ? ' is-unknown' : ''}`}>{label}</span>
  }
  return (
    <Tag className="pill-dot" color={conf.color} style={compact ? { maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' } : undefined}>
      {label}
    </Tag>
  )
}
