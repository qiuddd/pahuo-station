// 与后端序列化结构对应的类型定义
export interface SpecItem {
  name: string
  value: string
}

export interface PricingItem {
  rule_id: number
  name: string
  system_key: string | null
  amount_cents: number | null
  overridden: boolean
}

export interface PricingResult {
  list_price_cents: number | null
  discount_total_cents: number
  discount_items: PricingItem[]
  sale_price_cents: number | null
  cost_items: PricingItem[]
  total_cost_cents: number | null
  profit_cents: number | null
  margin: number | null
  recommended_min_list_price_cents: number | null
  below_min: boolean
  errors: string[]
}

// V2.1 §11：成本/优惠项新增三种计算基准（按重量 / 按市场 / 按平台）
export type CalculationBasis =
  | 'list_price' | 'sale_price' | 'none' | 'weight' | 'market' | 'platform'

export interface WeightTier {
  max_kg: number | string
  value: number
}

export type BasisConfig = {
  tiers?: WeightTier[]
  [key: string]: number | WeightTier[] | undefined
}

export interface TierPrice {
  min_qty: number | null
  max_qty: number | null
  unit_price_cents: number
}

export interface Sku {
  id: number
  internal_sku_code: string
  source_sku_id: string | null
  source_spec: SpecItem[]
  work_spec: SpecItem[]
  spec_display: string
  manual_sale_status: 'unlisted' | 'listed' | 'delisted' | 'paused'
  source_sku_image_url: string | null
  local_sku_image_path: string | null
  source_unit_price_cents: number | null
  source_stock: number | null
  stock_status: 'in_stock' | 'low_stock' | 'out_of_stock' | 'unknown'
  tier_prices: TierPrice[] | null
  list_price_cents: number | null
  pricing: PricingResult
}

export interface ImageInfo {
  id: number
  image_type: 'main' | 'detail'
  source_url: string | null
  url: string | null
  sort_order: number
}

export interface EffectiveRule {
  id: number
  name: string
  rule_group: 'discount' | 'cost'
  calculation_type: 'fixed_amount' | 'percentage' | 'system_formula'
  calculation_basis: 'list_price' | 'sale_price' | 'none'
  value: number
  enabled: boolean
  system_key: string | null
  overridden: boolean
}

export interface PriceRange {
  min: number | null
  max: number | null
}

export interface Product {
  id: number
  product_code: string
  category: { id: number; name: string } | null
  supplier: { id: number; shop_name: string | null; company_name: string | null } | null
  manual_sale_status: 'unlisted' | 'listed' | 'delisted' | 'paused'
  effective_status: string
  source_platform: string
  source_product_id: string | null
  source_url: string | null
  source_title: string | null
  source_description: string | null
  source_attributes: Record<string, string> | null
  /** 商品属性模块（v0.2.5，抽屉「商品属性」页签用） */
  attr_table: AttrTable | null
  /** 包装信息模块（v0.2.5，抽屉「包装信息」页签用） */
  packaging: PackagingTable | null
  source_weight: string | null
  source_min_order_quantity: number | null
  source_product_status: string | null
  source_shipping_fee_cents: number | null
  shipping_addon_cents: number
  source_currency: string
  source_video_url: string | null
  local_video_url: string | null
  sales_text: string | null
  sales_count: number | null
  work_title: string | null
  work_description: string | null
  notes: string | null
  main_image_url: string | null
  main_image_count: number
  detail_image_count: number
  is_priced: boolean
  is_organized: boolean
  has_override: boolean
  override_rules: { rule_definition_id: number; override_value: number | null; enabled_override: boolean | null }[]
  created_at: string | null
  updated_at: string | null
  stock_summary: {
    total_skus: number
    min_stock: number | null
    unknown_count: number
    out_count: number
  }
  sku_status_summary: {
    listed: number
    total: number
  }
  price_range: {
    source: PriceRange
    suggested: PriceRange
    cost: PriceRange
  }
  skus: Sku[]
  images?: ImageInfo[]
  effective_rules?: EffectiveRule[]
  // V2.1：就绪度列 + 数据陈旧标记（列表接口会带）
  readiness?: Record<string, ReadinessBrief> & { not_ready?: boolean }
  active_platform?: string
  stale_source?: boolean
  /** 商品库顶部选了某个方案时，这一行来自哪个方案（exists=false 表示这个商品还没建该方案） */
  plan?: {
    exists: boolean
    id?: number
    platform?: string
    label?: string
    status?: DraftStatus
    currency?: string
    listed_count?: number
    total_count?: number
    ready_score?: number | null
    title?: string | null
    description?: string | null
  } | null
  /** 当前商品是否有可撤销的素材传回批次（由 latest-undo 接口单独查询） */
  undo_batch?: string | null
}

export interface ProductListResponse {
  items: Product[]
  total: number
  page: number
  page_size: number
  sort: string
}

export interface Category {
  id: number
  name: string
  sort_order: number
  code_prefix: string | null
  product_count: number
}

export interface PricingRule {
  id: number
  name: string
  rule_group: 'discount' | 'cost'
  calculation_type: 'fixed_amount' | 'percentage' | 'system_formula'
  calculation_basis: CalculationBasis
  default_value: number
  enabled: boolean
  sort_order: number
  system_key: string | null
  basis_config?: BasisConfig | null
  is_cross_border?: boolean
}

export interface AppSettings {
  low_stock_threshold: number
  target_margin_bps: number
  exchange_rate_usd: number
  price_rounding_step_cents: number
  return_rate_bps: number
  return_loss_per_order_cents: number
  exchange_rate: number
  exchange_rate_date: string | null
  exchange_rate_mode: 'auto' | 'manual'
  backup_keep_count: number
  backup_dir: string | null
  firecrawl_fallback_1688: boolean
  skip_1688_human_verification: boolean
  // V2.1
  price_rounding_strategy: PriceRoundingStrategy
  stale_source_days: number
  default_platform: string
}

export type PriceRoundingStrategy =
  | 'step' | 'integer' | 'x99' | 'x9' | 'currency_tier'

export const ROUNDING_LABELS: Record<PriceRoundingStrategy, string> = {
  step: '按价格步长取整',
  integer: '取整元',
  x99: '.99 结尾',
  x9: '.9 结尾',
  currency_tier: '按货币档位',
}

export interface ImportJobItem {
  id: number
  source_url: string
  status: 'pending' | 'scraping' | 'success' | 'partial' | 'duplicate' | 'human_required' | 'failed'
  product_id: number | null
  product_code: string | null
  error_code: string | null
  error_message: string | null
  /** V2.1 F18：疑似已导入的提示（不阻断导入） */
  duplicate_hint: string | null
}

export interface ImportJob {
  id: number
  status: 'pending' | 'running' | 'paused_for_human' | 'completed' | 'completed_with_errors' | 'failed'
  total_count: number
  success_count: number
  failed_count: number
  duplicate_count: number
  current_index: number
  current_url: string | null
  current_title: string | null
  current_stage: string | null
  started_at: string | null
  completed_at: string | null
  items: ImportJobItem[]
}

export interface AutoPriceRow {
  product_id: number
  product_code: string
  sku_id: number
  sku_code: string
  old_list_price_cents: number | null
  new_list_price_cents: number | null
  reason: string | null
}

export interface BackupInfo {
  name: string
  size_bytes: number
  created_at: string
}

/** 商品属性模块（v0.2.5）：高亮卖点 + 键值属性表 */
export interface AttrTable {
  highlights: { name: string; value: string }[]
  items: { name: string; value: string }[]
}

/** 包装信息模块（v0.2.5）：商品件重尺表（列名原样保留，前端按 headers 动态渲染） */
export interface PackagingTable {
  headers: string[]
  rows: string[][]
}

export const SALE_STATUS_LABELS: Record<string, string> = {
  unlisted: '未上架',
  listed: '已上架',
  delisted: '下架',
  paused: '暂停销售',
  out_of_stock: '缺货',
}

// ============ V2.1 上架前准备工作台 ============

/** 平台定义与字段限制（可配置，不硬编码） */
export interface PlatformTemplate {
  id: number
  code: string
  label: string
  title_max: number
  subtitle_max: number
  description_max: number
  main_image_min: number
  detail_image_min: number
  currency: string
  market: string
  require_latin_spec: boolean
  enabled: boolean
  sort_order: number
}

export type DraftStatus = 'draft' | 'ready' | 'exported' | 'listed'

export const DRAFT_STATUS_LABELS: Record<DraftStatus, string> = {
  draft: '草稿',
  ready: '已就绪',
  exported: '已导出',
  listed: '已上架',
}

export const ASSET_TYPE_LABELS: Record<string, string> = {
  main: '主图',
  detail: '详情图',
  spec: '规格图',
  video: '视频',
}

/** 方案里的图片记录（image_id=引用基础素材共享文件；local_path 在 platform/ 下=方案专属） */
export interface DraftImage {
  id: number
  image_type: 'main' | 'detail' | 'spec' | 'video'
  image_id: number | null
  local_path: string | null
  spec_value: string | null
  sort_order: number
  url: string | null
  own: boolean
}

/** 方案里的规格行：在基础 SKU 上叠加「本平台要不要上、卖多少钱、怎么写规格」 */
export interface DraftSku extends Sku {
  draft_sku_id: number | null
  is_listed: boolean
  draft_price_cents: number | null
  draft_stock: number | null
  spec_text_override: string | null
  platform_sku_code: string | null
  draft_note: string | null
  localized_spec: SpecItem[]
  spec_image_url: string | null
  source_out_of_stock: boolean
  draft_suggested_cents: number | null
  draft_below_min: boolean
}

export interface PlatformDraft {
  id: number
  product_id: number
  platform: string
  platform_label: string
  title: string | null
  subtitle: string | null
  description: string | null
  spec_text: Record<string, string>
  default_price_cents: number | null
  currency: string
  default_stock: number | null
  status: DraftStatus
  ready_score: number | null
  note: string | null
  skus: DraftSku[]
  images: DraftImage[]
  listed_count: number
  total_count: number
}

export interface SpecDim {
  name: string
  values: string[]
}

export interface ProductPlans {
  templates: PlatformTemplate[]
  drafts: PlatformDraft[]
  spec_dims: SpecDim[]
  default_platform: string
}

/** 就绪度体检（V2.1 §10） */
export interface ReadinessItem {
  key: string
  passed: boolean
  weight: number
  detail: string
}

export interface ReadinessResult {
  score: number
  items: ReadinessItem[]
  listed_count: number
  total_count: number
  draft_id?: number
  platform: string
  platform_label: string
}

export const READINESS_LABELS: Record<string, string> = {
  title: '有标题',
  description: '有详情描述',
  spec_localized: '规格文案已平台化',
  has_listed: '有上架规格',
  spec_images: '上架规格都有规格图',
  priced: '有定价',
  price_ok: '定价不低于建议价',
  main_images: '主图数量达标',
  detail_replaced: '详情图已替换',
}

export interface ReadinessBrief {
  score: number
  status: DraftStatus
  listed: number
  total: number
}

/** 货源监看一行（一行一个货源） */
export interface MonitorRow {
  product_id: number
  product_code: string
  title: string | null
  library: 'domestic' | 'overseas'
  offer_id: number
  is_primary: boolean
  is_cheapest: boolean
  supplier_name: string | null
  source_url: string | null
  source_price_cents: number | null
  price_delta_cents: number | null
  shipping_fee_cents: number | null
  shipping_delta_cents: number | null
  stock: number | null
  upstream_status: string | null
  last_captured_at: string | null
  stale: boolean
  out_of_stock: boolean
  /** 规格级汇总：不用展开就能看出有没有个别规格断货/变价 */
  total_specs?: number
  out_of_stock_specs?: number
  out_of_stock_names?: string[]
  price_changed_specs?: number
  changed_names?: string[]
}

export interface MonitorResponse {
  items: MonitorRow[]
  total: number
  stale_days: number
}

export interface ChangeLogRow {
  id: number
  product_id: number
  product_code: string
  title: string | null
  library: 'domestic' | 'overseas'
  changed_at: string | null
  change_type: string
  change_label: string
  severity: 'important' | 'notice' | 'good'
  severity_label: string
  before: string | null
  after: string | null
  note: string | null
}

export interface RefreshResult {
  product_id: number
  product_code: string
  old_price_cents: number | null
  new_price_cents: number | null
  old_shipping_cents: number | null
  new_shipping_cents: number | null
  old_status: string | null
  new_status: string | null
  added_skus: number
  spec_count_before: number
  spec_count_after: number
  changes: string[]
  change_labels: string[]
  missing_fields?: string[]
}

export interface RefreshStatus {
  status: 'idle' | 'running' | 'done' | 'cancelled'
  total: number
  done: number
  current_code: string | null
  stage: string
  remaining: number
  eta_minutes: number
  results: RefreshResult[]
  errors: { product_id: number; product_code: string; error: string }[]
  started_at: string | null
  finished_at: string | null
}

/** 备选货源（V2.1 §8） */
export interface SupplierOffer {
  id: number
  product_id: number
  supplier_id: number | null
  supplier_name: string | null
  source_url: string | null
  source_price_cents: number | null
  shipping_fee_cents: number | null
  stock: number | null
  is_primary: boolean
  is_cheapest: boolean
  last_captured_at: string | null
  note: string | null
}

export interface SupplierRow {
  id: number
  shop_name: string | null
  company_name: string | null
  shop_url: string | null
  shop_id: string | null
  product_count: number
  capture_count: number
  price_up_30d: number
  out_of_stock_30d: number
  notes: string | null
}

/** 图片体检（F16） */
export interface ImageAuditIssue {
  kind: 'missing' | 'small' | 'duplicate' | 'chinese_suspect'
  level: 'red' | 'note'
  label: string
  detail: string
}

export interface ImageAuditResult {
  product_id: number
  product_code: string
  overseas: boolean
  platform: string | null
  total_images: number
  counts: {
    missing: number
    small: number
    duplicate: number
    chinese_suspect: number
  }
  problems: number
  issues: ImageAuditIssue[]
  note: string
}

/** 文案合规检查（F17） */
export interface TextAuditIssue {
  kind: 'extreme' | 'sensitive' | 'cjk_left' | 'title_too_long'
  level: 'red' | 'note'
  field: string
  detail: string
  word?: string
}

export interface TextAuditResult {
  product_id: number
  product_code: string
  overseas: boolean
  platform: string | null
  title_length: number
  title_max: number | null
  extreme_count: number
  sensitive_count: number
  cjk_count: number
  issues: TextAuditIssue[]
  ok: boolean
}

/** 同款重复（F18） */
export interface DuplicateGroup {
  reason: 'main_image' | 'title'
  reason_label: string
  products: {
    id: number
    product_code: string
    title: string | null
    library: string
    main_image_url: string | null
    sku_count: number
  }[]
}

/** 顶部「当前方案」切换条的数据源：本库**实际建过**方案的平台
 *  （v0.2.3 用户口径：方案全部由用户自己新建，一个没建时切换条不出现） */
export interface PlanPlatformSummary {
  platform: string
  label: string
  count: number
}

/** 商品库概览条（F19） */
export interface OverviewCounts {
  total: number
  not_ready: number
  stale: number
  loss: number
  missing_images: number
  platform: string
  stale_days: number
  ready_threshold: number
  plan_platforms: PlanPlatformSummary[]
}

/** 素材包传回预览（F5） */
export interface AssetPreview {
  product_code: string
  target: 'base' | 'draft'
  main: number
  detail: number
  spec: number
  video: number
  total: number
  missing_spec_values: string[]
  warnings: string[]
  ok: boolean
}

export interface AssetImportResult {
  batch_id: string
  target: string
  imported: { main: number; detail: number; spec: number; video: number }
  missing_spec_values: string[]
  trashed: number
  messages: string[]
}
