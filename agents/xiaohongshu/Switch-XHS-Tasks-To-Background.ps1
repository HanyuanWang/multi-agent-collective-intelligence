<#
  Switch the two XHS scheduled tasks from
      "Run only when user is logged on"   (Interactive  -> console window flashes on desktop)
  to
      "Run whether user is logged on or not"  (Password -> no window at all)

  Run this ONCE. It prompts for your Windows sign-in password.
  The password is handed to Task Scheduler, which stores it securely;
  this script does not write it to disk.

  Rollback: re-run with -Rollback
#>
param(
  [switch]$Rollback
)

$ErrorActionPreference = 'Stop'

$names = @(
  'XHS-Venture-Durable-Pipeline',
  'XHS-Venture-Saved-Data-Specialist'
)

$existing = @()
foreach ($n in $names) {
  $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  if ($t) { $existing += $t } else { Write-Host "  [skip] task not found: $n" -ForegroundColor Yellow }
}
if (-not $existing) { throw 'No target tasks found. Aborted.' }

$me = "$env:USERDOMAIN\$env:USERNAME"

Write-Host ''
Write-Host '=== BEFORE ===' -ForegroundColor Cyan
$existing | ForEach-Object { Write-Host ("  {0,-36} LogonType={1}" -f $_.TaskName, $_.Principal.LogonType) }

if ($Rollback) {
  Write-Host ''
  Write-Host 'Reverting to Interactive (window will flash again)...' -ForegroundColor Yellow
  foreach ($t in $existing) {
    $pr = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    Set-ScheduledTask -TaskName $t.TaskName -Principal $pr | Out-Null
    Write-Host ("  [reverted] {0}" -f $t.TaskName) -ForegroundColor Yellow
  }
  Write-Host 'Rollback done.' -ForegroundColor Green
  return
}

Write-Host ''
Write-Host "Account to run tasks as: $me" -ForegroundColor Yellow
Write-Host 'Type your Windows sign-in password in the prompt below.' -ForegroundColor Yellow
$cred = Get-Credential -UserName $me -Message 'Windows password (passed to Task Scheduler, not saved by this script)'
$plain = $cred.GetNetworkCredential().Password
if ([string]::IsNullOrWhiteSpace($plain)) { throw 'Empty password. Aborted.' }

$changed = @()
try {
  foreach ($t in $existing) {
    if ($t.State -eq 'Running') {
      Stop-ScheduledTask -TaskName $t.TaskName -ErrorAction SilentlyContinue
      Write-Host ("  [stop]   {0}" -f $t.TaskName)
    }
    $principal = New-ScheduledTaskPrincipal -UserId $cred.UserName -LogonType Password -RunLevel Limited
    Set-ScheduledTask -TaskName $t.TaskName -Principal $principal -Password $plain | Out-Null
    $changed += $t.TaskName
    Write-Host ("  [OK]     {0}" -f $t.TaskName) -ForegroundColor Green
  }
}
catch {
  Write-Host ''
  Write-Host ('FAILED: ' + $_.Exception.Message) -ForegroundColor Red
  if ($changed.Count -gt 0) {
    Write-Host 'Rolling back tasks already changed...' -ForegroundColor Yellow
    foreach ($n in $changed) {
      $pr = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
      Set-ScheduledTask -TaskName $n -Principal $pr -ErrorAction SilentlyContinue | Out-Null
      Write-Host ("  [reverted] {0}" -f $n) -ForegroundColor Yellow
    }
  }
  throw
}

Write-Host ''
Write-Host '=== AFTER ===' -ForegroundColor Cyan
Get-ScheduledTask -TaskName $names | ForEach-Object {
  $info = $_ | Get-ScheduledTaskInfo
  Write-Host ("  {0,-36} LogonType={1,-12} NextRun={2}" -f $_.TaskName, $_.Principal.LogonType, $info.NextRunTime)
}
Write-Host ''
Write-Host 'Done. Console windows will no longer appear on your desktop.' -ForegroundColor Green
Write-Host 'If anything misbehaves, run this file with -Rollback to restore.' -ForegroundColor DarkGray
