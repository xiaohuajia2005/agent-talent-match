# 发布验收清单（P6）

> 逐项跑、逐项对；每一条都给出"命令 + 预期结果"。本机不可用的项（缺 docker / 缺真实依赖）如实标注"需环境变量开启"，不假装跑过。
> 基线口径：**275 passed / 4 skipped / 0 failed**，契约 **0 ERROR / 0 WARN**。

## 一、静态门禁

| # | 命令 | 预期结果 | 本机实测 |
| --- | --- | --- | --- |
| 1 | `.\.venv\Scripts\python.exe scripts\validate_contracts.py` | `ERROR: 0  WARN: 0` + `结论：校验通过（契约可用）` | ✅ 0 / 0 |
| 2 | `.\.venv\Scripts\python.exe -m compileall -q app scripts tests` | 退出码 0、无输出（仓库未配置独立 linter，这是唯一语法门禁） | ✅ 通过 |
| 3 | `.\.venv\Scripts\python.exe -m pytest -q` | `275 passed, 4 skipped`（0 failed） | ✅ 275 / 4 |
| 4 | `docker compose config` | 打印解析后的 compose（仅 qdrant 一个服务） | ⚠️ 本机无 docker CLI（`docker: 无法将...识别为 cmdlet`），改用第 5 条静态校验 |
| 5 | `.\.venv\Scripts\python.exe -c "import yaml,pathlib;print(yaml.safe_load(pathlib.Path('docker-compose.yml').read_text(encoding='utf-8'))['services'].keys())"` | `dict_keys(['qdrant'])` | ✅ 通过 |

## 二、真实链路（需环境）

| # | 命令 | 预期结果 | 说明 |
| --- | --- | --- | --- |
| 6 | `docker compose up -d` | qdrant 容器 healthy，6333 监听 | 本机无 docker，需等价方式起 Qdrant |
| 7 | `python -m uvicorn app.main:app --port 8000` | `/healthz` 返回 `status=ok` | 需 Qdrant + Ollama 在线 |
| 8 | `RUN_EVALUATION=1 python scripts/run_evaluation.py --live --k 10 --out eval/reports` | 新增 `eval/reports/eval_<UTC>.json`，打印 Recall@10 / Precision@10 / F1 | **需 `RUN_EVALUATION=1` 显式开启**；CI 不跑（无 Qdrant/LLM）。最近一次真实产物：`eval_20261205T085245Z.json`（recall 1.0 / precision 0.5 / f1 0.6667，queries 1）。本机实测（2026-12-07，P7 修复后）：Qdrant 指向死端口 → **exit 2 + 诊断 + 零产物**；真实环境但指标全零 → **exit 3 + `provenance.zero_guard=true`**。产物新增 `provenance`（run_id / backend / qdrant_endpoint / golden_set_path / golden_count / zero_guard） |
| 9 | `python scripts/live_metrics.py --out eval/reports` | 新增 `live_metrics_<UTC>.json`，含 `evidence_hit_rate`、`counts.evidences` / `verified_evidences`、`unknown_ratio` | 最近一次：13/13 = 1.0、unknown_ratio 0.1 |
| 10 | `bash scripts/demo.sh`（或 `powershell -File scripts\demo.ps1`） | 依次打印 healthz → candidate_id → job_id → candidates → thread_id → report_id → score/coverage/evidences | 需 7 先起；不依赖任何绘画 API。本机实测：无 bash/make，`demo.ps1` 通过 PowerShell 语法解析（`Parser::ParseFile` 0 错误），端到端未跑（Qdrant/API 未起） |

> 第 8/9 条是**两个脚本、两份产物**：`run_evaluation.py --live` 只算召回指标；证据与精判质量是 `live_metrics.py` 的快照。仓库里没有名为 `run_eval` 的脚本，任何文档出现该名字都属于笔误。

## 三、交付物一致性

| # | 检查 | 预期 | 校验方式 |
| --- | --- | --- | --- |
| 11 | 4 skipped 口径自洽 | **2 个 Qdrant（`RUN_QDRANT_INTEGRATION=1`）+ 2 个 LangGraph sqlite（`RUN_LANGGRAPH_INTEGRATION=1`）= 4** | `pytest --junitxml` 后看 `skipped` 节点 message；README / 报告 meta / 报告脚注三处必须是 2+2 |
| 12 | 报告四类素材存在 | `assets/img/hero-band.webp`（1600×480, 87.8KB）、`section-accent.svg`、`step-icons/*.svg`（6 个）、`pattern-dots.svg`、`empty-evidence.webp` | `Get-ChildItem assets/img -Recurse -File` + `pytest tests/test_web_style.py` |
| 13 | 报告体积/形态 | 单文件 HTML ≈1.55MB，截图 base64 内嵌，图片带 `loading="lazy"` | 决策记录见 `docs/adr/0009-report-single-file.md` |
| 14 | 证据覆盖率 | 报告 `stats.evidences` 与 `stats.verified_evidences` 相等（当前 13/13、14/14） | `curl /match/reports/<id>` 看 stats |
| 15 | verified 分布 | 通过 13 / 缺失 0；篡改检出由 `tests/test_evidence_verify.py` 的 4 个负例覆盖 | `live_metrics_*.json` + pytest |
| 16 | `.env` 未入库 | `git ls-files .env` 输出为空 | ✅ 空 |
| 17 | README 命令可对照 | Quick Start 的每个命令都能在仓库找到对应脚本/路由 | 见 README「快速开始」与 `docs/api.md` |
| 18 | 13/13 与 16 条判定说明存在 | README 有「13/13 与 16 条判定分别是什么」小节，给两次运行的真实拆分 | 读 README |

## 四、发布前最后三件事

1. `git status` 确认没有 `.env`、`data/*.sqlite`、`eval/reports/*.json`、`assets/img/raw/` 混进暂存区。
2. 报告重建：`python docs/demo/build_report.py`，确认输出 `1.55 MB` 且 `live_metrics: yes | eval: yes`。
3. 把本清单的实测列更新成当天结果，再打 tag。


## 五、已知陷阱（发布前必看）

1. **`--live` 前置检查失败即硬退出（正向断言）**：故意把 Qdrant 停掉（或 `QDRANT_URL=http://127.0.0.1:6399`）跑一次 `RUN_EVALUATION=1 python scripts/run_evaluation.py --live --out <tmp>`，**必须**看到：非 0 退出码（`EXIT_PREFLIGHT=2`）、stderr 里点名"Qdrant 不可达"并给出 `docker compose up -d` / `init_qdrant.py` 的启动方式、且 `<tmp>` 目录不存在或为空。若仍然 exit 0 或写出全 0 报告，说明守卫回归，必须阻断发布。
2. **样例黄金集此前不合约**（`responsibilities` / `claims` / `meta` / `basic.employment_type` / `hard_filters.degrees` 等必填字段缺失），已在本轮补齐，离线指标不变（macro R=0.6250 / P=0.3542 / F1=0.4250）。
3. **数据坐标系**：`macro` 是逐 query 平均（4 条），`micro` 是全局 TP/FP/FN 汇总；对外讲指标时必须说明用的是哪一个，别混。
## 六、前端界面自检（P5-V2 蓝灰版）

信息结构与外观都变了，发布前按这 6 条实测一遍（都在浏览器里点）：

1. **侧栏可回 + 五项**：点收起箭头后左侧留 10px 热区，鼠标移到最左缘自动展开回 262px；菜单只有「岗位管理 / 人才库 / 简历入库 / 匹配中心 / 评测与设置」，每项有图标，鼠标悬停出说明气泡，选中项蓝底加粗，左下角是「后端在线 v0.1.0」小绿点。
2. **岗位卡片 → 二级页**：首页是卡片（岗位名 + 薪资 + 年限/学历 + 浅蓝技能标签），点「查看 JD 详情」进独立页面，顶部「← 返回岗位列表」能回；页面上没有「选择岗位」下拉框。
3. **人才库是通讯录**：页面上没有 `st.dataframe` 表格；顶部按岗位切 tab，左侧 A-Z 索引只列有数据的字母，右列每个字母前有巨大浅灰字母，人物卡片含头像 / 姓名 / 投递岗位 / 匹配度进度条 / 大字 LLM 评分（未评分显示浅灰「未评分」），整卡 hover 边框变蓝。
4. **详情三件事**：能看到逐条判定 + 证据原文、能写并保存人工备注、能在线看简历原件（`GET /talent/{id}/resume` 走 BLOB）。
5. **配色不用脏色**：底色 `#F8FAFC`、卡片纯白、强调色只有 `#2563EB`；DevTools 里搜 `#F6F2E9`（米黄）、`Noto Serif`（宋体）、`#C8102E`（朱红）不应命中任何生效样式。
6. **顶部无装饰条**：页面顶部没有红/紫渐变条，hero 右下角没有红色光斑（`[data-testid="stDecoration"]`、`.atm-hero::after` 均已隐藏）。

补档与截图两条命令（可选）：

```cmd
.venv\Scripts\python.exe scripts\backfill_talent.py --dry-run
.venv\Scripts\python.exe scripts\capture_screenshots.py --out docs/screenshots
```

## 七、对外访问自检（局域网 / 公网 / 云端）

改前端或接口后按这 4 条过一遍，交付时末尾必须给【访问地址】三段：

1. **监听不是回环**：启动日志里是 `0.0.0.0:8502`；`Invoke-WebRequest http://<局域网IP>:8502/_stcore/health` 返回 200（不是只有 localhost 通）。
2. **地址全注入**：`pytest tests/test_web_deploy.py` 全绿——它同时守四件事：前端不再散落 `127.0.0.1`、`ATM_API_BASE_URL` / `ATM_PUBLIC_API_BASE_URL` 优先级、`config.toml` 的 `0.0.0.0` 与 XSRF 开关、两个穿透脚本存在且提到 `cloudflared`。
3. **隧道可用**：装了 `cloudflared` 后跑 `.\scripts\share_public.ps1`，脚本打印两条 trycloudflare 域名并自检 `https://api-xxx.trycloudflare.com/healthz` 为 200；手机 4G 打开前端域名能看到岗位卡片、能进人才详情看 PDF。收工 `-Stop`。
4. **云端降级说实话**：Streamlit Cloud 上后端不可达时，侧栏显示「后端离线」、岗位/人才库为空并给错误提示，**不允许出现编造的岗位或分数**；需要完整 Demo 就按 `docs/deploy.md` §5B 起公网后端。

