$ErrorActionPreference = 'Stop'
$agentRoot = Split-Path -Parent $PSScriptRoot
$serviceFile = Join-Path $agentRoot 'service.py'
if (-not (Test-Path -LiteralPath $serviceFile)) { throw 'Independent service.py is missing' }
$pythonExe = (Get-Command python).Source
$pythonWindowless = Join-Path (Split-Path -Parent $pythonExe) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonWindowless)) { throw 'pythonw.exe is required for a hidden background host' }
$taskName = 'ResearchTechnologyIntelligenceAgent'
$existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existingTask) {
    if (($existingTask.Actions.Arguments -join ' ') -notlike ('*' + $serviceFile + '*')) {
        throw 'A different task already uses this name; it has been preserved'
    }
    Enable-ScheduledTask -TaskName $taskName | Out-Null
} else {
    $action = New-ScheduledTaskAction -Execute $pythonWindowless -Argument ('"' + $serviceFile + '"') -WorkingDirectory $agentRoot
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
    $watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($trigger,$watchdog) -Settings $settings -Principal $principal -Description 'Independent read-only AI research monitoring API and durable worker; no model/third-party code execution' | Out-Null
}
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
