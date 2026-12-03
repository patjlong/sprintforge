"""controller/demo_content.py: the release's demo exams reach a data folder that was set up before they existed.

    py -3.12 controller/tests/test_demo_content.py

A class server keeps its data folder across releases and sf_paths.seed runs once per data folder, so a sample
added by a later release never arrived. Checked here, each on a throwaway release folder and data folder:
an installed server gets the demo course, its banks and the sample class list at the next gateway start, and
nothing it already had changes by a byte; a second start changes nothing; what a professor edited is never
overwritten and what was removed is never put back; a later release adds only its new exam; a professor's own
course or bank with the same id is left alone; SF_DEMO_EXAMS=off turns it off; an unreadable courses.json is not
replaced; a brand-new data folder and the development folder end up complete too; the two copies of the demo
banks in the repository are identical and the release archive carries what the step reads; under professor
accounts the Duke test account and the operator see the demo course and other accounts do not; Setup's Download
sample works from a release folder; and the real gateway runs the step when it starts. Invented data only.
"""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, FakeSession, SFTestCase  # noqa: E402
from test_demo_exams import COURSE_ID, STUDENT, demo_course, make_engine, release_root, run_exam  # noqa: E402

import demo_content  # noqa: E402
import gateway  # noqa: E402
import ownership  # noqa: E402
import sf_paths  # noqa: E402
from identity import ClassLists  # noqa: E402

DEMO_BANKS = sorted(exam["bank_id"] for exam in demo_course()["exams"])
SECRET = "demo-content-secret-0123456789abcdef"
DUKE, ADA = 1, 2                     # the legacy owner (the seeded test account) and another professor account
ADA_COURSE = {"id": "ada-101", "title": "ADA 101 Invented course", "code": "ADA 101", "sample": False, "owner": ADA,
              "exams": [{"id": "oral", "title": "Invented oral", "mode": "oral_exam", "bank_id": "ada-101--oral"}]}
ADA_BANK = {"id": "ada-101--oral", "title": "Invented oral", "mode": "oral_exam", "owner": ADA, "opening": "Hi. Let's begin.",
            "closing": "That's all. Thank you.", "questions": [{"id": "q1", "text": "What is an invented widget?"}]}


def archive_root(base: Path) -> Path:
    """A release folder as the archive unpacks it: of config/question-banks only the two older sample banks, and
    no config/sample-class-list.csv (deploy/ubuntu/export_allowlist.txt). config/samples/ is there."""
    root = release_root(base)
    for path in (root / "config" / "question-banks").glob("*.json"):
        if path.name not in ("sample-oral-exam.json", "sample-interview.json"):
            path.unlink()
    (root / "config" / "sample-class-list.csv").unlink()
    return root


def old_data_folder(base: Path, root: Path) -> Path:
    """A data folder the way an earlier release left it: seeded once from samples without the demo course, then
    used by a professor (an own course and bank, an edited sample bank, a saved setup)."""
    data = base / "data"
    (data / "banks").mkdir(parents=True)
    release = json.loads((root / "config" / "courses.json").read_text(encoding="utf-8"))["courses"]
    courses = [course for course in release if not course.get("demo")] + [ADA_COURSE]
    (data / "courses.json").write_text(json.dumps({"courses": courses}, indent=2), encoding="utf-8")
    for name in ("sample-oral-exam.json", "sample-interview.json"):
        shutil.copyfile(root / "config" / "question-banks" / name, data / "banks" / name)
    edited = json.loads((data / "banks" / "sample-interview.json").read_text(encoding="utf-8"))
    edited["opening"] = "An opening the professor rewrote."
    (data / "banks" / "sample-interview.json").write_text(json.dumps(edited, indent=2), encoding="utf-8")
    (data / "banks" / "ada-101--oral.json").write_text(json.dumps(ADA_BANK, indent=2), encoding="utf-8")
    (data / "interview-config.json").write_text(json.dumps({"course_id": "ada-101", "exam_id": "oral", "questions": 1}), encoding="utf-8")
    (data / sf_paths.SEED_MARKER).write_text(json.dumps({"seeded": "2026-11-09T12:00:00+00:00", "files": ["courses.json"]}), encoding="utf-8")
    return data


def snapshot(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


def stored_courses(data: Path) -> list[dict]:
    return json.loads((data / "courses.json").read_text(encoding="utf-8"))["courses"]


class InstalledServerTests(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = archive_root(self.tmp)
        self.data = old_data_folder(self.tmp, self.root)
        self.set_env(SF_DATA_DIR=str(self.data))
        self.events: list[tuple[str, dict]] = []
        self.log = lambda kind, data: self.events.append((kind, data))  # noqa: E731

    def ensure(self) -> dict:
        return demo_content.ensure(self.root, self.log)

    def test_the_next_start_adds_the_course_its_banks_and_the_class_list(self):
        before = snapshot(self.data)
        sf_paths.resolve(self.root)                                  # what the catalog does first: no second seed
        self.assertEqual(snapshot(self.data), before)
        summary = self.ensure()
        self.assertEqual(summary["courses"], [COURSE_ID])
        self.assertEqual(sorted(summary["banks"]), DEMO_BANKS)
        self.assertEqual(len(summary["exams"]), 9)
        self.assertEqual(summary["class_lists"], [COURSE_ID])
        self.assertEqual(summary["skipped"], [])
        after = snapshot(self.data)
        # everything that was there is there still, byte for byte, except courses.json, which only grew
        for name, content in before.items():
            if name != "courses.json":
                self.assertEqual(after[name], content, name)
        was, now = json.loads(before["courses.json"])["courses"], stored_courses(self.data)
        self.assertEqual(now[:len(was)], was)
        self.assertEqual(now[len(was):], [demo_course(self.root)])   # the release's course, presets and all
        self.assertNotIn("owner", now[-1])
        for bank_id in DEMO_BANKS:
            self.assertEqual(after[f"banks/{bank_id}.json"], (self.root / "config" / "samples" / "question-banks" / f"{bank_id}.json").read_bytes())
        self.assertEqual(sorted(set(after) - set(before)),
                         sorted([demo_content.MARKER, f"rosters/{COURSE_ID}.json"] + [f"banks/{b}.json" for b in DEMO_BANKS]))
        self.assertEqual(ClassLists(self.root).summary(COURSE_ID)["count"], 5)
        self.assertIn("demo_exams_added", [kind for kind, _ in self.events])
        self.assertFalse(any(path.suffix == ".tmp" for path in self.data.rglob("*")))    # no half-written file left

    def test_the_added_exams_run_from_the_data_folder(self):
        self.ensure()
        engine = make_engine(self.root)
        rows = {exam["id"]: exam for exam in next(c for c in engine.catalog.courses() if c["id"] == COURSE_ID)["exams"]}
        self.assertEqual(rows["index-cards"]["visible_questions"], 25)
        exam = demo_course(self.root)["exams"][-1]                   # the one that checks the class list
        self.assertEqual(exam["preset"]["identity_check"], "class_list")
        engine.set_config({"course_id": COURSE_ID, "exam_id": exam["id"], **exam["preset"]})
        self.assertEqual(run_exam(engine, STUDENT)["status"], "done")

    def test_a_second_start_changes_nothing(self):
        self.ensure()
        first = snapshot(self.data)
        self.events.clear()
        summary = self.ensure()
        self.assertEqual({key: summary[key] for key in ("courses", "exams", "banks", "class_lists", "skipped")},
                         {"courses": [], "exams": [], "banks": [], "class_lists": [], "skipped": []})
        self.assertEqual(snapshot(self.data), first)
        self.assertEqual(self.events, [])

    def test_what_a_professor_changed_is_never_overwritten(self):
        self.ensure()
        bank_path = self.data / "banks" / "demo-exams--regular-oral-exam.json"
        bank = json.loads(bank_path.read_text(encoding="utf-8"))
        bank["questions"][0]["text"] = "What color is a ladybug?"
        bank_path.write_text(json.dumps(bank), encoding="utf-8")
        courses = stored_courses(self.data)
        courses[-1]["title"] = "My renamed demo course"
        courses[-1]["exams"][0]["title"] = "My renamed exam"
        courses[-1]["exams"][0]["preset"]["questions"] = 1
        (self.data / "courses.json").write_text(json.dumps({"courses": courses}), encoding="utf-8")
        ClassLists(self.root).import_csv(COURSE_ID, "mine.csv", b"first_name,last_name,jac_number\nInvented,Person,123123123\n")
        changed = snapshot(self.data)
        self.ensure()
        self.assertEqual(snapshot(self.data), changed)

    def test_what_was_removed_is_never_put_back(self):
        self.ensure()
        courses = stored_courses(self.data)
        courses[-1]["exams"] = [exam for exam in courses[-1]["exams"] if exam["id"] != "interview"]
        (self.data / "courses.json").write_text(json.dumps({"courses": courses}), encoding="utf-8")
        (self.data / "banks" / "demo-exams--interview.json").unlink()
        (self.data / "banks" / "demo-exams--index-cards.json").unlink()      # its exam is still listed
        ClassLists(self.root).delete(COURSE_ID)                               # Remove, in Setup
        removed = snapshot(self.data)
        summary = self.ensure()
        self.assertEqual(snapshot(self.data), removed)
        self.assertEqual((summary["exams"], summary["banks"], summary["class_lists"]), ([], [], []))
        # and the whole course, taken out by hand
        (self.data / "courses.json").write_text(json.dumps({"courses": courses[:-1]}), encoding="utf-8")
        gone = snapshot(self.data)
        self.assertEqual(self.ensure()["courses"], [])
        self.assertEqual(snapshot(self.data), gone)
        # the way back, for example after an older backup was restored: delete the record of what was offered
        (self.data / demo_content.MARKER).unlink()
        again = self.ensure()
        self.assertEqual(again["courses"], [COURSE_ID])
        self.assertEqual(len(again["exams"]), 9)
        self.assertEqual(sorted(again["banks"]), ["demo-exams--index-cards", "demo-exams--interview"])   # the two that were deleted
        self.assertEqual(again["class_lists"], [COURSE_ID])

    def test_a_later_release_adds_only_its_new_exam(self):
        self.ensure()
        courses = stored_courses(self.data)
        courses[-1]["exams"][0]["title"] = "My renamed exam"
        (self.data / "courses.json").write_text(json.dumps({"courses": courses}), encoding="utf-8")
        before = snapshot(self.data)
        # the next release ships one more demo exam
        release = json.loads((self.root / "config" / "courses.json").read_text(encoding="utf-8"))
        new_exam = {"id": "shapes", "title": "Oral exam: shapes", "mode": "oral_exam", "bank_id": "demo-exams--shapes"}
        next(c for c in release["courses"] if c["id"] == COURSE_ID)["exams"].append(new_exam)
        (self.root / "config" / "courses.json").write_text(json.dumps(release), encoding="utf-8")
        new_bank = {"id": "demo-exams--shapes", "title": "Oral exam: shapes", "mode": "oral_exam", "sample": True,
                    "opening": "Hi.", "closing": "Thank you.", "questions": [{"id": "q1", "text": "How many sides does a square have?"}]}
        (self.root / "config" / "samples" / "question-banks" / "demo-exams--shapes.json").write_text(json.dumps(new_bank), encoding="utf-8")
        summary = self.ensure()
        self.assertEqual((summary["courses"], summary["exams"], summary["banks"]), ([], [f"{COURSE_ID}/shapes"], ["demo-exams--shapes"]))
        after = snapshot(self.data)
        for name, content in before.items():
            if name not in ("courses.json", demo_content.MARKER):
                self.assertEqual(after[name], content, name)
        exams = stored_courses(self.data)[-1]["exams"]
        self.assertEqual(exams[:-1], courses[-1]["exams"])           # the renamed exam keeps its name; order kept
        self.assertEqual(exams[-1], new_exam)

    def test_a_professors_own_course_with_the_same_id_is_left_alone(self):
        courses = stored_courses(self.data)
        courses.append({"id": COURSE_ID, "title": "Ada's own demo exams", "code": "", "sample": False, "owner": ADA, "exams": []})
        (self.data / "courses.json").write_text(json.dumps({"courses": courses}), encoding="utf-8")
        before = snapshot(self.data)
        summary = self.ensure()
        self.assertEqual((summary["courses"], summary["exams"], summary["banks"], summary["class_lists"]), ([], [], [], []))
        self.assertEqual([row["what"] for row in summary["skipped"]], [COURSE_ID])
        after = snapshot(self.data)
        self.assertEqual({name: content for name, content in after.items() if name != demo_content.MARKER}, before)
        self.assertEqual([kind for kind, _ in self.events], ["demo_exams_skipped"])   # the log says what, and why
        self.assertIn("not a demo course", self.events[-1][1]["skipped"][0]["why"])

    def test_a_professors_own_bank_with_the_same_id_is_never_used(self):
        mine = {**ADA_BANK, "id": "demo-exams--interview"}
        (self.data / "banks" / "demo-exams--interview.json").write_text(json.dumps(mine), encoding="utf-8")
        summary = self.ensure()
        self.assertEqual(len(summary["exams"]), 8)
        self.assertNotIn(f"{COURSE_ID}/interview", summary["exams"])
        self.assertEqual([row["what"] for row in summary["skipped"]], [f"{COURSE_ID}/interview"])
        self.assertEqual(json.loads((self.data / "banks" / "demo-exams--interview.json").read_text(encoding="utf-8")), mine)
        self.assertNotIn("interview", [exam["id"] for exam in stored_courses(self.data)[-1]["exams"]])

    def test_it_can_be_turned_off(self):
        before = snapshot(self.data)
        for value in ("off", "0", "false", "no", " OFF "):
            self.set_env(SF_DEMO_EXAMS=value)
            summary = self.ensure()
            self.assertIs(summary["enabled"], False, value)
            self.assertEqual(snapshot(self.data), before, value)
        self.assertEqual(self.events, [])
        self.set_env(SF_DEMO_EXAMS="on")                              # anything else, or unset, means on
        self.assertEqual(self.ensure()["courses"], [COURSE_ID])

    def test_an_unreadable_courses_file_is_not_replaced(self):
        for broken in (b"{ this is not JSON", b'["a list, not an object"]', b'{"courses": "not a list"}'):
            (self.data / "courses.json").write_bytes(broken)
            before = snapshot(self.data)
            summary = self.ensure()
            self.assertEqual((summary["courses"], summary["banks"], summary["class_lists"]), ([], [], []))
            self.assertEqual([row["what"] for row in summary["skipped"]], ["courses.json"])
            self.assertEqual(snapshot(self.data), before)

    def test_a_failure_never_stops_the_start(self):
        with mock.patch.object(demo_content, "_add_courses", side_effect=OSError("disk full")):
            summary = self.ensure()
        self.assertEqual(summary["error"], "OSError")
        self.assertEqual(self.events, [("demo_exams_error", {"error_type": "OSError", "error": "disk full"})])


class NewInstallTests(SFTestCase):
    def test_a_new_data_folder_gets_the_banks_the_archive_keeps_under_samples(self):
        root = archive_root(self.tmp)
        data = self.tmp / "data"
        self.set_env(SF_DATA_DIR=str(data))
        found = sf_paths.resolve(root)                               # the one-time seed: courses.json and two banks
        self.assertEqual(sorted(p.name for p in found.banks.glob("*.json")), ["sample-interview.json", "sample-oral-exam.json"])
        seeded_courses = (data / "courses.json").read_bytes()
        summary = demo_content.ensure(root)
        self.assertEqual((summary["courses"], summary["exams"]), ([], []))    # the seed already listed the course
        self.assertEqual(sorted(summary["banks"]), DEMO_BANKS)
        self.assertEqual(summary["class_lists"], [COURSE_ID])
        self.assertEqual((data / "courses.json").read_bytes(), seeded_courses)
        engine = make_engine(root)
        counts = {exam["id"]: exam["visible_questions"] for exam in next(c for c in engine.catalog.courses() if c["id"] == COURSE_ID)["exams"]}
        self.assertEqual(sum(counts.values()), 61)
        self.assertTrue(all(counts.values()))
        again = demo_content.ensure(root)
        self.assertEqual((again["banks"], again["class_lists"]), ([], []))

    def test_the_development_folder_only_gains_the_class_list(self):
        root = release_root(self.tmp)                                # SF_DATA_DIR unset: config/ is what the app reads
        config_before = snapshot(root / "config")
        summary = demo_content.ensure(root)
        self.assertEqual((summary["courses"], summary["exams"], summary["banks"], summary["class_lists"]), ([], [], [], [COURSE_ID]))
        self.assertEqual(snapshot(root / "config"), config_before)
        self.assertEqual(sorted(snapshot(root / "runtime")), [demo_content.MARKER, f"rosters/{COURSE_ID}.json"])
        lists = ClassLists(root)
        self.assertEqual(lists.summary(COURSE_ID)["count"], 5)
        lists.delete(COURSE_ID)
        self.assertEqual(demo_content.ensure(root)["class_lists"], [])
        self.assertFalse(lists.summary(COURSE_ID)["exists"])         # removed in Setup: it stays removed


class RepositoryCopiesTests(unittest.TestCase):
    def test_the_two_copies_of_each_demo_bank_and_of_the_class_list_are_identical(self):
        """config/samples/ is what the release archive carries; config/question-banks/ and config/ are what the
        development folder reads. Saved one of them in the app? Copy the file over the other, or undo the change."""
        config = ROOT / "config"
        for bank_id in DEMO_BANKS:
            self.assertEqual((config / "samples" / "question-banks" / f"{bank_id}.json").read_bytes(),
                             (config / "question-banks" / f"{bank_id}.json").read_bytes(), bank_id)
        self.assertEqual(sorted(p.stem for p in (config / "samples" / "question-banks").glob("*.json")), DEMO_BANKS)
        self.assertEqual((config / "samples" / "sample-class-list.csv").read_bytes(), (config / "sample-class-list.csv").read_bytes())

    def test_the_release_archive_carries_what_the_step_reads(self):
        tooling = ROOT / "deploy" / "ubuntu"
        if not (tooling / "build_usb.py").is_file():
            self.skipTest("the export tooling is not in this tree (an export)")
        sys.path.insert(0, str(tooling))
        try:
            import build_usb
            files, _ = build_usb.select_export()
        finally:
            sys.path.remove(str(tooling))
        for needed in (["config/courses.json", "config/samples/sample-class-list.csv", "controller/demo_content.py"]
                       + [f"config/samples/question-banks/{bank_id}.json" for bank_id in DEMO_BANKS]):
            self.assertIn(needed, files)

    def test_the_sample_course_lookup_reads_the_release(self):
        self.assertEqual([course["id"] for course in demo_content.release_courses(ROOT)], [COURSE_ID])
        self.assertEqual(demo_content.bank_source(ROOT, DEMO_BANKS[0]), ROOT / "config" / "samples" / "question-banks" / f"{DEMO_BANKS[0]}.json")
        self.assertIsNone(demo_content.bank_source(ROOT, "no-such-bank"))
        self.assertEqual(demo_content.sample_class_list(ROOT), ROOT / "config" / "samples" / "sample-class-list.csv")


class FakeGateway:
    """Just what gateway.Handler touches for the course list and the saved setup, on the box profile."""

    def __init__(self, root: Path) -> None:
        quiet = lambda *args, **kwargs: None  # noqa: E731
        self.interview = make_engine(root)
        self.catalog = self.interview.catalog
        self.internal = gateway.InternalSecret(enabled=True)
        self.legacy_owner = lambda: DUKE
        self.session = mock.Mock()
        self.session.event = quiet

    def prewarm_bank(self) -> None:
        pass


class WhoSeesThemTests(SFTestCase):
    """Professor accounts (ownership.py): the demo records have no owner, so they are the legacy owner's."""

    def setUp(self) -> None:
        super().setUp()
        secret = self.tmp / "internal-secret"
        secret.write_text(SECRET, encoding="utf-8")
        self.root = archive_root(self.tmp)
        (self.root / "upstream" / "data" / "avatars" / "prof_duke_mt").mkdir(parents=True, exist_ok=True)
        self.data = old_data_folder(self.tmp, self.root)
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(secret), SF_DATA_DIR=str(self.data))
        demo_content.ensure(self.root)
        self.fake = FakeGateway(self.root)
        self._handler = mock.patch.object(gateway.Handler, "gateway", self.fake, create=True)
        self._handler.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._handler.stop()
        super().tearDown()

    def call(self, method: str, path: str, who: str, body: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                     headers={sf_paths.INTERNAL_HEADER: SECRET, ownership.HEADER: who})
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    def courses(self, who: str) -> list[str]:
        return [course["id"] for course in self.call("GET", "/catalog/courses", who)[1]["courses"]]

    def test_duke_and_the_operator_see_the_demo_course_and_another_account_does_not(self):
        self.assertIn(COURSE_ID, self.courses(f"account:{DUKE}"))
        self.assertIn(COURSE_ID, self.courses("operator"))
        self.assertEqual(self.courses(f"account:{ADA}"), ["ada-101"])
        self.assertEqual(self.courses("none"), [])                    # a student route sees no course list
        duke_banks = {bank["id"] for bank in self.call("GET", "/interview/banks", f"account:{DUKE}")[1]["banks"]}
        self.assertTrue(set(DEMO_BANKS) <= duke_banks)
        ada_banks = {bank["id"] for bank in self.call("GET", "/interview/banks", f"account:{ADA}")[1]["banks"]}
        self.assertEqual(ada_banks, {"ada-101--oral"})
        self.assertEqual(self.call("GET", "/interview/bank?id=demo-exams--interview", f"account:{ADA}")[0], 404)

    def test_duke_can_save_a_demo_exam_with_its_preset_and_another_account_cannot(self):
        exam = next(e for e in demo_course(self.root)["exams"] if e["id"] == "interview")
        setup = {"course_id": COURSE_ID, "exam_id": exam["id"], **exam["preset"]}
        status, saved = self.call("POST", "/interview/config", f"account:{DUKE}", setup)
        self.assertEqual(status, 200, saved)
        self.assertEqual({key: saved[key] for key in setup}, setup)
        status, body = self.call("POST", "/interview/config", f"account:{ADA}", setup)
        self.assertEqual(status, 400, body)
        self.assertEqual(self.fake.interview.get_config()["exam_id"], "interview")   # still Duke's choice

    def test_download_sample_works_from_a_release_folder(self):
        """Setup's "Download sample" button. The release archive has no config/sample-class-list.csv, so on a
        server the route answered 404; the copy under config/samples/ is in the archive."""
        self.assertFalse((self.root / "config" / "sample-class-list.csv").exists())
        with mock.patch.object(gateway, "ROOT", self.root):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
            conn.request("GET", "/catalog/roster/sample", headers={sf_paths.INTERNAL_HEADER: SECRET, ownership.HEADER: f"account:{ADA}"})
            response = conn.getresponse()
            body = response.read()
            conn.close()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/csv; charset=utf-8")
        self.assertEqual(body, (ROOT / "config" / "sample-class-list.csv").read_bytes())
        self.assertTrue(body.startswith(b"first_name,last_name,jac_number"))


class GatewayStartTests(SFTestCase):
    def test_the_real_gateway_runs_the_step_when_it_starts(self):
        root = archive_root(self.tmp)
        data = old_data_folder(self.tmp, root)
        self.set_env(SF_DATA_DIR=str(data), SF_PROFILE="laptop8g")
        session = FakeSession()
        session.config = {}                                          # no voice, no speech recognition: nothing loads

        class NoThread:                                              # the model warm-up thread is not part of this
            def __init__(self, *args, **kwargs) -> None:
                pass

            def start(self) -> None:
                pass

        with mock.patch.object(gateway, "ROOT", root), mock.patch.object(gateway.threading, "Thread", NoThread):
            made = gateway.Gateway(session)
        self.assertIn(COURSE_ID, [course["id"] for course in made.catalog.courses()])
        self.assertEqual(made.interview.bank("demo-exams--index-cards")["mode"], "index_cards")
        self.assertIn("demo_exams_added", [kind for kind, _ in session.events])

    def test_the_real_gateway_adds_nothing_when_it_is_turned_off(self):
        root = archive_root(self.tmp)
        data = old_data_folder(self.tmp, root)
        before = snapshot(data)
        self.set_env(SF_DATA_DIR=str(data), SF_PROFILE="laptop8g", SF_DEMO_EXAMS="off")
        session = FakeSession()
        session.config = {}

        class NoThread:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def start(self) -> None:
                pass

        with mock.patch.object(gateway, "ROOT", root), mock.patch.object(gateway.threading, "Thread", NoThread):
            made = gateway.Gateway(session)
        self.assertNotIn(COURSE_ID, [course["id"] for course in made.catalog.courses()])
        self.assertEqual({name: content for name, content in snapshot(data).items() if name in before}, before)
        self.assertEqual([name for name in snapshot(data) if name.startswith("banks/demo-exams")], [])


if __name__ == "__main__":
    unittest.main()
