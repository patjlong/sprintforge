"""Checks for controller/prof_ticket.py and sfctl prof-ticket (launcher card, 2026-11-09).

python controller/tests/test_prof_ticket.py   (unittest, stdlib only)

A ticket is single use, expires after 60 s, is bound to the launch token, is never stored in clear, and the
outstanding set is capped. sfctl prof-ticket prints the ticket alone on stdout, and refuses (exit 3, message on
stderr) when SprintForge has not started.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prof_ticket  # noqa: E402

TOKEN = "per-launch-token-for-tests-0123456789abcdef"


class TicketTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.token_file = Path(self.tmp.name) / "sprintforge" / "prof-token"
        self.token_file.parent.mkdir()
        self.token_file.write_text(TOKEN + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_single_use(self) -> None:
        ticket = prof_ticket.mint(self.token_file, now=1000.0)
        self.assertRegex(ticket, prof_ticket.TICKET_RE)
        self.assertTrue(prof_ticket.redeem(self.token_file, ticket, now=1001.0))
        self.assertFalse(prof_ticket.redeem(self.token_file, ticket, now=1001.0))
        self.assertEqual(list(prof_ticket.ticket_dir(self.token_file).iterdir()), [])

    def test_expires_after_ttl_and_is_burned_anyway(self) -> None:
        ticket = prof_ticket.mint(self.token_file, now=1000.0)
        self.assertFalse(prof_ticket.redeem(self.token_file, ticket, now=1000.0 + prof_ticket.TICKET_TTL_S + 0.01))
        self.assertFalse(prof_ticket.redeem(self.token_file, ticket, now=1001.0))

    def test_bound_to_this_launch(self) -> None:
        ticket = prof_ticket.mint(self.token_file, now=1000.0)
        self.token_file.write_text("a-new-launch-token-0000000000000000000\n", encoding="utf-8")
        self.assertFalse(prof_ticket.redeem(self.token_file, ticket, now=1001.0))

    def test_clear_removes_every_waiting_ticket(self) -> None:
        """review 2026-11-09: a new launch (sprintforge start from stopped, or prof-revoke) clears the waiting tickets."""
        tickets = [prof_ticket.mint(self.token_file, now=1000.0) for _ in range(3)]
        self.assertEqual(prof_ticket.clear(self.token_file), 3)
        self.assertEqual(list(prof_ticket.ticket_dir(self.token_file).iterdir()), [])
        for ticket in tickets:
            self.assertFalse(prof_ticket.redeem(self.token_file, ticket, now=1001.0))
        self.assertEqual(prof_ticket.clear(self.token_file.parent / "nowhere" / "prof-token"), 0)

    def test_not_started_refuses_to_mint(self) -> None:
        self.token_file.unlink()
        with self.assertRaises(prof_ticket.NotStarted):
            prof_ticket.mint(self.token_file)
        self.token_file.write_text("  \n", encoding="utf-8")
        with self.assertRaises(prof_ticket.NotStarted):
            prof_ticket.mint(self.token_file)

    def test_ticket_and_token_never_stored(self) -> None:
        ticket = prof_ticket.mint(self.token_file, now=1000.0)
        for path in prof_ticket.ticket_dir(self.token_file).iterdir():
            self.assertNotIn(ticket, path.name)
            body = path.read_text(encoding="ascii")
            self.assertNotIn(ticket, body)
            self.assertNotIn(TOKEN, body)

    def test_garbage_and_forged_tickets_refused(self) -> None:
        prof_ticket.mint(self.token_file, now=1000.0)
        for given in ("", "x", TOKEN, "A" * 43, "../../prof-token" + "A" * 27, None, "A" * 42 + "!"):
            self.assertFalse(prof_ticket.redeem(self.token_file, given, now=1001.0), given)   # type: ignore[arg-type]

    def test_outstanding_tickets_are_capped(self) -> None:
        tickets = [prof_ticket.mint(self.token_file, now=1000.0 + i) for i in range(prof_ticket.MAX_OUTSTANDING + 3)]
        self.assertEqual(len(list(prof_ticket.ticket_dir(self.token_file).iterdir())), prof_ticket.MAX_OUTSTANDING)
        now = 1000.0 + len(tickets)
        self.assertFalse(prof_ticket.redeem(self.token_file, tickets[0], now=now))       # the oldest was dropped
        self.assertTrue(prof_ticket.redeem(self.token_file, tickets[-1], now=now))

    def test_racing_redeems_only_one_wins(self) -> None:
        ticket = prof_ticket.mint(self.token_file)
        results: list[bool] = []
        barrier = threading.Barrier(8)

        def go() -> None:
            barrier.wait()
            results.append(prof_ticket.redeem(self.token_file, ticket))
        threads = [threading.Thread(target=go) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results.count(True), 1)

    @unittest.skipUnless(os.name == "nt", "Windows concurrent rename semantics")
    def test_one_redeem_at_a_time_can_rename_the_ticket_on_windows(self) -> None:
        ticket = prof_ticket.mint(self.token_file)
        entered_rename = threading.Event()
        finish_rename = threading.Event()
        rename = os.rename

        def pause_rename(source, target) -> None:
            self.assertFalse(entered_rename.is_set(), "a second contender reached the rename")
            entered_rename.set()
            self.assertTrue(finish_rename.wait(timeout=5))
            rename(source, target)

        with mock.patch.object(os, "rename", side_effect=pause_rename), ThreadPoolExecutor(max_workers=1) as executor:
            winner = executor.submit(prof_ticket.redeem, self.token_file, ticket)
            try:
                self.assertTrue(entered_rename.wait(timeout=5))
                self.assertFalse(prof_ticket.redeem(self.token_file, ticket))
            finally:
                finish_rename.set()
            self.assertTrue(winner.result(timeout=5))

        self.assertFalse(prof_ticket.redeem(self.token_file, ticket))
        self.assertEqual(list(prof_ticket.ticket_dir(self.token_file).iterdir()), [])

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_private_modes(self) -> None:
        prof_ticket.mint(self.token_file)
        folder = prof_ticket.ticket_dir(self.token_file)
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        for path in folder.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class SfctlTicketTests(unittest.TestCase):
    def setUp(self) -> None:
        import sfctl
        self.sfctl = sfctl
        self.tmp = tempfile.TemporaryDirectory()
        self.token_file = Path(self.tmp.name) / "prof-token"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_command(self, command: str = "prof-ticket", pin: bool = False) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        env = {"SF_PROF_TOKEN_FILE": str(self.token_file), "SF_TLS_DIR": str(Path(self.tmp.name) / "tls"),
               "SF_HOME": str(Path(self.tmp.name) / "home")}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if command == "prof-revoke":
                code = self.sfctl.cmd_prof_revoke(None)
            else:
                code = self.sfctl.cmd_prof_ticket(mock.Mock(pin=pin) if pin else None)
        return code, out.getvalue(), err.getvalue()

    def test_pin_prints_the_served_leaf_first(self) -> None:
        """review 2026-11-09: the launcher compares this with the certificate the server presents."""
        import hashlib
        import ssl
        import tls_ca
        tls_dir = Path(self.tmp.name) / "tls"
        tls_ca.ensure_ca(tls_dir, ["localhost"], ["127.0.0.1"], create=True)
        tls_ca.issue_leaf(tls_dir, ["localhost"], ["127.0.0.1"])
        expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert((tls_dir / "leaf.crt").read_text(encoding="ascii"))).hexdigest()
        self.token_file.write_text(TOKEN, encoding="utf-8")
        code, out, err = self.run_command(pin=True)
        self.assertEqual((code, err), (0, ""))
        first, ticket = out.splitlines()
        self.assertEqual(first, "leaf-sha256 " + expected)
        self.assertRegex(ticket, prof_ticket.TICKET_RE)
        self.assertNotIn(TOKEN, out)

    def test_pin_without_a_leaf_mints_nothing(self) -> None:
        self.token_file.write_text(TOKEN, encoding="utf-8")
        code, out, err = self.run_command(pin=True)
        self.assertEqual((code, out), (4, ""))
        self.assertIn("sprintforge fix", err)
        self.assertFalse(prof_ticket.ticket_dir(self.token_file).exists())

    def test_revoke_rotates_the_token_and_clears_tickets(self) -> None:
        self.token_file.write_text(TOKEN, encoding="utf-8")
        ticket = prof_ticket.mint(self.token_file)
        code, out, _ = self.run_command("prof-revoke")
        self.assertEqual(code, 0, out)
        new = self.token_file.read_text(encoding="ascii").strip()
        self.assertNotEqual(new, TOKEN)
        self.assertEqual(len(new), 43)
        self.assertNotIn(new, out)
        self.assertEqual(list(prof_ticket.ticket_dir(self.token_file).iterdir()), [])
        self.assertFalse(prof_ticket.redeem(self.token_file, ticket))
        self.token_file.unlink()
        code, out, _ = self.run_command("prof-revoke")
        self.assertEqual(code, 0)
        self.assertIn("no professor sign-in", out)
        self.assertFalse(self.token_file.exists())

    def test_prints_only_the_ticket(self) -> None:
        self.token_file.write_text(TOKEN, encoding="utf-8")
        code, out, err = self.run_command()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        ticket = out.strip()
        self.assertRegex(ticket, prof_ticket.TICKET_RE)
        self.assertEqual(out, ticket + "\n")
        self.assertNotIn(TOKEN, out)
        self.assertTrue(prof_ticket.redeem(self.token_file, ticket))

    def test_not_started(self) -> None:
        code, out, err = self.run_command()
        self.assertEqual((code, out), (3, ""))
        self.assertIn("start.sh", err)

    def test_parser_knows_the_command(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as done:
                self.sfctl.main(["prof-ticket", "--help"])
        self.assertEqual(done.exception.code, 0)
        self.assertIn("prof-ticket", out.getvalue())
        self.assertIn("--pin", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as done:
                self.sfctl.main(["prof-revoke", "--help"])
        self.assertEqual(done.exception.code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
