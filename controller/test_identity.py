import json
import shutil
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from catalog import Catalog
from identity import ALREADY_TAKEN, GENERIC_MISMATCH, LOCKED_OUT, name_key, normalize_jac, parse_class_list
from interview import InterviewEngine, TIME_UP_LINE
from test_consent import acceptance

CSV = ("first_name,last_name,jac_number,preferred_name\r\n"
       "Test,Student,001234567,\r\n"
       "José,Martínez-Lopez,987654321,Joe\r\n"
       "Avery,O'Brien,000123456,\r\n").encode("utf-8")


class NormalizingTests(unittest.TestCase):
    def test_names_ignore_case_accents_spaces_and_punctuation(self):
        self.assertEqual(name_key("José"), name_key("jose"))
        self.assertEqual(name_key("O'Brien"), name_key("obrien"))
        self.assertEqual(name_key("Martínez-Lopez"), name_key("martinez lopez"))
        self.assertNotEqual(name_key("Jon"), name_key("John"))

    def test_jac_is_exactly_nine_digits_keeping_leading_zeros(self):
        self.assertEqual(normalize_jac("001 234-567"), "001234567")
        for bad in ("12345678", "1234567890", "12345678a", "", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_jac(bad)

    def test_class_list_csv_layouts(self):
        students, skipped = parse_class_list(CSV + b"Bad,Row,12345,\r\nDup,Licate,001234567,\r\n,NoFirst,111222333,\r\n")
        self.assertEqual([s["jac_number"] for s in students], ["001234567", "987654321", "000123456"])
        self.assertEqual([r["reason"] for r in skipped], ["JAC card number is not nine digits", "JAC card number already listed above", "missing first or last name"])
        canvas = b'\xef\xbb\xbfStudent,ID,SIS User ID\r\n"Student, Test",42,001234567\r\n'
        students, _ = parse_class_list(canvas)  # Canvas: "Last, First" and an Excel UTF-8 marker
        self.assertEqual((students[0]["first_name"], students[0]["last_name"]), ("Test", "Student"))
        with self.assertRaises(ValueError):
            parse_class_list(b"name only\r\nTest Student\r\n")


class CheckInTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        self.engine = InterviewEngine(self.root, Mock(), Mock(return_value="Follow-up?"), Mock(), Mock(), Mock(), Catalog(self.root, Mock()), moves={"enabled": False})
        config = self.engine.get_config()
        self.course, self.exam = config["course_id"], config["exam_id"]
        self.engine.class_lists.import_csv(self.course, "class.csv", CSV)
        self.engine.set_config({"identity_check": "class_list", "session_minutes": 30, "attempts_allowed": 1})

    def start(self, **student):
        details = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567", **student}
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), details)

    def test_match_is_case_insensitive_and_uses_class_list_spelling(self):
        state = self.start(first_name="  test ", last_name="STUDENT")
        session = self.engine.get(state["session_id"])
        self.assertEqual((session["student"]["first_name"], session["student"]["last_name"]), ("Test", "Student"))
        self.assertEqual(session["identity"]["method"], "class_list")
        self.assertIsNotNone(state["seconds_left"])

    def test_preferred_name_and_accents(self):
        state = self.start(first_name="joe", last_name="martinez lopez", jac_number="987-654-321")
        self.assertEqual(self.engine.get(state["session_id"])["student"]["first_name"], "José")

    def test_mismatch_gives_one_generic_message(self):
        for wrong in ({"last_name": "Other"}, {"jac_number": "999999999"}, {"first_name": "Avery"}):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "couldn't match"):
                self.start(**wrong)
        self.assertEqual(list(self.engine.session_dir.glob("*.json")), [])

    def test_lockout_after_repeated_misses(self):
        for _ in range(5):
            with self.assertRaises(ValueError):
                self.start(last_name="Wrong")
        with self.assertRaisesRegex(ValueError, "Too many tries"):
            self.start()  # even the right details wait out the lock

    def test_second_attempt_blocked_even_after_delete(self):
        first = self.start()["session_id"]
        self.engine.end(first)
        with self.assertRaisesRegex(ValueError, "already taken"):
            self.engine.check_student({"first_name": "Test", "last_name": "Student", "jac_number": "001234567"})
        self.engine.delete_session(first)
        with self.assertRaisesRegex(ValueError, "already taken"):
            self.start()

    def test_resume_within_time_then_time_up(self):
        first = self.start()
        check = self.engine.check_student({"first_name": "Test", "last_name": "Student", "jac_number": "001234567"})
        self.assertIsNotNone(check["resume"])
        again = self.start()
        self.assertTrue(again["resumed"])
        self.assertEqual(again["session_id"], first["session_id"])
        self.assertTrue(again["utterance"].startswith("Welcome back"))  # not the opening again
        # the clock runs from the first start: past the deadline the session closes and counts
        record = self.engine.get(first["session_id"])
        record["deadline"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="seconds")
        self.engine._save(record)
        state = self.engine.answer(first["session_id"], "My late answer")
        self.assertTrue(state["done"])
        self.assertEqual(state["utterance"], TIME_UP_LINE)
        self.assertEqual(self.engine.get(first["session_id"])["turns"][-2]["text"], "My late answer")  # the answer is kept
        with self.assertRaisesRegex(ValueError, "already taken"):
            self.start()

    def test_professor_retake(self):
        first = self.start()["session_id"]
        self.engine.end(first)
        counts = self.engine.allow_retake(first, "connection dropped")
        self.assertEqual((counts["used"], counts["allowed"]), (1, 2))
        second = self.start()["session_id"]
        self.assertNotEqual(first, second)

    def test_two_tabs_starting_at_once_get_one_session(self):
        results, errors = [], []
        self.engine._prewarm_priors = lambda *args: None  # no model calls; real threads below
        details = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}
        def go():
            try:
                results.append(self.engine.start(None, "", acceptance(), details)["session_id"])
            except ValueError as exc:
                errors.append(str(exc))
        threads = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(len(set(results)), 1)  # the second tab resumes the first one's session
        self.assertEqual(self.engine.attempts.used(self.course, self.exam, "001234567"), 1)

    def test_check_off_lets_anyone_practise(self):
        self.engine.set_config({"identity_check": "off"})
        state = self.start(first_name="Random", last_name="Person", jac_number="111111111")
        self.assertEqual(self.engine.get(state["session_id"])["identity"]["method"], "none")

    def test_no_class_list_explains_itself(self):
        self.engine.class_lists.delete(self.course)
        with self.assertRaisesRegex(ValueError, "no class list"):
            self.start()


if __name__ == "__main__":
    unittest.main()
