# How to add a database migration

Owner: TO ASSIGN

Written 2026-11-24 from the source. The schema is at version 4 (`db/migrations/001_init.sql` to
`db/migrations/004_professor_accounts.sql`). **The next migration is `005_<name>.sql`.**

## How migrations run

`controller/db.py` reads every numbered file in `db/migrations/` (`001_init.sql`, `002_...`) in number order and applies each one above the
database's `PRAGMA user_version`, all under one `BEGIN IMMEDIATE`, then sets `user_version` to the new number. Both
the gateway (`prepare_database`) and the edge (through `prof_accounts`) call it at start, so a new migration runs on
the server the first time the new release starts. Numbers must run 001, 002, ... with no gap or repeat, or
`db.migrations` refuses to start.

Remember that SQLite is a mirror: the session JSON files are the record (see
[architecture.md](../architecture.md), section 2). A new column the app writes must be written by
`controller/store.py`, the only module that writes application rows.

## Rules

1. **Never edit 001 to 004.** They have already run on the server; an edit would never be applied there and the
   laptop and server schemas would split. Change things with a new file.
2. One migration per change, named for what it does: `005_exam_notes.sql`, not `005_update.sql`.
3. SQLite `ALTER TABLE` can add a column but not change or drop one. For anything bigger, create a new table, copy,
   drop and rename inside the migration, and test it on a copy of a real-shaped database with invented rows.
4. Use the house style from `001_init.sql`: table names end in `_T`, named constraints (`Table_PK`, `Table_FK1`),
   times as ISO 8601 text in UTC, durations in integer seconds, files as paths (never contents).
5. In `controller/store.py`, **name the columns** in every INSERT. A positional INSERT breaks as soon as a column is
   added.
6. Invented data only, in the seed and the tests.

## Worked example (illustrative)

Add a free-text professor note to each exam.

1. Create `005_exam_notes.sql` in `db/migrations/`:

   ```sql
   -- 005: a professor's private note on an exam (shown only in the professor console).
   ALTER TABLE Exam_T ADD COLUMN ProfessorNote TEXT;
   ```

2. Write it from `controller/store.py` where exams are mirrored, with named columns.
3. Update the tests that pin the schema: `controller/test_db.py` expects `db.migrate` to return `[1, 2, 3, 4]` and
   `db.version` to be 4, and lists every table. Make them `[1, 2, 3, 4, 5]` and 5.
4. Update the [data dictionary](../data-dictionary.md): add the column with its type, meaning and an invented
   example. `python tools/data_dictionary.py --check docs/handbook/data-dictionary.md` fails until you do.
5. If the release kit checks schema numbers (`tools/kitlint` compares the kit's runner files with the migrations in
   the archive), the kit must say version 5. See [deployment.md](../deployment.md).

## Tests to run

```
python -B -m unittest discover -s controller -p "test_*.py"
python -B -m unittest discover -s controller/tests -p "test_*.py"
python tools/data_dictionary.py --check docs/handbook/data-dictionary.md
```

Then migrate a throwaway database: `python controller/db.py --help` lists the status, check and seed commands.

## Warnings

- `db/migrations/*.sql` and `controller/store.py` are **release-pinned**: tick the box in the PR template.
- Take a backup on the server before the first start of a release with a new migration (`sprintforge backup`; see
  [admin-guide.md](../admin-guide.md)). There is no down migration; rolling the app back does not roll the schema
  back.
- `db/migrations/` ships to the server; it is on the export allowlist.

## PR checklist

- [ ] New file `005_<name>.sql` (or the next free number); 001 to 004 untouched.
- [ ] `controller/store.py` writes the new columns by name.
- [ ] `controller/test_db.py` version and table list updated.
- [ ] Data dictionary updated and its check passes.
- [ ] The PR says a backup is needed before the release starts, and the kit's schema number changes.
- [ ] Release-pinned box ticked.
