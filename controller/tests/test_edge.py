"""Checks for controller/edge.py: python controller/tests/test_edge.py (unittest; needs aiohttp).

The edge app runs under aiohttp's test server with stub backend, gateway and Ollama apps on random local
ports. Covers the student allowlist, the professor cookie (and, since 2026-10-14, that loopback grants
nothing on either listener: the plain-HTTP kiosk listener and the HTTPS one), the never-proxied list,
the X-SprintForge rule, the /gw rewrite, buffered bodies with Content-Length, the 100 MB cap, the
/__sf/live/* fake, response headers, upstream errors, X-SF-Internal on every proxied request (box-like
profiles), and an access log without queries, bodies, tokens or the secret. Every test peer is 127.0.0.1,
which is exactly the case that must not be trusted on the shared box.
Since 2026-10-15 also the tester feedback route (contract 10f): off with SF_FEEDBACK=0 or on the laptop profile,
the header rule, the size and type limits, the PNG check, the hourly limit, the files on the box, the copy to a
fake stick folder (the stick lookup is always injected here, so no test can reach a real stick) and the status flag.
And Save to USB (contract 10g): the same gate, one run at a time (409), the sfctl collect call (injected; the real
runner is tried on a sleeping python for the timeout), the no-stick answer, the feedback fallback and the answer's
shape. os.sync() is patched out, so the tests never flush anyone else's disks.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import edge  # noqa: E402
import prof_ticket  # noqa: E402
import feedback_store  # noqa: E402
import tls_ca  # noqa: E402
import usb_save  # noqa: E402

POST = {"X-SprintForge": "1"}
TOKEN = "per-launch-token-for-tests-0123456789abcdef"
SECRET = "internal-secret-for-tests-abcdef0123456789"  # gitleaks:allow synthetic test fixture
PNG = edge.PNG_MAGIC + b"\x00\x00\x00\rIHDR" + bytes(range(256)) * 4    # the edge checks the magic, not the image
FEEDBACK_TEXT = "TESTER-FEEDBACK-TEXT the Begin button overlaps"


def stub_app(name: str, seen: list) -> web.Application:
    """Answers every path with what it received; /health and /api/version answer like the real services."""
    async def handler(request: web.Request) -> web.StreamResponse:
        body = await request.read()
        seen.append({"method": request.method, "path": request.path, "query": request.rel_url.raw_query_string,
                     "len": len(body), "content_length": request.headers.get("Content-Length"),
                     "chunked": "chunked" in request.headers.get("Transfer-Encoding", ""),
                     "cookie": request.headers.get("Cookie"), "internal": request.headers.get("X-SF-Internal"),
                     "professor": request.headers.get("X-SF-Professor"),
                     "body": body[:200]})
        if request.path == "/slow":
            await asyncio.sleep(3)
        if request.path == "/health":
            return web.json_response({"ok": True, "code": 0, "ready": True})
        if request.path == "/api/version":
            return web.json_response({"version": "0.40.3"})
        return web.json_response({"service": name, "path": request.path}, headers={"Access-Control-Allow-Origin": "*",
                                                                                   "Cache-Control": "max-age=60"})
    app = web.Application(client_max_size=200 * 1024 * 1024)
    app.router.add_route("*", "/{tail:.*}", handler)
    return app


class EdgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_setup_fixture_requires_local_listener_and_internal_secret(self):
        self.config.require_internal = True
        self.config._secret = SECRET
        self.config.kiosk_port = self.client.server.port
        for suffix, method in (("setup", "get"), ("start", "post")):
            call = getattr(self.client, method)
            for key, expected in (("", 403), ("wrong", 403), (SECRET, 200)):
                response = await call("/__sf/selftest/" + suffix, headers={**POST, "X-SF-Internal": key})
                self.assertEqual(response.status, expected)
            self.config.kiosk_port += 1
            response = await call("/__sf/selftest/" + suffix, headers={**POST, "X-SF-Internal": SECRET})
            self.assertEqual(response.status, 403)
            self.config.kiosk_port -= 1
            self.assertEqual((await call("/gw/interview/selftest_" + suffix, headers=POST)).status, 403)

    async def test_instance_identity_requires_this_launch_secret_and_loopback_listener(self):
        self.config.require_internal = True
        self.config._secret = SECRET
        self.config.kiosk_port = self.client.server.port
        self.config.sf_home = self.dist.parent
        for headers, expected in (({}, 403), ({"X-SF-Internal": "other-team"}, 403), ({"X-SF-Internal": SECRET}, 200)):
            response = await self.client.get("/__sf/instance", headers=headers)
            self.assertEqual(response.status, expected)
            if expected == 200:
                self.assertEqual((await response.json())["home"], str(self.dist.parent))
        self.config.kiosk_port = self.client.server.port + 1
        self.assertEqual((await self.client.get("/__sf/instance", headers={"X-SF-Internal": SECRET})).status, 403)

    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)   # unittest turns debug on; its slow-callback notes are noise here
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dist = root / "dist"
        (self.dist / "assets").mkdir(parents=True)
        (self.dist / "index.html").write_text("<!doctype html><title>SprintForge</title>", encoding="utf-8")
        (self.dist / "assets" / "app-1234.js").write_text("console.log(1)", encoding="utf-8")
        (self.dist / ".hidden").write_text("no", encoding="utf-8")
        self.token_file = root / "prof-token"
        self.token_file.write_text(TOKEN + "\n", encoding="utf-8")
        self.backend_seen, self.gateway_seen = [], []
        self.servers = [TestServer(stub_app("backend", self.backend_seen), host="127.0.0.1"),
                        TestServer(stub_app("gateway", self.gateway_seen), host="127.0.0.1"),
                        TestServer(stub_app("ollama", []), host="127.0.0.1")]
        for server in self.servers:
            await server.start_server()
        backend, gateway, ollama = (str(s.make_url("")).rstrip("/") for s in self.servers)
        self.config = edge.EdgeConfig(dist=self.dist, backend_url=backend, gateway_url=gateway, ollama_url=ollama,
                                      token_file=self.token_file)
        self.client = TestClient(TestServer(edge.create_app(self.config), host="127.0.0.1"))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self._close_resources()
        self.tmp.cleanup()

    async def _close_resources(self) -> None:
        await self.client.close()
        for server in self.servers:
            await server.close()
        # aiohttp FileResponse schedules fobj.close() in the default executor after
        # sending the body. Server cleanup does not await those jobs. This test's
        # isolated loop normally joins its executor after asyncTearDown, too late
        # for Windows to remove the temporary dist files. Join after every server
        # has stopped, while no request can schedule another file operation.
        loop = asyncio.get_running_loop()
        if sys.version_info >= (3, 12):
            await loop.shutdown_default_executor(timeout=5.0)
        else:
            await loop.shutdown_default_executor()

    def lan(self) -> contextlib.AbstractContextManager:
        """Kept for readability: since 2026-10-14 the edge treats every peer alike (no loopback grant)."""
        return contextlib.nullcontext()

    async def prof_cookie(self, client: TestClient | None = None, **kwargs: object) -> dict:
        """The professor cookie the way a laptop gets it: a one-time ticket in a form POST (GET /prof?token= is
        accepted on the kiosk listener only)."""
        r = await self.ticket_post(client, **kwargs)
        self.assertEqual(r.status, 303)
        return {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}

    async def ticket_post(self, client: TestClient | None = None, allow_redirects: bool = False,
                          **kwargs: object) -> object:
        ticket = prof_ticket.mint(self.token_file)
        return await (client or self.client).post("/prof/ticket", data=f"ticket={ticket}", allow_redirects=allow_redirects,
                                                  headers={"Content-Type": "application/x-www-form-urlencoded"}, **kwargs)

    async def raw_status(self, method: str, raw_path: str, headers: dict | None = None) -> int:
        """Send the path byte for byte (the aiohttp client would normalize dots and percent escapes)."""
        port = self.client.server.port
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        lines = {"Host": f"127.0.0.1:{port}", "Connection": "close", "Content-Length": "0", **(headers or {})}
        head = f"{method} {raw_path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in lines.items())
        writer.write((head + "\r\n").encode("ascii"))
        await writer.drain()
        status = int((await reader.readline()).split()[1])
        writer.close()
        await writer.wait_closed()
        return status

    # ---------------------------------------------------------------- static page
    async def test_static_and_spa_fallback(self) -> None:
        with self.lan():
            r = await self.client.get("/")
            self.assertEqual(r.status, 200)
            self.assertIn("SprintForge", await r.text())
            self.assertEqual(r.headers.get("Cache-Control"), "no-cache")
            async with self.client.get("/assets/app-1234.js") as asset:
                self.assertEqual(asset.status, 200)
                await asset.read()
            r = await self.client.get("/student/page")
            self.assertEqual(r.status, 200)
            self.assertIn("SprintForge", await r.text())
            self.assertEqual((await self.client.get("/assets/missing.js")).status, 404)
            self.assertEqual((await self.client.get("/.hidden")).status, 404)
            self.assertEqual(await self.raw_status("GET", "/assets/../index.html"), 400)
            self.assertEqual(await self.raw_status("GET", "/assets/%2e%2e/index.html"), 400)
            self.assertEqual(await self.raw_status("GET", "/assets/app%2D1234.js"), 400)

    async def test_static_file_close_finishes_before_fixture_cleanup(self) -> None:
        """Hold the actual FileResponse handle open until fixture shutdown waits for it."""
        loop = asyncio.get_running_loop()
        close_started = asyncio.Event()
        servers_closed = asyncio.Event()
        release_close = threading.Event()
        close_finished = threading.Event()
        original_make = web.FileResponse._make_response
        original_server_close = self.servers[-1].close
        close_task = None

        class DelayedClose:
            def __init__(self, wrapped):
                self.wrapped = wrapped

            def __getattr__(self, name):
                return getattr(self.wrapped, name)

            def close(self):
                loop.call_soon_threadsafe(close_started.set)
                try:
                    if not release_close.wait(10):
                        raise TimeoutError("test did not release the deferred file close")
                finally:
                    self.wrapped.close()
                    close_finished.set()

        def make_response(response, request, encoding):
            result, fobj, info, file_encoding = original_make(response, request, encoding)
            return result, DelayedClose(fobj) if fobj is not None else None, info, file_encoding

        async def mark_servers_closed():
            await original_server_close()
            servers_closed.set()

        try:
            with mock.patch.object(web.FileResponse, "_make_response", new=make_response):
                async with self.client.get("/") as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn("SprintForge", await response.text())
                await asyncio.wait_for(close_started.wait(), timeout=5)
                with mock.patch.object(self.servers[-1], "close", side_effect=mark_servers_closed):
                    close_task = asyncio.create_task(self._close_resources())
                    await asyncio.wait_for(servers_closed.wait(), timeout=5)
                    await asyncio.sleep(0)  # let the cleanup task reach its executor join
                    self.assertFalse(close_task.done(), "fixture cleanup returned with a leased file handle")
                    self.assertFalse(close_finished.is_set())
                    release_close.set()
                    await asyncio.wait_for(close_task, timeout=5)
                    self.assertTrue(close_finished.is_set())
        finally:
            release_close.set()
            if close_task is not None and not close_task.done():
                await asyncio.wait_for(close_task, timeout=5)

    # ---------------------------------------------------------------- student routes
    async def test_student_backend_routes(self) -> None:
        with self.lan():
            for path in ("/offer", "/is_speaking", "/interrupt_talk"):
                r = await self.client.post(path, json={"sdp": "v=0", "type": "offer"}, headers=POST)
                self.assertEqual(r.status, 200, path)
                self.assertEqual((await r.json())["service"], "backend")
                self.assertNotIn("Access-Control-Allow-Origin", r.headers)
            self.assertEqual([s["path"] for s in self.backend_seen], ["/offer", "/is_speaking", "/interrupt_talk"])
            self.assertTrue(all(s["content_length"] and not s["chunked"] for s in self.backend_seen))
            self.assertEqual((await self.client.post("/interrupt_talk", headers=POST)).status, 200)   # empty body
            self.assertEqual((self.backend_seen[-1]["content_length"], self.backend_seen[-1]["len"]), ("0", 0))
            self.assertEqual((await self.client.get("/offer")).status, 405)

    async def test_post_needs_header(self) -> None:
        with self.lan():
            self.assertEqual((await self.client.post("/offer", json={})).status, 403)
            self.assertEqual((await self.client.post("/offer", json={}, headers={"X-SprintForge": "0"})).status, 403)
            self.assertEqual((await self.client.post("/gw/interview/answer", json={}, headers={"X-SprintForge": "launcher"})).status, 403)
            self.assertEqual((await self.client.post("/gw/interview/answer", json={})).status, 403)
        cookie = await self.prof_cookie()
        self.assertEqual((await self.client.post("/gw/interview/config", json={}, headers=cookie)).status, 403)  # cookie too
        self.assertEqual(self.backend_seen + self.gateway_seen, [])

    async def test_gw_rewrite_and_student_gateway_routes(self) -> None:
        with self.lan():
            r = await self.client.get("/gw/health")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("Cache-Control"), "no-store")
            self.assertEqual((await self.client.get("/gw/interview/setup")).status, 200)
            for name in ("start", "answer", "repeat", "end"):
                self.assertEqual((await self.client.post(f"/gw/interview/{name}", json={"session_id": "s1"}, headers=POST)).status, 200)
            r = await self.client.post("/gw/interview/answer_audio?session_id=a%20b%26c", data=b"RIFF0000WAVE", headers=POST)
            self.assertEqual(r.status, 200)
            for path in ("/gw/catalog/avatar/image?id=prof_duke", "/gw/catalog/avatar/pixel?id=d&file=sheet.png",
                         "/gw/catalog/avatar/sprite?id=d&file=a.png"):
                self.assertEqual((await self.client.get(path)).status, 200, path)
            self.assertEqual((await self.client.get("/gw/interview/start")).status, 405)
        paths = [s["path"] for s in self.gateway_seen]
        self.assertEqual(paths[:7], ["/health", "/interview/setup", "/interview/start", "/interview/answer", "/interview/repeat",
                                     "/interview/end", "/interview/answer_audio"])
        self.assertEqual(self.gateway_seen[6]["query"], "session_id=a%20b%26c")
        self.assertEqual(paths[7:], ["/catalog/avatar/image", "/catalog/avatar/pixel", "/catalog/avatar/sprite"])

    # ---------------------------------------------------------------- professor routes
    async def test_teammate_student_routes_keep_the_header_and_professor_boundaries(self):
        self.assertEqual((await self.client.get('/gw/interview/consent')).status,200)
        self.assertEqual((await self.client.get('/gw/interview/exams')).status,200)   # the student's exam list is public
        self.assertEqual((await self.client.get('/gw/interview/setup?course=a&exam=b')).status,200)
        self.assertEqual(self.gateway_seen[-1]['query'],'course=a&exam=b')
        for name in ('check_student','redo','submit_draft','flip'):   # flip: Index cards, the student turns a card over
            path='/gw/interview/'+name
            self.assertEqual((await self.client.post(path,json={},headers=POST)).status,200)
            self.assertEqual((await self.client.post(path,json={})).status,403)
        self.assertEqual((await self.client.get('/gw/catalog/roster?course=sample')).status,401)
        self.assertEqual((await self.client.get('/gw/interview/recording?session_id=x&recording_id=y')).status,401)

    async def test_exam_report_is_professor_only(self) -> None:
        """The exam report and everything it links to (session_report.py) answer only with the professor cookie:
        not to a student laptop on the network, not to the student kiosk on the box itself."""
        report = ("/gw/interview/report?id=x", "/gw/interview/report_page?id=x", "/gw/interview/report_question?id=x&n=1",
                  "/gw/interview/report_audio?id=x", "/gw/interview/report_material?id=x&name=y",
                  "/gw/interview/recording?session_id=x&recording_id=y", "/gw/interview/export?id=x")
        with self.lan():
            for path in report:
                self.assertEqual((await self.client.get(path)).status, 401, path)
                self.assertEqual((await self.client.get(path, headers={"Cookie": "sf_prof=forged"})).status, 403, path)
        self.config.kiosk_port = self.client.server.port          # the student station's own listener
        for path in report:
            self.assertEqual((await self.client.get(path, headers={"Host": "127.0.0.1:8444"})).status, 401, path)
        self.assertEqual(self.gateway_seen, [])
        cookie = await self.prof_cookie()
        for path in report:
            self.assertEqual((await self.client.get(path, headers=cookie)).status, 200, path)
        self.assertEqual(len(self.gateway_seen), len(report))

    async def test_the_professors_end_exam_is_not_a_student_route(self) -> None:
        """The professor's End exam (Sessions and Live) has its own route, so the gateway knows who ended the exam.
        Without the professor cookie it is refused and never forwarded; with it the gateway is told who asks."""
        with self.lan():
            r = await self.client.post("/gw/interview/professor_end", json={"session_id": "s1"}, headers=POST)
            self.assertEqual(r.status, 401)
        self.assertEqual(self.gateway_seen, [])
        cookie = await self.prof_cookie()
        r = await self.client.post("/gw/interview/professor_end", json={"session_id": "s1"}, headers={**POST, **cookie})
        self.assertEqual(r.status, 200)
        self.assertEqual((self.gateway_seen[-1]["path"], self.gateway_seen[-1]["professor"]), ("/interview/professor_end", "operator"))
        self.assertNotIn("/gw/interview/professor_end", edge.STUDENT_GW_POST)

    async def test_the_professors_demo_start_needs_a_professor_sign_in(self) -> None:
        """The professor's student view as a demo (nothing saved, 2026-11-11) starts on its own route: without the
        professor cookie it is refused and never forwarded; the student route always tells the gateway "none"."""
        with self.lan():
            r = await self.client.post("/gw/interview/demo_start", json={"demo": True}, headers=POST)
            self.assertEqual(r.status, 401)
        self.assertEqual(self.gateway_seen, [])
        r = await self.client.post("/gw/interview/start", json={"demo": True}, headers=POST)
        self.assertEqual((self.gateway_seen[-1]["path"], self.gateway_seen[-1]["professor"]), ("/interview/start", "none"))
        cookie = await self.prof_cookie()
        r = await self.client.post("/gw/interview/demo_start", json={}, headers={**POST, **cookie})
        self.assertEqual(r.status, 200)
        self.assertEqual((self.gateway_seen[-1]["path"], self.gateway_seen[-1]["professor"]), ("/interview/demo_start", "operator"))
        self.assertNotIn("/gw/interview/demo_start", edge.STUDENT_GW_POST)

    async def test_a_sign_in_that_ended_is_marked_so_the_page_can_show_the_form(self) -> None:
        """A professor route without a sign-in (401) or with one that is no longer valid (403) says signin true,
        so the page shows the sign-in form again. A student route's refusal never carries the flag."""
        with self.lan():
            r = await self.client.get("/gw/interview/sessions")
            self.assertEqual((r.status, (await r.json()).get("signin")), (401, True))
            r = await self.client.post("/gw/interview/config", json={}, headers=POST)
            self.assertEqual((r.status, (await r.json()).get("signin")), (401, True))
            r = await self.client.get("/gw/interview/sessions", headers={"Cookie": "sf_prof=forged"})
            self.assertEqual((r.status, (await r.json()).get("signin")), (403, True))
            r = await self.client.post("/gw/interview/answer", json={})          # a student route, refused for its header
            self.assertEqual(r.status, 403)
            self.assertNotIn("signin", await r.json())
        self.assertEqual(self.gateway_seen, [])

    async def test_an_exam_report_opened_after_the_sign_in_ended_is_a_page_with_a_way_back(self) -> None:
        html = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
        with self.lan():
            for path in ("/gw/interview/report?id=x", "/gw/interview/report_page?id=x"):
                r = await self.client.get(path, headers=html)
                body = await r.text()
                self.assertEqual((r.status, r.content_type, r.charset), (401, "text/html", "utf-8"), path)
                self.assertIn('href="/"', body)
                self.assertIn("Your professor sign-in ended.", body)
                self.assertIn("<title>Sign in again</title>", body)
                self.assertNotIn("{", body)                                       # no JSON
                self.assertNotIn("<script", body.lower())
                self.assertNotIn("http", body.lower())                            # no outside resource
                r = await self.client.get(path, headers={**html, "Cookie": "sf_prof=forged"})
                self.assertEqual((r.status, r.content_type), (403, "text/html"), path)
                self.assertIn('href="/"', await r.text())
                r = await self.client.get(path, headers={"Accept": "application/json"})
                self.assertEqual((r.status, r.content_type, (await r.json()).get("signin")), (401, "application/json", True), path)
            # only the report is a page: any other professor route stays JSON whatever the browser asks for
            r = await self.client.get("/gw/interview/sessions", headers=html)
            self.assertEqual((r.status, r.content_type), (401, "application/json"))
            r = await self.client.post("/gw/interview/report?id=x", json={}, headers={**POST, **html})
            self.assertEqual(r.content_type, "application/json")
        self.assertEqual(self.gateway_seen, [])
        cookie = await self.prof_cookie()
        self.assertEqual((await self.client.get("/gw/interview/report_page?id=x", headers={**html, **cookie})).status, 200)

    async def test_professor_route_needs_cookie_from_lan(self) -> None:
        with self.lan():
            self.assertEqual((await self.client.get("/gw/interview/sessions")).status, 401)
            self.assertEqual((await self.client.get("/gw/catalog/avatars")).status, 401)
            self.assertEqual((await self.client.post("/gw/interview/config", json={}, headers=POST)).status, 401)
            r = await self.client.get("/gw/interview/sessions", headers={"Cookie": "sf_prof=forged"})
            self.assertEqual(r.status, 403)
            self.assertEqual((await self.client.get("/prof?token=wrong", allow_redirects=False)).status, 403)
            self.assertEqual((await self.client.get("/prof", allow_redirects=False)).status, 403)
            # review 2026-11-09: the long-lived token link is refused over the network, even when it is right
            r = await self.client.get(f"/prof?token={TOKEN}", allow_redirects=False)
            self.assertEqual(r.status, 403)
            self.assertNotIn("Set-Cookie", r.headers)
            self.assertIn("one-time", await r.text())
            self.assertEqual(self.gateway_seen, [])

            r = await self.ticket_post()
            self.assertEqual(r.status, 303)
            # Live, not Demo, on the professor's first visit (the page saves ?mode=live)
            self.assertEqual(r.headers["Location"], "/?mode=live#/professor")
            landing = await self.client.get("/?mode=live")
            self.assertEqual(landing.status, 200)
            self.assertIn("SprintForge", await landing.text())
            set_cookie = r.headers["Set-Cookie"]
            for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/"):
                self.assertIn(flag, set_cookie)
            self.assertNotIn(TOKEN, set_cookie)
            self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
            cookie = {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}

            r = await self.client.get("/gw/interview/sessions", headers=cookie)
            self.assertEqual(r.status, 200)
            r = await self.client.post("/gw/interview/config", json={"x": 1}, headers={**cookie, **POST})
            self.assertEqual(r.status, 200)
            self.assertEqual([s["path"] for s in self.gateway_seen], ["/interview/sessions", "/interview/config"])
            # the redirect followed the way a browser does: the landing page loads, the cookie works
            r = await self.ticket_post(allow_redirects=True)
            self.assertEqual((r.status, r.url.path, r.url.query.get("mode")), (200, "/", "live"))
            self.assertIn("SprintForge", await r.text())
            self.assertTrue(all(s["cookie"] is None for s in self.gateway_seen))   # the cookie never reaches upstream

            self.token_file.write_text("a-new-launch-token-0000000000000000000\n", encoding="utf-8")
            self.assertEqual((await self.client.get("/gw/interview/sessions", headers=cookie)).status, 403)

    async def test_one_time_ticket_signs_in_once(self) -> None:
        """POST /prof/ticket (launcher card): a plain form POST, no X-SprintForge header, single use."""
        import prof_ticket
        status = await self.client.get("/__sf/prof/status")
        self.assertEqual(await status.json(), {"signed_in": False, "reason": "missing", "account": None, "operator": False})
        ticket = prof_ticket.mint(self.token_file)
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        r = await self.client.post("/prof/ticket", data=f"ticket={ticket}", headers=form, allow_redirects=False)
        self.assertEqual(r.status, 303)
        self.assertEqual(r.headers["Location"], "/?mode=live#/professor")
        self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        set_cookie = r.headers["Set-Cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, set_cookie)
        self.assertNotIn(ticket, set_cookie)
        self.assertNotIn(TOKEN, set_cookie)
        cookie = {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}
        self.assertEqual((await self.client.get("/gw/interview/sessions", headers=cookie)).status, 200)
        status = await self.client.get("/__sf/prof/status", headers=cookie)
        # a ticket is the team's own sign-in: the operator, who sees every professor's records (professor accounts)
        self.assertEqual(await status.json(), {"signed_in": True, "reason": None, "account": None, "operator": True})
        # replay: refused, and no cookie is set
        r = await self.client.post("/prof/ticket", data=f"ticket={ticket}", headers=form, allow_redirects=False)
        self.assertEqual(r.status, 403)
        self.assertNotIn("Set-Cookie", r.headers)
        # a new launch makes the old cookie stale, and the page can say so
        self.token_file.write_text("a-new-launch-token-0000000000000000000\n", encoding="utf-8")
        status = await self.client.get("/__sf/prof/status", headers=cookie)
        self.assertEqual(await status.json(), {"signed_in": False, "reason": "stale", "account": None, "operator": False})

    async def test_ticket_refusals(self) -> None:
        import prof_ticket
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        for body in ("", "ticket=", f"ticket={TOKEN}", "ticket=" + "A" * 43, "x" * 2048):
            r = await self.client.post("/prof/ticket", data=body, headers=form, allow_redirects=False)
            self.assertEqual(r.status, 403, body[:20])
            self.assertNotIn("Set-Cookie", r.headers)
        # GET is the paste form for a grader with SSH: it sets nothing and holds no secret (review 2026-11-09)
        page = await self.client.get("/prof/ticket", allow_redirects=False)
        self.assertEqual(page.status, 200)
        self.assertNotIn("Set-Cookie", page.headers)
        self.assertEqual(page.headers.get("Cache-Control"), "no-store")
        self.assertEqual(page.headers.get("Referrer-Policy"), "no-referrer")
        text = await page.text()
        self.assertIn("<form method=post action='/prof/ticket'>", text)
        self.assertIn("sprintforge prof-ticket", text)
        self.assertNotIn(TOKEN, text)
        self.assertEqual((await self.client.request("PUT", "/prof/ticket", allow_redirects=False)).status, 405)
        # a pasted ticket with the line's whitespace still works once
        pasted = prof_ticket.mint(self.token_file)
        r = await self.client.post("/prof/ticket", data=f"ticket=+{pasted}+%0D%0A", headers=form, allow_redirects=False)
        self.assertEqual(r.status, 303)
        # an expired ticket is refused
        ticket = prof_ticket.mint(self.token_file, now=0.0)
        r = await self.client.post("/prof/ticket", data=f"ticket={ticket}", headers=form, allow_redirects=False)
        self.assertEqual(r.status, 403)
        # no token file (not started): refused even with a fresh ticket
        ticket = prof_ticket.mint(self.token_file)
        self.token_file.unlink()
        r = await self.client.post("/prof/ticket", data=f"ticket={ticket}", headers=form, allow_redirects=False)
        self.assertEqual(r.status, 403)
        self.assertEqual(self.gateway_seen, [])

    async def test_other_posts_still_need_the_header(self) -> None:
        """Only /prof/ticket is exempt from X-SprintForge; a form POST elsewhere is still refused."""
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        for path in ("/gw/interview/start", "/__sf/feedback", "/prof", "/prof/ticket/", "/prof/tickets"):
            r = await self.client.post(path, data="ticket=x", headers=form, allow_redirects=False)
            self.assertEqual(r.status, 403, path)

    async def test_ticket_never_logged(self) -> None:
        import prof_ticket
        ticket = prof_ticket.mint(self.token_file)
        with self.assertLogs("sf.edge", level="INFO") as logs:
            await self.client.post("/prof/ticket", data=f"ticket={ticket}",
                                   headers={"Content-Type": "application/x-www-form-urlencoded"}, allow_redirects=False)
        text = "\n".join(logs.output)
        self.assertIn("/prof/ticket 303", text)
        self.assertNotIn(ticket, text)
        self.assertNotIn(TOKEN, text)

    async def test_no_loopback_grant_on_the_kiosk_listener(self) -> None:
        """127.0.0.1:8444 is the student station on a shared box: loopback alone grants nothing there."""
        self.config.kiosk_port = self.client.server.port          # this plain-HTTP listener is the kiosk one
        for host in (None, "localhost:8444", "127.0.0.1:8444", "[::1]:8444"):
            headers = {"Host": host} if host else {}
            self.assertEqual((await self.client.get("/gw/interview/sessions", headers=headers)).status, 401, host)
            self.assertEqual((await self.client.get("/gw/catalog/avatars", headers=headers)).status, 401, host)
            r = await self.client.post("/gw/interview/config", json={}, headers={**headers, **POST})
            self.assertEqual(r.status, 401, host)
        self.assertEqual(self.gateway_seen, [])
        r = await self.client.get(f"/prof?token={TOKEN}", allow_redirects=False)
        self.assertEqual((r.status, r.headers["Location"]), (303, "/?mode=live#/professor"))
        set_cookie = r.headers["Set-Cookie"]
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, set_cookie)
        self.assertNotIn("Secure", set_cookie)                     # plain HTTP: a Secure cookie would never come back
        cookie = {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}
        self.assertEqual((await self.client.get("/gw/interview/sessions", headers=cookie)).status, 200)
        self.assertEqual([s["path"] for s in self.gateway_seen], ["/interview/sessions"])

    async def test_no_loopback_grant_on_the_https_listener(self) -> None:
        tls_dir = Path(self.tmp.name) / "tls"
        tls_ca.ensure_ca(tls_dir, ["localhost"], ["127.0.0.1"], create=True)
        tls_ca.issue_leaf(tls_dir, ["localhost"], ["127.0.0.1"])
        server = TestServer(edge.create_app(self.config), host="127.0.0.1")
        await server.start_server(ssl=edge.tls_context(tls_dir))
        client = TestClient(server)
        try:
            self.assertEqual(str(client.make_url("/")).split(":")[0], "https")
            for host in (None, "localhost:8443", "127.0.0.1:8443"):
                headers = {"Host": host} if host else {}
                self.assertEqual((await client.get("/gw/interview/sessions", headers=headers, ssl=False)).status, 401)
            self.assertEqual(self.gateway_seen, [])
            for kiosk_port in (8444, server.port):                  # even a kiosk port of the same number stays Secure
                self.config.kiosk_port = kiosk_port
                # review 2026-11-09: never the token link over HTTPS (the LAN listener), even with the right token
                r = await client.get(f"/prof?token={TOKEN}", allow_redirects=False, ssl=False)
                self.assertEqual(r.status, 403)
                self.assertNotIn("Set-Cookie", r.headers)
                r = await self.ticket_post(client, ssl=False)
                self.assertEqual(r.status, 303)
                self.assertIn("Secure", r.headers["Set-Cookie"])
            cookie = {"Cookie": f"sf_prof={r.cookies['sf_prof'].value}"}
            self.assertEqual((await client.get("/gw/interview/sessions", headers=cookie, ssl=False)).status, 200)
        finally:
            await client.close()

    # ---------------------------------------------------------------- internal secret (contract section 9)
    async def test_internal_secret_added_to_proxied_requests(self) -> None:
        secret_file = Path(self.tmp.name) / "run" / "internal-secret"
        secret_file.parent.mkdir()
        secret_file.write_text(SECRET + "\n", encoding="utf-8")
        self.config.require_internal, self.config.secret_file = True, secret_file
        cookie = await self.prof_cookie()
        forged = {"X-SF-Internal": "forged-by-the-client"}
        with self.assertLogs("sf.edge", level="INFO") as logs:
            self.assertEqual((await self.client.post("/offer", json={"sdp": "v=0"}, headers={**POST, **forged})).status, 200)
            self.assertEqual((await self.client.get("/gw/health", headers=forged)).status, 200)
            self.assertEqual((await self.client.post("/gw/interview/answer", json={"x": 1}, headers=POST)).status, 200)
            self.assertEqual((await self.client.get("/gw/catalog/avatar/image?id=prof_duke")).status, 200)
            r = await self.client.get("/gw/interview/sessions", headers={**cookie, **forged})
            self.assertEqual(r.status, 200)
            self.assertNotIn(SECRET, await r.text())
        seen = self.backend_seen + self.gateway_seen
        self.assertEqual(len(seen), 5)
        self.assertTrue(all(s["internal"] == SECRET for s in seen), [s["internal"] for s in seen])
        self.assertNotIn(SECRET, "\n".join(logs.output))
        self.assertNotIn(SECRET, repr(self.config))

    async def test_missing_secret_answers_503_then_recovers(self) -> None:
        secret_file = Path(self.tmp.name) / "run" / "internal-secret"
        self.config.require_internal, self.config.secret_file = True, secret_file
        self.assertEqual(self.config.internal_secret(), "")
        r = await self.client.post("/gw/interview/start", json={}, headers=POST)
        self.assertEqual(r.status, 503)
        self.assertIn("sprintforge start", (await r.json())["error"])
        self.assertEqual(self.gateway_seen, [])
        secret_file.parent.mkdir()
        secret_file.write_text(SECRET, encoding="utf-8")               # sfctl start wrote it a moment later
        self.assertEqual((await self.client.post("/gw/interview/start", json={}, headers=POST)).status, 200)
        self.assertEqual(self.gateway_seen[-1]["internal"], SECRET)
        body = await (await self.client.get("/__sf/live/status")).json()   # health probes need no secret
        self.assertEqual((body["gateway"], body["backend"]), (True, True))

    async def test_laptop_sends_no_internal_header(self) -> None:
        self.assertIsNone(self.config.internal_secret())
        await self.client.get("/gw/health", headers={"X-SF-Internal": "forged-by-the-client"})
        await self.client.post("/offer", json={}, headers={**POST, "X-SF-Internal": "forged"})
        self.assertEqual([s["internal"] for s in self.gateway_seen + self.backend_seen], [None, None])

    def test_config_from_env(self) -> None:
        secret_file = Path(self.tmp.name) / "secret"
        secret_file.write_text(SECRET, encoding="utf-8")
        base = {"SF_INTERNAL_SECRET_FILE": str(secret_file), "SF_PROF_TOKEN_FILE": str(self.token_file),
                "SF_GATEWAY_URL": "", "SF_BACKEND_URL": "", "SF_OLLAMA_URL": "", "SF_MODELS_JSON": ""}
        for profile, required in (("box", True), ("laptop8g", True), ("laptop", False)):
            with mock.patch.dict(os.environ, {**base, "SF_PROFILE": profile}):
                config = edge.config_from_env(str(self.dist), kiosk_port=8444)
            self.assertEqual(config.require_internal, required, profile)
            self.assertEqual(config.internal_secret(), SECRET if required else None, profile)
            self.assertEqual(config.kiosk_port, 8444)

    async def test_no_token_file_means_no_cookie(self) -> None:
        self.config.token_file = Path(self.tmp.name) / "missing"
        with self.lan():
            self.assertEqual((await self.client.get("/prof?token=", allow_redirects=False)).status, 403)
            self.assertEqual((await self.client.get(f"/prof?token={TOKEN}", allow_redirects=False)).status, 403)

    # ---------------------------------------------------------------- never proxied
    async def test_never_proxied(self) -> None:
        paths = ["/human", "/humanaudio", "/asr", "/record", "/download/x.mp4", "/download", "/set_audiotype", "/play_clip",
                 "/clear_history", "/gw/v1/chat/completions", "/gw/session/finalize", "/HUMAN", "/gw/V1/chat/completions/",
                 "/play_clip/"]
        for path in paths:   # from loopback, with the header: still never
            self.assertEqual((await self.client.post(path, json={}, headers=POST)).status, 404, path)
            self.assertEqual((await self.client.get(path)).status, 404, path)
        for raw in ("/gw/%761/chat/completions", "/gw//v1/chat/completions", "/gw/x/../v1/chat/completions",
                    "/gw/./session/finalize", "/%68uman", "/gw/session%2Ffinalize"):
            self.assertEqual(await self.raw_status("POST", raw, POST), 400, raw)
        self.assertEqual(self.backend_seen + self.gateway_seen, [])

    async def test_methods(self) -> None:
        r = await self.client.options("/offer")
        self.assertEqual(r.status, 405)
        self.assertFalse([h for h in r.headers if h.lower().startswith("access-control-")])
        self.assertEqual((await self.client.put("/gw/interview/config", json={}, headers=POST)).status, 405)
        self.assertEqual((await self.client.delete("/gw/interview/session")).status, 405)

    # ---------------------------------------------------------------- bodies
    async def test_big_body_forwarded_with_content_length(self) -> None:
        size = 30 * 1024 * 1024
        with self.lan():
            r = await self.client.post("/gw/interview/answer_audio?session_id=s1", data=io.BytesIO(b"\0" * size), headers=POST)
        self.assertEqual(r.status, 200)
        seen = self.gateway_seen[-1]
        self.assertEqual(seen["len"], size)
        self.assertEqual(seen["content_length"], str(size))
        self.assertFalse(seen["chunked"])

    async def test_chunked_upload_is_buffered(self) -> None:
        async def chunks():
            for _ in range(4):
                yield b"x" * 65536
        with self.lan():
            r = await self.client.post("/gw/interview/answer_audio?session_id=s1", data=chunks(), headers=POST)
        self.assertEqual(r.status, 200)
        self.assertEqual(self.gateway_seen[-1]["content_length"], str(4 * 65536))
        self.assertFalse(self.gateway_seen[-1]["chunked"])

    async def test_body_over_100_mb_refused(self) -> None:
        with self.lan():
            try:
                r = await self.client.post("/gw/interview/answer_audio?session_id=s1",
                                           data=io.BytesIO(b"\0" * (edge.MAX_BODY + 1)), headers=POST)
                self.assertEqual(r.status, 413)
            except Exception as exc:   # the edge may close the connection before the client finishes sending
                self.assertIn(type(exc).__name__, ("ClientOSError", "ServerDisconnectedError", "ClientPayloadError"))
        self.assertEqual(self.gateway_seen, [])

    # ---------------------------------------------------------------- /__sf/live/*
    async def test_live_contract(self) -> None:
        with self.lan():
            r = await self.client.get("/__sf/live/status")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("Cache-Control"), "no-store")
            body = await r.json()
            self.assertEqual((body["available"], body["gateway"], body["backend"], body["ollama"]), (True, True, True, True))
            self.assertEqual((body["starting"], body["stopping"], body["retrieval"], body["session_active"]), (False, False, False, False))
            self.assertEqual(body["log_tail"], [])
            for key in ("last_action", "last_exit", "last_error", "foreign_services"):
                self.assertIn(key, body)
            r = await self.client.post("/__sf/live/start", headers=POST)
            self.assertEqual(r.status, 200)
            self.assertEqual(await r.json(), {"ok": True, "started": False, "already_running": True})
            # the laptop Vite launcher's value is not enough here: box builds send 1 (launcherClient.js)
            self.assertEqual((await self.client.post("/__sf/live/start", headers={"X-SprintForge": "launcher"})).status, 403)
            r = await self.client.post("/__sf/live/stop", headers=POST)
            self.assertEqual(r.status, 409)
            body = await r.json()
            self.assertEqual(body["stop_blocked"], "Services are managed by systemd on the box. Use sprintforge stop.")
            self.assertIs(body["ok"], False)
            self.assertEqual((await self.client.post("/__sf/live/start")).status, 403)
            self.assertEqual((await self.client.get("/__sf/live/start")).status, 405)
            self.assertEqual((await self.client.post("/__sf/live/status", headers=POST)).status, 405)
            self.assertEqual((await self.client.get("/__sf/live/other")).status, 404)
            self.assertEqual((await self.client.get("/__sf/other")).status, 404)

    async def test_live_status_with_services_down(self) -> None:
        for server in self.servers:
            await server.close()
        body = await (await self.client.get("/__sf/live/status")).json()
        self.assertEqual((body["available"], body["gateway"], body["backend"], body["ollama"]), (True, False, False, False))

    # ---------------------------------------------------------------- upstream errors, headers, log
    async def test_upstream_down_and_timeout(self) -> None:
        await self.servers[0].close()
        with self.lan():
            self.assertEqual((await self.client.post("/offer", json={}, headers=POST)).status, 502)
        self.config.upstream_timeout_s = 0.5
        r = await self.client.get("/gw/slow", headers=await self.prof_cookie())
        self.assertEqual(r.status, 504)

    async def test_headers(self) -> None:
        r = await self.client.get("/gw/interview/sessions", headers=await self.prof_cookie())
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")   # upstream said max-age=60
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", r.headers)

    async def test_access_log_has_no_query_body_or_token(self) -> None:
        with self.assertLogs("sf.edge", level="INFO") as logs, self.lan():
            await self.client.get(f"/prof?token={TOKEN}", allow_redirects=False)
            await self.client.post("/gw/interview/answer", json={"session_id": "s1", "text": "STUDENT-ANSWER-TEXT"}, headers=POST)
            await self.client.post("/gw/interview/answer_audio?session_id=SESSION-ID-123", data=b"AUDIO", headers=POST)
            await self.client.get("/gw/catalog/avatar/pixel?id=prof_duke&file=sheet.png")
            await self.client.get("/gw/some name with spaces/and-a-secret-0123456789abcdef0123")
            await self.client.post("/human", json={"text": "STUDENT-ANSWER-TEXT"}, headers=POST)
            await self.client.get("/download/record-SESSION-ID-123.mp4")
        text = "\n".join(logs.output)
        for secret in (TOKEN, "STUDENT-ANSWER-TEXT", "SESSION-ID-123", "prof_duke", "?", "some name", "secret-0123"):
            self.assertNotIn(secret, text)
        self.assertIn("GET /prof 403", text)               # not the kiosk listener: the token link is refused
        self.assertIn("POST /gw/interview/answer 200", text)
        self.assertIn("GET /gw/catalog/avatar/pixel 200", text)
        self.assertRegex(text, r"POST /gw/interview/answer_audio 200 \d+ms")
        self.assertIn("POST /human 404", text)
        self.assertIn("GET /download/* 404", text)

    # ---------------------------------------------------------------- tester feedback (contract 10f)
    def feedback_on(self, stick: Path | None = None) -> Path:
        """Feedback on, saved under the temp folder, with the stick lookup injected (never a real stick)."""
        root = Path(self.tmp.name)
        self.feedback_dir = root / "data" / "feedback"
        self.config.feedback, self.config.feedback_dir = True, self.feedback_dir
        self.config.stick_finder = lambda: stick
        self.config.governor_json = root / "run" / "governor.json"
        self.config.governor_json.parent.mkdir(exist_ok=True)
        self.config.governor_json.write_text(json.dumps({"schema": 1, "profile": "P2"}), encoding="utf-8")
        return self.feedback_dir

    def feedback_body(self, **change: object) -> dict:
        body = {"text": FEEDBACK_TEXT, "category": "looks-wrong", "view": "student",
                "screenshot_png": base64.b64encode(PNG).decode("ascii"),
                "context": {"route": "#/student", "viewport": {"w": 1280, "h": 800}, "client_log": []}}
        body.update(change)
        return {k: v for k, v in body.items() if v is not ...}

    def items(self) -> list[Path]:
        root = getattr(self, "feedback_dir", None)
        return sorted(p for p in root.iterdir()) if root and root.is_dir() else []

    async def test_feedback_off_by_default_and_with_sf_feedback_0(self) -> None:
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
        self.assertEqual(r.status, 404)
        self.assertIs((await (await self.client.get("/__sf/live/status")).json())["feedback"], False)
        base = {"SF_PROF_TOKEN_FILE": str(self.token_file), "SF_GATEWAY_URL": "", "SF_BACKEND_URL": "",
                "SF_OLLAMA_URL": "", "SF_MODELS_JSON": "", "SF_DATA_DIR": str(Path(self.tmp.name) / "data"),
                "SF_INTERNAL_SECRET_FILE": str(Path(self.tmp.name) / "no-secret"),
                "SF_GOVERNOR_JSON": str(Path(self.tmp.name) / "no-governor.json")}
        for profile, value, expected in (("box", None, True), ("box", "1", True), ("box", "0", False), ("box", " 0 ", False),
                                         ("laptop8g", None, True), ("laptop8g", "0", False), ("laptop", "1", False),
                                         ("laptop", None, False)):
            with mock.patch.dict(os.environ, {**base, "SF_PROFILE": profile}):
                os.environ.pop("SF_FEEDBACK", None)
                if value is not None:
                    os.environ["SF_FEEDBACK"] = value
                config = edge.config_from_env(str(self.dist), kiosk_port=8444)
            self.assertIs(config.feedback, expected, (profile, value))
            self.assertEqual(config.feedback_dir, Path(self.tmp.name) / "data" / "feedback")
        self.config.feedback = False                         # what SF_FEEDBACK=0 gives the running edge
        self.assertEqual((await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)).status, 404)
        self.assertEqual((await self.client.get("/__sf/feedback")).status, 404)
        self.assertEqual([s for s in self.backend_seen + self.gateway_seen if s["path"] != "/health"], [])   # status probes only

    async def test_feedback_needs_header(self) -> None:
        self.feedback_on()
        for headers in ({}, {"X-SprintForge": "0"}, {"X-SprintForge": "launcher"}):
            r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=headers)
            self.assertEqual(r.status, 403, headers)
        self.assertEqual(self.items(), [])
        r = await self.client.get("/__sf/feedback")
        self.assertEqual((r.status, r.headers.get("Allow")), (405, "POST"))
        self.assertEqual((await self.client.put("/__sf/feedback", json={}, headers=POST)).status, 405)

    async def test_feedback_saved_on_the_box(self) -> None:
        root = self.feedback_on(stick=None)
        self.assertIs((await (await self.client.get("/__sf/live/status")).json())["feedback"], True)
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        body = await r.json()
        self.assertEqual((body["ok"], body["saved_to"]), (True, ["box"]))
        self.assertRegex(body["id"], r"^\d{8}-\d{6}-[0-9a-f]{6}$")
        self.assertEqual([p.name for p in self.items()], [body["id"]])            # no temporary folder left
        item = root / body["id"]
        self.assertEqual(sorted(p.name for p in item.iterdir()), ["feedback.json", "screenshot.png"])
        self.assertEqual((item / "screenshot.png").read_bytes(), PNG)
        saved = json.loads((item / "feedback.json").read_text(encoding="utf-8"))
        self.assertNotIn("screenshot_png", saved)
        self.assertNotIn(base64.b64encode(PNG).decode("ascii")[:40], (item / "feedback.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["text"], saved["category"], saved["view"]), (FEEDBACK_TEXT, "looks-wrong", "student"))
        self.assertEqual(saved["context"]["route"], "#/student")
        self.assertEqual((saved["id"], saved["listener"], saved["governor_profile"], saved["screenshot"]),
                         (body["id"], "http", "P2", "screenshot.png"))
        self.assertRegex(saved["received_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIn("app_version", saved)
        self.assertFalse((item / feedback_store.MARKER).exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), 0o700)
            for name in ("feedback.json", "screenshot.png"):
                self.assertEqual(stat.S_IMODE((item / name).stat().st_mode), 0o600, name)
        # no screenshot: text alone is enough, and only feedback.json is written
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(screenshot_png=..., view="professor",
                                                                             category="idea"), headers=POST)
        self.assertEqual(r.status, 200)
        item = root / (await r.json())["id"]
        self.assertEqual([p.name for p in item.iterdir()], ["feedback.json"])
        saved = json.loads((item / "feedback.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["view"], saved["category"], saved["screenshot"]), ("professor", "idea", None))
        # the kiosk listener is named as such
        self.config.kiosk_port = self.client.server.port
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(category="bug"), headers=POST)
        saved = json.loads((root / (await r.json())["id"] / "feedback.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["listener"], "kiosk")
        self.assertEqual([s for s in self.backend_seen + self.gateway_seen if s["path"] != "/health"], [])   # edge-local: never proxied

    async def test_feedback_copied_to_the_stick(self) -> None:
        stick = Path(self.tmp.name) / "fake-stick"
        stick.mkdir()
        root = self.feedback_on(stick=stick)
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
        body = await r.json()
        self.assertEqual((r.status, body["saved_to"]), (200, ["box", "stick"]))
        copied = stick / "reports" / "feedback" / body["id"]
        self.assertEqual(sorted(p.name for p in copied.iterdir()), ["feedback.json", "screenshot.png"])
        self.assertEqual((copied / "screenshot.png").read_bytes(), PNG)
        self.assertEqual((copied / "feedback.json").read_bytes(), (root / body["id"] / "feedback.json").read_bytes())
        self.assertEqual([p.name for p in (stick / "reports" / "feedback").iterdir()], [body["id"]])   # no partial left
        marker = root / body["id"] / feedback_store.MARKER
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.read_bytes(), b"")
        # a stick that cannot take the copy: saved on the box only, no marker
        blocked = Path(self.tmp.name) / "blocked-stick"
        blocked.mkdir()
        (blocked / "reports").write_text("a file where the folder should be", encoding="utf-8")
        self.config.stick_finder = lambda: blocked
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
        body = await r.json()
        self.assertEqual((r.status, body["saved_to"]), (200, ["box"]))
        self.assertFalse((root / body["id"] / feedback_store.MARKER).exists())
        # a lookup that breaks never loses the box copy
        def broken() -> Path:
            raise RuntimeError("findmnt exploded")
        self.config.stick_finder = broken
        r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
        self.assertEqual((r.status, (await r.json())["saved_to"]), (200, ["box"]))
        self.assertEqual(len(self.items()), 3)

    def test_find_stick_by_label_then_media(self) -> None:
        stick = Path(self.tmp.name) / "label-mount"
        stick.mkdir()
        mounted = lambda path: Path(path) == stick                # noqa: E731  (only the fake stick is "mounted")
        with mock.patch.object(feedback_store, "label_mounts", return_value=[Path(self.tmp.name) / "gone", stick]), \
                mock.patch.object(feedback_store.os.path, "ismount", side_effect=mounted), \
                mock.patch.dict(os.environ, {"USER": "nobody-sf-test-user"}):
            self.assertEqual(feedback_store.find_stick(), stick)
        with mock.patch.object(feedback_store, "label_mounts", return_value=[]), \
                mock.patch.dict(os.environ, {"USER": "nobody-sf-test-user"}):
            self.assertIsNone(feedback_store.find_stick())       # no /media/nobody-sf-test-user/SPRINTFORGE

    def test_find_stick_under_run_media_then_media(self) -> None:
        """Ubuntu 26.04 mounts the stick under /run/media/$USER, older releases under /media/$USER (VM test
        2026-10-15): the label first, then both, each only when it is a mount point."""
        user = "nobody-sf-test-user"
        run_media, media = Path(self.tmp.name) / "run-media", Path(self.tmp.name) / "media"
        for base in (run_media, media):
            (base / user / "SPRINTFORGE").mkdir(parents=True)
        by_label = Path(self.tmp.name) / "by-label"
        by_label.mkdir()
        real_path = feedback_store.Path
        redirect = {"/run/media": run_media, "/media": media}

        def fake_path(*parts: object) -> Path:                    # the two automount roots go into the temp folder
            joined = real_path(*parts)
            return redirect.get(joined.as_posix(), joined)

        def find(mounted: set, labels: list) -> Path | None:
            with mock.patch.object(feedback_store, "label_mounts", return_value=labels), \
                    mock.patch.object(feedback_store, "Path", side_effect=fake_path), \
                    mock.patch.object(feedback_store.os.path, "ismount", side_effect=lambda p: Path(p) in mounted), \
                    mock.patch.dict(os.environ, {"USER": user}):
                return feedback_store.find_stick()
        both = {run_media / user / "SPRINTFORGE", media / user / "SPRINTFORGE"}
        self.assertEqual(find(both, []), run_media / user / "SPRINTFORGE")           # 26.04 first
        self.assertEqual(find({media / user / "SPRINTFORGE"}, []), media / user / "SPRINTFORGE")
        self.assertEqual(find(both | {by_label}, [by_label]), by_label)             # the label before either
        self.assertIsNone(find(set(), []))                                           # both folders exist, none mounted

    def test_find_stick_ignores_a_folder_that_is_not_a_mount(self) -> None:
        """Security review 6: a leftover empty folder (by label result or at /media/$USER/SPRINTFORGE) is not a stick."""
        leftover = Path(self.tmp.name) / "SPRINTFORGE"
        leftover.mkdir()
        with mock.patch.object(feedback_store, "label_mounts", return_value=[leftover]), \
                mock.patch.dict(os.environ, {"USER": "nobody-sf-test-user"}):
            self.assertFalse(os.path.ismount(leftover))
            self.assertIsNone(feedback_store.find_stick())
        media = Path(self.tmp.name) / "media"
        (media / "nobody-sf-test-user" / "SPRINTFORGE").mkdir(parents=True)
        real_path = feedback_store.Path

        def fake_path(*parts: object) -> Path:                    # /media/... is redirected into the temp folder
            joined = real_path(*parts)
            return media if str(joined) in ("/media", "\\media") else joined
        with mock.patch.object(feedback_store, "label_mounts", return_value=[]), \
                mock.patch.object(feedback_store, "Path", side_effect=fake_path), \
                mock.patch.dict(os.environ, {"USER": "nobody-sf-test-user"}):
            self.assertIsNone(feedback_store.find_stick())       # the folder is there, but it is not a mount point
            with mock.patch.object(feedback_store.os.path, "ismount", return_value=True):
                self.assertEqual(feedback_store.find_stick(), media / "nobody-sf-test-user" / "SPRINTFORGE")

    async def test_feedback_size_and_type_limits(self) -> None:
        self.feedback_on()
        cases = [
            (self.feedback_body(text="x" * (edge.FEEDBACK_TEXT_MAX + 1)), 400),
            (self.feedback_body(text=42), 400),
            (self.feedback_body(category="praise"), 400),
            (self.feedback_body(category=...), 400),
            (self.feedback_body(view="admin"), 400),
            (self.feedback_body(view=...), 400),
            (self.feedback_body(screenshot_png="not base64!!"), 400),
            (self.feedback_body(screenshot_png=12), 400),
            (self.feedback_body(screenshot_png=base64.b64encode(b"\xff\xd8\xff\xe0JFIF" + b"\0" * 64).decode()), 400),
            (self.feedback_body(context="#/student"), 400),
            (self.feedback_body(context={"client_log": ["e" * edge.FEEDBACK_CONTEXT_MAX]}), 413),
            (self.feedback_body(text="   ", screenshot_png=...), 400),
            ([1, 2, 3], 400),
        ]
        for body, status in cases:
            r = await self.client.post("/__sf/feedback", json=body, headers=POST)
            self.assertEqual(r.status, status, str(body)[:120])
            self.assertIs((await r.json())["ok"], False)
        r = await self.client.post("/__sf/feedback", data=b"{not json", headers={**POST, "Content-Type": "application/json"})
        self.assertEqual(r.status, 400)
        r = await self.client.post("/__sf/feedback", data=json.dumps(self.feedback_body()), headers={**POST, "Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)
        with mock.patch.object(edge, "FEEDBACK_PNG_MAX", 512):     # decoded size, checked apart from the body cap
            r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
            self.assertEqual(r.status, 413)
        self.assertEqual(self.items(), [])                          # nothing refused was written
        # the limits themselves pass: 5000 characters, a context just under 64 KB
        ok = self.feedback_body(text="y" * edge.FEEDBACK_TEXT_MAX, context={"client_log": ["e" * (edge.FEEDBACK_CONTEXT_MAX - 100)]})
        self.assertEqual((await self.client.post("/__sf/feedback", json=ok, headers=POST)).status, 200)
        self.assertEqual(len(self.items()), 1)

    async def test_feedback_body_over_12_mb_refused(self) -> None:
        self.feedback_on()
        big = json.dumps(self.feedback_body(text="", screenshot_png="A" * edge.FEEDBACK_MAX_BODY)).encode()
        try:
            r = await self.client.post("/__sf/feedback", data=big, headers={**POST, "Content-Type": "application/json"})
            self.assertEqual(r.status, 413)
        except Exception as exc:   # the edge may close the connection before the client finishes sending
            self.assertIn(type(exc).__name__, ("ClientOSError", "ServerDisconnectedError", "ClientPayloadError"))

        async def chunks():                                          # chunked: no Content-Length to refuse early
            for start in range(0, len(big), 1024 * 1024):
                yield big[start:start + 1024 * 1024]
        try:
            r = await self.client.post("/__sf/feedback", data=chunks(), headers={**POST, "Content-Type": "application/json"})
            self.assertEqual(r.status, 413)
        except Exception as exc:
            self.assertIn(type(exc).__name__, ("ClientOSError", "ServerDisconnectedError", "ClientPayloadError"))
        self.assertEqual(self.items(), [])

    async def test_feedback_rate_limit(self) -> None:
        self.feedback_on()
        with mock.patch.object(edge, "FEEDBACK_PER_HOUR", 3):
            for _ in range(3):
                self.assertEqual((await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)).status, 200)
            r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
            self.assertEqual(r.status, 429)
            self.assertGreater(int(r.headers["Retry-After"]), 3500)
            self.assertEqual(len(self.items()), 3)
            # refused requests take no slot; an hour later there is room again
            times = self.config._feedback_times
            times[0] -= edge.FEEDBACK_WINDOW_S + 1
            self.assertEqual((await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)).status, 200)
            self.assertEqual((await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)).status, 429)
        self.assertEqual(edge.FEEDBACK_PER_HOUR, 60)

    async def test_feedback_never_logged(self) -> None:
        self.feedback_on()
        b64 = base64.b64encode(PNG).decode("ascii")
        with self.assertLogs("sf.edge", level="INFO") as logs:
            r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
            self.assertEqual(r.status, 200)
            await self.client.post("/__sf/feedback", json=self.feedback_body(category="nope"), headers=POST)
        text = "\n".join(logs.output)
        for secret in (FEEDBACK_TEXT, "TESTER-FEEDBACK", b64[:24], "#/student"):
            self.assertNotIn(secret, text)
        self.assertIn("POST /__sf/feedback 200", text)
        self.assertIn("POST /__sf/feedback 400", text)

    # ---------------------------------------------------------------- Save to USB (contract 10g)
    BUNDLE = "sfbox-20261015-120000-collect"
    SFCTL_OUTPUT = "  Diagnostic bundle: /home/a-team-user/sprintforge/diag/pending/x\n"   # must never reach a log

    def usb_on(self, stick: Path | None, sfctl: bool = True, waiting: int = 2) -> Path:
        """Feedback on (the same gate), a fake SF_HOME with or without bin/sfctl, and `waiting` feedback items."""
        self.feedback_on(stick=stick)
        home = Path(self.tmp.name) / "sf_home"
        (home / "bin").mkdir(parents=True, exist_ok=True)
        if sfctl:
            (home / "bin" / "sfctl").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (home / "bin" / "sfctl").chmod(0o755)
        self.config.sf_home = home
        for n in range(waiting):
            feedback_store.write_box(self.feedback_dir, {"text": f"item {n}", "category": "bug", "view": "student"}, PNG)
        self.calls = []
        flush = mock.patch.object(usb_save, "flush_disks")
        self.flushed = flush.start()
        self.addCleanup(flush.stop)
        return home

    def fake_sfctl(self, code: int | None, stick: Path | None = None):
        """Acts like sfsetup's collect: a bundle in diag/pending, and on exit 0 the waiting items on the stick."""
        def runner(argv: list[str], timeout_s: float) -> int | None:
            self.calls.append((argv, timeout_s))
            if code is not None and code in (0, 5):
                bundle = self.config.sf_home / "diag" / "pending" / self.BUNDLE
                bundle.mkdir(parents=True, exist_ok=True)
                (bundle / "summary.json").write_text("{}", encoding="utf-8")
                if code == 0 and stick is not None:
                    for item in usb_save.waiting_feedback(self.feedback_dir):
                        feedback_store.copy_to_stick(item, stick)
            return code
        return runner

    async def save_usb(self) -> tuple[int, dict]:
        r = await self.client.post("/__sf/save-to-usb", headers=POST)
        return r.status, await r.json()

    async def test_save_to_usb_gating(self) -> None:
        self.assertEqual((await self.client.post("/__sf/save-to-usb", headers=POST)).status, 404)   # feedback off
        self.usb_on(stick=None)
        self.config.collect_runner = self.fake_sfctl(0)
        for headers in ({}, {"X-SprintForge": "0"}, {"X-SprintForge": "launcher"}):
            self.assertEqual((await self.client.post("/__sf/save-to-usb", headers=headers)).status, 403, headers)
        r = await self.client.get("/__sf/save-to-usb")
        self.assertEqual((r.status, r.headers.get("Allow")), (405, "POST"))
        self.assertEqual((await self.client.put("/__sf/save-to-usb", headers=POST)).status, 405)
        self.config.feedback = False                                   # SF_FEEDBACK=0
        self.assertEqual((await self.client.post("/__sf/save-to-usb", headers=POST)).status, 404)
        self.assertEqual(self.calls, [])
        self.assertEqual([s for s in self.backend_seen + self.gateway_seen if s["path"] != "/health"], [])

    async def test_save_to_usb_with_the_stick(self) -> None:
        stick = Path(self.tmp.name) / "fake-stick"
        stick.mkdir()
        home = self.usb_on(stick=stick)
        self.config.collect_runner = self.fake_sfctl(0, stick)
        with self.assertLogs("sf.edge", level="INFO") as logs:
            status, body = await self.save_usb()
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"ok", "stick", "bundle", "feedback_copied", "message"})
        self.assertEqual(body, {"ok": True, "stick": True, "bundle": self.BUNDLE, "feedback_copied": 2,
                                "message": "Saved to the USB stick. You can eject it now."})
        self.assertEqual(self.calls, [([str(home / "bin" / "sfctl"), "collect", "--reason", "save-to-usb"], 180.0)])
        self.assertEqual(self.flushed.call_count, 1)                   # os.sync() after the copy
        self.assertEqual(len(list((stick / "reports" / "feedback").iterdir())), 2)
        text = "\n".join(logs.output)
        self.assertNotIn("a-team-user", text)                          # sfctl's output is never logged
        self.assertIn("POST /__sf/save-to-usb 200", text)
        # a second press with nothing new: still on the stick, nothing more to copy
        status, body = await self.save_usb()
        self.assertEqual((status, body["stick"], body["feedback_copied"]), (200, True, 0))

    async def test_save_to_usb_without_the_stick(self) -> None:
        self.usb_on(stick=None)
        self.config.collect_runner = self.fake_sfctl(5)                 # sfsetup's collect: saved on the box only
        status, body = await self.save_usb()
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True, "stick": False, "bundle": self.BUNDLE, "feedback_copied": 0,
                                "message": "The USB stick is not plugged in. Everything is safe on the box; plug "
                                           "the stick in and press Save to USB again."})
        self.assertEqual(len(usb_save.waiting_feedback(self.feedback_dir)), 2)   # still waiting, nothing lost
        # no sfctl and no stick: the same answer, without a bundle
        (self.config.sf_home / "bin" / "sfctl").unlink()
        status, body = await self.save_usb()
        self.assertEqual((status, body["ok"], body["stick"], body["bundle"], body["message"]),
                         (200, True, False, None, usb_save.NO_STICK))
        self.assertEqual(self.flushed.call_count, 2)

    async def test_save_to_usb_falls_back_to_the_feedback_copy(self) -> None:
        stick = Path(self.tmp.name) / "fake-stick"
        stick.mkdir()
        self.usb_on(stick=stick, sfctl=False)                           # no $SF_HOME/bin/sfctl
        self.config.collect_runner = self.fake_sfctl(0, stick)
        status, body = await self.save_usb()
        self.assertEqual(self.calls, [])                                # nothing to run
        self.assertEqual(body, {"ok": True, "stick": True, "bundle": None, "feedback_copied": 2, "message": usb_save.SAVED})
        self.assertEqual(usb_save.waiting_feedback(self.feedback_dir), [])
        copied = sorted(p.name for p in (stick / "reports" / "feedback").iterdir())
        self.assertEqual(copied, sorted(p.name for p in self.items()))
        # sfctl that fails (an older sfctl without --reason exits 2) or times out: the same fallback
        (self.config.sf_home / "bin" / "sfctl").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
        (self.config.sf_home / "bin" / "sfctl").chmod(0o755)
        for code in (2, 1, None):
            feedback_store.write_box(self.feedback_dir, {"text": "new", "category": "idea", "view": "student"}, None)
            self.config.collect_runner = self.fake_sfctl(code, stick)
            status, body = await self.save_usb()
            self.assertEqual((status, body["ok"], body["stick"], body["feedback_copied"], body["bundle"]),
                             (200, True, True, 1, None), code)
        self.assertEqual(len(self.calls), 3)
        # a stick that cannot take the copy: not finished, everything still waits on the box
        blocked = Path(self.tmp.name) / "blocked-stick"
        blocked.mkdir()
        (blocked / "reports").write_text("a file where the folder should be", encoding="utf-8")
        self.config.stick_finder = lambda: blocked
        feedback_store.write_box(self.feedback_dir, {"text": "late", "category": "bug", "view": "student"}, None)
        self.config.collect_runner = self.fake_sfctl(None)
        status, body = await self.save_usb()
        self.assertEqual((status, body["ok"], body["stick"], body["feedback_copied"], body["message"]),
                         (200, False, False, 0, usb_save.NOT_FINISHED))
        self.assertEqual(len(usb_save.waiting_feedback(self.feedback_dir)), 1)

    async def test_save_to_usb_one_at_a_time(self) -> None:
        self.usb_on(stick=None)
        entered, release = threading.Event(), threading.Event()

        def slow(argv: list[str], timeout_s: float) -> int | None:
            entered.set()
            release.wait(10)
            return 5
        self.config.collect_runner = slow
        first = asyncio.ensure_future(self.client.post("/__sf/save-to-usb", headers=POST))
        for _ in range(200):
            if entered.is_set():
                break
            await asyncio.sleep(0.02)
        self.assertTrue(entered.is_set())
        r = await self.client.post("/__sf/save-to-usb", headers=POST)
        self.assertEqual(r.status, 409)
        self.assertIn("already running", (await r.json())["error"])
        release.set()
        self.assertEqual((await first).status, 200)
        self.assertEqual((await self.client.post("/__sf/save-to-usb", headers=POST)).status, 200)   # free again

    def test_run_collect_timeout_and_exit_codes(self) -> None:
        started = time.monotonic()
        self.assertIsNone(usb_save.run_collect([sys.executable, "-c", "import time; time.sleep(30)"], 0.5))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(usb_save.run_collect([sys.executable, "-c", "print('bundle'); raise SystemExit(5)"], 20), 5)
        self.assertEqual(usb_save.run_collect([str(Path(self.tmp.name) / "no-such-sfctl")], 5), 127)

    def test_run_collect_discards_output(self) -> None:
        """Security review 2: the collector's output is never buffered (DEVNULL), even when it is large."""
        with mock.patch.object(usb_save.subprocess, "Popen", wraps=usb_save.subprocess.Popen) as popen:
            code = usb_save.run_collect([sys.executable, "-c", "import sys; sys.stdout.write('x' * 8_000_000); "
                                         "sys.stderr.write('y' * 2_000_000)"], 60)
        self.assertEqual(code, 0)
        kwargs = popen.call_args.kwargs
        self.assertEqual((kwargs["stdout"], kwargs["stderr"], kwargs["stdin"]),
                         (usb_save.subprocess.DEVNULL,) * 3)
        self.assertIs(kwargs["start_new_session"], os.name == "posix")

    @unittest.skipUnless(sys.platform.startswith("linux"), "process sessions and /proc are Linux")
    def test_run_collect_timeout_kills_the_whole_session(self) -> None:
        """Security review 3: a grandchild that left the process group (same session) dies with the collector."""
        pidfile = Path(self.tmp.name) / "grandchild.pid"
        script = ("import os, subprocess, sys, time\n"
                  "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], preexec_fn=os.setpgrp)\n"
                  f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
                  "time.sleep(60)\n")
        started = time.monotonic()
        self.assertIsNone(usb_save.run_collect([sys.executable, "-c", script], 2.0))
        self.assertLess(time.monotonic() - started, 2.0 + usb_save.REAP_WAIT_S + 2)
        pid = int(pidfile.read_text())

        def alive() -> bool:
            try:
                state = Path(f"/proc/{pid}/stat").read_bytes()
            except OSError:
                return False
            return state[state.rfind(b")") + 2:].split()[0] != b"Z"
        for _ in range(60):
            if not alive():
                break
            time.sleep(0.05)
        self.assertFalse(alive(), "the grandchild in its own process group survived the timeout")

    def test_copy_to_stick_verifies_and_never_touches_other_staging(self) -> None:
        """Security review 4 and 5: unique staging per call, another call's staging left alone, and an existing
        destination is checked by size before the marker, never trusted."""
        root = Path(self.tmp.name) / "box-feedback"
        stick = Path(self.tmp.name) / "stick"
        item_id, item = feedback_store.write_box(root, {"text": "t", "category": "bug", "view": "student"}, PNG)
        target_root = stick / "reports" / "feedback"
        target_root.mkdir(parents=True)
        others = [target_root / f".{item_id}.partial", target_root / f".{item_id}.partial-999-abcdef01"]
        for other in others:                                       # another copy in flight, and an old leftover
            other.mkdir()
            (other / "feedback.json").write_text("someone else's", encoding="utf-8")
        target = target_root / item_id
        target.mkdir()                                             # an interrupted earlier copy: truncated, no PNG
        (target / "feedback.json").write_bytes((item / "feedback.json").read_bytes()[:5])
        self.assertTrue(feedback_store.copy_to_stick(item, stick))
        self.assertEqual((target / "feedback.json").read_bytes(), (item / "feedback.json").read_bytes())
        self.assertEqual((target / "screenshot.png").read_bytes(), PNG)
        self.assertTrue((item / feedback_store.MARKER).is_file())
        for other in others:
            self.assertEqual((other / "feedback.json").read_text(encoding="utf-8"), "someone else's")
        leftovers = [p.name for p in target_root.iterdir() if p.name.startswith(".") and p not in others]
        self.assertEqual(leftovers, [])                            # this call cleaned up only its own staging
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["feedback.json", "screenshot.png"])
        # a destination that cannot be completed: no marker
        item2_id, item2 = feedback_store.write_box(root, {"text": "u", "category": "bug", "view": "student"}, PNG)
        (target_root / item2_id).write_text("a file where the folder should be", encoding="utf-8")
        self.assertFalse(feedback_store.copy_to_stick(item2, stick))
        self.assertFalse((item2 / feedback_store.MARKER).exists())
        # two copies of the same item at once: both end verified, neither breaks the other
        item3_id, item3 = feedback_store.write_box(root, {"text": "v", "category": "bug", "view": "student"}, PNG)
        results = []
        threads = [threading.Thread(target=lambda: results.append(feedback_store.copy_to_stick(item3, stick)))
                   for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(results, [True] * 4)
        self.assertEqual((target_root / item3_id / "screenshot.png").read_bytes(), PNG)

    async def test_feedback_refuses_deep_json_and_invalid_unicode(self) -> None:
        """Security review 7: controlled 400s before any slot is taken or any file is made."""
        self.feedback_on()

        def nested(levels: int) -> object:
            value: object = "leaf"
            for _ in range(levels):
                value = {"n": value}
            return value
        raw_bodies = [
            json.dumps(self.feedback_body(context={"deep": nested(40)})).encode(),           # deeper than 32
            json.dumps(self.feedback_body(context="DEEP")).replace(                         # past the recursion limit
                '"DEEP"', '{"deep":' + '{"n":' * 3000 + '"leaf"' + '}' * 3001).encode(),
            json.dumps(self.feedback_body(context={"many": [[] for _ in range(5000)]})).encode(),
            json.dumps(self.feedback_body(text="lone \ud800 surrogate")).encode(),           # escaped as \ud800
            json.dumps(self.feedback_body(context={"route": "#/x\udfff"})).encode(),
            json.dumps(self.feedback_body(context={"\udc80key": 1})).encode(),
            b'{"text": "bad \xff byte", "category": "bug", "view": "student"}',             # not UTF-8
        ]
        for raw in raw_bodies:
            r = await self.client.post("/__sf/feedback", data=raw, headers={**POST, "Content-Type": "application/json"})
            self.assertEqual(r.status, 400, raw[:80])
            self.assertIs((await r.json())["ok"], False)
        self.assertEqual(self.items(), [])
        self.assertEqual(len(self.config._feedback_times), 0)          # no hourly slot was used
        # brackets inside strings do not count, and a sensible depth still passes
        ok = self.feedback_body(text="[[[[" * 40, context={"deep": nested(25)})
        self.assertEqual((await self.client.post("/__sf/feedback", json=ok, headers=POST)).status, 200)

    async def slow_upload(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Headers and the start of a body that never finishes."""
        port = self.client.server.port
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        head = (f"POST /__sf/feedback HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
                f"X-SprintForge: 1\r\nContent-Length: 1000000\r\n\r\n")
        writer.write(head.encode("ascii") + b'{"text": "')
        await writer.drain()
        return reader, writer

    async def test_feedback_uploads_bounded_and_read_deadline(self) -> None:
        """Security review 1: at most two bodies are read at once (a third gets 429 at once), and a body that
        does not arrive within the deadline gets 408."""
        self.feedback_on()
        with mock.patch.object(edge, "FEEDBACK_READ_S", 1.5):
            slow = [await self.slow_upload() for _ in range(edge.FEEDBACK_CONCURRENT)]
            for _ in range(100):
                if self.config._feedback_uploads == edge.FEEDBACK_CONCURRENT:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(self.config._feedback_uploads, edge.FEEDBACK_CONCURRENT)
            started = time.monotonic()
            r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
            self.assertEqual(r.status, 429)
            self.assertLess(time.monotonic() - started, 1.0)              # refused before any body was read
            for reader, writer in slow:
                status = int((await asyncio.wait_for(reader.readline(), 10)).split()[1])
                self.assertEqual(status, 408)
                writer.close()
            self.assertEqual(self.config._feedback_uploads, 0)
            r = await self.client.post("/__sf/feedback", json=self.feedback_body(), headers=POST)
            self.assertEqual(r.status, 200)
        self.assertEqual(len(self.items()), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
