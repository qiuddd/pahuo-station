import { useEffect, useState } from 'react'
import {
  App, Button, Form, Input, InputNumber, Modal, Popconfirm, Radio, Select, Space, Switch, Tag,
} from 'antd'
import {
  useBackups, useCategories, useCategoryMutations, useCreateBackup, useCreateRule,
  useDeleteRule, usePatchRule, usePickFolder, usePricingRules, usePutSettings,
  useRestoreBackup, useSettings,
} from '../api/hooks'
import type { BackupInfo, PricingRule } from '../api/types'

/** 规则表的一行（成本 / 优惠），DOM 照原型的 .tbl 写 */
function RuleRows({
  rows, group, patchRule, deleteRule, message,
}: {
  rows: PricingRule[]
  group: 'discount' | 'cost'
  patchRule: ReturnType<typeof usePatchRule>
  deleteRule: ReturnType<typeof useDeleteRule>
  message: ReturnType<typeof App.useApp>['message']
}) {
  const groupLabel = group === 'discount' ? '优惠' : '成本'
  return (
    <>
      {rows.map((r, i) => (
        <tr key={r.id} className={i === rows.length - 1 ? 'grp-end' : ''}>
          <td style={{ paddingLeft: 18, fontWeight: 500 }}>{r.name}</td>
          <td><span className="tag">{r.calculation_type === 'fixed_amount' ? '固定金额' : r.calculation_type === 'percentage' ? '百分比' : '系统公式'}</span></td>
          <td className="mute" style={{ fontSize: 12 }}>
            {r.calculation_basis === 'list_price' ? '挂牌价' : r.calculation_basis === 'sale_price' ? '到手价' : '-'}
          </td>
          <td className="right">
            <InputNumber
              size="small"
              value={r.default_value}
              disabled={!r.enabled}
              formatter={(val) => (r.calculation_type === 'percentage' ? `${((val ?? 0) / 100).toFixed(2)}%` : `${((val ?? 0) / 100).toFixed(2)}元`)}
              parser={(text) => {
                const n = parseFloat((text || '0').replace(/[^\d.-]/g, ''))
                return Number.isNaN(n) ? 0 : Math.round(n * (r.calculation_type === 'percentage' ? 10000 : 100))
              }}
              onBlur={(e) => {
                const raw = parseFloat((e.target as HTMLInputElement).value.replace(/[^\d.-]/g, ''))
                if (!Number.isNaN(raw)) {
                  const cents = Math.round(raw * (r.calculation_type === 'percentage' ? 10000 : 100))
                  if (cents !== r.default_value) {
                    patchRule.mutate(
                      { id: r.id, data: { default_value: cents } },
                      { onSuccess: () => message.success('已保存'), onError: (err) => message.error(err.message) },
                    )
                  }
                }
              }}
              style={{ width: 110 }}
            />
          </td>
          <td className="colsel">
            <Switch
              size="small"
              checked={r.enabled}
              onChange={(checked) => patchRule.mutate(
                { id: r.id, data: { enabled: checked } },
                { onSuccess: () => message.success(checked ? '已启用' : '已禁用'), onError: (err) => message.error(err.message) },
              )}
            />
          </td>
          <td>
            <div className="row-act">
              {!r.system_key && (
                <Popconfirm
                  title={`删除${groupLabel}规则“${r.name}”？`}
                  description="相关商品覆盖值将一并删除"
                  onConfirm={() => deleteRule.mutate(r.id, {
                    onSuccess: () => message.success('已删除'),
                    onError: (err) => message.error(err.message),
                  })}
                >
                  <button type="button" className="txt" style={{ color: 'var(--red)', background: 'var(--red-soft)' }}>删除</button>
                </Popconfirm>
              )}
            </div>
          </td>
        </tr>
      ))}
    </>
  )
}

function RuleTable({
  title, rows, group, patchRule, deleteRule, message,
}: {
  title: string
  rows: PricingRule[]
  group: 'discount' | 'cost'
  patchRule: ReturnType<typeof usePatchRule>
  deleteRule: ReturnType<typeof useDeleteRule>
  message: ReturnType<typeof App.useApp>['message']
}) {
  return (
    <table className="tbl auto">
      <colgroup>
        <col style={{ width: '30%' }} /><col style={{ width: '12%' }} /><col style={{ width: '10%' }} />
        <col style={{ width: '14%' }} /><col style={{ width: '8%' }} /><col style={{ width: '12%' }} />
      </colgroup>
      <thead>
        <tr>
          <th style={{ paddingLeft: 18 }}>名称</th>
          <th>类型</th>
          <th>基准</th>
          <th className="right">{title}</th>
          <th className="c">启用</th>
          <th className="right">操作</th>
        </tr>
      </thead>
      <tbody>
        <RuleRows rows={rows} group={group} patchRule={patchRule} deleteRule={deleteRule} message={message} />
      </tbody>
    </table>
  )
}

export default function SettingsPage() {
  const { message, modal } = App.useApp()
  const [form] = Form.useForm()
  const [ruleForm] = Form.useForm()

  const { data: settings } = useSettings()
  const { data: rules } = usePricingRules()
  const { data: backups } = useBackups()
  const { data: categories } = useCategories()

  const putSettings = usePutSettings()
  const createRule = useCreateRule()
  const patchRule = usePatchRule()
  const deleteRule = useDeleteRule()
  const createBackup = useCreateBackup()
  const pickFolder = usePickFolder()
  const restoreBackup = useRestoreBackup()
  const catMut = useCategoryMutations()

  /** 弹系统原生文件夹窗口选备份目录，选完立即保存（无需再点「保存设置」） */
  const onPickFolder = () => {
    pickFolder.mutate(undefined, {
      onSuccess: (r) => {
        if (!r.path) return // 用户取消
        form.setFieldValue('backup_dir', r.path)
        putSettings.mutate(
          { backup_dir: r.path },
          {
            onSuccess: () => message.success(`备份目录已设为 ${r.path}`),
            onError: (e) => message.error(e.message),
          },
        )
      },
      onError: (e) => message.error(e.message),
    })
  }

  /** 还原备份：还原前后端会自动做一次安全备份，完成后整页刷新 */
  const confirmRestore = (b: BackupInfo) => {
    modal.confirm({
      title: `还原备份「${b.name}」？`,
      content: (
        <div style={{ color: 'var(--label-2)' }}>
          当前数据库与图片目录会先自动做一次安全备份（pre-restore-*.zip），然后用该备份覆盖。
          还原完成后页面自动刷新；正在采集时请等采集完成再还原。
        </div>
      ),
      okText: '确认还原',
      okButtonProps: { danger: true },
      onOk: () => restoreBackup.mutateAsync(b.name).then(
        (r) => {
          message.success(`已还原「${r.restored}」（还原前已自动备份 ${r.safety_backup}），页面即将刷新…`)
          setTimeout(() => window.location.reload(), 1500)
        },
        (e) => { message.error(e.message); throw e },
      ),
    })
  }

  const [addRuleOpen, setAddRuleOpen] = useState(false)
  const [addRuleGroup, setAddRuleGroup] = useState<'discount' | 'cost'>('cost')
  const [newCatName, setNewCatName] = useState('')
  const [newCatPrefix, setNewCatPrefix] = useState('')

  useEffect(() => {
    if (settings) {
      form.setFieldsValue({
        ...settings,
        target_margin_pct: settings.target_margin_bps / 100,
        return_rate_pct: settings.return_rate_bps / 100,
        rounding_step_yuan: settings.price_rounding_step_cents / 100,
        return_loss_yuan: settings.return_loss_per_order_cents / 100,
      })
    }
  }, [settings, form])

  const saveSettings = () => {
    form.validateFields().then((v) => {
      putSettings.mutate(
        {
          low_stock_threshold: v.low_stock_threshold,
          target_margin_bps: Math.round(v.target_margin_pct * 100),
          price_rounding_step_cents: Math.round(v.rounding_step_yuan * 100),
          return_rate_bps: Math.round(v.return_rate_pct * 100),
          return_loss_per_order_cents: Math.round(v.return_loss_yuan * 100),
          exchange_rate_mode: v.exchange_rate_mode,
          ...(v.exchange_rate_mode === 'manual' && v.exchange_rate != null ? { exchange_rate: v.exchange_rate } : {}),
          ...(v.exchange_rate_mode === 'manual' && v.exchange_rate_usd != null ? { exchange_rate_usd: v.exchange_rate_usd } : {}),
          backup_keep_count: v.backup_keep_count,
          backup_dir: v.backup_dir ?? '',
          firecrawl_fallback_1688: v.firecrawl_fallback_1688,
          skip_1688_human_verification: v.skip_1688_human_verification,
        },
        { onSuccess: () => message.success('设置已保存'), onError: (e) => message.error(e.message) },
      )
    })
  }

  const submitRule = () => {
    ruleForm.validateFields().then((v) => {
      createRule.mutate(
        {
          name: v.name,
          rule_group: addRuleGroup,
          calculation_type: v.calculation_type,
          calculation_basis: v.calculation_type === 'fixed_amount' ? 'none' : v.calculation_basis,
          default_value: Math.round(v.value * (v.calculation_type === 'percentage' ? 10000 : 100)),
        },
        {
          onSuccess: () => { message.success('规则已创建'); setAddRuleOpen(false); ruleForm.resetFields() },
          onError: (e) => message.error(e.message),
        },
      )
    })
  }

  const costRules = (rules ?? []).filter((r) => r.rule_group === 'cost')
  const promoRules = (rules ?? []).filter((r) => r.rule_group === 'discount')

  return (
    <div className="scroller">
      <div style={{ maxWidth: 1080, margin: '0 auto' }}>
        {/* ── 全局参数 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>全局参数</h3>
              <div className="sub">影响采集、定价与备份的全局默认值</div>
            </div>
          </div>
          <div className="card-bd">
            <Form form={form} layout="vertical" disabled={!settings}>
              <div className="grid4">
                <Form.Item label="低库存阈值（件）" name="low_stock_threshold">
                  <InputNumber style={{ width: '100%' }} />
                </Form.Item>
                <Form.Item
                  label="目标成本加成率（%）"
                  name="target_margin_pct"
                  tooltip="加成率 = 利润 ÷ 总成本。100% 表示利润等于成本（售价约为成本的 2 倍）。用于计算建议最低价与自动定价。"
                >
                  <InputNumber min={0} max={10000} step={1} style={{ width: '100%' }} />
                </Form.Item>
                <Form.Item label="售价取整步长（元）" name="rounding_step_yuan">
                  <InputNumber min={0} step={0.1} style={{ width: '100%' }} />
                </Form.Item>
                <Form.Item label="退货率（%）" name="return_rate_pct">
                  <InputNumber min={0} max={100} style={{ width: '100%' }} />
                </Form.Item>
                <Form.Item label="单笔退货损失（元）" name="return_loss_yuan">
                  <InputNumber min={0} style={{ width: '100%' }} />
                </Form.Item>
                <Form.Item
                  label="备份保留数量"
                  name="backup_keep_count"
                  tooltip="最多保留 7 份，超出自动删除最旧的。每天首次启动会自动备份一次。"
                >
                  <InputNumber min={1} max={7} style={{ width: '100%' }} />
                </Form.Item>
                <div style={{ gridColumn: 'span 2' }}>
                  <Form.Item
                    label="备份目录（可选）"
                    name="backup_dir"
                    tooltip="备份文件保存位置；留空使用程序默认的 data/backups 目录。点「选择…」弹出系统文件夹窗口挑选，选完自动保存。"
                  >
                    <div style={{ display: 'flex', gap: 8 }}>
                      <Input
                        placeholder="默认 data/backups"
                        allowClear
                        style={{ fontFamily: 'var(--mono)', fontSize: 12 }}
                      />
                      <button
                        type="button"
                        className="btn"
                        style={{ flex: 'none' }}
                        disabled={pickFolder.isPending}
                        onClick={onPickFolder}
                      >
                        {pickFolder.isPending ? '选择中…' : '选择…'}
                      </button>
                    </div>
                  </Form.Item>
                </div>
              </div>

              <div className="divider" />

              <div className="grid2" style={{ gap: '16px 40px' }}>
                <div>
                  <Form.Item
                    label="1688 采集云端兜底"
                    name="firecrawl_fallback_1688"
                    valuePropName="checked"
                    tooltip="开启后，1688 本地浏览器采集失败或数据不完整时，自动用 Firecrawl 云端通道重试一次（消耗 Firecrawl 配额）。"
                  >
                    <Switch />
                  </Form.Item>
                  <Form.Item
                    label="跳过 1688 人工验证"
                    name="skip_1688_human_verification"
                    valuePropName="checked"
                    tooltip="开启后 1688 采集不再弹出验证窗口等到您手动验证，直接走 Firecrawl 云端通道。当系统连续两次人工验证失败（浏览器环境被风控拉黑）时会自动打开。滑块一直提示验证失败时可保持开启。"
                  >
                    <Switch />
                  </Form.Item>
                </div>
                <div>
                  <div className="sect-t">汇率模式</div>
                  <Form.Item name="exchange_rate_mode">
                    <Radio.Group
                      options={[
                        { value: 'auto', label: '自动获取（每日启动时刷新）' },
                        { value: 'manual', label: '手动设置' },
                      ]}
                    />
                  </Form.Item>
                  <Form.Item noStyle shouldUpdate={(a, b) => a.exchange_rate_mode !== b.exchange_rate_mode}>
                    {({ getFieldValue }) =>
                      getFieldValue('exchange_rate_mode') === 'manual' ? (
                        <div className="grid2" style={{ marginTop: 12 }}>
                          <Form.Item label="手动汇率（1 CNY = ? AUD）" name="exchange_rate">
                            <InputNumber min={0.01} step={0.01} style={{ width: '100%' }} />
                          </Form.Item>
                          <Form.Item label="手动汇率（1 CNY = ? USD）" name="exchange_rate_usd">
                            <InputNumber min={0.01} step={0.01} style={{ width: '100%' }} />
                          </Form.Item>
                        </div>
                      ) : (
                        <div
                          className="field mono"
                          style={{ height: 'auto', padding: '9px 11px', color: 'var(--label-2)', lineHeight: 1.7, marginTop: 12, fontSize: 11.5 }}
                        >
                          当前自动汇率：<br />
                          1 CNY = {settings?.exchange_rate ?? '-'} AUD / {settings?.exchange_rate_usd ?? '-'} USD
                          {settings?.exchange_rate_date
                            ? <span style={{ color: 'var(--label-4)' }}>（{new Date(settings.exchange_rate_date).toLocaleDateString()}）</span>
                            : ''}
                        </div>
                      )
                    }
                  </Form.Item>
                  <button
                    type="button"
                    className="btn primary"
                    style={{ marginTop: 12 }}
                    disabled={putSettings.isPending}
                    onClick={saveSettings}
                  >
                    {putSettings.isPending ? '保存中…' : '保存设置'}
                  </button>
                </div>
              </div>
            </Form>
          </div>
        </div>

        {/* ── 定价规则 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>定价规则</h3>
              <div className="sub">全局默认，商品可单独覆盖</div>
            </div>
            <div className="sp">
              <Select
                size="small"
                style={{ width: 110 }}
                value={addRuleGroup}
                onChange={setAddRuleGroup}
                options={[{ value: 'cost', label: '成本规则' }, { value: 'discount', label: '优惠规则' }]}
              />
              <button type="button" className="btn sm tinted" onClick={() => setAddRuleOpen(true)}>＋ 新增规则</button>
            </div>
          </div>
          <div className="card-bd flush">
            <div className="sect-t" style={{ padding: '14px 18px 0' }}>成本准则 · {costRules.length}</div>
            <RuleTable title="成本值" rows={costRules} group="cost" patchRule={patchRule} deleteRule={deleteRule} message={message} />
            <div className="sect-t" style={{ padding: '20px 18px 0' }}>优惠准则 · {promoRules.length}</div>
            <RuleTable title="优惠值" rows={promoRules} group="discount" patchRule={patchRule} deleteRule={deleteRule} message={message} />
          </div>
        </div>

        {/* ── 商品分类 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>商品分类</h3>
              <div className="sub">用于商品库筛选与批量操作</div>
            </div>
            <div className="sp">
              <button
                type="button"
                className="btn sm tinted"
                onClick={() => {
                  setNewCatName('')
                  setNewCatPrefix('')
                  modal.confirm({
                    title: '新增分类',
                    content: (
                      <div style={{ marginTop: 12 }}>
                        <Input
                          placeholder="分类名称"
                          value={newCatName}
                          onChange={(e) => setNewCatName(e.target.value)}
                          style={{ marginBottom: 8 }}
                        />
                        <Input
                          placeholder="货号字母代码（1 个字母，如 A/B/C/D，可留空）"
                          maxLength={1}
                          value={newCatPrefix}
                          onChange={(e) => setNewCatPrefix(e.target.value.toUpperCase().replace(/[^A-Z]/g, ''))}
                        />
                        <div style={{ color: 'var(--label-3)', fontSize: 12, marginTop: 4 }}>
                          设置后，该分类下新入库商品的货号以这个字母开头（如 B0001）。
                        </div>
                      </div>
                    ),
                    onOk: () => {
                      const name = newCatName.trim()
                      if (!name) { message.warning('名称不能为空'); return Promise.reject(new Error('empty')) }
                      return catMut.create.mutateAsync({ name, code_prefix: newCatPrefix || null }).then(
                        () => message.success('已创建'),
                        (e: any) => { message.error(e.message); throw e },
                      )
                    },
                  })
                }}
              >
                ＋ 新增分类
              </button>
            </div>
          </div>
          <div className="card-bd">
            {(categories ?? []).length ? (
              <div className="rowflex">
                {(categories ?? []).map((c) => (
                  <Tag
                    key={c.id}
                    closable
                    style={{ fontSize: 12, cursor: 'pointer' }}
                    onClick={() => {
                      setNewCatPrefix(c.code_prefix ?? '')
                      modal.confirm({
                        title: `编辑分类「${c.name}」的货号字母`,
                        content: (
                          <div style={{ marginTop: 12 }}>
                            <Input
                              placeholder="1 个字母，如 A/B/C/D（留空 = 用默认 A）"
                              maxLength={1}
                              value={newCatPrefix}
                              onChange={(e) => setNewCatPrefix(e.target.value.toUpperCase().replace(/[^A-Z]/g, ''))}
                            />
                            <div style={{ color: 'var(--label-3)', fontSize: 12, marginTop: 4 }}>
                              保存后，把商品改到该分类时会自动重编货号（序号保留、升为 4 位）。
                            </div>
                          </div>
                        ),
                        onOk: () => catMut.patch.mutateAsync(
                          { id: c.id, data: { code_prefix: newCatPrefix || null } },
                        ).then(
                          () => message.success('已保存'),
                          (e: any) => { message.error(e.message); throw e },
                        ),
                      })
                    }}
                    onClose={(e) => {
                      e.preventDefault()
                      modal.confirm({
                        title: `删除分类“${c.name}”？`,
                        content: `该分类下有 ${c.product_count} 个商品，删除后这些商品将变为“未分类”。`,
                        onOk: () => catMut.remove.mutate(c.id, {
                          onSuccess: () => message.success('已删除'),
                          onError: (err) => message.error(err.message),
                        }),
                      })
                    }}
                  >
                    {c.code_prefix ? `[${c.code_prefix}] ` : ''}{c.name}（{c.product_count}）
                  </Tag>
                ))}
              </div>
            ) : (
              <div className="empty" style={{ padding: '32px 20px' }}>
                <b>暂无分类</b>新增分类后可在商品列表中批量归类
              </div>
            )}
          </div>
        </div>

        {/* ── 数据备份 ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>数据备份</h3>
              <div className="sub">
                每天首次启动自动备份，最多保留 7 份
                {settings?.backup_dir ? ` · 目录 ${settings.backup_dir}` : ' · 默认 data/backups'}
              </div>
            </div>
            <div className="sp">
              <button
                type="button"
                className="btn sm tinted"
                disabled={createBackup.isPending}
                onClick={() => createBackup.mutate(undefined, {
                  onSuccess: (r) => message.success(`已创建备份：${r.name}`),
                  onError: (e) => message.error(e.message),
                })}
              >
                {createBackup.isPending ? '备份中…' : '立即备份'}
              </button>
            </div>
          </div>
          <div className="card-bd flush">
            <table className="tbl auto">
              <colgroup>
                <col style={{ width: '46%' }} /><col style={{ width: '14%' }} />
                <col style={{ width: '26%' }} /><col style={{ width: '14%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th style={{ paddingLeft: 18 }}>备份文件</th>
                  <th className="right">大小</th>
                  <th>创建时间</th>
                  <th className="right">操作</th>
                </tr>
              </thead>
              <tbody>
                {(backups ?? []).map((b, i) => (
                  <tr key={b.name} className={i === (backups ?? []).length - 1 ? 'grp-end' : ''}>
                    <td style={{ paddingLeft: 18 }}><span className="tag mono" style={{ fontSize: 11.5 }}>{b.name}</span></td>
                    <td className="right num strong">{(b.size_bytes / 1024 / 1024).toFixed(2)} MB</td>
                    <td className="num mute" style={{ fontSize: 12 }}>{new Date(b.created_at).toLocaleString()}</td>
                    <td>
                      <div className="row-act">
                        <button
                          type="button"
                          className="txt"
                          disabled={restoreBackup.isPending && restoreBackup.variables === b.name}
                          onClick={() => confirmRestore(b)}
                        >
                          {restoreBackup.isPending && restoreBackup.variables === b.name ? '还原中…' : '还原'}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                {!(backups ?? []).length && (
                  <tr><td colSpan={4}><div className="empty">暂无备份</div></td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* 新增规则弹窗 */}
      <Modal
        title={`新增${addRuleGroup === 'cost' ? '成本' : '优惠'}规则`}
        open={addRuleOpen}
        onCancel={() => setAddRuleOpen(false)}
        onOk={submitRule}
        okButtonProps={{ loading: createRule.isPending }}
      >
        <Form form={ruleForm} layout="vertical" initialValues={{ calculation_type: 'fixed_amount', value: 0, calculation_basis: 'sale_price' }}>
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
            {({ getFieldValue }) =>
              getFieldValue('calculation_type') === 'percentage' ? (
                <Form.Item label="计算基准" name="calculation_basis">
                  <Select
                    options={[
                      { value: 'sale_price', label: '到手价' },
                      { value: 'list_price', label: '挂牌价' },
                    ]}
                  />
                </Form.Item>
              ) : null
            }
          </Form.Item>
          <Form.Item label="默认值" name="value" rules={[{ required: true }]}>
            <InputNumber min={0} step={0.1} style={{ width: 160 }} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
