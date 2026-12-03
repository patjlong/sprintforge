"""Local TLS for the box edge: one small CA, and a leaf cert re-issued at every start (Sprint 2, 2026-10-13;
subnet constraints and a leaf that never touches the CA 2026-10-14).

    python controller/tls_ca.py leaf          # ExecStartPre of sf-edge: a new leaf only, never a new CA
    python controller/tls_ca.py init          # make the CA when needed (setup's INSTALL step; sfctl start does the same)
    python controller/tls_ca.py export --out /run/media/$USER/SPRINTFORGE/reports
    python controller/tls_ca.py show

Contract: deploy/ubuntu/CONTRACT.md sections 2, 4, 9 and 10e. Files live in SF_TLS_DIR (default
$SF_HOME/tls): ca.crt, ca.key (0600), leaf.crt, leaf.key (0600), and IMPORT-CA.txt (the Windows import
and removal lines of the current CA). The edge loads leaf.crt and leaf.key.

The CA is valid for 30 days and carries critical X.509 NameConstraints that permit only the box
hostname, localhost, 127.0.0.1 and the LAN subnet around SF_LAN_IP (a /24 unless SF_LAN_PREFIX says
otherwise), so even if ca.key leaked it could not vouch for any other site, and a DHCP change inside
the subnet needs no new CA. The leaf carries the hostname, localhost, SF_LAN_IP (else the default-route
IP) and 127.0.0.1.

Who may make a CA: `sfctl start` (and setup's install step through `init`). They make it again (the old
pair kept as *.prev) only when it is missing, expires within two days, or no longer covers a name or the
address; then they print the Windows import and removal lines and write them next to ca.crt. The `leaf`
command, which sf-edge runs at every start, never creates or replaces the CA: when the CA is missing,
expired or does not cover the address, it fails and says to run sfctl start.

Uses the "cryptography" package when it imports, otherwise the openssl command line. Keys are ECDSA
P-256. Box-only in practice; on Windows it runs only with an explicit --dir (the unit tests do this).
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

CA_DAYS = 30
CA_MIN_LEFT = dt.timedelta(days=2)      # a CA closer than this to expiry is made again
SKEW = dt.timedelta(hours=1)            # notBefore is backdated this much (cryptography path only)
ORG = "SprintForge"
SKIP_IFACES = ("docker", "br-", "veth", "virbr", "lo")
LAN_PREFIX = 24                         # the CA permits SF_LAN_IP's /24 unless SF_LAN_PREFIX says otherwise
IMPORT_FILE = "IMPORT-CA.txt"           # the Windows import and removal lines, next to every ca.crt we write
NEW_CA_HINT = "Run sfctl start to make a new CA (every laptop then imports the new ca.crt)."


class CAError(RuntimeError):
    """The CA cannot be used for a leaf and this command may not make a new one."""

try:  # optional; the openssl CLI is the fallback
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    HAVE_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover - depends on the venv
    HAVE_CRYPTOGRAPHY = False


# ------------------------------------------------------------------------------------ names and addresses
def probe_default_route() -> str | None:
    """IPv4 the default route leaves from (a routing lookup: no packet is sent), or None. The same rule as
    sfsetup's util.default_route_ip(), which writes SF_LAN_IP into $SF_HOME/env at install."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: routing lookup only
            ip = probe.getsockname()[0]
        return None if ip.startswith(("127.", "0.")) else ip
    except OSError:
        return None


def lan_ip() -> str | None:
    """The box's LAN address: SF_LAN_IP (written once into $SF_HOME/env at install, so aioice, this file
    and the URLs agree) when it is a valid IPv4, else the default-route IP, else None."""
    forced = os.environ.get("SF_LAN_IP", "").strip()
    if forced:
        try:
            if ipaddress.ip_address(forced).version == 4:
                return forced
        except ValueError:
            pass
    return probe_default_route()


default_route_ip = lan_ip   # the name sfctl and older callers use


def lan_prefix() -> int:
    """SF_LAN_PREFIX (8 to 32) when set and valid, else 24."""
    raw = os.environ.get("SF_LAN_PREFIX", "").strip().lstrip("/")
    return int(raw) if raw.isdigit() and 8 <= int(raw) <= 32 else LAN_PREFIX


def current_ips() -> list[str]:
    """Global-scope IPv4 addresses of this machine's interfaces, without container bridges, plus the
    default-route IP (probed; SF_LAN_IP is not consulted here)."""
    found: list[str] = []
    ip_tool = shutil.which("ip")
    if ip_tool:
        try:
            out = subprocess.run([ip_tool, "-4", "-o", "addr", "show", "scope", "global"], capture_output=True,
                                 text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        for line in out.splitlines():
            match = re.match(r"\d+:\s+(\S+)\s+inet\s+([0-9.]+)/\d+", line)
            if match and not match.group(1).startswith(SKIP_IFACES):
                found.append(match.group(2))
    route = probe_default_route()
    if route:
        found.append(route)
    out_ips = []
    for ip in found:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version == 4 and not (addr.is_loopback or addr.is_link_local or addr.is_unspecified) and ip not in out_ips:
            out_ips.append(ip)
    return out_ips


def current_hostnames() -> list[str]:
    names = []
    # SF_TLS_NAMES: extra names for this station (comma or space separated), for example sfbox.example.test.
    # Laptops reach such a name through their hosts file or the room's DNS. A new name makes sfctl start
    # issue a new CA once (the old pair is kept as *.prev), so every laptop imports ca.crt again.
    extra = re.split(r"[,\s]+", os.environ.get("SF_TLS_NAMES", ""))
    for name in (socket.gethostname(), socket.getfqdn(), *extra):
        name = (name or "").strip().lower().rstrip(".")
        if name and name != "localhost" and re.fullmatch(r"[a-z0-9.-]+", name) and name not in names:
            names.append(name)
    return names


def wanted(hostnames: list[str] | None = None, ips: list[str] | None = None) -> tuple[list[str], list[str]]:
    """DNS names and IPv4 addresses the leaf carries (and the CA must permit): the hostname, localhost,
    the LAN address (SF_LAN_IP, else the default route) and 127.0.0.1. Only that one LAN address: an
    address of another interface outside the CA's subnet would make browsers reject the whole leaf."""
    dns = []
    for name in hostnames if hostnames is not None else current_hostnames():
        name = name.strip().lower().rstrip(".")
        if len(name) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                                      for part in name.split(".")):
            raise ValueError(f"invalid TLS hostname: {name!r}")
        if name not in dns:
            dns.append(name)
    if "localhost" not in dns:
        dns.append("localhost")
    if ips is not None:
        addrs = list(ips)
    else:
        lan = lan_ip()
        addrs = [lan] if lan else []
    if "127.0.0.1" not in addrs:
        addrs.append("127.0.0.1")
    for ip in addrs:
        try:
            addr = ipaddress.IPv4Address(ip)
            if addr.is_unspecified or addr.is_multicast or addr == ipaddress.IPv4Address("255.255.255.255"):
                raise ValueError()
        except ValueError:
            raise ValueError(f"invalid TLS IPv4 address: {ip!r}") from None
    addrs = list(dict.fromkeys(addrs))
    return dns, addrs


def permitted_networks(ips: list[str], prefix: int | None = None) -> list[str]:
    """The IP subtrees the CA permits: each LAN address widened to its subnet (default /24), loopback as a /32."""
    prefix = lan_prefix() if prefix is None else int(prefix)
    if not 8 <= prefix <= 32:
        raise ValueError("TLS IPv4 prefix must be between 8 and 32")
    nets: list[str] = []
    for ip in ips:
        addr = ipaddress.ip_address(ip)
        net = ipaddress.ip_network(f"{ip}/32" if addr.is_loopback else f"{ip}/{prefix}", strict=False)
        if str(net) not in nets:
            nets.append(str(net))
    return nets


def _dns_covered(name: str, permitted: set[str]) -> bool:
    """RFC 5280 DNS constraint: the name itself or any name below it."""
    name = name.lower()
    return any(name == p or name.endswith("." + p) for p in permitted)


def _ip_covered(ip: str, nets: set[str]) -> bool:
    addr = ipaddress.ip_address(ip)
    return any(addr in ipaddress.ip_network(net, strict=False) for net in nets)


# ------------------------------------------------------------------------------------ files
def tls_dir_from_env() -> Path | None:
    if os.environ.get("SF_TLS_DIR"):
        return Path(os.environ["SF_TLS_DIR"])
    if os.environ.get("SF_HOME"):
        return Path(os.environ["SF_HOME"]) / "tls"
    return None


def write_private(path: Path, data: bytes) -> None:
    """Write a key file at mode 0600, atomically (the temp file is 0600 from the start)."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _write_public(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _prepare_dir(tls_dir: Path) -> None:
    tls_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(tls_dir, 0o700)


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def thumbprint(crt: Path) -> str:
    """SHA-1 of the certificate's DER, upper-case hex: the id `certutil -delstore` and the Windows UI show."""
    pem = Path(crt).read_text(encoding="ascii", errors="replace")
    match = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", pem, re.S)
    if not match:
        raise ValueError(f"{crt} holds no PEM certificate")
    return hashlib.sha1(base64.b64decode("".join(match.group(1).split()))).hexdigest().upper()


def _common_name(name: str) -> str:
    """X.509 CN is at most 64 bytes; full DNS names stay in SANs and NameConstraints."""
    if len(name.encode("ascii")) <= 64:
        return name
    return name[:51] + "-" + hashlib.sha256(name.encode("ascii")).hexdigest()[:12]


def _ca_name(host: str, now: dt.datetime) -> str:
    return _common_name(f"SprintForge local CA {host} {now:%Y-%m-%d}")


# ------------------------------------------------------------------------------------ cryptography backend
def _crypto_not_after(cert: Any) -> dt.datetime:
    value = getattr(cert, "not_valid_after_utc", None)
    return value if value is not None else cert.not_valid_after.replace(tzinfo=dt.timezone.utc)


def _crypto_info(ca_crt: Path) -> dict[str, Any]:
    cert = x509.load_pem_x509_certificate(ca_crt.read_bytes())
    dns, ips = set(), set()
    try:
        constraints = cert.extensions.get_extension_for_class(x509.NameConstraints).value
        for item in constraints.permitted_subtrees or []:
            if isinstance(item, x509.DNSName):
                dns.add(item.value.lower())
            elif isinstance(item, x509.IPAddress):
                ips.add(str(item.value))
    except x509.ExtensionNotFound:
        pass
    before = getattr(cert, "not_valid_before_utc", None) or cert.not_valid_before.replace(tzinfo=dt.timezone.utc)
    return {"not_before": before, "not_after": _crypto_not_after(cert), "serial": format(cert.serial_number, "x"), "dns": dns, "ip_nets": ips,
            "subject": cert.subject.rfc4514_string()}


def _crypto_make_ca(tls_dir: Path, dns: list[str], nets: list[str], now: dt.datetime) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, ORG),
                      x509.NameAttribute(NameOID.COMMON_NAME, _ca_name(dns[0], now))])
    permitted = [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_network(net)) for net in nets]
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - SKEW).not_valid_after(now + dt.timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    write_private(tls_dir / "ca.key", key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                        serialization.NoEncryption()))
    _write_public(tls_dir / "ca.crt", cert.public_bytes(serialization.Encoding.PEM))


def _crypto_make_leaf(tls_dir: Path, dns: list[str], ips: list[str], now: dt.datetime) -> dt.datetime:
    ca_cert = x509.load_pem_x509_certificate((tls_dir / "ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key((tls_dir / "ca.key").read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    not_after = _crypto_not_after(ca_cert)
    san = [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, ORG),
                                     x509.NameAttribute(NameOID.COMMON_NAME, _common_name(dns[0]))]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - SKEW).not_valid_after(not_after)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    write_private(tls_dir / "leaf.key", key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                          serialization.NoEncryption()))
    _write_public(tls_dir / "leaf.crt", cert.public_bytes(serialization.Encoding.PEM))
    return not_after


# ------------------------------------------------------------------------------------ openssl CLI backend
def _openssl() -> str:
    tool = shutil.which("openssl")
    if not tool:
        raise RuntimeError("neither the cryptography package nor the openssl command is available")
    return tool


def _run_openssl(args: list[str]) -> str:
    old = os.umask(0o077) if os.name == "posix" else None  # keys are born 0600
    try:
        done = subprocess.run([_openssl(), *args], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"openssl {args[0]} timed out after 60 s") from exc
    finally:
        if old is not None:
            os.umask(old)
    if done.returncode != 0:
        raise RuntimeError(f"openssl {args[0]} failed: {done.stderr.strip()[-400:]}")
    return done.stdout


def _openssl_info(ca_crt: Path) -> dict[str, Any]:
    out = _run_openssl(["x509", "-in", str(ca_crt), "-noout", "-startdate", "-enddate", "-serial", "-subject", "-ext", "nameConstraints"])
    end = re.search(r"notAfter=(.+)", out)
    begin = re.search(r"notBefore=(.+)", out)
    serial = re.search(r"serial=([0-9A-Fa-f]+)", out)
    subject = re.search(r"subject=(.+)", out)
    not_after = dt.datetime.strptime(end.group(1).strip(), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
    dns = {m.lower() for m in re.findall(r"DNS:([A-Za-z0-9.-]+)", out)}
    ips = set()
    for addr, mask in re.findall(r"IP:([0-9.]+)/([0-9.]+)", out):
        ips.add(str(ipaddress.ip_network(f"{addr}/{mask}", strict=False)))
    not_before = dt.datetime.strptime(begin.group(1).strip(), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
    return {"not_before": not_before, "not_after": not_after, "serial": serial.group(1).lower().lstrip("0") or "0" if serial else "",
            "dns": dns, "ip_nets": ips, "subject": subject.group(1).strip() if subject else ""}


def _openssl_make_ca(tls_dir: Path, dns: list[str], nets: list[str], now: dt.datetime) -> None:
    subnets = [ipaddress.ip_network(net) for net in nets]
    permitted = ", ".join([f"permitted;DNS:{d}" for d in dns]
                          + [f"permitted;IP:{n.network_address}/{n.netmask}" for n in subnets])
    with tempfile.TemporaryDirectory(dir=tls_dir) as work:
        cnf = Path(work) / "ca.cnf"
        cnf.write_text("[req]\ndistinguished_name = dn\nprompt = no\n[dn]\n[v3_ca]\n"
                       "basicConstraints = critical, CA:TRUE, pathlen:0\n"
                       "keyUsage = critical, keyCertSign, cRLSign\n"
                       "subjectKeyIdentifier = hash\n"
                       f"nameConstraints = critical, {permitted}\n", encoding="ascii")
        key, crt = Path(work) / "ca.key", Path(work) / "ca.crt"
        _run_openssl(["req", "-x509", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                      "-keyout", str(key), "-out", str(crt), "-days", str(CA_DAYS), "-sha256",
                      "-set_serial", "0x" + os.urandom(16).hex(), "-subj", f"/O={ORG}/CN={_ca_name(dns[0], now)}",
                      "-config", str(cnf), "-extensions", "v3_ca"])
        write_private(tls_dir / "ca.key", key.read_bytes())
        _write_public(tls_dir / "ca.crt", crt.read_bytes())


def _openssl_make_leaf(tls_dir: Path, dns: list[str], ips: list[str], now: dt.datetime) -> dt.datetime:
    not_after = _openssl_info(tls_dir / "ca.crt")["not_after"]
    days = max(1, (not_after - now).days)
    san = ", ".join([f"DNS:{d}" for d in dns] + [f"IP:{ip}" for ip in ips])
    with tempfile.TemporaryDirectory(dir=tls_dir) as work:
        req_cnf, ext_cnf = Path(work) / "req.cnf", Path(work) / "leaf.cnf"
        req_cnf.write_text("[req]\ndistinguished_name = dn\nprompt = no\n[dn]\n", encoding="ascii")
        ext_cnf.write_text("[v3_leaf]\nbasicConstraints = critical, CA:FALSE\nkeyUsage = critical, digitalSignature\n"
                           "extendedKeyUsage = serverAuth\nsubjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\n"
                           f"subjectAltName = {san}\n", encoding="ascii")
        key, csr, crt = Path(work) / "leaf.key", Path(work) / "leaf.csr", Path(work) / "leaf.crt"
        _run_openssl(["req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                      "-keyout", str(key), "-out", str(csr), "-subj", f"/O={ORG}/CN={_common_name(dns[0])}", "-config", str(req_cnf)])
        _run_openssl(["x509", "-req", "-in", str(csr), "-CA", str(tls_dir / "ca.crt"), "-CAkey", str(tls_dir / "ca.key"),
                      "-set_serial", "0x" + os.urandom(16).hex(), "-days", str(days), "-sha256",
                      "-extfile", str(ext_cnf), "-extensions", "v3_leaf", "-out", str(crt)])
        write_private(tls_dir / "leaf.key", key.read_bytes())
        _write_public(tls_dir / "leaf.crt", crt.read_bytes())
    return min(not_after, now + dt.timedelta(days=days))


# ------------------------------------------------------------------------------------ public API
def pick_backend(name: str = "auto") -> str:
    if name == "auto":
        return "cryptography" if HAVE_CRYPTOGRAPHY else "openssl"
    if name == "cryptography" and not HAVE_CRYPTOGRAPHY:
        raise RuntimeError("the cryptography package is not installed")
    return name


def ca_info(tls_dir: Path, backend: str = "auto") -> dict[str, Any] | None:
    """not_after, serial (hex), subject, thumbprint (SHA-1), and the permitted dns names and ip networks,
    or None without a CA."""
    crt = Path(tls_dir) / "ca.crt"
    if not crt.is_file() or not (Path(tls_dir) / "ca.key").is_file():
        return None
    info = _crypto_info(crt) if pick_backend(backend) == "cryptography" else _openssl_info(crt)
    info["thumbprint"] = thumbprint(crt)
    return info


def uncovered(info: dict[str, Any], dns: list[str], ips: list[str]) -> list[str]:
    """The names and addresses the CA's NameConstraints do not permit."""
    return ([d for d in dns if not _dns_covered(d, info["dns"])]
            + [ip for ip in ips if not _ip_covered(ip, info["ip_nets"])])


def ca_problem(info: dict[str, Any] | None, dns: list[str], ips: list[str], now: dt.datetime | None = None) -> str | None:
    """Why sfctl start would make the CA again, or None when it still serves these names."""
    if info is None:
        return "no CA yet"
    now = now or _utcnow()
    if info.get("not_before", now) > now:
        return "the CA is not yet valid; check the system clock"
    if info["not_after"] - now < CA_MIN_LEFT:
        return f"the CA expires {info['not_after']:%Y-%m-%d}"
    missing = uncovered(info, dns, ips)
    if missing:
        return "the CA does not cover " + ", ".join(missing)
    return None


def ca_blocker(info: dict[str, Any] | None, dns: list[str], ips: list[str], now: dt.datetime | None = None) -> str | None:
    """Why no leaf can be issued under the current CA (missing, expired, or not covering a name or the
    address), or None. A CA that merely expires soon still signs leaves; ca_problem() flags it for sfctl start."""
    if info is None:
        return "there is no CA yet"
    now = now or _utcnow()
    if info.get("not_before", now) > now:
        return "the CA is not yet valid; check the system clock and run sprintforge fix"
    if info["not_after"] <= now + SKEW:
        return f"the CA expired {info['not_after']:%Y-%m-%d %H:%M} UTC"
    missing = uncovered(info, dns, ips)
    if missing:
        permits = ", ".join(sorted(info["dns"]) + sorted(info["ip_nets"]))
        return f"the CA does not cover {', '.join(missing)} (it permits {permits})"
    return None


def _ca_summary(tls_dir: Path, backend: str, created: bool, reason: str | None) -> dict[str, Any]:
    info = ca_info(tls_dir, backend)
    return {"created": created, "reason": reason, "serial": info["serial"], "thumbprint": info["thumbprint"],
            "not_after": info["not_after"], "subject": info["subject"], "backend": backend,
            "permits": sorted(info["dns"]) + sorted(info["ip_nets"])}


def ensure_ca(tls_dir: Path, hostnames: list[str] | None = None, ips: list[str] | None = None,
              backend: str = "auto", prefix: int | None = None, create: bool = True) -> dict[str, Any]:
    """The CA for these names. With create (sfctl start, setup's init) a missing, nearly expired or
    no-longer-covering CA is made again, the old pair kept as *.prev, and IMPORT-CA.txt written next to
    ca.crt. Without create (the leaf command) the CA is never touched: CAError says what is wrong.
    Returns {created, reason, serial, thumbprint, not_after, subject, backend, permits}."""
    tls_dir = Path(tls_dir)
    backend = pick_backend(backend)
    dns, addrs = wanted(hostnames, ips)
    nets = permitted_networks(addrs, prefix)
    now = _utcnow()
    if not create:
        blocker = ca_blocker(ca_info(tls_dir, backend), dns, addrs, now)
        if blocker:
            raise CAError(f"{blocker} in {tls_dir}. The leaf command never makes or replaces the CA. {NEW_CA_HINT}")
        return _ca_summary(tls_dir, backend, False, ca_problem(ca_info(tls_dir, backend), dns, addrs, now))
    _prepare_dir(tls_dir)
    reason = ca_problem(ca_info(tls_dir, backend), dns, addrs, now)
    if reason:
        for name in ("ca.crt", "ca.key"):
            if (tls_dir / name).exists():
                os.replace(tls_dir / name, tls_dir / (name + ".prev"))
        (_crypto_make_ca if backend == "cryptography" else _openssl_make_ca)(tls_dir, dns, nets, now)
    summary = _ca_summary(tls_dir, backend, bool(reason), reason)
    if reason or not (tls_dir / IMPORT_FILE).is_file():
        write_import_lines(tls_dir, summary)
    return summary


def issue_leaf(tls_dir: Path, hostnames: list[str] | None = None, ips: list[str] | None = None,
               backend: str = "auto", prefix: int | None = None, create_ca: bool = False) -> dict[str, Any]:
    """Issue a fresh leaf for today's names under the current CA. The CA is only made when create_ca is
    set (sfctl start passes it through ensure_ca instead); otherwise a CA that cannot sign for these names
    raises CAError. Returns {ca, dns, ips, leaf_not_after}; ca["reason"] names a CA that expires soon."""
    ca = ensure_ca(tls_dir, hostnames, ips, backend, prefix, create=create_ca)
    dns, addrs = wanted(hostnames, ips)
    maker = _crypto_make_leaf if ca["backend"] == "cryptography" else _openssl_make_leaf
    not_after = maker(Path(tls_dir), dns, addrs, _utcnow())
    return {"ca": ca, "dns": dns, "ips": addrs, "leaf_not_after": not_after}


def import_lines(info: dict[str, Any]) -> list[str]:
    return ["On each Windows laptop that opens the box page, import the CA for your user (no admin needed):",
            "  certutil -user -addstore Root ca.crt",
            "After the review, remove it again:",
            f"  certutil -user -delstore Root {info['thumbprint']}"]


def write_import_lines(out_dir: Path, info: dict[str, Any]) -> Path:
    """IMPORT-CA.txt next to a ca.crt: the Windows import and removal lines for this CA (no secret in it)."""
    target = Path(out_dir) / IMPORT_FILE
    text = "\n".join([f"SprintForge box CA, valid until {info['not_after']:%Y-%m-%d} (SHA-1 {info['thumbprint']}).",
                      "Run these in a normal (not admin) Command Prompt, in the folder that holds ca.crt.", "",
                      *import_lines(info)]) + "\n"
    _write_public(target, text.encode("ascii"))
    return target


def export_ca(tls_dir: Path, out_dir: Path) -> Path:
    """Copy ca.crt (public, never the key) to out_dir/ca.crt, with IMPORT-CA.txt beside it."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "ca.crt"
    shutil.copyfile(Path(tls_dir) / "ca.crt", target)
    info = ca_info(tls_dir)
    if info is not None:
        write_import_lines(out_dir, info)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SprintForge local CA and leaf cert for the box edge.")
    parser.add_argument("command", choices=("init", "leaf", "export", "show"))
    parser.add_argument("--dir", help="TLS folder (default SF_TLS_DIR, else $SF_HOME/tls)")
    parser.add_argument("--host", action="append", help="DNS name to cover (repeatable; default this machine's hostname)")
    parser.add_argument("--ip", action="append", help="IPv4 address to cover (repeatable; default SF_LAN_IP, else the "
                                                      "default-route IP)")
    parser.add_argument("--prefix", type=int, help="init: subnet size the CA permits around each address "
                                                   "(default SF_LAN_PREFIX, else 24)")
    parser.add_argument("--backend", choices=("auto", "cryptography", "openssl"), default="auto")
    parser.add_argument("--out", help="export: folder that receives ca.crt")
    args = parser.parse_args(argv)
    if os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP")) == "1" and args.command in ("init", "leaf"):
        print("air-gapped mode: on-box only; no certificate work needed")
        return 0
    tls_dir = Path(args.dir) if args.dir else tls_dir_from_env()
    if tls_dir is None:
        print("box-only command: set SF_TLS_DIR or SF_HOME, or pass --dir")
        return 2
    if args.prefix is not None and not 8 <= args.prefix <= 32:
        print("--prefix must be between 8 and 32")
        return 2
    try:
        if args.command == "show":
            info = ca_info(tls_dir, args.backend)
            if info is None:
                print(f"no CA in {tls_dir}")
                return 1
            dns, addrs = wanted(args.host, args.ip)
            print(f"CA {info['subject']} serial {info['serial']} valid until {info['not_after']:%Y-%m-%d %H:%M} UTC")
            print(f"thumbprint (SHA-1): {info['thumbprint']}")
            print("permits: " + ", ".join(sorted(info["dns"]) + sorted(info["ip_nets"])))
            problem = ca_problem(info, dns, addrs)
            print("status: " + (problem or "covers the current names"))
            return 1 if problem else 0
        if args.command == "export":
            if ca_info(tls_dir, args.backend) is None:
                print(f"no CA in {tls_dir}; run: sfctl start")
                return 1
            target = export_ca(tls_dir, Path(args.out) if args.out else Path.cwd())
            print(f"wrote {target} and {target.with_name(IMPORT_FILE)}")
            print("\n".join(import_lines(ca_info(tls_dir, args.backend))))
            return 0
        if args.command == "init":
            ca = ensure_ca(tls_dir, args.host, args.ip, args.backend, args.prefix, create=True)
            print(("created" if ca["created"] else "kept") + f" CA serial {ca['serial']}, valid until {ca['not_after']:%Y-%m-%d}"
                  + (f" ({ca['reason']})" if ca["reason"] else "") + f"; permits {', '.join(ca['permits'])}")
            if ca["created"]:
                print("\n".join(import_lines(ca)))
                print(f"(also in {tls_dir / IMPORT_FILE})")
            return 0
        done = issue_leaf(tls_dir, args.host, args.ip, args.backend)      # never makes or replaces the CA
        ca = done["ca"]
        print(f"leaf for {', '.join(done['dns'] + done['ips'])} valid until {done['leaf_not_after']:%Y-%m-%d}")
        if ca["reason"]:
            print(f"NOTE: {ca['reason']}; sfctl start will make a new CA.")
        return 0
    except (RuntimeError, OSError, ValueError) as exc:
        backend = ("cryptography" if HAVE_CRYPTOGRAPHY else "openssl") if args.backend == "auto" else args.backend
        print(f"tls_ca: {args.command} in {tls_dir} ({backend}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
