# SprintForge database

SQLite, built from the team's logical ERD (`docs/diagrams/sprintforge_erd.png`). Table and constraint
names follow Hoffer, *Modern Database Management* 13th ed., Figure 4-6 (`Person_T`, `Person_PK`,
`Section_FK1`).

Open decisions, the sprint 3 plan and the rules for adding new data features are in
[`docs/database/DATABASE-PLAN.md`](../docs/database/DATABASE-PLAN.md). Every table and column, with
its meaning and an invented example, is in the
[data dictionary](../docs/handbook/data-dictionary.md); `python tools/data_dictionary.py --check
docs/handbook/data-dictionary.md` fails when the two drift apart.

## Where things live

| What | Where | In git? |
|---|---|---|
| Table definitions | `db/migrations/001_init.sql` to `004_professor_accounts.sql` | Yes |
| Invented sample rows | `db/seed/sample.sql` | Yes |
| Code that builds and updates the database | `controller/db.py` | Yes |
| The database itself, with real data | `runtime/sprintforge.db` on the server | **No.** `runtime/` is ignored |

Student data is Tier 1. It stays on the server. Never commit a `.db` file or a dump of real rows.

## First run on the Ubuntu server

From the SprintForge folder, after a release is installed over SSH
([deployment guide](../docs/handbook/deployment.md)):

```bash
gateway-venv/bin/python controller/test_db.py         # 29 checks on throwaway databases
gateway-venv/bin/python controller/db.py migrate      # creates runtime/sprintforge.db
gateway-venv/bin/python controller/db.py check        # should print: No problems found.
gateway-venv/bin/python controller/db.py status       # schema version and row counts
```

You can skip `migrate`: the gateway runs it on every start and logs `database_ready` to its session
log. To try the database with invented data, run `db.py seed` once on an empty database.

To look inside by hand, install the command-line tool (`sudo apt install sqlite3`) and run
`sqlite3 runtime/sprintforge.db`, then `.tables` or a `SELECT`. The app does not need this tool.

## Changing the schema

`004_professor_accounts.sql` holds the professor accounts for the sign-in form (`controller/prof_accounts.py`,
`docs/professor-accounts.md`). `db.py seed` ignores those tables: the test account is not sample data.

Never edit a migration that has already run on the server. Add the next file instead. The schema is
at version 4, so the next file in `db/migrations/` is numbered 005 (for example `005_add_exam_notes.sql`).
Then run `python controller/test_db.py`, update the data dictionary and run its `--check`. On the next start
the gateway applies it once. Files must be numbered 001, 002, ... with no gaps.

## Backups

On the server, use the built-in command instead of `sqlite3`. It needs no extra tool:

```bash
~/.local/bin/sprintforge stop
~/.local/bin/sprintforge backup        # database, sessions, class lists, attempts, banks, courses, setup
~/.local/bin/sprintforge start
```

It writes a dated folder under `$SF_HOME/backups/` and keeps the newest five. It does not copy
recordings, materials, avatars or clips, and the copies stay on the same disk. Restore steps and those
limits: [administrator guide](../docs/handbook/admin-guide.md), section 4. Keep backups on the server;
a release carries code only.

## Status: what is live (release 2026.11.10-6)

The JSON files remain the source of truth. The database holds a relational copy of part of them,
written by `controller/store.py`, the only module that runs SQL for the app's own data:

| Data | Tables | Written when |
|---|---|---|
| The course catalog | `Course_T` | On gateway start and on every course save |
| Professor accounts | `ProfessorAccount_T`, `ProfessorAccountMeta_T` | By `controller/prof_accounts.py` (`docs/professor-accounts.md`) |
| Exam attempts and their transcripts | `Session_T`, `SessionTurn_T`, read through the `ProfessorAttemptTranscript` view | On every save of a session, after the JSON file is written |
| What an attempt needs around it | `Person_T`, `Student_T`, `Instructor_T`, `Section_T`, `Exam_T`, `Enrollment_T` | The first time an attempt needs the row |

Nothing reads the attempt rows back yet: Professor View still reads the JSON session files. A
database error never fails a student's turn. It is logged as `attempt_database_sync_pending` and the
next save copies the attempt again.

**Which attempts are copied.** Only a session that was checked in against the class list, has both
consent boxes ticked, is not the setup self-test and carries a nine digit JAC card number. Anything
else creates no rows, by design. So for a demo: in Setup choose class list check-in and upload a
class list, and have the student tick both consent boxes. With check-in off the exam still runs and
is saved to JSON, and the database shows no attempt.

**Enrollment is derived.** `identity.py` already matched the student's name and JAC card number to
the class list before the session started, so the copy creates the student and the enrollment row
from the session. There is no longer a rule at this level that refuses a student who is missing
from `Enrollment_T`. One section per course is used.

**Placeholder emails.** `Person_T.Email` is `NOT NULL UNIQUE` and the app holds no email addresses.
Rows created by the copy use `jac-<JAC number>@students.sprintforge.invalid` for a student and
`account-<account id>@professor.sprintforge.invalid` (or `unassigned@professor.sprintforge.invalid`)
for the instructor of a section. `.invalid` is a reserved domain: these are never shown or mailed.

**Deleting a session.** Delete session in the Sessions tab removes the attempt and its turns from
the database. When it was that student's last attempt, the student's `Person_T`, `Student_T` and
`Enrollment_T` rows created by the copy are removed too, so no name or JAC card number stays behind.
The course, section, exam and placeholder instructor rows stay. A backup made earlier with
`sprintforge backup` still holds what it held when it was made.

**Rebuilding the copy.** The rows are derived data and can be rebuilt from the session files at any
time. It prints three counts and nothing from inside the files, and is safe to run again:

```bash
~/.local/bin/sprintforge db-backfill                       # on the server
gateway-venv/bin/python controller/db.py backfill          # the same, from the SprintForge folder
```

**Starting together.** The edge and the gateway may both open a new database at the same moment.
`db.py migrate` takes one write lock for the whole run and a caller that finds the file locked waits
and tries again, so exactly one of them applies the schema.
