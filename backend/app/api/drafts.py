"""平台方案 API（V2.1：平台方案 / 规格行 / 图片组 / 就绪度 / 素材包 / 上架包）。

规格行的接口刻意与 `/api/skus` **一一对应**（同样的入参口径），
这样前端能用同一套表格与保存逻辑服务「基础素材」和「平台方案」两种模式。
"""
import time
from typing import Optional

from fastapi import (APIRouter, Depends, File, Form, HTTPException, UploadFile)
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import DraftImage, PlatformDraft, Product
from app.services import draft_service as ds
from app.services import image_asset_service as ias

router = APIRouter(prefix="/api", tags=["drafts"])


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    return product


def _get_draft(db: Session, draft_id: int) -> PlatformDraft:
    draft = db.get(PlatformDraft, draft_id)
    if not draft:
        raise HTTPException(404, "平台方案不存在")
    return draft


# ---------- 平台定义（可配置） ----------

class TemplatePatch(BaseModel):
    label: Optional[str] = None
    title_max: Optional[int] = None
    subtitle_max: Optional[int] = None
    description_max: Optional[int] = None
    main_image_min: Optional[int] = None
    detail_image_min: Optional[int] = None
    currency: Optional[str] = None
    market: Optional[str] = None
    require_latin_spec: Optional[bool] = None
    enabled: Optional[bool] = None
    sort_order: Optional[int] = None


@router.get("/platforms")
def list_platforms(db: Session = Depends(get_db)):
    return [ds.serialize_template(t) for t in ds.list_templates(db)]


@router.patch("/platforms/{code}")
def patch_platform(code: str, payload: TemplatePatch, db: Session = Depends(get_db)):
    try:
        t = ds.update_template(db, code, payload.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_template(t)


# ---------- 方案（抽屉切换器 / 商品库外围批量新建） ----------

@router.get("/products/{product_id}/plans")
def get_product_plans(product_id: int, db: Session = Depends(get_db)):
    return ds.product_plans(db, _get_product(db, product_id))


class CreatePlanIn(BaseModel):
    platform: str
    # 自定义方案名（platform="custom" 时必填，落库编码为 custom-<名称>）
    name: Optional[str] = None


@router.post("/products/{product_id}/plans", status_code=201)
def create_plan(product_id: int, payload: CreatePlanIn, db: Session = Depends(get_db)):
    """新建方案：把基础素材整套深拷贝一份。"""
    product = _get_product(db, product_id)
    try:
        draft = ds.create_draft(db, product, payload.platform, payload.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, product, draft)


class BatchPlanIn(BaseModel):
    """商品库外围批量新建：选中 N 个商品，一次给它们都建某个平台的方案。"""
    product_ids: list[int]
    platform: str
    name: Optional[str] = None
    skip_existing: bool = True


@router.post("/products/plans/batch")
def create_plans_batch(payload: BatchPlanIn, db: Session = Depends(get_db)):
    if not payload.product_ids:
        raise HTTPException(400, "请先选择商品")
    created, skipped, errors = [], [], []
    for pid in payload.product_ids:
        product = db.get(Product, pid)
        if product is None:
            errors.append({"product_id": pid, "error": "商品不存在"})
            continue
        try:
            draft = ds.create_draft(db, product, payload.platform, payload.name)
            created.append({"product_id": pid, "product_code": product.product_code,
                            "draft_id": draft.id})
        except ValueError as e:
            if payload.skip_existing:
                skipped.append({"product_id": pid,
                                "product_code": product.product_code,
                                "reason": str(e)})
            else:
                errors.append({"product_id": pid,
                               "product_code": product.product_code,
                               "error": str(e)})
    return {"created": created, "skipped": skipped, "errors": errors,
            "created_count": len(created), "skipped_count": len(skipped)}


class BatchDeletePlansIn(BaseModel):
    """商品库切在某个平台的方案视图里点「删除」：删的是方案，不是商品。"""
    product_ids: list[int]
    platform: str


@router.post("/products/plans/batch-delete")
def delete_plans_batch(payload: BatchDeletePlansIn, db: Session = Depends(get_db)):
    """批量删除方案：只删这些商品在指定平台的方案，基础素材与其他方案完全不动。

    （商品库的「删除」按钮在方案视图下走这里——2026-09-20 修：
    以前它走的是删商品接口，会把 1688 底座连同图片一起删掉。）
    """
    if not payload.product_ids:
        raise HTTPException(400, "请先选择商品")
    deleted = ds.delete_plans(db, payload.product_ids, payload.platform)
    return {"deleted": deleted}


class TranslatePlansIn(BaseModel):
    """一键翻译（2026-09-21）：把方案里的中文文案翻译成英文。

    只动方案自己的 title/subtitle/description 与规格行，基础素材不变；
    product_ids 为空 = 该平台全部方案。
    """
    platform: str
    product_ids: list[int] = []


@router.post("/products/plans/translate")
def translate_plans(payload: TranslatePlansIn, db: Session = Depends(get_db)):
    from app.services import translation_service as ts

    if not payload.platform or payload.platform == "base":
        raise HTTPException(400, "请指定要翻译的平台方案")
    result = ts.translate_plan_texts(db, payload.platform,
                                     payload.product_ids or None)
    return result


class LocalizePlansIn(BaseModel):
    """一键翻译（v0.2.12 单按钮口径）：标题/副标题/描述/规格走 DeepSeek AI 改写，
    商品属性/包装信息走 Google gtx 逐字段直译（副本强制无中文）。

    只动方案自己的 draft_* 数据，基础素材不变；product_ids 为空 = 该平台全部方案。
    mode 可不传：按方案平台自动推导（ebay→ebay_au，亚马逊系→amazon_au）。
    """
    platform: str
    mode: Optional[str] = None
    product_ids: list[int] = []


@router.get("/products/plans/localize-modes")
def list_localize_modes():
    """返回支持的本地化模式列表（调试用；界面已改为单按钮自动推导）。"""
    from app.services import localization_service as ls
    return {"modes": ls.list_modes()}


@router.post("/products/plans/localize")
def localize_plans(payload: LocalizePlansIn, db: Session = Depends(get_db)):
    from app.services import localization_service as ls

    if not payload.platform or payload.platform == "base":
        raise HTTPException(400, "请指定要本地化的平台方案")
    try:
        result = ls.localize_plan_texts(db, payload.platform, payload.mode,
                                        payload.product_ids or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    return result


@router.patch("/drafts/{draft_id}")
def patch_draft(draft_id: int, payload: dict, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    try:
        ds.update_draft(db, draft, payload or {})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, draft.product, draft)


@router.delete("/drafts/{draft_id}")
def delete_draft(draft_id: int, db: Session = Depends(get_db)):
    ds.delete_draft(db, _get_draft(db, draft_id))
    return {"ok": True}


@router.post("/drafts/{draft_id}/sync")
def sync_draft(draft_id: int, db: Session = Depends(get_db)):
    """从基础素材同步：把底座新增的规格补进方案，方案里已有的行完全不动。"""
    draft = _get_draft(db, draft_id)
    result = ds.sync_from_base(db, draft.product, draft)
    return {**result, "draft": ds.serialize_draft(db, draft.product, draft)}


# ---------- 规格行（与 /api/skus 一一对应） ----------

class DraftSkuPatch(BaseModel):
    work_specification: Optional[list[dict] | str] = None
    list_price_cents: Optional[int] = None
    local_sku_image_path: Optional[str] = None
    source_stock: Optional[int] = None
    source_unit_price_cents: Optional[int] = None
    manual_sale_status: Optional[str] = None
    note: Optional[str] = None


@router.patch("/drafts/{draft_id}/skus/{row_id}")
def patch_draft_sku(draft_id: int, row_id: int, payload: DraftSkuPatch,
                    db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    try:
        row = ds.get_draft_sku(db, draft, row_id)
        ds.update_draft_sku(db, draft, row,
                            payload.model_dump(exclude_unset=True))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, draft.product, draft)


class DraftSkuIn(BaseModel):
    spec: str = ""
    source_price_cents: Optional[int] = None
    source_stock: Optional[int] = None
    list_price_cents: Optional[int] = None
    manual_sale_status: Optional[str] = None


@router.post("/drafts/{draft_id}/skus", status_code=201)
def create_draft_sku(draft_id: int, payload: DraftSkuIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    try:
        ds.add_draft_sku(db, draft, payload.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, draft.product, draft)


@router.post("/drafts/{draft_id}/skus/{row_id}/image")
async def upload_draft_sku_image(draft_id: int, row_id: int, file: UploadFile,
                                 db: Session = Depends(get_db)):
    """方案里的规格图上传/替换（与 `/api/skus/{id}/image` 对应）。

    落到 `data/products/{库}/{货号}/platform/{平台}/`，只影响本方案。
    """
    from app.images.downloader import _ext_from_url
    from app.services.image_asset_service import sanitize_spec_value

    draft = _get_draft(db, draft_id)
    row = ds.get_draft_sku(db, draft, row_id)
    product = draft.product
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    ext = _ext_from_url(file.filename or "x.jpg")
    # 目录统一走 ias.platform_dir（别自己拼 PRODUCTS_DIR：路径规则只有一处）
    directory = ias.platform_dir(product, draft)
    directory.mkdir(parents=True, exist_ok=True)
    value = ds._primary_spec_value(row)
    # 文件名带上行的编码：多规格商品里「黑色/M」和「黑色/L」的第一个规格值相同，
    # 只按规格值命名会互相覆盖（后传的把先传的图覆盖掉），2026-09-20 修。
    file_name = (f"spec-{sanitize_spec_value(value)}-{row.internal_sku_code}{ext}"
                 if value else f"{row.internal_sku_code}{ext}")
    (directory / file_name).write_bytes(content)
    rel = ias._rel(directory / file_name)
    ds.update_draft_sku(db, draft, row, {"local_sku_image_path": rel})
    return {"local_sku_image_path": rel, "url": f"/files/{rel}"}


@router.delete("/drafts/{draft_id}/skus/{row_id}")
def delete_draft_sku(draft_id: int, row_id: int, db: Session = Depends(get_db)):
    """删行的语义 = 这个平台不上这个规格（只删本方案的行，基础 SKU 池不动）。"""
    draft = _get_draft(db, draft_id)
    try:
        ds.delete_draft_sku(db, draft, ds.get_draft_sku(db, draft, row_id))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, draft.product, draft)


class BulkStatusIn(BaseModel):
    status: str
    row_ids: list[int] = []


@router.post("/drafts/{draft_id}/skus/bulk-status")
def bulk_status(draft_id: int, payload: BulkStatusIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    try:
        changed = ds.bulk_draft_sku_status(db, draft, payload.status,
                                           payload.row_ids or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"updated": changed, "draft": ds.serialize_draft(db, draft.product, draft)}


class BulkStockIn(BaseModel):
    source_stock: Optional[int] = None


@router.post("/drafts/{draft_id}/skus/bulk-stock")
def bulk_stock(draft_id: int, payload: BulkStockIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    changed = ds.bulk_draft_sku_stock(db, draft, payload.source_stock)
    return {"updated": changed, "draft": ds.serialize_draft(db, draft.product, draft)}


class BulkDeleteIn(BaseModel):
    row_ids: list[int]


@router.post("/drafts/{draft_id}/skus/bulk-delete")
def bulk_delete(draft_id: int, payload: BulkDeleteIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    if not payload.row_ids:
        raise HTTPException(400, "请先选择要删的规格")
    changed = ds.bulk_delete_draft_skus(db, draft, payload.row_ids)
    return {"deleted": changed, "draft": ds.serialize_draft(db, draft.product, draft)}


class StatusBySpecIn(BaseModel):
    dim: str
    value: str
    status: str


@router.post("/drafts/{draft_id}/skus/status-by-spec")
def status_by_spec(draft_id: int, payload: StatusBySpecIn,
                   db: Session = Depends(get_db)):
    """按规格值批量设上下架（「所有 XXL 全部不上架」这类）。"""
    draft = _get_draft(db, draft_id)
    try:
        changed = ds.set_draft_sku_status_by_spec(db, draft, payload.dim,
                                                  payload.value, payload.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"updated": changed, "draft": ds.serialize_draft(db, draft.product, draft)}


@router.post("/products/{product_id}/plans/unlist-out-of-stock")
def unlist_out_of_stock(product_id: int, db: Session = Depends(get_db)):
    """把「货源断货」的规格在全部平台方案里设为不上架（省得每张表点一遍）。"""
    product = _get_product(db, product_id)
    changed = ds.unlist_out_of_stock_all_drafts(db, product.id)
    return {"updated": changed}


@router.get("/products/{product_id}/out-of-stock-rows")
def out_of_stock_rows(product_id: int, db: Session = Depends(get_db)):
    """各方案里货源断货的行（货源监看按规格下钻用）。"""
    _get_product(db, product_id)
    return ds.out_of_stock_row_ids(db, product_id)


# ---------- 图片组 ----------

class DraftImageIn(BaseModel):
    image_type: str
    image_id: Optional[int] = None
    local_path: Optional[str] = None
    spec_value: Optional[str] = None


@router.post("/drafts/{draft_id}/images", status_code=201)
def add_draft_image(draft_id: int, payload: DraftImageIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    try:
        ds.add_draft_image(db, draft, payload.image_type, payload.image_id,
                           payload.local_path, payload.spec_value)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, draft.product, draft)


@router.delete("/drafts/{draft_id}/images/{image_row_id}")
def delete_draft_image(draft_id: int, image_row_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    try:
        ds.remove_draft_image(db, draft, image_row_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, draft.product, draft)


@router.post("/drafts/{draft_id}/images/{image_row_id}/replace")
async def replace_draft_image(draft_id: int, image_row_id: int, file: UploadFile,
                              db: Session = Depends(get_db)):
    """方案里替换某张图（主图/详情图）：落到 platform/{平台}/，只影响本方案。"""
    from app.images.downloader import _ext_from_url

    draft = _get_draft(db, draft_id)
    row = db.execute(select(DraftImage).where(
        DraftImage.id == image_row_id,
        DraftImage.draft_id == draft.id)).scalars().first()
    if row is None:
        raise HTTPException(404, "图片记录不存在")
    product = draft.product
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    ext = _ext_from_url(file.filename or "x.jpg")
    directory = ias.platform_dir(product, draft)
    directory.mkdir(parents=True, exist_ok=True)
    file_name = (f"{row.image_type}-{row.sort_order // 10 or 1:03d}"
                 f"-{int(time.time() % 100000):05d}{ext}")
    (directory / file_name).write_bytes(content)
    row.local_path = ias._rel(directory / file_name)
    row.image_id = None          # 换成方案专属图后不再指向基础素材
    db.commit()
    return {"url": f"/files/{row.local_path}", "local_path": row.local_path}


@router.post("/drafts/{draft_id}/video")
async def replace_draft_video(draft_id: int, file: UploadFile,
                              db: Session = Depends(get_db)):
    """方案视频替换（0~1 个）：落到 platform/{平台}/video/。"""
    from app.config import PRODUCTS_DIR
    from app.images.downloader import _ext_from_url

    draft = _get_draft(db, draft_id)
    product = draft.product
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    ext = _ext_from_url(file.filename or "v.mp4") or ".mp4"
    lib = "domestic" if product.source_platform == "1688" else "overseas"
    directory = (PRODUCTS_DIR / lib / product.product_code
                 / "platform" / draft.platform / "video")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"video{ext}").write_bytes(content)
    rel = (f"products/{lib}/{product.product_code}/platform/{draft.platform}"
           f"/video/video{ext}")
    row = db.execute(select(DraftImage).where(
        DraftImage.draft_id == draft.id,
        DraftImage.image_type == "video")).scalars().first()
    if row is None:
        ds.add_draft_image(db, draft, "video", None, rel, None)
    else:
        row.local_path = rel
        row.image_id = None
        db.commit()
    return {"local_path": rel, "url": f"/files/{rel}"}


@router.delete("/drafts/{draft_id}/video")
def delete_draft_video(draft_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    row = db.execute(select(DraftImage).where(
        DraftImage.draft_id == draft.id,
        DraftImage.image_type == "video")).scalars().first()
    if row is not None:
        ds.remove_draft_image(db, draft, row.id)
    return {"ok": True}


class ReorderIn(BaseModel):
    image_type: str
    ordered_ids: list[int]


@router.put("/drafts/{draft_id}/images/order")
def reorder_images(draft_id: int, payload: ReorderIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    ds.reorder_draft_images(db, draft, payload.image_type, payload.ordered_ids)
    return ds.serialize_draft(db, draft.product, draft)


@router.post("/drafts/{draft_id}/images/copy-from-base")
def copy_from_base(draft_id: int, payload: dict, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    image_type = (payload or {}).get("image_type")
    if image_type not in ("main", "detail", "spec", "video"):
        raise HTTPException(400, "不支持的类型")
    added = ds.copy_draft_images_from_base(db, draft.product, draft, image_type)
    return {"added": added, "draft": ds.serialize_draft(db, draft.product, draft)}


# ---------- 就绪度 ----------

@router.get("/drafts/{draft_id}/readiness")
def draft_readiness(draft_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    return ds.score_draft(db, draft.product, draft)


@router.get("/products/{product_id}/readiness")
def product_readiness(product_id: int, platform: Optional[str] = None,
                      db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    out = []
    for d in ds.product_plans(db, product)["drafts"]:
        if platform and d["platform"] != platform:
            continue
        out.append(ds.score_draft(db, product, _get_draft(db, d["id"])))
    return {"platform": platform, "results": out}


# ---------- 素材包导出 / 传回 / 清空（F4/F5/F6） ----------

@router.get("/products/{product_id}/asset-package")
def export_asset_package(product_id: int, draft_id: Optional[int] = None,
                         db: Session = Depends(get_db)):
    from urllib.parse import quote

    from fastapi.responses import StreamingResponse
    product = _get_product(db, product_id)
    draft = _get_draft(db, draft_id) if draft_id else None
    if draft is not None and draft.product_id != product_id:
        raise HTTPException(400, "方案不属于该商品")
    buf, filename = ias.build_asset_package(db, product, draft)
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(filename)}"})


@router.get("/products/asset-package/batch")
def export_asset_package_batch(product_ids: str, draft_platform: Optional[str] = None,
                               db: Session = Depends(get_db)):
    from urllib.parse import quote

    from fastapi.responses import StreamingResponse
    ids = [int(x) for x in product_ids.split(",") if x.strip().isdigit()]
    if not ids:
        raise HTTPException(400, "请先选择商品")
    products = [p for p in (db.get(Product, i) for i in ids) if p is not None]
    buf, filename = ias.build_asset_package_batch(db, products, draft_platform)
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(filename)}"})


@router.post("/products/{product_id}/asset-package/preview")
def preview_asset_import(product_id: int, payload: dict, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    folder = (payload or {}).get("folder") or ""
    target = (payload or {}).get("target") or "base"
    draft = _get_draft(db, payload["draft_id"]) if (payload or {}).get("draft_id") else None
    try:
        return ias.preview_import(db, product, folder, target, draft)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/products/{product_id}/asset-package/import")
def import_asset_package(product_id: int, payload: dict, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    folder = (payload or {}).get("folder") or ""
    target = (payload or {}).get("target") or "base"
    draft = _get_draft(db, payload["draft_id"]) if (payload or {}).get("draft_id") else None
    try:
        return ias.import_asset_folder(db, product, folder, target, draft)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/products/{product_id}/asset-package/import-batch")
def import_asset_batch(product_id: int, payload: dict, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    root = (payload or {}).get("root") or ""
    target = (payload or {}).get("target") or "base"
    draft = _get_draft(db, payload["draft_id"]) if (payload or {}).get("draft_id") else None
    try:
        return ias.import_asset_batch(db, root, target, draft)
    except ValueError as e:
        raise HTTPException(400, str(e))


class CopyAssetPackageIn(BaseModel):
    """导出素材 = 直接复制到本机目录（v0.2.12：文件就在本机，不走浏览器 zip 下载）。"""
    folder: str
    draft_id: Optional[int] = None
    include_video: bool = True


@router.post("/products/{product_id}/asset-package/copy")
def copy_asset_package(product_id: int, payload: CopyAssetPackageIn,
                       db: Session = Depends(get_db)):
    from pathlib import Path

    product = _get_product(db, product_id)
    draft = _get_draft(db, payload.draft_id) if payload.draft_id else None
    if draft is not None and draft.product_id != product_id:
        raise HTTPException(400, "方案不属于该商品")
    if not payload.folder:
        raise HTTPException(400, "请先选择目标目录")
    try:
        return ias.copy_asset_package(db, product, draft, Path(payload.folder),
                                      payload.include_video)
    except ValueError as e:
        raise HTTPException(400, str(e))


class CopyAssetBatchIn(BaseModel):
    """批量导出素材：库页工具栏「导出素材」，按当前库+方案视图复制到 root 下
    每商品一个「货号-平台」子目录（与批量传回的匹配规则一致）。
    product_ids 给定时只导勾选的那些（勾几个导几个，2026-09-24 用户口径）；
    为空 = 当前视图全部。"""
    root: str
    library: str = "domestic"
    platform: Optional[str] = None
    include_video: bool = False
    product_ids: list[int] = []


@router.post("/products/asset-package/copy-batch")
def copy_asset_package_batch(payload: CopyAssetBatchIn,
                             db: Session = Depends(get_db)):
    from pathlib import Path

    if not payload.root:
        raise HTTPException(400, "请先选择目标目录")
    stmt = select(Product)
    if payload.product_ids:
        stmt = stmt.where(Product.id.in_(payload.product_ids))
    if payload.library == "domestic":
        stmt = stmt.where(Product.source_platform == "1688")
    elif payload.library == "overseas":
        stmt = stmt.where(Product.source_platform != "1688")
    products = db.execute(stmt).scalars().unique().all()
    if not products:
        raise HTTPException(400, "该库没有商品")
    try:
        return ias.copy_asset_package_batch(
            db, products, payload.platform or None, Path(payload.root),
            payload.include_video)
    except ValueError as e:
        raise HTTPException(400, str(e))


class ImportAssetBatchIn(BaseModel):
    """批量传回素材（库页工具栏「传回素材」，v0.2.12）：root 下的子目录按货号
    匹配商品；方案视图里每个商品归位到它自己的方案，未建方案的商品跳过。"""
    root: str
    library: str = "domestic"
    platform: Optional[str] = None


@router.post("/products/asset-package/import-batch")
def import_asset_package_batch_all(payload: ImportAssetBatchIn,
                                   db: Session = Depends(get_db)):
    if not payload.root:
        raise HTTPException(400, "请先选择素材总目录")
    try:
        return ias.import_asset_batch(db, payload.root, "base", None,
                                      payload.platform or None, payload.library)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/assets/undo/{batch_id}")
def undo_asset_import(batch_id: str, db: Session = Depends(get_db)):
    try:
        return ias.undo_import(db, batch_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/assets/undo/latest")
def latest_undoable(db: Session = Depends(get_db)):
    return ias.latest_undoable_batch(db)


class ClearAssetsIn(BaseModel):
    target: str = "base"
    draft_id: Optional[int] = None
    image_types: list[str] = []


@router.post("/products/{product_id}/assets/clear")
def clear_assets(product_id: int, payload: ClearAssetsIn, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    draft = _get_draft(db, payload.draft_id) if payload.draft_id else None
    try:
        return ias.clear_assets(db, product, payload.target, draft,
                                payload.image_types)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/assets/upload")
async def upload_assets(
    product_id: int = Form(...),
    image_type: str = Form("main"),
    target: str = Form("base"),
    draft_id: Optional[int] = Form(None),
    spec_value: str = Form(""),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
):
    """批量上传（F6）：按主图/详情图/规格图/视频分类传到基础素材或某个平台方案。"""
    product = _get_product(db, product_id)
    draft = _get_draft(db, draft_id) if draft_id else None
    # 注意：save_uploaded_files 是**同步**函数，不能 await（原来写成 await 直接 500，
    # 整个「素材包 → 上传」功能一直不可用；2026-09-20 修）。文件读取才是异步的。
    try:
        saved = ias.save_uploaded_files(
            db, product, target, draft, image_type,
            [(f.filename or "upload.jpg", await f.read()) for f in files],
            spec_value)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"saved": saved}


# ---------- 导出上架素材包（F14） ----------

@router.get("/drafts/{draft_id}/listing-package")
def export_listing_package(draft_id: int, db: Session = Depends(get_db)):
    from urllib.parse import quote

    from fastapi.responses import StreamingResponse
    draft = _get_draft(db, draft_id)
    buf, filename = ias.build_listing_package(db, draft)
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(filename)}"})
