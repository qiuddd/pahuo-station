"""CNY→AUD 汇率：每天首次启动尝试获取，失败用最近一次（PRD #102~#104）。"""
import asyncio
from datetime import date

import httpx
from sqlalchemy.orm import Session

from app.logging_setup import init_logging
from app.models import AppSettings

logger = init_logging()

EXCHANGE_API = "https://open.er-api.com/v6/latest/CNY"
TODAY = None  # 由调用方传入，便于测试


def fetch_cny_rates() -> tuple[float | None, float | None]:
    """返回 (1 CNY = x AUD, 1 CNY = x USD)。"""
    try:
        resp = httpx.get(EXCHANGE_API, timeout=10)
        resp.raise_for_status()
        rates = resp.json().get("rates", {})
        aud = rates.get("AUD")
        usd = rates.get("USD")
        return (float(aud) if aud else None, float(usd) if usd else None)
    except Exception as e:  # 网络失败：保留旧汇率
        logger.warning("获取汇率失败：%s", e)
        return None, None


def refresh_exchange_rate(db: Session, today: str | None = None) -> AppSettings:
    settings = db.get(AppSettings, 1)
    if settings is None or settings.exchange_rate_mode == "manual":
        return settings
    today = today or date.today().isoformat()
    if settings.exchange_rate_date == today and settings.exchange_rate:
        return settings
    aud, usd = fetch_cny_rates()
    if aud:
        settings.exchange_rate = round(aud, 6)
        settings.exchange_rate_date = today
        if usd:
            settings.exchange_rate_usd = round(usd, 6)
        db.commit()
        logger.info("汇率已更新：1 CNY = %s AUD / %s USD",
                    settings.exchange_rate, settings.exchange_rate_usd)
    else:
        logger.warning("使用历史汇率（%s）", settings.exchange_rate_date)
    return settings


def set_manual_rate(db: Session, rate: float, usd_rate: float | None = None) -> AppSettings:
    """手动汇率：1 CNY = rate AUD（可选同时设置 USD）。"""
    settings = db.get(AppSettings, 1)
    settings.exchange_rate = round(float(rate), 6)
    if usd_rate is not None:
        settings.exchange_rate_usd = round(float(usd_rate), 6)
    settings.exchange_rate_date = date.today().isoformat()
    settings.exchange_rate_mode = "manual"
    db.commit()
    return settings


def get_usd_rate(db: Session) -> float | None:
    """当前 1 CNY = x USD 汇率（海外商品入库换算用）。"""
    settings = db.get(AppSettings, 1)
    return settings.exchange_rate_usd if settings else None


async def refresh_exchange_rate_async() -> None:
    from app.db import SessionLocal
    with SessionLocal() as db:
        refresh_exchange_rate(db)
