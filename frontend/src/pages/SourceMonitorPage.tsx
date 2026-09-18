import { useState } from 'react'
import { App, Checkbox, Modal, Tooltip } from 'antd'
import { ReloadOutlined, SyncOutlined, WarningOutlined } from '@ant-design/icons'
import { useSourceChanges, useSourceMonitor, useRefreshStatus } from '../api/hooks'
import { useSourceMutations } from '../api/planHooks'
import type { MonitorRow } from '../api/types'
import { fmtCents } from '../utils/format'

type Tab = 'monitor' | 'changes'

const SEVERITY_TONE: Record<string, string> = {
  important: 'red', notice: 'orange', good: 'green',
}

function deltaNode(delta: number | null | undefined, unit = '¥') {
  if (delta === null || delta === undefined || delta === 0) {
    return <span className="delta-flat">—</span>
  }
  const up = delta > 0
  return (
    <span className={up ? 'delta-up' : 'delta-down'}>
      {up ? '↑' : '↓'}{unit}{fmtCents(Math.abs(delta))}
    </span>
  )
}

/** 货源监看（V2.1 §9/F7+F8+F9）：一行一个货源，低频手动刷新、纯展示、不算利润。
 *
 * 守既有红线：只做手动刷新（单个 + 批量），批量走现有 10 秒限速队列，
 * 刷新前提示条数/时长/额度，绝不覆盖 work_* 工作数据。
 */
export default function SourceMonitorPage() {
  const { message, modal } = App.useApp()
  const [library, setLibrary] = useState<'domestic' | 'overseas'>('domestic')
  const [tab, setTab] = useState<Tab>('monitor')
  const [q, setQ] = useState('')
  const [selected, setSelected] = useState<number[]>([])

  const { data: monitor, isLoading } = useSourceMonitor(library, q || undefined)
  const { data: changes } = useSourceChanges(library)
  const { data: refresh } = useRefreshStatus()
  const mut = useSourceMutations()

  const rows = monitor?.items ?? []
  const staleCount = new Set(rows.filter((r) => r.stale).map((r) => r.product_id)).size
  const deadCount = rows.filter((r) => r.out_of_stock).length

  /** 选中商品的去重 id（一行一个货源，可能同一商品多行） */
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
            onClick={() => { setLibrary('domestic'); setSelected([]) }}>国内货源</button>
          <button type="button" className={library === 'overseas' ? 'on' : ''}
            onClick={() => { setLibrary('overseas'); setSelected([]) }}>海外货源</button>
        </div>
        <div className="tabs" style={{ marginLeft: 8 }}>
          <button type="button" className={tab === 'monitor' ? 'on' : ''} onClick={() => setTab('monitor')}>
            货源监看<span className="cnt">{rows.length}</span>
          </button>
          <button type="button" className={tab === 'changes' ? 'on' : ''} onClick={() => setTab('changes')}>
            变更记录<span className="cnt">{changes?.items.length ?? 0}</span>
          </button>
        </div>
        <div className="div" />
        <input
          className="field"
          style={{ width: 200 }}
          placeholder="搜货号 / 标题"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <div className="grow" />
        <span className="pill gray no-dot">共 {rows.length} 个货源</span>
        {staleCount > 0 && (
          <Tooltip title={`超过 ${monitor?.stale_days ?? 15} 天没刷新的商品数（设置页可调阈值）`}>
            <span className="pill orange no-dot">陈旧 {staleCount}</span>
          </Tooltip>
        )}
        {deadCount > 0 && <span className="pill red no-dot">断货 {deadCount}</span>}
        <button type="button" className="btn sm" onClick={startBatchRefresh}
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

      {/* ── 刷新进度 ── */}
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
                        {r.new_price_cents !== r.old_price_cents && (
                          <span> · 货源价 ¥{fmtCents(r.old_price_cents)} → ¥{fmtCents(r.new_price_cents)}</span>
                        )}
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
          <table className="tbl" style={{ width: '100%', minWidth: 1120 }}>
            <thead>
              <tr>
                <th className="c" style={{ width: 36 }}>
                  <Checkbox
                    checked={rows.length > 0 && selected.length === rows.length}
                    indeterminate={selected.length > 0 && selected.length < rows.length}
                    onChange={(e) => setSelected(e.target.checked ? rows.map((r) => r.offer_id) : [])}
                  />
                </th>
                <th style={{ width: 96 }}>货号</th>
                <th style={{ width: 220 }}>商品标题</th>
                <th style={{ width: 130 }}>上游店铺</th>
                <th className="r" style={{ width: 92 }}>货源价</th>
                <th className="r" style={{ width: 104 }}>较上次</th>
                <th className="r" style={{ width: 88 }}>运费</th>
                <th className="r" style={{ width: 100 }}>较上次</th>
                <th className="r" style={{ width: 88 }}>上游库存</th>
                <th style={{ width: 110 }}>上游状态</th>
                <th style={{ width: 148 }}>上次采集时间</th>
                <th className="r" style={{ width: 96 }}>操作</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.offer_id} className={r.out_of_stock ? 'sku-dead' : r.stale ? 'ghost' : ''}>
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
                  <td>
                    <span className="line1" title={r.supplier_name ?? ''}>
                      {r.supplier_name ?? '—'}
                    </span>
                  </td>
                  <td className="r">
                    <span className="price-source">
                      {r.source_price_cents === null ? '待确认' : `¥${fmtCents(r.source_price_cents)}`}
                    </span>
                  </td>
                  <td className="r">{deltaNode(r.price_delta_cents)}</td>
                  <td className="r">
                    {r.shipping_fee_cents === null ? '—' : `¥${fmtCents(r.shipping_fee_cents)}`}
                  </td>
                  <td className="r">{deltaNode(r.shipping_delta_cents)}</td>
                  <td className="r">
                    {r.out_of_stock
                      ? <span className="pill red no-dot">断货</span>
                      : (r.stock === null
                        ? <span className="mute">—</span>
                        : <span className="num-cell stock-calm">{r.stock}</span>)}
                  </td>
                  <td>
                    <span className="line1" title={r.upstream_status ?? ''}>
                      {r.upstream_status ?? '—'}
                    </span>
                  </td>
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
              ))}
              {!isLoading && rows.length === 0 && (
                <tr><td colSpan={12}><div className="empty">这个库还没有货源记录</div></td></tr>
              )}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="tbl-wrap fill">
          <table className="tbl" style={{ width: '100%', minWidth: 900 }}>
            <thead>
              <tr>
                <th style={{ width: 148 }}>时间</th>
                <th style={{ width: 88 }}>严重度</th>
                <th style={{ width: 110 }}>变化</th>
                <th style={{ width: 96 }}>货号</th>
                <th style={{ width: 240 }}>商品</th>
                <th>详情</th>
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
            ? <>刷新是手动的：单个点「重新采集」，多个勾选后点「刷新选中」；批量走每条间隔 10 秒的限速队列</>
            : <>按时间倒序 · 共 {changes?.items.length ?? 0} 条变更</>}
        </span>
        <span className="grow" />
        {staleCount > 0 && tab === 'monitor' && (
          <span style={{ color: 'var(--orange-ink)' }}>
            <WarningOutlined /> 有 {staleCount} 个商品的数据超过 {monitor?.stale_days ?? 15} 天没刷新
          </span>
        )}
      </div>
    </div>
  )
}

export type { MonitorRow }
