#!/bin/bash
# As root: stop the sandbox's foreground SprintForge the way Ctrl-C would (SIGINT to the sfsetup supervisor),
# wait for every service to exit, and show what is left on the GPU.
pid=$(pgrep -u sfteam -f "python3 -m sfsetup" | head -1)
if [ -n "$pid" ]; then
  echo "SIGINT to the supervisor (pid $pid)"
  kill -INT "$pid"
fi
for i in $(seq 1 40); do
  pgrep -u sfteam -f "app.py|gateway.py|edge.py|ollama serve|sfsetup" >/dev/null || break
  sleep 1
done
echo "left running as sfteam:"
ps -u sfteam -o pid,cmd | cut -c1-120
nvidia-smi --query-gpu=memory.used --format=csv,noheader
