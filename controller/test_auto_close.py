"""Auto-close stale exams (2026-11-11). Two settings in the saved Setup and an exam's preset: "Close an unfinished
attempt after N minutes of no activity" (idle_close_minutes, default 60, 0 never) and "Closes on" (closes_at, an
ISO time). The gateway checks when it lists, starts or touches sessions (and once at start): a stale attempt is
ended with a clear reason and what was answered is kept; after its close time an exam leaves the students' list
and cannot be started. Every test uses a fake clock. Invented names only."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from interview import EXAM_CLOSED, EXAM_CLOSED_FOR_STUDENTS, DEFAULT_CONFIG, idle_reason
from test_http_api import ModelDown
from test_student_exams import INTERVIEW, RouteTests, STUDENT, Base


def at(minutes: float) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


class AutoCloseTests(Base):
    def setUp(self):
        super().setUp()
        self.engine.decider = ModelDown()      # no model here: answers are routed by the rules alone

    def started(self, exam=None):
        state = self.start(exam=exam)
        self.engine.answer(state["session_id"], "Two plus two is four.")
        return state["session_id"]

    def test_the_defaults_close_after_an_hour_and_have_no_close_time(self):
        self.assertEqual((DEFAULT_CONFIG["idle_close_minutes"], DEFAULT_CONFIG["closes_at"]), (60, None))
        config = self.engine.get_config()
        self.assertEqual((config["idle_close_minutes"], config["closes_at"]), (60, None))

    def test_an_attempt_left_without_activity_is_ended_and_its_answers_kept(self):
        session_id = self.started()
        self.engine.clock = lambda: at(59)
        self.assertEqual(self.engine.sweep(), 0)
        self.assertEqual(self.engine.get(session_id)["status"], "active")
        self.engine.clock = lambda: at(61)
        self.assertEqual(self.engine.sweep(), 1)
        session = self.engine.get(session_id)
        self.assertEqual((session["status"], session["ended"]["reason"]), ("done", "Closed after 60 minutes without activity"))
        self.assertIn("Two plus two is four.", [t["text"] for t in session["turns"] if t["speaker"] == "student"])
        saved = json.loads((self.engine.session_dir / f"{session_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["ended"]["reason"], idle_reason(60))
        self.assertEqual(self.engine.sweep(), 0)                                # nothing left to end

    def test_zero_minutes_never_closes_an_attempt(self):
        self.engine.set_config({"idle_close_minutes": 0})
        session_id = self.started()
        self.engine.clock = lambda: at(60 * 24 * 30)
        self.assertEqual(self.engine.sweep(), 0)
        self.assertEqual(self.engine.get(session_id)["status"], "active")

    def test_an_exam_preset_sets_its_own_idle_time(self):
        path = self.root / "config" / "courses.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        exam = next(e for c in stored["courses"] if c["id"] == "invented-101" for e in c["exams"] if e["id"] == "plain")
        exam["preset"] = {"idle_close_minutes": 5}
        path.write_text(json.dumps(stored), encoding="utf-8")
        session_id = self.started(exam={"course_id": "invented-101", "exam_id": "plain"})
        self.engine.clock = lambda: at(6)
        self.assertEqual(self.engine.sweep(), 1)
        self.assertEqual(self.engine.get(session_id)["ended"]["reason"], "Closed after 5 minutes without activity")

    def test_touching_a_stale_attempt_ends_it_before_anything_else(self):
        session_id = self.started()
        self.engine.clock = lambda: at(90)
        state = self.engine.answer(session_id, "A late answer.")
        self.assertEqual((state["status"], state["ended_reason"]), ("done", idle_reason(60)))
        session = self.engine.get(session_id)
        self.assertNotIn("A late answer.", [t["text"] for t in session["turns"]])

    def test_after_the_close_time_the_exam_leaves_the_list_and_attempts_end(self):
        self.engine.set_config({"closes_at": at(30).isoformat()})
        session_id = self.started()
        station = (self.engine.get_config()["course_id"], self.engine.get_config()["exam_id"])
        listed = lambda: {(e["course_id"], e["exam_id"]) for e in self.engine.student_exams()["exams"]}  # noqa: E731
        self.assertIn(station, listed())
        self.engine.clock = lambda: at(31)
        self.assertNotIn(station, listed())
        self.assertIn(("invented-101", "plain"), listed())                     # other exams stay open
        self.assertEqual(self.engine.sweep(), 1)
        self.assertEqual(self.engine.get(session_id)["ended"]["reason"], EXAM_CLOSED)
        with self.assertRaisesRegex(ValueError, EXAM_CLOSED_FOR_STUDENTS):
            self.start(student={**STUDENT, "jac_number": "009999999"})
        with self.assertRaisesRegex(ValueError, EXAM_CLOSED_FOR_STUDENTS):
            self.engine.check_student(STUDENT)

    def test_the_close_time_is_checked_and_kept_in_utc(self):
        saved = self.engine.set_config({"closes_at": "2026-12-01T12:00:00-05:00"})
        self.assertEqual(saved["closes_at"], "2026-12-01T17:00:00+00:00")
        self.assertIsNone(self.engine.set_config({"closes_at": ""})["closes_at"])
        for bad in ("next tuesday", "2026-12-01T12:00:00"):                    # no time zone: refused
            with self.assertRaises(ValueError):
                self.engine.set_config({"closes_at": bad})
        self.assertEqual(self.engine.set_config({"idle_close_minutes": -5})["idle_close_minutes"], 0)
        self.assertEqual(self.engine.set_config({"idle_close_minutes": 10**9})["idle_close_minutes"], 7 * 24 * 60)

    def test_a_demo_session_is_closed_the_same_way(self):
        with patch("interview.threading.Thread.start"):
            from test_consent import acceptance
            state = self.engine.start(None, "", acceptance(), dict(STUDENT), demo=True)
        self.engine.clock = lambda: at(61)
        self.assertEqual(self.engine.sweep(), 1)
        self.assertEqual(self.engine.get(state["session_id"])["status"], "done")


class AutoCloseRouteTests(RouteTests):
    def test_listing_sessions_ends_stale_attempts_first(self):
        engine = self.fake.interview
        setup = engine.setup(choice=INTERVIEW)
        status, state = self.call("POST", "/interview/start", {"student": STUDENT, "consent": __import__("test_consent").acceptance(),
                                                               "exam": INTERVIEW, "setup_revision": setup["revision"]})
        self.assertEqual(status, 200, state)
        engine.clock = lambda: at(61)
        try:
            status, body = self.call("GET", "/interview/sessions")
            self.assertEqual(status, 200)
            row = next(r for r in body["sessions"] if r["id"] == state["session_id"])
            self.assertEqual((row["status"], row["ended_reason"]), ("done", idle_reason(60)))
        finally:
            engine.clock = lambda: datetime.now(timezone.utc)

    # the inherited route tests run here too; they must still pass with the check in place


if __name__ == "__main__":
    unittest.main()
