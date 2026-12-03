"""Tests for tools/server_bench.py and the committed class-server history."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import server_bench as sb  # noqa: E402

LIVE = ('{"schema": 1, "release": "2099.01.01-1", "checks": {"gateway": "passed", "backend": "passed"}, '
        '"media": {"offer_video": "passed", "video_rate": "failed"}, '
        '"metrics": {"fps": 24.5, "frames": 100, "loud_frames": 90, "audio_frames": 200, "first_frame_s": 0.5}, '
        '"passed": false}')
# the shape controller/selftest.py writes with --json (checks are a list, "pass" not "passed"); invented values
SELFTEST = {"schema": 1, "pass": True,
            "checks": [{"name": "edge", "ok": True, "detail": "", "seconds": 0.1},
                       {"name": "typed_answers", "ok": True, "detail": "", "seconds": 9.0},
                       {"name": "video_rate", "ok": False, "detail": "invented", "seconds": 0.0}],
            "metrics": {"first_frame_s": 0.5, "fps": 25.0, "frames": 300, "audio_frames": 400, "loud_frames": 200,
                        "turn_latency_s": [2.0, None, 3.1, 2.8]},
            "frames": [], "warnings": [], "error": None}
ACTIVATE = ('{"steps": [{"output_tail": "GPU now 600 of 16311 MiB in use (whole GPU, all users)\\n"}, '
            '{"output_tail": "profile P2: avatar musetalk, tts kokoro, llm llama3.2:latest\\n  reason: P2 fits: '
            'needs about 12742 MiB of 13798 MiB budget (P0: x)\\n"}]}')


def make_job(root: Path, job_id: str = "abcdef12-0000") -> Path:
    job = root / "somefolder"
    logs = job / "result" / "logs"
    logs.mkdir(parents=True)
    (job / "result" / "result.json").write_text(json.dumps({"job_id": job_id, "outcome": "ok"}), encoding="utf-8")
    (logs / "003-sprintforge_test.txt").write_text('{"fixture_tables": 22, "schema_version": 4}', encoding="utf-8")
    (logs / "005-sprintforge_activate.txt").write_text("exit_code: 0\n--- stdout ---\n" + ACTIVATE, encoding="utf-8")
    (logs / "006-sprintforge_live.txt").write_text("exit_code: 0\n--- stdout ---\n" + LIVE + "\n", encoding="utf-8")
    return job


class ServerBenchTests(unittest.TestCase):
    def test_job_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = sb.finish(sb.record_from_job(make_job(Path(tmp))), date="2099-01-01T12:00")
        self.assertEqual(rec["job"], "abcdef12")
        self.assertEqual(rec["release"], "2099.01.01-1")
        self.assertEqual((rec["checks_passed"], rec["checks_total"]), (3, 4))
        self.assertEqual(rec["fps"], 24.5)
        self.assertEqual(rec["profile"], "P2 avatar=musetalk tts=kokoro llm=llama3.2:latest")
        self.assertEqual((rec["gpu_budget_need_mib"], rec["gpu_budget_mib"]), (12742, 13798))
        self.assertEqual((rec["gpu_used_after_stop_mib"], rec["gpu_total_mib"]), (600, 16311))
        self.assertEqual((rec["db_schema_version"], rec["db_tables"]), (4, 22))
        self.assertFalse(rec["passed"])
        self.assertEqual(set(rec) - set(sb.FIELDS), set())

    def test_import_merges_and_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            job = make_job(tmp)
            out = tmp / "history.jsonl"
            self.assertEqual(sb.main(["import", "--job", str(job), "--out", str(out)]), 0)
            self.assertEqual(sb.main(["import", "--job", str(job), "--out", str(out)]), 0)
            self.assertEqual(len(sb.load_history(out)), 1)
            st = tmp / "st.json"
            st.write_text(LIVE, encoding="utf-8")
            self.assertEqual(sb.main(["import", "--selftest", str(st), "--date", "2099-01-02T09:00", "--out", str(out)]), 0)
            rows = sb.load_history(out)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[-1]["source"], "sprintforge selftest")
            self.assertIn("| 2099.01.01-1 |", sb.summary(rows))

    def test_selftest_json_from_the_controller_is_read(self):
        rec = sb.finish(sb.record_from_selftest(json.loads(json.dumps(SELFTEST))), date="2099-01-03T10:00")
        self.assertEqual((rec["checks_passed"], rec["checks_total"]), (2, 3))
        self.assertIs(rec["passed"], True)
        self.assertEqual(rec["fps"], 25.0)

    def test_turn_latency_is_kept_as_median_max_and_count(self):
        rec = sb.finish(sb.record_from_selftest(json.loads(json.dumps(SELFTEST))), date="2099-01-03T10:00")
        self.assertEqual((rec["turn_latency_s_median"], rec["turn_latency_s_max"], rec["turn_latency_n"]),
                         (2.8, 3.1, 3))                 # the null entry (a turn with no speech) is not counted
        single = {**SELFTEST, "metrics": {**SELFTEST["metrics"], "turn_latency_s": 4.25}}
        rec = sb.finish(sb.record_from_selftest(single), date="2099-01-03T10:00")
        self.assertEqual((rec["turn_latency_s_median"], rec["turn_latency_s_max"], rec["turn_latency_n"]),
                         (4.25, 4.25, 1))
        silent = {**SELFTEST, "metrics": {**SELFTEST["metrics"], "turn_latency_s": [None, None, None]}}
        rec = sb.finish(sb.record_from_selftest(silent), date="2099-01-03T10:00")
        self.assertEqual(rec["turn_latency_n"], 0)
        self.assertNotIn("turn_latency_s_median", rec)
        self.assertNotIn("turn_latency_s_max", rec)
        absent = {**SELFTEST, "metrics": {"fps": 25.0}}  # a run without the metric gets no invented value
        rec = sb.finish(sb.record_from_selftest(absent), date="2099-01-03T10:00")
        self.assertFalse({"turn_latency_s_median", "turn_latency_s_max", "turn_latency_n"} & set(rec))
        self.assertEqual(sb.check_rows([{**rec, "source": "x", "turn_latency_s_max": "slow"}]),
                         ["row 1: turn_latency_s_max is not a number"])

    def test_import_keeps_the_turn_latency_of_a_selftest_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            st, out = tmp / "selftest.json", tmp / "history.jsonl"
            st.write_text(json.dumps(SELFTEST), encoding="utf-8")
            args = ["import", "--selftest", str(st), "--date", "2099-01-03T10:00", "--out", str(out)]
            self.assertEqual(sb.main(args), 2)          # the controller's JSON names no release
            self.assertFalse(out.exists())
            self.assertEqual(sb.main(args + ["--release", "2099.01.03-1"]), 0)
            row, = sb.load_history(out)
            self.assertEqual((row["turn_latency_s_median"], row["turn_latency_n"]), (2.8, 3))
            self.assertIn("| 2.8 / 3.1 (3) |", sb.summary([row]))

    def import_selftest(self, tmp, obj, *extra):
        st, out = tmp / "selftest.json", tmp / "history.jsonl"
        st.write_text(json.dumps(obj, indent=1) + "\n", encoding="utf-8")   # the way selftest.py write_json writes it
        code = sb.main(["import", "--selftest", str(st), "--date", "2099-01-04T11:00", "--out", str(out), *extra])
        return code, (sb.load_history(out) if out.exists() else [])

    def test_import_records_the_release_the_selftest_json_does_not_name(self):
        # controller/selftest.py writes no "release" key, so the row named no release before --release existed.
        with tempfile.TemporaryDirectory() as tmp:
            code, rows = self.import_selftest(Path(tmp), SELFTEST, "--release", "2099.01.04-2")
        self.assertEqual(code, 0)
        self.assertEqual(rows[0]["release"], "2099.01.04-2")
        self.assertIn("| 2099-01-04T11:00 | 2099.01.04-2 | sprintforge selftest |", sb.summary(rows))

    def test_a_release_that_contradicts_the_json_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, rows = self.import_selftest(Path(tmp), {**SELFTEST, "release": "2099.01.04-1"},
                                              "--release", "2099.01.04-2")
        self.assertEqual((code, rows), (2, []))

    def test_the_reason_a_selftest_could_not_run_is_kept(self):
        stopped = {**SELFTEST, "pass": False, "error": "interrupted (Ctrl-C or a stop signal)"}
        with tempfile.TemporaryDirectory() as tmp:
            code, rows = self.import_selftest(Path(tmp), stopped, "--release", "2099.01.04-2")
        self.assertEqual(code, 0)
        self.assertEqual(rows[0]["error"], "interrupted (Ctrl-C or a stop signal)")
        self.assertIs(rows[0]["passed"], False)
        self.assertIn("| could not run: interrupted (Ctrl-C or a stop signal) |", sb.summary(rows))
        rec = sb.finish(sb.record_from_selftest(json.loads(json.dumps(SELFTEST))), date="2099-01-03T10:00")
        self.assertNotIn("error", rec)                  # error null: nothing to keep

    def test_check_rejects_unknown_and_dashes(self):
        rows = [{"date": "x", "source": "y", "label": "z", "secret": 1}, {"date": "x", "source": "a \u2014 b", "label": "z"}]
        problems = sb.check_rows(rows)
        self.assertTrue(any("unknown fields" in p for p in problems))
        self.assertTrue(any("dash" in p for p in problems))

    def test_committed_history_is_valid(self):
        rows = sb.load_history(sb.DEFAULT_HISTORY)
        self.assertGreaterEqual(len(rows), 1, "benchmarks/server/history.jsonl must hold the server baseline")
        self.assertEqual(sb.check_rows(rows), [])
        passing = [r for r in rows if r.get("passed") and "fps" in r]
        self.assertTrue(passing, "at least one passing server run with fps")
        for r in passing:
            self.assertGreaterEqual(r["fps"], 20, f"server run {r.get('job')} below the 20 fps self-test floor")

    def test_committed_hardware(self):
        hw = json.loads((ROOT / "benchmarks" / "server" / "hardware.json").read_text(encoding="utf-8"))
        for key in ("os", "gpu", "gpu_total_mib", "ram_total_mib", "source", "label"):
            self.assertIn(key, hw)


if __name__ == "__main__":
    unittest.main()
