import { useState } from 'react'
import { App, Alert, Button, Card, Input, Progress, Space, Table, Tag, Tooltip } from 'antd'
import { CloudDownloadOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons'
import {
  useCreateImportJob, useFirecrawlUsage, useImportJob, useImportJobs, useResumeJob, useRetryItem,
} from '../api/hooks'
import type { ImportJobItem } from '../api/types'

const ITEM_STATUS: Record<string, { color: string; text: string }> = {
  pending: { color: 'default', text: '等待中' },
  scraping: { color: 'processing', text: '采集中' },
  success: { color: 'success', text: '成功' },
  partial: { color: 'warning', text: '数据不完整' },
  duplicate: { color: 'purple', text: '重复商品' },
  human_required: { color: 'warning', text: '需要人机验证' },
  failed: { color: 'error', text: '失败' },
}

/** 任务状态 → 状态胶囊（规范：灰=等待 / 蓝=进行中 / 橙=等人工 / 绿=完成 / 红=失败） */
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
    <div style={{ maxWidth: 1000, margin: '0 auto' }}>
      <Card
        title="批量导入商品（1688 / 亚马逊 / eBay，自动识别平台）"
        extra={
          <Tooltip title={usage?.period_end ? `额度周期至 ${new Date(usage.period_end).toLocaleDateString()}；海外商品走 Firecrawl 云端采集，额度用尽自动回退本地浏览器` : '海外商品走 Firecrawl 云端采集（未配置时走本地浏览器）'}>
            <Tag
              icon={<ThunderboltOutlined />}
              color={fcUsage?.configured ? (usage && usage.remaining < 50 ? 'orange' : 'blue') : 'default'}
              style={{ cursor: 'pointer', marginRight: 0 }}
              onClick={() => refetchUsage()}
            >
              {fcUsage?.configured
                ? (usage ? `Firecrawl 剩余 ${usage.remaining} 次` : 'Firecrawl 已配置')
                : 'Firecrawl 未配置'}
            </Tag>
          </Tooltip>
        }
        style={{ marginBottom: 12 }}
      >
        <Input.TextArea
          rows={6}
          placeholder={'每行一个商品链接（自动识别 1688 / 亚马逊 / eBay），例如：\nhttps://detail.1688.com/offer/xxxxxxxxx.html\nhttps://www.amazon.com/dp/B0XXXXXXXX\nhttps://www.ebay.com/itm/xxxxxxxxxxxx\n1688 入国内商品库，亚马逊 / eBay 按汇率换算后入海外商品库'}
          value={urlsText}
          onChange={(e) => setUrlsText(e.target.value)}
          style={{ marginBottom: 12 }}
        />
        <Space>
          <Button
            type="primary"
            icon={<CloudDownloadOutlined />}
            loading={submitting}
            onClick={submit}
          >
            开始导入
          </Button>
          <span style={{ color: 'var(--label-3)' }}>
            亚马逊 / eBay 优先 Firecrawl 云端采集（失败自动回退本地浏览器）；1688 走本地浏览器（失败可自动云端兜底），如遇人机验证会暂停等待。多条链接每条间隔 10 秒限速采集。
          </span>
        </Space>
      </Card>

      {job && (
        <Card
          title={`导入任务 #${job.id}`}
          extra={
            <Space>
              <span className={`pill ${jobStatusConf?.tone}`}>{jobStatusConf?.text}</span>
              <Button size="small" icon={<ReloadOutlined />} onClick={() => refetchHistory()}>
                刷新
              </Button>
            </Space>
          }
          style={{ marginBottom: 12 }}
        >
          <Progress
            percent={job.total_count ? Math.round(((job.success_count + job.failed_count + job.duplicate_count) / job.total_count) * 100) : 0}
            status={isRunning ? 'active' : undefined}
            size="small"
            style={{ marginBottom: 8 }}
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
                  <Button
                    type="primary"
                    onClick={() =>
                      resumeJob.mutate(job.id, {
                        onSuccess: () => message.success('任务已继续'),
                        onError: (e) => message.error(e.message),
                      })
                    }
                    loading={resumeJob.isPending}
                  >
                    我已完成验证，继续采集
                  </Button>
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
          <Table<ImportJobItem>
            className="dense-table"
            size="small"
            rowKey="id"
            dataSource={job.items}
            pagination={job.items.length > 20 ? { pageSize: 20 } : false}
            columns={[
              { title: '#', width: 44, render: (_: unknown, __, i) => i + 1 },
              {
                title: '链接',
                dataIndex: 'source_url',
                ellipsis: true,
                render: (v: string) => (
                  <a href={v} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>{v}</a>
                ),
              },
              {
                title: '状态',
                dataIndex: 'status',
                width: 120,
                render: (v: string) => {
                  const c = ITEM_STATUS[v] || { color: 'default', text: v }
                  return <Tag className="pill-dot" color={c.color}>{c.text}</Tag>
                },
              },
              {
                title: '商品',
                dataIndex: 'product_code',
                width: 90,
                render: (v: string | null, item) => (v ? (
                  <span>{item.product_id ? <a onClick={() => window.open(`#/library`, '_self')}>{v}</a> : v}</span>
                ) : '-'),
              },
              {
                title: '说明',
                dataIndex: 'error_message',
                ellipsis: true,
                render: (v: string | null, item) => v || item.error_code || '-',
              },
              {
                title: '操作',
                width: 80,
                render: (_: unknown, item) => (
                  (item.status === 'failed' || item.status === 'human_required') && (
                    <Button
                      size="small"
                      type="link"
                      onClick={() =>
                        retryItem.mutate(
                          { jobId: job.id, itemId: item.id },
                          { onSuccess: () => message.success('已重新加入采集队列'), onError: (e) => message.error(e.message) },
                        )
                      }
                    >
                      重试
                    </Button>
                  )
                ),
              },
            ]}
          />
        </Card>
      )}

      <Card title="最近导入任务" size="small">
        <Table
          className="dense-table"
          size="small"
          rowKey="id"
          dataSource={jobHistory ?? []}
          pagination={false}
          onRow={(record) => ({
            onClick: () => setCurrentJobId(record.id),
            style: { cursor: 'pointer' },
          })}
          columns={[
            { title: '任务', dataIndex: 'id', width: 70, render: (v: number) => `#${v}` },
            {
              title: '状态',
              dataIndex: 'status',
              width: 110,
              render: (v: string) => {
                const c = JOB_STATUS[v] || { tone: 'gray', text: v }
                return <span className={`pill ${c.tone}`}>{c.text}</span>
              },
            },
            { title: '总数', dataIndex: 'total_count', width: 70, align: 'right' },
            { title: '成功', dataIndex: 'success_count', width: 70, align: 'right' },
            { title: '失败', dataIndex: 'failed_count', width: 70, align: 'right' },
            { title: '创建时间', dataIndex: 'created_at', render: (v: string | null) => (v ? new Date(v).toLocaleString() : '-') },
          ]}
        />
      </Card>
    </div>
  )
}
