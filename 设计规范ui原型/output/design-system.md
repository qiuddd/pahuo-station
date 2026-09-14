# 花花小爬货 · 商品中台 — macOS 视觉规范

> 配套原型：`index.html`（可直接双击打开，按 `#library` `#detail` `#detail:sku` `#detail:media` `#detail:rules` `#overseas` `#ops` `#settings` 深链接定位）

---

## 一、这次到底改了什么

原界面的问题不在"不够花哨"，而在**颜色用错了地方**：把颜色泼在了表格底纹上（定价列黄底、优惠列绿底、成本列粉底），于是真正需要被看见的状态标签反而淹没在噪音里。

修复思路只有一句话：**底色归中性，颜色归语义。**

| # | 旧做法 | 新做法 | 收益 |
|---|---|---|---|
| 1 | 定价/优惠/成本列铺满高饱和色块 | 降到 **4.8% 透明度的冷灰蒙版**（`--tint-calc`），仅提示"此列由系统计算" | 表格从"调色板"变回"数据表" |
| 2 | 浅蓝 + 灰斑马纹交替 | **取消斑马纹**，改为 1px 发丝分隔线 + 悬停 2.2% 浮起 | 视觉噪音下降，行定位反而更准 |
| 3 | 每个单元格都有边框 | **只保留横向发丝线**，用极淡竖线切分「信息／规格／价格／成本」四个列组 | 从 Excel 感变成 macOS 列表感 |
| 4 | 直角、贴边、零阴影 | 卡片 **14px 连续圆角 + 三层柔和阴影** | 产生层次与"可触感" |
| 5 | 蓝色/灰色/粉色随手取 | 收敛到 **macOS 系统色调色板**（#007AFF 主色 + 8 个语义色） | 跨页面颜色终于统一 |
| 6 | 开关/按钮/下拉各自为政 | 统一为**分段控件 / 胶囊标签 / 滑动开关 / 弹出式按钮** | 交互语言一致 |

---

## 二、设计令牌

全部 token 都在 `index.html` 的 `:root` 中，深色模式在 `[data-theme="dark"]`，**成对覆盖，改一处即可全局生效**。

### 颜色

```css
/* 主色 */
--accent:#007AFF;  --accent-soft:rgba(0,122,255,.12);

/* 语义色：每个色都有 base / ink(文字) / soft(底色) 三档 */
--green:#34C759;  --green-ink:#1B8A3C;  --green-soft:rgba(52,199,89,.14);
--orange:#FF9500; --orange-ink:#A96500; --orange-soft:rgba(255,149,0,.15);
--red:#FF3B30;    --red-ink:#C9271D;    --red-soft:rgba(255,59,48,.13);
--teal / --indigo / --purple / --pink / --yellow（同构）

/* 文字四级灰阶 */
--label:#1D1D1F;   /* 主要 */
--label-2:#6E6E73; /* 次要 */
--label-3:#8E8E93; /* 辅助 */
--label-4:#AEAEB2; /* 占位 */

/* 表面 */
--bg-content:#F4F4F6;  --bg-card:#FFFFFF;  --bg-card-sunk:#FAFAFB;
--bg-chrome:rgba(255,255,255,.74);   /* 顶栏/表头毛玻璃 */

/* 分隔 */
--sep:rgba(60,60,67,.10);  --sep-soft:rgba(60,60,67,.062);

/* 列蒙版 —— 替代刺眼色块的关键 */
--tint-calc:rgba(120,120,128,.048);   /* 系统计算列（成本/利润） */
--tint-acc:rgba(0,122,255,.048);      /* 需人工填写列（定价） */
```

> **关键约束**：语义色只出现在 **pill 标签、开关、图标、链接**上，绝不铺满单元格。列提示只用 4.8% 的蒙版。

### 字体

```css
--font:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",
       "PingFang SC","Microsoft YaHei",sans-serif;
--mono:ui-monospace,"SF Mono","JetBrains Mono","Cascadia Mono",Menlo,monospace;
```

字号阶梯：**11 / 11.5 / 12 / 12.5 / 13.5px**。表头 11px + `letter-spacing:.03em`，正文 12.5px，数字统一配 `.num{font-variant-numeric:tabular-nums}` 保证列对齐。货号/SKU/金额用等宽字体。

### 圆角 / 阴影 / 动效

```css
--r-sm:7px;  --r-md:9px;  --r-lg:14px;  --r-pill:999px;
--sh-card:0 0 0 .5px rgba(0,0,0,.045), 0 1px 2px rgba(0,0,0,.04),
          0 8px 24px -6px rgba(0,0,0,.07);
--sh-btn: 0 .5px 1.5px rgba(0,0,0,.07), 0 0 0 .5px rgba(0,0,0,.09);
--ease:cubic-bezier(.32,.72,0,1);   /* macOS 弹性曲线 */
--t-fast:.14s var(--ease);
```

macOS 阴影的特征是**"0.5px 描边 + 小位移 + 大范围低透明度扩散"**三层叠加，而不是单层大黑影。

---

## 三、表格规范 ★ 本次重点

### 可以直接复用的核心 CSS

```css
.tbl{border-collapse:separate;border-spacing:0;width:100%;
     table-layout:fixed}          /* fixed 才能让 colgroup 宽度真正生效 */

/* 表头：毛玻璃 + 发丝底边，滚动时吸附 */
.tbl thead th{
  position:sticky;top:0;z-index:6;height:36px;padding:0 12px;
  font-size:11px;font-weight:600;color:var(--label-3);letter-spacing:.03em;
  background:var(--bg-chrome);
  backdrop-filter:saturate(180%) blur(20px);
  border-bottom:1px solid var(--sep);
  white-space:nowrap;
}

/* 表体：无竖线、无斑马纹，只留 1px 发丝行线 */
.tbl tbody td{
  height:52px;padding:0 12px;vertical-align:middle;
  background:var(--row);                       /* 由 <tr> 上的变量驱动 */
  border-bottom:1px solid var(--sep-soft);
  transition:background .14s var(--ease);
}
.tbl tbody tr{--row:#fff;}
.tbl tbody tr:hover{--row:#FAFAFB;}            /* 悬停浮起 2.2% */
.tbl tbody tr.open {--row:#F3F7FE;}            /* 展开态：主色 4% */

/* 列组切分：只用极淡竖线，不用色块 */
.tbl tbody td.grp{border-left:1px solid var(--sep-soft);}

/* 蒙版叠加：用 background-image 而非 background-color，
   这样能与 --row 的行状态（悬停/展开）正确叠加 */
.tbl tbody td.calc{background-image:linear-gradient(var(--tint-calc),var(--tint-calc));}
.tbl tbody tr:hover td.calc{background-image:linear-gradient(var(--tint-calc-hi),var(--tint-calc-hi));}
.tbl tbody td.acc {background-image:linear-gradient(var(--tint-acc),var(--tint-acc));}
```

### 五条容易踩的坑（原型中均已修复）

1. **不要给 `<td>` 设 `display:flex`。**
   一旦 td 脱离 table-cell 特性，Chrome 会生成匿名单元格，行高直接翻倍（实测 52px → 104px）。居中请改用 `text-align:center` + 子元素 `display:inline-block/inline-grid`。

2. **必须配 `table-layout:fixed`。** 否则 `colgroup` 的宽度只是建议值，浏览器在 `width:100%` 下会等比压缩所有列，导致「商品标题」「分类」被挤成两行。列宽总和决定是否横向滚动。

3. **蒙版要用 `background-image`，不要用 `background-color`。**
   行悬停靠 `tr` 上的 `--row` 变量，`background-color` 会把它盖掉；`background-image` 可以与之正确叠加。

4. **冻结列的表头 z-index 必须高于同排其他表头。**
   `.tbl thead th` 为了竖向吸附本身就带 `z-index`。如果冻结表头和普通表头处于同一层级，DOM 靠后的普通表头（如「供应商」）会**画在冻结列上面**；又因为表头是 74% 半透明，最终表现为"表头冻结失效、内容从冻结列里透出来"。
   注意 `.tbl thead th`（特异性 0,2,1）**高于** `thead .stick`（0,1,1）—— 写 `thead .stick{z-index:8}` 是无效的，必须写足选择器：

   ```css
   .tbl thead th.stick{
     z-index:9;
     background-color:var(--bg-card);            /* 打一层不透明底 */
     background-image:linear-gradient(var(--bg-chrome),var(--bg-chrome));
   }
   ```

5. **冻结列的 `left` 偏移 = 前面所有列宽之和，且表头与表体必须一致。**
   曾出现表头写 `left:86px`、表体写 `left:98px` 的低级错误：两行错位 12px，正文内容正好从这条缝里漏出来，看起来就是"冻结不住、有东西穿过"。改列宽时要同步三处 —— `colgroup` 宽度、表头 `left`、表体 `left`。

### 列宽方案（1710px 总宽）

```
34  勾选        52  图片        98  货号        184 商品标题
88  分类        84  状态        112 供应商      64  来源
152 SKU/规格    66  库存        66  销量  ┃   80  货源价
78  运费        82  定价        78  到手价      70  优惠  ┃
80  成本        80  利润        74  利润率  ┃   88  操作
```

改列宽时同步更新 `colgroup` 与 `#wrap-lib` 的 `style="width:…px"`。宽度总和 > 容器宽时自动横向滚动，**前 3 列（勾选/图片/货号）冻结**，并在边界自动浮现投影：

```css
.stick{position:sticky;z-index:5}                 /* 表体冻结列 */
.tbl thead th.stick{z-index:9}                /* 表头冻结列必须再高一层，见坑 #4 */
.stick.last::after{                           /* 滚动时才出现的滚动影 */
  content:"";position:absolute;top:0;right:-1px;bottom:0;width:12px;
  background:linear-gradient(90deg,rgba(0,0,0,.09),rgba(0,0,0,.02) 60%,transparent);
  opacity:0;transition:opacity .24s var(--ease);
}
.tbl-wrap.scrolled .stick.last::after{opacity:1}   /* JS: scrollLeft>4 时加 .scrolled */
```

### 分组表格（商品 + SKU 子行）

多规格商品用"父行 + 可折叠子行"，父行 56px（两行标题），子行 44px；组间用 16px 空白行分隔，折叠时靠行线自然区分，展开时子行整体底板降到 `--row-child:#FCFCFD`，父行高亮为主色 4%。

---

## 三·B、关键指标的配色分工

表格里 20 列如果全是黑字，扫读时找不到重点。做法不是把某一列上色，而是**只给关键指标分配色相**，其余保持中性 —— 颜色数量控制在 5 个以内，才不会变成调色板。

| 列 | 色 | 语义 | 浅色值 | 深色值 |
|---|---|---|---|---|
| 运费 | 橙 | 物流支出 | `#A96500` | `#FFB84D` |
| 到手价 | 青 | 成交口径 | `#1D7C8E` | `#6ED6EA` |
| 总成本 | 红 | 支出 | `#C9271D` | `#FF7A70` |
| 利润 | 绿 | 收益（负数转红） | `#1B8A3C` | `#66E08A` |
| 建议价 | 蓝 | 系统建议（= 主色） | `#007AFF` | `#0A84FF` |
| 货源价 / 定价 / 优惠 | 中性 | 不加色，避免与上面抢注意力 | `--label` | `#FFFFFF` |

```css
/* 必须写在 td.mute 之后 —— 同特异性下靠后者胜出，否则会被灰色盖掉 */
.tbl tbody td.c-freight{color:var(--orange-ink)}
.tbl tbody td.c-landed {color:var(--teal-ink)}
.tbl tbody td.c-cost   {color:var(--red-ink)}
.tbl tbody td.c-profit {color:var(--green-ink)}
.tbl tbody td.c-suggest{color:var(--accent);font-weight:600}
```
```js
// 利润按符号换色：正=绿、负=红、0=不着色（表示未计算）
const profitCls = v => Number(v) > 0 ? 'c-profit' : Number(v) < 0 ? 'c-cost' : '';
```

三条约束：

- **红绿只用于「支出 / 收益」这一组语义**，不要拿红绿表示状态（那是 pill 的职责），否则同一屏里红绿会表达两套含义
- 用 `-ink` 系列而非 `--green` / `--orange`：后者在白底上对比度只有 2.3:1，`-ink` 系列实测 4.9 ~ 6.0:1，达 AA
- 工具栏放一个四色图例，颜色才可解读

## 三·C、列表页只读 / 详情页才可编辑

**职责边界**：列表页是浏览与筛选入口，不承担编辑；所有写入集中在详情页。

| 单元格 | 列表页 | 详情页 SKU 表 |
|---|---|---|
| 规格 / 库存 / 颜色名 | 纯文本 | 可编辑输入框 |
| 定价 | 静态「未定价」占位 | 可编辑，带焦点环 |
| 操作列 | 父行「详情 + 删除」，子行留空 | 「采纳 + 删除」 |
| 货源价 | 色阶文本 | 色阶文本 |

实现上就是把列表页的 `<input class="cell-in">` 换成 `<span>`；行内编辑样式（悬停浮底、聚焦焦点环）只保留在详情页。

## 三·D、「采纳建议价」交互

详情页 SKU 表最右列：**采纳**（把建议价写入本行定价）+ **删除**。建议价用 `--teal-ink` 单独着色，与「定价」「到手价」区分。

```html
<button class="txt" data-adopt data-price="${money(r.profit*1.28)}">采纳</button>
```
```js
document.addEventListener('click', e => {
  const b = e.target.closest('[data-adopt]'); if (!b) return;
  const cell = b.closest('tr')?.querySelector('td.acc .cell-in'); if (!cell) return;
  cell.value = b.dataset.price;
  cell.classList.remove('ph'); cell.classList.add('filled','pulse');
  setTimeout(() => cell.classList.remove('pulse'), 1000);
  b.textContent = '已采纳'; b.disabled = true;                        // 防重复点击
  setTimeout(() => { b.textContent = '采纳'; b.disabled = false; }, 1500);
});
```
```css
.cell-in.filled{color:var(--accent);font-weight:600}
@keyframes adoptPulse{
  0%{box-shadow:0 0 0 4px var(--accent-soft),0 0 0 .5px var(--accent)}
  100%{box-shadow:none}
}
.cell-in.pulse{animation:adoptPulse .95s var(--ease)}
```

写入后给一次**扩散脉冲**而不是简单变色 —— 用户刚点完右侧按钮，视线还在右边，脉冲能把注意力拉回被改动的单元格。

---

## 四、组件规范

### 状态胶囊 `.pill`

统一 **高 21px / 圆角 999px / 左侧 5px 圆点**，底色 13%~15%，文字用同色系 `--*-ink` 保证对比度 ≥ 4.5:1。

```
灰   未上架 / 未计算        蓝   已选 / 提示
绿   已上架 / 已完成        橙   等待人工验证
红   部分失败 / 失败        紫   额度 / 数据类
```

### 分段控件 `.seg`（替代原生 Tab）

轨道 `--fill-1`、内边距 2px，选中项白底 + `0 1px 3px` 投影 —— 这是在用**光影而非颜色**表达选中，是 macOS 分段控件的精髓。已用于顶部主导航。

### 滑动开关 `.sw`

36×21px，轨道 `rgba(120,120,128,.28)`，选中变主色，手柄 17px 白色 + 双层阴影，位移用 `--ease` 曲线（220ms）。必须带 `role="switch"` + `aria-checked`，并支持空格/回车切换。

### 按钮四级

| 类 | 用途 | 样式 |
|---|---|---|
| `.btn` | 常规操作 | 白底 + 0.5px 描边 + 微投影 |
| `.btn.primary` | 主操作（保存/开始导入） | 蓝渐变 + 内高光 |
| `.btn.tinted` | 强调但非主操作（新增） | 主色 12% 底 + 主色字 |
| `.btn.ghost` | 工具栏次要项（置顶） | 透明，悬停才出底 |

### 输入框 `.field` / 行内编辑 `.cell-in`

普通输入框白底 + `box-shadow:0 0 0 .5px` 描边；聚焦时 `0 0 0 3.5px` 主色光晕（macOS 焦点环）。
表格内编辑项默认**完全透明**，悬停才浮出浅底，聚焦变白底 + 焦点环 —— 让稠密表格在静止时保持安静。

---

## 五、页面结构变化

- **顶栏**：深蓝实心条 → 半透明毛玻璃（`blur(24px) saturate(180%)`），主导航改分段控件
- **设置页 / 导入页**：内容列统一 `max-width` + `margin:0 auto` 居中，避免宽屏下表格被拉成 1600px 的稀疏长条
- **详情页**：新增左侧 78px 商品缩略导航栏（毛玻璃），4 个标签页改为带下划线动画的 Safari 式标签
- **基本信息**：键值对改为左标签右控件两列网格，控件宽度受控
- **图片页**：视频卡 + 主图/详情图网格，卡片悬停上浮 2px
- **无障碍**：所有交互元素支持键盘聚焦（`focus-visible` 焦点环）、开关/复选框有 ARIA 语义、支持 `prefers-reduced-motion`、正文对比度 ≥ 4.5:1

---

## 五·B、借鉴的边界：这是网页，不是 macOS 应用

借的是 macOS 的**视觉语言**（色板、层次、控件形态、动效曲线），不是它的**窗口外壳**：

| 该借 ✅ | 不该借 ❌ |
|---|---|
| 系统色板、四档白灰文字层级 | 红黄绿灯、假标题栏 |
| 0.5px 描边 + 三层柔和阴影 | 需要拖拽的窗口边框 |
| 分段控件、滑动开关、胶囊标签 | 桌面端菜单栏 / Dock |
| 毛玻璃顶栏（`backdrop-filter`） | 依赖系统字体的排他写法 |

毛玻璃顶栏本身是网页里完全成立的（Safari、Arc、Linear 都在用），保留；但窗口装饰条属于"扮演桌面应用"，网页里没有意义，已移除。

---

## 六、落地清单

1. 把 `:root` / `[data-theme="dark"]` 两段 token 抽到全局样式表
2. 给项目主表格加 `.tbl` 类，按本文第三节替换表格 CSS（**记得加 `table-layout:fixed`**）
3. 检查所有 `<td>` 上是否有 `display:flex/grid`，有则改为内部包一层 div
4. 列蒙版用 `background-image`，不要用 `background-color`
5. 状态标签统一换成 `.pill`
6. 删除原来的斑马纹规则与单元格竖边框
7. 表格外层容器加 `.tbl-wrap{overflow:auto}`，接上滚动投影的 3 行 JS

---

**Responsive 断点**：1180px 以下 4 列栅格降为 2 列、键值对降为单列；860px 以下全部单列、顶栏隐藏副标题。

---

## 七、深色模式的硬约束：不要用灰字

深色模式最常见的失败是**沿用浅色模式的灰阶**：浅色下 `#8E8E93` 看起来只是"次要文字"，放到深色底上就变成几乎看不见的灰。
实测数据（深色卡片底 `#242427`）：

| 用途 | 修改前 | 修改后 | 亮度提升 |
|---|---|---|---|
| 主要文字 | `#F2F2F4` | `#FFFFFF` | 纯白 |
| 次要文字 | `#A1A1A8` (L=161) | `#E8E8ED` (L=233) | +45% |
| 辅助文字 / 表头 | `#84848B` (**L=132**) | `#C9C9D0` (**L=202**) | +53% |
| 占位文字 | `#6A6A71` (**L=107**) | `#ADADB5` (**L=174**) | +63% |

结论：**深色模式下所有层级文字亮度都应 ≥ L150**，层级差靠 `#FFFFFF / #E8E8ED / #C9C9D0 / #ADADB5` 这四档白灰拉开，而不是靠往黑色方向压暗。

语义色同理需要整体提亮，否则红绿在深底上会发闷：

```css
[data-theme="dark"]{
  --red-ink:#FF7A70; --orange-ink:#FFB84D; --green-ink:#66E08A; --teal-ink:#6ED6EA;
  --indigo-ink:#A9A7F5; --purple-ink:#DA9BF5; --pink-ink:#FF7D95; --yellow-ink:#FFD84D;
  /* 语义底色也要加深，否则胶囊在深色卡上发闷 */
  --red-soft:rgba(255,80,70,.24); --orange-soft:rgba(255,159,10,.24);
  --green-soft:rgba(52,199,89,.24); --teal-soft:rgba(48,176,199,.24);
}
```

> 验证方式：探针读 `getComputedStyle(td).color`，把 rgb 换算成相对亮度 L 逐个核对，
> 不要靠看截图判断 —— 图像显示链路可能会把深色图整体提亮，造成"看起来是浅色"的误判。
