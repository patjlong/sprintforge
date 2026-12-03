"""Tests for the benchmark tools: tools/turn_stages.py on the invented fixture log, tools/bench_check.py on synthetic
baselines and one --quick run of tools/bench_ci.py. Invented data only; nothing under runtime/ is touched."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "benchmarks" / "fixtures" / "session-log-sample.jsonl"
REPEATS = REPO / "benchmarks" / "fixtures" / "session-log-repeats.jsonl"
COHORTS = REPO / "benchmarks" / "fixtures" / "session-log-cohorts.jsonl"
MIDFLIGHT = REPO / "benchmarks" / "fixtures" / "session-log-midflight.jsonl"


def load(name):
    spec = importlib.util.spec_from_file_location(f"sprintforge_{name}", REPO / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


turn_stages = load("turn_stages")
bench_check = load("bench_check")
bench_ci = load("bench_ci")

EXPECTED_TABLE = """\
Completed spoken turns (ranked):

| Session | Turn | Format | Outcome | Silence wait (config, not measured) | Upload+STT | Backend check | Route (model) | Act | Save | Controller remainder | Total |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ...0e0e0e0e | old-1 | old | partial | 2000 | 2600 | - | - | 1850 | - | - | - |
| ...0e0e0e0e | old-2 | old | answered | 2000 | 2000 | - | - | 100 | - | - | - |
| ...0f0f0f0f | 4 | new | answered | 2000 | 1850 | 2 | 2100 | 1545 | 30 | 15 | 5660 |
| ...0f0f0f0f | 7 | new | answered | 2000 | 2300 | 1 | 1900 | 115 | 25 | 9 | 4370 |

Per-stage medians, completed spoken turns only (n = 4, ms):

| Stage | Median |
|---|---:|
| Silence wait (config, not measured) | 2000 |
| Upload+STT | 2150 |
| Backend check | 2 |
| Route (model) | 2000 |
| Act | 830 |
| Save | 28 |
| Controller remainder | 12 |
| Total | 5015 |

Two biggest stages: Upload+STT, Route (model)
Rows by cohort: spoken 4, nothing_heard 1, untimed 1
TTS events left out of the ranking (no session and turn to tie them to a turn): 3

Not ranked (typed, replayed, stale, draft, error, nothing heard, timed out, untimed):

| Session | Turn | Format | Cohort | Outcome | Silence wait (config, not measured) | Upload+STT | Backend check | Route (model) | Act | Save | Controller remainder | Total |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ...0f0f0f0f | 9 | new | nothing_heard | nothing_heard | 2000 | 850 | - | - | - | - | 12 | 900 |
| ...0f0f0f0f | 11 | new | untimed | skip | 2000 | - | 1 | 0 | 70 | 20 | - | - |

Note: Only completed spoken turns (outcome answered) are ranked; typed, replayed, stale, draft, error, nothing heard, timed out and untimed rows are listed apart.
Note: Silence wait is the configured 2000 ms endSilenceMs, not a measurement, and is not ranked.
Note: Act is generate + clip_played + tts; tts runs on the backend thread and may finish after the handler, so the columns need not add up to Total. A tts event without a session and turn is left out, so Act holds no examiner speech until the gateway tags tts events.
Note: Avatar rendering and video to the browser are not logged server-side, so they are not in this table."""


REPEATS_TABLE = """\
Completed spoken turns (ranked):

| Session | Turn | Format | Outcome | Silence wait (config, not measured) | Upload+STT | Backend check | Route (model) | Act | Save | Controller remainder | Total |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ...0a0a0a0a | 3 | new | answered | 2000 | 1950 | 2 | 1100 | 1200 | 28 | 20 | 4400 |"""


class TurnStagesTests(unittest.TestCase):
    def run_tool(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = turn_stages.main([*map(str, args)])
        return code, out.getvalue().rstrip("\n")

    def test_the_fixture_gives_the_exact_table(self):
        code, text = self.run_tool(FIXTURE)
        self.assertEqual(code, 0)
        self.assertEqual(text, EXPECTED_TABLE)

    def test_json_matches_the_table(self):
        code, text = self.run_tool(FIXTURE, "--format", "json")
        self.assertEqual(code, 0)
        result = json.loads(text)
        self.assertEqual(result["two_biggest"], ["Upload+STT", "Route (model)"])
        self.assertEqual([row["turn"] for row in result["turns"]], ["old-1", "old-2", 4, 7, 9, 11])
        self.assertEqual([row["cohort"] for row in result["turns"]],
                         ["spoken", "spoken", "spoken", "spoken", "nothing_heard", "untimed"])
        self.assertEqual((result["ranked_turns"], result["tts_left_out"], result["unplaced_events"]), (4, 3, 0))
        turn4 = result["turns"][2]
        # the tts at 14:01:09.2 names no session, so it is left out of turn 4's Act (generate 1500 + clip 45)
        self.assertEqual((turn4["act"], turn4["remainder"], turn4["total"]), (1545, 15, 5660))

    def test_an_old_log_alone_still_ranks_two_stages(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "old.jsonl"
            lines = [line for line in FIXTURE.read_text(encoding="utf-8").splitlines() if '"turn"' not in line]
            old.write_text("\n".join(lines) + "\n", encoding="utf-8")
            code, text = self.run_tool(old)
        self.assertEqual(code, 0)
        self.assertIn("Two biggest stages: Upload+STT, Act", text)   # the tts events name no session: left out
        self.assertIn("Rows by cohort: spoken 2", text)
        self.assertNotIn("| new |", text)

    def test_repeated_turn_numbers_keep_one_row_per_turn_timing(self):
        # A nothing_heard answer and a draft return before a turn is saved, so the retry and the redo log the same
        # turn number again. The interview_turn of the turn-3 answer says 4, the number of the drafts after it.
        code, text = self.run_tool(REPEATS)
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith(REPEATS_TABLE + "\n\n"), text)
        self.assertIn("Two biggest stages: Upload+STT, Act", text)
        self.assertIn("Rows by cohort: spoken 1, draft 2, nothing_heard 1, untimed 1", text)
        result = self.json_result(REPEATS)
        self.assertEqual([(row["turn"], row["cohort"]) for row in result["turns"]],
                         [(3, "nothing_heard"), (3, "spoken"), (4, "draft"), (4, "draft"), (6, "untimed")])

    def json_result(self, path):
        code, text = self.run_tool(path, "--format", "json")
        self.assertEqual(code, 0)
        return json.loads(text)

    def write_log(self, folder, lines):
        path = Path(folder) / "log.jsonl"
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        return path

    def test_only_completed_spoken_turns_are_ranked(self):
        # The cohort fixture mixes a typed answer (bytes 0, no answer_kind), a typed answer with answer_kind, a draft
        # and its submission, a stale upload, a replay with and without the new outcome, an error and three
        # completed spoken turns. Only the three spoken turns go into the medians.
        result = self.json_result(COHORTS)
        ranked = [(row["session"][-4:], row["turn"]) for row in result["turns"] if row["ranked"]]
        self.assertEqual(ranked, [("1a1a", 1), ("1a1a", 2), ("2b2b", 2)])
        self.assertEqual(result["ranked_turns"], 3)
        self.assertEqual(result["cohorts"], {"spoken": 3, "typed": 2, "replayed": 2, "stale": 1, "draft": 1,
                                             "error": 1, "untimed": 1})
        median = result["medians"]
        self.assertEqual((median["upload_stt"], median["backend_check"], median["route"], median["act"],
                          median["save"], median["remainder"], median["total"]), (2200, 2, 1300, 80, 20, 23, 3700))
        self.assertEqual(result["two_biggest"], ["Upload+STT", "Route (model)"])

    def test_a_typed_answer_with_bytes_zero_is_not_a_spoken_turn(self):
        # The council's reproduction: one spoken turn (asr_ms 3000) and two typed answers, which write turn_timing
        # with bytes 0 and asr_ms 0. They used to give an Upload+STT median of 0.
        s = "20261124-170000-3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c"
        def timing(at, turn, size, asr, engine, total):
            return {"time": f"2026-11-24T17:00:{at}+00:00", "kind": "turn_timing", "session": s, "turn": turn,
                    "bytes": size, "asr_ms": asr, "engine_ms": engine, "total_ms": total, "outcome": "answered"}
        def answer(at, turn, route):
            return {"time": f"2026-11-24T17:00:{at}+00:00", "kind": "interview_turn", "session": s, "turn": turn,
                    "label": "answered", "lock_wait_ms": 0, "check_ms": 1, "route_ms": route, "act_ms": 20,
                    "save_ms": 10}
        lines = [answer("04.900000", 2, 900), timing("05.000000", 1, 160000, 3000, 940, 3950),
                 answer("20.900000", 3, 950), timing("21.000000", 2, 0, 0, 990, 1000),
                 answer("40.900000", 4, 1000), timing("41.000000", 3, 0, 0, 1040, 1050)]
        with tempfile.TemporaryDirectory() as folder:
            result = self.json_result(self.write_log(folder, lines))
        self.assertEqual([row["cohort"] for row in result["turns"]], ["spoken", "typed", "typed"])
        self.assertEqual(result["medians"]["upload_stt"], 3000)
        self.assertEqual(result["two_biggest"], ["Upload+STT", "Route (model)"])

    def test_a_tts_event_without_a_session_is_left_out(self):
        # The untagged tts at 16:00:04 would have joined session B's typed answer (the latest turn that started
        # before it). It is counted instead, and the tts that names session A and turn 1 joins that turn's Act.
        result = self.json_result(COHORTS)
        rows = {(row["session"][-4:], row["turn"], row["cohort"]): row for row in result["turns"]}
        self.assertIsNone(rows[("2b2b", 1, "typed")]["act"])
        self.assertEqual(rows[("1a1a", 1, "spoken")]["act"], 2900)            # generate 900 + tts 2.0 s
        self.assertEqual(result["tts_left_out"], 1)
        code, text = self.run_tool(COHORTS)
        self.assertIn("TTS events left out of the ranking (no session and turn to tie them to a turn): 1", text)
        self.assertIn("Not ranked", text)

    def test_replays_are_told_apart_with_and_without_the_new_outcome(self):
        result = self.json_result(COHORTS)
        replays = [(row["session"][-4:], row["outcome"]) for row in result["turns"] if row["cohort"] == "replayed"]
        self.assertEqual(replays, [("1a1a", "replayed"), ("2b2b", "answered")])   # the second: asr 0 and engine 0
        stale = [row["outcome"] for row in result["turns"] if row["cohort"] == "stale"]
        self.assertEqual(stale, ["stale_turn"])

    def test_a_submission_id_picks_the_upload_an_event_belongs_to(self):
        # A retry sent while the first upload was still running: two windows of the same session and turn overlap.
        # Each asr and interview_turn names its submission, so it goes to that upload and not the later one.
        s = "20261124-180000-4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d"
        def at(sec):
            return f"2026-11-24T18:00:{sec}+00:00"
        lines = [
            {"time": at("02.000000"), "kind": "asr", "seconds": 1.5, "session": s, "turn": 1, "submission_id": "x1"},
            {"time": at("02.500000"), "kind": "asr", "seconds": 1.9, "session": s, "turn": 1, "submission_id": "x2"},
            {"time": at("03.000000"), "kind": "interview_turn", "session": s, "turn": 2, "label": "answered",
             "lock_wait_ms": 0, "check_ms": 1, "route_ms": 700, "act_ms": 10, "save_ms": 10, "submission_id": "x1"},
            {"time": at("03.100000"), "kind": "turn_timing", "session": s, "turn": 1, "bytes": 100000, "asr_ms": 1600,
             "engine_ms": 730, "total_ms": 2600, "outcome": "answered", "answer_kind": "spoken", "submission_id": "x1"},
            {"time": at("03.200000"), "kind": "turn_timing", "session": s, "turn": 1, "bytes": 110000, "asr_ms": 2000,
             "engine_ms": 0, "total_ms": 2400, "outcome": "stale_turn", "answer_kind": "spoken", "submission_id": "x2"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            result = self.json_result(self.write_log(folder, lines))
        first, second = result["turns"]
        self.assertEqual((first["cohort"], first["route"], first["upload_stt"]), ("spoken", 700, 1600))
        self.assertEqual((second["cohort"], second["route"]), ("stale", None))
        self.assertEqual(result["unplaced_events"], 0)

    def test_a_retry_sent_before_the_first_upload_was_saved_is_not_a_second_spoken_turn(self):
        # A reply lost mid-flight: the retry gets the same turn number, runs STT, waits on the engine lock, and
        # answer() hands back the saved result. Both log outcome answered with asr_ms and engine_ms above 0. Only
        # the upload that got the interview_turn is a spoken turn; the other is an inferred replay.
        result = self.json_result(MIDFLIGHT)
        self.assertEqual(result["ranked_turns"], 1)
        self.assertEqual(result["cohorts"], {"spoken": 1, "replayed": 1})
        original, retry = result["turns"]
        self.assertEqual((original["cohort"], original["route"], original["backend_check"], original["save"],
                          original["remainder"], original["total"]), ("spoken", 2200, 3, 20, 177, 5000))
        self.assertEqual((retry["cohort"], retry["outcome"], retry["route"], retry["remainder"], retry["total"]),
                         ("replayed", "answered", None, 2200, 4600))
        code, text = self.run_tool(MIDFLIGHT)
        self.assertIn("Rows by cohort: spoken 1, replayed 1", text)

    def test_a_follow_up_inside_both_windows_stays_with_the_upload_that_was_saved(self):
        # The retry's answer() returns the saved result, so it writes no generate or clip_played of its own.
        s = "20991231-090000-5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e"
        def at(sec):
            return f"2099-12-31T09:00:{sec}"
        def timing(sec, asr, engine, total):
            return {"time": at(sec), "kind": "turn_timing", "session": s, "turn": 2, "bytes": 40000, "asr_ms": asr,
                    "engine_ms": engine, "total_ms": total, "outcome": "answered"}
        lines = [
            {"time": at("03.000000"), "kind": "generate", "session": s, "turn": 2, "ms": 600},
            {"time": at("03.900000"), "kind": "interview_turn", "session": s, "turn": 3, "label": "partial",
             "lock_wait_ms": 0, "check_ms": 2, "route_ms": 900, "act_ms": 620, "save_ms": 15},
            timing("04.000000", 1500, 2000, 4000), timing("04.800000", 1400, 1100, 4100),
        ]
        with tempfile.TemporaryDirectory() as folder:
            result = self.json_result(self.write_log(folder, lines))
        first, second = result["turns"]
        self.assertEqual((first["cohort"], first["act"], first["route"]), ("spoken", 600, 900))
        self.assertEqual((second["cohort"], second["act"]), ("replayed", None))

    def test_repeated_answered_rows_without_an_interview_turn_keep_the_first_to_finish(self):
        s = "20991231-100000-6f6f6f6f6f6f6f6f6f6f6f6f6f6f6f6f"
        lines = [{"time": f"2099-12-31T10:00:0{sec}", "kind": "turn_timing", "session": s, "turn": 1, "bytes": 9000,
                  "asr_ms": 900, "engine_ms": engine, "total_ms": 2000, "outcome": "answered"}
                 for sec, engine in ((3, 800), (4, 700))]
        with tempfile.TemporaryDirectory() as folder:
            result = self.json_result(self.write_log(folder, lines))
        self.assertEqual([row["cohort"] for row in result["turns"]], ["spoken", "replayed"])

    def test_a_missing_log_is_an_error(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(turn_stages.main([str(REPO / "no-such-log.jsonl")]), 2)


def synthetic():
    def m(kind, value, unit, **extra):
        return {"kind": kind, "unit": unit, "value": value, **extra}
    return {"schema": 1, "meta": {"label": "laptop", "date": "2026-11-24T00:00:00+00:00", "git": {"short": "abc1234"},
                                  "machine": {"platform": "invented"}},
            "metrics": {"tests.team": m("count", 52, "tests"), "schema.tables": m("count", 22, "tables", rule="schema"),
                        "schema.user_version": m("count", 4, "version", rule="schema"),
                        "schema.migration_files": m("count", 4, "files"),
                        "bundle.app.js.raw": m("bytes", 1000, "bytes"), "sweep_ms.n100": m("time", 10.0, "ms")}}


class BenchCheckTests(unittest.TestCase):
    def results(self, current, baseline=None):
        rows = bench_check.compare(baseline or synthetic(), current)
        return {row["metric"]: row["result"] for row in rows}, bench_check.overall(rows)

    def changed(self, **values):
        current = synthetic()
        for key, value in values.items():
            key = key.replace("__", ".")
            if value is None:
                current["metrics"].pop(key)
            else:
                current["metrics"][key]["value"] = value
        return current

    def test_identical_runs_pass(self):
        results, overall = self.results(synthetic())
        self.assertEqual(set(results.values()), {"OK"})
        self.assertEqual(overall, "PASS")

    def test_counts_fail_when_they_fall_or_go_missing_and_note_when_they_rise(self):
        results, overall = self.results(self.changed(tests__team=51))
        self.assertEqual((results["tests.team"], overall), ("FAIL", "FAIL"))
        self.assertEqual(self.results(self.changed(tests__team=None))[0]["tests.team"], "FAIL")
        results, overall = self.results(self.changed(tests__team=60))
        self.assertEqual((results["tests.team"], overall), ("NOTE", "PASS"))

    def test_a_suite_with_import_errors_fails_even_when_its_count_holds(self):
        current = synthetic()
        current["metrics"]["tests.team"]["import_errors"] = 1    # a failed import still counts as one test case
        results, overall = self.results(current)
        self.assertEqual((results["tests.team"], overall), ("FAIL", "FAIL"))

    def test_schema_changes_fail_unless_a_migration_was_added(self):
        results, overall = self.results(self.changed(schema__tables=23, schema__user_version=5))
        self.assertEqual((results["schema.tables"], results["schema.user_version"], overall), ("FAIL", "FAIL", "FAIL"))
        results, overall = self.results(self.changed(schema__tables=23, schema__user_version=5, schema__migration_files=5))
        self.assertEqual((results["schema.tables"], results["schema.migration_files"], overall), ("NOTE", "NOTE", "PASS"))
        self.assertEqual(self.results(self.changed(schema__tables=21))[0]["schema.tables"], "FAIL")

    def test_bytes_fail_only_above_ten_percent(self):
        self.assertEqual(self.results(self.changed(bundle__app__js__raw=1110))[0]["bundle.app.js.raw"], "FAIL")
        self.assertEqual(self.results(self.changed(bundle__app__js__raw=1090))[0]["bundle.app.js.raw"], "OK")
        self.assertEqual(self.results(self.changed(bundle__app__js__raw=800))[0]["bundle.app.js.raw"], "NOTE")
        results, overall = self.results(self.changed(bundle__app__js__raw=None))   # no --bundle-dir in this run
        self.assertEqual((results["bundle.app.js.raw"], overall), ("SKIP", "PASS"))

    def test_time_only_warns(self):
        results, overall = self.results(self.changed(sweep_ms__n100=30.0))
        self.assertEqual((results["sweep_ms.n100"], overall), ("WARN", "WARN"))
        self.assertEqual(self.results(self.changed(sweep_ms__n100=15.0))[0]["sweep_ms.n100"], "OK")
        self.assertEqual(self.results(self.changed(sweep_ms__n100=None))[0]["sweep_ms.n100"], "SKIP")

    def test_command_line_exit_codes_json_and_update(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            baseline, current, report = folder / "baseline.json", folder / "current.json", folder / "check.json"
            baseline.write_text(json.dumps(synthetic()), encoding="utf-8")

            def check(data, *extra):
                current.write_text(json.dumps(data), encoding="utf-8")
                with redirect_stdout(io.StringIO()) as out:
                    code = bench_check.main(["--baseline", str(baseline), "--current", str(current),
                                             "--json-out", str(report), *extra])
                return code, out.getvalue()

            code, text = check(self.changed(sweep_ms__n100=30.0))
            self.assertEqual(code, 0)
            self.assertIn("| sweep_ms.n100 | time | 10 ms | 30 ms | WARN |", text)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["result"], "WARN")
            self.assertEqual(check(self.changed(bundle__app__js__raw=1110))[0], 1)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["result"], "FAIL")
            self.assertEqual(check(self.changed(tests__team=60), "--update")[0], 0)
            self.assertEqual(json.loads(baseline.read_text(encoding="utf-8"))["metrics"]["tests.team"]["value"], 60)


class BenchCiQuickTests(unittest.TestCase):
    """One --quick run with smaller sweeps (20 and 40 sessions instead of 100 and 1000), so the team suite does not
    write and first-read 1000 files. No wall-clock assertion here: the time depends on the machine's load, so it is
    recorded in meta.seconds and only warned about. Set SF_BENCH_TIME_BUDGET_S to also assert a budget locally."""
    SWEEP = (20, 40)
    EXPECTED = {
        "quick_rules_us", "db_migrate_ms", "icm_check_ms", "lock_wait_ms", "list_only_wait_ms",
        "save_attempt_ms.n5.median", "save_attempt_ms.n5.p95", "save_attempt_ms.n20.median", "save_attempt_ms.n20.p95",
        "save_attempt_ms.n60.median", "save_attempt_ms.n60.p95", "sweep_ms.n100", "sweep_ms.n1000",
        "tests.team", "tests.controller", "tests.controller_tests", "tests.deploy", "tests.node_files",
        "schema.tables", "schema.user_version", "schema.migration_files",
        "bundle.app.js.raw", "bundle.app.js.gzip", "bundle.style.css.raw", "bundle.style.css.gzip",
        "bundle.total_js.raw", "bundle.total_js.gzip", "bundle.total_css.raw", "bundle.total_css.gzip",
    }

    def test_the_ci_sweep_sizes_are_the_baseline_keys(self):
        self.assertEqual(bench_ci.DEFAULT_SWEEP_SIZES, (100, 1000))
        self.assertEqual(bench_ci.QUICK_BUDGET_S, 30)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            bench_ci.main(["--out", "unused.json", "--sweep-sizes", "2"])

    def test_quick_mode_emits_every_metric(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            assets = folder / "dist" / "assets"
            assets.mkdir(parents=True)
            (assets / "app-AbC_12-x.js").write_bytes(b"console.log('invented');\n" * 50)
            (assets / "style-12345678.css").write_bytes(b"body{color:#000}\n" * 20)
            out = folder / "bench.json"
            started = time.perf_counter()
            done = subprocess.run([sys.executable, "-B", str(REPO / "tools" / "bench_ci.py"), "--quick", "--out", str(out),
                                   "--bundle-dir", str(folder / "dist"), "--sweep-sizes", "20,40"],
                                  cwd=REPO, capture_output=True, text=True, timeout=600)
            seconds = time.perf_counter() - started
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            result = json.loads(out.read_text(encoding="utf-8"))
        budget = os.environ.get("SF_BENCH_TIME_BUDGET_S", "").strip()
        if budget:                                          # opt-in only; never set in CI
            self.assertLess(seconds, float(budget), result["meta"].get("step_seconds"))
        sweep = {f"sweep_ms.n{size}" for size in self.SWEEP}
        self.assertEqual(set(result["metrics"]), self.EXPECTED - {"sweep_ms.n100", "sweep_ms.n1000"} | sweep)
        for key, entry in result["metrics"].items():
            self.assertIn(entry["kind"], ("time", "count", "bytes"), key)
            self.assertIsNotNone(entry["value"], key)
        self.assertEqual((result["metrics"]["schema.tables"]["value"], result["metrics"]["schema.user_version"]["value"]),
                         (22, 4))
        self.assertEqual(result["metrics"]["bundle.app.js.raw"]["value"], len("console.log('invented');\n") * 50)
        meta = result["meta"]
        self.assertTrue(meta["quick"])
        self.assertEqual(meta["sweep_sizes"], list(self.SWEEP))
        self.assertIsInstance(meta["seconds"], (int, float))
        self.assertEqual(meta["budget_s"], 30)
        self.assertEqual(meta["over_budget"], meta["seconds"] > 30)
        for field in ("label", "date", "git", "machine"):
            self.assertIn(field, meta)
        self.assertIn("python", meta["machine"])
        self.assertIn("cpu_count", meta["machine"])


if __name__ == "__main__":
    unittest.main()
