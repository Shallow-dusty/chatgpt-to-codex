# Run from an extracted local bundle with an existing Python and Codex install.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Restore = Join-Path $Root 'skills\chatgpt-to-codex\scripts\restore.ps1'
Push-Location $Root
try {
    $Doctor = & $Restore doctor
    if ($LASTEXITCODE) { throw 'Runtime discovery failed' }
    $Runtime = $Doctor | ConvertFrom-Json
    if ($Runtime.skill -ne '0.3.1') { throw 'Wrong skill version' }
    Write-Output "Python $($Runtime.python), Codex $($Runtime.codex)"
    & $Restore probe
    if ($LASTEXITCODE) { throw 'Probe failed' }
    & $Runtime.python_executable -B -m unittest discover -s tests -v
    if ($LASTEXITCODE) { throw 'Tests failed' }
    & $Runtime.python_executable -B tests/batch_smoke.py $Restore
    if ($LASTEXITCODE) { throw 'Batch failed' }
} finally {
    Pop-Location
}
