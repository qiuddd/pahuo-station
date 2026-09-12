"""Firecrawl 客户端：变体价格等轻量提取优先走 Firecrawl API（稳定、不触发亚马逊本机风控）。

API Key 来源（按优先级）：
1. 环境变量 FIRECRAWL_API_KEY
2. data/firecrawl_key.txt（一行纯 key，方便本地放置）
未配置时返回 None，调用方走 Playwright 兜底。
"""
import json
from pathlib import Path
from typing import Optional

import httpx

from app.config import DATA_DIR
from app.logging_setup import init_logging

logger = init_logging()

_API_URL = "https://api.firecrawl.dev/v1/scrape"
_USAGE_URL = "https://api.firecrawl.dev/v1/team/credit-usage"
_TIMEOUT = 180.0  # rawHtml + 滚动动作较慢


def get_api_key() -> Optional[str]:
    import os
    key = os.environ.get("FIRECRAWL_API_KEY")
    if key:
        return key.strip()
    key_file = DATA_DIR / "firecrawl_key.txt"
    if key_file.exists():
        key = key_file.read_text(encoding="utf-8").strip()
        if key:
            return key
    return None


def is_configured() -> bool:
    return get_api_key() is not None


async def scrape_json(url: str, prompt: str, schema: dict,
                      wait_ms: int = 3000) -> Optional[dict]:
    """调用 Firecrawl JSON 提取。失败返回 None（调用方自行兜底）。"""
    key = get_api_key()
    if not key:
        return None
    payload = {
        "url": url,
        "formats": ["json"],
        "waitFor": wait_ms,
        "jsonOptions": {"prompt": prompt, "schema": schema},
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(_API_URL, json=payload,
                                     headers={"Authorization": f"Bearer {key}"})
        if resp.status_code != 200:
            logger.warning("Firecrawl 响应 %s：%s", resp.status_code,
                           resp.text[:200])
            return None
        data = resp.json().get("data") or {}
        result = data.get("json")
        return result if isinstance(result, dict) else None
    except Exception as e:  # noqa: BLE001
        logger.warning("Firecrawl 调用失败：%s", e)
        return None


async def fetch_price_usd_cents(url: str) -> Optional[int]:
    """提取亚马逊页面 buybox 价格（USD 分）。"""
    schema = {
        "type": "object",
        "properties": {
            "price_usd": {
                "type": "string",
                "description": "Current buybox price, e.g. '29.99'",
            },
        },
        "required": ["price_usd"],
    }
    result = await scrape_json(
        url, "Extract the current buybox price in USD from this Amazon "
             "product page. Return empty string if no price found.", schema)
    if not result:
        return None
    text = str(result.get("price_usd") or "").strip().lstrip("$")
    try:
        return round(float(text.replace(",", "")) * 100)
    except ValueError:
        return None


async def fetch_raw_html(url: str, scroll: bool = True) -> Optional[str]:
    """抓取完整渲染 HTML（含滚动触发懒加载的 A+ 详情图/视频）。失败返回 None。"""
    key = get_api_key()
    if not key:
        return None
    # maxAge 0 = 强制实时抓取：默认会复用近期缓存（无滚动版本缺 A+ 详情图/视频）
    payload: dict = {"url": url, "formats": ["rawHtml"], "waitFor": 2000, "maxAge": 0}
    if scroll:
        # 滚动两次触发懒加载：A+ 详情图/视频 iframe 按需加载，不滚拿不到
        payload["actions"] = [
            {"type": "scroll", "direction": "down"},
            {"type": "wait", "milliseconds": 3000},
            {"type": "scroll", "direction": "down"},
            {"type": "wait", "milliseconds": 3000},
        ]
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(_API_URL, json=payload,
                                     headers={"Authorization": f"Bearer {key}"})
        if resp.status_code != 200:
            logger.warning("Firecrawl rawHtml 响应 %s：%s", resp.status_code,
                           resp.text[:200])
            return None
        data = resp.json().get("data") or {}
        html = data.get("rawHtml")
        return html if isinstance(html, str) and html else None
    except Exception as e:  # noqa: BLE001
        logger.warning("Firecrawl rawHtml 调用失败：%s", e)
        return None


def get_usage() -> Optional[dict]:
    """查询额度使用情况（同步，供 API 层调用）。None=未配置或接口失败。"""
    key = get_api_key()
    if not key:
        return None
    try:
        resp = httpx.get(_USAGE_URL, headers={"Authorization": f"Bearer {key}"},
                         timeout=15)
        if resp.status_code != 200:
            return None
        data = resp.json().get("data") or {}
        return {
            "remaining": data.get("remaining_credits"),
            "plan": data.get("plan_credits"),
            "period_end": data.get("billing_period_end"),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("Firecrawl 额度查询失败：%s", e)
        return None
