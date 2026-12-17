Stop-ScheduledTask -TaskName 'XHS-Venture-Intelligence' -ErrorAction SilentlyContinue
$owned = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?\.exe$' -and $_.CommandLine -match '[\\/]xiaohongshu-intelligence[\\/](api|worker|model_worker|service_pg)\.py(?:"|\s|$)' }
foreach ($proc in $owned) { Stop-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue }
Start-ScheduledTask -TaskName 'XHS-Venture-Intelligence'
Get-ScheduledTask -TaskName 'XHS-Venture-Intelligence' | Select-Object TaskName,State
