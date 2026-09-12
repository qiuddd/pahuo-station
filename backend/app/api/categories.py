"""分类 / 供应商 API。"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Category, Product, Supplier

router = APIRouter(prefix="/api", tags=["categories"])


# ---------- 分类（PRD #10） ----------

class CategoryIn(BaseModel):
    name: str
    sort_order: int = 0
    code_prefix: Optional[str] = None   # 货号字母代码（1 个字母，A-Z）


class CategoryPatch(BaseModel):
    name: Optional[str] = None
    sort_order: Optional[int] = None
    code_prefix: Optional[str] = None


def _validate_prefix(raw: str | None) -> str | None:
    """字母代码校验：1 个字母（存大写）；空 = 清除。"""
    if raw is None:
        return None
    text = raw.strip().upper()
    if not text:
        return None
    if not (len(text) == 1 and text.isalpha()):
        raise HTTPException(400, "字母代码只能是 1 个英文字母（A-Z）")
    return text


def _prefix_taken(db: Session, prefix: str, exclude_id: int | None = None) -> bool:
    stmt = select(Category).where(Category.code_prefix == prefix)
    if exclude_id:
        stmt = stmt.where(Category.id != exclude_id)
    return db.execute(stmt).scalars().first() is not None


@router.get("/categories")
def list_categories(db: Session = Depends(get_db)):
    cats = db.execute(select(Category).order_by(
        Category.sort_order, Category.id)).scalars().all()
    counts = dict(db.execute(
        select(Product.category_id, func.count(Product.id))
        .group_by(Product.category_id)).all())
    return [{"id": c.id, "name": c.name, "sort_order": c.sort_order,
             "code_prefix": c.code_prefix,
             "product_count": counts.get(c.id, 0)} for c in cats]


@router.post("/categories", status_code=201)
def create_category(payload: CategoryIn, db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "分类名称不能为空")
    exists = db.execute(select(Category).where(Category.name == name)).scalars().first()
    if exists:
        raise HTTPException(400, f"分类“{name}”已存在")
    prefix = _validate_prefix(payload.code_prefix)
    if prefix and _prefix_taken(db, prefix):
        raise HTTPException(400, f"字母代码 {prefix} 已被其他分类使用")
    cat = Category(name=name, sort_order=payload.sort_order, code_prefix=prefix)
    db.add(cat)
    db.commit()
    return {"id": cat.id, "name": cat.name, "sort_order": cat.sort_order}


@router.patch("/categories/{category_id}")
def patch_category(category_id: int, payload: CategoryPatch,
                   db: Session = Depends(get_db)):
    cat = db.get(Category, category_id)
    if not cat:
        raise HTTPException(404, "分类不存在")
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "分类名称不能为空")
        cat.name = name
    if payload.sort_order is not None:
        cat.sort_order = payload.sort_order
    if "code_prefix" in payload.model_dump(exclude_none=False):
        prefix = _validate_prefix(payload.code_prefix)
        if prefix and _prefix_taken(db, prefix, exclude_id=cat.id):
            raise HTTPException(400, f"字母代码 {prefix} 已被其他分类使用")
        cat.code_prefix = prefix
    db.commit()
    return {"id": cat.id, "name": cat.name, "sort_order": cat.sort_order,
            "code_prefix": cat.code_prefix}


@router.delete("/categories/{category_id}")
def delete_category(category_id: int, db: Session = Depends(get_db)):
    cat = db.get(Category, category_id)
    if not cat:
        raise HTTPException(404, "分类不存在")
    db.delete(cat)  # 商品的 category_id 置空（SET NULL）
    db.commit()
    return {"ok": True}


# ---------- 供应商 ----------

class SupplierPatch(BaseModel):
    company_name: Optional[str] = None
    shop_name: Optional[str] = None
    shop_url: Optional[str] = None
    shipping_address: Optional[str] = None
    return_address: Optional[str] = None
    contact_info: Optional[str] = None
    notes: Optional[str] = None


@router.get("/suppliers")
def list_suppliers(q: Optional[str] = None, db: Session = Depends(get_db)):
    stmt = select(Supplier).order_by(Supplier.id.desc())
    if q:
        like = f"%{q}%"
        stmt = stmt.where((Supplier.company_name.like(like))
                          | (Supplier.shop_name.like(like)))
    suppliers = db.execute(stmt).scalars().all()
    counts = dict(db.execute(
        select(Product.supplier_id, func.count(Product.id))
        .group_by(Product.supplier_id)).all())
    return [{"id": s.id, "source_supplier_id": s.source_supplier_id,
             "company_name": s.company_name, "shop_id": s.shop_id,
             "shop_name": s.shop_name, "shop_url": s.shop_url,
             "shipping_address": s.shipping_address,
             "return_address": s.return_address,
             "contact_info": s.contact_info, "notes": s.notes,
             "product_count": counts.get(s.id, 0)} for s in suppliers]


@router.patch("/suppliers/{supplier_id}")
def patch_supplier(supplier_id: int, payload: SupplierPatch,
                   db: Session = Depends(get_db)):
    s = db.get(Supplier, supplier_id)
    if not s:
        raise HTTPException(404, "供应商不存在")
    for k, v in payload.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    db.commit()
    return {"ok": True}
