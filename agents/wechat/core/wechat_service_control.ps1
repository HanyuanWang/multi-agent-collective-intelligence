param(
 [ValidateSet('status','start','restart')][string]$Action='status',
 [ValidateSet('research','investment','both')][string]$Agent='both',
 [string]$Python='D:\Program Files\python\python.exe'
)
$ErrorActionPreference='Stop'
$base=Split-Path $PSScriptRoot -Parent
$agents=if($Agent -eq 'both'){@('research','investment')}else{@($Agent)}
foreach($name in $agents){
 $root=Join-Path $base "wechat-$name-agent"
 $entry=Join-Path $root 'run.py'
 $config=Get-Content -LiteralPath (Join-Path $root 'agent-config.json') -Raw | ConvertFrom-Json
 if($config.agent_id -ne $name){throw 'Agent identity configuration mismatch'}
 $uri="http://127.0.0.1:$($config.port)/api/split/state"
 $owned=@(Get-CimInstance Win32_Process | Where-Object {
   $_.Name -in @('python.exe','pythonw.exe') -and
   ($_.CommandLine -match ('(?:^|[\s"''])'+[regex]::Escape($entry)+'(?:[\s"'']|$)'))
 })
 $state=$null
 try{$state=Invoke-RestMethod -Uri $uri -TimeoutSec 8}catch{}
 if($state -and $state.agent_id -ne $name){throw "Port $($config.port) belongs to another service"}
 if($Action -eq 'restart'){
  if(-not $state -and $owned.Count){throw 'Owned process is unresponsive; inspect it before restarting'}
  if($state -and @($state.runs | Where-Object {$_.status -in @('QUEUED','RUNNING')}).Count){throw 'Active collection exists; restart refused to preserve work'}
  foreach($proc in $owned){Stop-Process -Id $proc.ProcessId -ErrorAction Stop;Wait-Process -Id $proc.ProcessId -Timeout 15 -ErrorAction SilentlyContinue}
  $state=$null;$owned=@()
 }
 if($Action -in @('start','restart') -and -not $state){
  if($owned.Count){throw 'A process already owns this entry; do not duplicate it'}
  if(@(Get-NetTCPConnection -State Listen -LocalPort $config.port -ErrorAction SilentlyContinue).Count){throw "Port $($config.port) is occupied"}
  if(-not (Test-Path -LiteralPath $Python)){throw 'Supply a valid Python executable using -Python'}
  $log=Join-Path $root 'logs';New-Item -ItemType Directory -Path $log -Force | Out-Null
  $stamp=Get-Date -Format 'yyyyMMdd-HHmmss-fff'
  Start-Process -FilePath $Python -ArgumentList @('-B',"`"$entry`"") -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $log "$stamp.out.log") -RedirectStandardError (Join-Path $log "$stamp.err.log") | Out-Null
  for($i=0;$i -lt 15;$i++){
   Start-Sleep -Seconds 1
   try{$state=Invoke-RestMethod -Uri $uri -TimeoutSec 3;break}catch{}
  }
  if(-not $state){throw "Service did not become ready; inspect $log"}
 }
 [pscustomobject]@{agent=$name;port=$config.port;reachable=[bool]$state;shared_worker=if($state){$state.worker_alive}else{$false};url="http://127.0.0.1:$($config.port)";action=$Action} | ConvertTo-Json -Compress
}
