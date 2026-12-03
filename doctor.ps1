# Runs doctor.py with whichever Python is available. Read only.
$Root = $PSScriptRoot
$candidates = @((Join-Path $Root 'gateway-venv\Scripts\python.exe'), 'py', 'python', 'python3')
foreach ($candidate in $candidates) {
    if ((Test-Path $candidate) -or (Get-Command $candidate -ErrorAction SilentlyContinue)) {
        & $candidate (Join-Path $Root 'doctor.py') @args
        exit $LASTEXITCODE
    }
}
if (Get-Command uv -ErrorAction SilentlyContinue) { uv run --no-project --python 3.12 (Join-Path $Root 'doctor.py') @args; exit $LASTEXITCODE }
Write-Host 'No Python found. Install uv (https://docs.astral.sh/uv/) and run .\setup-windows.ps1'
exit 1
