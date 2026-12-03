"""Index cards mode: 25 face-down cards, the student flips any card, answers it and one follow-up, then picks again.

Run from the controller folder:  python -m unittest test_index_cards
"""
import io
import json
import shutil
import tempfile
import threading
import unittest
import http.client
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import gateway
import question_drafts
import question_list
from catalog import Catalog
from interview import BOARD_SIZE, NOT_FLIPPED, PICK_LINE, InterviewEngine
from test_consent import acceptance
from test_http_api import FakeGateway, ModelDown

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}


def guide_docx(paragraphs):
    """A minimal Word file: one paragraph per line, the way a professor's study guide arrives."""
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{p}</w:t></w:r></w:p>" for p in paragraphs)
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                               '<Default Extension="xml" ContentType="application/xml"/>'
                               '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                             f"<w:body>{body}</w:body></w:document>",
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return out.getvalue()


class BoardFixture(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        self.catalog = Catalog(self.root, Mock())
        self.generate = Mock(return_value="What would change if the system had ten times the users?")
        self.engine = InterviewEngine(self.root, ModelDown(), self.generate, Mock(), Mock(), Mock(), self.catalog, moves={"enabled": False})
        self.bank_id = self.engine.setup()["exam"]["bank_id"]

    def tearDown(self):
        self.folder.cleanup()

    def cards_mode(self, questions=25, per_session=3, order="in_order"):
        bank = self.engine.bank(self.bank_id)
        bank["questions"] = [{"id": f"c{i}", "topic": f"Topic {i % 5}", "text": f"Card question number {i}, explain it?",
                              **({"follow_up": f"Written follow-up for card {i}?"} if i % 2 else {})} for i in range(1, questions + 1)]
        self.engine.save_bank(bank)
        self.engine.set_config({"mode": "index_cards", "questions": per_session, "question_order": order})

    def start(self):
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), STUDENT)

    def dealt(self, sid, follow_up):
        """The table place (0 based) of a card whose question has, or has not, a written follow-up, and that question."""
        session = self.engine.get(sid)
        for index, question_id in enumerate(session["question_ids"]):
            question = next(q for q in session["questions"] if q["id"] == question_id)
            if bool(question.get("follow_up")) == follow_up:
                return index, question
        raise AssertionError("no such card")


class IndexCardEngineTests(BoardFixture):
    def test_mode_is_offered(self):
        self.assertIn({"id": "index_cards", "label": "Index cards", "ready": True}, self.engine.catalog_modes())

    def test_board_starts_face_down_and_invites_a_pick(self):
        self.cards_mode()
        state = self.start()
        board = state["board"]
        self.assertEqual(len(board["cards"]), BOARD_SIZE)
        self.assertTrue(board["choosing"])
        self.assertEqual((board["answered"], board["target"], board["current"]), (0, 3, None))
        self.assertTrue(all(card == {"number": i + 1, "state": "down"} for i, card in enumerate(board["cards"])))
        self.assertIn("25 index cards", state["utterance"])
        self.assertNotIn("Card question", state["utterance"])     # no question is read before a card is flipped
        self.assertEqual((state["question_number"], state["question_total"]), (1, 3))

    def test_flip_answer_follow_up_then_pick_again(self):
        self.cards_mode()
        sid = self.start()["session_id"]
        place, question = self.dealt(sid, follow_up=True)
        flipped = self.engine.flip(sid, place)
        self.assertEqual(flipped["utterance"], question["text"])
        self.assertEqual(flipped["board"]["cards"][place]["state"], "current")
        self.assertEqual(flipped["board"]["cards"][place]["text"], question["text"])
        self.assertFalse(flipped["board"]["choosing"])
        after = self.engine.answer(sid, "It means the system keeps working when parts fail, like a backup server.")
        self.assertEqual(after["utterance"], question["follow_up"])            # the card's own follow-up
        self.assertEqual(after["board"]["cards"][place]["follow_up"], question["follow_up"])   # shown on the card too
        self.assertNotIn("follow_up", flipped["board"]["cards"][place])                       # not before it is asked
        self.assertFalse(after["board"]["choosing"])
        back = self.engine.answer(sid, "Users would still be able to log in from the second server.")
        self.assertTrue(back["board"]["choosing"])
        self.assertEqual(back["utterance"], PICK_LINE)
        self.assertEqual(back["board"]["cards"][place]["state"], "done")
        self.assertEqual((back["board"]["answered"], back["question_number"]), (1, 2))

    def test_follow_up_is_written_by_the_model_when_the_card_has_none(self):
        self.cards_mode()
        sid = self.start()["session_id"]
        self.engine.flip(sid, self.dealt(sid, follow_up=False)[0])
        after = self.engine.answer(sid, "A functional requirement says what the system must do for a user.")
        self.assertEqual(after["utterance"], "What would change if the system had ten times the users?")

    def test_exam_ends_after_the_cards_to_answer(self):
        self.cards_mode(per_session=2)
        sid = self.start()["session_id"]
        for card in (3, 10):
            self.engine.flip(sid, card)
            self.engine.answer(sid, "Some answer about the card topic with detail.")
            state = self.engine.answer(sid, "More detail about the same answer.")
        self.assertTrue(state["done"])
        session = self.engine.get(sid)
        self.assertEqual(session["ended"]["reason"], "All cards answered.")
        self.assertEqual([f["card"] for f in session["board"]["flips"]], [4, 11])
        self.assertIn("turned over in this order (table places, counted from the top left): 4, 11", self.engine.export_markdown(sid))

    def test_cards_are_dealt_in_random_places_every_session(self):
        self.cards_mode(order="in_order")                          # even with the professor's "in order" setting
        bank_order = [q["id"] for q in self.engine.bank(self.bank_id)["questions"]]
        deals = []
        # a stand-in shuffle that always gives the same, visibly different order (z to a), however often it runs
        with patch("interview.random.shuffle", side_effect=lambda items: items.sort(key=lambda q: q["id"], reverse=True)) as shuffle:
            deals.append(self.engine.get(self.start()["session_id"])["question_ids"])
        self.assertTrue(shuffle.called)
        self.assertEqual(deals[0], sorted(bank_order, reverse=True))
        self.assertNotEqual(deals[0], bank_order)
        self.assertEqual(sorted(deals[0]), sorted(bank_order))      # every question is on the table once

    def test_more_than_25_keeps_high_priority_questions_on_the_table(self):
        self.cards_mode(questions=30)
        bank = self.engine.bank(self.bank_id)
        for question in bank["questions"][25:]:
            question["priority"] = "high"
        self.engine.save_bank(bank)
        ids = self.engine.get(self.start()["session_id"])["question_ids"]
        self.assertEqual(len(ids), 25)
        self.assertTrue({"c26", "c27", "c28", "c29", "c30"} <= set(ids))

    def test_skipping_a_card_moves_on_without_a_follow_up(self):
        self.cards_mode()
        sid = self.start()["session_id"]
        self.engine.flip(sid, 0)
        state = self.engine.answer(sid, "Skip")
        self.assertTrue(state["board"]["choosing"])
        self.assertEqual(state["board"]["cards"][0]["state"], "done")

    def test_repeat_on_a_card_says_the_question_once(self):
        self.cards_mode()
        sid = self.start()["session_id"]
        place, question = self.dealt(sid, follow_up=True)
        self.engine.flip(sid, place)
        self.assertEqual(self.engine.repeat(sid)["utterance"], question["text"])   # not the question twice
        self.assertEqual(self.engine.reconnect(sid, 7)["utterance"], question["text"])

    def test_guards(self):
        self.cards_mode()
        sid = self.start()["session_id"]
        with self.assertRaisesRegex(ValueError, NOT_FLIPPED):
            self.engine.answer(sid, "An answer before any card is flipped.")
        for bad in (-1, 25, "3", None, 2.0):
            with self.subTest(card=bad), self.assertRaises(ValueError):
                self.engine.flip(sid, bad)
        self.engine.flip(sid, 4)
        self.assertEqual(self.engine.flip(sid, 4)["board"]["current"], 5)     # a double click is harmless
        with self.assertRaisesRegex(ValueError, "Finish the card"):
            self.engine.flip(sid, 5)
        self.engine.answer(sid, "Skip")
        with self.assertRaisesRegex(ValueError, "already done"):
            self.engine.flip(sid, 4)

    def test_repeat_and_resume_between_cards_ask_for_a_card(self):
        self.cards_mode()
        self.engine.set_config({"identity_check": "class_list"})
        self.engine.class_lists.import_csv(self.engine.get_config()["course_id"], "class.csv",
                                           b"first_name,last_name,jac_number\r\nTest,Student,001234567\r\n")
        sid = self.start()["session_id"]
        self.engine.flip(sid, 2)
        self.engine.answer(sid, "Skip")
        self.assertEqual(self.engine.repeat(sid)["utterance"], "Pick any card that is still face down.")
        resumed = self.start()
        self.assertTrue(resumed["resumed"])
        self.assertEqual(resumed["utterance"], "Welcome back. Here is where we left off. Pick any card that is still face down.")

    def test_a_short_list_makes_a_smaller_table(self):
        self.cards_mode(questions=9, per_session=20)
        setup = self.engine.setup()
        self.assertEqual((setup["board_size"], setup["board_missing"]), (9, 16))
        state = self.start()
        self.assertEqual(len(state["board"]["cards"]), 9)
        self.assertEqual(state["board"]["target"], 9)
        self.assertIn("9 index cards", state["utterance"])

    def test_cards_to_answer_never_exceed_the_table(self):
        self.cards_mode(questions=40, per_session=30)
        self.assertEqual(self.engine.setup()["questions"], 25)
        self.assertEqual(self.start()["board"]["target"], 25)

    def test_other_modes_are_unchanged(self):
        state = self.start()
        self.assertNotIn("board", state)
        self.assertNotIn("board_size", self.engine.setup())
        first = self.engine.get(state["session_id"])["questions"][0]["text"]
        self.assertTrue(state["utterance"].endswith(first))
        self.assertNotIn("index cards", state["utterance"])


class QuestionListTests(BoardFixture):
    def test_text_list_with_numbers_follow_ups_and_topics(self):
        found = question_list.parse("guide.txt", (
            "CIS 454 Study Guide\n\n# Requirements\n"
            "1. What is the difference between a functional and a nonfunctional requirement?\n"
            "Follow-up: Give one example of each.\n"
            "2) Name three ways to gather requirements from a client\n\n"
            "# Modeling\n- What does an activity diagram show?\n"
            "Remember to study chapter 4.\n").encode())
        questions = found["questions"]
        self.assertEqual([q["text"] for q in questions], [
            "What is the difference between a functional and a nonfunctional requirement?",
            "Name three ways to gather requirements from a client", "What does an activity diagram show?"])
        self.assertEqual(questions[0]["follow_up"], "Give one example of each.")
        self.assertEqual([q.get("topic") for q in questions], ["Requirements", "Requirements", "Modeling"])
        self.assertIn("CIS 454 Study Guide", found["skipped"])

    def test_csv_with_and_without_a_header(self):
        with_header = question_list.parse("list.csv", b"topic,question,follow up\nUML,What is a use case diagram for?,Who are the actors?\n")
        self.assertEqual(with_header["questions"], [{"topic": "UML", "text": "What is a use case diagram for?", "follow_up": "Who are the actors?"}])
        plain = question_list.parse("list.csv", b"Explain normalization in your own words,Why does it matter?\n")
        self.assertEqual(plain["questions"][0]["follow_up"], "Why does it matter?")

    def test_word_study_guide(self):
        data = guide_docx(["Exam 2 study guide", "1. Explain what a primary key is and why it matters.",
                           "2. What is a foreign key used for?", "Follow up: What happens when it points at nothing?"])
        found = question_list.parse("Study guide.docx", data)
        self.assertEqual(len(found["questions"]), 2)
        self.assertEqual(found["questions"][1]["follow_up"], "What happens when it points at nothing?")

    def test_import_skips_duplicates_and_respects_the_limit(self):
        bank = self.engine.bank(self.bank_id)
        existing = bank["questions"][0]["text"]
        found = [{"text": existing}, {"text": "A brand new question about systems?", "follow_up": "Why?"}]
        result = question_list.import_into(bank, found, self.engine.save_bank, "guide.txt")
        self.assertEqual((result["added"], result["duplicates"]), (1, 1))
        added = self.engine.bank(self.bank_id)["questions"][-1]
        self.assertEqual((added["origin"], added["follow_up_mode"], added["source"]), ("professor", "written", {"file": "guide.txt"}))
        many = [{"text": f"Generated list question number {i}?"} for i in range(80)]
        result = question_list.import_into(self.engine.bank(self.bank_id), many, self.engine.save_bank, "big.txt")
        self.assertEqual(len(self.engine.bank(self.bank_id)["questions"]), 60)
        self.assertGreater(result["over_limit"], 0)

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "Upload the question list"):
            question_list.parse("guide.exe", b"x")
        with self.assertRaisesRegex(ValueError, "No questions were found"):
            question_list.parse("guide.txt", b"Read chapter four.\nStudy hard.\n")


class ProfessorStyleTests(unittest.TestCase):
    """Drafted questions are written, and checked, to read like the professor's own (question_drafts.style_profile)."""

    QUESTIONS = [
        {"topic": "Requirements", "text": "What is a functional requirement?", "follow_up": "Can you give me one example?"},
        {"topic": "Requirements", "text": "What is a nonfunctional requirement?"},
        {"topic": "Use cases", "text": "What is an actor in a use case?", "follow_up": "Can an actor be another system?"},
        {"topic": "Modeling", "text": "What does a class diagram show?"},
        {"topic": "Drafted", "text": "Explain in detail every step of the long drafted process that the material describes.",
         "origin": "materials"},
    ]

    def test_profile_is_measured_from_the_professors_own_questions(self):
        style = question_drafts.style_profile(self.QUESTIONS)
        self.assertEqual(len(style["examples"]), 4)                     # the drafted question is not an example
        self.assertEqual(style["examples"][:3], ["What is a functional requirement?", "What is an actor in a use case?",
                                                  "What does a class diagram show?"])   # one per topic first
        self.assertEqual((style["question_mark"], style["openers"][0], style["words_max"]), (1.0, "what", 8))
        self.assertEqual(style["follow_ups"], ["Can you give me one example?", "Can an actor be another system?"])
        self.assertIsNone(question_drafts.style_profile([]))

    def test_prompt_shows_the_examples_and_the_rules(self):
        style = question_drafts.style_profile(self.QUESTIONS)
        candidate = {"type": "define", "difficulty": "core", "file": "notes.md", "where": "Cohesion", "text": "Cohesion is how closely parts belong."}
        prompt = question_drafts.build_prompt([("S1", candidate)], question_drafts.DEFAULTS, style)
        self.assertIn("same style as these questions the professor wrote", prompt)
        self.assertIn("- What is an actor in a use case?", prompt)
        self.assertIn("never more than 12", prompt)
        self.assertIn("ending in a question mark", prompt)
        self.assertIn("Can an actor be another system?", prompt)
        self.assertNotIn("professor wrote", question_drafts.build_prompt([("S1", candidate)], question_drafts.DEFAULTS))

    def test_drafts_that_do_not_fit_are_dropped(self):
        style = question_drafts.style_profile(self.QUESTIONS)
        batch = {"S1": {"type": "define", "difficulty": "core", "file": "n.md", "where": "Cohesion",
                        "text": "Cohesion is how closely the parts of a module belong together."}}
        settings = question_drafts.normalize_settings({"follow_up": False, "strong_points": False})
        reply = lambda q: json.dumps({"questions": [{"section": "S1", "question": q}]})   # noqa: E731
        kept, _ = question_drafts.validate_drafts(reply("What is cohesion in a module?"), batch, settings, style)
        self.assertEqual(len(kept), 1)
        for text, why in (("Explain what cohesion means for the parts of a module.", "not phrased as a question"),
                          ("What is cohesion and how closely do the parts of a module belong together in a well designed system?",
                           "much longer")):
            dropped, problems = question_drafts.validate_drafts(reply(text), batch, settings, style)
            self.assertEqual(dropped, [])
            self.assertTrue(any(why in p for p in problems), problems)


class IndexCardHttpTests(BoardFixture):
    """The student and professor pages' calls, through the real gateway handler."""

    def setUp(self):
        super().setUp()
        self.fake = FakeGateway(self.root)
        self.fake.catalog, self.fake.interview = self.catalog, self.engine
        self.fake.route = Mock()
        self.fake.route.chat.side_effect = ConnectionError("model is down")
        gateway.Handler.gateway = self.fake
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def call(self, method, path, body=None, raw=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        data = raw if raw is not None else json.dumps(body or {}).encode()
        connection.request(method, path, body=data if method == "POST" else None, headers={"X-SprintForge": "1"})
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b"{}")

    def test_flip_route(self):
        self.cards_mode()
        sid = self.start()["session_id"]
        status, state = self.call("POST", "/interview/flip", {"session_id": sid, "card": 12})
        self.assertEqual(status, 200)
        self.assertEqual(state["board"]["current"], 12)
        self.assertEqual(self.call("POST", "/interview/flip", {"session_id": sid, "card": "12"})[0], 400)
        self.assertEqual(self.call("POST", "/interview/flip", {"session_id": sid, "card": 40})[0], 400)

    def test_question_list_upload_route(self):
        self.cards_mode(questions=3)
        course, exam = self.engine.get_config()["course_id"], self.engine.get_config()["exam_id"]
        status, result = self.call("POST", f"/catalog/question-list/upload?course={course}&exam={exam}&name=guide.txt",
                                   raw=b"1. What is a data flow diagram?\n2. What is a context diagram?\n")
        self.assertEqual(status, 200)
        self.assertEqual((result["found"], result["added"], result["visible"]), (2, 2, 5))
        self.assertEqual(self.call("POST", f"/catalog/question-list/upload?course={course}&exam={exam}&name=guide.exe", raw=b"x")[0], 400)

    def test_fill_board_drafts_only_and_accept_all(self):
        self.cards_mode(questions=20)
        config = self.engine.get_config()
        course, exam = config["course_id"], config["exam_id"]
        self.catalog.store_material(course, exam, "Study guide.md",
                                    b"# Topic 1\n\nCohesion is how closely the parts of a module belong together.\n\n"
                                    b"# Topic 2\n\nCoupling is how much one module depends on another module.\n")
        status, result = self.call("POST", "/catalog/materials/fill-board", {"course": course, "exam": exam})
        self.assertEqual(status, 200)
        self.assertEqual(result["missing"], 5)
        self.assertEqual(result["settings"]["count"], 5)
        self.assertIn("Topic 1", result["settings"]["focus"])       # leans toward the professor's own topics
        self.assertEqual(len(self.engine.bank(self.engine.setup()["exam"]["bank_id"])["questions"]), 20)  # nothing added yet
        self.assertFalse(result["model"]["ok"])                    # the model is down here: topics come back instead
        status, accepted = self.call("POST", "/catalog/materials/draft/accept-all", {"course": course, "exam": exam})
        self.assertEqual((status, accepted["accepted"]), (200, 0))

    def test_fill_board_writes_in_the_professors_style(self):
        self.cards_mode(questions=20)
        config = self.engine.get_config()
        self.catalog.store_material(config["course_id"], config["exam_id"], "Study guide.md",
                                    b"# Cohesion\n\nCohesion is how closely the parts of a module belong together.\n")
        prompts = []

        def chat(body, **_):
            prompts.append(body["messages"][1]["content"])
            return {"message": {"content": json.dumps({"questions": [{"section": "S1", "question": "What does cohesion mean for a module?",
                                                                      "follow_up": "Why does it matter?",
                                                                      "strong_answer": ["parts of a module belong together"]}]})}}, "laptop"
        self.fake.route.chat.side_effect = chat
        status, result = self.call("POST", "/catalog/materials/fill-board", {"course": config["course_id"], "exam": config["exam_id"]})
        self.assertEqual(status, 200)
        self.assertGreater(result["style_examples"], 0)
        self.assertIn("same style as these questions the professor wrote", prompts[0])
        self.assertIn("Card question number 1, explain it?", prompts[0])           # one of the professor's own questions
        self.assertEqual(result["drafts"][0]["question"], "What does cohesion mean for a module?")

    def test_a_whole_exam_the_way_the_student_page_runs_it(self):
        """Setup, start, then flip, answer and follow-up for every card, over HTTP, until the exam ends."""
        self.cards_mode(questions=12, per_session=3)
        status, setup = self.call("GET", "/interview/setup")
        self.assertEqual((status, setup["mode"]["id"], setup["board_size"], setup["board_missing"], setup["questions"]),
                         (200, "index_cards", 12, 13, 3))
        status, state = self.call("POST", "/interview/start", {"backend_session": None, "student_label": "", "consent": acceptance(),
                                                               "student": STUDENT, "setup_revision": setup["revision"]})
        self.assertEqual(status, 200)
        sid = state["session_id"]
        self.assertEqual(self.call("POST", "/interview/answer", {"session_id": sid, "text": "Too early"})[0], 400)
        seen = set()
        for turn in range(3):
            place = next(c["number"] for c in state["board"]["cards"] if c["state"] == "down")
            status, state = self.call("POST", "/interview/flip", {"session_id": sid, "card": place})
            self.assertEqual(status, 200)
            question = state["board"]["cards"][place - 1]["text"]
            self.assertNotIn(question, seen)
            seen.add(question)
            self.assertEqual(state["utterance"], question)
            status, state = self.call("POST", "/interview/answer", {"session_id": sid, "text": "An answer with some real detail in it."})
            self.assertTrue(state["board"]["cards"][place - 1].get("follow_up"))
            status, state = self.call("POST", "/interview/answer", {"session_id": sid, "text": "More detail for the follow-up."})
            self.assertEqual(state["board"]["answered"], turn + 1)
        self.assertTrue(state["done"])
        self.assertFalse(state["board"]["choosing"])               # the exam is over: no "pick a card" any more
        status, listed = self.call("GET", "/interview/sessions")
        row = next(r for r in listed["sessions"] if r["id"] == sid)
        self.assertEqual((row["questions"], row["reached"], row["answers"], row["mode"]), (3, 3, 6, "index_cards"))
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        connection.request("GET", f"/interview/export?id={sid}")
        transcript = connection.getresponse().read().decode()
        self.assertIn("- Index cards: 3 of 3 answered, 12 cards on the table", transcript)

    def test_accept_all_skips_a_bad_draft_and_keeps_going(self):
        self.cards_mode(questions=20)
        config = self.engine.get_config()
        folder = self.catalog._material_folder(config["course_id"], config["exam_id"])
        drafts = [{"id": f"d{i}", "status": "pending", "question": text, "follow_up": "", "strong_points": [], "topic": "T",
                   "source": {"file": "notes.md", "where": "Intro"}} for i, text in enumerate(["Too short", "What does cohesion mean?",
                                                                                              "What does coupling mean?"])]
        question_drafts.save_drafts(folder, {"drafts": drafts, "last_run": None})
        status, result = self.call("POST", "/catalog/materials/draft/accept-all", {"course": config["course_id"], "exam": config["exam_id"]})
        self.assertEqual((status, result["accepted"]), (200, 2))
        self.assertIn("Write the question", result["message"])
        texts = [q["text"] for q in self.engine.bank(self.engine.setup()["exam"]["bank_id"])["questions"]]
        self.assertIn("What does coupling mean?", texts)

    def test_fill_board_when_full(self):
        self.cards_mode(questions=25)
        config = self.engine.get_config()
        status, result = self.call("POST", "/catalog/materials/fill-board", {"course": config["course_id"], "exam": config["exam_id"]})
        self.assertEqual((status, result["missing"]), (200, 0))


if __name__ == "__main__":
    unittest.main()
