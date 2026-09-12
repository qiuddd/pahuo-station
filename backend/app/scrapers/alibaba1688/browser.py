"""Playwright Persistent Browser Context（PRD #44）。

浏览器 profile 保存于 data/browser/1688/，用户第一次自行登录，
后续复用 Cookies / LocalStorage / 登录状态。

默认无头采集；检测到人机验证 / 登录时调用 switch_to_headed()
切换为有头浏览器弹出，供用户接管完成后继续。
"""
import asyncio

from app.config import BROWSER_PROFILE_DIR, ensure_dirs
from app.logging_setup import init_logging

logger = init_logging()

_playwright = None
_context = None
_lock = asyncio.Lock()
_headless = True   # 当前会话是否无头；一旦因人工验证切到有头，保持到重启

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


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
        user_agent=UA,
        viewport={"width": 1380, "height": 860},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        args=["--disable-blink-features=AutomationControlled"],
    )


async def get_context():
    """获取（惰性创建）持久化浏览器上下文。默认无头采集。"""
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


async def switch_to_headed() -> None:
    """关闭无头上下文，改用有头浏览器（同一 profile，登录态保留）。

    persistent profile 同一时间只能被一个 context 使用，必须先关再开。
    """
    global _context, _headless
    async with _lock:
        if not _headless:
            return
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
