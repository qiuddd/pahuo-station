import { useEffect, useMemo, useRef, useState } from 'react'
import {
  App, Button, Checkbox, Image, Modal, Popconfirm, Select, Tooltip,
} from 'antd'
import {
  CaretRightOutlined, DeleteOutlined, DownOutlined, SearchOutlined, UpOutlined,
} from '@ant-design/icons'
import {
  useAutoPrice, useBulkUpdate, useCategories, useDeleteProduct, usePatchProduct,
  useProducts, type ProductFilters,
} from '../api/hooks'
import type { Product, Sku } from '../api/types'
import { SALE_STATUS_LABELS } from '../api/types'
import { StockTag } from '../components/StatusTag'
import { fmtMargin, marginColor, marginTone } from '../utils/format'
import { useCurrency } from '../utils/currency'
import ProductDetailDrawer from './ProductDetailDrawer'

interface Row {
  key: string
  product: Product
  sku: Sku | null
  isFirst: boolean
  rowCount: number
  /** 该商品最后一行（组末，加分隔线） */
  isLast?: boolean
  /** 折叠提示行：点击展开该商品其余 SKU */
  moreRow?: boolean
  hiddenCount?: number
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

const PAGE_SIZE = 13

/** 每个商品默认显示的 SKU 行数，超出折叠为「展开其余 N 个规格」一行 */
const SKU_PREVIEW_COUNT = 5

/** 列宽（px）：前 3 列冻结在左、操作列冻结在右，宽度和即表格宽度 */
const W = {
  sel: 34, img: 52, code: 98, title: 176, cat: 104, status: 118, supplier: 112, src: 64,
  sku: 230, stock: 66, sales: 70, source: 80, freight: 84, list: 84, landed: 80, discount: 72,
  cost: 84, costItem: 72, profit: 80, margin: 76, suggest: 88, below: 70, act: 96,
}
/** 冻结列的 left 偏移 = 前面所有列宽之和（规范坑 #5：表头表体必须一致） */
const LEFT_IMG = W.sel
const LEFT_CODE = W.sel + W.img

type Col = {
  key: string
  title: React.ReactNode
  width: number
  cls?: string
  align?: 'right' | 'center'
  /** product：商品级列（rowSpan 合并到商品首行） */
  span?: 'product'
  stick?: 'left' | 'last' | 'right'
  render?: (row: Row) => React.ReactNode
}

interface Props {
  /** 库类型：domestic=国内(1688) 默认；overseas=海外(amazon 等) */
  library?: 'domestic' | 'overseas'
}

export default function ProductLibrary({ library = 'domestic' }: Props) {
  const { message, modal } = App.useApp()
  const { currency, setCurrency, fmt } = useCurrency()

  const [filters, setFilters] = useState<ProductFilters>({ sort: 'created_desc', page: 1, page_size: PAGE_SIZE, library })
  const [searchText, setSearchText] = useState('')
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])
  const [drawerId, setDrawerId] = useState<number | null>(null)
  const [autoPriceOpen, setAutoPriceOpen] = useState(false)
  const [autoMargin, setAutoMargin] = useState<number | null>(null)
  const [costDetailOpen, setCostDetailOpen] = useState(false)
  /** 已展开全部 SKU 的商品 id（规格多的商品默认折叠，防止把其他商品挤出屏幕） */
  const [expandedProducts, setExpandedProducts] = useState<Set<number>>(new Set())
  const wrapRef = useRef<HTMLDivElement>(null)

  const { data, isLoading, isFetching } = useProducts(filters)
  const { data: categories } = useCategories()
  const patchProduct = usePatchProduct()
  const deleteProduct = useDeleteProduct()
  const bulkUpdate = useBulkUpdate()
  const autoPrice = useAutoPrice()

  const rows: Row[] = useMemo(() => {
    const out: Row[] = []
    for (const p of data?.items ?? []) {
      const skuList = p.skus.length ? p.skus : [null]
      const expanded = expandedProducts.has(p.id)
      // 规格多的商品默认只显示前 SKU_PREVIEW_COUNT 行，其余折叠为一行提示
      const visible = expanded || skuList.length <= SKU_PREVIEW_COUNT
        ? skuList
        : skuList.slice(0, SKU_PREVIEW_COUNT)
      visible.forEach((sku, i) => {
        out.push({
          key: sku ? `sku-${sku.id}` : `product-${p.id}`,
          product: p,
          sku,
          isFirst: i === 0,
          rowCount: visible.length,
          isLast: i === visible.length - 1,
        })
      })
      if (!expanded && skuList.length > SKU_PREVIEW_COUNT) {
        out.push({
          key: `more-${p.id}`,
          product: p,
          sku: null,
          isFirst: false,
          rowCount: 0,
          moreRow: true,
          hiddenCount: skuList.length - SKU_PREVIEW_COUNT,
        })
      } else if (expanded && skuList.length > SKU_PREVIEW_COUNT) {
        out.push({
          key: `more-${p.id}`,
          product: p,
          sku: null,
          isFirst: false,
          rowCount: 0,
          moreRow: true,
          hiddenCount: 0,
        })
      }
    }
    return out
  }, [data, expandedProducts])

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
  const costItems = useMemo(() => {
    for (const r of rows) {
      if (r.sku?.pricing.cost_items?.length) return r.sku.pricing.cost_items
    }
    return []
  }, [rows])

  /** 商品级选择框切换：一个商品一个框，勾选=该商品全部 SKU 行选中（不含折叠提示行） */
  const toggleProductRow = (row: Row, checked: boolean) => {
    const keys = rows.filter((r) => r.product.id === row.product.id && !r.moreRow).map((r) => r.key)
    setSelectedRowKeys((prev) => {
      const set = new Set(prev.map(String))
      keys.forEach((k) => (checked ? set.add(k) : set.delete(k)))
      return [...set]
    })
  }

  const doSearch = () => setFilters((f) => ({ ...f, q: searchText, page: 1 }))
  const setFilter = (patch: Partial<ProductFilters>) => setFilters((f) => ({ ...f, ...patch, page: 1 }))

  // ---------- 列定义（colgroup / thead / 每行单元格都由这里驱动，保证三处不错位） ----------
  const columns: Col[] = [
    {
      key: 'sel',
      title: (() => {
        const firstRows = rows.filter((r) => r.isFirst)
        const checkedCount = firstRows.filter((r) => selectedRowKeys.includes(r.key)).length
        const all = firstRows.length > 0 && checkedCount === firstRows.length
        const some = checkedCount > 0 && !all
        return (
          <Checkbox
            checked={all}
            indeterminate={some}
            onChange={(e) => firstRows.forEach((r) => toggleProductRow(r, e.target.checked))}
          />
        )
      })(),
      width: W.sel,
      cls: 'colsel',
      stick: 'left',
      span: 'product',
      render: (row) => (
        <Checkbox
          checked={selectedRowKeys.includes(row.key)}
          onChange={(e) => toggleProductRow(row, e.target.checked)}
        />
      ),
    },
    {
      key: 'img',
      title: '图片',
      width: W.img,
      cls: 'colsel',
      stick: 'left',
      span: 'product',
      render: (row) => {
        const p = row.product
        if (!p.main_image_url) return <div className="thumb" style={{ background: 'var(--fill-1)', color: 'var(--label-4)', fontSize: 10 }}>无图</div>
        return (
          <div className="thumb" style={{ cursor: 'pointer' }} onClick={() => setDrawerId(p.id)}>
            <img src={p.main_image_url} alt="" loading="lazy" />
          </div>
        )
      },
    },
    {
      key: 'code',
      title: '货号',
      width: W.code,
      stick: 'last',
      span: 'product',
      render: (row) => (
        <a className="tag mono" style={{ cursor: 'pointer' }} onClick={() => setDrawerId(row.product.id)}>
          {row.product.product_code}
        </a>
      ),
    },
    {
      key: 'title',
      title: '商品标题',
      width: W.title,
      span: 'product',
      render: (row) => (
        row.product.work_title
          ? <span className="line2">{row.product.work_title}</span>
          : <span className="line2" style={{ color: 'var(--label-4)' }}><i>未填写</i></span>
      ),
    },
    {
      key: 'cat',
      title: '分类',
      width: W.cat,
      span: 'product',
      render: (row) => (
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
      ),
    },
    {
      key: 'status',
      title: '状态',
      width: W.status,
      span: 'product',
      render: (row) => {
        // 款式上架汇总（SKU 级状态在详情抽屉里逐款设置）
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
            {summary && summary.total > 0 && (
              <Tooltip title="已上架款式/总款式（在详情抽屉「上架」列逐款设置）">
                <div className={`listed-summary${summary.listed > 0 ? ' on' : ''}`}>
                  已上架 {summary.listed}/{summary.total} 款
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
      span: 'product',
      render: (row) => (
        <span className="line1" style={{ color: 'var(--label-2)' }}>
          {row.product.supplier?.shop_name || row.product.supplier?.company_name || '-'}
        </span>
      ),
    },
    {
      key: 'src',
      title: '来源',
      width: W.src,
      span: 'product',
      render: (row) => {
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
        if (!row.sku) return <span className="tag">无 SKU</span>
        // 规格图（本地落盘优先，无本地用源图），点击可放大
        const imgUrl = row.sku.local_sku_image_path
          ? `/files/${row.sku.local_sku_image_path}`
          : row.sku.source_sku_image_url
        // 规格逐项换行显示，最多 4 项（超出在 Tooltip 看全部）
        const specArr = (row.sku.work_spec?.length ? row.sku.work_spec : row.sku.source_spec) ?? []
        const items = specArr.slice(0, 4)
        return (
          <Tooltip title={row.sku.spec_display}>
            <div className="cellwrap">
              {imgUrl && (
                <Image
                  src={imgUrl}
                  width={30}
                  height={30}
                  style={{ borderRadius: 8, objectFit: 'cover', flexShrink: 0 }}
                  preview={{ src: imgUrl }}
                />
              )}
              <div style={{ minWidth: 0 }}>
                <div className="tag mono" style={{ height: 17, lineHeight: '17px', padding: '0 5px', marginBottom: 3 }}>
                  {row.sku.internal_sku_code}
                </div>
                {items.length ? (
                  <div style={{ lineHeight: '17px', color: 'var(--label-2)' }}>
                    {items.map((it, i) => <div key={i}>{it.name}：{it.value}</div>)}
                    {specArr.length > 4 && <div style={{ color: 'var(--label-4)' }}>+{specArr.length - 4} 项…</div>}
                  </div>
                ) : <span className="mute">-</span>}
              </div>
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
      render: (row) => (row.sku ? <StockTag status={row.sku.stock_status} stock={row.sku.source_stock} /> : <span className="mute">-</span>),
    },
    {
      key: 'sales',
      title: '销量',
      width: W.sales,
      align: 'right',
      span: 'product',
      render: (row) => {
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
      render: (row) => (row.sku
        ? <span className="num-cell price-source">{row.sku.source_unit_price_cents != null ? fmt(row.sku.source_unit_price_cents) : '-'}</span>
        : <span className="mute">-</span>),
    },
    {
      key: 'shipping',
      title: '运费',
      width: W.freight,
      align: 'right',
      span: 'product',
      render: (row) => {
        const p = row.product
        const src = p.source_shipping_fee_cents
        const addon = p.shipping_addon_cents ?? 0
        // 只读展示：源运费+运费叠加（源运费在详情抽屉编辑）
        return (
          <Tooltip title={`源运费 ${src != null ? (src / 100).toFixed(2) : '?'} + 运费叠加 ${(addon / 100).toFixed(2)}；点「详情」可编辑源运费`}>
            <span className="num-cell price-ship">
              {src != null ? fmt(src) : '?'}
              <span style={{ color: 'var(--label-4)' }}> +{(addon / 100).toFixed(2)}</span>
            </span>
          </Tooltip>
        )
      },
    },
    {
      key: 'list',
      title: '定价',
      width: W.list,
      align: 'right',
      cls: 'acc',
      render: (row) => {
        if (!row.sku) return <span className="mute">-</span>
        return row.sku.list_price_cents != null
          ? <span className="num-cell price-list">{fmt(row.sku.list_price_cents)}</span>
          : <span className="blank">未定价</span>
      },
    },
    {
      key: 'landed',
      title: '到手价',
      width: W.landed,
      align: 'right',
      render: (row) => {
        const v = row.sku?.pricing.sale_price_cents
        return <span className="num-cell price-final">{v != null ? fmt(v) : '-'}</span>
      },
    },
    {
      key: 'discount',
      title: '优惠',
      width: W.discount,
      align: 'right',
      render: (row) => {
        const v = row.sku?.pricing.discount_total_cents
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
        const v = row.sku?.pricing.total_cost_cents
        return <span className="num-cell price-cost">{v != null ? fmt(v) : '-'}</span>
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
        const item = row.sku?.pricing.cost_items?.[i]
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
      width: W.profit,
      align: 'right',
      cls: 'calc',
      render: (row) => {
        const v = row.sku?.pricing.profit_cents
        return (
          <span className="num-cell price-profit" style={{ color: v != null ? marginColor(row.sku?.pricing.margin) : undefined }}>
            {v != null ? fmt(v) : '-'}
          </span>
        )
      },
    },
    {
      key: 'margin',
      title: '利润率',
      width: W.margin,
      align: 'right',
      cls: 'calc',
      render: (row) => {
        const v = row.sku?.pricing.margin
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
        const v = row.sku?.pricing.recommended_min_list_price_cents
        return <span className="num-cell price-suggest">{v != null ? fmt(v) : '-'}</span>
      },
    },
    {
      key: 'below',
      title: '低于建议',
      width: W.below,
      render: (row) => (row.sku?.pricing.below_min ? <span className="pill red no-dot">偏低</span> : null),
    },
    {
      key: 'actions',
      title: '操作',
      width: W.act,
      stick: 'right',
      span: 'product',
      render: (row) => (
        <div className="row-act">
          <button type="button" className="txt" onClick={() => setDrawerId(row.product.id)}>详情</button>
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
        </div>
      ),
    },
  ]

  /** 表格总宽 = 各列宽之和（冻结列偏移也由它推导） */
  const tableWidth = columns.reduce((s, c) => s + c.width, 0)

  /** 单元格的冻结样式与类名 */
  const cellProps = (col: Col, row: Row) => {
    const cls: string[] = []
    const style: React.CSSProperties = {}
    if (col.align === 'right') cls.push('right')
    if (col.align === 'center') cls.push('center')
    if (col.cls) cls.push(...col.cls.split(' '))
    if (col.stick === 'left') { cls.push('stick'); style.left = col.key === 'img' ? LEFT_IMG : 0 }
    else if (col.stick === 'last') { cls.push('stick', 'last'); style.left = LEFT_CODE }
    else if (col.stick === 'right') { cls.push('stick-r', 'first'); style.right = 0 }
    // 商品级单元格被 rowSpan 合并成一组，内容顶端对齐才像是「组头」
    if (col.span === 'product') cls.push('pspan')
    return { className: cls.join(' ') || undefined, style: Object.keys(style).length ? style : undefined }
  }

  // ---------- 批量操作 ----------
  const modalRef = { current: undefined as number | undefined }

  const bulk = (action: string, params: Record<string, unknown> = {}, tip: string) => {
    bulkUpdate.mutate(
      { action, product_ids: selectedProductIds, params },
      {
        onSuccess: () => { message.success(tip); setSelectedRowKeys([]) },
        onError: (e) => message.error(e.message),
      },
    )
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
    modal.confirm({
      title: `批量删除 ${selectedProductIds.length} 个商品？`,
      content: '商品数据与图片将移入回收目录，此操作不可撤销。',
      okButtonProps: { danger: true },
      onOk: () => bulk('delete', {}, '已批量删除'),
    })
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
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const firstRows = rows.filter((r) => r.isFirst)
  const allSelected = firstRows.length > 0 && firstRows.every((r) => selectedRowKeys.includes(r.key))

  /** 冻结列滚动影：左侧在有横向滚动时浮现，右侧在还没滚到底时浮现 */
  const syncScrollShadow = () => {
    const el = wrapRef.current
    if (!el) return
    el.classList.toggle('scrolled', el.scrollLeft > 4)
    el.classList.toggle('scrolled-x', el.scrollLeft < el.scrollWidth - el.clientWidth - 4)
  }
  useEffect(syncScrollShadow, [rows.length, costDetailOpen, columns.length])

  /** 页码按钮（多了折叠成 …） */
  const pageItems = useMemo(() => {
    const out: (number | '…')[] = []
    for (let i = 1; i <= pageCount; i++) {
      if (i === 1 || i === pageCount || Math.abs(i - pageNum) <= 1) out.push(i)
      else if (out[out.length - 1] !== '…') out.push('…')
    }
    return out
  }, [pageCount, pageNum])

  return (
    <div className="scroller tight">
      {/* ── 筛选工具栏 ── */}
      <div className="toolbar">
        <label className="search">
          <SearchOutlined style={{ fontSize: 13 }} />
          <input
            placeholder="搜索货号 / 商品标题 / SKU / 供应商"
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
            style={{ width: 118 }}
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
            style={{ width: 132 }}
            mode="multiple"
            maxTagCount={0}
            options={[
              { value: 'margin', label: '加成率低于目标' },
              { value: 'override', label: '有参数覆盖' },
              { value: 'unorganized', label: '未整理' },
            ]}
            value={[
              filters.margin_below_target ? 'margin' : null,
              filters.has_override ? 'override' : null,
              filters.unorganized ? 'unorganized' : null,
            ].filter(Boolean) as string[]}
            onChange={(vals) => setFilter({
              margin_below_target: vals.includes('margin'),
              has_override: vals.includes('override'),
              unorganized: vals.includes('unorganized'),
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
              setFilters({ sort: 'created_desc', page: 1, page_size: PAGE_SIZE, library })
            }}
          >
            重置
          </button>
        </div>
        <div className="grow" />
        <button
          type="button"
          className="btn sm"
          onClick={() => window.open(`/api/products/export?library=${library}`, '_blank')}
        >
          导出表格
        </button>
        <button
          type="button"
          className="btn sm"
          onClick={() => {
            if (allSelected) setSelectedRowKeys([])
            else setSelectedRowKeys(firstRows.map((r) => r.key))
          }}
        >
          {allSelected ? '取消全选' : '全选本页'}
        </button>
        <button
          type="button"
          className={`btn sm${costDetailOpen ? ' tinted' : ''}`}
          onClick={() => setCostDetailOpen((v) => !v)}
        >
          成本明细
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

      {/* ── 统计 + 批量操作 ── */}
      <div className="tool-row2">
        <span className="pill gray no-dot">{total} 个商品 · {rows.filter((r) => !r.moreRow && r.sku).length} 个 SKU（本页）</span>
        <span className={`pill no-dot ${selectedProductIds.length ? 'blue' : 'gray'}`}>
          已选 {selectedProductIds.length}
        </span>
        {selectedProductIds.length > 0 && (
          <>
            <div className="div" />
            <button type="button" className="btn sm" onClick={bulkSetCategory}>设置分类</button>
            <button type="button" className="btn sm" onClick={bulkSetStatus}>设置状态</button>
            <button
              type="button"
              className="btn sm tinted"
              disabled={autoPrice.isPending && !autoPriceOpen}
              onClick={openAutoPrice}
            >
              自动定价
            </button>
            <button type="button" className="btn sm" onClick={() => bulk('clear_overrides', {}, '已清除参数覆盖')}>清除覆盖</button>
            <button type="button" className="btn sm danger-ghost" onClick={bulkDelete}>删除</button>
            <button type="button" className="btn sm ghost" onClick={() => setSelectedRowKeys([])}>取消选择</button>
          </>
        )}
        <div className="grow" />
        <span style={{ fontSize: 11.5, color: 'var(--label-3)' }}>关键指标</span>
        <span className="legend" title="关键指标配色：运费=橙 · 到手价=青 · 总成本=红 · 利润=绿 · 建议价=蓝">
          <i style={{ background: 'var(--orange)' }} />
          <i style={{ background: 'var(--teal)' }} />
          <i style={{ background: 'var(--red)' }} />
          <i style={{ background: 'var(--green)' }} />
        </span>
      </div>

      {/* ── 数据表（原型 .tbl：无竖线、无斑马纹，只留发丝线；前 3 列与操作列冻结） ── */}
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
            {columns.map((c) => <col key={c.key} style={{ width: c.width }} />)}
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
              // 折叠提示行：左侧固定列留空占位，按钮对齐到「商品标题」列
              if (row.moreRow) {
                return (
                  <tr key={row.key} className="more">
                    <td className="stick colsel" style={{ left: 0 }} />
                    <td className="stick colsel" style={{ left: LEFT_IMG }} />
                    <td className="stick last" style={{ left: LEFT_CODE }} />
                    <td colSpan={columns.length - 4} style={{ paddingLeft: 12 }}>
                      {row.hiddenCount! > 0 ? (
                        <button type="button" className="more-btn" onClick={() => toggleExpand(row.product.id)}>
                          <DownOutlined style={{ fontSize: 10 }} />
                          展开其余 {row.hiddenCount} 个规格
                        </button>
                      ) : (
                        <button type="button" className="more-btn" onClick={() => toggleExpand(row.product.id)}>
                          <UpOutlined style={{ fontSize: 10 }} />
                          收起其余规格
                        </button>
                      )}
                    </td>
                    <td className="stick-r first" style={{ right: 0 }} />
                  </tr>
                )
              }
              return (
                <tr
                  key={row.key}
                  className={`${row.isFirst ? 'head' : 'child'}${row.isLast ? ' grp-end' : ''}`}
                >
                  {columns.map((c) => {
                    // 商品级列已被 rowSpan 合并到首行，子行不渲染该单元格
                    if (c.span === 'product' && !row.isFirst) return null
                    const props = cellProps(c, row)
                    const rowSpan = c.span === 'product' && row.isFirst ? row.rowCount : undefined
                    return (
                      <td key={c.key} rowSpan={rowSpan} {...props}>
                        {c.render ? c.render(row) : null}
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

      {/* ── 分页 ── */}
      <div className="pager">
        <span>共 <b className="num">{total}</b> 个商品</span>
        <span className="tag mono">每页 {PAGE_SIZE} 条</span>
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
      <ProductDetailDrawer productId={drawerId} onClose={() => setDrawerId(null)} />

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
