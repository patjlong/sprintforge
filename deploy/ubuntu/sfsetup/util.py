"""Shared helpers: errors, the dry-run aware runner, hashing, safe file and tar operations."""
import hashlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import threading
from collections import deque

from . import events

CHUNK = 4 * 1024 * 1024
ERROR_TAIL_CHARS = 8192
ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar")


class SetupError(Exception):
    """A step failed in a way a person has to fix. The message says what to do."""


class UserAbort(Exception):
    """The person answered no at the plan."""


class StopBeforeVerify(Exception):
    """INSTALL finished but the box needs a reboot (or IT) before VERIFY can run."""

    def __init__(self, message, reboot=False):
        super().__init__(message)
        self.reboot = reboot


class AlreadyRunning(Exception):
    """Another setup run (Launch this, setup.sh or sfsetup resume, in another window) holds this box's setup lock.
    Not a failure and not a Cancel: main() prints ALREADY_RUNNING_LINE and exits 7 (contract 10g)."""


ALREADY_RUNNING_LINE = "SprintForge Setup or Start is already running in another window. Wait for its final result."


class Pending(Exception):
    """INSTALL finished, but a root step this user cannot run (no sudo) blocks VERIFY: the GPU driver.
    Not a failure: the box owner runs the listed commands, then `sfsetup resume` carries on."""


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def utc_stamp():
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime())


def human(n):
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%d B" % n


def out(msg=""):
    """print() for the flow's own lines; with the setup page up, the line also goes to its log."""
    print(msg, flush=True)
    events.log(msg)


def quote(argv):
    return " ".join(shlex.quote(str(a)) for a in argv)


def diagnostic_tail(text):
    """Bounded failed-command evidence. Never retain credential values or private key bodies."""
    text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)",
                  "<private key hidden>", str(text), flags=re.S)
    text = re.sub(r"(?i)((?:token|api[_-]?key|secret|password|passwd|authorization|[?&][kt])"
                  r"\s*[=:]\s*)(?:Bearer\s+)?[^\s&\"'<>]+", r"\1<hidden>", text)
    text = re.sub(r"(?i)(Bearer\s+)\S+", r"\1<hidden>", text)
    text = re.sub(r"\b(?:gh[pousr]_|github_pat_|hf_|sk-|xox[bap]-)[A-Za-z0-9_-]+", "<hidden>", text)
    # A truncated key body has no header. Suppress long base64-looking opaque strings too.
    text = re.sub(r"[A-Za-z0-9+/=_-]{48,}", "<opaque value hidden>", text)
    return text[-ERROR_TAIL_CHARS:]


def run_with_stderr_tail(argv, cwd=None, env=None, timeout=None):
    """Stream both channels while retaining their last 80 bounded lines."""
    process = subprocess.Popen(argv, cwd=cwd, env=env, text=True, errors="replace",
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout, stderr = deque(maxlen=80), deque(maxlen=80)

    def drain(pipe, chunks, terminal):
        try:
            for chunk in iter(pipe.readline, ""):
                chunks.append(chunk[-ERROR_TAIL_CHARS:])
                try:
                    terminal.write(chunk)
                    terminal.flush()
                except (OSError, ValueError):
                    pass
        finally:
            pipe.close()

    readers = [threading.Thread(target=drain, args=(process.stdout, stdout, sys.stdout), daemon=True),
               threading.Thread(target=drain, args=(process.stderr, stderr, sys.stderr), daemon=True)]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        for reader in readers:
            reader.join(timeout=5)
        raise subprocess.TimeoutExpired(argv, timeout, output="".join(stdout), stderr="".join(stderr)) from None
    for reader in readers:
        reader.join()
    return subprocess.CompletedProcess(argv, process.returncode, "".join(stdout)[-ERROR_TAIL_CHARS:], "".join(stderr)[-ERROR_TAIL_CHARS:])


def default_route_ip():
    """IPv4 the default route leaves from (a routing lookup: no packet is sent), or None. The same rule
    as controller/tls_ca.py probe_default_route(); install writes the result into $SF_HOME/env as
    SF_LAN_IP once, and sfctl, tls_ca and the aioice patch read that value."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))      # TEST-NET-1: picks the default-route source, sends nothing
        ip = s.getsockname()[0]
        return None if ip.startswith(("127.", "0.")) else ip
    except OSError:
        return None
    finally:
        s.close()


def lan_ip():
    """SF_LAN_IP when it is set and a valid IPv4, else the default-route IP, else 127.0.0.1."""
    forced = (os.environ.get("SF_LAN_IP") or "").strip()
    if forced:
        try:
            if ipaddress.ip_address(forced).version == 4:
                return forced
        except ValueError:
            pass
    return default_route_ip() or "127.0.0.1"


def available_lan_ip():
    address = default_route_ip()
    if address:
        return address
    rc, text, _ = qrun(["ip", "-o", "-4", "addr", "show", "scope", "global"], timeout=3)
    if rc == 0:
        for line in text.splitlines():
            parts = line.split()
            if len(parts) > 3 and not parts[1].startswith(("docker", "br-", "veth", "virbr")):
                try:
                    ip = ipaddress.ip_address(parts[3].split("/")[0])
                    if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified):
                        return str(ip)
                except ValueError:
                    pass
    return None


def label_mounts(label):
    """Where a filesystem with this label is mounted now (findmnt), [] without findmnt or a match."""
    rc, out, _ = qrun(["findmnt", "-rn", "-o", "TARGET", "-S", "LABEL=%s" % label], timeout=10)
    if rc != 0 or not out:
        return []
    return [re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), line.strip())
            for line in out.splitlines() if line.strip()]


def qrun(argv, timeout=30, env=None):
    """Quiet read-only command for checks. Returns (rc, stdout, stderr); rc is None if the tool is missing."""
    exe = shutil.which(argv[0]) if not os.path.isabs(argv[0]) else argv[0]
    if not exe or not os.path.exists(exe):
        return None, "", "not found"
    try:
        p = subprocess.run([exe] + list(argv[1:]), capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", "timeout"
    except OSError as exc:
        return -2, "", repr(exc)


def sha256_file(path, progress=None):
    h = hashlib.sha256()
    done = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
            done += len(block)
            if progress:
                progress(done)
    return h.hexdigest()


def is_archive(path):
    low = path.lower()
    return any(low.endswith(s) for s in ARCHIVE_SUFFIXES)


def atomic_write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".sfsetup-tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def atomic_json(path, obj, mode=0o644):
    atomic_write(path, json.dumps(obj, indent=2, sort_keys=True) + "\n", mode)


def link_or_copy(src, dst):
    """Hard-link when src and dst share a filesystem (instant, no extra space), else copy.
    The swap goes through a temp name, so an existing dst inode is never written through."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".sfsetup-tmp"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def symlink_replace(target, link):
    """Point link at target atomically (used for app/current and upstream/models)."""
    tmp = link + ".sfsetup-tmp"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


def tar_top_level(tar_path):
    """Names of the top-level entries of a tar (read-only)."""
    tops = set()
    with tarfile.open(tar_path) as tf:
        for m in tf.getmembers():
            parts = [p for p in m.name.split("/") if p not in ("", ".")]
            if parts:
                tops.add(parts[0])
    return sorted(tops)


def _clean_parts(name):
    return [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]


def safe_extract(tar_path, dest, strip=0, overwrite=True, may_replace=None):
    """Extract a tar without letting any member escape dest. strip drops leading path parts.
    An existing file is replaced only if overwrite is True, or may_replace(relpath) says so (the data
    dir keeps anything a person or the app changed). Existing files are unlinked before they are
    replaced, so a hard-linked staged copy is never written through. Returns the regular files written."""
    os.makedirs(dest, exist_ok=True)
    written = []
    has_filter = hasattr(tarfile, "data_filter")
    with tarfile.open(tar_path) as tf:
        for m in tf.getmembers():
            parts = _clean_parts(m.name)
            if m.name.startswith("/") or ".." in parts:
                raise SetupError("Unsafe path %r inside %s. The stick is damaged or was not built by build_usb.py."
                                 % (m.name, os.path.basename(tar_path)))
            parts = parts[strip:]
            if not parts:
                continue
            if m.isdev() or m.isfifo():
                raise SetupError("Device entry %r inside %s is not allowed." % (m.name, os.path.basename(tar_path)))
            if m.issym():
                tgt = m.linkname
                resolved = os.path.normpath(os.path.join(os.path.dirname("/".join(parts)), tgt))
                if os.path.isabs(tgt) or resolved.startswith(".."):
                    raise SetupError("Link %r -> %r inside %s points outside the folder."
                                     % (m.name, tgt, os.path.basename(tar_path)))
            if m.islnk():
                lparts = _clean_parts(m.linkname)
                if ".." in lparts or len(lparts) <= strip:
                    raise SetupError("Hard link %r inside %s is not allowed." % (m.name, os.path.basename(tar_path)))
                m.linkname = "/".join(lparts[strip:])
            m.name = "/".join(parts)
            out = os.path.join(dest, *parts)
            if not m.isdir() and os.path.lexists(out):
                if not overwrite and not (may_replace and may_replace(m.name)):
                    continue
                if not os.path.isdir(out) or os.path.islink(out):
                    os.unlink(out)
            if has_filter:
                tf.extract(m, dest, filter="data")
            else:
                tf.extract(m, dest)
            if m.isreg():
                written.append(m.name)
    return written


class Ctx:
    """Run context: options, paths and the dry-run aware side-effect helpers.
    In dry-run, every command and file operation is printed and nothing is executed."""

    def __init__(self, opts, paths, stick):
        self.opts = opts
        self.paths = paths
        self.stick = stick
        self.dry = bool(opts.dry_run)
        self.no_network = bool(opts.no_network)
        self.report = None
        self.state = None
        self._said_dirs = set()

    # console -----------------------------------------------------------------------------
    def say(self, msg=""):
        print(msg, flush=True)
        events.log(msg)                 # the setup page's log (a no-op without the page)

    def header(self, title):
        self.say("")
        self.say("== %s" % title)

    def dry_note(self, what):
        self.say("  [dry-run] would %s" % what)

    # commands ----------------------------------------------------------------------------
    def run(self, argv, sudo=False, check=True, capture=False, env=None, cwd=None, timeout=None,
            readonly=False, show=True, log_cmd=True):
        """Run a command. sudo=True prefixes sudo and prints it as a ROOT STEP first.
        readonly=True commands also run in dry-run. Returns (rc, stdout, stderr)."""
        argv = [str(a) for a in argv]
        if sudo:
            argv = ["sudo"] + argv
        shown = quote(argv)
        if self.dry and not readonly:
            self.dry_note("run: %s" % shown)
            return 0, "", ""
        if sudo:
            self.say("  ROOT STEP: %s" % shown)
        elif show:
            self.say("  $ %s" % shown)
        if self.report and log_cmd:
            self.report.event("command", cmd=shown, sudo=bool(sudo))
        try:
            if capture:
                p = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            else:
                p = run_with_stderr_tail(argv, cwd=cwd, env=env, timeout=timeout)
        except FileNotFoundError:
            if self.report:
                self.report.event("command_failed", exit_code=127, stderr_tail="executable not found")
            events.log("Command failed: executable not found: " + shown)
            if check:
                raise SetupError("%s is not installed on this box (needed for: %s)" % (argv[0], shown))
            return 127, "", "not found"
        except subprocess.TimeoutExpired as exc:
            tail = diagnostic_tail(str(exc.stdout or "") + "\n" + str(exc.stderr or ""))
            if self.report:
                tail = self.report.scrub(tail)
                self.report.event("command_failed", exit_code=-1, stderr_tail=tail, timed_out=True)
            events.log("Command timed out: " + tail)
            if check:
                raise SetupError("Timed out after %s s: %s\n%s" % (timeout, shown, tail))
            return -1, "", "timeout"
        tail_text = ""
        if p.returncode != 0:
            stdout_tail = diagnostic_tail("\n".join((p.stdout or "").splitlines()[-80:]))
            stderr_tail = diagnostic_tail("\n".join((p.stderr or "").splitlines()[-80:]))
            tail_text = stdout_tail + "\n" + stderr_tail
            if self.report:
                tail_text = self.report.scrub(tail_text)
                self.report.event("command_failed", exit_code=p.returncode, stdout_tail=self.report.scrub(stdout_tail),
                                  stderr_tail=self.report.scrub(stderr_tail), output_tail=tail_text)
            events.log("Command failed (exit %s): %s" % (p.returncode, tail_text))
        if check and p.returncode != 0:
            tail = tail_text.strip().splitlines()[-160:]
            raise SetupError("Command failed (exit %d): %s%s" % (p.returncode, shown,
                             ("\n    " + "\n    ".join(tail)) if tail else ""))
        return p.returncode, (p.stdout or "") if capture else "", (p.stderr or "") if capture else ""

    # files -------------------------------------------------------------------------------
    def mkdir(self, path, mode=0o755):
        if os.path.isdir(path):
            return
        if self.dry:
            if path not in self._said_dirs:
                self._said_dirs.add(path)
                self.dry_note("create folder %s" % path)
            return
        os.makedirs(path, exist_ok=True)
        os.chmod(path, mode)

    def write(self, path, text, mode=0o644, what=None):
        if self.dry:
            self.dry_note("write %s%s" % (path, (" (%s)" % what) if what else ""))
            return
        atomic_write(path, text, mode)

    def link_or_copy(self, src, dst):
        if self.dry:
            self.dry_note("place %s -> %s" % (src, dst))
            return
        link_or_copy(src, dst)

    def symlink(self, target, link):
        if self.dry:
            self.dry_note("point %s -> %s" % (link, target))
            return
        symlink_replace(target, link)

    def rename(self, src, dst):
        if self.dry:
            self.dry_note("rename %s -> %s" % (src, dst))
            return
        os.replace(src, dst)

    def extract(self, tar_path, dest, strip=0, overwrite=True, may_replace=None):
        if self.dry:
            self.dry_note("extract %s -> %s%s" % (tar_path, dest, "" if overwrite else " (changed files kept)"))
            return []
        return safe_extract(tar_path, dest, strip=strip, overwrite=overwrite, may_replace=may_replace)

    def copy_file(self, src, dst, mode=None):
        if self.dry:
            self.dry_note("copy %s -> %s" % (src, dst))
            return
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".sfsetup-tmp"
        shutil.copyfile(src, tmp)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, dst)


def ask_yes_no(prompt):
    """The plan question. With the setup page up, the page and the terminal both answer it (first wins)."""
    asker = events.asker()
    if asker is not None:
        return asker(prompt)
    if not sys.stdin.isatty():
        raise UserAbort("No terminal to answer the plan. Run setup from a terminal, or add --yes.")
    try:
        answer = input(prompt)
    except EOFError:
        answer = ""
    return answer.strip().lower() in ("y", "yes")
