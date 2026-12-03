"""Laptop and CI benchmarks that need no GPU, Ollama, model files or network.

    python tools/bench_ci.py --out runtime/bench.json [--bundle-dir upstream/web/dist] [--quick] [--label laptop]

Standard library only (plus what controller/ imports, which requirements-test.txt covers). Every metric is one
entry in "metrics" with a kind (time, count or bytes), a unit and a value. tools/bench_check.py compares two of
these files. The file also records where it was measured: label (laptop, runner or server), platform, Python,
CPU count, date and git rev. benchmarks/README.md explains each metric.

What it measures (all on invented data in a temporary folder; runtime/ and the real database are never touched):
  quick_rules_us            interview.QUICK_RULES plus the empty check over every reply in router_eval.json
  db_migrate_ms             db.migrate on a new temporary database file
  save_attempt_ms.nN.*      store.save_attempt of one attempt with N = 5, 20, 60 turns (median and p95)
  sweep_ms.nN               InterviewEngine.sweep() over N = 100, 1000 saved sessions (3 active, the rest done)
  lock_wait_ms              sweep() then list_sessions() (what GET /interview/sessions runs) while another thread is
                            inside answer() with a router that takes 0.5 s; list_only_wait_ms is list_sessions() alone
  icm_check_ms              tools/icm_check.py over the repository
  tests.*                   test cases unittest discovers per suite (nothing is run), node test files
  schema.*                  tables and user_version of a migrated database, migration files in db/migrations
  bundle.*                  raw and gzip bytes of each built asset (only with --bundle-dir)

--quick uses fewer repetitions (for CI). It emits the same metric keys. It should take under QUICK_BUDGET_S (30 s);
when it does not, it prints a WARN line and sets meta.over_budget, but still exits 0, because the time depends on
the machine's load (the first read of 1000 new files is slow on Windows). The bench CI job reads meta.seconds.
A hidden --sweep-sizes option (tests only) replaces the 100 and 1000 sessions, which renames the sweep_ms keys.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import importlib.util
import io
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / "controller"
SCHEMA_VERSION = 1
LOCK_SLEEP_S = 0.5
DEFAULT_SWEEP_SIZES = (100, 1000)      # the sweep_ms.nN keys in the baseline
QUICK_BUDGET_S = 30                    # --quick should finish within this; over it is a WARN, never a failure
JAC = "000000001"                      # invented
TEST_SUITES = {                        # metric key: (start folder, pattern), as the CI workflows discover them
    "tests.team": ("tests", "test_team*.py"),
    "tests.controller": ("controller", "test_*.py"),
    "tests.controller_tests": ("controller/tests", "test_*.py"),
    "tests.deploy": ("deploy/ubuntu/tests", "test_*.py"),
}
VITE_HASH = re.compile(r"^(?P<name>.+)-[A-Za-z0-9_-]{8}\.(?P<ext>js|css)$")
COUNT_SCRIPT = """
import json, sys, unittest
loader = unittest.TestLoader()
suite = loader.discover(sys.argv[1], pattern=sys.argv[2])
print(json.dumps({"count": suite.countTestCases(), "import_errors": len(loader.errors)}))
"""


def ms(seconds: float) -> float:
    return round(seconds * 1000, 3)


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(round(0.95 * len(ordered))) - 1))]


def metric(kind: str, unit: str, value, **extra) -> dict:
    return {"kind": kind, "unit": unit, "value": value, **extra}


def git_rev() -> dict:
    def git(*args: str) -> str:
        try:
            done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return ""
        return done.stdout.strip() if done.returncode == 0 else ""
    rev = git("rev-parse", "HEAD") or os.environ.get("GITHUB_SHA", "").strip()
    if not rev:     # git cannot read this checkout (a Windows worktree opened from WSL, say)
        return {"rev": None, "short": None, "branch": None, "dirty": None}
    return {"rev": rev, "short": git("rev-parse", "--short", "HEAD") or rev[:7],
            "branch": git("rev-parse", "--abbrev-ref", "HEAD") or os.environ.get("GITHUB_REF_NAME") or None,
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}


def machine() -> dict:
    return {"platform": platform.platform(), "system": platform.system(), "release": platform.release(),
            "machine": platform.machine(), "processor": platform.processor() or None,
            "python": platform.python_version(), "implementation": platform.python_implementation(),
            "cpu_count": os.cpu_count()}


def default_label() -> str:
    return "runner" if os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI") else "laptop"


# ------------------------------------------------------------------------------------------------ measurements
def bench_quick_rules(repeats: int) -> dict:
    from interview import QUICK_RULES
    cases = json.loads((CONTROLLER / "router_eval.json").read_text(encoding="utf-8"))["cases"]
    replies = [case["reply"] for case in cases]

    def route_rules(reply: str):           # the rule part of InterviewEngine._route, before any model call
        lowered = reply.lower()
        words = len(lowered.split())
        if words == 0:
            return "clarify"
        for pattern, label, longest in QUICK_RULES:
            if words <= longest and re.search(pattern, lowered):
                return label
        return None

    for reply in replies:                   # warm re's pattern cache
        route_rules(reply)
    times = []
    for _ in range(repeats):
        started = time.perf_counter()
        for reply in replies:
            route_rules(reply)
        times.append((time.perf_counter() - started) * 1e6)
    return {"quick_rules_us": metric("time", "us", round(statistics.median(times), 2),
                                     note=f"all {len(replies)} router_eval replies, median of {repeats}")}


def bench_migrate(folder: Path, repeats: int) -> tuple[dict, Path]:
    import db
    times = []
    path = folder / "migrate-0.db"
    for n in range(repeats):
        path = folder / f"migrate-{n}.db"
        started = time.perf_counter()
        db.migrate(path)
        times.append(time.perf_counter() - started)
    conn = db.connect(path)
    try:
        tables, version = len(db.tables(conn)), db.version(conn)
    finally:
        conn.close()
    migrations = len(db.migrations())
    return {"db_migrate_ms": metric("time", "ms", ms(statistics.median(times)), note=f"median of {repeats} new files"),
            "schema.tables": metric("count", "tables", tables, rule="schema"),
            "schema.user_version": metric("count", "version", version, rule="schema"),
            "schema.migration_files": metric("count", "files", migrations)}, path


def invented_attempt(turns: int) -> dict:
    """A saved session the way interview.py writes it (shape copied from controller/test_db.py), invented student."""
    rows = []
    for n in range(turns):
        question = f"q{n // 2 + 1}"
        if n % 2 == 0:
            rows.append({"speaker": "avatar", "kind": "question", "text": f"Invented question {n // 2 + 1}?",
                         "question_id": question, "t": "2026-11-24T10:00:00Z"})
        else:
            rows.append({"speaker": "student", "kind": "answer", "question_id": question, "t": "2026-11-24T10:00:30Z",
                         "text": "An invented answer about widgets and how they join two invented parts together."})
    return {"id": "20261124-100000-" + "ab" * 16, "student": {"first_name": "Ada", "last_name": "Sample", "jac_number": JAC},
            "student_label": "Ada Sample", "course": {"id": "lab", "title": "Invented Lab", "code": "INV 100"},
            "exam": {"id": "oral", "title": "Invented oral exam"}, "owner": 1,
            "created": "2026-11-24T10:00:00Z", "status": "active", "identity": {"method": "class_list"}, "selftest": False,
            "consent": {"information_accepted": True, "start_confirmed": True, "audio_saved": False,
                        "document_version": "invented-1", "confirmed_at": "2026-11-24T09:59:00Z"},
            "turns": rows}


def bench_save_attempt(folder: Path, runs: int) -> dict:
    import db
    import store
    out = {}
    for turns in (5, 20, 60):
        path = folder / f"save-{turns}.db"
        db.migrate(path)
        store.sync_courses(path, [{"id": "lab", "title": "Invented Lab", "code": "INV 100"}])
        session = invented_attempt(turns)
        if not store.save_attempt(path, session, folder):     # the first save creates the context rows
            raise RuntimeError("save_attempt refused the invented attempt; the fixture no longer matches store.py")
        times = []
        for _ in range(runs):                                  # each later save is the upsert a live turn does
            started = time.perf_counter()
            store.save_attempt(path, session, folder)
            times.append(time.perf_counter() - started)
        out[f"save_attempt_ms.n{turns}.median"] = metric("time", "ms", ms(statistics.median(times)), note=f"{runs} runs")
        out[f"save_attempt_ms.n{turns}.p95"] = metric("time", "ms", ms(p95(times)), note=f"{runs} runs")
    return out


class SlowRouter:
    """The local model, replaced: answers 'answered' after LOCK_SLEEP_S, and says when it starts."""
    model = "bench-stub"

    def __init__(self) -> None:
        self.entered = threading.Event()

    def choice(self, task, context, options, permutations=1, prior=None):
        from decision import Decision
        if '"N/A"' not in context:             # the calibration prior is instant; the real route call is slow
            self.entered.set()
            time.sleep(LOCK_SLEEP_S)
        probabilities = {key: (0.9 if key == "answered" else 0.1 / (len(options) - 1)) for key in options}
        return Decision("answered", probabilities, 0.9, 0.8, 0.2, 0.95, False, LOCK_SLEEP_S, 1, "bench-stub")


def make_engine(root: Path, decider=None):
    from catalog import Catalog
    from interview import InterviewEngine
    shutil.copytree(ROOT / "config", root / "config")
    return InterviewEngine(root, decider or Mock(), Mock(return_value="Can you say more?"), Mock(), Mock(), Mock(),
                           Catalog(root, Mock()), moves={"enabled": False})


def start_session(engine) -> str:
    acceptance = {"document_version": __import__("consent").DOCUMENT["version"], "information_accepted": True,
                  "start_confirmed": True, "information_accepted_at": "2026-11-24T09:59:00Z",
                  "typed_name": "Synthetic Student", "age_attested": True}
    student = {"first_name": "Ada", "last_name": "Sample", "jac_number": JAC}
    with patch("interview.threading.Thread.start"):     # no prewarm thread
        return engine.start(None, "", acceptance, student)["session_id"]


def bench_sweep(folder: Path, sizes: tuple[int, ...], repeats: int) -> dict:
    """One sessions folder grows through the sizes (100, then 900 more), so each file is written once."""
    out = {}
    engine = make_engine(folder / "sweep")
    config = engine.get_config()
    stamp = datetime.now(timezone.utc).isoformat()
    written = 0
    for size in sorted(sizes):
        for n in range(written, size):
            session = invented_attempt(10)
            session.update(id=f"20261124-{n // 10000:06d}-{n:032x}", status="active" if n < 3 else "done",
                           course={"id": config["course_id"], "title": "Invented"},
                           exam={"id": config["exam_id"], "title": "Invented"}, updated=stamp)
            (engine.session_dir / f"{session['id']}.json").write_text(json.dumps(session, indent=2), encoding="utf-8")
        written = size
        engine.sweep()                          # warm: the first read of a new file is far slower on Windows
        times = []
        for _ in range(repeats):
            started = time.perf_counter()
            ended = engine.sweep()
            times.append(time.perf_counter() - started)
        if ended:
            raise RuntimeError("sweep ended an invented session; the fixture is not fresh enough")
        out[f"sweep_ms.n{size}"] = metric("time", "ms", ms(statistics.median(times)),
                                          note=f"{size} sessions (3 active), median of {repeats} after one warm-up")
    return out


def bench_lock_wait(folder: Path) -> dict:
    router = SlowRouter()
    engine = make_engine(folder / "lock", router)
    session_id = start_session(engine)
    reply = "A widget is a small invented part that joins two other invented parts so that they can move together."
    out = {}
    for key, during in (("list_only_wait_ms", lambda: engine.list_sessions()),
                        ("lock_wait_ms", lambda: (engine.sweep(), engine.list_sessions()))):
        router.entered.clear()
        worker = threading.Thread(target=engine.answer, args=(session_id, reply), daemon=True)
        worker.start()
        if not router.entered.wait(10):
            raise RuntimeError("answer() never reached the router; the lock benchmark could not run")
        started = time.perf_counter()
        during()
        out[key] = time.perf_counter() - started
        worker.join(10)
    return {"lock_wait_ms": metric("time", "ms", ms(out["lock_wait_ms"]),
                                   note=f"sweep() + list_sessions() while answer() holds the engine lock in a "
                                        f"{LOCK_SLEEP_S:g} s router call"),
            "list_only_wait_ms": metric("time", "ms", ms(out["list_only_wait_ms"]),
                                        note="list_sessions() alone during the same router call (it takes no lock)")}


def bench_icm(repeats: int) -> dict:
    spec = importlib.util.spec_from_file_location("bench_icm_check", ROOT / "tools" / "icm_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    times, code = [], None
    for _ in range(repeats):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            started = time.perf_counter()
            code = module.main(["--root", str(ROOT)])
            times.append(time.perf_counter() - started)
    return {"icm_check_ms": metric("time", "ms", ms(statistics.median(times)), note=f"median of {repeats}, exit {code}")}


def count_tests() -> dict:
    """Test cases per suite, by discovery only. Each suite in its own process so module names cannot collide."""
    def one(key: str, folder: str, pattern: str):
        done = subprocess.run([sys.executable, "-B", "-c", COUNT_SCRIPT, folder, pattern], cwd=ROOT,
                              capture_output=True, text=True, timeout=300)
        try:
            data = json.loads(done.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            return key, metric("count", "tests", None, error=(done.stderr or done.stdout).strip()[-300:])
        extra = {"import_errors": data["import_errors"]} if data["import_errors"] else {}
        return key, metric("count", "tests", data["count"], suite=f"{folder}/{pattern}", **extra)

    results: dict = {}
    threads = [threading.Thread(target=lambda k=k, f=f, p=p: results.__setitem__(k, one(k, f, p)[1]))
               for k, (f, p) in TEST_SUITES.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    out = {key: results[key] for key in TEST_SUITES}
    node = sorted((ROOT / "upstream" / "web" / "src" / "sprintforge").glob("*.test.js"))
    out["tests.node_files"] = metric("count", "files", len(node), suite="upstream/web/src/sprintforge/*.test.js")
    return out


def bench_bundle(folder: Path | None) -> tuple[dict, str | None]:
    if folder is None:
        return {}, "no --bundle-dir given"
    assets = folder / "assets"
    if not assets.is_dir():
        return {}, f"{folder} has no assets/ folder (run the frontend build first)"
    out, totals = {}, {}
    for file in sorted(assets.iterdir()):
        if file.suffix not in (".js", ".css"):
            continue
        match = VITE_HASH.match(file.name)
        name = f"{match['name']}.{match['ext']}" if match else file.name
        data = file.read_bytes()
        packed = len(gzip.compress(data, compresslevel=6, mtime=0))   # zlib's default level, as Vite reports
        for part, value in (("raw", len(data)), ("gzip", packed)):
            key = f"bundle.{name}.{part}"
            previous = out.get(key, {}).get("value", 0)
            out[key] = metric("bytes", "bytes", previous + value)
            totals[f"bundle.total_{file.suffix[1:]}.{part}"] = totals.get(f"bundle.total_{file.suffix[1:]}.{part}", 0) + value
    out.update({key: metric("bytes", "bytes", value) for key, value in totals.items()})
    return out, None


# ------------------------------------------------------------------------------------------------ main
def run(out_path: Path, bundle_dir: Path | None, quick: bool, label: str,
        sweep_sizes: tuple[int, ...] = DEFAULT_SWEEP_SIZES) -> dict:
    for name in ("SF_DATA_DIR", "SF_CLIPS_DIR", "SF_PROFILE"):  # every path below is a temporary folder
        os.environ.pop(name, None)
    sys.path.insert(0, str(CONTROLLER))
    started = time.perf_counter()
    repeats = {"rules": 50 if quick else 500, "migrate": 3 if quick else 10, "save": 10 if quick else 50,
               "sweep": 1 if quick else 5, "icm": 1 if quick else 3}
    metrics: dict = {}
    notes: dict = {}
    sections: dict = {}                     # seconds per step, to keep --quick under 30 s
    with tempfile.TemporaryDirectory(prefix="sf-bench-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        steps = (("tests", count_tests), ("quick_rules", lambda: bench_quick_rules(repeats["rules"])),
                 ("migrate", lambda: bench_migrate(folder, repeats["migrate"])[0]),
                 ("save_attempt", lambda: bench_save_attempt(folder, repeats["save"])),
                 ("sweep", lambda: bench_sweep(folder, sweep_sizes, repeats["sweep"])),
                 ("lock_wait", lambda: bench_lock_wait(folder)), ("icm_check", lambda: bench_icm(repeats["icm"])))
        for name, step in steps:
            began = time.perf_counter()
            metrics.update(step())
            sections[name] = round(time.perf_counter() - began, 2)
    bundle, reason = bench_bundle(bundle_dir)
    metrics.update(bundle)
    if reason:
        notes["bundle"] = f"not measured: {reason}"
    seconds = round(time.perf_counter() - started, 2)
    result = {
        "schema": SCHEMA_VERSION,
        "meta": {"label": label, "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "quick": quick, "repeats": repeats, "git": git_rev(), "machine": machine(),
                 "bundle_dir": (bundle_dir.relative_to(ROOT).as_posix() if bundle_dir.is_relative_to(ROOT)
                                else str(bundle_dir)) if bundle_dir else None,
                 "seconds": seconds, "step_seconds": sections, "sweep_sizes": list(sweep_sizes),
                 **({"budget_s": QUICK_BUDGET_S, "over_budget": seconds > QUICK_BUDGET_S} if quick else {})},
        "metrics": dict(sorted(metrics.items())),
        "notes": notes,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def sweep_sizes_arg(text: str) -> tuple[int, ...]:
    try:
        sizes = tuple(sorted({int(part) for part in text.split(",") if part.strip()}))
    except ValueError:
        sizes = ()
    if not sizes or sizes[0] < 3:          # three of the saved sessions are the active ones
        raise argparse.ArgumentTypeError("give sizes of at least 3, separated by commas, such as 20,40")
    return sizes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SprintForge benchmarks that need no GPU, Ollama or models.")
    parser.add_argument("--out", required=True, type=Path, help="JSON file to write (runtime/bench.json, say)")
    parser.add_argument("--bundle-dir", type=Path, help="built frontend folder, normally upstream/web/dist")
    parser.add_argument("--quick", action="store_true", help="fewer repetitions, same metric keys (CI)")
    parser.add_argument("--label", choices=("laptop", "runner", "server"), default=default_label(),
                        help="where this ran (default: runner under CI, else laptop)")
    parser.add_argument("--sweep-sizes", type=sweep_sizes_arg, default=DEFAULT_SWEEP_SIZES, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    bundle = args.bundle_dir
    if bundle is not None and not bundle.is_absolute():
        bundle = (Path.cwd() / bundle).resolve()
    result = run(args.out, bundle, args.quick, args.label, args.sweep_sizes)
    missing = [key for key, entry in result["metrics"].items() if entry["value"] is None]
    print(f"Wrote {len(result['metrics'])} metrics to {args.out} in {result['meta']['seconds']} s "
          f"({result['meta']['label']}, {'quick' if args.quick else 'full'}).")
    for key in missing:
        print(f"  no value: {key} ({result['metrics'][key].get('error', 'unknown')})")
    for key, note in result["notes"].items():
        print(f"  {key}: {note}")
    if result["meta"].get("over_budget"):
        print(f"WARN: --quick took {result['meta']['seconds']} s, over the {QUICK_BUDGET_S} s budget "
              f"(steps: {result['meta']['step_seconds']}). Time only warns; rerun on an idle machine to compare.")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
