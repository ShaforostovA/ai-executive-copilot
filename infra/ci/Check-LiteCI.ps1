# Read-only GitLab diagnostics. Do not print traces, findings or credentials.
[CmdletBinding()]
param([switch]$Original)
$ErrorActionPreference = 'Stop'
$project = 'projects/ai-executive-copilot-team%2Fai-executive-copilot'
function Get-LiteGitLabJson([string]$Path) {
    $payload = & glab api --hostname gitlab.com "$project/$Path"
    if ($LASTEXITCODE -ne 0) { throw 'GitLab API failed. Check glab login and artifact access.' }
    return (($payload -join "`n") | ConvertFrom-Json)
}
if ($Original) {
    $pipelineId = 3242794667L
    $sha = '7be82957940baef001e9e50eec6ea5da0aad1333'
} else {
    $sha = git -C "$PSScriptRoot/../.." rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Cannot determine local SHA.' }
    $mr = Get-LiteGitLabJson 'merge_requests/52'
    if ($mr.source_branch -ne 'feat/kimi/lite-settings' -or $mr.sha -ne $sha -or
        $mr.source_project_id -ne $mr.target_project_id -or $mr.head_pipeline.sha -ne $sha) {
        throw 'MR !52 or its latest pipeline does not match local HEAD.'
    }
    $pipelineId = [long]$mr.head_pipeline.id
}
$pipeline = Get-LiteGitLabJson "pipelines/$pipelineId"
if ($pipeline.sha -ne $sha) { throw 'Unexpected pipeline SHA.' }
Write-Host "Pipeline $pipelineId $sha $($pipeline.status)"
$jobs = Get-LiteGitLabJson "pipelines/$pipelineId/jobs?per_page=100"
$jobs | Select-Object id,name,status | Format-Table
$backend = @($jobs | Where-Object name -eq 'backend:test:postgresql')
if ($backend.Count -eq 1 -and $backend[0].status -eq 'failed') {
    $log = & glab api --hostname gitlab.com "$project/jobs/$($backend[0].id)/trace"
    if ($LASTEXITCODE -eq 0) {
        foreach ($marker in @('Disposable service qdrant:6333','dns errno=','tcp errno=','tcp timeout','http timeout','http status=','http protocol error','probably didn''t start properly','OOMKilled')) {
            if ($log -match [regex]::Escape($marker)) { Write-Host "Trace marker: $marker" }
        }
    } else { Write-Warning 'Job trace unavailable.' }
}
$secret = @($jobs | Where-Object name -eq 'secret_detection')
if ($secret.Count -ne 1 -or $secret[0].status -ne 'success') { throw 'Secret Detection not successful yet.' }
$report = Get-LiteGitLabJson "jobs/$($secret[0].id)/artifacts/gl-secret-detection-report.json"
if ($report.scan.status -ne 'success' -or $report.vulnerabilities -isnot [array]) { throw 'Missing or invalid security report.' }
if ($report.vulnerabilities.Count -ne 0) { throw 'Findings require private review. Values withheld.' }
Write-Host 'SECRET_DETECTION_CLEAR'
if ($pipeline.status -ne 'success' -or $backend.Count -ne 1 -or $backend[0].status -ne 'success') {
    throw 'Pipeline or PostgreSQL integration job not green.'
}
Write-Host "CI_OK $sha"
