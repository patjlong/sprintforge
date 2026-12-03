# Starts the SprintForge prototype from this folder: gateway (38100), lip-sync backend (38110),
# web page (38111) and, when switched on in config/sources.json, the retrieval agent (38120).
# Nothing is installed or changed outside this folder. Stop everything with .\Stop-SprintForge.ps1
# -Open chooser|student|professor picks the page to open (docs/launcher.md). Without it the old choice stands:
# Student when the voice works, else Professor. When this folder's SprintForge already runs, the script does not
# start a second copy: it opens the chosen page (or the chooser) and exits 0, so a shortcut can be clicked twice.
# This laptop copy has no professor sign-in: it is a single-user development copy.
param([switch]$NoBrowser, [switch]$Lite, [ValidateSet('', 'chooser', 'student', 'professor')][string]$Open = '')
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Runtime = Join-Path $Root 'runtime'
$Active = Join-Path $Runtime 'active-session.json'
$SessionsRoot = if ($env:SPRINTFORGE_SESSIONS) { $env:SPRINTFORGE_SESSIONS } else { Join-Path $Root 'sessions' }
$GatewayPort = 38100
$BackendPort = 38110
$FrontendPort = 38111
$RetrievalPort = 38120

function Assert-PortFree([int]$Port) {
    $connections = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($connections) { throw "Port $Port is already in use. Nothing was stopped or replaced. Run .\Stop-SprintForge.ps1 or free the port." }
}

function Get-PageUrl([string]$Page) {
    $base = "http://127.0.0.1:$FrontendPort/?mode=live"
    if ($Page -and $Page -ne 'chooser') { return "$base#/$Page" }
    return $base
}

if (Test-Path $Active) {
    $existing = Get-Content $Active -Raw | ConvertFrom-Json
    $live = @($existing.processes | Where-Object { Get-Process -Id $_.pid -ErrorAction SilentlyContinue })
    if ($live.Count -gt 0) {
        $frontendUp = $false
        try { Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$FrontendPort" -TimeoutSec 3 | Out-Null; $frontendUp = $true } catch {}
        if (-not $frontendUp) { throw 'A SprintForge session is already running but its web page is not answering. Run .\Stop-SprintForge.ps1 first.' }
        $url = Get-PageUrl $(if ($Open) { $Open } else { 'chooser' })
        if (-not $NoBrowser) { Start-Process $url }
        Write-Host "SprintForge is already running here. Opened: $url"
        exit 0
    }
    Remove-Item -LiteralPath $Active -Force
}
$sourcesPath = Join-Path $Root $(if ($Lite) { 'config\sources-cpu.json' } else { 'config\sources.json' })
$sourcesConfig = Get-Content $sourcesPath -Raw | ConvertFrom-Json
if ($sourcesConfig.interview.audio_transport -eq 'browser') { $Lite = $true }
Assert-PortFree $GatewayPort
if (-not $Lite) { Assert-PortFree $BackendPort }
Assert-PortFree $FrontendPort
$agentEnabled = [bool]$sourcesConfig.retrieval.enabled -and [bool]$sourcesConfig.retrieval.laptop_agent.enabled
if ($agentEnabled) { Assert-PortFree $RetrievalPort }

# Ollama must answer on 11434. If it is installed but not running, start the app.
try { Invoke-RestMethod http://127.0.0.1:11434/api/version -TimeoutSec 2 | Out-Null }
catch {
    $ollamaApp = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
    if (Test-Path $ollamaApp) {
        Start-Process $ollamaApp -WindowStyle Hidden
        for ($i = 0; $i -lt 20; $i++) { Start-Sleep -Seconds 1; try { Invoke-RestMethod http://127.0.0.1:11434/api/version -TimeoutSec 2 | Out-Null; break } catch {} }
    } else {
        Write-Warning 'Ollama is not answering on 127.0.0.1:11434. Start Ollama, or the interviewer cannot decide or ask follow-ups.'
    }
}

$gatewayPython = Join-Path $Root 'gateway-venv\Scripts\python.exe'
$backendPython = Join-Path $Root 'upstream\.venv\Scripts\python.exe'
$vite = Join-Path $Root 'upstream\web\node_modules\vite\bin\vite.js'
if (-not (Test-Path $gatewayPython)) { throw 'gateway-venv is missing. Run .\setup-windows.ps1 first.' }
if ((-not $Lite -or $agentEnabled) -and -not (Test-Path $backendPython)) { throw 'upstream\.venv is missing. Run .\setup-windows.ps1 first.' }
if (-not (Test-Path $vite)) { throw 'The web dependencies are missing. Run .\setup-windows.ps1 first.' }
$node = (Get-Command node -ErrorAction Stop).Source

# The lip-sync backend needs the Wav2Lip weights and the default avatar named in config_poc.yaml.
$pocConfig = Join-Path $Root 'upstream\config\config_poc.yaml'
$defaultAvatar = ([regex]::Match((Get-Content $pocConfig -Raw), '(?m)^\s*avatar_id:\s*(\S+)')).Groups[1].Value
$weightsReady = Test-Path (Join-Path $Root 'upstream\models\wav2lip.pth')
$avatarReady = $defaultAvatar -and (Test-Path (Join-Path $Root "upstream\data\avatars\$defaultAvatar\coords.pkl"))
$backendReady = -not $Lite -and $weightsReady -and $avatarReady

New-Item -ItemType Directory -Force -Path $SessionsRoot, $Runtime | Out-Null
$sessionId = Get-Date -Format 'yyyyMMdd-HHmmss'
$sessionDir = Join-Path $SessionsRoot $sessionId
New-Item -ItemType Directory -Force -Path $sessionDir | Out-Null
$logs = @{}
foreach ($name in 'gateway','backend','frontend','retrieval-agent') {
    $logs["$name.out"] = Join-Path $sessionDir "$name.stdout.log"
    $logs["$name.err"] = Join-Path $sessionDir "$name.stderr.log"
}
$quotedSessionDir = '"' + $sessionDir + '"'

$processEntries = @()
$retrievalAgent = $null
if ($agentEnabled) {
    $agentConfig = '"' + (Join-Path $Root $sourcesConfig.retrieval.laptop_agent.config) + '"'
    $agentState = '"' + (Join-Path $Root $sourcesConfig.retrieval.laptop_agent.state_dir) + '"'
    $retrievalAgent = Start-Process -FilePath $backendPython -ArgumentList @(('"' + (Join-Path $Root 'controller\retrieval_agent.py') + '"'), '--config', $agentConfig, '--state-dir', $agentState, '--port', $RetrievalPort) -WorkingDirectory $Root -RedirectStandardOutput $logs['retrieval-agent.out'] -RedirectStandardError $logs['retrieval-agent.err'] -WindowStyle Hidden -PassThru
    $processEntries += [ordered]@{ name = 'retrieval-agent'; pid = $retrievalAgent.Id }
}

$previousTransport = $env:SPRINTFORGE_AUDIO_TRANSPORT
if ($Lite) { $env:SPRINTFORGE_AUDIO_TRANSPORT = 'browser' }
try {
    $gateway = Start-Process -FilePath $gatewayPython -ArgumentList @(('"' + (Join-Path $Root 'controller\gateway.py') + '"'), '--session-dir', $quotedSessionDir, '--config', ('"' + $sourcesPath + '"'), '--port', $GatewayPort) -WorkingDirectory $Root -RedirectStandardOutput $logs['gateway.out'] -RedirectStandardError $logs['gateway.err'] -WindowStyle Hidden -PassThru
} finally { $env:SPRINTFORGE_AUDIO_TRANSPORT = $previousTransport }
$processEntries += [ordered]@{ name = 'gateway'; pid = $gateway.Id }

$backend = $null
if ($backendReady) {
    $saved = @{ PYTHONUTF8 = $env:PYTHONUTF8; HF_HUB_OFFLINE = $env:HF_HUB_OFFLINE; TRANSFORMERS_OFFLINE = $env:TRANSFORMERS_OFFLINE }
    $env:PYTHONUTF8 = '1'
    # The backend's fallback Whisper loads from the local Hugging Face cache only.
    $env:HF_HUB_OFFLINE = '1'
    $env:TRANSFORMERS_OFFLINE = '1'
    try {
        $backend = Start-Process -FilePath $backendPython -ArgumentList @('src\server\app.py', '--config', 'config\config_poc.yaml') -WorkingDirectory (Join-Path $Root 'upstream') -RedirectStandardOutput $logs['backend.out'] -RedirectStandardError $logs['backend.err'] -WindowStyle Hidden -PassThru
    } finally {
        $env:PYTHONUTF8 = $saved.PYTHONUTF8; $env:HF_HUB_OFFLINE = $saved.HF_HUB_OFFLINE; $env:TRANSFORMERS_OFFLINE = $saved.TRANSFORMERS_OFFLINE
    }
    $processEntries += [ordered]@{ name = 'backend'; pid = $backend.Id }
} elseif (-not $Lite) {
    if (-not $weightsReady) { Write-Warning 'upstream\models\wav2lip.pth is missing, so the lip-sync backend is not started.' }
    if (-not $avatarReady) { Write-Warning "The default avatar upstream\data\avatars\$defaultAvatar is missing, so the lip-sync backend is not started." }
    Write-Warning 'Without the backend the avatar has no voice in the student view. The professor view still works. See README, section Models.'
}

$oldConfigFile = $env:CONFIG_FILE
$env:CONFIG_FILE = 'config_poc.yaml'
try { $frontend = Start-Process -FilePath $node -ArgumentList @(('"' + $vite + '"'), '--host', '127.0.0.1') -WorkingDirectory (Join-Path $Root 'upstream\web') -RedirectStandardOutput $logs['frontend.out'] -RedirectStandardError $logs['frontend.err'] -WindowStyle Hidden -PassThru } finally { $env:CONFIG_FILE = $oldConfigFile }
$processEntries += [ordered]@{ name = 'frontend'; pid = $frontend.Id }

$record = [ordered]@{
    session_id = $sessionId
    session_dir = $sessionDir
    root = $Root
    ports = [ordered]@{ gateway = $GatewayPort; backend = $(if ($backend) { $BackendPort } else { $null }); frontend = $FrontendPort; retrieval = $(if ($retrievalAgent) { $RetrievalPort } else { $null }) }
    processes = $processEntries
    started = (Get-Date).ToString('o')
    audio_saved = $true
    mode = $(if ($Lite) { 'lite' } elseif ($backend) { 'full' } else { 'no-lipsync-backend' })
}
$record | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 -Path $Active

function Wait-Http([string]$Url, [int]$Seconds = 60, [string]$Name = '') {
    # $Name: say every 15 s that this is still waiting, so a long first start does not look like a hang
    $started = Get-Date
    $nextNote = 15
    while (((Get-Date) - $started).TotalSeconds -lt $Seconds) {
        try { Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 3 | Out-Null; return }
        catch { Start-Sleep -Milliseconds 500 }
        $waited = [int]((Get-Date) - $started).TotalSeconds
        if ($Name -and $waited -ge $nextNote) {
            Write-Host "  still waiting for the $Name ($waited s of at most $Seconds s)"
            $nextNote += 15
        }
    }
    throw "Service did not become ready: $Url (logs in $sessionDir)"
}

try {
    if ($retrievalAgent) { Wait-Http "http://127.0.0.1:$RetrievalPort/health" 60 'retrieval agent' }
    Write-Host 'Waiting for the gateway ...'
    Wait-Http "http://127.0.0.1:$GatewayPort/health" 60 'gateway'
    # The backend loads torch and the avatar frames; the first start can take a few minutes.
    if ($backend) {
        Write-Host 'Waiting for the lip-sync backend to load (up to 5 minutes on the first start) ...'
        Wait-Http "http://127.0.0.1:$BackendPort/health" 300 'lip-sync backend'
    }
    Wait-Http "http://127.0.0.1:$FrontendPort" 60 'page'
} catch {
    & (Join-Path $Root 'Stop-SprintForge.ps1') -SkipFinalize
    throw
}
$page = if ($Open) { $Open } elseif ($Lite -or $backend) { 'student' } else { 'professor' }
if (-not $NoBrowser) { Start-Process (Get-PageUrl $page) }
Write-Host "SprintForge started: $(Get-PageUrl 'chooser') (chooser), add #/student or #/professor for one role"
Write-Host "Mode: $($record.mode)"
Write-Host "Session logs: $sessionDir"
Write-Host 'Submitted answer recordings are saved for playback. Stop with .\Stop-SprintForge.ps1'
Write-Host 'This laptop copy has no professor sign-in (single-user development). Do not let a student use this session.'
