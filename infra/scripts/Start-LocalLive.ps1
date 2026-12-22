param([ValidateSet("init","check","start","user","usage")][string]$Action = "start")
$ErrorActionPreference = 'Stop'
& py -3.13 (Join-Path $PSScriptRoot 'local_live.py') $Action
exit $LASTEXITCODE
