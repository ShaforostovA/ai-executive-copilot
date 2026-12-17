[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$StateDirectory = Join-Path $Root ".local-demo"
. (Join-Path $PSScriptRoot "LocalDemoCompose.ps1")

foreach ($name in @("backend", "frontend", "telegram", "transcription")) {
    $pidPath = Join-Path $StateDirectory "$name.pid"
    if (-not (Test-Path $pidPath)) { continue }
    $processId = [int](Get-Content $pidPath -Raw)
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
    if ($process) {
        if ($process.ProcessName -notmatch "^(python|python3|node)$") {
            throw "Refusing to stop unexpected process $processId ($($process.ProcessName))."
        }
        Stop-Process -Id $processId
    }
    Remove-Item $pidPath
}

& docker @ComposeArguments down
if ($LASTEXITCODE -ne 0) { throw "Docker Compose shutdown failed." }
Write-Host "Local demo stopped. PostgreSQL data volume is preserved."
