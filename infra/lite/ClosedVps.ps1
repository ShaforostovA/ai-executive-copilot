[CmdletBinding()]
param(
    [ValidateSet('Build','Benchmark','Publish','Deploy','Check','Account','Resume','Tunnel','Backup','RetryBackup','RestoreVerification','Rollback','Status','PreparePreferences','UpdatePreferences','UndoPreferences','PublishPreferences','CheckPreferencesCI','EnableYandexRead','DisableYandexRead','VerifyPreferences')]
    [string]$Action='Status'
)
$ErrorActionPreference='Stop'
if ($Action -eq 'RestoreVerification') { $Action='Backup' }
if ($Action -in 'Build','Benchmark') {
    Write-Host 'Shared Docker Desktop build. Private image names, internal networks and no published test ports.'
}
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = Join-Path $root 'backend\.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { $python = Join-Path (Resolve-Path (Join-Path $root '..\..')).Path 'backend\.venv\Scripts\python.exe' }
if (!(Test-Path -LiteralPath $python)) { throw "Missing Python environment: $python" }
Push-Location $root
try {
    & $python -B (Join-Path $PSScriptRoot 'closed.py') $Action
    if ($LASTEXITCODE -ne 0) { throw "Stopped: $Action (exit $LASTEXITCODE). Read the message above." }
} finally { Pop-Location }
