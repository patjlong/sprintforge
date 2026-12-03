"""Tests for tools/data_scan.py on synthetic diffs. Every number and address here is invented."""
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sprintforge_data_scan", REPO / "tools" / "data_scan.py")
scan = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = scan  # dataclasses look their module up here
SPEC.loader.exec_module(scan)

RULES = scan.Rules.from_dict(None)
# Look-alike values are built at run time, so this file's own lines pass the scan in the PR gate.
FAKE = "48392" + "0175"            # nine digits that are not on the invented list
SIZE = "66133" + "2572"            # nine digits with no student context
JMU = "jmu" + ".edu"


def added(path, *lines, new=False, start=1):
    """A unified=0 diff section that adds lines to path."""
    head = f"diff --git a/{path} b/{path}\n"
    head += "new file mode 100644\nindex 0000000..1111111\n--- /dev/null\n" if new else \
        "index 1111111..2222222 100644\n" f"--- a/{path}\n"
    head += f"+++ b/{path}\n@@ -0,0 +{start},{len(lines)} @@\n"
    return head + "".join(f"+{line}\n" for line in lines)


def severities(findings):
    return [(f.severity, f.file, f.line) for f in findings]


class ParseDiffTests(unittest.TestCase):
    def test_line_numbers_follow_the_new_file(self):
        diff = ("diff --git a/a.py b/a.py\nindex 1..2 100644\n--- a/a.py\n+++ b/a.py\n"
                "@@ -3,2 +3,3 @@\n context\n-old\n+new one\n+new two\n")
        parsed = scan.parse_diff(diff)
        self.assertEqual(parsed.added_lines, [("a.py", 4, "new one"), ("a.py", 5, "new two")])
        self.assertEqual(parsed.added_files, [])

    def test_new_and_binary_files_are_listed(self):
        diff = added("docs/x.md", "hello", new=True)
        diff += ("diff --git a/runtime/rec.wav b/runtime/rec.wav\nnew file mode 100644\nindex 0000000..abc\n"
                 "Binary files /dev/null and b/runtime/rec.wav differ\n")
        parsed = scan.parse_diff(diff)
        self.assertEqual([(f.path, f.binary) for f in parsed.added_files],
                         [("docs/x.md", False), ("runtime/rec.wav", True)])

    def test_removed_lines_are_ignored(self):
        diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +0,0 @@\n-jac = '" + FAKE + "'\n"
        self.assertEqual(scan.scan_diff(diff, RULES), [])


class JacTests(unittest.TestCase):
    def test_invented_numbers_pass(self):
        for number in ("000000001", "000000042", "123456789", "222222222", "900000002"):
            with self.subTest(number=number):
                self.assertEqual(scan.scan_line("t.py", 1, f'jac_number = "{number}"', RULES), [])
        # the repository rules also allow the invented numbers already used in tests and sample class lists
        repo_rules = scan.load_rules(REPO / ".github" / "review-rules.yml")
        for number in ("222333444", "555000111"):
            with self.subTest(number=number):
                self.assertEqual(scan.scan_line("t.py", 1, f'jac_number = "{number}"', repo_rules), [])

    def test_real_looking_jac_with_context_fails(self):
        found = scan.scan_line("controller/test_x.py", 7, '{"jac_number": "' + FAKE + '"}', RULES)
        self.assertEqual(severities(found), [("fail", "controller/test_x.py", 7)])
        self.assertNotIn(FAKE, found[0].message)  # a finding never repeats the value

    def test_nine_digits_without_context_only_warn(self):
        found = scan.scan_line("deploy/x.json", 3, f'"size": "{SIZE} bytes"', RULES)
        self.assertEqual(severities(found), [("warn", "deploy/x.json", 3)])

    def test_any_nine_digits_in_a_csv_fails(self):
        found = scan.scan_line("docs/demo-uploads/x.csv", 2, "Ann,Example," + FAKE, RULES)
        self.assertEqual([f.severity for f in found], ["fail"])

    def test_longer_numbers_hex_and_decimals_are_not_jac(self):
        for text in ("id " + FAKE + "0", f"sha 4e08c7a{FAKE}ff", f"pi 3.{FAKE}", f"v_{FAKE}", f"{FAKE}.5"):
            with self.subTest(text=text):
                self.assertEqual(scan.scan_line("a.py", 1, text, RULES), [])


class OtherRuleTests(unittest.TestCase):
    def test_jmu_addresses_fail_and_subdomains_count(self):
        for text in (f"mail someone@{JMU} now", f"x.y@dukes.{JMU}", f"a@cs.{JMU.upper()}."):
            with self.subTest(text=text):
                self.assertEqual([f.severity for f in scan.scan_line("a.md", 1, text, RULES)], ["fail"])
        self.assertEqual(scan.scan_line("a.md", 1, "jac-000000001@students.sprintforge.invalid", RULES), [])
        self.assertEqual(scan.scan_line("a.md", 1, f"x@{JMU}cation.example", RULES), [])

    def test_data_files_outside_demo_uploads_fail(self):
        diff = added("docs/roster.csv", "first_name,last_name,jac_number", new=True)
        diff += added("docs/demo-uploads/class.csv", "Ann,Example,000000002", new=True)
        found = scan.scan_diff(diff, RULES)
        self.assertEqual(severities(found), [("fail", "docs/roster.csv", 0)])

    def test_a_rename_or_copy_to_a_data_file_fails(self):
        diff = ("diff --git a/notes.txt b/docs/roster.csv\nsimilarity index 100%\n"
                "rename from notes.txt\nrename to docs/roster.csv\n")
        diff += ("diff --git a/a.txt b/runtime/take.wav\nsimilarity index 100%\n"
                 "copy from a.txt\ncopy to runtime/take.wav\n")
        diff += ("diff --git a/b.txt b/docs/demo-uploads/class.csv\nsimilarity index 100%\n"
                 "rename from b.txt\nrename to docs/demo-uploads/class.csv\n")
        self.assertEqual(severities(scan.scan_diff(diff, RULES)),
                         [("fail", "docs/roster.csv", 0), ("fail", "runtime/take.wav", 0)])

    def test_git_diff_shows_a_renamed_file_in_full(self):
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            def git(*args):
                subprocess.run(["git", "-c", "user.name=Example", "-c", "user.email=example@example.invalid",
                                "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)
            git("init", "-q")
            (root / "notes.txt").write_text("".join(f"line {i}\n" for i in range(20)), encoding="utf-8")
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            git("tag", "base")
            (root / "docs").mkdir()
            (root / "notes.txt").rename(root / "docs" / "roster.csv")
            git("add", "-A")
            git("commit", "-q", "-m", "rename")
            parsed = scan.parse_diff(scan.git_diff("base", root))
        self.assertEqual([f.path for f in parsed.added_files], ["docs/roster.csv"])
        self.assertEqual(len([line for line in parsed.added_lines if line[0] == "docs/roster.csv"]), 20)

    def test_recordings_fail_even_as_binary(self):
        diff = ("diff --git a/controller/answer.wav b/controller/answer.wav\nnew file mode 100644\n"
                "index 0000000..abc\nBinary files /dev/null and b/controller/answer.wav differ\n")
        self.assertEqual(severities(scan.scan_diff(diff, RULES)), [("fail", "controller/answer.wav", 0)])

    def test_private_keys_fail_outside_tests_and_warn_inside(self):
        header = "-----BEGIN " + "PRIVATE KEY-----"
        self.assertEqual([f.severity for f in scan.scan_line("deploy/key.pem", 1, header, RULES)], ["fail"])
        self.assertEqual([f.severity for f in scan.scan_line("controller/tests/test_x.py", 1, header, RULES)], ["warn"])
        rsa = "-----BEGIN RSA " + "PRIVATE KEY-----"
        self.assertEqual([f.severity for f in scan.scan_line("a.txt", 1, rsa, RULES)], ["fail"])

    def test_tokens(self):
        token = "ghp" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        self.assertEqual([f.severity for f in scan.scan_line("a.py", 1, f"t = '{token}'", RULES)], ["fail"])
        assigned = 'api_key = "' + "Zx9" * 9 + '"'
        self.assertEqual([f.severity for f in scan.scan_line("a.py", 1, assigned, RULES)], ["warn"])
        self.assertEqual(scan.scan_line("a.py", 1, "token = os.environ['GH_TOKEN']", RULES), [])

    def test_scan_text_checks_every_line(self):
        found = scan.scan_text(f"ok\nreach me at someone@{JMU}\n", RULES, "comment.md")
        self.assertEqual(severities(found), [("fail", "comment.md", 2)])

    def test_a_long_line_without_an_address_scans_in_linear_time(self):
        # The address pattern used to retry from every letter of a long run: 64 KB took about 20 s.
        import time
        started = time.monotonic()
        self.assertEqual(scan.scan_line("a.md", 1, "x" * 200_000, RULES), [])
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(len(scan.scan_line("a.md", 1, "x" * 5000 + f" a.b+c@dukes.{JMU}", RULES)), 1)


class CliTests(unittest.TestCase):
    def test_synthetic_diff_with_fake_jac_and_csv(self):
        diff = added("controller/test_fake.py", 'OTHER = {"jac_number": "' + FAKE + '"}', start=12)
        diff += added("docs/roster.csv", "Ann,Example,000000002", new=True)
        with tempfile.TemporaryDirectory() as temp:
            path, out = Path(temp) / "x.diff", Path(temp) / "out" / "data.json"
            path.write_text(diff, encoding="utf-8")
            with redirect_stdout(io.StringIO()) as printed:
                code = scan.main(["--diff", str(path), "--out", str(out), "--rules", str(Path(temp) / "none.yml")])
            report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(report["check"], "data")
        self.assertEqual(report["status"], "fail")
        self.assertEqual({(f["file"], f["line"]) for f in report["findings"]},
                         {("controller/test_fake.py", 12), ("docs/roster.csv", 0)})
        self.assertNotIn(FAKE, printed.getvalue())

    def test_clean_diff_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.diff"
            path.write_text(added("docs/a.md", "Use JAC 000000001 in examples."), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(scan.main(["--diff", str(path)]), 0)

    def test_repository_rules_file_parses_as_json_and_yaml(self):
        rules = scan.load_rules_file(REPO / ".github" / "review-rules.yml")
        self.assertIn("data_scan", rules)
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed; the JSON reading above is what the tools use")
        self.assertEqual(yaml.safe_load((REPO / ".github" / "review-rules.yml").read_text(encoding="utf-8")), rules)


if __name__ == "__main__":
    unittest.main()
