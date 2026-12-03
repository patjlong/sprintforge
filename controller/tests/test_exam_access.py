"""The Exams tab's "Open to students" switch (2026-11-11): POST /catalog/exam/open writes "open_to_students" on one
exam in courses.json, checked like every other course edit (ownership.py). The owner can toggle it, another account
gets 404 like a missing course, and the students' list (GET /interview/exams) follows the switch. An exam without
the field stays open. Real gateway.Handler on a loopback port, box profile, invented data only.

    py -3.12 controller/tests/test_exam_access.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gateway_scoping import A, B, DUKE, ScopingTests  # noqa: E402


class OpenToStudentsTests(ScopingTests):
    box = True

    def listed(self) -> set[tuple[str, str]]:
        status, body = self.call("GET", "/interview/exams", "none")
        self.assertEqual(status, 200, body)
        return {(row["course_id"], row["exam_id"]) for row in body["exams"]}

    def stored_exam(self, course_id: str) -> dict:
        courses = json.loads((self.root / "config" / "courses.json").read_text(encoding="utf-8"))["courses"]
        return next(c for c in courses if c["id"] == course_id)["exams"][0]

    def test_an_exam_without_the_field_is_open(self):
        self.assertNotIn("open_to_students", self.stored_exam("a-course"))
        self.assertIn(("a-course", "oral"), self.listed())

    def test_the_owner_can_close_and_reopen_an_exam_and_the_student_list_follows(self):
        status, exam = self.call("POST", "/catalog/exam/open", f"account:{A}",
                                 {"course_id": "a-course", "exam_id": "oral", "open_to_students": False})
        self.assertEqual((status, exam["open_to_students"]), (200, False))
        self.assertIs(self.stored_exam("a-course")["open_to_students"], False)
        self.assertNotIn(("a-course", "oral"), self.listed())
        self.assertIn(("b-course", "oral"), self.listed())                     # other exams are untouched
        status, courses = self.call("GET", "/catalog/courses", f"account:{A}")
        self.assertIs(next(c for c in courses["courses"] if c["id"] == "a-course")["exams"][0]["open_to_students"], False)
        status, exam = self.call("POST", "/catalog/exam/open", f"account:{A}",
                                 {"course_id": "a-course", "exam_id": "oral", "open_to_students": True})
        self.assertEqual((status, exam["open_to_students"]), (200, True))
        self.assertIn(("a-course", "oral"), self.listed())

    def test_another_account_cannot_toggle_it(self):
        for who in (f"account:{B}", f"account:{DUKE}", "none"):
            status, body = self.call("POST", "/catalog/exam/open", who,
                                     {"course_id": "a-course", "exam_id": "oral", "open_to_students": False})
            self.assertEqual(status, 404, (who, body))
        self.assertNotIn("open_to_students", self.stored_exam("a-course"))
        self.assertIn(("a-course", "oral"), self.listed())

    def test_a_missing_exam_or_a_value_that_is_not_true_or_false_is_refused(self):
        self.assertEqual(self.call("POST", "/catalog/exam/open", f"account:{A}",
                                   {"course_id": "a-course", "exam_id": "nothing", "open_to_students": False})[0], 400)
        self.assertEqual(self.call("POST", "/catalog/exam/open", f"account:{A}",
                                   {"course_id": "a-course", "exam_id": "oral", "open_to_students": "no"})[0], 400)
        self.assertEqual(self.call("POST", "/catalog/exam/open", f"account:{A}",
                                   {"course_id": "nowhere", "exam_id": "oral", "open_to_students": False})[0], 404)
        self.assertIn(("a-course", "oral"), self.listed())

    def test_the_operator_can_toggle_any_course(self):
        status, _ = self.call("POST", "/catalog/exam/open", "operator",
                              {"course_id": "b-course", "exam_id": "oral", "open_to_students": False})
        self.assertEqual(status, 200)
        self.assertNotIn(("b-course", "oral"), self.listed())


if __name__ == "__main__":
    unittest.main()
