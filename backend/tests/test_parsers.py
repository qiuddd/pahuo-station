"""Parser fixture 测试（PRD #138：不依赖 live 1688 页面）。"""
import json
from pathlib import Path

import pytest

from app.scrapers.alibaba1688.parsers import (ScrapeError, clean_text,
                                              extract_offer_id,
                                              html_to_text,
                                              parse_price_to_cents,
                                              parse_product, parse_tier_prices)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "1688" /
                      "product_a.json").read_text(encoding="utf-8"))
URL = "https://detail.1688.com/offer/74234567891.html"


def test_extract_offer_id():
    assert extract_offer_id(URL) == "74234567891"
    assert extract_offer_id("https://m.1688.com/offer/123456789.html") == "123456789"
    assert extract_offer_id("https://detail.1688.com/page.html?offerId=998877665") == "998877665"
    assert extract_offer_id("https://detail.1688.com/page/other.html") is None


def test_clean_text():
    assert clean_text("  hello\u200b\xa0world  ") == "hello world"
    assert clean_text(None) is None
    assert clean_text("   ") is None


def test_html_to_text():
    assert "夜光" in html_to_text("<p>夜光<br/>号码牌</p>")
    assert html_to_text("") is None


def test_parse_price_to_cents():
    assert parse_price_to_cents("¥5.00") == 500
    assert parse_price_to_cents("5.00元") == 500
    assert parse_price_to_cents(5) == 500
    assert parse_price_to_cents("面议") is None


def test_parse_fixture_basic():
    product = parse_product(FIXTURE, URL)
    assert product.source_product_id == "74234567891"
    assert product.title == "奶酷夜光天牙仔汽车号码牌车载可爱公仔摆件创意挪车电话牌"
    assert product.attributes == {"材质": "ABS", "风格": "卡通", "适用位置": "车内"}
    # 主图按原始顺序（PRD #18）
    assert product.main_images == [
        "https://cbu01.alicdn.com/img/ibot/2026/1.jpg",
        "https://cbu01.alicdn.com/img/ibot/2026/2.jpg",
        "https://cbu01.alicdn.com/img/ibot/2026/3.jpg",
    ]
    assert product.detail_images == ["https://cbu01.alicdn.com/img/ibot/2026/d1.jpg"]


def test_parse_fixture_skus():
    """验收用例 C：多 SKU 解析（PRD #141）。"""
    product = parse_product(FIXTURE, URL)
    assert len(product.skus) == 3
    sku1 = product.skus[0]
    assert sku1.source_sku_id == "4288111"
    assert sku1.spec == [{"name": "颜色", "value": "黑色"}]
    assert sku1.price_cents is None      # fixture 没有规格行价，不能用接口价顶替
    assert sku1.price_certain is False
    assert sku1.stock == 126
    sku2 = product.skus[1]
    assert sku2.stock == 0
    sku3 = product.skus[2]
    assert sku3.spec == [{"name": "颜色", "value": "蓝色"},
                         {"name": "套餐", "value": "套餐一"}]
    # 商品级价格也不能回填采购价
    assert sku3.price_cents is None


def test_parse_fixture_tier_prices():
    product = parse_product(FIXTURE, URL)
    tiers = product.skus[0].tier_prices
    assert tiers == [
        {"min_qty": 1, "max_qty": None, "unit_price_cents": 500},
        {"min_qty": 10, "max_qty": None, "unit_price_cents": 420},
    ]


def test_parse_fixture_shop():
    shop = parse_product(FIXTURE, URL).shop
    assert shop.shop_id == "shop-123"
    assert shop.shop_name == "某某汽车用品工厂店"
    assert shop.company_name == "义乌市某某工艺品有限公司"
    assert shop.supplier_id == "b2b-1688-abc"


def test_price_uncertain_when_no_one_unit_tier():
    """无 1 件价且多阶梯 → 成本价格待确认，不默默用最低价（PRD #29）。"""
    data = {"priceRangeList": [
        {"beginAmount": 3, "price": "4.50"},
        {"beginAmount": 10, "price": "4.00"},
    ]}
    price, certain, tiers = parse_tier_prices(data)
    assert price is None
    assert certain is False
    assert len(tiers) == 2


def test_dom_title_fallback():
    fixture = dict(FIXTURE)
    fixture["globals"] = {}
    fixture["dom"] = dict(fixture["dom"], title="DOM 标题")
    product = parse_product(fixture, URL)
    assert product.title == "DOM 标题"


def test_invalid_url():
    fixture = dict(FIXTURE)
    fixture["globals"] = {}
    with pytest.raises(ScrapeError) as e:
        parse_product(fixture, "https://detail.1688.com/page/other.html")
    assert e.value.code == "invalid_url"


def test_offer_id_from_data_fallback():
    fixture = dict(FIXTURE)
    product = parse_product(fixture, "https://detail.1688.com/offer/0.html")
    assert product.source_product_id == "74234567891"
