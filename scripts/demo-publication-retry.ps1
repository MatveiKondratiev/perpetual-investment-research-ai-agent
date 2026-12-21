param(
    [string]$ApiBaseUrl = 'http://localhost:8000',
    [int]$WaitSeconds = 30
)

$ErrorActionPreference = 'Stop'

# The registry stores the first publication but deliberately answers 503 once.
# The workflow Activity must retry, and the registry must reuse the same effect.
$env:REGISTRY_FAIL_AFTER_PERSIST_ONCE = '1'
docker compose --env-file .env up --build -d
if ($LASTEXITCODE -ne 0) {
    throw 'Docker Compose did not start the recovery test stand.'
}

for ($attempt = 1; $attempt -le $WaitSeconds; $attempt++) {
    try {
        Invoke-RestMethod -Method Get -Uri "$ApiBaseUrl/health" | Out-Null
        break
    }
    catch {
        if ($attempt -eq $WaitSeconds) {
            throw 'API did not become healthy before the recovery test.'
        }
        Start-Sleep -Seconds 1
    }
}

& "$PSScriptRoot\demo-lifecycle.ps1" -ApiBaseUrl $ApiBaseUrl -WaitSeconds $WaitSeconds

$registryLogs = (docker compose logs registry --tail 80) -join "`n"
if ($registryLogs -notmatch 'POST /publications.* 503') {
    throw 'The expected simulated lost acknowledgement (503) was not observed.'
}
if ($registryLogs -notmatch 'POST /publications.* 200') {
    throw 'The expected idempotent retry result (200) was not observed.'
}

Write-Host 'Recovery demo completed: publication was persisted once and the retry was accepted.'
