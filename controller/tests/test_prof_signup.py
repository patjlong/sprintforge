"""Create account on the chooser page: POST /prof/signup on the edge (2026-11-11, docs/professor-accounts.md).

    py -3.12 controller/tests/test_prof_signup.py      (unittest; needs aiohttp, like test_edge.py)

The real edge in front of the real gateway handler (sfstack.StackCase). Checked: a sign-up makes an account with
the rules and the scrypt hashing of sprintforge prof-add and signs the browser in; the plain-word refusals (bad
name, two different passwords, a short one, a taken name); the anti-forgery header; the operator switch
(SF_WEB_SIGNUP=0) and the status field the page reads; the caps per address per hour and on all accounts, with a
truthful message; that a new account never becomes the owner of the legacy or shared records, also in a table
somebody emptied by hand; that it sees and changes nothing of another account; and that the operator's
prof-list marks it and prof-disable ends it. Invented names and passwords only.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edge  # noqa: E402
import ownership  # noqa: E402
import prof_accounts  # noqa: E402
import sfctl  # noqa: E402
from sfstack import JSON, PASSWORD, StackCase  # noqa: E402
from test_edge import POST  # noqa: E402


class SignUpTests(StackCase):
    async def test_sign_up_makes_an_account_and_signs_the_browser_in(self) -> None:
        r = await self.signup("ada.sample")
        self.assertEqual(r.status, 201, await r.text())
        body = await r.json()
        self.assertEqual(body, {"ok": True, "created": True, "redirect": "/?mode=live#/professor", "operator": False,
                                "account": {"username": "ada.sample", "display_name": "ada.sample", "is_test": False}})
        set_cookie = r.headers["Set-Cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, set_cookie)
        self.assertNotIn(PASSWORD, set_cookie + await r.text())
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        account = prof_accounts.find("ADA.SAMPLE", self.db)
        self.assertRegex(r.cookies["sf_prof"].value, rf"^v2\.{account.id}\.1\.\d+\.[0-9a-f]{{32}}\.[0-9a-f]{{64}}$")
        self.assertEqual((account.is_test, account.enabled, account.instructor_id), (False, True, None))
        with closing(sqlite3.connect(self.db)) as conn:                  # stored the way prof-add stores it
            stored = conn.execute("SELECT PasswordHash FROM ProfessorAccount_T WHERE AccountID = ?", (account.id,)).fetchone()[0]
        self.assertTrue(stored.startswith(f"scrypt${prof_accounts.SCRYPT_N}$"))
        self.assertNotIn(PASSWORD, stored)
        cookie = {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}
        status = await (await self.client.get("/__sf/prof/status", headers=cookie)).json()
        self.assertEqual(status, {"signed_in": True, "reason": None, "operator": False, "account": body["account"], "signup": True})
        # the same name and password then open the ordinary sign-in form
        login = await self.client.post("/prof/login", json={"username": "ada.sample", "password": PASSWORD}, headers=JSON)
        self.assertEqual(login.status, 200)

    async def test_refusals_say_why_in_plain_words_and_make_no_account(self) -> None:
        before = len(prof_accounts.list_accounts(self.db))
        for username, password, again, want in (
                ("two words", PASSWORD, None, "A username is 1 to 32 letters, digits, dots, dashes or underscores, "
                                              "starting with a letter or digit."),
                ("", PASSWORD, None, "A username is 1 to 32 letters"),
                ("bea", PASSWORD, PASSWORD + "x", "The two passwords are different. Type the same password twice."),
                ("bea", "short", "short", "A password is 8 to 256 characters."),
                ("bea", "x" * 257, "x" * 257, "A password is 8 to 256 characters."),
                ("bea", "line\nbreak pass", "line\nbreak pass", "A password cannot hold control characters or line breaks.")):
            r = await self.signup(username, password, again)
            body = await r.json()
            self.assertEqual(r.status, 400, body)
            self.assertIn(want, body["error"])
            self.assertNotIn("Set-Cookie", r.headers)
            self.assertNotIn("Traceback", body["error"])
        # the rules are prof-add's own: the same functions refuse the same input
        with self.assertRaises(ValueError):
            prof_accounts.add("two words", PASSWORD, None, self.db)
        with self.assertRaises(ValueError):
            prof_accounts.add("bea", "short", None, self.db)
        self.assertEqual(len(prof_accounts.list_accounts(self.db)), before)

    async def test_request_shape_refusals(self) -> None:
        self.assertEqual((await self.signup("cal", headers={"Content-Type": "application/json"})).status, 403)   # no X-SprintForge
        self.assertEqual((await self.signup("cal", headers={**JSON, "X-SprintForge": "launcher"})).status, 403)
        form = await self.client.post("/prof/signup", data="username=cal&password=x",
                                      headers={**POST, "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(form.status, 415)
        big = await self.client.post("/prof/signup", data=b'{"username":"cal","password":"' + b"x" * 5000 + b'"}', headers=JSON)
        self.assertEqual(big.status, 413)
        for raw in (b"not json", b"[1]", b'{"username":"cal","password":"' + PASSWORD.encode() + b'"}',
                    b'{"username":1,"password":"x","password_again":"x"}'):
            r = await self.client.post("/prof/signup", data=raw, headers=JSON)
            self.assertEqual((r.status, (await r.json())["error"]), (400, "Enter a username, and type the password twice."), raw)
        self.assertEqual((await self.client.get("/prof/signup")).status, 405)
        self.assertIsNone(prof_accounts.find("cal", self.db))

    async def test_a_taken_name_is_said_only_here(self) -> None:
        await self.new_account("dee")
        for name in ("dee", "DEE", "Duke"):                              # any case, and the test account's name
            r = await self.signup(name)
            self.assertEqual((r.status, await r.json()), (409, {"ok": False, "error": "That name is taken. Choose another username.",
                                                                "taken": True}), name)
            self.assertNotIn("Set-Cookie", r.headers)
        # the sign-in form still answers a taken and a free name the same way
        answers = set()
        for name in ("dee", "nobody-here"):
            r = await self.client.post("/prof/login", json={"username": name, "password": "wrong password"}, headers=JSON)
            answers.add((r.status, (await r.json())["error"]))
        self.assertEqual(answers, {(401, "Wrong username or password.")})

    async def test_the_operator_switch_turns_it_off_and_the_status_says_so(self) -> None:
        on = await (await self.client.get("/__sf/prof/status")).json()
        self.assertEqual(on, {"signed_in": False, "reason": "missing", "account": None, "operator": False, "signup": True})
        self.config.signup = False                                       # what SF_WEB_SIGNUP=0 gives the running edge
        off = await (await self.client.get("/__sf/prof/status")).json()
        self.assertEqual(off, {"signed_in": False, "reason": "missing", "account": None, "operator": False})
        r = await self.signup("eve")
        self.assertEqual((r.status, (await r.json())["error"]), (403, edge.SIGNUP_OFF))
        self.assertIsNone(prof_accounts.find("eve", self.db))
        # the environment file: on by default, off with 0; a limit that is not a number keeps its default
        with mock.patch.dict(os.environ, {"SF_HOME": str(self.tmp / "home")}):
            for value, want in ((None, True), ("1", True), ("0", False), (" 0 ", False)):
                os.environ.pop("SF_WEB_SIGNUP", None)
                if value is not None:
                    os.environ["SF_WEB_SIGNUP"] = value
                self.assertIs(edge.config_from_env().signup, want, value)
            os.environ.update(SF_WEB_SIGNUP_PER_HOUR="2", SF_WEB_SIGNUP_MAX_ACCOUNTS="none")
            made = edge.config_from_env()
            self.assertEqual((made.signup_per_hour, made.signup_max_accounts), (2, edge.SIGNUP_MAX_ACCOUNTS))

    async def test_one_address_creates_a_few_accounts_an_hour(self) -> None:
        self.config.signup_per_hour = 2
        await self.new_account("fay1")
        self.assertEqual((await self.signup("fay1")).status, 409)        # a refused try takes no creation slot
        await self.new_account("fay2")
        r = await self.signup("fay3")
        body = await r.json()
        self.assertEqual(r.status, 429, body)
        self.assertEqual(body["error"], "This computer's network address already created 2 accounts in the last hour. "
                                        "Try again in 60 minutes, or ask the SprintForge team for an account.")
        self.assertTrue(3500 <= int(r.headers["Retry-After"]) <= 3600)
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertIsNone(prof_accounts.find("fay3", self.db))
        for seen in self.config._signup_made.values():                   # an hour later the address may again
            seen[0] -= edge.SIGNUP_WINDOW_S
        self.assertEqual((await self.signup("fay3")).status, 201)

    async def test_one_address_cannot_keep_asking_which_names_exist(self) -> None:
        await self.new_account("gia")
        for _ in range(edge.SIGNUP_TRIES_PER_HOUR - 1):
            self.assertEqual((await self.signup("gia")).status, 409)
        r = await self.signup("gia")
        self.assertEqual(r.status, 429)
        self.assertIn("Too many tries to create an account from this computer's network address. Try again in 60 minutes",
                      (await r.json())["error"])

    async def test_the_server_holds_a_limited_number_of_accounts(self) -> None:
        self.config.signup_max_accounts = 3                              # Duke is one of them
        await self.new_account("hal1")
        await self.new_account("hal2")
        for name in ("hal3", "hal1"):                                    # full is said before "taken": no name is confirmed
            r = await self.signup(name)
            body = await r.json()
            self.assertEqual((r.status, body.get("full")), (403, True), body)
            self.assertEqual(body["error"], "This server already has 3 professor accounts, the most it allows, so no new one "
                                            "can be created here. Ask the SprintForge team for an account.")
            self.assertNotIn("Set-Cookie", r.headers)
        self.assertEqual(len(prof_accounts.list_accounts(self.db)), 3)
        self.assertEqual(len(self.config._signup_made["127.0.0.1"]), 2)  # the refused ones took no creation slot

    async def test_a_new_account_owns_nothing_and_never_the_legacy_records(self) -> None:
        cookie = await self.new_account("ivy")
        ivy = prof_accounts.find("ivy", self.db)
        self.assertNotEqual(ivy.id, prof_accounts.legacy_owner_id(self.db))
        self.assertFalse(ownership.principal(f"account:{ivy.id}", True, lambda: prof_accounts.legacy_owner_id(self.db)).legacy)
        # an empty space of its own: the sample course, its bank and its exam are Duke's (the legacy owner)
        self.assertEqual((await self.get("/gw/catalog/courses", cookie))[1]["courses"], [])
        self.assertEqual((await self.get("/gw/interview/banks", cookie))[1]["banks"], [])
        self.assertEqual((await self.get("/gw/interview/sessions", cookie))[1]["sessions"], [])
        self.assertEqual((await self.get("/gw/interview/bank?id=cis-999--oral", cookie))[0], 404)
        self.assertEqual((await self.get("/gw/catalog/roster?course=cis-999", cookie))[0], 404)
        status, refused = await self.post("/gw/catalog/exam", cookie, {"course_id": "cis-999", "title": "Mine now"})
        self.assertEqual((status, refused["error"]), (400, "That course does not exist."))       # the answer for a missing course
        self.assertEqual(len(self.fake.catalog.course("cis-999")["exams"]), 1)
        self.assertEqual((await self.upload("/gw/catalog/roster/upload?course=cis-999&name=x.csv", cookie,
                                            b"first_name,last_name,jac_number\nInvented,Person,000000001\n", "text/csv"))[0], 404)
        operator = await self.operator()
        self.assertEqual([c["id"] for c in (await self.get("/gw/catalog/courses", operator))[1]["courses"]], ["cis-999"])
        # what it makes is its own, and another new account does not see it
        course, exam = await self.course_and_exam(cookie)
        self.assertEqual(self.fake.catalog.course(course)["owner"], ivy.id)
        other = await self.new_account("jon")
        self.assertEqual((await self.get("/gw/catalog/courses", other))[1]["courses"], [])
        self.assertEqual((await self.get(f"/gw/catalog/roster?course={course}", other))[0], 404)
        bank_id = self.fake.catalog.find_exam(course, exam)[1]["bank_id"]
        before = self.fake.interview.bank(bank_id)
        self.assertEqual((await self.get(f"/gw/interview/bank?id={bank_id}", other))[0], 404)
        self.assertIn((await self.post("/gw/interview/bank", other, {"id": bank_id, "questions": [{"text": "Planted?"}]}))[0], (400, 404))
        self.assertEqual(self.fake.interview.bank(bank_id), before)
        self.assertEqual([c["id"] for c in (await self.get("/gw/catalog/courses", cookie))[1]["courses"]], [course])

    async def test_an_emptied_table_does_not_hand_the_legacy_records_to_the_next_sign_up(self) -> None:
        prof_accounts.ensure(self.db)
        legacy = prof_accounts.legacy_owner_id(self.db)
        with closing(sqlite3.connect(self.db)) as conn:                  # somebody removed every account by hand
            conn.execute("DELETE FROM ProfessorAccount_T")
            conn.commit()
        cookie = await self.new_account("kim")
        kim = prof_accounts.find("kim", self.db)
        self.assertGreater(kim.id, legacy)                               # a plain INSERT would have reused id 1
        self.assertEqual((await self.get("/gw/catalog/courses", cookie))[1]["courses"], [])
        with closing(sqlite3.connect(self.db)) as conn:                  # and a removed web account's id is not reused
            conn.execute("DELETE FROM ProfessorAccount_T")
            conn.commit()
        await self.new_account("lee")
        self.assertGreater(prof_accounts.find("lee", self.db).id, kim.id)

    async def test_the_operator_lists_and_disables_a_web_account(self) -> None:
        cookie = await self.new_account("moe")
        prof_accounts.add("nan", PASSWORD, "Nan Sample", self.db)       # made with prof-add
        self.assertEqual(prof_accounts.web_created_ids(self.db), {prof_accounts.find("moe", self.db).id})

        def run(command: str, **fields) -> tuple[int, str]:
            out = io.StringIO()
            with mock.patch.object(prof_accounts, "default_path", return_value=self.db), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = sfctl.cmd_prof_account(argparse.Namespace(command=command, **fields))
            return code, out.getvalue()

        code, text = run("prof-list")
        self.assertEqual(code, 0, text)
        lines = {line.split()[0]: line for line in text.splitlines() if line.strip()}
        self.assertIn("created on the web page", lines["moe"])
        self.assertNotIn("created on the web page", lines["nan"])
        self.assertNotIn("created on the web page", lines["Duke"])
        self.assertNotIn("scrypt", text)
        self.assertEqual((await self.get("/gw/catalog/courses", cookie))[0], 200)
        self.assertEqual(run("prof-disable", username="moe")[0], 0)
        self.assertEqual((await self.get("/gw/catalog/courses", cookie))[0], 403)   # its sign-in ended at once
        login = await self.client.post("/prof/login", json={"username": "moe", "password": PASSWORD}, headers=JSON)
        self.assertEqual(login.status, 401)

    async def test_the_access_log_has_no_name_and_no_password(self) -> None:
        with self.assertLogs("sf.edge", level="INFO") as logs:
            await self.new_account("olive.sample")
            await self.signup("olive.sample")
        text = "\n".join(logs.output)
        self.assertIn("POST /prof/signup 201", text)
        self.assertIn("POST /prof/signup 409", text)
        self.assertNotIn("olive", text)
        self.assertNotIn(PASSWORD, text)


if __name__ == "__main__":
    unittest.main()
