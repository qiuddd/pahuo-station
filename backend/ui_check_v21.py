"""V2.1 上架前准备工作台 —— 浏览器实机检查。

前端没有单元测试，这个脚本就是前端的验证手段：真开一个 Chromium，把 v0.2.0 的功能点
走一遍并断言 DOM（DOM 断言比截图可靠）。跑之前要先启动后端：

    cd backend ; python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
    python ui_check_v21.py

**它会自己清场**：开始时删掉测试商品上已有的平台方案，结束时删掉自己建的方案，
不会留下残留数据。截图落在项目根 `ui_verify/`（已在 .gitignore 里）。

写这个脚本时踩过的坑（下次加检查项时注意）：
- 这个项目的 antd 按钮用 locator.click() 常 actionability 超时 → 一律走页面内 element.click()
- 同名 class 在外围表格和抽屉里都有 → 抽屉内的断言必须 scope 到 .ant-drawer-open
- 规格表第 1 列是「批量选择」框，「本平台上架」在第 9 列（操作走行尾的「上架/不上架」按钮最稳）
- 刚新建方案的瞬间 plans 还是旧数据 → 要轮询等方案芯片出现，不能死等固定时间
"""
import asyncio
import json
import sys
import urllib.request

from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:8000"
DRAWER = ".ant-drawer-open"
SHOTS = "../ui_verify"

ok_count = 0
fail: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok_count
    if cond:
        ok_count += 1
        print(f"  [OK] {name}")
    else:
        fail.append(f"{name} :: {detail}")
        print(f"  [FAIL] {name} :: {detail}")


def api(path: str, method: str = "GET"):
    req = urllib.request.Request(f"{BASE}{path}", method=method)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


async def js(page, script: str, arg=None):
    return await page.evaluate(script, arg)


async def click_text(page, text: str, scope: str, tag: str = "*") -> bool:
    return await js(page, """([sel, txt]) => {
        const nodes = [...document.querySelectorAll(sel)]
        const el = nodes.find(n => (n.textContent || '').trim().includes(txt))
        if (!el) return false
        el.click(); return true
    }""", [f"{scope} {tag}".strip(), text])


async def wait_for(page, script: str, arg=None, timeout=15000) -> bool:
    """轮询等待 DOM 条件成立（比死等固定时间稳）。"""
    waited = 0
    while waited < timeout:
        if await js(page, script, arg):
            return True
        await page.wait_for_timeout(300)
        waited += 300
    return False


async def main() -> int:
    # 清场：删掉测试商品上已有的平台方案，保证从「没有方案」开始跑
    test_pid = api("/api/products?library=domestic&page_size=1")["items"][0]["id"]
    for d in api(f"/api/products/{test_pid}/plans")["drafts"]:
        api(f"/api/drafts/{d['id']}", "DELETE")
        print(f"[清场] 删除残留方案 {d['platform_label']} id={d['id']}")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page(viewport={"width": 1680, "height": 1000})
        page.on("pageerror", lambda e: fail.append(f"JS 报错: {e}"))

        # ─── 1. 商品库 ───
        print("\n=== 1. 商品库：概览条 / 就绪度列 / 陈旧标记 ===")
        await page.goto(f"{BASE}/#/library", wait_until="networkidle")
        await page.wait_for_timeout(3000)
        ov = await js(page, """() => {
            const bar = document.querySelector('.overview-bar')
            if (!bar) return null
            return {
                items: [...bar.querySelectorAll('.ov')].map(o => o.textContent.trim()),
                platformSelect: !!bar.querySelector('.ant-select'),
            }
        }""")
        check("概览条渲染", ov is not None, str(ov))
        if ov:
            print("     ", ov["items"])
            check("概览条四项齐全",
                  all(any(k in t for t in ov["items"])
                      for k in ("未就绪", "数据陈旧", "亏损", "缺图")))
            check("概览条带平台切换", ov["platformSelect"])
        heads = await js(page, """() => [...document.querySelectorAll('.tbl thead th')]
                                       .map(t => t.textContent.trim())""")
        check("表头有「就绪度」列", any("就绪度" in h for h in heads))
        tags = await js(page, """() => [...document.querySelectorAll('.tbl tbody .tag')]
                                      .filter(t => t.textContent.includes('陈旧')).length""")
        check("商品库标出「数据陈旧」", tags > 0, f"陈旧标签 {tags} 个")
        await click_text(page, "未就绪", ".overview-bar", "button.ov")
        await page.wait_for_timeout(2200)
        on = await js(page, """() => document.querySelectorAll('.overview-bar .ov.on').length""")
        check("点概览项进入筛选态", on >= 1, f"active={on}")
        await click_text(page, "未就绪", ".overview-bar", "button.ov")
        await page.wait_for_timeout(2000)

        # ─── 2. 抽屉 + 平台切换器 ───
        print("\n=== 2. 详情抽屉：平台方案切换器 ===")
        opened = await js(page, """() => {
            const b = [...document.querySelectorAll('.tbl tbody .row-act button')]
                .find(x => (x.textContent || '').includes('详情'))
            if (!b) return false
            b.click(); return true
        }""")
        check("能打开详情抽屉", opened)
        await wait_for(page, """() => !!document.querySelector('.plan-bar')""")
        bar = await js(page, """() => [...document.querySelectorAll('.plan-bar .chip')]
                                     .map(c => c.textContent.trim())""")
        check("顶部有平台切换器", len(bar) >= 2, str(bar))
        check("含「基础素材」", any("基础素材" in c for c in bar))
        check("含「新建方案」", any("新建方案" in c for c in bar))
        base_tabs = await js(page, """() => [...document.querySelectorAll('.dmain .tabs button')]
                                           .map(b => b.textContent.trim())""")
        print("      基础素材页签:", base_tabs)
        check("基础素材页签保持原有四项",
              any("基本信息" in t for t in base_tabs) and any("SKU 与定价" in t for t in base_tabs)
              and any(t.startswith("图片") for t in base_tabs)
              and any("参数覆盖" in t for t in base_tabs))
        check("新增素材包/体检/货源页签",
              any("素材包" in t for t in base_tabs) and any("体检" in t for t in base_tabs)
              and any("货源" in t for t in base_tabs))
        await page.screenshot(path=f"{SHOTS}/01-base-planbar.png")

        # ─── 3. 新建方案 ───
        print("\n=== 3. 新建平台方案 ===")
        await click_text(page, "新建方案", ".plan-bar", "button.chip")
        await page.wait_for_timeout(1500)
        avail = await js(page, """() => [...document.querySelectorAll('.ant-dropdown-menu-item')]
                                      .map(x => x.textContent.trim())""")
        print("      可选平台:", avail)
        check("下拉里列出未建方案的平台", len(avail) >= 1, str(avail))
        picked = await js(page, """() => {
            const item = document.querySelector('.ant-dropdown-menu-item')
            if (!item) return false
            item.click(); return true
        }""")
        check("能选平台新建方案", picked, str(avail))
        plan_ready = await wait_for(page, """() => {
            const t = [...document.querySelectorAll('.dmain .tabs button')]
                .map(b => b.textContent).join(' ')
            return t.includes('规格上架')
        }""", timeout=30000)
        check("方案创建后页签切成方案视图", plan_ready)
        chip_ready = await wait_for(page, """() => {
            const chips = [...document.querySelectorAll('.plan-bar .chip')].map(c => c.textContent)
            return chips.some(c => /\\d+\\/\\d+/.test(c))
        }""", timeout=20000)
        chips = await js(page, """() => [...document.querySelectorAll('.plan-bar .chip')]
                                        .map(c => c.textContent.trim())""")
        print("      方案芯片（含上架数与分数）:", chips)
        check("方案芯片显示上架数与就绪度分数", chip_ready, str(chips))
        plan_tabs = await js(page, """() => [...document.querySelectorAll('.dmain .tabs button')]
                                           .map(b => b.textContent.trim())""")
        print("      方案模式页签:", plan_tabs)

        # ─── 4. 规格上架子集 ───
        print("\n=== 4. 规格上架子集（F2 核心） ===")
        check("能切到「规格上架」页签",
              await click_text(page, "规格上架", ".dmain .tabs", "button"))
        await wait_for(page, """() => !!document.querySelector('.subset-bar')""")
        sub = await js(page, """(sel) => {
            const bar = document.querySelector(sel + ' .subset-bar')
            if (!bar) return null
            const scope = document.querySelector(sel)
            return {
                segs: [...bar.querySelectorAll('.seg button')].map(b => b.textContent.trim()),
                pill: (bar.querySelector('.pill') || {}).textContent || '',
                btns: [...bar.querySelectorAll('button')].map(b => b.textContent.trim()).filter(Boolean),
                checks: scope.querySelectorAll('.tbl tbody input[type=checkbox]').length,
                rows: scope.querySelectorAll('.tbl tbody tr').length,
                headCheck: !!scope.querySelector('.tbl thead input[type=checkbox]'),
                matrixChips: scope.querySelectorAll('.matrix-bar .chip').length,
            }
        }""", DRAWER)
        check("规格上架工具行渲染", sub is not None, str(sub))
        if sub:
            print("      三视图:", sub["segs"], "| 计数:", sub["pill"])
            print("      抽屉内行数:", sub["rows"], "勾选框:", sub["checks"],
                  "矩阵芯片:", sub["matrixChips"])
            check("有三视图（全部/已上架/未上架）", len(sub["segs"]) == 3)
            check("总视图数字 = 表内行数",
                  f"全部 {sub['rows']}" in " ".join(sub["segs"]), str(sub["segs"]))
            check("表头显示「本平台已上架 x / y」", "本平台已上架" in sub["pill"], sub["pill"])
            check("每行有勾选框", sub["checks"] >= sub["rows"], f"{sub['checks']}/{sub['rows']}")
            check("表头有全选", sub["headCheck"])
            check("有颜色芯片（整组勾选）", sub["matrixChips"] > 1, str(sub["matrixChips"]))
            for key in ("全部上架", "全部不上架", "排除断货", "采纳建议价"):
                check(f"批量快捷：{key}", any(key in b for b in sub["btns"]),
                      str([b for b in sub["btns"] if b][:10]))
        cols = await js(page, """(sel) => {
            const tr = document.querySelector(sel + ' .tbl tbody tr')
            return tr ? tr.querySelectorAll('td').length : 0
        }""", DRAWER)
        check("规格表列完整（勾选/编码/图/规格/货源价/库存/定价/建议价/上架/操作）",
              cols == 10, f"{cols} 列")

        # 把一个规格从本平台移出（点操作列的「不上架」——第 1 列是批量选择框，别点错）
        before = await js(page, """(sel) => (document.querySelector(sel + ' .subset-bar .pill')||{}).textContent||''""", DRAWER)
        clicked_unlist = await js(page, """(sel) => {
            const b = [...document.querySelectorAll(sel + ' .tbl tbody .row-act button')]
                .find(x => (x.textContent || '').trim() === '不上架')
            if (!b) return false
            b.click(); return true
        }""", DRAWER)
        check("能点「不上架」把规格从本平台移出", clicked_unlist)
        changed = await wait_for(page, """([sel, prev]) => {
            const now = (document.querySelector(sel + ' .subset-bar .pill')||{}).textContent||''
            return now !== prev
        }""", [DRAWER, before], timeout=15000)
        after = await js(page, """(sel) => (document.querySelector(sel + ' .subset-bar .pill')||{}).textContent||''""", DRAWER)
        check("取消后「本平台已上架」计数减少", changed, f"{before} → {after}")
        grey = await js(page, """(sel) => document.querySelectorAll(sel + ' .tbl tbody tr.sku-unlisted').length""", DRAWER)
        check("未上架行灰显但仍在表里（规格没被删）", grey > 0, f"灰显 {grey} 行")
        await click_text(page, "未上架", f"{DRAWER} .subset-bar .seg", "button")
        await page.wait_for_timeout(1600)
        unlisted = await js(page, f"""() => document.querySelectorAll('{DRAWER} .tbl tbody tr').length""")
        check("「未上架」视图只显示未上架规格", 1 <= unlisted < (sub["rows"] if sub else 99),
              f"{unlisted} 行")
        await click_text(page, "全部", f"{DRAWER} .subset-bar .seg", "button")
        await page.wait_for_timeout(1200)
        await page.screenshot(path=f"{SHOTS}/02-spec-subset.png")

        # ─── 5. 就绪度体检 ───
        print("\n=== 5. 就绪度体检（F10/F16/F17） ===")
        await click_text(page, "体检", ".dmain .tabs", "button")
        see = await wait_for(page, """() => document.querySelectorAll('.ready-row').length >= 9""",
                            timeout=25000)
        ready = await js(page, """() => ({
            score: (document.querySelector('.card .ready-pill')||{}).textContent||null,
            items: [...document.querySelectorAll('.ready-row')].map(r => ({
                ok: r.className.includes('ok'),
                text: r.textContent.trim().replace(/\\s+/g,' ').slice(0,52),
            })),
            imgCard: document.body.textContent.includes('图片体检'),
            txtCard: document.body.textContent.includes('标题与文案检查'),
        })""")
        check("就绪度 9 项检查全部渲染", see and len(ready["items"]) == 9,
              f"实际 {len(ready['items'])}")
        if see:
            print(f"      分数: {ready['score']}")
            for it in ready["items"]:
                print(f"        {'✓' if it['ok'] else '✗'} {it['text']}")
        check("体检页有图片体检卡片", ready["imgCard"])
        check("体检页有文案检查卡片", ready["txtCard"])
        await page.screenshot(path=f"{SHOTS}/03-readiness.png")

        # ─── 6. 素材包 ───
        print("\n=== 6. 素材包页签（F4/F5/F6） ===")
        await click_text(page, "素材包", ".dmain .tabs", "button")
        await page.wait_for_timeout(2000)
        asset = await js(page, """(sel) => {
            const scope = document.querySelector(sel) || document
            const t = scope.textContent
            return {
                target: (scope.querySelector('.pill.blue')||{}).textContent||'',
                export: t.includes('导出素材包'),
                import: t.includes('批量传回'),
                batch: t.includes('多个商品一起传回'),
                clear: t.includes('全部清空'),
                specNaming: t.includes('按规格值命名'),
                undo: t.includes('撤销'),
            }
        }""", DRAWER)
        check("能看到传回目标", "当前目标" in asset["target"], asset["target"])
        check("有导出素材包", asset["export"])
        check("有批量传回 + 预览", asset["import"])
        check("有多商品一起传回", asset["batch"])
        check("有清空/上传", asset["clear"])
        check("说明按规格值命名规则", asset["specNaming"])
        check("有撤销入口", asset["undo"])

        # ─── 7. 货源页签 ───
        print("\n=== 7. 抽屉内「货源」页签（F12） ===")
        await click_text(page, "货源", ".dmain .tabs", "button")
        await page.wait_for_timeout(2200)
        off = await js(page, """(sel) => {
            const scope = document.querySelector(sel)
            const t = scope ? scope.textContent : ''
            return {
                primary: t.includes('主货源'),
                add: t.includes('加一家货源'),
                refresh: t.includes('重新采集主货源'),
                rows: scope ? scope.querySelectorAll('.tbl.auto tbody tr').length : 0,
            }
        }""", DRAWER)
        check("有主货源标记", off["primary"])
        check("能加货源", off["add"])
        check("能重新采集", off["refresh"])
        check("货源行渲染", off["rows"] >= 1, f"{off['rows']} 行")

        # ─── 8. 关闭抽屉 ───
        print("\n=== 8. 关闭抽屉 ===")
        await js(page, """(sel) => {
            const b = document.querySelector(sel + ' .detail-head .back-btn')
            if (b) b.click()
        }""", DRAWER)
        check("能关闭抽屉", await wait_for(page, """() => !document.querySelector('.ant-drawer-open')"""))

        # ─── 9. 货源监看页 ───
        print("\n=== 9. 货源监看页（F7/F8/F9） ===")
        await page.goto(f"{BASE}/#/sources", wait_until="networkidle")
        await page.wait_for_timeout(3000)
        mon = await js(page, """() => {
            const t = document.body.textContent
            return {
                seg: !!document.querySelector('.seg'),
                tabs: [...document.querySelectorAll('.toolbar .tabs button')].map(b => b.textContent.trim()),
                rows: document.querySelectorAll('.tbl tbody tr').length,
                refreshBtn: t.includes('刷新选中'),
                manualNote: t.includes('限速') || t.includes('10 秒'),
                cols: ['货源价', '较上次', '运费', '上游库存', '上游状态', '上次采集时间']
                    .filter(c => t.includes(c)),
            }
        }""")
        print("      页签:", mon["tabs"])
        check("货源监看页有国内/海外切换", mon["seg"])
        check("有「货源监看 / 变更记录」两个页签", len(mon["tabs"]) == 2, str(mon["tabs"]))
        check("一行一个货源（有数据行）", mon["rows"] >= 1, f"{mon['rows']} 行")
        check("列齐全（价/涨跌/运费/库存/状态/时间）", len(mon["cols"]) >= 5, str(mon["cols"]))
        check("有「刷新选中」批量按钮", mon["refreshBtn"])
        check("说明限速机制", mon["manualNote"])
        check("能切到变更记录页签",
              await click_text(page, "变更记录", ".toolbar .tabs", "button"))
        await page.wait_for_timeout(1800)
        chg = await js(page, """() => [...document.querySelectorAll('.tbl thead th')]
                                      .map(h => h.textContent.trim())""")
        check("变更记录表头正确", "严重度" in " ".join(chg), str(chg))
        await page.screenshot(path=f"{SHOTS}/04-source-monitor.png")

        # ─── 10. 供应商页 ───
        print("\n=== 10. 供应商页（F13） ===")
        await page.goto(f"{BASE}/#/suppliers", wait_until="networkidle")
        await page.wait_for_timeout(2500)
        sup = await js(page, """() => {
            const t = document.body.textContent
            return {
                heads: [...document.querySelectorAll('.tbl thead th')].map(h => h.textContent.trim()),
                health: t.includes('近30天涨价') || t.includes('近 30 天涨价'),
            }
        }""")
        check("供应商页表头含商品数/采集次数/健康度",
              all(any(k in h for h in sup["heads"]) for k in ("名下商品", "累计采集", "涨价")),
              str(sup["heads"]))
        check("有备注列", any("备注" in h for h in sup["heads"]))
        check("有健康度说明", sup["health"])
        await page.screenshot(path=f"{SHOTS}/05-suppliers.png")

        # ─── 11. 设置页 ───
        print("\n=== 11. 设置页（F11/F15/平台配置） ===")
        await page.goto(f"{BASE}/#/settings", wait_until="networkidle")
        await page.wait_for_timeout(2800)
        st = await js(page, """() => {
            const t = document.body.textContent
            return {
                rounding: t.includes('售价取整方式'),
                staleDays: t.includes('数据陈旧阈值'),
                defaultPlatform: t.includes('就绪度默认平台'),
                crossGroup: t.includes('跨境成本（未启用）'),
                platformCard: t.includes('平台方案定义'),
                crossCollapsed: !document.querySelector('.cross-group .tbl'),
                crossCount: (document.querySelector('.cross-group .n')||{}).textContent||'',
            }
        }""")
        check("有取整方式选择", st["rounding"])
        check("有数据陈旧阈值", st["staleDays"])
        check("有就绪度默认平台", st["defaultPlatform"])
        check("有「跨境成本（未启用）」分组", st["crossGroup"])
        check("跨境分组默认收起（不干扰日常）", st["crossCollapsed"], str(st["crossCollapsed"]))
        print("      跨境分组:", st["crossCount"])
        check("有平台方案定义卡片", st["platformCard"])
        await click_text(page, "跨境成本（未启用）", ".cross-group", ".hd")
        await page.wait_for_timeout(1500)
        cross = await js(page, """() => {
            const rows = [...document.querySelectorAll('.cross-group .tbl tbody tr')]
            return {
                count: rows.length,
                names: rows.map(r => r.querySelector('td').textContent.trim()),
                configs: [...document.querySelectorAll('.cross-group button')]
                    .map(b => b.textContent.trim()).filter(x => x.startsWith('配置')),
                switchesOff: [...document.querySelectorAll('.cross-group .ant-switch')]
                    .filter(s => !s.classList.contains('ant-switch-checked')).length,
            }
        }""")
        print("      跨境成本项:", cross["names"])
        print("      多值配置按钮:", cross["configs"])
        check("跨境成本项齐全（≥7 项）", cross["count"] >= 7, f"{cross['count']} 项")
        check("按重量/市场/平台的项有「配置」按钮", len(cross["configs"]) >= 2, str(cross["configs"]))
        check("跨境项默认全部关闭", cross["switchesOff"] >= 7, f"关闭 {cross['switchesOff']} 个")
        await page.screenshot(path=f"{SHOTS}/06-settings-cross.png")

        # ─── 12. 清场 ───
        print("\n=== 12. 清理测试中新建的方案 ===")
        for d in api(f"/api/products/{test_pid}/plans")["drafts"]:
            api(f"/api/drafts/{d['id']}", "DELETE")
            print(f"      已删除：{d['platform_label']} id={d['id']}")
        check("测试方案已清理", len(api(f"/api/products/{test_pid}/plans")["drafts"]) == 0)

        await browser.close()
    return 0


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as e:  # noqa: BLE001
        print(f"\n!!! 脚本异常：{e}")
        sys.exit(1)
    print(f"\n=== 通过 {ok_count} 项 ===")
    if fail:
        print(f"!!! 失败 {len(fail)} 项：")
        for f in fail:
            print("  -", f)
        sys.exit(1)
    print("全部通过")
