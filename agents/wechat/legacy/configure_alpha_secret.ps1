$selectionFile = Join-Path $PSScriptRoot 'alpha_provider_selection.json'
if (Test-Path -LiteralPath $selectionFile) {
 $selection = Get-Content -LiteralPath $selectionFile -Raw -Encoding UTF8 | ConvertFrom-Json
 if ($selection.provider -eq 'RABYTE_ALPHAPAI') {
  Write-Host 'Provider mismatch: this legacy setup is for seek-alpha.cn, not Rabyte AlphaPai. No secret will be requested or saved.'
  Read-Host 'Press Enter to close'
  exit 1
 }
}
$ErrorActionPreference = 'Stop'
Write-Host 'Alpha MCP: paste client_secret below. Input is hidden; do not paste it into chat.'
$secureValue = Read-Host 'client_secret' -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureValue)
try {
 $alphaValue = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim()
 if (-not $alphaValue -or $alphaValue.Contains("`r") -or $alphaValue.Contains("`n")) { throw 'Empty or multiline secret rejected' }
 [Environment]::SetEnvironmentVariable('ALPHA_MCP_CLIENT_SECRET',$alphaValue,'User')
 $env:ALPHA_MCP_CLIENT_SECRET = $alphaValue
 Write-Host 'Saved to Windows user environment. Testing initialize/tools-list only...'
 & 'D:\Program Files\python\python.exe' -B 'D:\YanXu\investment-agent\wechat-intelligence\alpha_mcp_preflight.py'
 Write-Host 'Restart Codex completely to load the new environment. No paid tools were called.'
} finally {
 [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
 $alphaValue = $null
 $secureValue.Dispose()
}
Read-Host 'Press Enter to close'
