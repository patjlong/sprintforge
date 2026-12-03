"""Tests for the setup page (sfsetup/events.py, uiserver.py, uipage.py, uiplan.py, preview.py) and its hooks
in the install flow. Stdlib unittest, Linux (the box side); run from deploy/ubuntu:

    python3 -m unittest discover -s tests -p "test_setup_ui.py" -v

No browser is opened (--ui-no-open / no_open=True), nothing is downloaded, and the page server only ever
binds 127.0.0.1 on a port in 18400-18499.
"""
import argparse
import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
sys.path.insert(0, UBUNTU)
sys.path.insert(0, HERE)

from sfsetup import events, uipage, uiplan, uiserver  # noqa: E402
from sfsetup import install as inst                    # noqa: E402
from sfsetup import manifest as mf                     # noqa: E402
from sfsetup.state import Paths, Report, State         # noqa: E402
from sfsetup.util import Ctx, UserAbort                # noqa: E402
import make_fake_stick                                 # noqa: E402

LINUX = sys.platform.startswith("linux")
linux_only = unittest.skipUnless(LINUX, "Linux only (the box side)")
FORBIDDEN_PORTS = {38100, 38110, 38111, 38120, 11434, 8443}
URL_RE = re.compile(r"http://127\.0\.0\.1:(\d+)/\?k=([A-Za-z0-9_-]+)")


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


def request(ui_or_port, method, path, body=None, headers=None, key=True, host=None):
    """One HTTP request to the page server. Returns (status, headers dict, body bytes)."""
    port = ui_or_port if isinstance(ui_or_port, int) else ui_or_port.port
    if key and not isinstance(ui_or_port, int):
        path += ("&" if "?" in path else "?") + "k=" + ui_or_port.key
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = dict(headers or {})
    if host is not None:
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host)
        for k, v in h.items():
            conn.putheader(k, v)
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
    else:
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=data, headers=h)
    resp = conn.getresponse()
    out = resp.read()
    conn.close()
    return resp.status, dict(resp.getheaders()), out


class SSE:
    """A minimal Server-Sent Events reader over http.client (the page uses EventSource)."""

    def __init__(self, port, key, last_id=None, timeout=30):
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        headers = {"Last-Event-ID": str(last_id)} if last_id is not None else {}
        self.conn.request("GET", "/events?k=" + key, headers=headers)
        self.resp = self.conn.getresponse()
        self.status = self.resp.status
        self.closed = False

    def __iter__(self):
        name, data = "message", []
        while True:
            try:
                raw = self.resp.fp.readline()
            except (OSError, ValueError):
                raw = b""
            if not raw:
                self.closed = True
                return
            line = raw.decode("utf-8").rstrip("\r\n")
            if line == "":
                if data:
                    payload = "\n".join(data)
                    yield name, json.loads(payload) if payload.strip() else {}
                name, data = "message", []
                continue
            if line.startswith(":"):
                continue
            k, _, v = line.partition(":")
            v = v[1:] if v.startswith(" ") else v
            if k == "data":
                data.append(v)
            elif k == "event":
                name = v

    def close(self):
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass


def collect(port, key, until, timeout=60, last_id=None):
    """Read events until until(ev) is true or the stream ends. Returns (events, stream_ended)."""
    sse = SSE(port, key, last_id=last_id, timeout=timeout)
    got = []
    try:
        for name, ev in sse:
            if name == "message":
                got.append(ev)
                if until(ev):
                    return got, False
            elif name == "end":
                return got, True
    finally:
        sse.close()
    return got, True


class UITestBase(unittest.TestCase):
    def setUp(self):
        self.lines = []
        self.ui = None

    def start_ui(self, **kw):
        kw.setdefault("no_open", True)
        kw.setdefault("out", lambda line="": self.lines.append(line))
        self.ui = uiserver.UI(**kw).start()
        self.assertNotIn(self.ui.port, FORBIDDEN_PORTS)
        self.assertTrue(18400 <= self.ui.port < 18500)
        return self.ui

    def tearDown(self):
        if self.ui:
            self.ui.stop()
        events.uninstall()


# ------------------------------------------------------------------------------ the bus
class BusTests(unittest.TestCase):
    def tearDown(self):
        events.uninstall()

    def test_module_api_is_a_no_op_without_a_page(self):
        events.uninstall()
        self.assertIsNone(events.current())
        for call in (lambda: events.log("x"), lambda: events.step("copy", "working"), lambda: events.add_bytes(10),
                     lambda: events.item_begin("a", "A", 10), lambda: events.final("ok", "Finished")):
            self.assertIsNone(call())
        with events.substep("env", "Settings"):
            pass

    def test_history_order_replay_and_scrub(self):
        bus = events.install(events.Bus())
        events.step("check", "working")
        events.log("  Professor: https://10.0.0.5:8443/prof?token=SECRET123   (one-time token)")
        events.activity("visit /prof?token=ABC&x=1")
        evs = bus.since(0)
        self.assertEqual([e["seq"] for e in evs], [1, 2, 3])
        self.assertEqual(bus.since(2), [evs[2]])
        text = json.dumps(evs)
        self.assertNotIn("SECRET123", text)
        self.assertNotIn("ABC", text)
        self.assertIn("token=<hidden>", text)
        self.assertEqual(bus.steps["check"], "working")

    def test_progress_is_throttled_and_ends_at_the_total(self):
        bus = events.install(events.Bus())
        events.item_begin("big", "Big model", 10**6)
        t0 = time.monotonic()
        for _ in range(4000):
            events.add_bytes(100)                     # 400 kB in a tight loop
        elapsed = time.monotonic() - t0
        events.item_end("done")
        prog = [e for e in bus.since(0) if e["type"] == "progress"]
        self.assertLessEqual(len(prog), int(elapsed * 10) + 3, (len(prog), elapsed))
        self.assertEqual(prog[-1]["done"], 10**6)          # the end flushes to the total
        items = [e for e in bus.since(0) if e["type"] == "item"]
        self.assertEqual(items[-1]["state"], "done")

    def test_item_end_is_idempotent_and_kept_wins(self):
        bus = events.install(events.Bus())
        events.item_begin("tool-uv", "Package installer", 50)
        events.item_end("kept", note="already installed")        # what install._skip says
        events.item_end("done", item_id="tool-uv")                 # what install_items says after it
        states = [e.get("state") for e in bus.since(0) if e["type"] == "item" and e.get("state")]
        self.assertEqual(states, ["working", "kept"])

    def test_compaction_keeps_structure_newest_progress_and_last_log_lines(self):
        bus = events.install(events.Bus())
        with patched(events, MAX_EVENTS=500):
            events.step("copy", "working")
            events.item_begin("a", "A", 10**9)
            for i in range(700):
                events.log("line %d" % i)
                bus.items["a"]["last"] = 0.0          # defeat the throttle for this test
                events.add_bytes(1000)
        evs = bus.since(0)
        self.assertLessEqual(len(evs), 500 + 1)
        self.assertTrue(any(e["type"] == "step" for e in evs))          # structure is never dropped
        self.assertTrue(any(e["type"] == "item" for e in evs))
        prog = [e for e in evs if e["type"] == "progress"]
        self.assertLess(len(prog), 250)                                  # older progress is dropped
        self.assertEqual(prog[-1]["done"], 700 * 1000)
        logs = [e["line"] for e in evs if e["type"] == "log"]
        self.assertLess(len(logs), 700)
        self.assertGreaterEqual(len(logs), events.KEEP_LOG_LINES)
        self.assertEqual(logs, ["line %d" % i for i in range(700 - len(logs), 700)])
        self.assertEqual([e["seq"] for e in evs], sorted(e["seq"] for e in evs))

    def test_the_first_answer_wins(self):
        bus = events.Bus()
        self.assertFalse(bus.answer("plan", True, "page"))          # nothing asked yet
        bus.ask("plan", question="Install?")
        self.assertTrue(bus.answer("plan", True, "terminal"))
        self.assertFalse(bus.answer("plan", False, "page"))
        self.assertEqual(bus.get_answer("plan"), {"approve": True, "source": "terminal"})

    def test_a_broken_bus_never_breaks_the_caller(self):
        class Broken(events.Bus):
            def emit(self, *a, **k):
                raise RuntimeError("page exploded")
        events.install(Broken())
        err = io.StringIO()
        with contextlib.redirect_stderr(err), patched(events, _reported=[]):
            events.log("x")
            events.step("copy", "working")
            events.check("gpu", "PASS", "GPU", "", "ok")
            with events.substep("env", "Settings"):
                pass
        self.assertEqual(err.getvalue().count("NOTE: the setup page hit a problem"), 1)


# ------------------------------------------------------------------------------ plain-language helpers
class PlainTextTests(unittest.TestCase):
    def test_doctor_lines(self):
        cases = {
            "PASS  gpu                    NVIDIA RTX PRO 2000, 16303 MiB": ("PASS", "gpu", "NVIDIA RTX PRO 2000, 16303 MiB"),
            "WARN  footprint              over budget: 41.0 GB": ("WARN", "footprint", "over budget: 41.0 GB"),
            "PASS  model llama3.2:latest  answered": ("PASS", "model llama3.2:latest", "answered"),
            "PASS  model qwen3:4b-instruct-2507-q4_K_M answered": ("PASS", "model qwen3:4b-instruct-2507-q4_K_M", "answered"),
            "FAIL  internal secret         no runtime dir": ("FAIL", "internal secret", "no runtime dir"),
            "SKIP  units installed": ("SKIP", "units installed", ""),
        }
        for line, want in cases.items():
            got = uiplan.parse_doctor_line(line)
            self.assertEqual((got["result"], got["name"], got["reason"]), want, line)
        for line in ("0 FAIL, 12 PASS, 1 WARN, 0 SKIP", "      started sprintforge.target: gateway up", ""):
            self.assertIsNone(uiplan.parse_doctor_line(line))
        self.assertEqual(uiplan.check_title("gateway /health")[0], "Voice and speech recognition")
        self.assertEqual(uiplan.check_title("model llama3.2:latest")[0], "Language model answers (llama3.2:latest)")

    def test_friendly_names_and_sources(self):
        def item(iid, kind="model", target="models/x"):
            return {"id": iid, "kind": kind, "target": target}
        self.assertEqual(uiplan.item_name(item("app", "app"))[0], "The SprintForge app")
        self.assertEqual(uiplan.item_name(item("ollama-model-llama3.2-latest", "ollama-model"))[0],
                         "Language model (Llama 3.2)")
        self.assertEqual(uiplan.item_name(item("avatar-prof_duke", "avatar"))[0], "Professor Duke avatar")
        self.assertEqual(uiplan.item_name(item("model-faster-whisper-base-en"))[0], "Speech recognition")
        self.assertEqual(uiplan.item_name(item("model-kokoro-onnx"))[0], "AI voice")
        self.assertEqual(uiplan.item_name(item("model-wav2lip"))[0], "Avatar lip-sync models")
        self.assertEqual(uiplan.item_name(item("tool-python", "tool"))[0], "Python runtime")
        self.assertIn("exam engine", uiplan.item_name(item("wheels-x", "wheelhouse", "venvs/gateway"))[0])
        self.assertEqual(uiplan.source_info("network: https://huggingface.co/x/resolve/abc/model.onnx"),
                         ("internet", "From the internet (Hugging Face)"))
        self.assertEqual(uiplan.source_info("stick + network: ollama pull llama3.2:3b")[0], "mixed")
        self.assertEqual(uiplan.source_info("stick")[0], "stick")

    def test_page_text_is_ascii_with_plain_hyphens_and_offline(self):
        page = uipage.render("KEY", "NONCE")
        page.encode("ascii")
        for bad in (chr(0x2014), chr(0x2013)):
            self.assertNotIn(bad, page)
        html = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S).replace("<!doctype html>", "")
        self.assertNotIn("!", html, "no exclamation-mark hype in the page text")
        script = re.search(r"<script[^>]*>(.*?)</script>", page, re.S).group(1)
        strings = re.findall(r'"([^"\\\n]*)"', script) + re.findall(r"'([^'\\\n]*)'", script)
        self.assertEqual([t for t in strings if "!" in t], [], "no exclamation marks in the page's words")
        for external in ("<script src", 'rel="stylesheet"', "fonts.googleapis", "cdn.", "unpkg", "jsdelivr", "@import"):
            self.assertNotIn(external, page)
        self.assertIn("prefers-reduced-motion", page)
        for color in ("#120e24", "#1d1740", "#251e50", "#3d3470", "#f4f1fc", "#cfc7e8", "#450084", "#a684f0",
                      "#cbb677", "#e3d2a0", "#4ade80", "#fb7f96", "#f5c26b"):
            self.assertIn(color, page)
        self.assertNotRegex(page, r"(linear|radial|conic)-gradient")
        self.assertIn('nonce="NONCE"', page)
        self.assertIn('var KEY = "KEY"', page)

    def test_narrow_windows_get_one_column_and_no_sideways_scroll(self):
        # measured 2026-10-15: at 551 px the two-column grid and the 420 px health minimum scrolled sideways
        page = uipage.render("KEY", "NONCE")
        narrow = page[page.index("@media (max-width: 860px)"):]
        narrow = narrow[:narrow.index("\n}\n")]
        self.assertIn(".grid { grid-template-columns: minmax(0, 1fr); }", narrow)
        self.assertIn(".wrap { padding: 14px 16px 32px; }", narrow)             # a 16 px side gutter
        self.assertIn("minmax(min(420px, 100%), 1fr)", page)                  # health rows never wider than the page
        self.assertIn("minmax(min(400px, 100%), 1fr)", page)                  # nor the copy cards
        self.assertNotRegex(page, r"minmax\((400|420)px")
        self.assertIn("@media (max-width: 860px)", uipage.render_replay([], host="b", utc="u"))   # the replay too


@linux_only
class WantedTests(unittest.TestCase):
    def opts(self, **kw):
        base = dict(command="run", ui=False, no_ui=False, ui_preview=False, from_launcher=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_rule(self):
        class FakeOut(io.StringIO):
            def __init__(self, tty):
                super().__init__()
                self.tty = tty

            def isatty(self):
                return self.tty
        cases = [
            ({"DISPLAY": ":0"}, True, {}, True),
            ({"WAYLAND_DISPLAY": "wayland-0"}, True, {}, True),
            ({}, True, {}, False),                                   # no desktop session
            ({"DISPLAY": ":0"}, False, {}, False),                   # no terminal ...
            ({"DISPLAY": ":0"}, False, {"from_launcher": True}, True),    # ... unless the launcher started it
            ({"DISPLAY": ":0"}, True, {"no_ui": True}, False),
            ({}, False, {"ui": True}, True),
            ({"DISPLAY": ":0"}, True, {"command": "ollama-preload"}, False),
            ({"DISPLAY": ":0"}, True, {"command": "resume"}, True),
        ]
        for envs, tty, kw, want in cases:
            env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
            env.update(envs)
            with patched(os, environ=env), patched(sys, stdout=FakeOut(tty)):
                self.assertEqual(uiserver.wanted(self.opts(**kw)), want, (envs, tty, kw))
                why = uiserver.unwanted_reason(self.opts(**kw))          # the same rule, with the reason install.json keeps
                self.assertEqual(why is None, want, (envs, tty, kw, why))
                self.assertTrue(why is None or isinstance(why, str) and why, (envs, tty, kw))

    def test_reasons_are_plain_words(self):
        class Tty(io.StringIO):
            def isatty(self):
                return False
        clean = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with patched(os, environ=dict(clean)), patched(sys, stdout=Tty()):
            self.assertEqual(uiserver.unwanted_reason(self.opts()), "no desktop session")
            self.assertEqual(uiserver.unwanted_reason(self.opts(no_ui=True)), "--no-ui")
            self.assertEqual(uiserver.unwanted_reason(self.opts(command="ollama-preload")),
                             "this command has no setup window")
        with patched(os, environ=dict(clean, DISPLAY=":0")), patched(sys, stdout=Tty()):
            self.assertEqual(uiserver.unwanted_reason(self.opts()), "no terminal, and not started from Launch this")


@linux_only
class WindowInfoTests(unittest.TestCase):
    """install.json "window": which window opened and why, filled by start_for (contract 10h, VM test 2026-10-15)."""

    def opts(self, **kw):
        base = dict(command="run", ui=False, no_ui=False, ui_preview=False, from_launcher=True, ui_no_open=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def start(self, opts, **env_over):
        info, lines = {}, []
        envs = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "SFSETUP_UI_WINDOW",
                                                                 "SFSETUP_UI_NO_OPEN")}
        envs.update(env_over)
        with patched(os, environ=envs):
            ui = uiserver.start_for(opts, {"box": "b"}, out=lambda line="": lines.append(line), info=info)
        return ui, info, lines

    def test_not_wanted_says_why(self):
        ui, info, _ = self.start(self.opts(no_ui=True), DISPLAY=":0")
        self.assertIsNone(ui)
        self.assertEqual(info, {"kind": "none", "reason": "no setup window: --no-ui"})
        ui, info, _ = self.start(self.opts())
        self.assertIsNone(ui)
        self.assertEqual(info, {"kind": "none", "reason": "no setup window: no desktop session"})

    def test_no_open_gtk_and_the_browser_fallback(self):
        ui, info, _ = self.start(self.opts(ui_no_open=True), DISPLAY=":0")
        try:
            self.assertEqual(info, {"kind": "none", "reason": "not opened (--ui-no-open)"})
        finally:
            ui.stop()
        fake_proc = types.SimpleNamespace(poll=lambda: None)
        with patched(uiserver, open_window_gtk=lambda url, **kw: (fake_proc, None), write_desktop_entry=lambda *a, **k: None):
            ui, info, _ = self.start(self.opts(), DISPLAY=":0")
        try:
            self.assertEqual(info, {"kind": "gtk", "reason": "desktop session found"})
            self.assertEqual(ui.window, "gtk")
        finally:
            ui.window = None                       # the fake process is not a real window to wait for
            ui.stop()
        with patched(uiserver, open_window_gtk=lambda url, **kw: (None, "GTK 3 is not installed on this box"),
                     open_browser=lambda url, **kw: True, write_desktop_entry=lambda *a, **k: None):
            ui, info, _ = self.start(self.opts(), DISPLAY=":0")
        try:
            self.assertEqual(info, {"kind": "browser", "reason": "GTK 3 is not installed on this box"})
        finally:
            ui.stop()
        with patched(uiserver, open_window_gtk=lambda url, **kw: (None, "no system python3 for the app window"),
                     open_browser=lambda url, **kw: False, write_desktop_entry=lambda *a, **k: None):
            ui, info, _ = self.start(self.opts(), DISPLAY=":0")
        try:
            self.assertEqual(info, {"kind": "none", "reason": "no system python3 for the app window"})
        finally:
            ui.stop()


# ------------------------------------------------------------------------------ the server
@linux_only
class ServerTests(UITestBase):
    def test_every_request_without_the_key_is_403(self):
        ui = self.start_ui()
        for method, path in (("GET", "/"), ("GET", "/events"), ("GET", "/state"), ("GET", "/prof"),
                             ("GET", "/favicon.ico"), ("POST", "/answer"), ("POST", "/close"), ("HEAD", "/"),
                             ("PUT", "/answer"), ("DELETE", "/state")):
            status, _h, _b = request(ui, method, path, body={"approve": True} if method == "POST" else None, key=False)
            self.assertEqual(status, 403, (method, path))
            status, _h, _b = request(ui.port, method, path + "?k=wrong-key-entirely",
                                     body={"approve": True} if method == "POST" else None)
            self.assertEqual(status, 403, (method, path, "wrong key"))
        # the right key, but a foreign Host header (DNS rebinding) is refused too
        status, _h, _b = request(ui, "GET", "/state", host="evil.example:%d" % ui.port)
        self.assertEqual(status, 403)
        status, headers, body = request(ui, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"SprintForge Setup", body)
        self.assertIn(ui.key.encode(), body)
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("script-src 'nonce-", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertFalse(ui.bus.close_requested)

    def test_the_browser_ticket_works_once_and_a_second_use_changes_the_key(self):
        ui = self.start_ui()
        ticket, old_key = ui.ticket, ui.key
        status, _h, body = request(ui.port, "GET", "/?t=" + ticket)
        self.assertEqual(status, 200)
        self.assertIn(old_key.encode(), body)              # the page carries the key; the address bar gets it
        self.assertEqual(request(ui, "GET", "/state")[0], 200)
        result = {}
        sse = SSE(ui.port, old_key, timeout=10)            # a page that is open with the old key ...

        def read():
            result["events"] = [ev for name, ev in sse if name == "message"]
        t = threading.Thread(target=read)
        t.start()
        time.sleep(0.3)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(request(ui.port, "GET", "/?t=" + ticket)[0], 403)
        self.assertIn("used twice", err.getvalue())
        self.assertNotEqual(ui.key, old_key)
        self.assertIn(ui.key, err.getvalue())               # the new link goes to this terminal only
        self.assertEqual(request(ui.port, "GET", "/state?k=" + old_key)[0], 403)
        self.assertEqual(request(ui, "GET", "/state")[0], 200)
        events.log("after the change")                     # ... is cut off and sees nothing new
        t.join(15)
        sse.close()
        self.assertFalse(t.is_alive())
        self.assertNotIn("after the change", json.dumps(result.get("events", [])))

    def test_sse_full_replay_live_events_and_resume_from_last_event_id(self):
        ui = self.start_ui()
        for i in range(5):
            events.log("line %d" % i)
        got, ended = collect(ui.port, ui.key, lambda ev: ev["seq"] == 5)
        self.assertEqual([e["seq"] for e in got], [1, 2, 3, 4, 5])          # a late page sees everything
        self.assertFalse(ended)
        result = {}

        def reader():
            result["got"] = collect(ui.port, ui.key, lambda ev: ev["seq"] == 7, last_id=5)[0]
        t = threading.Thread(target=reader)
        t.start()
        time.sleep(0.4)
        events.step("copy", "working")                     # live, after the page connected
        events.final("ok", "Finished")
        t.join(10)
        self.assertEqual([e["seq"] for e in result["got"]], [6, 7])          # Last-Event-ID: only what is new
        self.assertEqual(result["got"][-1]["type"], "final")
        status, _h, body = request(ui, "GET", "/state?since=5")
        state = json.loads(body)
        self.assertEqual([e["seq"] for e in state["events"]], [6, 7])
        self.assertEqual(state["summary"]["final"]["state"], "ok")
        # the end of the run closes the stream with an end event
        done = {}
        t = threading.Thread(target=lambda: done.update(r=collect(ui.port, ui.key, lambda ev: False, last_id=7)))
        t.start()
        time.sleep(0.3)
        ui.bus.close()
        t.join(10)
        self.assertTrue(done["r"][1])

    def test_answer_approve_cancel_and_errors(self):
        ui = self.start_ui()
        status, _h, body = request(ui, "POST", "/answer", body={"approve": True})
        self.assertEqual((status, json.loads(body)["error"]), (409, "no question is waiting"))
        ui.bus.ask("plan", question="Install?")
        self.assertEqual(request(ui, "POST", "/answer", body={"approve": "yes"})[0], 400)
        self.assertEqual(request(ui, "POST", "/answer", body={"approve": True},
                                 headers={"Content-Type": "text/plain"})[0], 415)
        status, _h, body = request(ui, "POST", "/answer", body={"approve": False})
        self.assertEqual((status, json.loads(body)["approve"]), (200, False))
        self.assertEqual(ui.bus.get_answer("plan"), {"approve": False, "source": "page"})
        status, _h, body = request(ui, "POST", "/answer", body={"approve": True})
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["answer"], {"approve": False, "source": "page"})
        # approve on a fresh run
        self.ui.stop()
        ui = self.start_ui()
        ui.bus.ask("plan", question="Install?")
        self.assertEqual(request(ui, "POST", "/answer", body={"approve": True})[0], 200)
        self.assertEqual(ui.bus.get_answer("plan")["approve"], True)
        evs = [e for e in ui.bus.since(0) if e["type"] == "answer"]
        self.assertEqual((evs[0]["approve"], evs[0]["source"]), (True, "page"))

    def test_professor_token_only_on_demand_never_in_the_history_or_the_log(self):
        from sfsetup import flow
        ui = self.start_ui()
        tmp = tempfile.mkdtemp(prefix="sfui-prof-")
        try:
            token_file = os.path.join(tmp, "prof-token")
            token = "TOKEN-%s" % os.urandom(6).hex()
            with open(token_file, "w") as fh:
                fh.write(token + "\n")
            self.assertEqual(request(ui, "GET", "/prof")[0], 404)          # not before the launch
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                flow.print_urls("10.0.0.7", token)                          # what the foreground launch prints
            self.assertNotIn(token, out.getvalue())                         # review 2026-11-09: not even the terminal
            paths = Paths(os.path.join(tmp, "sf"))
            ctx = Ctx(argparse.Namespace(dry_run=False, no_network=True), paths, None)
            flow.launch_event(ctx, "10.0.0.7", token_file, foreground=True)
            events.log("sfctl printed https://10.0.0.7:8443/prof?token=%s" % token)     # even if it reached the log
            status, _h, body = request(ui, "GET", "/prof")
            self.assertEqual(status, 200)
            # the box's own kiosk listener: the edge refuses /prof?token= over the network (review 2026-11-09)
            self.assertEqual(json.loads(body)["url"],
                             "http://127.0.0.1:%d/prof?token=%s" % (flow.current_ports(ctx)["SF_KIOSK_PORT"], token))
            history = json.dumps(ui.bus.since(0))
            self.assertNotIn(token, history)
            self.assertIn("token=<hidden>", history)
            got, _ended = collect(ui.port, ui.key, lambda ev: ev["seq"] == ui.bus.seq)
            self.assertNotIn(token, json.dumps(got))
            self.assertNotIn(token, request(ui, "GET", "/state")[2].decode())
            launch = [e for e in got if e["type"] == "launch"][0]
            self.assertEqual(launch["student_url"], "https://10.0.0.7:8443/?mode=live#/student")
            self.assertTrue(launch["prof_available"])
            # and the report on the stick never carries it either
            rep = Report(tmp, paths)
            rep.event("command", cmd="https://10.0.0.7:8443/prof?token=%s" % token)
            rep.finish("ok")
            for name in os.listdir(rep.dir):
                with open(os.path.join(rep.dir, name)) as fh:
                    self.assertNotIn(token, fh.read(), name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------------------ the terminal-or-page race
@linux_only
class RaceTests(UITestBase):
    def setUp(self):
        super().setUp()
        import pty
        self.master, slave = pty.openpty()
        self.stdin = os.fdopen(slave, "r")
        self.stdout = io.StringIO()

    def tearDown(self):
        super().tearDown()
        self.stdin.close()
        os.close(self.master)

    def ask_in_thread(self, ui, **kw):
        result = {}

        def run():
            with contextlib.redirect_stdout(self.stdout):
                try:
                    result["value"] = ui.ask_yes_no("  Proceed? [y/N] ", **kw)
                except UserAbort as exc:
                    result["abort"] = str(exc)
        t = threading.Thread(target=run)
        t.start()
        deadline = time.time() + 5
        while ui.bus.asking != "plan" and time.time() < deadline:
            time.sleep(0.02)
        return t, result

    def test_page_first_and_the_terminal_shows_it(self):
        ui = self.start_ui(stdin=self.stdin)
        t, result = self.ask_in_thread(ui)
        time.sleep(0.3)
        self.assertEqual(request(ui, "POST", "/answer", body={"approve": True})[0], 200)
        t.join(5)
        self.assertEqual(result.get("value"), True)
        self.assertIn("Proceed? [y/N]", self.stdout.getvalue())
        self.assertIn("  Answered on the setup page: Install", self.lines)
        self.assertIn("  Answer here, or click Install or Cancel on the setup page.", self.lines)

    def test_terminal_first_and_the_page_shows_it(self):
        ui = self.start_ui(stdin=self.stdin)
        t, result = self.ask_in_thread(ui)
        time.sleep(0.3)
        os.write(self.master, b"y\n")
        t.join(5)
        self.assertEqual(result.get("value"), True)
        self.assertEqual(ui.bus.get_answer("plan"), {"approve": True, "source": "terminal"})
        status, _h, body = request(ui, "POST", "/answer", body={"approve": False})     # too late
        self.assertEqual(status, 409)
        got, _ended = collect(ui.port, ui.key, lambda ev: ev["type"] == "answer")
        self.assertEqual((got[-1]["approve"], got[-1]["source"]), (True, "terminal"))

    def test_terminal_no_and_enter_alone_cancel(self):
        for typed in (b"n\n", b"\n"):
            ui = self.start_ui(stdin=self.stdin)
            t, result = self.ask_in_thread(ui)
            time.sleep(0.2)
            os.write(self.master, typed)
            t.join(5)
            self.assertEqual(result.get("value"), False, typed)
            ui.stop()
            self.ui = None

    def test_no_terminal_waits_for_the_page_then_gives_up_like_before(self):
        ui = self.start_ui(stdin=io.StringIO())          # not a terminal
        with patched(uiserver, NO_PAGE_S=0.6):
            t, result = self.ask_in_thread(ui)
            t.join(10)
        self.assertIn("No terminal to answer the plan", result.get("abort", ""))
        ui.stop()
        ui = self.ui = self.start_ui(stdin=io.StringIO())
        t, result = self.ask_in_thread(ui)
        self.assertEqual(request(ui, "POST", "/answer", body={"approve": True})[0], 200)
        t.join(5)
        self.assertEqual(result.get("value"), True)

    def test_preview_auto_continue(self):
        ui = self.start_ui(stdin=io.StringIO())
        t, result = self.ask_in_thread(ui, auto_after=0.4)
        t.join(5)
        self.assertEqual(result.get("value"), True)
        self.assertEqual(ui.bus.get_answer("plan")["source"], "auto")


# ------------------------------------------------------------------------------ hooks in the install flow
def opts(**kw):
    base = dict(dry_run=False, no_network=True, profile="laptop8g", no_driver=True, no_systemd=True, kiosk=False,
                skip_upgrades=False, yes=True, resume=False, until=None, no_sudo=True)
    base.update(kw)
    return argparse.Namespace(**base)


@linux_only
class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfui-hooks-")
        self.stick = os.path.join(self.tmp, "stick")
        self.m = make_fake_stick.build(self.stick, full=True)
        self.bus = events.install(events.Bus())

    def tearDown(self):
        events.uninstall()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_say_goes_to_the_page_log(self):
        paths = Paths(os.path.join(self.tmp, "sf"))
        ctx = Ctx(opts(), paths, None)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ctx.say("  probing gpu ...")
            ctx.header("PLAN")
        self.assertIn("  probing gpu ...", out.getvalue())
        logs = [e["line"] for e in self.bus.since(0) if e["type"] == "log"]
        self.assertEqual(logs, ["  probing gpu ...", "", "== PLAN"])

    def test_items_report_real_bytes_and_the_setup_substeps(self):
        paths = Paths(os.path.join(self.tmp, "sf"))
        ctx = Ctx(opts(), paths, self.stick)
        ctx.state = State(paths.state_file)
        ctx.report = Report(None, paths)
        ctx.facts = {}
        old = os.environ.get("UV_STUB_LOG")
        os.environ["UV_STUB_LOG"] = os.path.join(self.tmp, "uv.log")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                inst.install_items(ctx, self.m, list(self.m["items"]))
        finally:
            if old is None:
                os.environ.pop("UV_STUB_LOG", None)
            else:
                os.environ["UV_STUB_LOG"] = old
        evs = self.bus.since(0)
        for it in self.m["items"]:
            mine = [e for e in evs if e.get("id") == it["id"] and e["type"] in ("item", "progress")]
            states = [e["state"] for e in mine if e["type"] == "item" and e.get("state")]
            self.assertEqual(states, ["working", "done"], it["id"])
            prog = [e for e in mine if e["type"] == "progress"]
            self.assertTrue(prog, it["id"])
            self.assertEqual(prog[-1]["done"], mf.item_bytes(it), it["id"])
            self.assertEqual(prog[-1]["total"], mf.item_bytes(it), it["id"])
        names = {e["id"]: e["name"] for e in evs if e["type"] == "item" and e.get("name")}
        self.assertEqual(names["app"], "The SprintForge app")
        self.assertEqual(names["avatar-prof_duke"], "Professor Duke avatar")
        subs = {}
        for e in evs:
            if e["type"] == "sub":
                subs.setdefault(e["id"], []).append(e["state"])
        self.assertEqual(subs.get("venv:venvs/gateway"), ["working", "done"])
        self.assertEqual(subs.get("ollama"), ["working", "done"])
        self.assertEqual(subs.get("app"), ["working", "done"])
        notes = {e.get("note") for e in evs if e["type"] == "item"}
        self.assertTrue({"checking on the stick", "copying and checking", "unpacking", "installing the packages"} <= notes,
                        notes)
        self.assertEqual(self.bus.steps["copy"], "working")       # promoted by the first item; flow ends it

    def test_doctor_rows_from_tee_run(self):
        from sfsetup import flow
        script = os.path.join(self.tmp, "doctor.sh")
        with open(script, "w") as fh:
            fh.write("#!/bin/sh\necho 'PASS  gpu                    NVIDIA RTX PRO 2000'\n"
                     "echo 'WARN  quota                  recordings may not fit'\necho '0 FAIL, 1 PASS, 1 WARN, 0 SKIP'\n")
        os.chmod(script, 0o755)
        with contextlib.redirect_stdout(io.StringIO()):
            rc, lines = flow.tee_run([script], env=dict(os.environ), on_line=flow.doctor_line)
        self.assertEqual(rc, 0)
        checks = [e for e in self.bus.since(0) if e["type"] == "check"]
        self.assertEqual([(c["name"], c["result"], c["title"]) for c in checks],
                         [("gpu", "PASS", "Graphics card (GPU)"), ("quota", "WARN", "Team disk space")])
        logs = [e["line"] for e in self.bus.since(0) if e["type"] == "log"]
        self.assertIn("    0 FAIL, 1 PASS, 1 WARN, 0 SKIP", logs)


# ------------------------------------------------------------------------------ end to end
def tree(root, skip=()):
    """{relative path: sha256 or 'link -> target'} of everything under root."""
    out = {}
    for dirpath, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files) + [d for d in dirs if os.path.islink(os.path.join(dirpath, d))]:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if any(rel == s or rel.startswith(s + "/") for s in skip):
                continue
            if os.path.islink(path):
                out[rel] = "link -> " + os.readlink(path)
            else:
                with open(path, "rb") as fh:
                    out[rel] = hashlib.sha256(fh.read()).hexdigest()
    return out


@linux_only
class EndToEndTests(unittest.TestCase):
    """The same fake-stick install twice: once in the terminal only (--yes --no-ui), once with --ui where a
    headless client reads /events and clicks Install. Same files, same exit code."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfui-e2e-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, tag):
        run = os.path.join(self.tmp, "run-" + tag)
        os.makedirs(run, mode=0o700)
        e = {k: v for k, v in os.environ.items() if not k.startswith(("SF_", "SFSETUP_"))}
        e.update(PYTHONPATH=UBUNTU, PYTHONDONTWRITEBYTECODE="1", XDG_RUNTIME_DIR=run, SFSETUP_UI_NO_OPEN="1",
                 UV_STUB_LOG=os.path.join(self.tmp, "uv-%s.log" % tag), SFSETUP_UI_LINGER_IDLE_S="3")
        return e

    def argv(self, stick, home):
        return [sys.executable, "-m", "sfsetup", "--stick", stick, "--sf-home", home, "--no-network",
                "--profile", "laptop8g", "--no-sudo", "--until", "install"]

    def test_same_install_with_and_without_the_page(self):
        stick_a, stick_b = os.path.join(self.tmp, "stick-a"), os.path.join(self.tmp, "stick-b")
        make_fake_stick.build(stick_a, full=True)
        make_fake_stick.build(stick_b, full=True)
        home_a, home_b = os.path.join(self.tmp, "home-a"), os.path.join(self.tmp, "home-b")
        a = subprocess.run(self.argv(stick_a, home_a) + ["--yes", "--no-ui"], env=self.env("a"), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(a.returncode, 0, a.stdout[-3000:] + a.stderr[-2000:])
        self.assertNotIn("Setup page", a.stdout)

        proc = subprocess.Popen(self.argv(stick_b, home_b) + ["--ui"], env=self.env("b"), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        lines, found = [], {}

        def pump():
            for line in proc.stdout:
                lines.append(line)
                m = URL_RE.search(line)
                if m and "port" not in found:
                    found.update(port=int(m.group(1)), key=m.group(2))
        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            deadline = time.time() + 120
            while "port" not in found and time.time() < deadline and proc.poll() is None:
                time.sleep(0.1)
            self.assertIn("port", found, "".join(lines)[-3000:])
            port, key = found["port"], found["key"]
            self.assertNotIn(port, FORBIDDEN_PORTS)
            self.assertEqual(request(port, "GET", "/state")[0], 403)          # no key, no page
            got = []
            sse = SSE(port, key, timeout=300)
            answered = False
            for name, ev in sse:
                if name == "end":
                    break
                if name != "message":
                    continue
                got.append(ev)
                if ev["type"] == "ask" and not answered:
                    status, _h, body = request(port, "POST", "/answer?k=" + key, body={"approve": True})
                    self.assertEqual(status, 200, body)
                    answered = True
            sse.close()
            rc_b = proc.wait(timeout=120)
        finally:
            if proc.poll() is None:
                proc.kill()
            reader.join(5)
            proc.stdout.close()
        out_b = "".join(lines)
        self.assertEqual(rc_b, a.returncode, out_b[-3000:])
        self.assertTrue(answered, out_b[-3000:])
        self.assertIn("Answered on the setup page: Install", out_b)
        for needle in ("Footprint:", "Team space:", "Stopped after INSTALL"):
            self.assertIn(needle, a.stdout)
            self.assertIn(needle, out_b)

        # the same files landed (payload, app, tools, venvs; paths inside rendered files differ by SF_HOME)
        payload = ("models", "ollama", "data", "app", "tools/python", "tools/uv", "venvs")
        ta = {k: v for k, v in tree(home_a).items() if k.startswith(payload)}
        tb = {k: v for k, v in tree(home_b).items() if k.startswith(payload)}
        self.assertTrue(ta)
        self.assertEqual(ta, tb)
        skip = ("state/setup.json", "reports")
        self.assertEqual(sorted(tree(home_a, skip)), sorted(tree(home_b, skip)))

        # what the page saw: every step it reached, real bytes, the answer, the end state
        steps = {}
        for ev in got:
            if ev["type"] == "step":
                steps[ev["id"]] = ev["state"]
        self.assertEqual({k: steps.get(k) for k in ("check", "plan", "copy", "setup", "owner")},
                         {"check": "done", "plan": "done", "copy": "done", "setup": "done", "owner": "skipped"})
        plan = [e for e in got if e["type"] == "plan"][0]
        self.assertEqual(plan["approval"], "ask")
        self.assertTrue(plan["items"] and all(i["name"] for i in plan["items"]))
        self.assertEqual([r["key"] for r in plan["root"]], ["driver", "packages", "linger", "ufw"])
        self.assertEqual(plan["outside"], [r["title"] for r in plan["root"] if r["state"] in ("setup", "owner")])
        answer = [e for e in got if e["type"] == "answer"][0]
        self.assertEqual((answer["approve"], answer["source"]), (True, "page"))
        final = [e for e in got if e["type"] == "final"][0]
        self.assertEqual((final["state"], final["exit_code"]), ("partial", 0))
        self.assertIn("on the stick", final["report"])
        prog = {}
        for ev in got:
            if ev["type"] == "progress":
                prog[ev["id"]] = (ev["done"], ev["total"])
        self.assertTrue(prog)
        for iid, (done, total) in prog.items():
            self.assertEqual(done, total, iid)
        self.assertTrue(any(e["type"] == "log" and "PLAN" in e["line"] for e in got))
        # both runs wrote the same kind of report on their stick
        for stick in (stick_a, stick_b):
            rep = os.listdir(os.path.join(stick, "reports"))
            with open(os.path.join(stick, "reports", rep[0], "install.json")) as fh:
                self.assertEqual(json.load(fh)["status"], "stopped-after-install")

    def test_dry_run_with_the_page_shows_the_real_plan_and_changes_nothing(self):
        stick = os.path.join(self.tmp, "stick")
        make_fake_stick.build(stick, full=True)
        home = os.path.join(self.tmp, "home")
        before = sorted(os.listdir(stick))
        proc = subprocess.Popen([sys.executable, "-m", "sfsetup", "--stick", stick, "--sf-home", home, "--dry-run",
                                 "--no-network", "--profile", "laptop8g", "--no-sudo", "--ui"], env=self.env("d"),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            first = ""
            while "Setup page" not in first:
                first += proc.stdout.readline()
            url = proc.stdout.readline()
            m = URL_RE.search(url)
            self.assertTrue(m, first + url)
            got, _ended = collect(int(m.group(1)), m.group(2), lambda ev: ev["type"] == "final", timeout=300)
            rest = proc.stdout.read()
            self.assertEqual(proc.wait(timeout=120), 0, rest[-3000:])
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
        plan = [e for e in got if e["type"] == "plan"][0]
        self.assertTrue(plan["dry"])
        self.assertEqual(plan["approval"], "dry")
        self.assertFalse([e for e in got if e["type"] == "ask"])
        self.assertEqual(got[-1]["state"], "dry")
        self.assertFalse(os.path.exists(home))
        self.assertEqual(sorted(os.listdir(stick)), before)


@linux_only
class PreviewTests(unittest.TestCase):
    def test_preview_runs_the_whole_sample_and_writes_nothing(self):
        tmp = tempfile.mkdtemp(prefix="sfui-preview-")
        try:
            home, run = os.path.join(tmp, "home"), os.path.join(tmp, "run")
            os.makedirs(home)
            os.makedirs(run, mode=0o700)
            e = {k: v for k, v in os.environ.items() if not k.startswith(("SF_", "SFSETUP_"))}
            e.update(HOME=home, XDG_RUNTIME_DIR=run, PYTHONPATH=UBUNTU, PYTHONDONTWRITEBYTECODE="1",
                     SFSETUP_UI_NO_OPEN="1")
            proc = subprocess.Popen([sys.executable, "-m", "sfsetup", "--ui-preview", "--ui-speed", "25",
                                     "--ui-preview-outcome", "pending"], env=e, cwd=tmp, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                head = ""
                m = None
                deadline = time.time() + 60
                while m is None and time.time() < deadline:
                    head += proc.stdout.readline()
                    m = URL_RE.search(head)
                self.assertTrue(m, head)
                port, key = int(m.group(1)), m.group(2)
                got, clicked = [], False
                sse = SSE(port, key, timeout=120)
                for name, ev in sse:
                    if name != "message":
                        continue
                    got.append(ev)
                    if ev["type"] == "ask" and not clicked:
                        self.assertEqual(request(port, "POST", "/answer?k=" + key, body={"approve": True})[0], 200)
                        clicked = True
                    if ev["type"] == "linger":
                        break
                sse.close()
                status, _h, body = request(port, "GET", "/prof?k=" + key)
                self.assertEqual(status, 200)
                self.assertIn("PREVIEW-NOT-A-REAL-LINK", json.loads(body)["url"])
                self.assertEqual(request(port, "POST", "/close?k=" + key, body={})[0], 200)
                rest = proc.stdout.read()
                self.assertEqual(proc.wait(timeout=60), 0, rest[-2000:])
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.stdout.close()
            meta = [ev for ev in got if ev["type"] == "meta"][0]
            self.assertTrue(meta["preview"])
            types = {ev["type"] for ev in got}
            for t in ("probe_rows", "plan", "ask", "answer", "item", "progress", "sub", "owner", "check", "launch",
                      "final"):
                self.assertIn(t, types)
            final = [ev for ev in got if ev["type"] == "final"][0]
            self.assertEqual((final["state"], final["exit_code"]), ("pending", 5))
            owner = [ev for ev in got if ev["type"] == "owner"][0]
            self.assertTrue(owner["pending"])
            self.assertIn("sfsetup resume", owner["resume"])
            self.assertTrue(any(ev["type"] == "item" and "Hugging Face" in (ev.get("source") or "") for ev in got))
            self.assertEqual(os.listdir(home), [], "the preview writes nothing")
            self.assertEqual(os.listdir(run), [])
            self.assertEqual(sorted(os.listdir(tmp)), ["home", "run"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_setup_sh_passes_the_launcher_flag_and_the_preview(self):
        with open(os.path.join(UBUNTU, "stick", "setup.sh"), "rb") as fh:
            data = fh.read()
        data.decode("ascii")
        self.assertNotIn(b"\r", data)
        text = data.decode("ascii")
        self.assertIn("set -- --from-launcher", text)
        self.assertIn("--ui-preview", text)
        with open(os.path.join(UBUNTU, "stick", "START-HERE.txt"), encoding="ascii") as fh:
            here = fh.read()
        self.assertIn("THE SETUP WINDOW", here)                  # an app window; the browser only as the fallback
        self.assertIn("bash setup.sh --ui-preview", here)
        out = subprocess.run(["bash", "-n", os.path.join(UBUNTU, "stick", "setup.sh")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
