$taskRoot=$PSScriptRoot
$profilePath=Join-Path $taskRoot 'runtime\browser-profile'
$chromePath=Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'
if (-not (Test-Path -LiteralPath $chromePath)) { $chromePath=Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe' }
if (-not (Test-Path -LiteralPath $chromePath)) { throw 'Chrome not found; configure local Chrome executable' }
try { $endpoint=Invoke-RestMethod 'http://127.0.0.1:9228/json/version' -TimeoutSec 2; Write-Host 'Dedicated browser endpoint already available'; exit 0 } catch {}
# --no-proxy-server：必须直连。本机系统代理出境时，小红书会把境外 IP 跳转到
# 国际站 www.rednote.com，两站登录态不通用，表现为「登录了又要求重新登录」。
Start-Process -WindowStyle Hidden -FilePath $chromePath -ArgumentList @('--remote-debugging-port=9228','--remote-debugging-address=127.0.0.1',('--user-data-dir="'+$profilePath+'"'),'--no-first-run','--no-proxy-server','https://www.xiaohongshu.com/explore')
Write-Host 'Dedicated browser opened; please sign in normally. No cookies copied.'
