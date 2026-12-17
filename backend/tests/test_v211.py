"""v0.2.11 一轮修复的回归测试：

1. 方案视图**只显示已建该方案的商品**（2026-09-21 用户口径）——
   以前没建方案的商品按底座数据兜底混进方案视图，看起来像「删了还在/删不掉」；
2. 概览条数字与方案视图同一口径（total 只算已建方案的商品）；
3. 一键翻译：只改方案（draft_*），基础素材一个字段不动；纯英文跳过。
"""

import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Product, ProductSku
from app.services import audit_service
from app.services import draft_service as ds
from app.services import product_service as ps
from app.services import translation_service as ts
from app.services.settings_service import ensure_defaults


@pytest.fixture
def db(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    ensure_defaults(session)
    try:
        yield session
    finally:
        session.close()


def _make_product(db, code: str, title: str) -> Product:
    p = Product(product_code=code, source_platform="1688",
                source_product_id=code, source_title=title,
                source_url=f"https://detail.1688.com/offer/{code}.html",
                source_shipping_fee_cents=500, manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    db.add(ProductSku(
        product_id=p.id, internal_sku_code=f"{code}-001", source_sku_id="s1",
        source_stock=100, source_unit_price_cents=1000, list_price_cents=2000,
        manual_sale_status="listed",
        source_specification_json=json.dumps([{"name": "颜色", "value": "黑色"}],
                                             ensure_ascii=False),
        work_specification_json=json.dumps([{"name": "颜色", "value": "黑色"}],
                                           ensure_ascii=False)))
    db.commit()
    db.refresh(p)
    return p


@pytest.fixture
def two_products(db):
    """两个商品：A 建了 eBay 方案，B 只在底座（没建方案）。"""
    a = _make_product(db, "T101", "宠物毛绒玩具")
    b = _make_product(db, "T102", "狗狗饮水器")
    ds.create_draft(db, a, "ebay")
    return a, b


def _first_draft(db) -> ds.PlatformDraft:
    return db.execute(select(ds.PlatformDraft)).scalars().first()


# ---------- 方案视图只显示已建方案的商品 ----------

def test_plan_view_lists_only_planned_products(db, two_products):
    a, b = two_products
    base_view = ps.list_products(db, library="domestic", platform=None)
    assert {it["product_code"] for it in base_view["items"]} == {"T101", "T102"}

    ebay_view = ps.list_products(db, library="domestic", platform="ebay")
    codes = {it["product_code"] for it in ebay_view["items"]}
    assert codes == {"T101"}, "没建方案的商品不应出现在方案视图里"
    assert ebay_view["total"] == 1
    for item in ebay_view["items"]:
        assert item["plan"]["exists"] is True


def test_plan_overview_counts_only_planned(db, two_products):
    a, b = two_products
    overview = audit_service.overview_counts(db, library="domestic", platform="ebay")
    assert overview["total"] == 1, "概览条 total 与方案视图列表必须同一口径"
    base_overview = audit_service.overview_counts(db, library="domestic")
    assert base_overview["total"] == 2


def test_delete_plan_removes_product_from_plan_view(db, two_products):
    a, b = two_products
    assert ds.delete_plans(db, [a.id], "ebay") == 1
    assert ps.list_products(db, library="domestic", platform="ebay")["items"] == []
    # 底座不受影响
    base_view = ps.list_products(db, library="domestic")
    assert {it["product_code"] for it in base_view["items"]} == {"T101", "T102"}


# ---------- 库存总成本（统计行） ----------

def test_stock_total_cost_sums_stock_times_unit_cost(db, two_products):
    """库存总成本 = 范围内全部 SKU 的 库存 × 单件总成本。

    方案视图只统计已建方案的商品；单件总成本与「总成本」列同一份序列化。
    """
    a, b = two_products
    ebay = ps.list_products(db, library="domestic", platform="ebay")
    assert len(ebay["items"]) == 1
    tc = ebay["items"][0]["skus"][0]["pricing"]["total_cost_cents"]
    assert tc is not None
    assert ebay["stock_total_cost_cents"] == 100 * tc      # 该 SKU 库存 100

    # 底座视图：两个商品都计入（B 没建方案也在这里）
    base = ps.list_products(db, library="domestic")
    expect = 0
    for it in base["items"]:
        for sk in it["skus"]:
            st, c = sk["source_stock"], sk["pricing"]["total_cost_cents"]
            if st and c:
                expect += st * c
    assert base["stock_total_cost_cents"] == expect > 0


def test_stock_total_cost_skips_unknown_stock_and_zero(db):
    p = _make_product(db, "T103", "宠物毛绒玩具")
    sku = p.skus[0]
    sku.source_stock = None            # 未知库存 → 不计入
    db.commit()
    view = ps.list_products(db, library="domestic")
    assert view["stock_total_cost_cents"] == 0

    sku.source_stock = 0               # 库存 0 → 自然为 0
    db.commit()
    assert ps.list_products(db, library="domestic")["stock_total_cost_cents"] == 0


# ---------- 一键翻译 ----------

def _fake_translate(text: str) -> str:
    mapping = {
        "宠物毛绒玩具": "Pet Plush Toy",
        "颜色": "Color",
        "黑色": "Black",
        "黑色/带帽": "Black/With Hat",
        "白色": "White",
    }
    return mapping.get(text, text)


@pytest.fixture
def fake_translate(monkeypatch):
    monkeypatch.setattr(ts, "translate_to_english", _fake_translate)


def test_translate_plan_only_touches_draft(db, two_products, fake_translate):
    a, b = two_products
    result = ts.translate_plan_texts(db, "ebay")

    draft = _first_draft(db)
    assert draft.title == "Pet Plush Toy"
    rows = sorted(draft.skus, key=lambda r: r.id)
    spec = json.loads(rows[0].work_specification_json)
    assert spec == [{"name": "Color", "value": "Black"}]
    assert result["texts"] == 3 and result["products"] == 1
    assert result["failed"] == []

    # 红线：基础素材一个字段都不动
    db.refresh(a)
    assert a.source_title == "宠物毛绒玩具"
    base_sku = sorted(a.skus, key=lambda s: s.id)[0]
    assert json.loads(base_sku.work_specification_json) == [
        {"name": "颜色", "value": "黑色"}]


def test_translate_skips_english_title(db, two_products, fake_translate):
    a, b = two_products
    draft = _first_draft(db)
    draft.title = "Already English"
    db.commit()

    result = ts.translate_plan_texts(db, "ebay")
    assert draft.title == "Already English", "纯英文标题不应被重写"
    assert result["skipped"] >= 1


def test_translate_uses_base_title_when_plan_title_empty(db, two_products,
                                                         fake_translate):
    a, b = two_products
    draft = _first_draft(db)
    draft.title = None          # 方案没写标题 → 取底座标题去翻，写回方案
    db.commit()
    ts.translate_plan_texts(db, "ebay")
    assert draft.title == "Pet Plush Toy"
    # 底座标题保持中文
    db.refresh(a)
    assert a.source_title == "宠物毛绒玩具"


def test_translate_cjk_detection():
    assert ts.contains_cjk("宠物玩具") is True
    assert ts.contains_cjk("Pet Toy 123") is False
    assert ts.contains_cjk("") is False
    assert ts.contains_cjk(None) is False
    assert ts.contains_cjk("混合Pet玩具") is True
