"""SKU API。"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.images.downloader import _ext_from_url
from app.models import Product, ProductSku
from app.services import product_service as ps

router = APIRouter(prefix="/api/skus", tags=["skus"])


class SkuPatch(BaseModel):
    work_specification: Optional[list[dict] | str] = None
    list_price_cents: Optional[int] = None
    source_stock: Optional[int] = None
    manual_sale_status: Optional[str] = None      # unlisted | listed


class SkuCreate(BaseModel):
    spec: str = ""                       # "颜色：红色" 或 "颜色：红色 / 尺寸：M"
    list_price_cents: Optional[int] = None
    source_stock: Optional[int] = None             # 库存
    source_unit_price_cents: Optional[int] = None  # 货源价（分）


def _get_sku(db: Session, sku_id: int) -> ProductSku:
    sku = db.get(ProductSku, sku_id)
    if not sku:
        raise HTTPException(404, "SKU 不存在")
    return sku


@router.post("/by-product/{product_id}", status_code=201)
def create_sku(product_id: int, payload: SkuCreate,
               db: Session = Depends(get_db)):
    """新增 SKU（人工添加）。"""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    spec_text = (payload.spec or "").strip()
    spec = ([{"name": p.split("：", 1)[0], "value": p.split("：", 1)[1]}
             for p in spec_text.split(" / ") if "：" in p]
            if spec_text else [])
    import json as _json
    # 计算下一个内部编码序号
    existing = db.execute(select(ProductSku).where(
        ProductSku.product_id == product_id)).scalars().all()
    max_seq = 0
    prefix = f"{product.product_code}-"
    for s in existing:
        tail = (s.internal_sku_code or "").replace(prefix, "")
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    sku = ProductSku(
        product_id=product_id,
        internal_sku_code=f"{prefix}{max_seq + 1:03d}",
        source_sku_id=f"manual-{product_id}-{max_seq + 1}",
        work_specification_json=_json.dumps(spec, ensure_ascii=False),
        list_price_cents=payload.list_price_cents,
        source_stock=payload.source_stock,
        source_unit_price_cents=payload.source_unit_price_cents,
        stock_status="unknown",
    )
    from app.services.product_service import stock_status, _low_stock_threshold
    sku.stock_status = stock_status(payload.source_stock,
                                    _low_stock_threshold(db))
    db.add(sku)
    db.commit()
    return ps.get_product_detail(db, product_id)


class BulkDeleteIn(BaseModel):
    sku_ids: list[int]


@router.post("/bulk-delete")
def bulk_delete_skus(payload: BulkDeleteIn, db: Session = Depends(get_db)):
    """批量删除 SKU（商品详情抽屉勾选后一次删除）。"""
    if not payload.sku_ids:
        raise HTTPException(400, "请先勾选要删除的 SKU")
    deleted = 0
    for sku_id in payload.sku_ids:
        sku = db.get(ProductSku, sku_id)
        if sku:
            db.delete(sku)
            deleted += 1
    db.commit()
    return {"deleted": deleted}


@router.patch("/{sku_id}")
def patch_sku(sku_id: int, payload: SkuPatch, db: Session = Depends(get_db)):
    sku = _get_sku(db, sku_id)
    data = payload.model_dump(exclude_none=True)
    if "list_price_cents" in data and payload.list_price_cents is None:
        data["list_price_cents"] = None
    if "source_stock" in data and payload.source_stock is None:
        data["source_stock"] = None
    ps.update_sku(db, sku, data)
    return ps.get_product_detail(db, sku.product_id)


class BulkStockIn(BaseModel):
    source_stock: Optional[int] = None   # None=全部置为未知


@router.post("/by-product/{product_id}/bulk-stock")
def bulk_stock(product_id: int, payload: BulkStockIn,
               db: Session = Depends(get_db)):
    """一键把商品全部 SKU 的库存同步为指定值。"""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    ps.bulk_update_stock(db, product, payload.source_stock)
    return ps.get_product_detail(db, product_id)


class BulkStatusIn(BaseModel):
    manual_sale_status: str                      # listed | unlisted
    sku_ids: Optional[list[int]] = None          # 不传 = 全部款式


@router.post("/by-product/{product_id}/bulk-status")
def bulk_status(product_id: int, payload: BulkStatusIn,
                db: Session = Depends(get_db)):
    """一键上架/下架：全部款式或勾选的款式，一个事务提交。"""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    try:
        updated = ps.bulk_update_status(
            db, product, payload.manual_sale_status, payload.sku_ids)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"updated": updated}


@router.delete("/{sku_id}")
def delete_sku(sku_id: int, db: Session = Depends(get_db)):
    sku = _get_sku(db, sku_id)
    product_id = sku.product_id
    db.delete(sku)
    db.commit()
    return ps.get_product_detail(db, product_id)


@router.post("/{sku_id}/image")
async def upload_sku_image(sku_id: int, file: UploadFile,
                           db: Session = Depends(get_db)):
    """SKU 规格图片上传/替换（PRD #23）。"""
    sku = _get_sku(db, sku_id)
    from app.config import PRODUCTS_DIR
    lib = "domestic" if sku.product.source_platform == "1688" else "overseas"
    content = await file.read()
    ext = _ext_from_url(file.filename or "x.jpg")
    directory = PRODUCTS_DIR / lib / sku.product.product_code / "sku"
    directory.mkdir(parents=True, exist_ok=True)
    file_name = f"{sku.internal_sku_code}{ext}"
    (directory / file_name).write_bytes(content)
    sku.local_sku_image_path = \
        f"products/{lib}/{sku.product.product_code}/sku/{file_name}"
    db.commit()
    return {"local_sku_image_path": sku.local_sku_image_path,
            "url": f"/files/{sku.local_sku_image_path}"}
