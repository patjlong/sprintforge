"""The station's ports by profile (added 2026-11-09 for the Room 2011 class server, team range 8600-8699).

    python -m unittest controller/tests/test_station_ports.py

- station_ports: the box defaults to 8600 (HTTPS), 8699 (kiosk) and UDP 8601-8698; every other profile keeps
  8443, 8444 and 50000-50199; SF_* values override; bad values are ignored.
- edge.py reads the same values as its --port / --kiosk-port defaults, so sf-edge.service needs no port argument.
- sfctl uses the same values and moves an env file written before 2026-11-09 into the team range once.
Nothing here opens a port, starts a service or touches the network.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import station_ports  # noqa: E402

KEYS = ("SF_PROFILE", "SF_EDGE_PORT", "SF_KIOSK_PORT", "SF_UDP_MIN", "SF_UDP_MAX")


def clean_env(**values: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in KEYS}
    env.update(values)
    return env


class StationPortsTests(unittest.TestCase):
    def test_box_profile_sits_inside_the_team_range(self):
        p = station_ports.ports({"SF_PROFILE": "box"})
        self.assertEqual(p, {"SF_EDGE_PORT": 8600, "SF_KIOSK_PORT": 8699, "SF_UDP_MIN": 8601, "SF_UDP_MAX": 8698})
        low, high = station_ports.TEAM_RANGE
        for value in p.values():
            self.assertTrue(low <= value <= high, value)
        self.assertNotIn(8443, p.values())        # Team7's range 8400-8499 held the old ports

    def test_other_profiles_keep_the_laptop_ports(self):
        for profile in ("", "laptop", "laptop8g", "LAPTOP8G"):
            self.assertEqual(station_ports.ports({"SF_PROFILE": profile}), station_ports.LAPTOP, profile)
        self.assertEqual(station_ports.ports({}), station_ports.LAPTOP)
        self.assertEqual(station_ports.ports({"SF_PROFILE": " Box "})["SF_EDGE_PORT"], 8600)

    def test_environment_overrides_and_bad_values_are_ignored(self):
        env = {"SF_PROFILE": "box", "SF_EDGE_PORT": "8610", "SF_KIOSK_PORT": " 8620 ", "SF_UDP_MIN": "8650",
               "SF_UDP_MAX": "8660"}
        self.assertEqual(station_ports.ports(env), {"SF_EDGE_PORT": 8610, "SF_KIOSK_PORT": 8620, "SF_UDP_MIN": 8650,
                                                    "SF_UDP_MAX": 8660})
        for bad in ("", "abc", "0", "70000", "-1", "86 00"):
            self.assertEqual(station_ports.edge_port({"SF_PROFILE": "box", "SF_EDGE_PORT": bad}), 8600, bad)
        # a reversed range falls back to the profile's whole range, never half of each
        self.assertEqual(station_ports.udp_range({"SF_PROFILE": "box", "SF_UDP_MIN": "8690", "SF_UDP_MAX": "8610"}),
                         (8601, 8698))
        self.assertEqual(station_ports.udp_range({"SF_UDP_MIN": "60000"}), (50000, 50199))

    def test_reads_os_environ_when_no_mapping_is_given(self):
        with mock.patch.dict(os.environ, clean_env(SF_PROFILE="box", SF_KIOSK_PORT="8650"), clear=True):
            self.assertEqual((station_ports.edge_port(), station_ports.kiosk_port()), (8600, 8650))
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            self.assertEqual((station_ports.edge_port(), station_ports.kiosk_port()), (8443, 8444))

    def test_box_migration_moves_an_old_env_file_once(self):
        old = {"SF_PROFILE": "box", "SF_UDP_MIN": "50000", "SF_UDP_MAX": "50199"}
        self.assertEqual(station_ports.box_migration(old), {"SF_EDGE_PORT": "8600", "SF_KIOSK_PORT": "8699",
                                                           "SF_UDP_MIN": "8601", "SF_UDP_MAX": "8698"})
        moved = {**old, **station_ports.box_migration(old)}
        self.assertEqual(station_ports.box_migration(moved), {})
        # a team's own choice is kept; only the old UDP default moves
        own = {"SF_PROFILE": "box", "SF_EDGE_PORT": "8610", "SF_KIOSK_PORT": "8611", "SF_UDP_MIN": "8620",
               "SF_UDP_MAX": "8640"}
        self.assertEqual(station_ports.box_migration(own), {})
        self.assertEqual(station_ports.box_migration({**own, "SF_UDP_MIN": "50000", "SF_UDP_MAX": "50199"}),
                         {"SF_UDP_MIN": "8601", "SF_UDP_MAX": "8698"})
        for profile in ("", "laptop8g", "laptop"):
            self.assertEqual(station_ports.box_migration({"SF_PROFILE": profile, "SF_UDP_MIN": "50000",
                                                          "SF_UDP_MAX": "50199"}), {}, profile)


class EdgeArgTests(unittest.TestCase):
    def parse(self, env: dict[str, str], argv=()):
        import edge
        with mock.patch.dict(os.environ, clean_env(**env), clear=True):
            return edge.arg_parser().parse_args(list(argv))

    def test_edge_defaults_follow_the_profile_and_the_env_file(self):
        args = self.parse({"SF_PROFILE": "box"})
        self.assertEqual((args.port, args.kiosk_port), (8600, 8699))
        args = self.parse({})
        self.assertEqual((args.port, args.kiosk_port), (8443, 8444))
        args = self.parse({"SF_PROFILE": "laptop8g", "SF_EDGE_PORT": "48443", "SF_KIOSK_PORT": "48444"})
        self.assertEqual((args.port, args.kiosk_port), (48443, 48444))
        # an explicit argument still wins (the wsltest rehearsals pass --port)
        args = self.parse({"SF_PROFILE": "box"}, ["--port", "9443", "--kiosk-port", "0"])
        self.assertEqual((args.port, args.kiosk_port), (9443, 0))

    def test_edge_unit_names_no_port(self):
        unit = (Path(__file__).resolve().parents[2] / "deploy" / "ubuntu" / "systemd" / "sf-edge.service").read_text(
            encoding="utf-8")
        exec_start = [line for line in unit.splitlines() if line.startswith("ExecStart=")]
        self.assertEqual(len(exec_start), 1)
        self.assertNotIn("--port", exec_start[0])
        self.assertIn("EnvironmentFile=@SF_HOME@/env", unit)
        self.assertNotIn("8443", unit)


class SfctlPortTests(unittest.TestCase):
    def setUp(self):
        import sfctl
        self.sfctl = sfctl
        self.saved = (sfctl.EDGE_PORT, sfctl.KIOSK_PORT)
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "sprintforge"
        (self.home / "state").mkdir(parents=True)

    def tearDown(self):
        self.sfctl.EDGE_PORT, self.sfctl.KIOSK_PORT = self.saved
        self.tmp.cleanup()

    def adopt(self, text: str) -> tuple[bool, str, str]:
        env_path = self.home / "env"
        env_path.write_text(text, encoding="utf-8")
        values = {}
        for line in text.splitlines():
            key, _, value = line.partition("=")
            if key.startswith("SF_"):
                values[key] = value
        out = io.StringIO()
        with mock.patch.dict(os.environ, clean_env(SF_HOME=str(self.home), **values), clear=True), \
                mock.patch.object(self.sfctl, "state_dir", return_value=self.home / "state"), \
                contextlib.redirect_stdout(out):
            changed = self.sfctl.adopt_team_ports()
        return changed, env_path.read_text(encoding="utf-8"), out.getvalue()

    def test_an_old_box_env_file_moves_into_the_team_range_once(self):
        changed, text, said = self.adopt("SF_PROFILE=box\nSF_LAN_IP=10.0.0.5\nSF_UDP_MIN=50000\nSF_UDP_MAX=50199\n")
        self.assertTrue(changed)
        for line in ("SF_EDGE_PORT=8600", "SF_KIOSK_PORT=8699", "SF_UDP_MIN=8601", "SF_UDP_MAX=8698",
                     "SF_LAN_IP=10.0.0.5", "SF_PROFILE=box"):
            self.assertIn(line + "\n", text)
        self.assertNotIn("50000", text)
        self.assertTrue((self.home / "state" / "restart-required").exists(), "the running station must restart")
        self.assertEqual((self.sfctl.EDGE_PORT, self.sfctl.KIOSK_PORT), (8600, 8699))
        self.assertIn("HTTPS 8600", said)
        self.assertTrue(list(self.home.glob("env.prev-*")), "the old env file is kept")
        (self.home / "state" / "restart-required").unlink()
        changed, _, said = self.adopt(text)
        self.assertFalse(changed)
        self.assertEqual(said, "")
        self.assertFalse((self.home / "state" / "restart-required").exists())

    def test_laptop_profiles_and_chosen_ports_are_left_alone(self):
        for text in ("SF_PROFILE=laptop8g\nSF_UDP_MIN=50000\nSF_UDP_MAX=50199\n",
                     "SF_PROFILE=box\nSF_EDGE_PORT=8610\nSF_KIOSK_PORT=8611\nSF_UDP_MIN=8620\nSF_UDP_MAX=8640\n"):
            changed, after, said = self.adopt(text)
            self.assertFalse(changed, text)
            self.assertEqual(after, text)
            self.assertEqual(said, "")

    def test_no_env_file_writes_nothing(self):
        with mock.patch.dict(os.environ, clean_env(SF_HOME=str(self.home)), clear=True):
            self.assertFalse(self.sfctl.adopt_team_ports())
        self.assertFalse((self.home / "env").exists())


class RollbackPortTests(unittest.TestCase):
    """Review 2026-11-09: a release from before station_ports.py ignores SF_EDGE_PORT/SF_KIOSK_PORT in its edge but
    reads them in its sfctl, so rolling back onto a migrated env file must not leave the two disagreeing."""

    ENV = "SF_PROFILE=box\nSF_LAN_IP=10.0.0.5\nSF_EDGE_PORT=8600\nSF_KIOSK_PORT=8699\nSF_UDP_MIN=8601\nSF_UDP_MAX=8698\n"

    def setUp(self):
        import sfctl
        self.sfctl = sfctl
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "sprintforge"
        for version, ported in (("2026.11.09-1", False), ("2026.11.10-1", True)):
            controller = self.home / "app" / version / "controller"
            controller.mkdir(parents=True)
            if ported:
                (controller / "station_ports.py").write_text("# stand-in\n", encoding="utf-8")
        (self.home / "env").write_text(self.ENV, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def rollback(self, to: str, legacy_ports: bool = False) -> tuple[int, str, list]:
        args = argparse.Namespace(to=to, list=False, legacy_ports=legacy_ports)
        out = io.StringIO()
        flips = []
        real_replace = os.replace

        def replace(src, dst):      # app/current is a symlink, which Windows test runs cannot always create
            if Path(dst).name != "current":
                real_replace(src, dst)

        with mock.patch.dict(os.environ, clean_env(SF_HOME=str(self.home)), clear=True), \
                mock.patch.object(self.sfctl.os, "symlink", lambda src, dst: flips.append(src)), \
                mock.patch.object(self.sfctl.os, "replace", replace), \
                contextlib.redirect_stdout(out):
            code = self.sfctl.cmd_rollback(args)
        return code, out.getvalue(), flips

    def env_text(self) -> str:
        return (self.home / "env").read_text(encoding="utf-8")

    def test_conflict_is_found_only_for_a_pre_range_release_with_other_ports(self):
        with mock.patch.dict(os.environ, clean_env(SF_HOME=str(self.home)), clear=True):
            self.assertEqual(self.sfctl.rollback_port_conflict(self.home / "app" / "2026.11.10-1"), "")
            self.assertEqual(self.sfctl.rollback_port_conflict(self.home / "app" / "2026.11.09-1"),
                             "SF_EDGE_PORT=8600 and SF_KIOSK_PORT=8699")
            (self.home / "env").write_text("SF_PROFILE=laptop8g\nSF_EDGE_PORT=8443\nSF_KIOSK_PORT=8444\n",
                                           encoding="utf-8")
            self.assertEqual(self.sfctl.rollback_port_conflict(self.home / "app" / "2026.11.09-1"), "")
            (self.home / "env").write_text("SF_PROFILE=box\n", encoding="utf-8")
            self.assertEqual(self.sfctl.rollback_port_conflict(self.home / "app" / "2026.11.09-1"), "")

    def test_rollback_to_a_pre_range_release_is_refused_without_the_flag(self):
        code, said, flips = self.rollback("2026.11.09-1")
        self.assertEqual(code, 1)
        self.assertIn("refusing to roll back to 2026.11.09-1", said)
        self.assertIn("--legacy-ports", said)
        self.assertEqual(flips, [], "app/current must not move")
        self.assertEqual(self.env_text(), self.ENV)

    def test_legacy_ports_drops_the_port_lines_and_keeps_a_backup(self):
        code, said, flips = self.rollback("2026.11.09-1", legacy_ports=True)
        self.assertEqual(code, 0, said)
        self.assertEqual(flips, ["2026.11.09-1"])
        text = self.env_text()
        self.assertNotIn("SF_EDGE_PORT", text)
        self.assertNotIn("SF_KIOSK_PORT", text)
        for line in ("SF_PROFILE=box", "SF_LAN_IP=10.0.0.5", "SF_UDP_MIN=8601", "SF_UDP_MAX=8698"):
            self.assertIn(line + "\n", text)
        backups = list(self.home.glob("env.prev-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), self.ENV)
        self.assertIn("Team7", said)
        # rolling forward again: the first start moves the station back into the team range
        with mock.patch.dict(os.environ, clean_env(SF_HOME=str(self.home)), clear=True):
            saved = self.sfctl.read_env_file()
        self.assertEqual(station_ports.box_migration(saved), {"SF_EDGE_PORT": "8600", "SF_KIOSK_PORT": "8699"})

    def test_rollback_between_ranged_releases_is_unchanged(self):
        (self.home / "app" / "2026.11.09-1" / "controller" / "station_ports.py").write_text("#\n", encoding="utf-8")
        code, said, flips = self.rollback("2026.11.09-1")
        self.assertEqual(code, 0, said)
        self.assertEqual(flips, ["2026.11.09-1"])
        self.assertEqual(self.env_text(), self.ENV)
        self.assertNotIn("WARN", said)


if __name__ == "__main__":
    unittest.main()
