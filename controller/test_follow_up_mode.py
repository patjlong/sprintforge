"""One reading of a question's follow-up fields (sprint 4 package G3).

    python -m unittest test_follow_up_mode      (from the controller folder)

interview.follow_up_kind decides "written", "generated" or "none" from follow_up_mode (or, in a bank saved before
that field, from the text and probe hints) and the exam's follow-up policy. _act, _follow_up, the bank's
pre-rendered sentences (bank_sentences) and the professor's attainment view all use it, so a question in
"generated" mode that still carries an old written text is asked as a generated follow-up (no clip lookup, never in
script mode), and its old text is not pre-rendered. Invented questions only.
"""
import unittest
from unittest.mock import Mock

from interview import FOLLOW_UP_FALLBACK, InterviewEngine, bank_sentences, follow_up_kind

LEGACY = {"text": "What is a widget?", "follow_up": "Which widget have you used?"}            # no follow_up_mode
STALE = {"text": "What is a widget?", "follow_up_mode": "generated", "follow_up": "Old written text, still saved?",
         "probe_hints": ["examples"]}
WRITTEN = {"text": "What is a widget?", "follow_up_mode": "written", "follow_up": "Which widget have you used?"}
NONE = {"text": "What is a widget?", "follow_up_mode": "none", "follow_up": "Dormant text?", "probe_hints": ["dormant"]}


def engine():
    built = InterviewEngine.__new__(InterviewEngine)
    built._next = Mock(return_value="next_question")
    built._say = Mock()
    built._filler = Mock(return_value=False)
    built.generate = Mock(return_value="Can you give one example of that?")
    return built


def session(policy="when_vague", script_mode=False):
    return {"settings": {"follow_up_policy": policy, "max_follow_ups": 1}, "follow_ups_used": 0,
            **({"script_mode": True} if script_mode else {})}


class FollowUpKindTests(unittest.TestCase):
    def test_the_resolver(self):
        cases = [(LEGACY, None, "written"), (WRITTEN, None, "written"), (STALE, None, "generated"),
                 (NONE, "when_vague", "generated"), (NONE, "question_bank", "none"), (WRITTEN, "none", "none"),
                 ({"text": "Q?", "follow_up_mode": "written"}, None, "generated"),           # written with no text
                 ({"text": "Q?", "follow_up_mode": "written"}, "question_bank", "none"),
                 ({"text": "Q?", "follow_up_mode": "generated", "probe_hints": [" "]}, "question_bank", "none"),
                 ({"text": "Q?", "probe_hints": ["examples"]}, "question_bank", "generated"),
                 ({"text": "Q?"}, "one_per_question", "generated"), ({"text": "Q?"}, "question_bank", "none")]
        for question, policy, expected in cases:
            with self.subTest(question=question, policy=policy):
                self.assertEqual(follow_up_kind(question, policy), expected)

    def test_a_legacy_bank_with_text_and_no_mode_speaks_its_written_follow_up_from_its_clip(self):
        built = engine()
        self.assertEqual(built._act(session(), LEGACY, "An answer.", "partial"), "follow_up")
        built.generate.assert_not_called()
        args, kwargs = built._say.call_args
        self.assertEqual(args[2], "Which widget have you used?")
        self.assertTrue(kwargs["clip"])

    def test_generated_mode_with_stale_text_asks_the_model_and_skips_the_clip_cache(self):
        built = engine()
        self.assertEqual(built._act(session(), STALE, "An answer.", "partial"), "follow_up")
        built.generate.assert_called_once()
        args, kwargs = built._say.call_args
        self.assertEqual(args[2], "Can you give one example of that?")
        self.assertFalse(kwargs["clip"])
        built._filler.assert_called_once()           # the "Okay." filler covers the model's writing time

    def test_written_mode_speaks_the_written_text(self):
        built = engine()
        self.assertEqual(built._act(session("question_bank"), WRITTEN, "An answer.", "answered"), "follow_up")
        built.generate.assert_not_called()
        self.assertEqual(built._say.call_args.args[2], "Which widget have you used?")
        self.assertEqual(built._follow_up(WRITTEN, "An answer."), "Which widget have you used?")

    def test_script_mode_never_calls_the_generator(self):
        for question in (STALE, NONE, {"text": "What is a widget?", "probe_hints": ["examples"]}):
            with self.subTest(question=question):
                built = engine()
                self.assertEqual(built._act(session(script_mode=True), question, "An answer.", "partial"), "next_question")
                built.generate.assert_not_called()
        built = engine()                              # a written follow-up is still asked in script mode
        self.assertEqual(built._act(session(script_mode=True), WRITTEN, "An answer.", "partial"), "follow_up")
        built.generate.assert_not_called()

    def test_only_written_follow_ups_are_pre_rendered(self):
        bank = {"opening": "Hi.", "closing": "Bye.", "questions": [
            {"id": "q1", **WRITTEN}, {"id": "q2", **STALE, "text": "Why do widgets spin?"},
            {"id": "q3", **NONE, "text": "How do you fix a widget?"}, {"id": "q4", **LEGACY, "text": "Where are widgets made?",
                                                                       "follow_up": "Who makes them?"}]}
        lines = bank_sentences(bank)
        self.assertIn("Which widget have you used?", lines)
        self.assertIn("Who makes them?", lines)
        self.assertNotIn("Old written text, still saved?", lines)
        self.assertNotIn("Dormant text?", lines)

    def test_the_attainment_view_reads_the_same_mode(self):
        for parent, written in ((WRITTEN, True), (STALE, False)):
            parent = {"id": "q1", **parent, "follow_up_strong_points": ["names one widget"]}
            record = {"questions": [parent], "turns": [
                {"speaker": "avatar", "kind": "follow_up", "text": "Asked.", "question_id": "q1"},
                {"speaker": "student", "kind": "answer", "text": "Invented.", "question_id": "q1"}]}
            shown = InterviewEngine.assessment_question(record, 1)
            self.assertEqual(shown["strong_points"], ["names one widget"] if written else [])

    def test_the_fallback_is_unchanged(self):
        self.assertEqual(InterviewEngine._clean_question("", FOLLOW_UP_FALLBACK), FOLLOW_UP_FALLBACK)


if __name__ == "__main__":
    unittest.main()
