#!/bin/bash
# Loopback-only rehearsal. Explicit local image only; never mounts or discovers a USB drive.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ "${1:-}" != --inside ]; then
  [ "$(id -u)" -eq 0 ] || { echo 'Run this isolated rehearsal as WSL root.'; exit 2; }
  exec unshare --net --fork bash "$0" --inside "$@"
fi
shift
ip link set lo up
[ "$(ip -o link show | wc -l)" -eq 1 ] || { echo 'Refusing a namespace with a non-loopback interface.'; exit 2; }
[ -z "$(ip route show default)" ] || { echo 'Refusing a namespace with a default route.'; exit 2; }
if [ "${1:-}" = --fixtures ]; then
  # Real setup.sh with tiny synthetic payloads. Model and media behavior is explicitly stubbed.
  exec python3 -B "$HERE/airgap_fixture.py"
fi
IMAGE="$(realpath "${1:?usage: run-airgap.sh LOCAL_IMAGE LOG}")"
LOG="${2:?usage: run-airgap.sh LOCAL_IMAGE LOG}"
case "$IMAGE/" in /mnt/d/*|/media/*|/run/media/*|/mnt/sfstick/*) echo 'Use an explicit local test image, never a removable drive.'; exit 2;; esac
[ -f "$IMAGE/setup.sh" ] && [ -f "$IMAGE/setup/manifest.json" ] || exit 2
TEAM="${SF_TEST_USER:-sfteam}"
[ "$(id -u "$TEAM")" -ne 0 ] || exit 2
WORK="$(mktemp -d /tmp/sf-airgap-XXXXXX)"
mkdir "$WORK/run"
chown -R "$TEAM" "$WORK"
team() { runuser -u "$TEAM" -- env -i HOME="/home/$TEAM" USER="$TEAM" LOGNAME="$TEAM" LANG=C.UTF-8 \
  PATH=/usr/local/bin:/usr/bin:/bin:/usr/lib/wsl/lib LD_LIBRARY_PATH=/usr/lib/wsl/lib \
  XDG_RUNTIME_DIR="$WORK/run" SF_HOME="$WORK/sprintforge" "$@"; }
finish() {
  if [ -x "$WORK/sprintforge/bin/sfctl" ]; then team "$WORK/sprintforge/bin/sfctl" stop || true; fi
  echo "Rehearsal files retained at $WORK"
}
trap finish EXIT
{
  team bash "$IMAGE/setup.sh" --sf-home "$WORK/sprintforge" --airgap --no-network --no-systemd \
    --profile laptop8g --no-driver --no-sudo --skip-upgrades --no-ui --yes --until install
  team "$WORK/sprintforge/bin/sfctl" start --no-arm &
  START_PID=$!
  team "$WORK/sprintforge/bin/sfctl" doctor --no-start --wait 600
  team "$WORK/sprintforge/bin/sfctl" selftest --json "$WORK/selftest.json"
  if ss -ltn | awk '{print $4}' | grep -Eq '(^|:)8443$'; then echo 'FAIL: unexpected LAN listener'; exit 1; fi
  echo 'PASS: real setup, doctor and self-test in a loopback-only namespace'
} 2>&1 | sed -u -E 's/(token=)[A-Za-z0-9_-]+/\1<hidden>/g' | tee "$LOG"
