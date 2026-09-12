"""eBay 商品采集（2026-09 基于 ebay.com 真实 listing 采样核对）。

数据锚点（采样自 diag_ebay_item.html）：
- 标题：ld+json Product.name / h1.x-item-title__mainTitle
- 价格：ld+json Product.offers.price（USD）
- 销量：id="qtyAvailability" 容器内 "23 sold"；库存 "2 available"
- 图片：i.ebayimg.com/images/g/{id}/s-l1600（同一 g/ID 保留最大尺寸）
- 详情描述：itm.ebaydesc.com/itmdesc/{id} iframe，单独请求
"""
import asyncio
import json
import re
from typing import Optional

import httpx

from app.logging_setup import init_logging
from app.scrapers.alibaba1688.models import ScrapedProduct, ScrapedShop
from app.scrapers.common import parse_sales_count

logger = init_logging()

ITEM_ID_RE = re.compile(r"/itm/(\d{6,})")
DESC_IFRAME_RE = re.compile(r"(https://itm\.ebaydesc\.com/itmdesc/\d+[^\"'\s>]*)")
EBAY_IMG_RE = re.compile(
    r"(https://i\.ebayimg\.com/images/g/([A-Za-z0-9~_-]+)/s-l(\d+)\.(?:jpg|webp|png))", re.I)
AVAILABLE_RE = re.compile(r"([\d,]+)\s+available", re.I)
SOLD_RE = re.compile(r"([\d,]+\+?)\s+sold", re.I)


class ScrapeError(Exception):
    def __init__(self, code: str, message: str, raw: Optional[dict] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.raw = raw


class HumanVerificationRequired(Exception):
    """eBay 要求人工验证（回退通道触发）。"""


def extract_item_id(url: str) -> Optional[str]:
    m = ITEM_ID_RE.search(url or "")
    return m.group(1) if m else None


def _parse_ldjson_product(html: str) -> dict:
    """提取 ld+json 中 @type=Product 的对象（标题/价格最可靠来源）。"""
    for m in re.finditer(
            r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
            html, re.S):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        candidates = data if isinstance(data, list) else [data]
        for d in candidates:
            if isinstance(d, dict) and d.get("@type") == "Product":
                return d
    return {}


def _parse_static_html(html: str, url: str, item_id: str) -> Optional[ScrapedProduct]:
    """从渲染后的完整 HTML 解析商品（纯函数，可测试）。"""
    ld = _parse_ldjson_product(html)

    # 标题：h1 主标题 > ld+json
    title = None
    m = re.search(r'x-item-title__mainTitle"[^>]*>\s*(?:<[^>]+>\s*)*<span[^>]*>'
                  r'([^<]{3,300})', html)
    if m:
        title = m.group(1).strip()
    if not title:
        title = (ld.get("name") or "").strip()
    if not title:
        return None

    # 价格（USD）：ld+json offers.price > x-price-primary 文本
    price_cents = None
    offers = ld.get("offers") or {}
    if isinstance(offers, dict) and offers.get("price") is not None:
        try:
            price_cents = round(float(offers["price"]) * 100)
        except (TypeError, ValueError):
            price_cents = None
    if price_cents is None:
        m = re.search(r'x-price-primary[^>]*>(?:.{0,300}?)US\s*\$([\d.,]+)',
                      html, re.S)
        if m:
            try:
                price_cents = round(float(m.group(1).replace(",", "")) * 100)
            except ValueError:
                price_cents = None

    # 主图：i.ebayimg.com images/g/{id}/s-l1600，同 ID 保留最大尺寸
    best: dict[str, tuple[int, str]] = {}
    for full, img_id, size in EBAY_IMG_RE.findall(html):
        size_n = int(size)
        cur = best.get(img_id)
        if cur is None or size_n > cur[0]:
            best[img_id] = (size_n, full)
    main_images: list[str] = []
    for img_id, (_size, full) in best.items():
        u = re.sub(r"/s-l\d+\.(?:jpg|webp|png)$", "/s-l1600.jpg", full, flags=re.I)
        if u not in main_images:
            main_images.append(u)

    # 库存 / 销量（qtyAvailability 容器优先，避免匹配到推荐位数字）
    stock = None
    qty_seg = ""
    i = html.find("qtyAvailability")
    if i >= 0:
        qty_seg = html[max(0, i - 200): i + 1200]
    m = AVAILABLE_RE.search(qty_seg) or AVAILABLE_RE.search(html)
    if m:
        try:
            stock = int(m.group(1).replace(",", ""))
        except ValueError:
            stock = None
    sales_text = sales_count = None
    m = SOLD_RE.search(qty_seg) or SOLD_RE.search(html[:200000])
    if m:
        sales_text = f"已售 {m.group(1)}"
        sales_count = parse_sales_count(m.group(1))

    # 属性（About this item 的 item specifics）
    attributes: dict[str, str] = {}
    seg_i = html.find('x-item-about-this-item')
    if seg_i < 0:
        seg_i = html.find("About this item")
    if seg_i >= 0:
        seg = html[seg_i: seg_i + 60000]
        for dm in re.finditer(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", seg, re.S):
            k = re.sub(r"<[^>]+>", "", dm.group(1)).strip()
            v = re.sub(r"<[^>]+>", "", dm.group(2)).strip()
            if k and v and k not in attributes and len(k) < 50:
                attributes[k] = v[:200]

    # 卖家（描述 iframe URL 的 seller 参数最干净）
    shop = ScrapedShop(company_name="eBay")
    m = re.search(r"itm\.ebaydesc\.com/itmdesc/\d+[^\"']*?[?&]seller=([A-Za-z0-9_.-]+)", html)
    if m:
        shop.shop_name = m.group(1)
        shop.source_supplier_id = m.group(1)

    return ScrapedProduct(
        source_product_id=item_id,
        url=url,
        title=title,
        description=None,
        attributes=attributes,
        main_images=main_images,
        detail_images=[],
        # eBay 无"规格图"概念：单 SKU 商品用首张主图作为规格图
        skus=[_single_sku(item_id, price_cents, stock,
                          main_images[0] if main_images else None)],
        shop=shop,
        moq=1,
        shipping_fee_cents=0,
        sales_text=sales_text,
        sales_count=sales_count,
    )


def _single_sku(item_id: str, price_cents: Optional[int], stock: Optional[int],
                image_url: Optional[str] = None):
    from app.scrapers.alibaba1688.models import ScrapedSku
    return ScrapedSku(source_sku_id=item_id, spec=[],
                      price_cents=price_cents,
                      price_certain=price_cents is not None,
                      stock=stock,
                      image_url=image_url)


async def _fetch_detail_images(desc_url: str) -> list[str]:
    """请求描述 iframe HTML，提取详情图。"""
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            resp = await client.get(desc_url)
            html = resp.text
        urls = re.findall(
            r'(?:src|data-src)=["\'](https?://i\.ebayimg\.com/[^"\']+\.(?:jpg|jpeg|png|webp))',
            html, re.I)
        return list(dict.fromkeys(urls))
    except Exception as e:  # noqa: BLE001
        logger.warning("eBay 描述获取失败：%s", e)
        return []


async def scrape_product_firecrawl(url: str, item_id: str):
    from app.scrapers.firecrawl_client import fetch_raw_html
    html = await fetch_raw_html(url, scroll=False)
    if not html:
        return None
    product = _parse_static_html(html, url, item_id)
    if product is None:
        return None
    m = DESC_IFRAME_RE.search(html)
    if m:
        product.detail_images = await _fetch_detail_images(m.group(1))
    return product, {"url": url, "html": html}


async def _extract_local(page, url: str, item_id: str):
    """本地 Playwright 回退通道（渲染后取 HTML 走同一解析器）。"""
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await asyncio.sleep(3)
    content = await page.content()
    if "Pardon our interruption" in content or "captcha" in content.lower():
        raise HumanVerificationRequired("eBay 需要人工验证")
    product = _parse_static_html(content, url, item_id)
    if product is None:
        raise ScrapeError("parse_failed", "未能解析 eBay 商品数据")
    m = DESC_IFRAME_RE.search(content)
    if m:
        product.detail_images = await _fetch_detail_images(m.group(1))
    return product, {"url": url, "html": content}


async def scrape_product(url: str) -> tuple[ScrapedProduct, dict]:
    """eBay 采集入口：Firecrawl 主通道 → 本地 Playwright 回退。"""
    item_id = extract_item_id(url)
    if not item_id:
        raise ScrapeError("invalid_url", "无法从链接中识别 eBay 商品 ID（需要 /itm/xxx 格式）")

    from app.scrapers.firecrawl_client import is_configured
    last_error: Exception | None = None
    if is_configured():
        try:
            result = await scrape_product_firecrawl(url, item_id)
            if result is not None:
                return result
            last_error = ScrapeError("firecrawl_empty", "Firecrawl 未返回页面内容")
        except Exception as e:  # noqa: BLE001
            last_error = e
            logger.warning("eBay Firecrawl 通道失败：%s", e)

    try:
        from app.scrapers.ebay import browser
        context = await browser.get_context()
        page = await context.new_page()
        try:
            return await _extract_local(page, url, item_id)
        finally:
            try:
                await page.close()
            except Exception:
                pass
    except HumanVerificationRequired:
        raise  # 交由上层人工接管流程处理
    except Exception as e:  # noqa: BLE001
        if last_error:
            raise ScrapeError("scrape_error", f"eBay 采集失败：{last_error}") from e
        raise
