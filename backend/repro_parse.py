"""用 job12 快照 html 复现 _parse_static_html，看 detail_images 是否解析出来。"""
import glob
import json

files = sorted(glob.glob(r"..\data\raw\A004\initial-*.json"))
snap = json.load(open(files[-1], encoding="utf-8"))
html = snap["html"]

from app.scrapers.amazon.scraper import _parse_static_html  # noqa: E402

p = _parse_static_html(html, "https://www.amazon.com/dp/B0D4VDT8TH", "B0D4VDT8TH")
lines = []
if p is None:
    lines.append("PARSE NONE")
else:
    lines.append(f"main={len(p.main_images)} detail={len(p.detail_images)} video={bool(p.video_url)}")
    if p.video_url:
        lines.append("video_url: " + p.video_url[:120])
    lines.append(f"skus={len(p.skus)}")
open("repro.txt", "w", encoding="utf-8").write("\n".join(lines))
print("done")
