# 接口文档（HTTP API）

> 版本：`0.1.0`（P3）
> 在线文档：启动服务后访问 `http://127.0.0.1:8000/docs`（Swagger UI）或 `/redoc`
> OpenAPI 描述由 FastAPI 的 `app/main.py` 自动生成，本文件是**人读版**，两者字段一致；契约口径以 `docs/contracts/*.schema.json` 为准。

启动：

```cmd
cd /d "<项目根>"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

统一错误体（所有 4xx/5xx）：

```json
{"error": {"code": "PDF_SCANNED", "message": "…", "details": {"extracted_chars": 2}}}
```

---

## 1. 运维

### GET /healthz

```json
{"status": "ok", "app": "agent-talent-match", "version": "0.1.0",
 "mock_llm": true, "mock_embedding": true,
 "collection_candidates": "candidates_v1", "collection_jobs": "jobs_v1", "collection_chunks": "chunks_v1"}
```

---

## 2. 摄取

### POST /resumes/parse

`multipart/form-data`，字段 `file`（仅 `.pdf`，上限 `MAX_UPLOAD_MB`）。**不写库**。

| 状态 | 含义 |
|---|---|
| 200 | 返回 `candidate_id` / `text_chars` / `chunks[]` / `candidate` |
| 422 `PDF_EMPTY` | 提取到 0 字符（空文件 / 纯图） |
| 422 `PDF_SCANNED` | 可提取字符 < `MIN_EXTRACTED_CHARS`（默认 50） |
| 415 `UNSUPPORTED_FILE_TYPE` | 非 `.pdf` |
| 413 `FILE_TOO_LARGE` | 超上限 |

```cmd
curl -X POST http://127.0.0.1:8000/resumes/parse -F "file=@resume.pdf"
```

### POST /resumes/ingest

同上入参；解析 + 4 路 profile 向量 + 每项目 `project_vec` + 原文分块，写入 `candidates_v1` 与 `chunks_v1`。

```json
{"candidate_id": "cand-305f1c4b36", "collection": "candidates_v1", "chunk_collection": "chunks_v1",
 "points_indexed": 2, "chunks_indexed": 2, "named_vectors": ["skill_vec","capability_vec","project_vec","experience_vec","summary_vec"],
 "chunks": 2, "text_chars": 651}
```

### POST /jobs/parse

自由文本 JD → 结构化 job（**不写库**，用于先看解析质量）。

```json
{"job_text": "杭州某公司招聘后端工程师，要求 3 年以上 Python 经验，熟悉 Qdrant。", "job_id": "job-0002"}
```

返回 `{"job_id": "...", "parsed_from_text": true, "job": {...job.schema.json...}}`。
`job_id` 省略时按 `sha256(job_text)[:10]` 生成，同一段 JD 幂等。

### POST /jobs/ingest

两种请求体，按内容自动分流：

| 形态 | 示例 | 行为 |
|---|---|---|
| 完整结构化 job | `{"job_id": "...", "basic": {...}, "requirements": [...]}` | schema 校验后写入 |
| 自由文本 JD | `{"job_text": "...", "job_id": "job-0002"?}` | LLM 结构化 → 校验 → 写入 |

```json
{"job_id": "job-0002", "collection": "jobs_v1", "chunk_collection": "chunks_v1",
 "points_indexed": 1, "chunks_indexed": 1, "named_vectors": ["skill_vec","capability_vec","responsibility_vec","summary_vec"],
 "title": "后端工程师", "hard_filters": {"cities": ["杭州"], "min_years": 3.0, "degrees": ["BACHELOR"], "must_have_skills": ["Python"], "pushdown_targets": {...}},
 "parsed_from_text": true}
```

错误：既不是完整 job 也没有 `job_text` → 422 `BAD_REQUEST`；形似 job 但不符合契约 → 422 `CONTRACT_VALIDATION_FAILED`（带 `violations`）。

---

## 3. 召回（P2 核心）

### POST /match/recall

请求（契约：`docs/contracts/recall_request.schema.json`）：

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `job` | 二选一 | — | 结构化岗位对象，按 `job.schema.json` 校验 |
| `job_text` | 二选一 | — | 自由文本 JD，服务端先结构化 |
| `job_id` | 否 | 内容哈希 | 仅用于响应回显 |
| `top_k_per_vector` | 否 | 50 | 每路向量检索条数（四路分别查） |
| `limit` | 否 | 20 | 融合后返回人数（硬上限 `RECALL_MAX_LIMIT`） |
| `rrf_k` | 否 | 60 | RRF 平滑常数 |
| `include_chunks` | 否 | true | 是否附带片段引用 |
| `chunks_per_candidate` | 否 | 3 | 每人最多几条片段（0~10） |

```cmd
curl -X POST http://127.0.0.1:8000/match/recall ^
  -H "Content-Type: application/json" ^
  -d "{\"job_text\":\"杭州某公司招聘后端工程师，要求 3 年以上 Python 与 Qdrant 经验。\",\"limit\":5}"
```

响应（契约：`recall_response.schema.json`，完整样例见 `examples/sample_recall_response.json`）：

```json
{
  "schema_version": "1.0",
  "query": {"job_id": "job-0001", "job_title": "高级后端工程师（AI 应用方向）",
            "vectors": ["skill_vec","capability_vec","responsibility_vec","summary_vec"],
            "top_k_per_vector": 50, "rrf_k": 60, "limit": 20, "include_chunks": true},
  "filter": {"cities": ["杭州"], "min_years": 3, "degrees": ["BACHELOR"],
             "must_have_skills": ["Python"], "pushed_down": true},
  "candidates": [{
    "rank": 1, "candidate_id": "cand-0001", "rrf_score": 0.064789, "vectors_matched": 4,
    "vector_scores": {"skill_vec": 0.86, "capability_vec": 0.79, "responsibility_vec": 0.74, "summary_vec": 0.83},
    "vector_ranks": {"skill_vec": 1, "capability_vec": 2, "responsibility_vec": 3, "summary_vec": 1},
    "payload": {"city": "合肥", "years_experience": 3.5, "education_degrees": ["BACHELOR"],
                "skill_names": ["Python","FastAPI"], "title": "后端开发工程师", "project_ids": ["proj-001"]},
    "chunks": [{"chunk_id": "cand-0001-c0", "chunk_index": 0, "score": 0.82,
                "quote": "负责向量检索服务与多路召回链路", "start_offset": 0, "end_offset": 15}]
  }],
  "stats": {"candidates_fused": 12, "returned": 1, "chunks_attached": 1,
            "per_vector_hits": {"skill_vec": 50, "capability_vec": 50, "responsibility_vec": 48, "summary_vec": 50},
            "degraded_reason": null}
}
```

要点：

- **每一路独立检索**：岗位 `skill_vec` / `capability_vec` / `responsibility_vec` / `summary_vec` → 候选人 `skill_vec` / `capability_vec` / **`experience_vec`** / `summary_vec`（职责对经历是唯一跨侧映射）。
- **`vector_scores` 是原始 cosine**，不跨通道相加；`rrf_score = Σ 1/(k + rank)` 只用于排序。可用 `Σ 1/(k+rank_v)` 复算校验（`scripts/validate_contracts.py` 会对样例做这项校验）。
- **`filter.pushed_down` 恒为 true**：硬过滤是 Qdrant `Filter`，代码里没有 Python 后过滤。
- **`chunks`** 来自 `chunks_v1`，`chunk_id` 与 `evidence.schema.json` 同源，P3 可直接回查原文。
- 降级：四路全空 → 200 + `candidates: []` + `degraded_reason: "NO_HITS"`；片段集合空 → `"CHUNKS_UNAVAILABLE"`；Qdrant 不可用 → 503 `QDRANT_UNAVAILABLE`。

---

## 4. 证据

### POST /evidence/verify

```json
{"chunk_text": "2017.09-2021.06 合肥工业大学 计算机科学与技术",
 "evidence": {"quote": "合肥工业大学", "start_offset": 16, "end_offset": 22}}
```

返回 `{"verified": true, "reason": "OK", ...}`；失败原因：`OFFSET_OUT_OF_RANGE` / `QUOTE_LENGTH_MISMATCH` / `QUOTE_NOT_MATCHED`。

---

## 5. 精判会话与人工门控（P3）

> 设计依据：`docs/adr/0005-langgraph-hitl.md`；契约：`session.schema.json`、`review_request.schema.json`。
> 三个接口共享同一条 LangGraph 状态机：`recall → evaluate → aggregate_draft → human_review(中断) → approve→finalize / re_evaluate→evaluate`。

### POST /match/analyze/{job_id}

启动精判：**先做 P2 召回（唯一触库点）**，再把召回结果注入图，跑到 `human_review` 之前挂起。

请求体（`job` 与 `job_text` 二选一；图内不查库，岗位素材必须随请求提供）：

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `job` | 二选一 | — | 结构化岗位对象（按 `job.schema.json` 校验），`job.job_id` 必须等于路径参数 |
| `job_text` | 二选一 | — | 自由文本 JD，服务端先结构化 |
| `thread_id` | 否 | `thread-<12hex>` | 指定会话 id（幂等重放/与外部系统对齐） |
| `limit` | 否 | 20 | 召回候选人数 |
| `top_k_per_vector` | 否 | 50 | 每路检索条数 |
| `chunks_per_candidate` | 否 | 3 | 每人片段数（精判必须有片段，服务端强制开启） |
| `eval_top_n` | 否 | 3 | 本次最多精判几个候选人（按 RRF 排序取前 N） |

```cmd
curl -X POST http://127.0.0.1:8000/match/analyze/job-0001 ^
  -H "Content-Type: application/json" ^
  -d "{\"job\":{\"job_id\":\"job-0001\",\"basic\":{...},\"requirements\":[...]},\"eval_top_n\":3}"
```

返回会话视图（`session.schema.json`，样例 `examples/sample_session.json`）：

```json
{
  "schema_version": "1.0",
  "thread_id": "thread-0001abcdef",
  "job_id": "job-0001",
  "status": "AWAITING_REVIEW",
  "next": ["human_review"],
  "retry_count": 0, "max_retries": 2, "retry_exhausted": false, "needs_manual_check": false,
  "draft": {"status": "DRAFT", "candidates": [{"candidate_id": "cand-0001", "requirement_verdicts": [...]}], "stats": {...}},
  "recall_summary": {"candidates": 1, "chunks": 2, "jobs_total": 2, "degraded": false},
  "events": ["recall", "evaluate", "aggregate_draft"]
}
```

`status` 取值：

| status | 含义 |
|---|---|
| `AWAITING_REVIEW` | 图挂在 `human_review` 之前，草稿已生成、未定稿 |
| `FINALIZED` | HR 已 approve，草稿定稿 |
| `NEEDS_MANUAL_CHECK` | 有候选人降级（证据不足）或重评达上限终止 |

错误：缺 `job`/`job_text` → 422 `BAD_REQUEST`；路径 `job_id` 与岗位对象不一致 → 422 `BAD_REQUEST`；Qdrant 不可用 → 503 `QDRANT_UNAVAILABLE`；图执行异常 → 500 `AGENT_RUN_FAILED`。

### GET /match/sessions/{thread_id}

跨 HTTP 请求从 checkpoint（`data/checkpoints.sqlite`）恢复会话，返回同一份会话视图。

错误：会话不存在 → 404 `SESSION_NOT_FOUND`。

```cmd
curl http://127.0.0.1:8000/match/sessions/thread-0001abcdef
```

### POST /match/review/{thread_id}

提交人工决策并恢复被 `interrupt_before=["human_review"]` 挂起的图。

```json
{"schema_version": "1.0", "decision": "re_evaluate", "feedback": "req-001 年限证据不足，请复核 2019-2023 经历段。"}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `decision` | 是 | `approve` / `re_evaluate` |
| `feedback` | `re_evaluate` 时必填 | 回灌 evaluate 提示词；approve 时忽略 |

行为：

- `approve` → `finalize`：草稿 `status=FINALIZED`，写入 `finalized_at`；**同一请求随后按 ADR-0006 打分并把正式报告写入报告库，响应里带回 `report_id`**；
- `re_evaluate` → `retry_count+1` 回到 `evaluate` 重判，再次挂到 `human_review`（不生成报告）；
- `retry_count >= MATCH_MAX_RETRIES` 时再提交 `re_evaluate` 不会回 `evaluate`，而是 `finalize` 并置 `retry_exhausted=true`（结构上排除死循环，且不生成报告）；
- 每次重评都会重新跑证据回查，绝不沿用上一次的 evidence。

错误：

| 状态 | code | 场景 |
|---|---|---|
| 422 | `BAD_REQUEST` / `CONTRACT_VALIDATION_FAILED` | `decision` 非法，或 `re_evaluate` 缺非空 `feedback` |
| 404 | `SESSION_NOT_FOUND` | `thread_id` 不存在 |
| 409 | `SESSION_NOT_PAUSED` | 会话不在 `human_review` 之前（已定稿 / 正在跑） |
| 500 | `AGENT_RUN_FAILED` | 恢复执行异常 |
| 500 | `REPORT_BUILD_FAILED` | approve 后打分/入库失败（如岗位缺 requirements）。**显式报错，不产生半成品报告** |

### 证据约束（evaluate 节点）

- LLM 输出必须过 Pydantic：`MET` / `PARTIALLY_MET` 缺 evidence 直接判非法；
- 每条 evidence 用 `verify_evidence` 做三道校验（范围 / 跨度=quote 长度 / 切片精确相等），且 `chunk_id` 必须在本次召回片段内；
- 非法 → 节点内重试（`MATCH_EVAL_MAX_ATTEMPTS`，默认 2）；重试耗尽 → 该候选人整份降级为 `UNKNOWN` + `needs_manual_check=true`，**不伪造任何证据**。
- 输出合法但 `UNKNOWN` 占比超过 `MATCH_EVAL_UNKNOWN_RATIO_THRESHOLD`（默认 0.5）→ 照常保留判定，同时标记 `needs_manual_check=true` 并在 `degraded_reason` 说明原因。

## 6. 正式报告查询（P4，ADR-0006）

报告落库是 `POST /match/review` 的 `approve` 分支副作用；本组接口**只读**，不提供改分、改证据、重算。

### GET /match/reports/{report_id}

```json
{
  "schema_version": "1.0",
  "report_id": "rep-1a2b3c4d5e6f",
  "job_id": "job-0001",
  "thread_id": "thread-0001abcdef",
  "approval_status": "APPROVED",
  "created_at": "2026-12-05T03:00:00+00:00",
  "approved_at": "2026-12-05T03:00:00+00:00",
  "scoring": {"formula": "weighted_average_v1", "values": {"MET": 1.0, "PARTIALLY_MET": 0.5, "UNMET": 0.0}, "denominator": "scored_requirements"},
  "job_snapshot": {"title": "后端工程师", "company": "示例科技", "city": "合肥"},
  "candidates": [
    {
      "candidate_id": "cand-0001",
      "rank": 1,
      "total_score": 70.84,
      "recommendation": "MATCH",
      "weight_normalization": "raw",
      "requirement_scores": [
        {
          "requirement_id": "req-001",
          "requirement_text": "3 年以上 Python 后端开发经验",
          "type": "MUST_HAVE",
          "weight": 0.35,
          "verdict": "PARTIALLY_MET",
          "value": 0.5,
          "weighted_score": 0.175,
          "points": 29.17,
          "evidences": [{"chunk_id": "cand-0001-c0", "quote": "...", "start_offset": 12, "end_offset": 39, "verified": true}]
        }
      ],
      "stats": {"requirements": 5, "scored": 2, "unknown": 3, "degraded": 0, "coverage": 0.6, "evidences": 2, "verified_evidences": 2},
      "risk_flags": ["MUST_HAVE_UNKNOWN:req-004"],
      "needs_manual_check": false,
      "degraded": false
    }
  ],
  "summary": {"candidates": 1, "best_candidate_id": "cand-0001", "best_score": 70.84, "average_score": 70.84, "recommendation": "MATCH"}
}
```

复算规则（与 ADR-0006 §2.2 一致）：`points = round(100 × weight × value / Σscored_weight, 2)`；`total_score = round(Σ points, 2)`；`coverage = Σscored_weight / Σall_weight`。响应体整体过 `docs/contracts/report.schema.json`。

| 状态 | code | 场景 |
|---|---|---|
| 200 | — | 命中 |
| 404 | `REPORT_NOT_FOUND` | `report_id` 不存在 |
| 422 | `VALIDATION_ERROR` | `report_id` 不符合 `^rep-[a-z0-9]{8,24}$` |

### GET /match/reports?job_id=...

按岗位批量查询，`approved_at DESC` 排序。

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `job_id` | 是 | — | 岗位 ID（`^job-...$`） |
| `limit` | 否 | `REPORT_LIST_DEFAULT_LIMIT`（20） | 返回条数，硬上限 `REPORT_LIST_MAX_LIMIT`（100） |

```json
{"schema_version": "1.0", "job_id": "job-0001", "limit": 20, "count": 1, "reports": [ /* 每条同 GET 单条响应 */ ]}
```

| 状态 | code | 场景 |
|---|---|---|
| 200 | — | 正常（无命中返回 `count=0`） |
| 422 | `VALIDATION_ERROR` | 缺 `job_id` / 格式非法 / `limit` 越界 |

### 会话视图里的 report_id

`GET /match/sessions/{thread_id}` 在会话已 `FINALIZED` 且报告已落库时，会额外返回可选字段 `report_id`。该字段由报告表按 `thread_id` 反查注入，**不写回 LangGraph 状态**（避免为展示去改已完成会话的 checkpoint）。



---

## 附：错误码与降级总表（P6 补齐）

统一错误体（所有 4xx/5xx 一致）：

```json
{"error": {"code": "PDF_SCANNED", "message": "…", "details": {"extracted_chars": 2}}}
```

| HTTP | code | 触发条件 | 调用方该做什么 |
| --- | --- | --- | --- |
| 422 | `BAD_REQUEST` | 缺必填字段、job 与 job_text 都没给、路径 job_id 与 body 不一致 | 补参数；不要把 422 当 500 重试 |
| 422 | `CONTRACT_VALIDATION_FAILED` | 结构不合 `docs/contracts/*.schema.json`，`details.violations` 给违规点 | 按 violations 改结构 |
| 422 | `PDF_EMPTY` | PDF 提取到 0 字符（空文件/纯图） | 换可复制文本的 PDF |
| 422 | `PDF_SCANNED` | 可提取字符 < `MIN_EXTRACTED_CHARS`（默认 50），典型是扫描件 | 走 OCR 后重传，或改用结构化 candidate 接口 |
| 422 | `BAD_REQUEST`（review） | `decision` 非法；`re_evaluate` 缺非空 `feedback` | 只能选 `approve` / `re_evaluate`，后者必须带 feedback |
| 503 | `QDRANT_UNAVAILABLE` | 向量库连接失败 | 起 Qdrant（`docker compose up -d`）后重试 |
| 500 | `AGENT_RUN_FAILED` | LangGraph 执行异常 | 用返回的 thread_id 查会话，必要时重跑 |

### 三条降级路径（都不抛错，但结论强度下降）

1. **扫描件低文本** → 422 `PDF_SCANNED`，`details.extracted_chars` 给出实际提取字数。这是**前置拒绝**，不会产出半个候选人。
2. **LLM 降级** → `evaluate` 节点内重试（`MATCH_EVAL_MAX_ATTEMPTS`，默认 2）；耗尽后该候选人整份置 `UNKNOWN`，`needs_manual_check=true`，**不伪造证据**；`degraded_reason` 写明原因。`UNKNOWN` 占比 > `MATCH_EVAL_UNKNOWN_RATIO_THRESHOLD`（默认 0.5）时同样置 `needs_manual_check=true`。
3. **`needs_manual_check`** → 会话 / 报告的布尔字段；为 true 时前端显示提示条，报告保留判定但打风险标记，人工审批仍需 approve 才能定稿。

> 契约层（schema）与业务质量评测是两套机制：前者只保证"字段齐、类型对"，后者评价"判断对不对"。详见 README「评测指标定义」与 `docs/evidence-rules.md`。
---

## 7. 岗位目录与人才库（P6.6 新增，只读 + 人工备注）

这组接口只服务演示前端的信息结构改造，**不参与打分**：分数与匹配度原样来自最近一次正式报告（`match_reports`）。

### GET /jobs

岗位目录（读 `jobs_v1` 集合去重后的结果，不读原文块）：

```json
{"jobs": [{"job_id": "job-live-0001", "title": "高级后端工程师（AI 应用方向）",
           "city": "杭州", "years_experience": 3.0, "education": "BACHELOR、DOCTOR、MASTER",
           "skills": ["Python"], "source_file": "samples/live/job-backend-0001.json",
           "indexed_at": "2026-12-07T00:47:40.927995+00:00"}], "count": 2}
```

### GET /jobs/{job_id}

岗位结构化字段 + 入库 JD 原文（`job.text`，按 `chunk_index` 拼接）。岗位不存在 → 404 `TALENT_NOT_FOUND`。

### GET /talent

人才库列表，按姓名首字母排序；顺带把 Qdrant 里已入库但本地档案缺失的候选人补进 `talent_profile`（幂等）。

```json
{"candidates": [{"candidate_id": "cand-5cfeab0456", "name": "张伟", "initial": "Z",
                 "job_title": "高级后端工程师（AI 应用方向）", "employment_type": "社招",
                 "gender": "—", "llm_score": 96.0, "match_pct": 100.0,
                 "recommendation": "STRONG_MATCH", "note": "", "report_id": "rep-…"}],
 "count": 3, "groups": [{"initial": "L", "count": 1}], "warning": ""}
```

口径：
- `llm_score` = 最近一份报告里该候选人的 `total_score`；`match_pct` = `stats.coverage × 100`（命中要求占比）。
- `job_title` 取岗位目录标题，岗位已下线时退回报告 `job_snapshot`；仍没有则显示「岗位已下线」/「未投递」。
- `gender` 只在简历文本含「性别：男/女」时才有值，否则为 `—`（不推断、不编造）。
- Qdrant 不可达时 `warning` 给出原因，列表退化为本地档案。

### GET /talent/{candidate_id}

```json
{"candidate": {"candidate_id": "…", "name": "张伟", "skills": ["Python"]},
 "score": {"report_id": "rep-…", "total_score": 96.0, "coverage": 1.0, "recommendation": "STRONG_MATCH"},
 "report_detail": {"requirement_scores": [], "stats": {}, "risk_flags": []},
 "note": {"note": "初筛通过", "updated_at": "2026-12-07T06:35:32+00:00"},
 "resume": {"filename": "resume-cn-strong.pdf", "size_bytes": 60701, "sha256": "…"}}
```

### PUT /talent/{candidate_id}/note

写入人工备注（一人一条，后写覆盖，最长 4000 字）：`{"note": "约一面"}`。

### POST /talent/{candidate_id}/resume

补传简历原件（multipart `file`），只存原始字节，**不重新解析、不重跑向量**。

### GET /talent/{candidate_id}/resume

直接从业务库 `resume_files` 的 BLOB 返回 PDF（`Content-Disposition: inline`）。未入库 → 404 `RESUME_NOT_FOUND`。

> 存储位置：`talent_profile` / `resume_files` / `candidate_notes` 三张表与 `match_reports` 同库（默认 `data/app.sqlite`）。
> 历史候选人可用 `python scripts/backfill_talent.py` 补档（按 `source_file` 匹配 `samples/` 下的同名 PDF）。
