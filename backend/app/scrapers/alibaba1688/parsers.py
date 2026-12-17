"""1688 数据解析（纯函数，可用 fixture 测试，PRD #138）。

解析优先级（PRD #45）：
1. 页面结构化 JSON（页面全局变量 / XHR 响应）
2. DOM 提取结果（由 scraper 传入 raw["dom"]）
"""
import html as _html
import json
import re
from typing import Any, Iterable, Optional
from urllib.parse import urlparse, parse_qs

from app.scrapers.alibaba1688 import selectors as S
from app.scrapers.alibaba1688.models import (ScrapedProduct, ScrapedShop,
                                             ScrapedSku)

OFFER_ID_RE = re.compile(r"offer/(\d{6,})\.html|offerId=(\d{6,})")
IMG_HOST_RE = re.compile(r"^https?://", re.I)
PRICE_RE = re.compile(r"[\d.]+")

PRICE_RANGE_KEYS = {"priceRangeList", "priceRanges", "currentPrices"}
TIER_MIN_KEYS = ("beginAmount", "beginNum", "startNum", "start", "min", "minNum")
TIER_PRICE_KEYS = ("price", "unitPrice", "value", "priceText")
SKU_MAP_KEYS = {"skuMap", "skuInfoMap", "skuList"}
SPEC_KEYS = ("specs", "properties", "props", "attributes", "specValues")
STOCK_KEYS = ("canBookCount", "amount", "stock", "availableQuantity",
              "inventory", "quantity")
SKU_IMAGE_KEYS = ("imageUrl", "skuImageUrl", "image", "img", "pic")
SUBJECT_KEYS = ("subject", "title", "offerTitle")
SHOP_NAME_KEYS = ("shopName", "storeName", "companyName")
SHOP_ID_KEYS = ("shopId", "storeId")
SUPPLIER_ID_KEYS = ("memberId", "supplierId", "sellerId", "sellerLoginId")
COMPANY_KEYS = ("companyName", "company")

# --- 商品属性 / 包装信息模块（v0.2.5，2026-09 采样核对）---
# 每个模块是 <div id="productXxx" data-module=...>；取到下一个同级模块 id 之前
_ATTR_MODULE_RE = re.compile(
    r'id="productAttributes"([\s\S]*?)(?=id="productWarning"|id="sizeChart"|'
    r'id="productPackInfo"|id="productTitle"|$)')
_PACK_MODULE_RE = re.compile(
    r'id="productPackInfo"([\s\S]*?)(?=id="sizeChart"|id="productWarning"|'
    r'id="productEvaluation"|id="productTitle"|$)')
# 高亮卖点属性：<span class="cpv-attr-label">材质</span><span class="cpv-attr-value">ABS</span>
_HIGHLIGHT_RE = re.compile(
    r'<span class="cpv-attr-label">([\s\S]*?)</span>\s*'
    r'<span class="cpv-attr-value">([\s\S]*?)</span>')
# 属性键值表：<th class="ant-descriptions-item-label">品牌</th><td ...content>盛和基</td>（按出现顺序配对）
_DESC_CELL_RE = re.compile(
    r'<th class="ant-descriptions-item-label"[^>]*>([\s\S]*?)</th>'
    r'|<td class="ant-descriptions-item-content"[^>]*>([\s\S]*?)</td>')
_FIELD_VALUE_RE = re.compile(r'<span class="field-value">([\s\S]*?)</span>')
_THEAD_RE = re.compile(r"<thead>([\s\S]*?)</thead>")
_TBODY_RE = re.compile(r"<tbody>([\s\S]*?)</tbody>")
_TH_RE = re.compile(r"<th[^>]*>([\s\S]*?)</th>")
_TR_RE = re.compile(r"<tr[^>]*>([\s\S]*?)</tr>")
_TD_RE = re.compile(r"<td[^>]*>([\s\S]*?)</td>")


class ScrapeError(Exception):
    """code + 用户可读信息（PRD #135）。raw 可选携带原始快照供失败落盘。"""

    def __init__(self, code: str, message: str, raw: Optional[dict] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.raw = raw


# ---------- 基础工具 ----------

def clean_text(value: Any) -> Optional[str]:
    """文本清洗：去首尾空白、合并空白、去不可见字符（PRD #50）。"""
    if value is None:
        return None
    text = str(value)
    text = text.replace("\u200b", "").replace("\ufeff", "").replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    text = text.strip()
    return text or None


def html_to_text(html: str) -> Optional[str]:
    """HTML → 普通文本（PRD #50）。"""
    if not html:
        return None
    text = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|div|li|tr)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return clean_text(text)


def parse_price_to_cents(value: Any) -> Optional[int]:
    """'¥5.00' / '5.00元' / 5.0 → 500 分。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value) * 100)
    m = PRICE_RE.findall(str(value))
    if not m:
        return None
    try:
        return round(float(m[0]) * 100)
    except ValueError:
        return None


def normalize_url(url: str) -> str:
    u = (url or "").split("@")[0].strip()
    # 协议相对 URL（//cbu01.alicdn.com/...）补全协议，否则规格图会被误判丢弃
    if u.startswith("//"):
        u = "https:" + u
    return u


def unescape_text(value: Any) -> Optional[str]:
    """HTML 实体反转义：1688 接口的 specAttrs 常带 &gt; 等实体（2026-09 采样确认）。"""
    if value is None:
        return None
    text = str(value)
    if "&" in text:
        text = _html.unescape(text)
    return text


def _norm_name(value: Any) -> str:
    """规格名归一化：反转义 + 去全部空白，用于规格图匹配（页面名字带空格差异）。"""
    text = unescape_text(value) or ""
    return re.sub(r"\s+", "", text)


def parse_sales_count(text: str) -> Optional[int]:
    """'4.3万+' → 43000；'100+' → 100；'100以内' → 100；'1.2k' → 1200。"""
    from app.scrapers.common import parse_sales_count as _parse
    return _parse(text)


# ---------- 页面 HTML 提取（2026-09 采样：数据在内联 script JSON 中） ----------

DOC_TITLE_SUFFIX_RE = re.compile(
    r"\s*[-_—]\s*(阿里巴巴|1688\.com|阿里巴巴中国站)\s*$")


def extract_document_title(html: str) -> Optional[str]:
    """<title>猫抓板... - 阿里巴巴</title> → 商品标题（SSR 输出，最可靠）。"""
    if not html:
        return None
    m = re.search(r"<title>([^<]+)</title>", html, re.I)
    if not m:
        return None
    title = clean_text(_html.unescape(m.group(1)))
    if not title:
        return None
    return DOC_TITLE_SUFFIX_RE.sub("", title) or None


_HTML_OFFER_TITLE_RE = re.compile(r'"(?:offerTitle|subject)":"([^"]{5,300})"')


def extract_html_title(html: str) -> Optional[str]:
    """内嵌 JSON 中的 offerTitle / subject 字段。"""
    if not html:
        return None
    best: Optional[str] = None
    for m in _HTML_OFFER_TITLE_RE.finditer(html):
        t = clean_text(_html.unescape(m.group(1)))
        # 公司名等杂值通常很短；商品标题取最长的候选
        if t and (best is None or len(t) > len(best)):
            best = t
    return best


# ---------- 风控页 / 全球版英文页识别（2026-09 实测根因） ----------
#
# 背景：1688 命中风控时会把访客按「海外」对待，返回全球版页面（页面提示
# "Automatically switched to Global and English"），标题与规格被机翻成英文、
# 币种变 USD，同时夹带 x5sec 滑块验证。采集器若照常解析，英文标题会当正常
# 数据入库（历史事故：A0005~A0007、A0009~A0013 共 8 条）。
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LETTER_RE = re.compile(r"[A-Za-z]")
RISK_MARKERS = ("x5secdata", "_____tmd_____/punish")


def has_cjk(text: Optional[str]) -> bool:
    """是否含中文（中日韩统一表意文字，含扩展 A）。"""
    return bool(CJK_RE.search(text or ""))


def is_english_only(text: Optional[str], min_letters: int = 8) -> bool:
    """是否「纯英文」：无任何中文且字母数达标。

    国内 1688 商品标题必含中文，纯英文标题即异常页面（风控机翻页 /
    跨境卖家自己写的英文标题），两者都不适合直接作为中文文案。
    """
    if has_cjk(text):
        return False
    return len(_LETTER_RE.findall(text or "")) >= min_letters


def find_risk_markers(html: str) -> list[str]:
    """页面中的风控痕迹（x5sec 验证）。正常商品页不含这些标记（已采样核对）。"""
    return [m for m in RISK_MARKERS if html and m in html]


_HTML_DETAIL_URL_RE = re.compile(r'"detailUrl":"(https?://[^"]+)"')


def find_detail_url_from_html(html: str) -> Optional[str]:
    """PC 页面内嵌 JSON 的 detailUrl（详情描述资源地址）。

    页面上同时存在推广活动链接（activity），需要排除；
    真实详情资源在 itemcdn.tmall.com/1688offer/... 域名（2026-09 采样验证）。
    """
    if not html:
        return None
    candidates = _HTML_DETAIL_URL_RE.findall(html)
    if not candidates:
        return None
    real = [u for u in candidates if "activity" not in u]
    for u in real:
        if "itemcdn" in u or "icoss" in u:
            return u
    return real[0] if real else None


_SCRIPT_JSON_RE = re.compile(
    r"<script(?:\s[^>]*)?>\s*(\{.{500,}?\})\s*</script>", re.S)


def _balanced_object(text: str, start: int) -> Optional[str]:
    """从 text[start]（应为 '{'）起取配对的完整 JSON 对象文本（考虑字符串与转义）。"""
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
    return None


def extract_sku_container_from_html(html: str) -> Optional[dict]:
    """从页面 HTML 文本中直接提取 SKU 容器（兼容 skuModel / skuSelectorBizModel 等）。

    不少页面的内嵌 JSON 嵌在 JS 赋值里（非纯 JSON script 块），
    正则提取会截断，故按「键名定位 + 平衡括号取完整对象」精确提取。
    """
    if not html:
        return None
    for key in ("skuSelectorBizModel", "skuModel", "skuSelectorModel"):
        for m in re.finditer(rf'"{key}"\s*:', html):
            brace = html.find("{", m.end())
            if brace < 0 or brace - m.end() > 20:
                continue
            blob = _balanced_object(html, brace)
            if not blob:
                continue
            try:
                data = json.loads(blob)
            except Exception:
                continue
            if isinstance(data, dict) and ("skuProps" in data
                                          or "skuInfoMap" in data):
                return data
    return None


def extract_embedded_json(html: str, min_size: int = 1000) -> list[dict]:
    """提取页面内联 <script> 中的大 JSON 对象（1688 新版页面数据载体）。

    提取成功的 dict 会作为 blobs 参与深度搜索，与 XHR 响应同等地位；
    单个解析失败静默跳过（script 里混有 JS 代码，非全部是 JSON）。
    """
    out: list[dict] = []
    if not html:
        return out
    for m in _SCRIPT_JSON_RE.finditer(html):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        if isinstance(data, dict) and len(m.group(1)) >= min_size:
            out.append(data)
    return out


def extract_range_ladder_from_html(html: str) -> list[dict]:
    """页面级批发阶梯 orderParamModel.orderParam.skuParam.skuRangePrices。

    2026-09 采样（A0022 / offer 654082285576）：开通「一件代发」的 offer，
    XHR skuInfoMap 里 price/discountPrice 是**一件代发价**（¥3.76），而页面
    真实成交阶梯（¥1.31@1 / ¥1.21@300 / ¥1.16@3000）只在内嵌 orderParam
    的 skuParam.skuRangePrices 里（skuPriceType="rangePrice"，全 offer 一套）。
    这个对象混在 JS 赋值里、不在纯 JSON script 块（extract_embedded_json
    取不到），必须按键名定位 + 平衡括号精确提取。返回标准 tier 结构。
    """
    if not html:
        return []
    for m in re.finditer(r'"skuParam"\s*:\s*\{', html):
        blob = _balanced_object(html, m.end() - 1)
        if not blob:
            continue
        try:
            data = json.loads(blob)
        except Exception:
            continue
        if not isinstance(data, dict) or data.get("skuPriceType") != "rangePrice":
            continue
        rows = data.get("skuRangePrices")
        if not isinstance(rows, list) or not rows:
            continue
        tiers: list[dict] = []
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            price = parse_price_to_cents(entry.get("price"))
            if price is None:
                continue
            try:
                min_qty = int(float(str(entry.get("beginAmount", 1))))
            except (TypeError, ValueError):
                min_qty = 1
            tiers.append({"min_qty": min_qty, "max_qty": None,
                          "unit_price_cents": price})
        if tiers:
            tiers.sort(key=lambda t: (t["min_qty"] is None, t["min_qty"] or 0))
            return tiers
    return []


def extract_selector_row_prices(html: str) -> list[dict]:
    """规格展开列表（expand-view-item）的逐行成交价。

    2026-09-21 用户采样（狗狗咬胶套装）：新版页面把每个规格行右侧的
    真实成交价（¥1.9 / ¥2 / …）与库存直接渲染出来——单维商品全量渲染
    （每行一个价，互不相同也照拿）；多维商品按当前选中项过滤（只出部分行）。
    返回 [{"labels": [规格值...], "price_cents": int}]，价格解析失败的行丢弃。
    """
    if not html:
        return []
    rows: list[dict] = []
    starts = [m.start() for m in re.finditer(
        r'class="expand-view-item(?:\s[^\"]*)?"', html)]
    # 多维规格的当前选中项是筛选按钮，行内只显示最后一维；两部分合起来
    # 才能唯一对应一个 SKU。浏览器采集会逐个切换按钮，补齐其余组合。
    active_labels = [clean_text(unescape_text(x)) for x in re.findall(
        r'<button\b[^>]*class="[^"]*sku-filter-button[^"]*\bactive\b[^"]*"'
        r'[^>]*>.*?<span\b[^>]*class="label-name"[^>]*>(.*?)</span>.*?</button>',
        html, re.S)]
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else min(len(html), start + 6000)
        seg = html[start:end]
        labels = re.findall(r'class="item-label"[^>]*title="([^"]+)"', seg)
        pm = re.search(r'class="item-price-stock"[^>]*>([^<]+)</span>', seg)
        if not labels or not pm:
            continue
        price = parse_visible_row_price(pm.group(1))
        if price is None:
            continue
        rows.append({"labels": active_labels + [clean_text(unescape_text(x)) for x in labels],
                     "price_cents": price})
    return rows


_VISIBLE_ROW_PRICE_RE = re.compile(r"\s*[¥￥]\s*([\d,]+(?:\.\d{1,2})?)\s*")


def parse_visible_row_price(text: str) -> Optional[int]:
    """只接受规格行明确显示的单一人民币价格，拒绝区间/起价等模糊文本。"""
    match = _VISIBLE_ROW_PRICE_RE.fullmatch(text or "")
    return parse_price_to_cents(match.group(1).replace(",", "")) if match else None


_HTML_SALE_NUM_RE = re.compile(r'"saleNum":"([^"]{1,30})"')


def parse_sales(blobs: list[Any], html: Optional[str],
                skus: list[ScrapedSku]) -> tuple[Optional[str], Optional[int]]:
    """销量提取（2026-09 采样核对），优先级：全网销量 > 近30天代发 > 好评 > SKU 合计。

    返回 (sales_text, sales_count)；text 带简短来源前缀，count 为解析数字。
    """
    if html:
        m = _HTML_SALE_NUM_RE.search(html)
        if m:
            text = clean_text(m.group(1))
            if text:
                return text, parse_sales_count(text)
    # 近30天代发数量（offerdetail.service 的 adviseList）
    for blob in blobs:
        for d in _walk(blob):
            adv = d.get("adviseList") if isinstance(d, dict) else None
            if not isinstance(adv, list):
                continue
            for item in adv:
                if (isinstance(item, dict) and item.get("key") == "orderCnt30d"
                        and clean_text(item.get("value"))):
                    value = clean_text(item["value"])
                    return f"30天 {value}", parse_sales_count(value)
    # 好评人数（"60+人好评"）
    if html:
        m = re.search(r"(\d+\+?)人好评", html)
        if m:
            return f"好评 {m.group(1)}", parse_sales_count(m.group(1))
    # SKU 级 saleCount 合计
    total = 0
    for s in skus:
        if getattr(s, "sale_count", None):
            total += s.sale_count
    if total > 0:
        return str(total), total
    return None, None


def is_image_url(url: Any) -> bool:
    if not isinstance(url, str) or not IMG_HOST_RE.match(url):
        return False
    return any(host in url for host in
               ("alicdn.com", "1688.com", "aliimg.com")) or \
        urlparse(url).path.lower().endswith(
            (".jpg", ".jpeg", ".png", ".webp", ".gif"))


def extract_offer_id(url: str) -> Optional[str]:
    m = OFFER_ID_RE.search(url or "")
    if m:
        return m.group(1) or m.group(2)
    qs = parse_qs(urlparse(url or "").query)
    for key in ("offerId", "offer_id", "id"):
        v = qs.get(key, [None])[0]
        if v and v.isdigit():
            return v
    return None


# ---------- 深度搜索 ----------

def _walk(obj: Any):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def find_first(obj: Any, keys: Iterable[str]) -> Any:
    """按 keys 优先级顺序在嵌套结构中查找第一个非空值。

    注意：同一 dict 内必须按 keys 给定顺序匹配（不能用 set 交集，
    其迭代顺序不确定会导致 shopName/companyName 优先级不稳定）。
    """
    key_list = list(keys)
    for d in _walk(obj):
        for k in key_list:
            if k in d:
                v = d[k]
                if v not in (None, "", [], {}):
                    return v
    return None


def find_all_dicts_with_key(obj: Any, keyset: set[str]) -> list[dict]:
    return [d for d in _walk(obj) if keyset & d.keys()]


def _first_str(obj: Any, keys: Iterable[str]) -> Optional[str]:
    v = find_first(obj, keys)
    return clean_text(v) if isinstance(v, str) else None


# ---------- 阶梯价 / 一件代发价（PRD #28/#29） ----------

def parse_tier_prices(container: Any) -> tuple[Optional[int], bool, list[dict]]:
    """返回 (1件价分, 价格是否确定, tier_prices)。绝不在不确定时默默用最低阶梯价。"""
    best: list[dict] = []
    for d in find_all_dicts_with_key(container, PRICE_RANGE_KEYS):
        raw_list = next(iter([d[k] for k in PRICE_RANGE_KEYS if k in d]))
        if not isinstance(raw_list, list):
            continue
        tiers: list[dict] = []
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            min_qty = None
            for k in TIER_MIN_KEYS:
                if k in entry and entry[k] is not None:
                    try:
                        min_qty = int(float(str(entry[k])))
                    except ValueError:
                        pass
                    break
            price = None
            for k in TIER_PRICE_KEYS:
                if k in entry and entry[k] is not None:
                    price = parse_price_to_cents(entry[k])
                    if price is not None:
                        break
            if price is not None:
                tiers.append({"min_qty": min_qty, "max_qty": None,
                              "unit_price_cents": price})
        # 选择阶梯数最多的一组（商品级 tradeModel 通常最完整）
        if len(tiers) > len(best):
            best = tiers
    # 排序整理
    best.sort(key=lambda t: (t["min_qty"] is None, t["min_qty"] or 0))
    best = _dedupe_tiers(best)
    if not best:
        return None, False, []
    one_unit = next((t for t in best if t["min_qty"] is not None and t["min_qty"] <= 1), None)
    if one_unit:
        return one_unit["unit_price_cents"], True, best
    if len(best) == 1:
        return best[0]["unit_price_cents"], True, best
    # 存在多个阶梯但无 1 件价 → 成本价格待确认（PRD #29）
    return None, False, best


def _dedupe_tiers(tiers: list[dict]) -> list[dict]:
    """同一 min_qty 出现多个价 → 非阶梯，是「一件代发价 / 批发价」区间
    （2026-09 采样：currentPrices=[{1件,7.00},{1件,11.50}]）。
    保留最高价，避免向用户展示矛盾阶梯、避免低估成本。"""
    by_qty: dict[Optional[int], dict] = {}
    for t in tiers:
        q = t["min_qty"]
        cur = by_qty.get(q)
        if cur is None or (t["unit_price_cents"] or 0) > (cur["unit_price_cents"] or 0):
            by_qty[q] = t
    return sorted(by_qty.values(),
                  key=lambda t: (t["min_qty"] is None, t["min_qty"] or 0))


# ---------- SKU（PRD #141） ----------

def _parse_spec_entry(entry: Any) -> list[dict]:
    for key in SPEC_KEYS:
        v = entry.get(key) if isinstance(entry, dict) else None
        if isinstance(v, list) and v:
            spec = []
            for item in v:
                if not isinstance(item, dict):
                    continue
                name = item.get("propertyName") or item.get("name") or item.get("key")
                value = (item.get("valueName") or item.get("value")
                         or item.get("valueText"))
                if name and value:
                    spec.append({"name": clean_text(name), "value": clean_text(value)})
            if spec:
                return spec
    return []


def _parse_sku_map(raw: Any) -> list[ScrapedSku]:
    skus: list[ScrapedSku] = []
    for d in find_all_dicts_with_key(raw, SKU_MAP_KEYS):
        sku_container = next(d[k] for k in SKU_MAP_KEYS if k in d)
        entries: list[tuple[Optional[str], dict]] = []
        if isinstance(sku_container, dict):
            entries = [(k, v) for k, v in sku_container.items()
                       if isinstance(v, dict)]
        elif isinstance(sku_container, list):
            entries = [(None, v) for v in sku_container if isinstance(v, dict)]
        for key, entry in entries:
            sku_id = entry.get("skuId") or entry.get("id") or key
            if sku_id is None:
                continue
            price, certain, tiers = parse_tier_prices(entry)
            if not tiers:
                # SKU 自身无任何价格数据 → 允许回退到商品级价格
                price, certain = None, True
            stock = None
            for k in STOCK_KEYS:
                if entry.get(k) is not None:
                    try:
                        stock = int(str(entry[k]).strip())
                        break
                    except ValueError:
                        continue
            image = None
            for k in SKU_IMAGE_KEYS:
                v = entry.get(k)
                if isinstance(v, str) and is_image_url(v):
                    image = normalize_url(v)
                    break
            skus.append(ScrapedSku(
                source_sku_id=str(sku_id),
                spec=_parse_spec_entry(entry),
                price_cents=price,
                price_certain=certain,
                stock=stock,
                image_url=image,
                tier_prices=tiers,
            ))
        if skus:
            break
    # 规格为空的 SKU 且数量为 1 → 视为无规格商品
    if len(skus) == 1 and not skus[0].spec and skus[0].price_cents is None:
        return []
    return skus


# ---------- 结构化 API 提取（2026-08 实测页面结构） ----------

API_SKU_SELECTOR = "mtop.1688.wosc.queryofferskuselectormodel"
API_OFFER_DETAIL = "mtop.1688.mmga.offerdetail.service"

# offerIDatacenterSellInfo 中非商品属性的键
ATTR_SKIP_KEYS = {"sellPointModel"}


def _find_api_blob(raw: dict, api_name: str) -> Optional[dict]:
    for r in raw.get("responses") or []:
        if isinstance(r, dict) and r.get("api") == api_name:
            return r
    return None


def _extract_title_from_blobs(raw: dict) -> Optional[str]:
    """商品标题：offerdetail.service 的 currentOffer.title 最可靠。

    注意：同名 API 会有多个响应（评论/推荐/比价），需遍历所有，
    找含 currentOffer.title 的那个。
    """
    for blob in raw.get("responses") or []:
        if not (isinstance(blob, dict) and blob.get("api") == API_OFFER_DETAIL):
            continue
        offer = ((blob.get("data") or {}).get("currentOffer")) or {}
        t = clean_text(offer.get("title"))
        if t:
            return t
    return None


def _extract_sku_selector(raw: dict) -> Optional[dict]:
    blob = _find_api_blob(raw, API_SKU_SELECTOR)
    if not blob:
        return None
    biz = (blob.get("data") or {}).get("skuSelectorBizModel")
    return biz if isinstance(biz, dict) else None


# SKU 数据可能的外壳键名（页面结构多变，2026-09 实测两种都存在）
_SELECTOR_KEYS = ("skuSelectorBizModel", "skuModel", "skuSelectorModel")


def _find_sku_container(obj: Any, depth: int = 0) -> Optional[dict]:
    """深度搜索含 skuProps + skuInfoMap 的容器（兼容 skuModel 等变体外壳）。

    Firecrawl 通道无 XHR，只能从页面内嵌 JSON 找；不同页面版本外壳名不同
    （skuSelectorBizModel / skuModel），但内部的 skuProps/skuInfoMap 结构一致。
    """
    if depth > 12:
        return None
    if isinstance(obj, dict):
        for key in _SELECTOR_KEYS:
            v = obj.get(key)
            if isinstance(v, dict) and ("skuProps" in v or "skuInfoMap" in v):
                return v
        # 没有标准外壳时，接受任一同时含 skuProps 与 skuInfoMap 的 dict
        if "skuProps" in obj and ("skuInfoMap" in obj or "originalSkuInfoMap" in obj):
            return obj
        for v in obj.values():
            found = _find_sku_container(v, depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj[:40]:
            found = _find_sku_container(v, depth + 1)
            if found is not None:
                return found
    return None


def _build_prop_image_map(biz: dict) -> dict[str, str]:
    """skuProps[].value[]: {name, imageUrl} → 归一化规格名 → 规格图 URL。

    键经 _norm_name 归一化（反转义 + 去空白），与 specAttrs 拆分后的
    维度值同规则匹配——2026-09 采样：specAttrs 带 &gt; 实体导致
    精确匹配全部失败（规格图 0/34），归一化后修复。
    """
    mapping: dict[str, str] = {}
    for prop in biz.get("skuProps") or []:
        if not isinstance(prop, dict):
            continue
        for v in prop.get("value") or []:
            if not isinstance(v, dict):
                continue
            name = v.get("name")
            img = v.get("imageUrl")
            if not name or not isinstance(img, str):
                continue
            u = normalize_url(img)
            if is_image_url(u):
                mapping[_norm_name(name)] = u
    return mapping


def _match_spec_image(value: str, prop_images: dict[str, str]) -> Optional[str]:
    """规格值 → 规格图：归一化精确匹配 > 包含匹配（双向）。"""
    if not prop_images or not value:
        return None
    key = _norm_name(value)
    if key in prop_images:
        return prop_images[key]
    for name, url in prop_images.items():
        if key and name and (key in name or name in key):
            return url
    return None


def _build_skus_from_entry(entry: dict, spec_text: str,
                           prop_names: list[str],
                           prop_images: dict[str, str]) -> list[dict]:
    """specAttrs（'颜色值>规格值'，HTML 实体转义过）→ 多维 spec 列表。"""
    raw_value = unescape_text(entry.get("specAttrs")) or unescape_text(spec_text) or ""
    values = [v.strip() for v in raw_value.split(">") if v.strip()]
    if not values:
        values = [v.strip() for v in unescape_text(spec_text).split(">")] \
            if spec_text else []
    spec: list[dict] = []
    for i, value in enumerate(values):
        name = prop_names[i] if i < len(prop_names) else (
            prop_names[-1] if prop_names else "规格")
        spec.append({"name": name, "value": value})
    return spec


def _parse_skus_from_selector(biz: dict) -> list[ScrapedSku]:
    """skuInfoMap：key=规格文本，value 含 skuId/price/canBookCount/specAttrs/saleCount。"""
    sku_map = biz.get("skuInfoMap") or biz.get("originalSkuInfoMap") or {}
    if not isinstance(sku_map, dict) or not sku_map:
        return []
    props = [p for p in (biz.get("skuProps") or []) if isinstance(p, dict)]
    prop_names = [clean_text(p.get("prop")) or "规格" for p in props]
    prop_images = _build_prop_image_map(biz)

    skus: list[ScrapedSku] = []
    for spec_text, entry in sku_map.items():
        if not isinstance(entry, dict):
            continue
        sku_id = entry.get("skuId")
        if sku_id is None:
            continue
        spec = _build_skus_from_entry(entry, str(spec_text), prop_names, prop_images)
        if not spec:
            # 单值规格（无 > 分隔）时 specAttrs 整体是一个维度值
            value = clean_text(unescape_text(entry.get("specAttrs"))) \
                or clean_text(unescape_text(str(spec_text)))
            spec = [{"name": prop_names[0] if prop_names else "规格",
                     "value": value}] if value else []
        price = None
        for k in ("discountPrice", "price", "multiPrice"):
            if entry.get(k) is not None:
                price = parse_price_to_cents(entry[k])
                if price is not None:
                    break
        stock = None
        if entry.get("canBookCount") is not None:
            try:
                stock = int(str(entry["canBookCount"]).strip())
            except ValueError:
                pass
        sale_count = None
        if entry.get("saleCount") is not None:
            try:
                sale_count = int(str(entry["saleCount"]).strip())
            except ValueError:
                pass
        # 规格图：按各维度值归一化匹配（颜色维度通常带图）
        image = None
        for item in spec:
            image = _match_spec_image(item["value"], prop_images)
            if image:
                break
        skus.append(ScrapedSku(
            source_sku_id=str(sku_id),
            spec=spec,
            price_cents=price,
            price_certain=price is not None,
            stock=stock,
            image_url=image,
            tier_prices=[],
            sale_count=sale_count,
        ))
    return skus


def _extract_json_value(html: str, key: str) -> Any:
    """按字段名从整页 HTML 提取其 JSON 值（对象/数组/标量）。

    新版页面里 mainImageList / freightInfo 等常与 SKU 容器并列在外层，
    容器内搜不到，必须按字段名整页取值。
    """
    if not html:
        return None
    for m in re.finditer(rf'"{re.escape(key)}"\s*:\s*', html):
        i = m.end()
        if i >= len(html):
            continue
        ch = html[i]
        if ch in "[{":
            close = "]" if ch == "[" else "}"
            blob = _balanced_object(html, i) if ch == "{" else _balanced_array(html, i)
            if not blob:
                continue
            try:
                return json.loads(blob)
            except Exception:
                continue
        # 标量：字符串 / 数字 / 布尔 / null
        mm = re.match(r'("(?:[^"\\]|\\.)*"|[\d.]+|true|false|null)', html[i:])
        if not mm:
            continue
        raw_val = mm.group(1)
        try:
            return json.loads(raw_val)
        except Exception:
            continue
    return None


def _balanced_array(text: str, start: int) -> Optional[str]:
    """从 text[start]（应为 '['）起取配对的完整 JSON 数组文本。"""
    if start >= len(text) or text[start] != "[":
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
    return None


def _cell_text(fragment: str) -> Optional[str]:
    """取一个 HTML 单元格/标签里的纯文本（优先 .field-value 内层，否则剥标签）。"""
    m = _FIELD_VALUE_RE.search(fragment or "")
    text = m.group(1) if m else (fragment or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return clean_text(_html.unescape(text))


def extract_attr_module_from_html(html: str) -> dict:
    """「商品属性」模块 → {"highlights": [{name,value}], "items": [{name,value}]}。

    结构（2026-09 采样，A0001~A0018 全部快照核对过）：
    - 顶部高亮块 `.cpv-attr-item`（兼容平台/材质/附加功能这类卖点属性）
    - 下方 `.ant-descriptions` 键值表（品牌/型号/货号/加工方式/主要销售地区…）
    页面用 CSS 折叠隐藏超长部分，但 HTML 里是全量，直接从 HTML 取即可。
    """
    out: dict = {"highlights": [], "items": []}
    if not html:
        return out
    m = _ATTR_MODULE_RE.search(html)
    if not m:
        return out
    seg = m.group(1)
    for name, value in _HIGHLIGHT_RE.findall(seg):
        n, v = _cell_text(name), _cell_text(value)
        if n and v:
            out["highlights"].append({"name": n, "value": v})
    pending: Optional[str] = None
    for label, content in _DESC_CELL_RE.findall(seg):
        if label:
            pending = _cell_text(label)
            continue
        if pending and content:
            value = _cell_text(content)
            if value:
                out["items"].append({"name": pending, "value": value})
        pending = None
    return out


def extract_pack_module_from_html(html: str) -> dict:
    """「包装信息 → 商品件重尺」表 → {"headers": [...], "rows": [[...], ...]}。

    表头形如 颜色 / 长(cm) / 宽(cm) / 高(cm) / 体积(cm³) / 重量(g)，一行一个规格值；
    列名与行数原样保留（源站可能增列），前端按 headers 动态渲染。
    """
    out: dict = {"headers": [], "rows": []}
    if not html:
        return out
    m = _PACK_MODULE_RE.search(html)
    if not m:
        return out
    seg = m.group(1)
    head = _THEAD_RE.search(seg)
    if head:
        out["headers"] = [t for t in (_cell_text(x) for x in _TH_RE.findall(head.group(1))) if t]
    body = _TBODY_RE.search(seg)
    if body:
        for tr in _TR_RE.findall(body.group(1)):
            cells = [_cell_text(x) or "" for x in _TD_RE.findall(tr)]
            if any(cells):
                out["rows"].append(cells)
    return out


def parse_selector_fields_from_html(html: str) -> dict:
    """从整页 HTML 补齐 SKU 容器外的字段（主图 / 运费 / 店铺 / 属性 / 起订量）。"""
    out: dict = {}
    if not html:
        return out

    raw_imgs = _extract_json_value(html, "mainImageList")
    imgs: list[str] = []
    if isinstance(raw_imgs, list):
        for item in raw_imgs:
            if isinstance(item, dict):
                u = normalize_url(item.get("fullPathImageURI")
                                  or item.get("imageURI") or "")
                if is_image_url(u) and u not in imgs:
                    imgs.append(u)
    if imgs:
        out["main_images"] = imgs

    freight = _extract_json_value(html, "freightInfo")
    if isinstance(freight, dict) and freight.get("totalCost") is not None:
        cents = parse_price_to_cents(freight["totalCost"])
        if cents is not None:
            out["shipping_fee_cents"] = cents
        if freight.get("sellerUserId"):
            out["supplier_id"] = str(freight["sellerUserId"])

    seller = _extract_json_value(html, "sellerLoginId")
    if isinstance(seller, str) and seller.strip():
        out["shop_name"] = clean_text(seller)
    elif not out.get("supplier_id"):
        uid = _extract_json_value(html, "sellerUserId")
        if uid:
            out["supplier_id"] = str(uid)

    sell_info = _extract_json_value(html, "offerIDatacenterSellInfo")
    if isinstance(sell_info, dict):
        attrs: dict = {}
        for k, v in sell_info.items():
            if k in ATTR_SKIP_KEYS:
                continue
            name, value = clean_text(k), clean_text(v)
            if name and value and name not in attrs:
                attrs[name] = value
        if attrs:
            out["attributes"] = attrs

    begin = _extract_json_value(html, "beginAmount")
    if begin is not None:
        try:
            out["moq"] = int(float(str(begin)))
        except ValueError:
            pass

    # 商品属性 / 包装信息（v0.2.5）：都在页面 HTML 的独立模块里，接口 JSON 里没有
    attr_table = extract_attr_module_from_html(html)
    if attr_table["highlights"] or attr_table["items"]:
        out["attr_table"] = attr_table
    packaging = extract_pack_module_from_html(html)
    if packaging["headers"] or packaging["rows"]:
        out["packaging"] = packaging
    return out


def _parse_selector_data(biz: dict) -> dict:
    """从 SKU 容器提取主图 / 店铺 / 属性 / 起订量 / 运费。

    容器外壳名随页面版本变化（skuSelectorBizModel / skuModel…），
    字段位置也随之不同，因此用「按键名深搜」而非固定路径取值。
    """
    out: dict = {}
    model = biz.get("skuSelectorModel") or {}
    trade = model.get("tradeModel") or {}

    # 主图：mainImageList（可能在容器根上，也可能在 skuSelectorModel 里）
    imgs: list[str] = []
    raw_list = find_first(biz, ("mainImageList",)) or []
    if isinstance(raw_list, list):
        for item in raw_list:
            if isinstance(item, dict):
                u = normalize_url(item.get("fullPathImageURI")
                                  or item.get("imageURI") or "")
                if is_image_url(u) and u not in imgs:
                    imgs.append(u)
    if imgs:
        out["main_images"] = imgs

    seller = find_first(biz, ("sellerLoginId", "shopName", "storeName"))
    seller = clean_text(seller) if isinstance(seller, str) else None
    if seller:
        out["shop_name"] = seller
    supplier_id = find_first(biz, ("sellerUserId", "memberId", "supplierId"))
    if supplier_id:
        out["supplier_id"] = str(supplier_id)

    # 运费：freightInfo.totalCost（各版本 freightInfo 位置不同，深搜）
    freight = find_first(biz, ("freightInfo",))
    if isinstance(freight, dict):
        total_cost = freight.get("totalCost")
        if total_cost is not None:
            cents = parse_price_to_cents(total_cost)
            if cents is not None:
                out["shipping_fee_cents"] = cents

    sell_info = find_first(biz, ("offerIDatacenterSellInfo",))
    if isinstance(sell_info, dict):
        attrs: dict = {}
        for k, v in sell_info.items():
            if k in ATTR_SKIP_KEYS:
                continue
            name, value = clean_text(k), clean_text(v)
            if name and value and name not in attrs:
                attrs[name] = value
        if attrs:
            out["attributes"] = attrs

    begin = find_first(biz, ("beginAmount",))
    if begin is not None:
        try:
            out["moq"] = int(str(begin))
        except ValueError:
            pass
    return out


# ---------- 主入口 ----------

def parse_product(raw: dict, url: str) -> ScrapedProduct:
    """raw = {"responses": [...], "globals": {...}, "dom": {...},
    "html": 页面HTML(可选), "document_title": <title>文本(可选)}。"""
    blobs: list[Any] = list(raw.get("responses") or [])
    globals_data = raw.get("globals") or {}
    if isinstance(globals_data, dict) and globals_data:
        blobs.append(globals_data)
    dom = raw.get("dom") or {}
    html = raw.get("html") or ""

    # 新版页面（2026-09）数据在内联 <script> JSON 中，与 XHR 同等参与解析
    embedded = extract_embedded_json(html)
    if embedded:
        blobs.extend(embedded)

    offer_id = extract_offer_id(url) or _first_str(
        {"blobs": blobs}, ("offerId", "offer_id"))
    if not offer_id:
        raise ScrapeError("invalid_url", "无法从链接中识别 1688 商品 ID")

    # 结构化 SKU 选择器数据（最可靠的一手来源）
    biz = _extract_sku_selector(raw)
    if biz is None:
        # XHR 未捕获（Firecrawl 通道）或外壳名变化：先按平衡括号从 HTML 精确取，
        # 再退化为内嵌 JSON / globals 深度搜索
        biz = extract_sku_container_from_html(html) \
            or _find_sku_container(embedded) or _find_sku_container(globals_data) \
            or _find_sku_container(blobs)
    sel = _parse_selector_data(biz) if biz else {}
    # 补齐 SKU 容器外的字段（新版页面主图/运费等在容器同级，容器内搜不到）
    if html:
        for k, v in parse_selector_fields_from_html(html).items():
            sel.setdefault(k, v)

    # 标题：document <title> > 内嵌 JSON offerTitle/subject > XHR currentOffer.title
    # > DOM（DOM 选择器易命中店铺模块杂值，仅兜底）> 深度搜索
    title = extract_document_title(html) \
        or extract_html_title(html) \
        or _extract_title_from_blobs(raw) \
        or clean_text(dom.get("title")) \
        or _first_str(blobs, SUBJECT_KEYS)
    if not title:
        raise ScrapeError("parse_failed", "无法解析商品标题，页面结构可能已变化")

    # 入库闸门：1688 商品标题不该是纯英文（风控全球版机翻页 / 跨境英文标题）
    if "1688.com" in (url or "") and is_english_only(title):
        risk = find_risk_markers(html)
        if risk:
            raise ScrapeError(
                "global_english_page",
                "1688 命中风控，返回的是机翻英文全球版页面"
                f"（标题：{title[:40]}…），已拒绝入库。"
                "请在采集浏览器弹出的窗口中完成人机验证后重新采集",
                raw=raw)
        raise ScrapeError(
            "english_title",
            f"该 1688 商品标题是纯英文（{title[:40]}…），国内商品文案需要中文，"
            "已拒绝入库；如需铺货请在商品库手动填写中文标题",
            raw=raw)

    # 主图：结构化 mainImageList > DOM > 深度搜索（保持原始顺序，PRD #18）
    main_images: list[str] = list(sel.get("main_images") or [])
    if not main_images:
        for u in dom.get("main_images") or []:
            u = normalize_url(u)
            if is_image_url(u) and u not in main_images:
                main_images.append(u)
    if not main_images:
        main_images = _collect_image_urls(blobs, limit=20)

    # SKU：采购价只认商品页每个规格行右侧显示的价格。
    skus: list[ScrapedSku] = _parse_skus_from_selector(biz) if biz else []
    _, _, product_tiers = parse_tier_prices(blobs)
    range_tiers = extract_range_ladder_from_html(html)
    if not skus:
        skus = _parse_sku_map(blobs)
    if not skus:
        skus = [ScrapedSku(
            source_sku_id=f"{offer_id}-default",
            spec=[],
            price_cents=None,
            price_certain=False,
            stock=None,
        )]
    else:
        for s in skus:
            if not s.tier_prices:
                s.tier_prices = range_tiers or product_tiers
            # XHR 和阶梯价只留作诊断/阶梯展示，绝不作为采购价写入。
            s.price_cents = None
            s.price_certain = False
        observed: dict[str, set[int]] = {}
        browser_rows = raw.get("sku_row_prices")
        rows = extract_selector_row_prices(html) + (
            browser_rows if isinstance(browser_rows, list) else [])
        for row in rows:
            if not isinstance(row, dict):
                continue
            labels = [clean_text(x) for x in row.get("labels") or []]
            price = row.get("price_cents")
            if not labels or not isinstance(price, int):
                continue
            label_set = set(labels)
            hits = [s for s in skus
                    if len(labels) == len(s.spec)
                    and label_set == {clean_text(i.get("value", "")) for i in s.spec}]
            if len(hits) == 1:
                observed.setdefault(hits[0].source_sku_id, set()).add(price)
        for s in skus:
            prices = observed.get(s.source_sku_id, set())
            if len(prices) == 1:
                s.price_cents = next(iter(prices))
                s.price_certain = True

    # 供应商（允许为空，PRD #35）
    shop = ScrapedShop(
        supplier_id=sel.get("supplier_id") or _first_str(blobs, SUPPLIER_ID_KEYS),
        company_name=_first_str(blobs, COMPANY_KEYS),
        shop_id=_first_str(blobs, SHOP_ID_KEYS),
        shop_name=sel.get("shop_name") or _first_str(blobs, SHOP_NAME_KEYS),
        shop_url=dom.get("shop_url"),
    )

    attributes: dict = dict(sel.get("attributes") or {})
    for item in dom.get("attributes") or []:
        name, value = clean_text(item.get("name")), clean_text(item.get("value"))
        if name and value and name not in attributes:
            attributes[name] = value

    detail_images: list[str] = []
    for u in dom.get("detail_images") or []:
        u = normalize_url(u)
        if is_image_url(u) and u not in detail_images:
            detail_images.append(u)

    # 视频地址：优先结构化字段 videoUrl，其次全局搜 .mp4（淘宝云视频域名）
    video_url = _first_str(blobs, ("videoUrl", "video_url", "mainVideoUrl"))
    if not video_url:
        import re as _re
        m = _re.search(
            r'(https?://[^"\\\s<>]+?\.mp4[^"\\\s<>]*)', json.dumps(raw, ensure_ascii=False))
        if m:
            video_url = m.group(1)

    sales_text, sales_count = parse_sales(blobs, html, skus)

    return ScrapedProduct(
        source_product_id=offer_id,
        url=url,
        title=title,
        description=dom.get("description"),
        attributes=attributes,
        attr_table=sel.get("attr_table") or {},
        packaging=sel.get("packaging") or {},
        main_images=main_images,
        detail_images=detail_images,
        skus=skus,
        shop=shop,
        weight=dom.get("weight"),
        moq=sel.get("moq") or dom.get("moq"),
        product_status=dom.get("product_status"),
        shipping_fee_cents=sel.get("shipping_fee_cents"),
        video_url=video_url,
        sales_text=sales_text,
        sales_count=sales_count,
    )


def _collect_image_urls(obj: Any, limit: int = 20) -> list[str]:
    """按出现顺序收集图片 URL（跳过 SKU 子树，避免混入规格图）。"""
    urls: list[str] = []

    def _walk_collect(o: Any):
        if len(urls) >= limit:
            return
        if isinstance(o, str):
            u = normalize_url(o)
            if is_image_url(u) and u not in urls:
                urls.append(u)
        elif isinstance(o, dict):
            for k, v in o.items():
                if k in SKU_MAP_KEYS:
                    continue
                _walk_collect(v)
        elif isinstance(o, list):
            for v in o:
                _walk_collect(v)

    _walk_collect(obj)
    return urls


def find_detail_url(raw: dict) -> Optional[str]:
    v = find_first(raw.get("globals"), ("detailUrl", "descUrl", "detailDomain"))
    return normalize_url(v) if isinstance(v, str) else None
