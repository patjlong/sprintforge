"""Send Ollama chat requests to the assist machine first, then fall back to this laptop.

The laptop is the endpoint the student sits at: it draws the avatar, speaks and listens. Short
language-model calls (the router's one-token decision, follow-up questions, rephrasings) can run
on an assist machine instead, so they do not compete with the lip-sync renderer for the laptop GPU.
Today the assist machine is Pat's Mac mini, reached over his private tailnet through the retrieval
agent's authenticated `/assist/chat` passthrough. It is config, not code: another team member's
machine, or none, works the same way.

Rules:
- An assist host that fails or times out is skipped for `cooldown` seconds, so a dead host never
  costs every turn its timeout.
- The laptop's own Ollama is always the last resort, so an exam never depends on the network.
- Every result says which host answered, so a session record can show where processing ran.

Used by: gateway.py creates one ChatRoute from config/sources.json (assist.hosts, assist.local) and
passes it to decision.py, pixel_feedback.py and question_drafts.py (through materials_routes.py).
pixel_moves.py builds a laptop-only route when moves.use_assist is false, bench_hosts.py times both
hosts, and build_demo_fixtures.py switches chat() off in its sandbox. Ports: the assist host's
/assist/chat on 38120, then this machine's Ollama at the URL in config/models.json (ollama_client.py,
2026-10-13; the box has no assist hosts). Reads the token_file named for an assist host (sent as a
header, never logged); a host whose token file is missing is skipped.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import ollama_client


def local_default() -> dict[str, Any]:
    """This machine's own Ollama, named "laptop" as it always was; the URL comes from the model registry."""
    return {"name": "laptop", "url": ollama_client.url("/api/chat")}


class ChatRoute:
    def __init__(self, assist: list[dict[str, Any]] | None = None, cooldown: float = 60.0, log=None,
                 local: dict[str, Any] | None = None) -> None:
        self.assist = [host for host in (assist or []) if host.get("enabled", True)]
        # this machine's own Ollama, the last resort: {"name": ..., "url": ".../api/chat"} from config
        self.local = {**local_default(), **(local or {})}
        self.cooldown = cooldown
        self.log = log or (lambda kind, data: None)
        self.skip_until: dict[str, float] = {}
        self.lock = threading.Lock()
        self.last_host = self.local["name"]

    def _headers(self, host: dict[str, Any]) -> dict[str, str] | None:
        headers = {"Content-Type": "application/json"}
        token_file = host.get("token_file")
        if token_file:
            path = Path(token_file).expanduser()
            if not path.exists():
                return None  # not installed on this machine yet: skip quietly
            headers["Authorization"] = "Bearer " + path.read_text(encoding="utf-8").strip()
        return headers

    def status(self) -> list[dict[str, Any]]:
        moment = time.monotonic()
        return [{"name": host["name"], "url": host["url"], "configured": self._headers(host) is not None,
                 "cooling_down": self.skip_until.get(host["name"], 0) > moment} for host in self.assist]

    def chat(self, body: dict[str, Any], timeout: float, assist_timeout: float | None = None) -> tuple[dict[str, Any], str]:
        """POST an Ollama /api/chat body. Returns (Ollama's JSON reply, name of the host that answered)."""
        data = json.dumps(body).encode("utf-8")
        for host in self.assist:
            name = host["name"]
            if self.skip_until.get(name, 0) > time.monotonic():
                continue
            headers = self._headers(host)
            if headers is None:
                continue
            started = time.perf_counter()
            try:
                request = urllib.request.Request(host["url"].rstrip("/") + "/assist/chat", data=data, headers=headers, method="POST")
                with urllib.request.urlopen(request, timeout=assist_timeout or float(host.get("timeout", timeout))) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.last_host = name
                return payload, name
            except Exception as exc:
                with self.lock:
                    self.skip_until[name] = time.monotonic() + self.cooldown
                self.log("assist_unavailable", {"host": name, "error": str(exc)[:200], "ms": round((time.perf_counter() - started) * 1000)})
        request = urllib.request.Request(self.local["url"], data=data, headers={"Content-Type": "application/json"}, method="POST")
        with ollama_client.open_local(request, timeout) as response:   # no proxy on the box, like every Ollama call
            payload = json.loads(response.read().decode("utf-8"))
        self.last_host = self.local["name"]
        return payload, self.local["name"]
