"""Relational copy of the professor's course catalog and of each exam attempt. JSON remains the source of truth.

sync_courses mirrors the course list into Course_T. save_attempt mirrors one session file into Session_T and
SessionTurn_T (the ProfessorAttemptTranscript view reads them), creating the course, section, exam, student and
enrollment rows it needs the first time it sees them. It copies only a session that

    - was checked in against the class list (identity.py already matched the name and JAC card number),
    - has both consent flags true,
    - is not the setup self-test, and
    - carries a nine digit JAC card number.

Everything else returns False and creates nothing. Enrollment in SQLite is therefore derived from a session that
already passed the class list check; nothing here decides who may take an exam. The rows can be rebuilt from the
session files at any time (backfill, `sprintforge db-backfill`).

remove_attempt deletes one attempt. When it was the student's last one, the student's Person_T, Student_T and
Enrollment_T rows created here go with it, so deleting a student's sessions leaves no name or JAC card number in
the database.

Person_T.Email is NOT NULL UNIQUE and the app holds no email addresses, so the rows created here use placeholder
addresses under the reserved .invalid domain: jac-<JAC>@students.sprintforge.invalid for a student and
account-<account id>@professor.sprintforge.invalid (or unassigned@professor.sprintforge.invalid) for the instructor
of a section. They are never shown and never mailed.
"""
import json
import re
from contextlib import closing
from pathlib import Path

import db
from recordings import path_for

BUSY_TIMEOUT_S = 2.0            # a turn never waits longer than this for the database; the next save replays it
JAC = re.compile(r"[0-9]{9}")


def sync_courses(path: Path, courses: list[dict]) -> None:
    rows = [(c["id"], c["title"], c.get("code", "")) for c in courses]
    with closing(db.connect(path, timeout=BUSY_TIMEOUT_S)) as conn, conn:
        conn.executemany(
            """INSERT INTO Course_T(AppCourseKey, CourseTitle, CourseCode)
               VALUES (?, ?, ?)
               ON CONFLICT(AppCourseKey) DO UPDATE SET
                 CourseTitle=excluded.CourseTitle, CourseCode=excluded.CourseCode
               WHERE CourseTitle IS NOT excluded.CourseTitle OR CourseCode IS NOT excluded.CourseCode""",
            rows,
        )


def _one(conn, sql: str, params: tuple):
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def ensure_context(conn, session: dict) -> int | None:
    """Create the course, section, exam, student and enrollment rows this session needs, each only when missing,
    and return the SectionID they hang from.

    None (and nothing created) when the JAC card number is not exactly nine digits. The course's first section is
    used; save_attempt looks the attempt up in that section only, so a second section with the same exam key (and
    the student enrolled in both) still gives exactly one match."""
    student = session.get("student") or {}
    jac = student.get("jac_number")
    if not isinstance(jac, str) or not JAC.fullmatch(jac):
        return None
    course, exam = session["course"], session["exam"]
    course_id = _one(conn, "SELECT CourseID FROM Course_T WHERE AppCourseKey=?", (course["id"],))
    if course_id is None:
        course_id = conn.execute("INSERT INTO Course_T(AppCourseKey, CourseTitle, CourseCode) VALUES (?,?,?)",
                                 (course["id"], course.get("title") or course["id"], course.get("code") or "")).lastrowid
    section_id = _one(conn, "SELECT MIN(SectionID) FROM Section_T WHERE CourseID=?", (course_id,))
    if section_id is None:
        owner = session.get("owner")
        known = isinstance(owner, int) and not isinstance(owner, bool)
        email = f"account-{owner}@professor.sprintforge.invalid" if known else "unassigned@professor.sprintforge.invalid"
        instructor_id = _one(conn, "SELECT PersonID FROM Person_T WHERE Email=?", (email,))
        if instructor_id is None:
            instructor_id = conn.execute(
                "INSERT INTO Person_T(FirstName, LastName, Email, PersonType) VALUES ('Professor',?,?,'Instructor')",
                (f"account {owner}" if known else "unassigned", email)).lastrowid
        conn.execute("INSERT OR IGNORE INTO Instructor_T(InstructorID) VALUES (?)", (instructor_id,))
        section_id = conn.execute("INSERT INTO Section_T(CourseID, InstructorID) VALUES (?,?)",
                                  (course_id, instructor_id)).lastrowid
    title = exam.get("title") or exam["id"]
    row = conn.execute("SELECT ExamID, ExamTitle FROM Exam_T WHERE SectionID=? AND AppExamKey=?",
                       (section_id, exam["id"])).fetchone()
    if row is None:
        conn.execute("INSERT INTO Exam_T(SectionID, ExamTitle, AppExamKey) VALUES (?,?,?)", (section_id, title, exam["id"]))
    elif row[1] != title:
        conn.execute("UPDATE Exam_T SET ExamTitle=? WHERE ExamID=?", (title, row[0]))
    student_id = _one(conn, "SELECT StudentID FROM Student_T WHERE AppStudentKey=?", (jac,))
    if student_id is None:
        email = f"jac-{jac}@students.sprintforge.invalid"
        student_id = _one(conn, "SELECT PersonID FROM Person_T WHERE Email=?", (email,))
        if student_id is None:
            student_id = conn.execute(
                "INSERT INTO Person_T(FirstName, LastName, Email, PersonType) VALUES (?,?,?,'Student')",
                (str(student.get("first_name") or "Student"), str(student.get("last_name") or jac[-4:]), email)).lastrowid
        conn.execute("INSERT INTO Student_T(StudentID, AppStudentKey) VALUES (?,?)", (student_id, jac))
    conn.execute("INSERT OR IGNORE INTO Enrollment_T(SectionID, StudentID) VALUES (?,?)", (section_id, student_id))
    return section_id


class NewerCopy(Exception):
    """keep_newer: the database already holds a later copy of this attempt than the file being copied in."""


def save_attempt(path: Path, session: dict, audio_root: Path, keep_newer: bool = False) -> bool:
    """Mirror one attempt. keep_newer (backfill only, which reads a file some time before it writes): inside the
    write lock, refuse to move a finished attempt back to active or to drop turns the database already has,
    raising NewerCopy. A live save never sets it: it is the newest copy there is."""
    consent = session.get("consent") or {}
    if not (consent.get("information_accepted") is True and consent.get("start_confirmed") is True
            and (session.get("identity") or {}).get("method") == "class_list"):
        return False
    if session.get("selftest"):
        return False
    with closing(db.connect(path, timeout=BUSY_TIMEOUT_S)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")     # the lookups and the inserts below are one unit; `with conn` ends it
        if keep_newer:
            held = conn.execute("SELECT s.SessionStatus, (SELECT COUNT(*) FROM SessionTurn_T t WHERE t.SessionID=s.SessionID) "
                                "FROM Session_T s WHERE s.SessionCode=?", (session["id"],)).fetchone()
            if held is not None and ((held[0] != "active" and session["status"] == "active")
                                     or held[1] > len(session.get("turns", []))):
                raise NewerCopy()
        section_id = ensure_context(conn, session)
        if section_id is None:
            return False
        people = conn.execute(
            """SELECT DISTINCT st.StudentID,e.ExamID FROM Student_T st
               JOIN Enrollment_T en USING(StudentID) JOIN Section_T sec USING(SectionID)
               JOIN Course_T c USING(CourseID) JOIN Exam_T e USING(SectionID)
               WHERE st.AppStudentKey=? AND c.AppCourseKey=? AND e.AppExamKey=? AND sec.SectionID=?""",
            (session["student"]["jac_number"], session["course"]["id"], session["exam"]["id"], section_id)).fetchall()
        if len(people) != 1:
            # ensure_context made exactly these rows, so this cannot happen; if it ever does, raising rolls the
            # transaction back instead of committing context rows for an attempt that was not copied
            raise db.sqlite3.IntegrityError("Attempt context is not unique")
        student, exam = people[0]
        row = conn.execute(
            """INSERT INTO Session_T(SessionCode,StudentID,ExamID,StartDateTime,EndDateTime,SessionStatus,
                   VerificationMethod,ConsentRecord,ConsentDateTime) VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(SessionCode) DO UPDATE SET EndDateTime=excluded.EndDateTime,
                   SessionStatus=excluded.SessionStatus
               WHERE StudentID=excluded.StudentID AND ExamID=excluded.ExamID RETURNING SessionID""",
            (session["id"],student,exam,session["created"],(session.get("ended") or {}).get("at"),
             session["status"],"class_list",consent.get("document_version"),consent.get("confirmed_at"))).fetchone()
        if row is None:
            raise db.sqlite3.IntegrityError("Attempt identity conflict")
        sid = row[0]
        turns = []
        for number, turn in enumerate(session.get("turns", []), 1):
            recording = turn.get("recording") or {}
            audio = str(path_for(audio_root, session["id"], recording["id"])) if consent.get("audio_saved") and recording.get("id") else None
            turns.append((sid,number,turn["speaker"],turn["kind"],turn.get("text",""),turn.get("question_id"),
                          turn.get("t"),audio,int(bool(turn.get("withdrawn") or turn.get("undone")))))
        conn.executemany(
            """INSERT INTO SessionTurn_T(SessionID,TurnNumber,Speaker,TurnKind,TurnText,QuestionCode,TurnTime,AudioPath,
                   Superseded) VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(SessionID,TurnNumber) DO UPDATE SET Speaker=excluded.Speaker,TurnKind=excluded.TurnKind,
               TurnText=excluded.TurnText,QuestionCode=excluded.QuestionCode,TurnTime=excluded.TurnTime,
               AudioPath=excluded.AudioPath,Superseded=excluded.Superseded""", turns)
        conn.execute("DELETE FROM SessionTurn_T WHERE SessionID=? AND TurnNumber>?",(sid,len(turns)))
        return True


def remove_attempt(path: Path, code: str) -> None:
    """Delete one attempt, and the student's own rows when that was the student's last attempt.

    The turns go with the session (ON DELETE CASCADE). A student whose last session is deleted leaves no name or
    JAC card number behind: the Person_T row is removed when it is one this module created (its Email is the
    placeholder for that JAC card number), and Student_T and Enrollment_T follow by ON DELETE CASCADE. A seeded or
    hand-made person has another Email and is never touched. The next attempt creates the rows again."""
    with closing(db.connect(path, timeout=BUSY_TIMEOUT_S)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")     # the lookups and the deletes below are one unit; `with conn` ends it
        student = conn.execute("SELECT st.StudentID, st.AppStudentKey FROM Session_T s JOIN Student_T st USING(StudentID) "
                               "WHERE s.SessionCode=?", (code,)).fetchone()
        conn.execute("DELETE FROM Session_T WHERE SessionCode=?", (code,))
        if student is None or student[1] is None:
            return
        if _one(conn, "SELECT COUNT(*) FROM Session_T WHERE StudentID=?", (student[0],)):
            return
        conn.execute("DELETE FROM Person_T WHERE PersonID=? AND PersonType='Student' AND Email=?",
                     (student[0], f"jac-{student[1]}@students.sprintforge.invalid"))


def backfill(path: Path, sessions_dir: Path, audio_root: Path) -> dict[str, int]:
    """Copy every saved session file into the database. Safe to run again: each attempt is an upsert by its code.

    Returns counts only: copied, skipped (no class list check-in, incomplete consent, self-test or a malformed
    JAC card number) and failed (an unreadable file or a database error). Nothing from inside a file is returned.

    The file is read before the database write lock is taken, so a live answer can save in between. A file that is
    older than what the database holds (a finished attempt it shows as active, or fewer turns) is not copied; it is
    counted as newer_kept, and only when there is one."""
    counts = {"copied": 0, "skipped": 0, "failed": 0}
    for file in sorted(Path(sessions_dir).glob("*.json")):
        try:
            copied = save_attempt(path, json.loads(file.read_text(encoding="utf-8")), audio_root, keep_newer=True)
        except NewerCopy:
            counts["newer_kept"] = counts.get("newer_kept", 0) + 1
            continue
        except Exception:
            counts["failed"] += 1
            continue
        counts["copied" if copied else "skipped"] += 1
    return counts
