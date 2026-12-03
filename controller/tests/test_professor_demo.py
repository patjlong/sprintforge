"""The professor's "Open student view" as a demo (2026-11-11): the student flow runs, and nothing is saved.

    py -3.12 controller/tests/test_professor_demo.py

POST /interview/demo_start (a professor route at the edge) or /interview/start with "demo": true starts a session
the gateway keeps in memory only: no session file, no Markdown transcript, no recording, no database row, no
attempt, no class-list check, no event that names it, and the professor's Exams list never shows it. The flag is
accepted only from a signed-in professor: the edge sends "none" on the student route, and the gateway refuses that
with 403. Real gateway.Handler on a loopback port, box profile, invented data only.
"""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gateway_scoping import A, ScopingTests  # noqa: E402

import db  # noqa: E402
from interview import DEMO_ONLY_PROFESSOR  # noqa: E402
from test_consent import acceptance  # noqa: E402

STUDENT = {"first_name": "Pat", "last_name": "Invented", "jac_number": "123456789"}
CHOICE = {"course_id": "a-course", "exam_id": "oral"}


class ProfessorDemoTests(ScopingTests):
    box = True

    def setUp(self) -> None:
        super().setUp()
        self.fake.prewarm_bank = lambda choice=None: None
        self.db = self.tmp / "course.db"
        db.migrate(self.db)
        self.fake.catalog.attach_course_db(self.db)

    def snapshot(self) -> dict[str, str]:
        """Every file under the test folder (app root, recordings, data, the database) with a hash of its bytes."""
        return {str(path.relative_to(self.tmp)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(self.tmp.rglob("*")) if path.is_file()}

    def rows(self) -> int:
        conn = db.connect(self.db)
        try:
            return sum(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in db.tables(conn))
        finally:
            conn.close()

    def revision(self) -> str:
        status, setup = self.call("GET", "/interview/setup?course=a-course&exam=oral", "none")
        self.assertEqual(status, 200, setup)
        return setup["revision"]

    def demo(self, who: str = f"account:{A}", path: str = "/interview/demo_start", **extra):
        return self.call("POST", path, who, {"student": STUDENT, "consent": acceptance(), "exam": CHOICE,
                                             "setup_revision": self.revision(), **extra})

    def test_a_demo_session_writes_nothing_to_disk_or_the_database(self):
        before, rows, events = self.snapshot(), self.rows(), len(self.fake.events)
        status, state = self.demo()
        self.assertEqual(status, 200, state)
        session_id = state["session_id"]
        self.assertTrue(self.fake.interview.get(session_id)["demo"])
        # a spoken answer while the demo is open (its exam has one question): the recording is dropped, not written
        # next to the session. (It used to come second, after the one question was answered, so it reached a closed
        # session; a recording for a closed session without a submission id is now refused, ClosedNotSaved.)
        spoken = self.fake.interview.answer(session_id, "A widget is a small part.",
                                            recording={"wav": b"RIFF" + bytes(40), "duration": 1.0, "waveform": []})
        turns = [t for t in self.fake.interview.get(session_id)["turns"] if t["speaker"] == "student"]
        self.assertEqual([t.get("recording_not_saved") for t in turns], ["demo"], spoken)
        status, turn = self.call("POST", "/interview/answer", "none", {"session_id": session_id, "text": "A second answer."})
        self.assertEqual(status, 200, turn)
        status, ended = self.call("POST", "/interview/end", "none", {"session_id": session_id})
        self.assertEqual((status, ended["status"]), (200, "done"))
        self.assertEqual(self.snapshot(), before)                       # no session file, transcript, recording
        self.assertEqual(self.rows(), rows)                             # no database row
        self.assertFalse(any(session_id in json.dumps(data) for _kind, data in self.fake.events[events:]))
        self.assertNotIn(session_id, self.sessions(f"account:{A}"))     # nothing in the professor's Exams tab
        self.assertNotIn(session_id, self.sessions("operator"))
        self.assertFalse((self.fake.interview.session_dir / f"{session_id}.json").exists())
        self.assertFalse((self.fake.interview.session_dir / f"{session_id}.md").exists())

    def test_a_demo_does_not_count_against_attempts_or_need_the_class_list(self):
        engine = self.fake.interview
        status, _ = self.call("POST", "/interview/config", f"account:{A}", {**CHOICE, "identity_check": "class_list",
                                                                            "attempts_allowed": 1})
        self.assertEqual(status, 200)
        before = self.snapshot()
        for _ in range(3):                                             # more demos than attempts allowed
            status, state = self.demo()
            self.assertEqual(status, 200, state)
        self.assertEqual(engine.attempts.record("a-course", "oral", STUDENT["jac_number"])["sessions"], [])
        self.assertEqual(self.snapshot(), before)

    def test_the_demo_flag_is_refused_without_a_professor_sign_in(self):
        before = self.snapshot()
        for path, extra in (("/interview/demo_start", {}), ("/interview/start", {"demo": True})):
            status, body = self.demo("none", path, **extra)
            self.assertEqual((status, body.get("error")), (403, DEMO_ONLY_PROFESSOR), path)
        self.assertEqual(self.fake.interview.demo_sessions, {})
        self.assertEqual(self.snapshot(), before)

    def test_a_signed_in_professor_may_also_send_the_flag_on_start(self):
        status, state = self.demo("operator", "/interview/start", demo=True)
        self.assertEqual(status, 200, state)
        self.assertIn(state["session_id"], self.fake.interview.demo_sessions)

    def test_a_real_start_is_still_saved(self):
        status, state = self.call("POST", "/interview/start", "none", {"student": STUDENT, "consent": acceptance(), "exam": CHOICE,
                                                                     "setup_revision": self.revision()})
        self.assertEqual(status, 200, state)
        self.assertTrue((self.fake.interview.session_dir / f"{state['session_id']}.json").exists())
        self.assertNotIn(state["session_id"], self.fake.interview.demo_sessions)


if __name__ == "__main__":
    unittest.main()
