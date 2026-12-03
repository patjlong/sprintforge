"""Professor accounts in the gateway: each account sees only its own records (controller/ownership.py, 2026-11-10).

    py -3.12 controller/tests/test_gateway_scoping.py

The real gateway.Handler on an ephemeral loopback port, with a throwaway app root (sfenv.make_root), the box
profile and its internal secret. X-SF-Professor is what the edge sends: "account:<id>", "operator" or "none".
Account A (id 2) and account B (id 3) each own a course, its exam bank and a finished session; the sample course
and an old session have no owner, so they belong to the Duke test account (id 1, the legacy owner). Checked:
A cannot list or read B's sessions, transcripts, recordings, reports, banks, courses, materials or class lists,
and cannot change or delete them; the operator sees everything; unowned records go to Duke; new courses, exams,
banks and exam sessions record their owner; a request without the header (the team's own tools) is the
operator; on the laptop profile the header is ignored and everything is visible, as before. Invented data only.
"""
from __future__ import annotations

import http.client
import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase, make_root  # noqa: E402

import gateway  # noqa: E402
import ownership  # noqa: E402
from catalog import Catalog  # noqa: E402
from interview import InterviewEngine  # noqa: E402

SECRET = "scoping-secret-0123456789abcdef"  # gitleaks:allow synthetic test fixture
DUKE, A, B = 1, 2, 3
SESSIONS = {"20261110-090000-aaaa": A, "20261110-090000-bbbb": B, "20261001-090000-0000": None}
RID = "0123456789abcdef0123456789abcdef"     # a recording id


class ModelDown:
    model = "offline-test"

    def choice(self, *args, **kwargs):
        raise ConnectionError("no model in these tests")


class FakeGateway:
    def __init__(self, root: Path, box: bool) -> None:
        self.events: list = []
        log = lambda kind, data: self.events.append((kind, data))  # noqa: E731
        self.catalog = Catalog(root, log)
        self.interview = InterviewEngine(root, ModelDown(), mock.Mock(return_value=""), mock.Mock(), mock.Mock(), log,
                                         self.catalog, moves={"enabled": False})
        self.internal = gateway.InternalSecret(enabled=box)
        self.legacy_owner = lambda: DUKE
        self.session = mock.Mock()
        self.session.event = log
        self.route = mock.Mock()
        self.route.status.return_value = {"ok": False}
        self.route.last_host = None
        self.tts_model = self.asr_model = None
        self.current_voice, self.model, self.audio_transport = "am_michael", "offline-test", "backend"
        self.tts_config, self.asr_config = {"enabled": False}, {"enabled": False}
        self.backend_python = None

    def prewarm_bank(self):
        pass


def session_record(session_id: str, course: str, owner: int | None) -> dict:
    record = {"id": session_id, "created": "2026-11-10T09:00:00+00:00", "updated": "2026-11-10T09:10:00+00:00",
              "status": "done", "student_label": f"Invented Student {session_id[-4:]}",
              "student": {"first_name": "Invented", "last_name": "Student", "jac_number": "000000000"},
              "identity": {"method": "none"}, "consent": {"at": "2026-11-10T09:00:00Z", "audio_saved": False},
              "course": {"id": course, "title": course}, "exam": {"id": "oral", "title": "Oral"},
              "bank": {"id": f"{course}--oral", "title": "Oral", "mode": "oral_exam"},
              "settings": {"persona": "Professor Duke"}, "questions": [{"id": "q1", "text": "What is a widget?"}],
              "question_ids": ["q1"], "cursor": 1, "decisions": [], "professor_notes": "",
              "turns": [{"speaker": "avatar", "kind": "question", "text": "What is a widget?", "question_id": "q1"},
                        {"speaker": "student", "kind": "answer", "text": f"ANSWER-OF-{session_id}", "question_id": "q1",
                         "recording": {"id": RID}}]}
    if owner is not None:
        record["owner"] = owner
    return record


class ScopingTests(SFTestCase):
    box = True

    def setUp(self) -> None:
        super().setUp()
        if self.box:
            secret = self.tmp / "internal-secret"
            secret.write_text(SECRET, encoding="utf-8")
            self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(secret))
        self.set_env(SPRINTFORGE_RECORDINGS_ROOT=str(self.tmp / "recordings"))   # never the real recordings folder
        self.root = make_root(self.tmp)
        courses = json.loads((self.root / "config" / "courses.json").read_text(encoding="utf-8"))["courses"]
        for course_id, owner in (("a-course", A), ("b-course", B)):
            courses.append({"id": course_id, "title": course_id.upper(), "code": "", "sample": False, "owner": owner,
                            "exams": [{"id": "oral", "title": "Oral", "mode": "oral_exam", "bank_id": f"{course_id}--oral"}]})
            bank = {"id": f"{course_id}--oral", "title": "Oral", "mode": "oral_exam", "owner": owner,
                    "opening": "Hi. Let's begin.", "closing": "That's all. Thank you.",
                    "questions": [{"id": "q1", "text": f"QUESTION-OF-{course_id}"}]}
            (self.root / "config" / "question-banks" / f"{course_id}--oral.json").write_text(json.dumps(bank), encoding="utf-8")
        (self.root / "config" / "courses.json").write_text(json.dumps({"courses": courses}), encoding="utf-8")
        self.fake = FakeGateway(self.root, box=self.box)
        engine = self.fake.interview
        for session_id, owner in SESSIONS.items():
            course = {A: "a-course", B: "b-course", None: "cis-999"}[owner]
            (engine.session_dir / f"{session_id}.json").write_text(json.dumps(session_record(session_id, course, owner)),
                                                                   encoding="utf-8")
        from recordings import path_for
        self.assertTrue(str(engine.recording_dir).startswith(str(self.tmp)))
        for session_id in SESSIONS:
            target = path_for(engine.recording_dir, session_id, RID)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"RIFF" + bytes(40))
        self._handler = mock.patch.object(gateway.Handler, "gateway", self.fake, create=True)
        self._handler.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.no_prewarm = mock.patch.object(InterviewEngine, "_prewarm_priors", lambda *args: None)
        self.no_prewarm.start()

    def tearDown(self) -> None:
        self.no_prewarm.stop()
        self.server.shutdown()
        self.server.server_close()
        self._handler.stop()
        super().tearDown()

    def call(self, method: str, path: str, who: str | None, body: dict | None = None, raw: bytes | None = None):
        headers = {sf: v for sf, v in ((gateway.sf_paths.INTERNAL_HEADER, SECRET if self.box else None),
                                       (ownership.HEADER, who)) if v is not None}
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        kind = response.getheader("Content-Type", "")
        return response.status, (json.loads(payload) if "json" in kind else payload)

    def sessions(self, who: str | None) -> set[str]:
        status, body = self.call("GET", "/interview/sessions", who)
        self.assertEqual(status, 200, body)
        return {row["id"] for row in body["sessions"]}

    def courses(self, who: str | None) -> set[str]:
        status, body = self.call("GET", "/catalog/courses", who)
        self.assertEqual(status, 200, body)
        return {row["id"] for row in body["courses"]}

    def banks(self, who: str | None) -> set[str]:
        return {row["id"] for row in self.call("GET", "/interview/banks", who)[1]["banks"]}


class BoxScopingTests(ScopingTests):
    def test_lists_show_only_the_accounts_own_records(self):
        a, b, duke = f"account:{A}", f"account:{B}", f"account:{DUKE}"
        self.assertEqual(self.sessions(a), {"20261110-090000-aaaa"})
        self.assertEqual(self.sessions(b), {"20261110-090000-bbbb"})
        self.assertEqual(self.sessions(duke), {"20261001-090000-0000"})       # records without an owner are Duke's
        self.assertEqual(self.sessions("operator"), set(SESSIONS))
        self.assertEqual(self.sessions(None), set(SESSIONS))                  # the team's own tools: the operator
        self.assertEqual(self.sessions("none"), set())                        # a student route never sees any
        self.assertEqual(self.sessions("account:junk"), set())
        self.assertEqual(self.courses(a), {"a-course"})
        self.assertEqual(self.courses(duke), {"cis-999"})
        self.assertEqual(self.courses("operator"), {"cis-999", "a-course", "b-course"})
        self.assertEqual(self.banks(a), {"a-course--oral"})
        self.assertEqual(self.banks(duke), {"cis-999--oral"})
        self.assertEqual(self.banks("operator"), {"cis-999--oral", "a-course--oral", "b-course--oral"})

    def test_the_sessions_list_carries_the_servers_own_time(self):
        """The Sessions and Live tabs decide "left open" from each session's updated time, which this server wrote.
        They must compare it with this server's clock, not the professor laptop's, so the list says what time it is here."""
        import datetime
        status, body = self.call("GET", "/interview/sessions", "operator")
        self.assertEqual(status, 200, body)
        told = datetime.datetime.fromisoformat(body["now"])
        self.assertIsNotNone(told.tzinfo)
        self.assertLess(abs((datetime.datetime.now(datetime.timezone.utc) - told).total_seconds()), 30)

    def test_account_a_cannot_read_account_b_records(self):
        a, theirs = f"account:{A}", "20261110-090000-bbbb"
        for path in (f"/interview/session?id={theirs}", f"/interview/recording?session_id={theirs}&recording_id={RID}",
                     f"/interview/report?id={theirs}", f"/interview/report_page?id={theirs}",
                     f"/interview/report_question?id={theirs}&n=1", f"/interview/report_audio?id={theirs}",
                     f"/interview/report_material?id={theirs}&name=x", f"/interview/export?id={theirs}",
                     f"/interview/attempts?session_id={theirs}", "/interview/bank?id=b-course--oral",
                     "/catalog/materials?course=b-course&exam=oral", "/catalog/roster?course=b-course",
                     "/catalog/materials/drafts?course=b-course&exam=oral", "/catalog/roster?course=no-such-course"):
            status, body = self.call("GET", path, a)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"ANSWER-OF", json.dumps(body).encode() if isinstance(body, dict) else body, path)
        mine = "20261110-090000-aaaa"
        status, body = self.call("GET", f"/interview/session?id={mine}", a)
        self.assertEqual((status, body["turns"][1]["text"]), (200, f"ANSWER-OF-{mine}"))
        self.assertEqual(self.call("GET", f"/interview/export?id={mine}", a)[0], 200)
        self.assertEqual(self.call("GET", f"/interview/recording?session_id={mine}&recording_id={RID}", a)[0], 200)
        self.assertEqual(self.call("GET", "/interview/bank?id=a-course--oral", a)[0], 200)
        self.assertEqual(self.call("GET", "/catalog/materials?course=a-course&exam=oral", a)[0], 200)
        # the operator reads anyone's
        self.assertEqual(self.call("GET", f"/interview/session?id={theirs}", "operator")[0], 200)
        self.assertEqual(self.call("GET", "/interview/bank?id=b-course--oral", "operator")[0], 200)

    def test_account_a_cannot_change_or_delete_account_b_records(self):
        a, theirs = f"account:{A}", "20261110-090000-bbbb"
        engine = self.fake.interview
        for path, body in (("/interview/delete", {"session_id": theirs}),
                           ("/interview/notes", {"session_id": theirs, "notes": "A was here"}),
                           ("/interview/allow_retake", {"session_id": theirs}),
                           ("/interview/professor_end", {"session_id": theirs}),
                           ("/interview/attainment", {"session_id": theirs, "turn_index": 1}),
                           ("/catalog/course", {"id": "b-course", "title": "Taken over"}),
                           ("/catalog/roster/delete", {"course": "b-course"}),
                           ("/catalog/materials/draft-settings", {"course": "b-course", "exam": "oral", "settings": {}})):
            status, _ = self.call("POST", path, a, body)
            self.assertEqual(status, 404, path)
        status, _ = self.call("POST", "/catalog/exam", a, {"course_id": "b-course", "title": "Sneaky exam"})
        self.assertEqual(status, 400)                                     # looks like a missing course
        # B's exam bank answers exactly like an exam bank that does not exist
        theirs_bank = self.call("POST", "/interview/bank", a, {"id": "b-course--oral", "questions": [{"text": "A's question"}]})
        missing_bank = self.call("POST", "/interview/bank", a, {"id": "z-course--oral", "questions": [{"text": "A's question"}]})
        self.assertEqual(theirs_bank, missing_bank)
        self.assertEqual(theirs_bank[0], 400)
        for path in ("/catalog/roster/upload?course=b-course&name=x.csv", "/catalog/materials/upload?course=b-course&exam=oral&name=x.txt",
                     "/catalog/question-list/upload?course=b-course&exam=oral&name=x.txt"):
            self.assertEqual(self.call("POST", path, a, raw=b"first_name,last_name,jac_number\n")[0], 404, path)
        self.assertTrue((engine.session_dir / f"{theirs}.json").is_file())
        self.assertEqual(engine.get(theirs)["professor_notes"], "")
        self.assertEqual(engine.bank("b-course--oral")["questions"][0]["text"], "QUESTION-OF-b-course")
        self.assertEqual(self.fake.catalog.course("b-course")["title"], "B-COURSE")
        self.assertEqual([e["title"] for e in self.fake.catalog.course("b-course")["exams"]], ["Oral"])
        # the professor's End exam is a professor route: a student request (none) cannot use it on any session
        self.assertEqual(self.call("POST", "/interview/professor_end", "none", {"session_id": theirs})[0], 404)
        self.assertEqual(self.call("POST", "/interview/professor_end", f"account:{B}", {"session_id": theirs})[0], 200)
        # B can, and so can the operator
        self.assertEqual(self.call("POST", "/interview/notes", f"account:{B}", {"session_id": theirs, "notes": "mine"})[0], 200)
        self.assertEqual(self.call("POST", "/interview/delete", "operator", {"session_id": theirs})[0], 200)
        self.assertFalse((engine.session_dir / f"{theirs}.json").exists())

    def test_new_records_get_their_owner(self):
        a = f"account:{A}"
        status, course = self.call("POST", "/catalog/course", a, {"title": "Invented Course 101", "code": "INV 101"})
        self.assertEqual((status, course["owner"]), (200, A))
        status, exam = self.call("POST", "/catalog/exam", a, {"course_id": course["id"], "title": "Midterm talk"})
        self.assertEqual(status, 200, exam)
        bank = self.fake.interview.bank(exam["bank_id"])
        self.assertEqual(bank["owner"], A)
        self.assertIn(course["id"], self.courses(a))
        self.assertNotIn(course["id"], self.courses(f"account:{B}"))
        self.assertNotIn(exam["bank_id"], self.banks(f"account:{B}"))
        # saving the bank keeps its owner, whoever saves it
        saved = self.call("POST", "/interview/bank", "operator", {"id": exam["bank_id"], "questions": [{"text": "Q?"}]})[1]
        self.assertEqual(saved["owner"], A)
        # an account cannot plant a bank under an exam's name; an operator-made course has no owner (Duke's)
        self.assertEqual(self.call("POST", "/interview/bank", f"account:{B}",
                                   {"id": "c-course--oral", "questions": [{"text": "Q?"}]})[0], 400)
        made = self.call("POST", "/catalog/course", "operator", {"title": "Team course"})[1]
        self.assertNotIn("owner", made)
        self.assertIn(made["id"], self.courses(f"account:{DUKE}"))

    def test_two_accounts_can_use_the_same_course_title(self):
        a, b = f"account:{A}", f"account:{B}"
        status, mine = self.call("POST", "/catalog/course", a, {"title": "CS 101", "code": "CS 101"})
        self.assertEqual((status, mine["id"], mine["owner"]), (200, "cs-101", A))
        status, theirs = self.call("POST", "/catalog/course", b, {"title": "CS 101"})
        self.assertEqual((status, theirs["id"], theirs["owner"]), (200, "cs-101-2", B))   # not refused, not revealed
        self.assertEqual(self.courses(a) - {"a-course"}, {"cs-101"})
        self.assertEqual(self.courses(b) - {"b-course"}, {"cs-101-2"})
        # Add course again with the same title is the same course for each of them, as before
        self.assertEqual(self.call("POST", "/catalog/course", b, {"title": "CS 101", "code": "B2"})[1]["id"], "cs-101-2")
        self.assertEqual(self.call("POST", "/catalog/course", a, {"title": "CS 101", "code": "A2"})[1]["id"], "cs-101")
        self.assertEqual(self.fake.catalog.course("cs-101")["code"], "A2")
        self.assertEqual(self.fake.catalog.course("cs-101-2")["code"], "B2")
        # a sample course title (Duke's, no owner) is free to reuse too
        sample_title = self.fake.catalog.course("cis-999")["title"]
        status, copy = self.call("POST", "/catalog/course", a, {"title": sample_title})
        self.assertEqual(status, 200, copy)
        self.assertNotEqual(copy["id"], "cis-999")
        self.assertEqual(copy["owner"], A)
        self.assertNotIn("owner", self.fake.catalog.course("cis-999"))
        # each makes an exam in their own copy, with separate banks
        exam_a = self.call("POST", "/catalog/exam", a, {"course_id": "cs-101", "title": "Midterm"})[1]
        exam_b = self.call("POST", "/catalog/exam", b, {"course_id": "cs-101-2", "title": "Midterm"})[1]
        self.assertNotEqual(exam_a["bank_id"], exam_b["bank_id"])
        self.assertIn(exam_a["bank_id"], self.banks(a))
        self.assertNotIn(exam_a["bank_id"], self.banks(b))
        # a long title stays within the 48-character id
        long_title = "x" * 60
        self.call("POST", "/catalog/course", a, {"title": long_title})
        status, long_b = self.call("POST", "/catalog/course", b, {"title": long_title})
        self.assertEqual(status, 200)
        self.assertEqual(len(long_b["id"]), 48)
        self.assertTrue(long_b["id"].endswith("-2"))

    def test_two_exams_whose_ids_spell_the_same_bank_id_get_separate_banks(self):
        """Codex auth review 2026-11-10, finding 3: course a--b with exam c and course a with exam b--c both spelled
        bank a--b--c, and the second exam silently took over the first one's bank."""
        a, b = f"account:{A}", f"account:{B}"
        engine = self.fake.interview
        self.assertEqual(self.call("POST", "/catalog/course", a, {"id": "a--b", "title": "A's course"})[0], 200)
        status, exam_a = self.call("POST", "/catalog/exam", a, {"course_id": "a--b", "id": "c", "title": "A's exam"})
        self.assertEqual((status, exam_a["bank_id"]), (200, "a--b--c"))             # existing ids are made as before
        self.call("POST", "/interview/bank", a, {"id": "a--b--c", "questions": [{"text": "A-SECRET-QUESTION"}]})
        self.assertEqual(self.call("POST", "/catalog/course", b, {"id": "a", "title": "B's course"})[0], 200)
        status, exam_b = self.call("POST", "/catalog/exam", b, {"course_id": "a", "id": "b--c", "title": "B's exam"})
        self.assertEqual(status, 200, exam_b)
        self.assertNotEqual(exam_b["bank_id"], exam_a["bank_id"])
        self.assertRegex(exam_b["bank_id"], r"^[a-z0-9][a-z0-9-]{0,63}$")
        self.assertEqual(engine.bank(exam_b["bank_id"])["owner"], B)
        self.assertEqual(engine.bank("a--b--c")["owner"], A)
        status, result = self.call("POST", "/catalog/question-list/upload?course=a&exam=b--c&name=list.txt", b,
                                   raw=b"1. What is a gear ratio?\n2. What is torque?\n")
        self.assertEqual((status, result["added"]), (200, 2), result)
        self.assertNotIn("A-SECRET-QUESTION", json.dumps(result))
        self.assertEqual([q["text"] for q in engine.bank("a--b--c")["questions"]], ["A-SECRET-QUESTION"])
        self.assertIn(exam_b["bank_id"], self.banks(b))
        self.assertNotIn(exam_b["bank_id"], self.banks(a))

    def test_long_exam_ids_cut_to_the_same_bank_id_get_separate_banks(self):
        a = f"account:{A}"
        course = "x" * 48
        self.assertEqual(self.call("POST", "/catalog/course", a, {"id": course, "title": "Long"})[0], 200)
        first = self.call("POST", "/catalog/exam", a, {"course_id": course, "id": "y" * 20 + "1", "title": "One"})[1]
        second = self.call("POST", "/catalog/exam", a, {"course_id": course, "id": "y" * 20 + "2", "title": "Two"})[1]
        self.assertEqual(first["bank_id"], (course + "--" + "y" * 21)[:64])          # the first keeps the plain id
        self.assertNotEqual(first["bank_id"], second["bank_id"])
        for exam in (first, second):
            self.assertRegex(exam["bank_id"], r"^[a-z0-9][a-z0-9-]{0,63}$")
            self.assertEqual(self.fake.interview.bank(exam["bank_id"])["owner"], A)
        self.call("POST", "/interview/bank", a, {"id": first["bank_id"], "questions": [{"text": "ONLY-IN-ONE"}]})
        self.assertNotIn("ONLY-IN-ONE", json.dumps(self.fake.interview.bank(second["bank_id"])))

    def test_a_new_exam_takes_a_left_over_bank_only_from_its_own_owner(self):
        a = f"account:{A}"
        engine, bank_dir = self.fake.interview, self.fake.interview.bank_dir
        for bank_id, owner in (("a-course--final", A), ("a-course--quiz", B), ("a-course--lab", None)):
            bank = {"id": bank_id, "title": "Left over", "mode": "oral_exam", "questions": [{"id": "q1", "text": f"KEPT-{bank_id}"}],
                    **({"owner": owner} if owner is not None else {})}
            (bank_dir / f"{bank_id}.json").write_text(json.dumps(bank), encoding="utf-8")
        mine = self.call("POST", "/catalog/exam", a, {"course_id": "a-course", "id": "final", "title": "Final"})[1]
        self.assertEqual(mine["bank_id"], "a-course--final")                         # A's own left-over bank: as before
        self.assertEqual(engine.bank("a-course--final")["questions"][0]["text"], "KEPT-a-course--final")
        for exam_id in ("quiz", "lab"):                                              # B's, and an unowned (Duke's) one
            made = self.call("POST", "/catalog/exam", a, {"course_id": "a-course", "id": exam_id, "title": exam_id})[1]
            self.assertEqual(made["bank_id"], f"a-course--{exam_id}-2")
            self.assertEqual(engine.bank(made["bank_id"])["owner"], A)
            self.assertEqual(engine.bank(f"a-course--{exam_id}")["questions"][0]["text"], f"KEPT-a-course--{exam_id}")
        # the engine itself refuses to hand an existing bank to another owner, and still leaves the owner's alone
        with self.assertRaises(ValueError):
            engine.new_bank("a-course--oral", "Oral", "oral_exam", owner=B)
        with self.assertRaises(ValueError):
            engine.new_bank("a-course--oral", "Oral", "oral_exam")
        self.assertIsNone(engine.new_bank("a-course--oral", "Oral", "oral_exam", owner=A))
        self.assertEqual(engine.bank("a-course--oral")["questions"][0]["text"], "QUESTION-OF-a-course")

    def test_an_exam_that_points_at_another_accounts_bank_cannot_change_it(self):
        """Records made before the fix can still hold the collision: B's exam row names A's bank. Uploading a
        question list, or accepting drafted questions, checked only the course. Now the bank must be B's too."""
        b = f"account:{B}"
        engine = self.fake.interview
        path = self.root / "config" / "courses.json"
        courses = json.loads(path.read_text(encoding="utf-8"))["courses"]
        next(c for c in courses if c["id"] == "b-course")["exams"].append(
            {"id": "shared", "title": "Shared", "mode": "oral_exam", "bank_id": "a-course--oral"})
        path.write_text(json.dumps({"courses": courses}), encoding="utf-8")
        before = engine.bank("a-course--oral")
        upload = "/catalog/question-list/upload?course=b-course&exam=shared&name=list.txt"
        status, result = self.call("POST", upload, b, raw=b"1. What is a gear ratio?\n2. What is torque?\n")
        self.assertEqual((status, result), (404, {"error": "not found"}))
        for route, body in (("/catalog/materials/draft/decide", {"id": "d1", "action": "accept"}),
                            ("/catalog/materials/draft/accept-all", {}), ("/catalog/materials/draft", {}),
                            ("/catalog/materials/fill-board", {})):
            status, result = self.call("POST", route, b, {"course": "b-course", "exam": "shared", **body})
            self.assertEqual((status, result), (404, {"error": "not found"}), route)
        self.assertEqual(engine.bank("a-course--oral"), before)
        # B's own exam, A's own exam and the operator are not affected
        mine = "/catalog/question-list/upload?course=b-course&exam=oral&name=list.txt"
        self.assertEqual(self.call("POST", mine, b, raw=b"1. What is a gear ratio?\n")[0], 200)
        self.assertEqual(self.call("POST", "/catalog/materials/draft-settings", b,
                                   {"course": "b-course", "exam": "oral", "settings": {}})[0], 200)
        self.assertEqual(self.call("POST", "/catalog/question-list/upload?course=a-course&exam=oral&name=list.txt",
                                   f"account:{A}", raw=b"1. What is torque?\n")[0], 200)
        self.assertEqual(self.call("POST", upload, "operator", raw=b"1. What is a lever?\n")[0], 200)

    def test_a_standalone_bank_id_another_account_uses_gets_a_free_id(self):
        a, b = f"account:{A}", f"account:{B}"
        status, first = self.call("POST", "/interview/bank", a, {"id": "warmup", "questions": [{"text": "A-Q"}]})
        self.assertEqual((status, first["id"], first["owner"]), (200, "warmup", A))
        status, second = self.call("POST", "/interview/bank", b, {"id": "warmup", "questions": [{"text": "B-Q"}]})
        self.assertEqual((status, second["id"], second["owner"]), (200, "warmup-2", B))
        self.assertEqual(self.fake.interview.bank("warmup")["questions"][0]["text"], "A-Q")      # untouched
        self.assertIn("warmup", self.banks(a))
        self.assertNotIn("warmup", self.banks(b))
        self.assertIn("warmup-2", self.banks(b))
        # B saving its own bank keeps the id; A saving its own as well
        self.assertEqual(self.call("POST", "/interview/bank", b, {"id": "warmup-2", "questions": [{"text": "B2"}]})[1]["id"],
                         "warmup-2")
        self.assertEqual(self.call("POST", "/interview/bank", a, {"id": "warmup", "questions": [{"text": "A2"}]})[1]["id"],
                         "warmup")
        # a third account's copy skips both, and never overwrites an existing file
        status, third = self.call("POST", "/interview/bank", "account:7", {"id": "warmup", "questions": [{"text": "C"}]})
        self.assertEqual((status, third["id"]), (200, "warmup-3"))
        self.assertEqual(self.fake.interview.bank("warmup-2")["questions"][0]["text"], "B2")

    def test_an_exam_session_records_the_courses_owner(self):
        from test_consent import acceptance
        engine = self.fake.interview
        status, _ = self.call("POST", "/interview/config", f"account:{A}", {"course_id": "a-course", "exam_id": "oral",
                                                                           "identity_check": "off"})
        self.assertEqual(status, 200)
        started = engine.start(None, "", acceptance(), {"first_name": "Invented", "last_name": "Student",
                                                        "jac_number": "123456789"})
        engine.end(started["session_id"])
        self.assertEqual(engine.get(started["session_id"])["owner"], A)
        self.assertIn(started["session_id"], self.sessions(f"account:{A}"))
        self.assertNotIn(started["session_id"], self.sessions(f"account:{B}"))
        self.assertNotIn(started["session_id"], self.sessions(f"account:{DUKE}"))

    def test_the_shared_station_setup(self):
        # the active exam is Duke's sample course: A does not learn which one, and cannot change its settings
        status, config = self.call("GET", "/interview/config", f"account:{A}")
        self.assertEqual((status, config["course_id"], config["exam_id"], config["other_professor_active"]), (200, "", "", True))
        self.assertEqual(self.call("GET", "/interview/config", f"account:{DUKE}")[1]["course_id"], "cis-999")
        self.assertEqual(self.call("POST", "/interview/config", f"account:{A}", {"questions": 2})[0], 400)
        self.assertEqual(self.call("POST", "/interview/config", f"account:{A}", {"course_id": "b-course", "exam_id": "oral"})[0], 400)
        status, saved = self.call("POST", "/interview/config", f"account:{A}", {"course_id": "a-course", "exam_id": "oral"})
        self.assertEqual((status, saved["course_id"]), (200, "a-course"))
        self.assertEqual(self.call("POST", "/interview/config", f"account:{A}", {"questions": 2})[0], 200)
        self.assertEqual(self.call("GET", "/interview/config", "operator")[1]["course_id"], "a-course")

    def test_student_routes_are_unchanged(self):
        for who in ("none", None, f"account:{A}"):
            status, body = self.call("GET", "/interview/setup", who)
            self.assertEqual(status, 200, body)
            self.assertEqual(self.call("GET", "/health", who)[0], 200)

    def test_header_is_not_trusted_without_the_internal_secret(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        conn.request("GET", "/interview/sessions", headers={ownership.HEADER: "operator"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()


class LaptopScopingTests(ScopingTests):
    box = False

    def test_laptop_profile_ignores_the_header(self):
        for who in (f"account:{A}", "none", None, "operator"):
            self.assertEqual(self.sessions(who), set(SESSIONS), who)
            self.assertEqual(self.courses(who), {"cis-999", "a-course", "b-course"}, who)
        self.assertEqual(self.call("GET", "/interview/session?id=20261110-090000-bbbb", f"account:{A}")[0], 200)
        self.assertEqual(self.call("GET", "/interview/config", f"account:{A}")[1]["course_id"], "cis-999")


class PrincipalTests(unittest.TestCase):
    def test_parsing_and_ownership(self):
        legacy = lambda: 1  # noqa: E731
        self.assertEqual(ownership.principal("account:2", False, legacy), ownership.OPERATOR)
        self.assertEqual(ownership.principal(None, True, legacy), ownership.OPERATOR)
        self.assertEqual(ownership.principal(" operator ", True, legacy), ownership.OPERATOR)
        for value in ("none", "", "account:0", "account:-1", "account:2x", "Account:2", "account:12345678901"):
            self.assertEqual(ownership.principal(value, True, legacy), ownership.NOBODY, value)
        duke, ada = ownership.principal("account:1", True, legacy), ownership.principal("account:2", True, legacy)
        self.assertTrue(duke.owns(None) and duke.owns("") and duke.owns(1) and not duke.owns(2))
        self.assertTrue(ada.owns(2) and ada.owns("2") and not ada.owns(None) and not ada.owns(1) and not ada.owns("x"))
        self.assertFalse(ownership.NOBODY.owns(None))
        self.assertEqual((ada.new_owner, ownership.OPERATOR.new_owner), (2, None))
        # no account database: nobody gets the unowned records
        self.assertFalse(ownership.principal("account:1", True, lambda: None).owns(None))


if __name__ == "__main__":
    unittest.main()
