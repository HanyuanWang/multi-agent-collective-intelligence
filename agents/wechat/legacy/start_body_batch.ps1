param(
    [switch]$Execute,
    [string]$PythonPath = 'D:\Program Files\python\python.exe',
    [string]$Manifest = '',
    [ValidateRange(1,50)][int]$Limit = 12,
    [ValidateRange(30,3600)][int]$MaxSeconds = 600,
    [ValidateRange(5,600)][int]$MinHostSeconds = 60,
    [switch]$Wait
)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$pythonExecutable = (Resolve-Path -LiteralPath $PythonPath -ErrorAction Stop).Path
if ([IO.Path]::GetFileName($pythonExecutable) -ne 'python.exe') { throw 'Validated python.exe is required' }
$logRoot = Join-Path $projectRoot 'runtime\body-batches\launches'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$launchId = (Get-Date -Format 'yyyyMMddTHHmmssfff') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
$stdoutPath = Join-Path $logRoot ($launchId + '.stdout.log')
$stderrPath = Join-Path $logRoot ($launchId + '.stderr.log')
$runnerArguments = @('-B', (Join-Path $projectRoot 'wi_body_batch.py'))
if ($Execute) {
    if ($Manifest) { $runnerArguments += @('run','--manifest',$Manifest) }
    else { $runnerArguments += @('once','--limit',"$Limit") }
    $runnerArguments += @('--execute','--max-seconds',"$MaxSeconds",'--min-host-seconds',"$MinHostSeconds")
} else {
    $runnerArguments += @('plan','--limit',"$Limit")
    if ($Manifest) { $runnerArguments += @('--manifest',$Manifest) }
}
$env:PYTHONIOENCODING = 'utf-8'
$process = Start-Process -FilePath $pythonExecutable -ArgumentList $runnerArguments -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru
$receipt = [ordered]@{ launch_id=$launchId; pid=$process.Id; execute=[bool]$Execute; manifest=$Manifest; max_seconds=$MaxSeconds; min_host_seconds=$MinHostSeconds; stdout=$stdoutPath; stderr=$stderrPath; global_scheduler_started=$false; channels_unpaused=$false }
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $logRoot ($launchId+'.json')) -Encoding UTF8
$receipt | ConvertTo-Json
if ($Wait) { $process.WaitForExit(); exit $process.ExitCode }
