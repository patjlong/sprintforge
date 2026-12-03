"""Professor accounts: username and password sign-in for the class server (2026-11-10). Stdlib only.

docs/professor-accounts.md is the operator guide. In short:

    store      the ProfessorAccount_T table (db/migrations/004_professor_accounts.sql) in sprintforge.db, the
               same file db.py keeps under SF_DATA_DIR (runtime/ when it is unset). ensure() applies the
               migrations the way the gateway does (db.migrate) and then seeds the test account.
    password   hashlib.scrypt, n=2**14, r=8, p=1, a 16-byte random salt, a 32-byte key. The stored text is
               "scrypt$n$r$p$salt$key" (base64), so stronger parameters can come later without a migration.
               Verification is constant time (hmac.compare_digest), and an unknown or disabled username still
               costs one full scrypt run and the same read and write transaction as a wrong password (an
               unknown name updates one ProfessorAccountMeta_T row), so the answer time does not say whether a
               username exists.
    versions   PasswordVersion goes up on every password change and every disable. The edge puts it in the
               professor cookie and compares it on each request, so those sign-ins end at once.
    throttle   after LOCK_AFTER failures in a row an account is locked for lockout_seconds() (30 s, then 60 s,
               120 s, ... at most 15 minutes). A success clears it. The edge also keeps the same throttle in
               memory per username (known or not) and per client address (Throttle below). A failure for an
               account that is turned off counts in the table and per address, not in the edge's per username
               memory: the table's lockout answers the same way, and enable() clears it, so a test account
               that was tried while it was off can sign in as soon as it is turned on.
    test       when the table is empty and no test account was ever created, ensure() creates the public test
               account Duke / Dog ("Professor Duke (test account)", IsTest 1). It is seeded once only: a
               disabled or changed Duke is never created again. It also owns every record saved before
               accounts existed (legacy_owner_id).
               It is created ENABLED by default: the owner's decision of 2026-11-11 keeps
               Duke on for this prototype. Its password is public and the lab network is shared, so turn it
               off before real student data: sprintforge prof-disable Duke (prof-enable Duke turns it back on).
               SF_SEED_TEST_ACCOUNT=0 in the environment creates it disabled instead, and turns an enabled
               Duke that still has the public password off once (meta key test_account_off_20261111); after
               that the operator's choice stands.

Nothing here logs or prints a password or a hash. Every failure to open or read the database raises
Unavailable, and the callers refuse the sign-in (fail closed).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import db

ROOT = Path(__file__).resolve().parents[1]

SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024
PASSWORD_MIN = 8               # for passwords set with sprintforge prof-add and prof-passwd (the test account is exempt)
PASSWORD_MAX = 256             # characters; longer input is refused before any hashing
USERNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
DISPLAY_MAX = 80

LOCK_AFTER = 5                 # failures in a row before a lockout
LOCK_BASE_S = 30.0
LOCK_MAX_S = 900.0
FAILURE_WINDOW_S = 900.0       # failures older than this (with no lockout running) are forgotten
LOCKOUT_FORGET_S = 86400.0     # a day without failures forgets earlier lockouts

TEST_USERNAME = "Duke"
TEST_PASSWORD = "Dog"          # a public test credential, documented in docs/professor-accounts.md
TEST_DISPLAY = "Professor Duke (test account)"
META_SEEDED = "test_account_seeded"
META_LEGACY = "legacy_owner"
META_UNKNOWN = "last_unknown_sign_in"   # written on a sign-in with an unknown username (timing parity only)
META_TEST_OFF = "test_account_off_20261111"   # the public test sign-in was turned off once in this database
SEED_ENABLED_ENV = "SF_SEED_TEST_ACCOUNT"     # default on; "0": create the test account disabled, turn a public one off once
ACCOUNT_TABLES = db.ACCOUNT_TABLES      # db.seed ignores these (not sample data)

UNAVAILABLE = ("Professor sign-in is unavailable: the account database could not be opened. "
               "Ask the team to run sprintforge doctor.")


class Unavailable(RuntimeError):
    """The account database could not be opened, migrated or read. Sign-in is refused."""


@dataclass(frozen=True)
class Account:
    id: int
    username: str
    display_name: str
    password_version: int
    is_test: bool
    created_at: str
    disabled_at: str | None
    instructor_id: int | None

    @property
    def enabled(self) -> bool:
        return self.disabled_at is None

    def public(self) -> dict:
        """What the page may see: never the hash, the counters or the lockout."""
        return {"username": self.username, "display_name": self.display_name, "is_test": self.is_test}


@dataclass(frozen=True)
class AuthResult:
    status: str                       # "ok", "failed" or "locked"
    account: Account | None = None    # set only when status is "ok"
    retry_after: float = 0.0          # seconds, when status is "locked"
    disabled: bool = False            # a "failed" sign-in for an account that is turned off. For the edge's
                                      # throttle only: it is never sent to the page.


# ------------------------------------------------------------------------------------ the database
def default_path() -> Path:
    """sprintforge.db where db.py keeps it, read from the environment now (SF_DATA_DIR, else runtime/)."""
    raw = os.environ.get("SF_DATA_DIR", "").strip()
    return (Path(raw).expanduser().resolve() if raw else ROOT / "runtime") / "sprintforge.db"


_ensured: set[str] = set()
_ensure_lock = threading.Lock()


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure(path: Path | str | None = None) -> Path:
    """Apply the migrations (once per process and file) and seed the test account. Raises Unavailable."""
    path = Path(path) if path is not None else default_path()
    key = str(path)
    if key in _ensured:
        return path
    with _ensure_lock:
        if key in _ensured:
            return path
        last: Exception | None = None
        for _ in range(2):            # a gateway migrating the same new file at the same moment: try once more
            try:
                db.migrate(path)
                _seed_test_account(path)
                _turn_public_test_account_off_once(path)
                _ensured.add(key)
                return path
            except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
                last = exc
                time.sleep(0.2)
        raise Unavailable(UNAVAILABLE) from last


def forget_ensured() -> None:
    """Tests: make the next ensure() check the file again."""
    with _ensure_lock:
        _ensured.clear()


def _connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = ensure(path)
    try:
        return db.connect(path)
    except (sqlite3.Error, OSError) as exc:
        raise Unavailable(UNAVAILABLE) from exc


def _run(path: Path | str | None, work: Callable[[sqlite3.Connection], object], write: bool = False):
    """work(conn) in one transaction (BEGIN IMMEDIATE when it writes). sqlite3 errors become Unavailable."""
    try:
        with closing(_connect(path)) as conn:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                result = work(conn)
                conn.execute("COMMIT")
                return result
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass                                     # SQLite already rolled it back
                raise
    except sqlite3.Error as exc:
        raise Unavailable(UNAVAILABLE) from exc


def _row_account(row: sqlite3.Row | None) -> Account | None:
    if row is None:
        return None
    return Account(id=int(row["AccountID"]), username=row["Username"], display_name=row["DisplayName"],
                   password_version=int(row["PasswordVersion"]), is_test=bool(row["IsTest"]),
                   created_at=row["CreatedAt"], disabled_at=row["DisabledAt"],
                   instructor_id=None if row["InstructorID"] is None else int(row["InstructorID"]))


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT MetaValue FROM ProfessorAccountMeta_T WHERE MetaKey = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO ProfessorAccountMeta_T (MetaKey, MetaValue) VALUES (?, ?) "
                 "ON CONFLICT (MetaKey) DO UPDATE SET MetaValue = excluded.MetaValue", (key, value))


def _seed_enabled() -> bool:
    """True unless the operator set SF_SEED_TEST_ACCOUNT=0. The owner's decision of 2026-11-11: the Duke test
    account stays ON for this prototype and the rest of the project, so on is the default and only an explicit
    0 creates it disabled and turns an existing public Duke off once."""
    return os.environ.get(SEED_ENABLED_ENV, "1") != "0"


def _seed_test_account(path: Path) -> None:
    """Duke / Dog, only when the table is empty and no test account was ever seeded in this file. The row is
    created enabled unless SF_SEED_TEST_ACCOUNT is 0 (then DisabledAt is set); it owns the legacy records either way."""
    with closing(db.connect(path)) as conn:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            empty = conn.execute("SELECT COUNT(*) FROM ProfessorAccount_T").fetchone()[0] == 0
            if empty and _meta(conn, META_SEEDED) is None:
                created = _utc()
                cursor = conn.execute(
                    "INSERT INTO ProfessorAccount_T (Username, DisplayName, PasswordHash, IsTest, CreatedAt, DisabledAt) "
                    "VALUES (?, ?, ?, 1, ?, ?)", (TEST_USERNAME, TEST_DISPLAY, hash_password(TEST_PASSWORD), created,
                                                  None if _seed_enabled() else created))
                _set_meta(conn, META_SEEDED, _utc())
                if _meta(conn, META_LEGACY) is None:
                    _set_meta(conn, META_LEGACY, str(cursor.lastrowid))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def _turn_public_test_account_off_once(path: Path) -> None:
    """Once per database: disable every enabled test account that still opens with the published password.

    A database made by an earlier release has Duke enabled with a password anyone on the lab network can read.
    This runs the same UPDATE as disable() (PasswordVersion goes up, so its cookies end at once) and then writes
    META_TEST_OFF, so it never runs again: after the operator enables Duke it stays enabled across restarts and
    later installs. A test account whose password was changed is left alone. Runs only when SF_SEED_TEST_ACCOUNT
    is 0 (the default leaves Duke on)."""
    if _seed_enabled():
        return
    with closing(db.connect(path)) as conn:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            if _meta(conn, META_TEST_OFF) is None:
                rows = conn.execute("SELECT AccountID, PasswordHash FROM ProfessorAccount_T "
                                    "WHERE IsTest = 1 AND DisabledAt IS NULL").fetchall()
                for row in rows:
                    if check_password(TEST_PASSWORD, row["PasswordHash"]):
                        conn.execute("UPDATE ProfessorAccount_T SET DisabledAt = COALESCE(DisabledAt, ?), "
                                     "PasswordVersion = PasswordVersion + 1 WHERE AccountID = ?",
                                     (_utc(), row["AccountID"]))
                _set_meta(conn, META_TEST_OFF, _utc())
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


# ------------------------------------------------------------------------------------ passwords
def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str, salt: bytes | None = None, n: int = SCRYPT_N, r: int = SCRYPT_R,
                  p: int = SCRYPT_P) -> str:
    salt = secrets.token_bytes(SALT_BYTES) if salt is None else salt
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=SCRYPT_DKLEN, maxmem=SCRYPT_MAXMEM)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(key)}"


def check_password(password: str, stored: str) -> bool:
    """Constant-time check of password against a stored scrypt text. Any malformed text is a plain False."""
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            return False
        n_i, r_i, p_i = int(n), int(r), int(p)
        if n_i < 2 or n_i & (n_i - 1) or n_i > 2 ** 20 or not 1 <= r_i <= 32 or not 1 <= p_i <= 16:
            return False
        want = base64.b64decode(key, validate=True)
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt, validate=True), n=n_i, r=r_i,
                             p=p_i, dklen=len(want), maxmem=SCRYPT_MAXMEM)
    except (ValueError, TypeError, MemoryError, UnicodeEncodeError):
        return False
    return hmac.compare_digest(got, want)


_dummy: list[str] = []


def _dummy_hash() -> str:
    """A hash of a random password with the current parameters: the scrypt work for an unknown username."""
    if not _dummy:
        _dummy.append(hash_password(secrets.token_urlsafe(16)))
    return _dummy[0]


def validate_username(username: object) -> str:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username.strip()):
        raise ValueError("A username is 1 to 32 letters, digits, dots, dashes or underscores, starting with a letter "
                         "or digit.")
    return username.strip()


def validate_password(password: object, minimum: int = PASSWORD_MIN) -> str:
    if not isinstance(password, str) or not minimum <= len(password) <= PASSWORD_MAX:
        raise ValueError(f"A password is {minimum} to {PASSWORD_MAX} characters.")
    if any(ord(c) < 32 for c in password):
        raise ValueError("A password cannot hold control characters or line breaks.")
    return password


def validate_display(name: object, fallback: str) -> str:
    text = str(name if name not in (None, "") else fallback).strip()
    if not text or len(text) > DISPLAY_MAX or any(ord(c) < 32 for c in text):
        raise ValueError(f"A display name is 1 to {DISPLAY_MAX} characters on one line.")
    return text


# ------------------------------------------------------------------------------------ throttle
def lockout_seconds(lockouts: int) -> float:
    """30 s for the first lockout, then twice as long each time, at most 15 minutes."""
    return min(LOCK_BASE_S * (2 ** max(0, min(lockouts, 10))), LOCK_MAX_S)


class Throttle:
    """The same failure rule as the accounts table, in memory: per username (known or not) and per address.

    check(key) is the seconds until the key may try again (0 when it may). fail(key) records a failure and
    returns the lockout it started (0 when none). clear(key) forgets the key. At most max_keys keys are kept;
    the least recently used ones that are not locked are dropped first."""

    def __init__(self, lock_after: int = LOCK_AFTER, max_keys: int = 4096, clock: Callable[[], float] = time.monotonic):
        self.lock_after, self.max_keys, self.clock = lock_after, max_keys, clock
        self._state: dict[str, list[float]] = {}     # key -> [failures, locked_until, lockouts, last_failure]
        self._lock = threading.Lock()

    def _fresh(self, key: str, now: float) -> list[float]:
        state = self._state.get(key)
        if state is None:
            return [0, 0.0, 0, 0.0]
        if state[1] <= now and now - state[3] > FAILURE_WINDOW_S:
            state[0] = 0
        if now - state[3] > LOCKOUT_FORGET_S:
            state[2] = 0
        return state

    def check(self, key: str) -> float:
        with self._lock:
            now = self.clock()
            state = self._fresh(key, now)
            return max(0.0, state[1] - now)

    def fail(self, key: str) -> float:
        with self._lock:
            now = self.clock()
            state = self._fresh(key, now)
            state[0] += 1
            state[3] = now
            started = 0.0
            if state[0] >= self.lock_after:
                started = lockout_seconds(int(state[2]))
                state[1] = now + started
                state[2] += 1
                state[0] = 0
            self._state.pop(key, None)
            self._state[key] = state                 # most recent last
            if len(self._state) > self.max_keys:
                for old in [k for k, s in self._state.items() if s[1] <= now][: len(self._state) - self.max_keys]:
                    del self._state[old]
            return started

    def clear(self, key: str) -> None:
        with self._lock:
            self._state.pop(key, None)


# ------------------------------------------------------------------------------------ accounts
_COLUMNS = ("AccountID, Username, DisplayName, PasswordVersion, IsTest, CreatedAt, DisabledAt, InstructorID")


def find(username: str, path: Path | str | None = None) -> Account | None:
    try:
        name = validate_username(username)
    except ValueError:
        return None
    return _run(path, lambda conn: _row_account(conn.execute(
        f"SELECT {_COLUMNS} FROM ProfessorAccount_T WHERE Username = ? COLLATE NOCASE", (name,)).fetchone()))


def get(account_id: int, path: Path | str | None = None) -> Account | None:
    return _run(path, lambda conn: _row_account(conn.execute(
        f"SELECT {_COLUMNS} FROM ProfessorAccount_T WHERE AccountID = ?", (int(account_id),)).fetchone()))


def list_accounts(path: Path | str | None = None) -> list[Account]:
    return _run(path, lambda conn: [_row_account(row) for row in conn.execute(
        f"SELECT {_COLUMNS} FROM ProfessorAccount_T ORDER BY Username COLLATE NOCASE")])


def has_public_password(account_id: int, path: Path | str | None = None) -> bool:
    """True while the account still opens with the published test password (Dog). One scrypt run; for prof-list."""
    row = _run(path, lambda conn: conn.execute("SELECT PasswordHash FROM ProfessorAccount_T WHERE AccountID = ?",
                                               (int(account_id),)).fetchone())
    return row is not None and check_password(TEST_PASSWORD, row["PasswordHash"])


def enabled_test_accounts(path: Path | str | None = None) -> list[Account]:
    return [a for a in list_accounts(path) if a.is_test and a.enabled]


def disabled_test_accounts(path: Path | str | None = None) -> list[Account]:
    return [a for a in list_accounts(path) if a.is_test and not a.enabled]


def legacy_owner_id(path: Path | str | None = None) -> int | None:
    """The account that owns records saved before accounts existed (the seeded Duke account), or None."""
    def work(conn: sqlite3.Connection) -> int | None:
        value = _meta(conn, META_LEGACY)
        try:
            return int(value) if value is not None else None
        except ValueError:
            return None
    return _run(path, work)


class NameTaken(ValueError):
    """add(): the username already belongs to an account (in any case)."""


class AccountsFull(ValueError):
    """add(max_accounts=N): the table already holds N accounts, so no new one is made."""


META_WEB = "web_signup:"       # ProfessorAccountMeta_T key "web_signup:<AccountID>" -> when: made on the sign-up page


def _web_ids(conn: sqlite3.Connection) -> set[int]:
    rows = conn.execute("SELECT MetaKey FROM ProfessorAccountMeta_T WHERE MetaKey LIKE ?", (META_WEB + "%",)).fetchall()
    return {int(key[len(META_WEB):]) for (key,) in rows if key.startswith(META_WEB) and key[len(META_WEB):].isdigit()}


def web_created_ids(path: Path | str | None = None) -> set[int]:
    """The ids of the accounts made on the page's Create account form (edge POST /prof/signup). For prof-list."""
    return _run(path, _web_ids)


def add(username: str, password: str, display_name: str | None = None, path: Path | str | None = None,
        is_test: bool = False, instructor_id: int | None = None, web: bool = False,
        max_accounts: int | None = None) -> Account:
    """A new account. The same username and password rules for the operator's prof-add and for the page's Create
    account form (web=True, 2026-11-11), which also:
      * is never a test account and never linked to an instructor record;
      * is refused with AccountsFull when the table already holds max_accounts accounts (checked before the name,
        so a full server says nothing about which names exist);
      * gets an id above every id in the table, above the legacy owner (the account that owns the records saved
        before accounts existed) and above every earlier web account, so it can never take over the unowned or
        shared records, also when someone removed rows from the table by hand;
      * is remembered as made on the web (META_WEB), so prof-list can say so.
    Raises NameTaken (a ValueError, so prof-add reports it as before) when the name is in use."""
    name = validate_username(username)
    validate_password(password)
    display = validate_display(display_name, name)
    hashed = hash_password(password)

    def work(conn: sqlite3.Connection) -> Account:
        if max_accounts is not None and conn.execute("SELECT COUNT(*) FROM ProfessorAccount_T").fetchone()[0] >= max_accounts:
            raise AccountsFull(f"This server already has {max_accounts} professor accounts, the most it allows.")
        if conn.execute("SELECT 1 FROM ProfessorAccount_T WHERE Username = ? COLLATE NOCASE", (name,)).fetchone():
            raise NameTaken(f"An account named {name} already exists (usernames ignore case).")
        if web:
            legacy = _meta(conn, META_LEGACY) or ""
            floor = max([int(legacy) if legacy.isdigit() else 0, *_web_ids(conn),
                         conn.execute("SELECT COALESCE(MAX(AccountID), 0) FROM ProfessorAccount_T").fetchone()[0]])
            cursor = conn.execute(
                "INSERT INTO ProfessorAccount_T (AccountID, Username, DisplayName, PasswordHash, IsTest, CreatedAt) "
                "VALUES (?, ?, ?, ?, 0, ?)", (floor + 1, name, display, hashed, _utc()))
            _set_meta(conn, META_WEB + str(cursor.lastrowid), _utc())
        else:
            cursor = conn.execute(
                "INSERT INTO ProfessorAccount_T (Username, DisplayName, PasswordHash, IsTest, CreatedAt, InstructorID) "
                "VALUES (?, ?, ?, ?, ?, ?)", (name, display, hashed, int(bool(is_test)), _utc(), instructor_id))
        return _row_account(conn.execute(f"SELECT {_COLUMNS} FROM ProfessorAccount_T WHERE AccountID = ?",
                                         (cursor.lastrowid,)).fetchone())
    return _run(path, work, write=True)


def _change(username: str, path: Path | str | None, sql: str, params: tuple) -> Account:
    name = validate_username(username)

    def work(conn: sqlite3.Connection) -> Account:
        row = conn.execute("SELECT AccountID FROM ProfessorAccount_T WHERE Username = ? COLLATE NOCASE", (name,)).fetchone()
        if row is None:
            raise LookupError(f"No account named {name}.")
        conn.execute(sql, (*params, row[0]))
        return _row_account(conn.execute(f"SELECT {_COLUMNS} FROM ProfessorAccount_T WHERE AccountID = ?",
                                         (row[0],)).fetchone())
    return _run(path, work, write=True)


def set_password(username: str, password: str, path: Path | str | None = None) -> Account:
    """A new password; PasswordVersion goes up, so every sign-in made with the old one ends. Clears any lockout."""
    validate_password(password)
    return _change(username, path, "UPDATE ProfessorAccount_T SET PasswordHash = ?, PasswordVersion = PasswordVersion + 1, "
                   "FailedAttempts = 0, LockedUntil = NULL, LockoutCount = 0, LastFailedAt = NULL WHERE AccountID = ?",
                   (hash_password(password),))


def disable(username: str, path: Path | str | None = None) -> Account:
    """No more sign-ins; PasswordVersion goes up, so the ones already made end too. The records it owns stay."""
    return _change(username, path, "UPDATE ProfessorAccount_T SET DisabledAt = COALESCE(DisabledAt, ?), "
                   "PasswordVersion = PasswordVersion + 1 WHERE AccountID = ?", (_utc(),))


def enable(username: str, path: Path | str | None = None) -> Account:
    return _change(username, path, "UPDATE ProfessorAccount_T SET DisabledAt = NULL, FailedAttempts = 0, "
                   "LockedUntil = NULL, LockoutCount = 0, LastFailedAt = NULL WHERE AccountID = ?", ())


def authenticate(username: object, password: object, path: Path | str | None = None,
                 now: float | None = None) -> AuthResult:
    """Check a sign-in. "locked" while the account's lockout runs (no password check then); "failed" for a wrong
    password, an unknown, disabled or malformed username, all after the same scrypt work; "ok" with the account.
    Raises Unavailable when the database cannot be used."""
    now = time.time() if now is None else now
    try:
        name = validate_username(username)
        if not isinstance(password, str) or len(password) > PASSWORD_MAX:
            raise ValueError
    except ValueError:
        check_password(str(password)[:PASSWORD_MAX] if isinstance(password, str) else "", _dummy_hash())
        return AuthResult("failed")

    def read(conn: sqlite3.Connection) -> sqlite3.Row | None:
        return conn.execute(f"SELECT {_COLUMNS}, PasswordHash, FailedAttempts, LockedUntil, LockoutCount, LastFailedAt "
                            "FROM ProfessorAccount_T WHERE Username = ? COLLATE NOCASE", (name,)).fetchone()
    row = _run(path, read)
    if row is not None and row["LockedUntil"] is not None and float(row["LockedUntil"]) > now:
        return AuthResult("locked", retry_after=float(row["LockedUntil"]) - now)
    good = check_password(password, row["PasswordHash"] if row is not None else _dummy_hash())
    if row is None:
        # the same database work as a wrong password for a real account (a read and one changed row in a write
        # transaction, so the same commit), so the answer time does not say whether the username exists
        def record_unknown(conn: sqlite3.Connection) -> AuthResult:
            conn.execute("SELECT PasswordHash, FailedAttempts, LockedUntil, LockoutCount, LastFailedAt "
                         "FROM ProfessorAccount_T WHERE AccountID = ?", (0,)).fetchone()
            _set_meta(conn, META_UNKNOWN, repr(now))
            return AuthResult("failed")
        return _run(path, record_unknown, write=True)
    ok = good and row["DisabledAt"] is None
    off = row["DisabledAt"] is not None

    def record(conn: sqlite3.Connection) -> AuthResult:
        current = conn.execute("SELECT PasswordHash, FailedAttempts, LockedUntil, LockoutCount, LastFailedAt "
                               "FROM ProfessorAccount_T WHERE AccountID = ?", (row["AccountID"],)).fetchone()
        if current is None:
            return AuthResult("failed")
        if ok and current["PasswordHash"] == row["PasswordHash"]:
            conn.execute("UPDATE ProfessorAccount_T SET FailedAttempts = 0, LockedUntil = NULL, LockoutCount = 0, "
                         "LastFailedAt = NULL WHERE AccountID = ?", (row["AccountID"],))
            return AuthResult("ok", account=_row_account(conn.execute(
                f"SELECT {_COLUMNS} FROM ProfessorAccount_T WHERE AccountID = ?", (row["AccountID"],)).fetchone()))
        failures, lockouts = int(current["FailedAttempts"]), int(current["LockoutCount"])
        last = float(current["LastFailedAt"] or 0.0)
        locked = current["LockedUntil"] is not None and float(current["LockedUntil"]) > now
        if not locked and now - last > FAILURE_WINDOW_S:
            failures = 0
        if now - last > LOCKOUT_FORGET_S:
            lockouts = 0
        failures += 1
        until = current["LockedUntil"]
        if failures >= LOCK_AFTER:
            until, lockouts, failures = now + lockout_seconds(lockouts), lockouts + 1, 0
        conn.execute("UPDATE ProfessorAccount_T SET FailedAttempts = ?, LockedUntil = ?, LockoutCount = ?, "
                     "LastFailedAt = ? WHERE AccountID = ?", (failures, until, lockouts, now, row["AccountID"]))
        return AuthResult("failed", disabled=off)
    return _run(path, record, write=True)
