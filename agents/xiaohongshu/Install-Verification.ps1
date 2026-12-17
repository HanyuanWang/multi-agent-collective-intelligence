$ErrorActionPreference='Stop'
$verificationRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
$verificationAction=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$verificationRoot+'\Start-Verification.ps1"') -WorkingDirectory $verificationRoot
$verificationTrigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
$verificationSettings=New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName 'XHS-Venture-Independent-Verification' -Action $verificationAction -Trigger $verificationTrigger -Settings $verificationSettings -Description 'D-drive independent field-level public-source verification; no model request interruption, no paid service.' -Force | Select-Object TaskName,State
& (Join-Path $verificationRoot 'Start-Verification.ps1')
