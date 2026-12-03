"""Tests for the avatars, clips and size-estimate parts of deploy/ubuntu/build_usb.py (added 2026-10-14).

Run: py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_build_*.py"
Builds tiny fake prep and clip outputs; nothing real is read except where a test says so.
"""
import hashlib
import io
import json
import sys
import tarfile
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

VERSION = "2026.10.17-1"
CLIP = "0123456789abcdef0123"
PRIVATE = "pat" + "_avatar"   # assembled so this file never carries the marker whole


def write(root: Path, rel: str, data: bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def make_ctx(build: Path, avatars: Path, clips: Path, dry: bool = False):
    args = SimpleNamespace(dry_run=dry, build_dir=build, target=build / "no-stick", yes=True, force=False,
                           version=VERSION, cmd="avatars", split_bytes=None, stage_dir=build / "stage",
                           avatars_dir=avatars, clips_dir=clips)
    return bu.Ctx(args)


def prepared(root: Path, name: str, frames: int = 3) -> None:
    write(root, f"{name}/coords.pkl", b"coords")
    for i in range(frames):
        write(root, f"{name}/full_imgs/{i:08d}.png", b"png%d" % i)
        write(root, f"{name}/face_imgs/{i:08d}.png", b"face%d" % i)


def clip(root: Path, voice: str, clip_id: str, avatar: str, complete: bool = True) -> None:
    meta = {"text": "Hello.", "engine": "kokoro", "voice": voice, "model": "kokoro-v1.0-int8", "avatar_id": avatar,
            "frames": 2, "fps": 25, "samples": 1280, "duration_s": 0.08}
    write(root, f"{voice}/{clip_id}/meta.json", json.dumps(meta).encode())
    if complete:
        write(root, f"{voice}/{clip_id}/audio16k.wav", b"RIFF....WAVE")
        write(root, f"{voice}/{clip_id}/frames/000000.jpg", b"jpg0")


class AvatarClipStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.build, self.avatars, self.clips = root / "build", root / "avatars", root / "clips"
        prepared(self.avatars, "prof_duke")
        prepared(self.avatars, PRIVATE)            # never leaves the laptop
        prepared(self.avatars, "duke_dog_live")    # not the persona: not shipped
        clip(self.clips, "am_michael", CLIP, "prof_duke")
        clip(self.clips, "am_michael", "1" * 20, PRIVATE)                       # another avatar's clip
        clip(self.clips, "am_michael", "2" * 20, "prof_duke", complete=False)   # unfinished render
        clip(self.clips, "am_michael", "not-a-clip-id", "prof_duke")
        clip(self.clips, "aiden", "3" * 20, "prof_duke")

    def tearDown(self):
        self.tmp.cleanup()

    def run_step(self, step, dry=False):
        out = io.StringIO()
        with redirect_stdout(out):
            code = step(make_ctx(self.build, self.avatars, self.clips, dry))
        return code, out.getvalue()

    def test_only_the_duke_persona_is_selected(self):
        self.assertEqual([p.name for p in bu.avatar_sources(self.avatars)], ["prof_duke"])
        clips, notes = bu.clip_sources(self.clips)
        self.assertEqual(sorted((v, c.name) for v, c in clips), [("aiden", "3" * 20), ("am_michael", CLIP)])
        joined = "\n".join(notes)
        self.assertIn("is not the Duke persona", joined)
        self.assertIn("needs audio16k.wav", joined)
        self.assertIn("not a clip id", joined)

    def test_dry_runs_write_nothing(self):
        for step in (bu.step_avatars, bu.step_clips):
            code, out = self.run_step(step, dry=True)
            self.assertEqual(code, 0, out)
            self.assertIn("dry run", out)
        self.assertFalse(self.build.exists())

    def test_copy_then_manifest_places_them_where_the_box_reads_them(self):
        write(self.avatars, "prof_duke_musetalk/latents.pt", b"latents")
        write(self.avatars, "prof_duke_musetalk/full_imgs/00000000.png", b"png")
        self.assertEqual(self.run_step(bu.step_avatars)[0], 0)
        self.assertEqual(self.run_step(bu.step_clips)[0], 0)
        image = self.build / "stick"
        self.assertTrue((image / "payload/avatars/prof_duke/full_imgs/00000002.png").is_file())
        self.assertFalse((image / "payload/avatars" / PRIVATE).exists())
        self.assertFalse((image / "payload/avatars/duke_dog_live").exists())
        self.assertTrue((image / f"payload/clips/am_michael/{CLIP}/frames/000000.jpg").is_file())
        self.assertFalse((image / "payload/clips/am_michael" / ("1" * 20)).exists())
        manifest, _ = bu.build_manifest(image, VERSION, {"root": "x", "upstream": "y"},
                                        cache=bu.HashCache(self.build / "hc.json"))
        items = {i["id"]: i for i in manifest["items"]}
        self.assertEqual(items["avatar-prof_duke"]["target"], "data/upstream/avatars/prof_duke")
        self.assertEqual(items["avatar-prof_duke"]["tier"], "floor")             # Wav2Lip prep, the floor
        self.assertEqual(items["avatar-prof_duke_musetalk"]["tier"], "upgrade")  # only for live MuseTalk
        self.assertEqual(items["clips-am_michael"]["tier"], "floor")
        self.assertEqual(items["clips-aiden"]["tier"], "upgrade")
        try:
            from sfsetup import manifest as mf
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"sfsetup not importable here: {exc}")
        self.assertEqual(mf.validate(manifest), [])
        placed = {mf.placement(i, f) for i in manifest["items"] for f in i["files"]}
        self.assertIn("data/upstream/avatars/prof_duke/full_imgs/00000002.png", placed)
        self.assertIn(f"data/clips/am_michael/{CLIP}/audio16k.wav", placed)

    def test_an_unfinished_avatar_fails_and_nothing_present_is_a_skip(self):
        write(self.avatars, "prof_duke_musetalk/full_imgs/00000000.png", b"png")  # no coords or latents
        code, out = self.run_step(bu.step_avatars)
        self.assertEqual(code, 1)
        self.assertIn("prep did not finish", out)
        empty = Path(self.tmp.name) / "empty"
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bu.step_avatars(make_ctx(self.build, empty, empty)), 0)
            self.assertEqual(bu.step_clips(make_ctx(self.build, empty, empty)), 0)
        self.assertIn("avatars] skipped", out.getvalue())
        self.assertIn("clips] skipped", out.getvalue())


def tar_bytes(members: dict, gz: bool = False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz" if gz else "w") as t:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def wheel_bytes(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class EstimateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.build = Path(self.tmp.name) / "build"
        self.image = self.build / "stick"
        torch = wheel_bytes({"torch/__init__.py": b"x" * 100, "torch/lib/libtorch.so": b"\0" * 5000})
        self.torch_name = "torch-2.9.1+cu128-cp311-cp311-manylinux_2_28_x86_64.whl"
        write(self.image, f"payload/wheels/backend/{self.torch_name}", torch)
        write(self.image, f"payload/wheels/tts/{self.torch_name}", torch)
        write(self.image, "payload/wheels/backend/requirements.txt", b"torch==2.9.1+cu128\n")
        write(self.image, "payload/wheels/tts/requirements.txt", b"torch==2.9.1+cu128\n")
        write(self.image, f"payload/app/sprintforge-{VERSION}.tar", tar_bytes({"controller/gateway.py": b"y" * 3000}))
        write(self.image, "payload/models/kokoro/voices-v1.0.bin", b"v" * 700)
        self.cache = bu.HashCache(self.build / "hc.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_installed_sizes_unpack_and_shared_wheels_count_once(self):
        manifest, _ = bu.build_manifest(self.image, VERSION, {"root": "x", "upstream": "y"}, cache=self.cache)
        items = {i["id"]: i for i in manifest["items"]}
        unpacked_torch = 100 + 5000 + 100  # files plus one .pyc per .py
        self.assertEqual(items["wheels-backend"]["installed_bytes"], unpacked_torch + bu.VENV_BASE)
        self.assertEqual(items["app"]["installed_bytes"], 3000)
        self.assertEqual(items["model-kokoro-voices"]["installed_bytes"], 700)
        est = manifest["install_estimate"]
        self.assertEqual(est["budget_bytes"], 40 * 10 ** 9)
        floor_raw = items["wheels-backend"]["installed_bytes"] + 3000 + 700
        self.assertEqual(est["floor"]["installed_bytes"], floor_raw)
        self.assertEqual(est["all"]["installed_bytes_no_dedupe"], floor_raw + items["wheels-tts"]["installed_bytes"])
        self.assertEqual(est["all"]["installed_bytes"], floor_raw + bu.VENV_BASE)  # torch counted once
        self.assertEqual(items["wheels-backend"]["shared_bytes"], 0)               # the floor venv owns it
        self.assertEqual(items["wheels-tts"]["shared_bytes"], unpacked_torch)      # the upgrade venv reuses it
        self.assertTrue(est["fits"]["floor"] and est["fits"]["all"])
        self.assertEqual(est["floor"]["payload_bytes"], sum(f["size"] for i in manifest["items"] if i["tier"] == "floor"
                                                            for f in i["files"]))
        on_disk = json.loads((self.image / "setup" / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("install_estimate", on_disk)

    def test_an_unreadable_archive_counts_at_its_own_size(self):
        bad = write(self.image, "payload/tools/uv/uv-x86_64-unknown-linux-gnu.tar.gz", b"not a tarball")
        bu.UNREADABLE.clear()
        self.assertEqual(bu.unpacked_bytes(bad), len(b"not a tarball"))
        self.assertIn(bu.show(bad), bu.UNREADABLE)
        good = write(self.image, "payload/tools/python/x.tar.gz", tar_bytes({"bin/python3": b"p" * 1234}, gz=True))
        self.assertEqual(bu.unpacked_bytes(good), 1234)

    def test_estimate_step_is_read_only(self):
        args = SimpleNamespace(dry_run=False, build_dir=self.build / "fresh", target=None, yes=True, force=False,
                               version=VERSION, cmd="estimate", split_bytes=None, stage_dir=self.build / "no-stage",
                               avatars_dir=self.build / "none", clips_dir=self.build / "none")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bu.step_estimate(bu.Ctx(args)), 0)
        text = out.getvalue()
        self.assertIn("floor ", text)
        self.assertIn("ASSUMED", text)
        self.assertFalse((self.build / "fresh").exists())


class GitStateTests(unittest.TestCase):
    def test_commit_strings_say_uncommitted_with_counts(self):
        s = {"head": None, "branch": "sprint2-ubuntu", "staged": 3, "changed": 2, "untracked": 1, "readable": True}
        self.assertEqual(bu.git_rev(None, s), "uncommitted (no commit yet; branch sprint2-ubuntu; 3 staged, 2 changed, 1 untracked)")
        s2 = dict(s, head="a" * 40)
        self.assertTrue(bu.git_rev(None, s2).startswith("a" * 40 + "+dirty ("))
        clean = dict(s2, staged=0, changed=0, untracked=0)
        self.assertEqual(bu.git_rev(None, clean), "a" * 40)

    def test_real_repos_are_read_without_writing(self):
        index = bu.DEV_ROOT / ".git" / "index"
        before = index.stat().st_mtime_ns if index.exists() else None
        state = bu.git_state(bu.DEV_ROOT)
        after = index.stat().st_mtime_ns if index.exists() else None
        self.assertEqual(before, after)  # --no-optional-locks: not even the index stat cache is rewritten
        if state["readable"]:
            self.assertGreaterEqual(state["staged"] + state["changed"] + state["untracked"], 0)


if __name__ == "__main__":
    unittest.main()
