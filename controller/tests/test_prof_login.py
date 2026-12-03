"""The edge's professor account sign-in (controller/edge.py, docs/professor-accounts.md; added 2026-11-10).

    py -3.12 controller/tests/test_prof_login.py      (unittest; needs aiohttp, like test_edge.py)

POST /prof/login with JSON and the X-SprintForge header, the generic failure for a wrong password and an unknown
username (with the same scrypt work), the body cap, the throttle (429 with Retry-After, per username and per
address), the identity-bound v2 cookie (HttpOnly, Secure, SameSite=Strict) that ends with a relaunch, a password
change, a disable and a sign out, the old ticket cookie kept as the operator, X-SF-Professor set by the edge
only (a client's own value is dropped), a database that cannot be opened (fail closed), and an access log
without usernames or passwords. The gateway is a stub on a random local port. Invented names only.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

# These cases sign in as the public test account Duke. A release creates Duke disabled (prof_accounts.py), so the
# suite asks for the old default; controller/tests/test_prof_accounts.py covers the shipped default.
os.environ.setdefault("SF_SEED_TEST_ACCOUNT", "1")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import edge  # noqa: E402
import prof_accounts  # noqa: E402
import prof_ticket  # noqa: E402
from test_edge import POST, TOKEN, stub_app  # noqa: E402

JSON = {**POST, "Content-Type": "application/json"}
ADA_PASSWORD = "ada example password"      # invented


class ProfessorLoginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        dist = root / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<!doctype html><title>SprintForge</title>", encoding="utf-8")
        self.token_file = root / "prof-token"
        self.token_file.write_text(TOKEN + "\n", encoding="utf-8")
        self.db = root / "data" / "sprintforge.db"
        prof_accounts.forget_ensured()
        self.gateway_seen: list = []
        self.servers = [TestServer(stub_app("backend", []), host="127.0.0.1"),
                        TestServer(stub_app("gateway", self.gateway_seen), host="127.0.0.1"),
                        TestServer(stub_app("ollama", []), host="127.0.0.1")]
        for server in self.servers:
            await server.start_server()
        backend, gateway, ollama = (str(s.make_url("")).rstrip("/") for s in self.servers)
        self.config = edge.EdgeConfig(dist=dist, backend_url=backend, gateway_url=gateway, ollama_url=ollama,
                                      token_file=self.token_file, accounts_db=self.db, account_cache_s=0)
        self.client = TestClient(TestServer(edge.create_app(self.config), host="127.0.0.1"))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self.client.close()
        for server in self.servers:
            await server.close()
        loop = asyncio.get_running_loop()
        if sys.version_info >= (3, 12):
            await loop.shutdown_default_executor(timeout=5.0)
        else:
            await loop.shutdown_default_executor()
        prof_accounts.forget_ensured()
        self.tmp.cleanup()

    async def login(self, username: str = "Duke", password: str = "Dog", headers: dict | None = None):
        return await self.client.post("/prof/login", json={"username": username, "password": password},
                                      headers=JSON if headers is None else headers)

    async def cookie(self, username: str = "Duke", password: str = "Dog") -> dict:
        r = await self.login(username, password)
        self.assertEqual(r.status, 200, await r.text())
        return {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}

    async def status(self, cookie: dict | None = None) -> dict:
        return await (await self.client.get("/__sf/prof/status", headers=cookie or {})).json()

    # ---------------------------------------------------------------- sign in
    async def test_login_sets_an_account_cookie(self) -> None:
        r = await self.login("duke", "Dog")                               # usernames ignore case
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertEqual(body, {"ok": True, "redirect": "/?mode=live#/professor", "operator": False,
                                "account": {"username": "Duke", "display_name": "Professor Duke (test account)",
                                            "is_test": True}})
        set_cookie = r.headers["Set-Cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, set_cookie)
        value = r.cookies["sf_prof"].value
        self.assertRegex(value, r"^v2\.1\.1\.\d+\.[0-9a-f]{32}\.[0-9a-f]{64}$")   # ... issued, session id, MAC
        self.assertNotIn(TOKEN, set_cookie)
        self.assertNotIn("Dog", set_cookie)
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        cookie = {"Cookie": f"sf_prof={value}"}
        self.assertEqual(await self.status(cookie), {"signed_in": True, "reason": None, "operator": False,
                                                     "account": body["account"]})
        self.assertEqual((await self.client.get("/gw/interview/sessions", headers=cookie)).status, 200)
        self.assertEqual(self.gateway_seen[-1]["professor"], "account:1")
        self.assertIsNone(self.gateway_seen[-1]["cookie"])                # the cookie never reaches upstream

    async def test_wrong_and_unknown_get_the_same_answer_after_the_same_work(self) -> None:
        answers = []
        for username, password in (("Duke", "wrong"), ("nobody-here", "Dog"), ("bad name!", "x"), ("Duke", "")):
            with mock.patch.object(prof_accounts, "check_password", wraps=prof_accounts.check_password) as check:
                r = await self.login(username, password)
            answers.append((r.status, await r.json()))
            self.assertEqual(check.call_count, 1, username)               # scrypt ran for the unknown name too
            self.assertNotIn("Set-Cookie", r.headers)
        self.assertEqual({str(a) for a in answers}, {str((401, {"ok": False, "error": "Wrong username or password."}))})
        self.assertEqual(self.gateway_seen, [])

    async def test_request_shape_refusals(self) -> None:
        self.assertEqual((await self.login(headers={"Content-Type": "application/json"})).status, 403)   # no X-SprintForge
        self.assertEqual((await self.login(headers={**JSON, "X-SprintForge": "launcher"})).status, 403)
        big = await self.client.post("/prof/login", data=b'{"username":"Duke","password":"' + b"x" * 5000 + b'"}',
                                     headers=JSON)
        self.assertEqual(big.status, 413)
        form = await self.client.post("/prof/login", data="username=Duke&password=Dog",
                                      headers={**POST, "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(form.status, 415)
        for raw in (b"not json", b"[1,2]", b'{"username":"Duke"}', b'{"username":1,"password":"Dog"}'):
            r = await self.client.post("/prof/login", data=raw, headers=JSON)
            self.assertEqual(r.status, 400, raw)
        self.assertEqual((await self.client.get("/prof/login")).status, 405)
        self.assertEqual((await self.client.post("/prof/logout")).status, 403)    # logout needs the header too

    async def test_throttle_per_username_then_429_with_retry_after(self) -> None:
        for _ in range(prof_accounts.LOCK_AFTER):
            self.assertEqual((await self.login("Duke", "wrong")).status, 401)
        r = await self.login("Duke", "Dog")                               # even the right password waits now
        self.assertEqual(r.status, 429)
        wait = int(r.headers["Retry-After"])
        self.assertTrue(25 <= wait <= 30, wait)
        self.assertEqual((await r.json())["retry_after"], wait)
        self.assertNotIn("Set-Cookie", r.headers)
        # an unknown username is throttled the same way, so a 429 says nothing about who exists
        for _ in range(prof_accounts.LOCK_AFTER):
            self.assertEqual((await self.login("nobody-here", "wrong")).status, 401)
        self.assertEqual((await self.login("nobody-here", "wrong")).status, 429)
        # a success clears the username's count (Ada is a second account)
        prof_accounts.add("ada", ADA_PASSWORD, "Ada Sample", self.db)
        for _ in range(prof_accounts.LOCK_AFTER - 1):
            await self.login("ada", "wrong")
        self.assertEqual((await self.login("ada", ADA_PASSWORD)).status, 200)
        for _ in range(prof_accounts.LOCK_AFTER - 1):
            self.assertEqual((await self.login("ada", "wrong")).status, 401)
        self.assertEqual((await self.login("ada", ADA_PASSWORD)).status, 200)

    async def test_tries_while_an_account_is_off_do_not_outlast_prof_enable(self) -> None:
        # The release ships Duke turned off. Someone types Duke / Dog five times, as it worked the day before.
        prof_accounts.disable("Duke", self.db)
        for _ in range(prof_accounts.LOCK_AFTER):
            r = await self.login("Duke", "Dog")
            self.assertEqual((r.status, await r.json()), (401, {"ok": False, "error": "Wrong username or password."}))
        r = await self.login("Duke", "Dog")                               # throttled like any other username
        self.assertEqual(r.status, 429)
        self.assertTrue(25 <= int(r.headers["Retry-After"]) <= 30, r.headers["Retry-After"])
        # the operator runs sprintforge prof-enable Duke: the very next sign-in works, with no wait
        prof_accounts.enable("Duke", self.db)
        r = await self.login("Duke", "Dog")
        self.assertEqual(r.status, 200, await r.text())
        # an account that is ON keeps the edge's own username lock: clearing the table's lockout does not lift it
        prof_accounts.add("ada", ADA_PASSWORD, "Ada Sample", self.db)
        for _ in range(prof_accounts.LOCK_AFTER):
            self.assertEqual((await self.login("ada", "wrong")).status, 401)
        prof_accounts.enable("ada", self.db)
        self.assertEqual((await self.login("ada", ADA_PASSWORD)).status, 429)
        # and the address still counts every failure, also the ones for an account that is off
        self.assertEqual(self.config._ip_throttle._state["127.0.0.1"][0], 2 * prof_accounts.LOCK_AFTER)

    async def test_throttle_per_address(self) -> None:
        for n in range(edge.IP_LOCK_AFTER):
            self.assertEqual((await self.login(f"guess-{n}", "wrong")).status, 401)
        r = await self.login("Duke", "Dog")
        self.assertEqual(r.status, 429)
        self.assertIn("Retry-After", r.headers)

    async def test_idle_request_bodies_do_not_block_sign_in(self) -> None:
        # clients that send the headers and then no body hold no hashing slot; they time out with 408 by themselves
        port = self.client.server.port
        idle = []
        with mock.patch.object(edge, "LOGIN_READ_S", 0.5):
            for _ in range(edge.LOGIN_CONCURRENT + 2):
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(b"POST /prof/login HTTP/1.1\r\nHost: 127.0.0.1\r\nX-SprintForge: 1\r\n"
                             b"Content-Type: application/json\r\nContent-Length: 100\r\n\r\n")
                await writer.drain()
                idle.append((reader, writer))
            await asyncio.sleep(0.1)
            r = await self.login("Duke", "Dog")
            self.assertEqual(r.status, 200, await r.text())
            self.assertEqual(self.config._logins, 0)
            for reader, writer in idle:
                status_line = await asyncio.wait_for(reader.readline(), 5)
                self.assertIn(b" 408 ", status_line)
                writer.close()
        # a timed-out body is not a failure: Duke is not throttled by it
        self.assertEqual(self.config._user_throttle.check("u:duke"), 0.0)

    async def test_the_hashing_slot_is_taken_only_after_the_body(self) -> None:
        self.config._logins = edge.LOGIN_CONCURRENT                       # every slot busy hashing
        big = await self.client.post("/prof/login", data=b'{"username":"Duke","password":"' + b"x" * 5000 + b'"}',
                                     headers=JSON)
        self.assertEqual(big.status, 413)                                 # the body was read and refused first
        r = await self.login("Duke", "Dog")
        self.assertEqual(r.status, 429)
        self.assertEqual((await r.json())["error"], edge.LOGIN_BUSY)
        self.assertEqual(r.headers["Retry-After"], "2")
        self.config._logins = 0
        self.assertEqual((await self.login("Duke", "Dog")).status, 200)

    async def test_scrypt_runs_off_the_event_loop(self) -> None:
        loop_thread = []

        def spy(*args, **kwargs):
            import threading
            loop_thread.append(threading.current_thread() is threading.main_thread())
            return prof_accounts.AuthResult("failed")
        with mock.patch.object(prof_accounts, "authenticate", side_effect=spy):
            await self.login("Duke", "wrong")
        self.assertEqual(loop_thread, [False])

    # ---------------------------------------------------------------- the cookie's life
    async def test_cookie_dies_after_passwd_disable_and_relaunch(self) -> None:
        route = "/gw/interview/sessions"
        cookie = await self.cookie()
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 200)
        prof_accounts.set_password("Duke", "a new example password", self.db)
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)
        self.assertEqual((await self.status(cookie))["reason"], "stale")
        cookie = await self.cookie("Duke", "a new example password")
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 200)
        prof_accounts.disable("Duke", self.db)
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)
        self.assertEqual((await self.login("Duke", "a new example password")).status, 401)   # disabled: generic
        prof_accounts.enable("Duke", self.db)
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)        # the old one stays dead
        cookie = await self.cookie("Duke", "a new example password")
        self.token_file.write_text("a-new-launch-token-0000000000000000000\n", encoding="utf-8")   # relaunch
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)
        self.assertEqual(await self.status(cookie), {"signed_in": False, "reason": "stale", "account": None,
                                                     "operator": False})

    async def test_forged_expired_and_signed_out_cookies(self) -> None:
        route = "/gw/interview/sessions"
        now = int(time.time())
        genuine = edge.cookie_v2(TOKEN, 1, 1, now)
        for value in (edge.cookie_v2("some-other-token-0000000000000000000000", 1, 1, now),     # wrong key
                      genuine[:-1] + ("1" if genuine.endswith("0") else "0"),                    # one hex digit off
                      edge.cookie_v2(TOKEN, 1, 1, now - edge.COOKIE_V2_MAX_AGE_S - 10),          # older than 12 h
                      edge.cookie_v2(TOKEN, 1, 2, now),                                          # a later version
                      edge.cookie_v2(TOKEN, 99, 1, now),                                         # no such account
                      "v2.1.1.x.y"):
            self.assertEqual((await self.client.get(route, headers={"Cookie": f"sf_prof={value}"})).status, 403, value)
        self.assertEqual(self.gateway_seen, [])
        cookie = await self.cookie()
        r = await self.client.post("/prof/logout", headers=POST | cookie)
        self.assertEqual(r.status, 200)
        self.assertIn("Max-Age=0", r.headers["Set-Cookie"])
        self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)   # a copied cookie is dead too
        self.assertFalse((await self.status(cookie))["signed_in"])

    async def test_each_sign_in_has_its_own_session_and_signs_out_alone(self) -> None:
        """Codex auth review 2026-11-10, finding 5: two sign-ins for one account in the same second got the same
        cookie, so signing one out ended both, and signing in again in that second handed back the dead cookie."""
        route = "/gw/interview/sessions"
        clock = mock.Mock(wraps=time)
        clock.time = lambda: 1794300000.0                                  # every sign-in below is in the same second
        with mock.patch.object(edge, "time", clock):
            first, second = await self.cookie(), await self.cookie()
            self.assertNotEqual(first, second)
            self.assertEqual((await self.client.post("/prof/logout", headers=POST | first)).status, 200)
            self.assertEqual((await self.client.get(route, headers=first)).status, 403)
            self.assertEqual((await self.client.get(route, headers=second)).status, 200)   # the other browser stays in
            again = await self.cookie()                                    # signing in again really signs in
            self.assertNotIn(again, (first, second))
            self.assertEqual((await self.client.get(route, headers=again)).status, 200)
            self.assertEqual((await self.status(again))["signed_in"], True)
            self.assertEqual((await self.client.get(route, headers=first)).status, 403)    # and the first stays out

    async def test_a_signed_out_cookie_does_not_come_back_after_an_edge_restart(self) -> None:
        """Codex auth review 2026-11-10, finding 4: the signed-out list lives in memory and the edge restarts without
        a new token, so a copied cookie went 200, 403 after Sign out, then 200 again after the restart."""
        route = "/gw/interview/sessions"
        signed_out, still_in = await self.cookie(), await self.cookie()
        self.assertEqual((await self.client.get(route, headers=signed_out)).status, 200)
        self.assertEqual((await self.client.post("/prof/logout", headers=POST | signed_out)).status, 200)
        self.assertEqual((await self.client.get(route, headers=signed_out)).status, 403)
        seen = len(self.gateway_seen)
        self.config._revoked.clear()                                       # what an edge restart does: the list is gone,
        self.config._revoked_floor.clear()
        with mock.patch.object(edge, "EPOCH", "0" * 32, create=True):      # the process is new, the token is the same
            for cookie in (signed_out, still_in):                          # every earlier account sign-in has ended
                self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)
                self.assertEqual(await self.status(cookie), {"signed_in": False, "reason": "stale", "account": None,
                                                             "operator": False})
            self.assertEqual(len(self.gateway_seen), seen)
            fresh = await self.cookie()                                    # signing in again works at once
            self.assertEqual((await self.client.get(route, headers=fresh)).status, 200)
            operator = {"Cookie": f"sf_prof={edge.cookie_value(TOKEN)}"}  # the operator's ends with the token, as before
            self.assertEqual((await self.client.get(route, headers=operator)).status, 200)
        self.assertEqual((await self.client.get(route, headers=fresh)).status, 403)   # and it too belongs to its process

    async def test_forged_logouts_cannot_flush_real_sign_outs(self) -> None:
        route = "/gw/interview/sessions"
        cookie = await self.cookie()
        self.assertEqual((await self.client.post("/prof/logout", headers=POST | cookie)).status, 200)
        self.assertEqual(len(self.config._revoked), 1)
        now = int(time.time())
        with mock.patch.object(edge, "REVOKED_MAX", 3):
            for n, value in enumerate(("v2.1.1.1." + "ab" * 32,                                   # a made-up MAC
                                       edge.cookie_v2("some-other-token-0000000000000000000000", 1, 1, now),
                                       edge.cookie_v2(TOKEN, 1, 1, now - edge.COOKIE_V2_MAX_AGE_S - 10),   # expired
                                       f"v2.1.1.{now}.{'0' * 64}") * 3):
                r = await self.client.post("/prof/logout", headers={**POST, "Cookie": f"sf_prof={value}"})
                self.assertEqual(r.status, 200)
                self.assertIn("Max-Age=0", r.headers["Set-Cookie"])           # the browser's cookie is cleared anyway
            self.assertEqual(len(self.config._revoked), 1)                    # none of them was remembered
            self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)   # still signed out

    async def test_a_full_sign_out_list_refuses_the_oldest_rather_than_forgetting(self) -> None:
        route = "/gw/interview/sessions"
        now = int(time.time())
        with mock.patch.object(edge, "REVOKED_MAX", 3):
            # dead entries (past 12 h) go first, with no other effect
            for n in range(3):
                self.config._revoked[f"{n:064x}"] = (1, now - edge.COOKIE_V2_MAX_AGE_S - 100)
            first = {"Cookie": f"sf_prof={edge.cookie_v2(TOKEN, 1, 1, now - 30)}"}
            await self.client.post("/prof/logout", headers=POST | first)
            self.assertEqual(len(self.config._revoked), 1)
            self.assertEqual(self.config._revoked_floor, {})
            later = [{"Cookie": f"sf_prof={edge.cookie_v2(TOKEN, 1, 1, now - 20 + n)}"} for n in range(3)]
            for cookie in later:
                await self.client.post("/prof/logout", headers=POST | cookie)
            self.assertLessEqual(len(self.config._revoked), 3)
            self.assertEqual(self.config._revoked_floor, {1: now - 30})     # the oldest one left the list ...
            for cookie in [first, *later]:                                   # ... but every one stays signed out
                self.assertEqual((await self.client.get(route, headers=cookie)).status, 403)
            fresh = await self.cookie()                                      # a new sign-in is not affected
            self.assertEqual((await self.client.get(route, headers=fresh)).status, 200)

    async def test_an_account_that_fills_the_sign_out_list_signs_out_only_itself(self) -> None:
        """Every sign-in has its own session id, so one account (the public Duke test account) can fill the sign-out
        list by signing in and out in a loop. A full list used to refuse every account's older cookies: Duke could
        sign out every other professor. Now it costs only the account with the most entries in the list."""
        route = "/gw/interview/sessions"
        prof_accounts.add("ada", ADA_PASSWORD, "Ada Sample", self.db)
        ada_id = int((await self.cookie("ada", ADA_PASSWORD))["Cookie"].split(".")[1])
        self.assertNotEqual(ada_id, 1)                                       # Duke is account 1

        def cookie(account: int, age: int) -> dict:
            return {"Cookie": f"sf_prof={edge.cookie_v2(TOKEN, account, 1, int(time.time()) - age)}"}
        ada_in, ada_out, duke_in = cookie(ada_id, 120), cookie(ada_id, 90), cookie(1, 60)   # all older than the loop below
        self.assertEqual((await self.client.post("/prof/logout", headers=POST | ada_out)).status, 200)
        for held in (ada_in, duke_in):
            self.assertEqual((await self.client.get(route, headers=held)).status, 200)
        with mock.patch.object(edge, "REVOKED_MAX", 5):
            flood = [cookie(1, 50 - n) for n in range(12)]                   # Duke signs in and out, over and over
            for one in flood:
                self.assertEqual((await self.client.post("/prof/logout", headers=POST | one)).status, 200)
            self.assertLessEqual(len(self.config._revoked), 5)
            self.assertEqual((await self.client.get(route, headers=ada_in)).status, 200)    # Ada is still signed in ...
            self.assertEqual((await self.client.get(route, headers=ada_out)).status, 403)   # ... her sign-out is kept ...
            self.assertNotIn(ada_id, self.config._revoked_floor)
            for one in [*flood, duke_in]:                                    # ... and only Duke's older sign-ins ended
                self.assertEqual((await self.client.get(route, headers=one)).status, 403)
            # Ada signing out of another browser while the list is full is paid for by Duke's entries, not hers
            ada_other = cookie(ada_id, 100)
            self.assertEqual((await self.client.post("/prof/logout", headers=POST | ada_other)).status, 200)
            self.assertLessEqual(len(self.config._revoked), 5)
            self.assertEqual((await self.client.get(route, headers=ada_other)).status, 403)
            self.assertEqual((await self.client.get(route, headers=ada_out)).status, 403)
            self.assertEqual((await self.client.get(route, headers=ada_in)).status, 200)
            self.assertEqual((await self.client.get(route, headers=await self.cookie())).status, 200)   # Duke can sign in again

    async def test_ticket_cookie_is_the_operator(self) -> None:
        ticket = prof_ticket.mint(self.token_file)
        r = await self.client.post("/prof/ticket", data=f"ticket={ticket}", allow_redirects=False,
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status, 303)
        cookie = {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}
        self.assertEqual(await self.status(cookie), {"signed_in": True, "reason": None, "account": None, "operator": True})
        self.assertEqual((await self.client.get("/gw/interview/sessions", headers=cookie)).status, 200)
        self.assertEqual(self.gateway_seen[-1]["professor"], "operator")
        # the old cookie format (HMAC of the token) is the operator too, and still dies at a relaunch
        old = {"Cookie": f"sf_prof={edge.cookie_value(TOKEN)}"}
        self.assertEqual((await self.client.get("/gw/catalog/courses", headers=old)).status, 200)
        self.assertEqual(self.gateway_seen[-1]["professor"], "operator")
        self.token_file.write_text("a-new-launch-token-0000000000000000000\n", encoding="utf-8")
        self.assertEqual((await self.client.get("/gw/catalog/courses", headers=old)).status, 403)

    async def test_client_professor_header_is_dropped_and_replaced(self) -> None:
        forged = {"X-SF-Professor": "operator"}
        cookie = await self.cookie()
        await self.client.get("/gw/interview/sessions", headers={**cookie, **forged})
        self.assertEqual(self.gateway_seen[-1]["professor"], "account:1")
        await self.client.get("/gw/health", headers=forged)                        # a student route
        self.assertEqual(self.gateway_seen[-1]["professor"], "none")
        await self.client.post("/gw/interview/answer", json={"x": 1}, headers={**POST, **forged})
        self.assertEqual(self.gateway_seen[-1]["professor"], "none")
        r = await self.client.get("/gw/interview/sessions", headers=forged)        # no cookie: nothing forwarded
        self.assertEqual(r.status, 401)
        self.assertEqual(len(self.gateway_seen), 3)

    async def test_a_database_that_cannot_be_read_keeps_the_page_and_says_why(self) -> None:
        """A signed-in professor whose account cannot be read right now is not told "your sign-in ended": the
        refusal carries no signin flag (the page keeps Professor View and any unsaved edit) and says what is wrong.
        A cookie that really is no longer valid still carries the flag."""
        cookie = await self.cookie()
        folder = Path(self.tmp.name) / "not-a-database"
        folder.mkdir()
        self.config.accounts_db = folder
        self.config._accounts.clear()
        prof_accounts.forget_ensured()
        r = await self.client.get("/gw/interview/sessions", headers=cookie)
        body = await r.json()
        self.assertEqual(r.status, 403)
        self.assertNotIn("signin", body)
        self.assertEqual(body["error"], prof_accounts.UNAVAILABLE)
        r = await self.client.get("/gw/interview/sessions", headers={"Cookie": "sf_prof=forged"})
        self.assertEqual((r.status, (await r.json()).get("signin")), (403, True))

    async def test_kiosk_listener_cookie_is_not_secure(self) -> None:
        self.config.kiosk_port = self.client.server.port
        r = await self.login()
        self.assertEqual(r.status, 200)
        self.assertNotIn("Secure", r.headers["Set-Cookie"])
        self.assertIn("HttpOnly", r.headers["Set-Cookie"])

    # ---------------------------------------------------------------- fail closed
    async def test_database_that_cannot_open_refuses_sign_in(self) -> None:
        cookie = await self.cookie()
        folder = Path(self.tmp.name) / "not-a-database"
        folder.mkdir()
        self.config.accounts_db = folder
        prof_accounts.forget_ensured()
        r = await self.login()
        self.assertEqual(r.status, 503)
        self.assertIn("unavailable", (await r.json())["error"])
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertEqual((await self.client.get("/gw/interview/sessions", headers=cookie)).status, 403)
        self.assertEqual((await self.status(cookie))["reason"], "unavailable")
        self.config.accounts_db = None                                             # no database configured at all
        self.assertEqual((await self.login()).status, 503)
        ticket = prof_ticket.mint(self.token_file)                                 # the team can still get in
        r = await self.client.post("/prof/ticket", data=f"ticket={ticket}", allow_redirects=False,
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status, 303)

    async def test_not_started_refuses_sign_in(self) -> None:
        self.token_file.unlink()
        r = await self.login()
        self.assertEqual(r.status, 503)
        self.assertNotIn("Set-Cookie", r.headers)

    async def test_access_log_has_no_username_or_password(self) -> None:
        with self.assertLogs("sf.edge", level="INFO") as logs:
            await self.login("Duke", "Dog")
            await self.login("secret-username-xyz", "secret-password-xyz")
            await self.client.post("/prof/logout", headers=POST)
        text = "\n".join(logs.output)
        for hidden in ("Duke", "Dog", "secret-username-xyz", "secret-password-xyz", "v2."):
            self.assertNotIn(hidden, text)
        self.assertIn("POST /prof/login 200", text)
        self.assertIn("POST /prof/login 401", text)
        self.assertIn("POST /prof/logout 200", text)


if __name__ == "__main__":
    unittest.main()
