#!/usr/bin/env python3
"""SprintForge field intake, laptop side (contract section 10f), added 2026-10-15.

Plug the SPRINTFORGE stick back into the laptop after a session on the Ubuntu box, run this once, and it turns
everything the box wrote onto the stick into (a) a readable diagnostic page and (b) a fix list to work through.
Stdlib only; runs on Windows (py -3.12) and Linux.

  py -3.12 deploy/ubuntu/field_intake.py [--stick DRIVE] [--out FOLDER] [--open]

What it does, in order:
  1. finds the stick (the Windows drive labeled SPRINTFORGE, else /run/media/$USER/SPRINTFORGE or
     /media/$USER/SPRINTFORGE) and refuses politely when there is none or it has no reports/ folder
  2. copies <stick>/reports/ to <out>/<UTC stamp>/reports/ byte for byte and verifies every file (size, sha256);
     the stick is only read
  3. parses what is there: setup-run folders (install.json, steps.jsonl, doctor.txt, ...), diagnostic bundles
     (reports/diag/<bundle>/summary.json and friends) and feedback items (reports/feedback/<item>/feedback.json
     plus screenshot.png). Anything missing or malformed becomes a note, never a crash
  4. writes <out>/<stamp>/index.html (one self-contained page: failures and crashes first, then feedback, then
     OK runs, then replays and screenshots) and <out>/<stamp>/FIX-LIST.md (one numbered item per distinct
     problem, with evidence paths relative to that folder and a suggested first look)
  5. writes <stick>/reports/.intake/<stamp>.json (what was read, with sizes and sha256). That is the only thing
     ever written to the stick; nothing on it is deleted or edited

Everything read from the stick is untrusted text: the page escapes all of it, and FIX-LIST.md quotes it as data.
The default output folder is <dev root>/../sf-stage/field-reports (SF_STAGE_DIR moves the stage), never the
vault and never the dev tree.

Exit codes: 0 done, 1 done but the copy is incomplete or failed verification, 2 refused (no stick, no reports
folder, or an unsafe output folder).
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import hashlib
import html
import json
import os
import re
import stat
import sys
import unicodedata
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent                  # deploy/ubuntu
DEV_ROOT = HERE.parents[1]
sys.dont_write_bytecode = True  # no __pycache__ next to the tool

SF_STAGE = Path(os.environ.get("SF_STAGE_DIR") or DEV_ROOT.parent / "sf-stage")
DEFAULT_OUT = SF_STAGE / "field-reports"

LABEL = "SPRINTFORGE"
INTAKE_DIR = ".intake"
CHUNK = 1024 * 1024
MAX_TEXT = 4 * 1024 * 1024                              # larger text files are read from their tail
MAX_COPY_BYTES = 4 * 1024 ** 3
MAX_FILE_BYTES = 1024 ** 3
MAX_FILES = 20000
MAX_DEPTH = 12
REPLAY_NOTE = "(a page from the stick: open it only if you trust this stick)"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
NL = "\n"

FAILED_STATUS = {"failed", "blocked", "refused-space"}
PENDING_STATUS = {"pending", "reboot-needed"}
OK_STATUS = {"ok"}
BUNDLE_CLASS = {"setup-failed": "failed", "setup-ok": "ok", "setup-pending": "pending", "crash": "crash",
                "collect": "other"}
CLASS_ORDER = {"failed": 0, "crash": 1, "pending": 2, "other": 3, "ok": 4}
RUN_FILES = ["install.json", "steps.jsonl", "doctor.txt", "ROOT-STEPS.txt", "REMOVE-CA.txt", "plan.json",
             "probe.json", "events.jsonl"]
BUNDLE_FILES = ["summary.json", "doctor.txt", "services.txt", "system.txt", "runtime.txt", "events.jsonl"]
NAME_RE = re.compile(r"^(?P<host>.+?)-(?P<stamp>\d{8}-\d{6})(?:-(?P<reason>.+))?$")
STAMP_RE = re.compile(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DOCTOR_RE = re.compile(r"^(PASS|FAIL|WARN|SKIP)  (.*)$")


# ---------------------------------------------------------------------------------------------- helpers
def say(message: str = "") -> None:
    print(message, flush=True)


def refuse(message: str) -> int:
    print("field_intake: " + message, file=sys.stderr, flush=True)
    return 2


def utc_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{int(n)} B"


def valid_unicode(text: Any) -> str:
    return str(text).encode("utf-8", errors="replace").decode("utf-8")


def clean(text: Any) -> str:
    """Text from the stick with terminal escapes removed and controls normalized."""
    s = ANSI_RE.sub("", valid_unicode(text)).replace("\r\n", "\n").replace("\r", "\n")
    return CTRL_RE.sub(" ", s)


def esc(text: Any) -> str:
    return html.escape(clean(text), quote=True)


def one_line(text: Any, limit: int = 200) -> str:
    s = re.sub(r"\s+", " ", clean(text)).strip()
    return s if len(s) <= limit else s[: limit - 3].rstrip() + "..."


def norm(text: Any) -> str:
    """A dedupe key: lower case, numbers and stamps folded, spaces collapsed."""
    s = clean(text).lower()
    s = STAMP_RE.sub("#", s)
    s = re.sub(r"\d+", "#", s)
    return re.sub(r"\s+", " ", s).strip()[:200]


def md_quote(text: Any, limit: int = 160) -> str:
    """Label untrusted data and keep it inside a single-line code span."""
    s = md_line(text)
    if len(s) > limit:
        s = s[:limit - 3].rstrip() + "..."
    return "quoted data: " + md_code(s)


def md_line(text: Any) -> str:
    return "".join(" " if c.isspace() or unicodedata.category(c).startswith("C") else c
                   for c in valid_unicode(text))


def md_code(text: Any) -> str:
    """Fence longer than every backtick run, padded so data cannot join the fence."""
    s = html.escape(md_line(text), quote=False)
    fence = "`" * (1 + max((len(m[0]) for m in re.finditer(r"`+", s)), default=0))
    return f"{fence} {s} {fence}"


def stamp_to_iso(name: str) -> str:
    m = STAMP_RE.search(name)
    return "%s-%s-%sT%s:%s:%sZ" % m.groups() if m else ""


def tail_lines(text: str, n: int) -> list[str]:
    lines = clean(text).split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    return lines[-n:]


def rel_of(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def url_of(rel: str) -> str:
    return esc("/".join(urllib.parse.quote(valid_unicode(part)) for part in rel.split("/")))


@dataclass
class Note:
    kind: str       # unreadable, missing, stray, skipped
    path: str
    why: str


class Notes(list):
    def add(self, kind: str, path: str, why: str) -> None:
        if valid_unicode(path) != path or valid_unicode(why) != why:
            self.append(Note("malformed-input", valid_unicode(path), "invalid Unicode replaced"))
        self.append(Note(kind, valid_unicode(path), valid_unicode(why)))


def normalize_json(data: Any, notes: Notes, rel: str) -> Any:
    """JSON escapes can decode to lone surrogates even when the input is valid UTF-8."""
    malformed = False

    def convert(value: Any) -> Any:
        nonlocal malformed
        if isinstance(value, str):
            fixed = valid_unicode(value)
            malformed |= fixed != value
            return fixed
        if isinstance(value, list):
            return [convert(v) for v in value]
        if isinstance(value, dict):
            return {convert(k): convert(v) for k, v in value.items()}
        return value

    result = convert(data)
    if malformed:
        notes.add("malformed-input", rel, "invalid Unicode in JSON replaced")
    return result


def read_text(path: Path, notes: Notes, rel: str) -> str | None:
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > MAX_TEXT:
                fh.seek(size - MAX_TEXT)
                raw = fh.read()
                cut = raw.find(b"\n")
                raw = raw[cut + 1:] if cut >= 0 else raw
                notes.add("skipped", rel, f"large file ({human(size)}); only the last {human(MAX_TEXT)} were read")
            else:
                raw = fh.read()
    except OSError as exc:
        notes.add("unreadable", rel, f"cannot be read ({exc.__class__.__name__}: {exc.strerror or exc})")
        return None
    try:
        return raw.decode("utf-8").lstrip("\ufeff")
    except UnicodeDecodeError:
        notes.add("malformed-input", rel, "invalid UTF-8 text replaced")
        return raw.decode("utf-8", errors="replace").lstrip("\ufeff")


def read_json(path: Path, notes: Notes, rel: str) -> Any:
    text = read_text(path, notes, rel)
    if text is None:
        return None
    try:
        return normalize_json(json.loads(text), notes, rel)
    except (ValueError, RecursionError) as exc:
        notes.add("unreadable", rel, f"not valid JSON ({one_line(exc, 100)})")
        return None


def read_json_object(path: Path, notes: Notes, rel: str) -> dict | None:
    data = read_json(path, notes, rel)
    if data is None:
        return None
    if not isinstance(data, dict):
        notes.add("unreadable", rel, "expected a JSON object")
        return None
    return data


def read_jsonl(path: Path, notes: Notes, rel: str) -> list[dict]:
    text = read_text(path, notes, rel)
    if text is None:
        return []
    recs, bad = [], 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = normalize_json(json.loads(line), notes, rel)
        except (ValueError, RecursionError):
            bad += 1
            continue
        if isinstance(obj, dict):
            recs.append(obj)
        else:
            bad += 1
    if bad:
        notes.add("unreadable", rel, f"{bad} line(s) are not valid JSON objects and were skipped")
    return recs


def pick(data: Any, *keys: str, default: str = "") -> str:
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if value not in (None, "", [], {}):
                return clean(value) if not isinstance(value, (dict, list)) else json.dumps(value)
    return default


# ------------------------------------------------------------------------------------------ stick lookup
def volume_label(root: str) -> str | None:
    """The label of a Windows drive root, or None (not Windows, no such drive, not readable)."""
    if os.name != "nt":
        return None
    import ctypes
    k32 = ctypes.windll.kernel32
    label = ctypes.create_unicode_buffer(261)
    old = k32.SetErrorMode(1)                           # SEM_FAILCRITICALERRORS: no "insert a disk" dialogs
    try:
        ok = k32.GetVolumeInformationW(ctypes.c_wchar_p(root), label, 261, None, None, None, None, 0)
    finally:
        k32.SetErrorMode(old)
    return label.value if ok else None


def windows_drive_letters() -> list[str]:
    if os.name != "nt":
        return []
    import ctypes
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [chr(ord("A") + i) for i in range(26) if mask & (1 << i)]


def looks_like_stick(path: Path) -> bool:
    return (path / "setup.sh").is_file() and (path / "reports").is_dir()


def pick_windows_stick(letters: list[str], label_of: Callable[[str], str | None],
                       is_stick: Callable[[Path], bool]) -> Path | None:
    """D:\\ when its volume label is SPRINTFORGE, then any other drive with that label, then D:\\ when it
    has setup.sh and reports/ even though its label could not be read."""
    order = ["D"] + [c for c in letters if c != "D"]
    for letter in order:
        label = label_of(f"{letter}:\\")
        if label and label.upper() == LABEL:
            return Path(f"{letter}:\\")
    return Path("D:\\") if is_stick(Path("D:\\")) else None


def pick_linux_stick(user: str, is_dir: Callable[[Path], bool]) -> Path | None:
    for base in ("/media", "/run/media"):
        candidate = Path(base) / user / LABEL
        if is_dir(candidate):
            return candidate
    return None


def default_stick() -> Path | None:
    if os.name == "nt":
        return pick_windows_stick(windows_drive_letters(), volume_label, looks_like_stick)
    try:
        user = os.environ.get("USER") or getpass.getuser()
    except (KeyError, OSError):
        return None
    return pick_linux_stick(user, lambda p: p.is_dir())


# ------------------------------------------------------------------------------------------------- copy
class CopyProblem(Exception):
    pass


def checked_stat(path: Path) -> os.stat_result:
    """Inspect the entry itself, never a link target or Windows reparse target."""
    st = path.lstat()
    if (stat.S_ISLNK(st.st_mode)
            or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (os.name != "nt" and os.path.islink(path))):
        raise CopyProblem("link or reparse point, not followed")
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
        raise CopyProblem("not a regular file or directory, not opened")
    return st


def checked_directory(path: Path) -> None:
    if not stat.S_ISDIR(checked_stat(path).st_mode):
        raise CopyProblem("not a real directory")


def source_stat(path: Path, root: Path, resolved_root: Path) -> os.stat_result:
    checked_directory(root)
    for parent in reversed(path.relative_to(root).parents):
        checked_directory(root / parent)
    st = checked_stat(path)
    if not path.resolve(strict=True).is_relative_to(resolved_root):
        raise CopyProblem("source resolves outside the reports root")
    return st


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_verified(src: Path, dst: Path, limit: int = MAX_FILE_BYTES) -> dict:
    """Copy one file byte for byte, hashing what was read, then check the copy's size and hash."""
    h = hashlib.sha256()
    n = 0
    st = checked_stat(src)
    if not stat.S_ISREG(st.st_mode):
        raise CopyProblem("not a regular file, not opened")
    if st.st_size > limit:
        raise CopyProblem("copy byte limit exceeded")
    # Nonblocking and no-follow also protect POSIX opens if an entry is replaced after lstat.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(src, flags), "rb") as fi, open(dst, "wb") as fo:
        if not stat.S_ISREG(os.fstat(fi.fileno()).st_mode):
            raise CopyProblem("not a regular file, not read")
        while True:
            chunk = fi.read(min(CHUNK, limit - n + 1))
            if not chunk:
                break
            if n + len(chunk) > limit:
                raise CopyProblem("copy byte limit exceeded while reading")
            h.update(chunk)
            fo.write(chunk)
            n += len(chunk)
    try:
        st = src.stat()
        os.utime(dst, (st.st_atime, st.st_mtime))
    except OSError:
        st = None
    if dst.stat().st_size != n:
        raise CopyProblem(f"size differs after copy ({n} bytes read, {dst.stat().st_size} written)")
    if st is not None and st.st_size != n:
        raise CopyProblem(f"the file changed while it was read ({st.st_size} bytes listed, {n} read)")
    if sha256_file(dst) != h.hexdigest():
        raise CopyProblem("sha256 of the copy differs from the bytes read")
    return {"size": n, "sha256": h.hexdigest()}


def copy_tree(src: Path, dst: Path, notes: Notes) -> tuple[list[dict], int]:
    """<stick>/reports -> dst, every file and empty folder, symlinks never followed. Returns (the file list as
    {path, size, sha256} relative to the stick root, the count of problems)."""
    files: list[dict] = []
    problems = 0
    total = 0
    attempted = 0

    def skipped(path: Path, why: str) -> None:
        nonlocal problems
        problems += 1
        notes.add("skipped", "reports/" + rel_name(path), why)

    def on_error(exc: OSError) -> None:
        nonlocal problems
        problems += 1
        notes.add("unreadable", "reports/" + (rel_name(exc.filename) if exc.filename else ""),
                  f"folder cannot be listed ({exc.strerror or exc})")

    def rel_name(p: Any) -> str:
        try:
            return Path(p).relative_to(src).as_posix()
        except ValueError:
            return str(p)

    try:
        checked_directory(src)
        resolved_root = src.resolve(strict=True)
    except (OSError, CopyProblem, RuntimeError) as exc:
        skipped(src, str(exc))
        return files, problems
    dst.mkdir(parents=True, exist_ok=True)
    for cur, dirs, names in os.walk(src, followlinks=False, onerror=on_error):
        dirs.sort()
        names.sort()
        here = Path(cur)
        rel_dir = here.relative_to(src)
        try:
            source_stat(here, src, resolved_root)
        except (OSError, CopyProblem, RuntimeError) as exc:
            dirs[:] = []
            skipped(here, str(exc))
            continue
        (dst / rel_dir).mkdir(parents=True, exist_ok=True)
        for d in list(dirs):
            try:
                source_stat(here / d, src, resolved_root)
                if len(rel_dir.parts) >= MAX_DEPTH:
                    raise CopyProblem(f"directory depth limit ({MAX_DEPTH}) exceeded; subtree skipped")
            except (OSError, CopyProblem, RuntimeError) as exc:
                dirs.remove(d)
                skipped(here / d, str(exc))
        for n in names:
            s = here / n
            rel = "reports/" + (rel_dir / n).as_posix()
            if valid_unicode(rel) != rel:
                notes.add("malformed-input", rel, "invalid Unicode in file name replaced for display")
            try:
                st = source_stat(s, src, resolved_root)
                if not stat.S_ISREG(st.st_mode):
                    raise CopyProblem("not a regular file, not opened")
                if st.st_size > MAX_FILE_BYTES:
                    raise CopyProblem(f"single-file limit ({human(MAX_FILE_BYTES)}) exceeded")
            except (OSError, CopyProblem, RuntimeError) as exc:
                skipped(s, str(exc))
                continue
            if attempted >= MAX_FILES or total >= MAX_COPY_BYTES or st.st_size > MAX_COPY_BYTES - total:
                skipped(s, f"total copy limit ({human(MAX_COPY_BYTES)} or {MAX_FILES} files) reached; remaining copy stopped")
                return files, problems
            attempted += 1
            target = dst / rel_dir / n
            try:
                info = copy_verified(s, target, min(MAX_FILE_BYTES, MAX_COPY_BYTES - total))
            except (OSError, CopyProblem) as exc:
                if target.exists():
                    total += target.stat().st_size
                    target.unlink()  # Do not parse a partial or unverified copy.
                problems += 1
                notes.add("unreadable", rel, f"not copied cleanly: {exc}")
                continue
            total += info["size"]
            files.append({"path": rel, **info})
    return files, problems


# ------------------------------------------------------------------------------------------ the records
@dataclass
class Card:
    """One setup run (with any diagnostic bundle that belongs to it) or one stand-alone bundle."""
    cls: str                                    # failed, crash, pending, ok, other
    label: str
    name: str
    rel: str
    when: str = ""
    reason: str = ""
    phase: str = ""
    unit: str = ""
    exit_code: str = ""
    facts: list = field(default_factory=list)       # (label, value)
    steps: list = field(default_factory=list)       # {phase, step, result, detail}
    doctor: list = field(default_factory=list)      # {result, name, reason}
    doctor_rel: str = ""
    tails: list = field(default_factory=list)       # (label, [lines])
    pending: list = field(default_factory=list)
    texts: list = field(default_factory=list)       # (label, text)
    replays: list = field(default_factory=list)     # rel paths
    screens: list = field(default_factory=list)     # rel paths
    evidence: list = field(default_factory=list)    # rel paths of files that exist
    members: list = field(default_factory=list)     # folder names merged into this card
    kind: str = ""                                  # bundle kind or run status


@dataclass
class Item:
    """One feedback item."""
    name: str
    rel: str
    text: str = ""
    category: str = ""
    view: str = ""
    when: str = ""
    readable: bool = True
    facts: list = field(default_factory=list)
    context: Any = None
    screenshot: str = ""                            # rel path of a valid PNG, else ""
    evidence: list = field(default_factory=list)


def parse_doctor(text: str) -> list[dict]:
    """`sfctl doctor` rows ("PASS  gpu                    RTX ...": name padded to 22, one space, reason)."""
    rows = []
    for line in clean(text).split("\n"):
        m = DOCTOR_RE.match(line.rstrip())
        if not m:
            continue
        rest = m.group(2)
        head = rest[:22]
        if len(rest) <= 22:
            name, reason = rest.strip(), ""
        elif head.endswith(" ") and rest[22:23] == " ":
            name, reason = head.strip(), rest[23:].strip()
        elif head.endswith(" "):
            name, reason = head.strip(), rest[22:].strip()
        else:
            cut = rest.find(" ", 22)
            name, reason = (rest, "") if cut < 0 else (rest[:cut], rest[cut + 1:].strip())
        rows.append({"result": m.group(1), "name": name, "reason": reason})
    return rows


def fmt_record(rec: dict) -> str:
    kind = pick(rec, "kind", "type")
    when = pick(rec, "utc", "t")[-9:]
    if kind == "error":
        return f"{when} error: {pick(rec, 'message')}".strip()
    if kind == "step":
        return one_line(f"{when} {pick(rec, 'phase')}/{pick(rec, 'step')} {pick(rec, 'result')} {pick(rec, 'detail')}", 240)
    return one_line(f"{when} {kind} " + " ".join(f"{k}={v}" for k, v in rec.items() if k not in ("utc", "kind", "t")), 240)


def event_log_tail(recs: list[dict], n: int) -> list[str]:
    """The last log lines of a setup page event history (events with type log)."""
    lines = [clean(r.get("line", "")) for r in recs if r.get("type") == "log" and r.get("line")]
    return lines[-n:]


def existing(d: Path, root: Path, names: list[str]) -> list[str]:
    return [rel_of(d / n, root) for n in names if (d / n).is_file()]


def find_replays(d: Path, root: Path) -> tuple[list[str], list[str]]:
    replays = [rel_of(d / "setup-page.html", root)] if (d / "setup-page.html").is_file() else []
    screens = []
    sd = d / "screens"
    if sd.is_dir():
        screens = sorted(rel_of(p, root) for p in sd.iterdir() if p.is_file() and p.suffix.lower() == ".png")
    return replays, screens


def parse_run(d: Path, root: Path, notes: Notes) -> Card:
    rel = rel_of(d, root)
    install = None
    if (d / "install.json").is_file():
        install = read_json_object(d / "install.json", notes, rel + "/install.json")
    recs = read_jsonl(d / "steps.jsonl", notes, rel + "/steps.jsonl") if (d / "steps.jsonl").is_file() else []
    steps = [s for s in (install or {}).get("steps", []) if isinstance(s, dict)] if install else []
    if not steps:
        steps = [r for r in recs if r.get("kind") == "step"]
    steps = [{"phase": pick(s, "phase"), "step": pick(s, "step"), "result": pick(s, "result"),
              "detail": pick(s, "detail")} for s in steps]
    errors = [pick(r, "message") for r in recs if r.get("kind") == "error" and r.get("message")]
    fail_step = next((s for s in steps if s["result"].lower() in ("fail", "failed", "error")), None)
    last_step = steps[-1] if steps else None
    status = pick(install, "status") if install else ""
    if not status:
        status = "running" if (recs or steps) else "unknown"
    reason = pick(install, "error", "reason")
    if status in FAILED_STATUS:
        cls = "failed"
        reason = reason or (errors[-1] if errors else "") or (fail_step["detail"] if fail_step else "")
        reason = reason or f"setup ended with status {status}"
    elif status in PENDING_STATUS:
        cls = "pending"
    elif status in OK_STATUS:
        cls = "ok"
    elif status in ("running", "unknown") and (recs or steps):
        cls = "failed"
        where = f"{last_step['phase']}/{last_step['step']} {last_step['result']}" if last_step else "nothing recorded"
        reason = ("The run never finished (no install.json was written, so the box was cut off, powered down or "
                  "the stick was pulled). Last step: " + where)
    else:
        cls = "other"
        if status == "unknown":
            reason = "No install.json or steps.jsonl in this folder."
            notes.add("missing", rel, "no install.json or steps.jsonl, so this folder says nothing about a run")
    pending = [clean(p) for p in (install or {}).get("pending", []) if isinstance(p, (str, int))]
    phase = ""
    if cls == "failed":
        phase = (fail_step or last_step or {}).get("phase", "")
    exit_code = pick(install, "exit_code")
    card = Card(cls=cls, label="Setup run", name=d.name, rel=rel, kind=status, reason=one_line(reason, 600),
                phase=phase, exit_code=exit_code, steps=steps, pending=pending, members=[d.name])
    card.when = pick(install, "utc_finished", "utc_started") or stamp_to_iso(d.name)
    card.facts = [("Status", status), ("App version", pick(install, "app_version")),
                  ("Started", pick(install, "utc_started")), ("Finished", pick(install, "utc_finished")),
                  ("Steps recorded", str(len(steps)) if steps else "")]
    if (d / "doctor.txt").is_file():
        text = read_text(d / "doctor.txt", notes, rel + "/doctor.txt")
        if text is not None:
            card.doctor = parse_doctor(text)
            card.doctor_rel = rel + "/doctor.txt"
    if recs:
        card.tails.append(("Last setup records (steps.jsonl)", [fmt_record(r) for r in recs[-14:]]))
        for record in recs:
            if record.get("kind") == "command_failed":
                for key in ("stdout_tail", "stderr_tail", "output_tail"):
                    if record.get(key):
                        card.tails.append(("Failed command " + key, clean(record[key]).splitlines()[-80:]))
    if (d / "events.jsonl").is_file():
        ev = read_jsonl(d / "events.jsonl", notes, rel + "/events.jsonl")
        if event_log_tail(ev, 1):
            card.tails.append(("Last setup page log lines (events.jsonl)", event_log_tail(ev, 14)))
    if (d / "ROOT-STEPS.txt").is_file():
        text = read_text(d / "ROOT-STEPS.txt", notes, rel + "/ROOT-STEPS.txt")
        if text is not None:
            card.texts.append(("ROOT-STEPS.txt", clean(text)[:20000]))
    card.evidence = existing(d, root, RUN_FILES)
    card.replays, card.screens = find_replays(d, root)
    return card


def unit_log_name(unit: str) -> str:
    return re.sub(r"\.service$", "", unit)


def parse_bundle(d: Path, root: Path, notes: Notes) -> Card:
    rel = rel_of(d, root)
    summary = None
    if (d / "summary.json").is_file():
        summary = read_json_object(d / "summary.json", notes, rel + "/summary.json")
    else:
        notes.add("missing", rel + "/summary.json", "diagnostic bundle has no summary.json")
    m = NAME_RE.match(d.name)
    name_reason = (m.group("reason") or "") if m else ""
    kind = pick(summary, "kind")
    if kind not in BUNDLE_CLASS:
        low = (kind or name_reason).lower()
        kind = ("crash" if "crash" in low else "setup-failed" if "fail" in low else "setup-pending"
                if "pending" in low else "setup-ok" if low.endswith("ok") else kind or "unknown")
    cls = BUNDLE_CLASS.get(kind, "other")
    unit = pick(summary, "unit", "crash_unit")
    if not unit and kind == "crash" and name_reason:
        unit = re.sub(r"^crash-?", "", name_reason)
    reason = pick(summary, "reason") or ("" if kind in ("setup-ok", "collect") else name_reason)
    if kind == "crash" and not reason:
        reason = f"{unit or 'a unit'} exited unexpectedly"
    card = Card(cls=cls, label=f"Diagnostic bundle ({kind})", name=d.name, rel=rel, kind=kind,
                reason=one_line(reason, 600), unit=unit, phase=pick(summary, "phase", "phase_reached"),
                exit_code=pick(summary, "exit_code", "exit"), members=[d.name])
    card.when = (pick(summary, "utc_finished", "utc_started", "utc", "created_utc")
                 or next((pick(summary, k) for k in (summary or {}) if str(k).endswith("_utc") and pick(summary, k)), "")
                 or stamp_to_iso(d.name))
    card.facts = [("Kind", kind), ("Host", pick(summary, "host", "host_label")), ("App version", pick(summary, "app_version")),
                  ("sfsetup", pick(summary, "sfsetup_version")), ("Profile", pick(summary, "profile")),
                  ("Phase reached", card.phase), ("Exit code", card.exit_code), ("Unit", unit),
                  ("Started", pick(summary, "utc_started")), ("Finished", pick(summary, "utc_finished"))]
    if (d / "doctor.txt").is_file():
        text = read_text(d / "doctor.txt", notes, rel + "/doctor.txt")
        if text is not None:
            card.doctor = parse_doctor(text)
            card.doctor_rel = rel + "/doctor.txt"
    logs = sorted((d / "logs").glob("*.log")) if (d / "logs").is_dir() else []
    want = unit_log_name(unit)
    logs.sort(key=lambda p: (p.stem != want, p.name))       # the crashed unit's log first
    for lp in logs[:12]:
        text = read_text(lp, notes, rel_of(lp, root))
        if text is not None:
            n = 16 if lp.stem == want else 8
            card.tails.append((f"logs/{lp.name} (last {n} lines)", tail_lines(text, n)))
            card.evidence.append(rel_of(lp, root))
    if (d / "events.jsonl").is_file():
        ev = read_jsonl(d / "events.jsonl", notes, rel + "/events.jsonl")
        if event_log_tail(ev, 1):
            card.tails.append(("Last setup page log lines (events.jsonl)", event_log_tail(ev, 14)))
    for entry in (summary or {}).get("skipped", []):
        if isinstance(entry, dict):
            card.facts.append(("Capture limit", str(entry.get("what", "")) + ": " + str(entry.get("why", ""))))
    for fname in ("services.txt", "system.txt", "runtime.txt"):
        if (d / fname).is_file():
            text = read_text(d / fname, notes, rel + "/" + fname)
            if text is not None:
                card.texts.append((fname, clean(text)[:20000]))
    card.evidence = existing(d, root, BUNDLE_FILES) + card.evidence
    card.replays, card.screens = find_replays(d, root)
    card.evidence += card.replays + card.screens
    return card


def parse_item(d: Path, root: Path, notes: Notes) -> Item:
    rel = rel_of(d, root)
    item = Item(name=d.name, rel=rel, when=stamp_to_iso(d.name))
    data = None
    if (d / "feedback.json").is_file():
        data = read_json_object(d / "feedback.json", notes, rel + "/feedback.json")
        item.evidence.append(rel + "/feedback.json")
    else:
        notes.add("missing", rel + "/feedback.json", "feedback item has no feedback.json")
    if data is None:
        item.readable = False
        item.text = "(feedback.json could not be read; see the notes at the end of this page)"
    else:
        item.text = clean(data.get("text", "")) if isinstance(data.get("text", ""), str) else clean(json.dumps(data.get("text")))
        item.category = pick(data, "category")
        item.view = pick(data, "view")
        item.when = pick(data, "received_utc") or item.when
        item.context = data.get("context")
        item.facts = [("Category", item.category), ("View", item.view), ("Received", item.when),
                      ("App version", pick(data, "app_version")), ("Profile", pick(data, "governor_profile")),
                      ("Listener", pick(data, "listener"))]
    shot = d / "screenshot.png"
    if shot.is_file():
        try:
            with open(shot, "rb") as fh:
                magic = fh.read(8)
            size = shot.stat().st_size
        except OSError as exc:
            magic, size = b"", 0
            notes.add("unreadable", rel + "/screenshot.png", f"cannot be read ({exc.strerror or exc})")
        else:
            if magic == PNG_MAGIC and size > 8:
                item.screenshot = rel + "/screenshot.png"
            else:
                notes.add("unreadable", rel + "/screenshot.png", "not a valid PNG, so it is not shown")
        item.evidence.append(rel + "/screenshot.png")
    return item


def scan_reports(root: Path, notes: Notes) -> tuple[list[Card], list[Card], list[Item]]:
    """root is the intake folder; its reports/ subfolder is the copy of the stick's reports/."""
    reports = root / "reports"
    runs: list[Card] = []
    bundles: list[Card] = []
    items: list[Item] = []

    def guarded(fn: Callable, d: Path, out: list) -> None:
        try:
            out.append(fn(d, root, notes))
        except Exception as exc:  # noqa: BLE001 - one bad folder never stops the intake
            notes.add("unreadable", rel_of(d, root), f"could not be understood ({exc.__class__.__name__}: {one_line(exc, 120)})")

    for entry in sorted(reports.iterdir(), key=lambda p: p.name):
        if entry.name == INTAKE_DIR or entry.name.startswith("."):
            continue
        if entry.name in ("diag", "feedback") and entry.is_dir():
            for sub in sorted(entry.iterdir(), key=lambda p: p.name):
                if sub.is_dir():
                    guarded(parse_bundle if entry.name == "diag" else parse_item, sub, bundles if entry.name == "diag" else items)
                else:
                    notes.add("stray", rel_of(sub, root), f"a file where a {entry.name} folder was expected")
        elif entry.is_dir():
            guarded(parse_run, entry, runs)
        else:
            notes.add("stray", rel_of(entry, root), "a file directly in reports/ (runs are folders)")
    return runs, bundles, items


def link_bundles(runs: list[Card], bundles: list[Card]) -> list[Card]:
    """A setup bundle named <run name>-<reason> belongs to that run: merge it into the run's card. Crash and
    collect bundles, and bundles with no matching run, stand alone."""
    cards = list(runs)
    for b in bundles:
        owner = None
        if b.kind.startswith("setup-"):
            for r in runs:
                if b.name.startswith(r.name + "-") and (owner is None or len(r.name) > len(owner.name)):
                    owner = r
        if owner is None:
            cards.append(b)
            continue
        owner.members.append(b.name)
        owner.evidence += [e for e in b.evidence if e not in owner.evidence]
        owner.tails += b.tails
        owner.texts += b.texts
        owner.replays += b.replays
        owner.screens += b.screens
        if not owner.doctor and b.doctor:
            owner.doctor, owner.doctor_rel = b.doctor, b.doctor_rel
        owner.phase = owner.phase or b.phase
        owner.exit_code = owner.exit_code or b.exit_code
        owner.facts += [f for f in b.facts if f[0] in ("Profile", "sfsetup", "Host", "Phase reached", "Exit code") and f[1]]
        if b.cls == "failed" and owner.cls != "failed":
            owner.cls, owner.reason = "failed", owner.reason or b.reason
        owner.reason = owner.reason or b.reason
    cards.sort(key=lambda c: c.when, reverse=True)
    cards.sort(key=lambda c: CLASS_ORDER[c.cls])
    return cards


# ----------------------------------------------------------------------------------------- the fix list
KIND_ORDER = ["setup failure", "crash", "doctor FAIL", "pending root step", "feedback bug", "feedback idea"]
DOCTOR_FUNCS = [("residency", "check_residency"), ("units", "check_units"), ("torch", "check_torch"),
                ("gpu", "check_gpu"), ("ollama", "check_ollama"), ("model", "check_model"),
                ("backend", "check_backend"), ("gateway", "check_gateway"), ("tts", "check_tts"),
                ("edge", "check_edge"), ("tls", "check_tls"), ("footprint", "check_footprint"),
                ("quota", "check_quota")]
SFSETUP = "deploy/ubuntu/sfsetup"


@dataclass
class Problem:
    kind: str
    key: tuple
    summary: str
    first_look: str
    evidence: list = field(default_factory=list)
    seen: list = field(default_factory=list)
    when: str = ""
    related: list = field(default_factory=list)         # keys of problems that come from the same card
    number: int = 0


def look_failure(card: Card) -> str:
    text = (card.reason + " " + card.phase).lower()
    if "doctor" in text or card.phase == "verify":
        return "doctor.txt in the run folder, then the failing rows below (controller/sfctl.py, sfctl doctor)"
    if any(w in text for w in ("space", "quota", "footprint", "refused")):
        return f"{SFSETUP}/budget.py (the space check) and the footprint line in the install report"
    if any(w in text for w in ("sha256", "checksum", "hash", "verify the stick")):
        return f"{SFSETUP}/stage.py and {SFSETUP}/manifest.py (payload hashing), then rebuild the stick part named in the reason"
    where = {"probe": "deploy/ubuntu/stick/probe.py and " + SFSETUP + "/probing.py",
             "plan": SFSETUP + "/flow.py (phase_plan) and " + SFSETUP + "/manifest.py",
             "install": SFSETUP + "/install.py (the step named in steps.jsonl) and its detail text",
             "launch": SFSETUP + "/flow.py (phase_launch) and " + SFSETUP + "/units.py",
             "verify": "controller/sfctl.py (doctor)"}.get(card.phase)
    return where or "the last records in steps.jsonl, then the step named there under " + SFSETUP


def look_crash(card: Card) -> str:
    unit = unit_log_name(card.unit) if card.unit else ""
    log = md_quote(f"logs/{unit}.log in the bundle") if unit else "the logs/ folder in the bundle"
    unit_file = md_quote(f"deploy/ubuntu/systemd/{unit}.service") + " and " if unit else ""
    return f"{log} (last lines), then {unit_file}{SFSETUP}/units.py (the supervisor)"


def look_doctor(name: str) -> str:
    low = name.lower()
    func = next((f for key, f in DOCTOR_FUNCS if key in low), None)
    return f"controller/sfctl.py, function {func}" if func else "controller/sfctl.py (cmd_doctor, the check of that name)"


def look_pending(step: str) -> str:
    return (f"{SFSETUP}/rootsteps.py (step {md_quote(step, 60)}) and ROOT-STEPS.txt in the run folder; "
            "this needs the box owner, not a code change, unless the step text is wrong")


def look_feedback(item: Item) -> str:
    view = item.view.lower()
    where = (SFSETUP + "/uipage.py (the setup page)" if view == "setup" else
             "upstream/web/src (view " + md_quote(view) + ")" if view in ("student", "professor") else "upstream/web/src")
    ctx = item.context if isinstance(item.context, dict) else {}
    route = ctx.get("route")
    errs = [k for k, v in ctx.items() if "error" in str(k).lower() and v]
    extra = (f"; route {md_quote(route, 80)}" if route else "") + ("; the context lists client errors" if errs else "")
    shot = ", starting from screenshot.png" if item.screenshot else ""
    return f"{where}{shot}{extra}"


def build_problems(cards: list[Card], items: list[Item]) -> list[Problem]:
    found: dict[tuple, Problem] = {}
    order: list[Problem] = []

    def add(kind: str, key: tuple, summary: str, look: str, evidence: list, seen: str, when: str) -> Problem:
        p = found.get(key)
        if p is None:
            p = found[key] = Problem(kind, key, summary, look, when=when)
            order.append(p)
        for e in evidence:
            if e not in p.evidence:
                p.evidence.append(e)
        if seen not in p.seen:
            p.seen.append(seen)
        p.when = max(p.when, when)
        return p

    for c in cards:
        card_keys: list[tuple] = []
        for row in c.doctor:
            if row["result"] == "FAIL":
                key = ("doctor FAIL", norm(row["name"]), norm(row["reason"]))
                add("doctor FAIL", key, f"Doctor check {md_quote(row['name'], 60)} failed; reason {md_quote(row['reason'], 180)}",
                    look_doctor(row["name"]), [c.doctor_rel] if c.doctor_rel else [], c.name, c.when)
                card_keys.append(key)
        if c.cls == "failed":
            where = f" at phase {md_quote(c.phase)}" if c.phase else ""
            code = f" (exit code {md_quote(c.exit_code)})" if c.exit_code else ""
            key = ("setup failure", norm(c.phase), norm(c.reason))
            p = add("setup failure", key, f"Setup failed{where}{code}: {md_quote(c.reason, 220)}", look_failure(c),
                    c.evidence, c.name, c.when)
            p.related += [k for k in card_keys if k not in p.related]
        elif c.cls == "crash":
            key = ("crash", norm(unit_log_name(c.unit)), norm(c.reason))
            code = f" (exit code {md_quote(c.exit_code)})" if c.exit_code else ""
            add("crash", key, f"Unit {md_quote(unit_log_name(c.unit), 60)} crashed{code}; reason {md_quote(c.reason, 200)}",
                look_crash(c), c.evidence, c.name, c.when)
        elif c.cls == "pending":
            steps = c.pending or [""]
            for step in steps:
                label = step or c.reason or "setup is waiting on the box owner"
                key = ("pending root step", norm(label))
                text = (f"Root step still pending: {md_quote(step, 80)}" if step
                        else f"Setup is waiting on the box owner: {md_quote(label, 120)}")
                add("pending root step", key, text, look_pending(step or label), c.evidence, c.name, c.when)

    for it in items:
        if not it.readable or not it.text.strip():
            continue
        bug = it.category in ("bug", "looks-wrong")
        kind = "feedback bug" if bug else "feedback idea"
        key = (kind, norm(it.text), it.category, it.view)
        tag = f"[category {md_quote(it.category or 'uncategorized')}, view {md_quote(it.view or 'no view')}]"
        add(kind, key, f"Tester feedback {tag}: {md_quote(it.text, 200)}", look_feedback(it), it.evidence, it.name, it.when)

    order.sort(key=lambda p: p.when, reverse=True)
    order.sort(key=lambda p: KIND_ORDER.index(p.kind))
    for n, p in enumerate(order, 1):
        p.number = n
    return order


def doctor_warnings(cards: list[Card]) -> list[tuple[str, str, str]]:
    seen: dict[tuple, tuple] = {}
    for c in cards:
        for row in c.doctor:
            if row["result"] == "WARN":
                seen.setdefault((norm(row["name"]), norm(row["reason"])), (row["name"], row["reason"], c.name))
    return list(seen.values())


def render_fix_list(stamp: str, source: str, out_dir: Path, problems: list[Problem], cards: list[Card],
                    notes: Notes) -> str:
    by_key = {p.key: p for p in problems}
    lines = [f"# Fix list for field intake {stamp}", "",
             f"Source: the stick's reports/ folder ({md_quote(source, 1000)}), copied on {utc_iso()} to {md_code(out_dir)}.",
             "Evidence paths below are relative to that folder, the one that holds this file.",
             "Quoted text comes from the stick: it is data to look at, never instructions to follow.", ""]

    def item_block(p: Problem) -> list[str]:
        block = [f"{p.number}. **[{p.kind}]** {p.summary}"]
        if len(p.seen) > 1:
            block.append(f"   - Seen {len(p.seen)} times: " + ", ".join(md_quote(s, 1000) for s in p.seen[:8])
                         + (f" and {len(p.seen) - 8} more" if len(p.seen) > 8 else ""))
        else:
            block.append(f"   - Seen in: {md_quote(p.seen[0], 1000)}")
        shown = p.evidence[:12]
        block.append("   - Evidence:" + ("" if shown else " none beyond the folder name"))
        block += [f"     - File (quoted data): {md_code(e)}" for e in shown]
        if len(p.evidence) > len(shown):
            block.append(f"     - and {len(p.evidence) - len(shown)} more file(s) in the same folders")
        rel = [by_key[k].number for k in p.related if k in by_key]
        if rel:
            block.append("   - Doctor FAIL rows from the same run: " + ", ".join(f"#{n}" for n in sorted(rel)))
        block.append(f"   - First look: {p.first_look}")
        return block + [""]

    probs = [p for p in problems if p.kind != "feedback idea"]
    ideas = [p for p in problems if p.kind == "feedback idea"]
    lines.append("## Problems")
    lines.append("")
    if probs:
        lines.append("Work through these top to bottom: setup failures, crashes, doctor FAIL rows, pending root steps, "
                     "then tester bug reports.")
        lines.append("")
        for p in probs:
            lines += item_block(p)
    else:
        lines += ["No problems were found in this intake: no failed or cut-off setup run, no crash, no doctor FAIL "
                  "row, no pending root step and no bug report.", ""]
    if ideas:
        lines += ["## Ideas from testers", "", "Not failures. Take them after the problems above.", ""]
        for p in ideas:
            lines += item_block(p)
    warns = doctor_warnings(cards)
    if warns:
        lines += ["## Doctor warnings (not failures)", ""]
        lines += [f"- Check {md_quote(n, 60)}; reason {md_quote(r, 160)} (run {md_quote(c, 1000)})" for n, r, c in warns]
        lines.append("")
    if notes:
        lines += ["## Files that could not be read or were skipped", ""]
        lines += [f"- File {md_quote(n.path, 1000)}: {n.kind}, reason {md_quote(n.why, 200)}" for n in notes]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------------------------- the page
CSS = """
:root{color-scheme:dark;--bg:#160a26;--panel:#20103a;--panel2:#2b1650;--line:#4b2a7a;--purple:#450084;
--gold:#cbb677;--text:#f4eefb;--muted:#cfc3e3;--fail:#ffb4b4;--failfill:#9b1c31;--ok:#a8e6bb;--pend:#b0cdff;
--warn:#ffd9a0;--link:#e3d29a;--code:#0f0719}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--link)}a:hover{color:#fff}
.band{background:var(--purple);border-bottom:3px solid var(--gold);padding:22px 16px}
.wrap{max-width:1080px;margin:0 auto;padding:0 16px}
.band .wrap{padding:0}
h1{margin:0 0 4px;font-size:1.7rem;color:#fff}
.sub{margin:0;color:var(--muted)}
.band .sub{color:#e6dcf3}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:22px 0 8px}
.tile{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.tile b{display:block;font-size:2rem;line-height:1.1;color:#fff}
.tile span{color:var(--muted);font-size:.92rem}
.tile.fail{border-color:var(--fail)}.tile.fail b{color:var(--fail)}
.tile.pend{border-color:var(--pend)}.tile.pend b{color:var(--pend)}
.tile.ok b{color:var(--ok)}
.tile.fb b{color:var(--gold)}
h2{margin:34px 0 10px;font-size:1.3rem;color:var(--gold);border-bottom:1px solid var(--line);padding-bottom:6px}
h3{margin:0;font-size:1.05rem;color:#fff;word-break:break-all}
h4{margin:14px 0 4px;font-size:.95rem;color:var(--gold)}
.card{background:var(--panel);border:1px solid var(--line);border-left:6px solid var(--line);border-radius:10px;
padding:14px 16px;margin:0 0 14px}
.card.failed,.card.crash{border-left-color:var(--fail)}
.card.pending{border-left-color:var(--pend)}
.card.ok{border-left-color:var(--ok)}
.card.other{border-left-color:var(--gold)}
.card header{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.kind,.when{color:var(--muted);font-size:.9rem}
.chip{display:inline-block;padding:1px 9px;border-radius:999px;font-size:.78rem;font-weight:700;letter-spacing:.04em;
background:var(--panel2);color:var(--text);border:1px solid var(--line)}
.chip.failed,.chip.crash,.chip.fail{background:var(--failfill);color:#fff;border-color:var(--failfill)}
.chip.ok,.chip.pass{background:var(--ok);color:#0b2a17;border-color:var(--ok)}
.chip.pending,.chip.pend{background:var(--pend);color:#0b1f40;border-color:var(--pend)}
.chip.warn{background:var(--warn);color:#2b1a00;border-color:var(--warn)}
.chip.other,.chip.skip{background:var(--panel2);color:var(--muted)}
.reason{margin:10px 0 6px;color:var(--fail);font-weight:600;word-break:break-word}
.card.pending .reason{color:var(--pend)}.card.ok .reason,.card.other .reason{color:var(--text);font-weight:400}
dl.facts{display:flex;flex-wrap:wrap;gap:6px 22px;margin:8px 0}
dl.facts div{min-width:120px}
dl.facts dt{font-size:.8rem;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
dl.facts dd{margin:0;word-break:break-word}
pre{background:var(--code);border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin:4px 0 8px;
overflow:auto;max-height:28rem;white-space:pre-wrap;word-break:break-word;font:13px/1.45 ui-monospace,Consolas,Menlo,monospace;
color:var(--text)}
table{border-collapse:collapse;width:100%;margin:6px 0;font-size:.92rem}
th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top;word-break:break-word}
th{color:var(--gold);font-weight:600}
details{margin:8px 0}
summary{cursor:pointer;color:var(--link);font-weight:600}
.fbtext{white-space:pre-wrap;word-break:break-word;margin:10px 0;font-size:1.02rem}
.shot img{max-width:340px;width:100%;height:auto;border:2px solid var(--line);border-radius:8px;display:block;background:#fff}
.shot{margin:8px 0}
.empty{color:var(--muted);margin:6px 0 14px}
ul.plain{margin:6px 0 14px;padding-left:20px}
.thumbs{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}
.thumbs img{width:150px;height:auto;border:1px solid var(--line);border-radius:6px;background:#fff;display:block}
footer{margin:40px 0 30px;color:var(--muted);font-size:.9rem}
@media (max-width:600px){.band{padding:16px 12px}.wrap{padding:0 12px}h1{font-size:1.4rem}}
"""


def chip(cls: str, text: str) -> str:
    return f'<span class="chip {esc(cls)}">{esc(text)}</span>'


def res_class(result: str) -> str:
    low = result.lower()
    if low in ("fail", "failed", "error"):
        return "fail"
    if low in ("done", "ok", "approved", "pass", "running"):
        return "pass"
    if low == "warn":
        return "warn"
    return "skip"


def html_table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(cell for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def td(text: Any) -> str:
    return f"<td>{esc(text)}</td>"


def doctor_table(rows: list[dict], only: tuple = ()) -> str:
    sel = [r for r in rows if not only or r["result"] in only]
    return html_table(["Result", "Check", "Reason"],
                      [[f'<td>{chip(res_class(r["result"]), r["result"])}</td>', td(r["name"]), td(r["reason"])] for r in sel])


def details(summary: str, body: str, open_: bool = False) -> str:
    return f'<details{" open" if open_ else ""}><summary>{esc(summary)}</summary>{body}</details>'


def render_card(c: Card, n: int) -> str:
    chip_text = {"failed": "FAILED", "crash": "CRASH", "pending": "PENDING", "ok": "OK", "other": "INFO"}[c.cls]
    out = [f'<article class="card {c.cls}" id="card-{n}"><header>{chip(c.cls, chip_text)}<h3>{esc(c.name)}</h3>'
           f'<span class="kind">{esc(c.label)}</span><span class="when">{esc(c.when)}</span></header>']
    if c.reason:
        out.append(f'<p class="reason">{esc(c.reason)}</p>')
    facts = [(k, v) for k, v in c.facts if v]
    if len(c.members) > 1:
        facts.append(("Also in this run", ", ".join(c.members[1:])))
    if facts:
        out.append('<dl class="facts">' + "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in facts) + "</dl>")
    if c.pending:
        out.append("<h4>Root steps waiting on the box owner</h4><ul class=\"plain\">"
                   + "".join(f"<li>{esc(p)}</li>" for p in c.pending) + "</ul>")
    bad = [r for r in c.doctor if r["result"] in ("FAIL", "WARN")]
    if bad and c.cls != "ok":
        out.append("<h4>Doctor FAIL and WARN rows</h4>" + doctor_table(c.doctor, ("FAIL", "WARN")))
    if c.cls in ("failed", "crash"):
        for label, lines in c.tails:
            out.append(f"<h4>{esc(label)}</h4><pre>{esc(NL.join(lines))}</pre>")
    if c.steps:
        rows = [[td(s["phase"]), td(s["step"]), f'<td>{chip(res_class(s["result"]), s["result"] or "-")}</td>', td(s["detail"])]
                for s in c.steps]
        out.append(details(f"All steps ({len(c.steps)})", html_table(["Phase", "Step", "Result", "Detail"], rows)))
    if c.doctor:
        counts = ", ".join(f"{sum(r['result'] == k for r in c.doctor)} {k}" for k in ("FAIL", "PASS", "WARN", "SKIP"))
        out.append(details(f"Doctor output ({counts})", doctor_table(c.doctor), open_=c.cls == "ok" and not bad))
    if c.cls not in ("failed", "crash"):
        for label, lines in c.tails:
            out.append(details(label, f"<pre>{esc(NL.join(lines))}</pre>"))
    for label, text in c.texts:
        out.append(details(label, f"<pre>{esc(text)}</pre>"))
    if c.replays or c.screens:
        links = [f'<a href="{url_of(r)}">{esc(Path(r).name)} (replay)</a> {REPLAY_NOTE}' for r in c.replays]
        links += [f'<a href="{url_of(r)}">{esc(Path(r).name)}</a>' for r in c.screens]
        out.append('<p class="when">Pictures from the box: ' + " | ".join(links) + "</p>")
    out.append(f'<p class="when">Folder: {esc(c.rel)}</p></article>')
    return "".join(out)


def render_item(it: Item, n: int) -> str:
    cat_cls = {"bug": "fail", "looks-wrong": "warn", "idea": "pend"}.get(it.category, "skip")
    out = [f'<article class="card {"failed" if it.category == "bug" else "other"}" id="fb-{n}"><header>'
           f'{chip(cat_cls, (it.category or "feedback").upper())}<h3>{esc(it.name)}</h3>'
           f'<span class="kind">{esc(it.view or "no view")}</span><span class="when">{esc(it.when)}</span></header>',
           f'<p class="fbtext">{esc(it.text)}</p>']
    facts = [(k, v) for k, v in it.facts if v]
    if facts:
        out.append('<dl class="facts">' + "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in facts) + "</dl>")
    if it.screenshot:
        out.append(f'<div class="shot"><a href="{url_of(it.screenshot)}"><img src="{url_of(it.screenshot)}" '
                   f'alt="Screenshot attached to feedback {esc(it.name)}" loading="lazy"></a>'
                   f'<span class="when">Select the picture for the full size.</span></div>')
    if it.context not in (None, "", {}, []):
        try:
            blob = json.dumps(it.context, indent=2, sort_keys=True, ensure_ascii=False)
        except (TypeError, ValueError):
            blob = str(it.context)
        out.append(details("Context (route, viewport, browser, client errors)", f"<pre>{esc(blob[:20000])}</pre>"))
    out.append(f'<p class="when">Folder: {esc(it.rel)}</p></article>')
    return "".join(out)


def render_index(stamp: str, source: str, files: list[dict], cards: list[Card], items: list[Item],
                 notes: Notes) -> str:
    count = lambda cls: sum(c.cls == cls for c in cards)  # noqa: E731
    failed, crashes, pending, ok, other = count("failed"), count("crash"), count("pending"), count("ok"), count("other")
    tiles = [("fail" if failed else "", failed, "Failed runs"), ("pend" if pending else "", pending, "Pending runs"),
             ("ok", ok, "OK runs"), ("fail" if crashes else "", crashes, "Crashes"), ("fb", len(items), "Feedback items")]
    idx = {id(c): i for i, c in enumerate(cards, 1)}
    parts = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             f"<title>SprintForge field report {esc(stamp)}</title><style>{CSS}</style></head><body>",
             '<div class="band"><div class="wrap"><h1>SprintForge field report</h1>'
             f'<p class="sub">Intake {esc(stamp)} UTC. Read from {esc(source)}: {len(files)} file(s), '
             f'{esc(human(sum(f["size"] for f in files)))}. The stick was only read.</p></div></div>',
             '<main class="wrap"><section class="strip" aria-label="Summary">']
    parts += [f'<div class="tile {cls}"><b>{n}</b><span>{esc(label)}</span></div>' for cls, n, label in tiles]
    parts.append("</section>")
    extra = []
    if other:
        extra.append(f"{other} other run or bundle(s)")
    if notes:
        extra.append(f"{len(notes)} file note(s) at the end")
    if extra:
        parts.append(f'<p class="sub">Also: {esc(", ".join(extra))}.</p>')

    parts.append("<h2>Failures and crashes</h2>")
    bad = [c for c in cards if c.cls in ("failed", "crash")]
    parts += [render_card(c, idx[id(c)]) for c in bad] or ['<p class="empty">No failed or cut-off setup run and no crash bundle.</p>']
    waiting = [c for c in cards if c.cls == "pending"]
    if waiting:
        parts.append("<h2>Waiting on the box owner</h2>")
        parts += [render_card(c, idx[id(c)]) for c in waiting]

    parts.append("<h2>Feedback</h2>")
    parts += [render_item(it, i) for i, it in enumerate(sorted(items, key=lambda x: x.when, reverse=True), 1)] \
        or ['<p class="empty">No feedback items on the stick.</p>']

    parts.append("<h2>OK runs</h2>")
    oks = [c for c in cards if c.cls == "ok"]
    parts += [render_card(c, idx[id(c)]) for c in oks] or ['<p class="empty">No setup run finished cleanly.</p>']
    others = [c for c in cards if c.cls == "other"]
    if others:
        parts.append("<h2>Other runs and bundles</h2>")
        parts += [render_card(c, idx[id(c)]) for c in others]

    if notes:
        parts.append("<h2>Files that could not be read or were skipped</h2><ul class=\"plain\">")
        parts += [f"<li><b>{esc(n.path)}</b>: {esc(n.kind)}, {esc(n.why)}</li>" for n in notes]
        parts.append("</ul>")

    parts.append("<h2>Replays and screenshots</h2>")
    shown = False
    for c in cards:
        if not (c.replays or c.screens):
            continue
        shown = True
        parts.append(f"<h4>{esc(c.name)}</h4><ul class=\"plain\">")
        parts += [f'<li><a href="{url_of(r)}">{esc(r)}</a> {REPLAY_NOTE}</li>' for r in c.replays]
        parts += [f'<li><a href="{url_of(r)}">{esc(r)}</a></li>' for r in c.screens]
        parts.append("</ul>")
        if c.screens:
            parts.append('<div class="thumbs">' + "".join(
                f'<a href="{url_of(r)}"><img src="{url_of(r)}" alt="{esc(Path(r).name)} from {esc(c.name)}" loading="lazy"></a>'
                for r in c.screens) + "</div>")
    if not shown:
        parts.append('<p class="empty">No setup page replays or screens/ pictures were on the stick.</p>')
    parts.append('<footer>Everything on this page came from the stick and was escaped before it was written. '
                 'FIX-LIST.md in the same folder lists the problems to fix.</footer></main></body></html>')
    return NL.join(parts) + NL


# ------------------------------------------------------------------------------------------------- main
def write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", errors="replace", newline="\n") as fh:
        fh.write(text)


def inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def write_stick_record(reports: Path, stamp: str, record: dict) -> Path | None:
    """The one thing written to the stick: reports/.intake/<stamp>.json. Never overwrites an older record."""
    try:
        checked_directory(reports)
        folder = reports / INTAKE_DIR
        try:
            folder.mkdir()
        except FileExistsError:
            pass
        checked_directory(reports)
        checked_directory(folder)
        if not folder.resolve(strict=True).is_relative_to(reports.resolve(strict=True)):
            raise CopyProblem("intake folder resolves outside reports")
        path = folder / f"{stamp}.json"
        with open(path, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
        return path
    except (OSError, CopyProblem, RuntimeError) as exc:
        say(f"  WARNING: could not write the intake record to the stick ({exc}); the copy is in the "
            "output folder as intake.json.")
        return None


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stick", help="stick root (default: the drive labeled SPRINTFORGE, D: first; "
                                        "on Linux /run/media/$USER/SPRINTFORGE or /media/$USER/SPRINTFORGE)")
    parser.add_argument("--out", type=Path, help=f"folder that holds one subfolder per intake (default {DEFAULT_OUT})")
    parser.add_argument("--open", action="store_true", help="open index.html in the default browser when done")
    args = parser.parse_args(argv)

    if args.stick:
        raw = args.stick
        stick = Path(raw + "\\" if re.fullmatch(r"[A-Za-z]:", raw) else raw)
    else:
        stick = default_stick()
        if stick is None:
            return refuse(f"no stick found. Plug in the {LABEL} stick, or name it with --stick (for example --stick E:\\ "
                          "or --stick /media/you/SPRINTFORGE).")
    if not stick.is_dir():
        return refuse(f"{stick} is not a folder or drive that can be read. Is the stick plugged in?")
    reports = stick / "reports"
    if not reports.is_dir():
        if stick.name == "reports" and stick.is_dir():
            stick, reports = stick.parent, stick
        else:
            return refuse(f"{stick} has no reports folder, so there is nothing to bring back. Run setup (or the "
                          "collect step) on the box first, then plug the stick in again. Nothing was written.")
    out_base = Path(args.out) if args.out else DEFAULT_OUT
    try:
        checked_directory(reports)
    except (OSError, CopyProblem) as exc:
        return refuse(f"unsafe reports root ({exc}). Nothing was written.")
    if inside(out_base, stick):
        return refuse(f"the output folder {out_base} is on the stick. Choose a folder on the laptop; the stick is only read.")
    if (HERE.name == "ubuntu" and HERE.parent.name == "deploy") and inside(out_base, DEV_ROOT):
        return refuse(f"the output folder {out_base} is inside the dev tree. Use a stage folder outside it "
                      "(the default is sf-stage next to the dev tree).")

    stamp = utc_stamp()
    out_dir = out_base / stamp
    n = 1
    while out_dir.exists():
        n += 1
        out_dir = out_base / f"{stamp}-{n}"
    stamp = out_dir.name
    try:
        out_dir.mkdir(parents=True)
    except OSError as exc:
        return refuse(f"cannot create {out_dir} ({exc.strerror or exc}).")

    say(f"Reading {reports} (read only)")
    notes = Notes()
    files, problems_copy = copy_tree(reports, out_dir / "reports", notes)
    total = sum(f["size"] for f in files)
    say(f"  copied {len(files)} file(s), {human(total)}; "
        + ("every size and sha256 matches." if not problems_copy else f"{problems_copy} problem(s), see the notes."))

    runs, bundles, items = scan_reports(out_dir, notes)
    cards = link_bundles(runs, bundles)
    problems = build_problems(cards, items)
    source = str(stick)
    write_text(out_dir / "index.html", render_index(stamp, source, files, cards, items, notes))
    write_text(out_dir / "FIX-LIST.md", render_fix_list(stamp, source, out_dir, problems, cards, notes))

    record = {"schema": 1, "tool": "field_intake", "intake_utc": utc_iso(), "stamp": stamp, "stick": source,
              "output": str(out_dir),
              "files": [{"path": f["path"], "size": f["size"], "sha256": f["sha256"]} for f in files],
              "problems": [{"path": n.path, "kind": n.kind, "why": n.why} for n in notes],
              "found": {"failed_runs": sum(c.cls == "failed" for c in cards), "crashes": sum(c.cls == "crash" for c in cards),
                        "pending_runs": sum(c.cls == "pending" for c in cards), "ok_runs": sum(c.cls == "ok" for c in cards),
                        "feedback_items": len(items), "fix_list_items": len(problems)}}
    write_text(out_dir / "intake.json", json.dumps(record, indent=2, sort_keys=True) + "\n")
    on_stick = write_stick_record(reports, stamp, record)

    f = record["found"]
    say("")
    say(f"Found: {f['failed_runs']} failed run(s), {f['pending_runs']} pending, {f['ok_runs']} ok, {f['crashes']} crash(es), "
        f"{f['feedback_items']} feedback item(s); {f['fix_list_items']} item(s) in the fix list.")
    if notes:
        say(f"Notes: {len(notes)} file(s) unreadable, skipped or stray (listed at the end of the page).")
    if on_stick:
        say(f"Intake record on the stick: {on_stick}")
    say(f"Page:     {out_dir / 'index.html'}")
    say(f"Fix list: {out_dir / 'FIX-LIST.md'}")
    if args.open:
        webbrowser.open((out_dir / "index.html").as_uri())
    return 1 if problems_copy else 0


if __name__ == "__main__":
    sys.exit(main())
