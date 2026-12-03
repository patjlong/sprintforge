"""The gateway's internal secret (box contract section 9, 2026-10-14).

    py -3.12 controller/tests/test_gateway_internal.py

On the box profiles (box and laptop8g) the gateway answers 403 to every request without the right
X-SF-Internal header, except GET /health, compares in constant time, refuses everything but /health when the
secret file is missing (logging that once, never the secret), and sends the header on every call it makes to
the lip sync backend. The laptop profile checks nothing and sends nothing.

No network beyond 127.0.0.1 ephemeral ports: the HTTP tests serve the real Handler with a stub gateway, and the
backend calls are captured by a patched urlopen.
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import sys
import time
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import FakeRoute, FakeSession, SFTestCase, make_root  # noqa: E402

import db  # noqa: E402
import gateway  # noqa: E402
import ollama_client  # noqa: E402
import sf_paths  # noqa: E402
from decision import DecisionModel  # noqa: E402

SECRET = "s3cret-0123456789abcdef-never-logged"  # gitleaks:allow synthetic test fixture
HEADER = sf_paths.INTERNAL_HEADER
BOX_LIKE = ("box", "laptop8g")


class StubRoute:
    last_host = "laptop"

    def status(self):
        return []


class StubEngine:
    name = "faster-whisper"


class StubInterview:
    def setup(self):
        return {"course": {"id": "c"}}

    def has_active_session(self):
        return False


class StubGateway:
    """Just what Handler touches for /health and /interview/setup."""

    def __init__(self, internal) -> None:
        self.internal = internal
        self.tts_model = self.asr_model = None
        self.current_voice, self.model = "am_michael", "llama3.2:latest"
        self.route, self.asr_engine, self.interview = StubRoute(), StubEngine(), StubInterview()
        self.prewarmed = 0
        self.prewarm_done = threading.Event()

    def prewarm_bank(self) -> None:
        self.prewarmed += 1
        self.prewarm_done.set()


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def write_secret(folder: Path, value: str = SECRET) -> Path:
    path = folder / "internal-secret"
    path.write_text(value + "\n", encoding="utf-8")
    return path


class InternalSecretTests(SFTestCase):
    def test_laptop_checks_nothing_and_sends_nothing(self):
        events: list = []
        guard = gateway.InternalSecret(lambda kind, data: events.append(kind))
        self.assertFalse(guard.enabled)
        self.assertTrue(guard.allows("POST", "/interview/start", None))
        self.assertTrue(guard.allows("GET", "/catalog/avatar/image?id=x", "anything"))
        self.assertEqual(guard.headers(), {})
        self.assertEqual(events, [])  # no file is looked for, nothing is logged

    def test_box_like_needs_the_secret(self):
        for profile in BOX_LIKE:
            with self.subTest(profile=profile):
                self.set_env(SF_PROFILE=profile, SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp)))
                guard = gateway.InternalSecret()
                self.assertTrue(guard.enabled)
                self.assertFalse(guard.allows("GET", "/interview/setup", None))
                self.assertFalse(guard.allows("GET", "/interview/setup", ""))
                self.assertFalse(guard.allows("GET", "/interview/setup", "wrong"))
                self.assertFalse(guard.allows("GET", "/interview/setup", SECRET + "x"))
                self.assertFalse(guard.allows("GET", "/interview/setup", SECRET[:-1]))
                self.assertTrue(guard.allows("GET", "/interview/setup", SECRET))
                self.assertTrue(guard.allows("POST", "/interview/answer", SECRET))
                self.assertEqual(guard.headers(), {HEADER: SECRET})

    def test_only_get_health_is_exempt(self):
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp)))
        guard = gateway.InternalSecret()
        self.assertTrue(guard.allows("GET", "/health", None))
        self.assertTrue(guard.allows("GET", "/health?probe=1", None))
        for method, path in (("POST", "/health"), ("PUT", "/health"), ("HEAD", "/health"), ("GET", "/health/"), ("GET", "/healthz"),
                             ("GET", "//health"), ("GET", "/tts/voices?x=/health"), ("GET", "/%68ealth")):
            self.assertFalse(guard.allows(method, path, None), f"{method} {path}")

    def test_the_compare_is_constant_time(self):
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp)))
        guard = gateway.InternalSecret()
        with mock.patch.object(gateway.hmac, "compare_digest", wraps=gateway.hmac.compare_digest) as compare:
            self.assertTrue(guard.allows("GET", "/catalog/modes", SECRET))
            self.assertFalse(guard.allows("GET", "/catalog/modes", "nope"))
        self.assertEqual(compare.call_count, 2)
        self.assertFalse(guard.allows("GET", "/catalog/modes", "café-not-ascii"))  # no TypeError on a non-ASCII header

    def test_a_missing_file_refuses_everything_but_health_and_logs_once(self):
        self.set_env(SF_PROFILE="laptop8g", SF_INTERNAL_SECRET_FILE=str(self.tmp / "nothing-here"))
        events: list = []
        guard = gateway.InternalSecret(lambda kind, data: events.append((kind, data)))
        for _ in range(3):
            self.assertFalse(guard.allows("GET", "/interview/setup", SECRET))
            self.assertFalse(guard.allows("POST", "/interview/start", ""))
            self.assertFalse(guard.allows("GET", "/catalog/avatars", None))
            self.assertTrue(guard.allows("GET", "/health", None))
        self.assertEqual(guard.headers(), {})
        self.assertEqual([kind for kind, _ in events], ["internal_secret_missing"])   # once
        self.assertNotIn(SECRET, json.dumps(events))

    def test_no_place_named_at_all_refuses_too(self):
        self.set_env(SF_PROFILE="box")   # no SF_INTERNAL_SECRET_FILE and no XDG_RUNTIME_DIR
        guard = gateway.InternalSecret()
        self.assertFalse(guard.allows("GET", "/interview/setup", SECRET))
        self.assertTrue(guard.allows("GET", "/health", None))

    def test_an_empty_file_is_no_secret(self):
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp, "   ")))
        guard = gateway.InternalSecret()
        self.assertFalse(guard.allows("GET", "/interview/setup", ""))
        self.assertFalse(guard.allows("GET", "/interview/setup", "   "))

    def test_the_file_may_appear_after_startup(self):
        path = self.tmp / "internal-secret"
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(path))
        guard = gateway.InternalSecret()
        self.assertFalse(guard.allows("GET", "/interview/setup", SECRET))
        write_secret(self.tmp)
        self.assertTrue(guard.allows("GET", "/interview/setup", SECRET))
        self.assertEqual(guard.headers(), {HEADER: SECRET})

    def test_the_default_file_is_under_the_runtime_dir(self):
        (self.tmp / "sprintforge").mkdir()
        write_secret(self.tmp / "sprintforge")
        self.set_env(SF_PROFILE="box", XDG_RUNTIME_DIR=str(self.tmp))
        self.assertTrue(gateway.InternalSecret().allows("GET", "/interview/setup", SECRET))


class InternalHttpTests(SFTestCase):
    """The real Handler on an ephemeral loopback port, in front of a stub gateway."""

    def serve(self) -> tuple[int, StubGateway]:
        stub = StubGateway(gateway.InternalSecret())
        handler = type("TestHandler", (gateway.Handler,), {"gateway": stub})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        return server.server_address[1], stub

    @staticmethod
    def call(port: int, method: str, path: str, headers: dict | None = None, body: bytes | None = None) -> tuple[int, bytes]:
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, headers=headers or {}, method=method)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def test_laptop_serves_everything_without_a_header(self):
        port, stub = self.serve()
        self.assertEqual(self.call(port, "GET", "/health")[0], 200)
        self.assertEqual(self.call(port, "GET", "/interview/setup")[0], 200)
        self.assertTrue(stub.prewarm_done.wait(3))
        self.assertEqual(stub.prewarmed, 1)

    def test_browser_audio_belongs_to_the_consented_student_and_current_turn(self):
        import asyncio
        from aiohttp.test_utils import TestClient, TestServer
        import edge
        from test_catalog_persona_box import make_engine
        from test_consent import acceptance

        secret = write_secret(self.tmp)
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(secret))
        port, stub = self.serve()
        stub.interview, _ = make_engine(make_root(self.tmp))
        stub.audio_transport = "browser"
        stub.tts_config = {"enabled": True}
        stub.synthesize = mock.Mock(return_value=b"RIFF-test-local-audio")
        config = edge.EdgeConfig(dist=self.tmp, gateway_url=f"http://127.0.0.1:{port}",
                                 token_file=self.tmp/"prof-token", secret_file=secret, require_internal=True)

        async def exercise():
            async with TestClient(TestServer(edge.create_app(config))) as student:
                def post(path, data):
                    return student.post("/gw/"+path, json=data, headers={"X-SprintForge":"1"})
                start = {"setup_revision":stub.interview.setup()["revision"], "student":
                         {"first_name":"Student", "last_name":"Test", "jac_number":"000000001"}, "consent":acceptance()}
                self.assertEqual((await post("interview/start",{**start,"consent":{}})).status, 400)
                first = await (await post("interview/start", start)).json()
                second = await (await post("interview/start", start)).json()
                self.assertNotEqual(first["session_id"], second["session_id"])
                ask = {key:first[key] for key in ("session_id","audio_token","audio_turn")}
                path = "interview/examiner_audio"
                self.assertEqual((await post(path, {**ask, "session_id":second["session_id"]})).status, 403)
                self.assertEqual((await post(path, {**ask, "audio_token":"guessed"})).status, 403)
                self.assertEqual((await post(path, {**ask, "text":"arbitrary speech"})).status, 400)
                self.assertEqual((await post("tts", {"text":"arbitrary speech"})).status, 401)
                stub.synthesize.assert_not_called()
                audio = await post(path, ask)
                self.assertEqual((audio.status, audio.content_type, await audio.read()), (200, "audio/wav", b"RIFF-test-local-audio"))
                stub.synthesize.assert_called_once_with(first["utterance"])
                next_turn = await (await post("interview/repeat", {"session_id":first["session_id"]})).json()
                self.assertNotIn("audio_token", next_turn)
                self.assertEqual((await post(path, ask)).status, 409)
                self.assertEqual((await post(path, {**ask, "audio_turn":next_turn["audio_turn"]})).status, 200)
                self.assertNotIn(first["audio_token"], str(stub.interview.get(first["session_id"])))
        asyncio.run(exercise())

    def test_box_like_refuses_without_the_header(self):
        for profile in BOX_LIKE:
            with self.subTest(profile=profile):
                self.set_env(SF_PROFILE=profile, SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp)))
                port, stub = self.serve()
                status, body = self.call(port, "GET", "/health")
                self.assertEqual(status, 200)                       # exempt, no header needed
                self.assertEqual(json.loads(body)["profile"], profile)
                for method, path in (("GET", "/interview/setup"), ("GET", "/tts/voices"), ("GET", "/catalog/avatars"),
                                     ("GET", "/catalog/avatar/image?id=duke-dog"), ("GET", "/interview/sessions"),
                                     ("GET", "/nothing-at-all")):
                    status, body = self.call(port, method, path)
                    self.assertEqual(status, 403, f"{method} {path}")
                    self.assertEqual(json.loads(body), {"error": "forbidden"})
                    self.assertNotIn(SECRET.encode(), body)
                self.assertEqual(stub.prewarmed, 0)                 # a refused request had no side effect
                self.assertEqual(self.call(port, "GET", "/interview/setup", {HEADER: "wrong"})[0], 403)
                self.assertEqual(self.call(port, "GET", "/interview/setup", {HEADER: SECRET + " "})[0], 403)
                status, body = self.call(port, "GET", "/interview/setup", {HEADER: SECRET})
                self.assertEqual((status, json.loads(body)), (200, {"course": {"id": "c"}}))
                deadline = time.monotonic() + 2
                while stub.prewarmed != 1 and time.monotonic() < deadline:
                    time.sleep(0.01)  # prewarm is queued after the response has been sent
                self.assertEqual(stub.prewarmed, 1)

    def test_posts_and_other_methods_are_refused_too(self):
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp)))
        port, _ = self.serve()
        payload = json.dumps({"consent": True}).encode("utf-8")
        for path in ("/interview/start", "/interview/answer", "/session/finalize", "/health", "/tts", "/asr", "/v1/chat/completions"):
            self.assertEqual(self.call(port, "POST", path, {"Content-Type": "application/json"}, payload)[0], 403, path)
        self.assertEqual(self.call(port, "POST", "/catalog/materials/upload", None, b"x" * 200_000)[0], 403)   # a body the server reads past
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            self.assertEqual(self.call(port, method, "/interview/setup", None, payload if method in ("PUT", "PATCH") else None)[0], 403, method)
        self.assertEqual(self.call(port, "POST", "/nothing", {HEADER: SECRET}, payload)[0], 404)   # past the guard it is an ordinary 404

    def test_a_missing_secret_file_refuses_all_but_health(self):
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(self.tmp / "absent"))
        port, stub = self.serve()
        self.assertEqual(self.call(port, "GET", "/health")[0], 200)
        self.assertEqual(self.call(port, "GET", "/interview/setup", {HEADER: ""})[0], 403)
        self.assertEqual(self.call(port, "GET", "/interview/setup", {HEADER: SECRET})[0], 403)
        self.assertEqual(self.call(port, "POST", "/interview/start", None, b"{}")[0], 403)
        self.assertEqual(stub.prewarmed, 0)


def bare_gateway() -> "gateway.Gateway":
    gw = gateway.Gateway.__new__(gateway.Gateway)
    gw.session, gw.config, gw.route = FakeSession(), {}, FakeRoute()
    gw.model = ollama_client.live_model()
    gw.decider = DecisionModel(model=gw.model, route=gw.route)
    gw.backend_url = "http://127.0.0.1:9"
    gw.backend_fault = None
    gw.current_voice, gw.current_persona, gw.current_speed, gw.current_pitch = "am_michael", None, 1.0, 1.0
    gw.persona_qwen_voice, gw.tts_engine = None, "kokoro"
    gw.internal = gateway.InternalSecret()
    return gw


class BackendCallTests(SFTestCase):
    """Every call the gateway makes to the lip sync backend carries X-SF-Internal on a box profile, and none on the laptop."""

    def capture(self, gw) -> list[tuple[str, dict[str, str], bytes | None]]:
        seen: list = []

        def fake_urlopen(request, timeout=None):
            seen.append((request.full_url, {k.lower(): v for k, v in request.header_items()}, request.data))
            return FakeResponse(b'{"code": 0, "ok": true, "ready": true}')
        patcher = mock.patch("gateway.urllib.request.urlopen", fake_urlopen)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen

    def exercise(self, gw) -> None:
        gw.speak_backend(5, "Anything new.", True, clip=False)      # POST /human (echo)
        self.assertTrue(gw.play_clip(5, "0123456789abcdef0123", True))   # POST /play_clip
        self.assertIsNone(gw.check_backend())                       # GET /health
        gw.post_backend("/is_speaking", {"sessionid": 5})
        gw.post_backend("/interrupt_talk", {"sessionid": 5})

    def test_box_like_adds_the_header_everywhere(self):
        for profile in BOX_LIKE:
            with self.subTest(profile=profile):
                self.set_env(SF_PROFILE=profile, SF_INTERNAL_SECRET_FILE=str(write_secret(self.tmp)))
                gw = bare_gateway()
                seen = self.capture(gw)
                self.exercise(gw)
                self.assertEqual([url.rsplit("/", 1)[1] for url, _, _ in seen], ["human", "play_clip", "health", "is_speaking", "interrupt_talk"])
                for url, headers, _ in seen:
                    self.assertEqual(headers.get(HEADER.lower()), SECRET, url)
                self.assertEqual(seen[0][1]["content-type"], "application/json")
                seen.clear()

    def test_the_laptop_adds_nothing(self):
        gw = bare_gateway()
        seen = self.capture(gw)
        self.exercise(gw)
        self.assertEqual(len(seen), 5)
        for url, headers, _ in seen:
            self.assertNotIn(HEADER.lower(), headers, url)
        self.assertEqual(gw.backend_headers(), {"Content-Type": "application/json"})

    def test_a_missing_secret_sends_no_header(self):
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(self.tmp / "absent"))
        gw = bare_gateway()
        seen = self.capture(gw)
        gw.post_backend("/is_speaking", {"sessionid": 5})
        self.assertNotIn(HEADER.lower(), seen[0][1])

    def test_a_bare_gateway_without_a_guard_still_works(self):
        gw = gateway.Gateway.__new__(gateway.Gateway)
        self.assertEqual(gw.backend_headers(), {"Content-Type": "application/json"})


class BackendProbeRetryTests(SFTestCase):
    """One slow moment must not switch an exam to script mode: a failed GET /health gets a second try."""

    HEALTHY = b'{"code": 0, "ok": true, "ready": true}'

    def probe(self, replies, fault=None):
        """check_backend with urlopen answering from replies (bytes, or an exception to raise), in order."""
        gw = bare_gateway()
        gw.backend_fault = fault
        events = []
        gw.session = mock.Mock()
        gw.session.event = lambda kind, data: events.append((kind, data))
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(timeout)
            reply = replies[len(calls) - 1]
            if isinstance(reply, Exception):
                raise reply
            return FakeResponse(reply)
        with mock.patch("gateway.urllib.request.urlopen", fake_urlopen), mock.patch("gateway.time.sleep") as slept:
            verdict = gw.check_backend()
        return verdict, calls, events, slept

    def test_a_healthy_first_answer_asks_once_and_logs_nothing(self):
        verdict, calls, events, slept = self.probe([self.HEALTHY])
        self.assertEqual((verdict, calls, events), (None, [1.5], []))
        slept.assert_not_called()

    def test_one_failure_then_healthy_is_not_a_fault(self):
        verdict, calls, events, slept = self.probe([TimeoutError("timed out"), self.HEALTHY])
        self.assertIsNone(verdict)
        self.assertEqual(calls, [1.5, 3.0])
        slept.assert_called_once_with(0.5)
        self.assertEqual([kind for kind, _ in events], ["backend_probe_retry"])
        self.assertEqual(events[0][1]["verdict"], "ok")
        self.assertIsInstance(events[0][1]["ms"], int)

    def test_two_failures_are_a_fault(self):
        verdict, calls, events, _ = self.probe([urllib.error.URLError("refused"), b"not json"])
        self.assertEqual((verdict, calls), ("backend_health_failed", [1.5, 3.0]))
        self.assertEqual(events[0][1]["verdict"], "backend_health_failed")

    def test_not_ready_is_retried_like_a_failed_request(self):
        verdict, calls, _, _ = self.probe([b'{"ready": false}', self.HEALTHY])
        self.assertEqual((verdict, calls), (None, [1.5, 3.0]))
        verdict, calls, _, _ = self.probe([b'{"code": -1}', b'{"ok": false}'])
        self.assertEqual((verdict, calls), ("backend_health_failed", [1.5, 3.0]))

    def test_out_of_memory_is_never_retried(self):
        verdict, calls, events, slept = self.probe([b'{"code": -1, "msg": "CUDA out of memory"}'])
        self.assertEqual((verdict, calls, events), ("cuda_oom", [1.5], []))
        slept.assert_not_called()

    def test_out_of_memory_on_the_second_try_is_reported(self):
        verdict, calls, events, _ = self.probe([TimeoutError("timed out"), b'{"oom": true}'])
        self.assertEqual((verdict, calls), ("cuda_oom", [1.5, 3.0]))
        self.assertEqual(events[0][1]["verdict"], "cuda_oom")

    def test_a_recorded_fault_returns_without_asking(self):
        verdict, calls, events, _ = self.probe([], fault="cuda_oom")
        self.assertEqual((verdict, calls, events), ("cuda_oom", [], []))


class DatabaseStartTests(SFTestCase):
    """main() prepares the database through prepare_database(): a migrate that fails on a file that is already
    current (the edge held the lock) no longer costs the gateway its database."""

    def catalog(self):
        from catalog import Catalog
        return Catalog(make_root(self.tmp), lambda *_: None)

    def test_a_clean_start_attaches_the_database(self):
        catalog, session, path = self.catalog(), FakeSession(), self.tmp / "sprintforge.db"
        self.assertTrue(gateway.prepare_database(catalog, session, path))
        self.assertEqual(catalog.course_db, path)
        self.assertEqual(session.events, [("database_ready", {"applied_migrations": [1, 2, 3, 4], "migrate_failed": False})])

    def test_a_locked_migrate_on_a_current_file_still_attaches(self):
        catalog, session, path = self.catalog(), FakeSession(), self.tmp / "sprintforge.db"
        db.migrate(path)
        with mock.patch.object(gateway.db, "migrate", side_effect=sqlite3.OperationalError("database is locked")), \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertTrue(gateway.prepare_database(catalog, session, path))
        self.assertEqual(catalog.course_db, path)
        self.assertEqual([kind for kind, _ in session.events], ["database_error", "database_ready"])
        self.assertEqual(session.events[0][1], {"error": "database is locked"})
        self.assertEqual(session.events[1][1], {"applied_migrations": [], "migrate_failed": True})
        conn = db.connect(path)
        self.assertEqual(conn.execute("SELECT AppCourseKey FROM Course_T").fetchall()[0][0], "cis-999")
        conn.close()

    def test_a_failed_migrate_on_an_old_or_missing_file_runs_without_the_database(self):
        for prepare in ("missing", "old"):
            with self.subTest(prepare=prepare):
                catalog, session, path = self.catalog(), FakeSession(), self.tmp / f"{prepare}.db"
                if prepare == "old":
                    conn = db.connect(path)             # a file at schema version 0
                    conn.close()
                with mock.patch.object(gateway.db, "migrate", side_effect=sqlite3.OperationalError("database is locked")), \
                        mock.patch("sys.stderr", io.StringIO()):
                    self.assertFalse(gateway.prepare_database(catalog, session, path))
                self.assertIsNone(catalog.course_db)
                self.assertEqual([kind for kind, _ in session.events], ["database_error"])
                shutil.rmtree(self.tmp / "app")


if __name__ == "__main__":
    unittest.main(verbosity=2)
