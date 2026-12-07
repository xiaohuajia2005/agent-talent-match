import base64
import io
from pathlib import Path

from PIL import Image

BASE = Path(r"C:\Users\qianzhou\Desktop\atm\docs\demo")
ASSETS = BASE / "assets"

FIGURES = [
    ("architecture.png", "系统分层框架：前端 → FastAPI → LangGraph 状态机 → 多路检索 → 模型 → 数据"),
    ("01-home-hero.png", "首页：一句话定位 + 能力标签 + 四个依赖服务的链路自检"),
    ("01b-home-flow.png", "首页下半部分：状态卡、两个自检按钮与建议的演示动线"),
    ("02-resume-upload.png", "简历上传：PDF 进、结构化候选人 + 4 路向量 + 原文分块出"),
    ("03-jd-library.png", "JD 录入 & 人才库检索：存量画像（技能 Top 8 / 城市分布 / 年限分档）"),
    ("04-talent-table.png", "人才库筛选与脱敏预览：按城市、技能、年限、关键词过滤"),
    ("05-recall.png", "解析 JD 与召回结果：硬过滤条件下推 + 召回指标 + 下一步入口"),
    ("06-candidates.png", "候选结果列表：分数、匹配标签、命中证据与待补强项"),
    ("07-verdicts.png", "匹配报告与人工审批：逐条要求判定 + 理由 + 证据数"),
    ("07-review-actions.png", "人工复核区：审批意见 + Approve / Reject / 打回重评"),
    ("08-report.png", "正式 MatchReport：最高分、均分、逐候选得分与风险标记"),
    ("09-eval.png", "评测面板：召回指标口径 + 精判质量快照"),
]


def embed(path: Path, width: int = 1080, quality: int = 84) -> str:
    image = Image.open(path).convert("RGB")
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def figure(name: str, caption: str) -> str:
    src = embed(ASSETS / name)
    return (
        '<figure class="shot">'
        f'<img src="{src}" alt="{caption}" />'
        f"<figcaption>{caption}</figcaption>"
        "</figure>"
    )


CSS = """
:root{
  --ink:#111827;--muted:#6B7280;--line:#E5E7EB;--soft:#F9FAFB;
  --accent:#2563EB;--ok:#067647;--warn:#B54708;
}
*{box-sizing:border-box}
body{margin:0;background:#F3F4F6;color:var(--ink);
  font-family:"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;line-height:1.7}
.page{max-width:940px;margin:36px auto;background:#fff;border:1px solid var(--line);
  border-radius:16px;padding:52px 60px 60px;box-shadow:0 1px 2px rgba(16,24,40,.04)}
.eyebrow{font-size:11.5px;letter-spacing:.16em;text-transform:uppercase;color:#98A2B3;font-weight:600}
h1{font-size:30px;margin:10px 0 8px;letter-spacing:-.01em}
.lede{color:var(--muted);font-size:14.5px;margin:0 0 22px;max-width:760px}
.meta{font-size:12px;color:var(--muted);border-top:1px solid var(--line);border-bottom:1px solid var(--line);
  padding:10px 0;display:flex;gap:22px;flex-wrap:wrap}
h2{font-size:19px;margin:44px 0 6px;padding-top:14px;border-top:1px solid var(--line)}
h2:first-of-type{border-top:0;padding-top:0}
h3{font-size:15.5px;margin:26px 0 4px}
p{margin:8px 0;font-size:14px}
.note{color:var(--muted);font-size:12.5px;margin:0 0 10px}
ul,ol{margin:8px 0 8px 20px;padding:0}
li{font-size:14px;margin:4px 0}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:22px 0 6px}
.kpi{border:1px solid var(--line);border-radius:12px;padding:14px 16px;background:var(--soft)}
.kpi .v{font-size:22px;font-weight:700;letter-spacing:-.02em}
.kpi .k{font-size:11.5px;color:var(--muted);margin-top:2px}
figure.shot{margin:14px 0 24px}
figure.shot img{width:100%;border:1px solid var(--line);border-radius:12px;display:block}
figcaption{font-size:12px;color:var(--muted);margin-top:8px;text-align:center}
table{width:100%;border-collapse:collapse;margin:12px 0 18px;font-size:13px}
th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{background:var(--soft);font-weight:600;font-size:12.5px;color:#374151}
code{background:var(--soft);border:1px solid var(--line);border-radius:5px;padding:1px 5px;font-size:12px}
.callout{border-left:3px solid var(--accent);background:#EFF6FF;border-radius:0 10px 10px 0;
  padding:12px 16px;margin:14px 0;font-size:13.5px}
.callout.warn{border-color:#FEDF89;background:#FFFAEB}
.footer{margin-top:44px;border-top:1px solid var(--line);padding-top:14px;font-size:12px;color:var(--muted)}
@media print{body{background:#fff}.page{box-shadow:none;border:0;margin:0;padding:0}h2{break-after:avoid}figure.shot{break-inside:avoid}}
"""

HTML = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>AI 人才匹配 Agent · 功能演示报告</title>
<style>{CSS}</style>
</head>
<body>
<div class="page">
  <div class="eyebrow">agent-talent-match · demo report</div>
  <h1>AI 人才匹配 Agent｜简历-JD 可解释匹配</h1>
  <p class="lede">一份面向 GitHub 访客与面试官的功能演示报告：把"从简历堆里找人、判断人岗是否匹配"拆成一条可验证的链路——结构化、多路召回、逐条判定、证据回查、人工审批、加权报告。</p>
  <div class="meta">
    <span>版本：commit 68e92a5（P5 前端重构）</span>
    <span>演示环境：Windows 本地真实链路</span>
    <span>技术栈：FastAPI · Qdrant · LangGraph · Ollama bge-m3 · DeepSeek Flash · Streamlit</span>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="v">6</div><div class="k">前端页面（上传 / 检索 / 候选 / 审批 / 报告 / 评测）</div></div>
    <div class="kpi"><div class="v">4 路</div><div class="k">命名向量召回，RRF 融合排序</div></div>
    <div class="kpi"><div class="v">16 条</div><div class="k">示例链路里的逐条要求判定</div></div>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="v">96.00</div><div class="k">示例岗位的最高匹配分（2 名候选人）</div></div>
    <div class="kpi"><div class="v">259 passed</div><div class="k">pytest 全量用例（另有 4 skipped）</div></div>
    <div class="kpi"><div class="v">0 ERROR</div><div class="k">契约校验 <code>validate_contracts.py</code>（WARN 0）</div></div>
  </div>

  <h2>一、系统分层框架</h2>
  <p class="note">从上到下：演示前端只调用 HTTP 接口，不碰数据库；编排层的"人工闸门"是 LangGraph 图里的一个节点，不是前端弹窗。</p>
  {figure(*FIGURES[0])}
  <p>整条数据流可以压成一句话：<strong>PDF → 解析结构体 + 原文分块 → 4 路命名向量写库 → JD 结构化 + 硬过滤下推 → 多路检索 + RRF → LLM 逐条判定 + 证据回查 → SQLite checkpoint 挂起 → 人工 approve → 正式加权报告。</strong></p>

  <h2>二、六个页面分别解决什么问题</h2>
  <p class="note">每页顶部都有一行功能说明，陌生访客不需要背景知识也能知道"这一页能干什么"。</p>

  <h3>2.1 首页：30 秒判断链路是否可用</h3>
  {figure(*FIGURES[1])}
  <ul>
    <li>四张状态卡各自带一句职责：FastAPI 业务接口服务 / Qdrant 向量库 / Ollama bge-m3 向量化模型 / LLM 要求判定与证据抽取。</li>
    <li>"重新检测"实时打 <code>/healthz</code>，另外两个按钮会真跑一次 embedding 与一次极小解析请求，而不是只显示绿灯。</li>
    <li>架构、打分口径、启动顺序收在折叠块里，首屏只留结论。</li>
  </ul>
  {figure(*FIGURES[2])}

  <h3>2.2 简历上传：新增入库</h3>
  {figure(*FIGURES[3])}
  <ul>
    <li>上传即入库：解析成结构化候选人 → 4 路向量 → 切分原文片段（chunks），片段就是后面证据引用的落点。</li>
    <li>右侧固定说明"这一步产出了什么"，避免上传完不知道发生了什么。</li>
  </ul>

  <h3>2.3 JD 录入 &amp; 人才库检索：两件事被明确区分</h3>
  {figure(*FIGURES[4])}
  <ul>
    <li>上半部分是人才库存量画像：总量、平均年限、技能 Top 8、城市分布、年限分档。</li>
    <li>后端契约没有"列出人才库"接口，这里是前端只读 scroll <code>candidates_v1</code> 聚合出来的：不写库、不改 schema，Qdrant 不可用时自动降级不挡主链路。</li>
  </ul>
  {figure(*FIGURES[5])}
  <ul>
    <li>表格脱敏：只给 <code>C-后 4 位</code> 编号、岗位意向、城市、年限、技能标签、入库时间，不展示姓名与完整 ID。</li>
    <li>筛选支持城市 / 技能 / 最低年限 / 关键词四维组合。</li>
  </ul>
  {figure(*FIGURES[6])}
  <ul>
    <li>JD 原文先过 LLM 结构化（requirements + 硬过滤 + 下推目标），再用于召回与精判。</li>
    <li>硬过滤在 Qdrant 侧先过滤（城市 / 年限 / 学历 / 必备技能），再算相似度，避免"先召回再丢弃"。</li>
  </ul>

  <h3>2.4 候选结果列表：一眼看出哪里匹配、哪里缺失</h3>
  {figure(*FIGURES[7])}
  <ul>
    <li>每条卡片三栏：左侧大号分数 + 匹配标签，中间是编号 / 城市 / 年限 / RRF / 技能 / 判定计数，右侧是两条命中证据的原文引用。</li>
    <li>证据全部带"已回查"标记与字符偏移，点开可看逐条要求判定、权重与贡献分。</li>
    <li>没通过精判时会显示"待评"，不会拿 0 分冒充结论。</li>
  </ul>

  <h3>2.5 匹配报告与人工审批：模型只给结论，人去采信</h3>
  {figure(*FIGURES[8])}
  {figure(*FIGURES[9])}
  <ul>
    <li>审批是三个明确动作：Approve 定稿（写后端报告库）、Reject 记录拒绝理由、打回重评（带反馈让模型重跑，上限 2 次）。</li>
    <li>审批动作写入留痕表（时间 / 决策 / 说明 / 会话 / 报告），刷新页面不丢。</li>
    <li>说明一句实话：后端审批契约只有 <code>approve</code> / <code>re_evaluate</code>，所以 Reject 目前是前端留痕、不改会话状态；要让模型带反馈重跑请用"打回重评"。</li>
  </ul>
  {figure(*FIGURES[10])}
  <ul>
    <li>正式报告给出最高分、均分、逐候选得分与等级、覆盖率、证据命中、风险标记，并可直接下载 JSON。</li>
    <li>打分口径写在页面上：<code>weighted_average_v1</code>，MET=1.0 / PARTIALLY_MET=0.5 / UNMET=0，分母为计入打分的要求数。</li>
  </ul>

  <h3>2.6 评测面板：批量验证召回与打分</h3>
  {figure(*FIGURES[11])}
  <ul>
    <li>左栏讲清楚两类指标："找得全不全"（Recall / Precision / F1）与"判得准不准"（降级率、证据命中率、人工复核比例）。</li>
    <li>结果页直接读 <code>eval/reports/*.json</code>，运行页可以一键触发一次评测。</li>
  </ul>

  <h2>三、这条链路是真跑出来的</h2>
  <p class="note">下面所有 id 都来自本次演示的真实请求，不是占位符。</p>
  <table>
    <thead><tr><th style="width:15%">步骤</th><th style="width:26%">接口</th><th>观测结果</th></tr></thead>
    <tbody>
      <tr><td>解析 JD</td><td><code>POST /jobs/parse</code></td><td><code>job-web-92d4333d</code>：高级后端工程师（AI 应用方向）· 杭州 · 8 条要求；硬过滤 城市=杭州/上海/合肥、年限≥3、学历=BACHELOR、必备技能 Python/FastAPI/Qdrant/Milvus/LLM</td></tr>
      <tr><td>多路召回</td><td><code>POST /match/recall</code></td><td>召回 2 人：C-0456（杭州 · 6 年 · RRF 0.0653）、C-4F93（上海 · 3 年 · RRF 0.0648）；4 路向量均有命中</td></tr>
      <tr><td>逐条精判</td><td><code>POST /match/analyze/{{job_id}}</code></td><td>会话 <code>thread-e6d71686a717</code>：16 条判定 = 满足 10 / 部分满足 2 / 证据不足 4；每条 MET 都带已回查的原文引用与偏移</td></tr>
      <tr><td>人工审批</td><td><code>POST /match/review/{{thread_id}}</code></td><td>approve → 报告 <code>rep-e2dec426f159</code>，状态 FINALIZED</td></tr>
      <tr><td>正式报告</td><td><code>GET /match/reports/{{report_id}}</code></td><td>最高分 96.00、均分 95.12；覆盖率 100% / 52%；证据命中 9/9、5/5；弱候选带风险标记 <code>MUST_HAVE_UNKNOWN:req-002/004/005/006</code></td></tr>
    </tbody>
  </table>
  <div class="callout">为什么"可解释"值得单独讲：报告里每一条 MET 都能点回到简历原文的那一句，带 chunk id 与字符偏移；LLM 编不出来的证据，回查会把它标成"未通过回查"，而不会静默进分。</div>

  <h2>四、评测与质量</h2>
  <table>
    <thead><tr><th style="width:26%">指标</th><th style="width:20%">本次取值</th><th>读法</th></tr></thead>
    <tbody>
      <tr><td>Recall@10 / Precision / F1</td><td>1.0 / 0.5 / 0.667</td><td>黄金集只有 1 条 query、2 个候选，精准率 0.5 是"召回了 2 个、其中 1 个是标的"</td></tr>
      <tr><td>精判降级率（UNKNOWN 占比）</td><td>10%</td><td>模型拿不到证据时降级而不是硬判，这个数字越低越好</td></tr>
      <tr><td>证据命中率</td><td>100%</td><td>所有 MET 引用都通过了 exact-match 回查</td></tr>
      <tr><td>人工复核比例</td><td>0%</td><td>本次样例不触发 needs_manual_check</td></tr>
      <tr><td>测试与契约</td><td>259 passed / 4 skipped；契约 0 ERROR / 0 WARN</td><td>契约校验脚本与 pytest 均保持绿色，前端重构未触碰后端</td></tr>
    </tbody>
  </table>

  <h2>五、当前局限（如实写）</h2>
  <ol>
    <li><strong>CPU embedding 慢</strong>：bge-m3 跑在 CPU 上，首次加载约 10s，单份简历入库 10–20s，演示要留足时间。</li>
    <li><strong>无鉴权、无 HTTPS</strong>：只能本机或内网演示，对外试用前必须补。</li>
    <li><strong>精判同步阻塞</strong>：一次 analyze 3–5 人约 30–90s，前端只能转圈等，没有任务队列与轮询。</li>
    <li><strong>黄金集太小</strong>：只有 1 条真实 query，F1 的参考价值有限，需要扩到 ≥100 条才有统计意义。</li>
    <li><strong>打分口径要配着覆盖率看</strong>：UNKNOWN 不进分母，所以覆盖率只有 52% 的候选人仍拿到 94.24 分——这是口径选择，不是 bug，但对外解释时必须先说覆盖率、再说分数。</li>
    <li><strong>Reject 仅前端留痕</strong>：后端契约没有 reject 分支，拒绝不改会话状态。</li>
  </ol>

  <h2>六、后续 Roadmap（引用 docs/backlog.md）</h2>
  <table>
    <thead><tr><th style="width:16%">编号</th><th style="width:42%">事项</th><th style="width:10%">优先级</th><th>备注</th></tr></thead>
    <tbody>
      <tr><td>P4-05</td><td>CI：lint + pytest + 契约校验 + Qdrant 集成测试</td><td>P1</td><td>目前靠本地脚本，缺流水线</td></tr>
      <tr><td>P1-08 / P4-06</td><td>黄金集扩到 ≥100 条 query，<code>--live</code> 常态化回归</td><td>P1</td><td>当前仅 1 条真实 query</td></tr>
      <tr><td>P2-06</td><td>抽样 50 份报告人工核对幻觉率</td><td>P1</td><td>目标：无证据结论为 0</td></tr>
      <tr><td>P3-05</td><td>基础鉴权与限流</td><td>P2</td><td>对外试用前必做</td></tr>
      <tr><td>P4-01 / P4-02</td><td>指标看板完善 + badcase 回流与回归集扩充</td><td>P2</td><td>评测面板已覆盖部分展示</td></tr>
      <tr><td>P5-10</td><td>批量评分异步化（任务队列 + 前端轮询）</td><td>P3</td><td>解决同步阻塞</td></tr>
      <tr><td>P5-11</td><td>报告导出（PDF / 分享链接）</td><td>P3</td><td>当前仅 JSON 下载</td></tr>
    </tbody>
  </table>

  <h2>七、这套截图/录屏怎么用</h2>
  <ul>
    <li><strong>首图</strong>：首页 hero + 四张状态卡（本报告第 2.1 节第一张），能在一屏里说清"这是什么 + 现在能跑"。</li>
    <li><strong>90 秒录屏脚本</strong>：首页自检 → 上传一份简历 → 解析 JD → 检索人才库 → 召回 + 精判 → 候选卡片 → Approve → 报告指标 → 评测面板。</li>
    <li><strong>三个局部特写</strong>：候选卡（分数 + 两条证据原文）、审批三按钮、报告 metric 区（96.00 / 95.12）。</li>
    <li><strong>镜头里别展开</strong>：原始报告 JSON、健康检查原始响应、结构化结果全量 JSON——这些是排障用的，讲解时提一句"折叠在下面"即可。</li>
    <li><strong>讲解顺序建议</strong>：先说"人工闸门是图里的节点"，再说"每条结论都能点回原文"，最后说"分数可复算"。这三点是这套系统和其他简历筛选工具的分水岭。</li>
  </ul>

  <div class="footer">
    报告生成于 2026-12-07 · 截图来自本地真实运行（Qdrant 6333 / Ollama 11434 / FastAPI 8080 / Streamlit 8502）<br>
    数据：candidates_v1 4 points · chunks_v1 5 points · jobs_v1 2 points；测试 259 passed / 4 skipped；契约 0 ERROR / 0 WARN
  </div>
</div>
</body>
</html>
"""

out = BASE / "功能演示报告.html"
out.write_text(HTML, encoding="utf-8")
print("written", out, round(out.stat().st_size / 1024 / 1024, 2), "MB")
