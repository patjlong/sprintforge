"""User unit templates (deploy/ubuntu/systemd) and the foreground supervisor for --no-systemd.

Templates carry @NAME@ fields filled at install (SF_HOME, OLLAMA_BIN, SFSETUP; TLS_LEAF_ARGS is still
offered for older templates, but sf-edge.service names `tls_ca.py leaf` itself).
The supervisor reads the same rendered units, so the Docker test runs exactly what systemd
would run on the box: Environment=, EnvironmentFile= (the file wins, as in systemd),
WorkingDirectory=, ExecStartPre=, ExecStart=, ExecStartPost= and Restart= (on-failure or always: a non-zero exit
restarts the unit up to 5 times; the units ship Restart=always so that systemd also restarts one that was
SIGTERMed from outside).

Crash capture (contract 10f): under systemd every unit has OnFailure=sf-diag@%n.service, which runs
`sfctl collect --crash %i`; under the supervisor, watch() itself makes the crash bundle (diag.py) when a unit
exits while nobody asked it to stop.
"""
import os
import re
import shlex
import signal
import subprocess
import threading
import time

from .util import SetupError

UNIT_FILES = ("sf-ollama.service", "sf-backend.service", "sf-gateway.service", "sf-edge.service",
              "sf-tts.service", "sprintforge.target")
# installed when the template is there (older app tars do not have it): the OnFailure= crash bundle
OPTIONAL_UNIT_FILES = ("sf-diag@.service",)
START_ORDER = ("sf-ollama", "sf-backend", "sf-gateway", "sf-edge")
_PLACEHOLDER = re.compile(r"@([A-Z][A-Z0-9_]*)@")


def template_candidates(stick, pkg_parent, app_current=None):
    """The release's own copy first (build_usb.py ships deploy/ubuntu/systemd inside the app tar),
    then <pkg parent>/systemd (dev tree, SSD copy), then setup/systemd on the stick."""
    out = []
    if app_current:
        out.append(os.path.join(app_current, "deploy", "ubuntu", "systemd"))
    out.append(os.path.join(pkg_parent, "systemd"))
    if stick:
        out.append(os.path.join(stick, "setup", "systemd"))
    return out


def find_templates(candidates, required=True):
    for d in candidates:
        if all(os.path.isfile(os.path.join(d, n)) for n in UNIT_FILES):
            return d
    if not required:
        return None
    raise SetupError("The systemd unit templates were not found (looked in %s)." % ", ".join(candidates))


def render(text, values):
    def sub(m):
        key = m.group(1)
        if key not in values:
            raise SetupError("Unit template field @%s@ has no value." % key)
        return str(values[key])
    return _PLACEHOLDER.sub(sub, text)


def parse_unit(text):
    """{section: [(key, value), ...]} keeping repeated keys in order. No line continuations."""
    sections = {}
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1]
            sections.setdefault(cur, [])
        elif cur and "=" in line:
            k, v = line.split("=", 1)
            sections[cur].append((k.strip(), v.strip()))
    return sections


def load_env_file(path):
    env = {}
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            s = raw.strip()
            if not s or s[0] in "#;" or "=" not in s:
                continue
            k, v = s.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            env[k.strip()] = v
    return env


_VAR_BRACED = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VAR_WORD = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")


def expand_exec(value, env):
    """A systemd Exec line -> (ignore_failure, argv). Handles the '-' prefix, shell-style quotes,
    the %% and $$ escapes, ${VAR} anywhere in a word and $VAR as a whole word (split at whitespace)."""
    ignore = False
    while value and value[0] in "-@:+!":
        ignore = ignore or value[0] == "-"
        value = value[1:]
    out = []
    for w in shlex.split(value):
        m = _VAR_WORD.match(w)
        if m:
            out.extend((env.get(m.group(1)) or "").split())
            continue
        w = w.replace("%%", "\x00P").replace("$$", "\x00D")
        w = _VAR_BRACED.sub(lambda mm: env.get(mm.group(1), ""), w)
        out.append(w.replace("\x00P", "%").replace("\x00D", "$"))
    return ignore, out


def parse_env_assignments(value):
    out = {}
    for word in shlex.split(value):
        if "=" in word:
            k, v = word.split("=", 1)
            out[k] = v
    return out


class Supervisor:
    """Runs the rendered units in the foreground (Docker has no user systemd). Ctrl-C stops all."""

    def __init__(self, unit_dir, log_dir, base_env=None, names=START_ORDER, say=print, stick=None):
        self.unit_dir = unit_dir
        self.log_dir = log_dir
        self.base_env = dict(base_env if base_env is not None else os.environ)
        self.names = list(names)
        self.say = say
        self.stick = stick
        self.procs = {}
        self.logs = {}
        self.restarts = {}
        self.stopping = False
        self.crash_threads = []

    def spec(self, name):
        with open(os.path.join(self.unit_dir, name + ".service"), "r", encoding="utf-8") as fh:
            svc = parse_unit(fh.read()).get("Service", [])
        env = dict(self.base_env)
        files = {}
        for k, v in svc:
            if k == "Environment":
                env.update(parse_env_assignments(v))
            elif k == "EnvironmentFile":
                optional = v.startswith("-")
                path = v.lstrip("-")
                if os.path.isfile(path):
                    files.update(load_env_file(path))
                elif not optional:
                    raise SetupError("%s: EnvironmentFile %s is missing." % (name, path))
        env.update(files)
        get = lambda key: [v for k, v in svc if k == key]           # noqa: E731
        main = get("ExecStart")
        if len(main) != 1:
            raise SetupError("%s needs exactly one ExecStart=." % name)
        return {"env": env, "cwd": (get("WorkingDirectory") or [None])[0],
                "pre": [expand_exec(v, env) for v in get("ExecStartPre")],
                "main": expand_exec(main[0], env)[1],
                "post": [expand_exec(v, env) for v in get("ExecStartPost")],
                "restart": (get("Restart") or ["no"])[0],
                "restart_sec": float((get("RestartSec") or ["3"])[0].rstrip("s") or 3)}

    def _log(self, name):
        os.makedirs(self.log_dir, exist_ok=True)
        old = self.logs.pop(name, None)
        if old:
            old.close()
        self.logs[name] = open(os.path.join(self.log_dir, name + ".log"), "ab")
        return self.logs[name]

    def start(self, name):
        sp = self.spec(name)
        if sp["cwd"] and not os.path.isdir(sp["cwd"]):
            raise SetupError("%s: WorkingDirectory %s does not exist." % (name, sp["cwd"]))
        log = self._log(name)
        for ignore, argv in sp["pre"]:
            try:
                rc = subprocess.run(argv, cwd=sp["cwd"], env=sp["env"], stdout=log, stderr=log).returncode
            except OSError as exc:
                rc = 127
                log.write(("%s: %s\n" % (argv[0], exc)).encode())
            if rc != 0 and not ignore:
                raise SetupError("%s: ExecStartPre failed (exit %d): %s" % (name, rc, " ".join(argv)))
        try:
            proc = subprocess.Popen(sp["main"], cwd=sp["cwd"], env=sp["env"], stdout=log, stderr=log,
                                    start_new_session=True)
        except OSError as exc:
            raise SetupError("%s: cannot start %s (%s)" % (name, sp["main"][0], exc.strerror or exc))
        self.procs[name] = (proc, sp)
        for ignore, argv in sp["post"]:
            try:
                rc = subprocess.run(argv, cwd=sp["cwd"], env=sp["env"], stdout=log, stderr=log,
                                    timeout=300).returncode
            except subprocess.TimeoutExpired:
                rc = -1
            except OSError:
                rc = 127
            if rc != 0 and not ignore:
                self.stop_one(name)
                raise SetupError("%s: ExecStartPost failed (exit %d)" % (name, rc))
        if proc.poll() is not None:
            raise SetupError("%s exited right after start (exit %s). See %s/%s.log"
                             % (name, proc.returncode, self.log_dir, name))

    def start_all(self):
        for name in self.names:
            self.say("  starting %s" % name)
            self.start(name)

    def stop_one(self, name, timeout=20):
        entry = self.procs.pop(name, None)
        if not entry:
            return
        proc = entry[0]
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()

    def stop_all(self):
        for name in reversed(self.names):
            if name in self.procs:
                self.say("  stopping %s" % name)
                self.stop_one(name)
        for fh in self.logs.values():
            fh.close()
        self.logs = {}

    def _signal(self, signum, _frame):
        self.stopping = True

    def sf_home(self):
        return self.base_env.get("SF_HOME") or os.path.dirname(os.path.abspath(self.unit_dir))

    def crash_bundle(self, name, rc):
        """A unit exited while nobody asked it to stop: a crash bundle on the box (and on the stick when it is
        in), made in its own thread so the restart is not held up. diag.py never raises and makes at most one
        per unit a minute."""
        try:
            from . import diag
            t = threading.Thread(target=diag.make_bundle, args=("crash", self.sf_home()), name="sf-crash-" + name,
                                 kwargs={"reason": "%s exited (code %s) under the foreground supervisor" % (name, rc),
                                         "unit": name, "exit_code": rc, "stick": self.stick, "screens": False})
            t.start()
            self.crash_threads.append(t)
            self.say("  %s: a crash bundle is being saved (diag/pending, then the stick)" % name)
        except Exception:  # noqa: BLE001 - crash capture never stops the supervisor
            pass

    def watch(self):
        """Block until Ctrl-C or SIGTERM, restarting a unit that fails (Restart=on-failure or always). A unit that exits
        on its own leaves a crash bundle (contract 10f)."""
        old = {s: signal.signal(s, self._signal) for s in (signal.SIGINT, signal.SIGTERM)}
        try:
            while not self.stopping:
                time.sleep(1)
                for name in list(self.procs):
                    proc, sp = self.procs[name]
                    rc = proc.poll()
                    if rc is None:
                        continue
                    self.procs.pop(name, None)
                    if not self.stopping:
                        self.crash_bundle(name, rc)
                    n = self.restarts.get(name, 0)
                    if rc != 0 and sp["restart"] in ("on-failure", "always") and n < 5:
                        self.restarts[name] = n + 1
                        self.say("  %s exited (%d); restarting (%d/5)" % (name, rc, n + 1))
                        time.sleep(sp["restart_sec"])
                        try:
                            self.start(name)
                        except SetupError as exc:
                            self.say("  %s" % exc)
                    else:
                        self.say("  %s exited (%d) and stays down. See %s/%s.log" % (name, rc, self.log_dir, name))
        finally:
            self.stop_all()
            for s, h in old.items():
                signal.signal(s, h)
            for t in self.crash_threads:        # let a bundle that is being written finish
                t.join(30)
