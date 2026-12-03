"""asr_engines.py: engine selection, the result shape, and the Parakeet word timing clamp.

    py -3.12 controller/tests/test_asr_engines.py

The faster-whisper case loads base.en from the local Hugging Face cache (offline) and transcribes one
second of generated silence; it is skipped when that model is not on this machine. Parakeet itself is
not installed here, so its word assembly is tested on fake onnx-asr segments.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, SFTestCase  # noqa: E402

import asr_engines  # noqa: E402

KEYS = {"text", "words", "model_id", "rtf", "audio_seconds", "seconds"}


class SelectionTests(SFTestCase):
    def test_default_is_faster_whisper(self):
        engine = asr_engines.from_config({"model": "base.en"}, ROOT, word_timestamps=False)
        self.assertIsInstance(engine, asr_engines.FasterWhisperEngine)
        self.assertEqual(engine.model_id, "faster-whisper/base.en")
        self.assertFalse(engine.word_timestamps)
        self.assertTrue(asr_engines.from_config({"word_timestamps": True}, ROOT, word_timestamps=False).word_timestamps)
        self.assertFalse(asr_engines.from_config({"word_timestamps": False}, ROOT, word_timestamps=True).word_timestamps)

    def test_parakeet_only_by_name_and_lazy(self):
        engine = asr_engines.from_config({"engine": "parakeet", "parakeet": {"path": "models/parakeet"}}, ROOT, word_timestamps=True)
        self.assertIsInstance(engine, asr_engines.ParakeetEngine)
        self.assertEqual(engine.path, ROOT / "models" / "parakeet")
        self.assertIsNone(engine.model)  # nothing imported or loaded until the first use
        self.assertNotIn("onnx_asr", sys.modules)


class ClampTests(unittest.TestCase):
    def test_relative_times_become_absolute_words(self):
        segment = SimpleNamespace(start=1.0, end=1.6, text="Hello world", tokens=[" Hel", "lo", " world"], timestamps=[0.0, 0.2, 0.5])
        self.assertEqual(asr_engines.segment_words(segment, 2.0), [
            {"w": "Hello", "start": 1.0, "end": 1.5, "conf": None},
            {"w": "world", "start": 1.5, "end": 1.6, "conf": None}])

    def test_times_are_clamped_and_ordered(self):
        # issue 138: token times past the segment's end, one running backwards, and a segment past the clip
        mark = asr_engines.WORD_MARK
        segment = SimpleNamespace(start=2.0, end=3.5, tokens=[mark + "one", mark + "two", mark + "three"], timestamps=[2.4, 2.2, 9.0],
                                  logprobs=[-0.1, -0.2, -0.3])
        words = asr_engines.segment_words(segment, 3.0)
        self.assertEqual([w["w"] for w in words], ["one", "two", "three"])
        starts = [w["start"] for w in words]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(all(2.0 <= w["start"] <= w["end"] <= 3.0 for w in words))
        self.assertEqual(words[0]["conf"], 0.905)

    def test_empty_segment(self):
        self.assertEqual(asr_engines.segment_words(SimpleNamespace(start=0.0, end=1.0, tokens=[], timestamps=[]), 1.0), [])


class FasterWhisperTests(SFTestCase):
    def test_result_shape_on_silence(self):
        try:
            import numpy as np
        except ImportError:  # a bare Python (WSL's system python3): the gateway venv has it
            self.skipTest("numpy is not installed in this Python")
        engine = asr_engines.FasterWhisperEngine({"model": "base.en", "device": "cpu", "compute_type": "int8"}, word_timestamps=True)
        try:
            engine.load()
        except Exception as exc:  # not in the local cache: nothing to download here
            self.skipTest(f"faster-whisper base.en is not available offline: {type(exc).__name__}")
        result = engine.transcribe(np.zeros(16000, dtype=np.float32))
        self.assertEqual(set(result), KEYS)
        self.assertEqual(result["audio_seconds"], 1.0)
        self.assertEqual(result["model_id"], "faster-whisper/base.en")
        self.assertIsInstance(result["words"], list)
        self.assertGreater(result["rtf"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
