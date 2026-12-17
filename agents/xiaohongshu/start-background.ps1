$ErrorActionPreference='Stop'
$specialistRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
$specialistPython='D:\Program Files\python\python.exe'
& (Join-Path $specialistRoot 'Start-Verification.ps1')
$specialistRetryStamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
Start-Process -FilePath $specialistPython -ArgumentList @('-u','-B',('"'+$specialistRoot+'\retry_failed_model.py"')) -WorkingDirectory $specialistRoot -WindowStyle Hidden -RedirectStandardOutput ($specialistRoot+'\runtime\model-retry-'+$specialistRetryStamp+'.log') -RedirectStandardError ($specialistRoot+'\runtime\model-retry-'+$specialistRetryStamp+'-error.log')
$specialistFetch=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 18783 -State Listen -ErrorAction SilentlyContinue
if(-not $specialistFetch){
 $env:PYTHONIOENCODING='utf-8'
 $specialistStamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
 Start-Process -FilePath $specialistPython -ArgumentList @('-u','-B',('"'+$specialistRoot+'\backlog_fetch_worker.py"')) -WorkingDirectory $specialistRoot -WindowStyle Hidden -RedirectStandardOutput ($specialistRoot+'\runtime\backlog-fetch-'+$specialistStamp+'.log') -RedirectStandardError ($specialistRoot+'\runtime\backlog-fetch-'+$specialistStamp+'-error.log')
}

& (Join-Path $specialistRoot 'Start-Industry-Research.ps1')

& (Join-Path $specialistRoot 'Start-Corpus-Review.ps1')
