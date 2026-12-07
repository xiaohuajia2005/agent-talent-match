# 可观测性（tracing · 日志 · 降级）

> 代码：`app/config.py`（开关）、`app/main.py`（日志初始化与异常日志）、`app/agent/*`（节点日志）。
> 原则：**默认关闭追踪、默认不产生外部依赖**，本地开发不需要任何 key 也能跑。

## 一、LangSmith 追踪（可选）

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `LANGSMITH_TRACING` | `false` | 置 `true` 才上报；对应 `settings.langsmith_tracing` |
| `LANGSMITH_PROJECT` | `agent-talent-match` | 项目名，对应 `settings.langsmith_project` |
| `LANGSMITH_API_KEY` | 空 | 没有 key 时不会上报，也不会阻塞请求 |

```powershell
$env:LANGSMITH_TRACING="true"
$env:LANGSMITH_PROJECT="atm-local"
$env:LANGSMITH_API_KEY="lsv2_..."
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

开关打开后，LangGraph 的每个节点（`recall → evaluate → aggregate_draft → human_review → finalize`）都会在 LangSmith 里成一条 trace，中断与恢复是同一 trace 下的两次 run，便于看"审批前后到底跑了什么"。

## 二、日志字段

日志是标准 `logging`，初始化在 `app/main.py::_configure_logging`，级别由 `LOG_LEVEL`（默认 `INFO`）控制。当前**输出为文本行**，字段用 `key=value` / `%s` 占位，形如：

```
app.agent.checkpointer  INFO   LangGraph checkpoint 落盘：data/checkpoints.sqlite
app.agent.graph         INFO   匹配精判图已编译：interrupt_before=['human_review']
app.agent.nodes         INFO   recall：thread=thread-xxxx job=job-xxxx candidates=2 chunks=5
app.agent.evaluate      WARNING 精判输出不合法（C-0456/1）：expect 5 verdicts, got 4
app.agent.evaluate      WARNING 精判证据不可信（C-4F93/1）：quote not matched
app.agent.evaluate      WARNING 精判漏判比例过高（C-0456）：unknown_ratio=0.6
app.error               WARNING 请求失败：POST /match/recall code=QDRANT_UNAVAILABLE status=503
```

关注这四类字段（排障时的第一现场）：

| 字段 | 出现在 | 用途 |
| --- | --- | --- |
| `thread` / `job` / `candidate` | nodes / evaluate / finalize | 把一次失败定位到具体会话与候选人 |
| `candidates` / `chunks` | recall 节点 | 召回是否异常为空（0 候选 0 片段） |
| `attempts` + 错误信息 | evaluate 节点 | 区分"模型输出不合法"与"证据不可信" |
| `code` + `status` | `app.error` | 与 `docs/api.md` 错误码一一对应 |

**尚未接入（写在 backlog，不装作有）**：

- **节点耗时**（每个节点的 duration_ms）与**token 计数**：当前没有埋点，所以报告里"端到端平均时延"显示"数据未接入"（P5-10）。
- **证据核验通过率的实时日志**：核验结果落在报告与 `live_metrics_*.json` 里，日志层面不重复打印比例。
- **JSON 结构化 formatter**：目前是文本行，采集到 ELK/Loki 需要额外配正则；要改成 JSON 输出属于新增能力，未在本轮做。

**历史评测报告与溯源校验（预期告警，不是故障）**：

- P5 及更早的评测报告（`eval/reports/eval_*.json`）没有 `provenance` 溯源块，被 `live_metrics.py` 读取时会触发 `[WARN] 缺少 provenance 字段` 的溯源校验警告——**属预期行为，不代表故障**，这些报告的数字本身仍然有效，只是无法证明"当时是在哪台环境、用哪份黄金集跑出来的"。
- 批量汇总时建议把新版 live 报告单独放一个目录（`live_metrics.py --eval-dir <目录>` 或 `--eval-report <文件>` 显式指定），避免"最新报告"取到旧文件而一直告警。不回填历史报告：伪造的 `run_id` 比一条诚实的告警更糟。

## 三、本地降级（没有外部依赖也能跑）

| 想要 | 做法 | 结果 |
| --- | --- | --- |
| 完全离线跑测试 | `MOCK_LLM=1` `MOCK_EMBEDDING=1`（或直接用 `pytest`，夹具已默认 mock） | 275 passed / 4 skipped |
| 关掉追踪 | 不设 `LANGSMITH_TRACING`（默认 false） | 无网络上报 |
| 只想看更多细节 | `LOG_LEVEL=DEBUG` | 打印节点入参摘要与重试细节 |
| Qdrant 不在 | 不影响 `/healthz` 与单测；`/match/recall` 会明确返回 503 `QDRANT_UNAVAILABLE` | 前端显示"向量库不可用"提示，不白屏 |
| 想核对某条证据 | `POST /evidence/verify`，传 `chunk_text` + `evidence` | 返回 `verified` 与 `reason` |

## 四、排障顺序（照着走）

1. `GET /healthz`：确认 `mock_llm` / `mock_embedding` / 三个 collection 名是否符合预期。
2. 搜日志里最近的 `app.error`：拿 `code` 去 `docs/api.md` 的错误码表对照。
3. 若是精判结果不对劲：先看 `app.agent.evaluate` 的 `attempts` 与 `quote not matched`，再直接 `POST /evidence/verify` 复验那条证据。
4. 若是召回为空：看 recall 节点的 `candidates` / `chunks`；为 0 时先确认硬过滤是否把候选全过滤掉了（城市/年限/学历/必备技能）。
5. 需要看全链路时再开 `LANGSMITH_TRACING=true`，按 `thread_id` 搜 trace。
