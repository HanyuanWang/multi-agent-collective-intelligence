#requires -Version 5.1
<#
.SYNOPSIS
    打包 YanXu VC Studio 的 Windows 便携版。

.DESCRIPTION
    从当前仓库拼出一个可直接双击运行、不需要用户装 Python / Node / PostgreSQL 的目录：

        release/YanXu-VC-Studio-Windows-x64/
          backend/          FastAPI 服务（同时托管前端静态产物）
          frontend/out/     Next 静态导出（构建产物，不含 node_modules）
          tools/vc_scout/   采集脚本（只用 Node 内置模块）
          launcher/         启动器源码
          runtime/python/   便携 CPython + 依赖
          runtime/pgsql/    便携 PostgreSQL（bin/lib/share）
          runtime/node/     Node 运行时（跑采集脚本用）
          01_start.bat      双击启动
          02_stop_pg.bat    误关窗口后停掉残留数据库
          快速开始.txt

    然后把目录压成 zip 并写同名 .sha256。脚本只读本机已有的运行时，不动正在跑的服务。

.PARAMETER PythonHome
    基础 CPython 安装目录。默认取科研 Agent 便携包里的 runtime/python（已含 fastapi/uvicorn/psycopg）。

.PARAMETER SitePackages
    要嵌入的 site-packages。默认取 $PythonHome\Lib\site-packages。

.PARAMETER PostgresRoot
    含 bin\postgres.exe 的 pgsql 目录。

.PARAMETER NodeRoot
    含 node.exe 的目录。

.PARAMETER Version
    版本号，写进 VERSION.txt 与压缩包名。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_windows_release.ps1 -Version 1.1.0
#>
[CmdletBinding()]
param(
    [string]$PythonHome = '',
    [string]$SitePackages = '',
    [string]$PostgresRoot = '',
    [string]$NodeRoot = '',
    [string]$Version = '1.1.2',
    [string]$OutDir = '',
    [switch]$SkipArchive,
    [switch]$ReuseStage
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Repo = Split-Path -Parent $PSScriptRoot
if (-not $OutDir) { $OutDir = Join-Path $Repo 'release' }
$Name = 'YanXu-VC-Studio-Windows-x64'
$Stage = Join-Path $OutDir $Name
$Zip = Join-Path $OutDir "$Name.zip"
$Sha = "$Zip.sha256"

function Write-Step($text) {
    Write-Host ''
    Write-Host "=== $text" -ForegroundColor Cyan
}

function Invoke-Robocopy {
    # $Args 是 PowerShell 自动变量，别再拿它当参数名，否则参数被吞、robocopy 报“未复制任何文件”。
    param([string[]]$RoboArgs)
    & robocopy @RoboArgs | Out-Null
    $code = $LASTEXITCODE
    if ($code -ge 8) { throw "robocopy 失败，exit=$code : $($RoboArgs -join ' ')" }
    $global:LASTEXITCODE = 0
}

function Resolve-Defaults {
    if (-not $PythonHome) {
        $guess = 'D:\ResearchAgent\Research-Agent-Windows-x64\runtime\python'
        if (Test-Path (Join-Path $guess 'python.exe')) { $script:PythonHome = $guess }
    }
    if (-not $SitePackages -and $PythonHome) { $script:SitePackages = Join-Path $PythonHome 'Lib\site-packages' }
    if (-not $PostgresRoot) {
        foreach ($root in @('D:\ResearchAgent\Research-Agent-Windows-x64\runtime\pgsql',
                            'C:\Program Files\PostgreSQL\16', 'D:\PostgreSQL\16')) {
            if (Test-Path (Join-Path $root 'bin\postgres.exe')) { $script:PostgresRoot = $root; break }
        }
    }
    if (-not $NodeRoot) {
        $guess = 'C:\Users\' + $env:USERNAME + '\.workbuddy\binaries\node\versions\22.22.2-3'
        if (Test-Path (Join-Path $guess 'node.exe')) { $script:NodeRoot = $guess }
        elseif (Test-Path 'C:\Program Files\nodejs\node.exe') { $script:NodeRoot = 'C:\Program Files\nodejs' }
    }
}

Resolve-Defaults

Write-Step 'Inputs'
Write-Host "repo         : $Repo"
Write-Host "python home  : $PythonHome"
Write-Host "site-packages: $SitePackages"
Write-Host "postgres     : $PostgresRoot"
Write-Host "node         : $NodeRoot"
Write-Host "version      : $Version"

foreach ($pair in @(@('Python', "$PythonHome\python.exe"),
                    @('PostgreSQL', "$PostgresRoot\bin\postgres.exe"),
                    @('site-packages', $SitePackages),
                    @('Node', "$NodeRoot\node.exe"))) {
    if (-not (Test-Path $pair[1])) { throw "$($pair[0]) 不存在：$($pair[1])" }
}
if (-not (Test-Path (Join-Path $Repo 'frontend\out\index.html'))) {
    throw '前端尚未静态导出。先运行：$env:NEXT_EXPORT=1; npm run build（产物在 frontend\out）'
}

$reuse = $ReuseStage -and (Test-Path (Join-Path $Stage 'runtime\python\python.exe')) -and (Test-Path (Join-Path $Stage 'backend\app.py'))
if ($ReuseStage -and -not $reuse) { throw 'ReuseStage 指定的目录不完整，去掉该开关重跑。' }

if (-not $reuse) {
    if (Test-Path $Stage) { [System.IO.Directory]::Delete($Stage, $true) }
    New-Item -ItemType Directory -Path $Stage -Force | Out-Null

    # ------------------------------------------------------------- 源码 ----
    Write-Step '复制项目源码'
    $excludeDirs = @(
        (Join-Path $Repo '.venv'), (Join-Path $Repo '.git'),
        (Join-Path $Repo 'data'), (Join-Path $Repo 'release'), (Join-Path $Repo 'dist'),
        (Join-Path $Repo '__pycache__'), (Join-Path $Repo '.pytest_cache'),
        # node_modules 在本机是目录联接，跟着复制会拖进 300MB 且可能成环
        (Join-Path $Repo 'frontend\node_modules'),
        (Join-Path $Repo 'frontend\node_modules.partial'),
        (Join-Path $Repo 'frontend\.next')
    )
    $excludeFiles = @('.env', '*.pyc', '*.pyo', '.DS_Store', 'Thumbs.db', 'npm-install.log')
    # /XJD：不跟随目录联接
    Invoke-Robocopy (@($Repo, $Stage, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/XJD', '/R:1', '/W:1', '/XD') +
                     $excludeDirs + @('/XF') + $excludeFiles)

    foreach ($junk in @('data', '.venv', 'release', 'dist')) {
        $path = Join-Path $Stage $junk
        if (Test-Path $path) { [System.IO.Directory]::Delete($path, $true) }
    }

    # 文档里的截图必须跟着走，否则 README 里的图全断
    if (-not (Test-Path (Join-Path $Stage 'docs\screenshots'))) {
        Write-Host '警告：docs\screenshots 缺失，README 截图会断链。' -ForegroundColor Yellow
    }

    # ------------------------------------------------------- Python 运行时 ----
    Write-Step '嵌入 Python 运行时'
    $PyOut = Join-Path $Stage 'runtime\python'
    Invoke-Robocopy @($PythonHome, $PyOut, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/R:1', '/W:1',
        '/XD', 'test', 'tests', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip',
        'include', 'Doc', 'Tools', 'tcl', '__pycache__', 'lib2to3',
        '/XF', '*.pdb', '*.lib')

    if ($SitePackages -ne (Join-Path $PythonHome 'Lib\site-packages')) {
        $PySite = Join-Path $PyOut 'Lib\site-packages'
        if (Test-Path $PySite) { Remove-Item $PySite -Recurse -Force }
        New-Item -ItemType Directory -Path $PySite -Force | Out-Null
        Invoke-Robocopy @($SitePackages, $PySite, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/R:1', '/W:1',
            '/XD', '__pycache__', 'tests', 'test', '/XF', '*.pyc', '*.pyo')
    }

    # 探针字符串是交给 cmd 的，内部只能用单引号：
    # 双引号会被吃掉，print("OK") 变成 print(OK) → NameError → 整批误判依赖缺失。
    Write-Step '验证嵌入式解释器'
    $probe = Join-Path $PyOut 'python.exe'
    $probeCode = "import sys, fastapi, uvicorn, psycopg, dotenv; print('EMBED_OK', sys.version.split()[0])"
    $probeLog = Join-Path $OutDir '_probe.log'
    $ok = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        cmd /c "`"$probe`" -c `"$probeCode`" > `"$probeLog`" 2>&1"
        if ($LASTEXITCODE -eq 0) { $ok = $true; break }
        Start-Sleep -Seconds 2
    }
    $probeText = if (Test-Path $probeLog) { Get-Content $probeLog -Raw } else { '' }
    Write-Host ($probeText.Trim())
    if (Test-Path $probeLog) { try { [System.IO.File]::Delete($probeLog) } catch { } }
    if (-not $ok) { throw "嵌入式解释器导入探针失败：$probeText" }
}

# ------------------------------------------------------------ PG 运行时 ----
# 不在 reuse 分支里跳过：早期的 -ReuseStage 就漏了这段，产出一个没有数据库的包。
$PgOut = Join-Path $Stage 'runtime\pgsql'
if (-not (Test-Path (Join-Path $PgOut 'bin\postgres.exe'))) {
    Write-Step '嵌入 PostgreSQL 二进制'
    # lib\ 千万不能排除：它不止 .lib/.a，还有扩展 DLL（dict_snowball.dll 缺了 initdb 直接失败）
    Invoke-Robocopy @($PostgresRoot, $PgOut, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/R:1', '/W:1',
        '/XD', 'pgAdmin 4', 'StackBuilder', 'doc', 'include', 'Symbols', 'pgxs', 'pkgconfig')
}
foreach ($required in @('bin\postgres.exe', 'bin\initdb.exe', 'bin\pg_ctl.exe', 'bin\psql.exe', 'bin\pg_isready.exe')) {
    if (-not (Test-Path (Join-Path $PgOut $required))) { throw "PostgreSQL 运行时不完整，缺少 $required" }
}

# ---------------------------------------------------------- Node 运行时 ----
$NodeOut = Join-Path $Stage 'runtime\node'
if (-not (Test-Path (Join-Path $NodeOut 'node.exe'))) {
    Write-Step '嵌入 Node 运行时（采集脚本只用内置模块）'
    New-Item -ItemType Directory -Path $NodeOut -Force | Out-Null
    Copy-Item -Force (Join-Path $NodeRoot 'node.exe') (Join-Path $NodeOut 'node.exe')
    foreach ($extra in @('LICENSE', 'LICENSE.md', 'README.md')) {
        if (Test-Path (Join-Path $NodeRoot $extra)) { Copy-Item -Force (Join-Path $NodeRoot $extra) (Join-Path $NodeOut $extra) }
    }
}
if (-not (Test-Path (Join-Path $NodeOut 'node.exe'))) { throw 'Node 运行时缺失' }

# ---------------------------------------------------------------- 启动脚本 ----
Write-Step '生成启动脚本与说明'
Copy-Item -Force (Join-Path $Repo 'launcher\01_start.bat') (Join-Path $Stage '01_start.bat')
Copy-Item -Force (Join-Path $Repo 'launcher\02_stop_pg.bat') (Join-Path $Stage '02_stop_pg.bat')
if (Test-Path (Join-Path $Repo 'launcher\快速开始.txt')) {
    Copy-Item -Force (Join-Path $Repo 'launcher\快速开始.txt') (Join-Path $Stage '快速开始.txt')
}
Set-Content -Path (Join-Path $Stage 'VERSION.txt') -Value "$Name $Version" -Encoding UTF8

# ------------------------------------------------------------- 完整性检查 ----
Write-Step '检查产物'
$forbidden = @('.env', 'data', '.venv', 'frontend\node_modules', 'frontend\node_modules.partial', 'frontend\.next',
               'config.json', '.tyc')
foreach ($item in $forbidden) {
    if (Test-Path (Join-Path $Stage $item)) { throw "禁止发布的路径混进了包里：$item" }
}
foreach ($must in @('backend\app.py', 'frontend\out\index.html', 'frontend\out\companies\index.html',
                    'tools\vc_scout\collect.js', 'launcher\launcher.py', '01_start.bat')) {
    if (-not (Test-Path (Join-Path $Stage $must))) { throw "产物缺少必需文件：$must" }
}

# --------------------------------------------------------- 凭据闸门 ----
# 发布包绝不能带上任何人的天眼查授权信息。这里不是提醒，是硬闸：
# 扫到疑似 token / 凭据文件就中止构建，宁可不出包，也不发一个带别人凭据的 zip。
Write-Step '凭据闸门'
$leakers = Get-ChildItem -Path $Stage -Recurse -File -Include 'config.json', '*.tyc', '*.token', 'credentials*', 'cookies*' -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\runtime\\' -and $_.FullName -notmatch '\\node_modules\\' -and $_.FullName -notmatch '\\frontend\\out\\' }
if ($leakers) {
    $leakers | ForEach-Object { Write-Host "  !! $($_.FullName)" }
    throw '凭据闸门：产物里出现疑似授权文件，已中止打包'
}
# JWT（eyJ...）与 refresh token 前缀只应出现在文档示例里，源码目录里出现即视为泄漏
$scanDirs = @('tools', 'backend', 'launcher', 'docs', 'frontend')
$pattern = 'eyJhbGciOi|tyc_re_[A-Za-z0-9]{8,}'
foreach ($dir in $scanDirs) {
    $p = Join-Path $Stage $dir
    if (-not (Test-Path $p)) { continue }
    $textFiles = Get-ChildItem -Path $p -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @('.js', '.py', '.json', '.md', '.txt', '.ts', '.tsx', '.sql', '.bat', '.env') }
    $hit = $textFiles | Select-String -Pattern $pattern -ErrorAction SilentlyContinue |
        Where-Object { $_.Line -notmatch 'tyc_re_\.\.\.|Bearer \.\.\.|<your|示例' } |
        Select-Object -First 3
    if ($hit) {
        $hit | ForEach-Object { Write-Host "  !! $($_.Path):$($_.LineNumber) $($_.Line.Trim())" }
        throw "凭据闸门：$dir 下出现疑似真实 token，已中止打包"
    }
}

$sizeMb = [math]::Round((Get-ChildItem $Stage -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB, 1)
$fileCount = (Get-ChildItem $Stage -Recurse -File | Measure-Object).Count
Write-Host "staged: $fileCount 个文件，$sizeMb MB"

if (-not $SkipArchive) {
    Write-Step '压缩'
    if (Test-Path $Zip) { [System.IO.File]::Delete($Zip) }
    # 用系统自带 bsdtar：比 .NET ZipFile 快，也不受部分主机禁用 Add-Type 的影响
    $tarCmd = Get-Command tar.exe -ErrorAction SilentlyContinue
    if ($tarCmd) {
        Push-Location $OutDir
        & $tarCmd.Source -a -c -f $Zip $Name
        $rc = $LASTEXITCODE
        Pop-Location
        if ($rc -ne 0) { throw "tar 失败，exit=$rc" }
    }
    else {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::CreateFromDirectory($Stage, $Zip, [System.IO.Compression.CompressionLevel]::Optimal, $true)
    }
    $zipMb = [math]::Round((Get-Item $Zip).Length / 1MB, 1)
    Write-Host "archive: $Zip ($zipMb MB)"

    Write-Step '计算校验和'
    $hash = (Get-FileHash -Path $Zip -Algorithm SHA256).Hash.ToLower()
    "$hash  $Name.zip" | Set-Content -Path $Sha -Encoding ASCII
    Write-Host "sha256 : $hash"
}

Write-Step '完成'
Write-Host "stage : $Stage"
if (-not $SkipArchive) {
    Write-Host "zip   : $Zip"
    Write-Host "sha256: $Sha"
}
