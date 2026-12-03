"""A new exam is safe to run: its placeholder question ("Replace this with your first question.") is never asked,
never counted and never dealt as an index card, and a blank or hidden question is left out the same way."""
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import interview
import question_drafts
import question_rules
from catalog import Catalog
from interview import InterviewEngine
from test_consent import acceptance

STUDENT = {"first_name": "Ada", "last_name": "Sample", "jac_number": "001234567"}
REAL = "What does a sprint review show the product owner?"


class PlaceholderQuestionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        decided = SimpleNamespace(label="answered", abstained=False, confidence=0.9, probabilities={"answered": 0.9},
                                  record=lambda: {"label": "answered", "confidence": 0.9})
        self.catalog = Catalog(self.root, Mock())
        self.engine = InterviewEngine(self.root, Mock(choice=Mock(return_value=decided)), Mock(return_value="Can you give an example?"),
                                      Mock(), Mock(), Mock(), self.catalog, moves={"enabled": False})
        self.course_id = self.engine.get_config()["course_id"]
        exam = self.catalog.save_exam(self.course_id, {"title": "Invented new exam", "mode": "oral_exam"}, self.engine.new_bank)
        self.exam_id, self.bank_id = exam["id"], exam["bank_id"]
        self.engine.set_config({"course_id": self.course_id, "exam_id": self.exam_id, "identity_check": "off",
                                "questions": 5, "question_order": "in_order", "follow_up_policy": "none", "redos_allowed": 0})

    def set_questions(self, questions):
        bank = self.engine.bank(self.bank_id)
        self.engine.save_bank({**bank, "questions": questions})

    def start(self):
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), dict(STUDENT))

    def asked(self, session_id):
        session = self.engine.get(session_id)
        by_id = {q["id"]: q["text"] for q in self.engine.bank(self.bank_id)["questions"]}
        return [by_id[i] for i in session["question_ids"]]

    def test_one_placeholder_text_everywhere(self):
        self.assertEqual(question_rules.PLACEHOLDER_TEXT, question_drafts.PLACEHOLDER)
        self.assertEqual(self.engine.bank(self.bank_id)["questions"][0]["text"], question_rules.PLACEHOLDER_TEXT)

    def test_usable(self):
        self.assertTrue(question_rules.usable({"text": REAL}))
        for q in ({"text": question_rules.PLACEHOLDER_TEXT}, {"text": f"  {question_rules.PLACEHOLDER_TEXT} "}, {"text": ""},
                  {"text": "   "}, {}, {"text": REAL, "hidden": True}):
            self.assertFalse(question_rules.usable(q), q)

    def test_a_new_exam_counts_no_questions(self):
        self.assertEqual(self.catalog._bank_counts(self.bank_id), (1, 0))
        exam = next(e for c in self.catalog.courses() if c["id"] == self.course_id for e in c["exams"] if e["id"] == self.exam_id)
        self.assertEqual((exam["questions"], exam["visible_questions"]), (1, 0))
        self.assertEqual(self.engine.setup()["questions"], 0)

    def test_a_new_exam_cannot_be_started(self):
        with self.assertRaisesRegex(ValueError, "no visible questions"):
            self.start()
        self.assertEqual(list(self.engine.session_dir.glob("*.json")), [])

    def test_only_the_real_question_is_asked(self):
        self.set_questions([{"id": "q1", "topic": "", "text": question_rules.PLACEHOLDER_TEXT},
                            {"id": "q2", "topic": "Scrum", "text": REAL},
                            {"id": "q3", "topic": "Scrum", "text": "Hidden question about backlogs?", "hidden": True}])
        self.assertEqual(self.catalog._bank_counts(self.bank_id), (3, 1))
        self.assertEqual(self.engine.setup()["questions"], 1)
        state = self.start()
        self.assertEqual(state["question_total"], 1)
        self.assertEqual(self.asked(state["session_id"]), [REAL])
        self.assertIn(REAL, state["utterance"])
        self.assertNotIn(question_rules.PLACEHOLDER_TEXT, state["utterance"])

    def test_a_blank_question_on_disk_is_left_out(self):
        # save_bank may tidy a blank question away, so write the file the way an older or hand-edited bank could look
        import json
        path = self.engine.bank_dir / f"{self.bank_id}.json"
        bank = json.loads(path.read_text(encoding="utf-8"))
        bank["questions"] = [{"id": "q1", "topic": "", "text": question_rules.PLACEHOLDER_TEXT}, {"id": "q2", "topic": "", "text": "  "},
                             {"id": "q3", "topic": "Scrum", "text": REAL}]
        path.write_text(json.dumps(bank), encoding="utf-8")
        self.assertEqual(self.catalog._bank_counts(self.bank_id), (3, 1))
        state = self.start()
        self.assertEqual(self.asked(state["session_id"]), [REAL])

    def test_the_placeholder_is_not_prepared_as_speech(self):
        ready = interview.bank_sentences(self.engine.bank(self.bank_id))
        self.assertNotIn(question_rules.PLACEHOLDER_TEXT, ready)

    def test_the_index_cards_table_never_holds_the_placeholder(self):
        self.set_questions([{"id": "q1", "topic": "", "text": question_rules.PLACEHOLDER_TEXT},
                            {"id": "q2", "topic": "Scrum", "text": REAL},
                            {"id": "q3", "topic": "Scrum", "text": "What is a product backlog item?"}])
        self.engine.set_config({"mode": "index_cards", "questions": 2})
        setup = self.engine.setup()
        self.assertEqual((setup["board_size"], setup["questions"]), (2, 2))
        state = self.start()
        session = self.engine.get(state["session_id"])
        self.assertEqual(session["board"]["size"], 2)
        self.assertEqual(len(state["board"]["cards"]), 2)
        self.assertEqual(sorted(self.asked(state["session_id"])), sorted([REAL, "What is a product backlog item?"]))

    def test_a_question_list_upload_counts_only_questions_a_student_can_be_asked(self):
        """The count a question list upload reports uses the same rule as the count beside the exam (question_rules.usable):
        a blank question is not a visible question, a hidden one is not either."""
        import question_list
        bank = {"id": "invented", "questions": [{"id": "q1", "text": REAL}, {"id": "q2", "text": "   "},
                                                {"id": "q3", "text": "What is a product backlog item?", "hidden": True}]}
        result = question_list.import_into(bank, [{"text": REAL}], lambda saved: saved, "guide.txt")   # a duplicate: nothing added
        self.assertEqual((result["added"], result["duplicates"], result["visible"]), (0, 1, 1))
        result = question_list.import_into(bank, [{"text": "What is a sprint goal?"}], lambda saved: saved, "guide.txt")
        self.assertEqual((result["added"], result["visible"]), (1, 2))

    def test_the_bank_editor_still_lists_every_question(self):
        self.assertEqual([q["text"] for q in self.engine.bank(self.bank_id)["questions"]], [question_rules.PLACEHOLDER_TEXT])


if __name__ == "__main__":
    unittest.main()
