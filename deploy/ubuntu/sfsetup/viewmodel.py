"""The /view snapshot (contract 10h, schema 1): the bus history reduced once, in Python, for the app windows.

The windows (uiwindow_gtk.py, later the Rust one) are thin renderers: they poll GET /view?k= and draw what
this module says. The HTML page keeps reading the raw events and is not changed by this module.

Rules this module keeps:
- Stdlib only, Python 3.8 and newer, no sfsetup imports (the window process never imports it, uiserver does).
- Never invents a number. Anything that is not known from an event is null: no guessed totals, no guessed
  times, a percent only from the fixed step shares below and counted work.
- Times come from the event times (seconds since the run started, `t`), and `now` is the bus clock.
- Tolerates events it does not know and the absence of the newer ones (count, waiting, service, selftest,
  and the step id selftest).
"""
import json
import re

SCHEMA = 1
LOG_LINES = 30
STALL_S = 60
STEP_ORDER = ("check", "plan", "copy", "setup", "owner", "health", "selftest", "launch")
# Fixed step shares of the overall percent (they add up to 100 with every step present; a run without the
# self-test step uses the same shares over the steps it has). They follow how long each step took in the
# 2026-10-14 rehearsal runs: copying is about half of a fresh install, building the Python environments is
# the next biggest, then the health check and the self-test (models load in both). Inside a working step the
# share fills only from counted work: bytes copied and checked for copy, setup parts finished for setup,
# `count` events (done of total) for any step that sends them, self-test checks done of total. A step with
# nothing countable adds nothing until it is done, so the percent can pause but never runs ahead.
WEIGHTS = {"check": 3, "plan": 3, "copy": 48, "setup": 20, "owner": 2, "health": 10, "selftest": 9, "launch": 5}
BASIS = ("fixed step shares (copy 48, setup 20, health 10, self-test 9, the rest 13); "
         "copying fills by bytes checked, the other steps by counted parts")
STEP_TEXT = {
    "check": ("Check this box", "Reads the graphics card, Ubuntu version, disk space and network. Changes nothing."),
    "plan": ("Review the plan", "Shows what is added and the space it takes. Nothing is written before Install."),
    "copy": ("Copy and check every file", "Copies each part from the stick and checks its fingerprint."),
    "setup": ("Set up the software", "Python environments, Ollama, the avatar and voice data, the services."),
    "owner": ("Ask the box owner", "Only if a system step is missing. Lists the exact commands."),
    "health": ("Health check", "Tests the graphics card, language model, voice, speech recognition and web page."),
    "selftest": ("Self-test", "A short exam runs by itself with no one watching: the avatar speaks, answers are "
                              "typed in, the voice and video are measured."),
    "launch": ("Start SprintForge", "Starts the exam and shows the links."),
}
SERVICES = ("Ollama", "Avatar backend", "Gateway", "Web edge")
SERVICE_ALIASES = {"ollama": "Ollama", "sf-ollama": "Ollama", "backend": "Avatar backend",
                   "sf-backend": "Avatar backend", "avatar backend": "Avatar backend", "avatar": "Avatar backend",
                   "gateway": "Gateway", "sf-gateway": "Gateway", "edge": "Web edge", "sf-edge": "Web edge",
                   "web edge": "Web edge"}
SERVICE_STATES = ("waiting", "starting", "loading", "ready", "failed", "stopped")
FINAL_STATES = {"ok": "complete", "complete": "complete", "finished": "complete", "pending": "pending",
                "failed": "failed", "selftest-failed": "selftest-failed", "stopped": "stopped", "dry": "dry"}
# the self-test's named checks (contract 10g pass bar), in words for the window; unknown names show as sent
SELFTEST_TITLES = {
    "live_status": "Services ready",
    "setup_avatar": "Avatar chosen",
    "offer_video": "Video connected",
    "exam_start": "Exam started",
    "first_question": "First question spoken",
    "typed_answers": "Answers answered",
    "exam_end": "Exam ended",
    "video_rate": "Video smooth enough",
    # older sample names (preview), same checks
    "answer_1": "First answer answered",
    "answer_2": "Second answer answered",
    "end_and_fps": "Exam ended, video rate measured",
}
ST_STATES = {"ok": "ok", "pass": "ok", "passed": "ok", "true": "ok", "fail": "fail", "failed": "fail",
             "false": "fail", "running": "running", "working": "running", "waiting": "waiting",
             "not-run": "not-run", "skipped": "not-run", "warn": "warn", "warning": "warn", "slow": "warn"}
_TOKEN = re.compile(r"(token=)[^\s&\"'<>]+")


def scrub(text):
    text = "" if text is None else str(text)
    return _TOKEN.sub(r"\1<hidden>", text) if "token=" in text else text


def gb(n):
    """The page's own sizes (uipage.js gb()): decimal units, one decimal for GB."""
    n = float(n or 0)
    if n >= 1e9:
        return "%.1f GB" % (n / 1e9)
    if n >= 1e6:
        return "%d MB" % round(n / 1e6)
    if n >= 1e3:
        return "%d KB" % round(n / 1e3)
    return "%d B" % n


def clock(sec):
    sec = max(0, int(sec or 0))
    if sec < 60:
        return "%d s" % sec
    m, s = divmod(sec, 60)
    if m < 60:
        return "%d min %d s" % (m, s)
    h, m = divmod(m, 60)
    return "%d h %d min" % (h, m)


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None          # NaN is unknown


def _secs(a, b):
    if a is None or b is None:
        return None
    return max(0, int(b - a))


class _State:
    def __init__(self):
        self.meta = {}
        self.steps = {s: {"state": "waiting", "note": None, "start": None, "end": None} for s in STEP_ORDER}
        self.seen_selftest_step = False
        self.items, self.item_order = {}, []
        self.subs, self.sub_order = {}, []
        self.plan = None
        self.ask = None
        self.answer = None
        self.owner = None
        self.checks, self.check_order = {}, []
        self.services = {}
        self.selftest = None
        self.counts = {}                  # step -> the newest count event of that step
        self.count_start = {}             # (step, label) -> t of the first count of it
        self.waiting = None
        self.bar_src = None               # the newest count, waiting or copy-bytes event: it leads the Now bar
        self.sub_part = {}                # setup part id -> the best count fraction seen while it ran
        self.activity = None
        self.launch = None
        self.final = None
        self.logs = []
        self.samples = []                 # (t, bytes copied so far) for the copy rate
        self.copy_done = 0
        self.last_t = None
        self.seq = 0

    # ---------------------------------------------------------------------------- one event
    def apply(self, ev):
        kind = ev.get("type")
        t = _num(ev.get("t"))
        self.seq = max(self.seq, _int(ev.get("seq")) or 0)
        if t is not None and kind not in ("tick",):
            self.last_t = t if self.last_t is None else max(self.last_t, t)
        fn = getattr(self, "_ev_" + str(kind), None)
        if fn is not None:
            fn(ev, t)

    def _ev_meta(self, ev, t):
        for k, v in ev.items():
            if k not in ("seq", "t", "type"):
                self.meta[k] = v

    def _ev_step(self, ev, t):
        sid = ev.get("id")
        if sid not in self.steps:
            return
        if sid == "selftest":
            self.seen_selftest_step = True
        st = self.steps[sid]
        state = ev.get("state")
        if state == "working":
            if st["start"] is None:
                st["start"] = t
            st["end"] = None
        elif state in ("done", "failed", "skipped", "attention"):
            if st["start"] is None:
                st["start"] = t
            st["end"] = t
        st["state"] = state
        if ev.get("note") is not None:
            st["note"] = ev.get("note")
        if state != "working":
            if self.waiting is not None and self.waiting.get("step") == sid:
                self.waiting = None
            if self.bar_src is not None and self.bar_src.get("step") == sid:
                self.bar_src = None

    def _ev_activity(self, ev, t):
        self.activity = {"text": ev.get("text"), "t": t, "seq": ev.get("seq")}

    def _ev_waiting(self, ev, t):
        self.waiting = {"step": ev.get("step"), "text": ev.get("text"), "t": t, "seq": ev.get("seq"),
                        "last_time_s": _int(ev.get("last_time_s"))}
        self.bar_src = dict(self.waiting, kind="waiting")

    def _ev_count(self, ev, t):
        step = ev.get("step")
        key = (step, ev.get("label"))
        if key not in self.count_start:
            self.count_start[key] = t
        self.counts[step] = {"label": ev.get("label"), "done": _int(ev.get("done")), "total": _int(ev.get("total")),
                             "current": ev.get("current"), "t": t, "seq": ev.get("seq"),
                             "start": self.count_start[key], "last_time_s": _int(ev.get("last_time_s"))}
        if self.waiting is not None and self.waiting.get("step") == step:
            self.waiting = None
        self.bar_src = dict(self.counts[step], kind="count", step=step)
        rec = self.counts[step]
        if step == "setup" and rec["total"]:
            running = [i for i in self.sub_order if self.subs[i].get("state") == "working"]
            if running:                   # the running part's best count so far (a new count at 0 never regresses)
                frac = max(0.0, min(1.0, (rec["done"] or 0) / float(rec["total"])))
                self.sub_part[running[-1]] = max(self.sub_part.get(running[-1], 0.0), frac)

    def _ev_log(self, ev, t):
        self.logs.append(scrub(ev.get("line")))
        if len(self.logs) > LOG_LINES:
            del self.logs[:-LOG_LINES]

    def _ev_plan(self, ev, t):
        self.plan = ev
        for row in ev.get("items") or []:
            if row.get("action") not in ("add", "update"):
                continue
            it = self._item(row.get("id"))
            it["name"] = it.get("name") or row.get("name")
            it["total"] = it.get("total") or row.get("bytes")
        for s in ev.get("setup_steps") or []:
            sub = self._sub(s.get("id"))
            sub["label"] = sub.get("label") or s.get("label")

    def _item(self, iid):
        if iid not in self.items:
            self.items[iid] = {"id": iid, "done": 0, "state": "waiting", "name": None, "total": None, "note": None}
            self.item_order.append(iid)
        return self.items[iid]

    def _sub(self, sid):
        if sid not in self.subs:
            self.subs[sid] = {"id": sid, "state": "waiting", "label": None, "note": None, "start": None, "end": None}
            self.sub_order.append(sid)
        return self.subs[sid]

    def _ev_item(self, ev, t):
        it = self._item(ev.get("id"))
        for k in ("name", "total", "state", "note"):
            if ev.get(k) is not None:
                it[k] = ev.get(k)
        if ev.get("state") == "working" and it.get("start") is None:
            it["start"] = t

    def _ev_progress(self, ev, t):
        it = self._item(ev.get("id"))
        total = _int(it.get("total"))
        before = min(_int(it.get("done")) or 0, total if total else float("inf"))
        it["done"] = _int(ev.get("done")) or 0
        if ev.get("total"):
            it["total"] = _int(ev.get("total"))
        total = _int(it.get("total"))
        self.copy_done += min(it["done"], total if total else float("inf")) - before
        self.bar_src = {"kind": "bytes", "step": "copy", "seq": ev.get("seq")}
        if t is not None:
            self.samples.append((t, self.copy_done))
            while len(self.samples) > 2 and t - self.samples[0][0] > 30:
                self.samples.pop(0)

    def _ev_sub(self, ev, t):
        sub = self._sub(ev.get("id"))
        for k in ("label", "state", "note"):
            if ev.get(k) is not None:
                sub[k] = ev.get(k)
        if ev.get("state") == "working" and sub["start"] is None:
            sub["start"] = t
        if ev.get("state") in ("done", "failed", "skipped", "dry"):
            sub["end"] = t

    def _ev_ask(self, ev, t):
        self.ask = ev
        self.answer = None

    def _ev_answer(self, ev, t):
        self.answer = ev

    def _ev_owner(self, ev, t):
        self.owner = ev

    def _ev_check(self, ev, t):
        name = ev.get("name")
        if name not in self.checks:
            self.check_order.append(name)
        self.checks[name] = ev

    def _ev_service(self, ev, t):
        raw = str(ev.get("name") or "")
        name = SERVICE_ALIASES.get(raw.lower(), raw if raw in SERVICES else None)
        if name is None:
            return
        state = ev.get("state") if ev.get("state") in SERVICE_STATES else "starting"
        rec = self.services.setdefault(name, {"state": "waiting", "detail": None, "start": None, "end": None})
        if state in ("starting", "loading") and rec["start"] is None:
            rec["start"] = t
        if state in ("ready", "failed", "stopped"):
            if rec["start"] is None:
                rec["start"] = t
            rec["end"] = t
        elif state in ("starting", "loading"):
            rec["end"] = None
        rec["state"] = state
        rec["detail"] = ev.get("detail")

    def _ev_selftest(self, ev, t):
        data = {k: v for k, v in ev.items() if k not in ("seq", "t", "type")}
        line = data.get("line")
        if isinstance(line, str) and line.strip().startswith("{"):
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    data.update(parsed)
            except ValueError:
                pass
        st = self.selftest
        if st is None:
            st = self.selftest = {"done": None, "total": None, "fps": None, "frames": None, "audio_level": None,
                                  "checks": [], "_idx": {}, "warnings": []}
        if isinstance(data.get("warnings"), list):
            st["warnings"] = [scrub(w) for w in data["warnings"] if w]
        for k, conv in (("done", _int), ("total", _int), ("frames", _int), ("fps", _num), ("audio_level", _num)):
            if data.get(k) is not None:
                st[k] = conv(data.get(k))
        rows = data.get("checks") if isinstance(data.get("checks"), list) else []
        if data.get("check") is not None or (data.get("name") is not None and not rows):
            rows = rows + [{"name": data.get("check") or data.get("name"),
                            "state": data.get("state", data.get("ok")), "detail": data.get("detail")}]
        for row in rows:
            if not isinstance(row, dict) or row.get("name") is None:
                continue
            raw = row.get("state", row.get("ok"))
            state = ST_STATES.get(str(raw).lower(), "running") if raw is not None else "running"
            name = str(row.get("name"))
            if name not in st["_idx"]:
                st["_idx"][name] = len(st["checks"])
                st["checks"].append({"name": name, "state": state, "detail": None,
                                     "title": SELFTEST_TITLES.get(name, name)})
            rec = st["checks"][st["_idx"][name]]
            rec["state"] = state
            if row.get("detail") is not None:
                rec["detail"] = scrub(row.get("detail"))

    def _ev_launch(self, ev, t):
        self.launch = ev

    def _ev_final(self, ev, t):
        if self.final is None:
            self.final = ev


# -------------------------------------------------------------------------------- the snapshot
def build(history, now=None, mode=None, started_utc=None, step_ids=None):
    """Reduce `history` (the bus events, oldest first) to the schema-1 snapshot.

    now: the bus clock in seconds (bus.now()); elapsed and stall times are null without it.
    mode: "live", "preview" or "replay"; by default "preview" when the meta event says so, else "live".
    step_ids: the bus's STEP_IDS; the selftest row appears when it is listed there or a selftest step event came.
    """
    s = _State()
    for ev in history or []:
        if isinstance(ev, dict):
            try:
                s.apply(ev)
            except Exception:  # noqa: BLE001 - one odd event never breaks the view
                continue
    now = _num(now)
    ids = [i for i in STEP_ORDER if i != "selftest" or s.seen_selftest_step or "selftest" in (step_ids or ())]
    if mode is None:
        mode = "preview" if s.meta.get("preview") else "live"
    return {
        "schema": SCHEMA,
        "seq": s.seq,
        "mode": mode,
        "box": s.meta.get("box"),
        "app_version": s.meta.get("app_version") or (s.plan or {}).get("app_version"),
        "started_utc": started_utc,
        "overall": _overall(s, ids),
        "now": _now(s, now),
        "steps": _steps(s, ids, now),
        "services": _services(s, now),
        "checks": [_check(s.checks[n]) for n in s.check_order],
        "selftest": _selftest(s),
        "plan": _plan(s),
        "question": _question(s),
        "log": list(s.logs),
        "final": _final(s),
        "links": _links(s),
        # additions the windows also draw (not in the schema list; null or empty when they do not apply)
        "copy": _copy(s),
        "subs": [{"label": scrub(x.get("label") or x["id"]), "state": x.get("state"), "note": scrub(x["note"])
                  if x.get("note") is not None else None} for x in (s.subs[i] for i in s.sub_order)],
        "owner": _owner(s),
        "preview_note": s.meta.get("preview_note"),
    }


def _copy_totals(s):
    done = total = 0
    for iid in s.item_order:
        it = s.items[iid]
        t = _int(it.get("total")) or 0
        total += t
        done += t if it.get("state") in ("done", "kept") else min(_int(it.get("done")) or 0, t)
    return done, total


def _copy(s):
    if not s.item_order:
        return None
    done, total = _copy_totals(s)
    verified = sum(1 for i in s.item_order if s.items[i].get("state") in ("done", "kept"))
    cur = [s.items[i] for i in s.item_order if s.items[i].get("state") == "working"]
    return {"done_bytes": done, "total_bytes": total, "parts_done": verified, "parts_total": len(s.item_order),
            "current": scrub(cur[-1].get("name") or cur[-1]["id"]) if cur else None,
            "current_note": scrub(cur[-1].get("note")) if cur and cur[-1].get("note") else None}


def _step_fraction(s, sid):
    """How much of a working step is done, from counted work only; None when nothing is countable.
    Copy is bytes only (a `count` with step copy moves the bar, never the percent). Setup is its parts done,
    plus the running part's own count (done of total) as a share of one part, so a new count starting at 0
    never pulls the percent back."""
    if sid == "copy":
        done, total = _copy_totals(s)
        return min(1.0, done / float(total)) if total else None
    c = s.counts.get(sid)
    part = None
    if c and c.get("total"):
        part = max(0.0, min(1.0, (c.get("done") or 0) / float(c["total"])))
    if sid == "setup" and s.sub_order:
        n = float(len(s.sub_order))
        done = sum(1 for i in s.sub_order if s.subs[i].get("state") in ("done", "dry", "skipped"))
        running = [i for i in s.sub_order if s.subs[i].get("state") == "working"]
        extra = min(0.99, max(s.sub_part.get(i, 0.0) for i in running)) if running and done < n else 0.0
        return min(1.0, (done + extra) / n)
    if part is not None:
        return part
    if sid == "selftest" and s.selftest and s.selftest.get("total"):
        return max(0.0, min(1.0, (s.selftest.get("done") or 0) / float(s.selftest["total"])))
    return None


def _overall(s, ids):
    if not any(s.steps[i]["state"] != "waiting" for i in ids):
        return {"percent": None if s.seq == 0 else 0, "basis": BASIS}
    if s.final is not None and FINAL_STATES.get(s.final.get("state")) in ("complete", "dry"):
        return {"percent": 100, "basis": BASIS}
    if s.final is not None and FINAL_STATES.get(s.final.get("state")) == "pending" and s.launch is not None:
        return {"percent": 100, "basis": BASIS}
    total_w = float(sum(WEIGHTS[i] for i in ids))
    got = 0.0
    for i in ids:
        st = s.steps[i]["state"]
        if st in ("done", "skipped", "attention"):
            got += WEIGHTS[i]
        elif st == "working":
            frac = _step_fraction(s, i)
            got += WEIGHTS[i] * (frac or 0.0)
    return {"percent": int(max(0, min(99, got * 100.0 / total_w))), "basis": BASIS}


def _eta(s):
    if s.steps["copy"]["state"] != "working" or len(s.samples) < 2:
        return None
    (ta, ba), (tb, bb) = s.samples[0], s.samples[-1]
    dt, db = tb - ta, bb - ba
    done, total = _copy_totals(s)
    if dt < 4 or db <= 0 or not total:
        return None
    rate = db / dt
    left = (total - done) / rate
    mins = int(-(-left // 60))
    lt = "under a minute" if left < 50 else ("about a minute" if mins <= 1 else "about %d minutes" % mins)
    return "Copying: %s of %s checked, %s left for the files (%s per second)." % (gb(done), gb(total), lt, gb(rate))


def _working_step(s):
    for i in STEP_ORDER:
        if s.steps[i]["state"] == "working":
            return i
    return None


def _now(s, now):
    asking = s.ask is not None and s.answer is None
    stalled = None
    if s.final is None and not asking and now is not None and s.last_t is not None:
        quiet = int(now - s.last_t)
        stalled = quiet if quiet >= STALL_S else None
    src = s.bar_src
    if src is not None and src["kind"] == "count" and src.get("total") and (src.get("done") or 0) >= src["total"] \
            and s.activity is not None and (s.activity.get("seq") or 0) > (src.get("seq") or 0):
        src = None                        # a finished count, and the run has moved on: no stale full bar
    if s.final is not None:
        text = s.final.get("title") or "Finished"
    elif asking:
        text = "Waiting for Install or Cancel (here or in the terminal)"
    else:
        cands = [x for x in (s.activity, s.waiting) if x and x.get("text")]
        if src is not None and src["kind"] == "count" and src.get("label"):
            cands.append({"text": src["label"], "seq": src.get("seq")})
        text = max(cands, key=lambda x: x.get("seq") or 0)["text"] if cands else "Starting"
    bar = {"kind": "none", "value": None, "label": None, "elapsed_s": 0, "last_time_s": None}
    detail = None
    cur = _working_step(s)
    if s.final is None and not asking and src is not None and src["kind"] in ("count", "waiting"):
        # the newest count or waiting event leads the Now bar (the install sends them for setup, the doctor
        # and the self-test while copy may still be open)
        if src["kind"] == "count" and src.get("total"):
            done, total = src.get("done") or 0, src["total"]
            label = "%d of %d" % (done, total)
            if src.get("current"):
                label += ": %s" % scrub(src["current"])
            bar = {"kind": "determinate", "value": round(max(0.0, min(1.0, done / float(total))), 4),
                   "label": label, "elapsed_s": _secs(src.get("start"), now) or 0,
                   "last_time_s": src.get("last_time_s")}
        else:
            bar = {"kind": "indeterminate", "value": None, "label": None,
                   "elapsed_s": _secs(src.get("start", src.get("t")), now) or 0,
                   "last_time_s": src.get("last_time_s")}
    elif s.final is None and not asking and cur is not None:
        st = s.steps[cur]
        count = s.counts.get(cur)
        if cur == "selftest" and s.selftest and s.selftest.get("total"):
            done, total = s.selftest.get("done") or 0, s.selftest["total"]
            detail = "Self-test checks done: %d of %d" % (done, total)
            if s.selftest.get("frames") is not None:
                detail += ". Video frames received: %d" % s.selftest["frames"]
                if s.selftest.get("fps") is not None:
                    detail += ", %.1f per second" % s.selftest["fps"]
            bar = {"kind": "determinate", "value": round(max(0.0, min(1.0, done / float(total))), 4),
                   "label": None, "elapsed_s": _secs(st["start"], now) or 0,
                   "last_time_s": None}
        elif cur == "copy" and s.item_order:
            done, total = _copy_totals(s)
            bar = {"kind": "determinate" if total else "indeterminate",
                   "value": round(min(1.0, done / float(total)), 4) if total else None,
                   "label": "%s of %s" % (gb(done), gb(total)) if total else None,
                   "elapsed_s": _secs(st["start"], now) or 0, "last_time_s": None}
            detail = _eta(s)
        else:
            bar = {"kind": "indeterminate", "value": None, "label": None,
                   "elapsed_s": _secs(st["start"], now) or 0, "last_time_s": None}
    return {"text": scrub(text), "detail": detail, "bar": bar, "stalled_s": stalled}


def _steps(s, ids, now):
    out = []
    for i in ids:
        st = s.steps[i]
        title, plain = STEP_TEXT[i]
        end = st["end"] if st["end"] is not None else (now if st["state"] == "working" else None)
        out.append({"id": i, "title": title, "plain": plain, "state": st["state"] or "waiting",
                    "note": scrub(st["note"]) if st["note"] is not None else None,
                    "elapsed_s": _secs(st["start"], end)})
    return out


def _services(s, now):
    if not s.services:
        return []
    out = []
    for name in SERVICES:
        rec = s.services.get(name)
        if rec is None:
            out.append({"name": name, "state": "waiting", "detail": None, "elapsed_s": None})
            continue
        end = rec["end"] if rec["end"] is not None else now
        out.append({"name": name, "state": rec["state"], "detail": scrub(rec["detail"]) if rec["detail"] else None,
                    "elapsed_s": _secs(rec["start"], end)})
    return out


def _check(ev):
    result = str(ev.get("result") or "").upper()
    return {"name": ev.get("name"), "result": result if result in ("PASS", "FAIL", "WARN", "SKIP") else "WARN",
            "reason": scrub(ev.get("reason") or ""), "title": ev.get("title") or ev.get("name"),
            "plain": ev.get("plain")}


def _selftest(s):
    st = s.selftest
    if st is None:
        return None
    checks = [dict(c) for c in st["checks"]]
    done = st["done"]
    if done is None and checks:
        done = sum(1 for c in checks if c["state"] in ("ok", "fail", "warn"))
    return {"done": done, "total": st["total"], "fps": st["fps"], "frames": st["frames"],
            "audio_level": None if st["audio_level"] is None else max(0.0, min(1.0, st["audio_level"])),
            "checks": checks, "warnings": list(st["warnings"])}


def _plan(s):
    p = s.plan
    if p is None:
        return None
    acts = {"add": "ADD", "update": "ADD", "keep": "KEEP", "skip": "SKIP"}
    items = []
    for r in p.get("items") or []:
        items.append({"act": acts.get(r.get("action"), str(r.get("action") or "").upper()), "name": r.get("name"),
                      "size": gb(r.get("bytes")), "note": r.get("source_text") or None})
    sp = p.get("space") or {}
    n = (p.get("counts") or {}).get("add") or 0
    if n:
        space = "Setup will add %d part%s to %s: about %s once installed." % (
            n, "" if n == 1 else "s", p.get("sf_home") or "~/sprintforge", gb(sp.get("add")))
    else:
        space = "Everything is already installed in %s. Nothing to add." % (p.get("sf_home") or "~/sprintforge")
    if sp.get("limit") and sp.get("left_after") is not None:
        space += " The team keeps %s free of its %s." % (gb(sp.get("left_after")), gb(sp.get("limit")))
    if sp.get("problems"):
        space += " This does not fit: " + " ".join(sp["problems"])
    words = {"ok": "already done", "owner": "for the box owner", "setup": "setup does it", "skip": "not needed"}
    roots = []
    for r in p.get("root") or []:
        line = "%s: %s" % (r.get("title"), r.get("reason")) if r.get("reason") else str(r.get("title"))
        if r.get("state") in words:
            line += " (%s)" % words[r["state"]]
        roots.append(line)
    return {"items": items, "space": space, "root_steps": roots}


def _question(s):
    if s.ask is None:
        return None
    ans = s.answer
    auto = _num(s.ask.get("auto_after"))
    return {"id": s.ask.get("id") or "plan", "text": s.ask.get("question") or "Install SprintForge as planned?",
            "answered": None if ans is None else bool(ans.get("approve")),
            "auto_after_s": None if auto is None else int(round(auto)),
            "answered_by": None if ans is None else ans.get("source")}


def _final(s):
    f = s.final
    if f is None:
        return None
    # a passing self-test can still carry warnings (a slow turn): from the final event or the self-test lines
    warns = [scrub(w) for w in (f.get("warnings") if isinstance(f.get("warnings"), list) else []) if w]
    if not warns and s.selftest:
        warns = list(s.selftest.get("warnings") or [])
    return {"state": FINAL_STATES.get(f.get("state"), "failed"), "title": f.get("title") or "",
            "reason": scrub(f.get("reason") or ""), "report": f.get("report"), "eject": f.get("eject"),
            "exit_code": _int(f.get("exit_code")), "warnings": warns}


def _links(s):
    L = s.launch
    if L is None:
        return None
    return {"kiosk": L.get("kiosk_url"), "student": L.get("student_url"),
            "prof_available": bool(L.get("prof_available")), "foreground": bool(L.get("foreground")),
            "note": L.get("note")}


def _owner(s):
    o = s.owner
    if not o or not o.get("pending"):
        return None
    return {"owner": o.get("owner"), "resume": o.get("resume"),
            "pending": [{"title": p.get("title") or p.get("step"), "commands": list(p.get("commands") or [])}
                        for p in o["pending"]]}


def snapshot(bus, mode=None, started_utc=None, step_ids=None):
    """The snapshot of a live bus (events.Bus)."""
    return build(bus.since(0), now=bus.now(), mode=mode, started_utc=started_utc, step_ids=step_ids)
