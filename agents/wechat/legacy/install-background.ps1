$ErrorActionPreference='Stop'
$agentRoot=$PSScriptRoot
$pythonPath=(Get-Command python -ErrorAction Stop).Source
$supervisorPath=Join-Path $agentRoot 'ensure_running.py'
$taskName='YanXu-WeChat-Intelligence'
$currentUser=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$existingTask=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if($existingTask -and -not ($existingTask.Actions.Arguments -contains ('"'+$supervisorPath+'"'))) {
    throw 'Task name belongs to another configuration. Existing task preserved.'
}
$action=New-ScheduledTaskAction -Execute $pythonPath -Argument ('"'+$supervisorPath+'"') -WorkingDirectory $agentRoot
$atLogon=New-ScheduledTaskTrigger -AtLogOn -User $currentUser
$repeated=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
$principal=New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($atLogon,$repeated) -Settings $settings -Principal $principal -Description 'Supervise the local WeChat investment delivery agent; preserve durable PostgreSQL checkpoints.' -Force | Out-Null
$installed=Get-ScheduledTask -TaskName $taskName
$runtimePath=Join-Path $agentRoot 'runtime'
New-Item -ItemType Directory -Force -Path $runtimePath | Out-Null
$deployment=@{installed_at_utc=[DateTime]::UtcNow.ToString('o');task_name=$taskName;state=[string]$installed.State;executable=$pythonPath;supervisor=$supervisorPath;working_directory=$agentRoot;mode='current_user_interactive_logon';interval_minutes=5;starts_at_logon=$true;requires_computer_awake=$true;public_url='http://127.0.0.1:18780';seven_day_observation_complete=$false}
$json=$deployment | ConvertTo-Json -Depth 5
[System.IO.File]::WriteAllText((Join-Path $runtimePath 'deployment.json'),$json,(New-Object System.Text.UTF8Encoding $false))
Export-ScheduledTask -TaskName $taskName | Set-Content -LiteralPath (Join-Path $runtimePath 'scheduled-task.xml') -Encoding utf8
Start-ScheduledTask -TaskName $taskName
Write-Output 'Installed current-user supervisor: YanXu-WeChat-Intelligence (every 5 minutes + logon).'
