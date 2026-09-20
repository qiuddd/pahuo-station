"""v0.2.6 一批功能性 bug 的回归测试（每条测试对应一个真实踩到的问题）。

覆盖：
- 基础素材的清空库存 / 清空定价（PATCH 传 null 必须生效）
- 货源变了没变都要记账正确：只跟商品级快照比，别拿规格级快照当上一次
- 删商品要把图片目录移进回收站（目录路径必须带库分桶）
- 改货号要同步平台方案里的图片路径与含货号的文件名（否则方案图全 404）
- 方案里给多条规格传图不能同名互相覆盖
"""
import io
import json
from pathlib import Path

import pytest
from fastapi import UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.config as config
from app.db import Base
from app.models import (DraftSku, PlatformDraft, Product, ProductImage,
                        ProductSku, SourcePriceHistory)
from app.services import draft_service as ds
from app.services import image_asset_service as ias
from app.services import product_service as ps
from app.services import source_service as ss
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    data_dir = tmp_path / "data"
    products = data_dir / "products"
    raw = data_dir / "raw"
    trash = data_dir / "trash"
    for p in (data_dir, products, raw, trash):
        p.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ps, "PRODUCTS_DIR", products)
    monkeypatch.setattr(ps, "RAW_DIR", raw)
    monkeypatch.setattr(ps, "TRASH_DIR", trash)
    monkeypatch.setattr(ias, "DATA_DIR", data_dir)
    monkeypatch.setattr(ias, "PRODUCTS_DIR", products)
    monkeypatch.setattr(ias, "TRASH_DIR", trash)
    monkeypatch.setattr(config, "DATA_DIR", data_dir, raising=False)
    ensure_defaults(session)
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def product(db, tmp_path):
    """一个两规格商品，图片按库分桶落盘（products/domestic/T100/…）。"""
    p = Product(product_code="T100", source_platform="1688",
                source_product_id="100", source_title="宠物毛绒玩具",
                source_url="https://detail.1688.com/offer/100.html",
                source_shipping_fee_cents=500, manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    for i, value in enumerate(["黑色", "白色"], start=1):
        sku = ProductSku(
            product_id=p.id, internal_sku_code=f"T100-{i:03d}",
            source_sku_id=f"s{i}", source_stock=10,
            source_unit_price_cents=1000 + i * 100,
            list_price_cents=3000,
            manual_sale_status="listed",
            source_specification_json=json.dumps([{"name": "颜色", "value": value}],
                                                 ensure_ascii=False))
        db.add(sku)
        db.flush()
        rel = f"products/domestic/T100/sku/{sku.internal_sku_code}.jpg"
        (ias.DATA_DIR / rel).parent.mkdir(parents=True, exist_ok=True)
        (ias.DATA_DIR / rel).write_bytes(b"img")
        sku.local_sku_image_path = rel
    db.commit()
    db.refresh(p)
    return p


# ---------- 清空库存 / 清空定价（原来静默无效） ----------

def test_patch_sku_can_clear_stock_and_price(db, product):
    from app.api.skus import SkuPatch, patch_sku

    sku_id = product.skus[0].id
    patch_sku(sku_id, SkuPatch(source_stock=None, list_price_cents=None), db)
    db.expire_all()
    sku = db.get(ProductSku, sku_id)
    assert sku.source_stock is None          # 清空生效（原来是旧值）
    assert sku.list_price_cents is None
    assert sku.stock_status != "in_stock"


def test_patch_sku_still_updates_normal_values(db, product):
    from app.api.skus import SkuPatch, patch_sku

    sku_id = product.skus[0].id
    patch_sku(sku_id, SkuPatch(source_stock=5, list_price_cents=8888), db)
    db.expire_all()
    sku = db.get(ProductSku, sku_id)
    assert sku.source_stock == 5 and sku.list_price_cents == 8888


# ---------- 变更记录不能拿规格级快照当「上一次」 ----------

def test_diff_and_log_compares_product_level_snapshot_only(db, product):
    """规格价不同 + 源站价没变时，绝不能报出涨价/降价。"""
    from app.models import SourceChangeLog

    ss.record_snapshot(db, product)          # 商品级 1 条 + 每条规格 1 条
    db.commit()
    # 上一次必须是商品级快照，价 = 底座最低价（fixture 里两条规格 1100 / 1200）
    last = db.query(SourcePriceHistory).filter(
        SourcePriceHistory.product_id == product.id,
        SourcePriceHistory.sku_id.is_(None)).order_by(
        SourcePriceHistory.id.desc()).first()
    assert last is not None and last.source_price_cents == 1100

    # 价没变 → 不产生任何变更记录（原来会拿某条规格的价当基准，凭空报涨跌）
    assert ss.diff_and_log(db, product, new_price=1100, new_shipping=500,
                           new_status=None, new_specs=[]) == []
    assert db.query(SourceChangeLog).count() == 0

    # 真的降价了 → 只报一条 price_down（基准是商品最低价 1100）
    changes = ss.diff_and_log(db, product, new_price=1000, new_shipping=500,
                              new_status=None, new_specs=[])
    assert changes == ["price_down"]
    row = db.query(SourceChangeLog).first()
    assert row.before_value == "¥11.00" and row.after_value == "¥10.00"


def test_monitor_price_delta_uses_product_level_snapshot(db, product):
    ss.record_snapshot(db, product)
    db.commit()
    result = ss.monitor_rows(db, library="domestic")
    rows = result["items"]
    assert rows, "监看表应有行"
    # 只有一次快照（同批次），没有上一次可比 → 涨跌必须是「无」而不是拿规格价算出的差额
    assert rows[0]["price_delta_cents"] in (None, 0)


# ---------- 删商品：图片目录要进回收站 ----------

def test_delete_product_moves_bucket_dir_to_trash(db, product):
    bucket = ps.PRODUCTS_DIR / "domestic" / "T100"
    assert bucket.is_dir()
    ps.delete_product(db, product)
    assert not bucket.exists(), "商品图片目录应已移走"
    moved = list(ps.TRASH_DIR.iterdir())
    assert any(d.name.startswith("T100-") for d in moved), moved


# ---------- 改货号：方案里的路径与文件名都要跟着换 ----------

def test_renumber_syncs_draft_paths_and_file_names(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")
    # 方案专属图（模拟方案里上传的规格图：文件名含货号）
    own_dir = ps.PRODUCTS_DIR / "domestic" / "T100" / "platform" / "xiaohongshu"
    own_dir.mkdir(parents=True, exist_ok=True)
    own_file = own_dir / "spec-黑色-T100-001.jpg"
    own_file.write_bytes(b"own")
    own_rel = "products/domestic/T100/platform/xiaohongshu/spec-黑色-T100-001.jpg"
    db.add(__import__("app.models", fromlist=["DraftImage"]).DraftImage(
        draft_id=draft.id, image_type="spec", local_path=own_rel,
        spec_value="黑色", sort_order=10))
    db.commit()

    ps.renumber_product(db, product, "B0007")     # 触发重编（分类字母变化时走这个）
    db.expire_all()

    # 目录已改名
    assert (ps.PRODUCTS_DIR / "domestic" / "B0007").is_dir()
    # 方案专属图：文件跟着改名 + 数据库路径同步
    assert (ps.PRODUCTS_DIR / "domestic" / "B0007" / "platform"
            / "xiaohongshu" / "spec-黑色-B0007-001.jpg").is_file()
    row = db.query(DraftSku).filter(DraftSku.draft_id == draft.id).first()
    assert "B0007" in row.local_sku_image_path
    assert (ias.DATA_DIR / row.local_sku_image_path).is_file()   # 路径真的能取到图
    img = db.query(__import__("app.models", fromlist=["DraftImage"]).DraftImage).filter(
        __import__("app.models", fromlist=["DraftImage"]).DraftImage.draft_id == draft.id).first()
    assert "B0007" in img.local_path
    assert (ias.DATA_DIR / img.local_path).is_file()


# ---------- 方案里多条规格传图不能同名覆盖 ----------

@pytest.mark.asyncio
async def test_upload_spec_image_names_are_unique_per_row(db, product):
    from app.api.drafts import upload_draft_sku_image

    # 两条「第一个规格值相同」的行（黑色/M 与 黑色/L）
    draft = PlatformDraft(product_id=product.id, platform="xiaohongshu")
    db.add(draft)
    db.flush()
    rows = []
    for i, spec in enumerate([[{"name": "颜色", "value": "黑色"},
                               {"name": "尺码", "value": "M"}],
                              [{"name": "颜色", "value": "黑色"},
                               {"name": "尺码", "value": "L"}]], start=1):
        row = DraftSku(draft_id=draft.id, internal_sku_code=f"T100-00{i}",
                       work_specification_json=json.dumps(spec, ensure_ascii=False),
                       source_specification_json=json.dumps(spec, ensure_ascii=False))
        db.add(row)
        rows.append(row)
    db.commit()

    paths = []
    for i, row in enumerate(rows, start=1):
        file = UploadFile(filename=f"up{i}.jpg", file=io.BytesIO(b"x" * (10 * i)))
        res = await upload_draft_sku_image(draft.id, row.id, file, db)
        paths.append(res["local_sku_image_path"])
    assert paths[0] != paths[1], "两条规格的图必须落到不同文件（否则后传的覆盖先传的）"
    for p in paths:
        assert (ias.DATA_DIR / p).is_file()


# ---------- 重采时「工作标题」的更新口径 ----------

def _fake_scraped(product, title, description=None):
    """造一个最小可用的采集结果（只用到 apply_scrape_to_product 读的字段）。"""
    from app.scrapers.alibaba1688.models import ScrapedProduct, ScrapedShop
    return ScrapedProduct(source_product_id=product.source_product_id,
                          url=product.source_url, title=title,
                          description=description, attributes={},
                          main_images=[], detail_images=[], skus=[],
                          shop=ScrapedShop())


def test_rescrape_refreshes_untouched_work_title_only(db, product):
    """工作标题没人工改过（与旧原始标题一致）→ 跟着新采集刷新；
    人工改过的 → 一个字都不动。"""
    from app.services.source_service import apply_scrape_to_product

    # ① 未编辑：work_title 与旧 source_title 相同 → 应跟着刷新
    product.work_title = "宠物毛绒玩具"
    product.source_title = "宠物毛绒玩具"
    db.commit()
    apply_scrape_to_product(db, product, _fake_scraped(product, "宠物毛绒玩具 新款"))
    db.refresh(product)
    assert product.source_title == "宠物毛绒玩具 新款"
    assert product.work_title == "宠物毛绒玩具 新款", "未编辑过的工作标题应跟着刷新"

    # ② 用户改过：work_title 与旧 source_title 不同 → 保持不动
    product.work_title = "我自己的标题"
    product.source_title = "宠物毛绒玩具 新款"
    db.commit()
    apply_scrape_to_product(db, product, _fake_scraped(product, "宠物毛绒玩具 又改了一版"))
    db.refresh(product)
    assert product.source_title == "宠物毛绒玩具 又改了一版"
    assert product.work_title == "我自己的标题", "人工改过的工作标题不能被覆盖"
