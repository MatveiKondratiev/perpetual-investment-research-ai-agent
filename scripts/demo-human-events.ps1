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
    param(
        [string]$JobId,
        [string[]]$Expected,
        [int]$Timeout = $WaitSeconds
    )
    $until = (Get-Date).AddSeconds($Timeout)
    do {
        $job = Get-JobStatus -JobId $JobId
        if ($job.status -in $Expected) {
            return $job
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach [$($Expected -join ', ')] within $Timeout seconds. Current status: $($job.status)"
}

function New-DemoJob {
    param(
        [string]$Name,
        [int]$DeadlineSeconds = 300
    )
    $deadline = (Get-Date).ToUniversalTime().AddSeconds($DeadlineSeconds).ToString('o')
    $payload = @{
        tenant_id = 'lifecycle-demo'
        company_name = "Lifecycle $Name"
        research_question = $researchQuestion
        deadline_at = $deadline
        priority = 10
    } | ConvertTo-Json
    $headers = @{ 'Idempotency-Key' = "human-event-$Name-$runId" }
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" -Headers $headers `
        -ContentType 'application/json' -Body $payload
}

function Send-Event {
    param(
        [string]$JobId,
        [string]$EventType,
        [string]$EventId,
        [string]$Comment = '',
        [string]$ApprovalId = ''
    )
    $payload = @{ event_type = $EventType }
    if ($Comment) { $payload.comment = $Comment }
    if ($ApprovalId) { $payload.approval_id = $ApprovalId }
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$JobId/events" `
        -Headers @{ 'Event-Id' = $EventId } -ContentType 'application/json' `
        -Body ($payload | ConvertTo-Json) | Out-Null
}

docker compose --env-file .env up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the lifecycle test stand.' }
for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
    try {
        Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
        break
    }
    catch {
        if ($attempt -eq $WaitSeconds) { throw 'API did not become healthy before the lifecycle test.' }
        Start-Sleep -Seconds 1
    }
}

# 1. Ordinary approval publishes the final card.
$approved = New-DemoJob -Name 'approval'
$approved = Wait-ForStatus -JobId $approved.job_id -Expected 'WAITING_EVENT'
$approvalEventId = "approval-$runId"
Send-Event -JobId $approved.job_id -EventType 'APPROVED' -EventId $approvalEventId -ApprovalId $approved.approval_id
Wait-ForStatus -JobId $approved.job_id -Expected 'SUCCEEDED' | Out-Null
Write-Host 'Approval: SUCCEEDED'

# 2. A duplicate revision event is ignored; the one revision produces version 2.
$revised = New-DemoJob -Name 'revision-reject'
Wait-ForStatus -JobId $revised.job_id -Expected 'WAITING_EVENT' | Out-Null
$firstDraft = Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$($revised.job_id)/draft"
$revisionEventId = "revision-$runId"
Send-Event -JobId $revised.job_id -EventType 'REVISION_REQUESTED' -EventId $revisionEventId `
    -Comment 'Clarify the main business driver.'
Send-Event -JobId $revised.job_id -EventType 'REVISION_REQUESTED' -EventId $revisionEventId `
    -Comment 'Clarify the main business driver.'
Wait-ForStatus -JobId $revised.job_id -Expected 'WAITING_EVENT' | Out-Null
$secondDraft = Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$($revised.job_id)/draft"
if ($secondDraft.version -le $firstDraft.version) { throw 'Revision did not create a newer draft version.' }
Send-Event -JobId $revised.job_id -EventType 'REJECTED' -EventId "reject-$runId"
Wait-ForStatus -JobId $revised.job_id -Expected 'REJECTED' | Out-Null
Write-Host 'Duplicate revision then reject: version 2 and REJECTED'

# 3. Cancellation wins before a late approval. The late event must not reopen the job.
$cancelled = New-DemoJob -Name 'cancel-late-approval'
Wait-ForStatus -JobId $cancelled.job_id -Expected 'WAITING_EVENT' | Out-Null
Send-Event -JobId $cancelled.job_id -EventType 'CANCEL_REQUESTED' -EventId "cancel-$runId"
Wait-ForStatus -JobId $cancelled.job_id -Expected 'CANCELLED' | Out-Null
Send-Event -JobId $cancelled.job_id -EventType 'APPROVED' -EventId "late-approval-$runId" `
    -ApprovalId "late-owner-$runId"
Start-Sleep -Seconds 1
$afterLateApproval = Get-JobStatus -JobId $cancelled.job_id
if ($afterLateApproval.status -ne 'CANCELLED') { throw 'Late approval changed a cancelled job.' }
Write-Host 'Cancel then late approval: CANCELLED remains terminal'

# 4. No decision before deadline.
$timedOut = New-DemoJob -Name 'deadline' -DeadlineSeconds 8
Wait-ForStatus -JobId $timedOut.job_id -Expected 'TIMED_OUT' -Timeout 20 | Out-Null
Write-Host 'No decision before deadline: TIMED_OUT'

Write-Host 'Human-event lifecycle demo completed.'
