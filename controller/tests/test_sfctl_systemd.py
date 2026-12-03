"""sfctl start and stop under systemd --user (added 2026-10-15 after the box-profile systemd run in the WSL sandbox
and the Codex review of the box path): python controller/tests/test_sfctl_systemd.py (unittest, stdlib).

- stop propagates a failed `systemctl --user stop` and succeeds only when every unit is confirmed inactive or failed;
  activating, deactivating or an unknown state (a manager that does not answer) is a failure. Only the optional
  sf-tts unit may be absent altogether (LoadState not-found).
- start prints the links only when the gateway, the backend (with --no-arm too) and both edge listeners answer; the
  edge gets a bounded wait.
Nothing here starts a service, touches systemd or the network: systemctl and the checks are replaced in-process.
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import governor  # noqa: E402
import sfctl  # noqa: E402


class FakeSystemctl:
    """systemctl --user, in memory: states per unit, stop results, LoadState."""

    def __init__(self, states=None, stop_rc=None, after_stop=None, not_found=()):
        self.states = dict(states or {})
        self.stop_rc = dict(stop_rc or {})
        self.after_stop = dict(after_stop or {})
        self.not_found = set(not_found)
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str, timeout: int = 300) -> subprocess.CompletedProcess:
        self.calls.append(args)
        verb, unit = args[0], args[-1]
        name = unit[:-len(".service")] if unit.endswith(".service") else unit
        if verb == "stop":
            rc = self.stop_rc.get(name, 5 if name in self.not_found else 0)
            if rc == 0:
                self.states[name] = self.after_stop.get(name, "inactive")
            return subprocess.CompletedProcess(args, rc, "", "" if rc == 0 else f"Failed to stop {unit}.")
        if verb == "is-active":
            state = self.states.get(name, "inactive")
            return subprocess.CompletedProcess(args, 0 if state == "active" else 3, state + "\n" if state else "", "")
        if verb == "show":
            return subprocess.CompletedProcess(args, 0, ("not-found" if name in self.not_found else "loaded") + "\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")


def run_stop(fake: FakeSystemctl) -> tuple[int, str]:
    out = io.StringIO()
    with mock.patch.object(sfctl, "systemctl", fake), mock.patch.object(governor, "have_systemd", return_value=True), \
            mock.patch.object(governor, "measure_gpu", return_value={"total_mib": 0, "used_mib": 0}), \
            contextlib.redirect_stdout(out):
        code = sfctl.cmd_stop(mock.Mock())
    return code, out.getvalue()


class StopTests(unittest.TestCase):
    def test_everything_stopped_is_success(self) -> None:
        fake = FakeSystemctl(states={u: "active" for u in sfctl.START_ORDER})
        code, text = run_stop(fake)
        self.assertEqual(code, 0, text)
        self.assertEqual(fake.calls[0], ("stop", sfctl.TARGET))
        self.assertEqual([c[1] for c in fake.calls if c[0] == "stop"][1:], [f"{u}.service" for u in sfctl.UNITS])
        self.assertNotIn("FAIL", text)

    def test_an_absent_sf_tts_is_allowed_but_not_an_absent_core_unit(self) -> None:
        code, text = run_stop(FakeSystemctl(not_found={"sf-tts"}))
        self.assertEqual(code, 0, text)
        self.assertIn("sf-tts: not installed", text)
        code, text = run_stop(FakeSystemctl(not_found={"sf-backend"}))
        self.assertEqual(code, 1, text)
        self.assertIn("FAIL: systemctl --user stop sf-backend.service failed (exit 5)", text)

    def test_a_failed_stop_command_is_a_failure(self) -> None:
        code, text = run_stop(FakeSystemctl(stop_rc={sfctl.TARGET: 1}))
        self.assertEqual(code, 1, text)
        self.assertIn(f"FAIL: systemctl --user stop {sfctl.TARGET} failed (exit 1)", text)

    def test_only_inactive_or_failed_counts_as_stopped(self) -> None:
        for state in ("deactivating", "activating", "unknown", "reloading"):
            fake = FakeSystemctl(states={"sf-backend": "active"}, after_stop={"sf-backend": state})
            code, text = run_stop(fake)
            self.assertEqual(code, 1, (state, text))
            self.assertIn(f"not confirmed stopped: sf-backend ({state})", text)
        code, text = run_stop(FakeSystemctl(states={"sf-edge": "active"}, after_stop={"sf-edge": "failed"}))
        self.assertEqual(code, 0, text)

    def test_a_manager_that_does_not_answer_is_a_failure(self) -> None:
        fake = FakeSystemctl()
        fake.states = {u: "" for u in sfctl.UNITS}          # is-active printed nothing: unit_state says unknown
        fake.after_stop = {u: "" for u in sfctl.UNITS}
        code, text = run_stop(fake)
        self.assertEqual(code, 1, text)
        self.assertIn("sf-ollama (unknown)", text)


class StartTests(unittest.TestCase):
    def run_start(self, gateway=True, backend=True, edge=(True, "both listeners answer"), no_arm=False,
                  arm_code=0) -> tuple[int, str, list[float]]:
        out = io.StringIO()
        edge_waits: list[float] = []

        def fake_edge(seconds: float) -> tuple[bool, str]:
            edge_waits.append(seconds)
            return edge
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, {"SF_PROF_TOKEN_FILE": os.path.join(tmp, "run", "prof-token"),
                                                             "SF_TLS_DIR": tmp}))
            stack.enter_context(mock.patch.object(governor, "have_systemd", return_value=True))
            stack.enter_context(mock.patch.object(sfctl, "systemctl", FakeSystemctl()))
            for name, value in (("refresh_lan_ip", None), ("services_running", False), ("write_internal_secret", None),
                                ("prepare_tls", True), ("to_terminal", True), ("lan_ip", "10.77.0.1")):
                stack.enter_context(mock.patch.object(sfctl, name, return_value=value))
            stack.enter_context(mock.patch.object(sfctl, "wait_ready", return_value=(gateway, backend)))
            stack.enter_context(mock.patch.object(sfctl, "preflight_ports", return_value=(True, "ours")))
            stack.enter_context(mock.patch.object(sfctl, "check_local_instance", return_value=(True, "ours")))
            stack.enter_context(mock.patch.object(sfctl, "check_edge", return_value=(edge, "verified served leaf")))
            stack.enter_context(mock.patch.object(sfctl, "edge_ready", side_effect=fake_edge))
            stack.enter_context(mock.patch.object(governor, "run", return_value=(arm_code, {"armed": True, "profile": "P2",
                                "live_avatar": "wav2lip", "tts": "kokoro", "llm": "m", "script_mode": False,
                                "reason": "test"})))
            stack.enter_context(contextlib.redirect_stdout(out))
            code = sfctl.cmd_start(mock.Mock(wait=5.0, no_arm=no_arm, kiosk=False, browser="auto"))
        return code, out.getvalue(), edge_waits

    def test_all_ready_prints_the_links(self) -> None:
        code, text, waits = self.run_start()
        self.assertEqual(code, 0, text)
        self.assertIn("student URL:   https://10.77.0.1:8443", text)
        self.assertEqual(waits, [sfctl.EDGE_READY_WAIT_S])

    def test_an_edge_that_does_not_answer_fails_without_links(self) -> None:
        code, text, _ = self.run_start(edge=(False, "kiosk listener 127.0.0.1:8444 answered nothing"))
        self.assertEqual(code, 1, text)
        self.assertIn("edge NOT answering: kiosk listener 127.0.0.1:8444 answered nothing", text)
        self.assertNotIn("student URL", text)
        self.assertIn("no links are printed", text)

    def test_no_arm_still_needs_the_backend(self) -> None:
        code, text, _ = self.run_start(backend=False, no_arm=True)
        self.assertEqual(code, 1, text)
        self.assertNotIn("student URL", text)
        code, text, _ = self.run_start(no_arm=True)
        self.assertEqual(code, 0, text)

    def test_a_gateway_that_is_down_does_not_wait_long_for_the_edge(self) -> None:
        code, _, waits = self.run_start(gateway=False, no_arm=True)
        self.assertEqual(code, 1)
        self.assertEqual(waits, [0.0])

    def test_edge_ready_polls_until_both_listeners_answer(self) -> None:
        answers = iter([(False, "no"), (False, "no"), (True, "yes")])
        with mock.patch.object(sfctl, "check_edge", side_effect=lambda: next(answers)), \
                mock.patch.object(sfctl, "EDGE_POLL_S", 0.0):
            self.assertEqual(sfctl.edge_ready(30.0), (True, "yes"))
        with mock.patch.object(sfctl, "check_edge", side_effect=OSError("refused")), \
                mock.patch.object(sfctl, "EDGE_POLL_S", 0.0):
            ok, why = sfctl.edge_ready(0.0)
        self.assertFalse(ok)
        self.assertIn("refused", why)


class TtsSidecarTests(unittest.TestCase):
    """The stick ships venvs/tts, but no app version has controller/tts_worker.py yet: on the box-profile systemd run
    sf-tts crash-looped 34 times (each failure an OnFailure crash collect) through doctor's 180 s wait."""

    def test_no_worker_script_is_a_skip_and_starts_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "home" / "venvs" / "tts").mkdir(parents=True)
            (Path(tmp) / "app" / "controller").mkdir(parents=True)
            fake = FakeSystemctl()
            with mock.patch.dict(os.environ, {"SF_HOME": str(Path(tmp) / "home")}), \
                    mock.patch.object(sfctl, "APP_ROOT", Path(tmp) / "app"), mock.patch.object(sfctl, "systemctl", fake), \
                    mock.patch.object(governor, "tts_ok", return_value=False):
                ok, why = sfctl.check_tts(may_start=True)
                self.assertIsNone(ok)
                self.assertIn("no controller/tts_worker.py", why)
                self.assertEqual(fake.calls, [])
                (Path(tmp) / "app" / "controller" / "tts_worker.py").write_text("# worker\n", encoding="utf-8")
                fake.stop_rc = {"sf-tts": 0}
                with mock.patch.object(governor, "wait_until", return_value=False), \
                        mock.patch.object(governor, "TTS_START_WAIT_S", 0):
                    ok, why = sfctl.check_tts(may_start=True)
                self.assertEqual(ok, "WARN")                       # with the script there it is tried as before
                self.assertEqual(fake.calls[0], ("start", "sf-tts.service"))


if __name__ == "__main__":
    unittest.main()
