"""Checks for controller/tls_ca.py: python controller/tests/test_tls_ca.py (unittest, no network).

Runs every check once per backend that is available here: the cryptography package and the openssl
command line. Covers the CA and leaf files, the critical NameConstraints (the LAN /24 around SF_LAN_IP,
the hostname, localhost and 127.0.0.1), the 30-day validity, key file modes (POSIX only), IMPORT-CA.txt
next to ca.crt, a leaf for a new address inside the subnet under the same CA, the rule that the leaf
command never makes or replaces the CA (2026-10-14), a new CA only through ensure_ca(create=True) (what
sfctl start calls), and real TLS handshakes that accept the box names and refuse anything outside the
constraints.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import io
import ipaddress
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tls_ca  # noqa: E402

BACKENDS = [b for b, ok in (("cryptography", tls_ca.HAVE_CRYPTOGRAPHY), ("openssl", bool(shutil.which("openssl")))) if ok]
HOSTS, IPS = ["sfbox"], ["192.168.50.7"]
NETS = {"192.168.50.0/24", "127.0.0.1/32"}


def make(tls_dir: Path, backend: str, ips: list[str] | None = None, hosts: list[str] | None = None) -> dict:
    """What sfctl start does: the CA (made when needed), then a leaf. Returns the leaf summary with that CA."""
    ca = tls_ca.ensure_ca(tls_dir, hosts or HOSTS, ips or IPS, backend, create=True)
    leaf = tls_ca.issue_leaf(tls_dir, hosts or HOSTS, ips or IPS, backend)
    return {**leaf, "ca": ca}


def files(tls_dir: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(Path(tls_dir).iterdir()) if p.is_file()}


def handshake(tls_dir: Path, server_name: str, cert: Path | None = None, key: Path | None = None) -> None:
    """Serve one TLS handshake with the leaf (or the given pair) and connect as a client trusting only ca.crt."""
    server_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server_ctx.load_cert_chain(str(cert or tls_dir / "leaf.crt"), str(key or tls_dir / "leaf.key"))
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]

    def serve() -> None:
        conn, _ = listener.accept()
        try:
            with server_ctx.wrap_socket(conn, server_side=True):
                pass
        except (ssl.SSLError, OSError):
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        client_ctx = ssl.create_default_context(cafile=str(tls_dir / "ca.crt"))
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            with client_ctx.wrap_socket(raw, server_hostname=server_name):
                pass
    finally:
        thread.join(5)
        listener.close()


def forge_leaf(tls_dir: Path, san: list) -> tuple[Path, Path]:
    """A leaf signed with ca.key for the given SAN entries, outside tls_ca's own rules."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    ca_cert = x509.load_pem_x509_certificate((tls_dir / "ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key((tls_dir / "ca.key").read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    forged = (x509.CertificateBuilder()
              .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "forged")]))
              .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - dt.timedelta(hours=1)).not_valid_after(now + dt.timedelta(days=1))
              .add_extension(x509.SubjectAlternativeName(san), critical=False)
              .sign(ca_key, hashes.SHA256()))
    cert, pem_key = tls_dir / "forged.crt", tls_dir / "forged.key"
    cert.write_bytes(forged.public_bytes(serialization.Encoding.PEM))
    pem_key.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    return cert, pem_key


class TlsCaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "tls"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_backends_available(self) -> None:
        self.assertTrue(BACKENDS, "need the cryptography package or the openssl command")

    def test_first_box_hostname_reproduces_old_failure_and_now_works(self) -> None:
        # probe.json: one enp128s31f6 interface, default via a /24 gateway; the address is a documentation stand-in.
        host = "lab-linux-Example-Workstation-00001"
        for backend in BACKENDS:
            with self.subTest(backend=backend), mock.patch.dict(os.environ, {"SF_LAN_IP": "", "SF_LAN_PREFIX": ""}), \
                    mock.patch.object(tls_ca.socket, "gethostname", return_value=host), \
                    mock.patch.object(tls_ca.socket, "getfqdn", return_value=host), \
                    mock.patch.object(tls_ca, "probe_default_route", return_value="203.0.113.188"):
                dns, ips = tls_ca.wanted()
                self.assertEqual(dns, [host.lower(), "localhost"])
                self.assertEqual(ips, ["203.0.113.188", "127.0.0.1"])
                self.assertEqual(tls_ca.permitted_networks(ips), ["203.0.113.0/24", "127.0.0.1/32"])
                old_name = "SprintForge local CA %s 2026-10-19" % host.lower()
                self.assertEqual(len(old_name), 67)
                with mock.patch.object(tls_ca, "_ca_name", return_value=old_name), \
                        self.assertRaises((ValueError, RuntimeError)) as caught:
                    tls_ca.ensure_ca(self.dir / (backend + "-old"), backend=backend)
                self.assertRegex(str(caught.exception), r"64|string too long")
                path = self.dir / backend
                ca = tls_ca.ensure_ca(path, backend=backend)
                self.assertTrue(ca["created"])
                tls_ca.issue_leaf(path, backend=backend)
                handshake(path, host.lower())
                handshake(path, "203.0.113.188")

    def test_long_fqdn_keeps_full_san_and_constraints(self) -> None:
        host = "a" * 63 + ".example.test"
        for backend in BACKENDS:
            path = self.dir / backend
            tls_ca.ensure_ca(path, [host], [], backend)
            tls_ca.issue_leaf(path, [host], [], backend)
            self.assertIn(host, tls_ca.ca_info(path, backend)["dns"])
            handshake(path, host)

    def test_unusual_networks_on_both_backends(self) -> None:
        cases = [([], 24, {"127.0.0.1/32"}),
                 (["100.64.12.7"], 20, {"100.64.0.0/20", "127.0.0.1/32"}),
                 (["203.0.113.188", "10.4.5.6"], 16, {"203.0.0.0/16", "10.4.0.0/16", "127.0.0.1/32"})]
        for backend in BACKENDS:
            for i, (ips, prefix, nets) in enumerate(cases):
                with self.subTest(backend=backend, ips=ips, prefix=prefix):
                    path = self.dir / backend / str(i)
                    tls_ca.ensure_ca(path, HOSTS, ips, backend, prefix)
                    tls_ca.issue_leaf(path, HOSTS, ips, backend, prefix)
                    self.assertEqual(tls_ca.ca_info(path, backend)["ip_nets"], nets)
                    handshake(path, ips[0] if ips else "localhost")

    def test_default_route_selects_one_interface_and_offline_uses_loopback(self) -> None:
        with mock.patch.dict(os.environ, {"SF_LAN_IP": ""}), \
                mock.patch.object(tls_ca, "current_ips", return_value=["10.0.0.7", "100.64.2.3"]), \
                mock.patch.object(tls_ca, "probe_default_route", return_value="100.64.2.3"):
            self.assertEqual(tls_ca.wanted(HOSTS)[1], ["100.64.2.3", "127.0.0.1"])
        with mock.patch.dict(os.environ, {"SF_LAN_IP": ""}), \
                mock.patch.object(tls_ca.socket, "socket", side_effect=OSError("no route")):
            self.assertEqual(tls_ca.wanted(HOSTS)[1], ["127.0.0.1"])

    def test_bad_inputs_are_clear_and_do_not_move_an_existing_ca(self) -> None:
        make(self.dir, BACKENDS[0])
        before = files(self.dir)
        for kwargs, message in (({"prefix": 33}, "prefix"), ({"ips": ["::1"]}, "IPv4"),
                                ({"hostnames": ["bad/name"]}, "hostname")):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                args = dict(hostnames=HOSTS, ips=IPS, backend=BACKENDS[0])
                args.update(kwargs)
                tls_ca.ensure_ca(self.dir, **args)
            self.assertEqual(files(self.dir), before)

    def test_cli_error_names_backend_and_directory(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(tls_ca.main(["init", "--dir", str(self.dir), "--ip", "bad-ip"]), 1)
        self.assertIn("tls_ca: init in", err.getvalue())
        self.assertIn("invalid TLS IPv4", err.getvalue())

    def test_ca_and_leaf(self) -> None:
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                done = make(tls_dir, backend)
                for name in ("ca.crt", "ca.key", "leaf.crt", "leaf.key", "IMPORT-CA.txt"):
                    self.assertTrue((tls_dir / name).is_file(), name)
                self.assertTrue(done["ca"]["created"])
                self.assertEqual(done["dns"], ["sfbox", "localhost"])
                self.assertEqual(done["ips"], ["192.168.50.7", "127.0.0.1"])
                info = tls_ca.ca_info(tls_dir, backend)
                self.assertEqual(info["dns"], {"sfbox", "localhost"})
                self.assertEqual(info["ip_nets"], NETS)          # the /24 around the address, loopback alone
                left = info["not_after"] - dt.datetime.now(dt.timezone.utc)
                self.assertTrue(dt.timedelta(days=29, hours=23) < left <= dt.timedelta(days=30, minutes=1), left)
                self.assertNotIn("PRIVATE", (tls_dir / "ca.crt").read_text())
                self.assertIn("PRIVATE KEY", (tls_dir / "ca.key").read_text())
                lines = (tls_dir / "IMPORT-CA.txt").read_text(encoding="ascii")
                self.assertIn("certutil -user -addstore Root ca.crt", lines)
                self.assertIn(f"certutil -user -delstore Root {info['thumbprint']}", lines)
                self.assertNotIn("PRIVATE", lines)

    @unittest.skipUnless(tls_ca.HAVE_CRYPTOGRAPHY, "needs the cryptography package to read extensions")
    def test_name_constraints_critical(self) -> None:
        from cryptography import x509
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                make(tls_dir, backend)
                ca = x509.load_pem_x509_certificate((tls_dir / "ca.crt").read_bytes())
                ext = ca.extensions.get_extension_for_class(x509.NameConstraints)
                self.assertTrue(ext.critical)
                self.assertFalse(ext.value.excluded_subtrees)
                ips = {str(t.value) for t in ext.value.permitted_subtrees if isinstance(t, x509.IPAddress)}
                self.assertEqual(ips, NETS)
                basic = ca.extensions.get_extension_for_class(x509.BasicConstraints)
                self.assertTrue(basic.critical and basic.value.ca)
                self.assertEqual(basic.value.path_length, 0)
                leaf = x509.load_pem_x509_certificate((tls_dir / "leaf.crt").read_bytes())
                san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                self.assertEqual(set(san.get_values_for_type(x509.DNSName)), {"sfbox", "localhost"})
                self.assertEqual({str(ip) for ip in san.get_values_for_type(x509.IPAddress)}, {"192.168.50.7", "127.0.0.1"})
                self.assertFalse(leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)

    @unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
    def test_openssl_text_shows_constraints(self) -> None:
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                make(tls_dir, backend)
                text = subprocess.run(["openssl", "x509", "-in", str(tls_dir / "ca.crt"), "-noout", "-text"],
                                      capture_output=True, text=True).stdout
                self.assertIn("X509v3 Name Constraints: critical", text)
                self.assertIn("IP:192.168.50.0/255.255.255.0", text)
                verify = subprocess.run(["openssl", "verify", "-CAfile", str(tls_dir / "ca.crt"), str(tls_dir / "leaf.crt")],
                                        capture_output=True, text=True)
                self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)

    def test_handshake_accepts_box_names(self) -> None:
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                make(tls_dir, backend)
                handshake(tls_dir, "localhost")
                handshake(tls_dir, "sfbox")
                handshake(tls_dir, "127.0.0.1")
                handshake(tls_dir, "192.168.50.7")
                with self.assertRaises(ssl.SSLError):
                    handshake(tls_dir, "other.example")      # not in the leaf

    @unittest.skipUnless(tls_ca.HAVE_CRYPTOGRAPHY, "needs the cryptography package to forge a leaf")
    def test_constraints_refuse_a_leaf_for_another_site(self) -> None:
        """Even a leaf signed with ca.key cannot vouch for a name or an address outside the NameConstraints."""
        from cryptography import x509
        tls_dir = self.dir / "forge"
        make(tls_dir, "cryptography")
        for name, san in (("bank.example", [x509.DNSName("bank.example")]),
                          ("10.0.0.1", [x509.IPAddress(ipaddress.ip_address("10.0.0.1"))]),
                          ("192.168.51.7", [x509.IPAddress(ipaddress.ip_address("192.168.51.7"))])):   # next /24
            with self.subTest(name=name):
                cert, key = forge_leaf(tls_dir, san)
                with self.assertRaises(ssl.SSLError) as caught:
                    handshake(tls_dir, name, cert, key)
                self.assertIn("certificate verify failed", str(caught.exception))
        cert, key = forge_leaf(tls_dir, [x509.IPAddress(ipaddress.ip_address("192.168.50.200"))])
        handshake(tls_dir, "192.168.50.200", cert, key)      # inside the permitted /24

    @unittest.skipUnless(os.name == "posix", "file modes are POSIX only")
    def test_key_modes(self) -> None:
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                make(tls_dir, backend)
                self.assertEqual(os.stat(tls_dir / "ca.key").st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(tls_dir / "leaf.key").st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(tls_dir).st_mode & 0o777, 0o700)
                self.assertEqual(os.stat(tls_dir / "ca.crt").st_mode & 0o777, 0o644)
                self.assertEqual(os.stat(tls_dir / "IMPORT-CA.txt").st_mode & 0o777, 0o644)
                tls_ca.issue_leaf(tls_dir, HOSTS, ["192.168.50.99"], backend)     # the leaf path keeps the modes
                self.assertEqual(os.stat(tls_dir / "leaf.key").st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(tls_dir / "ca.key").st_mode & 0o777, 0o600)

    def test_ip_change_inside_the_subnet_keeps_the_ca(self) -> None:
        """DHCP moves the box from .7 to .99 in the same /24: a new leaf, the same CA, nothing to import."""
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                first = make(tls_dir, backend)["ca"]
                ca_before = {n: b for n, b in files(tls_dir).items() if n.startswith("ca.")}
                moved = tls_ca.issue_leaf(tls_dir, HOSTS, ["192.168.50.99"], backend)
                self.assertFalse(moved["ca"]["created"])
                self.assertEqual(moved["ca"]["serial"], first["serial"])
                self.assertEqual(moved["ips"], ["192.168.50.99", "127.0.0.1"])
                self.assertEqual({n: b for n, b in files(tls_dir).items() if n.startswith("ca.")}, ca_before)
                handshake(tls_dir, "192.168.50.99")
                again = tls_ca.ensure_ca(tls_dir, HOSTS, ["192.168.50.99"], backend, create=True)   # sfctl start
                self.assertFalse(again["created"])
                self.assertEqual(again["serial"], first["serial"])
                self.assertFalse((tls_dir / "ca.crt.prev").exists())

    def test_leaf_never_creates_or_replaces_the_ca(self) -> None:
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                with self.assertRaises(tls_ca.CAError) as caught:       # no CA at all: the leaf makes none
                    tls_ca.issue_leaf(tls_dir, HOSTS, IPS, backend)
                self.assertIn("sfctl start", str(caught.exception))
                self.assertFalse((tls_dir / "ca.crt").exists() or (tls_dir / "ca.key").exists())
                make(tls_dir, backend)
                before = files(tls_dir)
                for hosts, ips, needle in ((HOSTS, ["10.20.30.40"], "10.20.30.40"),          # another network
                                           (["otherbox"], IPS, "otherbox")):                # another hostname
                    with self.assertRaises(tls_ca.CAError) as caught:
                        tls_ca.issue_leaf(tls_dir, hosts, ips, backend)
                    message = str(caught.exception)
                    self.assertIn(needle, message)
                    self.assertIn("Run sfctl start", message)
                    self.assertIn("192.168.50.0/24", message)          # says what the CA does permit
                    self.assertEqual(files(tls_dir), before)          # CA, leaf and IMPORT-CA.txt untouched
                    self.assertFalse((tls_dir / "ca.crt.prev").exists())
                # an expired CA is not replaced by the leaf either
                expired = tls_ca.ca_info(tls_dir, backend)
                later = expired["not_after"] + dt.timedelta(hours=2)
                with mock.patch.object(tls_ca, "_utcnow", return_value=later), self.assertRaises(tls_ca.CAError) as caught:
                    tls_ca.issue_leaf(tls_dir, HOSTS, IPS, backend)
                self.assertIn("expired", str(caught.exception))
                self.assertEqual(files(tls_dir), before)

    def test_only_create_makes_a_new_ca_on_another_network(self) -> None:
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                tls_dir = self.dir / backend
                first = make(tls_dir, backend)["ca"]
                moved = tls_ca.ensure_ca(tls_dir, HOSTS, ["10.20.30.40"], backend, create=True)   # sfctl start
                self.assertTrue(moved["created"])
                self.assertIn("10.20.30.40", moved["reason"])
                self.assertNotEqual(moved["serial"], first["serial"])
                self.assertIn("10.20.30.0/24", moved["permits"])
                self.assertTrue((tls_dir / "ca.crt.prev").is_file())
                lines = (tls_dir / "IMPORT-CA.txt").read_text(encoding="ascii")
                self.assertIn(moved["thumbprint"], lines)
                self.assertNotIn(first["thumbprint"], lines)
                tls_ca.issue_leaf(tls_dir, HOSTS, ["10.20.30.40"], backend)
                handshake(tls_dir, "10.20.30.40")
                handshake(tls_dir, "localhost")

    def test_expiry_and_coverage_rules(self) -> None:
        dns, ips = tls_ca.wanted(HOSTS, IPS)
        info = {"not_after": dt.datetime(2026, 11, 12, tzinfo=dt.timezone.utc), "dns": {"sfbox", "localhost"},
                "ip_nets": set(NETS)}
        oct13 = dt.datetime(2026, 10, 13, tzinfo=dt.timezone.utc)
        self.assertIsNone(tls_ca.ca_problem(info, dns, ips, oct13))
        self.assertIsNone(tls_ca.ca_problem(info, dns, ["192.168.50.250", "127.0.0.1"], oct13))   # same /24
        self.assertIn("192.168.51.1", tls_ca.ca_problem(info, dns, ["192.168.51.1", "127.0.0.1"], oct13))
        self.assertIn("127.0.0.2", tls_ca.ca_problem(info, dns, ["127.0.0.2"], oct13))        # loopback is a /32
        self.assertIn("expires", tls_ca.ca_problem(info, dns, ips, dt.datetime(2026, 11, 11, tzinfo=dt.timezone.utc)))
        self.assertIn("otherhost", tls_ca.ca_problem(info, ["otherhost", "localhost"], ips, oct13))
        self.assertIsNone(tls_ca.ca_problem(info, ["a.sfbox"], ips, oct13))                 # RFC 5280: below the name
        self.assertEqual(tls_ca.ca_problem(None, dns, ips), "no CA yet")
        # the leaf's rule: a CA that only expires soon still signs; an expired or missing one does not
        self.assertIsNone(tls_ca.ca_blocker(info, dns, ips, dt.datetime(2026, 11, 11, tzinfo=dt.timezone.utc)))
        self.assertIn("expired", tls_ca.ca_blocker(info, dns, ips, dt.datetime(2026, 11, 13, tzinfo=dt.timezone.utc)))
        self.assertIn("no CA", tls_ca.ca_blocker(None, dns, ips))

    def test_lan_address_and_subnet_settings(self) -> None:
        with mock.patch.dict(os.environ, {"SF_LAN_IP": "192.168.50.7", "SF_LAN_PREFIX": ""}), \
                mock.patch.object(tls_ca, "probe_default_route", return_value="10.9.8.7"):
            self.assertEqual(tls_ca.lan_ip(), "192.168.50.7")                     # the env file's value wins
            self.assertEqual(tls_ca.wanted(["sfbox"])[1], ["192.168.50.7", "127.0.0.1"])
            self.assertEqual(tls_ca.permitted_networks(["192.168.50.7", "127.0.0.1"]), ["192.168.50.0/24", "127.0.0.1/32"])
        with mock.patch.dict(os.environ, {"SF_LAN_IP": "not-an-ip", "SF_LAN_PREFIX": "16"}), \
                mock.patch.object(tls_ca, "probe_default_route", return_value="10.9.8.7"):
            self.assertEqual(tls_ca.lan_ip(), "10.9.8.7")
            self.assertEqual(tls_ca.permitted_networks(["10.9.8.7"]), ["10.9.0.0/16"])
        with mock.patch.dict(os.environ, {"SF_LAN_IP": "", "SF_LAN_PREFIX": "99"}), \
                mock.patch.object(tls_ca, "probe_default_route", return_value=None):
            self.assertIsNone(tls_ca.lan_ip())
            self.assertEqual(tls_ca.wanted(["sfbox"])[1], ["127.0.0.1"])             # offline: loopback only
            self.assertEqual(tls_ca.lan_prefix(), 24)

    def test_export_and_import_lines(self) -> None:
        backend = BACKENDS[0]
        tls_dir = self.dir / backend
        ca = make(tls_dir, backend)["ca"]
        target = tls_ca.export_ca(tls_dir, Path(self.tmp.name) / "reports")
        self.assertEqual(target.read_bytes(), (tls_dir / "ca.crt").read_bytes())
        lines = "\n".join(tls_ca.import_lines(ca))
        self.assertIn("certutil -user -addstore Root ca.crt", lines)
        der = ssl.PEM_cert_to_DER_cert((tls_dir / "ca.crt").read_text(encoding="ascii"))
        self.assertEqual(ca["thumbprint"], hashlib.sha1(der).hexdigest().upper())   # what certutil and sfsetup's REMOVE-CA.txt use
        self.assertIn(f"certutil -user -delstore Root {ca['thumbprint']}", lines)
        beside = (target.parent / "IMPORT-CA.txt").read_text(encoding="ascii")
        self.assertIn(f"certutil -user -delstore Root {ca['thumbprint']}", beside)
        self.assertFalse(any(p.name.endswith(".key") for p in target.parent.iterdir()))

    @unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
    def test_auto_falls_back_to_openssl(self) -> None:
        with mock.patch.object(tls_ca, "HAVE_CRYPTOGRAPHY", False):
            ca = tls_ca.ensure_ca(self.dir / "auto", HOSTS, IPS, create=True)
            tls_ca.issue_leaf(self.dir / "auto", HOSTS, IPS)
        self.assertEqual(ca["backend"], "openssl")
        handshake(self.dir / "auto", "sfbox")

    def test_cli(self) -> None:
        backend = BACKENDS[0]
        args = ["--dir", str(self.dir / "cli"), "--host", "sfbox", "--ip", "192.168.50.7", "--backend", backend]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(tls_ca.main(["leaf", *args]), 1)              # no CA yet: the leaf makes none
            self.assertFalse((self.dir / "cli" / "ca.crt").exists())
            self.assertEqual(tls_ca.main(["init", *args]), 0)
            self.assertEqual(tls_ca.main(["leaf", *args]), 0)
            self.assertEqual(tls_ca.main(["show", *args]), 0)
            self.assertEqual(tls_ca.main(["export", *args, "--out", str(Path(self.tmp.name) / "out")]), 0)
            before = files(self.dir / "cli")
            moved = ["--dir", str(self.dir / "cli"), "--host", "sfbox", "--ip", "10.20.30.40", "--backend", backend]
            self.assertEqual(tls_ca.main(["leaf", *moved]), 1)
            self.assertEqual(files(self.dir / "cli"), before)
        self.assertIn("Run sfctl start", err.getvalue())
        self.assertIn("certutil -user -addstore Root ca.crt", out.getvalue())
        self.assertIn("192.168.50.0/24", out.getvalue())
        self.assertNotIn("PRIVATE", out.getvalue() + err.getvalue())
        self.assertTrue((Path(self.tmp.name) / "out" / "ca.crt").is_file())
        self.assertTrue((Path(self.tmp.name) / "out" / "IMPORT-CA.txt").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
