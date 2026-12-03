# The execution policy override in Team-Setup.cmd applies only to its child process.
# No permanent policy change or administrator terminal is required.
$ErrorActionPreference = 'Stop'
$Helper = Join-Path $PSScriptRoot 'tools\team.py'
$PythonCommand = $null
$PythonPrefix = @()
foreach ($Candidate in @(
    @{ Command = (Join-Path $PSScriptRoot '.venv-team\Scripts\python.exe'); Prefix = @() },
    @{ Command = 'py'; Prefix = @('-3.12') },
    @{ Command = 'py'; Prefix = @('-3') },
    @{ Command = 'python'; Prefix = @() },
    @{ Command = 'python3'; Prefix = @() }
)) {
    if (Get-Command $Candidate.Command -ErrorAction SilentlyContinue) {
        try {
            $Prefix = $Candidate.Prefix
            & $Candidate.Command @Prefix -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>$null
            if ($LASTEXITCODE -eq 0) {
                $PythonCommand = $Candidate.Command
                $PythonPrefix = $Candidate.Prefix
                break
            }
        } catch { }
    }
}
if (-not $PythonCommand) {
    Write-Host 'Python 3.12 or newer is required. In PowerShell, run:'
    Write-Host '  winget install --exact --id Python.Python.3.12'
    Write-Host 'Then reopen this launcher. Alternatively install Python from https://www.python.org/downloads/windows/'
    exit 2
}
Push-Location -LiteralPath $PSScriptRoot
try {
    & $PythonCommand @PythonPrefix $Helper @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
