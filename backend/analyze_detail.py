# -*- coding: utf-8 -*-
"""查移动端 modules 结构 + 详情描述模块的加载方式。"""
import io
import json
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

text = open('m_page.html', encoding='utf-8').read()
m = re.search(r'window\.__INIT_DATA\s*=\s*(\{.*?\})\s*[;<]', text, re.S)
data = json.loads(m.group(1))

print('modules:', type(data.get('modules')))
mods = data.get('modules')
if isinstance(mods, list):
    for mod in mods[:20]:
        if isinstance(mod, dict):
            print(' ', mod.get('name') or mod.get('type') or list(mod.keys())[:5])
elif isinstance(mods, dict):
    for k, v in list(mods.items())[:20]:
        print(' ', k)

print('hasMoreModules:', data.get('hasMoreModules'))

# 详情描述模块可能在 data 的某个 key 下
d = data.get('data') or {}
print('data keys:')
for k, v in d.items():
    vs = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    print(' ', k, len(vs), vs[:120].replace('\n', ' '))

# HTML 里搜详情图容器（rox/cmod 组件）
print()
print('=== description component tags in html:')
for pat in (r'<[^>]*description[^>]*>', r'cmod-odw-basic'):
    hits = re.findall(pat, text)
    for h in hits[:5]:
        print('  ', h[:150])
