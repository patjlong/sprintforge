"""Student check-in for SprintForge exams: the course class list, attempts per exam, and failed-try limits.

A placeholder for real identity checks (facial recognition comes later). It stops random names and numbers and a
second attempt at the same exam; it does not prove who is at the keyboard, since a classmate's name and JAC card
number are enough to pass. Every session records how its student was checked, so a stronger method can be added
alongside this one later.

Where things live (all in runtime/, this laptop only, never in Git or a synced folder: names with JAC card numbers
are FERPA education records):
- runtime/rosters/<course id>.json   one class list per course, imported from a CSV
- runtime/attempts/<course id>--<exam id>.json   every start per JAC card number, kept even if a session is deleted,
                                                  plus retakes a professor allowed

Matching is case-insensitive and forgiving about accents, spaces, hyphens and apostrophes (José = jose,
O'Brien = obrien, Smith-Jones = smith jones). The JAC card number is looked up first, then the name must match that
student's first name (or preferred name) and last name.
"""

from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sf_paths import atomic_write_text

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
JAC_DIGITS = 9
MAX_ROWS = 5000

# column names a class list may use (lower-cased, spaces and punctuation removed); Canvas exports are covered
FIRST_COLUMNS = {"firstname", "first", "givenname", "given", "fname"}
LAST_COLUMNS = {"lastname", "last", "surname", "familyname", "family", "lname"}
FULL_COLUMNS = {"name", "student", "fullname", "studentname", "sortablename"}
# in order of preference: a JAC column wins over a Canvas "SIS User ID", which wins over a generic "ID"
JAC_COLUMNS = ["jac", "jacnumber", "jaccard", "jaccardnumber", "jacid", "jaccardid", "sisuserid", "studentid", "idnumber", "id"]
PREFERRED_COLUMNS = {"preferred", "preferredname", "preferredfirstname", "nickname", "goesby"}

GENERIC_MISMATCH = ("We couldn't match those details to the class list. Check the spelling of your name and your "
                    "JAC card number, or see your professor.")
LOCKED_OUT = "Too many tries that did not match the class list. Please see your professor."
ALREADY_TAKEN = "You have already taken this exam. If you think this is a mistake, see your professor."
# what a class list upload that is not a CSV text file is told (parse_class_list)
ZIP_MAGIC = b"PK\x03\x04"                            # .xlsx, .numbers, .docx: zipped workbooks and documents
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"      # .xls and other old Office files
IS_A_WORKBOOK = ("That is a workbook or document, not a CSV file. In Excel choose File, Save As, CSV UTF-8 "
                 "(Comma delimited), then upload that file.")
NOT_A_CSV = ("That file could not be read as a class list. Save it as CSV (in Excel: File, Save As, CSV UTF-8), then "
             "upload that file. Download the sample to see the layout.")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def name_key(text: str) -> str:
    """A name for comparison: accents dropped, case ignored, only the letters kept."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", plain.casefold())


def normalize_jac(raw: Any) -> str:
    """Digits only: spaces and dashes are dropped, leading zeros kept. Raises unless exactly nine digits remain."""
    text = re.sub(r"[\s\-]", "", str(raw if raw is not None else ""))
    if not re.fullmatch(r"[0-9]{%d}" % JAC_DIGITS, text):
        raise ValueError("JAC card number must be exactly nine digits (include any leading zeros).")
    return text


def mask_jac(jac: str) -> str:
    return "*****" + jac[-4:] if len(jac) >= 4 else "*****"


def _column(header: str) -> str:
    return re.sub(r"[^a-z]", "", header.casefold())


def parse_class_list(data: bytes) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Read a class list CSV. Returns (students, skipped rows with a reason).

    Accepts first/last name columns, or one name column as "Last, First" or "First Last" (Canvas exports), a
    JAC card number column and an optional preferred name column. Excel's UTF-8 marker and ; or tab separators work.
    So do Excel's other text exports (2026-11-11): "Unicode Text" (UTF-16 with a marker), the older Windows
    encoding, and a Mac CSV whose lines end with a carriage return only. A workbook (.xlsx, .xls) or another file
    that is not text is refused with a sentence that says what to do, never with a parser's own error.
    """
    if data[:4] == ZIP_MAGIC or data[:8] == OLE_MAGIC:
        raise ValueError(IS_A_WORKBOOK)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            raise ValueError(NOT_A_CSV) from None
    elif b"\x00" in data[:4096]:
        raise ValueError(NOT_A_CSV)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    if not text.strip():
        raise ValueError("That file is empty.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        # newline="": the csv module splits the lines itself, so CR LF, LF and a lone CR each end a row
        rows = [row for row in csv.reader(io.StringIO(text, newline=""), dialect) if any(cell.strip() for cell in row)]
    except csv.Error:
        raise ValueError(NOT_A_CSV) from None
    if not rows:
        raise ValueError("That file has no rows.")
    columns = [_column(h) for h in rows[0]]
    def pick(names):
        for name in names:  # sets: any order; lists: first preferred name present
            if name in columns:
                return columns.index(name)
        return None
    first_i, last_i, full_i = pick(FIRST_COLUMNS), pick(LAST_COLUMNS), pick(FULL_COLUMNS)
    jac_i, pref_i = pick(JAC_COLUMNS), pick(PREFERRED_COLUMNS)
    if jac_i is None or not ((first_i is not None and last_i is not None) or full_i is not None):
        raise ValueError("The class list needs a JAC card number column and either first_name and last_name "
                         "columns or one name column. Download the sample to see the layout.")
    students, skipped, seen = [], [], set()
    for number, row in enumerate(rows[1:MAX_ROWS + 1], start=2):
        cell = lambda i: row[i].strip() if i is not None and i < len(row) else ""
        first, last = cell(first_i), cell(last_i)
        if not (first and last) and full_i is not None:
            full = cell(full_i)
            if "," in full:
                last, first = (part.strip() for part in full.split(",", 1))
            elif " " in full.strip():
                first, last = full.strip().rsplit(" ", 1)
        try:
            jac = normalize_jac(cell(jac_i))
        except ValueError:
            skipped.append({"row": number, "reason": "JAC card number is not nine digits"})
            continue
        if not name_key(first) or not name_key(last):
            skipped.append({"row": number, "reason": "missing first or last name"})
            continue
        if jac in seen:
            skipped.append({"row": number, "reason": "JAC card number already listed above"})
            continue
        seen.add(jac)
        students.append({"first_name": first[:60], "last_name": last[:60], "preferred_name": cell(pref_i)[:60], "jac_number": jac})
    if len(rows) - 1 > MAX_ROWS:
        skipped.append({"row": MAX_ROWS + 2, "reason": f"only the first {MAX_ROWS} students are read"})
    if not students and len(rows) == 1:
        raise ValueError("That file has the column names but no students under them.")
    if not students:
        raise ValueError("No usable students were found in that file. Check the JAC card numbers have nine digits.")
    return students, skipped


class ClassLists:
    """One class list per course, in runtime/rosters/<course id>.json."""

    def __init__(self, root: Path, log=lambda *args: None) -> None:
        from sf_paths import data_dir
        self.folder = (data_dir() or root / "runtime") / "rosters"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log = log
        self.lock = threading.RLock()

    def _path(self, course_id: str) -> Path:
        if not SLUG.fullmatch(course_id or ""):
            raise ValueError("Invalid course.")
        return self.folder / f"{course_id}.json"

    def get(self, course_id: str) -> dict[str, Any] | None:
        path = self._path(course_id)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def summary(self, course_id: str) -> dict[str, Any]:
        roster = self.get(course_id)
        if roster is None:
            return {"course_id": course_id, "exists": False, "count": 0, "students": []}
        return {"course_id": course_id, "exists": True, "count": len(roster["students"]), "updated": roster["updated"],
                "source": roster.get("source", ""), "skipped": roster.get("skipped", []), "students": roster["students"]}

    def import_csv(self, course_id: str, filename: str, data: bytes) -> dict[str, Any]:
        if len(data) > 5_000_000:
            raise ValueError("That file is too large (5 MB limit).")
        students, skipped = parse_class_list(data)
        roster = {"course_id": course_id, "updated": now(), "source": str(filename or "class-list.csv")[:120],
                  "students": students, "skipped": skipped}
        with self.lock:
            path = self._path(course_id)
            atomic_write_text(path, json.dumps(roster, indent=2, ensure_ascii=False))
        self.log("class_list_imported", {"course": course_id, "students": len(students), "skipped": len(skipped)})
        return self.summary(course_id)

    def delete(self, course_id: str) -> dict[str, Any]:
        with self.lock:
            path = self._path(course_id)
            if path.exists():
                path.unlink()
        self.log("class_list_removed", {"course": course_id})
        return {"course_id": course_id, "deleted": True}

    def match(self, course_id: str, first: str, last: str, jac: str) -> dict[str, str] | None:
        """The class-list entry for this JAC card number if the name matches it, else None."""
        roster = self.get(course_id)
        if roster is None:
            raise ValueError("This course has no class list yet, so students cannot be checked in. Ask your professor.")
        entry = next((s for s in roster["students"] if s["jac_number"] == jac), None)
        if entry is None or name_key(last) != name_key(entry["last_name"]):
            return None
        firsts = {name_key(entry["first_name"])} | ({name_key(entry["preferred_name"])} if entry.get("preferred_name") else set())
        return entry if name_key(first) in firsts else None


class Attempts:
    """Every start of an exam per JAC card number, kept even when a session is deleted, plus allowed retakes."""

    def __init__(self, root: Path) -> None:
        from sf_paths import data_dir
        self.folder = (data_dir() or root / "runtime") / "attempts"
        self.folder.mkdir(parents=True, exist_ok=True)

    def _path(self, course_id: str, exam_id: str) -> Path:
        if not SLUG.fullmatch(course_id or "") or not SLUG.fullmatch(exam_id or ""):
            raise ValueError("Invalid exam.")
        return self.folder / f"{course_id}--{exam_id}.json"

    def _read(self, course_id: str, exam_id: str) -> dict[str, Any]:
        path = self._path(course_id, exam_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"students": {}}

    def _write(self, course_id: str, exam_id: str, data: dict[str, Any]) -> None:
        path = self._path(course_id, exam_id)
        atomic_write_text(path, json.dumps(data, indent=2))

    def record(self, course_id: str, exam_id: str, jac: str) -> dict[str, Any]:
        return self._read(course_id, exam_id)["students"].get(jac, {"sessions": [], "retakes": []})

    def used(self, course_id: str, exam_id: str, jac: str) -> int:
        return len(self.record(course_id, exam_id, jac)["sessions"])

    def allowed(self, course_id: str, exam_id: str, jac: str, base: int) -> int:
        return base + len(self.record(course_id, exam_id, jac)["retakes"])

    def add(self, course_id: str, exam_id: str, jac: str, session_id: str) -> None:
        data = self._read(course_id, exam_id)
        row = data["students"].setdefault(jac, {"sessions": [], "retakes": []})
        row["sessions"].append({"session_id": session_id, "started": now()})
        self._write(course_id, exam_id, data)

    def grant_retake(self, course_id: str, exam_id: str, jac: str, note: str = "") -> dict[str, Any]:
        data = self._read(course_id, exam_id)
        row = data["students"].setdefault(jac, {"sessions": [], "retakes": []})
        row["retakes"].append({"at": now(), "note": str(note)[:200]})
        self._write(course_id, exam_id, data)
        return row


class TryLimiter:
    """Locks a JAC card number after repeated failed check-ins, and the whole station after many, for a while.

    In memory only: a gateway restart clears it, which is fine for a placeholder on a supervised laptop.
    """

    def __init__(self, per_jac: int = 5, per_station: int = 20, window_seconds: int = 900) -> None:
        self.per_jac, self.per_station, self.window = per_jac, per_station, window_seconds
        self.fails: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def _recent(self, key: str) -> list[float]:
        cutoff = time.time() - self.window
        self.fails[key] = [t for t in self.fails.get(key, []) if t > cutoff]
        return self.fails[key]

    def check(self, jac: str) -> None:
        with self.lock:
            if len(self._recent("jac:" + jac)) >= self.per_jac or len(self._recent("station")) >= self.per_station:
                raise ValueError(LOCKED_OUT)

    def fail(self, jac: str) -> None:
        with self.lock:
            stamp = time.time()
            self._recent("jac:" + jac).append(stamp)
            self._recent("station").append(stamp)

    def clear(self, jac: str) -> None:
        with self.lock:
            self.fails.pop("jac:" + jac, None)
