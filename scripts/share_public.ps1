# 一键临时公网穿透（免注册 Cloudflare Quick Tunnel）。
#
#   .\scripts\share_public.ps1            # 起隧道 + 需要时拉起前端，最后打印 https 演示链接
#   .\scripts\share_public.ps1 -FrontPort 8502 -ApiPort 8080
#   .\scripts\share_public.ps1 -LocalOnly # 只暴露前端（后端已另有公网地址）
#   .\scripts\share_public.ps1 -Protocol quic   # 默认 http2，UDP 没被封时可换 quic
#   .\scripts\share_public.ps1 -Stop      # 关掉上次起的隧道 / 前端
#
# 协议为什么默认 http2：国内不少网络封 UDP 7844，QUIC 握手会一直停在
# 「Requesting new quick Tunnel」拿不到域名；走 TCP 的 http2 反而秒出。
#
# 为什么是两条隧道：
#   Streamlit 进程（服务端）调 FastAPI，浏览器里只有简历 PDF 的 iframe 会直接打后端。
#   所以后端也要有一条公网地址，并把隧道域名注入 ATM_API_BASE_URL / ATM_PUBLIC_API_BASE_URL。
#   只开前端的话，服务端能连本机后端，但访客浏览器里的 PDF 预览会失败。
#
# 前置：winget install --id Cloudflare.cloudflared   （或 scoop install cloudflared）

[CmdletBinding()]
param(
    [int]$FrontPort = 8502,
    [int]$ApiPort = 8080,
    [ValidateSet("http2", "quic", "auto")]
    [string]$Protocol = "http2",
    [switch]$LocalOnly,
    [switch]$Stop,
    [switch]$NoStartWeb
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot          # scripts\ 的上一级 = 项目根
Set-Location -LiteralPath $root

$stateFile = Join-Path $root ".share-pids.txt"
$logDir = Join-Path $env:TEMP "atm-tunnel"

function Stop-Previous {
    if (-not (Test-Path -LiteralPath $stateFile)) { return }
    foreach ($line in Get-Content -LiteralPath $stateFile) {
        $pidText = ($line -split "=")[1]
        if (-not $pidText) { continue }
        $proc = Get-Process -Id ([int]$pidText) -ErrorAction SilentlyContinue
        if ($proc) {
            Write-Host "结束进程 $($proc.Id) $($proc.ProcessName)" -ForegroundColor DarkGray
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -LiteralPath $stateFile -ErrorAction SilentlyContinue
}

if ($Stop) {
    Stop-Previous
    Write-Host "已停止上次的公网穿透进程。" -ForegroundColor Green
    exit 0
}

# ---------- 前置检查 ----------
$cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cloudflared) {
    Write-Host "没找到 cloudflared。" -ForegroundColor Red
    Write-Host "安装（任选其一）：" -ForegroundColor Yellow
    Write-Host "  winget install --id Cloudflare.cloudflared"
    Write-Host "  scoop install cloudflared"
    Write-Host "  https://github.com/cloudflare/cloudflared/releases 下载 cloudflared-windows-amd64.exe 改名为 cloudflared.exe 放进 PATH"
    exit 1
}

if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }

function Start-Tunnel {
    param([string]$Target, [string]$Name)

    # 用 tunnel- 前缀，别和 Streamlit 自己的 web.log 撞名（撞了会锁文件起不来）
    $logPath = Join-Path $logDir "tunnel-$Name.log"
    $errPath = Join-Path $logDir "tunnel-$Name.err.log"
    foreach ($f in @($logPath, $errPath)) {
        if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
    }

    $argList = @("tunnel", "--url", $Target, "--no-autoupdate", "--loglevel", "info", "--logfile", $logPath)
    if ($Protocol -ne "auto") { $argList += @("--protocol", $Protocol) }

    # 429 这类错误只走 stderr，不进 --logfile，所以两路都要收
    $proc = Start-Process -FilePath $cloudflared -ArgumentList $argList `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardError $errPath -RedirectStandardOutput (Join-Path $logDir "tunnel-$Name.out.log")

    $pattern = "https://[a-z0-9-]+\.trycloudflare\.com"
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Path -LiteralPath $logPath) {
            $hit = Select-String -LiteralPath $logPath -Pattern $pattern -AllMatches -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($hit) {
                return @{ Proc = $proc; Url = $hit.Matches[0].Value; Log = $logPath }
            }
        }
        if ($proc.HasExited) { break }
    }
    Write-Host "隧道 $Name 没拿到地址，日志：$logPath" -ForegroundColor Red
    $tail = @()
    foreach ($f in @($logPath, $errPath)) {
        if (Test-Path -LiteralPath $f) { $tail += Get-Content -LiteralPath $f -Tail 15 }
    }
    $tail | Write-Host
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }

    # 免注册 quick tunnel 是按出口 IP 限流的：短时间反复起会拿到 429，
    # 报错原文是「quick tunnel provisioning failed with status 429」，等一会儿就能恢复
    $limited = ($tail -join " ") -match "429"
    return @{ Error = if ($limited) { "429" } else { "fail" } }
}

function Start-TunnelWithRetry {
    param([string]$Target, [string]$Name, [int]$Attempts = 4)

    for ($n = 1; $n -le $Attempts; $n++) {
        $result = Start-Tunnel -Target $Target -Name $Name
        if ($result -and $result.Url) { return $result }
        if ($result -and $result.Error -eq "429" -and $n -lt $Attempts) {
            $wait = 30 * $n
            Write-Host "  Cloudflare 限流（429）：quick tunnel 按出口 IP 限速，等 $wait 秒重试（第 $n/$Attempts 次）" -ForegroundColor Yellow
            Start-Sleep -Seconds $wait
            continue
        }
        if ($result -and $result.Error -eq "429") {
            Write-Host "  连续被限流，别连着试了：等 10 分钟再跑本脚本，或改用命名隧道（需 Cloudflare 账号）" -ForegroundColor Red
        }
        return $null
    }
    return $null
}

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Show-LanIp {
    try {
        return (Get-NetIPConfiguration |
            Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address -and $_.InterfaceAlias -notmatch "Loopback" } |
            Select-Object -First 1).IPv4Address.IPAddress
    } catch {
        return ""
    }
}

$records = @()

# ---------- 后端隧道 ----------
$backendUrl = $env:ATM_API_BASE_URL
if (-not $LocalOnly) {
    Write-Host "起后端隧道 → http://localhost:$ApiPort" -ForegroundColor Cyan
    $backend = Start-TunnelWithRetry -Target "http://localhost:$ApiPort" -Name "api"
    if (-not $backend) { exit 1 }
    $backendUrl = $backend.Url
    $records += "api=$($backend.Proc.Id)"
    $env:ATM_API_BASE_URL = $backendUrl
    $env:ATM_PUBLIC_API_BASE_URL = $backendUrl
    Write-Host "  后端公网：$backendUrl" -ForegroundColor Green
} else {
    if (-not $env:ATM_API_BASE_URL) { $env:ATM_API_BASE_URL = "http://localhost:$ApiPort" }
    if (-not $env:ATM_PUBLIC_API_BASE_URL) { $env:ATM_PUBLIC_API_BASE_URL = $env:ATM_API_BASE_URL }
}

# ---------- 前端：没跑就以注入后的环境变量拉起来 ----------
$webPid = $null
if (-not $NoStartWeb) {
    if (Test-Port $FrontPort) {
        Write-Host "端口 $FrontPort 已有前端在跑：它启动时用的是旧地址，PDF 预览可能失效。" -ForegroundColor Yellow
        Write-Host "  要彻底生效：关掉那个窗口后重跑本脚本。" -ForegroundColor DarkGray
    } else {
        $python = Join-Path $root ".venv\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $python)) {
            Write-Host "找不到 .venv：$python" -ForegroundColor Red
            exit 1
        }
        $env:PYTHONPATH = $root
        $webLog = Join-Path $logDir "web-app.log"
        $webProc = Start-Process -FilePath $python `
            -ArgumentList @("-m", "streamlit", "run", "app/web/app.py", "--server.port", "$FrontPort", "--server.address", "0.0.0.0", "--server.headless", "true") `
            -WorkingDirectory $root -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDir "web-app.out.log") -RedirectStandardError $webLog
        $webPid = $webProc.Id
        $records += "web=$webPid"
        Write-Host "拉起前端（pid=$webPid，日志 $webLog）" -ForegroundColor Cyan
        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-Port $FrontPort) { break }
        }
    }
}

# ---------- 前端隧道 ----------
Write-Host "起前端隧道 → http://localhost:$FrontPort" -ForegroundColor Cyan
$front = Start-TunnelWithRetry -Target "http://localhost:$FrontPort" -Name "web"
if (-not $front) { exit 1 }
$records += "web-tunnel=$($front.Proc.Id)"

# 隧道建好后再探一次后端，帮用户确认「公网能连到后端」
if (-not $LocalOnly -and $backendUrl) {
    $ok = $false
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $resp = Invoke-WebRequest -Uri "$backendUrl/healthz" -TimeoutSec 5 -UseBasicParsing
            if ($resp.StatusCode -eq 200) { $ok = $true; break }
        } catch {
            Start-Sleep -Milliseconds 750
        }
    }
    if ($ok) { Write-Host "后端公网自检：/healthz 200 OK" -ForegroundColor Green }
    else { Write-Host "后端公网自检未通过：确认 uvicorn 在 $ApiPort 上跑着（--host 0.0.0.0）" -ForegroundColor Yellow }
}

Set-Content -LiteralPath $stateFile -Value $records -Encoding UTF8
Set-Content -LiteralPath (Join-Path $root ".share-urls.txt") -Value @(
    "web=$($front.Url)",
    "api=$backendUrl",
    "started=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
) -Encoding UTF8

$lanIp = Show-LanIp
Write-Host ""
Write-Host "==================== 分享下面这条链接 ====================" -ForegroundColor Green
Write-Host "  公网 Demo   $($front.Url)" -ForegroundColor Green
Write-Host "  后端（自动接管 PDF 预览） $backendUrl" -ForegroundColor Green
Write-Host ""
Write-Host "  本机        http://localhost:$FrontPort"
if ($lanIp) { Write-Host "  局域网      http://${lanIp}:$FrontPort" }
Write-Host "  关闭隧道    .\scripts\share_public.ps1 -Stop" -ForegroundColor DarkGray
Write-Host "  注意        关掉终端 / 关机链接即失效；面试演示期间别让电脑休眠" -ForegroundColor DarkGray
Write-Host "=========================================================" -ForegroundColor Green
