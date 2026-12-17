# 爬货小站 — 项目协作约定（AGENTS.md）

选品工具：1688 / 亚马逊商品采集、成本预估与定价，为小红书铺货做数据准备。单机运行，后端 FastAPI 托管前端（http://127.0.0.1:8000）。

## 常用命令

```powershell
cd backend  ; python -m pytest          # 单元测试（改代码必跑）
cd backend  ; python ui_check_v21.py    # 浏览器实机检查（改界面必跑；需先起后端，脚本自己清场）
cd backend  ; python -m uvicorn app.main:app --host 127.0.0.1 --port 8000   # 后端
cd frontend ; npm run build             # 前端构建（含 tsc 类型检查）
cd frontend ; npm run dev               # 前端热更新调试（5173，代理到 8000）
```

日常启动走根目录 `启动爬货小站.bat`（桌面有同名快捷方式）；调试细节、排查表见 [DEVELOPMENT.md](DEVELOPMENT.md)。

## 文档权威

- 使用说明：README.md；开发维护唯一权威：DEVELOPMENT.md；需求唯一标准：根目录 PRD 文档
- 改动涉及架构 / 流程 / 使用方式时，必须同步更新对应文档

## 开发红线（历史教训，动代码前先看）

1. 定价口径：**加成率 = 利润 ÷ 总成本**（不是 ÷ 到手价）；改 `pricing/engine.py` 必跑 pytest
2. 汇率方向：CNY→外币是**乘法**；金额一律 CNY 分（int cents）存储；展示币种**只由顶栏选择器决定**（含详情抽屉 SKU 表，勿再按方案币种自动切换——v0.2.4）
3. 商品库 / 海外商品库共用 `ProductLibrary`，Route 必须加 key 防串库
4. 详情抽屉与商品库表格**列序必须一致**；SKU 规格逐字段分行编辑，禁止拼接一行文本
5. 1688 规格图防盗链必须本地落盘走 `/files/`；PC 详情组件取不到时优先用 PC 页面内嵌
   `detailUrl` 获取详情图，移动端 SSR 只作回退（曾被风控拦截）
6. 采集一律限速（条间隔 10s），Firecrawl 配额 1000 次/月要珍惜；1688 使用可见持久化浏览器，
   人机验证保留当前商品页等人工接管，未验证完就继续暂停，绝不自动跳下一条或转云端；
   1688 导入缺必需字段/素材下载失败不入库，货源重采数据缺失不写回
6a. 1688 采购价**只取商品页每个规格行右侧的显示价格**；多维规格须切换筛选项补齐全部 SKU。
    接口价、阶梯价、新人价、代发区价格均不得回填采购价；任一 SKU 行价无法唯一匹配就视为缺失。
7. 改已有数据库表结构需写迁移（勿只靠 create_all）
8. **「基础素材」行为必须完全不变**：平台能力只写 `draft_*` 表，不动 Product/ProductSku/ProductImage 记录
9. **平台方案 = 底座的整套副本**（v0.2.1 口径）：`draft_skus` 是 `product_skus` 的完整镜像，
   方案里改价/换图/改规格/删行都只影响本方案；**基础 SKU 池永远是全量事实**，底座新增规格靠「从基础素材同步」补
10. **方案在商品库顶部切换**（v0.2.2 用户口径）：顶部选中哪个方案，整表就按那个方案出数据
    （商品库列表接口的 platform 参数 → draft_service.serialize_product_plan）；
    详情抽屉**只跟随、不自己切**，抽屉里也没有新建方案的入口
10b. **方案全部由用户自己新建**（v0.2.3 用户口径）：默认进来只有 1688 原方案，
    **绝不预置/批量代建平台方案**；顶部切换条只在建过方案后出现（数据源 `overview.plan_platforms`）；
    新建方案弹窗选小红书/闲鱼/eBay 或自定义名称（落库 `custom-<名称>`，
    净化用 `sanitize_dir_name`，显示名用 `draft_label`、规则兜底 `template_for_draft`）
11. **抽屉里所有写操作必须走模式路由包装**（`saveSkuRow` / `saveBulkStatus` / `removeSkuRows` /
    `uploadSkuImage` / `saveInfoField`）；直接调 `patchSku.mutate` 会写到基础素材去
12. **素材包文件名净化规则，导出与传回必须同一套**（`sanitize_spec_value()`），否则归位全对不上
13. **重新采集绝不覆盖 `work_*` 工作数据**：只写 `source_*`；源站已无的规格只记变更、不删本地 SKU。
    **唯一例外**（v0.2.6）：工作标题/描述与刷新前的原始文案**一字不差**（= 导入后从未人工编辑）
    时跟着刷新——否则风控英文页留下的脏标题永远修不掉；改过一个字就绝不覆盖。
    v0.2.12 补：货源页签每行「采集」（`scrape_offer_to_product`，换货源配套）同走此规则，
    **本地素材（主图/规格图/详情图/视频）永远不在重采范围内**；非主货源采集顺带切主，
    端点必须 async def（红线 17）
14. **跨境成本项默认全部关闭**：关闭时不参与计算也不显示；动了成本规则要确认现有利润数字没变
15. 前端文件是 **CRLF 行尾**：**别用 `sed -i` 改**（会整篇翻成 LF、diff 冒出几千行噪音）
16. **商品属性 / 包装信息只从页面 HTML 的模块取**（v0.2.5）：`#productAttributes` 与
    `#productPackInfo`（接口 JSON 里没有），只在详情抽屉展示、不进商品库外围列表；
    **列名原样保留**（有的商品只有重量一列），前端按 `headers` 动态渲染，别写死列
17. **批量刷新（RefreshRunner）改动注意**：端点必须 `async def`（同步 def 被丢进线程池、
    没有事件循环，`create_task` 直接炸）；异常类按真实模块路径导入（`app.scrapers.*.scraper`
    与 `*.browser`）——写错名字时后台任务会静默死在第一行 import，表现为「队列一直 idle」
18. **上传类接口两个易错点**（v0.2.6 一次修掉两条）：后端 service 大多是**同步**函数，
    别对着它们写 `await`（`/api/assets/upload` 因此 500 了很久）；前端 `api.upload()` 的
    文件字段名默认是 `file`，批量上传那个接口要 `files`，名字不匹配后端直接 422
19. **给"方案不存在就退回/清空"这类兜底加判断前，先确认数据已加载**：按当前方案取数的接口
    在切换瞬间会短暂为空，拿空值判断会把用户刚切过去的方案弹回底座（v0.2.6 踩过一次，
    v0.2.0 的「新建方案后跳回基础素材」是同一类）
20. **规则按方案各存一套**（v0.2.9）：`pricing_rule_definitions.platform` = `base`（基础素材/1688 方案）
    或平台码；**每个方案一整套规则**（可增删改、启用停用、多值基准），
    新方案首次使用时由 `pricing_service.ensure_plan_rules` 从 base 深拷贝一套。
    编辑入口**只有**商品库工具栏的「参数覆盖」弹窗（= 方案规则编辑器，作用范围 = 该方案全部商品），
    设置页里已无规则区块。**商品级覆盖（`product_rule_overrides`）已整体取消**——
    不要再引入「个别商品单独设参数」的概念，界面上也没有勾选框。
    v0.2.10 补：**内置项（带 `system_key` 的成本 13 条 + 无 key 的优惠 3 条）也允许删除**，
    两组操作列一致；删错的回退路是 `POST /api/pricing-rules/restore-defaults`
    （`restore_builtin_rules`，按 key 或「分组+名称」判重补回，已有的不动）
21. **列表 / 概览条 / 详情 / 就绪度 / 试算必须同一套规则口径**：统一用
    `pricing_service.rules_for_platform(db, platform)`（一个方案一套，查一次即可，**禁止在商品循环里查库**）
    ＋ `product_service.serialize_for_view`（列表与概览共用）。以前列表用纯全局规则，导致
    「概览条说亏 3 个、点进去只有 1 个」这类对不上；改这块必跑 `tests/test_plan_rules_v29.py`。
    导出 xlsx 固定用 base 那一套（`export_service.build_workbook`）。
    **方案隔离两条硬约束（v0.2.10）**：①`serialize_for_view` **绝不按行回落 base 规则**——
    商品没建该方案也按当前视图那套算（否则 1688 改开关会牵动 eBay 数字）；
    ②`load_definitions` 只在「该平台压根没建过方案」才回落 base，方案在就出自己那套（删空也是空）。
    v0.2.11 补：统计行「库存总成本」（`stock_total_cost_cents`）也从这同一份序列化汇总
    （Σ 库存×单件总成本），**别给它另写一套算法**——否则又出现「胶囊数字和总成本列对不上」
22. **写规则的接口必须校验 platform 归属**（`settings_api._get_rule_of_platform`）：
    拿 base 的规则 id 在方案视图里改，会**静默改到底座**、而且界面看不出来——
    不匹配一律 400。删方案时只在「该平台已无任何方案」才清规则集
    （`drop_plan_rules_if_unused`），base 那一套永远不动
23. **方案视图只显示已建该方案的商品**（v0.2.11 用户口径，覆盖 v0.2.10「未建方案的行也按
    当前方案试算」）：`list_products` / `overview_counts` 在方案模式下按 `plan_map` 过滤掉
    没建方案的商品；删除方案（单行/批量）即从视图消失。要建方案回「1688 方案」视图勾选新建。
    守门用例：`test_plan_rules_v29.py::test_unplanned_rows_do_not_follow_base_rules`、`tests/test_v211.py`
24. **抽屉库存单元格用 `StockInput`，别改回「无 onChange 的受控 InputNumber」**（v0.2.11）：
    旧写法失焦时 antd 重置输入框、`onBlur` 读旧值直接 return，Enter 也没绑——库存永远存不上；
    且库存列胶囊必须用**紧凑形态**（`<StockTag compact>`，不带数字），否则 78px 输入框会被
    胶囊挤剩 5px（列宽 168 就是给「输入框 + 紧凑胶囊」留的）。`ui_check_v21.py` §4b 守着
25. **一键翻译只动方案、必须走 urllib**（v0.2.11）：`translation_service` 只写 `draft_*` 表
    （标题/副标题/描述/规格名值），只翻含中文的文本；gtx 通道**禁止改成 httpx**
    （httpx 请求指纹会被 Google 判 429，urllib 直连稳定 200）。按钮只在方案平台
    `market ≠ CN` 时出现（`ProductLibrary.translateAvailable`）。
    v0.2.12 补：按钮是**单按钮**（不再弹三选，模式自动推导）；
    AI 重写走 `localization_service`（DeepSeek-V4-Flash，key 在 `data/llm_key.txt`），
    **同样必须走 urllib**、只写 `draft_*` 表；护栏（禁用词回退/标题截断/规格行数校验/
    敏感品类拦截）在 `_validate_output`，改这块必跑 `tests/test_v212.py`。
    v0.2.12 后补：**翻译分工（单按钮不再弹三选）**——标题/副标题/描述/规格走
    DeepSeek AI 改写；**商品属性/包装信息走 Google gtx 逐字段直译**
    （`translation_service.translate_texts` 批量通道），副本**强制无中文**：
    逐字段重建结构 + 终检 CJK，仍带中文的整块不写（回落底座）；
    AI 模式范围不含属性/包装（AI 会漏翻中文，参数类内容不允许——实测品牌/
    尺寸清单/数量词残留）；模式按方案平台自动推导（ebay→ebay_au，亚马逊系→amazon_au）。
    敏感词表**禁止单字**（「弹」误杀过弹力球）。
    v0.2.12 再补：**规格值被改写（人工/翻译/AI）必须同步 `draft_images.spec_value`**
    （`sync_spec_image_values`），否则规格图在抽屉/导出/传回/上架包全部失配——
    素材服务按 `_draft_value_map` 归一历史值兜底（旧中文值行/旧命名文件都能认），
    传回重建与孤儿清理也按归一值比对；同包重传=整类重建幂等，
    batch_id 带 uuid 后缀防同秒碰撞。改这块必跑
    `test_import_draft_twice_is_idempotent` / `test_translated_spec_values_bridge_export_and_import`

## 环境与版本管理

- Python 3.11 + FastAPI + SQLAlchemy(SQLite) + Playwright；React 18 + antd 5 + Vite
- `data/` 整体不进 git（含 `firecrawl_key.txt` 密钥）；`frontend/dist/`、`node_modules/`、`__pycache__/` 不进 git
- 提交信息用中文一句话；远端为私有仓库（qiuddd），git 推拉走本机代理 `http://127.0.0.1:7897`
- 对接 1688 / 亚马逊页面结构的改动，先采样核对真实结构（参考 backend 下 diag_/probe_ 脚本），结构不确定先停，不猜参数
- 界面上「每页条数」按屏幕高度自适应、表格宽度自适应，**不要再写死 13 条**
- **版本号唯一来源是根目录 `VERSION` 文件**（`backend/app/main.py` 里不再硬写版本号）；
  改版本号 = 改 `VERSION` + `frontend/package.json` + 在 `CHANGELOG.md` 顶部加一条，然后 `git tag -a vX.Y.Z` 并**单独推送标签**
  （`git push origin vX.Y.Z`）。全流程见 [DEVELOPMENT.md](DEVELOPMENT.md) §6
