# 演示指引（真实链路复现）

> 目标：从零复现一条**真实**链路 —— 上传简历 → 录入 JD → 多路召回 → LLM 精判 → 人工审批 → 落报告 → 跑评测。
> 全程使用 `samples/live/` 里的样例数据，不依赖外部数据集；预计 8–12 分钟（CPU embedding 占大头）。

## 0. 环境自检

四个组件各自先自检，再串起来：

```powershell
# 1) Ollama + 模型
ollama --version                      # 需 >= 0.3.6（低版本没有 /v1/embeddings）
ollama list                           # 应包含 bge-m3:latest

# 2) Qdrant
curl.exe -s http://127.0.0.1:6333/healthz    # healthz check passed

# 3) FastAPI
curl.exe -s http://127.0.0.1:8080/healthz    # mock_llm=false / mock_embedding=false

# 4) Streamlit（推荐用启动器，自动定位根目录/挑空闲端口）
.\run_web.ps1
start http://127.0.0.1:8502
```

任一项不通过，先看本文末尾「常见问题」，不要继续往下走。

## 1. 样例数据

| 文件 | 内容 | 预期角色 |
| --- | --- | --- |
| `samples/live/job-backend-0001.json` | 杭州·高级后端（AI 应用方向），5 条要求，硬过滤：杭州/上海/合肥、≥3 年、本科以上、Python | 岗位 |
| `samples/live/resume-cn-strong.pdf` | 杭州·6 年后端，Qdrant 多路召回 + RRF + LLM 结构化经验 | **强匹配**（预期接近满分） |
| `samples/live/resume-cn-medium.pdf` | 上海·3 年后端，Python + 业务系统，缺 LLM 证据 | 边界样本（弱匹配） |
| `samples/live/resume-cn-weak.pdf` | 北京·7 年 Java，技能面不匹配 | 应被城市/技能硬过滤淘汰 |
| `eval/golden_set.live.json` | 1 条 query，正例 = strong 候选人 | 评测黄金集 |
| `samples/live/*.pdf`、`*.json` | 可直接复用；PDF 不入库（`.gitignore` 排除） | — |

## 2. 建集合 + 写入数据

```powershell
Set-Location <项目根>   # 例如 C:\Users\qianzhou\Desktop\agent‑talent‑match（连字符是 U+2011，建议直接从 \run_web.ps1 所在目录打开终端）

# 2.1 集合、payload 索引（幂等）
.\.venv\Scripts\python.exe scripts\init_qdrant.py
# 期望：candidates_v1 / jobs_v1 / chunks_v1 三行 [OK]

# 2.2 岗位入库（真实 LLM 解析结构已在 JSON 里，直接写 Qdrant）
.\.venv\Scripts\python.exe scripts\live_ingest.py --job samples\live\job-backend-0001.json
# 期望：points_indexed=1、chunks_indexed=1

# 2.3 三份简历逐份入库（每份会调一次真实 LLM + 多路 embedding）
foreach ($f in "strong","medium","weak") {
  .\.venv\Scripts\python.exe scripts\live_ingest.py --resume "samples\live\resume-cn-$f.pdf"
}
```

期望的点数（`candidates_v1` 里 strong 有 profile + project 两个点）：

```powershell
foreach ($c in "candidates_v1","jobs_v1","chunks_v1") {
  (Invoke-RestMethod "http://127.0.0.1:6333/collections/$c").result.points_count
}
# candidates_v1=4  jobs_v1=1  chunks_v1=4
```

> 每份 PDF 入库 20–60s 属正常（CPU 推理）。若报 `CONTRACT_VALIDATION_FAILED`，优先检查 PDF 是否为扫描件（文本层为空）。

## 3. 召回自检（不消耗 LLM）

```powershell
.\.venv\Scripts\python.exe scripts\live_ingest.py --recall-job samples\live\job-backend-0001.json
```

期望输出：

```
[OK] 召回 2 个候选人（real embedding + Qdrant）
  - rank=1 cand-5cfeab0456 rrf=0.0656 vectors_matched=4 … summary_vec≈0.83
  - rank=2 cand-81c2ce4f93 rrf=0.0645 vectors_matched=4 … summary_vec≈0.72
```

要点：**只回 2 个**。北京 7 年 Java 的 `resume-cn-weak.pdf` 在城市硬过滤（杭州/上海/合肥）就被 Qdrant Filter 丢掉，
这正说明过滤发生在检索层，不是拿回来再删。

## 4. LLM 精判（挂在人工审批前）

```powershell
$job = Get-Content samples\live\job-backend-0001.json -Raw -Encoding utf8 | ConvertFrom-Json
$body = @{ job = $job; limit = 10; eval_top_n = 3 } | ConvertTo-Json -Depth 20 -Compress
$r = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/match/analyze/job-live-0001" `
      -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 600
$r.thread_id           # thread-xxxxxxxxxxxx
$r.status              # AWAITING_REVIEW
$r.draft.stats         # candidates / requirements / MET / PARTIALLY_MET / UNKNOWN / evidences / verified_evidences
```

期望（数字会随模型抖动 ±1 条）：

| 候选人 | 判定分布 | 证据 |
| --- | --- | --- |
| strong | MET 5 / UNKNOWN 0 | 8 条，全部 `verified=true` |
| medium | MET 1 / PARTIALLY_MET 3 / UNKNOWN 1 | 5 条，全部 `verified=true` |

查看草稿与证据引用（`requirement_verdicts[].evidences[].quote` 就是原文片段）：

```powershell
$s = Invoke-RestMethod "http://127.0.0.1:8080/match/sessions/$($r.thread_id)"
$s.draft.candidates | ForEach-Object {
  "$($_.candidate_id)  $($_.verdict_counts | ConvertTo-Json -Compress)"
}
```

## 5. 人工审批 → 正式报告

```powershell
# approve：定稿并落 match_reports
$review = '{"decision":"approve","feedback":"样例演示：证据核对无误"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/match/review/$($r.thread_id)" `
  -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($review)) | Out-Null

# report_id 只能从会话视图取（review 响应里没有）
$s = Invoke-RestMethod "http://127.0.0.1:8080/match/sessions/$($r.thread_id)"
$report = Invoke-RestMethod "http://127.0.0.1:8080/match/reports/$($s.report_id)"
$report.summary
```

期望：`best_score=100.0`（strong，`STRONG_MATCH`）、`average_score≈79.41`、medium `58.83 WEAK_MATCH`。

> 「不通过」怎么办？契约只有 `approve` / `re_evaluate` 两种决策：把 `decision` 换成 `re_evaluate`，
> 并带非空 `feedback`（例：`req-003 证据只覆盖调用侧`），图会回到 evaluate 重判，最多 2 次。

## 6. 评测（Recall / Precision / F1 + 质量指标）

```powershell
$env:RUN_EVALUATION = "1"
.\.venv\Scripts\python.exe scripts\run_evaluation.py --dataset eval\golden_set.live.json --live --k 10
Remove-Item Env:\RUN_EVALUATION

.\.venv\Scripts\python.exe scripts\live_metrics.py
```

期望：

```
macro : Recall@10=1.0000  Precision@10=0.5000  F1=0.6667
micro : TP=1 FP=1 FN=0    Recall=1.0000       Precision=0.5000  F1=0.6667

报告数=1 候选数=2 | avg=79.41 min=58.83 max=100.0
精判降级率(UNKNOWN)=0.1  缺证据条目占比=0.0  证据命中率=1.0  人工复核比例=0.0
```

产物写入 `eval/reports/eval_*.json` 与 `live_metrics_*.json`（已被 `.gitignore` 排除）。

## 7. Streamlit 页面动线（与上面 CLI 等价）

| 页面 | 操作 | 你应该看到 |
| --- | --- | --- |
| 首页 | 看三张状态卡 | FastAPI / Qdrant / Ollama 全绿 |
| 简历上传 | 选 `resume-cn-strong.pdf` → 解析并入库 | candidate_id、点数、chunk 数、文本长度 |
| JD 录入与召回 | ①解析 → ②入库 → ③召回 | 5 条要求、硬过滤说明、2 个候选 + 每路相似度 |
| 同上 | ④召回 + 精判 | 跳到报告页，状态"等待人工审批" |
| 报告与审批 | 展开候选人 → 看判定与 `✅ 已回查` 引用 → 通过并定稿 | 生成报告，显示总分 / 覆盖率 / 证据命中 |
| 候选人列表 | 回到列表 | 同一张表里对齐 RRF、判定分布、报告分数 |
| 评测面板 | 选 `eval_*.json` | R/P/F1 表 + 逐 query 明细 |

一条命令替代 2–7 步（不打开浏览器）：

```powershell
.\.venv\Scripts\python.exe scripts\web_smoke.py
# [结论] 全链路通过：thread_id=... report_id=...
```

## 8. 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `ollama` 无 `/v1/embeddings`（404） | Ollama < 0.3.6 | 升级到 0.3.6+ |
| Ollama 加载 bge-m3 崩（`0xc0000409`） | 老版本 runner 不兼容 | 升级 Ollama；或换远端 embedding |
| 召回只有 1 个候选 | 简历城市不是中文全称 | 硬过滤按 `basic.city` 精确匹配；把简历城市改成"杭州"等 |
| 精判 422 `basic.company: '' should be non-empty` | JD 没写公司名 | JD 文本里补「公司：xxx」 |
| `deepseek-flash` 返回空 content | 推理型模型 token 不足 | 项目未设 `max_tokens`，换非推理模型或加长上限 |
| 简历解析结果大量 `?` | PDF 文本层编码问题 | 用 Word/WPS 导出的中文 PDF；本仓 `make_cn_resumes.ps1` 可参考 |
| `QDRANT_UNAVAILABLE` 503 | Qdrant 没起 | 起 `qdrant.exe` 或 `docker compose up -d` |
| `EMBEDDING_DIM_MISMATCH` | 模型不是 1024 维 | 换回 bge-m3，或重建集合 |
| 报告 404 | 还没 approve | 先审批，再按 `report_id` 查 |
| 浏览器打开 8502 是**空白页**、顶部一直「Running...」 | 多半是启动命令没在项目根执行（目录名连字符是 U+2011，手输成 `-` 会让 `cd` 静默失败），或 `app/web` 目录遮蔽了 `app` 包 | 直接用 `.\run_web.ps1`；若手跑，确认终端提示符在项目根，且 `app/`、`app/web/` 下各有 `__init__.py`（仓库已自带）。已修复过 `'app' is not a package` 遮蔽 bug，见 `tests/test_web_entrypoint_import.py` |

## 9. 重置演示环境

```powershell
# 清空集合（保留空集合结构），再重新写入
.\.venv\Scripts\python.exe -c "from qdrant_client import QdrantClient; c=QdrantClient(url='http://127.0.0.1:6333'); [c.delete_collection(n) for n in ('candidates_v1','jobs_v1','chunks_v1')]"
.\.venv\Scripts\python.exe scripts\init_qdrant.py

# 清空会话与报告（checkpoint + 业务库）
Remove-Item data\checkpoints.sqlite, data\app.sqlite -ErrorAction SilentlyContinue
```

## 10. 适合截图 / 录屏的点位

| 场景 | 建议画面 | 说明 |
| --- | --- | --- |
| README 首图 | 首页三张绿色状态卡 | 一眼看出"真跑起来" |
| 召回可解释 | JD 页候选表（RRF + 每路相似度） | 展示多路召回与硬过滤 |
| 证据链 | 报告页某条 `MET` 下方的引用原文与 `✅ 已回查` | 项目最核心卖点 |
| 审批闸门 | approve 按钮前后状态（AWAITING_REVIEW → FINALIZED） | 展示 HITL |
| 可解释打分 | 报告分数表（100.0 / 58.83 + 覆盖率 + 证据命中） | 展示打分口径 |
| 评测基线 | 评测面板 R/P/F1 表 | 展示工程严谨度 |
| 架构讲解 | 终端 + 编辑器 + 浏览器三格同屏 | 适合 30s 短视频 |
