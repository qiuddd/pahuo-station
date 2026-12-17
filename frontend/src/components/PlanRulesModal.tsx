import { App, Form, Input, InputNumber, Modal, Popconfirm, Select, Switch } from 'antd'
import { useState } from 'react'
import {
  useCreateRule, useDeleteRule, usePatchRule, usePricingRules,
  useRestoreDefaultRules,
} from '../api/hooks'
import type { BasisConfig, PricingRule } from '../api/types'

const BASIS_LABELS: Record<string, string> = {
  list_price: '挂牌价',
  sale_price: '到手价',
  none: '-',
  weight: '按重量',
  market: '按市场',
  platform: '按平台',
}

/** 新增规则的基准可选范围（与后端 `_validate_rule` 一致：按重量只能是固定金额）。 */
const BASIS_OPTIONS: Record<'fixed_amount' | 'percentage', { value: string; label: string }[]> = {
  fixed_amount: [
    { value: 'none', label: '每单固定（不分基准）' },
    { value: 'weight', label: '按重量（分段取金额）' },
  ],
  percentage: [
    { value: 'sale_price', label: '到手价' },
    { value: 'list_price', label: '挂牌价' },
    { value: 'market', label: '按市场（费率表）' },
    { value: 'platform', label: '按平台（费率表）' },
  ],
}

/** 把表单里的「类型 + 基准」收敛成后端认识的组合（切类型时基准可能残留旧值）。 */
function normalizeBasis(ctype: string, basis: string): string {
  const allowed = BASIS_OPTIONS[ctype as 'fixed_amount' | 'percentage']
  if (allowed) return allowed.some((o) => o.value === basis) ? basis : allowed[0].value
  return 'none'
}

/** 多值基准配置弹窗：按重量分段 / 按市场费率 / 按平台费率（V2.1 §11）。 */
function BasisConfigModal({
  rule, platform, onClose, patchRule,
}: {
  rule: PricingRule
  platform: string
  onClose: () => void
  patchRule: ReturnType<typeof usePatchRule>
}) {
  const { message } = App.useApp()
  const basis = rule.calculation_basis
  const cfg = (rule.basis_config ?? {}) as Record<string, unknown>

  const [tiers, setTiers] = useState<{ max_kg: number; value: number }[]>(
    basis === 'weight'
      ? (((cfg.tiers as { max_kg: number; value: number }[]) ?? []).map((t) => ({
        max_kg: Number(t.max_kg), value: Number(t.value),
      })))
      : [])
  const [maps, setMaps] = useState<{ key: string; bps: number }[]>(
    basis === 'weight' ? []
      : Object.entries(cfg).map(([k, v]) => ({ key: k, bps: Number(v) })))

  const save = () => {
    let payload: BasisConfig
    if (basis === 'weight') {
      // 分 → 元展示，存回分钟（后端按分存档位金额）
      payload = { tiers: tiers.filter((t) => t.max_kg > 0).map((t) => ({ max_kg: t.max_kg, value: t.value })) }
    } else {
      const obj: Record<string, number> = {}
      maps.forEach((m) => { if (m.key.trim()) obj[m.key.trim().toUpperCase()] = m.bps })
      payload = obj
    }
    patchRule.mutate(
      { id: rule.id, data: { platform, basis_config: payload } },
      {
        onSuccess: () => { message.success('已保存配置'); onClose() },
        onError: (e) => message.error(e.message),
      },
    )
  }

  const hint = basis === 'weight'
    ? '按包裹重量取档位金额（元）。超出最大档按最大档封顶；商品没有重量时这项不计入，并会在成本明细里提示。'
    : basis === 'market'
      ? '按市场填费率（%）。配置里没有的市场按 0 计（例如国内平台不收关税）。'
      : '按平台填费率（%）。配置里没有的平台按 0 计。'

  return (
    <Modal
      open
      title={`配置 · ${rule.name}`}
      onCancel={onClose}
      onOk={save}
      okText="保存"
      cancelText="取消"
      width={520}
    >
      <div style={{ fontSize: 12, color: 'var(--label-2)', marginBottom: 12 }}>{hint}</div>

      {basis === 'weight' ? (
        <div className="basis-cfg">
          {tiers.map((t, i) => (
            <div className="basis-cfg-row" key={i}>
              <span className="k">不超过</span>
              <InputNumber size="small" min={0} step={0.1} value={t.max_kg}
                addonAfter="kg" style={{ width: 130 }}
                onChange={(v) => setTiers(tiers.map((x, j) =>
                  j === i ? { ...x, max_kg: (v as number) ?? 0 } : x))} />
              <span className="k" style={{ textAlign: 'right' }}>收</span>
              <InputNumber size="small" min={0} step={1} value={t.value / 100}
                prefix="¥" style={{ width: 120 }}
                onChange={(v) => setTiers(tiers.map((x, j) =>
                  j === i ? { ...x, value: Math.round(((v as number) ?? 0) * 100) } : x))} />
              <button type="button" className="txt"
                style={{ color: 'var(--red)', background: 'var(--red-soft)' }}
                onClick={() => setTiers(tiers.filter((_, j) => j !== i))}>删除</button>
            </div>
          ))}
          <button type="button" className="btn sm"
            onClick={() => setTiers([...tiers, { max_kg: 0.5, value: 0 }])}>
            + 加一档
          </button>
          {tiers.length === 0 && (
            <div className="hint">还没有档位——不配档位这项就不参与计算</div>
          )}
        </div>
      ) : (
        <div className="basis-cfg">
          {maps.map((m, i) => (
            <div className="basis-cfg-row" key={i}>
              <span className="k">{basis === 'market' ? '市场' : '平台'}</span>
              <Input size="small" value={m.key} style={{ width: 150 }}
                placeholder={basis === 'market' ? 'AU / US / EU' : 'xiaohongshu / xianyu / ebay'}
                onChange={(e) => setMaps(maps.map((x, j) =>
                  j === i ? { ...x, key: e.target.value } : x))} />
              <span className="k" style={{ textAlign: 'right' }}>费率</span>
              <InputNumber size="small" min={0} step={0.1} value={m.bps / 100}
                addonAfter="%" style={{ width: 120 }}
                onChange={(v) => setMaps(maps.map((x, j) =>
                  j === i ? { ...x, bps: Math.round(((v as number) ?? 0) * 100) } : x))} />
              <button type="button" className="txt"
                style={{ color: 'var(--red)', background: 'var(--red-soft)' }}
                onClick={() => setMaps(maps.filter((_, j) => j !== i))}>删除</button>
            </div>
          ))}
          <button type="button" className="btn sm"
            onClick={() => setMaps([...maps, {
              key: basis === 'market' ? 'AU' : 'ebay',
              bps: 0,
            }])}>
            + 加一项
          </button>
        </div>
      )}
    </Modal>
  )
}

/** 商品库工具栏的「参数覆盖」弹窗（v0.2.9 起＝**方案规则编辑器**）。
 *
 * 口径（用户 2026-09-21 确认）：规则按方案各存一套，作用范围就是**当前方案下的全部商品**；
 * 这里改值 / 切开关 / 增删规则都会立即生效，商品库数字同步重算。
 * 不再有商品级例外，所以没有勾选框、也没有「已覆盖 / 部分」标记。
 */
export default function PlanRulesModal({
  open, onClose, platform, platformLabel, scopeCount,
}: {
  open: boolean
  onClose: () => void
  platform: string
  platformLabel: string
  scopeCount: number
}) {
  const { message } = App.useApp()
  const { data: rules, isLoading } = usePricingRules(platform)
  const createRule = useCreateRule()
  const patchRule = usePatchRule()
  const deleteRule = useDeleteRule()
  const restoreRules = useRestoreDefaultRules()
  const [cfgRule, setCfgRule] = useState<PricingRule | null>(null)
  const [addGroup, setAddGroup] = useState<'cost' | 'discount'>('cost')
  const [addOpen, setAddOpen] = useState(false)
  const [form] = Form.useForm()

  const groups: { key: 'discount' | 'cost'; label: string }[] = [
    { key: 'discount', label: '优惠规则' },
    { key: 'cost', label: '成本规则' },
  ]

  const isMulti = (r: PricingRule) =>
    ['weight', 'market', 'platform'].includes(r.calculation_basis)
  const multiCount = (r: PricingRule) => {
    const cfg = (r.basis_config ?? {}) as Record<string, unknown>
    if (r.calculation_basis === 'weight') return ((cfg.tiers as unknown[]) ?? []).length
    return Object.keys(cfg).length
  }

  const saveValue = (r: PricingRule, yuan: number) => {
    const cents = Math.round(yuan * 100)
    if (cents === r.default_value) return
    patchRule.mutate({ id: r.id, data: { platform, default_value: cents } }, {
      onSuccess: () => message.success('已保存'),
      onError: (e) => message.error(e.message),
    })
  }

  const submitRule = () => {
    form.validateFields().then((v) => {
      const basis = normalizeBasis(v.calculation_type, v.calculation_basis)
      createRule.mutate({
        platform,
        name: v.name,
        rule_group: addGroup,
        calculation_type: v.calculation_type,
        calculation_basis: basis,
        default_value: Math.round(v.value * 100),
      }, {
        onSuccess: () => {
          message.success('规则已创建')
          setAddOpen(false)
          form.resetFields()
        },
        onError: (e) => message.error(e.message),
      })
    })
  }

  const row = (r: PricingRule) => (
    <tr key={r.id}>
      <td style={{ paddingLeft: 18, fontWeight: 500 }}>
        {r.name}
        {r.is_cross_border && (
          <span className="tag" style={{ marginLeft: 6, color: 'var(--purple-ink)', background: 'var(--purple-soft)' }}>
            跨境
          </span>
        )}
      </td>
      <td>
        <span className="tag">
          {r.calculation_type === 'fixed_amount' ? '固定金额'
            : r.calculation_type === 'percentage' ? '百分比' : '系统公式'}
        </span>
      </td>
      <td className="mute" style={{ fontSize: 12 }}>
        {BASIS_LABELS[r.calculation_basis] ?? r.calculation_basis}
      </td>
      <td className="right">
        {isMulti(r) ? (
          <button type="button" className="btn sm" onClick={() => setCfgRule(r)}>
            配置（{multiCount(r)} {r.calculation_basis === 'weight' ? '档' : '项'}）
          </button>
        ) : (
          <InputNumber
            size="small"
            value={r.default_value}
            disabled={!r.enabled}
            formatter={(val) => (r.calculation_type === 'percentage'
              ? `${((val ?? 0) / 100).toFixed(2)}%`
              : `${((val ?? 0) / 100).toFixed(2)}元`)}
            parser={(text) => {
              const n = parseFloat((text || '0').replace(/[^\d.-]/g, ''))
              return Number.isNaN(n) ? 0 : Math.round(n * 100)
            }}
            onBlur={(e) => {
              const raw = parseFloat(
                (e.target as HTMLInputElement).value.replace(/[^\d.-]/g, ''))
              if (!Number.isNaN(raw)) saveValue(r, raw)
            }}
            style={{ width: 118 }}
          />
        )}
      </td>
      <td className="colsel">
        <Switch
          size="small"
          checked={r.enabled}
          onChange={(checked) => patchRule.mutate(
            { id: r.id, data: { platform, enabled: checked } },
            {
              onSuccess: () => message.success(checked ? '已启用' : '已禁用'),
              onError: (e) => message.error(e.message),
            },
          )}
        />
      </td>
      <td>
        <div className="row-act">
          <Popconfirm
            title={`删除规则“${r.name}”？`}
            description="该方案的所有商品都会立刻按新规则重算"
            onConfirm={() => deleteRule.mutate({ id: r.id, platform }, {
              onSuccess: () => message.success('已删除'),
              onError: (e) => message.error(e.message),
            })}
          >
            <button type="button" className="txt"
              style={{ color: 'var(--red)', background: 'var(--red-soft)' }}>删除</button>
          </Popconfirm>
        </div>
      </td>
    </tr>
  )

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={780}
      title={`参数覆盖 · ${platformLabel}`}
    >
      <div style={{ fontSize: 12.5, color: 'var(--label-2)', marginBottom: 10, lineHeight: 1.7 }}>
        作用范围：<b>{platformLabel}</b> 下的<b>全部 {scopeCount} 个商品</b>
        {platform !== 'base' && '（商品库里还没建这个方案的商品，也按这套规则试算）'}。
        这里改数值 / 切开关 / 增删规则都会<b>立即</b>生效，下面商品库的数字会同步重算。
        <br />
        规则<b>按方案各存一套</b>：这里设的只影响「{platformLabel}」，其他方案与基础素材不受影响。
        规则都能删（含系统内置项），删错了点<b>恢复默认规则</b>补回来。
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <Select
          size="small"
          style={{ width: 110 }}
          value={addGroup}
          onChange={setAddGroup}
          options={[{ value: 'cost', label: '成本规则' }, { value: 'discount', label: '优惠规则' }]}
        />
        <button type="button" className="btn sm tinted" onClick={() => setAddOpen(true)}>＋ 新增规则</button>
        <button
          type="button"
          className="btn sm"
          disabled={restoreRules.isPending}
          title="把上面被删掉的内置规则补回来（已有的不动）"
          onClick={() => restoreRules.mutate(platform, {
            onSuccess: (r) => message.success(
              r.restored ? `已补回 ${r.restored} 条内置规则` : '内置规则都在，没有需要补回的'),
            onError: (e) => message.error(e.message),
          })}
        >
          恢复默认规则
        </button>
      </div>
      {groups.map((g) => {
        const rows = (rules ?? []).filter((r) => r.rule_group === g.key)
        return (
          <div className="card" key={g.key} style={{ marginBottom: 12 }}>
            <div className="card-hd">
              <div>
                <h3>{g.label}</h3>
                <div className="sub">这一套只作用于「{platformLabel}」方案</div>
              </div>
            </div>
            <div className="card-bd flush">
              <table className="tbl auto">
                <colgroup>
                  <col style={{ width: '30%' }} /><col style={{ width: '12%' }} />
                  <col style={{ width: '10%' }} /><col style={{ width: '14%' }} />
                  <col style={{ width: '8%' }} /><col style={{ width: '12%' }} />
                </colgroup>
                <thead>
                  <tr>
                    <th style={{ paddingLeft: 18 }}>名称</th>
                    <th>类型</th>
                    <th>基准</th>
                    <th className="right">生效值</th>
                    <th className="c">启用</th>
                    <th className="right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.length ? rows.map(row) : (
                    <tr>
                      <td colSpan={6}>
                        <div className="hint" style={{ paddingLeft: 0 }}>
                          这一组还没有规则——用上方「＋ 新增规则」自己加，
                          或点「恢复默认规则」把内置项补回来
                        </div>
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )
      })}
      {isLoading && !rules && <div className="mute" style={{ fontSize: 12 }}>正在读取规则…</div>}

      {cfgRule && (
        <BasisConfigModal
          rule={cfgRule}
          platform={platform}
          onClose={() => setCfgRule(null)}
          patchRule={patchRule}
        />
      )}

      <Modal
        title={`新增${addGroup === 'cost' ? '成本' : '优惠'}规则`}
        open={addOpen}
        onCancel={() => setAddOpen(false)}
        onOk={submitRule}
        okButtonProps={{ loading: createRule.isPending }}
      >
        <Form form={form} layout="vertical"
          initialValues={{ calculation_type: 'fixed_amount', value: 0, calculation_basis: 'none' }}>
          <Form.Item label="规则名称" name="name" rules={[{ required: true, message: '请输入名称' }]}>
            <Input placeholder="如：包装材料费" />
          </Form.Item>
          <Form.Item label="计算类型" name="calculation_type">
            <Select
              options={[
                { value: 'fixed_amount', label: '固定金额（元/单）' },
                { value: 'percentage', label: '百分比（%）' },
              ]}
            />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.calculation_type !== b.calculation_type}>
            {({ getFieldValue }) => (
              <Form.Item label="计算基准" name="calculation_basis">
                <Select
                  options={BASIS_OPTIONS[
                    getFieldValue('calculation_type') === 'percentage'
                      ? 'percentage' : 'fixed_amount']}
                />
              </Form.Item>
            )}
          </Form.Item>
          <Form.Item label="默认值" name="value" rules={[{ required: true }]}>
            <InputNumber min={0} step={0.1} style={{ width: 160 }} />
          </Form.Item>
          <div className="hint" style={{ marginTop: -8 }}>
            选「按重量 / 按市场 / 按平台」时，默认值只是兜底，
            创建后点该行的「配置」逐档 / 逐项填明细。
          </div>
        </Form>
      </Modal>
    </Modal>
  )
}
