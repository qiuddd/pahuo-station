"""2026-09 新版 1688 页面解析测试（基于真实采样 fixture）。

覆盖历史问题回归：标题误取店铺模块（"普通TP"）、规格图全丢
（specAttrs HTML 实体导致匹配失败）、阶梯价矛盾（两档 min_qty=1）、
销量字段缺失。
"""
import json
from pathlib import Path

import pytest

from app.scrapers.alibaba1688 import parsers
from app.scrapers.alibaba1688.reliable import check_completeness
from app.scrapers.alibaba1688.parsers import (ScrapeError, extract_offer_id,
                                              parse_product)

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


# ---------- 页面级批发阶梯（2026-09-21 A0022 采样） ----------

def _dropship_raw(prices=("3.76", "3.76", "3.76")):
    """一件代发 offer 的最小结构：XHR skuInfoMap 全是代发价，
    真实批发阶梯只在内嵌 orderParam 的 skuParam.skuRangePrices（A0022 实采）。"""
    colors = ["绿色六爪球", "红色六爪球", "蓝色六爪球一个"]
    sku_map = {}
    for i, (c, p) in enumerate(zip(colors, prices), start=1):
        sku_map[f"{c}&gt;球直径4cm"] = {
            "skuId": 5108796548660 + i, "price": p, "discountPrice": p,
            "multiPrice": "1.26", "canBookCount": 882060,
            "specAttrs": f"{c}&gt;球直径4cm",
        }
    return {
        "responses": [{"data": {"skuSelectorBizModel": {
            "skuInfoMap": sku_map,
            "skuProps": [{"prop": "颜色", "value": [{"name": c} for c in colors]}],
        }}}],
        "html": '<html><head><title>网红猫玩具网智绘线球金银猫咪咪自嗨玩具逗猫球咪六爪球批发'
                '</title></head><body><script>var x = {"orderParamModel":{'
                '"orderParam":{"skuParam":{"skuPriceType":"rangePrice",'
                '"skuRangePrices":[{"price":"1.31","beginAmount":"1"},'
                '{"price":"1.21","beginAmount":"300"},'
                '{"price":"1.16","beginAmount":"3000"}]}}}};</script></body></html>',
    }


A0022_URL = "https://detail.1688.com/offer/654082285576.html"


def test_range_ladder_does_not_replace_visible_sku_price():
    """没有规格行价时，阶梯价与代发接口价都不能冒充采购价。"""
    product = parse_product(_dropship_raw(), A0022_URL)
    assert len(product.skus) == 3
    for s in product.skus:
        assert s.price_cents is None
        assert s.price_certain is False
        assert [(t["min_qty"], t["unit_price_cents"]) for t in s.tier_prices] == [
            (1, 131), (300, 121), (3000, 116)], "阶梯应为真实成交阶梯"


def test_api_prices_never_replace_visible_sku_prices():
    """即使接口里每个 SKU 价格不同，也不能拿它当规格旁价格。"""
    product = parse_product(_dropship_raw(prices=("3.76", "5.99", "7.77")), A0022_URL)
    assert [s.price_cents for s in product.skus] == [None, None, None]


def test_no_range_ladder_still_requires_visible_price():
    raw = _dropship_raw()
    raw["html"] = '<html><head><title>网红猫玩具网智绘线球猫咪逗猫球批发</title></head></html>'
    product = parse_product(raw, A0022_URL)
    assert all(s.price_cents is None for s in product.skus)


# ---------- 规格行展开价（2026-09-21 用户采样：每行右侧的成交价） ----------

def test_selector_row_prices_win_per_sku():
    """单维商品展开列表逐行渲染真实成交价（¥1.9/¥2 互不相同）——
    行标签唯一命中时逐行覆盖 XHR 里的代发价。"""
    raw = {
        "responses": [{"data": {"skuSelectorBizModel": {
            "skuInfoMap": {
                "红色小号&gt;": {"skuId": 1, "price": "9.90",
                                 "discountPrice": "9.90", "specAttrs": "红色小号"},
                "蓝色大号&gt;": {"skuId": 2, "price": "12.80",
                                 "discountPrice": "12.80", "specAttrs": "蓝色大号"},
            },
            "skuProps": [{"prop": "颜色", "value": [
                {"name": "红色小号"}, {"name": "蓝色大号"}]}],
        }}}],
        "html": '<html><head><title>宠物玩具咬胶套装批发</title></head><body>'
                '<div class="expand-view-item"><div class="v-flex">'
                '<span class="item-label" title="红色小号">红色小号</span></div>'
                '<span class="item-price-stock">¥1.9</span>'
                '<span class="item-price-stock">库存8827个</span></div>'
                '<div class="expand-view-item"><div class="v-flex">'
                '<span class="item-label" title="蓝色大号">蓝色大号</span></div>'
                '<span class="item-price-stock">¥2</span>'
                '<span class="item-price-stock">库存8868个</span></div>'
                '</body></html>',
    }
    product = parse_product(raw, "https://detail.1688.com/offer/654082285577.html")
    by_value = {s.spec[0]["value"]: s.price_cents for s in product.skus}
    assert by_value == {"红色小号": 190, "蓝色大号": 200}, \
        "逐行成交价应覆盖 XHR 代发价"


def test_selector_row_prices_skipped_when_ambiguous():
    """多维商品行标签不全时不猜价格，也不回退阶梯价。"""
    raw = _dropship_raw()
    raw["html"] = raw["html"].replace(
        "</script></body>",
        ',"x":{}};</script><div class="expand-view-item">'
        '<span class="item-label" title="球直径4cm">球直径4cm</span>'
        '<span class="item-price-stock">¥0.99</span></div></body>')
    product = parse_product(raw, A0022_URL)
    assert all(s.price_cents is None for s in product.skus)


def test_sku_row_price_with_extra_class_is_the_only_purchase_price():
    raw = _dropship_raw(prices=("6.80", "9.90", "12.80"))
    raw["html"] = raw["html"].replace(
        "</script></body>",
        '</script><div id="skuSelection"><div class="expand-view-item v-flex">'
        '<span class="item-label" title="绿色六爪球">绿色六爪球</span>'
        '<span class="item-label" title="球直径4cm">球直径4cm</span>'
        '<span class="item-price-stock">¥7.8</span></div></div></body>')
    product = parse_product(raw, A0022_URL)
    prices = {s.spec[0]["value"]: s.price_cents for s in product.skus}
    assert prices == {"绿色六爪球": 780, "红色六爪球": None,
                      "蓝色六爪球一个": None}
    assert "SKU价格" in check_completeness(product)


def test_clicked_filter_rows_cover_every_multidimensional_sku():
    raw = _dropship_raw()
    raw["sku_row_prices"] = [
        {"labels": [color, "球直径4cm"], "price_cents": price}
        for color, price in zip(
            ["绿色六爪球", "红色六爪球", "蓝色六爪球一个"],
            [131, 159, 179])]
    product = parse_product(raw, A0022_URL)
    assert {s.spec[0]["value"]: s.price_cents for s in product.skus} == {
        "绿色六爪球": 131, "红色六爪球": 159, "蓝色六爪球一个": 179}
    assert all(s.price_certain for s in product.skus)


def test_conflicting_visible_row_prices_are_not_guessed():
    raw = _dropship_raw()
    raw["sku_row_prices"] = [
        {"labels": ["绿色六爪球", "球直径4cm"], "price_cents": 131},
        {"labels": ["绿色六爪球", "球直径4cm"], "price_cents": 199}]
    product = parse_product(raw, A0022_URL)
    green = next(s for s in product.skus if s.spec[0]["value"] == "绿色六爪球")
    assert green.price_cents is None and not green.price_certain


def test_visible_row_price_rejects_ranges_and_starting_prices():
    assert parsers.parse_visible_row_price("¥7.8") == 780
    assert parsers.parse_visible_row_price("￥1,299.00") == 129900
    assert parsers.parse_visible_row_price("¥7.8 起") is None
    assert parsers.parse_visible_row_price("¥7.8~9.8") is None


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


# ---------- 风控「全球版英文页」回归（2026-09-13 事故） ----------
# 背景：1688 命中风控时返回全球版英文页（标题/规格机翻成英文、夹带 x5sec 标记），
# 采集器照常解析会把英文标题入库（A0005~A0007、A0009~A0013 共 8 条脏数据）。

GLOBAL_EN_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "1688" /
     "global_english_2026_09.json").read_text(encoding="utf-8"))


def test_risk_markers_detected_on_global_page():
    """风控页应被识别出 x5sec 标记（用于采集时转人工验证）。"""
    assert parsers.find_risk_markers(GLOBAL_EN_FIXTURE["html"])


def test_risk_markers_empty_on_normal_page():
    """正常商品页不得误判为风控页（否则每次采集都要人工过验证）。"""
    assert parsers.find_risk_markers(FIXTURE["html"]) == []


def test_english_only_detection():
    f = parsers.is_english_only
    assert f("Amazon's best-selling car backseat pet mat, sofa cushion")
    assert not f("跨境diy宠物爪印泥相框猫狗掌印纪念留存框宠物礼品套装")
    # 中英混排（国内商品常见的型号/品牌夹英文）不算纯英文
    assert not f("iPhone 15 手机壳 全包防摔保护套")
    assert not f("硅胶")

    assert parsers.has_cjk("加厚车载宠物坐垫")
    assert not parsers.has_cjk("Car Trunk Mat")


def test_global_english_page_rejected():
    """风控英文页必须在解析阶段被拒绝，绝不能把英文标题当商品数据入库。"""
    with pytest.raises(ScrapeError) as exc:
        parse_product(GLOBAL_EN_FIXTURE, URL)
    assert exc.value.code == "global_english_page"
    assert "风控" in exc.value.message
    # 失败快照要带上，便于离线复核页面结构
    assert exc.value.raw is GLOBAL_EN_FIXTURE


def test_english_title_without_risk_marker_rejected():
    """无风控标记但标题纯英文（跨境卖家英文标题）：同样拒绝，文案要中文。"""
    raw = {"responses": [], "globals": {}, "dom": {},
           "document_title": "New Pet Products Toy Plush Voice Dog Toy",
           "html": "<title>New Pet Products Toy Plush Voice Dog Toy</title>"}
    with pytest.raises(ScrapeError) as exc:
        parse_product(raw, URL)
    assert exc.value.code == "english_title"
