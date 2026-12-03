"""The student picks the course and exam (2026-11-11). The station still has one saved Setup; a student may take
any exam that is open to students, and the session then runs that exam with the settings the exam carries (its
preset in courses.json), the saved Setup's value for everything else, under the owner of that exam's course and
checked against that course's class list. The exam saved in Setup runs exactly as saved. Invented names only."""
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import gateway
from catalog import Catalog
from identity import GENERIC_MISMATCH
from interview import NOT_OPEN, InterviewEngine
from test_consent import acceptance
from test_http_api import FakeGateway

STUDENT = {"first_name": "Robin", "last_name": "Example", "jac_number": "001234567"}
INTERVIEW = {"course_id": "demo-exams", "exam_id": "interview"}
CSV = "first_name,last_name,jac_number\r\nRobin,Example,001234567\r\n".encode("utf-8")
OTHER_CSV = "first_name,last_name,jac_number\r\nSam,Sample,222333444\r\n".encode("utf-8")


def add_course(root: Path, course: dict, banks: dict[str, int]) -> None:
    """Add one course to the temp folder's courses.json and write a bank with n easy questions per bank id."""
    path = root / "config" / "courses.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["courses"].append(course)
    path.write_text(json.dumps(stored), encoding="utf-8")
    for bank_id, count in banks.items():
        bank = {"id": bank_id, "title": bank_id, "mode": "oral_exam", "opening": "Hello.", "closing": "Goodbye.",
                "questions": [{"id": f"q{n}", "text": f"What is {n} plus {n}?", "hidden": False} for n in range(1, count + 1)]}
        (root / "config" / "question-banks" / f"{bank_id}.json").write_text(json.dumps(bank), encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        add_course(self.root, {"id": "invented-101", "title": "Invented 101", "code": "INV 101", "owner": 7, "exams": [
            {"id": "plain", "title": "Plain exam", "mode": "oral_exam", "bank_id": "invented-101--plain"},
            {"id": "empty", "title": "Empty exam", "mode": "oral_exam", "bank_id": "invented-101--empty"},
            {"id": "closed", "title": "Closed exam", "mode": "oral_exam", "bank_id": "invented-101--plain",
             "open_to_students": False}]}, {"invented-101--plain": 2, "invented-101--empty": 0})
        add_course(self.root, {"id": "tucked-away", "title": "Tucked away", "hidden": True, "exams": [
            {"id": "quiet", "title": "Quiet exam", "mode": "oral_exam", "bank_id": "tucked-away--quiet"}]},
                   {"tucked-away--quiet": 2})
        self.engine = InterviewEngine(self.root, Mock(), Mock(return_value="Follow-up?"), Mock(), Mock(), Mock(),
                                      Catalog(self.root, Mock()), moves={"enabled": False})

    def start(self, exam=None, student=None, **kwargs):
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), dict(student or STUDENT), exam=exam, **kwargs)


class ListTests(Base):
    def test_lists_open_exams_with_course_title_mode_and_question_count(self):
        listed = self.engine.student_exams()
        rows = {(e["course_id"], e["exam_id"]): e for e in listed["exams"]}
        interview = rows[("demo-exams", "interview")]
        self.assertEqual(interview["course_title"], "Demo exams (easy questions)")
        self.assertEqual(interview["exam_title"], "Interview: hands-free, follow-ups from the question bank")
        self.assertEqual((interview["mode"], interview["mode_label"], interview["answer_style"], interview["questions"]),
                         ("interview", "Interview", "hands_free", 4))
        self.assertEqual(rows[("invented-101", "plain")]["questions"], 2)      # never more than the exam can ask
        self.assertNotIn("preset", interview)
        self.assertNotIn("owner", interview)

    def test_leaves_out_an_exam_with_no_questions_a_closed_exam_and_a_hidden_course(self):
        ids = {(e["course_id"], e["exam_id"]) for e in self.engine.student_exams()["exams"]}
        self.assertIn(("invented-101", "plain"), ids)
        for missing in (("invented-101", "empty"), ("invented-101", "closed"), ("tucked-away", "quiet")):
            self.assertNotIn(missing, ids)

    def test_the_saved_setup_is_marked_as_the_current_exam(self):
        listed = self.engine.student_exams()
        station = self.engine.get_config()
        self.assertEqual(listed["current"], {"course_id": station["course_id"], "exam_id": station["exam_id"]})
        self.assertEqual([(e["course_id"], e["exam_id"]) for e in listed["exams"] if e["current"]],
                         [(station["course_id"], station["exam_id"])])


class ChosenExamTests(Base):
    def test_a_chosen_exam_runs_with_its_own_preset(self):
        self.engine.set_config({"answer_style": "hold", "questions": 2, "redos_allowed": 3, "session_minutes": 45})
        setup = self.engine.setup(choice=INTERVIEW)
        self.assertEqual((setup["exam"]["id"], setup["mode"]["id"], setup["answer_style"], setup["questions"],
                          setup["session_minutes"], setup["redos_allowed"]), ("interview", "interview", "hands_free", 4, 20, 1))
        state = self.start(exam=INTERVIEW, setup_revision=setup["revision"])
        session = self.engine.get(state["session_id"])
        self.assertEqual((session["course"]["id"], session["exam"]["id"], session["bank"]["id"]),
                         ("demo-exams", "interview", "demo-exams--interview"))
        self.assertEqual(session["settings"]["answer_style"], "hands_free")
        self.assertEqual(session["settings"]["questions"], 4)
        self.assertEqual(session["time_allowed_minutes"], 20)
        self.assertEqual(self.engine.get_config()["answer_style"], "hold")       # the saved Setup is not changed

    def test_an_exam_without_a_preset_falls_back_to_the_saved_setup(self):
        self.engine.set_config({"answer_style": "hands_free", "redos_allowed": 2, "session_minutes": 45,
                                "show_transcript_to_student": True, "mode": "interview"})
        state = self.start(exam={"course_id": "invented-101", "exam_id": "plain"})
        session = self.engine.get(state["session_id"])
        self.assertEqual(session["exam"]["id"], "plain")
        self.assertEqual(session["mode"]["id"], "oral_exam")                    # the exam's own mode
        self.assertEqual((session["settings"]["answer_style"], session["settings"]["redos_allowed"],
                          session["settings"]["show_transcript_to_student"], session["time_allowed_minutes"]),
                         ("hands_free", 2, True, 45))

    def test_no_choice_and_the_saved_exam_run_exactly_as_saved(self):
        self.engine.set_config({**INTERVIEW, "answer_style": "hold", "redos_allowed": 3})
        plain = self.engine.setup()
        self.assertEqual(self.engine.setup(choice=INTERVIEW), plain)
        self.assertEqual((plain["answer_style"], plain["redos_allowed"]), ("hold", 3))
        session = self.engine.get(self.start()["session_id"])
        self.assertEqual((session["exam"]["id"], session["settings"]["answer_style"]), ("interview", "hold"))

    def test_an_unknown_or_unusable_exam_is_refused_in_plain_words(self):
        for bad in ({"course_id": "nowhere", "exam_id": "nothing"}, {"course_id": "invented-101", "exam_id": "empty"},
                    {"course_id": "invented-101", "exam_id": "closed"}, {"course_id": "tucked-away", "exam_id": "quiet"},
                    {"course_id": "demo-exams"}, "interview", ["demo-exams", "interview"]):
            with self.subTest(bad=bad):
                for call in (lambda: self.engine.setup(choice=bad), lambda: self.start(exam=bad),
                             lambda: self.engine.check_student(dict(STUDENT), bad)):
                    with self.assertRaises(ValueError) as caught:
                        call()
                    self.assertEqual(str(caught.exception), NOT_OPEN)
        self.assertEqual(self.engine.list_sessions(), [])

    def test_a_revision_for_another_exam_is_refused(self):
        revision = self.engine.setup()["revision"]
        with self.assertRaisesRegex(ValueError, "changed this exam setup"):
            self.start(exam=INTERVIEW, setup_revision=revision)

    def test_the_session_is_recorded_under_the_owner_of_the_chosen_course(self):
        theirs = self.engine.get(self.start(exam={"course_id": "invented-101", "exam_id": "plain"})["session_id"])
        self.assertEqual(theirs["owner"], 7)
        unowned = self.engine.get(self.start(exam=INTERVIEW)["session_id"])
        self.assertNotIn("owner", unowned)                                      # a sample course: the legacy owner
        rows = {row["id"]: row for row in self.engine.list_sessions()}
        self.assertEqual(rows[theirs["id"]].get("owner"), 7)
        self.assertNotIn("owner", rows[unowned["id"]])

    def test_check_in_uses_the_class_list_of_the_chosen_course(self):
        station = self.engine.get_config()
        self.engine.class_lists.import_csv(station["course_id"], "other.csv", OTHER_CSV)
        self.engine.class_lists.import_csv("invented-101", "class.csv", CSV)
        self.engine.set_config({"identity_check": "class_list"})
        chosen = {"course_id": "invented-101", "exam_id": "plain"}
        with self.assertRaisesRegex(ValueError, GENERIC_MISMATCH):              # not on the saved Setup's class list
            self.engine.check_student(dict(STUDENT))
        self.assertEqual(self.engine.check_student(dict(STUDENT), chosen)["checked"], "class_list")
        session = self.engine.get(self.start(exam=chosen)["session_id"])
        self.assertEqual(session["identity"]["course_id"], "invented-101")
        self.assertEqual(len(self.engine.attempts.record("invented-101", "plain", STUDENT["jac_number"])["sessions"]), 1)
        with self.assertRaisesRegex(ValueError, GENERIC_MISMATCH):              # and the other way round
            self.engine.check_student({"first_name": "Sam", "last_name": "Sample", "jac_number": "222333444"}, chosen)

    def test_the_setup_self_test_is_unchanged(self):
        duke = {"id": "prof_duke", "name": "Professor Duke"}     # this folder has no Professor Duke, the server does
        with patch.object(self.engine.catalog, "avatar", return_value=duke), patch("interview.threading.Thread.start"):
            setup = self.engine.setup(selftest=True)
            state = self.engine.start_selftest(None, acceptance())
        self.assertEqual((setup["course"]["id"], setup["exam"]["id"], setup["questions"]), ("setup-selftest", "setup-selftest", 3))
        session = self.engine.get(state["session_id"])
        self.assertTrue(session["selftest"])
        self.assertEqual(session["exam"]["id"], "setup-selftest")


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", cls.root / "config")
        cls.fake = FakeGateway(cls.root)
        cls.previous = getattr(gateway.Handler, "gateway", None)
        gateway.Handler.gateway = cls.fake
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.no_prewarm = patch.object(InterviewEngine, "_prewarm_priors", lambda *args: None)
        cls.no_prewarm.start()

    @classmethod
    def tearDownClass(cls):
        cls.no_prewarm.stop()
        cls.server.shutdown()
        cls.server.server_close()
        gateway.Handler.gateway = cls.previous
        cls.folder.cleanup()

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None)
        response = conn.getresponse()
        data = json.loads(response.read().decode("utf-8"))
        conn.close()
        return response.status, data

    def test_the_list_the_chosen_setup_and_the_start_over_http(self):
        status, listed = self.call("GET", "/interview/exams")
        self.assertEqual(status, 200)
        self.assertIn(("demo-exams", "interview"), {(e["course_id"], e["exam_id"]) for e in listed["exams"]})
        status, setup = self.call("GET", "/interview/setup?course=demo-exams&exam=interview")
        self.assertEqual((status, setup["exam"]["id"], setup["answer_style"]), (200, "interview", "hands_free"))
        status, plain = self.call("GET", "/interview/setup")
        self.assertEqual((status, plain["exam"]["id"]), (200, self.fake.interview.get_config()["exam_id"]))
        status, check = self.call("POST", "/interview/check_student", {"student": STUDENT, "exam": INTERVIEW})
        self.assertEqual((status, check["ok"]), (200, True))
        status, state = self.call("POST", "/interview/start", {"student": STUDENT, "consent": acceptance(), "exam": INTERVIEW,
                                                               "setup_revision": setup["revision"]})
        self.assertEqual(status, 200, state)
        self.assertEqual(self.fake.interview.get(state["session_id"])["exam"]["id"], "interview")

    def test_a_bad_exam_is_a_400_in_plain_words(self):
        for status, body in (self.call("GET", "/interview/setup?course=nowhere&exam=nothing"),
                             self.call("GET", "/interview/setup?exam=interview"),
                             self.call("POST", "/interview/check_student", {"student": STUDENT, "exam": {"course_id": "x", "exam_id": "y"}}),
                             self.call("POST", "/interview/start", {"student": STUDENT, "consent": acceptance(),
                                                                    "exam": {"course_id": "x", "exam_id": "y"}})):
            self.assertEqual((status, body.get("error")), (400, NOT_OPEN))


if __name__ == "__main__":
    unittest.main()
