"""Checks for the SprintForge database: python controller/test_db.py

Every test builds a throwaway database in a temporary folder; runtime/ is never touched.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import db  # noqa: E402

EXPECTED_TABLES = {
    "Person_T", "Instructor_T", "Student_T", "Course_T", "Section_T", "Enrollment_T", "Exam_T",
    "ExamDocument_T", "QuestionEssential_T", "Session_T", "Recording_T", "Clip_T", "Transcript_T",
    "SessionQuestion_T", "ModelAnswer_T", "FollowUp_T", "Interaction_T", "Response_T", "Evaluation_T", "SessionTurn_T",
    "ProfessorAccount_T", "ProfessorAccountMeta_T",   # 004: professor accounts (controller/prof_accounts.py)
}

# One process of the start-up race: wait for the shared start time, migrate, print what was applied.
RACER = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
import db
while time.time() < float(sys.argv[3]):
    pass
try:
    print(json.dumps({"applied": db.migrate(sys.argv[2])}))
except Exception as exc:
    print(json.dumps({"error": type(exc).__name__ + ": " + str(exc)[:200]}))
"""


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="sprintforge-db-"))
        self.path = self.folder / "test.db"

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def fresh(self, seeded: bool = False) -> sqlite3.Connection:
        db.migrate(self.path)
        if seeded:
            db.seed(self.path)
        return db.connect(self.path)

    def test_migrate_creates_every_table_once(self):
        self.assertEqual(db.migrate(self.path), [1, 2, 3, 4])
        self.assertEqual(db.migrate(self.path), [])  # running again changes nothing
        conn = db.connect(self.path)
        self.assertEqual(set(db.tables(conn)), EXPECTED_TABLES)
        self.assertEqual(db.version(conn), 4)
        conn.close()

    def test_foreign_keys_are_enforced(self):
        conn = self.fresh()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO Section_T (SectionID, CourseID, InstructorID) VALUES (1, 99, 99)")
        conn.close()

    def test_professor_course_persists_across_restart_and_rename(self):
        from catalog import Catalog
        from unittest.mock import patch
        with patch.dict("os.environ", {"SF_DATA_DIR": str(self.folder / "data")}):
            catalog = Catalog(self.folder, lambda *_: None)
            db.migrate(self.path)
            catalog.attach_course_db(self.path)
            original = catalog.save_course({"title": "Bench course", "code": "TEST"})
            conn = db.connect(self.path)
            first_id = conn.execute("SELECT CourseID FROM Course_T WHERE AppCourseKey=?", (original["id"],)).fetchone()[0]
            conn.close()
            catalog = Catalog(self.folder, lambda *_: None)
            catalog.attach_course_db(self.path)
            catalog.save_course({"id": original["id"], "title": "Renamed bench course", "code": "TEST2"})
            conn = db.connect(self.path)
            rows = conn.execute("SELECT CourseID, CourseTitle, CourseCode FROM Course_T").fetchall()
            self.assertEqual([tuple(row) for row in rows], [(first_id, "Renamed bench course", "TEST2")])
            conn.close()

    def test_seed_loads_cleanly_and_only_once(self):
        db.migrate(self.path)
        db.seed(self.path)
        self.assertEqual(db.check(self.path), [])
        counts = db.status(self.path)["tables"]
        # the sample rows fill every table except the professor accounts, which are never sample data
        self.assertTrue(all(counts[name] > 0 for name in EXPECTED_TABLES - set(db.ACCOUNT_TABLES)), counts)
        with self.assertRaises(RuntimeError):
            db.seed(self.path)

    def test_seed_ignores_the_professor_accounts(self):
        """The test account (prof_accounts.py) is created by the first sign-in; it never blocks the demo rows."""
        import prof_accounts
        db.migrate(self.path)
        prof_accounts.forget_ensured()
        self.assertEqual([a.username for a in prof_accounts.list_accounts(self.path)], ["Duke"])
        db.seed(self.path)
        self.assertGreater(db.status(self.path)["tables"]["Person_T"], 0)

    def test_one_recording_per_session(self):
        conn = self.fresh(seeded=True)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO Recording_T (RecordingID, SessionID) VALUES (2, 1)")
        conn.close()

    def test_demo_seed_refuses_a_real_course_only_database(self):
        with self.fresh() as conn:
            conn.execute("INSERT INTO Course_T (CourseTitle) VALUES ('Existing course')")
        conn.close()
        with self.assertRaises(RuntimeError):
            db.seed(self.path)

    def test_class_list_attempts_are_copied_into_seeded_data_and_deletion_cascades(self):
        """Rewritten 2026-11-11 (was test_only_enrolled_attempts_are_copied_and_deletion_cascades). The old rule
        'a student missing from Enrollment_T is refused' is gone: the session already passed the class list check
        in identity.py, so the enrollment row is created from it. Consent is still required."""
        import store
        conn = self.fresh(seeded=True)
        conn.execute("UPDATE Course_T SET AppCourseKey='lab' WHERE CourseID=1")
        conn.execute("UPDATE Exam_T SET AppExamKey='oral' WHERE ExamID=1")
        conn.execute("UPDATE Student_T SET AppStudentKey='000000002' WHERE StudentID=2")
        conn.commit()
        before = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                  for name in ("Person_T", "Student_T", "Instructor_T", "Section_T", "Exam_T", "Enrollment_T")}
        code = "20261108-100000-aabb"
        record = {"id":code, "student":{"jac_number":"000000002"},"course":{"id":"lab"},"exam":{"id":"oral"},
                  "created":"2026-11-08T10:00:00Z","status":"active","identity":{"method":"class_list"},
                  "consent":{"information_accepted":True,"start_confirmed":False,"audio_saved":False},
                  "turns":[{"speaker":"student","kind":"answer","text":"invented","recording":{"id":"a"*32}}]}
        self.assertFalse(store.save_attempt(self.path,record,self.folder))
        record["consent"]["start_confirmed"]=True
        self.assertTrue(store.save_attempt(self.path,record,self.folder))
        record["turns"][0]["withdrawn"]=True
        store.save_attempt(self.path,record,self.folder)
        rows=conn.execute("SELECT TurnText,AudioPath,Superseded FROM ProfessorAttemptTranscript WHERE SessionCode=?",(code,)).fetchall()
        self.assertEqual([tuple(r) for r in rows],[("invented",None,1)])
        # the seeded student, section and exam were found and used: nothing was added beside them
        after = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in before}
        self.assertEqual(after, before)
        # a student the seed never enrolled is now copied too, with a new student and enrollment row
        other = {**record, "id": "20261108-100500-ccdd", "student": {"jac_number": "000000003", "first_name": "Ben", "last_name": "Example"}}
        self.assertTrue(store.save_attempt(self.path, other, self.folder))
        after = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in before}
        self.assertEqual(after, {**before, "Person_T": before["Person_T"] + 1, "Student_T": before["Student_T"] + 1,
                                 "Enrollment_T": before["Enrollment_T"] + 1})
        store.remove_attempt(self.path,code)
        self.assertFalse(conn.execute("SELECT 1 FROM ProfessorAttemptTranscript WHERE SessionCode=?",(code,)).fetchall())
        self.assertEqual(db.check(self.path), [])
        conn.close()

    def test_question_order_is_unique_within_a_session(self):
        conn = self.fresh(seeded=True)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO SessionQuestion_T (SessionQuestionID, SessionID, QuestionID, SequenceNumber) VALUES (9, 1, 2, 1)")
        conn.close()

    def test_deleting_a_session_removes_everything_under_it(self):
        conn = self.fresh(seeded=True)
        conn.execute("DELETE FROM Session_T WHERE SessionID = 1")
        conn.commit()
        for table in ("Recording_T", "Clip_T", "Transcript_T", "SessionQuestion_T", "ModelAnswer_T",
                      "FollowUp_T", "Interaction_T", "Response_T", "Evaluation_T"):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        conn.close()

    def test_exam_with_sessions_cannot_be_deleted(self):
        conn = self.fresh(seeded=True)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM Exam_T WHERE ExamID = 1")
        conn.close()

    def test_purging_a_recording_keeps_responses_and_grades(self):
        conn = self.fresh(seeded=True)
        conn.execute("DELETE FROM Recording_T WHERE RecordingID = 1")
        conn.commit()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM Response_T WHERE RecordingID IS NULL").fetchone()[0], 3)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM Evaluation_T").fetchone()[0], 1)
        conn.close()

    def test_person_type_is_checked(self):
        conn = self.fresh()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO Person_T VALUES (1, 'A', 'B', 'a@example.edu', 'Visitor')")
        conn.close()

    def test_failed_migration_rolls_back(self):
        folder = self.folder / "migrations"
        folder.mkdir()
        shutil.copy(db.MIGRATIONS / "001_init.sql", folder / "001_init.sql")
        (folder / "002_broken.sql").write_text("CREATE TABLE Extra_T (X INTEGER);\nTHIS IS NOT SQL;\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            db.migrate(self.path, folder)
        conn = db.connect(self.path)
        self.assertEqual(db.version(conn), 1)  # 001 stayed, 002 left no trace
        self.assertNotIn("Extra_T", db.tables(conn))
        conn.close()

    def test_four_processes_migrating_one_new_file_at_once(self):
        """The edge and the gateway start together on a new box: nobody fails and the schema is applied once."""
        controller = str(Path(__file__).parent)
        for round_number in range(6):
            path = self.folder / f"race-{round_number}.db"
            start = time.time() + 1.5
            racers = [subprocess.Popen([sys.executable, "-c", RACER, controller, str(path), repr(start)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
            results = []
            for racer in racers:
                out, err = racer.communicate(timeout=120)
                self.assertEqual(racer.returncode, 0, err[-400:])
                results.append(json.loads(out.strip().splitlines()[-1]))
            self.assertEqual([r for r in results if "error" in r], [], f"round {round_number}")
            applied = sorted((r["applied"] for r in results), key=len)
            self.assertEqual(applied, [[], [], [], [1, 2, 3, 4]], f"round {round_number}")
            self.assertEqual(db.check(path), [])
            conn = db.connect(path)
            self.assertEqual(len(db.tables(conn)), 22)
            self.assertEqual(db.version(conn), 4)
            conn.close()

    def test_a_failing_statement_keeps_the_last_good_version(self):
        folder = self.folder / "migrations"
        folder.mkdir()
        shutil.copy(db.MIGRATIONS / "001_init.sql", folder / "001_init.sql")
        (folder / "002_broken.sql").write_text(
            "-- a comment with a semicolon; and an apostrophe: it's fine\n"
            "CREATE TABLE Extra_T (X INTEGER); CREATE TABLE Extra2_T (Y TEXT DEFAULT ';');\n"
            "INSERT INTO Extra_T VALUES (1);\n"
            "INSERT INTO NoSuchTable_T VALUES (1);\n"
            "CREATE TABLE Extra3_T (Z INTEGER);\n", encoding="utf-8")
        (folder / "003_after.sql").write_text("CREATE TABLE Later_T (X INTEGER);\n", encoding="utf-8")
        with self.assertRaises(RuntimeError) as raised:
            db.migrate(self.path, folder)
        self.assertIn("002_broken.sql", str(raised.exception))
        conn = db.connect(self.path)
        self.assertEqual(db.version(conn), 1)
        for name in ("Extra_T", "Extra2_T", "Extra3_T", "Later_T"):
            self.assertNotIn(name, db.tables(conn))
        conn.close()
        # once the file is repaired the same call finishes the job, and two statements on one line are both run
        (folder / "002_broken.sql").write_text(
            "CREATE TABLE Extra_T (X INTEGER); CREATE TABLE Extra2_T (Y TEXT DEFAULT ';');\n-- the end\n", encoding="utf-8")
        self.assertEqual(db.migrate(self.path, folder), [2, 3])
        conn = db.connect(self.path)
        self.assertEqual(db.version(conn), 3)
        self.assertLessEqual({"Extra_T", "Extra2_T", "Later_T"}, set(db.tables(conn)))
        conn.close()

    def test_a_locked_database_is_retried_and_then_reported(self):
        """Another process holds the write lock: migrate waits and retries; if the lock never ends the lock error
        is raised as it is (sqlite3.OperationalError), not dressed up as a broken migration."""
        from unittest import mock
        db.migrate(self.path)
        real_connect = db.connect
        calls = []

        def busy_twice(path=db.DEFAULT_DB, *args, **kwargs):
            calls.append(1)
            if len(calls) <= 2:
                raise sqlite3.OperationalError("database is locked")
            return real_connect(path, *args, **kwargs)
        with mock.patch.object(db, "connect", busy_twice), mock.patch.object(db.time, "sleep") as sleep:
            self.assertEqual(db.migrate(self.path), [])
        self.assertEqual(len(calls), 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.15, 0.15])
        with mock.patch.object(db, "connect", side_effect=sqlite3.OperationalError("database is locked")) as always, \
                mock.patch.object(db.time, "sleep"):
            with self.assertRaises(sqlite3.OperationalError):
                db.migrate(self.path)
        self.assertEqual(always.call_count, 6)
        with mock.patch.object(db, "connect", side_effect=sqlite3.OperationalError("unable to open database file")) as once:
            with self.assertRaises(sqlite3.OperationalError):
                db.migrate(self.path)
        self.assertEqual(once.call_count, 1)        # not a lock: raised at once

    @unittest.skipUnless(sys.platform != "win32", "file permissions are POSIX only")
    def test_new_database_file_is_private(self):
        db.migrate(self.path)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)


import sf_paths  # noqa: E402  (db.backfill reads the sessions folder from it)

MIRROR_TABLES = ("Person_T", "Student_T", "Instructor_T", "Section_T", "Enrollment_T", "Exam_T", "Session_T", "SessionTurn_T")


def invented_session(code="20261110-100000-aabbccddaabbccddaabbccddaabbccdd", jac="000000002", first="Ada", last="Sample", **changes):
    """A saved session the way interview.py writes it, for an invented student who checked in on the class list."""
    record = {"id": code, "student": {"first_name": first, "last_name": last, "jac_number": jac},
              "student_label": f"{first} {last}", "course": {"id": "lab", "title": "Invented Lab", "code": "INV 100"},
              "exam": {"id": "oral", "title": "Invented oral exam"}, "owner": 1,
              "created": "2026-11-10T10:00:00Z", "status": "done", "ended": {"at": "2026-11-10T10:09:00Z"},
              "identity": {"method": "class_list"}, "selftest": False,
              "consent": {"information_accepted": True, "start_confirmed": True, "audio_saved": False,
                          "document_version": "invented-1", "confirmed_at": "2026-11-10T09:59:00Z"},
              "turns": [{"speaker": "avatar", "kind": "question", "text": "What is a widget?", "question_id": "q1"},
                        {"speaker": "student", "kind": "answer", "text": "An invented answer.", "question_id": "q1",
                         "recording": {"id": "a" * 32}},
                        {"speaker": "avatar", "kind": "closing", "text": "Thank you."}]}
    record.update(changes)
    return record


class AttemptMirrorTests(unittest.TestCase):
    """Exam attempts reach the database: store.save_attempt on a migrated, unseeded file (invented people only)."""

    def setUp(self) -> None:
        import store
        self.store = store
        self.folder = Path(tempfile.mkdtemp(prefix="sprintforge-db-"))
        self.path = self.folder / "test.db"
        db.migrate(self.path)
        store.sync_courses(self.path, [{"id": "lab", "title": "Invented Lab", "code": "INV 100"}])

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def counts(self) -> dict:
        conn = db.connect(self.path)
        try:
            return {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in MIRROR_TABLES}
        finally:
            conn.close()

    def rows(self, sql: str, params: tuple = ()) -> list[tuple]:
        conn = db.connect(self.path)
        try:
            return [tuple(row) for row in conn.execute(sql, params)]
        finally:
            conn.close()

    def test_a_class_list_attempt_with_consent_creates_what_it_needs(self):
        record = invented_session()
        self.assertTrue(self.store.save_attempt(self.path, record, self.folder))
        expected = {name: 1 for name in MIRROR_TABLES}
        expected.update(Person_T=2, SessionTurn_T=3)       # the student and the placeholder instructor
        self.assertEqual(self.counts(), expected)
        self.assertEqual(self.rows("SELECT TurnNumber, Speaker, TurnText FROM ProfessorAttemptTranscript "
                                   "WHERE SessionCode=? ORDER BY TurnNumber", (record["id"],)),
                         [(1, "avatar", "What is a widget?"), (2, "student", "An invented answer."), (3, "avatar", "Thank you.")])
        self.assertEqual(self.rows("SELECT FirstName, LastName, Email, PersonType FROM Person_T ORDER BY PersonType"),
                         [("Professor", "account 1", "account-1@professor.sprintforge.invalid", "Instructor"),
                          ("Ada", "Sample", "jac-000000002@students.sprintforge.invalid", "Student")])
        self.assertEqual(self.rows("SELECT ExamTitle, AppExamKey FROM Exam_T"), [("Invented oral exam", "oral")])
        self.assertEqual(self.rows("SELECT SessionStatus, VerificationMethod, ConsentRecord FROM Session_T"),
                         [("done", "class_list", "invented-1")])
        self.assertEqual(db.check(self.path), [])
        # a second identical call changes no row counts
        self.assertTrue(self.store.save_attempt(self.path, record, self.folder))
        self.assertEqual(self.counts(), expected)

    def test_audio_path_only_with_audio_consent_and_a_recording(self):
        record = invented_session()
        self.store.save_attempt(self.path, record, self.folder)
        self.assertEqual(self.rows("SELECT AudioPath FROM SessionTurn_T ORDER BY TurnNumber"), [(None,), (None,), (None,)])
        record["consent"]["audio_saved"] = True
        self.store.save_attempt(self.path, record, self.folder)
        paths = [row[0] for row in self.rows("SELECT AudioPath FROM SessionTurn_T ORDER BY TurnNumber")]
        self.assertEqual([paths[0], paths[2]], [None, None])
        self.assertTrue(paths[1].endswith(f"{record['id']}-{'a' * 32}.wav"), paths[1])

    def test_a_withdrawn_turn_is_superseded_and_a_changed_exam_title_is_followed(self):
        record = invented_session()
        self.store.save_attempt(self.path, record, self.folder)
        record["turns"][1]["withdrawn"] = True
        record["exam"]["title"] = "Invented oral exam, renamed"
        self.store.save_attempt(self.path, record, self.folder)
        self.assertEqual(self.rows("SELECT Superseded FROM SessionTurn_T ORDER BY TurnNumber"), [(0,), (1,), (0,)])
        self.assertEqual(self.rows("SELECT ExamTitle FROM Exam_T"), [("Invented oral exam, renamed",)])

    def test_remove_attempt_deletes_the_session_and_its_turns(self):
        record = invented_session()
        self.store.save_attempt(self.path, record, self.folder)
        self.store.remove_attempt(self.path, record["id"])
        counts = self.counts()
        self.assertEqual((counts["Session_T"], counts["SessionTurn_T"]), (0, 0))
        self.store.remove_attempt(self.path, record["id"])   # a second delete, or an attempt never copied: no error
        self.store.remove_attempt(self.path, "20261110-000000-00000000000000000000000000000000")

    def test_deleting_a_students_last_session_removes_the_name_and_jac_number(self):
        first = invented_session()
        second = invented_session(code="20261110-110000-99887766998877669988776699887766")
        other = invented_session(code="20261110-101500-eeff0011eeff0011eeff0011eeff0011", jac="000000003", first="Ben", last="Example")
        for record in (first, second, other):
            self.assertTrue(self.store.save_attempt(self.path, record, self.folder))
        students = "SELECT FirstName, LastName, Email FROM Person_T WHERE PersonType='Student' ORDER BY Email"
        ada = ("Ada", "Sample", "jac-000000002@students.sprintforge.invalid")
        ben = ("Ben", "Example", "jac-000000003@students.sprintforge.invalid")
        self.store.remove_attempt(self.path, first["id"])
        self.assertEqual(self.rows(students), [ada, ben])    # Ada still has a session: her rows stay
        counts = self.counts()
        self.assertEqual((counts["Student_T"], counts["Enrollment_T"], counts["Session_T"]), (2, 2, 2))
        self.store.remove_attempt(self.path, second["id"])
        self.assertEqual(self.rows(students), [ben])         # her last session is gone, and so is she
        self.assertEqual(self.rows("SELECT AppStudentKey FROM Student_T"), [("000000003",)])
        counts = self.counts()
        self.assertEqual((counts["Student_T"], counts["Enrollment_T"], counts["Session_T"]), (1, 1, 1))
        self.assertEqual((counts["Instructor_T"], counts["Section_T"], counts["Exam_T"]), (1, 1, 1))   # not student data
        self.assertEqual(db.check(self.path), [])
        self.store.remove_attempt(self.path, other["id"])
        self.assertEqual(self.rows(students), [])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM Person_T WHERE Email LIKE '%000000002%' OR Email LIKE '%000000003%'"), [(0,)])
        self.assertEqual(db.check(self.path), [])
        # the next attempt creates the student again
        self.assertTrue(self.store.save_attempt(self.path, first, self.folder))
        self.assertEqual(self.rows(students), [ada])

    def test_deleting_a_session_never_removes_a_person_this_module_did_not_create(self):
        record = invented_session()
        self.assertTrue(self.store.save_attempt(self.path, record, self.folder))
        conn = db.connect(self.path)
        try:
            with conn:      # a hand-made student (a real address would be here) who has this session
                conn.execute("UPDATE Person_T SET Email='ada.sample@example.invalid' WHERE PersonType='Student'")
        finally:
            conn.close()
        self.store.remove_attempt(self.path, record["id"])
        counts = self.counts()
        self.assertEqual((counts["Session_T"], counts["Student_T"], counts["Enrollment_T"]), (0, 1, 1))
        self.assertEqual(self.rows("SELECT Email FROM Person_T WHERE PersonType='Student'"), [("ada.sample@example.invalid",)])

    def test_refused_sessions_create_nothing(self):
        refused = {
            "not checked against the class list": invented_session(identity={"method": "none"}),
            "no identity at all": invented_session(identity=None),
            "consent incomplete": invented_session(consent={"information_accepted": True, "start_confirmed": False}),
            "the setup self-test": invented_session(selftest=True),
            "a malformed JAC card number": invented_session(jac="12345"),
            "a JAC card number that is not a string": invented_session(jac=123456789),
        }
        for why, record in refused.items():
            with self.subTest(why=why):
                self.assertFalse(self.store.save_attempt(self.path, record, self.folder))
                self.assertEqual(self.counts(), {name: 0 for name in MIRROR_TABLES})

    def test_two_students_share_one_section_and_one_exam(self):
        self.assertTrue(self.store.save_attempt(self.path, invented_session(), self.folder))
        second = invented_session(code="20261110-101500-eeff0011eeff0011eeff0011eeff0011", jac="000000003", first="Ben", last="Example", owner=2)
        self.assertTrue(self.store.save_attempt(self.path, second, self.folder))
        counts = self.counts()
        self.assertEqual({name: counts[name] for name in ("Section_T", "Exam_T", "Instructor_T", "Student_T",
                                                          "Enrollment_T", "Session_T")},
                         {"Section_T": 1, "Exam_T": 1, "Instructor_T": 1, "Student_T": 2, "Enrollment_T": 2, "Session_T": 2})
        # a second exam in the same course reuses the section
        third = invented_session(code="20261110-103000-22334455223344552233445522334455", exam={"id": "final", "title": "Invented final"})
        self.assertTrue(self.store.save_attempt(self.path, third, self.folder))
        counts = self.counts()
        self.assertEqual((counts["Section_T"], counts["Exam_T"], counts["Session_T"]), (1, 2, 3))

    def test_a_column_added_to_the_turn_table_does_not_stop_the_mirror(self):
        """The turn INSERT names its nine columns, so a later migration that adds a column cannot shift them."""
        conn = db.connect(self.path)
        try:
            conn.execute("ALTER TABLE SessionTurn_T ADD COLUMN Note TEXT")
            conn.commit()
        finally:
            conn.close()
        record = invented_session(jac="000000001")
        self.assertTrue(self.store.save_attempt(self.path, record, self.folder))
        self.assertEqual(self.rows("SELECT TurnNumber, Speaker, TurnKind, TurnText, QuestionCode, Superseded, Note "
                                   "FROM SessionTurn_T ORDER BY TurnNumber"),
                         [(1, "avatar", "question", "What is a widget?", "q1", 0, None),
                          (2, "student", "answer", "An invented answer.", "q1", 0, None),
                          (3, "avatar", "closing", "Thank you.", None, 0, None)])

    def test_a_second_section_with_the_same_exam_still_mirrors_the_attempt_once(self):
        first = invented_session(jac="000000001")
        self.assertTrue(self.store.save_attempt(self.path, first, self.folder))
        conn = db.connect(self.path)
        try:   # a second section of the same course, with the same exam key, and the student enrolled in it too
            course, instructor, student = conn.execute(
                "SELECT sec.CourseID, sec.InstructorID, en.StudentID FROM Section_T sec JOIN Enrollment_T en USING(SectionID)").fetchone()
            section = conn.execute("INSERT INTO Section_T(CourseID, InstructorID) VALUES (?,?)", (course, instructor)).lastrowid
            conn.execute("INSERT INTO Exam_T(SectionID, ExamTitle, AppExamKey) VALUES (?,?,?)", (section, "Invented oral exam", "oral"))
            conn.execute("INSERT INTO Enrollment_T(SectionID, StudentID) VALUES (?,?)", (section, student))
            conn.commit()
        finally:
            conn.close()
        second = invented_session(code="20261110-110000-99887766998877669988776699887766", jac="000000001")
        self.assertTrue(self.store.save_attempt(self.path, second, self.folder))
        self.assertTrue(self.store.save_attempt(self.path, second, self.folder))      # a later save of the same attempt
        self.assertEqual(self.rows("SELECT COUNT(*) FROM Session_T WHERE SessionCode=?", (second["id"],)), [(1,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM SessionTurn_T t JOIN Session_T s USING(SessionID) WHERE s.SessionCode=?",
                                   (second["id"],)), [(3,)])
        counts = self.counts()
        self.assertEqual((counts["Section_T"], counts["Exam_T"], counts["Enrollment_T"], counts["Session_T"]), (2, 2, 2, 2))

    def test_a_session_without_an_owner_gets_the_unassigned_instructor(self):
        record = invented_session()
        del record["owner"]
        record["student"] = {"jac_number": "000000004"}      # no names saved: the fallback is used
        self.assertTrue(self.store.save_attempt(self.path, record, self.folder))
        self.assertEqual(self.rows("SELECT FirstName, LastName, Email FROM Person_T ORDER BY PersonType"),
                         [("Professor", "unassigned", "unassigned@professor.sprintforge.invalid"),
                          ("Student", "0004", "jac-000000004@students.sprintforge.invalid")])

    def test_store_connections_wait_two_seconds_at_most(self):
        from unittest import mock
        real, seen = db.connect, []

        def spy(path=db.DEFAULT_DB, timeout=None):
            seen.append(timeout)
            return real(path, timeout)
        with mock.patch.object(db, "connect", spy):
            self.store.save_attempt(self.path, invented_session(), self.folder)
            self.store.remove_attempt(self.path, "20261110-100000-aabbccddaabbccddaabbccddaabbccdd")
            self.store.sync_courses(self.path, [])
        self.assertEqual(seen, [2.0, 2.0, 2.0])
        conn = db.connect(self.path, timeout=2.0)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 2000)
        conn.close()
        conn = db.connect(self.path)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)     # the default is unchanged
        conn.close()

    def write_sessions(self) -> Path:
        sessions = self.folder / "sessions"
        sessions.mkdir()
        records = [invented_session(),
                   invented_session(code="20261110-101500-eeff0011eeff0011eeff0011eeff0011", jac="000000003", first="Ben", last="Example"),
                   invented_session(code="20261110-103000-22334455223344552233445522334455", jac="000000005", first="Cy", last="Placeholder",
                                    consent={"information_accepted": True, "start_confirmed": False})]
        for record in records:
            (sessions / f"{record['id']}.json").write_text(json.dumps(record), encoding="utf-8")
        return sessions

    def test_backfill_copies_the_session_files_and_prints_counts_only(self):
        import contextlib
        import io
        from unittest import mock
        sessions = self.write_sessions()
        self.assertEqual(db.backfill(self.path, sessions, self.folder), {"copied": 2, "skipped": 1, "failed": 0})
        first = self.counts()
        self.assertEqual((first["Session_T"], first["Student_T"], first["SessionTurn_T"]), (2, 2, 6))
        self.assertEqual(db.backfill(self.path, sessions, self.folder), {"copied": 2, "skipped": 1, "failed": 0})
        self.assertEqual(self.counts(), first)                # idempotent
        (sessions / "20261110-110000-broken.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(db.backfill(self.path, sessions, self.folder), {"copied": 2, "skipped": 1, "failed": 1})
        (sessions / "20261110-110000-broken.json").unlink()
        # the command line prints one line of counts and nothing from inside the files
        out = io.StringIO()
        with mock.patch.object(sf_paths, "resolve", return_value=mock.Mock(sessions=sessions)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(db.main(["backfill", "--db", str(self.path)]), 0)
        self.assertEqual(out.getvalue().strip(), "copied 2, skipped 1 (no class list or consent), failed 0")
        for private in ("Ada", "Sample", "Example", "000000002", "widget"):
            self.assertNotIn(private, out.getvalue())

    def test_the_operator_command_runs_the_same_backfill(self):
        import contextlib
        import io
        from unittest import mock
        sys.path.insert(0, str(Path(__file__).parent))
        import sfctl
        sessions = self.write_sessions()
        out = io.StringIO()
        with mock.patch.object(sfctl.prof_accounts, "default_path", return_value=self.path), \
                mock.patch.object(sf_paths, "resolve", return_value=mock.Mock(sessions=sessions)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(sfctl.cmd_db_backfill(None), 0)
        self.assertEqual(out.getvalue().strip(), "copied 2, skipped 1 (no class list or consent), failed 0")
        self.assertEqual(self.counts()["Session_T"], 2)
        # and sprintforge db-backfill reaches that handler
        with mock.patch.object(sfctl, "box_only", return_value=None), mock.patch.object(sfctl, "setup_env"), \
                mock.patch.object(sfctl, "supervisor_found", return_value=False), \
                mock.patch.object(sfctl, "cmd_db_backfill", return_value=0) as handler:
            self.assertEqual(sfctl.main(["db-backfill"]), 0)
        handler.assert_called_once()


class AttemptMirrorEngineTests(unittest.TestCase):
    """interview.py _save: the JSON file is the record, and no database problem of any kind fails a turn."""

    def test_save_survives_any_error_from_the_mirror_and_logs_it(self):
        from unittest import mock
        from catalog import Catalog
        from interview import InterviewEngine
        import store
        folder = Path(tempfile.mkdtemp(prefix="sprintforge-db-"))
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", folder / "config")
        with mock.patch.dict("os.environ", {"SF_DATA_DIR": ""}):
            log = mock.Mock()
            catalog = Catalog(folder, mock.Mock())
            engine = InterviewEngine(folder, mock.Mock(), mock.Mock(return_value="Follow-up?"), mock.Mock(), mock.Mock(),
                                     log, catalog, moves={"enabled": False})
            engine.recording_dir = folder / "answer-recordings"
            db.migrate(folder / "test.db")
            catalog.attach_course_db(folder / "test.db")
            record = invented_session(bank={"id": "b", "title": "Invented bank", "mode": "oral_exam"},
                                      settings={"persona": "Examiner"}, questions=[], asked=[])
            with mock.patch.object(store, "save_attempt", side_effect=RuntimeError("anything at all")) as save, \
                    mock.patch.object(engine, "export_markdown", return_value="# invented\n"):
                engine._save(record)
            save.assert_called_once()
            self.assertTrue((engine.session_dir / f"{record['id']}.json").is_file())
            self.assertTrue((engine.session_dir / f"{record['id']}.md").is_file())
            log.assert_any_call("attempt_database_sync_pending", {"error_type": "RuntimeError"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
