#!/bin/bash
# Run the stick's setup.sh as the fresh team user sfteam, inside the offline netns sfnet, with the laptop8g profile.
# The professor token line is masked before it reaches the log (the token never goes into a file).
# usage (as root): run-install.sh LOGFILE [extra setup args]
# env: SF_TEST_SRC   Windows path to install from instead of the stick D: (for example the built image
#                    C:\SprintForge\deploy\ubuntu\build\stick); mounted at /mnt/sfimage
#      SF_TEST_GUI=1 give setup WSLg's X11 display (DISPLAY=:0) and force the GTK setup window onto the laptop screen
#      SF_TEST_SCREENS  folder (Linux path) for the setup window's own screenshots (SF_SETUP_SCREENS_DIR)
set -uo pipefail
LOG="$1"; shift
uid=$(id -u sfteam); gid=$(id -g sfteam)
if [ -n "${SF_TEST_SRC:-}" ]; then
  STICK=/mnt/sfimage
  mkdir -p "$STICK"
  mountpoint -q "$STICK" && umount "$STICK"
  mount -t drvfs "$SF_TEST_SRC" "$STICK" -o "uid=$uid,gid=$gid,umask=022,fmask=022" || { echo "mount failed" >"$LOG"; exit 9; }
else
  STICK=/mnt/sfstick
  mkdir -p "$STICK"
  if ! mountpoint -q "$STICK"; then
    mount -t drvfs D: "$STICK" -o "uid=$uid,gid=$gid,umask=022,fmask=022" || { echo "mount failed" >"$LOG"; exit 9; }
  fi
fi
GUI=()
UIFLAGS=(--ui --ui-no-open)
if [ "${SF_TEST_GUI:-0}" = "1" ]; then
  GUI=(DISPLAY=:0 SFSETUP_UI_WINDOW=gtk)
  UIFLAGS=(--ui)
fi
if [ -n "${SF_TEST_SCREENS:-}" ]; then
  mkdir -p "$SF_TEST_SCREENS" && chown sfteam: "$SF_TEST_SCREENS"
  GUI+=(SF_SETUP_SCREENS_DIR="$SF_TEST_SCREENS")
fi
: >"$LOG"
chown root:root "$LOG"
ip netns exec sfnet runuser -u sfteam -- env -i \
  HOME=/home/sfteam USER=sfteam LOGNAME=sfteam SHELL=/bin/bash LANG=C.UTF-8 TERM=dumb \
  PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/wsl/lib \
  LD_LIBRARY_PATH=/usr/lib/wsl/lib "${GUI[@]}" \
  bash "$STICK/setup.sh" --profile laptop8g "${UIFLAGS[@]}" "$@" </dev/null 2>&1 \
  | sed -u -E 's/(token=)[A-Za-z0-9_-]+/\1<hidden>/g; s/(Professor: ).*/\1<hidden in this log>/' >>"$LOG"
echo "[setup exit=${PIPESTATUS[0]}]" >>"$LOG"
