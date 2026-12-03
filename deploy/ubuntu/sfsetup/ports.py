"""The station's ports by setup profile (added 2026-11-09 for the Room 2011 class server).

The server administrator's Server Guide V2 gives SprintForge the range 8600-8699 on the shared box; Team7 owns 8400-8499, where
our old 8443/8444 sat. The box profile therefore writes SF_EDGE_PORT=8600 (LAN HTTPS), SF_KIOSK_PORT=8699 (loopback
HTTP) and WebRTC media on UDP 8601-8698 into $SF_HOME/env. The UDP choice is ours and waits on the server administrator's
confirmation. laptop8g (the Docker pre-box test) keeps 8443, 8444 and 50000-50199.

The same table is controller/station_ports.py; setup runs from the stick or tools/sfsetup.d without the app on its
path, so it keeps its own copy, and deploy/ubuntu/tests/test_ports.py keeps the two equal. Stdlib only.
"""
import os

LAPTOP = {"SF_EDGE_PORT": 8443, "SF_KIOSK_PORT": 8444, "SF_UDP_MIN": 50000, "SF_UDP_MAX": 50199}
BOX = {"SF_EDGE_PORT": 8600, "SF_KIOSK_PORT": 8699, "SF_UDP_MIN": 8601, "SF_UDP_MAX": 8698}
# the loopback services (contract section 3): sf-gateway, sf-backend, the dev Vite and launcher ports, sf-tts, Ollama
INTERNAL_TCP = [38100, 38110, 38111, 38120, 38130, 11535]
# what an install written before 2026-11-09 listened on when its env file named no port
OLD_EDGE, OLD_KIOSK = LAPTOP["SF_EDGE_PORT"], LAPTOP["SF_KIOSK_PORT"]


def _port(value):
    text = str(value if value is not None else "").strip()
    if text.isdigit() and 1 <= int(text) <= 65535:
        return int(text)
    return None


def for_profile(profile, environ=None):
    """{SF_EDGE_PORT, SF_KIOSK_PORT, SF_UDP_MIN, SF_UDP_MAX} as ints: the profile's defaults, each overridden by
    a valid value in environ (os.environ when None). A reversed UDP range falls back to the profile's range."""
    env = os.environ if environ is None else environ
    base = dict(BOX if (profile or "").strip().lower() == "box" else LAPTOP)
    out = {key: _port(env.get(key)) or value for key, value in base.items()}
    if out["SF_UDP_MIN"] > out["SF_UDP_MAX"]:
        out["SF_UDP_MIN"], out["SF_UDP_MAX"] = base["SF_UDP_MIN"], base["SF_UDP_MAX"]
    return out


def from_env_file(values, profile=None):
    """The ports an env file's values name, the profile's defaults filling any gap (no os.environ involved)."""
    return for_profile(values.get("SF_PROFILE") or profile, environ=values)


def tcp_ports(p):
    """Every TCP port the station listens on, for the probe's busy check."""
    return [p["SF_EDGE_PORT"], p["SF_KIOSK_PORT"]] + INTERNAL_TCP


def previously_ours(saved):
    """The TCP ports an existing install (its saved env file values) listens on. An install from before 2026-11-09
    named no port in its env file and used 8443/8444."""
    edge = _port(saved.get("SF_EDGE_PORT")) or OLD_EDGE
    kiosk = _port(saved.get("SF_KIOSK_PORT")) or OLD_KIOSK
    return {edge, kiosk, *INTERNAL_TCP}


def student_url(host, p):
    return "https://%s:%d/?mode=live#/student" % (host, p["SF_EDGE_PORT"])


def kiosk_url(p):
    return "http://127.0.0.1:%d/?mode=live#/student" % p["SF_KIOSK_PORT"]
