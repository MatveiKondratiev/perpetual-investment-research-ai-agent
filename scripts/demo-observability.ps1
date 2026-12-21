param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 35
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

docker compose --env-file .env up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the observability test stand.' }
for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
    try {
        Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
        break
    }
    catch {
        if ($attempt -eq $WaitSeconds) { throw 'API did not become healthy before the observability test.' }
        Start-Sleep -Seconds 1
    }
}

$payload = @{
    tenant_id = 'trace-demo'
    company_name = 'Observability demo'
    research_question = $researchQuestion
    deadline_at = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
    priority = 10
} | ConvertTo-Json
$job = Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
    -Headers @{ 'Idempotency-Key' = "trace-demo-$runId" } `
    -ContentType 'application/json' -Body $payload
$job = Wait-ForStatus -JobId $job.job_id -ExpectedStatus 'WAITING_EVENT'
$approval = @{ event_type = 'APPROVED'; approval_id = $job.approval_id } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$($job.job_id)/events" `
    -Headers @{ 'Event-Id' = "trace-approval-$runId" } `
    -ContentType 'application/json' -Body $approval | Out-Null
Wait-ForStatus -JobId $job.job_id -ExpectedStatus 'SUCCEEDED' | Out-Null

$trace = (docker compose logs worker --tail 200) | Select-String -SimpleMatch $job.job_id
if ($trace.Count -lt 3) { throw "Expected at least 3 correlated worker events, observed $($trace.Count)." }
Write-Host "Trace for job $($job.job_id):"
$trace | ForEach-Object { Write-Host $_.Line }
Write-Host 'Observability demo completed.'
