# 任务池（Backlog）

> 优先级：P0 = 阻塞当前阶段；P1 = 下阶段必做；P2 = 有价值可延后。
> 编号规则：`<阶段>-<序号>`，完成后在 `progress.md` 记录，不删除条目。

## P0 遗留（验收前处理）

| 编号 | 事项 | 优先级 | 状态 | 备注 |
| --- | --- | --- | --- | --- |
| P0-01 | 运行 `scripts/validate_contracts.py` 至 0 ERROR | P0 | 待办 | 校验记录回填 `progress.md` |
| P0-02 | `git init` 并完成首次提交 | P0 | 待办 | 提交前确认 `.env` 未被跟踪 |
| P0-03 | 确认 `.env.example` 字段与 P1 实际所需一致 | P1 | 待办 | 多退少补，勿提前加无关变量 |
| P0-04 | 复核 `docs/references.md` 链接有效性 | P2 | 待办 | 官方站结构可能变动 |

## P1：数据与检索底座

| 编号 | 事项 | 优先级 | 依赖 |
| --- | --- | --- | --- |
| P1-01 | PDF 文本层解析（不支持扫描件），输出 `candidate` JSON | P1 | 无 |
| P1-02 | JD 解析，输出 `job` JSON，`hard_filters` 自动推导 | P1 | 无 |
| P1-03 | chunk 切分器（段落优先 + 512 token + 10% 重叠），版本号入 payload | P1 | P1-01/02 |
| P1-04 | bge-m3 五路/四路 embedding 生成与批量写入 Qdrant | P1 | P1-03 |
| P1-05 | payload 索引：`basic.city` / `basic.years_experience` / `education_degrees` / `skill_names` | P1 | P1-04 |
| P1-06 | `build_filter(job)`：硬过滤 100% 下推，写单测断言"召回层无 Python 过滤" | P1 | P1-05 |
| P1-07 | 多路召回 + RRF 融合，每路 top_k=50 | P1 | P1-06 |
| P1-08 | 召回评测集（≥100 条 query）与 recall@10 / recall@50 基线 | P1 | P1-07 |
| P1-09 | `verify_evidence()`：chunk 原文取回 + 精确匹配 + 偏移断言 | P1 | P1-04 |
| P1-10 | "后过滤 vs 下推过滤"召回率对比实验，结论回写 ADR-0001 | P2 | P1-06 |

## P2：匹配与证据链

| 编号 | 事项 | 优先级 | 依赖 |
| --- | --- | --- | --- |
| P2-01 | LangGraph 匹配图：load → retrieve → judge → verify → degrade → report | P1 | P1-07 |
| P2-02 | LLM 结构化输出（`with_structured_output` + schema 约束） | P1 | P2-01 |
| P2-03 | 输出失败重试与修复（≤2 次），失败降级 `LLM_STRUCTURED_OUTPUT_FAILED` | P1 | P2-02 |
| P2-04 | 证据校验节点：伪造 / 失真 / 未验证三类处理，按 ADR-0002 §2.4 降级 | P1 | P1-09、P2-02 |
| P2-05 | 报告写入前 schema 自校验（复用 `validate_contracts.py` 的 schema 部分） | P1 | P2-04 |
| P2-06 | 抽样 50 份报告人工核对幻觉率 | P1 | P2-05 |
| P2-07 | `UNKNOWN` 结论的人工复核入口设计 | P2 | P2-04 |

## P3：服务化与 HITL

| 编号 | 事项 | 优先级 | 依赖 |
| --- | --- | --- | --- |
| P3-01 | FastAPI：简历上传 / 发起匹配 / 查询报告 | P1 | P2-05 |
| P3-02 | LangGraph `interrupt_before` 审批高风险结论 | P1 | P2-01 |
| P3-03 | SQLite 持久化任务、报告与审批状态，`thread_id` 隔离 | P1 | P3-02 |
| P3-04 | 上传文件类型与大小校验（`MAX_UPLOAD_MB`），`uploads/` 清理策略 | P1 | P3-01 |
| P3-05 | 基础鉴权与限流 | P2 | P3-01 |

## P4：评测与运营

| 编号 | 事项 | 优先级 | 依赖 |
| --- | --- | --- | --- |
| P4-01 | 指标看板：召回率 / 证据覆盖率 / 降级率 / 人工推翻率 | P2 | P3-01 |
| P4-02 | badcase 回流与回归集扩充 | P2 | P4-01 |
| P4-03 | embedding 缓存与批量写入优化 | P2 | P1-04 |
| P4-04 | 契约版本迁移方案（`*_v1` → `*_v2` 双写） | P2 | P1-04 |

## 明确不做（Out of Scope）

- 扫描件 OCR（P0-P2 不支持，避免过早引入视觉模型）；
- 候选人自动排序后的"一键拒信"，需人工确认；
- 任何形式的年龄、性别、婚育、籍贯等敏感属性推断与打分。
