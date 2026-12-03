#!/usr/bin/env python3
"""SprintForge contributor helper. Python 3.12+, standard library only.

Run without arguments for the guided menu. Use --help for scriptable commands.
Exit codes: 0 succeeded, 1 check or child command failed, 2 safely refused.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# Example used in local feedback previews and mocked publication tests.
REPO = "example/sprintforge"
HEX = re.compile(r"[0-9a-f]{64}")
FEEDBACK_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
VERSION = re.compile(r"(?:\d{4}\.\d{2}\.\d{2}-\d{1,6}|[0-9a-f]{7,40}|unknown|dev)")
PREVIEW_KEYS = {
    "schema", "repository", "feedback_id", "evidence_sha256", "marker",
    "app_version", "category", "summary", "reproduction", "expected", "observed",
}
SECRET_PATTERNS = [
    re.compile(r"(?i)\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]{12,})"),
    re.compile(r"(?im)\b(?:authorization|password|passwd|api[_ -]?key|access[_ -]?token|secret)\s*[:=]\s*\S+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*"),
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
    re.compile(r"(?i)\b[A-Z]:[\\/][^\s]*|/(?:Users|home)/[^\s]*"),
    re.compile(r"https?://[^\s]+", re.I),
    re.compile(r"(?im)\b(?:student[_ -]?(?:name|id|answer)|transcript|answer[_ -]?text)\s*[:=].*"),
]


class Refused(ValueError):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inside(path: Path, parent: Path) -> bool:
    return path.resolve().is_relative_to(parent.resolve())


def resolve_path(value: str | Path) -> Path:
    raw = str(value)
    if os.name == "nt" and re.fullmatch(r"[A-Za-z]:", raw):
        raw += "\\"
    return Path(raw).expanduser().resolve()


def reject_links(path: Path) -> None:
    for ancestor in (path, *path.parents):
        if ancestor.is_symlink() or (hasattr(ancestor, "is_junction") and ancestor.is_junction()):
            raise Refused(f"Links and junctions are not accepted for report/package paths: {ancestor}")


def outside_git(path: Path, root: Path = ROOT) -> Path:
    # Inspect the lexical path before resolve() follows a link.
    reject_links(path.expanduser().absolute())
    path = path.expanduser().resolve()
    if inside(path, root):
        raise Refused("Private reports and release packages must stay outside the checkout.")
    if any((p / ".git").exists() for p in (path, *path.parents)):
        raise Refused("This location is inside a Git checkout. Choose a private folder outside Git.")
    return path


def state_dir(root: Path = ROOT) -> Path:
    key = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:12]
    base = Path(os.environ.get("SPRINTFORGE_TEAM_STATE", str(Path.home() / ".sprintforge")))
    return outside_git(base / "workspaces" / key, root)


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     dir=path.parent, prefix=".write-", delete=False) as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        temp = Path(handle.name)
    os.replace(temp, path)


def read_json(path: Path, max_bytes: int = 1024 * 1024) -> dict:
    if not path.is_file() or path.stat().st_size > max_bytes:
        raise Refused(f"Missing or oversized JSON file: {path}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise Refused(f"Expected a JSON object: {path}")
    return data


def run(args: list[str], cwd: Path = ROOT, capture: bool = False, **kwargs) -> subprocess.CompletedProcess:
    # An argument array is used throughout. No command text or USB content becomes shell code.
    return subprocess.run([str(x) for x in args], cwd=cwd, text=True, encoding="utf-8",
                          errors="replace", capture_output=capture, **kwargs)


def git(*args: str, root: Path = ROOT) -> str:
    result = run(["git", *args], root, capture=True)
    if result.returncode:
        raise Refused(f"Git command failed: git {' '.join(args)}\n{result.stderr.strip()}")
    return result.stdout.strip()


def require_feedback_destination() -> None:
    raise Refused("Feedback publishing is disabled in the portfolio copy. Use feedback-preview for local review.")


def redact(text: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def checked_review_text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise Refused(f"{field} must be text of at most {limit} characters.")
    if redact(value) != value or "<" in value or "](" in value:
        raise Refused(f"{field} contains protected or active content. Remove it from the preview.")
    return value.strip()


def check_preview(data: dict, require_summary: bool = True) -> dict:
    if set(data) != PREVIEW_KEYS or data["schema"] != 1 or data["repository"] != REPO:
        raise Refused("Unsupported preview fields, schema, or destination repository.")
    fid = data["feedback_id"]
    if not isinstance(fid, str) or not FEEDBACK_ID.fullmatch(fid):
        raise Refused("Feedback ID is not a generated SprintForge feedback ID.")
    digest = data["evidence_sha256"]
    if not isinstance(digest, str) or not HEX.fullmatch(digest):
        raise Refused("Invalid evidence digest.")
    marker = "sprintforge-feedback:" + fid
    if data["marker"] != marker:
        raise Refused("Feedback deduplication marker does not match its ID.")
    if not isinstance(data["category"], str) or data["category"] not in {"bug", "idea", "other"}:
        raise Refused("category must be bug, idea, or other.")
    if not isinstance(data["app_version"], str) or not VERSION.fullmatch(data["app_version"]):
        raise Refused("Invalid app version.")
    for field, limit in (("summary", 180), ("expected", 1000), ("observed", 1000)):
        checked_review_text(data[field], field, limit)
    if require_summary and not data["summary"].strip():
        raise Refused("Write a short, anonymous summary in the preview before publishing.")
    if not isinstance(data["reproduction"], list) or len(data["reproduction"]) > 12:
        raise Refused("reproduction must contain at most 12 plain-language steps.")
    for step in data["reproduction"]:
        checked_review_text(step, "reproduction step", 500)
    return data


def issue_body(data: dict) -> str:
    check_preview(data)
    # Only these reviewed fields can become outgoing content. Raw reports never become attachments.
    lines = [
        f"<!-- {data['marker']} -->", "",
        f"Feedback ID: `{data['feedback_id']}`",
        f"App version: `{data['app_version']}`",
        f"Category: {data['category']}",
        f"Original feedback JSON SHA-256: `{data['evidence_sha256']}`",
        "", data["summary"], "", "Reproduction steps:",
    ]
    lines += [f"{i}. {s}" for i, s in enumerate(data["reproduction"], 1)] or ["Not supplied."]
    lines += ["", "Expected:", data["expected"] or "Not supplied.",
              "", "Observed:", data["observed"] or "Not supplied.", "",
              "Raw reports and attachments remain private on the contributor's computer.",
              "The contributor reviewed this summary for credentials, student data, and personal information."]
    return "\n".join(lines) + "\n"


def feedback_previews(intake: Path, root: Path = ROOT) -> list[Path]:
    intake = outside_git(intake, root)
    record = read_json(intake / "intake.json", max_bytes=16 * 1024 * 1024)
    if record.get("tool") != "field_intake" or record.get("schema") != 1:
        raise Refused("Select a verified field_intake result folder containing intake.json.")
    if not isinstance(record.get("files"), list):
        raise Refused("The intake inventory must contain a files list.")
    created = []
    for entry in record["files"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise Refused("The intake inventory contains a malformed file entry.")
        relative = entry.get("path", "")
        if not re.fullmatch(r"reports/feedback/\d{8}-\d{6}-[0-9a-f]{6}/feedback.json", relative):
            continue
        source = intake / relative
        reject_links(source)
        if not inside(source, intake) or sha256(source) != entry.get("sha256") or source.stat().st_size != entry.get("size"):
            raise Refused("A collected feedback file changed after intake. Collect it again; do not publish.")
        raw = read_json(source)
        fid = source.parent.name
        if raw.get("id") != fid:
            raise Refused("Feedback ID differs from its verified folder name.")
        version = raw.get("app_version", "unknown")
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            version = "unknown"
        category = raw.get("category")
        data = {
            "schema": 1, "repository": REPO, "feedback_id": fid,
            "evidence_sha256": entry["sha256"], "marker": "sprintforge-feedback:" + fid,
            "app_version": version, "category": category if isinstance(category, str) and category in {"bug", "idea"} else "other",
            "summary": "", "reproduction": [], "expected": "", "observed": "",
        }
        check_preview(data, require_summary=False)
        target = intake / "publication-previews" / f"{fid}.json"
        if target.exists():
            # Never replace a teammate's review edits.
            existing = check_preview(read_json(target), require_summary=False)
            if existing["evidence_sha256"] != data["evidence_sha256"]:
                raise Refused("Existing preview has different evidence. Preserve both and investigate the collision.")
        else:
            atomic_json(target, data)
        created.append(target)
    return created


def remote_issue(marker: str, root: Path = ROOT, evidence_sha256: str | None = None) -> str | None:
    # Paginate the actual issue list. Search indexing may lag after issue creation.
    result = run(["gh", "api", "--paginate", "--slurp",
                  f"repos/{REPO}/issues?state=all&per_page=100"], root, capture=True)
    if result.returncode:
        raise Refused("Could not check existing GitHub issues. No issue was created. Check gh auth status and access.")
    pages = json.loads(result.stdout)
    if not isinstance(pages, list) or any(not isinstance(page, list) for page in pages):
        raise Refused("Unexpected GitHub response. No issue was created.")
    matches = []
    for page in pages:
        for issue in page:
            if not isinstance(issue, dict):
                raise Refused("Unexpected GitHub issue response.")
            if "pull_request" not in issue and f"<!-- {marker} -->" in (issue.get("body") or ""):
                if evidence_sha256 and f"Original feedback JSON SHA-256: `{evidence_sha256}`" not in issue["body"]:
                    raise Refused("The feedback ID already exists with different or missing evidence. "
                                  "Preserve both reports and ask a maintainer to reconcile the collision.")
                url = issue.get("html_url", "")
                if not re.fullmatch(rf"https://github\.com/{re.escape(REPO)}/issues/\d+", url):
                    raise Refused("Existing issue has an unexpected URL.")
                matches.append(url)
    if len(matches) > 1:
        raise Refused("Several issues already have this feedback marker. Reconcile them manually; no new issue created.")
    return matches[0] if matches else None


def publish_feedback(preview: Path, approved_sha256: str, root: Path = ROOT) -> str:
    preview = outside_git(preview, root)
    if not preview.is_file() or preview.stat().st_size > 1024 * 1024:
        raise Refused("The preview is missing or too large.")
    # Hash and parse the same bytes so an edit during approval cannot change the outgoing content.
    approved_bytes = preview.read_bytes()
    if hashlib.sha256(approved_bytes).hexdigest() != approved_sha256:
        raise Refused("Preview digest changed. Review the exact current preview and approve its new SHA-256.")
    data = json.loads(approved_bytes.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise Refused("The preview must be a JSON object.")
    data = check_preview(data)
    body = issue_body(data)
    require_feedback_destination()
    auth = run(["gh", "auth", "status"], root, capture=True)
    if auth.returncode:
        raise Refused("Sign in using your own account: gh auth login --web --git-protocol https")
    folder = state_dir(root) / "feedback-receipts"
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder / (data["feedback_id"] + ".json")
    lock = folder / (data["feedback_id"] + ".lock")
    try:
        handle = lock.open("x", encoding="utf-8")
    except FileExistsError:
        raise Refused(f"Publication is locked. Another run may be active. See recover; inspect {lock} before any retry.")
    try:
        with handle:
            handle.write(f"{now()} pid={os.getpid()}\n")
        previous = read_json(receipt) if receipt.exists() else None
        if previous and previous.get("evidence_sha256", data["evidence_sha256"]) != data["evidence_sha256"]:
            raise Refused("A local receipt has the same feedback ID with different evidence. Preserve both and reconcile.")
        existing = remote_issue(data["marker"], root, evidence_sha256=data["evidence_sha256"])
        if existing:
            atomic_json(receipt, {"schema": 1, "status": "published", "url": existing,
                                 "feedback_id": data["feedback_id"], "evidence_sha256": data["evidence_sha256"],
                                 "preview_sha256": approved_sha256, "checked_utc": now()})
            return existing
        if previous:
            # A timeout can occur after GitHub accepted a POST. Never guess whether it was sent.
            raise Refused(f"An earlier publication has state {previous.get('status')!r} but no matching issue is visible. "
                          f"Do not retry creation. Inspect GitHub and this receipt: {receipt}")
        pending = {"schema": 1, "status": "outcome-unknown", "feedback_id": data["feedback_id"],
                   "evidence_sha256": data["evidence_sha256"], "preview_sha256": approved_sha256,
                   "started_utc": now()}
        atomic_json(receipt, pending)  # durable before the external mutation
        body_path = folder / (data["feedback_id"] + ".body.md")
        body_path.write_text(body, encoding="utf-8", newline="\n")
        result = run(["gh", "issue", "create", "--repo", REPO,
                      "--title", f"[USB {data['category']}] {data['summary']}",
                      "--body-file", str(body_path)], root, capture=True)
        url = result.stdout.strip()
        if result.returncode or not re.fullmatch(rf"https://github\.com/{re.escape(REPO)}/issues/\d+", url):
            raise Refused(f"GitHub creation outcome is uncertain. Receipt retained at {receipt}. "
                          "Run the same command later to reconcile; it will not create a second issue.")
        atomic_json(receipt, {**pending, "status": "published", "url": url, "published_utc": now()})
        return url
    finally:
        # Only this helper's lock is removed, never a report or user file.
        lock.unlink()


def develop(branch: str, root: Path = ROOT) -> None:
    if not re.fullmatch(r"(?:feature|fix|docs|test)/[a-z0-9][a-z0-9._/-]{0,100}", branch):
        raise Refused("Use a named branch such as feature/joseph-feedback-panel or fix/usb-health.")
    git("check-ref-format", "--branch", branch, root=root)
    current = git("branch", "--show-current", root=root)
    before = git("status", "--porcelain=v1", "--untracked-files=all", root=root)
    if current != branch:
        exists = run(["git", "show-ref", "--verify", "--quiet", "refs/heads/" + branch], root).returncode == 0
        if exists:
            raise Refused("That branch already exists. Review and switch to it manually; local work is preserved.")
        # A new branch at current HEAD carries index and working tree exactly as-is.
        git("switch", "-c", branch, root=root)
    after = git("status", "--porcelain=v1", "--untracked-files=all", root=root)
    if before != after:
        raise Refused("Working-tree status changed unexpectedly. Stop and review git status before continuing.")
    print(f"Ready on {branch}. Existing staged and unstaged files are preserved.")
    print("Read AGENTS.md and .agents/skills/sprintforge-develop/SKILL.md. Implement and run: python tools/team.py test")
    print("Review git diff and git diff --cached. Stage and commit only intended files.")


PREREQUISITES = """Contributor prerequisites (run missing commands yourself, then open a new terminal):
  winget install --exact --id Git.Git
  winget install --exact --id Python.Python.3.12
  winget install --exact --id OpenJS.NodeJS.LTS
  git config --global user.name "Your Name"
  git config --global user.email "YOUR_COMMIT_EMAIL"
Use your own identity. Never paste a password or token into an AI chat.
If winget is unavailable, use git-scm.com, python.org and nodejs.org.
No GPU, WSL, model weights, or administrator terminal is required for contributor setup.
"""

TEST_SETUP = """Create a small local test environment from the repository root:
  py -3.12 -m venv .venv-team
  .\\.venv-team\\Scripts\\python.exe -m pip install -r requirements-test.txt
  .\\.venv-team\\Scripts\\python.exe tools/team.py test
The double-click launcher prefers this interpreter once it exists.
For macOS/Linux, use python3 -m venv .venv-team and .venv-team/bin/python for pip and tests.
This installs test libraries only; no model weights or GPU runtime.
"""


def doctor(stick: Path | None = None) -> int:
    failed = False
    print(f"Workspace: {ROOT}\nPrivate helper state: {state_dir()}")
    print(f"Python: {sys.version.split()[0]}\nFree workspace space: {shutil.disk_usage(ROOT).free / 1024**3:.1f} GiB")
    for command in ("git", "node", "npm"):
        found = shutil.which(command)
        print(f"{'PASS' if found else 'MISSING'} {command}: {found or 'see setup instructions'}")
        failed |= not bool(found)
    if shutil.which("node"):
        result = run(["node", "--version"], capture=True)
        match = re.fullmatch(r"v(\d+)\.\d+\.\d+", result.stdout.strip())
        valid = result.returncode == 0 and match is not None and int(match[1]) >= 20
        print(f"{'PASS' if valid else 'CHECK'} Node.js 20 or newer: {result.stdout.strip()}")
        failed |= not valid
    if shutil.which("git"):
        try:
            print(f"Commit: {git('rev-parse', 'HEAD')}")
            print(f"Branch: {git('branch', '--show-current') or '(detached)'}")
            for field in ("user.name", "user.email"):
                value = git("config", "--get", field)
                if not value:
                    raise Refused(f"Git {field} is missing.")
                print(f"PASS Git {field} configured")
            print("Working tree: " + ("has local changes, preserved" if git("status", "--porcelain") else "clean"))
        except Refused as exc:
            failed = True
            print("CHECK " + str(exc))
    if stick is not None:
        print(f"Selected USB: {stick}")
        if not stick.is_dir():
            print("FAIL selected USB is unavailable")
            failed = True
        else:
            print(f"USB free space: {shutil.disk_usage(stick).free / 1024**3:.1f} GiB")
            failed |= delegated("verify", ["--stick", str(stick)]) != 0
    print("This checks contributor tools. It does not certify the Ubuntu application or an installation.")
    return 1 if failed else 0


def setup(install: bool) -> int:
    print(PREREQUISITES)
    print(TEST_SETUP)
    if not install:
        print("After prerequisites: python tools/team.py setup --install")
        return 0
    if not shutil.which("npm"):
        raise Refused("npm is missing. Install Node.js LTS using the instructions above.")
    before = git("status", "--porcelain=v1", "--untracked-files=no")
    if before:
        raise Refused("Setup found tracked edits. Preserve them and use a clean checkout for npm ci; no files changed.")
    npm = shutil.which("npm")
    result = run([npm, "ci", "--ignore-scripts"], ROOT / "upstream" / "web")
    if result.returncode:
        return 1
    print("Frontend dependencies installed. No model weights or GPU runtime were downloaded.")
    print("Run python tools/team.py test for the baseline; see START-HERE.md for full runtime setup.")
    return 0


def delegated(command: str, arguments: list[str]) -> int:
    script = ROOT / "deploy" / "ubuntu" / "team_update.py"
    if not script.is_file():
        raise Refused("USB update helper is missing. Reopen the complete published handoff checkout.")
    return run([sys.executable, str(script), command, *arguments]).returncode


def baseline_tests() -> int:
    dependencies = run([sys.executable, "-c", "import aiohttp; from cryptography import x509"], capture=True)
    if dependencies.returncode:
        print("FAIL: this Python cannot import aiohttp and cryptography. TLS checks must use a real backend.")
        print(TEST_SETUP)
        return 1
    suites = [
        ("tests", "test_team*.py"),
        ("deploy/ubuntu/tests", "test_build_*.py"),
        ("deploy/ubuntu/tests", "test_field_intake.py"),
        ("deploy/ubuntu/tests", "test_team_update.py"),
        ("deploy/ubuntu/tests", "test_command_evidence.py"),
        ("controller/tests", "test_governor.py"),
        ("controller/tests", "test_tls_ca.py"),
        ("controller/tests", "test_prof_ticket.py"),
        ("controller/tests", "test_edge.py"),
        ("controller", "test_*.py"),
    ]
    failed = False
    for directory, pattern in suites:
        if not list((ROOT / directory).glob(pattern)):
            print(f"FAIL missing required test suite: {directory}/{pattern}")
            failed = True
            continue
        print(f"\nTesting {directory}/{pattern}", flush=True)
        failed |= run([sys.executable, "-m", "unittest", "discover", "-s", directory, "-p", pattern]).returncode != 0
    npm = shutil.which("npm")
    if shutil.which("node") and npm:
        # The same command CI runs: package.json "test" covers the launcher test (tests/*.test.mjs)
        # and every page test (src/sprintforge/*.test.js), so a new test file is picked up without
        # editing this list.
        print("\nTesting upstream/web: npm test", flush=True)
        failed |= run([npm, "test"], ROOT / "upstream" / "web").returncode != 0
    else:
        print("FAIL Node.js or npm is missing; the frontend tests (npm test in upstream/web) did not run.")
        failed = True
    print("Baseline tests cover contributor/installer logic. Run feature-specific tests and the Ubuntu box self-test separately.")
    return int(failed)


def recovery(stick: Path | None, confirm_stick: Path | None = None) -> int:
    print("""Recovery checklist:
1. Preserve the USB, reports, installation data, and your local Git changes. Do not format the drive.
2. Use intake --stick PATH to collect reports outside Git. Read FIX-LIST.md and index.html locally.
3. Run verify --stick PATH. A failed manifest check stops writes; do not disable that check.
4. An interrupted USB update has a journal and backups. Follow the USB helper's recovery output.
5. On Ubuntu, follow docs/team/WORKFLOW.md and .agents/skills/sprintforge-recovery/SKILL.md
   for diagnostics, resume and rollback. Use the same
   verified USB release when resuming. Application rollback does not restore dependencies or data.
6. Preserve any feedback publication receipts from the class workflow.
   Never erase an outcome-unknown receipt to force a retry.
Chat-only assistants should give these commands for the teammate to run and inspect the returned
results. They must not claim installation, publication, or recovery without evidence.""")
    print(f"Private receipts: {state_dir() / 'feedback-receipts'}")
    if confirm_stick is not None and stick is None:
        raise Refused("--confirm-stick also needs --stick.")
    if stick:
        print(f"Selected USB: {stick}")
        print("Interrupted update journal: " + ("present" if (stick / ".team-update.json").is_file() else "not found"))
        if confirm_stick is None:
            print("No USB files changed. To restore a pending update after reviewing its journal, run:")
            print(f'python tools/team.py recover --stick "{stick}" --confirm-stick "{stick}"')
        else:
            if resolve_path(stick) != resolve_path(confirm_stick):
                raise Refused("The repeated recovery target does not match. No USB files changed.")
            return delegated("recover", ["--stick", str(stick)])
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    subs = result.add_subparsers(dest="command")
    item = subs.add_parser("doctor", help="Check tools, Git identity, disk, optional USB")
    item.add_argument("--stick", type=Path)
    item = subs.add_parser("setup", help="Show prerequisites; --install runs frontend npm ci")
    item.add_argument("--install", action="store_true")
    item = subs.add_parser("intake", help="Preserve and hash USB reports outside Git")
    item.add_argument("--stick", type=Path, required=True)
    item.add_argument("--out", type=Path)
    item = subs.add_parser("feedback-preview", help="Create or render safe editable publication previews")
    choice = item.add_mutually_exclusive_group(required=True)
    choice.add_argument("--intake", type=Path)
    choice.add_argument("--preview", type=Path)
    item = subs.add_parser("feedback-publish", help="Class-only feedback publication, disabled in the portfolio copy")
    item.add_argument("--preview", type=Path, required=True)
    item.add_argument("--approve-sha256", required=True)
    item = subs.add_parser("develop", help="Create a named branch, preserving staged and unstaged work")
    item.add_argument("--branch", required=True)
    subs.add_parser("test", help="Run contributor, builder, intake and TLS baseline tests")
    item = subs.add_parser("package", help="Prepare release locally; does not write to USB")
    item.add_argument("--stick", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--version", required=True)
    item.add_argument("--revision", required=True)
    item = subs.add_parser("apply", help="Apply prepared update to the explicitly confirmed USB")
    item.add_argument("--stick", type=Path, required=True)
    item.add_argument("--package", type=Path, required=True)
    item.add_argument("--confirm-stick", type=Path, required=True)
    item = subs.add_parser("verify", help="Verify every manifest payload on the selected USB")
    item.add_argument("--stick", type=Path, required=True)
    item = subs.add_parser("recover", help="Explain safe recovery and inspect selected USB update journal")
    item.add_argument("--stick", type=Path)
    item.add_argument("--confirm-stick", type=Path, help="Repeat --stick to actually restore an interrupted USB update")
    return result


def menu() -> int:
    print("\nSprintForge portfolio team helper")
    choices = [
        ("Check setup", "doctor"), ("Setup instructions / frontend install", "setup"),
        ("Collect USB feedback", "intake"), ("Prepare feedback previews", "feedback-preview"),
        ("Start a feature branch", "develop"),
        ("Run baseline tests", "test"), ("Prepare USB update", "package"),
        ("Apply prepared USB update", "apply"), ("Verify USB", "verify"), ("Recovery directions", "recover"),
    ]
    while True:
        print("\n" + "\n".join(f"{i}. {label}" for i, (label, _) in enumerate(choices, 1)) + "\n0. Exit")
        selection = input("Choose: ").strip()
        if selection == "0":
            return 0
        if not selection.isdigit() or not 1 <= int(selection) <= len(choices):
            continue
        command = choices[int(selection) - 1][1]
        args = [command]
        if command in {"intake", "package", "apply", "verify"}:
            args += ["--stick", input("Exact USB root path: ").strip().strip('"')]
        if command == "setup" and input("Install frontend dependencies now? Type INSTALL: ").strip() == "INSTALL":
            args += ["--install"]
        elif command == "feedback-preview":
            args += ["--intake", input("Collected intake folder containing intake.json: ").strip().strip('"')]
        elif command == "develop":
            args += ["--branch", input("New branch (feature/your-description): ").strip()]
        elif command == "package":
            for flag, prompt in (("--revision", "Full committed source revision: "),
                                 ("--version", "New release version YYYY.MM.DD-N: "),
                                 ("--out", "New local output folder outside Git and USB: ")):
                args += [flag, input(prompt).strip().strip('"')]
        elif command == "apply":
            args += ["--package", input("Prepared package folder: ").strip().strip('"')]
            args += ["--confirm-stick", input("Repeat exact USB root to confirm writing: ").strip().strip('"')]
        code = main(args)
        print(f"Result: {'completed' if code == 0 else 'check the explanation above'} (exit {code})")


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        if not args.command:
            return menu()
        if sys.version_info < (3, 12):
            raise Refused("Python 3.12 or newer is required; install Python 3.12.")
        if args.command == "doctor":
            return doctor(resolve_path(args.stick) if args.stick else None)
        if args.command == "setup":
            return setup(args.install)
        if args.command == "intake":
            stick = resolve_path(args.stick)
            out = outside_git(args.out or state_dir() / "field-reports")
            if inside(out, stick):
                raise Refused("Intake output must be on the computer, outside the USB.")
            if not (stick / "reports").is_dir():
                raise Refused("The selected USB has no reports folder. Check the drive and collect diagnostics on Ubuntu.")
            return run([sys.executable, str(ROOT / "deploy/ubuntu/field_intake.py"),
                        "--stick", str(stick), "--out", str(out)]).returncode
        if args.command == "feedback-preview":
            if args.intake:
                paths = feedback_previews(args.intake)
                for path in paths:
                    print(path)
                print(f"Prepared {len(paths)} preview(s). Raw text and attachments were deliberately not copied.")
                print("Read the preserved FIX-LIST.md privately; write anonymous summary/reproduction/expected/observed fields.")
                print("Then run feedback-preview --preview FILE to view the preview and its SHA-256.")
            else:
                path = outside_git(args.preview)
                if not path.is_file() or path.stat().st_size > 1024 * 1024:
                    raise Refused("The preview is missing or too large.")
                raw = path.read_bytes()
                data = json.loads(raw.decode("utf-8-sig"))
                if not isinstance(data, dict):
                    raise Refused("The preview must be a JSON object.")
                print(issue_body(data))
                print("Preview SHA-256: " + hashlib.sha256(raw).hexdigest())
            return 0
        if args.command == "feedback-publish":
            print(publish_feedback(args.preview, args.approve_sha256))
            return 0
        if args.command == "develop":
            develop(args.branch)
            return 0
        if args.command == "test":
            return baseline_tests()
        if args.command == "package":
            if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
                raise Refused("Use the full 40-character committed source revision from git rev-parse HEAD.")
            out = outside_git(args.out)
            stick = resolve_path(args.stick)
            if inside(out, stick) or inside(stick, out):
                raise Refused("Package output must be separate from the USB.")
            return delegated("prepare", ["--revision", args.revision, "--stick", str(stick),
                                         "--out", str(out), "--version", args.version])
        if args.command == "apply":
            stick = resolve_path(args.stick)
            if stick != resolve_path(args.confirm_stick):
                raise Refused("The repeated USB confirmation does not match. Nothing was written.")
            package = outside_git(args.package)
            if inside(package, stick) or inside(stick, package):
                raise Refused("Prepared package must be separate from the USB.")
            return delegated("apply", ["--stick", str(stick), "--package", str(package)])
        if args.command == "verify":
            return delegated("verify", ["--stick", str(resolve_path(args.stick))])
        if args.command == "recover":
            return recovery(resolve_path(args.stick) if args.stick else None,
                            resolve_path(args.confirm_stick) if args.confirm_stick else None)
    except (Refused, OSError, ValueError) as exc:
        print("SprintForge helper: " + str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled. Keep any pending publication receipt and USB recovery journal.", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
