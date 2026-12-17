"""eBay 浏览器上下文：独立 profile（data/browser/ebay），仅作 Firecrawl 失败后的回退通道。"""
import asyncio

from app.config import DATA_DIR, ensure_dirs
from app.logging_setup import init_logging

logger = init_logging()

EBAY_PROFILE_DIR = DATA_DIR / "browser" / "ebay"

_playwright = None
_context = None
_lock = asyncio.Lock()
_headless = True

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


class BrowserLaunchError(Exception):
    pass


def is_headless() -> bool:
    return _headless


async def _launch(headless: bool):
    global _playwright
    ensure_dirs()
    EBAY_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    from playwright.async_api import async_playwright
    if _playwright is None:
        _playwright = await async_playwright().start()
    return await _playwright.chromium.launch_persistent_context(
        str(EBAY_PROFILE_DIR),
        headless=headless,
        user_agent=UA,
        viewport={"width": 1380, "height": 860},
        locale="en-US",
        timezone_id="America/Los_Angeles",
        args=["--disable-blink-features=AutomationControlled"],
    )


async def get_context():
    global _context
    async with _lock:
        if _context is not None:
            try:
                _ = len(_context.pages)
                return _context
            except Exception:
                _context = None
        try:
            _context = await _launch(_headless)
            return _context
        except Exception as e:  # noqa: BLE001
            logger.exception("eBay 浏览器启动失败")
            raise BrowserLaunchError(f"eBay 浏览器启动失败：{e}")


async def switch_to_headed():
    """切换为有头浏览器（同一 profile，登录态保留），供人工接管验证。

    返回切换后的上下文（与 1688 / 亚马逊同名函数保持一致，见那边注释）。
    """
    global _context, _headless
    async with _lock:
        if not _headless:
            return _context
        if _context is not None:
            try:
                await _context.close()
            except Exception:
                pass
            _context = None
        try:
            _context = await _launch(headless=False)
            _headless = False
            logger.info("eBay 已切换为有头浏览器，等待人工接管验证")
            return _context
        except Exception as e:  # noqa: BLE001
            logger.exception("eBay 切换有头浏览器失败")
            raise BrowserLaunchError(f"eBay 切换有头浏览器失败：{e}")


async def close_browser() -> None:
    global _playwright, _context
    async with _lock:
        if _context is not None:
            try:
                await _context.close()
            except Exception:
                pass
            _context = None
        if _playwright is not None:
            try:
                await _playwright.stop()
            except Exception:
                pass
            _playwright = None
