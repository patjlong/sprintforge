#!/bin/bash
# Root prep for the WSL stick test: a fresh team-like user and an offline network namespace.
# The namespace has loopback plus a fake LAN (dummy0 10.77.0.1/24, default route through it, nothing behind it),
# so the services cannot reach the internet, WebRTC has a non-loopback host address like the box on a network,
# and their ports never reach Windows (WSL relays only listeners in its own root namespace).
set -euo pipefail
if ! id sfteam >/dev/null 2>&1; then
  useradd -m -s /bin/bash sfteam
  echo "created user sfteam (no password, no sudo)"
fi
if ! ip netns list | grep -qw sfnet; then
  ip netns add sfnet
  echo "created netns sfnet"
fi
ip -n sfnet link set lo up
if ! ip -n sfnet link show dummy0 >/dev/null 2>&1; then
  ip -n sfnet link add dummy0 type dummy
fi
ip -n sfnet addr replace 10.77.0.1/24 dev dummy0
ip -n sfnet link set dummy0 up
ip -n sfnet route replace default dev dummy0
echo "--- sfnet interfaces:"
ip -n sfnet -brief addr
echo "--- sfnet reachability (expect failure):"
ip netns exec sfnet bash -c 'timeout 3 bash -c "</dev/tcp/1.1.1.1/443" 2>&1 && echo ONLINE || echo offline'
echo "--- stick as sfteam:"
runuser -u sfteam -- bash -c 'ls /mnt/d | head; test -r /mnt/d/setup.sh && echo readable'
