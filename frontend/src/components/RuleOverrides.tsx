import { App, InputNumber, Popconfirm, Switch } from 'antd'
import { useClearOverride, useSetOverride } from '../api/hooks'
import type { EffectiveRule } from '../api/types'

/** 商品级规则覆盖编辑（继承全局参数 + 商品级覆盖，PRD #66） */
export default function RuleOverrides({ productId, rules }: { productId: number; rules: EffectiveRule[] }) {
  const { message } = App.useApp()
  const setOverride = useSetOverride()
  const clearOverride = useClearOverride()

  const doSet = (rule: EffectiveRule, data: { override_value?: number | null; enabled_override?: boolean | null }) => {
    setOverride.mutate(
      { productId, rule_definition_id: rule.id, ...data },
      { onSuccess: () => message.success('已保存覆盖值'), onError: (e) => message.error(e.message) },
    )
  }

  const groups: { key: 'discount' | 'cost'; label: string }[] = [
    { key: 'discount', label: '优惠规则' },
    { key: 'cost', label: '成本规则' },
  ]

  return (
    <>
      {groups.map((g) => {
        const rows = rules.filter((r) => r.rule_group === g.key)
        if (!rows.length) return null
        return (
          <div className="card" key={g.key}>
            <div className="card-hd">
              <div>
                <h3>{g.label}</h3>
                <div className="sub">留空或未覆盖时继承全局设置</div>
              </div>
            </div>
            <div className="card-bd flush">
              <table className="tbl auto">
                <colgroup>
                  <col style={{ width: '26%' }} /><col style={{ width: '13%' }} /><col style={{ width: '11%' }} />
                  <col style={{ width: '15%' }} /><col style={{ width: '9%' }} /><col style={{ width: '12%' }} />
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
                  {rows.map((r, i) => (
                    <tr key={r.id} className={i === rows.length - 1 ? 'grp-end' : ''}>
                      <td style={{ paddingLeft: 18, fontWeight: 500 }}>
                        {r.name}
                        {r.overridden && <span className="pill purple no-dot" style={{ marginLeft: 6 }}>已覆盖</span>}
                      </td>
                      <td>
                        <span className="tag">
                          {r.calculation_type === 'fixed_amount' ? '固定金额(分)' : r.calculation_type === 'percentage' ? '百分比(bps)' : '系统公式'}
                        </span>
                      </td>
                      <td className="mute" style={{ fontSize: 12 }}>{r.calculation_basis}</td>
                      <td className="right">
                        <InputNumber
                          size="small"
                          value={r.value}
                          disabled={!r.enabled}
                          formatter={(val) => {
                            if (r.calculation_type === 'percentage') return `${((val ?? 0) / 100).toFixed(2)}%`
                            return `${((val ?? 0) / 100).toFixed(2)}元`
                          }}
                          parser={(text) => {
                            const n = parseFloat((text || '0').replace(/[^\d.-]/g, ''))
                            return Number.isNaN(n) ? 0 : Math.round(n * (r.calculation_type === 'percentage' ? 10000 : 100))
                          }}
                          onBlur={(e) => {
                            const raw = parseFloat((e.target as HTMLInputElement).value.replace(/[^\d.-]/g, ''))
                            if (!Number.isNaN(raw)) {
                              const cents = Math.round(raw * (r.calculation_type === 'percentage' ? 10000 : 100))
                              if (cents !== r.value) doSet(r, { override_value: cents })
                            }
                          }}
                          style={{ width: 120 }}
                        />
                      </td>
                      <td className="colsel">
                        <Switch
                          size="small"
                          checked={r.enabled}
                          onChange={(checked) => doSet(r, { enabled_override: checked })}
                        />
                      </td>
                      <td>
                        <div className="row-act">
                          <Popconfirm
                            title="清除该规则的商品级覆盖？"
                            onConfirm={() =>
                              clearOverride.mutate(
                                { productId, ruleId: r.id },
                                { onSuccess: () => message.success('已恢复继承全局'), onError: (e) => message.error(e.message) },
                              )
                            }
                          >
                            <button type="button" className="txt" style={{ color: 'var(--red)', background: 'var(--red-soft)' }}>
                              清除覆盖
                            </button>
                          </Popconfirm>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )
      })}
    </>
  )
}
