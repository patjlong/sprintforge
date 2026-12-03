# Sprint 3 contributions (Draft)

**Status: Draft. Pat confirms before this is marked ready**, and each teammate confirms their own row.

## How this was generated

Only from repository history, read only, on 2026-11-09:

- `git log --all --no-merges --numstat` for commits, lines and files. Merge commits are listed
  separately and not counted as authored lines.
- `gh pr list --state all` for pull requests (author is the GitHub account that opened the PR).
- Test files are counted where a commit first adds a file named `test_*.py` or `*.test.js` /
  `*.test.mjs` anywhere in history.

Pat's rows were recomputed after the 2026-11-09 push with `git log --remotes --no-merges --numstat`,
so they reflect the final class attribution.

Nothing here comes from Trello, standups or memory. Anything not in git or GitHub is a placeholder.
`Cac Cao` and `cachcao` are one person (commit name and GitHub merge name).

## Sprint 3 window (commits dated 2026-11-03 to 2026-11-09, dates inferred)

| Person | Commits (non-merge) | Lines +/- | Main files and features | Test files first added | Non-git work (owner confirms) |
|---|---|---|---|---|---|
| Joseph `@josephfenuku52-ctrl` | 4 | +2607 / -61 | `controller/session_report.py` (professor exam report), `controller/question_list.py`, `IndexCardBoard.vue`, `IndexCardFull.vue` (index cards mode) | `controller/test_session_report.py`, `controller/test_index_cards.py` | Sole box operator on 2026-10-26 (`docs/team/STATUS.md`; before the commit window); `<to confirm>` |
| Cac `@cachcao` | 2 | +952 / -54 | `voiceTurn.js`, `StudentView.vue`, `controller/interview.py` (hands-free answers, transcript visibility) | `controller/test_transcript_visibility.py`, `controller/test_hands_free.py`, `voiceTurn.test.js` | `<to confirm>` |
| Sam `@SamRackn` | 2 | +773 / -0 (plus 1 binary image) | `controller/db.py`, `db/migrations/001_init.sql`, `db/README.md`, `docs/database/DATABASE-PLAN.md` (SQLite database and plan) | `controller/test_db.py` | `<to confirm>` |
| Rory `@rorykrajewski` | 3 (plus integration merges) | +45 / -16 | `docs/Combined-Features.md`, `controller/gateway.py`, `Start-SprintForge.ps1`. Integrated the Sprint 3 features: resolved conflicts in 17 files and in `gateway.py` (per `git show --remerge-diff`) | none | `<to confirm>` |
| Pat `@patjlong` | 10 (plus integration merges) | +1700 / -132 (plus 8 binary images) | brand images, `SprintForgeShell.vue`, examiner audio (Courier brand); `controller/station_ports.py`, `controller/sfctl.py`, `deploy/ubuntu/sfsetup/ports.py`, `deploy/project/` (team port range, `~/project` scripts); `controller/store.py`, `controller/db.py`, `db/migrations/003_attempt_transcript.sql` (SQLite saves, enrolled transcripts) | `controller/tests/test_station_ports.py`, `deploy/ubuntu/tests/test_ports.py`, `deploy/ubuntu/tests/test_project_scripts.py` | `<to confirm>` |
| Brendan `@brendan5040` | 0 | 0 | none in git | none | PO work: `<Pat or Brendan to link Trello board, backlog and acceptance criteria>` |

Pat's index card integration also creates `controller/store.py` and migration
`db/migrations/002_course_catalog.sql`, persists professor course edits (`controller/catalog.py`), and
edits `deploy/ubuntu/export_allowlist.txt` and `controller/test_db.py` (+79 / -34 beyond the automatic
merge, per `git show --remerge-diff`). Those lines are not in Pat's +1700 / -132 above.

**AI-assisted work recorded on 2026-11-09.** The class history credits Codex on Pat's index card
integration, SQLite save isolation and enrolled transcript storage. It credits Claude Opus 5.5 on
Pat's Courier branding and server changes and on Sam's database and plan. These labels come from
co-author trailers in the class history.
Details: [integration receipt](../../03-integrate/output/sprint-3-integration.md) section 5.

## All history (for context)

| Person | Commits (non-merge) | Lines +/- | Test files first added |
|---|---|---|---|
| Pat, initial import (2026-09-29) | 1 | +161179 / -0 | 2 |
| Pat, work after the import | 17 | +64935 / -1772 | 47 |
| Joseph | 6 | +4749 / -110 | 5 |
| Rory | 5 | +2176 / -232 | 8 |
| Cac | 4 | +1579 / -81 | 5 |
| Sam | 2 | +773 / -0 | 1 |
| Brendan | 0 | 0 | 0 |

Rule for every row: first-added counts show who committed a file, not necessarily who wrote it.
Integration commits carry other people's work. For example, Pat's teammate integration first adds Joseph's HTTP API tests and manual checklist, and Cac's redo
test. Rory's Sprint 2 progress update first adds eight test files.

## Placeholders for Pat

- Trello cards per row: `<to confirm>`.
- Teammates' confirmed areas (owners table in [CONTRIBUTING.md](../../../../../CONTRIBUTING.md)): `<to confirm>`.

Footnote: lines added are a weak proxy for effort or value. Imports, merges, generated files and
binary assets inflate them; design, review, testing and PO work do not show up at all.
