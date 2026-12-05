# ADR-0006：MatchReport 持久化、可解释加权打分与评测基线（P4）

- 状态：已接受（2026-12-05），对应阶段 P4
- 前置：ADR-0002（证据链）、ADR-0004（召回与 RRF）、ADR-0005（精判与人工门控）
- 影响面：`app/report/**`（新增）、`app/evaluation/**`（新增）、`scripts/run_evaluation.py`（新增）、`app/agent/service.py`、`app/api/routes.py`、`app/config.py`、`app/contracts.py`、`docs/contracts/report.schema.json`（新增）、`docs/contracts/session.schema.json`（新增可选 `report_id`）

## 1. 边界

P4 只做三件事：**把 P3 的草稿变成可复算的分数**、**把人工批准的报告落库**、**给召回/精判一条可量化的评测基线**。

明确不做：

| 不做 | 原因 |
| --- | --- |
| 重新调用 LLM / 重新召回 | 违反"复用 P3 draft"；重算会让报告不可复现 |
| 新增 Agent 循环、新节点、改状态机 | 卡片明确禁止；P4 只做纯函数与旁路写入 |
| 前端、批量异步任务 | 留给 P5 |
| 改 P2 召回逻辑 | 越界；评测只"读取并打分"，不调参 |

## 2. 打分公式（weighted_average_v1）

输入只有三样，全部来自 P3 已产出的东西：

- `requirement.weight`（来自 `state["job"].requirements`，P3 已持有）
- `requirement_verdicts[].verdict`（来自 `state["draft"]`）
- `requirement_verdicts[].evidences`（含 `verified`）

### 2.1 取值

| verdict | value | 说明 |
| --- | --- | --- |
| `MET` | 1.0 | 满足 |
| `PARTIALLY_MET` | 0.5 | 部分满足 |
| `UNMET`（即 NOT_MET） | 0.0 | 不满足 |
| `UNKNOWN` | null | 不参与分母（不让"没判"当成"不满足"） |

### 2.2 计算步骤（对每个候选人）

1. **证据闸门**：`MET` / `PARTIALLY_MET` 若没有任何 `verified=true` 的 evidence，则该条降级为 `UNKNOWN`，置 `degraded=true`、`risk_flags += EVIDENCE_MISSING:<id>`。P3 已保证不会出现，P4 仍再做一次纯函数兜底（防止草稿被外部改写）。
2. **权重清洗**：`w' = min(1, max(0, weight))`（契约 `weight ∈ [0,1]`，脏数据在这里被夹紧）；缺失/非数字权重按 0 处理。
3. **分母**：`S = {r | value ≠ null}`，`W_S = Σ_{r∈S} w'_r`。
   - `W_S == 0` 且 `S` 非空 → 启用 **uniform 兜底**：`S` 内每条 `w' = 1.0`，`weight_normalization="uniform_fallback"`。
   - `S` 为空 → `total_score=0.0`、`recommendation=INSUFFICIENT_EVIDENCE`、`coverage=0.0`。
4. **分项得分**：`points_r = round(100 * w'_r * value_r / W_S, 2)`；`UNKNOWN` 记 0.0。
5. **总分**：`total_score = round(Σ points_r, 2)`——**先算分项再加总**，保证"分项和 == 总分"可逐条复核（契约脚本 [9/9] 与单测都按此复算）。
6. **覆盖率**：`coverage = round(Σ_{r∈S} w'_r / Σ_{r∈all} w'_r, 4)`；`Σ_all == 0` 时按 1.0（无权重则视为全覆盖）。
7. **推荐档位**：`≥80 STRONG_MATCH`、`≥60 MATCH`、`≥40 WEAK_MATCH`、`<40 NO_MATCH`；`S` 为空 → `INSUFFICIENT_EVIDENCE`。
8. **风险标记**（不改变分数，只做可解释提示）：`MUST_HAVE_UNMET:<id>`、`MUST_HAVE_UNKNOWN:<id>`、`EVIDENCE_MISSING:<id>`。

> 为什么 UNKNOWN 不进分母：把"没判出来"当成 0 分会让"证据不足"和"明确不满足"混为一谈，这正是 ADR-0002 要避免的。代价是覆盖率低的候选人可能拿到高分，所以 `coverage` 与 `risk_flags` 必须随分数一起展示。

### 2.3 报告级汇总

`summary.candidates = len(candidates)`，`best_candidate_id` / `best_score` 取 `(total_score desc, rank asc)` 第一名，`average_score = round(mean(total_score), 2)`，`recommendation` 跟随 best candidate。无候选人 → 三项为 null / 0.0 / `INSUFFICIENT_EVIDENCE`。

## 3. 报告落库

- **独立表、独立文件**：`match_reports` 表放业务库 `REPORT_DB_PATH`（默认 `data/app.sqlite`），与 LangGraph 的 `data/checkpoints.sqlite` 完全解耦——checkpoint 是运行态、可丢；报告是业务事实、要长期留。
- **只存已批准**：`approval_status` 枚举只有 `APPROVED`，写入动作只挂在 `submit_review` 的 `approve` 分支（图跑完 finalize 之后）。`re_evaluate` 不落库；重评达上限时图会自行终止在 `NEEDS_MANUAL_CHECK`（此时会话不再处于待审，无法 approve），也不会落库。被 approve 的草稿即使带 `needs_manual_check`/`degraded` 标记也照常入库——人工已经看过这些标记并选择了批准，报告里保留标记本身就是可解释性的一部分。
- **幂等**：`report_id = "rep-" + sha256(f"{thread_id}:{job_id}")[:12]`，`thread_id` 加唯一索引；同一会话重复 approve 被 `SESSION_NOT_PAUSED` 409 拦住，即使并发也只会 `INSERT OR REPLACE` 同一行。
- 表结构：

```sql
CREATE TABLE IF NOT EXISTS match_reports (
  report_id       TEXT PRIMARY KEY,
  job_id          TEXT NOT NULL,
  thread_id       TEXT NOT NULL UNIQUE,
  total_score     REAL NOT NULL,
  recommendation  TEXT NOT NULL,
  approval_status TEXT NOT NULL,
  created_at      TEXT NOT NULL,
  approved_at     TEXT NOT NULL,
  payload         TEXT NOT NULL          -- 完整 report JSON（契约同源）
);
CREATE INDEX IF NOT EXISTS idx_match_reports_job ON match_reports(job_id, approved_at DESC);
```

- 查询：`GET /match/reports/{report_id}` 未命中 404 `REPORT_NOT_FOUND`；`GET /match/reports?job_id=...` 按 `approved_at DESC` 返回列表（`count` 与实际条数一致，单条仍过 `report.schema.json`）。
- 会话视图新增可选 `report_id`：来源是报告表按 `thread_id` 反查，**不写回图状态**——避免为了一次展示去动已完成会话的 checkpoint。

## 4. 评测基线

### 4.1 指标定义

对一条 query：黄金集期望集合 `E`、系统预测有序列表 `P`、截断 `k`：

- `TP = |E ∩ P[:k]|`
- `Precision@k = TP / min(k, |P[:k]|)`（预测不足 k 时按实际条数算，避免小样本被系统性压低）
- `Recall@k = TP / |E|`（`E` 为空 → 0.0，并计入宏平均；空期望属于黄金集标注缺陷，由数据治理保证不出现）
- `F1@k = 2PR/(P+R)`（P+R=0 → 0.0）

汇总两层：

- **macro**：对每条 query 的 P/R/F1 求平均（各 query 先四舍五入到 4 位再求平均，保证报告数字可手算复现）；
- **micro**：先汇总 `TP/FP/FN`（`FP = |P[:k]| - TP`，`FN = |E| - TP`）再算 P/R/F1，避免小 query 被大 query 淹没。

### 4.2 运行方式

- `RUN_EVALUATION=1` 才允许"实跑"（真实召回）；默认关闭，`pytest` 永不触发真实检索。
- 脚本 `scripts/run_evaluation.py` 两种模式：
  - `offline`（默认）：直接读黄金集自带的 `predicted_candidates`；**任一 query 缺该字段直接失败退出**（不允许静默跳过，否则指标会被悄悄算小）；
  - `--live`：逐条调 P2 召回；需要 `RUN_EVALUATION=1`，缺 `job` 对象的 query 会在 `notes` 里记录并跳过。
- 输出 JSON（`EVALUATION_REPORT_DIR/eval_<UTC时间戳>.json`）：`schema_version / generated_at / dataset / mode / k / notes / metrics`，`metrics` 内含 `queries / macro / micro / per_query`。
- **不硬编码断言**：脚本只算数、只落盘、只打印；"指标是否达标"由人看报告决定。

## 5. 错误码

| 错误码 | HTTP | 场景 |
| --- | --- | --- |
| `REPORT_NOT_FOUND` | 404 | report_id 不存在 |
| `REPORT_BUILD_FAILED` | 500 | 草稿结构异常导致无法打分（缺 job/requirements 等） |
| 其余复用 | — | `BAD_REQUEST`（缺 job_id）/ `VALIDATION_ERROR` |

## 6. 备选方案与否决理由

| 方案 | 否决理由 |
| --- | --- |
| 在 finalize 节点内写报告 | 违反"不改 P3 状态机"；且节点内写库会让图持有业务存储，重放/重试都会重复写 |
| 分数 = Σ(w·v) 不除权重分母 | 权重和不为 1 时分数会超出 0~100，无法跨岗位比较 |
| UNKNOWN 记 0 分 | 把"证据不足"和"明确不满足"混为一谈，与 ADR-0002 冲突 |
| 报告表与 checkpoint 同库同表 | 运行态与业务事实混在一起，清理 checkpoint 会误删报告 |
| 评测脚本内 assert 指标阈值 | 固定阈值会把"数据变化"变成"CI 红灯"，与"输出 json 供人判断"冲突 |

## 7. DoD 对应

| DoD | 落点 |
| --- | --- |
| 1. 加权打分可复算、每条得分绑证据 | `app/report/scoring.py`、`docs/contracts/report.schema.json`、`tests/test_scoring.py`、契约脚本 `[9/9]` |
| 2. 独立 sqlite、审批后入库 | `app/report/store.py`、`app/agent/service.py`（approve 分支）、`tests/test_report_store.py` |
| 3. 两个查询接口 + OpenAPI | `app/api/routes.py`、`tests/test_report_api.py` |
| 4. 评测脚本 + 样例黄金集 + 指标输出 | `scripts/run_evaluation.py`、`app/evaluation/metrics.py`、`eval/golden_set.sample.json`、`tests/test_evaluation_metrics.py` |
| 5. 单测全过、契约无报错 | 全量 pytest + `scripts/validate_contracts.py` |
| 6. 文档同步 | 本 ADR、`docs/api.md` §6、`progress.md`、`backlog.md`、`.env.example` |
| 7. 不做前端/异步 | 本 ADR §1 |
