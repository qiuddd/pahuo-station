/** V2.1 平台方案 / 规格子集 / 素材包 / 货源 的写操作 hook。
 *
 * 与 api/hooks.ts 分开是为了不让主 hook 文件继续膨胀（已 578 行）；
 * 读取类查询仍在 hooks.ts 里，这里只放 mutation。
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type {
  AssetImportResult, AssetPreview, PlatformDraft, PlatformTemplate,
  RefreshResult, RefreshStatus, SupplierOffer,
} from './types'

/** 统一失效：方案相关改动会连带影响商品库就绪度列与概览条。 */
export function usePlanInvalidator() {
  const qc = useQueryClient()
  return {
    plans: (productId: number) => {
      qc.invalidateQueries({ queryKey: ['plans', productId] })
      qc.invalidateQueries({ queryKey: ['readiness'] })
      // ['readiness-all', productId] 是另一个键，前缀匹配不到，必须单独失效
      qc.invalidateQueries({ queryKey: ['readiness-all'] })
      qc.invalidateQueries({ queryKey: ['product', productId] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
    },
    assets: (productId: number) => {
      qc.invalidateQueries({ queryKey: ['product', productId] })
      qc.invalidateQueries({ queryKey: ['plans', productId] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['image-audit'] })
    },
    sources: () => {
      qc.invalidateQueries({ queryKey: ['source-monitor'] })
      qc.invalidateQueries({ queryKey: ['source-changes'] })
      qc.invalidateQueries({ queryKey: ['refresh-status'] })
      qc.invalidateQueries({ queryKey: ['products'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
    },
    templates: () => {
      qc.invalidateQueries({ queryKey: ['platforms'] })
      qc.invalidateQueries({ queryKey: ['plans'] })
      qc.invalidateQueries({ queryKey: ['products'] })
    },
  }
}

/** 平台方案的全部写操作（新建 / 删除 / 改文案 / 勾选规格 / 图片组 / 清空上传）。 */
export function usePlanMutations(productId: number | null) {
  const inv = usePlanInvalidator()
  const pid = productId ?? 0
  const done = (id: number) => inv.plans(id)

  const create = useMutation({
    mutationFn: (platform: string) =>
      api.post<PlatformDraft>(`/api/products/${pid}/plans`, { platform }),
    onSuccess: () => done(pid),
  })
  const remove = useMutation({
    mutationFn: (draftId: number) => api.del(`/api/drafts/${draftId}`),
    onSuccess: () => done(pid),
  })
  const patch = useMutation({
    mutationFn: ({ draftId, data }: { draftId: number; data: Record<string, unknown> }) =>
      api.patch<PlatformDraft>(`/api/drafts/${draftId}`, data),
    onSuccess: () => done(pid),
  })
  /** 逐规格更新（勾选 / 改价 / 改库存 / 规格文案覆盖 / 方案编码） */
  const patchSkus = useMutation({
    mutationFn: ({ draftId, updates }:
      { draftId: number; updates: Record<string, unknown>[] }) =>
      api.put<{ updated: number }>(`/api/drafts/${draftId}/skus`, { updates }),
    onSuccess: () => done(pid),
  })
  /** 批量勾选：rule = all | spec_value | out_of_stock */
  const bulkListed = useMutation({
    mutationFn: ({ draftId, rule, is_listed, dim, value }:
      { draftId: number; rule: string; is_listed: boolean; dim?: string; value?: string }) =>
      api.post<{ updated: number }>(`/api/drafts/${draftId}/skus/bulk`,
        { rule, is_listed, dim, value }),
    onSuccess: () => done(pid),
  })
  /** 一键取消勾选所有断货规格（全部平台方案一起处理，V2.1 §6 联动点 1） */
  const excludeOutOfStock = useMutation({
    mutationFn: () => api.post<{ updated: number }>(
      `/api/products/${pid}/plans/exclude-out-of-stock`),
    onSuccess: () => done(pid),
  })
  const addImage = useMutation({
    mutationFn: ({ draftId, data }: { draftId: number; data: Record<string, unknown> }) =>
      api.post<PlatformDraft>(`/api/drafts/${draftId}/images`, data),
    onSuccess: () => done(pid),
  })
  const removeImage = useMutation({
    mutationFn: ({ draftId, imageRowId }: { draftId: number; imageRowId: number }) =>
      api.del<PlatformDraft>(`/api/drafts/${draftId}/images/${imageRowId}`),
    onSuccess: () => done(pid),
  })
  const reorderImages = useMutation({
    mutationFn: ({ draftId, imageType, orderedIds }:
      { draftId: number; imageType: string; orderedIds: number[] }) =>
      api.put<PlatformDraft>(`/api/drafts/${draftId}/images/order`,
        { image_type: imageType, ordered_ids: orderedIds }),
    onSuccess: () => done(pid),
  })
  const copyFromBase = useMutation({
    mutationFn: ({ draftId, imageType }: { draftId: number; imageType: string }) =>
      api.post<{ added: number }>(`/api/drafts/${draftId}/images/copy-from-base`,
        { image_type: imageType }),
    onSuccess: () => done(pid),
  })
  /** 批量上传（F6）：按主图/详情图/规格图/视频分类传到基础素材或某个方案 */
  const uploadImages = useMutation({
    mutationFn: async ({ productId: targetPid, imageType, target, draftId, specValue, files }:
      { productId: number; imageType: string; target: 'base' | 'draft'
        draftId?: number; specValue?: string; files: File[] }) => {
      let saved = 0
      for (const file of files) {
        const res = await api.upload<{ saved: number }>('/api/assets/upload', file, {
          product_id: String(targetPid),
          image_type: imageType,
          target,
          draft_id: draftId ? String(draftId) : '',
          spec_value: specValue ?? '',
        }, 'files')      // 这个接口的文件字段是 files（复数），写成 file 会 422
        saved += res.saved ?? 0
      }
      return saved
    },
    onSuccess: () => inv.assets(pid),
  })
  const clearAssets = useMutation({
    mutationFn: ({ target, draftId, imageTypes }:
      { target: 'base' | 'draft'; draftId?: number; imageTypes: string[] }) =>
      api.post<{ batch_id: string; trashed: number }>(
        `/api/products/${pid}/assets/clear`,
        { target, draft_id: draftId, image_types: imageTypes }),
    onSuccess: () => inv.assets(pid),
  })

  return {
    create, remove, patch, patchSkus, bulkListed, excludeOutOfStock,
    addImage, removeImage, reorderImages, copyFromBase, uploadImages, clearAssets,
  }
}

/** 素材包：预览 / 传回 / 批量传回 / 撤销（F5）。 */
export function useAssetMutations(productId: number | null) {
  const inv = usePlanInvalidator()
  const pid = productId ?? 0
  const preview = useMutation({
    mutationFn: ({ folder, target, draftId }:
      { folder: string; target: 'base' | 'draft'; draftId?: number }) =>
      api.post<AssetPreview>(`/api/products/${pid}/asset-package/preview`,
        { folder, target, draft_id: draftId }),
  })
  const doImport = useMutation({
    mutationFn: ({ folder, target, draftId }:
      { folder: string; target: 'base' | 'draft'; draftId?: number }) =>
      api.post<AssetImportResult>(`/api/products/${pid}/asset-package/import`,
        { folder, target, draft_id: draftId }),
    onSuccess: () => inv.assets(pid),
  })
  const importBatch = useMutation({
    mutationFn: ({ root, target, draftId }:
      { root: string; target: 'base' | 'draft'; draftId?: number }) =>
      api.post<{ matched_products: number; results: Record<string, unknown>[] }>(
        `/api/products/${pid}/asset-package/import-batch`,
        { root, target, draft_id: draftId }),
    onSuccess: () => inv.assets(pid),
  })
  const undo = useMutation({
    mutationFn: (batchId: string) => api.post(`/api/assets/undo/${batchId}`),
    onSuccess: () => inv.assets(pid),
  })
  return { preview, doImport, importBatch, undo }
}

/** 最近一次可撤销的素材传回批次（F5「撤销本次导入」）。 */
export function useLatestUndoBatch(enabled = true) {
  return useQuery({
    queryKey: ['undo-latest'],
    queryFn: () => api.get<{
      batch_id: string | null; product_code?: string | null
      product_id?: number; target?: string; created_at?: string | null
    }>('/api/assets/undo/latest'),
    enabled,
  })
}

/** 货源：重新采集（单个 / 批量）/ 切换主货源 / 备选货源 CRUD / 供应商备注。 */
export function useSourceMutations() {
  const inv = usePlanInvalidator()
  const estimate = useMutation({
    mutationFn: (productIds: number[]) =>
      api.post<{ count: number; minutes: number; firecrawl_max: number
        default_interval_seconds: number }>('/api/sources/refresh/estimate',
        { product_ids: productIds }),
  })
  const startRefresh = useMutation({
    mutationFn: (productIds: number[]) =>
      api.post<RefreshStatus>('/api/sources/refresh', { product_ids: productIds }),
    onSuccess: () => inv.sources(),
  })
  const cancelRefresh = useMutation({
    mutationFn: () => api.post<RefreshStatus>('/api/sources/refresh/cancel'),
    onSuccess: () => inv.sources(),
  })
  const refreshOne = useMutation({
    mutationFn: (productId: number) =>
      api.post<RefreshResult>(`/api/sources/refresh/${productId}`),
    onSuccess: () => inv.sources(),
  })
  const setPrimary = useMutation({
    mutationFn: ({ productId, offerId }:
      { productId: number; offerId: number }) =>
      api.post<{ message: string; price_changed: boolean; old_price_cents: number | null
        new_price_cents: number | null }>(
        `/api/products/${productId}/offers/primary`, { offer_id: offerId }),
    onSuccess: () => inv.sources(),
  })
  const addOffer = useMutation({
    mutationFn: ({ productId, data }:
      { productId: number; data: Record<string, unknown> }) =>
      api.post<SupplierOffer[]>(`/api/products/${productId}/offers`, data),
    onSuccess: () => inv.sources(),
  })
  const patchOffer = useMutation({
    mutationFn: ({ productId, offerId, data }:
      { productId: number; offerId: number; data: Record<string, unknown> }) =>
      api.patch<SupplierOffer[]>(`/api/products/${productId}/offers/${offerId}`, data),
    onSuccess: () => inv.sources(),
  })
  const removeOffer = useMutation({
    mutationFn: ({ productId, offerId }: { productId: number; offerId: number }) =>
      api.del<SupplierOffer[]>(`/api/products/${productId}/offers/${offerId}`),
    onSuccess: () => inv.sources(),
  })
  const saveSupplierNotes = useMutation({
    mutationFn: ({ supplierId, notes }: { supplierId: number; notes: string }) =>
      api.put(`/api/suppliers/${supplierId}/notes`, { notes }),
    onSuccess: () => inv.sources(),
  })
  return {
    estimate, startRefresh, cancelRefresh, refreshOne, setPrimary,
    addOffer, patchOffer, removeOffer, saveSupplierNotes,
  }
}

/** 平台方案的规格行写操作 —— 与 usePatchSku/useCreateSku 等基础 SKU 接口**一一对应**，
 *  这样抽屉里那张 SKU 表格能原样服务两种模式（用户要的「四个一模一样的页面」）。 */
export function useDraftSkuMutations(productId: number | null, draftId: number | null) {
  const inv = usePlanInvalidator()
  const pid = productId ?? 0
  const did = draftId ?? 0
  const done = () => inv.plans(pid)

  const patchRow = useMutation({
    mutationFn: ({ rowId, data }: { rowId: number; data: Record<string, unknown> }) =>
      api.patch<PlatformDraft>(`/api/drafts/${did}/skus/${rowId}`, data),
    onSuccess: done,
  })
  const createRow = useMutation({
    mutationFn: (data: Record<string, unknown>) =>
      api.post<PlatformDraft>(`/api/drafts/${did}/skus`, data),
    onSuccess: done,
  })
  const deleteRow = useMutation({
    mutationFn: (rowId: number) => api.del<PlatformDraft>(`/api/drafts/${did}/skus/${rowId}`),
    onSuccess: done,
  })
  const bulkDelete = useMutation({
    mutationFn: (rowIds: number[]) =>
      api.post<{ updated: number }>(`/api/drafts/${did}/skus/bulk-delete`, { row_ids: rowIds }),
    onSuccess: done,
  })
  const bulkStatus = useMutation({
    mutationFn: ({ status, rowIds }: { status: string; rowIds: number[] }) =>
      api.post<{ updated: number }>(`/api/drafts/${did}/skus/bulk-status`, { status, row_ids: rowIds }),
    onSuccess: done,
  })
  const bulkStock = useMutation({
    mutationFn: (sourceStock: number | null) =>
      api.post<{ updated: number }>(`/api/drafts/${did}/skus/bulk-stock`, { source_stock: sourceStock }),
    onSuccess: done,
  })
  const statusBySpec = useMutation({
    mutationFn: ({ dim, value, status }:
      { dim: string; value: string; status: string }) =>
      api.post<{ updated: number }>(`/api/drafts/${did}/skus/status-by-spec`, { dim, value, status }),
    onSuccess: done,
  })
  const uploadRowImage = useMutation({
    mutationFn: ({ rowId, file }: { rowId: number; file: File }) =>
      api.upload<{ local_sku_image_path: string; url: string }>(
        `/api/drafts/${did}/skus/${rowId}/image`, file),
    onSuccess: done,
  })
  /** 替换方案里的某张图（主图/详情图） */
  const replaceImage = useMutation({
    mutationFn: ({ imageRowId, file }: { imageRowId: number; file: File }) =>
      api.upload<{ url: string; local_path: string }>(
        `/api/drafts/${did}/images/${imageRowId}/replace`, file),
    onSuccess: done,
  })
  /** 把某张图从方案图片组移出（只删记录） */
  const removeImage = useMutation({
    mutationFn: ({ imageRowId }: { imageRowId: number }) =>
      api.del<PlatformDraft>(`/api/drafts/${did}/images/${imageRowId}`),
    onSuccess: done,
  })
  /** 替换方案视频 */
  const replaceVideo = useMutation({
    mutationFn: (file: File) =>
      api.upload<{ url: string; local_path: string }>(`/api/drafts/${did}/video`, file),
    onSuccess: done,
  })
  const syncFromBase = useMutation({
    mutationFn: () => api.post<{ added_skus: number; filled_images: number;
      total_skus: number }>(`/api/drafts/${did}/sync`),
    onSuccess: done,
  })

  return { patchRow, createRow, deleteRow, bulkDelete, bulkStatus, bulkStock,
    statusBySpec, uploadRowImage, replaceImage, removeImage, replaceVideo, syncFromBase }
}

/** 商品库外围：选中 N 个商品批量新建方案（预设平台，或 name 传自定义名称）。 */
export function useBatchCreatePlans() {
  const inv = usePlanInvalidator()
  return useMutation({
    mutationFn: ({ productIds, platform, name, skipExisting = true }:
      { productIds: number[]; platform: string; name?: string; skipExisting?: boolean }) =>
      api.post<{ created_count: number; skipped_count: number
        created: { product_code: string }[]
        skipped: { product_code: string; reason: string }[] }>(
        '/api/products/plans/batch',
        { product_ids: productIds, platform, name, skip_existing: skipExisting }),
    onSuccess: () => {
      inv.plans(0)
      inv.sources()
    },
  })
}

/** 把断货规格在**全部平台方案**里设为不上架。 */
export function useUnlistOutOfStock(productId: number | null) {
  const inv = usePlanInvalidator()
  const pid = productId ?? 0
  return useMutation({
    mutationFn: () => api.post<{ updated: number }>(
      `/api/products/${pid}/plans/unlist-out-of-stock`),
    onSuccess: () => inv.plans(pid),
  })
}

/** 平台定义（字段限制）编辑：可配置、不硬编码。 */
export function usePatchPlatformTemplate() {
  const inv = usePlanInvalidator()
  return useMutation({
    mutationFn: ({ code, data }: { code: string; data: Record<string, unknown> }) =>
      api.patch<PlatformTemplate>(`/api/platforms/${code}`, data),
    onSuccess: () => inv.templates(),
  })
}
