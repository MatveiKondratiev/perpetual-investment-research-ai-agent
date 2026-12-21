param(
    [string]$OutputDir = 'artifacts/admission',
    [int[]]$Seeds = @(101, 202, 303)
)

$ErrorActionPreference = 'Stop'
$env:PYTHONPATH = 'src'
& '.venv\Scripts\python.exe' -m investment_agent.experiments.admission_benchmark `
    --output-dir $OutputDir --seeds $Seeds

Write-Host "Admission experiment results saved to $OutputDir"
