"""Internal secret for the SprintForge services on the box (deploy/ubuntu/CONTRACT.md section 9).

On the box-like profiles (SF_PROFILE box or laptop8g) `sfctl start` writes a random secret to
$SF_INTERNAL_SECRET_FILE (default $XDG_RUNTIME_DIR/sprintforge/internal-secret, mode 0600) before the
services start. The backend refuses any request without the header X-SF-Internal set to it (except
GET /health), and its own calls to the gateway carry the header. On the laptop profile nothing here is
active: secret() returns None and the middleware is not installed.

The secret is never logged. Only the path of the file appears in a log line.
"""
from __future__ import annotations

import hmac
import os
import time

from aiohttp import web

from src.utils.logging import logger
from src.utils.paths import is_box_profile

HEADER = "X-SF-Internal"
_LOG_EVERY_S = 10.0  # at most one refusal line per this many seconds


def secret_file() -> str:
    """Where the secret lives: $SF_INTERNAL_SECRET_FILE, else <runtime dir>/sprintforge/internal-secret.

    The runtime dir follows controller/sfctl.py: $XDG_RUNTIME_DIR, else /run/user/<uid> when that exists,
    else $SF_HOME/run (Docker). "" when nothing names a place.
    """
    explicit = os.environ.get("SF_INTERNAL_SECRET_FILE", "").strip()
    if explicit:
        return explicit
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if not runtime and hasattr(os, "getuid") and os.path.isdir(f"/run/user/{os.getuid()}"):
        runtime = f"/run/user/{os.getuid()}"
    if not runtime:
        home = os.environ.get("SF_HOME", "").strip()
        runtime = os.path.join(home, "run") if home else ""
    return os.path.join(runtime, "sprintforge", "internal-secret") if runtime else ""


def read_secret() -> str | None:
    """The secret from its file, or None when there is no file or it is empty. Ignores the profile."""
    path = secret_file()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            value = f.read().strip()
    except (OSError, ValueError):
        return None
    return value or None


_cached: str | None = None


def secret() -> str | None:
    """The secret when it is active (box-like profile and a readable file), else None.

    A found secret is kept for the life of the process; a missing one is looked for again on the next
    call, so a client engine that starts before the file exists picks it up when it appears.
    """
    global _cached
    if not is_box_profile():
        return None
    if _cached is None:
        _cached = read_secret()
    return _cached


def headers() -> dict:
    """{"X-SF-Internal": secret} for a call to the gateway when the secret is active, else {}."""
    value = secret()
    return {HEADER: value} if value else {}


def matches(supplied, expected: str) -> bool:
    """Constant-time comparison of a header value with the secret."""
    if not supplied or not expected:
        return False
    try:
        return hmac.compare_digest(str(supplied).encode("utf-8", "surrogateescape"), expected.encode("utf-8"))
    except (UnicodeError, TypeError):
        return False


def middleware(expected: str | None):
    """aiohttp middleware: 403 to every request without X-SF-Internal equal to `expected`, except GET /health.

    With expected None (the secret file is missing or empty) it refuses everything but GET /health,
    so the service fails closed.
    """
    state = {"last_log": 0.0}

    @web.middleware
    async def internal_secret_middleware(request, handler):
        if request.method == "GET" and request.path == "/health":
            return await handler(request)
        if expected and matches(request.headers.get(HEADER), expected):
            return await handler(request)
        now = time.monotonic()
        if now - state["last_log"] >= _LOG_EVERY_S:
            state["last_log"] = now
            logger.warning("[internal] refused %s %s: missing or wrong %s", request.method, request.path, HEADER)
        return web.json_response({"error": "forbidden"}, status=403)

    return internal_secret_middleware


def middlewares() -> list:
    """The middleware list for create_app(): [] on the laptop profile, else the secret check.

    Reads the secret file now (startup). A missing or empty file logs an error and makes the service
    refuse everything but GET /health.
    """
    global _cached
    if not is_box_profile():
        return []
    _cached = read_secret()
    if _cached is None:
        logger.error("[internal] secret file %r is missing or empty: refusing every request except GET /health. "
                     "Run sfctl start so it writes the secret before the services start.", secret_file() or "(no path)")
    return [middleware(_cached)]
