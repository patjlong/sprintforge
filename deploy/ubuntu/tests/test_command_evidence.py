"""Actual subprocess failures retain bounded, scrubbed evidence without a model or service."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sfsetup import events, util
from sfsetup.state import Paths, Report


class CommandEvidenceTests(unittest.TestCase):
    def test_stdout_and_stderr_failure_tails_reach_the_end_error_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(str(Path(tmp) / "box"))
            ctx = util.Ctx(argparse.Namespace(dry_run=False, no_network=True), paths, None)
            ctx.report = Report(None, paths)
            script = "import sys;print('stdout diagnosis');print('stderr diagnosis',file=sys.stderr);sys.exit(8)"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(util.SetupError) as caught:
                ctx.run([sys.executable, "-c", script])
            self.assertIn("stdout diagnosis", str(caught.exception))
            self.assertIn("stderr diagnosis", str(caught.exception))
            rows = [json.loads(line) for line in (Path(ctx.report.dir) / "steps.jsonl").read_text().splitlines()]
            row = next(row for row in rows if row["kind"] == "command_failed")
            self.assertIn("stdout diagnosis", row["stdout_tail"])
            self.assertIn("stderr diagnosis", row["stderr_tail"])
    def test_failed_uncaptured_command_reaches_report_and_events_without_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(str(Path(tmp) / "box"))
            ctx = util.Ctx(argparse.Namespace(dry_run=False, no_network=True), paths, None)
            ctx.report = Report(None, paths)
            script = Path(tmp) / "failure.py"
            script.write_text("import sys\nsys.stderr.write('x'*20000+'\\nTLS CA name exceeds 64 bytes\\n"
                              "token=credential-value\\nAuthorization: Bearer another-value\\n')\nsys.exit(7)\n")
            logged = []
            with mock.patch.object(events, "log", side_effect=logged.append), \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaisesRegex(util.SetupError, "TLS CA name"):
                ctx.run([sys.executable, str(script)], log_cmd=False)
            rows = [json.loads(line) for line in (Path(ctx.report.dir) / "steps.jsonl").read_text().splitlines()]
            rec = next(row for row in rows if row["kind"] == "command_failed")
            self.assertEqual(rec["exit_code"], 7)
            self.assertLessEqual(len(rec["stderr_tail"]), util.ERROR_TAIL_CHARS)
            saved = json.dumps(rows) + "\n".join(logged)
            self.assertNotIn("credential-value", saved)
            self.assertNotIn("another-value", saved)
            self.assertIn("TLS CA name exceeds 64 bytes", saved)

    def test_capture_false_success_keeps_existing_return_contract(self):
        ctx = util.Ctx(argparse.Namespace(dry_run=False, no_network=True), None, None)
        with contextlib.redirect_stdout(io.StringIO()):
            rc, out, err = ctx.run([sys.executable, "-c", "pass"])
        self.assertEqual((rc, out, err), (0, "", ""))

    def test_private_key_and_query_ticket_removed(self):
        text = "-----BEGIN PRIVATE KEY-----\n" + "A" * 70 + "\n-----END PRIVATE KEY-----\n?k=ticket123&t=more123"
        tail = util.diagnostic_tail(text)
        self.assertNotIn("A" * 70, tail)
        self.assertNotIn("ticket123", tail)
        self.assertNotIn("more123", tail)


if __name__ == "__main__":
    unittest.main()
