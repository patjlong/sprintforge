"""Box layout (contract section 2), resume state ($SF_HOME/state/setup.json) and the reports
written back to the stick (reports/<host>-<utc>/install.json and steps.jsonl).

Reports are append-only: every run gets its own folder, and nothing in them names a student,
another team, a token or a secret. The user name and home folder are written as $USER and ~.
"""
import json
import os
import re
import socket

from .util import SetupError, atomic_json, atomic_write, utc_now, utc_stamp


class Paths:
    def __init__(self, sf_home):
        self.root = sf_home
        j = os.path.join
        self.stage = j(sf_home, "stage")          # only from sfsetup before 2026-10-14; no longer written
        self.tmp = j(sf_home, "tmp")              # transient files of one step, deleted when it ends
        self.tools = j(sf_home, "tools")
        self.venvs = j(sf_home, "venvs")
        self.models = j(sf_home, "models")
        self.ollama = j(sf_home, "ollama")
        self.ollama_models = j(sf_home, "ollama", "models")
        self.data = j(sf_home, "data")
        self.tls = j(sf_home, "tls")
        self.state = j(sf_home, "state")
        self.logs = j(sf_home, "logs")
        self.home = j(sf_home, "home")
        self.app = j(sf_home, "app")
        self.app_current = j(sf_home, "app", "current")
        self.units = j(sf_home, "units")          # rendered units for --no-systemd (the foreground supervisor)
        self.bin = j(sf_home, "bin")
        self.env_file = j(sf_home, "env")
        self.state_file = j(sf_home, "state", "setup.json")
        self.manifest_copy = j(sf_home, "state", "manifest.json")   # resume without the stick
        self.lock_file = j(sf_home, "state", "setup.lock")
        self.reports = j(sf_home, "reports")
        self.python = j(sf_home, "tools", "python", "bin", "python3")
        self.uv = j(sf_home, "tools", "uv", "uv")
        self.sfsetup = j(sf_home, "tools", "sfsetup")

    def under(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def staged(self, rel):
        return os.path.join(self.stage, *rel.split("/"))

    def venv_python(self, name):
        return os.path.join(self.venvs, name, "bin", "python")


def host_label():
    return re.sub(r"[^A-Za-z0-9_-]", "_", socket.gethostname())[:40] or "box"


class State:
    def __init__(self, path, dry=False):
        self.path = path
        self.dry = dry
        self.data = {"schema": 1, "placed": {}, "installed": {}, "root": {}, "tools": {}, "options": {},
                     "phases": {}, "runs": []}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except ValueError:
                bad = path + ".unreadable-" + utc_stamp()
                if not dry:
                    os.replace(path, bad)
                print("WARNING: %s was unreadable; kept it as %s and started fresh state." % (path, bad))
        self.data.pop("staged", None)        # the staging cache of sfsetup before 2026-10-14
        for key in ("placed", "installed", "root", "tools", "options", "phases"):
            if not isinstance(self.data.get(key), dict):
                self.data[key] = {}

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        if self.dry:
            return
        self.data["updated_utc"] = utc_now()
        atomic_json(self.path, self.data)


class Report:
    """One folder per run under <stick>/reports, or $SF_HOME/reports when the stick is absent or read-only."""

    def __init__(self, stick, paths, dry=False):
        self.dry = dry
        self.candidates = [os.path.join(stick, "reports")] if stick else []
        self.candidates.append(paths.reports)
        self.name = "%s-%s" % (host_label(), utc_stamp())
        self.dir = None
        self.install = {"utc_started": utc_now(), "steps": [], "status": "running"}
        home = os.path.expanduser("~")
        user = os.environ.get("USER") or ""
        self._home = home if home and home != "/" else None
        self._user = re.compile(r"(?<![A-Za-z0-9_.-])%s(?![A-Za-z0-9_.-])" % re.escape(user)) if user else None

    def scrub(self, text):
        text = str(text)
        if self._home:
            text = text.replace(self._home, "~")
        if self._user:
            text = self._user.sub("$USER", text)
        return re.sub(r"(token=)[^\s&\"']+", r"\1<hidden>", text)

    def _ensure(self):
        if self.dry:
            return None
        if self.dir:
            return self.dir
        for base in self.candidates:
            try:
                d = os.path.join(base, self.name)
                os.makedirs(d, exist_ok=True)
                probe = os.path.join(d, ".write-test")
                with open(probe, "w") as fh:
                    fh.write("ok")
                os.unlink(probe)
                self.dir = d
                return d
            except OSError:
                continue
        raise SetupError("Cannot write a report anywhere (%s)." % ", ".join(self.candidates))

    def event(self, kind, **data):
        rec = {"utc": utc_now(), "kind": kind}
        rec.update({k: self.scrub(v) if isinstance(v, str) else v for k, v in data.items()})
        if self.dry:
            return
        d = self._ensure()
        with open(os.path.join(d, "steps.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    def step(self, phase, name, result, detail=""):
        rec = {"phase": phase, "step": name, "result": result, "detail": self.scrub(detail)}
        self.install["steps"].append(rec)
        self.event("step", **rec)

    def save_json(self, name, obj):
        if self.dry:
            return None
        path = os.path.join(self._ensure(), name)
        atomic_json(path, json.loads(self.scrub(json.dumps(obj))))
        return path

    def save_text(self, name, text):
        if self.dry:
            return None
        path = os.path.join(self._ensure(), name)
        atomic_write(path, self.scrub(text))
        return path

    def copy_in(self, src, name):
        if self.dry:
            return None
        path = os.path.join(self._ensure(), name)
        with open(src, "rb") as fh:
            blob = fh.read()
        with open(path, "wb") as out:
            out.write(blob)
        return path

    def finish(self, status, **extra):
        self.install["status"] = status
        self.install["utc_finished"] = utc_now()
        self.install.update(extra)
        return self.save_json("install.json", self.install)
