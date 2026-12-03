#!/usr/bin/env bash
# UNTESTED. Written for Ubuntu 22.04 with an NVIDIA GPU, but nobody has run it yet.
# The Windows script (setup-windows.ps1) is the tested path. If something here fails,
# fix it and tell the team what you changed.
#
# Usage, from this folder:
#   bash setup-linux.sh
#   bash setup-linux.sh --wav2lip ~/Downloads/wav2lip256.pth --sample-avatar ~/Downloads/wav2lip256_avatar1.tar.gz
# Options: --skip-npm  --skip-models  --with-retrieval  --with-whisper-fallback
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UPSTREAM="$ROOT/upstream"
WAV2LIP=""
SAMPLE_AVATAR=""
SKIP_NPM=0
SKIP_MODELS=0
WITH_RETRIEVAL=0
WITH_WHISPER_FALLBACK=0
while [ $# -gt 0 ]; do
  case "$1" in
    --wav2lip) WAV2LIP="$2"; shift 2 ;;
    --sample-avatar) SAMPLE_AVATAR="$2"; shift 2 ;;
    --skip-npm) SKIP_NPM=1; shift ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    --with-retrieval) WITH_RETRIEVAL=1; shift ;;
    --with-whisper-fallback) WITH_WHISPER_FALLBACK=1; shift ;;
    *) echo "Unknown option: $1"; exit 2 ;;
  esac
done

KOKORO_BASE="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
KOKORO_ONNX_SHA="6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"
KOKORO_VOICES_SHA="bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
WAV2LIP_SHA="b22d7ac86295df667644b17254dc71250c2600b89e20403e90e58812450bc173"
SAMPLE_AVATAR_SHA="8e8c82bf973b91db799ed8b557d1b869438e094bcd1b0cf0bd72b208d5329369"
S3FD_URL="https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth"

step() { printf '\n== %s\n' "$1"; }
warn() { printf 'WARNING: %s\n' "$1" >&2; }
need() { command -v "$1" >/dev/null 2>&1 || { echo "$1 was not found. $2"; exit 1; }; }
check_sha() { # file expected label
  local got; got="$(sha256sum "$1" | cut -d' ' -f1)"
  if [ "$got" = "$2" ]; then echo "$3 OK"; else warn "$3 has SHA256 $got, not the tested $2"; fi
}

step "Checking prerequisites"
need uv "Install uv: https://docs.astral.sh/uv/getting-started/installation/"
need node "Install Node.js 20 LTS or newer (for example from https://nodejs.org/ or NodeSource)."
need npm "npm comes with Node.js."
need curl "sudo apt install curl"
need tar "sudo apt install tar"
NODE_MAJOR="$(node --version | sed 's/^v//' | cut -d. -f1)"
[ "$NODE_MAJOR" -ge 18 ] || { echo "Node.js $(node --version) is too old. Install Node.js 20 or newer."; exit 1; }
if command -v nvidia-smi >/dev/null 2>&1; then
  echo "NVIDIA GPU: $(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader)"
else
  warn "nvidia-smi was not found. Lip-sync (and with it the voice in the student view) needs an NVIDIA GPU and driver."
fi
OLLAMA_FOUND=0
if command -v ollama >/dev/null 2>&1; then OLLAMA_FOUND=1; else warn "Ollama was not found. Install it from https://ollama.com/download/linux, then run: ollama pull llama3.2"; fi
# The backend's audio and video libraries may need these system packages on a fresh Ubuntu:
#   sudo apt install ffmpeg libsndfile1 libgl1 libglib2.0-0

step "Python environment for the lip-sync backend (upstream/.venv, Python 3.11)"
cd "$UPSTREAM"
[ -x .venv/bin/python ] || uv venv --python 3.11 .venv
uv sync --frozen
uv pip install --python .venv/bin/python -e ./src/avatars/wav2lip
uv pip install --python .venv/bin/python -r ../controller/requirements-extra.txt
BACKEND_PY="$UPSTREAM/.venv/bin/python"

step "Python environment for the gateway (gateway-venv, Python 3.12)"
cd "$ROOT"
[ -x gateway-venv/bin/python ] || uv venv --python 3.12 gateway-venv
uv pip install --python gateway-venv/bin/python -r controller/requirements-gateway.txt
GATEWAY_PY="$ROOT/gateway-venv/bin/python"

if [ "$SKIP_NPM" = 0 ]; then
  step "Web page dependencies (npm ci)"
  (cd "$UPSTREAM/web" && npm ci)
fi

if [ "$OLLAMA_FOUND" = 1 ]; then
  step "Ollama models"
  ollama pull llama3.2
  [ "$WITH_RETRIEVAL" = 1 ] && ollama pull nomic-embed-text
fi

if [ "$SKIP_MODELS" = 0 ]; then
  step "Kokoro voice (models/kokoro)"
  mkdir -p "$ROOT/models/kokoro"
  for name in kokoro-v1.0.int8.onnx voices-v1.0.bin; do
    [ -f "$ROOT/models/kokoro/$name" ] || curl -L --fail -o "$ROOT/models/kokoro/$name" "$KOKORO_BASE/$name"
  done
  check_sha "$ROOT/models/kokoro/kokoro-v1.0.int8.onnx" "$KOKORO_ONNX_SHA" "kokoro-v1.0.int8.onnx"
  check_sha "$ROOT/models/kokoro/voices-v1.0.bin" "$KOKORO_VOICES_SHA" "voices-v1.0.bin"

  step "faster-whisper base.en (Hugging Face cache)"
  "$GATEWAY_PY" -c "from faster_whisper import download_model; print(download_model('base.en'))"

  step "S3FD face detector (torch hub cache)"
  "$BACKEND_PY" -c "import torch; torch.hub.load_state_dict_from_url('$S3FD_URL', map_location='cpu', check_hash=True); print('S3FD OK')"

  if [ "$WITH_WHISPER_FALLBACK" = 1 ]; then
    step "Backup speech recognition for the backend (openai/whisper-base)"
    "$BACKEND_PY" -c "from huggingface_hub import snapshot_download; print(snapshot_download('openai/whisper-base'))"
  fi
fi

step "Wav2Lip weights and default avatar"
if [ -n "$WAV2LIP" ]; then
  mkdir -p "$UPSTREAM/models"
  cp "$WAV2LIP" "$UPSTREAM/models/wav2lip.pth"
fi
if [ -f "$UPSTREAM/models/wav2lip.pth" ]; then
  check_sha "$UPSTREAM/models/wav2lip.pth" "$WAV2LIP_SHA" "upstream/models/wav2lip.pth"
else
  warn "No Wav2Lip weights yet. Download wav2lip256.pth yourself (README, section Models), then run: bash setup-linux.sh --skip-npm --skip-models --wav2lip <path>"
fi
if [ -n "$SAMPLE_AVATAR" ]; then
  check_sha "$SAMPLE_AVATAR" "$SAMPLE_AVATAR_SHA" "sample avatar archive"
  mkdir -p "$UPSTREAM/data/avatars"
  tar -xzf "$SAMPLE_AVATAR" -C "$UPSTREAM/data/avatars"
fi
DEFAULT_AVATAR="$(sed -n 's/^[[:space:]]*avatar_id:[[:space:]]*\([^[:space:]]*\).*/\1/p' "$UPSTREAM/config/config_poc.yaml" | head -n1)"
if [ -f "$UPSTREAM/data/avatars/$DEFAULT_AVATAR/coords.pkl" ]; then echo "Default avatar $DEFAULT_AVATAR OK"
else warn "Default avatar upstream/data/avatars/$DEFAULT_AVATAR is missing. Pass --sample-avatar, or build one (README)."; fi

step "Checking the result"
"$GATEWAY_PY" "$ROOT/doctor.py" || true
echo
echo "Setup finished. Start with: bash start-linux.sh    Stop with: bash stop-linux.sh"
