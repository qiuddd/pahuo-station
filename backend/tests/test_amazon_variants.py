"""亚马逊变体规格解析测试（fixture HTML，不依赖 live 页面）。"""
from app.scrapers.amazon.scraper import (_build_skus_from_html,
                                         _friendly_dim_name,
                                         _upgrade_image_url)

# 双引号 JSON 格式（真实页面）：维度顺序 size_name, color_name 与值顺序 [color, size] 相反，
# 验证「值匹配归位」不依赖顺序
HTML_TWO_DIMS = """
<script>
"variationValues" : {"size_name":["S","M"],"color_name":["Red","Blue"]},
"dimensionValuesDisplayData" : {"B000000001":["Red","M"],"B000000002":["Blue","S"]}
</script>
"""

# 单引号 JS 对象格式（旧版页面兼容）
HTML_SINGLE_QUOTE = """
<script>
'dimensionValuesDisplayData' : {'B000000003':['Toy A'],'B000000004':['Toy B']}
</script>
"""

# 无变体数据 → 兜底单 SKU
HTML_NO_VARIANT = "<html><body>plain</body></html>"


def test_two_dimension_specs():
    """衣服类双维度：颜色+尺码，值正确归位（不依赖数组顺序）。"""
    skus = _build_skus_from_html(HTML_TWO_DIMS, "B000000001", 1999)
    assert len(skus) == 2
    first = skus[0]
    assert first.source_sku_id == "B000000001"  # URL ASIN 排第一
    assert first.price_cents == 1999 and first.price_certain
    spec = {x["name"]: x["value"] for x in first.spec}
    assert spec == {"颜色": "Red", "尺码": "M"}
    # 其余变体无价
    assert skus[1].price_cents is None and not skus[1].price_certain


def test_single_dimension_fallback_name():
    """玩具类单维度（无 variationValues）：维度名兜底为「规格」。"""
    skus = _build_skus_from_html(HTML_SINGLE_QUOTE, "B000000003", None)
    assert len(skus) == 2
    spec = {x["name"]: x["value"] for x in skus[0].spec}
    assert spec == {"规格": "Toy A"}


def test_no_variant_data_fallback():
    """无变体数据 → 单 SKU 空规格兜底。"""
    skus = _build_skus_from_html(HTML_NO_VARIANT, "B0D4VDT8TH", 2599)
    assert len(skus) == 1
    assert skus[0].source_sku_id == "B0D4VDT8TH-default"
    assert skus[0].spec == []
    assert skus[0].price_cents == 2599


def test_friendly_dim_name():
    assert _friendly_dim_name("color_name") == "颜色"
    assert _friendly_dim_name("size_name") == "尺码"
    assert _friendly_dim_name("style_name") == "款式"
    assert _friendly_dim_name("custom_field_name") == "custom_field"
    assert _friendly_dim_name("weird_key") == "weird_key"


def test_upgrade_image_url():
    assert (_upgrade_image_url(
        "https://m.media-amazon.com/images/I/41abc._AC_US40_.jpg")
        == "https://m.media-amazon.com/images/I/41abc._AC_SL1500_.jpg")
    # 已是高清不动
    hi = "https://m.media-amazon.com/images/I/81xyz._AC_SL1500_.jpg"
    assert _upgrade_image_url(hi) == hi
