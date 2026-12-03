# Administrator guide

Owner: TO ASSIGN

Written 2026-11-24 for the Handover Package. How to run, watch, back up and repair SprintForge on the Room 2011
class server once a release is installed. How a release gets there is in
[deployment.md](deployment.md); what is broken is in [known-issues.md](known-issues.md).

Labels used on this page:

- **From source (file)**: read in this repository on 2026-11-24, not checked on the server for this page.
- **Seen on server (date, source)**: a person, or the server's own self-test, saw it; the record is named.
- **Inferred**: a conclusion nobody has checked.
- **TO CONFIRM**: a fact only a named person can supply. Do not guess it.

Every command below runs **on the server, as the team account**, in an SSH login. The short name
`sprintforge` is `~/.local/bin/sprintforge`; when it is missing, `~/sprintforge/bin/sfctl` takes the same
arguments (from source, `deploy/project/start.sh`). Nothing here needs sudo.

## 1. The `sprintforge` commands

From source: built from `python controller/sfctl.py --help` (the argparse subcommands) and `COMMAND_HELP` in
`controller/sfctl.py`, on 2026-11-24. `tests/test_team_data_dictionary.py` fails when a subcommand has no row
here. `deploy/ubuntu/CONTRACT.md` section 10 lists only part of this set (it has no app, airgap, kiosk, open,
prof-ticket, prof-revoke, db-backfill, backup, collect or selftest). On Windows every command prints
"box-only command" and exits 2.

| Command | What it does (from source) | Use it when |
|---|---|---|
| `sprintforge start [--no-arm] [--wait 300] [--kiosk] [--browser auto]` | New professor token and internal secret when SprintForge was not running, CA check, TLS leaf, starts `sprintforge.target`, waits for /health, arms the governor, prints the student URL | Bringing the station up (graders use `./start.sh`, which wraps this) |
| `sprintforge stop` | Stops every sf-* unit and frees this team's GPU memory | Finishing, or before backup, restore or an update |
| `sprintforge restart` | Stop, then start | After a config change |
| `sprintforge fix` | Restart, refresh the room address, then run health checks | `start.sh` said "started for this box only" (exit 3) |
| `sprintforge status` | Units, health, profile, app version; warns while the Duke test account is on | First look at any problem |
| `sprintforge logs [UNIT] [-n 200] [-f]` | `journalctl --user` for the sf-* units | Reading a failure (`sprintforge logs edge`, `gateway`, `backend`) |
| `sprintforge doctor [--no-start] [--wait 300]` | PASS / FAIL / SKIP / WARN checks, the footprint and the team quota; exit 1 on any FAIL | After an install, or when status looks wrong |
| `sprintforge selftest [--json PATH] [--frames DIR] [--min-fps N] [--timeout S] [--progress]` | A short headless typed exam against the kiosk listener (`controller/selftest.py`); exit 0 pass, 1 a check failed, 2 could not run | After every install; it measures, nobody listens |
| `sprintforge arm [--profile P2] [--dry-run] [--wait 300]` | The governor: waits for /health, measures VRAM, picks P0 to P3, writes governor.json, starts or stops sf-tts | Before a session when the GPU load changed |
| `sprintforge rollback [--to VERSION] [--list] [--legacy-ports]` | Points `app/current` at another unpacked release; `--list` marks the current one with `*` | Going back (or forward) to a release in `~/sprintforge/app/` |
| `sprintforge version` | Prints `state/version` | Note: rollback does not change this file, so trust `status` instead |
| `sprintforge links` | On-box and room links | Getting the addresses again |
| `sprintforge airgap on\|off` | On-box only, or room access | No LAN, or back to the lab network |
| `sprintforge app [--professor\|--student]` | Opens the on-box app window (a chooser without a flag) | Working at the server's own desktop |
| `sprintforge kiosk [--browser auto]` | Opens the box's own browser at the kiosk page (127.0.0.1:8699) | On-box demo |
| `sprintforge open student\|professor` | Separate desktop browser windows; professor signs in automatically | On-box demo |
| `sprintforge prof-ticket [--pin]` | Prints one one-time professor sign-in ticket (60 s, single use); `--pin` first prints the HTTPS leaf SHA-256 | The team signs in from a laptop at `<address>/prof/ticket` |
| `sprintforge prof-revoke` | Signs every professor browser out now (new professor token) | A sign-in may have leaked |
| `sprintforge prof-add USERNAME [--name "Display name"] [--password-stdin]` | Adds a professor account; the password is asked twice, never on the command line | A new professor |
| `sprintforge prof-passwd USERNAME [--password-stdin]` | New password; that account's sign-ins end | A reset |
| `sprintforge prof-disable USERNAME` | No more sign-ins; current ones end; records stay | Someone leaves, or the test account must go |
| `sprintforge prof-enable USERNAME` | Allows sign-ins again and clears the lockout | Undo a disable |
| `sprintforge prof-list` | The accounts, never a password or hash; marks web-made ones | Audit |
| `sprintforge db-backfill` | Copies every saved session file into the database; prints counts only; safe to run again | After `attempt_database_sync_pending` (section 5) or a restore |
| `sprintforge backup [--restore FOLDER [--quarantine-newer]]` | Copies the database and the professor data into `$SF_HOME/backups/<UTC time>/`, keeps 5; restore puts one back | Before and after any recording session (section 4) |
| `sprintforge collect [--to DIR] [--crash UNIT] [--reason TEXT]` | A diagnostic bundle in `$SF_HOME/diag/pending`, copied to the USB stick or DIR; exit 5 when kept on the box only | Gathering evidence for a bug |
| `sprintforge explain STEP [--lines 60]` | Asks the local llama3.2 to explain a failed log; advisory only | A hint, never a verdict |
| `sprintforge bench [--timeout 1800]` | Runs the bench client when present. **A stub today**: the client file (bench_client.py under `deploy/ubuntu/`) is not in the repository, so it prints "nothing was measured" and exits 2 | Do not rely on it ([known-issues.md](known-issues.md) KI-06) |
| `sprintforge remove` | Prints removal steps; removes nothing | Decommissioning |

Aliases (from source, `main()`): `sprintforge professor` is `app --professor`, `sprintforge student` is
`app --student`, `sprintforge save` is `collect`, and `sprintforge help COMMAND` prints one line and an example.
The flag `--no-systemd` (before or after the command) runs the units under a foreground supervisor; it is for
Docker and WSL tests, not the server.

## 2. Professor accounts

From source (`controller/prof_accounts.py`, `controller/edge.py`, `docs/professor-accounts.md`).

- Accounts live in `ProfessorAccount_T` in the database ([data-dictionary.md](data-dictionary.md)). Add,
  reset, disable, enable and list them with the prof-* commands above. Passwords are read with getpass or one
  stdin line, never from the command line, and never printed.
- **Lockout:** 5 failures in a row lock an account for 30 s, then 60 s, 120 s and so on, at most 15 minutes. A
  success clears it; `prof-enable` clears it too. The edge also keeps the same throttle in memory per username
  and per client address.
- **Sign-up page:** a professor can create an account on the page (`/prof/signup`); at most 5 per address per
  hour and 50 accounts in the table. `SF_WEB_SIGNUP=0` in `$SF_HOME/env` turns it off (`controller/edge.py`).
- **The team's own sign-in:** `sprintforge prof-ticket`, then paste the line at `<address>/prof/ticket` within
  60 s. Nothing to bookmark (`deploy/project/start.sh`).
- **The Duke test account.** Its password is public (`docs/professor-accounts.md`) and the lab network is
  shared with other teams. Under the 2026-11-11 decision to keep the Duke test account on by default a new database creates Duke **enabled**, and no start turns it off unless
  `SF_SEED_TEST_ACCOUNT=0` is set in the service environment. Release 2026.11.10-6 had shipped it off
  (`docs/team/STATUS.md`, release note); later releases keep it on. `sprintforge start` and `status` print a
  line while it is on. Duke also owns every record saved before accounts existed. **Before any real student
  data: `sprintforge prof-disable Duke`.** Which state the server's database is in today: **TO CONFIRM** with
  `sprintforge prof-list` on the server.

## 3. Every edge restart signs every professor out

From source: the edge signs each account cookie with an `EPOCH` that is new in every edge process
(`controller/edge.py:158`), and `start` writes a new professor token whenever SprintForge was not running. So any
of these signs every professor out: `sprintforge start` from stopped, `restart`, `fix`, a crash and automatic
restart of sf-edge, and `prof-revoke`. Tell professors before you restart during an exam window. A student's exam
in progress is not ended by this (inferred from the code: student routes need only the session id).

## 4. Backup and restore

From source (`controller/sfctl.py`, `cmd_backup` and the comment above it; tests in
`controller/tests/test_backup.py`, run on a laptop with invented files). **Not yet run on the class server**
(`docs/team/STATUS.md`, "Not run for 2026.11.10-6"; nothing newer in the repository). Owner of the backup
routine: TO ASSIGN.

```text
sprintforge stop
sprintforge backup
sprintforge start
```

- **What a backup holds:** `sprintforge.db` (SQLite's own backup method) and `data.tar.gz` with `sessions/`,
  `rosters/`, `attempts/`, `banks/`, `courses.json` and `interview-config.json` from the data folder.
- **What it does NOT hold:** answer recordings, uploaded course materials, custom avatars, pre-rendered clips and
  the speech cache. Copy `$SF_DATA_DIR/recordings/` and `$SF_DATA_DIR/materials/` separately if they matter; a
  restored session then has its transcript but its audio only if the recordings folder survived.
- **Where:** `$SF_HOME/backups/<UTC time>/`, on the **same disk** as the data. A disk failure loses both. The
  newest five folders are kept and older ones removed. A backup holds student data, so it stays on the server in
  a folder only the team account can open. Whether a copy may ever leave the server: TO CONFIRM with the client.
- Backup and restore both refuse while SprintForge runs (they hold the start lock).
- **Restore:** `sprintforge backup --restore ~/sprintforge/backups/<folder>`. It replaces the database and
  writes the files back. Database rows made after the backup are lost (re-add any newer professor account). It
  refuses when session or attempt files are newer than the backup; `--quarantine-newer` first moves them into
  `backups/quarantine/<UTC time>/`. Then run `sprintforge db-backfill`.
- The full operator text, with the demo-day routine (one backup before and one after a recording session), is in
  `docs/handover-plan.md` section 4.

## 5. The database mirror can fall behind silently

From source (`controller/interview.py`, `InterviewEngine._save`). Each save writes the session JSON first,
then asks `store.save_attempt` for the database copy. Any database error is swallowed so a student's turn never
fails, and only one event is logged: `attempt_database_sync_pending` (with the error type, never content). The
gateway looks healthy while the copy is stale, and Professor View still reads the JSON files, so nobody notices.

- **Find it:** search the gateway's session log (section 7) for `attempt_database_sync_pending`.
- **Repair it:** `sprintforge db-backfill`. It prints copied, skipped, failed (and newer_kept) counts and is
  safe to run again. Skipped is normal for sessions without class list check-in or full consent.
- Package F of the Sprint 4 PR names the SessionTurn_T columns in the INSERT, which removes the most likely
  future cause (a new column in a migration); laptop only ([known-issues.md](known-issues.md) KI-15).

## 6. Services, restart limits and memory

From source (`deploy/ubuntu/systemd/`). Five `systemctl --user` units grouped by `sprintforge.target`:
sf-ollama, sf-backend, sf-gateway, sf-edge and sf-tts (the flagged Qwen3-TTS sidecar), plus `sf-diag@` crash
bundles.

- **Restart limits:** every unit has `Restart=always` with `StartLimitIntervalSec=600` and `StartLimitBurst=5`
  (for example `deploy/ubuntu/systemd/sf-backend.service` lines 12 to 16). After 5 starts in 10 minutes, manual
  starts included, the unit stays failed (start-limit-hit). Read why with `sprintforge logs UNIT`, fix the cause,
  then:

  ```text
  systemctl --user reset-failed
  sprintforge start
  ```

- **No memory limit of our own:** no unit sets `MemoryMax` or `CPUQuota`. The station relies on the per-team caps
  the server's administrator applies (inferred from the absence; the caps themselves are TO CONFIRM with
  the server administrator). Fit to the GPU is done by the governor at ARM.
- **Linger:** without `loginctl enable-linger` the units stop when the team account's last login ends, so a
  grader keeps the SSH login open. Whether the server administrator enables linger is an open question
  (`docs/process/stages/04-deploy/references/room-2011-server.md` section 9).

### Expected GPU memory per governor profile

From source (`controller/governor.py`, `VRAM_MIB` and `PROFILES`). These are the governor's ESTIMATES in MiB,
summed the way `need_mib` sums them with the box's live model llama3.2 (2662) and the 820 MiB overhead. The
self-test total for P2 is below the table. Of the per-part figures, only the MuseTalk one was measured on the
class server (8960 MiB, seen on server 2026-11-10, per the comment in `controller/governor.py`). The governor also
keeps 1536 MiB free.

| Profile | Avatar | Speech | Model | Estimated VRAM |
|---|---|---|---|---|
| P0 | MuseTalk live | Qwen3-TTS (sf-tts) | llama3.2 | 8960 + 2867 + 2662 + 820 = 15309 MiB |
| P1 | Wav2Lip | Qwen3-TTS (sf-tts) | llama3.2 | 1536 + 2867 + 2662 + 820 = 7885 MiB |
| P2 | Wav2Lip (or MuseTalk when the backend loaded it) | Kokoro on the CPU | llama3.2 | 1536 + 0 + 2662 + 820 = 5018 MiB (12442 MiB with MuseTalk; the server self-test reported 12742 MiB, below) |
| P3 | Pre-rendered clips only | Kokoro on the CPU | none (script mode) | 0 MiB |

**Seen on server (self-test only, 2026-11-10 to 2026-11-11, `benchmarks/server/history.jsonl`):** every Courier
self-test that logged a profile ran P2 with MuseTalk, Kokoro and `llama3.2:latest`, and the governor reported a need
of **12742 MiB of a 13798 MiB budget** (13801 MiB in the runs before 2026-11-11 14:17) on a 16311 MiB card; 641 to
644 MiB of the whole GPU stayed in use with SprintForge stopped. That need is 300 MiB above the 12442 MiB estimate
in the table because `need_mib` uses the size Ollama reports for the loaded model instead of the 2662 MiB table
entry when the model is resident (from source, `controller/governor.py` `need_mib`; the resident size itself is
inferred from the difference). Nobody watched or listened during these runs.

Live speech is always Kokoro or Piper in the gateway, even under P0 and P1 ([known-issues.md](known-issues.md)
KI-07). **RAM:** no figure exists in source. `sprintforge doctor` prints the footprint and the team quota; record
it per profile on the server (TO CONFIRM, owner TO ASSIGN).

## 7. Logs

From source:

| What | Where |
|---|---|
| Grader start output | `~/project/logs/run.txt` (the run before is `run.prev.txt`), written by `deploy/project/start.sh` |
| Service output | `sprintforge logs UNIT` (the user journal); under `--no-systemd`, `$SF_HOME/logs/<unit>.log` |
| Gateway events and timings | `$SF_DATA_DIR/gateway-runs/<UTC start time>/session-log.jsonl`, one folder per gateway start (`deploy/ubuntu/systemd/sf-gateway.service` line 26). Events include asr, generate, tts, clip_played, clip_fallback, interview_turn and attempt_database_sync_pending; answer text is never logged there |
| Crash bundles | `$SF_HOME/diag/pending`, made by `sf-diag@` on any unit failure or by `sprintforge collect` |
| Readable transcript per exam | `$SF_DATA_DIR/sessions/<session id>.md` (Tier 1 student data) |

Logs carry metadata and timings, never student answer text (`controller/gateway.py` docstring). The transcript
files do hold student text: treat them as Tier 1 and never copy them off the server.

## 8. Changing what the examiner says

From source (`controller/interview.py`, `controller/gateway.py`). A fixed line (TRANSITIONS, FIXED_LINES,
FOLLOW_UP_FALLBACK, the `*_LINE` constants, and a bank's opening, closing and questions) is played from a
pre-rendered MuseTalk clip when one exists for that exact sentence and voice. A sentence with no clip falls back
to live Kokoro speech and live lip-sync, which looks different and is slower (`speak_backend`).

1. Edit the constant in `controller/interview.py` (or the bank in Professor View). Keep the no-grading rule: no
   praise or judgment words (`controller/test_no_grade_words.py`).
2. Run the tests that pin the wording: `python -B -m unittest discover -s controller/tests -p "test_persona_and_speech.py"`,
   then the full suites in CONTRIBUTING.md.
3. Render the new clips on a GPU. **The clip builder is not tracked in git** (from source: `git ls-files` shows
   only `upstream/src/avatars/clips.py`, `upstream/src/server/routes/clip.py` and a test, while
   `controller/interview.py` `bank_sentences` refers to "the clip builder"). Where it lives and how to run it: TO
   CONFIRM with Pat.
4. Deploy the release and the clips ([deployment.md](deployment.md)).
5. Run one exam, then search the session log (section 7): each sentence should log `clip_played`, not
   `clip_fallback`.

A step-by-step version, with the files to touch, is
[how-to/change-what-the-examiner-says.md](how-to/change-what-the-examiner-says.md).

## 9. Who can log in to the team account

| Item | Value | Label |
|---|---|---|
| SSH keys authorized on the team account | TO CONFIRM: to be listed by Pat, one row per key with its owner and purpose | TO CONFIRM |
| The Courier Pi's key | Pat's personal tooling, not handed over. Remove its key from the team account before handover, or record the server administrator's written approval to keep it (deploy analysis risk finding) | TO CONFIRM |
| Who holds the team account password after the semester | TO CONFIRM with the server administrator (the account is issued by him) | TO CONFIRM |

## 10. Open questions for the server administrator

Tracked in `docs/process/stages/04-deploy/references/room-2011-server.md` section 9 and
[known-issues.md](known-issues.md) KI-17: linger, "hand in an image" versus the native install, and the UDP range
8601 to 8698. Answers: none recorded in the repository on 2026-11-24.
