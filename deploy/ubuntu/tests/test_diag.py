"""Tests for the field kit's box half (contract 10f): sfsetup/diag.py, its hooks in flow.py and units.py, the
setup page replay (uipage.render_replay), sfctl collect and stop from a fresh shell, the stick's setup.sh
--collect and the SprintForge-Collect launcher. Stdlib unittest, Linux (the box side); run from deploy/ubuntu:

    python3 -B -m unittest tests.test_diag -v

Nothing here touches a real stick, the network, systemd or a real browser: the stick is a folder, a fake
"firefox" on PATH writes the screenshots (muted by nature: it plays nothing), findmnt's label lookup is
patched in-process (and an explicit stick always comes first in a subprocess), and the only listener is a
test port in 48600-48699.
"""
import argparse
import contextlib
import glob
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
DEV_ROOT = os.path.dirname(os.path.dirname(UBUNTU))
sys.path.insert(0, UBUNTU)
sys.path.insert(0, HERE)

from sfsetup import VERSION as SFSETUP_VERSION  # noqa: E402
from sfsetup import diag, events, rootsteps, uipage, units  # noqa: E402
from sfsetup import install as inst            # noqa: E402
from sfsetup.state import Paths, Report, State  # noqa: E402
from sfsetup.util import Ctx, SetupError        # noqa: E402
import make_fake_stick                         # noqa: E402

LINUX = sys.platform.startswith("linux")
linux_only = unittest.skipUnless(LINUX, "Linux only (the box side)")
FAKE_USER = "sfdiagteam"
KIOSK_TEST_PORT = 48651
LAUNCH, SAVE = "Launch this", "Save logs to USB"      # the stick-root launchers (contract 10g)

FAKE_FIREFOX = r'''#!/bin/sh
# stands in for: firefox --headless ... --screenshot OUT URL (or chromium's --screenshot=OUT): a tiny PNG
out=""
prev=""
for a in "$@"; do
  [ "$prev" = "--screenshot" ] && out="$a"
  case "$a" in --screenshot=*) out="${a#--screenshot=}";; esac
  prev="$a"
done
echo "$*" >> "$FAKE_BROWSER_LOG"
if [ -n "$FAKE_BROWSER_SLEEP" ]; then sleep "$FAKE_BROWSER_SLEEP"; fi
printf '\211PNG\r\n\032\n0000' > "$out"
'''


@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


@contextlib.contextmanager
def env(**values):
    old = {k: os.environ.get(k) for k in values}
    for k, v in values.items():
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


def write(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    if mode is not None:
        os.chmod(path, mode)
    return path


def tree_bytes(root):
    """{relative path: bytes} of every regular file under root."""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
            if os.path.isfile(path) and not os.path.islink(path):
                with open(path, "rb") as fh:
                    out[os.path.relpath(path, root).replace(os.sep, "/")] = fh.read()
    return out


class Listener:
    """A tiny HTTP server on a test port: the "kiosk page" the screenshot step checks for."""

    def __init__(self, port):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"<html><body>kiosk</body></html>"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                return
        self.server = HTTPServer(("127.0.0.1", port), H)
        self.port = self.server.server_address[1]         # port 0: a free one, so parallel runs never collide
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class FieldKitBase(unittest.TestCase):
    """A fake box: HOME, an SF_HOME with logs, state, secrets, student data and feedback, a runtime folder with
    the professor token and the internal secret, a fake stick folder and a fake browser."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfdiag-")
        self.home = os.path.join(self.tmp, "home", FAKE_USER)
        self.sf = os.path.join(self.home, "sprintforge")
        self.run_dir = os.path.join(self.tmp, "run")
        self.stick = os.path.join(self.tmp, "stick")
        self.bin = os.path.join(self.tmp, "bin")
        self.browser_log = os.path.join(self.tmp, "browser.log")
        self.token = "PROFTOK-" + os.urandom(8).hex()
        self.secret = "INTSECRET-" + os.urandom(8).hex()
        self.page_key = "PAGEKEY" + os.urandom(6).hex()
        self.ticket = "TICKET" + os.urandom(6).hex()
        for d in (self.home, self.run_dir, self.bin):
            os.makedirs(d, exist_ok=True)
        os.chmod(self.run_dir, 0o700)
        write(os.path.join(self.run_dir, "sprintforge", "prof-token"), self.token + "\n", 0o600)
        write(os.path.join(self.run_dir, "sprintforge", "internal-secret"), self.secret, 0o600)
        write(os.path.join(self.bin, "firefox"), FAKE_FIREFOX, 0o755)
        write(os.path.join(self.stick, "START-HERE.txt"), "read me\n")
        write(os.path.join(self.stick, "setup.sh"), "#!/bin/sh\n", 0o755)
        self._env = env(HOME=self.home, USER=FAKE_USER, LOGNAME=FAKE_USER, XDG_RUNTIME_DIR=self.run_dir,
                        PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_BROWSER_LOG=self.browser_log,
                        FAKE_BROWSER_SLEEP=None, SF_STICK=None, SF_HOME=None, SF_PROF_TOKEN_FILE=None,
                        SF_INTERNAL_SECRET_FILE=None, SF_KIOSK_PORT=None, SF_DATA_DIR=None, SF_GOVERNOR_JSON=None,
                        SF_PROFILE=None)
        self._env.__enter__()
        self._labels = patched(diag, label_mounts=lambda label: [])      # never the real stick
        self._labels.__enter__()
        self._runtime = patched(diag, runtime_text=lambda *a: "fixture live network/TLS/package metadata")
        self._runtime.__enter__()

    def tearDown(self):
        self._runtime.__exit__(None, None, None)
        self._labels.__exit__(None, None, None)
        self._env.__exit__(None, None, None)
        for root, dirs, _files in os.walk(self.tmp):
            for d in dirs:
                try:
                    os.chmod(os.path.join(root, d), 0o755)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_install(self):
        sf = self.sf
        write(os.path.join(sf, "env"), "SF_PROFILE=laptop8g\nSF_HOME=%s\nSF_DATA_DIR=%s/data\nSF_KIOSK_PORT=%d\n"
              "SF_GATEWAY_URL=http://127.0.0.1:48690\nSF_BACKEND_URL=http://127.0.0.1:48691\n"
              "SF_SOME_API_KEY=supersecretvalue123\nSF_INTERNAL_SECRET_FILE=%s/sprintforge/internal-secret\n"
              % (sf, sf, getattr(self, "kiosk_port", KIOSK_TEST_PORT), self.run_dir))
        write(os.path.join(sf, "state", "version"), "2026.10.13-test\n")
        write(os.path.join(sf, "state", "doctor.json"), json.dumps({
            "utc": "2026-10-15T10:00:00+00:00", "profile": "laptop8g",
            "results": [{"check": "gpu", "result": "PASS", "reason": "fine"},
                        {"check": "edge", "result": "FAIL", "reason": "see https://10.0.0.5:8443/prof?token=%s in %s"
                         % (self.token, sf)}]}))
        lines = ["line %d" % i for i in range(500)]
        lines += ["GET /?k=%s&x=1" % self.page_key, "opened http://127.0.0.1:18400/?t=%s" % self.ticket,
                  "professor https://10.0.0.5:8443/prof?token=%s" % self.token, "data in %s/data" % sf,
                  "running as %s now" % FAKE_USER, "secret was %s" % self.secret, "last line"]
        write(os.path.join(sf, "logs", "sf-gateway.log"), "\n".join(lines) + "\n")
        write(os.path.join(sf, "logs", "ollama-pull.log"), "pulled llama3.2:3b\n")
        write(os.path.join(sf, "tls", "ca.key"), "-----BEGIN PRIVATE KEY-----\nMIIfake\n")
        write(os.path.join(sf, "tls", "ca.crt"), "-----BEGIN CERTIFICATE-----\nfake\n")
        write(os.path.join(sf, "data", "sessions", "s1", "answer.txt"), "STUDENT ANSWER TEXT\n")
        write(os.path.join(sf, "data", "banks", "sample.json"), '{"q": "BANK QUESTION TEXT"}\n')
        write(os.path.join(sf, "home", ".cache", "hf", "x.txt"), "CACHE CONTENT\n")
        fb = os.path.join(sf, "data", "feedback")
        write(os.path.join(fb, "20261015-110000-abc123", "feedback.json"), '{"text": "the button is blue"}\n')
        write(os.path.join(fb, "20261015-110000-abc123", "screenshot.png"), b"\x89PNG\r\n\x1a\nfb")
        write(os.path.join(fb, "20261015-100000-old111", "feedback.json"), '{"text": "older"}\n')
        write(os.path.join(fb, "20261015-100000-old111", diag.MARKER), "{}\n")
        old = os.path.join(sf, "diag", "pending", "box-20261015-090000-setup-failed")
        write(os.path.join(old, "summary.json"), json.dumps({"schema": 1, "kind": "setup-failed"}))
        evs = [{"seq": 1, "t": 0.1, "type": "step", "id": "check", "state": "working"},
               {"seq": 2, "t": 0.2, "type": "log", "line": "  probing gpu ..."},
               {"seq": 3, "t": 0.3, "type": "final", "state": "stopped", "title": "Stopped", "reason": "test"}]
        write(os.path.join(old, "events.jsonl"), "".join(json.dumps(e) + "\n" for e in evs))
        return old


# ------------------------------------------------------------------------------ the scrub
class ScrubTests(unittest.TestCase):
    @linux_only
    def test_home_user_and_query_values(self):
        with env(HOME="/home/sfdiagteam", USER="sfdiagteam", LOGNAME="sfdiagteam"):
            s = diag.Scrubber(["SECRETVALUE123"])
        text = s.text("at /home/sfdiagteam/sprintforge as sfdiagteam: /?k=abc&t=def&x=1 /prof?token=xyz "
                      "SECRETVALUE123 sort=k=keep elapsed t=3")
        self.assertNotIn("/home/sfdiagteam", text)
        self.assertIn("~/sprintforge", text)
        self.assertIn("as $USER:", text)
        for gone in ("abc", "def", "xyz", "SECRETVALUE123"):
            self.assertNotIn(gone, text)
        self.assertIn("/?k=<hidden>&t=<hidden>&x=1", text)
        self.assertIn("token=<hidden>", text)
        self.assertIn("elapsed t=3", text)              # only query values: a plain t= in a log line stays
        self.assertEqual(s.obj({"a": ["/home/sfdiagteam/x?k=1"]}), {"a": ["~/x?k=<hidden>"]})

    def test_secret_looking_env_keys(self):
        for key in ("SF_SOME_API_KEY", "SF_TOKEN", "DB_PASSWORD", "SF_SECRET"):
            self.assertTrue(diag.secret_key(key), key)
        for key in ("SF_INTERNAL_SECRET_FILE", "SF_PROF_TOKEN_FILE", "SF_LAN_IP", "SF_FEEDBACK", "SF_TLS_DIR"):
            self.assertFalse(diag.secret_key(key), key)


# ------------------------------------------------------------------------------ the replay page
class ReplayPageTests(unittest.TestCase):
    def events(self):
        return [{"seq": 1, "t": 0.0, "type": "meta", "box": "testbox", "app_version": "2026.10.13-test"},
                {"seq": 2, "t": 0.5, "type": "step", "id": "check", "state": "done"},
                {"seq": 3, "t": 0.9, "type": "log", "line": "  probing gpu ... </script><script>alert(1)</script>"},
                {"seq": 4, "t": 1.2, "type": "final", "state": "stopped", "title": "Stopped", "reason": "FAIL: test"}]

    def test_replay_embeds_the_events_and_needs_no_server(self):
        page = uipage.render_replay(self.events(), meta={"box": "testbox"}, host="testbox", utc="2026-10-15T10:00:00Z")
        page.encode("ascii")
        self.assertIn("window.__SF_REPLAY__ = {", page)
        self.assertIn("probing gpu", page)
        self.assertIn("FAIL: test", page)
        self.assertIn("2026-10-15T10:00:00Z", page)
        self.assertNotIn("<script>alert(1)", page)                     # nothing in an event can end the script
        self.assertIn("\\u003c/script\\u003e\\u003cscript\\u003ealert(1)", page)
        self.assertIn("Replay of the setup page from ", page)
        self.assertIn("<title>SprintForge Setup (replay)</title>", page)
        self.assertNotIn("__SF_NONCE__", page)
        self.assertNotIn("__SF_KEY__", page)
        self.assertEqual(page.count('nonce="%s"' % uipage.REPLAY_NONCE), 3)     # style, data, page script
        first = page.index("window.__SF_REPLAY__ = {")
        self.assertLess(first, page.index("(function () {"))            # the data is there before the page runs
        data = page[first + len("window.__SF_REPLAY__ = "):page.index(";</script>", first)]
        parsed = json.loads(data)
        self.assertEqual([e["seq"] for e in parsed["events"]], [1, 2, 3, 4])
        self.assertEqual(parsed["host"], "testbox")

    def test_live_page_is_unchanged_by_the_replay(self):
        page = uipage.render("KEY", "NONCE")
        self.assertNotIn("window.__SF_REPLAY__ = ", page)
        self.assertIn("var REPLAY = window.__SF_REPLAY__ || null;", page)
        self.assertIn("if (REPLAY) { replay(); } else { connect(); }", page)
        self.assertIn('var KEY = "KEY"', page)
        replay = uipage.render_replay([], host="b", utc="u")
        css = lambda p: p[p.index("<style"):p.index("</style>")]      # noqa: E731
        self.assertEqual(css(page).replace("NONCE", uipage.REPLAY_NONCE), css(replay))   # the same CSS


# ------------------------------------------------------------------------------ bundles
@linux_only
class BundleTests(FieldKitBase):
    def setUp(self):
        super().setUp()
        self.kiosk = Listener(0)
        self.kiosk_port = self.kiosk.port

    def tearDown(self):
        self.kiosk.stop()
        super().tearDown()

    def test_collect_bundle_contents_scrub_copy_and_markers(self):
        old = self.fake_install()
        with env(SF_STICK=self.stick):
            res = diag.make_bundle("collect", self.sf, reason="by hand", stick=None, search_stick=True)
        self.assertIsNone(res["error"], res)
        bundle, name = res["bundle"], res["name"]
        self.assertEqual(os.path.dirname(bundle), os.path.join(self.sf, "diag", "pending"))
        self.assertTrue(name.endswith("-collect"), name)
        self.assertEqual(res["on_stick"], os.path.join(self.stick, "reports", "diag", name))
        files = set(tree_bytes(bundle))
        for want in ("summary.json", "system.txt", "services.txt", "logs/sf-gateway.log", "logs/ollama-pull.log",
                     "doctor.txt", "events.jsonl", "setup-page.html", "screens/setup-page.png",
                     "screens/kiosk-student.png"):
            self.assertIn(want, files)
        with open(os.path.join(bundle, "summary.json")) as fh:
            summary = json.load(fh)
        self.assertEqual((summary["schema"], summary["kind"], summary["sfsetup"], summary["profile"]),
                         (1, "collect", SFSETUP_VERSION, "laptop8g"))
        self.assertEqual(summary["app_version"], "2026.10.13-test")
        self.assertEqual(summary["events_from"], "bundle box-20261015-090000-setup-failed")
        self.assertEqual(summary["written_to"], "box")
        self.assertIn("summary.json", summary["files"])
        for key in ("reason", "phase", "exit_code", "utc_started", "utc_finished", "host", "skipped"):
            self.assertIn(key, summary)
        with open(os.path.join(bundle, "screens", "setup-page.png"), "rb") as fh:
            self.assertEqual(fh.read(8), diag.PNG_MAGIC)
        with open(self.browser_log) as fh:
            calls = fh.read().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all("--headless" in c and "--screenshot" in c for c in calls), calls)
        self.assertIn("file://", calls[0])
        self.assertIn("http://127.0.0.1:%d/?mode=live#/student" % self.kiosk_port, calls[1])
        self.assertIn("--profile %s" % os.path.join(self.sf, "diag", "browser", "firefox"), calls[0])
        with open(os.path.join(bundle, "logs", "sf-gateway.log")) as fh:
            log = fh.read()
        self.assertNotIn("line 50\n", log)                               # the tail: 400 lines, not 507
        self.assertIn("line 499", log)
        for shown in ("k=<hidden>&x=1", "t=<hidden>", "token=<hidden>", "~/sprintforge/data", "as $USER now",
                      "secret was <hidden>"):
            self.assertIn(shown, log)
        with open(os.path.join(bundle, "services.txt")) as fh:
            services = fh.read()
        self.assertNotIn("SF_SOME_API_KEY=", services)                  # an allowlist: other keys by name only
        self.assertRegex(services, r"not exported \(name only\):.*SF_SOME_API_KEY")
        self.assertIn("SF_PROFILE=laptop8g", services)
        self.assertRegex(services, r"sf-edge kiosk\s+%d  open" % self.kiosk_port)
        with open(os.path.join(bundle, "doctor.txt")) as fh:
            self.assertIn("FAIL  edge", fh.read())
        with open(os.path.join(bundle, "setup-page.html")) as fh:
            page = fh.read()
        self.assertIn("probing gpu", page)
        self.assertIn("From the most recent setup run on this box", page)
        # nothing secret, private or personal anywhere: the bundle on the box and everything on the stick
        forbidden = [self.token, self.secret, self.page_key, self.ticket, self.home, FAKE_USER, "supersecretvalue123",
                     "STUDENT ANSWER TEXT", "BANK QUESTION TEXT", "CACHE CONTENT", "BEGIN PRIVATE KEY", "MIIfake"]
        for root in (bundle, os.path.join(self.stick, "reports")):
            for rel, data in tree_bytes(root).items():
                text = data.decode("latin-1")
                for bad in forbidden:
                    self.assertNotIn(bad, text, "%s in %s" % (bad, rel))
                self.assertFalse(os.path.basename(rel) in ("prof-token", "internal-secret", "env")
                                 or rel.endswith(".key"), rel)
        # the stick: both bundles and the unmarked feedback item; the box keeps everything, marked
        on_stick = os.listdir(os.path.join(self.stick, "reports", "diag"))
        self.assertEqual(sorted(on_stick), sorted([name, os.path.basename(old)]))
        self.assertEqual(os.listdir(os.path.join(self.stick, "reports", "feedback")), ["20261015-110000-abc123"])
        self.assertEqual(sorted(tree_bytes(os.path.join(self.stick, "reports", "feedback", "20261015-110000-abc123"))),
                         ["feedback.json", "screenshot.png"])
        for folder in (bundle, old, os.path.join(self.sf, "data", "feedback", "20261015-110000-abc123")):
            self.assertTrue(os.path.isfile(os.path.join(folder, diag.MARKER)), folder)
        self.assertFalse(any(diag.MARKER in rel for rel in tree_bytes(os.path.join(self.stick, "reports"))))
        self.assertEqual(sorted(os.listdir(os.path.join(self.sf, "diag", "pending"))), sorted([name, os.path.basename(old)]))
        self.assertTrue(os.path.isfile(os.path.join(self.sf, "tls", "ca.key")))       # nothing is deleted
        again = diag.sync_pending(self.sf, stick=self.stick)
        self.assertEqual((again["bundles"], again["feedback"]), ([], []))

    def test_light_bundle_and_one_crash_bundle_a_minute(self):
        self.fake_install()
        res = diag.make_bundle("setup-ok", self.sf, reason="finished", light=True, stick=self.stick, search_stick=False,
                               events_list=[{"seq": 1, "t": 0, "type": "log", "line": "ok"}])
        files = set(tree_bytes(res["bundle"]))
        self.assertFalse(any(f.startswith(("logs/", "screens/")) for f in files), files)
        self.assertIn("setup-page.html", files)
        with open(os.path.join(res["bundle"], "summary.json")) as fh:
            summary = json.load(fh)
        self.assertTrue(summary["light"])
        self.assertEqual(summary["events_from"], "this run")
        self.assertFalse(os.path.exists(self.browser_log))
        first = diag.make_bundle("crash", self.sf, unit="sf-edge.service", exit_code=1, stick=self.stick,
                                 search_stick=False, screens=False)
        self.assertTrue(first["name"].endswith("-crash-sf-edge"), first)
        second = diag.make_bundle("crash", self.sf, unit="sf-edge.service", exit_code=1, stick=self.stick,
                                  search_stick=False, screens=False)
        self.assertIsNone(second["bundle"])
        self.assertIn("less than a minute ago", second["error"])
        with open(os.path.join(first["bundle"], "summary.json")) as fh:
            self.assertEqual(json.load(fh)["unit"], "sf-edge")

    def test_never_raises_and_lists_what_it_left_out(self):
        self.fake_install()

        def boom(*a, **k):
            raise RuntimeError("system facts exploded")
        with patched(diag, system_text=boom):
            res = diag.make_bundle("collect", self.sf, stick=self.stick, search_stick=False, screens=False)
        self.assertIsNone(res["error"])
        with open(os.path.join(res["bundle"], "summary.json")) as fh:
            skipped = {s["what"]: s["why"] for s in json.load(fh)["skipped"]}
        self.assertIn("system facts exploded", skipped["system.txt"])
        self.assertIn("services.txt", tree_bytes(res["bundle"]))
        not_a_dir = write(os.path.join(self.tmp, "a-file"), "x")
        res = diag.make_bundle("collect", not_a_dir, stick=None, search_stick=False)
        self.assertIsNone(res["bundle"])
        self.assertTrue(res["error"])

        def interrupted(*a, **k):
            raise KeyboardInterrupt
        with patched(diag, _make=interrupted):
            self.assertEqual(diag.make_bundle("collect", self.sf)["error"], "KeyboardInterrupt: ")
        self.assertEqual(diag.sync_pending(not_a_dir, stick=self.stick)["bundles"], [])

    def test_time_cap_stops_a_hanging_browser(self):
        self.fake_install()
        processes, waits, limits = [], [], []
        real_popen, real_shot = subprocess.Popen, diag.take_shot

        def track_process(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            processes.append(proc)
            real_wait = proc.wait
            def wait(timeout=None):
                waits.append(timeout)
                return real_wait(timeout=timeout)
            proc.wait = wait
            return proc

        def track_shot(*args):
            limits.append(args[-1])
            with patched(diag.subprocess, Popen=track_process):
                return real_shot(*args)

        # Host probes and installed browser fallbacks are separate behavior.
        # Assert the per-browser timeout and actual process termination, without
        # counting unrelated host queries against a wall-clock CI stopwatch.
        with env(FAKE_BROWSER_SLEEP="30"), patched(
                diag, take_shot=track_shot,
                find_browsers=lambda: [("firefox", os.path.join(self.bin, "firefox"))],
                system_text=lambda *a: "fixture system facts",
                services_text=lambda *a: "fixture services",
                write_logs=lambda *a: None):
            res = diag.make_bundle("collect", self.sf, stick=self.stick, search_stick=False, shot_s=1.5, total_s=20)
        self.assertIsNone(res["error"], res)
        self.assertEqual(limits, [1.5, 1.5])
        self.assertEqual(waits, [1.5, 3, 1.5, 3])
        self.assertEqual([proc.poll() for proc in processes], [-signal.SIGTERM, -signal.SIGTERM])
        with open(os.path.join(res["bundle"], "summary.json")) as fh:
            skipped = {s["what"]: s["why"] for s in json.load(fh)["skipped"]}
        self.assertIn("took longer than 2 s", skipped["screens/setup-page.png"])
        self.assertIn("screens/kiosk-student.png", skipped)

    def test_browser_timeout_escalates_to_sigkill_with_bounded_waits(self):
        waits, signals = [], []
        class ResistantBrowser:
            pid = 12345
            returncode = None
            def wait(self, timeout):
                waits.append(timeout)
                if len(waits) < 3:
                    raise subprocess.TimeoutExpired("fixture browser", timeout)
                self.returncode = -signal.SIGKILL
                return self.returncode
        process = ResistantBrowser()
        with patched(diag.subprocess, Popen=lambda *a, **k: process), \
                patched(diag.os, killpg=lambda pid, sig: signals.append((pid, sig))):
            ok, why = diag.take_shot("firefox", "fixture-browser", "file:///fixture.html",
                                     os.path.join(self.tmp, "no-shot.png"), os.path.join(self.tmp, "profile"), 1.5)
        self.assertFalse(ok)
        self.assertIn("took longer than 2 s", why)
        self.assertEqual(waits, [1.5, 3, 3])
        self.assertEqual(signals, [(12345, signal.SIGTERM), (12345, signal.SIGKILL)])
        self.assertEqual(process.returncode, -signal.SIGKILL)

    def test_no_writable_stick_keeps_the_bundle_on_the_box(self):
        self.fake_install()
        reports = os.path.join(self.stick, "reports")
        os.makedirs(reports)
        os.chmod(reports, 0o555)
        if os.access(reports, os.W_OK):
            self.skipTest("running as root: permissions do not apply")
        res = diag.make_bundle("collect", self.sf, stick=self.stick, search_stick=False, screens=False)
        self.assertIsNone(res["on_stick"])
        self.assertTrue(res["bundle"].startswith(os.path.join(self.sf, "diag", "pending")))
        self.assertEqual(os.listdir(reports), [])
        self.assertFalse(os.path.exists(os.path.join(res["bundle"], diag.MARKER)))

    def test_stick_is_found_by_label_then_the_desktop_folders_only_when_mounted(self):
        """Ubuntu 26.04 (udisks2 2.10) mounts the stick under /run/media/$USER, older releases under /media/$USER
        (VM test 2026-10-15): the label first, then both, each only when it is a mount point."""
        run, old = "/run/media/team-under-test/SPRINTFORGE", "/media/team-under-test/SPRINTFORGE"
        with env(SF_STICK=None, USER="team-under-test"):
            with patched(diag, label_mounts=lambda label: ["/media/x/BYLABEL"] if label == "SPRINTFORGE" else []), \
                    patched(os.path, ismount=lambda p: p in (run, old)):
                self.assertEqual(diag.stick_candidates(), ["/media/x/BYLABEL", run, old])
            with patched(os.path, ismount=lambda p: p == run):
                self.assertEqual(diag.stick_candidates(), [run])
            with patched(os.path, ismount=lambda p: p == old):
                self.assertEqual(diag.stick_candidates(), [old])
            with patched(os.path, ismount=lambda p: False):          # a leftover empty folder is no candidate
                found = diag.stick_candidates()
            self.assertEqual(found, [])
            self.assertNotIn("/mnt/usb", found)
            self.assertIsNone(diag.find_stick(None, search=True))
            self.assertEqual(diag.find_stick(self.stick, search=False), os.path.abspath(self.stick))

    def fake_access_logs(self):
        """A supervisor log for the backend and the edge: mostly request lines, a few lines that matter."""
        backend = ['[15/Oct/2026 12:33:57] INFO - 127.0.0.1 [15/Oct/2026:12:33:57 -0400] "POST /is_speaking HTTP/1.1" '
                   '200 185 "-" "-"'] * 1500
        backend += ['[15/Oct/2026 12:34:01] ERROR - Traceback (most recent call last):',
                    '[15/Oct/2026 12:34:01] ERROR - RuntimeError: CUDA out of memory',
                    '[15/Oct/2026 12:34:02] INFO - 127.0.0.1 [15/Oct/2026:12:34:02 -0400] "POST /human HTTP/1.1" '
                    '500 91 "-" "-"']
        backend += ['[15/Oct/2026 12:34:03] INFO - 127.0.0.1 [15/Oct/2026:12:34:03 -0400] "GET /health HTTP/1.1" '
                    '200 17 "-" "-"'] * 10
        edge = ["2026-10-15 11:52:35,474 sf.edge POST /is_speaking 200 7ms"] * 700
        edge += ["2026-10-15 11:52:36,000 sf.edge edge listening on https://0.0.0.0:8443",
                 "2026-10-15 11:52:37,000 sf.edge POST /__sf/feedback 502 4ms"]
        write(os.path.join(self.sf, "logs", "sf-backend.log"), "\n".join(backend) + "\n")
        write(os.path.join(self.sf, "logs", "sf-edge.log"), "\n".join(edge) + "\n")

    def test_log_tails_drop_access_log_request_lines_and_count_them(self):
        self.fake_install()
        self.fake_access_logs()
        res = diag.make_bundle("collect", self.sf, reason="by hand", stick=self.stick, search_stick=False,
                               screens=False)
        files = tree_bytes(res["bundle"])
        backend = files["logs/sf-backend.log"].decode()
        edge = files["logs/sf-edge.log"].decode()
        for text in (backend, edge):
            self.assertNotIn("POST /is_speaking", text)
            self.assertNotIn("GET /health", text)
        self.assertIn("RuntimeError: CUDA out of memory", backend)
        self.assertIn('"POST /human HTTP/1.1" 500', backend)          # a 5xx request line is an error: it stays
        self.assertIn("edge listening on https://0.0.0.0:8443", edge)
        self.assertIn("sf.edge POST /__sf/feedback 502 4ms", edge)
        self.assertIn("(last 400 lines; 1510 access-log request lines dropped from the last 1513 read)", backend)
        self.assertIn("700 access-log request lines dropped from the last 702 read", edge)
        with open(os.path.join(res["bundle"], "summary.json")) as fh:
            summary = json.load(fh)
        self.assertEqual(summary["access_lines_dropped"]["logs/sf-backend.log"], 1510)
        self.assertEqual(summary["access_lines_dropped"]["logs/sf-edge.log"], 700)
        self.assertEqual(summary["access_lines_dropped"]["logs/sf-gateway.log"], 0)    # nothing dropped, still counted
        # the same quiet log still keeps its newest 400 useful lines
        self.assertLessEqual(len(backend.splitlines()), 402)

    def test_which_lines_are_access_log_request_lines(self):
        keep = ['ERROR - request failed: GET /is_speaking timed out',
                '2026-10-15T11:52:35-0400 box python[1]: Traceback (most recent call last):',
                'sf.edge listening on https://0.0.0.0:8443',
                '127.0.0.1 [x] "POST /human HTTP/1.1" 500 91 "-" "-"',
                '127.0.0.1 [x] "POST /human HTTP/1.1" 503 91 "-" "-"',
                '2026-10-15 11:52:37,000 sf.edge POST /__sf/feedback 502 4ms',
                '2026-10-15 11:52:37,000 sf.edge feedback 20261015-1 saved to box']
        drop = ['[15/Oct/2026 12:33:57] INFO - 127.0.0.1 [15/Oct/2026:12:33:57 -0400] "POST /is_speaking HTTP/1.1" 200 185 "-" "-"',
                'Oct 15 12:33:57 box python[1]: 127.0.0.1 [15/Oct/2026:12:33:57 -0400] "GET /health HTTP/1.1" 404 9 "-" "curl"',
                '2026-10-15T12:33:57-0400 box python[1]: 127.0.0.1 [x] "DELETE /s/1 HTTP/1.0" 204 0 "-" "-"',
                '2026-10-15 11:52:35,474 sf.edge POST /is_speaking 200 7ms',
                '2026-10-15T11:52:35-0400 box python3[2]: 2026-10-15 11:52:35,474 sf.edge GET /__sf/live/status 304 1ms']
        kept, dropped = diag.drop_access_lines(keep + drop)
        self.assertEqual((kept, dropped), (keep, len(drop)))
        tail, n = diag.log_tail(["x%d" % i for i in range(1000)] + drop, 400)
        self.assertEqual((len(tail), n), (400, len(drop)))
        self.assertEqual(tail[-1], "x999")

    def fake_systemctl(self, lines, rc=0):
        log = os.path.join(self.tmp, "systemctl-calls.log")
        write(os.path.join(self.bin, "systemctl"),
              "#!/bin/sh\necho \"$*\" >> %s\nprintf '%%s\\n' %s\nexit %d\n" % (
                  log, " ".join("'%s'" % ln for ln in lines), rc), 0o755)
        return log

    def test_a_systemd_crash_bundle_records_the_failed_units_result(self):
        """OnFailure= starts sf-diag@ with no exit code: collect --crash reads it from systemd (best effort)."""
        self.fake_install()
        log = self.fake_systemctl(["Result=exit-code", "ExecMainStatus=3", "ExecMainCode=1"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = diag.collect_main(argparse.Namespace(sf_home=self.sf, crash="sf-edge.service", to=None,
                                                        reason=None, stick=self.stick))
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(self.result_calls(log),
                         ["--user show -p Result -p ExecMainStatus -p ExecMainCode sf-edge.service"])
        summary = self.crash_summary("sf-edge")
        self.assertEqual(summary["unit_result"], {"Result": "exit-code", "ExecMainStatus": 3, "ExecMainCode": 1})
        self.assertEqual(summary["exit_code"], 3)
        self.assertEqual((summary["kind"], summary["unit"]), ("crash", "sf-edge"))

    @staticmethod
    def result_calls(log):
        """The systemctl calls that ask for a unit's result (services.txt asks other things too)."""
        if not os.path.exists(log):
            return []
        with open(log) as fh:
            return [ln for ln in fh.read().splitlines() if "ExecMainCode" in ln]

    def crash_summary(self, unit):
        found = glob.glob(os.path.join(self.sf, "diag", "pending", "*-crash-%s" % unit, "summary.json"))
        self.assertEqual(len(found), 1, found)
        with open(found[0]) as fh:
            return json.load(fh)

    def test_a_crash_by_signal_keeps_exit_code_null_but_records_the_signal(self):
        self.fake_install()
        self.fake_systemctl(["Result=signal", "ExecMainStatus=11", "ExecMainCode=3"])
        res = diag.make_bundle("crash", self.sf, unit="sf-backend.service", stick=self.stick, search_stick=False,
                               screens=False)
        self.assertIsNone(res["error"], res)
        summary = self.crash_summary("sf-backend")
        self.assertEqual(summary["unit_result"], {"Result": "signal", "ExecMainStatus": 11, "ExecMainCode": 3})
        self.assertIsNone(summary["exit_code"])          # 11 is a signal number, not an exit code

    def test_the_unit_result_is_best_effort_and_never_read_for_the_supervisor(self):
        self.fake_install()
        log = self.fake_systemctl(["Failed to connect to bus"], rc=1)          # no user manager reachable
        res = diag.make_bundle("crash", self.sf, unit="sf-gateway.service", stick=self.stick, search_stick=False,
                               screens=False)
        self.assertIsNone(res["error"], res)
        summary = self.crash_summary("sf-gateway")
        self.assertNotIn("unit_result", summary)
        self.assertIsNone(summary["exit_code"])
        os.unlink(log)
        diag.make_bundle("crash", self.sf, unit="sf-tts.service", exit_code=1, stick=self.stick, search_stick=False,
                         screens=False)                    # the foreground supervisor hands over its own code
        self.assertEqual(self.result_calls(log), [], "systemctl was asked although the exit code was known")
        self.assertEqual(self.crash_summary("sf-tts")["exit_code"], 1)
        before = self.result_calls(log)
        for bad in ("--user", "-x", "sf edge", ""):                  # never an option or a made-up name
            self.assertEqual(diag.unit_result(bad, diag.Clock(5)), {})
        self.assertEqual(self.result_calls(log), before)


# ------------------------------------------------------------------------------ the security review's fixes
class GoneOut(io.StringIO):
    """A stdout whose pipe is closed: every write is a BrokenPipeError (and it has no file descriptor to redirect)."""

    def write(self, text):
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self):
        raise BrokenPipeError(32, "Broken pipe")

    def fileno(self):
        raise io.UnsupportedOperation("fileno")


@linux_only
class HardeningTests(FieldKitBase):
    def pending(self, name, files, base=None):
        folder = os.path.join(base or os.path.join(self.sf, "diag", "pending"), name)
        for rel, data in files.items():
            write(os.path.join(folder, *rel.split("/")), data)
        return folder

    def opts(self, **kw):
        values = dict(sf_home=self.sf, stick=self.stick, reason=None, to=None, crash=None)
        values.update(kw)
        return argparse.Namespace(**values)

    def collect(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = diag.collect_main(self.opts(**kw))
        return rc, out.getvalue()

    # review 5: scrubbing gaps ------------------------------------------------------------------------
    def test_secrets_of_any_length_and_header_and_query_values_are_hidden(self):
        write(os.path.join(self.run_dir, "sprintforge", "prof-token"), "abc\n", 0o600)        # three characters
        with env(SF_X_SECRET="pw1", SF_FLAG_KEY="1"):
            values = diag.read_secrets(self.sf, {"DB_PASS": "zz9", "SF_FEEDBACK": "1"})
        for want in ("abc", "pw1", "zz9", self.secret):
            self.assertIn(want, values)
        self.assertNotIn("1", values)                      # a plain flag is not a secret to hide everywhere
        s = diag.Scrubber(values)
        text = s.text("a abc b pw1 c zz9 d")
        for gone in ("abc", "pw1", "zz9"):
            self.assertNotIn(gone, text)
        text = s.text("Authorization: Bearer q1w2e3\nCookie: sid=77; theme=dark\nset-cookie: x=1\n"
                      'curl -H "Proxy-Authorization: Basic Zm9v" bearer zxcv9 and https://u:hunter@h/p\n'
                      "GET /?token=T1&k=K2&t=T3&key=K4&api_key=K5&secret=S6&password=P7&passwd=P8&auth=A9"
                      "&session=S10&cookie=C11&ok=fine\nSF_API_KEY='two words' x-api-key: K12 body k=K13&n=1\n"
                      "elapsed t=3 sort=k=keep keyboard=us")
        for gone in ("q1w2e3", "sid=77", "dark", "Zm9v", "zxcv9", "hunter", "T1", "K2", "T3", "K4", "K5", "S6", "P7",
                     "P8", "A9", "S10", "C11", "two words", "K12", "K13"):
            self.assertNotIn(gone, text)
        for kept in ("ok=fine", "elapsed t=3", "sort=k=keep", "keyboard=us", "Authorization: <hidden>"):
            self.assertIn(kept, text)

    def test_the_environment_is_exported_from_an_allowlist(self):
        self.fake_install()
        with open(os.path.join(self.sf, "env"), "a", encoding="utf-8") as fh:
            fh.write("SF_X_TOKEN=tokval-77\nMY_AUTH=short\nFOO_COOKIE=cv\nFOO=bar\nSF_LAN_IP=10.1.2.3\n")
        shown, other = diag.env_export(diag.load_env(os.path.join(self.sf, "env")))
        self.assertIn("SF_LAN_IP=10.1.2.3", shown)
        self.assertIn("SF_PROFILE=laptop8g", shown)
        self.assertTrue(all(line.split("=")[0] in diag.ENV_ALLOW for line in shown), shown)
        for name in ("SF_X_TOKEN", "MY_AUTH", "FOO_COOKIE", "FOO", "SF_SOME_API_KEY"):
            self.assertIn(name, other)
        write(os.path.join(self.sf, "logs", "sf-edge.log"), "boot with tokval-77 and short and bar\n")
        res = diag.make_bundle("collect", self.sf, stick=self.stick, search_stick=False, screens=False)
        with open(os.path.join(res["bundle"], "services.txt")) as fh:
            services = fh.read()
        for bad in ("tokval-77", "MY_AUTH=", "FOO_COOKIE=", "FOO=bar", "supersecretvalue123"):
            self.assertNotIn(bad, services)
        self.assertIn("SF_X_TOKEN", services)              # the name is there, the value is not
        for rel, data in tree_bytes(res["bundle"]).items():
            for bad in ("tokval-77", "supersecretvalue123"):
                self.assertNotIn(bad, data.decode("latin-1"), rel)
        with open(os.path.join(res["bundle"], "logs", "sf-edge.log")) as fh:
            log = fh.read()
        self.assertNotIn("tokval-77", log)                 # an env secret is hidden wherever it shows up
        self.assertNotIn("short", log)

    # review 8: JSON is scrubbed decoded, never as text ---------------------------------------------------
    def test_json_is_scrubbed_after_decoding_and_the_history_survives(self):
        self.fake_install()
        quote_trap = 'got token=abc"y and path C:\\tmp "q"'            # a regex over the dump left invalid JSON here
        events = [{"seq": 1, "t": 0.1, "type": "log", "line": quote_trap},
                  {"seq": 2, "t": 0.2, "type": "log", "line": "open /?k=%s&x=1 in %s" % (self.page_key, self.home)},
                  {"seq": 3, "t": 0.3, "type": "meta", "api_key": "VALUE-API-1", self.home + "/x": 1, "n": {"password": "PWVALUE-1"}},
                  {"seq": 4, "t": 0.4, "type": "final", "state": "stopped"}]
        res = diag.make_bundle("setup-failed", self.sf, reason='died: token=abc"y', stick=self.stick,
                               search_stick=False, events_list=events, screens=False, meta={"box": "b", "token": "METATOK-1"},
                               traceback_text='File "x.py", token=TRACETOK-1"\n')
        with open(os.path.join(res["bundle"], "events.jsonl")) as fh:
            back = [json.loads(line) for line in fh]              # every line is still valid JSON
        self.assertEqual([e["seq"] for e in back], [1, 2, 3, 4])
        self.assertEqual(back[0]["line"], 'got token=<hidden>"y and path C:\\tmp "q"')
        self.assertEqual(back[1]["line"], "open /?k=<hidden>&x=1 in ~")
        self.assertEqual(back[2]["api_key"], "<hidden>")
        self.assertEqual(back[2]["n"], {"password": "<hidden>"})
        self.assertIn("~/x", back[2])
        self.assertEqual(back[3]["t"], 0.4)                       # the time under "t" is not a secret
        with open(os.path.join(res["bundle"], "summary.json")) as fh:
            summary = json.load(fh)
        self.assertEqual(summary["reason"], 'died: token=<hidden>"y')
        self.assertNotIn("TRACETOK-1", summary["traceback"])
        with open(os.path.join(res["bundle"], "setup-page.html")) as fh:
            page = fh.read()
        for gone in (self.page_key, "VALUE-API-1", "PWVALUE-1", "METATOK-1", "TRACETOK-1"):
            self.assertNotIn(gone, page)

    # review 6 and 13: an allowlist, and a marker only after everything landed ------------------------------
    def test_only_allowlisted_files_reach_the_stick(self):
        name = "box-20261015-120000-collect"
        folder = self.pending(name, {
            "summary.json": "{}\n", "system.txt": "s", "services.txt": "s", "doctor.txt": "d", "events.jsonl": "{}\n",
            "setup-page.html": "<p>", "selftest.json": "{}", "logs/sf-edge.log": "l", "screens/setup-page.png": b"\x89PNG",
            "selftest/shot.jpg": b"jpg",
            "notes.txt": "stray", "prof-token": "T", "env": "SF_X=1", "logs/ca.key": "k", "logs/deep/x.log": "x",
            "screens/a.txt": "x", "tmp/y.png": b"x", "logs/.hidden.log": "x"})
        os.symlink("/etc/hostname", os.path.join(folder, "logs", "link.log"))
        os.mkfifo(os.path.join(folder, "logs", "pipe.log"))
        item = os.path.join(self.sf, "data", "feedback", "20261015-120000-aaaaaa")
        for rel, data in {"feedback.json": "{}\n", "screenshot.png": b"\x89PNG", "extra.txt": "x", "raw/x.png": b"x"}.items():
            write(os.path.join(item, *rel.split("/")), data)
        res = diag.sync_pending(self.sf, stick=self.stick)
        self.assertEqual(res["bundles"], [name])
        self.assertEqual(res["feedback"], ["20261015-120000-aaaaaa"])
        landed = set(tree_bytes(os.path.join(self.stick, "reports", "diag", name)))
        self.assertEqual(landed, {"summary.json", "system.txt", "services.txt", "doctor.txt", "events.jsonl",
                                  "setup-page.html", "selftest.json", "logs/sf-edge.log", "screens/setup-page.png",
                                  "selftest/shot.jpg"})
        self.assertEqual(set(tree_bytes(os.path.join(self.stick, "reports", "feedback", "20261015-120000-aaaaaa"))),
                         {"feedback.json", "screenshot.png"})
        skipped = "\n".join(res["skipped"])
        for left in ("notes.txt", "prof-token", "logs/ca.key", "logs/deep", "tmp", "extra.txt", "raw",
                     "logs/link.log: not a regular file", "logs/pipe.log: not a regular file"):
            self.assertIn(left, skipped)
        self.assertTrue(os.path.isfile(os.path.join(folder, diag.MARKER)))      # what was left off does not block it

    def test_marker_only_after_every_allowed_file_landed_and_the_rest_retries(self):
        name = "box-20261015-120000-collect"
        folder = self.pending(name, {"summary.json": "{}\n", "system.txt": "sys", "logs/a.log": "a"})
        real = diag._copy_file

        def full_disk(src, dst):
            if dst.endswith("system.txt"):
                raise OSError(28, "No space left on device")
            return real(src, dst)
        with patched(diag, _copy_file=full_disk):
            res = diag.sync_pending(self.sf, stick=self.stick)
        self.assertEqual((res["bundles"], res["failed"]), ([], ["diag/" + name]))
        self.assertIn("No space left", "; ".join(res["problems"]))
        self.assertFalse(os.path.exists(os.path.join(folder, diag.MARKER)))
        again = diag.sync_pending(self.sf, stick=self.stick)                     # the next run tries again
        self.assertEqual((again["bundles"], again["failed"]), ([name], []))
        self.assertTrue(os.path.isfile(os.path.join(folder, diag.MARKER)))
        self.assertEqual(sorted(tree_bytes(os.path.join(self.stick, "reports", "diag", name))),
                         ["logs/a.log", "summary.json", "system.txt"])

    def test_a_folder_that_cannot_be_walked_is_an_error_not_a_complete_copy(self):
        folder = self.pending("box-20261015-120000-collect", {"summary.json": "{}\n", "logs/a.log": "a"})
        os.chmod(os.path.join(folder, "logs"), 0)
        if os.access(os.path.join(folder, "logs"), os.R_OK):
            self.skipTest("running as root: permissions do not apply")
        r = diag.copy_item("diag", folder, os.path.join(self.tmp, "out"))
        self.assertFalse(r["complete"])
        self.assertTrue(any("logs" in e for e in r["errors"]), r["errors"])
        res = diag.sync_pending(self.sf, stick=self.stick)
        self.assertEqual(res["bundles"], [])
        self.assertFalse(os.path.exists(os.path.join(folder, diag.MARKER)))

    # review 14, 15 and the new collect interface ----------------------------------------------------------
    def test_collect_reason_and_exit_codes(self):
        os.makedirs(self.sf)
        rc, text = self.collect(reason="Save To USB!! now ../x")
        self.assertEqual(rc, 0, text)
        landed = glob.glob(os.path.join(self.stick, "reports", "diag", "*-save-to-usb-now-x"))
        self.assertEqual(len(landed), 1, text)
        with open(os.path.join(landed[0], "summary.json")) as fh:
            self.assertEqual(json.load(fh)["reason"], "save-to-usb-now-x")
        self.assertEqual(os.path.basename(landed[0]).count("/"), 0)
        # no stick at all: everything stays on the box
        rc, text = self.collect(stick=None)
        self.assertEqual(rc, 5, text)
        self.assertIn("waits on the box", text)
        # a stick that is there but the copy fails: not a quiet success
        real = diag._copy_file

        def full_disk(src, dst):
            if dst.endswith("system.txt"):
                raise OSError(28, "No space left on device")
            return real(src, dst)
        with patched(diag, _copy_file=full_disk):
            rc, text = self.collect()
        self.assertEqual(rc, 1, text)
        self.assertIn("did not reach the stick", text)
        # --to that cannot be made: failure, with the bundle kept on the box
        blocker = write(os.path.join(self.tmp, "a-file"), "x")
        rc, text = self.collect(to=os.path.join(blocker, "sub"), stick=None)
        self.assertEqual(rc, 1, text)
        self.assertIn("--to", text)
        rc, text = self.collect(to=os.path.join(self.tmp, "elsewhere"))
        self.assertEqual(rc, 0, text)
        self.assertTrue(glob.glob(os.path.join(self.tmp, "elsewhere", "diag", "*-collect")))
        # nothing could be written at all
        rc, text = self.collect(sf_home=blocker, stick=None)
        self.assertEqual(rc, 1, text)

    def test_any_kind_is_accepted_and_names_stay_inside_the_folder(self):
        os.makedirs(self.sf)
        res = diag.make_bundle("selftest-failed", self.sf, reason="selftest said no", stick=self.stick,
                               search_stick=False, screens=False)
        self.assertTrue(res["name"].endswith("-selftest-failed"), res)
        self.assertTrue(res["on_stick"], res)
        with open(os.path.join(res["bundle"], "summary.json")) as fh:
            self.assertEqual(json.load(fh)["kind"], "selftest-failed")
        res = diag.make_bundle("Odd/Kind ../..", self.sf, stick=self.stick, search_stick=False, screens=False)
        self.assertEqual(os.path.dirname(res["bundle"]), os.path.join(self.sf, "diag", "pending"))
        self.assertNotIn("/", res["name"])

    def test_a_closed_pipe_and_ctrl_c_never_escape(self):
        os.makedirs(self.sf)
        with patched(sys, stdout=GoneOut()):
            rc = diag.collect_main(self.opts())                    # every print raises BrokenPipeError
        self.assertEqual(rc, 0)
        self.assertTrue(glob.glob(os.path.join(self.stick, "reports", "diag", "*-collect")))

        def interrupted(*a, **k):
            raise KeyboardInterrupt
        with patched(diag, make_bundle=interrupted), patched(sys, stdout=GoneOut()):
            self.assertEqual(diag.collect_main(self.opts()), 1)
        out = io.StringIO()
        with patched(diag, make_bundle=interrupted), contextlib.redirect_stdout(out):
            self.assertEqual(diag.collect_main(self.opts()), 1)
        self.assertIn("could not finish", out.getvalue())
        self.pending("box-20261015-120000-collect", {"summary.json": "{}\n"})
        with patched(diag, copy_item=interrupted):
            res = diag.sync_pending(self.sf, stick=self.stick)
        self.assertEqual(res["bundles"], [])
        self.assertIn("interrupted", res["problems"])

        def closed(line):
            raise BrokenPipeError(32, "Broken pipe")
        res = diag.sync_pending(self.sf, stick=self.stick, say=closed)       # the copy happened, the message did not
        self.assertEqual(len(res["bundles"]), 1)

    # review 12 and 2: bounded reads, regular files only ----------------------------------------------------
    def test_reads_and_command_output_are_capped_at_2_mb(self):
        big = os.path.join(self.tmp, "big.log")
        with open(big, "wb") as fh:
            for i in range(60000):
                fh.write(b"line %06d " % i + b"x" * 90 + b"\n")           # about 6 MB
        data, cut = diag.read_capped(big)
        self.assertTrue(cut)
        self.assertLessEqual(len(data), diag.MAX_READ)
        self.assertTrue(data.endswith(b"line 059999 " + b"x" * 90 + b"\n"))
        lines = diag.tail_lines(big, 3)
        self.assertEqual(len(lines), 3)
        self.assertIn("line 059999", lines[-1])
        with self.assertRaises(ValueError):
            write(os.path.join(self.tmp, "huge.json"), b" " * (diag.MAX_READ + 10))
            diag.load_json(os.path.join(self.tmp, "huge.json"))
        rc, out = diag.run_cmd([sys.executable, "-c", "import sys; sys.stdout.write('x' * 5000000 + 'END')"],
                               diag.Clock(60), timeout=40)
        self.assertEqual(rc, 0)
        self.assertLess(len(out), diag.MAX_READ + 200)
        self.assertTrue(out.endswith("END"))
        self.assertIn("output cut", out)
        rc, out = diag.run_cmd([sys.executable, "-c", "import time; time.sleep(30)"], diag.Clock(60), timeout=1)
        self.assertEqual(rc, -1)
        self.assertIn("timed out", out)

    def test_links_and_special_files_are_never_read_or_copied(self):
        self.fake_install()
        os.remove(os.path.join(self.sf, "logs", "ollama-pull.log"))
        gateway = os.path.join(self.sf, "logs", "sf-gateway.log")
        os.remove(gateway)
        outside = write(os.path.join(self.tmp, "outside.txt"), "OUTSIDE FILE CONTENT\n")
        os.symlink(outside, gateway)
        os.mkfifo(os.path.join(self.sf, "logs", "pipe.log"))
        for path in (gateway, os.path.join(self.sf, "logs", "pipe.log")):
            self.assertFalse(diag.is_regular(path))
            with self.assertRaises(OSError):
                diag.tail_lines(path)
        res = diag.make_bundle("collect", self.sf, stick=self.stick, search_stick=False, screens=False)
        self.assertIsNone(res["error"], res)
        for rel, data in tree_bytes(res["bundle"]).items():
            self.assertNotIn("OUTSIDE FILE CONTENT", data.decode("latin-1"), rel)
        self.assertFalse(os.path.exists(os.path.join(res["bundle"], "logs", "pipe.log")))

    # the second review: a leftover folder is not the stick ---------------------------------------------------
    def test_a_folder_that_is_not_a_mount_point_is_never_taken_for_the_stick(self):
        os.makedirs(self.sf)
        self.assertFalse(os.path.ismount(self.stick))
        with patched(diag, label_mounts=lambda label: [self.stick]):     # findmnt (or /media/$USER) names a plain folder
            self.assertIsNone(diag.find_stick(None, search=True))
            res = diag.make_bundle("collect", self.sf, screens=False)
            self.assertIsNone(res["on_stick"])
            self.assertTrue(res["bundle"].startswith(os.path.join(self.sf, "diag", "pending")))
            self.assertFalse(os.path.exists(os.path.join(self.stick, "reports")), "nothing lands in the folder")
            self.assertIsNone(res["error"], res)
            rc, text = self.collect(stick=None)
            self.assertEqual(rc, 5, text)
            self.assertFalse(os.path.exists(os.path.join(self.stick, "reports")))
            with patched(os.path, ismount=lambda p: os.path.abspath(p) == self.stick):    # the same folder, mounted
                self.assertEqual(diag.find_stick(None, search=True), self.stick)
                rc, text = self.collect(stick=None)
                self.assertEqual(rc, 0, text)
                self.assertTrue(glob.glob(os.path.join(self.stick, "reports", "diag", "*-collect")))
        with env(SF_STICK=self.stick):                                    # an explicit setting is the user's say
            self.assertEqual(diag.find_stick(None, search=True), self.stick)
        self.assertEqual(diag.find_stick(self.stick, search=False), self.stick)


# ------------------------------------------------------------------------------ the hooks in setup
def no_root_steps(ctx, f, o):
    return {"driver": "skip", "driver_reason": "test", "reboot_needed": False, "pending": [], "notes": []}


def run_flow(argv):
    from sfsetup import flow
    out = io.StringIO()
    real = sys.stdout
    sys.stdout = out
    try:
        rc = flow.main(argv)
    finally:
        sys.stdout = real
        events.uninstall()
    return rc, out.getvalue()


@linux_only
class FlowHookTests(FieldKitBase):
    def setUp(self):
        super().setUp()
        make_fake_stick.build(self.stick, full=True)
        self.sfhome = os.path.join(self.home, "sfhome")
        self._root = patched(rootsteps, can_sudo=lambda: "none", run_root=no_root_steps)
        self._root.__enter__()
        self._uv = env(UV_STUB_LOG=os.path.join(self.tmp, "uv.log"))
        self._uv.__enter__()

    def tearDown(self):
        self._uv.__exit__(None, None, None)
        self._root.__exit__(None, None, None)
        super().tearDown()

    def argv(self, *extra):
        return ["--stick", self.stick, "--sf-home", self.sfhome, "--yes", "--no-network", "--profile", "laptop8g",
                "--no-ui"] + list(extra)

    def bundles(self, root):
        return sorted(glob.glob(os.path.join(root, "*")))

    def test_setup_failed_bundle_keeps_the_exit_code_and_message(self):
        from sfsetup import flow

        def failing_verify(ctx):
            raise SetupError("FAIL: the doctor said no (test)")
        with patched(flow, phase_verify=failing_verify):
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("FAILED: FAIL: the doctor said no (test)", text)
        self.assertIn("Saving a diagnostic bundle", text)
        pending = self.bundles(os.path.join(self.sfhome, "diag", "pending"))
        self.assertEqual(len(pending), 1)
        self.assertTrue(pending[0].endswith("-setup-failed"))
        with open(os.path.join(pending[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual((s["kind"], s["exit_code"], s["phase"], s["app_version"]),
                         ("setup-failed", 1, "verify", "2026.10.13-test"))
        self.assertIn("the doctor said no", s["reason"])
        with open(os.path.join(pending[0], "events.jsonl")) as fh:
            types = {json.loads(line)["type"] for line in fh}
        self.assertTrue({"meta", "plan", "step", "final", "log"} <= types, types)    # recorded with no page
        self.assertTrue(os.path.isfile(os.path.join(pending[0], diag.MARKER)))
        name = os.path.basename(pending[0])
        self.assertIn("Diagnostic bundle on the stick: reports/diag/%s" % name, text)
        self.assertTrue(os.path.isfile(os.path.join(self.stick, "reports", "diag", name, "setup-page.html")))

    def test_clean_run_leaves_a_light_setup_ok_bundle(self):
        from sfsetup import flow
        with patched(flow, phase_verify=lambda ctx: None, phase_launch=lambda ctx, v: None):
            rc, text = run_flow(self.argv("--skip-selftest"))
        self.assertEqual(rc, 0, text[-3000:])
        pending = self.bundles(os.path.join(self.sfhome, "diag", "pending"))
        self.assertEqual([os.path.basename(p).rsplit("-", 2)[-2:] for p in pending], [["setup", "ok"]])
        with open(os.path.join(pending[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual((s["kind"], s["light"], s["exit_code"]), ("setup-ok", True, 0))
        self.assertFalse(os.path.exists(os.path.join(pending[0], "logs")))
        self.assertFalse(os.path.exists(os.path.join(pending[0], "screens")))

    def test_unexpected_error_keeps_its_traceback_in_the_bundle_and_the_person_sees_one_line(self):
        """Item E: main() ends an escaped exception with one FAILED line (exit 1), never a raw traceback; the
        traceback is in the bundle and in the report."""
        from sfsetup import flow

        def broken(ctx):
            raise RuntimeError("boom-in-verify")
        with patched(flow, phase_verify=broken):
            rc, text = run_flow(self.argv())
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("FAILED: RuntimeError: boom-in-verify. Finished steps are kept; run: ", text)
        self.assertIn("/tools/sfsetup resume", text.split("FAILED: RuntimeError: boom-in-verify.")[1])
        self.assertNotIn("Traceback", text)
        pending = self.bundles(os.path.join(self.sfhome, "diag", "pending"))
        with open(os.path.join(pending[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual(s["kind"], "setup-failed")
        self.assertIn("RuntimeError: boom-in-verify", s["reason"])
        self.assertIn("boom-in-verify", s["traceback"])
        run = sorted(n for n in os.listdir(os.path.join(self.stick, "reports")) if n not in ("diag", "feedback"))[-1]
        with open(os.path.join(self.stick, "reports", run, "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "failed")
        with open(os.path.join(self.stick, "reports", run, "steps.jsonl")) as fh:
            self.assertIn("boom-in-verify", fh.read())

    def test_refusal_changes_nothing_on_the_box_and_the_bundle_goes_to_the_stick(self):
        make_fake_stick.add_sparse_item(self.stick, 60 * 10**9)
        rc, text = run_flow(self.argv())
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("REFUSED (nothing was changed)", text)
        self.assertFalse(os.path.exists(self.sfhome))
        on_stick = self.bundles(os.path.join(self.stick, "reports", "diag"))
        self.assertEqual(len(on_stick), 1)
        with open(os.path.join(on_stick[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual((s["kind"], s["written_to"]), ("setup-failed", "stick"))
        with open(os.path.join(on_stick[0], "events.jsonl")) as fh:        # item F: the page's ending says so too
            final = [e for e in map(json.loads, fh) if e["type"] == "final"][0]
        self.assertEqual(final["title"], "Stopped: nothing was changed")
        self.assertEqual(final["exit_code"], 1)

    def test_every_run_first_copies_what_waits_and_a_dry_run_does_not(self):
        waiting = os.path.join(self.sfhome, "diag", "pending", "box-20261015-080000-crash-sf-edge")
        write(os.path.join(waiting, "summary.json"), "{}\n")
        item = os.path.join(self.sfhome, "data", "feedback", "20261015-080000-feed01")
        write(os.path.join(item, "feedback.json"), "{}\n")
        rc, text = run_flow(self.argv("--dry-run"))
        self.assertEqual(rc, 0, text[-2000:])
        self.assertFalse(os.path.exists(os.path.join(self.stick, "reports", "diag")))
        self.assertFalse(os.path.exists(os.path.join(waiting, diag.MARKER)))
        rc, text = run_flow(self.argv("--until", "probe"))
        self.assertEqual(rc, 0, text[-2000:])
        self.assertIn("Copied 1 diagnostic bundle(s) and 1 feedback item(s) to the stick", text)
        self.assertTrue(os.path.isdir(os.path.join(self.stick, "reports", "diag", os.path.basename(waiting))))
        self.assertTrue(os.path.isdir(os.path.join(self.stick, "reports", "feedback", os.path.basename(item))))
        self.assertTrue(os.path.isfile(os.path.join(waiting, diag.MARKER)))
        self.assertTrue(os.path.isfile(os.path.join(item, diag.MARKER)))
        self.assertEqual(self.bundles(os.path.join(self.sfhome, "diag", "pending")), [waiting])   # --until: no bundle

    def test_collect_command_on_a_box_with_nothing_installed(self):
        e = dict(os.environ, PYTHONPATH=UBUNTU, PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([sys.executable, "-m", "sfsetup", "collect", "--stick", self.stick, "--sf-home", self.sfhome],
                             env=e, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Diagnostic bundle:", out.stdout)
        self.assertFalse(os.path.exists(self.sfhome), "nothing installed: the bundle goes straight to the stick")
        on_stick = self.bundles(os.path.join(self.stick, "reports", "diag"))
        self.assertEqual(len(on_stick), 1)
        self.assertTrue(on_stick[0].endswith("-collect"))
        self.assertTrue(os.path.isfile(os.path.join(on_stick[0], "system.txt")))
        os.chmod(os.path.join(self.stick, "reports", "diag"), 0o555)
        os.chmod(os.path.join(self.stick, "reports"), 0o555)
        if os.access(os.path.join(self.stick, "reports"), os.W_OK):
            self.skipTest("running as root: permissions do not apply")
        out = subprocess.run([sys.executable, "-m", "sfsetup", "collect", "--stick", self.stick, "--sf-home", self.sfhome],
                             env=e, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
        self.assertEqual(out.returncode, 5, out.stdout + out.stderr)
        self.assertIn("waits on the box", out.stdout)
        self.assertEqual(len(self.bundles(os.path.join(self.sfhome, "diag", "pending"))), 1)


# ------------------------------------------------------------------------------ the supervisor's crash bundles
@linux_only
class SupervisorCrashTests(FieldKitBase):
    def supervisor(self, command):
        udir = os.path.join(self.sf, "units")
        os.makedirs(udir, exist_ok=True)
        write(os.path.join(udir, "sf-gateway.service"), "[Service]\nExecStart=/bin/sh -c \"%s\"\nRestart=no\n" % command)
        return units.Supervisor(udir, os.path.join(self.sf, "logs"), base_env=dict(os.environ, SF_HOME=self.sf),
                                names=["sf-gateway"], say=lambda *a: None, stick=self.stick)

    def watch_until(self, sup, done, limit=40):
        def stopper():
            deadline = time.monotonic() + limit
            while time.monotonic() < deadline and not done():
                time.sleep(0.2)
            sup.stopping = True
        t = threading.Thread(target=stopper, daemon=True)
        t.start()
        sup.watch()                          # the main thread: it installs signal handlers
        t.join(5)

    def crash_bundles(self):
        return glob.glob(os.path.join(self.sf, "diag", "pending", "*-crash-sf-gateway"))

    def test_a_unit_that_exits_leaves_a_crash_bundle(self):
        sup = self.supervisor("sleep 1; echo dying; exit 3")
        sup.start_all()
        self.watch_until(sup, lambda: any(os.path.isfile(os.path.join(b, diag.MARKER)) for b in self.crash_bundles()))
        found = self.crash_bundles()
        self.assertEqual(len(found), 1)
        with open(os.path.join(found[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual((s["kind"], s["unit"], s["exit_code"]), ("crash", "sf-gateway", 3))
        with open(os.path.join(found[0], "logs", "sf-gateway.log")) as fh:
            self.assertIn("dying", fh.read())
        self.assertTrue(os.path.isdir(os.path.join(self.stick, "reports", "diag", os.path.basename(found[0]))))

    def test_a_requested_stop_is_not_a_crash(self):
        sup = self.supervisor("sleep 30")
        sup.start_all()
        t0 = time.monotonic()
        self.watch_until(sup, lambda: time.monotonic() - t0 > 1.5)
        self.assertEqual(self.crash_bundles(), [])


# ------------------------------------------------------------------------------ unit templates and the env file
class TemplateTests(unittest.TestCase):
    values = {"SF_HOME": "/home/team/sprintforge", "OLLAMA_BIN": "/home/team/sprintforge/ollama/0.40.3/bin/ollama",
              "SFSETUP": "/home/team/sprintforge/tools/sfsetup", "TLS_LEAF_ARGS": "leaf"}

    def test_diag_template_and_on_failure_in_every_service(self):
        with open(os.path.join(UBUNTU, "systemd", "sf-diag@.service"), "r", encoding="ascii") as fh:
            text = units.render(fh.read(), self.values)
        self.assertNotIn("\r", text)
        sec = units.parse_unit(text)
        svc = dict(sec["Service"])
        self.assertEqual(svc["ExecStart"], "/home/team/sprintforge/bin/sfctl collect --crash %i")
        self.assertEqual(svc["Type"], "oneshot")
        # collect's exit 5 (kept on the box, no stick) is the normal case, not a failed unit (systemd run 2026-10-15)
        self.assertEqual(svc.get("SuccessExitStatus"), "5")
        self.assertNotIn("EnvironmentFile", svc)
        self.assertNotIn("Install", sec)
        self.assertNotIn("OnFailure", dict(sec["Unit"]))
        self.assertEqual(units.OPTIONAL_UNIT_FILES, ("sf-diag@.service",))
        for name in units.UNIT_FILES:
            with open(os.path.join(UBUNTU, "systemd", name), "r", encoding="ascii") as fh:
                unit = dict(units.parse_unit(units.render(fh.read(), self.values))["Unit"])
            if name.endswith(".service"):
                self.assertEqual(unit.get("OnFailure"), "sf-diag@%n.service", name)
            else:
                self.assertNotIn("OnFailure", unit, name)

    def test_every_service_restarts_also_after_a_sigterm_from_outside(self):
        """Restart=on-failure treats SIGTERM as a clean stop: a service killed from outside stayed down with no
        bundle (systemd box-profile run 2026-10-15). Restart=always brings it back; sfctl stop is systemctl stop,
        which never restarts, and the foreground supervisor reads the same word."""
        for name in units.UNIT_FILES:
            if not name.endswith(".service"):
                continue
            with open(os.path.join(UBUNTU, "systemd", name), "r", encoding="ascii") as fh:
                svc = dict(units.parse_unit(units.render(fh.read(), self.values))["Service"])
            self.assertEqual(svc["Restart"], "always", name)
            self.assertIn("RestartSec", svc, name)
        with open(os.path.join(DEV_ROOT, "controller", "sfctl.py"), "r", encoding="utf-8") as fh:
            self.assertIn('systemctl("stop", f"{unit}.service")', fh.read())     # a stop is a stop, not a failure

    @linux_only
    def test_install_writes_the_diag_unit_and_the_env_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(os.path.join(tmp, "sf"))
            o = argparse.Namespace(dry_run=False, no_network=True, profile="laptop8g", no_systemd=True, kiosk=False,
                                   skip_upgrades=True, yes=True, resume=False, until=None, no_sudo=True, no_driver=True)
            ctx = Ctx(o, paths, None)
            ctx.state = State(paths.state_file)
            ctx.report = Report(None, paths)
            ctx.say = lambda *a: None
            ctx.facts = {}
            dest = inst.install_units(ctx, os.path.join(UBUNTU, "systemd"), "leaf")
            self.assertTrue(os.path.isfile(os.path.join(dest, "sf-diag@.service")))
            values = dict(inst.env_values(ctx))
            self.assertEqual((values["SF_FEEDBACK"], values["SF_NO_SYSTEMD"]), ("1", "1"))
            ctx.opts.no_systemd = False
            values = dict(inst.env_values(ctx))
            self.assertEqual(values["SF_FEEDBACK"], "1")
            self.assertNotIn("SF_NO_SYSTEMD", values)


# ------------------------------------------------------------------------------ sfctl from a fresh shell
@linux_only
class SfctlFieldKitTests(FieldKitBase):
    def sfctl(self, *args, extra=None, timeout=180):
        e = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
        e.update(SF_HOME=self.sf, PYTHONDONTWRITEBYTECODE="1")
        e.update(extra or {})
        return subprocess.run([sys.executable, os.path.join(DEV_ROOT, "controller", "sfctl.py")] + list(args), env=e,
                              capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)

    def test_stop_and_status_find_the_supervisor_from_a_fresh_shell(self):
        os.makedirs(self.sf, exist_ok=True)
        systemctl_log = os.path.join(self.tmp, "systemctl.log")
        write(os.path.join(self.bin, "systemctl"), "#!/bin/sh\necho \"$*\" >> %s\nexit 0\n" % systemctl_log, 0o755)
        xdg = os.path.join(self.tmp, "fresh-xdg")                 # this shell's runtime dir: no pid file there
        os.makedirs(xdg, mode=0o700)
        fake = subprocess.Popen([sys.executable, "-c", "import signal, sys, time\n"
                                 "signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\ntime.sleep(120)\n",
                                 "sfsetup-test-supervisor"], start_new_session=True)
        try:
            # setup fell back to $SF_HOME/run (its XDG_RUNTIME_DIR was not usable) and wrote no SF_NO_SYSTEMD here
            write(os.path.join(self.sf, "run", "sprintforge", "supervisor.pid"), "%d\n" % fake.pid)
            status = self.sfctl("status", extra={"XDG_RUNTIME_DIR": xdg})
            self.assertIn("running in the foreground (pid %d)" % fake.pid, status.stdout, status.stdout + status.stderr)
            stop = self.sfctl("stop", extra={"XDG_RUNTIME_DIR": xdg})
            self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
            self.assertIn("stopped the foreground supervisor (pid %d" % fake.pid, stop.stdout)
            self.assertEqual(fake.wait(timeout=30), 0)                  # SIGTERM: the supervisor's clean stop
            self.assertFalse(os.path.exists(systemctl_log), "the systemd path was taken")
        finally:
            if fake.poll() is None:
                fake.kill()
                fake.wait()

    def test_collect_runs_sfsetups_collect(self):
        os.makedirs(self.sf, exist_ok=True)
        out = self.sfctl("collect", extra={"SF_STICK": self.stick})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(len(glob.glob(os.path.join(self.stick, "reports", "diag", "*-collect"))), 1)
        to = os.path.join(self.tmp, "elsewhere")
        out = self.sfctl("collect", "--to", to, "--crash", "sf-edge.service")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        crash = glob.glob(os.path.join(to, "diag", "*-crash-sf-edge"))
        self.assertEqual(len(crash), 1)
        box = os.path.join(self.sf, "diag", "pending", os.path.basename(crash[0]))
        self.assertTrue(os.path.isdir(box))
        self.assertFalse(os.path.exists(os.path.join(box, diag.MARKER)), "--to is not the stick: no marker")


# ------------------------------------------------------------------------------ the stick side
class StickTests(unittest.TestCase):
    def read(self, rel, mode="rb"):
        with open(os.path.join(UBUNTU, *rel.split("/")), mode) as fh:
            return fh.read()

    def test_setup_sh_start_here_and_the_launcher_source(self):
        data = self.read("stick/setup.sh")
        self.assertNotIn(b"\r", data)
        text = data.decode("ascii")
        self.assertIn("--collect) collect=1 ;;", text)
        self.assertIn('exec python3 -m sfsetup collect --stick "$HERE" "$@"', text)
        here = self.read("stick/START-HERE.txt").decode("ascii")
        for needle in ("COLLECT DIAGNOSTICS", "setup.sh --collect", "sprintforge collect", "reports/diag",
                       "~/sprintforge/diag/pending"):
            self.assertIn(needle, here)
        # what a person sees: the setup window (not a browser page), a Cancel that is no failure, a second run
        for needle in ("THE SETUP WINDOW", "the SprintForge Setup window", "Setup was cancelled. Nothing was changed",
                       "Setup is already running in another window."):
            self.assertIn(needle, here)
        self.assertNotIn("A setup page opens in the browser", text)
        self.assertIn("The SprintForge Setup window opens", text)
        self.assertIn("exits 7", text)
        src = self.read("stick/launcher/sprintforge-setup.c").decode("ascii")
        self.assertIn("#ifdef SF_COLLECT", src)
        self.assertIn('#define SF_SETUP_ARGS "--collect --from-launcher"', src)
        self.assertIn("-DSF_COLLECT -o", src)
        for blob in (data, self.read("stick/START-HERE.txt"), src.encode()):
            for bad in (b"\xe2\x80\x94", b"\xe2\x80\x93"):
                self.assertNotIn(bad, blob)

    def test_both_launchers_are_built(self):
        setup, collect = self.read("stick/" + LAUNCH), self.read("stick/" + SAVE)
        self.assertEqual((setup[:4], collect[:4]), (b"\x7fELF", b"\x7fELF"))
        self.assertIn(b"--collect --from-launcher", collect)
        self.assertIn(b"SprintForge Collect", collect)
        self.assertNotIn(b"--collect", setup)
        # the built binary has the end lines for a Cancel (4) and a second run (7), not only the source
        for line in (b"Setup was cancelled. Nothing was changed on this box.",
                     b"Setup is already running in another window."):
            self.assertIn(line, setup)
            self.assertNotIn(line, collect)

    @linux_only
    def test_launcher_names_each_exit_code_in_its_closing_line(self):
        """The built "Launch this" with a stub setup.sh that exits with each code (no desktop: it runs in place and
        returns setup's own code). A Cancel is not a failure; a second run only says it is already running."""
        want = {0: "SprintForge is installed, tested and running.",
                1: "Setup stopped (code 1). Setup printed where the report is saved, just above.",
                3: "A restart is needed (the window says why).",       # names the desktop power menu, not sudo
                4: "Setup was cancelled. Nothing was changed on this box.",
                5: "Waiting on the box owner (see the list above).",
                6: "The self-test failed, but SprintForge is installed.",
                7: "Setup is already running in another window."}
        with tempfile.TemporaryDirectory(prefix="sfdiag-launcher-") as tmp:
            stick = os.path.join(tmp, "stick")
            os.makedirs(stick)
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            for name in (LAUNCH, SAVE):
                shutil.copy2(os.path.join(UBUNTU, "stick", name), os.path.join(stick, name))
                os.chmod(os.path.join(stick, name), 0o755)
            e = {k: v for k, v in os.environ.items() if not k.startswith(("SF_", "DISPLAY", "WAYLAND"))}
            e.update(HOME=home)

            def launch(name, code):
                write(os.path.join(stick, "setup.sh"), "#!/bin/sh\necho \"stub got: $*\"\nexit %d\n" % code, 0o755)
                return subprocess.run([os.path.join(stick, name)], env=e, capture_output=True, text=True, timeout=60,
                                      stdin=subprocess.DEVNULL)
            for code, line in want.items():
                done = launch(LAUNCH, code)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                self.assertIn("stub got: --from-launcher", done.stdout)
                self.assertIn(line, done.stdout, done.stdout)
                if code in (4, 7):                       # nothing failed: no "bring it back to Pat's laptop"
                    self.assertNotIn("bring it back", done.stdout)
                    self.assertNotIn("Setup stopped", done.stdout)
            collect = launch(SAVE, 5)
            self.assertEqual(collect.returncode, 5, collect.stdout + collect.stderr)
            self.assertIn("stub got: --collect --from-launcher", collect.stdout)
            self.assertIn("The bundle is saved on the box", collect.stdout)

    @linux_only
    def test_setup_sh_parses(self):
        out = subprocess.run(["bash", "-n", os.path.join(UBUNTU, "stick", "setup.sh")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    @linux_only
    def test_sprintforge_collect_end_to_end_without_a_desktop(self):
        with tempfile.TemporaryDirectory(prefix="sfdiag-launch-") as tmp:
            stick = os.path.join(tmp, "stick")
            os.makedirs(stick)
            for name in (SAVE, "setup.sh", "START-HERE.txt"):
                shutil.copy2(os.path.join(UBUNTU, "stick", name), os.path.join(stick, name))
            os.chmod(os.path.join(stick, SAVE), 0o755)
            shutil.copytree(os.path.join(UBUNTU, "sfsetup"), os.path.join(stick, "setup", "sfsetup"),
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            e = {k: v for k, v in os.environ.items()
                 if not k.startswith(("SF_", "DISPLAY", "WAYLAND", "XDG_RUNTIME", "PYTHONPATH"))}
            e.update(HOME=home, USER=FAKE_USER, LOGNAME=FAKE_USER, SF_HOME=os.path.join(home, "sprintforge"))
            out = subprocess.run([os.path.join(stick, SAVE)], env=e, capture_output=True, text=True,
                                 timeout=240, stdin=subprocess.DEVNULL)
            self.assertIn("SprintForge Collect", out.stdout, out.stdout + out.stderr)
            self.assertIn("Diagnostic bundle:", out.stdout, out.stdout + out.stderr)
            found = glob.glob(os.path.join(stick, "reports", "diag", "*-collect", "summary.json"))
            self.assertEqual(len(found), 1, out.stdout)
            self.assertFalse(os.path.exists(os.path.join(home, "sprintforge")))


if __name__ == "__main__":
    unittest.main()
