"""Checks for controller/selftest.py: python controller/tests/test_selftest.py (unittest; needs aiohttp).

A fake edge (aiohttp, in its own thread and loop, on a free 486xx port of 127.0.0.1) answers the student routes
the self-test uses, and a fake peer stands in for aiortc: 25 fps video frames and audio frames that are loud while
the fake edge says the avatar speaks. The self-test itself runs for real through main() (or SelfTest.run for the
interrupt case), with its waits shortened. Covers the pass path, the JSON schema, the check names and order, the
exit codes 0, 1 and 2, stop-at-first-meaningful-failure with "not run" for the rest, the session ended and the
peer closed on every path (failure, timeout, interrupt), the X-SprintForge header on every POST, student routes
only, the fixed label and answers, the --progress line format and rate, and (when aioice imports) the
client-only loopback candidate patch. Also: an /is_speaking that fails or is malformed after the speech started
never counts as false (a turn cannot pass without proving the speech ended), and video that runs and then freezes
fails video_rate (the rate is measured to the end of the last spoken turn, and a stale newest frame is a stall).
Nothing here plays audio or reaches a real service.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import signal
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import selftest  # noqa: E402

try:
    from PIL import Image
except ImportError:  # frames are then not saved; the frame tests skip
    Image = None

STUDENT_ROUTES = {("GET", "/__sf/live/status"), ("GET", "/__sf/selftest/setup"), ("POST", "/offer"),
                  ("GET", "/gw/interview/consent"),
                  ("POST", "/is_speaking"), ("POST", "/__sf/selftest/start"), ("POST", "/gw/interview/answer"),
                  ("POST", "/gw/interview/end")}
PROGRESS_KEYS = {"t", "check", "state", "done", "total", "frames", "fps", "audio_level"}
FAST = {"READY_S": 1.5, "STATUS_POLL_S": 0.05, "OFFER_S": 2.0, "SPEAK_S": 3.0, "REPLY_S": 3.0, "SPEAK_POLL_S": 0.05,
        "FRAME_DELAY_S": 0.2, "PROGRESS_TICK_S": 0.2}


def free_port() -> int:
    for port in range(48600, 48700):
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no free port in 48600-48699")


class FakeEdge:
    """The student routes of the edge, with an avatar that speaks for SPEAK_FOR seconds after each turn's POST."""

    LATENCY, SPEAK_FOR, ANSWER_DELAY = 0.1, 0.6, 0.15

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.ready_after = 0          # status polls that answer "not ready" first
        self.backend_up = True
        self.setup_status = 200
        self.offer_status = 200
        self.answer_status = 200
        self.done_after: int | None = None   # answers until done: true
        self.speaks = True
        self.speak_forever = False
        self.reply_speak_for: float | None = None   # answer replies speak this long (default SPEAK_FOR)
        self.after_speech: str | None = None   # how /is_speaking answers once the speech is over: "500", "malformed", "string"
        self.flaky_polls = 0          # the first N /is_speaking answers once the speech is over are 500s, then real ones
        self.size = (720, 960)
        self.speak_from = self.speak_until = 0.0
        self.answers = 0
        self.ended = 0
        self.status_polls = 0
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        if not self.ready.wait(10):
            raise RuntimeError("fake edge did not start")

    # speaking, shared with the fake peer (same process, monotonic clock)
    def speaking(self) -> bool:
        now = time.monotonic()
        return self.speak_from <= now < self.speak_until

    def _turn(self, reply: bool = False) -> None:
        if not self.speaks:
            return
        length = self.reply_speak_for if reply and self.reply_speak_for is not None else self.SPEAK_FOR
        self.speak_from = time.monotonic() + self.LATENCY
        self.speak_until = float("inf") if self.speak_forever else self.speak_from + length

    async def handler(self, request: web.Request) -> web.StreamResponse:
        raw = await request.read()
        body = json.loads(raw) if raw else None
        self.requests.append({"method": request.method, "path": request.path, "header": request.headers.get("X-SprintForge"),
                              "body": body})
        key = (request.method, request.path)
        if request.method == "POST" and request.headers.get("X-SprintForge") != "1":
            return web.json_response({"ok": False, "error": "missing header"}, status=403)
        if key == ("GET", "/__sf/live/status"):
            self.status_polls += 1
            ready = self.status_polls > self.ready_after
            return web.json_response({"available": True, "gateway": True, "backend": ready and self.backend_up,
                                      "ollama": True})
        if key == ("GET", "/__sf/selftest/setup"):
            if self.setup_status != 200:
                return web.json_response({"error": "broken"}, status=self.setup_status)
            return web.json_response({"revision": "synthetic-setup-revision", "questions": 3, "avatar": {"id": "prof_duke", "name": "Professor Duke", "render": "lipsync",
                                                                 "backend_avatar_id": "prof_duke", "status": "ready"}})
        if key == ("GET", "/gw/interview/consent"):
            return web.json_response({"version": "synthetic-test-consent"})
        if key == ("POST", "/offer"):
            if self.offer_status != 200:
                return web.json_response({"error": "session already live"}, status=self.offer_status)
            return web.json_response({"sdp": "v=0 answer", "type": "answer", "sessionid": 424242})
        if key == ("POST", "/is_speaking"):
            over = self.speak_until > 0 and not self.speaking() and time.monotonic() >= self.speak_until
            if over and self.after_speech == "500":
                return web.json_response({"error": "boom"}, status=500)
            if over and self.after_speech == "malformed":
                return web.json_response({"code": 0})
            if over and self.after_speech == "string":
                return web.json_response({"code": 0, "data": "false"})
            if over and self.flaky_polls > 0:
                self.flaky_polls -= 1
                return web.json_response({"error": "boom"}, status=500)
            return web.json_response({"code": 0, "data": self.speaking()})
        if key == ("POST", "/__sf/selftest/start"):
            self._turn()
            await asyncio.sleep(self.ANSWER_DELAY)
            return web.json_response({"session_id": "20261015-120000-abcd", "status": "active", "done": False,
                                      "question_total": 3, "utterance": "BANK-QUESTION-TEXT"})
        if key == ("POST", "/gw/interview/answer"):
            if self.answer_status != 200:
                return web.json_response({"error": "boom"}, status=self.answer_status)
            self.answers += 1
            self._turn(reply=True)
            await asyncio.sleep(self.ANSWER_DELAY)
            done = self.done_after is not None and self.answers >= self.done_after
            return web.json_response({"session_id": "20261015-120000-abcd", "status": "done" if done else "active",
                                      "done": done, "utterance": "BANK-QUESTION-TEXT"})
        if key == ("POST", "/gw/interview/end"):
            self.ended += 1
            return web.json_response({"session_id": "20261015-120000-abcd", "status": "done", "done": True})
        return web.json_response({"error": "not a student route"}, status=403)

    def _serve(self) -> None:
        asyncio.set_event_loop(self.loop)
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self.handler)
        self.server = TestServer(app, host="127.0.0.1", port=self.port)
        self.loop.run_until_complete(self.server.start_server())
        self.ready.set()
        self.loop.run_forever()
        self.loop.run_until_complete(self.server.close())
        self.loop.close()

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)

    def posts(self, path: str) -> list[dict]:
        return [r for r in self.requests if r["method"] == "POST" and r["path"] == path]


class FakePeer:
    """Stands in for AiortcPeer: after accept(), 25 fps video and 20 ms audio frames, loud while the edge speaks."""

    instances: list["FakePeer"] = []

    def __init__(self, media: selftest.Media, edge: FakeEdge, frames: bool = True,
                 freeze_after: float | None = None) -> None:
        self.media, self.edge, self.frames = media, edge, frames
        self.freeze_after = freeze_after   # the video stops this many seconds after accept(); the audio goes on
        self.closed = False
        self.tasks: list[asyncio.Task] = []
        FakePeer.instances.append(self)

    async def offer(self) -> dict:
        return {"sdp": "v=0 offer", "type": "offer"}

    async def accept(self, answer: dict) -> None:
        assert answer["type"] == "answer"
        if self.frames:
            self.tasks = [asyncio.ensure_future(self._video()), asyncio.ensure_future(self._audio())]

    async def _video(self) -> None:
        width, height = self.edge.size
        image = (lambda: Image.new("RGB", (width, height), (69, 0, 132))) if Image is not None else None
        start, n = time.monotonic(), 0
        while True:
            if self.freeze_after is not None and time.monotonic() - start >= self.freeze_after:
                return   # frozen: no more frames
            self.media.on_video(width, height, image)
            n += 1
            await asyncio.sleep(max(0.0, start + n * 0.04 - time.monotonic()))   # paced: 25 fps on any timer

    async def _audio(self) -> None:
        start, n = time.monotonic(), 0
        while True:
            self.media.on_audio(0.2 if self.edge.speaking() else 0.0)
            n += 1
            await asyncio.sleep(max(0.0, start + n * 0.02 - time.monotonic()))

    async def close(self) -> None:
        self.closed = True
        for task in self.tasks:
            task.cancel()


class SelfTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.edge = FakeEdge()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "secret").write_text("synthetic-selftest-secret")
        FakePeer.instances.clear()
        self.patches = [mock.patch.object(selftest, name, value) for name, value in FAST.items()]
        self.patches.append(mock.patch.dict(os.environ, {"SF_INTERNAL_SECRET_FILE": str(self.dir / "secret")}))
        self.patches.append(mock.patch.object(selftest, "load_media_stack", lambda: None))
        self.patches.append(mock.patch.object(selftest, "make_peer", lambda media: FakePeer(media, self.edge)))
        for patch in self.patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in reversed(self.patches):
            patch.stop()
        self.edge.stop()
        self.tmp.cleanup()

    def run_main(self, *extra: str, base: str | None = None) -> tuple[int, dict, list[dict], str]:
        out, err = io.StringIO(), io.StringIO()
        argv = ["--base", base or self.edge.base, "--json", str(self.dir / "st.json"), "--frames", str(self.dir / "frames"),
                "--progress", *extra]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = selftest.main(argv)
        result = json.loads((self.dir / "st.json").read_text(encoding="utf-8"))
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        return code, result, lines, err.getvalue()

    def check(self, result: dict, name: str) -> dict:
        return next(c for c in result["checks"] if c["name"] == name)

    def assert_schema(self, result: dict) -> None:
        self.assertEqual(result["schema"], 1)
        self.assertEqual([c["name"] for c in result["checks"]], list(selftest.CHECKS))
        for check in result["checks"]:
            self.assertEqual(set(check), {"name", "ok", "detail", "seconds"})
            self.assertIn(check["ok"], (True, False, None))
            self.assertIsInstance(check["detail"], str)
            self.assertIsInstance(check["seconds"], (int, float))
            if check["ok"] is None:
                self.assertEqual(check["detail"], "not run")
        self.assertEqual(set(result["metrics"]), {"first_frame_s", "fps", "frames", "size", "audio_frames", "loud_frames",
                                                  "turn_latency_s"})
        self.assertIsInstance(result["frames"], list)
        self.assertLessEqual(len(result["frames"]), 3)
        self.assertIsInstance(result["warnings"], list)
        self.assertTrue(all(isinstance(w, str) for w in result["warnings"]))
        self.assertIsInstance(result["pass"], bool)

    def assert_contract_requests(self) -> None:
        for request in self.edge.requests:
            self.assertIn((request["method"], request["path"]), STUDENT_ROUTES)
            if request["method"] == "POST":
                self.assertEqual(request["header"], "1")

    def assert_progress(self, lines: list[dict]) -> None:
        self.assertTrue(lines)
        for line in lines:
            self.assertEqual(set(line), PROGRESS_KEYS)
            self.assertIn(line["state"], ("running", "ok", "fail", "warn"))
            self.assertIn(line["check"], selftest.CHECKS)
            self.assertEqual(line["total"], len(selftest.CHECKS))
            self.assertLessEqual(line["done"], line["total"])
            self.assertTrue(0.0 <= line["audio_level"] <= 1.0)
            self.assertIsInstance(line["frames"], int)
        times = [line["t"] for line in lines]
        self.assertEqual(times, sorted(times))
        self.assertLessEqual(max(b - a for a, b in zip(times, times[1:])), 1.0)   # at least once per second

    # ---------------------------------------------------------------- pass
    def test_pass_end_to_end(self) -> None:
        code, result, lines, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assert_schema(result)
        self.assertTrue(result["pass"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["warnings"], [])
        self.assertNotIn("warn", [l["state"] for l in lines])
        self.assertTrue(all(c["ok"] is True for c in result["checks"]))
        metrics = result["metrics"]
        self.assertEqual(metrics["size"], [720, 960])
        self.assertGreaterEqual(metrics["fps"], 20)
        self.assertGreater(metrics["loud_frames"], 3 * selftest.LOUD_MIN_PER_TURN)
        self.assertGreater(metrics["audio_frames"], metrics["loud_frames"])
        self.assertIsNotNone(metrics["first_frame_s"])
        self.assertEqual(len(metrics["turn_latency_s"]), 3)
        for latency in metrics["turn_latency_s"]:
            self.assertGreaterEqual(latency, 0.0)
            self.assertLess(latency, 1.0)
        self.assert_progress(lines)
        for name in selftest.CHECKS:
            self.assertIn({"check": name, "state": "ok"}, [{"check": l["check"], "state": l["state"]} for l in lines])
        self.assertEqual(lines[-1]["done"], 8)
        self.assertNotIn("BANK-QUESTION-TEXT", err)
        self.assertNotIn("BANK-QUESTION-TEXT", json.dumps(result))
        self.assertTrue(FakePeer.instances[0].closed)
        self.assertEqual(self.edge.ended, 1)

    @unittest.skipIf(Image is None, "PIL is not installed")
    def test_frames_are_jpegs_of_the_video(self) -> None:
        code, result, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertEqual(result["frames"], ["frame-1-idle.jpg", "frame-2-question.jpg", "frame-3-reply.jpg"])
        for name in result["frames"]:
            data = (self.dir / "frames" / name).read_bytes()
            self.assertEqual(data[:2], b"\xff\xd8")
            with Image.open(self.dir / "frames" / name) as image:
                self.assertEqual(image.size, (720, 960))
        self.assertEqual(sorted(p.name for p in (self.dir / "frames").iterdir()), sorted(result["frames"]))

    def test_requests_follow_the_contract(self) -> None:
        code, _, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assert_contract_requests()
        start = self.edge.posts("/__sf/selftest/start")
        self.assertEqual(len(start), 1)
        self.assertEqual(start[0]["body"]["backend_session"], 424242)
        self.assertEqual(start[0]["body"]["setup_revision"], "synthetic-setup-revision")
        self.assertEqual(start[0]["body"]["student_label"], "Setup self-test")
        self.assertEqual(start[0]["body"]["consent"]["document_version"], "synthetic-test-consent")
        self.assertTrue(start[0]["body"]["consent"]["start_confirmed"])
        answers = self.edge.posts("/gw/interview/answer")
        self.assertEqual([a["body"]["text"] for a in answers], list(selftest.SAMPLE_ANSWERS))
        self.assertTrue(all(a["body"]["session_id"] == "20261015-120000-abcd" for a in answers))
        self.assertEqual(self.edge.posts("/offer")[0]["body"]["avatar_id"], "prof_duke")
        self.assertEqual(len(self.edge.posts("/gw/interview/end")), 1)
        for text in selftest.SAMPLE_ANSWERS:
            self.assertNotIn(chr(0x2014), text)   # no em dash
            self.assertNotIn(chr(0x2013), text)   # no en dash

    def test_without_json_or_progress_prints_the_report(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = selftest.main(["--base", self.edge.base])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["pass"])

    # ---------------------------------------------------------------- failures (exit 1)
    def test_min_fps_too_high_fails_only_the_rate(self) -> None:
        code, result, lines, _ = self.run_main("--min-fps", "200")
        self.assertEqual(code, 1)
        self.assert_schema(result)
        self.assertFalse(result["pass"])
        rate = self.check(result, "video_rate")
        self.assertFalse(rate["ok"])
        self.assertIn("below 200 fps", rate["detail"])
        self.assertTrue(all(c["ok"] for c in result["checks"] if c["name"] != "video_rate"))
        self.assertEqual(lines[-1]["check"], "video_rate")
        self.assertEqual(lines[-1]["state"], "fail")

    def test_wrong_size_on_prof_duke_fails_the_rate(self) -> None:
        self.edge.size = (640, 480)
        code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("720x960 expected on prof_duke", self.check(result, "video_rate")["detail"])

    def test_video_that_runs_and_then_freezes_fails_the_rate(self) -> None:
        # The video runs 0.8 s, then stops while the avatar goes on speaking. Measured from the first frame to the
        # last, those frames were a clean 25 fps and the old check passed; measured to the end of the last spoken
        # turn the rate collapses, and the stale newest frame is named as a stall.
        with mock.patch.object(selftest, "make_peer", lambda media: FakePeer(media, self.edge, freeze_after=0.8)), \
                mock.patch.object(selftest, "STALL_S", 0.5):
            code, result, lines, err = self.run_main()
        self.assertEqual(code, 1, err)
        self.assert_schema(result)
        rate = self.check(result, "video_rate")
        self.assertFalse(rate["ok"])
        self.assertIn("the video froze", rate["detail"])
        self.assertIn("while the avatar was speaking (limit 0.5 s)", rate["detail"])
        self.assertIn("below 20 fps", rate["detail"])
        self.assertLess(result["metrics"]["fps"], 20)
        self.assertTrue(all(c["ok"] for c in result["checks"] if c["name"] != "video_rate"))
        self.assertEqual((lines[-1]["check"], lines[-1]["state"]), ("video_rate", "fail"))

    def test_a_freeze_the_stall_rule_has_not_caught_yet_still_fails_on_the_rate(self) -> None:
        # With the real 3 s stall limit this short run never sees a stale frame, but the window rate alone fails it.
        with mock.patch.object(selftest, "make_peer", lambda media: FakePeer(media, self.edge, freeze_after=0.8)):
            code, result, _, err = self.run_main()
        self.assertEqual(code, 1, err)
        rate = self.check(result, "video_rate")
        self.assertFalse(rate["ok"])
        self.assertIn("below 20 fps", rate["detail"])
        self.assertNotIn("the video froze", rate["detail"])
        self.assertTrue(all(c["ok"] for c in result["checks"] if c["name"] != "video_rate"))

    def test_is_speaking_that_keeps_failing_after_speech_does_not_pass(self) -> None:
        for mode, said in (("500", "answered 500"), ("malformed", "answered 200 without a plain true or false"),
                           ("string", "answered 200 without a plain true or false")):
            with self.subTest(mode=mode):
                self.edge.after_speech = mode
                with mock.patch.object(selftest, "SPEAK_S", 1.2), mock.patch.object(selftest, "REPLY_S", 1.2):
                    code, result, _, err = self.run_main()
                self.assertEqual(code, 1, err)
                first = self.check(result, "first_question")
                self.assertFalse(first["ok"])
                self.assertIn("could not confirm that speech ended", first["detail"])
                self.assertIn(said, first["detail"])
                answers = self.check(result, "typed_answers")
                self.assertFalse(answers["ok"])
                self.assertIn("could not confirm that speech ended", answers["detail"])
                self.assertTrue(self.check(result, "exam_end")["ok"])

    def test_a_few_failed_is_speaking_answers_after_speech_are_retried(self) -> None:
        self.edge.flaky_polls = 3
        code, result, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.edge.flaky_polls, 0)   # all three were used up inside the first turn
        self.assertTrue(all(c["ok"] is True for c in result["checks"]))

    def test_services_never_ready_stops_the_run(self) -> None:
        self.edge.backend_up = False
        code, result, lines, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assert_schema(result)
        status = self.check(result, "live_status")
        self.assertFalse(status["ok"])
        self.assertIn("backend down", status["detail"])
        self.assertTrue(all(c["ok"] is None for c in result["checks"][1:]))
        self.assertFalse([r for r in self.edge.requests if r["method"] == "POST"])
        self.assertEqual({l["check"] for l in lines}, {"live_status"})

    def test_ready_after_a_few_polls(self) -> None:
        self.edge.ready_after = 3
        code, result, _, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("ready after", self.check(result, "live_status")["detail"])

    def test_setup_error_stops_the_run(self) -> None:
        self.edge.setup_status = 500
        code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("answered 500", self.check(result, "setup_avatar")["detail"])
        self.assertTrue(all(c["ok"] is None for c in result["checks"][2:]))
        self.assertFalse(FakePeer.instances)

    def test_offer_409_stops_and_closes_the_peer(self) -> None:
        self.edge.offer_status = 409
        code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        offer = self.check(result, "offer_video")
        self.assertFalse(offer["ok"])
        self.assertIn("409", offer["detail"])
        self.assertIn("session already live", offer["detail"])
        self.assertTrue(all(c["ok"] is None for c in result["checks"][3:]))
        self.assertTrue(FakePeer.instances[0].closed)
        self.assertFalse(self.edge.posts("/__sf/selftest/start"))

    def test_no_video_frame_fails_the_offer(self) -> None:
        with mock.patch.object(selftest, "make_peer", lambda media: FakePeer(media, self.edge, frames=False)):
            code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("no video frame arrived", self.check(result, "offer_video")["detail"])
        self.assertTrue(FakePeer.instances[0].closed)

    def test_silent_avatar_fails_turns_but_still_ends_the_session(self) -> None:
        self.edge.speaks = False
        with mock.patch.object(selftest, "SPEAK_S", 0.6), mock.patch.object(selftest, "REPLY_S", 0.6):
            code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("never turned true", self.check(result, "first_question")["detail"])
        self.assertFalse(self.check(result, "typed_answers")["ok"])
        self.assertTrue(self.check(result, "exam_end")["ok"])
        self.assertTrue(self.check(result, "video_rate")["ok"])
        self.assertEqual(result["metrics"]["turn_latency_s"], [None, None, None])
        self.assertEqual(self.edge.ended, 1)
        self.assertTrue(FakePeer.instances[0].closed)

    def test_slow_turns_warn_but_pass(self) -> None:
        with mock.patch.object(selftest, "WARN_S", 0.3):
            code, result, lines, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertTrue(result["pass"])
        self.assertTrue(all(c["ok"] is True for c in result["checks"]))
        self.assertEqual(len(result["warnings"]), 3)
        for warning, label in zip(result["warnings"], ("first question", "answer 1 reply", "answer 2 reply")):
            self.assertTrue(warning.startswith(f"{label} took "), warning)
            self.assertTrue(warning.endswith(" s to finish; live voice is slow on this box"), warning)
        warns = [l for l in lines if l["state"] == "warn"]
        self.assertEqual([l["check"] for l in warns], ["first_question", "typed_answers", "typed_answers"])
        self.assert_progress(lines)
        self.assertIn("warning: first question took", err)
        self.assertIn("3 warning(s)", err)

    def test_replies_get_the_longer_limit(self) -> None:
        self.edge.reply_speak_for = 1.5
        with mock.patch.object(selftest, "SPEAK_S", 1.0), mock.patch.object(selftest, "REPLY_S", 3.0):
            code, result, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertEqual(result["warnings"], [])
        with mock.patch.object(selftest, "SPEAK_S", 1.0), mock.patch.object(selftest, "REPLY_S", 1.0):
            code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertTrue(self.check(result, "first_question")["ok"])
        self.assertIn("answer 1: still speaking 1 s after the POST", self.check(result, "typed_answers")["detail"])

    def test_answer_error_skips_the_second_answer(self) -> None:
        self.edge.answer_status = 500
        code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        answers = self.check(result, "typed_answers")
        self.assertIn("answer 1: POST /gw/interview/answer answered 500", answers["detail"])
        self.assertEqual(len(self.edge.posts("/gw/interview/answer")), 1)
        self.assertTrue(self.check(result, "exam_end")["ok"])

    def test_exam_that_ends_after_one_answer_fails_the_answers(self) -> None:
        self.edge.done_after = 1
        code, result, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("ended before answer 2", self.check(result, "typed_answers")["detail"])
        self.assertEqual(len(self.edge.posts("/gw/interview/answer")), 1)
        self.assertTrue(self.check(result, "exam_end")["ok"])

    def test_timeout_fails_the_running_check_and_cleans_up(self) -> None:
        self.edge.speak_forever = True
        with mock.patch.object(selftest, "SPEAK_S", 30.0):
            code, result, lines, _ = self.run_main("--timeout", "2.5")
        self.assertEqual(code, 1)
        self.assert_schema(result)
        first = self.check(result, "first_question")
        self.assertFalse(first["ok"])
        self.assertIn("ran out of time", first["detail"])
        self.assertTrue(all(c["ok"] is None for c in result["checks"][5:]))
        self.assertEqual(self.edge.ended, 1)
        self.assertTrue(FakePeer.instances[0].closed)
        self.assert_progress(lines)

    # ---------------------------------------------------------------- could not run (exit 2)
    def test_edge_not_answering_is_exit_2(self) -> None:
        dead = f"http://127.0.0.1:{free_port()}"
        code, result, _, _ = self.run_main(base=dead)
        self.assertEqual(code, 2)
        self.assert_schema(result)
        self.assertFalse(result["pass"])
        self.assertIn("never answered", result["error"])
        self.assertFalse(self.check(result, "live_status")["ok"])
        self.assertTrue(all(c["ok"] is None for c in result["checks"][1:]))

    def test_aiortc_missing_is_exit_2(self) -> None:
        def missing() -> None:
            raise ImportError("No module named 'aiortc'")
        with mock.patch.object(selftest, "load_media_stack", missing):
            code, result, lines, err = self.run_main()
        self.assertEqual(code, 2)
        self.assert_schema(result)
        self.assertIn("aiortc", result["error"])
        self.assertTrue(all(c["ok"] is None for c in result["checks"]))
        self.assertEqual(lines, [])
        self.assertFalse(self.edge.requests)
        self.assertIn("could not run", err)

    def test_interrupt_ends_the_session_and_closes_the_peer(self) -> None:
        self.edge.speak_forever = True
        test = selftest.SelfTest(self.edge.base, 20, 60, None, False, out=io.StringIO(), err=io.StringIO())

        async def drive() -> int:
            task = asyncio.ensure_future(test.run())
            while not self.edge.posts("/gw/interview/answer") and not self.edge.posts("/__sf/selftest/start"):
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            task.cancel()
            return await task

        with mock.patch.object(selftest, "SPEAK_S", 30.0):
            code = asyncio.run(drive())
        self.assertEqual(code, 2)
        self.assertIn("interrupted", test.error)
        self.assertEqual(self.edge.ended, 1)
        self.assertTrue(FakePeer.instances[0].closed)
        self.assertFalse(test.report()["pass"])

    @unittest.skipUnless(hasattr(signal, "SIGTERM") and os.name == "posix", "POSIX signals only")
    def test_sigterm_ends_the_session(self) -> None:
        self.edge.speak_forever = True
        timer = threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM))
        timer.start()
        try:
            with mock.patch.object(selftest, "SPEAK_S", 30.0):
                code, result, _, _ = self.run_main()
        finally:
            timer.cancel()
        self.assertEqual(code, 2)
        self.assertIn("interrupted", result["error"])
        self.assertEqual(self.edge.ended, 1)
        self.assertTrue(FakePeer.instances[0].closed)


class UnitTests(unittest.TestCase):
    def test_media_rate_and_loudness(self) -> None:
        now = [100.0]
        media = selftest.Media(lambda: now[0])
        for i in range(51):   # frames at 100.00 .. 102.00 s
            media.on_video(720, 960)
            if i < 50:
                now[0] += 0.04
        self.assertAlmostEqual(media.fps(), 25.0, places=3)
        self.assertAlmostEqual(media.live_fps(), 25.0, places=3)
        self.assertEqual(media.size, (720, 960))
        media.on_audio(0.0)
        media.on_audio(0.5)
        media.on_audio(2.0)   # clipped to 1
        self.assertEqual((media.audio_frames, media.loud_frames, media.level), (3, 2, 1.0))
        self.assertEqual(media.first_loud_after(0.0), now[0])
        self.assertIsNone(media.first_loud_after(now[0] + 1))
        self.assertEqual(media.loud_between(now[0] - 1, now[0] + 1), 2)

    def test_rate_is_measured_to_the_end_of_the_last_spoken_turn(self) -> None:
        now = [100.0]
        media = selftest.Media(lambda: now[0])
        for i in range(51):   # a clean 25 fps for 2 s ...
            media.on_video(720, 960)
            if i < 50:
                now[0] += 0.04
        now[0] += 8.0         # ... then the video freezes while the avatar goes on speaking for 8 s
        self.assertAlmostEqual(media.sample_stale(), 8.0, places=3)
        media.mark_observed()
        # the old measure, first frame to last frame, still said 25.0 fps here; the window is 10 s now
        self.assertAlmostEqual(media.span(), 10.0, places=3)
        self.assertAlmostEqual(media.fps(), 5.0, places=3)
        self.assertAlmostEqual(media.speaking_stale, 8.0, places=3)
        self.assertEqual(media.observed_frames, 51)
        now[0] += 1.0         # frames after the mark do not count towards it
        media.on_video(720, 960)
        self.assertAlmostEqual(media.fps(), 5.0, places=3)
        self.assertEqual(media.frames, 52)
        now[0] += 9.0         # a later mark (a later spoken turn) moves the end of the window
        media.mark_observed()
        self.assertAlmostEqual(media.span(), 20.0, places=3)
        self.assertAlmostEqual(media.fps(), 51 / 20.0, places=3)
        self.assertAlmostEqual(media.live_fps(), 51 / 20.0, places=3)

    def test_rate_before_any_turn_is_measured_to_now(self) -> None:
        now = [10.0]
        media = selftest.Media(lambda: now[0])
        self.assertEqual((media.fps(), media.live_fps(), media.span(), media.sample_stale()), (0.0, 0.0, 0.0, 0.0))
        media.on_video(720, 960)
        now[0] += 1.0
        media.on_video(720, 960)
        now[0] += 3.0         # nothing for 3 s: unmarked, the rate already counts the silence
        self.assertAlmostEqual(media.fps(), 1 / 4.0, places=3)
        self.assertAlmostEqual(media.live_fps(), 1 / 4.0, places=3)

    def test_progress_line_shape(self) -> None:
        test = selftest.SelfTest(progress=True, out=io.StringIO(), err=io.StringIO())
        self.assertIsNone(test.progress_line())
        test.current = 2
        line = test.progress_line()
        self.assertEqual(set(line), PROGRESS_KEYS)
        self.assertEqual((line["check"], line["state"], line["done"], line["total"]), ("offer_video", "running", 0, 8))
        test.finish(2, True, "fine")
        self.assertEqual(test.progress_line()["state"], "ok")
        self.assertEqual(test.progress_line()["done"], 1)
        emitted = [json.loads(l) for l in test.out.getvalue().splitlines()]
        self.assertEqual(emitted[-1]["state"], "ok")

    def test_timeout_between_checks_fails_the_next_one(self) -> None:
        test = selftest.SelfTest(out=io.StringIO(), err=io.StringIO())
        for index in range(2):
            test.current = index
            test.finish(index, True, "fine")
        test.fail_current("the self-test ran out of time (600 s)")
        self.assertEqual([c["ok"] for c in test.checks[:4]], [True, True, False, None])
        self.assertIn("ran out of time", test.checks[2]["detail"])
        self.assertEqual(test.result_code(), 1)

    def test_http_json_never_raises(self) -> None:
        status, body = selftest.http_json(f"http://127.0.0.1:{free_port()}", "GET", "/x", timeout=2)
        self.assertEqual(status, 0)
        self.assertIsInstance(body, dict)


TRUE = (200, {"code": 0, "data": True})
FALSE = (200, {"code": 0, "data": False})
HTTP_500 = (500, {"error": "boom"})
NOTHING = (0, {"_error": "URLError"})
NO_DATA = (200, {"code": 0})
NULL_DATA = (200, {"code": 0, "data": None})
STRING_DATA = (200, {"code": 0, "data": "false"})
NUMBER_DATA = (200, {"code": 0, "data": 0})
NOT_AN_OBJECT = (200, [])


class WatchTurnTests(unittest.IsolatedAsyncioTestCase):
    """One spoken turn followed against scripted /is_speaking answers (no network, no media)."""

    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)
        patch = mock.patch.object(selftest, "SPEAK_POLL_S", 0.002)
        patch.start()
        self.addCleanup(patch.stop)

    async def turn(self, answers: list, limit_s: float = 5.0) -> tuple[dict, int]:
        """watch_turn over the scripted answers (the last one repeats). Returns (result, polls taken)."""
        test = selftest.SelfTest(out=io.StringIO(), err=io.StringIO())
        test.sid = 1
        calls: list[int] = []

        async def post(path: str, body: dict, timeout: float):
            self.assertEqual((path, body), ("/is_speaking", {"sessionid": 1}))
            calls.append(1)
            return answers[min(len(calls), len(answers)) - 1]

        test.post = post
        sent = test.clock()
        for _ in range(selftest.LOUD_MIN_PER_TURN + 2):   # loud audio inside the turn, as the avatar speaking gives
            test.media.on_audio(0.5)
        posted = asyncio.get_running_loop().create_future()
        posted.set_result((200, {}))                       # the POST has already answered
        result = await test.watch_turn(sent, posted, None, limit_s, "first question")
        return result, len(calls)

    async def test_failed_and_malformed_answers_never_count_as_false(self) -> None:
        answers = [TRUE, TRUE, HTTP_500, NOTHING, NO_DATA, NULL_DATA, STRING_DATA, NUMBER_DATA, NOT_AN_OBJECT, FALSE,
                   FALSE]
        result, polls = await self.turn(answers)
        self.assertTrue(result["ok"], result)
        # Nine true, error and malformed answers do not end the turn (the old code stopped after the two
        # errors); it ends on the two explicit false readings, which are the last two answers.
        self.assertEqual(polls, len(answers))

    async def test_errors_before_the_speech_starts_are_retried(self) -> None:
        result, polls = await self.turn([HTTP_500, NOTHING, TRUE, FALSE, FALSE])
        self.assertTrue(result["ok"], result)
        self.assertEqual(polls, 5)

    async def test_one_false_then_errors_is_not_an_end(self) -> None:
        result, _ = await self.turn([TRUE, FALSE, HTTP_500], limit_s=0.3)
        self.assertFalse(result["ok"])
        self.assertIn("could not confirm that speech ended within 0 s", result["detail"])
        self.assertIn("is_speaking answered 500", result["detail"])

    async def test_errors_after_speech_until_the_deadline_fail_with_a_clear_detail(self) -> None:
        for bad, said in ((HTTP_500, "answered 500"), (NOTHING, "answered nothing"),
                          (NO_DATA, "answered 200 without a plain true or false"),
                          (NULL_DATA, "answered 200 without a plain true or false"),
                          (STRING_DATA, "answered 200 without a plain true or false"),
                          (NUMBER_DATA, "answered 200 without a plain true or false"),
                          (NOT_AN_OBJECT, "answered 200 without a plain true or false")):
            with self.subTest(bad=bad):
                result, _ = await self.turn([TRUE, bad], limit_s=0.3)
                self.assertFalse(result["ok"])
                self.assertIn("could not confirm that speech ended", result["detail"])
                self.assertIn(said, result["detail"])
                self.assertNotIn("still speaking", result["detail"])

    async def test_still_true_at_the_deadline_is_still_speaking(self) -> None:
        result, _ = await self.turn([TRUE], limit_s=0.3)
        self.assertFalse(result["ok"])
        self.assertIn("still speaking", result["detail"])

    async def test_never_true_with_errors_names_the_answer(self) -> None:
        result, _ = await self.turn([HTTP_500], limit_s=0.3)
        self.assertFalse(result["ok"])
        self.assertIn("is_speaking never turned true", result["detail"])
        self.assertIn("is_speaking answered 500", result["detail"])
        result, _ = await self.turn([FALSE], limit_s=0.3)
        self.assertIn("is_speaking never turned true", result["detail"])
        self.assertNotIn("answered", result["detail"])

    async def test_the_end_of_the_turn_marks_the_video_observed(self) -> None:
        test = selftest.SelfTest(out=io.StringIO(), err=io.StringIO())
        test.sid = 1
        answers = iter([TRUE, FALSE, FALSE])

        async def post(path: str, body: dict, timeout: float):
            return next(answers)

        test.post = post
        sent = test.clock()
        for _ in range(selftest.LOUD_MIN_PER_TURN + 2):
            test.media.on_audio(0.5)
        test.media.on_video(720, 960)
        posted = asyncio.get_running_loop().create_future()
        posted.set_result((200, {}))
        self.assertIsNone(test.media.observed_at)
        await test.watch_turn(sent, posted, None, 5.0, "first question")
        self.assertIsNotNone(test.media.observed_at)
        self.assertEqual(test.media.observed_frames, 1)


class LoopbackPatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)   # unittest turns debug on; its slow-callback notes are noise here

    async def test_client_gathers_a_loopback_candidate(self) -> None:
        try:
            from aioice import ice
        except ImportError:
            self.skipTest("aioice is not installed here")
        with mock.patch.object(ice, "get_host_addresses", ice.get_host_addresses):
            stock = ice.get_host_addresses(True, False)
            self.assertNotIn("127.0.0.1", stock)
            self.assertTrue(selftest.allow_loopback_candidates())
            self.assertTrue(selftest.allow_loopback_candidates())   # idempotent
            patched = ice.get_host_addresses(True, False)
            self.assertEqual(patched, stock + ["127.0.0.1"])
            self.assertNotIn("127.0.0.1", ice.get_host_addresses(False, True))
            connection = ice.Connection(ice_controlling=True)
            try:
                await connection.gather_candidates()
                self.assertIn("127.0.0.1", [c.host for c in connection.local_candidates])
            finally:
                await connection.close()
        self.assertNotIn("127.0.0.1", ice.get_host_addresses(True, False))   # restored for the rest of the process


if __name__ == "__main__":
    unittest.main()
