"""Tests for the wheels step of deploy/ubuntu/build_usb.py (added 2026-10-14, when Docker stopped being an option).

Run: py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_build_*.py"
Nothing here reaches the network: uv and pip are replaced by a fake subprocess.run that writes what the real
tools would (a hashed lock, sdists, wheels), so the orchestration, the lock split, the box requirements and the
artifact checks are exercised end to end.
"""
import io
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import build_usb as bu  # noqa: E402

LOCKS = {
    "backend": ("torch==2.9.1+cu128 \\\n    --hash=sha256:aa\n    # via -r backend.in\n"
                "antlr4-python3-runtime==4.9.3 \\\n    --hash=sha256:bb\n    # via omegaconf\n"
                "omegaconf==2.3.0 \\\n    --hash=sha256:cc\nnumpy==1.26.4 \\\n    --hash=sha256:dd\n"),
    "gateway": "onnxruntime==1.27.0 \\\n    --hash=sha256:ee\nnumpy==2.1.0 \\\n    --hash=sha256:ff\n",
    "tts": "torch==2.9.1+cu128 \\\n    --hash=sha256:aa\ntransformers==5.15.1 \\\n    --hash=sha256:11\n",
}
WHEEL_FOR = {
    "torch": "torch-2.9.1+cu128-cp311-cp311-manylinux_2_28_x86_64.whl",
    "omegaconf": "omegaconf-2.3.0-py3-none-any.whl",
    "numpy": "numpy-{v}-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
    "onnxruntime": "onnxruntime-1.27.0-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
    "transformers": "transformers-5.15.1-py3-none-any.whl",
}


def tiny_wheel(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pkg/__init__.py", "x = 1\n")


def arg(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


class FakeTools:
    """Stands in for uv and pip: writes their outputs the way the real tools do."""

    def __init__(self, uv: bool):
        self.calls: list[list[str]] = []
        self.uv = uv

    def __call__(self, cmd, *a, **kw):
        self.calls.append(list(cmd))
        if cmd[1:] == ["--version"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="uv 0.11.7 (fake)\n", stderr="")
        if cmd[1:3] == ["pip", "compile"]:
            venv = Path(cmd[3]).stem
            Path(arg(cmd, "-o")).write_text(LOCKS[venv], encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0)
        if cmd[1:4] == ["-m", "pip", "download"] and "--no-binary=:all:" in cmd:
            dest = Path(arg(cmd, "-d"))
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "antlr4-python3-runtime-4.9.3.tar.gz").write_bytes(b"sdist")
            return subprocess.CompletedProcess(cmd, 0)
        if cmd[1:4] == ["-m", "pip", "wheel"]:
            tiny_wheel(Path(arg(cmd, "-w")) / "antlr4_python3_runtime-4.9.3-py3-none-any.whl")
            return subprocess.CompletedProcess(cmd, 0)
        if cmd[1:4] == ["-m", "pip", "download"]:
            req, dest = Path(arg(cmd, "-r")), Path(arg(cmd, "-d"))
            if req.suffix == ".in":  # pip resolving the .in itself (no uv): pretend it resolved the locks' pins
                venv = req.stem
                text = LOCKS[venv]
                if "--find-links" in cmd and venv == "backend":
                    src = Path(arg(cmd, "--find-links")) / "antlr4_python3_runtime-4.9.3-py3-none-any.whl"
                    tiny_wheel(dest / src.name)
            else:
                text = req.read_text(encoding="utf-8")
            for line in bu.box_requirements(text).splitlines():
                name, _, version = line.partition("==")
                if name in WHEEL_FOR:
                    tiny_wheel(dest / WHEEL_FOR[name].format(v=version))
            return subprocess.CompletedProcess(cmd, 0)
        raise AssertionError(f"unexpected command {cmd}")


def make_ctx(build: Path, dry: bool = False):
    args = SimpleNamespace(dry_run=dry, build_dir=build, target=build / "no-stick", yes=True, force=False,
                           version="2026.10.17-1", cmd="wheels", split_bytes=None, stage_dir=build / "stage")
    return bu.Ctx(args)


class PlatformTests(unittest.TestCase):
    def test_platform_list_is_2_28_and_every_older_tag(self):
        plats = bu.PIP_PLATFORMS
        self.assertEqual(plats[0], "manylinux_2_28_x86_64")
        for tag in ("manylinux_2_27_x86_64", "manylinux_2_17_x86_64", "manylinux_2_5_x86_64",
                    "manylinux2014_x86_64", "manylinux2010_x86_64", "manylinux1_x86_64"):
            self.assertIn(tag, plats)
        newer = [p for p in plats if re.match(r"manylinux_2_(\d+)_", p) and int(re.match(r"manylinux_2_(\d+)_", p).group(1)) > 28]
        self.assertEqual(newer, [])
        self.assertFalse(any("linux_x86_64" == p for p in plats))  # never a plain, non-portable linux tag

    def test_why_every_tag_is_passed_pip_does_not_widen_2_28(self):
        try:
            from pip._internal.utils import compatibility_tags as ct
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"pip internals not importable: {exc}")
        if not hasattr(ct, "_get_custom_platforms"):
            self.skipTest("pip changed its internals")
        self.assertEqual(ct._get_custom_platforms("manylinux_2_28_x86_64"), ["manylinux_2_28_x86_64"])

    def test_compile_and_download_commands(self):
        cmd = bu.compile_cmd("uv", "backend", Path("b.in"), Path("b.txt"))
        self.assertEqual(arg(cmd, "--python-platform"), "x86_64-manylinux_2_28")
        self.assertEqual(arg(cmd, "--python-version"), "3.11")
        self.assertIn("--generate-hashes", cmd)
        self.assertIn("--no-header", cmd)
        self.assertEqual(arg(cmd, "--extra-index-url"), bu.CU128_INDEX)
        self.assertNotIn("--extra-index-url", bu.compile_cmd("uv", "gateway", Path("g.in"), Path("g.txt")))
        dl = bu.pip_download_cmd("tts", Path("t.txt"), Path("out"), from_lock=True)
        self.assertEqual(dl[1:4], ["-m", "pip", "download"])
        self.assertIn("--only-binary=:all:", dl)
        self.assertEqual(arg(dl, "--python-version"), "3.11")
        self.assertEqual(arg(dl, "--implementation"), "cp")
        self.assertEqual(dl.count("--platform"), len(bu.PIP_PLATFORMS))
        self.assertIn("--require-hashes", dl)
        self.assertIn("--no-deps", dl)
        resolve = bu.pip_download_cmd("gateway", Path("g.in"), Path("out"), from_lock=False, find_links=Path("fl"))
        self.assertNotIn("--no-deps", resolve)
        self.assertEqual(arg(resolve, "--find-links"), "fl")


class LockAndWheelRuleTests(unittest.TestCase):
    def test_split_lock_moves_the_sdist_package_with_its_hashes(self):
        binary, sdist = bu.split_lock(LOCKS["backend"])
        self.assertIn("antlr4-python3-runtime==4.9.3", sdist)
        self.assertIn("--hash=sha256:bb", sdist)
        self.assertNotIn("antlr4", binary)
        self.assertIn("torch==2.9.1+cu128", binary)
        self.assertIn("--hash=sha256:dd", binary)
        self.assertEqual(bu.split_lock(LOCKS["gateway"])[1], "")

    def test_wheel_problems(self):
        good = ["torch-2.9.1+cu128-cp311-cp311-manylinux_2_28_x86_64.whl",
                "numpy-1.26.4-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
                "cryptography-46.0.0-cp39-abi3-manylinux_2_28_x86_64.whl",
                "six-1.17.0-py2.py3-none-any.whl"]
        self.assertEqual(bu.wheel_problems(good), [])
        bad = {"numpy-1.26.4-cp311-cp311-win_amd64.whl": "platform",
               "numpy-1.26.4-cp312-cp312-manylinux_2_17_x86_64.whl": "python tag",
               "x-1.0-cp311-cp311-manylinux_2_34_x86_64.whl": "platform",
               "y-1.0-cp311-cp311-manylinux_2_28_aarch64.whl": "platform"}
        for name, what in bad.items():
            problems = "\n".join(bu.wheel_problems([name]))
            self.assertIn(what, problems, name)

    def test_pins_strays_and_missing(self):
        names = ["torch-2.9.1+cu128-cp311-cp311-manylinux_2_28_x86_64.whl", "omegaconf-2.3.0-py3-none-any.whl",
                 "numpy-1.25.0-cp311-cp311-manylinux_2_17_x86_64.whl"]
        pins = "torch==2.9.1+cu128\nomegaconf==2.3.0\nnumpy==1.26.4\n"
        self.assertEqual(bu.stray_wheels(pins, names), ["numpy-1.25.0-cp311-cp311-manylinux_2_17_x86_64.whl"])
        self.assertEqual(bu.missing_wheels(pins, names), ["numpy==1.26.4"])
        self.assertEqual(bu.pins_from_wheels(names[:2]), "omegaconf==2.3.0\ntorch==2.9.1+cu128\n")


class StepWheelsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.build = Path(self.tmp.name) / "build"
        self.saved = (bu.subprocess.run, bu.find_uv)
        # The fake tools below only know the antlr4 sdist; the real list grew (sox, 2026-10-14).
        self.saved_sdists = (dict(bu.SDIST_BUILD), set(bu.SDIST_NAMES))
        bu.SDIST_BUILD.clear()
        bu.SDIST_BUILD["antlr4-python3-runtime"] = "4.9.3"
        bu.SDIST_NAMES.clear()
        bu.SDIST_NAMES.update(bu.norm_name(n) for n in bu.SDIST_BUILD)

    def tearDown(self):
        bu.subprocess.run, bu.find_uv = self.saved
        bu.SDIST_BUILD.clear()
        bu.SDIST_BUILD.update(self.saved_sdists[0])
        bu.SDIST_NAMES.clear()
        bu.SDIST_NAMES.update(self.saved_sdists[1])
        self.tmp.cleanup()

    def run_step(self, uv: bool, dry: bool = False):
        fake = FakeTools(uv)
        bu.subprocess.run = fake
        bu.find_uv = (lambda: "uv") if uv else (lambda: None)
        out = io.StringIO()
        with redirect_stdout(out):
            code = bu.step_wheels(make_ctx(self.build, dry=dry))
        return code, out.getvalue(), fake

    def wheelhouse(self, venv: str) -> Path:
        return self.build / "stick" / "payload" / "wheels" / venv

    def test_uv_lock_route_end_to_end(self):
        stale = self.wheelhouse("backend") / "numpy-1.25.0-cp311-cp311-manylinux_2_17_x86_64.whl"
        tiny_wheel(stale)
        code, out, fake = self.run_step(uv=True)
        self.assertEqual(code, 0, out)
        backend = self.wheelhouse("backend")
        self.assertEqual((backend / "requirements.txt").read_text(encoding="utf-8"),
                         "torch==2.9.1+cu128\nantlr4-python3-runtime==4.9.3\nomegaconf==2.3.0\nnumpy==1.26.4\n")
        self.assertTrue((backend / "antlr4_python3_runtime-4.9.3-py3-none-any.whl").is_file())
        self.assertFalse(stale.exists())
        self.assertTrue((self.build / "old-wheels" / "backend" / stale.name).is_file())  # moved aside, not deleted
        self.assertNotIn(b"\r", (backend / "requirements.txt").read_bytes())
        self.assertIn("antlr4", (self.build / "locks" / "backend.sdist.txt").read_text(encoding="utf-8"))
        self.assertNotIn("antlr4", (self.build / "locks" / "backend.binary.txt").read_text(encoding="utf-8"))
        downloads = [c for c in fake.calls if c[1:4] == ["-m", "pip", "download"] and "--only-binary=:all:" in c]
        self.assertEqual(len(downloads), 3)
        self.assertTrue(all("--require-hashes" in c and "--no-deps" in c for c in downloads))
        self.assertFalse(any("docker" in c[0].lower() or "wsl" in c[0].lower() for c in fake.calls))
        for venv in ("gateway", "tts"):
            self.assertTrue((self.wheelhouse(venv) / "requirements.txt").is_file(), venv)
        self.assertEqual(sum(1 for c in fake.calls if c[1:4] == ["-m", "pip", "wheel"]), 1)  # only backend needs it

    def test_pip_resolve_route_without_uv(self):
        old = self.wheelhouse("gateway") / "onnxruntime-1.20.0-cp311-cp311-manylinux_2_28_x86_64.whl"
        tiny_wheel(old)
        code, out, fake = self.run_step(uv=False)
        self.assertEqual(code, 0, out)
        self.assertIn("uv is not on PATH", out)
        self.assertFalse(old.exists())
        pins = (self.wheelhouse("backend") / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("antlr4_python3_runtime==4.9.3", pins)
        self.assertIn("torch==2.9.1+cu128", pins)
        resolves = [c for c in fake.calls if c[1:4] == ["-m", "pip", "download"] and "--only-binary=:all:" in c]
        self.assertTrue(all(c[c.index("-r") + 1].endswith(".in") and "--find-links" in c for c in resolves))

    def test_a_wheel_for_the_wrong_platform_fails_the_step(self):
        tiny_wheel(self.wheelhouse("tts") / "transformers-5.15.1-cp311-cp311-win_amd64.whl")
        code, out, _ = self.run_step(uv=True)
        self.assertEqual(code, 1)
        self.assertIn("win_amd64", out)

    def test_dry_run_prints_every_command_and_runs_none(self):
        code, out, fake = self.run_step(uv=True, dry=True)
        self.assertEqual(code, 0, out)
        self.assertEqual([c for c in fake.calls if c[1:] != ["--version"]], [])
        self.assertFalse(self.build.exists())
        for venv in bu.VENVS:
            self.assertIn(f"[{venv}] lock", out)
            self.assertIn(f"[{venv}] download", out)
        self.assertIn("--platform manylinux_2_28_x86_64", out)


if __name__ == "__main__":
    unittest.main()
