"""Air-gapped runtime guard for Python sockets, including unexpected library fallbacks."""
import ipaddress
import os
import sys

_installed = False


def loopback(host):
    if host in (None, "localhost", b"localhost"):
        return True
    try:
        address = ipaddress.ip_address(host.decode() if isinstance(host, bytes) else host)
        return address.is_loopback or bool(getattr(address, "ipv4_mapped", None) and address.ipv4_mapped.is_loopback)
    except (ValueError, TypeError):
        return False


def install_airgap_guard():
    global _installed
    if _installed or os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP")) != "1":
        return
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
        os.environ[key] = "1"

    def audit(event, args):
        host = None
        if event == "socket.getaddrinfo":
            host = args[0]
        elif event in ("socket.connect", "socket.bind", "socket.sendto"):
            address = args[-1]
            if not isinstance(address, tuple):
                return  # local Unix sockets, including the user service manager
            host = address[0]
        else:
            return
        if not loopback(host):
            raise PermissionError("air-gapped mode permits loopback connections only")

    sys.addaudithook(audit)
    _installed = True
