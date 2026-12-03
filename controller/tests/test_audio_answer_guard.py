"""A spoken answer names its turn and carries a submission id, like a typed one (sprint 4 package G1).

    py -3.12 controller/tests/test_audio_answer_guard.py

POST /interview/answer_audio?session_id=...&expected_turn=N&submission_id=... (the page's audio_turn and an id of
its own, for timed-out and review uploads too). Checked through the real gateway.Handler on a loopback port with
stubbed speech recognition (test_turn_timing.FakeGateway): a recording for the current turn is answered; one for a
turn that is over gets 409 stale_turn without speech recognition, a saved recording or a new turn; the same
submission id twice answers once and replays the first result; both early replies read the unread recording
first; a page that sends neither field works as before; and the engine re-checks the turn under its lock at save
time. Invented data only.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_turn_timing as base  # noqa: E402

import gateway  # noqa: E402
import interview  # noqa: E402

AUDIO = b"RIFF" + bytes(200)


class AudioAnswerGuardTests(base.TurnTimingTests):
    def setUp(self) -> None:
        super().setUp()
        self.heard = mock.Mock(side_effect=base.FakeGateway.transcribe.__get__(self.fake))
        patch = mock.patch.object(self.fake, "transcribe", self.heard)
        patch.start()
        self.addCleanup(patch.stop)

    def upload(self, sid: str, **fields) -> tuple[int, dict]:
        query = "".join(f"&{key}={value}" for key, value in fields.items())
        return self.call(f"/interview/answer_audio?session_id={sid}{query}", AUDIO)

    def student_turns(self, sid: str) -> list[dict]:
        return [turn for turn in self.fake.interview.get(sid)["turns"] if turn["speaker"] == "student"]

    def recordings(self) -> list[Path]:
        folder = self.fake.interview.recording_dir
        return sorted(folder.glob("*.wav")) if folder.exists() else []

    def test_a_recording_for_the_current_turn_is_answered(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual(status, 200, body)
        turns = self.student_turns(sid)
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["submission_id"], "a-1")
        self.assertEqual(len(self.recordings()), 1)

    def test_a_recording_for_a_turn_that_is_over_is_refused_before_anything_runs(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.assertEqual(self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")[0], 200)
        calls, saved, turns = self.heard.call_count, self.recordings(), len(self.fake.interview.get(sid)["turns"])
        for fields in ({"expected_turn": state["audio_turn"], "submission_id": "a-2"},   # late, from the turn before
                       {"expected_turn": state["audio_turn"], "submission_id": "a-3", "timed_out": 1},
                       {"expected_turn": state["audio_turn"], "draft": 1},
                       {"expected_turn": "not-a-turn"}):
            with self.subTest(fields=fields):
                status, body = self.upload(sid, **fields)
                self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
                self.assertEqual(body["error"], interview.STALE_TURN)
        self.assertEqual(self.heard.call_count, calls, "speech recognition must not run for a stale recording")
        self.assertEqual(self.recordings(), saved, "no recording may be written for a stale turn")
        self.assertEqual(len(self.fake.interview.get(sid)["turns"]), turns, "the exam must not move")
        self.assertNotIn(sid, self.fake.interview.drafts)

    def test_the_same_submission_id_twice_answers_once(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, first = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual(status, 200, first)
        calls, saved = self.heard.call_count, self.recordings()
        status, again = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")   # the reply was lost
        self.assertEqual(status, 200, again)
        self.assertTrue(again["answer_replayed"])
        for key in ("audio_turn", "question_number", "utterance", "status"):
            self.assertEqual(again[key], first[key], key)
        self.assertEqual(again["transcript"], first["transcript"])
        self.assertEqual(len(self.student_turns(sid)), 1, "the retry must not become a second answer")
        self.assertEqual((self.heard.call_count, self.recordings()), (calls, saved))

    def test_a_page_that_sends_neither_field_works_as_before(self) -> None:
        sid = self.started()["session_id"]
        for _ in range(2):
            status, body = self.upload(sid)
            self.assertEqual(status, 200, body)
        self.assertEqual(len(self.student_turns(sid)), 2)
        status, body = self.upload(sid, draft=1)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["draft_id"])

    def test_the_turn_is_checked_again_when_the_answer_is_saved(self) -> None:
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview

        def typed_meanwhile(data: bytes, retain: bool = False) -> dict:
            # while this recording is transcribed, a typed answer for the same turn is saved first
            engine.answer(sid, "An invented typed answer.", expected_turn=state["audio_turn"])
            return base.FakeGateway.transcribe(self.fake, data, retain)

        self.heard.side_effect = typed_meanwhile
        status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        self.assertEqual([turn["text"] for turn in self.student_turns(sid)], ["An invented typed answer."])
        self.assertEqual(self.recordings(), [])

    def test_an_early_reply_reads_the_unread_recording_first(self) -> None:
        # The 409 stale_turn precheck and the 200 replay answer before the recording is read. The handler drains
        # it (up to the upload cap) first, so closing the socket cannot reset the connection under the reply.
        drained = []
        original = gateway.Handler.drain_unread_body

        def record(handler) -> int:
            drained.append(original(handler))
            return drained[-1]

        patch = mock.patch.object(gateway.Handler, "drain_unread_body", autospec=True, side_effect=record)
        patch.start()
        self.addCleanup(patch.stop)
        big = b"RIFF" + bytes(512 * 1024)
        state = self.started()
        sid = state["session_id"]
        turn = state["audio_turn"]
        status, first = self.call(f"/interview/answer_audio?session_id={sid}&expected_turn={turn}&submission_id=a-1", big)
        self.assertEqual(status, 200, first)
        self.assertEqual(drained, [], "a recording that was read needs no draining")
        status, again = self.call(f"/interview/answer_audio?session_id={sid}&expected_turn={turn}&submission_id=a-1", big)
        self.assertEqual(status, 200, again)
        self.assertTrue(again["answer_replayed"])
        status, stale = self.call(f"/interview/answer_audio?session_id={sid}&expected_turn={turn}&submission_id=a-2", big)
        self.assertEqual((status, stale.get("code")), (409, "stale_turn"), stale)
        self.assertEqual(drained, [len(big), len(big)])

    def test_the_query_string_is_read_like_the_typed_fields(self) -> None:
        guard = gateway.audio_guard
        self.assertEqual(guard({}), {"submission_id": None, "expected_turn": None})
        self.assertEqual(guard({"expected_turn": ["4"], "submission_id": ["x" * 80]}),
                         {"submission_id": "x" * 64, "expected_turn": 4})
        self.assertEqual(guard({"expected_turn": ["-1"]})["expected_turn"], "-1")      # refused as stale


class HeldDraftBindingTests(AudioAnswerGuardTests):
    """A recording held for review (draft=1) keeps the turn and submission id it was made for, and Submit or Redo
    is checked against them under the engine lock (Codex council finding 1, 2026-11-24). Invented data only."""

    def submit(self, sid: str, draft_id: str, **extra) -> tuple[int, dict]:
        return self.call("/interview/submit_draft", json.dumps({"session_id": sid, "draft_id": draft_id, **extra}).encode())

    def move_on(self, sid: str) -> dict:
        """Another request moves the exam to question 2: the answer time ran out with nothing typed."""
        status, body = self.call("/interview/answer", json.dumps({"session_id": sid, "text": "", "timed_out": True}).encode())
        self.assertEqual(status, 200, body)
        self.assertEqual(body["question_number"], 2)
        return body

    def test_codex_sequence_a_draft_for_question_one_is_never_saved_under_question_two(self) -> None:
        state = self.started()
        sid = state["session_id"]
        first_question = self.fake.interview.get(sid)["question_ids"][0]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)
        self.move_on(sid)                                   # question 2 is now being asked
        turns_before = len(self.fake.interview.get(sid)["turns"])
        status, body = self.submit(sid, held["draft_id"])
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        session = self.fake.interview.get(sid)
        self.assertEqual(len(session["turns"]), turns_before, "the old draft must not become an answer")
        self.assertFalse([t for t in session["turns"] if t.get("draft_id") == held["draft_id"]])
        answers = [t for t in self.student_turns(sid) if t.get("kind") != "time_up"]
        self.assertEqual(answers, [], "nothing may be saved under question 2")
        self.assertEqual([t["question_id"] for t in self.student_turns(sid)], [first_question])  # only the time-up turn
        self.assertEqual(self.recordings(), [], "the stale recording is never written")
        self.assertNotIn(sid, self.fake.interview.drafts, "a stale draft is dropped")

    def test_a_retried_draft_upload_with_the_same_submission_id_returns_the_same_draft(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)
        status, again = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")  # reply lost
        self.assertEqual(status, 200, again)
        self.assertEqual(again["draft_id"], held["draft_id"])
        self.assertEqual(again["redos_left"], held["redos_left"])
        status, other = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-2")
        self.assertEqual(status, 400, other)                # a different recording still waits for Submit or Redo
        status, body = self.submit(sid, held["draft_id"])
        self.assertEqual(status, 200, body)
        self.assertEqual([t.get("draft_id") for t in self.student_turns(sid)], [held["draft_id"]])

    def silence(self) -> None:
        """From here on speech recognition hears nothing (an invented empty transcription)."""
        self.heard.side_effect = lambda data, retain=False: {"text": " ", "words": [], "seconds": 0.0, "recording": None}

    def test_codex_draft_a_retry_gets_its_held_draft_back_before_speech_recognition_runs(self) -> None:
        """Codex council re-vote, BLOCKING (draft), 2026-11-24: the reply to draft d-1 is lost and the retry of the same
        upload transcribes as nothing. It used to answer nothing_heard, the page released the recording, and the held
        draft then refused every new recording. The retry now gets the held draft back before recognition runs."""
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)                 # this reply is "lost"
        calls = self.heard.call_count
        self.silence()
        status, again = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, again)
        self.assertNotIn("nothing_heard", again)
        self.assertEqual((again["draft_id"], again["redos_left"]), (held["draft_id"], held["redos_left"]))
        self.assertEqual(self.heard.call_count, calls, "the held draft is returned before speech recognition runs")
        self.assertEqual([t["outcome"] for t in self.timings()], ["draft", "replayed"])
        status, body = self.submit(sid, again["draft_id"])
        self.assertEqual(status, 200, body)
        self.assertEqual([t.get("draft_id") for t in self.student_turns(sid)], [held["draft_id"]])

    def test_nothing_heard_is_never_returned_while_a_draft_is_held_for_the_turn(self) -> None:
        """The first upload of d-1 is still being transcribed when its retry passes the precheck (no draft yet), and
        the first upload holds its draft while the retry is transcribed as nothing. The retry gets that draft; a
        different submission that hears nothing is refused like any second recording, never nothing_heard."""
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview

        def first_upload_lands_meanwhile(data: bytes, retain: bool = False) -> dict:
            engine.draft(sid, "An invented held answer.", None, state["audio_turn"], "d-1")
            return {"text": " ", "words": [], "seconds": 0.0, "recording": None}

        self.heard.side_effect = first_upload_lands_meanwhile
        status, body = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, body)
        self.assertNotIn("nothing_heard", body)
        self.assertEqual(body["draft_id"], engine.drafts[sid]["id"])
        self.assertEqual(self.timings()[-1]["outcome"], "replayed")
        self.silence()
        for fields in ({"draft": 1, "submission_id": "d-2"}, {"submission_id": "a-3"}, {}):
            with self.subTest(fields=fields):
                status, other = self.upload(sid, expected_turn=state["audio_turn"], **fields)
                self.assertEqual(status, 400, other)
                self.assertNotIn("nothing_heard", other)
        self.assertEqual(engine.drafts[sid]["id"], body["draft_id"], "the held draft is kept")

    def test_nothing_heard_still_hands_the_turn_back_when_no_draft_is_held(self) -> None:
        state = self.started()
        sid = state["session_id"]
        self.silence()
        for fields in ({"draft": 1, "submission_id": "d-1"}, {"submission_id": "a-1"}):
            with self.subTest(fields=fields):
                status, body = self.upload(sid, expected_turn=state["audio_turn"], **fields)
                self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
        self.assertNotIn(sid, self.fake.interview.drafts)

    def test_an_older_page_without_the_fields_is_bound_to_the_turn_it_reached(self) -> None:
        sid = self.started()["session_id"]
        status, held = self.upload(sid, draft=1)            # no expected_turn, no submission_id
        self.assertEqual(status, 200, held)
        self.move_on(sid)
        status, body = self.submit(sid, held["draft_id"])
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        self.assertFalse([t for t in self.student_turns(sid) if t.get("draft_id")])
        self.assertEqual(self.recordings(), [])

    def test_redo_of_a_draft_whose_turn_is_over_is_refused_as_stale(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)
        self.move_on(sid)
        status, body = self.call("/interview/redo", json.dumps({"session_id": sid, "draft_id": held["draft_id"]}).encode())
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        self.assertNotIn(sid, self.fake.interview.drafts)
        self.assertEqual(self.fake.interview.get(sid).get("redos", {}), {}, "a refused redo is not counted")

    def test_an_orphaned_draft_whose_turn_is_over_never_blocks_the_next_question(self) -> None:
        """Council repair round: the reply to draft d-1 is lost, so the page never learns its draft_id, and another
        request moves the exam on. The resend of d-1 is refused as stale, and the orphaned draft must not then refuse
        the next question's recording, a Repeat, or a reconnect (the page has no draft_id to submit or redo it)."""
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)                 # this reply is "lost"
        moved = self.move_on(sid)
        status, body = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        status, nxt = self.upload(sid, draft=1, expected_turn=moved["audio_turn"], submission_id="d-2")
        self.assertEqual(status, 200, nxt)
        self.assertNotEqual(nxt["draft_id"], held["draft_id"])
        status, body = self.submit(sid, nxt["draft_id"])
        self.assertEqual(status, 200, body)
        answered = [t for t in self.student_turns(sid) if t.get("draft_id")]
        self.assertEqual([t["draft_id"] for t in answered], [nxt["draft_id"]])

    def test_repeat_and_reconnect_drop_an_orphaned_draft_and_speak_again(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)
        self.move_on(sid)
        turns_before = len(self.fake.interview.get(sid)["turns"])
        status, body = self.call("/interview/repeat", json.dumps({"session_id": sid}).encode())
        self.assertEqual(status, 200, body)
        self.assertNotIn(sid, self.fake.interview.drafts, "the orphaned draft is dropped")
        turns = self.fake.interview.get(sid)["turns"]
        self.assertEqual(len(turns), turns_before + 1)
        self.assertEqual(turns[-1]["kind"], "repeat", "Repeat says the question again instead of returning silently")

        state = self.started()                              # the same through a reconnect
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-3")
        self.assertEqual(status, 200, held)
        self.move_on(sid)
        turns_before = len(self.fake.interview.get(sid)["turns"])
        status, body = self.call("/interview/reconnect", json.dumps({"session_id": sid, "backend_session": 1}).encode())
        self.assertEqual(status, 200, body)
        self.assertNotIn(sid, self.fake.interview.drafts)
        turns = self.fake.interview.get(sid)["turns"]
        self.assertEqual((len(turns), turns[-1]["kind"]), (turns_before + 1, "repeat"))

    def test_a_held_draft_for_the_current_turn_still_blocks_a_second_recording(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)
        status, body = self.call("/interview/repeat", json.dumps({"session_id": sid}).encode())
        self.assertEqual(status, 200, body)
        self.assertIn(sid, self.fake.interview.drafts, "a draft still under review is kept")

    def test_a_draft_for_the_current_turn_submits_and_a_lost_reply_replays(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, held = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, held)
        status, first = self.submit(sid, held["draft_id"])
        self.assertEqual(status, 200, first)
        status, again = self.submit(sid, held["draft_id"])  # the reply was lost; the page sends Submit again
        self.assertEqual(status, 200, again)
        self.assertTrue(again["draft_replayed"])
        self.assertEqual(len(self.student_turns(sid)), 1)
        self.assertEqual(len(self.recordings()), 1)


class LostReplyTests(AudioAnswerGuardTests):
    """A spoken answer whose reply is lost, before and after the engine saved it (Codex council finding 5). The page
    sends the same submission again (studentFlow.test.js); here the gateway's side. Invented data only."""

    def test_a_reply_lost_after_the_save_is_replayed_not_answered_twice(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, first = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual(status, 200, first)
        status, again = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual(status, 200, again)
        self.assertTrue(again["answer_replayed"])
        self.assertEqual(again["utterance"], first["utterance"])
        self.assertEqual(len(self.student_turns(sid)), 1)

    def test_a_save_that_fails_keeps_nothing_and_the_same_submission_is_saved_once_when_sent_again(self) -> None:
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview
        original = interview.InterviewEngine._save
        calls = []

        def fail_once(this, session):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("invented disk failure")
            return original(this, session)

        with mock.patch.object(interview.InterviewEngine, "_save", fail_once):
            status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
            self.assertEqual(status, 500, body)                 # the page keeps the recording (lostReply)
            self.assertEqual(self.student_turns(sid), [], "nothing was committed")
            status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual(status, 200, body)
        self.assertNotIn("answer_replayed", body)
        turns = self.student_turns(sid)
        self.assertEqual([t["submission_id"] for t in turns], ["a-1"])
        self.assertEqual(len(engine.get(sid)["turns"]), state["audio_turn"] + len(turns) + 1, "one answer, one next line")

    def test_known_limitation_playback_is_dispatched_before_the_answer_is_saved(self) -> None:
        """Pins down what Codex council finding 5 reports and this change does NOT fix: InterviewEngine._say sends the
        next line to the lip sync backend (speak) inside answer(), before _save. When the save fails, the student has
        already heard the next line, and the retry speaks it again. Reordering needs a server latency check first
        (save_ms is added before the first sentence on the backend transport). Flip this test when that lands."""
        state = self.started()
        sid = state["session_id"]
        order = []
        original_save = interview.InterviewEngine._save
        original_speak = self.fake.speak

        def speak(*args, **kwargs):
            order.append("speak")
            return original_speak(*args, **kwargs)

        def save(this, session):
            order.append("save")
            return original_save(this, session)

        with mock.patch.object(self.fake.interview, "speak", speak), mock.patch.object(interview.InterviewEngine, "_save", save):
            status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual(status, 200, body)
        self.assertEqual(order[0], "speak", order)
        self.assertLess(order.index("speak"), order.index("save"))


# the timing tests run once, in test_turn_timing
for _name in [name for name in vars(base.TurnTimingTests) if name.startswith("test_")]:
    setattr(AudioAnswerGuardTests, _name, None)
for _name in [name for name in vars(AudioAnswerGuardTests) if name.startswith("test_")]:
    setattr(HeldDraftBindingTests, _name, None)    # and the guard tests once, above
    setattr(LostReplyTests, _name, None)

if __name__ == "__main__":
    unittest.main(verbosity=2)
