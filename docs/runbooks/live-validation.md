# 真实链路验证 Runbook（P4 之后）

> 目标：在本地 Windows 上用真实 Qdrant + 真实 Embedding + 真实 LLM 跑通
> 写入 → 召回 → 精判 HITL → approve 落库 → live 评测，并留存指标小结。
> 与单测的分工：单测永远 Mock；本文所有步骤都**不会**被 pytest 自动触发。

## 0. 前置准备清单

| 项 | 怎么确认 | 期望 |
| --- | --- | --- |
| Python 依赖 | `.\.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.org/simple` | 无报错 |
| Qdrant 进程 | 浏览器打开 `http://127.0.0.1:6333/dashboard` | 页面可打开，`/healthz` 返回 `title` |
| 集合与索引 | `python scripts\init_qdrant.py` | 三个集合 `[OK]`，`points=0`（首次） |
| `.env` | `Get-Content .env` | `MOCK_LLM=false`、`MOCK_EMBEDDING=false`，`LLM_*`、`EMBEDDING_BASE_URL` 已填 |
| Ollama（bge-m3） | `ollama list` / `Invoke-RestMethod http://127.0.0.1:11434/api/tags` | 有 `bge-m3:latest`，且 `v0.3.6+`（**0.1.x 跑 bge-m3 会 runner 崩溃 0xc0000409**） |
| 样例数据 | `python scripts\make_live_samples.py` + `pwsh scripts\make_cn_resumes.ps1` | `samples/live/` 下 1 个 job + 英文 PDF ×3 + 中文 PDF ×3 |

### 0.1 启动 Qdrant（Windows 独立 exe，不用 Docker）

```powershell
# 解压目录（仓库外，避免入库）
C:\Users\qianzhou\qdrant\

# 前台启动（数据落在 C:\Users\qianzhou\qdrant\storage）
cd C:\Users\qianzhou\qdrant
.\qdrant.exe

# 或后台启动
Start-Process -FilePath "C:\Users\qianzhou\qdrant\qdrant.exe" -WorkingDirectory "C:\Users\qianzhou\qdrant" -WindowStyle Hidden
```

健康检查：`Invoke-RestMethod http://127.0.0.1:6333/healthz`。

### 0.2 初始化集合

```powershell
cd C:\Users\qianzhou\Desktop\atm
.\.venv\Scripts\python.exe scripts\init_qdrant.py
```

集合/向量/索引全部取自 `app/config.py` + `app/ingest/vectors.py`，脚本里没有第二份定义：

- `candidates_v1`：`skill_vec / capability_vec / experience_vec / summary_vec`
- `jobs_v1`：`skill_vec / capability_vec / responsibility_vec / summary_vec`
- `chunks_v1`：`chunk_vec`
- 全部 1024 维 `COSINE` + HNSW(m=16, ef_construct=200)
- payload 索引：`basic.city`、`basic.years_experience`、`education_degrees`、`skill_names`、chunks 的 `doc_id`

### 0.3 `.env` 关键项

```ini
MOCK_LLM=false
MOCK_EMBEDDING=false
LLM_BASE_URL=https://<OpenAI兼容端点>/v1
LLM_API_KEY=<key>
LLM_MODEL=<模型名>
EMBEDDING_BASE_URL=http://<bge-m3 端点>/v1
EMBEDDING_MODEL=bge-m3
QDRANT_URL=http://127.0.0.1:6333
RUN_EVALUATION=0        # 只有跑 live 评测那一次改成 1
```

`LLM_BASE_URL/LLM_API_KEY/LLM_MODEL` 是 P4 之后新增的**统一覆盖**：配置齐全时会作为
`llm-env` 后端插到降级链最前面，原来三套 `LLM_PRIMARY/SECONDARY/TERTIARY` 可以留空。

### 0.4 本地 Ollama（bge-m3）

```powershell
# 安装（v0.3.6 及以上；安装包约 300MB，装到 %LOCALAPPDATA%\Programs\Ollama）
Start-Process "C:\Users\qianzhou\ollama\OllamaSetup-0.3.6.exe" -ArgumentList "/VERYSILENT","/NORESTART" -Wait

# 拉模型（1.16GB）；慢的话可以手工把 blob 放进 %USERPROFILE%\.ollama\models\blobs\ 再写 manifest
ollama pull bge-m3
ollama list        # 应看到 bge-m3:latest 1.2 GB

# 自检：OpenAI 兼容端点必须返回 1024 维
$body = @{ model = "bge-m3"; input = @("杭州 Python 后端工程师") } | ConvertTo-Json
(Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:11434/v1/embeddings" `
  -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))).data[0].embedding.Count
```

`.env` 对应写法：`EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1`、`EMBEDDING_API_KEY=ollama`（随意）。
首次请求会加载模型，CPU 上单批 8 条约几秒到十几秒，属正常。

## 1. 启动 API

```powershell
cd C:\Users\qianzhou\Desktop\atm
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080
Invoke-RestMethod http://127.0.0.1:8080/healthz
```

## 2. 写入测试数据

```powershell
# 岗位（结构化 JSON，中文 UTF-8 直接入库）
python scripts\live_ingest.py --job samples\live\job-backend-0001.json

# 中文简历优先（hard filter 的 city 是中文 keyword，英文简历会因 "Hangzhou, China" 匹配不上被过滤）
python scripts\live_ingest.py --resume samples\live\resume-cn-strong.pdf
python scripts\live_ingest.py --resume samples\live\resume-cn-medium.pdf
python scripts\live_ingest.py --resume samples\live\resume-cn-weak.pdf

# 英文简历仅用于验证解析链路（city 形如 "Hangzhou, China"）
python scripts\live_ingest.py --resume samples\live\resume-strong.pdf
```

预期：`resume-cn-weak.pdf`（北京 / Java）被 hard filter 城市条件挡在召回之外，但仍会入库。
中文简历由 `scripts\make_cn_resumes.ps1` 生成（Word 导出，带中文字体）。

## 3. 真实召回自检

```powershell
python scripts\live_ingest.py --recall-job samples\live\job-backend-0001.json --k 10
```

预期：返回 2–3 个中文候选人（strong 排第一），每位带 `vectors_matched`（4 路）、`vector_scores`、`chunks` 原文引用。若返回 0，
先确认 `init_qdrant.py` 的 `points` 是否 > 0。

## 4. 真实精判 + HITL

`/match/analyze/{job_id}` **必须带请求体**（图内不查库，岗位素材随请求给）：

```powershell
$job = Get-Content samples\live\job-backend-0001.json -Raw -Encoding utf8 | ConvertFrom-Json
$body = @{ job = $job } | ConvertTo-Json -Depth 20
$r = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/match/analyze/job-live-0001" `
  -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
$r.status          # AWAITING_REVIEW
$tid = $r.thread_id

# 会话视图：草稿 + 每个候选人的 requirement_verdicts / evidence
Invoke-RestMethod "http://127.0.0.1:8080/match/sessions/$tid" | ConvertTo-Json -Depth 8
```

## 5. 人工审批 → 正式报告落库

`/match/review` 的请求体是 `{"decision": "approve" | "re_evaluate", "feedback": "..."}`（**没有** `action` 字段）：

```powershell
$rv = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/match/review/$tid" `
  -ContentType "application/json" -Body '{"decision":"approve"}'
$rv.status         # FINALIZED；若存在 UNKNOWN 降级候选人则为 NEEDS_MANUAL_CHECK（同样已落库）

# report_id 从会话视图取（不写在 review 响应里）
$s = Invoke-RestMethod "http://127.0.0.1:8080/match/sessions/$tid"
$rid = $s.report_id

Invoke-RestMethod "http://127.0.0.1:8080/match/reports/$rid" | ConvertTo-Json -Depth 8
Invoke-RestMethod "http://127.0.0.1:8080/match/reports?job_id=job-live-0001" | ConvertTo-Json -Depth 6
```

对照实验：另起一个会话（`$body = @{ job = $job; thread_id = "<自定义 thread-xxxx>" }`）走
`{"decision":"re_evaluate","feedback":"..."}`，确认**不会**产生正式报告
（`/match/reports?job_id=...` 的 `count` 不增加；再查会话也没有 `report_id`）。

## 6. live 评测

```powershell
$env:RUN_EVALUATION = "1"
.\.venv\Scripts\python.exe scripts\run_evaluation.py --dataset eval\golden_set.live.json --live --k 10
Remove-Item Env:\RUN_EVALUATION
```

输出写入 `eval/reports/eval_*.json`（目录里 `*.json` 已被 gitignore）。指标口径见
`docs/adr/0007-live-validation.md` 与 `app/evaluation/metrics.py`。

> 说明：`--live` 会真的调用召回，所以黄金集里每条 record 必须带 `job` 对象；缺 `job` 的
> record 会被记 `notes` 跳过。样例集 `eval/golden_set.sample.json` 的 `job` 是骨架，
> 复制成新文件时记得补齐 `job.schema.json` 的必填项（`claims` 可为空数组，
> `meta.parser_version` / `meta.parsed_at` 必填），否则会被契约校验挡成 422。

## 7. 汇总指标（Mock vs 真实）

```powershell
python scripts\live_metrics.py --job-id job-live-0001
```

输出：分数分布（STRONG/MATCH/WEAK/NO_MATCH/INSUFFICIENT_EVIDENCE 与 MATCH/PARTIAL/LOW 粗档）、
精判降级率（UNKNOWN 占比）、缺证据条目占比、证据命中率（verified/evidences）、
人工复核比例，以及逐候选人明细；同时写 `eval/reports/live_metrics_*.json`。

小结模板（写进 `docs/progress.md` 或单独的验证小结）：

| 链路 | Recall@10 | Precision@10 | F1 | UNKNOWN 占比 | 证据命中率 | 分数分布 |
| --- | --- | --- | --- | --- | --- | --- |
| Mock（offline） | 见 `run_evaluation.py` 输出 | | | 不适用（Mock 判定确定） | 不适用 | 不适用 |
| 真实（Qdrant + 真实 LLM/Embedding） | 见 live 输出 | | | `live_metrics.py` | `live_metrics.py` | `live_metrics.py` |

### 7.1 2026-12-05 实跑记录（job-live-0001，3 份中文简历，k=10）

| 链路 | Recall@10 | Precision@10 | F1 | UNKNOWN 占比 | 证据命中率 | 分数分布 |
| --- | --- | --- | --- | --- | --- | --- |
| Mock（P4 联调，`*_mock_v1`） | 不适用（MockLLM 固定输出） | 不适用 | 不适用 | 1.00（全 UNKNOWN） | 不适用（无证据） | 0 分 / `INSUFFICIENT_EVIDENCE` ×3 |
| 真实（Ollama bge-m3 + Qdrant + DeepSeek） | 1.0000 | 0.5000 | 0.6667 | 0.10（1/10 条判定） | 1.00（13/13 `verified`） | 100.0 `STRONG_MATCH` / 58.83 `WEAK_MATCH`，`avg=79.41` |

产物：`rep-ace45d165ee4`、`eval/reports/eval_20261205T085245Z.json`、`eval/reports/live_metrics_20261205T085251Z.json`。

## 8. 常见故障对照

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `LLM_NOT_CONFIGURED` 500 | `.env` 里 `LLM_*` 与三套后端都空，且 `MOCK_LLM=false` | 填 `LLM_BASE_URL/API_KEY/MODEL` |
| `EMBEDDING_FAILED` 500/502 | `EMBEDDING_BASE_URL` 未填或端点不通 | 填地址；确认端点实现了 `/embeddings` |
| `EMBEDDING_DIM_MISMATCH` | 端点返回维度 ≠ 1024 | 换 bge-m3（1024 维）或对应 1024 维模型 |
| `QDRANT_UNAVAILABLE` 503 | Qdrant 没起 / 端口不对 | 起 `qdrant.exe`，核对 `QDRANT_URL` |
| 召回 0 条 | 集合为空 / 向量写入失败 | `python scripts\init_qdrant.py` 看 `points` |
| 简历解析出来是 `?` | `pdf_factory` 的 latin-1 文本层写不了中文 | 简历用英文，或换真实中文 PDF |
| `CONTRACT_VALIDATION_FAILED` 且 `claims.N.evidences: ... is not of type 'object'` | 真实 LLM 把 evidences 写成字符串数组 | 已在 `normalize_candidate` 兜底（丢弃字符串证据 + MET 降级 UNKNOWN）；若仍出现，检查 prompt 第 7 条是否被截断 |
| `run_evaluation.py --live` 报 `build_params() missing 'job_text'` | 旧版脚本未适配召回签名 | 已修（传 `job_text=None`） |
| 报告查询 404 | 只有 approve 才写正式报告 | 先 approve，再按 `report_id` 查 |
| `Get-Process -Id $pid` 报“无法覆盖变量 PID” | PowerShell `$PID` 是只读自动变量 | 换变量名（如 `$ap`） |
