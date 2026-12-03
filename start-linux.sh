#!/usr/bin/env bash
# UNTESTED on Linux. Starts the same four processes as Start-SprintForge.ps1, from this folder.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME="$ROOT/runtime"
PIDS="$RUNTIME/active-session.pids"
SESSIONS="${SPRINTFORGE_SESSIONS:-$ROOT/sessions}"
GATEWAY_PY="$ROOT/gateway-venv/bin/python"
BACKEND_PY="$ROOT/upstream/.venv/bin/python"
VITE="$ROOT/upstream/web/node_modules/vite/bin/vite.js"

port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
wait_http() { # url seconds
  for _ in $(seq 1 $(( $2 * 2 ))); do curl -fsS -o /dev/null "$1" 2>/dev/null && return 0; sleep 0.5; done
  echo "Service did not become ready: $1 (logs in $SESSION_DIR)"; return 1
}

if [ -f "$PIDS" ]; then echo "A session looks active ($PIDS). Run: bash stop-linux.sh"; exit 1; fi
for p in 38100 38110 38111; do if port_busy "$p"; then echo "Port $p is already in use. Nothing was stopped."; exit 1; fi; done
[ -x "$GATEWAY_PY" ] && [ -x "$BACKEND_PY" ] && [ -f "$VITE" ] || { echo "Setup is incomplete. Run: bash setup-linux.sh"; exit 1; }
curl -fsS -o /dev/null http://127.0.0.1:11434/api/version || echo "WARNING: Ollama is not answering on 127.0.0.1:11434. Start it with: ollama serve"

RETRIEVAL="$("$GATEWAY_PY" -c "import json; c=json.load(open('$ROOT/config/sources.json')); r=c.get('retrieval',{}); print(int(bool(r.get('enabled')) and bool(r.get('laptop_agent',{}).get('enabled'))))")"
DEFAULT_AVATAR="$(sed -n 's/^[[:space:]]*avatar_id:[[:space:]]*\([^[:space:]]*\).*/\1/p' "$ROOT/upstream/config/config_poc.yaml" | head -n1)"
BACKEND=0
[ -f "$ROOT/upstream/models/wav2lip.pth" ] && [ -f "$ROOT/upstream/data/avatars/$DEFAULT_AVATAR/coords.pkl" ] && BACKEND=1

mkdir -p "$RUNTIME" "$SESSIONS"
SESSION_DIR="$SESSIONS/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$SESSION_DIR"
: > "$PIDS"
echo "session_dir=$SESSION_DIR" > "$RUNTIME/active-session.env"

cd "$ROOT"
if [ "$RETRIEVAL" = 1 ]; then
  nohup "$BACKEND_PY" controller/retrieval_agent.py --config config/retrieval-local.json --state-dir runtime/retrieval --port 38120 \
    > "$SESSION_DIR/retrieval-agent.stdout.log" 2> "$SESSION_DIR/retrieval-agent.stderr.log" &
  echo "retrieval-agent $!" >> "$PIDS"
fi
nohup "$GATEWAY_PY" controller/gateway.py --session-dir "$SESSION_DIR" --port 38100 \
  > "$SESSION_DIR/gateway.stdout.log" 2> "$SESSION_DIR/gateway.stderr.log" &
echo "gateway $!" >> "$PIDS"
if [ "$BACKEND" = 1 ]; then
  (cd "$ROOT/upstream" && PYTHONUTF8=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 nohup "$BACKEND_PY" src/server/app.py --config config/config_poc.yaml \
    > "$SESSION_DIR/backend.stdout.log" 2> "$SESSION_DIR/backend.stderr.log" & echo "backend $!" >> "$PIDS")
else
  echo "WARNING: Wav2Lip weights or the default avatar ($DEFAULT_AVATAR) are missing, so the lip-sync backend is not started."
  echo "         Without it the avatar has no voice in the student view. The professor view still works."
fi
(cd "$ROOT/upstream/web" && CONFIG_FILE=config_poc.yaml nohup node "$VITE" --host 127.0.0.1 \
  > "$SESSION_DIR/frontend.stdout.log" 2> "$SESSION_DIR/frontend.stderr.log" & echo "frontend $!" >> "$PIDS")

ok=1
[ "$RETRIEVAL" = 1 ] && { wait_http http://127.0.0.1:38120/health 60 || ok=0; }
wait_http http://127.0.0.1:38100/health 60 || ok=0
[ "$BACKEND" = 1 ] && { wait_http http://127.0.0.1:38110/health 300 || ok=0; }
wait_http http://127.0.0.1:38111 60 || ok=0
if [ "$ok" = 0 ]; then bash "$ROOT/stop-linux.sh" --skip-finalize; exit 1; fi
PAGE=student; [ "$BACKEND" = 1 ] || PAGE=professor
echo "SprintForge started: http://127.0.0.1:38111/#/$PAGE"
echo "Session logs: $SESSION_DIR"
command -v xdg-open >/dev/null 2>&1 && xdg-open "http://127.0.0.1:38111/#/$PAGE" >/dev/null 2>&1 || true
