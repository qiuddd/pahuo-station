"""1688 商品采集器（Playwright 异步，串行采集 PRD #47）。"""
import asyncio
from itertools import product as combinations
import re
from typing import Optional

from app.logging_setup import init_logging
from app.scrapers.alibaba1688 import browser, selectors as S
from app.scrapers.alibaba1688.models import ScrapedProduct
from app.scrapers.alibaba1688.parsers import (ScrapeError, extract_offer_id,
                                              find_detail_url,
                                              find_detail_url_from_html,
                                              find_risk_markers, parse_product)

logger = init_logging()

DETAIL_IMG_RE = re.compile(r'(?:src|data-src)=["\'](https?://[^"\']+\.(?:jpg|jpeg|png|webp)["\'])', re.I)
# 宽松图片 URL 提取（详情内容在 JS 字符串中，引号转义，不能用引号锚定）
LOOSE_IMG_RE = re.compile(r'(https?://cbu0\d\.alicdn\.com/[^"\\\s<>]+?\.(?:jpg|jpeg|png|webp))', re.I)

# 验证期间保留原标签页及已收到的接口响应；恢复时不能重新打开商品页。
_HUMAN_PAGES: dict[str, tuple] = {}


async def _discard_human_page(offer_id: str) -> None:
    old = _HUMAN_PAGES.pop(offer_id, None)
    if old:
        try:
            await old[0].close()
        except Exception:
            pass


class HumanVerificationRequired(Exception):
    """检测到验证码 / 滑块 / 登录验证，需要人工接管（PRD #43）。"""


async def _any_selector(page, selectors: tuple[str, ...]) -> bool:
    for sel in selectors:
        try:
            if await page.locator(sel).first.is_visible():
                return True
        except Exception:
            continue
    return False


async def _check_human(page) -> None:
    url = page.url or ""
    if any(p in url for p in S.LOGIN_URL_PATTERNS + S.CAPTCHA_URL_PATTERNS):
        raise HumanVerificationRequired("1688 需要登录或人工验证")
    if await _any_selector(page, S.CAPTCHA_SELECTORS):
        raise HumanVerificationRequired("检测到人机验证组件")
    try:
        content = await page.content()
    except Exception:
        content = ""
    # 风控痕迹优先判定：命中后 1688 会返回「全球版英文页」（标题/规格被机翻成
    # 英文），照常解析会把英文当商品数据入库（2026-09 事故根因）
    risk = find_risk_markers(content)
    if risk:
        raise HumanVerificationRequired(
            f"1688 命中风控（{risk[0]} 验证拦截），页面内容不可信，"
            "请在弹出的浏览器中完成验证后点「继续」")
    if any(t in content for t in S.CAPTCHA_TEXTS):
        # 文本匹配容易误伤商品文案，要求同时存在验证类组件特征或 URL 特征
        if "验证" in content and ("slider" in content.lower() or "captcha" in content.lower()
                                  or "baxia" in content.lower()):
            raise HumanVerificationRequired("检测到人机验证")


async def _wait_ready(page, timeout_s: float = 10.0) -> None:
    try:
        await page.wait_for_selector(", ".join(S.READY_SELECTORS),
                                     timeout=int(timeout_s * 1000))
    except Exception:
        pass  # 超时也继续尝试解析


async def _wait_data_ready(page, captured: list, timeout_s: float = 20.0) -> None:
    """就绪等待：等 SKU 数据接口真正返回，替代固定 sleep 赌时序（2026-09 采样根因）。

    每 0.5s 检查一次：queryofferskuselectormodel 已捕获即就绪；
    超时则退回短暂固定等待（页面可能改用其他通道，不强求）。
    """
    from app.scrapers.alibaba1688.parsers import API_SKU_SELECTOR
    deadline = asyncio.get_event_loop().time() + timeout_s
    while asyncio.get_event_loop().time() < deadline:
        for b in captured:
            if isinstance(b, dict) and b.get("api") == API_SKU_SELECTOR:
                return
        await _check_human(page)
        await asyncio.sleep(0.5)


async def _collect_sku_row_prices(page) -> list[dict]:
    """逐个切换规格筛选项，读取每个可见规格行右侧的实际采购价。"""
    group_sizes = await page.locator(
        "#skuSelection .feature-item:has(.transverse-filter)").count()
    filter_groups = page.locator("#skuSelection .feature-item:has(.transverse-filter)")
    sizes = [await filter_groups.nth(i).locator(".sku-filter-button").count()
             for i in range(group_sizes)]
    total = 1
    for size in sizes:
        total *= size
    if total > 1000:
        raise ScrapeError("too_many_sku_filters", "规格组合超过 1000，无法逐行核对采购价")

    async def read_rows() -> list[dict]:
        return await page.evaluate("""() => {
          const root = document.querySelector('#skuSelection');
          if (!root) return [];
          const active = [...root.querySelectorAll('.feature-item .transverse-filter')]
            .map(group => group.querySelector('.sku-filter-button.active .label-name')?.textContent?.trim())
            .filter(Boolean);
          return [...root.querySelectorAll('.expand-view-item')].map(row => ({
            labels: [...active, ...[...row.querySelectorAll('.item-label')]
              .map(label => (label.getAttribute('title') || label.textContent || '').trim())],
            price_text: row.querySelector('.item-price-stock')?.textContent?.trim() || ''
          }));
        }""")

    from app.scrapers.alibaba1688.parsers import parse_visible_row_price
    result: list[dict] = []
    choices = combinations(*(range(size) for size in sizes)) if sizes else [()]
    for choice in choices:
        for i, index in enumerate(choice):
            button = filter_groups.nth(i).locator(".sku-filter-button").nth(index)
            if "active" not in (await button.get_attribute("class") or "").split():
                await button.click(timeout=5000)
                await asyncio.sleep(0.25)
        for row in await read_rows():
            price = parse_visible_row_price(row.get("price_text"))
            if price is not None:
                result.append({"labels": row["labels"], "price_cents": price})
    return result


async def wait_for_human(url: str) -> None:
    """单次重采等待用户在保留的标签页完成登录/验证，不跳到下一条。"""
    offer_id = extract_offer_id(url)
    while offer_id in _HUMAN_PAGES:
        page, _ = _HUMAN_PAGES[offer_id]
        if page.is_closed():
            await _discard_human_page(offer_id)
            raise ScrapeError("verification_closed", "人工验证窗口已关闭，采集未继续")
        try:
            await _check_human(page)
            if extract_offer_id(page.url) == offer_id:
                return
            # 验证后若回到首页，在确认已无验证组件后才返回原商品页。
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except HumanVerificationRequired:
            pass
        await asyncio.sleep(2)


async def _scroll_page(page) -> None:
    """渐进滚动到底部，触发详情描述等懒加载内容。"""
    try:
        prev_height = 0
        for _ in range(30):
            await page.mouse.wheel(0, 1500)
            await asyncio.sleep(0.35)
            height = await page.evaluate("document.body.scrollHeight")
            if height == prev_height:
                break
            prev_height = height
        await page.evaluate("window.scrollTo(0, 0)")
    except Exception:
        pass


async def _wait_detail_loaded(page, timeout_s: float = 6.0) -> None:
    """等待详情描述区域渲染（懒加载后）。"""
    try:
        await page.wait_for_selector(
            ", ".join(S.DETAIL_CONTAINER), timeout=int(timeout_s * 1000))
    except Exception:
        pass


async def _extract_dom(page) -> dict:
    dom: dict = {}

    async def first_text(selectors) -> Optional[str]:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count():
                    t = await loc.inner_text(timeout=2000)
                    if t and t.strip():
                        return t.strip()
            except Exception:
                continue
        return None

    async def attr_all(selectors, attr) -> list[str]:
        out: list[str] = []
        for sel in selectors:
            try:
                locs = page.locator(sel)
                count = await locs.count()
                for i in range(min(count, 30)):
                    v = await locs.nth(i).get_attribute(attr)
                    if v:
                        out.append(v)
                if out:
                    return out
            except Exception:
                continue
        return out

    dom["title"] = await first_text(S.TITLE)
    dom["main_images"] = await attr_all(S.MAIN_IMAGES, "src") or \
        await attr_all(S.MAIN_IMAGES, "data-src")
    dom["price_text"] = await first_text(S.PRICE)
    dom["stock_text"] = await first_text(S.STOCK)
    dom["description"] = None

    # 属性键值对
    attrs: list[dict] = []
    try:
        names = page.locator(", ".join(S.ATTRS_NAME))
        values = page.locator(", ".join(S.ATTRS_VALUE))
        n_count, v_count = await names.count(), await values.count()
        for i in range(min(n_count, v_count, 40)):
            n = (await names.nth(i).inner_text(timeout=1000)).strip()
            v = (await values.nth(i).inner_text(timeout=1000)).strip()
            if n and v:
                attrs.append({"name": n.rstrip("：:"), "value": v})
    except Exception:
        pass
    dom["attributes"] = attrs

    # 详情图（同源容器中直接可见的部分；大部分情况通过 detailUrl 二次获取）
    detail_imgs: list[str] = []
    try:
        for sel in S.DETAIL_CONTAINER:
            locs = page.locator(sel).locator("img")
            count = await locs.count()
            for i in range(min(count, 80)):
                v = await locs.nth(i).get_attribute("src") or \
                    await locs.nth(i).get_attribute("data-src")
                if v and v.startswith("http"):
                    detail_imgs.append(v)
            if detail_imgs:
                break
    except Exception:
        pass
    dom["detail_images"] = detail_imgs
    return dom


async def _extract_globals(page) -> dict:
    globals_result: dict = {}
    for var in ("__INIT_DATA", "__AER_DATA__", "g_page_config",
                "dataUnderlineData", "pageData", "__GLOBAL_DATA", "GLOBAL_DATA"):
        try:
            v = await page.evaluate(f"window.{var} ? JSON.parse(JSON.stringify(window.{var})) : null")
            if v:
                globals_result[var] = v
        except Exception:
            continue
    return globals_result


async def _fetch_detail_images(context, detail_url: str) -> list[str]:
    """详情描述为独立资源（offer_details JS 变量 / HTML），带 Cookie 请求获取。

    内容格式：var offer_details={"content":"<img src=\\"...\\"/>..."}（引号转义），
    因此用宽泛的 URL 正则直接提取。
    """
    try:
        resp = await context.request.get(detail_url, timeout=20000)
        html = await resp.text()
        urls = LOOSE_IMG_RE.findall(html)
        seen: list[str] = []
        for u in urls:
            if u not in seen:
                seen.append(u)
        return seen
    except Exception as e:
        logger.warning("详情页获取失败：%s", e)
        return []


MOBILE_INIT_DATA_RE = re.compile(
    r"window\.__INIT_DATA\s*=\s*(\{.*?\})\s*[;<]", re.S)


async def _fetch_mobile_detail_url(context, offer_id: str) -> Optional[str]:
    """从移动端页面（SSR）提取详情描述 detailUrl。

    PC 详情组件（od-product-description Web Component）在自动化环境下不渲染，
    移动端 __INIT_DATA 的 cmod-odw-basic-description 组件带 detailUrl。
    """
    try:
        resp = await context.request.get(
            f"https://m.1688.com/offer/{offer_id}.html", timeout=25000)
        text = await resp.text()
        m = MOBILE_INIT_DATA_RE.search(text)
        if not m:
            return None
        import json as _json
        data = _json.loads(m.group(1))
        for v in (data.get("data") or {}).values():
            if (isinstance(v, dict)
                    and v.get("componentType") == "@ali/cmod-odw-basic-description"):
                u = (v.get("data") or {}).get("detailUrl")
                if isinstance(u, str) and u.startswith("http"):
                    return u
    except Exception as e:
        logger.warning("移动端详情 URL 获取失败：%s", e)
    return None


# 风控/未登录时 1688 会把页面重定向到首页，标题特征（2026-09-13 实测）
_HOME_TITLE_MARKERS = ("阿里1688首页", "1688首页", "阿里巴巴 - 全球领先的", "阿里巴巴官网")


def _check_home_redirect(document_title: str | None) -> None:
    """页面标题是 1688 首页 → 视为风控重定向，转人工验证。

    否则会把首页 HTML 误解析成商品（脏数据"阿里1688首页"入库）。
    """
    if not document_title:
        return
    if any(k in document_title for k in _HOME_TITLE_MARKERS):
        raise HumanVerificationRequired(
            "1688 把页面重定向到了首页（风控/登录失效），请在弹出的浏览器中完成验证后点「继续」")


async def scrape_product(url: str) -> tuple[ScrapedProduct, dict]:
    """采集单个商品。返回 (结果, 原始快照 raw)。

    检测到人机验证时保留页面（不关闭），供用户在浏览器中完成验证；
    下次调用同一商品时复用该页面，直到验证真正完成。
    """
    if not url or "1688.com" not in url:
        raise ScrapeError("invalid_url", "不是有效的 1688 链接")
    if not extract_offer_id(url):
        raise ScrapeError("invalid_url", "无法从链接中识别商品 ID（需要 offer/xxx.html 格式）")

    offer_id = extract_offer_id(url)
    context = await browser.get_context()
    retained = _HUMAN_PAGES.get(offer_id)
    if retained and not retained[0].is_closed():
        page, captured = retained
        resumed = True
    else:
        await _discard_human_page(offer_id)
        page = await context.new_page()
        captured = []
        resumed = False

    async def on_response(resp):
        try:
            rt = resp.request.resource_type
            # xhr/fetch 捕获 JSON；document 捕获 URL（详情描述可能是独立 HTML）
            if rt in ("xhr", "fetch") and "1688.com" in (resp.url or ""):
                ct = (resp.headers or {}).get("content-type", "")
                if "json" in ct:
                    captured.append(await resp.json())
            elif rt == "document":
                captured.append({"_documentUrl": resp.url})
        except Exception:
            pass

    if not resumed:
        page.on("response", on_response)
    raw: dict = {}
    human_required = False
    try:
        if not resumed:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        else:
            # 点「继续」过早时仍停在验证页，直接再次暂停，绝不打开新页。
            await _check_human(page)
            if extract_offer_id(page.url) != offer_id:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await _wait_ready(page)
        await _check_human(page)
        await _wait_data_ready(page, captured)  # 就绪等待（替代固定 sleep）
        sku_row_prices = await _collect_sku_row_prices(page)
        await _scroll_page(page)
        await _check_human(page)
        await _wait_detail_loaded(page)  # 详情懒加载渲染
        await asyncio.sleep(1.0)

        dom = await _extract_dom(page)
        globals_data = await _extract_globals(page)
        try:
            document_title = await page.title()
        except Exception:
            document_title = None
        # 解析前最后一道检查：被重定向到首页 = 验证未通过
        _check_home_redirect(document_title)
        try:
            html_content = await page.content()
        except Exception:
            html_content = ""
        raw = {"responses": captured, "globals": globals_data, "dom": dom,
               "html": html_content, "document_title": document_title,
               "sku_row_prices": sku_row_prices}
        try:
            product = parse_product(raw, url)
        except ScrapeError as e:
            # 附带原始快照上抛，供失败落盘离线诊断
            raise ScrapeError(e.code, e.message, raw=raw) from e

        if not product.detail_images:
            # PC 页面内嵌 JSON 的 detailUrl（2026-09 采样验证可用，19 图）
            detail_url = find_detail_url_from_html(html_content) \
                or find_detail_url(raw)
            if not detail_url:
                # 最后回退：移动端 SSR（2026-09 实测被风控拦截，保留以防恢复）
                detail_url = await _fetch_mobile_detail_url(
                    context, product.source_product_id)
            if detail_url:
                product.detail_images = await _fetch_detail_images(context, detail_url)
        _HUMAN_PAGES.pop(offer_id, None)
        return product, raw
    except HumanVerificationRequired:
        # 保留页面供人工完成验证（登录 / 滑块），不要关闭或跳到下一条。
        human_required = True
        if browser.is_headless():
            # 无头模式下用户看不见页面 → 切换为有头浏览器并打开验证页供接管
            try:
                await page.close()
            except Exception:
                pass
            try:
                headed = await browser.switch_to_headed()
                vp = await headed.new_page()
                captured = []
                vp.on("response", on_response)
                await vp.goto(url, wait_until="domcontentloaded", timeout=60000)
                _HUMAN_PAGES[offer_id] = (vp, captured)
            except Exception as e:  # noqa: BLE001
                logger.warning("弹出有头浏览器失败：%s", e)
        else:
            _HUMAN_PAGES[offer_id] = (page, captured)
        raise
    finally:
        if not human_required:
            try:
                await page.close()
            except Exception:
                pass
