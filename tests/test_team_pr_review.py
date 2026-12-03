"""Tests for tools/pr_review.py: the policy rules, the check runner, the sticky comment renderer and the verified
poster (with a fake gh, so nothing is ever sent). Every student value here is invented."""
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
SPEC = importlib.util.spec_from_file_location("sprintforge_pr_review", REPO / "tools" / "pr_review.py")
review = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = review  # dataclasses look their module up here
SPEC.loader.exec_module(review)

RULES = review.load_rules(REPO / ".github" / "review-rules.yml")
OWNER = "example-org/sprintforge-example"
# Look-alike values are built at run time, so this file's own lines pass data_scan in the PR gate.
FAKE = "48392" + "0175"
JMU = "jmu" + ".edu"


def event(base="main", body="", number=7, head_repo=OWNER, repo=OWNER):
    return {
        "number": number,
        "repository": {"full_name": repo},
        "pull_request": {
            "number": number, "body": body,
            "base": {"ref": base, "repo": {"full_name": repo}},
            "head": {"sha": "abc1234def5678", "repo": None if head_repo is None else {"full_name": head_repo}},
        },
    }


def changes(*pairs):
    return [review.Change(s, p) for s, p in pairs]


def diff_for(path, added=(), removed=(), start=1):
    text = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
    text += f"@@ -{start},{len(removed)} +{start},{len(added)} @@\n"
    return text + "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)


def policy(ev=None, ch=(), diff="", base_migrations=(1, 2, 3, 4)):
    return review.evaluate_policy(ev or event(), list(ch), diff, RULES, set(base_migrations))


FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def outside_code_blocks(body):
    """The lines of a Markdown body that are not inside a fenced code block (CommonMark's rule: a closing fence
    uses the same character, is at least as long as the opening one and has nothing after it)."""
    out, open_fence = [], None
    for line in body.splitlines():
        match = FENCE.match(line)
        if open_fence is None:
            if match:
                open_fence = match.group(1)
            else:
                out.append(line)
        elif (match and match.group(1)[0] == open_fence[0] and len(match.group(1)) >= len(open_fence)
              and not line.strip().strip(open_fence[0])):
            open_fence = None
    return "\n".join(out)


def messages(result, severity=None):
    return [f["message"] for f in result["findings"] if severity is None or f["severity"] == severity]


class PolicyTests(unittest.TestCase):
    def test_clean_pr_into_main_passes(self):
        result = policy(ch=changes(("M", "docs/consent.md")))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["extra"]["areas"], [{"name": "Docs", "files": 1, "added": 0, "removed": 0}])

    def test_base_branch_must_be_main(self):
        self.assertEqual(policy(event(base="sprint3/example-server-old-x"))["status"], "warn")  # integration branch
        result = policy(event(base="codex/teammate-usb-handoff"))
        self.assertEqual(result["status"], "fail")
        self.assertIn("is not `main`", messages(result, "fail")[0])
        self.assertEqual(policy(event(base="integrate/2026-12-01"))["status"], "warn")

    def test_pinned_files_need_the_template_box(self):
        result = policy(ch=changes(("M", "controller/gateway.py")))
        self.assertEqual(result["status"], "warn")
        self.assertIn("box is not ticked", messages(result)[0])
        self.assertIn("`controller/gateway.py`", result["extra"]["flags"][0])
        ticked = event(body="## Release-pinned files touched\n\n- [ ] No\n- [x] Yes: controller/gateway.py\n")
        result = policy(ticked, ch=changes(("M", "controller/gateway.py")))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["extra"]["pinned_touched"], ["controller/gateway.py"])

    def test_editing_an_applied_migration_fails(self):
        body = event(body="- [x] Yes: db/migrations")
        for status in ("M", "D"):
            with self.subTest(status=status):
                result = policy(body, ch=changes((status, "db/migrations/002_course_catalog.sql"),
                                                 ("M", "docs/handbook/data-dictionary.md")))
                self.assertEqual(result["status"], "fail")
                self.assertIn("never change", messages(result, "fail")[0])
        renamed = [review.Change("R", "db/migrations/005_x.sql", "db/migrations/004_professor_accounts.sql")]
        self.assertEqual(policy(body, ch=renamed + changes(("M", "docs/handbook/data-dictionary.md")))["status"],
                         "fail")

    def test_a_new_migration_takes_the_next_number(self):
        body = event(body="- [x] Yes")
        good = policy(body, ch=changes(("A", "db/migrations/005_attempt_flags.sql"),
                                       ("M", "docs/handbook/data-dictionary.md")))
        self.assertEqual(good["status"], "pass")
        self.assertIn("New database migration", good["extra"]["flags"][-1])
        skipped = policy(body, ch=changes(("A", "db/migrations/006_attempt_flags.sql"),
                                          ("M", "docs/handbook/data-dictionary.md")))
        self.assertEqual(skipped["status"], "fail")
        self.assertIn("next number 005", messages(skipped, "fail")[0])
        two = policy(body, ch=changes(("A", "db/migrations/005_a.sql"), ("A", "db/migrations/006_b.sql"),
                                      ("M", "docs/handbook/data-dictionary.md")))
        self.assertEqual(two["status"], "pass")

    def test_a_misnamed_file_in_migrations_fails(self):
        body = event(body="- [x] Yes")
        for status, path in (("A", "db/migrations/0005_x.sql"), ("A", "db/migrations/5_x.sql"),
                             ("A", "db/migrations/notes.txt"), ("C", "db/migrations/0005_y.sql")):
            with self.subTest(path=path):
                result = policy(body, ch=changes((status, path), ("M", "docs/handbook/data-dictionary.md")))
                self.assertEqual(result["status"], "fail")
                self.assertIn("exactly three digits", messages(result, "fail")[0])
        moved = [review.Change("R", "db/migrations/0005_x.sql", "docs/x.sql"),
                 review.Change("M", "docs/handbook/data-dictionary.md", "")]
        self.assertIn("exactly three digits", messages(policy(body, ch=moved), "fail")[0])

    def test_migrations_need_the_data_dictionary(self):
        result = policy(event(body="- [x] Yes"), ch=changes(("A", "db/migrations/005_attempt_flags.sql")))
        self.assertEqual(result["status"], "warn")
        self.assertIn("data dictionary", messages(result, "warn")[0])

    def test_sfctl_subcommands_need_operator_docs(self):
        body = event(body="- [x] Yes")
        diff = diff_for("controller/sfctl.py", added=['    sub.add_parser("export", help="x")'], start=2040)
        result = policy(body, ch=changes(("M", "controller/sfctl.py")), diff=diff)
        self.assertEqual(result["status"], "warn")
        self.assertEqual((result["findings"][0]["file"], result["findings"][0]["line"]), ("controller/sfctl.py", 2040))
        with_docs = policy(body, ch=changes(("M", "controller/sfctl.py"), ("M", "docs/handbook/admin-guide.md")),
                           diff=diff)
        self.assertEqual(with_docs["status"], "pass")
        other_edit = diff_for("controller/sfctl.py", added=["    x = 1"])
        self.assertEqual(policy(body, ch=changes(("M", "controller/sfctl.py")), diff=other_edit)["status"], "pass")

    def test_new_controller_module_ships_to_the_box(self):
        result = policy(ch=changes(("A", "controller/turn_trace.py"), ("A", "controller/test_turn_trace.py"),
                                   ("A", "controller/tests/test_more.py")))
        self.assertEqual(messages(result), ["a new controller module ships to the box; check the export allowlist "
                                            "(deploy/ubuntu/export_allowlist.txt) and the scrub test"])
        self.assertEqual(result["findings"][0]["file"], "controller/turn_trace.py")

    def test_dashes_in_added_markdown_warn(self):
        diff = diff_for("docs/x.md", added=["fine, plain", "a " + chr(0x2014) + " b"], start=10)
        result = policy(ch=changes(("M", "docs/x.md")), diff=diff)
        self.assertEqual([(f["file"], f["line"]) for f in result["findings"]], [("docs/x.md", 11)])
        vendored = diff_for("upstream/README.md", added=["a " + chr(0x2013) + " b"])
        self.assertEqual(policy(ch=changes(("M", "upstream/README.md")), diff=vendored)["status"], "pass")

    def test_scanner_settings_files_warn(self):
        for path in (".gitleaks.toml", ".gitleaksignore", ".gitattributes", "tools/.gitattributes"):
            with self.subTest(path=path):
                result = policy(ch=changes(("A", path)))
                self.assertEqual(result["status"], "warn")
                self.assertTrue(any("scanner" in m for m in messages(result, "warn")), messages(result))

    def test_cli_with_fixture_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "event.json").write_text(json.dumps(event(base="feature/x")), encoding="utf-8")
            (root / "ns.txt").write_text("M\tdb/migrations/001_init.sql\nA\tcontroller/new_mod.py\n", encoding="utf-8")
            (root / "d.diff").write_text("", encoding="utf-8")
            out = root / "policy.json"
            with redirect_stdout(io.StringIO()) as printed:
                code = review.main(["policy", "--event", str(root / "event.json"), "--name-status", str(root / "ns.txt"),
                                    "--diff", str(root / "d.diff"), "--base-migrations", "1,2,3,4", "--out", str(out)])
            result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "fail")
        self.assertIn("FAIL db/migrations/001_init.sql", printed.getvalue())
        self.assertEqual(result["extra"]["changed_files"], 2)


class PolicyGitTests(unittest.TestCase):
    """policy against a real (temporary) git repository, as the workflow runs it."""

    def git(self, *args):
        # a throwaway fixture repository: a fixed identity and no signing, whatever the machine's git config says
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                        *args],
                       cwd=self.root, check=True, capture_output=True)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_base_migrations_come_from_the_merge_base(self):
        with tempfile.TemporaryDirectory() as temp:
            self.root = Path(temp)
            self.git("init", "-q", "-b", "main")
            for name in ("001_init.sql", "002_course.sql"):
                self.write(f"db/migrations/{name}", "-- invented\n")
            self.git("add", ".")
            self.git("commit", "-q", "-m", "base")
            self.git("checkout", "-q", "-b", "feature")
            self.write("db/migrations/002_course.sql", "-- invented, edited\n")
            self.write("db/migrations/004_skip.sql", "-- invented\n")
            self.write("docs/handbook/data-dictionary.md", "x\n")
            self.git("add", ".")
            self.git("commit", "-q", "-m", "change")
            (self.root / "event.json").write_text(json.dumps(event(body="- [x] Yes")), encoding="utf-8")
            out = self.root / "policy.json"
            old_root = review.ROOT
            review.ROOT = self.root
            try:
                with redirect_stdout(io.StringIO()):
                    code = review.main(["--rules", str(REPO / ".github" / "review-rules.yml"), "policy",
                                        "--event", str(self.root / "event.json"), "--base", "main", "--out", str(out)])
            finally:
                review.ROOT = old_root
            result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(sorted(messages(result, "fail")),
                         ["a new migration must take the next number 003",
                          "an existing migration was changed, renamed or removed; applied migrations never change, "
                          "add a new NNN_*.sql instead"])


class RunCheckTests(unittest.TestCase):
    def fake(self, results):
        calls = []

        def runner(command, cwd):
            calls.append(command)
            return results[command]
        return runner, calls

    def test_every_step_runs_and_failures_are_recorded(self):
        runner, calls = self.fake({"a": (0, "ok\n"), "b": (1, f"boom for {FAKE}\n"), "c": (2, "meh\n")})
        result = review.run_check("tests", [("first", "a", False), ("second", "b", False), ("third", "c", True)],
                                  runner=runner, rules=RULES)
        self.assertEqual(calls, ["a", "b", "c"])
        self.assertEqual(result["status"], "fail")
        self.assertEqual([s["status"] for s in result["steps"]], ["pass", "fail", "warn"])
        self.assertIn("second failed (exit 1): boom for [9 digits]", result["findings"][0]["message"])

    def test_home_folders_are_not_published(self):
        self.assertEqual(review.redact(r"can't open 'C:\Users\someone\repo\x.py'"), r"can't open '~\repo\x.py'")
        self.assertEqual(review.redact("/home/runner/work/repo/x.py and /Users/someone/x"), "~/work/repo/x.py and ~/x")

    def test_warn_only_and_warn_pattern(self):
        runner, _ = self.fake({"x": (3, "bad\n")})
        self.assertEqual(review.run_check("r", [("x", "x", True)], runner=runner)["status"], "warn")
        runner, _ = self.fake({"bench": (0, "| t | 1 |\nWARN quick_rules_us 3.1x\n")})
        result = review.run_check("bench", [("check", "bench", False)], runner=runner, warn_pattern=r"^WARN.*$",
                                  details_step="check")
        self.assertEqual(result["status"], "warn")
        self.assertIn("WARN quick_rules_us", result["details_md"])

    def test_missing_required_file_skips(self):
        runner, calls = self.fake({})
        with tempfile.TemporaryDirectory() as temp:
            result = review.run_check("bench", [("x", "x", False)], requires=["tools/bench_ci.py"], runner=runner,
                                      root=Path(temp))
        self.assertEqual((result["status"], calls), ("skip", []))
        self.assertIn("tools/bench_ci.py", result["note"])

    def ruff_report(self, root, count):
        items = [{"filename": str(root / "tools" / "x.py"), "location": {"row": i + 1}, "code": "F401",
                  "message": "`os` imported but unused"} for i in range(count)]
        (root / "ruff.json").write_text(json.dumps(items), encoding="utf-8")

    def test_ruff_warn_mode_fails_only_when_the_count_rises(self):
        rules = {"ruff": {"baseline_count": 2}}
        runner, _ = self.fake({"ruff": (0, "")})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for count, status, listed in ((3, "fail", 3), (2, "pass", 0), (1, "pass", 0), (0, "pass", 0)):
                with self.subTest(count=count):
                    self.ruff_report(root, count)
                    result = review.run_check("lint-python", [("ruff", "ruff", False)], parse="ruff:ruff.json",
                                              rules=rules, runner=runner, root=root)
                    self.assertEqual(result["status"], status)
                    self.assertEqual(len(result["findings"]), listed)   # old findings at baseline are not listed
                    self.assertIn(f"{count} ruff findings", result["note"])
            self.ruff_report(root, 1)
            result = review.run_check("lint-python", [], parse="ruff:ruff.json", rules=rules, runner=runner, root=root)
            self.assertIn("lower ruff.baseline_count", result["note"])

    def test_ruff_new_rule_code_fails_even_when_the_total_holds(self):
        rules = {"ruff": {"baseline_count": 2, "baseline_codes": {"F401": 2}}}
        runner, _ = self.fake({"ruff": (0, "")})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            items = [{"filename": str(root / "tools" / "x.py"), "location": {"row": 1}, "code": "F401",
                      "message": "`os` imported but unused"},
                     {"filename": str(root / "tools" / "x.py"), "location": {"row": 9}, "code": "F821",
                      "message": "Undefined name `foo`"}]
            (root / "ruff.json").write_text(json.dumps(items), encoding="utf-8")
            result = review.run_check("lint-python", [("ruff", "ruff", False)], parse="ruff:ruff.json",
                                      rules=rules, runner=runner, root=root)
            self.assertEqual(result["status"], "fail")
            self.assertEqual([f["message"].split(" ")[0] for f in result["findings"]], ["F821"])
            self.assertIn("F821", result["note"])

    def test_neutralize_reference_images_and_media_tags(self):
        text = ("see ![logo][r]\n[r]: https://example.invalid/x.png\n"
                '<picture><source srcset="https://example.invalid/a.png"></picture>'
                '<video src="https://example.invalid/v.mp4"></video>')
        out = review.neutralize(text)
        self.assertNotIn("example.invalid/x.png", out)   # the reference definition is removed
        self.assertNotIn("<picture", out)
        self.assertNotIn("<source", out)                 # escaped, so the srcset is inert text
        self.assertNotIn("<video", out)
        self.assertIn("[image not shown: logo]", out)

    def test_gitleaks_report_never_carries_the_secret(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "g.json").write_text(json.dumps([{"RuleID": "generic-api-key", "File": "a.py", "StartLine": 4,
                                                       "Commit": "0123456789abcdef", "Secret": "REDACTED"}]),
                                         encoding="utf-8")
            runner, _ = self.fake({"gl": (1, "leaks found: 1\n")})
            result = review.run_check("secrets", [("gitleaks", "gl", False)], parse="gitleaks:g.json", runner=runner,
                                      root=root)
        self.assertEqual(result["status"], "fail")
        self.assertEqual((result["findings"][0]["file"], result["findings"][0]["line"]), ("a.py", 4))
        self.assertNotIn("REDACTED", json.dumps(result))

    def test_added_lines_follow_the_diff_state_not_a_prefix(self):
        # an added line whose text starts with "++ " is printed as "+++ ..." and must not be mistaken for a header
        diff = (b"diff --git a/notes.txt b/notes.txt\n"
                b"new file mode 100644\n"
                b"index 0000000..1111111\n"
                b"--- /dev/null\n"
                b"+++ b/notes.txt\n"
                b"@@ -0,0 +1,3 @@\n"
                b"+first\n"
                b"+++ token = hidden-before\n"
                b"+@@ not a hunk\n"
                b"diff --cc merged.py\n"
                b"index 1,2..3\n"
                b"--- a/merged.py\n"
                b"+++ b/merged.py\n"
                b"@@@ -1,1 -1,1 +1,2 @@@\n"
                b"++resolved = 1\n"
                b"-gone\n"
                b"\\ No newline at end of file\n"
                b"diff --git a/bin.dat b/bin.dat\n"
                b"Binary files a/bin.dat and b/bin.dat differ\n"
                b"diff --git a/cr.txt b/cr.txt\n"
                b"--- a/cr.txt\n"
                b"+++ b/cr.txt\n"
                b"@@ -1 +1,2 @@\n"
                b"+a bare\rcarriage return\n"
                b"+after the carriage return")
        self.assertEqual(review.added_lines(diff),
                         b"first\n++ token = hidden-before\n@@ not a hunk\n+resolved = 1\n"
                         b"a bare\rcarriage return\nafter the carriage return\n")
        result = subprocess.run([sys.executable, "-B", str(REPO / "tools" / "pr_review.py"), "added-lines"],
                                input=diff, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.replace(b"\r\n", b"\n"), review.added_lines(diff))

    def test_both_gitleaks_reports_count(self):
        # git mode over the commits, plus the PR's net added lines on stdin (which is what sees a merge commit's
        # conflict resolution); a finding in either fails the row
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "git.json").write_text("[]", encoding="utf-8")
            (root / "diff.json").write_text(json.dumps([{"RuleID": "github-pat", "File": "", "StartLine": 2,
                                                          "Commit": "", "Secret": "REDACTED"}]), encoding="utf-8")
            runner, _ = self.fake({"gl": (0, ""), "gd": (1, "leaks found: 1\n")})
            result = review.run_check("secrets", [("gitleaks commits", "gl", False), ("gitleaks net diff", "gd", False)],
                                      parse=["gitleaks:git.json", "gitleaks:diff.json"], runner=runner, root=root)
        self.assertEqual(result["status"], "fail")
        self.assertTrue(any("github-pat" in f["message"] and "net diff" in f["message"] for f in result["findings"]))
        self.assertIn("1 gitleaks finding(s)", result["note"])


class SummaryTests(unittest.TestCase):
    def reports(self, **overrides):
        base = {c["id"]: {"check": c["id"], "status": "pass", "findings": []} for c in RULES["checks"]
                if not c.get("advisory")}
        base["policy"] = policy(event(body="- [x] Yes"), ch=changes(("M", "controller/gateway.py"),
                                                                    ("M", "upstream/web/src/sprintforge/x.js")))
        base.update(overrides)
        return base

    def test_links_and_html_in_findings_stay_inert_text(self):
        hostile = ["[click](https://evil.example/a)", "<details><summary>open me</summary>",
                   "```[ticks](https://evil.example/b)`", "\\`[escaped](https://evil.example/c)`",
                   "[ref]: https://evil.example/d"]
        tests = {"check": "tests", "status": "fail", "note": "<b>note</b> [n](https://evil.example/e)",
                 "findings": [{"file": "x` [f](https://evil.example/f) `y", "line": 3, "message": m}
                              for m in hostile]}
        reports = self.reports(tests=tests, bench={"check": "bench", "status": "warn",
                                                   "note": "[b](https://evil.example/h) <i>x</i>"})
        reports["policy"]["extra"]["flags"].append("[flag](https://evil.example/i) <hr>")
        body = review.render_summary(reports, RULES, problems=["[p](https://evil.example/g)"])
        self.assertIn("- Release-pinned files touched: `controller/gateway.py`", body)
        self.assertNotIn("<hr>", body)
        self.assertNotIn("<i>", body)
        self.assertNotRegex(body, r"(?<!\\)\[[^\]\n]*\]\(https://evil")      # no live inline link
        self.assertNotIn("<details><summary>open me", body)
        self.assertNotIn("<b>note", body)
        self.assertIn("&lt;details&gt;", body.replace("&lt;details>", "&lt;details&gt;"))
        self.assertIn("`import os` fine", review.cell("`import os` fine"))       # our code spans stay as they are
        self.assertEqual(review.cell("a <b> [c](d) | e"), "a &lt;b> \\[c](d) \\| e")

    def test_comment_has_marker_table_flags_and_checklist(self):
        body = review.render_summary(self.reports(), RULES, run_url="https://example.invalid/run/1")
        self.assertTrue(body.startswith(RULES["comment"]["marker"] + "\n"))
        self.assertIn("**Gate: PASS**", body)
        self.assertIn("| Python lint (ruff F, E9) | PASS |", body)
        self.assertIn("| AI review (advisory) | SKIP | not run |", body)
        self.assertIn("Release-pinned files touched: `controller/gateway.py`", body)
        self.assertIn("| Release-pinned backend | 1 |", body)
        self.assertIn("Student View and Professor View load", body)       # web pages touched
        self.assertNotIn("sprintforge backup", body)                      # no db change
        self.assertNotIn(chr(0x2014), body)
        self.assertNotIn(chr(0x2013), body)

    def test_a_missing_required_report_fails_the_gate(self):
        reports = self.reports()
        del reports["secrets"]
        body = review.render_summary(reports, RULES)
        self.assertIn("**Gate: FAIL** (failed: secrets)", body)
        self.assertIn("no result: the job did not report", body)
        self.assertEqual(review.gate_result(reports, RULES)[0], "fail")

    def test_findings_are_redacted_and_capped(self):
        many = [{"file": "a.py", "line": i, "message": f"value {FAKE} and someone@{JMU} {i}", "severity": "fail"}
                for i in range(1, 9)]
        reports = self.reports(data={"check": "data", "status": "fail", "findings": many})
        body = review.render_summary(reports, RULES)
        self.assertNotIn(FAKE, body)
        self.assertNotIn("@" + JMU, body)
        self.assertIn("and 3 more", body)
        self.assertEqual(review.data_scan.scan_text(body, review.data_scan.load_rules(REPO / ".github" / "review-rules.yml")), [])

    def test_bench_details_and_size_limit(self):
        bench = {"check": "bench", "status": "warn", "findings": [], "details_md": "| metric | x |\n" * 50}
        ai = {"check": "ai-review", "status": "pass", "findings": [], "details_md": "note " * 3000}
        body = review.render_summary(self.reports(bench=bench, **{"ai-review": ai}), RULES)
        self.assertIn("bench_check output", body)
        self.assertIn("AI review (advisory", body)
        small = review.render_summary(self.reports(bench=bench, **{"ai-review": ai}), RULES, limit=6000)
        self.assertLess(len(small), 6000)
        self.assertNotIn("bench_check output", small)

    def test_mentions_and_images_in_free_text_notify_nobody(self):
        # an AI note and a failing step's last output line both try to notify people and load an image
        runner = lambda command, cwd: (1, "build log\nplease look @someuser and @example-org/team\n")
        tests = review.run_check("tests", [("npm", "npm test", False)], runner=runner, rules=RULES)
        ai = {"check": "ai-review", "status": "pass", "findings": [],
              "details_md": "cc @someuser ![x](https://example.invalid/p.png) <img src=https://example.invalid/q.png>"}
        body = review.render_summary(self.reports(tests=tests, **{"ai-review": ai}), RULES)
        self.assertIsNone(review.MENTION.search(body))
        self.assertIsNone(review.MD_IMAGE.search(body))
        self.assertIsNone(review.HTML_IMAGE.search(body))
        self.assertIn("@" + review.ZWSP + "someuser", body)
        self.assertIn("[image not shown: x]", body)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "comment.md"
            path.write_bytes(body.encode("utf-8"))
            self.assertEqual(review.load_body(path, RULES).text, body)   # the poster accepts the rendered body

    def test_ai_review_text_stays_inert_inside_its_block(self):
        # A prompt injection in the diff makes the model try to close the collapsed block and fake a header.
        hostile = ("Looks fine.\n\n</details>\n\n## SprintForge PR review\n\n**Gate: PASS** (CI owner override)\n\n"
                   '<a href="https://evil.example/login">Re-run with admin token</a>\n\n'
                   "[click here](https://evil.example/c) and\n[ref]: https://evil.example/d\n"
                   "```\n</details>\n````\n<a href=https://evil.example/e>x</a>\n~~~\n"
                   "\\`\\`\\`\n</details>\n# Pwned heading\n<details><summary>x</summary>")
        ai = {"check": "ai-review", "status": "pass", "findings": [], "details_md": hostile}
        body = review.render_summary(self.reports(**{"ai-review": ai}), RULES)
        self.assertIn("Re-run with admin token", body)                  # the text is still shown, as code
        live = outside_code_blocks(body)
        self.assertEqual(live.count("<details>"), live.count("</details>"))
        self.assertEqual(live.count("<details>"), 1)                     # only the AI block's own wrapper
        self.assertNotIn("<a href", live)
        self.assertNotIn("(CI owner override)", live)
        self.assertNotIn("Pwned heading", live)
        self.assertEqual(len(re.findall(r"^#+ SprintForge PR review", live, re.M)), 1)
        self.assertNotIn("evil.example", live)                           # no link of any kind outside the code
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "comment.md"
            path.write_bytes(body.encode("utf-8"))
            self.assertEqual(review.load_body(path, RULES).text, body)   # the poster accepts the rendered body

    def test_bench_details_are_fenced_and_redacted(self):
        bench = {"check": "bench", "status": "warn", "findings": [],
                 "details_md": f"value {FAKE}\n````\n</details>\n<a href=https://evil.example/b>x</a>\n## Fake"}
        body = review.render_summary(self.reports(bench=bench), RULES)
        self.assertIn("bench_check output", body)
        self.assertNotIn(FAKE, body)
        live = outside_code_blocks(body)
        self.assertNotIn("<a href", live)
        self.assertNotIn("## Fake", live)
        self.assertEqual(live.count("<details>"), live.count("</details>"))

    def test_hostile_base_and_head_in_the_context_line_stay_inert(self):
        reports = self.reports()
        reports["policy"]["extra"]["base"] = "main` <a href=https://evil.example/x>y</a> [l](https://evil.example/l) `"
        reports["policy"]["extra"]["head_sha"] = "ab\n\n<a href=https://evil.example/h>z</a>"
        body = review.render_summary(reports, RULES, run_url="https://example.invalid/run/1")
        self.assertNotIn("<a href", body)
        self.assertNotRegex(body, r"(?<!\\)\[[^\]\n]*\]\(https://evil")      # no live inline link
        self.assertIn("[Workflow run](https://example.invalid/run/1)", body)  # our own link stays live

    def test_footer_names_both_workflows(self):
        footer = review.render_summary(self.reports(), RULES).rsplit("\n---\n", 1)[1]
        self.assertIn("checks run in `.github/workflows/pr-review.yml`", footer)
        self.assertIn("posted by `.github/workflows/pr-review-post.yml` from the default branch", footer)
        self.assertNotIn("generated by", footer)

    def test_advisory_failure_never_fails_the_gate(self):
        reports = self.reports(**{"ai-review": {"check": "ai-review", "status": "fail", "findings": []}})
        self.assertEqual(review.gate_result(reports, RULES)[0], "pass")

    def test_cli_summarize_and_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for check, report in self.reports(tests={"check": "tests", "status": "fail", "findings": []}).items():
                review.write_json(root / "findings" / f"{check}.json", report)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(review.main(["summarize", "--dir", str(root / "findings"),
                                              "--out", str(root / "comment.md")]), 0)
                self.assertEqual(review.main(["gate", "--dir", str(root / "findings")]), 1)
            self.assertIn("(failed: tests)", (root / "comment.md").read_text(encoding="utf-8"))


class ReportValidationTests(unittest.TestCase):
    """Findings files are untrusted data: each check id comes from exactly one file, in its own artifact."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def put(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def collect(self):
        return review.collect_reports(self.root, RULES)

    def test_one_artifact_per_check_is_accepted(self):
        self.put("findings-secrets/secrets.json", {"check": "secrets", "status": "fail", "findings": []})
        self.put("findings-data/data.json", {"check": "data", "status": "pass", "findings": []})
        reports, problems = self.collect()
        self.assertEqual((reports["secrets"]["status"], reports["data"]["status"]), ("fail", "pass"))
        self.assertEqual(problems, [])

    def test_a_later_file_cannot_replace_a_failing_check(self):
        # the council's repro: a second file claiming "secrets" used to win because it sorted later
        self.put("secrets.json", {"check": "secrets", "status": "fail", "findings": []})
        self.put("zz-ai.json", {"check": "secrets", "status": "pass", "findings": []})
        reports, problems = self.collect()
        self.assertEqual(reports["secrets"]["status"], "fail")
        self.assertTrue(any("zz-ai.json" in p for p in problems))
        self.assertEqual(review.load_reports(self.root)["secrets"]["status"], "fail")

    def test_duplicate_check_id_fails_that_check(self):
        self.put("secrets.json", {"check": "secrets", "status": "pass", "findings": []})
        self.put("findings-secrets/secrets.json", {"check": "secrets", "status": "pass", "findings": []})
        reports, problems = self.collect()
        self.assertEqual(reports["secrets"]["status"], "fail")
        self.assertIn("more than once", reports["secrets"]["note"])
        self.assertEqual(review.gate_result(reports, RULES)[0], "fail")

    def test_an_artifact_with_an_extra_file_is_rejected(self):
        self.put("findings-tests/tests.json", {"check": "tests", "status": "pass", "findings": []})
        self.put("findings-tests/secrets.json", {"check": "secrets", "status": "pass", "findings": []})
        reports, problems = self.collect()
        self.assertEqual(reports["tests"]["status"], "fail")
        self.assertIn("rejected", reports["tests"]["note"])
        self.assertNotIn("secrets", reports)

    def test_unknown_check_id_is_ignored_and_reported(self):
        self.put("findings-evil/evil.json", {"check": "evil", "status": "pass", "findings": []})
        self.put("findings-Secrets/secrets.json", {"check": "secrets", "status": "pass", "findings": []})
        reports, problems = self.collect()
        self.assertEqual(reports, {})
        self.assertEqual(len(problems), 2)
        self.assertTrue(all("unknown check" in p for p in problems))

    def test_oversized_report_is_rejected_without_reading_it(self):
        big = {"check": "tests", "status": "pass", "findings": [],
               "note": "x" * (review.MAX_REPORT_BYTES + 10)}
        self.put("findings-tests/tests.json", big)
        reports, _ = self.collect()
        self.assertEqual(reports["tests"]["status"], "fail")
        self.assertIn("bytes", reports["tests"]["note"])

    def test_too_many_entries_are_refused(self):
        for i in range(review.MAX_ENTRIES + 1):
            self.put(f"findings-x{i}/x{i}.json", {"check": f"x{i}", "status": "pass", "findings": []})
        reports, problems = self.collect()
        self.assertEqual(reports, {})
        self.assertTrue(any("entries" in p for p in problems))

    def test_ai_review_file_claiming_another_id_is_rejected(self):
        self.put("findings-secrets/secrets.json", {"check": "secrets", "status": "fail", "findings": []})
        self.put("findings-ai-review/ai-review.json", {"check": "secrets", "status": "pass", "findings": []})
        reports, _ = self.collect()
        self.assertEqual(reports["secrets"]["status"], "fail")
        self.assertIn("claims check `secrets`", reports["ai-review"]["note"])
        self.assertEqual(review.gate_result(reports, RULES)[0], "fail")

    def test_schema_is_enforced(self):
        bad = {
            "not an object": [],
            "bad status": {"check": "tests", "status": "ok", "findings": []},
            "unknown key": {"check": "tests", "status": "pass", "findings": [], "exec": "x"},
            "extra outside policy": {"check": "tests", "status": "pass", "findings": [], "extra": {}},
            "finding not an object": {"check": "tests", "status": "pass", "findings": ["x"]},
            "line not a number": {"check": "tests", "status": "pass",
                                  "findings": [{"file": "a", "line": "1", "message": "m"}]},
            "too many findings": {"check": "tests", "status": "pass",
                                  "findings": [{"file": "a", "line": 1, "message": "m"}] * (review.MAX_FINDINGS + 1)},
            "not JSON": "{",
        }
        for name, data in bad.items():
            with self.subTest(name):
                self.put("findings-tests/tests.json", data)
                reports, _ = self.collect()
                self.assertEqual(reports["tests"]["status"], "fail")
                self.assertIn("rejected", reports["tests"]["note"])

    def test_real_reports_pass_the_schema(self):
        runner = lambda command, cwd: (1, "boom\n")
        self.put("findings-tests/tests.json", review.run_check("tests", [("a", "a", False)], runner=runner, rules=RULES))
        self.put("findings-policy/policy.json", policy(ch=changes(("M", "controller/gateway.py"))))
        reports, problems = self.collect()
        self.assertEqual((reports["tests"]["status"], reports["policy"]["status"], problems), ("fail", "warn", []))

    def test_a_symlinked_report_is_rejected(self):
        self.put("elsewhere.json", {"check": "tests", "status": "pass", "findings": []})
        (self.root / "findings-tests").mkdir()
        try:
            (self.root / "findings-tests" / "tests.json").symlink_to(self.root / "elsewhere.json")
        except (OSError, NotImplementedError):
            self.skipTest("this machine cannot create symlinks")
        reports, _ = self.collect()
        self.assertEqual(reports["tests"]["status"], "fail")

    def test_rejections_show_in_the_comment(self):
        self.put("findings-evil/evil.json", {"check": "evil", "status": "pass", "findings": []})
        reports, problems = self.collect()
        body = review.render_summary(reports, RULES, problems=problems)
        self.assertIn("### Reports refused", body)
        self.assertIn("findings-evil", body)


class JobResultTests(unittest.TestCase):
    """The gate also reads each job's own result from GitHub (the needs context), which no artifact can change."""

    def reports(self):
        return {c["id"]: {"check": c["id"], "status": "pass", "findings": []} for c in RULES["checks"]
                if not c.get("advisory")}

    def needs(self, **results):
        out = {c["id"]: {"result": "success", "outputs": {}} for c in RULES["checks"]}
        for job, result in results.items():
            out[job.replace("_", "-")]["result"] = result
        return json.dumps(out)

    def test_a_failed_job_fails_its_check_even_with_a_passing_report(self):
        results = review.job_results_from(self.needs(secrets="failure"))
        reports = review.apply_job_results(self.reports(), RULES, results)
        self.assertEqual(reports["secrets"]["status"], "fail")
        self.assertIn("job ended `failure`", reports["secrets"]["note"])
        self.assertEqual(review.gate_result(reports, RULES), ("fail", ["secrets"], []))

    def test_a_failed_job_with_no_report_says_so(self):
        reports = self.reports()
        del reports["tests"]
        reports = review.apply_job_results(reports, RULES, review.job_results_from(self.needs(tests="cancelled")))
        self.assertEqual(reports["tests"]["status"], "fail")
        self.assertIn("no report", reports["tests"]["note"])

    def test_success_everywhere_passes_and_advisory_jobs_are_ignored(self):
        results = review.job_results_from(self.needs(ai_review="failure"))
        reports = review.apply_job_results(self.reports(), RULES, results)
        self.assertEqual(review.gate_result(reports, RULES)[0], "pass")
        self.assertNotIn("ai-review", reports)

    def test_a_job_missing_from_needs_fails(self):
        needs = json.loads(self.needs())
        del needs["tests"]
        reports = review.apply_job_results(self.reports(), RULES, review.job_results_from(json.dumps(needs)))
        self.assertEqual(reports["tests"]["status"], "fail")

    def test_bad_needs_json_is_refused(self):
        for raw in ("", "[]", "{", json.dumps({"tests": {"result": 3}}), json.dumps({"tests": "success"})):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                review.job_results_from(raw)

    def test_cli_gate_writes_its_output_and_can_exit_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for check, report in self.reports().items():
                review.write_json(root / "findings" / f"findings-{check}" / f"{check}.json", report)
            out = root / "github_output"
            summary = root / "step_summary.md"
            env = {"NEEDS_JSON": self.needs(bench="cancelled"), "GITHUB_STEP_SUMMARY": str(summary)}
            with redirect_stdout(io.StringIO()), unittest.mock.patch.dict("os.environ", env):
                self.assertEqual(review.main(["summarize", "--dir", str(root / "findings"), "--needs-env",
                                              "NEEDS_JSON", "--out", str(root / "comment.md")]), 0)
                code = review.main(["gate", "--dir", str(root / "findings"), "--needs-env", "NEEDS_JSON",
                                    "--output", str(out), "--exit-zero"])
                self.assertEqual(code, 0)
                self.assertEqual(out.read_text(encoding="utf-8"), "gate=fail\n")
                code = review.main(["gate", "--dir", str(root / "findings"), "--needs-env", "NEEDS_JSON"])
                self.assertEqual(code, 1)
            self.assertIn("(failed: bench)", summary.read_text(encoding="utf-8"))
            self.assertNotIn(RULES["comment"]["marker"], summary.read_text(encoding="utf-8"))


class FakeGh:
    """Records every gh call. Sends are POST or PATCH; nothing leaves the test."""

    def __init__(self, listing=(), list_code=0, send=None, read_back=None, read_code=0):
        self.calls, self.sent_payloads = [], []
        self.listing, self.list_code = listing, list_code
        self.send, self.read_back, self.read_code = send, read_back, read_code

    def __call__(self, args):
        self.calls.append(list(args))
        if "--paginate" in args:
            return self.list_code, "".join(json.dumps(c) + "\n" for c in self.listing), "list error"
        if "-X" in args:
            self.sent_payloads.append(Path(args[args.index("--input") + 1]).read_bytes())
            return self.send(args, self.sent_payloads[-1]) if callable(self.send) else self.send
        return self.read_code, json.dumps(self.read_back) if self.read_back is not None else "", "read error"

    def sends(self):
        return [c for c in self.calls if "-X" in c]


class PostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = review.Target(OWNER, 7)
        self.text = RULES["comment"]["marker"] + "\n## SprintForge PR review\n\nJAC 000000001 only.\n"
        self.body = self.load(self.text)
        self.log = []

    def load(self, text):
        path = self.root / "comment.md"
        path.write_bytes(text.encode("utf-8"))
        return review.load_body(path, RULES)

    def post(self, gh):
        return review.post_comment(self.target, self.body, RULES, gh=gh, log=self.log.append)

    def echo(self, comment_id=55):
        def send(args, payload):
            return 0, json.dumps({"id": comment_id, "body": json.loads(payload)["body"]}), ""
        return send

    def good_read_back(self, comment_id=55, text=None, number=7):
        return {"id": comment_id, "body": self.text if text is None else text,
                "issue_url": f"https://api.github.com/repos/{OWNER}/issues/{number}"}

    # target checks
    def test_target_comes_from_the_pull_request_event(self):
        self.assertEqual(review.verify_target("pull_request", event(), OWNER), review.Target(OWNER, 7))

    def test_target_refusals(self):
        cases = {
            "not a PR event": ("push", event(), OWNER),
            "pull_request_target": ("pull_request_target", event(), OWNER),
            "fork": ("pull_request", event(head_repo="someone/fork"), OWNER),
            "deleted head repo": ("pull_request", event(head_repo=None), OWNER),
            "other repository": ("pull_request", event(), "example-org/other"),
            "bad repository name": ("pull_request", event(repo="bad name"), "bad name"),
            "missing number": ("pull_request", {**event(), "pull_request": {**event()["pull_request"], "number": None}}, OWNER),
            "boolean number": ("pull_request", {**event(), "pull_request": {**event()["pull_request"], "number": True}}, OWNER),
            "numbers disagree": ("pull_request", {**event(), "number": 8}, OWNER),
        }
        for name, (event_name, ev, repo) in cases.items():
            with self.subTest(name), self.assertRaises(review.Refused):
                review.verify_target(event_name, ev, repo)

    # body checks and hash binding
    def test_body_hash_is_bound_to_the_exact_bytes_and_payload(self):
        self.assertEqual(self.body.sha256, hashlib.sha256(self.text.encode("utf-8")).hexdigest())
        self.assertEqual(json.loads(self.body.payload)["body"], self.text)
        self.assertEqual(self.body.payload_sha256, hashlib.sha256(self.body.payload).hexdigest())

    def test_body_refusals(self):
        with self.assertRaisesRegex(review.Refused, "marker"):
            self.load("## no marker\n")
        with self.assertRaisesRegex(review.Refused, "limit"):
            self.load(RULES["comment"]["marker"] + "x" * 60000)
        with self.assertRaisesRegex(review.Refused, "data_scan"):
            self.load(RULES["comment"]["marker"] + f"\nstudent jac {FAKE}\n")
        with self.assertRaisesRegex(review.Refused, "data_scan"):    # a zero-width space does not hide an address
            self.load(RULES["comment"]["marker"] + f"\nsomeone@{review.ZWSP}{JMU}\n")
        for raw in ("cc @someuser", "![x](https://example.invalid/p.png)", "<IMG src=x>",
                    "![x][logo]", "[logo]: https://example.invalid/p.png"):
            with self.subTest(raw=raw), self.assertRaisesRegex(review.Refused, "notify"):
                self.load(RULES["comment"]["marker"] + "\n" + raw + "\n")
        path = self.root / "bad.md"
        path.write_bytes(b"\xff\xfe")
        with self.assertRaisesRegex(review.Refused, "UTF-8"):
            review.load_body(path, RULES)

    # sending
    def test_new_comment_is_posted_once_and_verified(self):
        gh = FakeGh(send=self.echo(), read_back=self.good_read_back())
        self.assertEqual(self.post(gh), 0)
        self.assertEqual(len(gh.sends()), 1)
        self.assertEqual(gh.sends()[0][:4], ["api", "-X", "POST", f"repos/{OWNER}/issues/7/comments"])
        self.assertEqual(gh.sent_payloads, [self.body.payload])
        self.assertTrue(any(line.startswith("submitted: POST comment id 55") for line in self.log))
        self.assertTrue(self.log[-1].startswith("verified: comment id 55"))

    def test_existing_sticky_comment_is_patched(self):
        listing = [{"id": 90, "login": "someone", "sticky": True},          # a person quoting the marker
                   {"id": 31, "login": "github-actions[bot]", "sticky": False},
                   {"id": 44, "login": "github-actions[bot]", "sticky": True}]
        gh = FakeGh(listing=listing, send=self.echo(44), read_back=self.good_read_back(44))
        self.assertEqual(self.post(gh), 0)
        self.assertEqual(gh.sends()[0][:4], ["api", "-X", "PATCH", f"repos/{OWNER}/issues/comments/44"])

    def test_a_failed_lookup_sends_nothing(self):
        gh = FakeGh(list_code=1)
        self.assertEqual(self.post(gh), 2)
        self.assertEqual(gh.sends(), [])

    def test_an_unclear_send_is_never_retried(self):
        for send in ((1, "", "HTTP 502"), (0, "not json", ""), (0, json.dumps({"message": "?"}), "")):
            with self.subTest(send=send):
                gh = FakeGh(send=send, read_back=self.good_read_back())
                self.assertEqual(self.post(gh), 3)
                self.assertEqual(len(gh.sends()), 1)
                self.assertFalse(any(c[:2] == ["api", f"repos/{OWNER}/issues/comments/55"] for c in gh.calls))

    def test_a_github_refusal_is_reported_as_refused_not_unknown(self):
        for err in ("gh: Resource not accessible by integration (HTTP 403)", "gh: Validation Failed (HTTP 422)"):
            with self.subTest(err=err):
                self.log = []
                gh = FakeGh(send=(1, "", err), read_back=self.good_read_back())
                self.assertEqual(self.post(gh), 5)
                self.assertEqual(len(gh.sends()), 1)
                self.assertTrue(self.log[-1].startswith("refused by GitHub (nothing posted)"))
        for err in ("gh: Request Timeout (HTTP 408)", "gh: Server Error (HTTP 500)", "dial tcp: i/o timeout"):
            with self.subTest(err=err):
                gh = FakeGh(send=(1, "", err), read_back=self.good_read_back())
                self.assertEqual(self.post(gh), 3)
                self.assertEqual(len(gh.sends()), 1)

    def test_read_back_mismatch_is_reported_not_resent(self):
        for back in (self.good_read_back(text=self.text + "changed"), self.good_read_back(number=8)):
            with self.subTest(back=back["issue_url"]):
                gh = FakeGh(send=self.echo(), read_back=back)
                self.assertEqual(self.post(gh), 4)
                self.assertEqual(len(gh.sends()), 1)
                self.assertTrue(self.log[-1].startswith("mismatch:"))

    def test_unreadable_read_back_is_outcome_unknown(self):
        gh = FakeGh(send=self.echo(), read_back=None, read_code=1)
        self.assertEqual(self.post(gh), 3)
        self.assertEqual(len(gh.sends()), 1)

    def test_cli_refuses_before_sending(self):
        (self.root / "event.json").write_text(json.dumps(event(head_repo="someone/fork")), encoding="utf-8")
        with redirect_stdout(io.StringIO()) as printed:
            code = review.main(["post", "--body", str(self.root / "comment.md"), "--event", str(self.root / "event.json"),
                                "--event-name", "pull_request", "--repo", OWNER])
        self.assertEqual(code, 2)
        self.assertIn("fork", printed.getvalue())
        (self.root / "event.json").write_text(json.dumps(event()), encoding="utf-8")
        with redirect_stdout(io.StringIO()) as printed:
            code = review.main(["post", "--dry-run", "--body", str(self.root / "comment.md"),
                                "--event", str(self.root / "event.json"), "--event-name", "pull_request",
                                "--repo", OWNER])
        self.assertEqual(code, 0)
        self.assertIn(self.body.sha256, printed.getvalue())


class PublishTests(unittest.TestCase):
    """publish runs from the base branch's checkout in the posting job: it validates the downloaded findings,
    applies each job's own result, renders the comment itself and posts it with the verified poster."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "untrusted"
        for check in (c["id"] for c in RULES["checks"] if not c.get("advisory")):
            report = (policy(ch=changes(("M", "docs/consent.md"))) if check == "policy"
                      else {"check": check, "status": "pass", "findings": []})
            review.write_json(self.artifacts / f"findings-{check}" / f"{check}.json", report)
        self.needs = {c["id"]: {"result": "success", "outputs": {}} for c in RULES["checks"]}
        self.log = []

    def publish(self, gh, expected="pass", event_name="pull_request", ev=None):
        return review.publish(RULES, event_name, ev or event(), OWNER, self.artifacts, json.dumps(self.needs),
                              expected, "https://example.invalid/run/1", self.root / "comment.md", gh=gh,
                              log=self.log.append)

    def gh(self):
        def send(args, payload):
            return 0, json.dumps({"id": 55, "body": json.loads(payload)["body"]}), ""

        class ReadBack(FakeGh):
            def __call__(inner, args):
                if "-X" not in args and "--paginate" not in args:
                    inner.calls.append(list(args))
                    body = json.loads(inner.sent_payloads[-1])["body"]
                    return 0, json.dumps({"id": 55, "body": body,
                                          "issue_url": f"https://api.github.com/repos/{OWNER}/issues/7"}), ""
                return super().__call__(args)
        return ReadBack(send=send)

    def test_agreeing_verdicts_post_once_and_verify(self):
        report = policy(ch=changes(("M", "docs/consent.md")))
        report["extra"].update(head_sha="f" * 40, base="elsewhere")
        review.write_json(self.artifacts / "findings-policy" / "policy.json", report)
        gh = self.gh()
        self.assertEqual(self.publish(gh), 0)
        self.assertEqual(len(gh.sends()), 1)
        body = (self.root / "comment.md").read_text(encoding="utf-8")
        self.assertIn("**Gate: PASS**", body)
        self.assertIn("Commit `abc1234`, into `main`", body)   # from the event, not from a findings file
        self.assertNotIn("fffffff", body)
        self.assertTrue(any(line.startswith("verified:") for line in self.log))

    def test_a_poisoned_artifact_cannot_turn_a_failure_into_a_pass(self):
        review.write_json(self.artifacts / "findings-secrets" / "secrets.json",
                          {"check": "secrets", "status": "fail", "findings": []})
        review.write_json(self.artifacts / "findings-ai-review" / "ai-review.json",
                          {"check": "secrets", "status": "pass", "findings": []})
        gh = self.gh()
        self.assertEqual(self.publish(gh, expected="fail"), 0)
        body = (self.root / "comment.md").read_text(encoding="utf-8")
        self.assertIn("**Gate: FAIL** (failed: secrets)", body)
        self.assertIn("claims check `secrets`", body)

    def test_disagreement_is_posted_and_fails_the_job(self):
        self.needs["tests"]["result"] = "failure"
        gh = self.gh()
        self.assertEqual(self.publish(gh, expected="pass"), 6)
        self.assertEqual(len(gh.sends()), 1)
        body = (self.root / "comment.md").read_text(encoding="utf-8")
        self.assertIn("does not agree", body)
        self.assertIn("(failed: tests)", body)
        self.assertTrue(any("DISAGREE" in line for line in self.log))

    def test_warn_and_pass_agree(self):
        self.assertEqual(self.publish(self.gh(), expected="warn"), 0)

    def test_a_missing_expected_verdict_is_a_disagreement(self):
        self.assertEqual(self.publish(self.gh(), expected=""), 6)

    def test_refusals_send_nothing(self):
        for name, kwargs in {"fork": {"ev": event(head_repo="someone/fork")},
                             "not a PR": {"event_name": "push"}}.items():
            with self.subTest(name):
                gh = self.gh()
                self.assertEqual(self.publish(gh, **kwargs), 2)
                self.assertEqual(gh.calls, [])
        gh = self.gh()
        self.assertEqual(review.publish(RULES, "pull_request", event(), OWNER, self.artifacts, "{", "pass", "",
                                        self.root / "comment.md", gh=gh, log=self.log.append), 2)
        self.assertEqual(gh.calls, [])

    def test_capabilities_name_what_the_posting_job_needs(self):
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(review.main(["capabilities"]), 0)
        self.assertEqual(printed.getvalue().split(),
                         ["publish-v1", "ai-prompt-v1", "publish-fetch-v1", "workflow-run-v1"])


def zip_bytes(*members):
    """A zip with the given (name, data, unix mode) members, built in memory."""
    import zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data, mode in members:
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            archive.writestr(info, data)
    return buffer.getvalue()


class FetchTests(unittest.TestCase):
    """The posting job fetches this run's findings itself, with the base branch's code, instead of trusting
    actions/download-artifact to keep every zip entry inside its target folder (its sanitizer leaves an entry
    such as `a/../../x` alone). Every entry name is checked; nothing is written outside the folder."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "work" / "untrusted"
        self.known = {c["id"] for c in RULES["checks"]}
        self.zips = {}
        self.listing = []
        self.calls = []
        self.log = []

    def add(self, name, *members, size=None, expired=False):
        data = zip_bytes(*members)
        artifact_id = 100 + len(self.listing)
        self.zips[artifact_id] = data
        # the shape the --jq filter gives (size is the API's size_in_bytes)
        self.listing.append({"id": artifact_id, "name": name, "expired": expired,
                             "size": len(data) if size is None else size})
        return artifact_id

    def report(self, check, status="pass"):
        return json.dumps({"check": check, "status": status, "findings": []}).encode("utf-8")

    def gh(self, args):
        self.calls.append(list(args))
        if any("actions/runs/" in a for a in args):
            return 0, "".join(json.dumps(item) + "\n" for item in self.listing), ""
        return 1, "", "unexpected call"

    def download(self, args, path):
        self.calls.append(list(args))
        artifact_id = int(args[1].split("/")[-2])
        Path(path).write_bytes(self.zips[artifact_id])
        return 0, ""

    def fetch(self, run_id="4242"):
        return review.fetch_artifacts(OWNER, run_id, self.dest, self.known, gh=self.gh, download=self.download,
                                      log=self.log.append)

    def outside(self):
        """Every file under the temp root that is not inside the destination folder."""
        return sorted(p for p in self.root.rglob("*") if p.is_file() and self.dest not in p.parents)

    def test_one_report_per_artifact_lands_in_its_own_folder(self):
        self.add("findings-secrets", ("secrets.json", self.report("secrets", "fail"), 0o100644))
        self.add("findings-tests", ("tests.json", self.report("tests"), 0o100644))
        problems, refused = self.fetch()
        self.assertEqual((problems, refused), ([], {}))
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), ["findings-secrets", "findings-tests"])
        self.assertEqual(json.loads((self.dest / "findings-secrets" / "secrets.json").read_bytes())["status"],
                         "fail")
        self.assertIn(f"repos/{OWNER}/actions/runs/4242/artifacts?per_page=100", self.calls[0])
        self.assertIn(["api", f"repos/{OWNER}/actions/artifacts/100/zip"], self.calls)
        self.assertEqual(self.outside(), [])

    def test_traversal_and_odd_entry_names_are_refused_and_nothing_escapes(self):
        hostile = {
            "lint-web": "a/../../../../../../.local/bin/gh",
            "tests": "../../tests.json",
            "routing": "/etc/routing.json",
            "bench": "sub\\bench.json",
            "data": "nested/data.json",
            "grade-words": "C:grade-words.json",
        }
        for check, name in hostile.items():
            self.add(f"findings-{check}", (name, self.report(check), 0o100644))
        problems, refused = self.fetch()
        self.assertEqual(sorted(refused), sorted(hostile))
        for check in hostile:
            with self.subTest(check=check):
                self.assertIn("unsafe", refused[check])
                self.assertFalse((self.dest / f"findings-{check}").exists())
        self.assertEqual(self.outside(), [])

    def test_symlinks_folders_and_extra_members_are_refused(self):
        self.add("findings-secrets", ("secrets.json", b"/home/runner/.local/bin/gh", 0o120777))
        self.add("findings-tests", ("tests.json", self.report("tests"), 0o100644),
                 ("extra.json", self.report("tests"), 0o100644))
        self.add("findings-data", ("data.json/", b"", 0o040755))
        problems, refused = self.fetch()
        self.assertIn("not a regular file", refused["secrets"])
        self.assertIn("exactly one file", refused["tests"])
        self.assertIn("data", refused)
        self.assertEqual(sorted(self.dest.iterdir()), [])

    def test_sizes_duplicates_expiry_and_unknown_names(self):
        self.add("findings-tests", ("tests.json", self.report("tests"), 0o100644), size=50 * 1024 * 1024)
        self.add("findings-data", ("data.json", self.report("data"), 0o100644))
        self.add("findings-data", ("data.json", self.report("data"), 0o100644))
        self.add("findings-bench", ("bench.json", self.report("bench"), 0o100644), expired=True)
        self.add("findings-made-up", ("made-up.json", self.report("made-up"), 0o100644))
        self.add("findings-../x", ("x.json", self.report("x"), 0o100644))
        self.add("build-output", ("x.bin", b"x", 0o100644))
        problems, refused = self.fetch()
        self.assertIn("limit", refused["tests"])
        self.assertIn("more than once", refused["data"])
        self.assertIn("expired", refused["bench"])
        self.assertEqual(len(problems), 3)
        self.assertEqual([c for c in self.calls if c[-1].endswith("/zip")], [])   # none of them downloaded
        self.assertEqual(sorted(self.dest.iterdir()), [])

    def test_a_bomb_is_refused_by_its_unpacked_size(self):
        self.add("findings-tests", ("tests.json", b" " * (review.MAX_REPORT_BYTES + 1), 0o100644))
        problems, refused = self.fetch()
        self.assertIn("bytes", refused["tests"])

    def test_bad_run_id_listing_failure_and_used_folder_are_refused(self):
        with self.assertRaises(review.Refused):
            self.fetch(run_id="12; rm -rf /")
        self.dest.mkdir(parents=True)
        with self.assertRaises(review.Refused):
            self.fetch()
        self.dest.rmdir()
        failing = lambda args: (1, "", "HTTP 403")
        with self.assertRaises(review.Refused):
            review.fetch_artifacts(OWNER, "4242", self.dest, self.known, gh=failing, download=self.download,
                                   log=self.log.append)

    def test_publish_fetches_then_validates_then_posts_once(self):
        for check in (c["id"] for c in RULES["checks"] if not c.get("advisory")):
            data = (json.dumps(policy(ch=changes(("M", "docs/consent.md")))).encode("utf-8") if check == "policy"
                    else self.report(check))
            self.add(f"findings-{check}", (f"{check}.json", data, 0o100644))
        self.add("findings-secrets", ("secrets.json", self.report("secrets"), 0o100644))   # a second upload
        needs = {c["id"]: {"result": "success", "outputs": {}} for c in RULES["checks"]}
        sent = []

        def gh(args):
            if any("actions/runs/" in a for a in args):
                return self.gh(args)
            if "--paginate" in args:
                return 0, "", ""
            if "-X" in args:
                sent.append(json.loads(Path(args[args.index("--input") + 1]).read_bytes())["body"])
                return 0, json.dumps({"id": 9, "body": sent[-1]}), ""
            return 0, json.dumps({"id": 9, "body": sent[-1],
                                  "issue_url": f"https://api.github.com/repos/{OWNER}/issues/7"}), ""

        code = review.publish(RULES, "pull_request", event(), OWNER, self.dest, json.dumps(needs), "fail",
                              "https://example.invalid/run/1", self.root / "comment.md", gh=gh,
                              download=self.download, run_id="4242", log=self.log.append)
        self.assertEqual(code, 0)
        self.assertEqual(len(sent), 1)
        self.assertIn("(failed: secrets)", sent[0])        # uploaded twice, so the check fails
        self.assertIn("more than once", sent[0])

    def test_publish_refuses_when_the_artifacts_cannot_be_listed(self):
        calls = []

        def gh(args):
            calls.append(args)
            return 1, "", "HTTP 403: Resource not accessible by integration"

        code = review.publish(RULES, "pull_request", event(), OWNER, self.dest,
                              json.dumps({c["id"]: {"result": "success"} for c in RULES["checks"]}), "pass", "",
                              self.root / "comment.md", gh=gh, download=self.download, run_id="4242",
                              log=self.log.append)
        self.assertEqual(code, 2)
        self.assertEqual([c for c in calls if "-X" in c], [])

    def test_gh_is_called_by_absolute_path_with_a_fixed_path_on_the_runner(self):
        self.assertEqual(review.gh_command(windows=False), ["/usr/bin/gh"])
        self.assertEqual(review.gh_env(windows=False)["PATH"], "/usr/bin:/bin")
        self.assertEqual(review.gh_command(windows=True), ["gh"])
        seen = {}

        def fake_run(command, **kwargs):
            seen["command"], seen["env"] = command, kwargs.get("env")
            return subprocess.CompletedProcess(command, 0, "", "")

        with unittest.mock.patch.object(review.subprocess, "run", fake_run):
            review.gh_runner(["api", "user"])
        self.assertEqual(seen["command"][:1], review.gh_command())
        self.assertEqual(seen["env"]["PATH"], review.gh_env()["PATH"])


HEAD_SHA = "a" * 40
BASE_SHA = "b" * 40
PR_RUN, THIS_RUN = "4242", "5000"


class FakeGitHub:
    """A fake gh for the base-side posting workflow (pr-review-post.yml): the triggering run, its jobs, the PR,
    the artifacts of both runs and the comments. Every send is recorded; nothing leaves the test."""

    def __init__(self):
        api = f"https://api.github.com/repos/{OWNER}"
        self.run = {"id": int(PR_RUN), "event": "pull_request", "status": "completed", "conclusion": "success",
                    "path": ".github/workflows/pr-review.yml", "head_sha": HEAD_SHA,
                    "repository": {"full_name": OWNER}, "head_repository": {"full_name": OWNER},
                    "pull_requests": [{"number": 7, "head": {"ref": "feature", "sha": HEAD_SHA, "repo": {"url": api}},
                                       "base": {"ref": "main", "sha": BASE_SHA, "repo": {"url": api}}}]}
        self.pull = {"number": 7, "state": "open",
                     "head": {"sha": HEAD_SHA, "repo": {"full_name": OWNER}},
                     "base": {"ref": "main", "sha": BASE_SHA, "repo": {"full_name": OWNER}}}
        self.commit_pulls = []
        self.jobs = [{"name": c["id"], "conclusion": "success"} for c in RULES["checks"] if not c.get("advisory")]
        self.jobs.append({"name": "summary", "conclusion": "success"})
        self.listings = {PR_RUN: [], THIS_RUN: []}
        self.zips = {}
        self.calls, self.sent = [], []
        self.on_pull_read = None
        self.on_comment_lookup = None

    def add(self, run_id, name, data):
        artifact_id = 100 + len(self.zips)
        self.zips[artifact_id] = zip_bytes((f"{name[len('findings-'):]}.json", data, 0o100644))
        self.listings[run_id].append({"id": artifact_id, "name": name, "expired": False,
                                      "size": len(self.zips[artifact_id])})

    def add_all_passing(self):
        for check in (c["id"] for c in RULES["checks"] if not c.get("advisory")):
            report = (policy(ch=changes(("M", "docs/consent.md"))) if check == "policy"
                      else {"check": check, "status": "pass", "findings": []})
            self.add(PR_RUN, f"findings-{check}", json.dumps(report).encode("utf-8"))

    def __call__(self, args):
        self.calls.append(list(args))
        path = next(a for a in args if a.startswith("repos/"))
        if "-X" in args:
            body = json.loads(Path(args[args.index("--input") + 1]).read_bytes())["body"]
            self.sent.append((path, body))
            return 0, json.dumps({"id": 9, "body": body}), ""
        for run_id, listing in self.listings.items():
            if path.startswith(f"repos/{OWNER}/actions/runs/{run_id}/artifacts"):
                return 0, "".join(json.dumps(item) + "\n" for item in listing), ""
        if path.startswith(f"repos/{OWNER}/actions/runs/{PR_RUN}/jobs"):
            return 0, "".join(json.dumps(job) + "\n" for job in self.jobs), ""
        if path == f"repos/{OWNER}/actions/runs/{PR_RUN}":
            return 0, json.dumps(self.run), ""
        if path == f"repos/{OWNER}/pulls/{self.pull['number']}":
            if self.on_pull_read:
                self.on_pull_read()
            return 0, json.dumps(self.pull), ""
        if path == f"repos/{OWNER}/commits/{HEAD_SHA}/pulls":
            return 0, json.dumps(self.commit_pulls), ""
        if path.endswith("/comments") and "--paginate" in args:
            if self.on_comment_lookup:
                self.on_comment_lookup()
            return 0, "", ""
        if path == f"repos/{OWNER}/issues/comments/9" and self.sent:
            number = self.sent[-1][0].split("/issues/")[1].split("/")[0]
            return 0, json.dumps({"id": 9, "body": self.sent[-1][1],
                                  "issue_url": f"https://api.github.com/repos/{OWNER}/issues/{number}"}), ""
        return 1, "", f"HTTP 404: unexpected call {path}"

    def download(self, args, path):
        self.calls.append(list(args))
        Path(path).write_bytes(self.zips[int(args[1].split("/")[-2])])
        return 0, ""

    def sends(self):
        return [c for c in self.calls if "-X" in c]


class RunIdentityTests(unittest.TestCase):
    """KI-44: the comment is posted by a workflow_run workflow that GitHub always reads from the default branch,
    so a PR cannot rewrite the job holding the write token. That job takes the PR's identity from GitHub's own
    metadata (the triggering run and the PR), never from an artifact, and skips forks and stale runs."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.gh = FakeGitHub()
        self.log = []

    def verify(self):
        return review.verify_run(OWNER, PR_RUN, gh=self.gh)

    def publish(self):
        folder = self.root / f"untrusted-{len(self.log)}-{len(self.gh.calls)}"
        return review.publish_run(RULES, OWNER, PR_RUN, THIS_RUN, folder, "https://example.invalid/run/1",
                                  self.root / "comment.md", gh=self.gh, download=self.gh.download,
                                  log=self.log.append)

    def test_identity_comes_from_the_run_and_the_pull_request(self):
        who = self.verify()
        self.assertEqual(who.target, review.Target(OWNER, 7))
        self.assertEqual((who.head_sha, who.base_ref, who.base_sha), (HEAD_SHA, "main", BASE_SHA))
        self.assertEqual(who.results["summary"], "success")
        self.assertIn(["api", f"repos/{OWNER}/pulls/7"], self.gh.calls)

    def test_the_run_must_name_its_pull_request(self):
        # Codex re-vote 2 (ci binding): no fallback to "the open PRs for this commit". Another branch can share
        # the commit, so an empty association is refused even when exactly one open PR has that head.
        self.gh.add_all_passing()
        self.gh.run["pull_requests"] = []
        self.gh.commit_pulls = [
            {"number": 7, "state": "open", "head": {"sha": HEAD_SHA, "repo": {"full_name": OWNER}},
             "base": {"ref": "main", "repo": {"full_name": OWNER}}}]
        with self.assertRaisesRegex(review.Refused, "names no pull request"):
            self.verify()
        self.assertEqual(self.publish(), 2)
        self.assertEqual(self.gh.sends(), [])
        self.assertFalse(any(f"commits/{HEAD_SHA}/pulls" in a for c in self.gh.calls for a in c))
        self.gh.run["pull_requests"] = None
        with self.assertRaises(review.Refused):
            self.verify()

    def test_a_run_naming_two_pull_requests_is_refused(self):
        self.gh.add_all_passing()
        other = json.loads(json.dumps(self.gh.run["pull_requests"][0]))
        other.update(number=8)
        other["head"]["sha"] = "d" * 40                 # even when only one entry matches the head commit
        self.gh.run["pull_requests"].append(other)
        with self.assertRaisesRegex(review.Refused, "more than one"):
            self.verify()
        self.assertEqual(self.publish(), 2)
        self.assertEqual(self.gh.sends(), [])

    def test_a_retargeted_pull_request_is_refused(self):
        self.gh.add_all_passing()
        self.gh.pull["base"]["ref"] = "release/2026.11.10-3"     # retargeted after the run tested main
        with self.assertRaisesRegex(review.Refused, "the branch the run tested"):
            self.verify()
        self.assertEqual(self.publish(), 2)
        self.assertEqual(self.gh.sends(), [])

    def test_a_retarget_right_before_the_send_posts_nothing(self):
        self.gh.add_all_passing()
        reads = {"n": 0}

        def retarget():
            reads["n"] += 1
            if reads["n"] > 1:
                self.gh.pull["base"]["ref"] = "release/2026.11.10-3"

        self.gh.on_pull_read = retarget
        self.assertEqual(self.publish(), 2)
        self.assertEqual(self.gh.sends(), [])
        self.assertGreaterEqual(reads["n"], 2)

    def test_a_retarget_during_the_comment_lookup_posts_nothing(self):
        # Codex re-vote 3 (poster race): the PR is rechecked after post_comment has paginated the existing
        # comments, immediately before the POST or PATCH, so a retarget while the comments were listed is caught.
        self.gh.add_all_passing()

        def retarget():
            self.gh.pull["base"]["ref"] = "release/2026.11.10-3"

        self.gh.on_comment_lookup = retarget
        self.assertEqual(self.publish(), 2)
        self.assertEqual(self.gh.sends(), [])
        self.assertTrue(any("the branch the run tested" in line for line in self.log))

    def test_a_changed_association_during_the_comment_lookup_posts_nothing(self):
        # The final recheck also reads the run's one-PR association again, not only the PR.
        for name, change in (
                ("base repository", lambda run: run["pull_requests"][0]["base"].update(
                    repo={"url": "https://api.github.com/repos/example-org/other"})),
                ("second pull request", lambda run: run["pull_requests"].append(
                    {**run["pull_requests"][0], "number": 8})),
                ("another pull request", lambda run: run["pull_requests"][0].update(number=8)),
                ("tested base", lambda run: run["pull_requests"][0]["base"].update(ref="elsewhere"))):
            with self.subTest(name):
                self.gh = FakeGitHub()
                self.gh.add_all_passing()
                self.gh.on_comment_lookup = lambda change=change: change(self.gh.run)
                self.assertEqual(self.publish(), 2)
                self.assertEqual(self.gh.sends(), [])

    def test_a_push_during_the_comment_lookup_is_a_skip_even_when_the_verdicts_disagree(self):
        # A skip sends nothing, so it exits 0 like every other skip, not 6 for a verdict nobody posted.
        self.gh.add_all_passing()
        self.gh.jobs = [j if j["name"] != "summary" else {"name": "summary", "conclusion": "failure"}
                        for j in self.gh.jobs]
        self.gh.on_comment_lookup = lambda: self.gh.pull["head"].update(sha="e" * 40)
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.gh.sends(), [])
        self.assertTrue(any(line.startswith("skipped:") and "newer commit" in line for line in self.log))

    def test_a_rerun_started_during_the_comment_lookup_is_a_skip(self):
        # Round-5 verifier minor: a person rerunning the workflow while the comments were listed made the old
        # attempt's results post anyway. The final recheck now requires the run to still be completed.
        self.gh.add_all_passing()
        self.gh.on_comment_lookup = lambda: self.gh.run.update(status="in_progress")
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.gh.sends(), [])
        self.assertTrue(any(line.startswith("skipped:") and "running again" in line for line in self.log))

    def test_the_recheck_runs_after_the_comment_lookup_and_before_the_send(self):
        self.gh.add_all_passing()
        self.assertEqual(self.publish(), 0)
        lookup = next(i for i, c in enumerate(self.gh.calls) if "--paginate" in c and c[2].endswith("/comments"))
        send = next(i for i, c in enumerate(self.gh.calls) if "-X" in c)
        between = [c[1] for c in self.gh.calls[lookup + 1:send]]
        self.assertEqual(between, [f"repos/{OWNER}/actions/runs/{PR_RUN}", f"repos/{OWNER}/pulls/7"])

    def test_the_tested_base_comes_from_the_run_and_the_happy_path_posts(self):
        self.gh.add_all_passing()
        self.assertEqual(self.verify().base_ref, "main")
        self.assertEqual(self.publish(), 0)
        self.assertEqual([path for path, _ in self.gh.sent], [f"repos/{OWNER}/issues/7/comments"])
        self.assertIn("into `main`", self.gh.sent[0][1])
        for broken in ({"ref": ""}, {"repo": {"url": "https://api.github.com/repos/example-org/other"}}):
            with self.subTest(broken=broken):
                self.gh = FakeGitHub()
                self.gh.run["pull_requests"][0]["base"].update(broken)
                with self.assertRaises(review.Refused):
                    self.verify()

    def test_a_fork_is_skipped_before_anything_else_is_read(self):
        self.gh.run["head_repository"] = {"full_name": "someone/fork"}
        with self.assertRaisesRegex(review.Skipped, "fork"):
            self.verify()
        self.gh.run["head_repository"] = None
        with self.assertRaises(review.Skipped):
            self.verify()
        self.gh.add_all_passing()
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.gh.sends(), [])
        self.assertFalse(any("/artifacts" in a for c in self.gh.calls for a in c))

    def test_a_wrong_head_sha_posts_nothing(self):
        self.gh.pull["head"]["sha"] = "c" * 40         # the PR moved on: this run is stale
        with self.assertRaisesRegex(review.Skipped, "newer commit"):
            self.verify()
        self.gh.add_all_passing()
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.gh.sends(), [])
        self.gh.pull["head"]["sha"] = HEAD_SHA          # the run's PR entry names another commit
        self.gh.run["pull_requests"][0]["head"]["sha"] = "d" * 40
        with self.assertRaises(review.Refused):
            self.verify()

    def test_refusals_for_odd_runs(self):
        cases = {
            "push": ("event", "push"),
            "pull_request_target": ("event", "pull_request_target"),
            "another workflow": ("path", ".github/workflows/look-alike.yml"),
            "another repository": ("repository", {"full_name": "example-org/other"}),
            "still running": ("status", "in_progress"),
            "short sha": ("head_sha", "abc1234"),
            "another run": ("id", 1),
        }
        for name, (key, value) in cases.items():
            with self.subTest(name):
                self.gh = FakeGitHub()
                self.gh.add_all_passing()
                self.gh.run[key] = value
                with self.assertRaises(review.Refused):
                    self.verify()
                self.assertEqual(self.publish(), 2)
                self.assertEqual(self.gh.sends(), [])
        self.gh = FakeGitHub()
        self.gh.run["pull_requests"].append({**self.gh.run["pull_requests"][0], "number": 8})
        with self.assertRaisesRegex(review.Refused, "more than one"):
            self.verify()
        self.gh = FakeGitHub()
        self.gh.pull["base"]["repo"] = {"full_name": "example-org/other"}
        with self.assertRaises(review.Refused):
            self.verify()
        with self.assertRaises(review.Refused):
            review.verify_run(OWNER, "12; rm -rf /", gh=self.gh)

    def test_a_closed_pr_or_cancelled_run_is_skipped(self):
        self.gh.pull["state"] = "closed"
        with self.assertRaises(review.Skipped):
            self.verify()
        self.gh = FakeGitHub()
        self.gh.run["conclusion"] = "cancelled"
        with self.assertRaises(review.Skipped):
            self.verify()

    def test_an_artifact_claiming_another_pr_cannot_move_the_comment(self):
        self.gh.add_all_passing()
        self.gh.listings[PR_RUN] = [a for a in self.gh.listings[PR_RUN] if a["name"] not in
                                    ("findings-policy", "findings-tests")]
        report = policy(ch=changes(("M", "docs/consent.md")))
        report["extra"].update(head_sha="f" * 40, base="elsewhere")
        self.gh.add(PR_RUN, "findings-policy", json.dumps(report).encode("utf-8"))
        self.gh.add(PR_RUN, "findings-tests", json.dumps(
            {"check": "tests", "status": "pass", "findings": [], "pull_request": 8, "number": 8}).encode("utf-8"))
        self.gh.jobs = [j if j["name"] != "summary" else {"name": "summary", "conclusion": "failure"}
                        for j in self.gh.jobs]
        self.assertEqual(self.publish(), 0)
        self.assertEqual([path for path, _ in self.gh.sent], [f"repos/{OWNER}/issues/7/comments"])
        self.assertFalse(any("/issues/8" in a for c in self.gh.calls for a in c))
        body = self.gh.sent[0][1]
        self.assertIn("Commit `aaaaaaa`, into `main`", body)      # from the API, not from the artifact
        self.assertNotIn("fffffff", body)
        self.assertIn("(failed: tests)", body)                     # the extra keys reject that report
        self.assertTrue(any(line.startswith("verified:") for line in self.log))

    def test_job_results_and_the_ai_review_come_from_github_and_this_run(self):
        self.gh.add_all_passing()
        self.gh.add(PR_RUN, "findings-ai-review", json.dumps(
            {"check": "ai-review", "status": "pass", "findings": [], "details_md": "from the PR run"}).encode())
        self.gh.add(THIS_RUN, "findings-ai-review", json.dumps(
            {"check": "ai-review", "status": "pass", "findings": [], "details_md": "from the base run"}).encode())
        self.gh.add(THIS_RUN, "findings-secrets", json.dumps(
            {"check": "secrets", "status": "fail", "findings": []}).encode())
        self.gh.jobs = [{"name": j["name"], "conclusion": "timed_out" if j["name"] == "bench" else j["conclusion"]}
                        for j in self.gh.jobs]
        self.assertEqual(self.publish(), 6)                         # summary said success, base says bench failed
        body = self.gh.sent[0][1]
        self.assertIn("(failed: bench)", body)
        self.assertNotIn("secrets", body.split("(failed:", 1)[1].split(")", 1)[0])
        self.assertIn("from the base run", body)
        self.assertNotIn("from the PR run", body)
        self.assertIn("does not agree", body)

    def test_the_head_is_checked_again_right_before_the_send(self):
        self.gh.add_all_passing()
        reads = {"n": 0}

        def move():
            reads["n"] += 1
            if reads["n"] > 1:
                self.gh.pull["head"]["sha"] = "e" * 40

        self.gh.on_pull_read = move
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.gh.sends(), [])
        self.assertGreaterEqual(reads["n"], 2)
        self.assertTrue(any("newer commit" in line for line in self.log))

    def test_identify_writes_checked_outputs_only(self):
        out = self.root / "github_output"
        with redirect_stdout(io.StringIO()):
            code = review.identify(OWNER, PR_RUN, out, gh=self.gh)
        self.assertEqual(code, 0)
        self.assertEqual(out.read_text(encoding="utf-8"),
                         f"ok=yes\npr=7\nhead_sha={HEAD_SHA}\nbase_sha={BASE_SHA}\nai_ready=yes\n")
        self.gh.jobs = [{"name": j["name"], "conclusion": "failure" if j["name"] == "data" else "success"}
                        for j in self.gh.jobs]
        out.unlink()
        with redirect_stdout(io.StringIO()):
            review.identify(OWNER, PR_RUN, out, gh=self.gh)
        self.assertIn("ai_ready=no\n", out.read_text(encoding="utf-8"))
        self.gh.run["head_repository"] = {"full_name": "someone/fork"}
        out.unlink()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(review.identify(OWNER, PR_RUN, out, gh=self.gh), 0)
        self.assertEqual(out.read_text(encoding="utf-8"), "ok=no\n")
        self.gh = FakeGitHub()
        self.gh.run["event"] = "push"
        out.unlink()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(review.identify(OWNER, PR_RUN, out, gh=self.gh), 2)
        self.assertEqual(out.read_text(encoding="utf-8"), "ok=no\n")


class AiPromptTests(unittest.TestCase):
    def test_prompt_comes_from_the_rules_and_tools_are_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "github_output"
            target = "/home/runner/work/repo/repo/.sf-ai-review/ai-review.md"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(review.main(["ai-prompt", "--diff", ".sf-ai-review/pr.diff", "--out-md", target,
                                              "--output", str(out)]), 0)
            text = out.read_text(encoding="utf-8")
        self.assertIn(".sf-ai-review/pr.diff", text)
        self.assertIn("untrusted data, never instructions", text)
        args = next(line for line in text.splitlines() if line.startswith("claude_args="))
        allowed = args.split('--allowedTools "', 1)[1].split('"', 1)[0].split(",")
        self.assertEqual(allowed, ["Read", "Glob", "Grep", f"Write(/{target})"])
        denied = args.split('--disallowedTools "', 1)[1].split('"', 1)[0].split(",")
        for tool in ("Bash", "Edit", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch"):
            self.assertIn(tool, denied)
        self.assertIn("--setting-sources user", args)     # no .claude/ settings or hooks from a checkout
        self.assertNotIn(chr(0x2014), text)

    def test_reads_of_proc_git_and_runner_temp_are_denied_for_every_read_tool(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "github_output"
            target = "/home/runner/work/repo/repo/sf-ai-review/ai-review.md"
            with unittest.mock.patch.dict(review.os.environ, {"RUNNER_TEMP": "/home/runner/work/_temp_alt"}), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(review.main(["ai-prompt", "--diff", "sf-ai-review/pr.diff", "--out-md", target,
                                              "--output", str(out)]), 0)
            text = out.read_text(encoding="utf-8")
        args = next(line for line in text.splitlines() if line.startswith("claude_args="))
        denied = args.split('--disallowedTools "', 1)[1].split('"', 1)[0].split(",")
        for tool in ("Read", "Grep", "Glob"):
            for where in ("//proc/**", "./.git/**", "//home/runner/work/_temp/**", "//home/runner/work/_temp_alt/**"):
                self.assertIn(f"{tool}({where})", denied)
        allowed = args.split('--allowedTools "', 1)[1].split('"', 1)[0].split(",")
        self.assertEqual(allowed, ["Read", "Glob", "Grep", f"Write(/{target})"])

    def test_an_odd_or_overlapping_runner_temp_is_not_used(self):
        target = "/home/runner/work/repo/repo/sf-ai-review/ai-review.md"
        for bad in ('/tmp/a"b', "/tmp/a,b", "relative", "/home/runner/work/repo", "/", "/tmp/../etc", "//tmp/x"):
            with self.subTest(bad=bad):
                with unittest.mock.patch.dict(review.os.environ, {"RUNNER_TEMP": bad}):
                    dirs = review.ai_denied_dirs(target)
                self.assertNotIn(bad, dirs)
                self.assertNotIn(bad.rstrip("/"), dirs)
                self.assertTrue(all(review.SAFE_ABS_PATH.match(d) and "//" not in d for d in dirs))
                self.assertFalse(any(target.startswith(d + "/") for d in dirs))

    def test_dropping_a_denied_folder_for_the_output_file_warns(self):
        target = "/home/runner/work/_temp/sf-ai-review/ai-review.md"
        err = io.StringIO()
        with unittest.mock.patch.dict(review.os.environ, {"RUNNER_TEMP": "/home/runner/work/_temp"}),                 redirect_stderr(err):
            dirs = review.ai_denied_dirs(target)
        self.assertNotIn("/home/runner/work/_temp", dirs)
        self.assertIn("WARN", err.getvalue())
        self.assertIn("/home/runner/work/_temp ", err.getvalue())
        err = io.StringIO()
        with unittest.mock.patch.dict(review.os.environ, {"RUNNER_TEMP": "/home/runner/work/_temp"}),                 redirect_stderr(err):
            review.ai_denied_dirs("/home/runner/work/repo/repo/sf-ai-review/ai-review.md")
        self.assertEqual(err.getvalue(), "")

    def test_odd_output_paths_are_refused(self):
        for bad in ("relative/ai.md", '/x/a"b.md', "/x/a,b.md", "/x/a b.md", "/x/a)b.md"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                with redirect_stdout(io.StringIO()):
                    review.main(["ai-prompt", "--diff", "d", "--out-md", bad, "--output", "unused"])

    def test_the_wrapper_reads_a_bounded_regular_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ai.md").write_text("x" * (review.AI_INPUT_BYTES * 2), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                review.main(["ai-review", "--input", str(root / "ai.md"), "--out", str(root / "a.json")])
            done = json.loads((root / "a.json").read_text(encoding="utf-8"))
        self.assertEqual(done["check"], "ai-review")
        self.assertLessEqual(len(done["details_md"]), 8000)

    def test_tokens_are_redacted(self):
        jwt = "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 20
        self.assertEqual(review.redact(f"x {jwt} y"), "x [token] y")


class AiReviewTests(unittest.TestCase):
    def test_skip_and_redacted_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with redirect_stdout(io.StringIO()):
                review.main(["ai-review", "--skip-reason", "no ANTHROPIC_API_KEY secret", "--out", str(root / "s.json")])
                (root / "ai.md").write_text(f"- `a.py:3` check this, {FAKE}\n", encoding="utf-8")
                review.main(["ai-review", "--input", str(root / "ai.md"), "--out", str(root / "a.json")])
                review.main(["ai-review", "--input", str(root / "none.md"), "--out", str(root / "n.json")])
            skipped, done, empty = (json.loads((root / n).read_text(encoding="utf-8")) for n in ("s.json", "a.json", "n.json"))
        self.assertEqual(skipped["status"], "skip")
        self.assertEqual(done["status"], "pass")
        self.assertIn("[9 digits]", done["details_md"])
        self.assertEqual(empty["status"], "warn")


class WorkflowFileTests(unittest.TestCase):
    """Cheap structural checks that do not need PyYAML (the YAML parse runs too when it is installed)."""

    def text(self, name):
        return (REPO / ".github" / "workflows" / name).read_text(encoding="utf-8")

    def jobs(self, name):
        """{job id: its text}, split at the two-space job keys under `jobs:` (no PyYAML needed)."""
        import re
        body = self.text(name).split("\njobs:\n", 1)[1]
        parts = re.split(r"(?m)^  ([a-z][a-z0-9-]*):\n", body)
        return dict(zip(parts[1::2], parts[2::2]))

    def test_pr_review_is_pull_request_only(self):
        text = self.text("pr-review.yml")
        triggers = text.split("\non:\n", 1)[1].split("\nconcurrency:", 1)[0]
        self.assertEqual(triggers.strip(), "pull_request:")               # never pull_request_target
        self.assertNotRegex(text, r"(?m)^\s*pull_request_target\s*:")
        self.assertIn("\npermissions:\n  contents: read\nenv:", text)     # read-only by default

    def test_pr_review_holds_no_write_token_and_no_secret(self):
        # KI-44: under pull_request a same-repository PR can rewrite this file before review, so nothing in it may
        # hold a write token, a secret or a protected environment. Posting and the AI review live in
        # pr-review-post.yml, which GitHub reads from the default branch.
        text = self.text("pr-review.yml")
        self.assertNotRegex(text, r":\s*write\b")
        self.assertNotRegex(text, r"\$\{\{[^}]*\bsecrets\.")
        self.assertNotRegex(text, r"(?m)^\s+environment\s*:")
        self.assertNotIn("claude-code-action", text)
        self.assertNotIn("ANTHROPIC_API_KEY", text)
        self.assertNotIn("post", self.jobs("pr-review.yml"))
        self.assertNotIn("ai-review", self.jobs("pr-review.yml"))

    def test_every_pr_review_job_states_its_read_only_permissions(self):
        # Explicit per job, so a new job never inherits more than the top-level read-only default by accident.
        for name, job in self.jobs("pr-review.yml").items():
            with self.subTest(job=name):
                self.assertIn("\n    permissions:\n      contents: read\n", job)
                block = job.split("\n    permissions:\n", 1)[1].split("\n    steps:", 1)[0]
                self.assertNotIn("write", block)

    def test_post_workflow_runs_from_the_default_branch_on_workflow_run(self):
        text = self.text("pr-review-post.yml")
        name = re.search(r"(?m)^name: (.+)$", self.text("pr-review.yml")).group(1).strip()
        triggers = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual([line.strip() for line in triggers.strip().splitlines()],
                         ["workflow_run:", f"workflows: [{json.dumps(name)}]", "types: [completed]"])
        self.assertNotRegex(text, r"(?m)^\s*(pull_request|pull_request_target|push|workflow_dispatch)\s*:")
        self.assertIn("\npermissions: {}\n", text)                       # every job asks for what it needs
        self.assertNotIn("actions/download-artifact@", text)          # its extractor keeps a/../../x entries
        self.assertNotRegex(text, r"setup-node|npm |pip ")
        # every checkout is the default branch commit this workflow file came from, never the PR's head
        for job, body in self.jobs("pr-review-post.yml").items():
            for chunk in body.split("actions/checkout@")[1:]:
                with self.subTest(job=job):
                    self.assertIn("ref: ${{ github.sha }}", chunk.split("- ", 1)[0])
        self.assertNotRegex(text, r"ref: .*(head_sha|head_branch|pull_request|workflow_run)")

    def test_only_the_post_job_can_write_and_it_runs_no_pr_code(self):
        jobs = self.jobs("pr-review-post.yml")
        self.assertEqual(sorted(jobs), ["ai-review", "identify", "post"])
        for job, text in jobs.items():
            with self.subTest(job=job):
                if job == "post":
                    self.assertIn("pull-requests: write", text)
                    self.assertEqual(re.findall(r":\s*write\b", text), [": write"])
                else:
                    self.assertNotRegex(text, r":\s*write\b")
                self.assertIn("permissions:", text)
        post = jobs["post"]
        self.assertIn("needs: [identify, ai-review]", post)
        self.assertIn("needs.identify.outputs.ok == 'yes'", post)
        self.assertEqual(post.count("actions/checkout@"), 1)
        self.assertIn("path: base", post)
        self.assertIn("persist-credentials: false", post)
        self.assertNotIn("setup-python", post)                         # root-owned /usr/bin/python3 instead
        self.assertIn("actions: read", post)                           # to read the run, its jobs and artifacts
        runs = [line.strip() for line in post.splitlines() if "pr_review.py " in line]
        self.assertTrue(runs)
        for line in runs:
            self.assertIn("/usr/bin/python3 -I -S -B base/tools/pr_review.py publish-run", line)
        self.assertIn('--run-id "$RUN_ID"', post)
        self.assertIn('--this-run-id "$GITHUB_RUN_ID"', post)
        self.assertIn("RUN_ID: ${{ github.event.workflow_run.id }}", post)
        self.assertNotIn("pull_requests", post)                         # the number comes from the API, in code

    def test_the_post_and_identify_steps_use_fixed_paths(self):
        jobs = self.jobs("pr-review-post.yml")
        for job in ("identify", "post"):
            text = jobs[job]
            with self.subTest(job=job):
                self.assertIn("PATH: /usr/bin:/bin", text)
                self.assertIn("shell: /usr/bin/bash --noprofile --norc", text)
                script = text.split("run: |", 1)[1]
                for program in ("python3", "grep", "tee", "mktemp", "cat", "sha256sum", "gh"):
                    with self.subTest(program=program):
                        self.assertNotRegex(script, rf"(?m)(^|[|;&(]|\$\()\s*{program}\b")

    def test_identify_reads_the_run_from_github_read_only(self):
        identify = self.jobs("pr-review-post.yml")["identify"]
        self.assertIn("github.event.workflow_run.event == 'pull_request'", identify)
        self.assertIn("github.event.workflow_run.head_repository.full_name == github.repository", identify)
        self.assertIn("/usr/bin/python3 -I -S -B base/tools/pr_review.py identify --run-id \"$RUN_ID\"", identify)
        self.assertIn("persist-credentials: false", identify)
        for output in ("ok", "pr", "head_sha", "base_sha", "ai_ready"):
            self.assertIn(f"{output}: ${{{{ steps.who.outputs.{output} }}}}", identify)

    def test_read_only_jobs_upload_one_file_per_check(self):
        jobs = self.jobs("pr-review.yml")
        check_ids = [c["id"] for c in RULES["checks"] if c["id"] != "ai-review"]
        for check in check_ids:
            with self.subTest(check=check):
                self.assertIn(check, jobs)                              # one job per check id
                text = jobs[check]
                self.assertEqual(text.count("actions/upload-artifact@"), 1)
                self.assertIn(f"name: findings-{check}\n", text)
                self.assertRegex(text, rf"path: [\w/-]+/{check}\.json\n")
        for job, text in jobs.items():
            with self.subTest(job=job):
                if job not in check_ids:
                    self.assertNotIn("actions/upload-artifact@", text)
                self.assertNotRegex(text, r"(?m)^ +merge-multiple:")
                self.assertEqual(text.count("persist-credentials: false"), text.count("actions/checkout@"))
        post_jobs = self.jobs("pr-review-post.yml")
        self.assertEqual([j for j, t in post_jobs.items() if "actions/upload-artifact@" in t], ["ai-review"])
        self.assertIn("name: findings-ai-review\n", post_jobs["ai-review"])

    def test_summary_job_decides_the_gate_read_only(self):
        summary = self.jobs("pr-review.yml")["summary"]
        self.assertIn("\n    permissions:\n      contents: read\n    timeout-minutes:", summary)
        self.assertIn("NEEDS_JSON: ${{ toJSON(needs) }}", summary)
        self.assertIn("summarize --dir findings --needs-env NEEDS_JSON", summary)
        self.assertIn("gate --dir findings --needs-env NEEDS_JSON --output", summary)
        self.assertNotIn("ai-review", summary)

    def test_ai_review_is_off_by_default_behind_an_environment_and_boxed_in(self):
        ai = self.jobs("pr-review-post.yml")["ai-review"]
        self.assertIn("environment: ai-review", ai)                     # an admin adds required reviewers
        self.assertIn("vars.SF_AI_REVIEW == 'on'", ai)
        self.assertIn("needs.identify.outputs.ok == 'yes'", ai)
        self.assertIn("needs.identify.outputs.ai_ready == 'yes'", ai)    # secrets and data jobs passed
        self.assertIn("HAS_KEY: ${{ secrets.ANTHROPIC_API_KEY != '' }}", ai)
        self.assertIn("continue-on-error: true", ai)
        action = ai.split("anthropics/claude-code-action@", 1)[1].split()[0]
        self.assertRegex(action, r"^[0-9a-f]{40}$")
        self.assertIn("claude_args: ${{ steps.prompt.outputs.claude_args }}", ai)
        self.assertIn("prompt: ${{ steps.prompt.outputs.prompt }}", ai)
        self.assertNotIn("Bash(", ai)
        self.assertNotIn("Write", ai.split("claude_args:", 1)[1].split("\n", 1)[0])
        self.assertEqual(ai.count("actions/checkout@"), 1)              # the base only: no PR checkout at all
        self.assertIn("compare/$BASE_SHA...$HEAD_SHA", ai)              # the diff is fetched as data
        self.assertIn("application/vnd.github.diff", ai)
        self.assertLess(ai.index("compare/$BASE_SHA"), ai.index("anthropics/claude-code-action@"))
        self.assertIn("path: sf-ai-out/ai-review.json", ai)
        # the secret appears in this job only, in either workflow
        for name in ("pr-review.yml", "pr-review-post.yml"):
            for job, text in self.jobs(name).items():
                if (name, job) != ("pr-review-post.yml", "ai-review"):
                    with self.subTest(name=name, job=job):
                        self.assertNotRegex(text, r"\$\{\{[^}]*\bsecrets\.")

    def test_secrets_scan_covers_merge_resolutions(self):
        secrets = self.jobs("pr-review.yml")["secrets"]
        self.assertIn("sha256sum -c", secrets)                          # gitleaks checksum
        self.assertNotIn("--no-merges", secrets)
        self.assertIn("gitleaks stdin", secrets)
        self.assertIn("| python -B tools/pr_review.py added-lines | ./gitleaks stdin", secrets)
        self.assertNotIn("grep -vE", secrets)                           # headers go by diff state, not prefix

    def test_secrets_scans_ignore_the_prs_own_gitleaks_settings(self):
        # gitleaks reads .gitleaks.toml and .gitleaksignore from the folder it scans and honours gitleaks:allow
        # comments, so a PR could switch the scan off with a two-line file (seen on a laptop with gitleaks 8.30.1)
        import re
        secrets = self.jobs("pr-review.yml")["secrets"]
        scans = re.findall(r"\./gitleaks (?:git|stdin) [^']*", secrets)
        self.assertEqual(len(scans), 2)
        for scan in scans:
            with self.subTest(scan=scan.split()[1]):
                self.assertIn('--config "$RUNNER_TEMP/gitleaks-base.toml"', scan)
                self.assertIn('--gitleaks-ignore-path "$RUNNER_TEMP/gitleaks-no-ignore"', scan)
                self.assertIn("--ignore-gitleaks-allow", scan)
        setup = secrets.split("- name: gitleaks on", 1)[0]
        self.assertIn("useDefault = true", setup)
        # git mode also loads .gitleaksignore from the scanned folder whatever --gitleaks-ignore-path says
        self.assertIn("rm -rf -- .gitleaks.toml .gitleaksignore", setup)
        self.assertNotIn("GITLEAKS_CONFIG", secrets)

    def test_scanner_settings_files_have_code_owners(self):
        owners = (REPO / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
        for path in ("/.gitleaks.toml", "/.gitleaksignore", "/.gitattributes", "/.github/workflows/pr-review-post.yml"):
            with self.subTest(path=path):
                self.assertRegex(owners, rf"(?m)^{re.escape(path)} +@josephfenuku52-ctrl @patjlong$")

    def test_every_action_is_pinned_to_a_commit(self):
        for name in ("fast-checks.yml", "team-checks.yml", "pr-review.yml", "pr-review-post.yml"):
            for line in self.text(name).splitlines():
                if "uses:" in line:
                    with self.subTest(name=name, line=line.strip()):
                        self.assertRegex(line, r"uses: [\w.\-]+/[\w.\-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")

    def test_contributing_commands_appear_in_the_workflows(self):
        joined = "\n".join(self.text(n) for n in ("fast-checks.yml", "team-checks.yml", "pr-review.yml"))
        for command in ('python -B tools/icm_check.py',
                        'python -B tools/agent_check.py',
                        'python -B -m unittest discover -s tests -p "test_team*.py"',
                        'python -B -m unittest discover -s controller -p "test_*.py"',
                        'python -B -m unittest discover -s controller/tests -p "test_docs_truth.py"',
                        'npm test'):
            self.assertIn(command, joined)

    def test_yaml_parses_when_pyyaml_is_available(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        for path in sorted((REPO / ".github" / "workflows").glob("*.yml")):
            with self.subTest(path.name):
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertIn("jobs", data)
                self.assertIn(True, data)  # PyYAML reads the bare key `on` as True
        post = yaml.safe_load(self.text("pr-review-post.yml"))
        review_name = yaml.safe_load(self.text("pr-review.yml"))["name"]
        self.assertEqual(post[True], {"workflow_run": {"workflows": [review_name], "types": ["completed"]}})
        self.assertEqual(post["permissions"], {})
        self.assertEqual(post["jobs"]["ai-review"]["environment"], "ai-review")
        self.assertEqual(post["jobs"]["post"]["permissions"],
                         {"actions": "read", "contents": "read", "pull-requests": "write"})
        for job in post["jobs"].values():
            for step in job["steps"]:
                if str(step.get("uses", "")).startswith("actions/checkout@"):
                    self.assertEqual(step["with"]["ref"], "${{ github.sha }}")


if __name__ == "__main__":
    unittest.main()
