# Key is entered without echo and is held only in this PowerShell process.
$secret = Read-Host 'Qovia API Key (hidden; never paste into chat)' -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
try {
    $env:QOVIA_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
}
Write-Host 'Key configured for this window only. No file or permanent environment variable was created.'
Write-Host 'Free trial only: do not run pipeline until console confirms trial eligibility and no paid balance is present.'
Write-Host 'After reviewing storage/OCR rights, set $env:XHS_STORAGE_AUTHORIZED = "yes".'
Write-Host 'Run one note: python -B ./pipeline.py <note_id>'
Write-Host 'When finished: Remove-Item Env:QOVIA_KEY'
