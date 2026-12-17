"""服务层测试：重复商品 / 参数继承覆盖 / 库存状态 / 有效状态（PRD #137）。"""
import json
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import AppSettings, PricingRuleDefinition, Product
from app.models.pricing import BASE_PLATFORM
from app.scrapers.alibaba1688.models import (ScrapedProduct, ScrapedShop,
                                             ScrapedSku)
from app.services import draft_service as ds
from app.services import product_service as ps
from app.services.import_service import save_product_from_scrape
from app.services.pricing_service import rules_for_platform
from app.services.product_service import DuplicateProductError
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    ensure_defaults(session)
    yield session
    session.close()


def _scraped(offer_id="111111"):
    return ScrapedProduct(
        source_product_id=offer_id,
        url=f"https://detail.1688.com/offer/{offer_id}.html",
        title="测试商品标题",
        skus=[
            ScrapedSku(source_sku_id="s1", spec=[{"name": "颜色", "value": "黑"}],
                       price_cents=240, stock=126),
            ScrapedSku(source_sku_id="s2", spec=[{"name": "颜色", "value": "白"}],
                       price_cents=280, stock=0),
        ],
        shop=ScrapedShop(supplier_id="sup1", shop_name="测试店铺",
                         company_name="测试公司"),
    )


def test_duplicate_product_detection(db):
    """验收用例 I：重复导入不能创建新记录（PRD #147）。"""
    save_product_from_scrape(db, _scraped("123456"), "https://detail.1688.com/offer/123456.html")
    count = db.execute(select(Product)).scalars().all()
    assert len(count) == 1
    assert count[0].product_code == "A0001"
    with pytest.raises(DuplicateProductError):
        save_product_from_scrape(db, _scraped("123456"),
                                 "https://detail.1688.com/offer/123456.html")
    assert len(db.execute(select(Product)).scalars().all()) == 1


def test_source_work_separation(db):
    """验收用例 D：work 可改，source 不变（PRD #142）。"""
    product = save_product_from_scrape(db, _scraped(), "url")
    sku = product.skus[0]
    assert sku.work_specification_json == sku.source_specification_json
    ps.update_sku(db, sku, {"work_specification": "款式：基础款"})
    assert sku.source_specification_json == '[{"name": "颜色", "value": "黑"}]'
    assert sku.work_specification_json == '[{"name": "款式", "value": "基础款"}]'
    assert sku.source_sku_id == "s1"   # 原始 SKU ID 不变


def test_sku_codes(db):
    product = save_product_from_scrape(db, _scraped(), "url")
    assert [s.internal_sku_code for s in product.skus] == ["A0001-001", "A0001-002"]


def test_plan_rule_sets_are_independent(db):
    """验收用例 F（v0.2.9 口径）：规则按方案各存一套，base 与方案改值互不影响。"""
    p1 = save_product_from_scrape(db, _scraped("111"), "u1")
    p2 = save_product_from_scrape(db, _scraped("222"), "u2")
    base_shipping = db.execute(select(PricingRuleDefinition).where(
        PricingRuleDefinition.platform == BASE_PLATFORM,
        PricingRuleDefinition.system_key == "shipping")).scalars().one()

    def shipping_value(platform):
        rules, _ = rules_for_platform(db, platform)
        return next(r.value for r in rules if r.system_key == "shipping")

    assert shipping_value(BASE_PLATFORM) == 500

    # eBay 方案首次使用：从 base 深拷贝一整套
    ds.create_draft(db, p1, "ebay")
    assert shipping_value("ebay") == 500

    ebay_shipping = db.execute(select(PricingRuleDefinition).where(
        PricingRuleDefinition.platform == "ebay",
        PricingRuleDefinition.system_key == "shipping")).scalars().one()
    ebay_shipping.default_value = 800
    db.commit()
    assert shipping_value("ebay") == 800
    assert shipping_value(BASE_PLATFORM) == 500        # 底座不受影响

    base_shipping.default_value = 600
    db.commit()
    assert shipping_value(BASE_PLATFORM) == 600
    assert shipping_value("ebay") == 800               # 方案不受影响


def test_effective_status_out_of_stock(db):
    """验收用例 H：全部 SKU 库存 0 → 缺货（PRD #146）。"""
    product = save_product_from_scrape(db, _scraped(), "url")
    detail = ps.get_product_detail(db, product.id)
    assert detail["effective_status"] == "unlisted"  # 未全部缺货
    for s in product.skus:
        s.source_stock = 0
    db.commit()
    detail = ps.get_product_detail(db, product.id)
    assert detail["effective_status"] == "out_of_stock"
    assert all(s["stock_status"] == "out_of_stock" for s in detail["skus"])


def test_stock_status_thresholds(db):
    assert ps.stock_status(None, 50) == "unknown"
    assert ps.stock_status(126, 50) == "in_stock"
    assert ps.stock_status(23, 50) == "low_stock"
    assert ps.stock_status(0, 50) == "out_of_stock"


def test_list_products_search(db):
    p = save_product_from_scrape(db, _scraped(), "url")
    result = ps.list_products(db, q="测试商品")
    assert result["total"] == 1
    result = ps.list_products(db, q="A0001")
    assert result["total"] == 1
    result = ps.list_products(db, q="不存在的关键词")
    assert result["total"] == 0


def test_manual_product_crud(db):
    product = ps.create_product_manual(db, {
        "work_title": "手工商品",
        "skus": [{"spec": "颜色：红", "source_price": 3.5, "stock": 10}],
    })
    assert product.product_code == "A0001"
    assert product.skus[0].source_unit_price_cents == 350
    detail = ps.get_product_detail(db, product.id)
    assert detail["skus"][0]["pricing"]["recommended_min_list_price_cents"] is not None


# ---------- SKU 页面顺序（快照 skuProps 排序） ----------

def _mk_matrix_product(db, code, spec_rows):
    """按给定（颜色, 尺寸）列表建商品+SKU，入库顺序即列表顺序。"""
    from app.models import Product, ProductSku
    product = Product(product_code=code, source_platform="1688",
                      source_product_id=f"offer-{code}", source_title="t")
    db.add(product)
    db.flush()
    for i, (color, size) in enumerate(spec_rows, start=1):
        spec = [{"name": "颜色", "value": color}, {"name": "尺寸", "value": size}]
        db.add(ProductSku(
            product_id=product.id, internal_sku_code=f"{code}-{i:03d}",
            source_sku_id=f"s-{code}-{i}",
            source_specification_json=json.dumps(spec, ensure_ascii=False),
            work_specification_json=json.dumps(spec, ensure_ascii=False)))
    db.commit()
    db.refresh(product)
    return product


_SNAP_HTML = (
    '<script>window.x={"skuModel":{"skuProps":['
    '{"fid":1,"prop":"颜色","value":[{"name":"红"},{"name":"蓝"},{"name":"绿"}]},'
    '{"fid":2,"prop":"尺寸","value":[{"name":"S"},{"name":"M"}]}],'
    '"skuInfoMap":{"蓝>M":{"skuId":2},"红>M":{"skuId":3},"红>S":{"skuId":1},'
    '"绿>S":{"skuId":4}}}};</script>'
)


def _write_snapshot(tmp_path, rel_path, html):
    import json as _json
    f = tmp_path / rel_path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_json.dumps({"html": html}, ensure_ascii=False), encoding="utf-8")
    return rel_path


def test_sku_page_order_follows_snapshot(db, tmp_path, monkeypatch):
    """SKU 排序对齐采集快照里的页面规格顺序（颜色→尺寸，与网页一致）。"""
    from app.models import SourceSnapshot
    rel = _write_snapshot(tmp_path, "raw/domestic/C0001/initial-1.json", _SNAP_HTML)
    monkeypatch.setattr(ps, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ps, "RAW_DIR", tmp_path / "raw")
    # 入库顺序故意打乱（蓝M, 红M, 红S, 绿S）
    product = _mk_matrix_product(
        db, "C0001", [("蓝", "M"), ("红", "M"), ("红", "S"), ("绿", "S")])
    db.add(SourceSnapshot(product_id=product.id, snapshot_type="initial_import",
                          file_path=rel))
    db.commit()
    db.refresh(product)
    rules, esettings = rules_for_platform(db)
    out = ps.serialize_product(db, product, rules, esettings, 50)
    # 页面顺序：红S, 红M, 蓝M；页面上没有的「绿」排最后（保持组内稳定）
    codes = [s["internal_sku_code"] for s in out["skus"]]
    assert codes == ["C0001-003", "C0001-002", "C0001-001", "C0001-004"]


def test_sku_page_order_bad_snapshot_path_fallback(db, tmp_path, monkeypatch):
    """数据库快照路径坏了（历史多写层级）时，按 raw/<库>/<货号>/ 同目录兜底。"""
    from app.models import SourceSnapshot
    _write_snapshot(tmp_path, "raw/domestic/C0002/initial-2.json", _SNAP_HTML)
    monkeypatch.setattr(ps, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ps, "RAW_DIR", tmp_path / "raw")
    product = _mk_matrix_product(
        db, "C0002", [("蓝", "M"), ("红", "M"), ("红", "S")])
    db.add(SourceSnapshot(
        product_id=product.id, snapshot_type="initial_import",
        file_path="raw/domestic/domestic/domestic/C0002/initial-2.json"))
    db.commit()
    db.refresh(product)
    assert ps.page_prop_order(db, product) is not None
    rules, esettings = rules_for_platform(db)
    out = ps.serialize_product(db, product, rules, esettings, 50)
    assert [s["internal_sku_code"] for s in out["skus"]] == \
        ["C0002-003", "C0002-002", "C0002-001"]


def test_sku_order_without_snapshot_unchanged(db, tmp_path, monkeypatch):
    """无快照/非 1688 结构时保持数据库原顺序，不猜排序。"""
    monkeypatch.setattr(ps, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ps, "RAW_DIR", tmp_path / "raw")
    product = _mk_matrix_product(
        db, "C0003", [("蓝", "M"), ("红", "M"), ("红", "S")])
    rules, esettings = rules_for_platform(db)
    out = ps.serialize_product(db, product, rules, esettings, 50)
    assert [s["internal_sku_code"] for s in out["skus"]] == \
        ["C0003-001", "C0003-002", "C0003-003"]


def test_sku_listing_status(db):
    """SKU 级上架状态：默认未上架；可改；商品序列化带已上架汇总。"""
    product = save_product_from_scrape(db, _scraped(), "url")
    s1, s2 = product.skus
    assert s1.manual_sale_status == "unlisted"
    ps.update_sku(db, s1, {"manual_sale_status": "listed"})
    detail = ps.get_product_detail(db, product.id)
    assert detail["sku_status_summary"] == {"listed": 1, "total": 2}
    assert [s["manual_sale_status"] for s in detail["skus"]] == ["listed", "unlisted"]
    with pytest.raises(ValueError):
        ps.update_sku(db, s1, {"manual_sale_status": "bogus"})


def test_bulk_update_status(db):
    """批量上架：全部 / 指定 ids / 非法状态拒绝。"""
    product = save_product_from_scrape(db, _scraped(), "url")
    s1, s2 = product.skus
    assert ps.bulk_update_status(db, product, "listed") == 2
    assert s1.manual_sale_status == "listed" and s2.manual_sale_status == "listed"
    # 只下架其中一款
    assert ps.bulk_update_status(db, product, "unlisted", [s1.id]) == 1
    assert s1.manual_sale_status == "unlisted" and s2.manual_sale_status == "listed"
    # 别的商品的 SKU id 传进来也不会误伤（先按本商品过滤）
    assert ps.bulk_update_status(db, product, "unlisted", [s1.id, 99999]) == 1
    with pytest.raises(ValueError):
        ps.bulk_update_status(db, product, "bogus")


def test_renumber_renames_sku_image_files_and_paths(db, tmp_path, monkeypatch):
    """改货号：规格图文件名与主图/规格图路径同步更新（海外图 404 的根因回归）。"""
    import os
    from app.models import ProductImage, ProductSku
    products_dir = tmp_path / "products"
    monkeypatch.setattr(ps, "PRODUCTS_DIR", products_dir)
    monkeypatch.setattr(ps, "RAW_DIR", tmp_path / "raw")

    product = Product(product_code="Z0009", source_platform="1688",
                      source_product_id="z1", source_title="t")
    db.add(product)
    db.flush()
    db.add_all([
        ProductSku(product_id=product.id, internal_sku_code="Z0009-001",
                   source_sku_id="s1",
                   local_sku_image_path="products/domestic/Z0009/sku/Z0009-001.jpg"),
        ProductImage(product_id=product.id, image_type="main",
                     local_path="products/domestic/Z0009/main/001.jpg"),
    ])
    db.commit()
    sku_dir = products_dir / "domestic" / "Z0009" / "sku"
    sku_dir.mkdir(parents=True)
    (sku_dir / "Z0009-001.jpg").write_bytes(b"x")
    main_dir = products_dir / "domestic" / "Z0009" / "main"
    main_dir.mkdir(parents=True)
    (main_dir / "001.jpg").write_bytes(b"y")

    ps.renumber_product(db, product, "Z0010")

    db.expire_all()
    sku = db.query(ProductSku).first()
    img = db.query(ProductImage).first()
    assert sku.internal_sku_code == "Z0010-001"
    assert sku.local_sku_image_path == "products/domestic/Z0010/sku/Z0010-001.jpg"
    assert img.local_path == "products/domestic/Z0010/main/001.jpg"
    assert (products_dir / "domestic" / "Z0010" / "sku" / "Z0010-001.jpg").is_file()
    assert not (sku_dir / "Z0009-001.jpg").exists()
    assert os.path.exists(str(products_dir / "domestic" / "Z0010" / "main" / "001.jpg"))
