"""Checks for controller/governor.py: python controller/tests/test_governor.py (unittest, stdlib only).

Profile choice from fake measurements (no GPU, no services), the backend avatar read from
config_box.yaml, the sf-tts start and stop under --apply (systemctl mocked), the doctor gate, the
models.json reading order (models.box.json on box and laptop8g), the nvidia-smi parser, the atomic
governor.json write, and one end-to-end run against stub HTTP services on random local ports.
Since 2026-10-14 also: ARM waits for /health and writes nothing when the services never come up (a fake
clock, no real waiting), X-SF-Internal on every non-health call to the gateway or the backend (stub
services on random ports, never the real ones), and the sfctl pieces around them.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import governor  # noqa: E402

GIB = 1 << 30
LLAMA, QWEN = "llama3.2:latest", "qwen3:4b-instruct-2507-q4_K_M"
CONFIG = {"ollama_url": "http://127.0.0.1:11535", "live_model": LLAMA, "fallback_model": LLAMA}
QWEN_CONFIG = {**CONFIG, "live_model": QWEN}
CONTRACT_KEYS = {"schema", "profile", "live_avatar", "tts", "llm", "script_mode", "reason", "measured"}


def model(name: str, size_gib: float, on_gpu_gib: float | None = None) -> dict:
    size = int(size_gib * GIB)
    return {"name": name, "size": size, "size_vram": size if on_gpu_gib is None else int(on_gpu_gib * GIB),
            "expires_at": "2318-01-01T00:00:00Z"}


def facts(total: int | None = 16311, used: int | None = 5000, models: list | None = None, backend: bool = True,
          gateway: bool = True, tts: bool = False, passed: bool = False, fps: float | None = None,
          peaks: dict | None = None, avatar: str = "wav2lip") -> dict:
    return {"gpu": {"total_mib": total, "used_mib": used, "source": "fake"},
            "ollama": {"up": models is not None, "models": models or []},
            "backend_ok": backend, "gateway_ok": gateway, "tts_qwen_ok": tts, "tts_qwen_passed": passed,
            "current_avatar": avatar, "m1_musetalk_fps": fps, "peaks_mib": peaks or {}}


class ChooseTests(unittest.TestCase):
    def test_floor_is_p2(self) -> None:
        choice = governor.choose(facts(models=[model(LLAMA, 2.6)]), CONFIG)
        self.assertEqual(choice["profile"], "P2")
        self.assertEqual((choice["live_avatar"], choice["tts"], choice["llm"], choice["script_mode"]),
                         ("wav2lip", "kokoro", LLAMA, False))
        self.assertTrue(CONTRACT_KEYS <= set(choice))
        self.assertTrue({"vram_total_mib", "vram_free_mib", "ollama_full_gpu"} <= set(choice["measured"]))
        self.assertTrue(choice["measured"]["ollama_full_gpu"])
        self.assertEqual(choice["measured"]["vram_free_mib"], 16311 - 5000)
        self.assertIn("P1: sf-tts not answering, not passed by sfctl doctor", choice["reason"])

    def test_full_upgrade_is_p0(self) -> None:
        used = 3686 + 8960 + 2867 + 300   # qwen3 + running MuseTalk backend + sf-tts + a display
        # a 24 GB card: with MuseTalk measured at 8.9 GiB (2026-11-10) P0 no longer fits the 16 GB class server
        choice = governor.choose(facts(total=24564, used=used, models=[model(QWEN, 3.6)], tts=True, fps=31.0,
                                       avatar="musetalk"), QWEN_CONFIG)
        self.assertEqual(choice["profile"], "P0")
        self.assertEqual((choice["live_avatar"], choice["tts"], choice["llm"]), ("musetalk", "qwen3_tts", QWEN))

    def test_wav2lip_backend_with_qwen_tts_is_p1(self) -> None:
        choice = governor.choose(facts(models=[model(QWEN, 3.6)], tts=True, fps=40), QWEN_CONFIG)
        self.assertEqual(choice["profile"], "P1")
        self.assertIn("P0: the backend runs wav2lip", choice["reason"])

    def test_slow_musetalk_backend_is_p3(self) -> None:
        # the backend takes its model from config_box.yaml, so a slow MuseTalk cannot drop to Wav2Lip here
        choice = governor.choose(facts(models=[model(QWEN, 3.6)], tts=True, fps=19.5, avatar="musetalk"), QWEN_CONFIG)
        self.assertEqual(choice["profile"], "P3")
        self.assertTrue(choice["script_mode"])
        self.assertIn("25 fps", choice["reason"])
        self.assertIn("P1: the backend runs musetalk", choice["reason"])

    def test_no_bench_musetalk_runs_as_p2_with_kokoro(self) -> None:
        # 2026-11-10: no bench client exists, so an unbenched MuseTalk backend is live as P2 (Kokoro), never P0
        choice = governor.choose(facts(models=[model(QWEN, 3.6)], tts=True, avatar="musetalk"), QWEN_CONFIG)
        self.assertEqual((choice["profile"], choice["live_avatar"], choice["tts"]), ("P2", "musetalk", "kokoro"))
        self.assertFalse(choice["script_mode"])
        self.assertIn("P0: live MuseTalk not benched", choice["reason"])
        self.assertEqual(governor.choose(facts(models=[model(QWEN, 3.6)], tts=True), QWEN_CONFIG)["profile"], "P1")

    def test_foreign_vram_pushes_down(self) -> None:
        # another team holds 7 GiB: P1 needs ~8.9 GiB of a ~7.4 GiB budget, P2 ~6 GiB
        ours = 3686 + 1536 + 2867
        choice = governor.choose(facts(used=ours + 7168, models=[model(QWEN, 3.6)], tts=True, fps=40), QWEN_CONFIG)
        self.assertEqual(choice["profile"], "P2")
        self.assertEqual(choice["measured"]["foreign_mib"], 7168)
        self.assertIn("P1: needs", choice["reason"])

    def test_nothing_fits_is_p3(self) -> None:
        choice = governor.choose(facts(used=2662 + 1536 + 12000, models=[model(LLAMA, 2.6)]), CONFIG)
        self.assertEqual(choice["profile"], "P3")
        self.assertTrue(choice["script_mode"])
        self.assertIsNone(choice["llm"])

    def test_measured_peaks_override_estimates(self) -> None:
        base = facts(used=3686 + 1536 + 2867, models=[model(QWEN, 3.6)], tts=True)
        self.assertEqual(governor.choose(base, QWEN_CONFIG)["profile"], "P1")
        base["peaks_mib"] = {"avatar:wav2lip": 9000}
        base["gpu"]["used_mib"] = 3686 + 9000 + 2867
        self.assertEqual(governor.choose(base, QWEN_CONFIG)["profile"], "P2")

    def test_partial_gpu_model(self) -> None:
        choice = governor.choose(facts(models=[model(LLAMA, 2.6, on_gpu_gib=1.0)]), CONFIG)
        self.assertEqual(choice["profile"], "P3")
        self.assertFalse(choice["measured"]["ollama_full_gpu"])
        self.assertIn("not fully on the GPU", choice["reason"])

    def test_fallback_model_when_live_is_partial(self) -> None:
        choice = governor.choose(facts(models=[model(QWEN, 3.6, on_gpu_gib=2.0), model(LLAMA, 2.6)], tts=True, fps=40),
                                 QWEN_CONFIG)
        self.assertEqual(choice["profile"], "P2")
        self.assertEqual(choice["llm"], LLAMA)

    def test_model_not_resident_or_ollama_down(self) -> None:
        self.assertIn("not resident", governor.choose(facts(models=[]), CONFIG)["reason"])
        down = governor.choose(facts(models=None), CONFIG)
        self.assertEqual(down["profile"], "P3")
        self.assertIn("Ollama does not answer", down["reason"])

    def test_unhealthy_services_are_p3(self) -> None:
        self.assertIn("gateway", governor.choose(facts(models=[model(LLAMA, 2.6)], gateway=False), CONFIG)["reason"])
        backend_down = governor.choose(facts(models=[model(LLAMA, 2.6)], backend=False), CONFIG)
        self.assertEqual(backend_down["profile"], "P3")
        self.assertIn("backend", backend_down["reason"])

    def test_vram_unknown_still_runs_the_floor(self) -> None:
        choice = governor.choose(facts(total=None, used=None, models=[model(LLAMA, 2.6)]), CONFIG)
        self.assertEqual(choice["profile"], "P2")
        self.assertIn("not measured", choice["reason"])

    def test_forced_profile(self) -> None:
        choice = governor.choose(facts(models=[model(LLAMA, 2.6)]), CONFIG, forced="P3")
        self.assertEqual(choice["profile"], "P3")
        self.assertIn("forced", choice["reason"])

    def test_tts_start_needs_apply_and_doctor(self) -> None:
        stopped = facts(models=[model(QWEN, 3.6)], passed=True)
        self.assertEqual(governor.choose(stopped, QWEN_CONFIG)["profile"], "P2")                    # no --apply
        self.assertEqual(governor.choose(stopped, QWEN_CONFIG, start_tts=True)["profile"], "P1")    # --apply, doctor PASS
        unpassed = facts(models=[model(QWEN, 3.6)], passed=False)
        self.assertEqual(governor.choose(unpassed, QWEN_CONFIG, start_tts=True)["profile"], "P2")


class ApplyTests(unittest.TestCase):
    def run_apply(self, f: dict, tts_answers: bool, config: dict = QWEN_CONFIG) -> tuple[int, dict, list]:
        calls = []

        def fake_systemctl(*args: str) -> bool:
            calls.append(args)
            return True
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"SF_GOVERNOR_JSON": str(Path(tmp) / "g.json"), "SF_NO_SYSTEMD": ""}), \
                mock.patch.object(governor, "measure", return_value=f), \
                mock.patch.object(governor, "models_config", return_value=dict(config)), \
                mock.patch.object(governor, "preload", side_effect=AssertionError("no preload expected")), \
                mock.patch.object(governor, "have_systemd", return_value=True), \
                mock.patch.object(governor, "_systemctl", side_effect=fake_systemctl), \
                mock.patch.object(governor, "tts_ok", return_value=tts_answers), \
                mock.patch.object(governor, "TTS_START_WAIT_S", 0):
            os.environ.pop("SF_HOME", None)
            code, choice = governor.run(apply_changes=True)
        return code, choice, calls

    def test_starts_sf_tts_for_p1(self) -> None:
        code, choice, calls = self.run_apply(facts(models=[model(QWEN, 3.6)], passed=True), tts_answers=True)
        self.assertEqual((code, choice["profile"]), (0, "P1"))
        self.assertEqual(calls, [("start", "sf-tts.service")])
        self.assertIn("started sf-tts: answering", choice["actions"])

    def test_tts_that_never_answers_falls_back_to_p2(self) -> None:
        _, choice, calls = self.run_apply(facts(models=[model(QWEN, 3.6)], passed=True), tts_answers=False)
        self.assertEqual(choice["profile"], "P2")
        self.assertIn("did not answer after the start", choice["reason"])
        self.assertEqual(calls, [("start", "sf-tts.service")])

    def test_stops_sf_tts_when_unused(self) -> None:
        # sf-tts runs but the budget only fits Kokoro: P2, and sf-tts is stopped to free its VRAM
        f = facts(used=3686 + 1536 + 2867 + 7168, models=[model(QWEN, 3.6)], tts=True, passed=True)
        _, choice, calls = self.run_apply(f, tts_answers=True)
        self.assertEqual(choice["profile"], "P2")
        self.assertEqual(calls, [("stop", "sf-tts.service")])

    def test_floor_touches_nothing(self) -> None:
        _, choice, calls = self.run_apply(facts(models=[model(LLAMA, 2.6)]), tts_answers=False, config=CONFIG)
        self.assertEqual((choice["profile"], calls), ("P2", []))
        self.assertNotIn("actions", choice)


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "config" / "models.json").write_text(json.dumps({"schema": 1, "ollama_url": "http://127.0.0.1:11434/",
                                                                      "live_model": QWEN}), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def env(self, **values: str) -> mock._patch:
        clean = {k: v for k, v in os.environ.items() if k not in ("SF_PROFILE", "SF_OLLAMA_URL", "SF_MODELS_JSON", "SF_HOME")}
        return mock.patch.dict(os.environ, {**clean, **values}, clear=True)

    def test_laptop_reads_models_json(self) -> None:
        with self.env():
            config = governor.models_config(self.root)
        self.assertEqual(config["ollama_url"], "http://127.0.0.1:11434")
        self.assertEqual(config["fallback_model"], QWEN)   # like ollama_client: the live model when none is set

    def test_box_override_then_env(self) -> None:
        (self.root / "config" / "models.box.json").write_text(json.dumps({"ollama_url": "http://127.0.0.1:11535",
                                                                          "send_keep_alive": None}), encoding="utf-8")
        with self.env(SF_PROFILE="box"):
            config = governor.models_config(self.root)
            self.assertEqual(config["ollama_url"], "http://127.0.0.1:11535")
            self.assertIsNone(config["send_keep_alive"])
        with self.env(SF_PROFILE="box", SF_OLLAMA_URL="http://127.0.0.1:12000"):
            self.assertEqual(governor.models_config(self.root)["ollama_url"], "http://127.0.0.1:12000")
        with self.env(SF_PROFILE="laptop8g"):   # every box-like profile (contract 10e), not the box alone
            config = governor.models_config(self.root)
            self.assertEqual(config["ollama_url"], "http://127.0.0.1:11535")
            self.assertIsNone(config["send_keep_alive"])
        with self.env(SF_PROFILE="laptop"):
            self.assertEqual(governor.models_config(self.root)["ollama_url"], "http://127.0.0.1:11434")

    def test_box_without_override_file_matches_the_gateway(self) -> None:
        # ollama_client.py lays nothing over models.json when models.box.json is missing; neither does the governor
        with self.env(SF_PROFILE="box"):
            self.assertEqual(governor.models_config(self.root)["ollama_url"], "http://127.0.0.1:11434")

    def test_missing_models_json_uses_contract_defaults(self) -> None:
        with self.env(SF_MODELS_JSON=str(self.root / "nope.json")):
            config = governor.models_config(self.root)
        self.assertEqual((config["ollama_url"], config["live_model"], config["fallback_model"]),
                         ("http://127.0.0.1:11434", LLAMA, LLAMA))

    def test_repo_registry(self) -> None:
        with self.env():
            self.assertEqual(governor.models_config()["ollama_url"], "http://127.0.0.1:11434")   # golden rule: laptop unchanged
            self.assertEqual(governor.models_config()["send_keep_alive"], "20m")
        for profile in ("box", "laptop8g"):
            with self.env(SF_PROFILE=profile):
                config = governor.models_config()
                self.assertEqual(config["ollama_url"], "http://127.0.0.1:11535", profile)
                self.assertIsNone(config["send_keep_alive"], profile)
                self.assertIsNone(config["num_ctx"], profile)

    def test_backend_avatar(self) -> None:
        path = self.root / "upstream" / "config" / "config_box.yaml"
        self.assertEqual(governor.backend_avatar(self.root), "wav2lip")   # no file
        path.parent.mkdir(parents=True)
        path.write_text("# model:\n#   type: musetalk\napp:\n  type: nope\nmodel:\n  # type: other\n  type: musetalk  # flagged\n"
                        "  avatar_id: prof_duke\ntts:\n  type: gateway\n", encoding="utf-8")
        self.assertEqual(governor.backend_avatar(self.root), "musetalk")
        self.assertEqual(governor.backend_avatar(), "musetalk")   # the repo's config_box.yaml since 2026-11-10

    def test_doctor_gate(self) -> None:
        state = self.root / "home" / "state"
        state.mkdir(parents=True)
        with self.env(SF_HOME=str(self.root / "home")):
            self.assertFalse(governor.doctor_passed(governor.DOCTOR_TTS_CHECK))
            (state / "doctor.json").write_text(json.dumps({"results": [{"check": "tts sidecar", "result": "WARN"}]}), encoding="utf-8")
            self.assertFalse(governor.doctor_passed(governor.DOCTOR_TTS_CHECK))
            (state / "doctor.json").write_text(json.dumps({"results": [{"check": "tts sidecar", "result": "PASS"}]}), encoding="utf-8")
            self.assertTrue(governor.doctor_passed(governor.DOCTOR_TTS_CHECK))

    def test_no_systemd_under_the_supervisor(self) -> None:
        with self.env(SF_NO_SYSTEMD="1"):
            self.assertFalse(governor.have_systemd())
            self.assertFalse(governor._systemctl("start", "sf-tts.service"))

    def test_parse_nvidia_smi(self) -> None:
        self.assertEqual(governor.parse_nvidia_smi("16311, 5120\n8192, 10\n"), {"total_mib": 16311, "used_mib": 5120})
        self.assertIsNone(governor.parse_nvidia_smi("No devices were found\n"))

    def test_write_atomic(self) -> None:
        target = self.root / "run" / "governor.json"
        governor.write_atomic(target, {"schema": 1})
        governor.write_atomic(target, {"schema": 1, "profile": "P2"})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["profile"], "P2")
        self.assertEqual([p.name for p in target.parent.iterdir()], ["governor.json"])


class StubHandler(BaseHTTPRequestHandler):
    routes: dict[str, object] = {}

    def do_GET(self) -> None:  # noqa: N802
        body = self.routes.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


class EndToEndTests(unittest.TestCase):
    def test_run_against_stub_services(self) -> None:
        StubHandler.routes = {"/api/ps": {"models": [model(LLAMA, 2.6)]}, "/health": {"ok": True, "code": 0, "ready": True}}
        server = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "governor.json"
            env = {"SF_OLLAMA_URL": url, "SF_BACKEND_URL": url, "SF_GATEWAY_URL": url, "SF_TTS_URL": "http://127.0.0.1:9",
                   "SF_GOVERNOR_JSON": str(out), "SF_HOME": str(Path(tmp) / "home"),
                   "SF_MODELS_JSON": str(Path(tmp) / "models.json"), "SF_PROFILE": "laptop"}
            try:
                with mock.patch.dict(os.environ, env), \
                        mock.patch.object(governor, "measure_gpu", return_value={"total_mib": 16311, "used_mib": 4500, "source": "fake"}):
                    code, choice = governor.run()
            finally:
                server.shutdown()
                server.server_close()
            self.assertEqual(code, 0)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["profile"], "P2")
            self.assertEqual(written["measured"]["backend_avatar"], "musetalk")
            self.assertTrue(CONTRACT_KEYS | {"utc"} <= set(written))
            self.assertEqual(written, choice)
            self.assertEqual(json.loads((Path(tmp) / "home" / "state" / "governor.json").read_text(encoding="utf-8")), written)

    def test_no_output_place_is_box_only(self) -> None:
        clean = {k: v for k, v in os.environ.items() if k not in ("SF_GOVERNOR_JSON", "XDG_RUNTIME_DIR")}
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(governor, "measure", return_value=facts(models=[model(LLAMA, 2.6)])):
            code, _ = governor.run()
        self.assertEqual(code, 2)


class SfctlHelperTests(unittest.TestCase):
    """controller/sfctl.py pieces that run anywhere (added 2026-10-14): the --no-systemd switch, the kiosk
    command lines, and the footprint and quota checks of doctor. The Linux end-to-end run (foreground
    supervisor, kiosk, doctor, stop) is SfctlNoSystemdTests in deploy/ubuntu/tests/test_sfsetup.py."""

    @classmethod
    def setUpClass(cls) -> None:
        import sfctl
        cls.sfctl = sfctl

    def test_no_systemd_flag_anywhere_on_the_line(self) -> None:
        for argv in (["--no-systemd", "status"], ["status", "--no-systemd"]):
            with mock.patch.dict(os.environ, {"SF_NO_SYSTEMD": ""}), mock.patch.object(self.sfctl, "box_only",
                                                                                       return_value="stop here"):
                self.assertEqual(self.sfctl.main(argv), 2)
                self.assertEqual(os.environ["SF_NO_SYSTEMD"], "1")
        with mock.patch.object(self.sfctl.sys, "platform", "linux"), mock.patch.object(governor, "have_systemd",
                                                                                       return_value=False):
            with mock.patch.dict(os.environ, {"SF_NO_SYSTEMD": "1"}):
                self.assertIsNone(self.sfctl.box_only("start"))      # start and stop work without systemd now
                self.assertIsNone(self.sfctl.box_only("stop"))
            with mock.patch.dict(os.environ, {"SF_NO_SYSTEMD": ""}):
                self.assertIn("--no-systemd", self.sfctl.box_only("start"))

    def test_kiosk_commands(self) -> None:
        url = "http://127.0.0.1:8444/?mode=live#/student"
        self.assertEqual(self.sfctl.kiosk_url(), url)
        prof = Path("/home/team/sprintforge/kiosk")
        ff = self.sfctl.kiosk_command("firefox", "/snap/bin/firefox", url, prof)
        self.assertEqual(ff, ["/snap/bin/firefox", "--new-instance", "--profile", str(prof / "firefox"), "--kiosk", url])
        ch = self.sfctl.kiosk_command("chromium", "/usr/bin/chromium", url, prof)
        self.assertEqual((ch[1], ch[-1]), ("--kiosk", url))
        self.assertIn(f"--user-data-dir={prof / 'chromium'}", ch)
        self.assertEqual(self.sfctl.kiosk_command("xdg-open", "/usr/bin/xdg-open", url, prof), ["/usr/bin/xdg-open", url])
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.assertFalse(self.sfctl.desktop_session())
            self.assertEqual(self.sfctl.open_kiosk(), 1)                # no desktop here: says where to go instead
        with mock.patch.object(self.sfctl.shutil, "which", side_effect=lambda n: "/usr/bin/xdg-open" if n == "xdg-open" else None), \
                mock.patch.object(self.sfctl.os.path, "isfile", return_value=False):
            self.assertEqual(self.sfctl.find_browser(), ("xdg-open", "/usr/bin/xdg-open"))
        self.assertNotIn("openbox", Path(self.sfctl.__file__).read_text(encoding="utf-8"))

    def test_footprint_and_quota_checks(self) -> None:
        G = self.sfctl.GB
        with mock.patch.object(self.sfctl, "du_bytes", return_value=31 * G):
            self.assertEqual(self.sfctl.check_footprint()[0], True)
        with mock.patch.object(self.sfctl, "du_bytes", return_value=41 * G):
            self.assertEqual(self.sfctl.check_footprint()[0], "WARN")
        for left, want in ((40, True), (20, "WARN"), (1, False)):
            space = {"limit": 80 * G, "used": (80 - left) * G, "left": left * G, "has_quota": True}
            with mock.patch.object(self.sfctl, "space_now", return_value=space):
                ok, reason = self.sfctl.check_quota()
            self.assertEqual(ok, want, reason)
            self.assertIn("25.0 GB is kept for recordings", reason)

    def test_stick_is_looked_for_where_the_desktop_mounts_it(self) -> None:
        """Ubuntu 26.04 (udisks2 2.10) mounts the stick under /run/media/<user>, older releases under /media/<user>
        (VM test 2026-10-15): the label first, then both, each only when it is a mount point, then /mnt/usb."""
        run, old = "/run/media/team3/SPRINTFORGE", "/media/team3/SPRINTFORGE"
        env = {"USER": "team3", "SF_STICK": "", "SF_HOME": str(Path(tempfile.gettempdir()) / "x")}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(self.sfctl, "label_mounts", return_value=["/media/team3/SPRINTFORGE1"]), \
                mock.patch.object(os.path, "ismount", side_effect=lambda p: p in (run, old)):
            found = [p.as_posix() for p in self.sfctl.stick_candidates()]
        self.assertEqual(found, ["/media/team3/SPRINTFORGE1", run, old, "/mnt/usb"])   # label, 26.04, older, manual mount
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(self.sfctl, "label_mounts", return_value=[]), \
                mock.patch.object(os.path, "ismount", return_value=False):               # leftover empty folders
            found = [p.as_posix() for p in self.sfctl.stick_candidates()]
        self.assertEqual(found, ["/mnt/usb"])                                            # the sudo mount is the fallback


# ------------------------------------------------------------------------------------ 2026-10-14 review fixes
class FakeTime:
    """Stands in for governor.time: a clock that only moves when something sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class WaitTests(unittest.TestCase):
    """ARM never writes P3 merely because the services are still starting (contract 10e): it waits for
    gateway and backend /health, and if they never come up it exits 3 and leaves governor.json alone."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "run" / "governor.json"
        self.home = Path(self.tmp.name) / "home"
        previous = {"schema": 1, "profile": "P2", "reason": "the previous arm"}
        governor.write_atomic(self.out, previous)
        governor.write_atomic(self.home / "state" / "governor.json", previous)
        self.before = self.snapshot()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def snapshot(self) -> tuple[bytes, bytes]:
        return self.out.read_bytes(), (self.home / "state" / "governor.json").read_bytes()

    def run_with(self, sequence: list[dict], **kwargs: object) -> tuple[int, dict, FakeTime, int]:
        clock, pending, calls = FakeTime(), list(sequence), []

        def fake_measure(config: dict, root: Path = governor.ROOT) -> dict:
            calls.append(clock.now)
            return pending.pop(0) if len(pending) > 1 else pending[0]
        with mock.patch.dict(os.environ, {"SF_GOVERNOR_JSON": str(self.out), "SF_HOME": str(self.home),
                                          "SF_NO_SYSTEMD": "1"}), \
                mock.patch.object(governor, "measure", side_effect=fake_measure), \
                mock.patch.object(governor, "models_config", return_value=dict(CONFIG)), \
                mock.patch.object(governor, "preload"), \
                mock.patch.object(governor, "time", clock):
            code, choice = governor.run(**kwargs)
        return code, choice, clock, len(calls)

    def test_services_that_never_come_up_write_nothing(self) -> None:
        down = facts(models=[model(LLAMA, 2.6)], backend=False)
        code, choice, clock, measured = self.run_with([down], apply_changes=True)    # the defaults: 300 s, every 5 s
        self.assertEqual(code, governor.EXIT_NOT_READY)
        self.assertNotEqual(code, 0)
        self.assertIs(choice["armed"], False)
        self.assertIsNone(choice["profile"])
        self.assertEqual(choice["hint"], "run sfctl arm once the services are up")
        self.assertIn("backend /health not ready after 300 s", choice["reason"])
        self.assertEqual(self.snapshot(), self.before)                   # the previous governor.json is untouched
        self.assertTrue(clock.sleeps and all(s == 5 for s in clock.sleeps))
        self.assertEqual(sum(clock.sleeps), 300)
        self.assertEqual(measured, 61)                                   # once at 0 s, then every 5 s

    def test_gateway_still_starting_is_never_p3(self) -> None:
        code, choice, clock, _ = self.run_with([facts(models=[model(LLAMA, 2.6)], gateway=False)], wait_s=0)
        self.assertEqual((code, choice["armed"], clock.sleeps), (governor.EXIT_NOT_READY, False, []))
        self.assertIn("gateway /health", choice["reason"])
        self.assertEqual(self.snapshot(), self.before)

    def test_arms_once_the_services_answer(self) -> None:
        starting = facts(models=[model(LLAMA, 2.6)], gateway=False, backend=False)
        loading = facts(models=[model(LLAMA, 2.6)], backend=False)
        ready = facts(models=[model(LLAMA, 2.6)])
        code, choice, clock, measured = self.run_with([starting, loading, ready], wait_s=60, poll_s=5)
        self.assertEqual((code, choice["profile"], choice["script_mode"]), (0, "P2", False))
        self.assertEqual((clock.sleeps, measured), ([5, 5], 3))
        written = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual((written["profile"], written["script_mode"]), ("P2", False))

    def test_forced_profile_is_written_without_waiting(self) -> None:
        # the operator's plan B: script mode on purpose while the backend is broken
        code, choice, clock, _ = self.run_with([facts(models=[model(LLAMA, 2.6)], backend=False)], forced="P3")
        self.assertEqual((choice["profile"], clock.sleeps), ("P3", []))
        self.assertIn("forced", json.loads(self.out.read_text(encoding="utf-8"))["reason"])

    def test_main_says_to_arm_later(self) -> None:
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"SF_GOVERNOR_JSON": str(self.out)}), \
                mock.patch.object(governor, "measure", return_value=facts(models=[model(LLAMA, 2.6)], backend=False)), \
                mock.patch.object(governor, "models_config", return_value=dict(CONFIG)), \
                contextlib.redirect_stdout(out):
            code = governor.main(["--wait", "0"])
        self.assertEqual(code, governor.EXIT_NOT_READY)
        self.assertIn("governor not armed", out.getvalue())
        self.assertIn("run sfctl arm once the services are up", out.getvalue())
        self.assertEqual(self.snapshot(), self.before)

    def test_wait_ready_polls_every_5_seconds(self) -> None:
        clock = FakeTime()
        answers = iter([(False, False), (True, False), (True, True)])
        state = {}

        def gateway(url: str) -> bool:
            state["now"] = next(answers)
            return state["now"][0]
        with mock.patch.object(governor, "time", clock), mock.patch.object(governor, "gateway_ok", side_effect=gateway), \
                mock.patch.object(governor, "backend_ok", side_effect=lambda url: state["now"][1]):
            self.assertEqual(governor.wait_ready(300), (True, True))
        self.assertEqual(clock.sleeps, [5, 5])
        clock = FakeTime()
        with mock.patch.object(governor, "time", clock), mock.patch.object(governor, "gateway_ok", return_value=True), \
                mock.patch.object(governor, "backend_ok", return_value=False):
            self.assertEqual(governor.wait_ready(12, 5), (True, False))
        self.assertEqual(clock.sleeps, [5, 5, 2])


class RecordingHandler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.seen.append({"port": self.server.server_address[1], "method": self.command, "path": self.path,
                          "internal": self.headers.get("X-SF-Internal"), "body": body})
        data = json.dumps({"ok": True, "ready": True, "code": 0}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer  # noqa: N815

    def log_message(self, *args: object) -> None:
        pass


class InternalSecretTests(unittest.TestCase):
    """Contract section 9: sfctl, doctor, bench, arm and the governor add X-SF-Internal to every non-health
    call to the gateway or the backend on box-like profiles; never to Ollama, never on the laptop."""

    SECRET = "internal-secret-for-tests-0123456789abcdef"  # gitleaks:allow synthetic test fixture

    def setUp(self) -> None:
        RecordingHandler.seen = []
        self.servers = [ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler) for _ in range(3)]
        for server in self.servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        self.gw, self.be, self.ollama = (f"http://127.0.0.1:{s.server_address[1]}" for s in self.servers)
        self.tmp = tempfile.TemporaryDirectory()
        self.secret_file = Path(self.tmp.name) / "run" / "sprintforge" / "internal-secret"
        self.secret_file.parent.mkdir(parents=True)
        self.secret_file.write_text(self.SECRET + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def env(self, profile: str, secret_file: Path | None = None) -> mock._patch:
        return mock.patch.dict(os.environ, {"SF_PROFILE": profile, "SF_GATEWAY_URL": self.gw, "SF_BACKEND_URL": self.be,
                                            "SF_OLLAMA_URL": self.ollama,
                                            "SF_INTERNAL_SECRET_FILE": str(secret_file or self.secret_file)})

    def headers_by_call(self) -> list[tuple[str, str, str | None]]:
        names = {s.server_address[1]: n for s, n in zip(self.servers, ("gateway", "backend", "ollama"))}
        return [(names[r["port"]], f"{r['method']} {r['path']}", r["internal"]) for r in RecordingHandler.seen]

    def test_header_on_non_health_calls_only(self) -> None:
        for profile in ("box", "laptop8g"):
            RecordingHandler.seen = []
            with self.subTest(profile=profile), self.env(profile):
                self.assertTrue(governor.gateway_ok(self.gw))
                self.assertTrue(governor.backend_ok(self.be))
                governor.http_json(self.gw + "/interview/sessions")
                governor.http_json(self.be + "/is_speaking", "POST", {"sessionid": 1})
                governor.http_json(self.be + "/health", "POST", {})          # only GET /health is exempt
                governor.http_json(self.ollama + "/api/chat", "POST", {"model": LLAMA})
                governor.http_json(self.ollama + "/api/ps")
                self.assertEqual(self.headers_by_call(), [
                    ("gateway", "GET /health", None), ("backend", "GET /health", None),
                    ("gateway", "GET /interview/sessions", self.SECRET), ("backend", "POST /is_speaking", self.SECRET),
                    ("backend", "POST /health", self.SECRET), ("ollama", "POST /api/chat", None),
                    ("ollama", "GET /api/ps", None)])

    def test_laptop_and_missing_secret_send_nothing(self) -> None:
        with self.env("laptop"):
            governor.http_json(self.gw + "/interview/sessions")
        with self.env("box", Path(self.tmp.name) / "missing"):
            self.assertEqual(governor.http_json(self.gw + "/interview/sessions")[0], 200)
        with mock.patch.dict(os.environ, {"SF_PROFILE": ""}):
            os.environ.pop("SF_PROFILE")
            self.assertEqual(governor.internal_secret(), "")              # unset profile = laptop: no secret
        self.assertEqual([r["internal"] for r in RecordingHandler.seen], [None, None])

    def test_needs_internal(self) -> None:
        with mock.patch.dict(os.environ, {"SF_GATEWAY_URL": "", "SF_BACKEND_URL": ""}):
            self.assertFalse(governor.needs_internal("http://127.0.0.1:38100/health"))
            self.assertFalse(governor.needs_internal("http://127.0.0.1:38110/health?x=1", "HEAD"))
            self.assertTrue(governor.needs_internal("http://127.0.0.1:38100/healthz"))
            self.assertTrue(governor.needs_internal("http://127.0.0.1:38110/offer", "POST"))
            self.assertFalse(governor.needs_internal("http://127.0.0.1:11535/api/chat", "POST"))
            self.assertFalse(governor.needs_internal("http://127.0.0.1:38130/synthesize", "POST"))


class SfctlBoxTests(unittest.TestCase):
    """sfctl on box-like profiles (2026-10-14): the internal secret before any service starts, no ARM while
    the services are starting, models.box.json and no per-request keep_alive or num_ctx on laptop8g too,
    and SF_LAN_IP following a box that moved."""

    @classmethod
    def setUpClass(cls) -> None:
        import sfctl
        cls.sfctl = sfctl

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.secret = self.root / "run" / "sprintforge" / "internal-secret"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_internal_secret_file(self) -> None:
        with mock.patch.dict(os.environ, {"SF_PROFILE": "laptop8g", "SF_INTERNAL_SECRET_FILE": str(self.secret)}):
            path = self.sfctl.write_internal_secret(fresh=True)
            first = self.secret.read_text(encoding="ascii")
            self.assertEqual(path, self.secret)
            self.assertGreaterEqual(len(first), 43)                       # secrets.token_urlsafe(32)
            self.sfctl.write_internal_secret(fresh=False)                 # services running: keep it
            self.assertEqual(self.secret.read_text(encoding="ascii"), first)
            self.sfctl.write_internal_secret(fresh=True)
            self.assertNotEqual(self.secret.read_text(encoding="ascii"), first)
            if os.name == "posix":
                self.assertEqual(os.stat(self.secret).st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(self.secret.parent).st_mode & 0o777, 0o700)
        other = self.root / "laptop" / "internal-secret"
        with mock.patch.dict(os.environ, {"SF_PROFILE": "laptop", "SF_INTERNAL_SECRET_FILE": str(other)}):
            self.assertIsNone(self.sfctl.write_internal_secret(fresh=True))   # golden rule: the laptop is unchanged
        self.assertFalse(other.exists())

    def test_start_writes_the_secret_first_and_never_arms_while_starting(self) -> None:
        out_json = self.root / "run" / "governor.json"
        governor.write_atomic(out_json, {"schema": 1, "profile": "P2"})
        before = out_json.read_bytes()
        seen = []

        def fake_systemctl(*args: str, timeout: int = 300) -> object:
            seen.append((args, self.secret.is_file()))
            return mock.Mock(returncode=0, stdout="", stderr="")
        env = {"SF_PROFILE": "box", "SF_INTERNAL_SECRET_FILE": str(self.secret), "SF_GOVERNOR_JSON": str(out_json),
               "SF_PROF_TOKEN_FILE": str(self.root / "run" / "sprintforge" / "prof-token"), "SF_LAN_IP": "192.168.50.7",
               "SF_TLS_DIR": str(self.root / "tls"), "SF_HOME": str(self.root / "home"), "SF_NO_SYSTEMD": ""}
        args = mock.Mock(wait=300.0, no_arm=False, kiosk=False, browser="auto")
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), \
                mock.patch.object(governor, "have_systemd", return_value=True), \
                mock.patch.object(self.sfctl, "systemctl", side_effect=fake_systemctl), \
                mock.patch.object(self.sfctl, "services_running", return_value=False), \
                mock.patch.object(self.sfctl, "refresh_lan_ip"), \
                mock.patch.object(self.sfctl, "prepare_tls", return_value=True), \
                mock.patch.object(self.sfctl, "wait_ready", return_value=(True, False)), \
                mock.patch.object(self.sfctl, "to_terminal", return_value=True), \
                mock.patch.object(governor, "measure", return_value=facts(models=[model(LLAMA, 2.6)], backend=False)), \
                mock.patch.object(governor, "models_config", return_value=dict(CONFIG)):
            code = self.sfctl.cmd_start(args)
        # a deliberate start first clears the StartLimit counters (2026-10-19), then starts; the secret existed before
        self.assertEqual(seen, [(("reset-failed",) + tuple(u + ".service" for u in self.sfctl.UNITS), True),
                                (("start", "sprintforge.target"), True)])
        self.assertNotEqual(code, 0)
        self.assertIn("run sfctl arm once the services are up", out.getvalue())
        self.assertEqual(out_json.read_bytes(), before)                    # no P3 for a backend still loading
        self.assertNotIn(self.secret.read_text(encoding="ascii"), out.getvalue())

    def test_check_model_sends_no_keep_alive_or_num_ctx_on_box_like_profiles(self) -> None:
        bodies = []

        def fake_http(url: str, method: str = "GET", body: dict | None = None, timeout: float = 2.0) -> tuple:
            bodies.append((url, body))
            return 200, {"message": {"content": "A"}, "logprobs": [{"top_logprobs": [{"token": "A"}]}]}
        for profile in ("laptop8g", "box"):
            bodies.clear()
            with self.subTest(profile=profile), mock.patch.dict(os.environ, {"SF_PROFILE": profile, "SF_OLLAMA_URL": "",
                                                                             "SF_MODELS_JSON": ""}), \
                    mock.patch.object(governor, "http_json", side_effect=fake_http):
                config = governor.models_config(self.sfctl.APP_ROOT)
                self.assertEqual(config["ollama_url"], "http://127.0.0.1:11535")
                self.assertTrue(self.sfctl.check_model(config, LLAMA)[0])
                # even a registry that still names them sends neither on a box-like profile
                self.assertTrue(self.sfctl.check_model({**config, "send_keep_alive": "20m", "num_ctx": 8192}, LLAMA)[0])
            for url, body in bodies:
                self.assertTrue(url.startswith("http://127.0.0.1:11535/"), url)
                self.assertNotIn("keep_alive", body)
                self.assertNotIn("num_ctx", body["options"])
        bodies.clear()
        with mock.patch.dict(os.environ, {"SF_PROFILE": "laptop"}), mock.patch.object(governor, "http_json", side_effect=fake_http):
            self.sfctl.check_model({"ollama_url": "http://127.0.0.1:11434", "send_keep_alive": "20m", "num_ctx": 8192,
                                    "think": False}, LLAMA)
        self.assertEqual((bodies[0][1]["keep_alive"], bodies[0][1]["options"]["num_ctx"]), ("20m", 8192))

    def test_residency_passes_with_keep_alive_minus_one(self) -> None:
        row = {"name": LLAMA, "size": 2 * GIB, "size_vram": 2 * GIB, "expires_at": "2318-01-01T00:00:00Z"}
        with mock.patch.object(governor, "ollama_ps", return_value={"up": True, "models": [row]}):
            ok, reason = self.sfctl.check_residency({"ollama_url": "http://127.0.0.1:11535", "live_model": LLAMA})
        self.assertTrue(ok, reason)
        row["expires_at"] = "2026-10-14T12:20:00Z"            # what a per-request keep_alive of 20m leaves behind
        with mock.patch.object(governor, "ollama_ps", return_value={"up": True, "models": [row]}):
            self.assertFalse(self.sfctl.check_residency({"ollama_url": "x", "live_model": LLAMA})[0])

    def test_lan_ip_follows_a_box_that_moved(self) -> None:
        home = self.root / "home"
        home.mkdir()
        env_file = home / "env"
        env_file.write_text("SF_PROFILE=box\nSF_LAN_IP=10.0.0.5\nSF_UDP_MIN=50000\n", encoding="utf-8")
        base = {"SF_HOME": str(home), "SF_LAN_IP": "10.0.0.5"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, base), contextlib.redirect_stdout(out), \
                mock.patch.object(self.sfctl.tls_ca, "probe_default_route", return_value="10.0.7.9"), \
                mock.patch.object(self.sfctl.tls_ca, "current_ips", return_value=["10.0.7.9"]):
            with mock.patch.object(self.sfctl, "services_running", return_value=True):
                self.sfctl.refresh_lan_ip()                        # mark the running station for coordinated restart
                self.assertIn("SF_LAN_IP=10.0.7.9", env_file.read_text(encoding="utf-8"))
                self.assertTrue((home / "state" / "restart-required").exists())
            with mock.patch.object(self.sfctl, "services_running", return_value=False):
                self.sfctl.refresh_lan_ip()
                self.assertEqual(os.environ["SF_LAN_IP"], "10.0.7.9")
        self.assertIn("SF_PROFILE=box\nSF_UDP_MIN=50000\n", env_file.read_text(encoding="utf-8"))
        self.assertIn("SF_LAN_IP=10.0.7.9\n", env_file.read_text(encoding="utf-8"))
        self.assertEqual(len(list(home.glob("env.prev-*"))), 1)
        self.assertIn("moved from 10.0.0.5 to 10.0.7.9", out.getvalue())
        # An explicit pin preserves an assigned address even when the default route changes.
        with mock.patch.dict(os.environ, {"SF_HOME": str(home), "SF_LAN_IP": "10.0.7.9", "SF_LAN_PIN": "1"}), \
                mock.patch.object(self.sfctl.tls_ca, "probe_default_route", return_value="172.16.0.2"), \
                mock.patch.object(self.sfctl.tls_ca, "current_ips", return_value=["172.16.0.2", "10.0.7.9"]):
            self.sfctl.refresh_lan_ip()
        self.assertIn("SF_LAN_IP=10.0.7.9", env_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
