# 前端视觉验收清单（P5 视觉增强补丁）

> 范围：只改前端呈现层。未改 FastAPI 路由、`contracts/*.schema.json`、ADR、CI 配置。
> 规范来源：`docs/frontend-style.md`；唯一全局样式：`assets/css/global.css`；主题：`.streamlit/config.toml`。
> 截图环境：Windows 本地真实链路（Qdrant 6333 / Ollama 11434 / FastAPI 8080 / Streamlit 8502），视口 856×883。

## 一、六页是否共用同一套设计语言

| 检查项 | 判定 | 证据 |
| --- | --- | --- |
| 六页同一套色板（深蓝 #0B3D91 / 朱红 #C8102E / 米白 #F6F2E9 / 白卡片） | 通过 | `assets/css/global.css` 顶部令牌 + `.streamlit/config.toml` 主题；`tests/test_web_style.py::test_global_css_declares_design_tokens`、`test_streamlit_theme_config_matches_palette` |
| 六页同一套 hero 骨架（背景图 + 渐变叠加 + HTML 文字） | 通过 | 下图 1、2、3、5、6、7 顶部均为同一 `.atm-hero`；文字不进图（`test_hero_html_keeps_text_out_of_image`） |
| 顶部固定步骤条（上传→召回→精判→人工审批→报告→评测），当前步骤朱红、已完成浅蓝、其余灰蓝 | 通过 | 下图 2（上传）、3（召回）、5（精判）、6（报告）、7（评测）；`test_step_bar_marks_current_and_done` |
| 卡片统一圆角 / 阴影 / 内边距，分区标题左侧 `section-accent` 装饰 | 通过 | 下图 1 状态卡、7 指标卡 |
| 字体：标题衬线（Noto Serif SC 栈）、正文无衬线（Noto Sans SC 栈） | 通过 | 六页标题均为衬线，正文为无衬线；离线优先，未引外链 |
| 各页没有各写一套样式 | 通过 | `app/web/views/*.py` 内不再出现 `<style>` 块，全部走 `components.page()` + `global.css` |

图 1 · 首页（hero + 5 个能力标签 + 步骤条 + 4 张链路状态卡，窄屏自动折成两列）

![首页](../docs/demo/assets/p5b-home.png)

图 2 · 简历上传（step=上传，当前步骤朱红高亮）

![简历上传](../docs/demo/assets/p5b-resume.png)

图 3 · JD 录入 & 人才库检索（step=召回，上传显示为已完成）

![JD 页](../docs/demo/assets/p5b-jd.png)

图 4 · 报告页顶栏（step=报告，上传/召回/精判/人工审批 已完成为浅蓝）

![报告页顶栏](../docs/demo/assets/p5b-report.png)

## 二、报告页的可解释元素

| 检查项 | 判定 | 证据 |
| --- | --- | --- |
| 每条结论带判定徽章 MET / PARTIALLY_MET / NOT_MET(UNKNOWN) | 通过 | 图 5；`test_verdict_badges_cover_backend_values[MET/PARTIALLY_MET/NOT_MET/UNKNOWN]` |
| 置信度显式标注「数据未接入」而非编造 | 通过 | 报告页候选人层与要求层各一行说明（后端 schema 无 `confidence`，见 backlog P2-06） |
| 点击结论用 `<mark>` 高亮原文上下文 | 通过 | 图 6；`test_quote_highlight_uses_mark` |
| `verified=False` 用警示色徽章 + 扣分说明 | 通过 | `verified_badge_html` 的 `.atm-badge--unverified`；报告页对未回查证据打印降级说明并引用 ADR-0002 §2.4 |
| 权重 / 贡献分可见、分数可复算 | 通过 | 图 5 每条要求右侧「权重 0.22 · 贡献 22.0 分」 |

图 5 · 逐条判定表（满足 / 部分满足 / 证据不足）

![判定表](../docs/demo/assets/p5b-report-req.png)

图 6 · 展开「看原文」后，`<mark>` 高亮命中的原文片段 + 已回查徽章

![原文高亮](../docs/demo/assets/p5b-report-mark.png)

## 三、质量指标区必须来自真实产物

| 检查项 | 判定 | 证据 |
| --- | --- | --- |
| 四项指标：证据核验通过率 / 判定准确率 / 平均时延 / verified 分布 | 通过 | 图 7 |
| 有数据时读会话或 `eval/reports/live_metrics_*.json`，不硬编码 | 通过 | `app/web/quality.py::quality_snapshot`；`test_quality_snapshot_from_session_payload`、`test_quality_snapshot_reads_live_metrics` |
| 未接入时显示「数据未接入」+ 原因 | 通过 | 图 8（`判定准确率` 缺人工标注黄金集 P2-06；`平均时延` 后端未采集 P5-10） |

图 7 · 质量指标（会话在场：证据核验通过率 100.0%、verified 13/0）

![质量指标](../docs/demo/assets/p5b-eval.png)

## 四、三种降级场景手测

### 4.1 素材缺失（`assets/img/` 整体移走）

- 做法：`Rename-Item assets\img img_off` → 重启 Streamlit。
- 结果：hero 退化为 CSS 渐变，步骤条只剩文字（图标位不塌），空态不渲染 `<img>`、网格退化单列；**页面不崩、无白屏**。
- 自动化：`test_empty_state_falls_back_when_asset_missing`（monkeypatch `ASSET_DIR` 指向空目录）、`test_empty_state_embeds_asset_when_present`。

图 8 · 素材缺失降级（同一份代码，hero 走渐变兜底，步骤条无图标但结构完整）

![素材缺失降级](../docs/demo/assets/p5b-degrade-noassets.png)

### 4.2 评测未接入（`eval/reports/` 移走 + 全新浏览器会话）

- 做法：`Rename-Item eval\reports reports_off` → 新开标签页（无 session）。
- 结果：四张指标卡全部显示「数据未接入」并给出原因，不出现任何假数字。
- 自动化：`test_quality_snapshot_flags_missing_data`。

图 9 · 评测未接入（四卡全部「数据未接入」+ 待办编号）

![评测未接入](../docs/demo/assets/p5b-degrade-noeval.png)

### 4.3 证据缺失（候选人无任何已回查证据）

- 做法：用隔离 harness（`%TEMP%\atm_evidence_demo.py`，不入库）直接渲染报告页同一组件 `empty_state("evidence", …)` 与 `verified_badge_html(False)`，避免为截图伪造报告数据。
- 结果：插画 + 明确文案 + 下一步动作，同时给出 `UNKNOWN` 与「未通过回查」警示徽章。
- 自动化：报告页 `_has_verified_evidence()` 分支；`empty_state` 与徽章映射用例见 `tests/test_web_style.py`。

图 10 · 证据缺失降级（插画 + 文案 + UNKNOWN / 未通过回查 双徽章）

![证据缺失降级](../docs/demo/assets/p5b-degrade-noevidence.png)

## 五、回归

| 项目 | 结果 |
| --- | --- |
| `pytest` 全量 | 275 passed / 4 skipped（原 259 + 新增 `tests/test_web_style.py` 16 个） |
| `scripts/validate_contracts.py` | ERROR 0 / WARN 0 |
| 六页 AppTest | `exceptions=0`（`missing ScriptRunContext` 为 bare mode 正常噪声） |
| 素材体积 | hero 194,350B / empty-recall 145,632B / empty-evidence 132,920B，均 <200KB；图片 `loading="lazy"` |
| 运行时是否调用绘画 API | 否。素材离线生成（`scripts/gen_assets.py`），运行时只读文件 |

## 六、已知取舍

1. 六个步骤图标改为**手绘统一描边 SVG**（`assets/img/step-icons/*.svg`，32×32、`stroke-width=2`、单点朱红），原因是绘画模型出的是带白底的填充插画，20px 尺寸下风格不统一；模型版未入库。
2. 856px 窄视口下表格（判定表 / 人才库表）需要横向滚动，宿主机窗口宽度就是这么窄，未做卡片化改造。
3. `documents` 里的空态插画是模型生成的 webp，视觉上比手绘 SVG 更"重"，如果后续要更克制的观感，可只保留渐变 + 图标。
