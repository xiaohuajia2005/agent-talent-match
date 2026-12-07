# 架构决策记录（ADR）索引

设计取舍按编号排列，一条一个决定，不合并、不复用编号。

| 编号 | 主题 | 一句话结论 |
| --- | --- | --- |
| [0001](0001‑multi‑granularity‑vectors.md) | 多粒度命名向量 | 一份简历拆 5 路、一份岗位拆 4 路向量，避免长文本把技能稀释 |
| [0002](0002‑evidence‑chain.md) | 证据链 | 结论必须带 `chunk_id + quote + offset`，按逐字相等回查，`verified=False` 不进分 |
| [0003](0003‑ingest‑pipeline.md) | 摄取流水线 | PDF → 文本 → 结构化 → 切分 → 向量写入的顺序与失败边界 |
| [0004](0004‑recall‑rrf.md) | 召回与 RRF | 多路独立检索后 RRF 融合；硬过滤 100% 下推 Qdrant Filter 层 |
| [0005](0005-langgraph-hitl.md) | 有状态精判与人工门控 | 审批是图里的节点（`interrupt_before(human_review)`），不是前端弹窗 |
| [0006](0006-report-scoring.md) | 报告与打分口径 | `weighted_average_v1`；UNKNOWN 不进分母；证据缺失降级 |
| [0007](0007-live-validation.md) | 真实链路验证 | Qdrant 独立进程 + 统一 `LLM_*` 变量 + 报告指标口径 |
| [0008](0008-step-icons-svg.md) | 步骤图标用 SVG | 20px 图标要透明底与统一 2px 描边，模型填充插画不满足 |
| [0009](0009-report-single-file.md) | 演示报告单文件 | 截图 base64 内嵌，换来"双击即看"，代价是 1.55MB diff |
| [0010](0010-evaluation-tool-contract.md) | 评测工具契约 | `--live` 前置检查失败 exit 2 且不写产物，指标全零 exit 3；报告带 provenance |

## 约定

- 编号不复用：新增决策顺延到 0010 起，即使提出的主题编号更小也不插队。
- 每条 ADR 固定四段：背景 / 决策 / 后果（正面与代价）/ 备选方案。
- 与代码冲突时以代码为准，并回头修订 ADR（在文末注明修订日期）。
