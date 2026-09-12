"""对比 A003 两次快照。"""
import glob
import json
import re

for f in sorted(glob.glob(r"..\data\raw\A003\initial-*.json")):
    raw = json.load(open(f, encoding="utf-8"))
    html = raw.get("html", "")
    print("==", f)
    print("  keys:", list(raw.keys()), "| html len:", len(html))
    print("  priceAmount:", re.findall(r'"priceAmount"\s*:\s*([\d.]+)', html)[:3])
    print("  $ numbers:", re.findall(r'\$\s?([\d,]{2,8}\.\d{2})', html)[:5])
    print("  productTitle:", "productTitle" in html, "| apex:", "apex" in html)
