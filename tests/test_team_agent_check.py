"""Tests for tools/agent_check.py: one passing tree, then each rule (R1 to R8) broken on purpose, plus one
run on the real repository once the handbook is merged."""
import datetime as dt
import importlib.util
import io
import time
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sprintforge_agent_check", REPO / "tools" / "agent_check.py")
agent = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agent)

TODAY = dt.date(2026, 11, 24)
CONTRIBUTING = """# Contributing

## 3. Commit

```
# a comment line inside a fence is not a heading
git push -u origin my-branch
```

## 4. Tests

Run these:

```
python -B tools/icm_check.py
python -B -m unittest discover -s tests -p "test_team*.py"   # the helper suites
```

From `upstream/web`:

```
npm test
```

## 5. Where tests go

```
python -B never_checked.py
```
"""
WORKFLOW = """name: Fast checks
on: pull_request
jobs:
  fast:
    steps:
      - run: python -B tools/icm_check.py
      - run: python -B -m unittest discover -s tests  -p "test_team*.py"
      - run: npm ci --ignore-scripts && npm test
"""


JSON_RULES = """# Rules
# release_pinned: [not, this]
{
  "schema": 1,

  # Release-pinned files.
  "release_pinned": [
    "controller/edge.py"
  ],
  "release_pinned_prefixes": ["db/migrations/"],
  "other": {"x": 1}
}
"""


class AgentCheckCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sprintforge agent ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write("AGENTS.md", "# Agents\n\nUpdated 2026-11-20.\n\nState: [STATUS.md](docs/team/STATUS.md), updated 2026-11-11.\n")
        self.write("CLAUDE.md", "# SprintForge\n\nRead [AGENTS.md](AGENTS.md), then [CONTEXT.md](CONTEXT.md).\n")
        self.write("CONTEXT.md", "# Routing\n\n| Handover | [handbook](docs/handbook/README.md) |\n")
        self.write("README.md", "# SprintForge\n\n[Handbook](docs/handbook/README.md)\n")
        self.write("START-HERE.md", "# Start here\n\nUpdated 2026-11-24.\n\nOpen PRs into `main`.\n")
        self.write("CONTRIBUTING.md", CONTRIBUTING)
        self.write(".github/workflows/fast-checks.yml", WORKFLOW)
        self.write("docs/handbook/README.md", "# Handbook\n\nUpdated 2026-11-24.\n\n- [Start](getting-started.md)\n- [Add a thing](how-to/add-a-thing.md)\n")
        self.write("docs/handbook/getting-started.md", "# Getting started\n")
        self.write("docs/handbook/how-to/add-a-thing.md", "# Add a thing\n")
        self.write("docs/team/STATUS.md", "# Status\n\nUpdated 2026-11-11 (the current block).\n")
        self.write(".agents/skills/demo-skill/SKILL.md", "---\nname: demo-skill\ndescription: Do the demo thing.\n---\n\n# Demo\n")
        self.write("controller/edge.py", "")
        self.write("controller/CONTEXT.md", "# controller\n\n## Release-pinned files\n\n- `controller/edge.py`\n- `db/migrations/`\n\n## Rules\n\n- `not/pinned.py` is not in the list\n")
        self.write(".github/review-rules.yml", "# rules\nrelease_pinned:\n  - controller/edge.py   # the edge\n  - db/migrations/*.sql\nother: 1\n")
        self.write("docs/archive/2026-fall/old.md", "Open a PR to integrate/2026-10-26-box-robustness.\n")

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def findings(self, level=None, rule=None):
        found = agent.check(self.root, TODAY)[0]
        return [f for f in found if (level is None or f[0] == level) and (rule is None or f[3] == rule)]

    def fails(self, rule=None):
        return self.findings("FAIL", rule)

    def assertOneFail(self, rule, path, reason_fragment, line=None):
        found = self.fails()
        self.assertEqual(len(found), 1, found)
        level, got_path, got_line, got_rule, reason = found[0]
        self.assertEqual((got_rule, got_path), (rule, path))
        self.assertIn(reason_fragment, reason)
        if line is not None:
            self.assertEqual(got_line, line)

    # the passing tree and the command line

    def test_passing_tree(self):
        findings, count = agent.check(self.root, TODAY)
        self.assertEqual(findings, [])
        self.assertGreaterEqual(count, 10)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(agent.main(["--root", str(self.root), "--today", "2026-11-24"]), 0)
        self.assertTrue(out.getvalue().startswith("OK "), out.getvalue())

    def test_failure_output_and_exit_code(self):
        self.write("CLAUDE.md", "# SprintForge\n\nRead [AGENTS.md](AGENTS.md).\n")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(agent.main(["--root", str(self.root), "--today", "2026-11-24"]), 1)
        self.assertIn("FAIL CLAUDE.md:1 R4 CLAUDE.md does not link CONTEXT.md", out.getvalue())
        self.assertIn("1 FAIL", out.getvalue())

    def test_root_that_is_not_a_folder(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(agent.main(["--root", str(self.root / "nowhere")]), 2)

    # R1

    def test_r1_superseded_branch_in_an_entry_file(self):
        self.write("CONTRIBUTING.md", CONTRIBUTING.replace("Run these:", "Open PRs into sprint3/example-server. Run these:"))
        self.assertOneFail("R1", "CONTRIBUTING.md", "sprint3/example-server", line=12)

    def test_r1_skills_and_nested_context_files_are_checked(self):
        self.write(".agents/skills/demo-skill/SKILL.md", "---\nname: demo-skill\ndescription: Demo.\n---\n\nTarget integrate/2026-10-26-box-robustness.\n")
        self.write("deploy/CONTEXT.md", "# deploy\n\nBranch sprint3/example-server.\n")
        paths = sorted(f[1] for f in self.fails("R1"))
        self.assertEqual(paths, [".agents/skills/demo-skill/SKILL.md", "deploy/CONTEXT.md"])

    def test_r1_history_lines_and_the_archive_are_allowed(self):
        self.write("AGENTS.md", "# Agents\n\nUpdated 2026-11-20.\n\nSprint 3 used sprint3/example-server (history).\n")
        self.assertEqual(self.fails(), [])  # docs/archive/2026-fall/old.md also names a superseded branch

    def test_r1_base_only_branch_needs_a_base_context(self):
        self.write("START-HERE.md", "# Start\n\nUpdated 2026-11-24.\n\nThe laptop checkout is on codex/teammate-usb-handoff.\n")
        self.assertEqual(self.fails(), [])
        self.write("START-HERE.md", "# Start\n\nUpdated 2026-11-24.\n\n`gh pr create --base codex/teammate-usb-handoff`\n")
        self.assertOneFail("R1", "START-HERE.md", "PR base", line=5)

    # R2

    def test_r2_date_claim_must_match_the_target_header(self):
        self.write("AGENTS.md", "# Agents\n\nUpdated 2026-11-20.\n\nState: [STATUS.md](docs/team/STATUS.md), as of 2026-10-26.\n")
        self.assertOneFail("R2", "AGENTS.md", "header says Updated 2026-11-11", line=5)

    def test_r2_backticked_path_and_relative_link_forms(self):
        self.write("docs/CONTEXT.md", "# docs\n\n| [team/STATUS.md](team/STATUS.md) | Updated 2026-11-11 |\n"
                                      "| `docs/team/STATUS.md` | last updated 2026-11-01 |\n")
        self.assertOneFail("R2", "docs/CONTEXT.md", "claims docs/team/STATUS.md is last updated 2026-11-01", line=4)

    def test_r2_target_without_header_warns(self):
        self.write("CONTEXT.md", "# Routing\n\n[handbook](docs/handbook/README.md)\n\n"
                                 "[Getting started](docs/handbook/getting-started.md), updated 2026-11-24.\n")
        self.assertEqual(self.fails(), [])
        warns = self.findings("WARN", "R2")
        self.assertEqual(len(warns), 1, warns)
        self.assertIn("no 'Updated YYYY-MM-DD' header", warns[0][4])

    def test_r2_ignores_dates_before_the_file_history_lines_and_fences(self):
        self.write("AGENTS.md", "# Agents\n\nUpdated 2026-11-20.\n\n"
                                "| Team state as of 2026-10-26 | [STATUS.md](docs/team/STATUS.md) |\n"
                                "Back then [STATUS.md](docs/team/STATUS.md) was updated 2026-10-26 (history).\n"
                                "```\n[STATUS.md](docs/team/STATUS.md) updated 2026-01-01\n```\n")
        self.assertEqual(self.fails(), [])

    # R3

    def test_r3_name_must_equal_the_folder(self):
        self.write(".agents/skills/demo-skill/SKILL.md", "---\nname: other-name\ndescription: Demo.\n---\n")
        self.assertOneFail("R3", ".agents/skills/demo-skill/SKILL.md", "expected the folder name 'demo-skill'")

    def test_r3_description_must_not_be_empty(self):
        self.write(".agents/skills/demo-skill/SKILL.md", "---\nname: demo-skill\ndescription:\n---\n")
        self.assertOneFail("R3", ".agents/skills/demo-skill/SKILL.md", "description is missing or empty")

    def test_r3_folded_description_counts(self):
        self.write(".agents/skills/demo-skill/SKILL.md", "---\nname: demo-skill\ndescription: >\n  Folded text.\n---\n")
        self.assertEqual(self.fails(), [])

    def test_r3_missing_front_matter_and_missing_skill_file(self):
        self.write(".agents/skills/demo-skill/SKILL.md", "# Demo\n\nname: demo-skill\n")
        (self.root / ".agents/skills/empty-skill").mkdir()
        found = sorted((f[1], f[4]) for f in self.fails("R3"))
        self.assertEqual(found, [(".agents/skills/demo-skill/SKILL.md", "no front matter (a '---' block with name and description)"),
                                 (".agents/skills/empty-skill", "skill folder has no SKILL.md")])

    # R4

    def test_r4_claude_md_at_most_ten_lines(self):
        self.write("CLAUDE.md", "[AGENTS.md](AGENTS.md) [CONTEXT.md](CONTEXT.md)\n" + "line\n" * 10)
        self.assertOneFail("R4", "CLAUDE.md", "11 lines (max 10)", line=11)

    def test_r4_claude_md_must_link_agents_and_context(self):
        self.write("CLAUDE.md", "# SprintForge\n\n`AGENTS.md` and [routing](CONTEXT.md).\n")
        self.assertOneFail("R4", "CLAUDE.md", "does not link AGENTS.md")

    # R5

    def test_r5_every_handbook_page_is_in_the_index(self):
        self.write("docs/handbook/roadmap.md", "# Roadmap\n")
        self.write("docs/handbook/how-to/change-wording.md", "# Change wording\n")
        paths = sorted(f[1] for f in self.fails("R5"))
        self.assertEqual(paths, ["docs/handbook/how-to/change-wording.md", "docs/handbook/roadmap.md"])

    def test_r5_readme_and_context_link_the_index(self):
        self.write("README.md", "# SprintForge\n\n`docs/handbook/README.md`\n")
        self.assertOneFail("R5", "README.md", "does not link the handbook index")
        self.write("README.md", "# SprintForge\n\n[Handbook](docs/handbook/)\n")
        self.assertEqual(self.fails(), [])

    def test_r5_missing_index(self):
        (self.root / "docs/handbook/README.md").unlink()
        self.assertOneFail("R5", "docs/handbook/README.md", "the handbook index is missing")

    # R6

    def test_r6_every_tests_command_is_in_a_workflow(self):
        self.write(".github/workflows/fast-checks.yml", WORKFLOW.replace("      - run: python -B tools/icm_check.py\n", ""))
        self.assertOneFail("R6", "CONTRIBUTING.md", "'python -B tools/icm_check.py' is not run", line=15)

    def test_r6_reads_only_the_tests_section(self):
        commands = agent.tests_commands(CONTRIBUTING.splitlines())
        self.assertEqual([c for _n, c in commands], [
            "python -B tools/icm_check.py",
            'python -B -m unittest discover -s tests -p "test_team*.py"',
            "npm test",
        ])

    def test_r6_missing_section_and_empty_section(self):
        self.write("CONTRIBUTING.md", "# Contributing\n\n## Branches\n\nUse main.\n")
        self.assertOneFail("R6", "CONTRIBUTING.md", "no 'Tests' section")
        self.write("CONTRIBUTING.md", "# Contributing\n\n## Tests\n\nRun the tests.\n")
        self.assertOneFail("R6", "CONTRIBUTING.md", "no fenced commands")

    # R7

    def test_r7_old_updated_header_is_only_a_warning(self):
        self.write("AGENTS.md", "# Agents\n\nUpdated 2026-10-01.\n")
        self.assertEqual(self.fails(), [])
        warns = self.findings("WARN", "R7")
        self.assertEqual([(w[1], w[2]) for w in warns], [("AGENTS.md", 3)])
        self.assertIn("54 days before 2026-11-24", warns[0][4])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(agent.main(["--root", str(self.root), "--today", "2026-11-24"]), 0)
        self.assertIn("1 WARN", out.getvalue())

    def test_r7_thirty_days_is_still_fresh(self):
        self.write("AGENTS.md", "# Agents\n\nUpdated 2026-10-25.\n")
        self.assertEqual(self.findings("WARN", "R7"), [])

    def test_r7_default_today_without_git_is_the_calendar_date(self):
        self.assertIsInstance(agent.last_commit_date(self.root), dt.date)

    # R8

    def test_r8_lists_must_match_both_ways(self):
        self.write(".github/review-rules.yml", "release_pinned:\n  - controller/edge.py\n  - controller/gateway.py\n")
        found = sorted((f[1], f[4]) for f in self.fails("R8"))
        self.assertEqual(found, [
            (".github/review-rules.yml", "'db/migrations' is release-pinned in controller/CONTEXT.md but not here"),
            ("controller/CONTEXT.md", "'controller/gateway.py' is release-pinned in .github/review-rules.yml but not here"),
        ])

    def test_r8_inline_list_basenames_and_path_keys(self):
        self.write(".github/review-rules.yml", "release_pinned: [edge.py, 'db/migrations/']\n")
        self.assertEqual(self.fails(), [])
        self.write(".github/review-rules.yml", "policy:\n  release_pinned_paths:\n    - path: controller/edge.py\n      why: edge\n    - path: db/migrations/**\n  next: 2\n")
        self.assertEqual(self.fails(), [])

    def test_r8_reads_the_json_with_comments_format(self):
        # The real .github/review-rules.yml: JSON with whole-line # comments, quoted keys, prefixes apart.
        rules = JSON_RULES
        self.write(".github/review-rules.yml", rules)
        self.assertEqual(self.fails(), [])
        self.write(".github/review-rules.yml", rules.replace('["db/migrations/"]', '[]'))
        found = self.fails("R8")
        self.assertEqual([(f[1], f[2], f[4]) for f in found], [
            (".github/review-rules.yml", 7, "'db/migrations' is release-pinned in controller/CONTEXT.md but not here")])

    def test_r8_json_without_the_keys_fails(self):
        self.write(".github/review-rules.yml", '{"schema": 1, "other": []}')
        self.assertOneFail("R8", ".github/review-rules.yml", "no release_pinned list")

    def test_r8_skipped_with_a_note_when_rules_file_is_absent(self):
        (self.root / ".github/review-rules.yml").unlink()
        self.assertEqual(self.fails(), [])
        notes = self.findings("NOTE", "R8")
        self.assertEqual(len(notes), 1)
        self.assertIn("skipped", notes[0][4])

    def test_r8_missing_section(self):
        self.write("controller/CONTEXT.md", "# controller\n\n## Rules\n")
        self.assertOneFail("R8", "controller/CONTEXT.md", "no 'Release-pinned files' section")

    # the real repository

    def test_real_repository(self):
        if not (REPO / "docs/handbook/README.md").is_file():
            self.skipTest("the handbook is not merged into this tree yet (R5 and R6 need it)")
        started = time.monotonic()
        findings, _count = agent.check(REPO)
        elapsed = time.monotonic() - started
        failures = [f for f in findings if f[0] == "FAIL"]
        self.assertEqual(failures, [], "\n".join(f"{p}:{n} {r} {m}" for _l, p, n, r, m in failures))
        self.assertLess(elapsed, 5.0)


if __name__ == "__main__":
    unittest.main()
