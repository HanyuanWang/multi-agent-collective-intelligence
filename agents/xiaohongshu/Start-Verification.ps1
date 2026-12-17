$ErrorActionPreference='Stop'
$verificationRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
$verificationPython='D:\Program Files\python\python.exe'
$verificationRunning=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 18782 -State Listen -ErrorAction SilentlyContinue
if(-not $verificationRunning){
 $env:PYTHONIOENCODING='utf-8'
 $verificationStamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
 Start-Process -FilePath $verificationPython -ArgumentList @('-u','-B',('"'+$verificationRoot+'\verification_worker.py"')) -WorkingDirectory $verificationRoot -WindowStyle Hidden -RedirectStandardOutput ($verificationRoot+'\runtime\verification-worker-'+$verificationStamp+'.log') -RedirectStandardError ($verificationRoot+'\runtime\verification-worker-'+$verificationStamp+'-error.log')
}
