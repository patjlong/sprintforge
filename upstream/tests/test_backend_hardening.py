"""Backend hardening tests for the SprintForge box (2026-10-14, deploy/ubuntu/CONTRACT.md sections 6 and 9).

Covers: the static-folder guard in create_app, the disclosure stamp by profile, /offer (409 for an unknown
avatar_id on box-like profiles, one slot under one lock), the internal secret middleware, the clip and
voice id rule, the log folder under SF_HOME, and the gateway URL and header of the TTS and ASR engines.
CPU only, no network beyond the loopback test servers.

Run with the backend venv, from upstream/:
    set PYTHONUTF8=1
    .venv\\Scripts\\python.exe -m unittest discover -s tests          (Windows)
    PYTHONUTF8=1 .venv/bin/python -m unittest discover -s tests       (Linux)
"""
import asyncio
import hmac
import io
import json
import os
import subprocess
import sys
import tempfile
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
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from src.avatars import clips
from src.avatars.base import BaseAvatar, DISCLOSURE_TEXT, disclosure_text
from src.server import server
from src.server.routes import webrtc
from src.server.state import state
from src.utils import internal_secret
from src.utils.logging import resolve_log_dir

SECRET = "s3cret-value-for-tests-0123456789abcdef"
ENV_KEYS = ("SF_PROFILE", "SF_INTERNAL_SECRET_FILE", "XDG_RUNTIME_DIR", "SF_HOME", "SF_GATEWAY_URL",
            "POC_TTS_URL", "POC_ASR_URL", "SF_CLIPS_DIR", "SF_DATA_DIR")


class EnvCase(unittest.TestCase):
    """A clean SF_* environment, a scratch folder as the working directory, and the module state restored."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.old_cwd)
        internal_secret._cached = None
        self.addCleanup(setattr, internal_secret, "_cached", None)
        saved = (state.config, state.avatar, dict(state.avatar_streams), state.server_ready)
        self.addCleanup(self.restore_state, saved)

    @staticmethod
    def restore_state(saved):
        state.config, state.avatar, streams, state.server_ready = saved
        state.avatar_streams.clear()
        state.avatar_streams.update(streams)

    def profile(self, name):
        os.environ["SF_PROFILE"] = name

    def write_secret(self, text=SECRET):
        path = self.root / "internal-secret"
        path.write_text(text, encoding="utf-8")
        os.environ["SF_INTERNAL_SECRET_FILE"] = str(path)
        return path

    def make_avatar(self, avatar_id, meta=None):
        folder = self.root / "data" / "avatars" / avatar_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "coords.pkl").write_bytes(b"fixture coordinates")
        for name in ("full_imgs", "face_imgs"):
            (folder / name).mkdir(exist_ok=True)
            (folder / name / "0.png").write_bytes(b"fixture frame")
        if meta is not None:
            (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


# ------------------------------------------------------------------------------ 1. static folder guard
class StaticFolderTests(EnvCase):
    def test_aiohttp_refuses_a_missing_static_folder(self):
        """Why the guard exists: this is the ValueError that crash-looped the service on the box."""
        with self.assertRaises(ValueError):
            web.Application().router.add_static("/", path="web")

    def test_create_app_without_a_web_folder(self):
        self.assertFalse((self.root / "web").exists())
        app = server.create_app()  # used to raise ValueError
        self.assertFalse(any(isinstance(r, web.StaticResource) for r in app.router.resources()))
        self.assertIn("/offer", [r.get_info().get("path") for r in app.router.resources()])

    def test_create_app_mounts_the_web_folder_when_it_exists(self):
        (self.root / "web").mkdir()
        app = server.create_app()
        self.assertTrue(any(isinstance(r, web.StaticResource) for r in app.router.resources()))


# ------------------------------------------------------------------------------ 2. disclosure stamp
class DisclosureTests(EnvCase):
    def test_laptop_profile_stamps_only_synthetic_avatars(self):
        self.make_avatar("pat_avatar_live", {})                   # a real face: no flag
        self.make_avatar("no_meta")                               # no meta.json at all
        self.make_avatar("synthetic_dog", {"synthetic": True})
        self.make_avatar("synthetic_off", {"synthetic": True, "disclosure": False})
        self.make_avatar("synthetic_text", {"synthetic": True, "disclosure": "Cartoon dog"})
        self.make_avatar("loose_flag", {"synthetic": "true"})      # only a real true counts
        self.make_avatar("real_face_but_disclosure_set", {"disclosure": "AI-generated persona, not a real person"})
        for profile in (None, "laptop", "LAPTOP"):
            if profile:
                self.profile(profile)
            with self.subTest(profile=profile):
                self.assertIsNone(disclosure_text("pat_avatar_live"))
                self.assertIsNone(disclosure_text("no_meta"))
                self.assertIsNone(disclosure_text("missing_folder"))
                self.assertIsNone(disclosure_text("loose_flag"))
                self.assertIsNone(disclosure_text("real_face_but_disclosure_set"))
                self.assertIsNone(disclosure_text("synthetic_off"))
                self.assertEqual(disclosure_text("synthetic_dog"), DISCLOSURE_TEXT)
                self.assertEqual(disclosure_text("synthetic_text"), "Cartoon dog")

    def test_box_like_profiles_stamp_unless_disclosure_is_false(self):
        self.make_avatar("plain")
        self.make_avatar("empty_meta", {})
        self.make_avatar("off", {"disclosure": False})
        self.make_avatar("custom", {"disclosure": "  Cartoon dog  "})
        self.make_avatar("blank_text", {"disclosure": "   "})
        self.make_avatar("bad_meta")
        (self.root / "data" / "avatars" / "bad_meta" / "meta.json").write_text("{not json", encoding="utf-8")
        for profile in ("box", "laptop8g", "BOX"):
            self.profile(profile)
            with self.subTest(profile=profile):
                self.assertEqual(disclosure_text("plain"), DISCLOSURE_TEXT)
                self.assertEqual(disclosure_text("empty_meta"), DISCLOSURE_TEXT)
                self.assertEqual(disclosure_text("missing_folder"), DISCLOSURE_TEXT)
                self.assertEqual(disclosure_text("bad_meta"), DISCLOSURE_TEXT)
                self.assertEqual(disclosure_text("blank_text"), DISCLOSURE_TEXT)
                self.assertEqual(disclosure_text("custom"), "Cartoon dog")
                self.assertIsNone(disclosure_text("off"))

    def test_a_real_face_is_never_labelled_on_the_laptop(self):
        """The golden rule: pat_avatar_live on the laptop profile gets no stamp on any frame."""
        self.make_avatar("pat_avatar_live", {"label": "Pat"})
        fake = NS(_stamp=None, avatar_id="pat_avatar_live")
        frame = np.full((48, 64, 3), 200, np.uint8)
        out = BaseAvatar._stamp_frame(fake, frame)
        self.assertIs(out, frame)

    def test_the_stamp_is_drawn_when_the_rule_says_so(self):
        self.make_avatar("synthetic_dog", {"synthetic": True})
        frame = np.full((450, 450, 3), 200, np.uint8)
        out = BaseAvatar._stamp_frame(NS(_stamp=None, avatar_id="synthetic_dog"), frame)
        self.assertIsNot(out, frame)
        self.assertTrue(np.all(frame == 200))
        self.assertTrue((out != 200).any())
        self.profile("box")
        out = BaseAvatar._stamp_frame(NS(_stamp=None, avatar_id="anything"), frame)
        self.assertTrue((out != 200).any())


# ------------------------------------------------------------------------------ 3. /offer
def offer_body(**extra):
    return json.dumps({"sdp": "v=0", "type": "offer", **extra})


class OfferTests(EnvCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        EnvCase.setUp(self)
        state.config = NS(model=NS(type="wav2lip", avatar_id="default_av"), app=NS(max_session=1))
        state.server_ready = True
        state.avatar = None
        state.avatar_streams.clear()
        self.make_avatar("default_av")
        self.make_avatar("other_av")

    @staticmethod
    def offer_app():
        app = web.Application()
        app.router.add_post("/offer", webrtc.offer)
        return app

    async def post_offer(self, client, **extra):
        return await client.post("/offer", data=offer_body(**extra), headers={"Content-Type": "application/json"})

    async def test_unknown_avatar_is_409_on_box_like_profiles(self):
        for profile in ("box", "laptop8g"):
            self.profile(profile)
            async with TestClient(TestServer(self.offer_app())) as client:
                for bad in ("no_such_avatar", "../default_av", "a b", "x" * 80):
                    with self.subTest(profile=profile, avatar_id=bad):
                        response = await self.post_offer(client, avatar_id=bad)
                        self.assertEqual(response.status, 409)
                        self.assertEqual((await response.json())["error"], "unknown avatar")
                self.assertEqual(state.avatar_streams, {})  # a refused offer never held the slot

    async def test_a_non_wav2lip_backend_knows_only_its_default_on_the_box(self):
        self.profile("box")
        state.config.model.type = "musetalk"
        async with TestClient(TestServer(self.offer_app())) as client:
            response = await self.post_offer(client, avatar_id="other_av")
            self.assertEqual(response.status, 409)

    def test_laptop_profile_still_falls_back_to_the_default_avatar(self):
        for profile in (None, "laptop"):
            if profile:
                self.profile(profile)
            self.assertEqual(webrtc._avatar_choice("no_such_avatar"), "default_av")
            self.assertEqual(webrtc._avatar_choice("../default_av"), "default_av")
            self.assertEqual(webrtc._avatar_choice(None), "default_av")
            self.assertEqual(webrtc._avatar_choice("other_av"), "other_av")
            state.config.model.type = "musetalk"
            self.assertEqual(webrtc._avatar_choice("other_av"), "default_av")
            state.config.model.type = "wav2lip"

    def test_box_profile_resolves_known_avatars_and_the_default(self):
        self.profile("box")
        self.assertEqual(webrtc._avatar_choice(None), "default_av")
        self.assertEqual(webrtc._avatar_choice(""), "default_av")
        self.assertEqual(webrtc._avatar_choice("default_av"), "default_av")
        self.assertEqual(webrtc._avatar_choice("other_av"), "other_av")
        with self.assertRaises(webrtc.UnknownAvatar):
            webrtc._avatar_choice("no_such_avatar")

    async def test_a_live_session_is_409(self):
        state.avatar_streams[7] = None
        for profile in ("box", "laptop8g"):
            self.profile(profile)
            with mock.patch.object(webrtc, "_CLOSE_GRACE_S", 0.2):
                async with TestClient(TestServer(self.offer_app())) as client:
                    response = await self.post_offer(client)
                    self.assertEqual(response.status, 409)
                    self.assertEqual((await response.json())["error"], "session already live")
        self.assertEqual(list(state.avatar_streams), [7])

    def test_laptop_profile_has_no_single_session_limit(self):
        self.assertFalse(webrtc._single_session())
        self.profile("laptop")
        self.assertFalse(webrtc._single_session())
        self.profile("box")
        self.assertTrue(webrtc._single_session())

    async def test_two_offers_waiting_for_the_slot_let_only_one_in(self):
        """An old session is closing; two offers wait for its slot. Exactly one gets it, under the lock."""
        self.profile("box")
        state.avatar_streams[111] = None
        winner_holds = 1.0

        def slow_failure(*args):
            time.sleep(winner_holds)  # the winner is still setting up while the loser's wait runs out
            raise RuntimeError("stop here, the test needs no WebRTC")

        async def free_the_slot():
            await asyncio.sleep(0.1)
            state.remove_session(111)

        with mock.patch.object(webrtc, "_CLOSE_GRACE_S", 0.6), mock.patch.object(webrtc, "create_avatar", slow_failure):
            async with TestClient(TestServer(self.offer_app())) as client:
                with self.assertLogs("aiohttp.server", level="ERROR"):  # the winner's RuntimeError becomes a 500
                    first, second, _ = await asyncio.gather(
                        self.post_offer(client), self.post_offer(client), free_the_slot())
        self.assertEqual(sorted([first.status, second.status]), [409, 500])
        self.assertEqual(state.avatar_streams, {})  # the failed winner freed its slot

    async def test_the_slot_check_and_the_add_are_one_step_under_one_lock(self):
        self.profile("box")
        lock = webrtc._slot_lock()
        self.assertIs(lock, webrtc._slot_lock())
        self.assertIsInstance(lock, asyncio.Lock)
        await lock.acquire()  # somebody else holds the lock: the offer must wait, not slip past it
        try:
            with mock.patch.object(webrtc, "create_avatar", side_effect=RuntimeError("stop")):
                async with TestClient(TestServer(self.offer_app())) as client:
                    pending = asyncio.ensure_future(self.post_offer(client))
                    await asyncio.sleep(0.3)
                    self.assertFalse(pending.done())
                    self.assertEqual(state.avatar_streams, {})
                    lock.release()
                    with self.assertLogs("aiohttp.server", level="ERROR"):
                        response = await pending
                    self.assertEqual(response.status, 500)  # it got in once the lock was free
        finally:
            if lock.locked():
                lock.release()


# ------------------------------------------------------------------------------ 4. internal secret
class InternalSecretTests(EnvCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        EnvCase.setUp(self)
        state.config = NS(model=NS(type="wav2lip", avatar_id="default_av"), app=NS(max_session=1))
        state.avatar_streams.clear()
        state.server_ready = True

    async def status(self, app, method, path, headers=None, body=None):
        async with TestClient(TestServer(app)) as client:
            response = await client.request(method, path, headers=headers, data=body)
            return response.status

    async def test_box_profile_needs_the_header_on_everything_but_get_health(self):
        self.profile("box")
        self.write_secret()
        app = server.create_app()
        good = {internal_secret.HEADER: SECRET}
        async with TestClient(TestServer(app)) as client:
            self.assertEqual((await client.get("/health")).status, 200)
            self.assertEqual((await client.get("/health", headers={internal_secret.HEADER: "wrong"})).status, 200)
            for method, path in (("POST", "/offer"), ("POST", "/play_clip"), ("POST", "/human"), ("POST", "/is_speaking"),
                                 ("GET", "/download/x.mp4"), ("GET", "/"), ("GET", "/nothing-here"), ("POST", "/health"),
                                 ("HEAD", "/health")):
                with self.subTest(path=path, method=method):
                    for headers in (None, {internal_secret.HEADER: "wrong"}, {internal_secret.HEADER: SECRET[:-1]},
                                    {internal_secret.HEADER: SECRET + "x"}, {internal_secret.HEADER: ""}):
                        response = await client.request(method, path, headers=headers)
                        self.assertEqual(response.status, 403)
                        if method != "HEAD":
                            self.assertEqual((await response.json())["error"], "forbidden")
            # the right header reaches the handler: /play_clip answers 400 to an empty body
            self.assertEqual((await client.post("/play_clip", headers=good)).status, 400)
            # and /offer answers its own 409 for an unknown avatar
            response = await client.post("/offer", data=offer_body(avatar_id="nope"), headers=good)
            self.assertEqual(response.status, 409)
            self.assertEqual((await response.json())["error"], "unknown avatar")

    async def test_laptop8g_profile_needs_the_header_too(self):
        self.profile("laptop8g")
        self.write_secret()
        app = server.create_app()
        self.assertEqual(await self.status(app, "POST", "/play_clip"), 403)
        self.assertEqual(await self.status(app, "GET", "/health"), 200)

    async def test_a_missing_secret_file_fails_closed(self):
        self.profile("box")
        os.environ["SF_INTERNAL_SECRET_FILE"] = str(self.root / "no-such-file")
        with self.assertLogs("src.utils.logging", level="ERROR") as logs:
            app = server.create_app()
        self.assertIn("missing or empty", "\n".join(logs.output))
        async with TestClient(TestServer(app)) as client:
            self.assertEqual((await client.get("/health")).status, 200)
            # no header value can match a secret that does not exist, not even an empty or a made-up one
            for value in (None, "", "None", "null", SECRET):
                headers = {internal_secret.HEADER: value} if value is not None else None
                self.assertEqual((await client.post("/play_clip", headers=headers)).status, 403)

    async def test_an_empty_secret_file_fails_closed(self):
        self.profile("box")
        self.write_secret("  \n")
        with self.assertLogs("src.utils.logging", level="ERROR"):
            app = server.create_app()
        self.assertEqual(await self.status(app, "POST", "/play_clip", {internal_secret.HEADER: ""}), 403)
        self.assertEqual(await self.status(app, "GET", "/health"), 200)

    async def test_a_secret_file_with_a_trailing_newline_is_accepted(self):
        self.profile("box")
        self.write_secret(SECRET + "\n")
        app = server.create_app()
        self.assertEqual(await self.status(app, "POST", "/play_clip", {internal_secret.HEADER: SECRET}), 400)

    async def test_laptop_profile_installs_no_middleware(self):
        self.write_secret()  # even a configured file changes nothing on the laptop profile
        self.assertEqual(internal_secret.middlewares(), [])
        app = server.create_app()
        self.assertEqual(await self.status(app, "POST", "/play_clip"), 400)  # reaches the handler with no header
        self.profile("laptop")
        self.assertEqual(internal_secret.middlewares(), [])

    async def test_the_comparison_is_constant_time_and_survives_odd_input(self):
        self.profile("box")
        self.write_secret()
        with mock.patch.object(internal_secret.hmac, "compare_digest", wraps=hmac.compare_digest) as compare:
            app = server.create_app()
            self.assertEqual(await self.status(app, "POST", "/play_clip", {internal_secret.HEADER: SECRET}), 400)
            self.assertTrue(compare.called)
        self.assertFalse(internal_secret.matches("café", "cafe"))
        self.assertFalse(internal_secret.matches("\udcff", SECRET))
        self.assertFalse(internal_secret.matches(None, SECRET))
        self.assertFalse(internal_secret.matches("", ""))
        self.assertTrue(internal_secret.matches(SECRET, SECRET))

    async def test_a_refusal_is_logged_without_any_header_value(self):
        self.profile("box")
        self.write_secret()
        app = server.create_app()
        async with TestClient(TestServer(app)) as client:
            with self.assertLogs("src.utils.logging", level="WARNING") as logs:
                response = await client.post("/play_clip", headers={internal_secret.HEADER: "attacker-guess-123"})  # gitleaks:allow synthetic test fixture
        self.assertEqual(response.status, 403)
        text = " | ".join(logs.output)
        self.assertIn("refused POST /play_clip", text)
        self.assertNotIn("attacker-guess-123", text)
        self.assertNotIn(SECRET, text)

    def test_the_secret_file_path(self):
        os.environ["XDG_RUNTIME_DIR"] = str(self.root / "run")
        self.assertEqual(internal_secret.secret_file(), str(self.root / "run" / "sprintforge" / "internal-secret"))
        os.environ["SF_INTERNAL_SECRET_FILE"] = str(self.root / "elsewhere")
        self.assertEqual(internal_secret.secret_file(), str(self.root / "elsewhere"))

    @unittest.skipIf(hasattr(os, "getuid"), "on Linux /run/user/<uid> may exist")
    def test_the_secret_file_path_falls_back_to_sf_home_run(self):
        self.assertEqual(internal_secret.secret_file(), "")
        os.environ["SF_HOME"] = str(self.root / "sf")
        self.assertEqual(internal_secret.secret_file(), str(self.root / "sf" / "run" / "sprintforge" / "internal-secret"))

    def test_headers_for_calls_to_the_gateway(self):
        self.assertEqual(internal_secret.headers(), {})                       # laptop profile
        self.write_secret()
        self.assertEqual(internal_secret.headers(), {})                       # still the laptop profile
        self.profile("box")
        self.assertEqual(internal_secret.headers(), {"X-SF-Internal": SECRET})
        internal_secret._cached = None
        os.environ["SF_INTERNAL_SECRET_FILE"] = str(self.root / "gone")
        self.assertEqual(internal_secret.headers(), {})                       # no file: nothing to send


# ------------------------------------------------------------------------------ 5. clip and voice ids
def write_mini_clip(root, voice, clip_id):
    folder = Path(root) / voice / clip_id
    (folder / "frames").mkdir(parents=True)
    sf.write(str(folder / "audio16k.wav"), np.full(1600, 0.1, np.float32), 16000, subtype="PCM_16")
    for j in range(3):
        cv2.imwrite(str(folder / "frames" / f"{j:06d}.png"), np.full((8, 8, 3), 50 + j, np.uint8))
    (folder / "meta.json").write_text(json.dumps({"fps": 25}), encoding="utf-8")


class ClipIdTests(EnvCase):
    def test_accepted_ids(self):
        for value in ("abc", "am_michael", "filler-okay", "a.b", "v1.2.3", "e0a1b2c3d4e5f6a7b8c9", "x.", "A" * 64, "a-b_c.d"):
            with self.subTest(value=value):
                self.assertTrue(clips.valid_id(value))

    def test_rejected_ids(self):
        for value in ("", ".", "..", "...", ".hidden", ".a", "a..b", "a...b", "..a", "a..", "../x", "a/b", "a\\b", "a b",
                      "a:b", "A" * 65, "café", "a\x00b", "a\nb", None, 5, b"abc", ["a"]):
            with self.subTest(value=value):
                self.assertFalse(clips.valid_id(value))

    def test_a_dotted_voice_loads_and_traversal_does_not(self):
        os.environ["SF_CLIPS_DIR"] = str(self.root / "clips")
        write_mini_clip(self.root / "clips", "en.v2", "line.1")
        clips._cache.clear()
        self.addCleanup(clips._cache.clear)
        loaded = clips.load_clip("en.v2", "line.1")
        self.assertEqual(loaded.key, "en.v2/line.1")
        for voice, clip in (("..", "line.1"), ("en.v2", ".."), (".", "."), ("en.v2/..", "line.1"), (".hidden", "line.1")):
            with self.subTest(voice=voice, clip=clip):
                with self.assertRaises(clips.ClipNotFound):
                    clips.load_clip(voice, clip)


# ------------------------------------------------------------------------------ 6. log folder
class LogFolderTests(EnvCase):
    def test_resolve_log_dir(self):
        self.assertEqual(resolve_log_dir(), "logs")
        os.environ["SF_HOME"] = "   "
        self.assertEqual(resolve_log_dir(), "logs")
        os.environ["SF_HOME"] = str(self.root / "sf")
        self.assertEqual(resolve_log_dir(), os.path.join(str(self.root / "sf"), "logs"))

    def run_import(self, workdir, **env):
        full = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
        full.update(env, PYTHONPATH=str(UPSTREAM), PYTHONUTF8="1")
        subprocess.run([sys.executable, "-c", "import src.utils.logging as m; m.logger.info('x')"],
                       cwd=str(workdir), env=full, check=True, timeout=60)

    def test_the_log_file_lands_under_sf_home_when_it_is_set(self):
        work, home = self.root / "work", self.root / "home"
        work.mkdir()
        self.run_import(work, SF_HOME=str(home))
        self.assertEqual(len(list((home / "logs").glob("linly-talker-stream_*.log"))), 1)
        self.assertFalse((work / "logs").exists())

    def test_the_log_file_stays_in_the_working_directory_otherwise(self):
        work = self.root / "work2"
        work.mkdir()
        self.run_import(work)
        self.assertEqual(len(list((work / "logs").glob("linly-talker-stream_*.log"))), 1)


# ------------------------------------------------------------------------------ 7. gateway engines
class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class GatewayEngineTests(EnvCase):
    def capture_tts(self):
        import src.tts.engines.gateway as gateway
        buf = io.BytesIO()
        sf.write(buf, np.full(640, 0.1, np.float32), 16000, format="WAV", subtype="PCM_16")
        seen = []

        def fake_urlopen(request, timeout=0):
            seen.append(request)
            return FakeResponse(buf.getvalue())

        config = NS(audio=NS(fps=50), tts=NS(ref_file="default"))
        tts = gateway.GatewayTTS(config, NS(put_audio_frame=lambda chunk, ep: None))
        with mock.patch.object(gateway.urllib.request, "urlopen", fake_urlopen):
            tts.txt_to_audio(("a short line", {}))
        return tts, seen

    def capture_asr(self):
        import src.asr.engines.gateway as gateway
        seen = []

        def fake_urlopen(request, timeout=0):
            seen.append(request)
            return FakeResponse(json.dumps({"text": "hello", "seconds": 0.1, "audio_seconds": 1}).encode())

        asr = gateway.GatewayASR()
        with mock.patch.object(gateway.urllib.request, "urlopen", fake_urlopen):
            result = asr.transcribe(b"RIFFfake")
        return asr, seen, result

    def test_tts_url_order(self):
        import src.tts.engines.gateway as gateway
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:38100/tts")
        os.environ["SF_GATEWAY_URL"] = "http://127.0.0.1:48100/"
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:48100/tts")
        os.environ["POC_TTS_URL"] = "http://127.0.0.1:9/say"
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:9/say")
        os.environ["POC_TTS_URL"] = "  "
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:48100/tts")

    def test_asr_url_order(self):
        import src.asr.engines.gateway as gateway
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:38100/asr")
        os.environ["SF_GATEWAY_URL"] = "http://127.0.0.1:48100"
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:48100/asr")
        os.environ["POC_ASR_URL"] = "http://127.0.0.1:9/listen"
        self.assertEqual(gateway.gateway_url(), "http://127.0.0.1:9/listen")

    def test_tts_sends_the_header_only_when_the_secret_is_active(self):
        _, seen = self.capture_tts()                                  # laptop profile
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0].get_header("X-sf-internal"))
        self.assertEqual(seen[0].get_header("Content-type"), "application/json")
        self.profile("box")
        self.write_secret()
        _, seen = self.capture_tts()
        self.assertEqual(seen[0].get_header("X-sf-internal"), SECRET)
        self.assertEqual(seen[0].get_header("Content-type"), "application/json")

    def test_asr_sends_the_header_only_when_the_secret_is_active(self):
        _, seen, result = self.capture_asr()
        self.assertEqual(result["text"], "hello")
        self.assertIsNone(seen[0].get_header("X-sf-internal"))
        self.profile("laptop8g")
        self.write_secret()
        _, seen, _result = self.capture_asr()
        self.assertEqual(seen[0].get_header("X-sf-internal"), SECRET)
        self.assertEqual(seen[0].get_header("Content-type"), "application/octet-stream")

    def test_the_engines_follow_sf_gateway_url(self):
        os.environ["SF_GATEWAY_URL"] = "http://127.0.0.1:48100"
        tts, seen = self.capture_tts()
        self.assertEqual(seen[0].full_url, "http://127.0.0.1:48100/tts")
        asr, seen, _ = self.capture_asr()
        self.assertEqual(seen[0].full_url, "http://127.0.0.1:48100/asr")


if __name__ == "__main__":
    unittest.main()
