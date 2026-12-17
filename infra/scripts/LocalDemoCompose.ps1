# Dot-sourced by both launchers before any Compose call, including read-only probes.
param([int]$PostgresPort = 55432)

# Use only the synthetic settings below, even when invoked outside the repository.
$env:COMPOSE_DISABLE_ENV_FILE = "true"
Remove-Item Env:COMPOSE_ENV_FILES -ErrorAction SilentlyContinue
$env:POSTGRES_USER = "copilot_local_demo"
$env:POSTGRES_DB = "copilot_local_demo"
$env:POSTGRES_PASSWORD = "local_demo_postgres_only"
$env:COPILOT_LOCAL_POSTGRES_PORT = "$PostgresPort"

$ComposeArguments = @(
    "compose", "-p", "copilot-local-demo",
    "-f", (Join-Path $Root "infra/compose.dev.yml"),
    "-f", (Join-Path $Root "infra/compose.local-demo.yml")
)
