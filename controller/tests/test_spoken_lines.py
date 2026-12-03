"""The examiner never judges an answer out loud (sprint 4 package F2).

    py -3.12 controller/tests/test_spoken_lines.py

A model asked for one follow-up question sometimes opens with praise or a verdict ("Great answer! Can you ...?").
interview.strip_judgment drops such leading sentences, and _clean_question applies it to every model-written
follow-up and rephrasing before it keeps the text up to the first "?". A sentence that is itself a question is
never dropped. A professor's written follow-up and the bank's sentences are never stripped. The model outputs
below are invented.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase  # noqa: E402

from interview import FOLLOW_UP_FALLBACK, InterviewEngine, bank_sentences, strip_judgment  # noqa: E402

clean = InterviewEngine._clean_question


class StripJudgmentTests(SFTestCase):
    def test_leading_praise_is_dropped(self):
        self.assertEqual(strip_judgment("Great answer! Can you give an example?"), "Can you give an example?")
        self.assertEqual(strip_judgment("Good. Nice work. Why does the gear slip?"), "Why does the gear slip?")
        self.assertEqual(strip_judgment("Well done. How would you test it?"), "How would you test it?")
        self.assertEqual(strip_judgment("That's correct. What happens at higher load?"), "What happens at higher load?")

    def test_a_verdict_is_dropped_whichever_way_it_goes(self):
        self.assertEqual(strip_judgment("That is wrong. What does a primary key do?"), "What does a primary key do?")
        self.assertEqual(strip_judgment("Incorrect, but close. Which table holds the order?"), "Which table holds the order?")

    def test_praise_alone_leaves_nothing_and_the_fallback_is_asked(self):
        self.assertEqual(strip_judgment("Excellent! Perfect."), "")
        self.assertEqual(clean("Excellent! Perfect.", FOLLOW_UP_FALLBACK), FOLLOW_UP_FALLBACK)

    def test_a_question_that_uses_a_judging_word_stays(self):
        self.assertEqual(strip_judgment("Is that the right approach for a large table?"), "Is that the right approach for a large table?")
        self.assertEqual(clean("Is that the right approach for a large table?", FOLLOW_UP_FALLBACK),
                         "Is that the right approach for a large table?")

    def test_a_short_question_after_a_verdict_falls_back(self):
        self.assertEqual(strip_judgment("Correct. Why?"), "Why?")
        self.assertEqual(clean("Correct. Why?", FOLLOW_UP_FALLBACK), FOLLOW_UP_FALLBACK)   # under three words

    def test_empty_and_plain_text_pass_through(self):
        self.assertEqual(strip_judgment(""), "")
        self.assertEqual(strip_judgment(None), "")
        self.assertEqual(strip_judgment("Can you walk me through the join?"), "Can you walk me through the join?")
        self.assertEqual(strip_judgment("Tell me about the index. Why add it?"), "Tell me about the index. Why add it?")

    def test_only_leading_sentences_are_dropped(self):
        text = "Can you give an example? A good one would help."
        self.assertEqual(strip_judgment(text), text)
        self.assertEqual(clean(text, FOLLOW_UP_FALLBACK), "Can you give an example?")

    def test_the_clean_step_strips_before_cutting_at_the_question_mark(self):
        self.assertEqual(clean("Follow-up question: Nice explanation. Could you compare it with a hash index?", FOLLOW_UP_FALLBACK),
                         "Could you compare it with a hash index?")
        self.assertEqual(clean("Great answer! Can you give an example of normalization?", FOLLOW_UP_FALLBACK),
                         "Can you give an example of normalization?")
        # a rephrasing that opens with a verdict loses it too; the question text is the fallback
        self.assertEqual(clean("Right. What is one reason to split a table in two?", "What is normalization?"),
                         "What is one reason to split a table in two?")


class JudgmentInsideAQuestionTests(SFTestCase):
    """Codex council finding 4 (2026-11-24): a verdict joined to the question by a comma ("Correct, can you give an
    example?") and a question that itself judges the student's answer ("Can you explain why that answer was wrong?")
    passed through. The first loses its verdict; the second is replaced by the neutral fallback. A judging word used
    for something other than the student's answer stays. Model outputs below are invented."""

    JOINED = [
        ("Correct, can you give an example?", "Can you give an example?"),
        ("Right, so why does the gear slip?", "Why does the gear slip?"),
        ("Good point, but what happens when the table grows?", "What happens when the table grows?"),
        ("Exactly, and how would you test it?", "How would you test it?"),
        ("That's right, what would you add to the index?", "What would you add to the index?"),
        ("Not quite, can you explain the join again?", "Can you explain the join again?"),
        ("Yes, and which index would you add?", "Which index would you add?"),
        ("Great answer - can you give an example of normalization?", "Can you give an example of normalization?"),
        ("Nice explanation, could you compare it with a hash index?", "Could you compare it with a hash index?"),
        ("You're right; why would a cache help here?", "Why would a cache help here?"),
        ("Yes, exactly, what would the second table hold?", "What would the second table hold?"),
        ("Absolutely correct! So what would you change for a million rows?", "So what would you change for a million rows?"),
    ]
    JUDGING = [
        "Can you explain why that answer was wrong?",
        "Is your answer correct?",
        "Is your answer correct for a table with no key?",
        "Why do you think your answer is right?",
        "Do you see where your reasoning went wrong?",
        "Is that correct?",
        "Was that really right?",
        "What did you get wrong about normalization?",
        "Where did you go wrong in the second step?",
        "Can you correct your answer about the foreign key?",
        "Are you sure that is how a join works?",
        "What was wrong with your explanation of the index?",
        "Why was your explanation incorrect?",
        "Can you fix your mistake in the schema?",
        "You got the order wrong, so what comes first?",
        "Since you were wrong about the key, what should it be?",
        "How could you improve your answer about caching?",
    ]
    KEPT = [
        "Is that the right approach for a large table?",
        "Is that the right tool for this?",
        "What would be the right approach here?",
        "Which is the correct order of the steps?",
        "What makes a good primary key?",
        "Can you give a good example of a foreign key?",
        "What goes wrong when two writers update the same row?",
        "Why is it wrong to store passwords in plain text?",
        "Right now, how many tables would you need?",
        "Correctness matters here, so how would you test it?",
        "Exactly how would the index be used?",
        "Is that true for every table in the schema?",
        "What error does the database raise when the key repeats?",
        "Yes or no, is the key unique?",
        "How would you correct a deadlock once it happens?",
    ]

    def test_a_verdict_joined_to_the_question_is_dropped(self):
        for given, expected in self.JOINED:
            with self.subTest(given=given):
                self.assertEqual(clean(given, FOLLOW_UP_FALLBACK), expected)

    def test_an_em_dash_between_the_verdict_and_the_question_is_handled_too(self):
        dash = chr(0x2014)
        self.assertEqual(clean(f"Correct{dash}can you give an example?", FOLLOW_UP_FALLBACK), "Can you give an example?")
        self.assertEqual(clean(f"Great answer {dash} why does it work?", FOLLOW_UP_FALLBACK), "Why does it work?")

    def test_a_question_that_judges_the_answer_becomes_the_neutral_fallback(self):
        for given in self.JUDGING:
            with self.subTest(given=given):
                self.assertEqual(clean(given, FOLLOW_UP_FALLBACK), FOLLOW_UP_FALLBACK)

    def test_a_rephrasing_that_judges_falls_back_to_the_bank_question(self):
        self.assertEqual(clean("Is your answer correct?", "What is normalization?"), "What is normalization?")

    def test_judging_words_used_for_something_else_stay(self):
        for given in self.KEPT:
            with self.subTest(given=given):
                self.assertEqual(clean(given, FOLLOW_UP_FALLBACK), given)

    def test_professor_and_bank_text_is_never_checked(self):
        for given in self.JUDGING[:3] + [self.JOINED[0][0]]:
            with self.subTest(given=given):
                self.assertEqual(clean(given, FOLLOW_UP_FALLBACK, model_written=False), given)

    def test_a_generated_follow_up_that_judges_is_asked_as_the_fallback(self):
        built = InterviewEngine.__new__(InterviewEngine)
        built.generate = Mock(return_value="Can you explain why that answer was wrong?")
        generated = {"id": "q2", "text": "What is a backup?", "follow_up_mode": "generated", "probe_hints": ["tools"]}
        self.assertEqual(built._follow_up(generated, "An invented answer."), FOLLOW_UP_FALLBACK)
        built.generate = Mock(return_value="Correct, can you name one backup tool?")
        self.assertEqual(built._follow_up(generated, "An invented answer."), "Can you name one backup tool?")


class PraiseJoinedToAQuestionTests(SFTestCase):
    """Council repair round (2026-11-24): the first fix only knew verdict words right before punctuation, so common
    model praise joined to a question still went out unchanged ("That's a great point, how would it scale?", "Spot on!
    What would change ...?"). A model-written line now keeps only its question clause when the lead-in before it
    praises or grades, and a question that grades the answer ("Do you see the flaw in your reasoning?") falls back.
    Model outputs below are invented."""

    LEAD_IN = [
        ("That's a great point, how would it scale?", "How would it scale?"),
        ("That's a solid answer, how would it scale?", "How would it scale?"),
        ("Spot on! What would change with two writers?", "What would change with two writers?"),
        ("You're on the right track, how would it scale?", "How would it scale?"),
        ("That sounds right, how would it scale?", "How would it scale?"),
        ("Nice work on that, what about deletes?", "What about deletes?"),
        ("You nailed it, what about joins?", "What about joins?"),
        ("Almost there, what's missing from the join?", "What's missing from the join?"),
        ("Building on your correct point, how would it scale?", "How would it scale?"),
        ("Good point, so how would you handle it, and what about deletes?",
         "How would you handle it, and what about deletes?"),
        ("Thanks, that makes sense. Which index would you add?", "Which index would you add?"),
        ("Your explanation was clear, but how does it handle deletes?", "How does it handle deletes?"),
        ("Interesting, how would you shard it?", "How would you shard it?"),
    ]
    GRADING = [
        "Your answer is incomplete; what about foreign keys?",
        "Can you explain why that isn't quite right?",
        "Do you see the flaw in your reasoning?",
        "Would you like to reconsider your answer?",
        "What did you miss in the second step?",
        "Why is your answer incomplete?",
        "Where is the gap in your explanation?",
    ]
    KEPT = [
        "In a right join, how are the rows matched?",
        "For a good index, how would you pick the column?",
        "With almost a million rows, how would it scale?",
        "If the cache is close to full, what happens next?",
        "Tell me about the index. Why add it?",
        "What is a common misconception about indexes?",
        "How would you reconsider the schema for a million rows?",
        "In your answer you used a cache, how would you invalidate it?",
        "If you skipped the index, what would happen?",
        "Okay, how would you shard it?",
    ]

    def test_praise_before_the_question_clause_is_dropped(self):
        for given, expected in self.LEAD_IN:
            with self.subTest(given=given):
                self.assertEqual(clean(given, "FB"), expected)

    def test_a_question_that_grades_the_answer_becomes_the_fallback(self):
        for given in self.GRADING:
            with self.subTest(given=given):
                self.assertEqual(clean(given, "FB"), "FB")

    def test_a_neutral_lead_in_or_subject_wording_stays(self):
        for given in self.KEPT:
            with self.subTest(given=given):
                self.assertEqual(clean(given, "FB"), given)

    def test_professor_text_is_still_never_edited(self):
        for given, _ in self.LEAD_IN[:3]:
            with self.subTest(given=given):
                self.assertEqual(clean(given, "FB", model_written=False), given)
        self.assertEqual(clean(self.GRADING[2], "FB", model_written=False), self.GRADING[2])


class ProfessorTextIsNeverEditedTests(SFTestCase):
    """strip_judgment is for model-written lines only. A professor's written follow-up or a bank sentence that uses a
    JUDGMENT word ("correct") as content is spoken exactly as written, and so matches its pre-rendered clip."""
    WRITTEN = "Explain the correct order of the steps."
    QUESTION = {"id": "q1", "text": "What is the right way to back up a database?", "follow_up_mode": "written",
                "follow_up": WRITTEN}

    def engine(self):
        built = InterviewEngine.__new__(InterviewEngine)
        built.generate = Mock(return_value="Great answer! Can you name one backup tool?")
        return built

    def test_a_written_follow_up_is_spoken_unchanged(self):
        built = self.engine()
        self.assertEqual(strip_judgment(self.WRITTEN), "")  # what would happen if it were treated as model text
        self.assertEqual(built._follow_up(self.QUESTION, "An invented answer."), self.WRITTEN)
        built.generate.assert_not_called()

    def test_the_pre_rendered_sentences_keep_the_written_follow_up(self):
        bank = {"opening": "Hello.", "questions": [self.QUESTION]}
        lines = bank_sentences(bank)
        self.assertIn(self.WRITTEN, lines)
        self.assertIn(self.QUESTION["text"], lines)

    def test_a_generated_follow_up_still_loses_its_verdict(self):
        built = self.engine()
        generated = {"id": "q2", "text": "What is a backup?", "follow_up_mode": "generated", "probe_hints": ["tools"]}
        self.assertEqual(built._follow_up(generated, "An invented answer."), "Can you name one backup tool?")

    def test_script_mode_rephrasing_says_the_bank_question_as_written(self):
        built = self.engine()
        self.assertEqual(built._rephrase(self.QUESTION, live=False), "Sure. " + self.QUESTION["text"])
        built.generate.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
