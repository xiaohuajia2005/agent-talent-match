# 前端视觉规范（P5-V2 · 蓝灰工作台风格）

> **P5-V2 起以本节为准**：极浅冷灰底、科技蓝强调、深蓝灰侧栏、卡片化布局，参照 BOSS 直聘的信息架构。
> 下文「P6.6 浅灰工作台」「P5 学术机构风格」两节保留为演进记录：老令牌仍在 `global.css` 里，
> 但已被 `app.css` 重映射、`streamlit_custom.css` 硬覆盖，所以米黄/宋体/大红/亮绿不会漏到界面上。

## 0. P5-V2 覆盖层（当前）

### 0.1 色板

| 令牌 | 取值 | 用途 |
| --- | --- | --- |
| `--v2-bg` / `--bg` | `#F8FAFC` | 页面极浅冷灰底 |
| `--v2-surface` | `#FFFFFF` | 卡片纯白（st.container / st.expander / 卡片行） |
| `--v2-line` | `#E2E8F0` | 1px 浅蓝灰边框，圆角 12px + 柔和阴影 |
| `--v2-ink` / `--v2-ink-2` / `--v2-ink-3` | `#0F172A` / `#475569` / `#94A3B8` | 正文 / 次级 / 说明 |
| `--v2-blue` / `--v2-blue-dark` / `--v2-blue-weak` | `#2563EB` / `#1D4ED8` / `#EFF6FF` | 唯一强调色：选中态、主按钮、进度条、技能标签 |
| `--v2-side` / `--v2-side-hover` | `#0F172A` / `#1E293B` | 深蓝灰侧栏底 / 悬停底 |

Streamlit 主题同步为 `primaryColor=#2563EB`、`backgroundColor=#F8FAFC`、`secondaryBackgroundColor=#FFFFFF`、`textColor=#0F172A`。
**禁止**大红色与亮绿色作强调色；语义色（MET / 风险 / 告警）只允许降饱和的深绿、琥珀、砖红。

### 0.2 结构与组件

| 组件 | 实现 | 规则 |
| --- | --- | --- |
| 侧栏 | 5 个 `st.button`（key `nav-jobs/talent/resume/match/settings`） | 深蓝灰底；图标是 `::before` 的 SVG mask；悬停说明是 `::after` 气泡；选中态 `type="primary"` 蓝底加粗；底部固定「后端在线 vX」 |
| 岗位卡片 | `.job-card`（纯 HTML，`components.job_card_html`） | 左右 Flex：`__main` `flex:1 1 420px`、`__side` `flex:0 0 auto; margin-left:auto`；20px 内边距、白底、1px `#E2E8F0`、12px 圆角，hover 边框变蓝；标签 `flex-wrap: wrap; gap: 8px` |
| 岗位详情 | `active_job_id` 路由 | 顶部「← 返回岗位列表」清状态；右侧「用这个 JD 开始匹配」 |
| 人才库 | `st.tabs` 按岗位 + 一整段 HTML（`talent.directory_html`）+ 右侧 `position: fixed` 索引 iframe | 按姓氏首字母分组；每组 `.letter-header` 全宽浅灰大字母（吸顶）；不用 `st.columns` 拼卡片行 |
| 人物卡片 | `.cand-card`（纯 HTML，`talent.candidate_card_html`） | 方形蓝灰渐变头像 + 姓名/岗位 + 进度条 + 右侧 `#2563EB` 大字匹配度 + 圆角胶囊「详情」 |
| 二级导航 | 主区 `st.radio(horizontal)` + `.block-container [data-testid="stRadio"]` 覆盖 | 匹配中心（执行匹配/候选结果/报告审批）、评测与设置（评测/设置）只渲染当前子页 |
| 容器卡片化 | `[data-testid="stVerticalBlockBorderWrapper"]` / `[data-testid="stExpander"] details` | 纯白底、1px `#E2E8F0`、12px 圆角、`--v2-shadow` |
| 去原生装饰 | `[data-testid="stDecoration"]`、`.atm-hero::after`、`.atm-hero--image` | 顶部渐变条、hero 粉红光斑、红粉底图全部隐藏 |

### 0.3 样式三层与加载顺序

`assets/css/global.css`（老组件基线）→ `assets/css/app.css`（工作台令牌层）→ `assets/css/streamlit_custom.css`（硬覆盖层，最后加载）。
`app/web/components.py::load_css()` 按此顺序拼接；改 CSS 后必须重启 Streamlit 进程（`load_css` 有 `lru_cache`）。

### 0.4 人才库通讯录（P9）

目标是对齐手机通讯录：左侧 A-Z 分组长列表、右侧悬浮字母索引、点字母平滑滚动。三条 Streamlit 硬约束决定了实现方式（都实测过）：

1. **`st.markdown` 与 `st.html` 会把 HTML 里的 `onclick` 全部剥掉**，渲染后 `element.getAttribute('onclick')` 为 `null`，写在 markdown 里的 `onclick` 点了没反应。所以索引栏不能是 markdown，而是一枚 `st.components.v1.html` 的 40px 宽 iframe，外层容器 `.st-key-talent-index-*` 用 `position: fixed; right: 10px; top: 30%; z-index: 999` 钉在右侧；iframe 与父页同源，里面的 `onclick` 直接调 `window.parent.document.getElementById('letter-tab{N}-' + letter).scrollIntoView({behavior:'smooth', block:'start'})`。
2. **整页跳转会丢登录态**（`?cand=xxx` 走新 session，`st.session_state` 里的 `jwt_token` 清空），所以「详情」不是真链接，而是 `<a class="cand-card__cta" data-cand="...">`：索引 iframe 里注册一次捕获阶段 click 代理，命中后 `preventDefault()`，再代点页面中隐藏的 Streamlit 按钮 `.st-key-cand-open-{cid} button`；按钮回调写 `session_state["talent_cid"]` 并 `st.rerun()`。
3. **隐藏按钮不能用 `display: none`**，否则 JS 的 `click()` 无效；用 `position: absolute; left: -10000px; width/height: 1px; opacity: 0` 移出视口。

渲染结构：`directory_html()` 拼「字母标题 + 该组全部卡片」一次 `st.markdown`；字母锚点 id 带 tab 前缀（`letter-tab0-L`）避免多 tab 重复 id。索引只渲染当前筛选结果里存在的字母，每个 tab 各有一份索引 iframe，未激活面板被隐藏，视觉上只有一份。改这套渲染前先看 `tests/test_web_style.py` 里的结构断言。

### 0.5 岗位卡片（P9.1）

老问题：`st.columns([7, 1.1])` 给按钮只留 13.6% 宽度，「查看 JD 详情」被裁成「查」；技能标签直接拼在 markdown 里，没有容器也没有 flex-wrap，像纯文本散着；卡片底色靠 `[class*="st-key-jobcard"]` 给容器上样式，实际渲染时与页面底色糊在一起。

现在整张卡是 `components.job_card_html()` 产出的纯 HTML，一次 `st.markdown` 渲染（不再有列、也没有 `stHorizontalBlock`）：

- **容器**：`width:100%; box-sizing:border-box; padding:20px`，白底、`1px solid #E2E8F0`、12px 圆角、`0 1px 2px` 轻阴影，hover 边框变 `#2563EB` 并抬起 1px。
- **左右分栏**：`__main` 用 `flex: 1 1 420px; min-width: 0`，`__side` 用 `flex: 0 0 auto; margin-left: auto`。卡片 `flex-wrap: wrap`——信息区挤不到 420px 时，操作区整体换到下一行靠右，**按钮任何宽度下都完整显示**（1440 / 1180 / 900 三档实测 `ctaInside=true`、文案完整）。
- **标签**：`__tags` 是 `display:flex; flex-wrap:wrap; gap:8px; margin-top:12px`；单标签 `#EFF6FF` 底、`#2563EB` 字、`padding:2px 8px`、`border-radius:12px`、12px 字号、无边框。
- **按钮**：实心蓝底 `#2563EB`、`border-radius:6px`、`padding:7px 14px`、`white-space:nowrap`。
- **点击怎么走**：仍然是 `<a class="job-card__cta" data-click-key="job-open-{i}">`，配 `components.click_proxy_html()` 的代理脚本（跑在 `components.html` 的 iframe 里，容器 `.st-key-job-proxy` 移出视口），代点隐藏的 `st.button(key=f"job-open-{i}")` 写 `session_state["active_job_id"]`——绕开 `onclick` 被剥和整页跳转丢 token 两个坑。

---

# 附：历史规范（P6.6 浅灰工作台）

## 0. P6.6 覆盖层（新）

### 0.1 色板

| 令牌 | 取值 | 用途 |
| --- | --- | --- |
| `--bg` | `#F5F6F7` | 页面浅灰底（替代原米白 `--paper`） |
| `--surface` / `--surface-2` | `#FFFFFF` / `#FAFAFB` | 卡片底 / 表头与分组行底 |
| `--line` / `--line-strong` | `#E9EAEE` / `#DCDFE6` | 边框 / 强调边框 |
| `--text` / `--text-2` / `--text-3` | `#1F2329` / `#646A73` / `#8F959E` | 正文 / 次级 / 说明 |
| `--primary` / `--primary-dark` | `#00B6AD` / `#009E96` | 主色：选中态、主按钮、链接 |
| `--primary-weak` | `#E6F8F7` | 选中底、行悬停底 |
| `--ok` / `--warn` / `--bad` | `#00A870` / `#ED7B2F` / `#E34D59` | 成功 / 注意 / 危险 |
| `--side` / `--side-2` / `--side-text` | `#0E2B2A` / `#123634` / `#D7E3E2` | 深青侧栏底 / 悬停底 / 侧栏文字 |

### 0.2 字体

全站 `--font-sans: "Microsoft YaHei", "微软雅黑", "PingFang SC", "Segoe UI", system-ui, ...`。
**不再使用宋体/衬线**；`html, body, .stApp *` 统一强制继承，只有 Material 图标字体豁免。
Streamlit 主题同步改为 `primaryColor=#00B6AD`、`backgroundColor=#F5F6F7`、`textColor=#1F2329`。

### 0.3 信息结构与组件

| 组件 | 类名 | 规则 |
| --- | --- | --- |
| 页头 | `.atm-pagehead` | 一句标题 + 一句副标题；按钮放右侧，不放长说明 |
| 指标条 | `.atm-kpi(s)` | 3–4 个关键数字；没有数据就写 `—`，不编造 |
| 岗位行 | `.atm-jobrow` | 标题 + 城市/年限/学历 + 技能标签 + 统计列 + 状态 |
| 人才表 | 用 `st.dataframe(on_select="rerun")` | 六列固定：姓名 / 投递岗位 / 校招或社招 / 性别 / LLM 评分 / 匹配度 |
| 面板 | `.atm-panel` | 白底 + 1px 边框，标题在 `.atm-panel__title` |
| 悬停说明 | `.atm-tip[data-tip]` | 说明文字一律进 tooltip，禁止在正文堆小字 |

### 0.4 侧栏

深青底 + 菜单行（隐藏 radio 圆点、选中态用 `inset` 色条）。收起后保留 10px 热区：
`section[data-testid="stSidebar"][aria-expanded="false"]:hover` 与 `body:has(.atm-side-hot:hover)` 都会把宽度拉回 262px，
保证「收起来还能拉回来」。

### 0.5 两条硬约束（改样式前先读）

1. 新样式只加到 `assets/css/app.css`，不要删 `global.css` 里的老组件样式——报告/评测页仍在用；
2. 改完跑 `pytest tests/test_web_style.py tests/test_web_display.py`，并重启 Streamlit（模块缓存）。

---

## 1. 色板

| 令牌 | 取值 | 用途 |
| --- | --- | --- |
| `--navy` | `#0B3D91` | 主色：标题、主按钮、分数、链接、步骤条已完成态 |
| `--navy-700` | `#0A3278` | 主色按下/悬停 |
| `--navy-100` | `#E8EDF7` | 浅主色：已完成步骤底、引文左边线 |
| `--navy-050` | `#F2F5FB` | 最浅主色：引文底、已核验徽章底 |
| `--crimson` | `#C8102E` | **仅**当前步骤高亮、警示徽章、未通过回查、`<mark>` 下划线 |
| `--crimson-100` | `#FBEAEC` | 朱红浅底 |
| `--paper` | `#F6F2E9` | 页面米白底（叠 28px 点阵） |
| `--paper-deep` | `#EFE9DC` | 未判定/灰态浅底 |
| `--white` | `#FFFFFF` | 卡片底 |
| `--ink` / `--ink-soft` | `#14213D` / `#3D4A66` | 正文主色 / 次级正文 |
| `--muted` / `--muted-light` | `#6B7280` / `#98A2B3` | 说明文字 / 占位说明 |
| `--line` / `--line-strong` | `#E4DDCE` / `#D5CCB8` | 分隔线 / 强调边框 |

语义色只用于徽章，不与主色混用：成功 `#0F6B4F / #E9F5F0`，注意 `#9A5B00 / #FFF7E6`，危险 `#B42318 / #FEF3F2`。

## 2. 字号层级

| 层级 | 字号 | 字体 | 用法 |
| --- | --- | --- | --- |
| Display | `2.35rem`（紧凑 hero `1.75rem`） | Noto Serif SC | 每页 hero 主标题，一页只有一处 |
| H2 | `1.45rem` | Noto Serif SC | 报告大分区 |
| H3 | `1.06rem` | Noto Serif SC | `.atm-section` 分区标题 |
| Body | `0.95rem` | Noto Sans SC | 正文、列表 |
| Small | `0.84rem` | Noto Sans SC | 卡片正文、引文、说明 |
| Micro | `0.74rem` | Noto Sans SC | 徽章、眉标（letter-spacing .2em）、来源标注 |

字体栈（离线优先，不引外链）：
`"Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, Georgia, serif`、
`"Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif`。

## 3. 间距刻度

`4 / 8 / 12 / 16 / 24 / 32 / 48`（`--sp-1 … --sp-12`）。规则：

- 卡片内边距 16（`--sp-4`），大卡片 24（`--sp-6`）；
- 分区之间 32（`--sp-8`），分区标题与内容之间 12；
- 两列之间 12–16，不使用 20 以上的非刻度值。

## 4. 圆角

| 令牌 | 值 | 用途 |
| --- | --- | --- |
| `--r-sm` | 4px | 徽章、引文、按钮 |
| `--r-md` | 10px | 卡片、空态、展开块 |
| `--r-lg` | 16px | hero |
| `--r-pill` | 999px | 标签、步骤条 |

阴影只有两级：`--shadow-1`（卡片默认）、`--shadow-2`（hero）。

## 5. 组件规范

### 5.1 hero

- 结构：背景图（`.atm-hero--image`，CSS 变量 `--atm-hero-img` 注入 data URI）→ 深蓝渐变叠加 → 眉标 + 衬线标题 + 一句话说明 + 可选标签行。
- **文字绝不画进图里**；图只提供质感，所有文案都是 HTML。
- 图缺失时自动退回纯渐变（`.atm-hero` 基础背景），不出现破图。
- 首页用标准高度（≥208px），其余页用 `.atm-hero--compact`。

### 5.2 步骤条

- 固定（`position: sticky; top: 0`）在内容顶部，胶囊容器 + 六个步骤。
- 步骤固定顺序：**上传 → 召回 → 精判 → 人工审批 → 报告 → 评测**。
- 当前步骤用朱红底 + 朱红字（`--current`），已完成用浅蓝底 + 深蓝字（`--done`），未开始为灰字。
- 图标来自 `assets/img/step-icons/*.svg`（16px，2px 线宽，深蓝描边 + 单点朱红）。

### 5.3 卡片

- 白底 + `--line` 1px 边框 + `--r-md` 圆角 + `--shadow-1` + 16px 内边距。
- 卡片标题用衬线体加粗，副标题（职责/说明）用 `--muted` 小字，两者之间 4px。
- 同一行的卡片高度拉齐（`height: 100%`）。

### 5.4 分区标题

`.atm-section h3::before` 挂 `--atm-section-accent`（`assets/img/section-accent.svg`，16×24：一条深蓝竖线 + 一条朱红短竖线 + 一个淡水印菱形）。副标题左缩进 26px 与文字对齐。

### 5.5 徽章

| 类 | 语义 | 底色/字色 |
| --- | --- | --- |
| `--met` | MET / 满足 | 绿 |
| `--partial` | PARTIALLY_MET / 部分满足 | 琥珀 |
| `--notmet` | NOT_MET / 不满足 | 危险红 |
| `--unknown` | UNKNOWN / 证据不足 | 灰（米白深一档） |
| `--verified` | 证据已回查 | 浅蓝 |
| `--unverified` | 未通过回查 | 朱红（这是全站唯一的“警示用朱红”） |
| `--accent` | 当前步骤 / 需人工复核 | 朱红浅底 |

徽章旁边配 `.atm-confidence` 显示置信度（`0.86` 这种两位小数，等宽数字）。

### 5.6 mark 高亮

- `mark` 用朱红 10% 透明底 + 2px 朱红下划线，不用荧光黄。
- 用法：点击某条结论 → 展示证据引文，把命中的那句原文包在 `<mark>` 里；引文容器用 `.atm-quote`（衬线体）。

### 5.7 空态

`.atm-empty` = 左侧插画（`empty-recall.webp` / `empty-evidence.webp`）+ 右侧标题 / 说明 / 下一步提示。
规则：

- 空态必须有**一句可执行的下一步**（`atm-empty__hint`），禁止只写“暂无数据”；
- 插画 `loading="lazy"`，缺失时该列折叠成图标位，不出现破图；
- `needs_manual_check=True` 用 `.atm-quote--warn` + `--accent` 徽章，不用空态。

### 5.8 质量指标

`.atm-quality` 四列（≤1100px 变两列）：证据核验通过率、判定准确率、平均时延、verified 分布。
每个数字下方标注来源（`来源：live_metrics_*.json` / `来源：当前会话`），**没有数据就写“数据未接入”**，禁止写死假数字。

## 6. 素材清单

| 文件 | 尺寸 | 来源 | 兜底 |
| --- | --- | --- | --- |
| `assets/img/hero-bg.webp` | 2000×760 | `scripts/gen_assets.py` 调绘画模型 | 纯渐变 |
| `assets/img/empty-recall.webp` | 960×720 | 同上 | 隐藏插画列 |
| `assets/img/empty-evidence.webp` | 960×720 | 同上 | 隐藏插画列 |
| `assets/img/step-icons/*.svg` | 32×32 画布 | 脚本内几何规则生成（模型出图风格不统一） | 省略图标只留文字 |
| `assets/img/section-accent.svg` | 18×28 | 脚本生成 | 1px 竖线 |
| `assets/img/pattern-dots.svg` | 28×28 | 脚本生成 | 纯色底 |

约束：webp 单张 < 200KB（`gen_assets.py` 会自动降质量/降边长）；所有 `<img>` 带 `loading="lazy"`；运行时禁止调用绘画 API。

## 7. 改样式时的顺序

1. 先改 `assets/css/global.css` 里的令牌（颜色/字号/间距）；
2. 需要新结构再改 `app/web/components.py` 的 `*_html()`（纯函数，可被 pytest 直接断言）；
3. 最后才动 `app/web/views/*.py` 的调用；
4. 改完必须重启 Streamlit（模块缓存），并跑 `pytest tests/test_web_style.py tests/test_web_display.py`。
