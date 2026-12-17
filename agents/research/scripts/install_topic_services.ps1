param(
    [ValidateSet('all','index','discovery')][string]$Component = 'all',
    [string]$PythonExe = 'D:\Program Files\python\python.exe',
    [switch]$Start
)
$ErrorActionPreference = 'Stop'
$agentRoot = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $PSScriptRoot 'run_topic_service.py'
$pythonWindowless = Join-Path (Split-Path -Parent $PythonExe) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $runner) -or -not (Test-Path -LiteralPath $pythonWindowless)) { throw 'Topic service entry point or pythonw.exe missing' }
$userName = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$components = if ($Component -eq 'all') { @('index','discovery') } else { @($Component) }
foreach ($item in $components) {
    $taskName = if ($item -eq 'index') { 'ResearchTechnologyTopicIndex' } else { 'ResearchTechnologyTopicDiscovery' }
    $expectedArguments = '-B "' + $runner + '" ' + $item
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) {
        if ($existing.Actions.Arguments -ne $expectedArguments -or $existing.Actions.Execute -ne $pythonWindowless) {
            throw ('Task name belongs to another command and was preserved: ' + $taskName)
        }
        Enable-ScheduledTask -TaskName $taskName | Out-Null
    } else {
        $action = New-ScheduledTaskAction -Execute $pythonWindowless -Argument $expectedArguments -WorkingDirectory $agentRoot
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $userName
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        $principal = New-ScheduledTaskPrincipal -UserId $userName -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Research topic metadata search service; local vectors and on-demand public metadata only; no LLM/PDF' | Out-Null
    }
    if ($Start) { Start-ScheduledTask -TaskName $taskName }
    Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
}
