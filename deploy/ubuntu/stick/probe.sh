#!/usr/bin/env bash
# SprintForge box probe. Read-only: checks the box and writes a report back to this stick.
# Usage: plug the stick in on the box desktop (it mounts itself under /run/media/$USER/SPRINTFORGE on Ubuntu 26.04;
# older releases: /media/$USER/SPRINTFORGE), then
#   bash /run/media/$USER/SPRINTFORGE/probe.sh
# Only if the desktop did not mount it and this user has sudo: mount it by hand at /mnt/usb (START-HERE.txt).
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is missing on this box. Minimal facts instead:"
  uname -a; lspci -nn 2>/dev/null | grep -Ei 'nvidia|vga'; nvidia-smi 2>&1 | head -n 15
  exit 1
fi
if [ ! -w "$HERE" ]; then
  echo "The stick at $HERE is read-only for this user, so the probe cannot write its report."
  # where the desktop mounts it: wherever its label is mounted, else the 26.04 folder, else the older one
  where="$(findmnt -rn -o TARGET -S LABEL=SPRINTFORGE 2>/dev/null | head -n 1)"
  if [ -z "$where" ]; then
    for d in "/run/media/${USER:-$(id -un)}/SPRINTFORGE" "/media/${USER:-$(id -un)}/SPRINTFORGE"; do
      if mountpoint -q "$d" 2>/dev/null; then where="$d"; break; fi
    done
  fi
  [ -n "$where" ] || where="/run/media/\$USER/SPRINTFORGE"
  echo "Eject it from the desktop (right-click, Eject), plug it in again, and run:"
  echo "  bash $where/probe.sh"
  echo "(the desktop mounts it for the logged-in team user, writable)."
  if command -v sudo >/dev/null 2>&1; then
    echo "Only if the desktop does not mount it and the team has sudo, mount it by hand instead:"
    echo "  sudo umount \"$HERE\" 2>/dev/null; sudo mkdir -p /mnt/usb"
    echo "  sudo mount -L SPRINTFORGE -o uid=\$(id -u),gid=\$(id -g),umask=022,utf8 /mnt/usb"
    echo "  bash /mnt/usb/probe.sh"
  fi
  exit 1
fi
exec python3 "$HERE/probe.py" "$@"
