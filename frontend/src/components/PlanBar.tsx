import { App, Dropdown, Tooltip } from 'antd'
import { DeleteOutlined, DownOutlined, PlusOutlined } from '@ant-design/icons'
import { usePlanMutations } from '../api/planHooks'
import type { PlatformDraft } from '../api/types'
import { DRAFT_STATUS_LABELS, type DraftStatus } from '../api/types'
import { readyTone } from '../utils/format'

const BASE = 'base'

interface Props {
  productId: number
  plans: { templates: { code: string; label: string; enabled: boolean }[]
    drafts: PlatformDraft[] }
  platform: string
  onChange: (platform: string) => void
  /** 现算的各平台分数（draft_id → score），保证刚建的方案也立刻有分 */
  scores?: Record<number, number>
}

/** 抽屉顶部的平台方案切换器（V2.1 §5）：[基础素材] [小红书] [闲鱼] [eBay] */
export default function PlanBar({ productId, plans, platform, onChange, scores }: Props) {
  const { message } = App.useApp()
  const mut = usePlanMutations(productId)

  const existing = new Set(plans.drafts.map((d) => d.platform))
  const available = plans.templates.filter((t) => t.enabled && !existing.has(t.code))

  const create = (code: string) => {
    mut.create.mutate(code, {
      onSuccess: (d) => {
        message.success(`已新建「${d.platform_label}」方案，默认从基础素材复制了一份`)
        onChange(code)
      },
      onError: (e) => message.error(e.message),
    })
  }

  return (
    <div className="plan-bar">
      <span className="lbl">平台方案</span>
      <div className="chips">
        <button
          type="button"
          className={`chip${platform === BASE ? ' on' : ''}`}
          onClick={() => onChange(BASE)}
          title="采集原始数据 + 通用素材，行为与以前完全一致"
        >
          基础素材
        </button>
        {plans.drafts.map((d) => {
          const score = scores?.[d.id] ?? d.ready_score
          const tone = readyTone(score)
          return (
            <button
              key={d.id}
              type="button"
              className={`chip${platform === d.platform ? ' on' : ''}`}
              onClick={() => onChange(d.platform)}
              title={`${d.platform_label}：本平台上架 ${d.listed_count}/${d.total_count} 个规格`}
            >
              {d.platform_label}
              <span className="cnt-num">{d.listed_count}/{d.total_count}</span>
              {tone !== 'none' && (
                <span className={`ready-pill ${tone}`} style={{ height: 16, padding: '0 5px', marginLeft: 4 }}>
                  {score}
                </span>
              )}
            </button>
          )
        })}
        {available.length > 0 && (
          <Dropdown
            trigger={['click']}
            menu={{
              items: available.map((t) => ({ key: t.code, label: t.label })),
              onClick: ({ key }) => create(key),
            }}
          >
            <button type="button" className="chip label-only" disabled={mut.create.isPending}>
              <PlusOutlined /> <span style={{ marginLeft: 5 }}>新建方案</span>
            </button>
          </Dropdown>
        )}
      </div>

      {platform !== BASE && (
        <PlanActions
          productId={productId}
          draft={plans.drafts.find((d) => d.platform === platform) ?? null}
          onDeleted={() => onChange(BASE)}
        />
      )}
    </div>
  )
}

function PlanActions({
  productId, draft, onDeleted,
}: { productId: number; draft: PlatformDraft | null; onDeleted: () => void }) {
  const { message } = App.useApp()
  const mut = usePlanMutations(productId)
  if (!draft) return null

  const statuses: DraftStatus[] = ['draft', 'ready', 'exported', 'listed']
  return (
    <div className="sp">
      <Dropdown
        trigger={['click']}
        menu={{
          items: statuses.map((s) => ({
            key: s,
            label: DRAFT_STATUS_LABELS[s],
            disabled: s === draft.status,
          })),
          onClick: ({ key }) => mut.patch.mutate(
            { draftId: draft.id, data: { status: key } },
            {
              onSuccess: () => message.success(`方案状态已改为「${DRAFT_STATUS_LABELS[key as DraftStatus]}」`),
              onError: (e) => message.error(e.message),
            }),
        }}
      >
        <button type="button" className="btn sm">
          {DRAFT_STATUS_LABELS[draft.status]}<DownOutlined style={{ fontSize: 9, marginLeft: 4 }} />
        </button>
      </Dropdown>
      <Tooltip title={`只导出「${draft.platform_label}」方案的上架素材（已上架规格会重新连续编号）`}>
        <button
          type="button"
          className="btn sm"
          onClick={() => window.open(`/api/drafts/${draft.id}/listing-package`)}
        >
          导出上架包
        </button>
      </Tooltip>
      <DeletePlanButton productId={productId} draft={draft} onDeleted={onDeleted} />
    </div>
  )
}

function DeletePlanButton({
  productId, draft, onDeleted,
}: { productId: number; draft: PlatformDraft; onDeleted: () => void }) {
  const { message, modal } = App.useApp()
  const mut = usePlanMutations(productId)
  return (
    <button
      type="button"
      className="btn sm danger-ghost"
      title="删除方案（基础素材与其他平台完全不受影响）"
      onClick={() => modal.confirm({
        title: `删除「${draft.platform_label}」方案？`,
        content: '只删这个方案的文案、图片清单和规格勾选；基础素材和其他平台方案不受影响，规格也不会被删除。',
        okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
        onOk: () => mut.remove.mutate(draft.id, {
          onSuccess: () => { message.success('方案已删除'); onDeleted() },
          onError: (e) => message.error(e.message),
        }),
      })}
    >
      <DeleteOutlined />
    </button>
  )
}
