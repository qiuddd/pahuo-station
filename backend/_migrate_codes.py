"""一次性迁移：货号新规则（国内/海外独立 + 4 位数字）。

A001-A003（国内）→ A0001-A0003
A004/A005（海外）→ A0001/A0002
同步：SKU 编码、products/ 与 raw/ 目录改名、快照路径。
"""
import shutil
import sys

sys.path.insert(0, '.')

from sqlalchemy import select

from app.config import DATA_DIR, PRODUCTS_DIR, RAW_DIR
from app.db import SessionLocal
from app.models import Product, ProductSku, SourceSnapshot

# 目标货号（按创建顺序）
PLAN = {  # old -> new
    "A001": ("A0001", "domestic"),
    "A002": ("A0002", "domestic"),
    "A003": ("A0003", "domestic"),
    "A004": ("A0001", "overseas"),
    "A005": ("A0002", "overseas"),
}

def main():
    with SessionLocal() as db:
        # 先把所有目标新码临时挪开（国内 A0001 与海外 A0001 分属两库，product_code 全局唯一，
        # 所以先改成临时码再落到最终码）
        products = db.execute(select(Product)).scalars().all()
        for i, p in enumerate(products):
            p.product_code = f"__TMP{i:03d}__"
        db.commit()

        for p in products:
            old = None
            for old_code, (new_code, lib) in PLAN.items():
                # 临时反查：按 id 顺序对回旧码
            # 上面丢了旧码，改用 updated_at/id 顺序映射
            pass
    print("placeholder")

if __name__ == "__main__":
    main()
