"""续跑迁移：完成 SKU 编码/图片文件名/快照路径/视频路径的收尾。"""
import re
import shutil
import sys

sys.path.insert(0, '.')

from sqlalchemy import select

from app.config import DATA_DIR, PRODUCTS_DIR
from app.db import SessionLocal
from app.migrations import run_migrations
from app.models import Product, SourceSnapshot

LIB_OF = {"1688": "domestic"}


def lib_of(platform: str) -> str:
    return LIB_OF.get(platform, "overseas")


def main():
    run_migrations()  # product_skus 表重建（组合唯一）

    with SessionLocal() as db:
        for p in db.execute(select(Product)).scalars().all():
            lib = lib_of(p.source_platform)
            code = p.product_code
            # 1) SKU 编码 + 规格图路径与文件名
            for sku in p.skus:
                m = re.match(r"^A(\d+)-(\d+)$", sku.internal_sku_code)
                seq = m.group(2) if m else None
                expected = f"{code}-{seq}" if seq else None
                if sku.internal_sku_code != expected and expected:
                    sku.internal_sku_code = expected
                if sku.local_sku_image_path:
                    old_rel = sku.local_sku_image_path.replace("\\", "/")
                    fname = old_rel.split("/")[-1]           # A001-001.jpg
                    ext = fname.rsplit(".", 1)[-1]
                    # 目录以新码 + 库桶为准，文件名以新 SKU 码为准
                    new_rel = f"products/{lib}/{code}/sku/{expected}.{ext}"
                    old_abs = DATA_DIR / old_rel
                    new_abs = DATA_DIR / new_rel
                    if old_rel != new_rel and old_abs.exists():
                        new_abs.parent.mkdir(parents=True, exist_ok=True)
                        if new_abs.exists():
                            new_abs.unlink()
                        shutil.move(str(old_abs), str(new_abs))
                    sku.local_sku_image_path = new_rel
            db.commit()

            # 2) 视频路径
            if p.local_video_path:
                rel = p.local_video_path.replace("\\", "/")
                fname = rel.split("/")[-1]
                new_rel = f"products/{lib}/{code}/video/{fname}"
                old_abs = DATA_DIR / rel
                new_abs = DATA_DIR / new_rel
                if rel != new_rel and old_abs.exists():
                    new_abs.parent.mkdir(parents=True, exist_ok=True)
                    if not new_abs.exists():
                        shutil.move(str(old_abs), str(new_abs))
                p.local_video_path = new_rel
            db.commit()

        # 3) 快照路径
        for snap in db.execute(select(SourceSnapshot)).scalars().all():
            p = db.get(Product, snap.product_id)
            if not p:
                continue
            lib = lib_of(p.source_platform)
            fname = (snap.file_path or "").replace("\\", "/").split("/")[-1]
            expected = f"raw/{lib}/{p.product_code}/{fname}"
            old_abs = DATA_DIR / (snap.file_path or "")
            new_abs = DATA_DIR / expected
            if snap.file_path != expected and old_abs.exists():
                new_abs.parent.mkdir(parents=True, exist_ok=True)
                if not new_abs.exists():
                    shutil.move(str(old_abs), str(new_abs))
            snap.file_path = expected
        db.commit()

        # 校验
        print("=== 收尾完成 ===")
        for p in db.execute(select(Product).order_by(Product.id)).scalars().all():
            sku0 = p.skus[0] if p.skus else None
            print(f"  {p.product_code} ({p.source_platform})",
                  "首SKU:", sku0.internal_sku_code if sku0 else "-",
                  "| 图:", (sku0.local_sku_image_path or "-") if sku0 else "-",
                  "| 视频:", p.local_video_path or "-")
        snaps = db.execute(select(SourceSnapshot)).scalars().all()
        print("快照:", [s.file_path for s in snaps])


if __name__ == "__main__":
    main()
