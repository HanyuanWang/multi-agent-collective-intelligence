$ErrorActionPreference='Stop'
$industryRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
if(-not (Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 18784 -State Listen -ErrorAction SilentlyContinue)){
 $industryStamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff';$env:PYTHONIOENCODING='utf-8'
 Start-Process -FilePath 'D:\Program Files\python\python.exe' -ArgumentList @('-u','-B',('"'+$industryRoot+'\research_worker.py"')) -WorkingDirectory $industryRoot -WindowStyle Hidden -RedirectStandardOutput ($industryRoot+'\runtime\industry-worker-'+$industryStamp+'.log') -RedirectStandardError ($industryRoot+'\runtime\industry-worker-'+$industryStamp+'-error.log')
}
