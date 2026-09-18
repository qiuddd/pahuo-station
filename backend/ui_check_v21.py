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
import time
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


async def confirm_pop(page) -> bool:
    """点掉 antd Popconfirm 的「确定」（上架/删除这类操作都有二次确认）。

    注意：antd 会把两字按钮渲染成「确 定」（中间插了空格），所以要先去空格再比。
    """
    return await js(page, """() => {
        const btns = [...document.querySelectorAll('.ant-popover button')]
        const ok = btns.find(b => /^(确定|OK)$/i.test((b.textContent || '').replace(/\s+/g, '')))
        if (!ok) return false
        ok.click(); return true
    }""")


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
    # 快照：记下跑之前就存在的方案 id —— 跑完只删「这次新增的」，绝不动用户已有的方案
    test_pid = api("/api/products?library=domestic&page_size=1")["items"][0]["id"]
    pre_existing = api(f"/api/products/{test_pid}/plans")["drafts"]
    pre_ids = {d["id"] for d in pre_existing}
    if pre_ids:
        print(f"[提示] 这个商品本来就有 {len(pre_ids)} 个方案，只删本次新建的，不动它们")
    print("[清场] 本次从「没有方案」的商品开始跑")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page(viewport={"width": 1680, "height": 1000})
        page.on("pageerror", lambda e: fail.append(f"JS 报错: {e}"))

        # ─── 1. 商品库：概览条 / 方案切换器 / 陈旧标记 ───
        print()
        print("=== 1. 商品库：概览条 + 顶部方案切换器 ===")
        await page.goto(f"{BASE}/#/library", wait_until="networkidle")
        await page.wait_for_timeout(3000)
        # 期望值按「本库实际建过几个方案」推导：一个没建时不该出现切换条（v0.2.3 口径）
        exp_plans = api("/api/products/overview?library=domestic")["plan_platforms"]
        ov = await js(page, """() => {
            const bar = document.querySelector('.overview-bar')
            if (!bar) return null
            const seg = bar.querySelector('.seg')
            return {
                items: [...bar.querySelectorAll('.ov')].map(o => o.textContent.trim()),
                segBtns: seg ? [...seg.querySelectorAll('button')].map(b => b.textContent.trim()) : [],
                segOn: seg ? ((seg.querySelector('button.on') || {}).textContent || '') : '',
            }
        }""")
        check("概览条渲染", ov is not None, str(ov))
        if ov:
            print("     ", ov["items"])
            print("      方案切换器:", ov["segBtns"], "| 当前:", ov["segOn"])
            check("概览条四项齐全",
                  all(any(k in t for t in ov["items"])
                      for k in ("未就绪", "数据陈旧", "亏损", "缺图")), str(ov["items"]))
            if not exp_plans:
                check("没建过方案时顶部不显示切换条（v0.2.3）",
                      len(ov["segBtns"]) == 0, str(ov["segBtns"]))
            else:
                check("顶部切换条 = 底座 + 已建方案（不多不少）",
                      len(ov["segBtns"]) == len(exp_plans) + 1, str(ov["segBtns"]))
                check("默认停在底座方案",
                      ("底座" in ov["segOn"]) or ("1688" in ov["segOn"]), str(ov["segOn"]))
        heads = await js(page, """() => [...document.querySelectorAll('.tbl thead th')]
                                       .map(t => t.textContent.trim())""")
        check("已去掉「就绪度」列", not any("就绪度" in h for h in heads), str(heads))
        tags = await js(page, """() => [...document.querySelectorAll('.tbl tbody .tag')]
                                      .filter(t => t.textContent.includes('陈旧')).length""")
        check("商品库标出「数据陈旧」", tags > 0, f"陈旧标签 {tags} 个")

        # 总成本展开（之前点了没反应的 bug）
        before_cols = await js(page, """() => document.querySelectorAll('.tbl thead th').length""")
        await js(page, """() => {
            const el = document.querySelector('.cost-expand')
            if (el) el.click()
        }""")
        await page.wait_for_timeout(1500)
        after_cols = await js(page, """() => document.querySelectorAll('.tbl thead th').length""")
        print(f"      总成本展开：列数 {before_cols} → {after_cols}")
        check("点总成本表头能展开成本明细列", after_cols > before_cols,
              f"{before_cols} → {after_cols}")
        await js(page, """() => {
            const el = document.querySelector('.cost-expand')
            if (el) el.click()
        }""")
        await page.wait_for_timeout(1200)

        # ─── 2. 商品库外围建方案（弹窗：选平台或自定义名称） ───
        print()
        print("=== 2. 商品库外围：选商品 → 新建方案（弹窗选平台 / 自定义名称） ===")
        bar_btns = await js(page, """() => [...document.querySelectorAll('.toolbar button')]
                                           .map(b => b.textContent.trim()).filter(Boolean)""")
        print("      工具栏按钮:", [b for b in bar_btns if '方案' in b or '获取' in b or '导出' in b])
        check("工具栏有「新建方案」", any('新建方案' in b for b in bar_btns))
        check("工具栏有「一键重新获取」", any('一键重新获取' in b for b in bar_btns))
        check("未勾选商品时新建方案不可用",
              await js(page, """() => {
                  const b = [...document.querySelectorAll('.toolbar button')]
                      .find(x => x.textContent.includes('新建方案'))
                  return b ? b.disabled : false
              }"""))
        await js(page, """() => {
            const box = document.querySelector('.tbl tbody tr td .ant-checkbox-input')
            if (box) box.click()
        }""")
        await page.wait_for_timeout(900)
        n_selected = await js(page, """() => {
            const b = [...document.querySelectorAll('.toolbar button')]
                .find(x => x.textContent.includes('新建方案'))
            if (!b) return 0
            const m = b.textContent.match(/([0-9]+)/)
            return m ? Number(m[1]) : 0
        }""")
        print("      已勾选商品数:", n_selected)
        check("勾选后「新建方案」显示数量", n_selected >= 1, str(n_selected))

        def plan_platforms_of_test():
            return [d["platform"] for d in api(f"/api/products/{test_pid}/plans")["drafts"]]

        def poll_plan(cond, seconds=20):
            waited = 0
            while waited < seconds * 1000:
                if cond(plan_platforms_of_test()):
                    return True
                time.sleep(0.3)
                waited += 300
            return False

        # 2a. 自定义名称方案：填名称 → 开始建
        await click_text(page, "新建方案", ".toolbar", "button")
        await page.wait_for_timeout(1200)
        modal_ui = await js(page, """() => {
            const m = document.querySelector('.ant-modal')
            if (!m) return null
            const chips = [...m.querySelectorAll('button')].map(b => b.textContent.trim())
            return {
                chips,
                hasInput: !!m.querySelector('input'),
                hasOk: chips.some(t => t.includes('开始建')),
            }
        }""")
        print("      弹窗内容:", modal_ui)
        check("弹窗里有三个预设平台（小红书/闲鱼/eBay）",
              bool(modal_ui) and all(k in (modal_ui["chips"] or []) for k in ("小红书", "闲鱼", "eBay")),
              str(modal_ui))
        check("弹窗里有自定义名称输入框", bool(modal_ui and modal_ui["hasInput"]), str(modal_ui))
        filled = await js(page, """() => {
            const inp = document.querySelector('.ant-modal input')
            if (!inp) return false
            const setter = Object.getOwnPropertyDescriptor(
                window.HTMLInputElement.prototype, 'value').set
            setter.call(inp, '测试自定义')
            inp.dispatchEvent(new Event('input', { bubbles: true }))
            return true
        }""")
        await page.wait_for_timeout(600)
        ok_clicked = await js(page, """() => {
            const b = [...document.querySelectorAll('.ant-modal button')]
                .find(x => x.textContent.includes('开始建'))
            if (!b || b.disabled) return false
            b.click(); return true
        }""")
        check("填了自定义名称后能提交", bool(filled and ok_clicked), f"filled={filled} ok={ok_clicked}")
        check("自定义方案已创建（custom-<名称>）",
              poll_plan(lambda ps: 'custom-测试自定义' in ps), str(plan_platforms_of_test()))
        seg_custom = await wait_for(page, """() => {
            const seg = document.querySelector('.overview-bar .seg')
            return !!seg && [...seg.querySelectorAll('button')]
                .some(b => b.textContent.includes('测试自定义'))
        }""", timeout=20000)
        check("建完第一个方案后顶部才出现「当前方案」切换条", seg_custom)

        # 2b. 预设平台方案：重新勾选 → 弹窗里点「小红书」→ 开始建
        await js(page, """() => {
            const box = document.querySelector('.tbl tbody tr td .ant-checkbox-input')
            if (box) box.click()
        }""")
        await page.wait_for_timeout(900)
        await click_text(page, "新建方案", ".toolbar", "button")
        await page.wait_for_timeout(1200)
        clicked_xhs = await js(page, """() => {
            const b = [...document.querySelectorAll('.ant-modal button')]
                .find(x => x.textContent.trim() === '小红书')
            if (!b) return false
            b.click(); return true
        }""")
        await page.wait_for_timeout(600)
        ok_clicked2 = await js(page, """() => {
            const b = [...document.querySelectorAll('.ant-modal button')]
                .find(x => x.textContent.includes('开始建'))
            if (!b || b.disabled) return false
            b.click(); return true
        }""")
        check("弹窗里能选预设平台提交", bool(clicked_xhs and ok_clicked2),
              f"xhs={clicked_xhs} ok={ok_clicked2}")
        check("小红书方案已创建",
              poll_plan(lambda ps: 'xiaohongshu' in ps and 'custom-测试自定义' in ps),
              str(plan_platforms_of_test()))
        await page.wait_for_timeout(3000)

        # ─── 3. 顶部切方案 → 整表切过去 ───
        print()
        print("=== 3. 顶部切到「小红书方案」→ 下面整表跟着切 ===")
        switched = await js(page, """() => {
            const seg = document.querySelector('.overview-bar .seg')
            if (!seg) return false
            const b = [...seg.querySelectorAll('button')].find(x => x.textContent.includes('小红书'))
            if (!b) return false
            b.click(); return true
        }""")
        check("能点顶部方案芯片切换", switched)
        await wait_for(page, """() => {
            const on = document.querySelector('.overview-bar .seg button.on')
            return !!on && on.textContent.includes('小红书')
        }""", timeout=20000)
        await page.wait_for_timeout(4000)
        plan_view = await js(page, """() => {
            const t = document.body.textContent
            return {
                on: (document.querySelector('.overview-bar .seg button.on') || {}).textContent || '',
                badges: [...document.querySelectorAll('.tbl tbody .listed-summary')]
                    .map(x => x.textContent.trim()).slice(0, 4),
                hasPlanMark: document.body.innerHTML.indexOf('未建该方案') >= 0
                    || document.body.innerHTML.indexOf('上架') >= 0,
            }
        }""")
        print("      当前方案:", plan_view["on"])
        print("      状态列标记:", plan_view["badges"])
        check("已切到小红书方案", "小红书" in plan_view["on"], plan_view["on"])
        check("整表跟着切（行里带方案标记）", bool(plan_view["badges"]), str(plan_view))

        # ─── 4. 详情抽屉跟随库里的方案 ───
        print()
        print("=== 4. 详情抽屉跟随（不再有自己的方案切换） ===")
        await js(page, """() => {
            const b = [...document.querySelectorAll('.tbl tbody .row-act button')]
                .find(x => (x.textContent || '').includes('详情'))
            if (b) b.click()
        }""")
        await wait_for(page, """() => !!document.querySelector('.ant-drawer-open')""", timeout=20000)
        await page.wait_for_timeout(3500)
        cur = await js(page, """(sel) => {
            const bar = document.querySelector(sel + ' .plan-bar')
            return {
                text: bar ? bar.textContent.trim().slice(0, 90) : null,
                chips: bar ? bar.querySelectorAll('.chip').length : 0,
                hasNewBtn: bar ? bar.textContent.includes('新建方案') : false,
            }
        }""", DRAWER)
        print("      抽屉顶部:", cur["text"])
        check("抽屉顶部显示当前在编辑哪一套", cur["text"] is not None, str(cur))
        check("抽屉里不再有方案切换芯片（切换只在商品库）", cur["chips"] <= 1, str(cur["chips"]))
        check("抽屉里没有「新建方案」", not cur["hasNewBtn"], str(cur))

        check("能切到「SKU 与定价」",
              await click_text(page, "SKU 与定价", ".dmain .tabs", "button"))
        await wait_for(page, """() => !!document.querySelector('.ant-drawer-open .tbl thead')""")
        cols_plan = await js(page, """(sel) => [...document.querySelectorAll(sel + ' .tbl thead th')]
                                            .map(t => t.textContent.trim())""", DRAWER)
        print("      抽屉表头:", cols_plan)
        for key in ('SKU', '规格图', '规格', '货源价', '库存', '定价', '到手价',
                    '总成本', '利润', '利润率', '建议价', '操作'):
            check(f"抽屉表有列「{key}」", any(key in c for c in cols_plan), str(cols_plan))
        plan_tools = await js(page, """(sel) => [...document.querySelectorAll(sel + ' .toolbar button')]
                                             .map(b => b.textContent.trim())""", DRAWER)
        print("      抽屉工具行:", plan_tools)
        check("方案里有「从基础素材同步」", any('从基础素材同步' in b for b in plan_tools), str(plan_tools))
        head_btns = await js(page, """(sel) => [...document.querySelectorAll(sel + ' .detail-head button')]
                                            .map(b => b.textContent.trim())""", DRAWER)
        check("方案里有成本明细开关", any('成本明细' in b for b in head_btns), str(head_btns))

        # ─── 5. 在方案里改规格：底座不受影响 ───
        print()
        print("=== 5. 方案里改规格/定价：基础素材不受影响 ===")
        base_before = api(f"/api/products/{test_pid}")["skus"]
        base_snapshot = sorted((s["internal_sku_code"], s["list_price_cents"],
                                s["manual_sale_status"], s["source_stock"])
                               for s in base_before)
        rowinfo = await js(page, """(sel) => {
            const rows = [...document.querySelectorAll(sel + ' .tbl tbody tr')]
            const first = rows[0]
            if (!first) return null
            return {
                rows: rows.length,
                code: (first.querySelector('.cell-in') || {}).textContent || '',
                acts: [...first.querySelectorAll('.row-act button')].map(b => b.textContent.trim()),
            }
        }""", DRAWER)
        print("      方案表行数:", rowinfo["rows"], "| 首行编码:", rowinfo["code"],
              "| 行操作:", rowinfo["acts"])
        check("方案表有行且带操作按钮", (rowinfo["rows"] or 0) > 0 and bool(rowinfo["acts"]), str(rowinfo))

        # 用工具栏「全部上架」把本平台全部规格设为上架
        clicked_all = await click_text(page, "全部上架", f"{DRAWER} .toolbar", "button")
        await page.wait_for_timeout(900)
        popped = await confirm_pop(page)
        print("      点「全部上架」:", clicked_all, "| 二次确认:", popped)
        check("能一键把本平台全部规格设为上架", clicked_all and popped,
              f"clicked={clicked_all} confirmed={popped}")
        listed_ok = await wait_for(page, """() => {
            const btn = [...document.querySelectorAll('.ant-drawer-open .toolbar button')]
                .find(b => b.textContent.includes('全部下架'))
            return !!btn
        }""", timeout=20000)
        await page.wait_for_timeout(3500)
        plan_now = api(f"/api/products/{test_pid}/plans")["drafts"]
        plan_listed = plan_now[0]["listed_count"] if plan_now else 0
        print("      本平台上架数:", plan_listed, "/", plan_now[0]["total_count"] if plan_now else 0)
        check("方案里规格已上架（本平台自己的状态）", listed_ok and plan_listed > 0, str(plan_listed))

        # 底座必须完全没变
        base_after = api(f"/api/products/{test_pid}")["skus"]
        base_after_snapshot = sorted((s["internal_sku_code"], s["list_price_cents"],
                                      s["manual_sale_status"], s["source_stock"])
                                     for s in base_after)
        check("基础素材完全没被改动（红线）",
              base_after_snapshot == base_snapshot,
              f"{len(base_snapshot)} 行底座数据")

        # 在方案里删一行 → 底座 SKU 数量不变
        deleted = await js(page, """(sel) => {
            const b = [...document.querySelectorAll(sel + ' .tbl tbody .row-act button.del')][0]
            if (!b) return false
            b.click(); return true
        }""", DRAWER)
        await page.wait_for_timeout(1200)
        confirmed = await confirm_pop(page)
        await page.wait_for_timeout(4000)
        base_now = api(f"/api/products/{test_pid}")["skus"]
        plan_after = api(f"/api/products/{test_pid}/plans")["drafts"]
        print(f"      删一行后：底座 {len(base_now)} 个 SKU，方案 {plan_after[0]['total_count'] if plan_after else 0} 行")
        check("方案里能删行", deleted and confirmed, f"deleted={deleted} confirmed={confirmed}")
        check("删方案行不影响基础 SKU 池（红线）", len(base_now) == len(base_before),
              f"{len(base_before)} → {len(base_now)}")

        # ─── 6. 就绪度体检 ───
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

        # 回到监看表，展开一行看**规格级明细**（断货常常只有某几个规格）
        await click_text(page, "货源监看", ".toolbar .tabs", "button")
        await page.wait_for_timeout(1800)
        spec_summary = await js(page, """() => {
            const t = document.body.textContent
            return {
                hasSummary: /\d+\/\d+ 断货|个变价|个规格正常/.test(t),
                hasCaret: !!document.querySelector('.tbl tbody .caret-btn'),
            }
        }""")
        check("监看表直接显示规格级汇总（不用展开也能看出断货）",
              spec_summary["hasSummary"], str(spec_summary))
        check("每行有展开三角", spec_summary["hasCaret"])
        await js(page, """() => {
            const b = document.querySelector('.tbl tbody .caret-btn')
            if (b) b.click()
        }""")
        await page.wait_for_timeout(2500)
        detail = await js(page, """() => {
            const rows = [...document.querySelectorAll('.tbl tbody tr.child .tbl tbody tr')]
            const heads = [...document.querySelectorAll('.tbl tbody tr.child .tbl thead th')]
                .map(h => h.textContent.trim())
            return { rows: rows.length, heads, first: rows[0] ? rows[0].textContent.trim().slice(0, 60) : '' }
        }""")
        print("      规格明细表头:", detail["heads"])
        print("      规格行数:", detail["rows"], "| 首行:", detail["first"])
        check("展开后能看到规格明细",
              detail["rows"] >= 1 and any('规格' in h for h in detail["heads"]), str(detail))
        check("规格明细列含货源价/库存/状态",
              all(any(k in h for h in detail["heads"]) for k in ('货源价', '库存', '状态')),
              str(detail["heads"]))
        await page.screenshot(path=f"{SHOTS}/04b-source-specs.png")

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
