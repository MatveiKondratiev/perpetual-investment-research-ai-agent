param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 30
)

$ErrorActionPreference = 'Stop'
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmssfff')
$researchQuestion = 'What in the submitted materials confirms, weakens, or changes the company investment thesis?'

function Get-JobStatus {
    param([string]$JobId)
    Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$JobId"
}

$deadline = (Get-Date).ToUniversalTime().AddMinutes(20).ToString('o')
$createHeaders = @{ 'Idempotency-Key' = "demo-hh-annual-$runId" }
$payload = @{
    tenant_id = 'demo-investor-a'
    company_name = 'HeadHunter'
    research_question = $researchQuestion
    deadline_at = $deadline
    priority = 10
} | ConvertTo-Json

$job = Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" -Headers $createHeaders `
    -ContentType 'application/json' -Body $payload
Write-Host "Created job: $($job.job_id)"

$until = (Get-Date).AddSeconds($WaitSeconds)
do {
    Start-Sleep -Seconds 1
    $job = Get-JobStatus -JobId $job.job_id
    Write-Host "Status: $($job.status); awaiting: $($job.awaiting)"
    if ($job.status -eq 'WAITING_EVENT' -and $job.awaiting -eq 'approval') {
        break
    }
} while ((Get-Date) -lt $until)

if ($job.status -ne 'WAITING_EVENT' -or $job.awaiting -ne 'approval') {
    throw "Workflow did not reach approval within $WaitSeconds seconds. Current status: $($job.status)"
}

$eventHeaders = @{ 'Event-Id' = "demo-hh-approval-$runId" }
$approval = @{ event_type = 'APPROVED'; approval_id = $job.approval_id } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$($job.job_id)/events" -Headers $eventHeaders `
    -ContentType 'application/json' -Body $approval | Out-Null

$until = (Get-Date).AddSeconds($WaitSeconds)
do {
    Start-Sleep -Seconds 1
    $job = Get-JobStatus -JobId $job.job_id
    Write-Host "Status after approval: $($job.status)"
    if ($job.status -in @('SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'REJECTED')) {
        break
    }
} while ((Get-Date) -lt $until)

if ($job.status -ne 'SUCCEEDED') {
    throw "Expected SUCCEEDED after approval. Actual status: $($job.status)"
}

Write-Host "Demo completed: workflow published one confirmed card."
