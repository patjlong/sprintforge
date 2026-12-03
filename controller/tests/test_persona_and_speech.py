"""Persona voices, clip-aware speech, the governor, script mode and the backend watchdog.

    py -3.12 controller/tests/test_persona_and_speech.py

No network and no backend: backend calls go to fakes, and the interview engine gets fake hooks.
"""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import FakeRoute, FakeSession, SFTestCase, make_root  # noqa: E402

import ollama_client  # noqa: E402
import sf_paths  # noqa: E402
from test_consent import acceptance
from decision import Decision, DecisionModel  # noqa: E402

QWEN = "qwen3:4b-instruct-2507-q4_K_M"


def duke_root(base: Path) -> Path:
    """make_root, plus the backend folder that makes Professor Duke available on a laptop (2026-10-14)."""
    root = make_root(base)
    (root / "upstream" / "data" / "avatars" / "prof_duke_mt").mkdir(parents=True)
    return root


def bare_gateway(root: Path):
    import gateway
    from catalog import Catalog
    gw = gateway.Gateway.__new__(gateway.Gateway)
    gw.session, gw.config, gw.route = FakeSession(), {}, FakeRoute()
    gw.model = ollama_client.live_model()
    gw.decider = DecisionModel(model=gw.model, route=gw.route)
    gw.catalog = Catalog(root, gw.session.event)
    gw.backend_url = "http://127.0.0.1:9"
    gw.backend_fault = None
    gw.current_voice, gw.current_persona, gw.current_speed, gw.current_pitch = "am_michael", None, 1.0, 1.0
    gw.persona_qwen_voice, gw.tts_engine = None, "kokoro"
    gw.calls = []

    def post_backend(path, body, timeout=15):
        gw.calls.append((path, body))
        return gw.reply.get(path, (200, b'{"ok": true, "duration_s": 1.2}'))
    gw.reply = {}
    gw.post_backend = post_backend
    return gw


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PersonaTests(SFTestCase):
    def test_set_voice_takes_a_voice_or_a_persona(self):
        gw = bare_gateway(duke_root(self.tmp))
        gw.set_voice("prof_duke")
        self.assertEqual((gw.current_voice, gw.current_persona), ("am_michael", "prof_duke"))
        gw.set_voice("duke-dog", 0.95, 0.86)
        self.assertEqual((gw.current_voice, gw.current_persona, gw.current_pitch), ("am_onyx", "duke-dog", 0.86))
        gw.set_voice("af_heart")
        self.assertEqual((gw.current_voice, gw.current_persona), ("af_heart", None))
        gw.set_voice("no-such-avatar")
        gw.set_voice("")
        self.assertEqual(gw.current_voice, "af_heart")  # unknown names change nothing

    def test_prof_duke_entry(self):
        gw = bare_gateway(duke_root(self.tmp))
        duke = gw.catalog.avatar("prof_duke")
        for key, value in {"label": "Professor Duke", "render": "lipsync", "backend_avatar_id": "prof_duke_mt", "voice_kokoro": "am_michael",
                           "voice_qwen": "aiden", "disclosure": "AI-generated persona, not a real person", "synthetic": True}.items():
            self.assertEqual(duke[key], value)
        body, content_type = gw.catalog.avatar_image("prof_duke")  # no portrait yet: the silhouette
        self.assertEqual(content_type, "image/svg+xml")

    def test_default_avatar_per_profile(self):
        import interview
        self.assertEqual(interview.default_config()["avatar_id"], "shadow")
        self.set_env(SF_PROFILE="box")
        self.assertEqual(interview.default_config()["avatar_id"], "prof_duke")

    def test_box_hides_custom_lipsync(self):
        root = make_root(self.tmp)
        from catalog import Catalog
        catalog = Catalog(root, lambda *a: None)
        lipsync = catalog.create_avatar({"consent": True, "name": "Jane Lipsync"})
        catalog.create_avatar({"consent": True, "name": "Jane Pixel", "kind": "pixel"})
        self.assertIn(lipsync["id"], [a["id"] for a in catalog.avatars()])  # the laptop lists it as before
        self.set_env(SF_PROFILE="box")
        ids = [a["id"] for a in catalog.avatars()]
        self.assertNotIn(lipsync["id"], ids)
        self.assertIn("jane-pixel", ids)
        with self.assertRaises(ValueError):
            catalog.create_avatar({"consent": True, "name": "Another"})
        with self.assertRaises(ValueError):
            catalog.build_avatar(lipsync["id"], Path("python"))


class ClipSpeechTests(SFTestCase):
    def setUp(self):
        super().setUp()
        self.clips = self.tmp / "clips"
        self.set_env(SF_CLIPS_DIR=str(self.clips))
        self.gw = bare_gateway(duke_root(self.tmp))
        self.echoed: list[dict] = []

        def fake_urlopen(request, timeout=None):
            self.echoed.append(json.loads(request.data.decode("utf-8")))
            return FakeResponse(b'{"code": 0}')
        self._open = mock.patch("gateway.urllib.request.urlopen", fake_urlopen)
        self._open.start()

    def tearDown(self):
        self._open.stop()
        super().tearDown()

    def add_clip(self, text: str | None = None, voice: str = "am_michael", clip: str | None = None) -> str:
        clip = clip or sf_paths.clip_id(text, voice)
        (self.clips / voice / clip).mkdir(parents=True)
        (self.clips / voice / clip / "meta.json").write_text(json.dumps({"text": text}), encoding="utf-8")
        return clip

    def test_cache_hit_plays_the_clip(self):
        clip = self.add_clip("What is a widget?")
        self.gw.speak_backend(5, "What  is a widget? ", True)
        self.assertEqual([c[0] for c in self.gw.calls], ["/play_clip"])  # one call: the backend interrupts only once it has the clip
        self.assertEqual(self.gw.calls[0][1], {"sessionid": 5, "clip": clip, "voice": "am_michael", "interrupt": True})
        self.assertEqual(self.echoed, [])

    def test_miss_and_follow_up_use_echo(self):
        self.add_clip("What is a widget?")
        self.gw.speak_backend(5, "Something new.", False)
        self.gw.speak_backend(5, "What is a widget?", False, clip=False)  # a model follow-up never looks
        self.assertEqual(self.gw.calls, [])
        self.assertEqual([e["text"] for e in self.echoed], ["Something new.", "What is a widget?"])
        self.assertEqual(self.echoed[0]["type"], "echo")

    def test_backend_refusal_falls_back(self):
        self.add_clip("What is a widget?")
        self.gw.reply["/play_clip"] = (409, b'{"ok": false}')
        self.gw.speak_backend(5, "What is a widget?", False)
        self.assertEqual([c[0] for c in self.gw.calls], ["/play_clip"])
        self.assertEqual(len(self.echoed), 1)
        self.assertIn(("clip_fallback", {"clip": sf_paths.clip_id("What is a widget?", "am_michael"), "status": 409}), self.gw.session.events)

    def test_voice_selects_the_folder(self):
        self.add_clip("What is a widget?", voice="am_onyx")
        self.gw.speak_backend(5, "What is a widget?", False)
        self.assertEqual(len(self.echoed), 1)  # am_michael has no clip for it
        self.gw.set_voice("duke-dog")
        self.gw.speak_backend(5, "What is a widget?", False)
        self.assertEqual(self.gw.calls[-1][1]["voice"], "am_onyx")

    def test_qwen_session_uses_qwen_clips(self):
        self.add_clip("What is a widget?")  # a Kokoro clip only
        self.gw.set_voice("prof_duke")
        self.gw.tts_engine = "qwen3_tts"
        self.gw.speak_backend(5, "What is a widget?", False)
        self.assertEqual(len(self.echoed), 1)  # never a Kokoro clip in a Qwen3-TTS session
        clip = sf_paths.clip_id("What is a widget?", "aiden", *sf_paths.CLIP_ENGINES["qwen3_tts"])
        self.add_clip("What is a widget?", voice="aiden", clip=clip)
        self.gw.speak_backend(5, "What is a widget?", False)
        self.assertEqual(self.gw.calls[-1][1], {"sessionid": 5, "clip": clip, "voice": "aiden", "interrupt": False})

    def test_filler(self):
        self.add_clip(clip=sf_paths.FILLER_CLIP)
        self.assertTrue(self.gw.play_filler(5))
        self.assertEqual(self.gw.calls[-1][1]["clip"], "filler-okay")
        self.assertEqual(self.echoed, [])   # the clip played, so nothing is spoken live

    def test_filler_is_spoken_live_when_there_is_no_clip(self):
        self.assertTrue(self.gw.play_filler(5))
        self.assertEqual(self.gw.calls, [])
        self.assertEqual([(e["text"], e["interrupt"]) for e in self.echoed], [("Okay.", True)])

    def test_filler_is_spoken_live_when_the_backend_refuses_its_clip(self):
        self.add_clip(clip=sf_paths.FILLER_CLIP)
        self.gw.reply["/play_clip"] = (409, b'{"ok": false}')   # MuseTalk refuses clips made for another avatar
        self.assertTrue(self.gw.play_filler(5))
        self.assertEqual([c[0] for c in self.gw.calls], ["/play_clip"])
        self.assertEqual([(e["text"], e["interrupt"]) for e in self.echoed], [("Okay.", True)])
        self.assertIn(("clip_fallback", {"clip": "filler-okay", "status": 409}), self.gw.session.events)

    def test_filler_says_nothing_when_the_browser_speaks(self):
        self.gw.audio_transport = "browser"
        self.assertFalse(self.gw.play_filler(5))
        self.assertEqual(self.echoed, [])


class EngineTests(SFTestCase):
    """The interview engine with fake model, speech and hooks."""

    def engine(self, governor=None, backend_check=None, filler=None, label="answered"):
        from catalog import Catalog
        from interview import InterviewEngine
        root = make_root(self.tmp)
        self.spoken: list[tuple] = []
        self.generated: list[str] = []
        self.voices: list[str] = []
        self.log: list[tuple] = []
        decider = DecisionModel(route=FakeRoute())
        decider.choice = mock.Mock(return_value=Decision(label, {label: 1.0}, 1.0, 1.0, 0.0, 1.0, False, 0.0, 1))

        def generate(system, user, tokens):
            self.generated.append(system)
            return "What would you change about it?"
        catalog = Catalog(root, lambda *a: None)
        engine = InterviewEngine(root, decider, generate, lambda bs, text, interrupt, clip=True: self.spoken.append((text, interrupt, clip)),
                                 lambda voice, speed, pitch: self.voices.append(voice), lambda kind, data: self.log.append((kind, data)),
                                 catalog, moves={"enabled": False}, governor=governor, backend_check=backend_check, filler=filler)
        engine.set_config({"follow_up_policy": "when_vague"})
        return engine, decider

    def test_governor_script_mode_runs_no_model(self):
        engine, decider = self.engine(governor=lambda: {"source": "governor", "profile": "P3", "llm": None, "script_mode": True})
        state = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))
        session = engine.get(state["session_id"])
        self.assertTrue(session["script_mode"])
        self.assertEqual(session["runtime"]["profile"], "P3")
        self.assertEqual(self.voices, ["shadow"])  # the persona id goes to set_voice
        engine.answer(state["session_id"], "It is a small machine part that turns.")
        engine.answer(state["session_id"], "can you repeat that")
        session = engine.get(state["session_id"])
        decider.choice.assert_not_called()
        self.assertEqual(self.generated, [])
        self.assertEqual([d["rule"] for d in session["decisions"]], ["script-mode", "rule:clarify"])
        self.assertEqual(session["turns"][-1]["text"], "Sure. Why do widgets spin?")  # the bank question again, no model
        self.assertIn("Script mode", engine.export_markdown(session["id"]))

    def test_script_mode_speaks_only_clip_lines(self):
        """Every sentence a script-mode session says is in bank_sentences, so the clip builder renders all of them."""
        import interview
        engine, _ = self.engine(governor=lambda: {"source": "governor", "profile": "P3", "llm": None, "script_mode": True})
        engine.set_config({"follow_up_policy": "one_per_question"})  # so q3's written follow-up is asked
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        for reply in ("can you repeat that", "Did you see the game last night?", "I don't know", "Turn it off first.",
                      "More about the tool.", "can you say that again"):
            engine.answer(sid, reply)
        bank = engine.bank(engine.get(sid)["bank"]["id"])
        allowed = set(interview.bank_sentences(bank))
        spoken = [text for text, _, clip in self.spoken]
        self.assertTrue(all(clip for _, _, clip in self.spoken))
        self.assertEqual([text for text in spoken if text not in allowed], [])
        self.assertIn("Sure.", spoken)
        self.assertIn("Which tool would you use first?", spoken)  # q3's written follow-up, as written
        self.assertEqual(len(allowed), len(interview.bank_sentences(bank)))  # no repeats in the list

    def test_backend_fault_switches_at_the_boundary(self):
        faults = iter(["cuda_oom"])
        engine, decider = self.engine(backend_check=lambda: next(faults, None), label="partial")
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        engine.answer(sid, "Some long answer about widgets and gears.")  # partial: a follow-up, the switch waits
        session = engine.get(sid)
        self.assertFalse(session["script_mode"])
        self.assertEqual(session["pending_script_mode"], "cuda_oom")
        self.assertEqual(session["decisions"][-1]["action"], "follow_up")
        engine.answer(sid, "More words about the widget gears and their teeth.")  # no follow-up left: next question, switch here
        session = engine.get(sid)
        self.assertTrue(session["script_mode"])
        self.assertEqual(session["runtime"]["switched"]["reason"], "cuda_oom")
        self.assertEqual(session["runtime"]["switched"]["question_number"], 2)
        calls = decider.choice.call_count
        engine.answer(sid, "Because the motor turns them around.")
        self.assertEqual(decider.choice.call_count, calls)  # script mode: no more model calls
        self.assertEqual(engine.get(sid)["decisions"][-1]["rule"], "script-mode")
        self.assertFalse(any("Some long answer" in json.dumps(data) for _, data in self.log))  # no student text in the log

    def test_a_skip_never_says_okay_twice(self):
        """"That's okay." is spoken first on a skip, so the transition after it must not start with "Okay"."""
        import interview
        engine, _ = self.engine(governor=lambda: {"source": "governor", "profile": "P3", "llm": None, "script_mode": True})
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        engine.answer(sid, "I don't know")
        engine.answer(sid, "I don't know")
        spoken = [turn["text"] for turn in engine.get(sid)["turns"] if turn["kind"] == "transition"]
        self.assertEqual(len(spoken), 2)
        for text in spoken:
            self.assertTrue(text.startswith("That's okay. "), text)
            self.assertFalse(text[len("That's okay. "):].startswith("Okay"), text)
        self.assertEqual(spoken[0], "That's okay. Thanks. Next question.")
        self.assertEqual(spoken[1], "That's okay. Got it. Moving on.")  # the "Okay, thank you." line is passed over
        # every sentence is still a bank line, so each has a pre-rendered clip
        allowed = set(interview.bank_sentences(engine.bank(engine.get(sid)["bank"]["id"])))
        self.assertEqual([t for t, _, _ in self.spoken if t not in allowed], [])

    def test_a_plain_answer_still_cycles_every_transition(self):
        engine, _ = self.engine(governor=lambda: {"source": "governor", "profile": "P3", "llm": None, "script_mode": True})
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        engine.answer(sid, "can you repeat that")
        for reply in ("It is a small machine part that turns.", "Because the motor turns the gears around."):
            engine.answer(sid, reply)
        spoken = [turn["text"] for turn in engine.get(sid)["turns"] if turn["kind"] == "transition"]
        self.assertEqual(spoken[:2], ["Thanks. Next question.", "Okay, thank you. Here's the next one."])

    def test_filler_before_a_live_follow_up(self):
        engine, _ = self.engine(filler=lambda bs: True, label="partial")
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        self.spoken.clear()
        engine.answer(sid, "It spins.")
        self.assertEqual(self.spoken, [("What would you change about it?", False, False)])  # queued behind "Okay.", never cached

    def test_written_follow_up_may_use_a_clip(self):
        engine, _ = self.engine(label="partial")
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        engine.answer(sid, "An answer to the first question.")
        engine.answer(sid, "An answer after the follow-up.")
        engine.answer(sid, "An answer to the second question.")
        engine.answer(sid, "An answer after the second follow-up.")
        self.spoken.clear()
        engine.answer(sid, "Turn it off first.")  # q3 has a written follow-up
        self.assertEqual(self.spoken, [("Which tool would you use first?", True, True)])

    def test_asr_details_go_into_the_record(self):
        engine, _ = self.engine()
        sid = engine.start(7, "Student", acceptance(), dict(first_name="Student", last_name="Test", jac_number="000000001"))["session_id"]
        words = [{"w": "It", "start": 0.0, "end": 0.2, "conf": 0.9}, {"w": "spins", "start": 0.2, "end": 0.6, "conf": 0.8}]
        engine.answer(sid, "It spins", asr={"text": "It spins", "words": words, "model_id": "faster-whisper/base.en", "rtf": 0.2, "audio_seconds": 0.6})
        turn = [t for t in engine.get(sid)["turns"] if t["speaker"] == "student"][0]
        self.assertEqual(turn["asr"], {"model_id": "faster-whisper/base.en", "rtf": 0.2, "audio_seconds": 0.6, "words": words})


class GovernorAndWatchdogTests(SFTestCase):
    def test_governor_file(self):
        gw = bare_gateway(make_root(self.tmp))
        self.assertEqual(gw.read_governor()["source"], "defaults")
        path = self.tmp / "governor.json"
        self.set_env(SF_GOVERNOR_JSON=str(path))
        path.write_text(json.dumps({"schema": 1, "profile": "P1", "llm": QWEN, "tts": "kokoro", "live_avatar": "wav2lip", "script_mode": False}), encoding="utf-8")
        result = gw.read_governor()
        self.assertEqual((result["source"], result["llm"], result["script_mode"]), ("governor", QWEN, False))
        self.assertEqual((gw.model, gw.decider.model, gw.decider.abstain_below), (QWEN, QWEN, 0.6))
        path.write_text(json.dumps({"profile": "P3", "llm": "none", "script_mode": True}), encoding="utf-8")
        self.assertTrue(gw.read_governor()["script_mode"])
        path.unlink()
        self.assertEqual(gw.read_governor()["llm"], "llama3.2:latest")  # back to the registry's live model
        self.assertEqual(gw.decider.abstain_below, 0.45)

    def test_check_backend(self):
        gw = bare_gateway(make_root(self.tmp))
        # a failed check is tried once more before it counts (2026-11-11), so "not ready" needs two replies
        replies = iter([b'{"code": 0, "ready": true}', b'{"code": 0, "ready": false}', b'{"code": 0, "ready": false}',
                        b'{"code": 0, "ready": true, "error": "CUDA out of memory"}'])

        def fake_urlopen(url, timeout=None):
            return FakeResponse(next(replies))
        with mock.patch("gateway.urllib.request.urlopen", fake_urlopen), mock.patch("gateway.time.sleep"):
            self.assertIsNone(gw.check_backend())
            self.assertEqual(gw.check_backend(), "backend_health_failed")
            self.assertEqual(gw.check_backend(), "cuda_oom")
        with mock.patch("gateway.urllib.request.urlopen", side_effect=OSError("refused")), mock.patch("gateway.time.sleep"):
            self.assertEqual(gw.check_backend(), "backend_health_failed")
        gw.note_backend_reply(b'{"code": -1, "msg": "CUDA out of memory. Tried to allocate"}')
        self.assertEqual(gw.backend_fault, "cuda_oom")
        with mock.patch("gateway.urllib.request.urlopen", side_effect=AssertionError("not called")):
            self.assertEqual(gw.check_backend(), "cuda_oom")  # a fault a speech call saw is reported once


if __name__ == "__main__":
    unittest.main(verbosity=2)
