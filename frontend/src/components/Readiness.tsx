import { useMemo, useState } from 'react'
import { CheckCircleFilled, CloseCircleFilled, DownOutlined, RightOutlined } from '@ant-design/icons'
import { useReadiness } from '../api/hooks'
import { READINESS_LABELS, type ReadinessResult } from '../api/types'
import { readyTone } from '../utils/format'

/** 就绪度分数胶囊：绿>=80 / 橙>=50 / 红<50 / 灰=还没建方案 */
export function ReadyPill({ score }: { score: number | null | undefined }) {
  const tone = readyTone(score)
  if (tone === 'none') return <span className="ready-pill none">未建方案</span>
  return <span className={`ready-pill ${tone}`}>{score}</span>
}

/** 就绪度明细：点分数展开，直接看到「差哪一项」（V2.1 §10） */
export function ReadinessList({ result }: { result: ReadinessResult }) {
  return (
    <div className="ready-list">
      {result.items.map((it) => (
        <div key={it.key} className={`ready-row ${it.passed ? 'ok' : 'no'}`}>
          <span className="ico">
            {it.passed ? <CheckCircleFilled /> : <CloseCircleFilled />}
          </span>
          <span className="nm">{READINESS_LABELS[it.key] ?? it.key}</span>
          <span className="dt">{it.detail}</span>
          <span className="wt">{it.weight} 分</span>
        </div>
      ))}
    </div>
  )
}

/** 可折叠的就绪度块（标题里带分数，展开看检查项） */
export function ReadinessCard({
  draftId, defaultOpen = false, title = '就绪度体检',
}: { draftId: number | null; defaultOpen?: boolean; title?: string }) {
  const [open, setOpen] = useState(defaultOpen)
  const { data, isLoading } = useReadiness(draftId)

  const failed = useMemo(
    () => (data?.items ?? []).filter((i) => !i.passed).length, [data])

  if (draftId === null) return null
  return (
    <div className="card">
      <div className="card-hd">
        <div>
          <h3>{title}</h3>
          <div className="sub">
            {isLoading ? '计算中…'
              : data ? (failed === 0 ? '全部达标，可以导出了'
                : `还差 ${failed} 项（未通过项已在下面列出）`) : ''}
          </div>
        </div>
        <div className="sp">
          <ReadyPill score={data?.score} />
          <button type="button" className="btn sm" onClick={() => setOpen((v) => !v)}>
            {open ? <DownOutlined /> : <RightOutlined />}
            <span style={{ marginLeft: 5 }}>{open ? '收起' : '看差哪一项'}</span>
          </button>
        </div>
      </div>
      {open && data && (
        <div className="card-bd">
          <ReadinessList result={data} />
          <div className="hint" style={{ marginTop: 10 }}>
            分数按平台方案单独计算 —— 同一个商品在闲鱼可能是 100 分、在 eBay 可能只有 40 分。
            当前：{data.platform_label} {data.score} 分。
          </div>
        </div>
      )}
      {open && !data && !isLoading && (
        <div className="card-bd"><div className="empty">没有就绪度数据</div></div>
      )}
    </div>
  )
}
