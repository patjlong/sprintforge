# Class server benchmarks (the reference baseline)

SprintForge is built to run on the Room 2011 class server, so **these numbers are the baseline to beat**. Laptop and CI numbers in [`../`](../) only catch regressions in code paths that run anywhere. Whether the system actually gets faster or smoother is decided here.

- Machine: [`hardware.json`](hardware.json) (Ubuntu 26.04.1, NVIDIA RTX PRO 2000 Blackwell 16 GB, about 30 GB RAM, shared by six teams).
- Every run: [`history.jsonl`](history.jsonl), one JSON object per line, oldest first.
- Tool: [`tools/server_bench.py`](../../tools/server_bench.py) (standard library only).

## What these numbers are, and are not

Every row is a **server self-test**. Release kits are carried to the server by the team's Courier (a Raspberry Pi that runs signed jobs over the lab network). The server then runs the field probe, which starts an isolated sample exam with typed answers and measures the avatar media stream. **Nobody watched or listened during these runs.** They prove the services start, the database round trip works and the video stream keeps its rate. They do **not** measure a full spoken turn (silence wait, speech to text, model, voice, avatar). The per-turn timing added in Sprint 4 (`turn_timing` events, `tools/turn_stages.py`) is how the next team should measure that, on this server.

| Field | Meaning |
|---|---|
| `fps` | Average video frame rate the browser side received during the scripted exam. The self-test requires at least 20. |
| `first_frame_s` | Seconds from the WebRTC offer to the first video frame (connection setup, not answer latency). |
| `frames`, `audio_frames`, `loud_frames` | Frames and audio packets received; `loud_frames` are audio frames above the silence threshold (the examiner was audible in the stream). |
| `checks_passed` / `checks_total` | Service, database and media checks in the probe (17 before 2026.11.09-2, 18 after `station_ports` was added). |
| `profile` | The station profile `sfctl start` chose: avatar renderer, voice engine and language model. |
| `gpu_budget_need_mib` / `gpu_budget_mib` | GPU memory the profile needs versus the budget `sfctl` allows on the shared GPU. |
| `db_schema_version`, `db_tables` | SQLite schema version and table count from the database round trip check. |
| `turn_latency_s_median`, `turn_latency_s_max`, `turn_latency_n` | From the self-test's `turn_latency_s`: seconds from each request to the start of the examiner's speech (exam start to the first question, then one per typed answer), as median, maximum and how many entries had a number. Typed answers only, so no endpointing or STT. Rows imported before 2026-11-24 do not have them. |

## Baseline as of Sprint 3 (release 2026.11.11-4, installed and self-tested on 2026-11-11)

Courier job 86e26e54 installed release 2026.11.11-4 and ran the self-test on 2026-11-11; nobody watched or listened. Whether it is still the active release on the server: TO CONFIRM with `sprintforge rollback --list`.

| Metric | Value | Source |
|---|---|---|
| Live avatar | MuseTalk `prof_duke_mt`, Kokoro voice, `llama3.2:latest` (profile P2) | Courier job 86e26e54 |
| Video rate | 24.99 fps (steady 24.98 to 25.00 across eight passing runs since 2026-11-10) | history.jsonl |
| Offer to first video frame | 0.50 s (0.50 to 0.53) | history.jsonl |
| GPU memory needed | about 12,742 MiB of a 13,798 MiB budget on a 16,311 MiB card | Courier job 86e26e54 activate log |
| GPU in use with SprintForge stopped | 644 MiB (whole GPU, all users, 2026-11-11) | same log |
| Database | schema 4, 22 tables, exam round trip passed | same job |

Runs before 2026-11-10 21:27 show about 30 fps and a 0.1 s first frame. Their logs carry no profile line. Live MuseTalk replaced the earlier renderer on 2026-11-10 at 19:33, so the drop to 25 fps most likely reflects the heavier, better looking renderer rather than a regression (inferred, not separately measured). MuseTalk renders at 25 fps by design.

One run (2026-11-11 08:22, job 553eb3bc, release 2026.11.10-5) failed with `action_failed` and was rerun ten minutes later with all checks passing. One trip (2026-11-10 21:16) never reached the server (`network_failed`). Both stay in the history on purpose: failures are part of the baseline.

An earlier USB setup report (2026-10-20, recorded in [`docs/team/STATUS.md`](../../docs/team/STATUS.md)) measured 25 fps and a 0.69 s first frame on release 2026.10.19-1. Its raw report is not in this folder.

## Not measured yet (the next team's first job on this server)

The professor's guidance (2026-11-13): break one turn into stages, find the two biggest, work on those, and report a limit with the measurement, what you tried and what it would take. None of these has a server number yet:

1. Hands-free silence wait (fixed at 2.0 s in `voiceTurn.js`).
2. Speech to text time on the server CPU (faster-whisper `base.en`, beam 5).
3. Route decision and follow-up generation time on the server GPU.
4. Kokoro synthesis time for lines that are not pre-rendered.
5. Time from the student's last word to the examiner's first audible word.
6. Behaviour under the per-team RAM and CPU caps, and with other teams using the GPU.

## Add a run

The next team's route: run `sprintforge selftest --json PATH` on the server, copy the JSON file to the laptop, and from the repo root run (the self-test JSON does not name its release, so give the one the server ran):

```powershell
py -3.12 tools/server_bench.py import --selftest PATH --date 2026-12-02T12:00 --release 2026.12.02-1 --note "what changed"
py -3.12 tools/server_bench.py summary
```

Courier owner only (the Courier is not handed over; see [deployment.md](../../docs/handbook/deployment.md) section 1): after a Courier trip, import the job folder the Courier fetched. `<Courier jobs folder>` stands for wherever that laptop's Courier keeps its fetched jobs.

```powershell
py -3.12 tools/server_bench.py import --job "<Courier jobs folder>\<job id>"
```

When the same run also measured turn stages, save the `tools/turn_stages.py` Markdown output as `turn-stages/<YYYY-MM-DD>-<release>.md` in this folder (no answer text; the tool never prints any).

The tool keeps only the fields listed in `tools/server_bench.py` (`FIELDS`). It never copies paths, keys, addresses of laptops or student data. `python tools/server_bench.py check` validates the file, and CI runs it through `tests/test_team_server_bench.py`.
