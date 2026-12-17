﻿# 启动工作台：先起后端，再起前端，最后打开浏览器
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
  Write-Host '还没有准备好环境，先运行：' -ForegroundColor Yellow
  Write-Host '  powershell -ExecutionPolicy Bypass -File .\scripts\setup-development.ps1'
  Read-Host '按回车退出'
  exit 1
}
if (-not (Test-Path (Join-Path $root '.env'))) {
  Write-Host '缺少 .env，先运行 scripts\bootstrap_postgres.py 初始化数据库。' -ForegroundColor Yellow
  Read-Host '按回车退出'
  exit 1
}

$apiPort = 18773
$webPort = 18770
$apiInternal = ''
foreach ($line in Get-Content (Join-Path $root '.env')) {
  if ($line -match '^API_PORT=(\d+)') { $apiPort = [int]$Matches[1] }
  if ($line -match '^FRONTEND_PORT=(\d+)') { $webPort = [int]$Matches[1] }
  if ($line -match '^API_INTERNAL_URL=(.+)') { $apiInternal = $Matches[1].Trim() }
}

# 前端代理要找到后端。改了 API_PORT 却不同步这个变量，页面会一直显示「后端不可用」，
# 所以这里兜底推导一次，并传给下面 Start-Process 拉起的 node 进程（子进程继承当前环境）。
if (-not $apiInternal) { $apiInternal = "http://127.0.0.1:$apiPort" }
$env:API_INTERNAL_URL = $apiInternal

function Test-Port($port) {
  return [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

Write-Host '=== YanXu VC Studio ===' -ForegroundColor Cyan

if (Test-Port $apiPort) {
  Write-Host "后端已在 $apiPort 运行"
} else {
  Write-Host "启动后端 :$apiPort"
  Start-Process -FilePath $python `
    -ArgumentList 'scripts\serve.py' `
    -WorkingDirectory $root `
    -WindowStyle Minimized
}

if (Test-Port $webPort) {
  Write-Host "前端已在 $webPort 运行"
} else {
  Write-Host "启动前端 :$webPort"
  Start-Process -FilePath 'node' `
    -ArgumentList 'node_modules\next\dist\bin\next', 'start', '--hostname', '127.0.0.1', '--port', "$webPort" `
    -WorkingDirectory (Join-Path $root 'frontend') `
    -WindowStyle Minimized
}

Write-Host '等待服务就绪…'
for ($i = 0; $i -lt 40; $i++) {
  if (Test-Port $apiPort -and (Test-Port $webPort)) { break }
  Start-Sleep -Milliseconds 500
}

Start-Process "http://127.0.0.1:$webPort/"
Write-Host "已打开 http://127.0.0.1:$webPort/" -ForegroundColor Green
Write-Host '关闭时请在任务管理器结束 python / node 进程，或运行 launcher\99_stop.bat'
Start-Sleep -Seconds 3
