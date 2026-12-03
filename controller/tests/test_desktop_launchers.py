"""Desktop sign-in regressions: no credential in process arguments, profiles separated, no needless restart."""
import argparse
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sfctl


class DesktopLaunchTests(unittest.TestCase):
    def test_professor_handoff_is_private_and_student_uses_a_separate_profile(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            # Resolve so a Windows 8.3 temp path (RUNNER~1) matches the URI sfctl builds.
            root = Path(tmp).resolve()
            token = root / "run" / "prof-token"
            token.parent.mkdir()
            token.write_text("test-shared-professor-credential", encoding="utf-8")
            stack.enter_context(mock.patch.dict(os.environ, {"SF_HOME": str(root), "DISPLAY": ":test",
                "SF_PROF_TOKEN_FILE": str(token), "SF_INTERNAL_SECRET_FILE": "not-for-the-browser"}))
            stack.enter_context(mock.patch.object(sfctl, "find_browser", return_value=("firefox", "/usr/bin/firefox")))
            spawn = stack.enter_context(mock.patch.object(sfctl.subprocess, "Popen"))
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(sfctl.open_view("professor"), 0)
            prof = spawn.call_args
            self.assertEqual(sfctl.open_view("student"), 0)
            student = spawn.call_args
            self.assertNotEqual(prof.args[0][2], student.args[0][2])
            self.assertNotIn("test-shared-professor-credential", str(prof) + output.getvalue())
            self.assertFalse(any(k.startswith("SF_") for k in prof.kwargs["env"]))
            handoff = root / "browser" / "professor" / "sign-in.html"
            self.assertIn("/prof?token=test-shared-professor-credential", handoff.read_text())
            self.assertEqual(prof.args[0][-1], handoff.as_uri())
            self.assertEqual(student.args[0][-1], sfctl.kiosk_url())
            if os.name != "nt":
                self.assertEqual(handoff.stat().st_mode & 0o777, 0o600)
                self.assertEqual(handoff.parent.stat().st_mode & 0o777, 0o700)

    def test_open_ready_station_keeps_professor_token_and_running_services(self):
        with mock.patch.object(sfctl, "desktop_session", return_value=True), \
             mock.patch.object(sfctl, "check_local_instance", return_value=(True, "ready")), \
             mock.patch.object(sfctl, "cmd_start") as start, \
             mock.patch.object(sfctl, "open_view", return_value=0) as view:
            self.assertEqual(sfctl.cmd_open(argparse.Namespace(view="professor", browser="auto", wait=300)), 0)
            start.assert_not_called()
            view.assert_called_once_with("professor", "auto")

    def test_failed_station_start_does_not_open_broken_professor_page(self):
        with mock.patch.object(sfctl, "desktop_session", return_value=True), \
             mock.patch.object(sfctl, "check_local_instance", return_value=(False, "stopped")), \
             mock.patch.dict(os.environ, {"SF_NO_SYSTEMD": "0"}), \
             mock.patch.object(sfctl, "cmd_start", return_value=1), \
             mock.patch.object(sfctl, "open_view") as view:
            self.assertEqual(sfctl.cmd_open(argparse.Namespace(view="professor", browser="auto", wait=300)), 1)
            view.assert_not_called()

    def test_missing_token_refuses_without_starting_a_browser(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.dict(os.environ, {"SF_HOME": tmp, "DISPLAY": ":test", "SF_PROF_TOKEN_FILE": tmp + "/missing"}), \
             mock.patch.object(sfctl, "find_browser", return_value=("firefox", "firefox")), \
             mock.patch.object(sfctl.subprocess, "Popen") as spawn, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sfctl.open_view("professor"), 1)
            spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
