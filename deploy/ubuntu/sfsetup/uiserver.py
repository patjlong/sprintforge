"""The setup page server: stdlib only (http.server), bound to 127.0.0.1 on a free port.

Access: every request needs this run's random key (?k=...), compared in constant time; anything
else gets 403, so other teams' users on the shared box can neither watch nor answer. The browser is
opened with a one-time ticket (?t=...) instead of the key, because a browser's command line is
readable by every user on the box (ps); the ticket works once and the page then puts the real key
in its own address bar. A second use of the ticket turns the page off (the key is dropped) and the
run goes on in the terminal. The Host header must name 127.0.0.1 or localhost (no DNS rebinding).

Endpoints (all with ?k=):
  GET  /              the page (uipage.py)
  GET  /events        Server-Sent Events: the full history first, then live events and a tick every 10 s
  GET  /state         polling fallback: {"now", "last", "events" (since=N), "summary"}
  POST /answer        {"approve": true|false} answers the plan question (409 when none waits or it was answered)
  GET  /prof          the professor link, read from the token file at that moment (never an event, never logged)
  POST /close         ends the wait at the end of a run (the page's Close button)

The terminal stays the plain log. The plan question is answered in the page or the terminal,
whichever is first; the other side then shows the answer. Nothing here can stop or slow the install:
the server runs in its own daemon threads and every error is reported once and ignored.
"""
import hmac
import json
import os
import random
import secrets
import select
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import events, uipage, viewmodel
from .util import UserAbort

PORTS = list(range(18400, 18500))       # below the ephemeral range; clear of 8443/8444, both Ollama ports and 381xx
NO_PAGE_S = 45.0                       # with no terminal: how long the plan waits for a page that never comes
TICK_S = 10.0
LINGER_IDLE_S = float(os.environ.get("SFSETUP_UI_LINGER_IDLE_S") or 20)
LINGER_MAX_S = 30 * 60
MAX_BODY = 4096


class UIError(Exception):
    pass


def unwanted_reason(opts):
    """None when the setup window is wanted, else why not (install.json "window" says it, contract 10h). On by
    default with a desktop session and a terminal (or the double-click launcher); --ui forces it, --no-ui turns it
    off. Never for ollama-preload or version."""
    if getattr(opts, "ui_preview", False):
        return None
    if getattr(opts, "command", "run") not in ("run", "resume"):
        return "this command has no setup window"
    if getattr(opts, "no_ui", False):
        return "--no-ui"
    if getattr(opts, "ui", False):
        return None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return "no desktop session"
    try:
        tty = sys.stdout.isatty()
    except (AttributeError, ValueError):
        tty = False
    if not (tty or bool(getattr(opts, "from_launcher", False))):
        return "no terminal, and not started from Launch this"
    return None


def wanted(opts):
    """On by default with a desktop session and a terminal (or the double-click launcher); --ui forces it,
    --no-ui turns it off. Never for ollama-preload or version."""
    return unwanted_reason(opts) is None


def _stdin_tty(stdin):
    try:
        return stdin is not None and stdin.isatty() and hasattr(select, "select") and os.name == "posix"
    except (AttributeError, ValueError, OSError):
        return False


def _flush_tty(stdin):
    """Drop a half-typed line so it does not reach a later prompt (sudo)."""
    try:
        import termios
        termios.tcflush(stdin.fileno(), termios.TCIFLUSH)
    except Exception:  # noqa: BLE001
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):     # no tracebacks on the terminal
        exc = sys.exc_info()[1]
        if not isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            events.ui_error(exc)


class Handler(BaseHTTPRequestHandler):
    server_version = "sfsetup"
    sys_version = ""
    protocol_version = "HTTP/1.0"
    ui = None                       # set on the subclass made by UI.start()

    def log_message(self, fmt, *args):      # no request lines on the terminal
        return

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            pass
        except Exception as exc:  # noqa: BLE001 - never let a request break the run
            events.ui_error(exc)

    # ----------------------------------------------------------------------------- helpers
    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj))

    def _deny(self):
        self._send(403, b"Forbidden: this setup page needs its private link.\n", "text/plain; charset=utf-8")

    def _query(self):
        parts = urlsplit(self.path)
        return parts.path, parse_qs(parts.query, keep_blank_values=True)

    def _host_ok(self):
        return (self.headers.get("Host") or "").strip().lower() in self.ui.hosts

    def _key_ok(self, q):
        key = self.ui.key
        given = (q.get("k") or [""])[0]
        return bool(key) and hmac.compare_digest(given.encode("utf-8", "replace"), key.encode("utf-8"))

    # ----------------------------------------------------------------------------- methods
    def do_GET(self):
        path, q = self._query()
        if not self._host_ok():
            return self._deny()
        if path == "/" and "t" in q and "k" not in q:
            if self.ui.take_ticket((q.get("t") or [""])[0]):
                return self._page()
            return self._deny()
        if not self._key_ok(q):
            return self._deny()
        if path == "/":
            return self._page()
        if path == "/events":
            return self._events(q)
        if path == "/state":
            return self._state(q)
        if path == "/prof":
            return self._prof()
        if path == "/view":
            return self._view()
        return self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path, q = self._query()
        if not self._host_ok() or not self._key_ok(q):
            return self._deny()
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            return self._json(413, {"ok": False, "error": "body too large"})
        raw = self.rfile.read(n) if n else b""
        if path == "/answer":
            if "json" not in (self.headers.get("Content-Type") or ""):
                return self._json(415, {"ok": False, "error": "send JSON"})
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                return self._json(400, {"ok": False, "error": "not JSON"})
            if not isinstance(body, dict) or not isinstance(body.get("approve"), bool):
                return self._json(400, {"ok": False, "error": "approve must be true or false"})
            bus = self.ui.bus
            ask_id = bus.asking or "plan"
            if bus.answer(ask_id, body["approve"], "page"):
                return self._json(200, {"ok": True, "approve": body["approve"]})
            prev = bus.get_answer(ask_id)
            return self._json(409, {"ok": False, "error": "already answered" if prev else "no question is waiting",
                                    "answer": prev})
        if path == "/close":
            self.ui.bus.request_close()
            return self._json(200, {"ok": True})
        return self._json(404, {"ok": False, "error": "not found"})

    def _other(self):
        path, q = self._query()
        if not self._host_ok() or not self._key_ok(q):
            return self._deny()
        return self._json(405, {"ok": False, "error": "method not allowed"})

    do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _other

    # ----------------------------------------------------------------------------- routes
    def _page(self):
        nonce = secrets.token_urlsafe(16)
        csp = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; connect-src 'self'; "
               "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % nonce)
        self._send(200, uipage.render(self.ui.key, nonce), "text/html; charset=utf-8",
                   {"Content-Security-Policy": csp, "X-Frame-Options": "DENY"})

    def _state(self, q):
        bus = self.ui.bus
        bus.touch()
        try:
            since = int((q.get("since") or ["0"])[0] or 0)
        except ValueError:
            since = 0
        self._json(200, {"now": bus.now(), "last": bus.seq, "events": bus.since(since), "summary": bus.summary()})

    def _view(self):
        """The reduced snapshot for the app windows (contract 10h, viewmodel.py). A polling window counts as a
        connected page, so the end-of-run linger waits for its Close button like the page's."""
        bus = self.ui.bus
        bus.touch()
        snap = viewmodel.snapshot(bus, started_utc=self.ui.started_utc, step_ids=events.STEP_IDS)
        self.ui.view_seq = max(self.ui.view_seq, snap["seq"])
        self._json(200, snap)

    def _prof(self):
        url = self.ui.bus.prof_url()
        if not url:
            return self._json(404, {"ok": False, "error": "the professor link is not ready"})
        self._json(200, {"ok": True, "url": url})

    def _events(self, q):
        bus = self.ui.bus
        try:
            cursor = int(self.headers.get("Last-Event-ID") or (q.get("since") or ["0"])[0] or 0)
        except ValueError:
            cursor = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        bus.client_connected()
        try:
            self._write("retry: 2000\n\n")
            self._tick(bus)
            last_tick = time.monotonic()
            while True:
                batch, closed = bus.wait_events(cursor, TICK_S)
                if not self._key_ok(q):                 # the key was replaced: this page is cut off
                    return
                if batch:
                    self._write("".join("id: %d\ndata: %s\n\n" % (ev["seq"], json.dumps(ev)) for ev in batch))
                    cursor = batch[-1]["seq"]
                if time.monotonic() - last_tick >= TICK_S or not batch:
                    self._tick(bus)
                    last_tick = time.monotonic()
                if closed and not batch:
                    self._write("event: end\ndata: {}\n\n")
                    return
        finally:
            bus.client_disconnected()

    def _tick(self, bus):
        self._write("event: tick\ndata: %s\n\n" % json.dumps({"now": bus.now()}))

    def _write(self, text):
        self.wfile.write(text.encode("utf-8"))
        self.wfile.flush()


class UI:
    """One page server for one run (or one preview)."""

    def __init__(self, bus=None, preview=False, no_open=False, stdin=None, out=None):
        self.bus = bus or events.Bus(preview=preview)
        self.preview = preview
        self.no_open = no_open or os.environ.get("SFSETUP_UI_NO_OPEN") == "1"
        self.stdin = stdin if stdin is not None else sys.stdin
        self.out = out or (lambda line="": print(line, flush=True))
        self.key = secrets.token_urlsafe(24)
        self.ticket = secrets.token_urlsafe(24)
        self._ticket_lock = threading.Lock()
        self._used_ticket = None
        self.server = None
        self.thread = None
        self.port = None
        self.hosts = set()
        self.opened = False
        self.window = None                  # "gtk" or "browser" once one opened
        self.window_info = None             # {"kind": "gtk"|"browser"|"none", "reason": ...} once decided (install.json)
        self.window_proc = None
        self.view_seq = 0                   # the newest event seq an app window has fetched through /view
        self.started_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # ----------------------------------------------------------------------------- lifecycle
    def start(self, ports=None):
        handler = type("SetupPageHandler", (Handler,), {"ui": self})
        candidates = list(ports or PORTS)
        random.shuffle(candidates)
        last = None
        for port in candidates:
            try:
                server = _Server(("127.0.0.1", port), handler)
            except OSError as exc:
                last = exc
                continue
            self.server, self.port = server, port
            break
        if self.server is None:
            raise UIError("no free port for the setup page (%s)" % last)
        self.hosts = {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.25},
                                       name="sfsetup-page", daemon=True)
        self.thread.start()
        events.install(self.bus)
        events.set_asker(self.ask_yes_no)
        return self

    @property
    def url(self):
        return "http://127.0.0.1:%d/?k=%s" % (self.port, self.key)

    @property
    def open_url(self):
        return "http://127.0.0.1:%d/?t=%s" % (self.port, self.ticket)

    def take_ticket(self, given):
        """The one-time ticket of the browser launch. A second use means someone else may have read it (ps
        shows a browser's command line to every user): the key is replaced, every open page is cut off, and
        the new link is printed in this terminal only. The run goes on either way."""
        with self._ticket_lock:
            if self.ticket and hmac.compare_digest(given.encode("utf-8", "replace"), self.ticket.encode("utf-8")):
                self.ticket = None
                self._used_ticket = given
                return True
            used = self._used_ticket
            if used and hmac.compare_digest(given.encode("utf-8", "replace"), used.encode("utf-8")):
                self.key = secrets.token_urlsafe(24)
                try:
                    sys.stderr.write("\n  NOTE: the setup page link was used twice, so it was changed for safety. "
                                     "The new link (this terminal only):\n    %s\n" % self.url)
                    sys.stderr.flush()
                except Exception:  # noqa: BLE001
                    pass
            return False

    def stop(self):
        try:
            self.bus.close()
            time.sleep(0.2)                     # let open pages receive the end event
            if self.window == "gtk":            # the app window polls: let it fetch the end state (at most 2 s)
                end = time.monotonic() + 2.0
                while self.view_seq < self.bus.seq and time.monotonic() < end and \
                        self.window_proc is not None and self.window_proc.poll() is None:
                    time.sleep(0.05)
            if self.server:
                self.server.shutdown()
                self.server.server_close()
        except Exception as exc:  # noqa: BLE001
            events.ui_error(exc)
        finally:
            events.uninstall()

    # ----------------------------------------------------------------------------- the browser
    def announce_and_open(self):
        """Print the page's link (the terminal is private to the team) and open the browser with the ticket."""
        self.out("  Setup page: %s" % ("opening the setup window" if not self.no_open else "not opened (--ui-no-open)"))
        self.out("    %s" % self.url)
        self.out("    (works only on this box; if no browser opens, paste the link into Firefox here)")
        if self.no_open:
            self.window_info = {"kind": "none", "reason": "not opened (--ui-no-open)"}
            return False
        choice, why = window_choice()
        desktop_file = None
        if choice == "gtk":
            if not self.preview:                # a preview writes nothing, so the dock icon is the default one
                desktop_file = write_desktop_entry()
            ok, reason = open_window_gtk(self.url)
            if ok is not None:
                self.window, self.window_proc, self.opened = "gtk", ok, True
                self.out("  Setup window: the SprintForge Setup app window opened (GTK, %s)." % why)
                self.window_info = {"kind": "gtk", "reason": why}
                self.bus.emit("window", kind="gtk", reason=why, desktop_file=desktop_file)
                return True
            why = reason
        self.opened = open_browser(self.open_url)
        if self.opened:
            self.window = "browser"
            self.out("  Setup window: no app window, the page opened in the browser (%s)." % why)
        else:
            self.out("  No browser could be opened (%s). Everything also works here in the terminal." % why)
        self.window_info = {"kind": "browser" if self.opened else "none", "reason": why}
        self.bus.emit("window", kind="browser" if self.opened else "none", reason=why, desktop_file=desktop_file)
        return self.opened

    # ----------------------------------------------------------------------------- the plan question
    def ask_yes_no(self, prompt, auto_after=None, question=None):
        """Ask in the terminal and on the page at once; the first answer wins and the other side shows it."""
        bus = self.bus
        bus.ask("plan", question=question or "Install SprintForge as planned?", auto_after=auto_after)
        tty = _stdin_tty(self.stdin)
        if tty:
            self.out("  Answer here, or click Install or Cancel on the setup page.")
            if not bus.ever_connected:
                self.out("  (The setup page has not connected yet; the link is above.)")
            sys.stdout.write(prompt)
            sys.stdout.flush()
        else:
            self.out("  Waiting for Install or Cancel on the setup page (no terminal to type in).")
        start = time.monotonic()
        while True:
            ans = bus.get_answer("plan")
            if ans is not None:
                if ans["source"] != "terminal":
                    if tty:
                        _flush_tty(self.stdin)
                        sys.stdout.write("\n")
                    self.out("  Answered %s: %s" % ("on the setup page" if ans["source"] == "page"
                                                     else "by the preview (nobody clicked)",
                                                     "Install" if ans["approve"] else "Cancel"))
                return ans["approve"]
            if auto_after is not None and time.monotonic() - start >= auto_after:
                bus.answer("plan", True, "auto")
                continue
            if tty:
                try:
                    ready = select.select([self.stdin], [], [], 0.2)[0]
                except (OSError, ValueError):
                    tty = False
                    continue
                if ready:
                    line = self.stdin.readline()
                    approve = line.strip().lower() in ("y", "yes")
                    if bus.answer("plan", approve, "terminal"):
                        return approve
            else:
                bus.wait_answer("plan", 0.25)
                if auto_after is None and time.monotonic() - start > NO_PAGE_S and not bus.page_seen_within(NO_PAGE_S):
                    bus.answer("plan", False, "none")
                    raise UserAbort("No terminal to answer the plan, and the setup page did not connect. "
                                    "Run setup from a terminal, or add --yes.")

    # ----------------------------------------------------------------------------- the end
    def linger(self):
        """After a launch, keep the page up (the professor link button needs this process) until Enter in
        the terminal, Close on the page, no page for a while, or 30 minutes."""
        bus = self.bus
        if not (bus.linger_wanted and bus.final_ev is not None and bus.page_seen_within(LINGER_IDLE_S)):
            return False
        tty = _stdin_tty(self.stdin)
        bus.emit("linger", idle_s=LINGER_IDLE_S)
        self.out("")
        self.out("  The setup page stays open so the links can be copied. %s"
                 % ("Press Enter here, or click Close on the page, to finish." if tty else "Click Close on the page to finish."))
        start = time.monotonic()
        try:
            while not bus.close_requested and time.monotonic() - start < LINGER_MAX_S:
                if not bus.page_seen_within(LINGER_IDLE_S):
                    break
                if tty:
                    try:
                        if select.select([self.stdin], [], [], 0.25)[0]:
                            self.stdin.readline()
                            break
                    except (OSError, ValueError):
                        tty = False
                else:
                    with bus.cond:
                        bus.cond.wait(0.25)
        except KeyboardInterrupt:
            pass
        self.out("  Setup page closed.")
        # The double-click launcher asks for its own Enter afterwards; tell it this wait already happened.
        marker = os.environ.get("SF_LAUNCHER_WAITED_FILE")
        if marker:
            try:
                with open(marker, "w") as fh:
                    fh.write("1\n")
            except OSError:
                pass
        return True


WINDOW_READY_S = 2.0                   # the app window must still be alive (or say it is ready) this long after start
APP_ID = "sprintforge-setup"
PKG_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_SRC = os.path.join(PKG_DIR, "sprintforge.png")


def desktop_session():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def window_choice():
    """Which window to try first, and why: ("gtk"|"browser", reason). SFSETUP_UI_WINDOW=gtk|browser forces one
    (the --ui-window flag sets it). Without a desktop session no app window is attempted."""
    forced = (os.environ.get("SFSETUP_UI_WINDOW") or "").strip().lower()
    if forced == "browser":
        return "browser", "SFSETUP_UI_WINDOW=browser"
    if not desktop_session():
        return "browser", "no desktop session"
    if forced == "gtk":
        return "gtk", "SFSETUP_UI_WINDOW=gtk"
    return "gtk", "desktop session found"


def system_python():
    """The box's own python3 (it has python3-gi on Ubuntu Desktop); never the stick's or a venv's python."""
    for path in ("/usr/bin/python3", "/bin/python3"):
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return shutil.which("python3")


WINDOW_EXIT_WORDS = {3: "GTK 3 is not installed on this box", 4: "the window could not reach the desktop",
                     5: "the window could not reach setup"}


def open_window_gtk(url, wait_s=WINDOW_READY_S, python=None):
    """Start `python3 -m sfsetup.uiwindow_gtk` (its own process: a window crash never stops the install). The key
    travels in its environment, never on the command line. Returns (Popen, None) when it is up, or (None, why)."""
    py = python or system_python()
    if not py:
        return None, "no system python3 for the app window"
    env = dict(os.environ)
    env["SF_SETUP_UI_URL"] = url
    env["PYTHONPATH"] = os.path.dirname(PKG_DIR) + ((os.pathsep + env["PYTHONPATH"]) if env.get("PYTHONPATH") else "")
    env.pop("PYTHONHOME", None)
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")        # no .pyc files on the stick
    try:
        import tempfile
        rundir = tempfile.mkdtemp(prefix="sfsetup-window-")
    except OSError as exc:
        return None, "no temporary folder (%s)" % exc
    ready = os.path.join(rundir, "ready")
    errlog = os.path.join(rundir, "stderr.txt")
    env["SF_SETUP_UI_READY"] = ready
    try:
        with open(errlog, "wb") as err:
            p = subprocess.Popen([py, "-m", "sfsetup.uiwindow_gtk"], env=env, cwd=os.path.expanduser("~"),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                 start_new_session=True)
    except OSError as exc:
        return None, "the app window could not start (%s)" % exc
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if os.path.exists(ready):
            return p, None
        if p.poll() is not None:
            break
        time.sleep(0.05)
    code = p.poll()
    if code is None:
        return p, None                      # alive after the wait: still drawing its first frame
    why = WINDOW_EXIT_WORDS.get(code)
    if why is None:
        try:
            with open(errlog, "r", encoding="utf-8", errors="replace") as fh:
                tail = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            tail = []
        why = "the app window stopped at once (exit %s%s)" % (code, (": " + tail[-1][:120]) if tail else "")
    return None, why


def sf_home():
    return os.path.expanduser(os.environ.get("SF_HOME") or "~/sprintforge")


def write_desktop_entry(home=None, apps_dir=None):
    """Best effort (contract 10h): copy the icon to $SF_HOME/share/sprintforge.png and write
    ~/.local/share/applications/sprintforge-setup.desktop, so GNOME shows the icon in the dock and top bar.
    Returns the .desktop path, or None. Never raises."""
    try:
        home = home or sf_home()
        apps_dir = apps_dir or os.path.join(os.path.expanduser("~"), ".local", "share", "applications")
        icon = os.path.join(home, "share", "sprintforge.png")
        if os.path.isfile(ICON_SRC):
            os.makedirs(os.path.dirname(icon), exist_ok=True)
            shutil.copyfile(ICON_SRC, icon)
        lines = ["[Desktop Entry]", "Type=Application", "Name=SprintForge Setup",
                 "Comment=Sets up SprintForge on this box", "Exec=true", "NoDisplay=true", "Terminal=false",
                 "StartupWMClass=%s" % APP_ID]
        if os.path.isfile(icon):
            lines.insert(4, "Icon=%s" % icon)
        os.makedirs(apps_dir, exist_ok=True)
        path = os.path.join(apps_dir, APP_ID + ".desktop")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
        return path
    except Exception:  # noqa: BLE001 - only the dock icon depends on it
        return None


def open_browser(url, wait_s=3.0):
    """xdg-open first (the desktop's default browser), then the webbrowser module with a graphical
    browser only (never a text browser that would take over this terminal). True when one started."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    xdg = shutil.which("xdg-open")
    if xdg:
        try:
            p = subprocess.Popen([xdg, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                if p.wait(timeout=wait_s) == 0:
                    return True
            except subprocess.TimeoutExpired:
                return True                     # still starting the browser
        except OSError:
            pass
    try:
        b = webbrowser.get()
    except webbrowser.Error:
        return False
    gui = isinstance(b, webbrowser.BackgroundBrowser) or (isinstance(b, webbrowser.UnixBrowser)
                                                         and getattr(b, "background", False))
    if not gui:
        return False
    result = []
    t = threading.Thread(target=lambda: result.append(bool(b.open(url, new=1))), daemon=True)
    t.start()
    t.join(5.0)
    return bool(result and result[0])


def start_for(opts, meta, out=None, info=None):
    """Start the page for a setup run when it is wanted. Returns the UI, or None (UI errors are printed
    once and the run goes on in the terminal exactly as before). `info`, when given, is filled with
    {"kind": "gtk"|"browser"|"none", "reason": ...}: which window opened and why, for install.json."""
    info = info if info is not None else {}
    why_not = unwanted_reason(opts)
    if why_not:
        info.update(kind="none", reason="no setup window: %s" % why_not)
        return None
    try:
        ui = UI(no_open=bool(getattr(opts, "ui_no_open", False)), out=out).start()
        ui.bus.emit("meta", **meta)
        ui.announce_and_open()
        info.update(ui.window_info or {"kind": "none", "reason": "no setup window was opened"})
        return ui
    except Exception as exc:  # noqa: BLE001
        events.ui_error(exc)
        events.uninstall()
        info.update(kind="none", reason="the setup page could not start (%s: %s)" % (type(exc).__name__, exc))
        return None
