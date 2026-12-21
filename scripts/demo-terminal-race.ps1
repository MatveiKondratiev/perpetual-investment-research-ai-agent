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
    param([string]$JobId, [string[]]$Expected)
    $until = (Get-Date).AddSeconds($WaitSeconds)
    do {
        $job = Get-JobStatus -JobId $JobId
        if ($job.status -in $Expected) { return $job }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $until)
    throw "Job $JobId did not reach [$($Expected -join ', ')]. Current status: $($job.status)"
}

docker compose --env-file .env up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose did not start the terminal-race test stand.' }
for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
    try {
        Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
        break
    }
    catch {
        if ($attempt -eq $WaitSeconds) { throw 'API did not become healthy before the terminal-race test.' }
        Start-Sleep -Seconds 1
    }
}

$payload = @{
    tenant_id = 'race-demo'
    company_name = 'Terminal race demo'
    research_question = $researchQuestion
    deadline_at = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
    priority = 10
} | ConvertTo-Json
$job = Invoke-RestMethod -Method Post -Uri "$ApiBaseUrl/jobs" `
    -Headers @{ 'Idempotency-Key' = "terminal-race-$runId" } `
    -ContentType 'application/json' -Body $payload
$job = Wait-ForStatus -JobId $job.job_id -Expected 'WAITING_EVENT'

$raceRequest = {
    param($Uri, $EventId, $Body)
    try {
        Invoke-RestMethod -Method Post -Uri $Uri -Headers @{ 'Event-Id' = $EventId } `
            -ContentType 'application/json' -Body $Body | ConvertTo-Json -Compress
    }
    catch {
        $_.Exception.Message
    }
}
$eventUri = "$ApiBaseUrl/jobs/$($job.job_id)/events"
$approvalBody = @{ event_type = 'APPROVED'; approval_id = $job.approval_id } | ConvertTo-Json
$cancelBody = @{ event_type = 'CANCEL_REQUESTED' } | ConvertTo-Json
$approvalCall = Start-Job -ScriptBlock $raceRequest -ArgumentList $eventUri, "race-approval-$runId", $approvalBody
$cancelCall = Start-Job -ScriptBlock $raceRequest -ArgumentList $eventUri, "race-cancel-$runId", $cancelBody
Wait-Job $approvalCall, $cancelCall | Out-Null
Receive-Job $approvalCall, $cancelCall | Out-Null
Remove-Job $approvalCall, $cancelCall

$terminal = Wait-ForStatus -JobId $job.job_id -Expected @('SUCCEEDED', 'CANCELLED')
Start-Sleep -Seconds 1
$stable = Get-JobStatus -JobId $job.job_id
if ($stable.status -ne $terminal.status) { throw 'Terminal state changed after the race.' }
Write-Host "Terminal race: $($terminal.status) remained stable"
