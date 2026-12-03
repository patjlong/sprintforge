"""The course "Demo exams (easy questions)" the release ships (config/courses.json, marked "demo": true) and its
question banks (config/question-banks/demo-exams--*.json), added 2026-11-11 for demo recordings.

    py -3.12 controller/tests/test_demo_exams.py

Checked: the course is a sample without an owner; every exam has its own bank written for the same mode; between
them the exams cover every mode a professor can choose; the Index cards exam fills the whole table and every card
has a written follow-up; no question is asked twice anywhere in the course; every question is short, has one
expected point a professor's coverage view can show, and is stored exactly the way the app itself saves a bank;
and every exam really starts and runs to its closing line in the interview engine, with no language model at all.
Invented content only.
"""
from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, SFTestCase  # noqa: E402

import question_rules  # noqa: E402
from catalog import MODES, Catalog  # noqa: E402
from interview import BOARD_SIZE, FOLLOW_UP_FALLBACK, InterviewEngine  # noqa: E402

COURSE_ID = "demo-exams"
DASHES = (chr(0x2014), chr(0x2013))
STUDENT = {"first_name": "Jordan", "last_name": "Lee", "jac_number": "555000111"}   # a row of config/sample-class-list.csv


class ModelDown:
    """No language model: the router cannot decide, so the engine takes its safe default."""
    model = "offline-test"

    def choice(self, *args, **kwargs):
        raise ConnectionError("no model in these tests")


def demo_course(root: Path = ROOT) -> dict:
    courses = json.loads((root / "config" / "courses.json").read_text(encoding="utf-8"))["courses"]
    return next(course for course in courses if course["id"] == COURSE_ID)


def demo_bank(exam: dict, root: Path = ROOT) -> dict:
    return json.loads((root / "config" / "question-banks" / f"{exam['bank_id']}.json").read_text(encoding="utf-8"))


def release_root(base: Path) -> Path:
    """A throwaway app root with the release's real config folder, and Professor Duke's avatar folder in place so
    the laptop profile offers him (catalog.preset_offered)."""
    root = base / "app"
    shutil.copytree(ROOT / "config", root / "config")
    (root / "runtime").mkdir()
    (root / "upstream" / "data" / "avatars" / "prof_duke_mt").mkdir(parents=True)
    return root


def make_engine(root: Path) -> InterviewEngine:
    quiet = lambda *args, **kwargs: None  # noqa: E731
    return InterviewEngine(root, ModelDown(), mock.Mock(return_value=""), quiet, quiet, quiet, Catalog(root, quiet),
                           moves={"enabled": False})


def acceptance() -> dict:
    from consent import DOCUMENT
    return {"document_version": DOCUMENT["version"], "information_accepted": True, "start_confirmed": True,
            "information_accepted_at": "2026-11-11T14:00:00Z", "typed_name": "Invented Student", "age_attested": True}


def spoken_wording(point: str) -> str:
    """ "6 | six" lists accepted wordings of one expected point; the last one is the spoken word."""
    return point.split("|")[-1].strip().lower()


def run_exam(engine: InterviewEngine, student: dict = STUDENT) -> dict:
    """Start the exam the engine is set up for and answer until it closes, the way a student would: flip a card
    when the table waits for one, else say the expected answer. Returns the saved session."""
    with mock.patch("interview.threading.Thread.start"):
        state = engine.start(None, "", acceptance(), dict(student))
    sid = state["session_id"]
    for _ in range(200):
        if state["done"]:
            break
        board = state.get("board")
        if board is not None and board["choosing"]:
            place = next(card["number"] for card in board["cards"] if card["state"] == "down")
            state = engine.flip(sid, place - 1)
            continue
        session = engine.get(sid)
        asked = next(q for q in session["questions"] if q["id"] == session["question_ids"][session["cursor"]])
        follow_up = session["turns"][-1]["kind"] == "follow_up"
        points = asked.get("follow_up_strong_points" if follow_up and asked.get("follow_up_strong_points") else "strong_points")
        state = engine.answer(sid, " and ".join(spoken_wording(point) for point in points))
    return engine.get(sid)


class DemoCourseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.course = demo_course()
        self.exams = self.course["exams"]
        self.banks = {exam["id"]: demo_bank(exam) for exam in self.exams}

    def test_the_course_is_an_unowned_sample_named_for_what_it_is(self):
        self.assertEqual(self.course["title"], "Demo exams (easy questions)")
        self.assertIs(self.course["sample"], True)
        self.assertIs(self.course["demo"], True)
        self.assertNotIn("owner", self.course)          # like the other samples: the legacy owner's, and the operator's
        for bank in self.banks.values():
            self.assertNotIn("owner", bank)
            self.assertIs(bank["sample"], True)

    def test_every_exam_has_its_own_bank_written_for_the_same_mode(self):
        bank_ids = [exam["bank_id"] for exam in self.exams]
        self.assertEqual(len(set(bank_ids)), len(bank_ids))
        for exam in self.exams:
            bank = self.banks[exam["id"]]
            self.assertEqual(exam["bank_id"], f"{COURSE_ID}--{exam['id']}")
            self.assertEqual((bank["id"], bank["mode"], bank["title"]), (exam["bank_id"], exam["mode"], exam["title"]))

    def test_the_exams_cover_every_mode_a_professor_can_choose(self):
        ready = {mode["id"] for mode in MODES if mode["ready"]}
        self.assertEqual(ready, {"oral_exam", "interview", "index_cards"})
        self.assertEqual({exam["mode"] for exam in self.exams}, ready)

    def test_each_title_starts_with_its_mode_and_no_two_are_alike(self):
        starts = {"index_cards": ("Index cards:",), "interview": ("Interview:",),
                  "oral_exam": ("Regular oral exam:", "Oral exam:", "Timed oral exam:", "30 second exam:")}
        titles = [exam["title"] for exam in self.exams]
        self.assertEqual(len(set(titles)), len(titles))
        for exam in self.exams:
            self.assertTrue(exam["title"].startswith(starts[exam["mode"]]), exam["title"])
            self.assertLessEqual(len(exam["title"]), 80)

    def test_the_index_cards_exam_fills_the_table_and_every_card_has_a_written_follow_up(self):
        cards = [exam for exam in self.exams if exam["mode"] == "index_cards"]
        self.assertEqual(len(cards), 1)
        questions = [q for q in self.banks[cards[0]["id"]]["questions"] if question_rules.usable(q)]
        self.assertEqual(len(questions), BOARD_SIZE)
        for question in questions:
            # the table asks one follow-up on every card; a written one needs no language model
            self.assertEqual(question["follow_up_mode"], "written", question["text"])
            self.assertTrue(question["follow_up"].endswith("?"))
            self.assertTrue(question["follow_up_strong_points"])

    def test_no_question_is_asked_twice_anywhere_in_the_course(self):
        asked = []
        for bank in self.banks.values():
            for question in bank["questions"]:
                asked.append(question["text"].lower())
                if question.get("follow_up"):
                    asked.append(question["follow_up"].lower())
        self.assertEqual(sorted(set(asked)), sorted(asked))
        self.assertGreaterEqual(len(asked), 80)

    def test_the_two_questions_pat_asked_for_are_there(self):
        texts = {q["text"] for bank in self.banks.values() for q in bank["questions"]}
        self.assertIn("What color is a frog?", texts)
        self.assertTrue(any(text.startswith("What is 2 times ") for text in texts))

    def test_every_question_is_short_usable_and_has_an_expected_point(self):
        for bank in self.banks.values():
            ids = [q["id"] for q in bank["questions"]]
            self.assertEqual(len(set(ids)), len(ids))
            for question in bank["questions"]:
                with self.subTest(bank=bank["id"], question=question["id"]):
                    self.assertTrue(question_rules.usable(question))
                    self.assertTrue(question["text"].endswith("?"))
                    self.assertLessEqual(len(question["text"].split()), 12)       # quick to hear, quick to answer
                    self.assertTrue(question["topic"])
                    self.assertTrue(question["strong_points"])                     # what the coverage view compares with
                    self.assertEqual(question["answer_requirement"], "identify")   # naming the answer is enough
                    self.assertEqual(question["difficulty"], "intro")
                    for point in question["strong_points"] + question.get("follow_up_strong_points", []):
                        self.assertLessEqual(len(spoken_wording(point).split()), 2, point)   # one obvious answer

    def test_nothing_the_examiner_says_holds_a_dash_or_a_word_about_marks(self):
        for bank in self.banks.values():
            text = json.dumps(bank, ensure_ascii=False)
            self.assertFalse(any(dash in text for dash in DASHES), bank["id"])
            spoken = " ".join([bank["opening"], bank["closing"]] + [q["text"] + " " + q.get("follow_up", "") for q in bank["questions"]]).lower()
            for word in ("correct", "wrong", "score", "points", "pass", "fail"):
                self.assertNotIn(word, spoken.split(), bank["id"])
            if "grad" in spoken:                         # the only sentence about grading says who does it
                self.assertIn("your professor does all of the grading", spoken)

    def test_the_quick_take_exam_is_two_questions_and_a_few_words(self):
        quick = next(exam for exam in self.exams if exam["title"].startswith("30 second exam:"))
        bank = self.banks[quick["id"]]
        self.assertEqual(len(bank["questions"]), 2)
        spoken = " ".join([bank["opening"], bank["closing"]] + [q["text"] for q in bank["questions"]])
        self.assertLessEqual(len(spoken.split()), 30)    # about ten seconds of examiner speech


class DemoBanksInTheEngineTests(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_env(SPRINTFORGE_RECORDINGS_ROOT=str(self.tmp / "recordings"))
        self.root = release_root(self.tmp)
        self.engine = make_engine(self.root)

    def test_each_bank_is_stored_exactly_as_the_app_saves_it(self):
        """Opening a demo bank in Question banks and pressing Save must not change it (only add the save time)."""
        for exam in demo_course()["exams"]:
            shipped = demo_bank(exam)
            saved = self.engine.save_bank(json.loads(json.dumps(shipped)))
            saved.pop("updated")
            self.assertEqual(saved, shipped, exam["id"])

    def test_the_professor_view_counts_every_question(self):
        rows = {exam["id"]: exam for exam in next(c for c in self.engine.catalog.courses() if c["id"] == COURSE_ID)["exams"]}
        self.assertEqual(len(rows), 9)
        for exam in demo_course()["exams"]:
            total = len(demo_bank(exam)["questions"])
            self.assertEqual((rows[exam["id"]]["questions"], rows[exam["id"]]["visible_questions"]), (total, total))

    def test_every_exam_starts_and_runs_to_its_closing_line_without_a_model(self):
        for exam in demo_course()["exams"]:
            with self.subTest(exam=exam["id"]):
                total = len(demo_bank(exam)["questions"])
                cards = exam["mode"] == "index_cards"
                self.engine.set_config({"course_id": COURSE_ID, "exam_id": exam["id"], "mode": exam["mode"],
                                        "questions": 3 if cards else total, "follow_up_policy": None, "identity_check": "off"})
                setup = self.engine.setup()
                self.assertEqual(setup["questions"], 3 if cards else total)
                if cards:
                    self.assertEqual((setup["board_size"], setup["board_missing"]), (BOARD_SIZE, 0))
                session = run_exam(self.engine)
                self.assertEqual(session["status"], "done")
                self.assertEqual(session["ended"]["reason"], "All cards answered." if cards else "All questions asked.")
                self.assertEqual(session["turns"][-1]["text"], demo_bank(exam)["closing"])
                answers = [turn for turn in session["turns"] if turn["speaker"] == "student"]
                self.assertGreaterEqual(len(answers), 3 if cards else total)
                written = [turn["text"] for turn in session["turns"] if turn["kind"] == "follow_up"]
                if cards:
                    self.assertEqual(len(written), 3)    # one written follow-up on each of the three cards
                # no model ran: a follow-up is one the bank wrote, or the engine's fixed line when the bank
                # only gave guidance for a model; on the cards it is always the card's own
                asked = {q.get("follow_up") for q in demo_bank(exam)["questions"]}
                self.assertTrue(set(written) <= (asked if cards else asked | {FOLLOW_UP_FALLBACK}), written)


class DemoExamsInTheDocumentsTests(unittest.TestCase):
    """The grader's README and the demo script list the demo exams. They must name the exams the build has."""

    def setUp(self) -> None:
        self.readme = ROOT / "deploy" / "project" / "README.md"
        self.script = ROOT / "docs" / "demo-script-sprint3.md"
        if not (self.readme.is_file() and self.script.is_file()):
            self.skipTest("the documents are not in this tree (an export)")
        self.exams = demo_course()["exams"]

    def section(self, path: Path) -> str:
        text = path.read_text(encoding="utf-8")
        return text[text.index("## Demo exams"):].split("\n## ", 1)[0]

    def test_the_readme_table_names_every_exam_with_its_mode_and_question_count(self):
        rows = {}
        for line in self.section(self.readme).splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if line.startswith("|") and len(cells) == 4 and cells[3].isdigit():
                rows[cells[0]] = (cells[1], int(cells[3]))
        labels = {mode["id"]: mode["label"] for mode in MODES}
        self.assertEqual(rows, {exam["title"]: (labels[exam["mode"]], len(demo_bank(exam)["questions"])) for exam in self.exams})

    def test_the_demo_script_names_every_exam(self):
        section = self.section(self.script)
        for exam in self.exams:
            self.assertIn(f"| {exam['title']} |", section)

    def test_both_say_the_button_and_that_settings_are_not_per_exam(self):
        for path in (self.readme, self.script):
            section = self.section(path)
            self.assertIn("**Use these settings**", section)
            self.assertIn("**Save setup**", section)
            self.assertIn("not stored per exam", section)
            self.assertIn("Jordan", section)                       # the invented student used in the class list example
            self.assertFalse(any(dash in section for dash in DASHES), path.name)


if __name__ == "__main__":
    unittest.main()
