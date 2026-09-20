"""商品属性 / 包装信息模块解析测试（v0.2.5）。

数据来源：1688 商品页的两个独立模块 `#productAttributes` / `#productPackInfo`，
结构按真实快照（A0001~A0018）抄的：高亮卖点用 .cpv-attr-label/.cpv-attr-value，
键值表用 ant-descriptions 的 label/content 单元格，件重尺是一张普通表格。
"""
from app.scrapers.alibaba1688.parsers import (extract_attr_module_from_html,
                                              extract_pack_module_from_html)

ATTR_HTML = """
<div id="productAttributes" data-module="od_product_attributes">
  <div class="cpv-decision-attr">
    <div class="cpv-attr-item"><span class="cpv-attr-label">兼容平台</span><span class="cpv-attr-value">iOS</span></div>
    <div class="cpv-attr-item"><span class="cpv-attr-label">材质</span><span class="cpv-attr-value">ABS</span></div>
  </div>
  <table><tbody>
    <tr class="ant-descriptions-row">
      <th class="ant-descriptions-item-label" colspan="1"><span>品牌</span></th>
      <td class="ant-descriptions-item-content" colspan="1"><span><span class="field-value">盛和基</span></span></td>
      <th class="ant-descriptions-item-label" colspan="1"><span>型号</span></th>
      <td class="ant-descriptions-item-content" colspan="1"><span><span class="field-value">SHJ001</span></span></td>
    </tr>
    <tr class="ant-descriptions-row">
      <th class="ant-descriptions-item-label" colspan="1"><span>包装清单</span></th>
      <td class="ant-descriptions-item-content" colspan="1"><span><span class="field-value">袋装</span></span></td>
      <th class="ant-descriptions-item-label" colspan="1"><span>主要销售地区</span></th>
      <td class="ant-descriptions-item-content" colspan="1"><span><span class="field-value">非洲,欧洲,南美</span></span></td>
    </tr>
  </tbody></table>
</div>
<div id="productWarning"></div>
"""

PACK_HTML = """
<div id="productPackInfo" data-module="od_product_pack_info">
  <div class="collapse-header"><h1>包装信息</h1></div>
  <h3>商品件重尺</h3>
  <table>
    <thead><tr>
      <th class="field-value">颜色</th><th class="field-value">长(cm)</th>
      <th class="field-value">宽(cm)</th><th class="field-value">高(cm)</th>
      <th class="field-value">体积(cm³)</th><th class="field-value">重量(g)</th>
    </tr></thead>
    <tbody>
      <tr><td class="field-value">黑色（袋装）</td><td class="field-value">7.50</td>
          <td class="field-value">12</td><td class="field-value">1</td>
          <td class="field-value">90</td><td class="field-value">10</td></tr>
      <tr><td class="field-value">灰色（袋装）</td><td class="field-value">7.50</td>
          <td class="field-value">12</td><td class="field-value">1</td>
          <td class="field-value">90</td><td class="field-value">10</td></tr>
    </tbody>
  </table>
</div>
<div id="sizeChart"></div>
"""


def test_attr_highlights_and_items():
    attr = extract_attr_module_from_html(ATTR_HTML)
    assert attr["highlights"] == [{"name": "兼容平台", "value": "iOS"},
                                  {"name": "材质", "value": "ABS"}]
    # 键值按出现顺序、成对取出（一行两个键值时也不能错位）
    assert attr["items"] == [{"name": "品牌", "value": "盛和基"},
                             {"name": "型号", "value": "SHJ001"},
                             {"name": "包装清单", "value": "袋装"},
                             {"name": "主要销售地区", "value": "非洲,欧洲,南美"}]


def test_pack_headers_and_rows_in_order():
    pack = extract_pack_module_from_html(PACK_HTML)
    assert pack["headers"] == ["颜色", "长(cm)", "宽(cm)", "高(cm)",
                              "体积(cm³)", "重量(g)"]
    assert pack["rows"][0] == ["黑色（袋装）", "7.50", "12", "1", "90", "10"]
    assert len(pack["rows"]) == 2


def test_missing_modules_return_empty_and_do_not_crash():
    """页面没有这两个模块时返回空结构（海外商品/老页面），不能抛异常。"""
    for html in ("", "<html><body>没有模块</body></html>", None):
        attr = extract_attr_module_from_html(html or "")
        pack = extract_pack_module_from_html(html or "")
        assert attr == {"highlights": [], "items": []}
        assert pack == {"headers": [], "rows": []}


def test_attr_module_cutting_stops_at_next_module():
    """属性模块只吃自己那一段：后面模块（这里是包装信息）的内容不能混进来。"""
    attr = extract_attr_module_from_html(ATTR_HTML + PACK_HTML)
    names = [i["name"] for i in attr["items"]]
    assert "颜色" not in names          # 包装表的表头不该被当成属性
    assert len(attr["items"]) == 4


def test_pack_single_column_table_still_parsed():
    """有的商品只有重量一列（真实样本 A0003/A0013 就是这样），也要能解析。"""
    html = ('<div id="productPackInfo"><table>'
            '<thead><tr><th class="field-value">重量(g)</th></tr></thead>'
            '<tbody><tr><td class="field-value">25</td></tr></tbody>'
            '</table></div>')
    pack = extract_pack_module_from_html(html)
    assert pack["headers"] == ["重量(g)"]
    assert pack["rows"] == [["25"]]
