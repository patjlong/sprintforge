"""When the router abstains on a long reply under the "when vague" policy, the exam moves on (sprint 4 package F3).

    py -3.12 controller/tests/test_routing_abstain.py

An abstaining router ("Noul": not confident) used to mean a follow-up whenever one was left. A reply of at least
interview.ABSTAIN_LONG_WORDS words is a real attempt, so under follow_up_policy "when_vague" it now routes as
answered (rule noul-length). A short reply, any other policy and a router error keep the old defaults. Replies
are invented.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase  # noqa: E402

from decision import Decision  # noqa: E402
from interview import ABSTAIN_LONG_WORDS, InterviewEngine  # noqa: E402

QUESTION = {"id": "q1", "text": "Why do widgets spin?"}


class Abstains:
    model = "stub-router"

    def choice(self, *args, **kwargs):
        return Decision(None, {"answered": 0.4, "partial": 0.35, "clarify": 0.25}, 0.4, 0.05, 0.9, 1.0, True, 0.0, 1, "stub")


class Fails:
    model = "stub-router"

    def choice(self, *args, **kwargs):
        raise ConnectionError("no model in this test")


def engine(decider) -> InterviewEngine:
    built = InterviewEngine.__new__(InterviewEngine)
    built.decider, built.priors, built.permutations = decider, {}, 1
    built.log = lambda kind, data: None
    return built


def session(policy: str) -> dict:
    return {"settings": {"follow_up_policy": policy, "max_follow_ups": 1}, "follow_ups_used": 0,
            "bank": {"id": "invented-bank"}}


def reply(words: int) -> str:
    return " ".join(["widgets"] * (words - 1) + ["spin."])


class AbstainLengthTests(SFTestCase):
    def test_the_threshold(self):
        self.assertEqual(ABSTAIN_LONG_WORDS, 40)

    def test_a_long_reply_moves_on_under_when_vague(self):
        label, rule, decision = engine(Abstains())._route(session("when_vague"), QUESTION, reply(45))
        self.assertEqual((label, rule), ("answered", "noul-length"))
        self.assertTrue(decision.abstained)
        label, rule, _ = engine(Abstains())._route(session("when_vague"), QUESTION, reply(ABSTAIN_LONG_WORDS))
        self.assertEqual((label, rule), ("answered", "noul-length"))

    def test_a_short_reply_still_gets_the_follow_up(self):
        label, rule, _ = engine(Abstains())._route(session("when_vague"), QUESTION, reply(10))
        self.assertEqual((label, rule), ("partial", "noul-default"))
        label, rule, _ = engine(Abstains())._route(session("when_vague"), QUESTION, reply(ABSTAIN_LONG_WORDS - 1))
        self.assertEqual((label, rule), ("partial", "noul-default"))

    def test_other_policies_are_unchanged(self):
        for policy in ("question_bank", "one_per_question"):
            with self.subTest(policy=policy):
                label, rule, _ = engine(Abstains())._route(session(policy), QUESTION, reply(45))
                self.assertEqual((label, rule), ("partial", "noul-default"))

    def test_a_router_error_keeps_its_default(self):
        label, rule, decision = engine(Fails())._route(session("when_vague"), QUESTION, reply(45))
        self.assertEqual((label, rule, decision), ("partial", "router-error-default", None))

    def test_no_follow_up_left_still_moves_on(self):
        used = {**session("when_vague"), "follow_ups_used": 1}
        label, rule, _ = engine(Abstains())._route(used, QUESTION, reply(10))
        self.assertEqual((label, rule), ("answered", "noul-default"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
