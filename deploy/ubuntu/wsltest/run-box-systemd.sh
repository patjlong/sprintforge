#!/bin/bash
# The box profile under systemd --user, in the WSL sandbox (added 2026-10-15). Run every step as root.
# sfteam's user manager is moved into netns sfnet with a drop-in, so every SprintForge unit it starts binds its
# ports (8443, 8444, 38100, 38110, 11535) inside the namespace and WSL never relays them to Windows. The drop-in
# fails closed: without /run/netns/sfnet the user manager does not start at all.
#
# usage (as root):
#   run-box-systemd.sh prep                 netns + user (prep-root.sh), the drop-in, linger, start the user manager,
#                                           and prove the manager is in sfnet (it stops here if it is not)
#   run-box-systemd.sh install LOG [args]   setup.sh --profile box --no-driver --yes [args] as sfteam inside sfnet
#                                           (SF_TEST_SRC=C:/...: the built image instead of the stick D:)
#   run-box-systemd.sh resume LOG [args]    ~/sprintforge/tools/sfsetup resume --no-ui [args] as sfteam inside sfnet
#   run-box-systemd.sh iso                  isolation check: no 8443/8444/38100/38110/11535 listener in the WSL
#                                           root namespace, and the listeners inside sfnet
#   run-box-systemd.sh sfctl ARGS...        ~/sprintforge/bin/sfctl ARGS as sfteam inside sfnet (token lines masked)
#   run-box-systemd.sh units                the sf-* units, the manager's job queue and the GPU memory
#   run-box-systemd.sh crash UNIT           SIGKILL the main process of sf-UNIT.service, then show the unit's state
#                                           and the crash bundles in diag/pending
#   run-box-systemd.sh stop                 sfctl stop, GPU memory, stop the user manager and turn linger off
#                                           (the drop-in stays; it is harmless without linger)
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
USER_NAME=sfteam
NETNS=sfnet
PORTS_RE=':(8443|8444|38100|38110|11535)\b'

uid() { id -u "$USER_NAME"; }

mask() { sed -u -E 's/(token=)[A-Za-z0-9_-]+/\1<hidden>/g; s/(Professor: ).*/\1<hidden in this log>/'; }

as_team() {   # run a command as sfteam inside the netns, with the session variables of its user manager.
  # setsid: no controlling terminal, so sfctl start cannot write the professor URL to /dev/tty (it says where the
  # token file is instead), and nothing secret reaches this terminal or a log
  local u; u=$(uid)
  ip netns exec "$NETNS" setsid -w runuser -u "$USER_NAME" -- env -i \
    HOME="/home/$USER_NAME" USER="$USER_NAME" LOGNAME="$USER_NAME" SHELL=/bin/bash LANG=C.UTF-8 TERM=dumb \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    XDG_RUNTIME_DIR="/run/user/$u" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$u/bus" \
    "$@"
}

manager_pid() { systemctl show -p MainPID --value "user@$(uid).service"; }

in_netns() {  # is this pid in netns sfnet (and not in the root namespace)?
  local pid="$1"
  [ -n "$pid" ] && [ "$pid" != 0 ] || return 1
  [ "$(ip netns identify "$pid" 2>/dev/null)" = "$NETNS" ] || return 1
  [ "$(readlink /proc/"$pid"/ns/net)" != "$(readlink /proc/1/ns/net)" ]
}

cmd_prep() {
  # its last lines list the stick D: as sfteam; that check fails when D: is not mounted in WSL, which is fine
  # when installing from SF_TEST_SRC, so judge by the user and the namespace instead of its exit code
  bash "$HERE/prep-root.sh" || echo "(prep-root.sh exited non-zero: its stick check; the user and netns are checked next)"
  id "$USER_NAME" >/dev/null 2>&1 && ip netns list | grep -qw "$NETNS" || { echo "STOP: no user $USER_NAME or netns $NETNS"; exit 1; }
  local u; u=$(uid)
  # WSL only: nvidia-smi lives in /usr/lib/wsl/lib, outside systemd's fixed search path for ExecStartPre=nvidia-smi.
  # On the box the driver puts it in /usr/bin.
  if [ ! -e /usr/bin/nvidia-smi ] && [ ! -e /usr/local/bin/nvidia-smi ] && [ -x /usr/lib/wsl/lib/nvidia-smi ]; then
    ln -s /usr/lib/wsl/lib/nvidia-smi /usr/local/bin/nvidia-smi
    echo "linked /usr/local/bin/nvidia-smi -> /usr/lib/wsl/lib/nvidia-smi (WSL only)"
  fi
  mkdir -p "/etc/systemd/system/user@$u.service.d"
  printf '[Service]\nNetworkNamespacePath=/run/netns/%s\n' "$NETNS" >"/etc/systemd/system/user@$u.service.d/sfnet.conf"
  systemctl daemon-reload
  loginctl enable-linger "$USER_NAME"           # on the box, the server administrator grants this; here root plays him
  systemctl start "user@$u.service"
  for _ in $(seq 1 20); do
    [ -S "/run/user/$u/bus" ] || [ -S "/run/user/$u/systemd/private" ] && break
    sleep 0.5
  done
  local pid; pid=$(manager_pid)
  echo "user@$u.service: $(systemctl is-active "user@$u.service"), main pid $pid, netns '$(ip netns identify "$pid" 2>/dev/null)'"
  if ! in_netns "$pid"; then
    echo "STOP: sfteam's user manager is NOT inside netns $NETNS; stopping it. Do not run the box profile."
    systemctl stop "user@$u.service"
    loginctl disable-linger "$USER_NAME"
    exit 3
  fi
  as_team systemctl --user is-system-running || true
  echo "the user manager runs inside $NETNS"
}

cmd_install() {
  local log="$1"; shift
  local u; u=$(uid)
  in_netns "$(manager_pid)" || { echo "STOP: run prep first (the user manager is not inside $NETNS)"; exit 3; }
  local stick
  if [ -n "${SF_TEST_SRC:-}" ]; then
    stick=/mnt/sfimage
    mkdir -p "$stick"
    mountpoint -q "$stick" && umount "$stick"
    mount -t drvfs "$SF_TEST_SRC" "$stick" -o "uid=$u,gid=$(id -g "$USER_NAME"),umask=022,fmask=022" \
      || { echo "mount failed" >"$log"; exit 9; }
  else
    stick=/mnt/sfstick
    mkdir -p "$stick"
    mountpoint -q "$stick" || mount -t drvfs D: "$stick" -o "uid=$u,gid=$(id -g "$USER_NAME"),umask=022,fmask=022" \
      || { echo "mount failed" >"$log"; exit 9; }
  fi
  : >"$log"
  as_team bash "$stick/setup.sh" --profile box --no-driver --yes --no-ui "$@" </dev/null 2>&1 | mask >>"$log"
  echo "[setup exit=${PIPESTATUS[0]}]" >>"$log"
  tail -3 "$log"
}

cmd_resume() {
  local log="$1"; shift
  in_netns "$(manager_pid)" || { echo "STOP: run prep first (the user manager is not inside $NETNS)"; exit 3; }
  : >"$log"
  as_team "/home/$USER_NAME/sprintforge/tools/sfsetup" resume --no-ui "$@" </dev/null 2>&1 | mask >>"$log"
  echo "[resume exit=${PIPESTATUS[0]}]" >>"$log"
  tail -3 "$log"
}

cmd_iso() {
  echo "--- WSL root namespace listeners on our ports (expect none):"
  ss -ltnH | grep -E "$PORTS_RE" || echo "  none"
  echo "--- inside $NETNS:"
  ip netns exec "$NETNS" ss -ltnH | grep -E "$PORTS_RE" || echo "  none"
}

cmd_units() {
  as_team systemctl --user list-units --all --no-legend --plain 'sf-*' sprintforge.target
  as_team systemctl --user list-jobs --no-legend
  nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
}

cmd_sfctl() {
  as_team "/home/$USER_NAME/sprintforge/bin/sfctl" "$@" </dev/null 2>&1 | mask
  return "${PIPESTATUS[0]}"
}

cmd_crash() {
  local unit="sf-${1#sf-}"; unit="${unit%.service}"
  local pid; pid=$(as_team systemctl --user show -p MainPID --value "$unit.service")
  echo "SIGKILL to $unit main pid $pid"
  [ -n "$pid" ] && [ "$pid" != 0 ] && kill -KILL "$pid"
  sleep "${CRASH_WAIT_S:-20}"
  as_team systemctl --user show -p ActiveState,SubState,Result,NRestarts "$unit.service"
  as_team systemctl --user list-units --all --no-legend --plain 'sf-diag@*'
  ls -1 "/home/$USER_NAME/sprintforge/diag/pending/" 2>/dev/null | tail -5
}

cmd_stop() {
  local u; u=$(uid)
  if [ "$(systemctl is-active "user@$u.service")" = active ]; then
    cmd_sfctl stop
  fi
  nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
  systemctl stop "user@$u.service"
  loginctl disable-linger "$USER_NAME"
  echo "user@$u.service: $(systemctl is-active "user@$u.service"); linger off; drop-in kept"
}

case "${1:-}" in
  prep) cmd_prep ;;
  install) shift; cmd_install "$@" ;;
  resume) shift; cmd_resume "$@" ;;
  iso) cmd_iso ;;
  sfctl) shift; cmd_sfctl "$@" ;;
  units) cmd_units ;;
  crash) shift; cmd_crash "$@" ;;
  stop) cmd_stop ;;
  *) sed -n '2,23p' "$0"; exit 2 ;;
esac
