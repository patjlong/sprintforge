"""Tester feedback items for the box edge (box contract section 10f, "Feedback item"), added 2026-10-15.

    item = feedback_store.save(fields, png, listener="kiosk", root=feedback_store.default_dir())

The edge (controller/edge.py, POST /__sf/feedback) validates the request and hands the fields here. One item is
one folder, `<UTC stamp>-<6 hex>`, for example 20261015-143000-a1b2c3:
  box    $SF_DATA_DIR/feedback/<item>/ (ROOT/runtime/feedback without SF_DATA_DIR), always written first:
         feedback.json (the body without the PNG, plus received_utc, listener, app_version, governor_profile)
         and screenshot.png when one was sent. The folder is written as .<item>.tmp, then renamed, so a reader
         never sees half an item. Files 0600, folders 0700.
  stick  <stick>/reports/feedback/<item>/ when the stick (label SPRINTFORGE, found with findmnt, then
         /run/media/$USER/SPRINTFORGE (Ubuntu 26.04) and /media/$USER/SPRINTFORGE (older releases); never by
         guessing other mounts, and only a real mount point) is mounted and
         writable. Copied the same way (a staging name unique to the call, then rename). Only when the files are
         at the destination with matching sizes does the box folder get an empty `.copied-to-stick` marker,
         which the collect code reads to copy the rest later. Nothing is ever deleted on either side.

Nothing here logs or prints the text or the PNG. Stdlib only.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
STICK_LABEL = "SPRINTFORGE"
MARKER = ".copied-to-stick"
JSON_NAME = "feedback.json"
PNG_NAME = "screenshot.png"
FINDMNT_TIMEOUT_S = 5


@dataclass(frozen=True)
class Saved:
    id: str
    box_dir: Path
    saved_to: list[str]                 # ["box"] or ["box", "stick"]


# ------------------------------------------------------------------------------------ where
def default_dir() -> Path:
    """$SF_DATA_DIR/feedback, or the development folder's runtime/feedback when SF_DATA_DIR is unset."""
    raw = os.environ.get("SF_DATA_DIR", "").strip()
    return (Path(raw).expanduser() if raw else ROOT / "runtime") / "feedback"


def label_mounts(label: str = STICK_LABEL) -> list[Path]:
    """Where a filesystem with this label is mounted now (findmnt), [] without findmnt or a match."""
    exe = shutil.which("findmnt")
    if not exe:
        return []
    try:
        done = subprocess.run([exe, "-rn", "-o", "TARGET", "-S", f"LABEL={label}"], capture_output=True, text=True,
                              timeout=FINDMNT_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    # findmnt -r writes a space in a mount point as \x20
    return [Path(re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), line.strip()))
            for line in done.stdout.splitlines() if line.strip()]


def find_stick() -> Path | None:
    """The mounted, writable stick: by label first, then /run/media/$USER/SPRINTFORGE (Ubuntu 26.04) and
    /media/$USER/SPRINTFORGE (older releases). None when none is there. Every candidate must be a mount point,
    so a leftover empty folder on the box is never taken for the stick."""
    user = os.environ.get("USER", "").strip()
    candidates = label_mounts()
    if user:
        candidates.append(Path("/run/media") / user / STICK_LABEL)
        candidates.append(Path("/media") / user / STICK_LABEL)
    for path in candidates:
        try:
            if os.path.ismount(path) and path.is_dir() and os.access(path, os.W_OK | os.X_OK):
                return path
        except OSError:
            continue
    return None


# ------------------------------------------------------------------------------------ facts recorded with each item
def app_version() -> str | None:
    """The running release: the app/current link of SF_HOME, else $SF_HOME/state/version, else the release
    folder this file runs from ($SF_HOME/app/<version>/controller). None in the development folder."""
    home = os.environ.get("SF_HOME", "").strip()
    if home:
        current = Path(home).expanduser() / "app" / "current"
        try:
            if current.is_symlink():
                return Path(os.readlink(current)).name
        except OSError:
            pass
        try:
            text = (Path(home).expanduser() / "state" / "version").read_text(encoding="utf-8").strip()
            if text:
                return text[:80]
        except (OSError, UnicodeDecodeError):
            pass
    return ROOT.name if ROOT.parent.name == "app" else None


def governor_profile(path: Path | None) -> str | None:
    """The profile in governor.json (P0 to P3), or None when it is missing or unreadable."""
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    value = data.get("profile") if isinstance(data, dict) else None
    return str(value)[:16] if value else None


def utc_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime())     # the same stamp as sfsetup.util.utc_stamp


def utc_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ------------------------------------------------------------------------------------ writing
def _private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path, 0o700)                                  # mkdir's mode is masked by the umask


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if os.name == "posix":
        os.chmod(path, 0o600)


def _new_item(root: Path) -> tuple[str, Path]:
    for _ in range(20):
        item = f"{utc_stamp()}-{secrets.token_hex(3)}"
        if not (root / item).exists() and not (root / f".{item}.tmp").exists():
            return item, root / f".{item}.tmp"
    raise FileExistsError("no free feedback item name")


def write_box(root: Path, record: dict[str, Any], png: bytes | None) -> tuple[str, Path]:
    """Writes one item under root (temporary folder, then rename). Returns (item id, final folder)."""
    _private_dir(root)
    item, tmp = _new_item(root)
    tmp.mkdir(mode=0o700)
    if os.name == "posix":
        os.chmod(tmp, 0o700)
    record = {**record, "id": item}
    _write_private(tmp / JSON_NAME, json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8"))
    if png is not None:
        _write_private(tmp / PNG_NAME, png)
    final = root / item
    os.rename(tmp, final)
    return item, final


def _staging_name(name: str) -> str:
    """A staging name no other copy (another process, thread or an earlier run) can share."""
    return f".{name}.partial-{os.getpid()}-{secrets.token_hex(4)}"


def _matches(box_item: Path, target: Path, names: list[str]) -> bool:
    """True when every file of the item is at the destination with the same size."""
    if JSON_NAME not in names:
        return False
    try:
        return target.is_dir() and all((target / n).is_file() and (target / n).stat().st_size == (box_item / n).stat().st_size
                                       for n in names)
    except OSError:
        return False


def copy_to_stick(box_item: Path, stick: Path) -> bool:
    """Copies one item folder to <stick>/reports/feedback/<item>/ and marks the box side. False on any failure.

    The marker is written only after feedback.json (and screenshot.png when the item has one) are at the
    destination with matching sizes. A destination that already exists is checked, never trusted: an incomplete
    one is repaired file by file. Each call stages under its own name and only ever removes its own staging."""
    target_root = stick / "reports" / "feedback"
    target = target_root / box_item.name
    names = [n for n in (JSON_NAME, PNG_NAME) if (box_item / n).is_file()]
    try:
        target_root.mkdir(parents=True, exist_ok=True)
        if not _matches(box_item, target, names) and not target.exists():
            tmp = target_root / _staging_name(box_item.name)
            tmp.mkdir()
            try:
                for name in names:
                    shutil.copyfile(box_item / name, tmp / name)   # no metadata: the stick is exFAT
                os.rename(tmp, target)
            except OSError:
                shutil.rmtree(tmp, ignore_errors=True)       # this call's own staging only
                if not target.is_dir():                      # nobody else made it either: give up for now
                    return False
        if not _matches(box_item, target, names):
            # an existing destination that is incomplete (an earlier interrupted copy): replace file by file
            for name in names:
                part = target / _staging_name(name)
                try:
                    shutil.copyfile(box_item / name, part)
                    os.replace(part, target / name)
                except OSError:
                    try:
                        part.unlink()
                    except OSError:
                        pass
                    raise
        if not _matches(box_item, target, names):
            return False
    except OSError:
        return False
    try:
        _write_private(box_item / MARKER, b"")
    except FileExistsError:
        pass
    except OSError:
        return True                                            # on the stick; collect may copy it again, harmless
    return True


def save(fields: dict[str, Any], png: bytes | None, *, listener: str, root: Path | None = None,
         governor_json: Path | None = None, stick_finder: Callable[[], Path | None] = find_stick) -> Saved:
    """Writes the item on the box (raises OSError when that fails), then copies it to the stick when one is
    mounted and writable. The stick never fails the call: it only decides what saved_to says."""
    root = Path(root) if root is not None else default_dir()
    record = {**fields, "received_utc": utc_iso(), "listener": listener, "app_version": app_version(),
              "governor_profile": governor_profile(governor_json), "screenshot": PNG_NAME if png is not None else None}
    item, box_item = write_box(root, record, png)
    saved_to = ["box"]
    try:
        stick = stick_finder()
    except Exception:                                          # a broken lookup never loses the box copy
        stick = None
    if stick is not None and copy_to_stick(box_item, Path(stick)):
        saved_to.append("stick")
    return Saved(item, box_item, saved_to)
