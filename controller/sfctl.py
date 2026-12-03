"""sfctl: run SprintForge on the box (Sprint 2, 2026-10-13; no-systemd mode and kiosk 2026-10-14).

    sfctl [--no-systemd] COMMAND ...
    sprintforge start [--no-arm] [--wait 300] [--kiosk] [--browser auto]
                                            fresh professor token (and no waiting ticket) and internal secret when
                                            SprintForge was not running, CA check, leaf cert, start
                                            sprintforge.target, wait for /health, arm, print URLs; --kiosk then
                                            opens the box's own browser at the kiosk page
    sprintforge prof-ticket [--pin]               print one one-time professor ticket for a launcher (docs/launcher.md);
                                            --pin first prints the HTTPS leaf's SHA-256
    sprintforge prof-revoke                       sign every professor browser out now: a new professor token
    sprintforge prof-add USERNAME [--name "Display name"] [--password-stdin]
                                            a professor account for the sign-in form (docs/professor-accounts.md);
                                            the password is asked twice (getpass), or read from one stdin line
    sprintforge prof-passwd USERNAME [--password-stdin]   a new password; that account's sign-ins end
    sprintforge prof-disable USERNAME             no more sign-ins for it, and its current ones end (records stay)
    sprintforge prof-enable USERNAME              allow sign-ins again (prof-enable Duke: the test account, on by
                                            default; prof-disable Duke before real student data)
    sprintforge prof-list                         the accounts (never a password or a hash); it marks the ones made
                                                  on the page's Create account form ("created on the web page")
    sprintforge db-backfill                       copy the saved session files into the database (counts only;
                                            safe to run again; db/README.md)
    sprintforge backup [--restore FOLDER [--quarantine-newer]]
                                            copy the database and the professor data (sessions, class lists,
                                            attempts, question banks, courses, the saved setup) into
                                            $SF_HOME/backups/<UTC time>/; the newest 5 are kept. Backup and restore
                                            both refuse unless SprintForge is stopped (sprintforge stop first).
                                            --restore puts a backup back; it refuses when session or attempt files
                                            are newer than the backup, unless --quarantine-newer moves them into
                                            $SF_HOME/backups/quarantine/<UTC time>/ (docs/handover-plan.md)
    sprintforge kiosk [--browser auto]            only open the box's own browser at http://127.0.0.1:<kiosk port>/?mode=live#/student
    sprintforge open student|professor            separate desktop browser windows; professor signs in automatically
    sprintforge stop                              stop the target and every sf-* unit (frees all VRAM)
    sprintforge status                            units, health, profile, app version
    sprintforge logs [UNIT] [-n 200] [-f]         journalctl --user for the sf-* units
    sprintforge doctor [--no-start]               PASS / FAIL checks, plus the footprint and the team quota; exits 1 on any FAIL
    sfctl bench                             runs deploy/ubuntu/bench_client.py when present, records the result
    sfctl rollback [--to VERSION] [--list]  points app/current at the previous version
                  [--legacy-ports]          a release from before 2026-11-09 (8443/8444) is refused without it
    sprintforge arm [--profile P2] [--wait 300]   governor: wait for /health, measure, pick P0-P3, write governor.json,
                                            start or stop sf-tts
    sfctl explain STEP [--lines 60]         asks the local llama3.2 to explain a failed log; advisory only
    sprintforge collect [--to DIR] [--crash UNIT] [--reason TEXT]
                                            a diagnostic bundle (sfsetup's diag.py) in $SF_HOME/diag/pending, and
                                            everything pending copied to the stick (or DIR); sf-diag@.service
                                            runs it with --crash when a unit fails, the edge's Save to USB with
                                            --reason save-to-usb. Exit 0 on the stick, 5 kept on the box only
                                            (contract 10f, 10g)
    sprintforge selftest [--json PATH] [--frames DIR] [--min-fps N] [--timeout S] [--progress]
                                            a short headless exam (controller/selftest.py, run with the backend
                                            venv python) against the kiosk listener; exit 0 pass, 1 a check
                                            failed, 2 it could not run (contract 10g)

Contract: deploy/ubuntu/CONTRACT.md sections 2, 4, 10, 10b, 10e and 10f. Everything wraps `systemctl --user`
(units sf-ollama, sf-backend, sf-gateway, sf-edge, sf-tts and sprintforge.target from
deploy/ubuntu/systemd/). Box-only: on Windows every command prints "box-only command" and exits 2.

Without systemd (SF_NO_SYSTEMD=1 or --no-systemd: the Docker and WSL tests) the rendered units in
$SF_HOME/units run under sfsetup's foreground supervisor: `start` runs them in this terminal until
Ctrl-C (or `sprintforge stop` from another terminal, through a pid file in the runtime dir), doctor skips the
unit checks and starts nothing, and logs read $SF_HOME/logs/<unit>.log. Without linger the user units
run while the team is logged in, which is the normal case on the box (contract 10e). A fresh shell finds
the supervisor too: setup with --no-systemd writes SF_NO_SYSTEMD=1 into $SF_HOME/env (the bin/sfctl
wrapper exports it), and a live supervisor.pid in $XDG_RUNTIME_DIR/sprintforge or $SF_HOME/run/sprintforge
switches sfctl to the no-systemd path even without it (an env file from an older setup).

Kiosk (contract 10e): the box has a desktop, so the kiosk is the team session's own browser: Firefox
or Chromium with their kiosk flag and a profile of their own under $SF_HOME/kiosk, else xdg-open. It
needs a desktop session in this terminal (DISPLAY or WAYLAND_DISPLAY). localhost is a secure context,
so the microphone works with no certificate import. Nothing is installed for it.

Stdlib only, plus controller/governor.py and controller/tls_ca.py (and sfsetup's units.py and probe.py
from $SF_HOME/tools/sfsetup.d when they are there).

Doctor labels: PASS, FAIL (counts toward the exit code), SKIP (not applicable here), and WARN for a
flagged upgrade that did not pass: it stays off, and the floor is unaffected. The governor starts sf-tts
only after a doctor PASS for it. The footprint and quota checks WARN, never FAIL, unless the team has
under 2 GB left.

The professor token goes to SF_PROF_TOKEN_FILE (0600, under $XDG_RUNTIME_DIR). `start` writes a new one (and clears
the waiting one-time tickets) whenever SprintForge was not running, so a professor sign-in ends at the next real
start; `prof-revoke` ends it at once. The token is never printed: the edge accepts GET /prof?token= only on the
kiosk listener (127.0.0.1), for `open professor` and the app window. A laptop signs in with a one-time ticket.
Reports written here (state/, the stick's reports/) carry metadata and measurements, never student text.

Professor accounts (docs/professor-accounts.md) live in sprintforge.db under SF_DATA_DIR (controller/prof_accounts.py).
On box-like profiles `start` and `status` print one line while an enabled test account exists ("Test professor
account Duke is ON ..."). Passwords are read with getpass or from stdin, never from argv, and never printed.

Internal secret (contract section 9, box-like profiles box and laptop8g only; the laptop is unchanged):
`start` writes a fresh secrets.token_urlsafe(32) to SF_INTERNAL_SECRET_FILE (default
$XDG_RUNTIME_DIR/sprintforge/internal-secret, file 0600, folder 0700) before any service starts. When a
SprintForge service already runs, the secret it read at startup is kept instead, so they keep agreeing.
`doctor` makes one only when none exists and it starts the services itself. Every non-health call this
file and the governor make to the gateway or the backend carries it (governor.http_json). It is never
printed, logged or written into a report.

TLS (contract 10e): `start` is the only command that may make a new CA (missing, expiring within two
days, or no longer covering the hostname or SF_LAN_IP's subnet). It then prints the Windows import and
removal lines and writes them as IMPORT-CA.txt next to ca.crt and each exported copy. The edge's own
ExecStartPre only issues a leaf.

LAN address: SF_LAN_IP comes from $SF_HOME/env (written once by setup). When the box's default-route
address has moved (the room change) and nothing of ours is running, `start` updates that one line first
(the old file is kept as env.prev-<utc>), so aioice, the leaf and the printed URLs agree again.
"""
from __future__ import annotations

import argparse
import difflib
import glob
import hashlib
import html
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import governor  # noqa: E402
import tls_ca  # noqa: E402
import station_runtime  # noqa: E402
import station_ports  # noqa: E402
import prof_ticket  # noqa: E402  (one-time professor tickets for launchers, docs/launcher.md)
import prof_accounts  # noqa: E402  (professor accounts for the sign-in form, docs/professor-accounts.md)

APP_ROOT = Path(__file__).resolve().parents[1]
UNITS = ("sf-ollama", "sf-backend", "sf-gateway", "sf-edge", "sf-tts")
START_ORDER = ("sf-ollama", "sf-backend", "sf-gateway", "sf-edge")
TARGET = "sprintforge.target"
# contract 3: SF_EDGE_PORT / SF_KIOSK_PORT from $SF_HOME/env (the wrapper exports them), else the profile's ports:
# 8600 and 8699 on the box (the team range 8600-8699, 2026-11-09), 8443 and 8444 elsewhere. The edge reads the same.
EDGE_PORT = station_ports.edge_port()
KIOSK_PORT = station_ports.kiosk_port()
STUDENT_PATH = "/?mode=live#/student"
EXPLAIN_MODEL = "llama3.2:latest"
STICK_LABEL = "SPRINTFORGE"

# space on the box (contract 10e): the same numbers as deploy/ubuntu/sfsetup/budget.py
GB = 10**9
QUOTA_BYTES = 80 * GB
RECORDINGS_RESERVE_BYTES = 25 * GB
FOOTPRINT_BUDGET_BYTES = 40 * GB
QUOTA_FAIL_BYTES = 2 * GB

KIOSK_BROWSERS = ("firefox", "chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
FIREFOX_PREFS = """// SprintForge kiosk profile, written by sfctl. Only this profile; the team's own browser is untouched.
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("app.update.auto", false);
user_pref("extensions.update.enabled", false);
user_pref("network.captive-portal-service.enabled", false);
user_pref("network.connectivity-service.enabled", false);
user_pref("browser.safebrowsing.downloads.remote.enabled", false);
user_pref("browser.safebrowsing.phishing.enabled", false);
user_pref("browser.safebrowsing.malware.enabled", false);
user_pref("browser.newtabpage.activity-stream.feeds.telemetry", false);
user_pref("browser.search.suggest.enabled", false);
user_pref("media.autoplay.default", 0);
"""


# ------------------------------------------------------------------------------------ environment
def sf_home() -> Path:
    return Path(os.environ.get("SF_HOME") or Path.home() / "sprintforge")


def runtime_dir() -> Path:
    """$XDG_RUNTIME_DIR when it is a usable folder, else $SF_HOME/run (Docker); sfsetup uses the same rule."""
    raw = os.environ.get("XDG_RUNTIME_DIR", "")
    if not raw and hasattr(os, "getuid"):
        raw = f"/run/user/{os.getuid()}"
    if raw and os.path.isdir(raw) and os.access(raw, os.W_OK):
        return Path(raw)
    fallback = sf_home() / "run"
    fallback.mkdir(parents=True, exist_ok=True)
    os.chmod(fallback, 0o700)
    return fallback


def setup_env() -> None:
    """The defaults the units also use, so a plain shell on the box behaves like the services. Subprocesses
    (the bench client, the foreground supervisor) inherit SF_INTERNAL_SECRET_FILE from here."""
    os.environ.setdefault("SF_PROFILE", "box")
    os.environ.setdefault("SF_HOME", str(sf_home()))
    os.environ.setdefault("SF_TLS_DIR", str(sf_home() / "tls"))
    os.environ["XDG_RUNTIME_DIR"] = str(runtime_dir())
    run = Path(os.environ["XDG_RUNTIME_DIR"]) / "sprintforge"
    os.environ.setdefault("SF_PROF_TOKEN_FILE", str(run / "prof-token"))
    os.environ.setdefault("SF_INTERNAL_SECRET_FILE", str(run / "internal-secret"))


def box_only(command: str) -> str | None:
    if not sys.platform.startswith("linux"):
        return "box-only command: sfctl runs on the Ubuntu box under systemd --user."
    if governor.have_systemd() or os.environ.get("SF_NO_SYSTEMD", "").strip() == "1":
        return None
    return ("box-only command: systemctl was not found (sfctl needs a systemd user session). "
            "Add --no-systemd to run the services in this terminal instead.")


def systemctl(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    if not governor.have_systemd():
        return subprocess.CompletedProcess(["systemctl", "--user", *args], 1, "", "no systemd (SF_NO_SYSTEMD=1)")
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=timeout)


def unit_state(unit: str) -> str:
    if not governor.have_systemd():
        return "no systemd"
    return systemctl("is-active", unit).stdout.strip() or "unknown"


def supervisor_log(unit: str) -> Path:
    """Where sfsetup's foreground supervisor writes a unit's output."""
    return sf_home() / "logs" / f"{unit}.log"


def state_dir() -> Path:
    path = sf_home() / "state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def label_mounts(label: str = STICK_LABEL) -> list[str]:
    """Where a filesystem with this label is mounted right now (findmnt; [] without it)."""
    tool = shutil.which("findmnt")
    if not tool:
        return []
    try:
        out = subprocess.run([tool, "-rn", "-o", "TARGET", "-S", f"LABEL={label}"], capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    # findmnt -r escapes blanks and other odd bytes as \xHH
    return [re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), line.strip())
            for line in out.splitlines() if line.strip()]


def stick_candidates() -> list[Path]:
    """Where the SPRINTFORGE stick may be mounted, by its label: SF_STICK, the place setup last used, wherever
    findmnt sees the label, then the desktop's automount folders /run/media/<team>/SPRINTFORGE (Ubuntu 26.04) and
    /media/<team>/SPRINTFORGE (older releases; SPRINTFORGE1 when two share the label), each only when it is a mount
    point, then the manual mount point /mnt/usb (the sudo fallback)."""
    user = os.environ.get("USER", "")
    found = [os.environ.get("SF_STICK", ""),
             str((governor.read_json(sf_home() / "state" / "setup.json") or {}).get("stick") or "")]
    found += label_mounts()
    if user:
        for base in (f"/run/media/{user}", f"/media/{user}"):
            guesses = [f"{base}/{STICK_LABEL}", *sorted(glob.glob(f"{glob.escape(base)}/{STICK_LABEL}?*"))]
            found += [p for p in guesses if os.path.ismount(p)]
    found.append("/mnt/usb")
    return [Path(p) for p in dict.fromkeys(found) if p]


def stick_reports() -> Path | None:
    """The stick's reports/ folder when our stick is mounted and writable, else None."""
    for stick in stick_candidates():
        reports = stick / "reports"
        ours = (stick / "START-HERE.txt").is_file() and (stick / "setup.sh").is_file()
        if ours and reports.is_dir() and os.access(reports, os.W_OK):
            return reports
    return None


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def save_json(path: Path, body: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(body, indent=1, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def lan_ip() -> str:
    """SF_LAN_IP (from $SF_HOME/env), else the default-route IP: tls_ca.lan_ip(), the one rule for the
    leaf, the CA's subnet and the printed URLs."""
    return tls_ca.lan_ip() or "127.0.0.1"


def to_terminal(line: str) -> bool:
    """Write a secret-bearing line to the operator's terminal only."""
    if sys.stdout.isatty():
        print(line, flush=True)
        return True
    try:
        with open("/dev/tty", "w", encoding="utf-8") as tty:
            tty.write(line + "\n")
        return True
    except OSError:
        return False


def waiting_note(gateway: bool, backend: bool) -> None:
    print(f"  waiting: gateway {'up' if gateway else 'down'}, backend {'ready' if backend else 'loading'}", flush=True)


def wait_ready(seconds: float) -> tuple[bool, bool]:
    """Wait for gateway /health and backend /health ready (polled every 5 s). Returns (gateway, backend)."""
    return governor.wait_ready(seconds, governor.READY_POLL_S, waiting_note)


def print_governor(choice: dict[str, Any]) -> None:
    if choice.get("armed") is False:
        print(f"governor not armed: {choice['reason']}")
        print(f"  {choice['hint']} (or sprintforge arm --profile P3 for script mode)")
        return
    print(f"profile {choice['profile']}: avatar {choice['live_avatar']}, tts {choice['tts']}, "
          f"llm {choice['llm'] or 'none'}{', script mode' if choice['script_mode'] else ''}")
    print(f"  reason: {choice['reason']}")
    for line in choice.get("actions", []):
        print(f"  did: {line}")


# ------------------------------------------------------------------------------------ internal secret, LAN address
def services_running() -> bool:
    """True when a SprintForge service of ours already runs (it then holds the secret it read at startup)."""
    if not governor.have_systemd():
        return supervisor_pid() is not None
    return any(unit_state(unit) in ("active", "activating", "reloading") for unit in UNITS)


def renew_prof_token(token_file: Path) -> None:
    """Write a fresh professor token (0600, folder 0700) and remove every waiting one-time ticket. The edge re-reads
    the file when it changes, so every professor cookie issued before stops working at once. Never printed."""
    token_file.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(token_file.parent, 0o700)
    tls_ca.write_private(token_file, secrets.token_urlsafe(32).encode("ascii"))
    os.chmod(token_file, 0o600)
    prof_ticket.clear(token_file)


def write_internal_secret(fresh: bool) -> Path | None:
    """Box-like profiles: make sure SF_INTERNAL_SECRET_FILE holds a secret (0600, folder 0700) before the
    services start. fresh: a new secrets.token_urlsafe(32) even when one exists. Returns the path, or None
    on the laptop profile. The value is never printed."""
    if not governor.box_like():
        return None
    path = governor.internal_secret_file()
    if path is None:
        raise RuntimeError("no place for the internal secret (set SF_INTERNAL_SECRET_FILE or XDG_RUNTIME_DIR)")
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if fresh or not governor.internal_secret():
        tls_ca.write_private(path, secrets.token_urlsafe(32).encode("ascii"))
    os.chmod(path, 0o600)
    return path


def env_file() -> Path:
    return sf_home() / "env"


def write_env_values(values: dict[str, str]) -> bool:
    path = env_file()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    previous = list(lines)
    for key, value in values.items():
        lines = [line for line in lines if not line.startswith(key + "=")]
        lines.append(key + "=" + value)
        os.environ[key] = value
    if previous == lines:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copyfile(path, path.with_name(f"env.prev-{stamp()}"))
    tls_ca._write_public(path, ("\n".join(lines) + "\n").encode("utf-8"))
    return True


def airgapped() -> bool:
    return os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP", "")) == "1"


def read_env_file() -> dict[str, str]:
    """KEY=value lines of $SF_HOME/env (comments and blank lines skipped); {} when it is missing or unreadable."""
    try:
        text = env_file().read_text(encoding="utf-8")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key and not key.startswith("#"):
            out[key.strip()] = value
    return out


def adopt_team_ports() -> bool:
    """A box installed before 2026-11-09 listened on 8443/8444 (Team7's range) with media on UDP 50000-50199.
    Write the team-range ports into $SF_HOME/env once (station_ports.box_migration: a port the file already
    names is kept) and ask for a restart, so a code-only update moves the station without re-running setup."""
    global EDGE_PORT, KIOSK_PORT
    values = station_ports.box_migration(read_env_file())
    if not values or not write_env_values(values):
        return False
    EDGE_PORT, KIOSK_PORT = station_ports.edge_port(), station_ports.kiosk_port()
    state_dir().joinpath("restart-required").touch()
    low, high = station_ports.udp_range()
    print(f"moved to the team port range: HTTPS {EDGE_PORT}, kiosk {KIOSK_PORT} (loopback), media UDP {low}-{high} "
          f"(saved in {env_file()})")
    return True


def refresh_lan_ip() -> bool:
    """Select the current route address, or loopback without a LAN, and persist restart intent.
    An explicitly pinned, still assigned NIC is kept. The shared start lock coordinates the restart.
    """
    configured = os.environ.get("SF_LAN_IP", "").strip()
    live = tls_ca.probe_default_route() or next(iter(tls_ca.current_ips()), None)
    if os.environ.get("SF_LAN_PIN") == "1" and configured in tls_ca.current_ips():
        if live and live != configured:
            print("NOTE: the pinned address differs from the default route. Set SF_LAN_PIN=0 for automatic selection.")
        live = configured
    active = os.environ.get("SF_AIRGAP") == "1" or not live
    old_active = os.environ.get("SF_AIRGAP_ACTIVE", "0")
    live = "127.0.0.1" if active else live
    changed = configured != live or old_active != str(int(active))
    if changed:
        state_dir().joinpath("restart-required").touch()
    write_env_values({"SF_LAN_IP": live, "SF_AIRGAP_ACTIVE": str(int(active)), "SF_ICE_LOOPBACK": "1"})
    if active:
        print("NOTE: air-gapped mode: on-box only" + (" (no usable LAN address)" if os.environ.get("SF_AIRGAP") != "1" else ""))
    elif changed:
        print(f"the box's address moved from {configured or 'unset'} to {live}; restarting our station")
    return changed


# ------------------------------------------------------------------------------------ the foreground supervisor
def sfsetup_dirs() -> list[Path]:
    """Where sfsetup's package (units.py) and probe.py live: the SSD copy setup installs, else the dev tree."""
    return [sf_home() / "tools" / "sfsetup.d", APP_ROOT / "deploy" / "ubuntu"]


def load_units_module() -> Any:
    """sfsetup.units (the Supervisor that runs the rendered units without systemd), or None."""
    for base in sfsetup_dirs():
        if (base / "sfsetup" / "units.py").is_file():
            if str(base) not in sys.path:
                sys.path.insert(0, str(base))
            from sfsetup import units  # noqa: PLC0415
            return units
    return None


def supervisor_pid_file() -> Path:
    return Path(os.environ["XDG_RUNTIME_DIR"]) / "sprintforge" / "supervisor.pid"


def supervisor_pid_files() -> list[Path]:
    """Where a foreground supervisor may have written its pid: this shell's runtime folder, /run/user/<uid>, and
    $SF_HOME/run (setup falls back there when XDG_RUNTIME_DIR is not usable, and a fresh shell may differ)."""
    bases = [os.environ.get("XDG_RUNTIME_DIR", "")]
    if hasattr(os, "getuid"):
        bases.append(f"/run/user/{os.getuid()}")
    bases.append(str(sf_home() / "run"))
    return [Path(b) / "sprintforge" / "supervisor.pid" for b in dict.fromkeys(b for b in bases if b)]


def supervisor_found() -> tuple[int, Path] | None:
    """(pid, pid file) of a running foreground supervisor of ours (sprintforge start, or sfsetup's LAUNCH), else None."""
    if not sys.platform.startswith("linux"):     # os.kill(pid, 0) is a Ctrl-C event on Windows: never there
        return None
    for path in supervisor_pid_files():
        try:
            pid = int(path.read_text(encoding="ascii").strip())
            os.kill(pid, 0)
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
        except (OSError, ValueError):
            continue
        if b"sfctl" in cmdline or b"sfsetup" in cmdline:
            return pid, path
    return None


def supervisor_pid() -> int | None:
    found = supervisor_found()
    return found[0] if found else None


def start_foreground(args: argparse.Namespace) -> tuple[Any, int]:
    """Start the rendered units ($SF_HOME/units) under sfsetup's Supervisor. Returns (supervisor, code)."""
    units = load_units_module()
    unit_dir = sf_home() / "units"
    if units is None:
        print(f"FAIL: sfsetup's supervisor was not found ({', '.join(map(str, sfsetup_dirs()))}); run setup first")
        return None, 1
    if not (unit_dir / "sf-gateway.service").is_file():
        print(f"FAIL: no rendered units in {unit_dir}; run setup with --no-systemd first")
        return None, 1
    running = supervisor_pid()
    if running:
        print(f"SprintForge already runs in the foreground (pid {running}); run sprintforge stop first")
        return None, 1
    env = dict(os.environ, SF_NO_SYSTEMD="1")
    sup = units.Supervisor(str(unit_dir), str(sf_home() / "logs"), base_env=env, say=print)
    try:
        sup.start_all()
    except Exception as exc:  # a unit that cannot start: stop the others, report, exit 1
        sup.stop_all()
        print(f"FAIL: {exc}")
        return None, 1
    pid_file = supervisor_pid_file()
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(f"{os.getpid()}\n", encoding="ascii")
    return sup, 0


# ------------------------------------------------------------------------------------ kiosk
def kiosk_url() -> str:
    return f"http://127.0.0.1:{KIOSK_PORT}{STUDENT_PATH}"


def desktop_session() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def find_browser(choice: str = "auto") -> tuple[str, str] | None:
    """(name, path) of the browser to open: a kiosk-capable one first, then xdg-open."""
    names = (*KIOSK_BROWSERS, "xdg-open") if choice == "auto" else (choice,)
    for name in names:
        path = shutil.which(name) or (f"/snap/bin/{name}" if os.path.isfile(f"/snap/bin/{name}") else None)
        if path:
            return name, path
    return None


def kiosk_command(name: str, path: str, url: str, profiles: Path) -> list[str]:
    """Firefox and Chromium get their kiosk flag and a profile of their own (a new instance, so an open
    window of the team's own browser cannot swallow the flags); xdg-open just opens the default browser."""
    if name == "firefox":
        return [path, "--new-instance", "--profile", str(profiles / "firefox"), "--kiosk", url]
    if name == "xdg-open":
        return [path, url]
    return [path, "--kiosk", f"--user-data-dir={profiles / name}", "--no-first-run", "--no-default-browser-check",
            "--autoplay-policy=no-user-gesture-required", "--disable-background-networking", "--disable-component-update",
            "--disable-sync", "--no-pings", "--enable-logging=stderr", url]


def open_kiosk(browser: str = "auto") -> int:
    url = kiosk_url()
    if not desktop_session():
        print(f"kiosk: this terminal has no desktop session (no DISPLAY or WAYLAND_DISPLAY). On the box desktop, "
              f"open {url} in the browser, or run sprintforge kiosk from a terminal there.")
        return 1
    found = find_browser(browser)
    if not found:
        print(f"kiosk: no browser found ({', '.join((*KIOSK_BROWSERS, 'xdg-open'))}). Open {url} by hand.")
        return 1
    name, path = found
    profiles = sf_home() / "kiosk"
    if name != "xdg-open":
        (profiles / name).mkdir(parents=True, exist_ok=True)
        os.chmod(profiles / name, 0o700)
        if name == "firefox":
            (profiles / name / "user.js").write_text(FIREFOX_PREFS, encoding="ascii")
    argv = kiosk_command(name, path, url, profiles)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
    (sf_home() / "logs").mkdir(parents=True, exist_ok=True)
    with station_runtime.browser_log(sf_home(), "kiosk-browser") as log:
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    print(f"kiosk: opened {name}{' in kiosk mode' if name != 'xdg-open' else ''} at {url}"
          + (" (close it with Alt+F4)" if name != "xdg-open" else ""))
    return 0


def cmd_kiosk(args: argparse.Namespace) -> int:
    return open_kiosk(args.browser)


def open_view(view: str, browser: str = "auto") -> int:
    """Open separate student/professor browser profiles, keeping the shared professor token off argv."""
    if not desktop_session():
        print("Open this shortcut while logged in to the team desktop.")
        return 1
    found = find_browser(browser)
    if not found or found[0] == "xdg-open":
        print("SprintForge needs Firefox or Chromium for separate Student and Professor windows.")
        return 1
    name, executable = found
    profile = sf_home() / "browser" / view / name
    profile.mkdir(parents=True, exist_ok=True)
    os.chmod(profile.parent, 0o700)
    os.chmod(profile, 0o700)
    url = kiosk_url()
    if view == "professor":
        try:
            token = Path(os.environ["SF_PROF_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
        if not token:
            print("Professor sign-in is unavailable. Run SprintForge Setup from the USB, then try again.")
            return 1
        # A private local handoff file is readable by this team only. The browser's
        # process arguments and the desktop entry contain no professor credential.
        target = f"http://127.0.0.1:{KIOSK_PORT}/prof?token={token}"
        handoff = profile.parent / "sign-in.html"
        tls_ca.write_private(handoff, ("<!doctype html><meta charset=utf-8>"
            '<meta name="referrer" content="no-referrer">'
            '<meta http-equiv="refresh" content="0;url=' + html.escape(target, quote=True) + '">'
            '<title>SprintForge Professor</title><p>Opening Professor View...</p>').encode("utf-8"))
        url = handoff.resolve().as_uri()
    if name == "firefox":
        (profile / "user.js").write_text(FIREFOX_PREFS, encoding="ascii")
        argv = [executable, "--profile", str(profile), "--new-window", url]
    else:
        argv = [executable, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                "--new-window", url]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
    (sf_home() / "logs").mkdir(parents=True, exist_ok=True)
    with station_runtime.browser_log(sf_home(), view + "-browser") as log:
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    print(f"Opened SprintForge {view.title()} View.")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    if not desktop_session():
        print("Open this shortcut while logged in to the team desktop.")
        return 1
    ready, _ = check_local_instance()
    if not ready:
        if os.environ.get("SF_NO_SYSTEMD") == "1":
            print("Start SprintForge in its foreground terminal before opening this view.")
            return 1
        code = cmd_start(argparse.Namespace(wait=args.wait, no_arm=False, kiosk=False, browser=args.browser))
        if code:
            return code
    return open_view(args.view, args.browser)


def cmd_app(args: argparse.Namespace) -> int:
    import app_window
    if args.install_entry:
        print(app_window.install_entry(sf_home()))
        return 0
    if not desktop_session():
        print("Open SprintForge while logged in to the team desktop.")
        return 1
    role = "professor" if args.professor else "student" if getattr(args, "student", False) else None
    if not getattr(args, "startup_worker", False):
        import app_launcher
        return app_launcher.launch(sf_home(), role, args.wait)
    print("Checking this team's station. Loading models may take several minutes.", flush=True)
    try:
        with station_runtime.setup_guard(sf_home()):
            ready, reason = check_local_instance()
    except (RuntimeError, OSError) as exc:
        print("FAIL: " + str(exc), flush=True)
        return 1
    if ready:
        return app_window.open_window(sf_home(), KIOSK_PORT, args.professor)
    if not governor.have_systemd():
        if not ready:
            print("Start SprintForge in its foreground terminal first: " + reason)
            return 1
    else:
        code = cmd_start(argparse.Namespace(wait=args.wait, no_arm=False, kiosk=False, browser="auto", local_only=True))
        if code:
            return code
    return app_window.open_window(sf_home(), KIOSK_PORT, args.professor)


# ------------------------------------------------------------------------------------ start / stop / status / logs
def prepare_tls() -> bool:
    """The CA (made again only here, when needed) and a fresh leaf. Prints the Windows lines for a new CA."""
    tls_dir = Path(os.environ["SF_TLS_DIR"])
    try:
        ca = tls_ca.ensure_ca(tls_dir, create=True)
        leaf = tls_ca.issue_leaf(tls_dir)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"FAIL: TLS: {exc}")
        return False
    print(f"TLS leaf for {', '.join(leaf['dns'] + leaf['ips'])}, valid until {leaf['leaf_not_after']:%Y-%m-%d}; "
          f"the CA permits {', '.join(ca['permits'])}")
    if ca["created"]:
        exported = [tls_ca.export_ca(tls_dir, state_dir())]
        reports = stick_reports()
        if reports:
            exported.append(tls_ca.export_ca(tls_dir, reports))
        print(f"NEW CA ({ca['reason']}). Copy {' or '.join(map(str, exported))} to each laptop that opens the page "
              f"(remove the old one first):")
        print("\n".join(tls_ca.import_lines(ca)))
        print(f"These lines are also in {tls_dir / tls_ca.IMPORT_FILE} and next to each copy.")
    return True


EDGE_READY_WAIT_S = 60.0            # sf-edge starts after the gateway and the backend; it is up within seconds
EDGE_POLL_S = 2.0


def edge_ready(seconds: float) -> tuple[bool, str]:
    """Both edge listeners answer (check_edge: the kiosk's HTTP on 127.0.0.1:KIOSK_PORT and HTTPS on EDGE_PORT verified
    against ca.crt), polled for up to `seconds`. Returns (ok, the last reason)."""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        try:
            ok, reason = check_local_instance() if airgapped() or os.environ.get("SF_LOCAL_READY") == "1" else check_edge()
        except Exception as exc:  # noqa: BLE001 - a check that breaks is a not-ready edge, never a crash
            ok, reason = False, f"{type(exc).__name__}: {str(exc)[:120]}"
        if ok or time.monotonic() >= deadline:
            return ok, reason
        time.sleep(EDGE_POLL_S)


def check_local_instance() -> tuple[bool, str]:
    import urllib.request
    import urllib.error
    secret = governor.internal_secret()
    if not secret:
        return False, "the station credential is missing"
    request = urllib.request.Request(f"http://127.0.0.1:{KIOSK_PORT}/__sf/instance",
                                     headers={governor.INTERNAL_HEADER: secret})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
            body = json.load(response)
        if body.get("ok") is True and Path(body.get("home", "")).resolve() == sf_home().resolve():
            return True, "this team's loopback station answers"
    except (OSError, ValueError):
        pass
    return False, "the listener does not identify this team's station"


def preflight_ports() -> tuple[bool, str]:
    ports = (("sf-ollama", 11535), ("sf-backend", 38110), ("sf-gateway", 38100),
             ("sf-edge", EDGE_PORT), ("sf-edge", KIOSK_PORT), ("sf-tts", 38130))
    for unit, port in ports:
        if not port_open(port) and not station_runtime.listener_inodes(port):
            continue
        try:
            pid = int(systemctl("show", "-p", "MainPID", "--value", unit + ".service").stdout.strip()) if governor.have_systemd() else (supervisor_pid() or 0)
        except ValueError:
            pid = 0
        if not station_runtime.owned_listener(port, pid):
            return False, f"port {port} belongs to another station or its ownership cannot be verified. Close it from its own account first."
    return True, "ports belong to this team or are free"


def cmd_start(args: argparse.Namespace) -> int:
    try:
        with station_runtime.startup_lock(sf_home()):
            return _cmd_start(args)
    except (RuntimeError, OSError) as exc:
        print(f"FAIL: start: {exc}")
        return 1


def _cmd_start(args: argparse.Namespace) -> int:
    adopt_team_ports()
    owned, reason = preflight_ports()
    if not owned:
        print("FAIL: " + reason)
        return 1
    refresh_lan_ip()
    running = services_running()
    marker = state_dir() / "restart-required"
    needs_tls = False
    if not airgapped():
        try:
            dns, ips = tls_ca.wanted()
            needs_tls = bool(tls_ca.ca_problem(tls_ca.ca_info(Path(os.environ["SF_TLS_DIR"])), dns, ips)) or not (Path(os.environ["SF_TLS_DIR"]) / "leaf.crt").is_file()
        except (RuntimeError, OSError, ValueError):
            needs_tls = True
    if running and (marker.exists() or needs_tls or not governor.internal_secret()):
        marker.touch()
        code = stop_units()[0] if governor.have_systemd() else stop_foreground()
        if code:
            print("FAIL: the old station did not stop; retry sprintforge fix")
            return code
        running = False
    token_file = Path(os.environ["SF_PROF_TOKEN_FILE"])
    token = token_file.read_text(encoding="ascii").strip() if token_file.is_file() else ""
    if not running or not token:
        # a new launch: a new professor token, so every earlier cookie, /prof?token link and ticket stops working
        # (the edge re-reads the file). A start while SprintForge already runs keeps it, like the internal secret.
        renew_prof_token(token_file)
    try:   # before any service starts; services that already run keep the secret they read at startup
        secret_file = write_internal_secret(fresh=not running)
    except (RuntimeError, OSError) as exc:
        print(f"FAIL: internal secret: {exc}")
        return 1
    if secret_file is not None:
        print(f"internal secret {'kept (SprintForge already runs)' if running else 'renewed'} in {secret_file}")
    local_only = bool(getattr(args, "local_only", False)) or args.kiosk or airgapped()
    tls_ok = True if airgapped() or (running and not needs_tls) else prepare_tls()
    if not tls_ok:
        print("WARN: LAN TLS is unavailable; on-box access remains available. Run sprintforge fix after checking the clock and network.")
        local_only = True
    os.environ["SF_LOCAL_READY"] = "1" if local_only else "0"
    sup = None
    if governor.have_systemd():
        # a deliberate start clears the StartLimitBurst counter, so earlier failed tries never block it (2026-10-19)
        systemctl("reset-failed", *(u + ".service" for u in UNITS))
        done = systemctl("start", TARGET)
        if done.returncode != 0:
            print(f"FAIL: systemctl --user start {TARGET}: {done.stderr.strip()[-300:]}")
            print("  (no user session manager here? log in on the box desktop, or add --no-systemd)")
            return 1
        print(f"started {TARGET}; waiting up to {args.wait} s for the gateway and the backend")
    else:
        sup, code = start_foreground(args)
        if sup is None:
            return code
        signal.signal(signal.SIGTERM, _interrupt)     # sprintforge stop before watch() starts: still stop the units
        print(f"started {', '.join(START_ORDER)} in the foreground (no systemd); waiting up to {args.wait} s")
    try:
        gateway, backend = wait_ready(args.wait)
        print(f"gateway {'up' if gateway else 'NOT answering'}, backend {'ready' if backend else 'NOT ready'}")
        code = 0 if (gateway and backend) else 1        # --no-arm too: a backend still loading is not started
        armed_path = governor.output_path()
        if not args.no_arm and not (running and armed_path and armed_path.is_file()):
            # never arm while the services are still starting: with both up the governor measures at once;
            # otherwise it measures once more and, still not ready, writes nothing and says to arm later
            arm_code, choice = governor.run(apply_changes=True, wait_s=args.wait if (gateway and backend) else 0,
                                        note=waiting_note)
            code = code or arm_code
            print_governor(choice)
        # the links lead to the edge: under systemd (the box) both listeners must answer before they are printed,
        # with a bounded wait. The foreground supervisor (Docker and WSL tests) only reports it, as before.
        edge, why = edge_ready(EDGE_READY_WAIT_S if (gateway and sup is None) else 0.0)
        print(f"edge {'up' if edge else 'NOT answering'}: {why}", flush=True)
        if not edge and sup is None:
            code = code or 1
        if code != 0:
            print("Startup may still be loading models, or the GPU may be busy or out of memory. "
                  "Check sprintforge logs backend and sprintforge status. Do not stop another team's processes.")
            print("SprintForge is not ready, so no links are printed. Check: sprintforge status, then sprintforge logs edge "
                  "(or gateway, backend).")
        else:
            own, why = check_local_instance()
            if not own:
                print("FAIL: " + why)
                return 1
            marker.unlink(missing_ok=True)
            ip = lan_ip()
            lan_ready = not airgapped() and tls_ok and check_edge()[0]
            if not airgapped() and not lan_ready:
                print("WARN: LAN TLS did not verify; use the on-box window and sprintforge fix.")
            if lan_ready:
                print(f"student URL:   https://{ip}:{EDGE_PORT}{STUDENT_PATH}")
            print(f"kiosk URL:     {kiosk_url()}   (the box's own browser)")
            # no professor link over the network: the edge refuses /prof?token= there (docs/launcher.md)
            print("professor:     on this box, sprintforge open professor; from a laptop, the 'SprintForge Professor "
                  "(Room 2011)' shortcut (one-time ticket), or Professor on the chooser page with a professor account. "
                  + ("SprintForge was already running, so professor sign-ins are kept." if running else
                     "Every earlier professor sign-in ended with this start."))
            for line in test_account_lines(create=True):
                print(line)
            if args.kiosk:
                open_kiosk(args.browser)
        if sup is not None:
            print("SprintForge runs in this terminal. Ctrl-C here, or sprintforge stop from another terminal, stops every "
                  "service.", flush=True)
            sup.watch()
    except KeyboardInterrupt:
        if sup is None:
            raise
        print("stopping")
    finally:
        if sup is not None:
            sup.stop_all()
            supervisor_pid_file().unlink(missing_ok=True)
    return code


def _interrupt(_signum: int, _frame: Any) -> None:
    raise KeyboardInterrupt


def _alive(pid: int) -> bool:
    """True while the process runs (an exited process its parent has not reaped yet counts as gone)."""
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[:1] != ["Z"]


def stop_foreground(timeout: float = 90) -> int:
    found = supervisor_found()
    if found is None:
        supervisor_pid_file().unlink(missing_ok=True)
        print("no foreground SprintForge is running here (nothing to stop)")
        return 0
    pid, pid_file = found
    ran = [u for u in START_ORDER if (sf_home() / "units" / f"{u}.service").is_file()]
    up = [u for u, port in (("sf-ollama", 11535), ("sf-backend", 38110), ("sf-gateway", 38100), ("sf-edge", KIOSK_PORT))
          if port_open(port)]
    os.kill(pid, signal.SIGTERM)   # the supervisor takes SIGTERM as Ctrl-C: it stops every unit, then exits
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            print(f"stopped the foreground supervisor (pid {pid}, {pid_file}) and the services it ran: "
                  f"{', '.join(ran) or 'none'}" + (f" (answering before the stop: {', '.join(up)})" if up else ""))
            return 0
        time.sleep(0.5)
    print(f"the foreground supervisor (pid {pid}) is still running after {timeout:.0f} s")
    return 1


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


STOPPED_STATES = ("inactive", "failed")
OPTIONAL_UNITS = ("sf-tts",)          # the flagged upgrade: its unit may be absent on an older install


def load_state(unit: str) -> str:
    """systemd's LoadState of a unit (loaded, not-found, ...), or '' when the manager does not answer."""
    return systemctl("show", "-p", "LoadState", "--value", unit).stdout.strip()


def stop_units() -> tuple[int, dict[str, str]]:
    """Stop the target, then every sf-* unit one by one, and confirm each is inactive or failed. A stop command
    that fails, a unit in any other state (activating, deactivating, unknown...), or a manager that does not
    answer is a failure; only an optional unit that is not installed at all (sf-tts) is allowed to be absent.
    Returns (exit code, {unit: state})."""
    problems: list[str] = []
    done = systemctl("stop", TARGET)
    if done.returncode != 0:
        problems.append(f"systemctl --user stop {TARGET} failed (exit {done.returncode}): "
                        f"{(done.stderr or '').strip()[-200:]}")
    states: dict[str, str] = {}
    for unit in UNITS:          # one by one, so one unit that cannot stop never keeps the others running
        if unit in OPTIONAL_UNITS and load_state(f"{unit}.service") == "not-found":
            states[unit] = "not installed"
            continue
        done = systemctl("stop", f"{unit}.service")
        if done.returncode != 0:
            problems.append(f"systemctl --user stop {unit}.service failed (exit {done.returncode}): "
                            f"{(done.stderr or '').strip()[-200:]}")
        states[unit] = unit_state(unit)
    print("  ".join(f"{unit}: {state}" for unit, state in states.items()))
    running = [u for u, s in states.items() if s not in STOPPED_STATES and s != "not installed"]
    for line in problems:
        print(f"FAIL: {line}")
    if running:
        print(f"FAIL: not confirmed stopped: {', '.join(f'{u} ({states[u]})' for u in running)}. "
              "They may still hold the GPU; check sprintforge status and sprintforge logs.")
    return (1 if problems or running else 0), states


def cmd_stop(args: argparse.Namespace) -> int:
    if not governor.have_systemd():
        code = stop_foreground()
    else:
        code, _states = stop_units()
    gpu = governor.measure_gpu()
    if gpu["total_mib"]:
        print(f"GPU now {gpu['used_mib']} of {gpu['total_mib']} MiB in use (whole GPU, all users)")
    return code


def cmd_status(args: argparse.Namespace) -> int:
    if airgapped():
        print("air-gapped mode: on-box only")
    if not governor.have_systemd():
        pid = supervisor_pid()
        print(f"{'supervisor':<20} {'running in the foreground (pid %d)' % pid if pid else 'not running'} (no systemd)")
    for unit in (*UNITS, TARGET):
        print(f"{unit:<20} {unit_state(unit)}")
    urls, config = governor.service_urls(), governor.models_config(APP_ROOT)
    status, version = governor.http_json(config["ollama_url"] + "/api/version")
    print(f"ollama   {'up ' + str((version or {}).get('version', '')) if status == 200 else 'down'} ({config['ollama_url']})")
    print(f"gateway  {'ok' if governor.gateway_ok(urls['gateway']) else 'down'}")
    print(f"backend  {'ready' if governor.backend_ok(urls['backend']) else 'not ready'}")
    status, live = governor.http_json(f"http://127.0.0.1:{KIOSK_PORT}/__sf/live/status")
    print(f"edge     {'up' if status == 200 and (live or {}).get('available') else 'down'}")
    target = governor.output_path()
    choice = governor.read_json(target) if target else None
    print(f"profile  {choice['profile'] + ': ' + choice['reason'] if choice else 'not armed'}")
    current = sf_home() / "app" / "current"
    print(f"app      {os.readlink(current) if current.is_symlink() else 'no app/current link'}")
    for line in test_account_lines(create=False):
        print(line)
    return 0


def unit_name(name: str) -> str:
    name = name if name.startswith("sf-") or name.endswith(".target") else f"sf-{name}"
    if name not in UNITS and name != TARGET:
        raise SystemExit(f"unknown unit {name}; one of {', '.join(UNITS)}")
    return name


def cmd_logs(args: argparse.Namespace) -> int:
    units = [unit_name(args.unit)] if args.unit else list(UNITS)
    if not governor.have_systemd():   # the foreground supervisor writes one file per unit
        files = [str(supervisor_log(unit)) for unit in units if supervisor_log(unit).is_file()]
        if not files:
            print(f"no supervisor logs in {sf_home() / 'logs'}")
            return 1
        return subprocess.call(["tail", "-n", str(args.lines), *(["-F"] if args.follow else []), *files])
    command = ["journalctl", "--user", "--no-pager", "-n", str(args.lines)]
    for unit in units:
        command += ["-u", unit]
    if args.follow:
        command.append("-f")
    return subprocess.call(command)


# ------------------------------------------------------------------------------------ doctor
def backend_python() -> Path:
    return Path(os.environ.get("SF_BACKEND_PYTHON") or sf_home() / "venvs" / "backend" / "bin" / "python")


def check_units() -> tuple[bool | None, str]:
    if not governor.have_systemd():
        return None, "no systemd here: sfsetup's foreground supervisor runs the rendered units"
    found = systemctl("cat", TARGET).returncode == 0
    return found, f"{TARGET} found" if found else f"{TARGET} is not installed (deploy/ubuntu/systemd)"


def check_gpu() -> tuple[bool, str]:
    if not shutil.which("nvidia-smi"):
        return False, "nvidia-smi not found (driver missing?)"
    done = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=30)
    first = re.sub(r"\s*\(UUID:[^)]*\)", "", (done.stdout.strip().splitlines() or [""])[0])
    return done.returncode == 0 and first.startswith("GPU"), first[:100] or "nvidia-smi -L failed"


def check_ollama(config: dict[str, Any]) -> tuple[bool, str]:
    status, data = governor.http_json(config["ollama_url"] + "/api/version")
    if status != 200:
        return False, f"no answer at {config['ollama_url']}"
    return True, f"version {(data or {}).get('version')} at {config['ollama_url']}"


def check_backend() -> tuple[bool, str]:
    ready = governor.backend_ok(governor.service_urls()["backend"])
    return ready, "ready" if ready else "not ready"


def check_gateway() -> tuple[bool, str]:
    status, data = governor.http_json(governor.service_urls()["gateway"] + "/health")
    if status != 200 or not isinstance(data, dict):
        return False, "no answer"
    return data.get("ok") is True, f"tts_ready {data.get('tts_ready')}, asr_ready {data.get('asr_ready')}"


def check_torch() -> tuple[bool, str]:
    python = backend_python()
    if not python.is_file():
        return False, f"backend python not found at {python}"
    code = ("import json, torch; ok = torch.cuda.is_available(); "
            "cap = torch.cuda.get_device_capability() if ok else None; "
            "print(json.dumps({'v': torch.__version__, 'cuda': ok, 'arch': torch.cuda.get_arch_list(), "
            "'dev': 'sm_%d%d' % cap if cap else None}))")
    done = subprocess.run([str(python), "-c", code], capture_output=True, text=True, timeout=180)
    if done.returncode != 0:
        return False, "torch import failed: " + (done.stderr.strip().splitlines() or ["?"])[-1][:160]
    info = json.loads(done.stdout.strip().splitlines()[-1])
    if "sm_120" not in info["arch"]:
        return False, f"torch {info['v']} has no sm_120 kernels ({' '.join(info['arch'])})"
    if not info["cuda"]:
        return False, f"torch {info['v']} sees no CUDA device"
    if info["dev"] not in info["arch"]:
        return False, f"this GPU is {info['dev']}, not in torch {info['v']}'s arch list"
    return True, f"torch {info['v']}, sm_120 in the arch list, GPU {info['dev']}"


def check_model(config: dict[str, Any], model: str) -> tuple[bool, str]:
    body: dict[str, Any] = {"model": model, "stream": False, "logprobs": True, "top_logprobs": 3,
                            "messages": [{"role": "user", "content": "Reply with the single letter A and nothing else."}],
                            "options": {"num_predict": 1, "temperature": 0}}
    if config.get("think") is not None:   # the same fields controller/ollama_client.py sends
        body["think"] = bool(config["think"])
    # box and laptop8g send neither: sf-ollama sets OLLAMA_KEEP_ALIVE=-1 and OLLAMA_CONTEXT_LENGTH once, and a
    # per-request keep_alive would replace the -1 (the residency check below would then see an expiry)
    if not governor.box_like():
        if config.get("send_keep_alive") is not None:
            body["keep_alive"] = config["send_keep_alive"]
        if config.get("num_ctx"):
            body["options"]["num_ctx"] = config["num_ctx"]
    started = time.perf_counter()
    status, data = governor.http_json(config["ollama_url"] + "/api/chat", "POST", body, timeout=240)
    if status != 200 or not isinstance(data, dict):
        return False, f"/api/chat answered {status or 'nothing'}" + (f": {str(data.get('error'))[:120]}" if isinstance(data, dict) else "")
    content = ((data.get("message") or {}).get("content") or "").strip()
    logprobs = data.get("logprobs") or []
    if not content:
        return False, "generated no token"
    if not logprobs or not logprobs[0].get("top_logprobs"):
        return False, "generated a token but returned no logprobs (the router needs them)"
    return True, f"one token with logprobs in {time.perf_counter() - started:.1f} s"


def check_residency(config: dict[str, Any]) -> tuple[bool, str]:
    ps = governor.ollama_ps(config["ollama_url"])
    if not ps["up"]:
        return False, "Ollama /api/ps does not answer"
    row = next((r for r in ps["models"] if r["name"] == config["live_model"]), None)
    if row is None:
        return False, f"{config['live_model']} is not resident"
    if row["size_vram"] != row["size"]:
        return False, f"{config['live_model']} is partly on the CPU ({row['size_vram'] // 1048576} of {row['size'] // 1048576} MiB on the GPU)"
    match = re.match(r"(\d{4})-", row["expires_at"])
    if not match or int(match.group(1)) < datetime.now(timezone.utc).year + 1:
        return False, f"{config['live_model']} expires at {row['expires_at'] or '?'} (keep_alive -1 not in effect)"
    return True, f"{config['live_model']} fully on the GPU ({row['size'] // 1048576} MiB), no expiry"


def check_tts(may_start: bool) -> tuple[bool | str | None, str]:
    """The flagged Qwen3-TTS sidecar. SKIP when it is not installed, WARN when it does not pass (it then
    stays off and the governor keeps Kokoro), PASS when /health reports a sample rate. Starts sf-tts for
    the check when allowed and stops it again afterwards, so the governor decides whether it runs."""
    if not (sf_home() / "venvs" / "tts").is_dir():
        return None, "flagged upgrade not installed (no venvs/tts); Kokoro is the voice"
    if not (APP_ROOT / "controller" / "tts_worker.py").is_file():
        # sf-tts runs controller/tts_worker.py: without it the unit only crash-loops (every 5 s, each failure a
        # crash bundle) until the 180 s wait ends (box-profile systemd run, 2026-10-15)
        return None, "flagged upgrade not in this app version (no controller/tts_worker.py); Kokoro is the voice"
    url = governor.service_urls()["tts"]
    started = False
    if not governor.tts_ok(url):
        if not may_start:
            return None, "sf-tts is not running and doctor may not start it here"
        if systemctl("start", "sf-tts.service").returncode != 0:
            return "WARN", "flagged upgrade stays off: sf-tts did not start (sprintforge logs tts)"
        started = True
    try:
        if started and not governor.wait_until(lambda: governor.tts_ok(url), governor.TTS_START_WAIT_S):
            return "WARN", f"flagged upgrade stays off: sf-tts did not answer /health within {governor.TTS_START_WAIT_S} s"
        status, data = governor.http_json(url + "/health", timeout=5)
        rate = data.get("sample_rate") if isinstance(data, dict) else None
        if status != 200 or not isinstance(rate, int) or rate <= 0:
            return "WARN", "flagged upgrade stays off: sf-tts /health reports no sample_rate"
        voices = data.get("voices") or data.get("presets")
        return True, f"sample rate {rate} Hz" + (f", voices {', '.join(map(str, voices))[:80]}" if voices else "")
    finally:
        if started:
            systemctl("stop", "sf-tts.service")


def check_edge() -> tuple[bool, str]:
    status, data = governor.http_json(f"http://127.0.0.1:{KIOSK_PORT}/__sf/live/status", timeout=5)
    if status != 200 or not isinstance(data, dict) or data.get("available") is not True:
        return False, f"kiosk listener 127.0.0.1:{KIOSK_PORT} answered {status or 'nothing'}"
    if airgapped():
        return check_local_instance()
    ca = Path(os.environ["SF_TLS_DIR"]) / "ca.crt"
    try:
        context = ssl.create_default_context(cafile=str(ca))
        with socket.create_connection(("127.0.0.1", EDGE_PORT), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname="localhost") as served:
                installed = ssl.PEM_cert_to_DER_cert((ca.parent / "leaf.crt").read_text(encoding="ascii"))
                if served.getpeercert(binary_form=True) != installed:
                    return False, "the running edge serves a different leaf; run sprintforge fix"
    except (OSError, ssl.SSLError) as exc:
        return False, f"HTTPS on {EDGE_PORT} did not verify against ca.crt: {str(exc)[:120]}"
    return True, f"kiosk HTTP and HTTPS {EDGE_PORT} answer; the leaf verifies against ca.crt"


def check_tls() -> tuple[bool, str]:
    if airgapped():
        return True, "air-gapped mode: on-box only; certificates are not needed"
    tls_dir = Path(os.environ["SF_TLS_DIR"])
    info = tls_ca.ca_info(tls_dir)
    dns, ips = tls_ca.wanted()
    problem = tls_ca.ca_problem(info, dns, ips)
    if problem:
        return False, problem + " (sprintforge start makes a new CA)"
    if os.stat(tls_dir / "ca.key").st_mode & 0o077:
        return False, "ca.key is readable by others (want mode 0600)"
    return True, f"CA covers {', '.join(dns + ips)} until {info['not_after']:%Y-%m-%d}"


def gb(n: int | None) -> str:
    return f"{(n or 0) / GB:.1f} GB"


def du_bytes(path: Path) -> int | None:
    """du -sk total in bytes (totals only); 0 when the folder does not exist, None when du fails."""
    if not path.is_dir():
        return 0
    try:
        out = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, timeout=300).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    first = (out.strip().splitlines() or [""])[-1].split()
    return int(first[0]) * 1024 if first and first[0].isdigit() else None


def load_probe() -> Any:
    """sfsetup's probe.py (quota -s parsing, the same rule PLAN used), or None."""
    for base in sfsetup_dirs():
        for path in (base / "probe.py", base / "stick" / "probe.py"):
            if path.is_file():
                spec = importlib.util.spec_from_file_location("sprintforge_probe", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
    return None


def space_now() -> dict[str, Any]:
    """The team's space: the real quota (quota -s) when one is set, else the instructor's 80 GB with the
    home folder's du total as the usage. Numbers only, this user only."""
    home = Path(os.path.expanduser("~"))
    probe = load_probe()
    if probe is not None and hasattr(probe, "quota_left"):
        disk = {"quota": probe.quota_info(str(home)), "home_used_bytes": probe.du_bytes(str(home))}
        limit, used, left = probe.quota_left(disk)
        has_quota = bool(disk["quota"].get("has_quota"))
    else:
        limit, used, has_quota = QUOTA_BYTES, du_bytes(home) or 0, False
        left = limit - used
    free = shutil.disk_usage(sf_home() if sf_home().exists() else home).free
    return {"limit": limit, "used": used, "left": min(left, free), "has_quota": has_quota, "disk_free": free}


def check_footprint() -> tuple[bool | str | None, str]:
    foot = du_bytes(sf_home())
    if foot is None:
        return None, f"du could not total {sf_home()}"
    reason = f"{gb(foot)} in {sf_home()} (budget {gb(FOOTPRINT_BUDGET_BYTES)})"
    return (True, reason) if foot <= FOOTPRINT_BUDGET_BYTES else ("WARN", "over budget: " + reason)


def check_quota() -> tuple[bool | str | None, str]:
    s = space_now()
    source = "team quota" if s["has_quota"] else "no quota set, the instructor's 80 GB"
    reason = (f"{gb(s['used'])} used of {gb(s['limit'])} ({source}), {gb(s['left'])} left; "
              f"{gb(RECORDINGS_RESERVE_BYTES)} is kept for recordings")
    if s["left"] < QUOTA_FAIL_BYTES:
        return False, "almost full: " + reason
    return (True, reason) if s["left"] >= RECORDINGS_RESERVE_BYTES else ("WARN", "recordings may not fit: " + reason)


def cmd_doctor(args: argparse.Namespace) -> int:
    results: list[dict[str, Any]] = []
    may_start = not args.no_start and governor.have_systemd()
    config = governor.models_config(APP_ROOT)
    models = list(dict.fromkeys([config["live_model"], config.get("fallback_model") or config["live_model"]]))
    # the count first, so setup's page can show "check n of N" (contract 10h): units, gpu, torch, ollama, the
    # models, residency, backend, gateway, tts, edge, tls, footprint, quota
    print(f"      doctor: {12 + len(models)} checks", flush=True)

    def check(name: str, fn: Callable[[], tuple[bool | str | None, str]]) -> None:
        try:
            ok, reason = fn()
        except Exception as exc:  # a check that breaks is a FAIL with its reason, never a crash
            ok, reason = False, f"{type(exc).__name__}: {str(exc)[:160]}"
        label = "SKIP" if ok is None else "WARN" if ok == "WARN" else "PASS" if ok else "FAIL"
        results.append({"check": name, "result": label, "reason": reason})
        print(f"{label}  {name:<22} {reason}", flush=True)

    check("units installed", check_units)
    if may_start:
        if cmd_start(argparse.Namespace(wait=args.wait, no_arm=True, kiosk=False, browser="auto", local_only=True)):
            return 1
        gateway, backend = wait_ready(args.wait)
        print(f"      started {TARGET}: gateway {'up' if gateway else 'down'}, backend {'ready' if backend else 'not ready'}")
    elif args.no_start:
        # someone else started the services (setup's foreground supervisor passes --no-start): wait for them the
        # same way, or backend /health races the model load (a re-run failed "not ready" on 2026-10-15)
        gateway, backend = wait_ready(args.wait)
        print(f"      waited for the services: gateway {'up' if gateway else 'down'}, "
              f"backend {'ready' if backend else 'not ready'}")
    check("gpu", check_gpu)
    check("torch sm_120", check_torch)
    check("ollama", lambda: check_ollama(config))
    for model in models:
        check(f"model {model}", lambda model=model: check_model(config, model))
    check("ollama residency", lambda: check_residency(config))
    check("backend /health", check_backend)
    check("gateway /health", check_gateway)
    check(governor.DOCTOR_TTS_CHECK, lambda: check_tts(may_start))
    def lan_check(fn):
        ok, reason = fn()
        if not ok and check_local_instance()[0]:
            return "WARN", "on-box access works; LAN unavailable: " + reason
        return ok, reason
    check("edge", lambda: lan_check(check_edge))
    check("tls", lambda: lan_check(check_tls))
    check("footprint", check_footprint)
    check("quota", check_quota)
    failed = [r for r in results if r["result"] == "FAIL"]
    save_json(state_dir() / "doctor.json", {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                            "profile": os.environ.get("SF_PROFILE"), "results": results})
    print(", ".join(f"{sum(r['result'] == label for r in results)} {label}" for label in ("FAIL", "PASS", "WARN", "SKIP")))
    return 1 if failed else 0


# ------------------------------------------------------------------------------------ bench / rollback / arm / explain
def cmd_bench(args: argparse.Namespace) -> int:
    client = APP_ROOT / "deploy" / "ubuntu" / "bench_client.py"
    if not client.is_file():
        print("bench client not present yet (deploy/ubuntu/bench_client.py); nothing was measured")
        return 2
    when = stamp()
    raw_out = state_dir() / f"bench-{when}.raw.json"
    before = governor.measure_gpu()
    done = subprocess.run([str(backend_python()), str(client), "--out", str(raw_out)], capture_output=True, text=True,
                          timeout=args.timeout)
    result = governor.read_json(raw_out)
    record = {"utc": when, "client": "deploy/ubuntu/bench_client.py", "exit_code": done.returncode, "result": result,
              "gpu_before": before, "gpu_after": governor.measure_gpu(),
              "output_tail": done.stdout.strip().splitlines()[-20:] if result is None else []}
    saved = save_json(state_dir() / f"bench-{when}.json", record)
    if isinstance(result, dict) and ("m1_musetalk_fps" in result or "peaks_mib" in result):
        latest = governor.read_json(state_dir() / "bench.json") or {}
        latest.update({k: result[k] for k in ("m1_musetalk_fps", "peaks_mib") if k in result}, utc=when)
        save_json(state_dir() / "bench.json", latest)
    copies = [saved]
    reports = stick_reports()
    if reports:
        copies.append(save_json(reports / f"bench-{socket.gethostname()[:40]}-{when}.json", record))
    print(f"bench exit {done.returncode}; recorded {', '.join(map(str, copies))}")
    return done.returncode


def natural(name: str) -> list[Any]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def drop_env_keys(keys: tuple[str, ...]) -> bool:
    """Remove KEY= lines from $SF_HOME/env, keeping the old file as env.prev-<utc>. True when nothing is left to do."""
    path = env_file()
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        kept = [line for line in lines if not any(line.startswith(key + "=") for key in keys)]
        if kept != lines:
            shutil.copyfile(path, path.with_name(f"env.prev-{stamp()}"))
            tls_ca._write_public(path, ("\n".join(kept) + "\n").encode("utf-8"))
    except OSError:
        return False
    for key in keys:
        os.environ.pop(key, None)
    return True


def rollback_port_conflict(release: Path) -> str:
    """Review 2026-11-09: a release from before the team port range (no controller/station_ports.py) has an
    edge.py that ignores SF_EDGE_PORT/SF_KIOSK_PORT and always listens on 8443/8444, while its sfctl reads them.
    With other values in $SF_HOME/env, the old sfctl would check ports the old edge never opens, so the rolled
    back station never comes up cleanly. Returns the conflicting settings ("" when there is none)."""
    if (release / "controller" / "station_ports.py").is_file():
        return ""
    saved = read_env_file()
    legacy = {"SF_EDGE_PORT": "8443", "SF_KIOSK_PORT": "8444"}
    bad = [f"{key}={saved[key].strip()}" for key in legacy
           if key in saved and saved[key].strip() and saved[key].strip() != legacy[key]]
    return " and ".join(bad)


def cmd_rollback(args: argparse.Namespace) -> int:
    apps = sf_home() / "app"
    current = apps / "current"
    versions = sorted((d.name for d in apps.iterdir() if d.is_dir() and not d.is_symlink()), key=natural) if apps.is_dir() else []
    now = os.path.basename(os.readlink(current)) if current.is_symlink() else None
    if args.list or not versions:
        for name in versions:
            print(("* " if name == now else "  ") + name)
        return 0 if versions else 1
    if args.to:
        if args.to not in versions:
            print(f"no version {args.to} in {apps}")
            return 1
        target = args.to
    else:
        older = [v for v in versions if now is None or natural(v) < natural(now)]
        if not older:
            print(f"nothing older than {now} to roll back to")
            return 1
        target = older[-1]
    moved = rollback_port_conflict(apps / target)
    if moved:
        if not args.legacy_ports:
            print(f"refusing to roll back to {target}: it predates the team port range (no controller/station_ports.py).")
            print(f"  $SF_HOME/env names {moved}. That release's sfctl would check those ports, but its edge ignores")
            print("  them and listens on 8443/8444 (Team7's range on the class server), so it would never start cleanly.")
            print("  To roll back anyway, run sprintforge rollback again with --legacy-ports: the two port lines are")
            print("  removed from $SF_HOME/env (the old file is kept as env.prev-<utc>) and the station uses 8443/8444.")
            return 1
        if not drop_env_keys(("SF_EDGE_PORT", "SF_KIOSK_PORT")):
            print(f"FAIL: could not remove the port lines from {env_file()}; app/current is unchanged.")
            return 1
        print(f"WARN: removed {moved} from {env_file()}. {target} listens on 8443/8444, inside Team7's range "
              "8400-8499 on the class server. Roll forward again as soon as you can: the newer release moves "
              "the station back to 8600-8699 on its first start.")
    tmp = apps / ".current.tmp"
    if tmp.is_symlink() or tmp.exists():
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, current)
    print(f"app/current: {now} -> {target}. Data and venvs are unchanged. Run sprintforge stop, then sprintforge start, to load it.")
    return 0


def cmd_arm(args: argparse.Namespace) -> int:
    code, choice = governor.run(apply_changes=not args.dry_run, forced=args.profile, dry_run=args.dry_run,
                                wait_s=args.wait, note=waiting_note)
    print_governor(choice)
    if choice.get("armed") is False:
        return code
    m = choice["measured"]
    print(f"  VRAM {m['vram_total_mib']} MiB total, {m['vram_free_mib']} MiB free ({m['vram_source']}); "
          f"Ollama full GPU: {m['ollama_full_gpu']}")
    return code


REDACT = [(re.compile(r"(token=)[^\s&\"']+", re.I), r"\1[redacted]"),
          (re.compile(r"(authorization:\s*bearer\s+)\S+", re.I), r"\1[redacted]"),
          (re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), "[redacted]")]


FIELD_KIT_DIRS = ("diag", "feedback")      # reports/diag and reports/feedback on the stick (contract 10f)


def report_dirs() -> list[Path]:
    """sfsetup's run folders (<stick>/reports/<host>-<utc>, else $SF_HOME/reports/...), newest first. The field
    kit's diag/ and feedback/ folders and hidden folders (.intake) are not runs."""
    bases = [p for p in (stick_reports(), sf_home() / "reports") if p and p.is_dir()]
    runs = [d for base in bases for d in base.iterdir()
            if d.is_dir() and d.name not in FIELD_KIT_DIRS and not d.name.startswith(".")]
    return sorted(runs, key=lambda d: d.stat().st_mtime, reverse=True)


def cmd_selftest(args: argparse.Namespace) -> int:
    """controller/selftest.py with the backend venv python (it needs aiortc), its exit code passed through: 0 pass,
    1 a check failed, 2 it could not run (also when the script or the backend python is missing)."""
    script = APP_ROOT / "controller" / "selftest.py"
    python = backend_python()
    if not script.is_file():
        print(f"selftest: {script} is missing (this app predates the self-test)", file=sys.stderr)
        return 2
    if not python.is_file():
        print(f"selftest: the backend python is missing ({python}); the self-test needs its aiortc", file=sys.stderr)
        return 2
    command = [str(python), str(script), "--base", args.base or f"http://127.0.0.1:{KIOSK_PORT}"]
    for flag, value in (("--json", args.json), ("--frames", args.frames), ("--min-fps", args.min_fps),
                        ("--timeout", args.timeout)):
        if value is not None:
            command += [flag, str(value)]
    if args.progress:
        command.append("--progress")
    try:
        return subprocess.call(command, cwd=str(APP_ROOT))
    except OSError as exc:
        print(f"selftest: could not run {python}: {exc}", file=sys.stderr)
        return 2


def cmd_collect(args: argparse.Namespace) -> int:
    """sfsetup's collect (contract 10f), from the copy setup installed ($SF_HOME/tools/sfsetup.d) or the dev
    tree, with the tool python. It works on a broken or half-done install and never needs the services."""
    home = sf_home()
    tool = home / "tools" / "python" / "bin" / "python3"
    python = str(tool) if tool.is_file() else sys.executable
    for base in sfsetup_dirs():
        if (base / "sfsetup" / "diag.py").is_file():
            command = [python, "-m", "sfsetup", "collect", "--sf-home", str(home)]
            if args.to:
                command += ["--to", args.to]
            if args.crash:
                command += ["--crash", args.crash]
            if getattr(args, "reason", None):
                command += ["--reason", args.reason]
            env = dict(os.environ, PYTHONPATH=str(base), PYTHONDONTWRITEBYTECODE="1")
            return subprocess.call(command, env=env)
    print(f"sfsetup's collect was not found ({', '.join(map(str, sfsetup_dirs()))}). With the stick plugged in, run: "
          "bash /run/media/$USER/SPRINTFORGE/setup.sh --collect   (older Ubuntu releases: /media/$USER/SPRINTFORGE)")
    return 1


def step_log(step: str, lines: int) -> tuple[str, str] | None:
    """(where, text): a unit's journal (or its supervisor log), a log or json under $SF_HOME, or the newest
    setup report file for the step (doctor.txt, install.json, plan.json, probe.json)."""
    short = step if step.startswith("sf-") else f"sf-{step}"
    if short in UNITS and governor.have_systemd():
        done = subprocess.run(["journalctl", "--user", "-u", short, "-n", str(lines), "--no-pager", "-o", "cat"],
                              capture_output=True, text=True, timeout=30)
        return f"journal of {short}", done.stdout
    candidates = [supervisor_log(short)] if short in UNITS else []
    candidates += [sf_home() / "logs" / f"{step}.log", sf_home() / "logs" / f"setup-{step}.log",
                   sf_home() / "state" / f"{step}.json"]
    for run in report_dirs()[:1]:
        candidates += [run / f"{step}.txt", run / f"{step}.json"]
    for path in candidates:
        if path.is_file():
            return str(path), "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    return None


def cmd_explain(args: argparse.Namespace) -> int:
    found = step_log(args.step, args.lines)
    if found is None or not found[1].strip():
        print(f"no log found for {args.step} (units: {', '.join(UNITS)}; $SF_HOME/logs/<step>.log; or a setup report "
              "step: probe, plan, install, doctor)")
        return 1
    where, text = found
    try:
        token = Path(os.environ["SF_PROF_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if token:
        text = text.replace(token, "[redacted]")
    secret = governor.internal_secret()
    if secret:
        text = text.replace(secret, "[redacted]")
    for pattern, repl in REDACT:
        text = pattern.sub(repl, text)
    text = text[-6000:]
    config = governor.models_config(APP_ROOT)
    model = next((m for m in (config.get("fallback_model"), config.get("live_model")) if m and m.startswith("llama3.2")), EXPLAIN_MODEL)
    body = {"model": model, "stream": False, "think": False, "options": {"temperature": 0.2, "num_predict": 400},
            "messages": [{"role": "system", "content": (
                "You help a student team read failed setup and service logs for a local web app on an Ubuntu server. "
                "In plain English, say what most likely failed and why in 3 to 5 short sentences. Then list up to 3 "
                "read-only checks the operator could run to confirm it. Never suggest deleting files, changing system "
                "or security settings, or using sudo. You cannot run anything yourself.")},
                {"role": "user", "content": f"Log ({where}, last lines):\n{text}"}]}
    print(f"asking {model} about {where} ...", flush=True)
    status, data = governor.http_json(config["ollama_url"] + "/api/chat", "POST", body, timeout=240)
    if status != 200 or not isinstance(data, dict):
        print(f"the local model did not answer ({config['ollama_url']}); nothing was run")
        return 1
    print(((data.get("message") or {}).get("content") or "").strip())
    print("\nadvisory only, nothing was run")
    return 0


# ------------------------------------------------------------------------------------ command line
FRIENDLY_HELP = """SprintForge on this box
Open:   sprintforge app | sprintforge professor | sprintforge student
        app opens the Student / Professor chooser; each role keeps its own window.
Run:    sprintforge start | sprintforge stop | sprintforge restart | sprintforge status
Fix:    sprintforge doctor | sprintforge fix | sprintforge logs
Share:  sprintforge save | sprintforge links
Modes:  sprintforge airgap on|off
About:  sprintforge version | sprintforge remove
More:   sprintforge help COMMAND | sprintforge selftest | sprintforge rollback --list
"""
COMMAND_HELP = {
    "app": ("Choose Student or Professor, then open that role in its own independent window.", "sprintforge app"),
    "professor": ("Open exam setup with the team's local sign-in.", "sprintforge professor"),
    "student": ("Open the student station.", "sprintforge student"),
    "start": ("Start services and check readiness.", "sprintforge start --kiosk"),
    "stop": ("Stop this team's services and release their GPU memory.", "sprintforge stop"),
    "restart": ("Stop, then start this team's station.", "sprintforge restart"),
    "fix": ("Restart, refresh the room address, then run health checks.", "sprintforge fix"),
    "status": ("Show service and model status.", "sprintforge status"),
    "doctor": ("Check the station and report failures.", "sprintforge doctor"),
    "logs": ("Show recent service output.", "sprintforge logs edge"),
    "save": ("Collect diagnostics and copy pending feedback to the mounted stick.", "sprintforge save"),
    "links": ("Show on-box and available room links.", "sprintforge links"),
    "airgap": ("Use only this box, or enable room access when a network is available.", "sprintforge airgap on"),
    "version": ("Show the installed app version.", "sprintforge version"),
    "remove": ("Print removal steps for review; preserve data before removing it.", "sprintforge remove"),
}


def leaf_sha256() -> str:
    """SHA-256 (lower-case hex) of the DER of the HTTPS leaf the edge serves ($SF_TLS_DIR/leaf.crt), or ''."""
    try:
        pem = (Path(os.environ["SF_TLS_DIR"]) / "leaf.crt").read_text(encoding="ascii")
        start = pem.index("-----BEGIN CERTIFICATE-----")
        end = pem.index("-----END CERTIFICATE-----", start) + len("-----END CERTIFICATE-----")
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem[start:end])).hexdigest()
    except (KeyError, OSError, ValueError, UnicodeDecodeError):
        return ""


def cmd_prof_ticket(args: argparse.Namespace) -> int:
    """Print one new one-time professor ticket on stdout and nothing else (docs/launcher.md). A launcher on a laptop
    runs it over ssh and hands the ticket to the browser in a form POST to /prof/ticket. Errors go to stderr.
    --pin first prints "leaf-sha256 <hex>" (the HTTPS leaf, not a secret), so the launcher can refuse an
    interceptor before it hands the ticket to a browser. With --pin and no leaf it fails before minting."""
    pin = ""
    if getattr(args, "pin", False):
        pin = leaf_sha256()
        if not pin:
            print("no HTTPS certificate on this box (air-gapped, or LAN TLS failed): run sprintforge fix",
                  file=sys.stderr)
            return 4
    try:
        ticket = prof_ticket.mint(Path(os.environ["SF_PROF_TOKEN_FILE"]))
    except prof_ticket.NotStarted as exc:
        print(str(exc), file=sys.stderr)
        return 3
    sys.stdout.write((f"leaf-sha256 {pin}\n" if pin else "") + ticket + "\n")
    sys.stdout.flush()
    return 0


def cmd_prof_revoke(_args: argparse.Namespace) -> int:
    """Sign every professor browser out now: a new professor token and no waiting ticket. SprintForge keeps
    running; the edge reads the new token at its next request."""
    token_file = Path(os.environ["SF_PROF_TOKEN_FILE"])
    try:
        with station_runtime.startup_lock(sf_home()):
            if not token_file.is_file():
                print("no professor sign-in to revoke (SprintForge has not started in this login)")
                return 0
            renew_prof_token(token_file)
    except (RuntimeError, OSError) as exc:
        print(f"FAIL: prof-revoke: {exc}")
        return 1
    print("professor sign-in revoked: every professor browser and waiting ticket is signed out. Sign in again with "
          "the 'SprintForge Professor (Room 2011)' shortcut or sprintforge open professor.")
    return 0


TEST_ACCOUNT_LINE = ("Test professor account {name} is ON. Turn it off before real student data: "
                     "sprintforge prof-disable {name}")
TEST_ACCOUNT_OFF_LINE = "Test account {name} is off. For a demo run: sprintforge prof-enable {name}"


def test_account_lines(create: bool) -> list[str]:
    """Box-like profiles: one line per enabled test account (the public Duke / Dog sign-in). create: make the account
    database (and so the test account) when it is missing, as the first sign-in would; status only reads.

    The test account is on by default (prof_accounts.py; SF_SEED_TEST_ACCOUNT=0 makes it off). start (create=True)
    also prints a line for a disabled test account, with the one command that turns it on; status prints nothing
    for one. Never a password."""
    if not governor.box_like():
        return []
    path = prof_accounts.default_path()
    if not create and not path.is_file():
        return []
    try:
        accounts = prof_accounts.enabled_test_accounts(path)
        off = prof_accounts.disabled_test_accounts(path) if create else []
    except prof_accounts.Unavailable:
        return ["WARN: professor accounts: the account database could not be opened, so password sign-in is refused. "
                "Run sprintforge doctor."]
    return ([TEST_ACCOUNT_LINE.format(name=account.username) for account in accounts]
            + [TEST_ACCOUNT_OFF_LINE.format(name=account.username) for account in off])


def read_new_password(args: argparse.Namespace) -> str:
    """The new password: one line from stdin with --password-stdin, else asked twice without echo (getpass)."""
    if getattr(args, "password_stdin", False):
        line = sys.stdin.readline()
        return line.rstrip("\r\n")              # the line break only; a password cannot hold control characters
    import getpass
    first = getpass.getpass("New password: ")
    if getpass.getpass("Type it again: ") != first:
        raise ValueError("The two passwords are different. Nothing was changed.")
    return first


def describe(account: prof_accounts.Account, path: Path | None = None, web: bool = False) -> str:
    """One prof-list line. web: the account was made on the page's Create account form, not with prof-add."""
    state = "enabled" if account.enabled else f"disabled since {account.disabled_at}"
    test = f", created on the web page {account.created_at}" if web else ""
    if account.is_test:                 # still a test account after prof-passwd; say whether Dog still opens it
        public = prof_accounts.has_public_password(account.id, path)
        test = ", TEST ACCOUNT, " + ("public password" if public else "password changed")
    return f"{account.username:<20} {account.display_name}  ({state}{test})"


def cmd_prof_account(args: argparse.Namespace) -> int:
    """prof-add, prof-passwd, prof-disable, prof-enable and prof-list (docs/professor-accounts.md)."""
    path = prof_accounts.default_path()
    try:
        if args.command == "prof-list":
            accounts = prof_accounts.list_accounts(path)
            if not accounts:
                print("no professor accounts")
            web = prof_accounts.web_created_ids(path)
            for account in accounts:
                print(describe(account, path, web=account.id in web))
            for line in test_account_lines(create=False):
                print(line)
            return 0
        if args.command == "prof-add":
            prof_accounts.validate_username(args.username)
            if prof_accounts.find(args.username, path) is not None:
                raise ValueError(f"An account named {args.username} already exists (usernames ignore case).")
            account = prof_accounts.add(args.username, read_new_password(args), args.name, path)
            print(f"added professor account {account.username} ({account.display_name})")
        elif args.command == "prof-passwd":
            if prof_accounts.find(args.username, path) is None:
                raise LookupError(f"No account named {args.username}.")
            account = prof_accounts.set_password(args.username, read_new_password(args), path)
            print(f"new password for {account.username}; its earlier sign-ins have ended")
        elif args.command == "prof-disable":
            account = prof_accounts.disable(args.username, path)
            print(f"disabled {account.username}: no more sign-ins, and its current ones have ended. "
                  "The records it owns are kept.")
        elif args.command == "prof-enable":
            account = prof_accounts.enable(args.username, path)
            print(f"enabled {account.username}")
            for line in test_account_lines(create=False):
                print(line)
    except (ValueError, LookupError) as exc:
        print(f"FAIL: {args.command}: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):           # Ctrl-D or Ctrl-C at the password prompt
        print(f"\nFAIL: {args.command}: cancelled, nothing was changed", file=sys.stderr)
        return 1
    except prof_accounts.Unavailable as exc:
        print(f"FAIL: {args.command}: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_db_backfill(_args: argparse.Namespace) -> int:
    """Copy every saved session file into sprintforge.db (Session_T, SessionTurn_T). The JSON files stay the
    source of truth; this rebuilds the mirror, for example after a restore. Prints counts only."""
    import db
    try:
        counts = db.backfill(prof_accounts.default_path())
    except (sqlite3.Error, RuntimeError, ValueError, OSError) as exc:
        print(f"FAIL: db-backfill: {type(exc).__name__}: {str(exc)[:240]}", file=sys.stderr)
        return 1
    print(db.backfill_line(counts))
    return 1 if counts["failed"] else 0


# ------------------------------------------------------------------------------------ backup and restore
# sprintforge backup: a copy of the professor data, made by hand (nothing runs it at start or stop).
#   <backups>/<UTC time, YYYYMMDDTHHMMSSZ>/sprintforge.db    the database, copied with SQLite's backup API
#   <backups>/<UTC time>/data.tar.gz                         sessions/, rosters/, attempts/, banks/, courses.json
#                                                            and interview-config.json from the data folder
# <backups> is $SF_HOME/backups (the data folder's parent on the server). Recordings, avatars, materials, clips
# and the TTS cache are left out because of their size. The newest BACKUPS_KEPT folders are kept. A backup holds
# student data: it stays on the server, in a folder only the team account can open.
BACKUP_DIRS = ("sessions", "rosters", "attempts", "banks")
BACKUP_FILES = ("courses.json", "interview-config.json")
BACKUP_DB = "sprintforge.db"
BACKUP_TAR = "data.tar.gz"
BACKUP_NAME = re.compile(r"\d{8}T\d{6}Z")
BACKUPS_KEPT = 5


def backup_roots() -> tuple[Path, Path]:
    """(the data folder, the backups folder). Raises RuntimeError when SF_DATA_DIR is not set: this command is for
    a data folder, not for the development tree's scattered paths."""
    raw = os.environ.get("SF_DATA_DIR", "").strip()
    if not raw:
        raise RuntimeError("SF_DATA_DIR is not set, so there is no data folder to back up")
    data = Path(raw).expanduser().resolve()
    home = os.environ.get("SF_HOME", "").strip()
    return data, (Path(home).expanduser() if home else data.parent) / "backups"


def make_backup(data: Path, backups: Path, now: datetime | None = None) -> dict[str, Any]:
    """Write one backup folder and remove all but the newest BACKUPS_KEPT. Returns its path, how many files it
    holds and its size in bytes; never a name from inside the data."""
    import tarfile
    source_db = data / BACKUP_DB
    if not source_db.is_file():
        raise RuntimeError(f"no database at {source_db}: nothing to back up")
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backups.mkdir(parents=True, exist_ok=True)
    folder = backups / stamp
    folder.mkdir()                                   # FileExistsError: two backups in the same second
    if os.name == "posix":
        os.chmod(backups, 0o700)
        os.chmod(folder, 0o700)
    try:
        source = sqlite3.connect(source_db, timeout=10)
        try:
            target = sqlite3.connect(folder / BACKUP_DB)
            try:
                source.backup(target)                # a consistent copy even while the services write
            finally:
                target.close()
        finally:
            source.close()
        files = 1
        with tarfile.open(folder / BACKUP_TAR, "w:gz") as tar:
            for name in BACKUP_DIRS:
                for path in sorted((data / name).rglob("*")) if (data / name).is_dir() else []:
                    if path.is_file() and not path.is_symlink():
                        tar.add(path, arcname=path.relative_to(data).as_posix(), recursive=False)
                        files += 1
            for name in BACKUP_FILES:
                if (data / name).is_file():
                    tar.add(data / name, arcname=name, recursive=False)
                    files += 1
        if os.name == "posix":
            for name in (BACKUP_DB, BACKUP_TAR):
                os.chmod(folder / name, 0o600)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)    # never leave half a backup that looks like a whole one
        raise
    size = sum((folder / name).stat().st_size for name in (BACKUP_DB, BACKUP_TAR))
    kept = sorted(p for p in backups.iterdir() if p.is_dir() and not p.is_symlink() and BACKUP_NAME.fullmatch(p.name))
    for old in kept[:-BACKUPS_KEPT]:
        shutil.rmtree(old)
    return {"path": folder, "files": files, "bytes": size, "removed": max(0, len(kept) - BACKUPS_KEPT)}


NEWER_DIRS = ("sessions", "attempts")        # the records that name an account by id or hold a student's attempts
NEWER_SLACK_S = 2.0                          # a backup folder's name is the start second, rounded down


def backup_time(folder: Path) -> float:
    """When the backup was made (UTC seconds): its folder name, else the age of its data.tar.gz."""
    if BACKUP_NAME.fullmatch(folder.name):
        return datetime.strptime(folder.name, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
    return (folder / BACKUP_TAR).stat().st_mtime


def newer_than_backup(folder: Path, data: Path) -> list[Path]:
    """The session and attempt files in the data folder that were written after the backup was made."""
    limit = backup_time(folder) + NEWER_SLACK_S
    found = []
    for name in NEWER_DIRS:
        for path in sorted((data / name).rglob("*")) if (data / name).is_dir() else []:
            if path.is_file() and not path.is_symlink() and path.stat().st_mtime > limit:
                found.append(path)
    return found


def restore_backup(folder: Path, data: Path, quarantine: Path | None = None) -> dict[str, int]:
    """Put a backup back: the database through SQLite's backup API, then every file of data.tar.gz. Files with the
    same name are overwritten. Session and attempt files written after the backup would stay active against a
    database that no longer knows their account (a later account id can be reused by another professor), so the
    restore refuses while any exist (nothing is changed), or, when `quarantine` is a folder, moves them there first
    with their relative paths. Refuses a folder that lacks either file, and an archive entry outside the folders a
    backup holds. The caller holds the startup lock and has checked that the services are stopped."""
    import tarfile
    folder = Path(folder)
    for name in (BACKUP_DB, BACKUP_TAR):
        if not (folder / name).is_file():
            raise RuntimeError(f"{folder} is not a SprintForge backup: {name} is missing")
    with tarfile.open(folder / BACKUP_TAR, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            parts = Path(member.name).parts
            inside = member.name in BACKUP_FILES or (len(parts) > 1 and parts[0] in BACKUP_DIRS)
            if (not member.isfile() or member.name.startswith(("/", "\\")) or ".." in parts or ":" in member.name
                    or not inside):
                raise RuntimeError("the backup archive holds an entry that does not belong in a backup; nothing was restored")
        check = sqlite3.connect(folder / BACKUP_DB)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("the backup's database does not pass its integrity check; nothing was restored")
        finally:
            check.close()
        newer = newer_than_backup(folder, data)
        if newer and quarantine is None:
            raise RuntimeError(f"{len(newer)} session or attempt files are newer than this backup, and restoring would leave "
                               "them active against an older account database. Nothing was restored. Run it again with "
                               "--quarantine-newer to move them into a dated quarantine folder first.")
        for path in newer:
            target = quarantine.joinpath(*path.relative_to(data).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target))
        if newer and os.name == "posix":
            for held in (quarantine.parent, quarantine):
                os.chmod(held, 0o700)
        data.mkdir(parents=True, exist_ok=True)
        source = sqlite3.connect(folder / BACKUP_DB)
        try:
            target = sqlite3.connect(data / BACKUP_DB, timeout=10)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        for member in members:
            path = data.joinpath(*Path(member.name).parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            stream = tar.extractfile(member)
            temporary = path.with_name(f".{path.name}.restore.tmp")
            with open(temporary, "wb") as out:
                shutil.copyfileobj(stream, out)
            if os.name == "posix":
                os.chmod(temporary, member.mode & 0o777)     # the mode the file had when it was backed up
            os.replace(temporary, path)
    return {"files": len(members) + 1, "quarantined": len(newer)}


def cmd_backup(args: argparse.Namespace) -> int:
    """sprintforge backup [--restore FOLDER [--quarantine-newer]]. Prints the backup's path, a file count and a size,
    never a name from inside the files. Both directions hold the station startup lock for their whole run, so
    nobody can start SprintForge in the middle, and both are refused while the services run."""
    restoring = getattr(args, "restore", None)
    try:
        data, backups = backup_roots()
        with station_runtime.startup_lock(sf_home()):
            if services_running():
                print(f"FAIL: backup{' --restore' if restoring else ''}: SprintForge is running. Run sprintforge stop first, "
                      f"then {'restore' if restoring else 'back up'}.", file=sys.stderr)
                return 1
            if restoring:
                quarantine = None
                if getattr(args, "quarantine_newer", False):
                    quarantine = backups / "quarantine" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                done = restore_backup(Path(restoring).expanduser(), data, quarantine)
                print(f"restored {done['files']} files from {Path(restoring).expanduser()} into {data}.")
                if done["quarantined"]:
                    print(f"moved {done['quarantined']} newer session or attempt files into {quarantine}. "
                          "They are no longer active. Their audio recordings were not moved.")
                print("Start SprintForge again with sprintforge start.")
                return 0
            done = make_backup(data, backups)
    except FileExistsError:
        print("FAIL: backup: a backup was already made in this second. Wait a moment and run it again.", file=sys.stderr)
        return 1
    except (RuntimeError, OSError, sqlite3.Error, EOFError) as exc:
        print(f"FAIL: backup: {type(exc).__name__}: {str(exc)[:240]}", file=sys.stderr)
        return 1
    print(f"backup written: {done['path']}")
    print(f"files: {done['files']} (the database and {done['files'] - 1} data files), bytes: {done['bytes']}")
    if done["removed"]:
        print(f"older backups removed: {done['removed']} (the newest {BACKUPS_KEPT} are kept)")
    return 0


def cmd_airgap(args: argparse.Namespace) -> int:
    with station_runtime.startup_lock(sf_home()):
        write_env_values({"SF_AIRGAP": "1" if args.mode == "on" else "0"})
        state_dir().joinpath("restart-required").touch()
    return cmd_start(argparse.Namespace(wait=governor.READY_WAIT_S, no_arm=False, kiosk=False, browser="auto", local_only=True))


def cmd_links(_args: argparse.Namespace) -> int:
    ok, why = check_local_instance()
    if not ok:
        print("SprintForge is not ready: " + why)
        return 1
    print("On-box: " + kiosk_url())
    if airgapped():
        print("air-gapped mode: on-box only")
    else:
        ok, why = check_edge()
        if not ok:
            print("LAN access unavailable: " + why)
            return 1
        print(f"Student: https://{lan_ip()}:{EDGE_PORT}{STUDENT_PATH}")
    print("Professor on this box: sprintforge professor")
    return 0


def cmd_restart(args: argparse.Namespace) -> int:
    # Start performs any required coordinated restart under the same lock.
    state_dir().joinpath("restart-required").touch()
    code = cmd_start(argparse.Namespace(wait=governor.READY_WAIT_S, no_arm=False, kiosk=False, browser="auto", local_only=True))
    return code or (cmd_doctor(argparse.Namespace(no_start=True, wait=governor.READY_WAIT_S)) if args.command == "fix" else 0)


def auto_collect(command: str, code: int) -> None:
    """Keep failure evidence locally. A later explicit Save copies it to the stick."""
    try:
        for base in sfsetup_dirs():
            if (base / "sfsetup/diag.py").is_file():
                sys.path.insert(0, str(base))
                from sfsetup import diag
                diag.make_bundle("crash", str(sf_home()), reason=command + "-failed", unit=command,
                                 exit_code=code, search_stick=False, screens=False, sync=False)
                break
    except Exception as exc:
        print(f"Diagnostic capture unavailable ({type(exc).__name__}); check sprintforge logs.")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] == "help":
        if len(argv) > 1 and argv[1] in COMMAND_HELP:
            description, example = COMMAND_HELP[argv[1]]
            print(description + "\nExample: " + example)
            return 0
        if len(argv) > 1:
            return main([argv[1], "--help"])
        print(FRIENDLY_HELP)
        return 0
    aliases = {"professor": ["app", "--professor"], "student": ["app", "--student"], "save": ["collect"]}
    if argv[0] in aliases:
        argv = aliases[argv[0]] + argv[1:]
    if "--no-systemd" in argv:          # accepted before or after the command
        argv = [a for a in argv if a != "--no-systemd"]
        os.environ["SF_NO_SYSTEMD"] = "1"
    browsers = ["auto", *KIOSK_BROWSERS, "xdg-open"]
    parser = argparse.ArgumentParser(prog="sprintforge", description="Run SprintForge on the box (systemd --user, or "
                                     "--no-systemd for a foreground supervisor).")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("app", help="open the on-box app window")
    views = p.add_mutually_exclusive_group()
    views.add_argument("--professor", action="store_true")
    views.add_argument("--student", action="store_true")
    p.add_argument("--install-entry", action="store_true")
    p.add_argument("--startup-worker", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--wait", type=float, default=governor.READY_WAIT_S)
    p = sub.add_parser("airgap", help="choose on-box only or room access")
    p.add_argument("mode", choices=("on", "off"))
    for name in ("restart", "fix", "links", "version", "remove"):
        sub.add_parser(name, help=COMMAND_HELP[name][0])
    p = sub.add_parser("start", help="token, TLS leaf, start the target, arm, print URLs")
    p.add_argument("--no-arm", action="store_true")
    p.add_argument("--wait", type=float, default=governor.READY_WAIT_S,
                   help="seconds to wait for gateway and backend /health before arming (default 300)")
    p.add_argument("--kiosk", action="store_true", help="then open the box's own browser at the kiosk page")
    p.add_argument("--browser", choices=browsers, default="auto")
    p = sub.add_parser("kiosk", help="open the box's own browser at the kiosk page")
    p.add_argument("--browser", choices=browsers, default="auto")
    p = sub.add_parser("open", help="open Student or Professor View in separate browser profiles")
    p.add_argument("view", choices=("student", "professor"))
    p.add_argument("--browser", choices=browsers, default="auto")
    p.add_argument("--wait", type=float, default=governor.READY_WAIT_S)
    sub.add_parser("stop", help="stop every unit, free the VRAM")
    p = sub.add_parser("prof-ticket", help="print a one-time professor sign-in ticket (60 s, single use) for a launcher")
    p.add_argument("--pin", action="store_true",
                   help="first print 'leaf-sha256 <hex>' of the HTTPS certificate, so the launcher can check the server")
    sub.add_parser("prof-revoke", help="sign every professor browser out now (new professor token, no waiting ticket)")
    p = sub.add_parser("prof-add", help="add a professor account for the sign-in form")
    p.add_argument("username")
    p.add_argument("--name", help="the name Professor View shows (default: the username)")
    p.add_argument("--password-stdin", action="store_true", help="read the password from one line of stdin")
    p = sub.add_parser("prof-passwd", help="set a professor account's password (its sign-ins end)")
    p.add_argument("username")
    p.add_argument("--password-stdin", action="store_true", help="read the password from one line of stdin")
    for name, text in (("prof-disable", "turn a professor account off (its sign-ins end; its records stay)"),
                       ("prof-enable", "turn a professor account back on")):
        p = sub.add_parser(name, help=text)
        p.add_argument("username")
    sub.add_parser("prof-list", help="list the professor accounts (no passwords)")
    sub.add_parser("db-backfill", help="copy the saved session files into the database (counts only)")
    p = sub.add_parser("backup", help="copy the database and the professor data into $SF_HOME/backups (keeps 5)")
    p.add_argument("--restore", metavar="FOLDER", help="put this backup folder back (SprintForge must be stopped)")
    p.add_argument("--quarantine-newer", action="store_true",
                   help="with --restore: move session and attempt files newer than the backup into a dated quarantine folder")
    sub.add_parser("status", help="units, health, profile, version")
    p = sub.add_parser("logs", help="journalctl for the units")
    p.add_argument("unit", nargs="?")
    p.add_argument("-n", "--lines", type=int, default=200)
    p.add_argument("-f", "--follow", action="store_true")
    p = sub.add_parser("doctor", help="PASS/FAIL checks")
    p.add_argument("--no-start", action="store_true")
    p.add_argument("--wait", type=float, default=governor.READY_WAIT_S)
    p = sub.add_parser("bench", help="run the aiortc bench client and record the result")
    p.add_argument("--timeout", type=int, default=1800)
    p = sub.add_parser("rollback", help="point app/current at the previous version")
    p.add_argument("--to")
    p.add_argument("--list", action="store_true")
    p.add_argument("--legacy-ports", action="store_true",
                   help="roll back to a release from before 2026-11-09 even though it listens on 8443/8444 "
                        "(removes SF_EDGE_PORT and SF_KIOSK_PORT from $SF_HOME/env)")
    p = sub.add_parser("arm", help="pick the profile before a session")
    p.add_argument("--profile", choices=sorted(governor.PROFILES))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--wait", type=float, default=governor.READY_WAIT_S,
                   help="seconds to wait for gateway and backend /health (default 300); a forced --profile does not wait")
    p = sub.add_parser("explain", help="local llama3.2 explains a failed log (advisory only)")
    p.add_argument("step")
    p.add_argument("--lines", type=int, default=60)
    p = sub.add_parser("collect", help="a diagnostic bundle, copied to the stick with everything pending")
    p.add_argument("--to", metavar="DIR", help="copy the bundles and feedback to DIR instead of the stick")
    p.add_argument("--crash", metavar="UNIT", help="a crash bundle for this unit (sf-diag@.service passes %%i)")
    p.add_argument("--reason", help="why (summary.json; the end of the bundle's name), e.g. save-to-usb")
    p = sub.add_parser("selftest", help="a short headless exam against the kiosk listener (exit 0 pass)")
    p.add_argument("--base", default=None, help="default http://127.0.0.1:<kiosk port>")
    p.add_argument("--json", metavar="PATH")
    p.add_argument("--frames", metavar="DIR")
    p.add_argument("--min-fps", type=float, default=None)
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--progress", action="store_true")
    if argv[0] not in sub.choices and not argv[0].startswith("-"):
        match = difflib.get_close_matches(argv[0], [*sub.choices, *aliases, "help"], n=1)
        print("Unknown command: " + argv[0] + (". Try sprintforge " + match[0] if match else ". Try sprintforge help"))
        return 2
    args = parser.parse_args(argv)
    if os.environ.get("SF_NO_SYSTEMD", "").strip() != "1" and supervisor_found():
        # a fresh shell on a --no-systemd install: the foreground supervisor runs the services, not systemd
        os.environ["SF_NO_SYSTEMD"] = "1"
    if args.command == "collect" and sys.platform.startswith("linux"):
        return cmd_collect(args)          # needs neither systemd nor a working install
    refusal = box_only(args.command)
    if refusal:
        print(refusal)
        return 2
    setup_env()
    if args.command == "version":
        print((sf_home() / "state/version").read_text().strip() if (sf_home() / "state/version").is_file() else "No installed version recorded")
        return 0
    if args.command == "remove":
        print("Back up data first. Run sprintforge stop, then follow the Removal steps in START-HERE.txt on your installer.\n"
              "Remove the SprintForge user units, app entries, desktop shortcuts and ~/.local/bin/sprintforge.\n"
              "Remove the marked SprintForge PATH block from ~/.bashrc. Keep the data folder until its backup is verified.")
        return 0
    handlers = {"start": cmd_start, "stop": cmd_stop, "status": cmd_status, "logs": cmd_logs, "doctor": cmd_doctor,
                "bench": cmd_bench, "rollback": cmd_rollback, "arm": cmd_arm, "explain": cmd_explain,
                "kiosk": cmd_kiosk, "open": cmd_open, "collect": cmd_collect, "selftest": cmd_selftest,
                "app": cmd_app, "airgap": cmd_airgap, "prof-ticket": cmd_prof_ticket, "prof-revoke": cmd_prof_revoke,
                **{name: cmd_prof_account for name in ("prof-add", "prof-passwd", "prof-disable", "prof-enable", "prof-list")},
                "db-backfill": cmd_db_backfill, "backup": cmd_backup, "links": cmd_links, "restart": cmd_restart, "fix": cmd_restart}
    try:
        code = handlers[args.command](args)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"FAIL: {args.command}: {type(exc).__name__}: {str(exc)[:240]}")
        code = 1
    if code and os.environ.get("SF_DIAG_RUNNING") != "1" and args.command in ("start", "doctor", "app", "open", "kiosk", "airgap", "fix", "restart"):
        auto_collect(args.command, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
