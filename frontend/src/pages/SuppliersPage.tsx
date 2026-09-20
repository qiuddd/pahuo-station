import { Fragment, useState } from 'react'
import { App, Input, Modal, Tooltip } from 'antd'
import { EditOutlined } from '@ant-design/icons'
import { useSupplierProducts, useSuppliers } from '../api/hooks'
import { useSourceMutations } from '../api/planHooks'
import type { SupplierRow } from '../api/types'
import { useCurrency } from '../utils/currency'

/** 供应商管理（V2.1 §8/F13）：列表 + 名下商品数 + 健康度（近 30 天涨价/断货）+ 备注。
 *
 * 备注专门用来记「这家发货快」「这家包装差」这类只有脑子里才有的经验。
 */
export default function SuppliersPage() {
  // 金额跟随顶栏币种选择器（原来写死 ¥）
  const { fmt } = useCurrency()
  const { message } = App.useApp()
  const { data: suppliers, isLoading } = useSuppliers()
  const mut = useSourceMutations()
  const [editing, setEditing] = useState<SupplierRow | null>(null)
  const [note, setNote] = useState('')
  const [expanded, setExpanded] = useState<number | null>(null)

  const rows = suppliers ?? []
  const totalProducts = rows.reduce((sum, r) => sum + r.product_count, 0)

  const saveNote = () => {
    if (!editing) return
    mut.saveSupplierNotes.mutate(
      { supplierId: editing.id, notes: note },
      {
        onSuccess: () => { message.success('备注已保存'); setEditing(null) },
        onError: (e) => message.error(e.message),
      })
  }

  return (
    <div className="scroller tight">
      <div className="toolbar">
        <span className="sect-t" style={{ margin: 0 }}>供应商</span>
        <span className="pill gray no-dot">{rows.length} 家</span>
        <span className="pill gray no-dot">名下商品合计 {totalProducts}</span>
        <div className="grow" />
        <Tooltip title="健康度统计的是近 30 天内这家货源的涨价次数与断货次数">
          <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>
            健康度 = 近 30 天涨价 / 断货次数
          </span>
        </Tooltip>
      </div>

      <div className="tbl-wrap fill">
        <table className="tbl" style={{ width: '100%', minWidth: 940 }}>
          <thead>
            <tr>
              <th style={{ width: 190 }}>店铺 / 公司</th>
              <th style={{ width: 110 }}>店铺 ID</th>
              <th className="r" style={{ width: 96 }}>名下商品</th>
              <th className="r" style={{ width: 96 }}>累计采集</th>
              <th className="r" style={{ width: 110 }}>近30天涨价</th>
              <th className="r" style={{ width: 110 }}>近30天断货</th>
              <th>备注</th>
              <th className="r" style={{ width: 90 }}>操作</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <Fragment key={s.id}>
                <tr
                  onClick={() => setExpanded(expanded === s.id ? null : s.id)}
                  style={{ cursor: 'pointer' }}
                  className={expanded === s.id ? 'open' : ''}
                  title="点这一行看名下商品"
                >
                  <td>
                    <span className="line1">{s.shop_name || s.company_name || `供应商 #${s.id}`}</span>
                  </td>
                  <td><span className="cell-in mono">{s.shop_id ?? '—'}</span></td>
                  <td className="r"><span className="num-cell">{s.product_count}</span></td>
                  <td className="r"><span className="num-cell">{s.capture_count}</span></td>
                  <td className="r">
                    {s.price_up_30d > 0
                      ? <span className="pill red no-dot">{s.price_up_30d} 次</span>
                      : <span className="mute">0</span>}
                  </td>
                  <td className="r">
                    {s.out_of_stock_30d > 0
                      ? <span className="pill orange no-dot">{s.out_of_stock_30d} 次</span>
                      : <span className="mute">0</span>}
                  </td>
                  <td>
                    {s.notes
                      ? <span className="line1" title={s.notes}>{s.notes}</span>
                      : <span className="mute">—</span>}
                  </td>
                  <td className="r">
                    <div className="row-act">
                      <button
                        type="button"
                        className="txt"
                        onClick={(e) => {
                          e.stopPropagation()
                          setEditing(s); setNote(s.notes ?? '')
                        }}
                      >
                        <EditOutlined /> 备注
                      </button>
                    </div>
                  </td>
                </tr>
                {expanded === s.id && (
                  <tr className="child grp-end">
                    <td colSpan={8} style={{ padding: 0 }}>
                      <SupplierProducts supplierId={s.id} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
            {!isLoading && rows.length === 0 && (
              <tr>
                <td colSpan={8}>
                  <div className="empty">
                    <b>还没有供应商记录</b>
                    <div>商品入库时会自动记下店铺/公司，这里就会出现</div>
                  </div>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="pager">
        <span>{expanded ? '再点一次该行收起' : '点任意一行展开它名下的商品'}</span>
      </div>

      <Modal
        open={editing !== null}
        title={`备注 · ${editing?.shop_name || editing?.company_name || ''}`}
        onCancel={() => setEditing(null)}
        onOk={saveNote}
        okText="保存"
        cancelText="取消"
        width={520}
      >
        <div className="fld">
          <label>只有你知道的经验（如：这家发货快 / 这家包装差 / 老板好说话）</label>
          <Input.TextArea
            rows={4}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="这家发货快，包装稍微简陋"
          />
        </div>
      </Modal>
    </div>
  )
}

/** 展开行：这家供应商名下的商品 */
function SupplierProducts({ supplierId }: { supplierId: number }) {
  const { fmt } = useCurrency()      // 金额跟随顶栏币种选择器
  const { data, isLoading } = useSupplierProducts(supplierId)
  if (isLoading) return <div style={{ padding: '10px 16px', color: 'var(--label-3)' }}>加载中…</div>
  const rows = data ?? []
  if (rows.length === 0) {
    return <div style={{ padding: '10px 16px', color: 'var(--label-3)' }}>这家名下还没有商品</div>
  }
  return (
    <table className="tbl auto" style={{ background: 'var(--bg-card-sunk)' }}>
      <thead>
        <tr>
          <th style={{ width: 96 }}>货号</th>
          <th>商品标题</th>
          <th style={{ width: 88 }}>库</th>
          <th className="r" style={{ width: 80 }}>规格数</th>
          <th className="r" style={{ width: 110 }}>最低货源价</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((p) => (
          <tr key={p.id}>
            <td><span className="cell-in mono">{p.product_code}</span></td>
            <td><span className="line1">{p.title || '—'}</span></td>
            <td>{p.library === 'domestic' ? '国内' : '海外'}</td>
            <td className="r"><span className="num-cell">{p.sku_count}</span></td>
            <td className="r">
              {p.min_source_price_cents === null ? '—' : fmt(p.min_source_price_cents)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
