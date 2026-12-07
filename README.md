# AI 人才匹配（agent-talent-match）

招聘场景的**可解释 AI 匹配系统**：简历与 JD 都先结构化成契约对象，用 Qdrant 多路命名向量召回 + RRF 融合找出候选，
再由 LLM 逐条判定岗位要求是否有原文证据支撑，最后经人工审批闸门（HITL）落一份**分数可复算、证据可追溯**的
MatchReport。

> 演示重点不是"AI 打个分"，而是**每一分都能落到一句原文**：MET 必须携带 `verified=true` 的证据，
> 证据要能在 chunk 原文里逐字匹配；UNKNOWN 不进分母，缺证据会被降级并标记。

## 能力矩阵

| 能力 | 实现 | 位置 |
| --- | --- | --- |
| 简历 / JD 结构化（契约先行） | LLM + JSON Schema 双校验，失败即 422 | `app/ingest/`、`docs/contracts/` |
| 多路召回 | 5 路候选人向量 / 4 路岗位向量，按通道保留相似度与排名 | `app/match/recall.py` |
| 融合排序 | RRF（k 可配），硬过滤**下推到 Qdrant Filter**，不做 Python 后过滤 | `app/match/`、ADR-0004 |
| 精判 | LangGraph 状态机：recall → evaluate → aggregate_draft → human_review | `app/agent/`、ADR-0005 |
| 证据回查 | 范围 → 长度 → 精确匹配，`exact-match-v1` | `app/evidence/`、ADR-0002 |
| 人工审批 | approve 定稿 / re_evaluate 带反馈重评（≤2 次） | `POST /match/review/{thread_id}` |
| 可解释报告 | `weighted_average_v1` 打分 + 分项 points + 风险标记，落独立 sqlite | `app/report/`、ADR-0006 |
| 评测 | Recall@k / P / F1 + 降级率 / 证据命中率 / 分数分布 | `scripts/run_evaluation.py`、`scripts/live_metrics.py` |
| 演示前端（P5） | Streamlit 单页，6 个页面，全部走既有接口 | `app/web/` |

## 架构

```
Streamlit (8501)  ──HTTP──▶  FastAPI (8080)  ──▶  LangGraph 状态机（sqlite checkpoint）
   app/web/                    app/api/               │
                                                      ├─▶ Qdrant (6333)：candidates_v1 / jobs_v1 / chunks_v1
                                                      ├─▶ LLM：llm-env → qwen3-flash → seed-2.0-lite → deepseek-flash
                                                      └─▶ Embedding：Ollama bge-m3（1024 维）
                                                            └─▶ 业务库 sqlite：match_reports
```

## 快速开始

```powershell
# 1. 依赖
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 配置（不提交到 git）
Copy-Item .env.example .env
#   必填：LLM_BASE_URL / LLM_API_KEY / LLM_MODEL、EMBEDDING_BASE_URL、QDRANT_URL
#   真实模式：MOCK_LLM=false、MOCK_EMBEDDING=false

# 3. 建集合（幂等）
.\.venv\Scripts\python.exe scripts\init_qdrant.py

# 4. 起后端
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

## P5 演示（给评审 / GitHub 展示用）

### 启动顺序（4 步，缺一步首页就会亮红）

| # | 组件 | 命令 | 说明 |
| --- | --- | --- | --- |
| 1 | Qdrant | `C:\Users\qianzhou\qdrant\qdrant.exe`（或你的安装路径） | 独立 exe，不用 Docker；数据在 `qdrant\storage` |
| 2 | Ollama | `ollama serve`，并确保 `ollama list` 有 `bge-m3` | 提供 `/v1/embeddings`，需 0.3.6+ |
| 3 | FastAPI | `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8080` | 真实模式：`MOCK_LLM=false`、`MOCK_EMBEDDING=false` |
| 4 | 前端 | `.\.venv\Scripts\python.exe -m streamlit run app/web/app.py --server.port 8501` | 打开 http://127.0.0.1:8501 |

> 首页会分别探测 FastAPI（`/healthz`）、Qdrant（集合与 points）、Ollama（`/api/tags`），
> 并提供两个**显式按钮**做真实自检：embedding 自检（1024 维）与 LLM 自检（一次极小 JD 解析）。
> 默认不自检 LLM，避免演示时无谓烧 token。

### 页面导览

| 页面 | 做什么 | 走哪个接口 |
| --- | --- | --- |
| 首页 | 项目简介 + 三链路状态卡片 + 两个自检按钮 | `/healthz`、Qdrant `/collections`、Ollama `/api/tags` |
| 简历上传 | 上传 PDF → 解析 + 多路向量化 + 分块入库 | `POST /resumes/ingest` |
| JD 录入与召回 | JD 解析 → 入库 → 召回（展示每路相似度 / RRF / 硬过滤）→ 精判 | `/jobs/parse`、`/jobs/ingest`、`/match/recall`、`/match/analyze/{job_id}` |
| 候选人列表 | 召回排序 + 判定分布 + 正式报告分数三表对齐 | `/match/sessions/{id}`、`/match/reports?job_id=` |
| 报告与审批 | 逐条判定 + 证据原文 → approve 定稿 / re_evaluate 打回 → 可解释报告 | `/match/review/{id}`、`/match/reports/{report_id}` |
| 评测面板 | 查看既有 `eval/reports/*.json`，或勾选确认后触发 live 评测 | 本地执行 `scripts/run_evaluation.py --live`、`scripts/live_metrics.py` |

### 演示动线（约 3 分钟）

1. 首页看三个绿灯（后端 / Qdrant / Ollama）。
2. 简历上传：用 `samples/live/resume-cn-strong.pdf`，拿到 `cand-*`。
3. JD 录入：默认已填一份中文 JD → ①解析 → ②入库 → ③召回 → ④召回+精判。
4. 报告与审批：看每个 `req-*` 的判定与证据引用 → 点"通过并定稿"。
5. 候选人列表 / 报告详情：看总分、覆盖率、证据命中、逐条贡献分。
6. 评测面板：直接看已有 `eval_20261205T085245Z.json`（Recall@10=1.0 / P=0.5 / F1=0.667）。

### 链路自检脚本（不依赖浏览器）

```powershell
# 需要 1~3 步已启动；会真实入库、精判、审批
.\.venv\Scripts\python.exe scripts\web_smoke.py
# 只跑到草稿，不提交审批
.\.venv\Scripts\python.exe scripts\web_smoke.py --no-approve
```

### 前端相关测试

```powershell
# 纯单测（打桩，不联网）：HTTP 客户端错误映射 + 展示层表格
.\.venv\Scripts\python.exe -m pytest tests\test_web_api_client.py tests\test_web_display.py -q

# 全量回归
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\validate_contracts.py
```

### 前端常见故障

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 首页"后端离线" | uvicorn 没起 / 端口不对 | 起 FastAPI；侧边栏改 API 地址 |
| Qdrant 红 | `qdrant.exe` 没起 | 起它；`scripts/init_qdrant.py` 建集合 |
| Ollama 红 / embedding 失败 | 没 serve 或没 pull bge-m3 | `ollama serve`、`ollama pull bge-m3`（0.3.6+） |
| 精判 422 `CONTRACT_VALIDATION_FAILED` | JD 缺公司名等必填，或简历文本层是乱码 | 补全 JD；换可提取文本的 PDF |
| 精判很慢 / 超时 | 真实 LLM 推理型模型 + CPU embedding | 提高 `ATM_WEB_TIMEOUT`，或减少"本次精判候选人数" |
| 报告 404 | 还没 approve | 先审批；或到"JD 页"重跑精判 |

## 接口

完整请求/响应与错误码见 [`docs/api.md`](docs/api.md)；契约原文在 [`docs/contracts/`](docs/contracts)。

```
POST /resumes/ingest          POST /match/analyze/{job_id}     GET  /match/reports/{report_id}
POST /resumes/parse           GET  /match/sessions/{thread_id}  GET  /match/reports?job_id=
POST /jobs/parse              POST /match/review/{thread_id}
POST /jobs/ingest             POST /match/recall
POST /evidence/verify         GET  /healthz
```

## 目录结构

```
app/
  api/         FastAPI 路由（薄层，业务在 service）
  ingest/      简历/JD 解析、切块、Qdrant 写入
  match/       召回（多路 + RRF + Filter 下推）
  agent/       LangGraph 精判状态机与 HITL
  evidence/    证据回查
  report/      打分、报告装配与持久化
  evaluation/  评测指标
  web/         P5 Streamlit 演示前端（api_client / display / views）
docs/          ADR、契约、API、进度与 backlog
scripts/       init_qdrant / live_ingest / run_evaluation / live_metrics / web_smoke
samples/       样例 job 与中文简历 PDF
eval/          黄金集与评测产物（eval/reports/*.json 不入库）
```

## 阶段与验收

P0 契约 → P1 检索底座 → P2 召回 → P3 精判 HITL → P4 报告与评测 → P4.5 真实链路 → **P5 演示前端**。
逐阶段验收记录见 [`docs/progress.md`](docs/progress.md)，真实链路数字见同文件「P4.5 实跑结果」。

当前基线：`pytest` **258 passed / 4 skipped**、`validate_contracts.py` **ERROR 0 / WARN 0**。

## 已知限制

- 单机演示：无鉴权、无多租户、无并发限流；sqlite 存储，不适合生产写入量。
- 黄金集只有 1 条真实 query，评测指标方差大；扩到 ≥100 条才有统计意义。
- 中文硬过滤依赖 `basic.city` 精确等于中文城市名，跨语言/别名归一化尚未实现。
- 简历解析阶段的 `claims` 不产出证据（证据由精判阶段按 chunk 回查），`claims` 本身信息较薄。
