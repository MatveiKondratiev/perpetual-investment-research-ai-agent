param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 45
)

$ErrorActionPreference = 'Stop'
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmssfff')

function Wait-ForJob {
    param([string]$JobId, [string]$Awaiting)
    $until = (Get-Date).AddSeconds($WaitSeconds)
    do {
        $job = Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$JobId"
        if ($job.status -eq 'WAITING_EVENT' -and $job.awaiting -eq $Awaiting) { return $job }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach awaiting=$Awaiting. Last status: $($job.status), $($job.awaiting)"
}

function Wait-ForApi {
    $until = (Get-Date).AddSeconds($WaitSeconds)
    do {
        try {
            Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
            return
        }
        catch { Start-Sleep -Seconds 1 }
    } while ((Get-Date) -lt $until)
    throw 'API did not become healthy before the material-route test.'
}

# This scenario is deliberately deterministic: it tests the route itself,
# not the availability or wording of an external LLM.
$env:AGENT_DECISION_MODE = 'simulator'
$env:SIMULATED_INITIAL_ACTION = 'REQUEST_MATERIAL'

try {
    docker compose --progress quiet --env-file .env up --build -d --force-recreate api worker
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the material-route stand.' }
    Wait-ForApi

    $deadline = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
    $payload = @{
        tenant_id = 'material-demo'
        company_name = 'HeadHunter'
        research_question = 'What in the submitted materials confirms, weakens, or changes the company investment thesis?'
        deadline_at = $deadline
        priority = 10
    } | ConvertTo-Json
    $job = Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
        -Headers @{ 'Idempotency-Key' = "material-request-$runId" } `
        -ContentType 'application/json' -Body $payload

    $job = Wait-ForJob -JobId $job.job_id -Awaiting 'material'
    Write-Host 'Material request: workflow is waiting for the missing source'

    # Keep this script ASCII-only: Windows PowerShell may otherwise parse a
    # UTF-8 Cyrillic filename as broken source code. The returned runtime path
    # is still the actual local PDF under the approved collection root.
    $sourceRoot = (Resolve-Path 'DATA EXAMPLES').Path
    $pdf = Get-ChildItem -LiteralPath $sourceRoot -Recurse -Filter '*.pdf' |
        Sort-Object Length |
        Select-Object -First 1
    if ($null -eq $pdf) { throw 'Expected at least one PDF under DATA EXAMPLES.' }
    $relativePath = $pdf.FullName.Substring($sourceRoot.Length + 1).Replace('\', '/')
    $event = @{
        event_type = 'MATERIAL_SUBMITTED'
        material = @{
            source_id = 'technical-pdf'
            kind = 'ANNUAL_REPORT'
            relative_path = $relativePath
        }
    } | ConvertTo-Json -Depth 4
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$($job.job_id)/events" `
        -Headers @{ 'Event-Id' = "material-submitted-$runId" } `
        -ContentType 'application/json' -Body $event | Out-Null

    $job = Wait-ForJob -JobId $job.job_id -Awaiting 'approval'
    $draft = Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$($job.job_id)/draft"
    if ($draft.version -ne 1) { throw 'Expected the first draft after material submission.' }
    Write-Host 'Material route completed: PDF was added, evidence was re-extracted, draft awaits approval'
}
finally {
    Remove-Item Env:AGENT_DECISION_MODE -ErrorAction SilentlyContinue
    Remove-Item Env:SIMULATED_INITIAL_ACTION -ErrorAction SilentlyContinue
    docker compose --progress quiet --env-file .env up --build -d --force-recreate api worker | Out-Null
}
