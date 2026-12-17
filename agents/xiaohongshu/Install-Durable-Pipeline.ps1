$ErrorActionPreference='Stop'
$pipelineRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
$pipelineAction=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$pipelineRoot+'\Start-Pipeline.ps1"') -WorkingDirectory $pipelineRoot
$pipelineTrigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
$pipelineSettings=New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'XHS-Venture-Durable-Pipeline' -Action $pipelineAction -Trigger $pipelineTrigger -Settings $pipelineSettings -Description 'D-drive durable saved-text pipeline; independent of browser restrictions; no paid provider.' -Force | Select-Object TaskName,State
& (Join-Path $pipelineRoot 'Start-Pipeline.ps1')
