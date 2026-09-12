"""服务层测试：重复商品 / 参数继承覆盖 / 库存状态 / 有效状态（PRD #137）。"""
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (AppSettings, Product, ProductRuleOverride,
                        PricingRuleDefinition)
from app.scrapers.alibaba1688.models import (ScrapedProduct, ScrapedShop,
                                             ScrapedSku)
from app.services import product_service as ps
from app.services.import_service import save_product_from_scrape
from app.services.pricing_service import resolve_rules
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


def test_global_inheritance_and_override(db):
    """验收用例 F：全局 ¥5，A002 覆盖 ¥8；全局改 ¥6 后 A001=6 A002=8（PRD #144）。"""
    p1 = save_product_from_scrape(db, _scraped("111"), "u1")
    p2 = save_product_from_scrape(db, _scraped("222"), "u2")
    shipping = db.execute(select(PricingRuleDefinition).where(
        PricingRuleDefinition.system_key == "shipping")).scalars().one()

    def shipping_value(product_id):
        rules, _ = resolve_rules(db, product_id)
        return next(r.value for r in rules if r.system_key == "shipping")

    assert shipping_value(p1.id) == 500
    assert shipping_value(p2.id) == 500

    db.add(ProductRuleOverride(product_id=p2.id,
                               rule_definition_id=shipping.id,
                               override_value=800))
    db.commit()
    assert shipping_value(p1.id) == 500
    assert shipping_value(p2.id) == 800

    shipping.default_value = 600
    db.commit()
    assert shipping_value(p1.id) == 600
    assert shipping_value(p2.id) == 800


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
