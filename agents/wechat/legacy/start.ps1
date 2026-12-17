$ErrorActionPreference='Stop'
$agentRoot=$PSScriptRoot
$pythonPath=(Get-Command python -ErrorAction Stop).Source
# All manual and scheduled launches share the same cross-process admission lock.
# A slow health request preserves the existing process; it never implies absence.
$output=& $pythonPath -X utf8 -B (Join-Path $agentRoot 'ensure_running.py') --agent-only
if($LASTEXITCODE -ne 0) { throw 'Launcher failed. Existing processes and data were preserved.' }
$result=$output | ConvertFrom-Json
$url="http://127.0.0.1:$($result.port)"
switch($result.agent.state) {
    'READY' { Write-Output "WeChat Agent already running: $url"; exit 0 }
    'STARTED' { Write-Output "WeChat Agent starting (PID $($result.agent.started_pid)): $url"; exit 0 }
    'DEGRADED_EXISTING' {
        Write-Warning 'An existing listener or service process was found, but its health request did not complete. No duplicate was started.'
        Write-Output "WeChat Agent: $url"
        exit 2
    }
    default { throw "Startup blocked: $($result.agent.reason)" }
}
