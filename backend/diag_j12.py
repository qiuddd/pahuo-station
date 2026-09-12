"""诊断 job12 快照：aplus 区段与详情图/视频实际情况。"""
import glob
import json
import re

files = sorted(glob.glob(r"..\data\raw\A004\initial-*.json"))
path = files[-1]  # 最新一次（job12）
snap = json.load(open(path, encoding="utf-8"))
html = snap["html"]
out = [f"file: {path}", f"len: {len(html)}"]
marker = 'id="aplus_feature_div"'
out.append(f"aplus_feature_div: {html.count(marker)}")
out.append(f"aplus-media-library: {html.count('aplus-media-library-service-media')}")
m = re.search(r'id="aplus_feature_div"', html)
if m:
    seg = html[m.start():m.start() + 400000]
    srcs = re.findall(r'(https://m\.media-amazon\.com/images/S/aplus-media-library-service-media/[a-f0-9-]+\.[A-Za-z0-9_,]+)', seg)
    out.append(f"aplus seg UUID imgs: {len(srcs)} distinct={len(set(srcs))}")
mp4s = re.findall(r'(https://m\.media-amazon\.com/[^"\'\s<>]+?\.mp4[^"\'\s<>]*)', html)
out.append(f"mp4 total: {len(mp4s)}; distinct={len(set(mp4s))}")
# 区分 preview 和正式视频
prev = [u for u in set(mp4s) if 'preview' in u.lower() or '342X192' in u]
out.append(f"preview mp4: {len(prev)}")
for u in list(set(mp4s))[:6]:
    out.append("  " + u[:130])
open("diag_j12.txt", "w", encoding="utf-8").write("\n".join(out))
print("done")
