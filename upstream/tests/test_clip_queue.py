"""Clip queue, is_speaking and flush tests for the SprintForge backend (2026-10-13). CPU only, no network.

A fake avatar (BaseAvatar with tiny frames) runs the real TTS queue thread, the real Wav2Lip inference
loop (on the CPU, with a stand-in model) and the real process_frames, so the tests cover clip order on
the shared queue, skipped inference, the crossfade, idle resuming from the clip's last pose, the
disclosure stamp, is_speaking (queued lines, clips and audio still on the track), and /interrupt_talk
stopping clips.

Run with the backend venv, from any folder:
    upstream/.venv/Scripts/python.exe -m unittest discover -s upstream/tests -v      (Windows)
    upstream/.venv/bin/python -m unittest discover -s upstream/tests -v              (Linux)
"""
import asyncio
import io
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

UPSTREAM = Path(__file__).resolve().parents[1]
if str(UPSTREAM) not in sys.path:
    sys.path.insert(0, str(UPSTREAM))

import cv2
import numpy as np
import soundfile as sf
import torch

from src.avatars import clips
from src.avatars.audio_stream_handler import BaseAudioStreamHandler
from src.avatars.base import CROSSFADE_FRAMES, BaseAvatar, DisclosureStamp
from src.avatars.clips import CLIP_AUDIOTYPE, CLIP_KEY, next_loop_index
import src.avatars.wav2lip.avatar as wav2lip

wav2lip.device = "cpu"  # the stand-in model below runs on the CPU; no GPU is touched

SR = 16000
CHUNK = 320
H, W = 48, 64
IDLE_FRAMES = 20
CLIP_SAMPLES = 5920  # 18.5 chunks: the last chunk is padded with 160 zeros
CLIP_FRAMES = 10     # ceil(5920 / 640)
LOOP_START = 3


def make_config(batch_size=2):
    return NS(audio=NS(fps=50, l=0, r=0), model=NS(batch_size=batch_size, avatar_id="test_avatar"),
              tts=NS(type="gateway", ref_file="default"), sessionid=1, customopt=[])


def idle_value(i):
    return 2 * i


def clip_value(j):
    return 120 + 10 * j


def write_clip(root, voice="default", clip_id="abc123", fps=25, avatar_id="test_avatar", render=None):
    folder = Path(root) / voice / clip_id
    (folder / "frames").mkdir(parents=True)
    t = np.arange(CLIP_SAMPLES) / SR
    sf.write(str(folder / "audio16k.wav"), (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), SR, subtype="PCM_16")
    for j in range(CLIP_FRAMES):
        cv2.imwrite(str(folder / "frames" / f"{j:06d}.png"), np.full((H, W, 3), clip_value(j), np.uint8))
    meta = {"text": "test line", "avatar_id": avatar_id, "frames": CLIP_FRAMES, "fps": fps,
            "samples": CLIP_SAMPLES, "loop_start": LOOP_START, **({"render": render} if render is not None else {})}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


class StepAudio(BaseAudioStreamHandler):
    """run_step without mel features: a dummy feature batch per step, like the Wav2Lip handler's shape."""

    def run_step(self):
        for _ in range(self.batch_size * 2):
            self.output_queue.put(self.get_audio_frame())
        self.feat_queue.put([np.zeros((80, 16), np.float32)] * self.batch_size)


class FakeAvatar(BaseAvatar):
    def __init__(self, config):
        super().__init__(config)
        self.batch_size = config.model.batch_size
        self.frame_list_cycle = [np.full((H, W, 3), idle_value(i), np.uint8) for i in range(IDLE_FRAMES)]
        self.face_list_cycle = [f[:16, :16].copy() for f in self.frame_list_cycle]
        self.res_frame_queue = queue.Queue(self.batch_size * 2)
        self.audio_stream = StepAudio(config, self)

    def paste_back_frame(self, pred_frame, idx):
        return np.full((H, W, 3), 250, np.uint8)  # lip sync frames are near white


def fake_model(mel_batch, img_batch):
    return torch.zeros(img_batch.shape[0], 3, 16, 16)


class Sink:
    def __init__(self):
        self.items = []

    async def put(self, item):
        self.items.append(item)


def speech_to_audio(avatar):
    """A stand-in for GatewayTTS.txt_to_audio: 4 chunks of speech (2 video frames)."""
    def txt_to_audio(msg):
        for i in range(4):
            avatar.put_audio_frame(np.full(CHUNK, 0.2, np.float32), {"status": "start"} if i == 0 else {})
    return txt_to_audio


def wait_for(predicate, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class ClipTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = os.environ.get("SF_CLIPS_DIR")
        os.environ["SF_CLIPS_DIR"] = self.tmp.name
        clips._cache.clear()
        write_clip(self.tmp.name)

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("SF_CLIPS_DIR", None)
        else:
            os.environ["SF_CLIPS_DIR"] = self.old_env
        clips._cache.clear()
        self.tmp.cleanup()


class LoadClipTests(ClipTestCase):
    def test_load(self):
        clip = clips.load_clip("default", "abc123")
        self.assertEqual(len(clip.frames), CLIP_FRAMES)
        self.assertEqual(clip.size, (H, W))
        self.assertAlmostEqual(clip.duration_s, CLIP_SAMPLES / SR, places=3)
        self.assertEqual(clip.loop_start, LOOP_START)
        self.assertEqual(int(clip.frame(4)[0, 0, 0]), clip_value(4))
        self.assertIs(clips.load_clip("default", "abc123"), clip)  # cached

    def test_missing_and_bad_ids(self):
        for voice, clip_id in (("default", "nope"), ("nope", "abc123"), ("default", "../abc123"), ("..", "x"), ("default", None)):
            with self.assertRaises(clips.ClipNotFound):
                clips.load_clip(voice, clip_id)

    def test_wrong_fps_is_incompatible(self):
        write_clip(self.tmp.name, clip_id="fps30", fps=30)
        with self.assertRaises(clips.ClipIncompatible):
            clips.load_clip("default", "fps30")

    def test_default_dir(self):
        os.environ.pop("SF_CLIPS_DIR", None)
        old_data = os.environ.pop("SF_DATA_DIR", None)
        try:
            self.assertEqual(clips.clips_dir(), UPSTREAM.parent / "runtime" / "clips")
            os.environ["SF_DATA_DIR"] = self.tmp.name
            self.assertEqual(clips.clips_dir(), Path(self.tmp.name) / "clips")
        finally:
            os.environ.pop("SF_DATA_DIR", None)
            if old_data is not None:
                os.environ["SF_DATA_DIR"] = old_data

    def test_next_loop_index(self):
        silence = (np.zeros(CHUNK), 1, None)
        clip_chunk = (np.zeros(CHUNK), CLIP_AUDIOTYPE, {CLIP_KEY: 1, "f": 4, "loop": 7})
        self.assertEqual(next_loop_index(5, [silence, silence]), 6)
        self.assertEqual(next_loop_index(5, [silence, clip_chunk]), 8)


class QueueTests(ClipTestCase):
    def setUp(self):
        super().setUp()
        self.avatar = FakeAvatar(make_config())
        self.avatar.tts.txt_to_audio = speech_to_audio(self.avatar)
        self.quit = threading.Event()

    def tearDown(self):
        self.quit.set()
        time.sleep(1.2)  # the TTS thread polls its queue every second
        super().tearDown()

    def drain(self):
        frames = []
        while not self.avatar.audio_stream.queue.empty():
            frames.append(self.avatar.audio_stream.get_audio_frame())
        return frames

    def test_clip_keeps_its_place_after_echo_text(self):
        clip = clips.load_clip("default", "abc123")
        self.assertFalse(self.avatar.is_speaking())
        self.avatar.put_msg_txt("first line")
        play = self.avatar.play_clip(clip)
        items = list(self.avatar.tts.msgqueue.queue)
        self.assertEqual(items[0][0], "first line")
        self.assertIs(items[1][0], play)
        self.assertTrue(self.avatar.is_speaking())  # queued counts as speaking

        self.avatar.tts.render(self.quit)
        self.assertTrue(wait_for(lambda: not self.avatar.tts.pending()))
        frames = self.drain()
        self.assertEqual([t for _, t, _ in frames[:4]], [0, 0, 0, 0])
        clip_frames = frames[4:]
        self.assertEqual(len(clip_frames), 19)
        self.assertTrue(all(t == CLIP_AUDIOTYPE for _, t, _ in clip_frames))
        self.assertEqual([ep["f"] for _, _, ep in clip_frames], [k // 2 for k in range(19)])
        self.assertEqual([ep["loop"] for _, _, ep in clip_frames], [LOOP_START + k // 2 for k in range(19)])
        self.assertEqual(clip_frames[0][2]["status"], "start")
        self.assertEqual(clip_frames[-1][2]["status"], "end")
        last = clip_frames[-1][0]
        self.assertEqual(last.shape[0], CHUNK)
        self.assertTrue(np.any(last[:160] != 0))
        self.assertTrue(np.all(last[160:] == 0))  # padded, not dropped
        self.assertTrue(self.avatar.is_speaking())  # the clip has not been shown yet

    def test_clip_plays_on_its_avatar_and_on_the_musetalk_copy_of_its_loop(self):
        # Professor Duke's clips: meta avatar_id prof_duke, rendered on prof_duke_mt (the same loop frames)
        write_clip(self.tmp.name, clip_id="duke", avatar_id="prof_duke", render={"musetalk_avatar": "prof_duke_mt", "base_loop": "prof_duke"})
        clip = clips.load_clip("default", "duke")
        for running in ("prof_duke", "prof_duke_mt"):
            self.avatar.avatar_id = running
            self.assertIsNone(self.avatar.clip_problem(clip), running)
        self.avatar.avatar_id = "someone_else"
        self.assertIn("rendered for avatar prof_duke", self.avatar.clip_problem(clip))
        # a clip without render details still belongs to its own avatar only
        own = clips.load_clip("default", "abc123")
        self.avatar.avatar_id = "test_avatar"
        self.assertIsNone(self.avatar.clip_problem(own))
        self.avatar.avatar_id = "test_avatar_mt"
        self.assertIn("rendered for avatar test_avatar", self.avatar.clip_problem(own))
        # a bad render block never breaks the check, and the frame size still has to match
        write_clip(self.tmp.name, clip_id="odd", avatar_id="prof_duke", render="musetalk")
        self.avatar.avatar_id = "prof_duke_mt"
        self.assertIn("rendered for avatar prof_duke", self.avatar.clip_problem(clips.load_clip("default", "odd")))
        self.avatar.frame_list_cycle = [np.zeros((H * 2, W * 2, 3), np.uint8)]
        self.assertIn("clip frames are", self.avatar.clip_problem(clip))

    def test_flush_stops_queued_clip_and_custom_state(self):
        clip = clips.load_clip("default", "abc123")
        self.avatar.put_msg_txt("first line")
        self.avatar.play_clip(clip)
        self.avatar.curr_state = 5
        self.avatar.flush_talk()
        self.assertTrue(self.avatar.tts.msgqueue.empty())
        self.assertEqual(self.avatar._clip_plays, {})
        self.assertEqual(self.avatar.curr_state, 0)
        self.assertFalse(self.avatar.is_speaking())

    def test_flush_mutes_clip_chunks_in_flight(self):
        clip = clips.load_clip("default", "abc123")
        play = self.avatar.play_clip(clip)
        self.avatar.tts.msgqueue.queue.clear()
        self.avatar.queue_clip_audio(play)
        pair = [self.avatar.audio_stream.get_audio_frame() for _ in range(2)]
        frame, out = self.avatar._clip_frame(pair)
        self.assertIsNotNone(frame)
        pair = [self.avatar.audio_stream.get_audio_frame() for _ in range(2)]
        self.avatar.flush_talk()
        self.assertTrue(self.avatar.audio_stream.queue.empty())
        frame, out = self.avatar._clip_frame(pair)
        self.assertIsNone(frame)
        self.assertEqual([t for _, t, _ in out], [1, 1])
        self.assertTrue(all(np.all(c == 0) for c, _, _ in out))
        self.assertFalse(self.avatar.is_speaking())

    def test_audio_still_on_the_track_counts_as_speaking(self):
        self.avatar._voiced_until = time.monotonic() + 0.3  # as process_frames sets it after speech
        self.assertTrue(self.avatar.is_speaking())
        self.avatar.flush_talk()
        self.assertFalse(self.avatar.is_speaking())
        self.avatar._voiced_until = time.monotonic() + 0.05
        self.assertTrue(wait_for(lambda: not self.avatar.is_speaking(), timeout=1.0))

    def test_audio_file_last_chunk_padded(self):
        buf = io.BytesIO()
        sf.write(buf, np.full(1000, 0.1, np.float32), SR, format="WAV", subtype="PCM_16")
        self.avatar.put_audio_file(buf.getvalue())
        frames = self.drain()
        self.assertEqual(len(frames), 4)
        self.assertTrue(np.all(frames[-1][0][40:] == 0))


class GatewayTTSPaddingTests(unittest.TestCase):
    def test_last_chunk_padded(self):
        import src.tts.engines.gateway as gateway
        buf = io.BytesIO()
        sf.write(buf, np.full(1000, 0.1, np.float32), SR, format="WAV", subtype="PCM_16")
        wav = buf.getvalue()

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        pushed = []
        parent = NS(put_audio_frame=lambda chunk, ep: pushed.append((chunk, ep)))
        tts = gateway.GatewayTTS(make_config(), parent)
        original = gateway.urllib.request.urlopen
        gateway.urllib.request.urlopen = lambda request, timeout=0: Response(wav)
        try:
            tts.txt_to_audio(("a short line", {}))
        finally:
            gateway.urllib.request.urlopen = original
        self.assertEqual(len(pushed), 4)
        self.assertEqual(pushed[0][1]["status"], "start")
        self.assertEqual(pushed[-1][1]["status"], "end")
        self.assertTrue(all(c.shape[0] == CHUNK for c, _ in pushed))
        self.assertTrue(np.all(pushed[-1][0][40:] == 0))


class RenderTests(ClipTestCase):
    """The real Wav2Lip inference loop and process_frames on a fake avatar: idle, speech, clip, idle."""

    def setUp(self):
        super().setUp()
        # the stamp is on for every avatar on the box-like profiles (it is off on the laptop profile for an
        # avatar that is not marked synthetic; tests/test_backend_hardening.py covers that rule)
        patcher = mock.patch.dict(os.environ, {"SF_PROFILE": "laptop8g"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_clip_playback_pipeline(self):
        avatar = FakeAvatar(make_config(batch_size=2))
        avatar.tts.txt_to_audio = speech_to_audio(avatar)
        quit_event = threading.Event()
        loop = asyncio.new_event_loop()
        loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
        loop_thread.start()
        video, audio = NS(_queue=Sink()), NS(_queue=Sink())
        avatar.tts.render(quit_event)
        infer = threading.Thread(target=wav2lip.inference, args=(quit_event, avatar.batch_size, avatar.face_list_cycle,
                                 avatar.audio_stream.feat_queue, avatar.audio_stream.output_queue,
                                 avatar.res_frame_queue, fake_model, avatar))
        frames_thread = threading.Thread(target=avatar.process_frames, args=(quit_event, loop, audio, video))
        infer.start()
        frames_thread.start()
        try:
            avatar.audio_stream.run_step()  # 2 idle frames
            self.assertTrue(wait_for(lambda: len(video._queue.items) >= 2))
            avatar.put_msg_txt("a line")    # 4 speech chunks, then the clip's 19 chunks, in this order
            avatar.play_clip(clips.load_clip("default", "abc123"))
            self.assertTrue(avatar.is_speaking())
            self.assertTrue(wait_for(lambda: not avatar.tts.pending()))
            for _ in range(9):
                avatar.audio_stream.run_step()
            self.assertTrue(wait_for(lambda: len(video._queue.items) >= 20 and len(audio._queue.items) >= 40))
            time.sleep(0.2)
        finally:
            quit_event.set()
            infer.join(5)
            frames_thread.join(5)
            loop.call_soon_threadsafe(loop.stop)
            loop_thread.join(5)

        shown = [item[0].to_ndarray(format="bgr24") for item in video._queue.items]
        self.assertEqual(len(shown), 20)
        top = [int(f[2, 2, 0]) for f in shown]  # a pixel well above the stamp

        def changed(i):
            return top[i] != top[i - 1]

        # idle frames 0-1, exact
        self.assertEqual(top[0:2], [idle_value(0), idle_value(1)])
        # speech (inference ran) fades in from idle over CROSSFADE_FRAMES frames
        self.assertTrue(idle_value(1) < top[2] < top[3] < 250)
        # clip frames 4-13 (j = 0..9): a fade from the last frame shown, then the clip's own frames exactly
        self.assertTrue(top[3] < top[4] < clip_value(0))
        fade_end = 4 + CROSSFADE_FRAMES
        self.assertEqual(top[fade_end:14], [clip_value(j) for j in range(CROSSFADE_FRAMES, CLIP_FRAMES)])
        # idle resumes from the clip's place on the loop: loop_start + 10 frames = counter 13
        self.assertNotEqual(top[14], idle_value(13))  # fading from the clip's last frame
        self.assertEqual(top[14 + CROSSFADE_FRAMES], idle_value(13 + CROSSFADE_FRAMES))
        self.assertEqual(avatar.loop_index, LOOP_START + CLIP_FRAMES + 6)
        self.assertGreater(avatar._voiced_until, 0)  # speech and clip audio set the track tail
        self.assertFalse(avatar.is_speaking())
        self.assertEqual(avatar._clip_plays, {})

        # the shared idle frames were never drawn on; the outgoing frames carry the stamp
        self.assertTrue(all(int(f.max()) == idle_value(i) and int(f.min()) == idle_value(i)
                            for i, f in enumerate(avatar.frame_list_cycle)))
        self.assertLess(float(shown[13][H - 6, 8:W - 8].mean()), clip_value(9))  # the darkened box

        # audio: 4 silence, 4 speech, 19 clip chunks (the last padded), then silence
        pcm = [np.frombuffer(bytes(item[0].planes[0])[:CHUNK * 2], np.int16) for item in audio._queue.items]
        self.assertTrue(all(np.all(c == int(0.2 * 32767)) for c in pcm[4:8]))
        self.assertTrue(all(np.any(c != 0) for c in pcm[8:27]))
        self.assertTrue(np.all(pcm[26][160:] == 0))
        self.assertTrue(all(np.all(c == 0) for c in pcm[27:40]))
        events = [item[1] for item in audio._queue.items]
        self.assertEqual(events[8]["status"], "start")
        self.assertEqual(events[26]["status"], "end")
        self.assertTrue(all(e is None for e in events[9:26]))

    def test_clip_starts_where_the_head_was(self):
        """2026-11-11: a clip rendered from loop frame 3 starts while idle shows loop frame 7. The face (a bright
        block that moves 2 px a loop frame) must not jump: the clip starts at the idle face position and
        glides onto its own pose by its last frame, and idle carries on from there."""
        from src.avatars.loop_motion import mirror_index

        def face_x(i):
            return 12 + 2 * i

        def frame_with_face(x):
            f = np.full((H, W, 3), 40, np.uint8)
            f[8:16, x - 3:x + 3] = 200
            return f

        folder = Path(self.tmp.name) / "default" / "glide"
        (folder / "frames").mkdir(parents=True)
        t = np.arange(CLIP_SAMPLES) / SR
        sf.write(str(folder / "audio16k.wav"), (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), SR, subtype="PCM_16")
        for j in range(CLIP_FRAMES):
            cv2.imwrite(str(folder / "frames" / f"{j:06d}.png"), frame_with_face(face_x(mirror_index(IDLE_FRAMES, LOOP_START + j))))
        (folder / "meta.json").write_text(json.dumps({"avatar_id": "test_avatar", "frames": CLIP_FRAMES, "fps": 25,
                                                      "loop_start": LOOP_START}), encoding="utf-8")

        avatar = FakeAvatar(make_config(batch_size=2))
        avatar.frame_list_cycle = [frame_with_face(face_x(i)) for i in range(IDLE_FRAMES)]
        avatar.face_list_cycle = [f[:16, :16].copy() for f in avatar.frame_list_cycle]
        avatar.coord_list_cycle = [(8, 16, face_x(i) - 3, face_x(i) + 3) for i in range(IDLE_FRAMES)]  # Wav2Lip order
        avatar.coord_order = 'yyxx'
        quit_event = threading.Event()
        loop = asyncio.new_event_loop()
        loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
        loop_thread.start()
        video, audio = NS(_queue=Sink()), NS(_queue=Sink())
        avatar.tts.render(quit_event)
        infer = threading.Thread(target=wav2lip.inference, args=(quit_event, avatar.batch_size, avatar.face_list_cycle,
                                 avatar.audio_stream.feat_queue, avatar.audio_stream.output_queue,
                                 avatar.res_frame_queue, fake_model, avatar))
        frames_thread = threading.Thread(target=avatar.process_frames, args=(quit_event, loop, audio, video))
        infer.start()
        frames_thread.start()
        try:
            for _ in range(4):
                avatar.audio_stream.run_step()  # 8 idle frames: loop frames 0..7
            self.assertTrue(wait_for(lambda: len(video._queue.items) >= 8))
            avatar.play_clip(clips.load_clip("default", "glide"))
            self.assertTrue(wait_for(lambda: not avatar.tts.pending()))
            for _ in range(9):
                avatar.audio_stream.run_step()
            self.assertTrue(wait_for(lambda: len(video._queue.items) >= 26))
            time.sleep(0.2)
        finally:
            quit_event.set()
            infer.join(5)
            frames_thread.join(5)
            loop.call_soon_threadsafe(loop.stop)
            loop_thread.join(5)

        shown = [item[0].to_ndarray(format="bgr24") for item in video._queue.items]

        def centre(f):
            # brightness-weighted, so a crossfade between two face positions reads as a point between them
            weight = np.clip(f[8:16, :, 0].astype(float).mean(axis=0) - 40, 0, None)
            return float((weight * (np.arange(W) + 0.5)).sum() / weight.sum())

        xs = [round(centre(f), 2) for f in shown[:26]]
        self.assertEqual(xs[:8], [face_x(i) for i in range(8)])
        clip_x = face_x(LOOP_START)
        self.assertEqual(xs[8], xs[7])  # the clip's first frame shows the face where idle left it (no jump to x 18)
        self.assertNotEqual(xs[8], clip_x)
        # the loop moves the face forward until its turn at loop frame 19, so it must never move back: before
        # the glide the clip start pulled it back 8 px (to loop frame 3) in one crossfade
        self.assertEqual(xs, sorted(xs), xs)
        self.assertLessEqual(max(b - a for a, b in zip(xs, xs[1:])), 4, xs)
        last_clip = 8 + CLIP_FRAMES - 1
        self.assertEqual(xs[last_clip], face_x(mirror_index(IDLE_FRAMES, LOOP_START + CLIP_FRAMES - 1)))  # its own pose


class StampTests(unittest.TestCase):
    def test_scales_with_frame_and_leaves_input_alone(self):
        for h, w in ((450, 450), (960, 720), (720, 540)):
            frame = np.full((h, w, 3), 200, np.uint8)
            out = DisclosureStamp("AI-generated persona, not a real person").apply(frame)
            self.assertTrue(np.all(frame == 200))
            rows = np.where((out != 200).any(axis=(1, 2)))[0]
            cols = np.where((out != 200).any(axis=(0, 2)))[0]
            self.assertGreaterEqual(rows.max() - rows.min(), 14)  # box tall enough to read
            self.assertLessEqual(cols.max() - cols.min(), w)
            self.assertGreater(rows.min(), h * 0.85)               # along the bottom
            self.assertGreater(int((out.min(axis=2) > 230).sum()), 50)  # white text drawn


if __name__ == "__main__":
    unittest.main()
