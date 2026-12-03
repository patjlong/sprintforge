#!/usr/bin/env python3
"""Record class-server (Room 2011 Ubuntu box) measurements in the repository.

The class server is the machine SprintForge is built for, so its numbers are the
reference baseline. This tool turns what the server already reports into one
normalized JSON line per run in benchmarks/server/history.jsonl.

Sources it understands (all produced on the server, never on a laptop):
  * a Courier job folder (the signed result fetched by field-test.py), which holds
    result/result.json and result/logs/NNN-sprintforge_*.txt
  * the JSON printed by `sprintforge selftest --json PATH` or by the field probe
    (the {"schema": 1, "release": ..., "checks": ..., "media": ..., "metrics": ...} line)

Commands:
  python tools/server_bench.py import --job DIR [--job DIR ...] [--date YYYY-MM-DDTHH:MM] [--out FILE]
  python tools/server_bench.py import --selftest FILE --date YYYY-MM-DDTHH:MM --release RELEASE [--note TEXT] [--out FILE]
      (`sprintforge selftest --json` writes no release, so name the release the server ran; a self-test that
      could not run keeps its "error" text, shown in the summary as "could not run: ...")
  python tools/server_bench.py summary [--history FILE]       (Markdown table to stdout)
  python tools/server_bench.py check [--history FILE]         (schema check, used by tests and CI)

Rules: standard library only. Never copy credentials, keys, laptop addresses, tokens or
student data into the record. Only the fields listed in FIELDS are kept.

Turn latency: the self-test's metrics.turn_latency_s (a list, one entry per examiner line: exam start to the
first question, then one per typed answer; null for a line with no speech; or a single number) is kept as
turn_latency_s_median and turn_latency_s_max over the entries that are numbers, and turn_latency_n, how many
there were. A run without the metric gets none of the three, and older rows are never filled in.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HISTORY = ROOT / "benchmarks" / "server" / "history.jsonl"

LABEL = "server self-test (the server measured it; nobody watched or listened)"
FIELDS = (
    "date", "release", "source", "job", "outcome", "passed", "checks_passed", "checks_total",
    "fps", "first_frame_s", "frames", "audio_frames", "loud_frames", "started_by_probe",
    "db_schema_version", "db_tables", "profile", "gpu_budget_need_mib", "gpu_budget_mib",
    "gpu_used_after_stop_mib", "gpu_total_mib", "turn_latency_s_median", "turn_latency_s_max", "turn_latency_n",
    "error", "label", "note",
)
NUMBERS = ("fps", "turn_latency_s_median", "turn_latency_s_max", "turn_latency_n")
_JSON_LINE = re.compile(r'\{"schema".*')
_PROFILE = re.compile(r"profile (P\d): avatar (\S+), tts (\S+), llm (\S+)")
_BUDGET = re.compile(r"needs about (\d+) MiB of (\d+) MiB budget")
_GPU_NOW = re.compile(r"GPU now (\d+) of (\d+) MiB in use")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def parse_selftest(text: str) -> dict | None:
    """Return the self-test object from a log or JSON file, or None."""
    text = text.strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and "metrics" in obj:
                return obj
        except ValueError:
            pass
    m = _JSON_LINE.search(text)
    if not m:
        return None
    try:
        return json.loads(m.group(0).splitlines()[0])
    except ValueError:
        return None


def _checks(value) -> dict:
    """{name: "passed" or "failed"} from the field probe's dict or from the list of {"name", "ok"} objects that
    `sprintforge selftest --json` (controller/selftest.py) writes."""
    if isinstance(value, list):
        return {str(item.get("name", index)): "passed" if item.get("ok") is True else "failed"
                for index, item in enumerate(value) if isinstance(item, dict)}
    return dict(value) if isinstance(value, dict) else {}


def record_from_selftest(obj: dict) -> dict:
    checks = _checks(obj.get("checks"))
    checks.update(_checks(obj.get("media")))
    metrics = obj.get("metrics") or {}
    rec = {
        "release": obj.get("release"),
        "passed": obj.get("passed", obj.get("pass")),
        "checks_passed": sum(1 for v in checks.values() if v == "passed"),
        "checks_total": len(checks),
    }
    for key in ("fps", "first_frame_s", "frames", "audio_frames", "loud_frames", "started_by_probe"):
        if key in metrics:
            rec[key] = metrics[key]
    rec.update(turn_latency(metrics))
    error = obj.get("error")
    if isinstance(error, str) and error.strip():    # why the self-test could not run (controller/selftest.py)
        for dash in (chr(0x2014), chr(0x2013)):
            error = error.replace(dash, "-")
        rec["error"] = " ".join(error.split())[:200]
    return rec


def turn_latency(metrics: dict) -> dict:
    """Median, maximum and count of the self-test's turn_latency_s, over the entries that are numbers."""
    if "turn_latency_s" not in metrics:
        return {}
    raw = metrics["turn_latency_s"]
    values = raw if isinstance(raw, list) else [raw]
    seconds = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    out: dict = {"turn_latency_n": len(seconds)}
    if seconds:
        out["turn_latency_s_median"] = round(statistics.median(seconds), 2)
        out["turn_latency_s_max"] = round(max(seconds), 2)
    return out


def record_from_job(job_dir: Path) -> dict:
    """Build one record from a Courier job folder. Raises ValueError when unusable."""
    result_dir = job_dir / "result"
    result_json = result_dir / "result.json"
    if not result_json.exists():
        raise ValueError(f"{job_dir}: no result/result.json")
    result = json.loads(_read(result_json) or "{}")
    rec: dict = {
        "source": "courier field test",
        "job": str(result.get("job_id") or job_dir.name)[:8],
        "outcome": result.get("outcome"),
    }
    logs = sorted((result_dir / "logs").glob("*.txt")) if (result_dir / "logs").is_dir() else []
    for log in logs:
        # Logs embed command output as escaped JSON strings; unescape newlines first.
        text = _read(log).replace("\\n", "\n")
        name = log.name
        if "sprintforge_live" in name or "selftest" in name:
            obj = parse_selftest(text)
            if obj:
                rec.update(record_from_selftest(obj))
        elif "sprintforge_test" in name or "sprintforge_database" in name:
            m = re.search(r'"schema_version":\s*(\d+)', text)
            if m:
                rec["db_schema_version"] = int(m.group(1))
            m = re.search(r'"fixture_tables":\s*(\d+)', text)
            if m:
                rec["db_tables"] = int(m.group(1))
        elif "sprintforge_activate" in name:
            m = _PROFILE.search(text)
            if m:
                rec["profile"] = f"{m.group(1)} avatar={m.group(2)} tts={m.group(3)} llm={m.group(4)}"
            m = _BUDGET.search(text)
            if m:
                rec["gpu_budget_need_mib"], rec["gpu_budget_mib"] = int(m.group(1)), int(m.group(2))
            m = _GPU_NOW.search(text)
            if m:
                rec["gpu_used_after_stop_mib"], rec["gpu_total_mib"] = int(m.group(1)), int(m.group(2))
            if not rec.get("release"):
                m = re.search(r'"release":\s*"([^"]+)"', text)
                if m:
                    rec["release"] = m.group(1)
    if "passed" not in rec:
        rec["passed"] = False if rec.get("outcome") != "ok" else None
    stamp = result_json.stat().st_mtime
    rec["date"] = dt.datetime.fromtimestamp(stamp).isoformat(timespec="minutes")
    return rec


def finish(rec: dict, date: str | None = None, note: str | None = None) -> dict:
    if date:
        rec["date"] = date
    if note:
        rec["note"] = note
    rec["label"] = LABEL
    return {k: rec[k] for k in FIELDS if k in rec and rec[k] is not None}


def load_history(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError as exc:
                raise ValueError(f"{path}:{n}: not JSON ({exc})") from exc
    return rows


def write_history(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(rows, key=lambda r: (r.get("date") or "", r.get("job") or ""))
    path.write_text("".join(json.dumps(r, sort_keys=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def merge(rows: list[dict], new: list[dict]) -> list[dict]:
    """Add new rows; a row with the same job (or same date+release when no job) replaces the old one."""
    def key(r):
        return r.get("job") or f"{r.get('date')}|{r.get('release')}"
    by = {key(r): r for r in rows}
    for r in new:
        by[key(r)] = r
    return list(by.values())


def check_rows(rows: list[dict]) -> list[str]:
    problems = []
    for i, r in enumerate(rows, 1):
        unknown = set(r) - set(FIELDS)
        if unknown:
            problems.append(f"row {i}: unknown fields {sorted(unknown)}")
        for req in ("date", "source", "label"):
            if not r.get(req):
                problems.append(f"row {i}: missing {req}")
        for key in NUMBERS:
            if key in r and (not isinstance(r[key], (int, float)) or isinstance(r[key], bool)):
                problems.append(f"row {i}: {key} is not a number")
        for k, v in r.items():
            if isinstance(v, str) and ("\u2014" in v or "\u2013" in v):
                problems.append(f"row {i}: dash character in {k}")
    return problems


def summary(rows: list[dict]) -> str:
    head = ("| Date | Release | Source | Outcome | Checks | fps | First frame (s) | Turn latency median / max (s) (n) "
            "| Profile | GPU need / budget (MiB) |\n|---|---|---|---|---|---|---|---|---|---|\n")
    out = []
    for r in sorted(rows, key=lambda r: r.get("date") or ""):
        checks = f"{r['checks_passed']}/{r['checks_total']}" if "checks_total" in r else ""
        gpu = f"{r['gpu_budget_need_mib']} / {r['gpu_budget_mib']}" if "gpu_budget_mib" in r else ""
        outcome = r.get("outcome") or (f"could not run: {r['error']}" if r.get("error") else
                                       "passed" if r.get("passed") else "")
        latency = (f"{r['turn_latency_s_median']} / {r['turn_latency_s_max']} ({r['turn_latency_n']})"
                   if "turn_latency_s_median" in r else "")
        out.append(f"| {r.get('date','')} | {r.get('release','')} | {r.get('source','')} | {outcome} | {checks} | {r.get('fps','')} | {r.get('first_frame_s','')} | {latency} | {r.get('profile','')} | {gpu} |")
    return head + "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import")
    p.add_argument("--job", action="append", default=[], help="Courier job folder (repeatable)")
    p.add_argument("--selftest", help="self-test JSON or log file from the server")
    p.add_argument("--source", default=None, help="source label for --selftest (default: sprintforge selftest)")
    p.add_argument("--date", help="local date and time of the run, YYYY-MM-DDTHH:MM")
    p.add_argument("--release", help="release the server ran for --selftest (the self-test JSON names none)")
    p.add_argument("--note")
    p.add_argument("--out", default=str(DEFAULT_HISTORY))
    p = sub.add_parser("summary")
    p.add_argument("--history", default=str(DEFAULT_HISTORY))
    p = sub.add_parser("check")
    p.add_argument("--history", default=str(DEFAULT_HISTORY))
    a = ap.parse_args(argv)

    if a.cmd == "import":
        new = []
        for j in a.job:
            new.append(finish(record_from_job(Path(j)), a.date if len(a.job) == 1 else None, a.note))
        if a.selftest:
            if not a.date:
                ap.error("--selftest needs --date (when the server ran it)")
            obj = parse_selftest(_read(Path(a.selftest)))
            if not obj:
                print(f"no self-test JSON found in {a.selftest}", file=sys.stderr)
                return 2
            rec = record_from_selftest(obj)
            if a.release:
                if rec.get("release") and rec["release"] != a.release:
                    print(f"--release {a.release} does not match the release in {a.selftest} ({rec['release']})",
                          file=sys.stderr)
                    return 2
                rec["release"] = a.release
            if not rec.get("release"):
                print(f"{a.selftest} names no release: give --release (the release the server ran)", file=sys.stderr)
                return 2
            rec["source"] = a.source or "sprintforge selftest"
            new.append(finish(rec, a.date, a.note))
        if not new:
            ap.error("give --job or --selftest")
        out = Path(a.out)
        rows = merge(load_history(out), new)
        problems = check_rows(rows)
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        write_history(out, rows)
        print(f"{len(new)} run(s) recorded; {len(rows)} in {out}")
        return 0
    rows = load_history(Path(a.history))
    if a.cmd == "summary":
        sys.stdout.write(summary(rows))
        return 0
    problems = check_rows(rows)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print(f"OK {len(rows)} server runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
