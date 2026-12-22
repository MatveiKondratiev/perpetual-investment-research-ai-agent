param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 55,
    [string]$OutputDir = 'results/recovery'
)

$ErrorActionPreference = 'Stop'
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmssfff')
$metricRows = @()
$researchQuestion = 'What in the submitted materials confirms, weakens, or changes the company investment thesis?'

function Get-JobStatus {
    param([string]$JobId)
    Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/jobs/$JobId"
}

function Wait-ForJob {
    param(
        [string]$JobId,
        [string]$ExpectedStatus,
        [string]$ExpectedPhase = '',
        [int]$Timeout = $WaitSeconds
    )
    $until = (Get-Date).AddSeconds($Timeout)
    do {
        $job = Get-JobStatus -JobId $JobId
        if ($job.status -eq $ExpectedStatus -and (!$ExpectedPhase -or $job.phase -eq $ExpectedPhase)) {
            return $job
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach $ExpectedStatus $ExpectedPhase. Current: $($job.status) $($job.phase)"
}

function New-DemoJob {
    param([string]$Name)
    $payload = @{
        tenant_id = 'recovery-demo'
        company_name = "Recovery $Name"
        research_question = $researchQuestion
        deadline_at = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
        priority = 10
    } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
        -Headers @{ 'Idempotency-Key' = "worker-restart-$Name-$runId" } `
        -ContentType 'application/json' -Body $payload
}

function Approve-Job {
    param([string]$JobId, [string]$ApprovalId, [string]$Name)
    $payload = @{ event_type = 'APPROVED'; approval_id = $ApprovalId } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$JobId/events" `
        -Headers @{ 'Event-Id' = "recovery-$Name-$runId" } `
        -ContentType 'application/json' -Body $payload | Out-Null
}

function Start-WorkerWithDelay {
    param([int]$DelaySeconds)
    $env:SIMULATED_DRAFT_DELAY_SECONDS = "$DelaySeconds"
    docker compose --progress quiet --env-file .env up -d --force-recreate worker
    if ($LASTEXITCODE -ne 0) { throw 'Worker did not start.' }
}

try {
    # Case A: a human event arrives while the worker is down.
    Start-WorkerWithDelay -DelaySeconds 0
    docker compose --progress quiet --env-file .env up -d api registry temporal postgres
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the recovery test stand.' }
    for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
        try {
            Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
            break
        }
        catch {
            if ($attempt -eq $WaitSeconds) { throw 'API did not become healthy before the recovery test.' }
            Start-Sleep -Seconds 1
        }
    }

    $waiting = New-DemoJob -Name 'waiting'
    $waiting = Wait-ForJob -JobId $waiting.job_id -ExpectedStatus 'WAITING_EVENT'
    docker compose kill worker
    if ($LASTEXITCODE -ne 0) { throw 'Worker was not stopped.' }
    Approve-Job -JobId $waiting.job_id -ApprovalId $waiting.approval_id -Name 'waiting'
    $timer = [Diagnostics.Stopwatch]::StartNew()
    docker compose start worker
    if ($LASTEXITCODE -ne 0) { throw 'Worker was not restarted.' }
    Wait-ForJob -JobId $waiting.job_id -ExpectedStatus 'SUCCEEDED' | Out-Null
    $timer.Stop()
    $metricRows += [pscustomobject]@{
        scenario = 'restart_while_waiting_resume_ms'
        latency_ms = $timer.ElapsedMilliseconds
    }
    Write-Host 'Restart while waiting: approval survived and job SUCCEEDED'

    # Case B: the worker is killed during a deliberately slow draft Activity.
    Start-WorkerWithDelay -DelaySeconds 12
    $active = New-DemoJob -Name 'during-draft'
    Wait-ForJob -JobId $active.job_id -ExpectedStatus 'RUNNING' -ExpectedPhase 'GENERATE_DRAFT' | Out-Null
    docker compose kill worker
    if ($LASTEXITCODE -ne 0) { throw 'Worker was not killed during the draft step.' }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    docker compose start worker
    if ($LASTEXITCODE -ne 0) { throw 'Worker was not restarted after the draft interruption.' }
    $active = Wait-ForJob -JobId $active.job_id -ExpectedStatus 'WAITING_EVENT'
    $timer.Stop()
    $metricRows += [pscustomobject]@{
        scenario = 'restart_during_activity_resume_ms'
        latency_ms = $timer.ElapsedMilliseconds
    }
    Approve-Job -JobId $active.job_id -ApprovalId $active.approval_id -Name 'during-draft'
    Wait-ForJob -JobId $active.job_id -ExpectedStatus 'SUCCEEDED' | Out-Null
    Write-Host 'Restart during draft: Temporal retried the interrupted step and job SUCCEEDED'

    New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
    $metricRows | Export-Csv -NoTypeInformation -Encoding utf8 (Join-Path $OutputDir 'restart_latency.csv')
    Write-Host "Recovery metrics saved to $OutputDir\\restart_latency.csv"
    Write-Host 'Worker-restart recovery demo completed.'
}
finally {
    # Leave ordinary local runs without the artificial delay.
    $env:SIMULATED_DRAFT_DELAY_SECONDS = '0'
    docker compose --progress quiet --env-file .env up -d --force-recreate worker | Out-Null
}
