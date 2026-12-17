"""Playwright Persistent Browser Context（PRD #44）。

浏览器 profile 保存于 data/browser/1688/，用户第一次自行登录，
后续复用 Cookies / LocalStorage / 登录状态。

使用同一个可见的持久化浏览器采集和人工验证，避免验证时重启浏览器。
"""
import asyncio

from app.config import BROWSER_PROFILE_DIR, ensure_dirs
from app.logging_setup import init_logging

logger = init_logging()

_playwright = None
_context = None
_lock = asyncio.Lock()
_headless = False


class BrowserLaunchError(Exception):
    pass


def is_headless() -> bool:
    return _headless


async def _launch(headless: bool):
    global _playwright
    ensure_dirs()
    from playwright.async_api import async_playwright
    _playwright = await async_playwright().start()
    return await _playwright.chromium.launch_persistent_context(
        str(BROWSER_PROFILE_DIR),
        headless=headless,
        viewport={"width": 1380, "height": 860},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
    )


async def get_context():
    """获取（惰性创建）可见的持久化浏览器上下文。"""
    global _context
    async with _lock:
        if _context is not None:
            try:
                pages = _context.pages
                _ = len(pages)
                return _context
            except Exception:
                _context = None
        try:
            _context = await _launch(_headless)
            return _context
        except Exception as e:  # noqa: BLE001
            logger.exception("浏览器启动失败")
            msg = str(e)
            if "playwright" in msg.lower() and "install" in msg.lower():
                raise BrowserLaunchError(
                    "浏览器组件未安装，请先在 backend 目录运行：playwright install chromium")
            if "Executable" in msg or "executable" in msg:
                raise BrowserLaunchError(
                    "浏览器组件未安装，请先在 backend 目录运行：playwright install chromium")
            raise BrowserLaunchError(f"浏览器启动失败：{msg}")


async def switch_to_headed():
    """关闭无头上下文，改用有头浏览器（同一 profile，登录态保留）。

    persistent profile 同一时间只能被一个 context 使用，必须先关再开。
    **返回切换后的上下文**：调用方要拿它开人工验证页（曾经漏了 return，
    弹验证窗直接报 'NoneType' object has no attribute 'new_page'，2026-09-20 修）。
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
            logger.info("已切换为有头浏览器，等待人工接管验证")
            return _context
        except Exception as e:  # noqa: BLE001
            logger.exception("切换有头浏览器失败")
            raise BrowserLaunchError(f"切换有头浏览器失败：{e}")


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
