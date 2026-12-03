"""Whether the student sees what was heard (the transcript) during the exam. The professor decides in Setup; it is
off by default because the client finds it a distraction. When it is off the transcript is withheld from every
response sent to the student page, while the professor's record keeps it. Students can still listen back and redo."""
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from catalog import Catalog
from interview import DEFAULT_CONFIG, InterviewEngine
from test_consent import acceptance

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}
ANSWER = "A functional requirement says what the system does"


def recording(tag):
    return {"wav": b"RIFF" + tag.encode(), "duration": 1.5, "waveform": [0.1, 0.4]}


class TranscriptVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        decided = SimpleNamespace(label="answered", abstained=False, confidence=0.9, probabilities={"answered": 0.9},
                                  record=lambda: {"label": "answered", "confidence": 0.9})
        self.engine = InterviewEngine(self.root, Mock(choice=Mock(return_value=decided)), Mock(return_value="Can you give an example?"),
                                      Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})
        self.engine.set_config({"identity_check": "off", "questions": 2, "question_order": "in_order", "redos_allowed": 1})

    def start(self, jac="001234567"):
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), {**STUDENT, "jac_number": jac})["session_id"]

    def professor_record(self, sid):
        return [t["text"] for t in self.engine.get(sid)["turns"] if t["speaker"] == "student"]

    def test_off_by_default_and_saved_as_a_true_boolean(self):
        self.assertIs(DEFAULT_CONFIG["show_transcript_to_student"], False)
        self.assertIs(self.engine.setup()["show_transcript_to_student"], False)
        self.assertIs(self.engine.set_config({"show_transcript_to_student": True})["show_transcript_to_student"], True)
        self.assertIs(self.engine.set_config({"show_transcript_to_student": "yes"})["show_transcript_to_student"], False)  # only a real true turns it on

    def test_off_withholds_the_transcript_from_the_student_but_the_professor_keeps_it(self):
        sid = self.start()
        draft = self.engine.draft(sid, ANSWER, recording("a"))
        self.assertIsNone(draft["transcript"])
        self.assertEqual(draft["redos_left"], 1)  # listen back and redo still work
        state = self.engine.submit_draft(sid, draft["draft_id"])
        self.assertIsNone(state["transcript"])
        self.assertIsNone(state["heard"])
        typed = self.engine.answer(sid, "A typed answer about requirements")
        self.assertIsNone(typed["heard"])
        self.assertEqual(self.professor_record(sid)[:2], [ANSWER, "A typed answer about requirements"])

    def test_on_shows_the_student_what_was_heard(self):
        self.engine.set_config({"show_transcript_to_student": True})
        sid = self.start()
        draft = self.engine.draft(sid, ANSWER, recording("a"))
        self.assertEqual(draft["transcript"], ANSWER)
        state = self.engine.submit_draft(sid, draft["draft_id"])
        self.assertEqual((state["transcript"], state["heard"]), (ANSWER, ANSWER))

    def test_the_setting_is_fixed_when_the_exam_starts(self):
        sid = self.start()  # started while off
        self.engine.set_config({"show_transcript_to_student": True})  # changing Setup mid-exam does not change it
        self.assertIsNone(self.engine.draft(sid, ANSWER, recording("a"))["transcript"])
        self.assertIs(self.engine.get(sid)["settings"]["show_transcript_to_student"], False)

    def test_sessions_from_before_the_setting_keep_showing_it(self):
        sid = self.start()
        session = self.engine.get(sid)
        del session["settings"]["show_transcript_to_student"]
        self.engine._save(session)
        self.assertEqual(self.engine.draft(sid, ANSWER, recording("a"))["transcript"], ANSWER)

    def test_a_replayed_submit_is_withheld_too(self):
        sid = self.start()
        draft = self.engine.draft(sid, ANSWER, recording("a"))
        self.engine.submit_draft(sid, draft["draft_id"])
        replay = self.engine.submit_draft(sid, draft["draft_id"])  # a lost acknowledgement, retried
        self.assertTrue(replay.get("draft_replayed"))
        self.assertIsNone(replay["transcript"])


if __name__ == "__main__":
    unittest.main()
