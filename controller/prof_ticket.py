"""One-time professor sign-in tickets for the Room 2011 box (launcher card, 2026-11-09). Stdlib only.

Why: the professor token (SF_PROF_TOKEN_FILE) is per launch, not one-time. sprintforge start writes a new one
whenever it finds SprintForge stopped (and sprintforge prof-revoke writes one at any time); until then the same
token signs a browser in again and again. So no launcher may handle the token: GET /prof?token= is accepted only
on the box's own kiosk listener (127.0.0.1), never over the network. A ticket is the way a launcher on a laptop
(docs/launcher.md) signs a browser in:

    mint     sprintforge prof-ticket (run on the box, for example over ssh from Pat's laptop) writes a new ticket
             and prints it on stdout, nothing else (--pin first prints the HTTPS leaf certificate's SHA-256, so the
             launcher can check it talks to this box). The ticket is 32 random bytes (43 URL-safe characters).
    redeem   the edge's POST /prof/ticket (form field "ticket") burns it and sets the professor cookie.

Rules:
- Single use. Redeem claims the ticket by moving it to a unique name, then deletes it. On Windows, an
  exclusive temporary file guards the move. A second use, or a replay, is refused.
- Short life: TICKET_TTL_S (60 s) after minting. Expired tickets are refused and removed.
- Bound to this launch: the file holds a fingerprint of the current professor token. After sprintforge start
  (from stopped) or prof-revoke writes a new token, a ticket minted before it is refused, and clear() has
  already removed every waiting ticket.
- At most MAX_OUTSTANDING tickets wait at once; minting another removes the oldest.
- The ticket itself is never stored. Its file is named by SHA-256(ticket) and holds only the expiry and the
  token fingerprint, in a 0700 folder next to the token file ($XDG_RUNTIME_DIR/sprintforge/prof-tickets).
- Nothing here logs or prints a ticket or the token.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
from pathlib import Path

TICKET_TTL_S = 60
MAX_OUTSTANDING = 8
TICKET_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
DIR_NAME = "prof-tickets"
_CLAIM_SUFFIX = ".claim"


class NotStarted(RuntimeError):
    """There is no professor token yet: sprintforge start has not run in this login."""


def ticket_dir(token_file: Path) -> Path:
    return Path(token_file).parent / DIR_NAME


def _token(token_file: Path) -> str:
    try:
        return Path(token_file).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _fingerprint(token: str) -> str:
    return hashlib.sha256(b"sprintforge-prof-ticket-v1\x00" + token.encode("utf-8")).hexdigest()


def _name(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("ascii")).hexdigest()


def _read(path: Path) -> tuple[float, str] | None:
    try:
        expiry, fingerprint = path.read_text(encoding="ascii").split("\n")[:2]
        return float(expiry), fingerprint.strip()
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _prune(folder: Path, now: float) -> None:
    """Remove expired tickets, then the oldest beyond MAX_OUTSTANDING - 1 (room for the one being minted)."""
    alive: list[tuple[float, Path]] = []
    for path in folder.iterdir():
        if not re.fullmatch(r"[0-9a-f]{64}", path.name):
            if ".taken-" in path.name or path.name.endswith(".tmp"):
                path.unlink(missing_ok=True)       # left by an interrupted redeem or mint
            continue
        data = _read(path)
        if data is None or data[0] <= now:
            path.unlink(missing_ok=True)
        else:
            alive.append((data[0], path))
    alive.sort()
    for _, path in alive[:max(0, len(alive) - (MAX_OUTSTANDING - 1))]:
        path.unlink(missing_ok=True)


def clear(token_file: Path) -> int:
    """Remove every waiting ticket (sprintforge start from stopped, and prof-revoke, call it with the new token).
    Returns how many files were removed. The folder itself stays."""
    folder = ticket_dir(token_file)
    removed = 0
    try:
        entries = list(folder.iterdir())
    except OSError:
        return 0
    for path in entries:
        if path.suffix != _CLAIM_SUFFIX and (path.is_file() or path.is_symlink()):
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def mint(token_file: Path, now: float | None = None, ttl: float = TICKET_TTL_S) -> str:
    """A new ticket for this launch. Raises NotStarted when there is no professor token."""
    token = _token(token_file)
    if not token:
        raise NotStarted("SprintForge is not started in this login: run ~/project/start.sh first")
    now = time.time() if now is None else now
    folder = ticket_dir(token_file)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    _prune(folder, now)
    ticket = secrets.token_urlsafe(32)
    path = folder / _name(ticket)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, f"{now + ttl:.3f}\n{_fingerprint(token)}\n".encode("ascii"))
    finally:
        os.close(fd)
    os.replace(tmp, path)
    return ticket


def _take(path: Path, taken: Path) -> None:
    if os.name != "nt":
        os.rename(path, taken)
        return
    # Windows contenders can open the same source before any of their renames completes.
    # Serialize the move across processes with a claim that Windows removes on close, even after a crash.
    path.stat()  # Avoid creating a claim for a missing ticket.
    claim = os.open(path.with_suffix(_CLAIM_SUFFIX), os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_TEMPORARY, 0o600)
    try:
        os.rename(path, taken)
    finally:
        os.close(claim)


def redeem(token_file: Path, ticket: str, now: float | None = None) -> bool:
    """True once for a valid, unexpired ticket of this launch. The ticket is burned whatever the answer."""
    if not isinstance(ticket, str) or not TICKET_RE.match(ticket):
        return False
    folder = ticket_dir(token_file)
    path = folder / _name(ticket)
    taken = folder / f"{path.name}.taken-{secrets.token_hex(8)}"
    try:
        _take(path, taken)
    except OSError:
        return False
    try:
        data = _read(taken)
    finally:
        taken.unlink(missing_ok=True)
    if data is None:
        return False
    now = time.time() if now is None else now
    token = _token(token_file)
    return bool(token) and data[0] > now and secrets.compare_digest(data[1], _fingerprint(token))
