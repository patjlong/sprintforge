"""Pin WebRTC host candidates and UDP ports on the box (SprintForge 2026-10-13, contract sections 3-4).

src/server/app.py imports this before anything imports aiortc. With SF_PROFILE box or laptop8g, aioice:
- offers host candidates only on SF_LAN_IP (auto: the address of the default route, found with a UDP
  connect that sends nothing; else the first non-loopback IPv4 address), plus 127.0.0.1 when
  SF_ICE_LOOPBACK=1 (the kiosk, or the box offline). Stock aioice offers every adapter and never
  127.0.0.1.
- binds those UDP sockets inside SF_UDP_MIN..SF_UDP_MAX instead of a random port, so the firewall rule can
  name the range. Default 8601-8698 on the box (inside the team range 8600-8699 since 2026-11-09, pending
  the server administrator's confirmation that media may use it), 50000-50199 on laptop8g. Same table as controller/station_ports.py.
On the laptop profile (SF_PROFILE unset) it does nothing and does not import aioice.

Patched in aioice.ice (0.10.x): get_host_addresses (module function, looked up at call time by
Connection.gather_candidates), and the port-0 create_datagram_endpoint call inside
Connection.get_component_candidates (a context variable marks that call, so no other socket moves).
"""
import asyncio
import contextvars
import os
import socket

from src.utils.logging import logger
from src.utils.paths import sf_profile

ACTIVE_PROFILES = ("box", "laptop8g")
DEFAULT_UDP_MIN, DEFAULT_UDP_MAX = 50000, 50199
BOX_UDP_MIN, BOX_UDP_MAX = 8601, 8698
_PROBE_ADDR = ("1.1.1.1", 53)  # never contacted: connect() on a UDP socket only picks the route

_binding_host_candidates = contextvars.ContextVar("sf_binding_host_candidates", default=False)
applied = False


def _route_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(_PROBE_ADDR)
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if ip.startswith(("127.", "0.")) else ip


def _first_lan_ip():
    try:
        import ifaddr  # an aioice dependency
    except ImportError:
        return None
    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if isinstance(ip.ip, str) and not ip.ip.startswith(("127.", "169.254.", "0.")):
                return ip.ip
    return None


def lan_ip():
    """SF_LAN_IP, else the default route's address, else the first non-loopback IPv4 address."""
    return os.environ.get("SF_LAN_IP", "").strip() or _route_ip() or _first_lan_ip()


def host_addresses():
    if os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP")) == "1":
        return ["127.0.0.1"]
    addresses = []
    ip = lan_ip()
    if ip:
        addresses.append(ip)
    if os.environ.get("SF_PROFILE") in ("box", "laptop8g") or os.environ.get("SF_ICE_LOOPBACK", "0").strip() == "1" or not addresses:
        addresses.append("127.0.0.1")  # with no LAN address at all, loopback (kiosk) still works
    return list(dict.fromkeys(addresses))


def default_udp_range():
    if os.environ.get("SF_PROFILE", "").strip().lower() == "box":
        return BOX_UDP_MIN, BOX_UDP_MAX
    return DEFAULT_UDP_MIN, DEFAULT_UDP_MAX


def udp_range():
    first, last = default_udp_range()
    try:
        low = int(os.environ.get("SF_UDP_MIN") or first)
        high = int(os.environ.get("SF_UDP_MAX") or last)
    except ValueError:
        low, high = first, last
    if not 1024 <= low <= high <= 65535:
        logger.warning(f"[ice] bad SF_UDP_MIN/SF_UDP_MAX ({low}-{high}); using {first}-{last}")
        low, high = first, last
    return low, high


def _get_host_addresses(use_ipv4, use_ipv6):
    return [ip for ip in host_addresses() if (":" in ip and use_ipv6) or (":" not in ip and use_ipv4)]


def _wrap_create_datagram_endpoint(original):
    async def create_datagram_endpoint(self, protocol_factory, local_addr=None, remote_addr=None, **kwargs):
        if not _binding_host_candidates.get() or not local_addr or local_addr[1] != 0:
            return await original(self, protocol_factory, local_addr=local_addr, remote_addr=remote_addr, **kwargs)
        low, high = udp_range()
        error = None
        for port in range(low, high + 1):
            try:
                return await original(self, protocol_factory, local_addr=(local_addr[0], port),
                                      remote_addr=remote_addr, **kwargs)
            except OSError as exc:  # in use (by us or another team), or not allowed
                error = exc
        raise OSError(f"no free UDP port in {low}-{high} on {local_addr[0]}") from error
    return create_datagram_endpoint


def _wrap_get_component_candidates(original):
    async def get_component_candidates(self, *args, **kwargs):
        token = _binding_host_candidates.set(True)
        try:
            return await original(self, *args, **kwargs)
        finally:
            _binding_host_candidates.reset(token)
    return get_component_candidates


def apply():
    global applied
    if applied or sf_profile() not in ACTIVE_PROFILES:
        return False
    from aioice import ice
    if hasattr(ice, "get_host_addresses"):
        ice.get_host_addresses = _get_host_addresses
    else:
        logger.warning("[ice] aioice has no get_host_addresses; host candidates are not pinned")
    if hasattr(ice.Connection, "get_component_candidates"):
        ice.Connection.get_component_candidates = _wrap_get_component_candidates(ice.Connection.get_component_candidates)
        base = asyncio.base_events.BaseEventLoop
        base.create_datagram_endpoint = _wrap_create_datagram_endpoint(base.create_datagram_endpoint)
    else:
        logger.warning("[ice] aioice has no Connection.get_component_candidates; UDP ports are not pinned")
    applied = True
    low, high = udp_range()
    logger.info(f"[ice] profile {sf_profile()}: host candidates {', '.join(host_addresses())}, UDP {low}-{high}")
    return True


apply()
