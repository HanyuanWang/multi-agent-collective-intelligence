$ErrorActionPreference='Stop'
$core=$PSScriptRoot
$intent=Join-Path $core 'runtime\investment-service-intent.json'
if(-not (Test-Path -LiteralPath $intent)){exit 0}
$state=Get-Content -LiteralPath $intent -Raw | ConvertFrom-Json
if($state.mode -ne 'running'){exit 0}
# Start-only control verifies exact process owner and port; never kills a host.
# Source pauses, quotas, old jobs and the independent research platform are untouched.
& (Join-Path $core 'wechat_service_control.ps1') -Action start -Agent investment
if(-not $?){exit 1}
