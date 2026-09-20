import { Fragment, useState } from 'react'
import { App, Checkbox, Modal, Tooltip } from 'antd'
import {
  CaretRightOutlined, ReloadOutlined, SyncOutlined, WarningOutlined,
} from '@ant-design/icons'
import { useRefreshStatus, useSourceChanges, useSourceMonitor } from '../api/hooks'
import { useSourceMutations } from '../api/planHooks'
import { useQuery } from '@tanstack/react-query'
import { api, qs } from '../api/client'
import type { MonitorRow } from '../api/types'
import { useCurrency } from '../utils/currency'

type Tab = 'monitor' | 'changes'

const SEVERITY_TONE: Record<string, string> = {
  important: 'red', notice: 'orange', good: 'green',
}

interface SpecRow {
  sku_id: number
  internal_sku_code: string
  spec: string
  source_price_cents: number | null
  prev_price_cents: number | null
  price_delta_cents: number | null
  stock: number | null
  stock_status: string
  out_of_stock: boolean
  captured_at: string | null
  listing: string
}

const LISTING_LABEL: Record<string, string> = {
  listed: '已上架', unlisted: '未上架', delisted: '下架', paused: '暂停',
}

function deltaNode(delta: number | null | undefined,
                    fmt: (cents: number | null | undefined) => string) {
  if (delta === null || delta === undefined || delta === 0) {
    return <span className="delta-flat">—</span>
  }
  const up = delta > 0
  return (
    <span className={up ? 'delta-up' : 'delta-down'}>
      {up ? '↑' : '↓'}{fmt(Math.abs(delta))}
    </span>
  )
}

/** 货源监看（V2.1 §9/F7/F8/F9）：一行一个货源；**点行展开能看到每条规格**的
 *  当前价/涨跌/库存/是否断货 —— 断货常常只有某几个规格，只看商品级看不出是哪个。 */
export default function SourceMonitorPage() {
  // 金额跟随顶栏币种选择器（原来写死 ¥）
  const { fmt } = useCurrency()
  const { message, modal } = App.useApp()
  const [library, setLibrary] = useState<'domestic' | 'overseas'>('domestic')
  const [tab, setTab] = useState<Tab>('monitor')
  const [q, setQ] = useState('')
  const [selected, setSelected] = useState<number[]>([])
  const [expanded, setExpanded] = useState<number | null>(null)

  const { data: monitor, isLoading } = useSourceMonitor(library, q || undefined)
  const { data: changes } = useSourceChanges(library)
  const { data: refresh } = useRefreshStatus()
  const mut = useSourceMutations()

  const rows = monitor?.items ?? []
  const staleCount = new Set(rows.filter((r) => r.stale).map((r) => r.product_id)).size
  const deadSpecCount = rows.reduce((n, r) => n + (r.out_of_stock_specs ?? 0), 0)
  const selectedProductIds = Array.from(new Set(
    rows.filter((r) => selected.includes(r.offer_id)).map((r) => r.product_id)))

  const startBatchRefresh = async () => {
    if (selectedProductIds.length === 0) { message.warning('先勾选要刷新的货源'); return }
    try {
      const est = await mut.estimate.mutateAsync(selectedProductIds)
      modal.confirm({
        title: '批量重新采集',
        width: 520,
        content: (
          <div style={{ fontSize: 12.5, lineHeight: 1.9 }}>
            将刷新 <b>{est.count}</b> 条商品 · 预计 <b>{est.minutes}</b> 分钟
            （每条间隔 {est.default_interval_seconds} 秒）<br />
            可能消耗 Firecrawl 额度最多 <b>{est.firecrawl_max * est.count}</b> 次
            （国内商品本地采集失败才会走云端）<br />
            <span style={{ color: 'var(--label-3)' }}>
              只更新采集数据（货源价/库存/运费/上游状态），
              你整理过的标题、描述、备注、规格一个字都不会动。
            </span>
          </div>
        ),
        okText: '开始刷新', cancelText: '取消',
        onOk: () => mut.startRefresh.mutateAsync(selectedProductIds)
          .then(() => { message.success('已开始刷新，进度显示在下方'); setSelected([]) })
          .catch((e: Error) => message.error(e.message)),
      })
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  return (
    <div className="scroller tight">
      <div className="toolbar">
        <div className="seg">
          <button type="button" className={library === 'domestic' ? 'on' : ''}
            onClick={() => { setLibrary('domestic'); setSelected([]); setExpanded(null) }}>国内货源</button>
          <button type="button" className={library === 'overseas' ? 'on' : ''}
            onClick={() => { setLibrary('overseas'); setSelected([]); setExpanded(null) }}>海外货源</button>
        </div>
        <div className="div" />
        <div className="tabs" style={{ margin: 0 }}>
          <button type="button" className={tab === 'monitor' ? 'on' : ''} onClick={() => setTab('monitor')}>
            货源监看<span className="cnt">{rows.length}</span>
          </button>
          <button type="button" className={tab === 'changes' ? 'on' : ''} onClick={() => setTab('changes')}>
            变更记录<span className="cnt">{changes?.items.length ?? 0}</span>
          </button>
        </div>
        <div className="div" />
        <label className="search">
          <input placeholder="搜货号 / 标题" value={q} onChange={(e) => setQ(e.target.value)} />
        </label>
        <div className="grow" />
        <span className="pill gray no-dot">共 {rows.length} 个货源</span>
        {deadSpecCount > 0 && (
          <Tooltip title="这些商品有个别规格已断货 —— 展开对应行看是哪几个规格">
            <span className="pill red no-dot">断货规格 {deadSpecCount}</span>
          </Tooltip>
        )}
        {staleCount > 0 && (
          <Tooltip title={`超过 ${monitor?.stale_days ?? 15} 天没刷新的商品数（设置页可调阈值）`}>
            <span className="pill orange no-dot">陈旧 {staleCount}</span>
          </Tooltip>
        )}
        <button type="button" className="btn sm tinted" onClick={startBatchRefresh}
          disabled={selectedProductIds.length === 0 || refresh?.status === 'running'}>
          <SyncOutlined /> 刷新选中（{selectedProductIds.length}）
        </button>
        {refresh?.status === 'running' && (
          <button type="button" className="btn sm danger-ghost"
            onClick={() => mut.cancelRefresh.mutateAsync()
              .then(() => message.info('已取消刷新'))
              .catch((e: Error) => message.error(e.message))}>
            取消刷新
          </button>
        )}
      </div>

      {refresh && refresh.status !== 'idle' && (
        <div className="tool-row2">
          <span className={`pill ${refresh.status === 'running' ? 'blue' : 'gray'} no-dot`}>
            {refresh.status === 'running' ? '刷新中' : refresh.status === 'done' ? '已完成' : '已取消'}
          </span>
          {refresh.status === 'running' && (
            <>
              <span style={{ fontSize: 12 }}>
                {refresh.done} / {refresh.total} 条
                {refresh.current_code ? ` · 正在处理 ${refresh.current_code}` : ''}
              </span>
              <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>
                {refresh.stage}{refresh.remaining > 0 ? ` · 约还需 ${refresh.eta_minutes} 分钟` : ''}
              </span>
            </>
          )}
          <div className="grow" />
          {(refresh.results.length > 0 || refresh.errors.length > 0) && (
            <button type="button" className="btn sm"
              onClick={() => modal.info({
                title: '刷新结果',
                width: 640,
                content: (
                  <div style={{ maxHeight: 380, overflow: 'auto', fontSize: 12.5 }}>
                    {refresh.results.map((r) => (
                      <div key={r.product_id} style={{ padding: '3px 0' }}>
                        <b>{r.product_code}</b>
                        {r.change_labels.length > 0
                          ? <span style={{ color: 'var(--orange-ink)' }}> · {r.change_labels.join('、')}</span>
                          : <span style={{ color: 'var(--green-ink)' }}> · 无变化</span>}
                      </div>
                    ))}
                    {refresh.errors.map((e) => (
                      <div key={e.product_id} style={{ padding: '3px 0', color: 'var(--red-ink)' }}>
                        <b>{e.product_code}</b> · {e.error}
                      </div>
                    ))}
                  </div>
                ),
              })}
            >
              看结果（{refresh.results.length} 成功 / {refresh.errors.length} 失败）
            </button>
          )}
        </div>
      )}

      {tab === 'monitor' ? (
        <div className="tbl-wrap fill">
          <table className="tbl" style={{ minWidth: 1240 }}>
            <colgroup>
              <col style={{ width: 34 }} /><col style={{ width: 34 }} />
              <col style={{ width: 96 }} /><col style={{ width: 230 }} />
              <col style={{ width: 140 }} /><col style={{ width: 96 }} />
              <col style={{ width: 104 }} /><col style={{ width: 84 }} />
              <col style={{ width: 100 }} /><col style={{ width: 92 }} />
              <col style={{ width: 132 }} /><col style={{ width: 128 }} />
              <col style={{ width: 156 }} /><col />
            </colgroup>
            <thead>
              <tr>
                <th className="c" />
                <th className="c">
                  <Checkbox
                    checked={rows.length > 0 && selected.length === rows.length}
                    indeterminate={selected.length > 0 && selected.length < rows.length}
                    onChange={(e) => setSelected(e.target.checked ? rows.map((r) => r.offer_id) : [])}
                  />
                </th>
                <th>货号</th>
                <th>商品标题</th>
                <th>上游店铺</th>
                <th className="r">货源价</th>
                <th className="r">较上次</th>
                <th className="r">运费</th>
                <th className="r">较上次</th>
                <th className="r">上游库存</th>
                <th>规格状态</th>
                <th>上游状态</th>
                <th>上次采集时间</th>
                <th className="r">操作</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <Fragment key={r.offer_id}>
                  <tr
                    className={[
                      r.out_of_stock ? 'sku-dead' : '',
                      r.stale ? 'ghost' : '',
                      expanded === r.product_id ? 'open' : '',
                    ].filter(Boolean).join(' ')}
                  >
                    <td className="c">
                      <button
                        type="button"
                        className="caret-btn"
                        title={expanded === r.product_id ? '收起规格明细' : '展开看每条规格（哪个规格断货/涨价）'}
                        onClick={() => setExpanded(expanded === r.product_id ? null : r.product_id)}
                        style={{ transform: expanded === r.product_id ? 'rotate(90deg)' : undefined }}
                      >
                        <CaretRightOutlined style={{ fontSize: 11 }} />
                      </button>
                    </td>
                    <td className="c">
                      <Checkbox
                        checked={selected.includes(r.offer_id)}
                        onChange={(e) => setSelected(e.target.checked
                          ? [...selected, r.offer_id] : selected.filter((x) => x !== r.offer_id))}
                      />
                    </td>
                    <td>
                      <span className="cell-in mono">{r.product_code}</span>
                      {r.is_primary && <span className="tag" style={{ marginLeft: 4 }}>主</span>}
                    </td>
                    <td><span className="line1" title={r.title ?? ''}>{r.title || '—'}</span></td>
                    <td><span className="line1" title={r.supplier_name ?? ''}>{r.supplier_name ?? '—'}</span></td>
                    <td className="r">
                      <span className="price-source">
                        {r.source_price_cents === null ? '待确认' : fmt(r.source_price_cents)}
                      </span>
                    </td>
                    <td className="r">{deltaNode(r.price_delta_cents, fmt)}</td>
                    <td className="r">
                      {r.shipping_fee_cents === null ? '—' : fmt(r.shipping_fee_cents)}
                    </td>
                    <td className="r">{deltaNode(r.shipping_delta_cents, fmt)}</td>
                    <td className="r">
                      {r.out_of_stock
                        ? <span className="pill red no-dot">全断货</span>
                        : (r.stock === null
                          ? <span className="mute">—</span>
                          : <span className="num-cell stock-calm">{r.stock}</span>)}
                    </td>
                    <td>
                      {/* 规格级：不用展开就能看出有没有个别规格断货/涨价 */}
                      {(r.out_of_stock_specs ?? 0) > 0 && (
                        <Tooltip title={`断货规格：${(r.out_of_stock_names ?? []).join('、')}`}>
                          <span className="pill red no-dot" style={{ marginRight: 4 }}>
                            {r.out_of_stock_specs}/{r.total_specs} 断货
                          </span>
                        </Tooltip>
                      )}
                      {(r.price_changed_specs ?? 0) > 0 && (
                        <Tooltip title={`价格变动规格：${(r.changed_names ?? []).join('、')}`}>
                          <span className="pill orange no-dot">
                            {r.price_changed_specs} 个变价
                          </span>
                        </Tooltip>
                      )}
                      {(r.out_of_stock_specs ?? 0) === 0 && (r.price_changed_specs ?? 0) === 0 && (
                        <span className="mute">{r.total_specs} 个规格正常</span>
                      )}
                    </td>
                    <td><span className="line1" title={r.upstream_status ?? ''}>{r.upstream_status ?? '—'}</span></td>
                    <td style={{ fontSize: 11.5, color: r.stale ? 'var(--orange-ink)' : 'var(--label-3)' }}>
                      {r.last_captured_at
                        ? new Date(r.last_captured_at).toLocaleString('zh-CN', {
                          month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
                        })
                        : '还没采集过'}
                      {r.stale && <span className="tag" style={{ marginLeft: 4 }}>陈旧</span>}
                    </td>
                    <td className="r">
                      <div className="row-act">
                        <button
                          type="button"
                          className="txt"
                          onClick={() => mut.refreshOne.mutate(r.product_id, {
                            onSuccess: (res) => message.success(
                              `${r.product_code} 已重新采集${res.change_labels.length
                                ? `：${res.change_labels.join('、')}` : '（无变化）'}`),
                            onError: (e) => message.error(e.message),
                          })}
                        >
                          <ReloadOutlined /> 重新采集
                        </button>
                      </div>
                    </td>
                  </tr>
                  {expanded === r.product_id && (
                    <tr className="child grp-end">
                      <td colSpan={14} style={{ padding: 0 }}>
                        <SpecDetail productId={r.product_id} productCode={r.product_code} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
              {!isLoading && rows.length === 0 && (
                <tr>
                  <td colSpan={14}>
                    <div className="empty">
                      <b>这个库还没有货源记录</b>
                      <div>导入商品后会出现在这里</div>
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="tbl-wrap fill">
          <table className="tbl" style={{ minWidth: 980 }}>
            <colgroup>
              <col style={{ width: 150 }} /><col style={{ width: 88 }} />
              <col style={{ width: 112 }} /><col style={{ width: 96 }} />
              <col style={{ width: 240 }} /><col />
            </colgroup>
            <thead>
              <tr>
                <th>时间</th><th>严重度</th><th>变化</th><th>货号</th>
                <th>商品</th><th>详情</th>
              </tr>
            </thead>
            <tbody>
              {(changes?.items ?? []).map((c) => (
                <tr key={c.id}>
                  <td style={{ fontSize: 11.5, color: 'var(--label-3)' }}>
                    {c.changed_at ? new Date(c.changed_at).toLocaleString('zh-CN') : '—'}
                  </td>
                  <td>
                    <span className={`pill ${SEVERITY_TONE[c.severity] ?? 'gray'}`}>{c.severity_label}</span>
                  </td>
                  <td>{c.change_label}</td>
                  <td><span className="cell-in mono">{c.product_code}</span></td>
                  <td><span className="line1" title={c.title ?? ''}>{c.title || '—'}</span></td>
                  <td style={{ fontSize: 12 }}>
                    {c.before || c.after ? (
                      <span>
                        <span className="price-source">{c.before ?? '—'}</span>
                        <span style={{ color: 'var(--label-4)', margin: '0 6px' }}>→</span>
                        <span style={{ fontWeight: 600 }}>{c.after ?? '—'}</span>
                      </span>
                    ) : (c.note || '—')}
                    {c.note && (c.before || c.after) && (
                      <span style={{ color: 'var(--label-3)', marginLeft: 8 }}>（{c.note}）</span>
                    )}
                  </td>
                </tr>
              ))}
              {(changes?.items ?? []).length === 0 && (
                <tr>
                  <td colSpan={6}>
                    <div className="empty">
                      <b>还没有变更记录</b>
                      <div>第一次「重新采集」会建立基线，之后每次变化都会记在这里</div>
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      <div className="pager">
        <span>
          {tab === 'monitor'
            ? '点行首三角展开可看到每条规格的价与库存（断货/变价会排在前面）；刷新是手动的，批量走每条间隔 10 秒的限速队列'
            : `按时间倒序 · 共 ${changes?.items.length ?? 0} 条变更`}
        </span>
        <span className="grow" />
        {deadSpecCount > 0 && tab === 'monitor' && (
          <span style={{ color: 'var(--red-ink)' }}>
            <WarningOutlined /> 有 {deadSpecCount} 个规格已断货
          </span>
        )}
      </div>
    </div>
  )
}

/** 展开行：该商品每条规格的当前价 / 涨跌 / 库存 / 本地上架状态 */
function SpecDetail({ productId, productCode }: { productId: number; productCode: string }) {
  const { fmt } = useCurrency()
  const { data, isLoading } = useQuery({
    queryKey: ['source-specs', productId],
    queryFn: () => api.get<{
      specs: SpecRow[]
      summary: { total_specs: number; out_of_stock_specs: number }
    }>(`/api/sources/specs/${productId}${qs({})}`),
  })
  if (isLoading) {
    return <div style={{ padding: '10px 18px', color: 'var(--label-3)' }}>加载 {productCode} 的规格…</div>
  }
  const specs = data?.specs ?? []
  if (specs.length === 0) {
    return <div style={{ padding: '10px 18px', color: 'var(--label-3)' }}>这个商品没有规格数据</div>
  }
  return (
    <table className="tbl auto" style={{ background: 'var(--bg-card-sunk)' }}>
      <colgroup>
        <col style={{ width: 108 }} /><col style={{ width: 300 }} />
        <col style={{ width: 96 }} /><col style={{ width: 96 }} />
        <col style={{ width: 92 }} /><col style={{ width: 92 }} />
        <col style={{ width: 96 }} /><col />
      </colgroup>
      <thead>
        <tr>
          <th style={{ paddingLeft: 18 }}>SKU 编码</th>
          <th>规格</th>
          <th className="r">货源价</th>
          <th className="r">较上次</th>
          <th className="r">库存</th>
          <th>状态</th>
          <th>本地上架</th>
          <th>上次采集</th>
        </tr>
      </thead>
      <tbody>
        {specs.map((s) => (
          <tr key={s.sku_id} className={s.out_of_stock ? 'sku-dead' : ''}>
            <td style={{ paddingLeft: 18 }}><span className="cell-in mono">{s.internal_sku_code}</span></td>
            <td><span className="line1" title={s.spec}>{s.spec}</span></td>
            <td className="r">
              <span className="price-source">
                {s.source_price_cents === null ? '待确认' : fmt(s.source_price_cents)}
              </span>
            </td>
            <td className="r">{deltaNode(s.price_delta_cents, fmt)}</td>
            <td className="r">
              {s.stock === null
                ? <span className="mute">—</span>
                : <span className="num-cell stock-calm">{s.stock}</span>}
            </td>
            <td>
              {s.out_of_stock
                ? <span className="pill red no-dot">断货</span>
                : <span className="pill green no-dot">有货</span>}
            </td>
            <td className="mute">{LISTING_LABEL[s.listing] ?? s.listing}</td>
            <td style={{ fontSize: 11.5, color: 'var(--label-3)' }}>
              {s.captured_at
                ? new Date(s.captured_at).toLocaleString('zh-CN', {
                  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
                })
                : '—'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
