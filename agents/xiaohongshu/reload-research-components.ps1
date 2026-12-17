$owned = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?\.exe$' -and $_.CommandLine -match '[\\/]xiaohongshu-intelligence[\\/](api|worker)\.py(?:"|\s|$)' }
foreach ($proc in $owned) { Stop-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue }
Write-Host 'API and browser worker stopped for supervised reload; model worker remains uninterrupted.'
