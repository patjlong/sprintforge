"""Save to USB from inside the prototype (box contract section 10g, "Save to USB"), added 2026-10-15.

    result, info = usb_save.save(sf_home=Path("~/sprintforge"), feedback_dir=..., stick_finder=feedback_store.find_stick)

The edge (controller/edge.py, POST /__sf/save-to-usb) calls this in a worker thread, one run at a time. In order:
1. `$SF_HOME/bin/sfctl collect --reason save-to-usb` in its own session with its output sent to /dev/null, at
   most 180 s (then its process group and every process left in its session are killed). Its exit codes are
   sfsetup's collect: 0 the bundle is on the stick, 5 saved on the box only (no writable stick), anything else
   a failure.
2. When sfctl is missing, fails or times out: the feedback items that are not on the stick yet (no
   .copied-to-stick marker) are copied with feedback_store.copy_to_stick, so tester feedback still reaches it.
3. os.sync(), so the stick can be ejected right after.

What it reports is read from the files, not from what sfctl printed: the bundle is the new folder in
$SF_HOME/diag/pending, and feedback_copied counts the items that were waiting and now carry the marker.
The result is {"ok", "stick", "bundle", "feedback_copied", "message"}; `info` (how it ran, seconds) is for the
edge's log line only. sfctl's output is never read, kept, logged or returned. Stdlib only.
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

import feedback_store

COLLECT_TIMEOUT_S = 180.0
COLLECT_ARGS = ("collect", "--reason", "save-to-usb")
EXIT_ON_STICK = 0
EXIT_BOX_ONLY = 5
SAVED = "Saved to the USB stick. You can eject it now."
NO_STICK = ("The USB stick is not plugged in. Everything is safe on the box; plug the stick in and press Save to "
            "USB again.")
NOT_FINISHED = ("Some files could not be copied to the USB stick. Everything is still safe on the box; press Save "
                "to USB again.")

Runner = Callable[[list[str], float], "int | None"]
REAP_WAIT_S = 5.0


def session_members(sid: int) -> list[int]:
    """Every process whose session id is sid (Linux /proc), so a child that left the process group is found too."""
    found = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as handle:
                stat = handle.read()
            fields = stat[stat.rfind(b")") + 2:].split()      # after "(comm)": state ppid pgrp session ...
            if len(fields) >= 4 and int(fields[3]) == sid:
                found.append(int(name))
        except (OSError, ValueError):
            continue
    return found


def kill_session(proc: subprocess.Popen) -> None:
    """Best effort, never raises: the process group, then any process left in the collector's session."""
    if os.name != "posix":
        try:
            proc.kill()
        except OSError:
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)       # start_new_session: the pgid and the sid are the child's pid
    except OSError:
        pass
    for pid in session_members(proc.pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def run_collect(argv: list[str], timeout_s: float) -> int | None:
    """Runs the command in its own session with its output discarded (nothing is buffered); returns the exit
    code, or None after the timeout, when the whole session (sfctl and the collect it starts) is killed. A command
    that cannot start gives 127. Never waits more than about timeout_s + REAP_WAIT_S."""
    posix = os.name == "posix"
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=posix)
    except OSError:
        return 127
    try:
        return proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        kill_session(proc)
        try:
            proc.wait(timeout=REAP_WAIT_S)
        except (subprocess.TimeoutExpired, OSError):
            pass
        return None


def flush_disks() -> None:
    """os.sync() where it exists (Linux); the stick's writes are on it before anyone ejects."""
    sync = getattr(os, "sync", None)
    if sync is not None:
        sync()


def _names(folder: Path | None) -> set[str]:
    try:
        return {p.name for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")} if folder else set()
    except OSError:
        return set()


def waiting_feedback(feedback_dir: Path | None) -> list[Path]:
    """Complete feedback items (feedback.json present) without the .copied-to-stick marker, oldest first."""
    if feedback_dir is None:
        return []
    return [feedback_dir / name for name in sorted(_names(feedback_dir))
            if (feedback_dir / name / feedback_store.JSON_NAME).is_file()
            and not (feedback_dir / name / feedback_store.MARKER).exists()]


def sfctl_path(sf_home: Path | None) -> Path | None:
    if sf_home is None:
        return None
    path = Path(sf_home) / "bin" / "sfctl"
    return path if path.is_file() and os.access(path, os.X_OK) else None


def save(*, sf_home: Path | None, feedback_dir: Path | None, stick_finder: Callable[[], Path | None],
         runner: Runner = run_collect, timeout_s: float = COLLECT_TIMEOUT_S) -> tuple[dict[str, Any], dict[str, Any]]:
    started = time.monotonic()
    waiting = waiting_feedback(feedback_dir)
    pending_dir = Path(sf_home) / "diag" / "pending" if sf_home else None
    bundles_before = _names(pending_dir)
    info: dict[str, Any] = {"via": "fallback", "why": "", "exit": None}
    sfctl = sfctl_path(sf_home)
    code: int | None = None
    if sf_home is None:
        info["why"] = "SF_HOME is not set"
    elif sfctl is None:
        info["why"] = "no sfctl in $SF_HOME/bin"
    else:
        code = runner([str(sfctl), *COLLECT_ARGS], timeout_s)               # its output is discarded
        info["exit"] = code
        if code in (EXIT_ON_STICK, EXIT_BOX_ONLY):
            info["via"] = "sfctl"
        else:
            info["why"] = f"sfctl collect timed out after {timeout_s:.0f} s" if code is None else f"sfctl collect exit {code}"

    failed = 0
    if info["via"] == "sfctl":
        stick = code == EXIT_ON_STICK
    else:
        try:
            stick_path = stick_finder()
        except Exception:                                    # a broken lookup counts as no stick
            stick_path = None
        if stick_path is not None:
            for item in waiting:
                if not (item / feedback_store.MARKER).exists() and not feedback_store.copy_to_stick(item, Path(stick_path)):
                    failed += 1
        stick = stick_path is not None and failed == 0
    copied = sum(1 for item in waiting if (item / feedback_store.MARKER).exists())
    new_bundles = sorted(_names(pending_dir) - bundles_before)
    flush_disks()
    ok = failed == 0
    result = {"ok": ok, "stick": bool(stick and ok), "bundle": new_bundles[-1] if new_bundles else None,
              "feedback_copied": copied, "message": NOT_FINISHED if not ok else (SAVED if stick else NO_STICK)}
    info["seconds"] = round(time.monotonic() - started, 1)
    return result, info
