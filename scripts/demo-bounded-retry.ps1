param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 45
)

$ErrorActionPreference = 'Stop'
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmssfff')
$researchQuestion = 'What in the submitted materials confirms, weakens, or changes the company investment thesis?'

function Get-JobStatus {
    param([string]$JobId)
    Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$JobId"
}

function Wait-ForStatus {
    param([string]$JobId, [string]$ExpectedStatus)
    $until = (Get-Date).AddSeconds($WaitSeconds)
    do {
        $job = Get-JobStatus -JobId $JobId
        if ($job.status -eq $ExpectedStatus) { return $job }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach $ExpectedStatus. Current status: $($job.status)"
}

try {
    # Every external registry call now returns 503 before saving an effect.
    $env:REGISTRY_FORCE_FAILURE = '1'
    docker compose --env-file .env up --build -d --force-recreate registry api worker
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the bounded-retry test stand.' }
    for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
        try {
            Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
            break
        }
        catch {
            if ($attempt -eq $WaitSeconds) { throw 'API did not become healthy before the retry test.' }
            Start-Sleep -Seconds 1
        }
    }

    $payload = @{
        tenant_id = 'retry-demo'
        company_name = 'Bounded retry demo'
        research_question = $researchQuestion
        deadline_at = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
        priority = 10
    } | ConvertTo-Json
    $job = Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
        -Headers @{ 'Idempotency-Key' = "bounded-retry-$runId" } `
        -ContentType 'application/json' -Body $payload
    $job = Wait-ForStatus -JobId $job.job_id -ExpectedStatus 'WAITING_EVENT'

    $approval = @{ event_type = 'APPROVED'; approval_id = $job.approval_id } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$($job.job_id)/events" `
        -Headers @{ 'Event-Id' = "retry-demo-$runId" } `
        -ContentType 'application/json' -Body $approval | Out-Null
    Wait-ForStatus -JobId $job.job_id -ExpectedStatus 'FAILED' | Out-Null

    $registryLogs = (docker compose logs registry --tail 120) -join "`n"
    $failureCount = [regex]::Matches($registryLogs, 'POST /publications.* 503').Count
    if ($failureCount -ne 3) {
        throw "Expected exactly 3 bounded publication attempts, observed $failureCount."
    }
    Write-Host 'Bounded retry: 3 failed attempts then FAILED'
}
finally {
    # Leave ordinary local runs with the failure injector disabled.
    $env:REGISTRY_FORCE_FAILURE = '0'
    docker compose --env-file .env up --build -d --force-recreate registry | Out-Null
}
