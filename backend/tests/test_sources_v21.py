"""V2.1 货源监看 / 变更留痕 / 重新采集 / 备选货源 / 供应商 / 体检合规 回归测试。"""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (PlatformDraft, Product, ProductImage, ProductSku,
                        SourceChangeLog, SourcePriceHistory, Supplier,
                        SupplierOffer)
from app.services import audit_service as audit
from app.services import draft_service as ds
from app.services import source_service as ss
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    from app.services import audit_service as _audit
    from app.services import image_asset_service as ias
    data_dir = tmp_path / "data"
    for p in (data_dir, data_dir / "products", data_dir / "trash"):
        p.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ias, "DATA_DIR", data_dir)
    monkeypatch.setattr(_audit, "DATA_DIR", data_dir)   # 各模块各自 import 了 DATA_DIR
    import app.config as config
    monkeypatch.setattr(config, "DATA_DIR", data_dir, raising=False)
    ensure_defaults(session)
    try:
        yield session
    finally:
        session.close()


def _fake_scraped(title="新标题", price=1500, stock=80, shipping=600,
                  status=None, specs=None, source_id="s1", sku_ids=("s1", "s2")):
    """构造一个与爬虫返回同形状的对象。

    默认覆盖商品夹具里的两个 SKU（s1 黑 / s2 白），这样「货源价」的
    最小价对比才是真实的（只回一条会让另一条的旧价压住最小值）。
    """
    class Shop:
        supplier_id = "sup1"
        shop_id = "shop1"
        shop_name = "某供应商"
        company_name = "某公司"
        shop_url = "https://shop"

    class Sku:
        def __init__(self, sid, spec, price_cents, stock):
            self.source_sku_id = sid
            self.spec = spec
            self.price_cents = price_cents
            self.price_certain = True
            self.stock = stock
            self.image_url = None
            self.tier_prices = None

    class Scraped:
        source_product_id = source_id
        title = None
        description = "描述"
        attributes = {"材质": "毛绒"}
        weight = "0.6kg"
        moq = 1
        product_status = None
        shipping_fee_cents = None
        video_url = None
        sales_text = "100+"
        sales_count = 100
        shop = Shop()

    s = Scraped()
    s.title = title
    s.shipping_fee_cents = shipping
    s.product_status = status
    values = specs or [{"name": "颜色", "value": "黑色"},
                       {"name": "颜色", "value": "白色"}]
    s.skus = [Sku(sku_ids[i] if i < len(sku_ids) else f"s{i + 1}", [spec],
                  price, stock)
              for i, spec in enumerate(values)]
    return s


@pytest.fixture
def product(db):
    p = Product(product_code="T200", source_platform="1688",
                source_product_id="200", source_title="宠物毛绒玩具",
                source_url="https://detail.1688.com/offer/200.html",
                source_shipping_fee_cents=500, source_weight="0.5kg",
                source_product_status="在售",
                work_title="我的工作标题", work_description="我的工作描述",
                notes="我的备注", manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    for i, value in enumerate(["黑色", "白色"], start=1):
        spec_json = json.dumps([{"name": "颜色", "value": value}],
                               ensure_ascii=False)
        db.add(ProductSku(product_id=p.id, internal_sku_code=f"T200-{i:03d}",
                          source_sku_id=f"s{i}", source_stock=100,
                          source_unit_price_cents=1000 + i, list_price_cents=3000,
                          source_specification_json=spec_json,
                          work_specification_json=spec_json))
    db.commit()
    db.refresh(p)
    return p


# ---------- 红线：重新采集绝不覆盖 work_* ----------

def test_refresh_never_touches_work_fields(db, product):
    before = (product.work_title, product.work_description, product.notes,
              [s.work_specification_json for s in product.skus],
              [s.list_price_cents for s in product.skus])
    ss.apply_scrape_to_product(db, product, _fake_scraped(title="源站新标题"))
    db.refresh(product)
    assert (product.work_title, product.work_description, product.notes,
            [s.work_specification_json for s in product.skus],
            [s.list_price_cents for s in product.skus]) == before
    # source 侧确实更新了
    assert product.source_title == "源站新标题"
    assert product.source_weight == "0.6kg"
    assert product.source_shipping_fee_cents == 600


def test_refresh_updates_sku_source_price_and_stock(db, product):
    scraped = _fake_scraped(price=1500, stock=25,
                            specs=[{"name": "颜色", "value": "黑色"}])
    scraped.skus[0].source_sku_id = "s1"
    ss.apply_scrape_to_product(db, product, scraped)
    db.refresh(product.skus[0])
    assert product.skus[0].source_unit_price_cents == 1500
    assert product.skus[0].source_stock == 25
    # 源站没返回的规格保留不删（本地可能已人工整理）
    assert len(product.skus) == 2


def test_refresh_adds_new_source_sku(db, product):
    scraped = _fake_scraped()
    scraped.skus = [{"source_sku_id": "s1", "spec": [{"name": "颜色", "value": "黑色"}],
                     "price_cents": 1200, "price_certain": True, "stock": 5,
                     "image_url": None, "tier_prices": None}]
    from types import SimpleNamespace
    scraped.skus = [SimpleNamespace(**s) for s in scraped.skus]
    scraped.skus.append(SimpleNamespace(
        source_sku_id="s9", spec=[{"name": "颜色", "value": "蓝色"}],
        price_cents=1300, price_certain=True, stock=9, image_url=None,
        tier_prices=None))
    result = ss.apply_scrape_to_product(db, product, scraped)
    assert result["added_skus"] == 1
    db.refresh(product)
    values = [i["value"] for s in product.skus
              for i in json.loads(s.source_specification_json)]
    assert "蓝色" in values


# ---------- 采集指定货源（换货源配套，2026-09-24 用户口径）----------

def test_scrape_offer_snapshot_only_for_backup(db, product, monkeypatch):
    """采集**备选**货源：只更新该货源自己的快照（规格价格清单/运费/库存/上次采集），
    商品的 source_* 与 SKU 列表**完全不动**——两家 listing 的规格混在一起
    会把最低价搅乱（2026-09-24 用户实测 ¥2 贴片款拉低口径）。"""
    import asyncio

    from app.services import import_service as imp

    async def _fake_scrape(url, **kwargs):
        return _fake_scraped(title="备选货源新标题", price=800, stock=10,
                             shipping=300), {}, []

    monkeypatch.setattr(imp, "scrape_by_url", _fake_scrape)
    monkeypatch.setattr(imp, "_allow_firecrawl_fallback", lambda db: False)

    # 备选采集不能污染商品：先记录基准
    before_title = product.source_title
    before_shipping = product.source_shipping_fee_cents
    before_skus = [(s.source_sku_id, s.source_unit_price_cents) for s in product.skus]

    ss.add_offer(db, product, {"source_url": "https://detail.1688.com/offer/999.html",
                               "source_price_cents": 999, "shipping_fee_cents": 999})
    offers = ss.offers_for_product(db, product)
    backup = next(o for o in offers if not o["is_primary"])

    result = asyncio.run(ss.scrape_offer_to_product(db, product, backup["id"]))

    assert result["mode"] == "snapshot"
    db.refresh(product)
    # 商品完全不动
    assert product.source_title == before_title != "备选货源新标题"
    assert product.source_shipping_fee_cents == before_shipping
    assert [(s.source_sku_id, s.source_unit_price_cents) for s in product.skus] == before_skus
    # 货源行快照更新（该 listing 自己的最低价 800，而非商品里混入的其他价）
    offer = db.get(SupplierOffer, backup["id"])
    assert offer.source_price_cents == 800
    assert offer.shipping_fee_cents == 300
    assert offer.stock == 20
    snap = json.loads(offer.skus_json)
    assert len(snap) == 2 and snap[0]["price_cents"] == 800
    assert offer.last_captured_at is not None
    assert offer.is_primary is False


def test_scrape_offer_primary_applies_to_product(db, product, monkeypatch):
    """采集**主**货源：数据应用到商品（红线 13 合并刷新），快照同步。"""
    import asyncio

    from app.services import import_service as imp

    async def _fake_scrape(url, **kwargs):
        return _fake_scraped(title="主货源新标题", price=1500, stock=25,
                             shipping=700), {}, []

    monkeypatch.setattr(imp, "scrape_by_url", _fake_scrape)
    monkeypatch.setattr(imp, "_allow_firecrawl_fallback", lambda db: False)

    offers = ss.offers_for_product(db, product)
    primary = next(o for o in offers if o["is_primary"])
    result = asyncio.run(ss.scrape_offer_to_product(db, product, primary["id"]))

    assert result["mode"] == "primary"
    db.refresh(product)
    assert product.source_title == "主货源新标题"
    assert product.source_shipping_fee_cents == 700
    offer = db.get(SupplierOffer, primary["id"])
    assert offer.source_price_cents == 1500
    assert json.loads(offer.skus_json)[0]["stock"] == 25


def test_new_primary_source_does_not_mix_old_sku_prices(db, product, monkeypatch):
    """换成另一 listing 后保留旧工作行，但旧报价不参与当前货源价。"""
    import asyncio
    from app.services import import_service as imp

    ss.add_offer(db, product, {
        "source_url": "https://detail.1688.com/offer/999.html",
        "source_price_cents": 800, "shipping_fee_cents": 300})
    backup = next(o for o in ss.offers_for_product(db, product)
                  if not o["is_primary"])
    ss.set_primary_offer(db, product, backup["id"])

    async def fake_scrape(url, **kwargs):
        return _fake_scraped(title="新货源", price=800, stock=10,
                             source_id="999", sku_ids=("new1", "new2")), {}, []

    monkeypatch.setattr(imp, "scrape_by_url", fake_scrape)
    result = asyncio.run(ss.scrape_offer_to_product(db, product, backup["id"]))
    db.refresh(product)
    assert result["new_price_cents"] == 800
    assert product.source_product_id == "999"
    assert product.work_title == "我的工作标题"
    assert len(product.skus) == 4
    assert all(s.source_unit_price_cents is None for s in product.skus
               if s.source_sku_id in ("s1", "s2"))
    assert all(s.source_unit_price_cents == 800 for s in product.skus
               if s.source_sku_id in ("new1", "new2"))


# ---------- F8 变更留痕 ----------

def test_price_increase_logged_with_severity(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1000))   # 基线
    result = ss.apply_scrape_to_product(db, product, _fake_scraped(price=1500))
    assert "price_up" in result["changes"]
    row = db.query(SourceChangeLog).filter(
        SourceChangeLog.change_type == "price_up").first()
    assert row.severity == "important"
    assert row.before_value == "¥10.00" and row.after_value == "¥15.00"


def test_price_drop_is_good_news(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1500))
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1200))
    row = db.query(SourceChangeLog).filter(
        SourceChangeLog.change_type == "price_down").first()
    assert row.severity == "good"


def test_shipping_change_logged(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(shipping=500))
    ss.apply_scrape_to_product(db, product, _fake_scraped(shipping=900))
    row = db.query(SourceChangeLog).filter(
        SourceChangeLog.change_type == "shipping_change").first()
    assert row.severity == "notice"
    assert row.before_value == "¥5.00" and row.after_value == "¥9.00"


def test_out_of_stock_logged(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(stock=50))
    ss.apply_scrape_to_product(db, product, _fake_scraped(stock=0))
    row = db.query(SourceChangeLog).filter(
        SourceChangeLog.change_type == "out_of_stock").first()
    assert row is not None and row.severity == "important"


def test_first_refresh_records_baseline(db, product):
    result = ss.apply_scrape_to_product(db, product, _fake_scraped())
    assert result["changes"] == ["first_seen"]
    assert db.query(SourceChangeLog).filter(
        SourceChangeLog.change_type == "first_seen").count() == 1


def test_spec_added_and_removed_logged(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(
        specs=[{"name": "颜色", "value": "黑色"}]))
    from types import SimpleNamespace
    scraped = _fake_scraped(specs=[{"name": "颜色", "value": "黑色"}])
    scraped.skus = [SimpleNamespace(
        source_sku_id="s9", spec=[{"name": "颜色", "value": "蓝色"}],
        price_cents=1000, price_certain=True, stock=5, image_url=None,
        tier_prices=None)]
    result = ss.apply_scrape_to_product(db, product, scraped)
    assert "spec_added" in result["changes"]
    assert "spec_removed" in result["changes"]
    # 源站已无白色 → 只记变更、不删除本地 SKU（可能已人工整理过）
    assert len(product.skus) == 3
    values = [i["value"] for s in product.skus
              for i in json.loads(s.source_specification_json or "[]")]
    assert "白色" in values


def test_history_snapshot_written(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1234))
    row = db.query(SourcePriceHistory).first()
    assert row.source_price_cents == 1234
    assert row.shipping_fee_cents == 600


# ---------- F7 货源监看 ----------

def test_monitor_rows_one_row_per_offer(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped())
    ss.add_offer(db, product, {"source_url": "https://other/1",
                               "source_price_cents": 900})
    data = ss.monitor_rows(db)
    assert data["total"] == 2
    codes = {r["product_code"] for r in data["items"]}
    assert codes == {"T200"}
    # 主货源排在最前
    assert data["items"][0]["is_primary"] is True


def test_monitor_flags_stale(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped())
    assert ss.monitor_rows(db)["items"][0]["stale"] is False
    # 把最后一次刷新时间改到 30 天前
    old = datetime.now() - timedelta(days=30)
    for row in db.query(SourcePriceHistory).all():
        row.captured_at = old
    db.commit()
    assert ss.monitor_rows(db)["items"][0]["stale"] is True


def test_monitor_price_delta_direction(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1000))
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1500))
    row = next(r for r in ss.monitor_rows(db)["items"] if r["is_primary"])
    assert row["price_delta_cents"] == 500


def test_monitor_filter_by_library_and_search(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped())
    assert ss.monitor_rows(db, library="overseas")["total"] == 0
    assert ss.monitor_rows(db, library="domestic")["total"] == 1
    assert ss.monitor_rows(db, q="T200")["total"] == 1
    assert ss.monitor_rows(db, q="不存在")["total"] == 0


def test_change_log_rows_desc_with_labels(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1000))
    ss.apply_scrape_to_product(db, product, _fake_scraped(price=1500))
    rows = ss.change_log_rows(db)
    assert rows[0]["change_label"] == "货源涨价"
    assert rows[0]["severity_label"] == "重要"
    assert rows[0]["library"] == "domestic"


# ---------- F12 备选货源 ----------

def test_primary_offer_autocreated(db, product):
    rows = ss.offers_for_product(db, product)
    assert len(rows) == 1 and rows[0]["is_primary"] is True
    assert rows[0]["source_price_cents"] == 1001


def test_switch_primary_offer_warns_reprice(db, product):
    ss.ensure_primary_offer(db, product)
    other = ss.add_offer(db, product, {"source_url": "https://cheap/1",
                                       "source_price_cents": 800,
                                       "shipping_fee_cents": 300})
    result = ss.set_primary_offer(db, product, other.id)
    assert result["price_changed"] is True
    assert "重算定价" in result["message"]
    db.refresh(product)
    assert product.source_shipping_fee_cents == 300
    rows = ss.offers_for_product(db, product)
    assert rows[0]["id"] == other.id and rows[0]["is_primary"] is True


def test_cannot_delete_primary_offer(db, product):
    rows = ss.offers_for_product(db, product)
    with pytest.raises(ValueError, match="主货源不能删除"):
        ss.delete_offer(db, product, rows[0]["id"])


def test_duplicate_offer_url_rejected(db, product):
    ss.add_offer(db, product, {"source_url": "https://a/1"})
    with pytest.raises(ValueError, match="已经加过"):
        ss.add_offer(db, product, {"source_url": "https://a/1"})


def test_cheapest_offer_flagged(db, product):
    ss.ensure_primary_offer(db, product)
    ss.add_offer(db, product, {"source_url": "https://cheap/1",
                               "source_price_cents": 500})
    rows = ss.offers_for_product(db, product)
    cheap = [r for r in rows if r["is_cheapest"]]
    assert len(cheap) == 1 and cheap[0]["source_price_cents"] == 500


# ---------- F13 供应商管理 ----------

def test_supplier_rows_stats(db, product):
    sup = Supplier(shop_name="某供应商")
    db.add(sup)
    db.flush()
    product.supplier_id = sup.id
    db.add(SourceChangeLog(product_id=product.id, change_type="price_up",
                           severity="important", changed_at=datetime.now()))
    db.add(SourceChangeLog(product_id=product.id, change_type="out_of_stock",
                           severity="important", changed_at=datetime.now()))
    db.add(SourceChangeLog(product_id=product.id, change_type="price_up",
                           severity="important",
                           changed_at=datetime.now() - timedelta(days=60)))
    db.add(SourcePriceHistory(product_id=product.id, captured_at=datetime.now()))
    db.commit()
    rows = ss.supplier_rows(db)
    row = next(r for r in rows if r["id"] == sup.id)
    assert row["product_count"] == 1
    assert row["capture_count"] == 1
    assert row["price_up_30d"] == 1          # 60 天前那次不算
    assert row["out_of_stock_30d"] == 1


def test_supplier_notes_editable(db, product):
    sup = Supplier(shop_name="某供应商")
    db.add(sup)
    db.commit()
    ss.update_supplier_notes(db, sup.id, "这家发货快")
    rows = ss.supplier_rows(db)
    assert next(r for r in rows if r["id"] == sup.id)["notes"] == "这家发货快"


# ---------- F17 文案合规 ----------

def test_extreme_words_detected(db, product):
    product.work_title = "全网最低价 国家级品质 100%纯棉"
    db.commit()
    result = audit.text_audit(db, product, None)
    words = {i["word"] for i in result["issues"] if i["kind"] == "extreme"}
    assert {"全网最低", "国家级", "100%"} <= words
    assert result["ok"] is False


def test_overseas_draft_flags_leftover_chinese(db, product):
    draft = ds.create_draft(db, product, "ebay")
    ds.update_draft(db, draft, {"title": "宠物毛绒玩具 Pet Toy",
                                "description": "cute"})
    db.refresh(draft)
    result = audit.text_audit(db, product, draft)
    assert result["cjk_count"] >= 1
    assert any(i["kind"] == "cjk_left" for i in result["issues"])


def test_title_length_over_platform_limit(db, product):
    draft = ds.create_draft(db, product, "xiaohongshu")   # 小红书标题上限 20
    ds.update_draft(db, draft, {"title": "很长的标题" * 6})
    db.refresh(draft)
    result = audit.text_audit(db, product, draft)
    assert result["title_max"] == 20
    assert any(i["kind"] == "title_too_long" for i in result["issues"])


def test_clean_text_passes(db, product):
    product.work_title = "宠物毛绒玩具"
    db.commit()
    assert audit.text_audit(db, product, None)["ok"] is True


# ---------- F16 图片体检 ----------

def test_image_audit_detects_missing_and_duplicate(db, product, tmp_path):
    from app.services import image_asset_service as ias
    # 两张内容相同的主图 + 一张不存在的规格图
    for i in (1, 2):
        rel = f"products/domestic/T200/main/{i:03d}.jpg"
        path = ias.DATA_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"same-bytes")
        db.add(ProductImage(product_id=product.id, image_type="main",
                            local_path=rel, sort_order=i))
    product.skus[0].local_sku_image_path = "products/domestic/T200/sku/missing.jpg"
    db.commit()
    db.refresh(product)
    result = audit.image_audit(db, product, None)
    assert result["counts"]["duplicate"] == 1
    assert result["counts"]["missing"] >= 1
    assert any(i["kind"] == "duplicate" for i in result["issues"])
    assert any(i["kind"] == "missing" for i in result["issues"])


def _make_spec_image_file(db, product, rel: str):
    from app.services import image_asset_service as ias
    path = ias.DATA_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"y")


def test_image_audit_chinese_only_for_overseas(db, product):
    """「疑似含中文」只在海外方案下提示：国内规格值本来就是中文，查了只是噪音。"""
    _make_spec_image_file(db, product, "products/domestic/T200/sku/T200-001.jpg")
    product.skus[0].local_sku_image_path = "products/domestic/T200/sku/T200-001.jpg"
    db.commit()
    db.refresh(product)

    domestic = audit.image_audit(db, product, None)
    assert domestic["overseas"] is False
    assert domestic["counts"]["chinese_suspect"] == 0
    assert not any(i["kind"] == "chinese_suspect" for i in domestic["issues"])

    ebay = ds.create_draft(db, product, "ebay")
    db.refresh(ebay)
    overseas = audit.image_audit(db, product, ebay)
    assert overseas["overseas"] is True
    assert overseas["counts"]["chinese_suspect"] >= 1
    assert any(i["kind"] == "chinese_suspect" for i in overseas["issues"])
    # 明确标注为疑似（不是图像内容识别），不谎报
    assert "疑似" in overseas["note"]


def test_image_audit_small_threshold(tmp_path):
    """799×799 的 1688 详情图属正常，不该被判「尺寸不足」。"""
    import struct as _struct
    from app.services import image_asset_service as ias  # noqa: F401

    def png(w: int, h: int) -> bytes:
        return (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
                + w.to_bytes(4, "big") + h.to_bytes(4, "big"))

    p1 = tmp_path / "799.png"
    p1.write_bytes(png(799, 799))
    assert audit.image_size(p1) == (799, 799)
    assert min(audit.image_size(p1)) >= audit.MIN_SIDE      # 799 不再算尺寸不足

    p2 = tmp_path / "400.png"
    p2.write_bytes(png(400, 400))
    assert min(audit.image_size(p2)) < audit.MIN_SIDE        # 400 才算
    assert audit.MIN_SIDE == 750


def test_image_size_reader(tmp_path):
    # PNG 头（宽 100 高 50）
    png = tmp_path / "a.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + (100).to_bytes(4, "big")
                    + (50).to_bytes(4, "big"))
    assert audit.image_size(png) == (100, 50)
    # GIF
    gif = tmp_path / "b.gif"
    gif.write_bytes(b"GIF89a" + (20).to_bytes(2, "little") + (10).to_bytes(2, "little"))
    assert audit.image_size(gif) == (20, 10)
    # 无法识别
    other = tmp_path / "c.bin"
    other.write_bytes(b"not-an-image")
    assert audit.image_size(other) is None


# ---------- F18 同款重复 ----------

def test_similar_titles_detection(db):
    assert audit.similar_titles("宠物毛绒玩具 可爱小狗", "宠物毛绒玩具 可爱小猫")
    assert not audit.similar_titles("宠物毛绒玩具", "不锈钢保温杯")


def test_duplicate_groups_by_main_image(db, product):
    other = Product(product_code="T201", source_platform="1688",
                    source_product_id="201", source_title="另一个商品",
                    work_title="另一个商品", manual_sale_status="unlisted")
    db.add(other)
    db.flush()
    from app.services import image_asset_service as ias
    for p, name in ((product, "a"), (other, "b")):
        rel = f"products/domestic/{p.product_code}/main/001.jpg"
        path = ias.DATA_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"identical-main-image")
        db.add(ProductImage(product_id=p.id, image_type="main",
                            local_path=rel, sort_order=1))
    db.commit()
    db.refresh(product)
    db.refresh(other)
    groups = audit.find_duplicate_groups(db, "domestic")
    assert any(g["reason"] == "main_image" for g in groups)
    ids = audit.duplicate_product_ids(db, "domestic")
    assert {product.id, other.id} <= ids


# ---------- F19 概览条 ----------

def test_overview_counts_shape_and_filters(db, product):
    ss.apply_scrape_to_product(db, product, _fake_scraped())
    data = audit.overview_counts(db, library="domestic")
    assert data["total"] == 1
    assert set(data) >= {"not_ready", "stale", "loss", "missing_images",
                         "platform"}
    # 还没建平台方案 → 未就绪
    assert data["not_ready"] == 1
    # 没有主图/规格图 → 缺图
    assert data["missing_images"] == 1


def test_overview_not_ready_matches_list_filter(db, product):
    """概览条的数字必须与「点进去筛选出的条数」一致（V2.1 F19）。"""
    from app.services import product_service as ps
    ss.apply_scrape_to_product(db, product, _fake_scraped())
    draft = ds.create_draft(db, product, "xiaohongshu")
    for r in draft.skus:               # v0.2.12 起没有默认价兜底，直接给行定价
        r.list_price_cents = 9900
    ds.update_draft(db, draft, {"title": "好标题", "description": "描述"})
    db.refresh(draft)
    count = audit.overview_counts(db, library="domestic")["not_ready"]
    listed = ps.list_products(db, library="domestic", not_ready=True,
                              page_size=100)
    assert listed["total"] == count
