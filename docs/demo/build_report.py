import base64
import io
from pathlib import Path

from PIL import Image

BASE = Path(r"C:\Users\qianzhou\Desktop\atm\docs\demo")
ASSETS = BASE / "assets"

FIGURES = {
    "arch": ("architecture.png", "系统分层框架：演示前端 → FastAPI → LangGraph 状态机 → 多路检索 → 模型 → 数据"),
    "home": ("p5b-home.png", "首页：hero + 能力标签 + 六步步骤条 + 四个依赖服务的链路状态卡"),
    "resume": ("p5b-resume.png", "简历上传：PDF 进，结构化候选人 + 4 路向量 + 原文分块出"),
    "jd": ("p5b-jd.png", "JD 录入 & 人才库检索：存量画像（技能 Top 8 / 城市分布 / 年限分档）"),
    "candidates": ("p5b-candidates-filled.png", "候选结果列表：召回后、精判前的候选卡（判定为「待评」，不拿 0 分冒充结论）"),
    "report": ("p5b-report.png", "匹配报告与人工审批：会话上下文 + 六步步骤条（当前=报告，前面四步显示为已完成）"),
    "verdicts": ("p5b-report-req.png", "逐条判定：MET / PARTIALLY_MET / UNKNOWN 徽章 + 理由 + 权重与贡献分"),
    "mark": ("p5b-report-mark.png", "展开「看原文」：<mark> 高亮命中的简历原文片段 + 已回查徽章"),
    "eval": ("p5b-eval.png", "质量指标区：证据核验通过率 / 判定准确率 / 平均时延 / verified 分布"),
    "noassets": ("p5b-degrade-noassets.png", "降级一 · 素材缺失：hero 退化为 CSS 渐变，步骤条无图标仍完整，页面不崩"),
    "noeval": ("p5b-degrade-noeval.png", "降级二 · 评测未接入：四张指标卡全部显示「数据未接入」并给出原因"),
    "noevid": ("p5b-degrade-noevidence.png", "降级三 · 证据缺失：插画 + 明确文案 + UNKNOWN / 未通过回查 双徽章"),
}


def embed(path: Path, width: int = 1080, quality: int = 84) -> str:
    image = Image.open(path).convert("RGB")
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def figure(key: str) -> str:
    name, caption = FIGURES[key]
    src = embed(ASSETS / name)
    return (
        '<figure class="shot">'
        f'<img src="{src}" alt="{caption}" />'
        f"<figcaption>{caption}</figcaption>"
        "</figure>"
    )


CSS = """
:root{
  --ink:#14213D;--muted:#5C6B8A;--line:#E4DDCE;--soft:#FBF8F1;
  --navy:#0B3D91;--crimson:#C8102E;--paper:#F6F2E9;
}
*{box-sizing:border-box}
body{margin:0;background:#EDE7DA;color:var(--ink);
  font-family:"Noto Sans SC","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.75}
.page{max-width:960px;margin:32px auto;background:#fff;border:1px solid var(--line);
  border-radius:16px;padding:52px 60px 56px;box-shadow:0 2px 10px rgba(20,33,61,.06)}
.eyebrow{font-size:11.5px;letter-spacing:.18em;text-transform:uppercase;color:#98A2B3;font-weight:600}
h1{font-family:"Noto Serif SC",Georgia,serif;font-size:30px;margin:10px 0 8px;letter-spacing:-.01em;color:var(--navy)}
.lede{color:var(--muted);font-size:14.5px;margin:0 0 20px;max-width:780px}
.meta{font-size:12px;color:var(--muted);border-top:1px solid var(--line);border-bottom:1px solid var(--line);
  padding:10px 0;display:flex;gap:20px;flex-wrap:wrap}
h2{font-family:"Noto Serif SC",Georgia,serif;font-size:20px;margin:44px 0 6px;padding-top:14px;
  border-top:1px solid var(--line);color:var(--navy)}
h2:first-of-type{border-top:0;padding-top:0}
h3{font-size:15.5px;margin:26px 0 4px;color:var(--navy)}
h3::before{content:"";display:inline-block;width:4px;height:14px;background:var(--navy);
  margin-right:8px;vertical-align:-2px;border-radius:1px}
p{margin:8px 0;font-size:14px}
.note{color:var(--muted);font-size:12.5px;margin:0 0 10px}
ul,ol{margin:8px 0 8px 20px;padding:0}
li{font-size:14px;margin:4px 0}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:18px 0 6px}
.kpi{border:1px solid var(--line);border-radius:12px;padding:14px 16px;background:var(--soft)}
.kpi .v{font-size:22px;font-weight:700;letter-spacing:-.02em;color:var(--navy)}
.kpi .k{font-size:11.5px;color:var(--muted);margin-top:2px}
figure.shot{margin:14px 0 24px}
figure.shot img{width:100%;border:1px solid var(--line);border-radius:12px;display:block}
figcaption{font-size:12px;color:var(--muted);margin-top:8px;text-align:center}
table{width:100%;border-collapse:collapse;margin:12px 0 18px;font-size:13px}
th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{background:var(--soft);font-weight:600;font-size:12.5px;color:#374151}
code{background:var(--soft);border:1px solid var(--line);border-radius:5px;padding:1px 5px;font-size:12px}
.callout{border-left:3px solid var(--navy);background:#F2F5FC;border-radius:0 10px 10px 0;
  padding:12px 16px;margin:14px 0;font-size:13.5px}
.callout.warn{border-color:var(--crimson);background:#FDF2F4}
.badge{display:inline-block;font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid;
  font-weight:600;vertical-align:1px}
.b-met{color:#0B6B4F;background:#EAF5EF;border-color:#9FD3BC}
.b-part{color:#8A5A00;background:#FBF3E2;border-color:#E3C88A}
.b-unk{color:#5C6B8A;background:#F1F3F7;border-color:#C9D1E0}
.b-bad{color:var(--crimson);background:#FDF2F4;border-color:#E8B4BD}
.footer{margin-top:44px;border-top:1px solid var(--line);padding-top:14px;font-size:12px;color:var(--muted)}
@media print{body{background:#fff}.page{box-shadow:none;border:0;margin:0;padding:0}
  h2{break-after:avoid}figure.shot{break-inside:avoid}}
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
  <p class="lede">一份面向 GitHub 访客与面试官的功能演示报告：把"从简历堆里找人、判断人岗是否匹配"拆成一条可验证的链路——结构化、多路召回、逐条判定、证据回查、人工审批、加权报告。前端本轮已统一为学术机构官网风格。</p>
  <div class="meta">
    <span>版本：P5 视觉增强补丁（学术机构官网风格）</span>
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
    <div class="kpi"><div class="v">275 passed</div><div class="k">pytest 全量用例（另有 4 skipped）</div></div>
    <div class="kpi"><div class="v">0 ERROR</div><div class="k">契约校验 <code>validate_contracts.py</code>（WARN 0）</div></div>
  </div>

  <h2>一、系统分层框架</h2>
  <p class="note">从上到下：演示前端只调用 HTTP 接口，不碰数据库；编排层的"人工闸门"是 LangGraph 图里的一个节点，不是前端弹窗。</p>
  {figure("arch")}
  <p>整条数据流压成一句话：<strong>PDF → 解析结构体 + 原文分块 → 4 路命名向量写库 → JD 结构化 + 硬过滤下推 → 多路检索 + RRF → LLM 逐条判定 + 证据回查 → SQLite checkpoint 挂起 → 人工 approve → 正式加权报告。</strong></p>
  <p>前端在这张图里只是最上面的一层薄壳：所有判定、打分、回查都在后端完成，页面负责"把结论和它的出处一起摆出来"。</p>

  <h2>二、视觉系统：一套色板管六个页面</h2>
  <p class="note">规范先落文档，再落代码；六个页面不各写一套样式。</p>
  <table>
    <thead><tr><th style="width:22%">令牌</th><th style="width:26%">取值</th><th>用法</th></tr></thead>
    <tbody>
      <tr><td>主色</td><td><code>#0B3D91</code> 深蓝</td><td>标题、hero 渐变、主按钮、步骤条已完成态</td></tr>
      <tr><td>警示色</td><td><code>#C8102E</code> 朱红</td><td>仅当前步骤、<code>verified=False</code> 徽章、风险标记</td></tr>
      <tr><td>底色 / 卡片</td><td><code>#F6F2E9</code> / <code>#FFFFFF</code></td><td>米白页面底 + 纯白卡片，靠阴影与 1px 边界分层</td></tr>
      <tr><td>字体</td><td>标题 Noto Serif SC / 正文 Noto Sans SC</td><td>离线优先，不引外链；标题衬线、正文无衬线</td></tr>
      <tr><td>圆角 / 间距</td><td>4 / 10 / 16 / 999px；4·8·12·16·24·32·48</td><td>卡片 16px，徽章 999px，分区之间 32px</td></tr>
    </tbody>
  </table>
  <p>落点：<code>docs/frontend-style.md</code>（规范）、<code>.streamlit/config.toml</code>（主题色）、<code>assets/css/global.css</code>（唯一全局样式）。页面组件只输出结构，不输出样式。</p>

  <h2>三、六个页面分别解决什么问题</h2>
  <p class="note">每页统一骨架：hero（背景图 + 渐变 + HTML 文字）→ 一句话说明 → 主操作 → 结果卡片；顶部固定六步步骤条，当前步骤朱红。</p>

  <h3>3.1 首页：30 秒判断链路是否可用</h3>
  {figure("home")}
  <ul>
    <li>四张状态卡各自带一句职责：FastAPI 业务接口 / Qdrant 向量库 / Ollama bge-m3 / LLM 判定与证据抽取。</li>
    <li>窄视口自动折成两列，不会把"向量库，存放简历、岗位片段"挤成一列竖字。</li>
    <li>"重新检测"实时打 <code>/healthz</code>；另外两个按钮会真跑一次 embedding 与一次极小解析请求，而不是只显示绿灯。</li>
  </ul>

  <h3>3.2 简历上传：新增入库</h3>
  {figure("resume")}
  <ul>
    <li>上传即入库：解析成结构化候选人 → 4 路向量 → 切分原文片段（chunks），片段是后面证据引用的落点。</li>
    <li>右侧固定说明"这一步产出了什么"，避免上传完不知道发生了什么。</li>
  </ul>

  <h3>3.3 JD 录入 &amp; 人才库检索：两件事被明确区分</h3>
  {figure("jd")}
  <ul>
    <li>上半部分是人才库存量画像：总量 3 份、平均 5.3 年、城市 3 个、技能标签 15 个，外加技能 Top 8 与城市分布。</li>
    <li>后端契约没有"列出人才库"接口，这里是前端只读 <code>scroll candidates_v1</code> 聚合出来的：不写库、不改 schema；Qdrant 不可用时面板降级为提示，不挡主链路。</li>
    <li>表格脱敏：只给 <code>C-后 4 位</code> 编号、岗位意向、城市、年限、技能标签、入库时间。</li>
    <li>JD 原文先过 LLM 结构化（requirements + 硬过滤 + 下推目标），硬过滤在 Qdrant 侧先过滤（城市 / 年限 / 学历 / 必备技能），再算相似度。</li>
  </ul>

  <h3>3.4 候选结果列表：精判前不拿 0 分冒充结论</h3>
  {figure("candidates")}
  <ul>
    <li>召回后、精判前的卡片如实显示"待评"，同时给出 RRF 分、城市、年限、技能标签，并提示下一步动作。</li>
    <li>精判完成后同一页显示分数、匹配标签、判定计数与命中证据的原文引用。</li>
    <li>召回为空时不白屏：插画 + "召回需要一份结构化 JD" + 直达入口。</li>
  </ul>

  <h3>3.5 匹配报告与人工审批：模型只给结论，人去采信</h3>
  {figure("report")}
  {figure("verdicts")}
  <ul>
    <li>每条要求一行：判定徽章 <span class="badge b-met">MET</span> <span class="badge b-part">PARTIALLY_MET</span> <span class="badge b-unk">UNKNOWN</span> + 要求原文 + 理由 + 权重 / 贡献分。</li>
    <li>置信度统一标注"数据未接入"——后端与 schema 都没有 <code>confidence</code> 字段，页面不编造。</li>
    <li>审批是三个明确动作：Approve 定稿（写后端报告库）、Reject 记录拒绝理由、打回重评（带反馈让模型重跑，上限 2 次）。</li>
    <li>说明一句实话：后端审批契约只有 <code>approve</code> / <code>re_evaluate</code>，所以 Reject 是前端留痕、不改会话状态。</li>
  </ul>
  {figure("mark")}
  <ul>
    <li>点开"看原文"，命中的简历片段用 <code>&lt;mark&gt;</code> 高亮，并标注 <span class="badge b-met">已回查</span> 与 chunk id / 字符偏移。</li>
    <li>未通过回查的证据会换成 <span class="badge b-bad">未通过回查</span> 警示徽章 + 降级说明，绝不静默进分。</li>
    <li>正式报告给最高分、均分、覆盖率、证据命中、风险标记，打分口径 <code>weighted_average_v1</code> 写在页面上，分数可复算。</li>
  </ul>

  <h3>3.6 评测面板：只填有出处的数字</h3>
  {figure("eval")}
  <ul>
    <li>质量指标区四张卡：证据核验通过率、判定准确率、平均时延、verified 分布。</li>
    <li>数据来自会话或 <code>eval/reports/*.json</code>；拿不到就写"数据未接入"并注明是哪条 backlog（P2-06 缺人工标注黄金集、P5-10 未采集逐次耗时）。</li>
    <li>下方是召回指标（Recall / Precision / F1）与精判质量快照（降级率、证据命中率、人工复核比例）。</li>
  </ul>

  <h2>四、降级：三种"没数据"也必须说清楚</h2>
  <p class="note">下面三张图是真把素材目录、评测产物移走、以及无回查证据时的手测截图，不是设计稿。</p>
  {figure("noassets")}
  {figure("noeval")}
  {figure("noevid")}
  <ul>
    <li><strong>素材缺失</strong>：hero 退化为 CSS 渐变，步骤条无图标但结构完整，空态不渲染 <code>&lt;img&gt;</code> 并把网格退成单列，页面不崩。</li>
    <li><strong>评测未接入</strong>：四张指标卡全部"数据未接入"+ 原因，不出现任何假数字。</li>
    <li><strong>证据缺失</strong>：插画 + 明确文案 + 下一步动作，同时打 UNKNOWN 与"未通过回查"双徽章。</li>
  </ul>

  <h2>五、这条链路是真跑出来的</h2>
  <p class="note">下面所有 id 都来自本次演示的真实请求，不是占位符。</p>
  <table>
    <thead><tr><th style="width:15%">步骤</th><th style="width:26%">接口</th><th>观测结果</th></tr></thead>
    <tbody>
      <tr><td>解析 JD</td><td><code>POST /jobs/parse</code></td><td><code>job-web-92d4333d</code>：高级后端工程师（AI 应用方向）· 杭州；硬过滤 城市=杭州/上海/合肥、年限≥3、学历=BACHELOR、必备技能 Python/FastAPI/向量数据库/Qdrant/LLM</td></tr>
      <tr><td>多路召回</td><td><code>POST /match/recall</code></td><td>召回 2 人：C-0456（杭州 · 6 年 · RRF 0.0656）、C-4F93（上海 · 3 年 · RRF 0.0645）；4 路向量均有命中</td></tr>
      <tr><td>逐条精判</td><td><code>POST /match/analyze/{{job_id}}</code></td><td>会话 <code>thread-e6d71686a717</code>：16 条判定 = 满足 10 / 部分满足 2 / 证据不足 4；每条 MET 都带已回查的原文引用与偏移</td></tr>
      <tr><td>人工审批</td><td><code>POST /match/review/{{thread_id}}</code></td><td>approve → 报告 <code>rep-e2dec426f159</code>，状态 FINALIZED</td></tr>
      <tr><td>正式报告</td><td><code>GET /match/reports/{{report_id}}</code></td><td>最高分 96.00、均分 95.12；覆盖率 100% / 52%；证据命中 9/9、5/5；弱候选带风险标记 <code>MUST_HAVE_UNKNOWN:req-002/004/005/006</code></td></tr>
    </tbody>
  </table>
  <div class="callout">为什么"可解释"值得单独讲：报告里每一条 MET 都能点回到简历原文的那一句，带 chunk id 与字符偏移；LLM 编不出来的证据，回查会把它标成"未通过回查"，而不会静默进分。</div>

  <h2>六、评测与质量</h2>
  <table>
    <thead><tr><th style="width:26%">指标</th><th style="width:20%">本次取值</th><th>读法</th></tr></thead>
    <tbody>
      <tr><td>Recall@10 / Precision / F1</td><td>1.0 / 0.5 / 0.667</td><td>黄金集只有 1 条 query、2 个候选，精准率 0.5 是"召回了 2 个、其中 1 个是标的"</td></tr>
      <tr><td>精判降级率（UNKNOWN 占比）</td><td>10%</td><td>模型拿不到证据时降级而不是硬判，这个数字越低越好</td></tr>
      <tr><td>证据命中率</td><td>100%</td><td>所有 MET 引用都通过了 exact-match 回查</td></tr>
      <tr><td>人工复核比例</td><td>0%</td><td>本次样例不触发 needs_manual_check</td></tr>
      <tr><td>测试与契约</td><td>275 passed / 4 skipped；契约 0 ERROR / 0 WARN</td><td>本轮只改前端，未触碰 FastAPI / 契约 / ADR / CI</td></tr>
    </tbody>
  </table>

  <h2>七、当前局限（如实写）</h2>
  <ol>
    <li><strong>CPU embedding 慢</strong>：bge-m3 跑在 CPU 上，首次加载约 10s，单份简历入库 10–20s，演示要留足时间。</li>
    <li><strong>无鉴权、无 HTTPS</strong>：只能本机或内网演示，对外试用前必须补。</li>
    <li><strong>精判同步阻塞</strong>：一次 analyze 3–5 人约 30–90s，前端只能转圈等，没有任务队列与轮询（P5-10）。</li>
    <li><strong>黄金集太小</strong>：只有 1 条真实 query，F1 的参考价值有限，需要扩到 ≥100 条才有统计意义。</li>
    <li><strong>打分口径要配着覆盖率看</strong>：UNKNOWN 不进分母，所以覆盖率只有 52% 的候选人仍拿到 94.24 分——这是口径选择，不是 bug，但对外解释时必须先说覆盖率、再说分数。</li>
    <li><strong>Reject 仅前端留痕</strong>：后端契约没有 reject 分支，拒绝不改会话状态。</li>
    <li><strong>视觉层还有取舍</strong>：六个步骤图标改用手绘统一描边 SVG（模型出图是带白底的填充插画，20px 下风格不统一）；窄窗口下宽表需要横向滚动。</li>
  </ol>

  <h2>八、这套截图怎么用</h2>
  <ul>
    <li><strong>首图</strong>：首页 hero + 状态卡（第 3.1 节），一屏说清"这是什么 + 现在能跑"。</li>
    <li><strong>90 秒录屏脚本</strong>：首页自检 → 上传简历 → 解析 JD → 检索人才库 → 召回 + 精判 → 候选卡 → Approve → 报告指标 → 评测面板。</li>
    <li><strong>三个特写</strong>：判定徽章行、<code>&lt;mark&gt;</code> 原文高亮、质量指标四卡。</li>
    <li><strong>讲解顺序</strong>：先说"人工闸门是图里的节点"，再说"每条结论都能点回原文"，最后说"分数可复算且可复现——275 个用例 + 契约 0 错误"。</li>
  </ul>

  <div class="footer">
    报告生成于 2026-12-07 · 截图来自本地真实运行（Qdrant 6333 / Ollama 11434 / FastAPI 8080 / Streamlit 8502）<br>
    数据：candidates_v1 4 points · chunks_v1 5 points · jobs_v1 2 points；测试 275 passed / 4 skipped；契约 0 ERROR / 0 WARN
  </div>
</div>
</body>
</html>
"""

out = BASE / "功能演示报告.html"
out.write_text(HTML, encoding="utf-8")
print("written", out, round(out.stat().st_size / 1024 / 1024, 2), "MB")
