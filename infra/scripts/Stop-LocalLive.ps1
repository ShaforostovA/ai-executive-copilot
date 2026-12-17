$ErrorActionPreference = 'Stop'
& py -3.13 (Join-Path $PSScriptRoot 'local_live.py') stop
exit $LASTEXITCODE
