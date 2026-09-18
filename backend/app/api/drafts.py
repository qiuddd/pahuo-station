"""平台方案 API（V2.1 §5/§6/§10：F1 平台方案 / F2 规格上架子集 / F3 图片组 / F10 就绪度）。"""
from typing import Optional

from fastapi import (APIRouter, Depends, File, Form, HTTPException, UploadFile)
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import PlatformDraft, Product, ProductImage, ProductSku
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


# ---------- 商品的全部方案（抽屉平台切换器数据源） ----------

@router.get("/products/{product_id}/plans")
def get_product_plans(product_id: int, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    return ds.product_plans(db, product)


@router.post("/products/{product_id}/plans", status_code=201)
def create_plan(product_id: int, payload: dict, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    platform = (payload or {}).get("platform")
    if not platform:
        raise HTTPException(400, "缺少 platform")
    try:
        draft = ds.create_draft(db, product, platform)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ds.serialize_draft(db, product, draft)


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
    draft = _get_draft(db, draft_id)
    ds.delete_draft(db, draft)
    return {"ok": True}


# ---------- 规格上架子集（F2） ----------

class ListedIn(BaseModel):
    updates: list[dict]              # [{product_sku_id, is_listed, price_cents?, stock?}]


class BulkListedIn(BaseModel):
    rule: str                        # all | spec_value | out_of_stock
    is_listed: bool = True
    dim: Optional[str] = None
    value: Optional[str] = None


@router.put("/drafts/{draft_id}/skus")
def set_listed(draft_id: int, payload: ListedIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    if not payload.updates:
        raise HTTPException(400, "没有要更新的规格")
    changed = ds.set_sku_listed(db, draft, payload.updates)
    return {"updated": changed,
            "draft": ds.serialize_draft(db, draft.product, draft)}


@router.post("/drafts/{draft_id}/skus/bulk")
def bulk_listed(draft_id: int, payload: BulkListedIn, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    if payload.rule not in ("all", "spec_value", "out_of_stock"):
        raise HTTPException(400, "不支持的批量规则")
    if payload.rule == "spec_value" and not payload.value:
        raise HTTPException(400, "按规格值批量时必须给出规格值")
    changed = ds.bulk_listed_by_rule(
        db, draft.product, draft, payload.rule, payload.is_listed,
        payload.dim, payload.value)
    return {"updated": changed,
            "draft": ds.serialize_draft(db, draft.product, draft)}


@router.post("/products/{product_id}/plans/exclude-out-of-stock")
def exclude_out_of_stock(product_id: int, db: Session = Depends(get_db)):
    """一键取消勾选所有「货源库存为 0」的规格——全部平台方案一起处理（V2.1 §6 联动点 1）。"""
    _get_product(db, product_id)
    changed = ds.out_of_stock_sku_ids_all_drafts(db, product_id)
    return {"updated": changed}


# ---------- 图片组（F3） ----------

class DraftImageIn(BaseModel):
    image_type: str                  # main | detail | spec | video
    image_id: Optional[int] = None   # 引用基础素材（共享文件）
    local_path: Optional[str] = None  # 方案专属图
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
    """从基础素材补拷某一类图（只复制记录，共享文件）。"""
    draft = _get_draft(db, draft_id)
    image_type = (payload or {}).get("image_type")
    if image_type not in ("main", "detail", "spec", "video"):
        raise HTTPException(400, "不支持的类型")
    added = ds.copy_draft_images_from_base(db, draft.product, draft, image_type)
    return {"added": added, "draft": ds.serialize_draft(db, draft.product, draft)}


@router.get("/drafts/{draft_id}/readiness")
def draft_readiness(draft_id: int, db: Session = Depends(get_db)):
    draft = _get_draft(db, draft_id)
    result = ds.score_draft(db, draft.product, draft)
    return {**result, "platform": draft.platform,
            "platform_label": (ds.template_map(db).get(draft.platform).label
                               if ds.template_map(db).get(draft.platform)
                               else draft.platform)}


@router.get("/products/{product_id}/readiness")
def product_readiness(product_id: int, platform: Optional[str] = None,
                      db: Session = Depends(get_db)):
    """指定商品的各平台方案就绪度（不传 platform 返回全部方案）。"""
    product = _get_product(db, product_id)
    plans = ds.product_plans(db, product)
    out = []
    for d in plans["drafts"]:
        if platform and d["platform"] != platform:
            continue
        draft = _get_draft(db, d["id"])
        out.append(ds.score_draft(db, product, draft))
    return {"platform": platform, "results": out}


# ---------- 素材包导出 / 批量传回 / 清空（F4/F5/F6） ----------

@router.get("/products/{product_id}/asset-package")
def export_asset_package(product_id: int, draft_id: Optional[int] = None,
                         db: Session = Depends(get_db)):
    """导出素材包 zip（按「序号-类型」目录结构 + 商品信息.txt）。"""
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
    """批量导出素材包（多个商品打成一个 zip）。"""
    from urllib.parse import quote

    from fastapi.responses import StreamingResponse
    ids = [int(x) for x in product_ids.split(",") if x.strip().isdigit()]
    if not ids:
        raise HTTPException(400, "请先选择商品")
    products = [db.get(Product, i) for i in ids]
    products = [p for p in products if p is not None]
    buf, filename = ias.build_asset_package_batch(db, products, draft_platform)
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(filename)}"})


@router.post("/products/{product_id}/asset-package/preview")
def preview_asset_import(product_id: int, payload: dict, db: Session = Depends(get_db)):
    """传回前预览：将影响哪些图、规格图缺哪些（V2.1 §7 安全机制）。"""
    product = _get_product(db, product_id)
    folder = (payload or {}).get("folder") or ""
    target = (payload or {}).get("target") or "base"
    draft_id = (payload or {}).get("draft_id")
    draft = _get_draft(db, draft_id) if draft_id else None
    try:
        return ias.preview_import(db, product, folder, target, draft)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/products/{product_id}/asset-package/import")
def import_asset_package(product_id: int, payload: dict, db: Session = Depends(get_db)):
    """批量传回（按文件名归位）：规格图必须齐、主图/详情图自由增减。"""
    product = _get_product(db, product_id)
    folder = (payload or {}).get("folder") or ""
    target = (payload or {}).get("target") or "base"
    draft_id = (payload or {}).get("draft_id")
    draft = _get_draft(db, draft_id) if draft_id else None
    try:
        return ias.import_asset_folder(db, product, folder, target, draft)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/products/{product_id}/asset-package/import-batch")
def import_asset_batch(product_id: int, payload: dict, db: Session = Depends(get_db)):
    """选总目录批量传回：扫描子目录，按货号匹配商品（V2.1 §7）。"""
    product = _get_product(db, product_id)
    root = (payload or {}).get("root") or ""
    target = (payload or {}).get("target") or "base"
    draft_id = (payload or {}).get("draft_id")
    draft = _get_draft(db, draft_id) if draft_id else None
    try:
        return ias.import_asset_batch(db, root, target, draft)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/assets/undo/{batch_id}")
def undo_asset_import(batch_id: str, db: Session = Depends(get_db)):
    """撤销本次导入（保留最近一次，V2.1 §7）。"""
    try:
        return ias.undo_import(db, batch_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/assets/undo/latest")
def latest_undoable(db: Session = Depends(get_db)):
    return ias.latest_undoable_batch(db)


class ClearAssetsIn(BaseModel):
    target: str = "base"             # base | draft
    draft_id: Optional[int] = None
    image_types: list[str] = []      # main | detail | spec | video


@router.post("/products/{product_id}/assets/clear")
def clear_assets(product_id: int, payload: ClearAssetsIn, db: Session = Depends(get_db)):
    """全部清空（先自动备份可撤销；原图移回收站，V2.1 §7/F6）。"""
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
    """批量上传（F6）：支持按主图/详情图/规格图/视频分类上传到基础素材或某个平台方案。"""
    product = _get_product(db, product_id)
    draft = _get_draft(db, draft_id) if draft_id else None
    try:
        saved = await ias.save_uploaded_files(
            db, product, target, draft, image_type,
            [(f.filename or "upload.jpg", await f.read()) for f in files],
            spec_value)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"saved": saved}


# ---------- 导出上架素材包（F14） ----------

@router.get("/drafts/{draft_id}/listing-package")
def export_listing_package(draft_id: int, db: Session = Depends(get_db)):
    """导出该平台方案的完整发布素材（含文案与已上架规格的图，SKU 重新连续编号）。"""
    from urllib.parse import quote

    from fastapi.responses import StreamingResponse
    draft = _get_draft(db, draft_id)
    buf, filename = ias.build_listing_package(db, draft)
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(filename)}"})
