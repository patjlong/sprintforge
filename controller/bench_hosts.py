"""Compare this machine's Ollama and the configured assist hosts on the exam's two model calls.

    gateway-venv\\Scripts\\python.exe controller\\bench_hosts.py [--rounds 5]

Both hosts get the same one-token router decision (with logprobs) and the same follow-up prompt.
Prints median wall-clock times. Synthetic text only.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from model_route import ChatRoute

CFG = json.loads((Path(__file__).resolve().parents[1] / "config" / "sources.json").read_text(encoding="utf-8"))
ASSIST = list(CFG.get("assist", {}).get("hosts", []))

DECISION = {"model": "llama3.2:latest", "stream": False, "logprobs": True, "top_logprobs": 20, "keep_alive": "20m",
            "messages": [{"role": "user", "content": "Question: What is the difference between a functional and a nonfunctional requirement?\n"
                          "Student answer: A functional requirement is what the system does; nonfunctional is a quality like speed.\n\n"
                          "Options:\nA) answered\nB) partial\nC) clarify\nD) skip\nE) off topic\nF) stop\n\nReply with the single letter of the best option and nothing else."}],
            "options": {"num_predict": 1, "temperature": 0, "num_ctx": 8192}}
FOLLOW = {"model": "llama3.2:latest", "stream": False, "keep_alive": "20m",
          "messages": [{"role": "system", "content": "You are an oral examiner. Ask one short follow-up question that probes the answer. No praise, no hints."},
                       {"role": "user", "content": "Question: What is the difference between a functional and a nonfunctional requirement?\n"
                        "Answer: A functional requirement is what the system does, like resetting a password. A nonfunctional one is a quality, like loading in under two seconds."}],
          "options": {"temperature": 0.3, "num_predict": 60, "num_ctx": 8192}}


def timed(route: ChatRoute, body: dict, rounds: int) -> tuple[float, str]:
    route.chat(body, timeout=120)  # warm
    times, host = [], ""
    for _ in range(rounds):
        started = time.perf_counter()
        _, host = route.chat(body, timeout=120)
        times.append(time.perf_counter() - started)
    return statistics.median(times), host


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    for label, route in (("laptop", ChatRoute([])), ("assist", ChatRoute(ASSIST))):
        decision, host_d = timed(route, DECISION, args.rounds)
        follow, host_f = timed(route, FOLLOW, max(2, args.rounds // 2))
        print(f"{label:6s} decision median {decision * 1000:6.0f} ms (host {host_d})   follow-up median {follow:5.2f} s (host {host_f})")


if __name__ == "__main__":
    main()
