# Handoff status and known limits

Updated 2026-11-24 (a dated note in the current state block). The block itself was written on 2026-11-11; the rest is as written on 2026-10-26.

## Current state 2026-11-11

The source for every server line is the overnight log kept on Pat's laptop for the night of 10 to 11 November 2026 (OVERNIGHT-LOG.md; not in this repository).

| Release | Where it has run | Evidence |
|---|---|---|
| 2026.11.10-3 | **Seen by a person on the class server** | Confirmed by Pat in the room on 10 November. |
| (courier check) | Class server, self-test only | Courier job d211c397: 18 checks passed, 24.99 fps. |
| 2026.11.10-4 | **Class server, self-test only** (it measures; nobody saw or heard it) | Courier job 60c35db8: installed, 18 checks passed, 25.0 fps, first video frame after 0.52 s. 430 backend tests passing on the laptop, per the log. |
| 2026.11.10-5 | **Laptop only** | `tools/team.py` test: ten Python suites (40, 79, 40, 23, 4, 49, 21, 16, 55 and 258 tests) and the Node tests (4 and 103), all passing. `controller/tests/`: 446 tests passing, 12 skipped. Vite build with the class server flag: built. |
| 2026.11.10-6 | **Laptop only** | `tools/team.py` test: ten Python suites (40, 79, 40, 23, 4, 49, 21, 16, 56 and 278 tests) and the Node tests (4 and 132), all passing. `controller/tests/`: 486 tests passing, 14 skipped. Vite build with the class server flag: built. Rust laptop tools with `cargo test --offline`: `tools/sfopen` 18 and 17, `tools/kitlint` 12 and 14, all passing. The 2026.11.10-4 kit's rehearsal function run against this tree on the laptop: 22 tables, schema version 4, passed. |

Added 2026-11-24 from `benchmarks/server/history.jsonl` (one row per Courier field test; server self-test only: nobody watched or listened): later on 11 November the Courier installed and self-tested 2026.11.10-5 (job b074eee9, after job 553eb3bc failed), 2026.11.10-6 (job 861d8045) and 2026.11.11-1 to 2026.11.11-4 (jobs 18282ae3, bc305288, e7fa4e3a, 86e26e54), each with 18 of 18 checks at about 25 fps. So the "Laptop only" rows above were true when written, the night before. The last release seen by a person on the server is still 2026.11.10-3. Newer server self-tests go in that file; see `benchmarks/server/README.md`.

Not run for 2026.11.10-6: everything not run for 2026.11.10-5, the class server and the Pi, the new operator commands (`sprintforge backup`, `sprintforge db-backfill`) and the Duke switch-off against the real server database, POSIX file modes, and `sfopen room check` against the real server.

Not run for 2026.11.10-5: the backend tests that need cv2 or torch (`upstream/tests/test_backend_hardening.py`, `upstream/tests/test_clip_queue.py`), anything with a GPU, MuseTalk, a real microphone, and the server itself.

### Release note for 2026.11.10-6 (what an operator must know)

Note added 2026-11-24: the Duke lines below are true for 2026.11.10-6 only. The 2026-11-11 decision to keep the Duke test account on by default reversed them for later releases: a new database creates Duke enabled and no start switches it off. Before real student data run `sprintforge prof-disable Duke` (`docs/handbook/admin-guide.md` section 2).

- **First, before anyone tests or records with Duke (the 11 AM test and the 3 PM recording on 11 November): on the server run `~/.local/bin/sprintforge prof-enable Duke`. Afterwards run `~/.local/bin/sprintforge prof-disable Duke`.** The first start of this release turns the public Duke sign-in off once. Until the command is run, Duke with the test password gets "Wrong username or password." like a typo; the sign-in page adds a line that names the command. The Professor shortcut and ticket sign-in are not affected (`docs/professor-accounts.md`, Demo day).
- Duke can sign in as soon as the command has run, also when it was tried while it was off. Only a laptop that failed 20 sign-ins with no 15 minute pause between two of them waits; the page says how long (30 seconds at first).
- **Backups are made by hand: sprintforge backup**, before and after a recording session. It copies the database and the professor data (not the audio recordings) into the backups folder and keeps the newest five (`docs/handover-plan.md`, Backup and restore).
- Exam attempts reach the database only for a class list check-in with both consent boxes ticked (`db/README.md`, Status). `sprintforge db-backfill` copies the saved session files again.
- On the presenting laptop, after rebuilding `tools/sfopen`: `sfopen room check` says PASS or FAIL for the server answering, the certificate, the examiner voice and speech recognition (`docs/launcher.md`, Before a demo). It has not been run against the real server yet.
- **Building the 2026.11.10-6 kit: more than the usual pins change.** Besides ARCHIVE, SHA256, RELEASE and RELEASE_ID in the two runner files, the kit's `field-probe.py` must be regenerated: its own `RELEASE` and its whole `PINS` table (the SHA-256 of 20 files inside the release). Compared with the 2026.11.10-4 kit, seven of the pinned source files changed (`controller/edge.py`, `controller/gateway.py`, `controller/interview.py`, `controller/prof_accounts.py`, `controller/sfctl.py`, `controller/store.py`, `deploy/project/README.md`) and every built page file has a new hashed name. A table left from 2026.11.10-4 makes the probe report `active_release` and `served_frontend` as failed on the class server.
- Before a courier trip, on the laptop: `kitlint <kit folder>` (`tools/kitlint/README.md`) checks the finished kit: the sums, the archive, that the schema numbers in the kit's runner files agree with the migrations in the archive, and (check `probe-pins`) that `field-probe.py` names this release and pins the files that are in the archive. It passes on the 2026.11.10-4 kit. No kit for 2026.11.10-5 or 2026.11.10-6 existed when this was written, so it has not been run on one.
- Delete session in the Sessions tab now also removes the student's name and JAC card number from the database when it was that student's last session (`db/README.md`, Deleting a session). A backup made before the delete still holds them.

## State recorded 2026-10-26 (history)

Release **2026.10.26-2** was packaged from the October class integration and is now on SPRINTFORGE per the operator handoff. **Joseph Fenuku is today's sole box operator at 11:30; Pat is absent.** See [PUBLICATION.md](PUBLICATION.md) for the receipt and its limits.

As of 2026-10-26 (superseded by "Current state 2026-11-11" above): the box last reportedly ran **2026.10.19-1**. Later handoff notes say the 10/19 installation finished after the long-hostname TLS fix. The 10/20 feedback and interrupted setup reports below remain valid history. The 10/22 room move then exposed stale links and an unsupported live MuseTalk choice on the Wav2Lip box. Stop followed by Start was the advised link cure; a completed field verification was not recorded.

The 10/26 package contains the integrated teammate features, professor/app access fixes, room-address and TLS restart handling, offline mode, richer diagnostics, media checks, microphone cleanup and shared-box safeguards. Release -2 adds the startup Student/Professor chooser, separate locked role windows with no in-app switch, draft retention on reconnect/Submit failure, visible GTK startup progress, isolated self-test and setup/start exclusion. These source fixes still need today's real-box checks. Use [BOX-UPDATE-2026-10-26.md](BOX-UPDATE-2026-10-26.md) for installation, the failure playbook and evidence intake. Use invented student data only.

This docs task did not access the stick or the box. USB apply/readback, physical installation and acceptance must have their own receipts. The historical drive letter below is not a current target. Identify the actual SPRINTFORGE drive every time.

Known follow-up checks include the native window and shortcuts, audible media, microphone permission, saved answers, offline cold boot, room move and account/logout behavior. Save exam edits before changing tabs. Local evidence is retained after USB export, so export does not free box disk space. If sound is blocked, use normal browser permission controls or the on-box app and report the limitation.

## Council findings and current fix status

The council's **NO-GO for the promised teammate-only click-through handoff** applied to release 2026.10.26-1. The rcfix summary records role isolation, draft recovery, visible startup, self-test isolation and setup/start exclusion as fixed, with local checks, now packaged in -2. The chooser and removal of in-app role switching are included. The main SprintForge icon opens the chooser; direct role shortcuts skip it. Open both roles as separate windows and Alt+Tab only between recordings.

Rollback reconciliation remains **documented-only**. Follow the exact guide procedure and require the selected release, actual app status line and live process directories to agree. List-load failures, abandoned Live records and unsaved bank navigation remain open. Keep Allow Launching, terminal visibility, one-operator discipline, network/airgap commands and the revised code-6 playbook. Do not change saved settings for the isolated self-test. Drafts survive reconnect within the same window, not reload, closure or gateway restart. See [BOX-REVIEW-2026-10-26.md](BOX-REVIEW-2026-10-26.md) for each disposition. No new council acceptance or physical-box pass is claimed.

## Historical status as recorded on 2026-10-20

The sections below preserve the earlier evidence. Their phrases such as "current feedback update" refer to 20 October, not today's package.

## What this handoff provides

- Editable application and frontend source, Ubuntu installer, tests, Windows teammate helper, and repository-local skills.
- A guided path from USB report intake to sanitized GitHub feedback, feature work, and verified existing-stick code updates.
- The 20 October Ubuntu feedback update adapts selected Lite, background/check-in and redo features while preserving their original branches. Scope and limits are in [USB-UPDATE-2026-10-20.md](USB-UPDATE-2026-10-20.md).

## Actual Ubuntu box evidence

The first documented real-box install on 2026-10-19 copied the payload and installed the user units, then stopped during TLS initialization. Services were not started by that failed run.

New USB evidence collected on 20 October supersedes the earlier TLS failure as the latest box diagnostic. Report `class server-20261020-184640` has 12 doctor checks passed, zero failed and one skipped. Its separate self-test passed 8/8, with 25 fps and a 0.69-second first frame. Setup was interrupted before its final completion result, so these checks do not prove that the installer completed.

The current feedback update still requires an actual Ubuntu installation and final health/self-test result. Do not label the physical installation complete based on source tests, a Windows build, a sandbox, or USB hash verification.

The next operator should use the updated stick, read the setup plan, and collect the final report. Confirm health checks, self-test results, and the live application on the actual box.

## Local test evidence

Earlier audit results reported 81 builder tests, 40 intake tests, and 21 TLS tests with 3 skipped. Those are historical audit results, not a claim that every current handoff file was tested by those runs. Current publication checks and their source revision belong in `PUBLICATION.md`.

The local feedback-update checks include 142 controller feature tests passed, 82 builder tests passed, 23 updater tests with one skipped, two desktop installer tests passed, and focused Ubuntu path/access/governor/ASR checks. A browser using the compiled frontend, real edge/gateway and synthetic data verified professor sign-in, avatar metadata creation, a live session, saved history and denial of professor records to the student. No GPU generation or actual-box test of this new update is claimed. The external package receipt pins the exact committed release source.

## Operational limits

- GitHub does not contain the large model/wheel payload. A clone is not a complete offline installer. The update route needs the supported existing SPRINTFORGE stick.
- The Windows helper supports contributor setup and compatible stick updates. It does not prove full local GPU runtime readiness.
- Feedback collection is for test sessions. Screenshots may contain sensitive text and stay out of the default issue export.
- A prepared package, copied stick, successful Ubuntu install, and accepted feature are separate milestones.
- Repository access and local GitHub authentication must work under each teammate's own account.
- The physical SPRINTFORGE stick is mounted as D: for the feedback update. Its original `2026.10.19-1` payload passed full hash verification before packaging. The package/apply/readback receipts record the resulting USB state; actual Ubuntu installation and acceptance remain separate.
- The initial compatibility bridge recognizes `2026.10.19-1` only when its manifest SHA-256 is `f8a8138828fe61ee07972dcf6e40c13171712892bac9b18023fc9a0f92ea1ef1`, as recorded in `deploy/ubuntu/team-baselines.json`. A different or older image needs a reviewed compatible full rebuild before this update route can be used. Confirm the actual stick version; recovery does not convert an unsupported baseline into a compatible one.
- A change to `deploy/ubuntu/stick/launcher/sprintforge-setup.c` needs a rebuilt and verified native Linux launcher through the full build route. Copying changed C source does not rebuild the existing launcher executable.

## Privacy review before publication

Review found that the legacy demo assets also contained extra course-derived JSON fixtures. A marker saying that no real sessions were captured did not establish that every fixture was synthetic. The update build now regenerates demo JSON from the two approved invented sample banks and reuses voice clips only when the current text and voice settings match. An independent check on 2026-10-20 generated two consecutive demo versions: each had 53 files, only `sample-interview` and `sample-oral-exam` banks, empty sessions, no extra material/draft/session/export files, and no missing `/demo/` asset references. The second generation also verified that a new image can supply assets for a later update. This resolves the fixture privacy finding; it does not establish physical USB or Ubuntu installation success.

The source migration's included and omitted material is documented in [SOURCE-MIGRATION.md](SOURCE-MIGRATION.md).
