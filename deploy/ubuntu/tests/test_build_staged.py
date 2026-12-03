"""Tests for the staged-download, tools, Ollama re-pack and wheels-runner parts of deploy/ubuntu/build_usb.py
(added 2026-10-14, after Pat approved the downloads and they landed in the staging tree).

Run: py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_build_*.py"
Everything here builds its own tiny fake staging tree. Two tests read the real one (SF_STAGE_DIR or
<dev root>/../sf-stage) and skip when it is absent; set SF_VERIFY_STAGED=1 to also re-hash every staged
file that goes on the stick against its recorded hash (about 7 GB of reading).
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import build_usb as bu  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def write(root: Path, rel: str, data: bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def hf_fetch(stage: Path, folder: str, files: dict, revision: str = "a" * 40, lfs: tuple = ()) -> None:
    """Writes files the way huggingface_hub local_dir downloads leave them, metadata included."""
    for rel, data in files.items():
        write(stage / folder, rel, data)
        etag = sha(data) if rel in lfs else git_sha1(data)
        write(stage / folder / ".cache" / "huggingface" / "download", rel + ".metadata",
              f"{revision}\n{etag}\n1791920293.5\n".encode())


def make_ctx(build: Path, stage: Path, dry: bool = False, force: bool = False):
    args = SimpleNamespace(dry_run=dry, build_dir=build, target=build / "no-stick", yes=True, force=force,
                           version="2026.10.17-1", cmd="models", split_bytes=None, stage_dir=stage, runner="auto")
    return bu.Ctx(args)


class StagedFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stage = Path(self.tmp.name) / "sf-stage"
        self.build = Path(self.tmp.name) / "build"
        self.weights, self.cfg = b"W" * 300, b'{"a": 1}\n'
        hf_fetch(self.stage, "dl/hf/Org__Talk", {"v15/unet.pth": self.weights, "v15/talk.json": self.cfg,
                                                 "other/skip.bin": b"x"}, lfs=("v15/unet.pth",))
        hf_fetch(self.stage, "dl/hf/Org__Voice", {"config.json": self.cfg, "model.safetensors": self.weights,
                                                  "tok/model.safetensors": b"T" * 50, ".gitattributes": b"*"},
                 revision="b" * 40, lfs=("model.safetensors", "tok/model.safetensors"))
        self.talk = {"id": "talk", "item": "model-talk", "kind": "model", "tier": "upgrade", "size": "1",
                     "source": {"files": ["v15/unet.pth", "v15/talk.json"]}, "sha256": None,
                     "staged": {"dir": "dl/hf/Org__Talk", "files": ["v15/unet.pth", "v15/talk.json"], "base": "v15"},
                     "destination": "payload/models/upstream/talk/v15/", "target": "models/upstream/talk/v15"}
        self.voice = {"id": "voice", "item": "model-voice", "kind": "model", "tier": "upgrade", "size": "1",
                      "source": {"files": ["*"]}, "sha256": None,
                      "staged": {"dir": "dl/hf/Org__Voice", "files": ["*"], "exclude": [".gitattributes"], "hf_cache": True},
                      "destination": "payload/models/hf/hub/models--Org--Voice/",
                      "target": "home/.cache/huggingface/hub/models--Org--Voice"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_git_blob_sha1_matches_git(self):
        p = write(Path(self.tmp.name), "hello.txt", b"hello\n")
        self.assertEqual(bu.git_blob_sha1(p), "ce013625030ba8dba906f756967f9e9ca394464a")  # git hash-object

    def test_base_strips_and_hashes_come_from_the_metadata(self):
        files, rev = bu.staged_files(self.talk, self.stage)
        by_rel = {e["rel"]: e for e in files}
        self.assertEqual(sorted(by_rel), ["talk.json", "unet.pth"])
        self.assertEqual(by_rel["unet.pth"]["sha256"], sha(self.weights))
        self.assertEqual(by_rel["talk.json"]["gitsha1"], git_sha1(self.cfg))
        self.assertEqual(rev, "a" * 40)

    def test_hf_cache_layout_and_exclude(self):
        files, rev = bu.staged_files(self.voice, self.stage)
        rels = sorted(e["rel"] for e in files)
        snap = f"snapshots/{'b' * 40}/"
        self.assertEqual(rels, [snap + "config.json", snap + "model.safetensors", snap + "tok/model.safetensors"])

    def test_not_staged_and_missing_files(self):
        self.assertIsNone(bu.staged_files(dict(self.talk, staged=None), self.stage))
        broken = json.loads(json.dumps(self.talk))
        broken["staged"]["files"].append("v15/missing.bin")
        with self.assertRaises(FileNotFoundError):
            bu.staged_files(broken, self.stage)
        with self.assertRaises(FileNotFoundError):
            bu.staged_files(dict(self.talk, staged=dict(self.talk["staged"], dir="dl/hf/Gone")), self.stage)

    def test_manifest_sha256_must_agree_with_the_etag(self):
        one = json.loads(json.dumps(self.talk))
        one["staged"]["files"] = ["v15/unet.pth"]
        one["sha256"] = "0" * 64
        with self.assertRaises(FileNotFoundError):
            bu.staged_files(one, self.stage)

    def test_place_staged_copies_verifies_and_writes_refs(self):
        ctx = make_ctx(self.build, self.stage)
        self.assertEqual(bu.place_staged(ctx, self.voice, "models"), (3, 0))
        dest = ctx.image / self.voice["destination"]
        self.assertEqual((dest / "refs" / "main").read_text(encoding="utf-8"), "b" * 40)
        self.assertEqual((dest / f"snapshots/{'b' * 40}/model.safetensors").read_bytes(), self.weights)
        self.assertEqual(bu.place_staged(ctx, self.voice, "models"), (0, 3))  # re-run keeps verified copies
        (dest / f"snapshots/{'b' * 40}/config.json").write_bytes(b'{"a": 2}\n')  # same size, other content
        self.assertEqual(bu.place_staged(ctx, self.voice, "models"), (1, 2))

    def test_a_tampered_staged_file_stops_the_copy(self):
        write(self.stage / "dl/hf/Org__Talk", "v15/unet.pth", b"X" * 300)
        with self.assertRaises(SystemExit):
            bu.place_staged(make_ctx(self.build, self.stage), self.talk, "models")
        write(self.stage / "dl/hf/Org__Talk", "v15/unet.pth", self.weights)
        write(self.stage / "dl/hf/Org__Talk", "v15/talk.json", b'{"b": 1}\n')
        with self.assertRaises(SystemExit):
            bu.place_staged(make_ctx(self.build, self.stage, force=True), self.talk, "models")


class ToolsStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.stage, self.build = root / "sf-stage", root / "build"
        self.py, self.uv = b"python tarball", b"uv tarball"
        pbs = "cpython-3.11.17+20261009-x86_64-unknown-linux-gnu-install_only.tar.gz"
        write(self.stage, f"dl/github/{pbs}", self.py)
        write(self.stage, "dl/github/uv-x86_64-unknown-linux-gnu.tar.gz", self.uv)
        write(self.stage, "dl/github/pbs-SHA256SUMS", f"{'1' * 64}  other.tar.gz\n{sha(self.py)}  {pbs}\n".encode())
        write(self.stage, "dl/github/uv.sha256", f"{sha(self.uv)} *uv-x86_64-unknown-linux-gnu.tar.gz\n".encode())
        self.arts = [
            {"id": "python-standalone-3.11", "item": "tool-python", "kind": "tool", "tier": "floor", "size": "1",
             "license": "PSF", "source": {"files": [pbs]}, "sha256": sha(self.py),
             "url": "https://github.com/astral-sh/python-build-standalone/releases/download/20261009/"
                    "cpython-3.11.17%2B20261009-x86_64-unknown-linux-gnu-install_only.tar.gz",
             "staged": {"dir": "dl/github", "files": [pbs], "sums": "dl/github/pbs-SHA256SUMS"},
             "destination": "payload/tools/python/", "target": "tools/python"},
            {"id": "uv-linux", "item": "tool-uv", "kind": "tool", "tier": "floor", "size": "1", "license": "MIT",
             "source": {"files": ["uv-x86_64-unknown-linux-gnu.tar.gz"]}, "sha256": None,
             "url": "https://github.com/astral-sh/uv/releases/download/0.13.0/uv-x86_64-unknown-linux-gnu.tar.gz",
             "staged": {"dir": "dl/github", "files": ["uv-x86_64-unknown-linux-gnu.tar.gz"], "sums": "dl/github/uv.sha256"},
             "destination": "payload/tools/uv/", "target": "tools/uv"},
        ]
        self.manifest = root / "download_manifest.json"
        self.manifest.write_text(json.dumps({"schema": 1, "artifacts": self.arts}), encoding="utf-8")
        self.saved = bu.DOWNLOAD_MANIFEST
        bu.DOWNLOAD_MANIFEST = self.manifest

    def tearDown(self):
        bu.DOWNLOAD_MANIFEST = self.saved
        self.tmp.cleanup()

    def run_step(self, step, **kw):
        out = io.StringIO()
        with redirect_stdout(out):
            code = step(make_ctx(self.build, self.stage, **kw))
        return code, out.getvalue()

    def test_read_sums_file_formats(self):
        sums = bu.read_sums_file(write(Path(self.tmp.name), "s.txt", b"%s  ./a.tar.zst\n%s *b.tgz\njunk\n"
                                       % (b"a" * 64, b"B" * 64)))
        self.assertEqual(sums, {"a.tar.zst": "a" * 64, "b.tgz": "b" * 64})

    def test_tools_are_copied_and_checked_against_the_published_sums(self):
        code, out = self.run_step(bu.step_tools)
        self.assertEqual(code, 0, out)
        image = self.build / "stick"
        self.assertEqual((image / "payload/tools/uv/uv-x86_64-unknown-linux-gnu.tar.gz").read_bytes(), self.uv)
        self.assertTrue(any((image / "payload/tools/python").glob("cpython-3.11.17+*.tar.gz")))

    def test_a_tool_that_does_not_match_its_sums_fails(self):
        write(self.stage, "dl/github/uv-x86_64-unknown-linux-gnu.tar.gz", b"uv tarball, tampered")
        with self.assertRaises(SystemExit):
            self.run_step(bu.step_tools)

    def test_a_tool_missing_from_the_sums_file_fails_the_step(self):
        write(self.stage, "dl/github/uv.sha256", b"")
        code, out = self.run_step(bu.step_tools)
        self.assertEqual(code, 1)
        self.assertIn("FAIL uv-linux", out)

    def test_dry_run_writes_nothing(self):
        code, out = self.run_step(bu.step_tools, dry=True)
        self.assertEqual(code, 0, out)
        self.assertFalse(self.build.exists())
        self.assertEqual(out.count("1 staged file(s)"), 2)
        self.assertEqual(out.count("1 with a recorded hash"), 2)

    def test_tool_items_get_a_url_fallback_with_the_published_hash(self):
        self.run_step(bu.step_tools)
        manifest, _ = bu.build_manifest(self.build / "stick", "2026.10.17-1", {"root": "x", "upstream": "y"},
                                        cache=bu.HashCache(self.build / "hc.json"))
        items = {i["id"]: i for i in manifest["items"]}
        fb = items["tool-python"]["network_fallback"]
        self.assertEqual(fb, {"url": self.arts[0]["url"], "sha256": sha(self.py)})
        self.assertEqual(items["tool-uv"]["network_fallback"]["sha256"], sha(self.uv))


class OllamaRepackTests(unittest.TestCase):
    def test_repack_keeps_members_and_links(self):
        tar_exe = bu.zstd_tar()
        if not tar_exe:
            self.skipTest("no zstandard module, zstd or zstd-capable bsdtar here")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            entries = [("bin/ollama", b"\x7fELF" + b"o" * 5000), ("lib/ollama/libx.so.1.2", b"lib" * 100)]
            with tarfile.open(tmp / "plain.tar", "w", format=tarfile.PAX_FORMAT) as t:
                for name, data in entries:
                    info = tarfile.TarInfo(name)
                    info.size, info.mode, info.uname, info.gname = len(data), 0o755, "root", "root"
                    t.addfile(info, io.BytesIO(data))
                link = tarfile.TarInfo("lib/ollama/libx.so.1")
                link.type, link.linkname, link.uname, link.gname = tarfile.SYMTYPE, "libx.so.1.2", "root", "root"
                t.addfile(link)
            src = tmp / "ollama-linux-amd64.tar.zst"
            made = subprocess.run([tar_exe, "--zstd", "-cf", str(src), "@" + str(tmp / "plain.tar")], capture_output=True)
            self.assertEqual(made.returncode, 0, made.stderr)
            dst = tmp / "out" / "ollama-linux-amd64.tar.gz"
            bu.repack_zst(src, dst)
            with tarfile.open(dst, "r:gz") as t:
                members = {m.name: m for m in t.getmembers()}
                self.assertEqual(t.extractfile("bin/ollama").read(), entries[0][1])
            self.assertTrue(members["lib/ollama/libx.so.1"].issym())
            self.assertEqual(members["lib/ollama/libx.so.1"].linkname, "libx.so.1.2")
            self.assertEqual(members["bin/ollama"].mode & 0o777, 0o755)
            self.assertFalse(dst.with_name(dst.name + ".tmp").exists())

    def test_ollama_step_copies_models_and_repacks_the_staged_runtime(self):
        tar_exe = bu.zstd_tar()
        if not tar_exe:
            self.skipTest("no zstd-capable bsdtar here")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            stage, build = tmp / "sf-stage", tmp / "build"
            with tarfile.open(tmp / "plain.tar", "w") as t:
                info = tarfile.TarInfo("bin/ollama")
                info.size, info.mode, info.uname, info.gname = 4, 0o755, "root", "root"
                t.addfile(info, io.BytesIO(b"\x7fELF"))
            zst = stage / "dl/github/ollama-linux-amd64-v0.40.3.tar.zst"
            zst.parent.mkdir(parents=True)
            subprocess.run([tar_exe, "--zstd", "-cf", str(zst), "@" + str(tmp / "plain.tar")], capture_output=True)
            write(stage, "dl/github/sums.txt", f"{bu.sha256_file(zst)}  ./ollama-linux-amd64.tar.zst\n".encode())
            store = build / "ollama-models"  # the clean store an ollama pull would fill
            for tag in bu.OLLAMA_MODELS:
                name, _, ver = tag.partition(":")
                blob = f"weights of {tag}".encode()
                cfg = f'{{"model": "{tag}"}}'.encode()
                write(store, f"blobs/sha256-{sha(blob)}", blob)
                write(store, f"blobs/sha256-{sha(cfg)}", cfg)
                write(store, f"manifests/registry.ollama.ai/library/{name}/{ver}", json.dumps(
                    {"config": {"digest": "sha256:" + sha(cfg)}, "layers": [{"digest": "sha256:" + sha(blob)}]}).encode())
            arts = [{"id": "ollama-runtime", "item": "ollama-runtime", "kind": "ollama-runtime", "tier": "floor",
                     "source": {"files": ["ollama-linux-amd64.tar.zst"]}, "sha256": None,
                     "staged": {"dir": "dl/github", "files": ["ollama-linux-amd64-v0.40.3.tar.zst"],
                                "sums": "dl/github/sums.txt", "sums_name": "ollama-linux-amd64.tar.zst"},
                     "destination": "payload/ollama/runtime/ollama-linux-amd64.tar.gz", "target": "ollama/0.40.3"}]
            (tmp / "dm.json").write_text(json.dumps({"artifacts": arts}), encoding="utf-8")
            saved, bu.DOWNLOAD_MANIFEST = bu.DOWNLOAD_MANIFEST, tmp / "dm.json"
            try:
                out = io.StringIO()
                with redirect_stdout(out):
                    code = bu.step_ollama(make_ctx(build, stage))
                self.assertEqual(code, 0, out.getvalue())
                image = build / "stick" / "payload" / "ollama"
                self.assertTrue((image / "models/manifests/registry.ollama.ai/library/llama3.2/latest").is_file())
                self.assertEqual(len(list((image / "models/blobs").iterdir())), 2 * len(bu.OLLAMA_MODELS))
                with tarfile.open(image / "runtime/ollama-linux-amd64.tar.gz", "r:gz") as t:
                    self.assertEqual(t.getnames(), ["bin/ollama"])
                with redirect_stdout(io.StringIO()) as again:
                    self.assertEqual(bu.step_ollama(make_ctx(build, stage)), 0)
                self.assertIn("runtime already re-packed", again.getvalue())
                write(stage, "dl/github/sums.txt", f"{'0' * 64}  ./ollama-linux-amd64.tar.zst\n".encode())
                with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):  # a runtime off its sum stops
                    bu.step_ollama(make_ctx(build, stage, force=True))
            finally:
                bu.DOWNLOAD_MANIFEST = saved

    def test_wsl_route_streams_zstd_into_gzip_without_docker(self):  # added 2026-10-14
        tar_exe = bu.zstd_tar()
        if not tar_exe:
            self.skipTest("no zstd-capable bsdtar here to make the test archive")
        import gzip as gz
        calls = []
        real_run = subprocess.run
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with tarfile.open(tmp / "plain.tar", "w") as t:
                info = tarfile.TarInfo("bin/ollama")
                info.size, info.mode = 4, 0o755
                t.addfile(info, io.BytesIO(b"\x7fELF"))
            src = tmp / "ollama-linux-amd64.tar.zst"
            real_run([tar_exe, "--zstd", "-cf", str(src), "@" + str(tmp / "plain.tar")], capture_output=True)
            dst = tmp / "out" / "ollama-linux-amd64.tar.gz"

            def fake_run(cmd, *a, **kw):
                if cmd[0] == "wsl.exe":  # what WSL would do: zstd -dc | gzip, into the .tmp next to dst
                    calls.append(cmd)
                    with gz.open(dst.with_name(dst.name + ".tmp"), "wb") as fh:
                        fh.write((tmp / "plain.tar").read_bytes())
                    return subprocess.CompletedProcess(cmd, 0)
                return real_run(cmd, *a, **kw)

            saved, bu.subprocess.run = bu.subprocess.run, fake_run
            try:
                self.assertEqual(bu.repack_zst(src, dst, "wsl"), "wsl")
            finally:
                bu.subprocess.run = saved
            with tarfile.open(dst, "r:gz") as t:
                self.assertEqual(t.getnames(), ["bin/ollama"])
        self.assertEqual(calls[0][:6], ["wsl.exe", "-d", bu.WSL_DISTRO, "--exec", "sh", "-c"])
        self.assertIn("zstd -dc", calls[0][6])
        self.assertTrue(calls[0][8].startswith("/mnt/") and calls[0][9].endswith(".tar.gz.tmp"))
        self.assertIn(bu.repack_method(), ("zstandard", "compression.zstd", "zstd", "bsdtar", "wsl"))

    def test_no_zstd_reader_fails_with_a_clear_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as cm:
                bu.repack_zst(Path(tmp) / "x.tar.zst", Path(tmp) / "x.tar.gz", "none-available")
        self.assertIn("needs Pat's yes", str(cm.exception))

    def test_tar_without_the_binary_is_refused(self):
        tar_exe = bu.zstd_tar()
        if not tar_exe:
            self.skipTest("no zstd-capable bsdtar here")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with tarfile.open(tmp / "plain.tar", "w") as t:
                info = tarfile.TarInfo("README")
                info.size, info.uname, info.gname = 2, "root", "root"
                t.addfile(info, io.BytesIO(b"hi"))
            src = tmp / "x.tar.zst"
            subprocess.run([tar_exe, "--zstd", "-cf", str(src), "@" + str(tmp / "plain.tar")], capture_output=True)
            with self.assertRaises(SystemExit):
                bu.repack_zst(src, tmp / "out.tar.gz")


class WheelsTests(unittest.TestCase):
    """The pip/uv wheels step itself is covered in test_build_wheels.py (2026-10-14: no Docker, no WSL runner)."""

    def test_wsl_paths(self):  # still used by the WSL zstd fallback of the Ollama re-pack
        self.assertEqual(bu.to_wsl(Path(r"C:\workspace\AI\build\locks")), "/mnt/c/workspace/AI/build/locks")
        self.assertEqual(bu.to_wsl(Path("\\\\?\\D:\\stick")), "/mnt/d/stick")

    def test_box_requirements_and_missing_wheels(self):
        lock = ("# via uv\ntorch==2.9.1+cu128 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n"
                "    # via -r backend.in\naiohttp-cors==0.8.1 \\\n    --hash=sha256:cc\nPyYAML==6.0.3\n")
        pins = bu.box_requirements(lock)
        self.assertEqual(pins, "torch==2.9.1+cu128\naiohttp-cors==0.8.1\nPyYAML==6.0.3\n")
        wheels = ["torch-2.9.1+cu128-cp311-cp311-manylinux_2_28_x86_64.whl", "aiohttp_cors-0.8.1-py3-none-any.whl"]
        self.assertEqual(bu.missing_wheels(pins, wheels), ["PyYAML==6.0.3"])
        wheels.append("pyyaml-6.0.3-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl")
        self.assertEqual(bu.missing_wheels(pins, wheels), [])


class RealStagingTreeTests(unittest.TestCase):
    """Reads the real staging tree; skipped when it is not on this machine."""

    @classmethod
    def setUpClass(cls):
        if not bu.SF_STAGE.is_dir():
            raise unittest.SkipTest(f"no staging tree at {bu.SF_STAGE}")

    def test_every_staged_stick_file_has_a_recorded_hash(self):
        verify = os.environ.get("SF_VERIFY_STAGED") == "1"
        checked = 0
        for art in bu.load_download_manifest():
            if not art.get("staged") or not art.get("destination", "").startswith("payload/"):
                continue
            files, _ = bu.staged_files(art, bu.SF_STAGE)
            for e in files:
                self.assertTrue(e["sha256"] or e["gitsha1"], f"{art['id']}: {e['rel']} has no recorded hash")
                if verify:
                    got = bu.sha256_file(e["src"]) if e["sha256"] else bu.git_blob_sha1(e["src"])
                    self.assertEqual(got, e["sha256"] or e["gitsha1"], f"{art['id']}: {e['rel']}")
                checked += 1
        self.assertGreater(checked, 10)
        sys.__stdout__.write(f"\nstaged-test: {checked} staged stick file(s) have a recorded hash"
                             + (", all re-hashed and matching\n" if verify else " (set SF_VERIFY_STAGED=1 to re-hash)\n"))

    def test_staged_items_land_where_the_box_expects(self):
        """Tiny stand-ins at the real staged stick paths: every file is claimed by an item, the manifest passes
        the box-side validator, and setup places each file at <target>/<path under the destination>."""
        try:
            from sfsetup import manifest as mf
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"sfsetup not importable here: {exc}")
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "stick"
            want = {}
            for art in bu.load_download_manifest():
                if not art.get("staged") or not art.get("destination", "").startswith("payload/"):
                    continue
                if not art["destination"].endswith("/"):  # re-packed by its step (the Ollama runtime)
                    write(image, art["destination"], b"stand-in")
                    want[art["destination"]] = f"{art['target']}/{art['destination'].rsplit('/', 1)[1]}"
                    continue
                files, revision = bu.staged_files(art, bu.SF_STAGE)
                for e in files:
                    rel = art["destination"] + e["rel"]
                    write(image, rel, rel.encode())
                    want[rel] = f"{art['target']}/{e['rel']}"
                if art["staged"].get("hf_cache"):
                    write(image, art["destination"] + "refs/main", revision.encode())
                    want[art["destination"] + "refs/main"] = art["target"] + "/refs/main"
            manifest, _ = bu.build_manifest(image, "2026.10.17-1", {"root": "x", "upstream": "y"},
                                            cache=bu.HashCache(Path(tmp) / "hc.json"))
            self.assertEqual(mf.validate(manifest), [])
            got = {f["path"]: mf.placement(i, f) for i in manifest["items"] for f in i["files"]}
            self.assertEqual(got, want)
            ids = {i["id"] for i in manifest["items"]}
            self.assertTrue({"tool-python", "tool-uv", "model-musetalk-v15", "model-qwen3-tts", "model-parakeet-v2"} <= ids)

    def test_models_and_ollama_dry_runs_list_the_staged_downloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                for step in ("tools", "models", "ollama"):
                    self.assertEqual(bu.main([step, "--dry-run", "--build-dir", str(Path(tmp) / "build")]), 0)
            text = out.getvalue()
            self.assertFalse((Path(tmp) / "build").exists())
        # silero-vad was fetched on 2026-10-14 (group E approval), so it is staged now, not pending
        for art_id in ("python-standalone-3.11", "uv-linux", "musetalk-unet", "sd-vae-ft-mse", "whisper-tiny",
                       "qwen3-tts-customvoice", "parakeet-tdt-0.6b-v2-onnx", "silero-vad-onnx"):
            self.assertIn(f"dry run: {art_id} ", text)
        self.assertNotIn("pending download (needs Pat's yes): silero-vad-onnx", text)
        self.assertIn("would check ollama-linux-amd64-v0.40.3.tar.zst", text)


if __name__ == "__main__":
    unittest.main()
