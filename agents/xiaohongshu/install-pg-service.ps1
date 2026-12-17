$taskRoot = $PSScriptRoot
$pythonPath = (Get-Command python).Source
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument ('-B "' + (Join-Path $taskRoot 'service_pg.py') + '"') -WorkingDirectory $taskRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
$existing = Get-ScheduledTask -TaskName 'XHS-Venture-Intelligence' -ErrorAction SilentlyContinue
if ($existing) { throw 'Existing task preserved; inspect before replacing.' }
Register-ScheduledTask -TaskName 'XHS-Venture-Intelligence' -Action $action -Trigger $trigger -Settings $settings -Description 'Independent XHS PostgreSQL API and daily scheduler; blocked sources remain paused; no Qovia calls.' | Out-Null
Start-ScheduledTask -TaskName 'XHS-Venture-Intelligence'
Get-ScheduledTask -TaskName 'XHS-Venture-Intelligence' | Select-Object TaskName,State
