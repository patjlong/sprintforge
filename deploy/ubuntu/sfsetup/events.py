"""The event bus behind the setup page (uiserver.py serves it, uipage.py draws it).

The phases call the module functions below (step, item_begin, add_bytes, sub, check, final, ...).
With no bus installed they do nothing at all. With a page, each call appends one small JSON event
to an in-memory history that the page replays in full (Server-Sent Events or polling), so a page
that opens late or reloads shows the whole run. A setup run without a page installs a recording-only
bus (record_only): the same history, nothing served and nothing printed, so a diagnostic bundle
(diag.py, contract 10f) can still replay what the page would have shown.

Rules this module keeps:
- It never raises into the install. Every public function swallows its own errors; the first one
  is reported once on stderr and setup goes on in the terminal.
- It never blocks: emitting is an append under a lock. Network writes happen in the server's own
  threads, never here.
- Progress events are throttled to about 10 per second per item.
- No secret enters the history: every string is scrubbed (token=... becomes token=<hidden>), and
  the professor token itself is never an event (the keyed /prof request reads it on demand).
- Stdlib only, no sfsetup imports (util.py imports this module).
"""
import bisect
import re
import sys
import threading
import time

THROTTLE_S = 0.1                 # at most about 10 progress events per second per item
MAX_EVENTS = 4000                # compact the history above this many events
KEEP_LOG_LINES = 300             # the page shows the last 300 terminal lines
STEP_IDS = ("check", "plan", "copy", "setup", "owner", "health", "selftest", "launch")
_TOKEN = re.compile(r"(token=)[^\s&\"'<>]+")


def scrub(value):
    """Strings with a token= value get it replaced; dicts and lists are walked."""
    if isinstance(value, str):
        return _TOKEN.sub(r"\1<hidden>", value) if "token=" in value else value
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    return value


class Bus:
    """The history of one setup run, plus the plan question and the page's connection state."""

    def __init__(self, preview=False):
        self.t0 = time.monotonic()
        self.cond = threading.Condition()
        self.events = []
        self.seqs = []
        self.seq = 0
        self.closed = False
        self.preview = preview
        self.steps = {s: "waiting" for s in STEP_IDS}
        self.items = {}              # id -> {"done", "total", "last", "pending", "note"}
        self.cur_item = None
        self.asking = None
        self.answers = {}
        self.final_ev = None
        self.launched = None
        self.linger_wanted = False
        self.close_requested = False
        self.clients = 0
        self.ever_connected = False
        self.last_seen = None
        self._token_file = None      # read only by the keyed /prof request, never an event
        self._prof_base = None
        self._preview_token = None

    # -------------------------------------------------------------------------- history
    def now(self):
        return round(time.monotonic() - self.t0, 2)

    def emit(self, type_, **data):
        with self.cond:
            self.seq += 1
            ev = {"seq": self.seq, "t": self.now(), "type": type_}
            ev.update(scrub(data))
            self.events.append(ev)
            self.seqs.append(ev["seq"])
            self._track(ev)
            if len(self.events) > MAX_EVENTS:
                self._compact()
            self.cond.notify_all()
            return ev

    def _track(self, ev):
        kind = ev["type"]
        if kind == "step" and ev.get("id") in self.steps:
            self.steps[ev["id"]] = ev.get("state")
        elif kind == "final" and self.final_ev is None:
            self.final_ev = ev

    def _compact(self):
        """Keep every structural event, only the newest progress per item and the last log lines."""
        last_progress = {}
        logs = []
        for i, ev in enumerate(self.events):
            if ev["type"] == "progress":
                last_progress[ev.get("id")] = i
            elif ev["type"] == "log":
                logs.append(i)
        keep_logs = set(logs[-KEEP_LOG_LINES:])
        keep_prog = set(last_progress.values())
        self.events = [ev for i, ev in enumerate(self.events)
                       if (ev["type"] == "progress" and i in keep_prog) or (ev["type"] == "log" and i in keep_logs)
                       or ev["type"] not in ("progress", "log")]
        self.seqs = [ev["seq"] for ev in self.events]

    def since(self, cursor):
        """Events after seq `cursor` (a copy, safe to send without the lock held)."""
        with self.cond:
            i = bisect.bisect_right(self.seqs, cursor)
            return list(self.events[i:])

    def wait_events(self, cursor, timeout):
        """Block until there is something after `cursor`, the bus closes, or the timeout. Returns (events, closed)."""
        with self.cond:
            if self.seq <= cursor and not self.closed:
                self.cond.wait(timeout)
            i = bisect.bisect_right(self.seqs, cursor)
            return list(self.events[i:]), self.closed

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()

    # -------------------------------------------------------------------------- page connection
    def client_connected(self):
        with self.cond:
            self.clients += 1
            self.ever_connected = True
            self.last_seen = time.monotonic()

    def client_disconnected(self):
        with self.cond:
            self.clients = max(0, self.clients - 1)
            self.last_seen = time.monotonic()

    def touch(self):
        """A polling page (no SSE) counts as connected for a while after each request."""
        with self.cond:
            self.ever_connected = True
            self.last_seen = time.monotonic()

    def page_seen_within(self, seconds):
        with self.cond:
            if self.clients > 0:
                return True
            return self.last_seen is not None and time.monotonic() - self.last_seen <= seconds

    # -------------------------------------------------------------------------- steps and items
    def step(self, step_id, state, note=None):
        if self.steps.get(step_id) == state and note is None:
            return None
        return self.emit("step", id=step_id, state=state, note=note)

    def _promote(self, step_id):
        if self.steps.get(step_id) == "waiting":
            self.step(step_id, "working")

    def item_begin(self, item_id, name, total, what=None, source=None, note=None):
        self._promote("copy")
        self.items[item_id] = {"done": 0, "total": int(total or 0), "last": 0.0, "pending": False, "note": note,
                               "name": name}
        self.cur_item = item_id
        self.emit("item", id=item_id, name=name, what=what, total=int(total or 0), state="working",
                  note=note, source=source)

    def item_note(self, note, source=None, activity=None):
        rec = self.items.get(self.cur_item)
        if rec is None or rec.get("ended"):
            return
        if rec.get("note") == note and source is None:
            return
        rec["note"] = note
        data = {"id": self.cur_item, "note": note}
        if source is not None:
            data["source"] = source
        self.emit("item", **data)
        text = activity or "%s: %s" % (note[:1].upper() + note[1:], rec.get("name") or self.cur_item)
        self.emit("activity", text=text)

    def add_bytes(self, n):
        rec = self.items.get(self.cur_item)
        if rec is None or rec.get("ended"):
            return
        rec["done"] += int(n)
        now = time.monotonic()
        if now - rec["last"] >= THROTTLE_S or (rec["total"] and rec["done"] >= rec["total"]):
            rec["last"] = now
            rec["pending"] = False
            self.emit("progress", id=self.cur_item, done=rec["done"], total=rec["total"])
        else:
            rec["pending"] = True

    def item_end(self, state, note=None, item_id=None):
        item_id = item_id or self.cur_item
        rec = self.items.get(item_id)
        if rec is None or rec.get("ended"):
            return
        rec["ended"] = True
        if state in ("done", "kept") and rec["total"]:
            rec["done"] = max(rec["done"], rec["total"])
            rec["pending"] = True
        if rec["pending"]:
            rec["pending"] = False
            self.emit("progress", id=item_id, done=rec["done"], total=rec["total"])
        self.emit("item", id=item_id, state=state, note=note)
        if self.cur_item == item_id:
            self.cur_item = None

    def sub(self, sub_id, state, label=None, note=None, step="setup"):
        if state == "working":
            self._promote(step)
        data = {"id": sub_id, "state": state, "step": step}
        if label is not None:
            data["label"] = label
        if note is not None:
            data["note"] = note
        return self.emit("sub", **data)

    # -------------------------------------------------------------------------- the plan question
    def ask(self, ask_id, **data):
        with self.cond:
            self.asking = ask_id
        self.emit("ask", id=ask_id, **data)

    def answer(self, ask_id, approve, source):
        """Record the first answer. Returns True when this call won the race (page or terminal)."""
        with self.cond:
            if self.asking != ask_id or ask_id in self.answers:
                return False
            self.answers[ask_id] = {"approve": bool(approve), "source": source}
            self.asking = None
        self.emit("answer", id=ask_id, approve=bool(approve), source=source)
        return True

    def get_answer(self, ask_id):
        with self.cond:
            return self.answers.get(ask_id)

    def wait_answer(self, ask_id, timeout):
        with self.cond:
            if ask_id not in self.answers:
                self.cond.wait(timeout)
            return self.answers.get(ask_id)

    # -------------------------------------------------------------------------- launch, end
    def launch(self, student_url, kiosk_url, token_file=None, prof_base=None, foreground=False,
               preview_token=None, note=None):
        self._token_file = token_file
        self._prof_base = prof_base
        self._preview_token = preview_token
        self.linger_wanted = not foreground
        self.launched = {"student_url": student_url, "kiosk_url": kiosk_url}
        self.emit("launch", student_url=student_url, kiosk_url=kiosk_url, foreground=bool(foreground),
                  prof_available=bool((token_file and prof_base) or preview_token), note=note)

    def prof_url(self):
        """The professor link, read from the token file at the moment the keyed page asks for it."""
        if self._preview_token and self._prof_base:
            return self._prof_base + self._preview_token
        if not (self._token_file and self._prof_base):
            return None
        try:
            with open(self._token_file, "r", encoding="ascii", errors="replace") as fh:
                token = fh.read().strip()
        except OSError:
            return None
        return self._prof_base + token if token else None

    def final(self, state, title, reason="", report=None, exit_code=None, eject=None, focus=None):
        if self.final_ev is not None:
            return None
        return self.emit("final", state=state, title=title, reason=reason, report=report, exit_code=exit_code,
                         eject=eject, focus=focus)

    def request_close(self):
        with self.cond:
            self.close_requested = True
            self.cond.notify_all()

    def summary(self):
        with self.cond:
            return {"steps": dict(self.steps), "asking": self.asking, "answers": dict(self.answers),
                    "final": dict(self.final_ev) if self.final_ev else None, "last": self.seq,
                    "clients": self.clients}


# ------------------------------------------------------------------------------ module API (no-ops without a page)
_bus = None
_asker = None
_reported = []
_quiet = False                   # a recording-only bus: its problems are never printed


def install(bus):
    global _bus
    _bus = bus
    return bus


def record_only():
    """A bus with no page: the history is kept for a diagnostic bundle, nothing is served or asked, and a
    problem in it is swallowed silently (the terminal output stays exactly as without a page)."""
    global _quiet
    bus = install(Bus())
    _quiet = True
    return bus


def recording_only():
    return _bus is not None and _quiet


def history():
    """Every event so far (a copy), or [] with no bus. Never raises."""
    bus = _bus
    if bus is None:
        return []
    try:
        return bus.since(0)
    except Exception:  # noqa: BLE001
        return []


def uninstall():
    global _bus, _asker, _quiet
    _bus = None
    _asker = None
    _quiet = False


def current():
    return _bus


def active():
    return _bus is not None


def set_asker(fn):
    global _asker
    _asker = fn


def asker():
    return _asker


def ui_error(exc):
    """Report the first UI problem once; setup always goes on in the terminal."""
    if _reported:
        return
    _reported.append(repr(exc))
    if _quiet:
        return
    try:
        sys.stderr.write("NOTE: the setup page hit a problem (%s: %s). Setup goes on here in the terminal.\n"
                         % (type(exc).__name__, str(exc)[:160]))
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def _call(_method, *args, **kw):
    bus = _bus
    if bus is None:
        return None
    try:
        return getattr(bus, _method)(*args, **kw)
    except Exception as exc:  # noqa: BLE001 - the page must never break the install
        ui_error(exc)
        return None


def emit(type_, **data):
    return _call("emit", type_, **data)


def log(line):
    if _bus is None:
        return None
    return _call("emit", "log", line=str(line))


def activity(text):
    return _call("emit", "activity", text=text)


def step(step_id, state, note=None):
    return _call("step", step_id, state, note)


def item_begin(item_id, name, total, what=None, source=None, note=None):
    return _call("item_begin", item_id, name, total, what=what, source=source, note=note)


def item_note(note, source=None, activity=None):
    return _call("item_note", note, source=source, activity=activity)


def add_bytes(n):
    if _bus is None:
        return None
    return _call("add_bytes", n)


def item_end(state, note=None, item_id=None):
    return _call("item_end", state, note=note, item_id=item_id)


def sub(sub_id, state, label=None, note=None, step="setup"):
    return _call("sub", sub_id, state, label=label, note=note, step=step)


def check(name, result, title, plain, reason):
    return _call("emit", "check", name=name, result=result, title=title, plain=plain, reason=reason)


def count(step, label, done, total, current=None):
    """Countable work (contract 10h): packages installed, Ollama blobs, doctor checks, self-test checks."""
    return _call("emit", "count", step=step, label=label, done=done, total=total, current=current)


def waiting(step, text):
    """An indeterminate wait, in plain words; the view counts the seconds itself (contract 10h)."""
    return _call("emit", "waiting", step=step, text=text)


def service(name, state, detail=None):
    """One service row: Ollama, Avatar backend, Gateway or Web edge; waiting|starting|loading|ready|failed|stopped."""
    return _call("emit", "service", name=name, state=state, detail=detail)


def launch(student_url, kiosk_url, token_file=None, prof_base=None, foreground=False, preview_token=None, note=None):
    return _call("launch", student_url, kiosk_url, token_file=token_file, prof_base=prof_base,
                 foreground=foreground, preview_token=preview_token, note=note)


def final(state, title, reason="", report=None, exit_code=None, eject=None, focus=None):
    return _call("final", state, title, reason=reason, report=report, exit_code=exit_code, eject=eject, focus=focus)


def fail_working(note, also=()):
    """An error stopped the run: the newest working step turns red with the reason, older working
    steps are marked as stopped before they finished, and `also` steps are marked skipped."""
    bus = _bus
    if bus is None:
        return
    try:
        working = [s for s in STEP_IDS if bus.steps.get(s) == "working"]
        for s in working[:-1]:
            bus.step(s, "failed", "stopped before it finished")
        if working:
            bus.step(working[-1], "failed", note)
        for s in also:
            if bus.steps.get(s) == "waiting":
                bus.step(s, "skipped", None)
    except Exception as exc:  # noqa: BLE001
        ui_error(exc)


def skip_waiting(steps, note):
    bus = _bus
    if bus is None:
        return
    try:
        for s in steps:
            if bus.steps.get(s) in ("waiting", "working"):
                bus.step(s, "skipped", note)
    except Exception as exc:  # noqa: BLE001
        ui_error(exc)


def step_state(step_id):
    bus = _bus
    return bus.steps.get(step_id) if bus is not None else None


class substep:
    """with events.substep("env", "Settings file"): ...  -> working, then done (or failed on an error).
    The body's own exceptions always pass through unchanged."""

    def __init__(self, sub_id, label, note=None, activity_text=None, dry=False):
        self.sub_id, self.label, self.note, self.activity_text = sub_id, label, note, activity_text
        self.dry = dry

    def __enter__(self):
        sub(self.sub_id, "working", label=self.label, note=self.note)
        activity(self.activity_text or self.label)
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            sub(self.sub_id, "dry" if self.dry else "done", note="dry run: shown, not done" if self.dry else None)
        elif issubclass(exc_type, Exception):
            sub(self.sub_id, "failed", note=str(exc)[:240])
        return False
