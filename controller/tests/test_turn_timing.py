"""Per-turn timing in the session log (sprint 4 package F1).

    py -3.12 controller/tests/test_turn_timing.py

The real gateway.Handler on a loopback port with a real gateway.Session (so the session-log.jsonl is the file the
gateway writes), a throwaway app root (sfenv.make_root) and stubs for the model, the voice and speech recognition.
One typed answer and one spoken answer each write exactly one turn_timing event with whole, non-negative
milliseconds, an outcome (answered, draft, nothing_heard, timed_out, error, replayed or stale_turn) and answer_kind
(spoken or typed; a typed answer also has bytes 0); the engine's interview_turn line carries its stage times; the generate and clip events written
while a turn is handled carry that turn; and no line of the log holds what the student said. Invented data only.
"""
from __future__ import annotations

import http.client
import json
import sys
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase, make_root  # noqa: E402

import gateway  # noqa: E402
from catalog import Catalog  # noqa: E402
from decision import Decision  # noqa: E402
from interview import InterviewEngine  # noqa: E402
from test_consent import acceptance  # noqa: E402

TYPED = "INVENTED-TYPED-ANSWER about widgets turning slowly"
SPOKEN = "INVENTED-SPOKEN-ANSWER about widget gears"
TIMING_KEYS = {"session", "turn", "bytes", "asr_ms", "engine_ms", "total_ms", "outcome", "answer_kind"}
OUTCOMES = {"answered", "draft", "nothing_heard", "timed_out", "error", "replayed", "stale_turn"}
STAGE_KEYS = ("lock_wait_ms", "check_ms", "route_ms", "act_ms", "save_ms")


class Clarify:
    """A router that always hears a request to explain the question, so the engine rephrases it live (one generate)."""
    model = "stub-router"

    def choice(self, *args, **kwargs):
        return Decision("clarify", {"clarify": 0.9, "answered": 0.1}, 0.9, 0.8, 0.1, 1.0, False, 0.0, 1, "stub")


class FakeGateway:
    def __init__(self, root: Path, log_dir: Path) -> None:
        self.session = gateway.Session(log_dir, {})
        self.catalog = Catalog(root, self.session.event)
        self.interview = InterviewEngine(root, Clarify(), self.generate, self.speak, mock.Mock(), self.session.event,
                                         self.catalog, moves={"enabled": False})
        self.route = mock.Mock()
        self.route.status.return_value = {"ok": False}
        self.route.last_host = None
        self.tts_model = self.asr_model = None
        self.current_voice, self.model, self.audio_transport = "am_michael", "stub", "backend"
        self.tts_config, self.asr_config = {"enabled": False}, {"enabled": False}
        self.backend_python = None

    # the gateway's own methods write these events; the stubs write the same kinds the same way
    def generate(self, system: str, user: str, max_tokens: int = 80) -> str:
        self.session.event("generate", {"host": "stub", "ms": 1, "max_tokens": max_tokens})
        return "Can you give one example of that?"

    def speak(self, backend_session: int, text: str, interrupt: bool, clip: bool = True) -> None:
        self.session.event("clip_played", {"clip": "stub", "ms": 1})

    def transcribe(self, data: bytes, retain: bool = False) -> dict:
        self.session.event("asr", {"audio_seconds": 1.0, "seconds": 0.01, "chars": len(SPOKEN), "words": 6,
                                   "model": "stub", "rtf": 0.01})
        return {"text": SPOKEN, "words": [], "model_id": "stub", "rtf": 0.01, "audio_seconds": 1.0, "seconds": 0.01,
                "recording": {"wav": b"RIFF" + bytes(40), "duration": 1.0, "waveform": [0.1, 0.2]}}

    def prewarm_bank(self, choice=None):
        pass

    def tts_voices(self):
        return []


class TurnTimingTests(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_env(SPRINTFORGE_RECORDINGS_ROOT=str(self.tmp / "recordings"))
        self.root = make_root(self.tmp)
        self.fake = FakeGateway(self.root, self.tmp / "gateway-session")
        patches = [mock.patch.object(gateway.Handler, "gateway", self.fake, create=True),
                   mock.patch.object(InterviewEngine, "_prewarm_priors", lambda *args: None),
                   mock.patch.object(InterviewEngine, "_prior", lambda *args: {})]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path: str, body: bytes) -> tuple[int, dict]:
        with closing(http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)) as conn:
            conn.request("POST", path, body=body, headers={"Content-Type": "application/json", "Connection": "close"})
            # The response body can arrive before timed_turn writes its log. Keep the socket open after
            # HTTPConnection releases it so the test can wait for the server to finish the request.
            with conn.sock.dup() as peer:
                response = conn.getresponse()
                payload = json.loads(response.read())
                self.assertEqual(peer.recv(1), b"")
            return response.status, payload

    def log_lines(self) -> tuple[str, list[dict]]:
        text = self.fake.session.events.read_text(encoding="utf-8")
        return text, [json.loads(line) for line in text.splitlines() if line.strip()]

    def started(self) -> dict:
        student = {"first_name": "Invented", "last_name": "Student", "jac_number": "000000001"}
        return self.fake.interview.start(7, "Invented Student", acceptance(), student)

    def check_timing(self, timing: dict, sid: str, turn: int, outcome: str, answer_kind: str = "spoken") -> None:
        self.assertEqual(timing["kind"], "turn_timing")
        self.assertEqual(set(timing) - {"time", "kind", "submission_id"}, TIMING_KEYS)
        self.assertIn(timing["outcome"], OUTCOMES)
        self.assertEqual((timing["session"], timing["turn"], timing["outcome"]), (sid, turn, outcome))
        self.assertEqual(timing["answer_kind"], answer_kind)
        for key in ("turn", "bytes", "asr_ms", "engine_ms", "total_ms"):
            self.assertIs(type(timing[key]), int, key)
            self.assertGreaterEqual(timing[key], 0, key)

    def test_a_typed_and_a_spoken_answer_each_write_one_timeline(self) -> None:
        state = self.started()
        sid = state["session_id"]
        typed_turn = state["audio_turn"] + 1
        status, after = self.call("/interview/answer", json.dumps({"session_id": sid, "text": TYPED}).encode())
        self.assertEqual(status, 200, after)
        spoken_turn = after["audio_turn"] + 1
        status, body = self.call(f"/interview/answer_audio?session_id={sid}", b"RIFF" + bytes(100))
        self.assertEqual(status, 200, body)

        text, lines = self.log_lines()
        timings = [line for line in lines if line["kind"] == "turn_timing"]
        self.assertEqual(len(timings), 2, timings)
        self.check_timing(timings[0], sid, typed_turn, "answered", "typed")
        self.assertEqual((timings[0]["bytes"], timings[0]["asr_ms"]), (0, 0))
        self.check_timing(timings[1], sid, spoken_turn, "answered")
        self.assertEqual(timings[1]["bytes"], 104)

        turns = [line for line in lines if line["kind"] == "interview_turn"]
        self.assertEqual([line["turn"] for line in turns], [typed_turn, spoken_turn])
        for line in turns:
            for key in STAGE_KEYS:
                self.assertIs(type(line[key]), int, key)
                self.assertGreaterEqual(line[key], 0, key)

        for turn in (typed_turn, spoken_turn):     # the events written while the turn ran carry it
            kinds = {line["kind"] for line in lines if line.get("turn") == turn and line.get("session") == sid}
            self.assertTrue({"generate", "clip_played", "interview_turn", "turn_timing"} <= kinds, (turn, kinds))
        self.assertIn("asr", {line["kind"] for line in lines if line.get("turn") == spoken_turn})
        before = [line for line in lines if line["kind"] == "clip_played"][0]  # the opening line, before any answer
        self.assertNotIn("turn", before)

        self.assertNotIn("INVENTED-TYPED-ANSWER", text)       # never what the student said
        self.assertNotIn("INVENTED-SPOKEN-ANSWER", text)
        self.assertNotIn("widgets turning", text)

    def test_an_answer_that_fails_still_writes_its_timing_and_clears_the_turn(self) -> None:
        sid = self.started()["session_id"]
        with mock.patch.object(InterviewEngine, "answer", side_effect=RuntimeError("stub failure")):
            status, _ = self.call("/interview/answer", json.dumps({"session_id": sid, "text": TYPED}).encode())
        self.assertEqual(status, 500)
        self.fake.session.event("after_the_turn", {})
        _, lines = self.log_lines()
        timings = [line for line in lines if line["kind"] == "turn_timing"]
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0]["outcome"], "error")
        self.assertNotIn("turn", [line for line in lines if line["kind"] == "after_the_turn"][0])

    def test_a_recording_with_nothing_in_it_is_timed_as_nothing_heard(self) -> None:
        sid = self.started()["session_id"]
        with mock.patch.object(FakeGateway, "transcribe", lambda *a, **k: {"text": " ", "words": [], "seconds": 0.0,
                                                                          "recording": None}):
            status, body = self.call(f"/interview/answer_audio?session_id={sid}", b"RIFF")
        self.assertEqual((status, body.get("nothing_heard")), (200, True))
        _, lines = self.log_lines()
        self.assertEqual([line["outcome"] for line in lines if line["kind"] == "turn_timing"], ["nothing_heard"])


    def timings(self) -> list[dict]:
        return [line for line in self.log_lines()[1] if line["kind"] == "turn_timing"]

    def test_a_replayed_answer_is_timed_as_replayed_typed_or_spoken(self) -> None:
        """Council minor (2026-11-24): a retry after a lost reply was logged as answered, with zero speech recognition
        time, so turn_stages counted it as a real turn. It is now its own outcome, and the typed one says typed."""
        state = self.started()
        sid = state["session_id"]
        typed = {"session_id": sid, "text": TYPED, "submission_id": "t-1", "expected_turn": state["audio_turn"]}
        self.assertEqual(self.call("/interview/answer", json.dumps(typed).encode())[0], 200)
        status, body = self.call("/interview/answer", json.dumps(typed).encode())
        self.assertEqual((status, body.get("answer_replayed")), (200, True))
        turn = len(self.fake.interview.get(sid)["turns"])
        query = f"/interview/answer_audio?session_id={sid}&expected_turn={turn}&submission_id=a-1"
        self.assertEqual(self.call(query, b"RIFF" + bytes(100))[0], 200)
        status, body = self.call(query, b"RIFF" + bytes(100))
        self.assertEqual((status, body.get("answer_replayed")), (200, True))
        rows = [(t["outcome"], t["answer_kind"], t["bytes"]) for t in self.timings()]
        self.assertEqual(rows, [("answered", "typed", 0), ("replayed", "typed", 0), ("answered", "spoken", 104),
                                ("replayed", "spoken", 104)])
        self.assertEqual([t.get("submission_id") for t in self.timings()], ["t-1", "t-1", "a-1", "a-1"])
        for row in self.timings():
            self.assertEqual(set(row) - {"time", "kind"}, TIMING_KEYS | {"submission_id"})

    def test_a_spoken_retry_that_waited_on_the_lock_is_timed_as_replayed(self) -> None:
        """Council bench major (2026-11-24): a retry sent while the first upload was still running passes the
        precheck, runs speech recognition, then gets the saved result from answer(). It was logged as answered,
        so turn_stages ranked it as a second spoken turn. Simulated by making the precheck miss the saved id."""
        state = self.started()
        sid = state["session_id"]
        query = f"/interview/answer_audio?session_id={sid}&expected_turn={state['audio_turn']}&submission_id=a-2"
        self.assertEqual(self.call(query, b"RIFF" + bytes(100))[0], 200)
        with mock.patch.object(self.fake.interview, "precheck", return_value=None):
            status, body = self.call(query, b"RIFF" + bytes(100))
        self.assertEqual((status, body.get("answer_replayed")), (200, True))
        self.assertEqual([(t["outcome"], t.get("submission_id")) for t in self.timings()],
                         [("answered", "a-2"), ("replayed", "a-2")])

    def test_a_timed_out_spoken_retry_that_waited_on_the_lock_is_timed_as_replayed(self) -> None:
        """Codex council re-vote, MINOR (draft), 2026-11-24: a timed-out spoken retry that missed the early precheck
        reached time_up, which returned answer_replayed, yet both requests were logged as timed_out and inflated the
        timeout count. Simulated by making the precheck miss the saved id, as in the test above."""
        state = self.started()
        sid = state["session_id"]
        query = f"/interview/answer_audio?session_id={sid}&expected_turn={state['audio_turn']}&submission_id=a-3&timed_out=1"
        status, first = self.call(query, b"RIFF" + bytes(100))
        self.assertEqual((status, first.get("timed_out")), (200, True), first)
        with mock.patch.object(self.fake.interview, "precheck", return_value=None):
            status, body = self.call(query, b"RIFF" + bytes(100))
        self.assertEqual((status, body.get("answer_replayed")), (200, True), body)
        self.assertEqual([(t["outcome"], t.get("submission_id")) for t in self.timings()],
                         [("timed_out", "a-3"), ("replayed", "a-3")])
        self.assertEqual(len([t for t in self.fake.interview.get(sid)["turns"] if t.get("submission_id") == "a-3"]), 1)

    def test_a_stale_answer_is_timed_as_stale_turn_typed_or_spoken(self) -> None:
        state = self.started()
        sid = state["session_id"]
        old = state["audio_turn"]
        self.assertEqual(self.call("/interview/answer", json.dumps({"session_id": sid, "text": TYPED, "expected_turn": old}).encode())[0], 200)
        status, body = self.call("/interview/answer", json.dumps({"session_id": sid, "text": TYPED, "expected_turn": old}).encode())
        self.assertEqual((status, body.get("code")), (409, "stale_turn"))
        status, body = self.call(f"/interview/answer_audio?session_id={sid}&expected_turn={old}", b"RIFF" + bytes(100))
        self.assertEqual((status, body.get("code")), (409, "stale_turn"))
        self.assertEqual([(t["outcome"], t["answer_kind"]) for t in self.timings()],
                         [("answered", "typed"), ("stale_turn", "typed"), ("stale_turn", "spoken")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
