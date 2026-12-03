# Sprint 3 integration receipt

Pat integrated the Sprint 3 server changes with AI assistance on 2026-11-09. This historical
receipt records the integration, review, fixes and release checks from that run.

## 1. Starting point

The integration started with the Courier brand work and already included Rory's combined feature
work and the index card integration. See the
[evidence table](../../05-review/output/sprint-3-review.md#evidence-table) for owners.

## 2. What was integrated

| Integrated change |
|---|
| Combine index cards with hands-free exams and persist professor course edits in SQLite (merge) |
| Preserve professor saves when SQLite is unavailable and isolate sample data |
| Store enrolled exam transcripts on the box and preserve professor-only review |
| Ship SprintForge Courier brand assets used by release 2026.11.09-1 (also the browser examiner-audio feature) |
| Move the box station into the team port range 8600-8699 |
| Write the team-range ports from sfsetup and refuse a foreign busy port |
| Add the `~/project` start.sh, stop.sh and README.md graders run |
| Document the class server ports and the grader flow |
| Refuse a rollback to a release that predates the team port range (review fix) |
| Fail start.sh when sprintforge started for this box only (review fix) |
| Show the box ports in the setup preview and correct the checklist notes (review fix) |

## 3. What was skipped, and why

No additional teammate branch was merged. Read-only comparison found newer versions already present,
mostly through Pat's 2026-10-20 integration with Joseph, Cac and Rory.

| Branch | Verdict | Why |
|---|---|---|
| Cac's answer time limit | skip, superseded | time limit already in the branch and extended; a merge gives 10 conflicts and rolls back newer code |
| Cac's answer redo | skip, superseded | redo fully present; a merge gives 12 conflicts |
| Contributor USB handoff | skip, superseded | newer versions of the remaining tests and CI checks were already present; 1 conflict in `controller/tests/test_edge.py` |
| Joseph's backgrounds and check-in | skip, superseded | features fully present; a merge gives 10 conflicts and brings back Windows-only paths |

Joseph's Windows Lite installer and runner files omitted from the server integration:

- `INSTALL.cmd`
- `windows-buttons/Install-SprintForge-Lite.ps1`, `windows-buttons/Make-Desktop-Shortcuts.ps1`,
  the Restart and Stop `.cmd` buttons and their 2 icons
- `run-tests.ps1`
- `.github/workflows/tests.yml` (an ubuntu-latest CI job; `team-checks.yml` runs the same tests)
- `config/team-setup/interview-config.json` (the demo exam preset only the Lite installer copied in)

The branch replaces them with `Team-Setup.cmd`/`.ps1`, `Stop-SprintForge.ps1`, `team-checks.yml`
and the Ubuntu desktop launchers. Joseph decides whether to keep his branch, and whether to repoint
`MANUAL-TEST-CHECKLIST.md` rows 1.1 to 1.4 or restore the preset (the checklist carries a dated note).

## 4. Review findings and fixes

Two review passes (regression, and compliance with the server administrator's Server Guide V2):

| Finding | Severity | Result |
|---|---|---|
| Rollback to a pre-range release never starts cleanly | major | fixed (refuse, or `--legacy-ports`) |
| `start.sh` reports success when only the box can reach the station | major | fixed (exit 3, address taken from sfctl output) |
| Setup preview still showed the old ports | minor | fixed |
| Runtime lives in `~/sprintforge`, no image or `compose.yaml` | major | **open**: documented only, waits on the server administrator |
| Three changes originally attributed to the coding tool | minor | resolved before the push, see section 5 |

## 5. Commit author correction

Pat directed the index-card integration, SQLite save isolation and enrolled transcript storage.
The class history credits Patrick Long as author and Codex as co-author on those changes. It credits
Patrick Long and Claude Opus 5.5 on the later integration work.

## 6. Tests

Final run after the fixes, on Windows with Python 3.12.10 and Node, working tree clean before and
after. The receipt records suites, not exact command lines; the CI commands are in
[CONTRIBUTING.md](../../../../../CONTRIBUTING.md) section 4.

| Suite | Result |
|---|---|
| `controller/tests` (`test_*.py`) | 345 run, OK, 11 skipped |
| `controller` top level (`test_*.py`) | 220 run, OK, 1 skipped |
| `controller/test_db.py` | 14 run, OK, 1 skipped (POSIX only); 14 pass in WSL Ubuntu 24.04 |
| `deploy/ubuntu/tests` (`test_*.py`) | 426 run, OK, 143 skipped (mostly Linux-only tests on Windows) |
| `tests/test_team*.py` | 40 run, OK |
| Node: team launcher plus the 5 sprintforge `.test.js` files | 50 pass, 0 fail |
| `python tools/team.py test` | exit 0, every suite OK (system Python; `.venv-team` absent) |
| `deploy/ubuntu/tests/test_project_scripts.py` under WSL Ubuntu 24.04 (`/bin/sh` is dash) | 12 run, OK, 1 skipped |

New tests in this integration: 14 in `controller/tests/test_station_ports.py` (ports, rollback),
12 in `deploy/ubuntu/tests/test_ports.py` (setup ports, preview) and 12 in
`deploy/ubuntu/tests/test_project_scripts.py` (the `~/project` scripts).

## 7. Not run

- Nothing ran on the Room 2011 server; no ssh, nothing installed there.
- `shellcheck` is not installed, so the shell scripts were not linted (they run under dash and
  Git's sh).
- `npm run build` was not run in the repository; the release build below built the dist.
- Under WSL, one `EdgeArgTests` case errors because the system Python lacks aiohttp; the same error
  happens without these changes.

## 8. Release

Release **2026.11.09-2** was built from the same source tree as the reviewed Sprint 3 integration. The kit's `first-run.py` rehearsal passed in WSL Ubuntu 24.04 (box ports
checked). Not done: the courier runtime in the kit is still the 2026.11.09-1 placeholder, so
`field-test.py` must not be run until it is re-pinned, and `field-probe.py` has not run against a
real install.

## 9. Left for people

- Pat: the server administrator's open questions in
  [room-2011-server.md](../../04-deploy/references/room-2011-server.md) section 9.
- Cac and Pat: confirm that the answer redo and USB contributor changes were superseded.
- Joseph: review the checklist rows in section 3.
