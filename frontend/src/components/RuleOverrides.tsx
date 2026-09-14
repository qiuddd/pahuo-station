import { Button, InputNumber, Popconfirm, Switch, Table, Tag, App } from 'antd'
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
    <div>
      <p style={{ color: 'var(--label-3)', marginBottom: 8, fontSize: 12.5 }}>
        以下为全局规则及当前覆盖值。覆盖仅作用于本商品；清除后恢复继承全局设置。
      </p>
      {groups.map((g) => {
        const rows = rules.filter((r) => r.rule_group === g.key)
        if (!rows.length) return null
        return (
          <div key={g.key} style={{ marginBottom: 16 }}>
            <h4>{g.label}</h4>
            <Table
              className="dense-table"
              size="small"
              rowKey="id"
              pagination={false}
              dataSource={rows}
              columns={[
                {
                  title: '名称',
                  dataIndex: 'name',
                  render: (v: string, r: EffectiveRule) => (
                    <>
                      {v} {r.overridden && <Tag className="pill-dot" color="purple">已覆盖</Tag>}
                    </>
                  ),
                },
                {
                  title: '类型',
                  dataIndex: 'calculation_type',
                  width: 110,
                  render: (t: string, r: EffectiveRule) =>
                    t === 'fixed_amount' ? '固定金额(分)' : t === 'percentage' ? `百分比(bps)` : '系统公式',
                },
                { title: '基准', dataIndex: 'calculation_basis', width: 90 },
                {
                  title: '生效值',
                  dataIndex: 'value',
                  width: 130,
                  render: (v: number, r: EffectiveRule) => (
                    <InputNumber
                      size="small"
                      value={v}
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
                  ),
                },
                {
                  title: '启用',
                  dataIndex: 'enabled',
                  width: 70,
                  render: (v: boolean, r: EffectiveRule) => (
                    <Switch
                      size="small"
                      checked={v}
                      onChange={(checked) => doSet(r, { enabled_override: checked })}
                    />
                  ),
                },
                {
                  title: '操作',
                  width: 80,
                  render: (_: unknown, r: EffectiveRule) => (
                    <Popconfirm
                      title="清除该规则的商品级覆盖？"
                      onConfirm={() =>
                        clearOverride.mutate(
                          { productId, ruleId: r.id },
                          { onSuccess: () => message.success('已恢复继承全局'), onError: (e) => message.error(e.message) },
                        )
                      }
                    >
                      <Button size="small" type="link" danger>
                        清除覆盖
                      </Button>
                    </Popconfirm>
                  ),
                },
              ]}
            />
          </div>
        )
      })}
    </div>
  )
}
