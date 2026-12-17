$ErrorActionPreference='Stop'
$pipelineRoot='D:\YanXu\investment-agent\xiaohongshu-intelligence'
$pipelinePython='D:\Program Files\python\python.exe'
if(-not (Test-Path -LiteralPath $pipelinePython)){throw ('python.exe not found: '+$pipelinePython)}
$pipelineRunning=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 18779 -State Listen -ErrorAction SilentlyContinue
if(-not $pipelineRunning){
  $env:PYTHONIOENCODING='utf-8'
  $pipelineStamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
  Start-Process -FilePath $pipelinePython -ArgumentList @('-u','-B',('"'+$pipelineRoot+'\pipeline_worker.py"')) -WorkingDirectory $pipelineRoot -WindowStyle Hidden -RedirectStandardOutput ($pipelineRoot+'\runtime\pipeline-worker-'+$pipelineStamp+'.log') -RedirectStandardError ($pipelineRoot+'\runtime\pipeline-worker-'+$pipelineStamp+'-error.log')
}
