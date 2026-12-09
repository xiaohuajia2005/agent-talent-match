# agent-talent-match

<!-- CI 徽章用仓库相对路径（../../actions/...），不写死 owner/repo，徽章自动读取仓库默认分支（master/main 都适用） -->
[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

> 简历-JD 可解释匹配 Agent：招聘方看到的每个分数，都能落回简历原文的某一句。

**项目亮点**

- **多路向量召回**：FastAPI + Qdrant，候选人 5 路 / 岗位 4 路命名向量独立检索，RRF 融合，硬过滤 100% 下推 Filter 层。
- **有状态 Agent 与 HITL**：LangGraph 编排 `interrupt_before(human_review)` 人工审批闸门，SQLite checkpoint + `thread_id` 跨请求恢复。
- **可解释人才匹配**：每条判定绑定 `chunk_id` + 原文 `quote` + 起止偏移，程序回查原文不通过即不计分。
- **评测可审计**：报告带 `provenance` 溯源，live 模式前置检查失败即快速失败，离线黄金集基线可复算。
- **自带门禁**：JSON Schema 契约校验 + 408 passed / 4 skipped 单测 + 四个 GitHub Actions 门禁（契约 / 语法 / 单测 / 离线评测）。

## naive 单向量匹配的两个硬伤

- **技能被长文本稀释**：整份简历压成一个向量，技能、项目、年限混在一起算一个相似度。一个"6 年 Python 微服务"的人，可能因为简历写得长、段落杂而排在一位"关键词堆得多"的人后面。
- **LLM 黑箱打分不可解释**：把 JD 和简历丢给模型要一个总分，回来是一句结论，没有出处、无法复核，也解释不了为什么是 78 而不是 82。

## 这个项目不一样在哪

- **分粒度多向量召回**：候选人 5 路命名向量（skill / capability / experience / project / summary）、岗位 4 路（skill / capability / responsibility / summary），1024 维 cosine，各路独立检索后 **RRF** 融合；城市/年限/学历/必备技能的硬过滤 **100% 下推到 Qdrant Filter 层**。
- **LangGraph 有状态精判**：召回 → 逐条判定 → 汇总草稿 → `interrupt_before(human_review)` 中断 → approve 定稿 / 带反馈重评（≤2 次）；状态落 SQLite checkpoint，跨 HTTP 请求用 `thread_id` 恢复。
- **可解释证据链报告**：每条结论绑定 `chunk_id + quote + start_offset/end_offset`，程序按 `chunk_text[start:end] == quote` 精确回查；`verified=False` 不计分、打告警。

**为什么更可信**：宁可输出"证据不足（UNKNOWN）"，也不给一个没有出处的结论——分数可复算，证据可回查，定稿有人工闸门。
## 架构

```mermaid
flowchart TD
  A[简历 PDF / JD 文本] --> B[FastAPI<br/>解析 · 契约校验 · 路由]
  B --> C[(Qdrant<br/>5 路候选人 / 4 路岗位向量<br/>Filter 层硬过滤)]
  C --> D[RRF 融合召回<br/>candidates + chunks]
  D --> E[LangGraph 精判<br/>逐条 verdict + 原文 quote]
  E --> F{{human_review 人工闸门<br/>interrupt_before 中断}}
  F -->|approve 定稿| H[MatchReport<br/>evidence + verified + score_breakdown]
  F -->|re_evaluate ≤2 次| E
```

## 界面速览

下面 9 张是 P10 之后真实跑起来的界面（本地 Streamlit + 本机 API + 本机 Qdrant，数据为样例库里的脱敏样例）。原图在 `docs/screenshots/`，每张 9–48 KB。

**截图里不含任何口令**：登录页密码框留空，个人中心的三个密码框留空，账号管理页只截到「重置密码」按钮、不点、不展示生成的临时口令。

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/00-login.webp" alt="登录页"><br><sub><b>登录页</b>：账号 / 邀请码注册双 Tab；没登录时侧栏整块隐藏、业务页一行不执行；卡片底部固定一句「忘记密码？请联系系统管理员重置」</sub></td>
    <td width="50%"><img src="docs/screenshots/01-jobs.webp" alt="岗位管理列表"><br><sub><b>岗位管理（首页）</b>：整卡一段 HTML 的 flex 布局，岗位名 + 薪资 + 年限/学历 + 浅蓝技能标签；右侧「查看 JD 详情」在任何宽度下都是完整按钮</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/02-job-detail.webp" alt="岗位 JD 二级页"><br><sub><b>岗位 JD（二级页）</b>：顶部「← 返回岗位列表」，左侧 JD 原文、右侧岗位信息与「用这个 JD 开始匹配」</sub></td>
    <td width="50%"><img src="docs/screenshots/03-talent.webp" alt="人才库通讯录"><br><sub><b>人才库（通讯录）</b>：姓氏首字母分组 + 全宽浅灰大字母标题，右边缘悬浮字母索引（L / W / Z），点字母平滑滚动；卡片含方形渐变头像、投递岗位、匹配度进度条与大字 LLM 评分</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/04-talent-detail.webp" alt="人才详情"><br><sub><b>人才详情</b>：LLM 逐条判定与原文证据（chunk + 偏移，可回查）、人工备注、简历原件在线预览（PDF 存业务库/对象存储）</sub></td>
    <td width="50%"><img src="docs/screenshots/05-match.webp" alt="匹配中心"><br><sub><b>匹配中心</b>：执行匹配 / 候选结果 / 报告审批三段收在一个入口，顶部横向切换</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/06-settings.webp" alt="评测与设置"><br><sub><b>评测与设置（末页）</b>：离线评测指标、链路状态、向量集合与技术栈统一收在这里；没产物的指标显式标「数据未接入」</sub></td>
    <td width="50%"><img src="docs/screenshots/08-profile.webp" alt="个人中心"><br><sub><b>个人中心</b>：左边账号信息与显示名，右边改密码（旧口令校验 → 即时失效旧 token → 回登录页）；不支持自助邮件找回，忘记密码找管理员</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/09-accounts.webp" alt="账号管理"><br><sub><b>账号管理（管理员）</b>：KPI + 每行角色/状态/创建时间；除自己外每行有「重置密码」（点一次生成 8 位临时口令，需当面/电话告知）与「修改显示名」折叠块，另有停用/启用</sub></td>
  </tr>
</table>

## 快速开始（Quick Start）

**⓪ 先给一个管理员口令（P10.1 起没有任何默认值）**

```bash
cp .env.example .env                                   # 模板里 AUTH_ADMIN_PASSWORD 是占位符，必须改
python -c "import secrets;print(secrets.token_urlsafe(18))"   # 生成一个随机长串填进去
```

> 没配 `AUTH_ADMIN_PASSWORD`（或只填空白）时，`Settings()` 直接抛 `ValidationError`、uvicorn 起不来（实测 exit 1）。这一条是硬约束：P10.1 移除了 P7 留下的那个演示默认口令，因为那串口令曾经跟着 README 一起进了公开仓库，并已从 git history 里清理。

**① 起依赖（Qdrant + API）**

```bash
docker compose up -d                                   # Qdrant REST 6333 / gRPC 6334
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
curl http://127.0.0.1:8000/healthz                     # 期望 status=ok
```

> 本机没有 docker 时，等价做法是让 Qdrant 监听 `localhost:6333` 后只起 uvicorn；Windows 上一键脚本见 `docs/architecture.md`「本地启动」。
**② 灌样例简历与岗位**

```bash
curl -F "file=@samples/resume-strong.pdf" http://127.0.0.1:8000/resumes/ingest
curl -H "Content-Type: application/json" \
     -d @samples/job-backend-0001.json       http://127.0.0.1:8000/jobs/ingest
```

**③ 召回 → 精判 → 审批 → 报告（最小调用序列）**

```bash
# 1) 召回：多路向量 + RRF（job 与 job_text 二选一）
curl -H "Content-Type: application/json" -d @examples/sample_recall_request.json \
     http://127.0.0.1:8000/match/recall

# 2) 精判：起 LangGraph 会话，在 human_review 前中断，返回 thread_id
curl -H "Content-Type: application/json" \
     -d "{\"job\": $(cat samples/job-backend-0001.json)}" \
     http://127.0.0.1:8000/match/analyze/job-backend-0001

# 3) 人工审批：approve 定稿（或 re_evaluate + 非空 feedback 重评）
curl -H "Content-Type: application/json" -d '{"decision":"approve"}' \
     http://127.0.0.1:8000/match/review/<thread_id>

# 4) 取报告：evidence / verified / score_breakdown 都在这里
curl http://127.0.0.1:8000/match/reports/<report_id>
```

**④ 评测（召回指标 + 证据指标，两个脚本产物不同）**

```bash
# 召回质量：写 eval/reports/eval_<UTC时间戳>.json（Recall@k / Precision@k / F1）
RUN_EVALUATION=1 python scripts/run_evaluation.py --live --k 10 --out eval/reports

# 证据与精判质量：写 eval/reports/live_metrics_<UTC时间戳>.json
# 字段：evidence_hit_rate、counts.evidences / verified_evidences、unknown_ratio
python scripts/live_metrics.py --out eval/reports
```

> `run_evaluation.py --live` 只跑召回并算召回指标；证据核验与精判质量是 `live_metrics.py` 的快照，两者不可互相替代。`--live` 需要显式 `RUN_EVALUATION=1`（默认关闭，避免误触真实 Qdrant/LLM）。
> **`--live` 的失败语义**：进评测循环前先做前置检查（Qdrant `/collections` + embedding `/embeddings`），任一不通就打印"缺什么、怎么起"并以 **exit 2** 退出，**不写任何 `eval/reports` 产物**；跑完若 live 指标全零（R=P=F1=0），视为疑似环境假绿，产物标记 `provenance.zero_guard=true` 并以 **exit 3** 退出。测量工具不允许把"环境没起来"伪装成"模型效果为 0"。
> 数据集分两份：`eval/golden_set.sample.json`（4 条 query，离线演示用）、`eval/golden_set.live.json`（真实链路那条，1 条 query）。切真实链路加 `--dataset eval/golden_set.live.json`。
> Windows PowerShell：`$env:RUN_EVALUATION="1"; .\.venv\Scripts\python.exe scripts\run_evaluation.py --live`。

## 访问方式：本机 / 局域网 / 公网 / 云端

前端监听固定为 `0.0.0.0:8502`（`.streamlit/config.toml`），后端地址全部由环境变量注入（`ATM_API_BASE_URL` / `ATM_PUBLIC_API_BASE_URL`），代码里没有写死的 `127.0.0.1`。完整说明见 **[docs/deploy.md](docs/deploy.md)**。

```powershell
# 1) 本机：http://localhost:8502
.\run_web.ps1

# 2) 局域网：手机同 Wi-Fi 打开 http://<本机局域网IP>:8502
#    后端也要对局域网开放，否则数据为空：
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8080

# 3) 公网临时链接（免注册 Cloudflare Quick Tunnel）
#    一次性装好：winget install --id Cloudflare.cloudflared
.\scripts\share_public.ps1
#    脚本会同时为后端(8080)和前端(8502)建隧道，把后端域名注入前端环境变量，
#    最后打印一条 https://xxx.trycloudflare.com —— 发给面试官即可。
#    收工：.\scripts\share_public.ps1 -Stop
#    macOS/Linux：./scripts/share_public.sh

# 4) 永久在线：Streamlit Community Cloud 免费层
#    share.streamlit.io → New app → 仓库 master 分支 → Main file path 填 app/web/app.py
#    Advanced settings：Python 3.11，Secrets 贴 .streamlit/secrets.toml.example 的内容
```

三条地址的分工，别混：

| 场景 | 前端 | 后端 |
| --- | --- | --- |
| 本机 | `http://localhost:8502` | `http://localhost:8080` |
| 局域网 | `http://<局域网IP>:8502` | `http://<局域网IP>:8080`（含 `ATM_PUBLIC_API_BASE_URL`，否则简历 PDF 预览打不开） |
| 隧道 | 前端隧道 `https://xxx.trycloudflare.com` | 后端隧道 `https://api-xxx.trycloudflare.com` |
| Streamlit Cloud | `https://<app>.streamlit.app` | 必须另有公网后端；没有就只渲染界面并显示「后端离线」 |

为什么后端也要一条隧道：Streamlit 进程连 `localhost:8080` 没问题，但人才详情页的简历 PDF 是 **访客浏览器** 直接请求 iframe，访客机器上的 `localhost` 指向他自己。`share_public.ps1` 会自动把两条都建好并注入变量。

局限（公网演示前必读）：Quick Tunnel 的域名每次重启都变、电脑睡眠即下线；云端无本地 Qdrant 与 Ollama，需要按 [docs/deploy.md](docs/deploy.md) §6 切到 Qdrant Cloud + 1024 维 API embedding，或保持 `MOCK_LLM` / `MOCK_EMBEDDING` 只演示链路。

## 评测指标定义

| 指标 | 定义 | 数据来源 | 当前值 |
| --- | --- | --- | --- |
| **Evidence Verification Rate**（证据核验通过率） | 已回查通过的证据条数 / 全部证据条数；通过 = `chunk_text[start:end]` 与 `quote` 逐字相等 | `live_metrics_*.json` 的 `evidence_hit_rate` | **100.0%（13/13）** |
| **Requirement Verdict Accuracy**（岗位需求判定准确率） | 判定结果与人工标注黄金集一致的要求数 / 标注要求数 | 需人工标注判定黄金集 | **数据未接入（P2-06）** |
| **latency**（端到端平均时延） | 单次 recall+analyze+report 的墙钟耗时均值（p50/p95） | 需逐次耗时采集 | **数据未接入（P5-10）** |
| **verified 分布** | 通过数 / 篡改检出数 / 缺失数 | `live_metrics_*.json` 的 `counts` | **通过 13 / 缺失 0**；篡改检出由 `tests/test_evidence_verify.py` 的 4 个负例覆盖 |

**格式校验与业务质量评测是两套机制，不能互相替代。**

- **JSON Schema 校验**（`scripts/validate_contracts.py` + `docs/contracts/*.schema.json`）：只保证"字段齐、类型对、枚举值合法"，跑 `examples/` 与契约样例，结论是 **0 ERROR / 0 WARN**。它不评价判断对不对。
- **业务质量评测**（`scripts/run_evaluation.py` + `scripts/live_metrics.py` + 黄金集）：评价"召回准不准、判定对不对、证据站不站得住"。它依赖真实数据与标注，跑不通时必须写"数据未接入"。
- 一句话：schema 绿了只说明接口没坏，不说明结论可信；反之亦然。

## 13/13 与 16 条判定分别是什么

两个数字来自**两次不同的运行**，不要混着读：

| 口径 | 运行 | 判定数 | 证据 | 核验 |
| --- | --- | --- | --- | --- |
| **13/13** | `live_metrics` 快照（岗位 `job-live-0001`，报告 `rep-fd682babf6eb`） | 10 条：MET 6 / PARTIALLY_MET 3 / UNKNOWN 1 | 13 条 | 13 条全部通过原文核验（100.0%） |
| **16 条判定** | 演示会话（岗位 `job-web-92d4333d`，报告 `rep-e2dec426f159`） | 16 条：MET 10 / PARTIALLY_MET 2 / UNKNOWN 4 | 14 条 | 14 条全部通过原文核验 |

要点：**UNKNOWN 的条目按规则本来就不带证据**（模型没找到可引用的原文，就降级而不是硬凑一条），所以"判定条数"永远多于"证据条数"。这两个数不是同一批要求：13 条是 `job-live-0001` 的 10 条判定摊出的 13 条证据，16 条是演示岗位的 16 条判定摊出的 14 条证据。本仓库样例数据里没有触发 `NOT_MET`（`UNMET` 记 0 分并保留原判定），所以"13 条 MET/PARTIALLY + 3 条 NOT_MET"这种拆法与真实数据不符，以本节表格为准。

## 目录结构

```
app/api/        FastAPI 路由（healthz / resumes / jobs / match / evidence / reports / talent）
app/ingest/     PDF 解析、切分、5+4 路向量、Qdrant 写入、证据回查
app/match/      多路召回 + RRF
app/agent/      LangGraph 图、节点、prompt、SQLite checkpointer
app/report/     weighted_average_v1 打分、报告存储
app/talent/     人才库档案 / 简历原件 BLOB / 人工备注 + 列表装配
app/web/        Streamlit 演示前端（岗位管理 / 人才库 / 简历入库 / 匹配中心 / 评测与设置）
docs/           契约、ADR、api.md、architecture.md、evidence-rules.md、weights.md、observability.md
scripts/        validate_contracts.py、run_evaluation.py、live_metrics.py、backfill_talent.py、capture_screenshots.py、gen_assets.py
tests/          408 passed / 4 skipped（4 个为真实外部依赖集成测试）
```

### 界面信息结构（P5-V2 蓝灰版）

- **五个入口**：侧栏只留「岗位管理 / 人才库 / 简历入库 / 匹配中心 / 评测与设置」；匹配中心内部再分「执行匹配 / 候选结果 / 报告审批」，评测与设置内部再分「评测 / 设置」，不再八个入口挤一排。
- **岗位管理**：卡片列表（岗位名 + 薪资 + 年限/学历 + 浅蓝技能标签），点「查看 JD 详情」写 `active_job_id` 进独立二级页，顶部「← 返回岗位列表」清状态回列表；详情页可直接「用这个 JD 开始匹配」。
- **人才库**：手机通讯录模式——按岗位切 tab，左侧 A-Z 索引（只列有数据的字母），右侧按首字母分组、卡片含圆形首字母头像 / 投递岗位 / 匹配度进度条 / 大字 LLM 评分（未评分显示浅灰「未评分」），整卡 hover 变蓝边加阴影；点「详情」看逐条判定与证据、写人工备注、在线看简历原件。
- **简历原件存库**：PDF 以 BLOB 存在业务库 `resume_files` 表，`GET /talent/{candidate_id}/resume` 直接返回流；历史候选人可用 `scripts/backfill_talent.py` 补档或详情页补传。
- **视觉规范**：`#F8FAFC` 底 / `#FFFFFF` 卡片 / `#2563EB` 科技蓝强调 / `#0F172A` 深蓝灰侧栏，微软雅黑，12px 圆角 + 柔和阴影；不用米黄、不用宋体、不用大红与大亮绿。说明文字走 hover tooltip，不在正文堆小字。

## 简历原件存哪：本地 BLOB 或对象存储（可选）

默认不配任何东西，PDF 原件就走 sqlite BLOB，行为和以前一模一样。想要多端/云端都能看原件，把 `S3_ENDPOINT_URL / S3_ACCESS_KEY / S3_SECRET_KEY / S3_BUCKET_NAME`（可选 `S3_PUBLIC_DOMAIN`）填进 `.env`，重启后端即可：新简历先上云再解析，`GET /talent/{cid}/resume` 改成 302 跳到云端地址；已有存量用 `scripts/migrate_files_to_r2.py` 一键搬。上云失败不报错，自动降级落本地。

```powershell
.\.venv\Scripts\python.exe scripts\check_s3.py --create-bucket --set-cors   # 通道体检 + 建桶 + CORS
.\.venv\Scripts\python.exe scripts\migrate_files_to_r2.py --dry-run          # 看清单
.\.venv\Scripts\python.exe scripts\migrate_files_to_r2.py                    # 真迁移（幂等）
```

阿里云 OSS（原生签名）与 Cloudflare R2 / AWS S3 / MinIO（boto3）都走同一套 `S3_*` 配置，`STORAGE_BACKEND=auto` 会按 endpoint 自动选后端。建桶、密钥、CORS 策略、签名语义与排错表见 `docs/storage.md`。

## 前端性能：缓存、阶段反馈、重绘（P8）

演示层的四件事，都在 `app/web/`：

- **只读接口缓存**（`app/web/cache.py`）：岗位/人才/报告/会话列表一律 `@st.cache_data`（60s；报告与会话 30s；健康探针 10s），键里带 `base_url`，写操作后 `invalidate()` 全清。点侧栏、切筛选不再每次重发 HTTP，岗位卡片也不再 N+1 查报告。
- **阶段反馈**（`app/web/progress.py`）：`st.spinner` 全部换成 `st.status`，长任务丢线程池、每 0.4s 把真实已等秒数刷进标题。精判分三段：召回已就绪 → 正在请求 LLM 逐条精判 → 证据回查 + 打分 + 报告草稿。
- **重绘审计**：28 处 `st.rerun()` 全在 `if 按钮:` 分支内，没有死循环；写操作改成「先失效缓存再重绘」，一次性提示改用 `flash()` 跨重绘保留。
- **依赖**：`requirements.txt` 里没有 torch / transformers，bge-m3 走 Ollama HTTP；`IngestPipeline` 由 `get_pipeline()` 单例持有，不会每请求重建。
- **原件预览**：云端形态下人才详情页直接用 iframe + 直链按钮打后端 302，服务端不再转发 PDF 字节。

细节与验证方法见 `docs/frontend-performance.md`。

## 鉴权与账号（P7）

业务接口（`/resumes`、`/jobs`、`/talent`、`/match`）从 P7 起全部要 Bearer token；`/healthz` 与 `/auth/*` 公开。

- 首次启动自动创建管理员账号 `admin`，口令只从环境变量 `AUTH_ADMIN_PASSWORD` 读，**没有兜底默认值**：不配就抛 `ValidationError` 拒绝启动（P10.1）。已存在同名用户则不覆盖其密码；
- 新账号只能凭**一次性邀请码**注册：管理员 `POST /invitations` 拿码 → `POST /auth/register` 用码，码立刻作废；
- 管理员可用 `GET /users` 看账号、`PATCH /users/{id}/status` 停用；停用后旧 token 立刻 403（角色与状态以库里为准）；
- 演示前端有登录卡片，「评测与设置 → 账号与邀请码」里能发码、停用账号。

```bash
# 口令来自你给 AUTH_ADMIN_PASSWORD 设的值（没配则是开发默认值），别把口令写进脚本或提交进仓库
curl -s -X POST http://127.0.0.1:8080/auth/login -H "Content-Type: application/json" \
  -d "{\"username\":\"admin\",\"password\":\"$ADMIN_PASSWORD\"}"    # 取 access_token
curl -s http://127.0.0.1:8080/talent                      # 无 token → 401
curl -s http://127.0.0.1:8080/talent -H "Authorization: Bearer <token>"   # → 200
```

细节（错误码表、事务边界、token 放 query 的取舍）见 `docs/auth.md`。

## 前端登录、路由守卫与账号管理（P8-鉴权）

前端不再有「裸奔」的演示页：没有 token 就只看到一张居中的登录卡片。

- **入口守卫**：`app/web/app.py::main` 先读 `session_state["jwt_token"]`；未登录时用一段 CSS 把侧栏（含折叠把手与左边缘热区）整块隐藏，业务页一行都不执行，再画「登录 / 邀请码注册」双 Tab 卡片（蓝灰基调、白卡阴影、提示条自绘，不用 `st.error`）。
- **请求带票**：`MatchApi(token_provider=...)` 每次请求现读会话里的 token 再注入 `Authorization: Bearer`，登录/退出后不用重建客户端；缓存函数把 token 放进缓存键，换账号不串数据。
- **401 回登录页**：带 token 的请求拿到 401 就清会话 → 提示「登录已过期」→ `st.rerun()`；登录表单自己的 401（口令错）不带 token，仍按普通错误显示。
- **侧栏账号区**：菜单下方「欢迎，[用户名]」+ 角色胶囊 + 「退出登录」；「账号管理」入口只对 admin 渲染，普通用户手改 URL 也会被打回「岗位管理」。
- **账号管理页**：用户列表（KPI + 每行角色/状态/创建时间，自己那行显示「不可停用自己」）、停用/启用、生成邀请码（0–365 天有效，成功后 `st.code()` 展示，复制发给新同事即可注册）。

真实链路验收：匿名只见双 Tab → admin 登录见「账号管理」并成功发码 → 退出后用该码注册新账号 → 新账号登录成功且看不到「账号管理」。

## 人才库通讯录式重构（P9）

人才库从「左列巨大 A-Z 按钮 + `st.columns` 拼卡片」改成手机通讯录：A-Z 分组长列表 + 右侧悬浮字母索引，点字母平滑滚动，点「详情」进详情页且不掉登录态。

- **一次渲染整段 HTML**：`app/web/views/talent.py::directory_html()` 按姓氏首字母分组，把「每组全宽浅灰大字母标题 + 该组全部 `.cand-card`」拼成一个字符串，`st.markdown(..., unsafe_allow_html=True)` 一次渲染；不再有 `st.columns` 卡片行，头像也不再是按钮样式的 `st.container`。
- **右侧悬浮索引**：`position: fixed; right: 10px; top: 30%; z-index: 999` 的小 iframe（`components.html`），只渲染当前筛选结果里存在的首字母；iframe 内 `onclick` 调父页 `scrollIntoView({behavior:'smooth', block:'start'})`。
- **为什么索引要放进 iframe**：`st.markdown` / `st.html` 会把 HTML 的 `onclick` 属性剥掉（实测渲染后为 `null`），只有 `components.html` 的 iframe 里的 JS 能跑；`<a href="?cand=...">` 走整页跳转会新建 session 丢 token，所以「详情」用捕获阶段的 click 代理去代点页面中隐藏的 Streamlit 按钮。
- **验收口径**：index 只出现 L / W / Z（库里 3 人的首字母）；点 Z 后 `[data-testid="stMain"]` 的 `scrollTop` 由 0 变 444，`#letter-tab0-Z` 顶边 681 → 237；点「详情」进详情页后无登录门，侧栏仍在；人才库页 `stHorizontalBlock` 数量为 0。

实现细节与三条 Streamlit 约束见 `docs/frontend-style.md` 第 0.4 节。

## 岗位卡片 UI 修复（P9.1）

岗位管理页原先用 `st.columns([7, 1.1])` 摆卡片和按钮，右列只占 13.6% 宽，「查看 JD 详情」被裁成「查」；技能标签没有容器也不换行，卡片底色和页面底色糊在一起。

- **整卡一段 HTML**：`components.job_card_html()` 输出 `.job-card`，`st.markdown` 一次性渲染，页面里已无 `stHorizontalBlock`。
- **左右 Flex 不重叠**：信息区 `flex: 1 1 420px; min-width: 0`，操作区 `flex: 0 0 auto; margin-left: auto`；卡片 `flex-wrap: wrap`，窄到放不下时操作区整体换行靠右，按钮不会被挤压。
- **标签成 Tag**：`flex-wrap: wrap; gap: 8px` 的容器 + `#EFF6FF` 底 / `#2563EB` 字的 12px 圆角胶囊，超宽自动换行、不溢出。
- **卡片有块感**：白底、`1px solid #E2E8F0`、12px 圆角、20px 内边距、轻阴影，hover 边框变蓝 + 抬起 1px。
- **点击链路**：卡片按钮是 `data-click-key` 占位链接，由 `click_proxy_html()`（iframe 里的捕获阶段代理）代点隐藏的 `st.button`，仍然不整页跳转、不掉登录态。

实测：1440 / 1180 / 900 三档宽度下按钮均为完整「查看 JD 详情」且落在卡片内（`ctaInside=true`），标签容器 `scrollWidth == clientWidth`（无溢出），900px 时操作区自动换行；点按钮进 JD 详情页后无登录门。见 `docs/frontend-style.md` 第 0.5 节。

## 账号安全与生命周期（P10）

在 P7 的 JWT + 邀请码注册之上补齐「改密 / 重置 / 改名」闭环，不做自助邮件找回（管理员重置兜底）。

- **自助改密**：`PATCH /auth/password`（需登录）校验旧口令 → 换 bcrypt hash → `token_version + 1`；旧口令错返回 **400 `PASSWORD_MISMATCH`**（401 会被前端当成登录过期，把人莫名踢走）。前端「个人中心」提交成功后立刻 `sign_out()`，登录卡片上提示「密码修改成功，请重新登录」。
- **旧 token 服务端即失效**：JWT 带 `tv` 声明，`get_current_user` 拿它和 `users.token_version` 比对，不一致就 401 —— 不靠前端记性，其它设备上的旧 token 一起作废。
- **管理员重置**：`PATCH /users/{id}/reset_password`（仅 admin），不传新口令就生成 **8 位临时口令**（排除 `0O1Il`，便于电话念），明文只在响应里返回，前端用 `st.code()` 展示；不能重置自己（自己改走「个人中心」）。
- **改显示名**：`PATCH /users/{id}/profile`（本人或 admin），`display_name` 1–32 字，`username` 不可改。
- **前端**：侧栏「欢迎，xxx」下方新增「个人中心」（改密码 + 改显示名）；账号管理页每行（除自己）多一个「重置密码」按钮和行内「修改显示名」折叠块；登录卡片底部固定一行「忘记密码？请联系系统管理员重置」。
- **老库无损升级**：`users` 新增的 `display_name` / `token_version` 由 `AuthStore._migrate_locked()` 用 `ALTER TABLE ADD COLUMN` 补齐，不需要迁移脚本。

真机验收（Edge + Playwright，admin 账号，跑完已把口令与显示名改回初始值）：旧密码填错 → 页面提示「旧密码不正确」且不掉线；两次新密码不一致 → 拦截；改显示名 → 侧栏「欢迎，系统管理员」即时变化；改密成功 → 回登录页并显示「密码修改成功，请重新登录」，旧口令登录 401；账号管理页 11 个「重置密码」按钮（12 个账号减自己），点一次拿到 8 位临时口令（明文只在响应与 `st.code()` 里出现，重启后即无从查）。单测见 `tests/test_auth_lifecycle.py`（11 条）。细节见 `docs/auth.md` 第 7 节。

## Known Limitations

- **P2-06 判定准确率缺黄金集**：Requirement Verdict Accuracy 目前无法计算，报告里显式写"数据未接入"。人工标注 ≥100 条判定黄金集落地后，该指标会自动从"未接入"变成真值——因为读的是产物文件，不是写死的字符串。
- **P5-10 时延未采集**：端到端 p50/p95 没有埋点，同样显示"数据未接入"；补上逐次耗时写入 `live_metrics_*.json` 后自动生效。
- **4 个 skipped 是真实依赖用例**：2 个需 `RUN_QDRANT_INTEGRATION=1`（硬过滤下推、chunks 落库），2 个需 `RUN_LANGGRAPH_INTEGRATION=1`（sqlite checkpoint 落盘与恢复）；CI 只跑 mock，所以口径是 408 passed / 4 skipped。
- **Reject 只在前端留痕**：后端审批契约只有 `approve` / `re_evaluate`，没有 reject 分支。
- **CPU embedding 慢**：bge-m3 跑 CPU，首次加载约 10s，单份简历入库 10–20s。

## 简历描述

> 基于 FastAPI + Qdrant + LangGraph 的简历-JD 匹配系统：候选人 5 路 / 岗位 4 路命名向量分粒度召回，RRF 融合且硬过滤下推到向量库 Filter 层；LangGraph 有状态精判逐条产出 verdict，每条结论强制引用原文 chunk 与字符偏移；`evidence_verifier` 做 range→length→exact-match 三重复核，`verified=False` 的结论降级、不计分并打风险标记；Docker Compose 编排 Qdrant，集成测试与证据核验用例共 408 passed / 4 skipped，契约校验 0 ERROR / 0 WARN。
## 文档索引

`docs/architecture.md`（分层与数据流）· `docs/api.md`（端点与错误码）· `docs/evidence-rules.md`（证据规则）· `docs/weights.md`（权重与打分）· `docs/observability.md`（追踪与日志）· `docs/storage.md`（简历原件上云）· `docs/frontend-performance.md`（前端缓存与阶段反馈）· `docs/auth.md`（JWT、登录页与账号管理）· `docs/adr/`（设计取舍）· `docs/release-checklist.md`（发布验收）· `docs/demo.md`（演示脚本）
