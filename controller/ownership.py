"""Who may see which professor records in the gateway (professor accounts, 2026-11-10). Stdlib only.

The edge (controller/edge.py) sends X-SF-Professor on every request it forwards: "account:<id>" for a browser
signed in with a professor account, "operator" for the team's ticket or kiosk sign-in, "none" on student routes.
It strips any value a client sent. The gateway trusts the header only on box-like profiles, where every request
already passed the internal secret check (gateway.InternalSecret), so only the edge and the team's own tools can
send it. A request with the secret and no header at all comes from such a tool and counts as operator.
On the laptop profile (a single-user development copy) every request is the operator, as before.

Owners are account ids stored on the records ("owner"): courses (and so their exams, materials and class lists),
question banks and exam sessions. A record without an owner (the sample data and everything saved before
accounts existed) belongs to the legacy owner, the seeded Duke test account (prof_accounts.legacy_owner_id).
The operator sees and changes everything; records the operator creates get no owner.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

HEADER = "X-SF-Professor"
ACCOUNT_VALUE = re.compile(r"account:([1-9][0-9]{0,9})")
LEGACY_CACHE_S = 5.0
NOT_FOUND = "not found"          # what a record of another professor looks like: it is never confirmed to exist


class NotYours(FileNotFoundError):
    """A record of another professor account. The gateway answers 404, exactly like a missing record."""


@dataclass(frozen=True)
class Principal:
    operator: bool
    account_id: int | None = None
    legacy: bool = False         # this account also owns the records without an owner (the Duke test account)

    def owns(self, owner: Any) -> bool:
        if self.operator:
            return True
        if self.account_id is None:
            return False
        if owner in (None, ""):
            return self.legacy
        try:
            return int(owner) == self.account_id
        except (TypeError, ValueError):
            return False

    @property
    def new_owner(self) -> int | None:
        """The owner to record on something this principal creates: its account, or none for the operator."""
        return None if self.operator else self.account_id


OPERATOR = Principal(operator=True)
NOBODY = Principal(operator=False)


class LegacyOwner:
    """prof_accounts.legacy_owner_id(), read at most every LEGACY_CACHE_S. None (nobody) when it cannot be read."""

    def __init__(self, path: Callable[[], Path | None]) -> None:
        self._path = path
        self._cached: tuple[float, int | None] = (0.0, None)
        self._lock = threading.Lock()

    def __call__(self) -> int | None:
        with self._lock:
            if self._cached[0] > time.monotonic():
                return self._cached[1]
        value: int | None = None
        try:
            import prof_accounts
            path = self._path()
            value = prof_accounts.legacy_owner_id(path) if path is not None else None
        except Exception:        # noqa: BLE001 - no account database: nobody gets the unowned records
            value = None
        with self._lock:
            self._cached = (time.monotonic() + LEGACY_CACHE_S, value)
        return value


def principal(header: str | None, trusted: bool, legacy_owner: Callable[[], int | None]) -> Principal:
    """The principal for one request. trusted: a box-like profile, where the internal secret was checked."""
    if not trusted:
        return OPERATOR
    if header is None:
        return OPERATOR          # the team's own tools: they hold the internal secret and send no header
    value = header.strip()
    if value == "operator":
        return OPERATOR
    match = ACCOUNT_VALUE.fullmatch(value)
    if match is None:
        return NOBODY            # "none" (a student route) or anything unexpected: no professor records
    account_id = int(match.group(1))
    return Principal(operator=False, account_id=account_id, legacy=legacy_owner() == account_id)


def session_owner(session: dict[str, Any]) -> Any:
    return session.get("owner")


def course_owner(course: dict[str, Any] | None) -> Any:
    return (course or {}).get("owner")


def bank_owner(bank: dict[str, Any]) -> Any:
    return bank.get("owner")
