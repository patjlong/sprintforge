# Stops the processes Start-SprintForge.ps1 started, and only those: each PID must still belong to a
# command line inside this folder. Session files are kept.
param([switch]$SkipFinalize)
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Active = Join-Path $Root 'runtime\active-session.json'
if (-not (Test-Path $Active)) { Write-Host 'No running SprintForge session found.'; exit 0 }
$record = Get-Content $Active -Raw | ConvertFrom-Json
if (-not $SkipFinalize) {
    # Writes the brainstorm console's summary files into the session folder (uses the local model).
    try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:38100/session/finalize' -Body '{}' -ContentType 'application/json' -TimeoutSec 180 | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 -Path (Join-Path $record.session_dir 'finalize-result.json') }
    catch { Write-Warning "Finalize request failed; the session files are still there: $($_.Exception.Message)" }
}
foreach ($entry in $record.processes) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($entry.pid)" -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    $command = [string]$process.CommandLine
    if ($command -notlike "*$Root*") { Write-Warning "Refused to stop PID $($entry.pid): its command line is not inside $Root."; continue }
    Stop-Process -Id $entry.pid -Force -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath $Active -Force -ErrorAction SilentlyContinue
Write-Host "SprintForge stopped. Session files kept at $($record.session_dir)."
