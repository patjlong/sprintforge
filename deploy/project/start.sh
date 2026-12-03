#!/bin/sh
# SprintForge: bring the whole station up on the team port range 8600-8699 (CIS 484 class server).
# Graders run exactly ./start.sh from ~/project. Safe to run again: an already running station is kept.
# Output goes to this terminal and to logs/run.txt next to this script. No professor password is printed at all:
# a professor opens <address>/?mode=live, picks Professor and signs in with a professor account (README.md,
# docs/professor-accounts.md; sprintforge start prints a line while the public Duke test account is on). The team
# (operator) can still sign in with a one-time ticket (sprintforge prof-ticket, pasted at <address>/prof/ticket within
# 60 s, or Pat's 'SprintForge Professor (Room 2011)' shortcut, docs/launcher.md). A start from stopped signs every
# earlier professor browser out.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
sf_home=${SF_HOME:-"$HOME/sprintforge"}
logs="$here/logs"
log="$logs/run.txt"

# The command sfsetup installs (deploy/ubuntu/sfsetup/install.py install_command), else the wrapper it points to.
sf="$HOME/.local/bin/sprintforge"
if [ ! -x "$sf" ]; then
  sf="$sf_home/bin/sfctl"
fi
if [ ! -x "$sf" ]; then
  echo "SprintForge is not installed for this account: neither ~/.local/bin/sprintforge nor $sf_home/bin/sfctl exists." >&2
  echo "See README.md, section 'If start.sh fails'." >&2
  exit 2
fi

mkdir -p "$logs"
if [ -f "$log" ]; then
  mv -f "$log" "$logs/run.prev.txt"
fi
{
  echo "SprintForge start.sh $(date '+%Y-%m-%d %H:%M:%S %z') on $(hostname) as $(id -un)"
  echo "command: $sf start"
} >"$log"

if command -v nvidia-smi >/dev/null 2>&1; then
  echo "GPU before start (shared by every team):" | tee -a "$log"
  nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader 2>&1 | tee -a "$log" || true
fi

echo "Starting SprintForge. The first start can take a few minutes while the models load." | tee -a "$log"
status_file="$logs/.start-status"
rm -f "$status_file"
{
  rc=0
  "$sf" start 2>&1 || rc=$?
  echo "$rc" >"$status_file"
} | tee -a "$log"
rc=$(cat "$status_file" 2>/dev/null || echo 1)
rm -f "$status_file"

if [ "$rc" -ne 0 ]; then
  {
    echo ""
    echo "FAILED: sprintforge start exited $rc. The full output is in $log."
    echo "Check: $sf status   and   $sf logs edge   (or gateway, backend)."
  } | tee -a "$log" >&2
  exit "$rc"
fi

# sprintforge start also exits 0 when it could bring the station up for this box only (LAN TLS did not verify, or
# there is no LAN, so air-gapped mode). It then prints no 'student URL:' line, and laptops cannot reach the station.
# For graders that is a failed start, so say so and exit 3. The address shown below is the one sprintforge printed,
# so it names the station's real IP and port.
student=$(sed -n 's/^student URL: *//p' "$log" | tail -n 1)
if [ -z "$student" ]; then
  reason=$(grep '^WARN: LAN TLS' "$log" | tail -n 1 || true)
  if [ -z "$reason" ]; then
    reason="no LAN address (air-gapped mode). Check the network and SF_LAN_IP in $sf_home/env."
  fi
  {
    echo ""
    echo "FAILED: SprintForge started for this box only. No student address was printed, so laptops on the lab"
    echo "Wi-Fi cannot reach it."
    echo "Reason: $reason"
    echo "Fix: $sf fix   then run ./start.sh again. ./stop.sh stops the on-box-only station."
    echo "The full output is in $log."
  } | tee -a "$log" >&2
  exit 3
fi

# the web address without the page part, for the professor's chooser page and the one-time sign-in form
base=$(printf '%s\n' "$student" | sed 's#^\(https://[^/]*\).*#\1#')

{
  echo ""
  echo "SprintForge is running."
  echo "  Student view (open on a laptop on the lab Wi-Fi):  $student"
  echo "  Professor view (open on a laptop on the lab Wi-Fi):  $base/?mode=live"
  echo "                  pick Professor, then sign in with a professor account (see README.md)."
  echo "  Team (operator) sign-in: run  $sf prof-ticket  here, then within 60 s open $base/prof/ticket"
  echo "                  on the laptop and paste the line it printed (one-time; nothing to bookmark)."
  echo "  Students: accept the one certificate warning, then allow the microphone."
  echo "  Keep this login open while exams run. When done:  ./stop.sh"
} | tee -a "$log"
