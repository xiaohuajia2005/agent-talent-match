# 项目进度（Progress）

> 更新时间：2026-12-05
> 当前阶段：**P4.5 真实链路已跑通；P5 待启动**
> 状态：**P1~P4 + P4.5 均已在真实 Ollama/Qdrant/DeepSeek 上实跑；240 passed / 4 skipped**

## 阶段看板

| 阶段 | 状态 | 备注 |
| --- | --- | --- |
| P0 立项与契约 | ✅ 已验收（2026-12-05） | git 初始提交 `a25135e` |
| P1 数据与检索底座 | ✅ 已验收（2026-12-05） | 62 passed / 1 skipped；FastAPI 5 接口 |
| P2 召回与 JD 解析 | ✅ 已验收（2026-12-05） | 116 passed / 2 skipped；`/match/recall`、`/jobs/parse` |
| P3 精判与人工门控 | ✅ 已验收（2026-12-05） | 最终 **177 passed / 2 skipped**；含验收补丁「精判漏判闸门」 |
| P4 报告与评测 | ✅ 已验收（2026-12-05） | **229 passed / 4 skipped**（集成 231/2）；git `ef2217b` |
| P4.5 真实链路验证 | ✅ 已实跑（2026-12-05） | Ollama 0.3.6 + bge-m3（1024 维）+ Qdrant 1.20.3 exe + DeepSeek `deepseek-flash`；write→recall→HITL→report→live eval 全通 |
| P5 演示前端（Streamlit） | ✅ 已交付（2026-12-07） | 6 个页面 + 链路自检脚本；`pytest` 258 passed / 4 skipped；契约 0 错 0 警 |

## P4 产物清单

| 产物 | 路径 | 说明 |
| --- | --- | --- |
| ADR：打分与报告 | `docs/adr/0006-report-scoring.md` | `weighted_average_v1` 公式、报告表结构、评测指标定义、备选方案否决、DoD 对照 |
| 契约：正式报告 | `docs/contracts/report.schema.json` | 含 `$defs`：scoring / job_snapshot / candidate / requirement_score / stats / summary |
| 契约改动：会话 | `docs/contracts/session.schema.json` | 新增可选 `report_id`（`^rep-[a-z0-9]{8,24}$`），只读注入 |
| 打分纯函数 | `app/report/scoring.py` | 价值表、权重夹紧、uniform 兜底、分项 points、覆盖率、档位、风险标记、报告装配 |
| 报告仓储 | `app/report/store.py` | 独立表 `match_reports` + `idx_match_reports_job`；`REPORT_DB_PATH` 回落 `SQLITE_PATH`；UPSERT 幂等 |
| 报告服务 | `app/report/service.py` | publish（构建→契约校验→入库）、get、list_by_job（limit 夹紧）、report_id_for_thread |
| 报告装配接入 | `app/agent/service.py` | `submit_review` 的 approve 分支在 finalize 之后落库；会话视图回填 `report_id`；**未改状态机** |
| 接口 | `app/api/routes.py` | `GET /match/reports/{report_id}`、`GET /match/reports?job_id=`；`get_report_service()` |
| 评测指标 | `app/evaluation/metrics.py` | Recall@k / Precision@k / F1，macro + micro，纯函数 |
| 评测脚本 | `scripts/run_evaluation.py` | offline（读快照）/ `--live`（需 `RUN_EVALUATION=1`）；输出 JSON，不硬编码断言 |
| 样例黄金集 | `eval/golden_set.sample.json` | 4 条 query，自带 `predicted_candidates`，覆盖命中/漏召/全空/k 截断 |
| 样例报告 | `examples/sample_report.json` | 由 `sample_job` + `sample_session.draft` 现算生成，供 `[9/9]` 语义校验 |
| 契约校验扩展 | `scripts/validate_contracts.py` | 10 份 schema / 8 份样例 / **[9/9] 分数复算 · 证据绑定 · 统计自洽 · 档位一致** |
| 单测 | `tests/test_scoring.py`、`test_report_store.py`、`test_report_api.py`、`test_agent_report_flow.py`、`test_evaluation_metrics.py` | 新增 54 例；全部 MockLLM + MemorySaver + 临时 sqlite |
| 文档 | `docs/api.md` §6、`.env.example` | 报告接口、打分复算规则、`REPORT_*` / `EVALUATION_*` 配置 |

## 校验记录

| 日期 | 命令 | 结果 | 备注 |
| --- | --- | --- | --- |
| 2026-12-05 | `python -m pytest`（P4 全量，默认开关） | ✅ **229 passed, 4 skipped**（3.09s） | 4 skipped = 2 Qdrant 集成 + 2 LangGraph sqlite 集成（默认关） |
| 2026-12-05 | `RUN_LANGGRAPH_INTEGRATION=1 python -m pytest` | ✅ **231 passed, 2 skipped**（3.13s） | P3 checkpoint 集成在 P4 改动后仍全绿（approve 会顺带写报告） |
| 2026-12-05 | `python scripts/validate_contracts.py` | ✅ **ERROR 0 / WARN 0** | 10 份 schema + 8 份样例 + `[9/9]` 报告语义 |
| 2026-12-05 | `python scripts/run_evaluation.py`（样例黄金集） | ✅ macro R=0.6250 P=0.3542 F1=0.4250；micro TP4/FP5/FN2 | 输出 `eval/reports/eval_<UTC>.json`（目录已 gitignore） |
| 2026-12-05 | `python scripts/run_evaluation.py --live`（未开开关） | ✅ 按预期失败退出 | 提示需要 `RUN_EVALUATION=1`，单测 `test_script_live_requires_switch` 守护 |
| 2026-12-05 | P3 基线留存 | ✅ 177 passed / 2 skipped；ERROR 0 / WARN 0 | 见 P3 报告 §C |
| 2026-12-05 | P2 基线留存 | ✅ 116 passed / 2 skipped | 见 P2 报告 §C |

## P4 关键决策摘要

1. **打分只吃 P3 草稿**：`score_candidate` 入参是 `draft.candidates[]` + `job.requirements[]`，函数内不 import LLM / 召回 / Qdrant，`inspect` 级隔离靠"纯函数 + 单测直接调用"保证可复现。
2. **UNKNOWN 不进分母**：分母是"已判权重"而非全权重，避免"没判出来"被当成"不满足"；代价由 `coverage` + `risk_flags` 显式暴露。
3. **分项先算、总分再加**：`points` 保留 2 位小数后求和，保证"逐条相加 == 总分"，契约脚本与单测都按同一顺序复算。
4. **权重夹紧到 `[0,1]`**：脏权重（负值、>1、非数字）在纯函数入口清洗，报告里保留的是清洗后值，可审计。
5. **报告写入挂在 `submit_review` 的 approve 分支**：不改 `finalize` 节点、不改状态机；节点内写库会在重放时重复写，旁路写入 + `report_id`/`thread_id` 幂等更安全。
6. **报告库与 checkpoint 分文件**：`REPORT_DB_PATH`（默认 `data/app.sqlite`）vs `LANGGRAPH_CHECKPOINT_PATH`（`data/checkpoints.sqlite`）；checkpoint 可清，报告不可丢。
7. **会话 `report_id` 反查注入**：不写回图状态，避免为一次展示去改已完成会话的 checkpoint。
8. **评测不与 CI 绑定**：脚本只算数、只落盘；样例集自带预测快照，`pytest` 里只断言"指标算法与样例数值稳定"，不触真实检索。
9. **approve 后打分失败要响**：`REPORT_BUILD_FAILED` 直接 500（岗位缺 requirements 等），不产生"看起来通过但没报告"的静默状态。

## P4.5 真实链路验证准备（2026-12-05）

| 产物 | 路径 | 说明 |
| --- | --- | --- |
| ADR：真实链路 | `docs/adr/0007-live-validation.md` | Qdrant 独立 exe、统一 `LLM_*` 覆盖、报告指标口径 |
| Runbook | `docs/runbooks/live-validation.md` | 0 前置清单 → 1 启动 → 2 写数据 → 3 召回自检 → 4 精判 HITL → 5 approve 落库 → 6 live 评测 → 7 指标汇总 → 8 故障对照 |
| Qdrant 初始化 | `scripts/init_qdrant.py` | 幂等建集合 + payload 索引，向量定义只来自 `app/config.py` + `app/ingest/vectors.py`，打印 points |
| 样例数据 | `scripts/make_live_samples.py` → `samples/live/` | 1 个 job（`job-live-0001`）+ 3 份 PDF（强/中/弱；弱简历北京/Java 验证 hard filter） |
| 入库驱动 | `scripts/live_ingest.py` | 纯标准库 POST：`--job` / `--resume` / `--recall-job`（multipart 手拼，不引新依赖） |
| 指标汇总 | `app/evaluation/report_metrics.py` + `scripts/live_metrics.py` | 分数档位、UNKNOWN 占比、缺证据占比、证据命中率、人工复核比例；输出 `eval/reports/live_metrics_*.json` |
| 配置覆盖 | `app/config.py` + `app/clients/llm.py` | 新增 `LLM_BASE_URL/LLM_API_KEY/LLM_MODEL`，齐全时作为 `llm-env` 插到降级链最前；只配 URL 不插 |
| 报表读取 | `app/report/store.py` | 新增 `list_all(limit)`，仅供离线汇总，不进 HTTP 契约 |
| 单测 | `tests/test_report_metrics.py`、`tests/test_llm_client.py` | 新增 6 例（4 指标 + 2 配置装配），全 Mock、零网络 |

校验：`python -m pytest` ✅ **235 passed / 4 skipped**；`python scripts/validate_contracts.py` ✅ **ERROR 0 / WARN 0**。

联调（Mock 模式，独立集合 `*_mock_v1`，不污染真实集合）：

| 步骤 | 结果 |
| --- | --- |
| Qdrant v1.20.3 独立 exe 起在 6333 | ✅ `healthz check passed`；`init_qdrant.py` 建 3 集合 + payload 索引 |
| `RUN_QDRANT_INTEGRATION=1 pytest -k qdrant` | ✅ **11 passed**（首次实跑，71s；集合用后清空） |
| `/jobs/ingest` 结构化 job | ✅ `points_indexed=1`（首次 422：契约要求 `claims` / `meta.parser_version` / `meta.parsed_at`，已补样例） |
| `/resumes/ingest` × 3 | ✅ `points_indexed=2` each、chunks 3/2/1，`text_chars` 1045/538/478 |
| `/match/recall` | ✅ 3 候选、4 路 `vectors_matched`、片段引用命中原文 |
| `/match/analyze` → approve → `/match/reports` | ✅ `rep-*` 入库、detail/list 均可用；`re_evaluate` 分支不产生报告 |
| `live_metrics.py` | ✅ 输出 JSON（Mock 下全部 UNKNOWN → 0 分 INSUFFICIENT_EVIDENCE，属 MockLLM 固定输出，不代表真实质量） |

联调修复 1 处 P4 缺陷：`get_session` 回填 `report_id` 不再要求 `status == FINALIZED`
（approve 后会话为 `NEEDS_MANUAL_CHECK` 时报告已入库但视图拿不到 id）。

## 已知偏差 / 待确认

| 项 | 说明 | 影响 |
| --- | --- | --- |
| 无真实 LLM / Embedding Key | `scripts/init_qdrant.py`、样例数据、runbook 已就绪，但 `.env` 里 `LLM_*` / `EMBEDDING_BASE_URL` 仍为空 | 真实链路的判定分布、证据命中率、分数分布尚未产出 |
| Qdrant 集成测试仍未实跑 | 本机无 Docker；已改为 Windows 独立 exe 路径，`RUN_QDRANT_INTEGRATION=1` 待真实端口起来后补跑 | 与 P1/P2/P3 同一遗留项 |
| 评测 `--live` 未实跑 | 样例黄金集 `job` 是骨架，live 前需替换成 `samples/live/job-backend-0001.json` | 接入真实环境后需产出一份 live 报告 |
| 样例简历正文为英文 | `tests/utils/pdf_factory.py` 文本层 latin-1，中文会变 `?` | 中文简历需换生成方式；不影响英文样本的链路验证 |
| 报告列表无独立响应 schema | 复用 `report.schema.json` 校验数组内每条，`count`/`job_id`/`limit` 在代码层校验 | 若后续前端强依赖包装结构，再补 `report_list.schema.json` |
| approve 携带 degraded 候选人 | 当前允许入库（人工已确认标记），报告内保留 `needs_manual_check` / `risk_flags` | 若业务要求"有降级则禁止入库"，需改 approve 分支并补契约 |
| 目录名仍非 ASCII | 项目目录两个连字符是 `U+2011`（owner 称已改名，实测未改） | 手动 `cd` 需复制真实路径；不影响代码与 git |
| git 基线 | P0~P4 已分阶段提交：`a25135e` → `59f0003` → `f65f9cb` → `33817a0` → `ef2217b`；工作区 clean | P4.5 改动需单独提交（如 `chore(live): 真实链路验证准备`） |
| 报告表无删除/失效接口 | 只读设计，`approve` 幂等覆盖同 `report_id` | 撤回/作废属后续运营需求 |

## 下一步（P4.5 → P5）

1. 起 Qdrant（`C:\Users\qianzhou\qdrant\qdrant.exe`）→ `python scripts\init_qdrant.py`；
2. 在 `.env` 填 `LLM_BASE_URL/LLM_API_KEY/LLM_MODEL` 与 `EMBEDDING_BASE_URL`，按 `docs/runbooks/live-validation.md` 跑完整链路；
3. 产出 live 评测 + `live_metrics.py` 指标，写 Mock vs 真实对比小结；
4. 补跑 `RUN_QDRANT_INTEGRATION=1`，关闭"Qdrant 集成从未实跑"这条遗留；
5. P5 设计输入：前端（候选人列表 / 报告详情 / 审批操作）、批量异步评分、报告导出。

## P4.5 真实链路实跑结果（2026-12-05）

环境：Windows 本地，Qdrant `v1.20.3` 独立 exe（`127.0.0.1:6333`，无 Docker）；Embedding 走本机 **Ollama 0.3.6 + `bge-m3`**（`/v1/embeddings`，1024 维，Cosine）；LLM 走 `LLM_BASE_URL=https://api.deepseek.com` 的 `deepseek-flash`（后端名 `llm-env`）；`MOCK_LLM=false`、`MOCK_EMBEDDING=false`、`RUN_EVALUATION=0`（评测时临时置 1）。

| 步骤 | 结果 |
| --- | --- |
| `init_qdrant.py` | ✅ 3 集合 + payload 索引就绪；`healthz` 回 `mock_llm=false / mock_embedding=false` |
| `/jobs/ingest`（真实 LLM 解析 + 真实 embedding） | ✅ `jobs_v1 points=1`、`chunks_v1 +1`；4 条要求、`hard_filters` 城市 杭州/上海/合肥、`min_years=3`、`must_have_skills=[Python]` |
| `/resumes/ingest` × 3（中文简历 PDF） | ✅ `candidates_v1 points=3`、`chunks_v1 points=4`；文本 444/271/275 字符 |
| `/match/recall`（k=10） | ✅ 召回 **2/3**，北京的 7 年 Java 候选人被硬过滤正确剔除；rank1 `rrf=0.0656 vectors_matched=4`，四路相似度 skill 0.639 / capability 0.389 / responsibility 0.671 / summary 0.834 |
| `/match/analyze`（真实精判） | ✅ `thread-fc86281da127` → `AWAITING_REVIEW`；5 条要求 × 2 候选 = 10 条判定，MET 6 / PARTIALLY_MET 3 / UNKNOWN 1 / UNMET 0，**证据 13 条全部 `verified=true`（`exact-match-v1`，偏移与原文逐字对齐）** |
| `/match/review` approve | ✅ `FINALIZED`；`report_id=rep-ace45d165ee4`（`approval_status=APPROVED`，sqlite `match_reports` 落库）；`GET /match/reports?job_id=` 列表可见 1 条 |
| 报告打分（`weighted_average_v1`） | ✅ `cand-5cfeab0456` 100.0 `STRONG_MATCH`；`cand-81c2ce4f93` 58.83 `WEAK_MATCH`；`average_score=79.41`、`best=100.0` |
| `RUN_EVALUATION=1 run_evaluation.py --dataset eval/golden_set.live.json --live --k 10` | ✅ `Recall@10=1.0000`、`Precision@10=0.5000`、`F1=0.6667`（TP=1 FP=1 FN=0），报告归档 `eval/reports/eval_20261205T085245Z.json` |
| `live_metrics.py` | ✅ `avg=79.41 / min=58.83 / max=100.0`；档位 MATCH 1 / PARTIAL 1 / LOW 0；**精判降级率(UNKNOWN)=0.10**、缺证据条目 0.0、**证据命中率=1.0**、人工复核比例 0.0；归档 `eval/reports/live_metrics_20261205T085251Z.json` |

### 真实 LLM 暴露并修复的 3 处缺陷

| # | 现象 | 修法 | 归属 |
| --- | --- | --- | --- |
| 1 | 真实 LLM 把 `claims[].evidences` 写成**字符串数组**（如 `["个人简介：3 年后端开发经验"]`），三份简历全被契约 422 拦下 | `parser.py` 新增 `_sanitize_claims`：丢弃非对象 evidence（不做臆造转换），MET/PARTIALLY_MET 无证据时按 ADR-0002 降级 UNKNOWN 并留 note；prompt 增第 7 条「本阶段 evidences 一律 `[]`」 | P1 解析域硬化，契约未改 |
| 2 | `run_evaluation.py --live` 调 `build_params` 少传 `job_text`，直接 `TypeError` | 补 `job_text=None`（golden set 只给结构化 `job`） | P4 脚本缺陷 |
| 3 | `tests/test_llm_client.py` 3 例在 `.env` 填了 `LLM_*` 后失败（`Settings` 读到环境值多出 `llm-env` 后端） | 3 处显式传 `llm_base_url="" / llm_api_key=""`，测试不再依赖环境 | 测试隔离 |

新增 `tests/test_resume_parser.py`（4 例）：字符串证据丢弃 + 降级、对象证据保留、UNMET 不改状态、claims 全非法回落 `claim-none`。

校验：`pytest` ✅ **240 passed / 4 skipped / 0 failed**（244 total）；`validate_contracts.py` ✅ **ERROR 0 / WARN 0**；`RUN_QDRANT_INTEGRATION=1 pytest -k qdrant` ✅ **11 passed**。

### Mock vs 真实

| 维度 | Mock（P4 联调） | 真实（本轮） |
| --- | --- | --- |
| Embedding | 哈希伪向量 | bge-m3 1024 维，语义近邻可解释（同岗位 requested 技能面相似度 0.64–0.83） |
| 精判判定 | 固定全 UNKNOWN，0 分 `INSUFFICIENT_EVIDENCE` | MET 6 / PARTIALLY 3 / UNKNOWN 1，分数 100.0 / 58.83 |
| 证据 | 无 | 13 条全部回查通过（命中率 1.0） |
| 候选产出 | 3 份简历全进召回 | 硬过滤剔除北京候选人，只回 2 个 |
| 报告 | `rep-d523062b24da`（0 分占位） | `rep-ace45d165ee4`（APPROVED，可解释的差异分） |
| 单次耗时 | 秒级 | ingest 3 份简历约 2–3 分钟（Ollama CPU 推理 + DeepSeek 推理型输出） |


## P5 演示前端（Streamlit，2026-12-07）

目标：给 GitHub / 人工评审一个能点开就走的演示层，**不改 P0–P4 契约、ADR、召回、状态机与评测基线**，所有业务动作都打既有 FastAPI 接口。

### 设计取舍

| 议题 | 决定 | 理由 |
| --- | --- | --- |
| 框架 | Streamlit 单页 + 侧边栏导航 | 零前后端分离部署、纯 Python、`AppTest` 可无浏览器回归；对"演示层"够用 |
| 目录 | `app/web/{app,api_client,display,config}.py` + `app/web/views/*` | 视图与 HTTP、展示纯函数分离；`api_client`/`display` 不 import streamlit，可单测 |
| 审批按钮 | `approve` + `re_evaluate`（打回重评） | 契约 `review_request.schema.json` 只有这两种决策；**不新增 reject 状态**，"不通过"= 带反馈重评 |
| 评测触发 | 前端以子进程调用 `scripts/run_evaluation.py --live` + `live_metrics.py` | 现有代码没有评测 HTTP 端点；复用既有脚本＝不新增评测逻辑，也不改后端接口 |
| 状态自检 | 首页只读探针 FastAPI / Qdrant / Ollama；embedding 与 LLM 自检为显式按钮 | 默认不烧 token；点按钮才发真实请求 |

### 交付物

| 产物 | 路径 | 说明 |
| --- | --- | --- |
| 入口 | `app/web/app.py` | 侧边栏导航、API 地址切换、上下文清空、全局 `ApiError` 兜底 |
| HTTP 客户端 | `app/web/api_client.py` | 8 个业务方法 + 4 个探针；错误码→中文提示映射（含契约违规前 3 条） |
| 展示纯函数 | `app/web/display.py` | 召回/草稿/报告/评测四类表格行、判定与等级文案、`eval/reports` 读取 |
| 页面 | `app/web/views/home.py`、`resume.py`、`jd.py`、`candidates.py`、`report.py`、`evaluation.py` | 6 个页面 |
| 依赖 | `requirements.txt` 新增 `streamlit>=1.40,<2.0`、`requests>=2.32,<3.0`（注明演示用途） | 后端运行不依赖 |
| 链路自检 | `scripts/web_smoke.py` | 复用前端客户端走完 上传→入库→召回→精判→审批→查报告 |
| 单元测试 | `tests/test_web_api_client.py`（13 例）、`tests/test_web_display.py`（8 例） | 全打桩，不联网 |
| 文档 | `README.md`（项目总览 + P5 演示章节）、`.env.example`（Ollama embedding 备注） | 启动顺序、动线、故障表 |

### 验收结果

| 验收项 | 证据 |
| --- | --- |
| 6 个页面可渲染 | `AppTest` 逐页运行，`exceptions=0`（首页/简历/JD/候选人/报告/评测） |
| 真实数据能展示可解释打分与证据 | 用真实会话 `thread-68d6fabf3e20` + 报告 `rep-fd682babf6eb` 渲染：总分最高 100.00、平均 79.41、`🟢 强匹配`、覆盖率 100%、证据命中 8/8；判定表出现 `✅ 满足` 与 `cand-5cfeab0456-c0` 引用 |
| 完整链路（脚本） | `python scripts/web_smoke.py` 全绿：召回 2/3（北京候选被硬过滤）、精判 `MET 5 / UNKNOWN 0` 与 `MET 1 / PARTIALLY 3 / UNKNOWN 1`、approve 后 `rep-fd682babf6eb`、列表可见 |
| 原有回归不变 | `pytest` **258 passed / 4 skipped / 0 failed**（262 total，基线 240 + 新增 18） |
| 契约校验 | `validate_contracts.py` **ERROR 0 / WARN 0** |
| 服务可访问 | `streamlit run app/web/app.py --server.port 8501` → `HTTP 200` |

### 已知限制

| 限制 | 说明 | 影响 / 后续 |
| --- | --- | --- |
| 无鉴权、无多租户 | 演示定位，所有人看到同一份数据 | 上生产需加登录与租户隔离（P6 范围） |
| 单页单进程 | Streamlit 每次交互重跑脚本；长任务（精判/评测）是同步阻塞 | 批量评分应改为后端任务队列 + 前端轮询 |
| 评测面板依赖本机脚本 | 子进程 + 本地 `eval/reports` | 部署成服务时改为后端异步任务 + 结果表 |
| 会话/报告靠 `st.session_state` | 刷新页面会丢当前上下文（可用 thread_id 重新加载） | 可加 URL query 持久化 |
| 报告页 requirement 原文 | 草稿只带 `requirement_id`，正文靠前端缓存的 `job`；刷新后显示占位 | 建议 P6 在 session 视图补 `requirement_text`（需契约变更评审） |
