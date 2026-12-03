#!/bin/sh
# Copy start.sh, stop.sh and README.md from this folder into ~/project (or the folder given), without sudo.
#   sh ~/sprintforge/app/current/deploy/project/install.sh [TARGET]
# A different file already in TARGET is kept as NAME.bak-<timestamp> first. Nothing else in TARGET is touched.
set -eu

src=$(cd "$(dirname "$0")" && pwd)
target=${1:-"$HOME/project"}
stamp=$(date '+%Y%m%d-%H%M%S')

mkdir -p "$target"
for name in start.sh stop.sh README.md; do
  if [ ! -f "$src/$name" ]; then
    echo "missing $src/$name" >&2
    exit 2
  fi
  if [ -f "$target/$name" ] && ! cmp -s "$src/$name" "$target/$name"; then
    cp -p "$target/$name" "$target/$name.bak-$stamp"
    echo "kept the old $name as $name.bak-$stamp"
  fi
  cp "$src/$name" "$target/$name"
done
chmod 755 "$target/start.sh" "$target/stop.sh"
chmod 644 "$target/README.md"
echo "installed start.sh, stop.sh and README.md in $target"
