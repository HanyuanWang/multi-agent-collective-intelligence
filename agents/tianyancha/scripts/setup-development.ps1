﻿# 一次性开发环境准备：Python 依赖 + 前端依赖 + 前端构建
# 用法（在仓库根目录）：
#   powershell -ExecutionPolicy Bypass -File .\scripts\setup-development.ps1
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

Write-Host '=== YanXu VC Studio 环境检查 ===' -ForegroundColor Cyan

# --- Python 3.11+ ---
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { throw '未找到 python。请安装 Python 3.11+ 并勾选 Add to PATH。' }
$pyVersion = & $python.Source -c "import sys;print('%d.%d'%sys.version_info[:2])"
Write-Host "Python $pyVersion  ($($python.Source))"
if ([version]$pyVersion -lt [version]'3.11') { throw "需要 Python 3.11 或更高，当前 $pyVersion" }

# --- Node 22+ ---
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { throw '未找到 node。请安装 Node.js 22 或更高版本。' }
$nodeVersion = (& node -v).TrimStart('v')
Write-Host "Node $nodeVersion"
if ([version]($nodeVersion -split '-' | Select-Object -First 1) -lt [version]'22.0') {
  throw "需要 Node.js 22 或更高，当前 $nodeVersion"
}

# --- Python venv ---
if (-not (Test-Path '.venv\Scripts\python.exe')) {
  Write-Host '--- 创建 Python 虚拟环境 .venv ---' -ForegroundColor Cyan
  & $python.Source -m venv .venv
}
Write-Host '--- 安装后端依赖 ---' -ForegroundColor Cyan
& '.venv\Scripts\python.exe' -m pip install --upgrade pip --quiet
& '.venv\Scripts\python.exe' -m pip install -r backend\requirements.txt
if ($LASTEXITCODE -ne 0) { throw '后端依赖安装失败' }

# --- 前端依赖 ---
Write-Host '--- 安装前端依赖 ---' -ForegroundColor Cyan
Set-Location -LiteralPath (Join-Path $root 'frontend')
if (Get-Command npm -ErrorAction SilentlyContinue) { npm install } else { throw '未找到 npm' }
if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败' }

# --- 前端构建 ---
Write-Host '--- 构建前端（静态导出到 frontend/out）---' -ForegroundColor Cyan
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:NEXT_EXPORT = '1'
node node_modules\next\dist\bin\next build --webpack
if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }

Set-Location -LiteralPath $root

# --- 数据库 ---
if (-not (Test-Path '.env')) {
  Write-Host '--- 初始化本地 PostgreSQL ---' -ForegroundColor Cyan
  & '.venv\Scripts\python.exe' scripts\bootstrap_postgres.py
} else {
  Write-Host '.env 已存在，跳过数据库初始化'
}

Write-Host ''
Write-Host '=== 准备完成 ===' -ForegroundColor Green
Write-Host '启动方式：双击 launcher\01_start.bat'
Write-Host '服务地址：http://127.0.0.1:18770   （API 与页面同一个端口）'
