"""Tests for the SELF-TEST step and the end states (contract 10g), sfctl selftest, collect --reason, the doctor
count and the service-row hookup (contract 10h). Stdlib unittest, Linux (the box side); run from deploy/ubuntu:

    python3 -B -m unittest tests.test_selftest_phase -v

The self-test itself (controller/selftest.py) is never run against real services here: a fake script prints the
--progress lines and writes the JSON, exactly in the documented format. No real browser, stick, gio or systemd.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
DEV_ROOT = os.path.dirname(os.path.dirname(UBUNTU))
sys.path.insert(0, UBUNTU)
sys.path.insert(0, HERE)

import sfsetup                                  # noqa: E402
from sfsetup import diag, events, flow          # noqa: E402
from sfsetup.state import Paths                 # noqa: E402
from sfsetup.util import Ctx                    # noqa: E402
import make_fake_stick                          # noqa: E402
import test_diag as td                          # noqa: E402
from sfsetup import rootsteps                   # noqa: E402

linux_only, patched, run_flow, write = td.linux_only, td.patched, td.run_flow, td.write

FAKE_SELFTEST = r'''import json, os, sys
json_path, frames, mode = sys.argv[1], sys.argv[2], sys.argv[3]
names = ["live_status", "setup_avatar", "offer_video", "exam_start", "first_question", "answer_1", "answer_2", "end_and_fps"]
checks = []
if mode == "nojson":                     # the test could not even start: no result file, exit 2
    print("could not start the exam client", file=sys.stderr)
    sys.exit(2)
print("[    0.1] connecting to the kiosk listener", file=sys.stderr, flush=True)
for i, n in enumerate(names):
    ok = not (mode == "fail" and n == "first_question")
    print(json.dumps({"t": i + 0.5, "check": n, "state": "running", "done": i, "total": 8, "frames": i * 25,
                      "fps": 24.0, "audio_level": 0.05}), flush=True)
    print(json.dumps({"t": i + 1.0, "check": n, "state": "ok" if ok else "fail", "done": i + 1, "total": 8,
                      "frames": i * 25 + 20, "fps": 24.0, "audio_level": 0.0}), flush=True)
    checks.append({"name": n, "ok": ok, "detail": "fine" if ok else "no speech within 90 s", "seconds": 1.0})
fps = 24.0
if mode in ("slow", "slow11", "frozen", "slowplus"):     # the ninth check, as controller/selftest.py writes it
    fps = 11.0 if mode == "slow11" else 14.3
    detail = "%.1f fps average over 20.0 s (280 frames), 720x960: below 20 fps" % fps
    if mode == "frozen":
        detail += "; the video froze: the newest frame was 4.1 s old while the avatar was speaking (limit 3 s)"
    checks.append({"name": "video_rate", "ok": False, "detail": detail, "seconds": 1.0})
    if mode == "slowplus":
        checks[4]["ok"], checks[4]["detail"] = False, "no speech within 90 s"
os.makedirs(frames, exist_ok=True)
open(os.path.join(frames, "first.jpg"), "wb").write(b"\xff\xd8fakejpg")
passed = all(c["ok"] for c in checks)
if mode == "warn":
    print(json.dumps({"t": 9.0, "check": "answer_1", "state": "warn", "done": 8, "total": 8, "frames": 200, "fps": 24.0,
                      "audio_level": 0.0}), flush=True)
json.dump({"schema": 1, "pass": passed, "checks": checks,
           "warnings": ["answer_1: the avatar took 61 s to speak"] if mode == "warn" else [], "metrics": {"first_frame_s": 1.2, "fps": fps, "frames": 200,
           "size": [720, 960], "audio_frames": 90, "loud_frames": 40, "turn_latency_s": [2.0, 3.1, 2.8]},
           "frames": ["first.jpg"]}, open(json_path, "w"))
sys.exit(0 if passed else 1)
'''


class FlowBase(td.FieldKitBase):
    """The real flow up to VERIFY on a fake stick, with a fake self-test (no tests of its own)."""

    def setUp(self):
        super().setUp()
        make_fake_stick.build(self.stick, full=True)
        self.sfhome = os.path.join(self.home, "sfhome")
        self._root = patched(rootsteps, can_sudo=lambda: "none", run_root=td.no_root_steps)
        self._root.__enter__()
        self._uv = td.env(UV_STUB_LOG=os.path.join(self.tmp, "uv.log"))
        self._uv.__enter__()

    def tearDown(self):
        self._uv.__exit__(None, None, None)
        self._root.__exit__(None, None, None)
        super().tearDown()

    def argv(self, *extra):
        return ["--stick", self.stick, "--sf-home", self.sfhome, "--yes", "--no-network", "--profile", "laptop8g",
                "--no-ui"] + list(extra)

    def bundles(self, root):
        return sorted(os.path.join(root, n) for n in os.listdir(root)) if os.path.isdir(root) else []

    def fake(self, mode):
        script = write(os.path.join(self.tmp, "fake_selftest.py"), FAKE_SELFTEST)
        calls = []

        def command(ctx, json_path, frames_dir):
            calls.append((json_path, frames_dir))
            return [sys.executable, script, json_path, frames_dir, mode]
        return calls, patched(flow, selftest_command=command, phase_verify=lambda ctx: None,
                              phase_launch=lambda ctx, v: None)

    def events_of(self, bundle):
        with open(os.path.join(bundle, "events.jsonl")) as fh:
            return [json.loads(line) for line in fh]


@linux_only
class SelftestFlowTests(FlowBase):
    """The real flow up to VERIFY (fake stick, laptop8g, foreground), VERIFY itself left out, then the self-test."""

    def test_a_passing_selftest_turns_green_and_saves_its_result(self):
        calls, patch = self.fake("pass")
        with patch:
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 0, text[-3000:])
        self.assertEqual(len(calls), 1)
        json_path, frames = calls[0]
        self.assertTrue(json_path.startswith(os.path.join(self.stick, "reports") + os.sep))   # in the run report
        self.assertTrue(os.path.isfile(json_path))
        self.assertTrue(os.path.isfile(os.path.join(frames, "first.jpg")))
        self.assertIn("self-test end_and_fps: ok (8 of 8 checks done)", text)
        self.assertIn("Self-test passed: 8 checks, 200 video frames at 24.0 per second.", text)
        bundle = self.bundles(os.path.join(self.sfhome, "diag", "pending"))[0]
        evs = self.events_of(bundle)
        lines = [e["line"] for e in evs if e["type"] == "selftest"]
        self.assertEqual(len(lines), 16)
        self.assertEqual(json.loads(lines[0])["t"], 0.5)                       # passed through unchanged
        steps = [(e["id"], e["state"]) for e in evs if e["type"] == "step" and e["id"] == "selftest"]
        self.assertEqual(steps, [("selftest", "working"), ("selftest", "done")])

    def test_a_failing_selftest_is_exit_6_with_its_bundle_before_the_end(self):
        calls, patch = self.fake("fail")
        with patch:
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 6, text[-3000:])
        self.assertIn("SELF-TEST FAILED: first_question: no speech within 90 s", text)
        self.assertIn("The self-test result and its frames are in the report (selftest.json, selftest/).", text)
        self.assertIn("Stopped: bring the stick back to Pat's laptop. Everything about this run is saved on the USB "
                      "stick (reports/", text)
        self.assertLess(text.index("Saving a diagnostic bundle"), text.index("Stopped: bring the stick back"))
        pending = self.bundles(os.path.join(self.sfhome, "diag", "pending"))
        self.assertEqual(len(pending), 1)
        self.assertTrue(pending[0].endswith("-selftest-failed"))
        with open(os.path.join(pending[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual((s["kind"], s["exit_code"], s["phase"]), ("selftest-failed", 6, "selftest"))
        final = [e for e in self.events_of(pending[0]) if e["type"] == "final"]
        self.assertEqual(len(final), 1)                     # the end state is in the replay, though written before it
        self.assertEqual((final[0]["state"], final[0]["title"], final[0]["exit_code"]),
                         ("selftest-failed", flow.STOPPED_TITLE, 6))
        self.assertIn("first_question", final[0]["reason"])
        # item C: the bundle and the station stop stay, and the end text says how to go on. SF_HOME is ~/sfhome here.
        anyway = ("SprintForge is installed. To run it anyway: sprintforge start --kiosk . To redo setup "
                  "without the test: ~/sfhome/tools/sfsetup resume --skip-selftest")
        self.assertIn(anyway, text)
        self.assertIn(anyway, final[0]["reason"])
        self.assertTrue(os.path.isdir(os.path.join(self.stick, "reports", "diag", os.path.basename(pending[0]))))
        runs = [n for n in os.listdir(os.path.join(self.stick, "reports")) if n not in ("diag", "feedback")]
        with open(os.path.join(self.stick, "reports", runs[0], "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "selftest-failed")

    def test_a_selftest_that_could_not_run_does_not_claim_a_result_in_the_report(self):
        calls, patch = self.fake("nojson")
        with patch:
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 6, text[-3000:])
        self.assertIn("SELF-TEST FAILED:", text)
        self.assertIn("SprintForge is installed, but it did not pass its own short exam.", text)
        self.assertNotIn("result and its frames are in the report", text)       # no selftest.json was made
        self.assertFalse(os.path.exists(calls[0][0]))

    def test_a_pass_is_remembered_for_the_end_state(self):
        seen = []
        calls, patch = self.fake("pass")
        with patch, patched(flow, phase_launch=lambda ctx, v: seen.append(getattr(ctx, "selftest_passed", None))):
            rc, text = run_flow(self.argv())
        self.assertEqual((rc, seen), (0, [True]), text[-3000:])
        seen.clear()
        calls, patch = self.fake("fail")
        with patch, patched(flow, phase_launch=lambda ctx, v: seen.append("launched")):
            rc, _text = run_flow(self.argv())
        self.assertEqual((rc, seen), (6, []))

    def test_warnings_keep_the_step_green_and_are_shown(self):
        calls, patch = self.fake("warn")
        with patch:
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 0, text[-3000:])
        self.assertIn("NOTE (self-test): answer_1: the avatar took 61 s to speak", text)
        self.assertIn("self-test answer_1: warn", text)
        evs = self.events_of(self.bundles(os.path.join(self.sfhome, "diag", "pending"))[0])
        done = [e for e in evs if e["type"] == "step" and e["id"] == "selftest" and e["state"] == "done"]
        self.assertIn("passed, with 1 note(s): answer_1", done[0]["note"])
        self.assertTrue(any('"state": "warn"' in e["line"] for e in evs if e["type"] == "selftest"))

    def test_a_slow_video_as_the_only_failure_passes_with_a_note(self):
        """Item O: the 20 fps bar came from a laptop GPU. video_rate alone, at 12 fps or more, is a pass."""
        calls, patch = self.fake("slow")
        with patch:
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 0, text[-3000:])
        note = "Video ran at 14.3 fps, below the 20 fps target; the exam works, it is just less smooth"
        self.assertIn("NOTE (self-test): " + note, text)
        self.assertIn("Self-test passed with a note: 8 of 9 checks met their target", text)
        self.assertNotIn("SELF-TEST FAILED", text)
        evs = self.events_of(self.bundles(os.path.join(self.sfhome, "diag", "pending"))[0])
        done = [e for e in evs if e["type"] == "step" and e["id"] == "selftest" and e["state"] == "done"]
        self.assertIn("passed, with 1 note(s): " + note, done[0]["note"])

    def test_anything_else_wrong_with_the_video_or_the_exam_is_still_exit_6(self):
        for mode, why in (("slow11", "video_rate: 11.0 fps average"),                 # below the 12 fps floor
                          ("frozen", "the video froze"),                              # not just slow
                          ("slowplus", "first_question: no speech within 90 s")):     # another check failed too
            calls, patch = self.fake(mode)
            with patch:
                rc, text = run_flow(self.argv())
            self.assertEqual(rc, 6, (mode, text[-3000:]))
            self.assertIn("SELF-TEST FAILED: ", text)
            self.assertIn(why, text, mode)
            self.assertIn("To run it anyway: ", text)                                  # item C's text on every exit 6
            self.assertNotIn("Self-test passed", text, mode)

    def test_slow_video_only_is_decided_from_the_json(self):
        ok = {"name": "exam_end", "ok": True, "detail": "fine"}
        slow = {"name": "video_rate", "ok": False, "detail": "14.0 fps average over 20.0 s (280 frames), 720x960: "
                                                             "below 20 fps"}

        def result(fps=14.0, checks=None, **extra):
            return dict({"checks": [ok] + (checks if checks is not None else [slow]), "metrics": {"fps": fps},
                         "pass": False, "error": None}, **extra)
        self.assertEqual(flow.slow_video_only(result(14.0)), 14.0)
        self.assertEqual(flow.slow_video_only(result(12)), 12.0)                       # the floor itself passes
        self.assertIsNone(flow.slow_video_only(result(11.99)))
        self.assertIsNone(flow.slow_video_only(result(None)))
        self.assertIsNone(flow.slow_video_only(result(True)))
        self.assertIsNone(flow.slow_video_only(result(14.0, error="could not run")))
        self.assertIsNone(flow.slow_video_only(result(14.0, checks=[dict(slow, ok=None, detail="not run")])))
        self.assertIsNone(flow.slow_video_only(result(14.0, checks=[slow, dict(ok, ok=False, name="answer_1")])))
        self.assertIsNone(flow.slow_video_only(result(14.0, checks=[slow, dict(ok, ok=None, name="answer_2")])))
        self.assertIsNone(flow.slow_video_only(result(14.0, checks=[dict(slow, name="exam_end", ok=False)])))
        self.assertIsNone(flow.slow_video_only(result(14.0, checks=[dict(slow, detail=slow["detail"] + "; the video "
                                                                      "froze: the newest frame was 4.1 s old")])))
        self.assertIsNone(flow.slow_video_only(result(14.0, checks=[dict(slow, detail="14.0 fps, 640x480: 720x960 "
                                                                      "expected on prof_duke")])))
        for junk in (None, [], "text", {"checks": []}, {"checks": "x"}):
            self.assertIsNone(flow.slow_video_only(junk))

    def test_skip_selftest_is_for_debugging_and_says_so(self):
        calls, patch = self.fake("fail")
        with patch:
            rc, text = run_flow(self.argv("--skip-selftest"))
        self.assertEqual(rc, 0, text[-3000:])
        self.assertEqual(calls, [])
        self.assertIn("Skipped (--skip-selftest, for debugging only).", text)
        evs = self.events_of(self.bundles(os.path.join(self.sfhome, "diag", "pending"))[0])
        self.assertIn(("selftest", "skipped", "--skip-selftest (debugging only)"),
                      [(e["id"], e["state"], e.get("note")) for e in evs if e["type"] == "step"])

    def test_a_setup_failure_ends_as_bring_the_stick_back(self):
        from sfsetup.util import SetupError

        def failing(ctx):
            raise SetupError("FAIL: sfctl doctor exit 1 (test)")
        with patched(flow, phase_verify=failing):
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 1)
        bundle = self.bundles(os.path.join(self.sfhome, "diag", "pending"))[0]
        final = [e for e in self.events_of(bundle) if e["type"] == "final"][0]
        self.assertEqual((final["state"], final["title"]), ("failed", flow.STOPPED_TITLE))
        self.assertEqual(final["eject"], flow.EJECT_BACK)
        self.assertIn("doctor exit 1", final["reason"])


FAKE_SYSTEMCTL = r'''#!/bin/sh
echo "$*" >> "%(calls)s"
case "$2" in
  is-active)
    shift 2
    for u in "$@"; do
      if [ -f "%(state)s/stuck-$u" ]; then echo deactivating; elif [ -f "%(state)s/stopped" ]; then echo inactive;
      else echo active; fi
    done
    exit 0;;
  stop) [ "$3" = sf-edge.service ] && touch "%(state)s/stopped"; exit 0;;
esac
exit 0
'''


@linux_only
class SystemdFailureStopTests(FlowBase):
    """Under systemd the units outlive setup: a run that started them and then fails stops them again once its
    diagnostic bundle is written, and the end state says so (Codex review 2026-10-15). The foreground supervisor's
    own stop is unchanged (the laptop8g tests above call no systemctl)."""

    def systemctl(self, stuck=()):
        self.calls = os.path.join(self.tmp, "systemctl.log")
        state = os.path.join(self.tmp, "sysd")
        os.makedirs(state, exist_ok=True)
        for u in stuck:
            write(os.path.join(state, "stuck-" + u), "")
        write(os.path.join(self.bin, "systemctl"), FAKE_SYSTEMCTL % {"calls": self.calls, "state": state}, 0o755)

    def box_argv(self):
        return ["--stick", self.stick, "--sf-home", self.sfhome, "--yes", "--no-network", "--profile", "box",
                "--no-driver", "--no-ui"]

    def no_install(self, ctx, *_args):
        os.makedirs(ctx.paths.app_current, exist_ok=True)      # the self-test runs from app/current

    def log(self):
        with open(self.calls) as fh:
            return fh.read().splitlines()

    def final_of(self, text):
        bundle = self.bundles(os.path.join(self.sfhome, "diag", "pending"))[0]
        return [e for e in self.events_of(bundle) if e["type"] == "final"][0]

    def started_by_setup(self, fail=None):
        """phase_verify as under systemd: nothing ran before, sfctl doctor started the station."""
        from sfsetup.util import SetupError

        def verify(ctx):
            ctx.station_started = True
            if fail:
                raise SetupError(fail)
            return None, flow.inst.sfctl_env(ctx)
        return verify

    def test_a_failed_selftest_stops_the_station_after_the_bundle(self):
        self.systemctl()
        calls, patch = self.fake("fail")
        with patch, patched(flow, phase_install=self.no_install, phase_verify=self.started_by_setup()):
            rc, text = run_flow(self.box_argv())
        self.assertEqual(rc, 6, text[-3000:])
        stops = [l for l in self.log() if " stop " in l]
        self.assertEqual(stops, ["--user stop %s" % n for n in flow.STATION_UNITS])
        self.assertLess(text.index("Saving a diagnostic bundle"), text.index(flow.STATION_STOPPED))
        self.assertLess(text.index(flow.STATION_STOPPED), text.index("Stopped: bring the stick back"))
        self.assertIn(flow.STATION_STOPPED, self.final_of(text)["reason"])

    def test_a_failed_doctor_stops_the_station_and_says_when_it_could_not(self):
        self.systemctl(stuck=("sf-backend.service",))
        with patched(flow, phase_install=self.no_install,
                     phase_verify=self.started_by_setup(fail="FAIL: sfctl doctor exit 1 (test)")):
            rc, text = run_flow(self.box_argv())
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("could not all be stopped (sf-backend.service deactivating)", text)
        self.assertEqual(len([l for l in self.log() if " stop " in l]), len(flow.STATION_UNITS))

    def test_nothing_is_stopped_when_setup_did_not_start_the_station(self):
        self.systemctl()
        calls, patch = self.fake("fail")
        with patch, patched(flow, phase_install=self.no_install, phase_verify=lambda ctx: None):
            rc, text = run_flow(self.box_argv())
        self.assertEqual(rc, 6, text[-3000:])
        self.assertEqual([l for l in self.log() if " stop " in l], [])
        self.assertNotIn(flow.STATION_STOPPED, text)


class PendingEndStateTests(unittest.TestCase):
    """"Waiting on the box owner" says so when the self-test passed (systemd box-profile run 2026-10-15)."""

    def final(self, **ctx_attrs):
        bus = events.Bus()
        events.install(bus)
        try:
            ctx = types.SimpleNamespace(opts=types.SimpleNamespace(skip_selftest=False), dry=False, stick=None,
                                        pending=[{"step": "apt-packages", "blocks_verify": False}],
                                        paths=types.SimpleNamespace(root="/home/team/sprintforge"),
                                        report=types.SimpleNamespace(dir=None))
            for k, v in ctx_attrs.items():
                setattr(ctx, k, v)
            with contextlib.redirect_stdout(io.StringIO()):
                flow.end_ok(ctx)
            return [e for e in events.history() if e.get("type") == "final"][-1]
        finally:
            events.uninstall()

    def test_pending_after_a_passed_selftest_says_it_passed(self):
        final = self.final(selftest_passed=True)
        self.assertEqual((final["state"], final["title"], final["exit_code"]), ("pending", "Waiting on the box owner", 5))
        self.assertIn("SprintForge passed its self-test. SprintForge is running.", final["reason"])
        self.assertIn("One system step is left for", final["reason"])

    def test_pending_without_a_selftest_pass_does_not_claim_one(self):
        self.assertNotIn("self-test", self.final()["reason"])
        self.assertIn("The self-test was skipped (--skip-selftest).",
                      self.final(opts=types.SimpleNamespace(skip_selftest=True), selftest_passed=False)["reason"])

    def test_complete_still_says_it_passed(self):
        final = self.final(pending=[], selftest_passed=True, dry=True)
        self.assertEqual((final["state"], final["title"]), ("ok", "Complete"))
        self.assertIn("SprintForge passed its self-test.", final["reason"])


class ReportSelftestTests(unittest.TestCase):
    """The run report fell back to the box: its self-test result rides in the bundle (Codex review 2026-10-15)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="sf-rst-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ctx(self, report_dir, stick=None):
        return types.SimpleNamespace(report=types.SimpleNamespace(dir=report_dir), stick=stick)

    def bundle(self, name):
        b = os.path.join(self.tmp, "sf", "diag", "pending", name)
        write(os.path.join(b, "summary.json"), json.dumps({"files": ["summary.json", "system.txt"]}))
        write(os.path.join(b, "system.txt"), "synthetic system facts")
        return b

    def test_a_report_on_the_box_puts_its_selftest_into_the_bundle(self):
        rdir = os.path.join(self.tmp, "sf", "reports", "box-20261015T000000Z")
        write(os.path.join(rdir, "selftest.json"), '{"pass": true}')
        write(os.path.join(rdir, "selftest", "first.jpg"), b"\xff\xd8jpg")
        write(os.path.join(rdir, "selftest", "notes.txt"), "not a frame")
        write(os.path.join(rdir, "install.json"), "{}")
        b = self.bundle("box-20261015T000001Z-setup-ok")
        added = flow.add_report_selftest(self.ctx(rdir), {"bundle": b, "on_stick": None})
        self.assertEqual(added, ["selftest.json", "selftest/first.jpg"])
        with open(os.path.join(b, "summary.json")) as fh:
            self.assertEqual(json.load(fh)["files"], ["selftest.json", "selftest/first.jpg", "summary.json", "system.txt"])
        dst = os.path.join(self.tmp, "stick", "reports", "diag", "x")
        copied = diag.copy_item("diag", b, dst)                 # the allowlist takes them to the stick at collect
        self.assertIn("selftest/first.jpg", copied["copied"])
        self.assertIn("selftest.json", copied["copied"])

    def test_a_report_on_the_stick_adds_nothing(self):
        stick = os.path.join(self.tmp, "stick")
        rdir = os.path.join(stick, "reports", "box-20261015T000000Z")
        write(os.path.join(rdir, "selftest.json"), '{"pass": true}')
        b = self.bundle("box-20261015T000001Z-setup-ok")
        self.assertEqual(flow.add_report_selftest(self.ctx(rdir, stick), {"bundle": b}), [])
        self.assertFalse(os.path.exists(os.path.join(b, "selftest.json")))
        self.assertEqual(flow.add_report_selftest(self.ctx(None), {"bundle": b}), [])
        self.assertEqual(flow.add_report_selftest(self.ctx(rdir), None), [])


class SelftestReasonTests(unittest.TestCase):
    def test_one_line_on_what_failed(self):
        result = {"pass": False, "checks": [{"name": "offer_video", "ok": False, "detail": "no frame in 30 s"},
                                            {"name": "exam_start", "ok": True}]}
        self.assertEqual(flow.selftest_reason(result, 1, False), "offer_video: no frame in 30 s")
        self.assertIn("could not run", flow.selftest_reason(None, 2, False))
        self.assertIn("did not finish within", flow.selftest_reason(None, -15, True))
        self.assertIn("wrote no result", flow.selftest_reason(None, 0, False))
        self.assertIn("did not say pass", flow.selftest_reason({"pass": False, "checks": []}, 0, False))


class DoctorCountTests(unittest.TestCase):
    def tearDown(self):
        events.uninstall()

    def test_count_events_follow_the_doctor(self):
        bus = events.install(events.Bus())
        counter = flow.DoctorCounter()
        for line in ("      doctor: 3 checks", "SKIP  units installed        no systemd here",
                     "      waited for the services: gateway up, backend ready",
                     "PASS  gpu                    RTX PRO 2000", "FAIL  edge                   kiosk answered nothing"):
            counter(line)
        counts = [(e["done"], e["total"], e.get("current")) for e in bus.since(0) if e["type"] == "count"]
        self.assertEqual(counts[0], (0, 3, None))
        self.assertEqual([c[:2] for c in counts[1:]], [(1, 3), (2, 3), (3, 3)])
        self.assertEqual(counts[2][2], "Graphics card (GPU)")
        self.assertTrue(all(e["step"] == "health" for e in bus.since(0) if e["type"] == "count"))


class ServiceWatchHookTests(unittest.TestCase):
    def tearDown(self):
        events.uninstall()

    def ctx(self):
        import argparse
        return Ctx(argparse.Namespace(dry_run=False, no_network=True), Paths("/tmp/none-sf"), None)

    def test_the_four_urls_go_to_servicewatch_and_it_is_stopped(self):
        seen = {}

        class Handle:
            stopped = False

            def stop(self):
                Handle.stopped = True

        def start(urls, emit, **kw):
            seen["urls"], seen["emit"], seen["kw"] = urls, emit, kw
            return Handle()
        fake = types.ModuleType("sfsetup.servicewatch")
        fake.start = start
        old_mod, had_attr = sys.modules.get("sfsetup.servicewatch"), hasattr(sfsetup, "servicewatch")
        old_attr = getattr(sfsetup, "servicewatch", None)
        sys.modules["sfsetup.servicewatch"] = fake
        sfsetup.servicewatch = fake
        try:
            ctx = self.ctx()
            self.assertIsNone(flow.start_service_watch(ctx, {}))           # no page and no recording bus: none
            events.install(events.Bus())
            handle = flow.start_service_watch(ctx, {"SF_BACKEND_URL": "http://127.0.0.1:48610", "SF_KIOSK_PORT": "48611"})
            self.assertEqual(seen["urls"], {"Ollama": "http://127.0.0.1:11535/api/version",
                                            "Avatar backend": "http://127.0.0.1:48610/health",
                                            "Gateway": "http://127.0.0.1:38100/health",
                                            "Web edge": "http://127.0.0.1:48611/__sf/live/status"})
            self.assertIs(seen["emit"], events.emit)
            self.assertEqual(seen["kw"]["timeout"], flow.DOCTOR_WAIT_S)     # never ready: failed, when the doctor gives up
            self.assertEqual(seen["kw"]["timeout"], 600)
            self.assertTrue(callable(seen["kw"]["process_seen"]))  # systemd here: its unit counts as "starting"
            flow.stop_service_watch(handle)
            self.assertTrue(Handle.stopped)
            fake.start = lambda urls, emit, **kw: (_ for _ in ()).throw(RuntimeError("broken watch"))
            self.assertIsNone(flow.start_service_watch(ctx, {}))             # a broken module never stops setup
            flow.stop_service_watch(None)
        finally:
            if old_mod is None:
                sys.modules.pop("sfsetup.servicewatch", None)
            else:
                sys.modules["sfsetup.servicewatch"] = old_mod
            if had_attr:
                sfsetup.servicewatch = old_attr
            else:
                del sfsetup.servicewatch


class ProcessSeenTests(unittest.TestCase):
    """A service row says "starting" while its unit or process runs and its port is still closed (box-profile
    systemd run 2026-10-15: the backend row said "Not started yet" for 72 s while it loaded its model)."""

    def ctx(self, no_systemd):
        import argparse
        return Ctx(argparse.Namespace(dry_run=False, no_network=True, no_systemd=no_systemd), Paths("/tmp/none-sf"), None)

    def test_systemd_asks_is_active_for_the_rows_unit(self):
        asked = []

        def qrun(argv, timeout=30, env=None):
            asked.append(argv)
            return (0, "active", "") if argv[-1] == "sf-backend.service" else (3, "inactive", "")
        with patched(flow, qrun=qrun):
            seen = flow.process_seen_for(self.ctx(False))
            self.assertTrue(seen("Avatar backend"))
            self.assertFalse(seen("Gateway"))
            self.assertFalse(seen("Something else"))
        self.assertEqual(asked, [["systemctl", "--user", "is-active", "sf-backend.service"],
                                 ["systemctl", "--user", "is-active", "sf-gateway.service"]])
        with patched(flow, qrun=lambda argv, timeout=30, env=None: (None, "", "not found")):
            self.assertFalse(flow.process_seen_for(self.ctx(False))("Ollama"))

    def test_the_supervisor_looks_at_its_own_processes(self):
        class Proc:
            def __init__(self, rc):
                self.rc = rc

            def poll(self):
                return self.rc
        sup = types.SimpleNamespace(procs={"sf-backend": (Proc(None), {}), "sf-edge": (Proc(1), {})})
        seen = flow.process_seen_for(self.ctx(True), sup)
        self.assertTrue(seen("Avatar backend"))
        self.assertFalse(seen("Web edge"))
        self.assertFalse(seen("Ollama"))
        self.assertIsNone(flow.process_seen_for(self.ctx(True)))


@linux_only
class EndTouchesTests(td.FieldKitBase):
    def test_launcher_icon_is_set_with_gio_best_effort(self):
        import argparse
        gio_log = os.path.join(self.tmp, "gio.log")
        write(os.path.join(self.bin, "gio"), "#!/bin/sh\necho \"$*\" >> %s\n" % gio_log, 0o755)
        write(os.path.join(self.stick, flow.LAUNCHER_NAME), b"\x7fELF", 0o755)
        ctx = Ctx(argparse.Namespace(dry_run=False, no_network=True), Paths(self.sf), self.stick)
        self.assertTrue(flow.set_launcher_icon(ctx))
        icon = os.path.join(self.sf, "share", flow.ICON_NAME)
        self.assertTrue(os.path.isfile(icon))
        with open(gio_log) as fh:
            self.assertEqual(fh.read().strip(), "set %s metadata::custom-icon file://%s"
                             % (os.path.join(self.stick, flow.LAUNCHER_NAME), icon))
        os.remove(gio_log)
        ctx = Ctx(argparse.Namespace(dry_run=False, no_network=True), Paths(self.sf), None)
        self.assertFalse(flow.set_launcher_icon(ctx))                          # no stick: nothing, silently
        self.assertFalse(os.path.exists(gio_log))


@linux_only
class CollectReasonTests(td.FieldKitBase):
    def collect(self, *args):
        e = dict(os.environ, PYTHONPATH=UBUNTU, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-m", "sfsetup", "collect", "--sf-home", self.sf] + list(args), env=e,
                              capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)

    def test_reason_names_the_bundle_and_exit_5_means_kept_on_the_box(self):
        os.makedirs(self.sf)
        out = self.collect("--stick", self.stick, "--reason", "Save to USB (button)")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        found = os.listdir(os.path.join(self.stick, "reports", "diag"))
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].endswith("-save-to-usb-button"), found)
        with open(os.path.join(self.stick, "reports", "diag", found[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual(s["kind"], "collect")
        self.assertIn(s["reason"], ("Save to USB (button)", "save-to-usb-button"))    # as given, or as its name tag
        self.assertEqual(diag.reason_tag("save-to-usb"), "save-to-usb")
        out = self.collect("--reason", "save-to-usb")                          # no stick anywhere
        self.assertEqual(out.returncode, 5, out.stdout + out.stderr)
        kept = [n for n in os.listdir(os.path.join(self.sf, "diag", "pending")) if "-save-to-usb" in n]
        self.assertEqual(len(kept), 2)                                         # the first one too: nothing deleted


@linux_only
class SfctlSelftestTests(td.FieldKitBase):
    def sfctl(self, *args, extra=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
        e.update(SF_HOME=self.sf, SF_NO_SYSTEMD="1", PYTHONDONTWRITEBYTECODE="1")
        e.update(extra or {})
        return subprocess.run([sys.executable, os.path.join(DEV_ROOT, "controller", "sfctl.py")] + list(args), env=e,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)

    def test_selftest_runs_with_the_backend_python_and_passes_its_exit_code(self):
        if not os.path.isfile(os.path.join(DEV_ROOT, "controller", "selftest.py")):
            self.skipTest("controller/selftest.py is not in this tree yet")
        os.makedirs(self.sf)
        out = self.sfctl("selftest", "--progress", extra={"SF_BACKEND_PYTHON": os.path.join(self.tmp, "missing")})
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("backend python is missing", out.stderr)
        log = os.path.join(self.tmp, "args.log")
        fake = write(os.path.join(self.tmp, "fake-python"), "#!/bin/sh\necho \"$*\" > %s\nexit 1\n" % log, 0o755)
        out = self.sfctl("selftest", "--json", "/x/selftest.json", "--frames", "/x/frames", "--progress",
                         extra={"SF_BACKEND_PYTHON": fake})
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        with open(log) as fh:
            argv = fh.read().split()
        self.assertTrue(argv[0].endswith("controller/selftest.py"))
        self.assertEqual(argv[1:], ["--base", "http://127.0.0.1:8444", "--json", "/x/selftest.json", "--frames",
                                    "/x/frames", "--progress"])


if __name__ == "__main__":
    unittest.main()
