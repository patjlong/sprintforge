"""Hands-free answers: the exam setting answer_style, and redo by voice ("wait, sorry, can I redo that one?").
The examiner steps back one turn even after it moved on; the earlier answer is kept, marked withdrawn, and the
redo counts against the same per-question allowance as the Redo button."""
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from catalog import Catalog
from interview import HANDS_FREE_REDO_TIP, NO_REDO_LINE, NOTHING_TO_REDO_LINE, VOICE_REDO_LINE, InterviewEngine
from test_consent import acceptance

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}
SKIP = "I don't remember"  # a quick-rule reply: moves to the next question without a model call
REDO = "Wait, sorry, can I redo that one?"


class HandsFreeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        decided = SimpleNamespace(label="answered", abstained=False, confidence=0.9, probabilities={"answered": 0.9},
                                  record=lambda: {"label": "answered", "confidence": 0.9})
        self.engine = InterviewEngine(self.root, Mock(choice=Mock(return_value=decided)), Mock(return_value="Can you give an example?"), Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})

    def start(self, **config):
        self.engine.set_config({"identity_check": "off", "questions": 3, "question_order": "in_order", "redos_allowed": 1,
                                "follow_up_policy": "none", "answer_style": "hands_free", **config})
        with patch("interview.threading.Thread.start"):
            self.sid = self.engine.start(None, "", acceptance(), dict(STUDENT))["session_id"]

    def session(self):
        return self.engine.get(self.sid)

    def test_setting_defaults_to_hold_and_accepts_only_known_styles(self):
        self.assertEqual(self.engine.setup()["answer_style"], "hold")
        self.assertEqual(self.engine.set_config({"answer_style": "hands_free"})["answer_style"], "hands_free")
        self.assertEqual(self.engine.set_config({"answer_style": "telepathy"})["answer_style"], "hands_free")
        self.assertEqual(self.engine.setup()["answer_style"], "hands_free")

    def test_hold_exams_do_not_treat_redo_words_as_a_request(self):
        self.start(answer_style="hold")
        self.engine.answer(self.sid, SKIP)
        state = self.engine.answer(self.sid, REDO)
        self.assertNotIn(VOICE_REDO_LINE, state["utterance"])
        self.assertEqual([t["kind"] for t in self.session()["turns"] if t["speaker"] == "student"], ["answer", "answer"])

    def test_redo_after_the_examiner_moved_on_steps_back_one_question(self):
        self.start()
        question_one = self.session()["questions"][0]["text"]
        moved_on = self.engine.answer(self.sid, SKIP)
        self.assertEqual(moved_on["question_number"], 2)
        state = self.engine.answer(self.sid, REDO)
        self.assertEqual(state["question_number"], 1)
        self.assertEqual(state["utterance"], VOICE_REDO_LINE)
        turns = self.session()["turns"]
        old = next(t for t in turns if t["speaker"] == "student" and t["kind"] == "answer")
        self.assertEqual(old["text"], SKIP)
        self.assertEqual(old["withdrawn"]["how"], "voice_redo")  # kept for the professor, marked withdrawn
        undone = [t for t in turns if t.get("undone")]
        self.assertTrue(undone and all(t["speaker"] == "avatar" for t in undone))  # the move to question 2 is taken back
        self.assertEqual(self.session()["redos"][self.session()["questions"][0]["id"]], 1)
        # the new answer replaces it, records the redo, and the exam moves on again
        again = self.engine.answer(self.sid, "Agile delivers small working pieces and adapts to feedback.")
        self.assertEqual(again["question_number"], 2)
        answers = [t for t in self.session()["turns"] if t["speaker"] == "student" and t["kind"] == "answer"]
        self.assertEqual(answers[-1]["redos"], 1)
        self.assertNotIn("withdrawn", answers[-1])
        self.assertTrue(question_one)

    def test_no_redos_left_keeps_the_answer_and_asks_the_current_question_again(self):
        self.start(redos_allowed=0)
        self.engine.answer(self.sid, SKIP)
        question_two = self.session()["questions"][1]["text"]
        state = self.engine.answer(self.sid, REDO)
        self.assertEqual(state["question_number"], 2)
        self.assertTrue(state["utterance"].startswith(NO_REDO_LINE))
        self.assertIn(question_two, state["utterance"])
        again = self.engine.answer(self.sid, REDO)  # asking again is refused again, not "go ahead"
        self.assertTrue(again["utterance"].startswith(NO_REDO_LINE))
        self.assertFalse(any(t.get("withdrawn") for t in self.session()["turns"]))

    def test_one_redo_per_question_is_shared_and_counted(self):
        self.start(redos_allowed=1)
        self.engine.answer(self.sid, SKIP)
        self.engine.answer(self.sid, REDO)
        self.engine.answer(self.sid, SKIP)  # the new answer to question 1
        state = self.engine.answer(self.sid, REDO)  # no redos left for question 1
        self.assertTrue(state["utterance"].startswith(NO_REDO_LINE))
        self.assertEqual(state["question_number"], 2)

    def test_asking_before_answering_just_invites_the_answer(self):
        self.start()
        state = self.engine.answer(self.sid, "Can I start over?")
        self.assertEqual(state["utterance"], NOTHING_TO_REDO_LINE)
        self.assertEqual(state["question_number"], 1)
        self.assertFalse(any(t.get("withdrawn") or t.get("undone") for t in self.session()["turns"]))

    def test_every_student_turn_has_a_routing_decision_and_the_export_says_withdrawn(self):
        self.start()
        self.engine.answer(self.sid, SKIP)
        self.engine.answer(self.sid, REDO)
        self.engine.answer(self.sid, SKIP)
        session = self.session()
        students = [t for t in session["turns"] if t["speaker"] == "student"]
        self.assertEqual(len(session["decisions"]), len(students))  # the Sessions view pairs them by order
        self.assertEqual(session["decisions"][1]["label"], "redo")
        exported = self.engine.export_markdown(self.sid)
        self.assertIn("withdrawn: the student asked to answer again", exported)
        self.assertIn("taken back by a redo", exported)

    def test_redo_requests_are_recognized_but_answers_that_mention_redo_are_not(self):
        for text in ["wait sorry can I redo that one?", "Could I try that again?", "can I say that again", "Let me start over.",
                     "Redo.", "Sorry, scratch that", "May I have another try?", "I'd like to answer that again"]:
            self.assertTrue(InterviewEngine.asks_redo(text), text)
        for text in ["Can you say that again?", "Could you repeat the question?", "One more time please", "I don't know",
                     "The redo log records every change so the database can recover after a crash."]:
            self.assertFalse(InterviewEngine.asks_redo(text), text)

    def test_the_examiner_says_how_to_redo_at_the_start_of_a_hands_free_exam(self):
        self.start(redos_allowed=1)
        opening = [t["text"] for t in self.session()["turns"] if t["kind"] == "opening"]
        self.assertIn(f"{HANDS_FREE_REDO_TIP} You can do that once per question.", opening)

    def test_no_redo_tip_without_redos_or_in_hold_exams(self):
        self.start(redos_allowed=0)
        self.assertFalse(any(HANDS_FREE_REDO_TIP in t["text"] for t in self.session()["turns"]))
        self.start(answer_style="hold", redos_allowed=1)
        self.assertFalse(any(HANDS_FREE_REDO_TIP in t["text"] for t in self.session()["turns"]))

    def test_the_setting_is_fixed_when_the_exam_starts(self):
        self.start()
        self.engine.set_config({"answer_style": "hold"})
        self.engine.answer(self.sid, SKIP)
        self.assertEqual(self.engine.answer(self.sid, REDO)["utterance"], VOICE_REDO_LINE)


if __name__ == "__main__":
    unittest.main()


class InterviewPresetTests(HandsFreeTests):
    """The demo exam "Interview: hands-free, ..." (2026-11-11): its preset says hands-free, Save setup stores it,
    /interview/setup returns it and the session runs with it. So the server side was never the reason the student
    page showed the hold button; Setup did not fill the preset in when the exam was chosen (examPresets.js)."""

    def test_the_interview_preset_saved_from_setup_is_hands_free_end_to_end(self):
        _, exam = self.engine.catalog.find_exam("demo-exams", "interview")
        self.assertEqual(exam["preset"]["answer_style"], "hands_free")
        preset = {k: v for k, v in exam["preset"].items() if k not in ("avatar_id", "background_id")}  # not in this folder
        saved = self.engine.set_config({"course_id": "demo-exams", "exam_id": "interview", **preset})
        self.assertEqual((saved["answer_style"], saved["mode"]), ("hands_free", "interview"))
        self.assertEqual(self.engine.setup()["answer_style"], "hands_free")
        with patch("interview.threading.Thread.start"):
            sid = self.engine.start(None, "", acceptance(), dict(STUDENT))["session_id"]
        session = self.engine.get(sid)
        self.assertTrue(self.engine.hands_free(session))
        self.assertIn(HANDS_FREE_REDO_TIP, " ".join(t["text"] for t in session["turns"]))

    def test_choosing_the_exam_alone_saved_only_its_mode(self):
        """What happened on the class server: the exam and its mode were saved, the answer style stayed hold."""
        saved = self.engine.set_config({"course_id": "demo-exams", "exam_id": "interview", "mode": "interview"})
        self.assertEqual((saved["mode"], saved["answer_style"]), ("interview", "hold"))
