"""SprintForge database: open runtime/sprintforge.db and keep its schema current.

The schema lives in db/migrations/ as numbered SQL files (001_init.sql, 002_..., ...). They travel
with the code. The database file itself lives in runtime/, which git ignores, so student data never
reaches GitHub or the flash drive (Tier 1 in DATA-HANDLING.md).

On startup the gateway calls migrate(): any migration numbered above the file's PRAGMA user_version
runs once, inside a transaction, and the version is bumped. Running it again does nothing. The edge
(prof_accounts.ensure) calls it too, possibly at the same moment on a new server: one write lock
(BEGIN IMMEDIATE) covers the whole run, the version is read again inside the lock, and a caller that
finds the file locked waits and tries again, so exactly one of them applies the schema.

Command line (from the SprintForge folder):
    gateway-venv/bin/python controller/db.py migrate          create or update the database
    gateway-venv/bin/python controller/db.py status           schema version and row counts
    gateway-venv/bin/python controller/db.py check            integrity and foreign key check
    gateway-venv/bin/python controller/db.py seed             load invented sample rows (empty database only)
    gateway-venv/bin/python controller/db.py backfill         copy the saved session files into the database
                                                              (prints counts only; safe to run again)
Add --db PATH to any command to point at a different file (tests use this).
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = (Path(os.environ["SF_DATA_DIR"]).expanduser().resolve()
              if os.environ.get("SF_DATA_DIR", "").strip() else ROOT / "runtime") / "sprintforge.db"
MIGRATIONS = ROOT / "db" / "migrations"
SEED = ROOT / "db" / "seed" / "sample.sql"
MIGRATION_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
ACCOUNT_TABLES = ("ProfessorAccount_T", "ProfessorAccountMeta_T")   # controller/prof_accounts.py (migration 004)


def connect(path: Path | str = DEFAULT_DB, timeout: float | None = None) -> sqlite3.Connection:
    """Open the database with foreign keys enforced. Every caller should open it through here.

    timeout: how many seconds a statement waits for another writer (default: 5; store.py passes 2 so that
    a student's turn never waits long for the mirror copy)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    conn = sqlite3.connect(path, timeout=10 if timeout is None else timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite ignores foreign keys unless this is set per connection
    conn.execute("PRAGMA journal_mode = WAL")  # readers (the professor view) do not block the writer
    conn.execute(f"PRAGMA busy_timeout = {5000 if timeout is None else int(timeout * 1000)}")
    if is_new and os.name == "posix":
        os.chmod(path, 0o600)  # only the account that runs the gateway can read student data
    return conn


def migrations(folder: Path = MIGRATIONS) -> list[tuple[int, Path]]:
    found = []
    for file in sorted(folder.glob("*.sql")):
        match = MIGRATION_NAME.match(file.name)
        if not match:
            raise ValueError(f"Migration file name must look like 001_name.sql: {file.name}")
        found.append((int(match.group(1)), file))
    numbers = [n for n, _ in found]
    if numbers != list(range(1, len(numbers) + 1)):
        raise ValueError(f"Migrations must be numbered 001, 002, ... with no gaps or repeats: {numbers}")
    return found


def version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


MIGRATE_ATTEMPTS = 6           # a caller that finds the file locked by another migrator tries again
MIGRATE_RETRY_S = 0.15


class _MigrationFailed(Exception):
    """A statement in one migration file failed (not a lock): that file is undone, earlier files stay."""

    def __init__(self, file: Path, cause: sqlite3.Error) -> None:
        super().__init__(str(cause))
        self.file, self.cause = file, cause


def _statements(script: str):
    """The statements of one SQL file, one at a time (sqlite3.complete_statement knows strings and comments)."""
    buffer = ""
    pieces = script.split(";")
    for piece in pieces[:-1]:
        buffer += piece + ";"
        if sqlite3.complete_statement(buffer):
            yield buffer
            buffer = ""
    buffer += pieces[-1]
    if any(line.strip() and not line.strip().startswith("--") for line in buffer.splitlines()):
        yield buffer                # an unfinished last statement: let SQLite report it


def _locked(exc: BaseException) -> bool:
    text = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text)


def _migrate_once(path: Path | str, files: list[tuple[int, Path]]) -> list[int]:
    conn = connect(path)
    conn.isolation_level = None     # BEGIN, SAVEPOINT and COMMIT are issued here, not by the sqlite3 module
    applied: list[int] = []
    try:
        conn.execute("BEGIN IMMEDIATE")          # one migrator at a time: the others wait here
        try:
            current = version(conn)              # read inside the lock: the winner may already have finished
            for number, file in files:
                if number <= current:
                    continue
                conn.execute("SAVEPOINT migration_file")
                try:
                    for statement in _statements(file.read_text(encoding="utf-8")):
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {number}")
                    conn.execute("RELEASE migration_file")
                except sqlite3.Error as exc:
                    if _locked(exc):
                        raise
                    conn.execute("ROLLBACK TO migration_file")
                    conn.execute("RELEASE migration_file")
                    conn.execute("COMMIT")       # the files before this one are whole and stay
                    raise _MigrationFailed(file, exc) from exc
                applied.append(number)
            conn.execute("COMMIT")
        except _MigrationFailed:
            raise
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass                             # SQLite already rolled it back
            raise
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise RuntimeError(f"Foreign key check found {len(problems)} broken references after migrating")
    finally:
        conn.close()
    return applied


def migrate(path: Path | str = DEFAULT_DB, folder: Path = MIGRATIONS) -> list[int]:
    """Apply every migration newer than the database's version. Returns the numbers applied.

    Safe when several processes call it on the same file at once: the first applies everything, the others
    return an empty list. A lock that does not clear in MIGRATE_ATTEMPTS tries is raised as the
    sqlite3.OperationalError it is; a statement that fails raises RuntimeError and leaves no trace of its file."""
    files = migrations(folder)
    for attempt in range(MIGRATE_ATTEMPTS):
        try:
            return _migrate_once(path, files)
        except _MigrationFailed as failed:
            raise RuntimeError(
                f"Migration {failed.file.name} failed and was rolled back: {failed.cause}") from failed.cause
        except sqlite3.OperationalError as exc:
            if not _locked(exc) or attempt == MIGRATE_ATTEMPTS - 1:
                raise
            time.sleep(MIGRATE_RETRY_S)
    raise AssertionError("unreachable")


def tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
    return [row[0] for row in rows]


def status(path: Path | str = DEFAULT_DB) -> dict:
    conn = connect(path)
    try:
        counts = {name: conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables(conn)}
        return {"path": str(path), "version": version(conn), "latest": len(migrations()), "tables": counts}
    finally:
        conn.close()


def check(path: Path | str = DEFAULT_DB) -> list[str]:
    """Problems found, or an empty list when the file is healthy."""
    conn = connect(path)
    try:
        problems = [row[0] for row in conn.execute("PRAGMA integrity_check") if row[0] != "ok"]
        problems += [f"broken reference in {row[0]} row {row[1]} to {row[2]}" for row in conn.execute("PRAGMA foreign_key_check")]
        return problems
    finally:
        conn.close()


def seed(path: Path | str = DEFAULT_DB, file: Path = SEED) -> None:
    """Load invented sample rows only into a completely empty schema."""
    conn = connect(path)
    try:
        if version(conn) == 0:
            raise RuntimeError("Run migrate before seed.")
        # professor accounts (004) are not sample data: the seeded test account never blocks the demo rows
        if any(conn.execute(f'SELECT EXISTS(SELECT 1 FROM "{name}")').fetchone()[0] for name in tables(conn)
               if name not in ACCOUNT_TABLES):
            raise RuntimeError("This database already has data. Seed only loads into an empty database.")
        try:
            conn.executescript(f"BEGIN;\n{file.read_text(encoding='utf-8')}\n;COMMIT;")
        except sqlite3.Error:
            conn.rollback()
            raise
    finally:
        conn.close()


def backfill(path: Path | str = DEFAULT_DB, sessions_dir: Path | None = None, audio_root: Path | None = None) -> dict:
    """Copy the saved session files (the source of truth) into Session_T and SessionTurn_T. Counts only.

    sessions_dir defaults to where interview.py keeps them (sf_paths: runtime/interview-sessions on a laptop,
    <data>/sessions on the server). The schema is brought up to date first. Safe to run again."""
    import sf_paths
    import store
    from recordings import recording_root
    migrate(path)
    folder = Path(sessions_dir) if sessions_dir is not None else sf_paths.resolve(ROOT).sessions
    return store.backfill(Path(path), folder, Path(audio_root) if audio_root is not None else recording_root(ROOT))


def backfill_line(counts: dict) -> str:
    kept = f", kept {counts['newer_kept']} newer database copies" if counts.get("newer_kept") else ""
    return (f"copied {counts['copied']}, skipped {counts['skipped']} (no class list or consent), "
            f"failed {counts['failed']}{kept}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SprintForge database tools")
    parser.add_argument("command", choices=["migrate", "status", "check", "seed", "backfill"])
    parser.add_argument("--db", default=str(DEFAULT_DB), help="database file (default: runtime/sprintforge.db)")
    args = parser.parse_args(argv)
    try:
        if args.command == "migrate":
            applied = migrate(args.db)
            print(f"Applied migrations: {', '.join(f'{n:03d}' for n in applied)}" if applied else "Database is already up to date.")
            print(f"Schema version: {status(args.db)['version']}")
        elif args.command == "status":
            info = status(args.db)
            print(f"Database: {info['path']}\nSchema version: {info['version']} of {info['latest']}")
            for name, count in info["tables"].items():
                print(f"  {name:<22}{count:>6} rows")
        elif args.command == "check":
            problems = check(args.db)
            print("No problems found." if not problems else "\n".join(problems))
            return 1 if problems else 0
        elif args.command == "seed":
            seed(args.db)
            print("Loaded the sample rows.")
        elif args.command == "backfill":
            counts = backfill(args.db)
            print(backfill_line(counts))
            return 1 if counts["failed"] else 0
    except (RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
