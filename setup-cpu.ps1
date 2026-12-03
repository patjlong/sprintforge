# One-time CPU profile setup. No talking-head backend or CUDA downloads.
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
Push-Location $Root
try {
    if (-not (Test-Path 'gateway-venv\Scripts\python.exe')) {
        uv venv --python 3.12 gateway-venv
        if ($LASTEXITCODE -ne 0) { throw 'Python environment setup failed.' }
    }
    uv pip install --python gateway-venv\Scripts\python.exe -r controller\requirements-cpu.txt
    if ($LASTEXITCODE -ne 0) { throw 'Gateway package installation failed.' }
    & .\gateway-venv\Scripts\python.exe -m piper.download_voices --download-dir models\piper en_US-lessac-medium
    if ($LASTEXITCODE -ne 0) { throw 'Piper voice download failed.' }
    & .\gateway-venv\Scripts\python.exe -c "from faster_whisper import download_model; print(download_model('base.en'))"
    if ($LASTEXITCODE -ne 0) { throw 'Whisper download failed.' }
    ollama pull llama3.2
    if ($LASTEXITCODE -ne 0) { throw 'Ollama model download failed.' }
    Push-Location upstream\web
    try {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw 'Frontend installation failed.' }
    } finally { Pop-Location }
    Write-Host 'CPU setup complete. Start with .\Start-SprintForge.ps1 -Lite'
} finally { Pop-Location }
