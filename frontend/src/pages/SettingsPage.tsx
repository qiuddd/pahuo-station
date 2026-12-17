import { useEffect, useState } from 'react'
import {
  App, Button, Form, Input, InputNumber, Modal, Radio, Select, Space, Switch, Tag,
} from 'antd'
import {
  useBackups, useCategories, useCategoryMutations, useCreateBackup,
  usePickFolder, usePutSettings,
  useRestoreBackup, useSettings, usePlatformTemplates,
} from '../api/hooks'
import { usePatchPlatformTemplate } from '../api/planHooks'
import type { BackupInfo } from '../api/types'
import { ROUNDING_LABELS, type PriceRoundingStrategy } from '../api/types'

export default function SettingsPage() {
  const { message, modal } = App.useApp()
  const [form] = Form.useForm()

  const { data: settings } = useSettings()
  const { data: backups } = useBackups()
  const { data: categories } = useCategories()

  const putSettings = usePutSettings()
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

  const [newCatName, setNewCatName] = useState('')
  const [newCatPrefix, setNewCatPrefix] = useState('')

  const { data: templates } = usePlatformTemplates()
  const patchTemplate = usePatchPlatformTemplate()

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
          price_rounding_strategy: v.price_rounding_strategy,
          stale_source_days: v.stale_source_days,
          default_platform: v.default_platform,
        },
        { onSuccess: () => message.success('设置已保存'), onError: (e) => message.error(e.message) },
      )
    })
  }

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

                {/* ── V2.1 新增：取整策略 / 数据陈旧阈值 / 就绪度默认平台 ── */}
                <Form.Item
                  label="售价取整方式"
                  name="price_rounding_strategy"
                  tooltip="建议最低价按这个方式向上取整（只会往上取，不会低于算出来的最低价）。"
                >
                  <Select
                    options={(Object.keys(ROUNDING_LABELS) as PriceRoundingStrategy[])
                      .map((k) => ({ value: k, label: ROUNDING_LABELS[k] }))}
                  />
                </Form.Item>
                <Form.Item
                  label="数据陈旧阈值（天）"
                  name="stale_source_days"
                  tooltip="超过这么多天没重新采集的货源，会在商品库和货源监看页标「数据陈旧」。"
                >
                  <InputNumber min={1} max={365} style={{ width: '100%' }} />
                </Form.Item>
                <Form.Item
                  label="就绪度默认平台"
                  name="default_platform"
                  tooltip="商品库「就绪度」列与「只看未就绪」筛选默认按这个平台算（商品库顶部可临时切换）。"
                >
                  <Select
                    options={(templates ?? []).filter((t) => t.enabled)
                      .map((t) => ({ value: t.code, label: t.label }))}
                  />
                </Form.Item>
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

        {/* ── 平台定义（V2.1：字数/张数上限按可配置处理，不硬编码） ── */}
        <div className="card">
          <div className="card-hd">
            <div>
              <h3>平台方案定义</h3>
              <div className="sub">
                各平台的标题字数上限、图片张数要求、币种与市场 —— 就绪度体检按这里的标准打分
              </div>
            </div>
          </div>
          <div className="card-bd flush">
            <table className="tbl auto">
              <thead>
                <tr>
                  <th style={{ paddingLeft: 18 }}>平台</th>
                  <th>标题上限</th>
                  <th>主图下限</th>
                  <th>详情图下限</th>
                  <th>币种</th>
                  <th>市场</th>
                  <th className="c">要求英文规格</th>
                  <th className="c">启用</th>
                </tr>
              </thead>
              <tbody>
                {(templates ?? []).map((t) => (
                  <tr key={t.code}>
                    <td style={{ paddingLeft: 18, fontWeight: 500 }}>{t.label}</td>
                    <td>
                      <InputNumber size="small" min={1} value={t.title_max} addonAfter="字"
                        style={{ width: 108 }}
                        onBlur={(e) => {
                          const v = parseInt((e.target as HTMLInputElement).value, 10)
                          if (!Number.isNaN(v) && v !== t.title_max) {
                            patchTemplate.mutate({ code: t.code, data: { title_max: v } },
                              { onSuccess: () => message.success(`${t.label} 标题上限已改为 ${v} 字`) })
                          }
                        }} />
                    </td>
                    <td>
                      <InputNumber size="small" min={0} value={t.main_image_min} addonAfter="张"
                        style={{ width: 108 }}
                        onBlur={(e) => {
                          const v = parseInt((e.target as HTMLInputElement).value, 10)
                          if (!Number.isNaN(v) && v !== t.main_image_min) {
                            patchTemplate.mutate({ code: t.code, data: { main_image_min: v } })
                          }
                        }} />
                    </td>
                    <td>
                      <InputNumber size="small" min={0} value={t.detail_image_min} addonAfter="张"
                        style={{ width: 108 }}
                        onBlur={(e) => {
                          const v = parseInt((e.target as HTMLInputElement).value, 10)
                          if (!Number.isNaN(v) && v !== t.detail_image_min) {
                            patchTemplate.mutate({ code: t.code, data: { detail_image_min: v } })
                          }
                        }} />
                    </td>
                    <td className="mute">{t.currency}</td>
                    <td className="mute">{t.market}</td>
                    <td className="c">
                      <Switch size="small" checked={t.require_latin_spec}
                        onChange={(v) => patchTemplate.mutate(
                          { code: t.code, data: { require_latin_spec: v } },
                          { onSuccess: () => message.success(
                            v ? `${t.label} 的规格值要求英文（就绪度会检查残留中文）` : `${t.label} 不再要求英文规格`) },
                        )} />
                    </td>
                    <td className="c">
                      <Switch size="small" checked={t.enabled}
                        onChange={(v) => patchTemplate.mutate({
                          code: t.code, data: { enabled: v },
                        })} />
                    </td>
                  </tr>
                ))}
                {(templates ?? []).length === 0 && (
                  <tr><td colSpan={8}><div className="empty">平台定义还没初始化</div></td></tr>
                )}
              </tbody>
            </table>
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

    </div>
  )
}
