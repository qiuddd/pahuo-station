"""1688 可靠采集封装：本地重试 + Firecrawl 兜底 + 完整性校验。

背景（2026-09 采样核对）：本地采集受页面时序 / 风控影响存在数据缺失，
本模块对单条链接做最多 2 次本地尝试，择优保留；仍不完整或失败时
可选走 Firecrawl 云端通道（消耗配额，设置页可关），两条通道共用
parse_product 解析器。任何情况下缺什么都会以清单形式返回给调用方，
绝不静默标记成功。
"""
import asyncio
import json
from datetime import datetime

from app.config import RAW_DIR
from app.logging_setup import init_logging
from app.scrapers.alibaba1688.models import ScrapedProduct
from app.scrapers.alibaba1688 import scraper as s1688
from app.scrapers.alibaba1688.parsers import ScrapeError, parse_product

logger = init_logging()


def check_completeness(product: ScrapedProduct, platform: str = "1688") -> list[str]:
    """采集完整性检查，返回缺失项清单（空列表 = 完整）。

    平台差异（2026-09 实测）：销量不算缺失（新商品常无销量）；
    规格图仅 1688 检查（海外平台 SKU 无规格图概念）；
    详情图不检查 eBay（eBay 描述常为纯文本，无图属正常）。
    """
    missing: list[str] = []
    if not product.main_images:
        missing.append("主图")
    if len(product.skus) == 1 and product.skus[0].source_sku_id.endswith("-default"):
        missing.append("SKU")
    if platform == "1688":
        if len(product.skus) >= 2 and not any(s.image_url for s in product.skus):
            missing.append("规格图")
        if not product.detail_images:
            missing.append("详情图")
    elif platform == "amazon" and not product.detail_images:
        missing.append("详情图")
    if product.shipping_fee_cents is None:
        missing.append("运费")
    if platform == "1688":
        if any(s.price_cents is None or not s.price_certain for s in product.skus):
            missing.append("SKU价格")
        if any(s.stock is None for s in product.skus):
            missing.append("SKU库存")
    return missing


def save_failed_snapshot(url: str, raw: dict | None, error: str) -> None:
    """采集失败的原始数据也落盘，供离线诊断页面结构变化。"""
    if not raw:
        return
    try:
        offer_id = (raw.get("offer_id") if isinstance(raw, dict) else None) or "unknown"
        directory = RAW_DIR / f"failed-{offer_id}"
        directory.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        (directory / f"failed-{ts}.json").write_text(
            json.dumps({"url": url, "error": error, "raw": raw},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.warning("失败快照落盘异常", exc_info=True)


async def _scrape_via_firecrawl(url: str) -> tuple[ScrapedProduct, dict]:
    """Firecrawl 云端通道：抓渲染后 HTML，共用 parse_product 解析。"""
    import httpx

    from app.scrapers.firecrawl_client import fetch_raw_html
    from app.scrapers.alibaba1688.parsers import (extract_document_title,
                                                  find_detail_url_from_html)
    from app.scrapers.alibaba1688.scraper import LOOSE_IMG_RE

    html = await fetch_raw_html(url, scroll=False)
    if not html:
        raise ScrapeError("firecrawl_empty", "Firecrawl 未返回页面内容")
    raw = {"responses": [], "globals": {}, "dom": {}, "html": html,
           "document_title": extract_document_title(html)}
    product = parse_product(raw, url)
    if not product.detail_images:
        detail_url = find_detail_url_from_html(html)
        if detail_url:
            # detailUrl 资源无防盗链，直接 HTTP 请求即可（无需浏览器 Cookie）
            try:
                async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
                    resp = await client.get(detail_url)
                    product.detail_images = list(dict.fromkeys(
                        LOOSE_IMG_RE.findall(resp.text)))
            except Exception as e:  # noqa: BLE001
                logger.warning("Firecrawl 通道详情资源获取失败：%s", e)
    return product, raw


def _better(a: ScrapedProduct | None, b: ScrapedProduct | None) -> ScrapedProduct | None:
    """按缺失项数量择优；None 视为最差。"""
    if a is None:
        return b
    if b is None:
        return a
    return b if len(check_completeness(b)) < len(check_completeness(a)) else a


async def scrape_product_reliable(
        url: str, allow_firecrawl: bool = True,
        local_attempts: int = 2,
        allow_human_popup: bool = True,
        wait_for_human: bool = False,
) -> tuple[ScrapedProduct, dict, list[str]]:
    """可靠采集入口。返回 (商品数据, 原始快照, 缺失项清单)。

    流程：本地尝试 N 次（含完整性择优）→ 仍失败/不完整时
    Firecrawl 兜底一次（allow_firecrawl 且已配置）→ 全败抛最后一个异常。

    遇到人工验证时始终保留浏览器页面。导入任务交给调用方暂停，
    单条重采可设置 wait_for_human，在当前页面等用户完成验证。
    allow_human_popup 仅保留旧调用兼容，不再跳过人工验证。
    """
    last_error: Exception | None = None
    best: ScrapedProduct | None = None
    best_raw: dict | None = None

    attempt = 0
    while attempt < local_attempts:
        try:
            attempt += 1
            product, raw = await s1688.scrape_product(url)
            missing = check_completeness(product)
            candidate = _better(best, product)
            if candidate is product:
                best, best_raw = product, raw
            if best is not None and not missing and best is product:
                return best, best_raw or {}, []
            logger.info("第 %s 次采集不完整（缺 %s）：%s",
                        attempt, "、".join(missing), url)
        except s1688.HumanVerificationRequired as e:
            if wait_for_human:
                await s1688.wait_for_human(url)
                attempt -= 1  # 人工验证耗时不算一次采集失败
                continue
            raise  # 导入任务暂停；保留当前页，不转云端或跳下条
        except ScrapeError as e:
            last_error = e
            if getattr(e, "raw", None):
                best_raw = best_raw or e.raw
            logger.warning("第 %s 次本地采集失败：%s（%s）", attempt, e.message, url)
        except Exception as e:  # noqa: BLE001
            last_error = e
            logger.warning("第 %s 次本地采集异常：%s", attempt, e)
        if attempt < local_attempts:
            await asyncio.sleep(3)  # 退避后重试

    # Firecrawl 兜底（每商品最多 1 次，珍惜配额）
    if allow_firecrawl:
        from app.scrapers.firecrawl_client import is_configured
        if is_configured():
            try:
                logger.info("本地采集未达标，尝试 Firecrawl 兜底：%s", url)
                fc_product, fc_raw = await _scrape_via_firecrawl(url)
                if best is None or len(check_completeness(fc_product)) < \
                        len(check_completeness(best)):
                    best, best_raw = fc_product, fc_raw
            except ScrapeError as e:
                last_error = last_error or e
                logger.warning("Firecrawl 兜底失败：%s", e.message)
            except Exception as e:  # noqa: BLE001
                last_error = last_error or e
                logger.warning("Firecrawl 兜底异常：%s", e)

    if best is None:
        save_failed_snapshot(url, best_raw, str(last_error))
        if isinstance(last_error, ScrapeError):
            raise last_error
        raise ScrapeError("scrape_error", f"采集失败：{last_error}")

    missing = check_completeness(best)
    return best, best_raw or {}, missing
