# agent-talent-match

> **一句话定位**：基于 **Agent + RRF 多路召回 + LLM 精判 + 人工审批** 的人才匹配系统 —— 每一分都能落回简历原文的一句话。

招聘场景里，"AI 给简历打分"最容易被质疑的不是分数高低，而是**凭什么**。这个项目把匹配拆成可审计的四步：
结构化契约 → 多路向量召回 → 逐条要求判定（每条结论必须带原文证据并回查）→ 人工审批定稿。
宁可输出"证据不足（UNKNOWN）"，也不给一个没有出处的结论。

[核心亮点](#核心亮点) · [技术栈](#技术栈) · [架构](#系统架构) · [启动](#完整启动顺序) · [演示](#快速上手演示流程) · [评测](#评测效果与当前局限) · [Roadmap](#后续-roadmap) · [目录说明](docs/structure.md) · [演示指引](docs/demo.md)

---

## 核心亮点

**1. LangGraph 有状态 HITL：审批不是一个弹窗，而是图里的一个节点**

召回 → 逐条判定 → 汇总草稿 → **`interrupt_before(human_review)`** → approve 定稿 / re_evaluate 带反馈重评。
状态落在 SQLite checkpointer，跨 HTTP 请求可恢复；重评次数上限 2 次，防死循环；LLM 输出不合格时降级为
`UNKNOWN` 并标记 `needs_manual_check`，而不是硬编一个结论。

**2. 可解释证据链打分：MET 必须携带 `verified=true` 的原文引用**

每条判定绑定 `chunk_id + quote + start_offset + end_offset`，程序按 `chunk_text[start:end] == quote` 做
**精确回查**（`exact-match-v1`）。分数用 `weighted_average_v1` 复算：MET=1.0 / PARTIALLY_MET=0.5 / UNMET=0.0，
**UNKNOWN 不进分母**，缺证据直接降级并打风险标记。报告里的每一分都能追溯到一句原文。

**3. Qdrant 多向量空间：一路召回容易漏，四路召回可解释**

候选人有 5 路命名向量（`skill / capability / experience / project / summary`），岗位有 4 路
（`skill / capability / responsibility / summary`），1024 维 cosine。每路独立检索、保留原始相似度与通道内排名，
再按 **RRF** 融合排序。硬过滤（城市 / 年限 / 学历 / 必备技能）**100% 下推到 Qdrant Filter 层**，
代码里有断言禁止退化成 Python 后过滤。

**4. 端到端评测基线：不只看"召回率"，还看"证据是否站得住"**

`scripts/run_evaluation.py` 产出 Recall@k / Precision@k / F1（macro + micro）；
`scripts/live_metrics.py` 汇总精判降级率（UNKNOWN 占比）、缺证据条目占比、**证据命中率**、人工复核比例与分数分布。
所有指标可离线复算，JSON 产物归档，便于版本间回归。

**5. Streamlit 演示面板：六个页面走完整条链路**

首页链路自检 → 简历上传 → JD 录入与召回 → 候选人列表 → 报告与审批 → 评测面板。
纯展示层，所有业务动作都打既有 FastAPI 接口；`AppTest` 可无浏览器回归，`scripts/web_smoke.py` 一条命令跑通全链路。

---

## 技术栈

| 层 | 选型 | 用途 |
| --- | --- | --- |
| API | **FastAPI** + Uvicorn | 简历/JD 摄取、召回、精判会话、审批、报告查询 |
| 向量库 | **Qdrant**（1.20.x，REST 6333） | 5 路候选人向量 / 4 路岗位向量 / 原文 chunk；Filter 层下推硬过滤 |
| 编排 | **LangGraph**（1.x） | 有状态精判图：recall → evaluate → aggregate_draft → human_review → finalize |
| 状态 | **SQLite Checkpoint**（`SqliteSaver`） | 会话跨请求恢复；`thread_id` 隔离 |
| Embedding | **Ollama + BGE-M3**（1024 维） | 本地推理，`/v1/embeddings` OpenAI 兼容端点 |
| LLM | **DeepSeek Flash**（`deepseek-flash`） | 结构化 JSON 输出；降级链 `llm-env → qwen3-flash → seed-2.0-lite → deepseek-flash` |
| 报告存储 | **SQLite**（业务库，与 checkpoint 分文件） | `match_reports` 表，只读查询，UPSERT 幂等 |
| 演示前端 | **Streamlit**（1.68） | 单页六视图，纯展示与编排 |
| 契约 | **JSON Schema 2020-12** + `jsonschema` | 摄取/召回/会话/报告四层校验，失败即 422 |
| 测试 | **pytest**（258 passed / 4 skipped） | 默认全 Mock，不烧 token |

---

## 系统架构

**文字描述（数据流）**

```
Streamlit (8502)
   │  HTTP：只调用既有接口
   ▼
FastAPI (8080) ── 路由薄层 ──▶ IngestPipeline / RecallService / MatchAgentService / ReportService
   │
   ├─▶ Qdrant (6333)
   │     ├─ candidates_v1：5 路命名向量 + payload（city / years / degrees / skill_names）
   │     ├─ jobs_v1      ：4 路命名向量 + hard_filters
   │     └─ chunks_v1    ：原文分块，证据回查的唯一来源
   │
   ├─▶ Embedding：Ollama BGE-M3（1024 维）
   ├─▶ LLM：llm-env → qwen3-flash → seed-2.0-lite → deepseek-flash（OpenAI 兼容，逐级降级）
   │
   ├─▶ LangGraph 状态机
   │     recall → evaluate（逐条判定 + 证据回查，失败重试≤2）→ aggregate_draft
   │        → interrupt_before(human_review) → approve / re_evaluate(≤2) → finalize
   │     状态：data/checkpoints.sqlite（可跨请求恢复）
   │
   └─▶ 业务库：data/app.sqlite → match_reports（weighted_average_v1 分数 + 分项证据）

离线：eval/golden_set.live.json ──▶ run_evaluation.py --live ──▶ eval/reports/eval_*.json
                                       └─ live_metrics.py ──▶ live_metrics_*.json
```

**架构图占位**

<!-- 在此插入 Mermaid 架构图（替换下面这段注释即可）：

```mermaid
flowchart LR
  U[Streamlit Demo] -->|HTTP| A[FastAPI]
  A --> Q[(Qdrant: candidates/jobs/chunks)]
  A --> E[Ollama BGE-M3]
  A --> L[LLM 降级链]
  A --> G[LangGraph HITL]
  G --> C[(SQLite Checkpoint)]
  A --> R[(match_reports)]
```

-->

> 设计口径与取舍见 [`docs/adr/`](docs/adr)：多粒度命名向量、证据链与降级、摄取管线、RRF、LangGraph HITL、报告打分、真实链路验证。

---

## 前置依赖

| 依赖 | 版本 / 形态 | 检查命令 |
| --- | --- | --- |
| **Python** | 3.11+（本机实测 3.15） | `python --version` |
| **Ollama** | **≥ 0.3.6**（必须支持 `/v1/embeddings`），并已拉取 `bge-m3` | `ollama --version`、`ollama list` |
| **Qdrant** | 1.12+（本机实测 1.20.3），任选其一：Windows 独立 exe（推荐，无需 Docker）/ `docker compose up -d` | `curl.exe -s http://127.0.0.1:6333/healthz` |
| **LLM Key** | DeepSeek（或其他 OpenAI 兼容端点） | 填 `.env` 后用首页「LLM 自检」验证 |

> 只想看界面？把 `.env` 里 `MOCK_LLM=true`、`MOCK_EMBEDDING=true`，只起 Qdrant 即可走通全流程（判定是固定 Mock 输出，不代表真实质量）。

---

## 完整启动顺序

四步，顺序不能换（后一步依赖前一步的端口）。

### 1️⃣ Ollama（Embedding，11434）

```powershell
ollama serve                     # 常驻；已开机自启可跳过
ollama pull bge-m3               # 约 1.2GB
# 自检：必须返回 1024 维（PowerShell 5.1 里 curl 是别名，要用 curl.exe）
curl.exe -s http://127.0.0.1:11434/v1/embeddings `
  -H "Content-Type: application/json" `
  -d '{"model":"bge-m3","input":["链路自检"]}'
```

### 2️⃣ Qdrant（向量库，6333）

```powershell
# 方式 A：Windows 独立 exe（无需 Docker；数据落在该目录 storage/）
C:\Users\qianzhou\qdrant\qdrant.exe

# 方式 B：Docker
docker compose up -d

# 建集合 + payload 索引（幂等，可反复执行）
.\.venv\Scripts\python.exe scripts\init_qdrant.py
```

### 3️⃣ FastAPI（后端，8080）

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
#   必填：LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
#        EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1、EMBEDDING_API_KEY=ollama
#        QDRANT_URL=http://127.0.0.1:6333
#   真实模式：MOCK_LLM=false、MOCK_EMBEDDING=false

.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080
# 自检：http://127.0.0.1:8080/healthz 应返回 mock_llm=false / mock_embedding=false
```

### 4️⃣ Streamlit（演示面板，8502）

```powershell
.\run_web.ps1                    # 推荐：自动定位项目根、自动挑空闲端口、自动开浏览器
# 或手动等价命令（必须在项目根执行）
$env:PYTHONPATH = "$PWD"
.\.venv\Scripts\python.exe -m streamlit run app/web/app.py --server.port 8502
# 打开 http://127.0.0.1:8502
```

> **两个坑**：目录名里的连字符是非断字连字符 `‑`（U+2011），手输成普通 `-` 会找不到路径，
> PowerShell 的 `cd` 失败后不会中断后续命令，表现为"命令跑完但页面空白"——这也是 `run_web.ps1`
> 存在的理由。另外 `app/`、`app/web/` 下必须各有一个 `__init__.py`（仓库已自带），否则
> `import app.web` 会失败。

首页三张状态卡（FastAPI / Qdrant / Ollama）全绿即可开始演示；不全绿时按页面提示排查。

---

## 快速上手演示流程

**样例数据**：`samples/live/` 下已备 1 份 JD（`job-backend-0001.json`）与 3 份中文简历
（`resume-cn-strong/medium/weak.pdf`，分别对应"强 / 中 / 弱"匹配）。详细复现步骤见 [`docs/demo.md`](docs/demo.md)。

| 步骤 | 在页面上做 | 背后发生了什么 |
| --- | --- | --- |
| ① 上传简历 | 「简历上传」选 `resume-cn-strong.pdf` → 解析并入库 | PDF 抽文本 → LLM 结构化 → 切 chunk → 5 路 embedding → 写 `candidates_v1` / `chunks_v1` |
| ② 录入 JD | 「JD 录入与召回」默认已填中文 JD → ①解析 → ②入库 | LLM 抽出 requirements 与 `hard_filters`，写 `jobs_v1` |
| ③ 召回 | ③召回候选 | 4 路向量独立检索 → Qdrant Filter 下推硬过滤 → RRF 融合 → 返回候选与片段 |
| ④ 精判 | ④召回 + 精判 | LangGraph 逐条判定 + 证据回查，挂在 `human_review` 前 |
| ⑤ 人工审批 | 「报告与审批」看判定与引用 → 通过并定稿 | approve 后按 `weighted_average_v1` 落 `match_reports`，生成可解释报告 |
| ⑥ 查看评测指标 | 「评测面板」看既有产物，或勾选确认后触发 live 评测 | `run_evaluation.py --live` + `live_metrics.py`，展示 R/P/F1 与降级率、证据命中率 |

命令行等价路径（不打开浏览器）：

```powershell
.\.venv\Scripts\python.exe scripts\web_smoke.py        # 上传→入库→召回→精判→审批→查报告
```

---

## 评测效果与当前局限

**真实链路实跑结果**（1 个岗位 × 3 份中文简历，k=10；详见 [`docs/progress.md`](docs/progress.md) §P4.5）

| 指标 | 数值 | 说明 |
| --- | --- | --- |
| Recall@10 | **1.0000** | 正例候选人被召回 |
| Precision@10 | **0.5000** | 多召 1 个边界样本（TP=1 / FP=1 / FN=0） |
| F1 | **0.6667** | macro 与 micro 一致 |
| 精判降级率（UNKNOWN 占比） | **0.10** | 10 条判定中 1 条证据不足，未进分母 |
| 证据命中率 | **1.00（13/13）** | 所有引用均通过 `exact-match-v1` 回查 |
| 分数分布 | 100.0 `STRONG_MATCH` / 58.83 `WEAK_MATCH` | 平均 79.41，差值可逐条解释 |
| 工程校验 | `pytest` **258 passed / 4 skipped**；契约 **ERROR 0 / WARN 0** | 默认全 Mock，评测/集成需显式开关 |

**当前局限（如实写）**

- **CPU embedding 慢**：BGE-M3 纯 CPU 推理，3 份简历入库约 2–3 分钟；批量场景必须上 GPU 或远端 embedding 服务。
- **无鉴权 / 无多租户**：演示定位，接口裸奔，不适合直接对外。
- **同步阻塞**：精判与 live 评测是同步请求（单个候选人 5–15s），没有任务队列，前端只能转圈等待。
- **黄金集规模小**：真实评测只有 1 条 query（`eval/golden_set.live.json`），指标方差大，扩到 ≥100 条才有统计意义。
- **中文硬过滤依赖精确城市名**：`basic.city` 必须与 `hard_filters.cities` 完全一致（英文简历 "Hangzhou, China" 会被过滤），跨语言归一化未做。
- **简历 `claims` 不带证据**：解析阶段证据为空数组，证据全部由精判阶段按 chunk 回查生成，claim 层信息较薄。

---

## 后续 roadmap

直接引用 [`docs/backlog.md`](docs/backlog.md) 的未完成条目（按优先级）：

| 编号 | 事项 | 优先级 | 备注 |
| --- | --- | --- | --- |
| P4-05 | CI：lint + pytest + 契约校验 + Qdrant 集成测试 | P1 | 目前靠本地脚本，缺流水线 |
| P1-08 / P4-06 | 黄金集扩到 ≥100 条 query，`--live` 常态化回归 | P1 | 当前仅 1 条真实 query |
| P2-06 | 抽样 50 份报告人工核对幻觉率 | P1 | 目标：无证据结论为 0 |
| P3-05 | 基础鉴权与限流 | P2 | 对外试用前必做 |
| P5-10 | 批量评分异步化（任务队列 + 前端轮询） | P3 | 解决同步阻塞 |
| P5-11 | 报告导出（PDF / 分享链接） | P3 | 当前仅 JSON 下载 |
| P4-01 / P4-02 | 指标看板完善 + badcase 回流与回归集扩充 | P2 | P5 面板已覆盖部分展示 |
| P4-03 | embedding 缓存与批量写入优化 | P2 | CPU 场景收益明显 |
| P4-04 | 契约版本迁移方案（`*_v1` → `*_v2` 双写） | P2 | 为后续字段演进留口 |
| P1-10 | "后过滤 vs 下推过滤"召回率对比实验 | P2 | 结论回写 ADR-0001 |
| P3-07 / P3-08 / P3-09 | `thread_id` 复用守卫、`recall_summary` 字段更名、SqliteSaver 并发评估 | P3 | 技术债清理 |
| P4-07 / P4-08 | 报告列表独立 schema、报告作废 / 撤回 | P3 | 依赖业务确认 |
| P5-09 | 登录 / 多租户 / 权限 | P3 | 上生产再评估 |

**明确不做**：扫描件 OCR、"一键拒信"、任何年龄/性别/婚育/籍贯等敏感属性推断与打分。

---

## 许可证

本项目采用 **MIT License**，详见 [`LICENSE`](LICENSE)。
