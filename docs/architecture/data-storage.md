# Where data lives

Every place SprintForge writes or reads exam data. Tiers follow
[DATABASE-PLAN.md](../database/DATABASE-PLAN.md) section 6: student answers, recordings and an
instructor's likeness and voice are Tier 1 and stay on the server.

On the box, `SF_DATA_DIR` moves every mutable path into one data folder; in a development folder the
paths are under the repo's `runtime/`. Both layouts are described at the top of `controller/sf_paths.py`.

| Store | Path | Written by | In git? | Student-data tier |
|---|---|---|---|---|
| SQLite database | `runtime/sprintforge.db` (box: `$SF_DATA_DIR/sprintforge.db`) | `controller/db.py` (migrations), `controller/store.py`; course edits through `controller/catalog.py` calling `store.sync_courses` (table `Course_T`) | No, `runtime/` is ignored | Tier 1 |
| Schema | `db/migrations/001_init.sql`, `002_course_catalog.sql` (course key for `Course_T`), `003_attempt_transcript.sql`, `004_professor_accounts.sql` (schema version 4) | humans; applied automatically at gateway start, or by `controller/db.py migrate` | Yes | none (structure only) |
| Invented sample rows | `db/seed/sample.sql` | humans | Yes | none (invented) |
| Interview sessions | `runtime/interview-sessions/*.json` (box: `$SF_DATA_DIR/sessions/`) | `controller/interview.py` | No | Tier 1 |
| Answer recordings | `$SF_DATA_DIR/recordings/` on the box; on Windows a per-checkout folder under `%LOCALAPPDATA%\SprintForge\recordings\`; otherwise under `runtime/`. Off the box, `SPRINTFORGE_RECORDINGS_ROOT` replaces the last two when set | `controller/recordings.py` | No (`*.wav`, `*.webm` ignored) | Tier 1 |
| Question banks | `config/question-banks/` (box: `$SF_DATA_DIR/banks/`, seeded once from the shipped samples) | professors through the UI, `controller/interview.py` (`save_bank`) | Samples only | none if invented; a real course bank is course material |
| Courses | `config/courses.json` (box: `$SF_DATA_DIR/courses.json`) | professors through the UI, `controller/catalog.py`; a relational copy goes to SQLite via `controller/store.py` | Sample only | none |
| Class lists | `runtime/rosters/<course id>.json` (box: `$SF_DATA_DIR/rosters/`), imported from a CSV | professors through the UI, `controller/identity.py` (`ClassLists`) | No | Tier 1 (names and JAC card numbers) |
| Attempts | `runtime/attempts/` (box: `$SF_DATA_DIR/attempts/`) | `controller/identity.py` (`Attempts`: every start of an exam per JAC card number, kept even when a session is deleted, plus allowed retakes) | No | Tier 1 |
| Consent | Inside each session JSON (`consent`: document version, both boxes, `confirmed_at`); copied to `Session_T.ConsentRecord` (the version) and `ConsentDateTime` | `controller/consent.py`, `controller/interview.py` | No | Tier 1 |
| Backups | `$SF_HOME/backups/<UTC time>/` on the box: `sprintforge.db` and `data.tar.gz` (sessions, class lists, attempts, banks, `courses.json`, the saved setup); the newest 5 are kept, on the same disk. Recordings, materials, avatars and clips are not included | `sprintforge backup` (`controller/sfctl.py`) | No | Tier 1 |

The ERD the schema was built from: `docs/diagrams/sprintforge_erd.png`. How to run, check and back up
the database: [db/README.md](../../db/README.md). Every table, column and JSON key, with invented
examples: the [data dictionary](../handbook/data-dictionary.md). The JSON files are the source of
truth; the database is a copy that `sprintforge db-backfill` can rebuild.

## Rules

- Never commit a `.db` file, a backup, a SQL dump of real rows, a session JSON or a recording.
- Sample data in the repo is invented.
- Do not name a new folder `runtime`, `sessions`, `logs` or `reports` inside the repo: `.gitignore`
  drops those names, so files there silently never reach git.
- Recordings: DATABASE-PLAN.md section 6 says they all live in `runtime/`; on Windows development
  machines `controller/recordings.py` writes them under `%LOCALAPPDATA%` instead (table above).
  Neither location is in git.
