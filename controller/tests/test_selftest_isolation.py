"""Setup uses release samples, never the professor's saved selections or banks."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_http_api import FakeGateway
from test_consent import acceptance


class SelftestIsolationTests(unittest.TestCase):
    def test_saved_hidden_bank_roster_avatar_and_config_are_untouched(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"SF_PROFILE": "box", "SF_DATA_DIR": ""}):
            root = Path(tmp)
            shutil.copytree(Path(__file__).resolve().parents[2] / "config", root / "config")
            engine = FakeGateway(root).interview
            engine.set_config({"identity_check": "class_list", "avatar_id": "shadow", "questions": 1,
                               "session_minutes": 5, "redos_allowed": 3})
            bank = engine.bank("sample-oral-exam")
            for question in bank["questions"]:
                question["hidden"] = True
            bank_path = engine.bank_dir / "sample-oral-exam.json"
            bank_path.write_text(json.dumps(bank))
            before = {p: p.read_bytes() for p in (engine.config_path, bank_path)}
            with mock.patch.object(engine, "get_config", side_effect=AssertionError("must not read saved setup")), \
                    mock.patch.object(engine.class_lists, "match", side_effect=AssertionError("must not check roster")), \
                    mock.patch("interview.threading.Thread.start"):
                preview = engine.setup(selftest=True)
                state = engine.start_selftest(None, acceptance())
                self.assertEqual(preview["questions"], 3)
                self.assertEqual(preview["avatar"]["id"], "prof_duke")
                self.assertEqual(preview["identity_check"], "off")
                self.assertEqual(state["question_total"], 3)
                saved = engine.get(state["session_id"])
                self.assertEqual(saved["student"]["jac_number"], "000000000")
                self.assertEqual(saved["identity"]["method"], "none")
                engine.end(state["session_id"])
            for path, content in before.items():
                self.assertEqual(path.read_bytes(), content)

    def test_selftest_will_not_start_during_an_active_exam(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(Path(__file__).resolve().parents[2] / "config", root / "config")
            engine = FakeGateway(root).interview
            with mock.patch.object(engine, "has_active_session", return_value=True):
                with self.assertRaisesRegex(ValueError, "Finish the active exam"):
                    engine.setup(selftest=True)
                with self.assertRaisesRegex(ValueError, "Finish the active exam"):
                    engine.start_selftest(None, acceptance())


if __name__ == "__main__":
    unittest.main()
