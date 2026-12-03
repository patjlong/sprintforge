"""SprintForge edge for the box: the only LAN listener (Sprint 2, 2026-10-13).

    python controller/edge.py [--dist DIR] [--tls-dir DIR] [--host 0.0.0.0] [--port EDGE] [--kiosk-port KIOSK]

Contract: deploy/ubuntu/CONTRACT.md sections 3 and 9. It serves the built page (dist, with index.html as
the SPA fallback) over HTTPS on 0.0.0.0:EDGE with leaf.crt and leaf.key from SF_TLS_DIR, plus plain HTTP
on 127.0.0.1:KIOSK for the kiosk browser, and reverse-proxies an allowlist. EDGE and KIOSK default to
SF_EDGE_PORT and SF_KIOSK_PORT from the environment, else the profile's ports (station_ports.py): 8600 and
8699 on the box (SF_PROFILE=box, the team range 8600-8699 since 2026-11-09), 8443 and 8444 elsewhere.
  student      POST /offer /is_speaking /interrupt_talk -> backend (SF_BACKEND_URL)
               GET /gw/health, /gw/interview/setup, GET /gw/catalog/avatar/{image,pixel,sprite}*,
               POST /gw/interview/{start,answer,answer_audio,repeat,end,flip} -> gateway (SF_GATEWAY_URL)
  professor    every other /gw/* route: only with the professor cookie, on EVERY listener. Loopback grants
               nothing: the box is shared by teams, and 127.0.0.1:KIOSK is the student kiosk. The cookie is
               HttpOnly, SameSite=Strict and Secure, except on the plain-HTTP kiosk listener (--kiosk-port),
               where a browser would drop it. The operator cookie is HMAC(token) (an account's, below, is keyed
               from the token too), so it lasts as long as the token in
               SF_PROF_TOKEN_FILE: sprintforge start writes a new token whenever SprintForge was not running,
               and sprintforge prof-revoke writes one at once.
  /prof        GET /prof?token=<token> sets the cookie and answers 303 to /?mode=live#/professor (Live, not
               Demo, on the first visit). ONLY on the kiosk listener (127.0.0.1, the box's own browser: sfctl
               open professor and the app window). On the HTTPS LAN listener it is always 403, so the
               long-lived token never reaches a laptop's address bar or URL history (docs/launcher.md).
  ticket       POST /prof/ticket (form field "ticket", at most 1 KB) redeems a one-time ticket from
               sprintforge prof-ticket (controller/prof_ticket.py: single use, 60 s, this launch only) and
               sets the same cookie, then 303 to the professor landing. It is the one POST that needs no
               X-SprintForge header, because a plain HTML form (the launcher's local handoff page) cannot
               send one; without a valid ticket it changes nothing. GET /prof/ticket is a form to paste a
               ticket by hand (POSTed, never in a URL). GET /__sf/prof/status answers
               {"signed_in": true|false, "reason": "missing"|"stale"|"unavailable"|null,
               "account": {"username","display_name","is_test"}|null, "operator": true|false} so the page can show a
               sign-in step and who is signed in.
  accounts     POST /prof/login (2026-11-10, docs/professor-accounts.md): JSON {username, password}, at most 4 KB,
               fetch with X-SprintForge like every other POST. prof_accounts.authenticate runs in a worker thread
               (scrypt; the same work for an unknown username); every failure is the same 401 "Wrong username or
               password." Throttled in memory per username and per client address (prof_accounts.Throttle: 5 and
               20 failures, then 30 s, growing to 15 min) on top of the account's own lockout; a locked sign-in is
               429 with Retry-After. The body must arrive within 3 s (else 408) and is read before a hashing slot
               is taken; at most 4 hash at once (a fifth gets 429 "busy"). Success sets the cookie as
               v2.<account id>.<password version>.<issued>.<session id>.<HMAC-SHA256 keyed from the token>, with the
               same flags. The session id is 128 fresh random bits, so every sign-in has its own cookie, and the
               HMAC also covers this edge process's EPOCH. The cookie ends with the token (every launch,
               prof-revoke), when the password version moves (prof-passwd, prof-disable), after 12 h, when the edge
               restarts (a new EPOCH), and at POST /prof/logout (cleared; a genuine unexpired one is also
               remembered as signed out by its session id for the life of this edge process, and a full list
               refuses the oldest sign-ins of the account with the most entries rather than forgetting one; no
               other account is signed out). Without the accounts database
               (SF_DATA_DIR/sprintforge.db) the login is 503 and account cookies are refused: fail closed. Ticket
               and kiosk sign-ins, and the older cookie format (HMAC(token)), are the operator: the team, which
               already has SSH to every file.
  sign-up      POST /prof/signup (2026-11-11, docs/professor-accounts.md "Create account"): JSON {username, password,
               password_again}, at most 4 KB, fetch with X-SprintForge like every other POST. It makes a professor
               account with prof_accounts.add (the rules and the scrypt hashing of sprintforge prof-add) and signs
               the browser in with the same cookie as /prof/login. The new account owns nothing: no legacy, sample or
               shared record (prof_accounts.add, web=True). Answers in plain words: 400 for a bad name, two different
               passwords or a short one, 409 "That name is taken." (the only place a name's existence is told), 403
               when the server holds SF_WEB_SIGNUP_MAX_ACCOUNTS accounts (default 50), 429 with Retry-After after
               SF_WEB_SIGNUP_PER_HOUR accounts (default 5) or 20 tries from one address in an hour. On unless
               SF_WEB_SIGNUP=0 in the environment file; GET /__sf/prof/status carries "signup": true only while it
               is on, and the chooser page shows its Create account button only then.
  identity     on every proxied request the edge sets X-SF-Professor: "account:<id>" or "operator" for a valid
               professor cookie on a professor route, "none" elsewhere. A client's own X-SF-Professor is never
               forwarded (only REQUEST_HEADERS are). The gateway scopes records by it (controller/ownership.py).
  never        /human /humanaudio /asr /record /download/* /set_audiotype /play_clip /clear_history
               /gw/v1/chat/completions /gw/session/finalize -> 404
/gw is stripped the way upstream/web/vite.config.js rewrites it (/gw/health -> /health). Every POST
needs "X-SprintForge: 1", the fake /__sf/live/* included (box builds, VITE_SF_BOX=1, send that value;
only the laptop's Vite launcher wants "launcher"). Bodies are buffered and forwarded with
Content-Length, at most 100 MB (a file upload at most its own limit, upload_limits.py; a larger body is 413 with one
plain sentence as JSON), and the upstream timeout is 200 s. No WebSocket. No CORS headers are ever sent; /gw and /__sf answers carry
Cache-Control: no-store. /__sf/live/* fakes the Vite launcher (vite-plugin-sf-launcher.js): systemd
runs the services on the box.

Tester feedback (contract section 10f, added 2026-10-15): POST /__sf/feedback is answered here on every
listener and never proxied. It is on for box-like profiles unless SF_FEEDBACK=0, and GET /__sf/live/status says
so with "feedback": true|false (the page shows its Feedback button only then). The JSON body is at most 12 MB:
text (at most 5000 characters), category (bug, looks-wrong, idea, other), view (student, professor, setup), an
optional base64 screenshot_png (at most 10 MB decoded, PNG magic checked) and an optional context object (at
most 64 KB). At most 60 items per hour per edge process, at most 2 bodies read at once (a third gets 429 before
its body is read), the whole body within 30 s (else 408), and JSON at most 32 levels deep with valid Unicode. controller/feedback_store.py writes the item to
$SF_DATA_DIR/feedback/<item>/ and copies it to the stick when it is mounted; the answer is
{"ok":true,"id":...,"saved_to":["box"] or ["box","stick"]}. The text and the PNG are never logged.
Save to USB (contract 10g): POST /__sf/save-to-usb has the same gate and runs one at a time (409 while one runs).
controller/usb_save.py runs $SF_HOME/bin/sfctl collect --reason save-to-usb (180 s at most), copies the waiting
feedback items itself when sfctl is missing or fails, then os.sync(), and the answer is
{"ok", "stick", "bundle", "feedback_copied", "message"}. sfctl's output is never logged.

Internal secret (contract section 9, box-like profiles only): every proxied request carries
X-SF-Internal with the secret sprintforge start writes to SF_INTERNAL_SECRET_FILE (default
$XDG_RUNTIME_DIR/sprintforge/internal-secret). It is read at startup, and again only while it is still
missing; until it exists, proxied routes answer 503. A client's own X-SF-Internal is never forwarded.
The laptop profile sends no such header.

The access log has method, route template, status and milliseconds only: never a body, a query string,
a token, the secret, a username or a password.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import collections
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import signal
import ssl
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import aiohttp
from aiohttp import web
from yarl import URL

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feedback_store  # noqa: E402  (tester feedback items, contract 10f; stdlib only)
import prof_accounts  # noqa: E402  (professor accounts, docs/professor-accounts.md; stdlib only)
import prof_ticket  # noqa: E402  (one-time professor tickets, docs/launcher.md; stdlib only)
import governor  # noqa: E402  (models.json reader for the Ollama URL; stdlib only)
import station_ports  # noqa: E402  (the profile's ports and the SF_*_PORT overrides; stdlib only)
import tls_ca  # noqa: E402  (SF_TLS_DIR default)
import upload_limits  # noqa: E402  (the size limit of each file upload; stdlib only)
import usb_save  # noqa: E402  (Save to USB, contract 10g; stdlib only)

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("sf.edge")

MAX_BODY = 100 * 1024 * 1024
BODY_TOO_LARGE = "That upload is larger than 100 MB, the most this server accepts."
UPSTREAM_TIMEOUT_S = 200
PROBE_TIMEOUT_S = 1.5
COOKIE = "sf_prof"
HEADER = "X-SprintForge"
HEADER_VALUE = "1"
STOP_MESSAGE = "Services are managed by systemd on the box. Use sprintforge stop."
PROFESSOR_LANDING = "/?mode=live#/professor"   # mode=live: the page saves it, so Demo never shows first
TICKET_PATH = "/prof/ticket"                    # one-time ticket redeem (form POST, no X-SprintForge header)
PROF_STATUS_PATH = "/__sf/prof/status"          # is this browser signed in as professor? (no secret in the answer)
TICKET_MAX_BODY = 1024
LOGIN_PATH = "/prof/login"                      # username and password (JSON, fetch with X-SprintForge)
LOGOUT_PATH = "/prof/logout"                    # clears this browser's professor cookie
LOGIN_MAX_BODY = 4096
LOGIN_READ_S = 3.0                              # a 4 KB JSON body needs far less; a slower one is 408
LOGIN_CONCURRENT = 4                            # scrypt runs at once (taken after the body is read); a fifth gets 429
LOGIN_BUSY = "The server is busy signing others in. Try again in a moment."
IP_LOCK_AFTER = 20                              # failures from one address before it is locked (a room shares NAT)
COOKIE_V2_MAX_AGE_S = 12 * 3600                 # an account sign-in also ends after 12 hours
REVOKED_MAX = 10000                             # signed-out account cookies remembered until the next launch
EPOCH = secrets.token_hex(16)                   # new in every edge process and part of what an account cookie signs:
                                                # a cookie from before a restart is refused, signed out or not
WRONG_LOGIN = "Wrong username or password."
SIGNUP_PATH = "/prof/signup"                    # Create account on the chooser page (JSON, fetch with X-SprintForge)
SIGNUP_ENV = "SF_WEB_SIGNUP"                    # "0" in the environment file turns the route and the button off
SIGNUP_PER_HOUR = 5                             # accounts one address may create in an hour (SF_WEB_SIGNUP_PER_HOUR)
SIGNUP_TRIES_PER_HOUR = 20                      # sign-up requests one address may send in an hour, taken names included
SIGNUP_MAX_ACCOUNTS = 50                        # accounts in the table, however made (SF_WEB_SIGNUP_MAX_ACCOUNTS)
SIGNUP_WINDOW_S = 3600.0
SIGNUP_OFF = "Creating an account on this page is turned off on this server. Ask the SprintForge team for an account."
SIGNUP_TAKEN = "That name is taken. Choose another username."
SIGNUP_DIFFERENT = "The two passwords are different. Type the same password twice."
PROFESSOR_HEADER = "X-SF-Professor"             # set by the edge only: account:<id>, operator or none

STUDENT_BACKEND_POST = {"/offer", "/is_speaking", "/interrupt_talk"}
STUDENT_GW_GET = {"/gw/health", "/gw/interview/setup", "/gw/interview/consent",
                  "/gw/interview/exams"}   # the exams a student may choose from (2026-11-11)
STUDENT_GW_IMAGE = ("/gw/catalog/avatar/image", "/gw/catalog/avatar/pixel", "/gw/catalog/avatar/sprite", "/gw/catalog/background/image")
STUDENT_GW_POST = {"/gw/interview/start", "/gw/interview/answer", "/gw/interview/answer_audio", "/gw/interview/examiner_audio",
                   "/gw/interview/reconnect",
                   "/gw/interview/repeat", "/gw/interview/end", "/gw/interview/check_student", "/gw/interview/submit_draft", "/gw/interview/redo",
                   "/gw/interview/flip"}   # Index cards: the student flips a card (2026-11-05)
NEVER = {"/human", "/humanaudio", "/asr", "/record", "/download", "/set_audiotype", "/play_clip", "/clear_history",
         "/gw/v1/chat/completions", "/gw/session/finalize"}
NEVER_PREFIX = ("/download/",)
LIVE_PATHS = ("/__sf/live/status", "/__sf/live/start", "/__sf/live/stop")
FEEDBACK_PATH = "/__sf/feedback"                # edge-local, never proxied (contract 10f)
SAVE_PATH = "/__sf/save-to-usb"                 # edge-local, never proxied (contract 10g)
FEEDBACK_MAX_BODY = 12 * 1024 * 1024
FEEDBACK_TEXT_MAX = 5000                        # characters
FEEDBACK_PNG_MAX = 10 * 1024 * 1024             # decoded bytes
FEEDBACK_CONTEXT_MAX = 64 * 1024                # bytes of the compact JSON
FEEDBACK_PER_HOUR = 60
FEEDBACK_WINDOW_S = 3600.0
FEEDBACK_CONCURRENT = 2                         # uploads read at the same time; a third gets 429 before any body read
FEEDBACK_READ_S = 30.0                          # the whole body must arrive within this, else 408
FEEDBACK_JSON_DEPTH = 32                        # deepest nesting accepted (the body object is level 1)
FEEDBACK_JSON_CONTAINERS = 4096                 # objects and arrays in one body; a real one has about 70
FEEDBACK_CATEGORIES = ("bug", "looks-wrong", "idea", "other")
FEEDBACK_VIEWS = ("student", "professor", "setup")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
REQUEST_HEADERS = ("Content-Type", "Accept", "Range", "If-None-Match", "If-Modified-Since")   # nothing else is forwarded
INTERNAL_HEADER = governor.INTERNAL_HEADER
RESPONSE_HEADERS = ("Content-Type", "Content-Disposition", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified",
                    "Cache-Control")


@dataclass
class EdgeConfig:
    dist: Path
    backend_url: str = "http://127.0.0.1:38110"
    gateway_url: str = "http://127.0.0.1:38100"
    ollama_url: str = "http://127.0.0.1:11434"
    token_file: Path | None = None
    upstream_timeout_s: float = UPSTREAM_TIMEOUT_S
    kiosk_port: int = 8444                      # the plain-HTTP loopback listener: the only one without Secure cookies
    require_internal: bool = False              # box-like profiles: every proxied request carries X-SF-Internal
    secret_file: Path | None = None             # SF_INTERNAL_SECRET_FILE
    feedback: bool = False                      # POST /__sf/feedback on (box-like profiles unless SF_FEEDBACK=0)
    feedback_dir: Path | None = None            # $SF_DATA_DIR/feedback (feedback_store.default_dir())
    governor_json: Path | None = None           # read for governor_profile in each item
    stick_finder: Callable[[], Path | None] | None = field(default=None, repr=False)   # None: feedback_store.find_stick
    sf_home: Path | None = None                 # SF_HOME: Save to USB runs $SF_HOME/bin/sfctl collect
    collect_runner: Callable[[list[str], float], Any] | None = field(default=None, repr=False)   # None: usb_save.run_collect
    collect_timeout_s: float = usb_save.COLLECT_TIMEOUT_S
    accounts_db: Path | None = None             # sprintforge.db with the professor accounts; None: password sign-in is off
    account_cache_s: float = 2.0                # how long an account's version and state are trusted between reads
    signup: bool = False                        # POST /prof/signup on (config_from_env: on unless SF_WEB_SIGNUP=0)
    signup_per_hour: int = SIGNUP_PER_HOUR      # accounts one address may create in an hour
    signup_max_accounts: int = SIGNUP_MAX_ACCOUNTS   # no web sign-up once the table holds this many accounts
    _signup_made: dict = field(default_factory=dict, repr=False)       # address -> deque of times it created an account
    _signup_tries: dict = field(default_factory=dict, repr=False)      # address -> deque of times it asked for one
    _token: tuple[Any, str] = field(default=(None, ""), repr=False)
    _accounts: dict = field(default_factory=dict, repr=False)          # account id -> (expires, Account or None)
    _revoked: dict = field(default_factory=dict, repr=False)           # signed-out session id -> (account id, issued time)
    _revoked_floor: dict = field(default_factory=dict, repr=False)     # account id -> its cookies issued at or before: refused
    _user_throttle: Any = field(default_factory=prof_accounts.Throttle, repr=False)
    _ip_throttle: Any = field(default_factory=lambda: prof_accounts.Throttle(lock_after=IP_LOCK_AFTER), repr=False)
    _logins: int = field(default=0, repr=False)
    _secret: str = field(default="", repr=False)
    _feedback_times: collections.deque = field(default_factory=collections.deque, repr=False)
    _feedback_uploads: int = field(default=0, repr=False)
    _usb_running: bool = field(default=False, repr=False)

    def internal_secret(self) -> str | None:
        """None when no secret is required (laptop). Otherwise the secret, read once and again only while it
        is still missing (then ''), so an edge started a moment before sfctl wrote it recovers by itself."""
        if not self.require_internal:
            return None
        if not self._secret and self.secret_file is not None:
            try:
                self._secret = self.secret_file.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError):
                self._secret = ""
        return self._secret

    def token(self) -> str:
        """The professor token, re-read when the file changes (sprintforge start writes a new one per launch)."""
        if self.token_file is None:
            return ""
        try:
            stat = self.token_file.stat()
        except OSError:
            return ""
        key = (stat.st_mtime_ns, stat.st_size)
        if self._token[0] != key:
            try:
                self._token = (key, self.token_file.read_text(encoding="utf-8").strip())
            except OSError:
                return ""
        return self._token[1]


_key = getattr(web, "AppKey", lambda name, kind=None: name)   # typed app keys on aiohttp >= 3.9
CONFIG = _key("config", EdgeConfig)
SESSION = _key("session", aiohttp.ClientSession)


def feedback_enabled() -> bool:
    """Contract 10f: the feedback route is a box-like profile's (box, laptop8g), on unless SF_FEEDBACK=0."""
    return governor.box_like() and os.environ.get("SF_FEEDBACK", "").strip() != "0"


def signup_enabled() -> bool:
    """Create account on the chooser page (POST /prof/signup): on unless SF_WEB_SIGNUP=0 in the environment file."""
    return os.environ.get(SIGNUP_ENV, "").strip() != "0"


def env_count(name: str, default: int) -> int:
    """A whole number from 1 to 100000 in the environment, else the default (a typo never turns a limit off)."""
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 100000 else default


def config_from_env(dist: str | None = None, kiosk_port: int = 8444) -> EdgeConfig:
    home = os.environ.get("SF_HOME")
    if dist:
        dist_dir = Path(dist)
    elif home:
        dist_dir = Path(home) / "app" / "current" / "dist"
    else:
        dist_dir = ROOT / "dist"
    token_file = os.environ.get("SF_PROF_TOKEN_FILE")
    if not token_file and os.environ.get("XDG_RUNTIME_DIR"):
        token_file = str(Path(os.environ["XDG_RUNTIME_DIR"]) / "sprintforge" / "prof-token")
    urls = governor.service_urls()
    config = EdgeConfig(dist=dist_dir, backend_url=urls["backend"], gateway_url=urls["gateway"],
                        ollama_url=governor.models_config(ROOT)["ollama_url"],
                        token_file=Path(token_file) if token_file else None, kiosk_port=kiosk_port,
                        require_internal=governor.box_like(), secret_file=governor.internal_secret_file(),
                        feedback=feedback_enabled(), feedback_dir=feedback_store.default_dir(),
                        governor_json=governor.output_path(),
                        sf_home=Path(home).expanduser() if home else None,
                        accounts_db=prof_accounts.default_path(), signup=signup_enabled(),
                        signup_per_hour=env_count("SF_WEB_SIGNUP_PER_HOUR", SIGNUP_PER_HOUR),
                        signup_max_accounts=env_count("SF_WEB_SIGNUP_MAX_ACCOUNTS", SIGNUP_MAX_ACCOUNTS))
    config.internal_secret()            # read at startup (contract section 9)
    return config


# ------------------------------------------------------------------------------------ helpers
def kiosk_listener(request: web.Request, config: EdgeConfig) -> bool:
    """True only for the plain-HTTP kiosk listener: no TLS on this connection and its local port is the kiosk port."""
    if request.secure or not config.kiosk_port:
        return False
    sock = request.transport.get_extra_info("sockname") if request.transport else None
    try:
        return bool(sock) and int(sock[1]) == int(config.kiosk_port)
    except (TypeError, ValueError, IndexError):
        return False


def cookie_value(token: str) -> str:
    """The operator cookie (v1, a ticket or the kiosk /prof?token link): HMAC(token), the same for every browser."""
    return hmac.new(token.encode("utf-8"), b"sprintforge-prof-cookie-v1", hashlib.sha256).hexdigest()


COOKIE_V2 = re.compile(r"v2\.([1-9][0-9]{0,9})\.([1-9][0-9]{0,9})\.([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})")


def _v2_mac(token: str, account_id: int, version: int, issued: int, session: str) -> str:
    key = hmac.new(token.encode("utf-8"), b"sprintforge-prof-cookie-v2-key", hashlib.sha256).digest()
    return hmac.new(key, f"v2.{account_id}.{version}.{issued}.{session}.{EPOCH}".encode("ascii"), hashlib.sha256).hexdigest()


def cookie_v2(token: str, account_id: int, version: int, issued: int, session: str | None = None) -> str:
    """An account cookie: v2.<account id>.<password version>.<issued unix s>.<session id>.<HMAC, keyed from the token,
    of those and this process's EPOCH>. The session id is 128 fresh random bits, so two sign-ins never share a
    cookie and Sign out ends exactly one. It dies with the token (every launch, prof-revoke), when the password
    version moves (passwd, disable), after COOKIE_V2_MAX_AGE_S, and when the edge restarts (a new EPOCH)."""
    session = session or secrets.token_hex(16)
    return f"v2.{account_id}.{version}.{issued}.{session}.{_v2_mac(token, account_id, version, issued, session)}"


@dataclass(frozen=True)
class Professor:
    """Who a valid professor cookie belongs to: an account, or the operator (the team's ticket or kiosk link)."""
    operator: bool
    account: prof_accounts.Account | None = None

    @property
    def header(self) -> str:
        return "operator" if self.operator else f"account:{self.account.id}"

    def public(self) -> dict:
        return {"account": self.account.public() if self.account else None, "operator": self.operator}


async def account_state(config: EdgeConfig, account_id: int) -> prof_accounts.Account | None:
    """The account, read from the database at most every account_cache_s. Raises prof_accounts.Unavailable."""
    now = time.monotonic()
    cached = config._accounts.get(account_id)
    if cached is not None and cached[0] > now:
        return cached[1]
    account = await asyncio.to_thread(prof_accounts.get, account_id, config.accounts_db)
    if config.account_cache_s > 0:
        if len(config._accounts) > 1024:
            config._accounts.clear()
        config._accounts[account_id] = (now + config.account_cache_s, account)
    return account


async def professor_identity(request: web.Request, config: EdgeConfig) -> tuple[int, str | None, Professor | None]:
    """(200, None, who) with a valid professor cookie, (401, "missing", None) without one, (403, "stale" or
    "unavailable", None) with one that no longer works. The same on every listener and for every peer:
    loopback alone grants nothing (the box is shared, the kiosk listener is the student station)."""
    presented = request.cookies.get(COOKIE, "")
    if not presented:
        return 401, "missing", None
    token = config.token()
    if not token:
        return 403, "stale", None
    match = COOKIE_V2.fullmatch(presented)
    if match is None:
        if hmac.compare_digest(presented.encode("utf-8", "replace"), cookie_value(token).encode("ascii")):
            return 200, None, Professor(operator=True)
        return 403, "stale", None
    account_id, version, issued = (int(match.group(n)) for n in (1, 2, 3))
    if not hmac.compare_digest(match.group(5), _v2_mac(token, account_id, version, issued, match.group(4))):
        return 403, "stale", None
    now = time.time()
    if issued > now + 60 or now - issued > COOKIE_V2_MAX_AGE_S or match.group(4) in config._revoked \
            or issued <= config._revoked_floor.get(account_id, 0):
        return 403, "stale", None
    if config.accounts_db is None:
        return 403, "unavailable", None
    try:
        account = await account_state(config, account_id)
    except prof_accounts.Unavailable:
        return 403, "unavailable", None              # fail closed: no database, no account sign-in
    if account is None or not account.enabled or account.password_version != version:
        return 403, "stale", None
    return 200, None, Professor(operator=False, account=account)


def template(path: str) -> str:
    """A log-safe name for the path: known routes as they are, anything else reduced."""
    if path in STUDENT_BACKEND_POST or path in STUDENT_GW_GET or path in STUDENT_GW_POST or path in LIVE_PATHS \
            or path in ("/", "/prof", TICKET_PATH, LOGIN_PATH, LOGOUT_PATH, SIGNUP_PATH, PROF_STATUS_PATH, FEEDBACK_PATH,
                        SAVE_PATH):
        return path
    for prefix in STUDENT_GW_IMAGE:
        if path.startswith(prefix):
            return prefix if path == prefix else prefix + "*"
    folded = path.lower().rstrip("/")
    if folded in NEVER:
        return folded
    if folded.startswith(NEVER_PREFIX):
        return "/download/*"
    if path.startswith("/__sf/"):
        return "/__sf/*"
    if path.startswith("/gw/"):
        parts = [p if p.replace("_", "").replace("-", "").isalpha() and len(p) <= 32 else "*" for p in path.split("/")[2:5]]
        return "/gw/" + "/".join(parts)
    if path.startswith("/assets/"):
        return "/assets/*"
    return "static"


def json_error(status: int, message: str, **extra: Any) -> web.Response:
    return web.json_response({"ok": False, "error": message, **extra}, status=status)


def bad_path(request: web.Request) -> bool:
    """Percent-encoded paths, empty or dot segments and backslashes are refused before any routing."""
    path, raw = request.rel_url.path, request.rel_url.raw_path
    if raw != path or "\\" in path or "\x00" in path or "//" in path:
        return True
    return any(part in (".", "..") for part in path.split("/"))


# ------------------------------------------------------------------------------------ proxy
async def proxy(request: web.Request, base: str, upstream_path: str, professor: str = "none") -> web.Response:
    """Forward the request. professor is the X-SF-Professor value the edge vouches for ("account:<id>", "operator",
    or "none" on student routes); a client's own X-SF-Professor (like any header outside REQUEST_HEADERS) is never
    forwarded, so only this value reaches the gateway."""
    config: EdgeConfig = request.app[CONFIG]
    body = None
    if request.method == "POST":
        # A file upload has its own limit (upload_limits.py, the gateway's numbers), anything else MAX_BODY. Refused
        # here with the gateway's own sentence, as JSON, before the body is read or forwarded.
        limit = upload_limits.find(upstream_path, request.query.get("part", "")) if base == config.gateway_url else None
        cap, too_large = (limit.bytes, limit.message) if limit else (MAX_BODY, BODY_TOO_LARGE)
        if request.content_length is not None and request.content_length > cap:
            return json_error(413, too_large)
        # Read with the route's cap enforced as the bytes arrive: a chunked body carries no length up front, and
        # reading it whole first would hold up to the global limit before the route's own limit was checked.
        raw = bytearray()
        async for piece in request.content.iter_chunked(64 * 1024):
            raw += piece
            if len(raw) > cap:
                return json_error(413, too_large)
        body = io.BytesIO(bytes(raw))                       # buffered: sent with Content-Length
    query = request.rel_url.raw_query_string
    url = URL(base.rstrip("/") + upstream_path + (f"?{query}" if query else ""), encoded=True)
    headers = {name: request.headers[name] for name in REQUEST_HEADERS if name in request.headers}
    headers[PROFESSOR_HEADER] = professor
    secret = config.internal_secret()
    if secret == "":                                   # box-like profile, and sprintforge start has not written it yet
        return json_error(503, "the services are not ready: no internal secret yet (run sprintforge start)")
    if secret:
        headers[INTERNAL_HEADER] = secret
    session: aiohttp.ClientSession = request.app[SESSION]
    try:
        async with session.request(request.method, url, data=body, headers=headers, allow_redirects=False,
                                   timeout=aiohttp.ClientTimeout(total=config.upstream_timeout_s)) as upstream:
            payload = await upstream.read()
            out = web.Response(status=upstream.status, body=payload)
            for name in RESPONSE_HEADERS:
                if name in upstream.headers:
                    out.headers[name] = upstream.headers[name]
            return out
    except asyncio.TimeoutError:
        return json_error(504, "the service did not answer in time")
    except aiohttp.ClientError:
        return json_error(502, "the service is not answering")


async def probe(session: aiohttp.ClientSession, url: str, want_ok: bool = False, want_ready: bool = False) -> bool:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=PROBE_TIMEOUT_S)) as response:
            if not want_ok and not want_ready:
                return True
            if response.status != 200:
                return False
            data = await response.json(content_type=None)
            return isinstance(data, dict) and (data.get("ok") is True if want_ok else bool(data.get("ready", True)))
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return False


# ------------------------------------------------------------------------------------ the fake launcher contract
async def live(request: web.Request, action: str) -> web.Response:
    config: EdgeConfig = request.app[CONFIG]
    if action not in ("status", "start", "stop"):
        return json_error(404, "Not found.")
    if action == "status":
        if request.method not in ("GET", "HEAD"):
            return web.json_response({"ok": False, "error": "Use GET."}, status=405, headers={"Allow": "GET, HEAD"})
        session = request.app[SESSION]
        gateway, backend, ollama = await asyncio.gather(
            probe(session, config.gateway_url + "/health", want_ok=True),
            probe(session, config.backend_url + "/health", want_ready=True),
            probe(session, config.ollama_url + "/api/version"))
        return web.json_response({
            "available": True, "gateway": gateway, "backend": backend, "retrieval": False, "ollama": ollama,
            "starting": False, "stopping": False, "last_action": None, "last_exit": None, "last_error": None,
            "log_tail": [], "session_active": False, "stop_blocked": STOP_MESSAGE, "foreign_services": None,
            "managed_by": "systemd", "feedback": bool(config.feedback)})
    if request.method != "POST":
        return web.json_response({"ok": False, "error": "Use POST."}, status=405, headers={"Allow": "POST"})
    if action == "start":
        return web.json_response({"ok": True, "started": False, "already_running": True})
    return web.json_response({"ok": False, "error": STOP_MESSAGE, "stop_blocked": STOP_MESSAGE}, status=409)


async def prof_login(request: web.Request) -> web.Response:
    if request.method not in ("GET", "HEAD"):
        return json_error(405, "Use GET.")
    config: EdgeConfig = request.app[CONFIG]
    if not kiosk_listener(request, config):
        # the token is long-lived; over the network it would land in a laptop's URL history (docs/launcher.md)
        return web.Response(status=403, text=PROF_LINK_REFUSED, content_type="text/html")
    token = config.token()
    given = request.query.get("token", "")
    if not token or not given or not hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
        return web.Response(status=403, text="This professor link is not valid for this launch.\n")
    response = web.Response(status=303, headers={"Location": PROFESSOR_LANDING})
    set_prof_cookie(response, request, config, token)
    return response


def set_prof_cookie(response: web.Response, request: web.Request, config: EdgeConfig, token: str,
                    value: str | None = None) -> None:
    # Secure everywhere except the plain-HTTP kiosk listener, where a browser would not send it back. value: an
    # account cookie (cookie_v2); without it the operator cookie (a ticket or the kiosk link)
    response.set_cookie(COOKIE, value or cookie_value(token), httponly=True, secure=not kiosk_listener(request, config),
                        samesite="Strict", path="/")


SIGN_IN_AGAIN_PAGE = ("<!doctype html><html lang=en><meta charset=utf-8><meta name=referrer content=no-referrer>"
                      "<title>Sign in again</title><p>Your professor sign-in ended.</p>"
                      '<p><a href="/">Sign in again</a></p></html>\n')


PROF_LINK_REFUSED = ("<!doctype html><meta charset=utf-8><title>SprintForge Professor</title>"
                     "<p>Professor links with a token work only in the server's own browser, never over the network.</p>"
                     "<p>From a laptop, use the SprintForge Professor (Room 2011) shortcut: it signs in with a one-time "
                     "ticket.</p>\n")


TICKET_FORM = ("<!doctype html><html lang=en><meta charset=utf-8><meta name=referrer content=no-referrer>"
               "<meta name=viewport content='width=device-width, initial-scale=1'><title>SprintForge Professor sign-in</title>"
               "<body style='font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem;line-height:1.5'>"
               "<h1>Sign in as Professor</h1>"
               "<p>On the server (for example in your SSH login), run <code>~/.local/bin/sprintforge prof-ticket</code>. "
               "Within 60 seconds, paste the line it prints here. A ticket works once; there is nothing to bookmark.</p>"
               "<form method=post action='/prof/ticket'><label for=ticket>One-time ticket</label><br>"
               "<input id=ticket name=ticket required autocomplete=off autocapitalize=off spellcheck=false maxlength=64 "
               "size=48 autofocus> <button type=submit>Sign in</button></form>"
               "<p>On Pat's laptop, the SprintForge Professor (Room 2011) shortcut does this in one click.</p></body></html>\n")


TICKET_REFUSED = ("<!doctype html><meta charset=utf-8><title>SprintForge Professor</title>"
                  "<p>This professor sign-in ticket was already used, has expired, or is from an earlier launch.</p>"
                  "<p>Open the SprintForge Professor shortcut again for a new one.</p>\n")


async def ticket_login(request: web.Request) -> web.Response:
    """POST /prof/ticket: burn a one-time ticket (prof_ticket.redeem) and set the professor cookie. GET shows a
    form to paste one by hand (a grader with SSH runs sprintforge prof-ticket): it is POSTed, never put in a URL."""
    if request.method in ("GET", "HEAD"):
        return web.Response(status=200, text=TICKET_FORM, content_type="text/html",
                            headers={"Cache-Control": "no-store"})
    if request.method != "POST":
        return web.Response(status=405, text="Use POST.\n", headers={"Allow": "GET, POST"})
    config: EdgeConfig = request.app[CONFIG]
    raw = await read_limited(request, TICKET_MAX_BODY)
    given = ""
    if raw is not None:
        try:
            from urllib.parse import parse_qs
            given = (parse_qs(raw.decode("ascii"), max_num_fields=4).get("ticket") or [""])[0].strip()  # a pasted line
        except (UnicodeDecodeError, ValueError):
            given = ""
    token = config.token()
    if not token or config.token_file is None or not prof_ticket.redeem(config.token_file, given):
        return web.Response(status=403, text=TICKET_REFUSED, content_type="text/html")
    response = web.Response(status=303, headers={"Location": PROFESSOR_LANDING})
    set_prof_cookie(response, request, config, token)
    return response


async def prof_signin_status(request: web.Request) -> web.Response:
    if request.method not in ("GET", "HEAD"):
        return json_error(405, "Use GET.")
    config: EdgeConfig = request.app[CONFIG]
    status, reason, who = await professor_identity(request, config)
    # "signup": true only while Create account is on (SF_WEB_SIGNUP not 0): the chooser shows its button only then
    return web.json_response({"signed_in": status == 200, "reason": reason,
                              **(who.public() if who else {"account": None, "operator": False}),
                              **({"signup": True} if signup_open(config) else {})})


def too_many_logins(wait_s: float) -> web.Response:
    seconds = max(1, int(wait_s + 0.999))
    return web.json_response({"ok": False, "error": f"Too many sign-in attempts. Try again in {seconds} seconds.",
                              "retry_after": seconds}, status=429, headers={"Retry-After": str(seconds)})


async def password_login(request: web.Request) -> web.Response:
    """POST /prof/login {username, password}: the professor sign-in form (ProfessorSignIn.vue). The X-SprintForge
    header is required like on every other POST (dispatch). A wrong password, an unknown or disabled username and
    a malformed one all get the same 401 after the same scrypt work. Throttled per username and per address
    (prof_accounts.Throttle, plus the account's own lockout); the scrypt work runs in a worker thread.
    A failure for an account that is turned off is not counted per username here: the account's own lockout in
    the table throttles it with the same answers, and prof-enable clears that lockout, so the test account can
    sign in at once after it is turned on (this process cannot see prof-enable, so its own lock would stay)."""
    if request.method != "POST":
        return web.json_response({"ok": False, "error": "Use POST."}, status=405, headers={"Allow": "POST"})
    config: EdgeConfig = request.app[CONFIG]
    if request.content_type != "application/json":
        return json_error(415, "send the sign-in as application/json")
    # The body is read and the throttle checked BEFORE a hashing slot is taken: a client that sends headers and
    # then no body holds nothing but its own connection, so it cannot keep the slots busy (LOGIN_READ_S is short).
    try:
        raw = await asyncio.wait_for(read_limited(request, LOGIN_MAX_BODY), LOGIN_READ_S)
    except asyncio.TimeoutError:
        return json_error(408, "the sign-in took too long to arrive")
    except Exception:                                       # noqa: BLE001 - the client went away mid-body
        return json_error(400, "the sign-in did not arrive")
    if raw is None:
        return json_error(413, "the sign-in is too large")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("username"), str) or not isinstance(body.get("password"), str):
        return json_error(400, "Enter a username and a password.")
    username, password = body["username"], body["password"]
    address = request.remote or "-"
    user_key = "u:" + username.strip().casefold()[:64]
    wait = max(config._ip_throttle.check(address), config._user_throttle.check(user_key))
    if wait:
        return too_many_logins(wait)
    token = config.token()
    if not token:
        return json_error(503, "Professor sign-in is not ready: SprintForge has not started on this server.")
    if config.accounts_db is None:
        return json_error(503, prof_accounts.UNAVAILABLE)
    if config._logins >= LOGIN_CONCURRENT:                 # the slot covers the scrypt work only
        return web.json_response({"ok": False, "error": LOGIN_BUSY, "busy": True, "retry_after": 2}, status=429,
                                 headers={"Retry-After": "2"})
    config._logins += 1                                     # no await between the check and this line
    try:
        result = await asyncio.to_thread(prof_accounts.authenticate, username, password, config.accounts_db)
    except prof_accounts.Unavailable:
        LOG.warning("professor sign-in refused: the account database could not be opened")
        return json_error(503, prof_accounts.UNAVAILABLE)
    finally:
        config._logins -= 1
    if result.status == "locked":
        return too_many_logins(result.retry_after)
    if result.status != "ok" or result.account is None:
        if not result.disabled:
            config._user_throttle.fail(user_key)
        config._ip_throttle.fail(address)
        return json_error(401, WRONG_LOGIN)
    config._user_throttle.clear(user_key)                  # the address counter is not reset: Duke / Dog is public
    account = result.account
    config._accounts.pop(account.id, None)
    response = web.json_response({"ok": True, "redirect": PROFESSOR_LANDING,
                                  **Professor(operator=False, account=account).public()})
    set_prof_cookie(response, request, config, token,
                    cookie_v2(token, account.id, account.password_version, int(time.time())))
    return response


def live_v2_cookie(config: EdgeConfig, presented: str) -> tuple[str, int, int] | None:
    """(session id, account id, issued) when presented is an account cookie with a valid MAC for this launch's token
    and this edge process, inside its 12 hours, else None. Forged or expired values never reach the signed-out
    list, so they cannot crowd it."""
    match = COOKIE_V2.fullmatch(presented or "")
    token = config.token()
    if match is None or not token:
        return None
    account_id, version, issued = (int(match.group(n)) for n in (1, 2, 3))
    if not hmac.compare_digest(match.group(5), _v2_mac(token, account_id, version, issued, match.group(4))):
        return None
    now = time.time()
    if issued > now + 60 or now - issued > COOKIE_V2_MAX_AGE_S:
        return None
    return match.group(4), account_id, issued


def remember_signed_out(config: EdgeConfig, session: str, account_id: int, issued: int) -> None:
    """Add a signed-out cookie by its session id. When the list is full, entries past COOKIE_V2_MAX_AGE_S (dead anyway)
    go first. If it is still full, the account with the most entries (on a tie, the one signing out now) loses its
    oldest-issued entry, and that account's cookies issued at or before it are refused from then on (_revoked_floor):
    fail safe, a forgotten sign-out never comes back to life. The floor is per account, so an account that fills the
    list by signing in and out in a loop (the public test account can) ends only its own older sign-ins."""
    revoked = config._revoked
    if session not in revoked and len(revoked) >= REVOKED_MAX:
        cutoff = time.time() - COOKIE_V2_MAX_AGE_S
        for old in [s for s, (_owner, when) in revoked.items() if when < cutoff]:
            del revoked[old]
        if len(revoked) >= REVOKED_MAX:
            held = collections.Counter(owner for owner, _when in revoked.values())
            most = max(held, key=lambda owner: (held[owner], owner == account_id))
            oldest = min((s for s, (owner, _when) in revoked.items() if owner == most), key=lambda s: revoked[s][1])
            config._revoked_floor[most] = max(config._revoked_floor.get(most, 0), revoked.pop(oldest)[1])
    revoked[session] = (account_id, issued)


async def logout(request: web.Request) -> web.Response:
    """POST /prof/logout: clear this browser's professor cookie. An account cookie is also remembered as signed out
    (by its session id) while this edge process lives, so a copy of it stops working too; an edge restart ends
    every account cookie signed before it (EPOCH), so the copy cannot come back then either. The operator cookie is
    shared by every operator browser: only sprintforge prof-revoke ends it everywhere."""
    if request.method != "POST":
        return web.json_response({"ok": False, "error": "Use POST."}, status=405, headers={"Allow": "POST"})
    config: EdgeConfig = request.app[CONFIG]
    live = live_v2_cookie(config, request.cookies.get(COOKIE, ""))
    if live is not None:                            # only a genuine, unexpired account cookie is remembered
        remember_signed_out(config, *live)
    response = web.json_response({"ok": True, "signed_in": False})   # the browser's cookie is cleared in every case
    response.set_cookie(COOKIE, "", max_age=0, expires="Thu, 01 Jan 1970 00:00:00 GMT", httponly=True,
                        secure=not kiosk_listener(request, config), samesite="Strict", path="/")
    return response


# ------------------------------------------------------------------------------------ create account (2026-11-11)
def signup_open(config: EdgeConfig) -> bool:
    return bool(config.signup and config.accounts_db is not None)


def hourly_wait(times: dict, key: str, limit: int, now: float) -> float:
    """0 when key did the thing fewer than limit times in the last SIGNUP_WINDOW_S, else the seconds until it may
    again. Old entries, and keys with none left, are dropped here."""
    for other in [k for k, seen in times.items() if not seen or now - seen[-1] >= SIGNUP_WINDOW_S]:
        del times[other]
    seen = times.get(key)
    if seen is None:
        return 0.0
    while seen and now - seen[0] >= SIGNUP_WINDOW_S:
        seen.popleft()
    return 0.0 if len(seen) < limit else SIGNUP_WINDOW_S - (now - seen[0])


def hourly_mark(times: dict, key: str, now: float) -> None:
    """Remember that key did the thing now. At most 4096 keys are kept."""
    if key not in times and len(times) >= 4096:
        del times[min(times, key=lambda k: times[k][-1])]      # the address that was quiet the longest
    times.setdefault(key, collections.deque()).append(now)


def signup_wait(message: str, wait_s: float) -> web.Response:
    seconds = max(1, int(wait_s + 0.999))
    minutes = max(1, (seconds + 59) // 60)
    again = f"Try again in {minutes} minute{'' if minutes == 1 else 's'}, or ask the SprintForge team for an account."
    return web.json_response({"ok": False, "error": f"{message} {again}", "retry_after": seconds}, status=429,
                             headers={"Retry-After": str(seconds)})


async def signup(request: web.Request) -> web.Response:
    """POST /prof/signup {username, password, password_again}: Create account on the chooser page (ProfessorSignUp.vue).

    The account is made by prof_accounts.add, so the username and password rules and the scrypt hashing are the
    ones sprintforge prof-add uses. On success the browser is signed in at once, with the cookie /prof/login sets.
    The damage a stranger on the lab network can do is bounded: the operator turns the route off with
    SF_WEB_SIGNUP=0; one address creates at most signup_per_hour accounts and sends at most SIGNUP_TRIES_PER_HOUR
    sign-ups that reach the account table (taken names included) in an hour; the table never grows past
    signup_max_accounts; and a new account owns nothing, so it sees no other account's record and none of the
    unowned ones (prof_accounts.add, web=True). "That name is taken." is the only answer that says a name exists,
    and it comes only from this route."""
    if request.method != "POST":
        return web.json_response({"ok": False, "error": "Use POST."}, status=405, headers={"Allow": "POST"})
    config: EdgeConfig = request.app[CONFIG]
    if not signup_open(config):
        return json_error(403, SIGNUP_OFF)
    if request.content_type != "application/json":
        return json_error(415, "send the new account as application/json")
    try:
        raw = await asyncio.wait_for(read_limited(request, LOGIN_MAX_BODY), LOGIN_READ_S)
    except asyncio.TimeoutError:
        return json_error(408, "the new account took too long to arrive")
    except Exception:                                       # noqa: BLE001 - the client went away mid-body
        return json_error(400, "the new account did not arrive")
    if raw is None:
        return json_error(413, "the new account is too large")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict) or not all(isinstance(body.get(k), str) for k in ("username", "password", "password_again")):
        return json_error(400, "Enter a username, and type the password twice.")
    try:                                                    # the rules of prof-add, checked before any hashing
        username = prof_accounts.validate_username(body["username"])
        if body["password"] != body["password_again"]:
            raise ValueError(SIGNUP_DIFFERENT)
        password = prof_accounts.validate_password(body["password"])
    except ValueError as exc:
        return json_error(400, str(exc))
    token = config.token()
    if not token:
        return json_error(503, "Professor sign-in is not ready: SprintForge has not started on this server.")
    address, now = request.remote or "-", time.monotonic()
    wait = hourly_wait(config._signup_made, address, config.signup_per_hour, now)
    if wait:
        return signup_wait(f"This computer's network address already created {config.signup_per_hour} "
                           f"account{'' if config.signup_per_hour == 1 else 's'} in the last hour.", wait)
    wait = hourly_wait(config._signup_tries, address, SIGNUP_TRIES_PER_HOUR, now)
    if wait:
        return signup_wait("Too many tries to create an account from this computer's network address.", wait)
    if config._logins >= LOGIN_CONCURRENT:                 # the same scrypt slots as the sign-in
        return web.json_response({"ok": False, "error": LOGIN_BUSY, "busy": True, "retry_after": 2}, status=429,
                                 headers={"Retry-After": "2"})
    config._logins += 1                                     # no await between the checks above and these three lines
    hourly_mark(config._signup_tries, address, now)
    hourly_mark(config._signup_made, address, now)          # the slot is taken before the work, and given back below
    account = None
    try:
        account = await asyncio.to_thread(prof_accounts.add, username, password, None, config.accounts_db,
                                          web=True, max_accounts=config.signup_max_accounts)
    except prof_accounts.AccountsFull:
        return json_error(403, f"This server already has {config.signup_max_accounts} professor accounts, the most it "
                               "allows, so no new one can be created here. Ask the SprintForge team for an account.",
                          full=True)
    except prof_accounts.NameTaken:
        return json_error(409, SIGNUP_TAKEN, taken=True)
    except ValueError as exc:                               # a rule of prof_accounts.add that the checks above missed
        return json_error(400, str(exc))
    except prof_accounts.Unavailable:
        LOG.warning("create account refused: the account database could not be opened")
        return json_error(503, prof_accounts.UNAVAILABLE)
    finally:
        config._logins -= 1
        if account is None:
            made = config._signup_made.get(address)
            if made and now in made:
                made.remove(now)
    LOG.info("create account: a professor account was made on the web (account id %d)", account.id)
    response = web.json_response({"ok": True, "created": True, "redirect": PROFESSOR_LANDING,
                                  **Professor(operator=False, account=account).public()}, status=201)
    set_prof_cookie(response, request, config, token,
                    cookie_v2(token, account.id, account.password_version, int(time.time())))
    return response


# ------------------------------------------------------------------------------------ tester feedback (contract 10f)
class FeedbackRefused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


async def read_limited(request: web.Request, limit: int) -> bytes | None:
    """The body, or None as soon as it is over the limit (a chunked body included)."""
    if request.content_length is not None and request.content_length > limit:
        return None
    buf = bytearray()
    while True:
        chunk = await request.content.read(256 * 1024)
        if not chunk:
            return bytes(buf)
        buf += chunk
        if len(buf) > limit:
            return None


_JSON_STRING = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"', re.S)
_NOT_BRACKETS = bytes(b for b in range(256) if b not in b"[]{}")


def json_shape_problem(raw: bytes) -> str | None:
    """Why the raw JSON is refused before it is parsed: nested deeper than FEEDBACK_JSON_DEPTH, or more than
    FEEDBACK_JSON_CONTAINERS objects and arrays. Strings are blanked first, so brackets inside them do not count."""
    bare = _JSON_STRING.sub(b'""', raw)
    if bare.count(b"[") + bare.count(b"{") > FEEDBACK_JSON_CONTAINERS:
        return "the body holds too many objects and arrays"
    depth = 0
    for byte in bare.translate(None, _NOT_BRACKETS):
        if byte in (0x5B, 0x7B):
            depth += 1
            if depth > FEEDBACK_JSON_DEPTH:
                return f"the body is nested deeper than {FEEDBACK_JSON_DEPTH} levels"
        else:
            depth -= 1
    return None


def utf8_clean(value: Any) -> bool:
    """False when a string in it (keys included) holds a lone surrogate, which cannot be written as UTF-8."""
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def parse_feedback(raw: bytes) -> tuple[dict[str, Any], bytes | None]:
    """The fields to store and the decoded PNG (or None). Raises FeedbackRefused with the status to answer."""
    try:
        text_body = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise FeedbackRefused(400, "the body is not valid UTF-8") from None
    problem = json_shape_problem(raw)
    if problem:
        raise FeedbackRefused(400, problem)
    try:
        body = json.loads(text_body)
    except (ValueError, RecursionError):
        raise FeedbackRefused(400, "the body is not JSON") from None
    if not isinstance(body, dict):
        raise FeedbackRefused(400, "the body must be a JSON object")
    text = body.get("text", "")
    if not isinstance(text, str):
        raise FeedbackRefused(400, "text must be a string")
    if len(text) > FEEDBACK_TEXT_MAX:
        raise FeedbackRefused(400, f"text is longer than {FEEDBACK_TEXT_MAX} characters")
    if not utf8_clean(text):
        raise FeedbackRefused(400, "text holds invalid Unicode")
    category, view = body.get("category"), body.get("view")
    if category not in FEEDBACK_CATEGORIES:
        raise FeedbackRefused(400, "category must be one of " + ", ".join(FEEDBACK_CATEGORIES))
    if view not in FEEDBACK_VIEWS:
        raise FeedbackRefused(400, "view must be one of " + ", ".join(FEEDBACK_VIEWS))
    png = None
    shot = body.get("screenshot_png")
    if shot is not None:
        if not isinstance(shot, str):
            raise FeedbackRefused(400, "screenshot_png must be a base64 string")
        if shot.startswith("data:image/png;base64,"):
            shot = shot[len("data:image/png;base64,"):]
        if len(shot) > (FEEDBACK_PNG_MAX + 2) // 3 * 4 + 4:
            raise FeedbackRefused(413, "the screenshot is larger than 10 MB")
        try:
            png = base64.b64decode(shot, validate=True)
        except (binascii.Error, ValueError):
            raise FeedbackRefused(400, "screenshot_png is not base64") from None
        if len(png) > FEEDBACK_PNG_MAX:
            raise FeedbackRefused(413, "the screenshot is larger than 10 MB")
        if not png.startswith(PNG_MAGIC):
            raise FeedbackRefused(400, "screenshot_png is not a PNG")
    context = body.get("context")
    if context is not None:
        if not isinstance(context, dict):
            raise FeedbackRefused(400, "context must be an object")
        try:
            size = len(json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except UnicodeEncodeError:
            raise FeedbackRefused(400, "context holds invalid Unicode") from None
        if size > FEEDBACK_CONTEXT_MAX:
            raise FeedbackRefused(413, "context is larger than 64 KB")
    if not text.strip() and png is None:
        raise FeedbackRefused(400, "write something or include the screenshot")
    return {"text": text, "category": category, "view": view, "context": context}, png


def feedback_slot_free(config: EdgeConfig, now: float) -> float:
    """0 when another item fits in this hour, else the seconds until one does."""
    times = config._feedback_times
    while times and now - times[0] >= FEEDBACK_WINDOW_S:
        times.popleft()
    return 0.0 if len(times) < FEEDBACK_PER_HOUR else FEEDBACK_WINDOW_S - (now - times[0])


async def feedback(request: web.Request) -> web.Response:
    """POST /__sf/feedback: one tester feedback item, saved on the box and copied to the stick when mounted."""
    config: EdgeConfig = request.app[CONFIG]
    if not config.feedback:
        return json_error(404, "Not found.")
    if request.method != "POST":
        return web.json_response({"ok": False, "error": "Use POST."}, status=405, headers={"Allow": "POST"})
    if request.content_type != "application/json":
        return json_error(415, "send the feedback as application/json")

    def too_many(wait_s: float) -> web.Response:
        return web.json_response({"ok": False, "error": f"at most {FEEDBACK_PER_HOUR} feedback items an hour"},
                                 status=429, headers={"Retry-After": str(int(wait_s) + 1)})

    wait_s = feedback_slot_free(config, time.monotonic())
    if wait_s:
        return too_many(wait_s)
    if config._feedback_uploads >= FEEDBACK_CONCURRENT:     # bounded before any body is read: memory stays small
        return web.json_response({"ok": False, "error": "another feedback upload is still running; try again in a moment"},
                                 status=429, headers={"Retry-After": "5"})
    config._feedback_uploads += 1                           # no await between the check and this line
    try:
        return await feedback_upload(request, config, too_many)
    finally:
        config._feedback_uploads -= 1


async def feedback_upload(request: web.Request, config: EdgeConfig, too_many: Callable[[float], web.Response]) -> web.Response:
    """The body (within FEEDBACK_READ_S), its checks (in a worker thread), the hourly slot, then the files."""
    try:
        raw = await asyncio.wait_for(read_limited(request, FEEDBACK_MAX_BODY), FEEDBACK_READ_S)
    except asyncio.TimeoutError:
        return json_error(408, f"the upload took longer than {FEEDBACK_READ_S:.0f} s")
    except Exception:                                       # noqa: BLE001 - the client went away mid-upload
        return json_error(400, "the upload did not finish")
    if raw is None:
        return json_error(413, "the feedback is larger than 12 MB")
    try:
        fields, png = await asyncio.to_thread(parse_feedback, raw)
    except FeedbackRefused as refused:
        return json_error(refused.status, refused.message)
    now = time.monotonic()
    wait_s = feedback_slot_free(config, now)      # again: other items may have arrived while this body was read
    if wait_s:
        return too_many(wait_s)
    config._feedback_times.append(now)             # the slot is taken before the write, so no burst gets past 60
    listener = "kiosk" if kiosk_listener(request, config) else ("https" if request.secure else "http")
    try:
        saved = await asyncio.to_thread(feedback_store.save, fields, png, listener=listener, root=config.feedback_dir,
                                        governor_json=config.governor_json,
                                        stick_finder=config.stick_finder or feedback_store.find_stick)
    except OSError as exc:
        try:
            config._feedback_times.remove(now)
        except ValueError:
            pass
        LOG.warning("feedback: the box copy failed (%s)", type(exc).__name__)
        return json_error(500, "the feedback could not be saved on the box")
    LOG.info("feedback %s saved to %s", saved.id, "+".join(saved.saved_to))
    return web.json_response({"ok": True, "id": saved.id, "saved_to": saved.saved_to})


async def save_to_usb(request: web.Request) -> web.Response:
    """POST /__sf/save-to-usb (contract 10g): sprintforge collect, else the feedback copy, then os.sync(). One at a time."""
    config: EdgeConfig = request.app[CONFIG]
    if not config.feedback:                       # the same gate as feedback: box-like profile, SF_FEEDBACK not 0
        return json_error(404, "Not found.")
    if request.method != "POST":
        return web.json_response({"ok": False, "error": "Use POST."}, status=405, headers={"Allow": "POST"})
    if config._usb_running:
        return json_error(409, "A save to the USB stick is already running. Wait for it to finish.")
    config._usb_running = True                    # no await between the check and this line
    try:
        result, info = await asyncio.to_thread(
            usb_save.save, sf_home=config.sf_home, feedback_dir=config.feedback_dir or feedback_store.default_dir(),
            stick_finder=config.stick_finder or feedback_store.find_stick,
            runner=config.collect_runner or usb_save.run_collect, timeout_s=config.collect_timeout_s)
    except Exception as exc:                      # noqa: BLE001 - the page always gets an answer it can show
        LOG.warning("save to USB failed (%s)", type(exc).__name__)
        return web.json_response({"ok": False, "stick": False, "bundle": None, "feedback_copied": 0,
                                  "message": usb_save.NOT_FINISHED}, status=500)
    finally:
        config._usb_running = False
    LOG.info("save to USB via %s%s: stick %s, %d feedback item(s), bundle %s, %.1f s", info["via"],
             f" ({info['why']})" if info.get("why") else "", "yes" if result["stick"] else "no",
             result["feedback_copied"], "yes" if result["bundle"] else "no", info["seconds"])
    return web.json_response(result)


# ------------------------------------------------------------------------------------ static page
async def static(request: web.Request, path: str) -> web.StreamResponse:
    if request.method not in ("GET", "HEAD"):
        return json_error(404, "not found")
    root = request.app[CONFIG].dist.resolve()
    index = root / "index.html"
    rel = path.lstrip("/")
    target = (root / rel).resolve() if rel else index
    hidden = any(part.startswith(".") for part in rel.split("/") if part)
    if not hidden and (target == root or root in target.parents) and target.is_file():
        headers = {"Cache-Control": "no-cache"} if target == index else {}
        return web.FileResponse(target, headers=headers)
    last = rel.rsplit("/", 1)[-1]
    if not hidden and "." not in last and index.is_file():   # SPA fallback for page paths, never for missing files
        return web.FileResponse(index, headers={"Cache-Control": "no-cache"})
    return web.Response(status=404, text="Not found.\n")


# ------------------------------------------------------------------------------------ dispatch
async def dispatch(request: web.Request) -> web.StreamResponse:
    config: EdgeConfig = request.app[CONFIG]
    if bad_path(request):
        return json_error(400, "bad path")
    path, method = request.path, request.method
    folded = path.lower().rstrip("/") or "/"
    if folded in NEVER or folded.startswith(NEVER_PREFIX):
        return json_error(404, "not found")
    if method not in ("GET", "HEAD", "POST"):
        return json_error(405, "method not allowed")
    if method == "POST" and path != TICKET_PATH and request.headers.get(HEADER, "").strip() != HEADER_VALUE:
        return json_error(403, f"the {HEADER} header is missing or wrong")
    if path == "/__sf/instance":
        secret = config.internal_secret()
        if not kiosk_listener(request, config) or not secret or not hmac.compare_digest(
                request.headers.get(INTERNAL_HEADER, "").encode("utf-8"), secret.encode("utf-8")):
            return json_error(403, "instance check refused")
        return web.json_response({"ok": True, "home": str(config.sf_home)})
    if path.startswith("/__sf/live/"):
        return await live(request, path[len("/__sf/live/"):])
    if path == PROF_STATUS_PATH:
        return await prof_signin_status(request)
    if path in ("/__sf/selftest/setup", "/__sf/selftest/start"):
        secret = config.internal_secret()
        if not kiosk_listener(request, config) or not secret or not hmac.compare_digest(
                request.headers.get(INTERNAL_HEADER, "").encode("utf-8"), secret.encode("utf-8")):
            return json_error(403, "setup self-test refused")
        expected = "GET" if path.endswith("/setup") else "POST"
        if method != expected:
            return json_error(405, "Use " + expected + ".")
        return await proxy(request, config.gateway_url, "/interview/selftest_" + path.rsplit("/", 1)[-1])
    if path == FEEDBACK_PATH:                                   # edge-local: answered here, never proxied
        return await feedback(request)
    if path == SAVE_PATH:                                       # edge-local as well
        return await save_to_usb(request)
    if path.startswith("/__sf/"):
        return json_error(404, "Not found.")
    if path == "/prof":
        return await prof_login(request)
    if path == TICKET_PATH:
        return await ticket_login(request)
    if path == LOGIN_PATH:
        return await password_login(request)
    if path == LOGOUT_PATH:
        return await logout(request)
    if path == SIGNUP_PATH:
        return await signup(request)
    if path in STUDENT_BACKEND_POST:
        return await proxy(request, config.backend_url, path) if method == "POST" else json_error(405, "Use POST.")
    if path.startswith("/gw/"):
        upstream_path = path[len("/gw"):]                     # the vite.config.js rewrite: ^/gw -> ''
        if upstream_path in ("/interview/selftest_setup", "/interview/selftest_start"):
            return json_error(403, "Use the local setup self-test command.")
        if path in STUDENT_GW_GET or path.startswith(STUDENT_GW_IMAGE):
            return await proxy(request, config.gateway_url, upstream_path) if method == "GET" else json_error(405, "Use GET.")
        if path in STUDENT_GW_POST:
            return await proxy(request, config.gateway_url, upstream_path) if method == "POST" else json_error(405, "Use POST.")
        status, reason, who = await professor_identity(request, config)
        if status != 200 or who is None:
            refused = 401 if status == 401 else 403
            # the exam report opens as a page of its own: a professor whose sign-in ended gets a small page with a
            # way back, not raw JSON. Nothing else changes: the same status, no script, no outside resource.
            if method == "GET" and path.startswith("/gw/interview/report") and "text/html" in request.headers.get("Accept", ""):
                return web.Response(status=refused, text=SIGN_IN_AGAIN_PAGE, content_type="text/html", charset="utf-8")
            # the sign-in itself is fine but the account list cannot be read right now: no signin flag, so the page
            # stays as it is (an unsaved edit is kept) and shows this sentence; signing in again would fail too
            if reason == "unavailable":
                return json_error(403, prof_accounts.UNAVAILABLE)
            # signin true tells the page (apiErrors.js) to show the sign-in form again instead of this sentence
            if refused == 401:
                return json_error(401, "Sign in as Professor first: open the chooser page and pick Professor.", signin=True)
            return json_error(403, "professor sign-in is not valid for this launch", signin=True)
        if method == "HEAD":
            return json_error(405, "method not allowed")
        return await proxy(request, config.gateway_url, upstream_path, professor=who.header)
    return await static(request, path)


@web.middleware
async def access_log(request: web.Request, handler: Any) -> web.StreamResponse:
    started = time.perf_counter()
    status = 500
    try:
        response = await handler(request)
        status = response.status
        return response
    except web.HTTPException as exc:
        status = exc.status
        raise
    finally:
        LOG.info("%s %s %d %dms", request.method, template(request.path), status, (time.perf_counter() - started) * 1000)


async def security_headers(request: web.Request, response: web.StreamResponse) -> None:
    for name in [h for h in response.headers if h.lower().startswith("access-control-")]:
        del response.headers[name]
    if request.path.startswith(("/gw", "/__sf")) or request.path in (LOGIN_PATH, LOGOUT_PATH, SIGNUP_PATH):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = ("no-referrer" if request.path in ("/prof", TICKET_PATH, LOGIN_PATH, LOGOUT_PATH, SIGNUP_PATH)
                                           else "same-origin")


async def client_session(app: web.Application):
    app[SESSION] = aiohttp.ClientSession(skip_auto_headers=("Accept-Encoding", "User-Agent"), trust_env=False,
                                         timeout=aiohttp.ClientTimeout(total=UPSTREAM_TIMEOUT_S))
    yield
    await app[SESSION].close()


def create_app(config: EdgeConfig) -> web.Application:
    app = web.Application(client_max_size=MAX_BODY, middlewares=[access_log])
    app[CONFIG] = config
    app.cleanup_ctx.append(client_session)
    app.on_response_prepare.append(security_headers)
    app.router.add_route("*", "/{tail:.*}", dispatch)
    return app


# ------------------------------------------------------------------------------------ command line
def tls_context(tls_dir: Path) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(tls_dir / "leaf.crt"), str(tls_dir / "leaf.key"))
    return context


async def serve(app: web.Application, context: ssl.SSLContext | None, host: str, port: int, kiosk_port: int) -> None:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    if kiosk_port:
        await web.TCPSite(runner, "127.0.0.1", kiosk_port).start()
        LOG.info("edge listening on http://127.0.0.1:%d", kiosk_port)
    if context is not None and os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP")) != "1":
        try:
            await web.TCPSite(runner, host, port, ssl_context=context).start()
            LOG.info("edge listening on https://%s:%d", host, port)
        except OSError:
            if not kiosk_port:
                raise
            LOG.exception("LAN HTTPS unavailable; on-box access remains available")
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except (NotImplementedError, AttributeError, RuntimeError):
            pass  # Windows: Ctrl+C ends asyncio.run instead
    try:
        await stop.wait()
    finally:
        await runner.cleanup()


def arg_parser() -> argparse.ArgumentParser:
    """The edge's options. The port defaults are read when this is called, from the environment of that moment."""
    parser = argparse.ArgumentParser(description="SprintForge edge: HTTPS page and allowlisted proxy.")
    parser.add_argument("--dist", help="built page folder (default $SF_HOME/app/current/dist)")
    parser.add_argument("--tls-dir", help="folder with leaf.crt and leaf.key (default SF_TLS_DIR, else $SF_HOME/tls)")
    parser.add_argument("--host", default="0.0.0.0")
    ports = station_ports.ports()
    parser.add_argument("--port", type=int, default=ports["SF_EDGE_PORT"],
                        help="LAN HTTPS port (default SF_EDGE_PORT, else 8600 on the box and 8443 elsewhere)")
    parser.add_argument("--kiosk-port", type=int, default=ports["SF_KIOSK_PORT"],
                        help="loopback-only plain HTTP port for the kiosk (the student station); 0 turns it off "
                             "(default SF_KIOSK_PORT, else 8699 on the box and 8444 elsewhere)")
    return parser


def main(argv: list[str] | None = None) -> int:
    from network_policy import install_airgap_guard
    install_airgap_guard()
    args = arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stderr)
    config = config_from_env(args.dist, args.kiosk_port)
    if not (config.dist / "index.html").is_file():
        LOG.error("no index.html in %s; build dist first or pass --dist", config.dist)
        return 2
    tls_dir = Path(args.tls_dir) if args.tls_dir else tls_ca.tls_dir_from_env()
    context = None
    if os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP")) != "1":
        try:
            context = tls_context(tls_dir)
        except (OSError, ValueError, TypeError, ssl.SSLError):
            LOG.warning("LAN TLS unavailable; use the on-box window and run sprintforge fix")
    if context is None and not args.kiosk_port:
        return 2
    if config.token_file is None:
        LOG.warning("no SF_PROF_TOKEN_FILE or XDG_RUNTIME_DIR: no professor sign-in, professor routes stay closed")
    if config.require_internal and not config.internal_secret():
        LOG.warning("no internal secret at %s yet: proxied routes answer 503 until sprintforge start writes it",
                    config.secret_file or "SF_INTERNAL_SECRET_FILE")
    LOG.info("tester feedback is %s", f"on, saved under {config.feedback_dir}" if config.feedback else "off")
    try:
        asyncio.run(serve(create_app(config), context, args.host, args.port, args.kiosk_port))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
