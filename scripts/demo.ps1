# P6 最小演示（Windows / PowerShell 版，与 scripts/demo.sh 等价）
# 用法： powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
#        $env:API="http://127.0.0.1:8000"; .\scripts\demo.ps1
param([string]$Api = $(if ($env:API) { $env:API } else { "http://127.0.0.1:8000" }))
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$jobFile = Join-Path $root "samples\job-backend-0001.json"
$resume = Join-Path $root "samples\resume-strong.pdf"
$work = Join-Path $env:TEMP ("atm_demo_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $work | Out-Null

function Say($t) { Write-Host "`n== $t" -ForegroundColor Cyan }

function Invoke-Json($uri, $body, $file) {
    if ($null -eq $body) {
        Invoke-RestMethod -Method Post -Uri $uri -OutFile $file
    } else {
        $json = $body | ConvertTo-Json -Depth 20 -Compress
        Invoke-RestMethod -Method Post -Uri $uri -ContentType "application/json" -Body $json -OutFile $file
    }
    return (Get-Content $file -Raw -Encoding UTF8 | ConvertFrom-Json)
}

Say "0/6 健康检查"
$health = Invoke-RestMethod -Uri "$Api/healthz"
Write-Host ("status={0} app={1} mock_llm={2}" -f $health.status, $health.app, $health.mock_llm)

Say "1/6 简历入库"
$resumeOut = Join-Path $work "resume.json"
Invoke-RestMethod -Method Post -Uri "$Api/resumes/ingest" -Form @{ file = Get-Item $resume } -OutFile $resumeOut
$r1 = Get-Content $resumeOut -Raw -Encoding UTF8 | ConvertFrom-Json
Write-Host ("candidate_id={0} chunks={1}" -f $r1.candidate_id, ($r1.chunks | Measure-Object).Count)

Say "2/6 岗位入库"
$job = Get-Content $jobFile -Raw -Encoding UTF8 | ConvertFrom-Json
$jobOut = Join-Path $work "job.json"
$r2 = Invoke-Json "$Api/jobs/ingest" $job $jobOut
$jobId = $r2.job_id
Write-Host "job_id=$jobId"

Say "3/6 召回"
$recallBody = @{ job = $job; include_chunks = $true; limit = 10 }
$recallOut = Join-Path $work "recall.json"
$r3 = Invoke-Json "$Api/match/recall" $recallBody $recallOut
Write-Host ("candidates={0} degraded_reason={1}" -f ($r3.candidates | Measure-Object).Count, $r3.degraded_reason)
$r3.candidates | Select-Object -First 3 | ForEach-Object { Write-Host ("  {0} score={1}" -f $_.candidate_id, $_.score) }

Say "4/6 精判"
$analyzeOut = Join-Path $work "analyze.json"
$r4 = Invoke-Json "$Api/match/analyze/$jobId" $recallBody $analyzeOut
$threadId = $r4.thread_id
Write-Host ("thread_id={0} status={1} needs_manual_check={2}" -f $threadId, $r4.status, $r4.needs_manual_check)

Say "5/6 审批 approve"
$reviewOut = Join-Path $work "review.json"
$r5 = Invoke-Json "$Api/match/review/$threadId" @{ decision = "approve" } $reviewOut
$reportId = $r5.report_id
Write-Host "report_id=$reportId"

Say "6/6 报告"
$report = Invoke-RestMethod -Uri "$Api/match/reports/$reportId"
Write-Host ("score={0} status={1}" -f $report.score, $report.status)
Write-Host ("requirements={0} scored={1} unknown={2} coverage={3}" -f `
    $report.stats.requirements, $report.stats.scored, $report.stats.unknown, $report.stats.coverage)
Write-Host ("evidences={0} verified={1}" -f $report.stats.evidences, $report.stats.verified_evidences)
foreach ($c in $report.candidates) {
    Write-Host ("- {0} score={1} flags={2}" -f $c.candidate_id, $c.score, ($c.risk_flags -join ","))
    foreach ($s in ($c.requirement_scores | Select-Object -First 2)) {
        $ev = $s.evidences | Select-Object -First 1
        Write-Host ("    {0} {1} weight={2} verified={3} quote={4}" -f `
            $s.requirement_id, $s.verdict, $s.weight, $ev.verified, ($ev.quote -replace "\s+", " ").Substring(0, [Math]::Min(40, ($ev.quote -replace "\s+", " ").Length)))
    }
}

Write-Host "`n完成：thread_id=$threadId report_id=$reportId" -ForegroundColor Green
Write-Host "临时产物：$work（可删）"
