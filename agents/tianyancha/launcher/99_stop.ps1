# 停止本工作台占用的前后端进程（只按监听端口定位，不按进程名批量杀）
$ports = @(18773, 18770)
$root = Split-Path -Parent $PSScriptRoot
if (Test-Path (Join-Path $root '.env')) {
  foreach ($line in Get-Content (Join-Path $root '.env')) {
    if ($line -match '^API_PORT=(\d+)') { $ports += [int]$Matches[1] }
    if ($line -match '^FRONTEND_PORT=(\d+)') { $ports += [int]$Matches[1] }
  }
}

$stopped = @()
foreach ($port in ($ports | Select-Object -Unique)) {
  $ids = (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue).OwningProcess
  foreach ($id in $ids) {
    try { Stop-Process -Id $id -Force -ErrorAction Stop; $stopped += "$port → PID $id" } catch { }
  }
}

if ($stopped.Count) { Write-Host "已停止：`n  $($stopped -join "`n  ")" -ForegroundColor Green }
else { Write-Host '没有正在运行的服务。' }
Start-Sleep -Seconds 2
