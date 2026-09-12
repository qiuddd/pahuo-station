"""1688 数据解析（纯函数，可用 fixture 测试，PRD #138）。

解析优先级（PRD #45）：
1. 页面结构化 JSON（页面全局变量 / XHR 响应）
2. DOM 提取结果（由 scraper 传入 raw["dom"]）
"""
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


class ScrapeError(Exception):
    """code + 用户可读信息（PRD #135）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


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
    return (url or "").split("@")[0].strip()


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
    if not best:
        return None, False, []
    one_unit = next((t for t in best if t["min_qty"] is not None and t["min_qty"] <= 1), None)
    if one_unit:
        return one_unit["unit_price_cents"], True, best
    if len(best) == 1:
        return best[0]["unit_price_cents"], True, best
    # 存在多个阶梯但无 1 件价 → 成本价格待确认（PRD #29）
    return None, False, best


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


def _build_prop_image_map(biz: dict) -> dict[str, str]:
    """skuProps[].value[]: {name, imageUrl} → 规格名 → 规格图 URL。"""
    mapping: dict[str, str] = {}
    for prop in biz.get("skuProps") or []:
        if not isinstance(prop, dict):
            continue
        for v in prop.get("value") or []:
            if not isinstance(v, dict):
                continue
            name = clean_text(v.get("name"))
            img = v.get("imageUrl")
            if name and isinstance(img, str):
                u = normalize_url(img)
                if is_image_url(u):
                    mapping[name] = u
    return mapping


def _parse_skus_from_selector(biz: dict) -> list[ScrapedSku]:
    """skuInfoMap：key=规格文本，value 含 skuId/price/canBookCount/specAttrs。"""
    sku_map = biz.get("skuInfoMap") or biz.get("originalSkuInfoMap") or {}
    if not isinstance(sku_map, dict) or not sku_map:
        return []
    props = biz.get("skuProps") or []
    prop_name = None
    if isinstance(props, list) and props and isinstance(props[0], dict):
        prop_name = clean_text(props[0].get("prop")) or "规格"
    prop_images = _build_prop_image_map(biz)

    skus: list[ScrapedSku] = []
    for spec_text, entry in sku_map.items():
        if not isinstance(entry, dict):
            continue
        sku_id = entry.get("skuId")
        if sku_id is None:
            continue
        value = clean_text(entry.get("specAttrs")) or clean_text(spec_text)
        spec = [{"name": prop_name, "value": value}] if value else []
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
        image = prop_images.get(value or "")
        skus.append(ScrapedSku(
            source_sku_id=str(sku_id),
            spec=spec,
            price_cents=price,
            price_certain=price is not None,
            stock=stock,
            image_url=image,
            tier_prices=[],
        ))
    return skus


def _parse_selector_data(biz: dict) -> dict:
    """从 skuSelectorBizModel 提取主图 / 店铺 / 属性 / 起订量。"""
    out: dict = {}
    model = biz.get("skuSelectorModel") or {}
    trade = model.get("tradeModel") or {}

    imgs: list[str] = []
    for item in model.get("mainImageList") or []:
        if isinstance(item, dict):
            u = normalize_url(item.get("fullPathImageURI") or "")
            if is_image_url(u) and u not in imgs:
                imgs.append(u)
    if imgs:
        out["main_images"] = imgs

    seller = clean_text(model.get("sellerLoginId"))
    if seller:
        out["shop_name"] = seller
    freight = model.get("freightInfo") or {}
    seller_uid = freight.get("sellerUserId")
    if seller_uid:
        out["supplier_id"] = str(seller_uid)
    total_cost = freight.get("totalCost")
    if total_cost is not None:
        cents = parse_price_to_cents(total_cost)
        if cents is not None:
            out["shipping_fee_cents"] = cents

    sell_info = trade.get("offerIDatacenterSellInfo") or {}
    attrs: dict = {}
    for k, v in sell_info.items():
        if k in ATTR_SKIP_KEYS:
            continue
        name, value = clean_text(k), clean_text(v)
        if name and value and name not in attrs:
            attrs[name] = value
    if attrs:
        out["attributes"] = attrs

    begin = trade.get("beginAmount")
    if begin is not None:
        try:
            out["moq"] = int(str(begin))
        except ValueError:
            pass
    return out


# ---------- 主入口 ----------

def parse_product(raw: dict, url: str) -> ScrapedProduct:
    """raw = {"responses": [...], "globals": {...}, "dom": {...}}。"""
    blobs: list[Any] = list(raw.get("responses") or [])
    globals_data = raw.get("globals") or {}
    if isinstance(globals_data, dict) and globals_data:
        blobs.append(globals_data)
    dom = raw.get("dom") or {}

    offer_id = extract_offer_id(url) or _first_str(
        {"blobs": blobs}, ("offerId", "offer_id"))
    if not offer_id:
        raise ScrapeError("invalid_url", "无法从链接中识别 1688 商品 ID")

    # 结构化 SKU 选择器数据（最可靠的一手来源）
    biz = _extract_sku_selector(raw)
    sel = _parse_selector_data(biz) if biz else {}

    # 标题：结构化 API > DOM（DOM 易抓到公司名）> 深度搜索
    title = _extract_title_from_blobs(raw) or clean_text(dom.get("title")) \
        or _first_str(blobs, SUBJECT_KEYS)
    if not title:
        raise ScrapeError("parse_failed", "无法解析商品标题，页面结构可能已变化")

    # 主图：结构化 mainImageList > DOM > 深度搜索（保持原始顺序，PRD #18）
    main_images: list[str] = list(sel.get("main_images") or [])
    if not main_images:
        for u in dom.get("main_images") or []:
            u = normalize_url(u)
            if is_image_url(u) and u not in main_images:
                main_images.append(u)
    if not main_images:
        main_images = _collect_image_urls(blobs, limit=20)

    # SKU
    skus: list[ScrapedSku] = _parse_skus_from_selector(biz) if biz else []
    product_price, product_certain, product_tiers = parse_tier_prices(blobs)
    if not skus:
        skus = _parse_sku_map(blobs)
    if not skus:
        skus = [ScrapedSku(
            source_sku_id=f"{offer_id}-default",
            spec=[],
            price_cents=product_price,
            price_certain=product_certain,
            stock=None,
        )]
    else:
        for s in skus:
            if s.price_cents is None and s.price_certain:
                s.price_cents = product_price
                s.price_certain = product_certain
            elif not s.tier_prices:
                s.price_certain = s.price_certain or product_certain
            if not s.tier_prices:
                s.tier_prices = product_tiers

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

    return ScrapedProduct(
        source_product_id=offer_id,
        url=url,
        title=title,
        description=dom.get("description"),
        attributes=attributes,
        main_images=main_images,
        detail_images=detail_images,
        skus=skus,
        shop=shop,
        weight=dom.get("weight"),
        moq=sel.get("moq") or dom.get("moq"),
        product_status=dom.get("product_status"),
        shipping_fee_cents=sel.get("shipping_fee_cents"),
        video_url=video_url,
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
