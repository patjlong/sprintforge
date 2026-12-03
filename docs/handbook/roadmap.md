# Roadmap and cost to finish

Owner: TO ASSIGN

Written 2026-11-24 for the Handover Package. Every item the Sprint 4 council deferred (the deferred list of the council's plan for the Sprint 4
handover PR, kept with the PR notes and not in this repository), plus the measurement that has to come first and the database work named in
the Sprint 4 plan. The bugs behind these items are in [known-issues.md](known-issues.md).

## How this list is ordered

1. **The professor's latency method**: measure each stage of a turn on the class server first, then attack the
   two biggest stages. Today the two biggest are **inferred, not measured**: the fixed 2 s silence wait plus speech
   recognition for a turn that moves to a pre-recorded next question, and Kokoro CPU synthesis for a model-written
   follow-up. R1 replaces that guess with data; R2 to R9 follow it.
2. **Handover risk**: what the next team cannot do without Pat (R10 to R12).
3. **Naturalness**: changes to what the examiner says, each needing a GPU clip render (R13 to R15).
4. **Data model**: migration 005 (R16).
5. **Cleanup** (R17 to R19).

## What the estimates mean

- **Effort** is in person-hours of a student developer, a rough estimate made from reading the code (inferred,
  not measured). Person-weeks assume about 10 hours of project work a week per student (an assumption; change it
  to the next team's real hours).
- **Cost**: there is **no money to spend**. Everything runs locally: the team's laptops and the class server in
  Room 2011, with local models (Ollama, Kokoro, faster-whisper, MuseTalk, Wav2Lip). No paid API is needed. The
  real costs are student hours, time on the shared class server GPU (other teams use it too, so book it), GPU
  laptop time for clip renders, and time from the server administrator or Pat where named.
- **Measurement needed first** names the benchmark that must produce a before number, and the after number that
  decides whether the change ships. Benchmarks from the Sprint 4 PR: `tools/turn_stages.py`, `tools/bench_ci.py`
  and `tools/bench_check.py` (package D; `benchmarks/README.md`), the turn_timing events (package F1) and
  `tools/endpoint_replay.mjs` (package F). Server-only: `sprintforge selftest`.
- Every estimate is a **range**. Nothing here has been started unless it says so.

## Summary

| ID | Item | Effort (person-hours) | Person-weeks | Server or GPU time | Depends on |
|---|---|---|---|---|---|
| R1 | Measure a turn on the server | 12 to 20 | 1.2 to 2 | 2 to 3 server sessions | the Sprint 4 PR merged and deployed |
| R2 | Hands-free end-of-turn silence | 12 to 20 | 1.2 to 2 | 1 server trial | R1 |
| R3 | Early acknowledgement and browser timing marks | 24 to 40 | 2.4 to 4 | GPU clip render, 1 server trial | R1, R10 (clip builder) |
| R4 | Speech recognition settings and streaming upload | 16 to 24 (plus 40 or more for streaming) | 1.6 to 2.4 (plus 4) | laptop CPU runs, 1 server check | R1 |
| R5 | Kokoro, Piper and the sf-tts mismatch | 16 to 30 | 1.6 to 3 | server CPU and GPU time, a listening session | R1 |
| R6 | Faster resampling or a 16 kHz cache | 4 to 8 | 0.4 to 0.8 | a listening check on the box | R1 |
| R7 | Clip preload and MuseTalk batch size | 8 to 16 | 0.8 to 1.6 | server GPU time | R1 |
| R8 | Split the engine-wide lock | 40 to 60 | 4 to 6 | a server soak | R1, its own PR |
| R9 | Sweep, save, report audio and edge streaming | 30 to 50 | 3 to 5 | none beyond R1 | R1 |
| R10 | Release kit and clip builder into git | 40 to 80 (plus 8 to 16 for the clip builder) | 4 to 8 (plus 1.6) | one rehearsal install | Pat supplies the code |
| R11 | Answers from the server administrator, the Courier decision, Duke off | 2 to 4 (plus the server administrator's time) | 0.2 to 0.4 | none | Pat, the server administrator |
| R12 | Back up recordings and materials, off the disk | 8 to 12 | 0.8 to 1.2 | disk space (measure) | R11 (may a copy leave the server) |
| R13 | Examiner wording changes | 16 to 30 per batch of lines | 1.6 to 3 | GPU clip render per line | R10 (clip builder) |
| R14 | Mode-specific prompts and a follow-up evaluation | 24 to 40 | 2.4 to 4 | long laptop CPU runs | the Sprint 4 PR (strip_judgment) |
| R15 | Bank policy or exam setup: which wins | 3 to 6 | 0.3 to 0.6 | none | a PO decision |
| R16 | Migration 005 from the faculty client's ERD | 40 to 80 | 4 to 8 | none | a decision on the ERD (TO CONFIRM) |
| R17 | Frontend size, guards and accessibility | 16 to 30 | 1.6 to 3 | none | none |
| R18 | Code cleanup | 16 to 24 | 1.6 to 2.4 | none | none |
| R19 | Rust port of a turn-path part | 0 (not recommended) | 0 | none | none |
| | **Total (R1 to R18)** | **about 330 to 575, plus about 50 to 60 for streaming and the clip builder** | **about 33 to 58** | | |

The total is the sum of the ranges above (inferred). A team of four at 10 hours a week each has about 40
person-hours a week, so the whole list is roughly two to three and a half months of the next team's project time. R1, R10
and R11 are the ones to do first whatever else is chosen.

## 1. Latency: measure, then the two biggest stages

### R1: Measure a turn on the server

- **Why deferred:** nothing measured a turn stage by stage on the class server. The only stage numbers are laptop
  CPU numbers from 2026-10-13 (`docs/CPU-Laptop-Audit.md`), and `sprintforge bench` is a stub
  ([known-issues.md](known-issues.md) KI-06, KI-39).
- **Do:** deploy the Sprint 4 PR, run several invented exams (hold and hands-free, next-question and follow-up
  turns, cold and warm), then `python tools/turn_stages.py <session-log.jsonl>` on the server log. Record the
  stage table with the date, release and governor profile, labelled seen on server. From the same sessions, also
  count the decisions with rule "noul-length" (R14) so the next team sees how often the examiner moves on without
  a follow-up.
- **Measurement needed first:** this is the measurement. Its output names the two biggest stages.
- **Effort:** 12 to 20 h. **Risk:** low. **Cost:** 2 to 3 sessions on the server; no money.

### R2: Hands-free end-of-turn silence (endSilenceMs)

- **Item:** lower the hands-free default from 2000 ms to about 1200 to 1500 ms, make it adaptive, or make it per
  mode or per exam (an exam may want about 3000 ms) (KI-11).
- **Why deferred:** a fixed constant (`upstream/web/src/sprintforge/voiceTurn.js` `VOICE_DEFAULTS.endSilenceMs`; StudentView passes no
  options). Cutting a student off mid-answer is worse than latency, and the analyses disagree on the direction.
  It stays 2000 until this is done.
- **Measurement needed first:** the false cut-off table from `tools/endpoint_replay.mjs` (package F), then a
  server trial with invented answers that include 1.5 to 3.5 s thinking pauses.
- **Effort:** 12 to 20 h. **Dependency:** R1. **Risk:** medium (students cut off). **Cost:** one server trial;
  no money.

### R3: Early acknowledgement and per-turn browser timing marks

- **Item:** play a pre-rendered acknowledgement as soon as the answer audio arrives, before speech recognition
  and routing; add browser timing marks (endpoint_ms, first_voice_ms). Fold in the silent-failure path of the
  backend (KI-31) so a dropped line is noticed.
- **Why deferred:** the highest-value latency idea (it fills the silent upload, recognition and routing gap), but
  it changes what the student hears and how the clip queue meets later lines, which only the server can show. The
  browser marks need a new gateway route or an edge allowlist change (edge.py is release-pinned) and StudentView
  edits.
- **Measurement needed first:** turn_stages on server logs (R1); after: first-sound time per turn.
- **Effort:** 24 to 40 h. **Dependency:** R1; a new clip needs the clip builder (R10). **Risk:** medium.
  **Cost:** a GPU clip render and one server trial; no money.

### R4: Speech recognition settings and streaming upload

- **Item:** trim trailing silence before recognition, try vad_filter, beam_size 1 against 5, and a streaming
  upload (MediaRecorder timeslice).
- **Why deferred:** laptop data shows beam 1 faster with the same transcript, on one sample only
  (`docs/CPU-Laptop-Audit.md` lines 41 to 44). Streaming is an architecture change.
- **Measurement needed first:** a word error rate plus time study on Kokoro-voiced invented answers with 2 s of
  appended silence (beam x VAD x word_timestamps), before changing `config/sources.box.json`.
- **Effort:** 16 to 24 h for the settings; 40 h or more for streaming. **Dependency:** R1. **Risk:** low for the
  settings, high for streaming. **Cost:** laptop CPU runs and one server check; no money.

### R5: Kokoro, Piper and the sf-tts mismatch

- **Item:** Kokoro to Piper for live lines, speaking the first clause first, a server real-time-factor check, and
  the sf-tts/Qwen3-TTS mismatch (KI-07).
- **Why deferred:** needs Kokoro's real-time factor on the server under the team CPU cap (the laptop ran slower
  than real time; one self-test logged a 91 s reply, `deploy/ubuntu/CONTRACT.md`, the 2026-10-15 note on a 91 s live reply). Voice
  consistency with the Qwen-rendered clips needs listening on the box. The VRAM reservation in
  `controller/governor.py` (`VRAM_MIB` and the P0 and P1 rows of `PROFILES`) is a server decision.
- **Measurement needed first:** Kokoro and Piper real-time factor on the server; tts seconds per turn from R1.
- **Effort:** 16 to 30 h. **Dependency:** R1. **Risk:** medium (a voice change). **Cost:** server CPU and GPU
  time and a listening session; no money.

### R6: Faster resampling or a 16 kHz cache

- **Item:** resampy kaiser_fast, or caching speech at 16 kHz (if package F's optional F8 was skipped).
- **Why deferred:** `upstream/src/tts/engines/gateway.py` `GatewayTTS.txt_to_audio` (the `resampy.resample` call). Low risk, but the effect cannot be
  heard on a laptop and `upstream/tests` runs in no CI job.
- **Measurement needed first:** resample_bench.py numbers (package F8, a tools/ script, when it was built) and a listen on the
  box.
- **Effort:** 4 to 8 h. **Risk:** low. **Cost:** a listening check; no money.

### R7: Clip preload and MuseTalk batch size

- **Item:** preload clips at /offer or exam start; MuseTalk batch_size 4 against 8.
- **Why deferred:** box-only measurements: first-play against repeat clip_played ms, and first lip-sync frame
  latency against sustained fps (`upstream/config/config_box.yaml` `batch_size`; `upstream/src/avatars/musetalk/avatar.py`
  `MuseTalkAvatar.render`, the commented-out fps counter).
- **Measurement needed first:** clip_played first and repeat from R1; `sprintforge selftest` must stay at 20 fps
  or more.
- **Effort:** 8 to 16 h. **Risk:** medium (frame rate). **Cost:** server GPU time; no money.

### R8: Split the engine-wide lock

- **Item:** take the model calls out of the engine lock (load and append under the lock, model outside it,
  recheck with StaleTurn), or per-session locks (KI-01).
- **Why deferred:** high risk in release-pinned `controller/interview.py` (the lock made in `InterviewEngine.__init__`,
  held across `_check_backend`, `_route` and `_act` in `InterviewEngine.answer`). Low priority while one session runs at a time.
- **Measurement needed first:** package D's lock_wait_ms (`tools/bench_ci.py`) as the before number, then a server
  soak after.
- **Effort:** 40 to 60 h, its own PR with test_redo, test_hands_free and test_auto_close. **Risk:** high.
  **Cost:** a server soak; no money.

### R9: Sweep, save, report audio and edge streaming

- **Item:** an in-memory active session index for sweep(), a background database mirror writer, an atomic or
  on-demand Markdown export, cached or streamed report audio, and edge streaming (KI-02, KI-04, KI-05, KI-30,
  KI-38). Also save the answer and the next state before the examiner's line is dispatched (KI-41), with a
  regression test for a save that fails after routing and for a reply lost before and after the commit.
- **Why deferred:** medium-risk work in pinned files (`controller/interview.py` `InterviewEngine.sweep` and `InterviewEngine._save`,
  `controller/edge.py` `proxy`, `controller/session_report.py` `full_recording`). The size of the gain is
  unmeasured.
- **Measurement needed first:** package D's sweep_ms and save_attempt_ms; the controller share of a turn from R1.
- **Effort:** 30 to 50 h. **Risk:** medium. **Cost:** none beyond R1; no money.

## 2. Handover risk

### R10: Release kit and clip builder into git

- **Item:** move the release kit (`first-run.py`, `field-probe.py`, `check_kit_pins.py`) into `deploy/ubuntu/` as
  a generated `build_usb.py` step, so the pins, release names and schema numbers come from the tar and
  `db/migrations/` instead of hand edits; then retire kitlint. Put the clip builder in git too (KI-16, KI-35).
- **Why deferred:** the largest handover risk (bus factor one; `AGENTS.md` "Current state 2026-11-11", the 2026.11.10-6 bullet on first-run.py), but the code lives outside
  git and Pat must supply and review it. Until then [deployment.md](deployment.md) documents the manual SSH path.
- **Measurement needed first:** none (a correctness item). Done means: one install from the generated kit,
  rehearsed by someone other than Pat, with `sprintforge selftest` passing.
- **Effort:** 40 to 80 h, plus 8 to 16 h for the clip builder. **Dependency:** Pat. **Risk:** high until done.
  **Cost:** one rehearsal install on the server; no money.

### R11: Answers from the server administrator, the Courier decision, Duke off

- **Item:** written answers on linger, the image hand-in and UDP 8601 to 8698 (KI-17); the decision on the Courier
  Pi and its key (KI-40); `sprintforge prof-disable Duke` before real student data (KI-33).
- **Why deferred:** not code. They need written answers before 8 December.
- **Measurement needed first:** none (a decision, not a code change).
- **Effort:** 2 to 4 h of team time, plus the server administrator's time. **Owner:** TO ASSIGN (Pat asks the server administrator; no agent
  sends these). **Cost:** no money.

### R12: Back up recordings and materials, off the disk

- **Item:** an optional backup of `recordings/` and `materials/`, and a copy of the backups off the server's disk
  if the client allows it (KI-36).
- **Why deferred:** size. `sprintforge backup` leaves them out on purpose (`controller/sfctl.py` `cmd_backup` and the comment above it).
- **Measurement needed first:** the size of those folders on the server (`du -sh`), TO MEASURE.
- **Effort:** 8 to 12 h. **Dependency:** R11 for whether a copy may leave the server. **Cost:** disk space; no
  money.

## 3. Naturalness (each needs a GPU clip render)

### R13: Examiner wording changes

- **Item:** more acknowledgement variety (SKIP_ACKS, ANSWER_ACKS, LEADS), filler variants, better exhausted-clarify
  and redirect lines (KI-09), an "I didn't catch that" line for empty typed replies, a varied rephrase lead-in, and
  pause padding.
- **Why deferred:** every new or changed fixed line needs a GPU clip render, otherwise it falls back to live
  Wav2Lip, which looks different and is slower (`controller/gateway.py` `Gateway.speak_backend`). Tests pin the exact
  strings (`controller/tests/test_persona_and_speech.py`). Empty recognition text is already caught in the
  gateway (nothing_heard), so the empty case affects typed answers only.
- **Measurement needed first:** clip_played against clip_fallback in the session log after the change (none should
  fall back).
- **Effort:** 16 to 30 h per batch of lines. **Dependency:** R10 (clip builder). **Risk:** low. **Cost:** GPU
  laptop time per line (TO MEASURE: render time per line); no money.

### R14: Mode-specific prompts and a follow-up evaluation

- **Item:** MODE_STYLE for oral_exam against interview (KI-10), ROUTE_TASK wording, an evaluation of the abstain
  length rule, and a follow-up quality evaluation (a new laptop tool with about 30 invented cases); make
  router_eval score the final runtime action, not only the model's top choice.
- **Already shipped, not yet evaluated:** the abstain length rule (KI-32, fixed in the Sprint 4 PR, laptop only):
  an abstained reply of `ABSTAIN_LONG_WORDS` (40) words or more is treated as answered, with the rule name
  "noul-length" (`controller/interview.py`, `_route`). It changes runtime behaviour and has no before or after
  number, because router_eval scores only the model's top choice. To evaluate it, count the decisions whose rule
  is "noul-length" in the saved session JSON files (the `decisions` list) from the R1 exams, and check by hand
  whether each long reply really needed no follow-up.
- **Why deferred:** it changes router and follow-up behaviour. It must be checked with
  `controller/router_eval.py` (pass bar 19 of 24) and the new evaluation on local Ollama, which takes slow CPU runs
  that cannot go in CI. The evaluation should reuse strip_judgment from the Sprint 4 PR.
- **Measurement needed first:** `python controller/router_eval.py --json --require 19` before and after.
- **Effort:** 24 to 40 h. **Risk:** medium. **Cost:** long laptop CPU runs; no money.

### R15: Bank policy or exam setup: which wins

- **Item:** decide whether a bank's follow_up_policy or the exam setup wins (KI-08 in the register,
  `controller/interview.py` `InterviewEngine._save_bank` against `InterviewEngine.start`;
  `controller/build_demo_fixtures.py` `Builder.build_script` and `Builder.add_synthetic_sessions`), then make
  live and demo agree.
- **Why deferred:** a product decision for the PO. Recorded in the register until it is made.
- **Measurement needed first:** none (a decision, not a code change).
- **Effort:** 1 to 2 h to decide, 2 to 4 h to implement and test. **Owner:** the PO (TO ASSIGN). **Cost:** no money.

## 4. Data model

### R16: Migration 005 from the faculty client's ERD

The Sprint 4 plan names this work: EXAMINER and EXAMINEE entities, a merged INTERACTION, attainment, and RUBRIC
with CRITERION. **The plan text is not in this repository** (it was relayed to this package); its exact wording and
the ERD revision must be confirmed with the PO and the plan's author before anyone writes SQL (TO CONFIRM). What
the repository already says about each (from source):

| Part | What exists today | Starting point |
|---|---|---|
| EXAMINER and EXAMINEE | `Instructor_T` and `Student_T` under the `Person_T` supertype; the examiner voice is the avatar persona, not a person | How these map onto the existing tables: TO CONFIRM |
| Merged INTERACTION | `SessionTurn_T` holds every spoken turn; the PLANNED `Interaction_T`, `Response_T` and `SessionQuestion_T` are empty | `docs/database/DATABASE-PLAN.md` D5 already recommends widening `Interaction_T` with a kind, a turn number and SessionID |
| Attainment | Advisory coverage suggestions are stored on a turn in the session JSON (`attainment` key; `controller/attainment.py`), never in the database | Must stay analytics, never a grade (`docs/grading-and-analytics.md`) |
| RUBRIC and CRITERION | A question's expected points and probe hints live in the bank JSON; `controller/attainment.py` checks "criteria" | `Evaluation_T.Grade` stays instructor-entered; DATABASE-PLAN D13 suggests GradedBy and GradedAt |

- **Why deferred:** a schema decision with the client, and the database is a mirror of the JSON record, so every
  new table needs a writer in `controller/store.py` and a backfill path.
- **Rules:** add `db/migrations/005_<name>.sql`; never edit 001 to 004; name every column in INSERTs; update
  [data-dictionary.md](data-dictionary.md) in the same PR (`tools/data_dictionary.py --check` fails otherwise),
  including the "Of the N tables, X are LIVE" count near its top (`tests/test_team_data_dictionary.py` checks
  that count against the schema).
- **Measurement needed first:** none for speed; correctness through `controller/test_db.py`, the data
  dictionary check, and package D's schema count baseline (it fails on a schema change unless a migration is
  added).
- **Effort:** 40 to 80 h. **Risk:** medium (a mirror that silently stops; see KI-15). **Cost:** no money.

## 5. Cleanup

### R17: Frontend size, guards and accessibility

- **Item:** lazy-load ProfessorView and StudentView, stub demoApi out of box builds, a BanksTab unsaved-edit guard
  (KI-12), the accessibility fixes (KI-13), trim the puppet PNGs (KI-14), remove dead components and srs.sdk.js, and
  extract the StudentView turn engine.
- **Why deferred:** it saves page load only, not time per turn. shellMount.test.js and studentFlow.test.js evaluate
  the shell and page script text, so async components and new imports carry test-harness risk. Better in a
  focused UI PR.
- **Measurement needed first:** package D's bundle-bytes baseline (`tools/bench_check.py` fails on growth over 10
  percent).
- **Effort:** 16 to 30 h. **Risk:** low to medium. **Cost:** no money.

### R18: Code cleanup

- **Item:** move the brainstorm console out of `controller/gateway.py` (the brainstorm methods of `Gateway`, from `request_agent` to the upload constants), deduplicate the
  governor helpers (KI-21), move `controller/verify_linly_webrtc.py` and the offline art tools out of the shipped
  controller folder and update the export allowlist (KI-20), fix the db.connect timeout and chmod (KI-19), skip a
  corrupt session in avatar delete (KI-03), remove the unused MuseTalk warm-up (KI-34), make the ELF launchers
  reproducible (KI-18).
- **Why deferred:** each touches pinned files, the export allowlist or the scrub test. They are safe, but they
  are not latency, routing or naturalness work and would bloat a handover PR.
- **Measurement needed first:** the export dry run and the scrub test show the shipped file set changed only as
  intended.
- **Effort:** 16 to 24 h. **Risk:** low. **Cost:** no money.

### R19: Rust port of a turn-path part

- **Item:** port any part of the turn path to Rust.
- **Why deferred, and not recommended:** both analyses agree it would not help. The heavy stages are already
  native (ONNX Runtime, CTranslate2, llama.cpp, torch, libx264). Rust stays limited to the optional laptop tools
  (tools/sfopen, tools/kitlint).
- **Measurement needed first:** none (not planned).
- **Effort and cost:** none planned.
