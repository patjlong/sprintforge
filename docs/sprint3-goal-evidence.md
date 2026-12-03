# Sprint 3 goal, sentence by sentence, with evidence

Written 2026-11-11 on the laptop, for release 2026.11.10-5. It takes the Sprint 3 goal card from the team's Trello
board (read on 2026-11-10 at 23:44, title "Sprint 3 goal: Deploy our virtual oral examination system to the Ubuntu
server in Room 2011 and integrate a database to manage examination data") and puts each part of it beside what can be
pointed at: a file, a test, or a line of the overnight log.

Three kinds of evidence, never mixed:

- **Seen on the server**: a person looked at it running on the class server.
- **Self-test on the server**: the server's own automatic exam (`controller/selftest.py`) passed after a courier
  install. It measures; nobody saw or heard it.
- **Laptop only**: tests run on a laptop. No GPU, no MuseTalk, no real microphone.

The overnight log is the file OVERNIGHT-LOG.md kept on Pat's laptop for the night of 10 to 11 November 2026. It is
not in this repository.

## The table

| The goal says | Verdict | Evidence |
|---|---|---|
| "deploy and configure our virtual oral examination system on the Ubuntu server located in Room 2011" | Met | Seen on the server: the overnight log, "Starting point", records release 2026.11.10-3 "confirmed by Pat in the room" on 10 November. Self-test on the server: the same log, "Checkpoint 1", records courier job 60c35db8 installing release 2026.11.10-4, with all 18 checks passed at 25.0 fps. The files a grader runs are `deploy/project/start.sh`, `deploy/project/stop.sh` and `deploy/project/README.md`. |
| "ensuring that the application can operate without internet access" | Met | `README.md`, section "On the class server": "The server has no internet." (Note 2026-11-24: the Sprint 4 README rewrite removed that section; the quote is from `README.md` at the Sprint 3 integration checkpoint. The same fact is now in the grader page `deploy/project/README.md`, first paragraph: "Nothing goes to the internet.") The self-test above ran there, so the whole exam path (examiner video, voice, the local model, typed answers) works with no internet. `controller/network_policy.py` describes itself in its first line as an "Air-gapped runtime guard for Python sockets". |
| "and be accessed through the lab network using a web browser" | Met | The address is `https://192.0.2.254:8600/` (`docs/professor-accounts.md`, "What a professor does"). `controller/edge.py` serves it; `controller/tests/test_edge.py` has 55 cases for it. The first page is the chooser, `upstream/web/src/sprintforge/RoleChooser.vue`. |
| "preparing the necessary Docker containers, dependencies, and AI models for offline operation" | Partly. **The Docker wording does not match the build.** | There are no containers on the class server. The services run directly under the team account: `README.md` said "The services are this account's own user services" (at the Sprint 3 integration checkpoint; the Sprint 4 README rewrite removed it, and `deploy/project/README.md` now says SprintForge "runs as this team account's own services"). Docker appears only as a test profile on a laptop (`deploy/ubuntu/CONTRACT.md`, the "laptop8g" row). Dependencies and models for offline use are real: `deploy/ubuntu/download_manifest.json` lists each one with its source and license. |
| "as well as testing the system's functionality on the server" | Met | `controller/selftest.py` is a headless exam that runs on the server after every install. Overnight log: courier job d211c397 passed 18 checks at 24.99 fps; job 60c35db8 passed 18 checks at 25.0 fps. |
| "develop and integrate a PostgreSQL database" | Partly. **The PostgreSQL wording does not match the build.** | The database is one SQLite file, not PostgreSQL: `db/README.md` opens with "SQLite, built from the team's logical ERD". The tables are in `db/migrations/001_init.sql` to `db/migrations/004_professor_accounts.sql`, and `controller/db.py` builds and updates the file. |
| "to securely store and manage ... professor-uploaded questions" | Not in the database | Questions are JSON files, one per exam, under the folder `config/question-banks/` (read and written by `controller/catalog.py`). The database holds a copy of the course list only (`controller/store.py`, sync_courses). |
| "student examination responses, transcripts" | **Not in the database in release 2026.11.10-5 or earlier** | Each exam is saved as a JSON file, a Markdown transcript and audio files (`controller/interview.py`, the _save function). The code that would copy an attempt into the database (`controller/store.py`, save_attempt) needs student, section and exam rows that nothing creates, so it writes nothing. Checked on 2026-11-11 with a throwaway database: save_attempt returned False and Session_T and SessionTurn_T held 0 rows. **Release 2026.11.10-6 changes this for one kind of attempt:** a session checked in against the class list, with both consent boxes ticked, is copied into Session_T and SessionTurn_T on every save, and the rows it needs around it are created (`db/README.md`, Status). The JSON file stays the record. Checked on 2026-11-11 on a laptop with a throwaway database and invented people only: save_attempt returned True and Session_T held 1 row. Not checked on the class server, and an attempt with check-in off still creates no rows. |
| "and examination results" | By design, none | SprintForge never produces a grade. The professor grades, outside SprintForge (see `docs/grading-and-analytics.md`). What a professor can read is the transcript, the recordings and a report of counts (`controller/session_report.py`). |
| "professor accounts" (not in the goal text, but what the database does hold) | Met | `db/migrations/004_professor_accounts.sql` and `controller/prof_accounts.py`: usernames, password hashes and the failed sign-in counts used for lockout are in the database. `docs/professor-accounts.md` explains them. |
| "a functional, accessible system running on the university server with a working database that supports the core features" | Partly | The system runs on the server (rows 1 to 5). The database works and supports professor sign-in. Through release 2026.11.10-5 it does not hold exam attempts; from 2026.11.10-6 it holds a copy of class list attempts (row 8). |

## One sentence for the review

The goal is **partly met**: the exam system is deployed on the class server, runs with no internet and is reached
from a laptop browser on the lab network; the database is SQLite, not PostgreSQL, there are no Docker containers,
and exam attempts are saved as files, not database rows, in release 2026.11.10-5 (from 2026.11.10-6 a copy of
class list attempts with consent also reaches the database; the files stay the record).

## What this page does not claim

- Nobody on the team has yet watched release 2026.11.10-4 or 2026.11.10-5 run on the server. Pat tests on
  11 November.
- The Trello card was read, not changed. If its text has been edited since 23:44 on 10 November, the quotes above
  are out of date.
