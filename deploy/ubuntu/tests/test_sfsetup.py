"""Unit tests for sfsetup (stdlib unittest, Linux). Run from deploy/ubuntu:

    python3 -m unittest discover -s tests -p "test_sfsetup.py" -v

Nothing here touches the network, sudo, systemd or the GPU: every outside tool the code calls
(sudo, systemctl, loginctl, dpkg-query, nvidia-smi, quota, ...) is either patched in-process or a
fake script first on PATH. CompatTests also runs on Windows (it only parses and imports).
"""
import argparse
import ast
import builtins
import contextlib
import errno
import hashlib
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
DEV_ROOT = os.path.dirname(os.path.dirname(UBUNTU))
sys.path.insert(0, UBUNTU)
sys.path.insert(0, HERE)

from sfsetup import VERSION as SFSETUP_VERSION  # noqa: E402
from sfsetup import budget                     # noqa: E402
from sfsetup import install as inst            # noqa: E402
from sfsetup import manifest as mf             # noqa: E402
from sfsetup import preload, rootsteps, units  # noqa: E402
from sfsetup import stage as src               # noqa: E402
from sfsetup.state import Paths, Report, State  # noqa: E402
from sfsetup.util import Ctx, SetupError, safe_extract  # noqa: E402
import make_fake_stick                         # noqa: E402

LINUX = sys.platform.startswith("linux")
linux_only = unittest.skipUnless(LINUX, "Linux only (the box side)")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def opts(**kw):
    base = dict(dry_run=False, no_network=True, profile="box", no_driver=False, no_systemd=False, kiosk=False,
                skip_upgrades=False, yes=True, resume=False, until=None, no_sudo=False)
    base.update(kw)
    return argparse.Namespace(**base)


def make_ctx(tmp, stick=None, **kw):
    paths = Paths(os.path.join(tmp, "sfhome"))
    ctx = Ctx(opts(**kw), paths, stick)
    ctx.state = State(paths.state_file, dry=ctx.dry)
    ctx.report = Report(None, paths, dry=ctx.dry)
    ctx.said = []
    ctx.say = lambda *a: ctx.said.append(" ".join(str(x) for x in a))
    ctx.facts = {}
    return ctx


@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


@contextlib.contextmanager
def env(**values):
    old = {k: os.environ.get(k) for k in values}
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def util_lan_ip_without_env():
    from sfsetup import util
    return util.default_route_ip() or "127.0.0.1"


def report_runs(stick):
    """The setup run folders in <stick>/reports, oldest first: not the field kit's diag/ and feedback/ (contract 10f)."""
    return sorted(n for n in os.listdir(os.path.join(stick, "reports"))
                  if n not in ("diag", "feedback") and not n.startswith("."))


def run_flow(argv):
    from sfsetup import flow
    out = io.StringIO()
    real = sys.stdout
    sys.stdout = out
    try:
        rc = flow.main(argv)
    finally:
        sys.stdout = real
    return rc, out.getvalue()


class WriteLog:
    """Records every file this process opens for writing (open, tarfile's open, os.open) with the bytes
    written, and every rename. Subprocesses (uv, the venv's python) are not recorded."""

    def __enter__(self):
        self.writes = {}            # abspath -> [bytes per open]
        self.renames = []           # (src, dst)
        self._orig = (builtins.open, tarfile.bltn_open, os.open, os.replace)
        orig_open, _, orig_osopen, orig_replace = self._orig
        log = self

        class Counting:
            def __init__(self, fh, slot):
                self._fh, self._slot = fh, slot

            def write(self, data):
                n = self._fh.write(data)
                log.writes[self._slot[0]][self._slot[1]] += len(data)
                return n

            def __enter__(self):
                self._fh.__enter__()
                return self

            def __exit__(self, *exc):
                return self._fh.__exit__(*exc)

            def __iter__(self):
                return iter(self._fh)

            def __getattr__(self, name):
                return getattr(self._fh, name)

        def rec_open(file, mode="r", *a, **k):
            fh = orig_open(file, mode, *a, **k)
            if isinstance(file, (str, bytes, os.PathLike)) and any(c in mode for c in "wax+"):
                path = os.path.abspath(os.fsdecode(file))
                log.writes.setdefault(path, []).append(0)
                return Counting(fh, (path, len(log.writes[path]) - 1))
            return fh

        def rec_osopen(path, flags, *a, **k):
            if flags & (os.O_WRONLY | os.O_RDWR) and isinstance(path, (str, bytes, os.PathLike)):
                log.writes.setdefault(os.path.abspath(os.fsdecode(path)), []).append(0)
            return orig_osopen(path, flags, *a, **k)

        def rec_replace(a, b, *x, **k):
            log.renames.append((os.path.abspath(os.fsdecode(a)), os.path.abspath(os.fsdecode(b))))
            return orig_replace(a, b, *x, **k)

        builtins.open, tarfile.bltn_open, os.open, os.replace = rec_open, rec_open, rec_osopen, rec_replace
        return self

    def __exit__(self, *exc):
        builtins.open, tarfile.bltn_open, os.open, os.replace = self._orig
        return False

    def under(self, root):
        return {p: v for p, v in self.writes.items() if p == root or p.startswith(root + os.sep)}


# ------------------------------------------------------------------------------ manifest
class ManifestTests(unittest.TestCase):
    def good(self):
        return {"schema": 1, "app_version": "2026.10.17-1", "items": [
            {"id": "wheels-backend", "kind": "wheelhouse", "tier": "floor", "target": "venvs/backend",
             "files": [{"path": "payload/wheels/backend/torch-2.9.1-cp311.whl", "size": 10, "sha256": "a" * 64,
                        "parts": [{"path": "payload/wheels/backend/torch.part000", "size": 6, "sha256": "b" * 64},
                                  {"path": "payload/wheels/backend/torch.part001", "size": 4, "sha256": "c" * 64}]},
                       {"path": "payload/wheels/backend/requirements.lock", "size": 3, "sha256": "d" * 64}],
             "network_fallback": {"index_url": "https://download.pytorch.org/whl/cu128"}}]}

    def test_valid(self):
        self.assertEqual(mf.validate(self.good()), [])
        m = self.good()
        m["items"][0]["installed_bytes"] = 123
        self.assertEqual(mf.validate(m), [])

    def test_contract_example_shape(self):
        m = self.good()
        m["built_utc"] = "..."
        m["commits"] = {"root": "x", "upstream": "y"}
        self.assertEqual(mf.validate(m), [])

    def test_rejects(self):
        cases = [
            (lambda m: m.update(schema=2), "schema"),
            (lambda m: m["items"][0].update(kind="zip"), "kind"),
            (lambda m: m["items"][0].update(tier="gold"), "tier"),
            (lambda m: m["items"][0].update(target="../etc"), "target"),
            (lambda m: m["items"][0]["files"][1].update(path="payload/../x"), "path"),
            (lambda m: m["items"][0]["files"][1].update(path="C:\\x"), "path"),
            (lambda m: m["items"][0]["files"][1].update(sha256="XYZ"), "sha256"),
            (lambda m: m["items"][0]["files"][0]["parts"][0].update(size=7), "parts add up"),
            (lambda m: m["items"].append(dict(m["items"][0])), "used twice"),
            (lambda m: m["items"][0].update(network_fallback={"foo": 1}), "network_fallback"),
            (lambda m: m["items"][0]["files"].pop(1), "lock file"),
            (lambda m: m["items"][0].update(installed_bytes=-1), "installed_bytes"),
        ]
        for mutate, needle in cases:
            m = json.loads(json.dumps(self.good()))
            mutate(m)
            errs = mf.validate(m)
            self.assertTrue(any(needle in e for e in errs), (needle, errs))

    def test_url_fallback_sha_must_match(self):
        m = {"schema": 1, "app_version": "v1", "items": [
            {"id": "kokoro", "kind": "model", "tier": "floor", "target": "models/kokoro",
             "files": [{"path": "payload/models/kokoro/k.onnx", "size": 1, "sha256": "a" * 64}],
             "network_fallback": {"url": "https://example.invalid/k.onnx", "sha256": "b" * 64}}]}
        self.assertTrue(any("differs" in e for e in mf.validate(m)))
        m["items"][0]["network_fallback"]["sha256"] = "a" * 64
        self.assertEqual(mf.validate(m), [])

    def test_load_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "manifest.json")
            with open(p, "w") as fh:
                fh.write("{not json")
            with self.assertRaises(SetupError):
                mf.load(p)
            with self.assertRaises(SetupError):
                mf.load(os.path.join(tmp, "missing.json"))

    def test_fingerprint_and_placement(self):
        it = self.good()["items"][0]
        fp = mf.fingerprint(it)
        it2 = json.loads(json.dumps(it))
        it2["files"][1]["sha256"] = "e" * 64
        self.assertNotEqual(fp, mf.fingerprint(it2))
        model = {"kind": "model", "target": "models/upstream/musetalkV15",
                 "files": [{"path": "payload/models/musetalkV15/unet.pth"},
                           {"path": "payload/models/musetalkV15/sub/musetalk.json"}]}
        self.assertEqual(mf.placement(model, model["files"][1]), "models/upstream/musetalkV15/sub/musetalk.json")
        single = {"kind": "model", "target": "models/upstream", "files": [{"path": "payload/models/wav2lip/wav2lip.pth"}]}
        self.assertEqual(mf.placement(single, single["files"][0]), "models/upstream/wav2lip.pth")
        oll = {"kind": "ollama-model", "target": "ollama/models",
               "files": [{"path": "payload/ollama/models/blobs/sha256-ab"},
                         {"path": "payload/ollama/models/manifests/registry.ollama.ai/library/llama3.2/3b"}]}
        self.assertEqual(mf.placement(oll, oll["files"][1]),
                         "ollama/models/manifests/registry.ollama.ai/library/llama3.2/3b")
        silero = {"kind": "model", "target": "models/silero-vad", "files": [{"path": "payload/models/silero-vad/onnx/model.onnx"}]}
        self.assertEqual(mf.placement(silero, silero["files"][0]), "models/silero-vad/onnx/model.onnx")
        hf = {"kind": "model", "target": "home/.cache/huggingface/hub/models--Qwen--X",
              "files": [{"path": "payload/models/hf/hub/models--Qwen--X/snapshots/abc/config.json"},
                        {"path": "payload/models/hf/hub/models--Qwen--X/snapshots/abc/model.safetensors"}]}
        self.assertEqual(mf.placement(hf, hf["files"][0]), "home/.cache/huggingface/hub/models--Qwen--X/snapshots/abc/config.json")
        mt = {"kind": "model", "target": "models/upstream/musetalk/musetalkV15",
              "files": [{"path": "payload/models/upstream/musetalk/musetalkV15/unet.pth"}]}
        self.assertEqual(mf.placement(mt, mt["files"][0]), "models/upstream/musetalk/musetalkV15/unet.pth")
        w2l = {"kind": "model", "target": "models/upstream", "files": [{"path": "payload/models/upstream/wav2lip.pth"}]}
        self.assertEqual(mf.placement(w2l, w2l["files"][0]), "models/upstream/wav2lip.pth")


# ------------------------------------------------------------------------------ sources (no staging)
@linux_only
class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfsetup-src-")
        self.stick = os.path.join(self.tmp, "stick")
        self.m = make_fake_stick.build(self.stick)
        self.item = self.m["items"][0]            # model-tiny: weights.bin in 2 parts + config.json

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def place_all(self, ctx):
        placed = src.Placed(ctx)
        return [src.place(ctx, self.item, f, mf.placement(self.item, f), placed) for f in self.item["files"]]

    def test_rejoin_straight_into_place(self):
        ctx = make_ctx(self.tmp, self.stick)
        self.assertEqual(self.place_all(ctx), ["copied", "copied"])
        for f in self.item["files"]:
            with open(ctx.paths.under(mf.placement(self.item, f)), "rb") as fh:
                self.assertEqual(sha(fh.read()), f["sha256"])
        self.assertFalse(os.path.exists(ctx.paths.stage))
        self.assertFalse(os.path.exists(os.path.join(self.stick, "payload/models/tiny/weights.bin")))
        leftovers = [n for _d, _s, names in os.walk(ctx.paths.root) for n in names if n.endswith(".sfsetup-part")]
        self.assertEqual(leftovers, [])

    def test_resume_skips_and_repairs(self):
        ctx = make_ctx(self.tmp, self.stick)
        self.place_all(ctx)
        ctx.state.save()
        ctx2 = make_ctx(self.tmp, self.stick)          # fresh process: records come from setup.json
        self.assertEqual(self.place_all(ctx2), ["kept", "kept"])
        dest = ctx2.paths.under(mf.placement(self.item, self.item["files"][0]))
        with open(dest, "r+b") as fh:                   # damage it, same size
            fh.write(b"\xff\xff")
        os.utime(dest, ns=(time.time_ns(), time.time_ns() + 10**9))
        ctx3 = make_ctx(self.tmp, self.stick)
        self.assertEqual(self.place_all(ctx3), ["copied", "kept"])
        with open(dest, "rb") as fh:
            self.assertEqual(sha(fh.read()), self.item["files"][0]["sha256"])

    def test_damaged_part_without_fallback_fails_and_leaves_nothing(self):
        part = os.path.join(self.stick, "payload/models/tiny/weights.bin.part001")
        with open(part, "r+b") as fh:
            fh.write(b"XX")
        ctx = make_ctx(self.tmp, self.stick)
        with self.assertRaises(SetupError) as cm:
            self.place_all(ctx)
        self.assertIn("no network source", str(cm.exception))
        dest = ctx.paths.under(mf.placement(self.item, self.item["files"][0]))
        self.assertFalse(os.path.exists(dest))
        self.assertFalse(os.path.exists(dest + ".sfsetup-part"))

    def test_url_fallback_file_scheme(self):
        mirror = os.path.join(self.tmp, "mirror.bin")
        data = b"mirror copy"
        with open(mirror, "wb") as fh:
            fh.write(data)
        item = {"id": "kokoro", "kind": "model", "tier": "floor", "target": "models/kokoro",
                "files": [{"path": "payload/models/kokoro/k.onnx", "size": len(data), "sha256": sha(data)}],
                "network_fallback": {"url": "file://" + mirror, "sha256": sha(data)}}
        ctx = make_ctx(self.tmp, self.stick, no_network=False)
        self.assertEqual(src.place(ctx, item, item["files"][0], "models/kokoro/k.onnx", src.Placed(ctx)), "fetched")
        with open(ctx.paths.under("models/kokoro/k.onnx"), "rb") as fh:
            self.assertEqual(fh.read(), data)
        ctx_off = make_ctx(os.path.join(self.tmp, "b"), self.stick, no_network=True)
        with self.assertRaises(SetupError):
            src.place(ctx_off, item, item["files"][0], "models/kokoro/k.onnx", src.Placed(ctx_off))

    def test_split_archive_rejoins_in_tmp_only(self):
        full = make_fake_stick.build(os.path.join(self.tmp, "full"), full=True)
        uv = next(i for i in full["items"] if i["id"] == "tool-uv")
        ctx = make_ctx(self.tmp, os.path.join(self.tmp, "full"))
        path, how = src.verified_source(ctx, uv, uv["files"][0])
        self.assertEqual(how, "rejoined")
        self.assertTrue(path.startswith(src.tmp_dir(ctx, uv) + os.sep))
        with open(path, "rb") as fh:
            self.assertEqual(sha(fh.read()), uv["files"][0]["sha256"])
        src.clean_tmp(ctx, uv)
        self.assertFalse(os.path.exists(src.tmp_dir(ctx, uv)))
        py = next(i for i in full["items"] if i["id"] == "tool-python")
        path, how = src.verified_source(ctx, py, py["files"][0])   # unsplit: read straight from the stick
        self.assertEqual(how, "stick")
        self.assertTrue(path.startswith(os.path.join(self.tmp, "full") + os.sep))

    def test_dry_run_writes_nothing(self):
        ctx = make_ctx(self.tmp, self.stick, dry_run=True)
        self.place_all(ctx)
        self.assertFalse(os.path.exists(ctx.paths.root))


# ------------------------------------------------------------------------------ space budget
class BudgetTests(unittest.TestCase):
    def test_estimate_dedupes_and_expands(self):
        torch = {"path": "payload/wheels/backend/torch.whl", "size": 1000, "sha256": "a" * 64}
        backend = {"kind": "wheelhouse", "files": [torch, {"path": "payload/wheels/backend/req.txt", "size": 10,
                                                            "sha256": "b" * 64}]}
        tts = {"kind": "wheelhouse", "files": [dict(torch, path="payload/wheels/tts/torch.whl"),
                                               {"path": "payload/wheels/tts/req.txt", "size": 10, "sha256": "c" * 64}]}
        runtime = {"kind": "ollama-runtime", "files": [{"path": "payload/ollama/o.tar.gz", "size": 100, "sha256": "d" * 64}]}
        app = {"kind": "app", "files": [{"path": "payload/app/a.tar", "size": 50, "sha256": "e" * 64}]}
        measured = {"kind": "model", "installed_bytes": 7, "files": [{"path": "x", "size": 10**9, "sha256": "f" * 64}]}
        self.assertEqual(budget.estimate([backend, tts]), 2000 + 10 + 10)       # one torch, hard-linked by uv
        self.assertEqual(budget.estimate([runtime, app, measured]), 250 + 50 + 7)

    def test_check(self):
        G = budget.GB
        space = {"limit": 80 * G, "used": 5 * G, "has_quota": True}
        ok = budget.check(30 * G, 0, space)
        self.assertTrue(ok["ok"], ok["problems"])
        self.assertEqual((ok["footprint_after"], ok["left_after"]), (30 * G, 45 * G))
        over_quota = budget.check(30 * G, 0, dict(space, used=30 * G))     # 60 used > 80 - 25
        self.assertFalse(over_quota["ok"])
        self.assertIn("keeps 25.0 GB free for recordings", over_quota["problems"][0])
        over_budget = budget.check(41 * G, 0, dict(space, used=0))
        self.assertFalse(over_budget["ok"])
        self.assertIn("--skip-upgrades", over_budget["problems"][0])
        small_quota = budget.check(6 * G, 0, {"limit": 30 * G, "used": 0, "has_quota": True})
        self.assertFalse(small_quota["ok"])
        nothing_new = budget.check(0, 30 * G, dict(space, used=79 * G))   # a re-run never blocks
        self.assertTrue(nothing_new["ok"])


# ------------------------------------------------------------------------------ probe
class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sf_probe_test", os.path.join(UBUNTU, "stick", "probe.py"))
        cls.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.probe)

    def test_quota_parsing(self):
        p = self.probe
        normal = ("Disk quotas for user team3 (uid 1003): \n"
                  "     Filesystem   space   quota   limit   grace   files   quota   limit   grace\n"
                  "      /dev/sda2   1234M  78125M  80000M             120       0       0        \n")
        got = p.parse_quota_output(normal)
        self.assertEqual(got["used_bytes"], 1234 * 2**20)
        self.assertEqual(got["limit_bytes"], 78125 * 2**20)
        over = ("Disk quotas for user t (uid 1): \n     Filesystem   space   quota   limit   grace   files   quota   limit   grace\n"
                "      /dev/sda2    81G*    80G     82G  6days    9000       0       0\n")
        got = p.parse_quota_output(over)
        self.assertEqual((got["used_bytes"], got["soft_bytes"], got["hard_bytes"]), (81 * 2**30, 80 * 2**30, 82 * 2**30))
        self.assertEqual(p.parse_quota_output("Disk quotas for user t (uid 1): none\n"), None)
        blocks = "      /dev/sda2  15360  0  0     12  0  0\n"                 # no -s: 1 KiB blocks, no limit
        self.assertEqual(p.parse_quota_output(blocks)["limit_bytes"], None)
        self.assertNotIn("team3", json.dumps(p.parse_quota_output(normal)))   # the user name is never kept

    def test_quota_left_rule(self):
        p = self.probe
        no_quota = {"quota": {"has_quota": False, "used_bytes": None, "limit_bytes": None}, "home_used_bytes": 10**9}
        self.assertEqual(p.quota_left(no_quota), (80 * 10**9, 10**9, 79 * 10**9))
        q = {"quota": {"has_quota": True, "used_bytes": 3 * 10**9, "limit_bytes": 50 * 10**9}, "home_used_bytes": 10**9}
        self.assertEqual(p.quota_left(q), (50 * 10**9, 3 * 10**9, 47 * 10**9))

    def test_release_url_is_never_hard_coded(self):
        self.assertEqual(self.probe.ubuntu_release_url("resolute"),
                         "http://archive.ubuntu.com/ubuntu/dists/resolute/Release")
        self.assertEqual(self.probe.ubuntu_release_url(None), "http://archive.ubuntu.com/ubuntu/")
        with open(os.path.join(UBUNTU, "stick", "probe.py"), "r", encoding="ascii") as fh:
            text = fh.read()
        self.assertNotIn("jammy", text)
        self.assertNotIn("22.04", text)

    @linux_only
    def test_sections_run_and_keep_totals_only(self):
        p = self.probe
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "bin")
            os.makedirs(fake)
            write_exe(fake, "quota", "#!/bin/sh\necho 'Disk quotas for user someone-else (uid 1): '\n"
                                     "echo '  Filesystem  space  quota  limit  grace  files  quota  limit  grace'\n"
                                     "echo '  /dev/sdz9  2G  70G  80G  10  0  0'\n")
            write_exe(fake, "pkcheck", "#!/bin/sh\nexit 2\n")
            with env(PATH=fake + os.pathsep + os.environ["PATH"], DISPLAY=":42"):
                disk = p.disks()
                desk = p.desktop()
                tools = p.tools_and_user()
                osinfo = p.os_info()
        self.assertEqual(disk["quota"]["tool"], "quota")
        self.assertEqual(disk["quota"]["limit_bytes"], 70 * 2**30)
        self.assertIsInstance(disk["home_used_bytes"], int)
        self.assertNotIn("someone-else", json.dumps(disk))
        self.assertTrue(desk["graphical_session_here"])
        self.assertIn("xdg-open", desk["browsers"])
        self.assertIsInstance(desk["webcams"], int)
        self.assertEqual(tools["linger_self_enable"], "needs-password")
        self.assertIn(tools["sudo_mode"], ("no-prompt", "password", "none", "missing"))
        self.assertEqual(osinfo["system_python"]["probe_runs_on"].split(".")[:2],
                         [str(sys.version_info[0]), str(sys.version_info[1])])
        self.assertTrue(osinfo["version_id"])

    def test_probe_still_runs_standalone(self):
        out = subprocess.run([sys.executable, "-c", "import importlib.util as u; s=u.spec_from_file_location('p', %r); "
                              "m=u.module_from_spec(s); s.loader.exec_module(m); print(m.PROBE_VERSION, callable(m.main))"
                              % os.path.join(UBUNTU, "stick", "probe.py")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("True", out.stdout)


def write_exe(folder, name, text):
    path = os.path.join(folder, name)
    with open(path, "w", newline="\n") as fh:
        fh.write(text)
    os.chmod(path, 0o755)
    return path


# ------------------------------------------------------------------------------ apt simulation
SIM_CLEAN = """NOTE: This is only a simulation!
      apt-get needs root privileges for real execution.
Reading package lists...
The following NEW packages will be installed:
  sox libsox3
Inst libsox3 (14.4.2+git20190427-4 Ubuntu:26.04/resolute [amd64])
Inst sox (14.4.2+git20190427-4 Ubuntu:26.04/resolute [amd64])
Inst libc6 [2.41-6ubuntu1] (2.41-6ubuntu2 Ubuntu:26.04/resolute-updates [amd64])
Conf libsox3 (14.4.2+git20190427-4 Ubuntu:26.04/resolute [amd64])
"""
SIM_KERNEL = """Inst linux-modules-6.17.0-9-generic (6.17.0-9.9 Ubuntu:26.04/resolute [amd64])
Inst linux-image-6.17.0-9-generic (6.17.0-9.9 Ubuntu:26.04/resolute [amd64])
"""
SIM_REMOVE = """Remv nvidia-driver-535-server [535.261.03-0ubuntu1]
Remv libnvidia-compute-535-server [535.261.03-0ubuntu1]
Inst nvidia-headless-no-dkms-580-server-open (580.95.05-0ubuntu1 Ubuntu:26.04/resolute [amd64])
"""
SIM_ERROR = "E: Unable to locate package linux-modules-nvidia-580-server-open-6.17.0-9-generic\n"
LIST_DESKTOP = ["nvidia-driver-575, (kernel modules provided by linux-modules-nvidia-575-generic)",
                "nvidia-driver-580-open, (kernel modules provided by linux-modules-nvidia-580-open-generic)",
                "nvidia-driver-570-open, (kernel modules provided by linux-modules-nvidia-570-open-generic)",
                "nvidia-driver-580-server-open, (kernel modules provided by linux-modules-nvidia-580-server-open-generic)",
                "nvidia-driver-535-open, (kernel modules provided by linux-modules-nvidia-535-open-generic)"]
LIST_GPGPU = ["nvidia-driver-535-server, (kernel modules provided by linux-modules-nvidia-535-server-generic)",
              "nvidia-driver-590-server-open, (kernel modules provided by linux-modules-nvidia-590-server-open-generic)",
              "nvidia-driver-580-server-open, (kernel modules provided by linux-modules-nvidia-580-server-open-generic)"]


class AptSimTests(unittest.TestCase):
    def test_clean(self):
        r = rootsteps.parse_apt_sim(SIM_CLEAN)
        self.assertTrue(r["ok"], r["reasons"])
        self.assertEqual(r["install"], ["libsox3", "sox"])
        self.assertEqual(r["upgrade"], ["libc6"])

    def test_kernel_image_aborts(self):
        r = rootsteps.parse_apt_sim(SIM_KERNEL)
        self.assertFalse(r["ok"])
        self.assertEqual(r["kernel_images"], ["linux-image-6.17.0-9-generic"])

    def test_remove_purge_error_abort(self):
        self.assertFalse(rootsteps.parse_apt_sim(SIM_REMOVE)["ok"])
        self.assertFalse(rootsteps.parse_apt_sim("Purg ufw [0.36.1-4]\n")["ok"])
        self.assertFalse(rootsteps.parse_apt_sim(SIM_ERROR)["ok"])


# ------------------------------------------------------------------------------ driver decision and plan
class DriverTests(unittest.TestCase):
    base = {"driver_major": None, "nvidia_smi_ok": False, "driver_version": None, "nvidia_cuda_apt_repo": [],
            "runfile_install": False, "driver_packages": [], "dkms_nvidia": False, "gpu_present": True}
    PKGS = ["nvidia-headless-no-dkms-580-server-open", "nvidia-utils-580-server"]

    def setUp(self):
        self._real_loaded = rootsteps.nvidia_module_loaded
        self._loaded = patched(rootsteps, nvidia_module_loaded=lambda: False)     # never read this machine's /proc
        self._loaded.__enter__()

    def tearDown(self):
        self._loaded.__exit__(None, None, None)

    def test_a_loaded_module_that_no_gpu_answers_is_a_stop_not_a_reboot(self):
        """Item N: nvidia-smi fails while a driver package is installed AND /proc/driver/nvidia/version exists: a
        restart would change nothing (on the RTX PRO 2000 it is the closed driver flavour), so IT is told."""
        with patched(rootsteps, nvidia_module_loaded=lambda: True):
            action, reason = rootsteps.decide_driver(dict(self.base, driver_packages=self.PKGS))
            self.assertEqual((action, reason), ("stop", rootsteps.NO_GPU_ANSWERS))
            self.assertIn("The NVIDIA module is loaded but no GPU answers. On an RTX PRO 2000 (Blackwell) this usually "
                          "means the closed driver flavour; ask IT for the -open flavour (for example "
                          "nvidia-driver-580-open).", reason)
            # a working driver and a box with no driver package are decided exactly as before
            self.assertEqual(rootsteps.decide_driver(dict(self.base, nvidia_smi_ok=True, driver_major=580,
                                                          driver_version="580.1", driver_packages=self.PKGS))[0], "ok")
            self.assertEqual(rootsteps.decide_driver(dict(self.base))[0], "install")
        self.assertEqual(rootsteps.decide_driver(dict(self.base, driver_packages=self.PKGS))[0], "reboot")

    def test_secure_boot_with_an_unloaded_dkms_module_is_a_stop(self):
        f = dict(self.base, driver_packages=self.PKGS, dkms_nvidia=True)
        action, reason = rootsteps.decide_driver(dict(f, secure_boot="SecureBoot enabled"))
        self.assertEqual((action, reason), ("stop", rootsteps.SECURE_BOOT_BLOCKS))
        self.assertIn("Secure Boot blocks the NVIDIA module; ask IT to enroll its key", reason)
        for sb in ("SecureBoot disabled", "unknown: mokutil missing", None):       # not on: a restart can load it
            self.assertEqual(rootsteps.decide_driver(dict(f, secure_boot=sb))[0], "reboot", sb)
        self.assertEqual(rootsteps.decide_driver(dict(self.base, driver_packages=self.PKGS,
                                                      secure_boot="SecureBoot enabled"))[0], "reboot")   # no dkms module
        with patched(rootsteps, nvidia_module_loaded=lambda: True):                # the loaded module is checked first
            self.assertEqual(rootsteps.decide_driver(dict(f, secure_boot="SecureBoot enabled"))[1],
                             rootsteps.NO_GPU_ANSWERS)

    def test_the_proc_file_decides_whether_the_module_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            there = os.path.join(tmp, "version")
            with patched(rootsteps, NVIDIA_PROC_VERSION=os.path.join(tmp, "absent")):
                self.assertFalse(self._real_loaded())
            with open(there, "w") as fh:
                fh.write("NVRM version: test\n")
            with patched(rootsteps, NVIDIA_PROC_VERSION=there):
                self.assertTrue(self._real_loaded())
        self.assertEqual(rootsteps.NVIDIA_PROC_VERSION, "/proc/driver/nvidia/version")

    def decide(self, no_driver=False, **kw):
        f = dict(self.base)
        f.update(kw)
        return rootsteps.decide_driver(f, no_driver=no_driver)[0]

    def test_table(self):
        rows = [
            (dict(no_driver=True), "skip"),
            (dict(nvidia_smi_ok=True, driver_major=580, driver_version="580.95.05"), "ok"),
            (dict(nvidia_smi_ok=True, driver_major=570, driver_version="570.10"), "ok"),
            (dict(nvidia_smi_ok=True, driver_major=575, nvidia_cuda_apt_repo=["cuda-ubuntu2604.list"]), "ok"),
            (dict(nvidia_cuda_apt_repo=["cuda-ubuntu2604-x86_64.list"]), "stop"),
            (dict(runfile_install=True), "stop"),
            (dict(nvidia_smi_ok=True, driver_major=535, driver_version="535.2"), "stop"),
            (dict(driver_packages=["nvidia-headless-no-dkms-580-server-open", "nvidia-utils-580-server"]), "reboot"),
            (dict(driver_packages=["nvidia-driver-535"]), "install"),
            (dict(dkms_nvidia=True), "stop"),
            (dict(gpu_present=False), "stop"),
            ({}, "install"),
        ]
        for kw, want in rows:
            self.assertEqual(self.decide(**kw), want, kw)

    def test_branch_comes_from_the_running_release(self):
        self.assertEqual(rootsteps.best_branch(LIST_DESKTOP, server=False), (580, "linux-modules-nvidia-580-open-generic"))
        self.assertEqual(rootsteps.best_branch(LIST_GPGPU, server=True), (590, "linux-modules-nvidia-590-server-open-generic"))
        self.assertEqual(rootsteps.best_branch(["nvidia-driver-535-open, (x)"], server=False), (None, None))
        desk = rootsteps.driver_plan({"desktop_installed": True, "ubuntu_drivers_desktop": LIST_DESKTOP})
        self.assertEqual(desk["install"], ["ubuntu-drivers", "install", "nvidia:580-open"])
        self.assertEqual(desk["sim_pkgs"], ["nvidia-driver-580-open", "linux-modules-nvidia-580-open-generic"])
        head = rootsteps.driver_plan({"desktop_installed": False, "ubuntu_drivers_gpgpu": LIST_GPGPU})
        self.assertEqual(head["install"], ["ubuntu-drivers", "install", "--gpgpu", "nvidia:590-server-open"])
        self.assertIn("nvidia-utils-590-server", head["extra"][0])
        unknown = rootsteps.driver_plan({"desktop_installed": True, "ubuntu_drivers_desktop": []})
        self.assertEqual((unknown["install"], unknown["sim_pkgs"]), (["ubuntu-drivers", "install"], []))
        for plan in (desk, head, unknown):
            text = " ".join(rootsteps.driver_owner_commands(plan))
            self.assertNotIn("jammy", text)
            self.assertNotIn("22.04", text)
            # item H: a team without sudo (the default) restarts from the desktop, one with sudo types the command
            self.assertTrue(text.endswith(rootsteps.REBOOT_NO_SUDO), text)
            self.assertNotIn("sudo reboot", text)
            self.assertEqual(rootsteps.driver_owner_commands(plan, team_sudo=True)[-1], "sudo reboot")
        self.assertEqual(rootsteps.REBOOT_NO_SUDO,
                         "Restart the box from the desktop power menu (top right), or ask the server administrator")

    def test_ufw_rules(self):
        self.assertIsNone(rootsteps.ufw_missing_rules("Status: inactive\n"))
        active = ("Status: active\n\nTo                         Action      From\n--                         ------      ----\n"
                  "22/tcp                     ALLOW       Anywhere\n8443/tcp                   ALLOW       Anywhere\n")
        self.assertEqual([r for r, _ in rootsteps.ufw_missing_rules(active)], ["50000:50199/udp"])
        self.assertTrue(rootsteps.firewall_on({"ufw_enabled": True}))
        self.assertFalse(rootsteps.firewall_on({"ufw_enabled": False}))


@linux_only
class RootStepTests(unittest.TestCase):
    facts = {"kernel": "6.17.0-9-generic", "driver_major": None, "gpu_present": True, "desktop_installed": True,
             "ubuntu_drivers_desktop": LIST_DESKTOP, "ufw_enabled": True, "linger_self": "no"}

    def run_root(self, tmp, sudo, facts=None, **kw):
        calls = []
        ctx = make_ctx(tmp, **kw)
        real_run = ctx.run

        def fake_run(argv, sudo=False, check=True, capture=False, readonly=False, **k):
            calls.append((bool(sudo), [str(a) for a in argv]))
            if argv[:2] == ["apt-get", "-s"]:
                return 0, SIM_CLEAN, ""                       # never the real apt, even read-only
            if ctx.dry:
                return real_run(argv, sudo=sudo, check=check, capture=capture, **k)
            if argv[:2] == ["loginctl", "--no-ask-password"]:
                return 1, "", "Access denied"
            return 0, "", ""
        ctx.run = fake_run
        with patched(rootsteps, can_sudo=lambda: sudo, missing_packages=lambda pkgs: ["zstd", "sox"],
                     linger_on=lambda: False):
            return rootsteps.run_root(ctx, dict(self.facts, **(facts or {})), ctx.opts), calls, ctx

    def test_no_sudo_is_pending_not_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, ctx = self.run_root(tmp, "none", with_optional_root_steps=True)
        self.assertEqual([p["step"] for p in res["pending"]], ["apt-packages", "ufw", "driver"])
        self.assertEqual(res["driver"], "pending")
        self.assertEqual([p["blocks_verify"] for p in res["pending"]], [False, False, True])
        self.assertFalse(any(s for s, _ in calls), "no sudo may be run")
        block = "\n".join(rootsteps.owner_block(res["pending"], res["notes"]))
        self.assertIn("Ask the server administrator or IT to run:", block)
        self.assertIn("sudo apt-get install -y --no-install-recommends zstd sox", block)
        self.assertIn("sudo ubuntu-drivers install nvidia:580-open", block)
        self.assertIn("sudo ufw allow 8600/tcp", block)                 # box profile: the team range (2026-11-09)
        self.assertIn("sudo ufw allow 8601:8698/udp", block)
        self.assertIn(rootsteps.REBOOT_NO_SUDO, block)                # item H: no `sudo reboot` for a team without sudo
        self.assertNotIn("sudo reboot", block)
        self.assertIn("sfsetup resume", block)
        self.assertIn("runs while the team is logged in", block)      # linger: a note, never pending
        self.assertNotIn("\u2014", block)
        steps = {s["step"]: s["result"] for s in ctx.report.install["steps"]}
        self.assertEqual(steps["root:driver"], "pending")
        self.assertEqual(steps["root:linger"], "skip")

    def test_satisfied_needs_no_sudo_at_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            ctx = make_ctx(tmp)
            ctx.run = lambda argv, **k: calls.append(argv) or (0, "", "")
            sudo_asked = []
            with patched(rootsteps, can_sudo=lambda: sudo_asked.append(1) or "none", missing_packages=lambda p: [],
                         linger_on=lambda: True):
                res = rootsteps.run_root(ctx, {"nvidia_smi_ok": True, "driver_major": 580, "driver_version": "580.1",
                                               "ufw_enabled": False}, ctx.opts)
        self.assertEqual((res["pending"], res["driver"], calls), ([], "ok", []))

    def test_with_sudo_runs_the_steps_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, ctx = self.run_root(tmp, "no-prompt", dry_run=True, no_network=False,
                                            with_optional_root_steps=True)
        sudo_cmds = [" ".join(a) for s, a in calls if s]
        self.assertIn("apt-get install -y -o DPkg::Lock::Timeout=600 --no-install-recommends --no-remove zstd sox",
                      sudo_cmds)
        self.assertTrue(any("ubuntu-drivers install nvidia:580-open" in c for c in sudo_cmds), sudo_cmds)
        self.assertEqual(res["pending"], [])
        with tempfile.TemporaryDirectory() as tmp:            # --no-sudo: listed, never run
            res, calls, _ = self.run_root(tmp, "no-prompt", no_sudo=True, with_optional_root_steps=True)
        self.assertFalse(any(s for s, _ in calls))
        self.assertEqual(len(res["pending"]), 3)

    def test_optional_packages_are_left_alone_by_default(self):
        """A first install on a shared box never runs apt for the optional packages and never asks for the
        team password for them: a note, no pending step (2026-10-19)."""
        for sudo in ("none", "no-prompt", "password"):
            with tempfile.TemporaryDirectory() as tmp:
                res, calls, ctx = self.run_root(tmp, sudo, facts={"nvidia_smi_ok": True, "driver_major": 580,
                                                                  "driver_version": "580.1", "ufw_enabled": True})
            self.assertEqual(res["pending"], [], sudo)                    # no apt, no ufw: nothing for the owner
            self.assertFalse(any(s for s, a in calls if "ufw" in a or "apt-get" in a), sudo)
            self.assertTrue(any("firewall is on" in n for n in res["notes"]), sudo)
            self.assertFalse(any("apt-get" in " ".join(a) for s, a in calls if s), sudo)
            self.assertFalse(any("team password" in line for line in ctx.said), sudo)
            self.assertTrue(any("Optional apt packages not installed today" in n for n in res["notes"]), sudo)
        a = {"missing_packages": ["sox"], "packages": ["zstd", "sox", "build-essential"], "sudo": "none",
             "driver": ("ok", "580"), "linger": True, "linger_self": "yes", "firewall_on": False}
        text = "\n".join(rootsteps.describe(a, opts()))
        self.assertIn("OPTIONAL, not installed today - sox", text)
        self.assertNotIn("PENDING", text.split("2. apt packages")[1].splitlines()[0])

    def test_driver_stop_cases_are_pending_for_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, _, _ = self.run_root(tmp, "no-prompt", no_sudo=False, facts={"runfile_install": True})
        drv = [p for p in res["pending"] if p["step"] == "driver"][0]
        self.assertTrue(drv["blocks_verify"])
        self.assertIn("report to IT", drv["commands"][0])

    def test_sudo_is_never_used_unless_use_sudo_is_given(self):
        """Item A: through resolve_options, even a user whose sudo works (no-prompt) gets every root step listed and
        none run; a missing driver is then a PENDING step that blocks VERIFY (exit 5)."""
        from sfsetup import flow
        state = State("/nonexistent/setup.json", dry=True)
        default = flow.resolve_options(flow.build_parser().parse_args([]), state)
        asked = flow.resolve_options(flow.build_parser().parse_args(["--use-sudo"]), state)
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, _ = self.run_root(tmp, "no-prompt", with_optional_root_steps=True, no_sudo=default.no_sudo)
        self.assertFalse(any(s for s, _a in calls), calls)
        self.assertEqual(res["sudo"], "off")
        self.assertTrue([p for p in res["pending"] if p["step"] == "driver" and p["blocks_verify"]])
        self.assertEqual(rootsteps.sudo_mode(default), "off")          # sudo is not even asked about
        with patched(rootsteps, can_sudo=lambda: "no-prompt"):
            self.assertEqual(rootsteps.sudo_mode(asked), "no-prompt")
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, _ = self.run_root(tmp, "no-prompt", dry_run=True, no_network=False,
                                          with_optional_root_steps=True, no_sudo=asked.no_sudo)
        self.assertTrue(any(s for s, _a in calls), "--use-sudo lets setup run the root steps itself")
        self.assertEqual((res["sudo"], res["pending"]), ("no-prompt", []))

    def test_linger_is_off_unless_the_optional_steps_are_asked_for(self):
        """Item B: loginctl enable-linger is tried only with --with-optional-root-steps; otherwise one note, and the
        plan line says the same."""
        for sudo in ("none", "no-prompt"):
            with tempfile.TemporaryDirectory() as tmp:
                res, calls, ctx = self.run_root(tmp, sudo, no_sudo=False, facts={"linger_self": "yes"})
            self.assertFalse([a for _s, a in calls if a[0] == "loginctl"], (sudo, calls))
            self.assertIn(rootsteps.LINGER_OFF, res["notes"])
            steps = {s["step"]: s for s in ctx.report.install["steps"]}
            self.assertEqual(steps["root:linger"]["result"], "skip")
        self.assertEqual(rootsteps.LINGER_OFF, "Linger is off: SprintForge stops when the team logs out, which frees "
                                               "the GPU for other teams.")
        a = {"missing_packages": [], "packages": ["zstd"], "sudo": "off", "driver": ("ok", "580"), "linger": False,
             "linger_self": "yes", "firewall_on": False}
        self.assertIn(rootsteps.LINGER_OFF, "\n".join(rootsteps.describe(a, opts())))
        self.assertNotIn("ADD - loginctl", "\n".join(rootsteps.describe(a, opts())))
        self.assertIn("ADD - loginctl enable-linger", "\n".join(rootsteps.describe(a, opts(with_optional_root_steps=True))))
        with tempfile.TemporaryDirectory() as tmp:       # asked for: the team's own enable-linger is tried
            res, calls, _ = self.run_root(tmp, "none", facts={"linger_self": "yes"}, with_optional_root_steps=True)
        self.assertTrue([a for _s, a in calls if a[:2] == ["loginctl", "--no-ask-password"]], calls)
        self.assertNotIn(rootsteps.LINGER_OFF, res["notes"])
        # already on: nothing to say, nothing to do
        with tempfile.TemporaryDirectory() as tmp:
            with patched(rootsteps, linger_on=lambda: True, missing_packages=lambda p: []):
                ctx = make_ctx(tmp, no_sudo=True)
                ctx.run = lambda argv, **k: (0, "", "")
                res = rootsteps.run_root(ctx, dict(self.facts, nvidia_smi_ok=True, driver_major=580,
                                                   driver_version="580.1", ufw_enabled=False), ctx.opts)
        self.assertNotIn(rootsteps.LINGER_OFF, res["notes"])

    def test_reboot_wording_follows_whether_the_team_has_sudo(self):
        """Item H: `sudo reboot` only for a team that has sudo; the plan, the pending step and the owner block say
        the desktop power menu otherwise. Item N: the same packages with a loaded module are a stop for IT."""
        pkgs = ["nvidia-headless-no-dkms-580-server-open", "nvidia-utils-580-server"]
        loaded_no = patched(rootsteps, nvidia_module_loaded=lambda: False)
        with loaded_no:
            with tempfile.TemporaryDirectory() as tmp:
                res, calls, _ = self.run_root(tmp, "none", facts={"driver_packages": pkgs})
            drv = [p for p in res["pending"] if p["step"] == "driver"][0]
            self.assertEqual(drv["commands"], [rootsteps.REBOOT_NO_SUDO])
            self.assertEqual((res["driver"], res["reboot_needed"]), ("pending", False))
            with tempfile.TemporaryDirectory() as tmp:       # with sudo setup only notes that a restart is needed
                res, calls, _ = self.run_root(tmp, "no-prompt", no_sudo=False, facts={"driver_packages": pkgs})
            self.assertEqual((res["driver"], res["reboot_needed"], res["pending"]), ("reboot", True, []))
            for sudo, want, other in (("none", rootsteps.REBOOT_NO_SUDO, "sudo reboot"),
                                      ("off", rootsteps.REBOOT_NO_SUDO, "sudo reboot"),
                                      ("no-prompt", "sudo reboot", rootsteps.REBOOT_NO_SUDO),
                                      ("password", "sudo reboot", rootsteps.REBOOT_NO_SUDO)):
                a = {"missing_packages": [], "packages": ["zstd"], "sudo": sudo, "driver": ("install", "none"),
                     "driver_plan": rootsteps.driver_plan(dict(self.facts)), "linger": True, "linger_self": "yes",
                     "firewall_on": False}
                text = "\n".join(rootsteps.describe(a, opts()))
                self.assertIn(want, text, sudo)
                self.assertNotIn(other, text, sudo)
        with patched(rootsteps, nvidia_module_loaded=lambda: True):
            with tempfile.TemporaryDirectory() as tmp:
                res, calls, _ = self.run_root(tmp, "no-prompt", no_sudo=False, facts={"driver_packages": pkgs})
        drv = [p for p in res["pending"] if p["step"] == "driver"][0]
        self.assertTrue(drv["blocks_verify"])
        self.assertIn("-open flavour", drv["why"])
        self.assertFalse(any(s for s, _a in calls))


# ------------------------------------------------------------------------------ units
class UnitTests(unittest.TestCase):
    values = {"SF_HOME": "/home/team/sprintforge", "OLLAMA_BIN": "/home/team/sprintforge/ollama/0.40.3/bin/ollama",
              "SFSETUP": "/home/team/sprintforge/tools/sfsetup", "TLS_LEAF_ARGS": "leaf"}

    def rendered(self):
        out = {}
        for name in units.UNIT_FILES:
            with open(os.path.join(UBUNTU, "systemd", name), "r", encoding="utf-8") as fh:
                out[name] = units.render(fh.read(), self.values)
        return out

    def test_render_and_rules(self):
        r = self.rendered()
        for name, text in r.items():
            self.assertNotRegex(text, r"@[A-Z_]+@", name)
            self.assertTrue(text.isascii(), name)
            sec = units.parse_unit(text)
            flat = [k for s in sec.values() for k, _ in s]
            for banned in ("PrivateDevices", "NoNewPrivileges", "DevicePolicy"):
                self.assertNotIn(banned, flat, name)
            if name.endswith(".service"):
                svc = dict(sec["Service"])
                self.assertEqual(svc["EnvironmentFile"], "/home/team/sprintforge/env", name)
                self.assertEqual(svc["Restart"], "always", name)     # also after a SIGTERM from outside
                self.assertNotIn("Install", sec, name)
        self.assertNotIn("Install", units.parse_unit(r["sprintforge.target"]))
        wants = dict(units.parse_unit(r["sprintforge.target"])["Unit"])["Wants"].split()
        self.assertEqual(wants, ["sf-ollama.service", "sf-backend.service", "sf-gateway.service", "sf-edge.service"])

    def test_ollama_environment(self):
        svc = units.parse_unit(self.rendered()["sf-ollama.service"])["Service"]
        envs = {}
        for k, v in svc:
            if k == "Environment":
                envs.update(units.parse_env_assignments(v))
        want = {"OLLAMA_HOST": "127.0.0.1:11535", "OLLAMA_MODELS": "/home/team/sprintforge/ollama/models",
                "OLLAMA_CONTEXT_LENGTH": "8192", "OLLAMA_KEEP_ALIVE": "-1", "OLLAMA_GPU_OVERHEAD": "1610612736",
                "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_NOPRUNE": "1",
                "OLLAMA_NO_CLOUD": "1", "HOME": "/home/team/sprintforge/home"}
        for k, v in want.items():
            self.assertEqual(envs.get(k), v, k)

    def test_backend_and_gateway(self):
        r = self.rendered()
        be = dict(units.parse_unit(r["sf-backend.service"])["Service"])
        self.assertEqual(be["WorkingDirectory"], "/home/team/sprintforge/app/current/upstream")
        self.assertEqual(be["ExecStartPre"], "nvidia-smi -L")
        self.assertIn("venvs/backend/bin/python src/server/app.py --config config/config_box.yaml", be["ExecStart"])
        gw = dict(units.parse_unit(r["sf-gateway.service"])["Service"])
        ignore, argv = units.expand_exec(gw["ExecStart"], {"SF_DATA_DIR": "/d"})
        self.assertFalse(ignore)
        self.assertEqual(argv[:2], ["/bin/sh", "-c"])
        # the run folder lives beside the interview sessions, never inside them (2026-10-14)
        self.assertIn('--session-dir "/d/gateway-runs/$(date -u +%Y%m%dT%H%M%SZ)"', argv[2])
        self.assertNotIn("/d/sessions", argv[2])

    def test_edge_start_issues_a_leaf_only(self):
        for leaf_args in ("leaf", "init", "renew"):           # whatever an older install passes, the unit says leaf
            text = self.rendered_with(TLS_LEAF_ARGS=leaf_args)["sf-edge.service"]
            svc = units.parse_unit(text)["Service"]
            pre = [v for k, v in svc if k == "ExecStartPre"]
            self.assertEqual(pre, ["-/home/team/sprintforge/venvs/gateway/bin/python controller/tls_ca.py leaf"])
            self.assertNotIn(" init", " ".join(v for _, v in svc))

    def rendered_with(self, **extra):
        values = dict(self.values, **extra)
        out = {}
        for name in units.UNIT_FILES:
            with open(os.path.join(UBUNTU, "systemd", name), "r", encoding="utf-8") as fh:
                out[name] = units.render(fh.read(), values)
        return out

    def test_expand_exec(self):
        ig, argv = units.expand_exec("-/x/sfsetup ollama-preload $ARGS ${A}/b '%%x $$y'", {"ARGS": "p q", "A": "/a"})
        self.assertTrue(ig)
        self.assertEqual(argv, ["/x/sfsetup", "ollama-preload", "p", "q", "/a/b", "%x $y"])

    @linux_only
    def test_supervisor_runs_rendered_unit(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "sf")
            udir = os.path.join(home, "units")
            os.makedirs(os.path.join(home, "venvs", "gateway", "bin"))
            os.makedirs(os.path.join(home, "app", "current", "controller"))
            os.makedirs(os.path.join(home, "data"))
            write_exe(os.path.join(home, "venvs", "gateway", "bin"), "python",
                      "#!/bin/sh\necho \"args: $*\"\necho \"profile=$SF_PROFILE\"\nexec sleep 30\n")
            with open(os.path.join(home, "env"), "w") as fh:
                fh.write("SF_PROFILE=laptop8g\nSF_DATA_DIR=%s/data\n" % home)
            os.makedirs(udir)
            with open(os.path.join(UBUNTU, "systemd", "sf-gateway.service")) as fh:
                text = units.render(fh.read(), dict(self.values, SF_HOME=home))
            with open(os.path.join(udir, "sf-gateway.service"), "w") as fh:
                fh.write(text)
            sup = units.Supervisor(udir, os.path.join(home, "logs"), base_env=dict(os.environ),
                                   names=["sf-gateway"], say=lambda *a: None)
            sup.start_all()
            time.sleep(0.5)
            proc = sup.procs["sf-gateway"][0]
            self.assertIsNone(proc.poll())
            sup.stop_all()
            self.assertIsNotNone(proc.poll())
            with open(os.path.join(home, "logs", "sf-gateway.log")) as fh:
                log = fh.read()
            self.assertIn("controller/gateway.py --port 38100 --session-dir %s/data/gateway-runs/" % home, log)
            self.assertNotIn("/data/sessions/", log)
            self.assertIn("profile=laptop8g", log)          # the env file wins over Environment=


# ------------------------------------------------------------------------------ install pieces
@linux_only
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sfsetup-inst-")
        self.stick = os.path.join(self.tmp, "stick")
        self.m = make_fake_stick.build(self.stick, full=True)
        self.items = {i["id"]: i for i in self.m["items"]}
        self.ctx = make_ctx(self.tmp, self.stick, no_systemd=True, profile="laptop8g")
        self.uvlog = os.path.join(self.tmp, "uv-calls.log")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, *parts):
        with open(os.path.join(*parts), "rb") as fh:
            return fh.read()

    def test_items_end_to_end_without_staging(self):
        ctx = self.ctx
        p = ctx.paths
        with env(UV_STUB_LOG=self.uvlog), WriteLog() as log:
            inst.install_items(ctx, self.m, list(self.m["items"]))
        # no staging copy: nothing under stage/, tmp/ is gone, every payload file written exactly once
        self.assertFalse(os.path.exists(p.stage))
        self.assertFalse(os.path.exists(p.tmp))
        self.assertEqual([w for w in log.writes if w.startswith(self.stick + os.sep)], [])   # never on the stick
        for it in self.m["items"]:
            for f in it["files"]:
                if it["kind"] in ("model", "avatar", "clips", "ollama-model") and not f["path"].endswith(".tar"):
                    dest = p.under(mf.placement(it, f))
                    self.assertEqual(log.writes.get(dest + ".sfsetup-part"), [f["size"]], dest)
                    self.assertIn((dest + ".sfsetup-part", dest), log.renames)
        payload_bytes = sum(n for path, sizes in log.under(p.root).items() for n in sizes
                            if not path.startswith((p.state + os.sep, p.reports + os.sep)))
        tiny_stick = sum(f["size"] for it in self.m["items"] for f in it["files"])
        self.assertLess(payload_bytes, 2 * tiny_stick, "a staging copy would write the payload twice")
        tmp_writes = [w for w in log.writes if w.startswith(p.tmp + os.sep)]
        self.assertTrue(tmp_writes and all("/tool-uv/" in w or "/wheels-gateway/" in w for w in tmp_writes), tmp_writes)
        # what landed
        self.assertTrue(os.path.islink(os.path.join(p.tools, "python", "bin", "python3")))
        self.assertTrue(os.access(p.python, os.X_OK))
        self.assertTrue(os.access(p.uv, os.X_OK))
        self.assertTrue(os.path.exists(p.venv_python("gateway")))
        with open(self.uvlog) as fh:
            calls = fh.read()
        self.assertIn("pip install --python %s --no-index" % p.venv_python("gateway"), calls)
        self.assertIn("--find-links %s" % os.path.join(self.stick, "payload", "wheels", "gateway"), calls)
        self.assertIn("--find-links %s" % os.path.join(p.tmp, "wheels-gateway"), calls)   # the split wheel
        self.assertIn("-r %s" % os.path.join(self.stick, "payload", "wheels", "gateway", "requirements.txt"), calls)
        self.assertFalse(os.path.exists(inst.uv_cache(p)), "the uv cache is transient")
        self.assertTrue(os.path.isfile(os.path.join(p.ollama, "0.40.3", "bin", "ollama")))
        self.assertEqual(ctx.state["tools"]["ollama_bin"], os.path.join(p.ollama, "0.40.3", "bin", "ollama"))
        self.assertTrue(os.path.isfile(os.path.join(p.ollama_models, "manifests", "registry.ollama.ai", "library",
                                                    "llama3.2", "3b")))
        self.assertEqual(sha(self.read(p.models, "upstream", "tiny", "weights.bin")),
                         self.items["model-tiny"]["files"][0]["sha256"])
        self.assertEqual(self.read(p.models, "silero-vad", "onnx", "model.onnx"), b"fake onnx")
        self.assertEqual(os.readlink(p.app_current), "2026.10.13-test")
        self.assertTrue(os.path.isfile(os.path.join(p.app_current, "deploy", "ubuntu", "systemd", "sf-edge.service")))
        for sub, tgt in (("models", os.path.join(p.models, "upstream")), ("data", os.path.join(p.data, "upstream"))):
            link = os.path.join(p.app, "2026.10.13-test", "upstream", sub)
            self.assertTrue(os.path.islink(link), sub)
            self.assertEqual(os.path.realpath(link), os.path.realpath(tgt))
        self.assertEqual(self.read(p.app_current, "upstream", "data", "avatars", "prof_duke", "full_imgs",
                                   "00000000.png"), b"png v1")
        self.assertTrue(os.path.isfile(os.path.join(p.data, "banks", "sample.json")))
        self.assertEqual(ctx.state.data.get("placed"), {}, "finished items drop their per-file records")

        # data: a re-run keeps what a person changed and replaces only our own unchanged files
        with open(os.path.join(p.data, "courses.json"), "w") as fh:
            fh.write("PROFESSOR EDIT")
        with open(os.path.join(p.data, "clips", "am_michael", "abc123", "meta.json"), "w") as fh:
            fh.write("KEEP")
        av = json.loads(json.dumps(self.items["avatar-prof_duke"]))
        cl = json.loads(json.dumps(self.items["clips-am_michael"]))
        for item, rel, new in ((av, "payload/avatars/prof_duke/coords.pkl", b"coords v2"),
                               (cl, "payload/clips/am_michael/abc123/meta.json", b'{"text": "Hello v2"}\n')):
            with open(os.path.join(self.stick, *rel.split("/")), "wb") as fh:
                fh.write(new)
            f = next(x for x in item["files"] if x["path"] == rel)
            f.update(size=len(new), sha256=sha(new))
        with env(UV_STUB_LOG=self.uvlog):
            inst.install_items(ctx, self.m, [av, cl])
        self.assertEqual(self.read(p.data, "courses.json"), b"PROFESSOR EDIT")
        self.assertEqual(self.read(p.data, "clips", "am_michael", "abc123", "meta.json"), b"KEEP")
        self.assertEqual(self.read(p.data, "upstream", "avatars", "prof_duke", "coords.pkl"), b"coords v2")

    def test_damaged_wheel_falls_back_without_uv_seeing_it(self):
        ctx = make_ctx(self.tmp, self.stick, no_systemd=True, profile="laptop8g", no_network=False)
        with env(UV_STUB_LOG=self.uvlog):
            inst.install_items(ctx, self.m, [self.items["tool-python"], self.items["tool-uv"]])
            with open(os.path.join(self.stick, "payload", "wheels", "gateway", "tinypkg-1.0-py3-none-any.whl"), "wb") as fh:
                fh.write(b"PK damaged!!!")
            inst.install_items(ctx, self.m, [self.items["wheels-gateway"]])
        with open(self.uvlog) as fh:
            line = [l for l in fh if " pip install " in l][-1]
        self.assertIn("--index-url https://pypi.org/simple", line)
        self.assertNotIn("--find-links %s" % os.path.join(self.stick, "payload"), line)   # only the verified copies
        self.assertIn("--find-links %s" % os.path.join(ctx.paths.tmp, "wheels-gateway"), line)
        self.assertFalse(os.path.exists(ctx.paths.tmp))

    def test_data_archive_policy(self):
        ctx = self.ctx
        rel = "payload/clips/pack.tar"
        arch = make_fake_stick.tar_bytes([("v/one.txt", b"one v1", 0o644, None), ("v/two.txt", b"two v1", 0o644, None)])
        f = make_fake_stick.put(self.stick, rel, arch)
        item = {"id": "clips-pack", "kind": "clips", "tier": "floor", "target": "data/clips", "files": [f],
                "network_fallback": None}
        inst.install_files(ctx, item)
        with open(os.path.join(ctx.paths.data, "clips", "v", "one.txt"), "wb") as fh:
            fh.write(b"edited")
        arch2 = make_fake_stick.tar_bytes([("v/one.txt", b"one v2", 0o644, None), ("v/two.txt", b"two v2", 0o644, None)])
        item["files"] = [make_fake_stick.put(self.stick, rel, arch2)]
        inst.install_files(ctx, item)
        self.assertEqual(self.read(ctx.paths.data, "clips", "v", "one.txt"), b"edited")
        self.assertEqual(self.read(ctx.paths.data, "clips", "v", "two.txt"), b"two v2")

    def test_env_units_tls(self):
        ctx = self.ctx
        ctx.facts = {"desktop_installed": False}
        with env(UV_STUB_LOG=self.uvlog):
            inst.install_items(ctx, self.m, list(self.m["items"]))
        run = os.path.join(self.tmp, "xdg-run")
        os.makedirs(run, mode=0o700)
        with env(SF_LAN_IP="192.168.50.7", XDG_RUNTIME_DIR=run):
            inst.write_env(ctx)
        values = units.load_env_file(ctx.paths.env_file)
        h = ctx.paths.root
        want = {"SF_PROFILE": "laptop8g", "SF_HOME": h, "SF_DATA_DIR": h + "/data", "SF_TLS_DIR": h + "/tls",
                "SF_OLLAMA_URL": "http://127.0.0.1:11535", "SF_UDP_MIN": "50000", "SF_UDP_MAX": "50199",
                "HOME": h + "/home", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONUTF8": "1",
                "SF_ICE_LOOPBACK": "1",
                # the install-time constants (contract 10e), written once into the env file
                "SF_LAN_IP": "192.168.50.7", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
                "SF_INTERNAL_SECRET_FILE": run + "/sprintforge/internal-secret"}
        for k, v in want.items():
            self.assertEqual(values.get(k), v, k)
        self.assertNotIn(b"token", self.read(ctx.paths.env_file).lower())
        self.assertFalse(os.path.exists(values["SF_INTERNAL_SECRET_FILE"]), "install names the place, sfctl writes it")
        with env(SF_LAN_IP=None):           # nothing forced: the default-route IP, the rule tls_ca and sfctl share
            lan = dict(inst.env_values(ctx))["SF_LAN_IP"]
        self.assertEqual(lan, util_lan_ip_without_env())
        with env(XDG_RUNTIME_DIR=None):     # no runtime dir in the environment: /run/user/<uid>, else $SF_HOME/run
            secret_at = dict(inst.env_values(ctx))["SF_INTERNAL_SECRET_FILE"]
        self.assertIn(secret_at, (h + "/run/sprintforge/internal-secret",
                                  "/run/user/%d/sprintforge/internal-secret" % os.getuid()))
        box = make_ctx(os.path.join(self.tmp, "box"), profile="box")
        box.facts = {"desktop_installed": True}                 # the box has a desktop: its browser is the kiosk
        self.assertEqual(dict(inst.env_values(box))["SF_ICE_LOOPBACK"], "1")
        box.facts = {"desktop_installed": False}
        self.assertEqual(dict(inst.env_values(box))["SF_ICE_LOOPBACK"], "1")
        cmds = inst.tls_commands(inst.tool_python(ctx), os.path.join(ctx.paths.app_current, "controller", "tls_ca.py"))
        self.assertEqual((cmds["ca"], cmds["leaf"]), ("init", "leaf"))
        dest = inst.install_units(ctx, os.path.join(UBUNTU, "systemd"), cmds["leaf"])
        self.assertEqual(dest, ctx.paths.units)
        self.assertTrue(os.access(os.path.join(ctx.paths.bin, "sfctl"), os.X_OK))
        with open(os.path.join(ctx.paths.bin, "sfctl")) as fh:
            self.assertIn("SF_*=*|NO_PROXY=*|no_proxy=*) export", fh.read())
        ctx.report = Report(self.stick, ctx.paths)
        inst.setup_tls(ctx)
        self.assertEqual(os.stat(os.path.join(ctx.paths.tls, "ca.key")).st_mode & 0o777, 0o600)
        self.assertTrue(os.path.isfile(os.path.join(ctx.report.dir, "sprintforge-ca.crt")))
        self.assertFalse(any(n.endswith(".key") for n in os.listdir(ctx.report.dir)))

    def test_a_rewritten_env_file_keeps_the_sf_feedback_it_has(self):
        """SF_FEEDBACK=0 set before the review survives setup and resume rewriting $SF_HOME/env; 1 only when the
        file has none (or nothing usable)."""
        ctx = self.ctx
        ctx.facts = {"desktop_installed": False}
        self.assertEqual(dict(inst.env_values(ctx))["SF_FEEDBACK"], "1")           # no env file yet: the default
        with env(SF_LAN_IP="192.168.50.7"):
            inst.write_env(ctx)
            self.assertEqual(units.load_env_file(ctx.paths.env_file)["SF_FEEDBACK"], "1")
            text = self.read(ctx.paths.env_file).decode("utf-8")
            self.assertIn("\nSF_FEEDBACK=1\n", text)
            with open(ctx.paths.env_file, "w", encoding="utf-8") as fh:
                fh.write(text.replace("SF_FEEDBACK=1", "SF_FEEDBACK=0"))
        with env(SF_LAN_IP="192.168.50.8"):                    # something else changed, so the file is rewritten
            inst.write_env(ctx)
        values = units.load_env_file(ctx.paths.env_file)
        self.assertEqual((values["SF_FEEDBACK"], values["SF_LAN_IP"]), ("0", "192.168.50.8"))
        self.assertEqual(dict(inst.env_values(ctx))["SF_FEEDBACK"], "0")
        for unusable in ("", "a b; echo hi", "x" * 40):        # empty or odd: back to the default, never copied
            with open(ctx.paths.env_file, "w", encoding="utf-8") as fh:
                fh.write("SF_FEEDBACK=%s\nSF_PROFILE=laptop8g\n" % unusable)
            self.assertEqual(dict(inst.env_values(ctx))["SF_FEEDBACK"], "1", unusable)
        with open(ctx.paths.env_file, "w", encoding="utf-8") as fh:
            fh.write("SF_PROFILE=laptop8g\n")                  # no SF_FEEDBACK line at all
        self.assertEqual(dict(inst.env_values(ctx))["SF_FEEDBACK"], "1")
        with open(ctx.paths.env_file, "wb") as fh:
            fh.write(b"\xff\xfe not utf-8")                    # unreadable: the default, no crash
        self.assertEqual(dict(inst.env_values(ctx))["SF_FEEDBACK"], "1")

    def test_unsafe_tar_rejected(self):
        path = os.path.join(self.tmp, "bad.tar")
        for entries in ([("../escape.txt", b"x", 0o644, None)], [("evil", None, 0, "/etc/passwd")]):
            with open(path, "wb") as fh:
                fh.write(make_fake_stick.tar_bytes(entries))
            with self.assertRaises(SetupError):
                safe_extract(path, os.path.join(self.tmp, "out"))


# ------------------------------------------------------------------------------ flow
FACTS_OK = {"desktop_installed": True}


def no_root_steps(ctx, f, o):
    return {"driver": "skip", "driver_reason": "test", "reboot_needed": False, "pending": [], "notes": []}


# setup in its own process, parked in INSTALL, so a test can close its terminal and send it a signal
HANGUP_DRIVER = r'''import sys, time
sys.path.insert(0, sys.argv[1])
from sfsetup import flow, rootsteps
rootsteps.can_sudo = lambda: "none"


def parked_install(ctx, f, m, needed, mpath):
    print("INSTALL-STARTED", flush=True)
    time.sleep(120)


flow.phase_install = parked_install
sys.exit(flow.main(sys.argv[2:]))
'''

# a stand-in for controller/sfctl.py: records its arguments, prints the doctor rows it is given, exits with rc.txt
FAKE_SFCTL_DOCTOR = r'''import os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "argv.txt"), "w") as fh:
    fh.write(" ".join(sys.argv[1:]))
with open(os.path.join(here, "rows.txt")) as fh:
    sys.stdout.write(fh.read())
with open(os.path.join(here, "rc.txt")) as fh:
    sys.exit(int(fh.read()))
'''


@linux_only
class FlowTests(unittest.TestCase):
    def setUp(self):
        from sfsetup import diag
        self.tmp = tempfile.mkdtemp(prefix="sfsetup-flow-")
        self.stick = os.path.join(self.tmp, "stick")
        self.home = os.path.join(self.tmp, "sfhome")
        self.uvlog = os.path.join(self.tmp, "uv-calls.log")
        self._no_sudo = patched(rootsteps, can_sudo=lambda: "none")    # never let a test reach real sudo
        self._no_sudo.__enter__()
        # Inventory and screenshots have dedicated tests; flow fixtures must not probe the host desktop.
        self._runtime = patched(diag, runtime_text=lambda place, clock: "synthetic runtime inventory",
                                screenshots=lambda *args, **kwargs: None)
        self._runtime.__enter__()

    def tearDown(self):
        self._runtime.__exit__(None, None, None)
        self._no_sudo.__exit__(None, None, None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_options(self):
        from sfsetup import flow
        state = State("/nonexistent/setup.json", dry=True)
        o = flow.resolve_options(flow.build_parser().parse_args(["--profile", "laptop8g"]), state)
        self.assertEqual((o.no_driver, o.no_systemd, o.skip_upgrades, o.no_sudo), (True, True, True, True))
        o = flow.resolve_options(flow.build_parser().parse_args([]), state)
        self.assertEqual((o.profile, o.no_driver, o.no_systemd, o.skip_upgrades), ("box", False, False, False))
        state.data["options"] = {"profile": "box", "no_driver": True, "kiosk": True, "no_sudo": True}
        o = flow.resolve_options(flow.build_parser().parse_args(["resume"]), state)
        self.assertTrue(o.resume and o.no_driver and o.kiosk and o.no_sudo)
        o = flow.resolve_options(flow.build_parser().parse_args([]), state)     # not a resume: saved flags ignored
        self.assertFalse(o.no_driver or o.kiosk)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            flow.build_parser().parse_args(["--until", "stage"])        # STAGE is gone (contract 10e)

    def test_sudo_is_off_by_default_for_every_profile_and_use_sudo_turns_it_on(self):
        """Item A: no_sudo defaults to True; --use-sudo (persisted like the others) is the only way to sudo, and
        --no-sudo still works and wins when both are given."""
        from sfsetup import flow

        def resolve(argv, saved=None):
            state = State("/nonexistent/setup.json", dry=True)
            if saved is not None:
                state.data["options"] = saved
            return flow.resolve_options(flow.build_parser().parse_args(argv), state)
        for profile in ("box", "laptop8g"):
            o = resolve(["--profile", profile])
            self.assertEqual((o.no_sudo, o.use_sudo), (True, False), profile)
            o = resolve(["--profile", profile, "--use-sudo"])
            self.assertEqual((o.no_sudo, o.use_sudo), (False, True), profile)
        self.assertEqual(resolve(["--no-sudo"]).no_sudo, True)
        both = resolve(["--use-sudo", "--no-sudo"])
        self.assertEqual((both.no_sudo, both.use_sudo), (True, False))
        # a resume keeps what the first run was told; a state from before this change (no_sudo False) is no sudo too
        self.assertEqual(resolve(["resume"], {"use_sudo": True, "no_sudo": False}).no_sudo, False)
        self.assertEqual(resolve(["resume"], {"no_sudo": False}).no_sudo, True)
        self.assertEqual(resolve(["resume"], {"use_sudo": True}).use_sudo, True)
        self.assertEqual(resolve(["resume", "--no-sudo"], {"use_sudo": True}).no_sudo, True)
        self.assertEqual(resolve(["resume", "--use-sudo"], {"no_sudo": True}).no_sudo, False)
        self.assertEqual(resolve([], {"use_sudo": True}).no_sudo, True)         # not a resume: saved flags ignored
        o = resolve(["--use-sudo"])
        saved = {k: getattr(o, k) for k in flow.PERSISTED}                      # what the plan writes to setup.json
        self.assertEqual((saved["use_sudo"], saved["no_sudo"]), (True, False))
        self.assertIn("--use-sudo", flow.build_parser().format_help())

    def test_install_end_to_end_no_staging_and_resume_without_stick(self):
        m = make_fake_stick.build(self.stick, full=True)
        with patched(rootsteps, run_root=no_root_steps), env(UV_STUB_LOG=self.uvlog), WriteLog() as log:
            rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network",
                                 "--profile", "laptop8g", "--until", "install"])
        self.assertEqual(rc, 0, text[-3000:])
        p = Paths(self.home)
        self.assertNotIn("STAGE", text)
        self.assertIn("no staging copy", text)
        self.assertFalse(os.path.exists(p.stage))
        self.assertFalse(os.path.exists(p.tmp))
        self.assertEqual(log.under(p.stage), {})
        self.assertIn("Footprint:", text)
        self.assertIn("Team space:", text)
        with open(p.state_file) as fh:
            st = json.load(fh)
        floor = {i["id"] for i in m["items"] if i["tier"] == "floor"}
        self.assertEqual(set(st["installed"]), floor)          # the upgrade tier was skipped
        for path in (p.env_file, os.path.join(p.bin, "sfctl"), p.sfsetup, p.manifest_copy,
                     os.path.join(p.tls, "ca.crt"), os.path.join(p.state, "version")):
            self.assertTrue(os.path.exists(path), path)
        rep = os.listdir(os.path.join(self.stick, "reports"))
        self.assertEqual(len(rep), 1)
        with open(os.path.join(self.stick, "reports", rep[0], "install.json")) as fh:
            inst_json = json.load(fh)
        self.assertEqual(inst_json["status"], "stopped-after-install")
        # which window opened and why (contract 10h): none here (no desktop, or no terminal), with the reason
        self.assertEqual(set(inst_json["window"]), {"kind", "reason"})
        self.assertEqual(inst_json["window"]["kind"], "none")
        self.assertTrue(inst_json["window"]["reason"].startswith("no setup window: "), inst_json["window"])
        self.assertIsInstance(inst_json["space"]["footprint_bytes"], int)
        with open(os.path.join(self.stick, "reports", rep[0], "plan.json")) as fh:
            self.assertGreater(json.load(fh)["space"]["add_estimate"], 0)
        # a second run is an update with nothing to do
        with patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(["resume", "--sf-home", self.home, "--until", "install"])
        self.assertEqual(rc, 0, text[-3000:])
        self.assertIn("KEEP", text)
        self.assertNotIn("    ADD    ", text)
        # the SSD copy runs on its own (after a reboot the stick may be gone): version, then resume
        out = subprocess.run([p.sfsetup, "version"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), SFSETUP_VERSION, out.stderr)
        shutil.move(self.stick, self.stick + "-unplugged")
        out = subprocess.run([p.sfsetup, "resume", "--until", "plan", "--no-network"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(out.returncode, 0, out.stdout[-3000:] + out.stderr[-2000:])
        self.assertIn("Plan approved on", out.stdout)
        self.assertEqual(len(os.listdir(p.reports)), 1)     # no stick: the report lands in $SF_HOME/reports

    def test_pending_path_without_sudo(self):
        """Box profile, no sudo, packages and the driver missing: everything else installs, the run ends
        PENDING (exit 5) with the block for the box owner, and resume carries on once the steps are done."""
        make_fake_stick.build(self.stick, full=True)
        fake = os.path.join(self.tmp, "fakebin")
        os.makedirs(fake)
        write_exe(fake, "sudo", "#!/bin/sh\necho 'sudo: not for this user' >&2\nexit 1\n")
        write_exe(fake, "loginctl", "#!/bin/sh\ncase \"$*\" in *show-user*) echo Linger=no;; *) exit 1;; esac\n")
        write_exe(fake, "systemctl", "#!/bin/sh\ncase \"$*\" in\n"
                                     "  *LoadState*) echo loaded;;\n  *get-default*) echo graphical.target;;\n"
                                     # one state per unit, as the real systemctl prints (the update guard counts them)
                                     "  *is-active*) shift 2; for a in \"$@\"; do echo inactive; done; exit 3;;\n"
                                     "esac\nexit 0\n")
        state = {"gpu": False}

        def gpu_ready():
            return state["gpu"], "NVIDIA RTX PRO 2000, 580.95" if state["gpu"] else "nvidia-smi failed"
        from sfsetup import probing
        facts = dict(FACTS_OK, nvidia_smi_ok=False, driver_major=None, gpu_present=True,
                     ubuntu_drivers_desktop=LIST_DESKTOP, ufw_enabled=False, linger_self="no")
        real_facts = probing.facts
        # item A: even where sudo would work (no-prompt) setup never runs it unless --use-sudo is given
        with patched(rootsteps, can_sudo=lambda: "no-prompt", missing_packages=lambda p: ["zstd", "sox", "build-essential"],
                     linger_on=lambda: False), \
                patched(probing, gpu_ready=gpu_ready, facts=lambda probe, u=None: dict(real_facts(probe, u), **facts)), \
                env(PATH=fake + os.pathsep + os.environ["PATH"], UV_STUB_LOG=self.uvlog):
            rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network",
                                 "--profile", "box", "--skip-upgrades"])
            self.assertEqual(rc, 5, text[-3000:])
            self.assertIn("PENDING (not a failure)", text)
            self.assertIn("Ask the server administrator or IT to run:", text)
            self.assertIn("sudo ubuntu-drivers install nvidia:580-open", text)
            self.assertNotIn("sudo apt-get install", text)           # optional packages: a note only
            self.assertNotIn("FAILED", text)
            self.assertIn(rootsteps.LINGER_OFF, text)                # item B: a note, enable-linger is never tried
            self.assertIn(rootsteps.REBOOT_NO_SUDO, text)            # item H: the team has no sudo to restart with
            self.assertNotIn("sudo reboot", text)
            p = Paths(self.home)
            rep = os.path.join(self.stick, "reports", report_runs(self.stick)[-1])
            self.assertTrue(any(n.endswith("-setup-pending")                # the field kit's bundle (contract 10f)
                                for n in os.listdir(os.path.join(self.stick, "reports", "diag"))))
            with open(os.path.join(rep, "install.json")) as fh:
                info = json.load(fh)
            self.assertEqual((info["status"], info["pending"]), ("pending", ["driver"]))
            with open(os.path.join(rep, "ROOT-STEPS.txt")) as fh:
                saved = fh.read()
            self.assertIn("sudo ubuntu-drivers install", saved)
            self.assertNotIn(os.environ.get("USER", "nobody-at-all"), saved.replace("$USER", ""))
            self.assertTrue(os.path.islink(p.app_current))      # everything that needs no root is in
            # The server administrator installs the driver and the packages; resume goes on to VERIFY
            state["gpu"] = True
            with patched(rootsteps, missing_packages=lambda p: []), \
                    patched(probing, facts=lambda probe, u=None: dict(real_facts(probe, u), **dict(
                        facts, nvidia_smi_ok=True, driver_major=580, driver_version="580.95"))):
                rc, text = run_flow(["resume", "--sf-home", self.home, "--until", "install"])
            self.assertEqual(rc, 0, text[-3000:])
            self.assertIn("KEEP", text)

    def test_budget_refusal(self):
        make_fake_stick.build(self.stick, full=True)
        make_fake_stick.add_sparse_item(self.stick, 60 * 10**9)           # over the 40 GB install budget
        with patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network",
                                 "--profile", "laptop8g"])
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("REFUSED (nothing was changed)", text)
        self.assertIn("over its 40.0 GB budget", text)
        self.assertIn("Stopped: nothing was changed. ", text)          # item F: not the bring-the-stick-back title
        self.assertNotIn("bring the stick back", text)
        self.assertFalse(os.path.exists(self.home))
        rep = report_runs(self.stick)
        with open(os.path.join(self.stick, "reports", rep[0], "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "refused-space")
        # a full team quota refuses even a small install (80 GB rule: keep 25 GB for recordings)
        from sfsetup import probing
        make_fake_stick.build(self.stick, full=True)
        tight = {"limit": 80 * 10**9, "used": 56 * 10**9, "left": 24 * 10**9, "has_quota": True, "tool": "quota",
                 "home_used": 56 * 10**9}
        with patched(probing, space=lambda mod, disk: dict(tight)), patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network",
                                 "--profile", "laptop8g"])
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("keeps 25.0 GB free for recordings", text)
        self.assertFalse(os.path.exists(self.home))

    def test_a_port_taken_by_another_program_stops_a_first_install_at_the_plan(self):
        """Shared box: with nothing of ours installed, a busy port is someone else's. Stop before writing anything
        instead of failing at the health check (2026-10-19)."""
        from sfsetup import probing
        make_fake_stick.build(self.stick, full=True)
        real_facts = probing.facts
        with patched(probing, facts=lambda probe, u=None: dict(real_facts(probe, u), our_tcp_ports_busy=[8443])), \
                patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network",
                                 "--profile", "laptop8g"])
        self.assertEqual(rc, 1, text[-3000:])
        self.assertIn("REFUSED (nothing was changed)", text)
        self.assertIn("Port 8443 is already used by another program", text)
        self.assertIn("Stopped: nothing was changed. ", text)          # item F: not the bring-the-stick-back title
        self.assertNotIn("bring the stick back", text)
        self.assertFalse(os.path.exists(os.path.join(self.home, "app")))
        with open(os.path.join(self.stick, "reports", report_runs(self.stick)[-1], "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "refused-ports")

    def test_resume_after_interruption(self):
        make_fake_stick.build(self.stick, full=True)
        calls = {"n": 0}
        real_stream = src._stream

        def flaky(srcpath, out, hashers, size_hint, label, say, done_before=0):
            if out is not None and "abc123" in srcpath:      # the clips item: after some files are in place
                calls["n"] += 1
                if calls["n"] == 2:
                    out.write(b"half")
                    raise KeyboardInterrupt
            return real_stream(srcpath, out, hashers, size_hint, label, say, done_before)
        argv = ["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network", "--profile", "laptop8g",
                "--until", "install"]
        with patched(rootsteps, run_root=no_root_steps), patched(src, _stream=flaky), env(UV_STUB_LOG=self.uvlog):
            rc, text = run_flow(argv)
        self.assertEqual(rc, 1)
        self.assertIn("Interrupted", text)
        p = Paths(self.home)
        with open(p.state_file) as fh:
            st = json.load(fh)
        self.assertIn("avatar-prof_duke", st["installed"])
        self.assertNotIn("clips-am_michael", st["installed"])
        clip_dir = os.path.join(p.data, "clips", "am_michael", "abc123")
        self.assertEqual([n for n in os.listdir(clip_dir) if n.endswith(".sfsetup-part")], [])
        first = os.path.join(clip_dir, sorted(os.listdir(clip_dir))[0])
        before = os.stat(first).st_mtime_ns
        with patched(rootsteps, run_root=no_root_steps), env(UV_STUB_LOG=self.uvlog), WriteLog() as log:
            rc, text = run_flow(["resume", "--sf-home", self.home, "--until", "install"])
        self.assertEqual(rc, 0, text[-3000:])
        self.assertIn("Plan approved on", text)
        with open(p.state_file) as fh:
            self.assertIn("clips-am_michael", json.load(fh)["installed"])
        self.assertEqual(os.stat(first).st_mtime_ns, before, "the file placed before the interruption is kept")
        self.assertNotIn(first + ".sfsetup-part", log.writes)
        self.assertEqual(log.under(os.path.join(p.models)), {}, "finished items are not written again")

    # ---------------------------------------------------------------------------- 2026-10-19 council fixes
    def laptop_argv(self, *extra):
        return ["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network", "--profile", "laptop8g",
                "--no-ui"] + list(extra)

    def final_event(self, bundle):
        with open(os.path.join(bundle, "events.jsonl")) as fh:
            return [e for e in map(json.loads, fh) if e["type"] == "final"][0]

    def pending_bundles(self):
        root = os.path.join(self.home, "diag", "pending")
        return sorted(os.path.join(root, n) for n in os.listdir(root)) if os.path.isdir(root) else []

    def latest_bundle(self):
        """The newest bundle on the stick (before anything is installed the bundle goes straight there)."""
        root = os.path.join(self.stick, "reports", "diag")
        return sorted((os.path.join(root, n) for n in os.listdir(root)), key=os.path.getmtime)[-1]

    def test_sf_home_is_private_when_created_and_on_every_run(self):
        """Item L: $SF_HOME is 0700 at creation and chmod 0700 again on every run, even if an older run (or the
        lock or the report) made it with the default mode."""
        make_fake_stick.build(self.stick, full=True)
        with patched(rootsteps, run_root=no_root_steps), env(UV_STUB_LOG=self.uvlog):
            rc, text = run_flow(self.laptop_argv("--until", "install"))
            self.assertEqual(rc, 0, text[-2000:])
            self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)           # created closed
            os.chmod(self.home, 0o755)
            rc, text = run_flow(["resume", "--sf-home", self.home, "--until", "install"])
            self.assertEqual(rc, 0, text[-2000:])
            self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)           # closed again by the next run
        shutil.rmtree(self.home)
        os.makedirs(self.home, mode=0o755)
        os.chmod(self.home, 0o755)
        with patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(self.laptop_argv("--until", "plan"))              # already by the plan's approval
        self.assertEqual(rc, 0, text[-2000:])
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)

    def test_an_interrupt_before_install_says_to_run_setup_again_from_the_stick(self):
        """Item J: Ctrl-C in PROBE or PLAN names the resume command only once the SSD copy of sfsetup exists."""
        from sfsetup import flow
        make_fake_stick.build(self.stick, full=True)

        def interrupt(*a, **k):
            raise KeyboardInterrupt
        for phase in ("phase_probe", "phase_plan"):
            with patched(flow, **{phase: interrupt}):
                rc, text = run_flow(self.laptop_argv())
            self.assertEqual(rc, 1, text[-2000:])
            self.assertIn("Interrupted (Ctrl-C). Run setup again from the stick: bash <stick>/setup.sh", text)
            self.assertNotIn("sfsetup resume", text)
            final = self.final_event(self.latest_bundle())
            self.assertIn("Run setup again from the stick: bash <stick>/setup.sh", final["reason"])
            self.assertNotIn("sfsetup resume", final["reason"])
        with patched(rootsteps, run_root=no_root_steps), env(UV_STUB_LOG=self.uvlog):
            rc, text = run_flow(self.laptop_argv("--until", "install"))
        self.assertEqual(rc, 0, text[-2000:])
        resume = flow.resume_cmd(Paths(self.home))
        with patched(flow, phase_plan=interrupt):                          # installed now: the command is the way back
            rc, text = run_flow(["resume", "--sf-home", self.home, "--no-ui"])
        self.assertEqual(rc, 1, text[-2000:])
        self.assertIn("Interrupted (Ctrl-C). Run %s to continue (finished steps are kept)." % resume, text)
        self.assertNotIn("bash <stick>/setup.sh", text)
        self.assertIn("Finished steps are kept; continue with: " + resume, self.final_event(self.latest_bundle())["reason"])

    def hangup(self, sig, close_terminal=True, then=None):
        """Item D: setup in its own process, parked in INSTALL. Our end of its terminal is closed (so any later print
        would fail, unless close_terminal is False), then `sig` is sent, and `then` a moment later (a second signal
        during the shutdown). Returns the exit code."""
        make_fake_stick.build(self.stick, full=True)
        driver = os.path.join(self.tmp, "hangup_driver.py")
        with open(driver, "w") as fh:
            fh.write(HANGUP_DRIVER)
        argv = [sys.executable, "-B", driver, UBUNTU] + self.laptop_argv()
        e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        for key in ("SF_STICK", "SF_HOME", "SF_PROFILE"):
            e.pop(key, None)
        proc = subprocess.Popen(argv, env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
        watchdog = threading.Timer(300, proc.kill)
        watchdog.start()
        try:
            seen = []
            for line in proc.stdout:
                seen.append(line)
                if "INSTALL-STARTED" in line:
                    break
            else:
                self.fail("setup never reached INSTALL: %s" % "".join(seen)[-2000:])
            if close_terminal:
                proc.stdout.close()
            os.kill(proc.pid, sig)
            if then:
                time.sleep(0.3)
                try:
                    os.kill(proc.pid, then)
                except ProcessLookupError:
                    pass
            return proc.wait(timeout=240)
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def check_interrupted_run(self, why):
        run = report_runs(self.stick)[-1]
        with open(os.path.join(self.stick, "reports", run, "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "interrupted")
        bundles = self.pending_bundles()
        self.assertEqual(len(bundles), 1, bundles)
        self.assertTrue(bundles[0].endswith("-setup-failed"), bundles)
        with open(os.path.join(bundles[0], "summary.json")) as fh:
            s = json.load(fh)
        self.assertEqual((s["kind"], s["exit_code"], s["phase"]), ("setup-failed", 1, "install"))
        self.assertIn(why, s["reason"])
        self.assertTrue(os.path.isdir(os.path.join(self.stick, "reports", "diag", os.path.basename(bundles[0]))))
        self.assertIn("run setup again from the stick: bash <stick>/setup.sh".lower(),
                      self.final_event(bundles[0])["reason"].lower())      # nothing is installed yet in this test

    def test_a_closed_terminal_ends_as_an_interrupt_with_a_bundle(self):
        """SIGHUP: fds 1 and 2 go to /dev/null first, so the end text and the bundle's progress lines cannot fail on
        a terminal that is gone, and the report, install.json and the bundle are written as for Ctrl-C."""
        rc = self.hangup(signal.SIGHUP)
        self.assertEqual(rc, 1)
        self.check_interrupted_run("the window was closed or the session ended")

    def test_a_logout_or_kill_ends_as_an_interrupt_with_a_bundle(self):
        """SIGTERM with the terminal still there; a SIGHUP right after it (the session ending) cannot cut the
        shutdown short."""
        rc = self.hangup(signal.SIGTERM, close_terminal=False, then=signal.SIGHUP)
        self.assertEqual(rc, 1)
        self.check_interrupted_run("setup was asked to stop")

    def test_the_signal_handlers_are_put_back_and_only_the_first_signal_counts(self):
        from sfsetup import flow
        before = (signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM))
        restore = flow.install_hangup_handlers()
        try:
            self.assertEqual((signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM)),
                             (flow._on_hangup, flow._on_hangup))
            with self.assertRaises(KeyboardInterrupt):
                flow._on_hangup(signal.SIGTERM, None)       # SIGHUP is only tried in a subprocess (it detaches fds)
            self.assertEqual((signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM)),
                             (flow._after_the_first, flow._after_the_first))   # a second one cannot cut it short
            self.assertIsNone(flow._after_the_first(signal.SIGTERM, None))
            self.assertEqual(flow.interrupted_by(), "setup was asked to stop")
        finally:
            restore()
        self.assertEqual((signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM)), before)
        self.assertEqual(flow.interrupted_by(), "setup was asked to stop")      # main() still words it after the restore
        seen = []
        worker = threading.Thread(target=lambda: seen.append(flow.install_hangup_handlers()))
        worker.start()
        worker.join()
        self.assertTrue(callable(seen[0]))              # not the main thread: nothing is changed, nothing raises
        seen[0]()
        self.assertEqual((signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM)), before)
        flow._HANGUP["signal"] = None

    def test_an_unexpected_exception_is_one_line_with_the_resume_command_never_a_traceback(self):
        """Item E: main() catches what escapes. The traceback stays in the report and the bundle."""
        from sfsetup import flow, uiserver
        make_fake_stick.build(self.stick, full=True)

        def boom(*a, **k):
            raise ValueError("kaput")
        with patched(uiserver, start_for=boom):               # before any report or bundle exists
            rc, text = run_flow(self.laptop_argv())
        self.assertEqual(rc, 1, text[-2000:])
        self.assertIn("FAILED: ValueError: kaput. Finished steps are kept; run: bash <stick>/setup.sh", text)
        self.assertNotIn("Traceback", text)
        with patched(rootsteps, run_root=no_root_steps), env(UV_STUB_LOG=self.uvlog):
            rc, text = run_flow(self.laptop_argv("--until", "install"))
        self.assertEqual(rc, 0, text[-2000:])
        with patched(flow, phase_verify=boom):                # inside the bundled run, with the SSD copy installed
            rc, text = run_flow(["resume", "--sf-home", self.home, "--no-ui"])
        self.assertEqual(rc, 1, text[-2000:])
        self.assertIn("FAILED: ValueError: kaput. Finished steps are kept; run: %s resume" % Paths(self.home).sfsetup,
                      text)
        self.assertNotIn("Traceback", text)
        run = report_runs(self.stick)[-1]
        with open(os.path.join(self.stick, "reports", run, "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "failed")
        with open(os.path.join(self.stick, "reports", run, "steps.jsonl")) as fh:
            self.assertIn("Traceback (most recent call last)", fh.read())
        with open(os.path.join(self.pending_bundles()[-1], "summary.json")) as fh:
            s = json.load(fh)
        self.assertIn("ValueError: kaput", s["reason"])
        self.assertIn("kaput", s["traceback"])

    def test_a_stick_that_stops_answering_during_install_is_said_so(self):
        """Item E: an OSError from a vanished stick at the phase_install call site becomes a SetupError with the
        way back; a full disk on the box stays what it is."""
        from sfsetup import flow
        make_fake_stick.build(self.stick, full=True)
        on_stick = os.path.join(self.stick, "payload", "x")

        def eio(*a):
            raise OSError(errno.EIO, "Input/output error", on_stick)
        with patched(flow, phase_install=eio), patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(self.laptop_argv())
        self.assertEqual(rc, 1, text[-2000:])
        self.assertIn("FAILED: The stick stopped answering. Plug it in again and run: bash <stick>/setup.sh", text)
        run = report_runs(self.stick)[-1]
        with open(os.path.join(self.stick, "reports", run, "install.json")) as fh:
            self.assertEqual(json.load(fh)["status"], "failed")

        def pulled(*a):
            shutil.move(self.stick, self.stick + "-unplugged")        # the report folder was on the stick
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", on_stick)
        with patched(flow, phase_install=pulled), patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(self.laptop_argv())
        self.assertEqual(rc, 1, text[-2000:])
        self.assertIn("FAILED: The stick stopped answering. Plug it in again and run:", text)
        self.assertNotIn("FileNotFoundError", text)
        self.assertNotIn("Traceback", text)
        folders = os.listdir(Paths(self.home).reports)                 # the ending went to the box instead
        self.assertEqual(len(folders), 1)
        with open(os.path.join(Paths(self.home).reports, folders[0], "install.json")) as fh:
            info = json.load(fh)
        self.assertEqual(info["status"], "failed")
        self.assertIn("The stick stopped answering", info["error"])
        shutil.move(self.stick + "-unplugged", self.stick)

        def full(*a):
            raise OSError(errno.ENOSPC, "No space left on device", os.path.join(self.home, "models", "x"))
        with patched(flow, phase_install=full), patched(rootsteps, run_root=no_root_steps):
            rc, text = run_flow(self.laptop_argv())
        self.assertEqual(rc, 1, text[-2000:])
        self.assertNotIn("The stick stopped answering", text)
        self.assertIn("FAILED: OSError: [Errno 28] No space left on device", text)
        ctx = make_ctx(self.tmp, stick=self.stick)
        self.assertTrue(flow.stick_stopped_answering(ctx, OSError(errno.EIO, "io")))      # no file named: the stick
        self.assertFalse(flow.stick_stopped_answering(ctx, PermissionError(errno.EACCES, "no", on_stick)))
        self.assertFalse(flow.stick_stopped_answering(make_ctx(self.tmp), OSError(errno.EIO, "io")))   # no stick at all

    def test_the_reboot_text_names_sudo_only_for_a_team_that_has_it(self):
        """Item H, the REBOOT NEEDED block (exit 3)."""
        from sfsetup import flow
        from sfsetup.util import StopBeforeVerify
        make_fake_stick.build(self.stick, full=True)
        for sudo, want, other in ((None, rootsteps.REBOOT_NO_SUDO, "sudo reboot"),
                                  ("off", rootsteps.REBOOT_NO_SUDO, "sudo reboot"),
                                  ("none", rootsteps.REBOOT_NO_SUDO, "sudo reboot"),
                                  ("no-prompt", "sudo reboot", rootsteps.REBOOT_NO_SUDO),
                                  ("password", "sudo reboot", rootsteps.REBOOT_NO_SUDO)):
            def stops(ctx, f, m, needed, mpath, sudo=sudo):
                ctx.root_sudo = sudo
                raise StopBeforeVerify("The NVIDIA driver is installed but not loaded (test).", reboot=True)
            with patched(flow, phase_install=stops):
                rc, text = run_flow(self.laptop_argv())
            self.assertEqual(rc, 3, text[-2000:])
            block = text[text.index("REBOOT NEEDED"):text.index("Then log in again and run:")]
            self.assertIn("    %s\n" % want, block, sudo)
            self.assertNotIn(other, block, sudo)

    def fake_doctor(self, rows, rc=1, probe=None):
        """phase_verify against a stand-in sfctl that prints `rows` and exits rc. Returns (ctx, error or None)."""
        from sfsetup import flow
        ctx = make_ctx(self.tmp)
        ctx.probe = probe if probe is not None else {}
        ctrl = os.path.join(ctx.paths.app_current, "controller")
        os.makedirs(ctrl, exist_ok=True)
        for name, text in (("sfctl.py", FAKE_SFCTL_DOCTOR), ("rows.txt", rows), ("rc.txt", str(rc))):
            with open(os.path.join(ctrl, name), "w") as fh:
                fh.write(text)
        error = None
        with patched(inst, tool_python=lambda c: sys.executable), \
                patched(flow, unit_states=lambda names, timeout=30: ["inactive"] * len(names)):
            try:
                flow.phase_verify(ctx)
            except SetupError as exc:
                error = str(exc)
        with open(os.path.join(ctrl, "argv.txt")) as fh:
            ctx.doctor_argv = fh.read()
        return ctx, error

    def test_doctor_waits_up_to_600_s_and_a_slow_backend_says_to_resume(self):
        """Item I."""
        from sfsetup import flow
        ctx, error = self.fake_doctor("      doctor: 13 checks\nPASS  gpu                    RTX PRO 2000\n"
                                      "FAIL  backend /health         not ready\n", rc=1)
        self.assertEqual(ctx.doctor_argv, "doctor --wait 600")
        self.assertEqual(flow.DOCTOR_WAIT_S, 600)
        self.assertEqual(flow.SERVICE_READY_TIMEOUT_S, 600)         # the page's rows give up no earlier than the doctor
        self.assertTrue(error.startswith("FAIL: sprintforge doctor exit 1. Its output is above"), error)
        self.assertTrue(error.endswith("A first start can be slow: run resume once more."), error)
        self.assertNotIn("GPU memory", error)
        ctx, error = self.fake_doctor("FAIL  edge                   kiosk listener answered nothing\n", rc=1)
        self.assertNotIn("slow", error)                              # only a backend health failure says it
        self.assertNotIn("GPU memory", error)
        ctx, error = self.fake_doctor("PASS  gpu                    RTX PRO 2000\n", rc=0)
        self.assertIsNone(error)
        self.assertEqual(ctx.doctor_argv, "doctor --wait 600")
        ctx = make_ctx(os.path.join(self.tmp, "dry"), dry_run=True, no_systemd=True)
        with patched(inst, tool_python=lambda c: "python3"):
            flow.phase_verify(ctx)
        self.assertIn("doctor --no-start --wait 600", "\n".join(ctx.said))     # the foreground supervisor's command

    def test_a_doctor_failure_on_gpu_memory_or_residency_names_the_other_program(self):
        """Item P: with the figure PROBE read for other programs' GPU memory when it is there."""
        probe = {"gpu": {"compute_processes": {"count": 2, "vram_mib_total": 18432}}}
        rows = ("PASS  gpu                    RTX PRO 2000\n"
                "FAIL  ollama residency        llama3.2:latest is partly on the CPU (4000 of 6000 MiB on the GPU)\n")
        ctx, error = self.fake_doctor(rows, rc=1, probe=probe)
        base = ctx.paths.root
        self.assertIn("Another program may be using the GPU memory. About 18432 MiB were in use by other programs "
                      "when setup checked. Run sprintforge doctor again when it is free, then sprintforge start "
                      "--kiosk.", error)
        ctx, error = self.fake_doctor(rows, rc=1)                          # no figure: the sentence without it
        self.assertIn("Another program may be using the GPU memory. Run sprintforge doctor again when it is free, "
                      "then sprintforge start --kiosk.", error)
        self.assertNotIn("MiB were in use", error)
        ctx, error = self.fake_doctor(
            "FAIL  model llama3.2:latest   /api/chat answered 500: CUDA error: out of memory\n", rc=1,
            probe={"gpu": {"compute_processes": {"count": 0, "vram_mib_total": 0}}})
        self.assertIn("Another program may be using the GPU memory.", error)
        self.assertNotIn("MiB were in use", error)                         # nothing else was on the GPU at PROBE
        ctx, error = self.fake_doctor("FAIL  tls                    CA expired\n", rc=1)
        self.assertNotIn("GPU memory", error)

    def test_the_self_test_failure_ends_with_how_to_run_anyway(self):
        """Item C: both commands exist exactly as printed (sfctl start --kiosk, sfsetup resume --skip-selftest)."""
        from sfsetup import flow
        paths = Paths("/home/team/sprintforge")
        with env(HOME="/home/team"):
            text = flow.selftest_anyway(paths)
        self.assertEqual(text, "SprintForge is installed. To run it anyway: sprintforge start --kiosk . "
                               "To redo setup without the test: ~/sprintforge/tools/sfsetup resume --skip-selftest")
        o = flow.build_parser().parse_args(["resume", "--skip-selftest"])
        self.assertEqual((o.command, o.skip_selftest), ("resume", True))
        with open(os.path.join(DEV_ROOT, "controller", "sfctl.py"), "r", encoding="utf-8") as fh:
            source = fh.read()
        start = source.split('add_parser("start"', 1)[1].split("add_parser(", 1)[0]
        self.assertIn('add_argument("--kiosk"', start)                      # sfctl start --kiosk
        doctor = source.split('add_parser("doctor"', 1)[1].split("add_parser(", 1)[0]
        self.assertIn('add_argument("--wait"', doctor)                      # sfctl doctor --wait N (item I)

    def test_no_at_the_plan_changes_nothing(self):
        from sfsetup import flow
        run = os.path.join(self.tmp, "run")
        os.makedirs(run, mode=0o700)
        make_fake_stick.build(self.stick)
        with patched(flow, ask_yes_no=lambda prompt: False), env(XDG_RUNTIME_DIR=run):
            rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--no-network", "--profile", "laptop8g"])
        self.assertEqual(rc, 4, text[-2000:])
        self.assertIn("Nothing was changed", text)
        self.assertFalse(os.path.exists(self.home))

    def fake_systemctl(self, active=(), stuck=(), nobus=False):
        """A systemctl --user with state: `active` units answer active until a stop, `stuck` ones stay
        deactivating, `nobus` prints no states (no user manager to ask). Returns the calls log path."""
        fake_bin = os.path.join(self.tmp, "bin")
        state = os.path.join(self.tmp, "sysd")
        os.makedirs(fake_bin, exist_ok=True)
        os.makedirs(state, exist_ok=True)
        for u in active:
            open(os.path.join(state, "active-" + u), "w").close()
        for u in stuck:
            open(os.path.join(state, "stuck-" + u), "w").close()
        if nobus:
            open(os.path.join(state, "nobus"), "w").close()
        calls = os.path.join(self.tmp, "calls.log")
        write_exe(fake_bin, "systemctl", "#!/bin/sh\nS=%s\necho \"$*\" >> %s\n" % (state, calls) + r'''
case "$2" in
  is-active)
    shift 2
    if [ -f "$S/nobus" ]; then echo "Failed to connect to bus: No medium found" >&2; exit 1; fi
    rc=0
    for u in "$@"; do
      if [ -f "$S/stuck-$u" ]; then echo deactivating
      elif [ -f "$S/active-$u" ]; then echo active
      else echo inactive; rc=3; fi
    done
    exit $rc;;
  stop) rm -f "$S/active-$3"; exit 0;;
esac
exit 0
''')
        return fake_bin, calls

    def test_update_stops_running_units_first(self):
        from sfsetup import flow
        fake_bin, calls = self.fake_systemctl(active=("sprintforge.target", "sf-ollama.service", "sf-gateway.service"))
        with env(PATH=fake_bin + os.pathsep + os.environ["PATH"]):
            ctx = make_ctx(self.tmp)
            flow.stop_running_units(ctx)
            flow.stop_running_units(make_ctx(self.tmp, no_systemd=True))
            flow.stop_running_units(make_ctx(os.path.join(self.tmp, "d"), dry_run=True))
        with open(calls) as fh:
            log = fh.read().splitlines()
        self.assertEqual(len([l for l in log if "is-active" in l]), 3)     # before and after the stop, then the dry run
        self.assertEqual([l for l in log if " stop " in l],
                         ["--user stop sprintforge.target", "--user stop sf-ollama.service",
                          "--user stop sf-gateway.service"])
        self.assertEqual([s["result"] for s in ctx.report.install["steps"] if s["step"] == "stop-running"], ["done"])

    def test_update_refuses_when_the_user_manager_cannot_be_asked(self):
        """Codex review 2026-10-15: a failed query used to count as nothing running, and the files were replaced."""
        from sfsetup import flow
        fake_bin, calls = self.fake_systemctl(nobus=True)
        with env(PATH=fake_bin + os.pathsep + os.environ["PATH"]):
            with self.assertRaises(SetupError) as cm:
                flow.stop_running_units(make_ctx(self.tmp))
            flow.stop_running_units(make_ctx(os.path.join(self.tmp, "d"), dry_run=True))     # a dry run only notes it
        self.assertIn("Could not ask systemctl --user whether SprintForge is running, so nothing was replaced",
                      str(cm.exception))
        with env(PATH=os.path.join(self.tmp, "empty-bin")):                  # no systemctl at all
            with self.assertRaises(SetupError):
                flow.stop_running_units(make_ctx(os.path.join(self.tmp, "e")))

    def test_update_refuses_when_a_unit_does_not_stop(self):
        from sfsetup import flow
        fake_bin, calls = self.fake_systemctl(active=("sf-gateway.service",), stuck=("sf-backend.service",))
        ctx = make_ctx(self.tmp)
        with env(PATH=fake_bin + os.pathsep + os.environ["PATH"]):
            with self.assertRaises(SetupError) as cm:
                flow.stop_running_units(ctx)
        self.assertIn("not confirmed stopped: sf-backend.service (deactivating)", str(cm.exception))
        self.assertIn("nothing was replaced", str(cm.exception))
        with open(calls) as fh:
            self.assertIn("--user stop sf-backend.service", fh.read())
        self.assertEqual([s["result"] for s in ctx.report.install["steps"] if s["step"] == "stop-running"], ["fail"])

    def test_dry_run_changes_nothing(self):
        make_fake_stick.build(self.stick, full=True)
        before = sorted(os.listdir(self.stick))
        rc, text = run_flow(["--stick", self.stick, "--sf-home", self.home, "--dry-run", "--no-network",
                             "--profile", "laptop8g", "--kiosk"])
        self.assertEqual(rc, 0, text[-2000:])
        self.assertFalse(os.path.exists(self.home))
        self.assertEqual(sorted(os.listdir(self.stick)), before)
        for needle in ("rejoin 2 parts payload/models/tiny/weights.bin", "--no-index", "--find-links",
                       "verifying sha256 as it writes", "doctor --no-start", "Dry run finished",
                       "opening the kiosk browser"):
            self.assertIn(needle, text)
        self.assertNotIn("xserver", text)
        self.assertNotIn("openbox", text)

    def test_stick_is_found_where_the_desktop_mounts_it(self):
        from sfsetup import flow
        make_fake_stick.build(self.stick)
        with env(SF_STICK=self.stick):
            self.assertEqual(flow.find_stick(), os.path.abspath(self.stick))
        run, old = "/run/media/team-under-test/SPRINTFORGE", "/media/team-under-test/SPRINTFORGE"
        with env(SF_STICK=None, USER="team-under-test"):
            # Ubuntu 26.04 mounts it under /run/media/$USER, older releases under /media/$USER (VM test 2026-10-15):
            # the label first, then both, each only when it is a mount point, then the manual /mnt/usb
            with patched(flow, label_mounts=lambda label: ["/media/x/BYLABEL"] if label == "SPRINTFORGE" else []), \
                    patched(os.path, ismount=lambda p: p in (run, old)):
                found = flow.stick_candidates()
            self.assertEqual(found, ["/media/x/BYLABEL", run, old, "/mnt/usb"])
            with patched(flow, label_mounts=lambda label: []), patched(os.path, ismount=lambda p: p == run):
                self.assertEqual(flow.stick_candidates(), [run, "/mnt/usb"])
            with patched(flow, label_mounts=lambda label: []), patched(os.path, ismount=lambda p: False):
                self.assertEqual(flow.stick_candidates(), ["/mnt/usb"])      # a leftover empty folder is no candidate
            self.assertEqual(flow.find_stick(self.stick), os.path.abspath(self.stick))
            with patched(flow, label_mounts=lambda label: [self.stick] if label == "SPRINTFORGE" else []):
                self.assertEqual(flow.find_stick(), os.path.abspath(self.stick))     # found by its label

    def test_a_second_run_exits_7_at_once_and_touches_nothing(self):
        """Pressing Enter on Launch this again while a setup runs (VM test 2026-10-15): the lock is taken first,
        before State, the report, the stick sync or any window; the second run says one line and exits 7."""
        import fcntl
        from sfsetup import flow
        from sfsetup.util import ALREADY_RUNNING_LINE, AlreadyRunning
        make_fake_stick.build(self.stick, full=True)
        run_dir = os.path.join(self.tmp, "xdg")
        os.makedirs(run_dir, mode=0o700)
        stick_before = sorted(os.listdir(self.stick))
        argv = ["--stick", self.stick, "--sf-home", self.home, "--yes", "--no-network", "--profile", "laptop8g"]

        def boom(*a, **kw):
            raise AssertionError("a window or a page was started by the second run")
        with env(XDG_RUNTIME_DIR=run_dir):
            paths = Paths(self.home)
            first = flow._lock(paths, False)                       # the first run holds the lock
            self.assertIsNotNone(first)
            try:
                with patched(flow.uiserver, start_for=boom), patched(flow, Report=boom, State=boom):
                    rc, text = run_flow(argv)
                self.assertEqual((rc, text.strip()), (7, ALREADY_RUNNING_LINE), text)
                self.assertEqual(rc, flow.EXIT_ALREADY_RUNNING)
                with self.assertRaises(AlreadyRunning):
                    flow._lock(paths, False)
                self.assertIsNone(flow._lock(paths, True))          # a dry run never takes it
                # the same through the real entry point: python3 -m sfsetup
                e = dict(os.environ, XDG_RUNTIME_DIR=run_dir, PYTHONPATH=UBUNTU, PYTHONDONTWRITEBYTECODE="1")
                done = subprocess.run([sys.executable, "-m", "sfsetup"] + argv, env=e, capture_output=True, text=True,
                                      stdin=subprocess.DEVNULL, timeout=120)
                self.assertEqual(done.returncode, 7, done.stdout + done.stderr)
                self.assertEqual(done.stdout.strip(), ALREADY_RUNNING_LINE)
            finally:
                first.close()
            self.assertFalse(os.path.exists(self.home))             # no state folder, no report, nothing installed
            self.assertEqual(sorted(os.listdir(self.stick)), stick_before)    # no reports/ folder on the stick
            again = flow._lock(paths, False)                        # the first run ended: the lock is free again
            self.assertIsNotNone(again)
            again.close()

    def test_runtime_env_writes_the_internal_secret_before_any_service(self):
        from sfsetup import flow
        run = os.path.join(self.tmp, "xdg")
        os.makedirs(run, mode=0o700)
        for profile in ("laptop8g", "box"):
            ctx = make_ctx(os.path.join(self.tmp, profile), profile=profile, no_systemd=True)
            with env(XDG_RUNTIME_DIR=run, SF_INTERNAL_SECRET_FILE=None, SF_PROF_TOKEN_FILE=None):
                e = flow.runtime_env(ctx)
            path = e["SF_INTERNAL_SECRET_FILE"]
            self.assertEqual(path, os.path.join(run, "sprintforge", "internal-secret"))
            with open(path) as fh:
                secret = fh.read()
            self.assertGreaterEqual(len(secret), 43)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(e["SF_PROF_TOKEN_FILE"]).st_mode & 0o777, 0o600)
            self.assertNotIn(secret, json.dumps({k: v for k, v in e.items() if k.startswith("SF_")}))


# ------------------------------------------------------------------------------ sfctl without systemd (Linux)
STUB_SERVICE = r'''import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port, kind, log = int(sys.argv[1]), sys.argv[2], sys.argv[3]
# Ollama answers like sf-ollama with OLLAMA_KEEP_ALIVE=-1: the live model resident, all on the GPU, no expiry
RESIDENT = {"name": "llama3.2:latest", "model": "llama3.2:latest", "size": 2147483648, "size_vram": 2147483648,
            "expires_at": "2318-01-01T00:00:00Z"}
ANSWERS = {"/health": {"ok": True, "ready": True, "code": 0}, "/api/version": {"version": "0.40.3-stub"},
           "/__sf/instance": {"ok": True, "home": os.environ.get("SF_HOME")},
           "/api/ps": {"models": [RESIDENT]}, "/__sf/live/status": {"available": True},
           "/api/chat": {"message": {"role": "assistant", "content": "A"},
                         "logprobs": [{"token": "A", "logprob": -0.01, "top_logprobs": [{"token": "A", "logprob": -0.01}]}]}}
class H(BaseHTTPRequestHandler):
    def _send(self, body=b""):
        path = self.path.split("?")[0]
        with open(log, "a") as fh:   # what arrived; X-SF-Internal only as present or not
            fh.write(json.dumps({"kind": kind, "method": self.command, "path": path,
                                 "internal": self.headers.get("X-SF-Internal") is not None,
                                 "body": body.decode("utf-8", "replace")}) + "\n")
        data = json.dumps(ANSWERS.get(path, {"ok": True})).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        self._send()
    def do_POST(self):
        self._send(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
    def log_message(self, *a): pass
print("stub %s on 127.0.0.1:%d" % (kind, port), flush=True)
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''
PORTS = {"sf-ollama": 48535, "sf-backend": 48110, "sf-gateway": 48100, "sf-edge": 48444}


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


@linux_only
class SfctlNoSystemdTests(unittest.TestCase):
    """controller/sfctl.py under SF_NO_SYSTEMD: start runs stub units (ports 48xxx) in the foreground and
    opens the kiosk with a fake browser, doctor skips the unit checks and reports footprint and quota,
    stop ends the foreground supervisor through its pid file. No real browser, no systemd, no GPU work.
    Since 2026-10-14 also: the internal secret (0600 in a 0700 folder, never printed), and on laptop8g the
    doctor's model check sends no keep_alive or num_ctx, so its residency check passes against an Ollama
    that holds the model with keep_alive -1."""

    def test_start_kiosk_doctor_stop(self):
        sfctl = os.path.join(DEV_ROOT, "controller", "sfctl.py")
        for port in PORTS.values():
            self.assertFalse(port_open(port), "port %d is busy; the test needs it free" % port)
        with tempfile.TemporaryDirectory(prefix="sfctl-nosd-") as tmp:
            home = os.path.join(tmp, "sf")
            udir = os.path.join(home, "units")
            os.makedirs(udir)
            stub = os.path.join(tmp, "stub_service.py")
            with open(stub, "w") as fh:
                fh.write(STUB_SERVICE)
            reqlog = os.path.join(tmp, "requests.jsonl")
            for name, port in PORTS.items():
                with open(os.path.join(udir, name + ".service"), "w") as fh:
                    fh.write("[Service]\nExecStart=%s %s %d %s %s\nRestart=no\n" % (sys.executable, stub, port, name,
                                                                                    reqlog))
            fake = os.path.join(tmp, "bin")
            os.makedirs(fake)
            browser_log = os.path.join(tmp, "browser.log")
            write_exe(fake, "firefox", "#!/bin/sh\necho \"$*\" >> %s\n" % browser_log)
            run = os.path.join(tmp, "run")
            os.makedirs(run, mode=0o700)
            e = {k: v for k, v in os.environ.items() if not k.startswith(("SF_", "XDG_RUNTIME", "WAYLAND", "DISPLAY"))}
            e.update(SF_HOME=home, XDG_RUNTIME_DIR=run, PATH=fake + os.pathsep + os.environ["PATH"], DISPLAY=":99",
                     SF_PROFILE="laptop8g", SF_AIRGAP="1", SF_BACKEND_URL="http://127.0.0.1:48110",
                     SF_GATEWAY_URL="http://127.0.0.1:48100", SF_OLLAMA_URL="http://127.0.0.1:48535",
                     SF_TTS_URL="http://127.0.0.1:48130", SF_KIOSK_PORT="48444", SF_EDGE_PORT="48443",
                     SF_TLS_DIR=os.path.join(home, "tls"), SF_LAN_IP="127.0.0.1", HOME=os.path.join(tmp, "home"))
            os.makedirs(e["HOME"])
            out_path = os.path.join(tmp, "start.out")
            with open(out_path, "w") as out:
                proc = subprocess.Popen([sys.executable, sfctl, "--no-systemd", "start", "--wait", "20", "--kiosk"],
                                        env=e, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        start_new_session=True)     # no controlling tty: the token stays off screen
            try:
                deadline = time.time() + 60
                text = ""
                while time.time() < deadline and "runs in this terminal" not in text:
                    time.sleep(0.5)
                    with open(out_path) as fh:
                        text = fh.read()
                    self.assertIsNone(proc.poll(), text)
                self.assertIn("runs in this terminal", text)
                self.assertIn("gateway up, backend ready", text)
                self.assertIn("kiosk URL:     http://127.0.0.1:48444/?mode=live#/student", text)
                self.assertIn("air-gapped mode: on-box only", text)
                self.assertNotIn("professor URL:", text)
                self.assertNotIn("token=", text)
                for port in PORTS.values():
                    self.assertTrue(port_open(port), port)
                self.assertTrue(os.path.isfile(os.path.join(run, "sprintforge", "supervisor.pid")))
                self.assertTrue(os.path.isfile(os.path.join(run, "sprintforge", "governor.json")))
                time.sleep(0.5)
                with open(browser_log) as fh:
                    args = fh.read()
                self.assertIn("--kiosk http://127.0.0.1:48444/?mode=live#/student", args)
                self.assertIn("--profile %s" % os.path.join(home, "kiosk", "firefox"), args)
                self.assertTrue(os.path.isfile(os.path.join(home, "kiosk", "firefox", "user.js")))
                status = subprocess.run([sys.executable, sfctl, "status", "--no-systemd"], env=e, capture_output=True,
                                        text=True, timeout=60)
                self.assertIn("running in the foreground (pid %d)" % proc.pid, status.stdout)
                doctor = subprocess.run([sys.executable, sfctl, "--no-systemd", "doctor"], env=e, capture_output=True,
                                        text=True, timeout=600)
                self.assertIn("SKIP  units installed", doctor.stdout)
                # Each label must carry its own prefix (sfctl check_footprint / check_quota). The quota
                # line is WARN on hosts with less than the 25 GB recordings reserve, e.g. GitHub runners.
                self.assertRegex(doctor.stdout, r"(PASS  footprint\s+|WARN  footprint\s+over budget: )\d+\.\d GB in ")
                self.assertRegex(doctor.stdout, r"(PASS  quota\s+|WARN  quota\s+recordings may not fit: "
                                                r"|FAIL  quota\s+almost full: )\d+\.\d GB used of ")
                self.assertIn("PASS  gateway /health", doctor.stdout)
                self.assertNotIn("box-only", doctor.stdout)
                # laptop8g is box-like: models.box.json applies, no keep_alive or num_ctx goes out, residency passes
                self.assertIn("PASS  model llama3.2:latest", doctor.stdout)
                self.assertIn("PASS  ollama residency", doctor.stdout)
                with open(reqlog) as fh:
                    reqs = [json.loads(line) for line in fh if line.strip()]
                chats = [r for r in reqs if r["kind"] == "sf-ollama" and r["path"] == "/api/chat"]
                self.assertTrue(chats)
                for r in chats:
                    body = json.loads(r["body"])
                    self.assertNotIn("keep_alive", body)
                    self.assertNotIn("num_ctx", body.get("options") or {})
                self.assertFalse([r for r in reqs if r["kind"] == "sf-ollama" and r["internal"]])   # never to Ollama
                self.assertFalse([r for r in reqs if r["path"] == "/health" and r["method"] == "GET" and r["internal"]])
                # the internal secret: written by start before the services, private, never on screen
                self.assertIn("internal secret renewed in", text)
                secret_path = os.path.join(run, "sprintforge", "internal-secret")
                self.assertEqual(os.stat(secret_path).st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(os.path.dirname(secret_path)).st_mode & 0o777, 0o700)
                with open(secret_path) as fh:
                    secret = fh.read().strip()
                self.assertGreaterEqual(len(secret), 43)
                self.assertNotIn(secret, text + doctor.stdout + doctor.stderr + status.stdout)
                stop = subprocess.run([sys.executable, sfctl, "--no-systemd", "stop"], env=e, capture_output=True,
                                      text=True, timeout=120)
                self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
                self.assertIn("stopped the foreground supervisor", stop.stdout)
                proc.wait(timeout=60)
                for port in PORTS.values():
                    self.assertFalse(port_open(port), "port %d still open after stop" % port)
                self.assertFalse(os.path.exists(os.path.join(run, "sprintforge", "supervisor.pid")))
                kiosk_off = subprocess.run([sys.executable, sfctl, "--no-systemd", "kiosk"], capture_output=True,
                                           text=True, timeout=60, env=dict(e, DISPLAY=""))
                self.assertEqual(kiosk_off.returncode, 1)
                self.assertIn("no desktop session", kiosk_off.stdout)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=30)
                for port in PORTS.values():          # never leave a stub listening
                    if port_open(port):
                        subprocess.run(["pkill", "-f", "stub_service.py %d" % port])


# ------------------------------------------------------------------------------ the box's python (3.13/3.14)
REMOVED_MODULES = {
    "distutils", "imp", "asynchat", "asyncore", "smtpd",                      # removed in 3.12
    "aifc", "audioop", "cgi", "cgitb", "chunk", "crypt", "imghdr", "mailcap",  # removed in 3.13 (PEP 594)
    "msilib", "nis", "nntplib", "ossaudiodev", "pipes", "sndhdr", "spwd", "sunau", "telnetlib", "uu",
    "xdrlib", "lib2to3", "tkinter.tix",
    "binhex", "formatter", "parser", "symbol", "macpath", "dummy_threading",  # removed earlier
    "sre_compile", "sre_constants", "sre_parse",                              # deprecated aliases
}
REMOVED_ATTRS = {  # module.attribute gone in 3.12 to 3.14 (or deprecated for removal)
    "ast.Num", "ast.Str", "ast.Bytes", "ast.NameConstant", "ast.Ellipsis", "pkgutil.find_loader",
    "pkgutil.get_loader", "typing.ByteString", "urllib.request.URLopener", "urllib.request.FancyURLopener",
    "configparser.SafeConfigParser", "unittest.makeSuite", "unittest.findTestCases", "unittest.getTestCaseNames",
    "importlib.find_loader", "asyncio.get_child_watcher", "asyncio.set_child_watcher", "locale.getdefaultlocale",
    "locale.resetlocale", "datetime.datetime.utcnow", "datetime.datetime.utcfromtimestamp", "os.popen2",
}


def box_python_files():
    files = sorted(os.path.join(UBUNTU, "sfsetup", n) for n in os.listdir(os.path.join(UBUNTU, "sfsetup"))
                   if n.endswith(".py"))
    return files + [os.path.join(UBUNTU, "stick", "probe.py")]


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


class CompatTests(unittest.TestCase):
    """sfsetup and probe.py run on whatever python3 the box has (contract 10e: 3.13 or 3.14 on Ubuntu 26.04):
    parse with the running Python, keep the old grammar floor, and import nothing removed since 3.11."""

    def test_parse_with_running_python_and_grammar_floor(self):
        for path in box_python_files():
            with open(path, "r", encoding="ascii") as fh:     # also proves the files are ASCII
                srctext = fh.read()
            self.assertNotIn("\r", srctext, path)
            for bad in ("\u2014", "\u2013"):
                self.assertNotIn(bad, srctext, path)
            compile(srctext, path, "exec")                    # the running interpreter
            floor = (3, 8) if path.endswith("probe.py") else (3, 10)
            ast.parse(srctext, filename=path, feature_version=floor)

    def test_no_removed_modules_or_attributes(self):
        problems = []
        for path in box_python_files():
            with open(path, "r", encoding="ascii") as fh:
                tree = ast.parse(fh.read(), filename=path)
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name in REMOVED_MODULES or a.name.split(".")[0] in REMOVED_MODULES:
                            problems.append("%s imports %s" % (os.path.basename(path), a.name))
                        aliases[(a.asname or a.name).split(".")[0]] = a.name.split(".")[0] if not a.asname else a.name
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    if node.module in REMOVED_MODULES or node.module.split(".")[0] in REMOVED_MODULES:
                        problems.append("%s imports from %s" % (os.path.basename(path), node.module))
                    for a in node.names:
                        if "%s.%s" % (node.module, a.name) in REMOVED_ATTRS | REMOVED_MODULES:
                            problems.append("%s imports %s.%s" % (os.path.basename(path), node.module, a.name))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    name = dotted(node)
                    if not name:
                        continue
                    head, _, rest = name.partition(".")
                    full = aliases.get(head, head) + ("." + rest if rest else "")
                    if full in REMOVED_ATTRS:
                        problems.append("%s uses %s" % (os.path.basename(path), full))
        self.assertEqual(problems, [])

    def test_imports_cleanly_with_deprecations_as_errors(self):
        mods = ["sfsetup.%s" % n[:-3] for n in sorted(os.listdir(os.path.join(UBUNTU, "sfsetup")))
                if n.endswith(".py") and n != "__main__.py"]
        code = ("import importlib, importlib.util, sys\n"
                "for m in %r: importlib.import_module(m)\n"
                "s = importlib.util.spec_from_file_location('p', %r); p = importlib.util.module_from_spec(s); "
                "s.loader.exec_module(p)\nprint('ok', sys.version.split()[0])\n"
                % (mods, os.path.join(UBUNTU, "stick", "probe.py")))
        envs = dict(os.environ, PYTHONPATH=UBUNTU, PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([sys.executable, "-W", "error::DeprecationWarning", "-W", "error::PendingDeprecationWarning",
                              "-c", code], capture_output=True, text=True, env=envs, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertIn("ok", out.stdout)

    def test_user_facing_text_is_ascii_without_long_dashes(self):
        for rel in ("stick/START-HERE.txt", "stick/setup.sh", "stick/probe.sh"):
            with open(os.path.join(UBUNTU, *rel.split("/")), "rb") as fh:
                data = fh.read()
            data.decode("ascii")
            self.assertNotIn(b"\r", data, rel)
        with open(os.path.join(UBUNTU, "stick", "START-HERE.txt"), encoding="ascii") as fh:
            text = fh.read()
        for needle in ("80 GB", "25 GB", "40 GB", "Do not change", "Ask the server administrator or IT to run:", "PENDING",
                       "room 2011", "http://127.0.0.1:8699/?mode=live#/student", "/run/media/$USER/SPRINTFORGE",
                       "under /run/media/<user>/SPRINTFORGE on Ubuntu 26.04 (older releases:",
                       "/media/<user>/SPRINTFORGE)"):
            self.assertIn(needle, text)
        self.assertNotIn("bash /media/$USER/SPRINTFORGE", text)       # every typed command is the 26.04 path
        for gone in ("openbox", "Xorg", "copying the payload"):
            self.assertNotIn(gone, text)
        # the desktop automount first; the manual sudo mount only as the fallback for a team with sudo
        self.assertLess(text.index("/run/media/$USER/SPRINTFORGE/probe.sh"), text.index("sudo mount"))
        self.assertIn("only if the desktop does not mount it AND the team has sudo", text)
        with open(os.path.join(UBUNTU, "stick", "probe.sh"), encoding="ascii") as fh:
            probe_sh = fh.read()
        self.assertLess(probe_sh.index("/run/media/$USER/SPRINTFORGE"), probe_sh.index("sudo mount"))
        self.assertIn("findmnt -rn -o TARGET -S LABEL=SPRINTFORGE", probe_sh)     # the label first, then both folders
        self.assertLess(probe_sh.index('"/run/media/'), probe_sh.index('"/media/'))
        self.assertNotIn("bash /media/", probe_sh)
        self.assertLess(probe_sh.index("command -v sudo"), probe_sh.index("sudo mount"))
        self.assertNotIn("after mounting the stick at /mnt/usb", probe_sh)


# ------------------------------------------------------------------------------ preload, reports
class MiscTests(unittest.TestCase):
    def test_preload_model_and_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "app", "config")
            os.makedirs(cfg)
            with open(os.path.join(cfg, "models.json"), "w") as fh:
                json.dump({"schema": 1, "live_model": "llama3.2:latest", "ollama_url": "http://127.0.0.1:11434"}, fh)
            self.assertEqual(preload.live_model(os.path.join(tmp, "app")), "llama3.2:latest")
            with open(os.path.join(cfg, "models.box.json"), "w") as fh:
                json.dump({"live_model": "llama3.2:3b", "ollama_url": "http://127.0.0.1:11535"}, fh)
            self.assertEqual(preload.live_model(os.path.join(tmp, "app"), "box"), "llama3.2:3b")
            self.assertEqual(preload.live_model(os.path.join(tmp, "app"), "laptop8g"), "llama3.2:3b")
            self.assertEqual(preload.live_model(os.path.join(tmp, "app"), "laptop"), "llama3.2:latest")
            self.assertEqual(preload.live_model(os.path.join(tmp, "app")), "llama3.2:latest")   # unset = laptop
            with env(SF_OLLAMA_URL="http://127.0.0.1:11434"):
                self.assertEqual(preload.main(tmp, model="x"), 2)

    @linux_only
    def test_report_scrubs(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = Report(tmp, Paths(os.path.join(tmp, "sf")))
            rep.event("command", cmd="https://10.0.0.5:8443/prof?token=SECRET123 %s" % os.path.expanduser("~/x"))
            with open(os.path.join(rep.dir, "steps.jsonl")) as fh:
                line = fh.read()
            self.assertNotIn("SECRET123", line)
            self.assertIn("token=<hidden>", line)


if __name__ == "__main__":
    unittest.main()
