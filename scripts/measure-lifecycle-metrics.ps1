param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$Samples = 10,
    [int]$WaitSeconds = 35,
    [string]$OutputDir = 'results/lifecycle'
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
    param([string]$JobId, [string[]]$Expected, [string]$ExpectedPhase = '')
    $until = (Get-Date).AddSeconds($WaitSeconds)
    do {
        $job = Get-JobStatus -JobId $JobId
        if ($job.status -in $Expected -and (!$ExpectedPhase -or $job.phase -eq $ExpectedPhase)) {
            return $job
        }
        Start-Sleep -Milliseconds 200
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach [$($Expected -join ', ')]. Current: $($job.status) $($job.phase)"
}

function New-DemoJob {
    param([string]$Name)
    $payload = @{
        tenant_id = 'metrics-demo'
        company_name = "Metrics $Name"
        research_question = $researchQuestion
        deadline_at = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
        priority = 10
    } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
        -Headers @{ 'Idempotency-Key' = "metrics-$Name-$runId" } `
        -ContentType 'application/json' -Body $payload
}

function Percentile {
    param([double[]]$Values, [double]$Percent)
    $ordered = @($Values | Sort-Object)
    if ($ordered.Count -eq 0) { return 0 }
    $index = [math]::Min($ordered.Count - 1, [math]::Ceiling($ordered.Count * $Percent) - 1)
    return $ordered[$index]
}

try {
    $env:SIMULATED_DRAFT_DELAY_SECONDS = '0'
    docker compose --progress quiet --env-file .env up --build -d --force-recreate worker api registry
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the lifecycle metrics stand.' }
    for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
        try {
            Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
            break
        }
        catch {
            if ($attempt -eq $WaitSeconds) { throw 'API did not become healthy before metrics collection.' }
            Start-Sleep -Seconds 1
        }
    }

    for ($index = 1; $index -le $Samples; $index++) {
        $job = New-DemoJob -Name "approval-$index"
        $job = Wait-ForJob -JobId $job.job_id -Expected 'WAITING_EVENT'
        $body = @{ event_type = 'APPROVED'; approval_id = $job.approval_id } | ConvertTo-Json
        $timer = [Diagnostics.Stopwatch]::StartNew()
        Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$($job.job_id)/events" `
            -Headers @{ 'Event-Id' = "metrics-approval-$index-$runId" } `
            -ContentType 'application/json' -Body $body | Out-Null
        Wait-ForJob -JobId $job.job_id -Expected 'SUCCEEDED' | Out-Null
        $timer.Stop()
        $metricRows += [pscustomobject]@{ scenario = 'approval_to_succeeded'; sample = $index; latency_ms = $timer.ElapsedMilliseconds }
    }

    # Cancellation during a running step stops the route at the next Activity boundary.
    $env:SIMULATED_DRAFT_DELAY_SECONDS = '5'
    docker compose --progress quiet --env-file .env up --build -d --force-recreate worker | Out-Null
    $cancelled = New-DemoJob -Name 'cancel-running'
    Wait-ForJob -JobId $cancelled.job_id -Expected 'RUNNING' -ExpectedPhase 'GENERATE_DRAFT' | Out-Null
    $cancelBody = @{ event_type = 'CANCEL_REQUESTED' } | ConvertTo-Json
    $timer = [Diagnostics.Stopwatch]::StartNew()
    Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs/$($cancelled.job_id)/events" `
        -Headers @{ 'Event-Id' = "metrics-cancel-$runId" } `
        -ContentType 'application/json' -Body $cancelBody | Out-Null
    Wait-ForJob -JobId $cancelled.job_id -Expected 'CANCELLED' | Out-Null
    $timer.Stop()
    $metricRows += [pscustomobject]@{ scenario = 'cancel_running_to_cancelled'; sample = 1; latency_ms = $timer.ElapsedMilliseconds }

    New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
    $metricRows | Export-Csv -NoTypeInformation -Encoding utf8 (Join-Path $OutputDir 'event_latency.csv')
    $approvalValues = [double[]]($metricRows | Where-Object scenario -eq 'approval_to_succeeded' | ForEach-Object latency_ms)
    $p50 = [math]::Round((Percentile -Values $approvalValues -Percent 0.5))
    $p95 = [math]::Round((Percentile -Values $approvalValues -Percent 0.95))
    $cancelLatency = ($metricRows | Where-Object scenario -eq 'cancel_running_to_cancelled').latency_ms
    Write-Host "Approval latency: n=$Samples; p50=${p50}ms; p95=${p95}ms"
    Write-Host "Cancel during running step: ${cancelLatency}ms until CANCELLED"
    Write-Host 'Lifecycle metrics collection completed.'
}
finally {
    $env:SIMULATED_DRAFT_DELAY_SECONDS = '0'
    docker compose --progress quiet --env-file .env up --build -d --force-recreate worker | Out-Null
}
