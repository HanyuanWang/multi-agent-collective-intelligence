$ErrorActionPreference='Stop'
$projectRoot=Split-Path -Parent $PSScriptRoot
if(-not(Get-NetTCPConnection -LocalPort 18789 -State Listen -ErrorAction SilentlyContinue)) {
 $stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
 Start-Process -FilePath 'D:\Program Files\python\python.exe' -ArgumentList @('-X','utf8','-u','-B',('"'+$PSScriptRoot+'\worker.py"')) -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput ($projectRoot+'\runtime\project-worker-'+$stamp+'.log') -RedirectStandardError ($projectRoot+'\runtime\project-worker-'+$stamp+'-error.log')
}
