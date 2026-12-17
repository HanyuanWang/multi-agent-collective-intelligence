$ErrorActionPreference='Stop'
$specialistRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
$specialistAction=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$specialistRoot+'\start-background.ps1"') -WorkingDirectory $specialistRoot
$specialistTrigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
$specialistSettings=New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'XHS-Venture-Saved-Data-Specialist' -Action $specialistAction -Trigger $specialistTrigger -Settings $specialistSettings -Description 'Independent D-drive body backlog and field verification; no new searches, no paid provider, stop on access restrictions.' -Force | Select-Object TaskName,State
& (Join-Path $specialistRoot 'start-background.ps1')
