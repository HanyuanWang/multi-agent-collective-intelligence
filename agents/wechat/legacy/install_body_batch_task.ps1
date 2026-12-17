param([switch]$Enable)
$ErrorActionPreference='Stop'
$taskName='YanXu-WeChat-Body-Bounded'
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) { throw 'Existing bounded task retained. Inspect it; enable separately only after acceptance.' }
$entry=Join-Path $PSScriptRoot 'start_body_batch.ps1'
$action=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+$entry+'" -Execute -Wait -Limit 12 -MaxSeconds 600 -MinHostSeconds 60') -WorkingDirectory $PSScriptRoot
$trigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(30) -RepetitionInterval (New-TimeSpan -Minutes 30)
$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 12) -StartWhenAvailable
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Description 'Only bounded existing WeChat public-body jobs; no global scheduler, no source-hold reset, no quota increase.' | Out-Null
if (-not $Enable) { Disable-ScheduledTask -TaskName $taskName | Out-Null }
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
