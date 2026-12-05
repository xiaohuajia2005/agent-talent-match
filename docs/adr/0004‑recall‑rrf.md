# ADR-0004：多路命名向量召回与 RRF 融合

- 状态：Accepted（P2 实施）
- 日期：2026-12-05
- 关联：ADR-0001（多粒度向量、硬过滤下推）、ADR-0002（证据链）、ADR-0003（摄取管道）、`docs/contracts/recall_request.schema.json`、`recall_response.schema.json`

## 1. 背景与问题

P1 已把候选人写成 `candidates_v1` 的多点结构（profile 点 4 路 + 每项目 1 路 `project_vec`），岗位写成 `jobs_v1` 的单点 4 路，并把硬性条件下推为 Qdrant `Filter`。P2 要回答的是：

1. 给定一个岗位（结构化对象或自由文本 JD），如何从候选人集合里**召回**一个候选池？
2. 多个向量通道的分数口径不同（cosine 相似度不可跨通道相加），如何合成一个可解释的总分？
3. 召回结果要带**原文片段引用**，供 P3 精判与证据链使用，片段从哪来？
4. 硬过滤在召回阶段如何保证"真的在 Qdrant 执行"而不是"取回来再筛"？

## 2. 决策

### 2.1 四路独立检索，不做单次多向量查询

岗位侧有 4 路向量：`skill_vec`、`capability_vec`、`responsibility_vec`、`summary_vec`。**每一路单独发起一次 Qdrant 查询**，打到候选人集合 `candidates_v1`，`using=<vector_name>`，每路 `limit = top_k_per_vector`（默认 50）。

理由：
- 单次 `query` 只能指定一个 `using`；Qdrant 的 multi-vector query 是同一请求内的多路，仍需要逐路拿到原始分数，分开调用的可观测性更好（每路命中数、每路耗时都能单独打点）；
- P3 需要"哪个维度命中了"作为精判输入，分开查能天然保留通道归属；
- 检索路数固定为 4，串行 + 单次超时可控，不引入并发复杂度（P4 若成为瓶颈再加 `asyncio.gather`）。

候选人侧只查 profile 点的 4 路（`skill_vec` / `capability_vec` / `experience_vec` / `summary_vec`）。**岗位的 `responsibility_vec` 对位候选人的 `experience_vec`**（职责 vs 经历），这是唯一的跨侧向量映射，映射关系写死在 `VECTOR_PAIRING` 常量里，不允许调用方自定义，避免"随便拿两路比"。

### 2.2 硬过滤：只构造 Filter，绝不后过滤

- 过滤条件唯一来源：`job.hard_filters`（`cities` / `min_years` / `degrees` / `must_have_skills`）。
- 由 `build_candidate_filter()` 生成 `qdrant_client.models.Filter`，作为 `query_filter` **原样传入每一次检索**。
- 复用 P1 的 `assert_pushdown_contract()`：`pushdown_targets` 字段名一旦与 `PUSHDOWN_CONTRACT` 不一致，直接抛 `ValueError`，不允许"悄悄换个 key 继续跑"。
- **代码中不存在任何 `if candidate.years < min_years: continue` 形态的分支**。这条由两个测试守住：
  - `test_recall.py::test_no_python_post_filter`：让替身返回一条**明显违反** `min_years` 的命中，断言它依然出现在结果里 —— 证明服务层没有二次过滤；
  - 集成测试 `test_recall_integration.py`：真实 Qdrant 里放一条城市不符的候选人，断言它不出现 —— 证明过滤确实由 Qdrant 执行。

两条测试合起来才构成"下推生效"的闭环：一条证明我们没筛，一条证明 Qdrant 筛了。

### 2.3 RRF 融合与去重

对每个候选人在每一路的排名 `rank_v`（1-based，来自该路结果列表位置）：

```
rrf_score(c) = Σ_{v ∈ matched(c)} 1 / (k + rank_v)
```

- `k` 默认 60（`RRF_K` 可配），沿用 Cormack 等人原始论文的经验值：k 越大，头部名次的相对优势越平缓。
- **只对命中的通道求和**，未命中的通道不贡献也不惩罚。这会让"只在一路命中且排第 1"与"四路都命中但都排第 10"产生可比的总分，而后者通常更高，符合直觉。
- 不做加权：岗位 `requirements[].weight` 是**单条要求**的权重，不是向量通道权重，二者语义不同。若强行把 requirement 权重映射到通道权重，必须先把 requirements 归类到 4 个通道再归一化，这会引入一个隐性映射表，得不偿失。**通道权重留到 P3 精判阶段**（那里有逐条要求的判定结果，加权才有意义）。
- 去重键：`doc_id`（即 `candidate_id`）。同一个候选人有 profile 点 + 多个 project 点，4 路检索会重复命中同一个 `candidate_id`，**同一路内取最高分那条**（同分取 point_id 字典序最小，保证确定性），再做 RRF。
- 排序：`rrf_score` 降序 → 单路最佳排名升序 → `candidate_id` 升序。第三顺位是为了让输出在任何情况下都可复现。
- 每路原始相似度**原样保留**在 `vector_scores`，排名保留在 `vector_ranks`。RRF 只用于排序，不能替代"这一路到底有多像"的信息，P3 需要这个原始分数。

### 2.4 chunk 引用：单独一个 `chunks_v1` 集合

P1 的候选人点没有携带 chunk 文本（payload 里 `chunk_id` 为 null），所以"召回结果带片段引用"不能靠 P1 的存量数据满足。P2 新增第三类集合：

| 集合 | 内容 | 向量 |
|---|---|---|
| `candidates_v1` | 候选人 profile 点（4 路）+ 项目点（`project_vec`） | 5 路 |
| `jobs_v1` | 岗位点 | 4 路 |
| `chunks_v1` | 简历 / JD 的文本块（`chunk_vec`） | 1 路 |

`chunks_v1` 的 payload 关键字段：`doc_id`（父文档）、`doc_kind`（candidate/job）、`chunk_id`（`{doc_id}-c{n}`）、`chunk_index`、`chunk_text`、`start_offset`、`end_offset`。`chunk_id` 与 `evidence.schema.json` 的 `chunk_id` 同源同规则，P3 拿它就能直接回查原文、做精确匹配。

召回时的片段获取流程：

1. 取 RRF 之后的 top-`limit` 个 `candidate_id`；
2. 对 `chunks_v1` 发**一次**查询：`query = 岗位 summary_vec`，`query_filter = doc_id ∈ top_ids`，`limit = limit × chunks_per_candidate`；
3. 按 `doc_id` 分组，每组保留分数最高的前 `chunks_per_candidate` 条，挂到对应候选人下。

为什么用 `summary_vec` 而不是四路各查一次：片段是用来"给人看/给 LLM 读的上下文"，整岗语义（summary）比单通道更合适；四路各查一次会让片段数量爆炸且难以归因。这是一个**有意的精度让渡**，记录在此以便 P3 若发现片段质量不够时回溯。

集合为空（P1 存量数据未写 chunks）时不报错，`stats.chunks_attached = 0` 且候选人 `chunks` 为空数组，响应里 `query.include_chunks=true` 仍在，前端/Agent 能明确区分"没有片段"与"没要片段"。

### 2.5 自由文本 JD 的结构化

`POST /jobs/ingest` 与 `POST /jobs/parse` 都接受 `{"job_text": "..."}`：

1. `parse_job()` 用与简历解析**同一套** `LLMClient`（含 `MOCK_LLM` 开关与三级降级链），系统提示要求输出符合 `job.schema.json` 的 JSON；
2. `normalize_job()` 只保留契约允许的顶层字段，补齐 `schema_version` / `job_id` / `meta`，并做三件确定性兜底：
   - `hard_filters.pushdown_targets` 若缺失，按 `PUSHDOWN_CONTRACT` 填死（LLM 不允许决定字段名）；
   - `hard_filters.cities` 为空时用 `basic.city` 兜底；`min_years` 缺失时用 requirements 里 `category=EXPERIENCE` 且 `type=MUST_HAVE` 的 `min_years` 最大值兜底；`degrees` 为空且 requirements 里出现学历硬要求时填全学历枚举（宁可放宽，不可误杀）；
   - `must_have_skills` 为空时从 `category=SKILL & type=MUST_HAVE` 的 requirement 文本里抽取已知技能名（命中 `skill_names` 词表才收录，抽不到就留空，不猜）。
3. 组装完成后 `validate_job()`，不合法直接 422 `CONTRACT_VALIDATION_FAILED`，**不写库**。
4. `job_id` 未提供时按 `"job-" + sha256(job_text)[:10]` 生成，保证同一段 JD 重复提交幂等（点 ID 由 `job_id` 决定）。

`MOCK_LLM=true` 时 `MockLLM` 按系统提示里的任务标记（`TASK_MARKER_JOB`）返回一份结构合法、`claims` 全 `UNKNOWN` 的岗位对象，因此 JD 解析路径**可以完全离线单测**。

### 2.6 失败与降级

| 场景 | 行为 |
|---|---|
| 某一路检索抛错 | 整次召回失败，`QDRANT_UNAVAILABLE` 503。**不做"少一路继续"** 的静默降级：少一路会系统性压低召回，且调用方无法察觉 |
| 某一路命中 0 条 | 正常，`stats.per_vector_hits` 记 0，其它路照常融合 |
| 四路都 0 条 | 200，`candidates: []`，`stats.degraded_reason = "NO_HITS"` |
| chunks 集合不存在 / 为空 | 200，`chunks: []`，`stats.chunks_attached = 0` |
| 自由文本 JD 结构化失败 | `LLM_ALL_BACKENDS_FAILED` 502 / `CONTRACT_VALIDATION_FAILED` 422（带 violations），不落库 |
| 请求既无 `job` 也无 `job_text` | 422 `BAD_REQUEST` |

### 2.7 明确不做（P2 边界）

- 不做精判：不调用 LLM 判断"是否满足要求"，不产出 `MatchReport`；
- 不做任何 **LangGraph / LangChain** 编排（全仓库 grep 为零）；
- 不做重排模型（cross-encoder rerank）；
- 不做分页 / 游标：一次返回 top-`limit`，分页留到 P3 的报告接口；
- 不做查询缓存；
- 不做多租户与鉴权（P3-05）。

## 3. 契约

### 3.1 请求（`recall_request.schema.json`）

必填 `job` 或 `job_text` 二选一，其余全部可选，缺省取配置：

| 字段 | 默认 | 说明 |
|---|---|---|
| `top_k_per_vector` | `RECALL_TOP_K_PER_VECTOR`=50 | 每路检索条数 |
| `limit` | `RECALL_LIMIT`=20 | 融合后返回候选人数 |
| `rrf_k` | `RRF_K`=60 | RRF 平滑常数 |
| `include_chunks` | `RECALL_INCLUDE_CHUNKS`=true | 是否附带片段 |
| `chunks_per_candidate` | `RECALL_CHUNKS_PER_CANDIDATE`=3 | 每人最多几条片段 |

### 3.2 响应（`recall_response.schema.json`）

```jsonc
{
  "schema_version": "1.0",
  "query": {"job_id": "job-0001", "vectors": ["skill_vec", "..."], "top_k_per_vector": 50, "rrf_k": 60, "limit": 20},
  "filter": {"cities": ["杭州"], "min_years": 3, "degrees": ["BACHELOR"], "must_have_skills": ["Python"], "pushed_down": true},
  "candidates": [{
    "rank": 1,
    "candidate_id": "cand-0001",
    "rrf_score": 0.065574,
    "vectors_matched": 4,
    "vector_scores": {"skill_vec": 0.83, "capability_vec": 0.71, "responsibility_vec": 0.66, "summary_vec": 0.79},
    "vector_ranks": {"skill_vec": 1, "capability_vec": 3, "responsibility_vec": 5, "summary_vec": 2},
    "payload": {"city": "合肥", "years_experience": 3.5, "education_degrees": ["BACHELOR"], "skill_names": ["Python"], "title": "后端工程师"},
    "chunks": [{"chunk_id": "cand-0001-c0", "chunk_index": 0, "score": 0.72, "quote": "...", "start_offset": 0, "end_offset": 500}]
  }],
  "stats": {"candidates_fused": 12, "returned": 20, "chunks_attached": 34, "per_vector_hits": {"skill_vec": 50, "...": 50}, "degraded_reason": null}
}
```

`filter.pushed_down` 恒为 `true`：它的作用是让调用方能从响应里确认"这次过滤是下推的"，而不是靠文档承诺。

## 4. DoD 对应

| P2 DoD | 落点 |
|---|---|
| `/match/recall` 可用，返回候选池 / 各维度分数 / RRF 分 / chunk 引用 | `app/match/recall.py` + `recall_response.schema.json` |
| min_years、学历等硬过滤在 Qdrant Filter 层生效 | `build_candidate_filter()` 复用 + `test_no_python_post_filter` + 集成测试 |
| 自由文本 JD 可提交、结构化后写库、mock 可离线测 | `app/ingest/jd_parser.py` + `/jobs/parse` + `/jobs/ingest` + `test_jd_parser.py` |
| 单测全绿、集成测试受 `RUN_QDRANT_INTEGRATION` 控制 | `pytest` + `tests/integration/` |
| 无 LangGraph；契约与 ADR 同步 | 本文件 + 两份新 schema + grep 零命中 |
| `.env.example` 新增 RRF k、召回 top-k 等 | `.env.example` |
