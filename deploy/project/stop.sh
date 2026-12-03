#!/bin/sh
# SprintForge: take the whole station down and free its share of the GPU (CIS 484 class server).
# Graders run exactly ./stop.sh from ~/project. Safe to run when SprintForge is already stopped.
# Output goes to this terminal and is appended to logs/run.txt next to this script.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
sf_home=${SF_HOME:-"$HOME/sprintforge"}
logs="$here/logs"
log="$logs/run.txt"

sf="$HOME/.local/bin/sprintforge"
if [ ! -x "$sf" ]; then
  sf="$sf_home/bin/sfctl"
fi
if [ ! -x "$sf" ]; then
  echo "SprintForge is not installed for this account: nothing to stop." >&2
  exit 0
fi

mkdir -p "$logs"
echo "SprintForge stop.sh $(date '+%Y-%m-%d %H:%M:%S %z')" >>"$log"
status_file="$logs/.stop-status"
rm -f "$status_file"
{
  rc=0
  "$sf" stop 2>&1 || rc=$?
  echo "$rc" >"$status_file"
} | tee -a "$log"
rc=$(cat "$status_file" 2>/dev/null || echo 1)
rm -f "$status_file"

if [ "$rc" -ne 0 ]; then
  echo "FAILED: sprintforge stop exited $rc. Check: $sf status" | tee -a "$log" >&2
  exit "$rc"
fi
echo "SprintForge is stopped." | tee -a "$log"
