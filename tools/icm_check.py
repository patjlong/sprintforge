"""Check the repository's ICM routing files: size limits, links, stage layout and forbidden names.

    python tools/icm_check.py [--root PATH] [--all-md]

Standard library only. Prints "FAIL <path>:<line> <reason>" for each finding, then a summary line,
"OK <n> files checked" when there are none. Exits 1 on any FAIL, 2 when the root is not a folder.

Checks:
1. Every CONTEXT.md has 80 lines or fewer.
2. Every docs/process/stages/*/references/**/*.md has 200 lines or fewer.
3. Every relative link in CONTEXT.md files, README.md, AGENTS.md, START-HERE.md, REVIEW.md,
   CONTRIBUTING.md, docs/process/**/*.md, docs/architecture/*.md, docs/handbook/**/*.md and
   benchmarks/README.md resolves. Anchors and queries are stripped; http(s):, mailto: and other
   schemes are skipped; links inside code spans and fenced blocks are not links.
4. None of those files contains an em dash (U+2014).
5. Each docs/process/stages/NN-name folder matches ^\\d{2}-[a-z0-9-]+$, the numbers run 01, 02, ...
   with no gap or repeat, and each folder has CONTEXT.md, references/ and output/.
6. No path component under docs/process is a name .gitignore drops (feedback, reports, logs,
   sessions, runtime, field-reports, usb-stage, notes).
7. No CONTEXT.md sits under a shipped prefix (deploy/ubuntu/, upstream/src/, upstream/web/public/,
   config/backgrounds/, config/samples/, config/avatars/), because those trees ship to the box.

With --all-md, check 3 (links only, not check 4) also runs on every other Markdown file in the
repository, except the vendored trees: everything under upstream/ but upstream/CONTEXT.md, and
third_party/. It is a wider audit, not part of CI.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

CONTEXT_MAX = 80
REFERENCE_MAX = 200
EM_DASH = "\u2014"
STAGE_NAME = re.compile(r"^\d{2}-[a-z0-9-]+$")
IGNORED_NAMES = {"feedback", "reports", "logs", "sessions", "runtime", "field-reports", "usb-stage", "notes"}
SHIPPED_PREFIXES = ("deploy/ubuntu/", "upstream/src/", "upstream/web/public/",
                    "config/backgrounds/", "config/samples/", "config/avatars/")
# Folders never walked: version control, environments, caches and build output.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "gateway-venv", ".venv-team",
             ".team", ".mypy_cache", ".pytest_cache"}
SKIP_PATHS = {"runtime", "models", "upstream/models", "upstream/data", "upstream/.venv",
              "upstream/web/dist", "deploy/ubuntu/build"}
LINK = re.compile(r"\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
REF_DEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
CODE_SPAN = re.compile(r"(`+)(.+?)\1")
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def walk(root: Path) -> list[str]:
    """Every file under root as a forward-slash relative path, skipping SKIP_DIRS and SKIP_PATHS."""
    found = []
    for folder, dirs, files in os.walk(root):
        rel = Path(folder).relative_to(root).as_posix()
        rel = "" if rel == "." else rel + "/"
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and rel + d not in SKIP_PATHS)
        found.extend(rel + name for name in sorted(files))
    return found


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def link_targets(lines: list[str]):
    """Yield (line number, target) for every Markdown link outside code spans and fenced blocks."""
    fence = None
    for number, line in enumerate(lines, 1):
        opened = FENCE.match(line)
        if fence:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
                fence = None
            continue
        if opened:
            fence = opened.group(1)
            continue
        text = CODE_SPAN.sub(lambda m: " " * len(m.group(0)), line)
        targets = [m.group(1) for m in LINK.finditer(text)]
        ref = REF_DEF.match(text)
        if ref:
            targets.append(ref.group(1))
        for target in targets:
            yield number, target.strip("<>")


def check_link(root: Path, source: str, target: str) -> str | None:
    """Return a reason when a relative link does not resolve, else None."""
    if not target or target.startswith("#") or SCHEME.match(target):
        return None
    path = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if not path:
        return None
    base = root if path.startswith("/") else (root / source).parent
    resolved = Path(os.path.normpath(base / path.lstrip("/")))
    try:
        resolved.relative_to(root)
    except ValueError:
        return f"link leaves the repository: {target}"
    if not resolved.exists():
        return f"broken link: {target}"
    return None


ENTRY_FILES = ("README.md", "AGENTS.md", "START-HERE.md", "REVIEW.md", "CONTRIBUTING.md",
               "benchmarks/README.md")


def linked_files(files: list[str]) -> list[str]:
    """The files whose links and characters are checked (checks 3 and 4)."""
    chosen = []
    for rel in files:
        name = rel.rsplit("/", 1)[-1]
        if (name == "CONTEXT.md" or rel in ENTRY_FILES
                or (rel.startswith(("docs/process/", "docs/handbook/")) and rel.endswith(".md"))
                or re.fullmatch(r"docs/architecture/[^/]+\.md", rel)):
            chosen.append(rel)
    return chosen


def other_markdown(files: list[str], chosen: list[str]) -> list[str]:
    """Every other non-vendored Markdown file, for --all-md (links only)."""
    skip = set(chosen)
    return [rel for rel in files
            if rel.lower().endswith(".md") and rel not in skip
            and not rel.startswith(("upstream/", "third_party/"))]


def check_stages(root: Path, files: list[str]) -> list[tuple[str, int, str]]:
    findings = []
    stages = root / "docs" / "process" / "stages"
    if not stages.is_dir():
        return findings
    numbers = []
    for entry in sorted(stages.iterdir()):
        if not entry.is_dir():
            continue
        rel = f"docs/process/stages/{entry.name}"
        if not STAGE_NAME.match(entry.name):
            findings.append((rel, 0, "stage folder name must match NN-name (lowercase, digits, hyphens)"))
            continue
        numbers.append((int(entry.name[:2]), rel))
        if not (entry / "CONTEXT.md").is_file():
            findings.append((rel, 0, "stage folder has no CONTEXT.md"))
        for sub in ("references", "output"):
            if not (entry / sub).is_dir():
                findings.append((rel, 0, f"stage folder has no {sub}/"))
    for expected, (number, rel) in enumerate(sorted(numbers), 1):
        if number != expected:
            findings.append((rel, 0, f"stage numbers must run 01, 02, ... without gaps or repeats; "
                                     f"expected {expected:02d} here"))
            break
    return findings


def check_ignored_names(root: Path) -> list[tuple[str, int, str]]:
    findings = []
    process = root / "docs" / "process"
    if not process.is_dir():
        return findings
    for folder, dirs, files in os.walk(process):
        for name in sorted(dirs) + sorted(files):
            if name.lower() in IGNORED_NAMES:
                rel = (Path(folder) / name).relative_to(root).as_posix()
                findings.append((rel, 0, f"'{name}' is dropped by .gitignore; rename it"))
    return findings


def check(root: Path, all_md: bool = False) -> tuple[list[tuple[str, int, str]], int]:
    """Run every check. Returns (findings as (path, line, reason), number of files checked).
    With all_md, also link-check every other non-vendored Markdown file."""
    root = root.resolve()
    files = walk(root)
    findings: list[tuple[str, int, str]] = []
    checked: set[str] = set()
    for rel in files:
        if rel.rsplit("/", 1)[-1] != "CONTEXT.md":
            continue
        checked.add(rel)
        count = len(read_lines(root / rel))
        if count > CONTEXT_MAX:
            findings.append((rel, CONTEXT_MAX + 1, f"CONTEXT.md has {count} lines (max {CONTEXT_MAX})"))
        if rel.startswith(SHIPPED_PREFIXES):
            findings.append((rel, 0, "CONTEXT.md under a shipped prefix would ship to the box; move it up"))
    for rel in files:
        if re.fullmatch(r"docs/process/stages/[^/]+/references/.+\.md", rel):
            checked.add(rel)
            count = len(read_lines(root / rel))
            if count > REFERENCE_MAX:
                findings.append((rel, REFERENCE_MAX + 1, f"reference has {count} lines (max {REFERENCE_MAX})"))
    chosen = linked_files(files)
    for rel in chosen:
        checked.add(rel)
        lines = read_lines(root / rel)
        for number, line in enumerate(lines, 1):
            if EM_DASH in line:
                findings.append((rel, number, "em dash (U+2014); use a colon, comma or parentheses"))
        for number, target in link_targets(lines):
            reason = check_link(root, rel, target)
            if reason:
                findings.append((rel, number, reason))
    if all_md:
        for rel in other_markdown(files, chosen):
            checked.add(rel)
            for number, target in link_targets(read_lines(root / rel)):
                reason = check_link(root, rel, target)
                if reason:
                    findings.append((rel, number, reason))
    findings.extend(check_stages(root, files))
    findings.extend(check_ignored_names(root))
    return findings, len(checked)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check ICM routing files (CONTEXT.md, the entry files, "
                                                 "docs/process, docs/handbook).")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]),
                        help="repository root (default: the folder above tools/)")
    parser.add_argument("--all-md", action="store_true",
                        help="also link-check every other non-vendored Markdown file")
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"FAIL {args.root}:0 root is not a folder")
        return 2
    findings, count = check(root, all_md=args.all_md)
    for path, line, reason in findings:
        print(f"FAIL {path}:{line} {reason}")
    if findings:
        print(f"{len(findings)} FAIL, {count} files checked")
        return 1
    print(f"OK {count} files checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
