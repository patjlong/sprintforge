# Benchmarks

Owner: TO ASSIGN

## Which numbers count

**The class server numbers in [server/README.md](server/README.md) are the reference baseline.** SprintForge runs
on the Room 2011 class server, so whether it got faster or smoother is decided there. That folder holds the server
runs ([server/history.jsonl](server/history.jsonl)), the machine ([server/hardware.json](server/hardware.json)) and
the tool that imports and summarizes them ([tools/server_bench.py](../tools/server_bench.py)).

The laptop and CI numbers in [baseline.json](baseline.json) only guard against regressions: `tools/bench_check.py`
fails a pull request when a test count or the schema drops or the web bundle grows, in code paths that run
anywhere. They are not server performance and must never be quoted as such.

## This folder

This folder holds the numbers SprintForge can measure on a laptop or a CI runner without a GPU, Ollama or model
files, and the tools that compare a new run with them. Every number below says where it came from:

- **laptop**: measured on a developer's Windows laptop. The date and machine are in the file.
- **runner**: measured on a GitHub Actions runner (only after the CI bench job from the review workflow runs).
- **server**: measured on the Room 2011 Ubuntu box. Those are only in [server/](server/README.md) (server
  self-tests); nothing else in this folder is a server number.
- **inferred**: worked out from source or from other numbers, not measured.

| File | What it is |
|---|---|
| [baseline.json](baseline.json) | The committed baseline: 33 metrics from `tools/bench_ci.py` (full mode, with the box frontend build), label `laptop`, 2026-11-24, rev `764ae09` |
| [laptop/README.md](laptop/README.md) | Manual CPU-laptop results (speech, models, router eval) and how to rerun them |
| [fixtures/session-log-sample.jsonl](fixtures/session-log-sample.jsonl) | An invented gateway event log in the old and the new format, for `tools/turn_stages.py` and its test |
| [fixtures/session-log-repeats.jsonl](fixtures/session-log-repeats.jsonl) | An invented new-format log where turn numbers repeat (a `nothing_heard` retry, then a draft and its redo), for the same test |
| [fixtures/session-log-cohorts.jsonl](fixtures/session-log-cohorts.jsonl) | An invented log with two sessions at once: completed spoken turns, typed answers with and without `answer_kind`, a draft and its submission, a stale upload, replays with and without the `replayed` outcome, an error, a `tts` event that names its turn and one that names nothing, for the same test |
| [fixtures/session-log-midflight.jsonl](fixtures/session-log-midflight.jsonl) | An invented log where a retry of a lost reply arrived before the first upload was saved: both log `answered` with STT and engine time, and only the one that got the `interview_turn` is ranked, for the same test |
| `benchmarks/results/endpoint-replay.json` | Owned by the turn-timing package (F): the speech-gate replay. Not written by these tools |

## Starting point (test counts before this package)

Observed on the implementer's laptop on 2026-11-24 by running the suites (label: laptop, reported by the lead and
not re-run here except where stated):

| Suite | Tests run |
|---|---:|
| `tests/test_team*.py` | 52 |
| `controller/test_*.py` | 322 |
| `controller/tests/test_*.py` | 602 |
| `deploy/ubuntu/tests/test_*.py` | 426 |

`bench_ci.py` counts what `unittest` discovers, without running anything. On the same day it found 52, 322, 602 and
429 before this package's tests were added (laptop, 2026-11-24). The first baseline recorded `tests.team` = 63. The
current baseline (rev `764ae09`, after every Sprint 4 package and all council fix rounds) records 278, 336, 720 and
429. The deploy suite is the one difference: a full run on this laptop on 2026-11-24 reported
`Ran 426 tests ... OK (skipped=143)` while discovery counts 429. The three extra cases are inferred to be tests in
classes that are skipped as a whole on Windows (unittest reports such a class as one skip). Ubuntu under WSL
discovered the same 429. The checker compares discovery counts with discovery counts, so the difference does not
matter for the check, but do not compare a "Ran N" line with these numbers.

## How to run

Use the gateway or team Python that has `requirements-test.txt` installed (aiohttp and cryptography are imported
when the controller suites are discovered).

```
python tools/bench_ci.py --out runtime/bench.json --bundle-dir upstream/web/dist
python tools/bench_check.py --baseline benchmarks/baseline.json --current runtime/bench.json
```

- `--bundle-dir` is optional. Build the box frontend first (`cd upstream/web`, `npm ci --ignore-scripts`, then
  `CONFIG_FILE=config_poc.yaml VITE_SF_BOX=1 npm run build`). Without it the bundle rows are SKIP.
- `--quick` uses fewer repetitions and gives the same metric keys. CI uses it. It should finish within 30 s. It
  took 14 to 27 s on the laptop on 2026-11-24 (laptop, self-test only), but runs that day with other builds and test
  suites on the same laptop took 61 s and 71 s, almost all of it in the sweep step (the first read of 1000 freshly
  written session files on Windows took about 12 s in a profile, warm sweeps about 0.2 s). So the 30 s budget is not
  a test: `bench_ci.py` records the run time in `meta.seconds`, sets `meta.over_budget` and prints a WARN line when
  `--quick` goes over 30 s, and still exits 0. The bench CI job can read `meta.seconds` to warn.
- The team test (`tests/test_team_bench.py`) runs `--quick` with a hidden test-only `--sweep-sizes 20,40` so it
  does not write and scan 1000 files on every `tools/team.py test` run (about 6 s for the whole bench test file on
  the laptop, 2026-11-24, self-test only). It asserts the metric keys, kinds and values, not the time. Set
  `SF_BENCH_TIME_BUDGET_S=30` to also assert a time budget locally; CI never sets it.
- `--label laptop|runner|server` says where it ran. The default is `runner` when `CI` or `GITHUB_ACTIONS` is set,
  otherwise `laptop`.
- Everything runs in a temporary folder on invented data (JAC card number `000000001`). `runtime/` is only where you
  choose to write the result, and git ignores it.

## What `bench_check.py` does

| Kind | Rule |
|---|---|
| count | FAIL when it falls below the baseline or goes missing (a suite was skipped or stopped being discovered). NOTE when it rises. |
| count, test suite | Also FAIL when the run recorded `import_errors` for the suite. `unittest` counts a module that failed to import as one test, so a suite that stops loading (a missing `aiohttp` on a runner, say) can keep almost the same count. |
| count, schema rule | `schema.tables` and `schema.user_version` FAIL on any change, unless `schema.migration_files` also rose (a new `db/migrations/NNN_*.sql`), which makes it a NOTE. |
| bytes | FAIL above +10 % over the baseline. NOTE when it shrinks more than 10 % or is a new asset. SKIP when the run had no `--bundle-dir`. |
| time | WARN above 2x the baseline. Never FAIL, because laptops and runners are noisy. SKIP when either side has no value. |

It prints a Markdown table and exits 1 on any FAIL, otherwise 0. `--json-out FILE` writes the same rows plus the
overall result (`PASS`, `WARN` or `FAIL`) for the CI summary job.

Checked on 2026-11-24 (laptop, self-test only): the baseline against itself passes, a copy with one fewer controller
test fails, a copy with the shell bundle 11 % larger fails, and a copy with `sweep_ms.n100` tripled warns and exits 0.

### Updating the baseline

`python tools/bench_check.py --baseline benchmarks/baseline.json --current runtime/bench.json --update` copies the
run over the baseline. Do it by hand, in its own commit, and say why in the pull request (new tests, a new
migration, a deliberate bundle change). CI never runs `--update`. Run the full mode (no `--quick`) with
`--bundle-dir` so every metric has a value, and keep the label honest: a laptop run is `laptop`.

## The metrics

Values are from [baseline.json](baseline.json): laptop, 2026-11-24, Windows 11 (10.0.26300), Python 3.12.10,
16 logical CPUs (AMD64 Family 25), rev `764ae09` (the Sprint 4 handover branch after every package and all council
fix rounds were merged), full mode with the box frontend build. It was re-recorded on 2026-11-24 to replace the
baseline from rev `59e9e25`, whose test counts predated the Sprint 4 packages and so made the count gate loose. The
laptop was not fully idle (an editor and background agents were open), so the timings are a rough reference and
nothing more.

| Metric | Kind | Baseline | What it measures |
|---|---|---:|---|
| `quick_rules_us` | time | 272.9 us | The rule step of `InterviewEngine._route` (`interview.QUICK_RULES` plus the empty check) over all 24 replies in `controller/router_eval.json`, median of 500 passes |
| `db_migrate_ms` | time | 12.2 ms | `db.migrate` on a new temporary file (all four migrations), median of 10 |
| **save_attempt_ms.n5/n20/n60.median** | time | 2.0 / 1.9 / 2.0 ms | `store.save_attempt` of one invented attempt with 5, 20 and 60 turns, the upsert each live turn does, 50 runs |
| **save_attempt_ms.n5/n20/n60.p95** | time | 2.2 / 2.0 / 2.2 ms | The same runs, 95th percentile |
| `sweep_ms.n100` | time | 20.2 ms | `InterviewEngine.sweep()` over 100 saved sessions (3 active and fresh, the rest done), median of 5 after one warm-up |
| `sweep_ms.n1000` | time | 132.9 ms | The same over 1000 sessions |
| `lock_wait_ms` | time | 512.2 ms | `sweep()` then `list_sessions()`, which is what `GET /interview/sessions` runs (`do_GET`, the `/interview/sessions` route in gateway.py), while another thread is inside `answer()` with a router call that takes 0.5 s |
| `list_only_wait_ms` | time | 0.4 ms | `list_sessions()` alone during the same router call |
| `icm_check_ms` | time | 115.4 ms | `tools/icm_check.py` over the repository, median of 3 |
| `tests.team` | count | 278 | Test cases discovered in `tests/test_team*.py` |
| `tests.controller` | count | 336 | `controller/test_*.py` |
| `tests.controller_tests` | count | 720 | `controller/tests/test_*.py` |
| `tests.deploy` | count | 429 | `deploy/ubuntu/tests/test_*.py` |
| `tests.node_files` | count | 14 | Files matching `upstream/web/src/sprintforge/*.test.js` |
| `schema.tables` | count, schema | 22 | Tables in a migrated database |
| `schema.user_version` | count, schema | 4 | `PRAGMA user_version` after migrating |
| `schema.migration_files` | count | 4 | Files in `db/migrations/` |
| **bundle.SprintForgeShell.js.raw/.gzip** | bytes | 282,704 / 91,516 | The student and professor shell chunk of the box build |
| **bundle.vendor.js.raw/.gzip** | bytes | 71,784 / 28,437 | The vendor chunk |
| **bundle.index.js.raw/.gzip** | bytes | 2,169 / 1,108 | The entry chunk |
| **bundle.SprintForgeShell.css.raw/.gzip** | bytes | 109,797 / 17,648 | The stylesheet |
| `bundle.total_js.*`, `bundle.total_css.*` | bytes | 356,657 / 121,061 and 109,797 / 17,648 | Sums over all `.js` and `.css` assets |

Notes on reading these:

- **The lock wait is the evidence for the deferred lock refactor.** `list_sessions()` takes no lock, but the
  sessions route calls `sweep()` first, and `sweep()` takes the engine-wide lock that `answer()` holds across the
  router and follow-up model calls (interview.py, `self.lock` set in `InterviewEngine.__init__`, held through `InterviewEngine.answer`). So
  the professor's Sessions list waits as long as the student's model call (about 500 ms with the 0.5 s stub). On the
  box the router call is a real model call, so the wait there is that call's length (inferred, not measured on the
  server). The spec asked for a concurrent `list_sessions()`; the source shows that alone never waits, so both are
  recorded.
- **At the first baseline (rev `59e9e25`) the bundle numbers matched the frontend analysis.** It reported
  SprintForgeShell 278.4 KB (90.4 KB gzip), vendor 71.8 KB and CSS 109.4 KB, and Vite printed 278.30 kB
  (90.35 kB gzip) for that build. Since then the shell chunk grew with the Sprint 4 packages: the current
  baseline (rev `764ae09`) records 280,751 bytes (90,897 gzip), with vendor 71,784 and CSS 109,361 unchanged
  (laptop, 2026-11-24). The gzip column here is Python's zlib at level 6 with no timestamp, so it is a few
  hundred bytes off Vite's figure; compare gzip numbers only with gzip numbers from this tool.
- **Timings swing a lot on Windows.** An earlier `--quick` run on the same laptop on the same day, with other jobs
  running and the session files freshly written, measured `sweep_ms.n1000` at 12,789 ms instead of about 160 ms
  (laptop, 2026-11-24, at the first baseline, rev `59e9e25`; the current baseline, rev `764ae09`, records
  132.4 ms). File scanning on new files is the likely cause (inferred). That is why time only warns.
- **WSL check (against the first baseline, rev `59e9e25`, not re-run for the current one).** The same commands
  ran under Ubuntu 24.04 in WSL on this laptop on 2026-11-24 (Python 3.12.3, a throwaway venv with
  `requirements-test.txt`): the team tests passed (63), every count and every bundle byte matched that baseline, `turn_stages.py` printed the exact expected table (the team test checks it), and
  `bench_check.py` gave one WARN
  (`icm_check_ms`, slow on the `/mnt/c` file system). Git cannot read a Windows worktree from WSL, so that run
  recorded no git rev.

## Per-turn stages: `tools/turn_stages.py`

```
python tools/turn_stages.py path/to/session-log.jsonl [more logs] [--format md|json]
```

It reads the gateway's `session-log.jsonl` and prints the completed spoken turns, the median of each stage over
those turns only, then `Two biggest stages: X, Y`, the number of rows in each cohort, how many `tts` events it left
out, and a second table with every row it did not rank. It reads two formats:

- **New** (the per-turn timing contract from the turn-timing package): one `turn_timing` event per answer handler
  with `session, turn, bytes, asr_ms, engine_ms, total_ms, outcome`. A spoken answer (`answer_audio`) and a typed
  answer (`/interview/answer`, written with `bytes` 0) both write one. `interview_turn` carries `turn`,
  `lock_wait_ms`, `check_ms`, `route_ms`, `act_ms` and `save_ms`; `generate`, `clip_played` and `asr` events carry
  `session` and `turn`. From this PR on (from source: `timed_turn` and the answer handlers in `controller/gateway.py`) `turn_timing` also carries `answer_kind` (`spoken` or `typed`), `submission_id` when the page sent one, and the outcomes `replayed` (a retry answered from the saved result, including one that waited on the engine lock; also a retried upload answered from its held draft, whose `asr_ms` can be above 0, and a timed-out retry of an answer that was already saved) and `stale_turn`. Logs from older releases lack them: there a replay is **inferred** (see the cohort table) and a stale upload is logged as `error`. Every `turn_timing` is its own row, even when its `(session, turn)` repeats: a `nothing_heard` answer, a
  draft, or a retry after a lost reply returns before a turn is saved, so the next upload logs the same turn number
  again. Another event joins a row only when the session matches, the turn number matches, and the
  `submission_id` matches when both name one; among those rows the one whose time window (the `turn_timing` time
  minus `total_ms`, up to the `turn_timing` time) holds it wins, else the nearest within 60 s. `interview_turn` is
  matched by session, submission and time only, because its `turn` is the number of saved turns after the answer,
  not the `turn_timing` number; when two windows hold it, it goes to the upload whose `turn_timing` came nearest at
  or after it. One that no window holds (a submitted draft, or a typed answer in a log from before
  typed answers wrote `turn_timing`) is its own `untimed` row. `tts` events carry no session or turn today (they
  come from the backend's callback thread), so they cannot be tied to a turn: the tool leaves them out of every row
  and prints how many it left out. Until the gateway tags them, Act holds no examiner speech.
- **Old** (logs from before per-turn timing): the events between two `interview_turn` lines belong to the second.
  A row with an `asr` event is spoken, one without is typed. `tts` events are left out here too, and only STT time
  (not the upload) is known.

Which rows are ranked:

| Cohort | Rows | Ranked |
|---|---|---|
| `spoken` | `bytes` above 0 (or `answer_kind` spoken) and outcome `answered`; old format: a row with an `asr` event | yes |
| `typed` | `bytes` 0 (or `answer_kind` typed) | no |
| `replayed` | the outcome `replayed`. In logs from before this PR, **inferred**: a spoken `answered` row with `asr_ms` 0 and `engine_ms` 0 (a retry that came after the save), and every `answered` row that repeats an `answered` session and turn except the one that got the `interview_turn` (or, with none, the first to finish): a retry sent while the first upload was still running, which runs STT and waits on the engine lock | no |
| `stale` | the outcome `stale_turn`. Releases before this PR log `error` for a stale upload, so there it shows up as `error` | no |
| `draft` | outcome `draft`; the later Submit is a separate `untimed` row, so a review-mode turn has no total | no |
| `error`, `nothing_heard`, `timed_out` | those outcomes | no |
| `untimed` | an `interview_turn` with no `turn_timing` | no |

| Column | Source |
|---|---|
| Silence wait | 2000 ms, the hands-free `endSilenceMs` in `upstream/web/src/sprintforge/voiceTurn.js`. Config, not measured, and never ranked |
| Upload+STT | `asr_ms` from `turn_timing`; old logs: the `asr` event's `seconds` |
| Backend check | `check_ms` |
| Route (model) | `route_ms` |
| Act | follow-up `generate` ms + `clip_played` ms + `tts` seconds x 1000, for `tts` events that name the turn |
| Save | `save_ms` |
| Controller remainder | `engine_ms` minus lock wait, check, route, `act_ms` and save |
| Total | `total_ms`, the answer handler's wall time |

Act can include speech that finished after the handler returned, so the columns need not add up to Total. Avatar
rendering and video to the browser are not logged by the server, so they are not in the table.

On the invented sample and cohort fixtures it ranks Upload+STT and Route (model) as the two biggest stages. That is a property of the
invented numbers only. Which two stages are biggest on the box stays **inferred** (the 2 s silence wait plus STT,
and live Kokoro for model-written lines) until this tool runs on real server logs, and Kokoro time only shows up
once the gateway names the session and turn on its `tts` events.

## Manual benchmarks (not in CI)

Each of these is **laptop CPU, needs Ollama or model files**. `router_eval.py` writes no file: with `--json` it
prints its result to stdout. The other three write to their `--output` path, `runtime/` in the examples below (git
ignores it); `smoke_cpu_exam.py` writes `cpu-smoke-results.json` in `runtime/` when `--output` is left out. Results from a dated laptop run are in [laptop/README.md](laptop/README.md).

| Command | What it measures |
|---|---|
| `python controller/router_eval.py --require 19 --json` | The live router's top choice on 24 invented replies, through this machine's Ollama. 19 of 24 is the bar for switching models. Exit 1 below the bar, 2 when Ollama or the model is missing |
| `python controller/benchmark_cpu_models.py --models llama3.2:latest qwen2.5:1.5b --output runtime/model-benchmark.json` | Router and follow-up call times per installed Ollama model on six invented answers |
| `python controller/benchmark_cpu_speech.py --assets-root . --output runtime/speech-benchmark.json` | Kokoro TTS and faster-whisper STT times on a synthetic sentence (needs `models/kokoro/` and the Whisper cache) |
| `python controller/smoke_cpu_exam.py --url http://127.0.0.1:38200 --output runtime/cpu-smoke-results.json` | A two-question exam with synthetic WAV answers against a separately started test gateway |

## Server-only metric

`sprintforge selftest --json PATH` (on the box; `controller/selftest.py`) writes `metrics.turn_latency_s`: one entry
per examiner line, the seconds from the request to the start of the avatar's speech. The first entry is exam start
to the first question, then one entry per examiner line after a typed answer (the self-test types its answers and
never speaks one), so it leaves out endpointing and STT. It needs the backend's aiortc and the running stack, so it
is a **server** number and is not in this folder: `tools/server_bench.py` keeps its median, maximum and count
(`turn_latency_s_median`, `turn_latency_s_max`, `turn_latency_n`) in [server/history.jsonl](server/history.jsonl)
when a run is imported. The rows recorded before 2026-11-24 came from Courier field probes that did not report it,
so they have none of the three.

## Known issues for the register

**Turn-timing fields the latency tool needs (partly closed in this PR, rest open, Owner: TO ASSIGN).** From this
PR on, `turn_timing` carries `answer_kind`, `submission_id` (when the page sent one) and the outcomes `replayed`
(including a retry that waited on the engine lock) and `stale_turn` (from source; laptop tests in
`controller/tests/test_turn_timing.py`, not yet seen in a server log). Still open: the `asr`, `generate`,
`clip_played` and `interview_turn` events do not carry `submission_id`, and `tts` events carry no `session` or
`turn`, so examiner speech stays out of Act. Logs from older releases still need the inference described above
(`benchmarks/fixtures/session-log-midflight.jsonl`, invented).

**Loose count gate in the baseline (closed 2026-11-24).** [baseline.json](baseline.json) was re-recorded at rev `764ae09`, after the Sprint 4 packages and fix rounds were merged, so a falling test count now fails against the current counts.

**`sprintforge bench` is a stub.** `cmd_bench` in `controller/sfctl.py` runs `deploy/ubuntu/bench_client.py`, which
does not exist in the repository, so the command prints "bench client not present yet
(deploy/ubuntu/bench_client.py); nothing was measured" and exits 2 without measuring anything (from source).
`sfctl.py` is release-pinned and was not changed here. For the known-issues register: Owner: TO ASSIGN.
