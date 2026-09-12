"""跨平台采集公共工具。"""
import re


def parse_sales_count(text) -> int | None:
    """销量文案 → 数字：'4.3万+' → 43000；'100+' → 100；'100以内' → 100；
    '1.2K' → 1200；'12,345' → 12345。无法解析返回 None。"""
    if not text:
        return None
    t = str(text).strip()
    m = re.search(r"([\d.]+)\s*万", t)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.search(r"([\d.]+)\s*[kK]", t)
    if m:
        return int(float(m.group(1)) * 1000)
    m = re.search(r"\d[\d,]*", t)
    if m:
        try:
            return int(m.group(0).replace(",", ""))
        except ValueError:
            return None
    return None
