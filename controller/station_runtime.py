"""Local station coordination. No network discovery packets or service installation."""
from __future__ import annotations

import contextlib
import hashlib
import os
from pathlib import Path


def setup_lock_path(home: Path) -> Path:
    # Same location as sfsetup.flow.lock_path, including before SF_HOME exists.
    run_dir = os.environ.get("XDG_RUNTIME_DIR")
    if run_dir and os.path.isdir(run_dir) and os.access(run_dir, os.W_OK):
        tag = hashlib.sha256(os.path.realpath(home).encode("utf-8")).hexdigest()[:12]
        return Path(run_dir) / ("sprintforge-setup-" + tag + ".lock")
    return home / "state/setup.lock"


def setup_parent(owner: str) -> bool:
    """Only setup's descendants may verify while it holds the installation lock."""
    if not owner.isdigit() or os.environ.get("SF_SETUP_PID") != owner:
        return False
    pid = os.getpid()
    for _ in range(64):
        if pid <= 1:
            break
        try:
            # The process name in parentheses may itself contain spaces or parentheses.
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return False
        if pid == int(owner):
            return True
    return False


@contextlib.contextmanager
def setup_guard(home: Path):
    path = setup_lock_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        if os.name == "posix":
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.seek(0)
                if not setup_parent(handle.read().strip()):
                    raise RuntimeError("SprintForge setup or start is already running in another window. Wait for its final result.") from None
        yield


@contextlib.contextmanager
def startup_lock(home: Path):
    folder = home / "state"
    folder.mkdir(parents=True, exist_ok=True)
    with setup_guard(home), open(folder / "startup.lock", "a") as handle:
        if os.name == "posix":
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("SprintForge is already starting in another window. Try again when it finishes.") from None
        yield


def listener_inodes(port: int) -> set[str]:
    """Include listeners bound to a specific LAN or IPv6 address, not just the loopback probe."""
    inodes = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for row in Path(table).read_text().splitlines()[1:]:
                parts = row.split()
                if int(parts[1].rsplit(":", 1)[1], 16) == port and parts[3] == "0A":
                    inodes.add(parts[9])
        except (OSError, ValueError, IndexError):
            continue
    return inodes


def owned_listener(port: int, pid: int) -> bool:
    """A listening socket must belong to this unit's process or a descendant. Unknown ownership refuses."""
    if pid <= 0:
        return False
    inodes = listener_inodes(port)
    pending, seen = [pid], set()
    while pending and len(seen) < 1024:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        folder = Path("/proc") / str(current)
        try:
            if folder.stat().st_uid != os.getuid():
                continue
            for fd in (folder / "fd").iterdir():
                try:
                    if os.readlink(fd) in {"socket:[" + i + "]" for i in inodes}:
                        return True
                except OSError:
                    pass
            children = folder / "task" / str(current) / "children"
            pending.extend(int(p) for p in children.read_text().split())
        except (OSError, ValueError):
            continue
    return False


def browser_log(home: Path, name: str):
    """Rotate bounded browser output before launch. Diagnostic export scrubs the retained tails."""
    folder = home / "logs" / "appwin"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / (name + ".log")
    if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
        path.replace(path.with_suffix(".log.prev"))
    return open(path, "ab")
