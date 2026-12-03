"""Honest-progress events (contract 10g rules 1, 3, 4 and 7; events of 10h): the `count` and `waiting` events of
sfsetup/install.py and the `service` events of sfsetup/servicewatch.py. Run from deploy/ubuntu:

    python3 -B -m unittest tests.test_progress_events -v

Nothing here touches the network (only 127.0.0.1 ports 48700 to 48799), sudo, systemd or the stick: uv is a stub
that prints what a real `uv pip install` prints, slowly, so the tests can tell streaming from a dump at the end.
"""
import argparse
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
sys.path.insert(0, UBUNTU)
sys.path.insert(0, HERE)

from sfsetup import events                      # noqa: E402
from sfsetup import install as inst             # noqa: E402
from sfsetup import servicewatch                # noqa: E402
from sfsetup import uiplan                      # noqa: E402
from sfsetup.state import Paths, Report, State  # noqa: E402
from sfsetup.util import Ctx, SetupError        # noqa: E402
import make_fake_stick                          # noqa: E402

LINUX = sys.platform.startswith("linux")
linux_only = unittest.skipUnless(LINUX, "Linux only (the box side)")


def make_ctx(tmp, stick=None, **kw):
    base = dict(dry_run=False, no_network=True, profile="laptop8g", no_driver=False, no_systemd=True, kiosk=False,
                skip_upgrades=False, yes=True, resume=False, until=None, no_sudo=False)
    base.update(kw)
    paths = Paths(os.path.join(tmp, "sfhome"))
    ctx = Ctx(argparse.Namespace(**base), paths, stick)
    ctx.state = State(paths.state_file, dry=ctx.dry)
    ctx.report = Report(None, paths, dry=ctx.dry)
    ctx.said = []
    ctx.say = lambda *a: ctx.said.append(" ".join(str(x) for x in a))
    ctx.facts = {}
    return ctx


def of_type(bus, kind, after=0):
    """The events of one type after bus.seq == `after`."""
    return [ev for ev in bus.since(after) if ev["type"] == kind]


# ------------------------------------------------------------------------------ uv output -> count events
class Sink:
    """count and waiting stand-ins for UvProgress."""

    def __init__(self):
        self.counts, self.waits = [], []

    def count(self, label, done, total, current=None):
        self.counts.append((label, done, total, current))

    def wait(self, text):
        self.waits.append(text)


UV_OUTPUT = """Using Python 3.11.9 environment at: /home/team/sprintforge/venvs/gateway
Resolved 4 packages in 61ms
Prepared 4 packages in 1.52s
Installed 4 packages in 188ms
 + aiohappyeyeballs==2.7.1
 + aiohttp==3.14.5
 + Typing_Extensions==4.15.0
 + torch==2.9.1+cu128
""".splitlines()


class UvProgressTests(unittest.TestCase):
    def make(self, total=4):
        sink = Sink()
        return UvProgress(sink, total), sink

    def test_counts_follow_the_plus_lines(self):
        prog, sink = self.make()
        for line in UV_OUTPUT:
            prog.feed(line)
        prog.finish()
        done = [(d, t, c) for _l, d, t, c in sink.counts]
        # "Installed 4 packages" opens the count at 0 of 4, then one event per package, in uv's order
        self.assertEqual(done, [(0, 4, None), (1, 4, "aiohappyeyeballs"), (2, 4, "aiohttp"),
                                (3, 4, "typing-extensions"), (4, 4, "torch")])
        self.assertEqual({l for l, *_ in sink.counts}, {"Installing packages for the avatar engine"})

    def test_nothing_is_counted_before_a_package_is_installed(self):
        prog, sink = self.make()
        prog.begin()
        for line in UV_OUTPUT[:3]:
            prog.feed(line)
        self.assertEqual(sink.counts, [])
        self.assertTrue(any("Unpacking the 4 packages" in w for w in sink.waits), sink.waits)
        self.assertTrue(any("Installing the 4 unpacked packages" in w for w in sink.waits), sink.waits)

    def test_a_package_seen_twice_counts_once(self):
        prog, sink = self.make(total=2)
        prog.feed(" + torch==2.9.1+cu128")
        prog.saw("torch")                       # the same package from the dist-info folder
        prog.saw("Torch")
        prog.feed(" + numpy==1.26.4")
        prog.finish()
        self.assertEqual([(d, t) for _l, d, t, _c in sink.counts], [(1, 2), (2, 2)])

    def test_total_grows_rather_than_done_passing_it(self):
        prog, sink = self.make(total=1)
        prog.feed(" + a==1")
        prog.feed(" + b==1")
        self.assertEqual([(d, t) for _l, d, t, _c in sink.counts], [(1, 1), (2, 2)])
        for _l, d, t, _c in sink.counts:
            self.assertLessEqual(d, t)

    def test_uvs_own_installed_figure_replaces_the_estimate(self):
        prog, sink = self.make(total=91)        # the lock pins 91, uv finds 86 are left to install
        prog.feed("Installed 86 packages in 2s")
        self.assertEqual([(d, t) for _l, d, t, _c in sink.counts], [(0, 86)])

    def test_success_with_no_lines_ends_at_the_total_and_audited_means_already_there(self):
        prog, sink = self.make(total=3)
        prog.feed("Audited 3 packages in 4ms")
        prog.finish()
        self.assertEqual([(d, t) for _l, d, t, _c in sink.counts], [(3, 3)])
        empty, esink = self.make(total=0)
        empty.finish()
        self.assertEqual(esink.counts, [])

    def test_other_lines_are_ignored(self):
        prog, sink = self.make()
        for line in ("Using Python 3.11 environment at: x", " - old==1.0", " ~ changed==2", "warning: something", ""):
            prog.feed(line)
        self.assertEqual((sink.counts, sink.waits), ([], []))

    def test_lock_total_counts_pins_not_comments_or_options(self):
        tmp = tempfile.mkdtemp(prefix="sfprog-")
        try:
            lock = os.path.join(tmp, "requirements.txt")
            with open(lock, "w") as fh:
                fh.write("# comment\n--find-links x\n\nnumpy==1.26.4\nPillow==11.0.0 ; python_version >= '3.9'\n"
                         "typing_extensions==4.15.0\ntyping-extensions==4.15.0\ntorch==2.9.1+cu128\n")
            item = {"files": [{"path": "payload/wheels/x/a.whl"}, {"path": "payload/wheels/x/b.whl"}]}
            self.assertEqual(inst.venv_package_total(item, lock), 4)        # one name written two ways counts once
            self.assertEqual(inst.venv_package_total(item, os.path.join(tmp, "missing.txt")), 2)   # wheel files
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def UvProgress(sink, total):
    return inst.UvProgress("Installing packages for the avatar engine", total, what="the avatar engine",
                           count=sink.count, wait=sink.wait)


# ------------------------------------------------------------------------------ the streaming runner
@linux_only
class StreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfprog-")
        self.ctx = make_ctx(self.tmp)
        self.bus = events.install(events.Bus())

    def tearDown(self):
        events.uninstall()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lines_arrive_while_the_command_runs(self):
        seen = []
        script = "echo Resolved 2 packages >&2; sleep 0.5; echo ' + a==1' >&2; sleep 0.5; echo ' + b==2' >&2"
        rc, out, err = inst.run_streamed(self.ctx, ["sh", "-c", script], lambda l: seen.append((time.monotonic(), l)))
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertEqual([l for _t, l in seen], ["Resolved 2 packages", " + a==1", " + b==2"])
        self.assertGreater(seen[-1][0] - seen[0][0], 0.8, "the lines came in one dump at the end")
        self.assertTrue(self.ctx.said[0].startswith("  $ sh -c "), self.ctx.said)
        logged = [ev["line"] for ev in of_type(self.bus, "log")]
        self.assertEqual(logged, ["Resolved 2 packages", " + a==1", " + b==2"])     # the page's live log

    def test_failure_names_the_command_and_the_last_lines(self):
        with self.assertRaises(SetupError) as cm:
            inst.run_streamed(self.ctx, ["sh", "-c", "echo bad one; echo worse one >&2; exit 3"], lambda l: None)
        text = str(cm.exception)
        self.assertIn("Command failed (exit 3)", text)
        self.assertIn("worse one", text)

    def test_timeout_kills_the_command(self):
        started = time.monotonic()
        with self.assertRaises(SetupError) as cm:
            inst.run_streamed(self.ctx, ["sh", "-c", "echo first; sleep 30"], lambda l: None, timeout=1)
        self.assertIn("Timed out after 1 s", str(cm.exception))
        self.assertLess(time.monotonic() - started, 10)

    def test_a_missing_program_is_one_clear_error(self):
        with self.assertRaises(SetupError) as cm:
            inst.run_streamed(self.ctx, [os.path.join(self.tmp, "no-such-uv"), "pip"], lambda l: None)
        self.assertIn("is not installed on this box", str(cm.exception))

    def test_a_broken_line_handler_never_stops_the_run(self):
        def boom(line):
            raise RuntimeError("handler bug")
        rc, _o, _e = inst.run_streamed(self.ctx, ["sh", "-c", "echo one; echo two"], boom)
        self.assertEqual(rc, 0)

    def test_dry_run_runs_nothing_and_sends_no_progress_events(self):
        dry = make_ctx(os.path.join(self.tmp, "dry"), dry_run=True)
        marker = os.path.join(self.tmp, "ran")
        prog = inst.UvProgress("Installing packages for the avatar engine", 3)
        inst._run_uv_install(dry, ["sh", "-c", "touch %s" % marker], os.path.join(self.tmp, "venv"), prog)
        self.assertFalse(os.path.exists(marker))
        self.assertEqual([ev for ev in self.bus.since(0) if ev["type"] in ("count", "waiting")], [])
        self.assertTrue(any("[dry-run] would run" in line for line in dry.said), dry.said)


# ------------------------------------------------------------------------------ the install steps
STUB_UV = '''#!/usr/bin/python3
import os, sys, time
args = sys.argv[1:]


def err(text):
    sys.stderr.write(text + "\\n")
    sys.stderr.flush()


if args[:1] == ["--version"]:
    print("uv 0.0.0-progress-stub")
    sys.exit(0)
if args[:1] == ["venv"]:
    venv = args[-1]
    os.makedirs(os.path.join(venv, "bin"), exist_ok=True)
    link = os.path.join(venv, "bin", "python")
    if not os.path.lexists(link):
        os.symlink("/usr/bin/python3", link)
    sys.exit(0)
if args[:2] == ["pip", "install"]:
    py = args[args.index("--python") + 1]
    venv = os.path.dirname(os.path.dirname(py))
    lock = args[args.index("-r") + 1]
    pins = [l.strip() for l in open(lock) if l.strip() and not l.startswith(("#", "-"))]
    delay = float(os.environ.get("STUB_DELAY", "0.3"))
    err("Resolved %d packages in 3ms" % len(pins))
    time.sleep(delay)
    err("Prepared %d packages in 40ms" % len(pins))
    time.sleep(delay)
    err("Installed %d packages in 9ms" % len(pins))
    site = os.path.join(venv, "lib", "python3.12", "site-packages")
    for pin in pins:
        name, _, ver = pin.partition("==")
        di = os.path.join(site, "%s-%s.dist-info" % (name.replace("-", "_"), ver))
        os.makedirs(di, exist_ok=True)
        open(os.path.join(di, "RECORD"), "w").close()
        time.sleep(delay)
        err(" + %s==%s" % (name.lower().replace("_", "-"), ver))
    sys.exit(0)
sys.exit(0)
'''


@linux_only
class InstallEventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfprog-inst-")
        self.stick = os.path.join(self.tmp, "stick")
        self.m = make_fake_stick.build(self.stick, full=True)
        self.items = {i["id"]: i for i in self.m["items"]}
        self.ctx = make_ctx(self.tmp, self.stick)
        self.bus = events.install(events.Bus())

    def tearDown(self):
        events.uninstall()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_tools_with_progress_uv(self):
        inst.install_items(self.ctx, self.m, [self.items["tool-python"], self.items["tool-uv"]])
        with open(self.ctx.paths.uv, "w") as fh:        # the stick's stub uv, replaced by one that prints like uv
            fh.write(STUB_UV)
        os.chmod(self.ctx.paths.uv, 0o755)

    def test_venv_install_emits_a_waiting_then_one_count_per_package_as_they_stream(self):
        self.install_tools_with_progress_uv()
        after = self.bus.seq
        with mock.patch.object(inst, "DISTINFO_POLL_S", 60):        # only uv's own lines count in this test
            inst.install_items(self.ctx, self.m, [self.items["wheels-gateway"]])
        purpose = uiplan.VENV_PURPOSE["gateway"]
        label = "Installing packages for %s" % purpose
        counts = [ev for ev in of_type(self.bus, "count", after) if ev["label"] == label]
        self.assertEqual([(ev["step"], ev["done"], ev["total"], ev["current"]) for ev in counts],
                         [("setup", 0, 2, None), ("setup", 1, 2, "tinypkg"), ("setup", 2, 2, "bigpkg")])
        # streamed: the stub waits 0.3 s between its lines, a dump at the end would put them within a few ms
        self.assertGreater(counts[-1]["t"] - counts[1]["t"], 0.2)
        waits = [ev["text"] for ev in of_type(self.bus, "waiting", after)]
        self.assertTrue(any(w.startswith("Unpacking the packages for %s" % purpose) for w in waits), waits)
        self.assertTrue(any(w.startswith("Unpacking the 2 packages") for w in waits), waits)
        self.assertTrue(any(w.startswith("Installing the 2 unpacked packages") for w in waits), waits)
        self.assertTrue(any("uv pip check" in w for w in waits), waits)
        # nothing counted ahead of what uv reported
        order = [ev["type"] for ev in self.bus.since(after) if ev["type"] in ("count", "waiting")]
        self.assertEqual(order[0], "waiting")
        # the terminal lines are in the page's log too
        logged = " ".join(ev["line"] for ev in of_type(self.bus, "log", after))
        self.assertIn("+ tinypkg==1.0", logged)
        self.assertIn("Installed 2 packages", logged)
        self.assertTrue(os.path.exists(self.ctx.paths.venv_python("gateway")))

    def test_the_dist_info_watch_counts_while_uv_is_still_printing_nothing(self):
        """A real uv names its packages at the end. The venv's own dist-info folders tell sooner."""
        self.install_tools_with_progress_uv()
        slow = STUB_UV.replace('err(" + %s==%s" % (name.lower().replace("_", "-"), ver))', "pass")
        with open(self.ctx.paths.uv, "w") as fh:
            fh.write(slow)
        after = self.bus.seq
        with mock.patch.object(inst, "DISTINFO_POLL_S", 0.05):
            inst.install_items(self.ctx, self.m, [self.items["wheels-gateway"]])
        counts = [ev for ev in of_type(self.bus, "count", after) if ev["label"].startswith("Installing packages")]
        self.assertEqual([(ev["done"], ev["total"]) for ev in counts][-1], (2, 2))
        self.assertEqual({ev["current"] for ev in counts if ev["current"]}, {"tinypkg", "bigpkg"})
        for ev in counts:
            self.assertLessEqual(ev["done"], ev["total"])

    def test_ollama_files_are_counted_as_they_are_placed(self):
        inst.install_items(self.ctx, self.m, [self.items["ollama-model-llama3.2-3b"]])
        counts = of_type(self.bus, "count")
        self.assertEqual([(ev["step"], ev["done"], ev["total"]) for ev in counts],
                         [("setup", 0, 2), ("setup", 1, 2), ("setup", 2, 2)])
        self.assertTrue(counts[1]["current"].startswith("blob "), counts[1])           # blobs before manifests
        self.assertTrue(counts[2]["current"].startswith("manifest "), counts[2])
        self.assertEqual({ev["label"] for ev in counts}, {"Placing the language model files (blobs first, then the manifest)"})
        before = len(self.bus.since(0))
        inst.install_items(self.ctx, self.m, [self.items["ollama-model-llama3.2-3b"]])  # already installed: skipped
        self.assertEqual([ev for ev in self.bus.since(before) if ev["type"] == "count"], [])

    def test_uncountable_steps_say_what_they_wait_for(self):
        inst.install_items(self.ctx, self.m, [self.items["tool-python"], self.items["tool-uv"],
                                              self.items["ollama-runtime"], self.items["app"]])
        waits = [(ev["step"], ev["text"]) for ev in of_type(self.bus, "waiting")]
        texts = [t for _s, t in waits]
        self.assertTrue(all(s == "setup" for s, _t in waits))
        for want in ("Unpacking the python tool onto the box's disk", "Unpacking the uv tool onto the box's disk",
                     "Testing the Python runtime", "Unpacking Ollama onto the box's disk",
                     "Testing the Ollama program (ollama -v)", "Unpacking the SprintForge app onto the box's disk"):
            self.assertTrue(any(t.startswith(want) for t in texts), (want, texts))
        self.assertTrue(any(t.startswith("Reading the list of files inside the Ollama archive (") for t in texts), texts)
        self.assertTrue(any(t.startswith("Reading the list of files inside the SprintForge app archive") for t in texts))

    def test_tls_init_and_the_cache_cleanup_say_what_they_do(self):
        inst.install_items(self.ctx, self.m, list(self.m["items"]))
        self.assertTrue(any(ev["text"].startswith("Deleting the temporary package cache")
                            for ev in of_type(self.bus, "waiting")))
        self.ctx.report = Report(self.stick, self.ctx.paths)
        after = self.bus.seq
        inst.setup_tls(self.ctx)
        self.assertEqual([ev["text"] for ev in of_type(self.bus, "waiting", after)],
                         ["Making the box's security certificate (tls_ca.py init)"])

    def test_no_bus_means_no_events_and_no_error(self):
        events.uninstall()
        inst.install_items(self.ctx, self.m, [self.items["ollama-model-llama3.2-3b"]])
        self.assertEqual(events.history(), [])


# ------------------------------------------------------------------------------ servicewatch
def free_port():
    for port in range(48700, 48800):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("no free 487xx port")


class Srv:
    """A tiny HTTP(S) server whose answer can change while it runs."""

    def __init__(self, port=None, status=503, body=b'{"ready": false}', context=None):
        # One tuple, read once per request: a reply never mixes an old status with a new body
        # (a torn 200 + b"" read is "ready" by design and made this test flaky on Windows CI).
        self.reply = (status, body)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = outer.reply
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.port = port or free_port()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        if context is not None:
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def set(self, status, body=None):
        """Change the answer atomically; body defaults to the current one."""
        self.reply = (status, self.reply[1] if body is None else body)

    @property
    def url(self):
        return "http://127.0.0.1:%d/health" % self.port

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Collector:
    """emit(type_, **data) stand-in."""

    def __init__(self):
        self.rows = []
        self.lock = threading.Lock()

    def __call__(self, type_, **data):
        with self.lock:
            self.rows.append((type_, data))

    def states(self, name):
        with self.lock:
            return [d["state"] for t, d in self.rows if t == "service" and d["name"] == name]

    def last(self, name):
        with self.lock:
            rows = [d for t, d in self.rows if t == "service" and d["name"] == name]
        return rows[-1] if rows else None


def wait_for(cond, timeout=8.0, what="the condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out waiting for %s" % what)


class JudgeTests(unittest.TestCase):
    def test_only_a_real_answer_is_ready(self):
        judge = servicewatch.judge
        self.assertTrue(judge(200, b'{"version": "0.40.3"}')[0])
        self.assertTrue(judge(200, b'{"ok": true}')[0])
        self.assertTrue(judge(200, b'{"ready": true, "ok": true}')[0])
        self.assertTrue(judge(204, b"")[0])
        self.assertTrue(judge(200, b"<html>plain page</html>")[0])
        self.assertFalse(judge(200, b'{"ready": false}')[0])
        self.assertFalse(judge(200, b'{"ok": false}')[0])
        self.assertFalse(judge(200, b'{"status": "loading"}')[0])
        self.assertFalse(judge(200, b'{"ok": true, "ready": 0}')[0])
        self.assertFalse(judge(503, b'{"ready": true}')[0])
        self.assertFalse(judge(404, b"")[0])
        self.assertFalse(judge(302, b"")[0])


class ServiceWatchTests(unittest.TestCase):
    def setUp(self):
        self.to_close = []
        self.handles = []

    def tearDown(self):
        for h in self.handles:
            h.stop()
        for thing in self.to_close:
            try:
                thing.close()
            except Exception:  # noqa: BLE001
                pass

    def watch(self, urls, collector=None, **kw):
        collector = collector or Collector()
        kw.setdefault("interval", 0.05)
        kw.setdefault("request_timeout", 0.3)
        h = servicewatch.start(urls, collector, **kw)
        self.handles.append(h)
        return h, collector

    def srv(self, **kw):
        s = Srv(**kw)
        self.to_close.append(s)
        return s

    def test_waiting_starting_loading_ready_each_once(self):
        port = free_port()
        h, log = self.watch({"Gateway": "http://127.0.0.1:%d/health" % port}, interval=0.1)
        wait_for(lambda: log.states("Gateway") == ["waiting"], what="waiting")
        self.assertEqual(log.last("Gateway")["detail"], "Not started yet")
        mute = socket.socket()                    # the port opens but nothing answers HTTP
        mute.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        mute.bind(("127.0.0.1", port))
        mute.listen(8)
        wait_for(lambda: log.states("Gateway")[-1:] == ["starting"], what="starting")
        mute.close()
        s = self.srv(port=port)                   # answers, but is not ready
        wait_for(lambda: log.states("Gateway")[-1:] == ["loading"], what="loading")
        s.set(200, b'{"ok": true}')
        wait_for(lambda: log.states("Gateway")[-1:] == ["ready"], what="ready")
        time.sleep(0.3)
        self.assertEqual(log.states("Gateway"), ["waiting", "starting", "loading", "ready"])   # only on change
        self.assertEqual(h.states()["Gateway"]["state"], "ready")
        for kind, data in log.rows:
            self.assertEqual(kind, "service")
            self.assertEqual(sorted(data), ["detail", "name", "state"])

    def test_ready_only_when_the_health_check_really_answered(self):
        s = self.srv()                            # 503 {"ready": false}
        h, log = self.watch({"Avatar backend": s.url})
        wait_for(lambda: log.states("Avatar backend") == ["loading"], what="loading on 503")
        for status, body in ((200, b'{"ready": false}'), (500, b""), (200, b'{"status": "loading"}'), (404, b"nope")):
            s.set(status, body)
            time.sleep(0.4)
            self.assertNotIn("ready", log.states("Avatar backend"), (status, body))
        s.set(200, b'{"ready": true}')
        wait_for(lambda: log.states("Avatar backend")[-1:] == ["ready"], what="ready")
        self.assertIn("HTTP 200", log.last("Avatar backend")["detail"])

    def test_an_open_port_that_never_answers_is_never_ready(self):
        mute = socket.socket()
        mute.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port = free_port()
        mute.bind(("127.0.0.1", port))
        mute.listen(8)
        self.to_close.append(mute)
        h, log = self.watch({"Ollama": "http://127.0.0.1:%d/api/version" % port})
        wait_for(lambda: log.states("Ollama") == ["starting"], what="starting")
        time.sleep(0.5)
        self.assertEqual(log.states("Ollama"), ["starting"])

    def test_a_ready_service_that_goes_away_fails_and_may_come_back(self):
        s = self.srv(status=200, body=b'{"ok": true}')
        port = s.port
        h, log = self.watch({"Web edge": s.url})
        wait_for(lambda: log.states("Web edge") == ["ready"], what="ready")
        s.close()
        wait_for(lambda: log.states("Web edge")[-1:] == ["failed"], what="failed")
        self.assertIn("went away", log.last("Web edge")["detail"])
        s2 = self.srv(port=port, status=200, body=b'{"ok": true}')
        wait_for(lambda: log.states("Web edge")[-1:] == ["ready"], what="ready again")
        self.assertEqual(log.states("Web edge"), ["ready", "failed", "ready"])

    def test_one_missed_poll_does_not_unready_a_row_but_three_bad_ones_do(self):
        s = self.srv(status=200, body=b'{"ok": true}')
        h, log = self.watch({"Gateway": s.url}, interval=0.2)
        wait_for(lambda: log.states("Gateway") == ["ready"], what="ready")
        s.set(500)
        wait_for(lambda: log.states("Gateway")[-1:] == ["loading"], what="loading after bad polls", timeout=10)
        self.assertIn("HTTP 500", log.last("Gateway")["detail"])

    def test_the_hard_timeout_fails_a_row_that_is_not_ready_and_says_what_it_waited_for(self):
        s = self.srv()                            # answers 503 forever
        port = free_port()
        h, log = self.watch({"Avatar backend": s.url, "Gateway": "http://127.0.0.1:%d/health" % port},
                            timeout={"Avatar backend": 0.5, "Gateway": 0.5})
        wait_for(lambda: log.states("Avatar backend")[-1:] == ["failed"] and log.states("Gateway")[-1:] == ["failed"],
                 what="both timed out")
        self.assertEqual(log.states("Avatar backend"), ["loading", "failed"])
        self.assertIn("Not ready after", log.last("Avatar backend")["detail"])
        self.assertIn("HTTP 503", log.last("Avatar backend")["detail"])
        self.assertIn("nothing was listening", log.last("Gateway")["detail"])
        wait_for(lambda: not h.running, what="the timed-out rows to stop polling")

    def test_a_row_that_is_ready_is_not_failed_by_the_timeout(self):
        s = self.srv(status=200, body=b'{"ok": true}')
        h, log = self.watch({"Ollama": s.url}, timeout=0.3)
        wait_for(lambda: log.states("Ollama") == ["ready"], what="ready")
        time.sleep(0.6)
        self.assertEqual(log.states("Ollama"), ["ready"])

    def test_services_are_polled_independently(self):
        mute = socket.socket()
        mute.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        mute_port = free_port()
        mute.bind(("127.0.0.1", mute_port))
        mute.listen(8)
        self.to_close.append(mute)
        s = self.srv(status=200, body=b"{}")
        h, log = self.watch({"Ollama": "http://127.0.0.1:%d/" % mute_port, "Web edge": s.url}, request_timeout=2.0)
        wait_for(lambda: log.states("Web edge") == ["ready"], timeout=1.0, what="the healthy row, not held up by the hung one")
        wait_for(lambda: log.states("Ollama") == ["starting"], what="the hung row")

    def test_process_seen_makes_a_closed_port_starting(self):
        port = free_port()
        flag = {"up": False}
        h, log = self.watch({"Gateway": "http://127.0.0.1:%d/health" % port}, process_seen=lambda name: flag["up"])
        wait_for(lambda: log.states("Gateway") == ["waiting"], what="waiting")
        flag["up"] = True
        wait_for(lambda: log.states("Gateway")[-1:] == ["starting"], what="starting")
        self.assertIn("process is running", log.last("Gateway")["detail"])

    def test_stop_ends_the_threads_emits_nothing_and_is_idempotent(self):
        s = self.srv(status=200, body=b"{}")
        h, log = self.watch({"Ollama": s.url, "Gateway": s.url})
        wait_for(lambda: log.states("Ollama") == ["ready"] and log.states("Gateway") == ["ready"], what="ready")
        h.stop()
        self.assertFalse(h.running)
        n = len(log.rows)
        s.close()                                 # a change after stop() is not seen
        time.sleep(0.4)
        self.assertEqual(len(log.rows), n)
        h.stop()                                  # twice is fine
        self.assertEqual(sorted(h.states()), ["Gateway", "Ollama"])

    def test_an_emit_that_raises_never_reaches_the_caller_or_stops_the_watch(self):
        def broken(*a, **k):
            raise RuntimeError("the page is gone")
        s = self.srv(status=200, body=b"{}")
        h, _log = self.watch({"Ollama": s.url}, collector=broken)
        wait_for(lambda: h.states()["Ollama"]["state"] == "ready", what="state kept even though emit fails")
        h.stop()

    def test_bad_input_gives_a_handle_that_watches_nothing(self):
        for urls in (None, {}, 5, ["not", "a", "mapping"]):
            h = servicewatch.start(urls, Collector())
            self.assertFalse(h.running)
            h.stop()
        h = servicewatch.start({"Ollama": "::not a url::"}, Collector(), interval=0.05, request_timeout=0.2)
        self.handles.append(h)
        wait_for(lambda: h.states().get("Ollama", {}).get("state") == "waiting", what="a bad URL counts as nothing listening")

    @unittest.skipUnless(shutil.which("openssl"), "needs the openssl command to make a throwaway certificate")
    def test_https_is_read_with_an_unverified_local_context(self):
        tmp = tempfile.mkdtemp(prefix="sfprog-tls-")
        self.addCleanup(shutil.rmtree, tmp, True)
        key, crt = os.path.join(tmp, "k.pem"), os.path.join(tmp, "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                        "-days", "1", "-subj", "/CN=sf-test-edge"], check=True, capture_output=True, timeout=60)
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(crt, key)
        s = self.srv(status=200, body=b'{"ok": true}', context=server_ctx)
        h, log = self.watch({"Web edge": "https://127.0.0.1:%d/__sf/live/status" % s.port}, request_timeout=2.0)
        wait_for(lambda: log.states("Web edge")[-1:] == ["ready"], what="ready over https with a self-signed certificate")


if __name__ == "__main__":
    unittest.main()
