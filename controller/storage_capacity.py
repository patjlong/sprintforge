"""Admission and write guards for the box's shared filesystem and user quota.

require_space runs on the exam path (start, answer, flip, storing a recording, saving a session), so it has to be
quick and must never fail because the quota tool misbehaved (2026-11-11):
  - the filesystem's free space is read on every call (shutil.disk_usage, cheap);
  - the quota is read through the installer's probe (sfctl.load_probe, which runs `quota -s`). The probe module
    is loaded once and the quota answer is kept for QUOTA_SECONDS, so an answer does not start a process each
    time. Any error from the probe counts as "no quota information" for the same QUOTA_SECONDS.
"""
import os
import shutil
import threading
import time
from pathlib import Path

QUOTA_SECONDS = 30
LOW_SPACE = "The station has less than 2 GB of usable disk or quota space. Ask the professor to free space before continuing."
ALMOST_FULL = "The station is almost out of disk or quota space. Ask the professor to free space before continuing."

_lock = threading.Lock()
_probe = None           # the installer's probe module, loaded once
_probe_loaded = False
_quota = None           # (time.monotonic() stamp, remaining bytes or None)


def reset_cache() -> None:
    """Forget the loaded probe and the cached quota (tests)."""
    global _probe, _probe_loaded, _quota
    with _lock:
        _probe, _probe_loaded, _quota = None, False, None


def _quota_remaining() -> int | None:
    """Bytes left in this user's quota, or None when there is no quota or it could not be read."""
    global _probe, _probe_loaded, _quota
    with _lock:
        stamp = time.monotonic()
        if _quota is not None and stamp - _quota[0] < QUOTA_SECONDS:
            return _quota[1]
        remaining = None
        try:
            if not _probe_loaded:
                import sfctl  # the installer's quota parser; no home-directory scan on the exam path
                _probe = sfctl.load_probe()
                _probe_loaded = True
            if _probe is not None:
                quota = _probe.quota_info(str(Path.home()))
                if quota.get("has_quota") and quota.get("limit_bytes") is not None:
                    remaining = quota["limit_bytes"] - (quota.get("used_bytes") or 0)
        except Exception:
            remaining = None  # a broken quota tool must not stop an exam: fall back to the filesystem's free space
        _quota = (stamp, remaining)
        return remaining


def require_space(path: Path, reserve: int = 2 * 10**9) -> None:
    if os.environ.get("SF_PROFILE") not in ("box", "laptop8g"):
        return
    free = shutil.disk_usage(path).free
    remaining = _quota_remaining()
    if remaining is not None:
        free = min(free, remaining)
    if free < reserve:
        raise ValueError(LOW_SPACE if reserve >= 10**9 else ALMOST_FULL)
