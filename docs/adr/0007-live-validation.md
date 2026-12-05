# ADR-0007：真实链路验证（Qdrant 独立进程 + 统一 LLM_* + 报告指标口径）

- 状态：已采纳（2026-12-05）
- 关联：ADR-0001（embedding 契约）、ADR-0004（多路召回）、ADR-0005（LangGraph HITL）、ADR-0006（MatchReport 打分）

## 背景

P0–P4 的验收全部建立在 Mock LLM / Mock Embedding 之上（单测零网络、不烧 token）。
进入真实链路验证时，有三件事在 Mock 下从未被验证过：

1. 真实 embedding 的维度与语义是否与 `bge-m3 / 1024` 契约一致；
2. Qdrant 的命名向量 + payload 索引在真实写入后是否支持 hard filter 下推；
3. 真实 LLM 精判的降级率、证据命中率、分数分布与 Mock 相比漂移多大。

同时本机没有 Docker（长期事实），Qdrant 只能走 Windows 独立可执行文件。

## 决策

### 1. Qdrant 用 Windows 独立 exe，仓库外安装

- 版本固定 `v1.20.3`，资产 `qdrant-x86_64-pc-windows-msvc.zip`，解压到 `C:\Users\qianzhou\qdrant\`；
- 数据目录随之落在仓库外（`storage/`），不入库、不污染工作区；
- 仓库里保留 `docker-compose.yml` 仅作为他人环境的一种选择，**不作为本项目验证路径**；
- 集合与索引统一由 `scripts/init_qdrant.py` 创建，定义只来自 `app/config.py` + `app/ingest/vectors.py`，
  脚本不复制第二份向量配置，避免"脚本与代码漂移"。

### 2. LLM 配置增加统一覆盖（`LLM_BASE_URL / LLM_API_KEY / LLM_MODEL`）

- P1 的三后端降级链保持不变（`qwen3-flash → seed-2.0-lite → deepseek-flash`，顺序有单测锁定）；
- 当统一三项齐全时，`build_backends()` 在最前面插入后端 `llm-env`，三套 `*_PRIMARY/SECONDARY/TERTIARY`
  可以留空；
- 只配 URL 不配 Key 时不插入（`LLMBackend.configured` 语义仍是"URL 与 Key 都有"）；
- 该改动只影响配置装配，不触碰任何节点、状态机与召回逻辑。

### 3. 真实链路数据与开关

- 样例数据由 `scripts/make_live_samples.py` 生成：1 个结构化 job + 3 份简历（强/中/弱），
  弱简历故意放宽城市（北京）以验证 hard filter 在召回层生效；
- 简历 PDF 正文用**英文**：`tests/utils/pdf_factory.py` 的文本层是 latin-1，中文会落成 `?`。
  这是取样工具的局限，不是解析链路的局限；
- `.env` 里 `MOCK_LLM=false`、`MOCK_EMBEDDING=false` 即真实模式；评测的 heavy 开关仍是
  `RUN_EVALUATION=1`，默认 0，pytest 永不触发真实检索；
- 联调暴露的 P4 缺陷已一并修掉：`get_session` 回填 `report_id` 时不再要求
  `status == FINALIZED`。approve 后若会话定为 `NEEDS_MANUAL_CHECK`（存在 UNKNOWN 降级候选人），
  报告已经入库，会话视图却拿不到 `report_id`，前端会看不到刚生成的报告。改为"库里查到就回填"，
  单测 `test_session_exposes_report_id_even_when_not_finalized` 守护。

### 4. 报告指标口径（`app/evaluation/report_metrics.py`）

- 分数档位直接取报告里的 `recommendation`：`STRONG_MATCH / MATCH / WEAK_MATCH / NO_MATCH / INSUFFICIENT_EVIDENCE`；
- 粗档（业务视角）：`MATCH(≥60) / PARTIAL(40~60) / LOW(<40)`；
- **精判降级率** = `unknown / requirements`（UNKNOWN 判定条目占全部要求条目的比例）；
- **缺证据条目占比** = `degraded / requirements`；
- **证据命中率** = `verified_evidences / evidences`，分母为 0 时返回 `null`，不把"无证据"硬算成 0；
- `needs_manual_check` 比例 = 被标记候选人数 / 全部候选人数；
- 指标只做汇总与输出 JSON，**不内置任何断言阈值**（真实链路波动大，阈值留给人工判断）。

## 影响

- 单测仍然全部 Mock：新增用例只覆盖"统一 LLM_* 的装配顺序"与"指标汇总纯函数"；
- `store.list_all()` 仅服务离线汇总脚本，不进入 HTTP 契约；
- 真实链路验证的每条命令都写在 `docs/runbooks/live-validation.md`，可重复执行。

## 后果与风险

- Qdrant 版本与 qdrant-client 1.20.x 对齐；升级客户端时需同步验证；
- 真实 LLM 的输出不稳定性由既有闸门承接（`MATCH_EVAL_UNKNOWN_RATIO_THRESHOLD`、证据校验），
  本次不新增精判逻辑；
- 若团队后续引入 Docker，可切回 compose，但 `init_qdrant.py` 仍是唯一的集合创建入口。
