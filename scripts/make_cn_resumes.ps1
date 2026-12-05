# 生成中文简历 PDF（Windows + Microsoft Word 必装；Word 导出的 PDF 才带中文字体）
# 用法：pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\make_cn_resumes.ps1
# 产物：samples/live/resume-cn-{strong,medium,weak}.pdf（*.pdf 已被 .gitignore 忽略）
# 说明：旧版 Word COM 复用同一实例会 RPC 断开，故每份简历单独起一个 Word 进程。

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$outDir = Join-Path $root "samples\live"
New-Item -ItemType Directory -Force $outDir | Out-Null

$resumes = @(
  @{ file = "resume-cn-strong.pdf"; lines = @(
      "张伟",
      "高级后端工程师 | 杭州 | 138-0000-0001 | zhang.wei@example.com",
      "",
      "个人简介",
      "6 年后端开发经验，专注招聘与搜索类产品，能独立负责服务端模块设计到上线。",
      "",
      "工作经历",
      "杭州知衡数据科技有限公司  2021.03 - 至今  高级后端工程师",
      "- 负责简历解析与匹配服务的设计与开发，接口基于 FastAPI。",
      "- 维护 Qdrant 多路命名向量召回链路，落地 RRF 融合策略。",
      "- 对接 LLM 结构化输出与证据链校验，显著降低报告幻觉。",
      "杭州云栖软件有限公司  2019.07 - 2021.02  后端工程师",
      "- 负责 Python 微服务与 PostgreSQL、Redis 相关模块。",
      "",
      "专业技能",
      "Python、FastAPI、Qdrant、Milvus、LangGraph、Docker、PostgreSQL、Redis",
      "",
      "教育背景",
      "浙江工业大学  计算机科学与技术  本科  2015.09 - 2019.06",
      "",
      "其他",
      "有良好的跨团队沟通与文档沉淀习惯。"
  )},
  @{ file = "resume-cn-medium.pdf"; lines = @(
      "李娜",
      "后端工程师 | 上海 | 138-0000-0002 | li.na@example.com",
      "",
      "个人简介",
      "3 年后端开发经验，主要做电商订单与库存系统。",
      "",
      "工作经历",
      "上海云枢网络科技有限公司  2022.07 - 至今  后端工程师",
      "- 使用 Python 开发订单与库存服务，数据库为 MySQL。",
      "- 运维 Milvus 集群，支撑商品相似度检索。",
      "- 编写接口文档，配合前端联调。",
      "",
      "专业技能",
      "Python、Flask、Milvus、MySQL、Redis、Linux",
      "",
      "教育背景",
      "上海大学  软件工程  本科  2018.09 - 2022.06"
  )},
  @{ file = "resume-cn-weak.pdf"; lines = @(
      "王强",
      "Java 开发工程师 | 北京 | 138-0000-0003 | wang.qiang@example.com",
      "",
      "个人简介",
      "7 年 Java 开发经验，长期做银行中间件，没有生产环境 Python 服务经验。",
      "",
      "工作经历",
      "北京合信科技有限公司  2018.04 - 至今  Java 开发工程师",
      "- 维护 Spring Boot 支付清算服务。",
      "- 负责 Oracle SQL 批处理任务调优。",
      "",
      "专业技能",
      "Java、Spring Boot、Oracle、Shell",
      "",
      "教育背景",
      "北京联合大学  信息管理与信息系统  本科  2013.09 - 2017.06"
  )}
)

foreach ($r in $resumes) {
  $path = Join-Path $outDir $r.file
  if (Test-Path $path) { Remove-Item $path -Force }
  $word = New-Object -ComObject Word.Application
  $word.Visible = $false
  $word.DisplayAlerts = 0
  $doc = $null
  try {
    $doc = $word.Documents.Add()
    $sel = $word.Selection
    $sel.Font.Name = "宋体"
    $sel.Font.Size = 11
    $sel.ParagraphFormat.SpaceAfter = 4
    $sel.TypeText(($r.lines -join "`r"))
    # 17 = wdExportFormatPDF
    $doc.ExportAsFixedFormat($path, 17)
    "$($r.file) => $((Get-Item $path).Length) bytes"
  } catch {
    "FAIL $($r.file): $($_.Exception.Message)"
  } finally {
    if ($doc) { try { $doc.Close(0) } catch {} }
    try { $word.Quit() } catch {}
    Start-Sleep -Milliseconds 500
  }
}
