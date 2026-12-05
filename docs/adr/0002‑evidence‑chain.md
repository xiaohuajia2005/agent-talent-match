# ADR-0002 证据链与降级策略（Evidence Chain）

- 状态：Accepted（P0 定稿，P1 落地）
- 日期：2026-12-05
- 决策人：项目 owner
- 影响范围：`evidence.schema.json`、`candidate.schema.json`、`job.schema.json`、`match_report.schema.json`、`scripts/validate_contracts.py`、P2 匹配链路

---

## 1. 背景

招聘匹配是**影响他人职业机会**的决策场景，报告里出现一句"候选人熟悉向量检索"，如果没有原文出处：

- HR 无法核实，只能盲信模型；
- 候选人被拒时无法申诉；
- 模型幻觉无法在事后审计中被发现。

LLM 的典型失败模式有三类：把"了解"写成"精通"、把相邻两段拼成一句没说过的话、直接编造一条不存在的经历。因此必须把"结论"与"证据"在**数据结构层面**绑定，而不是靠提示词请求模型"注意引用"。

## 2. 决策

### 2.1 规则 R1：结论与证据强绑定

| 结论状态 | 是否允许携带证据 | 证据要求 |
| --- | --- | --- |
| `MET` | 必须 | ≥1 条，且至少 1 条 `verified=true` |
| `PARTIALLY_MET` | 必须 | ≥1 条，且至少 1 条 `verified=true` |
| `UNMET` | 可选 | 通常为空；若有，用于说明"为何判定不满足" |
| `UNKNOWN` | 可选 | 为空表示信息不足 |

**MET / PARTIALLY_MET 而 `evidences` 为空，属于非法数据**，必须在写入前被拒绝，而不是在展示时补救。

实现位置：三份 schema 的 `$defs.verdict` 用 `if/then` + `minItems: 1` + `contains {verified: true}` 做硬约束；`scripts/validate_contracts.py` 再做一次显式语义检查并给出人话报错（双层防线，schema 负责"挡"，脚本负责"说清楚为什么"）。

### 2.2 规则 R2：证据的最小单元

一条 evidence 只能描述**一个 chunk 内一段连续原文**：

- `chunk_id`：可回溯到 Qdrant payload 的分块 ID（`cand-*` / `job-*`）；
- `quote`：**逐字**引用，禁止改写、缩写、翻译、拼接、跨 chunk 合并，长度上限 500 字符；
- `start_offset` / `end_offset`：字符偏移（不是字节偏移），左闭右开；
- `verified`：是否已由程序回查通过（chunk 存在 + quote 精确命中 + 偏移一致）。

### 2.3 规则 R3：程序化回查（verify）

校验算法（P1 实现，P0 先用脚本校验内部一致性）：

1. 按 `chunk_id` 从 Qdrant 取回 chunk 原文；
2. 断言 `chunk_text[start_offset:end_offset] == quote`；
3. 断言 `len(quote) == end_offset - start_offset`；
4. 全部通过才写 `verified=true`，并记录 `verified_at` 与 `verifier`。

P0 阶段没有 chunk 语料，因此脚本只能做第 3 步（长度与偏移自洽）——这一步已能拦住"改写后仍沿用旧偏移"的伪造；真正的原文比对留到 P1，并在 `verifier` 字段区分版本（`exact-match-v1`）。

### 2.4 规则 R4：降级策略

| 失败场景 | 检测信号 | 处理动作 | 报告标记 |
| --- | --- | --- | --- |
| LLM 结构化输出失败 | JSON 解析异常 / schema 校验失败 | 重试 ≤2 次（temperature=0、追加 schema 提醒）；仍失败则该 requirement 置 `UNKNOWN` | `LLM_STRUCTURED_OUTPUT_FAILED` |
| 证据引用伪造 | `chunk_id` 在库中不存在 | 丢弃该条 evidence，不重试工具调用 | `EVIDENCE_NOT_FOUND` |
| 证据失真 | quote 与原文不符 / 偏移不匹配 | 丢弃该条 evidence | `OFFSET_MISMATCH` |
| 证据未验证 | `verified=false` | 不得单独支撑 MET；若 MET 仅剩未验证证据 → 降为 `PARTIALLY_MET` | `EVIDENCE_UNVERIFIED` |
| 报告结论失去全部证据 | evidences 变为空 | `MET`/`PARTIALLY_MET` → **降为 `UNKNOWN`** | 对应上面任一项 |
| 上游超时 / 解析不完整 | 超时、字段缺失 | 相关 requirement 置 `UNKNOWN` | `UPSTREAM_TIMEOUT` / `PARSE_PARTIAL` |

关键取舍：**"没有证据"不等于"不满足"**。因此证据丢失时降级为 `UNKNOWN`（待人工核实），绝不降级为 `UNMET`——否则会把模型的失败转嫁成候选人的损失。

### 2.5 规则 R5：禁止行为清单

1. 禁止由模型"生成"证据文本，证据只能来自原文切片；
2. 禁止用摘要、改写句、翻译结果充当 quote；
3. 禁止把两个 chunk 的内容拼成一条 quote；
4. 禁止在证据缺失时用"根据经验推断"补全结论；
5. 禁止在前端隐藏 `degraded` 标记，降级必须对使用者可见。

### 2.6 规则 R6：可审计性

每份报告必须包含：

- `engine`：模型、prompt 版本、embedding 模型与维度、判定规则版本；
- `trace`：`run_id`、耗时、LLM 调用次数、token 用量；
- `evidence_stats`：证据总数、已验证数、未验证数、覆盖率；
- `degraded`：是否降级及原因枚举。

任何一条缺失都无法在事后复现"这个结论当时是怎么来的"。

## 3. 与 Schema / 脚本的对应关系

| 规则 | schema 层 | 脚本层 |
| --- | --- | --- |
| R1 结论需证据 | `$defs.verdict` 的 `if/then` + `minItems` + `contains` | `check_verdicts()` 显式遍历所有 verdict 节点 |
| R2 证据字段 | `required: chunk_id, quote, start_offset, end_offset, verified` | `EvidenceModel` 校验 offset 与 quote 长度 |
| R3 回查 | 只约束 `verified` 为布尔 | P0 校验长度自洽；P1 接入原文比对 |
| R4 降级 | `degraded.reasons` 枚举固定 7 种 | `check_report_consistency()` 校验 `is_degraded` 与 `reasons` 自洽 |
| R6 审计 | `engine` / `trace` / `evidence_stats` 全部 `required` | 校验统计值与明细一致 |

## 4. 验收用例（P0 已覆盖）

`scripts/validate_contracts.py` 至少能在以下情况失败并给出明确报错：

1. 把 `sample_match_report.json` 中 `req-001` 的 `evidences` 改为 `[]` → 报 `判定为 MET 但 evidences 为空`；
2. 把某条 evidence 的 `end_offset` 加 5 → 报 `quote 字符数 与 offset 跨度 不一致`；
3. 把 `chunk_id` 改为 `job-xxx` 但 `source_type` 仍为 `resume` → 报前缀不匹配；
4. 把 `evidence_stats.verified_count` 改错 → 报统计与明细不一致。

## 5. 后果与风险

**收益**：每条结论可点击回原文；模型幻觉在结构层被拦住；降级对用户可见。

**代价**：

- 写入链路变长（生成 → 校验 → 落库），P1 预计单份报告增加 1 次往返；
- 证据上限 5 条，长 requirement 可能截断，需要在 P1 做"证据充分性"评估；
- 严格校验会导致部分报告降级，需要前端明确展示 `UNKNOWN` 并提供人工复核入口。

## 6. 待办（P1）

1. 实现 `verify_evidence()`（chunk 取回 + 精确匹配 + 偏移断言）；
2. 实现 LLM 结构化输出的重试与 schema 修复（`with_structured_output` + 失败兜底）；
3. 给「降级报告」设计前端提示样式与人工复核流程。
