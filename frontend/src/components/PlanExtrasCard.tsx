import { Tooltip } from 'antd'
import type { PlatformDraft, TextAuditResult } from '../api/types'

interface Props {
  draft: PlatformDraft
  audit?: TextAuditResult
}

/**
 * 方案「文案检查」卡片（挂在「基本信息」页签末尾）。
 *
 * v0.2.12：原来的「规格文案映射」「方案默认售价/默认库存」已下线——
 * 规格文案走 AI 一键重写或 SKU 逐行编辑，价格库存一律以规格行为准。
 * 这里只剩文案检查（有问题时才渲染整卡）。
 */
export default function PlanExtrasCard({ draft, audit }: Props) {
  if (!audit || audit.ok) return null
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="card-hd">
        <div>
          <h3>{draft.platform_label} · 文案检查</h3>
          <div className="sub">极限词/违禁词 + 海外方案残留中文 + 标题超该平台字数上限</div>
        </div>
      </div>
      <div className="card-bd">
        <div className="issue-list">
          {audit.issues.map((i, idx) => (
            <div key={idx} className={`issue-row ${i.level}`}>
              <span className="lv" />
              <span className="lb">{i.field}</span>
              <span className="dt">{i.detail}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
