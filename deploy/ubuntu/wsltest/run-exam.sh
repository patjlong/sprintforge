#!/bin/bash
# As root: run the headless two-question exam as sfteam inside netns sfnet against the kiosk listener,
# then copy its log and frames to DEST (default: the laptop's sf-stage/wsltest-e2e). Audio is measured, never played.
# usage: run-exam.sh [DEST]
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT=/home/sfteam/e2e
DEST="${1:-/mnt/c/SprintForge/sf-stage/wsltest-e2e}"
mkdir -p "$OUT" && rm -f "$OUT"/*.jpg "$OUT"/rehearsal-log.txt
cp "$HERE/edge_rehearsal.py" "$OUT/" && chown -R sfteam: "$OUT"
ip netns exec sfnet runuser -u sfteam -- env -i HOME=/home/sfteam LANG=C.UTF-8 NO_PROXY=127.0.0.1,localhost \
  /home/sfteam/sprintforge/venvs/backend/bin/python -I "$OUT/edge_rehearsal.py" "$OUT" http://127.0.0.1:8444 2>&1 | tail -40
rc=${PIPESTATUS[0]}
mkdir -p "$DEST" && cp "$OUT"/*.jpg "$OUT"/rehearsal-log.txt "$DEST/" 2>/dev/null
echo "[exam exit=$rc]"
