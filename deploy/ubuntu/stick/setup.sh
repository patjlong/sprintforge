#!/usr/bin/env bash
# SprintForge box setup. Installs into the team profile (~/sprintforge) and launches.
# Usage, from a terminal on the box desktop after the stick is mounted (see START-HERE.txt). Ubuntu 26.04 mounts the
# stick under /run/media/$USER/SPRINTFORGE (older releases: /media/$USER/SPRINTFORGE); in Files, "Open in Terminal"
# inside the stick's window needs no path at all (bash setup.sh):
#   bash /run/media/$USER/SPRINTFORGE/setup.sh [--dry-run] [--yes] [--resume] [--profile box|laptop8g]
#        [--no-driver] [--no-sudo] [--no-systemd] [--kiosk] [--skip-upgrades] [--no-network] [--until PHASE]
#        [--ui | --no-ui]
#   bash /run/media/$USER/SPRINTFORGE/setup.sh --ui-preview [--ui-speed 2]    the setup page with a sample run;
#                                                                         installs nothing, changes nothing
#   bash /run/media/$USER/SPRINTFORGE/setup.sh --collect [--to DIR]           a diagnostic bundle for the laptop:
#        saved in ~/sprintforge/diag/pending, then copied to reports/diag on the stick with everything still
#        waiting there (and testers' feedback). Works even when the install is broken or half done.
#        "Save logs to USB" on the stick is the double-click for it.
# Run it as the team user, not root. Root steps that are already done are skipped and need no sudo.
# A missing one runs with sudo only if this user has it; otherwise setup prints the exact commands
# for the server administrator or IT and finishes everything else (status PENDING, not FAILED).
# With a desktop session, setup also opens the SprintForge Setup window (same steps, with progress bars; the browser
# only when that window cannot open); this terminal stays the plain log, and the plan can be answered in either place.
# A second run while one is already going exits 7 ("SprintForge Setup is already running in another window.").
# Afterwards (a reboot, a fix, or the box owner's root steps):  ~/sprintforge/tools/sfsetup resume
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# An interrupted teammate update can leave mixed installer files. Recovery is
# performed on the Windows teammate computer before any code on this stick runs.
if [ -e "$HERE/.team-update.json" ]; then
  echo "SprintForge USB update is incomplete. Do not install from this stick."
  echo "On the teammate computer run: python tools/team.py recover --stick <USB> --confirm-stick <USB>"
  exit 1
fi

# Do not sit inside the stick: a shell whose working directory is on the stick keeps it busy and Eject refuses.
# HERE is absolute, and so is every path below that comes from it. A relative --to DIR from the caller is made
# absolute against where the caller was, before the move.
ORIG_PWD="$PWD"
cd "${HOME:-/}" 2>/dev/null || cd /

# The double-click launcher ("Launch this" on the stick) passes --from-launcher: it changes the
# greeting here, and tells sfsetup to open the setup window.
args=()
from_launcher=0
preview=0
collect=0
prev=""
for a in "$@"; do
  if [ "$prev" = "--to" ]; then
    case "$a" in /*) ;; *) a="$ORIG_PWD/$a" ;; esac
  else
    case "$a" in --to=[!/]*) a="--to=$ORIG_PWD/${a#--to=}" ;; esac
  fi
  prev="$a"
  case "$a" in
    --from-launcher) from_launcher=1 ;;
    --ui-preview) preview=1; args+=("$a") ;;
    --collect) collect=1 ;;
    *) args+=("$a") ;;
  esac
done
set -- ${args[@]+"${args[@]}"}
if [ "$from_launcher" -eq 1 ] && [ "$collect" -eq 1 ]; then
  echo "SprintForge Collect"
  echo "It saves a diagnostic bundle (what this box and SprintForge look like right now, the logs, and"
  echo "screenshots of the setup page) to the stick, for fixing things on the laptop. It changes nothing else."
  echo
  set -- --from-launcher "$@"
elif [ "$from_launcher" -eq 1 ]; then
  echo "SprintForge Setup"
  echo "It checks this box, shows you the plan, and asks before it changes anything."
  if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    case " $* " in
      *" --no-ui "*) ;;
      *) echo "The SprintForge Setup window opens with the same steps and progress bars (the browser only if that window"
         echo "cannot open). This terminal is the plain log; answer the plan here or in the window, whichever you like." ;;
    esac
  fi
  echo
  set -- --from-launcher "$@"
fi

if [ "$(id -u)" -eq 0 ]; then
  echo "Run setup as the team user, not as root (no sudo in front)."
  echo "It never needs root for its own files; root steps are listed first and skipped when already done."
  exit 2
fi

if [ "$preview" -eq 0 ] && [ "$collect" -eq 0 ]; then   # the preview and collect install nothing
  arch="$(uname -m)"
  if [ "$arch" != "x86_64" ]; then
    echo "This stick is built for x86_64 machines. This one is $arch."
    exit 2
  fi

  os_id=""
  if [ -r /etc/os-release ]; then
    os_id="$(. /etc/os-release && echo "${ID:-}")"
  fi
  if [ "$os_id" != "ubuntu" ]; then
    echo "This setup is for Ubuntu (found: ${os_id:-unknown})."
    exit 2
  fi
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is missing on this box. Ubuntu ships it; ask the server administrator or IT to restore it."
  exit 2
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'; then
  echo "python3 on this box is older than 3.8: $(python3 --version 2>&1)"
  exit 2
fi

# The package sits in setup/sfsetup on the stick; in the dev tree it is deploy/ubuntu/sfsetup.
PKG="$HERE/setup"
if [ ! -f "$PKG/sfsetup/__main__.py" ]; then
  PKG="$(cd "$HERE/.." && pwd)"
fi
if [ ! -f "$PKG/sfsetup/__main__.py" ]; then
  echo "setup/sfsetup is missing from the stick. Rebuild it with build_usb.py."
  exit 2
fi

if [ "$preview" -eq 0 ] && [ ! -w "$HERE" ]; then
  if [ "$collect" -eq 1 ]; then
    echo "NOTE: the stick is read-only for this user, so the bundle stays in ~/sprintforge/diag/pending for now."
  else
    echo "NOTE: the stick is read-only for this user, so the report goes to ~/sprintforge/reports instead."
  fi
  echo "      To fix: eject the stick and plug it in again (the desktop mounts it for the team user)."
fi

# No .pyc files on the stick, and the stick's copy of the package wins.
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PKG"
if [ "$collect" -eq 1 ]; then
  exec python3 -m sfsetup collect --stick "$HERE" "$@"
fi
exec python3 -m sfsetup --stick "$HERE" "$@"
