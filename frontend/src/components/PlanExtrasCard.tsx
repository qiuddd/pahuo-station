import { useEffect, useState } from 'react'
import { App, InputNumber, Tooltip } from 'antd'
import { InfoCircleOutlined } from '@ant-design/icons'
import { usePlanMutations } from '../api/planHooks'
import type { PlatformDraft, ProductPlans, TextAuditResult } from '../api/types'
import { CURRENCY_SYMBOLS, currencyRate, planFmt, planToCents } from '../utils/format'
import type { RateSource } from '../utils/format'

interface Props {
  productId: number
  draft: PlatformDraft
  plans: ProductPlans
  settings?: RateSource
  audit?: TextAuditResult
}

/**
 * 平台方案的**专属补充**卡片（挂在「基本信息」页签末尾）。
 *
 * 方案的文案编辑与基础素材共用同一套界面（见 ProductDetailDrawer 的信息页签）；
 * 这里只放基础素材没有的东西：规格文案映射、方案默认价/库存、以及文案检查提示。
 */
export default function PlanExtrasCard({ productId, draft, plans, settings, audit }: Props) {
  const { message } = App.useApp()
  const mut = usePlanMutations(productId)

  const [price, setPrice] = useState<number | null>(draft.default_price_cents)
  const [stock, setStock] = useState<number | null>(draft.default_stock)
  useEffect(() => {
    setPrice(draft.default_price_cents)
    setStock(draft.default_stock)
  }, [draft.id, draft.default_price_cents, draft.default_stock])

  const tpl = plans.templates.find((t) => t.code === draft.platform)
  const save = (data: Record<string, unknown>, tip: string) =>
    mut.patch.mutate({ draftId: draft.id, data }, {
      onSuccess: () => message.success(tip),
      onError: (e) => message.error(e.message),
    })

  // 规格文案映射：把基础素材里的规格值映射成该平台的写法
  const mapValues = Array.from(new Set(plans.spec_dims.flatMap((d) => d.values)))
  const setMapping = (src: string, dst: string) => {
    const next = { ...draft.spec_text }
    if (dst.trim()) next[src] = dst.trim()
    else delete next[src]
    save({ spec_text: next },
      dst.trim() ? `「${src}」在本平台写作「${dst.trim()}」` : `已取消「${src}」的映射`)
  }

  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="card-hd">
        <div>
          <h3>{draft.platform_label} · 方案专属设置</h3>
          <div className="sub">
            这些只在「{draft.platform_label}」有效；改它不影响基础素材与其他平台
          </div>
        </div>
      </div>
      <div className="card-bd">
        <div className="sect-t">规格文案映射</div>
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
        <div className="hint" style={{ marginTop: 8 }}>
          <InfoCircleOutlined /> 改完会把本方案**全部规格行**里对应的值一起改掉（基础素材不动）。
          {tpl?.require_latin_spec && (
            <span style={{ color: 'var(--orange-ink)' }}>
              {' '}{draft.platform_label} 要求规格值是英文——没映射完的中文会让就绪度的「规格文案已平台化」不得分。
            </span>
          )}
        </div>

        <div className="divider" style={{ margin: '16px 0' }} />

        <div className="sect-t">方案默认定价与库存</div>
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
              给「规格行还没单独定价」的情况兜底；存储仍是人民币分，{draft.currency} 只是展示
            </div>
          </div>
          <div className="fld">
            <label>默认库存</label>
            <InputNumber
              style={{ width: '100%' }}
              min={0}
              value={stock}
              placeholder="留空 = 用规格行自己的库存"
              onChange={(v) => setStock(v ?? null)}
              onBlur={() => { if (stock !== draft.default_stock) save({ default_stock: stock }, '已保存') }}
            />
          </div>
        </div>
      </div>

      {audit && !audit.ok && (
        <div className="card-bd" style={{ borderTop: '1px solid var(--hairline)' }}>
          <div className="sect-t">
            文案检查
            <Tooltip title="极限词/违禁词 + 海外方案残留中文 + 标题超该平台字数上限">
              <span style={{ marginLeft: 6, color: 'var(--label-4)', fontSize: 11 }}>（检查项说明）</span>
            </Tooltip>
          </div>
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
  )
}
