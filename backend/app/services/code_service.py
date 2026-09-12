"""内部货号生成。

规则（2026-09-13 改版）：
- 格式：[分类字母代码][4 位数字]，如 A0001；分类字母在分类管理中设置（A/B/C/D…），
  未分类或分类未设字母时用默认前缀 A。
- 国内（1688）与海外（亚马逊/eBay 等）**各自独立计数**：互不连号。
- 序列按（库, 前缀）取现有最大号 +1；删除商品产生的空号不回收复用。

SKU 编码 = 货号-001（同前缀格式沿用 3 位序号）。
"""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Category, Product, ProductSku

_CODE_RE = re.compile(r"^([A-Z])(\d{3,})$")
DEFAULT_PREFIX = "A"


def category_prefix(db: Session, category_id: int | None) -> str:
    """分类的货号字母代码；未分类或未设置 → 默认 A。"""
    if not category_id:
        return DEFAULT_PREFIX
    cat = db.get(Category, category_id)
    if cat and cat.code_prefix and re.fullmatch(r"[A-Za-z]", cat.code_prefix.strip()):
        return cat.code_prefix.strip().upper()
    return DEFAULT_PREFIX


def next_product_code(db: Session, platform: str,
                      category_id: int | None = None) -> str:
    """生成下一个货号：按（库, 前缀）独立计数，4 位数字。"""
    is_domestic = platform == "1688"
    prefix = category_prefix(db, category_id)
    # 只统计本库（国内/海外互不连号）内同前缀的最大号
    stmt = select(Product.product_code).where(
        Product.source_platform == "1688" if is_domestic
        else Product.source_platform != "1688")
    max_num = 0
    for c in db.execute(stmt).scalars():
        m = _CODE_RE.match(c or "")
        if m and m.group(1) == prefix:
            max_num = max(max_num, int(m.group(2)))
    return f"{prefix}{max_num + 1:04d}"


def next_sku_code(db: Session, product: Product) -> str:
    n = len(product.skus)
    return f"{product.product_code}-{n + 1:03d}"


def unique_sku_codes(product_code: str, count: int) -> list[str]:
    return [f"{product_code}-{i + 1:03d}" for i in range(count)]
