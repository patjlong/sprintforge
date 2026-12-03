"""Demo exams for a data folder that was set up before they existed (added 2026-11-11). Stdlib only.

The release ships a course marked "demo": true in config/courses.json ("Demo exams (easy questions)"), one question
bank per exam, and the invented sample class list. The release archive carries config/courses.json and
config/samples/, but of config/question-banks/ only the two older sample banks (deploy/ubuntu/export_allowlist.txt),
so the demo banks and the class list are kept twice: in config/samples/ (question-banks/<bank id>.json and
sample-class-list.csv), which is what a server gets, and in config/question-banks/ and config/, which is what the
development folder reads. controller/tests/test_demo_content.py fails when the two copies differ.

Why a step is needed at all: a new data folder is seeded once from the release's samples (sf_paths.seed), and a
server that is already installed keeps its data folder across releases, so that seed never runs again there.
Without this step an update would never show a sample that a later release added.

ensure() runs once at every gateway start (gateway.Gateway.__init__, right after the catalog is made):

- SF_DATA_DIR set (the class server): each demo course of the release that the data folder's courses.json does not
  have is added to it. A demo course that is already there only gains exams it never had (a later release's new
  demo exams). Each of those exams' banks that is missing is copied to banks/.
- Either way: a demo course marked "sample_class_list": true gets the invented sample class list as its class
  list when it has none, so its exam that checks students in works without an upload. In the development folder
  this is the only thing ensure() does, because there config/ is what the app reads.

What it never does:
- change or remove a course, an exam, a question bank or a class list that is already there. A bank file with the
  same name is left exactly as it is, also when a professor edited it;
- touch a course with the same id that is not marked "demo": true, or that a professor account owns, or point an
  exam at a bank a professor account owns. Then nothing is added for it, and the gateway log says why
  (demo_exams_skipped);
- put back something that was offered once. Everything it adds, or finds already in place, is written to
  .demo-exams.json in the data folder (runtime/ in the development folder). A course, exam, bank or class list
  listed there is never added again, so one that was removed by hand, or a class list a professor removed in
  Setup, stays removed. To have everything offered again (for example after an older backup was put back, which
  brings back courses.json and banks/ from before the demo exams but not this file), delete .demo-exams.json
  and restart;
- write anything when courses.json exists and cannot be read as JSON.

Owner: the records carry no "owner", like the other samples. Under professor accounts (ownership.py) they belong
to the legacy owner, the seeded Duke test account, and the operator sees them as it sees everything.

Turn it off: SF_DEMO_EXAMS=off (or 0, false, no) in the service environment file, then restart. Nothing is added
while it is off; what was added before stays, because it belongs to the professor from then on.

Used by: gateway.py. Reads the release's config/ and the data folder; writes courses.json, banks/<id>.json,
rosters/<course id>.json (through identity.ClassLists) and .demo-exams.json, each as a whole file.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import sf_paths

ENV = "SF_DEMO_EXAMS"
OFF_VALUES = ("0", "off", "false", "no")
MARKER = ".demo-exams.json"
# where the release keeps them, in the order they are looked for: config/samples/ is in the release archive, the
# other place only in the development tree
BANK_FOLDERS = (Path("config") / "samples" / "question-banks", Path("config") / "question-banks")
CLASS_LIST_FILES = (Path("config") / "samples" / "sample-class-list.csv", Path("config") / "sample-class-list.csv")
COURSE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")      # the same ids catalog.py accepts
BANK_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")        # the same ids interview.py accepts

_lock = threading.Lock()


def enabled() -> bool:
    """False when SF_DEMO_EXAMS says off, 0, false or no. Unset, or anything else, means on."""
    return os.environ.get(ENV, "").strip().lower() not in OFF_VALUES


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_whole(path: Path, content: bytes | str) -> None:
    """Write a file in one step: a temporary file in the same folder, synced, then os.replace. Bytes are written
    as they are (a copied bank stays byte for byte the release's file, on Windows too); text as UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def release_courses(root: Path) -> list[dict[str, Any]]:
    """The demo courses this release ships: the entries of config/courses.json marked "demo": true."""
    try:
        courses = json.loads((Path(root) / "config" / "courses.json").read_text(encoding="utf-8")).get("courses", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [c for c in courses if isinstance(c, dict) and c.get("demo") is True and COURSE_ID.fullmatch(str(c.get("id", "")))]


def _read_marker(path: Path) -> dict[str, Any]:
    try:
        marker = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        marker = {}
    if not isinstance(marker, dict) or not isinstance(marker.get("courses"), dict):
        marker = {"courses": {}}
    return marker


def _offered(marker: dict[str, Any], course_id: str) -> dict[str, Any]:
    entry = marker["courses"].setdefault(course_id, {})
    for key in ("exams", "banks"):
        if not isinstance(entry.get(key), list):
            entry[key] = []
    return entry


def bank_source(root: Path, bank_id: str) -> Path | None:
    """The release's copy of a sample bank: config/samples/question-banks first, else config/question-banks."""
    for folder in BANK_FOLDERS:
        path = Path(root) / folder / f"{bank_id}.json"
        if path.is_file():
            return path
    return None


def sample_class_list(root: Path) -> Path | None:
    """The release's invented sample class list: config/samples first, else config/sample-class-list.csv."""
    for name in CLASS_LIST_FILES:
        if (Path(root) / name).is_file():
            return Path(root) / name
    return None


def _unowned(path: Path) -> bool:
    """True for a bank file without an owner (a sample bank, like the one that would be added). False for a bank
    a professor account owns and for a file that cannot be read: a demo exam is never pointed at one of those."""
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("owner") is None
    except (OSError, ValueError, AttributeError):
        return False


def _put_bank(root: Path, target: Path, bank_id: str, offered: dict[str, Any], summary: dict[str, Any]) -> str | None:
    """Make sure the exam's bank is in place. None when it is; otherwise the reason it is not."""
    if target.exists():
        if not _unowned(target):
            return "a question bank with its id belongs to a professor"
        if bank_id not in offered["banks"]:
            offered["banks"].append(bank_id)          # already in place: never copied over
        return None
    if bank_id in offered["banks"]:
        return "its question bank was removed"        # offered once: it stays removed
    source = bank_source(root, bank_id)
    if source is None:
        return "the release has no question bank for it"
    _write_whole(target, source.read_bytes())
    offered["banks"].append(bank_id)
    summary["banks"].append(bank_id)
    return None


def _add_courses(root: Path, marker: dict[str, Any], summary: dict[str, Any]) -> None:
    """Add the demo courses, exams and banks the data folder never had. Changes marker and summary in place."""
    found = sf_paths.paths(root)
    try:
        stored = json.loads(found.courses.read_text(encoding="utf-8"))
        if not isinstance(stored, dict) or not isinstance(stored.get("courses"), list):
            raise ValueError("courses.json is not an object with a list of courses")
    except FileNotFoundError:
        stored = {"courses": []}
    except (OSError, ValueError) as exc:
        summary["skipped"].append({"what": "courses.json", "why": f"it could not be read ({type(exc).__name__}); nothing was written"})
        return
    courses = stored["courses"]
    changed = False
    for release in release_courses(root):
        course_id = release["id"]
        existing = next((c for c in courses if isinstance(c, dict) and c.get("id") == course_id), None)
        if existing is not None and (existing.get("demo") is not True or existing.get("owner") is not None):
            summary["skipped"].append({"what": course_id, "why": "a course with this id that is not a demo course is already there"})
            continue
        offered = _offered(marker, course_id)
        if existing is None and offered.get("course"):
            continue                                  # it was here once and was removed: it stays removed
        have = {e.get("id") for e in (existing or {}).get("exams", []) if isinstance(e, dict)}
        new_exams = []
        for exam in release.get("exams", []):
            if not isinstance(exam, dict):
                continue
            exam_id, bank_id = str(exam.get("id", "")), str(exam.get("bank_id", ""))
            if not (COURSE_ID.fullmatch(exam_id) and BANK_ID.fullmatch(bank_id)):
                continue
            present = exam_id in have
            if not present and exam_id in offered["exams"]:
                continue                              # offered before and removed since
            problem = _put_bank(root, found.banks / f"{bank_id}.json", bank_id, offered, summary)
            if present:
                if exam_id not in offered["exams"]:
                    offered["exams"].append(exam_id)  # already listed (the first seed copied the course)
                continue
            if problem is not None:
                summary["skipped"].append({"what": f"{course_id}/{exam_id}", "why": problem})
                continue
            new_exams.append(dict(exam))
            offered["exams"].append(exam_id)
            summary["exams"].append(f"{course_id}/{exam_id}")
        if existing is None:
            if not new_exams:
                continue                              # a course with no exam that can run is not worth adding
            courses.append({**{k: v for k, v in release.items() if k != "exams"}, "exams": new_exams})
            summary["courses"].append(course_id)
            changed = True
        elif new_exams:
            existing.setdefault("exams", []).extend(new_exams)
            changed = True
        offered["course"] = True
    if changed:
        _write_whole(found.courses, json.dumps(stored, indent=2, ensure_ascii=False))


def _add_class_lists(root: Path, marker: dict[str, Any], summary: dict[str, Any], log: Callable[[str, dict], None]) -> None:
    """Give each demo course that asks for it the invented sample class list, once, when it has none."""
    wanted = [c["id"] for c in release_courses(root) if c.get("sample_class_list") is True]
    source = sample_class_list(root)
    if not wanted or source is None:
        return
    try:
        present = {c.get("id") for c in json.loads(sf_paths.paths(root).courses.read_text(encoding="utf-8")).get("courses", [])
                   if isinstance(c, dict) and c.get("demo") is True and c.get("owner") is None}
    except (OSError, ValueError, AttributeError):
        return
    from identity import ClassLists
    lists = ClassLists(Path(root), log)
    for course_id in wanted:
        if course_id not in present:
            continue
        offered = _offered(marker, course_id)
        if offered.get("class_list"):
            continue
        if lists.get(course_id) is None:
            lists.import_csv(course_id, "sample-class-list.csv", source.read_bytes())
            summary["class_lists"].append(course_id)
        offered["class_list"] = True


def ensure(root: Path, log: Callable[[str, dict], None] | None = None) -> dict[str, Any]:
    """Add the release's demo exams to this installation when they are missing (see the module text).

    Returns what was done: {"enabled", "courses", "exams", "banks", "class_lists", "skipped"}. Never raises: a
    problem is logged as demo_exams_error and the gateway starts without them."""
    log = log or (lambda *args: None)
    summary: dict[str, Any] = {"enabled": enabled(), "courses": [], "exams": [], "banks": [], "class_lists": [], "skipped": []}
    if not summary["enabled"]:
        return summary
    try:
        with _lock:
            data = sf_paths.data_dir()
            state = data if data is not None else Path(root) / "runtime"
            marker_path = state / MARKER
            marker = _read_marker(marker_path)
            before = json.dumps(marker, sort_keys=True)
            if data is not None:
                _add_courses(Path(root), marker, summary)
            _add_class_lists(Path(root), marker, summary, log)
            if json.dumps(marker, sort_keys=True) != before:
                marker["updated"] = _now()
                _write_whole(marker_path, json.dumps(marker, indent=2))
    except Exception as exc:  # noqa: BLE001 - demo content must never stop the gateway from starting
        summary["error"] = type(exc).__name__
        log("demo_exams_error", {"error_type": type(exc).__name__, "error": str(exc)[:200]})
        return summary
    if summary["courses"] or summary["exams"] or summary["banks"] or summary["class_lists"]:
        log("demo_exams_added", {key: summary[key] for key in ("courses", "exams", "banks", "class_lists")})
    if summary["skipped"]:
        log("demo_exams_skipped", {"skipped": summary["skipped"]})
    return summary
