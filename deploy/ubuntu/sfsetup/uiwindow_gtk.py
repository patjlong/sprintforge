"""The setup window as a native GTK 3 app (contract 10h). Run by uiserver as

    SF_SETUP_UI_URL=http://127.0.0.1:<port>/?k=<key> python3 -m sfsetup.uiwindow_gtk

with the box's own python3 (python3-gi). The key only ever travels in the environment, never on argv.

It is a thin renderer: a background thread polls GET /view every 300 ms (viewmodel.py makes the snapshot) and
hands it to the GTK main loop with GLib.idle_add. It posts /answer (Install or Cancel) and /close, and asks
GET /prof only when the professor-link button is clicked; that link is shown with a Copy button and never
printed or logged. It is its own process: closing it or a crash in it never stops the install, which goes on
in the terminal.

Optional environment:
  SF_SETUP_SCREENS_DIR  save a PNG of the window each time the active step changes and at the end
                        (<nn>-<step>.png), so the stick brings its own screenshots back to the laptop
  SF_SETUP_UI_READY     a file to create once the window is on screen (uiserver waits for it)

Exit codes: 0 closed, 3 GTK 3 is not available (the caller opens the browser instead), 4 no display could be
opened, 5 SF_SETUP_UI_URL is missing or not a setup link.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import warnings
from urllib.parse import parse_qs, urlsplit

APP_ID = "sprintforge-setup"
TITLE = "SprintForge Setup"
POLL_S = 0.3
HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "sprintforge.png")
NARROW_W = 900

STATE_WORDS = {"waiting": "Waiting", "working": "Working", "done": "Done", "attention": "Needs attention",
               "skipped": "Skipped", "failed": "Stopped here"}
CHECK_CHIPS = {"PASS": ("ok", "done", "OK"), "WARN": ("warn", "attention", "Look"),
               "FAIL": ("fail", "failed", "Problem"), "SKIP": ("skip", "skipped", "Not needed")}
SUB_WORDS = {"waiting": "Waiting", "working": "Working", "done": "Done", "failed": "Problem", "skipped": "Skipped",
             "dry": "Would do"}
SERVICE_CHIPS = {"waiting": ("info", "waiting", "Waiting"), "starting": ("setup", "working", "Starting"),
                 "loading": ("setup", "working", "Loading"), "ready": ("ok", "done", "Ready"),
                 "failed": ("fail", "failed", "Failed"), "stopped": ("skip", "skipped", "Stopped")}
ST_CHIPS = {"waiting": ("info", "waiting", "Waiting"), "running": ("setup", "working", "Running"),
            "ok": ("ok", "done", "OK"), "fail": ("fail", "failed", "Problem"), "not-run": ("skip", "skipped", "Not run"),
            "warn": ("warn", "attention", "Slow")}
ACT_CHIPS = {"ADD": ("setup", "Add"), "KEEP": ("ok", "Already there"), "SKIP": ("skip", "Left out")}
ICON_GLYPHS = {"done": "\u2713", "failed": "\u2715", "attention": "!", "skipped": "-"}

CSS = b"""
window, .bg { background-color: #120e24; color: #f4f1fc; }
headerbar { background-image: none; background-color: #1d1740; border: none; border-bottom: 1px solid #3d3470;
  box-shadow: none; color: #f4f1fc; min-height: 38px; padding: 0 8px; }
headerbar .title { color: #f4f1fc; font-weight: 700; }
headerbar button { background-image: none; background-color: transparent; border: none; box-shadow: none;
  color: #f4f1fc; padding: 4px; min-height: 24px; min-width: 24px; }
headerbar button:hover { background-color: #2f2763; }
.header { background-color: #1d1740; border-bottom: 1px solid #3d3470; padding: 14px 22px 16px 22px; }
.apptitle { font-size: 22px; font-weight: 800; color: #f4f1fc; }
.appsub { font-size: 14px; color: #cfc7e8; }
.pct { font-size: 30px; font-weight: 800; color: #e3d2a0; }
.pctlbl { font-size: 12px; color: #cfc7e8; }
.preview { background-color: #33280f; color: #f5c26b; border-bottom: 1px solid #7a6232; padding: 8px 22px;
  font-size: 13px; }
.card { background-color: #1d1740; border: 1px solid #3d3470; border-radius: 12px; padding: 14px 18px; }
.now-title { font-size: 17px; font-weight: 700; color: #f4f1fc; }
.soft { color: #cfc7e8; }
.small { font-size: 13px; }
.stall { color: #f5c26b; font-size: 13px; }
.gold { color: #e3d2a0; }
.okc { color: #4ade80; }
.failc { color: #fb7f96; }
.amberc { color: #f5c26b; }
progressbar trough { background-color: #2a2350; background-image: none; border: none; border-radius: 6px;
  min-height: 10px; }
progressbar progress { background-color: #cbb677; background-image: none; border: none; border-radius: 6px;
  min-height: 10px; }
progressbar.big trough, progressbar.big progress { min-height: 12px; }
progressbar.ok progress { background-color: #4ade80; }
progressbar.fail progress { background-color: #fb7f96; }
.stepscol { background-color: #161131; border-right: 1px solid #2c2459; padding: 10px 8px; }
.steplist-title { font-size: 12px; font-weight: 700; color: #cfc7e8; padding: 2px 10px 6px 10px; }
.step { padding: 8px 10px; border-radius: 10px; }
.step.focus { background-color: #251e50; box-shadow: inset 3px 0 0 #cbb677; }
.st-title { font-size: 15px; font-weight: 700; color: #f4f1fc; }
.step.skipped .st-title, .step.waiting .st-title { color: #cfc7e8; }
.st-plain { font-size: 12px; color: #cfc7e8; }
.st-state { font-size: 12px; font-weight: 700; color: #cfc7e8; }
.st-state.working { color: #e3d2a0; }
.st-state.done { color: #4ade80; }
.st-state.attention { color: #f5c26b; }
.st-state.failed { color: #fb7f96; }
.elapsed { font-size: 12px; color: #cfc7e8; font-family: "Ubuntu Mono", "DejaVu Sans Mono", monospace; }
.sicon { min-width: 24px; min-height: 24px; border-radius: 14px; border: 2px solid #4a4080;
  background-color: #1d1740; color: #cfc7e8; font-weight: 800; font-size: 12px; }
.sicon.working { border-color: #cbb677; color: #e3d2a0; background-color: #2a2350; }
.sicon.done { border-color: #4ade80; background-color: #13301f; color: #4ade80; }
.sicon.attention { border-color: #f5c26b; background-color: #33280f; color: #f5c26b; }
.sicon.failed { border-color: #fb7f96; background-color: #3a1622; color: #fb7f96; }
.sicon.skipped { border-color: #4a4080; color: #cfc7e8; }
spinner { color: #e3d2a0; }
.main { padding: 18px 22px 22px 22px; }
.kicker { font-size: 12px; font-weight: 700; color: #e3d2a0; }
.h2 { font-size: 21px; font-weight: 800; color: #f4f1fc; }
.h3 { font-size: 15px; font-weight: 700; color: #e3d2a0; }
.lead { font-size: 14px; color: #cfc7e8; }
.summary { font-size: 16px; font-weight: 700; color: #f4f1fc; }
.row { background-color: #1d1740; border: 1px solid #2c2459; border-radius: 10px; padding: 9px 12px; }
.row-title { font-size: 14px; font-weight: 700; color: #f4f1fc; }
.row-detail { font-size: 13px; color: #cfc7e8; }
.mono { font-family: "Ubuntu Mono", "DejaVu Sans Mono", "Liberation Mono", monospace; }
.cmd { background-color: #0d0a1c; border: 1px solid #3d3470; border-radius: 8px; padding: 8px 10px;
  color: #e9e4fb; font-size: 13px; }
.chip { border: 1px solid #3d3470; border-radius: 12px; padding: 2px 10px; font-size: 12px; font-weight: 700;
  color: #cfc7e8; }
.chip.ok { color: #4ade80; border-color: #2f6d47; }
.chip.warn { color: #f5c26b; border-color: #7a6232; }
.chip.fail { color: #fb7f96; border-color: #7d3446; }
.chip.setup { color: #c9b5ff; border-color: #5a4a9a; }
.chip.skip, .chip.info { color: #cfc7e8; border-color: #3d3470; }
.callout { background-color: #1d1740; border: 1px solid #3d3470; border-radius: 10px; padding: 10px 14px; }
.callout.ok { border-color: #2f6d47; }
.callout.amber { border-color: #7a6232; }
.callout.fail { border-color: #7d3446; }
.final { border-radius: 14px; padding: 16px 20px; }
.final.complete, .final.dry { background-color: #13301f; border: 1px solid #2f6d47; }
.final.pending { background-color: #33280f; border: 1px solid #7a6232; }
.final.stopped, .final.failed, .final.selftest-failed { background-color: #3a1622; border: 1px solid #7d3446; }
.final-title { font-size: 23px; font-weight: 800; color: #f4f1fc; }
.final-reason { font-size: 15px; color: #f4f1fc; }
.metric { font-size: 26px; font-weight: 800; color: #e3d2a0; }
.metric-lbl { font-size: 12px; color: #cfc7e8; }
button { background-image: none; background-color: #251e50; color: #f4f1fc; border: 1px solid #5a4a9a;
  border-radius: 10px; padding: 7px 16px; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none;
  font-weight: 700; }
button label { color: inherit; }
button:hover { background-color: #2f2763; border-color: #a684f0; }
button:active { background-color: #3d3470; }
button:focus { outline-color: #e3d2a0; outline-width: 2px; outline-style: solid; outline-offset: 2px; }
button.primary { background-color: #cbb677; color: #120e24; border-color: #cbb677; }
button.primary:hover { background-color: #e3d2a0; border-color: #e3d2a0; }
button.big { padding: 10px 26px; font-size: 15px; }
button:disabled { background-color: #1d1740; color: #a39bc4; border-color: #3d3470; }
expander { color: #e3d2a0; }
expander title { color: #e3d2a0; font-weight: 700; }
expander arrow { color: #e3d2a0; }
.logbox { border-top: 1px solid #3d3470; padding: 8px 22px 10px 22px; background-color: #161131; }
textview, textview text { background-color: #0d0a1c; color: #ddd6f5; }
.logview { font-family: "Ubuntu Mono", "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: 12px;
  border: 1px solid #3d3470; border-radius: 8px; }
.status { font-size: 12px; color: #cfc7e8; }
.status.live { color: #4ade80; }
.status.gone { color: #f5c26b; }
levelbar trough { background-color: #2a2350; border: none; border-radius: 5px; min-height: 10px; }
levelbar block.filled { background-color: #cbb677; border: none; border-radius: 5px; }
levelbar block.empty { background-color: #2a2350; border: none; }
scrolledwindow, viewport { background-color: transparent; border: none; }
dialog, messagedialog, messagedialog .dialog-action-area { background-color: #1d1740; color: #f4f1fc; }
"""


def clock(sec):
    sec = max(0, int(sec or 0))
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def words_s(sec):
    sec = max(0, int(sec or 0))
    if sec < 60:
        return "%d s" % sec
    m, s = divmod(sec, 60)
    return "%d min %d s" % (m, s) if m < 60 else "%d h %d min" % (m // 60, m % 60)


def parse_url(url):
    """(base, key) from SF_SETUP_UI_URL, or (None, None). Only a loopback http link is accepted."""
    try:
        parts = urlsplit(url or "")
        key = (parse_qs(parts.query).get("k") or [""])[0]
    except ValueError:
        return None, None
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or not parts.port or not key:
        return None, None
    return "http://%s:%d" % (parts.hostname, parts.port), key


class Client:
    """The keyed HTTP calls to uiserver. Nothing here prints a URL (the key and the professor link stay private)."""

    def __init__(self, base, key):
        self.base, self.key = base, key

    def _url(self, path):
        return "%s%s?k=%s" % (self.base, path, self.key)

    def get(self, path, timeout=3.0):
        with urllib.request.urlopen(self._url(path), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def post(self, path, body=None, timeout=5.0):
        data = json.dumps(body or {}).encode("utf-8")
        req = urllib.request.Request(self._url(path), data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8") or "{}")
            except ValueError:
                return exc.code, {}


def focus_of(v):
    """Which main area to show (the page's focusAuto)."""
    q = v.get("question")
    if q and q.get("answered") is None and not v.get("final"):
        return "plan"
    if v.get("final"):
        return "final"
    steps = v.get("steps") or []
    for s in steps:
        if s.get("state") == "working":
            return s["id"]
    last = "check"
    for s in steps:
        if s.get("state") != "waiting":
            last = s["id"]
    return last


def load_gtk():
    """Import GTK 3 through the system python3-gi. Returns the modules, or None when GTK 3 is not there."""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango
    except (ImportError, ValueError):
        return None
    return {"gi": gi, "Gtk": Gtk, "Gdk": Gdk, "GLib": GLib, "GdkPixbuf": GdkPixbuf, "Pango": Pango}


class Window:
    def __init__(self, mods, client, screens_dir=None, ready_path=None):
        self.m = mods
        Gtk, Gdk, GLib = mods["Gtk"], mods["Gdk"], mods["GLib"]
        self.Gtk, self.Gdk, self.GLib, self.Pango = Gtk, Gdk, GLib, mods["Pango"]
        self.client = client
        self.screens_dir = screens_dir
        self.ready_path = ready_path
        self.view = None
        self.latest = None
        self.lock = threading.Lock()
        self.scheduled = False
        self.quitting = False
        self.lost = False
        self.ever = False
        self.fails = 0
        self.main_sig = None
        self.step_ids = None
        self.step_rows = {}
        self.step_focus = None
        self.log_lines = None
        self.prof = None
        self.prof_busy = False
        self.sending = False
        self.shot_key = None
        self.shot_n = 0
        self.shot_half = set()
        self.narrow = None
        self.pulse_id = None

        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        win = self.win = Gtk.Window(title=TITLE)
        try:                              # SF_SETUP_WINDOW_SIZE=720x560: screenshots at another size
            w, h = (int(x) for x in (os.environ.get("SF_SETUP_WINDOW_SIZE") or "1000x720").lower().split("x"))
        except ValueError:
            w, h = 1000, 720
        win.set_default_size(max(720, w), max(560, h))
        win.set_size_request(720, 560)
        win.set_position(Gtk.WindowPosition.CENTER)
        self.pixbuf = self._icon(64)
        if self.pixbuf is not None:
            win.set_icon(self.pixbuf)
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title(TITLE)
        win.set_titlebar(hb)
        win.connect("delete-event", self.on_delete)
        win.connect("size-allocate", self.on_size)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.get_style_context().add_class("bg")
        win.add(root)
        root.pack_start(self._header(), False, False, 0)
        self.preview_lbl = self._label("", "preview", wrap=True)
        root.pack_start(self.preview_lbl, False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        root.pack_start(body, True, True, 0)
        # the steps column
        self.steps_scroll = Gtk.ScrolledWindow()
        self.steps_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.steps_scroll.set_size_request(300, -1)
        self.steps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.steps_box.get_style_context().add_class("stepscol")
        self.steps_scroll.add(self.steps_box)
        body.pack_start(self.steps_scroll, False, False, 0)
        # the right side: the Now card, then the main area
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.pack_start(right, True, True, 0)
        # a narrow window is one column: the steps become a strip of badges above the Now card
        self.strip = self._box(False, 6)
        self.strip.set_margin_start(22)
        self.strip.set_margin_end(22)
        self.strip.set_margin_top(14)
        self.strip.set_no_show_all(True)
        right.pack_start(self.strip, False, False, 0)
        right.pack_start(self._now_card(), False, False, 0)
        self.main_scroll = Gtk.ScrolledWindow()
        self.main_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.main_box.get_style_context().add_class("main")
        self.main_scroll.add(self.main_box)
        right.pack_start(self.main_scroll, True, True, 0)
        root.pack_start(self._log_area(), False, False, 0)

        self._waiting_for_setup()
        win.show_all()
        self.preview_lbl.hide()
        self.bar.hide()
        GLib.idle_add(self._mark_ready)
        self.poller = threading.Thread(target=self.poll_loop, name="sfsetup-window-poll", daemon=True)
        self.poller.start()

    # ------------------------------------------------------------------------------- small builders
    def _icon(self, size):
        if not os.path.isfile(ICON):
            return None
        try:
            pb = self.m["GdkPixbuf"].Pixbuf.new_from_file(ICON)
            return pb.scale_simple(size, size, self.m["GdkPixbuf"].InterpType.NEAREST)
        except Exception:  # noqa: BLE001 - no image is fine
            return None

    def _label(self, text, cls=None, wrap=True, xalign=0.0, select=False, mono=False):
        Gtk = self.Gtk
        lbl = Gtk.Label(label=text)
        lbl.set_xalign(xalign)
        if wrap:
            lbl.set_line_wrap(True)
            lbl.set_line_wrap_mode(self.Pango.WrapMode.WORD_CHAR)
            lbl.set_width_chars(1)
            lbl.set_max_width_chars(90)
        if select:
            lbl.set_selectable(True)
            lbl.set_can_focus(False)
        ctx = lbl.get_style_context()
        for c in (cls or "").split():
            ctx.add_class(c)
        if mono:
            ctx.add_class("mono")
        return lbl

    def _box(self, vertical=True, spacing=6, cls=None):
        Gtk = self.Gtk
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing)
        for c in (cls or "").split():
            b.get_style_context().add_class(c)
        return b

    def _button(self, text, cb, primary=False, big=False):
        b = self.Gtk.Button(label=text)
        ctx = b.get_style_context()
        if primary:
            ctx.add_class("primary")
        if big:
            ctx.add_class("big")
        b.connect("clicked", lambda *_: cb())
        return b

    def _icon_widget(self, state, number=""):
        """A round state badge: number while waiting, a spinner while working, a mark when finished."""
        Gtk = self.Gtk
        box = Gtk.Box()
        box.set_size_request(28, 28)
        box.set_valign(Gtk.Align.START)
        lbl = Gtk.Label()
        lbl.get_style_context().add_class("sicon")
        spin = Gtk.Spinner()
        spin.set_size_request(24, 24)
        box.pack_start(lbl, True, True, 0)
        box.pack_start(spin, True, True, 0)
        rec = {"box": box, "lbl": lbl, "spin": spin, "state": None, "number": number}
        self._set_icon(rec, state)
        return rec

    def _set_icon(self, rec, state):
        if rec["state"] == state:
            return
        rec["state"] = state
        ctx = rec["lbl"].get_style_context()
        for c in ("waiting", "working", "done", "attention", "failed", "skipped"):
            ctx.remove_class(c)
        ctx.add_class(state or "waiting")
        if state == "working":
            rec["lbl"].set_no_show_all(True)
            rec["lbl"].hide()
            rec["spin"].set_no_show_all(False)
            rec["spin"].show()
            rec["spin"].start()
        else:
            rec["spin"].stop()
            rec["spin"].set_no_show_all(True)
            rec["spin"].hide()
            rec["lbl"].set_no_show_all(False)
            rec["lbl"].set_text(ICON_GLYPHS.get(state, str(rec["number"])))
            rec["lbl"].show()

    def _chip(self, cls, text):
        lbl = self._label(text, "chip " + cls, wrap=False)
        lbl.set_valign(self.Gtk.Align.START)
        return lbl

    def _row(self, state, title, detail=None, chip=None, extra=None):
        """One row: a state badge, a title with an optional detail line, a chip on the right."""
        Gtk = self.Gtk
        row = self._box(False, 12, "row")
        if state is not None:
            row.pack_start(self._icon_widget(state)["box"], False, False, 0)
        body = self._box(True, 2)
        body.set_valign(Gtk.Align.CENTER)
        body.pack_start(self._label(title, "row-title"), False, False, 0)
        lines = [d for d in ([detail] if isinstance(detail, str) else (detail or [])) if d]
        for d in lines:
            body.pack_start(self._label(d, "row-detail"), False, False, 0)
        if extra is not None:
            body.pack_start(extra, False, False, 0)
        row.pack_start(body, True, True, 0)
        if chip:
            c = self._chip(*chip)
            c.set_valign(Gtk.Align.START if lines else Gtk.Align.CENTER)
            row.pack_end(c, False, False, 0)
        return row

    def _header(self):
        Gtk = self.Gtk
        hdr = self._box(False, 16, "header")
        pb = self._icon(56)
        if pb is not None:
            img = Gtk.Image.new_from_pixbuf(pb)
            img.set_valign(Gtk.Align.CENTER)
            hdr.pack_start(img, False, False, 0)
        names = self._box(True, 2)
        names.set_valign(Gtk.Align.CENTER)
        names.pack_start(self._label(TITLE, "apptitle", wrap=False), False, False, 0)
        self.sub_lbl = self._label("Connecting to setup", "appsub")
        names.pack_start(self.sub_lbl, False, False, 0)
        hdr.pack_start(names, True, True, 0)
        pct = self._box(True, 0)
        pct.set_valign(Gtk.Align.CENTER)
        self.pct_lbl = self._label("", "pct", wrap=False, xalign=1.0)
        self.pct_sub = self._label("overall", "pctlbl", wrap=False, xalign=1.0)
        pct.pack_start(self.pct_lbl, False, False, 0)
        pct.pack_start(self.pct_sub, False, False, 0)
        hdr.pack_end(pct, False, False, 0)
        return hdr

    def _now_card(self):
        Gtk = self.Gtk
        outer = self.now_outer = self._box(True, 0)
        outer.set_margin_start(22)
        outer.set_margin_end(22)
        outer.set_margin_top(16)
        card = self._box(True, 8, "card")
        outer.pack_start(card, False, False, 0)
        self.now_kicker = self._label("NOW", "kicker", wrap=False)
        card.pack_start(self.now_kicker, False, False, 0)
        self.now_lbl = self._label("Connecting to setup", "now-title")
        card.pack_start(self.now_lbl, False, False, 0)
        self.bar = Gtk.ProgressBar()
        self.bar.set_pulse_step(0.06)
        card.pack_start(self.bar, False, False, 2)
        self.detail_lbl = self._label("", "soft small")
        card.pack_start(self.detail_lbl, False, False, 0)
        line = self._box(False, 12)
        self.elapsed_lbl = self._label("", "soft small")
        line.pack_start(self.elapsed_lbl, True, True, 0)
        card.pack_start(line, False, False, 0)
        self.stall_lbl = self._label("", "stall")
        card.pack_start(self.stall_lbl, False, False, 0)
        return outer

    def _log_area(self):
        Gtk = self.Gtk
        box = self._box(True, 6, "logbox")
        top = self._box(False, 10)
        self.expander = Gtk.Expander(label="What it is doing right now")
        top.pack_start(self.expander, True, True, 0)
        self.status_lbl = self._label("Connecting", "status", wrap=False, xalign=1.0)
        self.status_lbl.set_valign(Gtk.Align.START)
        top.pack_end(self.status_lbl, False, False, 0)
        box.pack_start(top, False, False, 0)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_left_margin(10)
        self.log_view.set_right_margin(10)
        self.log_view.set_top_margin(8)
        self.log_view.set_bottom_margin(8)
        self.log_view.get_style_context().add_class("logview")
        self.log_scroll = Gtk.ScrolledWindow()
        self.log_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.log_scroll.set_size_request(-1, 150)
        self.log_scroll.add(self.log_view)
        self.expander.add(self.log_scroll)
        return box

    def _mark_ready(self):
        if self.ready_path:
            try:
                with open(self.ready_path, "w") as fh:
                    fh.write("1\n")
            except OSError:
                pass
        return False

    # ------------------------------------------------------------------------------- polling
    def poll_loop(self):
        while not self.quitting:
            try:
                v = self.client.get("/view")
                self.fails = 0
                with self.lock:
                    self.latest = v
                    need = not self.scheduled
                    self.scheduled = True
                if need:
                    self.GLib.idle_add(self._apply_latest)
            except Exception:  # noqa: BLE001 - setup ended or is busy; the window says so
                self.fails += 1
                if self.fails == 4:
                    self.GLib.idle_add(self._on_lost)
            time.sleep(POLL_S)

    def _apply_latest(self):
        with self.lock:
            v, self.latest, self.scheduled = self.latest, None, False
        if v is not None:
            try:
                self.apply(v)
            except Exception as exc:  # noqa: BLE001 - a drawing problem never ends the window
                sys.stderr.write("setup window: %s: %s\n" % (type(exc).__name__, exc))
        return False

    def _on_lost(self):
        self.lost = True
        st = self.status_lbl.get_style_context()
        st.remove_class("live")
        st.add_class("gone")
        if self.view and self.view.get("final"):
            self.status_lbl.set_text("Setup has closed; this window no longer updates")
        elif self.ever:
            self.status_lbl.set_text("Setup stopped answering; it goes on in the terminal")
            self.now_lbl.set_text("This window lost contact with setup. Look at the terminal window.")
            self._stop_pulse()
        else:
            self.status_lbl.set_text("Setup is not answering")
        return False

    # ------------------------------------------------------------------------------- render
    def apply(self, v):
        self.ever = True
        if self.lost:
            self.lost = False
        prev = self.view
        self.view = v
        self._render_header(v)
        self._render_now(v)
        self._render_steps(v)
        self._render_main(v)
        self._render_log(v)
        st = self.status_lbl.get_style_context()
        st.remove_class("gone")
        st.add_class("live")
        self.status_lbl.set_text("Preview, live" if v.get("mode") == "preview" else "Live")
        self._maybe_shot(v, prev)

    def _render_header(self, v):
        parts = [v.get("box") or "this box", "app " + (v.get("app_version") or "reading the stick")]
        if v.get("mode") == "preview":
            parts.append("preview")
        self.sub_lbl.set_text("  \u00b7  ".join(parts))
        ov = v.get("overall") or {}
        pc = ov.get("percent")
        self.pct_lbl.set_text("" if pc is None else "%d%%" % pc)
        self.pct_sub.set_text("overall" if pc is not None else "")
        self.pct_lbl.set_tooltip_text(ov.get("basis") or None)
        if v.get("mode") == "preview":
            note = v.get("preview_note") or ""
            txt = "Preview, nothing is being installed. " + note
            if self.preview_lbl.get_text() != txt:
                self.preview_lbl.set_text(txt)
            self.preview_lbl.show()
        else:
            self.preview_lbl.hide()

    def _step_title(self, v, sid):
        for s in v.get("steps") or []:
            if s["id"] == sid:
                return s["title"]
        return sid

    def _render_now(self, v):
        now = v.get("now") or {}
        final = v.get("final")
        q = v.get("question")
        asking = bool(q and q.get("answered") is None and not final)
        if final:                         # the end state has its own card in the main area
            self._stop_pulse()
            self.now_outer.hide()
            return
        self.now_outer.show()
        self.now_kicker.set_text("NOW")
        self.now_lbl.set_text(now.get("text") or "")
        bar = now.get("bar") or {}
        kind = bar.get("kind") or "none"
        bctx = self.bar.get_style_context()
        if final:
            self._stop_pulse()
            self.bar.show()
            ok = final.get("state") in ("complete", "dry")
            pc = (v.get("overall") or {}).get("percent")
            self.bar.set_fraction(1.0 if ok else max(0.0, min(1.0, (pc or 0) / 100.0)))
            bctx.remove_class("ok")
            bctx.remove_class("fail")
            if ok:
                bctx.add_class("ok")
            elif final.get("state") != "pending":
                bctx.add_class("fail")
        elif kind == "determinate" and bar.get("value") is not None:
            self._stop_pulse()
            self.bar.show()
            self.bar.set_fraction(max(0.0, min(1.0, float(bar["value"]))))
        elif kind == "indeterminate":
            self.bar.show()
            self._start_pulse()
        else:
            self._stop_pulse()
            self.bar.hide()
        detail = now.get("detail") or ""
        if final:
            detail = ""
        elif asking:
            detail = "Click Install or Cancel below, or answer in the terminal window."
        self.detail_lbl.set_text(detail)
        self.detail_lbl.set_visible(bool(detail))
        el = ""
        if not final and not asking and kind != "none":
            el = "%s so far" % words_s(bar.get("elapsed_s"))
            if kind == "determinate" and bar.get("label"):
                el = "%s  \u00b7  %s" % (bar["label"], el)
            if bar.get("last_time_s"):
                el += "  \u00b7  last time: %s" % words_s(bar["last_time_s"])
        self.elapsed_lbl.set_text(el)
        self.elapsed_lbl.set_visible(bool(el))
        stall = now.get("stalled_s")
        if stall and not final:
            cur = focus_of(v)
            self.stall_lbl.set_text("No new output for %s, still working on %s." % (
                words_s(stall), self._step_title(v, cur).lower() if cur not in ("final", "plan") else "it"))
            self.stall_lbl.show()
        else:
            self.stall_lbl.hide()

    def _start_pulse(self):
        if self.pulse_id is None:
            self.bar.pulse()
            self.pulse_id = self.GLib.timeout_add(90, self._pulse)

    def _pulse(self):
        self.bar.pulse()
        return True

    def _stop_pulse(self):
        if self.pulse_id is not None:
            self.GLib.source_remove(self.pulse_id)
            self.pulse_id = None

    def _render_steps(self, v):
        Gtk = self.Gtk
        steps = v.get("steps") or []
        ids = [s["id"] for s in steps]
        if ids != self.step_ids:
            for child in self.steps_box.get_children():
                self.steps_box.remove(child)
            self.steps_box.pack_start(self._label("STEPS", "steplist-title", wrap=False), False, False, 0)
            self.step_rows = {}
            for child in self.strip.get_children():
                self.strip.remove(child)
            for i, s in enumerate(steps):
                row = self._box(False, 10, "step")
                icon = self._icon_widget(s.get("state"), str(i + 1))
                row.pack_start(icon["box"], False, False, 0)
                text = self._box(True, 1)
                title = self._label(s["title"], "st-title")
                plain = self._label(s.get("plain") or "", "st-plain")
                state = self._label("", "st-state")
                text.pack_start(title, False, False, 0)
                text.pack_start(plain, False, False, 0)
                text.pack_start(state, False, False, 0)
                row.pack_start(text, True, True, 0)
                el = self._label("", "elapsed", wrap=False, xalign=1.0)
                el.set_valign(Gtk.Align.START)
                row.pack_end(el, False, False, 0)
                self.steps_box.pack_start(row, False, False, 0)
                badge = self._icon_widget(s.get("state"), str(i + 1))
                badge["box"].set_tooltip_text(s["title"])
                self.strip.pack_start(badge["box"], False, False, 0)
                self.step_rows[s["id"]] = {"row": row, "icon": icon, "plain": plain, "state": state, "el": el,
                                           "badge": badge,
                                           "cls": None}
            self.step_ids = ids
            self.step_focus = None
            self.steps_box.show_all()
            self._apply_narrow(force=True)
        q = v.get("question")
        asking = bool(q and q.get("answered") is None and not v.get("final"))
        focus = focus_of(v)
        if focus == "final":
            focus = self._final_focus(v)
        for s in steps:
            rec = self.step_rows.get(s["id"])
            if rec is None:
                continue
            shown = "attention" if (s["id"] == "plan" and asking) else (s.get("state") or "waiting")
            self._set_icon(rec["icon"], shown)
            self._set_icon(rec["badge"], shown)
            cls = "%s|%s" % (shown, focus == s["id"])
            if rec["cls"] != cls:
                ctx = rec["row"].get_style_context()
                for c in ("waiting", "working", "done", "attention", "failed", "skipped", "focus"):
                    ctx.remove_class(c)
                ctx.add_class(shown)
                if focus == s["id"]:
                    ctx.add_class("focus")
                sctx = rec["state"].get_style_context()
                for c in ("waiting", "working", "done", "attention", "failed", "skipped"):
                    sctx.remove_class(c)
                sctx.add_class(shown)
                rec["cls"] = cls
            txt = STATE_WORDS.get(s.get("state"), s.get("state") or "")
            if s["id"] == "owner" and s.get("state") == "attention":
                txt = "Waiting on the box owner"
            if s["id"] == "plan" and asking:
                txt = "Waiting for Install or Cancel"
            if s.get("state") == "skipped" and s.get("note"):
                txt = "Skipped: " + s["note"]
            if s.get("state") == "failed" and s.get("note"):
                txt = "Stopped here: " + s["note"]
            if rec["state"].get_text() != txt:
                rec["state"].set_text(txt)
            el = clock(s["elapsed_s"]) if s.get("elapsed_s") is not None else ""
            if rec["el"].get_text() != el:
                rec["el"].set_text(el)
        if focus != self.step_focus:
            self.step_focus = focus
            self._plain_visibility()
            self.GLib.timeout_add(120, self._scroll_to_focus)

    def _plain_visibility(self):
        """The one-line explanation shows for the step in focus only (all eight steps then fit at 720 px)."""
        for sid, rec in self.step_rows.items():
            rec["plain"].set_visible(sid == self.step_focus and not self.narrow)

    def _scroll_to_focus(self):
        rec = self.step_rows.get(self.step_focus)
        if rec is not None:
            a = rec["row"].get_allocation()
            if a.height > 1:
                self.steps_scroll.get_vadjustment().clamp_page(max(0, a.y - 8), a.y + a.height + 8)
        return False

    def _final_focus(self, v):
        for s in reversed(v.get("steps") or []):
            if s.get("state") == "failed":
                return s["id"]
        if v.get("links"):
            return "launch"
        return None

    def on_size(self, widget, alloc):
        self._apply_narrow()

    def _apply_narrow(self, force=False):
        narrow = self.win.get_allocated_width() < NARROW_W
        if narrow == self.narrow and not force:
            return
        self.narrow = narrow
        self.GLib.idle_add(self._columns)

    def _columns(self):
        """Show the steps column, or (narrow) the badge strip; outside the size-allocate handler."""
        narrow = bool(self.narrow)
        self.steps_scroll.set_visible(not narrow)
        if narrow:
            self.strip.set_no_show_all(False)     # show_all skips a widget that has no_show_all set
            self.strip.show_all()
            self.strip.set_no_show_all(True)
        else:
            self.strip.hide()
        self._plain_visibility()
        return False
        self._plain_visibility()

    # ------------------------------------------------------------------------------- main area
    def _render_main(self, v):
        focus = focus_of(v)
        sig = json.dumps([focus, self._sig_part(v, focus), self.prof, self.sending, self.narrow], sort_keys=True,
                         default=str)
        if sig == self.main_sig:
            return
        self.main_sig = sig
        for child in self.main_box.get_children():
            self.main_box.remove(child)
        build = getattr(self, "_main_" + focus, None) or self._main_generic
        build(v, focus)
        self.main_box.show_all()

    def _sig_part(self, v, focus):
        if focus == "plan":
            return [v.get("plan"), v.get("question")]
        if focus == "copy":
            return v.get("copy")
        if focus == "setup":
            return v.get("subs")
        if focus == "owner":
            return [v.get("owner"), (v.get("steps") or [])]
        if focus in ("health", "selftest"):
            return [v.get("services"), v.get("checks"), v.get("selftest"), focus]
        if focus == "launch":
            return v.get("links")
        if focus == "final":
            return [v.get("final"), v.get("links"), v.get("owner"),
                    [(s["id"], s["state"], s["note"]) for s in v.get("steps") or []]]
        return [(s["id"], s["state"]) for s in v.get("steps") or []]

    def _head(self, v, sid):
        steps = v.get("steps") or []
        idx = [s["id"] for s in steps].index(sid) if sid in [s["id"] for s in steps] else 0
        s = steps[idx] if steps else {"title": sid, "plain": ""}
        self.main_box.pack_start(self._label("STEP %d OF %d" % (idx + 1, len(steps)), "kicker", wrap=False),
                                 False, False, 0)
        self.main_box.pack_start(self._label(s["title"], "h2"), False, False, 0)
        if s.get("plain"):
            self.main_box.pack_start(self._label(s["plain"], "lead"), False, False, 0)

    def _section(self, title):
        lbl = self._label(title, "h3")
        lbl.set_margin_top(6)
        self.main_box.pack_start(lbl, False, False, 0)

    def _add(self, w):
        self.main_box.pack_start(w, False, False, 0)
        return w

    def _main_generic(self, v, focus):
        self._head(v, focus if focus in [s["id"] for s in v.get("steps") or []] else "check")

    def _main_plan(self, v, focus):
        self._head(v, "plan")
        p = v.get("plan")
        q = v.get("question")
        if not p:
            self._add(self._label("Reading the plan from the stick.", "lead"))
        else:
            self._add(self._label(p.get("space") or "", "summary"))
        if q and q.get("answered") is None and not v.get("final"):
            bar = self._box(False, 12)
            self.install_btn = self._button("Install", lambda: self.answer(True), primary=True, big=True)
            self.cancel_btn = self._button("Cancel", lambda: self.answer(False), big=True)
            self.install_btn.set_sensitive(not self.sending)
            self.cancel_btn.set_sensitive(not self.sending)
            bar.pack_start(self.install_btn, False, False, 0)
            bar.pack_start(self.cancel_btn, False, False, 0)
            self._add(bar)
            hint = "Or answer in the terminal window: type y and press Enter."
            if q.get("auto_after_s"):
                hint += " This preview goes on by itself after %d seconds." % q["auto_after_s"]
            self._add(self._label(hint, "soft small"))
            self.GLib.idle_add(self.install_btn.grab_focus)
        elif q and q.get("answered") is not None:
            where = {"page": "in the setup window", "terminal": "in the terminal",
                     "auto": "by the preview, nobody clicked"}.get(q.get("answered_by"), "")
            self._add(self._label("Answered %s: %s" % (where, "Install" if q["answered"] else "Cancel"),
                                  "okc" if q["answered"] else "failc"))
        if not p:
            return
        self._section("What goes in")
        for it in p.get("items") or []:
            cls, word = ACT_CHIPS.get(it.get("act"), ("info", it.get("act") or ""))
            self._add(self._row(None, it.get("name") or "",
                                "  \u00b7  ".join(x for x in (it.get("size"), it.get("note")) if x) or None, (cls, word)))
        if p.get("root_steps"):
            self._section("System steps (outside the team folder)")
            for line in p["root_steps"]:
                title, _, rest = line.partition(": ")
                self._add(self._row(None, title, rest or None))

    def _main_check(self, v, focus):
        self._head(v, "check")
        self._add(self._label("Setup only reads here; nothing on this box changes.", "soft small"))

    def _main_copy(self, v, focus):
        self._head(v, "copy")
        c = v.get("copy")
        if not c:
            self._add(self._label("Waits for the plan.", "lead"))
            return
        grid = self._box(False, 32)
        grid.pack_start(self._metric(_gb(c["done_bytes"]), "of %s copied and checked" % _gb(c["total_bytes"])),
                        False, False, 0)
        grid.pack_start(self._metric("%d of %d" % (c["parts_done"], c["parts_total"]), "parts verified"),
                        False, False, 0)
        self._add(grid)
        if c.get("current"):
            note = c.get("current_note")
            self._add(self._row("working", c["current"], (note[:1].upper() + note[1:]) if note else None))
        self._add(self._label("Each part is checked against its fingerprint (SHA-256) before it is used.",
                              "soft small"))

    def _metric(self, big, small):
        b = self._box(True, 0)
        b.pack_start(self._label(big, "metric", wrap=False), False, False, 0)
        b.pack_start(self._label(small, "metric-lbl"), False, False, 0)
        return b

    def _main_setup(self, v, focus):
        self._head(v, "setup")
        subs = v.get("subs") or []
        if not subs:
            self._add(self._label("Waits for the plan.", "lead"))
        for s in subs:
            st = s.get("state") or "waiting"
            chip = {"done": "ok", "failed": "fail", "working": "setup"}.get(st, "info")
            self._add(self._row("skipped" if st == "dry" else st, s.get("label") or "", s.get("note"),
                                (chip, SUB_WORDS.get(st, st))))

    def _main_owner(self, v, focus):
        self._head(v, "owner")
        self._owner_block(v)

    def _owner_block(self, v):
        o = v.get("owner")
        if not o:
            self._add(self._label("Nothing needs the box owner.", "okc"))
            return
        self._add(self._label("Ask %s to run these. Everything this team can do is done." % (o.get("owner") or
                                                                                           "the box owner"),
                              "summary"))
        for p in o.get("pending") or []:
            self._section(p.get("title") or "")
            cmd = self._label("\n".join(p.get("commands") or []), "cmd", select=True, mono=True)
            self._add(cmd)
        if o.get("resume"):
            self._section("Then, logged in as the team, run")
            self._add(self._label(o["resume"], "cmd", select=True, mono=True))

    def _main_health(self, v, focus):
        self._head(v, "health")
        self._services(v)
        checks = v.get("checks") or []
        if checks:
            self._section("Checks")
        elif not v.get("services"):
            self._add(self._label("Starting SprintForge for the checks. The first check can take a minute while "
                                  "the models load.", "lead"))
        for c in checks:
            cls, state, word = CHECK_CHIPS.get(c.get("result"), ("info", "skipped", c.get("result")))
            self._add(self._row(state, c.get("title") or c.get("name") or "",
                                [x for x in (c.get("plain"), c.get("reason")) if x], (cls, word)))

    def _services(self, v):
        svcs = v.get("services") or []
        if not svcs:
            return
        self._section("Services")
        for s in svcs:
            cls, state, word = SERVICE_CHIPS.get(s.get("state"), ("info", "waiting", s.get("state")))
            detail = s.get("detail") or ""
            if s.get("elapsed_s") is not None and s.get("state") in ("starting", "loading", "ready", "failed"):
                detail = (detail + "  \u00b7  " if detail else "") + words_s(s["elapsed_s"])
            self._add(self._row(state, s.get("name") or "", detail or None, (cls, word)))

    def _main_selftest(self, v, focus):
        Gtk = self.Gtk
        self._head(v, "selftest")
        self._services(v)
        st = v.get("selftest")
        if not st:
            self._add(self._label("Starting the self-test.", "lead"))
            return
        grid = self._box(False, 32)
        if st.get("total"):
            grid.pack_start(self._metric("%d of %d" % (st.get("done") or 0, st["total"]), "checks done"),
                            False, False, 0)
        grid.pack_start(self._metric("%.1f" % st["fps"] if st.get("fps") is not None else "-", "frames per second"),
                        False, False, 0)
        grid.pack_start(self._metric(str(st["frames"]) if st.get("frames") is not None else "-", "video frames"),
                        False, False, 0)
        self._add(grid)
        if st.get("audio_level") is not None:
            lvl = Gtk.LevelBar()
            lvl.set_min_value(0.0)
            lvl.set_max_value(1.0)
            lvl.set_value(float(st["audio_level"]))
            box = self._box(True, 4)
            box.pack_start(self._label("Audio level (measured, never played)", "soft small"), False, False, 0)
            box.pack_start(lvl, False, False, 0)
            self._add(box)
        for c in st.get("checks") or []:
            cls, state, word = ST_CHIPS.get(c.get("state"), ("info", "waiting", c.get("state")))
            self._add(self._row(state, c.get("title") or c.get("name") or "", c.get("detail"), (cls, word)))

    def _main_launch(self, v, focus):
        self._head(v, "launch")
        self._links(v)

    def _links(self, v, buttons=True):
        L = v.get("links")
        if not L:
            return
        if L.get("kiosk"):
            row = self._box(True, 6, "callout")
            row.pack_start(self._label("On this screen (the kiosk)", "row-title"), False, False, 0)
            row.pack_start(self._label(L["kiosk"], "row-detail", select=True, mono=True), False, False, 0)
            if buttons:
                b = self._box(False, 10)
                b.pack_start(self._button("Open the exam", lambda: self.open_uri(L["kiosk"]), primary=True),
                             False, False, 0)
                row.pack_start(b, False, False, 0)
            self._add(row)
        if L.get("student"):
            row = self._box(True, 6, "callout")
            row.pack_start(self._label("For student laptops on the room network", "row-title"), False, False, 0)
            row.pack_start(self._label(L["student"], "row-detail", select=True, mono=True), False, False, 0)
            b = self._box(False, 10)
            b.pack_start(self._button("Copy the student link", lambda: self.copy(L["student"])), False, False, 0)
            row.pack_start(b, False, False, 0)
            row.pack_start(self._label("A laptop needs the box's certificate once (START-HERE.txt, LAPTOP BROWSER).",
                                       "soft small"), False, False, 0)
            self._add(row)
        if L.get("prof_available") and (buttons or self.prof):
            row = self._box(True, 6, "callout amber")
            row.pack_start(self._label("For the professor", "row-title"), False, False, 0)
            b = self._box(False, 10)
            if self.prof:
                row.pack_start(self._label(self.prof, "row-detail", select=True, mono=True), False, False, 0)
                b.pack_start(self._button("Copy", lambda: self.copy(self.prof)), False, False, 0)
                b.pack_start(self._button("Hide", self.hide_prof), False, False, 0)
                row.pack_start(b, False, False, 0)
                row.pack_start(self._label("Only for the professor. Do not post it or write it down; it changes at "
                                           "every start.", "amberc small"), False, False, 0)
            else:
                b.pack_start(self._button("Show professor link", self.show_prof), False, False, 0)
                row.pack_start(b, False, False, 0)
                row.pack_start(self._label("Private: do not post it or share it with students.", "amberc small"),
                               False, False, 0)
            self._add(row)

    def _main_final(self, v, focus):
        f = v["final"]
        state = f.get("state") or "failed"
        card = self._box(True, 8, "final " + state)
        card.pack_start(self._label(f.get("title") or "", "final-title"), False, False, 0)
        if f.get("reason"):
            card.pack_start(self._label(f["reason"], "final-reason"), False, False, 0)
        bad = state in ("failed", "stopped", "selftest-failed")
        L = v.get("links") or {}
        acts = self._box(False, 10)
        acts.set_margin_top(4)
        if L.get("kiosk") and not bad:
            acts.pack_start(self._button("Open the exam", lambda: self.open_uri(L["kiosk"]), primary=True),
                            False, False, 0)
        if L.get("prof_available") and not bad and not self.prof:
            acts.pack_start(self._button("Show professor link", self.show_prof), False, False, 0)
        acts.pack_start(self._button("Close", self.close_end, primary=bad or not L.get("kiosk")), False, False, 0)
        warns = f.get("warnings") or []
        if warns and not bad:
            card.pack_start(self._label("Passed with a warning: " + "; ".join(warns), "amberc"), False, False, 0)
        card.pack_start(acts, False, False, 0)
        self._add(card)
        if bad:
            failed = [s for s in v.get("steps") or [] if s.get("state") == "failed"]
            if failed:
                self._section("What failed")
                s = failed[-1]
                self._add(self._row("failed", s["title"], s.get("note")))
        if bad and f.get("report"):
            self._section("Where it is saved")
            self._add(self._label("Report: " + f["report"], "row-detail", select=True))
        if bad:
            self._section("Before you unplug the stick")
            self._add(self._label("1. In Files, click the eject arrow next to SPRINTFORGE.\n"
                                  "2. When it disappears, unplug the stick.\n"
                                  "3. Bring it back to Pat's laptop.", "row-detail"))
            if f.get("eject"):
                self._add(self._label(f["eject"], "soft small"))
        if state == "pending":
            self._owner_block(v)
        if L:
            self._section("SprintForge is running")
            self._links(v, buttons=False)
        if not bad and f.get("report"):
            self._section("Where it is saved")
            self._add(self._label("Report: " + f["report"], "row-detail", select=True))
            if f.get("eject"):
                self._add(self._label(f["eject"], "soft small"))

    # ------------------------------------------------------------------------------- the log
    def _render_log(self, v):
        lines = v.get("log") or []
        if lines == self.log_lines:
            return
        self.log_lines = list(lines)
        adj = self.log_scroll.get_vadjustment()
        at_bottom = adj.get_value() + adj.get_page_size() >= adj.get_upper() - 30
        self.log_view.get_buffer().set_text("\n".join(lines))
        self.expander.set_label("What it is doing right now (the last %d lines of the terminal)" % len(lines)
                                if lines else "What it is doing right now")
        if at_bottom:
            self.GLib.idle_add(self._log_to_end)

    def _log_to_end(self):
        adj = self.log_scroll.get_vadjustment()
        adj.set_value(adj.get_upper() - adj.get_page_size())
        return False

    # ------------------------------------------------------------------------------- actions
    def _bg(self, fn, done=None):
        def run():
            try:
                res = fn()
            except Exception as exc:  # noqa: BLE001
                res = exc
            if done is not None:
                self.GLib.idle_add(lambda: (done(res), False)[1])
        threading.Thread(target=run, daemon=True).start()

    def answer(self, approve):
        if self.sending:
            return
        self.sending = True
        self.main_sig = None
        if self.view:
            self._render_main(self.view)

        def done(res):
            self.sending = False
            self.main_sig = None
            if self.view:
                self._render_main(self.view)
        self._bg(lambda: self.client.post("/answer", {"approve": bool(approve)}), done)

    def show_prof(self):
        if self.prof_busy:
            return
        self.prof_busy = True

        def done(res):
            self.prof_busy = False
            if isinstance(res, dict) and res.get("ok") and res.get("url"):
                self.prof = res["url"]
            if self.view:
                self._render_main(self.view)
        self._bg(lambda: self.client.get("/prof"), done)

    def hide_prof(self):
        self.prof = None
        if self.view:
            self._render_main(self.view)

    def copy(self, text):
        cb = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
        cb.set_text(text, -1)
        cb.store()

    def open_uri(self, uri):
        try:
            self.Gtk.show_uri_on_window(self.win, uri, self.Gdk.CURRENT_TIME)
            return
        except Exception:  # noqa: BLE001
            pass
        try:
            subprocess.Popen(["xdg-open", uri], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass

    def close_end(self):
        self.quitting = True
        try:
            self.client.post("/close", timeout=2.0)
        except Exception:  # noqa: BLE001 - setup may already be gone
            pass
        self.Gtk.main_quit()

    def on_delete(self, *_):
        v = self.view or {}
        if v.get("final") or self.lost or not self.ever:
            if v.get("final") and not self.lost:
                self.close_end()
                return True
            self.quitting = True
            self.Gtk.main_quit()
            return True
        Gtk = self.Gtk
        dlg = Gtk.MessageDialog(transient_for=self.win, modal=True, message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE, text="Setup keeps running in the terminal. "
                                                                   "Close this window?")
        dlg.format_secondary_text("Closing the window never stops the install.")
        dlg.add_button("Keep it open", Gtk.ResponseType.CANCEL)
        dlg.add_button("Close the window", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.CANCEL)
        resp = dlg.run()
        dlg.destroy()
        if resp == Gtk.ResponseType.OK:
            self.quitting = True
            self.Gtk.main_quit()
        return True

    # ------------------------------------------------------------------------------- self screenshots
    def _maybe_shot(self, v, prev):
        if not self.screens_dir:
            return
        final = v.get("final")
        if final:
            key = "final-" + (final.get("state") or "end")
        else:
            focus = focus_of(v)
            q = v.get("question")
            key = focus + ("-question" if focus == "plan" and q and q.get("answered") is None else "")
        if key == self.shot_key:
            bar = (v.get("now") or {}).get("bar") or {}
            if not final and bar.get("kind") == "determinate" and (bar.get("value") or 0) >= 0.5 \
                    and key not in self.shot_half:
                self.shot_half.add(key)           # one more picture halfway through a counted step
                self.shot_n += 1
                name = "%02d-%s-half.png" % (self.shot_n, key)
                self.GLib.timeout_add(100, lambda: self.save_png(name))
            return
        self.shot_key = key
        self.shot_n += 1
        name = "%02d-%s.png" % (self.shot_n, key)
        self.GLib.timeout_add(900 if not final else 600, lambda: self.save_png(name))

    def save_png(self, name):
        if self.prof:                     # the professor link never goes into a picture
            return False
        try:
            os.makedirs(self.screens_dir, exist_ok=True)
        except OSError:
            return False
        path = os.path.join(self.screens_dir, name)
        try:
            import cairo
            self.m["gi"].require_foreign("cairo")
            w, h = self.win.get_allocated_width(), self.win.get_allocated_height()
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            self.win.draw(cairo.Context(surf))
            surf.write_to_png(path)
            return False
        except Exception:  # noqa: BLE001 - no python3-gi-cairo: read the window's own pixels instead
            pass
        try:
            gw = self.win.get_window()
            with warnings.catch_warnings():       # paint now, so the picture is never a frame behind
                warnings.simplefilter("ignore")
                gw.process_updates(True)
            self.Gdk.Display.get_default().sync()
            pb = self.Gdk.pixbuf_get_from_window(gw, 0, 0, gw.get_width(), gw.get_height())
            if pb is not None:
                pb.savev(path, "png", [], [])
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write("setup window: screenshot failed (%s)\n" % exc)
        return False

    def _waiting_for_setup(self):
        self.main_box.pack_start(self._label("Connecting to setup.", "lead"), False, False, 0)


def _gb(n):
    n = float(n or 0)
    if n >= 1e9:
        return "%.1f GB" % (n / 1e9)
    if n >= 1e6:
        return "%d MB" % round(n / 1e6)
    return "%d KB" % round(n / 1e3)


def _have_gi_cairo():
    try:
        import gi
        import cairo  # noqa: F401
        gi.require_foreign("cairo")
        return True
    except Exception:  # noqa: BLE001
        return False


def main(argv=None):
    base, key = parse_url(os.environ.get("SF_SETUP_UI_URL"))
    if not base:
        sys.stderr.write("setup window: SF_SETUP_UI_URL is missing or is not a setup link\n")
        return 5
    shots = os.environ.get("SF_SETUP_SCREENS_DIR")
    if shots and os.environ.get("DISPLAY") and not os.environ.get("GDK_BACKEND") and not _have_gi_cairo():
        # Self screenshots need pixels: without python3-gi-cairo the window reads its own pixels back, which
        # only works on X11 (XWayland on a Wayland desktop). The window looks and behaves the same.
        os.environ["GDK_BACKEND"] = "x11"
    mods = load_gtk()
    if mods is None:
        sys.stderr.write("setup window: GTK 3 (python3-gi with Gtk 3.0) is not available\n")
        return 3
    GLib, Gdk, Gtk = mods["GLib"], mods["Gdk"], mods["Gtk"]
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(TITLE)
    try:
        Gdk.set_program_class(APP_ID)
    except Exception:  # noqa: BLE001
        pass
    ok = Gtk.init_check(sys.argv[:1])
    if not (ok[0] if isinstance(ok, tuple) else ok):
        sys.stderr.write("setup window: no display could be opened\n")
        return 4
    Window(mods, Client(base, key), screens_dir=os.environ.get("SF_SETUP_SCREENS_DIR") or None,
           ready_path=os.environ.get("SF_SETUP_UI_READY") or None)
    try:
        Gtk.main()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
