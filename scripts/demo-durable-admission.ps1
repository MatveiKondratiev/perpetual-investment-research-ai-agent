param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 45
)

$ErrorActionPreference = 'Stop'
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmssfff')

function Read-Job {
    param([string]$JobId)
    Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$JobId"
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
    throw 'API did not become healthy before the admission test.'
}

function Wait-ForApproval {
    param([string]$JobId)
    $until = (Get-Date).AddSeconds($WaitSeconds)
    do {
        $job = Read-Job -JobId $JobId
        if ($job.status -eq 'WAITING_EVENT' -and $job.awaiting -eq 'approval') { return }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach approval. Last status: $($job.status), $($job.awaiting)"
}

# One permit and a deliberate five-second expensive step make waiting visible.
$env:AGENT_DECISION_MODE = 'simulator'
$env:SIMULATED_INITIAL_ACTION = 'CREATE_DRAFT'
$env:ADMISSION_GLOBAL_LIMIT = '1'
$env:ADMISSION_TENANT_LIMIT = '1'
$env:SIMULATED_DRAFT_DELAY_SECONDS = '5'

try {
    docker compose --progress quiet --env-file .env up --build -d --force-recreate api worker
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the admission stand.' }
    Wait-ForApi

    $jobs = @()
    foreach ($tenant in @('tenant-a', 'tenant-b', 'tenant-a')) {
        $payload = @{
            tenant_id = $tenant
            company_name = "Admission $tenant"
            research_question = 'What in the submitted materials confirms, weakens, or changes the company investment thesis?'
            deadline_at = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
            priority = 0
        } | ConvertTo-Json
        $jobs += Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
            -Headers @{ 'Idempotency-Key' = "admission-$tenant-$runId-$($jobs.Count)" } `
            -ContentType 'application/json' -Body $payload
    }

    Start-Sleep -Seconds 2
    $snapshots = @($jobs | ForEach-Object { Read-Job -JobId $_.job_id })
    $queued = @($snapshots | Where-Object { $_.awaiting -eq 'admission' })
    if ($queued.Count -lt 1) { throw 'Expected at least one real job to wait for an admission permit.' }
    Write-Host "Durable admission: $($queued.Count) real job(s) waited for a permit"

    foreach ($job in $jobs) { Wait-ForApproval -JobId $job.job_id }
    Write-Host 'Durable admission completed: all queued jobs progressed after permits were released'
}
finally {
    Remove-Item Env:AGENT_DECISION_MODE -ErrorAction SilentlyContinue
    Remove-Item Env:SIMULATED_INITIAL_ACTION -ErrorAction SilentlyContinue
    Remove-Item Env:ADMISSION_GLOBAL_LIMIT -ErrorAction SilentlyContinue
    Remove-Item Env:ADMISSION_TENANT_LIMIT -ErrorAction SilentlyContinue
    Remove-Item Env:SIMULATED_DRAFT_DELAY_SECONDS -ErrorAction SilentlyContinue
    docker compose --progress quiet --env-file .env up --build -d --force-recreate api worker | Out-Null
}
