"""Unit tests for the manifest, split, rejoin and verify parts of deploy/ubuntu/build_usb.py (added 2026-10-13).

Run: py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_build_*.py"
Uses a tiny forced split size so a 250-byte file is split the way a 5 GB file would be.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import build_usb as bu  # noqa: E402

VERSION = "2026.10.17-1"
COMMITS = {"root": "uncommitted", "upstream": "uncommitted"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(root: Path, rel: str, data: bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


class ManifestSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.build = Path(self.tmp.name) / "build"
        self.image = self.build / "stick"
        self.big = bytes(range(250))
        write(self.image, "START-HERE.txt", b"read me\n")
        write(self.image, "setup/sfsetup/__init__.py", b"")
        write(self.image, "payload/models/kokoro/kokoro-v1.0.int8.onnx", self.big)
        write(self.image, "payload/models/kokoro/voices-v1.0.bin", b"voices")
        write(self.image, f"payload/app/sprintforge-{VERSION}.tar", b"tar bytes")
        write(self.image, "payload/wheels/gateway/requirements.txt", b"numpy==2.1.0\n")
        write(self.image, "payload/wheels/gateway/numpy-2.1.0-cp311-cp311-manylinux_2_28_x86_64.whl", b"wheel")
        write(self.image, "payload/avatars/prof_duke/coords.pkl", b"coords")
        write(self.image, "payload/avatars/prof_duke/full_imgs/00000000.png", b"png")
        write(self.image, "payload/clips/am_michael/0123456789abcdef0123/meta.json", b"{}")
        blob_a, blob_b = b"weights", b'{"config":1}'
        manifest = {"config": {"digest": "sha256:" + sha(blob_b)}, "layers": [{"digest": "sha256:" + sha(blob_a)}]}
        write(self.image, f"payload/ollama/models/blobs/sha256-{sha(blob_a)}", blob_a)
        write(self.image, f"payload/ollama/models/blobs/sha256-{sha(blob_b)}", blob_b)
        write(self.image, "payload/ollama/models/manifests/registry.ollama.ai/library/llama3.2/latest",
              json.dumps(manifest).encode())
        self.cache = bu.HashCache(self.build / "hash-cache.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_manifest(self):
        return bu.build_manifest(self.image, VERSION, COMMITS, split_at=100, part_size=40, cache=self.cache)

    def test_split_rejoin_round_trip(self):
        manifest, lines = self.run_manifest()
        onnx = next(i for i in manifest["items"] if i["id"] == "model-kokoro-onnx")
        entry = onnx["files"][0]
        self.assertEqual(entry["size"], 250)
        self.assertEqual(entry["sha256"], sha(self.big))
        self.assertEqual([p["size"] for p in entry["parts"]], [40, 40, 40, 40, 40, 40, 10])
        for p in entry["parts"]:
            self.assertEqual(sha((self.image / p["path"]).read_bytes()), p["sha256"])
        joined = Path(self.tmp.name) / "joined.onnx"
        whole = bu.rejoin([self.image / p["path"] for p in entry["parts"]], joined)
        self.assertEqual(whole, entry["sha256"])
        self.assertEqual(joined.read_bytes(), self.big)
        listed = {rel for _, rel in lines}
        self.assertNotIn(entry["path"], listed)  # the whole file never goes on the stick
        self.assertTrue(all(p["path"] in listed for p in entry["parts"]))
        small = next(i for i in manifest["items"] if i["id"] == "model-kokoro-voices")["files"][0]
        self.assertNotIn("parts", small)

    def test_manifest_shape_follows_contract_10c(self):
        manifest, lines = self.run_manifest()
        self.assertEqual(manifest["schema"], 1)
        self.assertEqual(manifest["app_version"], VERSION)
        self.assertEqual(manifest["commits"], COMMITS)
        ids = {i["id"]: i for i in manifest["items"]}
        self.assertEqual(ids["app"]["target"], f"app/{VERSION}")
        self.assertEqual(ids["wheels-gateway"]["network_fallback"], {"index_url": bu.PYPI_INDEX})
        self.assertEqual(ids["ollama-model-llama3.2-latest"]["network_fallback"], {"ollama_pull": "llama3.2:latest"})
        self.assertEqual(ids["ollama-model-llama3.2-latest"]["tier"], "floor")
        self.assertEqual(len(ids["ollama-model-llama3.2-latest"]["files"]), 3)
        self.assertEqual(ids["avatar-prof_duke"]["kind"], "avatar")
        self.assertEqual(ids["clips-am_michael"]["tier"], "floor")
        fb = ids["model-kokoro-voices"]["network_fallback"]
        self.assertEqual(fb["sha256"], sha(b"voices"))
        self.assertTrue(fb["url"].endswith("voices-v1.0.bin"))
        kinds = [i["kind"] for i in manifest["items"]]
        self.assertEqual(kinds, sorted(kinds, key=bu.KIND_ORDER.index))
        for item in manifest["items"]:
            for f in item["files"]:
                self.assertTrue(f["path"].isascii() and "\\" not in f["path"])
                self.assertEqual(f["size"], (self.image / f["path"]).stat().st_size)
        sums = (self.image / "setup" / "SHA256SUMS").read_bytes()
        self.assertNotIn(b"\r\n", sums)
        listed = {rel for _, rel in lines}
        self.assertIn("START-HERE.txt", listed)
        self.assertIn("setup/manifest.json", listed)
        self.assertIn("setup/sfsetup/__init__.py", listed)
        self.assertNotIn("setup/SHA256SUMS", listed)

    def test_manifest_passes_the_box_side_validator(self):
        try:
            from sfsetup import manifest as mf  # deploy/ubuntu/sfsetup, written by the setup stage
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"sfsetup not importable here: {exc}")
        manifest, _ = self.run_manifest()
        self.assertEqual(mf.validate(manifest), [])

    def test_unclassified_payload_file_stops_the_build(self):
        write(self.image, "payload/models/mystery.bin", b"?")
        with self.assertRaises(SystemExit):
            self.run_manifest()

    def test_orphan_ollama_blob_stops_the_build(self):
        write(self.image, "payload/ollama/models/blobs/sha256-" + "0" * 64, b"orphan")
        with self.assertRaises(SystemExit):
            self.run_manifest()

    def test_verify_tree_passes_then_catches_corruption(self):
        _, lines = self.run_manifest()
        stick = Path(self.tmp.name) / "stick-copy"
        for _, rel in lines + [("", "setup/SHA256SUMS")]:
            dst = stick / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.image / rel, dst)
        sums = (self.image / "setup" / "SHA256SUMS").read_bytes()
        checked, nbytes, problems = bu.verify_tree(stick, sums)
        self.assertEqual(problems, [])
        self.assertEqual(checked, len(lines))
        part = stick / "payload/models/kokoro/kokoro-v1.0.int8.onnx.part003"
        data = bytearray(part.read_bytes())
        data[0] ^= 0xFF
        part.write_bytes(bytes(data))
        _, _, problems = bu.verify_tree(stick, sums)
        self.assertIn("MISMATCH: payload/models/kokoro/kokoro-v1.0.int8.onnx.part003", problems)
        self.assertIn("MISMATCH after rejoin: payload/models/kokoro/kokoro-v1.0.int8.onnx", problems)
        os.remove(stick / "START-HERE.txt")
        _, _, problems = bu.verify_tree(stick, sums)
        self.assertIn("missing: START-HERE.txt", problems)

    def test_rerun_reuses_hashes_and_is_stable(self):
        first, _ = self.run_manifest()
        second, _ = self.run_manifest()
        strip = lambda m: [{k: v for k, v in i.items()} for i in m["items"]]  # noqa: E731
        self.assertEqual(strip(first), strip(second))


class PackAppTests(unittest.TestCase):
    def test_tar_is_flat_link_free_and_fixed(self):
        import tarfile
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            write(stage, "controller/gateway.py", b"x = 1\n")
            write(stage, "controller/sfctl.py", b"#!/usr/bin/env python3\n")
            write(stage, "deploy/ubuntu/bin/run.sh", b"echo hi\n")
            tar_path = Path(tmp) / "out" / f"sprintforge-{VERSION}.tar"
            self.assertEqual(bu.pack_app(stage, tar_path, mtime=1760659200), 3)
            first = sha(tar_path.read_bytes())
            bu.pack_app(stage, tar_path, mtime=1760659200)
            self.assertEqual(sha(tar_path.read_bytes()), first)  # same content, same bytes
            with tarfile.open(tar_path) as tar:
                members = {m.name: m for m in tar.getmembers()}
            self.assertEqual(sorted(members), ["controller/gateway.py", "controller/sfctl.py", "deploy/ubuntu/bin/run.sh"])
            self.assertEqual(members["controller/gateway.py"].mode, 0o644)
            self.assertEqual(members["controller/sfctl.py"].mode, 0o755)
            self.assertEqual(members["deploy/ubuntu/bin/run.sh"].mode, 0o755)
            self.assertTrue(all(m.uid == 0 and m.uname == "" and m.mtime == 1760659200 for m in members.values()))


class StickRootTests(unittest.TestCase):
    """The stick-root files build_usb.py ships from deploy/ubuntu/stick (contract 10f, 10g): the two double-click
    launchers "Launch this" and "Save logs to USB" sit at the root next to setup.sh, a missing or non-ELF launcher
    stops the stick step, the drive icon files ship, and the old launcher names on a stick move into _old/."""

    ROOT = [".VolumeIcon.ico", ".VolumeIcon.png", "Launch this", "Save logs to USB", "Update SprintForge", "START-HERE.txt", "SprintForge Guide.pdf", "autorun.inf",
            "probe.py", "probe.sh", "setup.sh"]
    COPIED = [".VolumeIcon.png", ".VolumeIcon.ico", "autorun.inf", "Launch this", "Save logs to USB", "Update SprintForge", "START-HERE.txt",
              "setup.sh"]
    ELF = b"\x7fELF" + b"\0" * 60

    def test_both_launchers_ship_at_the_stick_root(self):
        rels = {rel for _f, rel in bu.stick_root_sources()}
        self.assertEqual(bu.STICK_LAUNCHERS, ("Launch this", "Save logs to USB", "Update SprintForge"))
        self.assertEqual(bu.STICK_OBSOLETE, ("SprintForge-Setup", "SprintForge-Collect"))
        expected = [name for name in self.ROOT if name != "SprintForge Guide.pdf"]
        if (bu.STICK_SRC / "SprintForge Guide.pdf").is_file():
            expected.append("SprintForge Guide.pdf")  # optional locally generated guide
        self.assertEqual(sorted(r for r in rels if "/" not in r), sorted(expected))
        for rel in ("launcher/sprintforge-setup.c", "setup/sfsetup/diag.py", "setup/sfsetup/flow.py"):
            self.assertIn(rel, rels)
        self.assertFalse([r for r in rels if "_old" in r.split("/")], "retired binaries in launcher/_old never ship")
        self.assertFalse([r for r in rels if r.startswith("SprintForge-")], "the old names must not be built any more")
        with tempfile.TemporaryDirectory() as tmp:
            ctx = SimpleNamespace(target=Path(tmp) / "no-stick", target_name="X:")
            problems, notes = bu.stick_root_report(ctx)
        # names with spaces and the dotfiles pass every source check (sfsetup/ is another stage's tree)
        self.assertEqual([p for p in problems if not p.startswith("setup/sfsetup/")], [])
        self.assertTrue(any("Launch this" in n and "Save logs to USB" in n and ".VolumeIcon.png" in n
                            and "autorun.inf" in n for n in notes), notes)

    def test_the_built_launchers_are_linux_programs_with_the_new_wording(self):
        for name in bu.STICK_LAUNCHERS:
            self.assertEqual((bu.STICK_SRC / name).read_bytes()[:4], b"\x7fELF", name)
        launch = (bu.STICK_SRC / "Launch this").read_bytes()
        self.assertEqual((bu.STICK_SRC / "Update SprintForge").read_bytes(), launch)
        save = (bu.STICK_SRC / "Save logs to USB").read_bytes()
        self.assertIn(b"SprintForge is installed, tested and running.", launch)
        # council 2026-10-19: code 6 says SprintForge is installed and how to run it anyway; code 3 says how to resume
        self.assertIn(b"The self-test failed, but SprintForge is installed. To run it anyway: "
                      b"~/sprintforge/bin/sfctl start --kiosk", launch)
        self.assertNotIn(b"The self-test failed. Setup printed", launch)     # the old code 6 wording is gone
        self.assertIn(b"A restart is needed (the window says why). Restart the box from the desktop power menu, "
                      b"log in as the team, and run: ~/sprintforge/tools/sfsetup resume", launch)
        self.assertIn(b"Waiting on the box owner", launch)
        self.assertIn(b"--collect --from-launcher", save)
        self.assertNotIn(b"--collect", launch)

    def test_local_launcher_archives_never_ship(self):
        # Old binaries are local history, absent from a fresh checkout. Exercise
        # their exclusion with a fixture instead of requiring a developer archive.
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "stick"
            write(src, "Launch this", self.ELF)
            for name in bu.STICK_OBSOLETE:
                write(src, "launcher/_old/" + name, self.ELF)
            write(src, "launcher/_old/Launch this.20261019", self.ELF)
            with mock.patch.object(bu, "STICK_SRC", src), mock.patch.object(bu, "SFSETUP_SRC", Path(tmp) / "none"):
                self.assertEqual([rel for _file, rel in bu.stick_root_sources()], ["Launch this"])
            self.assertEqual(len(list((src / "launcher/_old").iterdir())), 3)

    def test_dotfiles_and_spaced_names_pass_the_image_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp)
            for rel in self.COPIED:
                write(image, rel, self.ELF if rel in bu.STICK_LAUNCHERS else b"x\n")
            self.assertEqual(bu.image_problems(image, self.COPIED), [])

    def test_a_missing_or_broken_launcher_stops_the_stick_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "stick"
            write(src, "START-HERE.txt", b"read me\n")
            write(src, "setup.sh", b"#!/bin/sh\n")
            write(src, "Launch this", self.ELF)
            write(src, "Save logs to USB", b"#!/bin/sh\necho not a program\n")
            write(src, "Update SprintForge", self.ELF)
            ctx = SimpleNamespace(target=Path(tmp) / "no-stick", target_name="X:")
            with mock.patch.object(bu, "STICK_SRC", src), mock.patch.object(bu, "SFSETUP_SRC", Path(tmp) / "none"):
                problems, _ = bu.stick_root_report(ctx)
                self.assertEqual(problems, ["Save logs to USB: not a Linux program (ELF); rebuild it from "
                                            "stick/launcher/sprintforge-setup.c"])
                os.remove(src / "Save logs to USB")
                problems, _ = bu.stick_root_report(ctx)
                self.assertEqual(len(problems), 1)
                self.assertTrue(problems[0].startswith("Save logs to USB: missing from deploy/ubuntu/stick"), problems)

    def fake_stick(self, tmp: Path) -> Path:
        """A stick folder that still has the old launcher names, an older _old/ entry and a reports/ tree."""
        stick = tmp / "stick"
        write(stick, "SprintForge-Setup", b"old setup program")
        write(stick, "SprintForge-Collect", b"old collect program")
        write(stick, "_old/SprintForge-Setup", b"set aside last time")
        write(stick, "reports/box-1/install.json", b'{"keep": true}')
        write(stick, "payload/app/x.tar", b"tar")
        return stick

    def test_old_launcher_names_move_into_old_and_nothing_is_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            stick = self.fake_stick(Path(tmp))
            count = lambda: len([p for p in stick.rglob("*") if p.is_file()])  # noqa: E731
            before = count()
            self.assertEqual(bu.obsolete_root_files(stick), ["SprintForge-Setup", "SprintForge-Collect"])
            moved = bu.retire_obsolete_root_files(stick)
            self.assertEqual(moved, [("SprintForge-Setup", "_old/SprintForge-Setup.1"),
                                     ("SprintForge-Collect", "_old/SprintForge-Collect")])
            self.assertFalse((stick / "SprintForge-Setup").exists() or (stick / "SprintForge-Collect").exists())
            self.assertEqual((stick / "_old" / "SprintForge-Setup").read_bytes(), b"set aside last time")
            self.assertEqual((stick / "_old" / "SprintForge-Setup.1").read_bytes(), b"old setup program")
            self.assertEqual((stick / "_old" / "SprintForge-Collect").read_bytes(), b"old collect program")
            self.assertEqual((stick / "reports" / "box-1" / "install.json").read_bytes(), b'{"keep": true}')
            self.assertEqual(count(), before)  # moved, not lost, not duplicated
            self.assertEqual(bu.retire_obsolete_root_files(stick), [])  # nothing left to move
            write(stick, "SprintForge-Setup", b"third")  # a later stick with the old name again: next free suffix
            self.assertEqual(bu.retire_obsolete_root_files(stick), [("SprintForge-Setup", "_old/SprintForge-Setup.2")])

    def test_a_stick_without_old_names_gets_no_old_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            stick = Path(tmp) / "stick"
            write(stick, "Launch this", self.ELF)
            self.assertEqual(bu.retire_obsolete_root_files(stick), [])
            self.assertFalse((stick / "_old").exists())

    def build_image(self, tmp: Path) -> tuple[Path, Path]:
        """A tiny source tree and build image for step_stick, with the same root names as the real stick."""
        src, image = tmp / "src", tmp / "build" / "stick"
        for rel in self.COPIED:
            data = self.ELF if rel in bu.STICK_LAUNCHERS else b"data of " + rel.encode() + b"\n"
            write(src, rel, data)
            write(image, rel, data)
        lines = "".join(f"{sha((image / r).read_bytes())}  {r}\n" for r in self.COPIED)
        write(image, "setup/SHA256SUMS", lines.encode())
        return src, image

    def run_stick_step(self, tmp: Path, dry: bool) -> tuple[int, str, Path, Path]:
        stick = self.fake_stick(tmp)
        src, image = self.build_image(tmp)
        ctx = SimpleNamespace(image=image, target=stick, target_name=str(stick), dry=dry, force=False)
        out = io.StringIO()
        with mock.patch.object(bu, "STICK_SRC", src), mock.patch.object(bu, "SFSETUP_SRC", tmp / "none"), \
                contextlib.redirect_stdout(out):
            code = bu.step_stick(ctx)
        return code, out.getvalue(), stick, image

    def test_stick_step_moves_old_names_then_copies_the_new_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, text, stick, image = self.run_stick_step(Path(tmp), dry=False)
            self.assertEqual(code, 0, text)
            self.assertIn("moved the obsolete SprintForge-Setup to _old/SprintForge-Setup.1 on the stick", text)
            self.assertIn("moved the obsolete SprintForge-Collect to _old/SprintForge-Collect on the stick", text)
            self.assertIn("not in this build (left in place): payload/app/x.tar", text)
            self.assertNotIn("left in place): _old/", text)  # _old/ and reports/ are never "older files"
            self.assertNotIn("left in place): reports/", text)
            for name in self.COPIED:
                self.assertEqual((stick / name).read_bytes(), (image / name).read_bytes(), name)
            self.assertFalse((stick / "SprintForge-Setup").exists())
            self.assertFalse((stick / "SprintForge-Collect").exists())
            self.assertEqual((stick / "_old" / "SprintForge-Setup.1").read_bytes(), b"old setup program")
            self.assertEqual((stick / "reports" / "box-1" / "install.json").read_bytes(), b'{"keep": true}')

    def test_stick_step_dry_run_reports_old_names_and_moves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, text, stick, _image = self.run_stick_step(Path(tmp), dry=True)
            self.assertEqual(code, 0, text)
            self.assertIn("obsolete on the stick (will be moved into _old/, never deleted): SprintForge-Setup", text)
            self.assertIn("obsolete on the stick (will be moved into _old/, never deleted): SprintForge-Collect", text)
            self.assertIn("stick root will hold 8 file(s): .VolumeIcon.ico, .VolumeIcon.png, Launch this, "
                          "START-HERE.txt, Save logs to USB, Update SprintForge, autorun.inf, setup.sh", text)
            self.assertEqual((stick / "SprintForge-Setup").read_bytes(), b"old setup program")
            self.assertFalse((stick / "Launch this").exists())


class ImageRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.image = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_fat32_and_box_rules(self):
        write(self.image, "setup.sh", b"#!/bin/bash\r\necho hi\r\n")
        write(self.image, "probe.py", b"print('ok')\n")
        write(self.image, "payload/app/controller/gateway.py", b"x = 1\n")
        write(self.image, "payload/models/A.bin", b"1")
        write(self.image, "payload/models/a.bin", b"2")
        rels = ["setup.sh", "probe.py", "payload/app/controller/gateway.py", "payload/models/A.bin",
                "payload/models/a.bin", "payload/models/caf" + chr(0xE9) + ".bin", "payload/models/missing.bin"]
        problems = "\n".join(bu.image_problems(self.image, rels))
        self.assertIn("setup.sh: CRLF", problems)
        self.assertNotIn("probe.py", problems)
        self.assertIn("payload/app/controller/gateway.py: only archives belong here", problems)
        self.assertTrue("case collision" in problems)
        self.assertIn("non-ASCII name", problems)
        self.assertIn("payload/models/missing.bin: missing from the image", problems)


if __name__ == "__main__":
    unittest.main()
