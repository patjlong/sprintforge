"""Checks for controller/sfctl.py added 2026-10-15: python controller/tests/test_sfctl_field_kit.py (unittest, stdlib).

- doctor --no-start (setup's foreground supervisor already started the services) waits for gateway and backend
  /health the same way the starting path does, so backend /health no longer races the model load;
- collect (contract 10f) runs sfsetup's collect from the installed copy or the dev tree, with --to and --crash
  passed through, and needs neither systemd nor a working install;
- the report folders that `explain` reads skip the field kit's diag/ and feedback/ folders on the stick.
The Linux end-to-end runs (stop and status from a fresh shell, collect onto a fake stick) are in
deploy/ubuntu/tests/test_diag.py. Nothing here starts a service or touches the network.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import governor  # noqa: E402
import sfctl  # noqa: E402

CHECKS = ("check_units", "check_gpu", "check_torch", "check_ollama", "check_model", "check_residency", "check_backend",
          "check_gateway", "check_tts", "check_edge", "check_tls", "check_footprint", "check_quota")


class DoctorWaitTests(unittest.TestCase):
    def run_doctor(self, no_start: bool) -> tuple[list[float], str]:
        waits: list[float] = []

        def fake_wait(seconds: float) -> tuple[bool, bool]:
            waits.append(seconds)
            return True, True
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            for name in CHECKS:
                stack.enter_context(mock.patch.object(sfctl, name, return_value=(True, "ok")))
            stack.enter_context(mock.patch.object(sfctl, "wait_ready", side_effect=fake_wait))
            stack.enter_context(mock.patch.object(sfctl, "state_dir", return_value=Path(tmp)))
            stack.enter_context(mock.patch.object(governor, "have_systemd", return_value=False))
            stack.enter_context(mock.patch.object(governor, "models_config",
                                                  return_value={"live_model": "m", "fallback_model": "m",
                                                                "ollama_url": "http://127.0.0.1:1"}))
            stack.enter_context(contextlib.redirect_stdout(out))
            code = sfctl.cmd_doctor(mock.Mock(no_start=no_start, wait=123.0))
        self.assertEqual(code, 0, out.getvalue())
        return waits, out.getvalue()

    def test_no_start_still_waits_for_the_services(self) -> None:
        waits, text = self.run_doctor(no_start=True)
        self.assertEqual(waits, [123.0])                      # up to --wait seconds, nothing started
        self.assertIn("waited for the services: gateway up, backend ready", text)
        self.assertLess(text.index("waited for the services"), text.index("backend /health"))

    def test_without_no_start_and_without_systemd_nothing_changes(self) -> None:
        waits, text = self.run_doctor(no_start=False)         # the no-systemd doctor neither starts nor waits
        self.assertEqual(waits, [])
        self.assertNotIn("waited for the services", text)


class CollectTests(unittest.TestCase):
    def test_collect_runs_sfsetups_collect_with_its_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            with mock.patch.dict(os.environ, {"SF_HOME": tmp}), \
                    mock.patch.object(sfctl.subprocess, "call", side_effect=lambda cmd, env: calls.append((cmd, env)) or 0):
                code = sfctl.cmd_collect(mock.Mock(to="/media/x/elsewhere", crash="sf-edge.service", reason=None))
                sfctl.cmd_collect(mock.Mock(to=None, crash=None, reason="save-to-usb"))     # the edge's Save to USB
        self.assertEqual(code, 0)
        cmd, env = calls[0]
        self.assertEqual(cmd[1:], ["-m", "sfsetup", "collect", "--sf-home", tmp, "--to", "/media/x/elsewhere",
                                   "--crash", "sf-edge.service"])
        self.assertEqual(calls[1][0][1:], ["-m", "sfsetup", "collect", "--sf-home", tmp, "--reason", "save-to-usb"])
        base = Path(env["PYTHONPATH"])
        self.assertTrue((base / "sfsetup" / "diag.py").is_file(), base)   # the dev tree here, tools/sfsetup.d on the box
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")

    def test_collect_needs_no_systemd_on_linux(self) -> None:
        with mock.patch.object(sfctl.sys, "platform", "linux"), \
                mock.patch.object(sfctl, "supervisor_found", return_value=None), \
                mock.patch.object(sfctl, "box_only", return_value="box-only command"), \
                mock.patch.object(sfctl, "cmd_collect", return_value=0) as collect:
            self.assertEqual(sfctl.main(["collect", "--crash", "sf-edge.service"]), 0)
        self.assertEqual(collect.call_args[0][0].crash, "sf-edge.service")
        with mock.patch.object(sfctl.sys, "platform", "linux"),                 mock.patch.object(sfctl, "supervisor_found", return_value=None),                 mock.patch.object(sfctl, "cmd_collect", return_value=5) as collect:
            self.assertEqual(sfctl.main(["collect", "--reason", "save-to-usb"]), 5)    # exit 5 passes through
        self.assertEqual(collect.call_args[0][0].reason, "save-to-usb")

    def test_a_live_supervisor_switches_a_fresh_shell_to_no_systemd(self) -> None:
        with mock.patch.dict(os.environ, {"SF_NO_SYSTEMD": ""}), \
                mock.patch.object(sfctl, "supervisor_found", return_value=(4321, Path("/x/supervisor.pid"))), \
                mock.patch.object(sfctl, "box_only", return_value="stop here"):
            self.assertEqual(sfctl.main(["stop"]), 2)
            self.assertEqual(os.environ["SF_NO_SYSTEMD"], "1")

    def test_pid_files_include_sf_home_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"SF_HOME": tmp, "XDG_RUNTIME_DIR": ""}):
            files = sfctl.supervisor_pid_files()
        self.assertIn(Path(tmp) / "run" / "sprintforge" / "supervisor.pid", files)


class ReportDirTests(unittest.TestCase):
    def test_field_kit_folders_are_not_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reports = Path(tmp) / "stick" / "reports"
            for name in ("box-20261015-100000", "diag", "feedback", ".intake"):
                (reports / name).mkdir(parents=True)
            with mock.patch.object(sfctl, "stick_reports", return_value=reports), \
                    mock.patch.dict(os.environ, {"SF_HOME": str(Path(tmp) / "sf")}):
                self.assertEqual([d.name for d in sfctl.report_dirs()], ["box-20261015-100000"])


if __name__ == "__main__":
    unittest.main()
