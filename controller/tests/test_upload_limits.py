"""One size limit per file upload, the same in the page, the edge and the gateway (controller/upload_limits.py).

    py -3.12 controller/tests/test_upload_limits.py

  * the page's table (upstream/web/src/sprintforge/uploads.js) holds the numbers and sentences of the Python table;
  * the gateway's own checks refuse one byte over each limit with that sentence, and do not call a file at the
    limit too large;
  * the edge refuses one byte over with 413, the same sentence, as JSON, and forwards nothing; a file at the
    limit goes through; a chunked body with no length up front is cut off the same way; any other body over the
    edge's own 100 MB gets a plain sentence too, not the web library's text.

Invented data only.
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, SFTestCase, make_root  # noqa: E402

import edge  # noqa: E402
import identity  # noqa: E402
import question_list  # noqa: E402
import upload_limits  # noqa: E402
from catalog import Catalog  # noqa: E402
from test_edge import POST, TOKEN, stub_app  # noqa: E402

LIMITS = {limit.key: limit for limit in upload_limits.LIMITS}


class TableTests(SFTestCase):
    def test_the_page_holds_the_same_numbers_and_sentences(self):
        source = (ROOT / "upstream" / "web" / "src" / "sprintforge" / "uploads.js").read_text(encoding="utf-8")
        rows = re.findall(r"^  (\w+): \{ bytes: (\d+), message: '([^']+)' \},?$", source, re.M)
        self.assertEqual([(key, int(size), message) for key, size, message in rows],
                         [(limit.key, limit.bytes, limit.message) for limit in upload_limits.LIMITS])
        self.assertEqual(len(rows), 6)

    def test_find(self):
        self.assertEqual(upload_limits.find("/catalog/roster/upload").bytes, 5_000_000)
        self.assertEqual(upload_limits.find("/catalog/avatar/upload", "photo").bytes, 15_000_000)
        self.assertEqual(upload_limits.find("/catalog/avatar/upload", "voice").bytes, 25_000_000)
        self.assertEqual(upload_limits.find("/catalog/avatar/upload", "other").bytes, 25_000_000)   # the gateway refuses the part
        self.assertIsNone(upload_limits.find("/interview/bank"))
        self.assertIsNone(upload_limits.find("/catalog/roster"))

    def test_a_spoken_answer_has_the_gateways_own_limit(self):
        """The student's recording (sprint 4 package G2): not a professor's file upload, so not in the page table."""
        limit = upload_limits.find("/interview/answer_audio")
        self.assertIs(limit, upload_limits.SPOKEN_ANSWER)
        self.assertEqual((limit.bytes, limit.message), (30 * 1024 * 1024, "The answer recording exceeds the 30 MB limit."))
        self.assertNotIn(limit, upload_limits.LIMITS)
        source = (ROOT / "controller" / "gateway.py").read_text(encoding="utf-8")
        self.assertIn("if length > upload_limits.SPOKEN_ANSWER.bytes:", source)
        self.assertIn("raise ValueError(upload_limits.SPOKEN_ANSWER.message)", source)

    def test_the_gateways_own_checks_use_these_limits(self):
        root = make_root(self.tmp)
        catalog = Catalog(root, lambda *args: None)
        lists = identity.ClassLists(root)
        avatar = catalog.create_avatar({"consent": True, "name": "Invented Avatar", "kind": "pixel"})["id"]
        checks = {
            "roster": lambda data: lists.import_csv("cis-999", "list.csv", data),
            "questionList": lambda data: question_list.parse("list.txt", data),
            "material": lambda data: catalog.store_material("cis-999", "oral", "notes.txt", data),
            "background": lambda data: catalog.create_background("Invented room", data),
            "avatarPhoto": lambda data: catalog.store_avatar_file(avatar, "photo", data, "image/jpeg"),
            "avatarVoice": lambda data: catalog.store_avatar_file(avatar, "voice", data, "audio/webm"),
        }
        self.assertEqual(set(checks), set(LIMITS))
        for key, check in checks.items():
            limit = LIMITS[key]
            with self.assertRaises(ValueError) as refused:
                check(b"x" * (limit.bytes + 1))
            self.assertEqual(str(refused.exception), limit.message, key)
            try:                                                           # exactly at the limit: not "too large"
                check(b"x" * limit.bytes)
            except ValueError as other:
                self.assertNotIn("too large", str(other), key)


class EdgeLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        asyncio.get_running_loop().set_debug(False)
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dist = root / "dist"
        self.dist.mkdir()
        (self.dist / "index.html").write_text("<!doctype html><title>SprintForge</title>", encoding="utf-8")
        self.token_file = root / "prof-token"
        self.token_file.write_text(TOKEN + "\n", encoding="utf-8")
        self.seen: list = []
        self.gateway = TestServer(stub_app("gateway", self.seen), host="127.0.0.1")
        await self.gateway.start_server()
        self.cookie = {"Cookie": f"sf_prof={edge.cookie_value(TOKEN)}"}
        self.clients: list[TestClient] = []
        self.client = await self.edge_client()

    async def edge_client(self) -> TestClient:
        config = edge.EdgeConfig(dist=self.dist, gateway_url=str(self.gateway.make_url("")).rstrip("/"), token_file=self.token_file)
        client = TestClient(TestServer(edge.create_app(config), host="127.0.0.1"))
        await client.start_server()
        self.clients.append(client)
        return client

    async def asyncTearDown(self) -> None:
        for client in self.clients:
            await client.close()
        await self.gateway.close()
        self.tmp.cleanup()

    async def send(self, path: str, data, client: TestClient | None = None):
        if isinstance(data, bytes):
            data = io.BytesIO(data)                                        # sent with its length, like a browser's File
        r = await (client or self.client).post(path, data=data, headers={**POST, **self.cookie, "Content-Type": "application/octet-stream"})
        text = await r.text()
        self.assertEqual(r.headers["Content-Type"].split(";")[0], "application/json", text[:120])   # never the library's plain text
        return r.status, json.loads(text)

    async def test_one_byte_over_is_refused_with_the_gateways_sentence_and_nothing_is_forwarded(self) -> None:
        for limit in upload_limits.LIMITS:
            path = "/gw" + limit.path + (f"?part={limit.part}" if limit.part else "?course=x")
            status, body = await self.send(path, b"x" * (limit.bytes + 1))
            self.assertEqual((status, body), (413, {"ok": False, "error": limit.message}), limit.key)
        self.assertEqual(self.seen, [])

    async def test_a_file_at_its_limit_goes_through(self) -> None:
        for key in ("roster", "avatarPhoto"):
            limit = LIMITS[key]
            status, _ = await self.send("/gw" + limit.path + (f"?part={limit.part}" if limit.part else ""), b"x" * limit.bytes)
            self.assertEqual(status, 200, key)
            self.assertEqual((self.seen[-1]["path"], self.seen[-1]["len"]), (limit.path, limit.bytes))

    async def test_a_chunked_body_with_no_length_is_cut_off_at_the_same_limit(self) -> None:
        limit = LIMITS["roster"]

        async def pieces():
            for _ in range(6):
                yield b"x" * 1_000_000

        status, body = await self.send("/gw" + limit.path, pieces())
        self.assertEqual((status, body["error"]), (413, limit.message))
        self.assertEqual(self.seen, [])

    async def test_any_other_body_over_the_edges_own_limit_gets_a_plain_sentence(self) -> None:
        self.assertEqual(edge.MAX_BODY, 100 * 1024 * 1024)
        with mock.patch.object(edge, "MAX_BODY", 1024 * 1024):             # the same code path with a megabyte, not 100
            client = await self.edge_client()
            for data in (b"x" * (1024 * 1024 + 1), self.chunks()):         # with a length, and chunked
                status, body = await self.send("/gw/interview/bank", data, client)
                self.assertEqual((status, body), (413, {"ok": False, "error": "That upload is larger than 100 MB, the most this "
                                                                              "server accepts."}))
            status, _ = await self.send("/gw/interview/bank", b"x" * 1024, client)
            self.assertEqual(status, 200)
        self.assertEqual(len(self.seen), 1)

    async def test_a_spoken_answer_claiming_more_than_its_limit_is_refused_before_its_body_is_read(self) -> None:
        """A fake Content-Length over 30 MiB with a four-byte body: the edge answers 413 at once, forwarding nothing."""
        limit = upload_limits.SPOKEN_ANSWER
        reader, writer = await asyncio.open_connection("127.0.0.1", self.client.server.port)
        try:
            writer.write((f"POST /gw/interview/answer_audio?session_id=invented HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                          f"X-SprintForge: 1\r\nContent-Type: application/octet-stream\r\n"
                          f"Content-Length: {limit.bytes + 1}\r\n\r\n").encode("ascii") + b"RIFF")
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            length = int(re.search(rb"(?i)\r\ncontent-length: *(\d+)", head).group(1))
            body = json.loads(await asyncio.wait_for(reader.readexactly(length), 10))
        finally:
            writer.close()
        self.assertEqual(int(head.split(b" ", 2)[1]), 413)
        self.assertEqual(body, {"ok": False, "error": limit.message})
        self.assertEqual(self.seen, [])

    async def test_a_spoken_answer_is_cut_at_its_limit_and_one_at_the_limit_goes_through(self) -> None:
        small = upload_limits.Limit("answerAudio", "/interview/answer_audio", "", 1000, upload_limits.SPOKEN_ANSWER.message)
        with mock.patch.object(upload_limits, "SPOKEN_ANSWER", small):    # the same code path with 1000 bytes, not 30 MiB
            status, body = await self.send("/gw/interview/answer_audio?session_id=invented", b"x" * 1001)
            self.assertEqual((status, body), (413, {"ok": False, "error": small.message}))
            self.assertEqual(self.seen, [])
            status, _ = await self.send("/gw/interview/answer_audio?session_id=invented", b"x" * 1000)
        self.assertEqual(status, 200)
        self.assertEqual((self.seen[-1]["path"], self.seen[-1]["len"]), ("/interview/answer_audio", 1000))

    async def test_a_chunked_spoken_answer_over_its_limit_gets_413_before_its_final_chunk(self) -> None:
        """Codex council finding 7: a chunked upload has no length up front, and the edge used to read the whole body
        (up to its 100 MB global limit) before checking the route's 30 MiB. Now the cap is enforced while reading: the
        edge answers 413 as soon as the body passes 30 MiB, while the client has not sent the last chunk yet."""
        limit = upload_limits.SPOKEN_ANSWER
        piece = b"x" * (1024 * 1024)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.client.server.port)
        sent = 0
        try:
            writer.write(b"POST /gw/interview/answer_audio?session_id=invented HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                         b"X-SprintForge: 1\r\nContent-Type: application/octet-stream\r\n"
                         b"Transfer-Encoding: chunked\r\n\r\n")
            try:
                while sent <= limit.bytes:               # one chunk past the limit, and never the final 0-length chunk
                    writer.write(f"{len(piece):x}\r\n".encode("ascii") + piece + b"\r\n")
                    await writer.drain()
                    sent += len(piece)
            except (ConnectionResetError, BrokenPipeError):  # the edge may stop reading once it has answered
                pass
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            length = int(re.search(rb"(?i)\r\ncontent-length: *(\d+)", head).group(1))
            body = json.loads(await asyncio.wait_for(reader.readexactly(length), 10))
        finally:
            writer.close()
        self.assertEqual(int(head.split(b" ", 2)[1]), 413)
        self.assertEqual(body, {"ok": False, "error": limit.message})
        self.assertEqual(self.seen, [])

    async def test_a_chunked_spoken_answer_at_its_limit_goes_through(self) -> None:
        small = upload_limits.Limit("answerAudio", "/interview/answer_audio", "", 1000, upload_limits.SPOKEN_ANSWER.message)

        async def pieces():
            for _ in range(4):
                yield b"x" * 250

        with mock.patch.object(upload_limits, "SPOKEN_ANSWER", small):
            status, _ = await self.send("/gw/interview/answer_audio?session_id=invented", pieces())
        self.assertEqual(status, 200)
        self.assertEqual((self.seen[-1]["len"], self.seen[-1]["content_length"]), (1000, "1000"))

    @staticmethod
    async def chunks():
        for _ in range(5):
            yield b"x" * 300_000


if __name__ == "__main__":
    unittest.main()
