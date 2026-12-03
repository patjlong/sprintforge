import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from consent import DOCUMENT, validate_consent
from catalog import Catalog
from interview import InterviewEngine


def acceptance():
    return {"document_version": DOCUMENT["version"], "information_accepted": True,
            "start_confirmed": True, "information_accepted_at": "2026-10-13T14:00:00Z",
            "typed_name": "Synthetic Student", "age_attested": True}


class ConsentTests(unittest.TestCase):
    def test_signature_and_age_are_required_before_session_capture(self):
        for change in ({'typed_name':''},{'typed_name':'A'},{'age_attested':False}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                validate_consent({**acceptance(),**change})

    def test_signature_and_exact_text_hash_are_saved(self):
        result=validate_consent(acceptance())
        self.assertEqual(result['typed_name'],'Synthetic Student')
        self.assertEqual(result['document_sha256'],DOCUMENT['sha256'])
        self.assertEqual(result['identity_method'],'entered_details_only')

    def test_single_checkbox_and_missing_steps_are_rejected(self):
        for value in [True, False, None, {}, {**acceptance(), "information_accepted": False},
                      {**acceptance(), "start_confirmed": False}, {**acceptance(), "start_confirmed": "true"}]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_consent(value)

    def test_old_document_requires_new_review(self):
        with self.assertRaisesRegex(ValueError, "changed"):
            validate_consent({**acceptance(), "document_version": "old"})

    def test_invalid_acceptance_time_rejected(self):
        for value in [None, "invalid", "2026-10-13T14:00:00"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_consent({**acceptance(), "information_accepted_at": value})

    def test_invalid_consent_cannot_create_exam(self):
        engine = InterviewEngine.__new__(InterviewEngine)
        with self.assertRaises(ValueError):
            engine.start(None, "Test", True)

    def test_session_keeps_both_steps_and_exact_notice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(Path(__file__).resolve().parents[1] / "config", root / "config")
            catalog = Catalog(root, Mock())
            engine = InterviewEngine(root, Mock(), Mock(return_value="Follow-up?"), Mock(), Mock(), Mock(), catalog, moves={"enabled": False})
            with patch("interview.threading.Thread.start"):
                state = engine.start(None, "Synthetic consent test", acceptance(), {"first_name": "Synthetic", "last_name": "Consent", "jac_number": "000000001"})
            record = json.loads((root / "runtime/interview-sessions" / (state["session_id"] + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(record["student_label"], "Synthetic Consent")
            self.assertTrue(record["consent"]["information_accepted"])
            self.assertTrue(record["consent"]["start_confirmed"])
            self.assertEqual(record["consent"]["document_text"], DOCUMENT["text"])
            self.assertEqual(record["consent"]["document_version"], DOCUMENT["version"])
            self.assertTrue(record["consent"]["audio_saved"])
            self.assertIn("confirmed_at", record["consent"])


if __name__ == '__main__':
    unittest.main()
