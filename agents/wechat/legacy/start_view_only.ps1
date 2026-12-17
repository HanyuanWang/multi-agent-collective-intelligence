$ErrorActionPreference='Stop'
$env:WI_DISABLE_WORKER='1'
$env:WI_READ_ONLY='1'
$env:WI_PORT='18782'
$viewPython='D:\Program Files\python\python.exe'
$viewScript=Join-Path $PSScriptRoot 'ensure_view_only.py'
$viewOut=Join-Path $PSScriptRoot 'logs\view-only-launch.log'
$viewErr=Join-Path $PSScriptRoot 'logs\view-only-launch-error.log'
& $viewPython -X utf8 -B $viewScript 1>> $viewOut 2>> $viewErr
exit $LASTEXITCODE
