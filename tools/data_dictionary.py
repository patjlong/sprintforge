"""Keep docs/handbook/data-dictionary.md in step with the SQLite schema in db/migrations/.

    python tools/data_dictionary.py --skeleton [--migrations DIR]
    python tools/data_dictionary.py --check docs/handbook/data-dictionary.md [--migrations DIR]

Standard library only. Both modes build a throwaway database with controller/db.py (the same migrate() the
gateway and the edge run), so the schema read here is exactly what the server gets.

--skeleton prints every table and view as Markdown: per column the declared type, NOT NULL, the primary key
position, UNIQUE constraints and unique indexes, the default, foreign keys (PRAGMA foreign_key_list) and the CHECK clauses read from the CREATE text.
Use it to start a section for a new table; the meaning and example columns are written by a person.

--check reads the data dictionary and fails when:
  - a table or view in the migrated schema has no "### Table: NAME" or "### View: NAME" heading,
  - a heading names a table or view that does not exist,
  - a column has no row in its section's column table (the first Markdown table under the heading; the
    first cell is the column name, optionally in backticks), or a row names a column that does not exist,
  - the Type cell of a row does not start with the column's declared type (views have no declared types and
    are compared by column name only).
It prints "FAIL <reason>" per finding and "OK <n> tables and views, <m> columns" when there is none.
Exit 0 when the document matches, 1 on any finding, 2 when a file is missing.
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MIGRATIONS = ROOT / "db" / "migrations"
HEADING = re.compile(r"^###\s+(Table|View):\s+`?([A-Za-z_][A-Za-z0-9_]*)`?\s*$")
ROW = re.compile(r"^\|\s*`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\|([^|]*)\|")
CHECK_START = re.compile(r"\bCHECK\s*\(", re.IGNORECASE)


def _db_module():
    """controller/db.py, imported from this checkout (it reads SF_DATA_DIR only to pick its default path)."""
    controller = str(ROOT / "controller")
    if controller not in sys.path:
        sys.path.insert(0, controller)
    import db  # noqa: E402  (controller/ is not a package)
    return db


def _checks(sql: str) -> list[str]:
    """Every CHECK (...) clause in a CREATE statement, with balanced parentheses."""
    found = []
    for match in CHECK_START.finditer(sql or ""):
        depth, start = 0, match.end() - 1
        for index in range(start, len(sql)):
            if sql[index] == "(":
                depth += 1
            elif sql[index] == ")":
                depth -= 1
                if depth == 0:
                    found.append(" ".join(sql[start + 1:index].split()))
                    break
    return found


def read_schema(migrations: Path = DEFAULT_MIGRATIONS) -> dict[str, dict]:
    """Migrate a throwaway database and return {name: {"kind", "columns": [...], "checks", "user_version"}}.

    Each column is a dict with name, type, notnull, pk, default, fk (a "Table.Column ON DELETE ..." text or
    None) and unique (the UNIQUE constraints and unique indexes it is part of). Internal sqlite_* tables are left out."""
    db = _db_module()
    with tempfile.TemporaryDirectory(prefix="sf-data-dictionary-") as folder:
        path = Path(folder) / "schema.db"
        db.migrate(path, Path(migrations))
        with closing(sqlite3.connect(path)) as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            objects = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE type IN ('table', 'view') "
                                   "AND name NOT LIKE 'sqlite_%' ORDER BY rowid").fetchall()
            schema: dict[str, dict] = {}
            for kind, name, sql in objects:
                fks = {}
                if kind == "table":
                    for row in conn.execute(f'PRAGMA foreign_key_list("{name}")').fetchall():
                        # id, seq, table, from, to, on_update, on_delete, match
                        fks[row[3]] = f"{row[2]}.{row[4]} ON DELETE {row[6]}"
                unique: dict[str, list[str]] = {}
                if kind == "table":
                    for index in conn.execute(f'PRAGMA index_list("{name}")').fetchall():
                        # seq, name, unique, origin (c: CREATE INDEX, u: UNIQUE constraint, pk), partial
                        if index[2] and index[3] != "pk":
                            cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{index[1]}")').fetchall()]
                            for col in cols:
                                unique.setdefault(col, []).append(
                                    "UNIQUE" if len(cols) == 1 else "UNIQUE (" + ", ".join(cols) + ")")
                columns = []
                for cid, column, ctype, notnull, default, pk in conn.execute(f'PRAGMA table_info("{name}")').fetchall():
                    columns.append({"name": column, "type": (ctype or "").upper(), "notnull": bool(notnull),
                                    "pk": int(pk), "default": default, "fk": fks.get(column),
                                    "unique": sorted(set(unique.get(column, [])))})
                schema[name] = {"kind": kind, "columns": columns, "checks": _checks(sql) if kind == "table" else [],
                                "user_version": version}
    return schema


def skeleton(schema: dict[str, dict]) -> str:
    lines = []
    version = next(iter(schema.values()))["user_version"] if schema else 0
    lines.append(f"<!-- generated by tools/data_dictionary.py --skeleton; schema version {version} -->")
    for name, info in schema.items():
        lines += ["", f"### {'Table' if info['kind'] == 'table' else 'View'}: {name}", ""]
        lines.append("| Column | Type | Constraints | Meaning | Example (invented) |")
        lines.append("|---|---|---|---|---|")
        for column in info["columns"]:
            notes = []
            if column["pk"]:
                notes.append("PK" if sum(1 for c in info["columns"] if c["pk"]) == 1 else f"PK part {column['pk']}")
            if column["notnull"]:
                notes.append("NOT NULL")
            notes += column["unique"]
            if column["default"] is not None:
                notes.append(f"DEFAULT {column['default']}")
            if column["fk"]:
                notes.append(f"FK {column['fk']}")
            ctype = column["type"] or ("(view)" if info["kind"] == "view" else "(none)")
            lines.append(f"| {column['name']} | {ctype} | {', '.join(notes)} | TO WRITE | TO WRITE |")
        if info["checks"]:
            lines += ["", "CHECK: " + "; ".join(info["checks"])]
    return "\n".join(lines) + "\n"


def read_document(text: str) -> dict[str, dict]:
    """{name: {"kind", "line", "rows": {column: (line, type cell)}}} from the "### Table:" / "### View:" sections.

    A section runs from its heading to the next heading of level 1 to 3. Only the FIRST Markdown table in a
    section is its column table, so a section may add more tables below it (allowed values, meta keys). Every
    row of that table whose first cell is a plain identifier is a column row, except the header row (first
    cell "Column")."""
    found: dict[str, dict] = {}
    current = None
    table = "before"                # before, inside or after the section's first table
    for number, line in enumerate(text.splitlines(), 1):
        heading = HEADING.match(line)
        if heading:
            kind, name = heading.group(1).lower(), heading.group(2)
            current = found.setdefault(name, {"kind": kind, "line": number, "rows": {}})
            table = "before"
            continue
        if re.match(r"^#{1,3}\s", line):
            current = None
            continue
        if current is None or table == "after":
            continue
        if not line.lstrip().startswith("|"):
            if table == "inside":
                table = "after"
            continue
        table = "inside"
        row = ROW.match(line)
        if row and row.group(1) != "Column":
            current["rows"].setdefault(row.group(1), (number, row.group(2).strip().strip("`").upper()))
    return found


def compare(schema: dict[str, dict], document: dict[str, dict], doc_name: str = "the document") -> list[str]:
    findings = []
    for name, info in schema.items():
        kind = "table" if info["kind"] == "table" else "view"
        section = document.get(name)
        if section is None:
            findings.append(f"{doc_name}: {kind} {name} has no '### {kind.title()}: {name}' section")
            continue
        if section["kind"] != kind:
            findings.append(f"{doc_name}:{section['line']} {name} is a {kind}, the heading says {section['kind']}")
        columns = {c["name"]: c for c in info["columns"]}
        for column in columns:
            if column not in section["rows"]:
                findings.append(f"{doc_name}:{section['line']} {name}.{column} has no row")
        for column, (line, type_cell) in section["rows"].items():
            if column not in columns:
                findings.append(f"{doc_name}:{line} {name}.{column} is not a column of {name}")
                continue
            declared = columns[column]["type"]
            if kind == "table" and declared and not type_cell.startswith(declared):
                findings.append(f"{doc_name}:{line} {name}.{column} is {declared}, the row says {type_cell or '(empty)'}")
    for name, section in document.items():
        if name not in schema:
            findings.append(f"{doc_name}:{section['line']} {section['kind']} {name} is not in the schema")
    return findings


def check(doc: Path, migrations: Path = DEFAULT_MIGRATIONS) -> tuple[list[str], int, int]:
    schema = read_schema(migrations)
    try:
        label = doc.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        label = doc.name
    findings = compare(schema, read_document(doc.read_text(encoding="utf-8")), label)
    return findings, len(schema), sum(len(info["columns"]) for info in schema.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print or check the SprintForge data dictionary against db/migrations.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--skeleton", action="store_true", help="print every table, view and column as Markdown")
    mode.add_argument("--check", metavar="DOC", help="fail when DOC and the migrated schema disagree")
    parser.add_argument("--migrations", default=str(DEFAULT_MIGRATIONS), help="migration folder (default db/migrations)")
    args = parser.parse_args(argv)
    migrations = Path(args.migrations)
    if not migrations.is_dir():
        print(f"FAIL migrations folder not found: {migrations}")
        return 2
    if args.skeleton:
        sys.stdout.write(skeleton(read_schema(migrations)))
        return 0
    doc = Path(args.check)
    if not doc.is_file():
        print(f"FAIL document not found: {doc}")
        return 2
    findings, objects, columns = check(doc, migrations)
    for finding in findings:
        print(f"FAIL {finding}")
    if findings:
        print(f"{len(findings)} FAIL; the schema has {objects} tables and views, {columns} columns")
        return 1
    print(f"OK {objects} tables and views, {columns} columns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
