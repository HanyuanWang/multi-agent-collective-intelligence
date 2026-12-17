Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$notice = New-Object System.Windows.Forms.NotifyIcon
$notice.Icon = [System.Drawing.SystemIcons]::Information
$notice.Visible = $true
$notice.BalloonTipTitle = '小红书 Agent：采集已暂停'
$notice.BalloonTipText = '请前往本机采集覆盖页查看登录或访问限制，处理后点击重新检查并恢复。'
$notice.ShowBalloonTip(8000)
Start-Sleep -Seconds 10
$notice.Dispose()
