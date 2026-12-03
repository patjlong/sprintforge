"""Redo an answer: a recorded answer is held for review, then submitted or thrown away. Redos are limited
per question, a redone recording is never saved, and the professor's record shows only the count."""
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from catalog import Catalog
from interview import InterviewEngine
from test_consent import acceptance

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}
SKIP = "I don't remember"  # a quick-rule reply: moves to the next question without a model call


def recording(tag):
    return {"wav": b"RIFF" + tag.encode(), "duration": 1.5, "waveform": [0.1, 0.4]}


class RedoTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        # a stand-in for the local model's routing decision: every answer counts as answered
        decided = SimpleNamespace(label="answered", abstained=False, confidence=0.9, probabilities={"answered": 0.9},
                                  record=lambda: {"label": "answered", "confidence": 0.9})
        self.engine = InterviewEngine(self.root, Mock(choice=Mock(return_value=decided)), Mock(return_value="Can you give an example?"), Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})
        self.engine.set_config({"identity_check": "off", "questions": 2, "question_order": "in_order", "redos_allowed": 1, "time_limit_seconds": 30,
                                "show_transcript_to_student": True})  # these tests read the transcript on the review screen
        with patch("interview.threading.Thread.start"):
            self.sid = self.engine.start(None, "", acceptance(), dict(STUDENT))["session_id"]

    def saved_recordings(self):
        return [p for p in self.engine.recording_dir.rglob("*") if p.is_file()] if self.engine.recording_dir.exists() else []

    def students(self):
        return [t for t in self.engine.get(self.sid)["turns"] if t["speaker"] == "student"]

    def test_setting_default_and_clamp(self):
        self.assertEqual(self.engine.setup()["redos_allowed"], 1)
        self.assertEqual(self.engine.set_config({"redos_allowed": 9})["redos_allowed"], 3)
        self.assertEqual(self.engine.set_config({"redos_allowed": -1})["redos_allowed"], 0)

    def test_failed_submit_keeps_draft_and_can_be_retried(self):
        draft = self.engine.draft(self.sid, SKIP, recording("retry"))
        with patch.object(self.engine, "_store_recording", side_effect=OSError("temporary disk failure")):
            with self.assertRaisesRegex(OSError, "temporary"):
                self.engine.submit_draft(self.sid, draft["draft_id"])
        self.assertEqual(self.engine.drafts[self.sid]["id"], draft["draft_id"])
        self.assertEqual(self.students(), [])
        self.engine.submit_draft(self.sid, draft["draft_id"])
        self.assertEqual(len(self.students()), 1)

    def test_lost_submit_reply_retry_is_idempotent_and_preserves_next_draft(self):
        draft = self.engine.draft(self.sid, SKIP, recording("once"))
        first = self.engine.submit_draft(self.sid, draft["draft_id"])
        pending = self.engine.draft(self.sid, "Next answer", recording("next"))
        retry = self.engine.submit_draft(self.sid, draft["draft_id"])
        self.assertEqual(first["question_number"], retry["question_number"])
        self.assertEqual(len(self.students()), 1)
        self.assertEqual(len(self.saved_recordings()), 1)
        self.assertEqual(self.engine.drafts[self.sid]["id"], pending["draft_id"])

    def test_reconnect_and_repeat_keep_draft_even_past_exam_deadline(self):
        draft = self.engine.draft(self.sid, SKIP, recording("reconnect"))
        with patch.object(self.engine, "_overdue", return_value=True):
            for state in (self.engine.reconnect(self.sid, 42), self.engine.repeat(self.sid)):
                self.assertFalse(state["done"])
                self.assertEqual(self.engine.drafts[self.sid]["id"], draft["draft_id"])
            state = self.engine.submit_draft(self.sid, draft["draft_id"])
            self.assertTrue(state["done"])
        self.assertEqual(self.students()[0]["text"], SKIP)

    def test_timed_out_draft_retry_is_idempotent(self):
        draft = self.engine.draft(self.sid, "Partial answer", recording("timeout"))
        self.engine.submit_draft(self.sid, draft["draft_id"], timed_out=True)
        self.engine.submit_draft(self.sid, draft["draft_id"], timed_out=True)
        self.assertEqual(len(self.students()), 1)
        self.assertEqual(len(self.saved_recordings()), 1)

    def test_lost_final_submit_reply_reconnects_and_acknowledges_once(self):
        self.engine.answer(self.sid, SKIP)
        draft = self.engine.draft(self.sid, SKIP, recording("final"))
        self.assertTrue(self.engine.submit_draft(self.sid, draft["draft_id"])["done"])
        self.assertTrue(self.engine.reconnect(self.sid, 42)["done"])
        retry = self.engine.submit_draft(self.sid, draft["draft_id"])
        self.assertTrue(retry["done"])
        self.assertTrue(retry["draft_replayed"])
        self.assertEqual(len(self.students()), 2)
        self.assertEqual(len(self.saved_recordings()), 1)

    def test_nothing_is_saved_until_submit(self):
        draft = self.engine.draft(self.sid, "First try", recording("a"))
        self.assertEqual((draft["transcript"], draft["redos_left"]), ("First try", 1))
        self.assertEqual(self.students(), [])
        self.assertEqual(self.saved_recordings(), [])
        state = self.engine.submit_draft(self.sid, draft["draft_id"])
        self.assertEqual(state["transcript"], "First try")
        turn = self.students()[0]
        self.assertEqual((turn["text"], turn["input_kind"]), ("First try", "audio"))
        self.assertNotIn("redos", turn)
        self.assertEqual(len(self.saved_recordings()), 1)

    def test_redo_discards_the_recording_and_counts(self):
        first = self.engine.draft(self.sid, "Um, wrong start", recording("a"))
        left = self.engine.redo(self.sid, first["draft_id"])
        self.assertEqual((left["redos_used"], left["redos_left"]), (1, 0))
        self.assertEqual(self.saved_recordings(), [])  # the redone recording never touched the disk
        second = self.engine.draft(self.sid, SKIP, recording("b"))
        self.assertEqual(second["redos_left"], 0)
        self.engine.submit_draft(self.sid, second["draft_id"])
        turn = self.students()[0]
        self.assertEqual((turn["text"], turn["redos"]), (SKIP, 1))
        self.assertEqual(len(self.saved_recordings()), 1)
        self.assertIn("(answer, redone 1 time)", (self.engine.session_dir / f"{self.sid}.md").read_text(encoding="utf-8"))

    def test_limit_is_enforced_by_the_server(self):
        first = self.engine.draft(self.sid, "One", recording("a"))
        self.engine.redo(self.sid, first["draft_id"])
        second = self.engine.draft(self.sid, "Two", recording("b"))
        with self.assertRaisesRegex(ValueError, "No redos are left"):
            self.engine.redo(self.sid, second["draft_id"])
        self.engine.submit_draft(self.sid, second["draft_id"])  # the held answer can still be submitted
        self.assertEqual(self.students()[0]["text"], "Two")

    def test_last_recording_sent_straight_away_still_shows_the_redo(self):
        # with no redos left the page skips review and sends the recording as a normal answer
        first = self.engine.draft(self.sid, "Bad start", recording("a"))
        self.engine.redo(self.sid, first["draft_id"])
        self.engine.answer(self.sid, SKIP, recording("b"))
        turn = self.students()[0]
        self.assertEqual((turn["text"], turn["redos"]), (SKIP, 1))
        self.assertEqual(len(self.saved_recordings()), 1)

    def test_one_held_answer_at_a_time_and_stale_ids_are_refused(self):
        draft = self.engine.draft(self.sid, "One", recording("a"))
        with self.assertRaisesRegex(ValueError, "already recorded"):
            self.engine.draft(self.sid, "Sneaky second take", recording("b"))
        with self.assertRaisesRegex(ValueError, "no longer waiting"):
            self.engine.submit_draft(self.sid, "not-the-id")
        self.engine.submit_draft(self.sid, draft["draft_id"])
        self.engine.submit_draft(self.sid, draft["draft_id"])  # acknowledge a retry without submitting twice
        self.assertEqual(len(self.students()), 1)

    def test_each_question_has_its_own_redos_and_the_count_stays_with_its_answer(self):
        first = self.engine.draft(self.sid, "Q1 take one", recording("a"))
        self.engine.redo(self.sid, first["draft_id"])
        self.engine.submit_draft(self.sid, self.engine.draft(self.sid, SKIP, recording("b"))["draft_id"])  # on to question 2
        q2 = self.engine.draft(self.sid, "Q2", recording("c"))
        self.assertEqual(q2["redos_left"], 1)
        self.engine.submit_draft(self.sid, q2["draft_id"])
        answers = self.students()
        self.assertEqual(answers[0].get("redos"), 1)
        self.assertNotIn("redos", answers[1])

    def test_no_redos_when_the_professor_turns_them_off(self):
        self.engine.set_config({"redos_allowed": 0})
        with patch("interview.threading.Thread.start"):
            sid = self.engine.start(None, "", acceptance(), {**STUDENT, "jac_number": "111222333"})["session_id"]
        draft = self.engine.draft(sid, "Only take", recording("a"))
        self.assertEqual(draft["redos_left"], 0)
        with self.assertRaisesRegex(ValueError, "No redos are left"):
            self.engine.redo(sid, draft["draft_id"])

    def test_answer_time_running_out_during_review_submits_it_as_time_up(self):
        first = self.engine.draft(self.sid, "Take one", recording("a"))
        self.engine.redo(self.sid, first["draft_id"])
        second = self.engine.draft(self.sid, "Half an answer", recording("b"))
        state = self.engine.submit_draft(self.sid, second["draft_id"], timed_out=True)
        self.assertEqual(state["question_number"], 2)
        turn = self.students()[0]
        self.assertEqual((turn["kind"], turn["text"], turn["redos"]), ("time_up", "Half an answer", 1))

    def test_review_time_is_limited_on_the_server(self):
        draft = self.engine.draft(self.sid, "Looked something up", recording("a"))
        self.assertEqual(draft["review_seconds"], 30)
        held = self.engine.drafts[self.sid]["held_at"]
        with patch("interview.time.monotonic", return_value=held + 30 + 5 + 1):  # past the review time and grace
            with self.assertRaisesRegex(ValueError, "review time is over"):
                self.engine.redo(self.sid, draft["draft_id"])
        self.engine.submit_draft(self.sid, draft["draft_id"])  # it can still be submitted as it is
        self.assertEqual(self.students()[0]["text"], "Looked something up")
        self.assertNotIn("redos", self.students()[0])

    def test_redo_within_the_review_time_is_allowed(self):
        draft = self.engine.draft(self.sid, "Bad start", recording("a"))
        held = self.engine.drafts[self.sid]["held_at"]
        with patch("interview.time.monotonic", return_value=held + 29):
            self.assertEqual(self.engine.redo(self.sid, draft["draft_id"])["redos_left"], 0)

    def test_ending_the_session_drops_an_answer_under_review(self):
        draft = self.engine.draft(self.sid, "Never submitted", recording("a"))
        self.engine.end(self.sid)
        with self.assertRaisesRegex(ValueError, "no longer waiting"):
            self.engine.submit_draft(self.sid, draft["draft_id"])
        self.assertEqual(self.students(), [])
        self.assertEqual(self.saved_recordings(), [])


if __name__ == "__main__":
    unittest.main()


class EarlyEndTests(unittest.TestCase):
    """End exam from the screen: the goodbye says what happened. The bank's closing line ("that was the last
    question") is only for an exam that reached its last question; running out of time keeps its own line."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        decided = SimpleNamespace(label="answered", abstained=False, confidence=0.9, probabilities={"answered": 0.9},
                                  record=lambda: {"label": "answered", "confidence": 0.9})
        self.engine = InterviewEngine(self.root, Mock(choice=Mock(return_value=decided)), Mock(return_value="Can you give an example?"), Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})
        self.engine.set_config({"identity_check": "off", "questions": 3, "question_order": "in_order", "redos_allowed": 0,
                                "follow_up_policy": "none"})
        with patch("interview.threading.Thread.start"):
            self.sid = self.engine.start(None, "", acceptance(), {"first_name": "Ada", "last_name": "Sample", "jac_number": "001234567"})["session_id"]

    def last_avatar(self):
        return [t for t in self.engine.get(self.sid)["turns"] if t["speaker"] == "avatar"][-1]

    def closing_line(self):
        session = self.engine.get(self.sid)
        return self.engine.bank(session["bank"]["id"])["closing"]

    def test_ending_at_question_one_says_the_early_goodbye(self):
        import interview
        state = self.engine.end(self.sid)
        session = self.engine.get(self.sid)
        self.assertEqual((self.last_avatar()["kind"], self.last_avatar()["text"]), ("closing", interview.EARLY_END_LINE))
        self.assertNotEqual(interview.EARLY_END_LINE, self.closing_line())
        self.assertEqual(session["status"], "done")
        self.assertEqual(session["ended"]["reason"], "Ended from the screen.")
        self.assertEqual(state["ended_reason"], "Ended from the screen.")
        self.assertTrue(state["done"])
        self.assertTrue(state["utterance"].endswith(interview.EARLY_END_LINE))

    def test_the_early_goodbye_is_prepared_like_the_other_fixed_lines(self):
        import interview
        session = self.engine.get(self.sid)
        ready = interview.bank_sentences(self.engine.bank(session["bank"]["id"]))
        for sentence in interview.sentences(interview.EARLY_END_LINE):
            self.assertIn(sentence, ready)

    def test_an_exam_answered_to_the_last_question_keeps_the_bank_closing(self):
        state = None
        for _ in range(3):
            state = self.engine.answer(self.sid, SKIP)
        self.assertTrue(state["done"])
        self.assertEqual((self.last_avatar()["kind"], self.last_avatar()["text"]), ("closing", self.closing_line()))
        self.assertNotEqual(state["ended_reason"], "Ended from the screen.")

    def test_time_running_out_keeps_the_time_up_line(self):
        import interview
        with patch.object(self.engine, "_overdue", return_value=True):
            state = self.engine.end(self.sid)
        self.assertEqual(self.last_avatar()["text"], interview.TIME_UP_LINE)
        self.assertEqual(state["ended_reason"], "The time allowed ran out.")

    def test_an_active_exam_reports_no_end_reason(self):
        self.assertIsNone(self.engine.peek(self.sid)["ended_reason"])

    def test_asking_to_stop_out_loud_says_the_early_goodbye_too(self):
        """A student who says "I want to stop the exam now" at question one must not hear "that was the last question"."""
        import interview
        state = self.engine.answer(self.sid, "I want to stop the exam now")
        session = self.engine.get(self.sid)
        self.assertEqual((self.last_avatar()["kind"], self.last_avatar()["text"]), ("closing", interview.EARLY_END_LINE))
        self.assertEqual(session["ended"]["reason"], "The student asked to stop.")
        self.assertEqual(state["ended_reason"], "The student asked to stop.")
        self.assertTrue(state["done"])

    def test_an_exam_the_professor_ends_is_recorded_as_ended_by_the_professor(self):
        """End exam on the professor's Sessions or Live tab: the record and the student's end screen must not say
        the student ended it. The goodbye is the same neutral line; the bank's closing line would be untrue."""
        import interview
        state = self.engine.end(self.sid, by_professor=True)
        session = self.engine.get(self.sid)
        self.assertEqual((self.last_avatar()["kind"], self.last_avatar()["text"]), ("closing", interview.EARLY_END_LINE))
        self.assertEqual(session["status"], "done")
        self.assertEqual(session["ended"]["reason"], "Ended by the professor.")
        self.assertEqual(state["ended_reason"], "Ended by the professor.")
        self.assertEqual(self.engine.list_sessions()[0]["ended_reason"], "Ended by the professor.")
        again = self.engine.end(self.sid)                     # the student's own End afterwards changes nothing
        self.assertEqual(again["ended_reason"], "Ended by the professor.")
