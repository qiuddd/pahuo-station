# 爬货小站 — 开发与维护手册（DEVELOPMENT.md）

> 本文件是开发与维护问题的**唯一权威**；使用说明见 [README.md](README.md)，需求唯一标准见根目录 PRD 文档。
> 文档版本：2026-09-14（1688 风控英文页拦截 + 表格冻结/分区配色 + starlette 版本上限）

---

## 1. 架构与模块职责

单机 C/S 架构：FastAPI 后端（127.0.0.1:8000）同时提供 API、本地图片服务与前端静态托管；React 前端构建产物由后端托管，实现单 URL 访问。所有数据落在项目根 `data/`（SQLite + 图片文件）。

```
frontend/ (React 18 + TS + antd 5 + Vite)
  src/api/          client.ts(axios 封装) hooks.ts(TanStack Query) types.ts
  src/pages/        ProductLibrary(商品库/海外商品库共用,路由需带key)
                    ImportPage(导入任务) SettingsPage(设置)
                    ProductDetailDrawer(详情抽屉=查看+整理一体) ImageManager
  src/components/   EditablePrice(币种换算编辑) EditableText RuleOverrides StatusTag
  src/utils/        currency.tsx(三币种上下文) format.ts
  dist/             构建产物，由后端托管（git 忽略，克隆后需先构建）

backend/app/
  main.py           FastAPI 入口：lifespan 初始化、CORS、/files 静态托管、SPA fallback
                    （SPA catch-all 必须最后注册，且拦截 api/files/assets/docs 前缀）
  config.py         全部路径常量（PROJECT_ROOT/data/...）、端口 8000、默认运营参数
  db.py             SQLAlchemy 引擎与 SessionLocal（SQLite，CNY 分存储）
  models/           catalog.py(Product/ProductSku/ProductImage/Category/Supplier)
                    imports.py(ImportJob/ImportJobItem/SourceSnapshot)
                    pricing.py(规则定义/商品级覆盖)  base.py
  api/              路由层：products skus images categories import_jobs settings_api
  services/         业务层：import_service(任务编排/限速) product_service
                    pricing_service pricing 无关的 settings_service
                    exchange_rate_service(每日抓汇率) backup_service(每日备份)
                    code_service(商品编码 A001…)
  pricing/engine.py 定价引擎（核心口径见 README §4.4，改动必须跑 pytest）
  scrapers/
    alibaba1688/    browser.py(Playwright 持久化 profile+有头接管) scraper.py(就绪等待+PC detailUrl)
                    parsers.py(解析：XHR blob+内嵌 script JSON；标题/规格图/销量/阶梯去重
                               + 风控英文页闸门 is_english_only/find_risk_markers)
                    reliable.py(可靠采集入口：重试+Firecrawl兜底+check_completeness完整性校验)
                    selectors.py models.py
    amazon/         browser.py scraper.py（Firecrawl 优先+本地回退；销量=月售/评分人数）
    ebay/           browser.py(回退通道) scraper.py（Firecrawl 主通道+Schema 解析；本地无头直连 403）
    firecrawl_client.py  Firecrawl 云端采集客户端（海外主通道/1688 兜底+配额查询）
    common.py       parse_sales_count 等跨平台工具
  images/downloader.py   图片本地落盘（规格图防盗链必须本地化）
  migrations.py     启动时 SQLite 加列迁移（改已有表必须在此登记，勿只靠 create_all）
  logging_setup.py  日志到 data/logs/app.log
```

**分层原则**：API 层只做参数校验与调用 service；解析逻辑只在 `scrapers/*/parsers.py`；金额一律 CNY 分（int cents），展示层再换算币种。

**界面样式约定（2026-09-14，对齐飞书/Excel 观感）**：所有表格统一加 `className="dense-table"`，
样式集中在 `src/index.css`。四件事：

1. **冻结**：商品库表格用 antd `scroll={{x, y:'calc(100vh - 268px)'}}` —— 设了 `y` 后 antd 把表头
   拆成独立表头表、表体自己滚动，表头因此常驻；工具栏（`.lib-toolbar`，sticky）在外层天然不动。
   **不要试图用 CSS 给表头加 `position: sticky`**：`.ant-table-content` 的 `overflow-y` 是 hidden，
   表头 sticky 会被困在这个不滚动的容器里而完全失效（已实测）。
   横向固定列：左「选择/图片/货号」+ 右「操作」，保证横向滚到成本列时仍认得出是哪一行。
   固定列必须自带不透明底色（index.css 已按分组色/分组行/折叠行/悬停态分别处理），否则会透底。
   抽屉里的 SKU 表同样给了 `y`，改抽屉布局时留意这个高度预算（当前 `calc(100vh - 330px)`）。
2. **列分区着色**：按含义分四区，列上挂 `col-price`（价格，浅蓝）/ `col-cost`（成本费用与成本明细，浅橙）/
   `col-profit`（利润，浅绿）/ `col-hint`（优惠、建议价，浅灰），每区首列再加 `group-start`（左侧分隔竖线）。
   新增列要归到合适的区；新增的成本明细列已在 `costDetailColumns` 里统一挂 `col-cost`。
3. **数字配色**：用语义 class 而不是行内样式 —— `.price-source`（货源价）/`.price-ship`（运费）/
   `.price-list`（定价）/`.price-final`（到手价）/`.price-cost`（总成本）/`.price-hint`（优惠、建议价）/
   `.price-none`（未定价），利润与利润率仍按 `marginColor` 随加成率红绿。
4. **折叠提示行**：「展开其余 N 个规格」按钮渲染在**第 4 列（商品标题）**，`withMoreRowColspan`
   的 colSpan 锚点也在 index 3 —— 因为左侧 3 列（选择/图片/货号）是固定列，
   按钮若继续留在货号列，合并跨列会与固定定位冲突（表现为整行空白）。改列序时这两处必须同步。

分类/状态两类下拉用 `.cat-tint-N`（分类按 id 取色）与 `.st-<状态>`（上架绿 / 未上架灰 / 下架红 / 暂停橙）
做彩色芯片，分类为空时不加 tint（避免空值也染色）。

**静态资源缓存**：`main.py` 的 SPA fallback 对 `index.html` 输出 `Cache-Control: no-cache`。
`index.html` 不带内容哈希，被浏览器缓存住会导致重新构建后页面仍引用旧 assets ——
表现为「改了样式但界面没变」（2026-09-14 实际踩过）。改 `main.py` 后需**重启后端**才生效。

---

## 2. 关键流程生命周期

### 2.1 启动流程（`main.py` lifespan）
1. `ensure_dirs()` 建齐 data 子目录
2. `Base.metadata.create_all` 建表（幂等，新表自动创建；**改已有表结构需手写迁移**，参考 `backend/_migrate.py` 的临时做法）
3. `ensure_defaults` 写入默认设置 → `auto_backup_on_startup` 每天首次启动备份 SQLite（保留 N 份）
4. 异步抓取当日汇率（open.er-api.com；失败沿用旧值并 warning）
5. 退出时关闭 1688 / 亚马逊 Playwright 浏览器

### 2.2 导入任务流程
1. 前端粘贴 URL 列表 → `POST /api/import-jobs`（自动识别平台：1688 / 亚马逊 / eBay）
2. `import_service` 逐条执行，**条间隔 10 秒限速**（防风控 / 省 Firecrawl 配额）；支持暂停 / 继续 / 取消
3. 1688：`reliable.scrape_product_reliable` —— 本地 Playwright 最多 2 次（就绪等待数据接口 + 完整性择优）→
   失败/不完整时 Firecrawl 兜底 1 次（设置页开关，默认开）→ 返回缺失清单
4. 亚马逊：Firecrawl 云端优先（rawHtml + 滚动触发懒加载）→ 失败回退本地 Playwright；变体逐 ASIN 抓价（间隔 10s）
5. eBay：Firecrawl 主通道（本地无头 403）→ 本地 Playwright 回退；描述图从 itm.ebaydesc.com iframe 单独请求
6. 落库：Product/SKU/图片记录 + 源数据快照（SourceSnapshot）；图片经 `images/downloader.py` 本地落盘到
   `data/products/{domestic|overseas}/{货号}/`（图片按库分桶）；采集缺项时任务条目标记
   `partial`（error_code=incomplete_data），**失败的原始页面也落盘** `data/raw/failed-{offerId}/`
7. 落库后前端展示货号 = **分类字母 + 4 位序号**（国内/海外各自独立计数，规则见 README §5.1）；
   商品改到设了字母的分类时 `renumber_product` 自动重编（SKU 码/图片目录/快照路径同步改名）

### 2.3 定价流程
- 口径红线：**成本加成率 = 利润 ÷ 总成本**；建议最低价用二分搜索 + 按步长向上取整
- 总成本含**源运费**（商品级 `source_shipping_fee_cents`，2026-09-13 起计入；真实运费 = 源运费 + 运费叠加）。
  引擎各函数带该可选参数（不传=不计，向后兼容），调用方（商品序列化 / 建议价试算 / 批量自动定价 / 导出表格）
  都要透传；建议价缓存键需含运费（导出用 (货源价, 运费) 元组）
- 全局规则（设置页）+ 商品级覆盖（RuleOverrides）；改 `pricing/engine.py` 必须跑 `python -m pytest`

### 2.4 日常启停
- 启动：双击桌面「爬货小站」快捷方式（或项目根 `启动爬货小站.bat`）→ 服务窗口保持开启，浏览器自动打开 http://127.0.0.1:8000
- 停止：关闭服务黑窗口即可；重复双击脚本不会起第二个实例（健康检测后只开页面）

---

## 3. 调试方式

```powershell
# 后端开发启动（带日志输出）
cd backend ; python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 前端热更新模式（另开终端；API/图片自动代理到 8000）
cd frontend ; npm run dev        # http://localhost:5173

# 后端单元测试（engine / parsers / services / API）
cd backend ; python -m pytest

# API 自文档
# 浏览器打开 http://127.0.0.1:8000/docs（FastAPI Swagger）
```

- **日志**：`data/logs/app.log`（未处理异常、汇率失败、备份失败都会留痕）
- **采集诊断脚本**：backend 根下 `diag_1688_sample.py`（1688 实时采样：抓 XHR+HTML 并分析销量字段）、
  `probe_detail.py`、`analyze_detail.py`、`repro_parse.py`、`diag_j12.py` 等为历次排查采样脚本；
  采集失败的原始数据自动存 `data/raw/failed-*/`，可直接离线分析
- **解析测试 fixture**：`tests/fixtures/1688/product_2026_09.json` 来自 2026-09 真实页面采样，
  页面结构变化导致解析失败时，先用 diag 脚本重新采样、更新 fixture 与解析器
- **数据库检查**：直接用 SQLite 工具打开 `data/app.db`（WAL 模式，有 -wal/-shm 副文件属正常）；
  改已有表结构在 `app/migrations.py` 登记，启动时自动加列
- **环境变量**：本工具暂无专属调试开关；未来新增统一用 `PAHUO_XXX=1` 命名并登记到本节

---

## 4. 常见问题排查

| 现象 | 排查与处理 |
|---|---|
| 商品列表被截断 / 只显示一个商品 | 商品库表格行由"商品级 rowSpan + SKU 行折叠"构成：**表格禁用了 antd 前端分页**（pagination={false}，改用下方商品级 Pagination，PAGE_SIZE=13）。若见商品被从中间切断，检查是否误恢复了 Table 内置分页或改动 `withMoreRowColspan` 的折叠行 colSpan 逻辑 |
| 在列表页界面上改了值却“没保存” | 外围表格已改为**只读**（编辑只在详情抽屉），如果看到列表里能编辑，说明改动被回退；另外**改完后端 PATCH/新增字段必须重启服务**才生效（旧进程会忽略新字段并返回 200，看起来像"改了没生效"） |
| 抽屉里建议价看不到 / 要横向拖动 | 抽屉宽度用 `width="94%"`（跟随屏幕）；若在小屏（<1400px）仍放不下属正常。抽屉 SKU 表列宽合计约 1500（矩阵分组模式约 1600），改动列宽时留意 `scroll={{x}}` 与实际列宽之和的匹配 |
| 抽屉 SKU 表没出现颜色分组条 / 想恢复平铺 | 分组条只在「矩阵型规格」商品出现：全部 SKU **恰好两个规格字段**、第一维度有 ≥2 个取值且存在 ≥2 行的组（ProductDetailDrawer 的 `skuGroups` 检测）。单维度商品（每个规格独立）刻意保持平铺；矩阵商品也可用「分组显示」开关切回平铺 |
| 外围「已上架 x/y 款」不刷新 | 款式级状态存在 `product_skus.manual_sale_status`（2026-09 加列迁移），抽屉开关改后 invalidate products/product 查询；若列表没更新检查该 invalidate 是否被移除 |
| SKU / 颜色芯片顺序和 1688 页面不一致 | 顺序来自采集快照 `skuProps`（product_service 的 `sort_skus_by_page_order`，读取时排序、按文件 mtime 缓存）；快照缺失或结构变了会**静默回退数据库原顺序**，不猜排序。A0003 等历史快照记录的路径多写了几层库目录，`_load_snapshot_file` 会回退到 `raw/<库>/<货号>/` 按同名/最新 initial-*.json 兜底 |
| 库存改了但状态标签没变 | 库存状态由 `stock_status(stock, low_stock_threshold)` 计算；单独改库存与一键同步都会联动重算，若不符检查设置页低库存阈值 |
| 双击启动后浏览器打不开 / 页面打不开 | 看 8000 端口是否被占用：`netstat -ano \| findstr :8000`；换进程 PID 用任务管理器结束，或重启电脑后再试 |
| 1688 导入弹浏览器窗口等人操作 | 正常流程（触发了人机验证/登录墙）：在弹出的有头窗口完成验证/登录，回到导入页点「继续」；**不要关那个弹窗**；若弹窗是空白页（about:blank），点「继续」重试通常即可通过 |
| 1688 导入结果标「数据不完整」 | 商品已入库，缺什么看导入页说明；可在详情抽屉「补下载缺失图片」，或删除后重导（会走 Firecrawl 兜底） |
| 亚马逊导入很慢 | 正常：优先 Firecrawl 云端 + 逐条限速 10 秒；变体多时更久。可点导入页 Firecrawl 配额查看剩余次数 |
| eBay 导入没详情图 | 多数 eBay 描述是纯文本，无图属正常（完整性检查已按平台适配，不标缺失） |
| Firecrawl 剩余次数变橙 | 免费档 1000 次/月已接近用完；等下月刷新或在 firecrawl.dev 升级；未配置 key 时检查 `data/firecrawl_key.txt`（一行纯 key） |
| 1688 解析全失败 / 标题乱 | 大概率页面结构又变了：跑 `diag_1688_sample.py <链接>` 采样，对照 `data/raw/failed-*/` 更新 parsers 与测试 fixture |
| **国内商品标题/规格变成英文** | 命中 1688 风控：1688 把访客按「海外」对待，返回**全球版英文页**（页面里有 `Automatically switched to Global and English` 提示，标题/规格被机翻、币种变 USD，并夹带 x5sec 滑块）。判定特征：页面 HTML 含 `x5secdata` / `_____tmd_____/punish`（正常商品页为 0，已采样核对）。已有两道防线：`scraper._check_human` 命中即转人工验证；`parsers.parse_product` 加了语言闸门（1688 来源标题无中文 → 抛 `global_english_page` / `english_title`，拒绝入库）。存量脏数据处理：**删除该商品后重新导入**（采集时会弹窗要求过验证）。回归测试：`tests/test_parsers_2026_09.py`（fixture `fixtures/1688/global_english_2026_09.json` 为真实风控页截取） |
| 服务起不来 / pytest 收集就报 `Router.__init__() got an unexpected keyword argument 'on_startup'` | starlette 被升到 1.x，与 fastapi 0.115 不兼容（应用无法导入）。修：`python -m pip install "starlette>=0.40,<0.47"`，requirements.txt 已加该上限防再犯。注意：**正在运行的服务内存里是旧版**，所以会出现「旧进程正常、重启就崩」，排查时别被迷惑 |
| 滑块怎么拖都提示「验证失败」 | 浏览器环境已被 1688 风控拉黑（拖对了也失败）。在设置页打开「跳过 1688 人工验证」，采集改走 Firecrawl 云端通道 |
| 1688 云端采集缺主图/规格图 | 页面版本差异：SKU 容器外壳可能是 `skuModel`（非 `skuSelectorBizModel`），主图/运费在同级节点。解析器已兼容（`extract_sku_container_from_html` + `parse_selector_fields_from_html`）；若又出现，用快照复现并更新 parser |
| 导入任务一直「采集中」不动 | 重启服务会杀掉正在跑的采集任务（数据库仍记 running 但无进程执行）。对卡住的条目点「重试」即可重新拉起 |
| 图片破图 | 1688 规格图有防盗链，必须走本地落盘 `/files/`；详情抽屉里点「补下载缺失图片」 |
| 价格显示异常 / 换算不对 | 确认汇率方向：外币 = CNY × rate（乘法）；设置页切手动汇率后分别填 AUD/USD |
| 库存/价格改了没保存 | 价格单元格失焦后才提交；详情抽屉内改动即时保存，注意看右上角提示 |
| 数据库损坏 / 误删 | 设置页备份列表点「还原」即可恢复到该时点（还原前自动做 pre-restore 安全备份）；也可从备份目录手动取 zip；删除的商品在 `data/trash/` |
| 还原报「文件被占用」 | Windows 下还原需要替换 app.db，正在采集/导出时句柄未释放会失败（服务端已自动回滚，数据不变）。等采集结束再还原。还原前服务端会 `engine.dispose()` 释放连接池（backup_service.`_dispose_engine`） |
| 点「选择…」没弹文件夹窗口 | 目录选择走 tkinter 原生对话框（`system_dialogs.pick_folder`，在线程池线程里建临时 Tk root 置顶弹出）。窗口已开时再点返回 409（同一时刻只允许一个）；报 500 检查 Python 是否带 tkinter |
| python 命令找不到 | 用 `py -m uvicorn ...` 替代，或重装 Python 3.11 勾选 Add to PATH |
| 货号没有按分类字母开头 | 分类字母在「设置→商品分类」点分类标签设置；改商品到该分类时自动重编（序号保留升 4 位） |
| 改货号/分类后图片 404 | 货号重编（renumber_product）会同步：目录改名 + 规格图文件名（{货号}-{序号}.jpg）+ SKU/主图/详情图/视频的数据库路径 + 快照路径。历史上一次迁移漏改了规格图文件名与视频路径（海外 A0001/A0002 规格图 404、三个旧商品视频打不开），2026-09-13 已修复存量并补齐重编逻辑；若再现用「补下载缺失图片」或核对 data/products/ 下文件名与库路径是否一致 |

---

## 5. 发布检查清单

改动代码后按顺序执行，**全绿才算完成**：

1. `cd backend && python -m pytest` —— 单元测试全部通过
2. 前端有改动时：`cd frontend && npm run build` —— 构建成功（顺带做 TS 类型检查）
3. 触及主流程/界面：按 README §8 手工回归要点过一遍（建议价试算、三币种编辑、成本明细展开、SKU 增删改、图片导出）
4. 触及采集：触发一次真实导入回归（注意配额）
5. `git add -A && git commit`（中文一句话）；可用版本打 tag
6. 涉及架构/流程/使用方式变化：同步更新 README.md / DEVELOPMENT.md / AGENTS.md

---

## 6. 版本管理与备份约定

- `data/` 整体不进 git（运行数据 + `firecrawl_key.txt` 密钥）；`frontend/dist/`、`node_modules/`、`__pycache__/` 不进 git
- 远端建议私有仓库（GitHub 账号 qiuddd，走本机代理 7897）
- 每日自动备份仅覆盖 SQLite 主库；图片目录 `data/products/` 不在备份范围，整盘备份时需一并保留
