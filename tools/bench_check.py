"""Compare a benchmark run (tools/bench_ci.py) with the committed baseline.

    python tools/bench_check.py --baseline benchmarks/baseline.json --current runtime/bench.json
                                [--json-out runtime/bench-check.json] [--update]

Rules, by metric kind:
  count   FAIL when it falls below the baseline (a suite was skipped or stopped being discovered), NOTE when it
          rises, FAIL when it is missing. Schema counts (rule "schema": tables, user_version) FAIL on any change,
          unless schema.migration_files rose too (a new db/migrations/NNN_*.sql file), which makes it a NOTE.
          A test count FAILs whenever the run recorded import_errors for that suite: unittest counts a module that
          failed to import as one test, so the count alone can hide a suite that stopped loading.
  bytes   FAIL when it grows more than 10 % over the baseline, NOTE when it shrinks more than 10 % or is new,
          SKIP when the run has no value (no --bundle-dir).
  time    WARN when it is more than 2x the baseline. Never FAIL: laptops and CI runners are noisy.
          SKIP when either side has no value.

Prints a Markdown table (for a PR comment or a terminal) and, with --json-out, writes the same rows as JSON for
the CI summary job. Exit 1 on any FAIL, 0 otherwise (WARN and NOTE included), 2 on unreadable input.

--update copies the current run over the baseline file. That is a manual, reviewed step after a deliberate change
(new tests, a migration, a bundle change); CI never runs it. See benchmarks/README.md.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

BYTES_LIMIT = 0.10          # fail above +10 %
TIME_LIMIT = 2.0            # warn above 2x
ORDER = {"FAIL": 0, "WARN": 1, "NOTE": 2, "SKIP": 3, "OK": 4}


def load(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("metrics"), dict):
        raise ValueError(f"{path} is not a bench_ci.py result (no metrics)")
    return data


def value(entry: dict | None):
    return None if not isinstance(entry, dict) else entry.get("value")


def classify(key: str, base: dict | None, cur: dict | None, migrations_added: bool) -> tuple[str, str]:
    """(result, reason) for one metric."""
    entry = base or cur or {}
    kind, rule = entry.get("kind"), entry.get("rule")
    old, new = value(base), value(cur)
    if kind == "count":
        if old is None and new is None:
            return "SKIP", "no value on either side"
        if new is None:
            return "FAIL", "missing from this run"
        errors = (cur or {}).get("import_errors") or 0
        if errors:
            return "FAIL", f"{errors} test module(s) failed to import"
        if old is None:
            return "NOTE", "new metric"
        if rule == "schema":
            if new == old:
                return "OK", ""
            if migrations_added:
                return "NOTE", "schema changed with a new migration file"
            return "FAIL", "schema changed without a new db/migrations file"
        if new < old:
            return "FAIL", f"fell by {old - new}"
        if new > old:
            return "NOTE", f"rose by {new - old}"
        return "OK", ""
    if kind == "bytes":
        if new is None:
            return "SKIP", "not measured in this run"
        if old is None:
            return "NOTE", "new asset"
        if old == 0:
            return ("NOTE", "was empty") if new else ("OK", "")
        change = (new - old) / old
        if change > BYTES_LIMIT:
            return "FAIL", f"grew {change:+.1%} (limit +{BYTES_LIMIT:.0%})"
        if change < -BYTES_LIMIT:
            return "NOTE", f"shrank {change:+.1%}"
        return "OK", ""
    if kind == "time":
        if old is None or new is None:
            return "SKIP", "no value on one side"
        if old > 0 and new > TIME_LIMIT * old:
            return "WARN", f"{new / old:.1f}x the baseline (warn above {TIME_LIMIT:g}x, never fails)"
        return "OK", ""
    return "SKIP", f"unknown kind {kind!r}"


def compare(baseline: dict, current: dict) -> list[dict]:
    old_m, new_m = baseline["metrics"], current["metrics"]
    migrations_added = (isinstance(value(new_m.get("schema.migration_files")), int)
                        and isinstance(value(old_m.get("schema.migration_files")), int)
                        and value(new_m["schema.migration_files"]) > value(old_m["schema.migration_files"]))
    rows = []
    for key in sorted(set(old_m) | set(new_m)):
        base, cur = old_m.get(key), new_m.get(key)
        result, reason = classify(key, base, cur, migrations_added)
        entry = base or cur or {}
        rows.append({"metric": key, "kind": entry.get("kind"), "unit": entry.get("unit"),
                     "baseline": value(base), "current": value(cur), "result": result, "reason": reason})
    return rows


def fmt(number) -> str:
    if number is None:
        return "-"
    if isinstance(number, float):
        return f"{number:,.3f}".rstrip("0").rstrip(".")
    return f"{number:,}"


def markdown(rows: list[dict], baseline: dict, current: dict) -> str:
    def where(data: dict) -> str:
        meta = data.get("meta", {})
        return (f"{meta.get('label', '?')}, {meta.get('date', '?')}, "
                f"rev {(meta.get('git') or {}).get('short', '?')}, {(meta.get('machine') or {}).get('platform', '?')}")
    lines = [f"Baseline: {where(baseline)}", f"Current: {where(current)}", "",
             "| Metric | Kind | Baseline | Current | Result | Why |", "|---|---|---:|---:|---|---|"]
    for row in sorted(rows, key=lambda r: (ORDER[r["result"]], r["metric"])):
        def shown(number) -> str:
            return fmt(number) + (f" {row['unit']}" if row["unit"] and number is not None else "")
        lines.append(f"| {row['metric']} | {row['kind']} | {shown(row['baseline'])} | {shown(row['current'])} "
                     f"| {row['result']} | {row['reason']} |")
    counts = summary(rows)
    lines += ["", "Result: " + overall(rows) + " (" + ", ".join(f"{counts[k]} {k}" for k in ORDER if counts[k]) + ")"]
    return "\n".join(lines)


def summary(rows: list[dict]) -> dict:
    return {key: sum(row["result"] == key for row in rows) for key in ORDER}


def overall(rows: list[dict]) -> str:
    counts = summary(rows)
    return "FAIL" if counts["FAIL"] else "WARN" if counts["WARN"] else "PASS"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare a bench_ci.py run with the committed baseline.")
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    parser.add_argument("--json-out", type=Path, help="also write the rows and the overall result as JSON")
    parser.add_argument("--update", action="store_true",
                        help="copy --current over --baseline (manual and reviewed, never in CI)")
    args = parser.parse_args(argv)
    try:
        baseline, current = load(args.baseline), load(args.current)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    rows = compare(baseline, current)
    print(markdown(rows, baseline, current))
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps({"result": overall(rows), "counts": summary(rows),
                                             "baseline": baseline.get("meta"), "current": current.get("meta"),
                                             "rows": rows}, indent=2) + "\n", encoding="utf-8")
    if args.update:
        shutil.copyfile(args.current, args.baseline)
        print(f"\nBaseline updated from {args.current}. Commit it in its own reviewed change.")
        return 0
    return 1 if overall(rows) == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
