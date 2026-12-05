# 路线图（Roadmap）

> 目标：把「简历 × JD 匹配」做成**每条结论都能回到原文**的可审计系统。
> 约束：宁可降级为「未知」，也不输出没有证据的结论。

## 阶段总览

| 阶段 | 主题 | 交付物 | 出口标准（DoD） |
| --- | --- | --- | --- |
| **P0** | 立项与契约 | 目录骨架、4 份 JSON Schema、3 份样例、2 份 ADR、校验脚本 | `validate_contracts.py` 全绿；无任何业务代码 |
| **P1** | 数据与检索底座 | 解析、切分、embedding、Qdrant 写入、硬过滤下推、召回评测 | 召回率基线达标；硬过滤 100% 下推；证据回查可跑通 |
| **P2** | 匹配与证据链 | LangGraph 匹配流程、结构化输出、证据校验、降级链路 | 报告 100% 带证据；降级可观测；幻觉抽样为 0 |
| **P3** | 服务化与 HITL | FastAPI 接口、人工审批、报告持久化 | 端到端可用；审批可中断可恢复 |
| **P4** | 评测与运营 | 离线评测集、看板、badcase 回流 | 指标可追踪；每版可回归 |

---

## P0：立项与契约（当前阶段）

**范围**

- 目录骨架、`.gitignore`、`.env.example`
- `docs/contracts/` 四份 JSON Schema：`evidence` / `candidate` / `job` / `match_report`
- `docs/adr/` 两份 ADR：多粒度命名向量、证据链与降级
- `examples/` 三份合法样例
- `scripts/validate_contracts.py`：schema 校验 + 业务语义校验

**明确不做**

- 不写 FastAPI 路由、不接 Qdrant、不引入 LangGraph 业务图；
- 不安装业务依赖，只装 `jsonschema` / `pydantic` / `python-dotenv`。

**出口标准**

1. 目录与文件齐全；
2. 校验脚本 0 ERROR；
3. 契约覆盖：五路/四路向量、证据四要素（`chunk_id` / `quote` / `start_offset` / `end_offset` / `verified`）、硬过滤下推约束；
4. 仓库中不存在业务实现代码。

---

## P1：数据与检索底座

1. **解析**：PDF/DOCX → 结构化 `candidate` / `job` JSON，字段级证据；
2. **切分**：段落优先 + 512 token 上限 + 10% 重叠，`chunk_id` 规则固定；
3. **embedding**：bge-m3 1024 维，五路/四路分别生成；
4. **写入 Qdrant**：`candidates_v1` / `jobs_v1`，payload 索引（city / years / degrees / skill_names）；
5. **检索**：`build_filter()` 下推硬过滤 + 多路召回 + RRF 融合；
6. **评测**：≥100 条人工标注 query，产出 recall@10 / recall@50 基线。

**风险**：切分策略一变，历史向量全废 → 切分版本号写入 payload。

---

## P2：匹配与证据链

1. LangGraph 图：`load → retrieve → judge → verify_evidence → degrade → report`；
2. LLM 结构化输出（JSON Schema 约束）+ 失败重试 + 降级；
3. 证据回查：`chunk_text[start:end] == quote`；
4. `degraded` 全链路透传，报告不可静默降级；
5. 抽样 50 份报告人工核对，幻觉率目标 0。

**风险**：严格校验导致大量 `UNKNOWN` → 需要人工复核入口，不能直接当"不匹配"。

---

## P3：服务化与 HITL

1. FastAPI：上传简历、发起匹配、查询报告；
2. LangGraph `interrupt_before` 人工审批高风险结论；
3. SQLite 持久化任务与报告，`thread_id` 维度隔离；
4. 基础鉴权与限流（内部试用）。

---

## P4：报告与评测

> 实际落地范围（2026-12-05）：把 P3 草稿转成可复算的正式 MatchReport 并落库（ADR-0006），
> 同时给召回/精判一条离线可跑的评测基线。看板、badcase 回流、成本优化顺延 P5。

1. 可解释加权打分 + MatchReport 独立 sqlite 存储 + 两个只读查询接口；
2. 召回-精判评测基线：Recall@k / Precision@k / F1（macro + micro）、样例黄金集、JSON 报告；
3. ~~指标看板~~ / ~~badcase 回流机制~~ / ~~成本与延迟优化~~ → 顺延 P5（需要前端与真实数据）。

---

## 里程碑节奏（相对时间，不承诺日期）

| 里程碑 | 内容 | 依赖 |
| --- | --- | --- |
| M0 | P0 验收通过 | 本文档 + 契约全绿 |
| M1 | 单份简历可入库并召回到自己 | P1 解析 + 写入 |
| M2 | 生成第一份带完整证据的报告 | P1 检索 + P2 判定 |
| M3 | 端到端试用（上传 → 报告） | P3 |
| M4 | 指标可回归 | P4 |

## 全局风险登记

| 风险 | 等级 | 应对 |
| --- | --- | --- |
| 简历格式杂乱导致解析质量差 | 高 | 先支持 PDF 文本层，扫描件明确不支持 |
| bge-m3 本地推理资源不足 | 中 | 支持远端 embedding 服务，接口抽象 |
| LLM 输出不稳定 | 高 | schema 约束 + 重试 + 降级 + 人工复核 |
| 硬过滤被写成后过滤 | 中 | ADR 强制 + code review checklist |
| 指标好看但证据不实 | 高 | 证据回查纳入 DoD，不看"看起来对" |
