$ErrorActionPreference='Stop'
$core='D:\YanXu\investment-agent\wechat-collector-core'
$taskName='YanXuWechatInvestmentService'
$scriptPath=Join-Path $core 'wechat_investment_service_watch.ps1'
$existing=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if($existing -and -not ($existing.Actions.Arguments -like "*$scriptPath*")){throw 'Existing task is not owned by this service; refusing replacement'}
$arguments='-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$scriptPath+'"'
$action=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
$user=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$logon=New-ScheduledTaskTrigger -AtLogOn -User $user
$periodic=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($logon,$periodic) -Principal $principal -Settings $settings -Description 'Start-only health guard for YanXu WeChat investment UI and weekly scheduler; obeys its own intent file.' -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
