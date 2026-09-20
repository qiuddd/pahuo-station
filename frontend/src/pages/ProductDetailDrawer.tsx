import { useEffect, useMemo, useRef, useState } from 'react'
import {
  App, Checkbox, Drawer, Image, Input, InputNumber, Modal, Popconfirm, Select, Slider, Switch, Tooltip, Upload,
} from 'antd'
import {
  ArrowLeftOutlined, CaretRightOutlined, DeleteOutlined, PlusOutlined, SyncOutlined,
} from '@ant-design/icons'
import {
  useBulkDeleteSkus, useBulkSkuStatus, useBulkStock, useCategories, useCreateSku,
  useDeleteSku, useDownloadSkuImages, useDownloadSourceImages, useImageMutations,
  usePatchProduct, usePatchSku, useProduct, useProductOffers, useProductPlans,
  useProductReadiness, useReplaceVideo, useSettings, useSuggestPrices,
  useTextAudit,
} from '../api/hooks'
import type { Sku, SpecItem } from '../api/types'
import { SALE_STATUS_LABELS } from '../api/types'
import EditablePrice from '../components/EditablePrice'
import EditableText from '../components/EditableText'
import RuleOverrides from '../components/RuleOverrides'
import { StockTag } from '../components/StatusTag'
import AssetPackagePane from '../components/AssetPackagePane'
import AuditPane from '../components/AuditPane'
import OffersPane from '../components/OffersPane'
import { fmtMargin, marginColor, marginTone } from '../utils/format'
import { useDraftSkuMutations, usePlanMutations, useUnlistOutOfStock } from '../api/planHooks'
import PlanExtrasCard from '../components/PlanExtrasCard'
import { useCurrency } from '../utils/currency'

interface Props {
  productId: number | null
  /** 商品库顶部选中的方案（'base'=底座素材）。方案在**商品库**切换，详情页只跟随 */
  platform?: string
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

/** 商品状态 → 胶囊色（未上架灰 / 已上架绿 / 下架红 / 暂停橙） */
const STATUS_TONE: Record<string, string> = {
  unlisted: 'gray', listed: 'green', delisted: 'red', paused: 'orange', out_of_stock: 'red',
}

/** 矩阵型 SKU 的第一维度分组（如 颜色×尺寸 中的一组颜色） */
interface SkuGroup {
  key: string
  name: string
  image: string | null
  skus: Sku[]
}

/** 列定义：colgroup / thead / 每行单元格都由这里驱动，保证三处不错位 */
type Col = {
  key: string
  title: React.ReactNode
  width: number
  cls?: string
  align?: 'right' | 'center'
  stick?: 'left' | 'last' | 'right'
  render: (s: Sku) => React.ReactNode
  /** 矩阵模式下该列被替换掉（规格图 / 规格 两列） */
  matrixHidden?: boolean
}

const SKU_W = {
  sel: 36, code: 96, status: 60, img: 64, spec: 220, stock: 116, source: 80, freight: 92,
  list: 92, landed: 80, discount: 72, cost: 88, costItem: 72, profit: 78, margin: 72,
  suggest: 112, act: 72, dim1: 170, dim2: 160,
}
const SKU_LEFT_CODE = SKU_W.sel

export default function ProductDetailDrawer({ productId, platform = 'base', onClose }: Props) {
  const { message, modal } = App.useApp()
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

  // V2.1：平台方案（基础素材 = 'base'，行为与以前完全一致）
  const { data: plans, isFetching: plansFetching } = useProductPlans(productId)
  const planMode = platform !== 'base'
  const setPlatform = (_p: string) => { /* 方案只在商品库切换，详情页不再自己切 */ }
  const activeDraft = planMode
    ? (plans?.drafts.find((d) => d.platform === platform) ?? null) : null
  const { data: allReadiness } = useProductReadiness(productId)
  const planScores = useMemo(() => {
    const out: Record<number, number> = {}
    for (const r of allReadiness?.results ?? []) {
      if (r.draft_id !== undefined) out[r.draft_id] = r.score
    }
    return out
  }, [allReadiness])
  const { data: textAudit } = useTextAudit(activeDraft ? productId : null,
    activeDraft?.id ?? null)
  const { data: offers } = useProductOffers(productId)
  const readyScore = (activeDraft ? planScores[activeDraft.id] : undefined)
    ?? activeDraft?.ready_score ?? null
  const offersCount = (offers ?? []).length
  /**
   * 方案被删掉/切走后自动退回基础素材。
   * 必须等列表刷新完再判断：新建方案后本地这份 plans 还是旧数据（不含新方案），
   * 这时立刻判断会把刚切过去的平台又打回基础素材（实测踩到过）。
   */
  useEffect(() => {
    if (planMode && plans && !activeDraft && !plansFetching) setPlatform('base')
  }, [planMode, plans, activeDraft, plansFetching])

  // ===== 两种模式共用同一张 SKU 表格（用户口径：平台方案就是底座的整套副本）=====
  const editingPlan = activeDraft !== null
  /** 基本信息页签的可编辑文案：两种模式共用一套界面，按模式写不同的表 */
  const saveInfoField = (field: 'title' | 'description' | 'note', value: string) => {
    const key = field === 'title' ? 'title' : field === 'description' ? 'description' : 'note'
    if (editingPlan) {
      return planMut.patch.mutate(
        { draftId: activeDraft!.id, data: { [key]: value } },
        {
          onSuccess: () => message.success(
            field === 'title' ? '方案标题已更新' : field === 'description' ? '方案描述已更新' : '方案备注已更新'),
          onError: (e: Error) => message.error(e.message),
        })
    }
    const pKey = field === 'title' ? 'work_title' : field === 'description' ? 'work_description' : 'notes'
    return patchProduct.mutate(
      { id: productId!, data: { [pKey]: value } },
      { onSuccess: () => message.success('已更新'), onError: (e) => message.error(e.message) })
  }
  const planSkuMut = useDraftSkuMutations(productId, activeDraft?.id ?? null)
  const planMut = usePlanMutations(productId)
  const unlistOutOfStock = useUnlistOutOfStock(productId)
  /** 当前编辑的规格行：基础素材看商品的，平台方案看方案自己的行（都是同一个形状） */
  const skus: Sku[] = editingPlan ? activeDraft.skus : (p?.skus ?? [])
  /** 保存一行：按模式路由到「基础 SKU 接口」或「方案行接口」，入参口径完全一致 */
  const saveSkuRow = (
    skuId: number, data: Record<string, unknown>,
    opts?: { onSuccess?: () => void; onError?: (e: Error) => void },
  ) => {
    if (editingPlan) {
      planSkuMut.patchRow.mutate({ rowId: skuId, data }, opts)
    } else {
      patchSku.mutate({ id: skuId, productId: productId!, data }, opts)
    }
  }
  /** 批量设上下架（全部或选中） */
  const saveBulkStatus = (status: 'listed' | 'unlisted', skuIds?: number[]) => {
    if (editingPlan) {
      return planSkuMut.bulkStatus.mutate(
        { status, rowIds: skuIds ?? [] },
        {
          onSuccess: (r: { updated: number }) => {
            message.success(`${status === 'listed' ? '已上架' : '已下架'} ${r.updated} 个规格`)
            if (skuIds) setSelectedSkuIds([])
          },
          onError: (e: Error) => message.error(e.message),
        })
    }
    return bulkStatus.mutate({ productId: productId!, status, skuIds }, {
      onSuccess: (r) => {
        message.success(`${status === 'listed' ? '已上架' : '已下架'} ${r.updated} 个款式`)
        if (skuIds) setSelectedSkuIds([])
      },
      onError: (e) => message.error(e.message),
    })
  }
  /** 一键同步库存 */
  const saveBulkStock = (value: number | null) => {
    if (editingPlan) {
      return planSkuMut.bulkStock.mutate(value, {
        onSuccess: (r: { updated: number }) => message.success(`已把 ${r.updated} 个规格的库存同步为 ${value ?? '未知'}`),
        onError: (e: Error) => message.error(e.message),
      })
    }
    return bulkStock.mutate({ productId: productId!, source_stock: value }, {
      onSuccess: () => message.success('已同步全部款式库存'),
      onError: (e) => message.error(e.message),
    })
  }
  /** 删行：方案里删 = 这个平台不上这个规格（底座不动）；基础素材里删 = 真删 */
  const removeSkuRows = (ids: number[]) => {
    if (editingPlan) {
      return planSkuMut.bulkDelete.mutate(ids, {
        onSuccess: () => { message.success(`已从本方案移除 ${ids.length} 个规格`); setSelectedSkuIds([]) },
        onError: (e: Error) => message.error(e.message),
      })
    }
    return bulkDeleteSkus.mutate({ productId: productId!, skuIds: ids }, {
      onSuccess: () => { message.success(`已删除 ${ids.length} 个款式`); setSelectedSkuIds([]) },
      onError: (e) => message.error(e.message),
    })
  }
  /** 规格图上传/替换（方案里落到 platform/{平台}/，只影响本方案） */
  const uploadSkuImage = (skuId: number, file: File,
                          opts?: { onSuccess?: () => void; onError?: (e: Error) => void }) => {
    if (editingPlan) {
      return planSkuMut.uploadRowImage.mutate({ rowId: skuId, file }, opts)
    }
    return uploadSkuImg.mutate({ skuId, file }, opts)
  }

  // 金额显示一律跟随右上角手动选择的币种（v0.2.4 用户口径：外围切的币种要对详情页 SKU 生效）。
  // 不再按方案币种自动切换——那会顶掉用户手动选的币种（存储仍是 CNY 分，方案币种只用于
  // 「方案默认售价」这类方案级设置的标注）。

  const [tab, setTab] = useState<
    'info' | 'attrs' | 'packaging' | 'skus' | 'images' | 'assets' | 'audit'
    | 'offers' | 'rules'>('info')
  const tabsRef = useRef<HTMLDivElement>(null)
  const [ink, setInk] = useState({ left: 0, width: 0 })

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
    saveBulkStatus(status, skuIds)
    if (label) {
      message.success(`${status === 'listed' ? '已上架' : '已下架'}「${label}」整组`)
    }
  }

  // ===== 矩阵型 SKU（颜色×尺寸 这类组合规格）的分组显示 =====
  const [matrixFilter, setMatrixFilter] = useState<string | null>(null) // null=全部颜色
  const [groupedView, setGroupedView] = useState(true)

  const skuGroups = useMemo<SkuGroup[] | null>(() => {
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
  }, [skus])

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
    if (!matrixMode || !skuGroups) return skus
    if (matrixFilter == null) return skuGroups.flatMap((g) => g.skus)
    return skuGroups.find((g) => g.key === matrixFilter)?.skus ?? skus
  }, [skus, matrixMode, skuGroups, matrixFilter])

  /** 矩阵模式下整组编辑第一维度（颜色），应用到组内全部 SKU */
  const saveGroupSpec = (g: SkuGroup, patch: { name?: string; value?: string }) => {
    g.skus.forEach((s) => {
      const next = specOf(s).map((it, i) => (i === 0 ? { ...it, ...patch } : { ...it }))
      saveSkuRow(s.id, { work_specification: next }, { onError: (e) => message.error(e.message) })
    })
    message.success(`已更新「${g.name}」整组规格`)
  }

  /** 矩阵模式下编辑第二维度（尺寸/规格值），仅影响当前行 */
  const saveDim2Spec = (s: Sku, patch: { name?: string; value?: string }) => {
    const next = specOf(s).map((it, i) => (i === 1 ? { ...it, ...patch } : { ...it }))
    saveSkuRow(s.id, { work_specification: next }, { onSuccess: () => message.success('规格已更新'), onError: (e) => message.error(e.message) })
  }

  // 成本明细列（列级展开）：取首个 SKU 的成本项顺序
  const costItems = useMemo(() => (
    skus.find((s) => s.pricing.cost_items?.length)?.pricing.cost_items ?? []
  ), [skus])

  // 建议价成本加成率滑块（null=使用全局默认加成率）
  const defaultMarginPct = settings ? settings.target_margin_bps / 100 : 30
  const [suggestMargin, setSuggestMargin] = useState<number | null>(null)
  const [suggestCache, setSuggestCache] = useState<Record<string, number | null>>({})
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => () => { if (debounceRef.current) clearTimeout(debounceRef.current) }, [])

  // 抽屉关闭时重置滑块、矩阵筛选与页签
  useEffect(() => {
    if (productId === null) {
      setSuggestMargin(null)
      setSuggestCache({})
      setMatrixFilter(null)
      setGroupedView(true)
      setTab('info')
      setPlatform('base')      // V2.1：下次打开回到「基础素材」
      setCostDetailOpen(false)
      setSelectedSkuIds([])
    }
  }, [productId])

  // 页签下划线跟着当前页签走（原型的 .tabs .ink）；方案模式下页签集合会变，也要跟着重算
  useEffect(() => {
    const btn = tabsRef.current?.querySelector<HTMLButtonElement>('button.on')
    if (btn) setInk({ left: btn.offsetLeft + 6, width: btn.offsetWidth - 12 })
  }, [tab, productId, platform, skus.length, activeDraft?.listed_count])
  useEffect(() => {
    const onResize = () => {
      const btn = tabsRef.current?.querySelector<HTMLButtonElement>('button.on')
      if (btn) setInk({ left: btn.offsetLeft + 6, width: btn.offsetWidth - 12 })
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  const fetchSuggest = (marginPct: number) => {
    const prices = [...new Set(skus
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

  /** 一键采纳：全部 SKU 应用各自建议价；无建议价的 SKU 沿用首个可用建议价 */
  const adoptAllSuggested = () => {
    const entries = skus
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
      saveSkuRow(s.id, { list_price_cents: target }, { onError: (e) => message.error(e.message) })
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
    const payload = {
      spec: specText,
      list_price_cents: toCents(newPrice),
      source_stock: newStock,
      source_unit_price_cents: toCents(newSourcePrice),
    }
    const onCreated = (createdSkus: Sku[]) => {
      // 有规格图则创建后立即上传替换
      const newSku = createdSkus?.[createdSkus.length - 1]
      if (newSpecImage && newSku) {
        uploadSkuImage(newSku.id, newSpecImage,
          { onSuccess: () => message.success(editingPlan ? '已在本方案新增规格（含规格图）' : '已新增 SKU（含规格图）') })
      } else {
        message.success(editingPlan ? '已在本方案新增规格' : '已新增 SKU')
      }
      setAddSkuOpen(false)
      setNewSpecFields([{ name: '颜色', value: '' }])
      setNewStock(null)
      setNewSourcePrice(null)
      setNewPrice(null)
      setNewSpecImage(null)
    }
    if (editingPlan) {
      planSkuMut.createRow.mutate(payload, {
        onSuccess: () => { planSkuMut.syncFromBase.reset(); onCreated(skus) },
        onError: (e) => message.error(e.message),
      })
    } else {
      createSku.mutate({ productId: productId!, data: payload }, {
        onSuccess: (created) => onCreated(created.skus ?? []),
        onError: (e) => message.error(e.message),
      })
    }
  }

  // ---------- SKU 表列定义 ----------
  const skuColumns: Col[] = [
    {
      key: 'sel',
      title: (
        <Checkbox
          checked={displaySkus.length > 0 && selectedSkuIds.length === displaySkus.length}
          indeterminate={selectedSkuIds.length > 0 && selectedSkuIds.length < displaySkus.length}
          onChange={(e) => setSelectedSkuIds(e.target.checked ? displaySkus.map((s) => s.id) : [])}
        />
      ),
      width: SKU_W.sel,
      cls: 'colsel',
      stick: 'left',
      render: (s) => (
        <Checkbox
          checked={selectedSkuIds.includes(s.id)}
          onChange={(e) => setSelectedSkuIds((prev) => (
            e.target.checked ? [...prev, s.id] : prev.filter((x) => x !== s.id)
          ))}
        />
      ),
    },
    {
      key: 'code',
      title: 'SKU',
      width: SKU_W.code,
      stick: 'last',
      render: (s) => <span className="tag mono">{s.internal_sku_code}</span>,
    },
    {
      key: 'sku_status',
      title: '上架',
      width: SKU_W.status,
      cls: 'colsel',
      render: (s) => (
        <Tooltip title={s.manual_sale_status === 'listed' ? '已上架：点击下架该款式' : '未上架：点击上架该款式'}>
          <Switch
            size="small"
            checked={s.manual_sale_status === 'listed'}
            onChange={(checked) => saveSkuRow(s.id, { manual_sale_status: checked ? 'listed' : 'unlisted' }, {
                onSuccess: () => message.success(checked ? `已上架 ${s.internal_sku_code}` : `已下架 ${s.internal_sku_code}`),
                onError: (e: Error) => message.error(e.message),
              })}
          />
        </Tooltip>
      ),
    },
    {
      key: 'sku_img',
      title: '规格图',
      width: SKU_W.img,
      cls: 'colsel',
      matrixHidden: true,
      render: (s) => {
        const url = skuImgUrl(s)
        return (
          <div className="img-card" style={{ width: 44, height: 44, display: 'inline-block', position: 'relative' }}>
            {url ? (
              <Image
                src={url}
                width={44}
                height={44}
                style={{ objectFit: 'cover' }}
                fallback="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4="
              />
            ) : (
              <div style={{ width: 44, height: 44, background: 'var(--fill-1)', lineHeight: '44px', textAlign: 'center', fontSize: 11, color: 'var(--label-4)' }}>无</div>
            )}
            {/* 本地替换规格图（上传即覆盖） */}
            <Upload
              showUploadList={false}
              accept="image/*"
              customRequest={({ file }) => uploadSkuImage(s.id, file as File,
                { onSuccess: () => message.success('规格图已替换'), onError: (e) => message.error(e.message) })}
            >
              <button type="button" className="img-card-del" title="上传本地图片替换">
                <SyncOutlined style={{ fontSize: 12 }} />
              </button>
            </Upload>
          </div>
        )
      },
    },
    {
      key: 'spec',
      title: '规格（可编辑）',
      width: SKU_W.spec,
      matrixHidden: true,
      render: (s) => {
        // 每个规格参数独立一行（颜色/尺码…），名称与值分别可编辑，互不影响
        const specArr = specOf(s)
        if (!specArr.length) return <span className="mute">-</span>
        const saveSpec = (idx: number, patch: { name?: string; value?: string }) => {
          const next = specArr.map((it, i) => (i === idx ? { ...it, ...patch } : { ...it }))
          saveSkuRow(s.id, { work_specification: next }, { onSuccess: () => message.success('规格已更新'), onError: (e) => message.error(e.message) })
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
      key: 'stock',
      title: '库存（可编辑）',
      width: SKU_W.stock,
      align: 'right',
      render: (s) => (
        <div className="cell-edit" style={{ justifyContent: 'flex-end' }}>
          <InputNumber
            size="small"
            min={0}
            precision={0}
            value={s.source_stock ?? undefined}
            placeholder="未知"
            style={{ width: 78 }}
            onBlur={(e) => {
              const raw = (e.target as HTMLInputElement).value.trim()
              const n = raw === '' ? null : parseInt(raw, 10)
              if (Number.isNaN(n as number) || n === s.source_stock) return
              saveSkuRow(s.id, { source_stock: n }, { onSuccess: () => message.success('库存已更新'), onError: (e) => message.error(e.message) })
            }}
          />
          {/* 有货不重复显示数字（输入框里已经有了），只有低库存 / 缺货才补状态胶囊 */}
          {s.stock_status !== 'in_stock' && <StockTag status={s.stock_status} stock={s.source_stock} />}
        </div>
      ),
    },
    {
      key: 'source_price',
      title: '货源价',
      width: SKU_W.source,
      align: 'right',
      cls: 'grp',
      render: (s) => (s.source_unit_price_cents != null
        ? <span className="num-cell price-source">{fmt(s.source_unit_price_cents)}</span>
        : <span className="mute">-</span>),
    },
    {
      key: 'freight',
      title: '运费',
      width: SKU_W.freight,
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
              <span style={{ color: 'var(--label-3)' }}> +{(addon / 100).toFixed(2)}</span>
            </span>
          </Tooltip>
        )
      },
    },
    {
      key: 'list',
      title: '定价',
      width: SKU_W.list,
      align: 'right',
      cls: 'acc',
      render: (s) => (
        <EditablePrice
          cents={s.list_price_cents}
          onSave={(cents) => saveSkuRow(s.id, { list_price_cents: cents }, { onError: (e) => message.error(e.message) })}
        />
      ),
    },
    {
      key: 'landed',
      title: '到手价',
      width: SKU_W.landed,
      align: 'right',
      render: (s) => (s.pricing.sale_price_cents != null
        ? <span className="num-cell price-final">{fmt(s.pricing.sale_price_cents)}</span>
        : <span className="mute">-</span>),
    },
    {
      key: 'discount',
      title: '优惠',
      width: SKU_W.discount,
      align: 'right',
      render: (s) => (s.pricing.discount_total_cents
        ? <span className="num-cell price-hint">-{fmt(s.pricing.discount_total_cents)}</span>
        : <span className="blank-dash" />),
    },
    {
      key: 'total_cost',
      title: (
        <span
          className="cost-expand"
          onClick={() => setCostDetailOpen((v) => !v)}
          title={costDetailOpen ? '点击折叠成本明细列' : '点击向右展开成本明细列'}
        >
          <CaretRightOutlined
            rotate={costDetailOpen ? 90 : 0}
            style={{ fontSize: 11, color: costDetailOpen ? 'var(--red-ink)' : 'var(--label-4)' }}
          />
          <span>总成本</span>
        </span>
      ),
      width: SKU_W.cost,
      align: 'right',
      cls: 'grp calc',
      render: (s) => (s.pricing.total_cost_cents != null
        ? <span className="num-cell price-cost">{fmt(s.pricing.total_cost_cents)}</span>
        : <span className="mute">-</span>),
    },
    // 成本明细展开列（点表头箭头或顶部「成本明细」展开）
    ...(costDetailOpen ? costItems.map((c, i): Col => ({
      key: `cost_${i}`,
      title: c.name,
      width: SKU_W.costItem,
      align: 'right',
      cls: 'calc',
      render: (s: Sku) => {
        const item = s.pricing.cost_items?.[i]
        return (
          <span className="num-cell price-hint">
            {item?.amount_cents != null ? fmt(item.amount_cents) : '-'}
            {item?.overridden ? <span className="tag ovr" style={{ marginLeft: 3 }}>覆</span> : null}
          </span>
        )
      },
    })) : []),
    {
      key: 'profit',
      title: '利润',
      width: SKU_W.profit,
      align: 'right',
      cls: 'calc',
      render: (s) => (s.pricing.profit_cents != null
        ? <span className="num-cell price-profit" style={{ color: marginColor(s.pricing.margin) }}>{fmt(s.pricing.profit_cents)}</span>
        : <span className="mute">-</span>),
    },
    {
      key: 'margin',
      title: '利润率',
      width: SKU_W.margin,
      align: 'right',
      cls: 'calc',
      render: (s) => (s.pricing.margin == null
        ? <span className="price-none">-</span>
        : <span className={`mg-pill ${marginTone(s.pricing.margin)}`}>{fmtMargin(s.pricing.margin)}</span>),
    },
    {
      key: 'suggest',
      title: (
        <span className="th">
          建议价
          <button
            type="button"
            className="txt"
            style={{ color: 'var(--accent)', background: 'none', fontSize: 11.5, padding: '0 2px' }}
            onClick={adoptAllSuggested}
            title="把每行的建议价批量写入该行定价"
          >
            全部采纳
          </button>
        </span>
      ),
      width: SKU_W.suggest,
      align: 'right',
      render: (s) => {
        const v = rowSuggest(s)
        // 建议价 = 成本加成率算出的默认值，可直接点开改：改完写入本 SKU 的定价
        if (v === undefined) {
          return <span className="num-cell" style={{ color: 'var(--label-4)' }}>计算中…</span>
        }
        return (
          <span className="price-suggest">
            <EditablePrice
              cents={v}
              placeholder="自定义"
              onSave={(cents) => saveSkuRow(s.id, { list_price_cents: cents }, {
                  onSuccess: () => message.success(cents != null ? `已设定价 ${fmt(cents)}` : '已清空定价'),
                  onError: (e: Error) => message.error(e.message),
                })}
            />
          </span>
        )
      },
    },
    {
      key: 'actions',
      title: '操作',
      width: SKU_W.act,
      stick: 'right',
      render: (s) => (
        <div className="row-act">
          <Popconfirm
            title={editingPlan
              ? `把 ${s.internal_sku_code} 从本方案移出？`
              : `删除 SKU ${s.internal_sku_code}？`}
            description={editingPlan
              ? '只是这个平台不上这个规格；基础素材与其他平台不受影响'
              : '会同时删除该款式的定价与规格图关联'}
            onConfirm={() => removeSkuRows([s.id])}
          >
            <button type="button" className="del" title={editingPlan ? '从本方案移出' : '删除此 SKU'}>
              <DeleteOutlined style={{ fontSize: 13 }} />
            </button>
          </Popconfirm>
        </div>
      ),
    },
  ]

  // 矩阵模式列：把「规格图 / 规格」两列换成「颜色（整组合并）+ 第二维度」
  const d1Name = skus.length ? (specOf(skus[0])[0]?.name || '颜色') : '颜色'
  const d2Name = skus.length ? (specOf(skus[0])[1]?.name || '规格') : '规格'

  const dim1Col: Col = {
    key: 'matrix_dim1',
    title: d1Name,
    width: SKU_W.dim1,
    render: (s) => {
      const g = skuGroupOf.get(s.id)
      if (!g) return null
      return (
        <div className="cellwrap" style={{ alignItems: 'flex-start' }}>
          {/* 组规格图整组共用；替换上传应用到组内首个 SKU */}
          <div className="img-card" style={{ width: 44, height: 44, flex: '0 0 auto', position: 'relative' }}>
            {g.image ? (
              <Image
                src={g.image}
                width={44}
                height={44}
                style={{ objectFit: 'cover' }}
                fallback="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4="
              />
            ) : (
              <div style={{ width: 44, height: 44, background: 'var(--fill-1)', lineHeight: '44px', textAlign: 'center', fontSize: 11, color: 'var(--label-4)' }}>无</div>
            )}
            <Upload
              showUploadList={false}
              accept="image/*"
              customRequest={({ file }) => uploadSkuImage(g.skus[0].id, file as File,
                { onSuccess: () => message.success('规格图已替换（整组共用同一图）'), onError: (e) => message.error(e.message) })}
            >
              <button type="button" className="img-card-del" title="上传本地图片替换该组规格图">
                <SyncOutlined style={{ fontSize: 12 }} />
              </button>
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

  const dim2Col: Col = {
    key: 'matrix_dim2',
    title: d2Name,
    width: SKU_W.dim2,
    render: (s) => {
      const it = specOf(s)[1]
      if (!it) return <span className="mute">-</span>
      return <EditableText value={it.value} onSave={(v) => saveDim2Spec(s, { value: v })} ellipsis />
    },
  }

  const tableColumns: Col[] = matrixMode
    ? [
      ...skuColumns.filter((c) => !c.matrixHidden).slice(0, 3),
      dim1Col,
      dim2Col,
      ...skuColumns.filter((c) => !c.matrixHidden).slice(3),
    ]
    : skuColumns

  const tableWidth = tableColumns.reduce((s, c) => s + c.width, 0)

  /** 矩阵分组芯片条上的单个芯片（1688 式：规格图 + 名称 + 已上架/总数） */
  const groupChip = (g: SkuGroup | null) => {
    const selected = g ? matrixFilter === g.key : matrixFilter == null
    const label = g ? g.name : '全部'
    const count = g ? g.skus.length : (skuGroups?.reduce((n, x) => n + x.skus.length, 0) ?? 0)
    const listed = g
      ? g.skus.filter((s) => s.manual_sale_status === 'listed').length
      : (skuGroups?.reduce((n, x) => n + x.skus.filter((s) => s.manual_sale_status === 'listed').length, 0) ?? 0)
    return (
      <button
        key={g?.key ?? '__all'}
        type="button"
        className={`chip${selected ? ' on' : ''}`}
        style={{ padding: '2px 9px 2px 2px', cursor: groupedView ? 'pointer' : 'default', opacity: groupedView ? 1 : 0.55 }}
        title={`${label}（${count} 个规格，已上架 ${listed}）`}
        onClick={() => {
          if (!groupedView) return
          setMatrixFilter(g ? (matrixFilter === g.key ? null : g.key) : null)
        }}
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
        <span className="cnt-num" style={{ color: listed > 0 ? 'var(--green-ink)' : 'var(--label-3)', fontWeight: listed > 0 ? 600 : 400, fontSize: 11 }}>
          {listed > 0 ? `${listed}/${count}` : count}
        </span>
      </button>
    )
  }

  // 当前筛选的颜色组（矩阵模式点选芯片后非空），用于「整组上架/下架」
  const selectedGroup = matrixMode && matrixFilter && skuGroups
    ? (skuGroups.find((g) => g.key === matrixFilter) ?? null)
    : null

  // 图片页签同样两种模式共用：基础素材看商品的图，平台方案看方案自己的图片组
  const activeImages = editingPlan
    ? activeDraft.images.map((i) => ({
        id: i.id, image_type: i.image_type as 'main' | 'detail',
        source_url: i.own ? null : i.url, url: i.url, sort_order: i.sort_order,
      }))
    : (p?.images ?? [])
  const mainImages = activeImages.filter((i) => i.image_type === 'main' && i.url)
  const detailImages = activeImages.filter((i) => i.image_type === 'detail' && i.url)
  /** 方案视频（0~1 个）走方案图片组里的 video 记录 */
  const planVideoUrl = editingPlan
    ? (activeDraft.images.find((i) => i.image_type === 'video' && i.url)?.url ?? null)
    : null
  /** 加图 / 替换 / 删图 —— 按模式路由，入参口径一致 */
  const addImageRow = (file: File, imageType: 'main' | 'detail') => {
    if (editingPlan) {
      return planSkuMut.replaceImage.mutate(
        { imageRowId: 0, file }, { onError: (e: Error) => message.error(e.message) })
    }
    return addImage.mutate({ productId: productId!, file, imageType },
      { onError: (e) => message.error(e.message) })
  }
  const replaceImageRow = (imgId: number, file: File, imageType: 'main' | 'detail') => {
    if (editingPlan) {
      return planSkuMut.replaceImage.mutate({ imageRowId: imgId, file }, {
        onSuccess: () => message.success('已替换（只影响本平台）'),
        onError: (e: Error) => message.error(e.message),
      })
    }
    return replaceImage.mutate({ imageId: imgId, file },
      { onSuccess: () => message.success('已替换'), onError: (e) => message.error(e.message) })
  }
  const removeImageRow = (imgId: number) => {
    if (editingPlan) {
      return planSkuMut.removeImage.mutate({ imageRowId: imgId }, {
        onSuccess: () => message.success('已从本方案移出（基础素材与其他平台不受影响）'),
        onError: (e: Error) => message.error(e.message),
      })
    }
    return removeImage.mutate(imgId, { onSuccess: () => message.success('已删除') })
  }

  const paneScroll: React.CSSProperties = { padding: '18px 20px 34px' }

  return (
    <Drawer
      width="94%"
      open={productId !== null}
      onClose={onClose}
      loading={isLoading}
      closable={false}
      destroyOnClose
      styles={{ body: { padding: 0 } }}
    >
      {p && (
        <>
          {/* ── 详情页头（原型 .detail-head） ── */}
          <div className="detail-head">
            <button type="button" className="back-btn" title="返回商品库" onClick={onClose}>
              <ArrowLeftOutlined style={{ fontSize: 13 }} />
            </button>
            <span className="code">{p.product_code}</span>
            <span className="ttl">{p.work_title || p.source_title || '未命名商品'}</span>
            <div className="sp">
              <span className={`pill ${STATUS_TONE[p.manual_sale_status] ?? 'gray'}`}>
                {SALE_STATUS_LABELS[p.manual_sale_status] || p.manual_sale_status}
              </span>
              <button
                type="button"
                className={`btn sm${costDetailOpen ? ' tinted' : ''}`}
                title="成本明细是基础素材的列，会自动切回「基础素材」"
                onClick={() => { setPlatform('base'); setTab('skus'); setCostDetailOpen((v) => !v) }}
              >
                成本明细
              </button>
            </div>
          </div>

          <div className="dmain">
            {/* 方案在**商品库顶部**切换，这里只显示当前在编辑哪一套（避免两个地方都能切） */}
            <div className="plan-bar">
              <span className="lbl">当前编辑</span>
              <span className={`chip${planMode ? '' : ' on'}`} style={{ cursor: 'default' }}>
                {planMode ? `${activeDraft?.platform_label ?? platform}方案` : (activeDraft === null && planMode ? '该商品还没建这个方案' : '底座素材（1688）')}
              </span>
              {planMode && !activeDraft && (
                <span style={{ fontSize: 11.5, color: 'var(--orange-ink)' }}>
                  这个商品还没有该平台的方案 —— 到商品库勾选商品后点「新建方案」，下面显示的是底座数据
                </span>
              )}
              {planMode && activeDraft && (
                <>
                  <span style={{ fontSize: 11.5, color: 'var(--label-4)' }}>
                    本平台上架 {activeDraft.listed_count}/{activeDraft.total_count} 个规格
                  </span>
                  <div className="sp">
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() => planSkuMut.syncFromBase.mutate(undefined, {
                        onSuccess: (r) => message.success(r.added_skus > 0
                          ? `已从底座同步：新增 ${r.added_skus} 个规格`
                          : '底座没有新增规格（方案里已是最新）'),
                        onError: (e: Error) => message.error(e.message),
                      })}
                    >
                      <SyncOutlined /> 从底座同步
                    </button>
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() => window.open(`/api/drafts/${activeDraft.id}/listing-package`, '_blank')}
                    >
                      导出上架包
                    </button>
                    <button
                      type="button"
                      className="btn sm danger-ghost"
                      title="删除这个商品的该平台方案（底座与其他平台不受影响）"
                      onClick={() => modal.confirm({
                        title: `删除「${activeDraft.platform_label}」方案？`,
                        content: '只删这个方案；底座素材与其他平台方案不受影响，规格也不会被删除。',
                        okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
                        onOk: () => planMut.remove.mutate(activeDraft.id, {
                          onSuccess: () => { message.success('方案已删除'); onClose() },
                          onError: (e: Error) => message.error(e.message),
                        }),
                      })}
                    >
                      删除方案
                    </button>
                  </div>
                </>
              )}
              {!planMode && (
                <span style={{ fontSize: 11.5, color: 'var(--label-4)' }}>
                  （想按平台改，就到商品库顶部把「当前方案」切到小红书 / 闲鱼 / eBay）
                </span>
              )}
            </div>

            {/* ── 页签（原型 .tabs + .ink） ── */}
            <div className="tabs" ref={tabsRef}>
              {/* 两种模式的页签与内容完全一致（方案就是底座的整套副本） */}
              <button type="button" className={tab === 'info' ? 'on' : ''} onClick={() => setTab('info')}>
                基本信息
              </button>
              {/* v0.2.5：商品属性 / 包装信息（1688 页面模块，只在抽屉里看） */}
              <button type="button" className={tab === 'attrs' ? 'on' : ''} onClick={() => setTab('attrs')}>
                商品属性
                {!!p.attr_table?.items?.length && (
                  <span className="cnt">{p.attr_table.items.length}</span>
                )}
              </button>
              <button type="button" className={tab === 'packaging' ? 'on' : ''} onClick={() => setTab('packaging')}>
                包装信息
                {!!p.packaging?.rows?.length && (
                  <span className="cnt">{p.packaging.rows.length}</span>
                )}
              </button>
              <button type="button" className={tab === 'skus' ? 'on' : ''} onClick={() => setTab('skus')}>
                SKU 与定价<span className="cnt">{skus.length}</span>
              </button>
              <button type="button" className={tab === 'images' ? 'on' : ''} onClick={() => setTab('images')}>
                图片<span className="cnt">{mainImages.length + detailImages.length}</span>
              </button>
              <button type="button" className={tab === 'assets' ? 'on' : ''} onClick={() => setTab('assets')}>
                素材包
              </button>
              <button type="button" className={tab === 'audit' ? 'on' : ''} onClick={() => setTab('audit')}>
                体检
                {readyScore !== null && (
                  <span className="cnt" style={{
                    color: readyScore >= 80 ? 'var(--green-ink)' : 'var(--orange-ink)',
                  }}>{readyScore}</span>
                )}
              </button>
              <button type="button" className={tab === 'offers' ? 'on' : ''} onClick={() => setTab('offers')}>
                货源<span className="cnt">{offersCount}</span>
              </button>
              <button type="button" className={tab === 'rules' ? 'on' : ''} onClick={() => setTab('rules')}>参数覆盖</button>
              <span className="ink" style={{ left: ink.left, width: ink.width }} />
            </div>

            {/* ── 基本信息（原型 .kv 键值网格） ── */}
            {planMode && !activeDraft && (
              <div className="scroller">
                <div className="empty" style={{ padding: '48px 20px' }}>
                  <b>方案加载中…</b>
                  <div>如果一直停在这里，说明这个方案已被删除</div>
                </div>
              </div>
            )}
            {tab === 'info' && (
              <div className="scroller">
                <div style={{ maxWidth: 1080, margin: '0 auto' }}>
                  <div className="card">
                    <div className="card-bd">
                      <div className="kv">
                        <div>
                          <div className="kv-row">
                            <div className="k">标题文案</div>
                            <div className="v">
                              <EditableText
                                value={editingPlan ? activeDraft.title : p.work_title}
                                placeholder={editingPlan ? `写「${activeDraft.platform_label}」的标题` : '点击编辑标题文案'}
                                onSave={(v) => saveInfoField('title', v)}
                              />
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">原始标题</div>
                            <div className="v"><div className="static" style={{ color: 'var(--label-2)' }}>{p.source_title || '-'}</div></div>
                          </div>
                          <div className="kv-row">
                            <div className="k">描述文案</div>
                            <div className="v">
                              <EditableText
                                value={editingPlan ? activeDraft.description : p.work_description}
                                placeholder={editingPlan ? `写「${activeDraft.platform_label}」的描述` : '点击编辑描述文案'}
                                onSave={(v) => saveInfoField('description', v)}
                              />
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">分类</div>
                            <div className="v">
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
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">状态</div>
                            <div className="v">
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
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">SKU 数</div>
                            <div className="v">
                              <div className="static num">
                                {skus.length}
                                {p.sku_status_summary && (
                                  <span style={{ color: p.sku_status_summary.listed > 0 ? 'var(--green-ink)' : 'var(--label-3)', fontSize: 11.5 }}>
                                    （已上架 {p.sku_status_summary.listed}）
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">运费</div>
                            <div className="v">
                              <div className="static">
                                <EditablePrice
                                  cents={p.source_shipping_fee_cents}
                                  placeholder="未设置"
                                  onSave={(cents) => patchProduct.mutate(
                                    { id: p.id, data: { source_shipping_fee_cents: cents ?? 0 } },
                                    { onSuccess: () => message.success('运费已更新'), onError: (e) => message.error(e.message) },
                                  )}
                                />
                              </div>
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">重量</div>
                            <div className="v"><div className="static">{p.source_weight || '-'}</div></div>
                          </div>
                          <div className="kv-row">
                            <div className="k">备注</div>
                            <div className="v">
                              <EditableText
                                value={p.notes}
                                placeholder="点击编辑备注"
                                onSave={(v) => saveInfoField('note', v)}
                              />
                            </div>
                          </div>
                          {p.source_attributes && (
                            <div className="kv-row" style={{ borderBottom: 0 }}>
                              <div className="k">原始属性</div>
                              <div className="v">
                                <div className="attr">
                                  {Object.entries(p.source_attributes).map(([k, v]) => (
                                    <span className="tag" key={k}>{k}：{v}</span>
                                  ))}
                                </div>
                              </div>
                            </div>
                          )}
                        </div>
                        <div>
                          <div className="kv-row">
                            <div className="k">供应商</div>
                            <div className="v"><div className="static">{p.supplier?.shop_name || p.supplier?.company_name || '-'}</div></div>
                          </div>
                          <div className="kv-row">
                            <div className="k">销量</div>
                            <div className="v"><div className="static num">{p.sales_text || '无'}</div></div>
                          </div>
                          <div className="kv-row">
                            <div className="k">货源价区间</div>
                            <div className="v">
                              <div className="static num">
                                {p.price_range.source.min != null ? `${fmt(p.price_range.source.min)} ~ ${fmt(p.price_range.source.max)}` : '-'}
                              </div>
                            </div>
                          </div>
                          <div className="kv-row">
                            <div className="k">起订量</div>
                            <div className="v"><div className="static num">{p.source_min_order_quantity ?? '-'}</div></div>
                          </div>
                          <div className="kv-row" style={{ borderBottom: 0 }}>
                            <div className="k">1688 链接</div>
                            <div className="v">
                              <div className="static">
                                {p.source_url ? <a href={p.source_url} target="_blank" rel="noreferrer">{p.source_url}</a> : '-'}
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* 方案专属设置（规格文案映射 / 默认价与库存）只在这里出现 */}
                      {editingPlan && activeDraft && plans && (
                        <PlanExtrasCard productId={p.id} draft={activeDraft}
                          plans={plans} settings={settings} audit={textAudit} />
                      )}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* ── 商品属性（v0.2.5，1688「商品属性」模块；高亮卖点 + 键值表） ── */}
            {tab === 'attrs' && (
              <div className="scroller" style={paneScroll}>
                <div style={{ maxWidth: 1080, margin: '0 auto' }}>
                  {!(p.attr_table?.items?.length || p.attr_table?.highlights?.length) ? (
                    <div className="card">
                      <div className="empty">
                        <b>还没有采集到商品属性</b>
                        {p.source_platform === '1688'
                          ? '点右上角「重采」重新采集一次这个商品即可'
                          : '商品属性来自 1688 的商品属性模块，海外商品没有这项'}
                      </div>
                    </div>
                  ) : (
                    <>
                      {!!p.attr_table?.highlights?.length && (
                        <div className="card" style={{ marginBottom: 12 }}>
                          <div className="card-bd" style={{ padding: '14px 18px' }}>
                            <div className="rowflex" style={{ flexWrap: 'wrap', gap: '14px 40px' }}>
                              {p.attr_table.highlights.map((h, i) => (
                                <div key={i} style={{ minWidth: 140 }}>
                                  <div style={{ fontSize: 11.5, color: 'var(--label-3)' }}>{h.name}</div>
                                  <div style={{ fontSize: 13.5, fontWeight: 600, marginTop: 3 }}>{h.value}</div>
                                </div>
                              ))}
                            </div>
                          </div>
                        </div>
                      )}
                      {!!p.attr_table?.items?.length && (
                        <div className="card">
                          <div className="tbl-wrap">
                            <table className="tbl auto">
                              <tbody>
                                {p.attr_table.items.map((it, i) => (
                                  <tr key={i}>
                                    <td style={{ width: 150, color: 'var(--label-2)' }}>{it.name}</td>
                                    <td style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{it.value}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </div>
              </div>
            )}

            {/* ── 包装信息（v0.2.5，1688「包装信息 → 商品件重尺」表；列名原样展示） ── */}
            {tab === 'packaging' && (
              <div className="scroller" style={paneScroll}>
                <div style={{ maxWidth: 1080, margin: '0 auto' }}>
                  {!p.packaging?.rows?.length ? (
                    <div className="card">
                      <div className="empty">
                        <b>还没有采集到包装信息</b>
                        {p.source_platform === '1688'
                          ? '点右上角「重采」重新采集一次这个商品即可'
                          : '包装信息来自 1688 的包装信息模块，海外商品没有这项'}
                      </div>
                    </div>
                  ) : (
                    <div className="card">
                      <div className="card-hd">
                        <b>商品件重尺</b>
                        <span style={{ fontSize: 11.5, color: 'var(--label-3)', marginLeft: 8 }}>
                          来源：1688「包装信息」（长宽高单位 cm，重量单位 g）
                        </span>
                      </div>
                      <div className="tbl-wrap">
                        <table className="tbl auto">
                          <thead>
                            <tr>
                              {(p.packaging.headers?.length
                                ? p.packaging.headers
                                : p.packaging.rows[0].map((_, i) => `列 ${i + 1}`)
                              ).map((h, i) => (
                                <th key={i} className={i ? 'right' : undefined}
                                  style={i === 0 ? { paddingLeft: 18 } : undefined}>{h}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {p.packaging.rows.map((row, ri) => (
                              <tr key={ri}>
                                {row.map((cell, ci) => (
                                  <td key={ci} className={ci ? 'right num-cell' : 'strong'}
                                    style={ci === 0 ? { paddingLeft: 18 } : undefined}>
                                    {cell || '-'}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ── SKU 与定价：基础素材与平台方案**共用这同一张表格** ──
                （平台方案就是底座的整套副本，编辑能力完全一致；只是数据与写接口不同） */}
            {tab === 'skus' && (
              <div className="scroller tight">
                <div className="toolbar">
                  <button type="button" className="btn sm tinted" onClick={() => setAddSkuOpen(true)}>
                    <PlusOutlined style={{ fontSize: 11 }} /> {editingPlan ? '新增规格' : '新增 SKU'}
                  </button>
                  {editingPlan && (
                    <Tooltip title="把基础素材后来新增的规格补进本方案；方案里已改过的行一个字都不会动">
                      <button
                        type="button"
                        className="btn sm"
                        onClick={() => planSkuMut.syncFromBase.mutate(undefined, {
                          onSuccess: (r) => message.success(r.added_skus > 0
                            ? `已从基础素材同步：新增 ${r.added_skus} 个规格${r.filled_images ? `，补了 ${r.filled_images} 张规格图` : ''}`
                            : '基础素材没有新增规格（方案里已是最新）'),
                          onError: (e: Error) => message.error(e.message),
                        })}
                      >
                        <SyncOutlined /> 从基础素材同步
                      </button>
                    </Tooltip>
                  )}
                  <div className="div" />
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => { setBulkStockValue(skus[0]?.source_stock ?? null); setBulkStockOpen(true) }}
                  >
                    同步库存到所有规格
                  </button>
                  <Popconfirm
                    title={`把全部 ${skus.length} 个款式设为已上架？`}
                    onConfirm={() => bulkSetStatus('listed')}
                    disabled={!skus.length}
                  >
                    <button type="button" className="btn sm tinted" disabled={!skus.length}>全部上架</button>
                  </Popconfirm>
                  <Popconfirm
                    title={`把全部 ${skus.length} 个款式下架？`}
                    onConfirm={() => bulkSetStatus('unlisted')}
                    disabled={!skus.length}
                  >
                    <button type="button" className="btn sm" disabled={!skus.length}>全部下架</button>
                  </Popconfirm>
                  {selectedSkuIds.length > 0 && (
                    <>
                      <div className="div" />
                      <button type="button" className="btn sm tinted" onClick={() => bulkSetStatus('listed', selectedSkuIds)}>
                        上架选中（{selectedSkuIds.length}）
                      </button>
                      <button type="button" className="btn sm" onClick={() => bulkSetStatus('unlisted', selectedSkuIds)}>
                        下架选中（{selectedSkuIds.length}）
                      </button>
                      <Popconfirm
                        title={editingPlan
                          ? `把选中的 ${selectedSkuIds.length} 个规格从本方案移出？`
                          : `删除选中的 ${selectedSkuIds.length} 个 SKU？`}
                        description={editingPlan
                          ? '只是这个平台不上这些规格；基础素材与其他平台不受影响'
                          : '删除后不可恢复（货源价/库存等数据将一并清除）'}
                        onConfirm={() => removeSkuRows(selectedSkuIds)}
                      >
                        <button type="button" className="btn sm danger-ghost">删除选中（{selectedSkuIds.length}）</button>
                      </Popconfirm>
                    </>
                  )}
                  <div className="grow" />
                  <button
                    type="button"
                    className="btn sm"
                    disabled={downloadSkuImages.isPending}
                    onClick={() => downloadSkuImages.mutate(p.id, {
                      onSuccess: (r) => message.success(r.downloaded ? `已下载 ${r.downloaded} 张规格图` : '没有需要下载的规格图'),
                      onError: (e) => message.error(e.message),
                    })}
                  >
                    {downloadSkuImages.isPending ? '下载中…' : '补下载规格图'}
                  </button>
                </div>

                {/* 成本加成率滑块（影响建议价试算） */}
                <div className="tool-row2">
                  <Tooltip title="成本加成率 = 利润 ÷ 总成本。100% 表示利润等于成本（售价约为成本的 2 倍）；300% 表示利润是成本的 3 倍。拖动滑块或在右侧输入 0~10000% 的精确值，整列建议价实时重算。">
                    <span style={{ fontSize: 11.5, color: 'var(--label-3)', whiteSpace: 'nowrap' }}>成本加成率</span>
                  </Tooltip>
                  <Slider
                    style={{ flex: 1, minWidth: 180, margin: '0 4px' }}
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
                  <button
                    type="button"
                    className="btn sm ghost"
                    onClick={() => setSuggestMargin(null)}
                  >
                    恢复默认{defaultMarginPct}%
                  </button>
                </div>

                {selectedGroup && (
                  <div className="group-bar" style={{ margin: '10px 16px 0' }}>
                    <span>
                      已选颜色「<b>{selectedGroup.name}</b>」（{selectedGroup.skus.length} 款，已上架{' '}
                      {selectedGroup.skus.filter((s) => s.manual_sale_status === 'listed').length}）
                    </span>
                    <button
                      type="button"
                      className="btn sm tinted"
                      onClick={() => bulkSetStatus('listed', selectedGroup.skus.map((s) => s.id), selectedGroup.name)}
                    >
                      整组上架
                    </button>
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() => bulkSetStatus('unlisted', selectedGroup.skus.map((s) => s.id), selectedGroup.name)}
                    >
                      整组下架
                    </button>
                    <button type="button" className="btn sm ghost" onClick={() => setMatrixFilter(null)}>取消筛选</button>
                  </div>
                )}

                {/* 矩阵型规格（颜色×尺寸）分组条：点击只看该颜色的规格行 */}
                {skuGroups && skus.length > 0 && (
                  <div className="matrix-bar" style={{ margin: '10px 16px 0' }}>
                    <span style={{ fontSize: 11.5, color: 'var(--label-3)', whiteSpace: 'nowrap' }}>{d1Name}</span>
                    {groupChip(null)}
                    {skuGroups.map((g) => groupChip(g))}
                    <div className="grow" style={{ flex: 1 }} />
                    <Switch size="small" checked={groupedView} onChange={setGroupedView} />
                    <Tooltip title="开启：按颜色分组显示（表格中颜色整组合并，推荐）；关闭：恢复一单一行的平铺表格">
                      <span style={{ fontSize: 11.5, color: 'var(--label-3)', whiteSpace: 'nowrap', cursor: 'default' }}>分组显示</span>
                    </Tooltip>
                  </div>
                )}

                <div className="tbl-wrap fill">
                  <table className="tbl" style={{ width: tableWidth }}>
                    <colgroup>
                      {tableColumns.map((c) => <col key={c.key} style={{ width: c.width }} />)}
                    </colgroup>
                    <thead>
                      <tr>
                        {tableColumns.map((c) => {
                          const cls: string[] = []
                          const style: React.CSSProperties = {}
                          if (c.align === 'right') cls.push('r')
                          if (c.align === 'center') cls.push('c')
                          if (c.cls) cls.push(...c.cls.split(' '))
                          if (c.stick === 'left') { cls.push('stick'); style.left = 0 }
                          else if (c.stick === 'last') { cls.push('stick', 'last'); style.left = SKU_LEFT_CODE }
                          else if (c.stick === 'right') { cls.push('stick-r', 'first'); style.right = 0 }
                          return <th key={c.key} className={cls.join(' ') || undefined} style={Object.keys(style).length ? style : undefined}>{c.title}</th>
                        })}
                      </tr>
                    </thead>
                    <tbody>
                      {displaySkus.map((s) => {
                        const groupSpan = matrixMode ? (rowSpanMap.get(s.id) ?? 1) : undefined
                        const isGroupHead = matrixMode ? groupSpan !== 0 : true
                        return (
                          <tr key={s.id} className={selectedSkuIds.includes(s.id) ? 'open' : ''}>
                            {tableColumns.map((c) => {
                              if (c.key === 'matrix_dim1' && !isGroupHead) return null
                              const cls: string[] = []
                              const style: React.CSSProperties = {}
                              if (c.align === 'right') cls.push('right')
                              if (c.align === 'center') cls.push('center')
                              if (c.cls) cls.push(...c.cls.split(' '))
                              if (c.stick === 'left') { cls.push('stick'); style.left = 0 }
                              else if (c.stick === 'last') { cls.push('stick', 'last'); style.left = SKU_LEFT_CODE }
                              else if (c.stick === 'right') { cls.push('stick-r', 'first'); style.right = 0 }
                              return (
                                <td
                                  key={c.key}
                                  className={cls.join(' ') || undefined}
                                  style={Object.keys(style).length ? style : undefined}
                                  rowSpan={c.key === 'matrix_dim1' ? groupSpan : undefined}
                                >
                                  {c.render(s)}
                                </td>
                              )
                            })}
                          </tr>
                        )
                      })}
                      {!displaySkus.length && (
                        <tr><td colSpan={tableColumns.length}><div className="empty"><b>暂无 SKU</b>点「新增 SKU」逐字段添加</div></td></tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* ── 图片（基础素材）/ 图片组（平台方案） ── */}
            {tab === 'images' && (
              <div className="scroller" style={paneScroll}>
                <div style={{ maxWidth: 1240, margin: '0 auto' }}>
                  {(editingPlan ? planVideoUrl : (p.local_video_url || p.source_video_url)) && (
                    <div className="card">
                      <div className="card-hd">
                        <div>
                          <h3>商品视频</h3>
                          <div className="sub">来自 1688 详情页的原视频</div>
                        </div>
                        <div className="sp">
                          <Upload
                            showUploadList={false}
                            accept="video/*"
                            customRequest={({ file }) => (editingPlan
                              ? planSkuMut.replaceVideo.mutate(file as File, {
                                  onSuccess: () => message.success('已替换本方案视频'),
                                  onError: (e: Error) => message.error(e.message) })
                              : replaceVideo.mutate(
                                { productId: p.id, file: file as File },
                                { onSuccess: () => message.success('视频已替换为本地文件'),
                                  onError: (e) => message.error(e.message) }))}
                          >
                            <button type="button" className="btn sm">
                              <SyncOutlined style={{ fontSize: 11 }} /> 本地替换视频
                            </button>
                          </Upload>
                        </div>
                      </div>
                      <div className="card-bd">
                        <video
                          src={p.local_video_url ?? (p.source_video_url ?? undefined)}
                          controls
                          style={{ maxWidth: 360, width: '100%', borderRadius: 10, background: '#000', display: 'block' }}
                        />
                        {p.source_video_url && (
                          <div style={{ marginTop: 8 }}>
                            <a href={p.source_video_url} target="_blank" rel="noreferrer">原始视频链接</a>
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  <div className="card">
                    <div className="card-hd">
                      <div>
                        <h3>图片</h3>
                        <div className="sub">主图 {mainImages.length} 张 · 详情图 {detailImages.length} 张</div>
                      </div>
                      <div className="sp">
                        <Upload
                          showUploadList={false}
                          accept="image/*"
                          customRequest={({ file }) => addImageRow(file as File, 'main')}
                        >
                          <button type="button" className="btn sm">＋ 添加主图</button>
                        </Upload>
                        <Upload
                          showUploadList={false}
                          accept="image/*"
                          customRequest={({ file }) => addImageRow(file as File, 'detail')}
                        >
                          <button type="button" className="btn sm tinted">＋ 添加详情图</button>
                        </Upload>
                        <button
                          type="button"
                          className="btn sm"
                          disabled={downloadSourceImages.isPending}
                          onClick={() => downloadSourceImages.mutate(p.id, {
                            onSuccess: (r) => message.success(r.downloaded ? `已补下载 ${r.downloaded} 张图片` : '没有需要补下载的图片'),
                            onError: (e) => message.error(e.message),
                          })}
                        >
                          {downloadSourceImages.isPending ? '下载中…' : '补下载缺失图片'}
                        </button>
                        <button
                          type="button"
                          className="btn sm"
                          onClick={() => { window.open(`/api/products/${p.id}/images/export`, '_blank') }}
                        >
                          全部导出到本地
                        </button>
                      </div>
                    </div>
                    <div className="card-bd">
                      <div className="sect-t">主图 · {mainImages.length}</div>
                      {mainImages.length ? (
                        <Image.PreviewGroup>
                          <div className="gal">
                            {mainImages.map((img) => (
                              <figure className="cell" key={img.id}>
                                <div className="img-card" style={{ width: '100%', height: 104 }}>
                                  <Image src={img.url!} width="100%" height={104} style={{ objectFit: 'cover' }} />
                                  <Upload
                                    showUploadList={false}
                                    accept="image/*"
                                    customRequest={({ file }) => replaceImageRow(img.id, file as File, 'main')}
                                  >
                                    <button type="button" className="img-card-replace" title="本地图片替换">
                                      <SyncOutlined style={{ fontSize: 12 }} />
                                    </button>
                                  </Upload>
                                  <button
                                    type="button"
                                    className="img-card-del"
                                    title="删除"
                                    onClick={() => removeImageRow(img.id)}
                                  >
                                    <DeleteOutlined style={{ fontSize: 12, color: 'var(--red-ink)' }} />
                                  </button>
                                </div>
                                <div className="cap">主图 {img.sort_order}</div>
                              </figure>
                            ))}
                          </div>
                        </Image.PreviewGroup>
                      ) : <div className="empty" style={{ padding: '28px 20px' }}>无主图</div>}

                      <div className="divider" />
                      <div className="sect-t">详情图 · {detailImages.length}</div>
                      {detailImages.length ? (
                        <Image.PreviewGroup>
                          <div className="gal">
                            {detailImages.map((img) => (
                              <figure className="cell" key={img.id}>
                                <div className="img-card" style={{ width: '100%', height: 104 }}>
                                  <Image src={img.url!} width="100%" height={104} style={{ objectFit: 'cover' }} />
                                  <Upload
                                    showUploadList={false}
                                    accept="image/*"
                                    customRequest={({ file }) => replaceImageRow(img.id, file as File, 'detail')}
                                  >
                                    <button type="button" className="img-card-replace" title="本地图片替换">
                                      <SyncOutlined style={{ fontSize: 12 }} />
                                    </button>
                                  </Upload>
                                  <button
                                    type="button"
                                    className="img-card-del"
                                    title="删除"
                                    onClick={() => removeImageRow(img.id)}
                                  >
                                    <DeleteOutlined style={{ fontSize: 12, color: 'var(--red-ink)' }} />
                                  </button>
                                </div>
                                <div className="cap">{String(img.sort_order).padStart(2, '0')}</div>
                              </figure>
                            ))}
                          </div>
                        </Image.PreviewGroup>
                      ) : <div className="empty" style={{ padding: '28px 20px' }}>无详情图</div>}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* ── 素材包（导出 / 批量传回 / 清空上传，V2.1 §7） ── */}
            {tab === 'assets' && plans && (
              <AssetPackagePane product={p} plans={plans} draft={activeDraft} />
            )}

            {/* ── 体检（就绪度 / 图片体检 / 文案合规，V2.1 F10/F16/F17） ── */}
            {tab === 'audit' && (
              <AuditPane product={p} draft={activeDraft} />
            )}

            {/* ── 货源（备选货源管理，V2.1 §8） ── */}
            {tab === 'offers' && (
              <OffersPane product={p} />
            )}

            {/* ── 参数覆盖 ── */}
            {tab === 'rules' && (
              <div className="scroller" style={paneScroll}>
                <div style={{ maxWidth: 1080, margin: '0 auto' }}>
                  <div className="card">
                    <div className="card-bd" style={{ padding: '14px 18px' }}>
                      <div className="rowflex">
                        <span className="pill blue no-dot">以下为全局规则在当前商品的覆盖值</span>
                        <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>清除后恢复继承全局设置</span>
                      </div>
                    </div>
                  </div>
                  {p.effective_rules
                    ? <RuleOverrides productId={p.id} rules={p.effective_rules} />
                    : <div className="card"><div className="empty"><b>无规则数据</b></div></div>}
                </div>
              </div>
            )}
          </div>
        </>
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
          <div style={{ marginBottom: 6, fontWeight: 600, fontSize: 12.5 }}>
            规格 <span style={{ color: 'var(--label-3)', fontWeight: 400 }}>（名称：值，可加多行，如 颜色：红 / 尺码：M）</span>
          </div>
          {newSpecFields.map((f, i) => (
            <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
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
                <button
                  type="button"
                  className="btn sm ghost"
                  onClick={() => setNewSpecFields((arr) => arr.filter((_, j) => j !== i))}
                >
                  <DeleteOutlined style={{ fontSize: 11 }} />
                </button>
              )}
            </div>
          ))}
          <button
            type="button"
            className="btn sm"
            style={{ marginBottom: 12 }}
            onClick={() => setNewSpecFields((arr) => [...arr, { name: '', value: '' }])}
          >
            <PlusOutlined style={{ fontSize: 11 }} /> 添加规格行
          </button>

          {/* 规格图 */}
          <div style={{ marginBottom: 12 }}>
            <div style={{ marginBottom: 4, fontWeight: 600, fontSize: 12.5 }}>
              规格图 <span style={{ color: 'var(--label-3)', fontWeight: 400 }}>（可选，与表格"规格图"列对应）</span>
            </div>
            <Upload
              showUploadList={false}
              accept="image/*"
              maxCount={1}
              beforeUpload={(file) => { setNewSpecImage(file); return false }}
              onRemove={() => setNewSpecImage(null)}
              fileList={newSpecImage ? [{ uid: 'x', name: newSpecImage.name, status: 'done' }] : []}
            >
              <button type="button" className="btn sm">
                <PlusOutlined style={{ fontSize: 11 }} /> 选择规格图
              </button>
            </Upload>
          </div>

          {/* 库存 / 货源价 / 定价（与表格列一一对应） */}
          <div className="grid3">
            <div className="fld">
              <label>库存</label>
              <InputNumber min={0} precision={0} style={{ width: '100%' }} value={newStock ?? undefined}
                onChange={(v) => setNewStock(v ?? null)} placeholder="可留空（未知）" />
            </div>
            <div className="fld">
              <label>货源价（{symbol}）</label>
              <InputNumber min={0} step={0.1} precision={2} style={{ width: '100%' }} value={newSourcePrice ?? undefined}
                onChange={(v) => setNewSourcePrice(v ?? null)} placeholder="如 5.80" />
            </div>
            <div className="fld">
              <label>定价（{symbol}）</label>
              <InputNumber min={0} step={0.1} precision={2} style={{ width: '100%' }} value={newPrice ?? undefined}
                onChange={(v) => setNewPrice(v ?? null)} placeholder="可留空" />
            </div>
          </div>
          <div style={{ marginTop: 10, color: 'var(--label-3)', fontSize: 11.5 }}>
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
          saveBulkStock(bulkStockValue)
          setBulkStockOpen(false)
        }}
        okText="确认同步"
        cancelText="取消"
        confirmLoading={bulkStock.isPending || planSkuMut.bulkStock.isPending}
      >
        <p style={{ color: 'var(--label-3)', marginTop: 8, fontSize: 12.5 }}>
          将把{editingPlan ? `「${activeDraft?.platform_label}」方案` : '本商品'}里全部 {skus.length}
          {' '}个规格的库存统一设为下面的数量（留空 = 全部置为未知）。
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
