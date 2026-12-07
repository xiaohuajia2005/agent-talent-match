# 证据规则（evidence rules）

> 代码：`app/ingest/evidence.py`（回查）、`app/report/scoring.py`（降级与打标）、`docs/contracts/evidence.schema.json`（契约）。
> 设计依据：ADR-0002 证据链。

## 一、判定与证据的强绑定

`verdict` 取值 `MET / PARTIALLY_MET / UNMET / UNKNOWN`，其中 **`EVIDENCE_REQUIRED_VERDICTS = ("MET", "PARTIALLY_MET")`**：

- `MET`、`PARTIALLY_MET` **必须**至少带一条证据，字段齐全：`chunk_id + quote + start_offset + end_offset`。
- `UNKNOWN` 表示"没找到可引用的原文"，**按规则不带证据**，属于合法输出，不是漏填。
- `UNMET` / `NOT_MET` 类结论不参与打分（0 分），也不需要证据，但必须给 `reason` 说明。

## 二、契约层拦截（schema 先挡一遍）

`docs/contracts/evidence.schema.json` 把最容易出错的字段卡死在边界上：

| 字段 | 约束 | 拦截的问题 |
| --- | --- | --- |
| `quote` | `minLength: 1` | 空引用直接 422 `CONTRACT_VALIDATION_FAILED` |
| `start_offset` / `end_offset` | 整数、非负 | 负偏移、字符串偏移 |
| `chunk_id` | 必填 | 只给引文、不给出处的"裸结论" |
| `verified` | 布尔或缺失 | 允许落库前未回查，但下游必须补 |

契约层只保证"结构合法"，不保证"引文真的存在"——后者由回查负责。两者不能互相替代（见 README「评测指标定义」）。

## 三、三重复核（`exact-match-v1`）

`verify_evidence(chunk_text, evidence)` 按顺序执行，任一不过即 `verified=False`，并给出 `reason`：

| 顺序 | 检查 | `reason` |
| --- | --- | --- |
| 1 | `quote` 非空 | `EMPTY_QUOTE` |
| 2 | `offset` 在 `chunk_text` 范围内 | `OFFSET_OUT_OF_RANGE` |
| 3 | `end - start` 与 `len(quote)` 一致 | `QUOTE_LENGTH_MISMATCH` |
| 4 | `chunk_text[start:end] == quote` 逐字相等 | `QUOTE_NOT_MATCHED` |
| — | 全部通过 | `OK`（`verified=true`，写 `verified_at`） |

注意是**逐字**相等：改一个字、少一个空格、全角半角混用都会 `QUOTE_NOT_MATCHED`。这是刻意的——宁可判"没验过"，也不放过"看起来像"。

`POST /evidence/verify` 就是这套逻辑的对外入口，可单独拿来复验任何一条证据。

## 四、verified 与打分的关系

`weighted_average_v1`（`app/report/scoring.py`）：

```
MET = 1.0   PARTIALLY_MET = 0.5   UNMET = 0.0   UNKNOWN 不进分母
score = Σ(weight_i × value_i) / Σ(weight_i) ，只统计进入分母的要求
```

- 一条 `MET/PARTIALLY_MET` 若**没有任何 `verified=True` 的证据**：该要求被**降级为 `UNKNOWN`**（`value=None`，`points=0`，不进分母），并打风险标记 `EVIDENCE_MISSING:<req_id>`。
- 其余必备项缺失打 `MUST_HAVE_UNKNOWN:<req_id>` / `MUST_HAVE_UNMET:<req_id>`。
- 报告的 `stats` 里同时给出 `evidence` 总数与 `verified_evidences`，`verified` 分布就是从这两个数来的（当前快照：13 / 13，缺失 0）。
- **没有"85% 阈值"这种东西**：`verified` 是二值，不是比例门槛。仓库里的 `85` 是报告分数的分档线（`score >= 85` → 推荐档 `MATCH`），不要和核验混为一谈。如果产品上需要"核验通过率 ≥85% 才算达标"的门槛，那是新增规则（需改契约与打分口径），当前未实现。

## 五、重试、降级与人工复核

| 场景 | 行为 |
| --- | --- |
| LLM 输出结构不合法 | 节点内重试（`MATCH_EVAL_MAX_ATTEMPTS`，默认 2）；耗尽 → 该候选人整份降级 `UNKNOWN` + `needs_manual_check=true`，**不伪造证据** |
| LLM 给的证据回查失败 | 丢掉该证据；若因此导致该要求无有效证据 → 按第四节降级并打 `EVIDENCE_MISSING` |
| 判定漏判比例过高（`UNKNOWN` 占比 > `MATCH_EVAL_UNKNOWN_RATIO_THRESHOLD`，默认 0.5） | 保留判定，同时 `needs_manual_check=true` 并在 `degraded_reason` 说明 |
| 重评（`re_evaluate`）达到 `MATCH_MAX_RETRIES`（默认 2） | 终止循环，`retry_exhausted=true`，转人工 |

## 六、相关测试

- `tests/test_evidence_verify.py`：7 个用例，其中 4 个负例（篡改引文 / 长度不一致 / 越界 / 空引用）应 100% 检出，1 个逐字命中正例通过。
- `tests/test_scoring.py`：权重归一、UNKNOWN 不进分母、无 verified 证据降级与标记。
- `scripts/validate_contracts.py`：契约样例校验（0 ERROR / 0 WARN）。
