"""亚马逊采集：Playwright 无头采集 + 人机验证时有头接管（与 1688 相互独立）。"""
from app.scrapers.amazon.browser import (BrowserLaunchError, close_browser,
                                         get_context, is_headless,
                                         switch_to_headed)
from app.scrapers.amazon.scraper import (HumanVerificationRequired, ScrapeError,
                                         extract_asin, scrape_product)

__all__ = ["scrape_product", "extract_asin", "HumanVerificationRequired",
           "ScrapeError", "BrowserLaunchError", "get_context", "is_headless",
           "switch_to_headed", "close_browser"]
