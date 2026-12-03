# SprintForge database plan

Owner: Sam Rackley · Last updated: Nov 5, 2026 · Sprint 3 goal: SprintForge connected to a database

This page is the single place to see where the database stands, what the team has to decide, and the
rules that keep the database easy to extend as new features are built. Read it before reviewing
the initial SQLite implementation or adding anything that stores data.

---

## 1. Where things stand

| Piece | Status |
|---|---|
| Logical ERD | Done. `docs/diagrams/sprintforge_erd.png` |
| Schema | `db/migrations/001_init.sql` to `004_professor_accounts.sql`, 22 tables and one view, schema version 4 |
| Tools | `controller/db.py` creates, updates and checks the database. Tests in `controller/test_db.py` (29 cases) |
| Startup | The gateway creates `sprintforge.db` in the data folder the first time it starts. The edge may start at the same moment: one of them applies the schema and the other waits |
| App connected | **Partly, since release 2026.11.10-6.** Live: the course catalog (`Course_T`), professor accounts, and exam attempts with their transcripts (`Session_T`, `SessionTurn_T`, the `ProfessorAttemptTranscript` view). JSON files remain the source of truth and Professor View still reads them |

What is live in more detail, updated Nov 11, 2026 (`db/README.md` has the operator view):

- **Attempts are copied, not moved.** Every save of a session writes the JSON file first and then
  `controller/store.py` copies it into the database. A database error is logged and never fails a
  student's turn.
- **Which attempts.** Only a session checked in against the class list, with both consent boxes
  ticked, that is not the setup self-test and has a nine digit JAC card number. For a demo this is a
  precondition: exam Setup must use class list check-in and the student must tick both consent
  boxes, otherwise no rows appear, by design.
- **Enrollment is derived** from a session that already passed the class list check in
  `controller/identity.py`. The student, the enrollment row, one section per course and the exam row
  are created the first time an attempt needs them.
- **Placeholder emails.** `Person_T.Email` is required and unique and the app holds no addresses, so
  the copy writes `jac-<JAC number>@students.sprintforge.invalid` and
  `account-<account id>@professor.sprintforge.invalid`. Decision D7 below still stands.
- **Backfill.** `sprintforge db-backfill` (or `controller/db.py backfill`) copies every saved
  session file again and prints counts only. It is safe to run more than once.
- **No migration 005.** Every live query already uses an index, so the schema stays at version 4.

The schema has run on the class server, so every change now goes in a new migration file (see
section 4). The decisions below are still open.

---

## 2. Decisions the team needs to make

Each item has a recommendation. Mark agree or change it in the PR comments, then the schema and the
ERD get updated together.

### Gaps: data the app saves today that the schema can't hold

| # | Gap | Recommendation |
|---|---|---|
| D1 | **Student answer text.** `Response_T` has no column for what the student said, and it's what the professor grades from. | Add `ResponseText` to `Response_T`. |
| D2 | **Which questions belong to which exam.** Nothing links questions to an exam, so a session can't know what to ask. | New link table `ExamQuestion_T` (ExamID, QuestionID, Priority, IsHidden). A question can then be reused across exams. |
| D3 | **Exam and question settings.** Opening and closing scripts, follow-up policy, max follow-ups, question order, probe hints, topic. | Settings become columns on `Exam_T`. Probe hints and the professor-only "strong answer covers" points go in `QuestionHint_T`, because a question has several of each. Add `Topic` to `QuestionEssential_T`. |
| D4 | **Routing decisions.** The app records why the avatar followed up, rephrased or moved on (label, action, confidence). No table holds this. | New `RoutingDecision_T`, one row per student answer. It's the audit trail that shows the AI chose the next step, not a grade. |
| D5 | **Avatar lines that aren't questions.** Opening, transitions, rephrases, redirects, repeats, closing. | Widen `Interaction_T`: add `InteractionKind`, a turn number, and `SessionID`, and make `SessionQuestionID` optional for lines that aren't tied to a question. |
| D6 | **Session details.** End reason, the professor's notes on a session, the mode (oral exam or interview), the avatar used, and the settings in effect at the time. | Add these to `Session_T` as a snapshot, so changing an exam later doesn't rewrite past sessions. |
| D7 | **Who the student is.** The app takes a typed name today; the schema needs a real `Student_T` row before a session can be saved. | Instructors enroll students by email in a section. The student confirms who they are at the start of the session, and `VerificationMethod` records how. Needs a decision with the client on how students sign in. |

### Interpretations of the ERD (already built this way, please confirm)

| # | What the ERD shows | What was built |
|---|---|---|
| D8 | RECORDING to RESPONSE is 1:1 | 1:M. One session recording holds many answers. |
| D9 | The crow's foot on EXAM_DOCUMENT to QUESTION_ESSENTIAL is on the document side | One document to many questions. The document is optional for hand-written questions. |
| D10 | SECTION to STUDENT is M:N | `Enrollment_T` added to resolve it (Hoffer Step 3) |
| D11 | PERSON supertype circle has no "d" or "o" | Treated as disjoint: a person is an instructor or a student, not both. Needs changing if a TA can be both. |
| D12 | ConcentForm, DificultyLevel, ModelAwnserID, "Course" attribute | Renamed to ConsentForm, DifficultyLevel, ModelAnswerID and CourseCode |

### Policy questions (need the client or compliance)

| # | Question | Why it matters to the schema |
|---|---|---|
| D13 | **Who enters grades?** The client's rule is that the system never grades. | `Evaluation_T` should record which instructor graded and when (`GradedBy`, `GradedAt`), and the app should never write it on its own. |
| D14 | **Audio and video recordings.** Today nothing is recorded, and the consent text says so. The ERD adds recordings and clips. | The consent form wording and a default for `DeleteAfterDate` have to be settled before anything is recorded. |
| D15 | **What happens when something is deleted.** | Recommendation: courses, exams, questions and people are archived (`ArchivedAt` set) instead of deleted, so past sessions stay intact. Only the retention policy actually deletes data. |

---

## 3. Built for what SprintForge will become

The code already names features that don't exist yet. This table shows where each would store its
data, so none of them needs the core tables redesigned.

| Planned feature | Where its data goes |
|---|---|
| **Quiz mode** (placeholder today) | A new mode row (see rule 3), plus its own tables such as `QuizAttempt_T` linked to `Session_T` |
| **Interactive material mode** | A new mode row, plus tables linked to `ExamDocument_T` |
| **User analysis mode** | Mostly reads existing session data through SQL views, so few or no new tables |
| **Recordings, clips, transcripts** | Already in the schema (`Recording_T`, `Clip_T`, `Transcript_T`) |
| **Voice cloning of the instructor** | `Instructor_T.VoiceAudio` holds the sample; a cloned voice model is a file path in a new column or table |
| **Instructor consent forms** | `Instructor_T.ConsentForm` today; if forms get versions, a `ConsentRecord_T` table |
| **Questions drafted from course materials** | `QuestionEssential_T.DocumentID` already links a question to its source; drafts waiting for review go in `QuestionDraft_T` |
| **More courses, sections and instructors** | Already supported through `Course_T`, `Section_T`, `Enrollment_T` |
| **Moving to PostgreSQL later** | The SQL is kept standard so the migration files carry over with small edits |

---

## 4. Rules for adding features that store data

These keep the database adaptable. Every feature that saves something follows them.

1. **Every change is a new migration file.** Add `db/migrations/002_short_name.sql`, then `003_...`, and so on. Never edit a file that has already run on the server. The gateway applies new files on its next start, and they run once.
2. **All SQL lives in one module.** Only `controller/store.py` (to be built in sprint 3) talks to the database. Other code calls functions like `save_session()`. A schema change then touches one file instead of the whole codebase.
3. **Lists that will grow are lookup tables, not hard-coded values.** Exam modes, session statuses and interaction kinds go in small tables such as `ExamMode_T`. Adding a quiz mode is then one inserted row, not a schema change.
4. **New features get their own tables.** Hang them off the core tables (`Session_T`, `Exam_T`, `Person_T`) with a foreign key, instead of adding columns to the core. A feature can then be added or removed without disturbing anything else.
5. **Keep history.** Sessions store a snapshot of the settings they ran with. Records are archived instead of deleted. Every table gets `CreatedAt` and `UpdatedAt`.
6. **Files are paths, never contents.** Audio, video, images and documents stay in `runtime/`, and the database stores where they are plus when they may be deleted.
7. **Internal IDs are numbers; anything shown in a web address gets its own code column.** For example `Session_T.SessionCode` holds `20261105-134300-a1b2`, so the URL format can change without touching keys.
8. **One flexible column, used carefully.** `Exam_T.ExtraSettings` (JSON text) can hold settings for a feature still being tried out. As soon as code needs to search or filter on a setting, it becomes a real column through a migration.
9. **Tests run every migration from an empty database.** `controller/test_db.py` must pass before anything merges.

### Checklist for a new data feature

- [ ] ERD updated in Gliffy and the image replaced in `docs/diagrams/`
- [ ] New `db/migrations/NNN_name.sql` (tables, keys, delete rules, indexes on foreign keys)
- [ ] Functions added to `controller/store.py`
- [ ] Tests added to `controller/test_db.py`, and all tests pass
- [ ] Sample rows added to `db/seed/sample.sql` if useful (invented data only)
- [ ] This page updated

---

## 5. Sprint 3 plan

| Step | Work | Depends on |
|---|---|---|
| 1 | Team reviews section 2 and decides D1 to D15 in the PR comments | No prerequisite |
| 2 | Update `001_init.sql`, the Gliffy ERD and the tests to match the decisions | Step 1 |
| 3 | Build `controller/store.py` and save sessions to the database **alongside** the JSON files | Step 2 |
| 4 | Import existing JSON sessions into the database | Step 3 |
| 5 | Professor views read from the database | Step 3 |
| 6 | Remove the JSON saves once test sessions match | Steps 4 and 5 |

Saving to both the database and JSON in step 3 is deliberate. If a database write fails, it is
logged and the exam carries on, and nothing is lost because the JSON file still has it.

---

## 6. Data handling

Student answers, recordings and an instructor's likeness and voice are Tier 1 data. They stay on the
Ubuntu server: the database file and all recordings live in `runtime/`, which git ignores, so they
never reach GitHub or the flash drive. Sample data in the repo is invented. Never commit a `.db`
file, a backup, or a SQL dump of real rows.
