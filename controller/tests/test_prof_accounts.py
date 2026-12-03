"""Professor accounts (controller/prof_accounts.py, docs/professor-accounts.md; added 2026-11-10).

    py -3.12 controller/tests/test_prof_accounts.py

Hashing and constant-time checks, case-insensitive usernames, the Duke / Dog test account seeded only once into an
empty table, password changes and disables that move the password version, the lockout and its growth, the
in-memory throttle the edge uses, a database that cannot be opened (sign-in refused), and the sprintforge
prof-* commands (never printing a password or a hash). Every database is a throwaway file; nothing touches
runtime/ or the network. All names and passwords are invented.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase  # noqa: E402

import db  # noqa: E402
import prof_accounts as pa  # noqa: E402
import sfctl  # noqa: E402

GOOD = "correct horse example"          # invented
OTHER = "another example pass"


class AccountTestCase(SFTestCase):
    def setUp(self) -> None:
        super().setUp()
        pa.forget_ensured()
        self.db = self.tmp / "data" / "sprintforge.db"

    def tearDown(self) -> None:
        pa.forget_ensured()
        super().tearDown()


class PasswordTests(unittest.TestCase):
    def test_hash_holds_its_parameters_and_a_random_salt(self):
        one, two = pa.hash_password(GOOD), pa.hash_password(GOOD)
        self.assertNotEqual(one, two)                                  # a new 16-byte salt each time
        scheme, n, r, p, salt, key = one.split("$")
        self.assertEqual((scheme, int(n), int(r), int(p)), ("scrypt", 2 ** 14, 8, 1))
        import base64
        self.assertGreaterEqual(len(base64.b64decode(salt)), 16)
        self.assertEqual(len(base64.b64decode(key)), 32)
        self.assertNotIn(GOOD, one)

    def test_check_is_right_and_refuses_malformed_text(self):
        stored = pa.hash_password(GOOD)
        self.assertTrue(pa.check_password(GOOD, stored))
        self.assertFalse(pa.check_password(GOOD + "x", stored))
        self.assertFalse(pa.check_password("", stored))
        for bad in ("", "plain", "scrypt$1$8$1$AA==$AA==", "md5$16384$8$1$AA==$AA==", stored.replace("$", "$$", 1),
                    "scrypt$16384$8$1$not base64$AA=="):
            self.assertFalse(pa.check_password(GOOD, bad), bad)

    def test_compare_is_constant_time(self):
        stored = pa.hash_password(GOOD)
        with mock.patch.object(pa.hmac, "compare_digest", wraps=pa.hmac.compare_digest) as compare:
            pa.check_password(GOOD, stored)
        compare.assert_called_once()


class StoreTests(AccountTestCase):
    def test_new_database_gets_the_duke_test_account(self):
        accounts = pa.list_accounts(self.db)
        self.assertEqual([(a.username, a.display_name, a.is_test, a.enabled) for a in accounts],
                         [("Duke", "Professor Duke (test account)", True, True)])
        self.assertEqual(pa.authenticate("Duke", "Dog", self.db).status, "ok")
        self.assertEqual(pa.legacy_owner_id(self.db), accounts[0].id)
        self.assertEqual(db.version(db.connect(self.db)), len(db.migrations()))

    def test_usernames_ignore_case(self):
        ada = pa.add("Ada.Sample", GOOD, "Ada Sample", self.db)
        self.assertEqual(pa.find("ada.sample", self.db), ada)
        self.assertEqual(pa.find("ADA.SAMPLE", self.db).id, ada.id)
        with self.assertRaises(ValueError):
            pa.add("ADA.sample", OTHER, None, self.db)
        self.assertEqual(pa.authenticate("aDa.SaMpLe", GOOD, self.db).status, "ok")
        self.assertEqual(pa.authenticate("duke", "Dog", self.db).status, "ok")
        with self.assertRaises(sqlite3.IntegrityError):     # the index holds even for a hand-written insert
            with contextlib.closing(db.connect(self.db)) as conn, conn:
                conn.execute("INSERT INTO ProfessorAccount_T (Username, DisplayName, PasswordHash, CreatedAt) "
                             "VALUES ('DUKE', 'x', 'x', 'now')")

    def test_validation(self):
        for name in ("", " ", "a b", "-lead", "x" * 33, "semi;colon", "ümlaut", 5):
            with self.assertRaises(ValueError, msg=repr(name)):
                pa.add(name, GOOD, None, self.db)
        with self.assertRaises(ValueError):
            pa.add("short", "1234567", None, self.db)                 # under 8 characters
        with self.assertRaises(ValueError):
            pa.add("newline", "line one\nline two", None, self.db)
        with self.assertRaises(ValueError):
            pa.add("longname", GOOD, "x" * 81, self.db)
        self.assertEqual(pa.add("plain", GOOD, None, self.db).display_name, "plain")

    def test_seeded_only_when_empty_and_never_again(self):
        duke = pa.find("Duke", self.db)
        pa.disable("Duke", self.db)
        pa.forget_ensured()
        pa.ensure(self.db)
        again = pa.list_accounts(self.db)
        self.assertEqual(len(again), 1)
        self.assertFalse(again[0].enabled)                             # a disabled Duke stays disabled
        pa.enable("Duke", self.db)
        pa.set_password("Duke", OTHER, self.db)
        pa.forget_ensured()
        self.assertEqual(pa.authenticate("Duke", "Dog", self.db).status, "failed")   # a changed Duke is not reset
        with contextlib.closing(db.connect(self.db)) as conn, conn:   # even an emptied table gets no new Duke
            conn.execute("DELETE FROM ProfessorAccount_T")
        pa.forget_ensured()
        self.assertEqual(pa.list_accounts(self.db), [])
        self.assertEqual(pa.legacy_owner_id(self.db), duke.id)         # the old records keep their owner id

    def test_passwd_and_disable_move_the_version(self):
        ada = pa.add("ada", GOOD, "Ada Sample", self.db)
        self.assertEqual(ada.password_version, 1)
        changed = pa.set_password("ada", OTHER, self.db)
        self.assertEqual(changed.password_version, 2)
        self.assertEqual(pa.authenticate("ada", GOOD, self.db).status, "failed")
        self.assertEqual(pa.authenticate("ada", OTHER, self.db).status, "ok")
        off = pa.disable("ada", self.db)
        self.assertEqual((off.password_version, off.enabled), (3, False))
        self.assertEqual(pa.authenticate("ada", OTHER, self.db).status, "failed")
        on = pa.enable("ada", self.db)
        self.assertEqual((on.password_version, on.enabled), (3, True))
        self.assertEqual(pa.authenticate("ada", OTHER, self.db).status, "ok")
        with self.assertRaises(LookupError):
            pa.disable("nobody", self.db)

    def test_unknown_and_disabled_usernames_cost_the_same_scrypt_work(self):
        pa.add("ada", GOOD, None, self.db)
        pa.disable("ada", self.db)
        for name, password in (("nobody", GOOD), ("ada", GOOD), ("bad name!", GOOD), ("Duke", "wrong")):
            with mock.patch.object(pa, "check_password", wraps=pa.check_password) as check:
                self.assertEqual(pa.authenticate(name, password, self.db).status, "failed", name)
            self.assertEqual(check.call_count, 1, name)

    def test_only_a_failed_sign_in_for_an_account_that_is_off_is_marked_disabled(self):
        # the edge reads this mark to leave such a failure out of its own per username memory (edge.password_login)
        pa.add("ada", GOOD, None, self.db)
        self.assertFalse(pa.authenticate("ada", "wrong password", self.db).disabled)
        self.assertFalse(pa.authenticate("ada", GOOD, self.db).disabled)
        self.assertFalse(pa.authenticate("nobody-here", GOOD, self.db).disabled)
        self.assertFalse(pa.authenticate("bad name!", GOOD, self.db).disabled)
        pa.disable("ada", self.db)
        for password in (GOOD, "wrong password"):
            result = pa.authenticate("ada", password, self.db)
            self.assertEqual((result.status, result.disabled, result.account), ("failed", True, None))
        pa.enable("ada", self.db)
        result = pa.authenticate("ada", GOOD, self.db)
        self.assertEqual((result.status, result.disabled), ("ok", False))
        self.assertNotIn("disabled", result.account.public())

    def test_unknown_username_does_the_same_database_work_as_a_wrong_password(self):
        # the answer time must not say whether a username exists: both paths make the same transactions
        pa.add("ada", GOOD, None, self.db)
        pa.disable("ada", self.db)
        shapes = {}
        for name in ("nobody-here", "Duke", "ada"):
            with mock.patch.object(pa, "_run", wraps=pa._run) as run:
                self.assertEqual(pa.authenticate(name, "wrong password", self.db).status, "failed", name)
            shapes[name] = [call.kwargs.get("write", call.args[2] if len(call.args) > 2 else False)
                            for call in run.call_args_list]
        self.assertEqual(shapes["nobody-here"], [False, True])
        self.assertEqual(shapes["Duke"], [False, True])
        self.assertEqual(shapes["ada"], [False, True])                  # disabled: the same as well
        with contextlib.closing(db.connect(self.db)) as conn:          # the unknown name changed one row (a commit)
            self.assertIsNotNone(conn.execute("SELECT MetaValue FROM ProfessorAccountMeta_T WHERE MetaKey = ?",
                                              (pa.META_UNKNOWN,)).fetchone())
        self.assertEqual(pa.authenticate("Duke", "Dog", self.db).status, "ok")   # nothing else changed

    def test_lockout_grows_and_a_success_clears_it(self):
        now = 1_800_000_000.0
        for attempt in range(pa.LOCK_AFTER):
            self.assertEqual(pa.authenticate("Duke", "wrong", self.db, now=now + attempt).status, "failed")
        locked = pa.authenticate("Duke", "Dog", self.db, now=now + 5)  # even the right password waits
        self.assertEqual(locked.status, "locked")
        self.assertAlmostEqual(locked.retry_after, 30 - 1, delta=1)
        later = now + 40
        for attempt in range(pa.LOCK_AFTER):
            pa.authenticate("Duke", "wrong", self.db, now=later + attempt)
        second = pa.authenticate("Duke", "Dog", self.db, now=later + 5)
        self.assertEqual(second.status, "locked")
        self.assertGreater(second.retry_after, 50)                      # 60 s the second time
        self.assertEqual(pa.authenticate("Duke", "Dog", self.db, now=later + 70).status, "ok")
        for attempt in range(pa.LOCK_AFTER - 1):                        # cleared: a fresh count of five
            pa.authenticate("Duke", "wrong", self.db, now=later + 80 + attempt)
        self.assertEqual(pa.authenticate("Duke", "Dog", self.db, now=later + 90).status, "ok")
        self.assertEqual([pa.lockout_seconds(n) for n in range(7)], [30, 60, 120, 240, 480, 900, 900])

    def test_a_database_that_cannot_open_fails_closed(self):
        folder = self.tmp / "a-folder-not-a-file"
        folder.mkdir()
        with self.assertRaises(pa.Unavailable):
            pa.authenticate("Duke", "Dog", folder)
        with self.assertRaises(pa.Unavailable):
            pa.list_accounts(folder)
        with self.assertRaises(pa.Unavailable):
            pa.get(1, folder)

    def test_default_path_follows_sf_data_dir(self):
        self.set_env(SF_DATA_DIR=str(self.tmp / "box-data"))
        self.assertEqual(pa.default_path(), (self.tmp / "box-data").resolve() / "sprintforge.db")


class ThrottleTests(unittest.TestCase):
    def test_locks_after_five_then_longer(self):
        clock = [100.0]
        throttle = pa.Throttle(clock=lambda: clock[0])
        for _ in range(4):
            self.assertEqual(throttle.fail("u:duke"), 0.0)
        self.assertEqual(throttle.fail("u:duke"), 30.0)
        self.assertAlmostEqual(throttle.check("u:duke"), 30.0)
        self.assertEqual(throttle.check("u:someone-else"), 0.0)
        clock[0] += 31
        self.assertEqual(throttle.check("u:duke"), 0.0)
        for _ in range(4):
            throttle.fail("u:duke")
        self.assertEqual(throttle.fail("u:duke"), 60.0)
        throttle.clear("u:duke")
        self.assertEqual(throttle.check("u:duke"), 0.0)

    def test_bounded_memory(self):
        throttle = pa.Throttle(max_keys=10)
        for n in range(50):
            throttle.fail(f"u:{n}")
        self.assertLessEqual(len(throttle._state), 10)


class CommandTests(AccountTestCase):
    env = {"SF_PROFILE": "box"}

    def setUp(self) -> None:
        super().setUp()
        self.set_env(SF_DATA_DIR=str(self.tmp / "data"))
        self.db = pa.default_path()

    def run_cmd(self, command: str, stdin: str = "", **values) -> tuple[int, str]:
        args = argparse.Namespace(command=command, **values)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            code = sfctl.cmd_prof_account(args)
        return code, out.getvalue() + err.getvalue()

    def test_add_passwd_disable_enable_list(self):
        code, text = self.run_cmd("prof-add", GOOD + "\n", username="ada", name="Ada Sample", password_stdin=True)
        self.assertEqual(code, 0, text)
        self.assertNotIn(GOOD, text)
        self.assertEqual(pa.authenticate("ADA", GOOD, self.db).status, "ok")
        code, text = self.run_cmd("prof-add", GOOD + "\n", username="ADA", name=None, password_stdin=True)
        self.assertEqual(code, 1)
        self.assertIn("already exists", text)
        code, text = self.run_cmd("prof-passwd", OTHER + "\r\n", username="ada", password_stdin=True)
        self.assertEqual((code, pa.find("ada", self.db).password_version), (0, 2), text)
        self.assertEqual(pa.authenticate("ada", OTHER, self.db).status, "ok")
        self.assertEqual(self.run_cmd("prof-disable", username="Duke")[0], 0)
        self.assertFalse(pa.find("duke", self.db).enabled)
        code, text = self.run_cmd("prof-list")
        self.assertEqual(code, 0)
        self.assertIn("Ada Sample", text)
        self.assertIn("disabled since", text)
        self.assertNotIn("scrypt", text)
        self.assertNotIn("Test professor account Duke is ON", text)
        code, text = self.run_cmd("prof-enable", username="duke")
        self.assertEqual(code, 0)
        self.assertIn("Test professor account Duke is ON. Turn it off before real student data: "
                      "sprintforge prof-disable Duke", text)
        self.assertEqual(self.run_cmd("prof-disable", username="nobody")[0], 1)

    def test_getpass_twice_must_match(self):
        with mock.patch("getpass.getpass", side_effect=[GOOD, OTHER]):
            code, text = self.run_cmd("prof-add", username="bea", name=None, password_stdin=False)
        self.assertEqual(code, 1)
        self.assertIn("different", text)
        self.assertIsNone(pa.find("bea", self.db))
        with mock.patch("getpass.getpass", side_effect=[GOOD, GOOD]):
            self.assertEqual(self.run_cmd("prof-add", username="bea", name=None, password_stdin=False)[0], 0)

    def test_ctrl_d_or_ctrl_c_at_the_prompt_cancels_cleanly(self):
        for command, interrupt in (("prof-add", EOFError), ("prof-add", KeyboardInterrupt),
                                   ("prof-passwd", EOFError), ("prof-passwd", KeyboardInterrupt)):
            name = "cal" if command == "prof-add" else "Duke"
            with mock.patch("getpass.getpass", side_effect=[GOOD, interrupt()]):
                code, text = self.run_cmd(command, username=name, name=None, password_stdin=False)
            self.assertEqual(code, 1, command)
            self.assertIn(f"FAIL: {command}: cancelled, nothing was changed", text)
            self.assertNotIn("Traceback", text)
        self.assertIsNone(pa.find("cal", self.db))
        self.assertEqual(pa.find("Duke", self.db).password_version, 1)

    def test_list_says_when_the_test_password_was_changed(self):
        code, text = self.run_cmd("prof-list")
        self.assertIn("TEST ACCOUNT, public password", text)
        self.run_cmd("prof-passwd", OTHER + "\n", username="Duke", password_stdin=True)
        code, text = self.run_cmd("prof-list")
        self.assertEqual(code, 0)
        self.assertIn("TEST ACCOUNT, password changed", text)
        self.assertNotIn("public password", text)
        self.assertIn("Test professor account Duke is ON", text)       # still a test account until prof-disable

    def test_status_line_only_on_box_like_profiles(self):
        self.assertEqual(sfctl.test_account_lines(create=False), [])             # no database yet: status reads only
        self.assertFalse(self.db.exists())
        self.assertEqual(sfctl.test_account_lines(create=True),
                         ["Test professor account Duke is ON. Turn it off before real student data: "
                          "sprintforge prof-disable Duke"])
        pa.disable("Duke", self.db)
        self.assertEqual(sfctl.test_account_lines(create=False), [])
        pa.enable("Duke", self.db)
        os.environ["SF_PROFILE"] = "laptop"
        self.assertEqual(sfctl.test_account_lines(create=True), [])

    def test_commands_are_wired_into_the_cli(self):
        for name in ("prof-add", "prof-passwd", "prof-disable", "prof-enable", "prof-list"):
            with mock.patch.object(sfctl, "box_only", return_value=None), \
                    mock.patch.object(sfctl, "setup_env"), \
                    mock.patch.object(sfctl, "cmd_prof_account", return_value=0) as handler, \
                    mock.patch.object(sfctl, "supervisor_found", return_value=None):
                argv = [name] if name == "prof-list" else [name, "someone"]
                self.assertEqual(sfctl.main(argv), 0, name)
            self.assertEqual(handler.call_args[0][0].command, name)


class ShippedDefaultTests(AccountTestCase):
    """What SF_SEED_TEST_ACCOUNT=0 does: the public test account Duke exists and is OFF. The shipped default
    (owner's decision, 2026-11-11) is ON; these cases set the variable to 0. SFTestCase restores the environment."""

    def setUp(self) -> None:
        super().setUp()
        os.environ[pa.SEED_ENABLED_ENV] = "0"

    def meta(self, key: str) -> str | None:
        conn = db.connect(self.db)
        try:
            row = conn.execute("SELECT MetaValue FROM ProfessorAccountMeta_T WHERE MetaKey = ?", (key,)).fetchone()
            return None if row is None else row[0]
        finally:
            conn.close()

    def seed_the_old_way(self) -> pa.Account:
        """A database as an earlier release left it: Duke enabled with the public password."""
        os.environ[pa.SEED_ENABLED_ENV] = "1"
        duke = pa.find("Duke", self.db)
        self.assertTrue(duke.enabled)
        self.assertIsNone(self.meta(pa.META_TEST_OFF))
        os.environ[pa.SEED_ENABLED_ENV] = "0"
        pa.forget_ensured()
        return duke

    def test_a_fresh_database_has_duke_and_duke_is_off(self):
        accounts = pa.list_accounts(self.db)
        self.assertEqual([(a.username, a.is_test, a.enabled) for a in accounts], [("Duke", True, False)])
        self.assertEqual(pa.legacy_owner_id(self.db), accounts[0].id)          # the old records keep an owner
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, self.db).status, "failed")
        self.assertIsNotNone(self.meta(pa.META_TEST_OFF))

    def test_a_real_account_added_first_leaves_duke_off(self):
        pa.add("ada.sample", GOOD, "Ada Sample", self.db)                      # the first use of a new database
        self.assertEqual([(a.username, a.enabled) for a in pa.list_accounts(self.db)],
                         [("ada.sample", True), ("Duke", False)])
        self.assertEqual(pa.authenticate("ada.sample", GOOD, self.db).status, "ok")
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, self.db).status, "failed")

    def test_one_command_turns_duke_on_and_it_stays_on(self):
        self.assertFalse(pa.find("Duke", self.db).enabled)
        pa.enable("Duke", self.db)
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, self.db).status, "ok")
        for _ in range(2):                                                     # a restart, a later install
            pa.forget_ensured()
            pa.ensure(self.db)
            self.assertTrue(pa.find("Duke", self.db).enabled)
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, self.db).status, "ok")

    def test_a_database_from_an_earlier_release_is_switched_off_once(self):
        before = self.seed_the_old_way()
        pa.ensure(self.db)
        after = pa.find("Duke", self.db)
        self.assertFalse(after.enabled)
        self.assertEqual(after.password_version, before.password_version + 1)   # its cookies end at once
        self.assertIsNotNone(self.meta(pa.META_TEST_OFF))
        self.assertEqual(pa.legacy_owner_id(self.db), before.id)
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, self.db).status, "failed")
        pa.enable("Duke", self.db)                                             # the operator's choice now stands
        pa.forget_ensured()
        pa.ensure(self.db)
        self.assertTrue(pa.find("Duke", self.db).enabled)
        self.assertEqual(pa.find("Duke", self.db).password_version, before.password_version + 1)

    def test_a_test_account_with_a_changed_password_is_left_alone(self):
        before = self.seed_the_old_way()
        os.environ[pa.SEED_ENABLED_ENV] = "1"
        pa.set_password("Duke", OTHER, self.db)
        os.environ[pa.SEED_ENABLED_ENV] = "0"
        pa.forget_ensured()
        pa.ensure(self.db)
        after = pa.find("Duke", self.db)
        self.assertTrue(after.enabled)
        self.assertEqual(after.password_version, before.password_version + 1)   # only the password change
        self.assertEqual(pa.authenticate("Duke", OTHER, self.db).status, "ok")
        self.assertIsNotNone(self.meta(pa.META_TEST_OFF))                       # decided once, never again

    def test_with_the_variable_set_neither_change_applies(self):
        os.environ[pa.SEED_ENABLED_ENV] = "1"
        duke = pa.find("Duke", self.db)
        self.assertTrue(duke.enabled)
        pa.forget_ensured()
        pa.ensure(self.db)
        self.assertEqual(pa.find("Duke", self.db), duke)
        self.assertIsNone(self.meta(pa.META_TEST_OFF))
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, self.db).status, "ok")
        for other in ("1", "true", "yes", ""):                                 # on unless exactly "0"
            os.environ[pa.SEED_ENABLED_ENV] = other
            self.assertTrue(pa._seed_enabled(), other)
        os.environ[pa.SEED_ENABLED_ENV] = "0"
        self.assertFalse(pa._seed_enabled())
        del os.environ[pa.SEED_ENABLED_ENV]
        self.assertTrue(pa._seed_enabled())                                    # nothing set: Duke stays on


class ShippedDefaultStartLineTests(AccountTestCase):
    """What sprintforge start, status and prof-list say about the test account with the shipped default."""
    env = {"SF_PROFILE": "box"}

    def setUp(self) -> None:
        super().setUp()
        os.environ[pa.SEED_ENABLED_ENV] = "0"
        self.set_env(SF_DATA_DIR=str(self.tmp / "data"))

    def test_start_says_duke_is_off_and_how_to_turn_it_on(self):
        off = "Test account Duke is off. For a demo run: sprintforge prof-enable Duke"
        self.assertEqual(sfctl.test_account_lines(create=True), [off])           # sprintforge start
        self.assertEqual(sfctl.test_account_lines(create=False), [])             # status and prof-list: no ON line
        pa.enable("Duke", pa.default_path())
        on = ["Test professor account Duke is ON. Turn it off before real student data: sprintforge prof-disable Duke"]
        self.assertEqual(sfctl.test_account_lines(create=True), on)
        self.assertEqual(sfctl.test_account_lines(create=False), on)
        pa.disable("Duke", pa.default_path())
        self.assertEqual(sfctl.test_account_lines(create=True), [off])
        for line in (off, *on):
            self.assertNotIn(pa.TEST_PASSWORD, line)

    def test_the_demo_day_commands(self):
        """docs/professor-accounts.md, Demo day: prof-list, prof-enable Duke, prof-disable Duke, status."""
        def run(command: str, **values) -> str:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(sfctl.cmd_prof_account(argparse.Namespace(command=command, **values)), 0)
            return out.getvalue() + err.getvalue()
        listed = run("prof-list")
        self.assertIn("Duke", listed)
        self.assertIn("disabled since", listed)
        self.assertIn("TEST ACCOUNT", listed)
        self.assertNotIn("is ON", listed)
        enabled = run("prof-enable", username="Duke")
        self.assertIn("enabled Duke", enabled)
        self.assertIn("Test professor account Duke is ON", enabled)
        self.assertEqual(pa.authenticate("Duke", pa.TEST_PASSWORD, pa.default_path()).status, "ok")
        self.assertIn("disabled Duke", run("prof-disable", username="Duke"))
        self.assertEqual(sfctl.test_account_lines(create=False), [])
        for text in (listed, enabled):
            self.assertNotIn(pa.TEST_PASSWORD, text)


if __name__ == "__main__":
    unittest.main()
