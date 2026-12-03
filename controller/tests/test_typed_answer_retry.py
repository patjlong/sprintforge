"""A typed answer retried after a lost HTTP reply (review finding 2, release 2026.11.10-6).

    py -3.12 controller/tests/test_typed_answer_retry.py

The page sends the turn the answer is for (expected_turn, the audio_turn it last saw) and a submission id.
A turn that is no longer current is refused with StaleTurn (HTTP 409, code stale_turn); the same submission id
twice replays the first result. A page that sends neither field behaves as before.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import FakeRoute, SFTestCase, make_root  # noqa: E402

import interview  # noqa: E402
import test_gateway_scoping as scoping  # noqa: E402
from test_consent import acceptance  # noqa: E402
from catalog import Catalog  # noqa: E402
from decision import DecisionModel  # noqa: E402


class TypedAnswerRetryTests(SFTestCase):
    def engine(self):
        root = make_root(self.tmp)
        quiet = lambda *a, **k: None  # noqa: E731
        return interview.InterviewEngine(root, DecisionModel(route=FakeRoute()), lambda system, user, tokens: "", quiet, quiet, quiet,
                                         Catalog(root, quiet), moves={"enabled": False}, governor=lambda: {"script_mode": True})

    def started(self):
        engine = self.engine()
        state = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))
        return engine, state

    def student_turns(self, engine, sid):
        return [t for t in engine.get(sid)["turns"] if t["speaker"] == "student"]

    def test_the_same_submission_id_replays_instead_of_answering_the_next_question(self):
        engine, state = self.started()
        sid = state["session_id"]
        first = engine.answer(sid, "It is a part that turns.", submission_id="s-1", expected_turn=state["audio_turn"])
        self.assertEqual(len(self.student_turns(engine, sid)), 1)
        # the reply was lost; the page sends the same typed answer again with the same id and the old turn
        replay = engine.answer(sid, "It is a part that turns.", submission_id="s-1", expected_turn=state["audio_turn"])
        self.assertEqual(len(self.student_turns(engine, sid)), 1, "the retry must not become a second answer")
        self.assertTrue(replay["answer_replayed"])
        for key in ("audio_turn", "question_number", "utterance", "status"):
            self.assertEqual(replay[key], first[key])

    def test_an_answer_for_a_turn_that_is_no_longer_current_is_refused(self):
        engine, state = self.started()
        sid = state["session_id"]
        engine.answer(sid, "It is a part that turns.", submission_id="s-1", expected_turn=state["audio_turn"])
        before = len(self.student_turns(engine, sid))
        with self.assertRaises(interview.StaleTurn):
            engine.answer(sid, "It is a part that turns.", submission_id="s-2", expected_turn=state["audio_turn"])
        self.assertEqual(len(self.student_turns(engine, sid)), before)

    def test_a_current_turn_and_a_page_without_the_fields_still_work(self):
        engine, state = self.started()
        sid = state["session_id"]
        now = engine.answer(sid, "It is a part that turns.", submission_id="s-1", expected_turn=state["audio_turn"])
        engine.answer(sid, "Because the motor turns them around.", submission_id="s-2", expected_turn=now["audio_turn"])
        engine.answer(sid, "An older page sends neither field.")
        self.assertGreaterEqual(len(self.student_turns(engine, sid)), 3)

    def test_the_replay_survives_a_finished_exam(self):
        engine, state = self.started()
        sid = state["session_id"]
        engine.answer(sid, "stop the exam", submission_id="s-9", expected_turn=state["audio_turn"])
        self.assertEqual(engine.get(sid)["status"], "done")
        replay = engine.answer(sid, "stop the exam", submission_id="s-9", expected_turn=state["audio_turn"])
        self.assertTrue(replay["done"])
        self.assertTrue(replay["answer_replayed"])


class TypedAnswerRouteTests(scoping.ScopingTests):
    """The gateway's /interview/answer route: 409 with a code for a stale turn, a replay for a repeated id."""
    box = False

    def test_route_refuses_a_stale_turn_and_replays_a_repeated_submission(self):
        engine = self.fake.interview
        state = engine.start(None, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))
        sid, turn = state["session_id"], state["audio_turn"]
        body = {"session_id": sid, "text": "It is a part that turns.", "submission_id": "s-1", "expected_turn": turn}
        status, first = self.call("POST", "/interview/answer", None, body)
        self.assertEqual(status, 200, first)
        status, replay = self.call("POST", "/interview/answer", None, body)
        self.assertEqual((status, replay.get("answer_replayed")), (200, True))
        status, refused = self.call("POST", "/interview/answer", None, {**body, "submission_id": "s-2"})
        self.assertEqual((status, refused.get("code")), (409, "stale_turn"), refused)
        status, older = self.call("POST", "/interview/answer", None, {"session_id": sid, "text": "An older page."})
        self.assertEqual(status, 200, older)


if __name__ == "__main__":
    unittest.main(verbosity=2)
