import { useEffect, useMemo, useState } from 'react'
import { App, Checkbox, Dropdown, InputNumber, Popconfirm, Tooltip } from 'antd'
import { ExclamationCircleFilled, ThunderboltOutlined } from '@ant-design/icons'
import { usePlanMutations } from '../api/planHooks'
import type { DraftSku, PlatformDraft, ProductPlans, SpecItem } from '../api/types'
import { CURRENCY_SYMBOLS, currencyRate, planFmt, planToCents } from '../utils/format'
import type { RateSource } from '../utils/format'

type View = 'all' | 'listed' | 'unlisted'

const W = { sel: 34, code: 92, img: 52, spec: 216, stock: 84, source: 78, price: 118, suggest: 84, listed: 96 }

/** SKU 在本平台的规格写法（优先用 localized_spec，空则回退基础规格） */
const specOf = (s: DraftSku): SpecItem[] =>
  (s.localized_spec?.length ? s.localized_spec : (s.work_spec?.length ? s.work_spec : (s.source_spec ?? [])))

const dimValue = (s: DraftSku, dimName?: string): string =>
  dimName ? (specOf(s).find((i) => i.name === dimName)?.value ?? '') : ''

interface Props {
  productId: number
  draft: PlatformDraft
  plans: ProductPlans
  settings?: RateSource
}

/** 平台方案级「规格上架子集」（V2.1 §6，本版新增核心）。
 *
 * 三层状态互不干扰：商品级（这个货在不在卖）/ 款式级（规格整体要不要做）/ 方案级（本平台要不要上）。
 * 未勾选的行灰显但不删除，随时能勾回来 —— 规格永远不会因为某个平台不上架而消失。
 */
export default function PlanSkuPane({ productId, draft, plans, settings }: Props) {
  const { message, modal } = App.useApp()
  const mut = usePlanMutations(productId)
  const [view, setView] = useState<View>('all')
  const [dim1Filter, setDim1Filter] = useState<string | null>(null)
  const [selected, setSelected] = useState<number[]>([])

  const dim1 = plans.spec_dims[0]
  const dim2 = plans.spec_dims[1]
  const skus = draft.skus

  const listedCount = skus.filter((s) => s.is_listed).length
  const unlistedCount = skus.length - listedCount

  /** 颜色芯片：每个取值下「本平台已上架 / 总数」，点芯片整组处理 */
  const chips = useMemo(() => {
    if (!dim1) return []
    return dim1.values.map((v) => {
      const rows = skus.filter((s) => dimValue(s, dim1.name) === v)
      return {
        value: v,
        count: rows.length,
        listed: rows.filter((s) => s.is_listed).length,
        image: rows.find((s) => s.spec_image_url)?.spec_image_url ?? null,
      }
    })
  }, [dim1, skus])

  const visible = useMemo(() => {
    let rows = skus
    if (view === 'listed') rows = rows.filter((s) => s.is_listed)
    if (view === 'unlisted') rows = rows.filter((s) => !s.is_listed)
    if (dim1Filter && dim1) rows = rows.filter((s) => dimValue(s, dim1.name) === dim1Filter)
    return rows
  }, [skus, view, dim1Filter, dim1])

  const onChecked = (sku: DraftSku, isListed: boolean) => {
    mut.patchSkus.mutate(
      { draftId: draft.id, updates: [{ product_sku_id: sku.id, is_listed: isListed }] },
      {
        onSuccess: () => message.success(
          `${sku.internal_sku_code} ${isListed ? '本平台上架' : '本平台不上架'}`),
        onError: (e) => message.error(e.message),
      })
  }

  const bulk = (rule: string, isListed: boolean, dim?: string, value?: string, tip?: string) => {
    mut.bulkListed.mutate(
      { draftId: draft.id, rule, is_listed: isListed, dim, value },
      {
        onSuccess: (r) => message.success(
          `${tip ?? '已更新'}：${r.updated} 个规格`),
        onError: (e) => message.error(e.message),
      })
  }

  const setListedForIds = (ids: number[], isListed: boolean) => {
    mut.patchSkus.mutate(
      {
        draftId: draft.id,
        updates: ids.map((id) => ({ product_sku_id: id, is_listed: isListed })),
      },
      {
        onSuccess: (r) => {
          message.success(isListed ? `已上架选中 ${r.updated} 个规格` : `已取消选中 ${r.updated} 个规格`)
          setSelected([])
        },
        onError: (e) => message.error(e.message),
      })
  }

  const setPrice = (sku: DraftSku, cents: number | null) => {
    mut.patchSkus.mutate(
      { draftId: draft.id, updates: [{ product_sku_id: sku.id, price_cents: cents }] },
      {
        onSuccess: () => message.success(cents === null
          ? `${sku.internal_sku_code} 改回方案默认价`
          : `${sku.internal_sku_code} 定价 ${planFmt(cents, draft.currency, settings)}`),
        onError: (e) => message.error(e.message),
      })
  }

  const adoptAllSuggested = () => {
    const updates = skus
      .filter((s) => s.is_listed && s.draft_suggested_cents !== null)
      .map((s) => ({ product_sku_id: s.id, price_cents: s.draft_suggested_cents }))
    if (updates.length === 0) { message.info('没有可采纳的建议价'); return }
    mut.patchSkus.mutate({ draftId: draft.id, updates }, {
      onSuccess: (r) => message.success(`已把 ${r.updated} 个上架规格的定价设为建议价`),
      onError: (e) => message.error(e.message),
    })
  }

  const deadListed = skus.filter((s) => s.is_listed && s.source_out_of_stock)

  return (
    <div className="drawer-pane fill">
      {/* ── 工具行：三视图 + 已上架计数 + 批量快捷方式 ── */}
      <div className="subset-bar">
        <div className="seg">
          <button type="button" className={view === 'all' ? 'on' : ''} onClick={() => setView('all')}>
            全部 {skus.length}
          </button>
          <button type="button" className={view === 'listed' ? 'on' : ''} onClick={() => setView('listed')}>
            已上架 {listedCount}
          </button>
          <button type="button" className={view === 'unlisted' ? 'on' : ''} onClick={() => setView('unlisted')}>
            未上架 {unlistedCount}
          </button>
        </div>

        <span className="pill blue no-dot">
          本平台已上架 {listedCount} / {skus.length} 个规格
        </span>

        {selected.length > 0 && (
          <>
            <button type="button" className="btn sm primary" onClick={() => setListedForIds(selected, true)}>
              上架选中 {selected.length}
            </button>
            <button type="button" className="btn sm" onClick={() => setListedForIds(selected, false)}>
              取消选中
            </button>
          </>
        )}

        <div className="sp">
          <button type="button" className="btn sm"
            onClick={() => bulk('all', true, undefined, undefined, '全部上架')}>
            全部上架
          </button>
          <button type="button" className="btn sm"
            onClick={() => bulk('all', false, undefined, undefined, '全部不上架')}>
            全部不上架
          </button>

          {dim2 && (
            <Dropdown
              trigger={['click']}
              menu={{
                items: [
                  { key: 'head', label: `按${dim2.name}批量（跨颜色一次处理）`, disabled: true },
                  ...dim2.values.flatMap((v) => [
                    { key: `on:${v}`, label: `所有「${v}」→ 上架` },
                    { key: `off:${v}`, label: `所有「${v}」→ 不上架` },
                  ]),
                ],
                onClick: ({ key }) => {
                  const [act, value] = key.split(':')
                  const on = act === 'on'
                  modal.confirm({
                    title: `把「${dim2.name} ${value}」的规格全部${on ? '上架' : '不上架'}？`,
                    content: `跨颜色一次性处理该${dim2.name}下的全部规格；只影响「${draft.platform_label}」这一个平台方案。`,
                    okText: on ? '全部上架' : '全部不上架',
                    cancelText: '取消',
                    onOk: () => bulk('spec_value', on, dim2.name, value,
                      `所有「${value}」已${on ? '上架' : '不上架'}`),
                  })
                },
              }}
            >
              <button type="button" className="btn sm">按{dim2.name}批量</button>
            </Dropdown>
          )}

          <Tooltip title="一键取消勾选所有「货源库存为 0」的规格——三个平台方案会一起处理">
            <button
              type="button"
              className={`btn sm${deadListed.length ? ' tinted' : ''}`}
              onClick={() => modal.confirm({
                title: '排除断货规格？',
                content: '会把所有平台方案里「货源库存为 0」的规格改为「本平台不上架」。'
                  + '规格本身不会删除，上游补货后可以再勾回来。',
                okText: '排除', cancelText: '取消',
                onOk: () => mut.excludeOutOfStock.mutate(undefined, {
                  onSuccess: (r) => message.success(`已在全部平台取消勾选 ${r.updated} 个断货规格`),
                  onError: (e) => message.error(e.message),
                }),
              })}
            >
              <ThunderboltOutlined /> 排除断货规格{deadListed.length ? `（${deadListed.length}）` : ''}
            </button>
          </Tooltip>

          <Tooltip title="把全部已上架规格的定价一次性设为系统算出的建议价">
            <button type="button" className="btn sm" onClick={adoptAllSuggested}>
              采纳建议价
            </button>
          </Tooltip>
        </div>
      </div>

      {/* ── 颜色芯片：点芯片后整组上架 / 整组下架（复用熟悉的交互） ── */}
      {dim1 && chips.length > 1 && (
        <div className="matrix-bar">
          <button
            type="button"
            className={`chip matrix-dim${dim1Filter === null ? ' on' : ''}`}
            onClick={() => setDim1Filter(null)}
          >
            全部{dim1.name}
          </button>
          {chips.map((c) => (
            <button
              key={c.value}
              type="button"
              className={`chip${dim1Filter === c.value ? ' on' : ''}`}
              style={{ padding: '2px 9px 2px 2px' }}
              onClick={() => setDim1Filter(dim1Filter === c.value ? null : c.value)}
              title={`「${c.value}」本平台上架 ${c.listed}/${c.count}`}
            >
              {c.image
                ? <img src={c.image} width={26} height={26}
                    style={{ borderRadius: 6, objectFit: 'cover' }} alt="" />
                : <span style={{
                  display: 'inline-block', width: 26, height: 26,
                  borderRadius: 6, background: 'var(--fill-2)',
                }} />}
              <span>{c.value}</span>
              <span className={`cnt-num${c.listed === c.count ? ' on' : ''}`}>{c.listed}/{c.count}</span>
            </button>
          ))}
        </div>
      )}

      {dim1 && dim1Filter !== null && (
        <div className="group-bar">
          <span>
            已选「{dim1Filter}」整组 —— 一次性处理该{dim1.name}下的全部{dim2 ? dim2.name : '规格'}：
          </span>
          <button type="button" className="btn sm primary"
            onClick={() => bulk('spec_value', true, dim1.name, dim1Filter, `「${dim1Filter}」已整组上架`)}>
            整组上架
          </button>
          <button type="button" className="btn sm"
            onClick={() => bulk('spec_value', false, dim1.name, dim1Filter, `「${dim1Filter}」已整组下架`)}>
            整组下架
          </button>
          <button type="button" className="btn sm" onClick={() => setDim1Filter(null)}>取消选择</button>
        </div>
      )}

      {/* ── 规格表 ── */}
      <div className="tbl-wrap fill">
        <table className="tbl" style={{ width: '100%' }}>
          <colgroup>
            <col style={{ width: W.sel }} /><col style={{ width: W.code }} />
            <col style={{ width: W.img }} /><col style={{ width: W.spec }} />
            <col style={{ width: W.source }} /><col style={{ width: W.stock }} />
            <col style={{ width: W.price }} /><col style={{ width: W.suggest }} />
            <col style={{ width: W.listed }} /><col />
          </colgroup>
          <thead>
            <tr>
              <th className="c">
                <Checkbox
                  indeterminate={selected.length > 0 && selected.length < visible.length}
                  checked={visible.length > 0 && selected.length === visible.length}
                  onChange={(e) => setSelected(e.target.checked ? visible.map((s) => s.id) : [])}
                />
              </th>
              <th>SKU 编码</th>
              <th className="grp c">规格图</th>
              <th className="grp">规格（本平台写法）</th>
              <th className="r">货源价</th>
              <th className="r">库存</th>
              <th className="r acc">本平台定价</th>
              <th className="r">建议价</th>
              <th className="r">本平台上架</th>
              <th className="r">操作</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((s) => {
              const dead = s.source_out_of_stock
              const cls = [
                !s.is_listed ? 'sku-unlisted' : '',
                dead && s.is_listed ? 'sku-dead' : '',
              ].filter(Boolean).join(' ')
              return (
                <tr key={s.id} className={cls}>
                  <td className="c">
                    <Checkbox
                      checked={selected.includes(s.id)}
                      onChange={(e) => setSelected(e.target.checked
                        ? [...selected, s.id] : selected.filter((x) => x !== s.id))}
                    />
                  </td>
                  <td><span className="cell-in mono">{s.internal_sku_code}</span></td>
                  <td className="grp c">
                    {s.spec_image_url
                      ? <img src={s.spec_image_url} width={30} height={30}
                          style={{ borderRadius: 7, objectFit: 'cover' }} alt="" />
                      : <span className="tag" style={{ color: 'var(--red-ink)' }}>缺图</span>}
                  </td>
                  <td className="grp">
                    <span className="line1"
                      title={specOf(s).map((i) => `${i.name}：${i.value}`).join(' / ')}>
                      {specOf(s).map((i) => `${i.name}：${i.value}`).join(' / ') || s.spec_display}
                    </span>
                  </td>
                  <td className="r">
                    <span className="price-source">{planFmt(s.source_unit_price_cents, 'CNY', settings)}</span>
                  </td>
                  <td className="r">
                    {dead
                      ? <Tooltip title="上游该规格库存为 0，建议本平台先不上架">
                        <span className="pill red no-dot">断货</span>
                      </Tooltip>
                      : <span className="num-cell stock-calm">{s.source_stock ?? '—'}</span>}
                  </td>
                  <td className="r acc">
                    <PlanPriceCell sku={s} currency={draft.currency} settings={settings}
                      onCommit={(cents) => setPrice(s, cents)} />
                    {s.draft_below_min && (
                      <Tooltip title="低于建议最低价，就绪度里会扣分">
                        <ExclamationCircleFilled style={{ color: 'var(--red-ink)', marginLeft: 4 }} />
                      </Tooltip>
                    )}
                  </td>
                  <td className="r">
                    <span className="price-suggest">{planFmt(s.draft_suggested_cents, 'CNY', settings)}</span>
                  </td>
                  <td className="r">
                    <Checkbox checked={s.is_listed} onChange={(e) => onChecked(s, e.target.checked)}>
                      <span style={{
                        fontSize: 11.5,
                        color: s.is_listed ? 'var(--green-ink)' : 'var(--label-3)',
                      }}>
                        {s.is_listed ? '上架' : '未上架'}
                      </span>
                    </Checkbox>
                  </td>
                  <td className="r">
                    <div className="row-act">
                      <button type="button" className="txt" onClick={() => onChecked(s, !s.is_listed)}>
                        {s.is_listed ? '不上架' : '上架'}
                      </button>
                    </div>
                  </td>
                </tr>
              )
            })}
            {visible.length === 0 && (
              <tr><td colSpan={10}><div className="empty">这个视图下没有规格</div></td></tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="pager">
        <span>
          视图：{view === 'all' ? '全部' : view === 'listed' ? '已上架' : '未上架'}
          {dim1Filter ? ` · ${dim1.name}=${dim1Filter}` : ''}
          {' '}· 共 {visible.length} 行
        </span>
        <span className="grow" />
        <Popconfirm
          title="清空本平台的全部勾选？"
          description="规格不会被删除，只是本平台先都不上架。"
          okText="清空" cancelText="取消"
          onConfirm={() => bulk('all', false, undefined, undefined, '已清空本平台勾选')}
        >
          <button type="button" className="btn sm ghost">清空本平台勾选</button>
        </Popconfirm>
      </div>
    </div>
  )
}

/** 方案定价单元格：显示与编辑都走方案币种，落库仍是人民币分。 */
function PlanPriceCell({
  sku, currency, settings, onCommit,
}: {
  sku: DraftSku
  currency: string
  settings?: RateSource
  onCommit: (cents: number | null) => void
}) {
  const toDisplay = (cents: number | null) => (cents === null ? null
    : Number(((cents / 100) * currencyRate(currency, settings)).toFixed(2)))
  const [val, setVal] = useState<number | null>(toDisplay(sku.draft_price_cents))

  useEffect(() => {
    setVal(toDisplay(sku.draft_price_cents))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sku.draft_price_cents, currency])

  return (
    <InputNumber
      size="small"
      min={0}
      step={0.1}
      style={{ width: 104 }}
      prefix={CURRENCY_SYMBOLS[currency] ?? ''}
      value={val}
      placeholder="默认价"
      onChange={(v) => setVal(v === undefined ? null : (v as number))}
      onBlur={() => {
        const cents = planToCents(val, currency, settings)
        if (cents !== sku.draft_price_cents) onCommit(cents)
      }}
    />
  )
}
