"""Quiet real speech the speech-only filter drops is never lost (Codex council re-vote 3 BLOCKING "quiet-speech",
2026-11-24).

    py -3.12 controller/tests/test_quiet_speech.py

Codex: a synthesized sentence at RMS 0.0001 was transcribed by unfiltered Whisper but came back empty with speech_only
(Silero VAD plus the no_speech_prob drop). Two parts, both without a model:

- FasterWhisperEngine.transcribe with speech_only raises a quiet clip's level (vad_level, gain capped, never on
  digital silence, never quieter) before the VAD; without speech_only the samples go to the model untouched.
- The safety net: a gate_unheard upload that still comes back empty is kept for the professor. At the time limit the
  turn is saved as "(No answer before the time limit.)" with its recording and audio_check set; after I'm done the
  recording is retained beside the turns with the same mark and the turn is handed back (nothing_heard).

The stub recognizers: the silence fixture and a quiet-speech fixture (what Codex measured: words without the filter,
"" with it). Checked through the real gateway.Handler on a loopback port. Invented data only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gate_unheard as gate  # noqa: E402

import asr_engines  # noqa: E402
import interview  # noqa: E402
from recordings import path_for  # noqa: E402

NO_ANSWER = gate.NO_ANSWER
QUIET_WORDS = "An invented quiet answer about pulley ratios"


def quiet_speech(data: bytes, retain: bool = False, speech_only: bool = False) -> dict:
    """The quiet-speech fixture: the words are there, but the speech-only filter drops them."""
    return gate.recognized("" if speech_only else QUIET_WORDS)


def silence(data: bytes, retain: bool = False, speech_only: bool = False) -> dict:
    """The silence fixture: Whisper makes up "You" unless asked to filter."""
    return gate.recognized("" if speech_only else gate.MADE_UP)


FIXTURES = {"quiet speech": quiet_speech, "silence": silence}


class SafetyNetTests(gate.Harness):
    def test_timed_out_empty_upload_is_saved_with_its_recording_and_marked_for_review(self) -> None:
        for name, fixture in FIXTURES.items():
            with self.subTest(fixture=name):
                self.heard.side_effect = fixture
                state = self.started()
                sid = state["session_id"]
                status, body = self.upload(sid, timed_out=1, gate_unheard=1, expected_turn=state["audio_turn"],
                                           submission_id=f"t-{len(name)}")
                self.assertEqual(status, 200, body)
                turns = self.student_turns(sid)
                self.assertEqual([(t["kind"], t["text"]) for t in turns], [("time_up", NO_ANSWER)])
                self.assertEqual(turns[0]["audio_check"], interview.NO_SPEECH_CHECK)
                self.assertTrue(path_for(self.fake.interview.recording_dir, sid, turns[0]["recording"]["id"]).is_file())

    def test_im_done_empty_upload_keeps_the_recording_marked_and_hands_the_turn_back(self) -> None:
        for name, fixture in FIXTURES.items():
            with self.subTest(fixture=name):
                self.heard.side_effect = fixture
                state = self.started()
                sid = state["session_id"]
                status, body = self.upload(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="d-1")
                self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
                self.assertEqual(body["audio_turn"], state["audio_turn"], "the turn is handed back unchanged")
                self.assertEqual(self.student_turns(sid), [])
                session = self.fake.interview.get(sid)
                kept = session["unheard"]
                self.assertEqual(len(kept), 1)
                self.assertEqual(kept[0]["audio_check"], interview.NO_SPEECH_CHECK)
                self.assertEqual(kept[0]["question_id"], session["question_ids"][0])
                self.assertEqual(kept[0]["submission_id"], "d-1")
                audio = self.fake.interview.recording(sid, kept[0]["recording"]["id"])
                self.assertTrue(audio.startswith(b"RIFF"), "the professor can play it")
                # the same submission sent again is kept once
                status, body = self.upload(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="d-1")
                self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
                self.assertEqual(len(self.fake.interview.get(sid)["unheard"]), 1)
                # and the student can still answer the same question
                self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized(QUIET_WORDS)
                status, body = self.upload(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="d-2")
                self.assertEqual(status, 200, body)
                self.assertEqual([t["text"] for t in self.student_turns(sid)], [QUIET_WORDS])

    def test_an_upload_the_gate_heard_that_is_empty_is_not_retained(self) -> None:
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized("")
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="h-1")
        self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
        self.assertNotIn("unheard", self.fake.interview.get(sid))
        status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="h-2")
        self.assertEqual(status, 200, body)
        self.assertNotIn("audio_check", self.student_turns(sid)[0])

    def test_deleting_the_session_removes_a_retained_recording(self) -> None:
        self.heard.side_effect = quiet_speech
        state = self.started()
        sid = state["session_id"]
        self.upload(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="d-1")
        kept = self.fake.interview.get(sid)["unheard"][0]
        wav = path_for(self.fake.interview.recording_dir, sid, kept["recording"]["id"])
        self.assertTrue(wav.is_file())
        self.fake.interview.delete_session(sid)
        self.assertFalse(wav.exists())

    def test_the_markdown_export_names_the_check(self) -> None:
        self.heard.side_effect = quiet_speech
        state = self.started()
        sid = state["session_id"]
        _, after = self.upload(sid, timed_out=1, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="t-1")
        status, body = self.upload(sid, gate_unheard=1, expected_turn=after["audio_turn"], submission_id="d-1")
        self.assertEqual(body.get("nothing_heard"), True, body)
        text = self.fake.interview.export_markdown(sid)
        self.assertEqual(text.count(interview.NO_SPEECH_CHECK), 2, text)


class VadLevelTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            import numpy as np
        except ImportError:  # pragma: no cover - the laptop and CI test Pythons have numpy
            self.skipTest("numpy is not installed")
        self.np = np

    def tone(self, rms: float, seconds: float = 1.0):
        np = self.np
        t = np.arange(int(16000 * seconds)) / 16000
        return (np.sin(2 * np.pi * 220 * t) * rms * np.sqrt(2)).astype(np.float32)

    def engine(self):
        engine = asr_engines.FasterWhisperEngine({"model": "base.en"}, word_timestamps=False)
        seen: list = []

        def transcribe(samples, **kwargs):
            seen.append((samples, kwargs))
            return iter([]), None

        engine.model = SimpleNamespace(transcribe=transcribe)
        return engine, seen

    def test_speech_only_raises_quiet_audio_before_the_vad(self) -> None:
        np = self.np
        quiet = self.tone(1e-3)            # within the gain cap: raised to VAD_LEVEL exactly
        engine, seen = self.engine()
        engine.transcribe(quiet, speech_only=True)
        samples, kwargs = seen[-1]
        self.assertIs(kwargs["vad_filter"], True)
        self.assertAlmostEqual(float(np.percentile(np.abs(samples), 99.9)), asr_engines.VAD_LEVEL, delta=0.02)
        self.assertEqual(float(np.max(np.abs(quiet))), float(np.max(np.abs(self.tone(1e-3)))), "the input is not changed")

    def test_without_speech_only_the_samples_go_to_the_model_untouched(self) -> None:
        quiet = self.tone(1e-4)
        engine, seen = self.engine()
        engine.transcribe(quiet)
        self.assertIs(seen[-1][0], quiet)

    def test_digital_silence_stays_silent_and_loud_audio_is_never_made_quieter(self) -> None:
        np = self.np
        zeros = np.zeros(16000, np.float32)
        self.assertIs(asr_engines.vad_level(zeros), zeros)
        loud = self.tone(0.5)
        self.assertIs(asr_engines.vad_level(loud), loud)

    def test_the_gain_is_capped(self) -> None:
        np = self.np
        faint = self.tone(1e-7)
        raised = asr_engines.vad_level(faint)
        self.assertAlmostEqual(float(np.max(np.abs(raised))) / float(np.max(np.abs(faint))), asr_engines.VAD_MAX_GAIN, places=0)
        self.assertLessEqual(float(np.max(np.abs(asr_engines.vad_level(self.tone(1e-3))))), 1.0)

    def test_one_click_does_not_set_the_level(self) -> None:
        np = self.np
        quiet = self.tone(1e-4, seconds=10.0)
        quiet[8000] = 0.5
        raised = asr_engines.vad_level(quiet)
        self.assertGreater(float(np.sqrt(np.mean(raised[16000:] ** 2))), 0.05)
        self.assertLessEqual(float(np.max(np.abs(raised))), 1.0)


if __name__ == "__main__":
    unittest.main()
