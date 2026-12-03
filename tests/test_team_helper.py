"""Contributor helper boundary tests. No network, real GitHub, GPU, or physical USB."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

SPEC = importlib.util.spec_from_file_location("sprintforge_team", Path(__file__).parents[1] / "tools" / "team.py")
team = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(team)
FID = "20261020-120000-abcdef"
SHA = "a" * 64


def preview():
    return {"schema": 1, "repository": team.REPO, "feedback_id": FID, "evidence_sha256": SHA,
            "marker": "sprintforge-feedback:" + FID, "app_version": "2026.10.19-1", "category": "bug",
            "summary": "The feedback button stays disabled after cancelling.",
            "reproduction": ["Open the demo.", "Open feedback and cancel.", "Open feedback again."],
            "expected": "The send button is available.", "observed": "The send button remains disabled."}


class TempCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sprintforge team ")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "checkout with spaces"
        self.root.mkdir()
        self.private = self.base / "private reports"
        self.private.mkdir()

    def json_file(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path


class PathTests(TempCase):
    def test_rejects_report_inside_checkout(self):
        with self.assertRaisesRegex(team.Refused, "outside the checkout"):
            team.outside_git(self.root / "reports", self.root)

    def test_rejects_report_inside_other_git_checkout(self):
        other = self.base / "other"
        (other / ".git").mkdir(parents=True)
        with self.assertRaisesRegex(team.Refused, "Git checkout"):
            team.outside_git(other / "reports", self.root)

    def test_rejects_git_worktree_marker_file(self):
        other = self.base / "worktree"
        other.mkdir()
        (other / ".git").write_text("gitdir: elsewhere")
        with self.assertRaises(team.Refused):
            team.outside_git(other / "reports", self.root)

    def test_accepts_private_space_path(self):
        self.assertEqual(team.outside_git(self.private, self.root), self.private.resolve())

    def test_rejects_symlink(self):
        link = self.base / "linked reports"
        try:
            link.symlink_to(self.private, target_is_directory=True)
        except OSError:
            self.skipTest("This account cannot create symlinks")
        with self.assertRaisesRegex(team.Refused, "Links"):
            team.outside_git(link / "nested", self.root)

    def test_rejects_wrong_repeated_usb_without_delegation(self):
        with mock.patch.object(team, "delegated") as delegate, redirect_stderr(io.StringIO()):
            self.assertEqual(team.main(["apply", "--stick", str(self.private),
                                       "--package", str(self.base / "package"),
                                       "--confirm-stick", str(self.base / "wrong")]), 2)
            delegate.assert_not_called()

    def test_rejects_short_revision_without_delegation(self):
        with mock.patch.object(team, "delegated") as delegate, redirect_stderr(io.StringIO()):
            self.assertEqual(team.main(["package", "--stick", str(self.private),
                                       "--out", str(self.base / "package"),
                                       "--version", "2026.10.20-1", "--revision", "deadbeef"]), 2)
            delegate.assert_not_called()


class PreviewTests(TempCase):
    def make_intake(self, raw=None):
        raw = raw or {"id": FID, "category": "bug", "app_version": "2026.10.19-1",
                      "text": "Student Jane jane@example.com answered a private question. api_key=secret_value",
                      "context": {"student_id": "12345"}, "screenshot": "screenshot.png"}
        intake = self.private / "intake"
        source = self.json_file(intake / "reports" / "feedback" / FID / "feedback.json", raw)
        (source.parent / "screenshot.png").write_bytes(b"private student image")
        self.json_file(intake / "intake.json", {"schema": 1, "tool": "field_intake", "files": [
            {"path": f"reports/feedback/{FID}/feedback.json", "sha256": team.sha256(source), "size": source.stat().st_size},
            {"path": f"reports/feedback/{FID}/screenshot.png", "sha256": "b" * 64, "size": 21},
        ]})
        return intake, source

    def test_defaults_copy_no_freeform_or_attachments(self):
        intake, source = self.make_intake()
        original = source.read_bytes()
        paths = team.feedback_previews(intake, self.root)
        self.assertEqual(len(paths), 1)
        text = paths[0].read_text()
        for private in ("Jane", "jane@", "private question", "secret_value", "12345", "screenshot.png"):
            self.assertNotIn(private, text)
        data = team.read_json(paths[0])
        self.assertEqual(data["summary"], "")
        self.assertEqual(data["feedback_id"], FID)
        self.assertEqual(data["evidence_sha256"], team.sha256(source))
        self.assertEqual(source.read_bytes(), original)

    def test_repeated_preview_preserves_human_edits(self):
        intake, _ = self.make_intake()
        path = team.feedback_previews(intake, self.root)[0]
        data = team.read_json(path)
        data["summary"] = "Reviewed anonymous report."
        self.json_file(path, data)
        team.feedback_previews(intake, self.root)
        self.assertEqual(team.read_json(path)["summary"], "Reviewed anonymous report.")

    def test_modified_intake_refuses(self):
        intake, source = self.make_intake()
        source.write_text('{"id": "' + FID + '"}')
        with self.assertRaisesRegex(team.Refused, "changed after intake"):
            team.feedback_previews(intake, self.root)

    def test_mismatched_feedback_id_refuses(self):
        intake, _ = self.make_intake({"id": "20261020-000000-aaaaaa", "category": "bug"})
        with self.assertRaisesRegex(team.Refused, "differs"):
            team.feedback_previews(intake, self.root)

    def test_raw_path_traversal_not_followed(self):
        intake = self.private / "intake"
        self.json_file(intake / "intake.json", {"schema": 1, "tool": "field_intake", "files": [
            {"path": "../../private.json", "sha256": SHA, "size": 1}]})
        self.assertEqual(team.feedback_previews(intake, self.root), [])

    def test_empty_summary_refuses_publication(self):
        data = preview()
        data["summary"] = ""
        with self.assertRaisesRegex(team.Refused, "anonymous summary"):
            team.issue_body(data)

    def test_credential_email_private_path_and_student_fields_rejected(self):
        for value in ("password=abc123", "user@example.org", "C:\\Users\\Student\\answers.txt",
                      "student_answer: private text", "https://secret.example/credentials",
                      "ghp_1234567890abcdefghijk", "sk-abcdefghijklmnop", "<!-- bad -->"):
            with self.subTest(value=value):
                data = preview()
                data["observed"] = value
                with self.assertRaisesRegex(team.Refused, "protected"):
                    team.issue_body(data)

    def test_raw_unallowlisted_field_refused(self):
        data = preview()
        data["screenshot"] = "leak"
        with self.assertRaisesRegex(team.Refused, "Unsupported preview"):
            team.issue_body(data)

    def test_active_markdown_attachment_is_refused(self):
        data = preview()
        data["summary"] = "Screenshot: ![private](data:image/png;base64,abc)"
        with self.assertRaisesRegex(team.Refused, "protected"):
            team.issue_body(data)

    def test_unrecognized_source_version_not_copied(self):
        intake, _ = self.make_intake({"id": FID, "category": "bug", "app_version": "PrivateStudentName"})
        path = team.feedback_previews(intake, self.root)[0]
        self.assertEqual(team.read_json(path)["app_version"], "unknown")

    def test_structured_untrusted_category_falls_back_to_other(self):
        intake, _ = self.make_intake({"id": FID, "category": {"student": "private"}})
        path = team.feedback_previews(intake, self.root)[0]
        data = team.read_json(path)
        self.assertEqual(data["category"], "other")
        self.assertNotIn("student", path.read_text())

    def test_malformed_intake_inventory_refuses_cleanly(self):
        intake = self.private / "intake"
        self.json_file(intake / "intake.json", {"schema": 1, "tool": "field_intake", "files": ["invalid"]})
        with self.assertRaisesRegex(team.Refused, "malformed file"):
            team.feedback_previews(intake, self.root)

    def test_published_body_has_id_hash_version_and_review(self):
        body = team.issue_body(preview())
        for expected in (FID, SHA, "2026.10.19-1", "Reproduction steps", "private"):
            self.assertIn(expected, body)

    def test_missing_or_forged_marker_refused(self):
        data = preview()
        data["marker"] = "someone-else"
        with self.assertRaisesRegex(team.Refused, "marker"):
            team.issue_body(data)

    def test_real_intake_cli_preserves_original_and_previews(self):
        stick = self.base / "fake removable drive"
        original = self.json_file(stick / "reports" / "feedback" / FID / "feedback.json",
                                  {"id": FID, "category": "bug", "app_version": "2026.10.19-1",
                                   "text": "Private input must remain local."})
        original_bytes = original.read_bytes()
        out = self.private / "new intake"
        with redirect_stdout(io.StringIO()):
            code = team.main(["intake", "--stick", str(stick), "--out", str(out)])
        self.assertEqual(code, 0)
        self.assertEqual(original.read_bytes(), original_bytes)
        results = list(out.glob("*/intake.json"))
        self.assertEqual(len(results), 1)
        created = team.feedback_previews(results[0].parent, self.root)
        self.assertEqual(len(created), 1)
        self.assertNotIn("Private input", created[0].read_text())
        self.assertEqual(team.read_json(created[0])["evidence_sha256"],
                         hashlib.sha256(original_bytes).hexdigest())


class PublishTests(TempCase):
    def setUp(self):
        super().setUp()
        self.path = self.json_file(self.private / "preview.json", preview())
        self.sha = team.sha256(self.path)
        self.state = self.private / "state"
        self.url = f"https://github.com/{team.REPO}/issues/42"
        self.calls = []
        self.patches = [
            mock.patch.object(team, "require_feedback_destination"),
            mock.patch.object(team, "state_dir", return_value=self.state),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def fake_run(self, args, *a, **kw):
        self.calls.append(args)
        if args[1:3] == ["auth", "status"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[1] == "api":
            return subprocess.CompletedProcess(args, 0, "[[]]", "")
        if args[1:3] == ["issue", "create"]:
            receipt = team.read_json(self.state / "feedback-receipts" / (FID + ".json"))
            self.assertEqual(receipt["status"], "outcome-unknown")
            return subprocess.CompletedProcess(args, 0, self.url + "\n", "")
        self.fail(f"Unexpected subprocess {args}")

    def test_portfolio_publish_refuses_before_network(self):
        self.patches[0].stop()
        with mock.patch.object(team, "run") as run:
            with self.assertRaisesRegex(team.Refused, "disabled in the portfolio copy"):
                team.publish_feedback(self.path, self.sha, self.root)
            run.assert_not_called()

    def test_publish_durable_receipt_and_body_file(self):
        with mock.patch.object(team, "run", side_effect=self.fake_run):
            self.assertEqual(team.publish_feedback(self.path, self.sha, self.root), self.url)
        receipt = team.read_json(self.state / "feedback-receipts" / (FID + ".json"))
        self.assertEqual(receipt["status"], "published")
        self.assertEqual(receipt["url"], self.url)
        create = [x for x in self.calls if x[1:3] == ["issue", "create"]][0]
        self.assertIn("--body-file", create)
        self.assertFalse((self.state / "feedback-receipts" / (FID + ".lock")).exists())

    def test_changed_preview_refuses_before_network(self):
        self.path.write_text(self.path.read_text() + "\n")
        with mock.patch.object(team, "run") as runner:
            with self.assertRaisesRegex(team.Refused, "digest changed"):
                team.publish_feedback(self.path, self.sha, self.root)
            runner.assert_not_called()

    def test_existing_remote_issue_deduplicates(self):
        with mock.patch.object(team, "run", side_effect=self.fake_run), \
                mock.patch.object(team, "remote_issue", return_value=self.url):
            self.assertEqual(team.publish_feedback(self.path, self.sha, self.root), self.url)
        self.assertFalse(any(x[1:3] == ["issue", "create"] for x in self.calls))

    def test_unknown_outcome_never_reposts_automatically(self):
        def uncertain(args, *a, **kw):
            if args[1:3] == ["issue", "create"]:
                self.calls.append(args)
                return subprocess.CompletedProcess(args, 1, "", "timeout")
            return self.fake_run(args, *a, **kw)
        with mock.patch.object(team, "run", side_effect=uncertain):
            with self.assertRaisesRegex(team.Refused, "uncertain"):
                team.publish_feedback(self.path, self.sha, self.root)
            with self.assertRaisesRegex(team.Refused, "earlier publication"):
                team.publish_feedback(self.path, self.sha, self.root)
        self.assertEqual(sum(x[1:3] == ["issue", "create"] for x in self.calls), 1)

    def test_unknown_outcome_reconciles_on_next_run(self):
        self.json_file(self.state / "feedback-receipts" / (FID + ".json"), {"status": "outcome-unknown"})
        with mock.patch.object(team, "run", side_effect=self.fake_run), \
                mock.patch.object(team, "remote_issue", return_value=self.url):
            self.assertEqual(team.publish_feedback(self.path, self.sha, self.root), self.url)
        self.assertFalse(any(x[1:3] == ["issue", "create"] for x in self.calls))

    def test_remote_failure_refuses_before_creation(self):
        def unavailable(args, *a, **kw):
            if args[1] == "api":
                return subprocess.CompletedProcess(args, 1, "", "offline")
            return self.fake_run(args, *a, **kw)
        with mock.patch.object(team, "run", side_effect=unavailable):
            with self.assertRaisesRegex(team.Refused, "Could not check"):
                team.publish_feedback(self.path, self.sha, self.root)
        self.assertFalse(any(x[1:3] == ["issue", "create"] for x in self.calls))

    def test_persistent_lock_stops_concurrent_publish(self):
        folder = self.state / "feedback-receipts"
        folder.mkdir(parents=True)
        (folder / (FID + ".lock")).write_text("existing run")
        with mock.patch.object(team, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(team.Refused, "locked"):
                team.publish_feedback(self.path, self.sha, self.root)
        self.assertTrue((folder / (FID + ".lock")).exists())

    def test_paginated_exact_marker_lookup(self):
        issue = {"body": team.issue_body(preview()), "html_url": self.url}
        result = subprocess.CompletedProcess([], 0, json.dumps([[], [issue]]), "")
        with mock.patch.object(team, "run", return_value=result):
            self.assertEqual(team.remote_issue(preview()["marker"], self.root), self.url)

    def test_pull_request_marker_is_not_feedback_issue(self):
        issue = {"body": team.issue_body(preview()), "html_url": self.url, "pull_request": {}}
        result = subprocess.CompletedProcess([], 0, json.dumps([[issue]]), "")
        with mock.patch.object(team, "run", return_value=result):
            self.assertIsNone(team.remote_issue(preview()["marker"], self.root))

    def test_remote_same_id_different_evidence_refuses(self):
        data = preview()
        data["evidence_sha256"] = "b" * 64
        issue = {"body": team.issue_body(data), "html_url": self.url}
        result = subprocess.CompletedProcess([], 0, json.dumps([[issue]]), "")
        with mock.patch.object(team, "run", return_value=result):
            with self.assertRaisesRegex(team.Refused, "different or missing evidence"):
                team.remote_issue(data["marker"], self.root, evidence_sha256=SHA)

    def test_local_receipt_collision_refuses(self):
        self.json_file(self.state / "feedback-receipts" / (FID + ".json"),
                       {"status": "published", "evidence_sha256": "b" * 64})
        with mock.patch.object(team, "run", side_effect=self.fake_run):
            with self.assertRaisesRegex(team.Refused, "same feedback ID"):
                team.publish_feedback(self.path, self.sha, self.root)
        self.assertFalse(any(x[1:3] == ["issue", "create"] for x in self.calls))


@unittest.skipUnless(shutil.which("git"), "Git not installed")
class GitTests(TempCase):
    def setUp(self):
        super().setUp()
        self.git("init")
        self.git("config", "user.name", "Synthetic Test")
        self.git("config", "user.email", "synthetic@example.invalid")
        (self.root / "file.txt").write_text("baseline\n")
        self.git("add", "file.txt")
        self.git("commit", "-m", "synthetic fixture")

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_new_branch_preserves_staged_unstaged_and_untracked(self):
        (self.root / "file.txt").write_text("staged\n")
        self.git("add", "file.txt")
        (self.root / "file.txt").write_text("unstaged\n")
        (self.root / "new.txt").write_text("untracked\n")
        before = (self.git("diff"), self.git("diff", "--cached"), self.git("status", "--porcelain"))
        with redirect_stdout(io.StringIO()):
            team.develop("feature/synthetic-change", self.root)
        after = (self.git("diff"), self.git("diff", "--cached"), self.git("status", "--porcelain"))
        self.assertEqual(before, after)
        self.assertEqual(self.git("branch", "--show-current"), "feature/synthetic-change")

    def test_existing_branch_refuses_switch(self):
        self.git("branch", "feature/already-here")
        before = self.git("branch", "--show-current")
        with self.assertRaisesRegex(team.Refused, "already exists"):
            team.develop("feature/already-here", self.root)
        self.assertEqual(before, self.git("branch", "--show-current"))



class RecoveryTests(unittest.TestCase):
    def test_toolless_recovery_honestly_limits_rollback(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(team.recovery(None), 0)
        self.assertIn("does not restore dependencies or data", output.getvalue())
        self.assertIn("Chat-only assistants", output.getvalue())
        self.assertIn("Never erase an outcome-unknown receipt", output.getvalue())

    def test_inspecting_recovery_does_not_modify_usb(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(team, "delegated") as delegate, redirect_stdout(io.StringIO()):
                self.assertEqual(team.recovery(Path(temp)), 0)
                delegate.assert_not_called()

    def test_recovery_requires_matching_explicit_target(self):
        with tempfile.TemporaryDirectory() as temp:
            stick = Path(temp)
            with mock.patch.object(team, "delegated", return_value=0) as delegate, redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(team.Refused, "does not match"):
                    team.recovery(stick, stick / "wrong")
                delegate.assert_not_called()
                self.assertEqual(team.recovery(stick, stick), 0)
                delegate.assert_called_once_with("recover", ["--stick", str(stick)])

    def test_missing_test_dependencies_do_not_report_vacuous_pass(self):
        missing = subprocess.CompletedProcess([], 1, "", "ModuleNotFoundError")
        out = io.StringIO()
        with mock.patch.object(team, "run", return_value=missing) as runner, redirect_stdout(out):
            self.assertEqual(team.baseline_tests(), 1)
            self.assertEqual(runner.call_count, 1)
        self.assertIn("TLS checks must use a real backend", out.getvalue())
        self.assertIn("requirements-test.txt", out.getvalue())


if __name__ == "__main__":
    unittest.main()
