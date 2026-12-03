#!/usr/bin/env python3
"""Scan the lines a pull request adds for real student data and secrets. Standard library only.

SprintForge test and demo data is invented (JAC card number 000000001 and the like). This reads a unified
diff (by default `git diff --unified=0 BASE...HEAD`) and reports, for added lines and added files only:

- a nine digit number that is not one of the invented ones (FAIL when the line or the file looks like student
  data: it mentions a JAC or student number, or it is a .csv; otherwise WARN);
- an address at jmu.edu or any of its subdomains, such as dukes.jmu.edu (FAIL);
- a new .csv, .xlsx, .xls or recording file outside docs/demo-uploads/ (FAIL);
- a PEM private key header (FAIL; WARN inside test files, which carry fake keys on purpose);
- a token-shaped string with a well-known prefix (FAIL) or a long literal assigned to a secret-looking name (WARN).

A finding never repeats the matched value, so the report (and the PR comment built from it) cannot leak what it
found. Rules and allowlists come from .github/review-rules.yml (key "data_scan"); built-in defaults apply when
that file is absent.

Usage:
  python tools/data_scan.py --base origin/main [--out findings.json]
  python tools/data_scan.py --diff some.diff [--out findings.json]
  git diff origin/main...HEAD | python tools/data_scan.py --diff -
Exit codes: 0 no FAIL finding (WARN allowed), 1 at least one FAIL, 2 the diff could not be read.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / ".github" / "review-rules.yml"

DEFAULTS = {
    "jac_allow_exact": ["123456789", "987654321", "001234567", "012345678"],
    # invented forms: four leading zeros, nine equal digits, the 9000000NN demo range
    "jac_allow_regex": ["^0000[0-9]{5}$", "^([0-9])\\1{8}$", "^9000000[0-9]{2}$"],
    "jac_context_regex": "(?i)jac|student|card|roster|class[ _-]?list|enrol",
    "email_domains": ["jmu.edu"],  # subdomains such as dukes.jmu.edu match too
    "email_allow": [],
    "data_file_suffixes": [".csv", ".xlsx", ".xls", ".ods", ".wav", ".webm", ".mp3", ".m4a"],
    "data_file_allow_prefixes": ["docs/demo-uploads/"],
    "test_path_globs": ["tests/*", "*/tests/*", "*/test_*.py", "test_*.py", "*.test.js", "*.test.mjs",
                        "tools/sfopen/src/*", "tools/kitlint/src/*"],
}

NINE = re.compile(r"(?<![0-9A-Za-z_.])[0-9]{9}(?![0-9A-Za-z_]|\.[0-9])")
PEM = re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
PREFIXED_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?:ghp|gho|ghs|ghu|ghr|github_pat|glpat|hf|sk-ant|sk|xox[abprs]|AKIA)[_-][A-Za-z0-9_\-]{20,}")
ASSIGNED_SECRET = re.compile(
    r"(?i)(?:token|api[_-]?key|secret|passw(?:or)?d|bearer|access[_-]?key)\s*[\"']?\s*[:=]\s*[\"']([A-Za-z0-9+/_\-]{24,}={0,2})[\"']")
EMAIL_LOCAL = r"[A-Za-z0-9._%+\-]+"


@dataclass
class Finding:
    severity: str  # "fail" or "warn"
    file: str
    line: int
    message: str

    def as_dict(self) -> dict:
        return {"file": self.file, "line": self.line, "severity": self.severity, "message": self.message}


@dataclass
class Rules:
    jac_allow_exact: set[str] = field(default_factory=set)
    jac_allow_regex: list[re.Pattern] = field(default_factory=list)
    jac_context: re.Pattern = re.compile(DEFAULTS["jac_context_regex"])
    email: re.Pattern | None = None
    email_allow: set[str] = field(default_factory=set)
    data_file_suffixes: tuple[str, ...] = ()
    data_file_allow_prefixes: tuple[str, ...] = ()
    test_path_globs: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: dict | None) -> "Rules":
        merged = dict(DEFAULTS)
        merged.update(raw or {})
        domains = "|".join(re.escape(d) for d in merged["email_domains"])
        return cls(
            jac_allow_exact=set(merged["jac_allow_exact"]),
            jac_allow_regex=[re.compile(p) for p in merged["jac_allow_regex"]],
            jac_context=re.compile(merged["jac_context_regex"]),
            # the lookbehind starts a match only where the local part starts, so a long run of letters is
            # scanned once instead of once per letter (quadratic before)
            email=re.compile(rf"(?<![A-Za-z0-9._%+\-]){EMAIL_LOCAL}@(?:[A-Za-z0-9\-]+\.)*(?:{domains})(?![A-Za-z0-9.\-]*[A-Za-z0-9])", re.I)
            if domains else None,
            email_allow={e.lower() for e in merged["email_allow"]},
            data_file_suffixes=tuple(s.lower() for s in merged["data_file_suffixes"]),
            data_file_allow_prefixes=tuple(merged["data_file_allow_prefixes"]),
            test_path_globs=tuple(merged["test_path_globs"]),
        )

    def invented(self, number: str) -> bool:
        return number in self.jac_allow_exact or any(p.search(number) for p in self.jac_allow_regex)

    def is_test_path(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, g) for g in self.test_path_globs)


def load_rules_file(path: Path = RULES) -> dict:
    """review-rules.yml is JSON with whole-line # comments, which is also valid YAML, so it parses without
    PyYAML. Returns {} when the file is missing."""
    if not path.is_file():
        return {}
    text = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("#"))
    return json.loads(text)


def load_rules(path: Path = RULES) -> Rules:
    return Rules.from_dict(load_rules_file(path).get("data_scan"))


@dataclass
class AddedFile:
    path: str
    binary: bool = False


@dataclass
class ParsedDiff:
    added_lines: list[tuple[str, int, str]] = field(default_factory=list)  # (path, new line number, text)
    added_files: list[AddedFile] = field(default_factory=list)


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _unquote(path: str) -> str:
    # git_diff() turns core.quotepath off, so only a path with a quote, a backslash or a control character
    # arrives quoted; stripping the quotes is enough to name it in a finding.
    return path[1:-1] if len(path) > 1 and path.startswith('"') and path.endswith('"') else path


def parse_diff(text: str) -> ParsedDiff:
    """Added lines with their new-file line numbers, plus the files the diff creates."""
    parsed = ParsedDiff()
    path = None
    new_file = False
    line_no = 0
    in_hunk = False
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            path, new_file, in_hunk = None, False, False
            match = re.match(r'^diff --git (?:"?a/(.+?)"?) (?:"?b/(.+?)"?)$', raw)
            if match:
                path = _unquote(match.group(2))
            continue
        if not in_hunk:
            if raw.startswith("new file mode"):
                new_file = True
                if path is not None:
                    parsed.added_files.append(AddedFile(path))
                continue
            if raw.startswith(("rename to ", "copy to ")):
                # a rename or copy lands a file at a new path, so the new-data-file rule applies to it too
                path = _unquote(raw.split(" to ", 1)[1].strip())
                parsed.added_files.append(AddedFile(path))
                continue
            if raw.startswith("+++ "):
                target = raw[4:].strip()
                if target != "/dev/null":
                    path = _unquote(target[2:] if target.startswith("b/") else target)
                    if new_file and parsed.added_files and parsed.added_files[-1].path != path:
                        parsed.added_files[-1].path = path
                continue
            if raw.startswith("Binary files ") and new_file and parsed.added_files:
                parsed.added_files[-1].binary = True
                continue
        hunk = HUNK.match(raw)
        if hunk:
            in_hunk = True
            line_no = int(hunk.group(1))
            continue
        if not in_hunk or path is None:
            continue
        if raw.startswith("+"):
            parsed.added_lines.append((path, line_no, raw[1:]))
            line_no += 1
        elif raw.startswith(" "):
            line_no += 1
        elif raw.startswith("-") or raw.startswith("\\"):
            continue
        else:
            in_hunk = False  # a header line of the next file section
    return parsed


def scan_line(path: str, number: int, text: str, rules: Rules) -> list[Finding]:
    found: list[Finding] = []
    data_file = path.lower().endswith((".csv", ".tsv"))
    for match in NINE.finditer(text):
        value = match.group(0)
        if rules.invented(value):
            continue
        if data_file or rules.jac_context.search(text):
            found.append(Finding("fail", path, number,
                                 "a nine digit number that looks like a real JAC card number; use an invented one "
                                 "such as 000000001"))
        else:
            found.append(Finding("warn", path, number,
                                 "a nine digit number; if it is a JAC card number, use an invented one such as 000000001"))
    if rules.email is not None:
        for match in rules.email.finditer(text):
            if match.group(0).lower() not in rules.email_allow:
                found.append(Finding("fail", path, number,
                                     "a JMU email address; use the reserved .invalid domain for invented people"))
    if PEM.search(text):
        if rules.is_test_path(path):
            found.append(Finding("warn", path, number, "a private key header in a test file; keep the key body fake"))
        else:
            found.append(Finding("fail", path, number, "a private key header"))
    if PREFIXED_TOKEN.search(text):
        found.append(Finding("fail", path, number, "a token-shaped string with a well-known prefix"))
    elif ASSIGNED_SECRET.search(text):
        found.append(Finding("warn", path, number, "a long literal assigned to a secret-looking name"))
    return found


def scan_diff(text: str, rules: Rules) -> list[Finding]:
    parsed = parse_diff(text)
    findings: list[Finding] = []
    for added in parsed.added_files:
        lower = added.path.lower()
        if lower.endswith(rules.data_file_suffixes) and not added.path.startswith(rules.data_file_allow_prefixes):
            allowed = ", ".join(rules.data_file_allow_prefixes) or "nowhere"
            findings.append(Finding("fail", added.path, 0,
                                    f"a new data or recording file; these belong only in {allowed} and must be invented"))
    for path, number, line in parsed.added_lines:
        findings.extend(scan_line(path, number, line, rules))
    return findings


def scan_text(text: str, rules: Rules, label: str = "<text>") -> list[Finding]:
    """Scan a whole text (for example a PR comment before it is posted) as if every line were added."""
    findings: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        findings.extend(scan_line(label, number, line, rules))
    return findings


def status_of(findings: list[Finding]) -> str:
    if any(f.severity == "fail" for f in findings):
        return "fail"
    if findings:
        return "warn"
    return "pass"


def report(findings: list[Finding], check: str = "data") -> dict:
    return {"check": check, "status": status_of(findings), "findings": [f.as_dict() for f in findings]}


def git_diff(base: str, root: Path = ROOT) -> str:
    # --no-renames: a moved or renamed file shows as added in full, so every line of it is scanned at its new path
    command = ["git", "-c", "core.quotepath=false", "diff", "--no-color", "--no-ext-diff", "--no-renames",
               "--unified=0", f"{base}...HEAD"]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(f"git diff {base}...HEAD failed: {result.stderr.strip()}")
    return result.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--base", help="git ref to diff against (BASE...HEAD), for example origin/main")
    source.add_argument("--diff", help="a unified diff file, or - for standard input")
    parser.add_argument("--rules", default=str(RULES), help="review rules file (default .github/review-rules.yml)")
    parser.add_argument("--out", help="write the findings JSON here")
    args = parser.parse_args(argv)
    try:
        if args.base:
            text = git_diff(args.base)
        elif args.diff == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.diff).read_text(encoding="utf-8", errors="replace")
    except (OSError, RuntimeError) as exc:
        print(f"FAIL could not read the diff: {exc}")
        return 2
    rules = load_rules(Path(args.rules))
    findings = scan_diff(text, rules)
    result = report(findings)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for f in findings:
        where = f"{f.file}:{f.line}" if f.line else f.file
        print(f"{f.severity.upper()} {where} {f.message}")
    print(f"data scan: {result['status']} ({len(findings)} finding(s))")
    return 1 if result["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
