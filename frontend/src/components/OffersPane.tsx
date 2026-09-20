import { useState } from 'react'
import { App, InputNumber, Popconfirm, Tooltip } from 'antd'
import { PlusOutlined, StarFilled } from '@ant-design/icons'
import { useProductOffers } from '../api/hooks'
import { useSourceMutations } from '../api/planHooks'
import type { Product } from '../api/types'
import { fmtCents } from '../utils/format'
import { useCurrency } from '../utils/currency'

/** 备选货源（V2.1 §8/F12）：一个商品挂 2~3 家货源，其中一家是定价与成本的依据。 */
export default function OffersPane({ product }: { product: Product }) {
  const { message, modal } = App.useApp()
  // 金额跟随顶栏币种选择器（原来写死 ¥，切到 A$ 后这个页签还是人民币）
  const { fmt } = useCurrency()
  const { data: offers, isLoading } = useProductOffers(product.id)
  const mut = useSourceMutations()

  const [adding, setAdding] = useState(false)
  const [url, setUrl] = useState('')
  const [price, setPrice] = useState<number | null>(null)
  const [ship, setShip] = useState<number | null>(null)
  const [note, setNote] = useState('')

  const addOffer = () => {
    if (!url.trim()) { message.warning('请填货源链接'); return }
    mut.addOffer.mutate({
      productId: product.id,
      data: {
        source_url: url.trim(),
        source_price_cents: price,
        shipping_fee_cents: ship,
        note: note || null,
      },
    }, {
      onSuccess: () => {
        message.success('货已加入，可横向比价；需要的话把它设为主货源')
        setUrl(''); setPrice(null); setShip(null); setNote(''); setAdding(false)
      },
      onError: (e) => message.error(e.message),
    })
  }

  const switchPrimary = (offerId: number) => {
    modal.confirm({
      title: '切换主货源？',
      content: '主货源是定价与成本的依据。切换后成本可能变化，建议重算定价。',
      okText: '切换', cancelText: '取消',
      onOk: () => mut.setPrimary.mutateAsync({ productId: product.id, offerId })
        .then((r) => {
          if (r.price_changed) {
            modal.confirm({
              title: '成本变了，建议重算定价',
              content: `主货源价格从 ${fmtCents(r.old_price_cents)} 变为 ${fmtCents(r.new_price_cents)}。`
                + '可以到「SKU 与定价」页签按当前加成率重算建议价后一键采纳。',
              okText: '知道了', cancelText: '稍后再说', okCancel: false,
            })
          } else {
            message.success('主货源已切换（价格没变）')
          }
        })
        .catch((e: Error) => message.error(e.message)),
    })
  }

  return (
    <div className="scroller">
      <div style={{ maxWidth: 1080, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>货源</h3>
              <div className="sub">
                同一个货可以挂 2~3 家；其中一家是「主货源」，定价与成本按它算
              </div>
            </div>
            <div className="sp">
              <button type="button" className="btn sm" onClick={() => setAdding((v) => !v)}>
                <PlusOutlined /> 加一家货源
              </button>
              <button
                type="button"
                className="btn sm"
                onClick={() => mut.refreshOne.mutate(product.id, {
                  onSuccess: (r) => message.success(
                    `已重新采集${r.change_labels.length ? `（${r.change_labels.join('、')}）` : '（无变化）'}`),
                  onError: (e) => message.error(e.message),
                })}
              >
                重新采集主货源
              </button>
            </div>
          </div>

          {adding && (
            <div className="card-bd" style={{ borderBottom: '1px solid var(--hairline)' }}>
              <div className="grid4">
                <div className="fld" style={{ gridColumn: 'span 2' }}>
                  <label>货源链接</label>
                  <input className="field" value={url} onChange={(e) => setUrl(e.target.value)}
                    placeholder="https://detail.1688.com/offer/…" />
                </div>
                <div className="fld">
                  <label>当前价（元）</label>
                  <InputNumber style={{ width: '100%' }} min={0} step={0.1} value={price}
                    onChange={(v) => setPrice(v === null ? null : Math.round(v * 100))} />
                </div>
                <div className="fld">
                  <label>运费（元）</label>
                  <InputNumber style={{ width: '100%' }} min={0} step={0.1} value={ship}
                    onChange={(v) => setShip(v === null ? null : Math.round(v * 100))} />
                </div>
              </div>
              <div className="fld" style={{ marginTop: 10 }}>
                <label>备注</label>
                <input className="field" value={note} onChange={(e) => setNote(e.target.value)}
                  placeholder="如：这家发货快 / 这家包装差" />
              </div>
              <div style={{ marginTop: 10, display: 'flex', gap: 8 }}>
                <button type="button" className="btn primary" onClick={addOffer}
                  disabled={mut.addOffer.isPending}>加入</button>
                <button type="button" className="btn" onClick={() => setAdding(false)}>取消</button>
              </div>
            </div>
          )}

          <div className="card-bd flush">
            <table className="tbl auto">
              <thead>
                <tr>
                  <th>主货源</th><th>店铺</th><th>链接</th>
                  <th className="r">当前价</th><th className="r">运费</th>
                  <th className="r">库存</th><th>上次采集</th><th className="r">操作</th>
                </tr>
              </thead>
              <tbody>
                {(offers ?? []).map((o) => (
                  <tr key={o.id} className={o.is_primary ? 'open' : ''}>
                    <td>
                      {o.is_primary
                        ? <span className="pill blue no-dot"><StarFilled /> 主货源</span>
                        : (
                          <button type="button" className="btn sm" onClick={() => switchPrimary(o.id)}>
                            设为主货源
                          </button>
                        )}
                    </td>
                    <td>{o.supplier_name ?? <span style={{ color: 'var(--label-4)' }}>—</span>}</td>
                    <td>
                      {o.source_url
                        ? (
                          <a href={o.source_url} target="_blank" rel="noreferrer"
                            className="line1" style={{ display: 'inline-block', maxWidth: 260 }}>
                            {o.source_url}
                          </a>
                        ) : '—'}
                    </td>
                    <td className="r">
                      <span className={o.is_cheapest ? 'price-suggest' : 'price-source'}>
                        {o.source_price_cents === null ? '待确认' : fmt(o.source_price_cents)}
                      </span>
                      {o.is_cheapest && <span className="tag" style={{ marginLeft: 6 }}>最便宜</span>}
                    </td>
                    <td className="r">
                      {o.shipping_fee_cents === null ? '—' : fmt(o.shipping_fee_cents)}
                    </td>
                    <td className="r">
                      {o.stock === null ? '—'
                        : o.stock === 0
                          ? <span className="pill red no-dot">断货</span>
                          : <span className="num-cell stock-calm">{o.stock}</span>}
                    </td>
                    <td style={{ fontSize: 11.5, color: 'var(--label-3)' }}>
                      {o.last_captured_at
                        ? new Date(o.last_captured_at).toLocaleString('zh-CN')
                        : '还没采集过'}
                    </td>
                    <td className="r">
                      {!o.is_primary && (
                        <Popconfirm
                          title="删掉这家货源？"
                          onConfirm={() => mut.removeOffer.mutate(
                            { productId: product.id, offerId: o.id },
                            { onSuccess: () => message.success('已删除') })}
                        >
                          <button type="button" className="txt danger">删除</button>
                        </Popconfirm>
                      )}
                    </td>
                  </tr>
                ))}
                {!isLoading && (offers ?? []).length === 0 && (
                  <tr><td colSpan={8}><div className="empty">还没有货源记录</div></td></tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="card-bd">
            <Tooltip title="多家货源按价格从低到高排列，一眼看出哪家更便宜">
              <div className="hint">
                有了多家货源，就能横向对比同一个货哪家更便宜；「货源监看」页还能看它们各自的涨跌。
              </div>
            </Tooltip>
          </div>
        </div>
      </div>
    </div>
  )
}
