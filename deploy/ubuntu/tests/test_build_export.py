"""Allowlist export tests for deploy/ubuntu/build_usb.py on the real dev tree (added 2026-10-13).

Run: py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_build_*.py"
Set SF_EXPORT_TEST_DIR to keep the staged copy (it is scrubbed and the counts are printed); otherwise
a temporary folder is used and removed. Scrub findings are reported, not asserted: other stages are
still cleaning the kept references.
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import build_usb as bu  # noqa: E402
import scrub  # noqa: E402

NEVER = [  # (description, predicate on a dev-root-relative path)
    ("Windows launcher", lambda r: r.lower().endswith(".ps1") or ".ps1." in r.lower()),
    ("config_poc.yaml", lambda r: r.endswith("config_poc.yaml")),
    ("runtime state", lambda r: r.startswith(("runtime/", "sessions/", "assets/", "archive/", "model-download/"))),
    ("mini deploy", lambda r: r.startswith("deploy/mini/")),
    ("private config", lambda r: r in {"config/avatar-selection.json", "config/avatar-candidates.json",
                                       "config/instance.json", "config/sources.json", "config/retrieval-laptop.json"}),
    ("demo fixtures", lambda r: r.startswith("upstream/web/public/demo/")),
    ("Pat or custom avatar", lambda r: "/pat_" in r or r.startswith("pat_") or "jaxon" in r.lower()),
    ("backend data or weights", lambda r: r.startswith(("upstream/data/", "upstream/models/", "models/"))),
    ("caches", lambda r: "__pycache__" in r or r.endswith(".pyc") or ".egg-info/" in r),
    ("mini push and note search", lambda r: r in {"controller/push_corpus_to_mini.py", "controller/retrieval_agent.py"}),
    ("tests", lambda r: r.startswith("controller/test_")),
]


class GlobTests(unittest.TestCase):
    def test_glob_semantics(self):
        g = bu.glob_to_regex
        self.assertTrue(g("controller/*.py").match("controller/gateway.py"))
        self.assertFalse(g("controller/*.py").match("controller/sub/x.py"))
        self.assertTrue(g("upstream/src/**").match("upstream/src/avatars/wav2lip/models/conv.py"))
        self.assertTrue(g("**/*.ps1").match("Start.ps1"))
        self.assertTrue(g("**/*.ps1").match("controller/Start-SprintForge-Demo.ps1"))
        self.assertTrue(g("**/pat_*/**").match("upstream/data/avatars/pat_avatar_live/coords.pkl"))
        self.assertFalse(g("models/**").match("upstream/src/avatars/wav2lip/models/conv.py"))

    def test_deny_list_wins_over_includes(self):
        for rel in ("controller/Start-PatAvatar.ps1", "upstream/config/config_poc.yaml", "config/sources.json",
                    "upstream/web/public/demo/manifest.json", "upstream/data/avatars/x/coords.pkl",
                    "config/avatars/pat_face.png", "upstream/src/avatars/wav2lip/x.egg-info/PKG-INFO",
                    "deploy/ubuntu/build/stick/x", "a/.ollama/id_ed25519"):
            self.assertTrue(bu.denied(rel), rel)
        for rel in ("controller/gateway.py", "upstream/src/avatars/wav2lip/models/conv.py", "config/avatars.json"):
            self.assertFalse(bu.denied(rel), rel)


class RealTreeExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.report = bu.select_export()

    def test_selection_has_the_runtime_and_none_of_the_private_files(self):
        must = ["controller/gateway.py", "controller/interview.py", "controller/catalog.py", "config/avatars.json",
                "config/courses.json", "upstream/src/server/app.py", "upstream/src/avatars/wav2lip/models/wav2lip.py",
                "upstream/LICENSE", "deploy/ubuntu/CONTRACT.md"]
        for rel in must:
            self.assertIn(rel, self.files)
        for rel in self.files:
            for what, bad in NEVER:
                self.assertFalse(bad(rel), f"{rel} is a {what}")
            self.assertTrue(rel.isascii(), rel)
        self.assertFalse(any(r.startswith("upstream/src/avatars/talkinggaussian/") for r in self.files))

    def test_stage_and_scrub_the_real_export(self):
        keep = os.environ.get("SF_EXPORT_TEST_DIR")
        root = Path(keep) if keep else Path(tempfile.mkdtemp(prefix="sf-export-"))
        stage = scrub.longpath(root / "stage")  # deep upstream paths pass MAX_PATH under long folders
        try:
            if stage.exists():
                shutil.rmtree(stage)
            for rel in self.files:
                dst = stage / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(bu.DEV_ROOT / rel, dst)
            staged = sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())
            self.assertEqual(staged, self.files)
            findings = scrub.scan_paths([stage], scrub.load_exceptions(bu.SCRUB_EXCEPTIONS))
            per_file = {}
            for f in findings:
                per_file[f.path] = per_file.get(f.path, 0) + 1
            out = io.StringIO()
            with redirect_stdout(out):
                print(f"\nexport-test: {len(staged)} files staged in {bu.show(stage)}")
                print(f"export-test: scrub {len(findings)} finding(s) in {len(per_file)} file(s) {scrub.summarize(findings)}")
                for path, n in sorted(per_file.items()):
                    print(f"  {n:4d}  {path}")
                for f in findings:
                    print(f"  finding  {f.path}:{f.where}: {f.term}")
            sys.__stdout__.write(out.getvalue())
        finally:
            if not keep:
                shutil.rmtree(root, ignore_errors=True)


class DryRunTests(unittest.TestCase):
    def test_all_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp) / "build"
            target = Path(tmp) / "not-a-stick"
            out = io.StringIO()
            with redirect_stdout(out):
                code = bu.main(["all", "--dry-run", "--build-dir", str(build), "--target", str(target)])
            self.assertEqual(code, 0, out.getvalue())
            self.assertFalse(build.exists())
            self.assertFalse(target.exists())
            text = out.getvalue()
            self.assertIn("dry run complete", text)
            for step in bu.CHAIN:  # every step printed its plan, in order
                self.assertIn(f"[{step}]", text)
            positions = [text.index(f"[{step}]") for step in bu.CHAIN]
            self.assertEqual(positions, sorted(positions))
            self.assertNotIn("docker", text.lower())
            self.assertIn("floor + upgrades", text)  # the size plan against the 40 GB budget

    def test_cli_all_dry_run_end_to_end_touches_nothing(self):
        """The real entry point with its real default target (D:\\): exit 0, no build folder, no stick writes,
        and the dev tree's own deploy/ubuntu/build is not created either."""
        import subprocess
        dev_build = bu.DEFAULT_BUILD
        existed = dev_build.exists()
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp) / "build"
            proc = subprocess.run([sys.executable, "-B", str(HERE / "build_usb.py"), "all", "--dry-run", "--build-dir",
                                   str(build)], capture_output=True, text=True, timeout=900)
            self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
            self.assertFalse(build.exists())
        self.assertEqual(dev_build.exists(), existed)
        self.assertIn("dry run complete: nothing was written and the stick was not touched", proc.stdout)
        sys.__stdout__.write(f"\ncli-dry-run: exit {proc.returncode}, {len(proc.stdout.splitlines())} plan lines\n")


if __name__ == "__main__":
    unittest.main()
