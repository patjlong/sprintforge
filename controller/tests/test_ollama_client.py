"""ollama_client.py and its callers: on the laptop profile every request body is exactly the one each call site
sent before 2026-10-13 (no think field for llama3.2); on every box-like profile (box and laptop8g) models.box.json
applies, no body carries keep_alive or num_ctx and the URL is 11535; per-model router thresholds; a model change
reaches the router, its priors and the moves.

    py -3.12 controller/tests/test_ollama_client.py

No network: every call is captured by a fake route or a patched ollama_client.post/stream.
"""

from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, FakeRoute, FakeSession, SFTestCase  # noqa: E402

import ollama_client  # noqa: E402
from decision import DecisionModel  # noqa: E402

QWEN = "qwen3:4b-instruct-2507-q4_K_M"
MSGS = [{"role": "user", "content": "hi"}]


def bare_gateway():
    import gateway
    gw = gateway.Gateway.__new__(gateway.Gateway)
    gw.session, gw.config, gw.route = FakeSession(), {}, FakeRoute()
    gw.model = ollama_client.live_model()
    gw.decider = DecisionModel(model=gw.model, route=gw.route)
    return gw


def site_bodies() -> dict[str, dict]:
    """The body every Ollama call site sends, captured without a network."""
    import pixel_feedback
    import question_drafts
    import retrieval_agent
    out: dict[str, dict] = {}
    gw = bare_gateway()
    posts: list[tuple[str, dict]] = []

    def fake_post(path, body, timeout):
        posts.append((path, json.loads(json.dumps(body))))
        return {"message": {"content": "ok"}}

    def fake_stream(path, body, timeout):
        posts.append((path, json.loads(json.dumps(body))))
        yield {"message": {"content": "ok"}, "done": True}

    with mock.patch.object(ollama_client, "post", fake_post), mock.patch.object(ollama_client, "stream", fake_stream):
        gw.generate("sys", "user", 60)
        out["generate"] = gw.route.bodies[-1]
        gw.warm_model()
        out["warm"] = posts[-1][1]
        out["warm_chat"] = gw.route.bodies[-1]
        list(gw.stream_ollama(MSGS, "sys"))
        out["stream"] = posts[-1][1]
        gw.ollama(MSGS, "")
        out["finalize"] = posts[-1][1]
    attainment = FakeRoute()
    attainment.chat = lambda body, timeout, assist_timeout=None: (
        attainment.bodies.append(json.loads(json.dumps(body))) or
        ({"message": {"content": json.dumps({"points": [{"index": 0, "status": "unclear", "evidence": "", "reason": ""}], "explanation": "x"})}}, "laptop"))
    shared_route, gw.route = gw.route, attainment
    gw.generate_attainment("sys", json.dumps({"criteria": [{"index": 0, "text": "c"}]}), 900)   # the professor's attainment review
    gw.route = shared_route
    out["attainment"] = attainment.bodies[-1]
    gw.decider.choice("task", "context", {"a": "A", "b": "B"})
    out["decision"] = gw.route.bodies[-1]
    pixel_feedback.interpret("can you make it look more like me", {"style": "gb"}, gw.route)
    out["pixel_feedback"] = gw.route.bodies[-1]
    question_drafts._ask(gw.route, None, [("S1", {"text": "x", "type": "define", "difficulty": "core", "topic": "t", "file": "f",
                                                  "where": "w", "kind": "md", "bold": [], "why": ""})], question_drafts.DEFAULTS)
    out["drafts"] = gw.route.bodies[-1]
    agent_ollama = retrieval_agent.Ollama("http://x", "nomic-embed-text", ollama_client.live_model(), "10m")
    with mock.patch.object(agent_ollama, "_post", lambda path, body, timeout: posts.append((path, body)) or {"embeddings": [[1.0]], "message": {"content": "{}"}}):
        agent_ollama.embed(["a"])
        out["embed"] = posts[-1][1]
        agent_ollama.triage("p")
        out["triage"] = posts[-1][1]
    return out


class LaptopTests(SFTestCase):
    def test_registry_defaults(self):
        self.assertEqual(ollama_client.base_url(), "http://127.0.0.1:11434")
        self.assertEqual(ollama_client.live_model(), "llama3.2:latest")
        self.assertEqual(ollama_client.url("/api/chat"), "http://127.0.0.1:11434/api/chat")
        self.assertEqual(ollama_client.router_thresholds(), {"abstain_below": 0.45, "min_coverage": 0.5})
        self.assertEqual(ollama_client.router_thresholds(QWEN), {"abstain_below": 0.6, "min_coverage": 0.5})
        self.assertEqual(ollama_client.router_thresholds("unknown:tag", {"abstain_below": 0.4}), {"abstain_below": 0.4, "min_coverage": 0.5})

    def test_bodies_match_the_old_ones(self):
        """Each site's pre-2026-10-13 body, written out by hand: the laptop sends no think field to llama3.2."""
        m = "llama3.2:latest"
        bodies = site_bodies()
        self.assertEqual(bodies["generate"], {"model": m, "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "user"}],
                                              "stream": False, "keep_alive": "20m",
                                              "options": {"temperature": 0.3, "num_predict": 60, "num_ctx": 8192}})
        self.assertEqual(bodies["warm"], {"model": m, "keep_alive": "20m"})
        self.assertEqual(bodies["warm_chat"], {"model": m, "messages": [{"role": "user", "content": "Reply with the letter A."}], "stream": False,
                                               "keep_alive": "20m", "options": {"num_predict": 1, "temperature": 0}})
        self.assertEqual(bodies["stream"], {"model": m, "messages": [{"role": "system", "content": "sys"}] + MSGS, "stream": True,
                                            "keep_alive": "20m", "options": {"temperature": 0.5, "num_ctx": 8192}})
        self.assertEqual(bodies["finalize"]["options"], {"temperature": 0.5})
        self.assertNotIn("keep_alive", bodies["finalize"])
        self.assertEqual(set(bodies["finalize"]), {"model", "messages", "stream", "options"})
        attainment = bodies["attainment"]
        self.assertEqual({k: v for k, v in attainment.items() if k not in ("messages", "format")},
                         {"model": m, "stream": False, "keep_alive": "20m",
                          "options": {"temperature": 0, "num_predict": 350, "num_ctx": 8192}})
        self.assertIn("format", attainment)
        decision = bodies["decision"]
        self.assertEqual({k: v for k, v in decision.items() if k != "messages"},
                         {"model": m, "stream": False, "logprobs": True, "top_logprobs": 20, "keep_alive": "20m",
                          "options": {"num_predict": 1, "temperature": 0, "num_ctx": 8192}})
        pixel = bodies["pixel_feedback"]
        self.assertEqual({k: v for k, v in pixel.items() if k not in ("messages", "format")},
                         {"model": m, "stream": False, "keep_alive": "20m",
                          "options": {"temperature": 0, "num_predict": 260, "num_ctx": 4096}})
        self.assertIn("format", pixel)
        drafts = bodies["drafts"]
        self.assertEqual({k: v for k, v in drafts.items() if k not in ("messages", "format")},
                         {"model": m, "stream": False, "keep_alive": "20m",
                          "options": {"temperature": 0.3, "num_predict": 256, "num_ctx": 4096}})
        self.assertEqual(bodies["embed"], {"model": "nomic-embed-text", "input": ["a"], "keep_alive": "10m"})
        self.assertEqual({k: v for k, v in bodies["triage"].items() if k != "messages"},
                         {"model": m, "stream": False, "format": "json", "keep_alive": "10m",
                          "options": {"temperature": 0.1, "num_ctx": 8192}})

    def test_ollama_url_override(self):
        self.set_env(SF_OLLAMA_URL="http://127.0.0.1:12345/")
        self.assertEqual(ollama_client.url("/api/ps"), "http://127.0.0.1:12345/api/ps")
        from model_route import ChatRoute
        self.assertEqual(ChatRoute([]).local, {"name": "laptop", "url": "http://127.0.0.1:12345/api/chat"})

    def test_laptop_llama_never_gets_think(self):
        """The registry's think:false is for the box. A laptop llama3.2 request is its 2026-10-01 body."""
        for site, body in site_bodies().items():
            self.assertNotIn("think", body, site)
        self.assertNotIn("think", ollama_client.chat_body(MSGS))
        self.assertNotIn("think", ollama_client.generate_body("hi"))
        self.assertIs(ollama_client.chat_body(MSGS, think=False)["think"], False)   # a caller can still ask
        self.assertNotIn("think", ollama_client.chat_body(MSGS, think=None))
        self.assertFalse(ollama_client.thinking_capable())

    def test_laptop_think_follows_a_thinking_models_list(self):
        registry = json.loads((ROOT / "config" / "models.json").read_text(encoding="utf-8"))
        registry["thinking_models"] = [QWEN]
        path = self.tmp / "models.json"
        path.write_text(json.dumps(registry), encoding="utf-8")
        self.set_env(SF_MODELS_JSON=str(path))
        self.assertIs(ollama_client.chat_body(MSGS, model=QWEN)["think"], False)
        self.assertNotIn("think", ollama_client.chat_body(MSGS))   # the live model, llama3.2, is not listed
        self.assertTrue(ollama_client.thinking_capable(QWEN))

    def test_laptop_does_not_read_the_box_file(self):
        self.assertEqual(ollama_client.base_url(), "http://127.0.0.1:11434")
        self.assertEqual(ollama_client.resolve_keep_alive(), "20m")
        self.assertEqual(ollama_client.resolve_num_ctx(), 8192)
        self.assertEqual(ollama_client.resolve_keep_alive("5m"), "5m")
        self.assertEqual(ollama_client.warm_body(), {"model": "llama3.2:latest", "keep_alive": "20m"})


class BoxTests(SFTestCase):
    env = {"SF_PROFILE": "box"}

    def test_box_registry(self):
        self.assertEqual(ollama_client.base_url(), "http://127.0.0.1:11535")
        self.assertIsNone(ollama_client.registry()["send_keep_alive"])
        self.assertIsNone(ollama_client.registry()["num_ctx"])
        self.assertEqual(ollama_client.router_thresholds(QWEN)["abstain_below"], 0.6)  # the router map survives the overlay

    def test_no_keep_alive_or_num_ctx_anywhere(self):
        bodies = site_bodies()
        for site, body in bodies.items():
            self.assertNotIn("keep_alive", body, site)
            self.assertNotIn("num_ctx", body.get("options") or {}, site)
        self.assertEqual(bodies["warm"], {"model": "llama3.2:latest"})
        self.assertIs(bodies["generate"]["think"], False)
        self.assertEqual(ollama_client.chat_body(MSGS, keep_alive="5m", num_ctx=2048), {"model": "llama3.2:latest", "messages": MSGS,
                                                                                         "stream": False, "think": False})

    def test_env_url_wins_over_box_file(self):
        self.set_env(SF_OLLAMA_URL="http://127.0.0.1:20000")
        self.assertEqual(ollama_client.base_url(), "http://127.0.0.1:20000")


class BoxLikeNoOverrideFileTests(SFTestCase):
    """A release exported without models.box.json still never sends keep_alive or num_ctx on a box-like profile."""

    def check(self, profile: str) -> None:
        shutil.copyfile(ROOT / "config" / "models.json", self.tmp / "models.json")   # no models.box.json beside it
        self.set_env(SF_PROFILE=profile, SF_MODELS_JSON=str(self.tmp / "models.json"))
        self.assertEqual(ollama_client.registry()["send_keep_alive"], "20m")   # the registry itself still says so
        self.assertIsNone(ollama_client.resolve_keep_alive())
        self.assertIsNone(ollama_client.resolve_keep_alive("5m"))
        self.assertIsNone(ollama_client.resolve_num_ctx())
        self.assertIsNone(ollama_client.resolve_num_ctx(4096))
        self.assertEqual(ollama_client.warm_body(), {"model": "llama3.2:latest"})
        self.assertEqual(ollama_client.embed_body(["a"], keep_alive="10m"), {"model": "nomic-embed-text:latest", "input": ["a"]})
        for site, body in site_bodies().items():
            self.assertNotIn("keep_alive", body, site)
            self.assertNotIn("num_ctx", body.get("options") or {}, site)

    def test_box(self):
        self.check("box")

    def test_laptop8g(self):
        self.check("laptop8g")


class Laptop8gTests(SFTestCase):
    """The Docker pre-box test reads models.box.json like the box does (contract 10e)."""
    env = {"SF_PROFILE": "laptop8g"}

    def test_box_override_applies(self):
        self.assertEqual(ollama_client.base_url(), "http://127.0.0.1:11535")
        self.assertIsNone(ollama_client.registry()["send_keep_alive"])
        self.assertIsNone(ollama_client.registry()["num_ctx"])
        self.assertEqual(ollama_client.router_thresholds(QWEN)["abstain_below"], 0.6)

    def test_no_keep_alive_or_num_ctx_anywhere(self):
        bodies = site_bodies()
        for site, body in bodies.items():
            self.assertNotIn("keep_alive", body, site)
            self.assertNotIn("num_ctx", body.get("options") or {}, site)
        self.assertEqual(bodies["warm"], {"model": "llama3.2:latest"})   # the gateway's warm-up: no prompt, no keep_alive
        self.assertIs(bodies["generate"]["think"], False)                # think:false belongs to box-like profiles

    def test_env_url_wins_over_box_file(self):
        self.set_env(SF_OLLAMA_URL="http://127.0.0.1:20000")
        self.assertEqual(ollama_client.base_url(), "http://127.0.0.1:20000")


class ModelChangeTests(SFTestCase):
    def test_set_model_switches_thresholds(self):
        decider = DecisionModel(route=FakeRoute())
        self.assertEqual((decider.model, decider.abstain_below), ("llama3.2:latest", 0.45))
        decider.set_model(QWEN)
        self.assertEqual((decider.model, decider.abstain_below, decider.min_coverage), (QWEN, 0.6, 0.5))
        pinned = DecisionModel(route=FakeRoute(), abstain_below=0.3)
        pinned.set_model(QWEN)
        self.assertEqual(pinned.abstain_below, 0.3)

    def test_move_chooser_follows_the_router_model(self):
        from pixel_moves import MoveChooser
        route = FakeRoute()
        decider = DecisionModel(route=route)
        mover = MoveChooser(decider, timeout=5, abstain_below=0.1)
        moves = {"idle": "stand", "wave": "wave", "nod": "nod"}
        mover._prior({"idle": "stand", "nod": "nod"})
        decider.set_model(QWEN)
        mover.choose("question", None, "What is a widget?", moves)
        self.assertEqual(route.bodies[-1]["model"], QWEN)  # the copy it used to keep would still say llama3.2
        mover._prior({"idle": "stand", "nod": "nod"})
        self.assertEqual({key[0] for key in mover.priors}, {"llama3.2:latest", QWEN})  # one prior per model tag
        self.assertEqual(decider.abstain_below, 0.6)  # the picker's own threshold never leaks into the router

    def test_move_chooser_own_route(self):
        from pixel_moves import MoveChooser
        route = FakeRoute()
        decider = DecisionModel(route=route)
        mover = MoveChooser(decider, use_assist=False)
        self.assertIsNotNone(mover.route)
        self.assertIs(decider.route, route)

    def test_interview_priors_keyed_by_model(self):
        from interview import InterviewEngine
        engine = InterviewEngine.__new__(InterviewEngine)
        engine.decider = DecisionModel(route=FakeRoute())
        engine.priors = {}
        question = {"id": "q1", "text": "What is a widget?"}
        engine._prior("bank", question)
        engine.decider.set_model(QWEN)
        engine._prior("bank", question)
        self.assertEqual(sorted(key[0] for key in engine.priors), sorted(["llama3.2:latest", QWEN]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
