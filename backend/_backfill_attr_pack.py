"""一次性维护脚本：用**本地快照**补齐存量商品的「商品属性 / 包装信息」（v0.2.5）。

为什么需要它：这两个模块加得比较晚，存量商品的 source_attr_table_json /
source_packaging_json 是空的；而这两项是商品的**静态事实**，本地 data/raw/ 的快照里
已经带着完整模块（采集时就落盘了），直接重新解析即可补齐——不联网、不触发 1688 风控、
不消耗 Firecrawl 额度。之后正常「重新采集」也会自动带上这两项。

用法（在 backend 目录下）：
    python _backfill_attr_pack.py            # 只补空字段（默认，安全）
    python _backfill_attr_pack.py --force    # 全部按快照重写（⚠️ 见下）

⚠️ 快照只在**首次导入**时落盘，之后的「重新采集」不会更新它。所以 `--force` 是拿
「导入那天的页面」覆盖，可能比库里现有的（实采更新的）数据更旧——只在确认快照是最新的时用。
"""
import glob
import json
import sys

from sqlalchemy import select

from app.config import RAW_DIR
from app.db import SessionLocal
from app.models import Product
from app.scrapers.alibaba1688.parsers import (extract_attr_module_from_html,
                                              extract_pack_module_from_html)


def latest_snapshot(code: str):
    files = sorted(glob.glob(str(RAW_DIR / "domestic" / code / "initial-*.json")))
    return files[-1] if files else None


def main() -> int:
    force = "--force" in sys.argv
    db = SessionLocal()
    try:
        products = db.execute(
            select(Product).where(Product.source_platform == "1688")
            .order_by(Product.product_code)).scalars().all()
        filled_attr = filled_pack = 0
        skipped: list[str] = []
        for p in products:
            need_attr = force or not p.source_attr_table_json
            need_pack = force or not p.source_packaging_json
            if not (need_attr or need_pack):
                continue
            path = latest_snapshot(p.product_code)
            if not path:
                skipped.append(f"{p.product_code}（无本地快照）")
                continue
            try:
                raw = json.loads(open(path, encoding="utf-8").read())
            except (OSError, ValueError) as e:
                skipped.append(f"{p.product_code}（快照读取失败：{e}）")
                continue
            html = raw.get("html") or ""
            attr = extract_attr_module_from_html(html)
            pack = extract_pack_module_from_html(html)
            if need_attr and (attr["items"] or attr["highlights"]):
                p.source_attr_table_json = json.dumps(attr, ensure_ascii=False)
                filled_attr += 1
            if need_pack and (pack["rows"] or pack["headers"]):
                p.source_packaging_json = json.dumps(pack, ensure_ascii=False)
                filled_pack += 1
            if not (attr["items"] or pack["rows"]):
                skipped.append(f"{p.product_code}（快照里没有这两个模块）")
        db.commit()
        total = len(products)
        print(f"国内商品 {total} 个：补齐商品属性 {filled_attr} 个、包装信息 {filled_pack} 个")
        for s in skipped:
            print("  跳过：", s)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
