"""Room moves, offline startup, ownership, setup identity and local window regressions."""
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
import app_window
import sfctl
import storage_capacity
from catalog import Catalog
from test_consent import acceptance
from test_http_api import FakeGateway, TEST_STUDENT


class StationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {"SF_HOME": str(self.home), "SF_PROFILE": "box",
            "SystemRoot": os.environ.get("SystemRoot", "C:\\Windows"),
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "SF_TLS_DIR": str(self.home / "tls"), "SF_PROF_TOKEN_FILE": str(self.home / "prof-token"),
            "SF_INTERNAL_SECRET_FILE": str(self.home / "internal-secret")}, clear=True)
        patcher.start(); self.addCleanup(patcher.stop)
        storage_capacity.reset_cache(); self.addCleanup(storage_capacity.reset_cache)  # no quota answer leaks between tests

    def test_no_network_auto_selects_loopback_and_preserves_explicit_mode(self):
        with mock.patch.object(sfctl.tls_ca, "probe_default_route", return_value=None), mock.patch.object(sfctl.tls_ca, "current_ips", return_value=[]):
            self.assertTrue(sfctl.refresh_lan_ip())
            self.assertTrue(sfctl.airgapped())
            self.assertEqual(os.environ["SF_LAN_IP"], "127.0.0.1")
            self.assertNotIn("SF_AIRGAP=1", (self.home / "env").read_text())
            self.assertFalse(sfctl.refresh_lan_ip())

    @unittest.skipUnless(os.name == "posix", "POSIX startup lock")
    def test_concurrent_startup_process_is_refused_by_the_shared_lock(self):
        code = "import station_runtime,sys;from pathlib import Path\nwith station_runtime.startup_lock(Path(sys.argv[1])):\n print('locked',flush=True)\n sys.stdin.read()\n"
        env = dict(os.environ, PYTHONPATH=str(Path(sfctl.__file__).parent))
        child = subprocess.Popen([sys.executable, "-B", "-c", code, str(self.home)], env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "locked")
            with self.assertRaisesRegex(RuntimeError, "already running"):
                with sfctl.station_runtime.startup_lock(self.home):
                    self.fail("a second start acquired the lock")
        finally:
            child.communicate(input="", timeout=5)

    def test_long_hostname_ca_name_is_capped_and_future_ca_is_rejected(self):
        import datetime as dt
        now = dt.datetime.now(dt.timezone.utc)
        name = sfctl.tls_ca._ca_name("lab-linux-Example-Workstation-00001", now)
        self.assertLessEqual(len(name.encode("ascii")), 64)
        future = {"not_before": now + dt.timedelta(hours=2), "not_after": now + dt.timedelta(days=30)}
        self.assertIn("clock", sfctl.tls_ca.ca_problem(future, [], [], now))

    def test_room_move_updates_env_even_with_old_services_running(self):
        (self.home / "env").write_text("SF_LAN_IP=10.1.1.2\nSF_FEEDBACK=0\n")
        os.environ["SF_LAN_IP"] = "10.1.1.2"
        with mock.patch.object(sfctl.tls_ca, "probe_default_route", return_value="10.2.2.3"), mock.patch.object(sfctl.tls_ca, "current_ips", return_value=["10.2.2.3"]):
            self.assertTrue(sfctl.refresh_lan_ip())
        self.assertIn("SF_FEEDBACK=0", (self.home / "env").read_text())
        self.assertIn("SF_LAN_IP=10.2.2.3", (self.home / "env").read_text())
        self.assertTrue((self.home / "state/restart-required").exists())
        self.assertEqual(len(list(self.home.glob("env.prev-*"))), 1)

    def test_foreign_ports_are_refused_before_credentials_or_tls(self):
        with mock.patch.object(sfctl, "port_open", return_value=True), mock.patch.object(sfctl.governor, "have_systemd", return_value=True), mock.patch.object(sfctl, "systemctl", return_value=subprocess.CompletedProcess([], 0, "123", "")), mock.patch.object(sfctl.station_runtime, "owned_listener", return_value=False), mock.patch.object(sfctl, "prepare_tls") as tls:
            self.assertFalse(sfctl.preflight_ports()[0])
            self.assertEqual(sfctl.cmd_start(argparse.Namespace()), 1)
            tls.assert_not_called()
        self.assertFalse((self.home / "prof-token").exists())

    @unittest.skipUnless(os.name == "posix", "Linux listener ownership")
    def test_a_listener_on_another_address_is_not_missed_by_the_loopback_probe(self):
        import socket
        with socket.socket() as listener:
            listener.bind(("127.0.0.2", 0))
            listener.listen()
            port = listener.getsockname()[1]
            self.assertFalse(sfctl.port_open(port))
            self.assertTrue(sfctl.station_runtime.listener_inodes(port))
            self.assertTrue(sfctl.station_runtime.owned_listener(port, os.getpid()))
        with mock.patch.object(sfctl, "port_open", return_value=False), \
                mock.patch.object(sfctl.station_runtime, "listener_inodes", return_value={"test-inode"}), \
                mock.patch.object(sfctl.station_runtime, "owned_listener", return_value=False), \
                mock.patch.object(sfctl.governor, "have_systemd", return_value=False), \
                mock.patch.object(sfctl, "supervisor_pid", return_value=None):
            self.assertFalse(sfctl.preflight_ports()[0])

    def test_tls_refresh_stops_running_units_before_replacing_the_identity(self):
        calls = []
        (self.home / "prof-token").write_text("existing-cookie-token")
        with contextlib.ExitStack() as stack:
            for name, value in (("preflight_ports", (True, "ours")), ("refresh_lan_ip", False),
                                ("services_running", True), ("write_internal_secret", None),
                                ("wait_ready", (True, True)), ("edge_ready", (True, "up")),
                                ("check_local_instance", (True, "ours")), ("to_terminal", True)):
                stack.enter_context(mock.patch.object(sfctl, name, return_value=value))
            stack.enter_context(mock.patch.object(sfctl, "check_edge", return_value=(True, "verified served leaf")))
            stack.enter_context(mock.patch.object(sfctl.governor, "internal_secret", return_value="same-secret"))
            stack.enter_context(mock.patch.object(sfctl.governor, "have_systemd", return_value=True))
            stack.enter_context(mock.patch.object(sfctl, "systemctl", return_value=subprocess.CompletedProcess([], 0, "", "")))
            stack.enter_context(mock.patch.object(sfctl, "stop_units", side_effect=lambda: (calls.append("stop") or (0, {}))))
            stack.enter_context(mock.patch.object(sfctl, "prepare_tls", side_effect=lambda: (calls.append("tls") or True)))
            self.assertEqual(sfctl.cmd_start(argparse.Namespace(wait=0, no_arm=True, kiosk=False, browser="auto", local_only=False)), 0)
        self.assertEqual(calls, ["stop", "tls"])
        # review 2026-11-09: the units were stopped, so this is a new launch and earlier professor cookies end
        self.assertNotEqual((self.home / "prof-token").read_text(), "existing-cookie-token")

    def start_once(self, running: bool) -> tuple[int, str]:
        """sprintforge start with every service call faked; running says whether SprintForge already ran."""
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for name, value in (("preflight_ports", (True, "ours")), ("refresh_lan_ip", False),
                                ("services_running", running), ("write_internal_secret", None), ("prepare_tls", True),
                                ("wait_ready", (True, True)), ("edge_ready", (True, "up")), ("lan_ip", "10.77.0.1"),
                                ("check_local_instance", (True, "ours")), ("to_terminal", True)):
                stack.enter_context(mock.patch.object(sfctl, name, return_value=value))
            stack.enter_context(mock.patch.object(sfctl, "check_edge", return_value=(True, "verified served leaf")))
            stack.enter_context(mock.patch.object(sfctl.governor, "internal_secret", return_value="same-secret"))
            stack.enter_context(mock.patch.object(sfctl.governor, "have_systemd", return_value=True))
            stack.enter_context(mock.patch.object(sfctl.governor, "output_path", return_value=None))
            stack.enter_context(mock.patch.object(sfctl, "systemctl", return_value=subprocess.CompletedProcess([], 0, "", "")))
            stack.enter_context(mock.patch.object(sfctl.tls_ca, "wanted", return_value=([], [])))
            stack.enter_context(mock.patch.object(sfctl.tls_ca, "ca_problem", return_value=""))
            (self.home / "tls").mkdir(exist_ok=True)
            (self.home / "tls" / "leaf.crt").write_text("x")
            stack.enter_context(contextlib.redirect_stdout(out))
            code = sfctl.cmd_start(argparse.Namespace(wait=0, no_arm=True, kiosk=False, browser="auto", local_only=False))
        return code, out.getvalue()

    def test_each_start_from_stopped_writes_a_new_professor_token(self):
        """review 2026-11-09: cookies are HMAC(token), so a professor sign-in must end when SprintForge restarts."""
        import prof_ticket
        token_file = self.home / "prof-token"
        seen = []
        for _ in range(2):
            code, text = self.start_once(running=False)
            self.assertEqual(code, 0, text)
            seen.append(token_file.read_text(encoding="ascii").strip())
            self.assertNotIn(seen[-1], text)                       # never printed
            self.assertNotIn("token=", text)                       # no professor link at all
            self.assertIn("SprintForge Professor (Room 2011)", text)
        self.assertNotEqual(seen[0], seen[1])
        self.assertEqual(len(seen[1]), 43)
        # a waiting ticket from the earlier launch is cleared, and refused
        ticket = prof_ticket.mint(token_file)
        self.start_once(running=False)
        self.assertEqual(list(prof_ticket.ticket_dir(token_file).iterdir()), [])
        self.assertFalse(prof_ticket.redeem(token_file, ticket))
        # a start while SprintForge already runs keeps the token, so signed-in professors stay signed in
        kept = token_file.read_text(encoding="ascii")
        code, text = self.start_once(running=True)
        self.assertEqual(code, 0, text)
        self.assertEqual(token_file.read_text(encoding="ascii"), kept)
        self.assertIn("sign-ins are kept", text)

    def test_disk_capacity_is_limited_by_filesystem_even_with_free_quota(self):
        probe = mock.Mock()
        probe.quota_info.return_value = {"has_quota": True, "limit_bytes": 80_000_000_000, "used_bytes": 1}
        with mock.patch.object(sfctl, "load_probe", return_value=probe), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=1000)):
            with self.assertRaisesRegex(ValueError, "disk or quota"):
                storage_capacity.require_space(self.home)

    def test_quota_capacity_is_limited_even_with_free_disk(self):
        probe = mock.Mock()
        probe.quota_info.return_value = {"has_quota": True, "limit_bytes": 10000, "used_bytes": 9999}
        with mock.patch.object(sfctl, "load_probe", return_value=probe), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=100_000_000_000)):
            with self.assertRaisesRegex(ValueError, "disk or quota"):
                storage_capacity.require_space(self.home)

    def test_quota_is_read_once_for_calls_close_together(self):
        probe = mock.Mock()
        probe.quota_info.return_value = {"has_quota": True, "limit_bytes": 80_000_000_000, "used_bytes": 1}
        with mock.patch.object(sfctl, "load_probe", return_value=probe) as load, mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=100_000_000_000)) as usage:
            storage_capacity.require_space(self.home)
            storage_capacity.require_space(self.home)
            self.assertEqual((load.call_count, probe.quota_info.call_count, usage.call_count), (1, 1, 2))
            # after the 30 seconds the quota is read again, with the probe that is already loaded
            stamp, remaining = storage_capacity._quota
            storage_capacity._quota = (stamp - storage_capacity.QUOTA_SECONDS - 1, remaining)
            storage_capacity.require_space(self.home)
            self.assertEqual((load.call_count, probe.quota_info.call_count), (1, 2))

    def test_a_broken_quota_tool_never_stops_an_exam(self):
        probe = mock.Mock()
        probe.quota_info.side_effect = OSError("quota: command not found")
        with mock.patch.object(sfctl, "load_probe", return_value=probe), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=100_000_000_000)):
            storage_capacity.require_space(self.home)   # no error: the filesystem has room
            storage_capacity.require_space(self.home)
            self.assertEqual(probe.quota_info.call_count, 1)   # the failure is cached like an answer
        storage_capacity.reset_cache()
        with mock.patch.object(sfctl, "load_probe", side_effect=RuntimeError("probe.py is damaged")), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=100_000_000_000)):
            storage_capacity.require_space(self.home)
        storage_capacity.reset_cache()
        with mock.patch.object(sfctl, "load_probe", return_value=probe), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=1000)):
            with self.assertRaisesRegex(ValueError, "less than 2 GB of usable disk or quota space"):
                storage_capacity.require_space(self.home)   # falls back to the filesystem's free space

    def test_low_space_messages(self):
        with mock.patch.object(sfctl, "load_probe", return_value=None), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=10**9)):
            with self.assertRaises(ValueError) as refused:
                storage_capacity.require_space(self.home)
            self.assertEqual(str(refused.exception), "The station has less than 2 GB of usable disk or quota space. Ask the professor to free space before continuing.")
            storage_capacity.require_space(self.home, reserve=50 * 10**6)   # 1 GB free is plenty for a session file
        with mock.patch.object(sfctl, "load_probe", return_value=None), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=10**6)):
            with self.assertRaises(ValueError) as refused:
                storage_capacity.require_space(self.home, reserve=50 * 10**6)
            self.assertEqual(str(refused.exception), "The station is almost out of disk or quota space. Ask the professor to free space before continuing.")

    def test_an_answer_is_refused_at_entry_but_a_turn_in_flight_still_saves(self):
        import shutil
        root = self.home / "source"
        shutil.copytree(Path(__file__).resolve().parents[2] / "config", root / "config")
        engine = FakeGateway(root).interview
        engine.set_config({"identity_check": "off"})
        with mock.patch("interview.threading.Thread.start"):
            sid = engine.start(None, "", acceptance(), {"first_name": "Ada", "last_name": "Sample", "jac_number": "123456789"})["session_id"]
        engine.speak.reset_mock()
        before = engine.get(sid)
        with mock.patch.object(sfctl, "load_probe", return_value=None), mock.patch.object(storage_capacity.shutil, "disk_usage", return_value=argparse.Namespace(free=10**9)):
            storage_capacity.reset_cache()
            with self.assertRaisesRegex(ValueError, "less than 2 GB"):
                engine.answer(sid, "An invented answer about sprints.")
            engine.speak.assert_not_called()                       # refused before the examiner said anything
            self.assertEqual(len(engine.get(sid)["turns"]), len(before["turns"]))
            # a turn already under way (the examiner has spoken its next line) must still reach the disk
            session = engine.get(sid)
            session["turns"].append({"t": "2026-11-11T00:00:00+00:00", "speaker": "student", "kind": "answer", "text": "Kept."})
            engine._save(session)
            self.assertEqual(engine.get(sid)["turns"][-1]["text"], "Kept.")

    def test_backend_loading_hides_lipsync_and_keeps_drawn_avatars(self):
        import shutil
        root = self.home / "source"
        shutil.copytree(Path(__file__).resolve().parents[2] / "config", root / "config")
        catalog = Catalog(root, lambda *args: None)
        catalog.backend_capabilities = lambda: {"ready": False, "loadable_avatars": []}
        self.assertFalse(any(a.get("render") == "lipsync" for a in catalog.avatars()))
        catalog.backend_capabilities = lambda: {"ready": True, "model_type": "wav2lip", "loadable_avatars": ["prof_duke_mt"]}
        self.assertIn("prof_duke", [a["id"] for a in catalog.avatars()])

    def test_native_entry_uses_local_window_and_professor_action(self):
        entry = app_window.install_entry(self.home, self.home / "applications")
        text = entry.read_text()
        self.assertIn("StartupWMClass=SprintForge", text)
        self.assertIn(" app --professor", text)
        self.assertIn("Actions=Professor;", text)
        self.assertIn('[Desktop Action Restart]\nName=Restart SprintForge\nExec=', text)
        self.assertIn('[Desktop Action Stop]\nName=Stop SprintForge\nExec=', text)
        self.assertTrue((self.home / "share/sprintforge.png").is_file())
        self.assertNotIn("token=", text)

    def test_chromium_is_app_mode_without_a_debug_listener_or_token(self):
        command = app_window.chrome_command("chromium", self.home, 8444)
        self.assertIn("--app=http://127.0.0.1:8444/?mode=live#/student", command)
        self.assertIn("--remote-debugging-pipe", command)
        self.assertIn("--class=SprintForge-Student", command)
        self.assertFalse(any("token=" in a or "remote-debugging-port" in a for a in command))

    def test_help_and_typo_are_available_without_a_box(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sfctl.main([]), 0)
            self.assertEqual(sfctl.main(["help", "airgap"]), 0)
            self.assertEqual(sfctl.main(["statsu"]), 2)
        self.assertIn("sprintforge professor", out.getvalue())
        self.assertIn("sprintforge status", out.getvalue())

    def test_airgap_guard_refuses_external_dns_and_sockets_before_network_io(self):
        script = """import network_policy,socket
network_policy.install_airgap_guard()
for action in (lambda: socket.getaddrinfo('example.invalid',443), lambda: socket.socket().connect(('192.0.2.1',443))):
    try: action()
    except PermissionError: print('blocked')
    else: raise AssertionError('external call escaped')
print(socket.getaddrinfo('127.0.0.1',8444)[0][4][0])
"""
        env = dict(os.environ, SF_AIRGAP="1", PYTHONPATH=str(Path(sfctl.__file__).parent))
        done = subprocess.run([sys.executable, "-B", "-c", script], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.count("blocked"), 2)
        self.assertIn("127.0.0.1", done.stdout)


class SetupIdentityTests(unittest.TestCase):
    def setUp(self):
        import shutil
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        shutil.copytree(Path(__file__).resolve().parents[2] / "config", root / "config")
        self.env = mock.patch.dict(os.environ, {"SF_PROFILE": "laptop"}, clear=True)
        self.env.start(); self.addCleanup(self.env.stop)
        self.engine = FakeGateway(root).interview
        self.engine.set_config({"avatar_id": "shadow"})

    def test_a_changed_preview_is_rejected_without_creating_a_session(self):
        revision = self.engine.setup()["revision"]
        self.engine.set_config({"questions": 1})
        with self.assertRaisesRegex(ValueError, "changed this exam"):
            self.engine.start(None, "", acceptance(), TEST_STUDENT, revision)
        self.assertEqual(list(self.engine.session_dir.glob("*.json")), [])

    def test_reconnect_keeps_the_session_and_repeats_the_current_question(self):
        current = self.engine.start(None, "", acceptance(), TEST_STUDENT, self.engine.setup()["revision"])
        resumed = self.engine.reconnect(current["session_id"], 42)
        self.assertEqual(resumed["session_id"], current["session_id"])
        self.assertEqual(resumed["question_number"], current["question_number"])
        self.assertEqual(self.engine.get(current["session_id"])["backend_session"], 42)


if __name__ == "__main__":
    unittest.main()
