"""INSTALL (b)-(i): everything that does not need root, all under $SF_HOME, read straight from the stick.

There is no staging copy (contract 10e): each payload file is verified (sha256) and written once to
its final place (stage.py). Transient files go to $SF_HOME/tmp/<item> and are deleted when that item
finishes; the uv cache is deleted after the last venv.

(b) python-build-standalone and uv, extracted from the stick to $SF_HOME/tools
(c) venvs: uv venv --python <tools python>, then uv pip install --no-index --find-links <stick wheel
    folder> -r <stick lock>. The venvs share one uv cache during the run, so the two torch venvs
    hard-link the same files instead of holding two copies.
(d) Ollama runtime to ollama/<ver>; model blobs before manifests into ollama/models
(e) models, avatars and clips to their targets
(f) the app tar to app/<ver>, app/current flipped; the data dir seeded once, never overwritten
(g) $SF_HOME/env, the EnvironmentFile of every unit (contract section 4)
(h) user units into ~/.config/systemd/user (rendered from deploy/ubuntu/systemd), daemon-reload, NOT enabled
(i) TLS through the app's controller/tls_ca.py; the CA certificate is copied to the report
"""
import base64
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

from . import events
from . import manifest as mf
from . import ports as station_ports
from . import stage as src
from . import uiplan
from . import units
from .util import (SetupError, human, is_archive, lan_ip, qrun, quote, sha256_file, tar_top_level, utc_now,
                   utc_stamp)

OLLAMA_HOSTPORT = "127.0.0.1:11535"
APP_TOP_DIRS = ("controller", "upstream", "config", "dist", "deploy")
PYPI = "https://pypi.org/simple"

# Honest progress (contract 10g rules 1 and 7, events of 10h). Every `count` and `waiting` event of this
# module carries this step id. The venv, Ollama and TLS parts are the "setup" step of the page; install_items
# itself runs inside the "copy" step, so the view must show the newest count or waiting event of a working step.
PROGRESS_STEP = "setup"
DISTINFO_POLL_S = 0.5               # how often the venv is looked at for newly installed packages


# ------------------------------------------------------------------------------ helpers
def _installed_ok(ctx, item, check_path):
    rec = ctx.state["installed"].get(item["id"]) or {}
    return rec.get("fp") == mf.fingerprint(item) and (check_path is None or os.path.exists(check_path))


def _mark_installed(ctx, item, **extra):
    if ctx.dry:
        return
    rec = {"fp": mf.fingerprint(item), "target": item["target"], "utc": utc_now()}
    rec.update(extra)
    ctx.state["installed"][item["id"]] = rec
    src.Placed(ctx).forget(item["target"])          # the fingerprint covers the item's files from now on
    ctx.state.save()


def _skip(ctx, label):
    ctx.report.step("install", label, "skip", "already installed")
    events.item_end("kept", note="already installed")


def _source(ctx, item, f):
    """verified_source, with a stick miss and no network source turned into one clear error."""
    try:
        return src.verified_source(ctx, item, f)
    except src.StickMiss as exc:
        raise SetupError("%s: %s, and the item has no network source. Rebuild the stick (build_usb.py) and run "
                         "setup again; finished items are kept." % (item["id"], exc))


def _fresh_extract(ctx, tar_path, final_dir, strip, what=None):
    """Extract into <final>.sfsetup-new, then swap it in. An older copy is kept as <final>.old-<utc>."""
    tmp = final_dir + ".sfsetup-new"
    if ctx.dry:
        ctx.dry_note("extract %s -> %s" % (tar_path, final_dir))
        return
    events.item_note("unpacking")
    _wait("Unpacking %s onto the box's disk" % (what or os.path.basename(final_dir)))
    if os.path.exists(tmp):
        shutil.rmtree(tmp)          # our own half-finished extraction from an interrupted run
    ctx.extract(tar_path, tmp, strip=strip)
    if os.path.lexists(final_dir):
        os.replace(final_dir, final_dir + ".old-" + utc_stamp())
    os.replace(tmp, final_dir)


def service_env(ctx, extra=None):
    """os.environ plus the values of $SF_HOME/env (what the units see)."""
    env = dict(os.environ)
    env.update(units.load_env_file(ctx.paths.env_file) if os.path.isfile(ctx.paths.env_file) else env_values(ctx))
    env["SF_HOME"] = ctx.paths.root
    if extra:
        env.update(extra)
    return env


def sfctl_env(ctx, extra=None):
    """os.environ plus only the SF_* and NO_PROXY values of $SF_HOME/env (as the bin/sfctl wrapper does):
    sfctl keeps the person's HOME and session so systemctl --user reaches their user manager."""
    env = dict(os.environ)
    values = units.load_env_file(ctx.paths.env_file) if os.path.isfile(ctx.paths.env_file) else dict(env_values(ctx))
    env.update({k: v for k, v in values.items() if k.startswith("SF_") or k in ("NO_PROXY", "no_proxy")})
    env["SF_HOME"] = ctx.paths.root
    if extra:
        env.update(extra)
    return env


def _port_open(hostport, timeout=1.0):
    host, port = hostport.rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


# ------------------------------------------------------------------------------ honest progress (contract 10g, 10h)
# Only events are added here: what gets installed, and what is checked, is decided by the code below them.
def _count(label, done, total, current=None):
    """Countable work: `count` {step, label, done, total, current}."""
    events.count(PROGRESS_STEP, label, done, total, current=current)


def _wait(text):
    """Work that cannot be counted: `waiting` {step, text}. The view counts the seconds itself."""
    events.waiting(PROGRESS_STEP, text)


_UV_ADDED = re.compile(r"^\s*\+\s+([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)")
_UV_SUMMARY = re.compile(r"^\s*(Resolved|Prepared|Installed|Audited)\s+(\d+)\s+packages?\b")
_NAME_SEP = re.compile(r"[-_.]+")


def norm_name(name):
    """The PEP 503 form uv prints: runs of - _ . become one hyphen, lower case."""
    return _NAME_SEP.sub("-", name).lower()


def lock_names(lock_path):
    """Normalized package names pinned in a box lock (name==version lines, see build_usb.box_requirements)."""
    names = []
    try:
        with open(lock_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line[0] in "#-":
                    continue
                m = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", line)
                if m:
                    names.append(norm_name(m.group(0)))
    except OSError:
        return []
    return names


def venv_package_total(item, lock_path):
    """How many packages uv installs into a fresh venv: the lock's pins, else the wheel files of the item."""
    names = set(lock_names(lock_path))
    if names:
        return len(names)
    return sum(1 for f in item["files"] if f["path"].lower().endswith(".whl"))


class UvProgress:
    """Turns what `uv pip install` does into count events: "Installing packages for <what>: n of N: <package>".

    Sources, all measured: uv's " + name==version" lines as they stream, and the dist-info folders that appear in
    the venv (_DistInfoWatch). A package seen by both counts once. N starts as the lock's pin count and becomes
    uv's own "Installed N packages" figure when uv prints it. Until the first package is installed the work is
    uncountable (unpacking), so only a `waiting` event is sent. A real uv prints its package list when it
    finishes, so the count may arrive in one step; it is never ahead of what uv or the venv showed."""

    def __init__(self, label, total, what=None, count=None, wait=None):
        self.label = label
        self.total = int(total or 0)
        self.what = what or "this environment"
        self._count = count or _count
        self._wait = wait or _wait
        self.seen = set()
        self.extra = 0                      # packages known to be in the venv without being seen one by one
        self.last = None                    # (done, total) of the newest count event
        self.lock = threading.RLock()

    def begin(self):
        self._wait("Unpacking the packages for %s. The count starts when the first one is installed." % self.what)

    def saw(self, name):
        """One package is installed (a uv line or a new dist-info folder)."""
        with self.lock:
            key = norm_name(name)
            if not key or key in self.seen:
                return
            self.seen.add(key)
            self.total = max(self.total, len(self.seen) + self.extra)
            self._emit(key)

    def _emit(self, current=None):
        done = len(self.seen) + self.extra
        if self.last == (done, self.total) and current is None:
            return
        self.last = (done, self.total)
        self._count(self.label, done, self.total, current=current)

    def feed(self, line):
        """One line of uv's output."""
        with self.lock:
            m = _UV_ADDED.match(line)
            if m:
                self.saw(m.group(1))
                return
            m = _UV_SUMMARY.match(line)
            if not m:
                return
            kind, n = m.group(1), int(m.group(2))
            if kind == "Resolved":
                self._wait("Unpacking the %d packages for %s. The count starts when the first one is installed."
                           % (n, self.what))
            elif kind == "Prepared":
                if not self.seen:
                    self._wait("Installing the %d unpacked packages for %s." % (n, self.what))
            elif kind == "Installed" and n:     # uv's own figure for what it puts into the venv now
                self.total = max(n, len(self.seen))
                self._emit()
            elif kind == "Audited" and n:       # everything was in the venv already
                self.total = n

    def finish(self):
        """uv exited 0: everything the lock pins is in the venv, so the count ends at the total."""
        with self.lock:
            if not (self.total or self.seen):
                return
            self.total = max(self.total, len(self.seen))
            self.extra = max(self.extra, self.total - len(self.seen))
            self._emit()


class _DistInfoWatch:
    """Counts the packages that appear in the venv while uv installs them (a finished install leaves
    <name>-<version>.dist-info/RECORD). Daemon thread; it never raises."""

    def __init__(self, venv, progress, interval=0.5):
        self.pattern = os.path.join(venv, "lib", "python*", "site-packages", "*.dist-info")
        self.progress = progress
        self.interval = interval
        self.stop_event = threading.Event()
        self.base = self._names()
        self.thread = threading.Thread(target=self._run, name="sfsetup-distinfo", daemon=True)

    def _names(self):
        out = set()
        try:
            for path in glob.glob(self.pattern):
                if os.path.isfile(os.path.join(path, "RECORD")):
                    out.add(os.path.basename(path)[:-len(".dist-info")])
        except Exception:  # noqa: BLE001
            pass
        return out

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.stop_event.set()
        self.thread.join(2.0)

    def _run(self):
        try:
            while not self.stop_event.wait(self.interval):
                for name in sorted(self._names() - self.base):
                    self.progress.saw(name.split("-", 1)[0])
        except Exception:  # noqa: BLE001
            pass


def run_streamed(ctx, argv, on_line, env=None, cwd=None, timeout=None):
    """ctx.run(argv, check=True) with the output read line by line. The command is announced and reported the
    same way, every line still reaches the terminal (stderr, as uv writes it) and the setup page's log, and the
    same errors are raised. on_line(line) sees each line as it arrives (a failure in it never stops the run)."""
    argv = [str(a) for a in argv]
    if ctx.dry:
        return ctx.run(argv, env=env, cwd=cwd, timeout=timeout)
    shown = quote(argv)
    ctx.say("  $ %s" % shown)
    if ctx.report:
        ctx.report.event("command", cmd=shown, sudo=False)
    own_group = {"start_new_session": True} if os.name == "posix" else {}      # so a timeout can end uv's children too
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace", **own_group)
    except FileNotFoundError:
        raise SetupError("%s is not installed on this box (needed for: %s)" % (argv[0], shown))
    timed_out = []

    def _end():
        try:
            if own_group:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except (OSError, ValueError):
            pass

    def _kill():
        timed_out.append(True)
        _end()

    timer = threading.Timer(timeout, _kill) if timeout else None
    if timer:
        timer.daemon = True
        timer.start()
    tail = []
    try:
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            tail = (tail + [line[-8192:]])[-80:]
            try:
                sys.stderr.write(line + "\n")
                sys.stderr.flush()
            except (OSError, ValueError):
                pass
            events.log(line)
            try:
                on_line(line)
            except Exception as exc:  # noqa: BLE001 - the page's counting must never stop the install
                events.ui_error(exc)
        rc = proc.wait()
    finally:
        if timer:
            timer.cancel()
        if proc.poll() is None:
            _end()
            proc.wait()
        proc.stdout.close()
    if timed_out:
        from .util import diagnostic_tail
        evidence = diagnostic_tail("\n".join(tail))
        if ctx.report:
            ctx.report.event("command_failed", exit_code=-1, output_tail=evidence, timed_out=True)
        events.log("Command timed out: " + evidence)
        raise SetupError("Timed out after %s s: %s\n%s" % (timeout, shown, evidence))
    if rc != 0:
        from .util import diagnostic_tail
        evidence = diagnostic_tail("\n".join(tail))
        if ctx.report:
            evidence = ctx.report.scrub(evidence)
            ctx.report.event("command_failed", exit_code=rc, output_tail=evidence)
        events.log("Command failed (exit %s): %s" % (rc, evidence))
        raise SetupError("Command failed (exit %d): %s\n%s" % (rc, shown, evidence))
    return rc, "", ""


def _run_uv_install(ctx, argv, venv, progress):
    """The `uv pip install` of one venv, with the package count. Dry run: ctx.run's own note, no events."""
    if ctx.dry:
        ctx.run(argv, env=uv_env(ctx), timeout=3600)
        return
    progress.begin()
    watch = _DistInfoWatch(venv, progress, DISTINFO_POLL_S).start()
    try:
        run_streamed(ctx, argv, progress.feed, env=uv_env(ctx), timeout=3600)
    finally:
        watch.stop()
    progress.finish()


def _top_level_waiting(path, what):
    """tar_top_level reads the whole archive (a gzip is decompressed to list it): say so, it can take a while."""
    try:
        size = " (%s)" % human(os.path.getsize(path)) if os.path.isfile(path) else ""
    except OSError:
        size = ""
    _wait("Reading the list of files inside the %s archive%s" % (what, size))
    return tar_top_level(path)


# ------------------------------------------------------------------------------ (b) tools
def tool_layout(tar_path):
    """(name, strip) for a tool archive: python-build-standalone -> python, uv -> uv."""
    with tarfile.open(tar_path) as tf:
        names = [n[2:] if n.startswith("./") else n for n in tf.getnames()]
    if any(n == "python/bin/python3" or n.startswith("python/bin/python3.") for n in names):
        return "python", 1
    for n in names:
        parts = n.split("/")
        if parts[-1] == "uv" and len(parts) <= 2:
            return "uv", len(parts) - 1
    return None, 0


def install_tool(ctx, item):
    named = item["target"].startswith("tools/")           # the builder names it: tools/python, tools/uv
    if named and _installed_ok(ctx, item, ctx.paths.under(item["target"])):
        return _skip(ctx, "tools:" + item["target"].split("/", 1)[1])
    for f in item["files"]:
        path, _how = _source(ctx, item, f)
        if not ctx.dry and os.path.isfile(path):
            _wait("Reading the list of files inside the %s archive (%s)" % (item["id"], human(os.path.getsize(path))))
        name, strip = tool_layout(path) if os.path.isfile(path) else (None, 0)
        if not name:
            name = item["id"]
            strip = 1 if os.path.isfile(path) and len(tar_top_level(path)) == 1 else 0
        if named:
            name = item["target"].split("/", 1)[1]
        final = os.path.join(ctx.paths.tools, *name.split("/"))
        _fresh_extract(ctx, path, final, strip, what="the %s tool" % name)
        ctx.report.step("install", "tools:" + name, "done" if not ctx.dry else "dry-run", f["path"])
    src.clean_tmp(ctx, item)
    if not ctx.dry:
        if os.path.exists(ctx.paths.python):
            _wait("Testing the Python runtime (it must import ssl, sqlite3 and venv)")
            ctx.run([ctx.paths.python, "-c", "import sys, ssl, sqlite3, venv; print(sys.version.split()[0])"])
        if os.path.exists(ctx.paths.uv):
            ctx.run([ctx.paths.uv, "--version"])
    _mark_installed(ctx, item)


# ------------------------------------------------------------------------------ (c) venvs
def uv_cache(paths):
    return os.path.join(paths.home, ".cache", "uv")


def uv_env(ctx):
    env = dict(os.environ)
    env.update({"UV_CACHE_DIR": uv_cache(ctx.paths), "UV_PYTHON_DOWNLOADS": "never", "UV_NO_PROGRESS": "1",
                "UV_LINK_MODE": "hardlink"})
    return env


def wheelhouse_commands(paths, item, lock, find_links, index_url=None):
    """The two uv commands for one venv (also printed by --dry-run)."""
    venv = paths.under(item["target"])
    create = [paths.uv, "venv", "--python", paths.python, venv]
    inst = [paths.uv, "pip", "install", "--python", os.path.join(venv, "bin", "python")]
    if index_url:
        inst += ["--index-url", index_url]
        if "pypi.org" not in index_url:
            inst += ["--extra-index-url", PYPI]
    else:
        inst.append("--no-index")
    for d in sorted(set(find_links)):
        inst += ["--find-links", d]
    inst += ["-r", lock]
    return venv, create, inst


def install_wheelhouse(ctx, item):
    """Wheels are verified on the stick and installed from there. Only a split wheel is rejoined into
    $SF_HOME/tmp/<item>. If a wheel on the stick is damaged, every good wheel goes to that temp folder
    instead, so uv never sees the bad file; the missing ones come from the item's pip index."""
    venv = ctx.paths.under(item["target"])
    py = os.path.join(venv, "bin", "python")
    if _installed_ok(ctx, item, py):
        return _skip(ctx, "venv:" + item["target"])
    if not ctx.dry:
        for need in (ctx.paths.uv, ctx.paths.python):
            if not os.path.exists(need):
                raise SetupError("%s is missing: the stick has no tool item for it, or it failed to extract." % need)
    nf = item.get("network_fallback") or {}
    locks = [f for f in item["files"] if mf.is_lock(f["path"])]
    wheels = [f for f in item["files"] if f["path"].lower().endswith(".whl")]
    lock_path, _ = _source(ctx, item, locks[0])
    links, missing, damaged = {}, [], False
    for f in wheels:
        try:
            links[f["path"]] = src.verified_source(ctx, item, f)[0]
        except src.StickMiss as exc:
            if not nf.get("index_url"):
                raise SetupError("%s: %s, and the item has no pip index to fall back to. Rebuild the stick."
                                 % (item["id"], exc))
            missing.append(f["path"])
            damaged = damaged or bool(ctx.stick and os.path.isfile(src.stick_path(ctx.stick, f["path"])))
    if damaged and not ctx.dry:
        holding = src.tmp_dir(ctx, item)
        for f in wheels:
            if f["path"] in links and not links[f["path"]].startswith(holding + os.sep):
                dest = os.path.join(holding, os.path.basename(f["path"]))
                src.copy_verified(ctx.stick, f, dest, say=ctx.say)
                links[f["path"]] = dest
    find_links = {os.path.dirname(p) for p in links.values()} or {os.path.dirname(lock_path)}
    if missing:
        if ctx.no_network:
            raise SetupError("%s: %d wheel(s) are missing or damaged on the stick and need the network (%s), but "
                             "--no-network is set." % (item["id"], len(missing), nf["index_url"]))
        ctx.say("  %d wheel(s) were missing or damaged on the stick; uv falls back to %s" % (len(missing), nf["index_url"]))
        ctx.report.event("network_fallback", path=item["id"], url=nf["index_url"])
        events.item_note("downloading the missing packages",
                         source="%d package file(s) downloaded from %s" % (len(missing), uiplan.host_name(nf["index_url"])))
    venv, create, inst = wheelhouse_commands(ctx.paths, item, lock_path, find_links,
                                             nf["index_url"] if missing else None)
    events.item_note("installing the packages")
    label = uiplan.venv_label(item)
    venv_name = item["target"].rsplit("/", 1)[-1]
    purpose = uiplan.VENV_PURPOSE.get(venv_name, venv_name)
    progress = UvProgress("Installing packages for %s" % purpose, venv_package_total(item, lock_path), what=purpose)
    with events.substep(uiplan.venv_sub_id(item), label, dry=ctx.dry,
                        activity_text="Building the %s%s. This is one of the longer parts." % (label[0].lower(), label[1:])):
        if not os.path.exists(py):
            ctx.run(create, env=uv_env(ctx))
        _run_uv_install(ctx, inst, venv, progress)
        if not ctx.dry:
            ctx.run([py, "-c", "import sys; print(sys.version.split()[0])"])
            _wait("Checking that the installed packages for %s fit together (uv pip check)" % purpose)
            rc, out, _ = ctx.run([ctx.paths.uv, "pip", "check", "--python", py], capture=True, check=False,
                                 env=uv_env(ctx))
            if rc != 0:
                ctx.say("  WARNING: uv pip check reports problems in %s:\n    %s"
                        % (venv, "\n    ".join(out.strip().splitlines()[-5:])))
    src.clean_tmp(ctx, item)
    ctx.report.step("install", "venv:" + item["target"], "done" if not ctx.dry else "dry-run",
                    "network index used" if missing else "offline, from the stick")
    _mark_installed(ctx, item)


def clean_uv_cache(ctx):
    """The uv cache only matters while the venvs are built (the venvs hard-link its files)."""
    cache = uv_cache(ctx.paths)
    if ctx.dry:
        ctx.dry_note("delete the uv cache %s after the last venv (the venvs keep their own links)" % cache)
        return
    if os.path.isdir(cache):
        _wait("Deleting the temporary package cache (the environments keep their own copies)")
        shutil.rmtree(cache, ignore_errors=True)
        ctx.report.step("install", "uv-cache", "done", "transient cache deleted")


# ------------------------------------------------------------------------------ (d) Ollama
def find_file(root, rel_suffix):
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(dirpath, name)
            if p.replace(os.sep, "/").endswith("/" + rel_suffix):
                return p
    return None


def install_ollama_runtime(ctx, item):
    final = ctx.paths.under(item["target"])
    if _installed_ok(ctx, item, final):
        return _skip(ctx, "ollama-runtime")
    with events.substep("ollama", uiplan.OLLAMA_LABEL, dry=ctx.dry):
        _install_ollama_runtime(ctx, item, final)


def _install_ollama_runtime(ctx, item, final):
    for f in item["files"]:
        path, _how = _source(ctx, item, f)
        strip = 0
        if os.path.isfile(path):
            tops = tar_top_level(path) if ctx.dry else _top_level_waiting(path, "Ollama")
            if len(tops) == 1 and tops[0] not in ("bin", "lib"):
                strip = 1
        _fresh_extract(ctx, path, final, strip, what="Ollama")
    src.clean_tmp(ctx, item)
    binary = os.path.join(final, "bin", "ollama")
    if not ctx.dry:
        if not os.path.isfile(binary):
            binary = find_file(final, "bin/ollama")
        if not binary:
            raise SetupError("The Ollama archive has no bin/ollama.")
        env = dict(os.environ, OLLAMA_HOST=OLLAMA_HOSTPORT)     # never talks to another team's 11434
        _wait("Testing the Ollama program (ollama -v)")
        rc, out, err = ctx.run([binary, "-v"], capture=True, check=False, env=env)
        if "version" not in (out + err).lower():
            raise SetupError("%s -v did not report a version (exit %s)." % (binary, rc))
        ctx.state["tools"]["ollama_bin"] = binary
    ctx.report.step("install", "ollama-runtime", "done" if not ctx.dry else "dry-run", item["target"])
    _mark_installed(ctx, item, binary=binary)


def ollama_bin(ctx):
    return ctx.state["tools"].get("ollama_bin") or os.path.join(ctx.paths.ollama, "<version>", "bin", "ollama")


def ollama_env(ctx):
    return dict(os.environ, OLLAMA_HOST=OLLAMA_HOSTPORT, OLLAMA_MODELS=ctx.paths.ollama_models,
                HOME=ctx.paths.home, OLLAMA_NOPRUNE="1")


def _ollama_pull(ctx, tag):
    binary = ollama_bin(ctx)
    env = ollama_env(ctx)
    if ctx.dry:
        ctx.dry_note("start %s serve on %s, run: ollama pull %s, then stop it" % (binary, OLLAMA_HOSTPORT, tag))
        return
    proc = None
    if not _port_open(OLLAMA_HOSTPORT):
        os.makedirs(ctx.paths.logs, exist_ok=True)
        log = open(os.path.join(ctx.paths.logs, "ollama-pull.log"), "ab")
        proc = subprocess.Popen([binary, "serve"], env=env, stdout=log, stderr=log, start_new_session=True)
        _wait("Starting Ollama on its own port so it can download the model")
        for _ in range(120):
            if _port_open(OLLAMA_HOSTPORT):
                break
            time.sleep(0.5)
    try:
        _wait("Downloading %s from Ollama's library (ollama pull). Ollama checks every piece it downloads." % tag)
        ctx.run([binary, "pull", tag], env=env, timeout=7200)
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()


def _ollama_manifest_problems(models_dir, manifest_path):
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError) as exc:
        return ["%s is unreadable (%s)" % (manifest_path, type(exc).__name__)]
    digests = [l.get("digest") for l in m.get("layers") or []] + [(m.get("config") or {}).get("digest")]
    out = []
    for d in digests:
        if d and not os.path.isfile(os.path.join(models_dir, "blobs", d.replace(":", "-"))):
            out.append("blob %s missing for %s" % (d[:19], os.path.basename(manifest_path)))
    return out


def _ollama_file_name(f):
    """A short, plain name for one Ollama model file: its blob digest or its manifest tag."""
    base = f["path"].rsplit("/", 1)[-1]
    if "/blobs/" in f["path"]:
        return "blob %s" % base.replace("sha256-", "")[:12]
    return "manifest %s" % base


def install_ollama_model(ctx, item):
    first = ctx.paths.under(mf.placement(item, item["files"][-1]))
    if _installed_ok(ctx, item, first):
        return _skip(ctx, "ollama-model:" + item["id"])
    placed = src.Placed(ctx)
    files = sorted(item["files"], key=lambda f: (0 if "/blobs/" in f["path"] else 1, f["path"]))
    manifests, missing, counts = [], [], {}
    count_label = "Placing the language model files (blobs first, then the manifest)"
    if not ctx.dry:
        _count(count_label, 0, len(files))
    for n, f in enumerate(files, 1):
        dst_rel = mf.placement(item, f)
        how = src.place(ctx, item, f, dst_rel, placed)
        counts[how] = counts.get(how, 0) + 1
        if how == "missing":
            missing.append(f["path"])
        elif "/manifests/" in f["path"]:
            manifests.append(ctx.paths.under(dst_rel))
        if not ctx.dry:
            _count(count_label, n, len(files), current=_ollama_file_name(f))
    placed.save()
    tag = (item.get("network_fallback") or {}).get("ollama_pull")
    if missing:
        if ctx.no_network:
            raise SetupError("%s: %d file(s) are missing or damaged on the stick and need `ollama pull %s`, but "
                             "--no-network is set." % (item["id"], len(missing), tag))
        ctx.report.event("network_fallback", path=item["id"], url="ollama pull " + tag)
        events.item_note("downloading from Ollama's library",
                         source="Downloaded from Ollama's library (Ollama checks every piece it downloads)")
        _ollama_pull(ctx, tag)
    if not ctx.dry:
        problems = []
        for m in manifests:
            problems += _ollama_manifest_problems(ctx.paths.under(item["target"]), m)
        if problems:
            raise SetupError("Ollama model %s is incomplete: %s" % (item["id"], "; ".join(problems[:5])))
    ctx.report.step("install", "ollama-model:" + item["id"], "done" if not ctx.dry else "dry-run",
                    "pulled %s" % tag if missing else _counts(counts))
    _mark_installed(ctx, item)


def _counts(counts):
    return ", ".join("%d %s" % (n, k) for k, n in sorted(counts.items())) or "nothing to do"


# ------------------------------------------------------------------------------ (e) models, avatars, clips
def install_files(ctx, item):
    """Models are written straight to their target. Under data/ (avatars, clips) an existing file is
    replaced only when it is still exactly what an earlier install of this item wrote; anything the
    app or a person changed is kept."""
    target = ctx.paths.under(item["target"])
    data = mf.under_data(item["target"])
    if _installed_ok(ctx, item, target):
        return _skip(ctx, "%s:%s" % (item["kind"], item["id"]))
    ours = dict((ctx.state["installed"].get(item["id"]) or {}).get("files") or {})
    placed = src.Placed(ctx)

    def may_replace(rel):
        path = os.path.join(target, *rel.split("/"))
        return rel in ours and os.path.isfile(path) and sha256_file(path) == ours[rel]

    written, kept, counts = {}, 0, {}
    ctx.mkdir(target)
    for f in item["files"]:
        if is_archive(f["path"]):
            path, _how = _source(ctx, item, f)
            if not ctx.dry:
                _wait("Unpacking %s onto the box's disk" % uiplan.item_name(item)[0])
            names = ctx.extract(path, target, overwrite=not data, may_replace=may_replace if data else None)
            src.clean_tmp(ctx, item)
            if data:
                for n in names:
                    written[n] = sha256_file(os.path.join(target, *n.split("/")))
            counts["extracted"] = counts.get("extracted", 0) + 1
            continue
        dst_rel = mf.placement(item, f)
        dst = ctx.paths.under(dst_rel)
        rel = dst_rel[len(item["target"]) + 1:]
        if data and not ctx.dry and os.path.exists(dst):
            if placed.ok(dst_rel, dst, f):
                written[rel] = f["sha256"]
                counts["kept"] = counts.get("kept", 0) + 1
                continue
            if not may_replace(rel):
                kept += 1
                continue
        how = src.place(ctx, item, f, dst_rel, placed)
        counts[how] = counts.get(how, 0) + 1
        written[rel] = f["sha256"]
    placed.save()
    src.clean_tmp(ctx, item)
    if kept:
        ctx.say("  kept %d file(s) in %s that were changed on the box" % (kept, item["target"]))
    ctx.report.step("install", "%s:%s" % (item["kind"], item["id"]), "done" if not ctx.dry else "dry-run",
                    item["target"] + " (%s)" % _counts(counts) + (", %d changed file(s) kept" % kept if kept else ""))
    if data:
        ours.update(written)
        _mark_installed(ctx, item, files=ours)
    else:
        _mark_installed(ctx, item)


# ------------------------------------------------------------------------------ (f) app
def install_app(ctx, item, app_version):
    with events.substep("app", uiplan.APP_LABEL, dry=ctx.dry):
        _install_app(ctx, item, app_version)


def _install_app(ctx, item, app_version):
    fp = mf.fingerprint(item)
    name = app_version
    dest = os.path.join(ctx.paths.app, name)
    rec = ctx.state["installed"].get(item["id"]) or {}
    if os.path.isdir(dest) and rec.get("fp") != fp:
        name = "%s-%s" % (app_version, fp[:8])          # same version string, different content: keep both
        dest = os.path.join(ctx.paths.app, name)
    if os.path.isdir(dest) and (rec.get("fp") == fp or rec.get("dir") == name):
        ctx.report.step("install", "app", "skip", "app %s already unpacked" % name)
    else:
        ctx.mkdir(ctx.paths.app)
        for f in item["files"]:
            path, _how = _source(ctx, item, f)
            strip = 0
            if os.path.isfile(path):
                tops = tar_top_level(path) if ctx.dry else _top_level_waiting(path, "SprintForge app")
                if len(tops) == 1 and tops[0] not in APP_TOP_DIRS:
                    strip = 1
            _fresh_extract(ctx, path, dest, strip, what="the SprintForge app")
        src.clean_tmp(ctx, item)
        ctx.report.step("install", "app", "done" if not ctx.dry else "dry-run", "app/%s" % name)
    # upstream/models -> $SF_HOME/models/upstream (contract 2), and upstream/data -> $SF_HOME/data/upstream,
    # where the stick's prepared avatars land (the backend reads ./data/avatars/<id> from upstream/)
    _link_dir(ctx, os.path.join(dest, "upstream", "models"), os.path.join(ctx.paths.models, "upstream"))
    _link_dir(ctx, os.path.join(dest, "upstream", "data"), os.path.join(ctx.paths.data, "upstream"))
    ctx.symlink(name, ctx.paths.app_current)
    ctx.write(os.path.join(ctx.paths.state, "version"), app_version + "\n")
    seed_data(ctx, dest)
    if not ctx.dry:
        rec = {"fp": fp, "target": item["target"], "utc": utc_now(), "dir": name}
        ctx.state["installed"][item["id"]] = rec
        ctx.state.save()


def _link_dir(ctx, link, tgt):
    """Point an app folder at a folder outside the release, so it survives updates and rollback."""
    ctx.mkdir(tgt)
    rel = os.path.relpath(tgt, os.path.dirname(link))
    if ctx.dry:
        ctx.symlink(rel, link)
    elif not os.path.isdir(os.path.dirname(link)):
        ctx.say("  WARNING: the app has no %s folder, so %s was not linked." % (os.path.dirname(link), link))
    elif os.path.islink(link) or not os.path.lexists(link):
        ctx.symlink(rel, link)
    elif os.path.isdir(link) and not os.listdir(link):
        os.rmdir(link)                      # an empty placeholder folder from the export
        ctx.symlink(rel, link)
    else:
        ctx.say("  WARNING: %s is a non-empty folder; left as is (expected a link to %s)." % (link, tgt))


def seed_data(ctx, app_dir):
    """First-install seed of SF_DATA_DIR from the app's config samples. Never overwrites."""
    ctx.mkdir(ctx.paths.data, 0o700)
    banks_src = os.path.join(app_dir, "config", "question-banks")
    banks_dst = os.path.join(ctx.paths.data, "banks")
    if not os.path.exists(banks_dst) and (ctx.dry or os.path.isdir(banks_src)):
        if ctx.dry:
            ctx.dry_note("seed %s from %s (only because it does not exist yet)" % (banks_dst, banks_src))
        else:
            shutil.copytree(banks_src, banks_dst)
    courses_src = os.path.join(app_dir, "config", "courses.json")
    courses_dst = os.path.join(ctx.paths.data, "courses.json")
    if not os.path.exists(courses_dst) and (ctx.dry or os.path.isfile(courses_src)):
        ctx.copy_file(courses_src, courses_dst, 0o600)
    ctx.report.step("install", "data-seed", "done" if not ctx.dry else "dry-run", "existing data kept")


# ------------------------------------------------------------------------------ (g) env file
def runtime_base(sf_root):
    """The runtime folder the services and sfctl use, by sfctl's rule: $XDG_RUNTIME_DIR when it is a
    usable folder, else /run/user/<uid> when it is, else $SF_HOME/run (Docker). Nothing is created."""
    candidates = [os.environ.get("XDG_RUNTIME_DIR") or ""]
    if hasattr(os, "getuid"):
        candidates.append("/run/user/%d" % os.getuid())
    for raw in candidates:
        if raw and os.path.isdir(raw) and os.access(raw, os.W_OK):
            return raw
    return os.path.join(sf_root, "run")


def kept_feedback(ctx):
    """SF_FEEDBACK as the existing env file has it (1 when there is none): a team that set SF_FEEDBACK=0 before the
    review keeps it off when setup or resume rewrites the file. Read-only, also in a dry run; never raises."""
    try:
        value = units.load_env_file(ctx.paths.env_file).get("SF_FEEDBACK", "")
    except (OSError, ValueError):
        return "1"
    return value if re.match(r"^[A-Za-z0-9._-]{1,16}$", value) else "1"


def env_values(ctx):
    """The unit EnvironmentFile (contract sections 4 and 10e). No secrets: the professor token and the
    internal secret live only under the runtime folder, written by sfctl start; this file only names
    the secret's place (SF_INTERNAL_SECRET_FILE). The install-time constants are written here once per
    setup run: SF_LAN_IP (the default-route IP, so aioice, tls_ca and the URLs agree), SF_ICE_LOOPBACK=1
    when a desktop exists (its browser is the kiosk; also --kiosk and the Docker test), and NO_PROXY /
    no_proxy for 127.0.0.1 and localhost, so a proxy set for the team never sees our local calls.
    SF_FEEDBACK=1 turns on the testers' Feedback button for Sprint 2 (contract 10f; 0 turns it off). A value already
    in the file is kept (kept_feedback), so SF_FEEDBACK=0 set before the review survives a re-run. With
    --no-systemd SF_NO_SYSTEMD=1 tells sfctl in any shell that the foreground supervisor runs the services.
    The ports come from ports.for_profile (2026-11-09): the box writes SF_EDGE_PORT=8600, SF_KIOSK_PORT=8699 and
    UDP 8601-8698 (the team range); laptop8g keeps 8443, 8444 and 50000-50199. SF_* values in setup's own
    environment override them."""
    p = ctx.paths
    opts = ctx.opts
    h = p.home
    desktop = bool((getattr(ctx, "facts", None) or {}).get("desktop_installed"))
    extra = [("SF_NO_SYSTEMD", "1")] if getattr(opts, "no_systemd", False) else []
    try:
        saved = units.load_env_file(p.env_file) if os.path.isfile(p.env_file) else {}
    except (OSError, ValueError):
        saved = {}
    ports = station_ports.for_profile(opts.profile)
    explicit = "1" if getattr(opts, "airgap", False) else os.environ.get("SF_AIRGAP", saved.get("SF_AIRGAP", "auto"))
    active = explicit == "1" or getattr(opts, "auto_airgap", False) or lan_ip() == "127.0.0.1"
    extra += [("SF_AIRGAP", explicit), ("SF_AIRGAP_ACTIVE", "1" if active else "0")]
    return extra + [
        ("SF_PROFILE", opts.profile),
        ("SF_HOME", p.root),
        ("SF_DATA_DIR", p.data),
        ("SF_TLS_DIR", p.tls),
        ("SF_OLLAMA_URL", "http://" + OLLAMA_HOSTPORT),
        ("SF_BACKEND_URL", "http://127.0.0.1:38110"),
        ("SF_GATEWAY_URL", "http://127.0.0.1:38100"),
        ("SF_BACKEND_PYTHON", p.venv_python("backend")),
        ("SF_LAN_IP", "127.0.0.1" if active else lan_ip()),
        ("SF_EDGE_PORT", str(ports["SF_EDGE_PORT"])),
        ("SF_KIOSK_PORT", str(ports["SF_KIOSK_PORT"])),
        ("SF_UDP_MIN", str(ports["SF_UDP_MIN"])),
        ("SF_UDP_MAX", str(ports["SF_UDP_MAX"])),
        ("SF_ICE_LOOPBACK", "1"),
        ("SF_FEEDBACK", kept_feedback(ctx)),
        ("SF_INTERNAL_SECRET_FILE", os.path.join(runtime_base(p.root), "sprintforge", "internal-secret")),
        ("NO_PROXY", "127.0.0.1,localhost"),
        ("no_proxy", "127.0.0.1,localhost"),
        ("HOME", h),
        ("XDG_CACHE_HOME", os.path.join(h, ".cache")),
        ("NUMBA_CACHE_DIR", os.path.join(h, ".cache", "numba")),
        ("HF_HOME", os.path.join(h, ".cache", "huggingface")),
        ("TORCH_HOME", os.path.join(h, ".cache", "torch")),
        ("HF_HUB_OFFLINE", "1"),
        ("TRANSFORMERS_OFFLINE", "1"),
        ("HF_HUB_DISABLE_TELEMETRY", "1"),
        ("DO_NOT_TRACK", "1"),
        ("PYTHONUTF8", "1"),
    ]


def env_text(values):
    lines = ["# SprintForge unit environment, written by sfsetup %s. Re-running setup rewrites it." % utc_now(),
             "# Contract section 4. No secrets here."]
    lines += ["%s=%s" % (k, v) for k, v in values]
    return "\n".join(lines) + "\n"


def write_env(ctx):
    values = env_values(ctx)
    for k in ("HOME", "XDG_CACHE_HOME", "NUMBA_CACHE_DIR", "HF_HOME", "TORCH_HOME"):
        ctx.mkdir(dict(values)[k], 0o700)
    ctx.mkdir(ctx.paths.logs, 0o700)
    text = env_text(values)
    old = None
    if os.path.isfile(ctx.paths.env_file):
        with open(ctx.paths.env_file, "r", encoding="utf-8") as fh:
            old = fh.read()
    if old is not None and old.split("\n", 1)[-1] == text.split("\n", 1)[-1]:
        ctx.report.step("install", "env", "skip", "unchanged")
        return values
    if old is not None and not ctx.dry:
        shutil.copyfile(ctx.paths.env_file, ctx.paths.env_file + ".prev-" + utc_stamp())
    ctx.write(ctx.paths.env_file, text, 0o644, what="unit environment, contract section 4")
    ctx.report.step("install", "env", "done" if not ctx.dry else "dry-run", ctx.paths.env_file)
    return values


# ------------------------------------------------------------------------------ (h) units and the sfctl wrapper
SFCTL_WRAPPER = """#!/bin/sh
# SprintForge control, written by sfsetup. Usage: ~/sprintforge/bin/sfctl start [--kiosk]|stop|status|logs|doctor|bench|rollback
SF_HOME="$(cd "$(dirname "$0")/.." && pwd)"
export SF_HOME
sf_airgap_override=${SF_AIRGAP-}
if [ -f "$SF_HOME/env" ]; then
  while IFS= read -r line; do
    case "$line" in SF_*=*|NO_PROXY=*|no_proxy=*) export "$line" ;; esac
  done < "$SF_HOME/env"
fi
case "$sf_airgap_override" in 0|1) export SF_AIRGAP="$sf_airgap_override" ;; esac
PY="$SF_HOME/venvs/gateway/bin/python"
[ -x "$PY" ] || PY="$SF_HOME/tools/python/bin/python3"
[ -x "$PY" ] || PY=python3
exec "$PY" "$SF_HOME/app/current/controller/sfctl.py" "$@"
"""


def user_unit_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "systemd", "user")


def install_command(ctx):
    if ctx.opts.no_systemd:
        return  # isolated foreground rehearsals do not edit the login shell
    import shlex
    folder = os.path.expanduser("~/.local/bin")
    ctx.mkdir(folder)
    ctx.write(os.path.join(folder, "sprintforge"), "#!/bin/sh\nexec " + shlex.quote(os.path.join(ctx.paths.bin, "sfctl")) + ' "$@"\n',
              0o755, what="SprintForge command")
    rcfile = os.path.expanduser("~/.bashrc")
    text = ""
    if os.path.isfile(rcfile):
        with open(rcfile, encoding="utf-8") as handle:
            text = handle.read()
    marker = "# SprintForge command PATH"
    if marker not in text:
        ctx.write(rcfile, text + '\n' + marker + '\ncase ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac\n# End SprintForge command PATH\n',
                  0o644, what="PATH in new Bash terminals without logging in again")


def unit_values(ctx, tls_leaf):
    """@NAME@ values for the templates. TLS_LEAF_ARGS is kept for older templates only: sf-edge.service now
    names `tls_ca.py leaf` itself, so its ExecStartPre can only ever issue a leaf."""
    return {"SF_HOME": ctx.paths.root, "OLLAMA_BIN": ollama_bin(ctx), "SFSETUP": ctx.paths.sfsetup,
            "TLS_LEAF_ARGS": tls_leaf}


def install_units(ctx, template_dir, tls_leaf):
    values = unit_values(ctx, tls_leaf)
    dest = ctx.paths.units if ctx.opts.no_systemd else user_unit_dir()
    if template_dir is None:
        if not ctx.dry:
            raise SetupError("The unit templates were not found in the app (deploy/ubuntu/systemd) or next to sfsetup.")
        ctx.dry_note("render %s from app/current/deploy/ubuntu/systemd (inside the app tar) into %s"
                     % (", ".join(units.UNIT_FILES), dest))
        ctx.dry_note("write %s (sfctl wrapper)" % os.path.join(ctx.paths.bin, "sfctl"))
        if not ctx.opts.no_systemd:
            ctx.dry_note("run: systemctl --user daemon-reload   (units are not enabled at boot)")
        return dest
    if not ctx.dry and not os.path.isfile(values["OLLAMA_BIN"]):
        ctx.say("  WARNING: no Ollama binary at %s (the stick has no ollama-runtime item?); sf-ollama will "
                "not start until one is installed." % values["OLLAMA_BIN"])
    ctx.mkdir(dest)
    optional = [n for n in units.OPTIONAL_UNIT_FILES if os.path.isfile(os.path.join(template_dir, n))]
    for name in list(units.UNIT_FILES) + optional:
        with open(os.path.join(template_dir, name), "r", encoding="utf-8") as fh:
            text = units.render(fh.read(), values)
        ctx.write(os.path.join(dest, name), text, 0o644, what="user unit")
    ctx.mkdir(ctx.paths.bin)
    ctx.write(os.path.join(ctx.paths.bin, "sfctl"), SFCTL_WRAPPER, 0o755, what="sfctl wrapper")
    install_command(ctx)
    if ctx.opts.no_systemd:
        ctx.report.step("install", "units", "done" if not ctx.dry else "dry-run",
                        "rendered to %s for the foreground supervisor" % dest)
        return dest
    rc, _, err = ctx.run(["systemctl", "--user", "daemon-reload"], check=False, capture=True)
    if not ctx.dry:
        _, out, _ = ctx.run(["systemctl", "--user", "show", "-p", "LoadState", "--value", "sprintforge.target"],
                            capture=True, check=False, show=False)
        if rc != 0 or out.strip() != "loaded":
            raise SetupError("systemctl --user does not reach this user's service manager (%s). Log in to the "
                             "team profile on the box desktop and run setup from a terminal there, or add "
                             "--no-systemd to run SprintForge in the foreground."
                             % ((err or "").strip()[:160] or "LoadState=%s" % out.strip()))
    ctx.report.step("install", "units", "done" if not ctx.dry else "dry-run", "%s (not enabled at boot)" % dest)
    return dest


# ------------------------------------------------------------------------------ (i) TLS
def tls_commands(py, tls_py):
    """Find the CA and leaf subcommands of controller/tls_ca.py from its --help."""
    rc, out, err = qrun([py, tls_py, "--help"], timeout=30)
    text = (out or "") + "\n" + (err or "")
    choices = []
    for m in re.finditer(r"\{([A-Za-z0-9_,-]+)\}", text):
        choices += m.group(1).split(",")

    def pick(cands, default):
        for c in cands:
            if c in choices:
                return c
        return default

    return {"ca": pick(["init", "ensure-ca", "ensure", "ca", "create-ca", "make-ca", "setup"], "init"),
            "leaf": pick(["leaf", "issue-leaf", "issue", "renew-leaf", "renew"], "leaf"),
            "choices": choices, "help_rc": rc}


def tool_python(ctx):
    gw = ctx.paths.venv_python("gateway")
    if os.path.exists(gw):
        return gw
    if os.path.exists(ctx.paths.python):
        return ctx.paths.python
    return gw if ctx.dry else "python3"


def ca_thumbprint(pem_path):
    with open(pem_path, "r", encoding="ascii", errors="replace") as fh:
        pem = fh.read()
    m = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", pem, re.S)
    if not m:
        return None
    der = base64.b64decode("".join(m.group(1).split()))
    return hashlib.sha1(der).hexdigest().upper()


def setup_tls(ctx):
    """Make (or keep) the box CA with the app's tls_ca.py and copy its certificate to the report.
    tls_ca.py init reuses a valid CA and only makes a new one when it is missing, close to expiry,
    or no longer covers the box's names or SF_LAN_IP's subnet (it reads SF_LAN_IP from the env file
    written in step g). After install only sfctl start may make a new CA; sf-edge's ExecStartPre
    (tls_ca.py leaf) issues a leaf at every start and never touches the CA."""
    app = ctx.paths.app_current
    tls_py = os.path.join(app, "controller", "tls_ca.py")
    py = tool_python(ctx)
    env = dict(env_values(ctx))
    if env.get("SF_AIRGAP_ACTIVE") == "1":
        ctx.say("air-gapped mode: on-box only; certificates are not needed")
        return "leaf"
    if ctx.dry:
        ctx.dry_note("run: %s %s init  (SF_TLS_DIR=%s), then copy ca.crt to the report"
                     % (py, tls_py, ctx.paths.tls))
        return "leaf"
    if not os.path.isfile(tls_py):
        raise SetupError("controller/tls_ca.py is missing from the app (%s). This app build predates the "
                         "TLS step; rebuild the stick." % tls_py)
    cmds = tls_commands(py, tls_py)
    ctx.mkdir(ctx.paths.tls, 0o700)
    ca_crt = os.path.join(ctx.paths.tls, "ca.crt")
    ca_key = os.path.join(ctx.paths.tls, "ca.key")
    _wait("Making the box's security certificate (tls_ca.py %s)" % cmds["ca"])
    ctx.run([py, tls_py, cmds["ca"]], env=service_env(ctx), cwd=app)
    ctx.report.step("install", "tls-ca", "done", "tls_ca.py %s" % cmds["ca"])
    if not (os.path.isfile(ca_crt) and os.path.isfile(ca_key)):
        raise SetupError("tls_ca.py %s did not leave ca.crt and ca.key in %s." % (cmds["ca"], ctx.paths.tls))
    if os.stat(ca_key).st_mode & 0o077:
        os.chmod(ca_key, 0o600)
    thumb = ca_thumbprint(ca_crt)
    ctx.report.copy_in(ca_crt, "sprintforge-ca.crt")
    ctx.report.save_text("REMOVE-CA.txt", (
        "Trust the box's HTTPS on a Windows laptop (current user only, no admin):\n"
        "  certutil -user -addstore Root <this folder>\\sprintforge-ca.crt\n\n"
        "Remove it after the review:\n"
        "  certutil -user -delstore Root %s\n" % (thumb or "<SHA-1 thumbprint of sprintforge-ca.crt>")))
    return cmds["leaf"]


# ------------------------------------------------------------------------------ dispatch
ORDER = ("tool", "wheelhouse", "ollama-runtime", "ollama-model", "model", "avatar", "clips", "app")


def install_items(ctx, m, items):
    src.clean_tmp(ctx)                  # leftovers of an interrupted run: only sfsetup writes there
    for kind in ORDER:
        batch = [i for i in items if i["kind"] == kind]
        for item in batch:
            ctx.say("  %s %s -> %s" % (kind, item["id"], item["target"] if kind != "app" else "app/" + m["app_version"]))
            name, what = uiplan.item_name(item)
            events.item_begin(item["id"], name, mf.item_bytes(item), what=what, note="starting")
            try:
                if kind == "tool":
                    install_tool(ctx, item)
                elif kind == "wheelhouse":
                    install_wheelhouse(ctx, item)
                elif kind == "ollama-runtime":
                    install_ollama_runtime(ctx, item)
                elif kind == "ollama-model":
                    install_ollama_model(ctx, item)
                elif kind == "app":
                    install_app(ctx, item, m["app_version"])
                else:
                    install_files(ctx, item)
            except BaseException as exc:
                events.item_end("failed", note=str(exc)[:240] if isinstance(exc, Exception) else "interrupted",
                                item_id=item["id"])
                raise
            events.item_end("dry" if ctx.dry else "done", note="dry run: would be copied and checked" if ctx.dry else None,
                            item_id=item["id"])
        if kind == "wheelhouse" and batch:
            clean_uv_cache(ctx)
    src.clean_tmp(ctx)


def http_ok(url, timeout=3):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 500
    except Exception:  # noqa: BLE001
        return False
