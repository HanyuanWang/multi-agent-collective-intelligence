$ErrorActionPreference='Stop'
$corpusRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
if(-not (Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 18786 -State Listen -ErrorAction SilentlyContinue)){
 $corpusStamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
 $env:PYTHONIOENCODING='utf-8'
 Start-Process -FilePath 'D:\Program Files\python\python.exe' -ArgumentList @('-u','-B',('"'+$corpusRoot+'\corpus_review_worker.py"')) -WorkingDirectory $corpusRoot -WindowStyle Hidden -RedirectStandardOutput ($corpusRoot+'\runtime\corpus-review-'+$corpusStamp+'.log') -RedirectStandardError ($corpusRoot+'\runtime\corpus-review-'+$corpusStamp+'-error.log')
}
