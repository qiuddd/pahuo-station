import { useEffect, useMemo, useRef, useState } from 'react'
import {
  App, Button, Checkbox, Input, InputNumber, Modal, Popconfirm, Select,
  Tooltip,
} from 'antd'
import {
  CaretRightOutlined, DeleteOutlined, DownloadOutlined, InboxOutlined,
  PlusOutlined, SearchOutlined, SlidersOutlined, SyncOutlined, TableOutlined,
  TranslationOutlined,
} from '@ant-design/icons'
import {
  useAutoPrice, useBulkUpdate, useCategories, useDeleteProduct, useOverview,
  usePatchProduct, usePickFolder, usePlatformTemplates, useProducts,
  useRefreshStatus, useSettings,
  type ProductFilters,
} from '../api/hooks'
import {
  useBatchCreatePlans, useBatchDeletePlans, useCopyAssetPackageBatch,
  useDeletePlanRow, useImportAssetPackageBatch, useLocalizePlans,
  useSourceMutations,
} from '../api/planHooks'
import type { DraftSku, Product, Sku } from '../api/types'
import { SALE_STATUS_LABELS } from '../api/types'
import HoverScroll from '../components/HoverScroll'
import PlanRulesModal from '../components/PlanRulesModal'
import { ReadyPill } from '../components/Readiness'
import { StockTag } from '../components/StatusTag'
import { fmtMargin, marginColor, marginTone, readyTone } from '../utils/format'
import { useCurrency } from '../utils/currency'
import ProductDetailDrawer from './ProductDetailDrawer'

/** 行：父行（商品汇总，默认每个货号就一行）+ 子行（展开后每个 SKU 一行） */
interface Row {
  key: string
  kind: 'parent' | 'child'
  product: Product
  sku: (Sku & Partial<DraftSku>) | null
  /** 该商品最后一个子行（组末，收边更重一档） */
  isLastChild?: boolean
}

const SORT_OPTIONS = [
  { value: 'created_desc', label: '创建时间 ↓' },
  { value: 'created_asc', label: '创建时间 ↑' },
  { value: 'source_price_desc', label: '货源价 ↓' },
  { value: 'source_price_asc', label: '货源价 ↑' },
  { value: 'list_price_desc', label: '定价 ↓' },
  { value: 'list_price_asc', label: '定价 ↑' },
  { value: 'profit_desc', label: '利润 ↓' },
  { value: 'profit_asc', label: '利润 ↑' },
  { value: 'margin_desc', label: '利润率 ↓' },
  { value: 'margin_asc', label: '利润率 ↑' },
  { value: 'stock_desc', label: '库存 ↓' },
  { value: 'stock_asc', label: '库存 ↑' },
]

/**
 * 每页条数按**屏幕高度**自适应（2026-09-18 用户口径：不要再固定 13 条）。
 * 父行 56px、表头约 40px；底部工具栏与分页器预留 ~150px。
 */
const ROW_H = 56
const MIN_PAGE = 6
const MAX_PAGE = 60
function pageSizeForHeight() {
  const h = typeof window === 'undefined' ? 900 : window.innerHeight
  const usable = h - 40 - 150          // 表头 + 顶部/底部分页与工具栏
  return Math.min(MAX_PAGE, Math.max(MIN_PAGE, Math.floor(usable / ROW_H)))
}

/** 列宽（px）：前 3 列冻结在左、操作列冻结在右，宽度和即表格宽度。
 *  取值对齐原型（34 / 52 / 98 / 184…），本项目多出的列按内容给最小可用宽度。 */
const W = {
  sel: 34, img: 52, code: 108, title: 176, cat: 100, status: 116, supplier: 112, src: 64,
  sku: 190, stock: 74, sales: 74, source: 84, freight: 78, list: 84, landed: 80, discount: 72,
  cost: 84, costItem: 72, profit: 84, margin: 78, suggest: 88, below: 70,
  ready: 76,      // V2.1：就绪度（当前选中平台的分数）
  act: 152,
}
/** 冻结列的 left 偏移 = 前面所有列宽之和（规范坑 #5：表头与表体必须一致） */
const LEFT_IMG = W.sel
const LEFT_CODE = W.sel + W.img

type Col = {
  key: string
  title: React.ReactNode
  width: number
  /** 列组语义：grp=分组竖线，calc=系统计算列蒙版，acc=需人工填写列蒙版 */
  cls?: string
  align?: 'right' | 'center'
  stick?: 'left' | 'last' | 'right'
  render: (row: Row) => React.ReactNode
}

/** 一组金额的范围文案：全相等就只显示一个值 */
function rangeText(vals: (number | null)[], fmtFn: (c: number) => string): string | null {
  const list = vals.filter((v): v is number => v != null)
  if (!list.length) return null
  const min = Math.min(...list)
  const max = Math.max(...list)
  return min === max ? fmtFn(min) : `${fmtFn(min)} – ${fmtFn(max)}`
}

interface Props {
  /** 库类型：domestic=国内(1688) 默认；overseas=海外(amazon 等) */
  library?: 'domestic' | 'overseas'
}

export default function ProductLibrary({ library = 'domestic' }: Props) {
  const { message, modal } = App.useApp()
  const { currency, setCurrency, fmt } = useCurrency()

  const [pageSize, setPageSize] = useState(() => pageSizeForHeight())
  const [filters, setFilters] = useState<ProductFilters>({ sort: 'created_desc', page: 1, page_size: pageSizeForHeight(), library })
  /** V2.1：就绪度列与「只看未就绪」筛选都按这个平台算；初值取设置页的默认平台 */
  /** 当前方案：'base'=底座素材（默认），或某个平台码 —— 决定整张表显示哪一套数据 */
  const [activePlatform, setActivePlatform] = useState<string>('base')
  const { data: settings } = useSettings()
  const { data: templates } = usePlatformTemplates()
  // 概览数字跟随当前方案（与「点进去筛出来的条数」同一口径）
  const { data: overview } = useOverview(
    library, activePlatform === 'base' ? undefined : activePlatform)
  const batchCreatePlans = useBatchCreatePlans()
  const sourceMut = useSourceMutations()
  const { data: refreshStatus } = useRefreshStatus()
  useEffect(() => {
    setFilters((f) => ({
      ...f, page: 1,
      platform: activePlatform === 'base' ? undefined : activePlatform,
    }))
    setOverrideOpen(false)   // 换方案 = 换覆盖作用域，弹窗直接关掉重开
  }, [activePlatform])
  /** 本库**实际建过**方案的平台（v0.2.3 用户口径：方案全部由用户自己新建，
   *  一个都没建时顶部不显示「当前方案」切换条，进来只看到 1688 原方案） */
  const planPlatforms = useMemo(() => overview?.plan_platforms ?? [], [overview])
  /** 当前方案的名字：删除按钮与提示里要说清「删的是哪个方案」 */
  const activePlanLabel = planPlatforms.find((p) => p.platform === activePlatform)?.label
    ?? templates?.find((t) => t.code === activePlatform)?.label
    ?? activePlatform
  useEffect(() => {
    // 选中的方案被删掉后自动回到底座，避免整表停在「未建该方案」的空视图。
    // 必须等概览数据到位再判断：概览按当前方案取数，切换方案的瞬间 overview 会是空的
    // （react-query 新 key 还没回来），拿空列表判断会把刚切过去的方案立刻弹回底座。
    if (!overview) return
    if (activePlatform !== 'base'
        && !overview.plan_platforms.some((p) => p.platform === activePlatform)) {
      setActivePlatform('base')
    }
  }, [overview, activePlatform])
  /** 新建方案弹窗：选预设平台，或自己起一个方案名 */
  const [createOpen, setCreateOpen] = useState(false)
  const [presetCode, setPresetCode] = useState<string | null>(null)
  const [customName, setCustomName] = useState('')
  const [searchText, setSearchText] = useState('')
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])
  const [drawerId, setDrawerId] = useState<number | null>(null)
  const [autoPriceOpen, setAutoPriceOpen] = useState(false)
  /** 参数覆盖弹窗（v0.2.9：编辑当前方案那一套规则，作用到该方案下全部商品） */
  const [overrideOpen, setOverrideOpen] = useState(false)
  /** 一键翻译（v0.2.12 单按钮口径）：标题/描述/规格走 AI 改写，属性/包装走 gtx 直译，
   *  模式按方案平台自动推导，不再弹三选 */
  /** 批量导出/传回素材（v0.2.12）：当前视图全部商品按「货号-平台」子目录整包复制/归位 */
  const [assetExportOpen, setAssetExportOpen] = useState(false)
  const [assetExportRoot, setAssetExportRoot] = useState('')
  const [assetExportVideo, setAssetExportVideo] = useState(false)
  const [assetImportOpen, setAssetImportOpen] = useState(false)
  const [assetImportRoot, setAssetImportRoot] = useState('')
  const [autoMargin, setAutoMargin] = useState<number | null>(null)
  const [costDetailOpen, setCostDetailOpen] = useState(false)
  /** 已展开全部 SKU 的商品 id（规格多的商品默认只展开前几行，免得把别的商品挤出屏幕） */
  const [expandedProducts, setExpandedProducts] = useState<Set<number>>(new Set())
  const wrapRef = useRef<HTMLDivElement>(null)
  /** 表格可视宽度（宽度自适应：容器更宽时把富余给「商品标题」列，而不是右侧留白） */
  const [wrapWidth, setWrapWidth] = useState(0)

  // 屏幕高度变化 → 重算每页条数；宽度变化 → 重算表格宽度
  useEffect(() => {
    const onResize = () => {
      const next = pageSizeForHeight()
      setPageSize((cur) => {
        if (cur === next) return cur
        setFilters((f) => ({ ...f, page: 1, page_size: next }))
        return next
      })
      if (wrapRef.current) setWrapWidth(wrapRef.current.clientWidth)
    }
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  const { data, isLoading, isFetching } = useProducts(filters)
  const { data: categories } = useCategories()
  const patchProduct = usePatchProduct()
  const deleteProduct = useDeleteProduct()
  const bulkUpdate = useBulkUpdate()
  const batchDeletePlans = useBatchDeletePlans()
  const deletePlanRow = useDeletePlanRow()
  const localizePlans = useLocalizePlans()
  const copyAssets = useCopyAssetPackageBatch()
  const importAssets = useImportAssetPackageBatch()
  const pickFolder = usePickFolder()
  const autoPrice = useAutoPrice()

  // ---------- 行数据：默认一个货号一行；点货号后的三角展开，展开就是全部规格 ----------
  const rows: Row[] = useMemo(() => {
    const out: Row[] = []
    for (const p of data?.items ?? []) {
      const skuList = p.skus
      // 父行：商品汇总（默认只显示这一行，子行按需展开）
      out.push({ key: `product-${p.id}`, kind: 'parent', product: p, sku: null })
      if (!expandedProducts.has(p.id)) continue
      skuList.forEach((sku, i) => {
        out.push({
          key: `sku-${sku.id}`,
          kind: 'child',
          product: p,
          sku,
          isLastChild: i === skuList.length - 1,
        })
      })
    }
    return out
  }, [data, expandedProducts])

  /** 每个商品当前显示的行（选择框按商品打勾） */
  const rowsOfProduct = useMemo(() => {
    const m = new Map<number, Row[]>()
    rows.forEach((r) => {
      const list = m.get(r.product.id) ?? []
      list.push(r)
      m.set(r.product.id, list)
    })
    return m
  }, [rows])

  const toggleExpand = (productId: number) => {
    setExpandedProducts((prev) => {
      const next = new Set(prev)
      if (next.has(productId)) next.delete(productId)
      else next.add(productId)
      return next
    })
  }

  const rowKeyMap = useMemo(() => new Map(rows.map((r) => [r.key as string, r])), [rows])
  const selectedProductIds = useMemo(
    () => [...new Set(selectedRowKeys.map((k) => rowKeyMap.get(String(k))?.product.id).filter((x): x is number => !!x))],
    [selectedRowKeys, rowKeyMap],
  )

  // 成本明细列（列级展开）：取首个 SKU 的成本项顺序，与全局规则一致
  // 成本明细列的数据源：从**父行的商品**里取（子行只有展开商品后才有，
  // 原来那样写会导致「点总成本展开没反应」——已修）
  const costItems = useMemo(() => {
    for (const r of rows) {
      const hit = r.product.skus?.find((s) => s.pricing.cost_items?.length)
      if (hit) return hit.pricing.cost_items
    }
    return []
  }, [rows])

  /** 选择框：一个商品一个框，勾选 = 该商品当前全部行选中 */
  const toggleProductRow = (row: Row, checked: boolean) => {
    const keys = (rowsOfProduct.get(row.product.id) ?? []).map((r) => r.key)
    setSelectedRowKeys((prev) => {
      const set = new Set(prev.map(String))
      keys.forEach((k) => (checked ? set.add(k) : set.delete(k)))
      return [...set]
    })
  }

  const doSearch = () => setFilters((f) => ({ ...f, q: searchText, page: 1 }))
  const setFilter = (patch: Partial<ProductFilters>) => setFilters((f) => ({ ...f, ...patch, page: 1 }))

  /** 运费：源运费 +（叠加）两行竖排 —— 原型里也是竖排 */
  const freightCell = (p: Product) => {
    const src = p.source_shipping_fee_cents
    const addon = p.shipping_addon_cents ?? 0
    return (
      <Tooltip title={`源运费 ${src != null ? (src / 100).toFixed(2) : '?'} + 运费叠加 ${(addon / 100).toFixed(2)}；点「详情」可编辑源运费`}>
        <span className="num-cell price-ship" style={{ display: 'inline-block', lineHeight: '17px' }}>
          {src != null ? fmt(src) : '?'}
          <div style={{ color: 'var(--label-3)' }}>+{(addon / 100).toFixed(2)}</div>
        </span>
      </Tooltip>
    )
  }

  /** 父行定价：整组都没定价才显示「未定价」，有则给最低价「起」 */
  const parentPrice = (p: Product) => {
    const priced = p.skus.map((s) => s.list_price_cents).filter((v): v is number => v != null)
    if (!priced.length) return <span className="blank">未定价</span>
    return (
      <span className="num-cell price-list">
        {fmt(Math.min(...priced))}<span style={{ color: 'var(--label-4)' }}> 起</span>
      </span>
    )
  }

  // ---------- 列定义（colgroup / thead / 每行单元格都由这里驱动，保证三处不错位） ----------
  const columns: Col[] = [
    {
      key: 'sel',
      title: (() => {
        const parents = rows.filter((r) => r.kind === 'parent')
        const checkedCount = parents.filter((r) => selectedRowKeys.includes(r.key)).length
        const all = parents.length > 0 && checkedCount === parents.length
        const some = checkedCount > 0 && !all
        return (
          <Checkbox
            checked={all}
            indeterminate={some}
            onChange={(e) => parents.forEach((r) => toggleProductRow(r, e.target.checked))}
          />
        )
      })(),
      width: W.sel,
      cls: 'colsel',
      stick: 'left',
      render: (row) => (row.kind !== 'parent' ? null : (
        <Checkbox
          checked={selectedRowKeys.includes(row.key)}
          onChange={(e) => toggleProductRow(row, e.target.checked)}
        />
      )),
    },
    {
      key: 'img',
      title: '图片',
      width: W.img,
      cls: 'colsel',
      stick: 'left',
      render: (row) => {
        const p = row.product
        const skuImg = row.sku
          ? (row.sku.spec_image_url
            || (row.sku.local_sku_image_path ? `/files/${row.sku.local_sku_image_path}` : null)
            || row.sku.source_sku_image_url)
          : null
        // 父行 38px 主图，子行 26px 规格图（原型 .thumb / .thumb.sm）
        const url = skuImg || p.main_image_url
        const cls = `thumb${row.kind === 'parent' ? '' : ' sm'}`
        if (!url) return <div className={cls} style={{ background: 'var(--fill-1)' }} />
        return (
          <div
            className={cls}
            style={row.kind === 'parent' ? { cursor: 'pointer' } : undefined}
            onClick={row.kind === 'parent' ? () => setDrawerId(p.id) : undefined}
          >
            <img src={url} alt="" loading="lazy" />
          </div>
        )
      },
    },
    {
      key: 'code',
      title: '货号',
      width: W.code,
      stick: 'last',
      render: (row) => {
        if (row.kind === 'parent') {
          const expanded = expandedProducts.has(row.product.id)
          const hasChildren = row.product.skus.length > 0
          return (
            <div className="cellwrap">
              {hasChildren && (
                <button
                  type="button"
                  className="caret-btn"
                  title={expanded ? '收起规格明细' : '展开规格明细'}
                  onClick={() => toggleExpand(row.product.id)}
                >
                  <CaretRightOutlined style={{ fontSize: 10 }} />
                </button>
              )}
              <a className="tag mono" style={{ cursor: 'pointer' }} onClick={() => setDrawerId(row.product.id)}>
                {row.product.product_code}
              </a>
            </div>
          )
        }
        return <span className="tag mono">{row.sku!.internal_sku_code}</span>
      },
    },
    {
      key: 'title',
      title: '商品标题',
      width: W.title,
      render: (row) => {
        if (row.kind === 'child') {
          // 子行显示第一个规格值（颜色名），与原型「● 粉丝色」同一位置
          const spec = row.sku!.work_spec?.length ? row.sku!.work_spec : (row.sku!.source_spec ?? [])
          return (
            <div className="cellwrap">
              <span className="dot" style={{ background: 'var(--fill-3)' }} />
              <span className="line1" style={{ color: 'var(--label-2)' }}>{spec[0]?.value || '-'}</span>
            </div>
          )
        }
        return (
          <div className="cellwrap">
            {row.product.stale_source && (
              <Tooltip title={`超过 ${overview?.stale_days ?? 15} 天没有重新采集过货源，价格可能已经变了`}>
                <span className="tag" style={{
                  background: 'var(--orange-soft)', color: 'var(--orange-ink)', flex: 'none',
                }}>陈旧</span>
              </Tooltip>
            )}
            {row.product.work_title
              ? <span className="line2">{row.product.work_title}</span>
              : <span className="line2" style={{ color: 'var(--label-4)' }}><i>未填写</i></span>}
          </div>
        )
      },
    },
    {
      key: 'cat',
      title: '分类',
      width: W.cat,
      render: (row) => {
        if (row.kind === 'child') return <span className="mute" style={{ fontSize: 11.5 }}>继承</span>
        return (
          <Select
            size="small"
            allowClear
            placeholder="未分类"
            className="cat-select"
            style={{ width: '100%' }}
            value={row.product.category?.id}
            options={(categories ?? []).map((c) => ({ value: c.id, label: `${c.name}(${c.product_count})` }))}
            onClick={(e) => e.stopPropagation()}
            onChange={(v) => patchProduct.mutate(
              { id: row.product.id, data: { category_id: v ?? 0 } },
              { onError: (e) => message.error(e.message) },
            )}
          />
        )
      },
    },
    {
      key: 'status',
      title: '状态',
      width: W.status,
      render: (row) => {
        if (row.kind === 'child') {
          // 子行是款式自己的上架状态（商品级状态在父行）
          const s = row.sku!.manual_sale_status
          const tone = s === 'listed' ? 'green' : s === 'delisted' ? 'red' : s === 'paused' ? 'orange' : 'gray'
          return <span className={`pill ${tone}`}>{SALE_STATUS_LABELS[s] || s}</span>
        }
        const summary = row.product.sku_status_summary
        return (
          <div>
            <Select
              size="small"
              className={`status-select st-${row.product.manual_sale_status}`}
              style={{ width: '100%' }}
              value={row.product.manual_sale_status}
              onClick={(e) => e.stopPropagation()}
              options={Object.entries(SALE_STATUS_LABELS)
                .filter(([k]) => k !== 'out_of_stock')
                .map(([value, label]) => ({ value, label }))}
              onChange={(v) => patchProduct.mutate(
                { id: row.product.id, data: { manual_sale_status: v } },
                { onError: (e) => message.error(e.message) },
              )}
            />
            {/* 底座模式看款式级汇总；方案模式只显示**本平台**的上架情况（避免两条挤一起） */}
            {activePlatform === 'base' && summary && summary.total > 0 && (
              <Tooltip title="已上架款式/总款式（在详情抽屉「上架」列逐款设置）">
                <div className={`listed-summary${summary.listed > 0 ? ' on' : ''}`}>
                  已上架 {summary.listed}/{summary.total} 款
                </div>
              </Tooltip>
            )}
            {activePlatform !== 'base' && (
              <Tooltip title={row.product.plan?.exists
                ? '本平台方案里已上架/全部规格（在详情抽屉里勾）'
                : '这个商品还没建该平台的方案（到工具栏点「新建方案」）'}>
                <div className={`listed-summary${(row.product.plan?.listed_count ?? 0) > 0 ? ' on' : ''}`}>
                  {row.product.plan?.exists
                    ? `本平台 ${row.product.plan.listed_count ?? 0}/${row.product.plan.total_count ?? 0} 上架`
                    : '未建该方案'}
                </div>
              </Tooltip>
            )}
          </div>
        )
      },
    },
    {
      key: 'supplier',
      title: '供应商',
      width: W.supplier,
      render: (row) => {
        if (row.kind === 'child') return <span className="mute">—</span>
        return (
          <span className="line1" style={{ color: 'var(--label-2)' }}>
            {row.product.supplier?.shop_name || row.product.supplier?.company_name || '-'}
          </span>
        )
      },
    },
    {
      key: 'src',
      title: '来源',
      width: W.src,
      render: (row) => {
        if (row.kind === 'child') return <span className="mute">—</span>
        const u = row.product.source_url
        if (!u) return <span className="mute">-</span>
        const PLATFORM_LABELS: Record<string, string> = {
          '1688': '1688', amazon: '亚马逊', ebay: 'eBay', manual: '手工',
        }
        const label = PLATFORM_LABELS[row.product.source_platform] ?? row.product.source_platform
        return (
          <Tooltip title={u}>
            <a className="tag mono" href={u} target="_blank" rel="noreferrer">{label}</a>
          </Tooltip>
        )
      },
    },
    {
      key: 'sku',
      title: 'SKU / 规格',
      width: W.sku,
      cls: 'grp',
      render: (row) => {
        if (row.kind === 'parent') {
          // 父行：规格数 + 货源价区间（原型「共 13 个规格 / ¥26.91 – ¥29.50」）
          const r = row.product.price_range.source
          const rng = r.min != null ? `${fmt(r.min)} – ${fmt(r.max ?? r.min)}` : '-'
          return (
            <div className="stack">
              <span className="num" style={{ fontSize: 12, color: 'var(--label-2)' }}>
                共 <b style={{ color: 'var(--label)' }}>{row.product.skus.length}</b> 个规格
              </span>
              <span className="num" style={{ fontSize: 11.5, color: 'var(--label-3)' }}>{rng}</span>
            </div>
          )
        }
        // 子行：规格逐字段分行（与详情页编辑口径一致），最多 4 项
        const specArr = row.sku!.work_spec?.length ? row.sku!.work_spec : (row.sku!.source_spec ?? [])
        return (
          <Tooltip title={row.sku!.spec_display}>
            <div style={{ lineHeight: '17px', color: 'var(--label-2)' }}>
              {specArr.length
                ? specArr.slice(0, 4).map((it, i) => <div key={i}>{it.value}</div>)
                : <span className="mute">-</span>}
              {specArr.length > 4 && <div style={{ color: 'var(--label-4)' }}>+{specArr.length - 4} 项…</div>}
            </div>
          </Tooltip>
        )
      },
    },
    {
      key: 'stock',
      title: '库存',
      width: W.stock,
      align: 'right',
      render: (row) => {
        if (row.kind === 'parent') return <span className="mute">—</span>
        return <StockTag status={row.sku!.stock_status} stock={row.sku!.source_stock} />
      },
    },
    {
      key: 'sales',
      title: '销量',
      width: W.sales,
      align: 'right',
      render: (row) => {
        if (row.kind === 'child') return <span className="mute">—</span>
        const t = row.product.sales_text
        return t ? (
          <Tooltip title={row.product.sales_count != null ? `约 ${row.product.sales_count.toLocaleString()} 件` : t}>
            <span className="num-cell" style={{ color: 'var(--label-2)' }}>{t}</span>
          </Tooltip>
        ) : <span className="mute">无</span>
      },
    },
    {
      key: 'source_price',
      title: '货源价',
      width: W.source,
      align: 'right',
      cls: 'grp',
      render: (row) => {
        if (row.kind === 'parent') {
          const r = row.product.price_range.source
          if (r.min == null) return <span className="mute">—</span>
          return (
            <span className="num-cell price-source">
              {fmt(r.min)}<span style={{ color: 'var(--label-4)' }}> 起</span>
            </span>
          )
        }
        const v = row.sku!.source_unit_price_cents
        return v != null ? <span className="num-cell price-source">{fmt(v)}</span> : <span className="mute">-</span>
      },
    },
    {
      key: 'shipping',
      title: '运费',
      width: W.freight,
      align: 'right',
      render: (row) => freightCell(row.product),
    },
    {
      key: 'list',
      title: '定价',
      width: W.list,
      align: 'right',
      cls: 'acc',
      render: (row) => {
        if (row.kind === 'parent') return parentPrice(row.product)
        const v = row.sku!.list_price_cents
        return v != null
          ? <span className="num-cell price-list">{fmt(v)}</span>
          : <span className="blank">未定价</span>
      },
    },
    {
      key: 'landed',
      title: '到手价',
      width: W.landed,
      align: 'right',
      render: (row) => {
        if (row.kind === 'parent') {
          const t = rangeText(row.product.skus.map((s) => s.pricing.sale_price_cents), fmt)
          return t
            ? <span className="num-cell price-final"><HoverScroll title={t}>{t}</HoverScroll></span>
            : <span className="mute">—</span>
        }
        const v = row.sku!.pricing.sale_price_cents
        return v != null ? <span className="num-cell price-final">{fmt(v)}</span> : <span className="mute">-</span>
      },
    },
    {
      key: 'discount',
      title: '优惠',
      width: W.discount,
      align: 'right',
      render: (row) => {
        if (row.kind === 'parent') {
          const t = rangeText(row.product.skus.map((s) => s.pricing.discount_total_cents), fmt)
          return t
            ? <span className="num-cell price-hint"><HoverScroll title={`-${t}`}>-{t}</HoverScroll></span>
            : <span className="blank-dash" />
        }
        const v = row.sku!.pricing.discount_total_cents
        return v ? <span className="num-cell price-hint">-{fmt(v)}</span> : <span className="blank-dash" />
      },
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
      width: W.cost,
      align: 'right',
      cls: 'grp calc',
      render: (row) => {
        if (row.kind === 'parent') {
          const t = rangeText(row.product.skus.map((s) => s.pricing.total_cost_cents), fmt)
          return t
            ? <span className="num-cell price-cost"><HoverScroll title={t}>{t}</HoverScroll></span>
            : <span className="mute">—</span>
        }
        const v = row.sku!.pricing.total_cost_cents
        return v != null ? <span className="num-cell price-cost">{fmt(v)}</span> : <span className="mute">-</span>
      },
    },
    // 成本明细展开列（规则有几项展几列，点表头或工具栏展开）
    ...(costDetailOpen ? costItems.map((c, i): Col => ({
      key: `cost_${i}`,
      title: c.name,
      width: W.costItem,
      align: 'right',
      cls: 'calc',
      render: (row: Row) => {
        const s = row.kind === 'parent' ? row.product.skus[0] : row.sku!
        const item = s?.pricing.cost_items?.[i]
        return (
          <span className="num-cell price-hint">
            {item?.amount_cents != null ? fmt(item.amount_cents) : '-'}
          </span>
        )
      },
    })) : []),
    {
      key: 'profit',
      title: '利润',
      width: W.profit,
      align: 'right',
      cls: 'calc',
      render: (row) => {
        if (row.kind === 'parent') {
          const margins = row.product.skus.map((s) => s.pricing.margin).filter((m): m is number => m != null)
          const t = rangeText(row.product.skus.map((s) => s.pricing.profit_cents), fmt)
          return t
            ? (
              <span className="num-cell price-profit" style={{ color: marginColor(margins.length ? Math.min(...margins) : null) }}>
                <HoverScroll title={t}>{t}</HoverScroll>
              </span>
            )
            : <span className="mute">—</span>
        }
        const v = row.sku!.pricing.profit_cents
        return v != null
          ? <span className="num-cell price-profit" style={{ color: marginColor(row.sku!.pricing.margin) }}>{fmt(v)}</span>
          : <span className="mute">-</span>
      },
    },
    {
      key: 'margin',
      title: '利润率',
      width: W.margin,
      align: 'right',
      cls: 'calc',
      render: (row) => {
        if (row.kind === 'parent') {
          const margins = row.product.skus.map((s) => s.pricing.margin).filter((m): m is number => m != null)
          if (!margins.length) return <span className="mg-pill gray">未计算</span>
          const min = Math.min(...margins)
          const max = Math.max(...margins)
          const label = min === max ? fmtMargin(min) : `${(min * 100).toFixed(1)}–${(max * 100).toFixed(1)}%`
          return (
            <span className={`mg-pill ${marginTone(min)}`}>
              <HoverScroll title={label}>{label}</HoverScroll>
            </span>
          )
        }
        const v = row.sku!.pricing.margin
        return v == null
          ? <span className="price-none">-</span>
          : <span className={`mg-pill ${marginTone(v)}`}>{fmtMargin(v)}</span>
      },
    },
    {
      key: 'suggest',
      title: '建议最低价',
      width: W.suggest,
      align: 'right',
      render: (row) => {
        if (row.kind === 'parent') {
          const t = rangeText(row.product.skus.map((s) => s.pricing.recommended_min_list_price_cents), fmt)
          return t
            ? <span className="num-cell price-suggest"><HoverScroll title={t}>{t}</HoverScroll></span>
            : <span className="mute">—</span>
        }
        const v = row.sku!.pricing.recommended_min_list_price_cents
        return <span className="num-cell price-suggest">{v != null ? fmt(v) : '-'}</span>
      },
    },
    {
      key: 'below',
      title: '低于建议',
      width: W.below,
      render: (row) => {
        if (row.kind === 'parent') return <span className="mute">—</span>
        return row.sku!.pricing.below_min ? <span className="pill red no-dot">偏低</span> : null
      },
    },
    {
      key: 'actions',
      title: '操作',
      width: W.act,
      stick: 'right',
      render: (row) => {
        if (row.kind !== 'parent') return null
        // 方案视图下删除删的是**本平台的方案**，不是商品（基础素材与其他方案不动）
        const planMode = activePlatform !== 'base'
        const planId = row.product.plan?.exists ? row.product.plan.id : undefined
        return (
          <div className="row-act">
            <button type="button" className="txt" onClick={() => setDrawerId(row.product.id)}>详情</button>
            <button
              type="button"
              className="txt"
              title="只重新采集货源数据；如遇 1688 验证，请在浏览器完成，程序会等待并继续"
              onClick={() => sourceMut.refreshOne.mutate(row.product.id, {
                onSuccess: (r) => message.success(
                  `${r.product_code} 已重新采集${r.change_labels.length ? `：${r.change_labels.join('、')}` : '（无变化）'}`),
                onError: (e) => message.error(e.message),
              })}
            >
              重采
            </button>
            {planMode ? (
              <Popconfirm
                title={`删除「${activePlanLabel}」方案？`}
                description="只删这个商品在本平台的方案（规格/价格/图片），基础素材与其他方案不受影响"
                onConfirm={() => planId && deletePlanRow.mutate(planId, {
                  onSuccess: () => message.success('已删除方案'),
                  onError: (e) => message.error(e.message),
                })}
              >
                <button
                  type="button"
                  className="del"
                  disabled={!planId}
                  title={planId ? '删除本平台方案' : '该商品还没有这个平台的方案'}
                >
                  <DeleteOutlined style={{ fontSize: 13 }} />
                </button>
              </Popconfirm>
            ) : (
              <Popconfirm
                title={`删除商品 ${row.product.product_code}？`}
                description="商品数据与图片将移入回收目录"
                onConfirm={() => deleteProduct.mutate(row.product.id, {
                  onSuccess: () => message.success('已删除'),
                  onError: (e) => message.error(e.message),
                })}
              >
                <button type="button" className="del" title="删除">
                  <DeleteOutlined style={{ fontSize: 13 }} />
                </button>
              </Popconfirm>
            )}
          </div>
        )
      },
    },
  ]

  /** 表格总宽 = 各列宽之和（冻结列偏移也由它推导） */
  const baseWidth = columns.reduce((s, c) => s + c.width, 0)
  /** 容器更宽时，把富余宽度补给「商品标题」列（其余列保持紧凑） */
  const extraForTitle = Math.max(0, wrapWidth - baseWidth)
  const titleWidth = W.title + extraForTitle
  const tableWidth = baseWidth + extraForTitle
  const colWidth = (c: { key: string; width: number }) =>
    (c.key === 'title' ? titleWidth : c.width)

  /** 单元格的冻结样式与类名 */
  const cellProps = (col: Col) => {
    const cls: string[] = []
    const style: React.CSSProperties = {}
    if (col.align === 'right') cls.push('right')
    if (col.align === 'center') cls.push('center')
    if (col.cls) cls.push(...col.cls.split(' '))
    if (col.stick === 'left') { cls.push('stick'); style.left = col.key === 'img' ? LEFT_IMG : 0 }
    else if (col.stick === 'last') { cls.push('stick', 'last'); style.left = LEFT_CODE }
    else if (col.stick === 'right') { cls.push('stick-r', 'first'); style.right = 0 }
    return { className: cls.join(' ') || undefined, style: Object.keys(style).length ? style : undefined }
  }

  // ---------- 批量操作 ----------
  const modalRef = { current: undefined as number | undefined }
  /** 批量改运费弹窗的暂存值（元） */
  const shipFeeRef = { current: undefined as number | undefined }

  const bulk = (action: string, params: Record<string, unknown> = {}, tip: string) => {
    bulkUpdate.mutate(
      { action, product_ids: selectedProductIds, params },
      {
        onSuccess: () => { message.success(tip); setSelectedRowKeys([]) },
        onError: (e) => message.error(e.message),
      },
    )
  }

  /** 批量修改原运费（v0.2.12）：1688 采到的是单件发货运费，自己进货（起批）通常免运费 */
  const bulkSetShipping = () => {
    shipFeeRef.current = undefined
    modal.confirm({
      title: `批量修改原运费（${selectedProductIds.length} 个商品）`,
      content: (
        <div>
          <div style={{ fontSize: 12.5, color: 'var(--label-2)', margin: '8px 0 10px', lineHeight: 1.8 }}>
            1688 采集到的是「单件零售发货」的运费；自己进货（如 10 件起批）通常免运费，
            填 <b>0</b> 才是真实进货成本。运费是商品（底座）字段，
            改动会<b>即时影响所有方案</b>的总成本、利润与就绪度试算。
          </div>
          <InputNumber
            style={{ width: '100%' }}
            min={0}
            step={0.5}
            precision={2}
            placeholder="运费（元），0 = 免运费"
            onChange={(v) => (shipFeeRef.current = v ?? undefined)}
          />
        </div>
      ),
      okButtonProps: { danger: shipFeeRef.current === 0 },
      onOk: () => {
        const yuan = shipFeeRef.current
        if (yuan == null) {
          message.warning('请输入运费金额')
          return Promise.reject()
        }
        bulk('set_shipping_fee', { shipping_fee_cents: Math.round(yuan * 100) },
          `已批量修改 ${selectedProductIds.length} 个商品的原运费`)
      },
    })
  }

  const bulkSetCategory = () => {
    modal.confirm({
      title: `批量设置分类（${selectedProductIds.length} 个商品）`,
      content: (
        <Select
          allowClear
          placeholder="选择分类"
          style={{ width: '100%', marginTop: 12 }}
          options={(categories ?? []).map((c) => ({ value: c.id, label: c.name }))}
          onChange={(v) => (modalRef.current = v)}
        />
      ),
      onOk: () => {
        bulk('set_category', { category_id: modalRef.current ?? 0 }, '已批量设置分类')
      },
    })
  }

  const bulkSetStatus = () => {
    modal.confirm({
      title: `批量设置状态（${selectedProductIds.length} 个商品）`,
      content: (
        <Select
          placeholder="选择状态"
          style={{ width: '100%', marginTop: 12 }}
          options={Object.entries(SALE_STATUS_LABELS)
            .filter(([k]) => k !== 'out_of_stock')
            .map(([value, label]) => ({ value, label }))}
          onChange={(v) => (modalRef.current = v)}
        />
      ),
      onOk: () => {
        if (modalRef.current) bulk('set_status', { status: modalRef.current }, '已批量设置状态')
      },
    })
  }

  const bulkDelete = () => {
    // 方案视图下「删除」删的是本平台的方案：方案是独立副本，不能动到基础素材
    if (activePlatform !== 'base') {
      modal.confirm({
        title: `删除「${activePlanLabel}」方案（${selectedProductIds.length} 个商品）？`,
        content: '只删这些商品在本平台的方案（方案自己的规格/价格/图片），'
          + '基础素材与其他方案不受影响。',
        okButtonProps: { danger: true },
        onOk: () => batchDeletePlans.mutate(
          { productIds: selectedProductIds, platform: activePlatform },
          {
            onSuccess: (r) => {
              message.success(r.deleted
                ? `已删除 ${r.deleted} 个方案` : '选中的商品都没有该平台的方案')
              setSelectedRowKeys([])
            },
            onError: (e) => message.error(e.message),
          }),
      })
      return
    }
    modal.confirm({
      title: `批量删除 ${selectedProductIds.length} 个商品？`,
      content: '商品数据与图片将移入回收目录，此操作不可撤销。',
      okButtonProps: { danger: true },
      onOk: () => bulk('delete', {}, '已批量删除'),
    })
  }

  // ---------- 一键翻译（跨境方案） ----------
  /** 当前方案的模板：自定义方案（code=custom-<名称>）回落 custom 定义 */
  const activeTemplate = useMemo(() => {
    if (activePlatform === 'base') return undefined
    return templates?.find((t) => t.code === activePlatform)
      ?? templates?.find((t) => t.code === 'custom')
  }, [templates, activePlatform])
  /** 只给跨境平台出「一键翻译」（market 非 CN，如 eBay/AU） */
  const translateAvailable = activePlatform !== 'base'
    && activeTemplate != null && activeTemplate.market !== 'CN'

  /** 一键翻译（v0.2.12 单按钮口径）：标题/描述/规格 AI 改写 + 属性/包装 gtx 直译，
   *  模式按方案平台由后端自动推导，只改本方案 */
  const translateAll = () => {
    localizePlans.mutate(
      { platform: activePlatform },
      {
        onSuccess: (r) => {
          message.success(
            `翻译完成：${r.products} 个商品、改写 ${r.texts} 处，另有 ${r.skipped} 个无需处理`
            + (r.failed.length ? `，${r.failed.length} 处失败（见日志）` : ''))
        },
        onError: (e) => message.error(e.message),
      })
  }

  /** 批量导出素材（v0.2.12）：选目录 → 当前视图全部商品按「货号-平台」子目录复制过去 */
  const pickAssetFolder = async () => {
    try {
      const r = await pickFolder.mutateAsync()
      if (r.path) setAssetExportRoot(r.path)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  const runAssetExport = async () => {
    try {
      const r = await copyAssets.mutateAsync({
        root: assetExportRoot, library,
        platform: activePlatform === 'base' ? undefined : activePlatform,
        includeVideo: assetExportVideo,
        // 勾几个导几个（2026-09-24 用户口径）；没勾选 = 当前视图全部
        productIds: selectedProductIds,
      })
      const scope = selectedProductIds.length
        ? `勾选的 ${selectedProductIds.length} 个商品`
        : '当前视图全部商品'
      message.success(`已复制 ${r.copied} 个文件（${r.products.length} 个商品 · ${scope}）到 ${assetExportRoot}`
        + (r.skipped.length
          ? `；跳过未建方案：${r.skipped.slice(0, 5).join('、')}${r.skipped.length > 5 ? '…' : ''}`
          : ''))
      setAssetExportOpen(false)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  const pickAssetImportFolder = async () => {
    try {
      const r = await pickFolder.mutateAsync()
      if (r.path) setAssetImportRoot(r.path)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  const runAssetImport = async () => {
    try {
      const r = await importAssets.mutateAsync({
        root: assetImportRoot, library,
        platform: activePlatform === 'base' ? undefined : activePlatform,
      })
      const withWarn = r.results.filter((x) => (x.missing_spec_values?.length ?? 0) > 0)
      const failed = r.results.filter((x) => x.error)
      message.success(`已传回 ${r.matched_products} 个商品到`
        + `${activePlatform === 'base' ? '基础素材' : `「${activePlanLabel}」方案`}`
        + (r.skipped.length ? `；跳过 ${r.skipped.length} 个（未建方案/非本库）` : ''))
      if (withWarn.length) {
        message.warning(`${withWarn.length} 个商品规格图有缺失（按规格值匹配，缺的不阻断）：`
          + withWarn.slice(0, 3).map((x) => x.product_code).join('、')
          + (withWarn.length > 3 ? '…' : ''))
      }
      if (failed.length) {
        message.error(`${failed.length} 个商品传回失败：${failed.slice(0, 3).map((x) => x.product_code).join('、')}`)
      }
      if (r.matched_products === 0) {
        // 一个都没匹配上：几乎都是「选了商品文件夹本身，而不是它的上一级总目录」
        // （子目录变成 01-主图/02-详情图…，按货号匹配必然全落空，2026-09-23 用户实测）
        modal.error({
          title: '一个货号都没匹配上',
          width: 520,
          content: (
            <div style={{ fontSize: 12.5, lineHeight: 1.9 }}>
              「传回素材」要选的是<strong>总目录</strong>（里面是「货号-平台」子目录），
              不是商品文件夹本身。
              <br />
              例如素材放在 <code>D:\素材\A0022-ebay</code>，这里要选 <code>D:\素材</code>。
              <br />
              只传一个商品的话，去该商品抽屉的「素材包」页签用「批量传回」直接选
              <code>A0022-ebay</code> 那层。
            </div>
          ),
        })
      }
      setAssetImportOpen(false)
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  // ---------- 自动定价 ----------
  const openAutoPrice = () => {
    setAutoPriceOpen(true)
    setAutoMargin(null)
    autoPrice.mutate(
      { product_ids: selectedProductIds, apply: false },
      { onError: (e) => message.error(e.message) },
    )
  }

  const runAutoPrice = (apply: boolean) => {
    autoPrice.mutate(
      {
        product_ids: selectedProductIds,
        apply,
        ...(autoMargin ? { target_margin_bps: Math.round(autoMargin * 10000) } : {}),
      },
      {
        onSuccess: (res) => {
          if (apply) {
            message.success(`已更新 ${res.updated_count} 个 SKU 价格`)
            setAutoPriceOpen(false)
            setSelectedRowKeys([])
          }
        },
        onError: (e) => message.error(e.message),
      },
    )
  }

  const total = data?.total ?? 0
  const pageNum = filters.page ?? 1
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  const parents = rows.filter((r) => r.kind === 'parent')
  const allSelected = parents.length > 0 && parents.every((r) => selectedRowKeys.includes(r.key))

  /** 本页货源价区间（原型工具栏第二行右侧的区间标签） */
  const sourceRange = useMemo(() => {
    const vals = (data?.items ?? []).flatMap((p) => p.skus
      .map((s) => s.source_unit_price_cents)
      .filter((v): v is number => v != null))
    if (!vals.length) return null
    return `${fmt(Math.min(...vals))} – ${fmt(Math.max(...vals))}`
  }, [data, fmt])

  /** 冻结列滚动影：左侧在有横向滚动时浮现，右侧在还没滚到底时浮现 */
  const syncScrollShadow = () => {
    const el = wrapRef.current
    if (!el) return
    el.classList.toggle('scrolled', el.scrollLeft > 4)
    el.classList.toggle('scrolled-x', el.scrollLeft < el.scrollWidth - el.clientWidth - 4)
  }
  useEffect(syncScrollShadow, [rows.length, costDetailOpen, columns.length])

  /** 给选中的商品批量新建方案（方案就是底座的整套副本）。
   *  预设平台直接建；自定义名称走 platform='custom'，后端编码为 custom-<名称>。 */
  const submitCreatePlans = () => {
    const name = customName.trim()
    const platform = name ? 'custom' : presetCode
    if (!platform) return
    const label = name
      ?? ((templates ?? []).find((t) => t.code === platform)?.label ?? platform)
    batchCreatePlans.mutateAsync({
      productIds: selectedProductIds, platform,
      name: name || undefined, skipExisting: true,
    }).then((r) => {
      message.success(
        `已建 ${r.created_count} 个「${label}」方案`
        + (r.skipped_count ? `，跳过 ${r.skipped_count} 个（已有同名方案）` : ''))
      setCreateOpen(false)
      setPresetCode(null)
      setCustomName('')
      setSelectedRowKeys([])
    }).catch((e: Error) => message.error(e.message))
  }

  /** 一键重新获取：批量重采选中的商品（走 10 秒限速队列，刷新前提示耗时与额度） */
  const batchRefreshSelected = async () => {
    const n = selectedProductIds.length
    if (!n) { message.warning('先勾选商品'); return }
    try {
      const est = await sourceMut.estimate.mutateAsync(selectedProductIds)
      modal.confirm({
        title: '批量重新获取数据',
        width: 520,
        content: (
          <div style={{ fontSize: 12.5, lineHeight: 1.9 }}>
            将重新采集 <b>{est.count}</b> 个商品 · 预计 <b>{est.minutes}</b> 分钟
            （每条间隔 {est.default_interval_seconds} 秒）<br />
            如弹出 1688 登录或人机验证，请在浏览器完成；当前商品会等待，不跳下一条。<br />
            可能消耗 Firecrawl 额度最多 <b>{est.firecrawl_max * est.count}</b> 次<br />
            <span style={{ color: 'var(--label-3)' }}>
              只更新采集数据（货源价/库存/运费/上游状态），
              你整理过的标题、描述、备注、规格一个字都不会动。
            </span>
          </div>
        ),
        okText: '开始获取', cancelText: '取消',
        onOk: () => sourceMut.startRefresh.mutateAsync(selectedProductIds)
          .then(() => { message.success('已开始重新获取，进度见「货源监看」页'); setSelectedRowKeys([]) })
          .catch((e: Error) => message.error(e.message)),
      })
    } catch (e) {
      message.error((e as Error).message)
    }
  }

  /** 页码按钮（多了折叠成 …） */
  const pageItems = useMemo(() => {
    const out: (number | '…')[] = []
    for (let i = 1; i <= pageCount; i++) {
      if (i === 1 || i === pageCount || Math.abs(i - pageNum) <= 1) out.push(i)
      else if (out[out.length - 1] !== '…') out.push('…')
    }
    return out
  }, [pageCount, pageNum])

  /** 未就绪徽标的口径提示：底座模式按设置的默认平台算，方案模式按当前方案算 */
  const defaultPlatformLabel = (templates ?? []).find(
    (t) => t.code === settings?.default_platform)?.label
  const notReadyTitle = activePlatform === 'base'
    ? `还没有「${defaultPlatformLabel ?? '默认平台'}」方案、或就绪度不足 ${overview?.ready_threshold ?? 80} 分`
    : `没有「${planPlatforms.find((p) => p.platform === activePlatform)?.label ?? activePlatform}」方案、或该方案就绪度不足 ${overview?.ready_threshold ?? 80} 分`
  return (
    <div className="scroller tight">
      {/* ── 顶部概览条（V2.1 F19）：点数字直接落到对应筛选结果，不另做首页 ── */}
      {overview && (
        <div className="overview-bar">
          <span className="ov" style={{ background: 'transparent', paddingLeft: 0, color: 'var(--label-3)' }}>
            共 <b>{overview.total}</b> 个商品
          </span>
          <button
            type="button"
            className={`ov${filters.not_ready ? ' on' : ''}${overview.not_ready ? ' warn' : ''}`}
            title={notReadyTitle}
            onClick={() => setFilter({ not_ready: !filters.not_ready })}
          >
            未就绪 <b>{overview.not_ready}</b>
          </button>
          <button
            type="button"
            className={`ov${filters.stale_source ? ' on' : ''}${overview.stale ? ' warn' : ''}`}
            title={`超过 ${overview.stale_days} 天没重新采集过的货源`}
            onClick={() => setFilter({ stale_source: !filters.stale_source })}
          >
            数据陈旧 <b>{overview.stale}</b>
          </button>
          <button
            type="button"
            className={`ov${filters.loss ? ' on' : ''}${overview.loss ? ' bad' : ''}`}
            title="有规格算出来是亏的（利润 < 0）"
            onClick={() => setFilter({ loss: !filters.loss })}
          >
            亏损 <b>{overview.loss}</b>
          </button>
          <button
            type="button"
            className={`ov${filters.missing_images ? ' on' : ''}${overview.missing_images ? ' warn' : ''}`}
            title="缺主图或缺规格图的商品"
            onClick={() => setFilter({ missing_images: !filters.missing_images })}
          >
            缺图 <b>{overview.missing_images}</b>
          </button>
          {/* v0.2.3 用户口径：方案全部由用户自己新建 —— 一个都没建时不显示切换条，
              只看 1688 原方案；建过几个方案就显示几个（含自己起名的） */}
          {planPlatforms.length > 0 && (
            <div className="sp">
              <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>当前方案</span>
              <div className="seg">
                <button
                  type="button"
                  className={activePlatform === 'base' ? 'on' : ''}
                  title="采集回来的原始数据（其他方案都是从它整套复制出来的）"
                  onClick={() => setActivePlatform('base')}
                >
                  {library === 'domestic' ? '1688 方案' : '底座素材'}
                </button>
                {planPlatforms.map((p) => (
                  <button
                    key={p.platform}
                    type="button"
                    className={activePlatform === p.platform ? 'on' : ''}
                    title={`整个商品库切到「${p.label}」方案：每行显示该商品这个方案自己的标题/价格/成本/利润`}
                    onClick={() => setActivePlatform(p.platform)}
                  >
                    {p.label}方案
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── 筛选工具栏（原型 .toolbar） ── */}
      <div className="toolbar">
        <label className="search">
          <SearchOutlined style={{ fontSize: 13 }} />
          <input
            placeholder="搜索货号 / SKU / 商品标题 / 供应商"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && doSearch()}
          />
        </label>
        <div className="div" />
        <div className="chips">
          <Select
            allowClear
            placeholder="分类"
            style={{ width: 116 }}
            value={filters.category_id}
            options={(categories ?? []).map((c) => ({ value: c.id, label: `${c.name}(${c.product_count})` }))}
            onChange={(v) => setFilter({ category_id: v ?? undefined })}
          />
          <Select
            allowClear
            placeholder="状态"
            style={{ width: 104 }}
            value={filters.status}
            options={Object.entries(SALE_STATUS_LABELS).map(([value, label]) => ({ value, label }))}
            onChange={(v) => setFilter({ status: v ?? undefined })}
          />
          <Select
            allowClear
            placeholder="库存"
            style={{ width: 96 }}
            value={filters.stock}
            options={[{ value: 'low', label: '低库存' }, { value: 'out', label: '缺货' }]}
            onChange={(v) => setFilter({ stock: v ?? undefined })}
          />
          <Select
            allowClear
            placeholder="更多筛选"
            style={{ width: 128 }}
            mode="multiple"
            maxTagCount={0}
            options={[
              { value: 'margin', label: '加成率低于目标' },
              { value: 'unorganized', label: '未整理' },
              { value: 'duplicate', label: '疑似同款重复' },
            ]}
            value={[
              filters.margin_below_target ? 'margin' : null,
              filters.unorganized ? 'unorganized' : null,
              filters.duplicate ? 'duplicate' : null,
            ].filter(Boolean) as string[]}
            onChange={(vals) => setFilter({
              margin_below_target: vals.includes('margin'),
              unorganized: vals.includes('unorganized'),
              duplicate: vals.includes('duplicate'),
            })}
          />
          <Select
            style={{ width: 122 }}
            value={filters.sort}
            options={SORT_OPTIONS}
            onChange={(v) => setFilter({ sort: v })}
          />
          <button
            type="button"
            className="chip label-only"
            onClick={() => {
              setSearchText('')
              setFilters({
                sort: 'created_desc', page: 1, page_size: pageSize, library,
                platform: activePlatform === 'base' ? undefined : activePlatform,
              })
            }}
          >
            重置
          </button>
        </div>
        <div className="grow" />

        {/* 参数覆盖（v0.2.9）：常显，编辑的是**当前方案那一套规则**，作用到该方案下全部商品 */}
        <button
          type="button"
          className="btn sm"
          title={`编辑「${activePlatform === 'base' ? '1688 方案' : activePlanLabel}」这一套规则（改值 / 开关 / 增删），只影响该方案`}
          onClick={() => setOverrideOpen(true)}
        >
          <SlidersOutlined style={{ fontSize: 12 }} /> 参数覆盖
        </button>
        <div className="div" />

        {/* 方案在外围建（选中 N 个商品一次建好），详情页里不再新建。
            v0.2.3：点了弹窗选平台 / 自己起名，而不是直接套预设列表 */}
        <button
          type="button"
          className="btn sm tinted"
          disabled={selectedProductIds.length === 0}
          title="给选中的商品新建平台方案（弹窗里选平台，或自己起一个方案名）"
          onClick={() => {
            setPresetCode(null)
            setCustomName('')
            setCreateOpen(true)
          }}
        >
          <PlusOutlined style={{ fontSize: 11 }} /> 新建方案（{selectedProductIds.length}）
        </button>

        <button
          type="button"
          className="btn sm"
          disabled={selectedProductIds.length === 0 || refreshStatus?.status === 'running'}
          title="只重新采集货源数据（价格/库存/运费/上游状态），你整理过的标题描述规格不会被覆盖"
          onClick={batchRefreshSelected}
        >
          <SyncOutlined /> 一键重新获取（{selectedProductIds.length}）
        </button>

        {/* 一键翻译（v0.2.12 单按钮口径）：只给跨境方案显示（market 非 CN）。
            标题/描述/规格 AI 改写 + 属性/包装 gtx 直译（强制无中文），
            模式按方案平台自动推导，只改本方案 */}
        {translateAvailable && (
          <button
            type="button"
            className="btn sm"
            disabled={localizePlans.isPending}
            title={`为「${activePlanLabel}」方案生成全英文文案：标题/描述/规格 AI 改写，属性/包装 Google 直译（只改本方案）`}
            onClick={translateAll}
          >
            <TranslationOutlined style={{ fontSize: 12 }} />
            {localizePlans.isPending ? '翻译中…' : '一键翻译'}
          </button>
        )}

        <button
          type="button"
          className="btn sm"
          onClick={() => window.open(`/api/products/export?library=${library}`, '_blank')}
        >
          <DownloadOutlined style={{ fontSize: 12 }} /> 导出表格
        </button>
        <button
          type="button"
          className="btn sm"
          title="把当前视图每个商品的主图/详情图/规格图复制到本地目录（每个商品一个子目录），改完图可整批传回"
          onClick={() => setAssetExportOpen(true)}
        >
          <DownloadOutlined style={{ fontSize: 12 }} /> 导出素材
        </button>
        <button
          type="button"
          className="btn sm"
          title="把改好的素材总目录传回：子目录按货号匹配商品，方案视图里归位到各商品自己的方案"
          onClick={() => setAssetImportOpen(true)}
        >
          <InboxOutlined style={{ fontSize: 12 }} /> 传回素材
        </button>
        <button
          type="button"
          className="btn sm"
          onClick={() => {
            if (allSelected) setSelectedRowKeys([])
            else setSelectedRowKeys(parents.map((r) => r.key))
          }}
        >
          <TableOutlined style={{ fontSize: 12 }} /> {allSelected ? '取消全选' : '全选本页'}
        </button>
        <button
          type="button"
          className={`btn sm${costDetailOpen ? ' tinted' : ''}`}
          onClick={() => setCostDetailOpen((v) => !v)}
        >
          <CaretRightOutlined rotate={costDetailOpen ? 90 : 0} style={{ fontSize: 11 }} /> 成本明细
        </button>
        <div className="div" />
        <Select
          value={currency}
          style={{ width: 112 }}
          onChange={setCurrency}
          options={[
            { value: 'CNY', label: '¥ 人民币' },
            { value: 'AUD', label: 'A$ 澳元' },
            { value: 'USD', label: '$ 美元' },
          ]}
        />
      </div>

      {/* ── 统计 + 批量操作（原型 .tool-row2） ── */}
      <div className="tool-row2">
        <span className="pill gray no-dot">
          {total} 个商品 · {parents.reduce((n, r) => n + r.product.skus.length, 0)} 个 SKU（本页）
        </span>
        {/* 当前方案（当前筛选范围）的库存总成本：Σ(库存 × 单件总成本)，含参数覆盖费用，
            参数一改就跟着变；按的是筛选范围内全部商品，不只本页（2026-09-21 用户口径） */}
        <span
          className="pill no-dot red"
          title={`当前${activePlatform === 'base' ? '基础素材' : `「${activePlanLabel}」方案`}的库存总成本 =`
            + '范围内全部 SKU 的 库存数量 × 单件总成本 之和（单件总成本含参数覆盖的'
            + '运费、佣金、提现费等，改参数后这个值实时变化；按筛选范围内全部商品统计，'
            + '库存未知或算不出成本的规格不计入）'}
        >
          库存总成本&nbsp;
          <b>{data?.stock_total_cost_cents != null ? fmt(data.stock_total_cost_cents) : '—'}</b>
        </span>
        <span className={`pill no-dot ${selectedProductIds.length ? 'blue' : 'gray'}`}>
          已选 {selectedProductIds.length}
        </span>
        {selectedProductIds.length > 0 && (
          <>
            <div className="div" />
            <button
              type="button"
              className="btn sm"
              disabled={activePlatform !== 'base'}
              title={activePlatform !== 'base'
                ? '分类属于基础素材；先切回 1688 方案再操作'
                : '批量设置商品分类'}
              onClick={bulkSetCategory}
            >
              设置分类
            </button>
            <button
              type="button"
              className="btn sm"
              disabled={activePlatform !== 'base'}
              title={activePlatform !== 'base'
                ? '商品状态属于基础素材；方案里的上架状态请在方案里改'
                : '批量设置商品状态'}
              onClick={bulkSetStatus}
            >
              设置状态
            </button>
            <button
              type="button"
              className="btn sm"
              title={'批量修改原运费（1688 采到的是单件发货运费；'
                + '自己进货起批免运费就改成 0）。改动即时影响所有方案的成本试算'}
              onClick={bulkSetShipping}
            >
              修改运费
            </button>
            <button
              type="button"
              className="btn sm tinted"
              disabled={(autoPrice.isPending && !autoPriceOpen) || activePlatform !== 'base'}
              title={activePlatform !== 'base'
                ? '自动定价作用于基础素材（1688 原始数据）；方案里的价格请到方案详情里改，或先切回 1688 方案'
                : '按目标加成率批量算建议价并写入定价'}
              onClick={openAutoPrice}
            >
              自动定价
            </button>
            <button
              type="button"
              className="btn sm danger-ghost"
              title={activePlatform === 'base'
                ? '删除选中的商品（数据与图片移入回收目录）'
                : '只删这些商品在本平台的方案，基础素材与其他方案不受影响'}
              onClick={bulkDelete}
            >
              {activePlatform === 'base' ? '删除' : '删除方案'}
            </button>
            <button type="button" className="btn sm ghost" onClick={() => setSelectedRowKeys([])}>取消选择</button>
          </>
        )}
        <div className="grow" />
        {sourceRange && (
          <>
            <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>货源价区间</span>
            <span className="tag mono">{sourceRange}</span>
          </>
        )}
        <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>关键指标</span>
        <span className="legend" title="关键指标配色：到手价=青 · 总成本=红 · 利润=绿 · 建议价=主色蓝">
          <i style={{ background: 'var(--teal)' }} />
          <i style={{ background: 'var(--red)' }} />
          <i style={{ background: 'var(--green)' }} />
        </span>
      </div>

      {/* ── 数据表（原型 .tbl：父行汇总 + 子行规格，无竖线、无斑马纹，全部垂直居中） ── */}
      <div
        className="tbl-wrap fill"
        ref={wrapRef}
        onScroll={(e) => {
          const el = e.currentTarget
          el.classList.toggle('scrolled', el.scrollLeft > 4)
          el.classList.toggle('scrolled-x', el.scrollLeft < el.scrollWidth - el.clientWidth - 4)
        }}
      >
        <table className="tbl" style={{ width: tableWidth }}>
          <colgroup>
            {columns.map((c) => <col key={c.key} style={{ width: colWidth(c) }} />)}
          </colgroup>
          <thead>
            <tr>
              {columns.map((c) => {
                const cls: string[] = []
                const style: React.CSSProperties = {}
                if (c.align === 'right') cls.push('r')
                if (c.align === 'center') cls.push('c')
                if (c.cls) cls.push(...c.cls.split(' '))
                if (c.stick === 'left') { cls.push('stick'); style.left = c.key === 'img' ? LEFT_IMG : 0 }
                else if (c.stick === 'last') { cls.push('stick', 'last'); style.left = LEFT_CODE }
                else if (c.stick === 'right') { cls.push('stick-r', 'first'); style.right = 0 }
                return (
                  <th key={c.key} className={cls.join(' ') || undefined} style={Object.keys(style).length ? style : undefined}>
                    {c.title}
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const expanded = row.kind === 'parent' && expandedProducts.has(row.product.id)
              return (
                <tr
                  key={row.key}
                  className={[
                    row.kind === 'parent' ? 'head' : 'child',
                    row.kind === 'child' && row.isLastChild ? 'grp-end' : '',
                    expanded ? 'open' : '',
                  ].filter(Boolean).join(' ')}
                >
                  {columns.map((c) => {
                    const props = cellProps(c)
                    return (
                      <td key={c.key} {...props}>
                        {c.render(row)}
                      </td>
                    )
                  })}
                </tr>
              )
            })}
            {!rows.length && (
              <tr>
                <td colSpan={columns.length}>
                  <div className="empty">
                    <b>{isLoading ? '加载中…' : '暂无商品'}</b>
                    {!isLoading && '在「商品导入」里粘贴链接开始采集'}
                  </div>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* ── 分页（原型 .pager） ── */}
      <div className="pager">
        <span>共 <b className="num">{total}</b> 个商品</span>
        <span className="tag mono">每页 {pageSize} 条（按屏幕高度自适应）</span>
        {isFetching && <span style={{ color: 'var(--label-3)' }}>刷新中…</span>}
        <div className="nums">
          <button type="button" disabled={pageNum <= 1} onClick={() => setFilters((f) => ({ ...f, page: pageNum - 1 }))}>‹</button>
          {pageItems.map((it, i) => it === '…'
            ? <span key={`e${i}`} className="ellipsis">…</span>
            : (
              <button
                key={it}
                type="button"
                className={it === pageNum ? 'on' : ''}
                onClick={() => setFilters((f) => ({ ...f, page: it }))}
              >
                {it}
              </button>
            ))}
          <button type="button" disabled={pageNum >= pageCount} onClick={() => setFilters((f) => ({ ...f, page: pageNum + 1 }))}>›</button>
        </div>
      </div>

      {/* 商品详情侧栏 */}
      <ProductDetailDrawer productId={drawerId} platform={activePlatform} onClose={() => setDrawerId(null)} />
      <PlanRulesModal
        open={overrideOpen}
        onClose={() => setOverrideOpen(false)}
        platform={activePlatform === 'base' ? 'base' : activePlatform}
        platformLabel={activePlatform === 'base' ? '1688 方案（基础素材）' : `${activePlanLabel}方案`}
        scopeCount={activePlatform === 'base'
          ? (overview?.total ?? 0)
          : (planPlatforms.find((p) => p.platform === activePlatform)?.count ?? 0)}
      />

      {/* 新建方案弹窗（v0.2.3）：选预设平台，或自己给方案起名；建好后顶部才出现切换条 */}
      <Modal
        title={`新建方案（已选 ${selectedProductIds.length} 个商品）`}
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        width={520}
        okText="开始建"
        cancelText="取消"
        okButtonProps={{
          disabled: !presetCode && !customName.trim(),
          loading: batchCreatePlans.isPending,
        }}
        onOk={submitCreatePlans}
      >
        <div style={{ fontSize: 12.5, color: 'var(--label-2)', lineHeight: 1.8, margin: '4px 0 14px' }}>
          把选中商品的基础素材<strong>整套复制一份</strong>成为独立方案（标题 / 描述 / 全部规格行 / 图片组），
          之后在那个方案里改价、换图、改规格都不影响基础素材；已有同名方案的会自动跳过。
        </div>
        <div style={{ fontSize: 12.5, marginBottom: 8 }}>选择平台方案：</div>
        <div style={{ display: 'flex', gap: 8, marginBottom: 14 }}>
          {(templates ?? []).filter((t) => t.enabled && t.code !== 'custom').map((t) => (
            <button
              key={t.code}
              type="button"
              className={`chip${presetCode === t.code ? ' on' : ''}`}
              style={{ fontSize: 13, padding: '7px 18px' }}
              onClick={() => { setPresetCode(t.code); setCustomName('') }}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div style={{ fontSize: 12.5, marginBottom: 8 }}>或自定义方案名称：</div>
        <Input
          placeholder="例如：淘宝、拼多多"
          value={customName}
          maxLength={20}
          onChange={(e) => { setCustomName(e.target.value); setPresetCode(null) }}
        />
      </Modal>

      {/* 批量导出素材弹窗（v0.2.12）：直接复制到本地目录，每商品一个「货号-平台」子目录 */}
      <Modal
        title="导出素材（复制到本地目录）"
        open={assetExportOpen}
        onCancel={() => setAssetExportOpen(false)}
        width={580}
        okText="开始复制"
        cancelText="取消"
        okButtonProps={{ disabled: !assetExportRoot.trim(), loading: copyAssets.isPending }}
        onOk={runAssetExport}
      >
        <div style={{ fontSize: 12.5, color: 'var(--label-2)', lineHeight: 1.8, margin: '4px 0 12px' }}>
          把商品的主图 / 详情图 / 规格图复制到你选的目录，每个商品一个「货号-平台」子目录，
          改完图后可在详情抽屉「素材包」里整批传回归位。
          <br />
          <b>导出范围跟勾选走</b>：勾了多少个就导多少个（选 A0001 就只导 A0001；
          选 10 个就导 10 个）；<b>一个都不勾 = 导出当前视图全部</b>
          （{activePlatform === 'base' ? '基础素材' : `「${activePlanLabel}」方案`}）。
          {activePlatform !== 'base' && ' 未建本方案的商品会自动跳过。'}
        </div>
        <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
          <Input
            className="mono"
            placeholder="目标目录，例如 C:\Users\你\Desktop\素材包"
            value={assetExportRoot}
            onChange={(e) => setAssetExportRoot(e.target.value)}
          />
          <button type="button" className="btn" onClick={pickAssetFolder}>
            <DownloadOutlined style={{ fontSize: 12 }} /> 选择目录
          </button>
        </div>
        <Checkbox checked={assetExportVideo}
          onChange={(e) => setAssetExportVideo(e.target.checked)}>
          包含视频（文件较大，默认只导图片）
        </Checkbox>
      </Modal>

      {/* 批量传回素材弹窗（v0.2.12）：子目录按货号匹配商品，方案视图归位到各自方案 */}
      <Modal
        title="传回素材（按货号自动归位）"
        open={assetImportOpen}
        onCancel={() => setAssetImportOpen(false)}
        width={580}
        okText="开始传回"
        cancelText="取消"
        okButtonProps={{
          disabled: !assetImportRoot.trim(), loading: importAssets.isPending,
          danger: true,
        }}
        onOk={runAssetImport}
      >
        <div style={{ fontSize: 12.5, color: 'var(--label-2)', lineHeight: 1.8, margin: '4px 0 12px' }}>
          选改好素材的<strong>总目录</strong>（里面是「货号-平台」子目录），
          程序按子目录开头的货号匹配商品：
          {activePlatform === 'base'
            ? '归位到基础素材。'
            : `归位到各商品自己的「${activePlanLabel}」方案（未建方案的商品自动跳过）。`}
          传回前自动备份，可撤销；规格图按规格值匹配，缺了警告但不阻断。
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <Input
            className="mono"
            placeholder="素材总目录，例如 C:\Users\你\Desktop\素材包"
            value={assetImportRoot}
            onChange={(e) => setAssetImportRoot(e.target.value)}
          />
          <button type="button" className="btn" onClick={pickAssetImportFolder}>
            <DownloadOutlined style={{ fontSize: 12 }} /> 选择目录
          </button>
        </div>
      </Modal>

      {/* 自动定价弹窗 */}
      <Modal
        title={`自动定价（${selectedProductIds.length} 个商品）`}
        open={autoPriceOpen}
        onCancel={() => setAutoPriceOpen(false)}
        width={760}
        footer={[
          <Button key="cancel" onClick={() => setAutoPriceOpen(false)}>取消</Button>,
          <Button key="refresh" onClick={() => runAutoPrice(false)} loading={autoPrice.isPending && !autoPrice.variables?.apply}>
            刷新预览
          </Button>,
          <Button key="apply" type="primary" onClick={() => runAutoPrice(true)} loading={autoPrice.isPending}>
            应用新价格
          </Button>,
        ]}
      >
        <div className="rowflex" style={{ marginBottom: 10 }}>
          <span style={{ fontSize: 12.5, color: 'var(--label-2)' }}>目标成本加成率：</span>
          <Select
            allowClear
            placeholder="使用全局设置"
            style={{ width: 140 }}
            value={autoMargin}
            onChange={(v) => setAutoMargin(v)}
            options={[0.3, 0.5, 1, 1.5, 2, 3].map((m) => ({ value: m, label: `${(m * 100).toFixed(0)}%` }))}
          />
          {autoPrice.data && <span style={{ fontSize: 12.5, color: 'var(--label-2)' }}>预计更新 {autoPrice.data.updated_count} 个 SKU</span>}
        </div>
        <table className="tbl auto">
          <colgroup><col style={{ width: 80 }} /><col style={{ width: 100 }} /><col style={{ width: 90 }} /><col style={{ width: 90 }} /><col /></colgroup>
          <thead>
            <tr>
              <th style={{ paddingLeft: 18 }}>商品</th><th>SKU</th><th className="right">原定价</th>
              <th className="right">新定价</th><th>说明</th>
            </tr>
          </thead>
          <tbody>
            {(autoPrice.data?.rows ?? []).map((r) => (
              <tr key={r.sku_id}>
                <td style={{ paddingLeft: 18 }}>{r.product_code}</td>
                <td><span className="tag mono">{r.sku_code}</span></td>
                <td className="right num">{r.old_list_price_cents != null ? fmt(r.old_list_price_cents) : '-'}</td>
                <td className="right num" style={{ color: r.new_list_price_cents != null ? 'var(--accent)' : undefined, fontWeight: 600 }}>
                  {r.new_list_price_cents != null ? fmt(r.new_list_price_cents) : <span className="pill red no-dot">无法定价</span>}
                </td>
                <td className="mute" style={{ fontSize: 12 }}>{r.reason || '-'}</td>
              </tr>
            ))}
            {!(autoPrice.data?.rows ?? []).length && (
              <tr><td colSpan={5}><div className="empty">点「刷新预览」看看会怎么定价</div></td></tr>
            )}
          </tbody>
        </table>
      </Modal>
    </div>
  )
}
