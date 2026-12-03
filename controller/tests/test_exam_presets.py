"""The settings each demo exam was written for ("preset" on the exam in config/courses.json, added 2026-11-11).

    py -3.12 controller/tests/test_exam_presets.py

The station keeps ONE saved setup (interview.py DEFAULT_CONFIG, POST /interview/config); settings are not stored
per exam. A preset is the smallest honest stand-in: the course list carries it to the Setup tab, where "Use these
settings" copies it into the form (upstream/web/src/sprintforge/examPresets.js) and Save setup sends it like any
other setup. Checked here: a preset names every setting and nothing else; the page and the gateway agree on what a
setting is; the gateway stores every shipped preset exactly as written (nothing is clamped or refused); between
them the presets use every choice of every setting at least once; and each demo exam runs from start to closing
line under its own preset, with the session recording those settings. Invented data only.
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, SFTestCase  # noqa: E402
from test_demo_exams import COURSE_ID, STUDENT, demo_bank, demo_course, make_engine, release_root, run_exam  # noqa: E402

from identity import ALREADY_TAKEN  # noqa: E402
from interview import ANSWER_STYLES, BOARD_SIZE, DEFAULT_CONFIG  # noqa: E402

SETTINGS = sorted(key for key in DEFAULT_CONFIG if key not in ("course_id", "exam_id"))


def page_preset_keys() -> list[str]:
    text = (ROOT / "upstream" / "web" / "src" / "sprintforge" / "examPresets.js").read_text(encoding="utf-8")
    block = re.search(r"export const PRESET_KEYS = \[(.*?)\]", text, re.S).group(1)
    return re.findall(r"'([a-z_]+)'", block)


class PresetShapeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.exams = demo_course()["exams"]

    def test_the_page_and_the_gateway_agree_on_what_a_setting_is(self):
        self.assertEqual(sorted(page_preset_keys()), SETTINGS)

    def test_every_demo_exam_names_every_setting_and_nothing_else(self):
        """All of them, so the result of Use these settings never depends on what the form held before."""
        for exam in self.exams:
            self.assertEqual(sorted(exam["preset"]), SETTINGS, exam["id"])

    def test_a_preset_is_for_its_own_exam(self):
        for exam in self.exams:
            preset, total = exam["preset"], len(demo_bank(exam)["questions"])
            self.assertEqual(preset["mode"], exam["mode"], exam["id"])
            self.assertTrue(1 <= preset["questions"] <= min(total, BOARD_SIZE), exam["id"])

    def test_the_presets_use_every_choice_of_every_setting(self):
        used = {key: {exam["preset"][key] for exam in self.exams} for key in SETTINGS}
        config = ROOT / "config"
        avatars = {a["id"] for a in json.loads((config / "avatars.json").read_text(encoding="utf-8"))["avatars"]}
        backgrounds = {b["id"] for b in json.loads((config / "backgrounds.json").read_text(encoding="utf-8"))["backgrounds"]}
        self.assertEqual(used["mode"], {"oral_exam", "interview", "index_cards"})          # every mode that is ready
        self.assertEqual(used["answer_style"], set(ANSWER_STYLES))
        self.assertEqual(used["follow_up_policy"], {None, "none", "when_vague", "one_per_question"})
        self.assertEqual(used["max_follow_ups"], {None, 1, 2})
        self.assertEqual(used["question_order"], {"in_order", "random"})
        self.assertEqual(used["redos_allowed"], {0, 1, 2, 3})
        self.assertEqual(used["show_transcript_to_student"], {True, False})
        self.assertEqual(used["identity_check"], {"off", "class_list"})
        self.assertEqual(used["attempts_allowed"], {1, 2})
        self.assertEqual(used["background_soft"], {True, False})
        self.assertEqual(used["avatar_id"], avatars)                                         # every preset examiner
        self.assertEqual(used["background_id"], backgrounds | {"none"})                      # every room, and the plain stage
        self.assertIn(None, used["time_limit_seconds"])
        self.assertIn(30, used["time_limit_seconds"])
        self.assertIn(None, used["session_minutes"])                                         # no session limit, once
        self.assertGreaterEqual(len(used["session_minutes"]), 4)
        self.assertGreaterEqual(len(used["questions"]), 4)
        self.assertEqual(used["idle_close_minutes"], {0, 15, 60})                         # never, short, the default
        self.assertEqual(used["closes_at"], {None})                                          # a demo exam never closes

    def test_the_title_tells_the_notable_settings_truthfully(self):
        by_id = {exam["id"]: exam for exam in self.exams}
        for exam in self.exams:
            title, preset = exam["title"].lower(), exam["preset"]
            with self.subTest(exam=exam["id"]):
                if "hands-free" in title:
                    self.assertEqual(preset["answer_style"], "hands_free")
                if "hold to answer" in title:
                    self.assertEqual(preset["answer_style"], "hold")
                if "only when an answer is vague" in title:
                    self.assertEqual(preset["follow_up_policy"], "when_vague")
                if "no follow-ups" in title:
                    self.assertEqual(preset["follow_up_policy"], "none")
                if "one follow-up per question" in title:
                    self.assertEqual(preset["follow_up_policy"], "one_per_question")
                if "follow-ups from the question bank" in title:
                    self.assertIsNone(preset["follow_up_policy"])
                if "random order" in title:
                    self.assertEqual(preset["question_order"], "random")
                if "no redos" in title:
                    self.assertEqual(preset["redos_allowed"], 0)
                if "transcript shown" in title:
                    self.assertIs(preset["show_transcript_to_student"], True)
                if "class list" in title:
                    self.assertEqual(preset["identity_check"], "class_list")
        self.assertEqual(by_id["regular-oral-exam"]["preset"]["questions"], 5)
        self.assertEqual(by_id["interview"]["preset"]["questions"], 4)
        self.assertEqual(by_id["index-cards"]["preset"]["questions"], 3)
        self.assertEqual((by_id["timed-30-seconds"]["preset"]["time_limit_seconds"], by_id["timed-30-seconds"]["preset"]["session_minutes"]), (30, 5))
        self.assertEqual(by_id["redos-and-transcript"]["preset"]["redos_allowed"], 3)
        self.assertEqual(by_id["two-questions-30-seconds"]["preset"]["questions"], 2)
        self.assertEqual(by_id["class-list-check-in"]["preset"]["attempts_allowed"], 2)


class PresetInTheEngineTests(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_env(SPRINTFORGE_RECORDINGS_ROOT=str(self.tmp / "recordings"))
        self.root = release_root(self.tmp)
        self.engine = make_engine(self.root)
        # the invented sample class list, as a professor would upload it in Setup
        self.engine.class_lists.import_csv(COURSE_ID, "sample-class-list.csv", (ROOT / "config" / "sample-class-list.csv").read_bytes())

    def test_the_course_list_carries_each_preset_to_the_setup_tab(self):
        rows = next(c for c in self.engine.catalog.courses() if c["id"] == COURSE_ID)["exams"]
        self.assertEqual({row["id"]: row["preset"] for row in rows}, {exam["id"]: exam["preset"] for exam in demo_course()["exams"]})

    def test_save_setup_stores_every_preset_exactly_as_written(self):
        for exam in demo_course()["exams"]:
            sent = {"course_id": COURSE_ID, "exam_id": exam["id"], **exam["preset"]}
            saved = self.engine.set_config(sent)
            self.assertEqual(saved, sent, exam["id"])
            self.assertEqual(self.engine.get_config(), sent, exam["id"])
            self.assertEqual(self.engine.setup()["questions"], exam["preset"]["questions"])

    def test_each_demo_exam_runs_under_its_own_preset(self):
        for exam in demo_course()["exams"]:
            preset = exam["preset"]
            with self.subTest(exam=exam["id"]):
                self.engine.set_config({"course_id": COURSE_ID, "exam_id": exam["id"], **preset})
                session = run_exam(self.engine)
                cards = exam["mode"] == "index_cards"
                self.assertEqual(session["status"], "done")
                self.assertEqual(session["ended"]["reason"], "All cards answered." if cards else "All questions asked.")
                settings = session["settings"]
                self.assertEqual(settings["questions"], preset["questions"])
                self.assertEqual(settings["follow_up_policy"], preset["follow_up_policy"] or "question_bank")
                for key in ("question_order", "time_limit_seconds", "redos_allowed", "show_transcript_to_student", "answer_style"):
                    self.assertEqual(settings[key], preset[key], key)
                self.assertEqual(session["mode"]["id"], preset["mode"])
                self.assertEqual(session["avatar"]["id"], preset["avatar_id"])
                self.assertEqual((session["background"] or {"id": "none"})["id"], preset["background_id"])
                self.assertEqual(session["time_allowed_minutes"], preset["session_minutes"])
                self.assertEqual(session["identity"]["method"], "class_list" if preset["identity_check"] == "class_list" else "none")
                follow_ups = [turn for turn in session["turns"] if turn["kind"] == "follow_up"]
                if preset["follow_up_policy"] == "none":
                    self.assertEqual(follow_ups, [])
                if preset["follow_up_policy"] == "one_per_question":
                    self.assertEqual(len(follow_ups), preset["questions"])

    def test_the_class_list_exam_lets_a_listed_student_in_twice_and_nobody_else(self):
        exam = next(e for e in demo_course()["exams"] if e["preset"]["identity_check"] == "class_list")
        self.engine.set_config({"course_id": COURSE_ID, "exam_id": exam["id"], **exam["preset"]})
        with self.assertRaises(ValueError):
            run_exam(self.engine, {"first_name": "Nobody", "last_name": "Listed", "jac_number": "111111111"})
        self.assertEqual(run_exam(self.engine)["status"], "done")
        self.assertEqual(run_exam(self.engine)["status"], "done")          # the preset allows two attempts
        with self.assertRaises(ValueError) as third:
            run_exam(self.engine)
        self.assertEqual(str(third.exception), ALREADY_TAKEN)
        self.assertEqual(STUDENT["jac_number"], "555000111")                # a row of the invented sample class list


if __name__ == "__main__":
    unittest.main()
