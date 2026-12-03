"""sprintforge backup and backup --restore (controller/sfctl.py; added 2026-11-11).

    py -3.12 controller/tests/test_backup.py

A throwaway data folder of invented files. The backup holds the database (copied with SQLite's backup API) and
data.tar.gz with sessions, class lists, attempts, question banks, courses.json and the saved setup, and nothing
else; the newest five backups are kept; a restore brings a deleted file and the database back and is refused while
the services run; and nothing the command prints holds a name from inside the files.

Not tested here: the POSIX mode bits (0700 folder, 0600 files) on Windows, and the real server's folder layout.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sqlite3
import sys
import tarfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase  # noqa: E402

import db  # noqa: E402
import sfctl  # noqa: E402

WHEN = datetime(2026, 11, 11, 15, 0, 0, tzinfo=timezone.utc)
SESSION = "20261111-100000-" + "ab" * 16
PRIVATE = ("Ada", "Sample", "000000002", "An invented answer", "Invented course")   # never in the command's output


class BackupTestCase(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.data = self.tmp / "home" / "data"
        self.set_env(SF_DATA_DIR=str(self.data), SF_HOME=str(self.tmp / "home"))
        for folder in ("sessions", "rosters", "attempts", "banks", "recordings", "avatars/mine", "materials", "clips",
                       "tts-cache"):
            (self.data / folder).mkdir(parents=True)
        files = {
            f"sessions/{SESSION}.json": json.dumps({"id": SESSION, "student_label": "Ada Sample",
                                                    "turns": [{"text": "An invented answer"}]}),
            f"sessions/{SESSION}.md": "# Ada Sample\nAn invented answer\n",
            "rosters/lab.json": json.dumps({"students": [{"first_name": "Ada", "last_name": "Sample", "jac_number": "000000002"}]}),
            "attempts/lab--oral.json": json.dumps({"students": {"000000002": {"sessions": [SESSION], "retakes": []}}}),
            "banks/lab--oral.json": json.dumps({"id": "lab--oral", "questions": [{"id": "q1", "text": "What is a widget?"}]}),
            "courses.json": json.dumps({"courses": [{"id": "lab", "title": "Invented course"}]}),
            "interview-config.json": json.dumps({"course_id": "lab", "exam_id": "oral"}),
            f"recordings/{SESSION}-{'c' * 32}.wav": "RIFF not really audio",
            "avatars/mine/avatar.json": "{}",
            "materials/notes.txt": "invented notes",
            "clips/clip.bin": "x",
            "tts-cache/line.wav": "x",
        }
        for name, text in files.items():
            (self.data / name).write_text(text, encoding="utf-8")
        db.migrate(self.data / "sprintforge.db")
        conn = db.connect(self.data / "sprintforge.db")
        conn.execute("INSERT INTO Course_T (CourseTitle, AppCourseKey) VALUES ('Invented course', 'lab')")
        conn.commit()
        conn.close()
        self.backups = self.tmp / "home" / "backups"

    def run_cmd(self, restore: str | None = None, running: bool = False, quarantine_newer: bool = False) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(sfctl, "services_running", return_value=running):
            code = sfctl.cmd_backup(argparse.Namespace(command="backup", restore=restore, quarantine_newer=quarantine_newer))
        return code, out.getvalue() + err.getvalue()

    def backup_now(self) -> Path:
        """A backup stamped with the real time, so files written by setUp are not newer than it."""
        return sfctl.make_backup(self.data, self.backups, datetime.now(timezone.utc))["path"]

    def make_newer(self, path: Path) -> None:
        later = path.stat().st_mtime + 3600
        os.utime(path, (later, later))

    def only_backup(self) -> Path:
        folders = sorted(self.backups.iterdir())
        self.assertEqual(len(folders), 1, folders)
        return folders[0]


class BackupTests(BackupTestCase):
    def test_a_backup_holds_the_database_and_the_professor_data_only(self):
        code, text = self.run_cmd()
        self.assertEqual(code, 0, text)
        folder = self.only_backup()
        self.assertRegex(folder.name, r"^\d{8}T\d{6}Z$")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["data.tar.gz", "sprintforge.db"])
        with tarfile.open(folder / "data.tar.gz") as tar:
            names = sorted(tar.getnames())
        self.assertEqual(names, ["attempts/lab--oral.json", "banks/lab--oral.json", "courses.json", "interview-config.json",
                                 "rosters/lab.json", f"sessions/{SESSION}.json", f"sessions/{SESSION}.md"])
        self.assertFalse([n for n in names if n.startswith(("recordings", "avatars", "materials", "clips", "tts-cache"))])
        copy = sqlite3.connect(folder / "sprintforge.db")
        self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(copy.execute("PRAGMA user_version").fetchone()[0], 4)
        self.assertEqual(copy.execute("SELECT AppCourseKey FROM Course_T").fetchall(), [("lab",)])
        copy.close()

    def test_the_output_is_a_path_a_count_and_a_size_and_no_name_from_the_files(self):
        code, text = self.run_cmd()
        self.assertEqual(code, 0, text)
        folder = self.only_backup()
        size = sum(p.stat().st_size for p in folder.iterdir())
        self.assertEqual(text.splitlines(), [f"backup written: {folder}",
                                             f"files: 8 (the database and 7 data files), bytes: {size}"])
        for private in (*PRIVATE, SESSION, "widget", "lab--oral"):
            self.assertNotIn(private, text)

    def test_the_database_is_copied_with_the_backup_api_never_as_a_file(self):
        with mock.patch.object(sfctl.shutil, "copy", side_effect=AssertionError("plain copy")), \
                mock.patch.object(sfctl.shutil, "copy2", side_effect=AssertionError("plain copy")), \
                mock.patch.object(sfctl.shutil, "copyfile", side_effect=AssertionError("plain copy")):
            done = sfctl.make_backup(self.data, self.backups, WHEN)
        self.assertEqual(done["path"], self.backups / "20261111T150000Z")
        self.assertEqual((done["files"], done["removed"]), (8, 0))
        # a writer that holds the database open in WAL mode does not stop a consistent copy
        writer = db.connect(self.data / "sprintforge.db")
        writer.execute("INSERT INTO Course_T (CourseTitle, AppCourseKey) VALUES ('Second invented course', 'lab2')")
        writer.commit()
        later = sfctl.make_backup(self.data, self.backups, WHEN + timedelta(seconds=1))
        writer.close()
        copy = sqlite3.connect(later["path"] / "sprintforge.db")
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM Course_T").fetchone()[0], 2)
        copy.close()

    def test_six_backups_leave_the_newest_five(self):
        (self.backups / "notes-not-a-backup").mkdir(parents=True)
        made = [sfctl.make_backup(self.data, self.backups, WHEN + timedelta(minutes=n)) for n in range(6)]
        self.assertEqual([m["removed"] for m in made], [0, 0, 0, 0, 0, 1])
        left = sorted(p.name for p in self.backups.iterdir())
        self.assertEqual(left, ["20261111T150100Z", "20261111T150200Z", "20261111T150300Z", "20261111T150400Z",
                                "20261111T150500Z", "notes-not-a-backup"])        # only backup folders are rotated

    def test_two_backups_in_one_second_and_a_missing_database_are_reported(self):
        sfctl.make_backup(self.data, self.backups, WHEN)
        with self.assertRaises(FileExistsError):
            sfctl.make_backup(self.data, self.backups, WHEN)
        (self.data / "sprintforge.db").unlink()
        code, text = self.run_cmd()
        self.assertEqual(code, 1)
        self.assertIn("nothing to back up", text)
        self.assertEqual(sorted(p.name for p in self.backups.iterdir()), ["20261111T150000Z"])   # no half backup

    def test_a_backup_is_refused_while_the_services_run_and_holds_the_startup_lock_for_its_whole_run(self):
        code, text = self.run_cmd(running=True)
        self.assertEqual(code, 1)
        self.assertIn("SprintForge is running", text)
        self.assertFalse(self.backups.exists())                 # nothing was written
        events = []

        @contextlib.contextmanager
        def lock(home):
            events.append("lock")
            yield
            events.append("unlock")

        real = sfctl.make_backup
        with mock.patch.object(sfctl.station_runtime, "startup_lock", lock), \
                mock.patch.object(sfctl, "services_running", side_effect=lambda: events.append("checked") or False), \
                mock.patch.object(sfctl, "make_backup", side_effect=lambda *a, **k: events.append("backup") or real(*a, **k)):
            self.assertEqual(sfctl.cmd_backup(argparse.Namespace(command="backup", restore=None)), 0)
        self.assertEqual(events, ["lock", "checked", "backup", "unlock"])

    def test_without_a_data_folder_the_command_refuses(self):
        del os.environ["SF_DATA_DIR"]
        code, text = self.run_cmd()
        self.assertEqual(code, 1)
        self.assertIn("SF_DATA_DIR is not set", text)
        self.assertFalse(self.backups.exists())

    @unittest.skipUnless(os.name == "posix", "file permissions are POSIX only")
    def test_the_backup_is_private(self):
        done = sfctl.make_backup(self.data, self.backups, WHEN)
        self.assertEqual(done["path"].stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.backups.stat().st_mode & 0o777, 0o700)
        for name in ("sprintforge.db", "data.tar.gz"):
            self.assertEqual((done["path"] / name).stat().st_mode & 0o777, 0o600)


class RestoreTests(BackupTestCase):
    def test_a_restore_brings_back_a_deleted_session_and_the_database(self):
        folder = self.backup_now()
        (self.data / "sessions" / f"{SESSION}.json").unlink()
        (self.data / "rosters" / "lab.json").write_text("{}", encoding="utf-8")
        conn = db.connect(self.data / "sprintforge.db")
        conn.execute("DELETE FROM Course_T")
        conn.commit()
        conn.close()
        code, text = self.run_cmd(restore=str(folder))
        self.assertEqual(code, 0, text)
        self.assertIn("restored 8 files", text)
        session = json.loads((self.data / "sessions" / f"{SESSION}.json").read_text(encoding="utf-8"))
        self.assertEqual(session["student_label"], "Ada Sample")
        self.assertEqual(json.loads((self.data / "rosters" / "lab.json").read_text(encoding="utf-8"))["students"][0]["jac_number"],
                         "000000002")
        conn = db.connect(self.data / "sprintforge.db")
        self.assertEqual([tuple(r) for r in conn.execute("SELECT AppCourseKey FROM Course_T")], [("lab",)])
        conn.close()
        self.assertEqual(db.check(self.data / "sprintforge.db"), [])
        self.assertFalse([p.name for p in self.data.rglob("*.restore.tmp")])
        for private in PRIVATE:
            self.assertNotIn(private, text)

    def newer_session(self) -> Path:
        path = self.data / "sessions" / "made-later.json"
        path.write_text("{}", encoding="utf-8")
        self.make_newer(path)
        return path

    def test_a_restore_refuses_when_sessions_are_newer_than_the_backup_and_changes_nothing(self):
        folder = self.backup_now()
        newer = self.newer_session()
        attempt = self.data / "attempts" / "lab--oral.json"
        self.make_newer(attempt)
        (self.data / "courses.json").write_text("changed", encoding="utf-8")
        code, text = self.run_cmd(restore=str(folder))
        self.assertEqual(code, 1)
        self.assertIn("2 session or attempt files are newer than this backup", text)
        self.assertIn("--quarantine-newer", text)
        self.assertNotIn("made-later", text)                                         # never a name from the data
        self.assertTrue(newer.is_file() and attempt.is_file())
        self.assertEqual((self.data / "courses.json").read_text(encoding="utf-8"), "changed")   # nothing was restored
        self.assertFalse((self.backups / "quarantine").exists())

    def test_quarantine_newer_moves_those_files_into_a_dated_folder_and_restores(self):
        folder = self.backup_now()
        newer = self.newer_session()
        (self.data / "courses.json").write_text("changed", encoding="utf-8")
        code, text = self.run_cmd(restore=str(folder), quarantine_newer=True)
        self.assertEqual(code, 0, text)
        self.assertIn("moved 1 newer session or attempt files", text)
        self.assertFalse(newer.exists())                                             # no longer active
        moved = list((self.backups / "quarantine").glob("*/sessions/made-later.json"))
        self.assertEqual(len(moved), 1)
        self.assertRegex(moved[0].parents[1].name, r"^\d{8}T\d{6}Z$")
        self.assertNotIn("made-later", text)
        self.assertEqual(json.loads((self.data / "courses.json").read_text(encoding="utf-8"))["courses"][0]["id"], "lab")
        self.assertTrue((self.data / "sessions" / f"{SESSION}.json").is_file())

    def test_a_restore_holds_the_startup_lock_while_it_checks_and_restores(self):
        folder = self.backup_now()
        events = []

        @contextlib.contextmanager
        def lock(home):
            events.append("lock")
            yield
            events.append("unlock")

        real = sfctl.restore_backup
        with mock.patch.object(sfctl.station_runtime, "startup_lock", lock), \
                mock.patch.object(sfctl, "services_running", side_effect=lambda: events.append("checked") or False), \
                mock.patch.object(sfctl, "restore_backup", side_effect=lambda *a, **k: events.append("restore") or real(*a, **k)):
            code = sfctl.cmd_backup(argparse.Namespace(command="backup", restore=str(folder), quarantine_newer=False))
        self.assertEqual((code, events), (0, ["lock", "checked", "restore", "unlock"]))

    def test_a_restore_is_refused_while_the_services_run(self):
        folder = sfctl.make_backup(self.data, self.backups, WHEN)["path"]
        (self.data / "sessions" / f"{SESSION}.json").unlink()
        code, text = self.run_cmd(restore=str(folder), running=True)
        self.assertEqual(code, 1)
        self.assertIn("SprintForge is running", text)
        self.assertFalse((self.data / "sessions" / f"{SESSION}.json").exists())    # nothing was restored

    def test_a_folder_that_lacks_either_file_is_refused(self):
        folder = sfctl.make_backup(self.data, self.backups, WHEN)["path"]
        for missing in ("sprintforge.db", "data.tar.gz"):
            with self.subTest(missing=missing):
                kept = (folder / missing).read_bytes()
                (folder / missing).unlink()
                (self.data / "courses.json").write_text("changed", encoding="utf-8")
                code, text = self.run_cmd(restore=str(folder))
                self.assertEqual(code, 1)
                self.assertIn(f"{missing} is missing", text)
                self.assertEqual((self.data / "courses.json").read_text(encoding="utf-8"), "changed")
                (folder / missing).write_bytes(kept)
        code, text = self.run_cmd(restore=str(self.tmp / "no-such-folder"))
        self.assertEqual(code, 1)

    def test_an_archive_entry_outside_the_backup_folders_restores_nothing(self):
        folder = sfctl.make_backup(self.data, self.backups, WHEN)["path"]
        for bad in ("../escape.json", "recordings/x.wav", "sessions", "other.json"):
            with self.subTest(bad=bad):
                with tarfile.open(folder / "data.tar.gz", "w:gz") as tar:
                    info = tarfile.TarInfo(bad)
                    info.size = 2
                    tar.addfile(info, io.BytesIO(b"{}"))
                (self.data / "courses.json").write_text("changed", encoding="utf-8")
                code, text = self.run_cmd(restore=str(folder))
                self.assertEqual(code, 1)
                self.assertIn("does not belong in a backup", text)
                self.assertEqual((self.data / "courses.json").read_text(encoding="utf-8"), "changed")
                self.assertFalse((self.tmp / "home" / "escape.json").exists())

    def test_the_command_is_wired_into_the_cli(self):
        for argv, restore in ((["backup"], None), (["backup", "--restore", "some-folder"], "some-folder")):
            with mock.patch.object(sfctl, "box_only", return_value=None), mock.patch.object(sfctl, "setup_env"), \
                    mock.patch.object(sfctl, "supervisor_found", return_value=None), \
                    mock.patch.object(sfctl, "cmd_backup", return_value=0) as handler:
                self.assertEqual(sfctl.main(argv), 0)
            self.assertEqual(handler.call_args[0][0].restore, restore)


if __name__ == "__main__":
    unittest.main()
