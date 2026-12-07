# 任务池（Backlog）

> 优先级：P0 = 阻塞当前阶段；P1 = 下阶段必做；P2 = 有价值可延后。
> 编号规则：`<阶段>-<序号>`，完成后在 `progress.md` 记录，不删除条目。
> 最后更新：2026-12-05（P4.5 真实链路验证准备后回填）

## P0 遗留（已关闭）

| 编号 | 事项 | 优先级 | 状态 | 备注 |
| --- | --- | --- | --- | --- |
| P0-01 | 运行 `scripts/validate_contracts.py` 至 0 ERROR | P0 | ✅ 已完成 | ERROR 0 / WARN 0，另跑 5 个反例全部拦下 |
| P0-02 | `git init` 并完成首次提交 | P0 | ✅ 已完成 | `a25135e chore(p0): 初始化契约、schema、adr与校验脚本` |
| P0-03 | 确认 `.env.example` 字段与 P1 实际所需一致 | P1 | ✅ 已完成 | 已补 LLM 三后端、Mock 开关、切分阈值、上传限制 |
| P0-04 | 复核 `docs/references.md` 链接有效性 | P2 | 待办 | 官方站结构可能变动 |

## P1：数据与检索底座

| 编号 | 事项 | 优先级 | 状态 | 备注 |
| --- | --- | --- | --- | --- |
| P1-01 | PDF 文本层解析（不支持扫描件），输出 `candidate` JSON | P1 | ✅ 已完成 | <50 字符 → `PDF_SCANNED` 422；空文本 → `PDF_EMPTY` 422 |
| P1-02 | JD 解析，输出 `job` JSON，`hard_filters` 自动推导 | P1 | ✅ 已完成（P2 补齐） | 自由文本 JD → `/jobs/parse`、`/jobs/ingest`；`hard_filters` 缺失时确定性推导 |
| P1-03 | chunk 切分器（段落优先 + 512 token + 10% 重叠），版本号入 payload | P1 | ✅ 已完成（口径调整） | 改为**字符近似** 500/50 重叠，`chunker_version` 入 payload；理由见 ADR-0003 §3 |
| P1-04 | bge-m3 五路/四路 embedding 生成与批量写入 Qdrant | P1 | ✅ 已完成 | 候选人 profile 4 路 + 每项目 1 路；岗位 4 路；1024 维硬校验 |
| P1-05 | payload 索引：`basic.city` / `basic.years_experience` / `education_degrees` / `skill_names` | P1 | ✅ 已完成 | `ensure_payload_indexes()`，另加 `chunks_v1.doc_id` |
| P1-06 | `build_filter(job)`：硬过滤 100% 下推，写单测断言"召回层无 Python 过滤" | P1 | ✅ 已完成 | `build_candidate_filter()` + `PUSHDOWN_CONTRACT` 漂移检测 |
| P1-07 | 多路召回 + RRF 融合，每路 top_k=50 | P1 | ✅ 已完成（P2） | `app/match/recall.py`；四路独立查询 + `merge_rrf()` |
| P1-08 | 召回评测集（≥100 条 query）与 recall@10 / recall@50 基线 | P1 | 🟡 部分完成（P4 起框架） | 指标算法 + 脚本 + 4 条样例黄金集已落地；真实数据与 ≥100 条 query 仍待补 |
| P1-09 | `verify_evidence()`：chunk 原文取回 + 精确匹配 + 偏移断言 | P1 | ✅ 已完成 | 三道断言 + `/evidence/verify` 端点 |
| P1-10 | "后过滤 vs 下推过滤"召回率对比实验，结论回写 ADR-0001 | P2 | ⚪ 待办 | 依赖真实数据与评测基线 |

## P2：匹配与证据链

| 编号 | 事项 | 优先级 | 状态 | 依赖 |
| --- | --- | --- | --- | --- |
| P2-00 | 多路召回 + RRF + `/match/recall` 接口（承接 P1-07） | P1 | ✅ 已完成（P2） | ADR-0004；四路独立检索 + 去重 + 片段引用 |
| P2-00b | 自由文本 JD 解析与入库（承接 P1-02） | P1 | ✅ 已完成（P2） | `app/ingest/jd_parser.py` + `/jobs/parse` |
| P2-01 | LangGraph 匹配图：load → retrieve → judge → verify → degrade → report | P1 | ✅ 已完成（P3） | ADR-0005；`app/agent/graph.py`：recall → evaluate → aggregate_draft → human_review → finalize |
| P2-02 | LLM 结构化输出（Pydantic schema 约束） | P1 | ✅ 已完成（P3） | 未用 `with_structured_output`：`complete_json` + `CandidateEvaluation` 校验，理由见 ADR-0005 §3 |
| P2-03 | 输出失败重试与修复（≤2 次），失败降级 | P1 | ✅ 已完成（P3） | `MATCH_EVAL_MAX_ATTEMPTS`（含首次），错误原因回灌提示词；降级为 `UNKNOWN` + `needs_manual_check` |
| P2-04 | 证据校验节点：伪造 / 失真 / 未验证三类处理，按 ADR-0002 §2.4 降级 | P1 | ✅ 已完成（P3） | `evaluate.py` 复用 `verify_evidence`；不合格证据触发重试，耗尽后整份降级且 evidence 为空 |
| P2-05 | 报告写入前 schema 自校验（复用 `app/contracts.py`） | P1 | ✅ 已完成（P3 草稿级 + P4 报告级） | 会话响应前 `validate_session`；P4 `ReportService.publish` 入库前 `validate_report` |
| P2-06 | 抽样 50 份报告人工核对幻觉率 | P1 | ⚪ 待办 | |
| P2-07 | `UNKNOWN` 结论的人工复核入口设计 | P2 | ✅ 已完成（P3） | `human_review` + `/match/review`（approve / re_evaluate + feedback） |
| P2-08 | 召回片段按命中通道挑选（替代当前 summary 单查询） | P2 | ⚪ 待办 | 若 P3 发现片段不贴题再做 |

## P3：服务化与 HITL

| 编号 | 事项 | 优先级 | 状态 | 依赖 |
| --- | --- | --- | --- | --- |
| P3-01 | FastAPI：简历上传 / 发起匹配 / 查询报告 | P1 | ✅ 已完成（P3） | 简历 2 接口 + `/jobs/{parse,ingest}` + `/match/recall` + `/match/{analyze,sessions,review}` |
| P3-02 | LangGraph `interrupt_before` 审批高风险结论 | P1 | ✅ 已完成（P3） | 中断点 human_review，`retry_count` 上限 2 防死循环 |
| P3-03 | SQLite 持久化任务、报告与审批状态，`thread_id` 隔离 | P1 | ✅ 已完成（P3 checkpoint + P4 报告库） | `SqliteSaver` → `data/checkpoints.sqlite`；`match_reports` 表 → `REPORT_DB_PATH`（默认 `data/app.sqlite`） |
| P3-04 | 上传文件类型与大小校验（`MAX_UPLOAD_MB`），`uploads/` 清理策略 | P1 | 🟡 部分完成 | 类型/大小校验已做（415/413）；`uploads/` 落盘与清理待补 |
| P3-05 | 基础鉴权与限流 | P2 | 待办 | P3-01 |
| P3-06 | 精判漏判闸门：候选人 UNKNOWN 占比超阈值标记人工复核 | P1 | ✅ 已完成（P3 验收补丁） | `MATCH_EVAL_UNKNOWN_RATIO_THRESHOLD=0.5`；判定保留、不重试，仅置 `needs_manual_check` |
| P3-07 | `start` 复用已有 `thread_id` 的守卫 | P3 | 待办 | 当前会静默覆盖草稿且 `events` 跨轮累积；建议已有状态时返回 409，或在 ADR §2.4 明示"start 重置会话" |
| P3-08 | `recall_summary.jobs_total` 改名为 `candidates_total` | P3 | 待办 | 实际统计的是候选人数；需同步 session.schema.json 与样例 |
| P3-09 | SqliteSaver 并发写入评估 | P3 | 待办 | 单连接 + 进程内单例仅适用单 worker；多 worker / 并发需 WAL 或换 Postgres saver |

## P4：报告与评测

| 编号 | 事项 | 优先级 | 状态 | 依赖 |
| --- | --- | --- | --- | --- |
| P4-00 | `weighted_average_v1` 可解释打分（复用 P3 draft，纯函数、分项绑证据） | P1 | ✅ 已完成（P4） | ADR-0006 §2；`app/report/scoring.py` |
| P4-00b | MatchReport 独立 sqlite 表 + approve 后落库 + 两个查询接口 | P1 | ✅ 已完成（P4） | ADR-0006 §3；`match_reports` 与 checkpoint 解耦 |
| P4-00c | 召回-精判评测基线（Recall/Precision/F1 + 脚本 + 样例黄金集） | P1 | ✅ 已完成（P4） | ADR-0006 §4；`RUN_EVALUATION` 默认关 |
| P4-01 | 指标看板：召回率 / 证据覆盖率 / 降级率 / 人工推翻率 | P2 | 待办 | P4-00c（需要前端展示，属 P5） |
| P4-02 | badcase 回流与回归集扩充 | P2 | 待办 | P4-01 |
| P4-03 | embedding 缓存与批量写入优化 | P2 | 待办 | P1-04 |
| P4-04 | 契约版本迁移方案（`*_v1` → `*_v2` 双写） | P2 | 待办 | P1-04 |
| P4-05 | CI：lint + pytest + 契约校验 + Qdrant 集成测试 | P1 | 待办 | 按总控要求留到 P5 |
| P4-06 | 真实数据评测：≥100 条黄金集 + `--live` 跑一轮并归档 JSON | P1 | 🟡 已跑通 1 条真实 query，黄金集规模仍待扩到 ≥100 | eval/golden_set.live.json；扩集依赖更多真实简历与 JD |
| P4-07 | 报告列表独立响应 schema（`report_list.schema.json`） | P3 | 待办 | 前端若强依赖包装结构再补 |
| P4-08 | 报告作废 / 撤回流程（当前只读且幂等覆盖） | P3 | 待办 | 需要业务确认审批留痕策略 |

## P4.5：真实链路验证

| 编号 | 事项 | 优先级 | 状态 | 依赖 |
| --- | --- | --- | --- | --- |
| P4.5-01 | Qdrant 独立进程（Windows exe，`C:\Users\qianzhou\qdrant`）+ 幂等建集合脚本 | P1 | ✅ 准备完成 | `scripts/init_qdrant.py`；ADR-0007 §1 |
| P4.5-02 | 统一 `LLM_BASE_URL/API_KEY/MODEL` 覆盖，避免三套后端重复配置 | P1 | ✅ 已完成 | `build_backends` 插入 `llm-env`；2 例单测 |
| P4.5-03 | 样例数据（1 job + 强/中/弱 3 份简历）与入库驱动 | P1 | ✅ 已完成 | `scripts/make_live_samples.py`、`scripts/live_ingest.py` |
| P4.5-04 | 报告指标汇总（UNKNOWN 占比 / 证据命中率 / 分数分布） | P1 | ✅ 已完成 | `app/evaluation/report_metrics.py` + `scripts/live_metrics.py`；4 例单测 |
| P4.5-05 | 端到端实跑：写入 → 召回 → 精判 HITL → approve 落库 → live 评测 | P1 | ✅ 已完成（2026-12-05） | `rep-ace45d165ee4`、`eval/reports/eval_20261205T085245Z.json` |ep-ace45d165ee4、eval/reports/eval_20261205T085245Z.json |
| P4.5-06 | Mock vs 真实链路指标对比小结 | P1 | ✅ 已完成 | docs/progress.md §P4.5 实跑结果 |
| P4.5-07 | 补跑 `RUN_QDRANT_INTEGRATION=1`，关闭 Qdrant 集成遗留 | P2 | ✅ 已完成（11 passed） | P4.5-01 |
| P4.5-08 | 中文简历样本（现 pdf_factory 只支持 latin-1 文本层） | P3 | ✅ 已完成 | scripts/make_cn_resumes.ps1（Word COM 导出，UTF-8 BOM 脚本） |

## 明确不做（Out of Scope）

- 扫描件 OCR（P0-P2 不支持，避免过早引入视觉模型）；
- 候选人自动排序后的"一键拒信"，需人工确认；
- 任何形式的年龄、性别、婚育、籍贯等敏感属性推断与打分。


## P5：演示前端（Streamlit）

| 编号 | 事项 | 优先级 | 状态 | 依赖 / 备注 |
| --- | --- | --- | --- | --- |
| P5-01 | Streamlit 单页骨架 + 侧边栏导航 + API 地址切换 | P1 | ✅ 已完成 | `app/web/app.py`；README「P5 演示」 |
| P5-02 | 首页三链路状态卡片（FastAPI / Qdrant / Ollama）+ 两个显式自检按钮 | P1 | ✅ 已完成 | `api_client.healthz/qdrant_summary/ollama_status/embedding_probe` |
| P5-03 | 简历上传页（PDF → `/resumes/ingest` → 入库结果） | P1 | ✅ 已完成 | 展示 candidate_id / 点数 / 分块 / 文本长度 |
| P5-04 | JD 录入与召回页（解析 → 入库 → 召回 → 精判） | P1 | ✅ 已完成 | 展示每路相似度、RRF、Filter 下推说明、chunk 引用 |
| P5-05 | 候选人列表页（召回 + 判定分布 + 报告分数对齐） | P2 | ✅ 已完成 | `/match/sessions` + `/match/reports?job_id=` |
| P5-06 | 报告与审批页（逐条判定 + 证据原文 + approve / re_evaluate） | P1 | ✅ 已完成 | 契约只有两种决策，不新增 reject 状态 |
| P5-07 | 评测面板（读产物 + 触发 live 评测 + 指标表） | P2 | ✅ 已完成 | 子进程复用 `run_evaluation.py --live`、`live_metrics.py` |
| P5-08 | 链路自检脚本 + 前端单测（打桩） | P1 | ✅ 已完成 | `scripts/web_smoke.py`、18 例单测 |
| P5-09 | 登录 / 多租户 / 权限 | P3 | 待办 | 演示层不涉及；上生产再评估 |
| P5-10 | 批量评分异步化（后端任务队列 + 前端轮询） | P3 | 待办 | 当前精判为同步阻塞 |
| P5-11 | 报告导出（PDF / 分享链接） | P3 | 待办 | 当前只支持 JSON 下载 |
