"""人工验证必须保留同一商品，不消耗重试次数或自动切云端。"""
import asyncio

import pytest

from app.scrapers.alibaba1688 import reliable, scraper
from app.scrapers.alibaba1688.models import ScrapedProduct, ScrapedSku


def _complete_product():
    return ScrapedProduct(
        source_product_id="123", url="https://detail.1688.com/offer/123.html",
        title="玩具", main_images=["https://img.example/main.jpg"],
        detail_images=["https://img.example/detail.jpg"],
        shipping_fee_cents=0,
        skus=[ScrapedSku("sku-1", spec=[{"name": "颜色", "value": "红色"}],
                         price_cents=100, stock=5)],
    )


def test_human_verification_waits_then_reuses_attempt(monkeypatch):
    calls = []

    async def fake_scrape(url):
        calls.append("scrape")
        if len(calls) == 1:
            raise scraper.HumanVerificationRequired("请扫码")
        return _complete_product(), {"html": "商品页"}

    async def fake_wait(url):
        calls.append("wait")

    monkeypatch.setattr(scraper, "scrape_product", fake_scrape)
    monkeypatch.setattr(scraper, "wait_for_human", fake_wait)
    result, _, missing = asyncio.run(reliable.scrape_product_reliable(
        "https://detail.1688.com/offer/123.html", allow_firecrawl=False,
        local_attempts=1, wait_for_human=True))
    assert result.source_product_id == "123"
    assert missing == []
    assert calls == ["scrape", "wait", "scrape"]


def test_import_stays_paused_until_user_resumes(monkeypatch):
    async def fake_scrape(url):
        raise scraper.HumanVerificationRequired("验证尚未完成")

    monkeypatch.setattr(scraper, "scrape_product", fake_scrape)
    with pytest.raises(scraper.HumanVerificationRequired):
        asyncio.run(reliable.scrape_product_reliable(
            "https://detail.1688.com/offer/123.html", allow_firecrawl=True))


def test_incomplete_sku_price_and_stock_are_reported():
    product = _complete_product()
    product.skus[0].price_cents = None
    product.skus[0].stock = None
    assert reliable.check_completeness(product) == ["SKU价格", "SKU库存"]


def test_verified_product_reuses_the_original_tab(monkeypatch):
    url = "https://detail.1688.com/offer/1234567890.html"

    class Page:
        def __init__(self):
            self.url = ""
            self.verified = False
            self.closed = False

        def on(self, *args):
            pass

        async def goto(self, target, **kwargs):
            self.url = target

        async def title(self):
            return "玩具 - 阿里巴巴"

        async def content(self):
            return "<html>商品</html>"

        def is_closed(self):
            return self.closed

        async def close(self):
            self.closed = True

    class Context:
        def __init__(self):
            self.pages = []

        async def new_page(self):
            page = Page()
            self.pages.append(page)
            return page

    context = Context()

    async def get_context():
        return context

    async def check_human(page):
        if not page.verified:
            raise scraper.HumanVerificationRequired("尚未完成验证")

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(scraper.browser, "get_context", get_context)
    monkeypatch.setattr(scraper, "_check_human", check_human)
    for name in ("_wait_ready", "_wait_data_ready", "_collect_sku_row_prices",
                 "_scroll_page", "_wait_detail_loaded"):
        monkeypatch.setattr(scraper, name, noop)
    monkeypatch.setattr(scraper, "_extract_dom", lambda page: noop())
    monkeypatch.setattr(scraper, "_extract_globals", lambda page: noop())
    monkeypatch.setattr(scraper, "parse_product", lambda raw, target: _complete_product())

    async def run():
        try:
            with pytest.raises(scraper.HumanVerificationRequired):
                await scraper.scrape_product(url)
            assert len(context.pages) == 1 and not context.pages[0].closed
            context.pages[0].verified = True
            product, _ = await scraper.scrape_product(url)
            assert product.title == "玩具"
            assert len(context.pages) == 1
            assert context.pages[0].closed
        finally:
            scraper._HUMAN_PAGES.clear()

    asyncio.run(run())
