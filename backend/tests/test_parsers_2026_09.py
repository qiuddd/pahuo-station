"""2026-09 新版 1688 页面解析测试（基于真实采样 fixture）。

覆盖历史问题回归：标题误取店铺模块（"普通TP"）、规格图全丢
（specAttrs HTML 实体导致匹配失败）、阶梯价矛盾（两档 min_qty=1）、
销量字段缺失。
"""
import json
from pathlib import Path

from app.scrapers.alibaba1688 import parsers
from app.scrapers.alibaba1688.reliable import check_completeness
from app.scrapers.alibaba1688.parsers import extract_offer_id, parse_product

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "1688" /
                      "product_2026_09.json").read_text(encoding="utf-8"))
URL = "https://detail.1688.com/offer/931025898905.html"
TITLE = "猫抓板不掉屑立式墙贴防猫抓沙发保护粘贴式猫抓垫玩具一件代发"


def _parse():
    return parse_product(FIXTURE, URL)


def test_title_not_shop_module():
    """标题应取 document.title / offerTitle，绝不能取到店铺模块的"普通TP"。"""
    product = _parse()
    assert product.title == TITLE


def test_spec_image_match_with_html_entities():
    """specAttrs 含 &gt; 实体 + 多维拆分后仍要匹配到规格图（历史：0/34）。"""
    product = _parse()
    skus = product.skus
    assert len(skus) >= 3
    with_img = [s for s in skus if s.image_url]
    assert with_img, "规格图不应全部丢失"
    # 多维规格逐字段拆分（颜色 + 规格），禁止拼接一行
    first = next(s for s in skus if s.image_url)
    names = [x["name"] for x in first.spec]
    assert "颜色" in names and "规格" in names
    for x in first.spec:
        assert "&gt;" not in x["value"], "规格值不应残留 HTML 实体"


def test_tier_price_dedupe_same_min_qty():
    """同一 min_qty 出现多个价（一件代发/批发价）只保留最高价。"""
    product = _parse()
    tiers = product.skus[0].tier_prices
    qtys = [t["min_qty"] for t in tiers]
    assert len(qtys) == len(set(qtys)), f"阶梯价 min_qty 不应重复：{tiers}"


def test_sales_extracted():
    product = _parse()
    assert product.sales_text == "4.3万+"
    assert product.sales_count == 43000


def test_parse_sales_count_variants():
    f = parsers.parse_sales_count
    assert f("4.3万+") == 43000
    assert f("100+") == 100
    assert f("100以内") == 100
    assert f("1.2k") == 1200
    assert f("12,345") == 12345
    assert f("") is None
    assert f("无") is None


def test_detail_url_extraction_prefers_itemcdn():
    url = parsers.find_detail_url_from_html(FIXTURE["html"])
    assert url == "https://itemcdn.tmall.com/1688offer/icoss3470083686232c7e2a6042ebf4"


def test_extract_document_title_strips_suffix():
    t = parsers.extract_document_title(FIXTURE["html"])
    assert t == TITLE


def test_check_completeness():
    product = _parse()
    missing = check_completeness(product)
    # fixture 无主图/详情图数据，允许缺这些；但 SKU/规格图应达标
    assert "SKU" not in missing
    assert "规格图" not in missing
    assert "销量" not in missing  # 销量不算缺失项


def test_normalize_url_protocol_relative():
    assert parsers.normalize_url("//cbu01.alicdn.com/img/x.jpg") == \
        "https://cbu01.alicdn.com/img/x.jpg"
