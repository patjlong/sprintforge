#!/usr/bin/env bash
# UNTESTED on Linux. Stops only the processes start-linux.sh recorded, and only if their command
# line is still inside this folder. Session files are kept.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIDS="$ROOT/runtime/active-session.pids"
[ -f "$PIDS" ] || { echo "No running SprintForge session found."; exit 0; }
if [ "${1:-}" != "--skip-finalize" ]; then
  # Writes the brainstorm console's summary files into the session folder (uses the local model).
  curl -fsS -m 180 -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:38100/session/finalize >/dev/null 2>&1 \
    || echo "Finalize request failed; the session files are still there."
fi
while read -r name pid; do
  [ -n "${pid:-}" ] || continue
  if [ -r "/proc/$pid/cmdline" ] && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -qF "$ROOT"; then
    kill "$pid" 2>/dev/null || true
  elif [ -r "/proc/$pid/cmdline" ]; then
    echo "Refused to stop PID $pid ($name): its command line is not inside $ROOT."
  fi
done < "$PIDS"
rm -f "$PIDS" "$ROOT/runtime/active-session.env"
echo "SprintForge stopped."
