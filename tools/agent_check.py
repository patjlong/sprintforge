"""Check that the repository's entry files and agent instructions agree with each other.

    python tools/agent_check.py [--root PATH] [--today YYYY-MM-DD]

Standard library only, and fast (it reads a few dozen Markdown and YAML files). Prints
"FAIL <path>:<line> <rule> <reason>" for each failure, "WARN ..." for advice and "NOTE ..." for a rule
it skipped, then a summary line, "OK <n> files checked" when nothing failed. Exits 1 on any FAIL
(warnings alone exit 0), 2 when the root is not a folder. The same style as tools/icm_check.py.

Rules:
R1 Superseded branch names (SUPERSEDED and SUPERSEDED_PATTERNS, and BASE_ONLY when the line is about a PR base) do not appear
   in AGENTS.md, CLAUDE.md, CONTEXT.md, START-HERE.md, CONTRIBUTING.md, any CONTEXT.md or any file
   under .agents/skills/, except under docs/archive/ or on a line that says "history".
R2 A cross-file date claim, "<file> ... as of|updated|last updated YYYY-MM-DD" on one line, equals the
   "Updated YYYY-MM-DD" header near the top of that file. The file is a Markdown link or a backticked
   path ending in .md. Checked in the R1 files plus README.md, REVIEW.md and docs/handbook/. A target
   with no header is a WARN. Lines that say "history" are skipped.
R3 Every .agents/skills/<folder>/ has a SKILL.md whose front matter has name equal to <folder> and a
   non-empty description.
R4 CLAUDE.md has 10 lines or fewer and links AGENTS.md and CONTEXT.md.
R5 Every docs/handbook/*.md and docs/handbook/how-to/*.md is linked from docs/handbook/README.md,
   and README.md and CONTEXT.md both link that index.
R6 Every command in the fenced blocks of the CONTRIBUTING.md "Tests" section appears verbatim
   (spaces collapsed) in some .github/workflows/*.yml, so the documented commands are the CI commands.
R7 WARN only: an "Updated YYYY-MM-DD" header in an entry file (ENTRY_FILES) more than 30 days before
   --today. The default for --today is the date of the last commit, so CI results do not change with
   the calendar; without git it is today's date.
R8 The "Release-pinned files" list in controller/CONTEXT.md equals the release_pinned list plus the
   release_pinned_prefixes list in .github/review-rules.yml. That file is JSON with whole-line # comments
   and is read with the same loader tools/pr_review.py uses (tools/data_scan.py load_rules_file); a plain
   YAML file (block or inline list) is read line by line instead. Skipped with a NOTE when it is absent.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_scan  # noqa: E402  (a sibling file in tools/, standard library only; owns the review-rules loader)

ROOT_ENTRY = ("AGENTS.md", "CLAUDE.md", "CONTEXT.md", "START-HERE.md", "CONTRIBUTING.md")
ENTRY_FILES = ROOT_ENTRY + ("README.md", "REVIEW.md", "docs/handbook/README.md", "docs/team/STATUS.md")
SUPERSEDED = ("integrate/2026-10-26-box-robustness",)
# Match the obsolete Sprint 3 class-server integration branch by shape.
SUPERSEDED_PATTERNS = (re.compile(r"\bsprint3/[a-z0-9]+-server\b"),)
BASE_ONLY = ("codex/teammate-usb-handoff",)  # still a branch, but never a PR base
ARCHIVE = "docs/archive/"
HANDBOOK = "docs/handbook/"
HANDBOOK_INDEX = "docs/handbook/README.md"
CLAUDE_MAX = 10
STALE_DAYS = 30
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "gateway-venv", ".venv-team",
             ".team", ".mypy_cache", ".pytest_cache", "third_party"}
SKIP_PATHS = {"runtime", "models", "upstream/models", "upstream/data", "upstream/.venv",
              "upstream/web/dist", "deploy/ubuntu/build"}

HISTORY = re.compile(r"\bhistory\b", re.IGNORECASE)
BASE_CONTEXT = re.compile(r"--base\b|\bbase\b|\bPRs?\b|pull request", re.IGNORECASE)
DATE_CLAIM = re.compile(r"\b(as of|last updated|updated)\s+(\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)
MD_REF = re.compile(r"\]\(\s*<?([^)\s>#]+\.md)(?:#[^)\s>]*)?>?\s*\)|`([^`\s]+\.md)`")
HEADER = re.compile(r"^\s*(?:>\s*)?Updated\s+(\d{4}-\d{2}-\d{2})\b")
HEADER_LINES = 15
LINK = re.compile(r"\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
BACKTICKED = re.compile(r"`([^`]+)`")
PINNED_KEY = re.compile(r"^(\s*)(\w*pinned\w*)\s*:\s*(.*?)\s*$")
JSON_PIN_KEYS = ("release_pinned", "release_pinned_prefixes")

Finding = tuple  # (level, path, line, rule, reason)


def walk(root: Path) -> list[str]:
    """Every file under root as a forward-slash relative path, skipping caches, builds and vendored trees."""
    found = []
    for folder, dirs, files in os.walk(root):
        rel = Path(folder).relative_to(root).as_posix()
        rel = "" if rel == "." else rel + "/"
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and rel + d not in SKIP_PATHS)
        found.extend(rel + name for name in sorted(files))
    return found


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def outside_fences(lines: list[str]):
    """Yield (line number, line) for every line outside fenced code blocks."""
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
        yield number, line


def link_paths(root: Path, source: str, lines: list[str]) -> set[str]:
    """Repository-relative paths of every relative Markdown link in the file, outside fenced blocks."""
    found = set()
    for _number, line in outside_fences(lines):
        for match in LINK.finditer(line):
            target = match.group(1).strip("<>")
            if not target or target.startswith("#") or SCHEME.match(target):
                continue
            path = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if not path:
                continue
            base = root if path.startswith("/") else (root / source).parent
            resolved = Path(os.path.normpath(base / path.lstrip("/")))
            try:
                found.add(resolved.relative_to(root).as_posix())
            except ValueError:
                continue
    return found


def r1_files(files: list[str]) -> list[str]:
    chosen = []
    for rel in files:
        if rel.startswith(ARCHIVE):
            continue
        if (rel in ROOT_ENTRY or rel.rsplit("/", 1)[-1] == "CONTEXT.md"
                or (rel.startswith(".agents/skills/") and rel.endswith(".md"))):
            chosen.append(rel)
    return chosen


def check_superseded(root: Path, files: list[str]) -> list[Finding]:
    findings = []
    for rel in r1_files(files):
        for number, line in enumerate(read_lines(root / rel), 1):
            if HISTORY.search(line):
                continue
            names = [name for name in SUPERSEDED if name in line]
            names += [m.group(0) for pattern in SUPERSEDED_PATTERNS for m in pattern.finditer(line)]
            for name in names:
                findings.append(("FAIL", rel, number, "R1", f"superseded branch name '{name}'; the PR base is "
                                 "in CONTRIBUTING.md section 1 (mark the line 'history' if it is a record)"))
            for name in BASE_ONLY:
                if name in line and BASE_CONTEXT.search(line):
                    findings.append(("FAIL", rel, number, "R1", f"'{name}' named as a PR base; the PR base is in "
                                     "CONTRIBUTING.md section 1"))
    return findings


def updated_header(path: Path) -> str | None:
    try:
        lines = read_lines(path)[:HEADER_LINES]
    except OSError:
        return None
    for line in lines:
        match = HEADER.match(line)
        if match:
            return match.group(1)
    return None


def resolve_ref(root: Path, source: str, target: str, backticked: bool) -> Path | None:
    candidates = [(root / source).parent / target]
    if backticked:
        candidates.insert(0, root / target)
    for candidate in candidates:
        resolved = Path(os.path.normpath(candidate))
        if resolved.is_file():
            return resolved
    return None


def check_date_claims(root: Path, files: list[str]) -> list[Finding]:
    findings = []
    scope = set(r1_files(files))
    scope.update(rel for rel in files if rel in ("README.md", "REVIEW.md")
                 or (rel.startswith(HANDBOOK) and rel.endswith(".md")))
    for rel in sorted(scope):
        for number, line in outside_fences(read_lines(root / rel)):
            if HISTORY.search(line):
                continue
            refs = list(MD_REF.finditer(line))
            for claim in DATE_CLAIM.finditer(line):
                before = [ref for ref in refs if ref.end() <= claim.start()]
                if not before:
                    continue
                ref = before[-1]
                target = ref.group(1) or ref.group(2)
                resolved = resolve_ref(root, rel, target, backticked=ref.group(2) is not None)
                if resolved is None or resolved == (root / rel).resolve():
                    continue
                name = resolved.relative_to(root).as_posix()
                header = updated_header(resolved)
                claimed = claim.group(2)
                if header is None:
                    findings.append(("WARN", rel, number, "R2", f"claims {name} is {claim.group(1)} {claimed}, "
                                     "but that file has no 'Updated YYYY-MM-DD' header to check against"))
                elif header != claimed:
                    findings.append(("FAIL", rel, number, "R2", f"claims {name} is {claim.group(1)} {claimed}, "
                                     f"but its header says Updated {header}"))
    return findings


def front_matter(lines: list[str]) -> dict[str, str] | None:
    """The key: value pairs between the opening and closing '---' lines, or None when there are none."""
    if not lines or lines[0].strip() != "---":
        return None
    values: dict[str, str] = {}
    key = None
    for line in lines[1:]:
        if line.strip() == "---":
            return values
        match = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2).strip()
            values[key] = "" if value in (">", "|", ">-", "|-") else value.strip("'\"")
        elif key and line.startswith((" ", "\t")):
            values[key] = (values[key] + " " + line.strip()).strip()
    return None


def check_skills(root: Path) -> list[Finding]:
    findings = []
    skills = root / ".agents" / "skills"
    if not skills.is_dir():
        return findings
    for folder in sorted(p for p in skills.iterdir() if p.is_dir()):
        rel = f".agents/skills/{folder.name}/SKILL.md"
        if not (folder / "SKILL.md").is_file():
            findings.append(("FAIL", f".agents/skills/{folder.name}", 0, "R3", "skill folder has no SKILL.md"))
            continue
        meta = front_matter(read_lines(folder / "SKILL.md"))
        if meta is None:
            findings.append(("FAIL", rel, 1, "R3", "no front matter (a '---' block with name and description)"))
            continue
        if meta.get("name") != folder.name:
            findings.append(("FAIL", rel, 2, "R3", f"front matter name is '{meta.get('name', '')}', "
                             f"expected the folder name '{folder.name}'"))
        if not meta.get("description"):
            findings.append(("FAIL", rel, 2, "R3", "front matter description is missing or empty"))
    return findings


def check_claude(root: Path) -> list[Finding]:
    path = root / "CLAUDE.md"
    if not path.is_file():
        return [("FAIL", "CLAUDE.md", 0, "R4", "CLAUDE.md is missing; it must point to AGENTS.md and CONTEXT.md")]
    findings = []
    lines = read_lines(path)
    if len(lines) > CLAUDE_MAX:
        findings.append(("FAIL", "CLAUDE.md", CLAUDE_MAX + 1, "R4",
                         f"CLAUDE.md has {len(lines)} lines (max {CLAUDE_MAX}); keep it a pointer"))
    links = link_paths(root, "CLAUDE.md", lines)
    for needed in ("AGENTS.md", "CONTEXT.md"):
        if needed not in links:
            findings.append(("FAIL", "CLAUDE.md", 1, "R4", f"CLAUDE.md does not link {needed}"))
    return findings


def check_handbook(root: Path, files: list[str]) -> list[Finding]:
    if not (root / HANDBOOK_INDEX).is_file():
        return [("FAIL", HANDBOOK_INDEX, 0, "R5", "the handbook index is missing")]
    findings = []
    index_links = link_paths(root, HANDBOOK_INDEX, read_lines(root / HANDBOOK_INDEX))
    for rel in files:
        if rel == HANDBOOK_INDEX or not re.fullmatch(r"docs/handbook/(?:how-to/)?[^/]+\.md", rel):
            continue
        if rel not in index_links:
            findings.append(("FAIL", rel, 0, "R5", f"handbook page is not linked from {HANDBOOK_INDEX}"))
    for entry in ("README.md", "CONTEXT.md"):
        if not (root / entry).is_file():
            findings.append(("FAIL", entry, 0, "R5", f"{entry} is missing; it must link {HANDBOOK_INDEX}"))
            continue
        links = link_paths(root, entry, read_lines(root / entry))
        if HANDBOOK_INDEX not in links and HANDBOOK.rstrip("/") not in links:
            findings.append(("FAIL", entry, 0, "R5", f"{entry} does not link the handbook index {HANDBOOK_INDEX}"))
    return findings


def tests_commands(lines: list[str]) -> list[tuple[int, str]] | None:
    """(line number, command) for each line inside the fenced blocks of the "Tests" section, or None."""
    level = None
    commands: list[tuple[int, str]] = []
    fence = None
    for number, line in enumerate(lines, 1):
        opened = FENCE.match(line)
        if fence:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
                fence = None
            elif level is not None:
                command = re.sub(r"\s+#\s.*$", "", line).strip()
                if command and not command.startswith("#"):
                    commands.append((number, command))
            continue
        if opened:
            fence = opened.group(1)
            continue
        heading = HEADING.match(line)
        if not heading:
            continue
        if level is not None and len(heading.group(1)) <= level:
            break
        if level is None and re.fullmatch(r"(?:\d+\.\s*)?Tests\b.*", heading.group(2)):
            level = len(heading.group(1))
    return commands if level is not None else None


def squash(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text)


def check_ci_commands(root: Path) -> list[Finding]:
    path = root / "CONTRIBUTING.md"
    if not path.is_file():
        return [("FAIL", "CONTRIBUTING.md", 0, "R6", "CONTRIBUTING.md is missing")]
    commands = tests_commands(read_lines(path))
    if commands is None:
        return [("FAIL", "CONTRIBUTING.md", 0, "R6", "no 'Tests' section")]
    if not commands:
        return [("FAIL", "CONTRIBUTING.md", 0, "R6", "the 'Tests' section has no fenced commands")]
    workflows = root / ".github" / "workflows"
    texts = []
    if workflows.is_dir():
        texts = [p.read_text(encoding="utf-8", errors="replace")
                 for p in sorted(workflows.iterdir()) if p.suffix in (".yml", ".yaml")]
    ci = squash("\n".join(texts))
    return [("FAIL", "CONTRIBUTING.md", number, "R6", f"'{command}' is not run by any .github/workflows/*.yml")
            for number, command in commands if squash(command) not in ci]


def last_commit_date(root: Path) -> dt.date:
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs"], cwd=root, capture_output=True,
                             text=True, timeout=10)
        return dt.date.fromisoformat(out.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return dt.date.today()


def check_stale(root: Path, today: dt.date) -> list[Finding]:
    findings = []
    for rel in ENTRY_FILES:
        path = root / rel
        if not path.is_file():
            continue
        for number, line in enumerate(read_lines(path)[:HEADER_LINES], 1):
            match = HEADER.match(line)
            if not match:
                continue
            try:
                stamped = dt.date.fromisoformat(match.group(1))
            except ValueError:
                findings.append(("WARN", rel, number, "R7", f"'Updated {match.group(1)}' is not a real date"))
                break
            age = (today - stamped).days
            if age > STALE_DAYS:
                findings.append(("WARN", rel, number, "R7", f"Updated {stamped} is {age} days before {today}; "
                                 "check that the file is still true and restamp it"))
            break
    return findings


def normalize_pin(item: str, root: Path) -> str:
    item = item.strip().strip("'\"").strip()
    if item.startswith("./"):
        item = item[2:]
    if "*" in item:
        item = item.split("*", 1)[0]
    item = item.rstrip("/")
    if item and "/" not in item and (root / "controller" / item).is_file():
        item = "controller/" + item
    return item


def context_pins(lines: list[str]) -> tuple[int, list[str]] | None:
    start = None
    pins: list[str] = []
    for number, line in enumerate(lines, 1):
        heading = HEADING.match(line)
        if heading:
            if start is not None:
                break
            if heading.group(2).strip().lower() == "release-pinned files":
                start = number
            continue
        if start is not None and re.match(r"^\s*[-*]\s", line):
            pins.extend(BACKTICKED.findall(line))
    return (start, pins) if start is not None else None


def yaml_pins(lines: list[str]) -> tuple[int, list[str]] | None:
    """The release_pinned list of a small YAML file, block or inline form, without a YAML library."""
    for number, line in enumerate(lines, 1):
        match = PINNED_KEY.match(line)
        if not match:
            continue
        indent, value = len(match.group(1)), re.sub(r"\s+#.*$", "", match.group(3))
        if value.startswith("["):
            return number, [part for part in (p.strip() for p in value.strip("[]").split(",")) if part]
        pins = []
        for follow in lines[number:]:
            if not follow.strip() or follow.lstrip().startswith("#"):
                continue
            lead = len(follow) - len(follow.lstrip())
            item = re.match(r"^\s*-\s+(.*?)\s*$", follow)
            if item and lead >= indent:
                text = re.sub(r"\s+#.*$", "", item.group(1))
                keyed = re.match(r"^path\s*:\s*(.*)$", text)
                pins.append(keyed.group(1) if keyed else text)
            elif lead <= indent:
                break
        return number, pins
    return None


def json_pins(path: Path, lines: list[str]) -> tuple[int, list[str]] | None:
    """release_pinned plus release_pinned_prefixes when review-rules.yml is JSON with # comments (the format
    tools/pr_review.py reads). None when the file is not that format or has neither key."""
    try:
        rules = data_scan.load_rules_file(path)
    except (ValueError, OSError):
        return None
    if not isinstance(rules, dict) or not any(isinstance(rules.get(key), list) for key in JSON_PIN_KEYS):
        return None
    pins = [str(item) for key in JSON_PIN_KEYS for item in (rules.get(key) or []) if isinstance(item, str)]
    number = next((n for n, line in enumerate(lines, 1) if '"release_pinned"' in line), 0)
    return number, pins


def check_pinned(root: Path) -> list[Finding]:
    rules = root / ".github" / "review-rules.yml"
    if not rules.is_file():
        return [("NOTE", ".github/review-rules.yml", 0, "R8", "absent; release-pinned list comparison skipped")]
    context = root / "controller" / "CONTEXT.md"
    if not context.is_file():
        return [("FAIL", "controller/CONTEXT.md", 0, "R8", "missing; it holds the release-pinned list")]
    ours = context_pins(read_lines(context))
    if ours is None:
        return [("FAIL", "controller/CONTEXT.md", 0, "R8", "no 'Release-pinned files' section")]
    rule_lines = read_lines(rules)
    theirs = json_pins(rules, rule_lines) or yaml_pins(rule_lines)
    if theirs is None:
        return [("FAIL", ".github/review-rules.yml", 0, "R8", "no release_pinned list")]
    ours_set = {normalize_pin(p, root) for p in ours[1]} - {""}
    theirs_set = {normalize_pin(p, root) for p in theirs[1]} - {""}
    findings = []
    for item in sorted(ours_set - theirs_set):
        findings.append(("FAIL", ".github/review-rules.yml", theirs[0], "R8",
                         f"'{item}' is release-pinned in controller/CONTEXT.md but not here"))
    for item in sorted(theirs_set - ours_set):
        findings.append(("FAIL", "controller/CONTEXT.md", ours[0], "R8",
                         f"'{item}' is release-pinned in .github/review-rules.yml but not here"))
    return findings


def check(root: Path, today: dt.date | None = None) -> tuple[list[Finding], int]:
    """Run every rule. Returns (findings as (level, path, line, rule, reason), number of files read)."""
    root = root.resolve()
    files = walk(root)
    today = today or last_commit_date(root)
    findings: list[Finding] = []
    findings += check_superseded(root, files)
    findings += check_date_claims(root, files)
    findings += check_skills(root)
    findings += check_claude(root)
    findings += check_handbook(root, files)
    findings += check_ci_commands(root)
    findings += check_stale(root, today)
    findings += check_pinned(root)
    read = set(r1_files(files)) | {rel for rel in files if rel.startswith(HANDBOOK) or rel in ENTRY_FILES}
    read |= {rel for rel in files if rel.startswith(".github/")}
    return findings, len(read)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that the entry files and agent instructions agree.")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]),
                        help="repository root (default: the folder above tools/)")
    parser.add_argument("--today", type=dt.date.fromisoformat, default=None,
                        help="the date R7 measures staleness from (default: the last commit date)")
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"FAIL {args.root}:0 root is not a folder")
        return 2
    findings, count = check(root, args.today)
    order = {"FAIL": 0, "WARN": 1, "NOTE": 2}
    for level, path, line, rule, reason in sorted(findings, key=lambda f: order[f[0]]):
        print(f"{level} {path}:{line} {rule} {reason}")
    failures = sum(1 for f in findings if f[0] == "FAIL")
    warnings = sum(1 for f in findings if f[0] == "WARN")
    tail = f", {warnings} WARN" if warnings else ""
    if failures:
        print(f"{failures} FAIL{tail}, {count} files checked")
        return 1
    print(f"OK {count} files checked{tail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
