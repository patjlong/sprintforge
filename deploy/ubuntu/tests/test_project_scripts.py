"""deploy/project: the start.sh, stop.sh and README.md graders run from ~/project (Server Guide V2, 2026-11-09).

    python -m unittest discover -s deploy/ubuntu/tests -p "test_project_scripts.py"

The scripts run under a POSIX sh (dash on Ubuntu, Git's sh on Windows) against a fake `sprintforge` command in a
temporary HOME, so nothing real starts or stops. shellcheck runs when it is installed.
"""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DEV_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
PROJECT = os.path.join(DEV_ROOT, "deploy", "project")
SH = shutil.which("dash") or shutil.which("sh")
needs_sh = unittest.skipUnless(SH, "no POSIX sh on this machine")

# a stand-in for ~/.local/bin/sprintforge: records its arguments, prints what sfctl prints, exits with FAKE_RC
FAKE = """#!/bin/sh
echo "$*" >>"$HOME/calls.txt"
if [ "$1" = start ]; then
  case "${FAKE_LAN:-ok}" in
    ok) echo "student URL:   ${FAKE_STUDENT:-https://192.0.2.254:8600/?mode=live#/student}" ;;
    tls) echo "WARN: LAN TLS did not verify; use the on-box window and sprintforge fix." ;;
  esac
  echo "kiosk URL:     http://127.0.0.1:8699/?mode=live#/student   (the box's own browser)"
  echo "professor:     on this box, sprintforge open professor; from a laptop, the 'SprintForge Professor (Room 2011)' shortcut (one-time ticket)."
fi
if [ "$1" = stop ]; then
  echo "GPU now 100 of 16000 MiB in use (whole GPU, all users)"
fi
exit "${FAKE_RC:-0}"
"""


def sh_path(path):
    """The path as the shell sees it (Git's sh on Windows takes C:/... with forward slashes)."""
    return path.replace("\\", "/")


@needs_sh
class ProjectScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sf-project-")
        self.home = os.path.join(self.tmp, "home")
        self.project = os.path.join(self.home, "project")
        os.makedirs(self.project)
        for name in ("start.sh", "stop.sh", "README.md"):
            shutil.copyfile(os.path.join(PROJECT, name), os.path.join(self.project, name))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_fake(self, where=(".local", "bin", "sprintforge")):
        path = os.path.join(self.home, *where)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", newline="\n") as fh:
            fh.write(FAKE)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return path

    def run_script(self, name, **env):
        full = dict(os.environ, HOME=sh_path(self.home), **env)
        full.pop("SF_HOME", None)
        full["PATH"] = os.pathsep.join(p for p in full.get("PATH", "").split(os.pathsep) if "nvidia" not in p.lower())
        return subprocess.run([SH, sh_path(os.path.join(self.project, name))], cwd=self.tmp, env=full,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def calls(self):
        with open(os.path.join(self.home, "calls.txt")) as fh:
            return fh.read().split("\n")[:-1]

    def read_log(self, name="run.txt"):
        with open(os.path.join(self.project, "logs", name)) as fh:
            return fh.read()

    def test_start_runs_sprintforge_start_logs_and_prints_the_addresses(self):
        self.install_fake()
        done = self.run_script("start.sh")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.calls(), ["start"])
        self.assertIn("https://192.0.2.254:8600/?mode=live#/student", done.stdout)
        self.assertIn("SprintForge is running.", done.stdout)
        self.assertIn("./stop.sh", done.stdout)
        log = self.read_log()
        self.assertIn("student URL:   https://192.0.2.254:8600/?mode=live#/student", log)
        self.assertIn("command: ", log)
        self.assertNotIn("token=", log)
        self.assertFalse(os.path.exists(os.path.join(self.project, "logs", ".start-status")))
        # a second run while it is up: start again (sfctl keeps a running station), the old log is kept once
        again = self.run_script("start.sh")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(self.calls(), ["start", "start"])
        self.assertIn("SprintForge is running.", self.read_log("run.prev.txt"))

    def test_start_reports_a_failed_start_with_its_exit_code(self):
        self.install_fake()
        done = self.run_script("start.sh", FAKE_RC="3")
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("FAILED: sprintforge start exited 3", done.stderr)
        self.assertNotIn("SprintForge is running.", done.stdout)
        self.assertIn("FAILED: sprintforge start exited 3", self.read_log())

    def test_the_student_address_is_the_one_sprintforge_printed(self):
        self.install_fake()
        done = self.run_script("start.sh", FAKE_STUDENT="https://10.0.0.7:8610/?mode=live#/student")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("Student view (open on a laptop on the lab Wi-Fi):  https://10.0.0.7:8610/?mode=live#/student",
                      done.stdout)
        self.assertNotIn("192.0.2.254", done.stdout)
        # review 2026-11-09: a one-time ticket pasted at the same server's /prof/ticket, never a token link
        self.assertIn("prof-ticket  here, then within 60 s open https://10.0.0.7:8610/prof/ticket", done.stdout)
        self.assertNotIn("token=", done.stdout)

    def test_an_on_box_only_start_is_a_failure(self):
        # sfctl exits 0 when LAN TLS did not verify, or in air-gapped mode, but prints no student URL (review 2026-11-09)
        self.install_fake()
        for lan, reason in (("tls", "Reason: WARN: LAN TLS did not verify"), ("air", "air-gapped mode")):
            done = self.run_script("start.sh", FAKE_LAN=lan)
            self.assertEqual(done.returncode, 3, (lan, done.stdout + done.stderr))
            self.assertIn("FAILED: SprintForge started for this box only", done.stderr)
            self.assertIn(reason, done.stderr)
            self.assertIn("fix", done.stderr)
            self.assertNotIn("SprintForge is running.", done.stdout)
            self.assertNotIn("Student view", done.stdout)
            self.assertIn("FAILED: SprintForge started for this box only", self.read_log())

    def test_the_professor_sign_in_needs_no_terminal_and_no_link(self):
        self.install_fake()
        done = self.run_script("start.sh")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # professor accounts (2026-11-10): the chooser page and an account sign-in, and the team's ticket underneath
        self.assertIn("Professor view (open on a laptop on the lab Wi-Fi):  https://192.0.2.254:8600/?mode=live\n",
                      done.stdout)
        self.assertIn("sign in with a professor account", done.stdout)
        self.assertIn("Team (operator) sign-in: run ", done.stdout)
        self.assertIn("https://192.0.2.254:8600/prof/ticket", done.stdout)
        self.assertNotIn("Dog", self.read_log())                        # no password, not even the public test one
        self.assertNotIn("NOT shown", done.stdout)
        self.assertNotIn("token", self.read_log().replace("one-time", ""))

    def test_falls_back_to_the_sfctl_wrapper(self):
        self.install_fake(("sprintforge", "bin", "sfctl"))
        self.assertEqual(self.run_script("start.sh").returncode, 0)
        self.assertEqual(self.run_script("stop.sh").returncode, 0)
        self.assertEqual(self.calls(), ["start", "stop"])

    def test_without_sprintforge_start_fails_clearly_and_stop_is_a_no_op(self):
        done = self.run_script("start.sh")
        self.assertEqual(done.returncode, 2)
        self.assertIn("SprintForge is not installed for this account", done.stderr)
        self.assertEqual(self.run_script("stop.sh").returncode, 0)

    def test_stop_runs_sprintforge_stop_and_propagates_failure(self):
        self.install_fake()
        done = self.run_script("stop.sh")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.calls(), ["stop"])
        self.assertIn("SprintForge is stopped.", done.stdout)
        self.assertIn("GPU now", self.read_log())
        failed = self.run_script("stop.sh", FAKE_RC="1")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("FAILED: sprintforge stop exited 1", failed.stderr)

    def test_install_copies_the_three_files_and_keeps_a_changed_one(self):
        target = os.path.join(self.tmp, "fresh-project")
        os.makedirs(target)
        with open(os.path.join(target, "README.md"), "w") as fh:
            fh.write("a team's own notes\n")
        with open(os.path.join(target, "other.txt"), "w") as fh:
            fh.write("kept\n")
        done = subprocess.run([SH, sh_path(os.path.join(PROJECT, "install.sh")), sh_path(target)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in ("start.sh", "stop.sh", "README.md"):
            with open(os.path.join(PROJECT, name), "rb") as a, open(os.path.join(target, name), "rb") as b:
                self.assertEqual(a.read(), b.read(), name)
        backups = [n for n in os.listdir(target) if n.startswith("README.md.bak-")]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(target, "other.txt")) as fh:
            self.assertEqual(fh.read(), "kept\n")
        if os.name == "posix":
            self.assertTrue(os.access(os.path.join(target, "start.sh"), os.X_OK))
        again = subprocess.run([SH, sh_path(os.path.join(PROJECT, "install.sh")), sh_path(target)],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(again.returncode, 0)
        self.assertEqual(len([n for n in os.listdir(target) if ".bak-" in n]), 1, "identical files make no backup")


class ProjectFileTests(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(PROJECT, name), "rb") as fh:
            return fh.read()

    def test_scripts_are_posix_sh_with_lf_endings(self):
        for name in ("start.sh", "stop.sh", "install.sh"):
            data = self.read(name)
            self.assertTrue(data.startswith(b"#!/bin/sh\n"), name)
            self.assertNotIn(b"\r\n", data, name)
            self.assertIn(b"set -eu\n", data, name)
            for bashism in (b"[[", b"pipefail", b"source ", b"function "):
                self.assertNotIn(bashism, data, (name, bashism))
            self.assertNotIn("\u2014".encode("utf-8"), data, name)
            code = b"\n".join(line for line in data.split(b"\n") if not line.lstrip().startswith(b"#"))
            self.assertNotIn(b"sudo", code, name)

    def test_readme_tells_a_grader_everything(self):
        text = self.read("README.md").decode("utf-8")
        for needed in ("cd ~/project", "./start.sh", "./stop.sh", "https://192.0.2.254:8600/?mode=live#/student",
                       "certificate warning", "allow the microphone", "prof-ticket", "/prof/ticket",
                       "Keep this login open",
                       "Sample oral exam: systems analysis and design"):
            self.assertIn(needed, text)
        self.assertNotIn("\u2014", text)
        self.assertNotIn("token=", text.replace("token=...", ""))

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_shellcheck_clean(self):
        done = subprocess.run(["shellcheck", "-s", "sh"] + [os.path.join(PROJECT, n) for n in
                                                            ("start.sh", "stop.sh", "install.sh")],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
