"""Shared helpers for the Sprint 2 tests in controller/tests (added 2026-10-13).

Every test runs with the SF_ environment variables it sets and no others, and with the model registry
read again, so a test never leaks a profile into the next one. Nothing here touches the network.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CONTROLLER = Path(__file__).resolve().parents[1]
ROOT = CONTROLLER.parent
sys.path.insert(0, str(CONTROLLER))

import ollama_client  # noqa: E402
import sf_paths  # noqa: E402

# The shipped default creates the public test account Duke disabled (controller/prof_accounts.py). The suites sign in
# as Duke throughout, so they ask for the old default here; the tests of the shipped default remove this variable.
os.environ.setdefault("SF_SEED_TEST_ACCOUNT", "1")

SF_VARS = ("SF_PROFILE", "SF_DATA_DIR", "SF_MODELS_JSON", "SF_OLLAMA_URL", "SF_BACKEND_URL", "SF_BACKEND_PYTHON",
           "SF_CLIPS_DIR", "SF_GOVERNOR_JSON", "XDG_RUNTIME_DIR")


class SFTestCase(unittest.TestCase):
    """Clears the SF_ variables, gives each test a scratch folder, and re-reads the registry."""

    env: dict[str, str] = {}

    def setUp(self) -> None:
        clean = {key: value for key, value in os.environ.items() if key not in SF_VARS}
        self._env = mock.patch.dict(os.environ, {**clean, **self.env}, clear=True)
        self._env.start()
        # The long form: Windows runners hand out 8.3 temp names (C:\Users\RUNNER~1\...), and the code under test
        # resolves paths, so an unresolved scratch folder would never prefix-match the folders it reports.
        self.tmp = Path(tempfile.mkdtemp(prefix="sf-test-")).resolve()
        self._restored = False
        # A cleanup runs even when a subclass setUp fails (tearDown does not), so one broken test cannot leak
        # SF_PROFILE=box or an internal-secret path into every test after it.
        self.addCleanup(self._restore)
        sf_paths._seeded.clear()
        ollama_client.reload()

    def tearDown(self) -> None:
        self._restore()

    def _restore(self) -> None:
        if self._restored:
            return
        self._restored = True
        self._env.stop()
        sf_paths._seeded.clear()
        ollama_client.reload()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_env(self, **values: str) -> None:
        os.environ.update(values)
        sf_paths._seeded.clear()
        ollama_client.reload()


def make_root(base: Path) -> Path:
    """A throwaway app root: the real avatars.json (with prof_duke), one course, one bank."""
    root = base / "app"
    (root / "config" / "question-banks").mkdir(parents=True)
    (root / "config" / "avatars").mkdir(parents=True)
    shutil.copyfile(ROOT / "config" / "avatars.json", root / "config" / "avatars.json")
    shutil.copyfile(ROOT / "config" / "avatars" / "shadow.svg", root / "config" / "avatars" / "shadow.svg")
    course = {"id": "cis-999", "title": "CIS 999 Widgets", "code": "CIS 999", "sample": True,
              "exams": [{"id": "oral", "title": "Widgets oral", "mode": "oral_exam", "bank_id": "cis-999--oral"}]}
    (root / "config" / "courses.json").write_text(json.dumps({"courses": [course]}), encoding="utf-8")
    bank = {"id": "cis-999--oral", "title": "Widgets oral", "mode": "oral_exam", "sample": True, "follow_up_policy": "when_vague",
            "max_follow_ups": 1, "opening": "Hi. Let's begin.", "closing": "That's all. Thank you.",
            "questions": [{"id": "q1", "text": "What is a widget?"}, {"id": "q2", "text": "Why do widgets spin?"},
                          {"id": "q3", "text": "How do you fix a widget?", "follow_up": "Which tool would you use first?"}]}
    (root / "config" / "question-banks" / "cis-999--oral.json").write_text(json.dumps(bank), encoding="utf-8")
    (root / "runtime").mkdir()
    (root / "runtime" / "interview-config.json").write_text(json.dumps({"course_id": "cis-999", "exam_id": "oral", "questions": 3}), encoding="utf-8")
    return root


class FakeSession:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))


class FakeRoute:
    """Captures every chat body; answers with a fixed message (and letter logprobs for the router)."""

    def __init__(self, letter: str = "A") -> None:
        self.bodies: list[dict] = []
        self.letter = letter
        self.last_host = "laptop"
        self.local = {"name": "laptop", "url": "fake"}

    def chat(self, body, timeout, assist_timeout=None):
        self.bodies.append(json.loads(json.dumps(body)))
        return {"message": {"content": "{}"}, "logprobs": [{"top_logprobs": [{"token": self.letter, "logprob": 0.0}]}]}, "laptop"
