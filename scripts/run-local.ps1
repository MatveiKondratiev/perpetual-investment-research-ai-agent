param(
    [switch]$Detach
)

$ErrorActionPreference = 'Stop'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker Desktop is not available. Start Docker Desktop, then run this script again.'
}

if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
    Write-Host 'Created .env from .env.example. Add Qwen settings only before BUILD-05.'
}

$composeArgs = @('compose', '--progress', 'quiet', '--env-file', '.env', 'up', '--build')
if ($Detach) {
    $composeArgs += '-d'
}

& docker @composeArgs
