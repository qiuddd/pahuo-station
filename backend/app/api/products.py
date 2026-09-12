"""商品 API（PRD #127）。"""
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Product, ProductRuleOverride
from app.services import product_service as ps

router = APIRouter(prefix="/api/products", tags=["products"])


class ManualProductIn(BaseModel):
    work_title: str
    category_id: Optional[int] = None
    work_description: Optional[str] = None
    notes: Optional[str] = None
    skus: list[dict] = []


class ProductPatch(BaseModel):
    work_title: Optional[str] = None
    work_description: Optional[str] = None
    notes: Optional[str] = None
    category_id: Optional[int] = None
    manual_sale_status: Optional[str] = None
    product_code: Optional[str] = None
    source_shipping_fee_cents: Optional[int] = None


class BulkUpdateIn(BaseModel):
    action: str
    product_ids: list[int]
    params: dict = {}


class OverrideIn(BaseModel):
    rule_definition_id: int
    override_value: Optional[int] = None   # 分 或 bps；null=清除值覆盖
    enabled_override: Optional[bool] = None


def _get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "商品不存在")
    return product


@router.get("")
def list_products(
    q: Optional[str] = None,
    category_id: Optional[int] = None,
    status: Optional[str] = None,
    stock: Optional[str] = None,
    margin_below_target: bool = False,
    has_override: bool = False,
    unorganized: bool = False,
    library: Optional[str] = None,
    sort: str = "created_desc",
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    return ps.list_products(db, q=q, category_id=category_id, status=status,
                            stock=stock, margin_below_target=margin_below_target,
                            has_override=has_override, unorganized=unorganized,
                            library=library,
                            sort=sort, page=page, page_size=page_size)


@router.get("/export")
def export_products(library: Optional[str] = None, db: Session = Depends(get_db)):
    """一键导出商品库表格（xlsx，浏览器直接下载）。"""
    from app.services.export_service import build_workbook
    if library not in (None, "domestic", "overseas"):
        raise HTTPException(400, "library 只能是 domestic / overseas")
    buf, filename = build_workbook(db, library)
    encoded = quote(filename)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{encoded}"})


@router.post("", status_code=201)
def create_product(payload: ManualProductIn, db: Session = Depends(get_db)):
    try:
        product = ps.create_product_manual(db, payload.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ps.get_product_detail(db, product.id)


@router.get("/{product_id}")
def get_product(product_id: int, db: Session = Depends(get_db)):
    detail = ps.get_product_detail(db, product_id)
    if not detail:
        raise HTTPException(404, "商品不存在")
    return detail


@router.patch("/{product_id}")
def patch_product(product_id: int, payload: ProductPatch,
                  db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    try:
        ps.update_product(db, product,
                          {k: v for k, v in payload.model_dump().items()
                           if v is not None})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return ps.get_product_detail(db, product_id)


@router.delete("/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    product = _get_product(db, product_id)
    ps.delete_product(db, product)
    return {"ok": True}


@router.post("/bulk-update")
def bulk_update(payload: BulkUpdateIn, db: Session = Depends(get_db)):
    if not payload.product_ids:
        raise HTTPException(400, "请先选择商品")
    try:
        count = ps.bulk_update(db, payload.action, payload.product_ids,
                               payload.params)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"updated": count}


@router.put("/{product_id}/overrides")
def set_override(product_id: int, payload: OverrideIn,
                 db: Session = Depends(get_db)):
    _get_product(db, product_id)
    ov = db.execute(select(ProductRuleOverride).where(
        ProductRuleOverride.product_id == product_id,
        ProductRuleOverride.rule_definition_id == payload.rule_definition_id)
    ).scalars().first()
    if payload.override_value is None and payload.enabled_override is None:
        if ov:
            db.delete(ov)
            db.commit()
        return {"ok": True}
    if ov is None:
        ov = ProductRuleOverride(product_id=product_id,
                                 rule_definition_id=payload.rule_definition_id)
        db.add(ov)
    if payload.override_value is not None:
        ov.override_value = payload.override_value
    if payload.enabled_override is not None:
        ov.enabled_override = payload.enabled_override
    db.commit()
    return ps.get_product_detail(db, product_id)


@router.delete("/{product_id}/overrides/{rule_definition_id}")
def clear_override(product_id: int, rule_definition_id: int,
                   db: Session = Depends(get_db)):
    ov = db.execute(select(ProductRuleOverride).where(
        ProductRuleOverride.product_id == product_id,
        ProductRuleOverride.rule_definition_id == rule_definition_id)
    ).scalars().first()
    if ov:
        db.delete(ov)
        db.commit()
    return {"ok": True}
