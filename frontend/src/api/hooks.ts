import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, qs } from './client'
import type {
  AppSettings, AutoPriceRow, BackupInfo, Category, ImportJob, PricingRule, Product,
  ProductListResponse,
} from './types'

// ---------- 查询 ----------

export interface ProductFilters {
  q?: string
  category_id?: number
  status?: string
  stock?: string
  margin_below_target?: boolean
  has_override?: boolean
  unorganized?: boolean
  library?: string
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

export function usePricingRules() {
  return useQuery({
    queryKey: ['pricing-rules'],
    queryFn: () => api.get<PricingRule[]>('/api/pricing-rules'),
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
      qc.invalidateQueries({ queryKey: ['pricing-rules'] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['product'] })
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

export function useSetOverride() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ productId, ...data }: {
      productId: number; rule_definition_id: number
      override_value?: number | null; enabled_override?: boolean | null
    }) => api.put<Product>(`/api/products/${productId}/overrides`, data).then(() => productId),
    onSuccess: (productId) => inv.invalidateProduct(productId),
  })
}

export function useClearOverride() {
  const inv = useInvalidator()
  return useMutation({
    mutationFn: ({ productId, ruleId }: { productId: number; ruleId: number }) =>
      api.del(`/api/products/${productId}/overrides/${ruleId}`).then(() => productId),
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
    mutationFn: (payload: { source_price_cents: number[]; margin_bps: number; source_shipping_fee_cents?: number | null }) =>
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
    mutationFn: (data: { name: string; rule_group: string; calculation_type: string; calculation_basis: string; default_value: number }) =>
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
    mutationFn: (id: number) => api.del(`/api/pricing-rules/${id}`),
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
