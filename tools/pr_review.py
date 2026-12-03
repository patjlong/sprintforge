#!/usr/bin/env python3
"""SprintForge pull request review gate. Python 3.12+, standard library only.

.github/workflows/pr-review.yml runs one job per check. Each job writes one findings file
{"check", "status": pass|warn|fail|skip, "findings": [{"file", "line", "message"}], ...}; the summary job
renders them and fails the gate on a hard rule. .github/workflows/pr-review-post.yml (workflow_run, default
branch) then posts ONE sticky PR comment. See docs/handbook/ci-and-review.md.

Subcommands:
  policy     repository rules for this PR (base branch, release-pinned files, migrations, sfctl commands,
             new shipped modules, data dictionary, dashes in Markdown) from the event JSON and the git diff
  run        run shell steps for one check and record the result (optionally parse a ruff or gitleaks report)
  ai-review  wrap the optional AI review's Markdown (or a skip reason) as an advisory findings file
  summarize  render every findings file into comment.md and the job summary (always exits 0)
  gate       exit 1 when a required check failed or never reported
  post       post or update the sticky comment, bound to one repo, one PR and one body hash, then read it back
  publish    the posting job: fetch this run's findings through the API (--run-id), validate them as untrusted
             data, apply each job's own result, render the comment and post it (run from the BASE branch's
             checkout, never the PR's; kept for laptop dry runs, the workflows use publish-run)
  identify   pr-review-post.yml: who a finished PR review run belongs to, from GitHub's metadata (GITHUB_OUTPUT)
  publish-run  pr-review-post.yml: verify the run and the PR through the API, fetch both runs' findings as
             data, render with this (default branch) copy and post, with the PR head checked again before the send
  added-lines  print the added lines of a unified diff on stdin (headers skipped by diff state, not prefix)
  ai-prompt  write the optional AI review's prompt and tool limits (from the base branch's rules) to GITHUB_OUTPUT
  capabilities  list what this copy supports, so the posting job can tell an older base branch apart

Trust boundary: every job that checks out or runs the PR's code (all of pr-review.yml) has a read-only token, no
secret, and only uploads findings files. The posting job lives in pr-review-post.yml, which GitHub reads from the
default branch: it has pull-requests: write, checks out the default branch, and runs that copy of this file on
the downloaded findings. It never runs the PR's code and takes the PR number from the API, never an artifact.

Posting is an automated send, so `post` follows the team's message-verification rule: it checks the exact target
(repository and PR number from the event, never a fork), loads the body once, hashes it, refuses a body without
the marker, over the size limit, with a data_scan hit or with an @mention or image, sends exactly those bytes once (PATCH the existing
sticky comment or POST a new one), reads the comment back and compares the hash. It never retries: an unclear
result exits non-zero and says so.
Exit codes for post, publish and publish-run: 0 verified (publish-run: or skipped, nothing sent), 2 refused
before sending, 3 outcome unknown (nothing resent), 4 read-back mismatch, 5 refused by GitHub with a 4xx answer
(nothing posted, nothing resent); publish and publish-run only: 6 posted and verified, but the base branch's
verdict and the summary job's verdict disagree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_scan  # noqa: E402  (a sibling file in tools/, standard library only)

RULES = ROOT / ".github" / "review-rules.yml"
MARKER = "<!-- sf-review -->"
MAX_CHARS = 60000
STATUSES = ("pass", "warn", "fail", "skip")
DASHES = (chr(0x2014), chr(0x2013))  # em dash, en dash; the team writes without them
MIGRATION = re.compile(r"^db/migrations/(\d{3})_[^/]+\.sql$")
SFCTL_COMMANDS = re.compile(r"add_parser\(|add_subparsers\(|COMMAND_HELP\b")
TEMPLATE_PINNED_YES = re.compile(r"^\s*[-*]\s*\[[xX]\]\s*Yes\b", re.M)
HTTP_STATUS = re.compile(r"\bHTTP (\d{3})\b")
REPO_NAME = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
SCANNER_SETTINGS = {".gitleaks.toml", ".gitleaksignore", ".gitattributes"}


# ---------------------------------------------------------------- shared helpers

def load_rules(path: Path = RULES) -> dict:
    return data_scan.load_rules_file(path)


def write_json(path: str | Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def finding(file: str, line: int, message: str, severity: str) -> dict:
    return {"file": file, "line": int(line or 0), "message": message, "severity": severity}


def status_from(findings: list[dict]) -> str:
    severities = {f.get("severity") for f in findings}
    if "fail" in severities:
        return "fail"
    if "warn" in severities:
        return "warn"
    return "pass"


HOME_PATH = re.compile(r"(?i)\b[A-Z]:[\\/]+Users[\\/]+[^\\/\s'\"]+|/(?:home|Users)/[^/\s'\"]+")


JWT = re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")


def redact(text: str, rules: data_scan.Rules | None = None) -> str:
    """Remove anything data_scan would flag, and home folder names, before text reaches a comment."""
    rules = rules or data_scan.Rules.from_dict(None)
    text = HOME_PATH.sub("~", text)
    text = data_scan.NINE.sub(lambda m: m.group(0) if rules.invented(m.group(0)) else "[9 digits]", text)
    if rules.email is not None:
        text = rules.email.sub("[address]", text)
    text = data_scan.PEM.sub("[key header]", text)
    text = data_scan.PREFIXED_TOKEN.sub("[token]", text)
    text = JWT.sub("[token]", text)
    return data_scan.ASSIGNED_SECRET.sub("[secret]", text)


# GitHub notifies anyone @mentioned in a comment, and nobody verified who free text (an AI note, a step's last
# output line, a finding) would notify. A zero-width space after "@" keeps the text readable and notifies nobody.
ZWSP = chr(0x200B)
MENTION = re.compile(r"@(?=[A-Za-z0-9])")
MD_IMAGE = re.compile(r"!\[([^\]\n]*)\]\([^)\n]*\)")
HTML_IMAGE = re.compile(r"<(?=(?:img|picture|source|video|audio|iframe|object|embed)\b)", re.I)
# Reference-style images (![alt][ref]) and the [ref]: url definitions that would feed them.
MD_REF_IMAGE = re.compile(r"!\[([^\]\n]*)\]\[[^\]\n]*\]")
MD_REF_DEF = re.compile(r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*\S+.*$", re.M)


def neutralize(text: str) -> str:
    """Make free text safe to post: no @mention notifies anyone and no image loads from an unchecked address."""
    text = MD_IMAGE.sub(lambda m: f"[image not shown: {m.group(1)}]", text)
    text = MD_REF_IMAGE.sub(lambda m: f"[image not shown: {m.group(1)}]", text)
    text = MD_REF_DEF.sub("[link definition removed]", text)
    text = HTML_IMAGE.sub("&lt;", text)
    return MENTION.sub("@" + ZWSP, text)


def one_line(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------- policy

@dataclass(frozen=True)
class Change:
    status: str        # A, M, D, R, C, T (first letter of git's name-status)
    path: str          # new path
    old_path: str = ""  # for R and C


def parse_name_status(text: str) -> list[Change]:
    changes = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0]:
            continue
        kind = parts[0][0]
        if kind in "RC" and len(parts) >= 3:
            changes.append(Change(kind, parts[2], parts[1]))
        else:
            changes.append(Change(kind, parts[1]))
    return changes


def changed_lines(diff_text: str) -> dict[str, dict[str, list[tuple[int, str]]]]:
    """{path: {"+": [(new line, text)], "-": [(old line, text)]}} from a unified diff."""
    out: dict[str, dict[str, list[tuple[int, str]]]] = {}
    path = None
    old_no = new_no = 0
    in_hunk = False
    hunk = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            in_hunk = False
            match = re.match(r'^diff --git "?a/(.+?)"? "?b/(.+?)"?$', raw)
            path = match.group(2) if match else None
            continue
        if not in_hunk and raw.startswith("+++ "):
            target = raw[4:].strip().strip('"')
            if target != "/dev/null":
                path = target[2:] if target.startswith("b/") else target
            continue
        if not in_hunk and raw.startswith("--- "):
            continue
        match = hunk.match(raw)
        if match:
            in_hunk = True
            old_no, new_no = int(match.group(1)), int(match.group(2))
            continue
        if not in_hunk or path is None:
            continue
        slot = out.setdefault(path, {"+": [], "-": []})
        if raw.startswith("+"):
            slot["+"].append((new_no, raw[1:]))
            new_no += 1
        elif raw.startswith("-"):
            slot["-"].append((old_no, raw[1:]))
            old_no += 1
        elif raw.startswith(" "):
            old_no += 1
            new_no += 1
        elif not raw.startswith("\\"):
            in_hunk = False
    return out


def added_lines(diff: bytes) -> bytes:
    """The added lines of a unified diff, without their leading "+", for `gitleaks stdin`.

    Headers are skipped by the diff's state (from a `diff ` line up to the file's first `@@` hunk), never by a
    prefix: an added line whose text starts with "++ " prints as "+++ ...", and a prefix filter would drop it.
    Works on bytes, so a file in any encoding passes through unchanged."""
    out = []
    in_hunk = False
    for line in diff.split(b"\n"):      # only LF ends a diff line; a bare CR is part of the text
        if line.startswith(b"diff "):    # an added, removed or context line never starts with "diff "
            in_hunk = False
        elif line.startswith(b"@@"):
            in_hunk = True
        elif in_hunk and line.startswith(b"+"):
            out.append(line[1:] + b"\n")
    return b"".join(out)


def cmd_added_lines(args) -> int:
    sys.stdout.buffer.write(added_lines(sys.stdin.buffer.read()))
    sys.stdout.buffer.flush()
    return 0


def area_of(path: str, areas: list[dict]) -> str:
    for area in areas:
        if any(path == p or path.startswith(p) for p in area.get("prefixes", [])):
            return area["name"]
    return "Other"


def is_pinned(path: str, rules: dict) -> bool:
    return path in rules.get("release_pinned", []) or any(
        path.startswith(p) for p in rules.get("release_pinned_prefixes", []))


def evaluate_policy(event: dict, changes: list[Change], diff_text: str, rules: dict,
                    base_migrations: set[int]) -> dict:
    """The policy check as a pure function: event JSON, name-status changes, unified diff text, the rules and
    the migration numbers that exist on the base branch."""
    findings: list[dict] = []
    flags: list[str] = []
    pr = event.get("pull_request") or {}
    base = (pr.get("base") or {}).get("ref") or ""
    body = pr.get("body") or ""
    paths = {c.path for c in changes} | {c.old_path for c in changes if c.old_path}

    # 1. base branch
    allowed = rules.get("base_branches", ["main"])
    integrator = [re.compile(p) for p in rules.get("integrator_base_regex", [])]
    if not base:
        findings.append(finding(".github/pull_request_template.md", 0, "no base branch in the event", "fail"))
    elif base not in allowed:
        if any(p.search(base) for p in integrator):
            findings.append(finding("CONTRIBUTING.md", 0, f"base branch `{base}` is an integration branch; only "
                                    f"integrators target it, everyone else targets `{allowed[0]}`", "warn"))
        else:
            findings.append(finding("CONTRIBUTING.md", 0, f"base branch `{base}` is not `{'` or `'.join(allowed)}`; "
                                    "retarget the PR (CONTRIBUTING.md section 1)", "fail"))

    # 2. release-pinned files
    pinned = sorted(p for p in paths if is_pinned(p, rules))
    if pinned:
        ticked = bool(TEMPLATE_PINNED_YES.search(body))
        flags.append("Release-pinned files touched: " + ", ".join(f"`{p}`" for p in pinned)
                     + ("" if ticked else " (the template's Yes box is not ticked)"))
        if not ticked:
            findings.append(finding(pinned[0], 0, "release-pinned files changed but the PR template's "
                                    "'Release-pinned files touched: Yes' box is not ticked", "warn"))

    # 3. migrations: never edit an applied one; a new one takes the next number
    added_numbers = []
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            match = MIGRATION.match(path)
            if not match:
                # anything else that lands in db/migrations/ (0005_x.sql, 5_x.sql, notes.txt) would escape the
                # numbering and never-edit rules, so it fails on its name
                if path.startswith("db/migrations/") and path == change.path and change.status in "ACR":
                    findings.append(finding(path, 0, "a file in db/migrations/ must be named NNN_name.sql with "
                                            "exactly three digits", "fail"))
                continue
            number = int(match.group(1))
            if change.status in "AC" and path == change.path:
                added_numbers.append((number, path))
            elif change.status in "MDRT":
                findings.append(finding(path, 0, "an existing migration was changed, renamed or removed; applied "
                                        "migrations never change, add a new NNN_*.sql instead", "fail"))
    expected = max(base_migrations, default=0) + 1
    for number, path in sorted(added_numbers):
        if number != expected:
            findings.append(finding(path, 0, f"a new migration must take the next number {expected:03d}", "fail"))
        expected = max(expected, number) + 1
    if added_numbers:
        flags.append("New database migration: " + ", ".join(f"`{p}`" for _, p in sorted(added_numbers)))

    lines = changed_lines(diff_text)

    # 4. sfctl subcommands need the operator docs
    sfctl = rules.get("sfctl_path", "controller/sfctl.py")
    docs_for_sfctl = rules.get("sfctl_docs", ["deploy/ubuntu/CONTRACT.md", "docs/handbook/admin-guide.md"])
    touched = [(n, t) for side in ("+", "-") for n, t in lines.get(sfctl, {}).get(side, []) if SFCTL_COMMANDS.search(t)]
    if touched and not any(d in paths for d in docs_for_sfctl):
        findings.append(finding(sfctl, touched[0][0], "sfctl subcommands changed without a change to "
                                + " or ".join(f"`{d}`" for d in docs_for_sfctl), "warn"))

    # 5. new shipped controller module
    for change in changes:
        name = change.path.rsplit("/", 1)[-1]
        if (change.status in "AR" and re.fullmatch(r"controller/[^/]+\.py", change.path)
                and not name.startswith("test_")):
            findings.append(finding(change.path, 0, "a new controller module ships to the box; check the export "
                                    "allowlist (deploy/ubuntu/export_allowlist.txt) and the scrub test", "warn"))
            flags.append(f"New module that ships to the box: `{change.path}`")

    # 6. migrations need the data dictionary
    dictionary = rules.get("data_dictionary", "docs/handbook/data-dictionary.md")
    if any(p.startswith("db/migrations/") for p in paths) and dictionary not in paths:
        findings.append(finding(dictionary, 0, "db/migrations changed without a data dictionary update", "warn"))

    # 7. docs: no em or en dashes in added Markdown lines
    for path, sides in sorted(lines.items()):
        if path.endswith(".md") and not path.startswith(tuple(rules.get("dash_exempt_prefixes", []))):
            for number, text in sides["+"]:
                if any(d in text for d in DASHES):
                    findings.append(finding(path, number, "an em or en dash in Markdown; use a comma, colon or "
                                            "parentheses", "warn"))

    # 8. files that change what the scanners see. The secrets job ignores the PR's gitleaks settings, but a
    # .gitattributes `-diff` or `binary` line still hides a file's lines from data_scan and the net-diff scan.
    for path in sorted(paths):
        if path.rsplit("/", 1)[-1] in SCANNER_SETTINGS:
            findings.append(finding(path, 0, "a scanner settings file changed (it can hide lines from the secrets "
                                    "and data scans); a code owner of the review gate must read it", "warn"))
            flags.append(f"Scanner settings file changed: `{path}`")

    # areas, for the summary
    areas = rules.get("areas", [])
    by_area: dict[str, dict] = {}
    for change in changes:
        name = area_of(change.path, areas)
        slot = by_area.setdefault(name, {"name": name, "files": 0, "added": 0, "removed": 0})
        slot["files"] += 1
        slot["added"] += len(lines.get(change.path, {}).get("+", []))
        slot["removed"] += len(lines.get(change.path, {}).get("-", []))
    order = [a["name"] for a in areas] + ["Other"]
    return {
        "check": "policy",
        "status": status_from(findings),
        "findings": findings,
        "extra": {
            "base": base,
            "head_sha": ((pr.get("head") or {}).get("sha") or "")[:40],
            "changed_files": len(changes),
            "areas": sorted(by_area.values(), key=lambda a: order.index(a["name"]) if a["name"] in order else 99),
            "touched_paths": sorted(paths),
            "pinned_touched": pinned,
            "flags": flags,
        },
    }


def git(*args: str) -> str:
    result = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def cmd_policy(args) -> int:
    event = json.loads(Path(args.event).read_text(encoding="utf-8"))
    rules = load_rules(Path(args.rules))
    base_listing = None
    if args.name_status:
        name_status = Path(args.name_status).read_text(encoding="utf-8")
        diff_text = Path(args.diff).read_text(encoding="utf-8") if args.diff else ""
    else:
        base = args.base or "origin/" + ((event.get("pull_request") or {}).get("base") or {}).get("ref", "main")
        name_status = git("diff", "--name-status", "-M", f"{base}...HEAD")
        diff_text = git("diff", "--no-color", "--no-ext-diff", "--unified=0", f"{base}...HEAD")
        merge_base = git("merge-base", base, "HEAD").strip()
        base_listing = git("ls-tree", "--name-only", f"{merge_base}:db/migrations").splitlines()
    changes = parse_name_status(name_status)
    if args.base_migrations is not None:
        base_migrations = {int(n) for n in args.base_migrations.split(",") if n.strip()}
    else:
        if base_listing is None:  # fixture files and no base ref: the tree minus what the PR adds
            added = {c.path for c in changes if c.status in "AC"}
            base_listing = [p.name for p in (ROOT / "db" / "migrations").glob("*.sql")
                            if f"db/migrations/{p.name}" not in added]
        base_migrations = {int(m.group(1)) for name in base_listing if (m := MIGRATION.match(f"db/migrations/{name}"))}
    result = evaluate_policy(event, changes, diff_text, rules, base_migrations)
    if args.out:
        write_json(args.out, result)
    for f in result["findings"]:
        print(f"{f['severity'].upper()} {f['file']}{':' + str(f['line']) if f['line'] else ''} {f['message']}")
    print(f"policy: {result['status']} ({len(result['findings'])} finding(s), {len(changes)} changed file(s))")
    return 1 if result["status"] == "fail" else 0


# ---------------------------------------------------------------- run

Runner = Callable[[str, Path], tuple[int, str]]


def shell_runner(command: str, cwd: Path) -> tuple[int, str]:
    result = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                            errors="replace")
    output = (result.stdout or "") + (result.stderr or "")
    sys.stdout.write(output)
    sys.stdout.flush()
    return result.returncode, output


def split_step(spec: str) -> tuple[str, str]:
    label, sep, command = spec.partition("=")
    if not sep or not label.strip() or not command.strip():
        raise SystemExit(f"a step is LABEL=COMMAND, got: {spec!r}")
    return label.strip(), command.strip()


def last_line(output: str) -> str:
    lines = [line for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def parse_ruff(path: Path, rules: dict) -> tuple[str, list[dict], str]:
    """ruff --output-format json. Fail only when the count rises above review-rules.yml; at or under it the
    old findings are not listed, so the row reads PASS and a WARN elsewhere still means something."""
    items = json.loads(path.read_text(encoding="utf-8") or "[]")
    baseline = int(rules.get("ruff", {}).get("baseline_count", 0))
    found = []
    for item in items:
        name = item.get("filename") or ""
        try:
            name = Path(name).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            name = name.replace("\\", "/")
        found.append(finding(name, (item.get("location") or {}).get("row", 0),
                             f"{item.get('code')} {item.get('message')}", "warn"))
    count = len(found)
    # Per rule code as well: a PR that removes one old F401 and adds a new F821 keeps the total
    # but must still fail. A code missing from baseline_codes has a baseline of 0.
    codes = rules.get("ruff", {}).get("baseline_codes")
    if isinstance(codes, dict):
        per_code: dict[str, int] = {}
        for f in found:
            code = f["message"].split(" ", 1)[0]
            per_code[code] = per_code.get(code, 0) + 1
        over = sorted(c for c, n in per_code.items() if n > int(codes.get(c, 0)))
        if over:
            bad = [f for f in found if f["message"].split(" ", 1)[0] in over]
            for f in bad:
                f["severity"] = "fail"
            note = (f"ruff rule(s) {', '.join(over)} above their recorded count in "
                    ".github/review-rules.yml (ruff.baseline_codes)")
            return "fail", bad, note
    if count > baseline:
        note = f"{count} ruff findings, above the recorded {baseline} in .github/review-rules.yml"
        for f in found:
            f["severity"] = "fail"
        return "fail", found, note
    if count < baseline:
        note = (f"{count} ruff findings, below the recorded {baseline}: lower ruff.baseline_count in "
                ".github/review-rules.yml")
    else:
        note = f"{count} ruff findings, all counted in the recorded baseline of {baseline} (not listed)"
    return "pass", [], note


def parse_gitleaks(path: Path) -> tuple[str, list[dict], str]:
    items = json.loads(path.read_text(encoding="utf-8") or "[]") if path.is_file() else []
    # a stdin scan (the PR's net added lines) has no commit or file; say so instead of an empty commit
    found = [finding(i.get("File", ""), i.get("StartLine", 0),
                     f"gitleaks rule {i.get('RuleID', '?')} "
                     + (f"in commit {str(i.get('Commit'))[:7]}" if i.get("Commit") else
                        "in the PR's net diff (line of the added-lines stream)") + " (value redacted)",
                     "fail") for i in items]
    return ("fail" if found else "pass"), found, f"{len(found)} gitleaks finding(s)"


def run_check(check: str, steps: list[tuple[str, str, bool]], *, requires: list[str] = (),
              parse: str | list[str] | None = None, details_step: str | None = None, warn_pattern: str | None = None,
              rules: dict | None = None, runner: Runner = shell_runner, root: Path = ROOT) -> dict:
    """steps: (label, command, warn_only). Every step runs, so one report shows every failure."""
    rules = rules or {}
    scan_rules = data_scan.Rules.from_dict(rules.get("data_scan"))
    missing = [r for r in requires if not (root / r).exists()]
    if missing:
        return {"check": check, "status": "skip", "findings": [],
                "note": "not run: " + ", ".join(f"`{m}`" for m in missing) + " is not in this tree yet",
                "steps": []}
    findings, records, details = [], [], ""
    warn_re = re.compile(warn_pattern, re.M) if warn_pattern else None
    for label, command, warn_only in steps:
        started = time.monotonic()
        code, output = runner(command, root)
        seconds = round(time.monotonic() - started, 1)
        state = "pass"
        if code:
            state = "warn" if warn_only else "fail"
            findings.append(finding("", 0, f"{label} failed (exit {code}): {one_line(redact(last_line(output), scan_rules))}",
                                    state))
        elif warn_re and warn_re.search(output):
            state = "warn"
            findings.append(finding("", 0, f"{label} reported a warning: "
                                    f"{one_line(redact(warn_re.search(output).group(0), scan_rules))}", "warn"))
        records.append({"label": label, "exit": code, "status": state, "seconds": seconds})
        if details_step == label:
            details = redact(output.strip(), scan_rules)[-6000:]
    status, note = status_from(findings), ""
    all_parsed, notes = [], []
    for spec in ([parse] if isinstance(parse, str) else list(parse or [])):
        kind, _, file = spec.partition(":")
        if kind == "ruff":
            parsed_status, parsed, part = parse_ruff(root / file, rules)
        elif kind == "gitleaks":
            parsed_status, parsed, part = parse_gitleaks(root / file)
        else:
            raise SystemExit(f"unknown --parse kind {kind!r}; use ruff:FILE or gitleaks:FILE")
        all_parsed += parsed
        notes.append(part)
        order = {"pass": 0, "warn": 1, "fail": 2}
        status = max(status, parsed_status, key=order.get)
    findings = all_parsed + findings
    if notes:
        note = "; ".join(notes) if not all(n.endswith("gitleaks finding(s)") for n in notes) else (
            f"{sum(int(n.split()[0]) for n in notes)} gitleaks finding(s)")
    result = {"check": check, "status": status, "findings": findings, "steps": records}
    if note:
        result["note"] = note
    if details:
        result["details_md"] = details
    return result


def cmd_run(args) -> int:
    steps = [(*split_step(s), False) for s in args.step or []] + [(*split_step(s), True) for s in args.warn_step or []]
    if not steps and not args.parse:
        raise SystemExit("run needs at least one --step, --warn-step or --parse")
    result = run_check(args.check, steps, requires=args.require or [], parse=args.parse,
                       details_step=args.details_step, warn_pattern=args.warn_pattern,
                       rules=load_rules(Path(args.rules)))
    write_json(args.out, result)
    print(f"{args.check}: {result['status']}" + (f" ({result['note']})" if result.get("note") else ""))
    return 1 if result["status"] == "fail" else 0


# ---------------------------------------------------------------- ai-review

AI_INPUT_BYTES = 64 * 1024
# The model may write exactly this one file; everything else is denied. Claude Code reads permission rules from
# --allowedTools and --disallowedTools; "//" starts an absolute path. --setting-sources user keeps any
# .claude/ settings, hooks or CLAUDE.md in a checkout from loading.
AI_ALLOWED = ["Read", "Glob", "Grep"]
AI_DENIED = ["Bash", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch", "Task",
             "Read(./.git/**)", "Grep(./.git/**)", "Glob(./.git/**)"]
# Folders outside the checkout that the read tools must not look in, denied for Read, Grep and Glob alike: /proc
# holds every process's environment (the model key), and the runner's temp folder holds the job's step scripts,
# its event file and its downloads. /home/runner/work/_temp is RUNNER_TEMP on GitHub-hosted Ubuntu runners; the
# job's own RUNNER_TEMP is added too when it is a plain absolute path that does not hold the output file.
AI_DENIED_DIRS = ["/proc", "/home/runner/work/_temp"]
SAFE_ABS_PATH = re.compile(r"^/[A-Za-z0-9._/\-]+$")


def _plain_abs_dir(path: str) -> str | None:
    path = path.rstrip("/")
    if not path or not SAFE_ABS_PATH.match(path) or "//" in path or "/." in path:
        return None
    return path


def ai_denied_dirs(out_md: str) -> list[str]:
    """The absolute folders the AI review may not Read, Grep or Glob. A folder that would hold the one file the
    model writes, or that is not a plain absolute path (it goes inside a quoted, comma-separated argument), is
    left out. Leaving a folder out because the output file is inside it weakens the read limits, so that is
    logged to stderr as a warning."""
    dirs: list[str] = []
    for candidate in AI_DENIED_DIRS + [os.environ.get("RUNNER_TEMP", "")]:
        path = _plain_abs_dir(candidate)
        if not path or path in dirs:
            continue
        if out_md.startswith(path + "/"):
            print(f"WARN: {path} is not denied to the AI review's read tools because the output file "
                  f"{one_line(out_md, 200)} is inside it", file=sys.stderr)
            continue
        dirs.append(path)
    return dirs


def ai_denied_tools(out_md: str) -> list[str]:
    return AI_DENIED + [f"{tool}(/{path}/**)" for path in ai_denied_dirs(out_md) for tool in ("Read", "Grep", "Glob")]


def cmd_ai_review(args) -> int:
    rules = data_scan.Rules.from_dict(load_rules(Path(args.rules)).get("data_scan"))
    if args.skip_reason:
        result = {"check": "ai-review", "status": "skip", "findings": [], "note": one_line(args.skip_reason, 400)}
    else:
        path = Path(args.input)
        text = ""
        if path.is_file() and not path.is_symlink():
            with open(path, "rb") as stream:
                text = stream.read(AI_INPUT_BYTES).decode("utf-8", errors="replace").strip()
        if not text:
            result = {"check": "ai-review", "status": "warn", "findings": [],
                      "note": "the AI review ran but wrote no ai-review.md (advisory, does not block)"}
        else:
            result = {"check": "ai-review", "status": "pass", "findings": [],
                      "note": "advisory only; a person decides", "details_md": redact(text, rules)[:8000]}
    write_json(args.out, result)
    print(f"ai-review: {result['status']}")
    return 0


def cmd_ai_prompt(args) -> int:
    """Write prompt=<text> and claude_args=<limits> for the AI review step. Both come from this copy of the code
    and of .github/review-rules.yml, which in the workflow is the base branch's, never the PR's."""
    if not SAFE_ABS_PATH.match(args.out_md) or "//" in args.out_md or "/../" in args.out_md:
        raise SystemExit(f"--out-md must be a plain absolute path, got {args.out_md!r}")
    if not SAFE_ABS_PATH.match("/" + args.diff.lstrip("/")):
        raise SystemExit(f"--diff must be a plain path, got {args.diff!r}")
    config = load_rules(Path(args.rules)).get("ai_review") or {}
    lines = config.get("prompt")
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines) or not lines:
        raise SystemExit("review-rules.yml has no ai_review.prompt list")
    prompt = "\n".join(lines).replace("{diff}", args.diff).replace("{out}", args.out_md) + "\n"
    turns = int(config.get("max_turns", 30))
    allowed = ",".join(AI_ALLOWED + [f"Write(/{args.out_md})"])
    claude_args = (f'--max-turns {turns} --setting-sources user --allowedTools "{allowed}" '
                   f'--disallowedTools "{",".join(ai_denied_tools(args.out_md))}"')
    delimiter = "SF_PROMPT_" + secrets.token_hex(16)
    if delimiter in prompt:
        raise SystemExit("the prompt contains its own delimiter")
    with open(args.output, "a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"prompt<<{delimiter}\n{prompt}{delimiter}\nclaude_args={claude_args}\n")
    print(f"ai-prompt: {len(lines)} line(s) from the rules, writes only {args.out_md}")
    return 0


# ---------------------------------------------------------------- summarize and gate

# Findings files are untrusted data. Jobs that check out or run the PR's code write them, and the posting job
# reads them with the base branch's copy of this file. So every file is checked before it counts:
# - artifact layout: one folder per artifact, named findings-<check id>, holding exactly one file <check id>.json;
#   flat layout (laptop and tests): one file <check id>.json per check. The check id must be in the rules.
# - the file's "check" field must equal the id its name gives, so no file can speak for another check;
# - a check reported by more than one file, or by a file that breaks the schema or the size limits, counts as FAIL.
MAX_REPORT_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_ENTRIES = 40
MAX_FINDINGS = 2000
MAX_TEXT = {"note": 4000, "details_md": 20000, "file": 500, "message": 4000, "label": 200}
REPORT_KEYS = {"check", "status", "findings", "steps", "note", "details_md", "extra"}
ARTIFACT_PREFIX = "findings-"


def _text(value, limit: int, what: str) -> str | None:
    if not isinstance(value, str):
        return f"{what} is not text"
    if len(value) > limit:
        return f"{what} is longer than {limit} characters"
    return None


def _count(value, what: str) -> str | None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return f"{what} is not a whole number of zero or more"
    return None


def _text_list(value, limit: int, what: str) -> str | None:
    if not isinstance(value, list) or len(value) > limit:
        return f"{what} is not a list of at most {limit} items"
    return next((p for i, v in enumerate(value) if (p := _text(v, 2000, f"{what}[{i}]"))), None)


def _policy_extra_problem(extra) -> str | None:
    if not isinstance(extra, dict):
        return "extra is not an object"
    allowed = {"base", "head_sha", "changed_files", "areas", "touched_paths", "pinned_touched", "flags"}
    unknown = sorted(set(extra) - allowed)
    if unknown:
        return "extra has unknown key(s) " + ", ".join(one_line(k, 40) for k in unknown[:5])
    checks = [
        _text(extra.get("base", ""), 255, "extra.base"),
        _text(extra.get("head_sha", ""), 64, "extra.head_sha"),
        _count(extra.get("changed_files", 0), "extra.changed_files"),
        _text_list(extra.get("touched_paths", []), 20000, "extra.touched_paths"),
        _text_list(extra.get("pinned_touched", []), 1000, "extra.pinned_touched"),
        _text_list(extra.get("flags", []), 500, "extra.flags"),
    ]
    areas = extra.get("areas", [])
    if not isinstance(areas, list) or len(areas) > 100:
        checks.append("extra.areas is not a list of at most 100 items")
    else:
        for i, area in enumerate(areas):
            if not isinstance(area, dict) or set(area) != {"name", "files", "added", "removed"}:
                checks.append(f"extra.areas[{i}] is not an object with name, files, added and removed")
                break
            checks += [_text(area["name"], 200, f"extra.areas[{i}].name")] + [
                _count(area[k], f"extra.areas[{i}].{k}") for k in ("files", "added", "removed")]
    return next((c for c in checks if c), None)


def report_problem(data, check_id: str) -> str | None:
    """Why this parsed findings file cannot count for check_id, or None when it can."""
    if not isinstance(data, dict):
        return "it is not a JSON object"
    unknown = sorted(set(data) - REPORT_KEYS)
    if unknown:
        return "unknown key(s) " + ", ".join(one_line(k, 40) for k in unknown[:5])
    claimed = data.get("check")
    if claimed != check_id:
        return f"it claims check `{one_line(claimed, 60)}`" if isinstance(claimed, str) else "it names no check"
    if data.get("status") not in STATUSES:
        return "its status is not pass, warn, fail or skip"
    findings = data.get("findings", [])
    if not isinstance(findings, list) or len(findings) > MAX_FINDINGS:
        return f"findings is not a list of at most {MAX_FINDINGS} items"
    for i, f in enumerate(findings):
        if not isinstance(f, dict) or not set(f) <= {"file", "line", "message", "severity"}:
            return f"findings[{i}] is not an object with file, line, message and severity"
        problem = (_text(f.get("file", ""), MAX_TEXT["file"], f"findings[{i}].file")
                   or _count(f.get("line", 0), f"findings[{i}].line")
                   or _text(f.get("message", ""), MAX_TEXT["message"], f"findings[{i}].message"))
        if problem:
            return problem
        if f.get("severity", "warn") not in ("pass", "warn", "fail"):
            return f"findings[{i}].severity is not pass, warn or fail"
    steps = data.get("steps", [])
    if not isinstance(steps, list) or len(steps) > 50:
        return "steps is not a list of at most 50 items"
    for i, step in enumerate(steps):
        if not isinstance(step, dict) or set(step) != {"label", "exit", "status", "seconds"}:
            return f"steps[{i}] is not an object with label, exit, status and seconds"
        if (_text(step["label"], MAX_TEXT["label"], "label") or step["status"] not in STATUSES
                or not isinstance(step["exit"], int) or isinstance(step["exit"], bool)
                or not isinstance(step["seconds"], (int, float)) or isinstance(step["seconds"], bool)):
            return f"steps[{i}] has a value of the wrong type"
    for key in ("note", "details_md"):
        if key in data and (problem := _text(data[key], MAX_TEXT[key], key)):
            return problem
    if "extra" in data:
        if check_id != "policy":
            return "only the policy report may carry extra"
        return _policy_extra_problem(data["extra"])
    return None


def _rejected(check_id: str, reason: str) -> dict:
    return {"check": check_id, "status": "fail", "findings": [], "note": f"report rejected: {reason}"}


def collect_reports(directory: Path, rules: dict) -> tuple[dict[str, dict], list[str]]:
    """Validate a folder of findings (see the comment above) and return (reports by check id, problems).

    A known check whose report is unusable gets a FAIL report that says why. Anything that names no known check
    is left out and listed in problems. Nothing here follows a symbolic link or reads a file over the limit."""
    directory = Path(directory)
    known = {c["id"] for c in rules.get("checks", []) if isinstance(c, dict) and isinstance(c.get("id"), str)}
    problems: list[str] = []
    candidates: dict[str, list[tuple[str, Path | None, str]]] = {}   # id -> [(label, file or None, reason)]
    try:
        entries = sorted(directory.iterdir(), key=lambda e: e.name) if directory.is_dir() else []
    except OSError as exc:
        return {}, [f"could not list the findings folder ({exc.strerror})"]
    if len(entries) > MAX_ENTRIES:
        return {}, [f"the findings folder has {len(entries)} entries, more than {MAX_ENTRIES}; nothing was read"]
    for entry in entries:
        name = entry.name
        label = one_line(name, 80)
        if entry.is_symlink():
            problems.append(f"`{label}`: a symbolic link, not read")
        elif entry.is_dir() and name.startswith(ARTIFACT_PREFIX):
            check_id = name[len(ARTIFACT_PREFIX):]
            if check_id not in known:
                problems.append(f"`{label}`: unknown check `{one_line(check_id, 60)}`, not read")
                continue
            try:
                inside = sorted(entry.iterdir(), key=lambda e: e.name)
            except OSError:
                inside = []
            expected = f"{check_id}.json"
            if [e.name for e in inside] != [expected]:
                listed = ", ".join(f"`{one_line(e.name, 60)}`" for e in inside[:5]) or "nothing"
                candidates.setdefault(check_id, []).append(
                    (label, None, f"artifact `{label}` must hold exactly `{expected}`, it holds {listed}"))
            else:
                candidates.setdefault(check_id, []).append((f"{label}/{expected}", entry / expected, ""))
        elif entry.is_file() and name.endswith(".json") and name[:-5] in known:
            candidates.setdefault(name[:-5], []).append((label, entry, ""))
        elif entry.is_file() and name.endswith(".json"):
            problems.append(f"`{label}`: unknown check `{one_line(name[:-5], 60)}`, not read")
        else:
            problems.append(f"`{label}`: not a findings-<check> artifact or a <check>.json file, not read")

    reports: dict[str, dict] = {}
    total = 0
    for check_id in sorted(candidates):
        found = candidates[check_id]
        if len(found) > 1:
            where = ", ".join(f"`{label}`" for label, _, _ in found)
            reports[check_id] = _rejected(check_id, f"reported more than once ({where}); one file per check")
            continue
        label, path, reason = found[0]
        if path is None:
            reports[check_id] = _rejected(check_id, reason)
            continue
        if path.is_symlink() or not path.is_file():
            reports[check_id] = _rejected(check_id, f"`{label}` is not a regular file")
            continue
        size = path.stat().st_size
        if size > MAX_REPORT_BYTES:
            reports[check_id] = _rejected(check_id, f"`{label}` has {size} bytes, over the {MAX_REPORT_BYTES} limit")
            continue
        total += size
        if total > MAX_TOTAL_BYTES:
            reports[check_id] = _rejected(check_id, f"the findings files together pass {MAX_TOTAL_BYTES} bytes")
            continue
        try:
            data = json.loads(path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            reports[check_id] = _rejected(check_id, f"`{label}` is not UTF-8 JSON")
            continue
        problem = report_problem(data, check_id)
        reports[check_id] = _rejected(check_id, f"`{label}`: {problem}") if problem else data
    return reports, problems


def load_reports(directory: Path, rules: dict | None = None) -> dict[str, dict]:
    return collect_reports(directory, rules if rules is not None else load_rules())[0]


# Each check job exits non-zero when its check fails, and GitHub records that result in the `needs` context of
# the jobs that wait for it. No file a job uploads can change that record, so the gate reads it as well: a
# required check passes only when its own job ended `success` AND its report does not say FAIL.
JOB_RESULTS = ("success", "failure", "cancelled", "skipped")


def job_results_from(raw: str) -> dict[str, str]:
    """{job id: result} from the JSON of `toJSON(needs)`. Raises ValueError when it is not that shape."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("needs is not a JSON object")
    results = {}
    for job, value in data.items():
        if not isinstance(value, dict) or value.get("result") not in JOB_RESULTS:
            raise ValueError(f"needs.{one_line(job, 60)} has no result")
        results[job] = value["result"]
    return results


def apply_job_results(reports: dict[str, dict], rules: dict, results: dict[str, str]) -> dict[str, dict]:
    """A copy of reports where every required check whose job did not end `success` is FAIL."""
    out = dict(reports)
    for check in rules.get("checks", []):
        check_id = check["id"]
        if check.get("advisory"):
            continue
        result = results.get(check_id, "missing from needs")
        if result == "success":
            continue
        report = out.get(check_id)
        if report is None:
            out[check_id] = {"check": check_id, "status": "fail", "findings": [],
                             "note": f"no report, and the job ended `{result}`"}
        elif report["status"] != "fail":
            out[check_id] = {**report, "status": "fail",
                             "note": f"the job ended `{result}` although its report says "
                                     f"{report['status'].upper()}" + (f"; {report['note']}" if report.get("note") else "")}
    return out


def reports_for(args, rules: dict) -> tuple[dict[str, dict], list[str]]:
    reports, problems = collect_reports(Path(args.dir), rules)
    if getattr(args, "needs_env", None):
        reports = apply_job_results(reports, rules, job_results_from(os.environ.get(args.needs_env, "")))
    return reports, problems


# A CommonMark code span: a run of n backticks, then text, then a run of exactly n backticks. Inside one, links
# and HTML are already inert; outside, "<" and "[" are escaped so text from a findings file (written by a job that
# ran the PR's code) cannot add a link, a link definition or an HTML block to the bot's comment.
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def inert(text: str, limit: int = 400) -> str:
    """One-line text with no live link or HTML outside code spans. Mentions and images are handled by neutralize."""
    text = one_line(text, limit).replace("\\`", "\\'")   # a backslash-escaped backtick never opens a code span
    out, last = [], 0
    for match in CODE_SPAN.finditer(text):
        out.append(text[last:match.start()].replace("<", "&lt;").replace("[", "\\["))
        out.append(match.group(0))
        last = match.end()
    out.append(text[last:].replace("<", "&lt;").replace("[", "\\["))
    return "".join(out)


def cell(text: str) -> str:
    return inert(text).replace("|", "\\|")


def code_block(text: str) -> list[str]:
    """Free Markdown (bench output, the AI review) as a fenced code block: shown as written, never rendered.
    Every run of three backticks is broken, so no line inside can close the fence (a ~~~ line cannot close a
    backtick fence). Inside the block no HTML tag, link, heading or </details> takes effect."""
    return ["```", text.replace("```", "'" * 3), "```"]


def gate_result(reports: dict[str, dict], rules: dict) -> tuple[str, list[str], list[str]]:
    """(pass|warn|fail, failed check ids, warned check ids). A required check that never reported fails."""
    failed, warned = [], []
    for check in rules.get("checks", []):
        report = reports.get(check["id"])
        status = report["status"] if report else ("skip" if check.get("advisory") else "fail")
        if check.get("advisory"):
            continue
        if status == "fail":
            failed.append(check["id"])
        elif status == "warn":
            warned.append(check["id"])
    return ("fail" if failed else "warn" if warned else "pass"), failed, warned


def render_summary(reports: dict[str, dict], rules: dict, *, run_url: str = "", limit: int = MAX_CHARS,
                   problems: list[str] = (), notices: list[str] = ()) -> str:
    scan_rules = data_scan.Rules.from_dict(rules.get("data_scan"))
    marker = rules.get("comment", {}).get("marker", MARKER)
    policy = reports.get("policy", {})
    extra = policy.get("extra", {})
    gate, failed, warned = gate_result(reports, rules)

    def build(include_details: bool, top: int) -> str:
        out = [marker, "## SprintForge PR review", ""]
        head = extra.get("head_sha", "")[:7]
        context = []
        if head:
            context.append(f"commit `{head}`")
        if extra.get("base"):
            context.append(f"into `{extra['base']}`")
        if extra.get("changed_files") is not None and policy:
            context.append(f"{extra['changed_files']} changed file(s)")
        verdict = {"pass": "PASS", "warn": "PASS with warnings", "fail": "FAIL"}[gate]
        line = f"**Gate: {verdict}**"
        if failed:
            line += " (failed: " + ", ".join(failed) + ")"
        elif warned:
            line += " (warnings: " + ", ".join(warned) + ")"
        out.append(line)
        for notice in notices:
            out += ["", f"**{redact(one_line(notice, 600), scan_rules)}**"]
        if context:   # commit and base come from GitHub's metadata, but go through inert() all the same
            out += ["", inert(context[0][0].upper() + ", ".join(context)[1:] + ".", 600)
                    + (f" [Workflow run]({run_url})" if run_url else "")]
        elif run_url:
            out += ["", f"[Workflow run]({run_url})"]
        out += ["", "| Check | Result | Top findings |", "|---|---|---|"]
        for check in rules.get("checks", []):
            report = reports.get(check["id"])
            if report is None:
                status = "SKIP" if check.get("advisory") else "FAIL"
                text = "not run" if check.get("advisory") else "no result: the job did not report"
            else:
                status = report["status"].upper()
                items = []
                for f in report.get("findings", [])[:top]:
                    where = f"`{f['file']}:{f['line']}` " if f.get("file") and f.get("line") else (
                        f"`{f['file']}` " if f.get("file") else "")
                    items.append(where + redact(f.get("message", ""), scan_rules))
                more = len(report.get("findings", [])) - top
                if more > 0:
                    items.append(f"and {more} more")
                if report.get("note"):
                    items.insert(0, redact(report["note"], scan_rules))
                if not items and report.get("steps"):
                    items.append(", ".join(f"{s['label']} ok" for s in report["steps"]))
                text = "<br>".join(cell(i) for i in items) or "nothing found"
            title = check.get("title", check["id"]) + (" (advisory)" if check.get("advisory") else "")
            out.append(f"| {cell(title)} | {status} | {text} |")
        if problems:
            out += ["", "### Reports refused", "",
                    "These files named no known check or broke the layout, so they were not read:", ""]
            out += [f"- {cell(redact(p, scan_rules))}" for p in list(problems)[:20]]
        if extra.get("areas"):
            out += ["", "### What changed, by area", "", "| Area | Files | Lines + / - |", "|---|---|---|"]
            for area in extra["areas"]:
                out.append(f"| {cell(area['name'])} | {area['files']} | +{area['added']} / -{area['removed']} |")
        flags = list(extra.get("flags", []))
        if flags:
            out += ["", "### Risk flags", ""] + [f"- {inert(redact(f, scan_rules), 2000)}" for f in flags]
        bench = reports.get("bench")
        out += ["", "### Benchmarks", ""]
        if bench and bench.get("details_md") and include_details:
            out += ["<details><summary>bench_check output (runner numbers; timings only warn)</summary>", ""]
            out += code_block(redact(bench["details_md"], scan_rules)) + ["", "</details>"]
        elif bench:
            out.append(inert(redact(bench.get("note") or f"bench_check: {bench['status']}", scan_rules), 2000))
        else:
            out.append("bench_check did not report.")
        out += ["", "### Still to verify on the server (people, not CI)", ""]
        touched = extra.get("touched_paths", [])
        for item in rules.get("server_checklist", []):
            when = item.get("when", [])
            if not when or any(p.startswith(tuple(when)) for p in touched):
                out.append(f"- [ ] {item['item']}")
        ai = reports.get("ai-review")
        if ai and ai.get("details_md") and include_details:
            # The model read an untrusted diff, so its text is shown as code: a planted </details>, heading,
            # link or HTML tag stays inside the collapsed block as plain text.
            out += ["", "### AI review (advisory, never a required check)", "",
                    "<details><summary>What the model noted, shown as plain text. A person decides.</summary>", ""]
            out += code_block(redact(ai["details_md"], scan_rules)) + ["", "</details>"]
        out += ["", "---", "The checks run in `.github/workflows/pr-review.yml`. This comment is posted by "
                "`.github/workflows/pr-review-post.yml` from the default branch and updated in place on "
                "every push. CI ran on a GitHub runner, not on the Room 2011 server: nothing here was seen on the "
                "server. See `docs/handbook/ci-and-review.md`."]
        # the whole body, so no free text (AI notes, step output, findings, flags) can notify anyone
        return neutralize("\n".join(out) + "\n")

    for include_details, top in ((True, 5), (False, 5), (False, 2), (False, 0)):
        body = build(include_details, top)
        if len(body) < limit:
            return body
    return body[: limit - 200] + "\n\n(truncated to fit the comment size limit)\n"


def cmd_summarize(args) -> int:
    rules = load_rules(Path(args.rules))
    reports, problems = reports_for(args, rules)
    body = render_summary(reports, rules, run_url=args.run_url or "", problems=problems)
    Path(args.out).write_text(body, encoding="utf-8", newline="\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(body.replace(rules.get("comment", {}).get("marker", MARKER), "", 1))
    gate, failed, warned = gate_result(reports, rules)
    print(f"summary written to {args.out} ({len(body)} chars); gate {gate}")
    return 0


def cmd_gate(args) -> int:
    rules = load_rules(Path(args.rules))
    gate, failed, warned = gate_result(reports_for(args, rules)[0], rules)
    for check in failed:
        print(f"FAIL {check}")
    for check in warned:
        print(f"WARN {check}")
    print(f"gate: {gate}")
    if args.output:
        with open(args.output, "a", encoding="utf-8", newline="\n") as stream:
            stream.write(f"gate={gate}\n")
    return 0 if args.exit_zero else (1 if gate == "fail" else 0)


# ---------------------------------------------------------------- post (an automated send)

class Refused(Exception):
    """Nothing was sent."""


@dataclass(frozen=True)
class Target:
    repo: str
    number: int


@dataclass(frozen=True)
class Body:
    data: bytes       # the exact bytes read once from comment.md
    text: str
    sha256: str
    payload: bytes    # the exact JSON sent; its "body" is bound to sha256
    payload_sha256: str


GhRunner = Callable[[list[str]], tuple[int, str, str]]
GhDownload = Callable[[list[str], Path], tuple[int, str]]

# On the runner gh is called by absolute path with a fixed PATH, so nothing that an earlier step (or a planted
# file) put in a folder that comes first on PATH, such as ~/.local/bin, can stand in for it while it holds the
# write token. A laptop (Windows) finds gh on PATH as usual.
GH_BIN = "/usr/bin/gh"
GH_PATH = "/usr/bin:/bin"


def gh_command(windows: bool = os.name == "nt") -> list[str]:
    return ["gh"] if windows else [GH_BIN]


def gh_env(windows: bool = os.name == "nt") -> dict[str, str]:
    env = dict(os.environ)
    if not windows:
        env["PATH"] = GH_PATH
    return env


def gh_runner(args: list[str]) -> tuple[int, str, str]:
    try:
        result = subprocess.run([*gh_command(), *args], env=gh_env(), capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
    except OSError as exc:
        return 127, "", f"could not start {gh_command()[0]} ({exc.strerror})"
    return result.returncode, result.stdout, result.stderr


def gh_download(args: list[str], path: Path) -> tuple[int, str]:
    """Run gh with its standard output going to a new file (an artifact zip is binary)."""
    try:
        with open(path, "xb") as stream:
            result = subprocess.run([*gh_command(), *args], env=gh_env(), stdout=stream, stderr=subprocess.PIPE)
    except OSError as exc:
        return 127, f"could not start {gh_command()[0]} ({exc.strerror})"
    return result.returncode, result.stderr.decode("utf-8", "replace")


# ---------------------------------------------------------------- fetching the findings (the posting job)
#
# The posting job does not use actions/download-artifact. Its extractor (v4.3.0, and v8.0.2 as read by the
# verifier) strips only leading `../` from a zip entry name, so an entry such as `a/../../../../.local/bin/gh`
# lands outside the target folder (confirmed from the bundled code, not exercised on a runner). A job that runs
# the PR's code could get such a zip uploaded. So the base branch's code lists this run's artifacts through the
# API, downloads each zip into a private temporary folder, and copies out exactly one regular file per zip whose
# name is a plain `<name>.json`. It never uses an entry name as a path beyond that check, never follows a link
# and never writes outside the destination folder.
ARTIFACT_NAME = re.compile(r"^findings-([a-z0-9][a-z0-9-]{0,62})$")
MEMBER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}\.json$")
RUN_ID = re.compile(r"^[0-9]{1,20}$")
MAX_ZIP_BYTES = MAX_REPORT_BYTES + 64 * 1024


def extract_report(zip_path: Path, folder: Path) -> str | None:
    """Copy the one report out of an artifact zip into folder/<name>.json. Returns why it was refused, or None."""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            if len(infos) != 1:
                return f"its zip holds {len(infos)} entries; exactly one file is allowed"
            info = infos[0]
            name = info.filename
            if not MEMBER_NAME.match(name):
                return f"its zip entry has an unsafe or unexpected name `{one_line(name, 60)}`, not extracted"
            kind = stat.S_IFMT(info.external_attr >> 16)
            if info.is_dir() or kind not in (0, stat.S_IFREG):
                return f"its zip entry `{name}` is not a regular file"
            if info.flag_bits & 0x1:
                return f"its zip entry `{name}` is encrypted"
            if info.file_size > MAX_REPORT_BYTES:
                return f"its zip entry `{name}` unpacks to {info.file_size} bytes, over the {MAX_REPORT_BYTES} limit"
            with archive.open(info) as source:
                data = source.read(MAX_REPORT_BYTES + 1)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, RuntimeError, NotImplementedError, EOFError,
            zlib.error, ValueError):
        return "it is not a readable zip"
    if len(data) > MAX_REPORT_BYTES:
        return f"its zip entry `{name}` unpacks to more than {MAX_REPORT_BYTES} bytes"
    folder.mkdir()
    with open(folder / name, "xb") as stream:
        stream.write(data)
    return None


def fetch_artifacts(repo: str, run_id: str, dest: Path, known: set[str], *, gh: GhRunner = gh_runner,
                    download: GhDownload = gh_download, log: Callable[[str], None] = print
                    ) -> tuple[list[str], dict[str, str]]:
    """Download this run's findings-* artifacts into dest/findings-<id>/<id>.json (dest must not exist yet).

    Returns (problems, refused): problems name artifacts that were not read at all; refused maps a known check
    id to why its artifact was not used, and that check then fails. Raises Refused when nothing can be trusted
    (a bad run id, a destination that already exists, or a listing that failed)."""
    if not REPO_NAME.match(repo or "") or not RUN_ID.match(run_id or ""):
        raise Refused("the repository or run id is not in the expected form")
    dest = Path(dest)
    try:
        dest.mkdir(parents=True)
    except OSError:
        raise Refused(f"the findings folder {dest} already exists or cannot be made; it must start empty") from None
    jq = ".artifacts[] | {id: .id, name: .name, size: .size_in_bytes, expired: .expired}"
    code, out, err = gh(["api", "--paginate", f"repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100",
                         "--jq", jq])
    if code:
        raise Refused(f"could not list this run's artifacts ({one_line(err)})")
    items = []
    for line in out.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            raise Refused("the artifact listing is not JSON") from None
        if (not isinstance(item, dict) or not isinstance(item.get("id"), int) or isinstance(item["id"], bool)
                or not isinstance(item.get("name"), str) or not isinstance(item.get("size"), int)):
            raise Refused("the artifact listing has an entry without an id, a name or a size")
        items.append(item)
    if len(items) > MAX_ENTRIES:
        raise Refused(f"this run has {len(items)} artifacts, more than {MAX_ENTRIES}; nothing was read")
    log(f"artifacts: {len(items)} listed for run {run_id}")

    problems: list[str] = []
    refused: dict[str, str] = {}
    chosen: dict[str, dict] = {}
    for item in items:
        name = item["name"]
        label = one_line(name, 80)
        match = ARTIFACT_NAME.match(name)
        if not match:
            problems.append(f"artifact `{label}`: not a findings-<check> artifact, not downloaded")
            continue
        check_id = match.group(1)
        if check_id not in known:
            problems.append(f"artifact `{label}`: unknown check `{check_id}`, not downloaded")
        elif check_id in chosen or (check_id in refused and "more than once" not in refused[check_id]):
            chosen.pop(check_id, None)
            refused[check_id] = f"artifact `{label}` was uploaded more than once; one per check"
        elif check_id in refused:
            continue
        elif item.get("expired"):
            refused[check_id] = f"artifact `{label}` has expired"
        elif not 0 <= item["size"] <= MAX_ZIP_BYTES:
            refused[check_id] = f"artifact `{label}` has {item['size']} bytes, over the {MAX_ZIP_BYTES} limit"
        else:
            chosen[check_id] = item

    with tempfile.TemporaryDirectory(prefix="sf-findings-zips-") as temp:
        total = 0
        for check_id in sorted(chosen):
            item = chosen[check_id]
            label = one_line(item["name"], 80)
            zip_path = Path(temp) / f"{item['id']}.zip"
            code, err = download(["api", f"repos/{repo}/actions/artifacts/{item['id']}/zip"], zip_path)
            if code:
                refused[check_id] = f"artifact `{label}` could not be downloaded ({one_line(err, 120)})"
                continue
            size = zip_path.stat().st_size
            total += size
            if size > MAX_ZIP_BYTES or total > MAX_TOTAL_BYTES:
                refused[check_id] = f"artifact `{label}` is too large ({size} bytes)"
                continue
            reason = extract_report(zip_path, dest / item["name"])
            if reason:
                refused[check_id] = f"artifact `{label}`: {reason}"
    for check_id, reason in sorted(refused.items()):
        log(f"refused artifact for {check_id}: {reason}")
    return problems, refused


def verify_target(event_name: str, event: dict, repo: str) -> Target:
    if event_name != "pull_request":
        raise Refused(f"event is {event_name!r}, not 'pull_request'; the sticky comment is only posted for a PR")
    if not REPO_NAME.match(repo or ""):
        raise Refused("GITHUB_REPOSITORY is missing or not owner/name")
    pr = event.get("pull_request")
    if not isinstance(pr, dict):
        raise Refused("the event has no pull_request object")
    number = pr.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        raise Refused("the event has no valid pull request number")
    if "number" in event and event["number"] != number:
        raise Refused("the event's number and pull_request.number disagree")
    event_repo = (event.get("repository") or {}).get("full_name")
    base_repo = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
    head_repo = ((pr.get("head") or {}).get("repo") or {}).get("full_name")
    if event_repo != repo or base_repo != repo:
        raise Refused(f"the event's repository does not match GITHUB_REPOSITORY ({repo})")
    if head_repo != repo:
        raise Refused("the PR comes from a fork (or its head repository is gone); not posting")
    return Target(repo, number)


def load_body(path: Path, rules: dict) -> Body:
    data = path.read_bytes()  # read once; everything below uses these bytes
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Refused(f"the comment body is not UTF-8: {exc}") from None
    marker = rules.get("comment", {}).get("marker", MARKER)
    limit = int(rules.get("comment", {}).get("max_chars", MAX_CHARS))
    if not text.startswith(marker):
        raise Refused(f"the comment body does not start with the marker {marker}")
    if len(text) >= limit:
        raise Refused(f"the comment body has {len(text)} characters; the limit is under {limit}")
    if any(p.search(text) for p in (MENTION, MD_IMAGE, MD_REF_IMAGE, MD_REF_DEF, HTML_IMAGE)):
        raise Refused("the comment body has an @mention or an image that summarize did not neutralize; nobody "
                      "verified who it would notify, so not posting")
    hits = [f for f in data_scan.scan_text(text.replace(ZWSP, ""), data_scan.Rules.from_dict(rules.get("data_scan")),
                                           "comment.md")
            if f.severity == "fail"]
    if hits:
        raise Refused(f"data_scan found {len(hits)} problem(s) in the comment body (first on line {hits[0].line}); "
                      "not posting")
    payload = json.dumps({"body": text}, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    if hashlib.sha256(json.loads(payload)["body"].encode("utf-8")).hexdigest() != digest:
        raise Refused("the serialized payload does not carry the verified body")
    return Body(data, text, digest, payload, hashlib.sha256(payload).hexdigest())


def body_sha(comment: dict) -> str:
    return hashlib.sha256(str(comment.get("body", "")).encode("utf-8")).hexdigest()


def post_comment(target: Target, body: Body, rules: dict, gh: GhRunner = gh_runner,
                 log: Callable[[str], None] = print, before_send: Callable[[], object] | None = None) -> int:
    """List the existing comments, run before_send, then send once and read the comment back. before_send is the
    last recheck of the PR: it runs after the comment lookup, immediately before the POST or PATCH, so nothing
    that changes while the comments are listed is missed (KI-44). Skipped or Refused from it propagates to the
    caller with nothing sent."""
    marker = rules.get("comment", {}).get("marker", MARKER)
    bot = rules.get("comment", {}).get("bot_login", "github-actions[bot]")
    log(f"target: repo={target.repo} pr={target.number}")
    log(f"body: sha256={body.sha256} chars={len(body.text)} payload_sha256={body.payload_sha256}")

    # find our existing sticky comment (by marker AND author); a failed lookup refuses, it never guesses
    jq = f'.[] | {{id: .id, login: .user.login, sticky: (.body | startswith("{marker}"))}}'
    code, out, err = gh(["api", "--paginate", f"repos/{target.repo}/issues/{target.number}/comments", "--jq", jq])
    if code:
        log(f"refused: could not list the PR's comments ({one_line(err)}); nothing sent")
        return 2
    existing = []
    for line in out.splitlines():
        if line.strip():
            item = json.loads(line)
            if item.get("sticky") and item.get("login") == bot:
                existing.append(int(item["id"]))
    if len(existing) > 1:
        log(f"note: {len(existing)} sticky comments found; updating the oldest ({min(existing)}) only")
    if before_send:
        before_send()           # may raise Skipped or Refused: nothing has been sent yet

    with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as stream:
        stream.write(body.payload)
        payload_path = stream.name
    try:
        if existing:
            comment_id = min(existing)
            method, endpoint = "PATCH", f"repos/{target.repo}/issues/comments/{comment_id}"
        else:
            method, endpoint = "POST", f"repos/{target.repo}/issues/{target.number}/comments"
        # the one and only send
        code, out, err = gh(["api", "-X", method, endpoint, "--input", payload_path])
    finally:
        os.unlink(payload_path)
    try:
        sent = json.loads(out) if not code else None
    except ValueError:
        sent = None
    status = HTTP_STATUS.search(err or "") if code else None
    if status and 400 <= int(status.group(1)) < 500 and int(status.group(1)) != 408:
        # GitHub answered and turned the request down (for example 403 'Resource not accessible by
        # integration'): a definite refusal, not an unknown outcome. Still never retried.
        log(f"refused by GitHub (nothing posted): {method} {endpoint} returned HTTP {status.group(1)} "
            f"({one_line(err)}). Not retrying.")
        return 5
    if code or not isinstance(sent, dict) or not isinstance(sent.get("id"), int):
        log(f"outcome unknown: {method} {endpoint} returned exit {code} ({one_line(err)}). Not retrying; "
            "the next push or a person rerunning the job will reconcile the sticky comment.")
        return 3
    comment_id = sent["id"]
    log(f"submitted: {method} comment id {comment_id}")

    code, out, err = gh(["api", f"repos/{target.repo}/issues/comments/{comment_id}"])
    try:
        back = json.loads(out) if not code else None
    except ValueError:
        back = None
    if not isinstance(back, dict):
        log(f"outcome unknown: could not read comment {comment_id} back ({one_line(err)}). Not resending.")
        return 3
    issue_url = str(back.get("issue_url", "")).lower()
    if not issue_url.endswith(f"/repos/{target.repo}/issues/{target.number}".lower()):
        log(f"mismatch: comment {comment_id} is not on {target.repo}#{target.number}. Not resending.")
        return 4
    if body_sha(back) != body.sha256:
        log(f"mismatch: comment {comment_id} reads back with sha256={body_sha(back)}, expected {body.sha256}. "
            "Not resending.")
        return 4
    log(f"verified: comment id {comment_id} on {target.repo}#{target.number} reads back with sha256={body.sha256}")
    return 0


def cmd_post(args) -> int:
    rules = load_rules(Path(args.rules))
    try:
        event = json.loads(Path(args.event).read_text(encoding="utf-8"))
        target = verify_target(args.event_name, event, args.repo)
        body = load_body(Path(args.body), rules)
    except (OSError, ValueError, Refused) as exc:
        print(f"refused: {exc}; nothing sent")
        return 2
    if args.dry_run:
        print(f"dry run: would post to {target.repo}#{target.number}, body sha256={body.sha256}; nothing sent")
        return 0
    return post_comment(target, body, rules)


def publish(rules: dict, event_name: str, event: dict, repo: str, artifacts: Path, needs_raw: str,
            expected: str, run_url: str, out: Path, *, gh: GhRunner = gh_runner,
            download: GhDownload = gh_download, run_id: str = "",
            log: Callable[[str], None] = print, dry_run: bool = False) -> int:
    """The posting job. Run from the base branch's checkout. The findings were written by jobs that ran the PR's
    code, so they are data: validated, never executed, never trusted for the target or the verdict. With run_id,
    this run's findings-* artifacts are fetched into `artifacts` (a folder that must not exist yet) first."""
    try:
        target = verify_target(event_name, event, repo)          # from the event only, before anything else
        results = job_results_from(needs_raw)
        known = {c["id"] for c in rules.get("checks", []) if isinstance(c, dict) and isinstance(c.get("id"), str)}
        fetched, refused = (fetch_artifacts(target.repo, run_id, Path(artifacts), known, gh=gh, download=download,
                                            log=log) if run_id else ([], {}))
    except (ValueError, Refused) as exc:
        log(f"refused: {exc}; nothing sent")
        return 2
    reports, problems = collect_reports(Path(artifacts), rules)
    for check_id, reason in refused.items():
        reports[check_id] = _rejected(check_id, reason)
    pr = event["pull_request"]
    return render_and_post(rules, target, reports, fetched + problems, results, expected,
                           str((pr.get("head") or {}).get("sha") or ""), str((pr.get("base") or {}).get("ref") or ""),
                           run_url, Path(out), gh=gh, log=log, dry_run=dry_run)


def render_and_post(rules: dict, target: Target, reports: dict[str, dict], problems: list[str],
                    results: dict[str, str], expected: str, head_sha: str, base_ref: str, run_url: str, out: Path,
                    *, gh: GhRunner = gh_runner, log: Callable[[str], None] = print, dry_run: bool = False,
                    before_send: Callable[[], object] | None = None) -> int:
    """Apply each job's own result, decide the gate with this copy of the code, render, check and post. The commit
    and base branch in the comment come from the caller (GitHub's metadata), never from a findings file.
    before_send may raise Skipped or Refused to stop the send. post_comment calls it after listing the existing
    comments, immediately before the POST or PATCH; a dry run calls it here instead."""
    reports = apply_job_results(reports, rules, results)
    if isinstance((reports.get("policy") or {}).get("extra"), dict):
        extra = {**reports["policy"]["extra"], "head_sha": head_sha[:40], "base": base_ref}
        reports["policy"] = {**reports["policy"], "extra": extra}
    gate = gate_result(reports, rules)[0]
    agree = expected in ("pass", "warn", "fail") and (gate == "fail") == (expected == "fail")
    notices = [] if agree else [
        f"The base branch's check of these reports says {gate.upper()}, which does not agree with the summary "
        f"job ({expected.upper() if expected else 'no verdict'}). Treat this PR as failing until the CI owner "
        "has looked."]
    text = render_summary(reports, rules, run_url=run_url, problems=problems, notices=notices)
    Path(out).write_text(text, encoding="utf-8", newline="\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("Rendered from the base branch's tools/pr_review.py:\n\n"
                         + text.replace(rules.get("comment", {}).get("marker", MARKER), "", 1))
    try:
        body = load_body(Path(out), rules)
        if dry_run and before_send:
            before_send()
    except Skipped as exc:
        log(f"skipped: {exc}; nothing sent")
        return 0
    except (OSError, Refused) as exc:
        log(f"refused: {exc}; nothing sent")
        return 2
    if dry_run:
        log(f"dry run: would post to {target.repo}#{target.number}, body sha256={body.sha256}; nothing sent")
        code = 0
    else:
        try:
            code = post_comment(target, body, rules, gh=gh, log=log, before_send=before_send)
        except Skipped as exc:
            log(f"skipped: {exc}; nothing sent")
            return 0
        except Refused as exc:
            log(f"refused: {exc}; nothing sent")
            return 2
    log(f"base branch gate: {gate}; summary job gate: {expected or 'none'}; {'agree' if agree else 'DISAGREE'}")
    if code:
        return code
    return 0 if agree else 6


def cmd_publish(args) -> int:
    rules = load_rules(Path(args.rules))
    try:
        event = json.loads(Path(args.event).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"refused: could not read the event ({exc}); nothing sent")
        return 2
    return publish(rules, args.event_name, event, args.repo, Path(args.artifacts),
                   os.environ.get(args.needs_env, ""), args.expected_gate or "", args.run_url or "",
                   Path(args.out), run_id=args.run_id or "", dry_run=args.dry_run)



# ---------------------------------------------------------------- the base-side posting workflow (KI-44)
#
# .github/workflows/pr-review-post.yml runs on workflow_run after a "PR review" run completes. GitHub reads that
# file from the default branch, so a PR cannot change it, and it checks out only the default branch's code. Its
# input is the finished run's id (from the workflow_run event). Everything about the PR is then read from GitHub:
# the run (its event, workflow file, repository, head repository and head commit), the PR number (the run's
# own pull_requests list, which must name exactly one PR; never a search by commit), the PR itself (open, same
# head commit, same repository, same base branch as the run tested) and the run's job results. The artifacts
# are data: validated as before, and never trusted for the target, the commit, the base branch or a job's
# result.
PR_WORKFLOW_PATH = ".github/workflows/pr-review.yml"
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
JOB_CONCLUSIONS = {"success": "success", "failure": "failure", "cancelled": "cancelled", "skipped": "skipped",
                   "timed_out": "failure", "action_required": "failure", "neutral": "failure", "stale": "failure",
                   "startup_failure": "failure"}


class Skipped(Exception):
    """Nothing to post and nothing wrong: a fork, a cancelled run, a closed PR or a PR that moved on."""


@dataclass(frozen=True)
class RunIdentity:
    target: Target
    run_id: str
    head_sha: str
    base_ref: str
    base_sha: str
    results: dict       # job name -> success | failure | cancelled | skipped, from the jobs API


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _api_json(gh: GhRunner, path: str, what: str):
    code, out, err = gh(["api", path])
    if code:
        raise Refused(f"could not read {what} ({one_line(err)})")
    try:
        return json.loads(out)
    except ValueError:
        raise Refused(f"{what} is not JSON") from None


def _full_name(value) -> str:
    return str(value.get("full_name") or "") if isinstance(value, dict) else ""


def _repo_url_is(value, repo: str) -> bool:
    url = value.get("url") if isinstance(value, dict) else None
    return isinstance(url, str) and url.lower().endswith(f"/repos/{repo}".lower())


@dataclass(frozen=True)
class RunPull:
    """The one pull request GitHub itself associated with the run, and the base branch that run tested."""
    number: int
    base_ref: str


def run_pull(run: dict, repo: str, head_sha: str) -> RunPull:
    """The PR from the run's own pull_requests list (the same list the workflow_run payload carries), which must
    name exactly one PR, at the run's head commit, in and into this repository. There is no fallback: an empty
    list or more than one PR is refused, because several branches (and PRs) can share one commit."""
    listed = run.get("pull_requests")
    if not isinstance(listed, list) or not listed:
        raise Refused("the run names no pull request; not guessing one from the head commit")
    if len(listed) > 1:
        numbers = sorted(str(p.get("number")) for p in listed if isinstance(p, dict))
        raise Refused(f"the run names more than one pull request ({', '.join(numbers)}); not guessing")
    entry = listed[0]
    if not isinstance(entry, dict) or not _whole(entry.get("number")):
        raise Refused("the run's pull request entry has no number")
    head, base = entry.get("head") or {}, entry.get("base") or {}
    if not isinstance(head, dict) or not isinstance(base, dict):
        raise Refused("the run's pull request entry has no head or base")
    if head.get("sha") != head_sha:
        raise Refused(f"the run's pull request entry is not at the run's head commit {head_sha[:7]}")
    if not _repo_url_is(base.get("repo"), repo):
        raise Refused(f"the run's pull request does not target {repo}")
    if not _repo_url_is(head.get("repo"), repo):
        raise Skipped("the run's pull request comes from a fork (or its head repository is gone)")
    base_ref = base.get("ref")
    if not isinstance(base_ref, str) or not base_ref or len(base_ref) > 255:
        raise Refused("the run's pull request entry has no base branch")
    return RunPull(entry["number"], base_ref)


def check_pr_head(repo: str, number: int, head_sha: str, gh: GhRunner, base_ref: str) -> dict:
    """The PR as GitHub has it now: open, in this repository, from this repository, at head_sha, and still into
    base_ref (the branch the run tested). A PR retargeted to another branch since the run is refused."""
    pr = _api_json(gh, f"repos/{repo}/pulls/{number}", f"pull request #{number}")
    if not isinstance(pr, dict) or pr.get("number") != number:
        raise Refused(f"the API did not return pull request #{number}")
    if _full_name((pr.get("base") or {}).get("repo")) != repo:
        raise Refused(f"pull request #{number} does not target {repo}")
    if _full_name((pr.get("head") or {}).get("repo")) != repo:
        raise Skipped(f"pull request #{number} comes from a fork (or its head repository is gone)")
    if pr.get("state") != "open":
        raise Skipped(f"pull request #{number} is {one_line(pr.get('state'), 20)}, not open")
    if (pr.get("head") or {}).get("sha") != head_sha:
        raise Skipped(f"pull request #{number} has a newer commit than the run's {head_sha[:7]}; that run posts")
    if (pr.get("base") or {}).get("ref") != base_ref:
        raise Refused(f"pull request #{number} now targets {one_line((pr.get('base') or {}).get('ref'), 60)!r}, "
                      f"not {one_line(base_ref, 60)!r}, the branch the run tested")
    return pr


def recheck_run(repo: str, run_id: str, number: int, head_sha: str, base_ref: str, gh: GhRunner) -> dict:
    """The last check before the send: read the run again and require the same one-PR association (the same
    number, head commit, base repository and tested base branch), then the PR itself (check_pr_head)."""
    run = _api_json(gh, f"repos/{repo}/actions/runs/{run_id}", f"workflow run {run_id}")
    if not isinstance(run, dict) or run.get("id") != int(run_id) or run.get("head_sha") != head_sha:
        raise Refused(f"workflow run {run_id} no longer reads back at head commit {head_sha[:7]}")
    if run.get("status") != "completed":  # someone reran it while the comments were listed: the rerun's poster posts
        raise Skipped(f"workflow run {run_id} is running again; its own posting run will post")
    tested = run_pull(run, repo, head_sha)
    if tested.number != number or tested.base_ref != base_ref:
        raise Refused(f"workflow run {run_id} is now associated with #{tested.number} into "
                      f"{one_line(tested.base_ref, 60)!r}, not #{number} into {one_line(base_ref, 60)!r}")
    return check_pr_head(repo, number, head_sha, gh, base_ref)


def run_job_results(repo: str, run_id: str, gh: GhRunner) -> dict[str, str]:
    """{job name: result} of the latest attempt of the run. A name seen twice counts as failure unless every
    copy succeeded, so a duplicate job cannot hide a failed one."""
    jq = ".jobs[] | {name: .name, conclusion: .conclusion}"
    code, out, err = gh(["api", "--paginate", f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100",
                         "--jq", jq])
    if code:
        raise Refused(f"could not list the run's jobs ({one_line(err)})")
    results: dict[str, str] = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        try:
            job = json.loads(line)
        except ValueError:
            raise Refused("the job listing is not JSON") from None
        if not isinstance(job, dict) or not isinstance(job.get("name"), str):
            raise Refused("the job listing has an entry without a name")
        result = JOB_CONCLUSIONS.get(job.get("conclusion"), "failure")
        name = job["name"]
        results[name] = result if name not in results or results[name] == result == "success" else "failure"
    return results


def verify_run(repo: str, run_id: str, *, gh: GhRunner = gh_runner) -> RunIdentity:
    """Who the finished PR review run belongs to, from GitHub's metadata only. Raises Skipped (fork, cancelled,
    stale, closed) or Refused (anything that does not look like this repository's own PR review run)."""
    if not REPO_NAME.match(repo or "") or not RUN_ID.match(run_id or ""):
        raise Refused("the repository or run id is not in the expected form")
    run = _api_json(gh, f"repos/{repo}/actions/runs/{run_id}", f"workflow run {run_id}")
    if not isinstance(run, dict) or run.get("id") != int(run_id):
        raise Refused(f"the API did not return workflow run {run_id}")
    if run.get("event") != "pull_request":
        raise Refused(f"the run's event is {one_line(run.get('event'), 40)!r}, not 'pull_request'")
    if str(run.get("path") or "").split("@", 1)[0] != PR_WORKFLOW_PATH:
        raise Refused(f"the run is not from {PR_WORKFLOW_PATH}")
    if _full_name(run.get("repository")) != repo:
        raise Refused(f"the run does not belong to {repo}")
    if _full_name(run.get("head_repository")) != repo:
        raise Skipped("the run is for a PR from a fork (or its head repository is gone); forks get no comment")
    if run.get("status") != "completed":
        raise Refused("the run has not completed")
    if run.get("conclusion") in ("cancelled", "skipped"):
        raise Skipped(f"the run ended {run.get('conclusion')}; a newer run posts")
    head_sha = run.get("head_sha")
    if not isinstance(head_sha, str) or not FULL_SHA.match(head_sha):
        raise Refused("the run has no full head commit")
    tested = run_pull(run, repo, head_sha)
    number, base_ref = tested.number, tested.base_ref
    pr = check_pr_head(repo, number, head_sha, gh, base_ref)
    base_sha = str((pr.get("base") or {}).get("sha") or "")
    if not FULL_SHA.match(base_sha):
        raise Refused(f"pull request #{number} has no base commit")
    return RunIdentity(Target(repo, number), run_id, head_sha, base_ref, base_sha, run_job_results(repo, run_id, gh))


def identify(repo: str, run_id: str, output: Path, *, gh: GhRunner = gh_runner,
             log: Callable[[str], None] = print) -> int:
    """Write ok, pr, head_sha, base_sha and ai_ready (the secrets and data jobs succeeded) to GITHUB_OUTPUT. Only
    checked values are written; a reason goes to the log. Exit 0 for a skip, 2 for a refusal (ok=no in both)."""
    try:
        who = verify_run(repo, run_id, gh=gh)
    except (Skipped, Refused) as exc:
        with open(output, "a", encoding="utf-8", newline="\n") as stream:
            stream.write("ok=no\n")
        skipped = isinstance(exc, Skipped)
        log(f"{'skipped' if skipped else 'refused'}: {exc}")
        return 0 if skipped else 2
    ai_ready = all(who.results.get(job) == "success" for job in ("secrets", "data"))
    with open(output, "a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"ok=yes\npr={who.target.number}\nhead_sha={who.head_sha}\nbase_sha={who.base_sha}\n"
                     f"ai_ready={'yes' if ai_ready else 'no'}\n")
    log(f"identified: {repo}#{who.target.number} at {who.head_sha} (run {run_id}); AI review inputs "
        f"{'ready' if ai_ready else 'not ready (secrets or data did not pass)'}")
    return 0


def publish_run(rules: dict, repo: str, run_id: str, this_run_id: str, artifacts: Path, run_url: str, out: Path,
                *, gh: GhRunner = gh_runner, download: GhDownload = gh_download,
                log: Callable[[str], None] = print, dry_run: bool = False) -> int:
    """The posting job of pr-review-post.yml. The target, commit, base branch and job results come from GitHub's
    metadata for run_id; its findings-* artifacts are fetched as data (ai-review excepted). The advisory
    ai-review report is taken only from this_run_id, the base-side run that made it. `artifacts` must not exist."""
    try:
        who = verify_run(repo, run_id, gh=gh)
        if not RUN_ID.match(this_run_id or ""):
            raise Refused("this run's id is not in the expected form")
        if Path(artifacts).exists():
            raise Refused(f"the findings folder {artifacts} already exists; it must start empty")
        known = {c["id"] for c in rules.get("checks", []) if isinstance(c, dict) and isinstance(c.get("id"), str)}
        pr_dir, ai_dir = Path(artifacts) / "pr-run", Path(artifacts) / "this-run"
        fetched, refused = fetch_artifacts(repo, run_id, pr_dir, known - {"ai-review"}, gh=gh, download=download,
                                           log=log)
        ai_fetched, ai_refused = fetch_artifacts(repo, this_run_id, ai_dir, {"ai-review"} & known, gh=gh,
                                                 download=download, log=log)
    except Skipped as exc:
        log(f"skipped: {exc}; nothing sent")
        return 0
    except Refused as exc:
        log(f"refused: {exc}; nothing sent")
        return 2
    reports, problems = collect_reports(pr_dir, rules)
    reports.pop("ai-review", None)
    for check_id, reason in refused.items():
        reports[check_id] = _rejected(check_id, reason)
    ai_reports, ai_problems = collect_reports(ai_dir, rules)
    if "ai-review" in ai_reports:
        reports["ai-review"] = ai_reports["ai-review"]
    for check_id, reason in ai_refused.items():
        reports[check_id] = _rejected(check_id, reason)
    problems = fetched + problems + [f"base run: {p}" for p in ai_fetched + ai_problems]
    expected = {"success": "pass", "failure": "fail"}.get(who.results.get("summary") or "", "")
    return render_and_post(rules, who.target, reports, problems, who.results, expected, who.head_sha, who.base_ref,
                           run_url, Path(out), gh=gh, log=log, dry_run=dry_run,
                           before_send=lambda: recheck_run(repo, run_id, who.target.number, who.head_sha,
                                                           who.base_ref, gh))


def cmd_identify(args) -> int:
    return identify(args.repo, args.run_id, Path(args.output))


def cmd_publish_run(args) -> int:
    return publish_run(load_rules(Path(args.rules)), args.repo, args.run_id, args.this_run_id, Path(args.artifacts),
                       args.run_url or "", Path(args.out), dry_run=args.dry_run)


CAPABILITIES = ("publish-v1", "ai-prompt-v1", "publish-fetch-v1", "workflow-run-v1")


def cmd_capabilities(args) -> int:
    print("\n".join(CAPABILITIES))
    return 0


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SprintForge PR review gate (see docs/handbook/ci-and-review.md)")
    parser.add_argument("--rules", default=str(RULES), help="review rules file (default .github/review-rules.yml)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("policy", help="repository rules from the event JSON and the diff")
    p.add_argument("--event", required=True, help="the pull_request event JSON (GITHUB_EVENT_PATH)")
    p.add_argument("--base", help="git ref to diff against (default origin/<base branch of the event>)")
    p.add_argument("--name-status", help="a `git diff --name-status` file instead of running git")
    p.add_argument("--diff", help="a unified diff file to go with --name-status")
    p.add_argument("--base-migrations", help="comma-separated migration numbers on the base (for fixtures)")
    p.add_argument("--out", help="findings JSON")
    p.set_defaults(func=cmd_policy)

    p = sub.add_parser("run", help="run shell steps for one check and record the result")
    p.add_argument("--check", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--step", action="append", help="LABEL=COMMAND; a failure fails the check")
    p.add_argument("--warn-step", action="append", help="LABEL=COMMAND; a failure only warns")
    p.add_argument("--require", action="append", help="a path that must exist, otherwise the check is skipped")
    p.add_argument("--parse", action="append", help="ruff:FILE or gitleaks:FILE, a report to turn into findings "
                                                     "(repeat for several)")
    p.add_argument("--details-step", help="put this step's output in the comment (bench_check's table)")
    p.add_argument("--warn-pattern", help="a regex; a passing step whose output matches it warns")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("ai-review", help="wrap the optional AI review as an advisory findings file")
    p.add_argument("--input", default="ai-review.md")
    p.add_argument("--skip-reason")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_ai_review)

    p = sub.add_parser("summarize", help="render the sticky comment and the job summary")
    p.add_argument("--dir", required=True, help="folder with the findings JSON files")
    p.add_argument("--out", default="comment.md")
    p.add_argument("--run-url")
    p.add_argument("--needs-env", help="an environment variable holding toJSON(needs); each check's job must "
                                       "have ended success")
    p.set_defaults(func=cmd_summarize)

    p = sub.add_parser("gate", help="exit 1 when a required check failed or did not report")
    p.add_argument("--dir", required=True)
    p.add_argument("--needs-env", help="an environment variable holding toJSON(needs)")
    p.add_argument("--output", help="append gate=<pass|warn|fail> to this file (GITHUB_OUTPUT)")
    p.add_argument("--exit-zero", action="store_true", help="always exit 0; read the verdict from --output")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("post", help="post or update the sticky comment (verified, never resent)")
    p.add_argument("--body", default="comment.md")
    p.add_argument("--event", default=os.environ.get("GITHUB_EVENT_PATH", ""))
    p.add_argument("--event-name", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    p.add_argument("--dry-run", action="store_true", help="verify target and body, send nothing")
    p.set_defaults(func=cmd_post)

    p = sub.add_parser("publish", help="the posting job: validate findings, render and post (base checkout only)")
    p.add_argument("--artifacts", required=True, help="the findings-* artifacts, one folder each (with --run-id: "
                                                       "a new folder to fetch them into)")
    p.add_argument("--run-id", help="fetch this workflow run's findings-* artifacts through the API first")
    p.add_argument("--needs-env", default="NEEDS_JSON", help="environment variable holding toJSON(needs)")
    p.add_argument("--expected-gate", default="", help="the summary job's verdict, which this must agree with")
    p.add_argument("--run-url")
    p.add_argument("--out", default="comment.md")
    p.add_argument("--event", default=os.environ.get("GITHUB_EVENT_PATH", ""))
    p.add_argument("--event-name", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    p.add_argument("--dry-run", action="store_true", help="validate and render, send nothing")
    p.set_defaults(func=cmd_publish)

    p = sub.add_parser("identify", help="who a finished PR review run belongs to, from GitHub (pr-review-post.yml)")
    p.add_argument("--run-id", required=True, help="the finished run (github.event.workflow_run.id)")
    p.add_argument("--output", required=True, help="the GITHUB_OUTPUT file")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    p.set_defaults(func=cmd_identify)

    p = sub.add_parser("publish-run", help="the base-side posting job of pr-review-post.yml (default branch code)")
    p.add_argument("--run-id", required=True, help="the finished PR review run (github.event.workflow_run.id)")
    p.add_argument("--this-run-id", required=True, help="this run (GITHUB_RUN_ID), which holds the AI review")
    p.add_argument("--artifacts", required=True, help="a new folder to fetch the findings into")
    p.add_argument("--run-url")
    p.add_argument("--out", default="comment.md")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    p.add_argument("--dry-run", action="store_true", help="verify, validate and render, send nothing")
    p.set_defaults(func=cmd_publish_run)

    p = sub.add_parser("ai-prompt", help="write the AI review prompt and tool limits to GITHUB_OUTPUT")
    p.add_argument("--diff", required=True, help="where the PR's diff was saved (relative to the working folder)")
    p.add_argument("--out-md", required=True, help="the one absolute path the model may write")
    p.add_argument("--output", required=True, help="the GITHUB_OUTPUT file")
    p.set_defaults(func=cmd_ai_prompt)

    p = sub.add_parser("added-lines", help="print a unified diff's added lines (stdin to stdout) for gitleaks")
    p.set_defaults(func=cmd_added_lines)

    p = sub.add_parser("capabilities", help="list what this copy of the tool supports")
    p.set_defaults(func=cmd_capabilities)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
