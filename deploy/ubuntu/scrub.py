#!/usr/bin/env python3
"""Private-marker scrub for the SprintForge box export (deploy/ubuntu), added 2026-10-13.

Nothing that names Pat, his vault, the Mac mini, a key or a token may leave the laptop (plan "Strip
and scrub", CONTRACT.md 10d). This scans files, folders and the members of .tar files and lists every
hit as path:line (binary files as path:@offset). Text files are read line by line. Binary files are
searched for the literal markers only, and their names are checked for photos of real people.

Usage:
  python deploy/ubuntu/scrub.py PATH [PATH ...] [--names-only PATH ...] [--exceptions FILE] [--json]
Exit 0 clean, 1 findings, 2 usage error or a bad exceptions file.

Exceptions: deploy/ubuntu/scrub_exceptions.txt (used when present, or --exceptions FILE). One reviewed
exception per line, "path glob | term | reason", optionally followed by "| contains: <text>". The glob
matches the path relative to the scanned root (for a tar, the member path) or any trailing part of it,
so a dist line written as "assets/*.js" holds both inside the export (dist/assets/...) and when
build_dist.py scans the dist alone. The term is a term id below, "token-like" or "face-name". The
reason is required. With "contains:", the exception only covers text lines that hold that exact text
(added 2026-10-14), so a reviewed default does not also excuse a new hard-coded use in the same file;
it never covers a binary match or a file name. The only built-in exception is the 11434 default in
config/models.json (contract section 5).
build_dist.py and build_usb.py import scan_paths() so every gate uses the same terms.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

HERE = Path(__file__).resolve().parent
DEFAULT_EXCEPTIONS = HERE / "scrub_exceptions.txt"

# (term id, pattern). Term ids are what the exceptions file names. Matching ignores case.
TERMS: list[tuple[str, re.Pattern]] = [
    ("patrick-long", re.compile(r"patrick[-_ ]long", re.I)),
    ("pat_avatar", re.compile(r"pat_avatar", re.I)),
    ("pat-long", re.compile(r"pat-long", re.I)),
    ("jaxon", re.compile(r"jaxon", re.I)),
    ("C:\\Users", re.compile(r"\b[a-z]:(?:\\\\|\\|/)users(?:\\\\|\\|/)", re.I)),
    ("/mnt/c/Users", re.compile(r"/mnt/[a-z]/users/", re.I)),
    ("tailnet-address", re.compile(r"(?<!\d)100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?!\d)")),
    ("OneDrive", re.compile(r"onedrive", re.I)),
    (".koda", re.compile(r"\.koda", re.I)),
    ("11434", re.compile(r"(?<!\d)11434(?!\d)")),
    ("mini-token", re.compile(r"mini-token", re.I)),
    ("id_ed25519", re.compile(r"id_ed25519", re.I)),
    ("BEGIN PRIVATE KEY", re.compile(r"BEGIN (?:[A-Z]+ )?PRIVATE KEY")),
    # Not in the plan's list, added here: the dev folder name and the vault name are private paths too.
    ("pat-avatar-brainstorm", re.compile(r"pat-avatar-brainstorm", re.I)),
    ("Brain Vault", re.compile(r"brain vault", re.I)),
]
TERM_IDS = {t for t, _ in TERMS} | {"token-like", "face-name"}

# Built-in exceptions: (path glob, term id, line regex). Kept to what the contract itself requires.
BUILTIN_EXCEPTIONS = [
    ("config/models.json", "11434", re.compile(r'"ollama_url"\s*:\s*"http://127\.0\.0\.1:11434"')),
]

# A long hex or base64-looking literal within a few characters of a secret-ish word, or a literal that
# carries a well-known token prefix anywhere.
SECRET_WORD = re.compile(r"(?:\b|_)(?:token|api[_-]?key|secret|passw(?:or)?d|bearer|private[_-]?key|access[_-]?key|key)\b", re.I)
CANDIDATE = re.compile(r"[A-Za-z0-9+/_\-]{24,}={0,2}")
HEX = re.compile(r"[0-9a-fA-F]{32,}")
PREFIXED_TOKEN = re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat|hf|sk|sk-ant|xox[abp]|AKIA)[_-][A-Za-z0-9_\-]{20,}")

# Binary files whose names look like photos or recordings of real people.
MEDIA_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp", ".tif", ".tiff",
                  ".mp4", ".mov", ".webm", ".avi", ".mkv", ".m4v", ".wav", ".mp3", ".m4a", ".flac", ".ogg",
                  ".npz", ".npy", ".pkl", ".pt", ".pth"}
FACE_NAME = re.compile(
    r"(?:^|[^a-z0-9])(?:pat|patrick|jaxon)(?:[^a-z0-9]|$)"
    r"|img_\d{3,}|pxl_\d{6,}|dsc[_f]?\d{3,}|mvimg_\d+|selfie|headshot|webcam|real[-_ ]?(?:face|person)",
    re.I)

BINARY_SCAN_LIMIT = 64 * 1024 * 1024  # bytes; larger binaries get a name check only
LITERAL_BINARY_TERMS = [(t, p) for t, p in TERMS]


@dataclass(frozen=True)
class Finding:
    path: str      # relative path, or "<tar name>!<member>"
    where: str     # "12" for a line, "@4096" for a binary offset, "name" for a file name
    term: str
    excerpt: str

    def render(self) -> str:
        return f"{self.path}:{self.where}: {self.term}: {self.excerpt}"


@dataclass(frozen=True)
class Exception_:
    glob: str
    term: str
    reason: str
    contains: str = ""   # when set, only text lines holding this exact text are excused


def load_exceptions(path: Path | None) -> list[Exception_]:
    """Reads 'path glob | term | reason [| contains: text]' lines. Raises ValueError on a malformed line."""
    if path is None or not path.exists():
        return []
    out: list[Exception_] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) not in (3, 4) or not all(parts):
            raise ValueError(f"{path.name}:{number}: expected 'path glob | term | reason [| contains: text]' "
                             "with a reason")
        if parts[1] not in TERM_IDS:
            raise ValueError(f"{path.name}:{number}: unknown term {parts[1]!r}")
        contains = ""
        if len(parts) == 4:
            key, _, contains = parts[3].partition(":")
            contains = contains.strip()
            if key.strip().lower() != "contains" or not contains:
                raise ValueError(f"{path.name}:{number}: the fourth field must be 'contains: <text>'")
        out.append(Exception_(parts[0].replace("\\", "/"), parts[1], parts[2], contains))
    return out


def _tails(path: str) -> list[str]:
    """The path and every trailing part of it: 'dist/assets/a.js', 'assets/a.js', 'a.js'. An exception
    written as 'assets/a.js' then holds whether the dist is scanned alone (build_dist.py) or inside the export."""
    parts = path.split("/")
    return ["/".join(parts[i:]) for i in range(len(parts))]


def _excused(rel: str, term: str, line: str, exceptions: list[Exception_]) -> bool:
    member = rel.split("!", 1)[-1]
    for glob, t, line_re in BUILTIN_EXCEPTIONS:
        if t == term and fnmatch.fnmatchcase(member, glob) and line_re.search(line):
            return True
    return any(e.term == term and (not e.contains or (line and e.contains in line))
               and any(fnmatch.fnmatchcase(p, e.glob) for p in _tails(member))
               for e in exceptions)


def _entropy(text: str) -> float:
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    return -sum(c / len(text) * math.log2(c / len(text)) for c in counts.values())


def looks_like_secret(text: str) -> bool:
    if HEX.fullmatch(text):
        return any(c.isdigit() for c in text) and any(c.isalpha() for c in text)
    has_classes = any(c.isdigit() for c in text) and any(c.isupper() for c in text) and any(c.islower() for c in text)
    return len(text) >= 24 and has_classes and _entropy(text) >= 3.5


def token_hits(line: str) -> Iterator[str]:
    seen: set[str] = set()
    for word in SECRET_WORD.finditer(line):
        window = line[word.end(): word.end() + 48]
        for cand in CANDIDATE.finditer(window):
            if looks_like_secret(cand.group(0)) and cand.group(0) not in seen:
                seen.add(cand.group(0))
                yield cand.group(0)
    for m in PREFIXED_TOKEN.finditer(line):
        if any(c.isdigit() for c in m.group(0)) and m.group(0) not in seen:
            seen.add(m.group(0))
            yield m.group(0)


def _mask(text: str) -> str:
    return text if len(text) <= 8 else text[:4] + "..." + text[-2:]


def _is_binary(head: bytes) -> bool:
    return b"\0" in head[:8192]


def scan_text(rel: str, data: bytes, exceptions: list[Exception_]) -> list[Finding]:
    found: list[Finding] = []
    text = data.decode("utf-8", errors="replace")
    for number, line in enumerate(text.splitlines(), 1):
        for term, pattern in TERMS:
            m = pattern.search(line)
            if m and not _excused(rel, term, line, exceptions):
                found.append(Finding(rel, str(number), term, line.strip()[:120]))
        for secret in token_hits(line):
            if not _excused(rel, "token-like", line, exceptions):
                found.append(Finding(rel, str(number), "token-like", _mask(secret)))
    return found


def scan_binary(rel: str, data: bytes, exceptions: list[Exception_]) -> list[Finding]:
    found: list[Finding] = []
    text = data.decode("latin-1")
    for term, pattern in LITERAL_BINARY_TERMS:
        m = pattern.search(text)
        if m and not _excused(rel, term, "", exceptions):
            found.append(Finding(rel, f"@{m.start()}", term, "(binary)"))
    return found


def scan_name(rel: str, exceptions: list[Exception_], binary: bool | None = None) -> list[Finding]:
    found: list[Finding] = []
    name = rel.rsplit("/", 1)[-1].rsplit("!", 1)[-1]
    for term, pattern in TERMS:
        if pattern.search(rel.split("!", 1)[-1]) and not _excused(rel, term, "", exceptions):
            found.append(Finding(rel, "name", term, name))
    media = Path(name).suffix.lower() in MEDIA_SUFFIXES
    if (media or binary) and FACE_NAME.search(Path(name).stem) and not _excused(rel, "face-name", "", exceptions):
        found.append(Finding(rel, "name", "face-name", name))
    return found


def scan_blob(rel: str, data: bytes, exceptions: list[Exception_], size: int | None = None) -> list[Finding]:
    binary = _is_binary(data)
    found = scan_name(rel, exceptions, binary)
    if binary:
        if (size if size is not None else len(data)) <= BINARY_SCAN_LIMIT:
            found += scan_binary(rel, data, exceptions)
    else:
        found += scan_text(rel, data, exceptions)
    return found


def longpath(path: Path) -> Path:
    """Extended-length form on Windows, so deep trees under a long folder still open past MAX_PATH."""
    s = os.path.abspath(str(path))
    if os.name == "nt" and not s.startswith("\\\\"):
        s = "\\\\?\\" + s
    return Path(s)


def _walk(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            yield Path(dirpath) / name


def scan_tar(path: Path, label: str, exceptions: list[Exception_]) -> list[Finding]:
    found: list[Finding] = []
    with tarfile.open(path, "r:*") as tar:
        for member in tar:
            rel = f"{label}!{member.name}"
            if member.issym() or member.islnk():
                found.append(Finding(rel, "name", "link", f"links are not allowed in the app tar ({member.linkname})"))
                continue
            if not member.isfile():
                continue
            fh = tar.extractfile(member)
            data = fh.read(BINARY_SCAN_LIMIT + 1) if fh else b""
            found += scan_blob(rel, data, exceptions, member.size)
    return found


def scan_paths(paths: Iterable[Path | tuple[Path, str]], exceptions: list[Exception_] | None = None,
               names_only: Iterable[Path] = ()) -> list[Finding]:
    """Scans each path (folder, file or .tar). Reported paths are relative to the given folder; a
    (folder, prefix) pair reports them as prefix + relative path (for example "setup/sfsetup/")."""
    exceptions = exceptions or []
    found: list[Finding] = []
    for entry in paths:
        base, prefix = entry if isinstance(entry, tuple) else (entry, "")
        base = longpath(Path(base))
        if base.is_dir():
            for f in _walk(base):
                rel = prefix + f.relative_to(base).as_posix()
                if f.suffix == ".tar":
                    found += scan_tar(f, rel, exceptions)
                    continue
                size = f.stat().st_size
                with f.open("rb") as fh:
                    data = fh.read(BINARY_SCAN_LIMIT + 1)
                found += scan_blob(rel, data, exceptions, size)
        elif base.suffix == ".tar":
            found += scan_tar(base, base.name, exceptions)
        elif base.is_file():
            found += scan_blob(base.name, base.read_bytes(), exceptions)
    for base in names_only:
        base = longpath(Path(base))
        if not base.exists():
            continue
        files = _walk(base) if base.is_dir() else [base]
        for f in files:
            rel = f.relative_to(base).as_posix() if base.is_dir() else f.name
            found += scan_name(f"{base.name}/{rel}" if base.is_dir() else rel, exceptions,
                               f.suffix.lower() in MEDIA_SUFFIXES)
    return found


def summarize(findings: list[Finding]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in findings:
        counts[f.term] = counts.get(f.term, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan a SprintForge export for private markers.")
    parser.add_argument("paths", nargs="*", type=Path, help="folders, files or .tar files to scan")
    parser.add_argument("--names-only", nargs="*", type=Path, default=[], help="check file names only (payload)")
    parser.add_argument("--exceptions", type=Path, default=None, help=f"default: {DEFAULT_EXCEPTIONS.name} when present")
    parser.add_argument("--json", action="store_true", help="print the findings as JSON")
    args = parser.parse_args(argv)
    if not args.paths and not args.names_only:
        parser.print_usage()
        return 2
    try:
        exceptions = load_exceptions(args.exceptions or DEFAULT_EXCEPTIONS)
    except ValueError as exc:
        print(f"scrub: bad exceptions file: {exc}", file=sys.stderr)
        return 2
    findings = scan_paths(args.paths, exceptions, args.names_only)
    if args.json:
        print(json.dumps([f.__dict__ for f in findings], indent=2))
    else:
        for f in findings:
            print(f.render())
        print(f"scrub: {len(findings)} finding(s)" + (f" {summarize(findings)}" if findings else ", clean"))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
