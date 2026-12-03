"""The gateway's bank prewarm (2026-10-14): lines that already have a pre-rendered clip are skipped, and on box-like
profiles nothing is synthesized while an exam is running (a pass under way stops at the next line).

    py -3.12 controller/tests/test_gateway_prewarm.py

No Kokoro and no backend: synthesize() is a recorder, and the prewarm thread runs inline.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import FakeRoute, FakeSession, SFTestCase, make_root  # noqa: E402

import gateway  # noqa: E402
import interview  # noqa: E402
import sf_paths  # noqa: E402
from test_consent import acceptance
from catalog import Catalog  # noqa: E402
from decision import DecisionModel  # noqa: E402

BOX_LIKE = ("box", "laptop8g")


class SyncThread:
    """threading.Thread that runs its target inside start(), so a test sees the finished pass."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None) -> None:
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self) -> None:
        self.target(*self.args, **self.kwargs)


@contextmanager
def inline_threads():
    with mock.patch.object(gateway.threading, "Thread", SyncThread):
        yield


class PrewarmTests(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.clips = self.tmp / "clips"
        self.set_env(SF_CLIPS_DIR=str(self.clips))

    def make(self, governor=None, base: Path | None = None):
        """A gateway with a real interview engine and catalog over a throwaway root, and a recording synthesize()."""
        root = make_root(base or self.tmp)
        quiet = lambda *a, **k: None  # noqa: E731
        catalog = Catalog(root, quiet)
        engine = interview.InterviewEngine(root, DecisionModel(route=FakeRoute()), lambda system, user, tokens: "", quiet, quiet, quiet, catalog,
                                           moves={"enabled": False}, governor=governor or (lambda: {"script_mode": True}))
        gw = gateway.Gateway.__new__(gateway.Gateway)
        gw.session, gw.config, gw.route = FakeSession(), {}, FakeRoute()
        gw.tts_config = {"enabled": True}
        gw.prewarm_lock, gw.prewarm_again = threading.Lock(), False
        gw.tts_engine = "kokoro"
        gw.catalog, gw.interview = catalog, engine
        gw.spoken: list[tuple[str, str]] = []
        gw.synthesize = lambda text, voice, speed, persist=False, pitch=None: gw.spoken.append((text, voice))
        return gw, engine

    def sentences(self, gw) -> list[str]:
        setup = gw.interview.setup()
        return interview.bank_sentences(gw.interview.bank(setup["exam"]["bank_id"]))

    def add_clip(self, text: str, voice: str, engine: str = "kokoro") -> None:
        name, model = sf_paths.CLIP_ENGINES[engine]
        clip = sf_paths.clip_id(text, voice, name, model)
        (self.clips / voice / clip).mkdir(parents=True)
        (self.clips / voice / clip / "meta.json").write_text(json.dumps({"text": text}), encoding="utf-8")

    def run_prewarm(self, gw) -> dict | None:
        with inline_threads():
            gw.prewarm_bank()
        found = [data for kind, data in gw.session.events if kind == "tts_prewarm"]
        return found[-1] if found else None

    # ------------------------------------------------------------------ clips
    def test_every_line_is_synthesized_without_clips(self):
        gw, _ = self.make()
        every = self.sentences(gw)
        event = self.run_prewarm(gw)
        self.assertEqual([text for text, _ in gw.spoken], every + [sf_paths.FILLER_LINE])   # the "Okay." filler is warmed last
        self.assertEqual((event["sentences"], event["clips_skipped"], event["stopped_for_exam"]), (len(every) + 1, 0, False))
        self.assertEqual({voice for _, voice in gw.spoken}, {"af_heart"})   # the guest examiner's voice

    def test_the_okay_filler_is_warmed_even_when_every_bank_line_has_a_clip(self):
        """play_filler speaks "Okay." live when its clip is refused, so that line is never skipped for a clip."""
        gw, _ = self.make()
        for text in self.sentences(gw):
            self.add_clip(text, "af_heart")
        self.add_clip(sf_paths.FILLER_LINE, "af_heart")
        self.run_prewarm(gw)
        self.assertEqual(gw.spoken, [(sf_paths.FILLER_LINE, "af_heart")])

    def test_lines_with_a_clip_for_the_voice_are_skipped(self):
        gw, _ = self.make()
        every = self.sentences(gw)
        for text in every[:3]:
            self.add_clip(text, "af_heart")
        self.add_clip(every[3], "am_michael")     # another voice's clip says nothing about this one
        event = self.run_prewarm(gw)
        self.assertEqual([text for text, _ in gw.spoken], every[3:] + [sf_paths.FILLER_LINE])
        self.assertEqual((event["sentences"], event["clips_skipped"]), (len(every) - 3 + 1, 3))

    def test_a_clip_with_slightly_different_whitespace_counts(self):
        gw, _ = self.make()
        first = self.sentences(gw)[0]
        self.add_clip("  " + first.replace(" ", "   ") + " ", "af_heart")   # the clip id hashes the normalized text
        self.run_prewarm(gw)
        self.assertNotIn(first, [text for text, _ in gw.spoken])

    def test_all_lines_clipped_synthesizes_nothing(self):
        gw, _ = self.make()
        for text in self.sentences(gw):
            self.add_clip(text, "af_heart")
        event = self.run_prewarm(gw)
        self.assertEqual([text for text, _ in gw.spoken], [sf_paths.FILLER_LINE])   # only the filler is left to make
        self.assertEqual(event["sentences"], 1)

    def test_the_qwen_engine_looks_in_the_qwen_voice_folder(self):
        self.set_env(SF_PROFILE="box")   # the default avatar is Professor Duke: am_michael, with the Qwen3-TTS voice aiden
        gw, _ = self.make()
        gw.tts_engine = "qwen3_tts"
        every = self.sentences(gw)
        self.add_clip(every[0], "am_michael", "kokoro")   # a Kokoro clip is no use in a Qwen3-TTS session
        self.add_clip(every[1], "aiden", "qwen3_tts")
        self.run_prewarm(gw)
        self.assertEqual([text for text, _ in gw.spoken], [every[0]] + every[2:] + [sf_paths.FILLER_LINE])
        gw2, _ = self.make(base=self.tmp / "second")
        gw2.tts_engine = "kokoro"
        self.run_prewarm(gw2)
        self.assertEqual([text for text, _ in gw2.spoken], every[1:] + [sf_paths.FILLER_LINE])   # Kokoro session: only the Kokoro clip skips

    # ------------------------------------------------------------------ the exam
    def test_box_like_does_not_prewarm_while_an_exam_runs(self):
        for profile in BOX_LIKE:
            with self.subTest(profile=profile):
                self.set_env(SF_PROFILE=profile)
                gw, engine = self.make(base=self.tmp / profile)
                started = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))
                self.assertTrue(engine.has_active_session())
                self.assertTrue(gw.exam_running())
                self.assertIsNone(self.run_prewarm(gw))
                self.assertEqual(gw.spoken, [])
                self.assertTrue(gw.prewarm_lock.acquire(blocking=False))   # it never even took the lock
                gw.prewarm_lock.release()
                engine.end(started["session_id"])
                self.assertFalse(engine.has_active_session())
                event = self.run_prewarm(gw)
                self.assertEqual(event["sentences"], len(self.sentences(gw)) + 1)

    def test_the_laptop_prewarms_during_an_exam_as_before(self):
        gw, engine = self.make()
        engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))
        self.assertTrue(engine.has_active_session())
        self.assertFalse(gw.exam_running())
        event = self.run_prewarm(gw)
        self.assertEqual(event["sentences"], len(self.sentences(gw)) + 1)

    def test_a_pass_under_way_stops_when_an_exam_starts(self):
        self.set_env(SF_PROFILE="box")
        gw, engine = self.make()
        every = self.sentences(gw)

        def synthesize(text, voice, speed, persist=False, pitch=None):
            gw.spoken.append((text, voice))
            if len(gw.spoken) == 2:   # a student starts the exam while the second line is being made
                engine.activity["20261014-100000-abcd"] = time.monotonic()
        gw.synthesize = synthesize
        event = self.run_prewarm(gw)
        self.assertEqual([text for text, _ in gw.spoken], every[:2])
        self.assertEqual((event["sentences"], event["stopped_for_exam"]), (2, True))
        self.assertFalse(gw.prewarm_lock.locked())   # the lock is released for the next pass

    def test_a_session_nobody_touched_for_a_long_time_is_abandoned(self):
        self.set_env(SF_PROFILE="box")
        gw, engine = self.make()
        engine.activity["20261014-100000-abcd"] = time.monotonic() - interview.ACTIVE_WINDOW_SECONDS - 5
        self.assertFalse(engine.has_active_session())
        self.assertFalse(gw.exam_running())
        event = self.run_prewarm(gw)
        self.assertEqual(event["sentences"], len(self.sentences(gw)) + 1)

    def test_disabled_voice_prewarms_nothing(self):
        gw, _ = self.make()
        gw.tts_config = {"enabled": False}
        self.assertIsNone(self.run_prewarm(gw))
        self.assertEqual(gw.spoken, [])


class ActiveSessionTests(SFTestCase):
    """InterviewEngine.has_active_session follows the saved session's status."""

    def engine(self):
        root = make_root(self.tmp)
        quiet = lambda *a, **k: None  # noqa: E731
        return interview.InterviewEngine(root, DecisionModel(route=FakeRoute()), lambda system, user, tokens: "", quiet, quiet, quiet,
                                         Catalog(root, quiet), moves={"enabled": False}, governor=lambda: {"script_mode": True})

    def test_a_session_is_active_from_start_to_close(self):
        engine = self.engine()
        self.assertFalse(engine.has_active_session())
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        self.assertTrue(engine.has_active_session())
        engine.answer(sid, "It is a part that turns.")
        self.assertTrue(engine.has_active_session())
        engine.answer(sid, "stop the exam")                  # the student ends it
        self.assertEqual(engine.get(sid)["status"], "done")
        self.assertFalse(engine.has_active_session())

    def test_two_sessions_both_count(self):
        engine = self.engine()
        first = engine.start(7, "A", acceptance(), dict(first_name="A", last_name="Test", jac_number="000000001"))["session_id"]
        second = engine.start(8, "B", acceptance(), dict(first_name="B", last_name="Test", jac_number="000000001"))["session_id"]
        engine.end(first)
        self.assertTrue(engine.has_active_session())
        engine.end(second)
        self.assertFalse(engine.has_active_session())

    def test_the_professor_saving_notes_on_a_finished_session_changes_nothing(self):
        engine = self.engine()
        sid = engine.start(7, "A", acceptance(), dict(first_name="A", last_name="Test", jac_number="000000001"))["session_id"]
        engine.end(sid)
        engine.save_notes(sid, "good answers")
        self.assertFalse(engine.has_active_session())


if __name__ == "__main__":
    unittest.main(verbosity=2)
