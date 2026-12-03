"""ChatRoute's local Ollama call skips the proxy on the box, like every other Ollama call (sprint 4 package F4).

    py -3.12 controller/tests/test_model_route_proxy.py

ollama_client opens its requests with an opener that has an empty ProxyHandler when sf_paths.box_like() is true, so
a proxy set in the environment never carries a call to 127.0.0.1:11434 off the machine. ChatRoute's last-resort
call to this machine's Ollama used plain urllib.request.urlopen and so honored any proxy. Nothing here touches the
network: the opener and urlopen are replaced.
"""
from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import SFTestCase  # noqa: E402

import model_route  # noqa: E402
import ollama_client  # noqa: E402

REPLY = {"message": {"content": "Invented reply."}}


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def reply(*args, **kwargs) -> Response:
    return Response(json.dumps(REPLY).encode("utf-8"))


class ChatRouteProxyTests(SFTestCase):
    def route(self) -> model_route.ChatRoute:
        return model_route.ChatRoute(assist=[], local={"name": "laptop", "url": "http://127.0.0.1:11434/api/chat"})

    def test_the_box_opens_the_local_call_without_a_proxy(self):
        opener = mock.Mock()
        opener.open.side_effect = reply
        with mock.patch.object(ollama_client, "box_like", return_value=True), \
                mock.patch.object(urllib.request, "build_opener", return_value=opener) as build, \
                mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("urlopen honors a proxy")):
            payload, host = self.route().chat({"model": "invented"}, timeout=5)
        self.assertEqual((payload, host), (REPLY, "laptop"))
        handlers = build.call_args.args
        self.assertEqual(len(handlers), 1)
        self.assertIsInstance(handlers[0], urllib.request.ProxyHandler)
        self.assertEqual(handlers[0].proxies, {})
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 5)

    def test_the_laptop_keeps_plain_urlopen(self):
        with mock.patch.object(ollama_client, "box_like", return_value=False), \
                mock.patch.object(urllib.request, "build_opener", side_effect=AssertionError("not on the laptop")), \
                mock.patch.object(urllib.request, "urlopen", side_effect=reply) as urlopen:
            payload, host = self.route().chat({"model": "invented"}, timeout=5)
        self.assertEqual((payload, host), (REPLY, "laptop"))
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
