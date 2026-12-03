"""Tests for the /view snapshot (sfsetup/viewmodel.py), the GET /view route and the window choice in uiserver,
and the parts of uiwindow_gtk.py that run without GTK. Stdlib unittest; run from deploy/ubuntu:

    python3 -m unittest discover -s tests -p "test_viewmodel.py" -v

No window is opened and no browser starts: the GTK spawn is tested with a stand-in python that has no GTK,
and the page server only ever binds 127.0.0.1 on a port in 18400-18499.
"""
import contextlib
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
sys.path.insert(0, UBUNTU)
sys.path.insert(0, HERE)

from sfsetup import events, uiserver, uiwindow_gtk, viewmodel  # noqa: E402
from test_setup_ui import UITestBase, request                  # noqa: E402

LINUX = sys.platform.startswith("linux")
TOP_KEYS = {"schema", "seq", "mode", "box", "app_version", "started_utc", "overall", "now", "steps", "services",
            "checks", "selftest", "plan", "question", "log", "final", "links"}


@contextlib.contextmanager
def env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class Hist:
    """Synthetic bus events with chosen times."""

    def __init__(self):
        self.events = []

    def __call__(self, t, type_, **data):
        ev = {"seq": len(self.events) + 1, "t": float(t), "type": type_}
        ev.update(data)
        self.events.append(ev)
        return self


def step(h, t, sid, state, note=None):
    return h(t, "step", id=sid, state=state, note=note)


class ViewModelTests(unittest.TestCase):
    def test_empty_history_has_every_field_and_no_made_up_numbers(self):
        v = viewmodel.build([], now=None)
        self.assertEqual(set(v) & TOP_KEYS, TOP_KEYS)
        self.assertEqual(v["schema"], 1)
        self.assertEqual(v["seq"], 0)
        self.assertIsNone(v["overall"]["percent"])
        self.assertTrue(v["overall"]["basis"])
        self.assertIsNone(v["now"]["stalled_s"])
        self.assertEqual(v["now"]["bar"]["kind"], "none")
        self.assertIsNone(v["now"]["bar"]["value"])
        self.assertIsNone(v["now"]["bar"]["last_time_s"])
        for k in ("selftest", "plan", "question", "final", "links", "box", "app_version"):
            self.assertIsNone(v[k], k)
        self.assertEqual(v["services"], [])
        self.assertEqual(v["checks"], [])
        self.assertEqual(v["log"], [])
        self.assertEqual([s["id"] for s in v["steps"]], ["check", "plan", "copy", "setup", "owner", "health", "launch"])
        for s in v["steps"]:
            self.assertEqual(s["state"], "waiting")
            self.assertIsNone(s["elapsed_s"])
            self.assertIsNone(s["note"])
        json.dumps(v)

    def test_selftest_step_appears_when_listed_or_seen(self):
        ids = lambda v: [s["id"] for s in v["steps"]]  # noqa: E731
        self.assertIn("selftest", ids(viewmodel.build([], step_ids=events.STEP_IDS + ("selftest",))))
        h = Hist()
        step(h, 1, "selftest", "working")
        got = ids(viewmodel.build(h.events, now=2))
        self.assertEqual(got, ["check", "plan", "copy", "setup", "owner", "health", "selftest", "launch"])
        sv = [s for s in viewmodel.build(h.events, now=2)["steps"] if s["id"] == "selftest"][0]
        self.assertEqual(sv["title"], "Self-test")
        self.assertIn("no one watching", sv["plain"])

    def test_meta_mode_steps_elapsed_and_notes(self):
        h = Hist()
        h(0, "meta", box="lab-box-7", app_version="2026.10.17-1", preview=True)
        step(h, 1, "check", "working")
        step(h, 4.5, "check", "done")
        step(h, 5, "plan", "working")
        v = viewmodel.build(h.events, now=12.9, started_utc="2026-10-15T15:00:00Z")
        self.assertEqual(v["mode"], "preview")
        self.assertEqual(v["box"], "lab-box-7")
        self.assertEqual(v["app_version"], "2026.10.17-1")
        self.assertEqual(v["started_utc"], "2026-10-15T15:00:00Z")
        st = {s["id"]: s for s in v["steps"]}
        self.assertEqual((st["check"]["state"], st["check"]["elapsed_s"]), ("done", 3))
        self.assertEqual((st["plan"]["state"], st["plan"]["elapsed_s"]), ("working", 7))
        self.assertIsNone(st["copy"]["elapsed_s"])
        self.assertEqual(viewmodel.build(h.events, now=1, mode="replay")["mode"], "replay")
        step(h, 13, "plan", "failed", "Cancel was chosen")
        st = {s["id"]: s for s in viewmodel.build(h.events, now=20)["steps"]}
        self.assertEqual((st["plan"]["state"], st["plan"]["note"], st["plan"]["elapsed_s"]),
                         ("failed", "Cancel was chosen", 8))

    def test_copy_bar_is_bytes_with_the_page_words(self):
        h = Hist()
        step(h, 0, "copy", "working")
        h(0.1, "item", id="a", name="Language model", total=4 * 10**9, state="working", note="copying and checking")
        h(0.2, "item", id="b", name="Voice", total=6 * 10**9, state="waiting")
        h(10, "progress", id="a", done=2 * 10**9, total=4 * 10**9)
        h(20, "progress", id="a", done=4 * 10**9, total=4 * 10**9)
        v = viewmodel.build(h.events, now=21)
        bar = v["now"]["bar"]
        self.assertEqual(bar["kind"], "determinate")
        self.assertAlmostEqual(bar["value"], 0.4)
        self.assertEqual(bar["label"], "4.0 GB of 10.0 GB")
        self.assertEqual(bar["elapsed_s"], 21)
        self.assertIsNone(bar["last_time_s"])
        self.assertIn("4.0 GB of 10.0 GB checked", v["now"]["detail"])
        self.assertIn("per second", v["now"]["detail"])
        self.assertEqual(v["copy"]["current"], "Language model")
        self.assertEqual((v["copy"]["parts_done"], v["copy"]["parts_total"]), (0, 2))
        # copy is 48 of the 91 shares of a run without the self-test step; 40% of it is counted
        self.assertEqual(v["overall"]["percent"], int(48 * 0.4 * 100 / 91.0))

    def test_count_and_waiting_events(self):
        h = Hist()
        step(h, 0, "setup", "working")
        h(1, "count", step="setup", label="Installing package", done=0, total=91, current=None)
        h(5, "count", step="setup", label="Installing package", done=37, total=91, current="torch")
        v = viewmodel.build(h.events, now=6)
        self.assertEqual(v["now"]["bar"]["kind"], "determinate")
        self.assertAlmostEqual(v["now"]["bar"]["value"], round(37 / 91.0, 4))
        self.assertEqual(v["now"]["text"], "Installing package")
        self.assertEqual(v["now"]["bar"]["label"], "37 of 91: torch")
        self.assertEqual(v["now"]["bar"]["elapsed_s"], 5)
        self.assertEqual(v["overall"]["percent"], int(20 * 37 / 91.0))
        step(h, 7, "setup", "done")
        step(h, 8, "health", "working")
        h(10, "waiting", step="health", text="Waiting for the avatar model to load (backend /health)")
        v = viewmodel.build(h.events, now=44)
        self.assertEqual(v["now"]["text"], "Waiting for the avatar model to load (backend /health)")
        self.assertEqual(v["now"]["bar"]["kind"], "indeterminate")
        self.assertIsNone(v["now"]["bar"]["value"])
        self.assertEqual(v["now"]["bar"]["elapsed_s"], 34)
        self.assertIsNone(v["now"]["stalled_s"])
        # the waiting ends with its step
        step(h, 45, "health", "done")
        self.assertEqual(viewmodel.build(h.events, now=46)["now"]["bar"]["kind"], "none")

    def test_install_sequence_bar_follows_the_newest_count_and_copy_percent_stays_bytes(self):
        """Regression (install.py events): setup counts arrive while copy is still open."""
        G = 10**9
        h = Hist()
        step(h, 0, "check", "done")
        step(h, 1, "plan", "done")
        step(h, 2, "copy", "working")
        h(2.1, "item", id="wheels-backend", name="Avatar engine packages", total=10 * G, state="working")
        h(2.2, "item", id="ollama-model", name="Language model", total=10 * G, state="waiting")
        h(10, "progress", id="wheels-backend", done=10 * G, total=10 * G)
        h(10.1, "item", id="wheels-backend", state="done")
        step(h, 11, "setup", "working")
        h(11.1, "sub", id="venv-backend", state="working", label="Python environment for the avatar engine",
          step="setup")
        p_copy_bytes = viewmodel.build(h.events, now=12)["overall"]["percent"]
        h(12, "count", step="setup", label="Installing packages for the avatar engine", done=0, total=91, current=None)
        h(14, "count", step="setup", label="Installing packages for the avatar engine", done=37, total=91,
          current="torch")
        v = viewmodel.build(h.events, now=15)
        self.assertEqual(v["now"]["text"], "Installing packages for the avatar engine")
        self.assertEqual(v["now"]["bar"]["kind"], "determinate")
        self.assertAlmostEqual(v["now"]["bar"]["value"], round(37 / 91.0, 4))
        self.assertEqual(v["now"]["bar"]["label"], "37 of 91: torch")
        self.assertEqual(v["now"]["bar"]["elapsed_s"], 3)
        p_setup = v["overall"]["percent"]
        self.assertGreaterEqual(p_setup, p_copy_bytes)
        # a count on the copy step leads the bar but never moves the percent (copy is bytes only)
        h(16, "count", step="copy", label="Placing the language model files (blobs first, then the manifest)",
          done=2, total=5, current="sha256-6a0746a1ec1a")
        v = viewmodel.build(h.events, now=17)
        self.assertEqual(v["now"]["text"], "Placing the language model files (blobs first, then the manifest)")
        self.assertAlmostEqual(v["now"]["bar"]["value"], 0.4)
        self.assertEqual(v["overall"]["percent"], p_setup)
        h(18, "count", step="setup", label="Placing the language model files (blobs first, then the manifest)",
          done=5, total=5, current=None)
        h(19, "waiting", step="setup", text="Waiting for uv to resolve the wheel folder")
        v = viewmodel.build(h.events, now=29)
        self.assertEqual(v["now"]["text"], "Waiting for uv to resolve the wheel folder")
        self.assertEqual((v["now"]["bar"]["kind"], v["now"]["bar"]["elapsed_s"]), ("indeterminate", 10))
        p_wait = v["overall"]["percent"]
        self.assertGreaterEqual(p_wait, p_setup)
        # a new count starting at 0 never pulls the percent back
        h(30, "count", step="setup", label="Installing packages for the exam engine", done=0, total=40, current=None)
        self.assertGreaterEqual(viewmodel.build(h.events, now=31)["overall"]["percent"], p_wait)
        h(31, "service", name="Ollama", state="starting", detail=None)
        h(33, "service", name="Ollama", state="ready", detail="answered")
        v = viewmodel.build(h.events, now=34)
        self.assertEqual([s["state"] for s in v["services"]], ["ready", "waiting", "waiting", "waiting"])

    def test_stall_after_60_s_of_nothing_and_not_while_asking_or_done(self):
        h = Hist()
        step(h, 0, "setup", "working")
        h(5, "activity", text="Building the backend environment")
        self.assertIsNone(viewmodel.build(h.events, now=64)["now"]["stalled_s"])
        self.assertEqual(viewmodel.build(h.events, now=65)["now"]["stalled_s"], 60)
        self.assertEqual(viewmodel.build(h.events, now=130.4)["now"]["stalled_s"], 125)
        h(129, "log", line="still going")
        self.assertIsNone(viewmodel.build(h.events, now=130)["now"]["stalled_s"])
        h(130, "ask", id="plan", question="Install SprintForge as planned?", auto_after=None)
        self.assertIsNone(viewmodel.build(h.events, now=500)["now"]["stalled_s"])
        h(131, "final", state="ok", title="Complete", reason="", report=None, exit_code=0, eject=None)
        self.assertIsNone(viewmodel.build(h.events, now=900)["now"]["stalled_s"])

    def test_percent_basis_never_runs_ahead_and_ends_at_100_only_on_success(self):
        h = Hist()
        step(h, 0, "check", "done")
        step(h, 1, "plan", "done")
        step(h, 2, "copy", "working")
        v = viewmodel.build(h.events, now=3)
        self.assertEqual(v["overall"]["percent"], 6)          # check 3 + plan 3; copy has nothing counted
        self.assertIn("fixed step shares", v["overall"]["basis"])
        step(h, 3, "health", "working")
        h(4, "check", name="gpu", result="PASS", title="Graphics card", plain="x", reason="ok")
        self.assertEqual(viewmodel.build(h.events, now=5)["overall"]["percent"], 6)   # checks without a total
        h(6, "final", state="stopped", title="Stopped", reason="the GPU", report="reports/x", exit_code=1,
          eject="Eject it")
        v = viewmodel.build(h.events, now=7)
        self.assertLess(v["overall"]["percent"], 100)
        self.assertEqual(v["final"]["state"], "stopped")
        self.assertEqual(v["final"]["exit_code"], 1)
        h2 = Hist()
        step(h2, 0, "check", "working")
        h2(1, "final", state="ok", title="Complete", reason="", report=None, exit_code=0, eject=None)
        v = viewmodel.build(h2.events, now=2)
        self.assertEqual((v["overall"]["percent"], v["final"]["state"]), (100, "complete"))
        self.assertEqual(viewmodel.WEIGHTS and sum(viewmodel.WEIGHTS.values()), 100)

    def test_services_checks_and_selftest_rows(self):
        h = Hist()
        step(h, 0, "health", "working")
        h(1, "service", name="Ollama", state="starting", detail=None)
        h(3, "service", name="Ollama", state="ready", detail="answered on 11535")
        h(4, "service", name="sf-backend", state="loading", detail="loading wav2lip")
        h(5, "service", name="nonsense", state="ready", detail=None)
        h(6, "check", name="gpu", result="PASS", title="Graphics card", plain="Works", reason="RTX token=abc")
        v = viewmodel.build(h.events, now=10)
        svc = {s["name"]: s for s in v["services"]}
        self.assertEqual(list(svc), ["Ollama", "Avatar backend", "Gateway", "Web edge"])
        self.assertEqual((svc["Ollama"]["state"], svc["Ollama"]["elapsed_s"]), ("ready", 2))
        self.assertEqual((svc["Avatar backend"]["state"], svc["Avatar backend"]["elapsed_s"]), ("loading", 6))
        self.assertEqual((svc["Gateway"]["state"], svc["Gateway"]["elapsed_s"]), ("waiting", None))
        self.assertEqual(v["checks"][0]["result"], "PASS")
        self.assertEqual(v["checks"][0]["reason"], "RTX token=<hidden>")
        self.assertIsNone(v["selftest"])
        step(h, 11, "selftest", "working")
        h(12, "selftest", line=json.dumps({"check": "offer", "state": "running", "done": 2, "total": 8}))
        h(13, "selftest", line=json.dumps({"check": "offer", "ok": True, "detail": "first frame in 1.2 s",
                                           "fps": 24.6, "frames": 180, "audio_level": 0.4, "done": 3}))
        h(14, "selftest", name="exam start", state="fail", detail="503")
        v = viewmodel.build(h.events, now=15)
        st = v["selftest"]
        self.assertEqual((st["done"], st["total"], st["fps"], st["frames"], st["audio_level"]), (3, 8, 24.6, 180, 0.4))
        self.assertEqual([(c["name"], c["state"]) for c in st["checks"]], [("offer", "ok"), ("exam start", "fail")])
        self.assertEqual(st["checks"][0]["detail"], "first frame in 1.2 s")
        self.assertEqual(v["overall"]["percent"] >= 0, True)
        # the real client's ids get plain titles; warn is a slow but passing turn; warnings reach the end state
        h(15, "selftest", line=json.dumps({"t": 9.0, "check": "typed_answers", "state": "warn", "done": 6,
                                           "total": 8, "detail": "second turn took 34 s"}))
        h(16, "selftest", line=json.dumps({"warnings": ["typed_answers: second turn took 34 s"]}))
        step(h, 17, "selftest", "done")
        h(18, "final", state="ok", title="Complete", reason="", report=None, exit_code=0, eject=None)
        v = viewmodel.build(h.events, now=19)
        row = [c for c in v["selftest"]["checks"] if c["name"] == "typed_answers"][0]
        self.assertEqual((row["state"], row["title"], row["detail"]), ("warn", "Answers answered", "second turn took 34 s"))
        self.assertEqual(v["final"]["warnings"], ["typed_answers: second turn took 34 s"])
        self.assertEqual(v["final"]["state"], "complete")

    def test_plan_question_links_and_log(self):
        h = Hist()
        step(h, 0, "plan", "working")
        h(1, "plan", app_version="2026.10.17-1", sf_home="~/sprintforge", counts={"add": 2, "keep": 1, "skip": 0},
          items=[{"id": "a", "name": "Python", "action": "add", "bytes": 49 * 10**6, "source_text": "From the stick"},
                 {"id": "b", "name": "Ollama", "action": "keep", "bytes": 2 * 10**9, "source_text": ""}],
          space={"add": 3 * 10**9, "limit": 80 * 10**9, "left_after": 60 * 10**9},
          root=[{"title": "System packages", "reason": "for the box owner", "state": "owner"}],
          setup_steps=[{"id": "env", "label": "Settings file"}])
        h(2, "ask", id="plan", question="Install SprintForge as planned?", auto_after=8.3)
        v = viewmodel.build(h.events, now=3)
        self.assertEqual(v["question"], {"id": "plan", "text": "Install SprintForge as planned?", "answered": None,
                                         "auto_after_s": 8, "answered_by": None})
        self.assertEqual(v["now"]["text"], "Waiting for Install or Cancel (here or in the terminal)")
        self.assertEqual(v["plan"]["items"][0], {"act": "ADD", "name": "Python", "size": "49 MB",
                                                 "note": "From the stick"})
        self.assertEqual(v["plan"]["items"][1]["act"], "KEEP")
        self.assertIn("Setup will add 2 parts to ~/sprintforge: about 3.0 GB once installed.", v["plan"]["space"])
        self.assertEqual(v["plan"]["root_steps"], ["System packages: for the box owner (for the box owner)"])
        self.assertEqual(v["app_version"], "2026.10.17-1")
        h(4, "answer", id="plan", approve=True, source="page")
        self.assertTrue(viewmodel.build(h.events, now=5)["question"]["answered"])
        for i in range(40):
            h(5 + i, "log", line="line %d token=secret" % i)
        h(50, "launch", student_url="https://10.0.0.5:8443/?mode=live#/student",
          kiosk_url="http://127.0.0.1:8444/?mode=live#/student", foreground=False, prof_available=True, note=None)
        v = viewmodel.build(h.events, now=51)
        self.assertEqual(len(v["log"]), 30)
        self.assertEqual(v["log"][-1], "line 39 token=<hidden>")
        self.assertEqual(v["links"]["kiosk"], "http://127.0.0.1:8444/?mode=live#/student")
        self.assertTrue(v["links"]["prof_available"])
        self.assertNotIn("prof", json.dumps(v["links"]).replace("prof_available", ""))

    def test_odd_events_never_break_the_view(self):
        h = Hist()
        h(1, "step", id="nope", state="working")
        h(2, "progress", id="x", done="lots", total=None)
        h(3, "selftest", line="{not json")
        h(4, "count", step="setup", label=None, done=None, total=0)
        h.events.append("not an event")
        v = viewmodel.build(h.events, now=5)
        json.dumps(v)
        self.assertEqual(v["schema"], 1)


class ViewRouteTests(UITestBase):
    def test_view_needs_the_key_and_a_loopback_host(self):
        ui = self.start_ui()
        ui.bus.emit("meta", box="b1", app_version="v1", preview=False)
        events.step("check", "working")
        st, _, body = request(ui, "GET", "/view")
        self.assertEqual(st, 200)
        v = json.loads(body)
        self.assertEqual(set(v) & TOP_KEYS, TOP_KEYS)
        self.assertEqual((v["box"], v["mode"]), ("b1", "live"))
        self.assertEqual(v["started_utc"], ui.started_utc)
        self.assertEqual(v["steps"][0]["state"], "working")
        self.assertEqual(request(ui, "GET", "/view", key=False)[0], 403)
        self.assertEqual(request(ui, "GET", "/view?k=wrong", key=False)[0], 403)
        self.assertEqual(request(ui, "GET", "/view", host="evil.example:%d" % ui.port)[0], 403)
        self.assertEqual(request(ui, "GET", "/view", host="localhost:%d" % ui.port)[0], 200)
        self.assertTrue(ui.bus.page_seen_within(5))       # a polling window keeps the end-of-run linger alive

    def test_view_never_carries_the_key_or_the_professor_token(self):
        ui = self.start_ui()
        tmp = tempfile.mkdtemp()
        tok = os.path.join(tmp, "prof_token")
        with open(tok, "w") as fh:
            fh.write("SECRET-PROF-TOKEN\n")
        events.launch("https://h:8443/", "http://127.0.0.1:8444/", token_file=tok, prof_base="https://h:8443/prof?token=")
        body = request(ui, "GET", "/view")[2].decode()
        self.assertNotIn("SECRET-PROF-TOKEN", body)
        self.assertNotIn(ui.key, body)
        self.assertTrue(json.loads(body)["links"]["prof_available"])


class WindowChoiceTests(unittest.TestCase):
    def test_choice_rules(self):
        with env(DISPLAY=None, WAYLAND_DISPLAY=None, SFSETUP_UI_WINDOW=None):
            self.assertEqual(uiserver.window_choice()[0], "browser")
        with env(DISPLAY=None, WAYLAND_DISPLAY=None, SFSETUP_UI_WINDOW="gtk"):
            self.assertEqual(uiserver.window_choice(), ("browser", "no desktop session"))
        with env(DISPLAY=":0", WAYLAND_DISPLAY=None, SFSETUP_UI_WINDOW=None):
            self.assertEqual(uiserver.window_choice()[0], "gtk")
        with env(DISPLAY=None, WAYLAND_DISPLAY="wayland-0", SFSETUP_UI_WINDOW="browser"):
            self.assertEqual(uiserver.window_choice(), ("browser", "SFSETUP_UI_WINDOW=browser"))
        with env(DISPLAY=":0", SFSETUP_UI_WINDOW="GTK"):
            self.assertEqual(uiserver.window_choice(), ("gtk", "SFSETUP_UI_WINDOW=gtk"))

    def test_a_python_without_gtk_falls_back_with_the_reason(self):
        # the real module run by an interpreter that cannot import gi: exit 3, said in plain words
        tmp = tempfile.mkdtemp()
        fake = os.path.join(tmp, "gi")
        os.makedirs(fake)
        with open(os.path.join(fake, "__init__.py"), "w") as fh:
            fh.write("raise ImportError('no gi here')\n")
        with env(PYTHONPATH=tmp):
            proc, why = uiserver.open_window_gtk("http://127.0.0.1:18401/?k=abc", wait_s=20, python=sys.executable)
        self.assertIsNone(proc)
        self.assertEqual(why, "GTK 3 is not installed on this box")

    def test_missing_python_and_bad_link(self):
        proc, why = uiserver.open_window_gtk("http://127.0.0.1:1/?k=a", python=os.path.join(tempfile.mkdtemp(), "nope"))
        self.assertIsNone(proc)
        self.assertIn("could not start", why)
        proc, why = uiserver.open_window_gtk("ftp://example.com/", wait_s=20, python=sys.executable)
        self.assertIsNone(proc)
        self.assertIn("could not reach setup", why)

    def test_announce_falls_back_to_the_browser_and_says_why(self):
        lines = []
        ui = uiserver.UI(out=lambda line="": lines.append(line))
        calls = []
        orig_gtk, orig_browser, orig_desk = uiserver.open_window_gtk, uiserver.open_browser, uiserver.write_desktop_entry
        uiserver.open_window_gtk = lambda url, **kw: (calls.append(url), (None, "GTK 3 is not installed on this box"))[1]
        uiserver.open_browser = lambda url, **kw: (calls.append(url), True)[1]
        uiserver.write_desktop_entry = lambda *a, **kw: calls.append("desktop")
        try:
            with env(DISPLAY=":0", SFSETUP_UI_WINDOW=None, SFSETUP_UI_NO_OPEN=None):
                ui.port = 18401
                self.assertTrue(ui.announce_and_open())
        finally:
            uiserver.open_window_gtk, uiserver.open_browser = orig_gtk, orig_browser
            uiserver.write_desktop_entry = orig_desk
        self.assertEqual(ui.window, "browser")
        self.assertEqual(ui.window_info, {"kind": "browser", "reason": "GTK 3 is not installed on this box"})
        self.assertEqual(calls[0], "desktop")
        self.assertIn("?k=", calls[1])                    # the window gets the key (in its environment)
        self.assertIn("?t=", calls[2])                    # the browser gets the one-time ticket
        self.assertTrue(any("no app window, the page opened in the browser (GTK 3 is not installed on this box)"
                            in ln for ln in lines), lines)

    def test_forced_browser_never_tries_gtk(self):
        lines = []
        ui = uiserver.UI(preview=True, out=lambda line="": lines.append(line))
        ui.port = 18402
        orig_gtk, orig_browser = uiserver.open_window_gtk, uiserver.open_browser
        uiserver.open_window_gtk = lambda *a, **kw: self.fail("GTK was tried")
        uiserver.open_browser = lambda url, **kw: False
        try:
            with env(DISPLAY=":0", SFSETUP_UI_WINDOW="browser", SFSETUP_UI_NO_OPEN=None):
                self.assertFalse(ui.announce_and_open())
        finally:
            uiserver.open_window_gtk, uiserver.open_browser = orig_gtk, orig_browser
        self.assertTrue(any("No browser could be opened (SFSETUP_UI_WINDOW=browser)" in ln for ln in lines), lines)
        self.assertEqual(ui.window_info, {"kind": "none", "reason": "SFSETUP_UI_WINDOW=browser"})

    def test_desktop_entry(self):
        tmp = tempfile.mkdtemp()
        path = uiserver.write_desktop_entry(home=os.path.join(tmp, "sf"), apps_dir=os.path.join(tmp, "apps"))
        self.assertEqual(os.path.basename(path), "sprintforge-setup.desktop")
        with open(path) as fh:
            text = fh.read()
        for line in ("Name=SprintForge Setup", "NoDisplay=true", "StartupWMClass=sprintforge-setup", "Type=Application"):
            self.assertIn(line + "\n", text)
        if os.path.isfile(uiserver.ICON_SRC):
            self.assertIn("Icon=%s\n" % os.path.join(tmp, "sf", "share", "sprintforge.png"), text)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "sf", "share", "sprintforge.png")))
        blocked = os.path.join(tmp, "file")
        open(blocked, "w").close()
        self.assertIsNone(uiserver.write_desktop_entry(home=blocked, apps_dir=os.path.join(blocked, "x")))


class WindowModuleTests(unittest.TestCase):
    def test_parse_url_accepts_only_a_keyed_loopback_link(self):
        self.assertEqual(uiwindow_gtk.parse_url("http://127.0.0.1:18444/?k=abc"), ("http://127.0.0.1:18444", "abc"))
        for bad in (None, "", "http://127.0.0.1:18444/", "https://127.0.0.1:18444/?k=a", "http://example.com:80/?k=a",
                    "http://127.0.0.1/?k=a"):
            self.assertEqual(uiwindow_gtk.parse_url(bad), (None, None), bad)

    def test_focus_follows_the_page(self):
        def view(states, question=None, final=None):
            return {"steps": [{"id": k, "state": s} for k, s in states], "question": question, "final": final}
        self.assertEqual(uiwindow_gtk.focus_of(view([("check", "done"), ("plan", "working")])), "plan")
        self.assertEqual(uiwindow_gtk.focus_of(view([("check", "done"), ("plan", "done"), ("copy", "working")])), "copy")
        self.assertEqual(uiwindow_gtk.focus_of(view([("check", "done"), ("copy", "working")],
                                                    question={"answered": None})), "plan")
        self.assertEqual(uiwindow_gtk.focus_of(view([("check", "done")], final={"state": "complete"})), "final")
        self.assertEqual(uiwindow_gtk.focus_of(view([("check", "done"), ("plan", "waiting")])), "check")

    def test_no_url_exits_5_without_touching_gtk(self):
        with env(SF_SETUP_UI_URL=None):
            self.assertEqual(uiwindow_gtk.main([]), 5)

    def test_window_files_are_ascii_with_no_long_dashes(self):
        for name in ("uiwindow_gtk.py", "viewmodel.py", "uiserver.py"):
            with open(os.path.join(UBUNTU, "sfsetup", name), "rb") as fh:
                raw = fh.read()
            self.assertTrue(all(b < 128 for b in raw), name)      # every file on the stick is pure ASCII
            text = raw.decode("ascii")
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)


if __name__ == "__main__":
    unittest.main()
