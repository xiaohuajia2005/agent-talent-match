# 前端视觉规范（P5 · 学术机构风格）

> 目标：把演示前端从“默认 Streamlit”升级为“学术机构官网”气质——深蓝 + 米白 + 衬线标题，
> 朱红只在两处出现：**当前步骤** 与 **警示/未通过**。
> 代码落点只有两处：`assets/css/global.css`（唯一全局样式）与 `app/web/components.py`（组件拼装）。
> 任何页面都不得再写自己的 `<style>`。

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
