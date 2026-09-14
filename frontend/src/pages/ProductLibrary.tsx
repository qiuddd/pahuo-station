import { useMemo, useState } from 'react'
import {
  App, Button, Checkbox, Image, Input, Modal, Pagination, Popconfirm, Select, Space, Table, Tag, Tooltip,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  CaretRightOutlined, DeleteOutlined, DownOutlined, DownloadOutlined, ReloadOutlined, SearchOutlined,
  SlidersOutlined, ThunderboltOutlined, UpOutlined,
} from '@ant-design/icons'
import {
  useAutoPrice, useBulkUpdate, useCategories, useDeleteProduct, usePatchProduct,
  useProducts, type ProductFilters,
} from '../api/hooks'
import type { Product, Sku } from '../api/types'
import { SALE_STATUS_LABELS } from '../api/types'
import StatusTag, { StockTag } from '../components/StatusTag'
import { fmtMargin, marginColor } from '../utils/format'
import { useCurrency } from '../utils/currency'
import ProductDetailDrawer from './ProductDetailDrawer'

interface Row {
  key: string
  product: Product
  sku: Sku | null
  isFirst: boolean
  rowCount: number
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

  const costDetailColumns: ColumnsType<Row> = costItems.map((c, i) => ({
    title: c.name,
    key: `cost_${i}`,
    width: 72,
    align: 'right',
    className: 'col-cost',
    render: (_: unknown, row: Row) => {
      const item = row.sku?.pricing.cost_items?.[i]
      return (
        <span className="num-cell price-hint">
          {item?.amount_cents != null ? fmt(item.amount_cents) : '-'}
          {item?.overridden ? <Tag style={{ marginLeft: 2, fontSize: 10, lineHeight: '16px', padding: '0 3px' }}>覆</Tag> : null}
        </span>
      )
    },
  }))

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

  const rowSpanCell = (row: Row) => ({
    rowSpan: row.isFirst ? row.rowCount : 0,
  })

  /** 折叠提示行（从第 4 列起整行合并显示按钮；避开 fixed 列与 rowSpan 的错位问题） */
  const withMoreRowColspan = (cols: ColumnsType<Row>): ColumnsType<Row> =>
    cols.map((col, idx) => ({
      ...col,
      onCell: (row: Row) => {
        if (row.moreRow) {
          return idx === 3 ? { colSpan: cols.length - 3 } : { colSpan: 0 }
        }
        return typeof col.onCell === 'function' ? col.onCell(row) : {}
      },
    }))

  const columns: ColumnsType<Row> = [
    {
      // 商品级选择框：rowSpan 合并，一个商品一个框（表头支持全选/半选）
      title: () => {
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
      },
      key: 'select',
      width: 32,
      fixed: 'left',
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
        if (!row.isFirst) return null
        return (
          <Checkbox
            checked={selectedRowKeys.includes(row.key)}
            onChange={(e) => toggleProductRow(row, e.target.checked)}
          />
        )
      },
    },
    {
      title: '图片',
      key: 'img',
      width: 66,
      align: 'center',
      fixed: 'left',
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
        const p = row.product
        if (!p.main_image_url) return <div style={{ width: 52, height: 52, background: '#f5f5f5', borderRadius: 4, lineHeight: '52px', textAlign: 'center', fontSize: 11, color: '#bbb' }}>无图</div>
        return (
          <Image
            src={p.main_image_url}
            width={52}
            height={52}
            style={{ objectFit: 'cover', borderRadius: 4 }}
            preview={false}
            onClick={() => setDrawerId(p.id)}
          />
        )
      },
    },
    {
      title: '货号',
      dataIndex: ['product', 'product_code'],
      width: 90,
      fixed: 'left',
      onCell: rowSpanCell,
      render: (v: string, row: Row) => {
        // 折叠提示行的按钮在「商品标题」列（货号列已固定，合并跨列会错位）
        if (row.moreRow) return null
        return <a onClick={() => setDrawerId(row.product.id)} style={{ fontWeight: 600 }}>{v}</a>
      },
    },
    {
      title: '商品标题',
      key: 'title',
      width: 240,
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
        if (row.moreRow) {
          // 折叠提示行：整行合并显示展开/收起按钮（colSpan 见 withMoreRowColspan）
          return row.hiddenCount! > 0 ? (
            <Button
              size="small"
              type="link"
              icon={<DownOutlined />}
              onClick={(e) => { e.stopPropagation(); toggleExpand(row.product.id) }}
            >
              展开其余 {row.hiddenCount} 个规格
            </Button>
          ) : (
            <Button
              size="small"
              type="link"
              icon={<UpOutlined />}
              onClick={(e) => { e.stopPropagation(); toggleExpand(row.product.id) }}
            >
              收起
            </Button>
          )
        }
        // 外围表格只读；标题文案在详情抽屉编辑
        return (
          <span style={{ color: row.product.work_title ? undefined : '#bbb' }}>
            {row.product.work_title || <i>未填写</i>}
          </span>
        )
      },
    },
    {
      title: '分类',
      key: 'category',
      width: 110,
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => (
        <Select
          size="small"
          allowClear
          placeholder="分类"
          className={row.product.category ? `cat-select cat-tint-${row.product.category.id % 8}` : 'cat-select'}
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
      title: '状态',
      key: 'status',
      width: 116,
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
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
                <div
                  style={{
                    fontSize: 11, lineHeight: '16px', marginTop: 1,
                    color: summary.listed > 0 ? '#389e0d' : '#bbb',
                    fontWeight: summary.listed > 0 ? 600 : 400,
                  }}
                >
                  已上架 {summary.listed}/{summary.total} 款
                </div>
              </Tooltip>
            )}
          </div>
        )
      },
    },
    {
      title: '供应商',
      key: 'supplier',
      width: 130,
      onCell: rowSpanCell,
      ellipsis: true,
      render: (_: unknown, row: Row) => row.product.supplier?.shop_name || row.product.supplier?.company_name || '-',
    },
    {
      title: '来源链接',
      key: 'source_link',
      width: 90,
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
        const u = row.product.source_url
        if (!u) return '-'
        const PLATFORM_LABELS: Record<string, string> = {
          '1688': '1688', amazon: '亚马逊', ebay: 'eBay', manual: '手工',
        }
        const label = PLATFORM_LABELS[row.product.source_platform] ?? row.product.source_platform
        return (
          <Tooltip title={u}>
            <a href={u} target="_blank" rel="noreferrer">{label}</a>
          </Tooltip>
        )
      },
    },
    {
      title: 'SKU / 规格',
      key: 'sku',
      width: 190,
      render: (_: unknown, row: Row) => {
        if (!row.sku) return <Tag>无 SKU</Tag>
        // 规格图（本地落盘优先，无本地用源图），点击可放大
        const imgUrl = row.sku.local_sku_image_path
          ? `/files/${row.sku.local_sku_image_path}`
          : row.sku.source_sku_image_url
        // 规格逐项换行显示，最多 4 项（超出在 Tooltip 看全部）
        const specArr = (row.sku.work_spec?.length ? row.sku.work_spec : row.sku.source_spec) ?? []
        const items = specArr.slice(0, 4)
        return (
          <Tooltip title={row.sku.spec_display}>
            <div style={{ display: 'flex', gap: 6, alignItems: 'flex-start' }}>
              {imgUrl && (
                <Image
                  src={imgUrl}
                  width={30}
                  height={30}
                  style={{ borderRadius: 4, objectFit: 'cover', flexShrink: 0 }}
                  preview={{ src: imgUrl }}
                />
              )}
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 12, color: '#888' }}>{row.sku.internal_sku_code}</div>
                {items.length ? (
                  <div style={{ lineHeight: '18px' }}>
                    {items.map((it, i) => (
                      <div key={i}>{it.name}：{it.value}</div>
                    ))}
                    {specArr.length > 4 && (
                      <div style={{ color: '#999' }}>+{specArr.length - 4} 项…</div>
                    )}
                  </div>
                ) : '-'}
              </div>
            </div>
          </Tooltip>
        )
      },
    },
    {
      title: '库存',
      key: 'stock',
      width: 80,
      render: (_: unknown, row: Row) => (row.sku ? <StockTag status={row.sku.stock_status} stock={row.sku.source_stock} /> : '-'),
    },
    {
      title: '销量',
      key: 'sales',
      width: 80,
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
        if (!row.isFirst) return null
        const t = row.product.sales_text
        return t ? (
          <Tooltip title={row.product.sales_count != null ? `约 ${row.product.sales_count.toLocaleString()} 件` : t}>
            <span style={{ color: '#555' }}>{t}</span>
          </Tooltip>
        ) : (
          <span style={{ color: '#bbb' }}>无</span>
        )
      },
    },
    {
      title: '货源价',
      key: 'source_price',
      width: 80,
      align: 'right',
      className: 'col-price group-start',
      render: (_: unknown, row: Row) => (row.sku ? (
        <span className="num-cell price-source">{row.sku.source_unit_price_cents != null ? fmt(row.sku.source_unit_price_cents) : '-'}</span>
      ) : '-'),
    },
    {
      title: '运费',
      key: 'shipping',
      width: 100,
      align: 'right',
      className: 'col-cost group-start',
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => {
        if (!row.isFirst) return null
        const p = row.product
        const src = p.source_shipping_fee_cents
        const addon = p.shipping_addon_cents ?? 0
        // 只读展示：源运费+运费叠加（源运费在详情抽屉编辑）
        return (
          <Tooltip title={`源运费 ${src != null ? (src / 100).toFixed(2) : '?'} + 运费叠加 ${(addon / 100).toFixed(2)}；点「详情」可编辑源运费`}>
            <span className="num-cell price-ship">
              {src != null ? fmt(src) : '?'}
              <span style={{ color: '#999' }}>+{(addon / 100).toFixed(2)}</span>
            </span>
          </Tooltip>
        )
      },
    },
    {
      title: '定价',
      key: 'list_price',
      width: 100,
      align: 'right',
      className: 'col-price',
      render: (_: unknown, row: Row) => (row.sku ? (
        <span className="num-cell price-list">
          {row.sku.list_price_cents != null ? fmt(row.sku.list_price_cents) : (
            <span className="price-none">未定价</span>
          )}
        </span>
      ) : '-'),
    },
    {
      title: '到手价',
      key: 'sale_price',
      width: 80,
      align: 'right',
      className: 'col-price',
      render: (_: unknown, row: Row) => {
        const v = row.sku?.pricing.sale_price_cents
        return <span className="num-cell price-final">{v != null ? fmt(v) : '-'}</span>
      },
    },
    {
      title: '优惠',
      key: 'discount',
      width: 70,
      align: 'right',
      className: 'col-hint group-start',
      render: (_: unknown, row: Row) => {
        const v = row.sku?.pricing.discount_total_cents
        return <span className="num-cell price-hint">{v ? `-${fmt(v)}` : '-'}</span>
      },
    },
    {
      title: (
        <span
          className="cost-expand"
          onClick={() => setCostDetailOpen((v) => !v)}
          title={costDetailOpen ? '点击折叠成本明细列' : '点击向右展开成本明细列'}
        >
          <CaretRightOutlined
            rotate={costDetailOpen ? 90 : 0}
            style={{ fontSize: 11, color: costDetailOpen ? '#d46808' : '#bbb', marginRight: 3 }}
          />
          <span style={{ color: '#ad4e00' }}>总成本</span>
        </span>
      ),
      key: 'total_cost',
      width: 90,
      align: 'right',
      className: 'col-cost',
      render: (_: unknown, row: Row) => {
        const v = row.sku?.pricing.total_cost_cents
        return <span className="num-cell price-cost">{v != null ? fmt(v) : '-'}</span>
      },
    },
    ...(costDetailOpen ? costDetailColumns : []),
    {
      title: '利润',
      key: 'profit',
      width: 80,
      align: 'right',
      className: 'col-profit group-start',
      render: (_: unknown, row: Row) => {
        const v = row.sku?.pricing.profit_cents
        return <span className="num-cell" style={{ color: marginColor(row.sku?.pricing.margin), fontWeight: 700 }}>{v != null ? fmt(v) : '-'}</span>
      },
    },
    {
      title: '利润率',
      key: 'margin',
      width: 75,
      align: 'right',
      className: 'col-profit',
      render: (_: unknown, row: Row) => {
        const v = row.sku?.pricing.margin
        return <span className="num-cell" style={{ color: marginColor(v), fontWeight: 700 }}>{fmtMargin(v)}</span>
      },
    },
    {
      title: '建议最低价',
      key: 'suggested',
      width: 85,
      align: 'right',
      className: 'col-hint group-start',
      render: (_: unknown, row: Row) => {
        const v = row.sku?.pricing.recommended_min_list_price_cents
        return <span className="num-cell price-hint">{v != null ? fmt(v) : '-'}</span>
      },
    },
    {
      title: '低于建议',
      key: 'below_min',
      width: 70,
      className: 'col-hint',
      render: (_: unknown, row: Row) => (row.sku?.pricing.below_min ? <Tag color="red">偏低</Tag> : null),
    },
    {
      title: '操作',
      key: 'actions',
      width: 90,
      fixed: 'right',
      onCell: rowSpanCell,
      render: (_: unknown, row: Row) => (
        <Space size={0}>
          <Button size="small" type="link" onClick={() => setDrawerId(row.product.id)}>
            详情
          </Button>
          <Popconfirm
            title={`删除商品 ${row.product.product_code}？`}
            description="商品数据与图片将移入回收目录"
            onConfirm={() => deleteProduct.mutate(row.product.id, {
              onSuccess: () => message.success('已删除'),
              onError: (e) => message.error(e.message),
            })}
          >
            <Button size="small" type="link" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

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

  return (
    <div>
      {/* 工具栏 + 批量操作栏：sticky 常驻顶部，滚表格时筛选/操作始终可用 */}
      <div className="lib-toolbar">
      <Space wrap style={{ marginBottom: 8 }}>
        <Input
          allowClear
          prefix={<SearchOutlined />}
          placeholder="搜索货号/标题/SKU/供应商"
          style={{ width: 260 }}
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          onPressEnter={doSearch}
        />
        <Select
          allowClear
          placeholder="分类"
          style={{ width: 130 }}
          value={filters.category_id}
          options={(categories ?? []).map((c) => ({ value: c.id, label: `${c.name}(${c.product_count})` }))}
          onChange={(v) => setFilter({ category_id: v ?? undefined })}
        />
        <Select
          allowClear
          placeholder="状态"
          style={{ width: 100 }}
          value={filters.status}
          options={Object.entries(SALE_STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          onChange={(v) => setFilter({ status: v ?? undefined })}
        />
        <Select
          allowClear
          placeholder="库存"
          style={{ width: 100 }}
          value={filters.stock}
          options={[{ value: 'low', label: '低库存' }, { value: 'out', label: '缺货' }]}
          onChange={(v) => setFilter({ stock: v ?? undefined })}
        />
        <Select
          allowClear
          placeholder="更多筛选"
          style={{ width: 150 }}
          suffixIcon={<SlidersOutlined />}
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
          mode="multiple"
          onChange={(vals) => setFilter({
            margin_below_target: vals.includes('margin'),
            has_override: vals.includes('override'),
            unorganized: vals.includes('unorganized'),
          })}
        />
        <Select
          style={{ width: 130 }}
          value={filters.sort}
          options={SORT_OPTIONS}
          onChange={(v) => setFilter({ sort: v })}
        />
        <Button icon={<ReloadOutlined />} onClick={() => { setSearchText(''); setFilters({ sort: 'created_desc', page: 1, page_size: PAGE_SIZE, library }) }}>
          重置
        </Button>
        <div style={{ flex: 1 }} />
        <Button
          icon={<DownloadOutlined />}
          onClick={() => window.open(`/api/products/export?library=${library}`, '_blank')}
        >
          导出表格
        </Button>
        <Button
          onClick={() => {
            const firstRows = rows.filter((r) => r.isFirst)
            const allSelected = firstRows.length > 0 && firstRows.every((r) => selectedRowKeys.includes(r.key))
            if (allSelected) {
              setSelectedRowKeys([])
            } else {
              setSelectedRowKeys(firstRows.map((r) => r.key))
            }
          }}
        >
          {rows.filter((r) => r.isFirst).length > 0 &&
            rows.filter((r) => r.isFirst).every((r) => selectedRowKeys.includes(r.key))
            ? '取消全选'
            : '全选本页'}
        </Button>
        <Button
          size="small"
          type={costDetailOpen ? 'primary' : 'default'}
          icon={<CaretRightOutlined rotate={costDetailOpen ? 90 : 0} />}
          onClick={() => setCostDetailOpen((v) => !v)}
        >
          成本明细
        </Button>
        <Select
          value={currency}
          style={{ width: 110 }}
          onChange={setCurrency}
          options={[
            { value: 'CNY', label: '¥ 人民币' },
            { value: 'AUD', label: 'A$ 澳元' },
            { value: 'USD', label: '$ 美元' },
          ]}
        />
      </Space>

      {/* 批量操作栏 */}
      {selectedProductIds.length > 0 && (
        <Space wrap style={{ marginBottom: 8, padding: '6px 12px', background: '#e6f4ff', borderRadius: 6 }}>
          <span>已选 <b>{selectedProductIds.length}</b> 个商品</span>
          <Button size="small" onClick={bulkSetCategory}>设置分类</Button>
          <Button size="small" onClick={bulkSetStatus}>设置状态</Button>
          <Button
            size="small"
            icon={<ThunderboltOutlined />}
            type="primary"
            ghost
            onClick={openAutoPrice}
            loading={autoPrice.isPending && !autoPriceOpen}
          >
            自动定价
          </Button>
          <Button size="small" onClick={() => bulk('clear_overrides', {}, '已清除参数覆盖')}>清除覆盖</Button>
          <Button size="small" danger onClick={bulkDelete}>删除</Button>
          <Button size="small" type="text" onClick={() => setSelectedRowKeys([])}>取消选择</Button>
        </Space>
      )}
      </div>

      <Table<Row>
        className="dense-table"
        size="small"
        loading={isLoading || (isFetching && !data)}
        rowKey="key"
        dataSource={rows}
        columns={withMoreRowColspan(columns)}
        scroll={{
          x: costDetailOpen ? 2070 + costItems.length * 72 : 2070,
          // 表体自己滚动 → 表头常驻；工具栏在其上方 sticky（.lib-toolbar）
          y: 'calc(100vh - 268px)',
        }}
        rowClassName={(row) => (row.moreRow ? 'more-row' : row.isFirst ? 'product-first-row' : '')}
        pagination={false}
      />

      {/* 商品级分页：数据已在后端按商品分页，行级交由表格内部折叠，禁止 antd 按行切片 */}
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 12 }}>
        <Pagination
          current={pageNum}
          pageSize={PAGE_SIZE}
          total={total}
          showTotal={(t) => `共 ${t} 个商品`}
          showSizeChanger={false}
          onChange={(page) => setFilters((f) => ({ ...f, page }))}
        />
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
        <Space style={{ marginBottom: 8 }}>
          <span>目标成本加成率：</span>
          <Select
            allowClear
            placeholder="使用全局设置"
            style={{ width: 140 }}
            value={autoMargin}
            onChange={(v) => setAutoMargin(v)}
            options={[0.3, 0.5, 1, 1.5, 2, 3].map((m) => ({ value: m, label: `${(m * 100).toFixed(0)}%` }))}
          />
          {autoPrice.data && <span>预计更新 {autoPrice.data.updated_count} 个 SKU</span>}
        </Space>
        <Table
          className="dense-table"
          size="small"
          rowKey={(r) => `${r.sku_id}`}
          dataSource={autoPrice.data?.rows ?? []}
          pagination={false}
          scroll={{ y: 380 }}
          loading={autoPrice.isPending && !autoPrice.data}
          columns={[
            { title: '商品', dataIndex: 'product_code', width: 80 },
            { title: 'SKU', dataIndex: 'sku_code', width: 100 },
            { title: '原定价', dataIndex: 'old_list_price_cents', width: 90, align: 'right', render: (v) => (v != null ? fmt(v) : '-') },
            {
              title: '新定价', dataIndex: 'new_list_price_cents', width: 90, align: 'right',
              render: (v) => (v != null ? <b>{fmt(v)}</b> : <Tag color="red">无法定价</Tag>),
            },
            { title: '说明', dataIndex: 'reason', render: (v) => v || '-' },
          ]}
        />
      </Modal>
    </div>
  )
}
