"""Code-update safety tests use small fake USB folders; no physical drives or model downloads."""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import team_update as u
import build_dist


def write(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


def baseline(root):
    write(root, "setup.sh", "#!/bin/sh\nexit 0\n")
    wheel = write(root, "payload/wheels/gateway/example.whl", b"existing verified wheel")
    lock = write(root, "payload/wheels/gateway/requirements.txt", "example==1.0\n")
    app = write(root, "payload/app/sprintforge-2026.10.19-1.tar", b"old-app")
    m = {"schema": 1, "app_version": "2026.10.19-1", "items": [
        {"id": "wheels", "kind": "wheelhouse", "tier": "floor", "target": "venvs/gateway",
         "files": [{"path": wheel.relative_to(root).as_posix(), "size": wheel.stat().st_size,
                    "sha256": u.digest(wheel)},
                   {"path": lock.relative_to(root).as_posix(), "size": lock.stat().st_size,
                    "sha256": u.digest(lock)}], "network_fallback": None},
        {"id": "app", "kind": "app", "tier": "floor", "target": "app",
         "files": [{"path": app.relative_to(root).as_posix(), "size": app.stat().st_size,
                    "sha256": u.digest(app)}], "network_fallback": None}]}
    u.write_json(root / u.MANIFEST, m)
    sums = {p.relative_to(root).as_posix(): u.digest(p) for p in root.rglob("*") if p.is_file()}
    write(root, u.SUMS, u.checksums_bytes(sums))
    write(root, "reports/test/feedback.json", '{"text":"keep original"}')
    return m, sums


def package(stick, path):
    m, sums = u.verify(stick)
    version = "2026.10.20-1"
    overlay = path / "overlay"
    write(overlay, "setup.sh", "#!/bin/sh\n# new setup\nexit 0\n")
    rel = f"payload/app/sprintforge-{version}.tar"
    app = write(overlay, rel, b"new-app")
    new = copy.deepcopy(m)
    new["app_version"] = version
    old = new["items"][-1]["files"][0]["path"]
    new["items"][-1]["files"] = [{"path": rel, "size": app.stat().st_size, "sha256": u.digest(app)}]
    u.write_json(overlay / u.MANIFEST, new)
    changed = {p.relative_to(overlay).as_posix(): u.digest(p) for p in overlay.rglob("*") if p.is_file()}
    sums.pop(old)
    sums.update(changed)
    write(overlay, u.SUMS, u.checksums_bytes(sums))
    changed[u.SUMS] = u.digest(overlay / u.SUMS)
    rec = {"schema": 1, "version": version, "files": changed,
           "baseline_manifest_sha256": u.digest(stick / u.MANIFEST),
           "baseline_sums_sha256": u.digest(stick / u.SUMS)}
    u.write_json(path / "update.json", rec)
    return rec


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="team-update-")
        self.root = Path(self.tmp.name)
        self.stick = self.root / "USB with spaces"
        self.stick.mkdir()
        baseline(self.stick)
        self.package = self.root / "release"
        package(self.stick, self.package)

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_integrity_then_tamper(self):
        self.assertEqual(u.verify(self.stick)[0]["app_version"], "2026.10.19-1")
        write(self.stick, "payload/wheels/gateway/example.whl", b"tampered")
        with self.assertRaisesRegex(u.Refused, "SHA256 mismatch"):
            u.verify(self.stick)

    def test_apply_preserves_payload_reports_and_old_app(self):
        before = u.digest(self.stick / "payload/wheels/gateway/example.whl")
        result = u.apply(self.stick, self.package)
        self.assertTrue(result["readback_verified"])
        self.assertFalse(result["box_install_verified"])
        self.assertEqual(u.digest(self.stick / "payload/wheels/gateway/example.whl"), before)
        self.assertEqual((self.stick / "reports/test/feedback.json").read_text(), '{"text":"keep original"}')
        self.assertTrue((self.stick / "payload/app/sprintforge-2026.10.19-1.tar").is_file())
        self.assertTrue((self.stick / result["previous_release"] / "before" / u.MANIFEST).is_file())
        self.assertFalse((self.stick / u.JOURNAL).exists())

    def test_interruption_after_first_write_restores_exact_baseline(self):
        old_manifest = u.digest(self.stick / u.MANIFEST)
        old_sums = u.digest(self.stick / u.SUMS)
        original = u.copy_checked
        changed = []
        def fail(src, dst, sha):
            if src.is_relative_to(self.package):
                original(src, dst, sha)
                changed.append(dst)
                raise OSError("simulated USB disconnect")
            return original(src, dst, sha)
        with mock.patch.object(u, "copy_checked", side_effect=fail), self.assertRaises(OSError):
            u.apply(self.stick, self.package)
        self.assertTrue(changed)
        with self.assertRaisesRegex(u.Refused, "recover"):
            u.verify(self.stick)
        result = u.recover(self.stick)
        self.assertEqual(result["restored_version"], "2026.10.19-1")
        self.assertEqual(u.digest(self.stick / u.MANIFEST), old_manifest)
        self.assertEqual(u.digest(self.stick / u.SUMS), old_sums)
        self.assertTrue(list((self.stick / result["preserved_at"] / "recovered-files").rglob("setup.sh")))
        self.assertFalse((self.stick / u.JOURNAL).exists())

    def test_failed_final_readback_recovery_preserves_external_change(self):
        original = u.verify
        def failure(stick, allow_pending=False):
            if allow_pending:
                write(stick, "setup.sh", "# external change\n")
                raise u.Refused("readback injected failure")
            return original(stick)
        with mock.patch.object(u, "verify", side_effect=failure), self.assertRaises(u.Refused):
            u.apply(self.stick, self.package)
        result = u.recover(self.stick)
        kept = list((self.stick / result["preserved_at"] / "recovered-files").rglob("setup.sh"))
        self.assertEqual(kept[0].read_text(), "# external change\n")
        self.assertEqual((self.stick / "setup.sh").read_text(), "#!/bin/sh\nexit 0\n")

    def test_package_tampering_refused_before_usb_change(self):
        before = u.digest(self.stick / u.SUMS)
        write(self.package / "overlay", "setup.sh", "bad")
        with self.assertRaisesRegex(u.Refused, "hash mismatch"):
            u.apply(self.stick, self.package)
        self.assertEqual(before, u.digest(self.stick / u.SUMS))
        self.assertFalse((self.stick / u.JOURNAL).exists())

    def test_wrong_baseline_refused(self):
        rec = u.read_json(self.package / "update.json")
        rec["baseline_manifest_sha256"] = "0" * 64
        u.write_json(self.package / "update.json", rec)
        with self.assertRaisesRegex(u.Refused, "different USB baseline"):
            u.apply(self.stick, self.package)

    def test_unsafe_checksum_paths(self):
        for rel in ("../outside", "C:/outside", "setup/../../x", "x\\y", "x:y", "/etc/passwd",
                    "CON.txt", "a./b", "a//b", "reports/private.txt"):
            with self.subTest(rel=rel):
                write(self.stick, u.SUMS, "0" * 64 + "  " + rel + "\n")
                with self.assertRaises(u.Refused):
                    u.verify(self.stick)

    def test_duplicate_case_checksum_paths(self):
        write(self.stick, u.SUMS, "0" * 64 + "  setup.sh\n" + "1" * 64 + "  SETUP.sh\n")
        with self.assertRaisesRegex(u.Refused, "duplicate"):
            u.verify(self.stick)

    def test_unchecksummed_setup_code_refused(self):
        write(self.stick, "setup/sfsetup/unexpected.py", "print('unexpected')\n")
        with self.assertRaisesRegex(u.Refused, "unchecksummed active"):
            u.verify(self.stick)

    def test_missing_payload_checksum_refused_before_apply(self):
        overlay = self.package / "overlay"
        sums = u.parse_sums(overlay / u.SUMS)
        sums.pop("payload/wheels/gateway/example.whl")
        write(overlay, u.SUMS, u.checksums_bytes(sums))
        record = u.read_json(self.package / "update.json")
        record["files"][u.SUMS] = u.digest(overlay / u.SUMS)
        u.write_json(self.package / "update.json", record)
        with self.assertRaisesRegex(u.Refused, "retain every"):
            u.apply(self.stick, self.package)
        self.assertFalse((self.stick / u.JOURNAL).exists())

    def test_wrong_drive_gets_no_lock_or_writes(self):
        wrong = self.root / "wrong-drive"
        wrong.mkdir()
        with self.assertRaises(u.Refused):
            u.apply(wrong, self.package)
        self.assertEqual(list(wrong.iterdir()), [])

    def test_package_parent_of_stick_refused_before_lock(self):
        with self.assertRaisesRegex(u.Refused, "outside"):
            u.apply(self.stick, self.root)
        self.assertFalse((self.stick / u.LOCK).exists())

    def test_concurrent_writer_refused(self):
        with u.usb_lock(self.stick):
            with self.assertRaisesRegex(u.Refused, "another USB"):
                u.apply(self.stick, self.package)

    def test_symlink_refused(self):
        try:
            os.symlink(self.stick, self.root / "linked", target_is_directory=True)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        with self.assertRaisesRegex(u.Refused, "symlink"):
            u.verify(self.root / "linked")

    def test_compatibility_rejects_dependency_change(self):
        source = self.root / "source"
        for rel in u.COMPAT:
            write(source, rel, "unchanged\n")
        m, sums = u.verify(self.stick)
        m["team_update"] = {"compatibility": u.compatibility(source)}
        self.assertEqual(u.check_compatibility(source, m, sums), u.compatibility(source))
        write(source, u.COMPAT[0], "new-package==1\n")
        with self.assertRaisesRegex(u.Refused, "compatibility"):
            u.check_compatibility(source, m, sums)

    def test_clean_committed_source_and_pinned_revision(self):
        repo = self.root / "git source"
        repo.mkdir()
        def git(*args):
            return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
        git("init")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.test")
        write(repo, "code.py", "x=1\n")
        git("add", ".")
        git("commit", "-m", "fixture")
        head = u.source_revision(repo)
        self.assertEqual(u.source_revision(repo, head), head)
        write(repo, "code.py", "x=2\n")
        with self.assertRaisesRegex(u.Refused, "clean"):
            u.source_revision(repo)

    def test_no_legacy_baseline_invention(self):
        source = self.root / "source"
        for rel in u.COMPAT:
            write(source, rel, "fixed\n")
        u.write_json(source / "deploy/ubuntu/team-baselines.json", {"baselines": []})
        with self.assertRaisesRegex(u.Refused, "unknown"):
            u.check_compatibility(source, *u.verify(self.stick))

    def test_baseline_assets_copy_only_demo_not_compiled_js(self):
        dist = self.root / "baseline-dist"
        write(dist, "demo/manifest.json", json.dumps({"notes": ["No session records were captured (--no-sessions)."]}))
        # An old image may contain unrelated private/user banks despite its note.
        write(dist, "demo/fixtures/bank/sample-sad--systems-final.json", '{"private":"do not copy"}')
        write(dist, "demo/fixtures/materials/private.json", '{"private":"do not copy"}')
        write(dist, "demo/fixtures/setup.json", '{"private":"do not copy"}')
        write(dist, "assets/old-compiled.js", "old frontend")
        web = self.root / "web"
        (web / "public").mkdir(parents=True)
        build_dist.reuse_synthetic_assets(dist, web)
        self.assertTrue((web / "public/demo/fixtures/setup.json").is_file())
        self.assertFalse((web / "public/assets").exists())
        self.assertFalse((web / "public/demo/fixtures/materials").exists())
        self.assertEqual(sorted(p.stem for p in (web / "public/demo/fixtures/bank").iterdir()),
                         ["sample-interview", "sample-oral-exam"])
        for path in (web / "public/demo").rglob("*.json"):
            self.assertNotIn("do not copy", path.read_text(encoding="utf-8"))
            self.assertNotIn("systems-final", path.read_text(encoding="utf-8"))
        sessions = u.read_json(web / "public/demo/fixtures/sessions.json")
        self.assertEqual(sessions, {"sessions": []})
        # A release produced by this builder must be usable for the next update.
        again = self.root / "next-web"
        build_dist.reuse_synthetic_assets(web / "public", again)
        self.assertEqual(u.read_json(again / "public/demo/fixtures/courses.json"),
                         u.read_json(web / "public/demo/fixtures/courses.json"))

    def test_reused_speech_requires_exact_new_text_and_voice(self):
        dist = self.root / "baseline-dist"
        write(dist, "demo/manifest.json", '{"synthetic_schema":1}')
        seed = self.root / "seed"
        build_dist.reuse_synthetic_assets(dist, seed)
        demo = seed / "public/demo"
        manifest = u.read_json(demo / "manifest.json")
        voice = manifest["avatar_voice"]["duke-dog-pixel"]
        manifest["audio"][voice] = {
            "q1": {"url": f"/demo/audio/{voice}/q1.wav", "seconds": 1},
            "q2": {"url": f"/demo/audio/{voice}/q2.wav", "seconds": 1}}
        write(demo, f"audio/{voice}/q1.wav", b"matching synthetic clip")
        write(demo, f"audio/{voice}/q2.wav", b"private text must not travel")
        script = u.read_json(demo / "fixtures/demo-script.json")
        script["lines"]["q2"]["text"] = "Different source text"
        u.write_json(demo / "fixtures/demo-script.json", script)
        u.write_json(demo / "manifest.json", manifest)
        target = self.root / "rebuilt"
        build_dist.reuse_synthetic_assets(seed / "public", target)
        new = u.read_json(target / "public/demo/manifest.json")
        self.assertEqual(set(new["audio"][voice]), {"q1"})
        self.assertFalse((target / f"public/demo/audio/{voice}/q2.wav").exists())
        manifest["voices"][voice]["speed"] = 1.3
        u.write_json(demo / "manifest.json", manifest)
        target2 = self.root / "changed-voice"
        build_dist.reuse_synthetic_assets(seed / "public", target2)
        self.assertEqual(u.read_json(target2 / "public/demo/manifest.json")["audio"][voice], {})

    def test_pending_journal_blocks_direct_python_installer_before_imports(self):
        fake_stick = self.root / "pending-stick"
        write(fake_stick, u.JOURNAL, "{}")
        entry = write(fake_stick, "setup/sfsetup/__main__.py",
                      (u.HERE / "sfsetup/__main__.py").read_bytes())
        result = subprocess.run([sys.executable, str(entry)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("USB update is incomplete", result.stdout)
        self.assertNotIn("ModuleNotFoundError", result.stderr)

    @unittest.skipIf(os.name == "nt", "requires POSIX bash")
    def test_pending_journal_blocks_shell_launcher_before_any_python(self):
        fake_stick = self.root / "pending-stick"
        write(fake_stick, u.JOURNAL, "{}")
        entry = write(fake_stick, "setup.sh", (u.HERE / "stick/setup.sh").read_bytes())
        result = subprocess.run(["bash", str(entry)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("USB update is incomplete", result.stdout)

    def test_real_session_baseline_marker_refused(self):
        dist = self.root / "unsafe-dist"
        write(dist, "demo/manifest.json", '{"notes":[]}')
        with self.assertRaisesRegex(ValueError, "real session"):
            build_dist.reuse_synthetic_assets(dist, self.root / "web")

    def test_baseline_tar_path_escape_refused(self):
        app = self.stick / "payload/app/sprintforge-2026.10.19-1.tar"
        with tarfile.open(app, "w") as tar:
            item = tarfile.TarInfo("../outside")
            item.size = 1
            tar.addfile(item, io.BytesIO(b"x"))
        m = u.read_json(self.stick / u.MANIFEST)
        m["items"][-1]["files"][0].update(size=app.stat().st_size, sha256=u.digest(app))
        with self.assertRaises(u.Refused):
            u.extract_baseline(self.stick, m, self.root / "extract")


if __name__ == "__main__":
    unittest.main()
