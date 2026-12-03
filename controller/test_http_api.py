"""HTTP-level checks: start the real gateway.Handler on a free port against a throwaway copy of config/,
then call it the way the student and professor pages do. No model, voice or speech engine is needed:
the model is made to fail on purpose, so these tests also prove the exam keeps going when Ollama is down.

Run from the controller folder:  python -m unittest test_http_api
"""
import http.client
import json
import shutil
import socket
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import gateway
from catalog import Catalog
from interview import InterviewEngine
from test_consent import acceptance

CSV = ("first_name,last_name,jac_number,preferred_name\r\n"
       "Test,Student,123456789,\r\n"
       "Second,Student,222333444,\r\n").encode("utf-8")
TEST_STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "123456789"}


class ModelDown:
    """Stands in for the local model when Ollama is not running: every call fails."""
    model = "offline-test"

    def choice(self, *args, **kwargs):
        raise ConnectionError("Ollama is not running")


class FakeGateway:
    """Only what Handler touches. Voice and speech are off, like a laptop that has not run setup yet."""

    def __init__(self, root: Path):
        self.events: list = []
        log = lambda kind, data: self.events.append((kind, data))  # noqa: E731
        self.catalog = Catalog(root, log)
        self.interview = InterviewEngine(root, ModelDown(), Mock(return_value=""),  # gateway.generate returns "" when Ollama is down
                                         Mock(), Mock(), log, self.catalog, moves={"enabled": False})
        self.session = Mock()
        self.session.event = log
        self.route = Mock()
        self.route.status.return_value = {"ok": False}
        self.route.last_host = None
        self.tts_model = self.asr_model = None
        self.current_voice, self.model, self.audio_transport = "am_michael", "offline-test", "http"
        self.tts_config, self.asr_config = {"enabled": False}, {"enabled": False}
        self.backend_python = None

    def prewarm_bank(self, choice=None):
        pass

    def tts_voices(self):
        return []

    def transcribe(self, data, retain=False):
        raise AssertionError("speech recognition should not run in these tests")


class HttpApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", cls.root / "config")
        cls.fake = FakeGateway(cls.root)
        engine = cls.fake.interview
        config = engine.get_config()
        cls.course = config["course_id"]
        engine.class_lists.import_csv(cls.course, "class.csv", CSV)
        engine.set_config({"identity_check": "class_list", "session_minutes": 30, "attempts_allowed": 1})
        gateway.Handler.gateway = cls.fake
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        # the background calibration thread would call the (failing) model: keep the test quiet
        cls.no_prewarm = patch.object(InterviewEngine, "_prewarm_priors", lambda *args: None)
        cls.no_prewarm.start()

    @classmethod
    def tearDownClass(cls):
        cls.no_prewarm.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    # ------------------------------------------------------------------ helpers
    def call(self, method, path, body=None, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data, headers=headers or {})
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        kind = response.getheader("Content-Type", "")
        return response.status, (json.loads(payload) if "json" in kind else payload)

    def raw_request(self, text: bytes) -> bytes:
        """Send bytes exactly as given (for broken headers a browser would never send)."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(text)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            try:
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
            except socket.timeout:
                pass
        return b"".join(chunks)

    def start_exam(self, student=TEST_STUDENT):
        return self.call("POST", "/interview/start", {"consent": acceptance(), "student": student})

    # ------------------------------------------------------------------ the pages load
    def test_health_and_page_data_load(self):
        for path in ("/health", "/interview/config", "/interview/setup", "/interview/consent", "/interview/banks",
                     "/catalog/modes", "/catalog/courses", "/catalog/avatars", "/catalog/backgrounds",
                     "/interview/sessions", f"/catalog/roster?course={self.course}"):
            with self.subTest(path=path):
                status, body = self.call("GET", path)
                self.assertEqual(status, 200, body)
        status, body = self.call("GET", "/health")
        self.assertTrue(body["ok"])
        self.assertFalse(body["tts_ready"])  # voice off is reported, not hidden

    def test_sample_class_list_downloads(self):
        status, body = self.call("GET", "/catalog/roster/sample")
        self.assertEqual(status, 200)
        self.assertIn(b"jac", body.lower())

    def test_unknown_paths_are_404(self):
        self.assertEqual(self.call("GET", "/nope")[0], 404)
        self.assertEqual(self.call("POST", "/interview/nope", {})[0], 404)
        self.assertEqual(self.call("POST", "/nope", {})[0], 404)

    # ------------------------------------------------------------------ bad input gets a clear 400, never a crash
    def test_bad_json_is_400(self):
        status, body = self.call("POST", "/interview/start", raw=b"{not json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_bad_session_ids_are_rejected(self):
        for sid in ("", "../../config/courses", "20260101-000000-zzzz", "x" * 500):
            with self.subTest(sid=sid):
                status, _ = self.call("GET", "/interview/session?id=" + sid)
                self.assertIn(status, (400, 404))
                status, _ = self.call("POST", "/interview/answer", {"session_id": sid, "text": "hi"})
                self.assertIn(status, (400, 404))

    def test_path_traversal_on_file_routes(self):
        for path in ("/catalog/background/image?id=../../etc/passwd",
                     "/catalog/avatar/image?id=../../../config/courses.json",
                     "/catalog/avatar/sprite?id=x&file=../../config/courses.json",
                     "/catalog/avatar/pixel?id=x&file=../../config/courses.json",
                     "/interview/recording?session_id=../x&recording_id=../../y"):
            with self.subTest(path=path):
                status, _ = self.call("GET", path)
                self.assertIn(status, (400, 404))

    def test_start_without_consent_is_refused(self):
        for consent in (None, True, {}, {**acceptance(), "start_confirmed": False}):
            with self.subTest(consent=consent):
                status, body = self.call("POST", "/interview/start", {"consent": consent, "student": TEST_STUDENT})
                self.assertEqual(status, 400, body)

    def test_wrong_student_gets_one_generic_message(self):
        messages = set()
        for wrong in ({**TEST_STUDENT, "jac_number": "999999999"}, {**TEST_STUDENT, "last_name": "Nobody"}):
            status, body = self.call("POST", "/interview/check_student", {"student": wrong})
            self.assertEqual(status, 400)
            messages.add(body["error"])
        self.assertEqual(len(messages), 1)  # never reveals which field was wrong

    def test_spoken_answer_needs_an_active_session(self):
        status, _ = self.call("POST", "/interview/answer_audio?session_id=bad", raw=b"RIFF")
        self.assertEqual(status, 400)

    def test_unknown_session_gets_one_fixed_message_without_a_server_path(self):
        """A student route that names a session no one has answers 400 in the same words for a wrong shape and a
        wrong value. The old answer for a well-formed id was the file error, with the session file's full path."""
        routes = ("answer", "reconnect", "repeat", "end", "submit_draft", "redo", "flip")
        for sid in ("20260101-000000-" + "0" * 32, "20260101-000000-abcd", "bad", ""):
            for route in routes:
                with self.subTest(route=route, sid=sid):
                    status, body = self.call("POST", "/interview/" + route, {"session_id": sid, "text": "hi", "backend_session": 1,
                                                                             "draft_id": "x", "card": 1})
                    self.assertEqual(status, 400, body)
                    self.assertEqual(body, {"error": "That exam session was not found."})
            with self.subTest(route="answer_audio", sid=sid):
                status, body = self.call("POST", "/interview/answer_audio?session_id=" + sid, raw=b"RIFF")
                self.assertEqual(status, 400, body)
                self.assertEqual(body, {"error": "That exam session was not found."})

    def test_known_session_and_other_refusals_do_not_get_the_unknown_session_message(self):
        student = {"first_name": "Known", "last_name": "Session", "jac_number": "777000111"}   # no other test uses this one
        self.fake.interview.class_lists.import_csv(self.course, "class.csv", CSV + b"Known,Session,777000111,\r\n")
        status, state = self.start_exam(student)
        self.assertEqual(status, 200, state)
        sid = state["session_id"]
        status, body = self.call("POST", "/interview/repeat", {"session_id": sid})
        self.assertEqual(status, 200, body)
        self.assertNotEqual(body.get("error"), "That exam session was not found.")
        status, body = self.call("POST", "/interview/flip", {"session_id": sid, "card": "one"})   # refused for another reason
        self.assertEqual(status, 400, body)
        self.assertNotEqual(body.get("error"), "That exam session was not found.")
        status, body = self.call("POST", "/interview/end", {"session_id": sid})
        self.assertEqual(status, 200, body)
        self.assertNotEqual(body.get("error"), "That exam session was not found.")
        status, body = self.call("POST", "/interview/start", {"consent": None, "student": student})
        self.assertEqual(status, 400, body)
        self.assertNotEqual(body.get("error"), "That exam session was not found.")

    def test_an_unexpected_get_failure_is_a_json_500_not_a_dropped_connection(self):
        status, state = self.call("POST", "/interview/demo_start", {"consent": acceptance(), "student": TEST_STUDENT})
        self.assertEqual(status, 200, state)
        sid = state["session_id"]
        with patch.object(gateway.session_report, "build", side_effect=TypeError("invented report failure")):
            status, body = self.call("GET", "/interview/report?id=" + sid)
        self.assertEqual(status, 500)
        self.assertEqual(body, {"error": "The server hit an unexpected problem. Try again."})
        self.assertIn(("get_error", {"path": "/interview/report", "error": "TypeError", "after_reply": False}), self.fake.events)
        self.assertNotIn("invented report failure", json.dumps(self.fake.events, default=str))

    def test_a_client_that_went_away_gets_no_second_response(self):
        status, state = self.call("POST", "/interview/demo_start", {"consent": acceptance(), "student": TEST_STUDENT})
        self.assertEqual(status, 200, state)
        sid = state["session_id"]
        for error in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            with self.subTest(error=error.__name__):
                self.fake.events.clear()
                with patch.object(gateway.session_report, "build", side_effect=error("invented disconnect")):
                    reply = self.raw_request(f"GET /interview/report?id={sid} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
                self.assertEqual(reply, b"", "no response may follow a broken connection")
                self.assertEqual(self.fake.events, [("get_disconnected", {"path": "/interview/report", "error": error.__name__})])

    def test_upload_to_unknown_course_is_refused(self):
        status, _ = self.call("POST", "/catalog/roster/upload?course=no-such-course&name=x.csv", raw=CSV)
        self.assertEqual(status, 400)

    def test_broken_content_length_gets_an_answer(self):
        reply = self.raw_request(b"POST /interview/answer HTTP/1.1\r\nHost: x\r\nContent-Length: abc\r\n\r\n{}")
        self.assertTrue(reply.startswith(b"HTTP/1."), "the server dropped the connection without any response")
        self.assertNotIn(b" 200 ", reply.split(b"\r\n", 1)[0])

    # ------------------------------------------------------------------ the whole exam, with the model down
    def test_full_exam_offline_then_professor_views_it(self):
        status, state = self.start_exam({"first_name": "second", "last_name": "STUDENT", "jac_number": "222-333-444"})
        self.assertEqual(status, 200, state)
        sid = state["session_id"]
        self.assertTrue(state.get("utterance"))
        for _ in range(12):  # answer until the exam closes (fallbacks route without a model)
            status, state = self.call("POST", "/interview/answer", {"session_id": sid, "text": "A gear ratio trades speed for torque."})
            self.assertEqual(status, 200, state)
            if state.get("done"):
                break
        else:
            self.call("POST", "/interview/end", {"session_id": sid})
        status, record = self.call("GET", "/interview/session?id=" + sid)
        self.assertEqual(status, 200)
        self.assertNotEqual(record["status"], "active")
        self.assertTrue(any(t["speaker"] == "student" for t in record["turns"]))
        self.assertTrue(any(kind == "interview_router_error" for kind, _ in self.fake.events))  # the model really was down
        status, listing = self.call("GET", "/interview/sessions")
        self.assertIn(sid, [row.get("id") for row in listing["sessions"]])
        status, markdown = self.call("GET", "/interview/export?id=" + sid)
        self.assertEqual(status, 200)
        self.assertIn(b"gear ratio", markdown)
        # one attempt allowed: the same student cannot start again
        status, body = self.start_exam({"first_name": "Second", "last_name": "Student", "jac_number": "222333444"})
        self.assertEqual(status, 400)
        self.assertIn("already", body["error"].lower())

    def test_answers_after_end_do_not_change_the_record(self):
        status, state = self.start_exam()
        self.assertEqual(status, 200, state)
        sid = state["session_id"]
        self.call("POST", "/interview/end", {"session_id": sid})
        before = self.call("GET", "/interview/session?id=" + sid)[1]["turns"]
        status, _ = self.call("POST", "/interview/answer", {"session_id": sid, "text": "sneaky late answer"})
        self.assertEqual(status, 200)
        self.assertEqual(self.call("GET", "/interview/session?id=" + sid)[1]["turns"], before)

    def test_empty_and_huge_text_answers(self):
        status, state = self.call("POST", "/interview/start", {"consent": acceptance(), "student": TEST_STUDENT})
        if status == 400:  # used by another test in this run: allow a retake through the professor route
            sid = self.call("GET", "/interview/sessions")[1]["sessions"][0]["id"]
            self.call("POST", "/interview/allow_retake", {"session_id": sid, "note": "test"})
            status, state = self.start_exam()
        self.assertEqual(status, 200, state)
        sid = state["session_id"]
        for text in ("", "   ", "word " * 20000, "<script>alert(1)</script>", "😀 émoji ünïcode"):
            with self.subTest(length=len(text)):
                status, body = self.call("POST", "/interview/answer", {"session_id": sid, "text": text})
                self.assertEqual(status, 200, body)
        self.call("POST", "/interview/end", {"session_id": sid})

    def test_two_students_at_once(self):
        results = []
        students = [{"first_name": f"S{i}", "last_name": "Parallel", "jac_number": f"55500000{i}"} for i in range(4)]
        self.fake.interview.class_lists.import_csv(self.course, "class.csv", CSV + "".join(
            f"{s['first_name']},{s['last_name']},{s['jac_number']},\r\n" for s in students).encode())

        def go(student):
            results.append(self.start_exam(student))
        threads = [threading.Thread(target=go, args=(s,)) for s in students]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual([r[0] for r in results], [200] * 4, results)
        ids = {r[1]["session_id"] for r in results}
        self.assertEqual(len(ids), 4)  # each student gets their own session
        for sid in ids:
            self.call("POST", "/interview/end", {"session_id": sid})


if __name__ == "__main__":
    unittest.main()
