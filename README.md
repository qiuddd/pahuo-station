# 爬货小站 — 第一阶段开发完毕 README

> 1688 / 亚马逊商品采集、成本预估与小红书铺货工具
> 需求唯一标准：《1688 商品采集、成本预估与小红书铺货工具 — 完整 PRD - 技术实施规格 V1.0.md》
> 文档版本：2026-09-12（第一阶段验收通过 + 海外商品库 / Firecrawl 云端采集 + 一键启动）
> 开发与维护问题以 [DEVELOPMENT.md](DEVELOPMENT.md) 为唯一权威

---

## 1. 项目简介

本地单机运行的选品工具：从 1688 采集商品（标题/主图/详情图/规格图/SKU/阶梯价/运费等），
从亚马逊采集海外商品（标题/主图/详情图/视频/变体规格与价格），
本地图片落盘、成本预估与定价建议、多币种展示（CNY/AUD/USD），为后续小红书铺货做数据准备。

- 后端：Python 3.11 + FastAPI + SQLAlchemy（SQLite）+ Playwright（chromium）+ Firecrawl API
- 前端：React 18 + TypeScript + Ant Design 5 + Vite + TanStack Query + React Router
- 单 URL 访问：后端托管 `frontend/dist`，日常使用只需打开 <http://127.0.0.1:8000>

---

## 2. 快速启动

**日常使用（推荐）**：双击桌面的「爬货小站」快捷方式（或项目根目录的 `启动爬货小站.bat`）——
程序自动启动，约 10 秒后浏览器自动打开 <http://127.0.0.1:8000>。
弹出的黑色服务窗口可最小化但不要关闭（关闭它 = 停止程序）；已在运行时再双击只会打开页面，不会重复启动。

**手动启动（开发调试用）**：

```powershell
# 后端（项目根目录）
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 前端开发模式（热更新，另开终端）
cd frontend
npm run dev          # http://localhost:5173，API 代理到 8000

# 前端构建（生产单 URL 模式，构建后由后端托管）
cd frontend
npm run build
```

首次启动自动完成：建表、写入默认设置、每日自动备份、抓取最新汇率。

### Firecrawl（海外商品云端采集，可选但推荐）

把 API key（`fc-` 开头，[firecrawl.dev](https://firecrawl.dev) 控制台获取，免费档 1000 次/月）存入：

```
data/firecrawl_key.txt    # 一行纯 key
```

配置后亚马逊导入优先走云端采集（不占本地、不触发亚马逊本机风控）；未配置自动走本地浏览器。

### 依赖安装

```powershell
cd backend  ; pip install fastapi uvicorn sqlalchemy httpx playwright python-multipart
python -m playwright install chromium
cd frontend ; npm install
```

---

## 3. 目录结构

```
爬货小站/
├─ backend/app/
│  ├─ main.py                  # FastAPI 入口、CORS、静态托管、SPA fallback
│  ├─ config.py                # 数据目录、端口、默认运营参数
│  ├─ db.py / logging_setup.py
│  ├─ api/                     # 路由：products skus images categories import_jobs settings_api
│  ├─ models/                  # catalog(Product/Sku/Image/Category/Supplier) imports pricing
│  ├─ pricing/engine.py        # 定价引擎（加成率、成本、利润、建议价）
│  ├─ scrapers/alibaba1688/    # browser(无头+接管) scraper parsers selectors models
│  ├─ images/downloader.py     # 主图/详情图/规格图本地落盘
│  └─ services/                # product import pricing settings exchange_rate backup code
├─ frontend/src/
│  ├─ App.tsx                  # 布局 + 路由（商品库 / 商品导入 / 设置）
│  ├─ pages/                   # ProductLibrary ImportPage SettingsPage
│  │  └─ ProductDetailDrawer.tsx  # 详情抽屉（查看+整理一体）
│  ├─ components/              # EditablePrice EditableText RuleOverrides StatusTag
│  └─ utils/currency.tsx       # 三币种上下文（CNY/AUD/USD）
├─ data/                       # 运行数据（勿手动改动，不进 git）
│  ├─ app.db                   # SQLite 主库
│  ├─ products/{编码}/         # main/ detail/ sku/ 图片落盘
│  ├─ browser/1688/            # Playwright 持久化 profile（保留登录态）
│  ├─ backups/ logs/ raw/ trash/
├─ 启动爬货小站.bat            # 一键启动（检测已运行→只开页面；自动开浏览器）
├─ README.md                   # 使用说明
├─ DEVELOPMENT.md              # 开发维护手册（架构/流程/调试/排查/发布清单）
└─ AGENTS.md                   # 协作约定（红线、命令、版本管理）
```

---

## 4. 第一阶段功能清单

### 4.1 商品导入（多平台，商品导入页）
- 粘贴商品 URL（支持批量，**自动识别平台**：1688 / 亚马逊）创建导入任务，可暂停 / 继续 / 取消
- **多条链接限速**：每条间隔 10 秒，防止触发平台风控 / 打爆 Firecrawl 配额
- **采集策略**：
  - **1688**：本地 Playwright 无头采集（已验证稳定）；检测到人机验证 / 登录墙时自动切换**有头弹出**，任务暂停等人工接管，点「继续」恢复（同 profile 保留登录态）
  - **亚马逊等海外平台**：**优先 Firecrawl 云端采集**（rawHtml + 滚动动作触发懒加载，一次调用拿标题/价格/主图/详情图/视频/变体规格），失败自动回退本地 Playwright；变体价格逐 ASIN 用 Firecrawl JSON 提取（间隔 10s）
- 1688 采集内容：标题、描述、属性参数、主图、**详情图（经移动端 SSR 页面 detailUrl 抓取）**、SKU（规格 / 一件代发价 / 阶梯价 / 库存 / **规格图**）、店铺 / 供应商、运费（freightInfo.totalCost）、起订量、重量
- 亚马逊采集内容：标题、价格（USD→CNY 按汇率换算入库）、主图（hiRes 高清）、A+ 详情图、**商品视频（mp4 下载落盘）**、**变体规格（任意维度：颜色/尺码/款式…值匹配归位，不依赖顺序）**、变体价格、产品参数表
- 源数据快照存 `SourceSnapshot`，图片全部本地落盘（规格图防盗链，必须走本地）
- **Firecrawl 配额展示**：导入页标题右侧显示「Firecrawl 剩余 N 次」（点击刷新；额度 <50 变橙色警示）

### 4.2 双商品库（顶部 Tab）
- **商品库**（国内，1688 来源）与**海外商品库**（亚马逊等海外平台）分离，界面一致、数据隔离
- 亚马逊价格按 USD 汇率换算成 CNY 分入库（`source_currency=USD` 标记）
- 列序（**两处表格必须一致**）：图片 → 编码/标题 → 分类 → 状态 → **库存 → 货源价 → 定价 → 到手价 → 优惠 → 总成本 →（成本明细展开列）→ 利润 → 利润率 → 建议价** → 来源链接 → 操作
- 关键列颜色：**定价蓝 #1677ff / 到手价绿 #389e0d / 总成本橙 #d46808**
- **总成本列级展开**：点表头箭头向右展开全部成本明细列（采购运费 / 平台佣金 / 运费宝 / 退货损失 / 广告 / 税等，规则有几项展几列；工具栏「成本明细」按钮同效）
- **商品级选择框**：一个商品一个勾选框（rowSpan 合并），选商品=选全部 SKU；表头支持全选/半选
- **规格分行显示**：每行 SKU 的规格参数逐项换行（颜色：xxx / 尺码：xxx，最多 4 项，超出 Tooltip 看全部）
- 搜索、分类/状态筛选、排序、分页；批量：删除（进回收站）、自动定价
- 行点击打开**详情抽屉**（查看 + 整理一体，无独立整理页）

### 4.3 详情抽屉
- 基本信息：标题文案 / 描述 / 备注 / **运费（源运费+运费叠加，源运费可编辑）**
- SKU 与定价：SKU **增 / 删 / 改**、新增 SKU 弹窗、规格图显示、阶梯价、**建议价成本加成率滑块（0~10000%，滑块+手动输入+恢复默认）**、每行「设价」、**建议价列「全部采纳」一键全 SKU 应用（无价 SKU 沿用首个可用建议价）**
- **规格逐字段编辑**：每个规格参数独立成行（颜色：xxx / 尺码：xxx），名称与值分别可点击编辑、互不影响，**禁止拼接成一行文本**
- **商品视频**：图片页签内嵌播放器（优先本地落盘文件，回退源链接）
- 图片：主图 / 详情图**本地上传添加**、hover 删除、**补下载缺失图片**、**全部导出本地（zip）**

### 4.4 定价引擎（核心口径，勿改错）
- **成本加成率 = 利润 ÷ 总成本**（不是利润率 ÷ 到手价！）。100% = 售价约 2 倍成本
- 建议最低价：二分搜索满足目标加成率的最低价，再向上取整到价格步长（默认 ¥0.10）
- 到手价 = 定价 − 优惠合计；总成本 = 货源价 + 各成本项（全局规则 + 商品级覆盖）；利润 = 到手价 − 总成本
- 全局默认加成率 30%（设置页可改 0~10000%）

### 4.5 汇率与多币种
- 三币种切换：**¥ CNY / A$ AUD / $ USD**（顶栏选择器，全站生效）
- 换算方向：**外币金额 = 人民币金额 × rate**（1 CNY = 0.2086 AUD / 0.1481 USD 量级；例 ¥15 = A$3.13）。**绝不能用除法**（历史 bug，已修）
- 汇率每日自动抓取（open.er-api.com）；设置页可切手动并分别填 AUD / USD
- **编辑价格跟随当前币种**：外币输入值 ÷ rate 换回 CNY 分存库（`EditablePrice` 统一处理）

### 4.6 设置页
- 低库存阈值、目标成本加成率、价格取整步长、退货率 / 退货亏损、汇率模式、备份保留数
- 定价规则（全局成本项）与商品级规则覆盖（`RuleOverrides`）

### 4.7 数据安全
- 每天首次启动自动备份 SQLite 到 `data/backups/`（保留 N 份）
- 删除商品进 `data/trash/`；日志 `data/logs/app.log`

---

## 5. 数据模型（速查）

| 表 | 说明 |
|---|---|
| Product | 商品（编码 A001…、标题/工作标题、类目、状态、运费、1688 URL、供应商） |
| ProductSku | SKU（内部编码、规格 JSON、货源价、库存、**list_price_cents=定价**、规格图） |
| ProductImage | 图片记录（类型 / 本地路径 / 原始 URL） |
| Category / Supplier | 分类 / 供应商 |
| ImportJob / ImportJobItem / SourceSnapshot | 导入任务 / 明细 / 源数据快照 |
| PricingRuleDefinition / ProductRuleOverride | 全局成本规则 / 商品级覆盖 |
| AppSettings | 运营参数（含 exchange_rate=AUD、**exchange_rate_usd**） |

所有金额以 **CNY 分（int cents）** 存储，展示层再按币种换算。

## 6. API 一览（前缀 /api）

| 模块 | 端点 |
|---|---|
| 商品 | `GET/POST /products`、`GET/PATCH/DELETE /products/{id}`、批量删除、自动定价 |
| SKU | `GET /skus`、`PATCH /skus/{id}`、`POST /skus/by-product/{pid}`、`DELETE /skus/{id}` |
| 图片 | 上传 / 删除 / 补下载 / 全部导出 zip |
| 分类 | `GET/POST /categories` 等 |
| 导入 | `POST /import-jobs`、暂停 / 继续 / 取消、状态轮询、`GET /import-jobs/firecrawl-usage`（配额） |
| 设置 | `GET/PUT /settings`、`POST /pricing/suggest`（批量试算建议价，margin_bps 0~1,000,000） |

静态：`/files/products/...`（本地图片）、`/`（前端 SPA）。

---

## 7. 开发红线（历史教训，勿再犯）

1. **列序一致性**：详情抽屉与商品库外围表格列序必须同步调整
2. **加成率口径**：加成率 = 利润 ÷ 总成本；曾误用"利润 ÷ 到手价"导致 97% → ¥877 离谱价
3. **汇率方向**：CNY→外币是**乘法**；曾写反成除法导致价格放大 4.76 倍
4. **1688 规格图防盗链**：必须下载到本地走 `/files/` 显示，远程直链是破图
5. **PC 详情组件不渲染**：自动化环境取不到，走移动端 SSR（m.1688.com）的 detailUrl
6. 采集遇人机验证：保留页面切有头让用户接管，不要自动关闭页面
7. **规格禁止拼接**：SKU 规格必须逐字段分行独立编辑（颜色：xxx / 尺码：xxx 两行），不能合并成一行文本
8. **同组件多路由必须加 key**：商品库/海外商品库共用 `ProductLibrary`，Route 不加 key 会因组件复用导致串库
9. **亚马逊懒加载陷阱**：价格元素先渲染空壳再填文本（必须等非空文本）；A+ 详情图在 iframe（必须滚动触发，URL 是 aplus-media-library UUID 域名）；altImages 是 40px 缩略图（必须升级 `_AC_SL1500_`）
10. **Firecrawl 配额珍惜**：1000 次/月，变体逐个抓价是大头；抓取一律限速（条间隔 10s），绝不秒抓

## 8. 测试与验证

```powershell
cd backend
python -m pytest                    # 单元测试：engine / parsers / services
```

- 手工回归要点：建议价试算随加成率单调递增且精确命中（如 100% → 实际加成 100.00%）、
  三币种切换后编辑价格保存回 CNY 分无损、成本明细列展开 / 折叠、SKU 增删改、图片导出 zip
- 采集回归：触发一次 1688 导入，确认详情图 / 规格图 / 运费落库

## 9. 已知限制与第二阶段待办

- 无头模式较易触发 1688 人机验证（触发即弹有头接管，可接受；如频繁可加伪装参数）
- 小红书铺货链路（发布 / 草稿 / 账号管理）尚未开发
- 前端单 chunk 1.2MB，后续可做代码分割
- 汇率 API 失败时沿用历史汇率（日志有 warning）
