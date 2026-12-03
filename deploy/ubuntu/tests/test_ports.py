"""Setup's side of the team port range (added 2026-11-09, Room 2011 class server, SprintForge owns 8600-8699).

    python -m unittest discover -s deploy/ubuntu/tests -p "test_ports.py"

- sfsetup/ports.py, controller/station_ports.py and upstream/src/server/aioice_patch.py hold the same table.
- The box profile writes SF_EDGE_PORT=8600, SF_KIOSK_PORT=8699 and UDP 8601-8698 into $SF_HOME/env; laptop8g keeps
  8443, 8444 and 50000-50199.
- The probe checks the profile's ports, and a busy port the installed SprintForge never used stops setup at PLAN.
- The links, the ufw rules and the crash bundle name the configured ports.
Stdlib only; runs on Windows and Linux. Nothing here opens a port, runs sudo or starts a service.
"""
import argparse
import ast
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
DEV_ROOT = os.path.dirname(os.path.dirname(UBUNTU))
sys.path.insert(0, UBUNTU)

from sfsetup import diag, flow, probing, rootsteps         # noqa: E402
from sfsetup import install as inst                         # noqa: E402
from sfsetup import ports                                   # noqa: E402
from sfsetup.state import Paths                             # noqa: E402
from sfsetup.util import Ctx                                # noqa: E402

KEYS = ("SF_PROFILE", "SF_EDGE_PORT", "SF_KIOSK_PORT", "SF_UDP_MIN", "SF_UDP_MAX")


def clean_env(**values):
    env = {k: v for k, v in os.environ.items() if k not in KEYS}
    env.update(values)
    return env


def load_station_ports():
    spec = importlib.util.spec_from_file_location("station_ports_copy", os.path.join(DEV_ROOT, "controller",
                                                                                     "station_ports.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def module_constants(path, names):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Tuple):
                    for t, v in zip(target.elts, node.value.elts):
                        if isinstance(t, ast.Name) and t.id in names:
                            out[t.id] = ast.literal_eval(v)
                elif isinstance(target, ast.Name) and target.id in names:
                    out[target.id] = ast.literal_eval(node.value)
    return out


def make_ctx(tmp, profile):
    o = argparse.Namespace(dry_run=False, no_network=True, profile=profile, no_driver=False, no_systemd=False,
                           kiosk=False, skip_upgrades=False, yes=True, resume=False, until=None, no_sudo=False)
    ctx = Ctx(o, Paths(os.path.join(tmp, "sfhome")), None)
    ctx.facts = {"desktop_installed": False}
    return ctx


class TableTests(unittest.TestCase):
    def test_the_three_copies_agree(self):
        station = load_station_ports()
        self.assertEqual(station.BOX, ports.BOX)
        self.assertEqual(station.LAPTOP, ports.LAPTOP)
        ice = module_constants(os.path.join(DEV_ROOT, "upstream", "src", "server", "aioice_patch.py"),
                               {"DEFAULT_UDP_MIN", "DEFAULT_UDP_MAX", "BOX_UDP_MIN", "BOX_UDP_MAX"})
        self.assertEqual((ice["BOX_UDP_MIN"], ice["BOX_UDP_MAX"]), (ports.BOX["SF_UDP_MIN"], ports.BOX["SF_UDP_MAX"]))
        self.assertEqual((ice["DEFAULT_UDP_MIN"], ice["DEFAULT_UDP_MAX"]),
                         (ports.LAPTOP["SF_UDP_MIN"], ports.LAPTOP["SF_UDP_MAX"]))
        probe = module_constants(os.path.join(UBUNTU, "stick", "probe.py"), {"OUR_PORTS_TCP", "OUR_UDP_RANGE"})
        self.assertEqual(probe["OUR_PORTS_TCP"], ports.tcp_ports(ports.BOX))
        self.assertEqual(probe["OUR_UDP_RANGE"], (ports.BOX["SF_UDP_MIN"], ports.BOX["SF_UDP_MAX"]))

    def test_box_ports_sit_in_the_team_range_and_out_of_team7s(self):
        for value in ports.BOX.values():
            self.assertTrue(8600 <= value <= 8699, value)
            self.assertFalse(8400 <= value <= 8499, value)
        self.assertNotIn(ports.BOX["SF_KIOSK_PORT"], range(ports.BOX["SF_UDP_MIN"], ports.BOX["SF_UDP_MAX"] + 1))

    def test_for_profile_overrides(self):
        self.assertEqual(ports.for_profile("box", {}), ports.BOX)
        self.assertEqual(ports.for_profile("laptop8g", {}), ports.LAPTOP)
        self.assertEqual(ports.for_profile(None, {}), ports.LAPTOP)
        self.assertEqual(ports.for_profile("box", {"SF_EDGE_PORT": "8610", "SF_UDP_MIN": "bad"})["SF_EDGE_PORT"], 8610)
        self.assertEqual(ports.for_profile("box", {"SF_UDP_MIN": "8690", "SF_UDP_MAX": "8601"})["SF_UDP_MIN"], 8601)
        self.assertEqual(ports.from_env_file({"SF_PROFILE": "box"})["SF_KIOSK_PORT"], 8699)
        self.assertEqual(ports.from_env_file({}, "box")["SF_EDGE_PORT"], 8600)
        self.assertEqual(ports.previously_ours({}) & {8443, 8444, 8600}, {8443, 8444})
        self.assertIn(8600, ports.previously_ours({"SF_EDGE_PORT": "8600", "SF_KIOSK_PORT": "8699"}))


class EnvFileTests(unittest.TestCase):
    def env_values(self, profile, **env):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, clean_env(SF_LAN_IP="192.0.2.254",
                                                                                         XDG_RUNTIME_DIR=tmp, **env),
                                                                   clear=True):
            return dict(inst.env_values(make_ctx(tmp, profile)))

    def test_box_writes_the_team_range(self):
        values = self.env_values("box")
        self.assertEqual({k: values[k] for k in KEYS[1:]},
                         {"SF_EDGE_PORT": "8600", "SF_KIOSK_PORT": "8699", "SF_UDP_MIN": "8601", "SF_UDP_MAX": "8698"})
        self.assertEqual(values["SF_PROFILE"], "box")

    def test_laptop8g_keeps_its_ports(self):
        values = self.env_values("laptop8g")
        self.assertEqual({k: values[k] for k in KEYS[1:]},
                         {"SF_EDGE_PORT": "8443", "SF_KIOSK_PORT": "8444", "SF_UDP_MIN": "50000", "SF_UDP_MAX": "50199"})

    def test_setup_environment_overrides(self):
        values = self.env_values("box", SF_EDGE_PORT="8610", SF_UDP_MIN="8620", SF_UDP_MAX="8630")
        self.assertEqual((values["SF_EDGE_PORT"], values["SF_KIOSK_PORT"], values["SF_UDP_MIN"], values["SF_UDP_MAX"]),
                         ("8610", "8699", "8620", "8630"))


class ProbeAndPlanTests(unittest.TestCase):
    def test_probe_checks_the_profiles_ports(self):
        mod = types.SimpleNamespace(PROBE_VERSION="x", OUR_PORTS_TCP=[8443, 8444], OUR_UDP_RANGE=(50000, 50199),
                                    section=lambda fn: fn(), verdict=lambda report: [])
        seen = {}

        def ports_and_services():
            seen["tcp"], seen["udp"] = list(mod.OUR_PORTS_TCP), tuple(mod.OUR_UDP_RANGE)
            return {}
        mod.ports_and_services = ports_and_services
        with mock.patch.object(probing, "SECTIONS", (("ports", "ports_and_services"),)), \
                mock.patch.object(probing.events, "emit"), mock.patch.object(probing.events, "activity"):
            probing.run_probe(mod, say=lambda *a: None, ports=ports.BOX)
        self.assertEqual(seen["tcp"][:2], [8600, 8699])
        self.assertNotIn(8443, seen["tcp"])
        self.assertEqual(seen["udp"], (8601, 8698))

    def test_a_busy_port_the_old_install_never_used_is_foreign(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = make_ctx(tmp, "box")
            os.makedirs(ctx.paths.root)
            # an install from before 2026-11-09: no port in its env file, so it used 8443/8444
            with open(ctx.paths.env_file, "w") as fh:
                fh.write("SF_PROFILE=box\nSF_UDP_MIN=50000\nSF_UDP_MAX=50199\n")
            self.assertEqual(flow.foreign_busy_ports(ctx, [8600, 38100]), [8600])
            with open(ctx.paths.env_file, "w") as fh:
                fh.write("SF_PROFILE=box\nSF_EDGE_PORT=8600\nSF_KIOSK_PORT=8699\n")
            self.assertEqual(flow.foreign_busy_ports(ctx, [8600, 8699, 11535]), [])
            self.assertEqual(flow.current_ports(ctx)["SF_EDGE_PORT"], 8600)
            os.unlink(ctx.paths.env_file)
            self.assertEqual(flow.current_ports(ctx), ports.BOX)
            self.assertEqual(flow.current_ports(make_ctx(tmp, "laptop8g")), ports.LAPTOP)

    def test_links_name_the_configured_ports(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, clean_env(), clear=True):
            flow.print_urls("192.0.2.254", "TOKEN", ports.BOX)
        text = out.getvalue()
        self.assertIn("https://192.0.2.254:8600/?mode=live#/student", text)
        self.assertNotIn("TOKEN", text)                 # review 2026-11-09: never a token link on the terminal
        self.assertIn("SprintForge Professor (Room 2011)", text)
        self.assertIn("http://127.0.0.1:8699/?mode=live#/student", text)
        self.assertNotIn("8443", text)
        launched = {}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(flow.events, "launch", lambda *a, **k: launched.update(args=a, kw=k)), \
                mock.patch.object(flow.events, "step"):
            flow.launch_event(make_ctx(tmp, "box"), "192.0.2.254", "/x/prof-token", foreground=False)
        self.assertEqual(launched["args"][:2], ("https://192.0.2.254:8600/?mode=live#/student",
                                                "http://127.0.0.1:8699/?mode=live#/student"))
        self.assertEqual(launched["kw"]["prof_base"], "http://127.0.0.1:8699/prof?token=")   # the kiosk listener only
        self.assertEqual(flow.service_urls({"SF_PROFILE": "box"})["Web edge"], "http://127.0.0.1:8699/__sf/live/status")
        self.assertEqual(flow.service_urls({"SF_KIOSK_PORT": "48611"})["Web edge"],
                         "http://127.0.0.1:48611/__sf/live/status")
        self.assertEqual(flow.service_urls({})["Web edge"], "http://127.0.0.1:8444/__sf/live/status")

    def test_the_ui_preview_shows_the_box_ports(self):
        # review 2026-11-09: --ui-preview still showed 8443/8444 after the box moved to 8600/8699
        from sfsetup import preview
        self.assertEqual(preview.PORTS, ports.BOX)
        self.assertIn("PASS  edge                   https 8600 and kiosk 8699 answer", preview.DOCTOR_PASS)
        with open(os.path.join(UBUNTU, "sfsetup", "preview.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("8443", source)
        self.assertNotIn("8444", source)


class RootAndDiagTests(unittest.TestCase):
    def test_ufw_rules_follow_the_profile(self):
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            self.assertEqual([r for r, _ in rootsteps.ufw_rules("box")], ["8600/tcp", "8601:8698/udp"])
            self.assertEqual([r for r, _ in rootsteps.ufw_rules("laptop8g")], ["8443/tcp", "50000:50199/udp"])
        active = ("Status: active\n\nTo                         Action      From\n--                         ------      ----\n"
                  "8600/tcp                   ALLOW       Anywhere\n")
        self.assertEqual([r for r, _ in rootsteps.ufw_missing_rules(active, rootsteps.ufw_rules("box"))],
                         ["8601:8698/udp"])
        step = rootsteps._ufw_step("why", rootsteps.ufw_rules("box"))
        self.assertIn("sudo ufw allow 8600/tcp comment 'SprintForge edge HTTPS'", step["commands"])

    def test_diag_reads_the_ports_from_the_env(self):
        place = types.SimpleNamespace(value=lambda key, default=None: {"SF_PROFILE": "box"}.get(key, default))
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            self.assertEqual(diag.place_ports(place), ports.BOX)
        place = types.SimpleNamespace(value=lambda key, default=None: {"SF_KIOSK_PORT": "48444"}.get(key, default))
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            self.assertEqual(diag.place_ports(place)["SF_KIOSK_PORT"], 48444)
            self.assertEqual(diag.place_ports(place)["SF_EDGE_PORT"], 8443)


if __name__ == "__main__":
    unittest.main()
