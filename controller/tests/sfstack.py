"""The real edge in front of the real gateway handler, for tests that follow one request end to end (2026-11-11).

Not a test file itself. StackCase starts:

  * gateway.Handler on an ephemeral loopback port, with test_gateway_scoping.FakeGateway (the real Catalog and
    InterviewEngine on a throwaway app root, no model, no speech) on the box profile with its internal secret;
  * the edge application (controller/edge.py) in an aiohttp test server, pointed at that gateway, with a professor
    token, a throwaway accounts database and Create account turned on.

So a request made here goes through the same code as on the class server: the edge's header and cookie checks,
its body buffering, X-SF-Internal and X-SF-Professor, then the gateway's ownership rules and its handlers.
test_prof_signup.py and test_uploads_e2e.py use it. Nothing touches the network or the real runtime folder.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase, make_root  # noqa: E402

import edge  # noqa: E402
import gateway  # noqa: E402
import ownership  # noqa: E402
import prof_accounts  # noqa: E402
import test_gateway_scoping as scoping  # noqa: E402  (imported as a module, so its test classes do not run twice)
from interview import InterviewEngine  # noqa: E402
from test_edge import POST, TOKEN, stub_app  # noqa: E402

JSON = {**POST, "Content-Type": "application/json"}
PASSWORD = "invented example pass"          # for the accounts these tests create


class StackCase(SFTestCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        super().setUp()
        secret = self.tmp / "internal-secret"
        secret.write_text(scoping.SECRET, encoding="utf-8")
        self.set_env(SF_PROFILE="box", SF_INTERNAL_SECRET_FILE=str(secret),
                     SPRINTFORGE_RECORDINGS_ROOT=str(self.tmp / "recordings"))
        prof_accounts.forget_ensured()
        self.root = make_root(self.tmp)
        self.db = self.tmp / "data" / "sprintforge.db"
        self.fake = scoping.FakeGateway(self.root, box=True)
        self.fake.legacy_owner = ownership.LegacyOwner(lambda: self.db)      # as gateway.py does: read from the database
        self._handler = mock.patch.object(gateway.Handler, "gateway", self.fake, create=True)
        self._handler.start()
        self.no_prewarm = mock.patch.object(InterviewEngine, "_prewarm_priors", lambda *args: None)
        self.no_prewarm.start()
        self.gateway_server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.gateway_server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.gateway_server.shutdown()
        self.gateway_server.server_close()
        self.no_prewarm.stop()
        self._handler.stop()
        prof_accounts.forget_ensured()
        super().tearDown()

    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)
        dist = self.tmp / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<!doctype html><title>SprintForge</title>", encoding="utf-8")
        token_file = self.tmp / "prof-token"
        token_file.write_text(TOKEN + "\n", encoding="utf-8")
        self.others = [TestServer(stub_app("backend", []), host="127.0.0.1"),
                       TestServer(stub_app("ollama", []), host="127.0.0.1")]
        for server in self.others:
            await server.start_server()
        backend, ollama = (str(s.make_url("")).rstrip("/") for s in self.others)
        self.config = edge.EdgeConfig(dist=dist, backend_url=backend, ollama_url=ollama,
                                      gateway_url=f"http://127.0.0.1:{self.gateway_server.server_address[1]}",
                                      token_file=token_file, accounts_db=self.db, account_cache_s=0, signup=True,
                                      signup_per_hour=50, require_internal=True)
        self.config._secret = scoping.SECRET
        self.client = TestClient(TestServer(edge.create_app(self.config), host="127.0.0.1"))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self.client.close()
        for server in self.others:
            await server.close()
        loop = asyncio.get_running_loop()
        if sys.version_info >= (3, 12):
            await loop.shutdown_default_executor(timeout=5.0)
        else:
            await loop.shutdown_default_executor()

    # ---------------------------------------------------------------- helpers
    async def signup(self, username: str, password: str = PASSWORD, again: str | None = None, headers: dict | None = None):
        return await self.client.post("/prof/signup", headers=JSON if headers is None else headers, json={
            "username": username, "password": password, "password_again": password if again is None else again})

    async def new_account(self, username: str) -> dict:
        """Create the account through the page's route; the Cookie header of its sign-in."""
        r = await self.signup(username)
        self.assertEqual(r.status, 201, await r.text())
        return {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}

    async def operator(self) -> dict:
        return {"Cookie": f"sf_prof={edge.cookie_value(TOKEN)}"}

    async def get(self, path: str, cookie: dict):
        r = await self.client.get(path, headers=cookie)
        return r.status, (await r.json() if "json" in r.headers.get("Content-Type", "") else await r.read())

    async def post(self, path: str, cookie: dict, body: dict):
        r = await self.client.post(path, headers={**JSON, **cookie}, json=body)
        return r.status, await r.json()

    async def upload(self, path: str, cookie: dict, data: bytes, content_type: str = "application/octet-stream"):
        """A raw-body upload, the way api.js sends a File: POST with X-SprintForge and the file's type."""
        r = await self.client.post(path, headers={**POST, **cookie, "Content-Type": content_type}, data=data)
        return r.status, await r.json()

    async def course_and_exam(self, cookie: dict, title: str = "Invented Course 101", mode: str = "oral_exam") -> tuple[str, str]:
        status, course = await self.post("/gw/catalog/course", cookie, {"title": title, "code": "INV 101"})
        self.assertEqual(status, 200, course)
        status, exam = await self.post("/gw/catalog/exam", cookie, {"course_id": course["id"], "title": "Oral exam", "mode": mode})
        self.assertEqual(status, 200, exam)
        return course["id"], exam["id"]

