#!/bin/bash
# Wait for the setup page link in the install log, then bridge its port (and the kiosk port 8444 as
# 48444) from the WSL root namespace into netns sfnet. Run as root, in the background.
# usage: start-bridge.sh LOGFILE
LOG="$1"
HERE="$(cd "$(dirname "$0")" && pwd)"
for i in $(seq 1 600); do
  port=$(grep -oE 'http://127\.0\.0\.1:184[0-9][0-9]/' "$LOG" 2>/dev/null | head -1 | grep -oE '184[0-9][0-9]')
  if [ -n "$port" ]; then
    echo "setup page port $port"
    exec python3 "$HERE/nsbridge.py" sfnet "$port" 48444:8444
  fi
  sleep 0.5
done
echo "no setup page link after 5 minutes"
exit 1
