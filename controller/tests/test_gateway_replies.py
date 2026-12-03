"""Two small gateway reply rules from the 2026-11-24 council (runtime lens, minor findings).

    py -3.12 controller/tests/test_gateway_replies.py

1. audio_guard reads expected_turn as a whole number only when it is ASCII digits. Python's str.isdigit() is also
   True for a superscript two, which int() refuses; that ValueError was raised before do_POST's try block, so the
   request thread died with no reply and the edge showed 502. Anything else is passed on as given, so the engine
   answers 409 stale_turn.
2. do_GET's catch-all writes its 500 only when no reply was started. A route that already sent its 200 and then
   fails (GET /interview/setup sends the setup, then warms the clip cache) logs get_error with after_reply true and
   writes nothing more onto the socket.

Real gateway.Handler on a loopback port (test_turn_timing.FakeGateway). Invented data only.
"""
from __future__ import annotations

import json
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_turn_timing as base  # noqa: E402

import gateway  # noqa: E402


class AudioGuardDigitsTests(base.TurnTimingTests):
    def test_only_ascii_digits_are_read_as_a_turn(self) -> None:
        guard = gateway.audio_guard
        superscript_two = chr(0xB2)
        self.assertTrue(superscript_two.isdigit())                  # why isdigit() was not enough
        self.assertEqual(guard({"expected_turn": [superscript_two]})["expected_turn"], superscript_two)
        self.assertEqual(guard({"expected_turn": [chr(0x0664)]})["expected_turn"], chr(0x0664))   # an Arabic-Indic four
        self.assertEqual(guard({"expected_turn": ["12"]})["expected_turn"], 12)
        self.assertEqual(guard({"expected_turn": ["1234567890"]})["expected_turn"], "1234567890")  # longer than 9 digits

    def test_a_non_ascii_digit_in_the_query_gets_409_not_a_dropped_connection(self) -> None:
        sid = self.started()["session_id"]
        status, body = self.call(f"/interview/answer_audio?session_id={sid}&expected_turn=%C2%B2", b"RIFF" + bytes(64))
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)


class GetCatchAllTests(base.TurnTimingTests):
    def raw_get(self, path: str) -> bytes:
        with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=10) as sock:
            sock.sendall(f"GET {path} HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
            data = b""
            while True:
                piece = sock.recv(65536)
                if not piece:
                    return data
                data += piece

    def test_a_failure_after_the_reply_was_sent_writes_no_second_reply(self) -> None:
        with mock.patch.object(base.FakeGateway, "prewarm_bank", side_effect=RuntimeError("invented failure")):
            data = self.raw_get("/interview/setup")
        self.assertTrue(data.startswith(b"HTTP/1.0 200"), data[:80])
        self.assertEqual(data.count(b"HTTP/1."), 1, "only the 200 may be on the socket")
        _, lines = self.log_lines()
        errors = [line for line in lines if line["kind"] == "get_error"]
        self.assertEqual([(e["path"], e["error"], e["after_reply"]) for e in errors], [("/interview/setup", "RuntimeError", True)])

    def test_a_failure_before_any_reply_still_gets_500(self) -> None:
        with mock.patch.object(self.fake.interview, "setup", side_effect=RuntimeError("invented failure")):
            data = self.raw_get("/interview/setup")
        self.assertTrue(data.startswith(b"HTTP/1.0 500"), data[:80])
        self.assertEqual(data.count(b"HTTP/1."), 1)
        body = json.loads(data.split(b"\r\n\r\n", 1)[1])
        self.assertEqual(body, {"error": gateway.GET_FAILED})
        _, lines = self.log_lines()
        self.assertEqual([e["after_reply"] for e in lines if e["kind"] == "get_error"], [False])


# the timing tests run once, in test_turn_timing
for _cls in (AudioGuardDigitsTests, GetCatchAllTests):
    for _name in [name for name in vars(base.TurnTimingTests) if name.startswith("test_")]:
        setattr(_cls, _name, None)

if __name__ == "__main__":
    unittest.main(verbosity=2)
