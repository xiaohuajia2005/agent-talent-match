# 架构说明（分层 · 数据流 · 中断与恢复）

> 对应代码：`app/api`、`app/ingest`、`app/match`、`app/agent`、`app/report`、`app/web`。
> 契约以 `docs/contracts/*.schema.json` 为准，设计取舍见 `docs/adr/`。

## 一、分层

```mermaid
flowchart TB
  subgraph L1[前端 / 调用方]
    W[Streamlit 六页演示]
    C[Curl / 集成方]
  end

  subgraph L2[API 层 · FastAPI]
    R[routes.py<br/>healthz · resumes · jobs · match · evidence · reports]
    CT[contracts.py<br/>JSON Schema 校验]
    ER[errors.py<br/>统一错误体]
  end

  subgraph L3[业务编排 · LangGraph]
    G1[recall 节点]
    G2[evaluate 节点<br/>逐条 verdict + 证据]
    G3[aggregate_draft]
    G4{{human_review<br/>interrupt_before}}
    G5[finalize]
  end

  subgraph L4[检索 / 模型]
    EMB[Ollama bge-m3<br/>1024 维]
    LLM[DeepSeek Flash<br/>降级链 qwen3 → seed → deepseek]
    VEC[5 路候选人 / 4 路岗位向量]
    RRF[RRF 融合]
  end

  subgraph L5[存储]
    Q[(Qdrant 6333<br/>candidates_v1 · jobs_v1 · chunks_v1)]
    S[(SQLite<br/>checkpoint + match_reports)]
  end

  W --> R
  C --> R
  R --> CT --> ER
  R --> G1
  G1 --> EMB --> VEC --> Q
  G1 --> RRF
  G2 --> LLM
  G3 --> G4 --> G5
  G4 -.thread_id 恢复.-> S
  G5 --> S
```

### 各层职责

| 层 | 做什么 | 不做什么 |
| --- | --- | --- |
| 前端（`app/web`） | 只调 HTTP；展示结论、证据、指标 | 不直连 Qdrant/SQLite，不自己算分 |
| API（`app/api`） | 参数校验、契约校验、错误统一、路由 | 不写业务判断、不拼 prompt |
| 编排（`app/agent`） | 状态机、重试、人工中断、降级 | 不做向量检索细节 |
| 检索/模型（`app/match`、`app/ingest`、`app/clients`） | 多路检索、RRF、解析、嵌入、LLM 调用 | 不决定最终分数口径 |
| 存储 | Qdrant 存向量与原文 chunk；SQLite 存 checkpoint 与报告 | 不做业务校验 |

## 二、数据流（一次完整匹配）

1. **摄取**：`POST /resumes/ingest` → PDF 抽文本（`pypdf`，字符数低于阈值直接 422 `PDF_SCANNED`）→ 结构化成 candidate → 按语义+长度切 chunk（保留 `start_offset/end_offset`）→ 5 路向量 + chunk 向量写入 `candidates_v1` / `chunks_v1`。岗位同理，4 路向量进 `jobs_v1`。
2. **召回**：`POST /match/recall` → 岗位 4 路向量各自检索候选人 5 路（多对多），保留每路原始相似度与通道内排名 → **RRF** 融合 → 返回 `candidates[]` + 附带 chunk 命中。
3. **精判**：`POST /match/analyze/{job_id}` → 起 LangGraph，逐候选人、逐 requirement 判定，要求 `verdict ∈ {MET, PARTIALLY_MET, UNMET, UNKNOWN}` 且 MET/PARTIALLY 必须给 `chunk_id + quote + offset`；节点内对每条证据调用 `evidence_verifier` 做 range→length→exact-match 三重复核，`verified=false` 的证据不进分。
4. **中断**：`aggregate_draft` 之后到达 `human_review`，图在 `interrupt_before` 处挂起，HTTP 返回 `thread_id` + 会话快照。
5. **审批**：`POST /match/review/{thread_id}`，`decision=approve` 或 `re_evaluate`（后者必须带非空 `feedback`，重评次数上限 `MATCH_MAX_RETRIES`，默认 2）。`approve` 触发 `finalize`，按 `weighted_average_v1` 算分并写入 `match_reports`。
6. **取报告**：`GET /match/reports/{report_id}`，返回 `candidates[].requirement_scores[].evidences[]`、`score_breakdown`、风险标记。

## 三、human_review 中断与 thread_id 恢复

- **为什么用中断而不是"前端弹窗"**：审批是图里的一个节点状态，不是一个 UI 事件。进程重启、请求重发都不会让"待审批"这件事丢失。
- **状态落在哪**：`SqliteSaver`，默认 `data/checkpoints.sqlite`（`MATCH_CHECKPOINT_PATH` 可改）。`thread_id` 是主键，`GET /match/sessions/{thread_id}` 可随时取回。
- **怎么恢复**：`POST /match/review/{thread_id}` 带同一个 `thread_id` 进图，LangGraph 从 checkpoint 续跑，不需要重跑召回与精判。
- **死循环防护**：`re_evaluate` 的 `retry_count` 与 `max_retries` 落在 state 里；达到上限时节点不再回到 `evaluate`，直接置 `retry_exhausted=true` 并 `needs_manual_check=true`，`notes` 写明"重评次数已达上限"。
- **跨进程前提**：checkpoint 文件必须可写且被同一进程组共享；把 API 换成多副本部署时，需要把 checkpointer 换成共享存储（当前实现是单机 SQLite）。

## 四、本地启动（Windows 等价方式）

```powershell
# 1) Qdrant（有 docker 用 compose；没有则让 Qdrant 监听 6333）
docker compose up -d

# 2) API
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3) 前端（可选）
powershell -ExecutionPolicy Bypass -File .\run_web.ps1 -NoBrowser
```

端口约定：Qdrant `6333/6334`、API `8000`、Streamlit `8502`（`run_web.ps1` 内固定，避免与 API 冲突）。

## 五、降级矩阵

| 依赖 | 不可用时 | 行为 |
| --- | --- | --- |
| LLM | 超时 / 输出不合法 | 换降级链模型；仍失败则该候选人降级为 `UNKNOWN` + `needs_manual_check=true`，不伪造证据 |
| Qdrant | 连接失败 | `/match/recall` 返回 503 `QDRANT_UNAVAILABLE`；前端人才库面板显示提示，不挡主链路 |
| Embedding | Ollama 不可用 | 摄取失败（返回明确错误）；可用 `MOCK_EMBEDDING=1` 跑测试链路 |
| 黄金集 | 未产出 | 评测面板显示"数据未接入"，不估算数字 |
