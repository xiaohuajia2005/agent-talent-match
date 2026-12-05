# ADR-0005：LangGraph 有状态精判管道与人工门控（P3）

- 状态：已接受（2026-12-05），对应阶段 P3
- 前置：ADR-0001（多粒度向量）、ADR-0002（证据链）、ADR-0003（摄取管道）、ADR-0004（召回与 RRF）
- 影响面：`app/agent/**`（新增）、`app/api/routes.py`、`app/config.py`、`app/errors.py`、`app/contracts.py`、`docs/contracts/{session,review_request}.schema.json`（新增）

## 1. 问题与边界

P2 已能给出"候选池 + 四路相似度 + RRF 综合分 + 原文 chunk"。P3 要在此基础上做**逐条要求的精判**，并在写报告前插入**人工门控**：HR 可以批准，也可以带反馈要求重评（最多 2 次），且整个会话必须可中断、可跨 HTTP 请求恢复。

明确不做（留给 P4）：

| 不做 | 原因 |
| --- | --- |
| 完整可解释评分（逐条打分 → 加权总分 → 排序解释） | P4-01 指标与可解释性设计的前置未就绪 |
| 黄金评测集、召回/精判指标回归 | P4 范围 |
| 报告落库（`reports` 表、报告列表接口） | P4 服务化；P3 只用 checkpoint 持久化草稿 |
| 二次召回、图内查库 | 违反"P2 召回是唯一事实源" |

> 更新（2026-12-05，P4）：上表前三项已在 ADR-0006 落地（打分纯函数、报告表与查询接口、评测脚本与样例黄金集）。本 ADR 保留 P3 时点的边界记录，不再重复描述 P4 实现。

## 2. 关键决策

### 2.1 recall 节点是纯函数，取数发生在图外

约束是"节点内部禁止直接访问 Qdrant，P2 召回是唯一事实数据源"。若把 `RecallService` 塞进图内，节点就会持有 Qdrant 客户端，约束失守；若干脆去掉 recall 节点，`recall → evaluate` 的状态机又断了。

采用的做法：

```
HTTP 层（唯一触库点）            图内（零 IO）
POST /match/analyze/{job_id}
  ├─ RecallService.recall(...)  ──►  state["recall"]（P2 recall_response 原样注入）
  └─ graph.invoke(state)          ├─ recall 节点：只校验/归一（截断、去重、摘要）
                                  ├─ evaluate 节点：只读 state，调 LLM
                                  └─ ...
```

`recall` 节点不 import 任何 Qdrant/RecallService 符号（单测用 `inspect.getsource` 断言无 `qdrant` / `RecallService` 字样），只做三件事：校验 `candidates[].chunks[]` 结构、按 `MATCH_EVAL_TOP_N` 截断、写 `recall_summary`。

### 2.2 状态机

```
recall → evaluate → aggregate_draft → human_review ─┬─ approve ──────────────► finalize → END
                                                    └─ re_evaluate（retry_count < max_retries）
                                                              └─► evaluate（重新精判）
                                                       re_evaluate 且 retry_count >= max_retries
                                                              └─► finalize（retry_exhausted=true）
```

- `interrupt_before=["human_review"]`：图在 `human_review` **执行前**挂起，此时 `aggregate_draft` 已完成、草稿在 state 里、`finalize` 未执行——正好是"证据校验完成之后、报告落库之前"。
- `max_retries`（`MATCH_MAX_RETRIES`，默认 2）计的是**重评次数**：`retry_count` 从 0 起，每次 `re_evaluate` 落库 +1，达到上限后再提交 `re_evaluate` 不会回到 `evaluate`，而是走 `finalize` 并置 `retry_exhausted=true`，从结构上排除死循环。
- `hr_decision` / `hr_feedback` 在 `human_review` 节点消费后清空，使第二轮、第三轮 review 复用同一份 state 而不串味。

### 2.3 evaluate：结构化输出 + 证据强制 + 重试 + 降级

单候选人单次精判，链路：

1. `llm.complete_json(...)`（沿用 P1 的降级链与 `MOCK_LLM` 开关）；
2. `CandidateEvaluation.model_validate(payload)`——Pydantic 强约束：`verdict` 为 `Literal["MET","PARTIALLY_MET","UNMET","UNKNOWN"]`，`model_validator` 直接拒绝"MET/PARTIALLY_MET 但 evidences 为空"的输出；
3. 程序侧证据回查：复用 `app.ingest.evidence.verify_evidence(chunk_text, evidence)`（范围 → 跨度=quote 字符数 → 切片精确相等），`chunk_id` 必须落在本次召回的 `candidates[].chunks[]` 里；
4. 只保留 `verified=true` 的 evidence；MET/PARTIALLY_MET 若无任何 verified 证据 → 判为非法输出；
5. 非法（schema 非法 / 证据缺失 / 证据对不上原文）→ **节点内重试**（`MATCH_EVAL_MAX_ATTEMPTS`，默认 2），重试提示带上一次的错误原因；
6. 重试耗尽 → 该候选人**整份降级**：所有要求置 `UNKNOWN`、`needs_manual_check=true`、`degraded_reason` 记录错误，**绝不伪造 evidence**。

LLM 返回未知 `requirement_id` 时丢弃该条（不重试，避免模型换 id 就触发重试风暴）；岗位要求里缺结论的条目补 `UNKNOWN`（理由写明"LLM 未给出该要求结论"）。

**漏判闸门（P3 验收补丁）**：单条"没判"与"判了但证据不可信"确实是两回事，后者走重试/降级；但当单个候选人的 `UNKNOWN` 占比**严格超过** `MATCH_EVAL_UNKNOWN_RATIO_THRESHOLD`（默认 0.5）时，说明模型对多数要求没有给出结论，此时判定与已核实证据原样保留、不重试，只把 `needs_manual_check` 置为 `true` 并在 `degraded_reason` 写明占比与阈值。否则一份 schema 合法但 `requirement_verdicts=[]` 的输出会以"全 UNKNOWN + 无需人工"的状态被 approve 定稿。阈值设为 1.0 可关闭该闸门。

### 2.4 持久化与 thread 隔离

- `SqliteSaver`，路径 `LANGGRAPH_CHECKPOINT_PATH`（默认 `data/checkpoints.sqlite`），目录不存在时自动 `mkdir`；`.gitignore` 已覆盖 `checkpoints.sqlite` / `data/*.sqlite`。
- 直接用 `sqlite3.connect(path, check_same_thread=False)` 构造 saver，不用 `from_conn_string` 的上下文管理器——后者绑定 `with` 生命周期，在跨 HTTP 请求复用时连接会被关掉。
- 进程内单例（`get_checkpointer()`），因为跨请求要复用同一连接；单测用 `MemorySaver`（`build_checkpointer(..., in_memory=True)` 或 `LANGGRAPH_CHECKPOINT_BACKEND=memory`）。
- 会话隔离靠 LangGraph 的 `config={"configurable":{"thread_id": ...}}`；`thread_id` 缺省由服务层生成 `thread-<12hex>`，请求体可指定以便幂等重放。

### 2.5 会话视图与"下一步"

`GET /match/sessions/{thread_id}` 不直接吐 LangGraph 内部结构，而是映射成稳定契约（`session.schema.json`）：

| 内部信号 | 对外 status |
| --- | --- |
| `state.next` 含 `human_review` | `AWAITING_REVIEW` |
| `state.next` 为空且草稿 `FINALIZED` | `FINALIZED` |
| `state.next` 为空且草稿 `NEEDS_MANUAL_CHECK` / `retry_exhausted` | `NEEDS_MANUAL_CHECK` |

`POST /match/review/{thread_id}` 先校验"确实暂停在 `human_review`"，否则 409 `SESSION_NOT_PAUSED`（防止对已完成会话重复提交、或对未开始会话提交）；`thread_id` 不存在 404 `SESSION_NOT_FOUND`。

### 2.6 契约先行

新增两份契约（写代码之前落盘）：

| 契约 | 覆盖 |
| --- | --- |
| `docs/contracts/session.schema.json` | 会话视图 + 草稿报告（`draft` 内联 `$defs`，每条 verdict 的 evidence 直接 `$ref` 证据契约） |
| `docs/contracts/review_request.schema.json` | `decision` 枚举 + `re_evaluate` 必须带非空 `feedback`（`if/then`） |

语义约束（schema 表达不了的）写进本 ADR，并由 `scripts/validate_contracts.py` [8/8] 段与单测双保险：MET/PARTIALLY_MET 至少一条 `verified=true`；草稿 `stats` 可复算；`thread_id` / `job_id` 与包裹层一致。

### 2.7 错误码

| 错误码 | HTTP | 场景 |
| --- | --- | --- |
| `SESSION_NOT_FOUND` | 404 | thread_id 无 checkpoint |
| `SESSION_NOT_PAUSED` | 409 | 会话不处于 `AWAITING_REVIEW` 却提交 review |
| `AGENT_INPUT_INVALID` | 422 | 图输入缺 `job` / `recall`，或 recall 结构非法 |
| `AGENT_RUN_FAILED` | 500 | 图执行期未预期异常（含递归上限） |
| 其余复用 | — | `BAD_REQUEST` / `CONTRACT_VALIDATION_FAILED` / `LLM_ALL_BACKENDS_FAILED` |

## 3. 备选方案与否决理由

| 方案 | 否决理由 |
| --- | --- |
| 图内调 `RecallService`（recall 节点真检索） | 节点持 Qdrant 客户端，违反"图内禁止访问 Qdrant"；且 analyze 与 recall 两次触库难保一致 |
| 用 `interrupt()` 动态中断替代 `interrupt_before` | 动态中断要求节点内先执行再挂起，中断点会落到 `human_review` 节点内部、草稿之后；`interrupt_before` 语义更贴合"节点执行前停"，且恢复路径更短（`update_state` + `invoke(None)`） |
| 把报告写进 `reports` 表再等人审 | P3 明确"报告落库"属 P4；P3 的持久化载体是 checkpoint |
| 用 `RetryPolicy` 重试 evaluate | LangGraph 的节点重试会把异常抛给图，拿不到"错误原因回灌提示词"的能力；节点内重试才能做到"带上次错误让模型自修" |
| 让 LLM 一次判全部候选人 | 单次输出过大、任一候选人出错就连坐整批；逐候选人重试与降级粒度更细 |

## 4. 测试策略

- 单测：`MemorySaver` + `MockLLM`（`MOCK_LLM=true`），零 token。覆盖正常流转、中断→恢复 approve、re_evaluate 到 `max_retries` 终止、证据缺失降级、schema 非法重试、会话隔离、recall 节点不触库、三个接口 200/404/409/422。
- 集成：`RUN_LANGGRAPH_INTEGRATION=1` 才跑，验证 `SqliteSaver` 落盘 `data/checkpoints.sqlite`、`data/` 自动创建、断开重连后 `get_state` 仍能读到会话。

## 5. DoD 对应

| DoD | 落点 |
| --- | --- |
| 1. MatchGraphState 完整、图可编译 | `app/agent/state.py`、`app/agent/graph.py`、`tests/test_agent_graph.py` |
| 2. 全链路 + approve / re_evaluate / max_retries 终止 | `app/agent/nodes.py`、`tests/test_agent_flow.py` |
| 3. SqliteSaver + thread_id 跨请求恢复 | `app/agent/checkpointer.py`、`app/agent/service.py`、`tests/integration/test_langgraph_sqlite.py` |
| 4. 证据强制 / 重试 / 降级不编造 | `app/agent/evaluate.py`、`tests/test_agent_evaluate.py` |
| 5. 三接口 + OpenAPI | `app/api/routes.py`、`docs/api.md` |
| 6. 单测全绿 + 契约/ADR 同步 | `docs/contracts/*`、本 ADR、`scripts/validate_contracts.py` |
| 7. 不做 P4 评分/黄金集 | 本 ADR §1、`docs/progress.md` 边界声明 |
