"""Desktop entries are regenerated after an update and never embed a sign-in credential."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sfsetup import desktop


class DesktopEntryTests(unittest.TestCase):
    def test_entries_use_current_wrapper_and_leave_existing_user_files_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            desk = home / "My Desktop"
            desk.mkdir()
            existing = desk / "course-notes.txt"
            existing.write_text("keep this")
            ctx = mock.Mock(dry=False)
            ctx.opts.no_systemd = False
            ctx.paths.bin = str(home / "Sprint Forge" / "bin")
            ctx.paths.root = str(home / "Sprint Forge")
            ctx.paths.app_current = str(home / "Sprint Forge" / "app" / "current")
            ctx.mkdir.side_effect = lambda p: Path(p).mkdir(parents=True, exist_ok=True)
            ctx.write.side_effect = lambda p, text, mode, **kw: Path(p).write_text(text, encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home / "data"), "DISPLAY": ":test"}), \
                 mock.patch.object(desktop, "desktop_dir", return_value=str(desk)), \
                 mock.patch.object(desktop.shutil, "which", return_value=None):
                paths = desktop.install(ctx)
                self.assertEqual(len(paths), 4)
                for p in paths:
                    text = Path(p).read_text()
                    self.assertIn('sfctl" app --', text)
                    self.assertNotIn("token", text)
                desktop.install(ctx)
                self.assertEqual(existing.read_text(), "keep this")
                self.assertEqual(len(list(desk.glob("*.desktop"))), 2)

    def test_exec_escapes_percent_and_shell_characters_without_invoking_a_shell(self):
        value = desktop.exec_arg('/home/team 100%/$draft`/"bin"/sfctl')
        self.assertIn("100%%", value)
        self.assertIn("\\\\$draft", value)
        self.assertIn('\\\\"bin', value)


if __name__ == "__main__":
    unittest.main()
