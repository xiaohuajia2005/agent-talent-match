# ADR-0010：评测工具契约（live 前置检查、退出码、运行溯源）

- 状态：已采纳（P7 缺陷修复）
- 日期：2026-12-07
- 相关：`scripts/run_evaluation.py`、`scripts/live_metrics.py`、`docs/release-checklist.md`

## 背景

`run_evaluation.py --live` 是**测量工具**，不是演示脚本。修复前的行为是：Qdrant 不可达时不报错、exit 0，写出一份 `R=P=F1=0` 且 `predicted_top_k` 全空的报告。外部拿到这份 JSON，无法区分两种情况：

1. 召回真的一个都没命中（模型/数据问题）；
2. 环境根本没起来（工具问题）。

两者处置方式相反：前者要调检索，后者要起服务。混在一起的代价是——有人会拿"全 0"当成实验结论。

## 决策

### 1. 前置检查失败即硬退出（不写产物）

进入评测循环前探测两个依赖：

| 依赖 | 探测方式 | 不支持时 |
| --- | --- | --- |
| Qdrant | `GET {QDRANT_URL}/collections` | exit 2，诊断里给 `docker compose up -d` / `init_qdrant.py` |
| Embedding | `POST {EMBEDDING_BASE_URL}/embeddings`（`input="preflight"`） | exit 2，诊断里给 `ollama serve` / `ollama pull bge-m3` |

任一不通：stderr 打印"缺什么、怎么起"，**不创建输出目录、不写任何 `eval/reports` 产物**。

### 2. 退出码即语义

| 码 | 含义 | 有无产物 |
| --- | --- | --- |
| 0 | 正常完成（含 offline） | 有 |
| 2 | live 前置检查失败（环境不可用） | **无** |
| 3 | live 指标全零（`macro recall=precision=f1=0`），疑似环境假绿 | 有，且 `provenance.zero_guard=true` |

全零守卫只看指标本身，不看召回是否返回了零散候选——"全零"就是异常信号，允许误报，不允许漏报。

### 3. 运行溯源字段（`provenance`）

每份评测报告都带：

```json
"provenance": {
  "run_id": "20261207T050536Z",
  "backend": "live",
  "script": "scripts/run_evaluation.py",
  "qdrant_endpoint": "http://127.0.0.1:6333",
  "embedding_endpoint": "http://127.0.0.1:11434/v1",
  "golden_set": {"path": ".../golden_set.sample.json", "records": 4, "queries": 4},
  "golden_set_path": ".../golden_set.sample.json",
  "golden_count": 4,
  "zero_guard": false,
  "zero_guard_rule": "live 模式下 macro recall=precision=f1 全为 0"
}
```

`live_metrics.py` 汇总前会读最新一份 eval 报告的 provenance：缺块/缺字段、`backend != live`、`zero_guard=true` 时**打印 `[WARN]` 并把告警写进产物**（`provenance_warnings`），不静默汇总、也不阻断（业务指标本身仍可用，但引用者必须看见"这份数字没被核对过"）。

## 后果

**正面**：环境故障与效果为零彻底分开；CI/发布脚本可以直接用退出码判定；每份报告自带"在哪台环境、用什么黄金集、有没有触发守卫"。

**代价**：live 模式多两次网络往返（约几十毫秒～数秒，embedding 首次加载可能较慢，可用 `EVAL_PREFLIGHT_TIMEOUT` 调）；全零守卫会产生"已知为真但被标记"的误报，需要人工看一眼。

## 备选方案（未采纳）

1. **保持 exit 0，在报告里加 `mode` / `degraded` 标记**：外部仍要靠人读 JSON 才能发现异常，CI 与脚本无法判定，等于把判定成本转嫁给读者。
2. **前置检查失败时写一份"空报告 + 错误字段"**：会污染 `eval/reports` 目录，后续 `live_metrics.py` 取"最新报告"时可能挑到这份假数据；不如一个产物都不留。
3. **全零时只告警不退出**：与"测量工具不许假绿"的原则冲突；取证需求用 `zero_guard=true` 的产物满足，退出码仍保持非 0。

## 边界

本 ADR **只约束评测工具**：不改召回、精判、打分、状态机、契约，也不动 offline 模式的指标口径。offline 指标在改动前后必须逐位一致（`R=0.6250 / P=0.3542 / F1=0.4250`），由 `tests/test_run_evaluation_guard.py` 断言兜住。
