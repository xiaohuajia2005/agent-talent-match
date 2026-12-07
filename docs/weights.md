# 权重与打分口径

> 代码：`app/ingest/jd_parser.py`（权重归一）、`app/report/scoring.py`（`weighted_average_v1`）、`app/agent/prompts.py`（把权重喂给模型）。

## 一、权重从哪来

- 权重**不是**代码里写死的常量，而是 JD 结构化阶段的产物：`requirements[].weight` 由 LLM 在解析 JD 时给出（0~1 的小数），同一岗位内所有要求权重之和约等于 1。
- 服务端会做归一：`app/ingest/jd_parser.py::_normalize_requirements` 把权重截断到 `[0, 1]`，若总和超过 1（含浮点容差 `1e-6`）则整体缩放，保证 `Σweight ≈ 1`。
- 缺省兜底：模型没给权重时按 `weight = 1.0 / len(requirements)` 均分；`jd_parser` 的单条兜底是 `0.2`（示例模板值）。
- 契约约束：`docs/contracts/job.schema.json` 对 `weight` 做类型与范围校验，越界直接 422。

## 二、默认值的实际形态

| 情形 | 权重 |
| --- | --- |
| LLM 输出 5 条要求、权重 0.35 / 0.25 / 0.2 / 0.12 / 0.08 | 直接使用（和≈1） |
| LLM 输出总和 1.4 | 每条除以 1.4 归一 |
| 某条缺 `weight` | 该条取 0.2，再整体归一到 1 |
| 全部缺失 | 均分 |

> 因此"默认权重"取决于 JD 本身，仓库不提供全局权重表——这是设计选择：不同岗位的技能权重不可能一样。

## 三、打分口径 `weighted_average_v1`

```
value: MET = 1.0 | PARTIALLY_MET = 0.5 | UNMET = 0.0 | UNKNOWN = 不进分母（None）
points_i = weight_i × value_i
score = Σ points_i / Σ weight_i(仅分母内)
coverage = Σ weight_i(分母内) / Σ weight_i(全部)
```

规则补充（与 `docs/evidence-rules.md` 一致）：

- `MET/PARTIALLY_MET` 若没有任何 `verified=True` 的证据 → 该要求降级 `UNKNOWN`（`points=0`、不进分母）+ 标记 `EVIDENCE_MISSING:<rid>`。
- 必备项（`MUST_HAVE`）缺失打 `MUST_HAVE_UNKNOWN:<rid>` / `MUST_HAVE_UNMET:<rid>`。
- 报告同时输出 `score_breakdown`（每条要求的 `weight / value / points / verdict`）与 `stats.coverage`，**分数必须配着覆盖率读**：覆盖率 52% 的候选人也能拿到 94 分，这是分母口径导致的，不是 bug。

## 四、怎么改权重

1. **改 JD 文本**：`POST /jobs/parse` 重新结构化 → 看返回的 `job.requirements[].weight`；满意后 `POST /jobs/ingest` 写库。
2. **直接给结构化岗位**：请求体里手写 `requirements[].weight`（服务端仍会归一），适合"必须技能加权"这类运营调参。
3. **不要改代码里的常量**：`scoring.py` 顶部的 `VERDICT_VALUE` 是**判定→分值**映射，不是要求权重；改它等于改口径，需要同步 ADR-0006 与所有回归测试。

## 五、改完怎么验证

```bash
# 1) 口径单测（权重归一 / UNKNOWN 不进分母 / 无证据降级）
python -m pytest tests/test_scoring.py -q

# 2) 报告层单测（report 结构、score_breakdown）
python -m pytest tests/test_agent_report_flow.py tests/test_report_api.py -q

# 3) 端到端复算：拿同一份报告，按 score_breakdown 手工加一遍，与总分之一致
curl http://127.0.0.1:8000/match/reports/<report_id> | python -m json.tool

# 4) 有真实环境时，跑评测看召回与判定是否被权重变更影响
RUN_EVALUATION=1 python scripts/run_evaluation.py --live
python scripts/live_metrics.py --out eval/reports
```

验收标准：`score_breakdown` 里 `Σpoints / Σweight(分母内)` 与 `score` 完全相等（报告层由同一个函数产生，测试 `tests/test_scoring.py` 已覆盖）。若手工算不一致，先查是否把 `UNKNOWN` 误算进了分母。
