"""内部货号生成：A001 / A001-001（数据库主键仍是整数 id，PRD #9）。"""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product, ProductSku

_CODE_RE = re.compile(r"^A(\d+)$")


def next_product_code(db: Session) -> str:
    codes = db.execute(select(Product.product_code)).scalars().all()
    max_num = 0
    for c in codes:
        m = _CODE_RE.match(c or "")
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"A{max_num + 1:03d}"


def next_sku_code(db: Session, product: Product) -> str:
    n = len(product.skus)
    return f"{product.product_code}-{n + 1:03d}"


def unique_sku_codes(product_code: str, count: int) -> list[str]:
    return [f"{product_code}-{i + 1:03d}" for i in range(count)]
