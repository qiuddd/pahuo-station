"""实时采样 1688 商品页：捕获全部 XHR（含 URL），核对真实结构与销量字段。

用法：cd backend && python diag_1688_sample.py <offer_url>
输出：diag_sample_out.json（全量快照）+ 控制台分析摘要
"""
import asyncio
import json
import sys

sys.path.insert(0, ".")

from app.scrapers.alibaba1688 import browser  # noqa: E402


async def main(url: str):
    context = await browser.get_context()
    page = await context.new_page()
    captured = []

    async def on_response(resp):
        try:
            rt = resp.request.resource_type
            if rt in ("xhr", "fetch") and "1688.com" in (resp.url or ""):
                ct = (resp.headers or {}).get("content-type", "")
                if "json" in ct:
                    body = await resp.json()
                    captured.append({"url": resp.url, "body": body})
        except Exception:
            pass

    page.on("response", on_response)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_selector("body", timeout=10000)
        await asyncio.sleep(3)
        # 渐进滚动
        prev = 0
        for _ in range(30):
            await page.mouse.wheel(0, 1500)
            await asyncio.sleep(0.35)
            h = await page.evaluate("document.body.scrollHeight")
            if h == prev:
                break
            prev = h
        await asyncio.sleep(1.5)
        title = await page.title()
        content_len = len(await page.content())
        print("页面标题:", title)
        print("DOM 长度:", content_len)
        print("捕获 XHR 数:", len(captured))
    finally:
        await page.close()

    with open("diag_sample_out.json", "w", encoding="utf-8") as f:
        json.dump({"url": url, "captured": captured}, f, ensure_ascii=False)

    print("\n=== 捕获的 API 列表 ===")
    apis = []
    for c in captured:
        api = (c["body"] or {}).get("api") if isinstance(c["body"], dict) else None
        apis.append((api, c["url"][:100], len(json.dumps(c["body"], ensure_ascii=False))))
    for api, u, size in apis:
        print(f"api={api}  size={size}  {u}")

    # 搜销量相关 key
    hits = []

    def walk(node, path, depth=0):
        if depth > 14 or len(hits) > 60:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                kl = str(k).lower()
                if any(w in kl for w in ("sale", "trade", "sold", "repurchase",
                                         "paycnt", "paycount", "monthsell", "monthsale")):
                    hits.append((f"{path}.{k}", json.dumps(v, ensure_ascii=False)[:200]))
                walk(v, f"{path}.{k}", depth + 1)
        elif isinstance(node, list):
            for i, v in enumerate(node[:10]):
                walk(v, f"{path}[{i}]", depth + 1)

    for i, c in enumerate(captured):
        walk(c["body"], f"cap[{i}]")
    print("\n=== 销量相关字段命中 ===")
    for p, v in hits[:60]:
        print(p, "=>", v)
    print("总命中:", len(hits))


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else (
        "https://detail.1688.com/offer/931025898905.html")
    asyncio.run(main(target))
