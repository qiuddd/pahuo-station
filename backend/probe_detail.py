# -*- coding: utf-8 -*-
"""看 detailUrl 返回的原始内容。"""
import asyncio
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.path.insert(0, '.')

DETAIL_URL = 'https://itemcdn.tmall.com/1688offer/icoss381014061617597fc654038bae'


async def main():
    from app.scrapers.alibaba1688 import browser
    context = await browser.get_context()
    # 带 referer 请求（模拟移动端详情页内嵌）
    resp = await context.request.get(
        DETAIL_URL, timeout=30000,
        headers={'Referer': 'https://m.1688.com/offer/1053772217896.html'})
    body = await resp.text()
    print('status:', resp.status, 'len:', len(body))
    print('content-type:', resp.headers.get('content-type'))
    print('=== body:')
    print(body[:2000])

asyncio.run(main())
