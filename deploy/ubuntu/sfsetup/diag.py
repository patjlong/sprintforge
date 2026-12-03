"""Field kit, the box half (contract 10f): diagnostic bundles, and the trip of everything pending to the stick.

A bundle is one folder, written first on the box at $SF_HOME/diag/pending/<host>-<utc>-<reason>/ and then
copied to <stick>/reports/diag/<same name>/ when the stick is mounted and writable:

  summary.json      schema 1: kind, reason, versions, profile, phase reached, exit code, times, what was left out,
                    access_lines_dropped (per log) and, for a systemd crash, unit_result (Result, ExecMainStatus,
                    ExecMainCode of the failed unit)
  system.txt        OS, kernel, python, nvidia-smi (GPU processes as totals only), df, quota, memory
  services.txt      unit states, ports, health answers, governor.json, the install's versions, the env file
                    (secret-looking values hidden)
  logs/<unit>.log   the last 400 lines of each unit's journal and supervisor log, without the HTTP access-log
                    request lines (status below 500) that would bury the errors; the count dropped is in the header
  doctor.txt        the newest doctor output
  events.jsonl      the setup page's event history; setup-page.html replays it with no server (uipage.py)
  screens/*.png     best-effort headless screenshots of setup-page.html and of the idle kiosk page

Rules kept here:
- Stdlib only, and it never raises into its caller: each part is wrapped, and whatever was left out is
  listed in summary.json under "skipped". About 90 s at most in all, about 20 s per screenshot.
- Every text file goes through the report scrub (state.Report.scrub: the home folder becomes ~, the user
  name $USER). On top of that every real secret value (the professor token and internal secret files, and
  any environment value under a TOKEN, SECRET, KEY, PASS, AUTH or COOKIE key, of any length) is hidden
  wherever it appears, as are Authorization and Cookie header values, Bearer tokens and the values of
  token, k, t, key, api_key, secret, password, passwd, auth, session and cookie in queries and assignments.
  JSON is scrubbed after decoding (values and keys, recursively) and only then written. The environment is
  exported from an allowlist of keys; every other key is listed by name only. Nothing secret is read into a
  bundle: no prof-token, internal-secret, tls/*.key, caches, sessions, banks or student text. No desktop
  screenshots, ever.
- Only regular files are read or copied (os.lstat, no links), and no single read holds more than 2 MB in
  memory (the tail of a longer file); a command's output is capped the same way.
- Nothing is deleted, on the box or on the stick. What is copied to the stick is an allowlist (the files a
  bundle holds, feedback.json and screenshot.png for feedback); anything else is skipped and reported. A
  copy is marked .copied-to-stick on the box side only after every allowed file landed with its size
  checked; otherwise the next run tries again.
- The stick found by its label, or at /run/media/$USER/SPRINTFORGE (Ubuntu 26.04) or /media/$USER/SPRINTFORGE
  (older releases), must be a mount point, so a leftover empty folder on the box is never taken for it.

Feedback items ($SF_DATA_DIR/feedback/<item>/, written by the edge) ride along: every item without the
marker is copied byte for byte to <stick>/reports/feedback/<item>/ (contract 10f).

Kinds: setup-failed, setup-ok (light: no logs, no screenshots), setup-pending, selftest-failed (contract 10g),
collect (named after its --reason, for example save-to-usb), crash (no screenshots, so a running exam is not
slowed; at most one per unit a minute). make_bundle takes any kind string (the name uses it as [a-z0-9-]).

collect exits 0 when the bundle landed on the stick (or in --to), 5 when no writable stick is present and
everything stayed on the box, 1 when it failed (controller/usb_save.py reads 0 and 5 that way).
"""
import errno
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from urllib.parse import quote

from . import VERSION, uipage
from . import ports as station_ports
from .state import host_label
from .util import label_mounts, utc_now, utc_stamp

SCHEMA = 1
KINDS = ("setup-failed", "setup-ok", "setup-pending", "selftest-failed", "collect", "crash")   # informational
MARKER = ".copied-to-stick"
STICK_LABEL = "SPRINTFORGE"
TOTAL_S = 90.0
SHOT_S = 20.0
CMD_S = 15.0
LOG_LINES = 400
LOG_READ_LINES = 4000                    # lines read per log, before the access-log request lines are dropped
MAX_READ = 2 * 1024 * 1024               # the most any one file read or command output keeps in memory
MAX_BUNDLE_BYTES = 16 * 1024 * 1024
TAIL_BYTES = MAX_READ
CRASH_QUIET_S = 60.0
UNITS = ("sf-ollama", "sf-backend", "sf-gateway", "sf-edge", "sf-tts")
BROWSERS = ("firefox", "chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
SHOT_SIZE = (1280, 900)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
HIDDEN = "<hidden>"

# environment keys whose values go into a bundle (scrubbed); every other key is listed by name only
ENV_ALLOW = ("SF_PROFILE", "SF_HOME", "SF_DATA_DIR", "SF_TLS_DIR", "SF_LAN_IP", "SF_UDP_MIN", "SF_UDP_MAX",
             "SF_ICE_LOOPBACK", "SF_FEEDBACK", "SF_NO_SYSTEMD", "SF_KIOSK_PORT", "SF_EDGE_PORT", "SF_OLLAMA_URL",
             "SF_BACKEND_URL", "SF_GATEWAY_URL", "SF_BACKEND_PYTHON", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE",
             "PYTHONUTF8", "NO_PROXY", "no_proxy", "SF_AIRGAP", "SF_AIRGAP_ACTIVE", "SF_LAN_PIN")
# a key with any of these in its name never has its value exported, and the value is hidden wherever it shows up
_SECRET_KEY = re.compile(r"TOKEN|SECRET|KEY|PASS|AUTH|COOKIE|CREDENTIAL|PRIVATE", re.I)
_FLAG_VALUES = {"0", "1", "true", "false", "yes", "no", "on", "off", "none", "null"}

_NAME_WORDS = (r"token|secret|passw(?:or)?d|passwd|api[_-]?key|apikey|private[_-]?key|credentials?|authorization|"
               r"auth|cookie|session|key")
# Authorization: ..., Cookie: ..., Set-Cookie: ... (the rest of the line is the value); authorization=... in a query
_HEADER = re.compile(r"(?<![A-Za-z0-9_-])((?:proxy-)?authorization|(?:set-)?cookie)([\"']?[ \t]*:[ \t]*)[^\r\n]*",
                     re.I)
_AUTH_EQ = re.compile(r"(?<![A-Za-z0-9_-])((?:proxy-)?authorization[\"']?[ \t]*=[ \t]*)"
                      r"(?:(?:basic|bearer|token|digest)[ \t]+)?[^\s&\"'<>#]+", re.I)
_BEARER = re.compile(r"(\bbearer[ \t]+)[^\s\"'<>,;]+", re.I)
# name=value or name: value, where the name ends in one of the words (SF_API_KEY, x-api-key, access_token, key)
_ASSIGN = re.compile(r"(?<![A-Za-z0-9])((?:[A-Za-z0-9]+[_.-])*(?:%s)[\"']?[ \t]*[=:][ \t]*)"
                     r"(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s&\"'<>#]+)" % _NAME_WORDS, re.I)
# a bare k or t only inside a query string (after ? or &, or ahead of an &): "elapsed t=3" stays
_QUERY = re.compile(r"([?&](?:k|t)=)[^\s&\"'<>#]+")
_QUERY_LEAD = re.compile(r"(?<![A-Za-z0-9_.=-])((?:k|t)=)[^\s&\"'<>#]+(?=&)")
_URLCRED = re.compile(r"(://[^/\s:@]+:)[^@/\s]+(@)")
# keys of decoded JSON whose whole value is hidden (not a bare "k" or "t": events carry a time under "t")
_JSON_SECRET_KEY = re.compile(r"token|secret|passw|auth(?!ors?(?![A-Za-z]))|cookie|api[_-]?key|private|credential|"
                              r"session[_-]?(?:id|key|token)|^key$|bearer", re.I)


# ------------------------------------------------------------------------------ scrub
def _pw():
    try:
        import pwd
        return pwd.getpwuid(os.getuid())
    except Exception:  # noqa: BLE001 - no pwd module, or no entry for this uid
        return None


class Scrubber:
    """state.Report.scrub, widened for bundles: every home folder this user has becomes ~, the user name
    becomes $USER, and every known secret value (any length), Authorization and Cookie header values, Bearer
    tokens and token, k, t, key, api_key, secret, password, passwd, auth, session and cookie values in queries
    and assignments become <hidden>. obj() scrubs decoded JSON, values and keys, recursively."""

    def __init__(self, secrets_=()):
        pw = _pw()
        homes = {h.rstrip("/") for h in (os.path.expanduser("~"), pw.pw_dir if pw else None) if h and h.rstrip("/")}
        self.homes = sorted(homes, key=len, reverse=True)
        users = {u for u in (os.environ.get("USER"), os.environ.get("LOGNAME"), pw.pw_name if pw else None)
                 if u and len(u) >= 2}
        self.users = [re.compile(r"(?<![A-Za-z0-9_.-])%s(?![A-Za-z0-9_.-])" % re.escape(u))
                      for u in sorted(users, key=len, reverse=True)]
        found = set()
        for s in secrets_:
            s = str(s or "")
            if s:
                found.add(s)
                found.add(quote(s, safe=""))              # the same value in a URL
        self.secrets = sorted(found, key=len, reverse=True)

    def text(self, value):
        text = str(value)
        for s in self.secrets:
            text = text.replace(s, HIDDEN)
        for h in self.homes:
            text = text.replace(h, "~")
        for u in self.users:
            text = u.sub("$USER", text)
        text = _HEADER.sub(r"\1\2" + HIDDEN, text)
        text = _AUTH_EQ.sub(r"\1" + HIDDEN, text)
        text = _BEARER.sub(r"\1" + HIDDEN, text)
        text = _URLCRED.sub(r"\1" + HIDDEN + r"\2", text)
        text = _ASSIGN.sub(r"\1" + HIDDEN, text)
        text = _QUERY.sub(r"\1" + HIDDEN, text)
        return _QUERY_LEAD.sub(r"\1" + HIDDEN, text)

    def obj(self, value, _depth=0):
        """A scrubbed copy of decoded JSON (never regexes over serialized JSON, which can break escapes)."""
        if _depth > 40:
            return HIDDEN
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                key = self.text(k)
                while key in out:
                    key += "_"
                hide = v is not None and bool(_JSON_SECRET_KEY.search(str(k)))
                out[key] = HIDDEN if hide else self.obj(v, _depth + 1)
            return out
        if isinstance(value, (list, tuple, set)):
            return [self.obj(v, _depth + 1) for v in value]
        if isinstance(value, str):
            return self.text(value)
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.text(value)


def secret_files(sf_home):
    """Where the professor token and the internal secret may sit (their values are only ever used to hide
    them; the files themselves are never copied)."""
    env = os.environ
    out = [env.get("SF_PROF_TOKEN_FILE"), env.get("SF_INTERNAL_SECRET_FILE")]
    bases = [env.get("XDG_RUNTIME_DIR")]
    if hasattr(os, "getuid"):
        bases.append("/run/user/%d" % os.getuid())
    bases.append(os.path.join(sf_home, "run"))
    for base in bases:
        if base:
            out += [os.path.join(base, "sprintforge", "prof-token"), os.path.join(base, "sprintforge", "internal-secret")]
    seen = []
    for p in out:
        if p and p not in seen:
            seen.append(p)
    return seen


def read_secrets(sf_home, env_file_values=None):
    """Every real secret value to hide, of any length: the contents of the professor token and internal secret
    files (read only to hide them, a link to one is followed, a non-file is refused), and the value of any
    environment variable or env-file key with TOKEN, SECRET, KEY, PASS, AUTH or COOKIE in its name."""
    values = []
    for path in secret_files(sf_home):
        try:
            with open_regular(path, follow=True) as fh:
                raw = fh.read(4096).decode("utf-8", "replace")
        except OSError:
            continue
        value = raw.strip()
        if value:
            values.append(value)
            values += [ln.strip() for ln in raw.splitlines() if ln.strip() and ln.strip() != value]
    for source in (os.environ, env_file_values or {}):
        for key, val in list(source.items()):
            val = str(val or "").strip()
            if val and _SECRET_KEY.search(str(key)) and not str(key).endswith(("_FILE", "_DIR", "_PATH")) \
                    and val.lower() not in _FLAG_VALUES:
                values.append(val)
    return values


# ------------------------------------------------------------------------------ small helpers
class Clock:
    def __init__(self, total):
        self.t0 = time.monotonic()
        self.end = self.t0 + float(total)

    def left(self):
        return max(0.0, self.end - time.monotonic())

    def spent(self):
        return round(time.monotonic() - self.t0, 1)


def is_regular(path):
    """True for a regular file itself (os.lstat): not a symlink, directory, pipe or device."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def open_regular(path, follow=False):
    """The file opened for reading in binary, only when it is a regular file: a symlink is refused (unless
    follow, for the secret files that are only read to hide them), and a pipe or device is refused before
    anything is read from it (the open itself does not block)."""
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    if not follow:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise OSError(errno.EINVAL, "not a regular file (a symlink): %s" % path) from None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file: %s" % path)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_capped(path, cap=MAX_READ, follow=False):
    """(data, truncated): at most `cap` bytes of a regular file, the LAST ones when it is longer."""
    with open_regular(path, follow) as fh:
        size = os.fstat(fh.fileno()).st_size
        if size > cap:
            fh.seek(size - cap)
        data = fh.read(cap + 1)
    truncated = size > cap or len(data) > cap
    return (data[-cap:] if len(data) > cap else data), truncated


def read_text(path, cap=MAX_READ, follow=False):
    """The text of a regular file (its tail when over `cap` bytes)."""
    return read_capped(path, cap, follow)[0].decode("utf-8", "replace")


def load_json(path):
    """A JSON file, only when it fits the read cap whole (a cut file is not valid JSON)."""
    data, truncated = read_capped(path)
    if truncated:
        raise ValueError("%s is larger than %d MB" % (os.path.basename(path), MAX_READ // (1024 * 1024)))
    return json.loads(data.decode("utf-8", "replace"))


def _kill_group(proc):
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
            return
        except subprocess.TimeoutExpired:
            continue


def run_cmd(argv, clock, timeout=CMD_S, env=None):
    """(rc, output) of a read-only command; rc is None when the tool is missing or the time is used up. The
    output kept in memory is the last 2 MB (a reader drains the pipe, so a chatty command never blocks)."""
    exe = argv[0] if os.path.isabs(argv[0]) else shutil.which(argv[0])
    if not exe or not os.path.exists(exe):
        return None, "%s: not found on this box" % argv[0]
    t = min(timeout, clock.left())
    if t < 0.5:
        return None, "%s: skipped, out of time" % argv[0]
    try:
        proc = subprocess.Popen([exe] + list(argv[1:]), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env, start_new_session=True)
    except OSError as exc:
        return -2, "%s: could not run (%s)" % (argv[0], exc)
    buf = bytearray()
    cut = []

    def pump():
        try:
            while True:
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    return
                buf.extend(chunk)
                if len(buf) > 2 * MAX_READ:
                    del buf[:len(buf) - MAX_READ]
                    cut.append(1)
        except (OSError, ValueError):
            return

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    rc = None
    try:
        rc = proc.wait(timeout=t)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
    reader.join(2.0)
    if reader.is_alive():                    # something that inherited the pipe is still holding it open
        _kill_group(proc)
        reader.join(1.0)
    try:
        proc.stdout.close()
    except OSError:
        pass
    if len(buf) > MAX_READ:
        cut.append(1)
    data = bytes(buf[-MAX_READ:]).decode("utf-8", "replace")
    if cut:
        data = "[output cut: the last %d MB are kept]\n%s" % (MAX_READ // (1024 * 1024), data)
    if rc is None:
        head = "%s: timed out after %.0f s" % (argv[0], t)
        return -1, (head + "\n" + data) if data.strip() else head
    return rc, data


def tail_lines(path, n=LOG_LINES, max_bytes=TAIL_BYTES):
    data, truncated = read_capped(path, min(max_bytes, MAX_READ))
    lines = data.decode("utf-8", "replace").splitlines()
    if truncated and lines:
        lines = lines[1:]                    # the first line was cut by the seek
    return lines[-n:]


# HTTP request lines fill a service log (a test run is mostly "POST /is_speaking"): aiohttp's access log, which the
# avatar backend writes, and the edge's own "sf.edge POST /is_speaking 200 7ms". Only a status below 500 is dropped:
# a 5xx request line is an error and stays in the tail.
_VERBS = r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)"
ACCESS_LINE = re.compile(r'"%s \S+ HTTP/\d(?:\.\d)?" [1-4]\d\d(?!\d)|\bsf\.edge %s \S+ [1-4]\d\d \d+ms\s*$'
                         % (_VERBS, _VERBS))


def drop_access_lines(lines):
    """(the lines without access-log request lines, how many were dropped)."""
    kept = [ln for ln in lines if not ACCESS_LINE.search(ln)]
    return kept, len(lines) - len(kept)


def log_tail(lines, n=LOG_LINES):
    """(the last n lines that are not access-log request lines, how many request lines were dropped from `lines`).
    Callers read LOG_READ_LINES, so the tail still holds n useful lines after the drop."""
    kept, dropped = drop_access_lines(lines)
    return kept[-n:], dropped


def load_env(path):
    env = {}
    try:
        text = read_text(path)
    except OSError:
        return env
    for raw in text.splitlines():
        s = raw.strip()
        if s and s[0] not in "#;" and "=" in s:
            k, v = s.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            env[k.strip()] = v
    return env


def secret_key(key):
    """True when the value under this key must never be exported (and is hidden wherever it shows up): a
    TOKEN, SECRET, KEY, PASS, AUTH or COOKIE key, except a key that only names a place (_FILE, _DIR, _PATH)."""
    return bool(_SECRET_KEY.search(key)) and not key.endswith(("_FILE", "_DIR", "_PATH"))


def port_open(port, host="127.0.0.1", timeout=0.5):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def http_get(url, timeout=2.0):
    """(status, first 400 bytes) of a GET to one of our own local health URLs."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read(400).decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", None)
        return code, type(exc).__name__ if code is None else ""


def slug(text):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text or "")).strip("_.")[:60] or "x"


def reason_tag(text):
    """A --reason as the end of a bundle's name: lower case, [a-z0-9-] only."""
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]+", "-", str(text or "").lower())).strip("-")[:40].strip("-")


def unit_short(unit):
    u = str(unit or "")
    return u[:-len(".service")] if u.endswith(".service") else u


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def runtime_dirs(sf_home):
    out = [os.environ.get("XDG_RUNTIME_DIR") or ""]
    if hasattr(os, "getuid"):
        out.append("/run/user/%d" % os.getuid())
    out.append(os.path.join(sf_home, "run"))
    return [d for d in out if d and os.path.isdir(d)]


# ------------------------------------------------------------------------------ where things are
class Place:
    """The box side of one SF_HOME (contract 10f table)."""

    def __init__(self, sf_home, data_dir=None):
        self.home = sf_home
        self.env_file = os.path.join(sf_home, "env")
        self.env = load_env(self.env_file)
        self.pending = os.path.join(sf_home, "diag", "pending")
        self.browser = os.path.join(sf_home, "diag", "browser")
        self.data = data_dir or os.environ.get("SF_DATA_DIR") or self.env.get("SF_DATA_DIR") \
            or os.path.join(sf_home, "data")
        self.feedback = os.path.join(self.data, "feedback")

    def value(self, key, default=None):
        return os.environ.get(key) or self.env.get(key) or default


def place_ports(place):
    """The station's ports as this place's env names them, the profile's defaults (ports.py) filling any gap."""
    keys = ("SF_PROFILE", "SF_EDGE_PORT", "SF_KIOSK_PORT", "SF_UDP_MIN", "SF_UDP_MAX")
    return station_ports.from_env_file({k: place.value(k, "") for k in keys})


def stick_candidates(explicit=None):
    """By the label only (contract 10f): an explicit --stick or SF_STICK, wherever findmnt sees the label, then
    the desktop's automount folders /run/media/$USER/SPRINTFORGE (Ubuntu 26.04) and /media/$USER/SPRINTFORGE
    (older releases), each only when it is a mount point. Never other mounts."""
    pw = _pw()
    user = os.environ.get("USER") or (pw.pw_name if pw else "")
    out = [explicit or "", os.environ.get("SF_STICK") or ""]
    try:
        out += label_mounts(STICK_LABEL)
    except Exception:  # noqa: BLE001
        pass
    if user:
        out += [p for p in ("/run/media/%s/%s" % (user, STICK_LABEL), "/media/%s/%s" % (user, STICK_LABEL))
                if _is_mount(p)]
    seen = []
    for p in out:
        if p and p not in seen:
            seen.append(p)
    return seen


def is_our_stick(path):
    return bool(path) and os.path.isfile(os.path.join(path, "START-HERE.txt")) and (
        os.path.isfile(os.path.join(path, "setup.sh")) or os.path.isfile(os.path.join(path, "setup", "manifest.json")))


def _is_mount(path):
    try:
        return os.path.ismount(path)
    except OSError:
        return False


def find_stick(explicit=None, search=True):
    """Our stick: an explicit --stick (or SF_STICK) as given; anything found by the label or at
    /run/media/$USER/SPRINTFORGE or /media/$USER/SPRINTFORGE only when it is a mount point, so a leftover empty
    folder on the box is never taken for the stick and nothing silently lands on the box while saying it went to
    the stick."""
    trusted = {p for p in (explicit, os.environ.get("SF_STICK")) if p}
    for p in ([explicit] if explicit else []) + (stick_candidates(explicit) if search else []):
        if is_our_stick(p) and (p in trusted or _is_mount(p)):
            return os.path.abspath(p)
    return None


def reports_dir(stick):
    """<stick>/reports when it exists (or can be made) and this user may write there, else None."""
    if not stick:
        return None
    reports = os.path.join(stick, "reports")
    try:
        os.makedirs(reports, exist_ok=True)
    except OSError:
        return None
    return reports if os.access(reports, os.W_OK) else None


# ------------------------------------------------------------------------------ copying to the stick
# What may leave the box for the stick: only what diag itself writes (bundles) or the edge writes (feedback).
_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_ALLOWED = {
    "diag": re.compile(r"^(?:summary\.json|system\.txt|services\.txt|runtime\.txt|doctor\.txt|events\.jsonl|setup-page\.html|"
                       r"selftest\.json|logs/%s\.log|screens/%s\.png|selftest/%s\.jpg)$" % (_NAME, _NAME, _NAME)),
    "feedback": re.compile(r"^(?:feedback\.json|screenshot\.png)$"),
}
_ALLOWED_DIRS = {"diag": ("logs", "screens", "selftest"), "feedback": ()}
_NEEDS = {"diag": "summary.json", "feedback": "feedback.json"}


def allowed_file(sub, rel):
    """Is this path (relative to its item folder, with /) one that may be copied to the stick?"""
    return bool(_ALLOWED[sub].match(rel))


def _copy_file(src, dst):
    """One regular file to dst through a .part name, its size checked at every step. Returns the bytes."""
    tmp = dst + ".part"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open_regular(src) as inp:
        expect = os.fstat(inp.fileno()).st_size
        n = 0
        with open(tmp, "wb") as out:
            while True:
                chunk = inp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                n += len(chunk)
            out.flush()
            try:
                os.fsync(out.fileno())
            except OSError:
                pass
    got = os.stat(tmp).st_size
    if not n == expect == got:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise OSError("size mismatch (source %d, read %d, written %d bytes)" % (expect, n, got))
    os.replace(tmp, dst)
    if os.stat(dst).st_size != expect:
        raise OSError("size mismatch after the rename (%d bytes expected)" % expect)
    return n


def copy_item(sub, src, dst):
    """Copy the allowlisted files of one item folder (sub is "diag" or "feedback") to dst. Anything else, and
    any link or special file, is skipped and recorded; our own .part and marker files are left alone. A file of
    the same name in dst (our earlier copy) is replaced; nothing is removed anywhere.
    Returns {"copied": [rel], "bytes", "skipped": [(rel, why)], "errors": [text], "complete"}, complete only
    when every allowed file was copied with its size checked and the folder's own summary.json or
    feedback.json is among them, so the caller marks the item done only then."""
    out = {"copied": [], "bytes": 0, "skipped": [], "errors": [], "complete": False}

    def onerror(exc):
        out["errors"].append("cannot read %s: %s" % (getattr(exc, "filename", None) or src,
                                                     getattr(exc, "strerror", None) or exc))

    try:
        os.makedirs(dst, exist_ok=True)
    except OSError as exc:
        out["errors"].append("cannot make %s: %s" % (dst, exc.strerror or exc))
        return out
    for dirpath, dirs, files in os.walk(src, onerror=onerror):
        here = os.path.relpath(dirpath, src)
        base = "" if here == "." else here.replace(os.sep, "/") + "/"
        keep = []
        for d in sorted(dirs):
            rel = base + d
            try:
                real = stat.S_ISDIR(os.lstat(os.path.join(dirpath, d)).st_mode)
            except OSError:
                real = False
            if not real:
                out["skipped"].append((rel, "a link, not a folder"))
            elif base or d not in _ALLOWED_DIRS[sub]:
                out["skipped"].append((rel, "not on the allowlist"))
            else:
                keep.append(d)
        dirs[:] = keep
        for name in sorted(files):
            rel = base + name
            if name.endswith(".part") or (not base and name == MARKER):
                continue
            path = os.path.join(dirpath, name)
            if not allowed_file(sub, rel):
                out["skipped"].append((rel, "not on the allowlist"))
            elif not is_regular(path):
                out["skipped"].append((rel, "not a regular file (a link or a special file)"))
            else:
                try:
                    out["bytes"] += _copy_file(path, os.path.join(dst, *rel.split("/")))
                    out["copied"].append(rel)
                except (OSError, ValueError) as exc:
                    out["errors"].append("%s: %s" % (rel, getattr(exc, "strerror", None) or exc))
    out["complete"] = not out["errors"] and _NEEDS[sub] in out["copied"]
    if not out["complete"] and not out["errors"]:
        out["errors"].append("%s was not copied" % _NEEDS[sub])
    return out


def _mark(folder, where):
    write_text(os.path.join(folder, MARKER), json.dumps({"utc": utc_now(), "copied_to": where}) + "\n")


def _ready_items(base, needs):
    """Item folders under base that are complete (hold `needs`), oldest first."""
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for name in names:
        path = os.path.join(base, name)
        try:
            real_dir = stat.S_ISDIR(os.lstat(path).st_mode)
        except OSError:
            continue
        if not real_dir or name.startswith("."):
            continue
        if is_regular(os.path.join(path, needs)):
            out.append((name, path))
    return out


def sync_pending(sf_home, data_dir=None, stick=None, to=None, say=None):
    """Copy every pending bundle and feedback item that has no .copied-to-stick marker to the stick
    (<stick>/reports/diag and reports/feedback), or to `to` (<to>/diag and <to>/feedback, no marker).
    Only the allowlisted files are copied (copy_item), and an item is marked only when every one of them
    landed with its size checked; an item that did not is listed in "failed" and tried again next time.
    Never raises (an interrupt included). Returns {"dest", "bundles", "feedback" (the items that landed),
    "failed" (the ones that did not), "skipped" (what was left off the allowlist), "problems"}."""
    res = {"dest": None, "bundles": [], "feedback": [], "failed": [], "skipped": [], "problems": []}
    try:
        place = Place(sf_home, data_dir)
        jobs = []
        for sub, base, needs, done in (("diag", place.pending, "summary.json", res["bundles"]),
                                       ("feedback", place.feedback, "feedback.json", res["feedback"])):
            for name, path in _ready_items(base, needs):
                if to or not is_regular(os.path.join(path, MARKER)):
                    jobs.append((sub, name, path, done))
        if not jobs:                         # nothing waits: the stick is not touched at all
            return res
        if to:
            dest = os.path.abspath(to)
            os.makedirs(dest, exist_ok=True)
        else:
            dest = reports_dir(stick)
        if not dest:
            return res
        res["dest"] = dest
        for sub, name, path, done in jobs:
            try:
                r = copy_item(sub, path, os.path.join(dest, sub, name))
                res["skipped"] += ["%s/%s/%s: %s" % (sub, name, rel, why) for rel, why in r["skipped"]]
                if not r["complete"]:
                    res["failed"].append("%s/%s" % (sub, name))
                    res["problems"] += ["%s/%s: %s" % (sub, name, e) for e in r["errors"][:3]]
                    continue
                if not to:
                    try:
                        _mark(path, "reports/%s/%s" % (sub, name))
                    except OSError as exc:       # it landed; only the box-side marker is missing
                        res["problems"].append("%s/%s landed but could not be marked: %s" % (sub, name, exc))
                done.append(name)
            except Exception as exc:  # noqa: BLE001 - one item never stops the others
                res["failed"].append("%s/%s" % (sub, name))
                res["problems"].append("%s/%s: %s" % (sub, name, exc))
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - never raises into setup or the supervisor
        res["problems"].append(repr(exc) if not isinstance(exc, KeyboardInterrupt) else "interrupted")
    if res["bundles"] or res["feedback"]:
        _say(say, "  Copied %d diagnostic bundle(s) and %d feedback item(s) to %s."
             % (len(res["bundles"]), len(res["feedback"]),
                "the stick (reports/diag, reports/feedback)" if not to else res["dest"]))
    return res


# ------------------------------------------------------------------------------ the parts of a bundle
def system_text(place, clock):
    out = []

    def section(title, body):
        out.append("== %s\n%s\n" % (title, str(body).rstrip()))

    rel = {}
    try:
        for line in read_text("/etc/os-release", 65536, follow=True).splitlines():   # a link on Ubuntu: the OS's own
            if "=" in line:
                k, v = line.split("=", 1)
                rel[k] = v.strip().strip('"')
    except OSError:
        pass
    u = os.uname() if hasattr(os, "uname") else None
    lines = ["os: %s (%s %s)" % (rel.get("PRETTY_NAME", "?"), rel.get("ID", "?"), rel.get("VERSION_ID", "?")),
             "kernel: %s" % (" ".join((u.sysname, u.release, u.version, u.machine)) if u else "?"),
             "python (this run): %s at %s" % (sys.version.split()[0], sys.executable),
             "cpus: %s" % os.cpu_count()]
    try:
        lines.append("load: %s" % " ".join(read_text("/proc/loadavg", 4096).split()[:3]))
        lines.append("up: %.1f h" % (float(read_text("/proc/uptime", 4096).split()[0]) / 3600.0))
    except (OSError, ValueError, IndexError):
        pass
    for key in ("XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP"):
        lines.append("%s: %s" % (key, os.environ.get(key) or "-"))
    lines.append("desktop session in this process: %s" % ("yes" if os.environ.get("DISPLAY") or
                                                           os.environ.get("WAYLAND_DISPLAY") else "no"))
    section("system", "\n".join(lines))
    rc, text = run_cmd(["python3", "--version"], clock, 10)
    section("python3 on PATH", text)
    mem = []
    try:
        for line in read_text("/proc/meminfo", 65536).splitlines():
            if line.split(":")[0] in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                mem.append(line.strip())
    except OSError:
        mem.append("no /proc/meminfo")
    section("memory", "\n".join(mem))
    rc, text = run_cmd(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used,memory.free,"
                        "utilization.gpu,temperature.gpu,pstate", "--format=csv"], clock)
    section("nvidia-smi --query-gpu (exit %s)" % rc, text)
    rc, text = run_cmd(["nvidia-smi"], clock)
    if rc is not None:
        kept = []
        for line in text.splitlines():
            if "Processes:" in line:         # the process table names other users' programs: totals below instead
                if kept and kept[-1].startswith("+"):
                    kept.pop()
                break
            kept.append(line)
        text = "\n".join(kept)
    section("nvidia-smi (the process table is left out; totals below)", text)
    rc, text = run_cmd(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"], clock)
    if rc == 0:
        mib = 0
        rows = [r for r in text.splitlines() if r.strip()]
        for r in rows:
            try:
                mib += int(r.split(",")[-1].strip())
            except ValueError:
                pass
        text = "%d compute process(es) on the GPU, all users, %d MiB in all" % (len(rows), mib)
    section("GPU processes (totals only)", text)
    home = os.path.expanduser("~")
    rc, text = run_cmd(["df", "-h", home] + ([place.home] if os.path.isdir(place.home) else []), clock)
    section("df -h (home, SF_HOME)", text)
    if shutil.which("quota"):
        rc, text = run_cmd(["quota", "-s"], clock)
        section("quota -s (exit %s)" % rc, text)
    else:
        section("quota -s", "quota is not installed")
    return "\n".join(out)


def env_export(env):
    """(lines, other): the allowlisted keys with their values, and the names of every other key. A key with
    TOKEN, SECRET, KEY, PASS, AUTH or COOKIE in its name never has its value exported."""
    shown, other = [], []
    for key in sorted(env):
        if key in ENV_ALLOW and not _SECRET_KEY.search(key):
            shown.append("%s=%s" % (key, str(env[key])[:300]))
        else:
            other.append(key)
    return shown, other


def services_text(place, clock):
    out = []

    def section(title, body):
        out.append("== %s\n%s\n" % (title, str(body).rstrip()))

    names = ["%s.service" % u for u in UNITS] + ["sprintforge.target"]
    if shutil.which("systemctl"):
        rc, text = run_cmd(["systemctl", "--user", "show", "-p", "Id,LoadState,ActiveState,SubState,Result,"
                            "ExecMainStatus,NRestarts,ActiveEnterTimestamp,InactiveEnterTimestamp"] + names, clock)
        section("systemctl --user show (exit %s)" % rc, text)
        rc, text = run_cmd(["systemctl", "--user", "list-units", "--all", "--no-legend", "--plain", "sf-*",
                            "sprintforge.target"], clock)
        section("systemctl --user list-units sf-* (exit %s)" % rc, text)
    else:
        section("systemd", "systemctl is not on this box (foreground supervisor or a container)")
    sup = []
    for base in runtime_dirs(place.home):
        pid_file = os.path.join(base, "sprintforge", "supervisor.pid")
        if is_regular(pid_file):
            try:
                pid = int(read_text(pid_file, 64).strip())
                alive = os.path.exists("/proc/%d" % pid)
            except (OSError, ValueError):
                pid, alive = None, False
            sup.append("%s: pid %s, %s" % (pid_file, pid, "running" if alive else "not running"))
    section("foreground supervisor", "\n".join(sup) or "no supervisor.pid in the runtime folders")
    kiosk, edge = place_ports(place)["SF_KIOSK_PORT"], place_ports(place)["SF_EDGE_PORT"]
    ports = [("sf-ollama", 11535), ("sf-backend", 38110), ("sf-gateway", 38100), ("sf-tts", 38130),
             ("sf-edge https", edge), ("sf-edge kiosk", kiosk)]
    section("ports on 127.0.0.1", "\n".join("%-14s %5d  %s" % (n, p, "open" if port_open(p) else "closed")
                                            for n, p in ports))
    health = []
    gateway = place.value("SF_GATEWAY_URL", "http://127.0.0.1:38100").rstrip("/")
    backend = place.value("SF_BACKEND_URL", "http://127.0.0.1:38110").rstrip("/")
    for label, url in (("gateway", gateway + "/health"), ("backend", backend + "/health"),
                       ("edge kiosk", "http://127.0.0.1:%d/__sf/live/status" % kiosk)):
        if clock.left() < 2:
            health.append("%s: skipped, out of time" % label)
            continue
        status, body = http_get(url)
        health.append("%s %s -> %s %s" % (label, url, status, " ".join(body.split())[:300]))
    section("health (GET, no secret needed)", "\n".join(health))
    gov = []
    paths = [os.environ.get("SF_GOVERNOR_JSON") or ""] + [os.path.join(d, "sprintforge", "governor.json")
                                                         for d in runtime_dirs(place.home)]
    for path in dict.fromkeys(p for p in paths if p):
        if is_regular(path):
            try:
                gov.append("%s:\n%s" % (path, read_text(path, 65536)[:8000]))
            except OSError as exc:
                gov.append("%s: %s" % (path, exc))
    section("governor.json", "\n".join(gov) or "none (not armed yet)")
    inst = []
    cur = os.path.join(place.home, "app", "current")
    inst.append("SF_HOME %s: %s" % (place.home, "present" if os.path.isdir(place.home) else "MISSING"))
    inst.append("app/current -> %s" % (os.readlink(cur) if os.path.islink(cur) else "no link"))
    try:
        inst.append("app versions: %s" % ", ".join(sorted(n for n in os.listdir(os.path.join(place.home, "app"))
                                                          if n != "current")))
    except OSError:
        inst.append("app versions: none")
    for rel in ("state/version",):
        p = os.path.join(place.home, *rel.split("/"))
        if is_regular(p):
            inst.append("%s: %s" % (rel, read_text(p, 4096)[:200].strip()))
    st = os.path.join(place.home, "state", "setup.json")
    if is_regular(st):
        try:
            state = load_json(st)
            keep = {k: state.get(k) for k in ("options", "phases", "plan", "root", "reboot_needed", "stick", "tools",
                                              "updated_utc")}
            keep["installed"] = {k: (v or {}).get("utc") for k, v in (state.get("installed") or {}).items()}
            inst.append("state/setup.json (summary):\n" + json.dumps(keep, indent=1, sort_keys=True))
        except (OSError, ValueError) as exc:
            inst.append("state/setup.json unreadable: %s" % exc)
    section("install", "\n".join(inst))
    if is_regular(place.env_file):
        shown, other = env_export(place.env)
        section("env file (an allowlist of keys; every other key is named, never its value)",
                "\n".join(shown + ["not exported (name only): %s" % (", ".join(other) or "none")]))
    else:
        section("env file", "%s is missing" % place.env_file)
    udir = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config"),
                        "systemd", "user")
    try:
        found = sorted(n for n in os.listdir(udir) if n.startswith(("sf-", "sprintforge")))
    except OSError:
        found = []
    section("user units on disk (%s)" % udir, "\n".join(found) or "none")
    return "\n".join(out)


def _log_block(label, lines, inside=None):
    """(text, dropped): one log's block, the last 400 lines that are not access-log request lines, under a header
    that says how many request lines were dropped (so a quiet log is not mistaken for a log that never spoke)."""
    tail, dropped = log_tail(lines)
    note = "; %d access-log request lines dropped from the last %d read" % (dropped, len(lines)) if dropped else ""
    return "== %s (%slast %d lines%s)\n%s" % (label, inside + ", " if inside else "", LOG_LINES, note,
                                              "\n".join(tail)), dropped


def write_logs(bundle, place, clock, scrub, skipped, dropped=None):
    """logs/<unit>.log: the last 400 lines of the unit's journal and of its supervisor log, without the HTTP
    access-log request lines that would bury the errors (how many were dropped is in each block's header and, per
    file, in `dropped`, which becomes summary.json "access_lines_dropped"); other logs of ours in $SF_HOME/logs the
    same way."""
    dropped = dropped if dropped is not None else {}
    written = []
    journal = shutil.which("journalctl")
    for unit in UNITS:
        parts, count = [], 0
        if journal and clock.left() > 3:
            rc, text = run_cmd(["journalctl", "--user", "-b", "-u", unit + ".service", "-n", str(LOG_READ_LINES), "--no-pager",
                                "-o", "short-iso"], clock, 10)
            if rc == 0 and text.strip() and "-- No entries --" not in text:
                block, n = _log_block("journal", text.splitlines(), "journalctl --user -u %s.service" % unit)
                parts.append(block)
                count += n
        sup = os.path.join(place.home, "logs", unit + ".log")
        if is_regular(sup):
            block, n = _log_block("supervisor log $SF_HOME/logs/%s.log" % unit, tail_lines(sup, LOG_READ_LINES))
            parts.append(block)
            count += n
        if parts:
            write_text(os.path.join(bundle, "logs", unit + ".log"), scrub.text("\n".join(parts)) + "\n")
            written.append(unit)
            dropped["logs/%s.log" % unit] = count
    for path in sorted(glob.glob(os.path.join(glob.escape(place.home), "logs", "*.log"))):
        name = os.path.basename(path)
        if name[:-4] in UNITS or not is_regular(path):
            continue
        safe = slug(name[:-4]) + ".log"                  # only [A-Za-z0-9_.-] names ride to the stick
        block, n = _log_block("$SF_HOME/logs/%s" % name, tail_lines(path, LOG_READ_LINES))
        write_text(os.path.join(bundle, "logs", safe), scrub.text(block + "\n"))
        written.append(name[:-4])
        dropped["logs/%s" % safe] = n
    for path in sorted(glob.glob(os.path.join(glob.escape(place.home), "logs", "appwin", "*.log*"))):
        if is_regular(path):
            safe = "appwin-" + slug(os.path.basename(path)) + ".log"
            block, n = _log_block("app window", tail_lines(path, LOG_READ_LINES))
            write_text(os.path.join(bundle, "logs", safe), scrub.text(block + "\n"))
            written.append(safe)
            dropped["logs/" + safe] = n
    if not written:
        skipped.append({"what": "logs", "why": "no journal entries and no logs in $SF_HOME/logs yet"})


def doctor_text(place, report_dir, stick):
    """The newest doctor output: a setup report's doctor.txt, or sfctl doctor's state/doctor.json."""
    found = []
    globs = [os.path.join(glob.escape(place.home), "reports", "*", "doctor.txt")]
    if stick:
        globs.append(os.path.join(glob.escape(stick), "reports", "*", "doctor.txt"))
    paths = [os.path.join(report_dir, "doctor.txt")] if report_dir else []
    for g in globs:
        paths += glob.glob(g)
    paths.append(os.path.join(place.home, "state", "doctor.json"))
    for p in dict.fromkeys(paths):
        try:
            if is_regular(p):
                found.append((os.lstat(p).st_mtime, p))
        except OSError:
            continue
    if not found:
        return None
    mtime, path = max(found)
    when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))
    if path.endswith(".json"):
        rec = load_json(path)
        body = "\n".join("%-5s %-22s %s" % (r.get("result"), r.get("check"), r.get("reason"))
                         for r in rec.get("results") or [])
        return "== sfctl doctor, %s (profile %s), from %s\n%s\n" % (rec.get("utc") or when, rec.get("profile"), path, body)
    body = read_text(path, 200000)
    return "== doctor output from %s (written %s)\n%s" % (path, when, body)


def events_from_pending(place, own=None):
    """For collect and crash bundles: the newest setup bundle's event history on the box."""
    best = None
    for name, path in _ready_items(place.pending, "events.jsonl"):
        if name == own or "-setup-" not in name:
            continue
        try:
            m = os.lstat(os.path.join(path, "events.jsonl")).st_mtime
        except OSError:
            continue
        if best is None or m > best[0]:
            best = (m, name, path)
    if best is None:
        return None, None
    evs = []
    data, truncated = read_capped(os.path.join(best[2], "events.jsonl"))
    lines = data.decode("utf-8", "replace").splitlines()
    for line in lines[1:] if truncated else lines:       # a cut file starts mid-line: that line is dropped
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            evs.append(ev)
    return evs, best[1]


# ------------------------------------------------------------------------------ screenshots
def find_browsers():
    out = []
    for name in BROWSERS:
        path = shutil.which(name) or ("/snap/bin/%s" % name if os.path.isfile("/snap/bin/%s" % name) else None)
        if path and all(p != path for _n, p in out):
            out.append((name, path))
    return out


FIREFOX_PREFS = """// SprintForge diagnostic screenshots only: silent, no first-run pages, no telemetry.
user_pref("media.volume_scale", "0.0");
user_pref("media.autoplay.default", 5);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
"""


def browser_argv(name, path, url, out_png, profile):
    w, h = SHOT_SIZE
    if name == "firefox":
        return [path, "--headless", "--no-remote", "--profile", profile, "--window-size=%d,%d" % (w, h),
                "--screenshot", out_png, url]
    return [path, "--headless=new", "--disable-gpu", "--mute-audio", "--no-first-run", "--no-default-browser-check",
            "--hide-scrollbars", "--user-data-dir=%s" % profile, "--window-size=%d,%d" % (w, h),
            "--screenshot=%s" % out_png, url]


def take_shot(name, path, url, out_png, profile_root, timeout):
    """One headless screenshot. Returns (ok, why). The browser runs in its own session, muted, with a
    profile of its own under $SF_HOME/diag/browser, and is stopped when the time is up."""
    profile = os.path.join(profile_root, "firefox" if name == "firefox" else "chromium")
    os.makedirs(profile, exist_ok=True)
    if name == "firefox":
        with open(os.path.join(profile, "user.js"), "w", encoding="ascii") as fh:
            fh.write(FIREFOX_PREFS)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
    env["MOZ_HEADLESS"] = "1"
    log_path = os.path.join(profile_root, "browser.log")
    with open(log_path, "ab") as log:
        try:
            proc = subprocess.Popen(browser_argv(name, path, url, out_png, profile), stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=log, env=env, start_new_session=True)
        except OSError as exc:
            return False, "%s could not start (%s)" % (name, exc)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if not _png(out_png):
                return False, "%s took longer than %.0f s" % (name, timeout)
    if _png(out_png):
        return True, None
    return False, "%s exited %s without a PNG" % (name, proc.returncode)


def _png(path):
    try:
        with open_regular(path) as fh:
            return fh.read(8) == PNG_MAGIC
    except OSError:
        return False


def screenshots(bundle, place, clock, skipped, shot_s=SHOT_S):
    shots = []
    page = os.path.join(bundle, "setup-page.html")
    if os.path.isfile(page):
        shots.append(("setup-page.png", "file://" + quote(os.path.abspath(page))))
    kiosk = place_ports(place)["SF_KIOSK_PORT"]
    if port_open(kiosk):
        shots.append(("kiosk-student.png", "http://127.0.0.1:%d/?mode=live#/student" % kiosk))
    else:
        skipped.append({"what": "screens/kiosk-student.png", "why": "the kiosk page (127.0.0.1:%d) does not answer" % kiosk})
    if not shots:
        return
    browsers = find_browsers()
    if not browsers:
        skipped.append({"what": "screens", "why": "no firefox, chromium or google-chrome on this box"})
        return
    os.makedirs(os.path.join(bundle, "screens"), exist_ok=True)
    os.makedirs(place.browser, exist_ok=True)
    for fname, url in shots:
        out_png = os.path.join(bundle, "screens", fname)
        why = None
        for i, (name, path) in enumerate(list(browsers)):
            left = clock.left()
            if left < 3:
                why = "out of time"
                break
            ok, why = take_shot(name, path, url, out_png, place.browser, min(shot_s, left))
            if ok:
                browsers.insert(0, browsers.pop(i))          # the one that worked goes first next time
                why = None
                break
        if why:
            skipped.append({"what": "screens/" + fname, "why": why})


# ------------------------------------------------------------------------------ one bundle
def _unique(name, bases):
    out, n = name, 1
    while any(os.path.exists(os.path.join(b, out)) for b in bases if b):
        n += 1
        out = "%s-%d" % (name, n)
    return out


def _recent_crash(place, unit):
    """True when a crash bundle for this unit was made in the last minute (a restart loop makes one, not fifty)."""
    tag = "-crash-%s" % slug(unit_short(unit))
    now = time.time()
    try:
        for name in os.listdir(place.pending):
            if name.endswith(tag) or (tag + "-") in name:
                if 0 <= now - os.path.getmtime(os.path.join(place.pending, name)) < CRASH_QUIET_S:
                    return name
    except OSError:
        pass
    return None


def runtime_text(place, clock):
    """Live network, TLS, session and executable evidence. Never inspect exam data or browser profiles."""
    lines = ["Configured SF_LAN_IP: " + place.value("SF_LAN_IP", "unset")]
    p = place_ports(place)
    commands = [
        ("addresses (live)", ["ip", "-brief", "address"]),
        ("routes (live)", ["ip", "route", "show"]),
        ("listeners (our ports)", ["ss", "-ltn", "sport = :%d or sport = :%d or sport = :38100 or sport = :38110 or sport = :38130 "
                                   "or sport = :11535" % (p["SF_EDGE_PORT"], p["SF_KIOSK_PORT"])]),
        ("DNS configuration (no lookup)", ["resolvectl", "status"]),
        ("hostname", ["hostname"]),
        ("login sessions", ["loginctl", "show-user", str(os.getuid()) if hasattr(os, "getuid") else "", "-p", "Linger", "-p", "State", "-p", "Sessions"]),
        ("NVIDIA details", ["nvidia-smi", "-q"]),
    ]
    for title, argv in commands:
        rc, text = run_cmd(argv, clock, 5)
        lines.append("== %s (exit %s)\n%s" % (title, rc, text))
    lines.append("== session environment\n" + "\n".join(k + "=" + os.environ.get(k, "unset") for k in
                 ("USER", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE")))
    app = os.path.join(place.home, "app", "current")
    py = os.path.join(place.home, "venvs", "gateway", "bin", "python")
    env = dict(os.environ, **{k: v for k, v in place.env.items() if k.startswith("SF_")})
    env["SF_DIAG_RUNNING"] = "1"
    for title, argv in (("TLS constraints", [py, os.path.join(app, "controller", "tls_ca.py"), "show"]),
                        ("station status", [py, os.path.join(app, "controller", "sfctl.py"), "status"]),
                        ("station doctor (read only, bounded)", [py, os.path.join(app, "controller", "sfctl.py"), "doctor", "--no-start", "--wait", "0"])):
        rc, text = run_cmd(argv, clock, 12, env=env)
        lines.append("== %s (exit %s)\n%s" % (title, rc, text))
    tls = place.value("SF_TLS_DIR", os.path.join(place.home, "tls"))
    for title, argv in (("leaf SANs", ["openssl", "x509", "-in", os.path.join(tls, "leaf.crt"), "-noout", "-dates", "-serial", "-ext", "subjectAltName"]),):
        rc, text = run_cmd(argv, clock, 3)
        lines.append("== %s (exit %s)\n%s" % (title, rc, text))
    # A TLS handshake to loopback only, with no student page or access token.
    try:
        import ssl
        if clock.left() > 2:
            ctx = ssl.create_default_context(cafile=os.path.join(tls, "ca.crt"))
            with socket.create_connection(("127.0.0.1", p["SF_EDGE_PORT"]), timeout=1) as raw:
                with ctx.wrap_socket(raw, server_hostname="localhost") as served:
                    lines.append("== served leaf SHA256\n" + hashlib.sha256(served.getpeercert(binary_form=True)).hexdigest())
    except (OSError, ValueError) as exc:
        lines.append("== served TLS\n" + type(exc).__name__ + ": " + str(exc))
    for venv in ("backend", "gateway", "tts"):
        python = os.path.join(place.home, "venvs", venv, "bin", "python")
        script = "import sys,importlib.metadata as m;print(sys.version);print('\\n'.join(sorted(d.metadata['Name']+'=='+d.version for d in m.distributions())))"
        rc, text = run_cmd([python, "-c", script], clock, 4)
        lines.append("== %s Python and packages (exit %s)\n%s" % (venv, rc, text))
    for browser in BROWSERS:
        if shutil.which(browser):
            rc, text = run_cmd([browser, "--version"], clock, 3)
            lines.append("== browser %s\n%s" % (browser, text))
    hashes = []
    for path in sorted(glob.glob(os.path.join(glob.escape(app), "controller", "*.py"))):
        if os.path.isfile(path) and os.path.getsize(path) <= MAX_READ:
            with open(path, "rb") as handle:
                hashes.append(hashlib.sha256(handle.read()).hexdigest() + "  " + os.path.basename(path))
    lines.append("== installed controller hashes\n" + "\n".join(hashes))
    return "\n".join(lines)


def cap_bundle(bundle, skipped):
    """Bound this newly generated bundle, recording every removed oversized part."""
    files = []
    for root, _dirs, names in os.walk(bundle):
        for name in names:
            path = os.path.join(root, name)
            if is_regular(path):
                files.append((os.path.getsize(path), path))
    total = sum(size for size, _ in files)
    for size, path in sorted(files, reverse=True):
        if total <= MAX_BUNDLE_BYTES - 65536:
            break
        rel = os.path.relpath(path, bundle)
        os.unlink(path)  # only a part just generated here; never a source log or existing report
        total -= size
        skipped.append({"what": rel, "why": "trimmed to keep the bundle below 16 MiB"})


_UNIT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]*$")


def unit_result(unit, clock):
    """Best effort: what systemd knows about a failed unit, `systemctl --user show -p Result -p ExecMainStatus -p
    ExecMainCode UNIT`, as {"Result": "exit-code", "ExecMainStatus": 1, "ExecMainCode": 1} (ExecMainCode 1 is an exit,
    2 and 3 a signal, and then the status is the signal number). OnFailure= starts sf-diag@ with no exit code, so a
    crash bundle under systemd would otherwise say exit_code null. {} when systemd does not answer."""
    name = str(unit or "")
    if not _UNIT_NAME.match(name) or not shutil.which("systemctl"):
        return {}
    if "." not in name:
        name += ".service"
    rc, text = run_cmd(["systemctl", "--user", "show", "-p", "Result", "-p", "ExecMainStatus", "-p", "ExecMainCode",
                        name], clock, 10)
    if rc != 0:
        return {}
    found = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key in ("Result", "ExecMainStatus", "ExecMainCode"):
            value = value.strip()
            found[key] = int(value) if value.isdigit() else value
    return found


def make_bundle(kind, sf_home, reason=None, exit_code=None, phase=None, app_version=None, profile=None,
                stick=None, search_stick=True, data_dir=None, events_list=None, meta=None, report_dir=None,
                unit=None, light=False, screens=True, box_first=True, traceback_text=None, to=None, sync=True,
                total_s=TOTAL_S, shot_s=SHOT_S, say=None, tag=None):
    """Make one bundle and copy everything pending to the stick (or `to`). Never raises. `kind` is any string
    (setup-failed, selftest-failed, collect, crash ...); its name part is kind as [a-z0-9-].
    Returns {"bundle", "name", "on_stick", "copied", "skipped", "error"}. "on_stick" is set only when the
    bundle really is there (on the stick, or in `to`) with its summary.json; when a stick or `to` was in reach
    and the bundle did not land, "error" says why (the bundle itself stays on the box)."""
    res = {"bundle": None, "name": None, "on_stick": None, "copied": None, "skipped": [], "error": None}
    try:
        _make(res, str(kind or "bundle"), sf_home, reason, exit_code, phase, app_version, profile, stick,
              search_stick, data_dir, events_list, meta, report_dir, unit, light, screens, box_first, traceback_text,
              to, sync, total_s, shot_s, say, tag)
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - a bundle never breaks what called it
        res["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        try:
            if res.get("on_stick") and not is_regular(os.path.join(res["bundle"], "summary.json")):
                res["on_stick"] = None        # cut short before its summary: do not claim it is on the stick
        except Exception:  # noqa: BLE001
            pass
    return res


def _say(say, line):
    if say:
        try:
            say(line)
        except (Exception, KeyboardInterrupt):  # noqa: BLE001 - a closed pipe or an interrupt never breaks a bundle
            pass


def _make(res, kind, sf_home, reason, exit_code, phase, app_version, profile, stick, search_stick, data_dir,
          events_list, meta, report_dir, unit, light, screens, box_first, traceback_text, to, sync, total_s, shot_s,
          say, tag=None):
    clock = Clock(total_s)
    started = utc_now()
    place = Place(sf_home, data_dir)
    scrub = Scrubber(read_secrets(sf_home, place.env))
    skipped = res["skipped"]
    stick = find_stick(stick, search=search_stick)
    stick_reports = reports_dir(stick)
    if kind == "crash":
        recent = _recent_crash(place, unit)
        if recent:
            res["error"] = "a crash bundle for %s was made less than a minute ago (%s); not another" % (unit, recent)
            if sync:
                res["copied"] = sync_pending(sf_home, data_dir, stick=stick, to=to)
            return
    tag = reason_tag(tag) or ((reason_tag(kind) or "bundle")
                              + ("-" + slug(unit_short(unit)) if kind == "crash" and unit else ""))
    stick_diag = os.path.join(stick_reports, "diag") if stick_reports else None
    on_box = (box_first and os.path.isdir(sf_home)) or not stick_diag
    name = _unique("%s-%s-%s" % (host_label(), utc_stamp(), tag), [place.pending, stick_diag])
    bundle = os.path.join(place.pending if on_box else stick_diag, name)
    os.makedirs(bundle)
    res["bundle"], res["name"] = bundle, name
    if not on_box:
        res["on_stick"] = bundle

    def part(what, fn):
        if clock.left() < 1:
            skipped.append({"what": what, "why": "out of time (the bundle stops at about %d s)" % total_s})
            return
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - the next part still runs
            skipped.append({"what": what, "why": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    dropped = {}                              # access-log request lines left out of each log tail (summary.json)
    unit_info = {}
    if kind == "crash" and unit and exit_code is None:     # sf-diag@ under systemd: nobody handed over an exit code
        unit_info = unit_result(unit, clock)
        status = unit_info.get("ExecMainStatus")
        if unit_info.get("Result") not in (None, "success") and unit_info.get("ExecMainCode") == 1 \
                and isinstance(status, int):
            exit_code = status                             # CLD_EXITED: the status is an exit code, not a signal

    part("system.txt", lambda: write_text(os.path.join(bundle, "system.txt"), scrub.text(system_text(place, clock))))
    part("services.txt", lambda: write_text(os.path.join(bundle, "services.txt"),
                                            scrub.text(services_text(place, clock))))
    if light:
        skipped.append({"what": "logs", "why": "a light bundle (setup-ok) carries no logs"})
    else:
        part("logs", lambda: write_logs(bundle, place, clock, scrub, skipped, dropped))

    def doctor():
        text = doctor_text(place, report_dir, stick)
        if text is None:
            skipped.append({"what": "doctor.txt", "why": "no doctor output on the box or the stick yet"})
        else:
            write_text(os.path.join(bundle, "doctor.txt"), scrub.text(text))
    part("doctor.txt", doctor)
    if not light:
        part("runtime.txt", lambda: write_text(os.path.join(bundle, "runtime.txt"), scrub.text(runtime_text(place, clock))))

    source = {"from": "this run"}

    def page():
        evs = events_list
        if evs is None:
            evs, src_name = events_from_pending(place, own=name)
            source["from"] = ("bundle %s" % src_name) if src_name else None
        if not evs:
            skipped.append({"what": "events.jsonl, setup-page.html", "why": "no setup page history (no setup ran "
                            "in this process and no earlier setup bundle is on the box)"})
            return
        clean = [scrub.obj(ev) for ev in evs if isinstance(ev, dict)]
        write_text(os.path.join(bundle, "events.jsonl"), "".join(json.dumps(ev, sort_keys=True) + "\n" for ev in clean))
        m = scrub.obj(dict(meta or {}, box=(meta or {}).get("box") or socket.gethostname()))
        note = None if source["from"] == "this run" else "From the most recent setup run on this box (%s)" % source["from"]
        write_text(os.path.join(bundle, "setup-page.html"),
                   uipage.render_replay(clean, meta=m, host=host_label(), utc=started, note=note))
    part("events.jsonl", page)

    if light:
        skipped.append({"what": "screens", "why": "a light bundle (setup-ok) has no screenshots"})
    elif not screens:
        skipped.append({"what": "screens", "why": "left out for this kind (%s) so nothing running is slowed" % kind
                        if kind == "crash" else "left out for this run"})
    elif not on_box:
        skipped.append({"what": "screens", "why": "the bundle went straight to the stick (no box folder for a "
                        "browser to write in)"})
    else:
        part("screens", lambda: screenshots(bundle, place, clock, skipped, shot_s))

    cap_bundle(bundle, skipped)
    files = []
    for dirpath, _dirs, names in os.walk(bundle):
        for n in names:
            rel = os.path.relpath(os.path.join(dirpath, n), bundle).replace(os.sep, "/")
            if allowed_file("diag", rel) and is_regular(os.path.join(dirpath, n)):
                files.append(rel)
    summary = {"schema": SCHEMA, "kind": kind[:60], "reason": reason, "app_version": app_version or _app_version(place),
               "sfsetup": VERSION, "profile": profile or place.value("SF_PROFILE") or None, "phase": phase,
               "exit_code": exit_code, "utc_started": started, "utc_finished": utc_now(), "host": host_label(),
               "bundle": name, "unit": unit_short(unit) if unit else None, "light": bool(light),
               "written_to": "box" if on_box else "stick", "events_from": source["from"],
               "files": sorted(files + ["summary.json"]), "skipped": skipped, "seconds": clock.spent(),
               "python": sys.version.split()[0]}
    if dropped or not light:
        summary["access_lines_dropped"] = dropped
    if unit_info:
        summary["unit_result"] = unit_info
    if traceback_text:
        summary["traceback"] = traceback_text[-6000:]
    write_text(os.path.join(bundle, "summary.json"), json.dumps(scrub.obj(summary), indent=2, sort_keys=True) + "\n")
    if sync:
        copied = res["copied"] = sync_pending(sf_home, data_dir, stick=stick, to=to)
        if on_box and copied["dest"]:
            if name in copied["bundles"]:
                res["on_stick"] = os.path.join(copied["dest"], "diag", name)
            else:
                res["error"] = "the bundle is on the box but did not land in %s (%s)" % (
                    copied["dest"], "; ".join(copied["problems"][:2]) or "it was not copied")
    _say(say, "  Diagnostic bundle: %s%s" % (res["on_stick"] or bundle, "" if res["on_stick"] else "  (on the box only)"))


def _app_version(place):
    for rel in ("state/version",):
        try:
            v = read_text(os.path.join(place.home, *rel.split("/")), 4096)[:100].strip()
            if v:
                return v
        except OSError:
            pass
    cur = os.path.join(place.home, "app", "current")
    return os.path.basename(os.readlink(cur)) if os.path.islink(cur) else None


# ------------------------------------------------------------------------------ the collect command
def _mute_stdout():
    """After a BrokenPipeError: point stdout at /dev/null so nothing else (the exit flush included) raises."""
    try:
        fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(fd, sys.stdout.fileno())
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 - stdout is not a real file (a test capture), or already gone
        pass


def _out(text=""):
    """print() that never raises: a closed pipe (BrokenPipeError) or a closed stdout ends the output, not collect."""
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        _mute_stdout()


def collect_main(opts):
    """python3 -m sfsetup collect [--stick S] [--sf-home H] [--to DIR] [--crash UNIT] [--reason TEXT]. Works on a
    broken or half-done install and never raises (a closed pipe and Ctrl-C included). --reason is cut to
    [a-z0-9-], stored as summary.json "reason" and used as the end of the bundle's name.
    Exit 0: the bundle landed on the stick (or in --to); 5: no writable stick, everything stayed on the box;
    1: failure (nothing written, or a stick or --to was there and the bundle did not land)."""
    try:
        raw = getattr(opts, "sf_home", None) or os.environ.get("SF_HOME") or "~/sprintforge"
        sf_home = os.path.abspath(os.path.expanduser(raw))
        crash = getattr(opts, "crash", None)
        to = getattr(opts, "to", None)
        why = reason_tag(getattr(opts, "reason", None))
        explicit = os.path.abspath(opts.stick) if getattr(opts, "stick", None) else None
        kind = "crash" if crash else "collect"
        _out("SprintForge collect: a diagnostic bundle for the laptop (about a minute at most).")
        res = make_bundle(kind, sf_home, reason=why or (("%s failed (systemd OnFailure)" % crash) if crash
                                                       else "collect asked for by hand"),
                          unit=crash, stick=explicit, search_stick=True,
                          to=os.path.abspath(os.path.expanduser(to)) if to else None,
                          screens=not crash, say=_out, tag=why if why and not crash else None)
        return _collect_exit(res, to)
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001
        try:
            _out("collect could not finish: %s: %s" % (type(exc).__name__, str(exc)[:300]))
        except (Exception, KeyboardInterrupt):  # noqa: BLE001
            pass
        return 1


def _collect_exit(res, to):
    """Say what happened and return collect's exit status (0 landed, 5 box only, 1 failed)."""
    copied = res.get("copied") or {}
    others = [b for b in copied.get("bundles") or [] if b != res.get("name")]
    feedback = copied.get("feedback") or []
    if res.get("bundle") is None:
        _out("  %s" % (res.get("error") or "No bundle could be written."))
        if copied.get("dest") and (others or feedback):
            _out("  Copied %d earlier bundle(s) and %d feedback item(s) to %s." % (len(others), len(feedback),
                                                                                 copied["dest"]))
        return 0 if (res.get("error") or "").startswith("a crash bundle") else 1
    if others or feedback:
        _out("  Also copied %d earlier bundle(s) and %d feedback item(s)." % (len(others), len(feedback)))
    for p in copied.get("problems") or []:
        _out("  NOTE: could not copy %s" % p)
    if copied.get("skipped"):
        _out("  NOTE: left off the stick (not on the allowlist): %s" % "; ".join(copied["skipped"][:4]))
    if res["skipped"]:
        _out("  Left out: %s" % "; ".join("%s (%s)" % (s["what"], s["why"]) for s in res["skipped"][:6]))
    made = is_regular(os.path.join(res["bundle"], "summary.json"))
    if res.get("on_stick") and made:
        if not to:
            _out("  Eject the stick in Files before pulling it (right-click SPRINTFORGE, then Eject).")
        return 0
    if not made:
        _out("  The bundle could not be finished: %s" % (res.get("error") or "summary.json was not written"))
        return 1
    if res.get("error") or to or copied.get("dest"):         # a place was in reach and the bundle did not land
        _out("  The bundle is on the box in %s but did not reach %s: %s"
             % (res["bundle"], "the folder given with --to" if to else "the stick",
                res.get("error") or "it was not copied"))
        return 1
    _out("  The stick was not found or is read-only, so the bundle waits on the box in %s. It goes to the "
         "stick at the next collect or setup run with the stick plugged in." % os.path.dirname(res["bundle"]))
    return 5
