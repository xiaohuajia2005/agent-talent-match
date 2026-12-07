# 目录结构说明

> 目标：让第一次打开仓库的人 10 分钟内知道「代码在哪、数据怎么流、改哪里不会踩契约」。
> 约定：**契约先行**（`docs/contracts/`）→ 业务实现（`app/`）→ 脚本/演示（`scripts/`、`app/web/`）。

## 顶层

```
agent-talent-match/
├── app/                 业务代码（FastAPI + LangGraph + 召回 + 报告）
├── docs/                ADR、契约、API、演示指引、进度与 backlog
├── scripts/             运维/演示脚本（建库、入库、评测、自检）
├── tests/               单元 + 集成测试（默认全 Mock）
├── samples/             样例数据（1 份 JD JSON + 3 份中文简历 PDF）
├── eval/                黄金集与评测产物（reports/*.json 不入库）
├── examples/            契约合法样例（被 test_contract_examples.py 引用）
├── data/                运行态 sqlite（checkpoint / 报告库，已 gitignore）
├── requirements.txt     运行时依赖（含 P5 Streamlit，注明仅演示）
├── requirements-dev.txt 测试依赖（pytest / httpx）
├── .env.example         环境变量模板（严禁写真实 Key）
├── docker-compose.yml   可选：只用 Docker 起 Qdrant
├── pytest.ini           测试路径与 integration marker
└── README.md            项目总览与启动/演示入口
```

## app/：业务代码

```
app/
├── main.py              FastAPI 实例、路由挂载、AppError → HTTP 错误码映射
├── config.py            pydantic-settings 读取全部 .env（Settings）
├── contracts.py         加载/校验 JSON Schema（candidate/job/recall/session/report）
├── errors.py            ErrorCode 枚举 + AppError（统一错误体 {"error": {...}}）
│
├── api/routes.py        所有 HTTP 路由（薄层，业务在 service）
├── clients/             外部模型客户端
│   ├── llm.py           OpenAI 兼容客户端 + 降级链（llm-env → qwen3-flash → seed-2.0-lite → deepseek-flash）
│   └── embedding.py     bge-m3（1024 维硬校验）+ 批量
│
├── ingest/              摄取管线（简历 / JD → Qdrant）
│   ├── pdf.py           PDF 文本抽取（<50 字符判扫描件）
│   ├── parser.py        简历 LLM 解析 + normalize（契约兜底）
│   ├── jd_parser.py     JD LLM 解析 + hard_filters 推导
│   ├── chunker.py       字符近似切块（500/50 重叠，版本号入 payload）
│   ├── vectors.py       5 路候选人 / 4 路岗位向量拼装
│   ├── qdrant_store.py  points 写入、payload 索引、Filter 下推构造
│   ├── evidence.py      证据回查（范围 → 长度 → 精确匹配）
│   └── pipeline.py      对外统一入口：parse/ingest resume & job
│
├── match/recall.py      多路命名向量检索 + RRF 融合（无 Python 后过滤）
│
├── agent/               LangGraph 有状态精判 + HITL
│   ├── graph.py         图定义与 interrupt_before(human_review)
│   ├── nodes.py         节点实现（recall/evaluate/aggregate/finalize）
│   ├── evaluate.py      逐条判定 + 证据回查 + 重试/降级
│   ├── models.py        LLM 输出 Pydantic 模型
│   ├── prompts.py       判定提示词（含证据要求）
│   ├── state.py         图状态 TypedDict
│   ├── checkpointer.py  SqliteSaver 装配
│   └── service.py       start / get_session / submit_review（HTTP 会话层）
│
├── report/              P4 正式报告
│   ├── scoring.py       weighted_average_v1 纯函数（分项 points、覆盖率、风险标记）
│   ├── store.py         match_reports 表（UPSERT 幂等、list_all）
│   └── service.py       publish / get / list_by_job / report_id_for_thread
│
├── evaluation/          评测指标
│   ├── metrics.py       Recall@k / Precision@k / F1（macro/micro）
│   └── report_metrics.py  报告质量：UNKNOWN 占比、缺证据占比、证据命中率
│
└── web/                 P5 Streamlit 演示层（纯展示，不写业务）
    ├── app.py           入口：侧边栏导航 + 全局异常兜底
    ├── config.py        WebConfig（API/Qdrant/Ollama 地址、超时、eval 目录）
    ├── api_client.py    纯 HTTP 客户端 + 错误码→中文提示（可单测）
    ├── display.py       展示纯函数（表格行、文案、评测产物读取）
    └── views/           6 个页面：home / resume / jd / candidates / report / evaluation
```

## docs/：文档与契约

| 路径 | 作用 | 什么时候看 |
| --- | --- | --- |
| `docs/contracts/*.schema.json` | **唯一事实来源**：candidate / job / evidence / recall / session / report | 改字段前必看；改完跑 `validate_contracts.py` |
| `docs/adr/0001‑0007` | 关键技术决策与取舍（多粒度向量 / 证据链 / 摄取 / RRF / LangGraph HITL / 打分 / 真实链路） | 理解"为什么这么做" |
| `docs/api.md` | 接口清单、请求/响应、错误码 | 接前端或写脚本 |
| `docs/demo.md` | 真实链路复现指引（样例、命令、期望输出、FAQ） | 第一次跑演示 |
| `docs/progress.md` | 分阶段验收记录（含 P4.5 真实数字、P5 验收） | 想知道"做到什么程度" |
| `docs/backlog.md` | 任务池与优先级（P0~P5，含未完成项） | 挑下一个任务 |
| `docs/roadmap.md`、`docs/references.md` | 阶段路线与参考链接 | 了解规划 |
| `docs/runbooks/live-validation.md` | 真实链路 Runbook（含 Ollama/Qdrant 踩坑） | 环境排障 |

## scripts/：脚本

| 脚本 | 用途 | 是否消耗真实 LLM/Embedding |
| --- | --- | --- |
| `validate_contracts.py` | 契约 + 样例 + 业务语义校验（CI 必跑） | 否 |
| `init_qdrant.py` | 幂等建 3 个集合 + payload 索引 | 否 |
| `live_ingest.py` | `--job` / `--resume` 入库，`--recall-job` 召回自检 | 是（读取 .env） |
| `make_live_samples.py` | 生成英文样例 JD/简历（历史用） | 否 |
| `make_cn_resumes.ps1` | Word COM 导出 3 份中文简历 PDF | 否 |
| `run_evaluation.py` | 离线/`--live` 评测 Recall/Precision/F1 | `--live` 时需要 `RUN_EVALUATION=1` |
| `live_metrics.py` | 汇总报告质量指标（降级率/证据命中率/分数分布） | 否（只读报告库） |
| `web_smoke.py` | P5 全链路自检（上传→精判→审批→查报告） | 是 |

## tests/：测试

```
tests/
├── conftest.py                 公共 fixture（Mock LLM / 临时 sqlite）
├── test_*.py                   单元测试（契约、解析、召回、RRF、打分、报告、Web 等）
├── integration/                需要真实 Qdrant 的集成测试（RUN_QDRANT_INTEGRATION=1 才跑）
└── utils/                      pdf_factory（构造 PDF）、fake_store、agent_fixtures
```

约定：**默认全 Mock、零网络**；只有显式开关（`RUN_QDRANT_INTEGRATION` / `RUN_EVALUATION`）才碰真实依赖。

## 一次请求怎么流

```
① 简历：POST /resumes/ingest
   api/routes → IngestPipeline.ingest_resume
     → pdf 抽文本 → LLM 结构化（parser）→ 契约校验 → chunker 切块
     → vectors 5 路 → embedding → qdrant_store 写 candidates_v1 / chunks_v1

② 召回：POST /match/recall
   routes → RecallService.build_params（job 或 job_text）
     → qdrant Filter 下推硬过滤 → 4 路独立检索 → merge_rrf → 附 chunks

③ 精判：POST /match/analyze/{job_id}
   routes → MatchAgentService.start → LangGraph
     recall → evaluate（LLM 逐条判定 + verify_evidence 回查，失败重试≤2）
     → aggregate_draft → interrupt_before(human_review) → 返回会话（AWAITING_REVIEW）

④ 审批：POST /match/review/{thread_id}
   approve → finalize → ReportService.publish（scoring 打分 + 契约校验 + 落 match_reports）
   re_evaluate + feedback → 回 evaluate（≤ MATCH_MAX_RETRIES）

⑤ 查询：GET /match/sessions/{id} / GET /match/reports/{report_id}
```

## 新人阅读顺序（约 30 分钟）

1. `README.md` 了解定位与启动；
2. `docs/adr/0001`、`0002`、`0004`、`0005` — 四个关键决策；
3. `docs/contracts/job.schema.json` + `candidate.schema.json` — 数据结构；
4. `app/match/recall.py` — 多路 + RRF（最能体现工程含量）；
5. `app/agent/graph.py` + `nodes.py` — HITL 状态机；
6. `app/report/scoring.py` — 可解释打分；
7. `app/web/views/report.py` — 这些能力在界面上长什么样。

## 修改边界（重要）

| 想改什么 | 允许的位置 | 禁止 |
| --- | --- | --- |
| 字段 / 结构 | `docs/contracts/*.schema.json` + `examples/`，并跑校验 | 只改代码不改 schema，或让代码兼容"脏数据" |
| 召回策略 | `app/match/recall.py`（须遵守硬过滤 100% 下推） | 在 Python 里做事后过滤 |
| 判定逻辑 | `app/agent/{prompts,evaluate}.py`（须保留证据回查与降级） | 输出无证据的 MET |
| 打分口径 | `app/report/scoring.py` + ADR-0006 | 改公式不更新 ADR 与测试 |
| 演示界面 | `app/web/**`（只调既有接口） | 在页面里重写业务逻辑 |
| 运维脚本 | `scripts/**` | 脚本里绕过契约直接写库 |
