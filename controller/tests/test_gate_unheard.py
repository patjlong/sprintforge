"""A hands-free recording the page's speech gate never heard (council runtime-answers MAJOR, 2026-11-24).

    py -3.12 controller/tests/test_gate_unheard.py

When the gate never heard the student, the page still sends the recording (at the time limit, or after I'm done),
because the gate misses quiet real speech (RMS 0.03 to 0.09). faster-whisper base.en with vad_filter=False returns
"You" for silence (laptop measurement, docs/handbook/known-issues.md KI-43), and that used to be saved as the answer.
The page now marks such an upload gate_unheard=1, and only for those uploads the gateway asks speech recognition to
drop what is not speech (asr_engines.py speech_only). Checked through the real gateway.Handler on a loopback port
with a stub recognizer that makes up "You" unless asked to filter. Also: the engines' handling of speech_only, and
the stranded-draft race (nothing_heard for a submission id whose first upload is still being transcribed answers
a retryable error, so the page keeps the recording). Invented data only.
"""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_audio_answer_guard as guard_tests  # noqa: E402

import asr_engines  # noqa: E402
import interview  # noqa: E402

MADE_UP = "You"                         # what faster-whisper base.en returned for digital silence on the laptop
QUIET = "An invented quiet answer about widget gears"
NO_ANSWER = "(No answer before the time limit.)"


def recognized(text: str) -> dict:
    return {"text": text, "words": [], "model_id": "stub", "rtf": 0.01, "audio_seconds": 1.0, "seconds": 0.01,
            "recording": {"wav": b"RIFF" + bytes(40), "duration": 1.0, "waveform": [0.1, 0.2]}}


class Harness(guard_tests.AudioAnswerGuardTests):
    """The loopback gateway and helpers of test_audio_answer_guard, without running its tests again here."""


for _name in [name for name in dir(Harness) if name.startswith("test_")]:
    setattr(Harness, _name, None)   # not callable: the loader skips it


class GateUnheardTests(Harness):
    def setUp(self) -> None:
        super().setUp()
        self.filters: list[bool] = []

        def silence(data: bytes, retain: bool = False, speech_only: bool = False) -> dict:
            self.filters.append(speech_only)
            return recognized("" if speech_only else MADE_UP)

        self.heard.side_effect = silence

    def test_silence_at_the_time_limit_saves_no_answer(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, timed_out=1, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="t-1")
        self.assertEqual(status, 200, body)
        self.assertEqual(self.filters, [True])
        turns = self.student_turns(sid)
        self.assertEqual([(t["kind"], t["text"]) for t in turns], [("time_up", NO_ANSWER)])
        self.assertNotIn(MADE_UP, body["transcript"] or "")
        self.assertEqual(body["question_number"], 2, "the exam moves on as after any time out")

    def test_silence_after_im_done_answers_nothing_heard(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
        self.assertEqual(self.filters, [True])
        self.assertEqual(self.student_turns(sid), [])

    def test_quiet_real_speech_the_gate_missed_is_still_saved(self) -> None:
        self.heard.side_effect = lambda data, retain=False, speech_only=False: recognized(QUIET)
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, timed_out=1, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="t-1")
        self.assertEqual(status, 200, body)
        self.assertEqual([t["text"] for t in self.student_turns(sid)], [QUIET])
        status, body = self.upload(sid, gate_unheard=1, expected_turn=body["audio_turn"], submission_id="t-2")
        self.assertEqual(status, 200, body)
        self.assertNotIn("nothing_heard", body)
        self.assertEqual([t["text"] for t in self.student_turns(sid)], [QUIET, QUIET])

    def test_an_upload_the_gate_heard_is_transcribed_as_before(self) -> None:
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="t-1")
        self.assertEqual(status, 200, body)
        self.assertEqual(self.filters, [False], "no filter unless the page says the gate heard nothing")
        for value in ("0", ""):
            with self.subTest(gate_unheard=value):
                self.filters.clear()
                status, body = self.upload(sid, gate_unheard=value, expected_turn=body["audio_turn"],
                                           submission_id=f"t-{value or 'empty'}")
                self.assertEqual(status, 200, body)
                self.assertEqual(self.filters, [False])


class InFlightTests(Harness):
    """Council runtime-answers minor (2026-11-24): the first upload A of a held-for-review submission loses its reply
    while it is still in speech recognition; a resend of the same submission that hears nothing used to get
    nothing_heard, the page released the recording, and A's draft then held the turn. It now gets a retryable error."""

    def test_nothing_heard_for_a_submission_still_in_flight_is_retryable(self) -> None:
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview
        first_running, release = threading.Event(), threading.Event()
        calls = {"n": 0}

        def asr(data: bytes, retain: bool = False, speech_only: bool = False) -> dict:
            calls["n"] += 1
            if calls["n"] == 1:              # upload A: slow, then it hears the answer
                first_running.set()
                release.wait(10)
                return recognized(QUIET)
            return recognized("")             # the resends hear nothing

        self.heard.side_effect = asr
        replies: dict = {}
        first = threading.Thread(target=lambda: replies.update(a=self.upload(
            sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")))
        first.start()
        try:
            self.assertTrue(first_running.wait(10))
            status, body = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        finally:
            release.set()
            first.join(10)
        self.assertEqual((status, body.get("code")), (500, "still_processing"), body)
        self.assertNotIn("nothing_heard", body)
        self.assertEqual(body["error"], interview.STILL_PROCESSING)
        self.assertEqual(replies["a"][0], 200, replies)
        held = engine.drafts[sid]
        status, again = self.upload(sid, draft=1, expected_turn=state["audio_turn"], submission_id="d-1")
        self.assertEqual(status, 200, again)
        self.assertEqual(again["draft_id"], held["id"], "the kept recording, sent again, gets the held draft")
        self.assertEqual(engine.uploads, {}, "nothing stays marked in flight")

    def test_nothing_heard_with_nothing_else_in_flight_still_hands_the_turn_back(self) -> None:
        self.heard.side_effect = lambda data, retain=False, speech_only=False: recognized("")
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="a-1")
        self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
        self.assertEqual(self.fake.interview.uploads, {})


class ExamExpiryTests(Harness):
    """Codex council re-vote 2 BLOCKING (exam expiry, 2026-11-24). When the whole exam's time runs out mid-recording,
    the page (StudentView.vue examTimeUp) now sends the recording as a timed-out answer before End, and sends End only
    after a bounded wait. This pins the gateway side the page relies on, which this fix did not change: an upload that
    arrives after the deadline while the session is still open is saved for its own question and closes the exam, and
    one that arrives after End is saved late for the question that was open at the close, never under a different one."""

    def setUp(self) -> None:
        super().setUp()
        self.heard.side_effect = lambda data, retain=False, speech_only=False: recognized(QUIET)

    def overdue(self, sid: str) -> None:
        engine = self.fake.interview
        with engine.lock:
            session = engine._load(sid)
            session["deadline"] = "2000-01-01T00:00:00+00:00"   # invented: long past
            engine._save(session)

    def test_an_upload_just_after_the_deadline_is_saved_for_its_question_and_closes_the_exam(self) -> None:
        for gate_unheard in (1, 0):
            with self.subTest(gate_unheard=gate_unheard):
                state = self.started()
                sid = state["session_id"]
                first_question = self.fake.interview.get(sid)["question_ids"][0]
                self.overdue(sid)
                status, body = self.upload(sid, timed_out=1, gate_unheard=gate_unheard,
                                           expected_turn=state["audio_turn"], submission_id=f"x-{gate_unheard}")
                self.assertEqual(status, 200, body)
                turns = self.student_turns(sid)
                self.assertEqual([(t["kind"], t["text"], t["question_id"]) for t in turns],
                                 [("time_up", QUIET, first_question)])
                self.assertTrue(body.get("done"), body)
                self.assertEqual(self.fake.interview.get(sid)["status"], "done")
                self.assertEqual(self.fake.interview.end(sid)["done"], True, "End afterwards changes nothing")
                self.assertEqual(len(self.student_turns(sid)), 1)

    def test_an_upload_that_arrives_after_end_is_saved_late_for_its_own_question_only(self) -> None:
        # the edge buffers the whole recording, so End can arrive first (round-3 verifier MAJOR): the upload for the
        # turn that was open at the close is saved, marked late, under that question; any other turn is refused
        state = self.started()
        sid = state["session_id"]
        first_question = self.fake.interview.get(sid)["question_ids"][0]
        self.overdue(sid)
        self.fake.interview.end(sid)
        status, body = self.upload(sid, timed_out=1, gate_unheard=1, expected_turn=state["audio_turn"] + 1,
                                   submission_id="other")
        self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)
        status, body = self.upload(sid, timed_out=1, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="late")
        self.assertEqual(status, 200, body)
        turns = self.student_turns(sid)
        self.assertEqual([(t["kind"], t["text"], t["question_id"]) for t in turns], [("time_up", QUIET, first_question)])
        self.assertEqual(turns[0]["late"]["after_close"], "The time allowed ran out.")


class Segment(SimpleNamespace):
    pass


class EngineOptionTests(unittest.TestCase):
    """Every engine in asr_engines.py takes speech_only; faster-whisper filters only when asked. No model needed."""

    def setUp(self) -> None:
        try:
            import numpy as np
        except ImportError:  # pragma: no cover - the laptop and CI test Pythons have numpy
            self.skipTest("numpy is not installed")
        self.samples = np.zeros(16000, dtype=np.float32)

    def whisper(self, segments: list[Segment]) -> tuple[asr_engines.FasterWhisperEngine, list[dict]]:
        engine = asr_engines.FasterWhisperEngine({"model": "base.en"}, word_timestamps=False)
        seen: list[dict] = []

        def transcribe(samples, **kwargs):
            seen.append(kwargs)
            return iter(segments), None

        engine.model = SimpleNamespace(transcribe=transcribe)
        return engine, seen

    def test_faster_whisper_decodes_as_before_unless_speech_only(self) -> None:
        made_up = [Segment(text=" You", no_speech_prob=0.94, avg_logprob=-0.5, words=None)]
        engine, seen = self.whisper(made_up)
        self.assertEqual(engine.transcribe(self.samples)["text"], "You")
        self.assertIs(seen[-1]["vad_filter"], False)
        engine, seen = self.whisper(made_up)
        self.assertEqual(engine.transcribe(self.samples, speech_only=True)["text"], "")
        self.assertIs(seen[-1]["vad_filter"], True)

    def test_speech_only_keeps_segments_whisper_calls_speech(self) -> None:
        segments = [Segment(text=" Yes.", no_speech_prob=0.18, avg_logprob=-0.8, words=None),
                    Segment(text=" You", no_speech_prob=0.61, avg_logprob=-0.5, words=None),
                    Segment(text=" It turns slowly.", no_speech_prob=None, avg_logprob=None, words=None)]
        engine, _ = self.whisper(segments)
        self.assertEqual(engine.transcribe(self.samples, speech_only=True)["text"], "Yes. It turns slowly.")

    def test_parakeet_takes_the_option_and_ignores_it(self) -> None:
        engine = asr_engines.ParakeetEngine({}, Path("."))
        segment = SimpleNamespace(text="An invented answer", start=0.0, end=1.0, tokens=[], timestamps=[], logprobs=[])
        engine.model = SimpleNamespace(recognize=lambda samples, sample_rate: [segment])
        for speech_only in (False, True):
            self.assertEqual(engine.transcribe(self.samples, speech_only=speech_only)["text"], "An invented answer")


class GatewayPassesTheOptionTests(unittest.TestCase):
    def test_gateway_transcribe_asks_the_engine_only_when_flagged(self) -> None:
        import gateway
        seen: list[dict] = []
        fake = SimpleNamespace(load_asr=lambda: None, session=SimpleNamespace(event=lambda *a: None),
                               asr_engine=SimpleNamespace(transcribe=lambda audio, **kw: seen.append(kw) or recognized("")))
        gateway.Gateway.transcribe(fake, b"RIFF")
        gateway.Gateway.transcribe(fake, b"RIFF", speech_only=True)
        self.assertEqual(seen, [{}, {"speech_only": True}])


if __name__ == "__main__":
    unittest.main()
