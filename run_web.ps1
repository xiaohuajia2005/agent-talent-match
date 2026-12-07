# 一键启动 Streamlit 演示面板（P5）。
#
#   .\run_web.ps1                      # 默认 8502，监听 0.0.0.0（本机 + 局域网可访问）
#   .\run_web.ps1 -Port 8600           # 指定端口
#   .\run_web.ps1 -NoBrowser           # 不自动开浏览器
#   .\run_web.ps1 -ApiBase http://192.168.1.20:8080   # 指定后端地址（默认 localhost:8080）
#
# 用 $PSScriptRoot 定位项目根，不依赖当前目录，也不依赖手打路径
# （目录名里的连字符是 U+2011「‑」，手输成普通「-」会找不到路径）。
#
# 地址说明（前端不再写死回环地址，全部由这里注入环境变量）：
#   ATM_API_BASE_URL         服务端（本进程）访问 FastAPI 的地址
#   ATM_PUBLIC_API_BASE_URL  浏览器访问 FastAPI 的地址（简历 PDF 的 iframe 用得到）
# 公网演示不要手动改这里，直接跑 scripts\share_public.ps1，它会自动注入隧道地址。

[CmdletBinding()]
param(
    [int]$Port = 8502,
    [switch]$NoBrowser,
    [string]$ApiBase = "",
    [string]$PublicApiBase = ""
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location -LiteralPath $root

Write-Host "项目根：$root"

$python = Join-Path $root ".venv\Scripts\python.exe"
$entry = Join-Path $root "app\web\app.py"
$scriptDir = Join-Path $root "app\web"

if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "找不到虚拟环境：$python" -ForegroundColor Red
    Write-Host "先执行：python -m venv .venv ; .\.venv\Scripts\pip install -r requirements.txt" -ForegroundColor Yellow
    exit 1
}
foreach ($p in @($entry, (Join-Path $root "app\__init__.py"), (Join-Path $scriptDir "__init__.py"))) {
    if (-not (Test-Path -LiteralPath $p)) {
        Write-Host "缺少文件：$p" -ForegroundColor Red
        exit 1
    }
}

# 端口被占就从 $Port 往上找一个空闲的
$chosen = $Port
for ($i = 0; $i -lt 10; $i++) {
    $busy = Get-NetTCPConnection -LocalPort $chosen -State Listen -ErrorAction SilentlyContinue
    if (-not $busy) { break }
    Write-Host "端口 $chosen 已被占用（pid=$($busy.OwningProcess -join ',')），换下一个" -ForegroundColor Yellow
    $chosen++
}
if ($chosen -ne $Port) { Write-Host "实际使用端口：$chosen" -ForegroundColor Yellow }

# 局域网 IP：有默认网关的那块网卡，取不到就退回 localhost 提示
$lanIp = ""
try {
    $lanIp = (Get-NetIPConfiguration |
        Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address -and $_.InterfaceAlias -notmatch "Loopback" } |
        Select-Object -First 1).IPv4Address.IPAddress
} catch {
    $lanIp = ""
}

$env:PYTHONPATH = $root

# 只在本机跑时不覆盖开发者已设的值；显式传参优先
if ($ApiBase) { $env:ATM_API_BASE_URL = $ApiBase }
elseif (-not $env:ATM_API_BASE_URL) { $env:ATM_API_BASE_URL = "http://localhost:8080" }

if ($PublicApiBase) { $env:ATM_PUBLIC_API_BASE_URL = $PublicApiBase }
elseif (-not $env:ATM_PUBLIC_API_BASE_URL) {
    $env:ATM_PUBLIC_API_BASE_URL = if ($lanIp) { "http://${lanIp}:8080" } else { $env:ATM_API_BASE_URL }
}

$stArgs = @("-m", "streamlit", "run", "app/web/app.py", "--server.port", "$chosen", "--server.address", "0.0.0.0")
if ($NoBrowser) { $stArgs += "--server.headless", "true" }

Write-Host "启动：$python $($stArgs -join ' ')" -ForegroundColor Cyan
Write-Host ""
Write-Host "【访问地址】" -ForegroundColor Green
Write-Host "  本机    http://localhost:$chosen"
if ($lanIp) {
    Write-Host "  局域网  http://${lanIp}:$chosen   （手机 / 其他电脑同一 Wi-Fi 直接打开）"
} else {
    Write-Host "  局域网  未取到局域网 IP，用 ipconfig 自行确认" -ForegroundColor Yellow
}
Write-Host "  后端    $env:ATM_API_BASE_URL  （浏览器侧 $env:ATM_PUBLIC_API_BASE_URL）"
Write-Host "  公网    另开一个窗口跑：.\scripts\share_public.ps1" -ForegroundColor DarkGray
Write-Host ""
Write-Host "（Ctrl+C 结束）" -ForegroundColor DarkGray

# 前台运行：后端 import 出错会直接在控制台看到 traceback，不会只剩白屏
& $python @stArgs
