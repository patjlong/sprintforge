import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from catalog import Catalog
from interview import InterviewEngine
from test_consent import acceptance

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}


class SessionDetailsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        self.engine = InterviewEngine(self.root, Mock(), Mock(return_value="Follow-up?"), Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})

    def tearDown(self):
        self.folder.cleanup()

    def start(self):
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), STUDENT)["session_id"]

    def test_identity_saved_listed_and_exported_with_leading_zeros(self):
        session_id = self.start()
        self.assertEqual(self.engine.get(session_id)["student"], STUDENT)
        self.assertEqual(self.engine.list_sessions()[0]["student"], STUDENT)
        self.assertIn("001234567", self.engine.export_markdown(session_id))

    def test_invalid_jac_or_names_rejected(self):
        for jac in ["12345678", "1234567890", "abcdefghi", "１２３４５６７８９", 123456789]:
            with self.subTest(jac=jac), self.assertRaises(ValueError):
                self.engine.validate_student({**STUDENT, "jac_number": jac})
        with self.assertRaises(ValueError):
            self.engine.validate_student({**STUDENT, "first_name": " "})

    def test_delete_only_selected_session_and_prevent_resume(self):
        target = self.start()
        other = self.start()
        self.engine.delete_session(target)
        self.assertFalse(self.engine._path(target).exists())
        self.assertFalse(self.engine._path(target).with_suffix('.md').exists())
        self.assertTrue(self.engine._path(other).exists())
        with self.assertRaises(FileNotFoundError):
            self.engine.answer(target, "Another answer")

    def test_invalid_delete_cannot_escape_session_folder(self):
        target = self.start()
        with self.assertRaises(ValueError):
            self.engine.delete_session('../../config/courses')
        self.assertTrue(self.engine._path(target).exists())

    def test_legacy_session_still_lists(self):
        session_id = self.start()
        record = self.engine.get(session_id)
        record.pop('student')
        self.engine._save(record)
        self.assertIsNone(self.engine.list_sessions()[0]['student'])


if __name__ == '__main__':
    unittest.main()
