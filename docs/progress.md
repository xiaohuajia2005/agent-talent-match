# 项目进度（Progress）

> 更新时间：2026-12-05
> 当前阶段：**P4（MatchReport 持久化 + 可解释加权打分 + 召回-精判评测基线）**
> 状态：**待 owner 验收**（验收通过后进入 P5）

## 阶段看板

| 阶段 | 状态 | 备注 |
| --- | --- | --- |
| P0 立项与契约 | ✅ 已验收（2026-12-05） | git 初始提交 `a25135e` |
| P1 数据与检索底座 | ✅ 已验收（2026-12-05） | 62 passed / 1 skipped；FastAPI 5 接口 |
| P2 召回与 JD 解析 | ✅ 已验收（2026-12-05） | 116 passed / 2 skipped；`/match/recall`、`/jobs/parse` |
| P3 精判与人工门控 | ✅ 已验收（2026-12-05） | 最终 **177 passed / 2 skipped**；含验收补丁「精判漏判闸门」 |
| P4 报告与评测 | 🟡 待验收 | **229 passed / 4 skipped**（含集成 231 passed / 2 skipped）；新增报告表 + 打分纯函数 + 两个查询接口 + 评测脚本 |
| P5 前端与批量运营 | ⚪ 未开始 | 依赖 P4 验收 |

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

## 已知偏差 / 待确认

| 项 | 说明 | 影响 |
| --- | --- | --- |
| 无真实 LLM / Embedding Key | 全链路仍跑 Mock；真实模型的判定分布、证据命中率未知 | P4 评测样例只是"指标算法演示"，不能当质量结论 |
| Qdrant 集成测试仍未实跑 | 本机无 Docker，`RUN_QDRANT_INTEGRATION=1` 从未执行 | 与 P1/P2/P3 同一遗留项 |
| 评测 `--live` 未实跑 | 需要真实 Qdrant；样例集不含 `job` 对象，live 模式会跳过并在 `notes` 记录 | 接入真实环境后需产出一份 live 报告 |
| 报告列表无独立响应 schema | 复用 `report.schema.json` 校验数组内每条，`count`/`job_id`/`limit` 在代码层校验 | 若后续前端强依赖包装结构，再补 `report_list.schema.json` |
| approve 携带 degraded 候选人 | 当前允许入库（人工已确认标记），报告内保留 `needs_manual_check` / `risk_flags` | 若业务要求"有降级则禁止入库"，需改 approve 分支并补契约 |
| 目录名仍非 ASCII | 项目目录两个连字符是 `U+2011`（owner 称已改名，实测未改） | 手动 `cd` 需复制真实路径；不影响代码与 git |
| git 基线仍停在 P0 | 仓库只有 `a25135e` 一个提交，P1~P4 产物仍未跟踪/已修改 | 需 owner 按阶段补提交 |
| 报告表无删除/失效接口 | 只读设计，`approve` 幂等覆盖同 `report_id` | 撤回/作废属后续运营需求 |

## 下一步（P5 启动前）

1. owner 按 P4 报告 §C5 逐条验收，并分批提交 P1~P4 git 基线；
2. 提供真实 LLM / Embedding Key，跑一次真实召回 + 精判 + 报告，核对分数与证据质量；
3. 装 Docker 跑 `RUN_QDRANT_INTEGRATION=1`，补齐 P1/P2 遗留验证；
4. P5 设计输入：前端（候选人列表 / 报告详情 / 审批操作）、批量异步评分、报告导出；本阶段已把只读数据面（报告表 + 两个 GET）准备好。
