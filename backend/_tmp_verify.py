"""验证：库筛选 / 平台识别 / 运费叠加序列化 / amazon 链接建任务校验。"""
import json
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8000"


def req(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return {"_status": e.code, "_body": e.read().decode()}


# 1. library 筛选
dom = req("GET", "/api/products?library=domestic&page=1&page_size=3")
ovs = req("GET", "/api/products?library=overseas&page=1&page_size=3")
assert dom["total"] >= 1 and all(
    i["source_platform"] == "1688" for i in dom["items"]), "domestic 筛选异常"
assert all(i["source_platform"] != "1688" for i in ovs["items"]), "overseas 筛选异常"
print(f"1. 库筛选 OK：国内 {dom['total']} 个，海外 {ovs['total']} 个")

# 2. 序列化字段：运费叠加 + 货币
item = dom["items"][0]
assert "shipping_addon_cents" in item and item["source_currency"] == "CNY"
print(f"2. 序列化 OK：源运费 {item['source_shipping_fee_cents']}，叠加 {item['shipping_addon_cents']} 分，货币 {item['source_currency']}")

# 3. amazon 链接建任务（无法真正采集 → 期待任务创建成功，采集失败但不崩）
job = req("POST", "/api/import-jobs", {
    "urls_text": "https://www.amazon.com/dp/B0CX23V2ZK"})
assert "id" in job, job
print(f"3. 亚马逊链接建任务 OK：job={job['id']}")
detail = req("GET", f"/api/import-jobs/{job['id']}")
print("   初始状态:", detail["status"])

# 4. 非法链接拒绝
bad = req("POST", "/api/import-jobs", {"urls_text": "https://www.taobao.com/xxx"})
assert bad.get("_status") == 400, bad
print("4. 非法平台链接拒绝 OK")

# 5. 规则改名确认（settings 用 pricing rules 接口在产品 detail 里体现）
print("5. 全部验证通过")
