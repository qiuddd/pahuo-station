import { Tag } from 'antd'
import { SALE_STATUS_LABELS } from '../api/types'

const STATUS_COLOR: Record<string, string> = {
  unlisted: 'default',
  listed: 'green',
  delisted: 'red',
  paused: 'orange',
  out_of_stock: 'volcano',
}

export default function StatusTag({ status }: { status: string }) {
  return <Tag color={STATUS_COLOR[status] || 'default'}>{SALE_STATUS_LABELS[status] || status}</Tag>
}

export const STOCK_STATUS = {
  in_stock: { color: 'green', text: '有货' },
  low_stock: { color: 'orange', text: '低库存' },
  out_of_stock: { color: 'red', text: '缺货' },
  unknown: { color: 'default', text: '未知' },
} as const

export function StockTag({ status, stock }: { status: string; stock: number | null }) {
  const conf = STOCK_STATUS[status as keyof typeof STOCK_STATUS] || STOCK_STATUS.unknown
  return (
    <Tag color={conf.color}>
      {stock ?? '?'} {conf.text !== '有货' && stock !== null ? `· ${conf.text}` : ''}
    </Tag>
  )
}
