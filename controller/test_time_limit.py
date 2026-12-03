"""The per-answer time limit: when a student's answer time runs out, what they had is kept, marked as
timed out for the professor, and the exam moves to the next question with no follow-up. It sits beside
the time allowed for the whole exam: if that is over too, the exam ends. Nothing is graded."""
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from catalog import Catalog
from interview import InterviewEngine, TIME_UP_LINE
from test_consent import acceptance

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}


class AnswerTimeLimitTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        self.generate = Mock(return_value="Can you give an example?")
        self.engine = InterviewEngine(self.root, Mock(), self.generate, Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})
        self.engine.set_config({"identity_check": "off", "questions": 2, "time_limit_seconds": 30, "session_minutes": 30})
        with patch("interview.threading.Thread.start"):
            self.state = self.engine.start(None, "", acceptance(), dict(STUDENT))
        self.sid = self.state["session_id"]

    def test_setting_is_saved_and_clamped(self):
        self.assertEqual(self.engine.get(self.sid)["settings"]["time_limit_seconds"], 30)
        self.assertEqual(self.engine.set_config({"time_limit_seconds": 5})["time_limit_seconds"], 15)
        self.assertIsNone(self.engine.set_config({"time_limit_seconds": None})["time_limit_seconds"])

    def test_both_clocks_are_offered_to_the_student_page(self):
        setup = self.engine.setup()
        self.assertEqual((setup["time_limit_seconds"], setup["session_minutes"]), (30, 30))
        self.assertIsNotNone(self.state["seconds_left"])  # the exam clock still runs

    def test_partial_answer_is_kept_and_the_exam_moves_on(self):
        first_question = self.engine.get(self.sid)["question_ids"][0]
        state = self.engine.time_up(self.sid, "  A functional requirement is  ")
        self.assertFalse(state["done"])
        self.assertEqual(state["question_number"], 2)
        self.assertTrue(state["utterance"].startswith("Time is up for that one."))
        session = self.engine.get(self.sid)
        turn = next(t for t in session["turns"] if t["speaker"] == "student")
        self.assertEqual((turn["kind"], turn["text"], turn["timed_out"], turn["question_id"]),
                         ("time_up", "A functional requirement is", True, first_question))
        self.assertEqual(session["decisions"][-1]["rule"], "rule:time_limit")
        self.generate.assert_not_called()  # no follow-up and no model call: the time is over

    def test_no_answer_is_recorded_plainly_and_the_last_question_closes(self):
        self.engine.time_up(self.sid, "")
        state = self.engine.time_up(self.sid, "")
        self.assertTrue(state["done"])
        session = self.engine.get(self.sid)
        self.assertEqual([t["text"] for t in session["turns"] if t["kind"] == "time_up"], ["(No answer before the time limit.)"] * 2)
        self.assertEqual(session["ended"]["reason"], "All questions asked.")
        self.assertIn("(time up)", (self.engine.session_dir / f"{self.sid}.md").read_text(encoding="utf-8"))

    def test_exam_time_over_too_ends_the_exam(self):
        record = self.engine.get(self.sid)
        record["deadline"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="seconds")
        self.engine._save(record)
        state = self.engine.time_up(self.sid, "My late answer")
        self.assertTrue(state["done"])
        self.assertEqual(state["utterance"], TIME_UP_LINE)
        session = self.engine.get(self.sid)
        self.assertEqual(session["ended"]["reason"], "The time allowed ran out.")
        self.assertEqual(session["turns"][-2]["text"], "My late answer")  # the answer is kept

    def test_finished_session_is_left_alone(self):
        self.engine.end(self.sid)
        before = len(self.engine.get(self.sid)["turns"])
        self.engine.time_up(self.sid, "too late")
        self.assertEqual(len(self.engine.get(self.sid)["turns"]), before)


if __name__ == "__main__":
    unittest.main()
