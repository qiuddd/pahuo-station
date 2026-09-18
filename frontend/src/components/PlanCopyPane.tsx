import { useEffect, useState } from 'react'
import { App, InputNumber, Tooltip } from 'antd'
import { usePlanMutations } from '../api/planHooks'
import type { PlatformDraft, ProductPlans, TextAuditResult } from '../api/types'
import { planFmt, planToCents, currencyRate, CURRENCY_SYMBOLS } from '../utils/format'
import type { RateSource } from '../utils/format'

interface Props {
  productId: number
  draft: PlatformDraft
  plans: ProductPlans
  settings?: RateSource
  audit?: TextAuditResult
}

/** 平台方案的文案与规格写法（V2.1 §5）：整个抽屉切到该方案后编辑的就是这一套 */
export default function PlanCopyPane({ productId, draft, plans, settings, audit }: Props) {
  const { message } = App.useApp()
  const mut = usePlanMutations(productId)
  const save = (data: Record<string, unknown>, tip = '已保存') =>
    mut.patch.mutate({ draftId: draft.id, data }, {
      onSuccess: () => message.success(tip),
      onError: (e) => message.error(e.message),
    })

  const tpl = plans.templates.find((t) => t.code === draft.platform)
  const [title, setTitle] = useState(draft.title ?? '')
  const [subtitle, setSubtitle] = useState(draft.subtitle ?? '')
  const [desc, setDesc] = useState(draft.description ?? '')
  const [price, setPrice] = useState<number | null>(draft.default_price_cents)
  const [stock, setStock] = useState<number | null>(draft.default_stock)
  const [note, setNote] = useState(draft.note ?? '')

  // 切换方案 / 外部更新时同步表单
  useEffect(() => {
    setTitle(draft.title ?? ''); setSubtitle(draft.subtitle ?? '')
    setDesc(draft.description ?? ''); setPrice(draft.default_price_cents)
    setStock(draft.default_stock); setNote(draft.note ?? '')
  }, [draft.id, draft.title, draft.subtitle, draft.description,
      draft.default_price_cents, draft.default_stock, draft.note])

  const titleLen = title.length
  const overLimit = !!(tpl && titleLen > tpl.title_max)

  // 规格文案映射：把基础素材里的每个规格值映射成该平台的写法（V2.1 §5）
  const mapValues = Array.from(new Set(
    plans.spec_dims.flatMap((d) => d.values)))

  const setMapping = (src: string, dst: string) => {
    const next = { ...draft.spec_text }
    if (dst.trim()) next[src] = dst.trim()
    else delete next[src]
    save({ spec_text: next }, dst.trim() ? `「${src}」在该平台写作「${dst.trim()}」` : `已取消「${src}」的映射`)
  }

  return (
    <div className="scroller">
      <div style={{ maxWidth: 1080, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>{draft.platform_label} · 文案</h3>
              <div className="sub">
                这套文案只属于「{draft.platform_label}」，改它不会影响基础素材和其他平台
              </div>
            </div>
          </div>
          <div className="card-bd">
            <div className="plan-fields">
              <div className="fld">
                <label>
                  标题
                  {tpl && (
                    <span style={{ marginLeft: 8, color: overLimit ? 'var(--red-ink)' : 'var(--label-4)' }}>
                      {titleLen}/{tpl.title_max} 字
                    </span>
                  )}
                </label>
                <textarea
                  className="field"
                  rows={2}
                  value={title}
                  placeholder={tpl?.require_latin_spec ? 'Write the title in English…' : '写该平台的标题…'}
                  onChange={(e) => setTitle(e.target.value)}
                  onBlur={() => { if (title !== (draft.title ?? '')) save({ title }) }}
                />
                {overLimit && (
                  <div className="hint" style={{ color: 'var(--red-ink)' }}>
                    超出 {draft.platform_label} 标题上限 {tpl?.title_max} 字，会被平台截断
                  </div>
                )}
              </div>

              <div className="fld">
                <label>副标题 / 卖点</label>
                <input
                  className="field"
                  value={subtitle}
                  placeholder={tpl?.require_latin_spec ? 'Subtitle' : '如：包邮现货'}
                  onChange={(e) => setSubtitle(e.target.value)}
                  onBlur={() => { if (subtitle !== (draft.subtitle ?? '')) save({ subtitle }) }}
                />
              </div>

              <div className="fld">
                <label>详情描述</label>
                <textarea
                  className="field"
                  rows={8}
                  value={desc}
                  placeholder={tpl?.require_latin_spec
                    ? 'HTML description for the listing…'
                    : '小红书笔记正文（可带话题标签）/ 闲鱼描述…'}
                  onChange={(e) => setDesc(e.target.value)}
                  onBlur={() => { if (desc !== (draft.description ?? '')) save({ description: desc }) }}
                />
                <div className="hint">
                  这一栏是给你自己写/粘的（本版不接翻译服务）；海外平台记得写英文。
                </div>
              </div>

              <div className="fld">
                <label>备注</label>
                <input
                  className="field"
                  value={note}
                  placeholder="这个方案的特殊说明（如：等 618 再上）"
                  onChange={(e) => setNote(e.target.value)}
                  onBlur={() => { if (note !== (draft.note ?? '')) save({ note }) }}
                />
              </div>
            </div>

            {audit && !audit.ok && (
              <div style={{ marginTop: 14 }}>
                <div className="sect-t">文案检查（发现问题会拦在就绪度里）</div>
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
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-hd">
            <div>
              <h3>规格文案映射</h3>
              <div className="sub">
                「黑色 → Black」这类；填了之后该平台的规格写法、导出素材包和上架包都会用右边这套
              </div>
            </div>
          </div>
          <div className="card-bd">
            {mapValues.length === 0 ? (
              <div className="empty">这个商品没有规格值可映射</div>
            ) : (
              <div className="spec-map">
                {mapValues.map((v) => (
                  <div className="spec-map-row" key={v}>
                    <span className="src" title={v}>{v}</span>
                    <span className="arrow">→</span>
                    <input
                      className="field"
                      style={{ maxWidth: 320 }}
                      defaultValue={draft.spec_text[v] ?? ''}
                      placeholder={tpl?.require_latin_spec ? 'English value' : '该平台的写法（留空=原样）'}
                      onBlur={(e) => {
                        const cur = draft.spec_text[v] ?? ''
                        if (e.target.value.trim() !== cur) setMapping(v, e.target.value)
                      }}
                    />
                  </div>
                ))}
              </div>
            )}
            {tpl?.require_latin_spec && (
              <div className="hint" style={{ marginTop: 8 }}>
                {draft.platform_label} 要求规格值是英文——没映射完的中文规格值会让就绪度里的
                「规格文案已平台化」这一项不得分。
              </div>
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-hd">
            <div>
              <h3>方案默认定价与库存</h3>
              <div className="sub">
                没单独填价的规格用这里的默认价；单规格可以另设（在「规格上架」页签里改）
              </div>
            </div>
          </div>
          <div className="card-bd">
            <div className="grid2">
              <div className="fld">
                <label>默认售价（{draft.currency}）</label>
                <InputNumber
                  style={{ width: '100%' }}
                  min={0}
                  step={0.1}
                  prefix={CURRENCY_SYMBOLS[draft.currency] ?? ''}
                  value={price === null ? null
                    : Number(((price / 100) * currencyRate(draft.currency, settings)).toFixed(2))}
                  onChange={(v) => setPrice(planToCents(v as number, draft.currency, settings))}
                  onBlur={() => {
                    if (price !== draft.default_price_cents) {
                      save({ default_price_cents: price },
                        price === null ? '已清空默认价'
                          : `默认价已设为 ${planFmt(price, draft.currency, settings)}`)
                    }
                  }}
                />
                <div className="hint">
                  存储仍是人民币分；这里的 {draft.currency} 只是展示币种
                </div>
              </div>
              <div className="fld">
                <label>默认库存</label>
                <InputNumber
                  style={{ width: '100%' }}
                  min={0}
                  value={stock}
                  placeholder="留空 = 用规格自己的库存"
                  onChange={(v) => setStock(v ?? null)}
                  onBlur={() => {
                    if (stock !== draft.default_stock) save({ default_stock: stock })
                  }}
                />
              </div>
            </div>
            <Tooltip title="每个规格的实际售价在「规格上架」页签里逐条可改，也可以一键采纳建议价">
              <div className="hint" style={{ marginTop: 8 }}>
                当前该平台已勾选上架 <b>{draft.listed_count}</b> / {draft.total_count} 个规格
              </div>
            </Tooltip>
          </div>
        </div>
      </div>
    </div>
  )
}
