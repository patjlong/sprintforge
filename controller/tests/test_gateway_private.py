"""The gateway's laptop-only brainstorm settings (config/brainstorm-blocklist.json): without the file (the
box) there are no extra filter terms and no fixed query can run, and the box profile turns every outside
source off. Also: the /health service id carries no dev-folder name.

    py -3.12 controller/tests/test_gateway_private.py

No network and no ssh: mac_query is checked up to the point where it would run a command.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT, FakeSession, SFTestCase  # noqa: E402

import gateway  # noqa: E402


class PrivateSettingsTests(SFTestCase):
    def test_without_the_file_nothing_private(self):
        with mock.patch.object(gateway, "BLOCKLIST_PATH", self.tmp / "missing.json"):
            found = gateway._private_settings()
        self.assertEqual(found["mac_commands"], {})
        self.assertEqual(found["mac_triggers"], ())
        self.assertEqual((found["path_terms"], found["content_terms"], found["export_terms"]), ((), (), ()))
        (self.tmp / "bad.json").write_text("[1, 2]", encoding="utf-8")
        with mock.patch.object(gateway, "BLOCKLIST_PATH", self.tmp / "bad.json"):
            self.assertEqual(gateway._private_settings()["mac_commands"], {})

    def test_no_query_runs_without_a_command(self):
        gw = gateway.Gateway.__new__(gateway.Gateway)
        gw.session = FakeSession()
        gw.config = {"mac": {"enabled": True, "host": "someone@example.invalid", "fixed_queries": ["status"]}}
        with mock.patch.object(gateway, "MAC_COMMANDS", {}), \
                mock.patch.object(gateway.subprocess, "run", side_effect=AssertionError("no command may run")):
            self.assertEqual(gw.mac_query("status"), [])
        gw.config = {"mac": {"enabled": True, "host": "", "fixed_queries": ["status"]}}
        with mock.patch.object(gateway, "MAC_COMMANDS", {"status": "true"}), \
                mock.patch.object(gateway.subprocess, "run", side_effect=AssertionError("no command may run")):
            self.assertEqual(gw.mac_query("status"), [])  # no host in the settings file: nothing runs

    def test_box_settings_turn_everything_off(self):
        box = json.loads((ROOT / "config" / "sources.box.json").read_text(encoding="utf-8"))
        self.assertFalse(box["mac"]["enabled"])
        self.assertEqual(box["mac"]["host"], "")
        self.assertFalse(box["web"]["enabled"])
        self.assertFalse(box["retrieval"]["enabled"])
        self.assertFalse(box["retrieval"]["mini_sync"]["enabled"])
        self.assertFalse(box["retrieval"]["laptop_agent"]["enabled"])
        self.assertEqual(box["assist"]["hosts"], [])
        self.assertEqual((box["asr"]["device"], box["asr"]["compute_type"]), ("cpu", "int8"))
        self.assertNotIn("vault_root", box)
        # model paths are relative to the release folder $SF_HOME/app/<version>: they must land in $SF_HOME/models,
        # where setup puts kokoro and Parakeet (build_usb.py targets models/kokoro and models/parakeet-tdt-0.6b-v2)
        import posixpath
        release = "/home/team/sprintforge/app/2026.10.17-1"
        self.assertEqual(posixpath.normpath(posixpath.join(release, box["tts"]["model"])),
                         "/home/team/sprintforge/models/kokoro/kokoro-v1.0.int8.onnx")
        self.assertEqual(posixpath.normpath(posixpath.join(release, box["tts"]["voices"])),
                         "/home/team/sprintforge/models/kokoro/voices-v1.0.bin")
        self.assertEqual(posixpath.normpath(posixpath.join(release, box["asr"]["parakeet"]["path"])),
                         "/home/team/sprintforge/models/parakeet-tdt-0.6b-v2")

    def test_service_id(self):
        source = Path(gateway.__file__).read_text(encoding="utf-8")
        self.assertIn('"service": "sprintforge-gateway"', source)
        self.assertNotIn("pat-avatar-brainstorm", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
