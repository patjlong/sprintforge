# Sprint 3 review (Draft)

**Status: Draft.** Not ready until Brendan (PO) confirms the goal and dates and each owner confirms
their rows. Commit facts below come from `git log` on the repository; everything else marked
"to confirm" is a placeholder, not a fact.

## Sprint goal

`<to confirm with Brendan (PO): one sentence from the Trello sprint list>`

The one written Sprint 3 plan in the repo is [DATABASE-PLAN.md](../../../../database/DATABASE-PLAN.md)
section 5 (the data work).

## Sprint dates

Unknown. Commit activity runs 2026-11-03 to 2026-11-09; there are no commits from 2026-10-27 to
2026-11-02, so the start date is unknown, and the end is probably the review day (2026-11-12). This
also decides whether the 2026-10-26 box work belongs to Sprint 2 or Sprint 3. Brendan confirms both
dates before this file is marked ready.

## Evidence table

Trello cards and demo steps are placeholders until the owners fill them in. The
[integration receipt](../../03-integrate/output/sprint-3-integration.md) records how the work came together.

| Work item | Owner | Test file | Demo step |
|---|---|---|---|
| `<to confirm>` (professor exam report) | Joseph `@josephfenuku52-ctrl` | `controller/test_session_report.py`, `controller/tests/test_edge.py` | `<to confirm>` |
| `<to confirm>` (index cards exam mode) | Joseph `@josephfenuku52-ctrl` | `controller/test_index_cards.py`, `upstream/web/src/sprintforge/studentFlow.test.js` | `<to confirm>` |
| `<to confirm>` (transcript visibility setting) | Cac `@cachcao` | `controller/test_transcript_visibility.py`; edits `controller/test_redo.py`, `studentFlow.test.js` | `<to confirm>` |
| `<to confirm>` (hands-free answers) | Cac `@cachcao` | `controller/test_hands_free.py`, `upstream/web/src/sprintforge/voiceTurn.test.js`; edits `studentFlow.test.js` | `<to confirm>` |
| `<to confirm>` (SQLite database and plan) | Sam `@SamRackn`, AI-assisted (`Co-Authored-By: Claude Opus 5.5`) | `controller/test_db.py` | `<to confirm>` |
| `<to confirm>` (combined feature build) | Rory `@rorykrajewski` | no new test file | `<to confirm>` |
| `<to confirm>` (combine index cards; course edits persisted in SQLite, migration 002; SQLite saves and transcripts) | Pat `@patjlong`, AI-assisted (`Co-Authored-By: Codex`) | `controller/test_db.py`, `controller/tests/test_gateway_internal.py` | `<to confirm>` |
| `<to confirm>` (Courier brand assets) | Pat `@patjlong`, AI-assisted (`Co-Authored-By: Claude Opus 5.5`) | `controller/tests/test_gateway_internal.py` | `<to confirm>` |
| `<to confirm>` (class server ports and `~/project` scripts) | Pat `@patjlong`, AI-assisted (`Co-Authored-By: Claude Opus 5.5`) | `controller/tests/test_station_ports.py`, `deploy/ubuntu/tests/test_ports.py`, `deploy/ubuntu/tests/test_project_scripts.py` | `<to confirm>` |

## Demo script

Follow [MANUAL-TEST-CHECKLIST.md](../../../../testing/MANUAL-TEST-CHECKLIST.md) and the
[demo script template](../references/demo-script-template.md). Steps: `<to write before 2026-11-12>`.

The checklist predates Sprint 3 (Joseph wrote it in October): it has no steps for index cards,
hands-free answers, transcript visibility or the exam report, and its section 1 installs on a clean
laptop, not the Room 2011 server. Demo steps for those features are written here before 2026-11-12.

## Done vs verified

| Item | Done at the Sprint 3 checkpoint | Verified (seen working on the Room 2011 server) |
|---|---|---|
| All rows above | The work was in the Sprint 3 integration and still awaited final class review. | Not yet. No server receipt exists; see stage 04. |

## Carried over

`<to confirm at the retro>`. Several features still awaited review at this checkpoint. Pat's
integration already included Cac's answer redo and Joseph's HTTP API tests and checklist. The team
still needed to confirm those as integrated.

## Professor feedback

Empty until the review on 2026-11-12.
