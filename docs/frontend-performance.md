# 前端性能：缓存、阶段反馈与重绘审计

这页记录 Streamlit 演示层的性能补丁（P8），以及「为什么这么改」。

## 1. 问题在哪

Streamlit 的模型是「每次交互整页脚本重跑」。改之前的状态：

| 现象 | 根因 | 代价 |
| --- | --- | --- |
| 点一下侧栏/筛选，页面卡 1–2 秒 | 岗位页每次 rerun 都发 `GET /jobs`，再为每个岗位发一次 `GET /match/reports?job_id=`（N+1） | 6 个岗位 ≈ 7 次 HTTP/次点击 |
| 点「智能匹配 / 精判」后页面像死了 | `st.spinner` 只有一个转圈，阻塞在 `POST /match/analyze` 上 20–60 秒 | 用户不知道是在跑还是在挂 |
| 「已保存」一闪而过 | `st.success()` 后面紧跟 `st.rerun()`，提示随重跑消失 | 误以为没保存 |
| 人才详情每次都下载 PDF 字节 | `st.pdf(api.resume_bytes(...))` 走服务端转发 | 上云白上：仍占本机上行带宽 |

## 2. 缓存（`app/web/cache.py`）

只缓存**只读**接口，写操作一律直连后端。

| 函数 | 接口 | TTL | 用在哪 |
| --- | --- | --- | --- |
| `jobs()` | `GET /jobs` | 60s | 岗位列表 |
| `job(job_id)` | `GET /jobs/{id}` | 60s | 岗位详情 |
| `talent()` | `GET /talent` | 60s | 人才库列表 |
| `talent_detail(cid)` | `GET /talent/{id}` | 60s | 人才详情 |
| `reports(job_id, limit)` | `GET /match/reports` | 30s | 岗位卡片报告数、审批页 |
| `report(report_id)` | `GET /match/reports/{id}` | 30s | 正式报告 |
| `session(thread_id)` | `GET /match/sessions/{id}` | 30s | 精判会话 |
| `health() / qdrant() / ollama()` | 探针 | 10s | 首页/设置页链路状态 |

约定：

- 缓存键 = `base_url + timeout + 业务参数`，切换后端地址不会串数据；
- 失败不写缓存（`ApiError` 会原样抛出，下次还会重试）；
- 写操作（上传简历、保存备注、JD 入库、审批、重评）成功后调 `invalidate()` 全清；
- 「重新检测」只调 `invalidate_probes()`，不动列表缓存。

实测（`AppTest` 连真后端跑两次首页，数后端访问日志）：

| 渲染 | 新增 `GET /jobs` | 新增 `GET /match/reports` |
| --- | --- | --- |
| 第 1 次（冷启动） | 1 | 2（每个岗位一次） |
| 第 2 次（模拟点击导致的整页重跑） | **0** | **0** |

侧栏那个「后端在线 v0.1.0」探针故意不缓存：它要反映此刻的存活状态，10 秒的滞后反而误导。

## 3. 阶段反馈（`app/web/progress.py` + 各页面）

`st.spinner()` 已全部替换为 `st.status()`。阻塞调用丢进线程池，主线程每 0.4 秒把
「已等 12s」刷到状态标题上——**不猜百分比，只报真实耗时与真实阶段**。

| 动作 | 阶段文案 | 依据 |
| --- | --- | --- |
| 解析 JD | 提交原文 → 正在请求 LLM 解析 → 结构化完成 | 单次 `POST /jobs/parse` |
| JD 入库 | 写 Qdrant → 已入库 N 个原文块 | 单次 `POST /jobs/ingest` |
| 检索人才库 | JD→查询向量 → 硬过滤+多路召回+RRF → 融合排序 | 单次 `POST /match/recall` |
| 召回 + 精判 | ① 召回已就绪（复用上一步结果）→ ② 正在请求 LLM 逐条精判（已等 Ns）→ ③ 证据回查+打分+报告草稿 | 单次 `POST /match/analyze`；① 的结果是真实的既有召回 |
| 简历入库 | 文本抽取+契约校验 → 4 路向量化 → 原文切块 | 单次 `POST /resumes/ingest` |
| 审批 / 重评 | 写留痕 → 定稿+构建报告 / 带反馈重跑 → 刷新 | 单次 `POST /match/review` |
| live 评测 | 召回黄金集 → 跑 run_evaluation.py → 写产物 → 汇总指标 | 两个子进程 |

「已保存」「已入库」「自检通过」这类一次性提示改成 `flash()/show_flash()`：
先写 `session_state`，重跑后在目标页显示一次，不再一闪就没。

## 4. 重绘审计（`st.rerun`）

逐条看过全部 28 处 `st.rerun()`，结论：**没有死循环**，全部位于 `if 按钮:` 分支内
（`report.py` 的「刷新」与「加载会话」看似在 with 块里，实际缩进在 if 内）。

保留的必要重绘：页面跳转（`session_state["page"]`）、列表↔详情切换、筛选后按钮态更新、
写操作后刷新数据。这次额外做的两件事：

- 写操作后先 `invalidate()` 再 `rerun`，避免重绘后仍读到旧缓存；
- 一次性提示改 `flash`，避免「重绘把提示冲掉」。

没有引入 `st.fragment`：这些重绘都伴随整页数据变化（换页/换筛选），局部重绘省不了请求，
反而增加状态分裂风险。

## 5. 依赖审计

`requirements.txt` 现状：**没有 torch / transformers / sentence-transformers**。

- bge-m3 跑在 Ollama 里（`EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1`），后端只发 HTTP；
- `build_embedding_client()` 只构造一个轻量 HTTP 客户端（不加载模型），且
  `IngestPipeline` 由 `get_pipeline()` 单例持有，不会每请求重建；
- 前端唯一的「重」库是 `pandas`（随 streamlit 一起装），用于 `st.bar_chart` 与 `st.dataframe`。

因此没有可删的大依赖；若要进一步瘦身，只能把 `streamlit[pdf]` 换成纯 iframe 预览，
但那会牺牲页面内 PDF 阅读体验，暂不做。

## 6. 顺带修掉的一处带宽浪费

人才详情页原来无条件 `api.resume_bytes()` 拉整份 PDF 再 `st.pdf()` 渲染。
现在按记录形态分流：

- `object_key` 非空（原件在云）→ 直接 iframe 打后端 `/talent/{id}/resume`，
  浏览器自己跟 302 去对象存储，服务端不碰字节；下载按钮用 `st.link_button` 同样直连；
- 无 `object_key`（本地 BLOB / 老数据）→ 保持原 `st.pdf` + 下载字节；
- 云端预览打不开 → 折叠块里给「加载中转预览」兜底，**必须点一下才拉字节**
  （`st.expander` 的正文在服务端照样执行，无条件放 `st.pdf` 等于每次进详情都下载一遍，
  直连就白做了——这是本轮实测抓到的返工点）。

实测（AppTest + 后端访问日志）：进人才详情页 `/resume` 请求增量 = 0；点「加载中转预览」后 = 1。

## 7. 怎么验证

```powershell
# 1) 单测：缓存命中、换地址不串缓存、失败不缓存、长任务状态刷新
.\.venv\Scripts\python.exe -m pytest tests\test_web_cache.py -q

# 2) 起前后端，打开页面点两次侧栏，观察后端日志里 GET /jobs 的次数不再随点击增长
Get-Content "$env:TEMP\atm-api.out.log" -Tail 40
```
