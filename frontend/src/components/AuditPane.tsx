import { App, Tooltip } from 'antd'
import { InfoCircleOutlined, SyncOutlined } from '@ant-design/icons'
import { useIsFetching, useQueryClient } from '@tanstack/react-query'
import { useImageAudit, useTextAudit } from '../api/hooks'
import { ReadinessCard } from './Readiness'
import type { PlatformDraft, Product } from '../api/types'

const KIND_LABELS: Record<string, string> = {
  missing: '图片缺失',
  small: '尺寸不足',
  duplicate: '图片重复',
  chinese_suspect: '疑似含中文',
  extreme: '极限词',
  sensitive: '敏感词',
  cjk_left: '残留中文',
  title_too_long: '标题超长',
}

/** 体检涉及的查询键前缀（重新体检按钮 + 转圈判断都用它） */
const AUDIT_KEYS = ['image-audit', 'text-audit', 'readiness', 'readiness-all']

interface Props {
  product: Product
  draft: PlatformDraft | null   // null = 基础素材
}

/** 体检（V2.1 F10 就绪度 / F16 图片体检 / F17 文案合规）—— 当前平台的待办清单。 */
export default function AuditPane({ product, draft }: Props) {
  const qc = useQueryClient()
  const { data: img, isLoading: imgLoading } = useImageAudit(product.id, draft?.id ?? null)
  const { data: txt, isLoading: txtLoading } = useTextAudit(product.id, draft?.id ?? null)
  // 任一体检查询在请求中就转圈（就绪度卡片里的查询也算）
  const fetching = useIsFetching({
    predicate: (q) => AUDIT_KEYS.includes(String(q.queryKey[0])),
  })

  /** 重新体检：作废全部体检缓存按当前数据重算（改过定价/翻译/换图后用） */
  const refresh = () => {
    for (const key of AUDIT_KEYS) {
      qc.invalidateQueries({ queryKey: [key] })
    }
  }

  const imgCounts = img?.counts
  const problems = (imgCounts?.missing ?? 0) + (imgCounts?.small ?? 0)
    + (imgCounts?.duplicate ?? 0) + (imgCounts?.chinese_suspect ?? 0)

  return (
    <div className="scroller">
      <div style={{ maxWidth: 1080, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* ── 重新体检 ── */}
        <div style={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: 10 }}>
          <span style={{ fontSize: 12, color: 'var(--label-3)' }}>
            改过定价 / 翻译 / 换图后点一下，按当前数据重新检查
          </span>
          <button type="button" className="btn sm" disabled={fetching > 0} onClick={refresh}>
            <SyncOutlined spin={fetching > 0} style={{ fontSize: 12 }} />
            <span style={{ marginLeft: 5 }}>{fetching > 0 ? '体检中…' : '重新体检'}</span>
          </button>
        </div>

        {draft && <ReadinessCard draftId={draft.id} defaultOpen />}

        {/* ── 图片体检 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>图片体检</h3>
              <div className="sub">
                {imgLoading ? '检查中…'
                  : problems === 0 ? '图片没问题'
                    : `发现 ${problems} 处需要看一眼`}
              </div>
            </div>
            <div className="sp">
              {imgCounts && (
                <>
                  <span className={`pill ${imgCounts.missing ? 'red' : 'gray'} no-dot`}>缺失 {imgCounts.missing}</span>
                  <span className={`pill ${imgCounts.small ? 'orange' : 'gray'} no-dot`}>尺寸不足 {imgCounts.small}</span>
                  <span className={`pill ${imgCounts.duplicate ? 'orange' : 'gray'} no-dot`}>重复 {imgCounts.duplicate}</span>
                  <span className={`pill ${imgCounts.chinese_suspect ? 'orange' : 'gray'} no-dot`}>
                    疑似含中文 {imgCounts.chinese_suspect}
                  </span>
                </>
              )}
            </div>
          </div>
          <div className="card-bd">
            {problems === 0 && !imgLoading && (
              <div className="empty">共检查 {img?.total_images ?? 0} 张图，没有发现问题</div>
            )}
            {problems > 0 && (
              <div className="issue-list">
                {(img?.issues ?? []).map((i, idx) => (
                  <div key={idx} className={`issue-row ${i.level}`}>
                    <span className="lv" />
                    <span className="lb">{KIND_LABELS[i.kind] ?? i.kind} · {i.label}</span>
                    <span className="dt">{i.detail}</span>
                  </div>
                ))}
              </div>
            )}
            {img && (
              <div className="hint" style={{ marginTop: 10 }}>
                <InfoCircleOutlined /> {img.note}
                {img.overseas && <span> 当前是海外方案，海外图不要留中文。</span>}
              </div>
            )}
          </div>
        </div>

        {/* ── 文案合规 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>标题与文案检查</h3>
              <div className="sub">
                {txtLoading ? '检查中…'
                  : txt?.ok ? '没发现极限词、违禁词或残留中文'
                    : `发现 ${txt?.issues.length ?? 0} 处要改`}
              </div>
            </div>
            <div className="sp">
              {txt && (
                <>
                  <Tooltip title={txt.title_max ? `该平台标题上限 ${txt.title_max} 字` : '基础素材没有平台字数限制'}>
                    <span className={`pill ${txt.title_max && txt.title_length > txt.title_max ? 'red' : 'gray'} no-dot`}>
                      标题 {txt.title_length}{txt.title_max ? ` / ${txt.title_max}` : ''} 字
                    </span>
                  </Tooltip>
                  <span className={`pill ${txt.extreme_count ? 'red' : 'gray'} no-dot`}>极限词 {txt.extreme_count}</span>
                  <span className={`pill ${txt.sensitive_count ? 'orange' : 'gray'} no-dot`}>敏感词 {txt.sensitive_count}</span>
                  <span className={`pill ${txt.cjk_count ? 'red' : 'gray'} no-dot`}>残留中文 {txt.cjk_count}</span>
                </>
              )}
            </div>
          </div>
          <div className="card-bd">
            {txt?.ok && (
              <div className="empty">文案干净，可以放心上架</div>
            )}
            {txt && !txt.ok && (
              <div className="issue-list">
                {txt.issues.map((i, idx) => (
                  <div key={idx} className={`issue-row ${i.level}`}>
                    <span className="lv" />
                    <span className="lb">{KIND_LABELS[i.kind] ?? i.kind} · {i.field}</span>
                    <span className="dt">{i.detail}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="hint" style={{ marginTop: 10 }}>
              极限词按常见广告法违禁词表检测（如「最」「国家级」「100%」）；海外平台会额外检查文案里是否还有中文。
              检查结果是提示性的，最终仍以平台规则为准。
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
