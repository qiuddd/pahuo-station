# 爬货小站 — 第一阶段开发完毕 README

> 1688 / 亚马逊 / eBay 商品采集、成本预估与小红书铺货工具
> 需求唯一标准：《1688 商品采集、成本预估与小红书铺货工具 — 完整 PRD - 技术实施规格 V1.0.md》
> 文档版本：2026-09-12（采集稳定性改造 + eBay 平台 + 销量/导出/备份目录）
> 开发与维护问题以 [DEVELOPMENT.md](DEVELOPMENT.md) 为唯一权威

---

## 1. 项目简介

本地单机运行的选品工具：从 1688 采集商品（标题/主图/详情图/规格图/SKU/阶梯价/运费/销量等），
从亚马逊、eBay 采集海外商品（标题/主图/详情图/视频/变体规格与价格/销量），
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
- 粘贴商品 URL（支持批量，**自动识别平台**：1688 / 亚马逊 / eBay）创建导入任务，可暂停 / 继续 / 取消
- **多条链接限速**：每条间隔 10 秒，防止触发平台风控 / 打爆 Firecrawl 配额
- **采集策略**：
  - **1688**：本地 Playwright 无头采集（登录态复用）→ 失败自动重试 → 仍失败/数据不完整时
    **Firecrawl 云端兜底**（设置页可关，消耗配额）；人机验证弹有头窗口暂停等人工接管，点「继续」恢复
  - **亚马逊**：**Firecrawl 云端采集优先**（rawHtml + 滚动触发懒加载），失败自动回退本地 Playwright；
    变体价格逐 ASIN 用 Firecrawl JSON 提取（间隔 10s）
  - **eBay**：本地无头直访会被 403 风控，因此 **Firecrawl 云端优先**（完整页面含内嵌 JSON），
    失败回退本地 Playwright；价格/销量取自页面 Schema 数据（USD → CNY 入库）
- **1688 采集可靠性保障**（2026-09 采样核对后重建）：
  - 就绪等待：等数据接口（mtop SKU 选择器）真正返回才解析，替代固定睡眠
  - 标题：优先页面 `<title>`（去掉" - 阿里巴巴"后缀），不再误取店铺模块杂值
  - 规格图：规格名 HTML 实体反转义 + 多维拆分 + 归一化匹配（修复旧版 0/34 全丢问题）
  - 详情图：PC 页面内嵌 detailUrl 直取（itemcdn 资源），移动端 SSR 仅作回退
  - 阶梯价：同一数量档多个价（一件代发价/批发价）去重保留最高，不显示矛盾阶梯
  - **完整性校验**：主图/SKU/规格图/详情图/运费逐项检查，缺什么导入页明确标注「数据不完整：缺失 xx」，
    商品仍入库可手动补
  - 失败的原始页面数据也会存到 `data/raw/failed-*/` 供诊断
- 各平台采集销量：1688 全网销量（如"4.3万+"）/ 近30天代发，亚马逊月售/评分人数，eBay 已售数量；
  有则展示，无则显示"无"
- 1688 采集内容：标题、描述、属性参数、主图、详情图、SKU（规格/一件代发价/阶梯价/库存/规格图/销量）、
  店铺/供应商、运费、起订量
- 亚马逊采集内容：标题、价格（USD→CNY 入库）、主图（hiRes）、A+ 详情图、商品视频、
  变体规格（任意维度值匹配归位）、变体价格、产品参数表
- eBay 采集内容：标题、价格（USD→CNY 入库）、主图（s-l1600 高清）、描述图、卖家、库存、已售数
- 源数据快照存 `SourceSnapshot`，图片全部本地落盘（规格图防盗链，必须走本地）
- **Firecrawl 配额展示**：导入页标题右侧显示「Firecrawl 剩余 N 次」（点击刷新；额度 <50 变橙色警示）

### 4.2 双商品库（顶部 Tab）
- **国内商品库**（1688 来源）与**海外商品库**（亚马逊 / eBay 等海外平台）分离，界面一致、数据隔离
- 海外价格按 USD 汇率换算成 CNY 分入库（`source_currency=USD` 标记）
- 列序（**表格与导出一致**）：图片 → 编码/标题 → 分类 → 状态 → 库存 → **销量** → 货源价 → 定价 →
  到手价 → 优惠 → 总成本 →（成本明细展开列）→ 利润 → 利润率 → 建议价 → 来源链接 → 操作
- **一键导出表格**：两库工具栏「导出表格」按钮，下载 xlsx（每 SKU 一行，含销量/价格/利润全列，金额为元）
- 关键列颜色：**定价蓝 #1677ff / 到手价绿 #389e0d / 总成本橙 #d46808**
- **总成本列级展开**：点表头箭头向右展开全部成本明细列（规则有几项展几列；工具栏「成本明细」按钮同效）
- **商品级选择框**：一个商品一个勾选框（rowSpan 合并），选商品=选全部 SKU；表头支持全选/半选
- **规格分行显示**：每行 SKU 的规格参数逐项换行（颜色：xxx / 尺码：xxx，最多 4 项，超出 Tooltip 看全部），
  行内显示**规格图缩略图**（本地优先，点击放大）
- **规格堆叠折叠**：规格多的商品默认只显示前 5 行 SKU，点「展开其余 N 个规格」看全部、可收起，
  防止把其他商品挤出屏幕；分页按"商品"计（每页 50 个商品），不会再把商品从中间截断
- 搜索、分类/状态筛选、排序、分页（**每页固定 13 个商品**，多了翻页）
- **分类与销售状态在列表页可直接改**（下拉即改即存）；标题/运费/定价等其余列保持只读，编辑入口在详情抽屉
- **全选本页**：工具栏按钮一键选中当前页全部商品（再点变「取消全选」）；选中后出现批量操作栏：
  设置分类 / 设置状态 / 自动定价 / 清除覆盖 / **删除（进回收站）**
- 批量：删除（进回收站）、自动定价
- 行点击或点「详情」打开**详情抽屉**（查看 + 整理一体，无独立整理页）
- **导入的数据保存在本机数据库（data/app.db），重启程序继续显示，删除才会消失**

### 4.3 详情抽屉
- **宽度 94% 屏宽**：SKU 表全部列（含建议价）一屏显示完，无需横向拖动
- 基本信息：标题文案 / 描述 / 备注 / **运费（源运费+运费叠加，源运费可编辑）** /
  **分类与销售状态（下拉可直接改）** / 销量
- SKU 与定价：SKU **增 / 删 / 改**、**勾选批量删除**、**新增 SKU 电商后台风格表单**
  （规格维度逐行填写、规格图选择上传、库存 / 货源价 / 定价与表格列一一对应）、
  规格图显示与 **hover 本地替换上传**、阶梯价、**建议价成本加成率滑块（0~10000%）**、
  每行「设价」、**建议价列「全部采纳」一键全 SKU 应用**
- **库存可单独编辑**：每行库存输入框直接改数量（状态标签随低库存阈值自动联动）；
  **「同步库存到所有规格」** 一键把该商品全部规格库存设为同一值（留空 = 全部置为未知）
- **规格逐字段编辑**：每个规格参数独立成行（颜色：xxx / 尺码：xxx），名称与值分别可点击编辑、互不影响，**禁止拼接成一行文本**
- **商品视频**：图片页签内嵌播放器（优先本地落盘文件，回退源链接）
- 图片：主图 / 详情图**本地上传添加**、每张图 hover **本地替换**（左上角替换 / 右上角删除）、**视频本地替换**、**补下载缺失图片**、**全部导出本地（zip）**
- 海外平台变体规格图：亚马逊自动提取每个变体的高清图（colorImages 映射），eBay 单品用主图作为规格图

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
- **备份目录**：自定义备份保存位置（留空 = data/backups；自动备份/手动备份/列表均使用该目录）
- **1688 采集云端兜底**：开关，默认开（本地采集失败/不完整时用 Firecrawl 重试一次，消耗配额）
- 定价规则（全局成本项）与商品级规则覆盖（`RuleOverrides`）

### 4.7 数据安全
- 每天首次启动自动备份 SQLite 到 `data/backups/`（保留 N 份）
- 删除商品进 `data/trash/`；日志 `data/logs/app.log`

---

## 5. 数据模型（速查）

| 表 | 说明 |
|---|---|
| Product | 商品（编码 A001…、标题/工作标题、类目、状态、运费、来源平台与 URL、供应商、**销量 sales_text/sales_count**） |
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
| 商品 | `GET/POST /products`、`GET/PATCH/DELETE /products/{id}`、批量删除、自动定价、`GET /products/export?library=domestic|overseas`（xlsx 导出） |
| SKU | `GET /skus`、`PATCH /skus/{id}`、`POST /skus/by-product/{pid}`、`DELETE /skus/{id}` |
| 图片 | 上传 / 删除 / 补下载 / 全部导出 zip |
| 分类 | `GET/POST /categories` 等 |
| 导入 | `POST /import-jobs`、暂停 / 继续 / 取消、状态轮询、`GET /import-jobs/firecrawl-usage`（配额） |
| 设置 | `GET/PUT /settings`、`POST /pricing/suggest`（批量试算建议价，margin_bps 0~1,000,000）、`POST /backup`、`GET /backups` |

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
8. **同组件多路由必须加 key**：国内/海外商品库共用 `ProductLibrary`，Route 不加 key 会因组件复用导致串库
9. **亚马逊懒加载陷阱**：价格元素先渲染空壳再填文本（必须等非空文本）；A+ 详情图在 iframe（必须滚动触发，URL 是 aplus-media-library UUID 域名）；altImages 是 40px 缩略图（必须升级 `_AC_SL1500_`）
10. **Firecrawl 配额珍惜**：1000 次/月，变体逐个抓价是大头；抓取一律限速（条间隔 10s），绝不秒抓
11. **1688 新版页面（2026-09）数据在内联 script JSON 中**：标题优先取 `<title>`（勿信 DOM h1，第一个 h1 是公司名、老选择器会抓到"普通TP"这类店铺杂值）；规格名匹配必须先反转义 HTML 实体（`&gt;`）再归一化
12. **1688 m 端 SSR 详情图通道已被风控**（返回约 2KB 拦截页），详情图走 PC 页面内嵌 detailUrl（itemcdn 资源）
13. **eBay 无头直连 403**：eBay 主通道走 Firecrawl，本地 Playwright 仅回退；销量锚点在 `qtyAvailability` 容器
14. **完整性缺失必须可见**：采集缺主图/SKU/规格图/详情图/运费时导入页必须标「数据不完整」（partial），禁止静默标成功；平台差异按 `check_completeness` 注释处理（eBay 描述常无图，不查详情图）

## 8. 测试与验证

```powershell
cd backend
python -m pytest                    # 单元测试：engine / parsers（含 2026-09 新版页面 fixture）/ services / 导出
```

- 手工回归要点：建议价试算随加成率单调递增且精确命中（如 100% → 实际加成 100.00%）、
  三币种切换后编辑价格保存回 CNY 分无损、成本明细列展开 / 折叠、SKU 增删改、图片导出 zip、
  两库「导出表格」下载的 xlsx 列序与表格一致
- 采集回归：1688 导入确认标题 / 规格图 / 详情图 / 销量落库；亚马逊确认变体价格与评分销量；
  eBay 确认主图与已售数（详情图无图属正常，描述是纯文本）

## 9. 已知限制与第二阶段待办

- 无头模式较易触发 1688 人机验证（触发即弹有头接管，可接受；如频繁可加伪装参数）
- 小红书铺货链路（发布 / 草稿 / 账号管理）尚未开发
- 前端单 chunk 1.2MB，后续可做代码分割
- 汇率 API 失败时沿用历史汇率（日志有 warning）
