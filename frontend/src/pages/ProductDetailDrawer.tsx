import { useEffect, useMemo, useRef, useState } from 'react'
import {
  App, Button, Drawer, Descriptions, Empty, Image, Input, InputNumber, Modal,
  Popconfirm, Select, Slider, Space, Switch, Table, Tabs, Tag, Tooltip, Upload,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  CaretRightOutlined, CheckCircleOutlined, CloudDownloadOutlined, DeleteOutlined,
  DownloadOutlined, PlusOutlined, StopOutlined, SyncOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import {
  useBulkDeleteSkus, useBulkSkuStatus, useBulkStock, useCategories, useCreateSku,
  useDeleteSku, useDownloadSkuImages, useDownloadSourceImages, useImageMutations,
  usePatchProduct, usePatchSku, useProduct, useReplaceVideo, useSettings,
  useSuggestPrices,
} from '../api/hooks'
import type { Sku, SpecItem } from '../api/types'
import { SALE_STATUS_LABELS } from '../api/types'
import EditablePrice from '../components/EditablePrice'
import EditableText from '../components/EditableText'
import RuleOverrides from '../components/RuleOverrides'
import { StockTag } from '../components/StatusTag'
import { fmtMargin, marginColor, marginTone } from '../utils/format'
import { useCurrency } from '../utils/currency'

interface Props {
  productId: number | null
  onClose: () => void
}

/** SKU 实际生效的规格字段（优先编辑稿，缺省用采集稿） */
const specOf = (s: Sku): SpecItem[] => (s.work_spec?.length ? s.work_spec : (s.source_spec ?? []))

/** 规格图地址：本地落盘优先（1688 图有防盗链），远程补协议 */
const skuImgUrl = (s: Sku): string | null => {
  const raw = s.source_sku_image_url
  const remote = raw ? (raw.startsWith('//') ? `https:${raw}` : raw) : null
  return s.local_sku_image_path ? `/files/${s.local_sku_image_path}` : remote
}

/** 矩阵型 SKU 的第一维度分组（如 颜色×尺寸 中的一组颜色） */
interface SkuGroup {
  key: string
  name: string
  image: string | null
  skus: Sku[]
}

export default function ProductDetailDrawer({ productId, onClose }: Props) {
  const { message } = App.useApp()
  const { fmt, currency, rate, symbol } = useCurrency()
  const { data: p, isLoading } = useProduct(productId)
  const patchSku = usePatchSku()
  const createSku = useCreateSku()
  const deleteSku = useDeleteSku()
  const patchProduct = usePatchProduct()
  const { add: addImage, remove: removeImage, replace: replaceImage, uploadSkuImage: uploadSkuImg } = useImageMutations()
  const downloadSkuImages = useDownloadSkuImages()
  const downloadSourceImages = useDownloadSourceImages()
  const { data: settings } = useSettings()
  const { data: categories } = useCategories()
  const suggestPrices = useSuggestPrices()

  const [addSkuOpen, setAddSkuOpen] = useState(false)
  /** 新增 SKU 表单（电商后台风格：逐字段填写） */
  const [newSpecFields, setNewSpecFields] = useState<{ name: string; value: string }[]>([{ name: '颜色', value: '' }])
  const [newStock, setNewStock] = useState<number | null>(null)
  const [newSourcePrice, setNewSourcePrice] = useState<number | null>(null)
  const [newPrice, setNewPrice] = useState<number | null>(null)
  const [newSpecImage, setNewSpecImage] = useState<File | null>(null)
  const [selectedSkuIds, setSelectedSkuIds] = useState<number[]>([])
  const [costDetailOpen, setCostDetailOpen] = useState(false)
  const [bulkStockOpen, setBulkStockOpen] = useState(false)
  const [bulkStockValue, setBulkStockValue] = useState<number | null>(null)
  const bulkStock = useBulkStock()
  const bulkDeleteSkus = useBulkDeleteSkus()
  const bulkStatus = useBulkSkuStatus()
  const replaceVideo = useReplaceVideo()

  /** 一键上架/下架：scope 传 ids=勾选或整组的款式，不传=全部；label 用于成功提示 */
  const bulkSetStatus = (status: 'listed' | 'unlisted', skuIds?: number[], label?: string) => {
    bulkStatus.mutate(
      { productId: productId!, status, skuIds },
      {
        onSuccess: (r) => {
          const action = status === 'listed' ? '已上架' : '已下架'
          message.success(label ? `${action}「${label}」整组 ${r.updated} 款` : `${action} ${r.updated} 个款式`)
          if (skuIds) setSelectedSkuIds([])
        },
        onError: (e) => message.error(e.message),
      },
    )
  }

  // ===== 矩阵型 SKU（颜色×尺寸 这类组合规格）的分组显示 =====
  const [matrixFilter, setMatrixFilter] = useState<string | null>(null) // null=全部颜色
  const [groupedView, setGroupedView] = useState(true)

  const skuGroups = useMemo<SkuGroup[] | null>(() => {
    const skus = p?.skus ?? []
    // 仅当全部 SKU 恰好两个规格字段、第一维度有多个取值且存在多行组时才按矩阵分组；
    // 单维度商品（每个规格独立，如 34 个花色各一行）自动走原平铺表格
    if (skus.length < 3 || !skus.every((s) => specOf(s).length === 2)) return null
    const groups: SkuGroup[] = []
    const byKey = new Map<string, SkuGroup>()
    for (const s of skus) {
      const d1 = specOf(s)[0]
      let g = byKey.get(d1.value)
      if (!g) {
        g = { key: d1.value, name: d1.value, image: null, skus: [] }
        byKey.set(d1.value, g)
        groups.push(g)
      }
      g.image = g.image ?? skuImgUrl(s)
      g.skus.push(s)
    }
    if (groups.length < 2 || !groups.some((g) => g.skus.length >= 2)) return null
    return groups
  }, [p])

  const matrixMode = !!(skuGroups && groupedView)

  // 组首行 rowSpan=组大小、其余行 0，用于合并颜色单元格
  const rowSpanMap = useMemo(() => {
    const m = new Map<number, number>()
    skuGroups?.forEach((g) => g.skus.forEach((s, i) => m.set(s.id, i === 0 ? g.skus.length : 0)))
    return m
  }, [skuGroups])

  const skuGroupOf = useMemo(() => {
    const m = new Map<number, SkuGroup>()
    skuGroups?.forEach((g) => g.skus.forEach((s) => m.set(s.id, g)))
    return m
  }, [skuGroups])

  // 矩阵模式按「组连续」排列行；选中颜色时只显示该组
  const displaySkus = useMemo(() => {
    const skus = p?.skus ?? []
    if (!matrixMode || !skuGroups) return skus
    if (matrixFilter == null) return skuGroups.flatMap((g) => g.skus)
    return skuGroups.find((g) => g.key === matrixFilter)?.skus ?? skus
  }, [p, matrixMode, skuGroups, matrixFilter])

  /** 矩阵模式下整组编辑第一维度（颜色），应用到组内全部 SKU */
  const saveGroupSpec = (g: SkuGroup, patch: { name?: string; value?: string }) => {
    g.skus.forEach((s) => {
      const next = specOf(s).map((it, i) => (i === 0 ? { ...it, ...patch } : { ...it }))
      patchSku.mutate(
        { id: s.id, productId: productId!, data: { work_specification: next } },
        { onError: (e) => message.error(e.message) },
      )
    })
    message.success(`已更新「${g.name}」整组规格`)
  }

  /** 矩阵模式下编辑第二维度（尺寸/规格值），仅影响当前行 */
  const saveDim2Spec = (s: Sku, patch: { name?: string; value?: string }) => {
    const next = specOf(s).map((it, i) => (i === 1 ? { ...it, ...patch } : { ...it }))
    patchSku.mutate(
      { id: s.id, productId: productId!, data: { work_specification: next } },
      { onSuccess: () => message.success('规格已更新'), onError: (e) => message.error(e.message) },
    )
  }

  // 成本明细列（列级展开）：取首个 SKU 的成本项顺序
  const costItems = useMemo(() => (
    (p?.skus ?? []).find((s) => s.pricing.cost_items?.length)?.pricing.cost_items ?? []
  ), [p])

  const costDetailColumns: ColumnsType<Sku> = costItems.map((c, i) => ({
    title: c.name,
    key: `cost_${i}`,
    width: 72,
    align: 'right',
    className: 'calc',
    render: (_: unknown, s: Sku) => {
      const item = s.pricing.cost_items?.[i]
      return (
        <span className="num-cell price-hint">
          {item?.amount_cents != null ? fmt(item.amount_cents) : '-'}
          {item?.overridden ? <Tag color="purple" style={{ marginLeft: 3 }}>覆</Tag> : null}
        </span>
      )
    },
  }))

  // 建议价成本加成率滑块（null=使用全局默认加成率）
  const defaultMarginPct = settings ? settings.target_margin_bps / 100 : 30
  const [suggestMargin, setSuggestMargin] = useState<number | null>(null)
  const [suggestCache, setSuggestCache] = useState<Record<string, number | null>>({})
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => () => { if (debounceRef.current) clearTimeout(debounceRef.current) }, [])

  // 抽屉关闭时重置滑块与矩阵筛选
  useEffect(() => {
    if (productId === null) {
      setSuggestMargin(null)
      setSuggestCache({})
      setMatrixFilter(null)
      setGroupedView(true)
    }
  }, [productId])

  const fetchSuggest = (marginPct: number) => {
    const prices = [...new Set((p?.skus ?? [])
      .map((s) => s.source_unit_price_cents)
      .filter((x): x is number => x != null))]
    if (!prices.length) return
    suggestPrices.mutate(
      { source_price_cents: prices, margin_bps: Math.round(marginPct * 100),
        source_shipping_fee_cents: p?.source_shipping_fee_cents ?? null },
      {
        onSuccess: (res) => setSuggestCache((c) => ({ ...c, ...res.prices })),
        onError: (e) => message.error(e.message),
      },
    )
  }

  const onMarginChange = (v: number | null) => {
    setSuggestMargin(v)
    if (v == null) return
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => fetchSuggest(v), 400)
  }

  /** 行级建议价：滑块启用时用试算缓存，否则用后端默认建议价 */
  const rowSuggest = (s: Sku): number | null | undefined => {
    const sp = s.source_unit_price_cents
    if (suggestMargin != null) {
      if (sp == null) return null
      const v = suggestCache[String(sp)]
      return v === undefined ? undefined : v   // undefined=计算中
    }
    return s.pricing.recommended_min_list_price_cents
  }

  const adoptSuggested = (sku: Sku) => {
    const v = sku.pricing.recommended_min_list_price_cents
    if (v == null) {
      message.warning('该 SKU 暂无建议价（货源价缺失或无法达到目标加成率）')
      return
    }
    patchSku.mutate(
      { id: sku.id, productId: productId!, data: { list_price_cents: v } },
      { onSuccess: () => message.success('已采纳建议最低价'), onError: (e) => message.error(e.message) },
    )
  }

  /** 一键采纳：全部 SKU 应用各自建议价；无建议价的 SKU 沿用首个可用建议价 */
  const adoptAllSuggested = () => {
    const entries = (p?.skus ?? [])
      .map((s) => ({ s, v: rowSuggest(s) }))
      .filter((t) => t.v !== undefined) as { s: Sku; v: number | null }[]
    if (!entries.length) return
    const firstPrice = entries.find((t) => t.v != null)?.v
    if (firstPrice == null) {
      message.warning('暂无可采纳的建议价（货源价缺失或无法达到目标加成率）')
      return
    }
    entries.forEach(({ s, v }) => {
      const target = v ?? firstPrice
      patchSku.mutate(
        { id: s.id, productId: productId!, data: { list_price_cents: target } },
        { onError: (e) => message.error(e.message) },
      )
    })
    message.success(`已对 ${entries.length} 个 SKU 采纳建议价`)
  }

  const submitAddSku = () => {
    // 规格字段逐项拼接为 "名称：值 / 名称：值"
    const specText = newSpecFields
      .filter((f) => f.name.trim() && f.value.trim())
      .map((f) => `${f.name.trim()}：${f.value.trim()}`)
      .join(' / ')
    const toCents = (v: number | null) =>
      v != null ? Math.round(currency === 'CNY' ? v * 100 : (v / rate) * 100) : null
    createSku.mutate(
      {
        productId: productId!,
        data: {
          spec: specText,
          list_price_cents: toCents(newPrice),
          source_stock: newStock,
          source_unit_price_cents: toCents(newSourcePrice),
        },
      },
      {
        onSuccess: (created) => {
          // 有规格图则创建后立即上传替换
          const newSku = created.skus?.[created.skus.length - 1]
          if (newSpecImage && newSku) {
            uploadSkuImg.mutate(
              { skuId: newSku.id, file: newSpecImage },
              { onSuccess: () => message.success('已新增 SKU（含规格图）') },
            )
          } else {
            message.success('已新增 SKU')
          }
          setAddSkuOpen(false)
          setNewSpecFields([{ name: '颜色', value: '' }])
          setNewStock(null)
          setNewSourcePrice(null)
          setNewPrice(null)
          setNewSpecImage(null)
        },
        onError: (e) => message.error(e.message),
      },
    )
  }

  const skuColumns: ColumnsType<Sku> = [
    {
      title: 'SKU',
      key: 'code',
      width: 96,
      render: (_: unknown, s: Sku) => (
        <div style={{ fontWeight: 600, fontFamily: 'var(--mono)', fontSize: 12 }}>{s.internal_sku_code}</div>
      ),
    },
    {
      title: '上架',
      key: 'sku_status',
      width: 60,
      render: (_: unknown, s: Sku) => (
        <Tooltip title={s.manual_sale_status === 'listed' ? '已上架：点击下架该款式' : '未上架：点击上架该款式'}>
          <Switch
            size="small"
            checked={s.manual_sale_status === 'listed'}
            onChange={(checked) => patchSku.mutate(
              { id: s.id, productId: productId!, data: { manual_sale_status: checked ? 'listed' : 'unlisted' } },
              {
                onSuccess: () => message.success(checked ? `已上架 ${s.internal_sku_code}` : `已下架 ${s.internal_sku_code}`),
                onError: (e) => message.error(e.message),
              },
            )}
          />
        </Tooltip>
      ),
    },
    {
      title: '规格图',
      key: 'sku_img',
      width: 64,
      render: (_: unknown, s: Sku) => {
        const url = skuImgUrl(s)
        return (
          <div className="img-card" style={{ width: 44, position: 'relative' }}>
            {url ? (
              <Image
                src={url}
                width={44}
                height={44}
                style={{ objectFit: 'cover', borderRadius: 4 }}
                fallback="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4="
              />
            ) : (
              <div style={{ width: 44, height: 44, background: 'var(--fill-1)', borderRadius: 9, lineHeight: '44px', textAlign: 'center', fontSize: 11, color: 'var(--label-4)' }}>无</div>
            )}
            {/* 本地替换规格图（上传即覆盖） */}
            <Upload
              showUploadList={false}
              accept="image/*"
              customRequest={({ file }) => uploadSkuImg.mutate(
                { skuId: s.id, file: file as File },
                { onSuccess: () => message.success('规格图已替换'), onError: (e) => message.error(e.message) },
              )}
            >
              <Button className="img-card-del" size="small" type="text" title="上传本地图片替换">
                <SyncOutlined style={{ fontSize: 12 }} />
              </Button>
            </Upload>
          </div>
        )
      },
    },
    {
      title: '规格（可编辑）',
      key: 'spec',
      width: 150,
      render: (_: unknown, s: Sku) => {
        // 每个规格参数独立一行（颜色/尺码…），名称与值分别可编辑，互不影响
        const specArr = specOf(s)
        if (!specArr.length) {
          return <span style={{ color: 'var(--label-4)' }}>-</span>
        }
        const saveSpec = (idx: number, patch: { name?: string; value?: string }) => {
          const next = specArr.map((it, i) => (i === idx ? { ...it, ...patch } : { ...it }))
          patchSku.mutate(
            { id: s.id, productId: productId!, data: { work_specification: next } },
            { onSuccess: () => message.success('规格已更新'), onError: (e) => message.error(e.message) },
          )
        }
        return (
          <div>
            {specArr.map((it, i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'center', lineHeight: '24px' }}>
                <EditableText
                  value={it.name}
                  onSave={(v) => saveSpec(i, { name: v })}
                  style={{ width: 'auto', flex: '0 0 auto', color: 'var(--label-3)' }}
                />
                <span style={{ color: 'var(--label-4)' }}>：</span>
                <EditableText
                  value={it.value}
                  onSave={(v) => saveSpec(i, { value: v })}
                  style={{ width: 'auto', flex: '1 1 auto', minWidth: 40, fontWeight: 500 }}
                  ellipsis
                />
              </div>
            ))}
          </div>
        )
      },
    },
    {
      title: '库存（可编辑）',
      key: 'stock',
      width: 120,
      render: (_: unknown, s: Sku) => (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <InputNumber
            size="small"
            min={0}
            precision={0}
            value={s.source_stock ?? undefined}
            placeholder="未知"
            style={{ width: 72 }}
            onBlur={(e) => {
              const raw = (e.target as HTMLInputElement).value.trim()
              const n = raw === '' ? null : parseInt(raw, 10)
              if (Number.isNaN(n as number) || n === s.source_stock) return
              patchSku.mutate(
                { id: s.id, productId: productId!, data: { source_stock: n } },
                { onSuccess: () => message.success('库存已更新'), onError: (e) => message.error(e.message) },
              )
            }}
          />
          {/* 有货不重复显示数字（输入框里已经有了），只有低库存 / 缺货才补状态胶囊 */}
          {s.stock_status !== 'in_stock' && <StockTag status={s.stock_status} stock={s.source_stock} />}
        </div>
      ),
    },
    {
      title: '货源价',
      dataIndex: 'source_unit_price_cents',
      width: 80,
      align: 'right',
      className: 'group-start',
      render: (v: number | null) => (v != null ? <span className="num-cell price-source">{fmt(v)}</span> : '-'),
    },
    {
      title: '运费',
      key: 'shipping',
      width: 95,
      align: 'right',
      render: () => {
        const src = p?.source_shipping_fee_cents
        const addon = p?.shipping_addon_cents ?? 0
        const srcStr = src != null ? (src / 100).toFixed(2) : '?'
        return (
          <Tooltip title={`源运费 ${srcStr} + 运费叠加 ${(addon / 100).toFixed(2)}（点源运费可编辑，叠加在设置-定价规则改）`}>
            <span className="num-cell price-ship">
              <EditablePrice
                cents={src}
                placeholder="0.00"
                onSave={(cents) => patchProduct.mutate(
                  { id: productId!, data: { source_shipping_fee_cents: cents ?? 0 } },
                  { onError: (e) => message.error(e.message) },
                )}
              />
              <span style={{ color: 'var(--label-4)' }}> +{(addon / 100).toFixed(2)}</span>
            </span>
          </Tooltip>
        )
      },
    },
    {
      title: '定价',
      key: 'list',
      width: 95,
      align: 'right',
      className: 'acc',
      render: (_: unknown, s: Sku) => (
        <EditablePrice
          cents={s.list_price_cents}
          onSave={(cents) => patchSku.mutate(
            { id: s.id, productId: productId!, data: { list_price_cents: cents } },
            { onError: (e) => message.error(e.message) },
          )}
        />
      ),
    },
    { title: '到手价', dataIndex: ['pricing', 'sale_price_cents'], width: 80, align: 'right', render: (v: number | null) => (v != null ? <span className="num-cell price-final">{fmt(v)}</span> : '-') },
    { title: '优惠', dataIndex: ['pricing', 'discount_total_cents'], width: 80, align: 'right', render: (v: number) => (v ? <span className="num-cell price-hint">{`-${fmt(v)}`}</span> : <span className="blank-dash" />) },
    {
      title: (
        <span
          className="cost-expand"
          onClick={() => setCostDetailOpen((v) => !v)}
          title={costDetailOpen ? '点击折叠成本明细列' : '点击向右展开成本明细列'}
        >
          <CaretRightOutlined
            rotate={costDetailOpen ? 90 : 0}
            style={{ fontSize: 11, color: costDetailOpen ? 'var(--red-ink)' : 'var(--label-4)', marginRight: 3 }}
          />
          <span>总成本</span>
        </span>
      ),
      key: 'total_cost',
      width: 90,
      align: 'right',
      className: 'calc group-start',
      render: (_: unknown, s: Sku) => {
        const v = s.pricing.total_cost_cents
        return <span className="num-cell price-cost">{v != null ? fmt(v) : '-'}</span>
      },
    },
    ...(costDetailOpen ? costDetailColumns : []),
    { title: '利润', dataIndex: ['pricing', 'profit_cents'], width: 80, align: 'right', className: 'calc', render: (v: number | null, s: Sku) => (v != null ? <span className="num-cell price-profit" style={{ color: marginColor(s.pricing.margin) }}>{fmt(v)}</span> : '-') },
    { title: '利润率', dataIndex: ['pricing', 'margin'], width: 70, align: 'right', className: 'calc', render: (v: number | null) => (v == null ? <span className="price-none">-</span> : <span className={`mg-pill ${marginTone(v)}`}>{fmtMargin(v)}</span>) },
    {
      title: () => (
        <Space size={2}>
          建议价
          <Button size="small" type="link" style={{ padding: 0, fontSize: 12 }} onClick={adoptAllSuggested}>
            全部采纳
          </Button>
        </Space>
      ),
      key: 'suggested',
      width: 118,
      align: 'right',
      render: (_: unknown, s: Sku) => {
        const v = rowSuggest(s)
        if (v === undefined) {
          return <span className="num-cell" style={{ color: 'var(--label-4)' }}>计算中…</span>
        }
        if (suggestMargin != null) {
          return (
            <Space size={2}>
              <span className="num-cell price-suggest">{v != null ? fmt(v) : '-'}</span>
              {v != null && (
                <Button
                  size="small" type="link" style={{ padding: 0 }}
                  onClick={() => patchSku.mutate(
                    { id: s.id, productId: productId!, data: { list_price_cents: v } },
                    {
                      onSuccess: () => message.success(`已设为定价 ${fmt(v!)}`),
                      onError: (e) => message.error(e.message),
                    },
                  )}
                >
                  设价
                </Button>
              )}
            </Space>
          )
        }
        return (
          <Space size={4}>
            <span className="num-cell price-suggest">{v != null ? fmt(v) : '-'}</span>
            {v != null && (
              <Button size="small" type="link" style={{ padding: 0 }} onClick={() => adoptSuggested(s)}>
                采纳
              </Button>
            )}
          </Space>
        )
      },
    },
    {
      title: '操作',
      key: 'actions',
      width: 60,
      fixed: 'right',
      render: (_: unknown, s: Sku) => (
        <Popconfirm
          title={`删除 SKU ${s.internal_sku_code}？`}
          onConfirm={() => deleteSku.mutate(
            { skuId: s.id, productId: productId! },
            { onSuccess: () => message.success('已删除'), onError: (e) => message.error(e.message) },
          )}
        >
          <Button size="small" type="text" danger icon={<DeleteOutlined />} />
        </Popconfirm>
      ),
    },
  ]

  // 矩阵模式列：把「规格图 / 规格」两列替换为「颜色（整组合并）+ 第二维度」两列，其余列复用
  let tableColumns: ColumnsType<Sku> = skuColumns
  if (matrixMode && p && p.skus.length) {
    const d1Name = specOf(p.skus[0])[0]?.name || '颜色'
    const d2Name = specOf(p.skus[0])[1]?.name || '规格'
    const colorCol: ColumnsType<Sku>[number] = {
      title: d1Name,
      key: 'matrix_dim1',
      width: 170,
      onCell: (s) => ({ rowSpan: rowSpanMap.get(s.id) ?? 1 }),
      render: (_: unknown, s: Sku) => {
        if ((rowSpanMap.get(s.id) ?? 1) === 0) return null
        const g = skuGroupOf.get(s.id)
        if (!g) return null
        return (
          <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
            {/* 组规格图整组共用；替换上传应用到组内首个 SKU */}
            <div className="img-card" style={{ width: 44, flex: '0 0 auto', position: 'relative' }}>
              {g.image ? (
                <Image
                  src={g.image}
                  width={44}
                  height={44}
                  style={{ objectFit: 'cover', borderRadius: 4 }}
                  fallback="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4="
                />
              ) : (
                <div style={{ width: 44, height: 44, background: 'var(--fill-1)', borderRadius: 9, lineHeight: '44px', textAlign: 'center', fontSize: 11, color: 'var(--label-4)' }}>无</div>
              )}
              <Upload
                showUploadList={false}
                accept="image/*"
                customRequest={({ file }) => uploadSkuImg.mutate(
                  { skuId: g.skus[0].id, file: file as File },
                  { onSuccess: () => message.success('规格图已替换（整组共用同一图）'), onError: (e) => message.error(e.message) },
                )}
              >
                <Button className="img-card-del" size="small" type="text" title="上传本地图片替换该组规格图">
                  <SyncOutlined style={{ fontSize: 12 }} />
                </Button>
              </Upload>
            </div>
            <div style={{ minWidth: 0, flex: '1 1 auto' }}>
              <EditableText
                value={g.name}
                onSave={(v) => saveGroupSpec(g, { value: v })}
                style={{ fontWeight: 600 }}
                ellipsis
              />
              <div style={{ fontSize: 11, color: 'var(--label-3)', marginTop: 2 }}>
                {g.skus.length} 个{d2Name}
                {g.skus.some((s) => s.manual_sale_status === 'listed') && (
                  <span style={{ color: 'var(--green-ink)', marginLeft: 4 }}>
                    已上架 {g.skus.filter((s) => s.manual_sale_status === 'listed').length}
                  </span>
                )}
              </div>
            </div>
          </div>
        )
      },
    }
    const dim2Col: ColumnsType<Sku>[number] = {
      title: d2Name,
      key: 'matrix_dim2',
      width: 150,
      render: (_: unknown, s: Sku) => {
        const it = specOf(s)[1]
        if (!it) return <span style={{ color: 'var(--label-4)' }}>-</span>
        return (
          <EditableText value={it.value} onSave={(v) => saveDim2Spec(s, { value: v })} ellipsis />
        )
      },
    }
    const cols = skuColumns.filter(
      (c) => (c as { key?: string }).key !== 'sku_img' && (c as { key?: string }).key !== 'spec',
    )
    // 颜色/尺寸两列插在「上架」开关之后，保持 编码→开关→维度 的阅读顺序
    const codeIdx = cols.findIndex((c) => (c as { key?: string }).key === 'code')
    const statusIdx = cols.findIndex((c) => (c as { key?: string }).key === 'sku_status')
    cols.splice((statusIdx >= 0 ? statusIdx : codeIdx) + 1, 0, colorCol, dim2Col)
    tableColumns = cols
  }

  /** 矩阵分组芯片条上的单个芯片（1688 式：规格图 + 名称 + 已上架/总数） */
  const groupChip = (g: SkuGroup | null) => {
    const selected = g ? matrixFilter === g.key : matrixFilter == null
    const label = g ? g.name : '全部'
    const count = g ? g.skus.length : (skuGroups?.reduce((n, x) => n + x.skus.length, 0) ?? 0)
    const listed = g
      ? g.skus.filter((s) => s.manual_sale_status === 'listed').length
      : (skuGroups?.reduce((n, x) => n + x.skus.filter((s) => s.manual_sale_status === 'listed').length, 0) ?? 0)
    return (
      <div
        key={g?.key ?? '__all'}
        onClick={() => {
          if (!groupedView) return
          setMatrixFilter(g ? (matrixFilter === g.key ? null : g.key) : null)
        }}
        style={{
          display: 'flex', alignItems: 'center', gap: 6,
          padding: '2px 9px 2px 2px', borderRadius: 999, maxWidth: 160,
          cursor: groupedView ? 'pointer' : 'default',
          border: '1px solid transparent',
          background: selected ? 'var(--accent-soft)' : 'var(--fill-1)',
          boxShadow: selected ? '0 0 0 .5px var(--accent)' : 'none',
          opacity: groupedView ? 1 : 0.55,
          transition: 'background var(--t-fast)',
        }}
        title={`${label}（${count} 个规格，已上架 ${listed}）`}
      >
        {g?.image ? (
          <img
            src={g.image}
            width={26}
            height={26}
            style={{ objectFit: 'cover', borderRadius: 8, flex: '0 0 auto' }}
            onError={(e) => { (e.target as HTMLImageElement).style.visibility = 'hidden' }}
          />
        ) : (
          <div style={{ width: 26, height: 26, background: 'var(--fill-2)', borderRadius: 8, flex: '0 0 auto' }} />
        )}
        <span style={{ fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{label}</span>
        <span
          style={{
            fontSize: 11, flex: '0 0 auto',
            color: listed > 0 ? 'var(--green-ink)' : 'var(--label-3)', fontWeight: listed > 0 ? 600 : 400,
          }}
        >
          {listed > 0 ? `${listed}/${count}` : count}
        </span>
      </div>
    )
  }

  // 当前筛选的颜色组（矩阵模式点选芯片后非空），用于「整组上架/下架」
  const selectedGroup = matrixMode && matrixFilter && skuGroups
    ? (skuGroups.find((g) => g.key === matrixFilter) ?? null)
    : null

  const mainImages = (p?.images ?? []).filter((i) => i.image_type === 'main' && i.url)
  const detailImages = (p?.images ?? []).filter((i) => i.image_type === 'detail' && i.url)

  return (
    <Drawer
      title={p ? `${p.product_code} · ${p.work_title || p.source_title || ''}` : '商品详情'}
      width="94%"
      open={productId !== null}
      onClose={onClose}
      loading={isLoading}
      destroyOnClose
    >
      {p && (
        <Tabs
          items={[
            {
              key: 'info',
              label: '基本信息',
              children: (
                <div className="panel">
                <Descriptions size="small" column={2} bordered>
                  <Descriptions.Item label="标题文案" span={2}>
                    <EditableText
                      value={p.work_title}
                      placeholder="点击编辑标题文案"
                      onSave={(v) => patchProduct.mutate(
                        { id: p.id, data: { work_title: v } },
                        { onSuccess: () => message.success('标题已更新'), onError: (e) => message.error(e.message) },
                      )}
                    />
                  </Descriptions.Item>
                  <Descriptions.Item label="原始标题" span={2}>
                    <span style={{ color: 'var(--label-3)' }}>{p.source_title || '-'}</span>
                  </Descriptions.Item>
                  <Descriptions.Item label="描述文案" span={2}>
                    <EditableText
                      value={p.work_description}
                      placeholder="点击编辑描述文案"
                      onSave={(v) => patchProduct.mutate(
                        { id: p.id, data: { work_description: v } },
                        { onSuccess: () => message.success('描述已更新'), onError: (e) => message.error(e.message) },
                      )}
                    />
                  </Descriptions.Item>
                  <Descriptions.Item label="分类">
                    <Select
                      size="small"
                      allowClear
                      placeholder="未分类"
                      style={{ width: '100%' }}
                      value={p.category?.id}
                      options={(categories ?? []).map((c) => ({ value: c.id, label: c.name }))}
                      onChange={(v) => patchProduct.mutate(
                        { id: p.id, data: { category_id: v ?? 0 } },
                        { onSuccess: () => message.success('分类已更新'), onError: (e) => message.error(e.message) },
                      )}
                    />
                  </Descriptions.Item>
                  <Descriptions.Item label="供应商">{p.supplier?.shop_name || p.supplier?.company_name || '-'}</Descriptions.Item>
                  <Descriptions.Item label="状态">
                    <Select
                      size="small"
                      style={{ width: '100%' }}
                      value={p.manual_sale_status}
                      options={Object.entries(SALE_STATUS_LABELS)
                        .filter(([k]) => k !== 'out_of_stock')
                        .map(([value, label]) => ({ value, label }))}
                      onChange={(v) => patchProduct.mutate(
                        { id: p.id, data: { manual_sale_status: v } },
                        { onSuccess: () => message.success('状态已更新'), onError: (e) => message.error(e.message) },
                      )}
                    />
                  </Descriptions.Item>
                  <Descriptions.Item label="销量">{p.sales_text || '无'}</Descriptions.Item>
                  <Descriptions.Item label="SKU 数">
                    {p.skus.length}
                    {p.sku_status_summary && (
                      <span style={{ color: p.sku_status_summary.listed > 0 ? 'var(--green-ink)' : 'var(--label-4)' }}>
                        （已上架 {p.sku_status_summary.listed}）
                      </span>
                    )}
                  </Descriptions.Item>
                  <Descriptions.Item label="货源价区间">{p.price_range.source.min != null ? `${fmt(p.price_range.source.min)} ~ ${fmt(p.price_range.source.max)}` : '-'}</Descriptions.Item>
                  <Descriptions.Item label="运费">
                    <EditablePrice
                      cents={p.source_shipping_fee_cents}
                      placeholder="未设置"
                      onSave={(cents) => patchProduct.mutate(
                        { id: p.id, data: { source_shipping_fee_cents: cents ?? 0 } },
                        { onSuccess: () => message.success('运费已更新'), onError: (e) => message.error(e.message) },
                      )}
                    />
                  </Descriptions.Item>
                  <Descriptions.Item label="起订量">{p.source_min_order_quantity ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="重量">{p.source_weight || '-'}</Descriptions.Item>
                  <Descriptions.Item label="1688 链接" span={2}>
                    {p.source_url ? <a href={p.source_url} target="_blank" rel="noreferrer">{p.source_url}</a> : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="备注" span={2}>
                    <EditableText
                      value={p.notes}
                      placeholder="点击编辑备注"
                      onSave={(v) => patchProduct.mutate(
                        { id: p.id, data: { notes: v } },
                        { onSuccess: () => message.success('备注已更新'), onError: (e) => message.error(e.message) },
                      )}
                    />
                  </Descriptions.Item>
                  {p.source_attributes && (
                    <Descriptions.Item label="原始属性" span={2}>
                      <div style={{ maxHeight: 140, overflow: 'auto' }}>
                        {Object.entries(p.source_attributes).map(([k, v]) => (
                          <div key={k}><b>{k}</b>：{v}</div>
                        ))}
                      </div>
                    </Descriptions.Item>
                  )}
                </Descriptions>
                </div>
              ),
            },
            {
              key: 'skus',
              label: `SKU 与定价（${p.skus.length}）`,
              children: (
                <>
                  <Space style={{ marginBottom: 8 }} wrap>
                    <Button
                      size="small"
                      type="primary"
                      ghost
                      icon={<PlusOutlined />}
                      onClick={() => setAddSkuOpen(true)}
                    >
                      新增 SKU
                    </Button>
                    <Button
                      size="small"
                      icon={<ThunderboltOutlined />}
                      onClick={() => { setBulkStockValue(p.skus[0]?.source_stock ?? null); setBulkStockOpen(true) }}
                    >
                      同步库存到所有规格
                    </Button>
                    {/* 一键上架/下架：全部走确认框，勾选的部分直接执行 */}
                    <Popconfirm
                      title={`把全部 ${p.skus.length} 个款式设为已上架？`}
                      onConfirm={() => bulkSetStatus('listed')}
                      disabled={!p.skus.length}
                    >
                      <Button size="small" type="primary" ghost icon={<CheckCircleOutlined />} disabled={!p.skus.length}>
                        全部上架
                      </Button>
                    </Popconfirm>
                    <Popconfirm
                      title={`把全部 ${p.skus.length} 个款式下架？`}
                      onConfirm={() => bulkSetStatus('unlisted')}
                      disabled={!p.skus.length}
                    >
                      <Button size="small" icon={<StopOutlined />} disabled={!p.skus.length}>
                        全部下架
                      </Button>
                    </Popconfirm>
                    {selectedSkuIds.length > 0 && (
                      <>
                        <Button
                          size="small"
                          type="primary"
                          ghost
                          icon={<CheckCircleOutlined />}
                          onClick={() => bulkSetStatus('listed', selectedSkuIds)}
                        >
                          上架选中（{selectedSkuIds.length}）
                        </Button>
                        <Button
                          size="small"
                          icon={<StopOutlined />}
                          onClick={() => bulkSetStatus('unlisted', selectedSkuIds)}
                        >
                          下架选中（{selectedSkuIds.length}）
                        </Button>
                      </>
                    )}
                    {selectedSkuIds.length > 0 && (
                      <Popconfirm
                        title={`删除选中的 ${selectedSkuIds.length} 个 SKU？`}
                        description="删除后不可恢复（货源价/库存等数据将一并清除）"
                        onConfirm={() => bulkDeleteSkus.mutate(
                          { productId: p.id, skuIds: selectedSkuIds },
                          {
                            onSuccess: (r) => {
                              message.success(`已删除 ${r.deleted} 个 SKU`)
                              setSelectedSkuIds([])
                            },
                            onError: (e) => message.error(e.message),
                          },
                        )}
                      >
                        <Button size="small" danger icon={<DeleteOutlined />}>
                          删除选中（{selectedSkuIds.length}）
                        </Button>
                      </Popconfirm>
                    )}
                    <Button
                      size="small"
                      icon={<CloudDownloadOutlined />}
                      loading={downloadSkuImages.isPending}
                      onClick={() => downloadSkuImages.mutate(p.id, {
                        onSuccess: (r) => message.success(r.downloaded ? `已下载 ${r.downloaded} 张规格图` : '没有需要下载的规格图'),
                        onError: (e) => message.error(e.message),
                      })}
                    >
                      补下载规格图
                    </Button>
                  </Space>
                  <div style={{
                    display: 'flex', alignItems: 'center', gap: 12,
                    padding: '8px 12px', marginBottom: 8,
                    background: 'var(--bg-card-sunk)', borderRadius: 10,
                    boxShadow: '0 0 0 .5px var(--sep-soft)',
                  }}>
                    <Tooltip title="成本加成率 = 利润 ÷ 总成本。100% 表示利润等于成本（售价约为成本的 2 倍）；300% 表示利润是成本的 3 倍。拖动滑块或在右侧输入 0~10000% 的精确值，整列建议价实时重算。">
                      <span style={{ fontSize: 12, color: 'var(--label-2)', whiteSpace: 'nowrap' }}>
                        成本加成率
                      </span>
                    </Tooltip>
                    <Slider
                      style={{ flex: 1, margin: '0 4px', minWidth: 180 }}
                      min={0}
                      max={10000}
                      step={5}
                      value={suggestMargin ?? defaultMarginPct}
                      onChange={onMarginChange}
                      tooltip={{ formatter: (v) => `${v}%` }}
                    />
                    <InputNumber
                      size="small"
                      min={0}
                      max={10000}
                      step={10}
                      value={suggestMargin ?? defaultMarginPct}
                      formatter={(v) => (v == null ? '' : `${v}%`)}
                      parser={(s) => Number((s ?? '').replace(/%/g, '')) as number}
                      onChange={(v) => onMarginChange(v ?? 0)}
                      style={{ width: 96 }}
                    />
                    <Button
                      size="small" type="text"
                      style={{ padding: '0 6px', fontSize: 12, color: 'var(--label-3)', whiteSpace: 'nowrap' }}
                      onClick={() => setSuggestMargin(null)}
                    >
                      恢复默认{defaultMarginPct}%
                    </Button>
                  </div>
                  {/* 矩阵型规格（颜色×尺寸）分组条：1688 式颜色芯片，点击只看该颜色的规格行 */}
                  {skuGroups && p && p.skus.length > 0 && (
                    <div
                      style={{
                        display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center',
                        padding: '8px 10px', marginBottom: 8,
                        background: 'var(--bg-card-sunk)', borderRadius: 10,
                        boxShadow: '0 0 0 .5px var(--sep-soft)',
                      }}
                    >
                      <span style={{ fontSize: 12, color: 'var(--label-2)', whiteSpace: 'nowrap' }}>
                        {specOf(p.skus[0])[0]?.name || '颜色'}
                      </span>
                      {groupChip(null)}
                      {skuGroups.map((g) => groupChip(g))}
                      <span style={{ flex: 1 }} />
                      <Switch size="small" checked={groupedView} onChange={setGroupedView} />
                      <Tooltip title="开启：按颜色分组显示（表格中颜色整组合并，推荐）；关闭：恢复一单一行的平铺表格">
                        <span style={{ fontSize: 12, color: 'var(--label-3)', whiteSpace: 'nowrap', cursor: 'default' }}>分组显示</span>
                      </Tooltip>
                    </div>
                  )}
                  {/* 选中颜色后的整组批量操作条：一下完成该颜色全部尺寸的上架/下架 */}
                  {selectedGroup && (
                    <div
                      style={{
                        display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
                        padding: '8px 12px', marginBottom: 8,
                        background: 'var(--green-soft)', borderRadius: 10,
                      }}
                    >
                      <span style={{ fontSize: 12, color: 'var(--label)' }}>
                        已选颜色「<b>{selectedGroup.name}</b>」
                        （{selectedGroup.skus.length} 款，已上架{' '}
                        {selectedGroup.skus.filter((s) => s.manual_sale_status === 'listed').length}）
                      </span>
                      <Button
                        size="small"
                        type="primary"
                        ghost
                        icon={<CheckCircleOutlined />}
                        onClick={() => bulkSetStatus('listed', selectedGroup.skus.map((s) => s.id), selectedGroup.name)}
                      >
                        整组上架
                      </Button>
                      <Button
                        size="small"
                        icon={<StopOutlined />}
                        onClick={() => bulkSetStatus('unlisted', selectedGroup.skus.map((s) => s.id), selectedGroup.name)}
                      >
                        整组下架
                      </Button>
                      <Button size="small" type="text" style={{ color: 'var(--label-3)' }} onClick={() => setMatrixFilter(null)}>
                        取消筛选
                      </Button>
                    </div>
                  )}
                  <Table
                    className="dense-table"
                    size="small"
                    rowKey="id"
                    dataSource={displaySkus}
                    columns={tableColumns}
                    pagination={false}
                    scroll={{
                      x: 1470 + 60 + (costDetailOpen ? costItems.length * 72 : 0) + (matrixMode ? 106 : 0),
                      // 表体自己滚动 → 抽屉里的 SKU 表头也常驻
                      y: 'calc(100vh - 330px)',
                    }}
                    rowSelection={{
                      selectedRowKeys: selectedSkuIds,
                      onChange: (keys) => setSelectedSkuIds(keys as number[]),
                      columnWidth: 36,
                    }}
                  />
                </>
              ),
            },
            {
              key: 'images',
              label: `图片（主 ${mainImages.length} / 详情 ${detailImages.length}${p.local_video_url || p.source_video_url ? ' / 含视频' : ''}）`,
              children: (
                <div className="panel">
                  {(p.local_video_url || p.source_video_url) && (
                    <div style={{ marginBottom: 12 }}>
                      <div style={{ fontWeight: 600, marginBottom: 4 }}>
                        商品视频
                        <Upload
                          showUploadList={false}
                          accept="video/*"
                          style={{ display: 'inline-block', marginLeft: 8 }}
                          customRequest={({ file }) => replaceVideo.mutate(
                            { productId: p.id, file: file as File },
                            { onSuccess: () => message.success('视频已替换为本地文件'), onError: (e) => message.error(e.message) },
                          )}
                        >
                          <Button size="small" type="link" icon={<SyncOutlined />}>
                            本地替换视频
                          </Button>
                        </Upload>
                      </div>
                      <video
                        src={p.local_video_url ?? (p.source_video_url ?? undefined)}
                        controls
                        style={{ maxWidth: 360, width: '100%', borderRadius: 6, background: '#000' }}
                      />
                      {p.source_video_url && (
                        <div>
                          <a href={p.source_video_url} target="_blank" rel="noreferrer">原始视频链接</a>
                        </div>
                      )}
                    </div>
                  )}
                  <Space wrap style={{ marginBottom: 12 }}>
                    <Upload
                      showUploadList={false}
                      accept="image/*"
                      customRequest={({ file }) => addImage.mutate(
                        { productId: p.id, file: file as File, imageType: 'main' },
                        { onSuccess: () => message.success('主图已添加'), onError: (e) => message.error(e.message) },
                      )}
                    >
                      <Button size="small" icon={<PlusOutlined />}>添加主图</Button>
                    </Upload>
                    <Upload
                      showUploadList={false}
                      accept="image/*"
                      customRequest={({ file }) => addImage.mutate(
                        { productId: p.id, file: file as File, imageType: 'detail' },
                        { onSuccess: () => message.success('详情图已添加'), onError: (e) => message.error(e.message) },
                      )}
                    >
                      <Button size="small" icon={<PlusOutlined />}>添加详情图</Button>
                    </Upload>
                    <Button
                      size="small"
                      icon={<CloudDownloadOutlined />}
                      loading={downloadSourceImages.isPending}
                      onClick={() => downloadSourceImages.mutate(p.id, {
                        onSuccess: (r) => message.success(r.downloaded ? `已补下载 ${r.downloaded} 张图片` : '没有需要补下载的图片'),
                        onError: (e) => message.error(e.message),
                      })}
                    >
                      补下载缺失图片
                    </Button>
                    <Button
                      size="small"
                      type="primary"
                      ghost
                      icon={<DownloadOutlined />}
                      onClick={() => { window.open(`/api/products/${p.id}/images/export`, '_blank') }}
                    >
                      全部导出到本地
                    </Button>
                  </Space>
                  <h4>主图</h4>
                  {mainImages.length ? (
                    <Image.PreviewGroup>
                      <Space wrap size={8}>
                        {mainImages.map((img) => (
                          <div key={img.id} className="img-card">
                            <Image src={img.url!} width={86} height={86} style={{ objectFit: 'cover' }} />
                            <Upload
                              showUploadList={false}
                              accept="image/*"
                              customRequest={({ file }) => replaceImage.mutate(
                                { imageId: img.id, file: file as File },
                                { onSuccess: () => message.success('主图已替换'), onError: (e) => message.error(e.message) },
                              )}
                            >
                              <Button className="img-card-replace" size="small" type="text" title="本地图片替换">
                                <SyncOutlined style={{ fontSize: 12 }} />
                              </Button>
                            </Upload>
                            <Button
                              className="img-card-del"
                              size="small" type="text" danger
                              icon={<DeleteOutlined />}
                              onClick={() => removeImage.mutate(img.id, {
                                onSuccess: () => message.success('已删除'),
                                onError: (e) => message.error(e.message),
                              })}
                            />
                          </div>
                        ))}
                      </Space>
                    </Image.PreviewGroup>
                  ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无主图" />}
                  <h4 style={{ marginTop: 16 }}>详情图</h4>
                  {detailImages.length ? (
                    <Image.PreviewGroup>
                      <Space wrap size={8}>
                        {detailImages.map((img) => (
                          <div key={img.id} className="img-card">
                            <Image src={img.url!} width={86} height={86} style={{ objectFit: 'cover' }} />
                            <Upload
                              showUploadList={false}
                              accept="image/*"
                              customRequest={({ file }) => replaceImage.mutate(
                                { imageId: img.id, file: file as File },
                                { onSuccess: () => message.success('详情图已替换'), onError: (e) => message.error(e.message) },
                              )}
                            >
                              <Button className="img-card-replace" size="small" type="text" title="本地图片替换">
                                <SyncOutlined style={{ fontSize: 12 }} />
                              </Button>
                            </Upload>
                            <Button
                              className="img-card-del"
                              size="small" type="text" danger
                              icon={<DeleteOutlined />}
                              onClick={() => removeImage.mutate(img.id, {
                                onSuccess: () => message.success('已删除'),
                                onError: (e) => message.error(e.message),
                              })}
                            />
                          </div>
                        ))}
                      </Space>
                    </Image.PreviewGroup>
                  ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无详情图" />}
                </div>
              ),
            },
            {
              key: 'rules',
              label: '参数覆盖',
              children: p.effective_rules ? (
                <RuleOverrides productId={p.id} rules={p.effective_rules} />
              ) : (
                <Empty description="无规则数据" />
              ),
            },
          ]}
        />
      )}

      {/* 新增 SKU 弹窗（电商后台风格：逐字段填写） */}
      <Modal
        title="新增 SKU"
        open={addSkuOpen}
        onCancel={() => setAddSkuOpen(false)}
        onOk={submitAddSku}
        okText="添加 SKU"
        cancelText="取消"
        confirmLoading={createSku.isPending}
        width={560}
      >
        <div style={{ marginTop: 12 }}>
          {/* 规格维度：名称+值 逐行填写（与表格"规格（可编辑）"列一致） */}
          <div style={{ marginBottom: 6, fontWeight: 600 }}>
            规格 <span style={{ color: 'var(--label-3)', fontWeight: 400 }}>（名称：值，可加多行，如 颜色：红 / 尺码：M）</span>
          </div>
          {newSpecFields.map((f, i) => (
            <Space key={i} style={{ display: 'flex', marginBottom: 6 }} align="center">
              <Input
                style={{ width: 130 }}
                value={f.name}
                placeholder="名称（如 颜色）"
                onChange={(e) => setNewSpecFields((arr) => arr.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))}
              />
              <span style={{ color: 'var(--label-3)' }}>：</span>
              <Input
                style={{ width: 240 }}
                value={f.value}
                placeholder="值（如 红色 XL）"
                onChange={(e) => setNewSpecFields((arr) => arr.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))}
              />
              {newSpecFields.length > 1 && (
                <Button size="small" type="text" danger icon={<DeleteOutlined />}
                  onClick={() => setNewSpecFields((arr) => arr.filter((_, j) => j !== i))} />
              )}
            </Space>
          ))}
          <Button size="small" type="dashed" icon={<PlusOutlined />}
            onClick={() => setNewSpecFields((arr) => [...arr, { name: '', value: '' }])}
            style={{ marginBottom: 12 }}>
            添加规格行
          </Button>

          {/* 规格图 */}
          <div style={{ marginBottom: 12 }}>
            <div style={{ marginBottom: 4, fontWeight: 600 }}>规格图 <span style={{ color: 'var(--label-3)', fontWeight: 400 }}>（可选，与表格"规格图"列对应）</span></div>
            <Upload
              showUploadList={false}
              accept="image/*"
              maxCount={1}
              beforeUpload={(file) => { setNewSpecImage(file); return false }}
              onRemove={() => setNewSpecImage(null)}
              fileList={newSpecImage ? [{ uid: 'x', name: newSpecImage.name, status: 'done' }] : []}
            >
              <Button size="small" icon={<PlusOutlined />}>选择规格图</Button>
            </Upload>
          </div>

          {/* 库存 / 货源价 / 定价（与表格列一一对应） */}
          <Space size="large" wrap>
            <div>
              <div style={{ marginBottom: 4, fontWeight: 600 }}>库存</div>
              <InputNumber min={0} precision={0} style={{ width: 130 }} value={newStock ?? undefined}
                onChange={(v) => setNewStock(v ?? null)} placeholder="可留空（未知）" />
            </div>
            <div>
              <div style={{ marginBottom: 4, fontWeight: 600 }}>货源价（{symbol}）</div>
              <InputNumber min={0} step={0.1} precision={2} style={{ width: 130 }} value={newSourcePrice ?? undefined}
                onChange={(v) => setNewSourcePrice(v ?? null)} prefix={symbol} placeholder="如 5.80" />
            </div>
            <div>
              <div style={{ marginBottom: 4, fontWeight: 600 }}>定价（{symbol}）</div>
              <InputNumber min={0} step={0.1} precision={2} style={{ width: 130 }} value={newPrice ?? undefined}
                onChange={(v) => setNewPrice(v ?? null)} prefix={symbol} placeholder="可留空" />
            </div>
          </Space>
          <div style={{ marginTop: 10, color: 'var(--label-3)', fontSize: 12 }}>
            运费使用商品的源运费；到手价/利润由定价与全局成本规则自动计算。
          </div>
        </div>
      </Modal>

      {/* 一键同步库存到所有规格 */}
      <Modal
        title="同步库存到所有规格"
        open={bulkStockOpen}
        onCancel={() => setBulkStockOpen(false)}
        onOk={() => {
          bulkStock.mutate(
            { productId: productId!, source_stock: bulkStockValue },
            {
              onSuccess: () => { message.success('已同步到全部规格'); setBulkStockOpen(false) },
              onError: (e) => message.error(e.message),
            },
          )
        }}
        okText="确认同步"
        cancelText="取消"
        confirmLoading={bulkStock.isPending}
      >
        <p style={{ color: 'var(--label-3)', marginTop: 8 }}>
          将把本商品全部 {p?.skus.length ?? 0} 个规格的库存统一设为下面的数量（留空 = 全部置为未知）。
        </p>
        <InputNumber
          style={{ width: '100%' }}
          min={0}
          precision={0}
          value={bulkStockValue ?? undefined}
          onChange={(v) => setBulkStockValue(v ?? null)}
          placeholder="留空 = 未知"
        />
      </Modal>
    </Drawer>
  )
}
