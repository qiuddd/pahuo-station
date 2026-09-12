"""一次性迁移（2026-09-13）：货号新规则落地到存量数据。

- products 表重建（货号唯一约束改为同库内唯一）——由 app.migrations 完成
- 存量货号：国内 A001-A003 → A0001-A0003；海外 A004/A005 → A0001/A0002
- SKU 编码前缀同步；products/ 与 raw/ 目录搬入 {domestic|overseas}/ 桶；
  快照与视频路径同步更新。

用法：cd backend && python _migrate_codes_202609.py
"""
import shutil
import sys

sys.path.insert(0, '.')

from sqlalchemy import select

from app.config import DATA_DIR, PRODUCTS_DIR, RAW_DIR
from app.db import SessionLocal
from app.migrations import run_migrations
from app.models import Product, ProductSku, SourceSnapshot

# old -> (新货号)
RENAME = {
    "A001": "A0001",  # 国内
    "A002": "A0002",
    "A003": "A0003",
    "A004": "A0001",  # 海外（独立序列）
    "A005": "A0002",
}


def lib_of(platform: str) -> str:
    return "domestic" if platform == "1688" else "overseas"


def main():
    run_migrations()  # 先重建表（去全局唯一）

    with SessionLocal() as db:
        # 第一步：全部先挪到临时码，避免新码（两库都有 A0001）与旧码空间冲突
        products = db.execute(select(Product).order_by(Product.id)).scalars().all()
        temp_map = {}
        for i, p in enumerate(products):
            temp = f"__M{i:03d}__"
            temp_map[p.id] = (p.product_code, temp)
            p.product_code = temp
        db.commit()

        # 第二步：目录搬进库桶 + 改新码
        for p in products:
            old_code, temp = temp_map[p.id]
            new_code = RENAME[old_code]
            lib = lib_of(p.source_platform)

            for base in (PRODUCTS_DIR, RAW_DIR):
                # 兼容旧平铺结构
                old_dir = base / old_code
                if not old_dir.exists():
                    old_dir = base / "overseas" / old_code
                    if not old_dir.exists():
                        old_dir = base / "domestic" / old_code
                if old_dir.exists():
                    new_dir = base / lib / new_code
                    new_dir.parent.mkdir(parents=True, exist_ok=True)
                    if not new_dir.exists():
                        shutil.move(str(old_dir), str(new_dir))

            p.product_code = new_code
            print(f"{old_code} ({lib}) -> {new_code}")

        # 第三步：SKU 编码前缀、快照路径、视频路径
        for p in products:
            new_code = p.product_code
            for sku in p.skus:
                parts = sku.internal_sku_code.split("-", 1)
                seq = parts[1] if len(parts) > 1 else "001"
                sku.internal_sku_code = f"{new_code}-{seq}"
                if sku.local_sku_image_path:
                    sku.local_sku_image_path = _reloc(sku.local_sku_image_path, new_code, p)
            db.commit()

        for snap in db.execute(select(SourceSnapshot)).scalars().all():
            p = db.get(Product, snap.product_id)
            if p and p.product_code in (snap.file_path or ""):
                lib = lib_of(p.source_platform)
                fname = (snap.file_path or "").replace("\\", "/").split("/")[-1]
                snap.file_path = f"raw/{lib}/{p.product_code}/{fname}"
        db.commit()

        for p in products:
            if p.local_video_path:
                p.local_video_path = _reloc(p.local_video_path, p.product_code, p)
        db.commit()

        # 校验
        print("\n=== 迁移结果 ===")
        for p in db.execute(select(Product).order_by(Product.id)).scalars().all():
            print(f"  {p.product_code} ({p.source_platform}) "
                  f"SKU示例: {p.skus[0].internal_sku_code if p.skus else '-'}")


def _reloc(rel_path: str, new_code: str, product: Product) -> str:
    """把 local_path 改写为库桶 + 新货号路径。"""
    lib = lib_of(product.source_platform)
    parts = rel_path.replace("\\", "/").split("/")
    # parts: products/{code}/{rest...} 或 products/{lib}/{code}/{rest...}
    rest = [x for x in parts if x not in ("products", "domestic", "overseas") and x != product.product_code]
    old_code = None
    for x in parts:
        if x.startswith("A") and x[1:].isdigit():
            old_code = x
    rest = [x for x in rest if x != old_code]
    return f"products/{lib}/{new_code}/{'/'.join(rest)}"


if __name__ == "__main__":
    main()
