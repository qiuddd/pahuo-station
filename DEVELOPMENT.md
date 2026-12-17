# 爬货小站 — 开发与维护手册（DEVELOPMENT.md）

> 本文件是开发与维护问题的**唯一权威**；使用说明见 [README.md](README.md)，需求唯一标准见根目录 PRD 文档。
> 文档版本：2026-09-21（**v0.2.12：一键翻译升级为三选弹窗 + AI 本地化重写；下线方案专属设置的映射与默认价/库存**——
> ①点「一键翻译」先弹模式选择：快速直译（原 gtx 通道不动）/ 澳洲 eBay 文案 / 澳洲亚马逊文案；
> ②新增 `localization_service`：DeepSeek-V4-Flash（`data/llm_key.txt` 存 key，**走 urllib 而非 httpx**，
> 非思考模式 + JSON 输出），按平台规则**改写**而非直译——eBay 标题 ≤80 字符、英式拼写、
> 禁用词回退原文、规格行数不一致整体回退、敏感品类预检拦截、原文 hash 缓存防重复扣费；
> ③新端点 `POST /api/products/plans/localize` 与 `GET /api/products/plans/localize-modes`；
> 只写 `draft_*` 表（与一键翻译同一条红线）；新增 `tests/test_v212.py`，LLM 全 mock；
> ④**规格文案映射、方案默认售价/默认库存整体下线**（用户口径：与 SKU 逐行编辑重复）——
> `update_draft` 不再接受 spec_text/default_price_cents/default_stock，
> 就绪度/素材包导出/表格生效价**不再回落方案默认值**：行没定价就如实报「未定价」；
> 数据库列保留但不再读写（无迁移）；守门：`test_platform_v21.py::test_spec_text_mapping_removed`、
> `test_no_default_price_fallback`）
> 上一版：2026-09-21（**v0.2.11：低库存行可编辑 + 方案视图只显示已建方案的商品 + 跨境方案一键翻译 + 统计行库存总成本**——
> ①抽屉库存列曾把输入框被胶囊挤剩 5px 且保存逻辑没绑 onChange/Enter，照 EditablePrice 模式重写
> （`StockInput`），`ui_check_v21.py` 新增 §4b 守卫；②方案视图只出**已建该方案**的商品，删除即从视图消失，
> 概览条同口径（改了 v0.2.10「未建方案的行也按当前方案试算」的口径，未建方案的行不再进视图）；
> ③新增 `translation_service`（Google gtx，**必须走 urllib 而非 httpx**，见 §4 排查表）；
> ④列表响应新增 `stock_total_cost_cents`（统计行「库存总成本」胶囊 = Σ 库存×单件总成本，
> 与「总成本」列同一份序列化，随参数覆盖变动）；
> 新增 `tests/test_v211.py`，`test_plan_rules_v29.py::test_unplanned_rows_do_not_follow_base_rules` 已按新口径改写）
> 上一版：2026-09-21（**v0.2.10：「参数覆盖」补完：方案彻底隔离**——列表整表只用当前方案那套规则、
> `load_definitions` 只在该平台压根没建方案才回落 base；内置成本规则也可删除，
> `restore_builtin_rules` 按 key 补回；写规则的接口校验 platform 归属）
> 上一版：2026-09-20（**v0.2.6：一轮功能 bug 排查与修复**——19 条问题逐条复核后修复并补回归测试（`tests/test_bugfix_v26.py`）；重点是「素材包上传」两条致命错（后端 await 同步函数 / 前端文件字段名 file vs files）、方案加图必失败、清空库存定价无效、百分比规则输入差 100 倍、货源涨跌拿规格级快照当商品级、删商品目录少库分桶、改货号不同步方案路径；另修 v0.2.5 引入的回归（概览带 platform 后切换被弹回底座）。§4 排查表新增对应条目）
> 上一版：2026-09-20（**v0.2.5：商品属性 / 包装信息两个抽屉页签**——数据只从页面 HTML 的两个模块取（`#productAttributes` / `#productPackInfo`，接口 JSON 里没有），列名原样保留按 headers 动态渲染；存量补齐用 `backend/_backfill_attr_pack.py` 读本地快照；批量重采队列三处老 bug 一并修好，见 §2.5.1）
> 上一版：2026-09-19（**v0.2.4：显示币种一律跟随顶栏选择器**——删掉详情抽屉打开方案时强制 `setCurrency(方案币种)` 的逻辑（`ProductDetailDrawer` 旧 useEffect），外围切的币种对抽屉 SKU 表同样生效；存储仍全是 CNY 分，方案币种字段只用于「方案默认售价」等方案级设置标注）
> 上一版：2026-09-18（**v0.2.3：方案全部由用户自己新建**——默认只有 1688 原方案、不预置平台方案，顶部切换条只在建过方案后出现（`overview.plan_platforms` 驱动）；新建方案改弹窗：选预设平台或自定义名称（`custom-<名称>` 编码，见 §2.4）；清掉 14 个误解期批量生成的小红书方案残留）
> 上一版：**v0.2.2：方案切换提到商品库顶部**——商品库顶部选中方案后整表按该方案出数据（`list_products(platform=...)` → `draft_service.serialize_product_plan`），详情抽屉只跟随不再自己切；修「点总成本展开无效」（costItems 原从子行取、子行要展开才存在）、去掉就绪度列、重排操作列按钮
> 上一版：**v0.2.1：平台方案改为「底座的整套副本」**——新建移到商品库外围并支持批量、方案与基础素材**共用同一张 SKU 表格**、新增「从基础素材同步」、分页/宽度自适应、货源监看可下钻到规格；v0.2.0（**上架前准备工作台 V2.1**：平台方案/规格上架子集/素材包往返/就绪度体检/
> 货源监看/跨境成本；新增 9 张表与 4 个 service；补浏览器实机检查脚本与 5 条新踩坑）
> 上一版：2026-09-18（版本号收敛到根目录 VERSION 单一来源 + CHANGELOG；补打 tag 与回滚流程）

---

## 1. 架构与模块职责

单机 C/S 架构：FastAPI 后端（127.0.0.1:8000）同时提供 API、本地图片服务与前端静态托管；React 前端构建产物由后端托管，实现单 URL 访问。所有数据落在项目根 `data/`（SQLite + 图片文件）。

```
frontend/ (React 18 + TS + antd 5 + Vite)
  src/api/          client.ts(fetch 封装) hooks.ts(TanStack Query 读取) types.ts
                    planHooks.ts(V2.1 写操作：方案/素材包/货源)
  src/pages/        ProductLibrary(商品库/海外商品库共用,路由需带key)
                    ImportPage(导入任务) SettingsPage(设置)
                    SourceMonitorPage(货源监看+变更记录) SuppliersPage(供应商)
                    ProductDetailDrawer(详情抽屉=查看+整理+按平台做方案) ImageManager
  src/components/   EditablePrice(币种换算编辑) EditableText PlanRulesModal StatusTag HoverScroll
                    Readiness(就绪度胶囊+明细) PlanBar(平台切换器)
                    PlanCopyPane(方案文案+规格映射) PlanSkuPane(规格上架子集)
                    PlanImagePane(方案图片组) AssetPackagePane(素材包导出/传回)
                    AuditPane(图片体检+文案合规) OffersPane(备选货源)
  src/utils/        currency.tsx(三币种上下文) format.ts(金额/利润率配色/方案币种换算/就绪度档位)
  src/styles/       tokens.css(设计令牌) prototype.css(原型样式表) antd.css(antd 桥接) theme.ts(antd 主题令牌)
  src/index.css     本站专属样式（关键指标配色/行内编辑/图片卡片/矩阵芯片/工具栏下拉
                    + V2.1：平台切换条/就绪度/规格子集/货源涨跌/概览条/跨境分组）
  dist/             构建产物，由后端托管（git 忽略，克隆后需先构建）

backend/app/
  main.py           FastAPI 入口：lifespan 初始化、CORS、/files 静态托管、SPA fallback
                    （SPA catch-all 必须最后注册，且拦截 api/files/assets/docs 前缀）
  config.py         全部路径常量（PROJECT_ROOT/data/...）、端口 8000、版本号读取、默认运营参数
  db.py             SQLAlchemy 引擎与 SessionLocal（SQLite，CNY 分存储）
  models/           catalog.py(Product/ProductSku/ProductImage/Category/Supplier)
                    imports.py(ImportJob/ImportJobItem/SourceSnapshot)
                    pricing.py(规则定义，按 platform 各存一套)  base.py
                    platform.py(V2.1 九张新表 + 平台定义 + 状态/类型常量)
                      draft_skus = product_skus 的**完整镜像**（方案是底座的整套副本）
  api/              路由层：products skus images categories import_jobs settings_api
                    drafts(V2.1 平台方案/规格子集/图片组/就绪度/素材包/上架包)
                    sources(V2.1 货源监看/变更记录/重采/备选货源/供应商)
  services/         业务层：import_service(任务编排/限速) product_service
                    pricing_service pricing 无关的 settings_service
                    exchange_rate_service(每日抓汇率) backup_service(每日备份)
                    code_service(商品编码 A001…)
                    draft_service(V2.1 平台方案 CRUD/**规格行 CRUD**/图片组/就绪度评分/从底座同步)
                    image_asset_service(V2.1 素材包导出与传回归位/命名净化/撤销)
                    source_service(V2.1 货源快照与变更留痕/重采队列/备选货源/供应商)
                    audit_service(V2.1 图片体检/文案合规/同款重复/概览条计数)
                    translation_service(v0.2.11 一键翻译：方案中文文案→英文，Google gtx 通道)
                    localization_service(v0.2.12 AI 本地化重写：DeepSeek-V4-Flash，eBay AU/Amazon AU
                               合规英文文案，**走 urllib**，key 在 data/llm_key.txt)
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
  ui_check_v21.py   V2.1 浏览器实机检查（前端没有单测，这是前端的验证手段；会自己清场）
  logging_setup.py  日志到 data/logs/app.log
```

**分层原则**：API 层只做参数校验与调用 service；解析逻辑只在 `scrapers/*/parsers.py`；金额一律 CNY 分（int cents），展示层再换算币种。

**界面样式约定（2026-09-14 起，macOS 视觉规范）**：视觉唯一权威是
`设计规范ui原型/output/design-system.md`（配套可交互原型 `index.html`，可用 `#library` `#detail:sku`
`#settings` 等深链接直接定位）。

**做法是「照原型还原」，不是「给 antd 套壳」**：原型里的页面骨架（卡片 `.card`、表格 `.tbl`、
工具栏 `.toolbar`/`.tool-row2`、胶囊 `.pill`、分段导航 `.seg`、键值网格 `.kv`、页签 `.tabs`+`.ink`、
分页器 `.pager`、图片网格 `.gal`）都已按原型 DOM 手写在页面组件里，样式直接沿用原型那份 CSS；
antd 只负责还需要它的交互控件（Input/InputNumber/Select/Switch/Slider/Radio/Checkbox、
Modal/Drawer/Popconfirm/Tooltip/message）。**新增界面元素时优先照原型的类名写 HTML**，
不要先想「antd 有没有现成组件」——套 antd 组件反而会离原型更远（列宽、行高、状态语言都要重新对齐）。

样式分四层，改样式先认这几处：

| 文件 | 职责 |
|---|---|
| `src/styles/tokens.css` | 设计令牌：主色 + 8 个语义色（每个 `base`/`ink`/`soft` 三档）、四档灰阶文字、表面、列蒙版、圆角、三层阴影、动效曲线、深色令牌 |
| `src/styles/prototype.css` | **原型样式表逐段移植**（顶栏/分段控件/卡片/按钮/表单/胶囊/工具栏/表格/分页/详情页/键值网格/图片网格/栅格与响应式），类名与数值与原型一致 |
| `src/styles/antd.css` | antd 桥接：把仍在用的 antd 控件对齐到原型观感（输入类控件 = `.field`、开关 = `.sw`、Tag = `.pill`、Modal/Drawer/Popover…） |
| `src/styles/theme.ts` | antd 主题令牌（色、圆角、控件高、阴影、动效、各组件 token）。**antd 只接受字面色值、不认 `var()`**（它要解析色值派生色阶），与 tokens.css 成对维护，**改一处要一起改** |
| `src/index.css` | 本站专属：关键指标配色、分类/状态下拉形态、行内编辑、图片卡片、成本明细触发、矩阵芯片条、工具栏内下拉的 chip 形态 |

四条核心口径（规范原文：**底色归中性，颜色归语义**）：

1. **表格只留横向发丝线**：`.tbl` 无竖线、无斑马纹，只保留 `border-bottom:1px solid var(--sep-soft)`；
   列组之间用 `.grp`（极淡竖线）切分，商品组末行用 `.grp-end` 稍重一档收边。
   表头 11px + `letter-spacing:.03em`，数值列表头与数据必须同侧对齐（`th.r` / `td.right`）。
   行高分档：商品首行 `.head` 56px、SKU 子行 `.child` 44px、折叠提示行 `.more` 30px。
2. **列提示用 4.8% 蒙版，不用色块**：系统计算列挂 `.calc`（冷灰 `--tint-calc`）、需人工填写的列（定价）挂
   `.acc`（主色 `--tint-acc`）。蒙版必须写成 `background-image:linear-gradient(--tint,--tint)`，叠在
   `background-color:var(--row)` 之上 —— 写成 `background-color` 会盖掉 `<tr>` 上的行状态变量 `--row`，
   悬停/选中态直接失效；`--row` 由 `tr`（含 `:hover` / 选中 / 子行）驱动，是最关键的一条。
3. **关键指标配色分工（同屏色相 ≤5 个）**：运费 橙 / 到手价 青 / 总成本 红 / 利润 绿（负数转红）/ 建议价 主色蓝；
   货源价、定价、优惠一律中性。语义色只用 `-ink` 系列（白底对比度 4.9~6.0:1，达 AA），
   红绿只表达「支出 / 收益」这一组语义，状态一律交给胶囊。利润与利润率走 `utils/format.ts` 的
   `marginColor` / `marginTone`（<0 红 / <15% 橙 / 其余绿），利润率以 `.mg-pill` 胶囊呈现。
4. **状态用胶囊**：`.pill`（高 21px / 圆角 999 / 左侧 5px 圆点 / 底色 13%）。
   `StatusTag`/`StockTag`/导入状态都直接输出 `<span className="pill {tone}">`；
   还留在 antd 里的 `<Tag>` 已在 `antd.css` 里重皮成胶囊并把预设色映射到规范色板。

**行结构（父行 + 子行，别再用 rowSpan 合并）**：商品库表格按原型的「两段式」渲染 ——
**默认每个商品只渲染一行 `.head` 父行**（`kind:'parent'`，放商品汇总与可编辑的下拉）；点父行货号后的
三角 `caret-btn` 才插入该商品**全部** SKU 的 `.child` 子行（`kind:'child'`，产品级信息写「继承」、
没有的写「—」），再点收起。**父/子行里每个单元格都要渲染**（不像早期用 rowSpan 合并商品级列）——
合并单元格会留下大片空白，内容只能靠垂直居中悬在中间，还会出现「运费飘在组顶」这类观感问题；
每格填满后 `.tbl tbody td` 的 `vertical-align:middle` 才能让整表对齐一致。
子行用 `.child{--row:var(--row-child)}` 的极浅底色与父行区分，商品最后一个子行加 `.grp-end` 收边；
展开整组时父行加 `.open`（主色 4% 底 + 三角旋转）。**没有「展开其余 N 个规格」提示行了**（已按用户口径删除），
展开就是全量；`expandedProducts`（Set<商品 id>）是唯一的展开状态。

**列定义是三处唯一来源**：列宽与冻结说明只在页面组件的 `W` / `SKU_W` 常量 + `columns` 数组里写，
`colgroup`、表头 `th`、表体 `td` 都由这份数组生成（含 `width`/`stick`/`align`/`cls`/`render`），
所以不会出现「表头与表体 `left` 不一致」的错位；左右冻结列用 `stick:'left'|'last'|'right'` 声明，
`left` 偏移由前序列宽推导（常量 `LEFT_IMG` / `LEFT_CODE`）。表格总宽 = 各列宽之和，超出容器才横向滚动，
冻结列投影由 `.tbl-wrap.scrolled`（左边界，滚出左边才出现）/ `.scrolled-x`（右边界，右边还有内容就出现）
两个类驱动，JS 在 `onScroll` 里切换。

**七个必须知道的坑（都是实测踩出来的，规范里也有对应条目）**：

1. **`<td>` 上禁止 `display:flex/grid`** —— td 脱离 table-cell 特性后 Chrome 会生成匿名单元格，
   行高直接翻倍（实测 52px → 104px）。居中请用 `text-align:center`（`.colsel`）+ 子元素 `inline-block`；
   行内要横排控件就包一层 `display:inline-flex` 的 div（`.cell-edit`）。
2. **冻结表头的 `z-index` 要写足并给不透明底色**：普通表头 `z-index:6`，冻结表头 `.tbl thead th.stick` /
   `.stick-r` 用 `z-index:9` + 实底。否则 DOM 靠后的普通表头会画在冻结表头之上，
   看起来就是「表头冻不住、内容从冻结列里透出来」——这种「表体好、只有表头坏」的现象靠肉眼猜不出来。
3. **不要在滚动表格的表头上用 `backdrop-filter`**：表体有近百行、鼠标移动会持续重绘，
   真机 Chrome 每帧重新合成毛玻璃会闪（本机实测「悬浮一闪一闪」）。表头用实底 `--bg-card`；
   顶栏那块毛玻璃不参与滚动，保留没问题。
4. **antd `<App>` 会多包一层 `<div class="ant-app">`**：这层没有高度，会让 `.app{height:100%}` 断链、
   整页被内容撑高，而 `body` 是 `overflow:hidden` → **页面既不能滚、下半部分也永远看不到**
   （设置页「下面功能看不到」就是这个原因）。`antd.css` 里用 `.ant-app{height:100%}` 补上这一环。
   改布局高度时先量 `document.querySelector('.app').clientHeight === window.innerHeight`。
5. **别让悬浮状态改变元素自身的盒模型**：antd `Image` 的悬浮遮罩（`.ant-image-mask`）会在鼠标划过图库时
   忽明忽暗，叠加上浮 2px 还会让指针脱离元素造成来回闪。已在 `antd.css` 里关掉遮罩（点击预览仍可用），
   图片卡片的悬浮只改阴影、不上浮。
6. **`!important` 在 `antd.css` 里是必要的**：antd 5 用 cssinjs 在运行时插 `<style>`，插入位置不受我们控制、
   属性优先级不可靠。我们自己的 `.tbl` / `.card` 等（prototype.css）不需要 `!important`。
7. **列宽总和即表格宽度**：`.tbl` 是 `table-layout:fixed`（原型第二段 style 里的修正），
   列宽只认 `colgroup`；表格宽度取「各列宽之和」，超出容器才会横向滚动，冻结列的滚动影
   由 `.tbl-wrap.scrolled` / `.scrolled-x` 两个类驱动（JS 在 `onScroll` 里切换，`.stick.last::after`
   是左边界投影、`.stick-r.first::before` 是右边界投影）。

**展开/收起只有一个入口**：父行货号列里的 `caret-btn`（`.open` 时三角旋转 90°）。
**不要再加「展开其余 N 个规格」这类底部提示行**——默认就是一个货号一行，展开就是全部规格。

**数值区间放不下 → 悬停横向滚动**：区间类单元格（到手价 / 优惠 / 总成本 / 利润 / 利润率 / 建议最低价）
统一用 `components/HoverScroll.tsx` 包一层 —— 外层 `.hscroll`（`overflow:hidden` + `max-width:100%`）裁切，
内层 `.hscroll-in` 只用 `transform:translateX()` 位移，鼠标移入按「内容宽 - 可见宽」算出位移量、移出复位。
**不要用改宽度或 flex 的方式做这个效果**：位移不改盒模型，所以列宽、行高、右对齐都不受影响
（`td` 上禁止 flex 的红线依然守得住，也不会因为悬浮改变尺寸导致指针脱离、来回闪）。
胶囊（`.mg-pill`）里用时要保证它有 `max-width:100%`，否则胶囊会被内容撑宽、由 td 裁掉而测不到溢出。

**关键指标配色（用户口径，覆盖规范里的默认分工）**：到手价 青 / 总成本 红 / 利润 绿（负数转红）/
建议最低价 与 **定价** 主色蓝 / **运费 黑色**（原来用橙，用户要求改黑）/ 货源价与优惠中性。
`.tbl tbody td.acc{color:var(--accent)}` 让定价列整列是主色，未定价的 `.blank` 占位仍保持灰。

**分类与状态芯片**：分类下拉 `.cat-select` 已按规范**回归中性**（透明底 + 悬停浅底），不再按 id 染色；
产品状态下拉用 `.st-<状态>`（上架绿 / 未上架灰 / 下架红 / 暂停橙），库存状态只有**低库存、缺货**
才出胶囊，有货与未知走中性数字 —— 库存本身不是异常状态，铺满绿胶囊会让表格变成调色板。

**深色模式**：`tokens.css` 的 `[data-theme="dark"]` 令牌已就位，给 `<html>` 加 `data-theme="dark"` 即生效；
当前**未挂切换开关**（避免新增功能）。深色模式硬约束：**所有层级文字亮度 ≥ L150**，
层级差靠四档白灰 `#FFFFFF / #E8E8ED / #C9C9D0 / #ADADB5` 拉开，而不是往黑色方向压暗；
语义色与语义底色（alpha .13 → .24）都要同步提亮/加深，否则胶囊在深色卡上发闷。
验证要读 `getComputedStyle()` 换算相对亮度，**不要靠看截图判断** —— 图像链路会把深色图整体提亮，
实测因此误判成「深色没生效」。

**静态资源缓存**：`main.py` 的 SPA fallback 对 `index.html` 输出 `Cache-Control: no-cache`。
`index.html` 不带内容哈希，被浏览器缓存住会导致重新构建后页面仍引用旧 assets ——
表现为「改了样式但界面没变」（2026-09-14 实际踩过）。改 `main.py` 后需**重启后端**才生效。

---

## 2. 关键流程生命周期

### 2.1 启动流程（`main.py` lifespan）
1. `ensure_dirs()` 建齐 data 子目录
2. `Base.metadata.create_all` 建表（幂等，新表自动创建；**改已有表结构需手写迁移**，参考 `backend/_migrate.py` 的临时做法）
3. `run_migrations()` 跑存量库迁移。**规则相关的都在 `_migrate_plan_rule_sets`**（v0.2.9/v0.2.10）：
   给 `pricing_rule_definitions` 补 `platform` 列与索引 → 把旧 `product_rule_overrides`
   （商品级覆盖）折算进各方案自有规则集（`_clone_rule_set`：同一规则在该平台的覆盖**取值一致**才照搬启用状态，
   不一致则 warn 后按定义默认；**优惠组一律恢复定义默认**，修历史广播误关）→
   `DROP TABLE product_rule_overrides`。`MIGRATIONS` 列表里**不要再登记覆盖表的加列项**，
   否则下次启动会对已删的表做 `ALTER TABLE` 直接崩；旧探测函数 `_needs_overrides_rebuild`
   已无调用方（别接回流程），重建窗口改由 `run_migrations` 的 `drop_overrides` 判据决定
   （覆盖表还在就一并进 `foreign_keys=OFF` 窗口）
4. `ensure_defaults` 写入默认设置（规则只保证 **base** 那一套在内建；方案那套靠首次使用时
   `pricing_service.ensure_plan_rules` 从 base 深拷贝）→ `auto_backup_on_startup` 每天首次启动备份 SQLite（保留 N 份）
5. 异步抓取当日汇率（open.er-api.com；失败沿用旧值并 warning）
6. 退出时关闭 1688 / 亚马逊 Playwright 浏览器

### 2.2 导入任务流程
1. 前端粘贴 URL 列表 → `POST /api/import-jobs`（自动识别平台：1688 / 亚马逊 / eBay）
2. `import_service` 逐条执行，**条间隔 10 秒限速**（防风控 / 省 Firecrawl 配额）；支持暂停 / 继续 / 取消
3. 1688：同一个可见的 Playwright 持久化浏览器采集；遇登录/人机验证保留当前商品标签页，
   导入任务暂停等用户验证后点「继续」，未完成时再次暂停，不计失败、不跳下一条；单次货源重采
   自动等待该标签页验证完成。普通采集缺项才重试最多 2 次并可用 Firecrawl 兜底 1 次。
   采购价只认规格行右侧的显示价格；多维规格逐个切换筛选项取齐，无法唯一匹配的 SKU
   价格置空，不得用接口价、阶梯价、新人价或代发区价回填。
   1688 必需字段仍缺失时**不入库/不覆盖原货源数据**，图片下载失败也不入库。
4. 亚马逊：Firecrawl 云端优先（rawHtml + 滚动触发懒加载）→ 失败回退本地 Playwright；变体逐 ASIN 抓价（间隔 10s）
5. eBay：Firecrawl 主通道（本地无头 403）→ 本地 Playwright 回退；描述图从 itm.ebaydesc.com iframe 单独请求
6. 落库：Product/SKU/图片记录 + 源数据快照（SourceSnapshot）；图片经 `images/downloader.py` 本地落盘到
   `data/products/{domestic|overseas}/{货号}/`（图片按库分桶）。1688 缺必需字段时任务条目标记
   `failed`（error_code=incomplete_data），不建立正式商品；海外平台仍用 `partial`。
   **失败的原始页面也落盘** `data/raw/failed-{offerId}/`
7. 落库后前端展示货号 = **分类字母 + 4 位序号**（国内/海外各自独立计数，规则见 README §5.1）；
   商品改到设了字母的分类时 `renumber_product` 自动重编（SKU 码/图片目录/快照路径同步改名）

### 2.3 定价流程
- 口径红线：**成本加成率 = 利润 ÷ 总成本**；建议最低价用二分搜索 + 按取整策略向上取整
- 总成本含**源运费**（商品级 `source_shipping_fee_cents`，2026-09-13 起计入；真实运费 = 源运费 + 运费叠加）。
  引擎各函数带该可选参数（不传=不计，向后兼容），调用方（商品序列化 / 建议价试算 / 批量自动定价 / 导出表格）
  都要透传；建议价缓存键需含运费（导出用 (货源价, 运费) 元组）
- 规则**按方案各存一套**（v0.2.9，`pricing_rule_definitions.platform`）：入口只有商品库工具栏的
  「参数覆盖」弹窗（方案规则编辑器），设置页已无规则区块；商品级覆盖概念已取消。
  改 `pricing/engine.py` 必须跑 `python -m pytest`
- **方案隔离的两条硬约束**（v0.2.10，用户实测反馈过）：
  1) 列表整表只用**当前视图那一套** `plan_rules`——商品「还没建这个方案」也按本方案规则试算，
     **禁止**回落 base（`product_service.serialize_for_view` 里已删掉 `base_rules` 这条回落）；
  2) `pricing_service.load_definitions` 只在「该平台**压根没建过方案**」时回落 base，
     方案存在就出它自己那套——哪怕规则被删空也是空。破了这两条就会出现
     「在 1688 改一个开关，eBay 视图里的数字跟着变」。
  内置规则（带 `system_key` 的 13 条成本项、无 key 的 3 条优惠项）**都能删**，
  删错的回退路是 `POST /api/pricing-rules/restore-defaults`（`restore_builtin_rules`，
  按 system_key / 分组+名称判重补回，已有的不动）。补回的值取自 `builtin_template`
  ——**出厂默认那套再被 base 当前行覆盖**，所以「你调好的基础素材参数」会被新方案继承到
- **V2.1 取整策略**（`round_price()`）：step（步长，默认）/ integer（整元）/ x99 / x9 /
  currency_tier（按货币档位，`CURRENCY_TIERS`）。**所有策略都只会向上取整**——向下取会破坏目标加成率
- **V2.1 成本新基准**：`weight`（按重量分段，`basis_config_json.tiers`，超出最大档封顶）、
  `market`（按市场费率表）、`platform`（按平台费率表）。要用到商品上下文时传 `CostContext`
  （weight_kg / market / platform），不传则市场/平台按 0 计、重量项不计入并写进 `errors`

### 2.4 平台方案与素材包流程（V2.1/v0.2.3）

**五条核心口径（改这块前务必先读）**：

1. **平台方案 = 底座的整套副本**。基础素材（1688）是底座，方案是把它整套深拷贝出来的独立副本；
   在方案里改价/换图/改规格/删行只影响本方案，**基础 SKU 池永远是全量事实**。
   `draft_skus` 是 `product_skus` 的完整镜像（字段一一对应）。
2. **方案在「商品库顶部」切换**（不是详情抽屉里）。商品库顶部那个 `当前方案 [1688 方案][小红书方案]…`
   选中哪个，**整张表就按那个方案出数据**；详情抽屉只跟随，不再有自己的切换。
3. **方案全部由用户自己新建（v0.2.3）**。默认进来只有 1688 原方案，**不预置任何平台方案**；
   顶部切换条只在「本库至少建过一个方案」时才渲染（数据源 = `overview_counts` 的
   `plan_platforms`）。新建走弹窗：选预设平台（小红书/闲鱼/eBay）或**自定义名称**。
4. **方案视图只显示已建该方案的商品（v0.2.11 用户口径，覆盖旧口径）**：
   `list_products` / `overview_counts` 在方案模式下**跳过没建方案的商品**（`plan_map` 过滤）——
   以前这些行按底座数据兜底混进来，删除后也退回底座展示，用户看起来就是「删了还在/删不掉」；
   现在删除（单行或批量）即从视图消失。要给商品建方案，回「1688 方案」视图勾选后「新建方案」。
   `test_plan_rules_v29.py::test_unplanned_rows_do_not_follow_base_rules` 已按此口径改写。
5. **一键翻译（v0.2.11/v0.2.12）= 库页工具栏的单按钮**，只在方案平台 `market ≠ CN` 时出现。
   `POST /api/products/plans/localize` 一个端点按**分工**处理（2026-09-24 用户口径，三选弹窗已删）：
   - **标题/副标题/描述/规格** → `localization_service`：**按商品整单调用**
     DeepSeek-V4-Flash（打包成一个 JSON 输入），prompt 按 `_MODES[mode]` 的平台规则生成
     （eBay 80 / Amazon 200 字符上限、英式拼写、澳洲单位、禁用词、规格名标准化）；
     mode 不传时按方案平台自动推导（ebay→ebay_au，亚马逊系→amazon_au）；
   - **商品属性/包装信息** → `translation_service.translate_texts`（Google gtx 逐字段直译）。
     **AI 不碰这两块**——LLM 改写会漏翻（实测品牌/尺寸清单/数量词残留），参数类内容不允许漏；
   - 数据红线：只写 `draft_*` 表；**属性/包装副本强制无中文**——结构由代码逐字段重建
     + 写入前终检 CJK，仍带中文的整块不写（显示层回落底座）并记入 `failed`；
     带中文的旧副本重译覆盖，已全英文的跳过（重复点击零请求）；
   - **规格值被改写（人工/翻译/AI）必须同步 `draft_images.spec_value`**
     （`draft_service.sync_spec_image_values`），否则规格图在抽屉/导出/传回/上架包全部失配；
     素材服务按 `_draft_value_map` 归一历史值兜底（旧中文值行/旧命名文件都能认）；
   - **AI 护栏**（`_validate_output`，不信任模型输出）：敏感品类预检跳过；禁用词命中回退原文；
     标题超长词边界截断；规格行数不一致整体回退；失败只记 `failed` 不中断；
   - **缓存** `data/llm_localize_cache.json`（mode + 原文 hash → 译文）；`max_tokens` 按输入
     体量动态（1500~8000，写死 1500 会让大商品输出 JSON 截断报错）；
   - Key：环境变量 `LLM_API_KEY` 优先，否则 `data/llm_key.txt`。
   **两条通道都必须走 urllib**（gtx 换 httpx 会被 Google 判 429；DeepSeek 的重试/退避也按 urllib 写）。
   守门用例：`tests/test_v212.py`（LLM/gtx 全 mock）。

**自定义名称方案的实现**：`platform` 落库为 `custom-<名称>`（名称经 `sanitize_dir_name`
净化后编码进平台值）。这样 (product_id, platform) 唯一约束天然**按名称去重**、不同自定义名可共存，
列表/概览按 `platform` 精确匹配；专属文件落 `platform/custom-<名称>/`。
显示名用 `draft_label()`，规则兜底用 `template_for_draft()`（找不到时回落 `custom`
模板——`DEFAULT_PLATFORMS` 里 enabled=False 的「自定义」定义，不作为预设按钮出现）。

- **按方案出整表**：`list_products(platform=...)` 在 `platform != 'base'` 时，
  对每个商品调 `draft_service.serialize_product_plan`（返回**与基础素材相同的形状**，
  另带 `plan` 元信息）；没有该方案的商品仍按底座显示并标 `plan.exists=false`
- **前端路由点**：抽屉里 `editingPlan` / `skus` / `saveSkuRow` / `saveBulkStatus` /
  `removeSkuRows` / `uploadSkuImage` / `saveInfoField` 这几个包装函数按模式路由。
  **绕过它们直接调 `patchSku.mutate` 就会写到基础素材去**（有红线测试守）。
  抽屉的 `platform` 由商品库传入（`<ProductDetailDrawer platform={activePlatform} />`）
- **建方案**：商品库工具栏勾选商品 → 「新建方案」→ 弹窗选平台或填自定义名称
  （`POST /api/products/plans/batch`，自定义时 `platform='custom'` + `name`）。
  `create_draft` 调 `copy_skus_to_draft(only_new=False)` + `copy_images_to_draft()` 整套深拷贝
- **行的 CRUD**：接口与 `/api/skus` **一一对应**（`PATCH/DELETE /drafts/{id}/skus/{row_id}`、
  `POST /drafts/{id}/skus`、`bulk-status` / `bulk-stock` / `bulk-delete` / `status-by-spec`）。
  **删行 = 这个平台不上这个规格**，底座一行都不会少
- **从基础素材同步**：`sync_from_base` → `copy_skus_to_draft(only_new=True)` 按
  `base_source_sku_id` 只补底座新增的规格（方案里改过的行不动），并给缺规格图的行补图
- **规格文案映射**：`update_draft` 收到 `spec_text` 时调 `_apply_spec_mapping`，
  把映射落到本方案**每一行**的 `work_specification_json` 上（底座不动）
- **就绪度**（`compute_ready_score`）：「本平台上架」= 行自己的 `manual_sale_status == 'listed'`。
  9 项加权合计 100；列表页、概览条数字、筛选结果必须用同一份计算
  （`ready_summary` 只对当前选中平台现算，其他平台读落库的 `ready_score`）
- **素材包**：导出 `/api/products/{id}/asset-package`；文件名由 `sanitize_spec_value()` 生成
  （**导出与传回必须同一套**，见 §4 排查表）；传回按类型归位（主图/详情图自由增减、
  规格图按规格值必须对应，缺了只警告不阻断）；原图进 `data/trash/assets/{批次}/`，
  批次快照存 `asset_import_batches.snapshot_json` 支撑「撤销本次导入」
- **素材包 v0.2.12 口径**：
  - 导出 = **直接复制到本机目录**（`copy_asset_package[_batch]`，无 zip 无商品信息.txt），
    库页批量导出**跟勾选走**（`product_ids` 过滤，勾几个导几个；不勾=当前视图全部）；
  - 传回 = **整类重建、天然幂等**（同包重传不追加；守门 `test_import_draft_twice_is_idempotent`），
    `batch_id` 带 uuid 后缀防同秒碰撞；规格图匹配按 `_draft_value_map` 归一历史值
    （翻译改值前的旧中文名文件/旧值行都能认，`test_translated_spec_values_bridge_export_and_import`）；
  - 孤儿规格图（方案里已删的规格）不出包、传回时清理（有备份可撤销）
- **规格图显示口径（抽屉）**：`ProductDetailDrawer.skuImgUrl` **优先取方案感知的
  `spec_image_url`**（`serialize_draft_sku` → `draft_image_for_sku`：own 图优先 →
  方案登记的共享图 → 底座），基础素材行无该字段走原回落链；**别改回只读
  `local_sku_image_path`**（方案行上是深拷贝来的底座路径，会一直显示旧图）。
  抽屉单独换规格图（`update_draft_sku` 收 `local_sku_image_path`）时**必须覆盖**
  图片组里已有规格图行的指向——只填空的话上传成功也显示旧图
- **`/files/` 静态服务带 `Cache-Control: no-cache`**（`main.py::_NoCacheStaticFiles`）：
  素材传回是「同名换内容」原地覆盖，没这个头浏览器会按启发式缓存把旧图一直顶在页面上
- **上架包**（`build_listing_package`）：只含本平台上架的规格，并**重新连续编号**
  （A0001-001、A0001-002…），括号里保留原编码追溯

### 2.4.1 两条界面适配（v0.2.1）
- **每页条数按屏幕高度自适应**：`ProductLibrary` 的 `pageSizeForHeight()`
  （父行 56px、表头与工具栏预留，窗口 resize 时重算并回到第 1 页）
- **表格宽度自适应**：容器更宽时把富余宽度补给「商品标题」列（`extraForTitle`），
  而不是让右侧留白

### 2.5 货源监看与重新采集流程（V2.1）
- `apply_scrape_to_product`：**只写 `source_*` 字段，绝不覆盖 `work_*`**；SKU 按 `source_sku_id` 匹配，
  已存在的只更新 source 价/库存；新出现的补建 SKU；**本地有而源站已无的保留不删**（可能已人工整理）
- 1688 货源单次重采与导入共用采集通道：人工验证时等待原标签页恢复；数据缺失时不写回。
  主货源重采更新商品的 `source_*`，备选货源只更新本 listing 快照，本地素材不重新下载。
  若新主货源是另一商品 ID，旧 SKU 工作行留在基础池供追溯，但旧货源价格/库存置为未知，
  不再参与当前主货源成本；新货源 SKU 加入并以新价格/库存为准。
- 每次刷新写 `SourcePriceHistory` 快照：**商品级一条 + 每条规格一条**（带 `sku_id`）。
  规格级留痕是「货源监看能定位到哪个规格断货/涨价」的数据基础（`spec_rows`）；
  别只写商品级，否则下钻不出规格明细
- **断货判断按底座**：方案行的库存是副本快照，断货是源站事实，
  所以 `out_of_stock_row_ids` / `unlist_out_of_stock_all_drafts` 都按 `ProductSku.source_stock == 0` 判断
- 并 `diff_and_log` 比对上一次生成 `SourceChangeLog`
  （price_up/price_down/shipping_change/out_of_stock/restocked/delisted/relisted + spec_added/spec_removed）
- **货源页签每行「采集」（v0.2.12，`scrape_offer_to_product`）**——换货源的配套操作，
  采集通道与商品导入完全同源（`scrape_by_url` → 可靠采集，**只取规格行价格**，
  见 §4「货源价比页面高」条），**素材一概不采**（主图/规格图/详情图/视频不碰）。
  语义按主/备分流，改这块前先想清楚：
  - **主货源采集** → `apply_scrape_to_product` 应用到商品（红线 13 合并刷新），货源行快照同步；
  - **备选货源采集** → **只更新该货源自己的快照**：规格价格清单存
    `supplier_offers.skus_json`（迁移列）+ 运费/库存/上次采集，**商品的规格列表与
    source_* 完全不动**。两家 listing 的规格集不同（不同卖家 source_sku_id 对不上），
    把备选的数据合并进商品会把规格列表搅混、最低价被拉偏（A0017 实测 ¥2 贴片款）；
  - 行上「当前价」显示该 listing 的价格区间（`price_min/max_cents`，悬停看每规格清单）；
    **加一家货源后前端自动触发采集**填快照；
  - 端点 `POST /api/products/{id}/offers/{offer_id}/scrape` **必须 async def**（红线 17），
    异常处理照 `refresh_single` 抄（三平台 ScrapeError 统一 400 人话）；
  - 1688 货源采集遇到登录或人机验证时保留当前标签页等待人工完成；Firecrawl 仅在普通采集
    失败或数据缺失时兜底。货源价、库存等核心字段仍缺失则不写回。
- 批量刷新走 `RefreshRunner`（内存单例）：**串行 + 每条间隔 10 秒**，进度由前端轮询
  `/api/sources/refresh/status`；不做定时任务、不弹窗推送
  - ⚠️ 两条 2026-09-20 才修的老坑（v0.2.0 起就没跑通过，别再犯）：
    ① `POST /api/sources/refresh` **必须是 `async def`**——同步 def 被 FastAPI 丢进线程池执行，
    那里没有事件循环，`asyncio.create_task` 直接 `RuntimeError: no running event loop`；
    ② `_run_refresh` 里 import 的异常类要按**真实模块路径**取（`app.scrapers.alibaba1688.scraper
    .HumanVerificationRequired`、`app.scrapers.*.browser.BrowserLaunchError`）。
    写错成 `from app.scrapers.alibaba1688 import BrowserError1688` 这种不存在的名字时，
    任务在**第一行 import 就炸掉**，而异常发生在后台 task 里不会进 app.log，
    表现是「队列状态一直 idle、什么都没发生」——排查后台任务先怀疑 import。

### 2.5.1 商品属性 / 包装信息（v0.2.5）
- 数据来自 1688 商品页的两个独立模块：`#productAttributes`（高亮卖点 `.cpv-attr-*` +
  `ant-descriptions` 键值表）与 `#productPackInfo`（「商品件重尺」表，一行一个规格值）。
  **接口 JSON 里没有这两块**，只能从页面 HTML 取 → 解析在
  `parsers.extract_attr_module_from_html` / `extract_pack_module_from_html`，
  由 `parse_selector_fields_from_html` 一并挂到 `sel`，Playwright 与 Firecrawl 云端两条通道都覆盖
- 落库：`Product.source_attr_table_json`（`{highlights:[{name,value}], items:[{name,value}]}`）与
  `Product.source_packaging_json`（`{headers:[...], rows:[[...]]}`，**列名与列数原样保留**——
  有的商品只有重量一列）。写入点在 `import_service`（新导入）与
  `source_service.apply_scrape_to_product`（重采；**本次没解析到就保留旧值**，不抹掉已有信息）
- 只在**详情抽屉**里展示（「商品属性」「包装信息」两个页签），商品库外围列表不带这两项
- 存量商品补数据：`backend/_backfill_attr_pack.py`——**用本地 `data/raw/` 快照重新解析**补齐，
  不联网、不触发风控、不耗 Firecrawl 额度（这两项是静态事实，快照里本来就带着）。
  用法：`cd backend ; python _backfill_attr_pack.py`（加 `--force` 则按快照全部重写）

### 2.6 日常启停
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

# 浏览器实机检查（V2.1 界面；前端没有单测，这是前端的验证手段）
# 需先启动后端；脚本会自己清场，跑完不留残留数据；截图落在 ../ui_verify/（git 忽略）
cd backend ; python ui_check_v21.py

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
| 改了样式但界面没变 | 三条按顺序查：①`index.html` 被缓存（`main.py` 已输出 `no-cache`，改 `main.py` 需重启后端）；②前端没重新构建（`cd frontend && npm run build`，后端托管的是 `dist/`）；③改的是 antd 控件的样式却被它的运行时样式盖掉 —— antd 5 的 cssinjs 插 `<style>` 位置不受控，这类改动要写在 `styles/antd.css` 里并加 `!important`（见第 1 节样式约定的坑 6）。改页面骨架（`.tbl`/`.card` 等）没有这个问题 |
| 页面不能上下滚动、下半部分永远看不到 | 九成是高度链断了：antd `<App>` 会多包一层没有高度的 `<div class="ant-app">`，`.app{height:100%}` 就退化成按内容撑高，而 `body` 是 `overflow:hidden`。量 `document.querySelector('.app').clientHeight` 是否等于 `window.innerHeight`；确认 `styles/antd.css` 里的 `.ant-app{height:100%}` 还在（见样式约定坑 4） |
| 鼠标划过表格、图库时「一闪一闪」 | 三个已知来源：①滚动表格表头上的 `backdrop-filter`（表体持续重绘会让它每帧重新合成，真机会闪）——表头改成实底；②antd `Image` 的悬浮遮罩 `.ant-image-mask`（已关闭）；③悬浮时改变元素盒模型（上浮位移会让指针脱离元素、来回触发）。定位手段：连拍截图比像素差，或扫动鼠标同时采样 `getComputedStyle(td).backgroundColor`，看是否稳定 |
| 表格又出现竖网格线 / 彩色列块 / 斑马纹 | 说明 `styles/prototype.css` 没被加载或加载顺序不对：检查 `main.tsx` 的 import 顺序是否为 tokens → prototype → antd → index.css。另外 `col-price`/`col-cost`/`col-profit`/`col-hint`/`group-start`/`product-first-row` 这组旧类名已废弃，新口径是 `.calc`（系统计算列）/ `.acc`（人工填写列）蒙版 + `.grp` 分组竖线 + `.head`/`.child`/`.more` 行型 |
| 横向滚动时冻结列表头「冻不住」、内容从上面透出来 | 冻结表头没打不透明底或被同排普通表头盖住：确认 `.tbl thead th.stick` / `.tbl thead th.stick-r` 规则还在（`z-index:9` + 实底，见样式约定坑 2）。因为列宽、表头偏移、表体偏移三者现在都由同一份列定义数组生成，`left` 错位类问题已不会出现 |
| 上传图片/素材包报「服务器内部错误」 | 两条历史坑都已修（v0.2.6），再遇到先按这两条查：①`/api/assets/upload` 里 `save_uploaded_files` 是**同步**函数，写成 `await` 直接 500；②前端 `api.upload()` 默认把文件放在 `file` 字段，而这个批量上传接口要 `files`（复数），名字不对后端返回 422。`api.upload(path, file, fields, fileField)` 第 4 个参数就是给这种情况用的 |
| 重采/刷新后「工作标题」还是旧的（或还是风控英文页的脏标题） | 重采只写 `source_*` 是红线，但 v0.2.6 起有个例外：工作标题/描述**与刷新前那份原始文案一字不差**（= 导入后从未人工编辑）时会跟着刷新，只要改过一个字就不动。若界面仍显示旧值，先看这个商品的 `work_title` 是不是被人工改过（那是设计如此） |
| 商品库切到某个方案后马上被弹回「1688 方案」 | 「方案已删除就退回底座」的兜底判断拿了空的概览数据：概览接口按当前方案取数（v0.2.6 起），切换瞬间 `overview` 还没回来，`plan_platforms` 为空就把刚切过去的方案判成不存在。判断前必须先确认概览已加载（`ProductLibrary` 里有注释标注）——同类坑在 v0.2.0「新建方案后跳回基础素材」也踩过一次 |
| 货源监看/变更记录报出没发生过的涨跌 | 快照表里商品级与规格级混放（每次刷新各写一条），比对时必须过滤 `sku_id IS NULL` 只取商品级，否则会拿某条规格的价当「上一次的商品价」（v0.2.6 修了 `diff_and_log` 与 `_last_history_map`） |
| 商品列表被截断 / 只显示一个商品 | 商品库表格默认每个商品只有一行父行，`pagination={false}`，分页交给下方 `.pager`（PAGE_SIZE=13，按商品计）。若见商品被从中间切断，检查 `rows` 的生成顺序（先父行，展开时紧跟该商品的全部子行，商品之间必须连贯）与 `expandedProducts` 是否被误置 |
| 表格新增列后列宽/冻结边界不对 | 列宽只在页面组件的 `W` 常量 + 列定义数组里改；冻结列的 `left` 由 `LEFT_IMG` / `LEFT_CODE` 推导。新增列把 `width` 加进 `W` 并在 `columns` 里给 `stick`/`align`/`render`；表格总宽自动 = 各列宽之和 |
| 在列表页界面上改了值却“没保存” | 外围表格已改为**只读**（编辑只在详情抽屉），如果看到列表里能编辑，说明改动被回退；另外**改完后端 PATCH/新增字段必须重启服务**才生效（旧进程会忽略新字段并返回 200，看起来像"改了没生效"） |
| 抽屉里建议价看不到 / 要横向拖动 | 抽屉宽度用 `width="94%"`（跟随屏幕）；若在小屏（<1400px）仍放不下属正常。抽屉 SKU 表列宽合计约 1430（矩阵分组模式约 1460），改动列宽时改 `SKU_W` 常量即可，表格宽度会自动跟着变（`tableColumns` 求和） |
| 抽屉 SKU 表没出现颜色分组条 / 想恢复平铺 | 分组条只在「矩阵型规格」商品出现：全部 SKU **恰好两个规格字段**、第一维度有 ≥2 个取值且存在 ≥2 行的组（ProductDetailDrawer 的 `skuGroups` 检测）。单维度商品（每个规格独立）刻意保持平铺；矩阵商品也可用「分组显示」开关切回平铺 |
| 外围「已上架 x/y 款」不刷新 | 款式级状态存在 `product_skus.manual_sale_status`（2026-09 加列迁移），抽屉开关改后 invalidate products/product 查询；若列表没更新检查该 invalidate 是否被移除 |
| SKU / 颜色芯片顺序和 1688 页面不一致 | 顺序来自采集快照 `skuProps`（product_service 的 `sort_skus_by_page_order`，读取时排序、按文件 mtime 缓存）；快照缺失或结构变了会**静默回退数据库原顺序**，不猜排序。A0003 等历史快照记录的路径多写了几层库目录，`_load_snapshot_file` 会回退到 `raw/<库>/<货号>/` 按同名/最新 initial-*.json 兜底 |
| 库存改了但状态标签没变 | 库存状态由 `stock_status(stock, low_stock_threshold)` 计算；单独改库存与一键同步都会联动重算，若不符检查设置页低库存阈值 |
| 双击启动后浏览器打不开 / 页面打不开 | 看 8000 端口是否被占用：`netstat -ano \| findstr :8000`；换进程 PID 用任务管理器结束，或重启电脑后再试 |
| 1688 导入弹浏览器窗口等人操作 | 在保留的商品标签页完成登录/人机验证，再回导入页点「继续」。如果验证尚未结束，任务会再次暂停，绝不跳到下一条；单次货源重采会在原标签页自动等待验证结束。请保持浏览器窗口开启。 |
| 1688 导入结果标「数据不完整」 | 商品不会入库；任务会列出缺失项。核对原始快照与页面结构，再重试该条。 |
| 亚马逊导入很慢 | 正常：优先 Firecrawl 云端 + 逐条限速 10 秒；变体多时更久。可点导入页 Firecrawl 配额查看剩余次数 |
| eBay 导入没详情图 | 多数 eBay 描述是纯文本，无图属正常（完整性检查已按平台适配，不标缺失） |
| Firecrawl 剩余次数变橙 | 免费档 1000 次/月已接近用完；等下月刷新或在 firecrawl.dev 升级；未配置 key 时检查 `data/firecrawl_key.txt`（一行纯 key） |
| **一键翻译报 429 / 大量失败** | 翻译走 Google 公开 gtx 接口，对突发流量限流很敏感。`translation_service` 已做去重 + 限速（2 并发 + 0.4s 间隔）+ 429/5xx 退避重试；若仍大面积 429，等几分钟再点（IP 临时限流会自行解除）。**再犯就查是不是把 `urllib` 改成了 httpx**：实测 httpx 的请求指纹会被 Google 判限流（单条也 429），urllib 直连稳定 200 |
| **AI 本地化（一键翻译弹窗选 AI 模式）报「未配置 DeepSeek API key」** | Key 在 `data/llm_key.txt`（一行纯 key，不进 git），环境变量 `LLM_API_KEY` 优先。若配了 key 仍 401/403，先在 DeepSeek 开放平台确认余额与 key 状态；模型名是 `deepseek-v4-flash`（旧名 deepseek-chat 已弃用，别改回去）。改 `localization_service` 必跑 `tests/test_v212.py` |
| **AI 本地化输出「不合规文案」上了界面** | 护栏在 `_validate_output`：禁用词命中回退原文、标题超 80（eBay）/200（Amazon）字符截断、规格行数不一致整体回退。若漏网，先补 `_BANNED_RE` 词表（注意词类要 `\b` 包住、符号/emoji 不能用 `\b`）；别把「失败即中断整批」改回去——失败保持原文是设计口径 |
| **货源价与 1688 规格行显示价不一致** | 采购价唯一来源是 `#skuSelection .expand-view-item` 中每行右侧的 `.item-price-stock`。`scraper._collect_sku_row_prices` 切换多维规格的筛选按钮收齐各组合；`parse_product` 仅在行标签与 SKU 规格唯一对应时写价格。接口 `skuInfoMap.price`、页面阶梯价、新人价和代发区价不得回填。缺任一 SKU 的行价时完整性检查失败，入库/重采不写回。守门见 `tests/test_parsers_2026_09.py`。 |
| **跑完 ui_check 后商品方案/库存变了** | v0.2.12 前的坑：§12 清场把测试商品（= 最新导入的商品）上**所有**方案全删、§4b/§5 改过的行库存/上架状态不还原——实测删掉过用户刚建的 eBay 方案。已修：只删本次新建 + 保留方案按开头快照还原行状态。再犯先查 §12 与开头的 `pre_ids`/`pre_rows` 快照是否还在 |
| **素材包导出带了已删规格的图 / 想要免 zip 直接复制** | v0.2.12 已改：①导出=直接复制到本机目录（`copy_asset_package`/`copy_asset_package_batch`，抽屉「素材包」与库页工具栏「导出素材」），无商品信息.txt；②规格图按**方案现存行**的规格值过滤，图片组里删规格后遗留的孤儿记录不出包，传回时多出的非本方案 spec 文件忽略并清理孤儿记录。命名规则不变（`sanitize_spec_value` 导出与传回同一套，红线 12） |
| **库页「传回素材」把图传进了底座** | v0.2.12 起工具栏批量传回（`import_asset_batch` 带 platform 参数）在方案视图里**只归位到各商品自己的方案**，未建方案/非本库的货号跳过并计入 `skipped`；只有抽屉里目标选「基础素材」才写底座。若又出现方案视图传回落底座，查 `import_asset_batch` 的 platform/library 分支是否被移除 |
| 1688 解析全失败 / 标题乱 | 大概率页面结构又变了：跑 `diag_1688_sample.py <链接>` 采样，对照 `data/raw/failed-*/` 更新 parsers 与测试 fixture |
| **国内商品标题/规格变成英文** | 命中 1688 风控：1688 把访客按「海外」对待，返回**全球版英文页**（页面里有 `Automatically switched to Global and English` 提示，标题/规格被机翻、币种变 USD，并夹带 x5sec 滑块）。判定特征：页面 HTML 含 `x5secdata` / `_____tmd_____/punish`（正常商品页为 0，已采样核对）。已有两道防线：`scraper._check_human` 命中即转人工验证；`parsers.parse_product` 加了语言闸门（1688 来源标题无中文 → 抛 `global_english_page` / `english_title`，拒绝入库）。存量脏数据处理：**删除该商品后重新导入**（采集时会弹窗要求过验证）。回归测试：`tests/test_parsers_2026_09.py`（fixture `fixtures/1688/global_english_2026_09.json` 为真实风控页截取） |
| 服务起不来 / pytest 收集就报 `Router.__init__() got an unexpected keyword argument 'on_startup'` | starlette 被升到 1.x，与 fastapi 0.115 不兼容（应用无法导入）。修：`python -m pip install "starlette>=0.40,<0.47"`，requirements.txt 已加该上限防再犯。注意：**正在运行的服务内存里是旧版**，所以会出现「旧进程正常、重启就崩」，排查时别被迷惑 |
| 滑块怎么拖都提示「验证失败」 | 停在当前商品页，不会自动跳过。可稍后在同一窗口重新验证；验证成功后导入页点「继续」。云端只在普通采集失败/缺项时作兜底，不能替代人工验证。 |
| 1688 云端采集缺主图/规格图 | 页面版本差异：SKU 容器外壳可能是 `skuModel`（非 `skuSelectorBizModel`），主图/运费在同级节点。解析器已兼容（`extract_sku_container_from_html` + `parse_selector_fields_from_html`）；若又出现，用快照复现并更新 parser |
| 导入任务一直「采集中」不动 | 重启服务会杀掉正在跑的采集任务（数据库仍记 running 但无进程执行）。对卡住的条目点「重试」即可重新拉起 |
| 图片破图 | 1688 规格图有防盗链，必须走本地落盘 `/files/`；详情抽屉里点「补下载缺失图片」 |
| 价格显示异常 / 换算不对 | 确认汇率方向：外币 = CNY × rate（乘法）；设置页切手动汇率后分别填 AUD/USD |
| 库存/价格改了没保存 | 价格单元格失焦后才提交；详情抽屉内改动即时保存，注意看右上角提示 |
| **新建平台方案后，界面又跳回「基础素材」** | `ProductDetailDrawer` 里有个「方案不存在就退回基础素材」的副作用；新建方案那一刻本地的 `plans` 还是旧数据（不含新方案），副作用会把刚切过去的平台又打回去。修法是**等列表刷新完再判断**（`!plansFetching` 才做判断）。改动那段逻辑时务必保留这个保护 |
| **某平台换的图「跑到」了其他平台 / 基础素材** | 方案图的优先序在 `draft_service.draft_image_for_sku`：**方案专属图优先**（`local_path` 带 `/platform/`），其次方案里登记的共享图，最后回退基础素材。若直接按 `spec_value` 取第一条命中，会拿到从基础素材复制来的那条记录（实测踩过） |
| **规格图传回后对不上号 / 全部没归位** | 净化规则必须导出与传回**同一套**（都是 `sanitize_spec_value()`）。曾经只在导出端做了净化，传回按原名匹配 → 含 `/ \ : * ?` 的规格值全对不上。改这一处时两边一起改，并用 `tests/test_platform_v21.py::test_spec_name_sanitization_is_symmetric` 兜底 |
| **概览条的数字和「点进去筛选出的条数」对不上** | 概览条、就绪度列、筛选结果必须共用 `ready_summary()` 的同一份计算结果。曾经列表用现算、概览条读落库缓存，出现「概览说 3 个未就绪、点进去只有 1 个」。`tests/test_sources_v21.py::test_overview_not_ready_matches_list_filter` 专门守这条 |
| **打开商品库明显变慢** | 就绪度要按 SKU 算建议价（二分搜索），很贵。`ready_summary()` 现在只对**当前选中平台**现算，其他平台读落库的 `ready_score`——别改回「每个方案都现算」，100 个商品 × 3 个方案会慢三倍。量法：`GET /api/products?library=domestic&page_size=13&platform=xiaohongshu` 的耗时（正常 < 1.5s） |
| **改完某个前端文件，git diff 把整篇都标成改动** | 行尾被改写了（仓库里前端文件是 CRLF）。**不要用 `sed -i` 改这些文件**（会把 CRLF 翻成 LF，diff 冒出几千行噪音，2026-09-18 踩过）。已经改坏了就二进制模式补回来：`raw.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')`。核对办法：比对 `git show HEAD:<文件>` 与当前文件的 CRLF 行数 |
| **商品库顶部切了方案，某几行还是底座数据** | v0.2.11 起不会了：方案视图**只显示已建该方案的商品**（`list_products`/`overview_counts` 按 `plan_map` 过滤），删除方案后行立即消失。若还看到底座行混进来，检查这两处过滤是否被改回 |
| **方案视图里点删除「没反应」/ 删了还在** | v0.2.11 前的现象：没建方案的商品行删除按钮本来就是禁用的，删过方案的行又退回底座展示留在列表里。现在方案视图只出已建方案的行，删除即消失；若又出现，查 §2.4 口径 4 的过滤是否被移除 |
| **抽屉「库存（可编辑）」列低库存行改不了** | v0.2.11 前的坑：78px 输入框 + 81px「5 · 低库存」胶囊塞在 116px 列里，flex 把输入框压剩 5px（看着像没输入框）；且旧实现没绑 `onChange`/Enter，失焦重置导致 `onBlur` 读到旧值直接 return。现在 `StockInput`（照 EditablePrice 模式：草稿态 + onChange + Enter/失焦统一提交）+ 列宽 168 + 胶囊紧凑形态（不带数字）。`ui_check_v21.py` §4b 守着 |
| **详情抽屉里找不到方案切换** | v0.2.2 起方案只在**商品库顶部**切（用户口径）。抽屉只显示「当前编辑 X 方案」并跟随；想换平台回商品库切 |
| **方案里改的东西「跑到」基础素材上了** | 抽屉里所有写操作都必须走模式路由包装（`saveSkuRow` / `saveBulkStatus` / `removeSkuRows` / `uploadSkuImage` / `saveInfoField`）。直接调 `patchSku.mutate` 就会写到基础素材去。改抽屉时**不要绕过这几个包装**；`tests/test_platform_v21.py` 有「改方案不影响底座」「删方案行不减少底座 SKU」两条红线测试守着 |
| **新建方案后方案里的规格全是「未上架」** | 这是**对的**——方案是底座的忠实副本，底座 SKU 默认状态就是 `unlisted`。方案里点「全部上架」一次即可（不必逐个点）。不要为了「看起来更好」而在建方案时擅自改状态 |
| **改了 `draft_skus` 结构后启动报字段错 / 方案里没规格行** | `draft_skus` 在 2026-09-18 从「勾选层」重建过（`migrations.py::_draft_skus_is_old_shape`）。旧勾选层无法映射到新结构，迁移会 DROP 重建；`platform_drafts` 保留，到方案里点「从基础素材同步」即可补回全部规格行 |
| 浏览器实机检查脚本点不动按钮 / 断言拿到别的元素 | 三条固定坑：①antd 按钮用 Playwright `locator.click()` 常 actionability 超时 → 用页面内 `element.click()`；②**同名 class 在外围表格和抽屉里都有**（`.tbl tbody tr` 会同时命中抽屉里的表和背后商品库的表）→ 涉及抽屉的断言必须 scope 到 `.ant-drawer-open`；③规格表第 1 列是「批量选择」框 → 想改某行的上架状态就点行尾的「上架/不上架」按钮最稳；
④**「全部上架」/删除这类操作包了 antd Popconfirm，点第一下只是弹出确认框**，必须再点一次「确定」
（antd 把两字按钮渲染成「确 定」，中间有空格，文本比对要先去空格）。`ui_check_v21.py` 里这些都已按此写好，加检查项时照抄 |
| 数据库损坏 / 误删 | 设置页备份列表点「还原」即可恢复到该时点（还原前自动做 pre-restore 安全备份）；也可从备份目录手动取 zip；删除的商品在 `data/trash/` |
| 还原报「文件被占用」 | 只有真有连接没释放时才会出现（正在采集的批量刷新/导入任务会整段持有会话）。还原时服务端已按**先 `db.close()` 再 `engine.dispose()`** 的顺序释放连接，并有约 5 秒重试窗口（`_swap_database`），在途请求的连接会在这期间还回来；仍失败说明后台任务在跑，等它结束再还原——失败时旧库三件套会原样放回，数据一点不变 |
| **在方案视图里点删除，把 1688 底座删了** | 2026-09-20 修：商品库的删除按钮原来无论切到哪个方案都走「删商品」接口。现在方案视图下走 `POST /api/products/plans/batch-delete`（批）与 `DELETE /api/drafts/{id}`（单行），只删该平台的方案；设置分类/设置状态/自动定价在方案视图下也一并禁用（它们都作用于基础素材）。守住 `tests/test_platform_v21.py::test_delete_plans_only_removes_that_platform` |
| **列表数字和抽屉对不上 / 改了规则另一处没变** | 全站规则解析只有一个入口：`pricing_service.rules_for_platform(db, platform)`（**一个方案一套**，查一次即可，禁止在商品循环里查库），列表与概览共用 `product_service.serialize_for_view`。历史上出过两个坑，都别改回去：①列表/导出/概览曾用纯全局规则、不套商品覆盖 → 各处各算一套；②规则曾不分方案，在 eBay 方案改的会动到 1688 方案。改这块务必同时跑 `tests/test_plan_rules_v29.py` |
| **在 1688 改一个规则开关，eBay 方案视图里的数字也跟着变** | 2026-09-21 修（v0.2.10）：只有两处可能「漏底」——①`serialize_for_view` 曾对「还没建该方案」的商品行回落 base 规则（已整条删除，整表只用当前视图的 `plan_rules`）；②`load_definitions` 曾只要查不到该平台规则就回落 base（现在先看 `_platform_has_plan`：该平台还有方案就绝不换）。守门用例 `tests/test_plan_rules_v29.py::test_unplanned_rows_do_not_follow_base_rules` 等 3 条 |
| **拿基础素材的规则 id 去改方案，结果把底座改了** | `settings_api._get_rule_of_platform` 会校验 `rule.platform == 请求的 platform`，不匹配 400。删掉这个校验就会静默改错库（界面上看不出来）。另外删方案只在「该平台已无任何方案」时才清规则集（`pricing_service.drop_plan_rules_if_unused`），base 那一套永远不动 |
| 点「选择…」没弹文件夹窗口 | 目录选择走 tkinter 原生对话框（`system_dialogs.pick_folder`，在线程池线程里建临时 Tk root 置顶弹出）。窗口已开时再点返回 409（同一时刻只允许一个）；报 500 检查 Python 是否带 tkinter |
| python 命令找不到 | 用 `py -m uvicorn ...` 替代，或重装 Python 3.11 勾选 Add to PATH |
| 货号没有按分类字母开头 | 分类字母在「设置→商品分类」点分类标签设置；改商品到该分类时自动重编（序号保留升 4 位） |
| 改货号/分类后图片 404 | 货号重编（renumber_product）会同步：目录改名 + 规格图文件名（{货号}-{序号}.jpg）+ SKU/主图/详情图/视频的数据库路径 + 快照路径。历史上一次迁移漏改了规格图文件名与视频路径（海外 A0001/A0002 规格图 404、三个旧商品视频打不开），2026-09-13 已修复存量并补齐重编逻辑；若再现用「补下载缺失图片」或核对 data/products/ 下文件名与库路径是否一致 |
| **改了数据（翻译/换图/定价）体检页签还是旧结果** | 后端体检接口是实时计算，旧的是前端 react-query 缓存：方案变更的失效器（`hooks.ts`/`planHooks.ts` 两处 `plans()`）必须同时作废 `['image-audit']`/`['text-audit']`/`['readiness']`/`['readiness-all']`。体检页签还有「重新体检」按钮兜底手动重算。新增会改变体检结论的写操作时，检查是否走了这些失效器 |
| **素材传回/换图后页面图片还是旧的（强刷才好）** | `/files/` 静态服务必须带 `Cache-Control: no-cache`（`main.py::_NoCacheStaticFiles`，ETag 协商）。素材传回是「同名换内容」，没这个头浏览器按启发式缓存顶旧图。已修；再犯查 `main.py` 的挂载是否被换回普通 `StaticFiles` |
| **抽屉规格图显示底座旧图，素材明明已传回** | 抽屉 `skuImgUrl` 必须优先取方案感知的 `spec_image_url`（见 §2.4 素材图口径）；抽屉单独换图后 `update_draft_sku` **必须覆盖**图片组里已有规格图行的 `local_path`（旧逻辑只填空行，own 行不更新 → 上传成功仍显示旧图）。守门：`test_update_draft_sku_overwrites_existing_spec_image` |
| **同包传回两次出现重复图 / 报 batch_id 唯一冲突** | 传回=整类重建幂等（守门 `test_import_draft_twice_is_idempotent`）；同秒重传靠 `batch_id` 的 uuid 后缀防撞。若又出现追加式行为，说明 `import_asset_folder` 的「先删后建」被改坏；另外**旧后端进程内存里可能是旧代码**——排查先重启再查代码 |
| **翻译后属性/包装残留中文** | AI 会漏翻，参数类内容已改走 gtx 逐字段直译 + 写入前终检 CJK（带中文整块不写，回落底座）。若再现：①查 `localization_service` 是否又把 attr/packaging 塞回 DeepSeek payload；②查 `sync_spec_image_values` 与 `_draft_value_map` 归一桥还在不在（规格图链路依赖它们）。守门：`test_v212.py` 五条 + `test_platform_v21.py::test_translated_spec_values_bridge_export_and_import` |
| **大商品 AI 翻译报 JSON 解析错误** | 输出被 max_tokens 截断。`_call_deepseek` 的 max_tokens 按 `len(user_prompt)` 动态（1500~8000）；别改回写死值（A0001 34 规格实测截断） |
| **导出素材勾选了却导出全部** | `copy-batch` 端点的 `product_ids` 过滤（勾几个导几个，不勾=当前视图全部）被移除了；守门 `test_copy_batch_respects_product_ids` |
| **货源「采集」后商品规格列表变乱 / 最低价被拉偏** | 备选货源采集**只更新该行快照**（`skus_json` 规格价格清单），绝不把另一家 listing 的规格合并进商品（§2.5 有完整语义）；主货源采集才是应用。若备选采集动了 `product_skus`/`source_*`，查 `scrape_offer_to_product` 的主/备分流是否被改 |

---

## 5. 发布检查清单

改动代码后按顺序执行，**全绿才算完成**：

1. `cd backend && python -m pytest` —— 单元测试全部通过
2. 前端有改动时：`cd frontend && npm run build` —— 构建成功（顺带做 TS 类型检查）
3. **界面有改动时**：起后端后跑 `cd backend && python ui_check_v21.py` —— 浏览器实机检查全绿
   （前端没有单测，这一步就是前端的回归；它覆盖概览条/就绪度/平台切换/规格子集/素材包/货源/设置页）
4. 触及主流程/界面：按 README §8 手工回归要点过一遍（**v0.2.1 重点**：在方案里改价/删行后，
   切回「基础素材」确认一行都没变；方案里「全部上架」只影响本平台；素材包传回后能撤销）
5. 触及采集：触发一次真实导入回归（注意配额）；触及重采：先拿 1 个商品试单个「重新采集」
6. 触及 `pricing/engine.py`：必须确认现有商品利润数字没变（`tests/test_pricing_v21.py` 里有基准回归）；
   触及**规则解析**（`pricing_service` / `product_service` / `draft_service` / `export_service`）时，
   必须核对「商品库列表 = 商品详情 = 导出 xlsx」三处同一个商品的总成本一致，且概览条「亏损」
   数与列表 `loss=true` 的条数一致（`tests/test_plan_rules_v29.py` 守着这几条）
7. `git add -A && git commit`（中文一句话）；可用版本打 tag（见 §6）
8. 涉及架构/流程/使用方式变化：同步更新 README.md / DEVELOPMENT.md / AGENTS.md
9. 对外可见的功能变化：在 CHANGELOG.md 顶部新增一条版本记录

---

## 6. 版本管理与备份约定

### 6.1 版本号

**唯一来源是项目根目录的 `VERSION` 文件**（一行 `0.1.0` 这样的语义化版本，不要写 `v` 前缀）。
后端 `app/config.py` 的 `APP_VERSION` 启动时读它，`FastAPI(version=...)` 与 `GET /api/health`
都用这个值；`frontend/package.json` 的 `version` 需手动同步成同一个值
（`backend/tests/test_version.py` 会在三处不一致时直接报错）。

语义化版本约定：

| 位 | 什么时候加 |
|---|---|
| 主版本 | 不兼容的变化（要迁移数据、旧数据读不出来、接口大改） |
| 次版本 | 新增功能，向后兼容（如新增平台采集、新增页面） |
| 修订号 | 修 bug、调界面、改文案等小改动 |

### 6.2 打版本流程

```powershell
# 1) 改 VERSION 与 frontend/package.json 的 version 为同一个新版本号
# 2) 在 CHANGELOG.md 顶部新增该版本条目（写清「改了什么、为什么」）
# 3) 提交
git add -A
git commit -m "发布 vX.Y.Z：一句话说明这次版本的主要内容"

# 4) 打带说明的标签并推送（分支和标签都要推，标签不推 GitHub 上看不到）
git tag -a vX.Y.Z -m "vX.Y.Z：一句话说明"
git push origin main
git push origin vX.Y.Z
```

发布后可在 <http://127.0.0.1:8000/api/health> 确认正在运行的版本号。

### 6.3 备份与回滚

- **回滚代码**：`git checkout v0.1.0`（切到历史版本的代码；`data/` 是 git 忽略的，数据不动）。
  回到最新代码用 `git checkout main`
- **回滚数据**：设置页的备份 / 还原，或项目根目录 `backup-*.zip`（`data/app.db` 与图片）
- 远端为私有仓库（GitHub 账号 qiuddd，走本机代理 7897）
- `data/` 整体不进 git（运行数据 + `firecrawl_key.txt` 密钥）；`frontend/dist/`、`node_modules/`、`__pycache__/` 不进 git
- `backup-*.zip` / `pre-restore-*.zip` 已在 `.gitignore` 中挡住（单个 50MB+，绝不入库）
- 每日自动备份仅覆盖 SQLite 主库；图片目录 `data/products/` 不在备份范围，整盘备份时需一并保留
