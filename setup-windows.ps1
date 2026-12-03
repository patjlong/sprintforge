# One-time setup for the SprintForge prototype on Windows 10 or 11.
# Run from this folder in PowerShell:   .\setup-windows.ps1
# With the Wav2Lip files you downloaded yourself (see README, section Models):
#   .\setup-windows.ps1 -Wav2LipWeights C:\Downloads\wav2lip256.pth -SampleAvatar C:\Downloads\wav2lip256_avatar1.tar.gz
#
# What it does, all inside this folder unless noted:
#   1. Checks for uv, Node.js, an NVIDIA GPU and driver, and Ollama (it does not install them).
#   2. Creates upstream\.venv (Python 3.11, torch with CUDA 12.4) from upstream\uv.lock, and
#      gateway-venv (Python 3.12) for the voice and speech recognition.
#   3. Installs the web page dependencies (npm ci).
#   4. Pulls llama3.2 into Ollama (Ollama keeps models in its own folder).
#   5. Downloads Kokoro into models\kokoro, and faster-whisper base.en and the S3FD face detector
#      into your user cache folders.
#   6. Copies the Wav2Lip weights and the sample avatar into place if you pass their paths.
#   7. Runs doctor.py.
param(
    [string]$Wav2LipWeights = '',
    [string]$SampleAvatar = '',
    [switch]$SkipNpm,
    [switch]$SkipModels,
    [switch]$WithRetrieval,
    [switch]$WithWhisperFallback
)
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Upstream = Join-Path $Root 'upstream'

$KokoroBase = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0'
$KokoroFiles = [ordered]@{
    'kokoro-v1.0.int8.onnx' = '6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb'
    'voices-v1.0.bin'       = 'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'
}
$Wav2LipSha256 = 'b22d7ac86295df667644b17254dc71250c2600b89e20403e90e58812450bc173'
$SampleAvatarSha256 = '8e8c82bf973b91db799ed8b557d1b869438e094bcd1b0cf0bd72b208d5329369'
$S3fdUrl = 'https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth'

function Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Need([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) { throw "$Name was not found. $Hint" }
}
function Invoke-Checked([string]$What, [scriptblock]$Block) {
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

Step 'Checking prerequisites'
Need 'uv' 'Install uv from https://docs.astral.sh/uv/getting-started/installation/ and open a new PowerShell window.'
Need 'node' 'Install Node.js 20 LTS or newer from https://nodejs.org/ and open a new PowerShell window.'
Need 'npm' 'npm comes with Node.js. Reinstall Node.js.'
$nodeMajor = [int]((node --version).TrimStart('v').Split('.')[0])
if ($nodeMajor -lt 18) { throw "Node.js $((node --version)) is too old. Install Node.js 20 LTS or newer." }
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    $gpu = nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
    Write-Host "NVIDIA GPU: $gpu"
} else {
    Write-Warning 'nvidia-smi was not found. Lip-sync (and with it the voice in the student view) needs an NVIDIA GPU with a current driver. Setup continues; see README, section Hardware.'
}
$ollamaFound = [bool](Get-Command ollama -ErrorAction SilentlyContinue)
if (-not $ollamaFound) { Write-Warning 'Ollama was not found. Install it from https://ollama.com/download, then run this script again (or run: ollama pull llama3.2).' }

Step 'Python environment for the lip-sync backend (upstream\.venv, Python 3.11)'
Push-Location $Upstream
try {
    if (-not (Test-Path '.venv\Scripts\python.exe')) { Invoke-Checked 'uv venv' { uv venv --python 3.11 .venv } }
    # --frozen installs exactly what uv.lock pins (torch 2.5.0 built for CUDA 12.4). This is the big download.
    Invoke-Checked 'uv sync' { uv sync --frozen }
    Invoke-Checked 'Wav2Lip package install' { uv pip install --python .venv\Scripts\python.exe -e .\src\avatars\wav2lip }
    Invoke-Checked 'extra packages' { uv pip install --python .venv\Scripts\python.exe -r ..\controller\requirements-extra.txt }
} finally { Pop-Location }

Step 'Python environment for the gateway (gateway-venv, Python 3.12)'
Push-Location $Root
try {
    if (-not (Test-Path 'gateway-venv\Scripts\python.exe')) { Invoke-Checked 'uv venv' { uv venv --python 3.12 gateway-venv } }
    Invoke-Checked 'gateway packages' { uv pip install --python gateway-venv\Scripts\python.exe -r controller\requirements-gateway.txt }
} finally { Pop-Location }
$GatewayPython = Join-Path $Root 'gateway-venv\Scripts\python.exe'
$BackendPython = Join-Path $Upstream '.venv\Scripts\python.exe'

if (-not $SkipNpm) {
    Step 'Web page dependencies (npm ci)'
    Push-Location (Join-Path $Upstream 'web')
    try { Invoke-Checked 'npm ci' { npm ci } } finally { Pop-Location }
}

if ($ollamaFound) {
    Step 'Ollama models'
    Invoke-Checked 'ollama pull llama3.2' { ollama pull llama3.2 }
    if ($WithRetrieval) { Invoke-Checked 'ollama pull nomic-embed-text' { ollama pull nomic-embed-text } }
}

if (-not $SkipModels) {
    Step 'Kokoro voice (models\kokoro)'
    $kokoroDir = Join-Path $Root 'models\kokoro'
    New-Item -ItemType Directory -Force -Path $kokoroDir | Out-Null
    foreach ($name in $KokoroFiles.Keys) {
        $target = Join-Path $kokoroDir $name
        if (-not (Test-Path $target)) {
            Write-Host "Downloading $name"
            Invoke-WebRequest -UseBasicParsing -Uri "$KokoroBase/$name" -OutFile $target
        }
        $hash = (Get-FileHash $target -Algorithm SHA256).Hash.ToLower()
        if ($hash -ne $KokoroFiles[$name]) { Write-Warning "$name has SHA256 $hash, not the $($KokoroFiles[$name]) the prototype was tested with." }
        else { Write-Host "$name OK" }
    }

    Step 'faster-whisper base.en (Hugging Face cache, Systran/faster-whisper-base.en)'
    Invoke-Checked 'faster-whisper download' { & $GatewayPython -c "from faster_whisper import download_model; print(download_model('base.en'))" }

    Step 'S3FD face detector for building lip-sync avatars (torch hub cache)'
    Invoke-Checked 'S3FD download' { & $BackendPython -c "import torch; torch.hub.load_state_dict_from_url('$S3fdUrl', map_location='cpu', check_hash=True); print('S3FD OK')" }

    if ($WithWhisperFallback) {
        Step 'Backup speech recognition for the backend (openai/whisper-base)'
        Invoke-Checked 'whisper-base download' { & $BackendPython -c "from huggingface_hub import snapshot_download; print(snapshot_download('openai/whisper-base'))" }
    }
}

Step 'Wav2Lip weights and default avatar'
$weightsTarget = Join-Path $Upstream 'models\wav2lip.pth'
if ($Wav2LipWeights) {
    if (-not (Test-Path $Wav2LipWeights)) { throw "Not found: $Wav2LipWeights" }
    New-Item -ItemType Directory -Force -Path (Split-Path $weightsTarget) | Out-Null
    Copy-Item -LiteralPath $Wav2LipWeights -Destination $weightsTarget -Force
}
if (Test-Path $weightsTarget) {
    $hash = (Get-FileHash $weightsTarget -Algorithm SHA256).Hash.ToLower()
    if ($hash -eq $Wav2LipSha256) { Write-Host 'upstream\models\wav2lip.pth OK (matches the tested wav2lip256.pth)' }
    else { Write-Warning "upstream\models\wav2lip.pth has SHA256 $hash, not the tested $Wav2LipSha256." }
} else {
    Write-Warning 'No Wav2Lip weights yet. Download wav2lip256.pth yourself (README, section Models), then run: .\setup-windows.ps1 -SkipNpm -SkipModels -Wav2LipWeights <path>'
}
$avatarsDir = Join-Path $Upstream 'data\avatars'
if ($SampleAvatar) {
    if (-not (Test-Path $SampleAvatar)) { throw "Not found: $SampleAvatar" }
    $hash = (Get-FileHash $SampleAvatar -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $SampleAvatarSha256) { Write-Warning "The sample avatar archive has SHA256 $hash, not the tested $SampleAvatarSha256." }
    New-Item -ItemType Directory -Force -Path $avatarsDir | Out-Null
    Invoke-Checked 'tar' { tar -xzf $SampleAvatar -C $avatarsDir }
}
$defaultAvatar = ([regex]::Match((Get-Content (Join-Path $Upstream 'config\config_poc.yaml') -Raw), '(?m)^\s*avatar_id:\s*(\S+)')).Groups[1].Value
if (Test-Path (Join-Path $avatarsDir "$defaultAvatar\coords.pkl")) { Write-Host "Default avatar $defaultAvatar OK" }
else { Write-Warning "Default avatar upstream\data\avatars\$defaultAvatar is missing. Pass -SampleAvatar <path to wav2lip256_avatar1.tar.gz>, or build one (README, section Your own lip-sync avatar)." }

Step 'Checking the result'
& $GatewayPython (Join-Path $Root 'doctor.py')
Write-Host ''
Write-Host 'Setup finished. Start with .\Start-SprintForge.ps1 and stop with .\Stop-SprintForge.ps1'
