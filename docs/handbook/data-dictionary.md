# Data dictionary

Owner: TO ASSIGN

Written 2026-11-24 for the Handover Package. Every table, view and column of the SQLite schema (schema
version 4, migrations 001 to 004), the JSON files that are the real record, and the keys the web page keeps
in the browser.

How to read the labels:

- **From source (file)**: read in this repository on 2026-11-24. Not looked at on the class server.
- **Seen on server (date, source)**: a person or the server's own self-test saw it, with the record named.
- **Inferred**: a conclusion from the code that nobody has checked.

Nothing in this page was checked on the class server for this page. Every example value is invented
(JAC card numbers in the style 000000001, names like "Alex Example").

## Keep it true

`tools/data_dictionary.py` builds a throwaway database with `controller/db.py` (the same `migrate()` the
gateway runs) and compares it with this page:

```text
python tools/data_dictionary.py --check docs/handbook/data-dictionary.md
python tools/data_dictionary.py --skeleton
```

`--check` fails when a table, view or column exists in the schema with no row here, when a row here names
something that does not exist, or when a Type cell no longer matches the declared type. It runs in CI through
`tests/test_team_data_dictionary.py` (the `tests/test_team*.py` suite). `--skeleton` prints every table with
its types, keys, UNIQUE, CHECK and foreign keys, as a start for the section of a new table. A new migration
(the next one is 005; never edit 001 to 004) must come with its rows on this page, and a migration that adds
or drops a table must also update the "Of the N tables" count below (the same test checks it).

## The big picture

From source (`controller/store.py`, `controller/interview.py`, `db/README.md`):

- The **JSON files are the record.** `InterviewEngine._save` writes the session JSON first, then asks
  `store.save_attempt` for a relational copy, then writes a Markdown transcript next to the JSON.
- The **database is a mirror** plus the professor accounts. A database error never fails a student's turn: it
  is logged as `attempt_database_sync_pending` and the next save (or `sprintforge db-backfill`) copies the
  attempt again. Professor View reads the JSON files, not the database.
- **Only some attempts are copied**: a class list check-in, both consent boxes ticked, not the setup self-test,
  and a nine digit JAC card number. Anything else creates no rows, by design.
- Of the **22 tables, 11 are LIVE** (the app writes them) and **11 are PLANNED**: they come from the team's
  logical ERD (`docs/diagrams/sprintforge_erd.png`) and only `db/seed/sample.sql` fills them. No module in
  `controller/` reads or writes a PLANNED table.
- Dates and times are TEXT in ISO 8601, UTC; durations are INTEGER seconds; files are stored as paths, never
  as contents (`db/migrations/001_init.sql` header).

### Data tiers and retention

Tiers follow `docs/database/DATABASE-PLAN.md` section 6: student answers, recordings and an instructor's
likeness and voice are Tier 1 and stay on the server. Retention, from source:

- There is **no automatic retention or purge.** `Recording_T.DeleteAfterDate` exists but nothing sets or
  reads it.
- Rows stay until a professor deletes the session in the Sessions tab. That calls `store.remove_attempt`
  (`controller/interview.py`, delete_session), which deletes the `Session_T` row and its turns, and the
  student's own `Person_T`, `Student_T` and `Enrollment_T` rows when it was that student's last attempt.
  Course, section, exam and placeholder instructor rows stay.
- `sprintforge backup` copies the database file; the newest five backups are kept, and a backup still holds
  what it held when it was made (`docs/handbook/admin-guide.md`, backup section).
- The attempt registry file (`$SF_DATA_DIR/attempts/`) keeps every start per JAC card number even after a
  session is deleted (`controller/identity.py`, Attempts). Deleting a student's data on request must cover it
  too; see `docs/handover-plan.md` section 4.

### Writers at a glance

| Writer (from source) | Tables it writes | When |
|---|---|---|
| `store.sync_courses` (called by `controller/catalog.py`) | Course_T | Gateway start and every course save |
| `store.ensure_context` (inside save_attempt) | Course_T, Section_T, Exam_T, Person_T, Student_T, Instructor_T, Enrollment_T | The first time an attempt needs the row |
| `store.save_attempt` | Session_T, SessionTurn_T | Every save of a copied session, after the JSON file |
| `store.remove_attempt` | Session_T (delete), Person_T (delete; cascades to Student_T, Enrollment_T, SessionTurn_T) | Delete session in the Sessions tab |
| `store.backfill` (`sprintforge db-backfill`, `controller/db.py backfill`) | the same as save_attempt | By hand |
| `controller/prof_accounts.py` | ProfessorAccount_T, ProfessorAccountMeta_T | Sign-in, the prof-* commands, the sign-up page, first start |
| `controller/db.py seed` (`db/seed/sample.sql`) | invented rows in every table except the two account tables | By hand, empty database only |

## LIVE tables

### Table: Person_T

LIVE. Writer: `store.ensure_context`; delete by `store.remove_attempt`. Tier 1 (a student's name). From source
(`db/migrations/001_init.sql`, `controller/store.py`). The supertype of Instructor_T and Student_T.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| PersonID | INTEGER | PK, NOT NULL | written | Row id; SQLite assigns it | 41 |
| FirstName | TEXT | NOT NULL | written | Student: the first name typed at check-in. Instructor: always "Professor" | Alex |
| LastName | TEXT | NOT NULL | written | Student: the last name typed, or the last four JAC digits when none. Instructor: "account N" or "unassigned" | Example |
| Email | TEXT | NOT NULL, UNIQUE | written | A placeholder, because the app holds no email address: `jac-<JAC>@students.sprintforge.invalid` or `account-<id>@professor.sprintforge.invalid` (or `unassigned@professor.sprintforge.invalid`). `.invalid` is a reserved domain: never shown, never mailed | jac-000000001@students.sprintforge.invalid |
| PersonType | TEXT | NOT NULL, CHECK in ('Instructor', 'Student') | written | Subtype discriminator; treated as disjoint (DATABASE-PLAN D11) | Student |

### Table: Instructor_T

LIVE (key only). Writer: `store.ensure_context` inserts the id of a placeholder instructor for a new section.
Tier 1 if the planned file columns are ever used (likeness and voice). From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| InstructorID | INTEGER | PK, NOT NULL, FK Person_T.PersonID ON DELETE CASCADE | written | Same value as the Person_T row | 7 |
| Department | TEXT | | unused | Never written by the app | (null) |
| AvatarImage | TEXT | | unused | Planned file path of the instructor's likeness; never written | (null) |
| VoiceAudio | TEXT | | unused | Planned file path of a voice sample; never written | (null) |
| ConsentForm | TEXT | | unused | Planned file path of the instructor's consent form; never written | (null) |

### Table: Student_T

LIVE. Writer: `store.ensure_context`; removed with its Person_T row by `store.remove_attempt`. Tier 1 (JAC
card number). From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| StudentID | INTEGER | PK, NOT NULL, FK Person_T.PersonID ON DELETE CASCADE | written | Same value as the Person_T row | 41 |
| Major | TEXT | | unused | Never written | (null) |
| ConsentForm | TEXT | | unused | Never written; consent lives in Session_T and the session JSON | (null) |
| AppStudentKey | TEXT | UNIQUE | written | The nine digit JAC card number (migration 003) | 000000001 |

### Table: Course_T

LIVE. Writers: `store.sync_courses` and `store.ensure_context`. Not student data. From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| CourseID | INTEGER | PK, NOT NULL | written | Row id | 3 |
| CourseTitle | TEXT | NOT NULL | written | Title from `courses.json` | Sample course: Systems Analysis and Design |
| CourseCode | TEXT | | written | The ERD's "Course" attribute, renamed (DATABASE-PLAN D12) | SAMPLE 454 |
| AppCourseKey | TEXT | UNIQUE | written | The course id in `courses.json` (migration 002), the stable slug | sample-sad |

### Table: Section_T

LIVE. Writer: `store.ensure_context`. One section per course is used: the lookup takes MIN(SectionID). From
source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| SectionID | INTEGER | PK, NOT NULL | written | Row id | 5 |
| CourseID | INTEGER | NOT NULL, FK Course_T.CourseID ON DELETE RESTRICT | written | The course | 3 |
| InstructorID | INTEGER | NOT NULL, FK Instructor_T.InstructorID ON DELETE RESTRICT | written | The placeholder instructor for the course owner's account | 7 |

### Table: Enrollment_T

LIVE. Writer: `store.ensure_context`, derived from a session that already passed the class list check
(`controller/identity.py`). It decides nothing about who may sit an exam. Tier 1. From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| SectionID | INTEGER | PK part 1, NOT NULL, FK Section_T.SectionID ON DELETE CASCADE | written | The section | 5 |
| StudentID | INTEGER | PK part 2, NOT NULL, FK Student_T.StudentID ON DELETE CASCADE | written | The student | 41 |

### Table: Exam_T

LIVE (three columns). Writer: `store.ensure_context`. Not student data. From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| ExamID | INTEGER | PK, NOT NULL | written | Row id | 9 |
| SectionID | INTEGER | NOT NULL, FK Section_T.SectionID ON DELETE RESTRICT, UNIQUE with AppExamKey | written | The section | 5 |
| ExamTitle | TEXT | NOT NULL | written | Exam title from the catalog; updated when it changes | Midterm oral exam (sample) |
| ExamStartTime | TEXT | | unused | Planned window start; never written | (null) |
| ExamCloseTime | TEXT | | unused | Planned window end; CHECK close later than start; never written | (null) |
| QuestionCount | INTEGER | CHECK null or > 0 | unused | Never written; the count lives in the saved setup | (null) |
| Avatar | TEXT | | unused | Planned avatar id (`config/avatars.json`); never written | (null) |
| ExamTimeLimit | INTEGER | CHECK null or > 0 | unused | Planned limit in seconds; never written | (null) |
| AppExamKey | TEXT | UNIQUE with SectionID | written | The exam id in the catalog (migration 003) | oral-midterm |

### Table: Session_T

LIVE. Writer: `store.save_attempt` (upsert by SessionCode); delete by `store.remove_attempt`. Tier 1. From
source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| SessionID | INTEGER | PK, NOT NULL | written | Row id | 12 |
| ExamID | INTEGER | NOT NULL, FK Exam_T.ExamID ON DELETE RESTRICT | written | The exam | 9 |
| StudentID | INTEGER | NOT NULL, FK Student_T.StudentID ON DELETE RESTRICT | written | The student | 41 |
| StartDateTime | TEXT | | written | The session JSON `created` | 2026-12-01T14:05:00+00:00 |
| EndDateTime | TEXT | CHECK not before StartDateTime | written | The session JSON `ended.at`; null while active | 2026-12-01T14:19:30+00:00 |
| SessionStatus | TEXT | NOT NULL | written | `active` or `done`, from the session JSON | done |
| VerificationMethod | TEXT | | written | Always `class_list`: only class list check-ins are copied | class_list |
| ConsentRecord | TEXT | | written | Holds the consent document VERSION, not a record or a file (`controller/consent.py`) | prototype-sam-v4-2026-11-05 |
| ConsentDateTime | TEXT | | written | The consent `confirmed_at` | 2026-12-01T14:04:41+00:00 |
| SessionCode | TEXT | UNIQUE | written | The interview session id: start time plus 128 random bits (migration 003) | 20261201-140500-0123456789abcdef0123456789abcdef |

### Table: SessionTurn_T

LIVE. Writer: `store.save_attempt` (upsert of every turn, then removal of turns past the last). Tier 1 (what
the student said). From source (`db/migrations/003_attempt_transcript.sql`, `controller/interview.py`).

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| SessionID | INTEGER | PK part 1, NOT NULL, FK Session_T.SessionID ON DELETE CASCADE | written | The session | 12 |
| TurnNumber | INTEGER | PK part 2, NOT NULL, CHECK >= 1 | written | Position in the session's turns, from 1 | 4 |
| Speaker | TEXT | NOT NULL | written | `avatar` or `student` | student |
| TurnKind | TEXT | NOT NULL | written | One of the values in the next table | answer |
| TurnText | TEXT | NOT NULL | written | What was said (the transcript for a spoken answer) | A use case shows one goal of one actor. |
| QuestionCode | TEXT | | written | The bank question id the turn belongs to | q2 |
| TurnTime | TEXT | | written | When the turn was saved (session JSON `t`) | 2026-12-01T14:08:12+00:00 |
| AudioPath | TEXT | | written | Absolute path of the answer WAV, only when the student agreed to audio being saved | (a path under the recordings folder) |
| Superseded | INTEGER | NOT NULL, DEFAULT 0 | written | 1 when the turn was withdrawn or undone (a redo) | 0 |

TurnKind values, from source (`controller/interview.py`, every `_say` call and the two student turn
builders). Nothing in the schema enforces this list.

| Speaker | TurnKind | When |
|---|---|---|
| avatar | opening | The bank's opening line, and the hands-free redo tip |
| avatar | question | A bank question |
| avatar | follow_up | A written or model-written follow-up |
| avatar | rephrase | After a clarify request (at most two per question) |
| avatar | redirect | After an off-topic reply (at most one per question) |
| avatar | repeat | The last question said again |
| avatar | transition | "Thanks. Next question." and the two other fixed transitions |
| avatar | board | Index cards: the board opening and card lines |
| avatar | resume | Picking an exam up again |
| avatar | redo | A redo the student asked for |
| avatar | redo_refused | No redos left |
| avatar | closing | The end of the exam |
| student | answer | An answer, typed or spoken |
| student | redo_request | The student asked to redo |
| student | time_up | The time limit ended the answer |

### View: ProfessorAttemptTranscript

LIVE but **nothing reads it** (from source: no module in `controller/` selects from it). One row per turn of
a copied attempt, joining Session_T, Student_T, Exam_T, Section_T, Course_T and SessionTurn_T (migration 003).

| Column | Type | Meaning |
|---|---|---|
| SessionCode | (view) | Session_T.SessionCode |
| AppStudentKey | (view) | Student_T.AppStudentKey (the JAC card number) |
| AppCourseKey | (view) | Course_T.AppCourseKey |
| AppExamKey | (view) | Exam_T.AppExamKey |
| SessionStatus | (view) | Session_T.SessionStatus |
| TurnNumber | (view) | SessionTurn_T.TurnNumber |
| Speaker | (view) | SessionTurn_T.Speaker |
| TurnKind | (view) | SessionTurn_T.TurnKind |
| TurnText | (view) | SessionTurn_T.TurnText |
| AudioPath | (view) | SessionTurn_T.AudioPath |
| Superseded | (view) | SessionTurn_T.Superseded |

### Table: ProfessorAccount_T

LIVE. Writer: `controller/prof_accounts.py` (migration 004; `docs/professor-accounts.md` is the operator
guide). Not student data, but it holds password hashes: never copy the database off the server. From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| AccountID | INTEGER | PK, NOT NULL | written | Account id; the owner number on courses, exams and sessions | 2 |
| Username | TEXT | NOT NULL, COLLATE NOCASE, UNIQUE | written | Sign-in name, unique without regard to case | aexample |
| DisplayName | TEXT | NOT NULL | written | The name Professor View shows | Professor Example |
| PasswordHash | TEXT | NOT NULL | written | `scrypt$n$r$p$salt$key` (base64); never printed or logged | (a hash; never copy one) |
| PasswordVersion | INTEGER | NOT NULL, DEFAULT 1, CHECK >= 1 | written | Goes up on every password change and every disable; signs earlier cookies out | 1 |
| IsTest | INTEGER | NOT NULL, DEFAULT 0, CHECK in (0, 1) | written | 1 for the public test account Duke | 0 |
| CreatedAt | TEXT | NOT NULL | written | When the account was made | 2026-12-01T13:00:00+00:00 |
| DisabledAt | TEXT | | written | Set by prof-disable; null when the account may sign in | (null) |
| FailedAttempts | INTEGER | NOT NULL, DEFAULT 0, CHECK >= 0 | written | Failures in a row; 5 starts a lockout | 0 |
| LockedUntil | REAL | | written | Unix seconds until the lockout ends (30 s, doubling, at most 15 minutes) | (null) |
| LockoutCount | INTEGER | NOT NULL, DEFAULT 0, CHECK >= 0 | written | Lockouts so far; a day without failures forgets them | 0 |
| LastFailedAt | REAL | | written | Unix seconds of the last failure | (null) |
| InstructorID | INTEGER | FK Instructor_T.InstructorID ON DELETE SET NULL | unused | Optional link to the teaching record; no code sets it today | (null) |

### Table: ProfessorAccountMeta_T

LIVE. Writer: `controller/prof_accounts.py`. Key and value pairs about the accounts table. From source.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| MetaKey | TEXT | PK, NOT NULL | written | One of the keys below | test_account_seeded |
| MetaValue | TEXT | NOT NULL | written | The value, as text | 1 |

Meta keys, from source (`controller/prof_accounts.py` constants):

| MetaKey | Meaning |
|---|---|
| test_account_seeded | The Duke test account was created once and is never created again |
| legacy_owner | The account that owns records saved before accounts existed (the Duke account) |
| test_account_off_20261111 | Written once, when the public Duke sign-in is switched off in this database: by release 2026.11.10-6, or by later releases only when SF_SEED_TEST_ACCOUNT=0 (`controller/prof_accounts.py` `_turn_public_test_account_off_once`) |
| last_unknown_sign_in | Written on a sign-in with an unknown username, so the answer time matches a real account |
| web_signup:N | Account N was made on the page's Create account form |

## PLANNED tables (ERD placeholders)

From source: these 11 tables come from the team's ERD (`db/migrations/001_init.sql`). Only
`db/seed/sample.sql` inserts into them, and no module in `controller/` reads or writes them. Next year's team
decides whether to fill them or reshape them in migration 005 (`docs/handbook/roadmap.md`). Every column is
**unused** today; the meanings are the ERD's intent.

### Table: ExamDocument_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| DocumentID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| CourseID | INTEGER | NOT NULL, FK Course_T.CourseID ON DELETE RESTRICT | unused | The course the material belongs to | 3 |
| CourseDocument | TEXT | | unused | File path of an uploaded course document | (a path) |
| QuestionBank | TEXT | | unused | The question bank the document fed | sample-oral-exam |

### Table: QuestionEssential_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| QuestionID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| DocumentID | INTEGER | FK ExamDocument_T.DocumentID ON DELETE SET NULL | unused | Source document; null for a hand-written question | (null) |
| QuestionText | TEXT | NOT NULL | unused | The question | What is a use case? |
| DifficultyLevel | TEXT | | unused | Free text | medium |

### Table: Recording_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| RecordingID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| SessionID | INTEGER | NOT NULL, UNIQUE, FK Session_T.SessionID ON DELETE CASCADE | unused | One recording per session | 12 |
| FullAudioFilePath | TEXT | | unused | Path of the full audio | (a path) |
| FullVideoFilePath | TEXT | | unused | Path of the full video | (a path) |
| FullDurationTime | INTEGER | | unused | Seconds | 870 |
| FullRecordedDateTime | TEXT | | unused | When it was recorded | 2026-12-01T14:05:00+00:00 |
| DeleteAfterDate | TEXT | | unused | Retention date; nothing sets or enforces it (DATABASE-PLAN D14) | (null) |

### Table: Clip_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| ClipID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| RecordingID | INTEGER | NOT NULL, FK Recording_T.RecordingID ON DELETE CASCADE | unused | The recording | 1 |
| ClipFilePath | TEXT | | unused | Path of the clip | (a path) |
| ClipDurationTime | INTEGER | | unused | Seconds | 42 |
| RecordedDateTime | TEXT | | unused | When | 2026-12-01T14:06:00+00:00 |

### Table: Transcript_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| AudioTranscriptID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| RecordingID | INTEGER | NOT NULL, UNIQUE, FK Recording_T.RecordingID ON DELETE CASCADE | unused | One transcript per recording | 1 |
| AudioTranscriptionPath | TEXT | | unused | Path of a transcript file | (a path) |
| AudioTranscriptionText | TEXT | | unused | The text | (text) |

### Table: SessionQuestion_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| SessionQuestionID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| SessionID | INTEGER | NOT NULL, FK Session_T.SessionID ON DELETE CASCADE, UNIQUE with SequenceNumber | unused | The session | 12 |
| QuestionID | INTEGER | NOT NULL, FK QuestionEssential_T.QuestionID ON DELETE RESTRICT | unused | The question asked | 1 |
| SequenceNumber | INTEGER | NOT NULL, CHECK > 0, UNIQUE with SessionID | unused | Order within the session | 1 |
| QuestionStartTime | TEXT | | unused | When it was asked | 2026-12-01T14:05:10+00:00 |
| InstructorComment | TEXT | | unused | A professor's note | (text) |

### Table: ModelAnswer_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| ModelAnswerID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| SessionQuestionID | INTEGER | NOT NULL, UNIQUE, FK SessionQuestion_T.SessionQuestionID ON DELETE CASCADE | unused | One per asked question | 1 |
| ConfidenceScore | REAL | | unused | A model confidence; never a grade | 0.8 |

### Table: FollowUp_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| FollowUpQuestionID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| QuestionID | INTEGER | NOT NULL, FK QuestionEssential_T.QuestionID ON DELETE CASCADE | unused | The question it follows | 1 |
| ModelAnswerID | INTEGER | NOT NULL, FK ModelAnswer_T.ModelAnswerID ON DELETE CASCADE | unused | The model answer it came from | 1 |
| QuestionText | TEXT | NOT NULL | unused | The follow-up | Can you give an example? |
| DifficultyLevel | TEXT | | unused | Free text | medium |

### Table: Interaction_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| InteractionID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| SessionQuestionID | INTEGER | NOT NULL, FK SessionQuestion_T.SessionQuestionID ON DELETE CASCADE | unused | The asked question | 1 |
| ActualQuestion | TEXT | NOT NULL | unused | What the avatar actually said; SessionTurn_T holds this today | What is a use case? |

### Table: Response_T

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| ResponseID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| InteractionID | INTEGER | NOT NULL, UNIQUE, FK Interaction_T.InteractionID ON DELETE CASCADE | unused | One response per interaction | 1 |
| RecordingID | INTEGER | FK Recording_T.RecordingID ON DELETE SET NULL | unused | Nullable so a response survives a purged recording | (null) |
| ResponseStartTime | TEXT | | unused | Start | 2026-12-01T14:05:20+00:00 |
| ResponseEndTime | TEXT | CHECK not before ResponseStartTime | unused | End | 2026-12-01T14:06:02+00:00 |
| ConfidenceScore | REAL | | unused | A model confidence; never a grade | 0.7 |

### Table: Evaluation_T

The no-grading rule: the system never grades. Grade is for a professor to enter by hand, and **no code reads
or writes this table** (from source; `docs/grading-and-analytics.md`). `controller/session_report.py`
refuses to hand out a report with a grade-like field.

| Column | Type | Constraints | Status | Meaning | Example (invented) |
|---|---|---|---|---|---|
| EvaluationID | INTEGER | PK, NOT NULL | unused | Row id | 1 |
| ResponseID | INTEGER | NOT NULL, UNIQUE, FK Response_T.ResponseID ON DELETE CASCADE | unused | One per response | 1 |
| Grade | TEXT | | unused | Instructor-entered only; the app never writes it | (null) |

## JSON files: the record

From source (`controller/sf_paths.py`, `controller/interview.py`, `controller/identity.py`,
`deploy/ubuntu/CONTRACT.md` section 4). On the server every path is under `$SF_DATA_DIR` (the data folder in
`$SF_HOME`, normally `~/sprintforge/data`). On a development laptop they sit under the repository's runtime
folder and `config/`. All of these are Tier 1 except the banks, the course list and the saved setup.
Every write goes through `sf_paths.atomic_write_text` (a temporary file, then a swap), except the Markdown
transcript.

| Path under `$SF_DATA_DIR` | Written by | What it holds | In `sprintforge backup` |
|---|---|---|---|
| `sessions/<session id>.json` | `InterviewEngine._save` | One exam session (keys below) | yes |
| `sessions/<session id>.md` | `InterviewEngine._save` (`export_markdown`) | A readable transcript of the same session | yes |
| `banks/<bank id>.json` | `InterviewEngine.save_bank` | A question bank | yes |
| `courses.json` | `controller/catalog.py` | Courses and their exams | yes |
| `interview-config.json` | `InterviewEngine.set_config` | The professor's saved exam setup | yes |
| `rosters/<course id>.json` | `identity.ClassLists` | The class list: name, preferred name, JAC card number | yes |
| `attempts/<course id>--<exam id>.json` | `identity.Attempts` | Every start per JAC card number, plus allowed retakes; kept after a session is deleted | yes |
| `recordings/<session id>-<recording id>.wav` | `controller/recordings.py` | Answer audio, when the student agreed | **no** |
| `materials/`, `avatars/`, `clips/`, `tts-cache/` | `controller/catalog.py`, the clip builder, the gateway | Course materials, custom avatars, pre-rendered clips, speech cache | **no** |
| `gateway-runs/<UTC time>/session-log.jsonl` | `controller/gateway.py` | Events and timings per gateway run; no answer text (`deploy/ubuntu/systemd/sf-gateway.service`) | no |
| `sprintforge.db` | `controller/db.py`, `controller/store.py`, `controller/prof_accounts.py` | The database above | yes (as a SQLite backup copy) |

### Session file keys

From source (`InterviewEngine._start_new`; `docs/handbook/admin-guide.md` explains how to find one). Main keys
only:

| Key | Meaning |
|---|---|
| id | The session id: `YYYYMMDD-HHMMSS-` plus 32 hex digits (128 random bits); it is all a student route needs, so it must stay unguessable |
| created, updated | ISO times |
| status | `active` or `done` |
| ended | `{at, reason}` once finished |
| student, student_label | The typed name and JAC card number, and "First Last" |
| identity | How the student was checked in; `method` is `class_list` or another value |
| consent | `document_version`, `information_accepted`, `start_confirmed`, `confirmed_at`, `audio_saved` |
| course, exam, bank, mode, avatar, background | Snapshots of the setup at the start |
| settings | questions, question_order, follow_up_policy, max_follow_ups, voice, persona, time_limit_seconds, redos_allowed, show_transcript_to_student, answer_style |
| questions, question_ids, cursor | The questions picked and where the exam is |
| follow_ups_used, rephrases_used, redirects_used, transition_index | Per-question counters |
| turns | The transcript: each turn has `t`, `speaker`, `kind` (the TurnKind table above), `question_id`, `text`, for a student turn `input_kind` and an optional `recording`, and after the exam an optional `attainment`: an advisory coverage suggestion the professor asked for (`controller/attainment.py`, interview.py:1501), never a grade |
| decisions | How the examiner chose each next step (routing only, never a judgment of the answer) |
| professor_notes | The professor's notes |
| runtime, script_mode | The governor's choice for this session |
| selftest, demo, owner, board | Set only for a self-test, a professor demo, an owned course, or index cards |

## Browser storage

From source (the frontend analysis, checked against `upstream/web/src/sprintforge/`). Nothing here is student
data. Each is wrapped so a private window still works.

| Key | Storage | Written by | Meaning |
|---|---|---|---|
| sprintforge-theme | localStorage | `SprintForgeShell.vue` | Light or dark; with none saved the page follows the system setting |
| sprintforge-mode | localStorage | `mode.js` | `demo` or `live` (a box build is always live) |
| sprintforge-demo-state-v1 | localStorage | `mode.js`, the demo store | The in-browser demo data; Reset demo data clears it |
| sprintforge-sessions-return | sessionStorage | `SessionsTab.vue`, read by `ProfessorView.vue` | Where to reopen after the exam report |
