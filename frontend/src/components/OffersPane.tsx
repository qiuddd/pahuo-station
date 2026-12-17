import { useState } from 'react'
import { App, InputNumber, Popconfirm, Tooltip } from 'antd'
import { PlusOutlined, StarFilled, SyncOutlined } from '@ant-design/icons'
import { useProductOffers } from '../api/hooks'
import { useSourceMutations } from '../api/planHooks'
import type { Product, SupplierOffer } from '../api/types'
import { fmtCents } from '../utils/format'
import { useCurrency } from '../utils/currency'

/** 备选货源（V2.1 §8/F12）：一个商品挂 2~3 家货源，其中一家是定价与成本的依据。 */
export default function OffersPane({ product }: { product: Product }) {
  const { message, modal } = App.useApp()
  // 金额跟随顶栏币种选择器（原来写死 ¥，切到 A$ 后这个页签还是人民币）
  const { fmt } = useCurrency()
  const { data: offers, isLoading } = useProductOffers(product.id)
  const mut = useSourceMutations()
  /** 正在采集的货源行（按钮转圈用） */
  const [scrapingId, setScrapingId] = useState<number | null>(null)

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
      onSuccess: (list) => {
        message.success('货已加入，正在自动采集该链接的数据（价格/运费/库存）…')
        setUrl(''); setPrice(null); setShip(null); setNote(''); setAdding(false)
        // 新增货源自动采集（2026-09-24 用户口径：沿用导入的采集方式，只采数据不动素材）
        const created = list.find((o) => o.source_url === url.trim())
        if (created) {
          setScrapingId(created.id)
          mut.scrapeOffer.mutateAsync({ productId: product.id, offerId: created.id })
            .then(() => message.success('该货源数据已采集完成'))
            .catch((e: Error) => message.error(`自动采集失败：${e.message}（可点该行「采集」重试）`))
            .finally(() => setScrapingId(null))
        }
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

  /** 悬停提示：该 listing 的规格价格清单（采集快照） */
  const specListTooltip = (o: SupplierOffer) => {
    let snap: { spec: { name: string; value: string }[]; price_cents: number | null }[] = []
    try {
      snap = JSON.parse(o.skus_json ?? '[]')
    } catch { snap = [] }
    if (!snap.length) return '还没有采集快照（点该行「采集」获取）'
    return (
      <div style={{ maxHeight: 260, overflowY: 'auto', fontSize: 12 }}>
        <div style={{ fontWeight: 600, marginBottom: 4 }}>该货源的规格价格（采集于 {o.last_captured_at ? new Date(o.last_captured_at).toLocaleString('zh-CN') : '—'}）</div>
        {snap.map((s, i) => (
          <div key={i} style={{ display: 'flex', justifyContent: 'space-between', gap: 16 }}>
            <span>{(s.spec ?? []).map((x) => x.value).join(' / ') || '—'}</span>
            <span>{s.price_cents === null || s.price_cents === undefined ? '—' : fmt(s.price_cents)}</span>
          </div>
        ))}
      </div>
    )
  }

  /** 重新采集指定货源（2026-09-24 用户口径修订）：与商品导入同一条采集通道
   *  （规格旁价格优先），**素材一概不采**。主货源=数据应用到商品；
   *  备选货源=只更新该行自己的快照（规格价格清单/运费/库存），商品不动。 */
  const scrapeOffer = (offerId: number, isPrimary: boolean) => {
    modal.confirm({
      title: isPrimary ? '重新采集主货源数据？' : '采集这家货源的数据？',
      width: 520,
      content: (
        <div style={{ fontSize: 12.5, lineHeight: 1.9 }}>
          只采集<strong>数据</strong>：价格、运费、库存、属性、参数、包装信息。
          <br />
          <b>素材一张不动</b>——你做好的主图/规格图/详情图/视频不会被动。
          <br />如弹出 1688 登录或人机验证，请在该窗口完成；采集会等待并自动继续。
          {isPrimary
            ? <>采集后数据应用到商品（成本口径跟随主货源）。</>
            : <>只更新这一行的价格快照，<b>商品的规格列表不受影响</b>；
              要把成本切到这家，先「设为主货源」再采集。</>}
        </div>
      ),
      okText: '开始采集', cancelText: '取消',
      onOk: () => {
        setScrapingId(offerId)
        return mut.scrapeOffer.mutateAsync({ productId: product.id, offerId })
          .then((r) => {
            const miss = (r.missing_fields ?? []) as string[]
            message.success((isPrimary
              ? '已重新采集并应用到商品'
              : '已采集该货源快照')
              + '（素材未动）'
              + (miss.length ? `；本次未采到：${miss.join('、')}` : ''))
          })
          .catch((e: Error) => message.error(e.message))
          .finally(() => setScrapingId(null))
      },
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
                      <Tooltip title={specListTooltip(o)}>
                        <span className={o.is_cheapest ? 'price-suggest' : 'price-source'}>
                          {o.source_price_cents === null
                            ? '待确认'
                            : (o.price_min_cents !== null && o.price_max_cents !== null
                              && o.price_max_cents !== o.price_min_cents
                              ? `${fmt(o.price_min_cents)} ~ ${fmt(o.price_max_cents)}`
                              : fmt(o.source_price_cents))}
                        </span>
                      </Tooltip>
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
                      <button
                        type="button"
                        className="txt"
                        style={{ marginRight: 10 }}
                        disabled={scrapingId !== null}
                        onClick={() => scrapeOffer(o.id, o.is_primary)}
                      >
                        <SyncOutlined spin={scrapingId === o.id} /> 采集
                      </button>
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
