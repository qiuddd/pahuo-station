import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, qs } from './client'
import type {
  AppSettings, AssetPreview, AssetImportResult, AutoPriceRow, BackupInfo,
  Category, ChangeLogRow, DuplicateGroup, ImageAuditResult, ImportJob,
  MonitorResponse, OverviewCounts, PlatformDraft,
  PlatformTemplate, PricingRule, Product, ProductListResponse, ProductPlans,
  ReadinessResult, RefreshResult, RefreshStatus, SupplierOffer, SupplierRow,
  TextAuditResult,
} from './types'

// ---------- 查询 ----------

export interface ProductFilters {
  q?: string
  category_id?: number
  status?: string
  stock?: string
  margin_below_target?: boolean
  unorganized?: boolean
  library?: string
  // V2.1 F10/F19：就绪度 / 数据陈旧 / 亏损 / 缺图 / 疑似同款
  not_ready?: boolean
  stale_source?: boolean
  loss?: boolean
  missing_images?: boolean
  duplicate?: boolean
  platform?: string
  sort?: string
  page?: number
  page_size?: number
}

export function useProducts(filters: ProductFilters) {
  return useQuery({
    queryKey: ['products', filters],
    queryFn: () =>
      api.get<ProductListResponse>(`/api/products${qs(filters as Record<string, string | number | boolean | undefined>)}`),
    placeholderData: (prev) => prev,
  })
}

export function useProduct(id: number | null) {
  return useQuery({
    queryKey: ['product', id],
    queryFn: () => api.get<Product>(`/api/products/${id}`),
    enabled: id !== null,
  })
}

export function useCategories() {
  return useQuery({
    queryKey: ['categories'],
    queryFn: () => api.get<Category[]>('/api/categories'),
  })
}

export function useSettings() {
  return useQuery({
    queryKey: ['settings'],
    queryFn: () => api.get<AppSettings>('/api/settings'),
  })
}

export function usePricingRules(platform: string) {
  return useQuery({
    queryKey: ['pricing-rules', platform],
    queryFn: () => api.get<{ platform: string; rules: PricingRule[] }>(
      `/api/pricing-rules${qs({ platform })}`),
    select: (data) => data.rules,
    enabled: !!platform,
  })
}

export function useImportJobs(limit = 10) {
  return useQuery({
    queryKey: ['import-jobs', limit],
    queryFn: () =>
      api.get<{ id: number; status: string; total_count: number; success_count: number; failed_count: number; created_at: string | null }[]>(
        `/api/import-jobs${qs({ limit })}`),
  })
}

export interface FirecrawlUsage {
  configured: boolean
  usage: { remaining: number; plan: number; period_end: string } | null
}

export function useFirecrawlUsage() {
  return useQuery({
    queryKey: ['firecrawl-usage'],
    queryFn: () => api.get<FirecrawlUsage>('/api/import-jobs/firecrawl-usage'),
    staleTime: 60_000,
  })
}

export function useImportJob(id: number | null) {
  return useQuery({
    queryKey: ['import-job', id],
    queryFn: () => api.get<ImportJob>(`/api/import-jobs/${id}`),
    enabled: id !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      if (status === 'running' || status === 'pending') return 1500
      return false
    },
  })
}

export function useBackups() {
  return useQuery({
    queryKey: ['backups'],
    queryFn: () => api.get<BackupInfo[]>('/api/backups'),
  })
}

// ---------- V2.1 平台方案 / 就绪度 ----------

export function usePlatformTemplates() {
  return useQuery({
    queryKey: ['platforms'],
    queryFn: () => api.get<PlatformTemplate[]>('/api/platforms'),
    staleTime: 60_000,
  })
}

export function useProductPlans(productId: number | null) {
  return useQuery({
    queryKey: ['plans', productId],
    queryFn: () => api.get<ProductPlans>(`/api/products/${productId}/plans`),
    enabled: productId !== null,
  })
}

export function useReadiness(draftId: number | null) {
  return useQuery({
    queryKey: ['readiness', draftId],
    queryFn: () => api.get<ReadinessResult>(`/api/drafts/${draftId}/readiness`),
    enabled: draftId !== null,
  })
}

/** 商品各平台方案的现算就绪度（抽屉里方案芯片上的分数用，保证刚建的方案也有分） */
export function useProductReadiness(productId: number | null) {
  return useQuery({
    queryKey: ['readiness-all', productId],
    queryFn: () => api.get<{ platform: string | null; results: ReadinessResult[] }>(
      `/api/products/${productId}/readiness`),
    enabled: productId !== null,
  })
}

export function useProductOffers(productId: number | null) {
  return useQuery({
    queryKey: ['offers', productId],
    queryFn: () => api.get<SupplierOffer[]>(`/api/products/${productId}/offers`),
    enabled: productId !== null,
  })
}

/** 商品库顶部概览条（未就绪/陈旧/亏损/缺图）。
 *  platform 传当前选中的方案：概览数字必须与「点进去筛出来的条数」同一口径，
 *  否则切到某个方案后概览条仍按默认平台算，数字与筛选结果对不上。 */
export function useOverview(library: string | undefined, platform?: string) {
  return useQuery({
    queryKey: ['overview', library, platform ?? null],
    queryFn: () => api.get<OverviewCounts>(
      `/api/products/overview${qs({ library, platform })}`),
  })
}

export function useDuplicates(library: string | undefined) {
  return useQuery({
    queryKey: ['duplicates', library],
    queryFn: () => api.get<{ groups: DuplicateGroup[]; total: number }>(
      `/api/products/duplicates${qs({ library })}`),
  })
}

export function useImageAudit(productId: number | null, draftId?: number | null) {
  return useQuery({
    queryKey: ['image-audit', productId, draftId ?? null],
    queryFn: () => api.get<ImageAuditResult>(
      `/api/products/${productId}/image-audit${qs({ draft_id: draftId ?? undefined })}`),
    enabled: productId !== null,
  })
}

export function useTextAudit(productId: number | null, draftId?: number | null) {
  return useQuery({
    queryKey: ['text-audit', productId, draftId ?? null],
    queryFn: () => api.get<TextAuditResult>(
      `/api/products/${productId}/text-audit${qs({ draft_id: draftId ?? undefined })}`),
    enabled: productId !== null,
  })
}

// ---------- V2.1 货源监看 / 变更记录 ----------

export function useSourceMonitor(library: string | undefined, q?: string) {
  return useQuery({
    queryKey: ['source-monitor', library, q],
    queryFn: () => api.get<MonitorResponse>(
      `/api/sources/monitor${qs({ library, q })}`),
  })
}

export function useSourceChanges(library: string | undefined) {
  return useQuery({
    queryKey: ['source-changes', library],
    queryFn: () => api.get<{ items: ChangeLogRow[] }>(
      `/api/sources/changes${qs({ library })}`),
  })
}

export function useSuppliers() {
  return useQuery({
    queryKey: ['suppliers'],
    queryFn: () => api.get<SupplierRow[]>('/api/suppliers'),
  })
}

export function useSupplierProducts(supplierId: number | null) {
  return useQuery({
    queryKey: ['supplier-products', supplierId],
    queryFn: () => api.get<{
      id: number; product_code: string; title: string | null
      library: string; sku_count: number; min_source_price_cents: number | null
    }[]>(`/api/suppliers/${supplierId}/products`),
    enabled: supplierId !== null,
  })
}

export function useRefreshStatus(enabled = true) {
  return useQuery({
    queryKey: ['refresh-status'],
    queryFn: () => api.get<RefreshStatus>('/api/sources/refresh/status'),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.status === 'running' ? 2000 : false,
  })
}

// ---------- 变更 ----------

function useInvalidator() {
  const qc = useQueryClient()
  return {
    invalidateProducts: () => qc.invalidateQueries({ queryKey: ['products'] }),
    invalidateProduct: (id: number) => {
      qc.invalidateQueries({ queryKey: ['product', id] })
      qc.invalidateQueries({ queryKey: ['products'] })
    },
    invalidateRules: () => {
      // 规则按方案各存一套：改完数字要全站重算（列表、概览、抽屉、方案、就绪度）
      qc.invalidateQueries({ queryKey: ['pricing-rules'] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['product'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['plans'] })
      qc.invalidateQueries({ queryKey: ['readiness'] })
      qc.invalidateQueries({ queryKey: ['readiness-all'] })
    },
    invalidateSettings: () => {
      qc.invalidateQueries({ queryKey: ['settings'] })
      qc.invalidateQueries({ queryKey: ['products'] })
    },
    invalidateCategories: () => {
      qc.invalidateQueries({ queryKey: ['categories'] })
      qc.invalidateQueries({ queryKey: ['products'] })
    },
    invalidateJobs: () => qc.invalidateQueries({ queryKey: ['import-jobs'] }),
    // V2.1：方案/就绪度改动会连带影响商品库的就绪度列与概览条
    invalidatePlans: (productId: number) => {
      qc.invalidateQueries({ queryKey: ['plans', productId] })
      qc.invalidateQueries({ queryKey: ['readiness'] })
      // ['readiness-all', productId] 是另一个键，前缀匹配不到，必须单独失效
      qc.invalidateQueries({ queryKey: ['readiness-all'] })
      // 改规格/改文案都会改变体检结论，不失效会一直端旧结果（2026-09-23 用户实测）
      qc.invalidateQueries({ queryKey: ['image-audit'] })
      qc.invalidateQueries({ queryKey: ['text-audit'] })
      qc.invalidateQueries({ queryKey: ['product', productId] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
    },
    invalidateSources: () => {
      qc.invalidateQueries({ queryKey: ['source-monitor'] })
      qc.invalidateQueries({ queryKey: ['source-changes'] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['refresh-status'] })
    },
    invalidateAssets: (productId: number) => {
      qc.invalidateQueries({ queryKey: ['product', productId] })
      qc.invalidateQueries({ queryKey: ['plans', productId] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['image-audit'] })
    },
  }
}

export function usePatchProduct() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ id, data }: { id: number; data: Record<string, unknown> }) =>
      api.patch<Product>(`/api/products/${id}`, data),
    onSuccess: (p) => inv.invalidateProduct(p.id),
  })
}

export function useDeleteProduct() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (id: number) => api.del<{ ok: boolean }>(`/api/products/${id}`),
    onSuccess: () => inv.invalidateProducts(),
  })
}

export function useBulkUpdate() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (payload: { action: string; product_ids: number[]; params?: Record<string, unknown> }) =>
      api.post<{ updated: number }>('/api/products/bulk-update', payload),
    onSuccess: () => inv.invalidateProducts(),
  })
}

export function usePatchSku() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ id, data, productId }: { id: number; data: Record<string, unknown>; productId: number }) =>
      api.patch(`/api/skus/${id}`, data).then(() => productId),
    onSuccess: (productId) => inv.invalidateProduct(productId),
  })
}

export function useBulkStock() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ productId, source_stock }: { productId: number; source_stock: number | null }) =>
      api.post<Product>(`/api/skus/by-product/${productId}/bulk-stock`, { source_stock }),
    onSuccess: (p) => inv.invalidateProduct(p.id),
  })
}

export function useBulkDeleteSkus() {
  const inv = useInvalidator()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ productId, skuIds }: { productId: number; skuIds: number[] }) =>
      api.post<{ deleted: number }>('/api/skus/bulk-delete', { sku_ids: skuIds }).then((r) => ({ productId, ...r })),
    onSuccess: ({ productId }) => {
      inv.invalidateProduct(productId)
      qc.invalidateQueries({ queryKey: ['products'] })
    },
  })
}

export function useReplaceVideo() {
  const inv = useInvalidator()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ productId, file }: { productId: number; file: File }) =>
      api.upload<{ local_video_path: string; url: string }>(`/api/products/${productId}/video`, file),
    onSuccess: (_r, { productId }) => {
      inv.invalidateProduct(productId)
      qc.invalidateQueries({ queryKey: ['products'] })
    },
  })
}

export function useCreateSku() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ productId, data }: {
      productId: number
      data: { spec?: string; list_price_cents?: number | null; source_stock?: number | null; source_unit_price_cents?: number | null }
    }) =>
      api.post<Product>(`/api/skus/by-product/${productId}`, data),
    onSuccess: (p) => inv.invalidateProduct(p.id),
  })
}

export function useDeleteSku() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ skuId, productId }: { skuId: number; productId: number }) =>
      api.del<Product>(`/api/skus/${skuId}`).then(() => productId),
    onSuccess: (productId) => inv.invalidateProduct(productId),
  })
}

export interface AutoPriceResult {
  apply: boolean
  updated_count: number
  rows: (AutoPriceRow & { spec?: string })[]
}

export function useSuggestPrices() {
  return useMutation({
    mutationFn: (payload: { platform: string; source_price_cents: number[]; margin_bps: number; source_shipping_fee_cents?: number | null }) =>
      api.post<{ prices: Record<string, number | null> }>('/api/pricing/suggest', payload),
  })
}

export function useDownloadSkuImages() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (productId: number) =>
      api.post<{ downloaded: number }>(`/api/products/${productId}/download-sku-images`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['product'] })
      qc.invalidateQueries({ queryKey: ['products'] })
    },
  })
}

export function useDownloadSourceImages() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (productId: number) =>
      api.post<{ downloaded: number }>(`/api/products/${productId}/download-source-images`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['product'] })
      qc.invalidateQueries({ queryKey: ['products'] })
    },
  })
}

export function useAutoPrice() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (payload: { product_ids: number[]; apply: boolean; target_margin_bps?: number }) =>
      api.post<AutoPriceResult>('/api/pricing/auto-price', payload),
    onSuccess: (res) => {
      if (res.apply) inv.invalidateProducts()
    },
  })
}

export function usePutSettings() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (data: Record<string, unknown>) => api.put<AppSettings>('/api/settings', data),
    onSuccess: () => inv.invalidateSettings(),
  })
}

export function useCreateRule() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (data: { platform: string; name: string; rule_group: string; calculation_type: string; calculation_basis: string; default_value: number; basis_config?: unknown }) =>
      api.post('/api/pricing-rules', data),
    onSuccess: () => inv.invalidateRules(),
  })
}

export function usePatchRule() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ id, data }: { id: number; data: Record<string, unknown> }) =>
      api.patch(`/api/pricing-rules/${id}`, data),
    onSuccess: () => inv.invalidateRules(),
  })
}

export function useDeleteRule() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ id, platform }: { id: number; platform: string }) =>
      api.del(`/api/pricing-rules/${id}${qs({ platform })}`),
    onSuccess: () => inv.invalidateRules(),
  })
}

/** 把该方案缺失的内置规则补回来（弹窗里的「恢复默认规则」）。 */
export function useRestoreDefaultRules() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (platform: string) =>
      api.post<{ platform: string; restored: number }>(
        `/api/pricing-rules/restore-defaults${qs({ platform })}`),
    onSuccess: () => inv.invalidateRules(),
  })
}

export function useCategoryMutations() {
  const inv = useInvalidator()
  const create = useMutation({
    mutationFn: (data: { name: string; sort_order?: number; code_prefix?: string | null }) =>
      api.post('/api/categories', data),
    onSuccess: () => inv.invalidateCategories(),
  })
  const patch = useMutation({
    mutationFn: ({ id, data }: { id: number; data: Record<string, unknown> }) =>
      api.patch(`/api/categories/${id}`, data),
    onSuccess: () => inv.invalidateCategories(),
  })
  const remove = useMutation({
    mutationFn: (id: number) => api.del(`/api/categories/${id}`),
    onSuccess: () => inv.invalidateCategories(),
  })
  return { create, patch, remove }
}

export function useCreateImportJob() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: (urls_text: string) => api.post<ImportJob>('/api/import-jobs', { urls_text }),
    onSuccess: () => inv.invalidateJobs(),
  })
}

export function useResumeJob() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (jobId: number) => api.post(`/api/import-jobs/${jobId}/resume`),
    onSuccess: (_r, jobId) => {
      qc.invalidateQueries({ queryKey: ['import-job', jobId] })
      qc.invalidateQueries({ queryKey: ['import-jobs'] })
    },
  })
}

export function useRetryItem() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ jobId, itemId }: { jobId: number; itemId: number }) =>
      api.post(`/api/import-jobs/${jobId}/retry/${itemId}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['import-job'] })
      qc.invalidateQueries({ queryKey: ['import-jobs'] })
    },
  })
}

export function useCreateBackup() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ name: string }>('/api/backup'),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['backups'] }),
  })
}

/** 弹出系统原生「浏览文件夹」窗口选备份目录（后端与浏览器同机） */
export function usePickFolder() {
  return useMutation({
    mutationFn: () => api.post<{ path: string | null }>('/api/system/pick-folder'),
  })
}

/** 还原指定备份（后端会先自动做一次安全备份） */
export function useRestoreBackup() {
  return useMutation({
    mutationFn: (name: string) =>
      api.post<{ restored: string; safety_backup: string }>(
        `/api/backups/${encodeURIComponent(name)}/restore`),
  })
}

/** 一键上架/下架：全部款式或勾选的款式（一次事务） */
export function useBulkSkuStatus() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ productId, status, skuIds }: { productId: number; status: string; skuIds?: number[] }) =>
      api.post<{ updated: number }>(`/api/skus/by-product/${productId}/bulk-status`, {
        manual_sale_status: status,
        ...(skuIds && skuIds.length ? { sku_ids: skuIds } : {}),
      }),
    onSuccess: (_r, v) => inv.invalidateProduct(v.productId),
  })
}

// ---------- 图片 ----------

export function useImageMutations() {
  const inv = useInvalidator()
  const qc = useQueryClient()
  const add = useMutation({
    mutationFn: ({ productId, file, imageType }: { productId: number; file: File; imageType: 'main' | 'detail' }) =>
      api.upload<{ id: number; url: string }>(`/api/products/${productId}/images`, file, { image_type: imageType }),
    onSuccess: () => inv.invalidateProducts(),
  })
  const replace = useMutation({
    mutationFn: ({ imageId, file }: { imageId: number; file: File }) =>
      api.upload<{ id: number; url: string }>(`/api/images/${imageId}/replace`, file),
    onSuccess: () => {
      inv.invalidateProducts()
      qc.invalidateQueries({ queryKey: ['product'] })
    },
  })
  const remove = useMutation({
    mutationFn: (imageId: number) => api.del(`/api/images/${imageId}`),
    onSuccess: () => inv.invalidateProducts(),
  })
  const reorder = useMutation({
    mutationFn: ({ productId, imageType, orderedIds }: { productId: number; imageType: 'main' | 'detail'; orderedIds: number[] }) =>
      api.patch(`/api/products/${productId}/images/reorder`, { image_type: imageType, ordered_ids: orderedIds }),
    onSuccess: () => inv.invalidateProducts(),
  })
  const uploadSkuImage = useMutation({
    mutationFn: ({ skuId, file }: { skuId: number; file: File }) =>
      api.upload<{ local_sku_image_path: string; url: string }>(`/api/skus/${skuId}/image`, file),
    onSuccess: () => inv.invalidateProducts(),
  })
  return { add, replace, remove, reorder, uploadSkuImage }
}
