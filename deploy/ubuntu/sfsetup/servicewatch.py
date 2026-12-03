"""Service rows for the setup window (contract 10g rules 3 and 7, `service` events of 10h).

    from sfsetup import servicewatch
    handle = servicewatch.start(urls, emit, interval=1.0, timeout=None, process_seen=None)
    ...
    handle.stop()

`urls`     maps a service name to its health URL. The four names the window shows are "Ollama",
           "Avatar backend", "Gateway" and "Web edge"; any other name is watched and reported too.
           http and https both work; an https URL is read with an unverified local context (the
           box's own CA is not in the system store, and the check only asks "did it answer").
`emit`     emit(type_, **data), for example events.emit. Called as
           emit("service", name=<name>, state=<state>, detail=<one plain line or None>).
           An error raised by emit is swallowed: a broken page never stops the setup.
`interval` seconds between two polls of one service (default 1.0). Each service has its own daemon
           thread, so one that hangs never delays the others. A poll has a 1 s network timeout
           (`request_timeout=`).
`timeout`  the hard timeout, in seconds from start(): a service that is not ready by then becomes
           "failed" with what it was waiting for (rule 4). A number applies to every service, a dict
           gives one per name. None means no hard timeout. A timed-out row is final.
`process_seen`  optional callable name -> bool (for example a systemctl is-active check). When it says
           True while the port is still closed, the row shows "starting". Without it, "starting" means
           the port is open but nothing has answered its health check yet.

States, emitted only when the state or its detail changes (the first poll always emits):
    waiting    nothing is listening yet
    starting   its process is there (process_seen), or the port is open and no health answer yet
    loading    the port answers HTTP, but the health check is not ready (a non-2xx status, or a JSON
               body with "ready" or "ok" false, or a "status" of loading/starting/warming/...)
    ready      the health check answered: a 2xx status, and a JSON body (when there is one) that is not
               saying "not ready". Nothing else ever turns a row ready (rule 7).
    failed     it was up and went away (the port stayed closed for 3 polls in a row, unless
               process_seen says it is restarting), or the hard timeout passed before it was ready.
A service that leaves "ready" needs 3 bad polls in a row before the row changes (a busy server that
misses one 1 s poll stays ready). A row that went away may come back (starting, loading, ready).

Returns a handle: handle.stop() (idempotent, emits nothing, never raises), handle.states() (a copy of
{name: {"state", "detail"}}) and handle.running.

Stdlib only, Python 3.8 to 3.14. Nothing here raises into the caller.
"""
import http.client
import json
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

DOWN_POLLS = 3                  # bad polls in a row before a ready row changes, or a vanished service is "failed"
BODY_LIMIT = 65536
LOADING_WORDS = ("loading", "starting", "warming", "warming_up", "warmup", "initializing", "initialising",
                 "booting", "not_ready", "unavailable")
STATES = ("waiting", "starting", "loading", "ready", "failed")


class Probe:
    """One poll's result. kind: closed (nothing listens) | open (port open, no HTTP answer) | http."""

    def __init__(self, kind, status=None, ready=False, why=""):
        self.kind = kind
        self.status = status
        self.ready = ready
        self.why = why


def _context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _closed_why(exc):
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    if isinstance(exc, socket.timeout):
        return "no connection within the timeout"
    return "not reachable"


def judge(status, body):
    """(ready, why) for an HTTP answer. Only a 2xx status, with a body that does not say "not ready", is ready."""
    if not 200 <= status < 300:
        return False, "HTTP %d" % status
    text = ""
    if body:
        try:
            text = body.decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            text = ""
    data = None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    if isinstance(data, dict):
        if "ready" in data and not data["ready"]:
            return False, "it says ready is false"
        if "ok" in data and not data["ok"]:
            return False, "it says ok is false"
        word = data.get("status")
        if isinstance(word, str) and word.strip().lower() in LOADING_WORDS:
            return False, "it reports %s" % word.strip().lower()
    return True, "HTTP %d" % status


def probe(url, timeout=1.0):
    """Poll one health URL once. Never raises."""
    raw = sock = conn = None
    try:
        parts = urlsplit(url)
        https = parts.scheme == "https"
        host = parts.hostname or "127.0.0.1"
        port = parts.port or (443 if https else 80)
        path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
        try:
            raw = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            return Probe("closed", why=_closed_why(exc))
        # from here the port is open: any failure below means "open, not answering"
        try:
            sock = _context().wrap_socket(raw, server_hostname=host) if https else raw
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
            conn.sock = sock
            conn.request("GET", path, headers={"Accept": "application/json", "Connection": "close",
                                               "User-Agent": "sprintforge-servicewatch"})
            resp = conn.getresponse()
            body = resp.read(BODY_LIMIT)
            ready, why = judge(resp.status, body)
            return Probe("http", status=resp.status, ready=ready, why=why)
        except Exception as exc:  # noqa: BLE001 - timeout, reset, TLS or protocol error: the port is open, nothing answered
            return Probe("open", why=type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 - a bad URL or anything unexpected counts as nothing listening
        return Probe("closed", why="not reachable (%s)" % type(exc).__name__)
    finally:
        for thing in (conn, sock, raw):
            if thing is not None:
                try:
                    thing.close()
                except Exception:  # noqa: BLE001
                    pass


class _Row:
    """The state machine and the thread of one service."""

    def __init__(self, name, url, emit, interval, request_timeout, hard_timeout, process_seen, stop, t0):
        self.name, self.url, self.emit = name, url, emit
        self.interval, self.request_timeout = max(0.01, float(interval)), request_timeout
        self.deadline = (t0 + float(hard_timeout)) if hard_timeout else None
        self.hard_timeout = hard_timeout
        self.process_seen = process_seen
        self.stop_event = stop
        self.state = None
        self.detail = None
        self.was_up = False             # the port has answered at least once
        self.closed_polls = 0           # consecutive closed polls after it was up
        self.bad_polls = 0              # consecutive not-ready polls while the row is ready
        self.final = False
        self.lock = threading.Lock()
        self.thread = None

    # ---- output
    def _set(self, state, detail):
        with self.lock:
            if (state, detail) == (self.state, self.detail):
                return
            self.state, self.detail = state, detail
        try:
            self.emit("service", name=self.name, state=state, detail=detail)
        except Exception:  # noqa: BLE001 - a broken page must never stop the install
            pass

    def snapshot(self):
        with self.lock:
            return {"state": self.state or "waiting", "detail": self.detail}

    def _process(self):
        if self.process_seen is None:
            return False
        try:
            return bool(self.process_seen(self.name))
        except Exception:  # noqa: BLE001
            return False

    # ---- the decision for one poll: (state, detail), or None to keep what is shown
    def decide(self, pr):
        if pr.kind == "closed":
            if self._process():
                self.closed_polls = 0
                return ("starting", "Its process is running, the port is not open yet")
            if not self.was_up:
                return ("waiting", "Not started yet")
            self.closed_polls += 1
            if self.closed_polls >= DOWN_POLLS and self.state != "failed":
                return ("failed", "It was up and went away (%s)" % pr.why)
            return None
        self.was_up = True
        self.closed_polls = 0
        if pr.kind == "open":
            if self.state == "ready":
                self.bad_polls += 1
                if self.bad_polls >= DOWN_POLLS:
                    return ("loading", "It stopped answering its health check")
                return None
            if self.state == "loading":
                return None                      # a busy server can miss one poll; it was answering before
            return ("starting", "The port is open, no answer from its health check yet")
        if pr.ready:
            self.bad_polls = 0
            return ("ready", "Health check answered (%s)" % pr.why)
        if self.state == "ready":
            self.bad_polls += 1
            if self.bad_polls < DOWN_POLLS:
                return None
        return ("loading", "Answering, not ready yet (%s)" % pr.why)

    def poll_once(self):
        try:
            pr = probe(self.url, self.request_timeout)
        except Exception as exc:  # noqa: BLE001 - probe() does not raise; this is belt and braces
            pr = Probe("closed", why="not reachable (%s)" % type(exc).__name__)
        if (self.deadline is not None and time.monotonic() >= self.deadline
                and self.state in (None, "waiting", "starting", "loading") and not (pr.kind == "http" and pr.ready)):
            seen = self.snapshot()
            last = seen["detail"] if seen["state"] != "waiting" else "nothing was listening on its port"
            self._set("failed", "Not ready after %d s. Last seen: %s" % (round(self.hard_timeout), last))
            self.final = True
            return
        change = self.decide(pr)
        if change is not None:
            self._set(change[0], change[1])

    def run(self):
        try:
            while not self.stop_event.is_set() and not self.final:
                began = time.monotonic()
                self.poll_once()
                self.stop_event.wait(max(0.0, self.interval - (time.monotonic() - began)))
        except Exception:  # noqa: BLE001 - never raise into the caller; the row just stops
            pass


class Handle:
    """What start() returns."""

    def __init__(self, rows, stop):
        self._rows = rows
        self._stop = stop

    @property
    def running(self):
        return any(r.thread is not None and r.thread.is_alive() for r in self._rows)

    def states(self):
        out = {}
        for r in self._rows:
            try:
                out[r.name] = r.snapshot()
            except Exception:  # noqa: BLE001
                pass
        return out

    def stop(self, wait=3.0):
        """Stop polling. Emits nothing (the services keep running). Safe to call twice."""
        try:
            self._stop.set()
            end = time.monotonic() + max(0.0, wait)
            for r in self._rows:
                th = r.thread
                if th is not None and th is not threading.current_thread():
                    th.join(max(0.0, end - time.monotonic()))
        except Exception:  # noqa: BLE001
            pass


def start(urls, emit, interval=1.0, timeout=None, process_seen=None, request_timeout=1.0):
    """Begin watching. Returns a Handle; never raises (on bad input the handle watches nothing)."""
    stop = threading.Event()
    rows = []
    try:
        t0 = time.monotonic()
        for name, url in dict(urls or {}).items():
            hard = timeout.get(name) if isinstance(timeout, dict) else timeout
            rows.append(_Row(str(name), str(url), emit, interval, request_timeout, hard, process_seen, stop, t0))
        for r in rows:
            r.thread = threading.Thread(target=r.run, name="servicewatch-" + r.name.replace(" ", "-"), daemon=True)
            r.thread.start()
    except Exception:  # noqa: BLE001
        stop.set()
    return Handle(rows, stop)
