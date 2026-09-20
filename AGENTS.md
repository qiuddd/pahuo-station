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
5. 1688 规格图防盗链必须本地落盘走 `/files/`；PC 详情组件取不到，走移动端 SSR detailUrl
6. 采集一律限速（条间隔 10s），Firecrawl 配额 1000 次/月要珍惜；人机验证保留弹窗等人工接管，不自动关闭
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
    时跟着刷新——否则风控英文页留下的脏标题永远修不掉；改过一个字就绝不覆盖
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

## 环境与版本管理

- Python 3.11 + FastAPI + SQLAlchemy(SQLite) + Playwright；React 18 + antd 5 + Vite
- `data/` 整体不进 git（含 `firecrawl_key.txt` 密钥）；`frontend/dist/`、`node_modules/`、`__pycache__/` 不进 git
- 提交信息用中文一句话；远端为私有仓库（qiuddd），git 推拉走本机代理 `http://127.0.0.1:7897`
- 对接 1688 / 亚马逊页面结构的改动，先采样核对真实结构（参考 backend 下 diag_/probe_ 脚本），结构不确定先停，不猜参数
- 界面上「每页条数」按屏幕高度自适应、表格宽度自适应，**不要再写死 13 条**
- **版本号唯一来源是根目录 `VERSION` 文件**（`backend/app/main.py` 里不再硬写版本号）；
  改版本号 = 改 `VERSION` + `frontend/package.json` + 在 `CHANGELOG.md` 顶部加一条，然后 `git tag -a vX.Y.Z` 并**单独推送标签**
  （`git push origin vX.Y.Z`）。全流程见 [DEVELOPMENT.md](DEVELOPMENT.md) §6
