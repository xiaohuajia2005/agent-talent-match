# 项目进度（Progress）

> 更新时间：2026-12-05
> 当前阶段：**P0（立项与契约）**
> 状态：**待 owner 验收**（验收通过后进入 P1）

## 阶段看板

| 阶段 | 状态 | 备注 |
| --- | --- | --- |
| P0 立项与契约 | 🟡 待验收 | 全部产物已生成，校验脚本待跑 |
| P1 数据与检索底座 | ⚪ 未开始 | 依赖 P0 验收 |
| P2 匹配与证据链 | ⚪ 未开始 | |
| P3 服务化与 HITL | ⚪ 未开始 | |
| P4 评测与运营 | ⚪ 未开始 | |

## P0 产物清单

| 产物 | 路径 | 状态 |
| --- | --- | --- |
| 忽略规则 | `.gitignore` | ✅ |
| 环境变量模板 | `.env.example` | ✅ |
| 路线图 | `docs/roadmap.md` | ✅ |
| 参考资料 | `docs/references.md` | ✅ |
| 进度看板 | `docs/progress.md` | ✅ |
| 任务池 | `docs/backlog.md` | ✅ |
| 证据契约 | `docs/contracts/evidence.schema.json` | ✅ |
| 候选人契约 | `docs/contracts/candidate.schema.json` | ✅ |
| 岗位契约 | `docs/contracts/job.schema.json` | ✅ |
| 匹配报告契约 | `docs/contracts/match_report.schema.json` | ✅ |
| ADR：多粒度向量 | `docs/adr/0001‑multi‑granularity‑vectors.md` | ✅ |
| ADR：证据链 | `docs/adr/0002‑evidence‑chain.md` | ✅ |
| 候选人样例 | `examples/sample_candidate.json` | ✅ |
| 岗位样例 | `examples/sample_job.json` | ✅ |
| 匹配报告样例 | `examples/sample_match_report.json` | ✅ |
| 契约校验脚本 | `scripts/validate_contracts.py` | ✅ |

## 校验记录

| 日期 | 命令 | 结果 | 备注 |
| --- | --- | --- | --- |
| 2026-12-05 | `python scripts/validate_contracts.py` | ✅ 通过（ERROR 0 / WARN 0） | 4 份 schema + 3 份样例 + 9 项业务语义检查 |

| 2026-12-05 | 反例回归（5 例：空证据 / 偏移失真 / 负年限 / 0 年限判 MET / chunk 前缀不符） | ✅ 全部按预期拒绝（exit=1） | 见 `docs/adr/0002‑evidence‑chain.md` §4 |

## P0 决策摘要

1. **向量**：候选人 5 路、岗位 4 路 named vector，bge-m3 / 1024 维（ADR-0001）。
2. **过滤**：硬性条件一律在 Qdrant Filter 层下推，禁止 Python 后过滤（ADR-0001 §2.5）。
3. **证据**：`MET` / `PARTIALLY_MET` 必须携带至少一条 `verified=true` 的证据，否则只能降级为 `UNKNOWN`（ADR-0002 §2.1、§2.4）。
4. **契约版本**：所有 schema `schema_version=1.0`，破坏性变更需升版本并留迁移说明。

## 已知偏差 / 待确认

| 项 | 说明 | 影响 |
| --- | --- | --- |
| 证据回查未接入原文 | P0 只用「quote 长度 == offset 跨度」做内部一致性校验，真正原文比对待 P1 | 现阶段无法发现"长度对但内容改写"的证据 |
| 样例数据为虚构 | `cand-0001` / `job-0001` 为人工构造，非真实简历 | 不能用作效果评估 |
| 链接有效性 | `docs/references.md` 中的官方文档链接需在 P1 前复核 | 低 |

## 下一步（P1 启动前）

1. owner 验收 P0 五条 DoD；
2. 确认 `docs/backlog.md` 中 P1 条目的优先级；
3. 提供真实 JD / 简历样本与向量库环境信息。
