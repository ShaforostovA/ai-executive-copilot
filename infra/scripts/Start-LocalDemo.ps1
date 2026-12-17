[CmdletBinding()]
param(
    [switch]$NoOpen,
    [ValidateRange(1024, 65535)]
    [int]$PostgresPort = 55432
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$StateDirectory = Join-Path $Root ".local-demo"
$Python = Join-Path $Backend ".venv/Scripts/python.exe"
$DatabaseUrl = "postgresql+asyncpg://copilot_local_demo:local_demo_postgres_only@127.0.0.1:${PostgresPort}/copilot_local_demo" # gitleaks:allow
. (Join-Path $PSScriptRoot "LocalDemoCompose.ps1") -PostgresPort $PostgresPort

function Test-LocalPort([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $null = $client.ConnectAsync("127.0.0.1", $Port).Wait(300)
        return $client.Connected
    }
    catch {
        return $false
    }
    finally {
        $client.Dispose()
    }
}

foreach ($command in @("docker", "node", "npm.cmd", "ffmpeg", "ffprobe")) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
        throw "Required dependency '$command' is not available in PATH."
    }
}
foreach ($endpoint in @(@("Backend", 8000), @("Frontend", 5173))) {
    if (Test-LocalPort $endpoint[1]) {
        throw "$($endpoint[0]) port $($endpoint[1]) is already in use. Stop the local demo or free the port first."
    }
}
if (Test-LocalPort $PostgresPort) {
    $existing = & docker @ComposeArguments ps --status running -q postgres
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed to query local PostgreSQL." }
    $binding = $null
    if ($existing) {
        $binding = & docker @ComposeArguments port postgres 5432
        if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed to inspect local PostgreSQL port." }
    }
    if ($binding -ne "127.0.0.1:$PostgresPort") {
        throw "PostgreSQL port $PostgresPort is already in use. Choose another port with -PostgresPort; do not stop other projects."
    }
}

New-Item -ItemType Directory -Force -Path $StateDirectory | Out-Null
$env:COPILOT_DATABASE_URL = $DatabaseUrl
$env:COPILOT_ENVIRONMENT = "development"
$env:COPILOT_USE_DEMO_REPOSITORY = "false"
$env:COPILOT_SESSION_COOKIE_SECURE = "false"
$env:COPILOT_DEMO_SEED_PASSWORD = "local_demo_password_only"
$env:COPILOT_CREDENTIAL_ENCRYPTION_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
$env:COPILOT_GIGACHAT_ENABLED = "false"
$env:COPILOT_GIGACHAT_REQUESTS_PER_MINUTE = "100"
$env:COPILOT_GIGACHAT_DAILY_REQUEST_LIMIT = "100"
$env:COPILOT_YANDEX_AUTO_SYNC_ENABLED = "false"
$env:COPILOT_SEMANTIC_ENABLED = "true"
$env:COPILOT_SEMANTIC_USE_MOCK_PROVIDERS = "true"
$env:COPILOT_SEMANTIC_INDEX_WORKER_ENABLED = "true"
$env:COPILOT_SEMANTIC_RECONCILE_ON_STARTUP = "true"
$env:COPILOT_ASSISTANT_ENABLED = "true"
$env:COPILOT_ASSISTANT_USE_MOCK_PROVIDER = "true"
$env:COPILOT_TELEGRAM_TRANSPORT = "mock"
$env:COPILOT_TELEGRAM_BOT_USERNAME = "copilot_demo_bot"
$env:COPILOT_TRANSCRIPTION_PROVIDER = "mock"
$env:COPILOT_TRANSCRIPTION_DIARIZATION = "mock"
$env:COPILOT_TRANSCRIPTION_ISOLATION = "inprocess"
$env:COPILOT_TRANSCRIPTION_STORAGE_DIR = Join-Path $StateDirectory "meetings"
$env:COPILOT_TRANSCRIPTION_WORK_DIR = Join-Path $StateDirectory "transcription-work"
$env:COPILOT_TRANSCRIPTION_POLL_SECONDS = "0.2"
$env:COPILOT_LOGIN_RATE_LIMIT_ATTEMPTS = "100"

& docker @ComposeArguments up -d postgres
if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed to start local PostgreSQL." }

if (-not (Test-Path $Python)) {
    & py -3.13 -m venv (Join-Path $Backend ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Python 3.13 virtual environment creation failed." }
}
& $Python -c "import importlib.util, sys; sys.exit(importlib.util.find_spec('copilot_api') is None)"
if ($LASTEXITCODE -ne 0) {
    & $Python -m pip install --disable-pip-version-check -e "${Backend}[dev]" -c (Join-Path $Backend "requirements.lock")
    if ($LASTEXITCODE -ne 0) { throw "Backend dependency installation failed." }
}

$ready = $false
for ($attempt = 0; $attempt -lt 45; $attempt++) {
    & docker @ComposeArguments exec -T postgres pg_isready -U $env:POSTGRES_USER -d $env:POSTGRES_DB | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $ready = $true
        break
    }
    Start-Sleep -Seconds 1
}
if (-not $ready) { throw "Local PostgreSQL did not become ready." }

Push-Location $Backend
try {
    & $Python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic migration failed." }
    & $Python "scripts/seed_demo_data.py"
    if ($LASTEXITCODE -ne 0) { throw "Synthetic demo seed failed." }
}
finally {
    Pop-Location
}

foreach ($name in @("backend", "frontend", "telegram", "transcription")) {
    $pidPath = Join-Path $StateDirectory "$name.pid"
    if (Test-Path $pidPath) {
        $existingPid = [int](Get-Content $pidPath -Raw)
        if (Get-Process -Id $existingPid -ErrorAction SilentlyContinue) {
            throw "$name is already running with PID $existingPid. Use Stop-LocalDemo.ps1 first."
        }
        Remove-Item $pidPath
    }
}

if (-not (Test-Path (Join-Path $Frontend "node_modules/vite/bin/vite.js"))) {
    & npm.cmd ci --prefix $Frontend
    if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
}

$BackendProcess = Start-Process -FilePath $Python `
    -ArgumentList "scripts/mock_vertical_slice_server.py" `
    -WorkingDirectory $Backend -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $StateDirectory "backend.out.log") `
    -RedirectStandardError (Join-Path $StateDirectory "backend.err.log")
$BackendProcess.Id | Set-Content (Join-Path $StateDirectory "backend.pid")

$TelegramProcess = Start-Process -FilePath $Python `
    -ArgumentList "-m", "copilot_api.telegram", "all" `
    -WorkingDirectory $Backend -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $StateDirectory "telegram.out.log") `
    -RedirectStandardError (Join-Path $StateDirectory "telegram.err.log")
$TelegramProcess.Id | Set-Content (Join-Path $StateDirectory "telegram.pid")

$TranscriptionProcess = Start-Process -FilePath $Python `
    -ArgumentList "-m", "copilot_api.transcription", "worker" `
    -WorkingDirectory $Backend -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $StateDirectory "transcription.out.log") `
    -RedirectStandardError (Join-Path $StateDirectory "transcription.err.log")
$TranscriptionProcess.Id | Set-Content (Join-Path $StateDirectory "transcription.pid")

$Node = (Get-Command node -ErrorAction Stop).Source
$FrontendProcess = Start-Process -FilePath $Node `
    -ArgumentList "node_modules/vite/bin/vite.js", "--host", "127.0.0.1", "--port", "5173" `
    -WorkingDirectory $Frontend -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $StateDirectory "frontend.out.log") `
    -RedirectStandardError (Join-Path $StateDirectory "frontend.err.log")
$FrontendProcess.Id | Set-Content (Join-Path $StateDirectory "frontend.pid")

$ready = $false
for ($attempt = 0; $attempt -lt 60; $attempt++) {
    try {
        $response = Invoke-RestMethod -Uri "http://127.0.0.1:8000/readyz" -TimeoutSec 2
        if ($response.checks.database -eq "ok") {
            $ready = $true
            break
        }
    }
    catch {
        Start-Sleep -Seconds 1
    }
}
if (-not $ready) {
    Write-Host "Backend did not become ready. Inspect .local-demo logs and run Stop-LocalDemo.ps1."
    exit 1
}

Write-Host "Local demo: http://127.0.0.1:5173"
Write-Host "Login: demo@example.test"
Write-Host "Synthetic password: local_demo_password_only"
Write-Host "External GigaChat/IMAP APIs are disabled; mock providers and synthetic DEMO data are used."
Write-Host "Stop: powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra/scripts/Stop-LocalDemo.ps1"
if (-not $NoOpen) { Start-Process "http://127.0.0.1:5173" }
