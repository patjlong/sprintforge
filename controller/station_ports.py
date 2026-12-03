"""The station's listening ports, by profile (added 2026-11-09 for the Room 2011 class server).

The server administrator's CIS 484 Server Guide V2 and his Nov 5 announcement give each team a 100-port range on the shared
box (192.0.2.254). SprintForge owns 8600-8699; Team7 owns 8400-8499, which held our old 8443 and 8444.

- box (SF_PROFILE=box): LAN HTTPS edge on 8600, the loopback kiosk on 8699, WebRTC media on UDP 8601-8698.
  UDP inside the TCP range is our reading of "stay inside your range"; it waits on the server administrator's confirmation.
- every other profile (laptop, laptop8g Docker test, dev): the old 8443, 8444 and UDP 50000-50199, unchanged.

SF_EDGE_PORT, SF_KIOSK_PORT, SF_UDP_MIN and SF_UDP_MAX in the environment (the unit EnvironmentFile
$SF_HOME/env on the box) override these defaults. A value that is not a port number is ignored.

The same table lives in deploy/ubuntu/sfsetup/ports.py (setup runs without this folder on its path) and
upstream/src/server/aioice_patch.py (the backend's own venv); deploy/ubuntu/tests/test_ports.py keeps them equal.
Reads nothing at import time.
"""

from __future__ import annotations

import os
from typing import Mapping

LAPTOP = {"SF_EDGE_PORT": 8443, "SF_KIOSK_PORT": 8444, "SF_UDP_MIN": 50000, "SF_UDP_MAX": 50199}
BOX = {"SF_EDGE_PORT": 8600, "SF_KIOSK_PORT": 8699, "SF_UDP_MIN": 8601, "SF_UDP_MAX": 8698}
TEAM_RANGE = (8600, 8699)
LEGACY_UDP = (LAPTOP["SF_UDP_MIN"], LAPTOP["SF_UDP_MAX"])


def defaults(profile: str | None = None, env: Mapping[str, str] | None = None) -> dict[str, int]:
    """The profile's defaults. profile None reads SF_PROFILE from env (os.environ when env is None)."""
    env = os.environ if env is None else env
    name = (env.get("SF_PROFILE", "") if profile is None else profile).strip().lower()
    return dict(BOX if name == "box" else LAPTOP)


def _port(value: str | None) -> int | None:
    text = (value or "").strip()
    if text.isdigit() and 1 <= int(text) <= 65535:
        return int(text)
    return None


def ports(env: Mapping[str, str] | None = None) -> dict[str, int]:
    """SF_EDGE_PORT, SF_KIOSK_PORT, SF_UDP_MIN and SF_UDP_MAX: the environment's value, else the profile default.
    A UDP range that is empty or reversed falls back to the profile's range as a whole."""
    env = os.environ if env is None else env
    base = defaults(None, env)
    out = {key: _port(env.get(key)) or value for key, value in base.items()}
    if out["SF_UDP_MIN"] > out["SF_UDP_MAX"]:
        out["SF_UDP_MIN"], out["SF_UDP_MAX"] = base["SF_UDP_MIN"], base["SF_UDP_MAX"]
    return out


def edge_port(env: Mapping[str, str] | None = None) -> int:
    return ports(env)["SF_EDGE_PORT"]


def kiosk_port(env: Mapping[str, str] | None = None) -> int:
    return ports(env)["SF_KIOSK_PORT"]


def udp_range(env: Mapping[str, str] | None = None) -> tuple[int, int]:
    p = ports(env)
    return p["SF_UDP_MIN"], p["SF_UDP_MAX"]


def box_migration(saved: Mapping[str, str]) -> dict[str, str]:
    """The env-file values a box install written before 2026-11-09 still needs, from that file's saved values.
    Only for SF_PROFILE=box. A port the file already names is kept, except UDP still at the old 50000-50199 default,
    which moves into the team range. Returns {} when nothing changes."""
    if (saved.get("SF_PROFILE", "").strip().lower()) != "box":
        return {}
    out: dict[str, str] = {}
    for key in ("SF_EDGE_PORT", "SF_KIOSK_PORT"):
        if _port(saved.get(key)) is None:
            out[key] = str(BOX[key])
    udp = (_port(saved.get("SF_UDP_MIN")), _port(saved.get("SF_UDP_MAX")))
    if udp == LEGACY_UDP or None in udp:
        out["SF_UDP_MIN"], out["SF_UDP_MAX"] = str(BOX["SF_UDP_MIN"]), str(BOX["SF_UDP_MAX"])
    return out
