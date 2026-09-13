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
  calculation_basis: 'list_price' | 'sale_price' | 'none'
  default_value: number
  enabled: boolean
  sort_order: number
  system_key: string | null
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
}

export interface ImportJobItem {
  id: number
  source_url: string
  status: 'pending' | 'scraping' | 'success' | 'partial' | 'duplicate' | 'human_required' | 'failed'
  product_id: number | null
  product_code: string | null
  error_code: string | null
  error_message: string | null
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

export const SALE_STATUS_LABELS: Record<string, string> = {
  unlisted: '未上架',
  listed: '已上架',
  delisted: '下架',
  paused: '暂停销售',
  out_of_stock: '缺货',
}
