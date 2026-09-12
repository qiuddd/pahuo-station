"""eBay 采集模块：Firecrawl 云端主通道 + 本地 Playwright 回退。

2026-09 实测：本地无头直接访问 eBay 返回 403（反爬），
Firecrawl 云端渲染可正常获取完整页面（2.7MB），故云端为主通道。
"""
from app.scrapers.ebay.scraper import (HumanVerificationRequired, ScrapeError,
                                       extract_item_id, scrape_product)

__all__ = ["HumanVerificationRequired", "ScrapeError", "extract_item_id",
           "scrape_product"]
