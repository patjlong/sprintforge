"""Persistent offline options, shell command installation and bounded field evidence."""
import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sfsetup import diag, flow, install, util
from sfsetup.state import Paths, Report, State


class StationSetupTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Linux setup/start locks")
    def test_setup_and_start_exclude_each_other_but_setup_child_can_verify(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "controller"))
        import station_runtime
        ctx = self.ctx()
        root = Path(ctx.paths.root)
        child_code = "import station_runtime,sys;from pathlib import Path\nwith station_runtime.startup_lock(Path(sys.argv[1])): print('started')"
        env = dict(os.environ, PYTHONPATH=str(Path(station_runtime.__file__).parent))
        lock = flow._lock(ctx.paths, False)
        try:
            # A second setup and an unrelated Start both refuse before changes.
            with self.assertRaises(util.AlreadyRunning):
                flow._lock(ctx.paths, False)
            refused = subprocess.run([sys.executable, "-B", "-c", child_code, str(root)],
                                     env=dict(env, SF_SETUP_PID=""), capture_output=True, text=True)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("already running", refused.stderr)
            allowed = subprocess.run([sys.executable, "-B", "-c", child_code, str(root)],
                                     env=dict(env, SF_SETUP_PID=str(os.getpid())), capture_output=True, text=True)
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
        finally:
            lock.close()
        with station_runtime.startup_lock(root):
            with self.assertRaises(util.AlreadyRunning):
                flow._lock(ctx.paths, False)
        again = flow._lock(ctx.paths, False)
        again.close()

    def test_completed_setup_opens_chooser_without_waiting_for_selection(self):
        ctx = self.ctx()
        with mock.patch.dict(os.environ, {"DISPLAY": ":test"}), \
                mock.patch.object(flow.inst, "sfctl_env", return_value={}), \
                mock.patch.object(flow.subprocess, "Popen") as spawn, \
                mock.patch.object(flow, "set_launcher_icon"):
            flow.complete_touches(ctx)
        self.assertEqual(spawn.call_args.args[0][-1], "app")
        self.assertTrue(spawn.call_args.kwargs["start_new_session"])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        self.patcher.start(); self.addCleanup(self.patcher.stop)

    def ctx(self, **kw):
        opts = argparse.Namespace(dry_run=False, no_network=True, no_systemd=False, profile="box", kiosk=False, **kw)
        paths = Paths(str(self.home / "station"))
        ctx = util.Ctx(opts, paths, None)
        ctx.report = Report(None, paths)
        return ctx

    def test_airgap_flag_survives_resume_and_disables_network_fallback(self):
        opts = flow.build_parser().parse_args(["--airgap"])
        with mock.patch.object(util, "available_lan_ip", return_value="10.1.1.2"):
            flow.resolve_options(opts, {})
        self.assertTrue(opts.airgap)
        self.assertTrue(opts.no_network)
        saved = {"options": {key: getattr(opts, key) for key in flow.PERSISTED}}
        resumed = flow.build_parser().parse_args(["resume"])
        with mock.patch.object(util, "available_lan_ip", return_value=None):
            flow.resolve_options(resumed, saved)
        self.assertTrue(resumed.airgap)
        values = dict(install.env_values(self.ctx(airgap=True)))
        self.assertEqual(values["SF_AIRGAP"], "1")
        self.assertEqual(values["SF_AIRGAP_ACTIVE"], "1")
        self.assertEqual(values["SF_LAN_IP"], "127.0.0.1")

    def test_airgap_never_invokes_certificate_tool(self):
        ctx = self.ctx(airgap=True)
        with mock.patch.object(ctx, "run") as run:
            self.assertEqual(install.setup_tls(ctx), "leaf")
            run.assert_not_called()

    def test_airgap_off_in_env_overrides_an_older_resume_choice(self):
        root = self.home / "station"
        root.mkdir()
        (root / "env").write_text("SF_AIRGAP=0\n")
        opts = flow.build_parser().parse_args(["resume", "--sf-home", str(root)])
        with mock.patch.object(util, "available_lan_ip", return_value="10.1.1.2"):
            flow.resolve_options(opts, {"options": {"airgap": True}})
        self.assertFalse(opts.airgap)

    def test_explicit_airgap_environment_overrides_saved_install_mode(self):
        root = self.home / "station"
        root.mkdir()
        for requested, stored in (("1", "0"), ("0", "1")):
            (root / "env").write_text("SF_AIRGAP=" + stored + "\n")
            opts = flow.build_parser().parse_args(["resume", "--sf-home", str(root)])
            with mock.patch.dict(os.environ, {"SF_AIRGAP": requested}), mock.patch.object(util, "available_lan_ip", return_value="10.1.1.2"):
                flow.resolve_options(opts, {"options": {"airgap": stored == "1"}})
                self.assertEqual(dict(install.env_values(self.ctx(airgap=opts.airgap)))["SF_AIRGAP"], requested)
            self.assertEqual(opts.airgap, requested == "1")

    @unittest.skipUnless(os.name == "posix", "installed POSIX shell wrapper")
    def test_installed_wrapper_preserves_an_explicit_airgap_environment(self):
        folder = self.home / "bin"
        folder.mkdir()
        wrapper = folder / "sfctl"
        wrapper.write_text(install.SFCTL_WRAPPER)
        python = self.home / "venvs/gateway/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/sh\nprintf "%s" "$SF_AIRGAP"\n')
        python.chmod(0o755)
        for requested, stored in (("1", "0"), ("0", "1")):
            (self.home / "env").write_text("SF_AIRGAP=" + stored + "\n")
            done = subprocess.run(["sh", str(wrapper), "start"], env=dict(os.environ, SF_AIRGAP=requested),
                                  capture_output=True, text=True, timeout=5)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stdout, requested)

    def test_friendly_command_preserves_shell_settings_and_is_idempotent(self):
        ctx = self.ctx()
        (self.home / ".bashrc").write_text("# my settings\n")
        install.install_command(ctx)
        install.install_command(ctx)
        text = (self.home / ".bashrc").read_text()
        self.assertTrue(text.startswith("# my settings\n"))
        self.assertEqual(text.count("# SprintForge command PATH"), 1)
        wrapper = (self.home / ".local/bin/sprintforge").read_text()
        self.assertIn(' "$@"', wrapper)
        self.assertIn("bin/sfctl", wrapper.replace("\\", "/"))

    def test_live_evidence_is_allowlisted_and_scrubbed(self):
        place = diag.Place(str(self.home / "station"))
        seen = []
        def command(argv, *args, **kw):
            seen.append(argv)
            return 0, "token=secret-value\nmetadata only"
        with mock.patch.object(diag, "run_cmd", side_effect=command), mock.patch.object(diag.shutil, "which", return_value=None):
            text = diag.Scrubber([]).text(diag.runtime_text(place, diag.Clock(30)))
        self.assertNotIn("secret-value", text)
        self.assertIn("ip", [cmd[0] for cmd in seen])
        self.assertTrue(any("doctor" in cmd for cmd in seen))
        self.assertTrue(diag.allowed_file("diag", "runtime.txt"))
        self.assertFalse(diag.allowed_file("diag", "browser/professor/sign-in.html"))

    def test_bundle_size_cap_records_every_trim(self):
        root = self.home / "bundle"
        root.mkdir()
        (root / "runtime.txt").write_bytes(b"x" * 80000)
        (root / "system.txt").write_text("keep system")
        skipped = []
        with mock.patch.object(diag, "MAX_BUNDLE_BYTES", 70000):
            diag.cap_bundle(str(root), skipped)
        self.assertTrue(skipped)
        self.assertIn("trimmed", skipped[0]["why"])
        self.assertTrue((root / "system.txt").exists())

    def test_backwards_clock_does_not_suppress_new_crash_evidence(self):
        place = diag.Place(str(self.home / "station"))
        folder = Path(place.pending) / "fixture-crash-sf-edge"
        folder.mkdir(parents=True)
        with mock.patch.object(diag.time, "time", return_value=folder.stat().st_mtime - 3600):
            self.assertIsNone(diag._recent_crash(place, "sf-edge"))

    def test_intake_exposes_both_failed_command_channels(self):
        import field_intake
        folder = self.home / "run"
        folder.mkdir()
        (folder / "install.json").write_text(json.dumps({"status": "failed", "error": "command failed"}))
        (folder / "steps.jsonl").write_text(json.dumps({"kind": "command_failed", "exit_code": 7,
            "stdout_tail": "stdout diagnosis", "stderr_tail": "stderr diagnosis"}) + "\n")
        card = field_intake.parse_run(folder, self.home, field_intake.Notes())
        text = str(card.tails)
        self.assertIn("stdout diagnosis", text)
        self.assertIn("stderr diagnosis", text)


if __name__ == "__main__":
    unittest.main()
