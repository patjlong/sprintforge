"""The one module that builds Ollama request URLs and bodies (Sprint 2 box contract, section 5; added 2026-10-13).

Everything comes from the model registry, config/models.json (SF_MODELS_JSON names another file):
the Ollama URL, the live and fallback model tags, the embedding model, whether to send think:false,
the per-request num_ctx and keep_alive, and the router thresholds per model tag. The registry is read
once per process. On every box-like profile (SF_PROFILE=box or laptop8g, contract 10e) config/models.box.json,
next to the registry, is laid over it; SF_OLLAMA_URL, when set, replaces the URL last.

When the registry says null for send_keep_alive or num_ctx, and always on a box-like profile, no request
carries that field, whatever the caller asks for: the box's own Ollama service sets them once
(OLLAMA_KEEP_ALIVE=-1, OLLAMA_CONTEXT_LENGTH=8192), so no request can reload the model mid-exam. Otherwise
each call site keeps its own value (the laptop profile keeps "20m" and the num_ctx each site always sent).
A caller passes None to send nothing.

think: the registry's think (false) is sent on a box-like profile, and on the laptop only for a model the
registry lists under thinking_models (default: none). A laptop llama3.2 request is therefore the body it
was on 2026-10-01, with no think field. A caller can still pass think= itself.

Used by: gateway.py, decision.py, model_route.py, pixel_feedback.py, question_drafts.py, bench_hosts.py,
router_eval.py and (when it sits next to this file) retrieval_agent.py. Reads the registry files only.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from sf_paths import ROOT, box_like

DEFAULT: Any = object()   # "the registry's value" for keep_alive, num_ctx and think
REQUIRED = ("ollama_url", "live_model")
ROUTER_FALLBACK = {"abstain_below": 0.45, "min_coverage": 0.5}

_lock = threading.Lock()
_registry: dict[str, Any] | None = None


# ------------------------------------------------------------------------------------ the registry
def registry_path() -> Path:
    raw = os.environ.get("SF_MODELS_JSON", "").strip()
    return Path(raw).expanduser() if raw else ROOT / "config" / "models.json"


def _load() -> dict[str, Any]:
    path = registry_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"The model registry {path} is missing (set SF_MODELS_JSON to use another file).") from exc
    if not isinstance(data, dict) or any(not data.get(key) for key in REQUIRED):
        raise RuntimeError(f"The model registry {path} needs {', '.join(REQUIRED)}.")
    if box_like():   # the box and the Docker pre-box test (contract 10e)
        override = path.with_name("models.box.json")
        if override.is_file():
            extra = json.loads(override.read_text(encoding="utf-8"))
            router = {**(data.get("router") or {}), **(extra.pop("router", None) or {})}
            data = {**data, **extra, "router": router}
    url = os.environ.get("SF_OLLAMA_URL", "").strip()
    if url:
        data["ollama_url"] = url
    data["ollama_url"] = str(data["ollama_url"]).rstrip("/")
    data.setdefault("fallback_model", data["live_model"])
    data.setdefault("router", {})
    return data


def registry() -> dict[str, Any]:
    global _registry
    with _lock:
        if _registry is None:
            _registry = _load()
        return _registry


def reload() -> dict[str, Any]:
    """Read the registry again (tests, or after the files change)."""
    global _registry
    with _lock:
        _registry = None
    return registry()


def base_url() -> str:
    return registry()["ollama_url"]


def url(path: str) -> str:
    return base_url() + "/" + path.lstrip("/")


def live_model() -> str:
    return str(registry()["live_model"])


def fallback_model() -> str:
    return str(registry()["fallback_model"])


def embed_model() -> str:
    return str(registry().get("embed_model") or "nomic-embed-text:latest")


def router_thresholds(model: str | None = None, fallback: dict[str, Any] | None = None) -> dict[str, float]:
    """abstain_below and min_coverage for this model tag. A tag the registry does not list gets `fallback`
    (the router block of the settings file) and then the values the router has always used."""
    entry = (registry().get("router") or {}).get(model or live_model()) or {}
    base = {**ROUTER_FALLBACK, **{k: v for k, v in (fallback or {}).items() if k in ROUTER_FALLBACK and v is not None}}
    return {key: float(entry.get(key, base[key])) for key in ROUTER_FALLBACK}


# ------------------------------------------------------------------------------------ request bodies
def resolve_keep_alive(value: Any = DEFAULT) -> Any:
    """The keep_alive to send, or None to send none. The registry's null always wins, and a box-like
    profile never sends one (the Ollama unit's OLLAMA_KEEP_ALIVE=-1 applies, even if models.box.json is missing)."""
    registered = registry().get("send_keep_alive")
    if registered is None or box_like():
        return None
    return registered if value is DEFAULT else value


def resolve_num_ctx(value: Any = DEFAULT) -> int | None:
    """The num_ctx to send, or None to send none. The registry's null always wins, and a box-like
    profile never sends one (the unit's OLLAMA_CONTEXT_LENGTH applies)."""
    registered = registry().get("num_ctx")
    if registered is None or box_like():
        return None
    chosen = registered if value is DEFAULT else value
    return None if chosen is None else int(chosen)


def thinking_capable(model: str | None = None) -> bool:
    """True when the registry lists this model tag under thinking_models (an optional list; none by default)."""
    listed = registry().get("thinking_models") or []
    return (model or live_model()) in {str(tag) for tag in listed}


def resolve_think(model: str | None, value: Any = DEFAULT) -> Any:
    """The think flag to send, or None to send none. A caller's own value is used as given. Otherwise the
    registry's think applies on a box-like profile, and on the laptop only to a thinking-capable model, so a
    laptop llama3.2 request carries no think field (its 2026-10-01 body)."""
    if value is not DEFAULT:
        return value
    if box_like() or thinking_capable(model):
        return registry().get("think")
    return None


def _finish(body: dict[str, Any], options: dict[str, Any] | None, alive: Any, ctx: Any, think: Any) -> dict[str, Any]:
    alive, ctx, think = resolve_keep_alive(alive), resolve_num_ctx(ctx), resolve_think(body.get("model"), think)
    if alive is not None:
        body["keep_alive"] = alive
    if think is not None:
        body["think"] = bool(think)
    opts = dict(options or {})
    if ctx is not None:
        opts["num_ctx"] = ctx
    if opts or options is not None:
        body["options"] = opts
    return body


def chat_body(messages: list[dict[str, Any]], *, model: str | None = None, stream: bool = False,
              options: dict[str, Any] | None = None, keep_alive: Any = DEFAULT, num_ctx: Any = DEFAULT,
              fmt: Any = None, logprobs: bool = False, top_logprobs: int | None = None, think: Any = DEFAULT) -> dict[str, Any]:
    """An /api/chat body. keep_alive and num_ctx: DEFAULT = the registry's value, None = send none,
    anything else = this call site's own value (dropped when the registry says null)."""
    body: dict[str, Any] = {"model": model or live_model(), "messages": messages, "stream": bool(stream)}
    if fmt is not None:
        body["format"] = fmt
    if logprobs:
        body["logprobs"] = True
        if top_logprobs is not None:
            body["top_logprobs"] = int(top_logprobs)
    return _finish(body, options, keep_alive, num_ctx, think)


def generate_body(prompt: str, *, model: str | None = None, stream: bool = False, options: dict[str, Any] | None = None,
                  keep_alive: Any = DEFAULT, num_ctx: Any = DEFAULT, logprobs: bool = False,
                  top_logprobs: int | None = None, think: Any = DEFAULT) -> dict[str, Any]:
    """An /api/generate body with a prompt (logprobs optional)."""
    body: dict[str, Any] = {"model": model or live_model(), "prompt": prompt, "stream": bool(stream)}
    if logprobs:
        body["logprobs"] = True
        if top_logprobs is not None:
            body["top_logprobs"] = int(top_logprobs)
    return _finish(body, options, keep_alive, num_ctx, think)


def warm_body(model: str | None = None, keep_alive: Any = DEFAULT) -> dict[str, Any]:
    """An /api/generate body with no prompt: Ollama loads the model and answers at once."""
    body: dict[str, Any] = {"model": model or live_model()}
    alive = resolve_keep_alive(keep_alive)
    if alive is not None:
        body["keep_alive"] = alive
    return body


def embed_body(texts: list[str], *, model: str | None = None, keep_alive: Any = DEFAULT) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model or embed_model(), "input": texts}
    alive = resolve_keep_alive(keep_alive)
    if alive is not None:
        body["keep_alive"] = alive
    return body


# ------------------------------------------------------------------------------------ calls
def _open(request, timeout):
    if box_like():
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def open_local(request, timeout):
    """Open a request to this machine's own Ollama the way every call here does: never through a proxy on the box
    profiles. model_route.ChatRoute uses it for its local last resort (sprint 4 package F4)."""
    return _open(request, timeout)


def post(path: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(url(path), data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with _open(request, timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def stream(path: str, body: dict[str, Any], timeout: float) -> Iterator[dict[str, Any]]:
    """POST a streamed body and yield each JSON line Ollama sends."""
    request = urllib.request.Request(url(path), data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with _open(request, timeout) as response:
        for line in response:
            if line.strip():
                yield json.loads(line.decode("utf-8"))


def get(path: str, timeout: float) -> dict[str, Any]:
    with _open(url(path), timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def ps(timeout: float = 3.0) -> dict[str, Any]:
    """GET /api/ps: the loaded models, with size, size_vram and expires_at."""
    return get("/api/ps", timeout)


def is_up(timeout: float = 2.0) -> bool:
    try:
        get("/api/version", timeout)
        return True
    except Exception:
        return False
