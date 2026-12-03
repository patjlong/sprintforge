"""App launch, reuse, local readiness, and room moves. No browser, GPU or systemd required."""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_window
import app_launcher
import sfctl

ROOT = Path(__file__).resolve().parents[2]


class WindowTests(unittest.TestCase):
    def test_kiosk_fallback_reuses_its_window_and_keeps_professor_token_off_argv(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            token = home / "token"
            token.write_text("private-test-token")
            with mock.patch.dict(os.environ, {"SF_PROF_TOKEN_FILE": str(token)}), \
                    mock.patch.object(sfctl, "find_browser", return_value=("firefox", "firefox")), \
                    mock.patch.object(app_window.shutil, "which", return_value=None), \
                    mock.patch.object(app_window.subprocess, "Popen") as spawn:
                spawn.return_value.poll.return_value = None
                window = app_window.KioskWindow(home, 9444, True)
                window.show(True)
                window.show(True)
                spawn.assert_called_once()
                command = " ".join(spawn.call_args.args[0])
                self.assertNotIn("private-test-token", command)
                self.assertIn("professor.html", command)
                self.assertNotIn("SF_PROF_TOKEN_FILE", spawn.call_args.kwargs["env"])
                self.assertIn("private-test-token", window.bootstrap.read_text())
                with self.assertRaisesRegex(RuntimeError, "locked"):
                    window.show(False)
                spawn.return_value.terminate.assert_not_called()
                window.close()
                self.assertFalse(window.bootstrap.exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "private browser pipes need Linux")
    def test_private_chrome_pipes_navigate_and_focus_one_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            browser = home / "fake-browser"
            browser.write_text('''#!/usr/bin/python3
import json, os
buffer = b""
navigations = focuses = 0
while True:
    while b"\\0" not in buffer:
        chunk = os.read(3, 65536)
        if not chunk:
            raise SystemExit(0)
        buffer += chunk
    raw, buffer = buffer.split(b"\\0", 1)
    command = json.loads(raw)
    method = command["method"]
    result = {}
    if method == "Target.getTargets":
        result = {"targetInfos": [{"type": "page", "targetId": "one-window"}]}
    elif method == "Target.attachToTarget":
        result = {"sessionId": "one-session"}
    elif method == "Page.navigate":
        navigations += 1
    elif method == "Target.activateTarget":
        focuses += 1
    elif method == "Test.state":
        result = {"navigations": navigations, "focuses": focuses}
    os.write(4, json.dumps({"id": command["id"], "result": result}).encode() + b"\\0")
''', encoding="utf-8")
            browser.chmod(0o755)
            window = app_window.ChromeWindow(str(browser), home, 9444)
            try:
                window.show(False)
                window.show(False)
                self.assertEqual(window.call("Test.state"), {"navigations": 1, "focuses": 2})
                token = home / "token"
                token.write_text("test-token")
                with mock.patch.dict(os.environ, {"SF_PROF_TOKEN_FILE": str(token)}):
                    with self.assertRaisesRegex(RuntimeError, "locked"):
                        window.show(True)
                    professor = app_window.ChromeWindow(str(browser), home, 9444, True)
                    try:
                        professor.show(True)
                        professor.show(True)
                        self.assertEqual(professor.call("Test.state"), {"navigations": 1, "focuses": 2})
                    finally:
                        professor.close()
                self.assertEqual(window.call("Test.state"), {"navigations": 1, "focuses": 2})
                self.assertTrue(window.alive())
            finally:
                window.close()

    def test_chrome_is_an_app_on_loopback_with_private_profile_and_kiosk_policy(self):
        command = app_window.chrome_command("chrome", Path("box-home"), 9444)
        self.assertIn("--app=http://127.0.0.1:9444/?mode=live#/student", command)
        self.assertIn("--class=SprintForge-Student", command)
        self.assertIn("--user-data-dir=" + str(Path("box-home/app-window/student/chromium")), command)
        professor = app_window.chrome_command("chrome", Path("box-home"), 9444, True)
        self.assertIn("--app=about:blank", professor)
        self.assertNotEqual(app_window.socket_path(Path("home"), False), app_window.socket_path(Path("home"), True))
        self.assertIn("--user-data-dir=" + str(Path("box-home/app-window/professor/chromium")), professor)
        self.assertIn(app_window.AUTOPLAY, command)
        self.assertIn("--remote-debugging-pipe", command)
        self.assertFalse(any("remote-debugging-port" in arg for arg in command))

    def test_professor_url_uses_the_loopback_token_exchange(self):
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "token"
            token.write_text("local-test-token")
            with mock.patch.dict(os.environ, {"SF_PROF_TOKEN_FILE": str(token), "SF_LAN_IP": "invalid"}):
                self.assertEqual(app_window.local_url(9444, True), "http://127.0.0.1:9444/prof?token=local-test-token")

    def test_second_launch_requests_existing_window_without_spawning(self):
        with mock.patch.object(app_window, "request_window", return_value=True) as request, \
                mock.patch.object(app_window.subprocess, "Popen") as spawn, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app_window.open_window(Path("home"), 9444, True), 0)
        request.assert_called_once_with(Path("home"), True)
        spawn.assert_not_called()

    def test_chrome_reuse_focuses_without_reloading_an_exam(self):
        window = object.__new__(app_window.ChromeWindow)
        window.professor = False
        window.port, window.target = 9444, "test-target"
        window.url = app_window.local_url(9444, False)
        window.call = mock.Mock()
        window.show(False)
        window.call.assert_called_once_with("Target.activateTarget", targetId="test-target")

    def test_chrome_rejects_role_switch_without_navigating_or_focusing(self):
        window = object.__new__(app_window.ChromeWindow)
        window.professor = False
        window.port, window.target, window.url = 9444, "test-target", None
        window.call = mock.Mock()
        with mock.patch.object(app_window, "local_url", return_value="http://127.0.0.1:9444/prof?token=example"):
            with self.assertRaisesRegex(RuntimeError, "locked"):
                window.show(True)
        window.call.assert_not_called()

    def test_main_app_shows_chooser_without_starting_or_touching_a_role_window(self):
        with mock.patch.object(sfctl, "desktop_session", return_value=True), \
                mock.patch.object(app_launcher, "launch", return_value=0) as launch, \
                mock.patch.object(sfctl, "cmd_start") as start, \
                mock.patch.object(app_window, "open_window") as window:
            for student, professor, role in ((False, False, None), (True, False, "student"), (False, True, "professor")):
                args = argparse.Namespace(install_entry=False, student=student, professor=professor, wait=30)
                self.assertEqual(sfctl.cmd_app(args), 0)
                self.assertEqual(launch.call_args.args[1:], (role, 30))
        start.assert_not_called()
        window.assert_not_called()

    def test_role_worker_does_not_restart_a_ready_station(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sfctl, "sf_home", return_value=Path(tmp)), \
                mock.patch.object(sfctl, "desktop_session", return_value=True), \
                mock.patch.object(sfctl, "check_local_instance", return_value=(True, "ready")), \
                mock.patch.object(sfctl, "cmd_start") as start, \
                mock.patch.object(app_window, "open_window", return_value=0) as window:
            args = argparse.Namespace(install_entry=False, student=False, professor=True, wait=30, startup_worker=True)
            self.assertEqual(sfctl.cmd_app(args), 0)
            window.assert_called_once_with(Path(tmp), sfctl.KIOSK_PORT, True)
        start.assert_not_called()

    def test_startup_terminal_keeps_failure_visible_and_uses_explicit_role(self):
        args = argparse.Namespace(role=None, python="test-python", controller="controller.py", wait=30)
        with mock.patch("builtins.input", side_effect=["2", ""]) as prompt, \
                mock.patch.object(app_launcher.subprocess, "call", return_value=7) as run:
            self.assertEqual(app_launcher.terminal(args), 7)
        self.assertIn("--professor", run.call_args.args[0])
        self.assertIn("--startup-worker", run.call_args.args[0])
        self.assertIn("Read the error", prompt.call_args.args[0])

    def test_worker_refuses_to_start_without_a_choice(self):
        with self.assertRaisesRegex(ValueError, "Choose"):
            app_launcher.worker_command("python", "sfctl.py", None, 30)

    def test_webkit_requires_actual_gstreamer_webrtc_plugins(self):
        gi = types.ModuleType("gi")
        gi.require_version = mock.Mock()
        repository = types.ModuleType("gi.repository")
        repository.GLib, repository.Gtk, repository.WebKit2 = mock.Mock(), mock.Mock(), mock.Mock()
        repository.Gst = mock.Mock()
        repository.Gst.ElementFactory.find.side_effect = lambda name: None if name == "webrtcbin" else object()
        with mock.patch.dict(sys.modules, {"gi": gi, "gi.repository": repository}):
            with self.assertRaisesRegex(RuntimeError, "WebRTC"):
                app_window.webkit_modules()
            repository.Gst.ElementFactory.find.side_effect = None
            repository.Gst.ElementFactory.find.return_value = object()
            self.assertEqual(len(app_window.webkit_modules()), 3)


def load_backend(name, file, state):
    profile = types.SimpleNamespace(sf_profile=lambda: "laptop", is_box_profile=lambda: True)
    with mock.patch.dict(sys.modules, {"src.server.state": types.SimpleNamespace(state=state),
                                      "src.utils.paths": profile,
                                      "src.utils.logging": types.SimpleNamespace(logger=mock.Mock())}):
        spec = importlib.util.spec_from_file_location(name, ROOT / file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class IceAndBackendTests(unittest.TestCase):
    def test_box_ice_includes_loopback_even_with_old_env_and_no_flag(self):
        ice = load_backend("app_ice", "upstream/src/server/aioice_patch.py", None)
        for flag in ("0", "1", ""):
            with mock.patch.dict(os.environ, {"SF_ICE_LOOPBACK": flag}), \
                    mock.patch.dict(os.environ, {"SF_PROFILE": "box"}), \
                    mock.patch.object(ice, "lan_ip", return_value="10.1.0.2"):
                self.assertEqual(ice.host_addresses(), ["10.1.0.2", "127.0.0.1"])
        self.assertFalse(ice.applied)  # importing on the laptop never patched aioice

    def test_box_media_udp_defaults_inside_the_team_range(self):
        ice = load_backend("app_ice_udp", "upstream/src/server/aioice_patch.py", None)
        clean = {k: v for k, v in os.environ.items() if k not in ("SF_PROFILE", "SF_UDP_MIN", "SF_UDP_MAX")}
        cases = [({"SF_PROFILE": "box"}, (8601, 8698)),
                 ({"SF_PROFILE": "laptop8g"}, (50000, 50199)),
                 ({"SF_PROFILE": "box", "SF_UDP_MIN": "8650", "SF_UDP_MAX": "8660"}, (8650, 8660)),
                 ({"SF_PROFILE": "box", "SF_UDP_MIN": "50000", "SF_UDP_MAX": "50199"}, (50000, 50199)),
                 ({"SF_PROFILE": "box", "SF_UDP_MIN": "8690", "SF_UDP_MAX": "8610"}, (8601, 8698)),
                 ({"SF_PROFILE": "box", "SF_UDP_MIN": "", "SF_UDP_MAX": ""}, (8601, 8698)),
                 ({"SF_PROFILE": "laptop8g", "SF_UDP_MIN": "x"}, (50000, 50199))]
        for env, want in cases:
            with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
                self.assertEqual(ice.udp_range(), want, env)

    def test_ice_without_network_still_has_loopback(self):
        ice = load_backend("app_offline_ice", "upstream/src/server/aioice_patch.py", None)
        with mock.patch.object(ice, "lan_ip", return_value=None):
            self.assertEqual(ice.host_addresses(), ["127.0.0.1"])

    def test_backend_excludes_clip_only_folders_from_live_wav2lip(self):
        state = types.SimpleNamespace(config=types.SimpleNamespace(model=types.SimpleNamespace(type="wav2lip", avatar_id="prof_duke")),
                                      server_ready=True)
        health = load_backend("app_health", "upstream/src/server/routes/health.py", state)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("wav2lip-ready", "musetalk-clips"):
                folder = root / name
                (folder / "full_imgs").mkdir(parents=True)
                (folder / "full_imgs/0.png").write_bytes(b"frame")
            (root / "wav2lip-ready/coords.pkl").write_bytes(b"coordinates")
            (root / "wav2lip-ready/face_imgs").mkdir()
            (root / "wav2lip-ready/face_imgs/0.png").write_bytes(b"face")
            with mock.patch.object(health, "Path", return_value=root):
                self.assertEqual(health.avatar_capabilities(), {"model_type": "wav2lip", "loadable_avatars": ["prof_duke", "wav2lip-ready"]})

    def test_musetalk_backend_only_reports_its_loaded_avatar(self):
        state = types.SimpleNamespace(config=types.SimpleNamespace(model=types.SimpleNamespace(type="musetalk", avatar_id="muse-duke")),
                                      server_ready=True)
        health = load_backend("app_muse_health", "upstream/src/server/routes/health.py", state)
        self.assertEqual(health.avatar_capabilities(), {"model_type": "musetalk", "loadable_avatars": ["muse-duke"]})
        state.server_ready = False
        self.assertEqual(health.avatar_capabilities()["loadable_avatars"], [])


class EdgeFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_starts_before_https_and_survives_its_bind_failure(self):
        import edge
        calls = []
        runner = mock.Mock(setup=mock.AsyncMock(), cleanup=mock.AsyncMock())

        def site(_runner, host, port, **kwargs):
            calls.append((host, port, kwargs))
            return mock.Mock(start=mock.AsyncMock(side_effect=OSError("busy") if host == "0.0.0.0" else None))

        with mock.patch.object(edge.web, "AppRunner", return_value=runner), \
                mock.patch.object(edge.web, "TCPSite", side_effect=site), \
                mock.patch.object(edge.asyncio, "Event", return_value=mock.Mock(wait=mock.AsyncMock())), \
                mock.patch.object(edge.asyncio, "get_running_loop", return_value=mock.Mock()), \
                self.assertLogs(edge.LOG, level="WARNING"):
            await edge.serve(mock.Mock(), mock.Mock(), "0.0.0.0", 9443, 9444)
        self.assertEqual(calls[0], ("127.0.0.1", 9444, {}))
        self.assertEqual(calls[1][0], "0.0.0.0")
        self.assertIsNotNone(calls[1][2]["ssl_context"])
        runner.cleanup.assert_awaited_once()

    async def test_missing_tls_never_creates_a_plain_http_lan_listener(self):
        import edge
        runner = mock.Mock(setup=mock.AsyncMock(), cleanup=mock.AsyncMock())
        with mock.patch.object(edge.web, "AppRunner", return_value=runner), \
                mock.patch.object(edge.web, "TCPSite", return_value=mock.Mock(start=mock.AsyncMock())) as site, \
                mock.patch.object(edge.asyncio, "Event", return_value=mock.Mock(wait=mock.AsyncMock())), \
                mock.patch.object(edge.asyncio, "get_running_loop", return_value=mock.Mock()):
            await edge.serve(mock.Mock(), None, "0.0.0.0", 9443, 9444)
        site.assert_called_once_with(runner, "127.0.0.1", 9444)


if __name__ == "__main__":
    unittest.main()
