# 一键启动 Streamlit 演示面板（P5）。
#
#   .\run_web.ps1                 # 默认 8502，自动打开浏览器
#   .\run_web.ps1 -Port 8600      # 指定端口
#   .\run_web.ps1 -NoBrowser      # 不自动开浏览器
#
# 用 $PSScriptRoot 定位项目根，不依赖当前目录，也不依赖手打路径
# （目录名里的连字符是 U+2011「‑」，手输成普通「-」会找不到路径）。

[CmdletBinding()]
param(
    [int]$Port = 8502,
    [switch]$NoBrowser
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

$env:PYTHONPATH = $root
$url = "http://127.0.0.1:$chosen"

$stArgs = @("-m", "streamlit", "run", "app/web/app.py", "--server.port", "$chosen", "--server.address", "127.0.0.1")
if ($NoBrowser) { $stArgs += "--server.headless", "true" }

Write-Host "启动：$python $($stArgs -join ' ')" -ForegroundColor Cyan
Write-Host "地址：$url   （Ctrl+C 结束）" -ForegroundColor Green

# 前台运行：后端 import 出错会直接在控制台看到 traceback，不会只剩白屏
& $python @stArgs
