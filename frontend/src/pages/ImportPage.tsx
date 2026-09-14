import { useState } from 'react'
import { App, Alert, Progress } from 'antd'
import { CloudDownloadOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons'
import {
  useCreateImportJob, useFirecrawlUsage, useImportJob, useImportJobs, useResumeJob, useRetryItem,
} from '../api/hooks'
import type { ImportJobItem } from '../api/types'

const ITEM_STATUS: Record<string, { tone: string; text: string }> = {
  pending: { tone: 'gray', text: '等待中' },
  scraping: { tone: 'blue', text: '采集中' },
  success: { tone: 'green', text: '成功' },
  partial: { tone: 'orange', text: '数据不完整' },
  duplicate: { tone: 'purple', text: '重复商品' },
  human_required: { tone: 'orange', text: '需要人机验证' },
  failed: { tone: 'red', text: '失败' },
}

/** 任务状态 → 状态胶囊（灰=等待 / 蓝=进行中 / 橙=等人工 / 绿=完成 / 红=失败） */
const JOB_STATUS: Record<string, { tone: string; text: string }> = {
  pending: { tone: 'gray', text: '等待中' },
  running: { tone: 'blue', text: '运行中' },
  paused_for_human: { tone: 'orange', text: '等待人工验证' },
  completed: { tone: 'green', text: '已完成' },
  completed_with_errors: { tone: 'red', text: '部分失败' },
  failed: { tone: 'red', text: '失败' },
}

export default function ImportPage() {
  const { message } = App.useApp()
  const [urlsText, setUrlsText] = useState('')
  const [currentJobId, setCurrentJobId] = useState<number | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const createJob = useCreateImportJob()
  const resumeJob = useResumeJob()
  const retryItem = useRetryItem()
  const { data: job } = useImportJob(currentJobId)
  const { data: jobHistory, refetch: refetchHistory } = useImportJobs(10)
  const { data: fcUsage, refetch: refetchUsage } = useFirecrawlUsage()
  const usage = fcUsage?.usage

  const submit = async () => {
    if (!urlsText.trim()) {
      message.warning('请先粘贴商品链接（每行一个，支持 1688 / 亚马逊 / eBay）')
      return
    }
    setSubmitting(true)
    try {
      const created = await createJob.mutateAsync(urlsText)
      setCurrentJobId(created.id)
      setUrlsText('')
      message.success(`已创建导入任务 #${created.id}，共 ${created.total_count} 个链接`)
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setSubmitting(false)
    }
  }

  const jobStatusConf = job ? JOB_STATUS[job.status] || { tone: 'gray', text: job.status } : null
  const isRunning = job?.status === 'running' || job?.status === 'pending'
  const needHuman = job?.status === 'paused_for_human'

  return (
    <div className="scroller">
      <div style={{ maxWidth: 920, margin: '0 auto' }}>
        {/* ── 批量导入 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>批量导入商品</h3>
              <div className="sub">自动识别 1688 · 亚马逊 · eBay 商品信息与规格</div>
            </div>
            <div className="sp">
              <span
                className={`pill no-dot ${fcUsage?.configured ? (usage && usage.remaining < 50 ? 'orange' : 'indigo') : 'gray'}`}
                style={{ cursor: 'pointer' }}
                title={usage?.period_end
                  ? `额度周期至 ${new Date(usage.period_end).toLocaleDateString()}；海外商品走 Firecrawl 云端采集，额度用尽自动回退本地浏览器`
                  : '海外商品走 Firecrawl 云端采集（未配置时走本地浏览器）'}
                onClick={() => refetchUsage()}
              >
                <ThunderboltOutlined style={{ fontSize: 11 }} />
                {fcUsage?.configured
                  ? (usage ? `Firecrawl 剩余 ${usage.remaining} 次` : 'Firecrawl 已配置')
                  : 'Firecrawl 未配置'}
              </span>
            </div>
          </div>
          <div className="card-bd">
            <textarea
              className="field mono"
              rows={6}
              style={{ fontSize: 11.5, width: '100%' }}
              placeholder={'每行一个商品链接（自动识别 1688 / 亚马逊 / eBay），例如：\nhttps://detail.1688.com/offer/xxxxxxxxx.html\nhttps://www.amazon.com/dp/B0XXXXXXXX\nhttps://www.ebay.com/itm/xxxxxxxxxxxx\n1688 入国内商品库，亚马逊 / eBay 按汇率换算后入海外商品库'}
              value={urlsText}
              onChange={(e) => setUrlsText(e.target.value)}
            />
            <div className="rowflex" style={{ marginTop: 12 }}>
              <button type="button" className="btn primary" disabled={submitting} onClick={submit}>
                <CloudDownloadOutlined />
                {submitting ? '提交中…' : '开始导入'}
              </button>
              <span style={{ fontSize: 11.5, color: 'var(--label-3)', lineHeight: 1.6 }}>
                亚马逊 / eBay 优先 <b style={{ color: 'var(--label-2)' }}>Firecrawl 云端采集</b>（失败自动回退本地浏览器）；
                1688 走 <b style={{ color: 'var(--label-2)' }}>本地浏览器</b>（失败可自动云端兜底），如遇人机验证会暂停等待。
                多条链接每条间隔 10 秒限速采集。
              </span>
            </div>
          </div>
        </div>

        {/* ── 当前任务 ── */}
        {job && (
          <div className="card">
            <div className="card-hd">
              <div><h3>导入任务 #{job.id}</h3></div>
              <div className="sp">
                <span className={`pill ${jobStatusConf?.tone}`}>{jobStatusConf?.text}</span>
                <button type="button" className="btn sm" onClick={() => refetchHistory()}>
                  <ReloadOutlined /> 刷新
                </button>
              </div>
            </div>
            <div className="card-bd">
              <Progress
                percent={job.total_count ? Math.round(((job.success_count + job.failed_count + job.duplicate_count) / job.total_count) * 100) : 0}
                status={isRunning ? 'active' : undefined}
                size="small"
                style={{ marginBottom: 10 }}
              />
              {needHuman && (
                <Alert
                  type="warning"
                  showIcon
                  message="任务已暂停：等待人机验证"
                  description={
                    <div>
                      <p style={{ margin: '4px 0' }}>
                        浏览器窗口中已打开 1688 验证页面。请在浏览器中完成滑块/验证码后，点击下方按钮继续采集。
                      </p>
                      <button
                        type="button"
                        className="btn primary sm"
                        disabled={resumeJob.isPending}
                        onClick={() =>
                          resumeJob.mutate(job.id, {
                            onSuccess: () => message.success('任务已继续'),
                            onError: (e) => message.error(e.message),
                          })
                        }
                      >
                        {resumeJob.isPending ? '继续中…' : '我已完成验证，继续采集'}
                      </button>
                    </div>
                  }
                  style={{ marginBottom: 12 }}
                />
              )}
              {isRunning && job.current_url && (
                <Alert
                  type="info"
                  showIcon
                  message={`正在采集（${job.current_index}/${job.total_count}）：${job.current_title || job.current_url}`}
                  style={{ marginBottom: 12 }}
                />
              )}
              <div className="tbl-wrap" style={{ maxHeight: 420, overflow: 'auto' }}>
                <table className="tbl auto">
                  <thead>
                    <tr>
                      <th style={{ paddingLeft: 18 }}>#</th>
                      <th>链接</th>
                      <th>状态</th>
                      <th>商品</th>
                      <th>说明</th>
                      <th className="right">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {job.items.map((item: ImportJobItem, i: number) => {
                      const c = ITEM_STATUS[item.status] || { tone: 'gray', text: item.status }
                      return (
                        <tr key={item.id} className={i === job.items.length - 1 ? 'grp-end' : ''}>
                          <td className="mute" style={{ paddingLeft: 18 }}>{i + 1}</td>
                          <td>
                            <a href={item.source_url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
                              <span className="line1">{item.source_url}</span>
                            </a>
                          </td>
                          <td><span className={`pill ${c.tone}`}>{c.text}</span></td>
                          <td>
                            {item.product_code
                              ? (item.product_id
                                ? <a onClick={() => window.open('#/library', '_self')}>{item.product_code}</a>
                                : item.product_code)
                              : '-'}
                          </td>
                          <td className="mute" style={{ fontSize: 12 }}>
                            <span className="line1">{item.error_message || item.error_code || '-'}</span>
                          </td>
                          <td>
                            <div className="row-act">
                              {(item.status === 'failed' || item.status === 'human_required') && (
                                <button
                                  type="button"
                                  className="txt"
                                  onClick={() =>
                                    retryItem.mutate(
                                      { jobId: job.id, itemId: item.id },
                                      { onSuccess: () => message.success('已重新加入采集队列'), onError: (e) => message.error(e.message) },
                                    )
                                  }
                                >
                                  重试
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* ── 最近任务 ── */}
        <div className="card">
          <div className="card-hd">
            <div><h3>最近导入任务</h3></div>
            <div className="sp">
              <button type="button" className="btn sm ghost" onClick={() => refetchHistory()}>
                <ReloadOutlined /> 刷新
              </button>
            </div>
          </div>
          <div className="card-bd flush">
            <table className="tbl auto">
              <colgroup>
                <col style={{ width: 76 }} /><col style={{ width: 130 }} /><col style={{ width: 80 }} />
                <col style={{ width: 80 }} /><col style={{ width: 80 }} /><col />
              </colgroup>
              <thead>
                <tr>
                  <th style={{ paddingLeft: 18 }}>任务</th>
                  <th>状态</th>
                  <th className="right">总数</th>
                  <th className="right">成功</th>
                  <th className="right">失败</th>
                  <th>创建时间</th>
                </tr>
              </thead>
              <tbody>
                {(jobHistory ?? []).map((j, i) => {
                  const c = JOB_STATUS[j.status] || { tone: 'gray', text: j.status }
                  return (
                    <tr
                      key={j.id}
                      className={`${i === (jobHistory ?? []).length - 1 ? 'grp-end' : ''} ${currentJobId === j.id ? 'open' : ''}`}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setCurrentJobId(j.id)}
                    >
                      <td style={{ paddingLeft: 18 }}><span className="tag mono" style={{ fontSize: 11.5 }}>#{j.id}</span></td>
                      <td><span className={`pill ${c.tone}`}>{c.text}</span></td>
                      <td className="right num">{j.total_count}</td>
                      <td className="right num" style={{ color: 'var(--green-ink)', fontWeight: 500 }}>{j.success_count}</td>
                      <td
                        className="right num"
                        style={{
                          color: j.failed_count > 0 ? 'var(--red-ink)' : 'var(--label-4)',
                          fontWeight: j.failed_count > 0 ? 500 : 400,
                        }}
                      >
                        {j.failed_count}
                      </td>
                      <td className="num mute" style={{ fontSize: 12 }}>
                        {j.created_at ? new Date(j.created_at).toLocaleString() : '-'}
                      </td>
                    </tr>
                  )
                })}
                {!(jobHistory ?? []).length && (
                  <tr><td colSpan={6}><div className="empty">暂无导入任务</div></td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  )
}
