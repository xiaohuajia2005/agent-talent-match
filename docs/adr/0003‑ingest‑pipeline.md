# ADR-0003 简历解析与向量写入管道（P1）

- 状态：Accepted（P1 实施中）
- 日期：2026-12-05
- 影响范围：`app/`（FastAPI 骨架、解析管道、Qdrant 写入）、`docs/contracts/qdrant_payload.schema.json`、`.env.example`
- 关联：ADR-0001（多粒度向量）、ADR-0002（证据链）

---

## 1. 背景

P1 需要把「一份 PDF 简历」变成「Qdrant 中可检索的多路向量」，并对外暴露最小 HTTP 接口。本阶段**不做召回打分接口**（`/match/recall` 属 P2），**不引入 LangGraph**。

三条硬约束决定了实现形态：

1. 扫描件/空 PDF 必须作为**业务异常**暴露，返回 422，不能返回空对象糊弄上游；
2. 硬过滤必须下推 Qdrant Filter（ADR-0001 §2.5），代码里不允许出现"召回后内存过滤"；
3. LLM 与 Embedding 都必须是**可替换的抽象层**，单测默认 mock，不烧 token。

## 2. 决策

### 2.1 管道形态

```
PDF bytes
  → extract_text()            pypdf，逐页抽取
  → ensure_text_quality()     < min_extracted_chars(默认 50) 判定为扫描件/空件 → 422
  → chunk_document()          字符近似切分（见 2.2）
  → parse_candidate()         LLM 结构化输出 → candidate JSON（契约校验）
  → build_*_vectors()         5 路命名向量文本
  → embed()                   bge-m3 1024 维
  → upsert()                  Qdrant PointStruct
```

每一步失败都抛 `AppError`（带稳定错误码 + HTTP 状态），由统一异常处理器转成 JSON 错误体，禁止出现裸 500 或半成品对象。

### 2.2 切分策略（P1 近似实现）

| 项 | 取值 | 说明 |
| --- | --- | --- |
| 切分单位 | 字符，而非 token | P1 不引入 tiktoken 依赖，按 CJK 1 字 ≈ 1 token 保守估算 |
| 单块上限 | `CHUNK_MAX_CHARS=500` | 对应 `CHUNK_MAX_TOKENS=512` 的保守下界 |
| 重叠 | `CHUNK_OVERLAP_CHARS=50` | 保证跨块语义不断裂 |
| 块 ID | `{doc_id}-c{index}` | `doc_id` 必须以 `cand-` / `job-` 开头，满足 `evidence.schema.json` 的 `chunk_id` 正则 |
| 版本 | `CHUNKER_VERSION` 写入 payload | 切分策略变更时，可据此筛出旧块重建 |

**已知代价**：字符切分会在词中间截断英文，且与真实 token 数有偏差。P2 若要提升召回，需换成 token 切分并升 `CHUNKER_VERSION`，同时重建 collection（破坏性变更）。

### 2.3 向量与 Point 结构（对 ADR-0001 的 P1 落地）

候选人**不合并成一个 point**，而是拆成 1 个 profile point + N 个 project point：

| Point | 携带向量 | payload.vector_kind |
| --- | --- | --- |
| profile | `skill_vec` / `capability_vec` / `experience_vec` / `summary_vec` | `profile` |
| project × N | `project_vec` | `project` |

理由：ADR-0001 要求 `project_vec` 是"每项目一个"，若把多个项目拼成一条向量，项目级语义会被平均掉。代价是检索后需按 `doc_id` 聚合去重（P2 处理），且 project point 不参与 `skill_vec` 检索（Qdrant 对缺失命名向量的 point 自动跳过）。

岗位侧为单 point，携带 4 路向量（`skill_vec` / `capability_vec` / `responsibility_vec` / `summary_vec`）。

**Point ID 规则**：`uuid5(NAMESPACE_URL, f"{doc_id}:{suffix}")`，保证幂等重入（重复上传同一份简历不会产生重复点）。

### 2.4 payload 字段（与 `qdrant_payload.schema.json` 一一对应）

硬过滤所需字段必须**扁平可索引**：

| payload 字段 | 类型 | 用途 | 对应 ADR-0001 pushdown |
| --- | --- | --- | --- |
| `basic.city` | keyword | 城市过滤 | `payload.basic.city` |
| `basic.years_experience` | float | 年限 range | `payload.basic.years_experience` |
| `education_degrees` | keyword[] | 学历过滤 | `payload.education_degrees` |
| `skill_names` | keyword[] | 必备技能 | `payload.skill_names` |

辅助字段：`doc_id`、`vector_kind`、`chunk_id`（仅 project point 的溯源块）、`chunker_version`、`embedding_model`、`embedding_dim`、`indexed_at`、`source_file`。

### 2.5 LLM 抽象层与降级链

```
FallbackLLMClient
  ├─ 1) qwen3-flash      （主）
  ├─ 2) seed-2.0-lite    （降级）
  └─ 3) deepseek-flash   （兜底）
```

- 三家全部走 OpenAI 兼容协议，统一用 `openai` SDK 的 `chat.completions`，只换 `base_url` / `api_key` / `model`；
- 任一后端抛异常或返回非 JSON，**立即切下一个**，不重试同一后端超过 `LLM_MAX_RETRIES`；
- 全部失败 → `AppError(LLM_ALL_BACKENDS_FAILED, 502)`，**禁止返回空 dict**；
- `MOCK_LLM=true` 时装配 `MockLLM`，返回固定结构、零网络、零 token；单元测试默认走这条路径。

### 2.6 Embedding 抽象层

- `EmbeddingClient.embed_texts(list[str]) -> list[list[float]]`，维度必须等于 `EMBEDDING_DIM=1024`，不等则抛 `EMBEDDING_DIM_MISMATCH`；
- 真实实现走 OpenAI 兼容 `/embeddings`（bge-m3 常见于 Xinference / TEI / Ollama 的 OpenAI 兼容层）；
- `MOCK_EMBEDDING=true` 时用 `sha256(text)` 播种的确定性随机向量并 L2 归一化——**同一文本永远同一向量**，保证测试可复现。

### 2.7 错误码契约

| 错误码 | HTTP | 触发条件 |
| --- | --- | --- |
| `PDF_EMPTY` | 422 | 抽取字符数为 0 |
| `PDF_SCANNED` | 422 | 抽取字符数 < 50（疑似扫描件） |
| `PDF_PARSE_FAILED` | 422 | 文件损坏 / 非 PDF |
| `UNSUPPORTED_FILE_TYPE` | 415 | 后缀不是 .pdf |
| `FILE_TOO_LARGE` | 413 | 超过 `MAX_UPLOAD_MB` |
| `CONTRACT_VALIDATION_FAILED` | 422 | 结构化输出不符合 schema |
| `LLM_ALL_BACKENDS_FAILED` | 502 | 降级链全部失败 |
| `EMBEDDING_FAILED` | 502 | 向量服务失败 |
| `EMBEDDING_DIM_MISMATCH` | 500 | 维度 ≠ 1024 |
| `QDRANT_UNAVAILABLE` | 503 | 向量库不可用 |
| `EVIDENCE_VERIFY_FAILED` | 422 | 证据与原文不匹配 |

响应体统一为：

```json
{ "error": { "code": "PDF_SCANNED", "message": "...", "details": { ... } } }
```

## 3. 本阶段明确不做

1. **不做** `/match/recall`、`/match/report`（P2）；
2. **不引入** LangGraph（P3 起）；
3. **不做** OCR：扫描件一律 422，不做"尽力而为"的空壳返回；
4. **不做** 切分后的 claim 级证据自动生成（P2），P1 只保证 `verify_evidence()` 函数可用；
5. **不做** CI（P5）。

## 4. 后果

**收益**：简历到向量的链路一次跑通；错误码稳定，上游可据此做重试/提示；单测零成本可跑。

**代价**：

| 项 | 影响 | 缓解 |
| --- | --- | --- |
| 字符切分 | 召回质量有上限 | P2 换 token 切分并升版本 |
| profile/project 双 point | 检索需按 doc_id 聚合 | P2 在检索层去重 |
| Mock 与真实后端行为差异 | 单测过了不代表线上对 | 集成测试用真 Qdrant + 手动冒烟真 LLM |
| 422 拒绝扫描件 | 用户可能觉得"不支持" | 前端提示"请上传文本版 PDF" |

## 5. 验收对应

| 验收项 | 落地位置 |
| --- | --- |
| 扫描件 422 | `app/ingest/pdf.py::ensure_text_quality` + `tests/test_pdf_parser.py` |
| 硬过滤下推 | `app/ingest/qdrant_store.py::build_candidate_filter` + `tests/test_qdrant_filter.py` |
| 降级链 | `app/clients/llm.py::FallbackLLMClient` + `tests/test_llm_client.py` |
| 多向量写入 | `app/ingest/vectors.py` + `tests/test_vectors_payload.py` |
| 无 LangGraph / 无 recall | 全仓 grep 断言（见阶段报告） |
