"""亚马逊商品采集：SSR 页面 + DOM 解析 → ScrapedProduct（价格保留原始 USD，入库时统一换算）。"""
import asyncio
import json
import re
from typing import Optional

from app.logging_setup import init_logging
from app.scrapers.alibaba1688.models import ScrapedProduct, ScrapedShop, ScrapedSku
from app.scrapers.amazon import browser

logger = init_logging()


class HumanVerificationRequired(Exception):
    """亚马逊 captcha / 机器人检查，需要人工接管。"""


class ScrapeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", re.I)
PRICE_RE = re.compile(r"\$?([\d,]+\.?\d*)")


def extract_asin(url: str) -> Optional[str]:
    m = ASIN_RE.search(url or "")
    if m:
        return m.group(1).upper()
    m = re.search(r"\b([A-Z0-9]{10})\b", url or "")
    return m.group(1).upper() if m else None


def _price_to_cents_usd(text: str) -> Optional[int]:
    m = PRICE_RE.search(text or "")
    if not m:
        return None
    try:
        return round(float(m.group(1).replace(",", "")) * 100)
    except ValueError:
        return None


# 亚马逊缩略图尺寸标记 → 高清标记（_AC_US40_ 是 40px 缩略图）
# ._AC_US40_. / ._AC_. （colorImages 变体图为无尺寸标记的中图）都升级为 SL1500
_THUMB_SIZE_RE = re.compile(r"\._AC_[A-Z0-9_,]*_?\.")


def _upgrade_image_url(url: str) -> str:
    """把缩略图 URL 升级为高清（._AC_US40_. → ._AC_SL1500_.）。"""
    if not url:
        return url
    return _THUMB_SIZE_RE.sub("._AC_SL1500_.", url, count=1)


# 亚马逊变体维度名 → 中文友好名（不同类目维度不同：衣服=颜色+尺码，玩具=款式…）
_DIMENSION_NAME_MAP = {
    "color_name": "颜色", "colour_name": "颜色",
    "size_name": "尺码",
    "style_name": "款式",
    "pattern_name": "图案",
    "material_name": "材质",
    "capacity_name": "容量",
    "flavor_name": "口味",
    "scent_name": "香味",
    "configuration_name": "配置",
    "item_package_quantity": "数量",
}


def _friendly_dim_name(key: str) -> str:
    if key in _DIMENSION_NAME_MAP:
        return _DIMENSION_NAME_MAP[key]
    return key[:-5] if key.endswith("_name") and len(key) > 5 else key


def _balanced_brace(s: str, start: int) -> Optional[str]:
    """从 start（指向 {）做括号平衡扫描（跳过字符串内的括号），返回 {...} 子串。"""
    depth = 0
    in_str = False
    esc = False
    quote = ""
    for i in range(start, min(len(s), start + 200000)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == quote:
                in_str = False
        elif c in "\"'":
            in_str = True
            quote = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:i + 1]
    return None


def _extract_json_block(html: str, key: str) -> Optional[dict]:
    """从 HTML 提取 key 对应的 {...} 块，兼容双引号 JSON / 单引号 JS 对象。"""
    for pat in (f'"{key}"', f"'{key}'"):
        for m in re.finditer(re.escape(pat) + r"\s*:\s*", html):
            raw = _balanced_brace(html, m.end())
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                try:  # 单引号 JS 对象粗略转换
                    obj = json.loads(raw.replace("'", '"'))
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    continue
    return None


def _variant_image_map(html: str) -> dict[str, str]:
    """colorImages JSON：变体名 → 该变体的图片 URL（升级为高清）。

    2026-09 采样核对：键为维度值空格拼接（如 "Brown 17x13.1x32"），
    条目形如 {"large": ".../I/xxx._AC_.jpg", "thumb": ...}。
    匹配不到时由调用方做包含匹配兜底。
    """
    blob = _extract_json_block(html, "colorImages")
    if not blob:
        return {}
    out: dict[str, str] = {}
    for name, entries in blob.items():
        if not isinstance(entries, list) or not entries:
            continue
        first = entries[0]
        if not isinstance(first, dict):
            continue
        url = first.get("large") or first.get("thumb") or first.get("main")
        if isinstance(url, str) and url.startswith("http"):
            out[name.strip().lower()] = _upgrade_image_url(url)
    return out


def _build_skus_from_html(html: str, asin: str,
                          price_cents: Optional[int]) -> list["ScrapedSku"]:
    """通用变体规格解析：适配任意维度组合（颜色/尺码/款式/图案…）。

    - variationValues: {dim_key: [值列表]}（维度名→可选值）
    - dimensionValuesDisplayData: {子ASIN: [值组合]}（值顺序与维度顺序不保证一致，
      通过「值匹配」归位维度名，而非依赖顺序）
    - colorImages: 变体名 → 变体图（维度值空格拼接匹配，失败退化为首维度值/包含匹配）
    - URL 中 ASIN 排第一并携带当前页价格，其余变体价格留空待人工/后续补抓
    """
    variation_values = _extract_json_block(html, "variationValues") or {}
    display_data = _extract_json_block(html, "dimensionValuesDisplayData") or {}
    image_map = _variant_image_map(html)

    # 值 → 维度名（setdefault 保证首个维度优先，避免重复值归错）
    value_to_dim: dict[str, str] = {}
    for dim_key, values in variation_values.items():
        for v in values or []:
            value_to_dim.setdefault(str(v), str(dim_key))

    skus: list[ScrapedSku] = []
    for v_asin, values in sorted(display_data.items(),
                                 key=lambda kv: (kv[0] != asin, kv[0])):
        spec = []
        for v in values or []:
            dim_key = value_to_dim.get(str(v))
            spec.append({"name": _friendly_dim_name(dim_key) if dim_key else "规格",
                         "value": str(v)})
        # 变体图：全维度值拼接 → 首维度值 → 互相包含
        joined = " ".join(str(v) for v in values or []).strip().lower()
        first_val = str(values[0]).strip().lower() if values else ""
        img = image_map.get(joined) or image_map.get(first_val)
        if img is None and joined:
            for k, u in image_map.items():
                if joined in k or k in joined:
                    img = u
                    break
        skus.append(ScrapedSku(
            source_sku_id=str(v_asin),
            spec=spec,
            price_cents=price_cents if v_asin == asin else None,
            price_certain=bool(v_asin == asin and price_cents),
            stock=None,
            image_url=img,
        ))
    if not skus:
        skus = [ScrapedSku(source_sku_id=f"{asin}-default", spec=[],
                           price_cents=price_cents,
                           price_certain=price_cents is not None, stock=None)]
    return skus


# ---------- Firecrawl 优先通道（云端渲染，静态 HTML 解析） ----------

_TAG_RE = re.compile(r"<[^>]+>")
_MEDIA_IMG_RE = re.compile(
    r'(https://m\.media-amazon\.com/images/I/([A-Za-z0-9]+)\._([A-Z0-9_,]+)_\.(?:jpg|png|webp))')


def _strip_tags(s: str) -> str:
    return _TAG_RE.sub("", s).replace("&nbsp;", " ").strip()


_AMAZON_BOUGHT_RE = re.compile(
    r"([\d.,]+\s*[Kk]?\+?)\s*bought\s+in\s+past\s+month", re.I)
_AMAZON_RATINGS_RE = re.compile(
    r"([\d.,]+)\s+(?:global\s+)?ratings", re.I)


def _extract_sales(html: str) -> tuple[Optional[str], Optional[int]]:
    """销量提取：'XK+ bought in past month'（月售）优先，其次评分人数。"""
    from app.scrapers.common import parse_sales_count
    if not html:
        return None, None
    m = _AMAZON_BOUGHT_RE.search(html)
    if m:
        n = m.group(1).strip().rstrip("+")
        return f"月售 {m.group(1).strip()}", parse_sales_count(n)
    m = _AMAZON_RATINGS_RE.search(html)
    if m:
        n = m.group(1).replace(",", "")
        return f"评分 {m.group(1)}", parse_sales_count(n)
    return None, None


def _pick_video_url(html: str) -> Optional[str]:
    """从页面 HTML 里挑真实商品视频 mp4。

    - HTML 属性内的引号是 &quot; 实体，字符类必须排除 &，否则会匹配穿过
      属性边界拼出 `...vtt&quot;,&quot;...mp4` 这种垃圾 URL
    - closedCaptions/.vtt 是字幕资源、/r/THUMBNAIL 是视频封面帧，排除
    - 优先 productVideoOptimized.mp4（真实商品视频）
    """
    candidates: list[str] = []
    for mm in re.finditer(
            r'(https://m\.media-amazon\.com/[^"\'\s<>&]+\.mp4)', html):
        u = mm.group(1)
        if u not in candidates:
            candidates.append(u)
    return next(
        (u for u in candidates if u.endswith("productVideoOptimized.mp4")),
        None) or next(
        (u for u in candidates
         if "closedCaptions" not in u and "/r/THUMBNAIL" not in u),
        None)


def _parse_static_html(html: str, url: str, asin: str) -> Optional[ScrapedProduct]:
    """从 Firecrawl 渲染后的完整 HTML 解析商品全量数据（纯函数，可测试）。"""
    # 标题
    m = re.search(r'id="productTitle"[^>]*>\s*([^<]+)', html)
    title = m.group(1).strip() if m else ""
    if not title:
        return None

    # 价格：内嵌 priceAmount JSON 兜底 corePrice 区块 .a-offscreen
    price_cents = None
    m = re.search(r'"priceAmount"\s*:\s*([\d.]+)', html)
    if m:
        price_cents = round(float(m.group(1)) * 100)
    if price_cents is None:
        i = html.find('id="corePriceDisplay')
        if i < 0:
            i = html.find('id="corePrice')
        if i >= 0:
            seg = html[i:i + 6000]
            m2 = PRICE_RE.search(seg or "")
            if m2:
                try:
                    price_cents = round(float(m2.group(1).replace(",", "")) * 100)
                except ValueError:
                    price_cents = None

    # 主图：colorImages initial 的 hiRes（本身就是 SL1500 高清）
    main_images: list[str] = []
    ci = html.find("colorImages")
    if ci >= 0:
        seg = html[ci:ci + 20000]
        for mm in re.finditer(r'"hiRes"\s*:\s*"(https://[^"]+)"', seg):
            u = mm.group(1)
            if u not in main_images:
                main_images.append(u)
        if not main_images:
            mm = re.search(r'data-old-hires="([^"]+)"', html)
            if mm and mm.group(1).startswith("http"):
                main_images.append(mm.group(1))

    # 变体规格（复用通用解析）
    try:
        skus = _build_skus_from_html(html, asin, price_cents)
    except Exception as e:  # noqa: BLE001
        logger.warning("Firecrawl 变体解析失败：%s", e)
        skus = []
    if not skus:
        skus = [ScrapedSku(source_sku_id=f"{asin}-default", spec=[],
                           price_cents=price_cents,
                           price_certain=price_cents is not None, stock=None)]

    # 详情图：A+ 区段（两种 URL 形态：aplus-media-library UUID / images/I 大图）
    main_ids = {u.split("/I/")[1].split(".")[0] for u in main_images if "/I/" in u}
    detail_images: list[str] = []
    seen_ids: set[str] = set()
    for marker in ('id="aplus_feature_div"', 'id="aplus"'):
        i = html.find(marker)
        if i >= 0:
            seg = html[i:i + 400000]
            # A+ 专用图库（UUID 路径）。必须连扩展名一起捕获：
            # 尺寸后缀 `.__CR0,0,1464,600_PT0_SX1464_V1___.jpg` 里的点不在
            # [A-Za-z0-9_,] 内，漏掉 .jpg 会 404
            for mm in re.finditer(
                    r'(https://m\.media-amazon\.com/images/S/aplus-media-library-service-media/'
                    r'[a-f0-9-]{30,}\.[A-Za-z0-9_,]+\.(?:jpg|jpeg|png|webp|gif))',
                    seg):
                u = mm.group(1)
                if u not in detail_images:
                    detail_images.append(u)
            # 兼容 /images/I/ 形态的大尺寸图（SL1000+，去重、排除主图）
            for mm in _MEDIA_IMG_RE.finditer(seg):
                full, img_id, marker_txt = mm.group(1), mm.group(2), mm.group(3)
                if img_id in main_ids or img_id in seen_ids:
                    continue
                if not re.search(r"SL\d{4}", marker_txt):  # 仅保留大图
                    continue
                seen_ids.add(img_id)
                detail_images.append(full)
            if detail_images:
                break

    # 视频：真实商品视频 mp4（排除字幕/封面帧，见 _pick_video_url）
    video_url = _pick_video_url(html)

    # 产品参数表（productOverview / techSpec）
    attributes: dict[str, str] = {}
    for marker in ('id="productOverview_feature_div"', 'id="productDetails_techSpec_section_1"'):
        i = html.find(marker)
        if i < 0:
            continue
        seg = html[i:i + 60000]
        for tr in re.finditer(r"<tr[^>]*>(.*?)</tr>", seg, re.S):
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr.group(1), re.S)
            if len(cells) >= 2:
                k, v = _strip_tags(cells[0]), _strip_tags(cells[1])
                if k and v and k not in attributes:
                    attributes[k] = v

    sales_text, sales_count = _extract_sales(html)

    return ScrapedProduct(
        source_product_id=asin,
        url=url,
        title=title,
        description=None,
        attributes=attributes,
        main_images=main_images,
        detail_images=detail_images,
        skus=skus,
        shop=ScrapedShop(company_name="Amazon"),
        moq=1,
        shipping_fee_cents=0,
        video_url=video_url,
        sales_text=sales_text,
        sales_count=sales_count,
    )


async def scrape_product_firecrawl(url: str):
    """Firecrawl 优先抓取：rawHtml（滚动触发懒加载）+ 静态解析 + 逐变体价格。

    返回 (ScrapedProduct, raw)；数据不足（无标题）返回 None 由调用方回退 Playwright。
    """
    from app.scrapers import firecrawl_client
    asin = extract_asin(url)
    if not asin:
        return None
    html = await firecrawl_client.fetch_raw_html(url, scroll=True)
    if not html:
        return None
    product = _parse_static_html(html, url, asin)
    if product is None:
        return None

    # 逐变体价格（Firecrawl JSON，间隔 10s 保护配额）
    missing = [s for s in product.skus if s.price_cents is None]
    if len(product.skus) > 1 and missing:
        from urllib.parse import urlparse
        origin = f"https://{urlparse(url).netloc}"
        for i, s in enumerate(missing):
            if i:
                await asyncio.sleep(10)
            try:
                price = await firecrawl_client.fetch_price_usd_cents(
                    f"{origin}/dp/{s.source_sku_id}")
                if price is not None:
                    s.price_cents = price
                    s.price_certain = True
                    logger.info("Firecrawl 变体 %s 价格 $%.2f", s.source_sku_id,
                                price / 100)
            except Exception as e:  # noqa: BLE001
                logger.warning("Firecrawl 变体 %s 价格失败：%s", s.source_sku_id, e)
    return product, {"url": url, "html": html}


# 价格选择器（buybox 价格容器内，避免混入优惠券/评论文本）
PRICE_SELECTORS = [
    "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
    "#corePrice_feature_div .a-price .a-offscreen",
    "#apex_desktop .a-price .a-offscreen",
    "#corePriceDisplay_mobile_feature_div .a-price .a-offscreen",
    "#corePrice_desktop .a-price .a-offscreen",
]
_PRICE_WAIT_SELECTOR = ", ".join(PRICE_SELECTORS)


async def _check_human(page) -> None:
    """检测 captcha / Robot Check。"""
    try:
        html = (await page.content())[:4000].lower()
    except Exception:
        html = ""
    if "captchachar" in html or "robot check" in html or "api-services-support@amazon.com" in html:
        raise HumanVerificationRequired("亚马逊需要人工验证（captcha）")


async def _extract(page, url: str) -> ScrapedProduct:
    asin = extract_asin(url) or await page.evaluate("() => location.pathname")
    asin = extract_asin(f"/dp/{asin}") if asin else None
    if not asin:
        raise ScrapeError("invalid_url", "无法从链接中识别亚马逊商品 ASIN")

    data = await page.evaluate("""() => {
      const $ = (s) => document.querySelector(s);
      const $$ = (s) => Array.from(document.querySelectorAll(s));
      const out = {};
      out.title = ($('#productTitle')?.textContent || '').trim();
      // 价格：buybox 优先；候选限定在价格容器内（全页 .a-offscreen 会混入评论截断/优惠券文本）
      const priceSel = %s;
      const priceEl = priceSel.map(s => $(s)).find(Boolean) || null;
      out.priceText = priceEl ? priceEl.textContent.trim() : null;
      out.allPriceTexts = priceSel.flatMap(s => $$(s).map(e => e.textContent.trim()))
        .filter((v, i, a) => v && a.indexOf(v) === i);
      // 主图
      const landing = $('#landingImage');
      out.mainImage = landing ? (landing.getAttribute('data-old-hires')
        || landing.getAttribute('data-hires') || landing.src) : null;
      out.altImages = $$('#altImages img').map(i => i.src).filter(s => s && !s.includes('icon'));
      // A+ 详情图
      out.aplusImages = $$('#aplus_feature_div img, #aplus img')
        .map(i => i.getAttribute('data-old-hires') || i.src)
        .filter(s => s && s.startsWith('http') && !s.includes('grey-pixel.gif')
          && !s.includes('transparent-pixel'));
      // 产品参数表
      out.overview = {};
      $$('#productOverview_feature_div tr, #productDetails_techSpec_section_1 tr, #productDetails_detailBullets_sections1 tr').forEach(tr => {
        const k = (tr.querySelector('th, .a-span3')?.textContent || '').trim();
        const v = (tr.querySelector('td, .a-span9')?.textContent || '').trim();
        if (k && v) out.overview[k] = v;
      });
      // 视频
      out.videos = $$('video source[src], video[src]').map(v => v.src || v.getAttribute('src'))
        .filter(s => s && s.startsWith('http'));
      return out;
    }""".replace("%s", json.dumps(PRICE_SELECTORS)))

    html = await page.content()

    title = (data.get("title") or "").strip()
    if not title:
        raise ScrapeError("parse_failed", "未能解析到商品标题（可能页面未完全加载）")

    # 价格三级兜底：buybox 选择器 → 全部 .a-offscreen 候选 → 页面内嵌 priceAmount JSON
    price_cents = _price_to_cents_usd(data.get("priceText") or "")
    if price_cents is None:
        for t in data.get("allPriceTexts") or []:
            price_cents = _price_to_cents_usd(t)
            if price_cents is not None and price_cents > 0:
                break
    if price_cents is None:
        html_for_price = html if isinstance(html, str) else ""
        m = re.search(r'"priceAmount"\s*:\s*([\d.]+)', html_for_price)
        if m:
            price_cents = round(float(m.group(1)) * 100)

    # 主图（landing + alt 去重，缩略图统一升级为高清）
    main_images: list[str] = []
    for u in ([data.get("mainImage")] + (data.get("altImages") or [])):
        if u and u.startswith("http"):
            hi = _upgrade_image_url(u)
            if hi not in main_images:
                main_images.append(hi)

    # 变体 SKU：通用规格解析（任意维度组合，值匹配归位维度名）
    skus: list[ScrapedSku] = []
    try:
        skus = _build_skus_from_html(html, asin, price_cents)
    except Exception as e:  # noqa: BLE001
        logger.warning("亚马逊变体解析失败：%s", e)
    if not skus:
        skus = [ScrapedSku(source_sku_id=f"{asin}-default", spec=[],
                           price_cents=price_cents, price_certain=price_cents is not None)]

    # 视频（<video> 优先，其次页面内嵌 mp4；排除字幕/封面帧垃圾 URL）
    video_url = next((v for v in data.get("videos") or [] if ".mp4" in v), None)
    if not video_url:
        video_url = _pick_video_url(html)

    shop = ScrapedShop(company_name="Amazon")
    sales_text, sales_count = _extract_sales(html)

    return ScrapedProduct(
        source_product_id=asin,
        url=url,
        title=title,
        description=None,
        attributes=data.get("overview") or {},
        main_images=main_images,
        detail_images=[u for u in (data.get("aplusImages") or []) if u not in main_images],
        skus=skus,
        shop=shop,
        moq=1,
        shipping_fee_cents=0,
        video_url=video_url,
        sales_text=sales_text,
        sales_count=sales_count,
    )


_HUMAN_PAGES: list = []


async def _close_stale_human_pages() -> None:
    for p in list(_HUMAN_PAGES):
        try:
            if p.is_closed():
                _HUMAN_PAGES.remove(p)
        except Exception:
            _HUMAN_PAGES.remove(p)


async def _fetch_variant_price(context, origin: str, asin: str) -> Optional[int]:
    """访问变体 ASIN 页面提取价格（USD 分）。页面无内嵌变体价格映射，只能逐个访问。

    优先 Firecrawl API（云端渲染，稳定）；未配置/失败时走本地 Playwright。
    注意：变体页价格元素会先渲染空壳、文本延迟填充，
    必须等待「有非空文本」的价格元素而非元素本身出现。
    """
    # 1) Firecrawl 优先
    try:
        from app.scrapers import firecrawl_client
        if firecrawl_client.is_configured():
            price = await firecrawl_client.fetch_price_usd_cents(
                f"{origin}/dp/{asin}")
            if price is not None:
                logger.info("Firecrawl 变体 %s 价格 $%.2f", asin, price / 100)
                return price
            logger.info("Firecrawl 未取到变体 %s 价格，回退本地浏览器", asin)
    except Exception as e:  # noqa: BLE001
        logger.warning("Firecrawl 变体 %s 调用异常，回退本地浏览器：%s", asin, e)

    # 2) 本地 Playwright 兜底
    page = await context.new_page()
    try:
        await page.goto(f"{origin}/dp/{asin}", wait_until="domcontentloaded", timeout=45000)
        await _check_human(page)
        js = """(sels) => {
          for (const s of sels) {
            for (const el of document.querySelectorAll(s)) {
              const t = (el.textContent || '').trim();
              if (t) return t;
            }
          }
          return null;
        }"""
        try:
            await page.wait_for_function(
                """(sels) => {
                  return sels.some(s => Array.from(document.querySelectorAll(s))
                    .some(el => (el.textContent || '').trim()));
                }""",
                arg=PRICE_SELECTORS, timeout=12000)
        except Exception:
            return None
        text = await page.evaluate(js, PRICE_SELECTORS)
        price = _price_to_cents_usd(text) if text else None
        if price is None:
            # 兜底：页面内嵌 priceAmount JSON
            try:
                html = await page.content()
            except Exception:
                html = ""
            m = re.search(r'"priceAmount"\s*:\s*([\d.]+)', html or "")
            if m:
                price = round(float(m.group(1)) * 100)
        return price
    finally:
        try:
            await page.close()
        except Exception:
            pass


async def scrape_product(url: str) -> tuple[ScrapedProduct, dict]:
    """采集亚马逊商品页。返回 (ScrapedProduct(USD 原价), raw)。

    策略：Firecrawl 优先（云端渲染，绕过本机风控）；未配置/失败回退本地 Playwright。
    """
    url = (url or "").strip()
    if "amazon." not in url:
        raise ScrapeError("invalid_url", "不是亚马逊链接")
    if not extract_asin(url):
        raise ScrapeError("invalid_url", "无法从链接中识别 ASIN")

    # Firecrawl 优先
    try:
        from app.scrapers import firecrawl_client
        if firecrawl_client.is_configured():
            logger.info("Firecrawl 主抓取：%s", url)
            result = await scrape_product_firecrawl(url)
            if result is not None:
                logger.info("Firecrawl 主抓取成功：%s", url)
                return result
            logger.warning("Firecrawl 主抓取数据不足，回退本地浏览器：%s", url)
    except Exception as e:  # noqa: BLE001
        logger.warning("Firecrawl 主抓取异常，回退本地浏览器：%s", e)

    await _close_stale_human_pages()
    context = await browser.get_context()
    page = await context.new_page()
    human_required = False
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(2.0)
        await _check_human(page)
        await page.mouse.wheel(0, 3000)  # 触发懒加载（A+ / 视频）
        await asyncio.sleep(2.0)
        await _check_human(page)
        # 价格为 JS 懒加载：显式等待价格元素出现（最多 10s，拿不到则留空待人工确认）
        try:
            await page.wait_for_selector(_PRICE_WAIT_SELECTOR, timeout=10000)
        except Exception:
            logger.warning("亚马逊价格元素未出现（可能无货/需人工），ASIN=%s", extract_asin(url))
        product = await _extract(page, url)
        html = await page.content()

        # 变体价格补抓：页面无内嵌变体价格映射，逐个访问变体 ASIN（限速防反爬）
        missing = [s for s in product.skus if s.price_cents is None]
        if len(product.skus) > 1 and missing:
            from urllib.parse import urlparse
            origin = f"https://{urlparse(url).netloc}"
            for s in missing:
                try:
                    price = await _fetch_variant_price(context, origin, s.source_sku_id)
                    if price is not None:
                        s.price_cents = price
                        s.price_certain = True
                        logger.info("变体 %s 价格 $%.2f", s.source_sku_id, price / 100)
                except HumanVerificationRequired:
                    logger.warning("变体价格补抓触发人工验证，停止补抓（主数据已获取）")
                    break
                except Exception as e:  # noqa: BLE001
                    logger.warning("变体 %s 价格抓取失败：%s", s.source_sku_id, e)
                await asyncio.sleep(0.8)

        return product, {"url": url, "html": html}
    except HumanVerificationRequired:
        human_required = True
        if browser.is_headless():
            try:
                await page.close()
            except Exception:
                pass
            try:
                headed = await browser.switch_to_headed()
                vp = await headed.new_page()
                await vp.goto(url, wait_until="domcontentloaded", timeout=60000)
                _HUMAN_PAGES.append(vp)
            except Exception as e:  # noqa: BLE001
                logger.warning("亚马逊弹出有头浏览器失败：%s", e)
        else:
            _HUMAN_PAGES.append(page)
        raise
    finally:
        if not human_required:
            try:
                await page.close()
            except Exception:
                pass
