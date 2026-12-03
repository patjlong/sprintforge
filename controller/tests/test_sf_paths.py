"""sf_paths.py: the dev-tree paths with SF_DATA_DIR unset, the data folder with it set, seeding that never
overwrites, the settings file per profile, the backend Python, governor.json and clip ids.

    py -3.12 controller/tests/test_sf_paths.py
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, SFTestCase, make_root  # noqa: E402

import sf_paths  # noqa: E402


class UnsetTests(SFTestCase):
    def test_dev_tree_paths_are_unchanged(self):
        found = sf_paths.paths(ROOT)
        self.assertIsNone(found.data_dir)
        self.assertEqual(found.banks, ROOT / "config" / "question-banks")
        self.assertEqual(found.sessions, ROOT / "runtime" / "interview-sessions")
        self.assertEqual(found.interview_config, ROOT / "runtime" / "interview-config.json")
        self.assertEqual(found.courses, ROOT / "config" / "courses.json")
        self.assertEqual(found.avatars, ROOT / "runtime" / "avatars")
        self.assertEqual(found.materials, ROOT / "runtime" / "materials")
        self.assertEqual(found.tts_cache, ROOT / "runtime" / "tts-cache")
        self.assertEqual(found.clips, ROOT / "runtime" / "clips")
        self.assertEqual(sf_paths.paths(), found)  # the default root is this release
        self.assertEqual(sf_paths.seed(ROOT), [])  # nothing to seed without SF_DATA_DIR

    def test_profile_defaults(self):
        self.assertEqual(sf_paths.profile(), "laptop")
        self.assertFalse(sf_paths.is_box())
        self.assertFalse(sf_paths.box_like())
        self.assertEqual(sf_paths.sources_path(ROOT), ROOT / "config" / "sources.json")
        self.assertIsNone(sf_paths.governor_path())

    def test_backend_python(self):
        expected = ROOT / "upstream" / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        self.assertEqual(sf_paths.backend_python(ROOT), expected)
        self.set_env(SF_BACKEND_PYTHON=str(self.tmp / "py"))
        self.assertEqual(sf_paths.backend_python(ROOT), self.tmp / "py")


class SetTests(SFTestCase):
    def test_contract_layout_and_seeding(self):
        root = make_root(self.tmp)
        data = self.tmp / "data"
        self.set_env(SF_DATA_DIR=str(data))
        found = sf_paths.resolve(root)
        self.assertEqual(found.data_dir, data.resolve())
        for name, path in (("banks", found.banks), ("sessions", found.sessions), ("interview-config.json", found.interview_config),
                           ("courses.json", found.courses), ("avatars", found.avatars), ("materials", found.materials),
                           ("tts-cache", found.tts_cache), ("clips", found.clips)):
            self.assertEqual(path, data.resolve() / name)
        self.assertTrue((found.banks / "cis-999--oral.json").is_file())
        self.assertEqual(json.loads(found.courses.read_text(encoding="utf-8")), json.loads((root / "config" / "courses.json").read_text(encoding="utf-8")))
        marker = json.loads((data / sf_paths.SEED_MARKER).read_text(encoding="utf-8"))
        self.assertEqual(sorted(marker["files"]), ["banks/cis-999--oral.json", "courses.json"])

    def test_seeding_never_overwrites(self):
        root = make_root(self.tmp)
        data = self.tmp / "data"
        (data / "banks").mkdir(parents=True)
        (data / "courses.json").write_text('{"courses": ["mine"]}', encoding="utf-8")
        (data / "banks" / "cis-999--oral.json").write_text('{"edited": true}', encoding="utf-8")
        self.set_env(SF_DATA_DIR=str(data))
        self.assertEqual(sf_paths.seed(root), [])  # both files already there: nothing copied
        self.assertEqual((data / "courses.json").read_text(encoding="utf-8"), '{"courses": ["mine"]}')
        self.assertEqual((data / "banks" / "cis-999--oral.json").read_text(encoding="utf-8"), '{"edited": true}')

    def test_seeding_runs_once(self):
        root = make_root(self.tmp)
        data = self.tmp / "data"
        self.set_env(SF_DATA_DIR=str(data))
        sf_paths.resolve(root)
        (data / "banks" / "cis-999--oral.json").unlink()  # a professor removed a sample bank
        (root / "config" / "question-banks" / "new-sample.json").write_text("{}", encoding="utf-8")  # an update brings a new one
        sf_paths._seeded.clear()
        self.assertEqual(sf_paths.seed(root), [])  # the marker says seeded: an update or rollback never re-seeds
        self.assertFalse((data / "banks" / "cis-999--oral.json").exists())
        self.assertFalse((data / "banks" / "new-sample.json").exists())

    def test_clips_dir_override(self):
        self.set_env(SF_DATA_DIR=str(self.tmp / "data"))
        self.assertEqual(sf_paths.clips_dir(), (self.tmp / "data" / "clips").resolve())
        self.set_env(SF_CLIPS_DIR=str(self.tmp / "elsewhere"))
        self.assertEqual(sf_paths.paths().clips, (self.tmp / "elsewhere").resolve())

    def test_profiles_and_settings_file(self):
        root = make_root(self.tmp)
        (root / "config" / "sources.json").write_text("{}", encoding="utf-8")
        (root / "config" / "sources.box.json").write_text("{}", encoding="utf-8")
        self.set_env(SF_PROFILE="laptop8g")
        self.assertTrue(sf_paths.box_like())
        self.assertFalse(sf_paths.is_box())
        self.assertEqual(sf_paths.sources_path(root).name, "sources.json")
        self.set_env(SF_PROFILE="box")
        self.assertTrue(sf_paths.is_box())
        self.assertEqual(sf_paths.sources_path(root).name, "sources.box.json")
        (root / "config" / "sources.json").unlink()  # an export without the laptop's private settings file
        self.set_env(SF_PROFILE="laptop8g")
        self.assertEqual(sf_paths.sources_path(root).name, "sources.box.json")

    def test_governor_path(self):
        self.set_env(XDG_RUNTIME_DIR=str(self.tmp))
        self.assertEqual(sf_paths.governor_path(), self.tmp / "sprintforge" / "governor.json")
        self.set_env(SF_GOVERNOR_JSON=str(self.tmp / "g.json"))
        self.assertEqual(sf_paths.governor_path(), self.tmp / "g.json")

    def test_internal_secret_path_and_reading(self):
        self.assertIsNone(sf_paths.internal_secret_path())          # nothing names a place
        self.assertIsNone(sf_paths.read_internal_secret())
        self.set_env(XDG_RUNTIME_DIR=str(self.tmp))
        self.assertEqual(sf_paths.internal_secret_path(), self.tmp / "sprintforge" / "internal-secret")
        self.assertIsNone(sf_paths.read_internal_secret())          # the file is not there yet
        (self.tmp / "sprintforge").mkdir()
        (self.tmp / "sprintforge" / "internal-secret").write_text("abc123\n", encoding="utf-8")
        self.assertEqual(sf_paths.read_internal_secret(), "abc123")  # the newline is not part of it
        other = self.tmp / "other-secret"
        other.write_text("  \n", encoding="utf-8")
        self.set_env(SF_INTERNAL_SECRET_FILE=str(other))
        self.assertEqual(sf_paths.internal_secret_path(), other)     # SF_INTERNAL_SECRET_FILE wins
        self.assertIsNone(sf_paths.read_internal_secret())           # an empty file is no secret


class ClipIdTests(SFTestCase):
    def test_clip_id_is_stable_and_normalized(self):
        first = sf_paths.clip_id("What is a widget?", "am_michael")
        self.assertEqual(len(first), 20)
        self.assertEqual(first, sf_paths.clip_id("  What   is a\nwidget?  ", "am_michael"))
        # NFC: a decomposed accent hashes like the composed one
        self.assertEqual(sf_paths.clip_id("Caf" + "e" + chr(0x301) + " time.", "am_michael"), sf_paths.clip_id("Caf" + chr(0xE9) + " time.", "am_michael"))
        self.assertNotEqual(first, sf_paths.clip_id("What is a widget?", "af_heart"))
        self.assertNotEqual(first, sf_paths.clip_id("What is a widget?", "am_michael", engine="qwen3-tts"))
        self.assertNotEqual(first, sf_paths.clip_id("What is a widget?", "am_michael", model="other"))
        # the contract formula, spelled out: sha256(engine|voice|model|normalized text), first 20 hex characters
        import hashlib
        self.assertEqual(first, hashlib.sha256("kokoro|am_michael|kokoro-v1.0-int8|What is a widget?".encode()).hexdigest()[:20])
        self.assertEqual(first, "f9953e4bca603f194043")  # pinned: a change here orphans every rendered clip

    def test_voice_and_clip_ids_match_the_backend(self):
        """[A-Za-z0-9._-], 1 to 64 characters, no "..", no leading dot (contract section 7); one plain folder name."""
        good = ["am_michael", "aiden", "af_heart", "voice.v2", "Voice-1", "a.b.c", "x", "f9953e4bca603f194043", sf_paths.FILLER_CLIP, "_x", "-x", "a" * 64]
        bad = ["", ".", "..", ".hidden", "a..b", "..a", "a..", "../am_michael", "a/b", "a\\b", "a b", "a:b", "a\n", "café", "a" * 65]
        for pattern in (sf_paths.VOICE_ID, sf_paths.CLIP_ID):
            for value in good:
                self.assertIsNotNone(pattern.fullmatch(value), value)
            for value in bad:
                self.assertIsNone(pattern.fullmatch(value), repr(value))
        self.assertEqual(sf_paths.FILLER_CLIP, "filler-okay")     # the literal filler id, not a hash

    def test_clip_folder_accepts_a_dotted_voice_and_rejects_dot_tricks(self):
        self.set_env(SF_CLIPS_DIR=str(self.tmp))
        clip = sf_paths.clip_id("Hello there.", "voice.v2")
        (self.tmp / "voice.v2" / clip).mkdir(parents=True)
        (self.tmp / "voice.v2" / clip / "meta.json").write_text("{}", encoding="utf-8")
        self.assertEqual(sf_paths.clip_folder("voice.v2", clip), self.tmp.resolve() / "voice.v2" / clip)
        (self.tmp / "voice.v2" / "filler-okay").mkdir()
        (self.tmp / "voice.v2" / "filler-okay" / "meta.json").write_text("{}", encoding="utf-8")
        self.assertIsNotNone(sf_paths.clip_folder("voice.v2", sf_paths.FILLER_CLIP))
        for voice in ("..", ".hidden", "a..b", "voice.v2/.."):
            self.assertIsNone(sf_paths.clip_folder(voice, clip), voice)
        for bad_clip in ("..", ".x", "a..b", "../voice.v2"):
            self.assertIsNone(sf_paths.clip_folder("voice.v2", bad_clip), bad_clip)

    def test_clip_folder_needs_meta(self):
        self.set_env(SF_CLIPS_DIR=str(self.tmp))
        clip = sf_paths.clip_id("Hello there.", "am_michael")
        self.assertIsNone(sf_paths.clip_folder("am_michael", clip))
        (self.tmp / "am_michael" / clip).mkdir(parents=True)
        self.assertIsNone(sf_paths.clip_folder("am_michael", clip))  # no meta.json yet
        (self.tmp / "am_michael" / clip / "meta.json").write_text("{}", encoding="utf-8")
        self.assertEqual(sf_paths.clip_folder("am_michael", clip), self.tmp.resolve() / "am_michael" / clip)
        self.assertIsNone(sf_paths.clip_folder("../am_michael", clip))  # no path tricks
        self.assertIsNone(sf_paths.clip_folder("am_michael", "../x"))


class AtomicWriteTests(SFTestCase):
    """atomic_write_text: the whole text or the old file, never half of one, and no temporary file left behind."""

    def test_it_writes_the_text_and_replaces_an_older_file(self):
        target = self.tmp / "interview-config.json"
        sf_paths.atomic_write_text(target, '{"questions": 3}')
        self.assertEqual(target.read_text(encoding="utf-8"), '{"questions": 3}')
        sf_paths.atomic_write_text(target, '{"questions": 5, "name": "Ada Sämple"}')
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"questions": 5, "name": "Ada Sämple"})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["interview-config.json"])

    def test_a_failed_replace_keeps_the_old_file_and_leaves_no_temporary_file(self):
        target = self.tmp / "roster.json"
        target.write_text("the old content", encoding="utf-8")
        with mock.patch.object(sf_paths.os, "replace", side_effect=OSError("disk trouble")):
            with self.assertRaises(OSError):
                sf_paths.atomic_write_text(target, "the new content")
        self.assertEqual(target.read_text(encoding="utf-8"), "the old content")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["roster.json"])

    def test_a_failed_write_keeps_the_old_file_too(self):
        target = self.tmp / "bank.json"
        target.write_text("the old content", encoding="utf-8")
        with mock.patch.object(sf_paths.os, "fsync", side_effect=OSError("no space left on device")):
            with self.assertRaises(OSError):
                sf_paths.atomic_write_text(target, "x" * 10000)
        self.assertEqual(target.read_text(encoding="utf-8"), "the old content")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["bank.json"])

    def test_a_reader_holding_the_old_file_delays_the_swap_on_windows_only(self):
        """Windows refuses to replace a file another thread has open; the old in-place write never failed that
        way, so the swap is tried again. Elsewhere a PermissionError is a real error and is raised at once."""
        target = self.tmp / "interview-config.json"
        target.write_text("the old content", encoding="utf-8")
        real, calls = os.replace, []

        def busy_twice(source, destination):
            calls.append(1)
            if len(calls) <= 2:
                raise PermissionError(13, "The process cannot access the file because it is being used")
            return real(source, destination)
        with mock.patch.object(sf_paths.os, "replace", busy_twice), mock.patch.object(sf_paths.time, "sleep") as sleep, \
                mock.patch.object(sf_paths, "_WINDOWS", True):
            sf_paths.atomic_write_text(target, "the new content")
        self.assertEqual(target.read_text(encoding="utf-8"), "the new content")
        self.assertEqual((len(calls), sleep.call_count), (3, 2))
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["interview-config.json"])
        # a file that stays held: the error is raised after the last try, the old file is whole, no temporary file
        with mock.patch.object(sf_paths.os, "replace", side_effect=PermissionError(13, "held")) as held, \
                mock.patch.object(sf_paths.time, "sleep"), mock.patch.object(sf_paths, "_WINDOWS", True):
            with self.assertRaises(PermissionError):
                sf_paths.atomic_write_text(target, "never written")
        self.assertEqual(held.call_count, sf_paths.REPLACE_TRIES)
        self.assertEqual(target.read_text(encoding="utf-8"), "the new content")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["interview-config.json"])
        # not Windows: no second try
        with mock.patch.object(sf_paths.os, "replace", side_effect=PermissionError(13, "denied")) as once, \
                mock.patch.object(sf_paths, "_WINDOWS", False):
            with self.assertRaises(PermissionError):
                sf_paths.atomic_write_text(target, "never written")
        self.assertEqual(once.call_count, 1)

    def test_the_temporary_file_is_never_a_json_file(self):
        target = self.tmp / "20261111-100000-aabb.json"
        seen: list[str] = []
        real = os.replace

        def spy(source, destination):
            seen.append(Path(source).name)
            self.assertEqual(list(self.tmp.glob("*.json")), [])        # a sessions listing would not pick it up
            return real(source, destination)
        with mock.patch.object(sf_paths.os, "replace", spy):
            sf_paths.atomic_write_text(target, "{}")
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith(".20261111-100000-aabb.json.") and seen[0].endswith(".tmp"), seen)

    @unittest.skipUnless(os.name == "posix", "file permissions are POSIX only")
    def test_an_existing_file_keeps_its_mode(self):
        target = self.tmp / "courses.json"
        target.write_text("{}", encoding="utf-8")
        os.chmod(target, 0o640)
        sf_paths.atomic_write_text(target, '{"courses": []}')
        self.assertEqual(target.stat().st_mode & 0o777, 0o640)


class AtomicCallSiteTests(SFTestCase):
    """The settings files the app rewrites go through atomic_write_text: a write that fails keeps the old file."""

    def engine(self):
        from catalog import Catalog
        from interview import InterviewEngine
        root = make_root(self.tmp)
        self.events: list[tuple[str, dict]] = []
        log = lambda kind, data: self.events.append((kind, data))  # noqa: E731
        return InterviewEngine(root, mock.Mock(), mock.Mock(return_value=""), mock.Mock(), mock.Mock(), log,
                               Catalog(root, log), moves={"enabled": False}), root

    def test_a_failed_setup_save_keeps_the_saved_setup(self):
        engine, root = self.engine()
        before = (root / "runtime" / "interview-config.json").read_text(encoding="utf-8")
        with mock.patch.object(sf_paths.os, "replace", side_effect=OSError("disk trouble")):
            with self.assertRaises(OSError):
                engine.set_config({"questions": 2})
        self.assertEqual((root / "runtime" / "interview-config.json").read_text(encoding="utf-8"), before)
        self.assertEqual(sorted(p.name for p in (root / "runtime").iterdir() if p.is_file()), ["interview-config.json"])
        self.assertEqual(engine.set_config({"questions": 2})["questions"], 2)      # and a later save works

    def test_a_failed_bank_save_keeps_the_bank(self):
        engine, root = self.engine()
        path = root / "config" / "question-banks" / "cis-999--oral.json"
        before = path.read_text(encoding="utf-8")
        bank = json.loads(before)
        bank["questions"].append({"id": "q4", "text": "An invented fourth question?"})
        with mock.patch.object(sf_paths.os, "replace", side_effect=OSError("disk trouble")):
            with self.assertRaises(OSError):
                engine.save_bank(bank)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["cis-999--oral.json"])

    def test_class_list_and_attempts_go_through_the_atomic_write(self):
        engine, root = self.engine()
        with mock.patch("identity.atomic_write_text", wraps=sf_paths.atomic_write_text) as write:
            engine.class_lists.import_csv("cis-999", "c.csv", b"first_name,last_name,jac_number\nAda,Sample,000000002\n")
            engine.attempts.add("cis-999", "oral", "000000002", "20261111-100000-aabb")
        self.assertEqual([Path(call.args[0]).name for call in write.call_args_list], ["cis-999.json", "cis-999--oral.json"])
        self.assertEqual(sorted(p.name for p in (root / "runtime" / "rosters").iterdir()), ["cis-999.json"])
        self.assertEqual(engine.attempts.used("cis-999", "oral", "000000002"), 1)

    def test_a_corrupt_setup_file_is_logged_once_and_the_defaults_are_used(self):
        engine, root = self.engine()
        (root / "runtime" / "interview-config.json").write_text('{"course_id": "cis-999", "questi', encoding="utf-8")
        first, second = engine.get_config(), engine.get_config()
        self.assertEqual(first, second)
        self.assertEqual(first["questions"], 5)                                    # the default, not the saved 3
        self.assertEqual([kind for kind, _ in self.events if kind == "interview_config_unreadable"],
                         ["interview_config_unreadable"])
        self.assertEqual(dict(self.events)["interview_config_unreadable"], {"error_type": "JSONDecodeError"})

    def test_a_missing_setup_file_is_not_reported(self):
        engine, root = self.engine()
        (root / "runtime" / "interview-config.json").unlink()
        engine.get_config()
        self.assertEqual([kind for kind, _ in self.events if kind == "interview_config_unreadable"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
