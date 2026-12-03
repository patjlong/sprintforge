"""End never closes a session while the gateway is still handling an upload for it (Codex council re-vote 3 BLOCKING
"end-discards", 2026-11-24).

    py -3.12 controller/tests/test_end_waits_for_upload.py

Codex's loopback ordering: the complete upload arrives, its transcription is held, End is sent, the transcription
is released. Before the fix the upload answered HTTP 200 with done: true and no student turn was saved, because End
had closed the session while the recording was in speech recognition and time_up then found it closed. Now every
close by request (End, the professor's End exam, the idle close and the exam-closed close of sweep) waits, bounded by
InterviewEngine.UPLOAD_WAIT_SECONDS, for that session's uploads in flight (InterviewEngine.uploading), so the upload
saves its turn first. Checked through the real gateway.Handler on a loopback port with a stub recognizer. Invented
data only.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gate_unheard as gate  # noqa: E402

import interview  # noqa: E402

QUIET = gate.QUIET


class EndWaitsForUploadTests(gate.Harness):
    def setUp(self) -> None:
        super().setUp()
        self.held, self.release = threading.Event(), threading.Event()

        def slow(data: bytes, retain: bool = False, speech_only: bool = False) -> dict:
            self.held.set()                 # the whole recording has arrived and is in speech recognition
            self.release.wait(20)
            return gate.recognized(QUIET)

        self.heard.side_effect = slow
        self.addCleanup(self.release.set)

    def end(self, sid: str, route: str = "/interview/end") -> tuple[int, dict]:
        return self.call(route, json.dumps({"session_id": sid}).encode())

    def held_upload(self, sid: str, state: dict, **fields) -> tuple[threading.Thread, dict]:
        replies: dict = {}
        fields = {"timed_out": 1, **fields}
        thread = threading.Thread(target=lambda: replies.update(upload=self.upload(
            sid, expected_turn=state["audio_turn"], submission_id="u-1", **fields)))
        thread.start()
        self.assertTrue(self.held.wait(10), "the upload reached speech recognition")
        return thread, replies

    def test_codex_ordering_the_upload_saves_its_turn_and_end_returns_after_it(self) -> None:
        for route in ("/interview/end", "/interview/professor_end"):
            with self.subTest(route=route):
                self.held.clear()
                self.release.clear()
                state = self.started()
                sid = state["session_id"]
                upload, replies = self.held_upload(sid, state, gate_unheard=1)
                ended: dict = {}
                end = threading.Thread(target=lambda: ended.update(reply=self.end(sid, route), at=time.monotonic()))
                end.start()
                time.sleep(0.3)
                self.assertTrue(end.is_alive(), "End waits while the upload is in speech recognition")
                released = time.monotonic()
                self.release.set()
                upload.join(10)
                end.join(10)
                self.assertEqual(replies["upload"][0], 200, replies)
                self.assertGreaterEqual(ended["at"], released, "End returned only after the upload was released")
                self.assertEqual(ended["reply"][0], 200, ended)
                self.assertTrue(ended["reply"][1]["done"])
                turns = self.student_turns(sid)
                self.assertEqual([(t["kind"], t["text"], t["submission_id"]) for t in turns], [("time_up", QUIET, "u-1")])
                self.assertEqual(self.fake.interview.get(sid)["status"], "done")
                self.assertEqual(self.fake.interview.uploads, {})

    def test_a_resend_after_end_is_answered_from_the_saved_turn(self) -> None:
        state = self.started()
        sid = state["session_id"]
        upload, _ = self.held_upload(sid, state)
        end = threading.Thread(target=lambda: self.end(sid))
        end.start()
        time.sleep(0.2)
        self.release.set()
        upload.join(10)
        end.join(10)
        calls = self.heard.call_count
        status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="u-1")
        self.assertEqual(status, 200, body)
        self.assertTrue(body.get("answer_replayed"), body)
        self.assertTrue(body.get("done"), body)
        self.assertEqual(self.heard.call_count, calls, "a replay runs no speech recognition")
        self.assertEqual(len(self.student_turns(sid)), 1, "saved once")

    def test_end_with_no_upload_in_flight_is_not_delayed(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.fake.interview.UPLOAD_WAIT_SECONDS = 30
        started = time.monotonic()
        status, body = self.end(sid)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["done"])
        self.assertLess(time.monotonic() - started, 2.0)

    def test_an_upload_for_another_session_does_not_delay_end(self) -> None:
        state = self.started()
        other = self.started()                       # a second invented student
        upload, _ = self.held_upload(state["session_id"], state)
        started = time.monotonic()
        status, body = self.end(other["session_id"])
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(status, 200, body)
        self.release.set()
        upload.join(10)

    def test_the_wait_is_bounded_then_end_closes_and_logs_it(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.fake.interview.UPLOAD_WAIT_SECONDS = 0.3
        upload, replies = self.held_upload(sid, state)
        started = time.monotonic()
        status, body = self.end(sid)
        waited = time.monotonic() - started
        self.assertEqual(status, 200, body)
        self.assertTrue(body["done"])
        self.assertGreaterEqual(waited, 0.25)
        self.assertLess(waited, 5.0)
        self.release.set()
        upload.join(10)
        _, lines = self.log_lines()
        gave_up = [line for line in lines if line["kind"] == "interview_close_upload_wait_expired"]
        self.assertEqual(len(gave_up), 1, lines)
        self.assertEqual(gave_up[0]["session"], sid)
        # past the bound the close went ahead, and the upload is then saved as a late answer, never answered 200 with
        # nothing saved (round-3 verifier minor)
        self.assertEqual(replies["upload"][0], 200, replies)
        self.assertTrue(replies["upload"][1].get("answer_saved_after_close"), replies)
        turns = self.student_turns(sid)
        self.assertEqual([(t["kind"], t["text"]) for t in turns], [("time_up", QUIET)])
        self.assertEqual(turns[0]["late"]["after_close"], "Ended from the screen.")
        self.assertIn("recording", turns[0])

    def test_sweep_does_not_close_a_session_with_an_upload_in_flight(self) -> None:
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview
        upload, replies = self.held_upload(sid, state)
        later = engine.clock() + timedelta(days=3)       # far past any idle limit
        engine.clock = lambda: later
        self.assertEqual(engine.sweep(), 0, "the upload in flight is activity")
        self.assertEqual(engine.get(sid)["status"], "active")
        self.release.set()
        upload.join(10)
        self.assertEqual(replies["upload"][0], 200, replies)
        self.assertEqual([t["text"] for t in self.student_turns(sid)], [QUIET])

    def test_a_review_draft_in_flight_does_not_delay_end(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.fake.interview.UPLOAD_WAIT_SECONDS = 30
        upload, replies = self.held_upload(sid, state, draft=1, timed_out=0)  # held for review
        started = time.monotonic()
        status, body = self.end(sid)
        self.assertLess(time.monotonic() - started, 2.0, "End discards a held draft, so it does not wait for one")
        self.assertEqual(status, 200, body)
        self.release.set()
        upload.join(10)
        self.assertEqual(self.student_turns(sid), [])


class LateUploadTests(gate.Harness):
    """Round-3 verifier MAJOR (2026-11-24): the edge buffers the whole recording before the gateway sees it, so on slow
    Wi-Fi End can reach the gateway first, find nothing in flight and close the session; the upload then arrived and
    was refused, and the page dropped it. Now an upload for the turn that was open at the close is saved as a late
    answer, and one that cannot be added is refused with code exam_closed (the page keeps the recording)."""

    def setUp(self) -> None:
        super().setUp()
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized(
            "" if speech_only else QUIET)

    def end(self, sid: str, route: str = "/interview/end") -> tuple[int, dict]:
        return self.call(route, json.dumps({"session_id": sid}).encode())

    def test_end_processed_first_then_the_complete_upload_is_saved_as_a_late_answer(self) -> None:
        for route in ("/interview/end", "/interview/professor_end"):
            with self.subTest(route=route):
                state = self.started()
                sid = state["session_id"]
                status, body = self.end(sid, route)
                self.assertEqual((status, body["done"]), (200, True), body)
                status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="late-1")
                self.assertEqual(status, 200, body)
                self.assertTrue(body.get("answer_saved_after_close"), body)
                self.assertTrue(body["done"])
                turns = self.student_turns(sid)
                self.assertEqual([(t["kind"], t["text"], t["submission_id"]) for t in turns],
                                 [("time_up", QUIET, "late-1")])
                self.assertIn("recording", turns[0])
                self.assertTrue(turns[0]["late"]["closed_at"])
                question = self.fake.interview.get(sid)["question_ids"][0]
                self.assertEqual(turns[0]["question_id"], question)
                status, again = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="late-1")
                self.assertEqual(status, 200, again)
                self.assertTrue(again.get("answer_replayed"), "a resend is answered from the saved late turn")
                self.assertEqual(len(self.student_turns(sid)), 1)

    def test_an_upload_after_a_repeat_closed_the_overdue_exam_is_saved_as_a_late_answer(self) -> None:
        """Round-5 verifier minor (2026-11-24): repeat() (also reached from reconnect) closed an overdue exam with
        _time_up without recording the open turn, so an upload already on its way was refused. It now records it."""
        state = self.started()
        sid = state["session_id"]
        with mock.patch.object(self.fake.interview, "_overdue", return_value=True):
            self.fake.interview.repeat(sid)
        self.assertEqual(self.fake.interview.get(sid)["status"], "done")
        status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="late-r")
        self.assertEqual(status, 200, body)
        self.assertTrue(body.get("answer_saved_after_close"), body)
        self.assertEqual([t["submission_id"] for t in self.student_turns(sid)], ["late-r"])

    def test_a_late_gate_unheard_upload_that_hears_nothing_is_kept_and_marked(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.end(sid)
        status, body = self.upload(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="late-2")
        self.assertEqual(status, 200, body)
        self.assertNotIn("nothing_heard", body, "a closed exam cannot hand the turn back")
        self.assertTrue(body.get("answer_saved_after_close"), body)
        turns = self.student_turns(sid)
        self.assertEqual([(t["kind"], t["text"], t.get("audio_check")) for t in turns],
                         [("answer", interview.LATE_NO_ANSWER, interview.NO_SPEECH_CHECK)])
        self.assertIn("recording", turns[0])

    def test_an_upload_that_cannot_be_added_is_refused_as_exam_closed_and_nothing_runs(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.end(sid)
        for fields in ({"expected_turn": state["audio_turn"] + 5, "submission_id": "x-1"},   # not the open turn
                       {"expected_turn": state["audio_turn"]},                                # no submission id
                       {"expected_turn": state["audio_turn"], "submission_id": "x-2", "draft": 1, "timed_out": 0}):
            with self.subTest(fields=fields):
                calls = self.heard.call_count
                status, body = self.upload(sid, **{"timed_out": 1, **fields})
                self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)
                self.assertEqual(self.heard.call_count, calls, "refused before speech recognition")
        self.assertEqual(self.student_turns(sid), [])
        _, lines = self.log_lines()
        self.assertTrue([line for line in lines if line["kind"] == "interview_upload_after_close"
                         and line.get("saved") is False], lines)

    def test_only_one_late_answer_and_only_within_the_grace_window(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.end(sid)
        status, _ = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="a")
        self.assertEqual(status, 200)
        status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="b")
        self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)
        other = self.started()
        osid = other["session_id"]
        self.end(osid)
        engine = self.fake.interview
        with engine.lock:
            session = engine.get(osid)
            session["ended"]["at"] = "2020-01-01T00:00:00+00:00"
            engine._save(session)
        status, body = self.upload(osid, timed_out=1, expected_turn=other["audio_turn"], submission_id="c")
        self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)
        self.assertEqual(self.student_turns(osid), [])

    def test_an_answer_saved_after_closes_on_passed_closes_instead_of_asking_the_next_question(self) -> None:
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized(QUIET)
        for timed_out in (1, 0):
            with self.subTest(timed_out=timed_out):
                state = self.started()
                sid = state["session_id"]
                engine = self.fake.interview
                with mock.patch.object(engine, "_closed", lambda config, at=None: True), \
                        mock.patch.object(engine, "_auto_close", lambda session, at=None: False):
                    status, body = self.upload(sid, timed_out=timed_out, expected_turn=state["audio_turn"],
                                               submission_id=f"c-{timed_out}")
                self.assertEqual(status, 200, body)
                self.assertTrue(body["done"], body)
                session = engine.get(sid)
                self.assertEqual(session["ended"]["reason"], interview.EXAM_CLOSED)
                self.assertEqual([t["text"] for t in self.student_turns(sid)], [QUIET])
                self.assertEqual(session["turns"][-1]["speaker"], "student", "no next question was asked")


class SweepBoundTests(unittest.TestCase):
    def test_an_upload_older_than_the_bound_no_longer_holds_a_session_open(self) -> None:
        engine = interview.InterviewEngine.__new__(interview.InterviewEngine)
        engine.lock = threading.RLock()
        engine.uploads, engine.upload_started = {}, {}
        engine.uploads_done = threading.Condition(engine.lock)
        with engine.uploading("s-1", "x"):
            self.assertTrue(engine._upload_running("s-1"))
            self.assertFalse(engine._upload_running("s-2"))
            engine.upload_started[("s-1", "x")] -= engine.UPLOAD_WAIT_SECONDS + 1
            self.assertFalse(engine._upload_running("s-1"), "a stuck upload holds the session at most the bound")
        self.assertEqual((engine.uploads, engine.upload_started), ({}, {}))


if __name__ == "__main__":
    unittest.main()
