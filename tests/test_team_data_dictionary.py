"""Tests for tools/data_dictionary.py: the real data dictionary matches the migrated schema, and the check fails
on drift in either direction. Also checks that the admin guide names every `sprintforge` subcommand."""
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sprintforge_data_dictionary", REPO / "tools" / "data_dictionary.py")
dd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dd)

DOC = REPO / "docs" / "handbook" / "data-dictionary.md"
ADMIN = REPO / "docs" / "handbook" / "admin-guide.md"
REGISTER = REPO / "docs" / "handbook" / "known-issues.md"
ROADMAP = REPO / "docs" / "handbook" / "roadmap.md"
MIGRATIONS = REPO / "db" / "migrations"


class DataDictionaryCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sprintforge dd ")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def run_main(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = dd.main(list(args))
        return code, out.getvalue()

    def migrations_plus(self, sql):
        """A copy of db/migrations with one more file, numbered after the last."""
        folder = self.tmp / "migrations"
        shutil.copytree(MIGRATIONS, folder)
        number = len(list(folder.glob("*.sql"))) + 1
        (folder / f"{number:03d}_test_extra.sql").write_text(sql, encoding="utf-8")
        return folder

    def test_the_table_count_on_the_page_matches_the_schema(self):
        """The page states "Of the **N tables, X are LIVE** ... **Y are PLANNED**"; a migration that adds or drops a
        table must update that sentence too. The count comes from the page, so this never needs a code change."""
        schema = dd.read_schema(MIGRATIONS)
        tables = [name for name, info in schema.items() if info["kind"] == "table"]
        views = [name for name, info in schema.items() if info["kind"] == "view"]
        stated = re.search(r"Of the \*\*(\d+) tables, (\d+) are LIVE\*\*.*?\*\*(\d+) are PLANNED\*\*",
                           DOC.read_text(encoding="utf-8"), flags=re.DOTALL)
        self.assertIsNotNone(stated, "data-dictionary.md lost its 'Of the **N tables, X are LIVE**' sentence")
        total, live, planned = (int(n) for n in stated.groups())
        self.assertEqual(len(tables), total, "update the table count in data-dictionary.md: " + ", ".join(tables))
        self.assertEqual(live + planned, total, stated.group(0))
        self.assertEqual(views, ["ProfessorAttemptTranscript"])
        self.assertEqual(next(iter(schema.values()))["user_version"], len(list(MIGRATIONS.glob("*.sql"))))

    def test_the_real_document_matches_the_schema(self):
        self.assertTrue(DOC.is_file(), DOC)
        code, out = self.run_main("--check", str(DOC))
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("OK "), out)

    def test_an_extra_column_in_the_schema_fails(self):
        folder = self.migrations_plus("ALTER TABLE Course_T ADD COLUMN ExtraNote TEXT;\n")
        code, out = self.run_main("--check", str(DOC), "--migrations", str(folder))
        self.assertEqual(code, 1, out)
        self.assertIn("Course_T.ExtraNote has no row", out)

    def test_an_extra_table_in_the_schema_fails(self):
        folder = self.migrations_plus("CREATE TABLE Extra_T (ExtraID INTEGER NOT NULL PRIMARY KEY);\n")
        code, out = self.run_main("--check", str(DOC), "--migrations", str(folder))
        self.assertEqual(code, 1, out)
        self.assertIn("table Extra_T has no '### Table: Extra_T' section", out)

    def test_a_row_for_a_column_that_does_not_exist_fails(self):
        text = DOC.read_text(encoding="utf-8").replace(
            "| CourseCode | TEXT |", "| NoSuchColumn | TEXT | | unused | invented | x |\n| CourseCode | TEXT |", 1)
        doc = self.tmp / "dd.md"
        doc.write_text(text, encoding="utf-8")
        code, out = self.run_main("--check", str(doc))
        self.assertEqual(code, 1, out)
        self.assertIn("Course_T.NoSuchColumn is not a column of Course_T", out)

    def test_a_changed_type_fails(self):
        text = DOC.read_text(encoding="utf-8").replace("| CourseCode | TEXT |", "| CourseCode | INTEGER |", 1)
        doc = self.tmp / "dd.md"
        doc.write_text(text, encoding="utf-8")
        code, out = self.run_main("--check", str(doc))
        self.assertEqual(code, 1, out)
        self.assertIn("Course_T.CourseCode is TEXT, the row says INTEGER", out)

    def test_only_the_first_table_of_a_section_holds_columns(self):
        text = ("### Table: A_T\n\n| Column | Type |\n|---|---|\n| AID | INTEGER |\n\nAllowed values:\n\n"
                "| Value | Meaning |\n|---|---|\n| red | a colour |\n\n## Next\n\n| Other | x |\n")
        found = dd.read_document(text)
        self.assertEqual(list(found), ["A_T"])
        self.assertEqual(list(found["A_T"]["rows"]), ["AID"])

    def test_skeleton_names_every_table_and_its_keys(self):
        code, out = self.run_main("--skeleton")
        self.assertEqual(code, 0)
        self.assertIn("### Table: SessionTurn_T", out)
        self.assertIn("### View: ProfessorAttemptTranscript", out)
        self.assertIn("FK Session_T.SessionID ON DELETE CASCADE", out)
        self.assertIn("CHECK: TurnNumber >= 1", out)
        self.assertIn("| Email | TEXT | NOT NULL, UNIQUE |", out)

    def test_a_missing_document_is_exit_2(self):
        code, out = self.run_main("--check", str(self.tmp / "missing.md"))
        self.assertEqual(code, 2, out)


class AdminGuideCommandsCase(unittest.TestCase):
    """Every subcommand `sprintforge --help` lists has a row in the admin guide's command table."""

    def subcommands(self):
        done = subprocess.run([sys.executable, "-B", str(REPO / "controller" / "sfctl.py"), "--help"],
                              capture_output=True, text=True, cwd=REPO, timeout=60)
        if done.returncode != 0:
            self.skipTest("controller/sfctl.py --help did not run here: " + done.stderr.strip()[-200:])
        match = re.search(r"\{([a-z0-9,-]+)\}", done.stdout)
        self.assertIsNotNone(match, done.stdout[:400])
        return match.group(1).split(",")

    def test_every_subcommand_has_a_row(self):
        self.assertTrue(ADMIN.is_file(), ADMIN)
        text = ADMIN.read_text(encoding="utf-8")
        rows = set(re.findall(r"^\|\s*`sprintforge ([a-z0-9-]+)", text, flags=re.MULTILINE))
        commands = self.subcommands()
        self.assertGreaterEqual(len(commands), 25, commands)
        missing = [name for name in commands if name not in rows]
        self.assertEqual(missing, [], "admin-guide.md has no command-table row for: " + ", ".join(missing))


class RegisterRoadmapLinksCase(unittest.TestCase):
    """known-issues.md and roadmap.md point at each other: every Roadmap cell names a real roadmap item that names
    that issue back, and every KI-NN the roadmap names is a row of the register."""

    def register_rows(self):
        text = REGISTER.read_text(encoding="utf-8")
        return {m.group(1): m.group(2).strip()
                for m in re.finditer(r"^\| (KI-\d+) \|.*\|([^|]*)\|\s*$", text, flags=re.MULTILINE)}

    def roadmap_items(self):
        parts = re.split(r"^### (R\d+):", ROADMAP.read_text(encoding="utf-8"), flags=re.MULTILINE)
        return {parts[i]: set(re.findall(r"KI-\d+", parts[i + 1])) for i in range(1, len(parts), 2)}

    def test_every_roadmap_cell_points_to_an_item_that_names_the_issue(self):
        rows, items = self.register_rows(), self.roadmap_items()
        self.assertGreaterEqual(len(rows), 30, rows)
        wrong = []
        for issue, cell in sorted(rows.items()):
            if cell == "none":
                continue
            if cell not in items:
                wrong.append(f"{issue} -> {cell} (no such roadmap item)")
            elif issue not in items[cell]:
                wrong.append(f"{issue} -> {cell} (that item does not name {issue})")
        self.assertEqual(wrong, [], "; ".join(wrong))

    def test_every_issue_the_roadmap_names_is_in_the_register(self):
        rows = self.register_rows()
        named = set().union(*self.roadmap_items().values())
        self.assertEqual(sorted(named - set(rows)), [])


if __name__ == "__main__":
    unittest.main()
