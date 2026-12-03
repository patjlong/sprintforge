"""Tests for tools/icm_check.py on small temporary trees, plus one run on the real repository."""
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sprintforge_icm_check", REPO / "tools" / "icm_check.py")
icm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(icm)

STAGES = ("01-plan", "02-build", "03-integrate")


class IcmCheckCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sprintforge icm ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write("CONTEXT.md", "# Routing\n\n[Contributing](CONTRIBUTING.md)\n[Stage](docs/process/stages/01-plan/CONTEXT.md#inputs)\n")
        self.write("CONTRIBUTING.md", "# Contributing\n\nSee [the web](https://example.com) and [top](#contributing).\n")
        self.write("REVIEW.md", "# Review\n\n`[not a link](missing.md)`\n\n```\n[also not a link](missing.md)\n```\n")
        self.write("docs/architecture/overview.md", "# Overview\n\n[root](../../CONTEXT.md)\n")
        self.write("docs/process/CONTEXT.md", "# Process\n\n[01](stages/01-plan/)\n")
        for stage in STAGES:
            self.make_stage(stage)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def make_stage(self, name):
        base = f"docs/process/stages/{name}"
        self.write(f"{base}/CONTEXT.md", f"# {name}\n\n[process](../../CONTEXT.md)\n")
        self.write(f"{base}/references/.gitkeep", "")
        self.write(f"{base}/output/.gitkeep", "")

    def findings(self):
        return icm.check(self.root)[0]

    def assertOneFinding(self, path_fragment, reason_fragment):
        found = self.findings()
        self.assertEqual(len(found), 1, found)
        path, _line, reason = found[0]
        self.assertIn(path_fragment, path)
        self.assertIn(reason_fragment, reason)

    def test_passing_tree(self):
        findings, count = icm.check(self.root)
        self.assertEqual(findings, [])
        self.assertGreaterEqual(count, 7)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(icm.main(["--root", str(self.root)]), 0)
        self.assertTrue(out.getvalue().startswith("OK "), out.getvalue())

    def test_context_over_80_lines(self):
        self.write("controller/CONTEXT.md", "line\n" * 81)
        found = self.findings()
        self.assertEqual(found, [("controller/CONTEXT.md", 81, "CONTEXT.md has 81 lines (max 80)")])
        self.write("controller/CONTEXT.md", "line\n" * 80)
        self.assertEqual(self.findings(), [])

    def test_reference_over_200_lines(self):
        self.write("docs/process/stages/02-build/references/template.md", "line\n" * 201)
        self.assertOneFinding("02-build/references/template.md", "201 lines")

    def test_broken_link(self):
        self.write("REVIEW.md", "# Review\n\n[gone](docs/nowhere.md#part)\n")
        found = self.findings()
        self.assertEqual(found, [("REVIEW.md", 3, "broken link: docs/nowhere.md#part")])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(icm.main(["--root", str(self.root)]), 1)
        self.assertIn("FAIL REVIEW.md:3 broken link: docs/nowhere.md#part", out.getvalue())

    def test_link_leaving_repository(self):
        self.write("docs/architecture/data.md", "[up](../../../outside.md)\n")
        self.assertOneFinding("docs/architecture/data.md", "leaves the repository")

    def test_em_dash(self):
        self.write("docs/process/CONTEXT.md", "# Process\n\nOne \u2014 two\n")
        found = self.findings()
        self.assertEqual(len(found), 1, found)
        self.assertEqual(found[0][:2], ("docs/process/CONTEXT.md", 3))

    def test_stage_missing_output(self):
        (self.root / "docs/process/stages/02-build/output/.gitkeep").unlink()
        (self.root / "docs/process/stages/02-build/output").rmdir()
        self.assertOneFinding("stages/02-build", "no output/")

    def test_stage_numbering_gap(self):
        self.make_stage("05-review")
        self.assertOneFinding("stages/05-review", "expected 04")

    def test_stage_bad_name(self):
        self.make_stage("04-Deploy")
        self.assertOneFinding("stages/04-Deploy", "NN-name")

    def test_ignored_folder_name(self):
        self.write("docs/process/stages/01-plan/output/reports/sprint-1-plan.md", "# Plan\n")
        self.assertOneFinding("output/reports", "dropped by .gitignore")

    def test_context_under_shipped_prefix(self):
        self.write("deploy/ubuntu/CONTEXT.md", "# Deploy\n")
        self.assertOneFinding("deploy/ubuntu/CONTEXT.md", "shipped prefix")
        (self.root / "deploy/ubuntu/CONTEXT.md").unlink()
        self.write("deploy/CONTEXT.md", "# Deploy\n")
        self.assertEqual(self.findings(), [])

    def test_entry_files_handbook_and_benchmarks_are_link_checked(self):
        for rel in ("README.md", "AGENTS.md", "START-HERE.md", "docs/handbook/README.md",
                    "docs/handbook/how-to/add-a-thing.md", "benchmarks/README.md"):
            self.write(rel, "# Page\n\n[gone](missing-page.md)\n")
        found = sorted(path for path, _line, reason in self.findings() if reason == "broken link: missing-page.md")
        self.assertEqual(found, ["AGENTS.md", "README.md", "START-HERE.md", "benchmarks/README.md",
                                 "docs/handbook/README.md", "docs/handbook/how-to/add-a-thing.md"])

    def test_em_dash_in_the_handbook(self):
        self.write("docs/handbook/latency.md", "# Latency\n\nSilence \u2014 then speech\n")
        self.assertOneFinding("docs/handbook/latency.md", "em dash")

    def test_all_md_link_checks_other_markdown_but_not_vendored_trees(self):
        self.write("docs/notes-page.md", "# Notes\n\n[gone](nowhere.md) and one \u2014 dash\n")
        self.write("upstream/README.md", "[vendored](assets/missing.png)\n")
        self.write("upstream/web/src/thing/README.md", "[vendored](missing.md)\n")
        self.write("third_party/LiveTalking/README.md", "[vendored](missing.md)\n")
        self.assertEqual(self.findings(), [])
        found, count = icm.check(self.root, all_md=True)
        self.assertEqual(found, [("docs/notes-page.md", 3, "broken link: nowhere.md")])  # links only, no dash check
        self.assertGreater(count, icm.check(self.root)[1])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(icm.main(["--root", str(self.root), "--all-md"]), 1)
        self.assertIn("FAIL docs/notes-page.md:3 broken link: nowhere.md", out.getvalue())

    def test_all_md_still_checks_upstream_context(self):
        self.write("upstream/CONTEXT.md", "# upstream\n\n[gone](web/missing.md)\n")
        self.assertOneFinding("upstream/CONTEXT.md", "broken link")
        self.assertEqual(len(icm.check(self.root, all_md=True)[0]), 1)

    def test_real_repository_has_no_findings(self):
        findings, _count = icm.check(REPO)
        self.assertEqual(findings, [], "\n".join(f"{p}:{n} {r}" for p, n, r in findings))


if __name__ == "__main__":
    unittest.main()
