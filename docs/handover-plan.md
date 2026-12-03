# Handover plan

Written 2026-11-11 as a starting skeleton for the Handover Package due 8 December; its open rows were filled on
2026-11-24 from source. A row marked **from source, not yet confirmed on the server** was read in this repository
and must still be checked once on the server (one `ls` in one SSH session covers section 4). A row marked
**TO CONFIRM** needs a named person; it is not a guess. Do not hand this over until every one of them is confirmed
by a teammate who has seen it.

The full handover reference set is in the handbook: [deployment](handbook/deployment.md),
[administrator guide](handbook/admin-guide.md), [data dictionary](handbook/data-dictionary.md),
[known issues](handbook/known-issues.md) and [roadmap and cost](handbook/roadmap.md).

## 1. What runs

| Part | What it is | Where the code is |
|---|---|---|
| Edge | The HTTPS front door on port 8600: serves the web page, professor sign-in, and passes requests on | `controller/edge.py` |
| Gateway | The exam engine: setup, the conversation, transcripts, recordings, reports | `controller/gateway.py`, `controller/interview.py` |
| Avatar backend | The talking examiner video (MuseTalk and Wav2Lip engines) | `upstream/src/server/app.py` |
| Web page | The Student and Professor pages | `upstream/web/src/sprintforge/` |
| Local model | Chooses follow-ups; runs under Ollama on the server | `controller/ollama_client.py` |
| Database | One SQLite file: professor accounts, a copy of the course list and, from release 2026.11.10-6, a copy of class list exam attempts | `controller/db.py`, `controller/store.py`, `db/README.md` |

The server has no internet, and nothing above needs it (`deploy/project/README.md`, first paragraph: "Nothing goes
to the internet"; `deploy/ubuntu/CONTRACT.md`, "Class server update").

## 2. Start and stop

From `deploy/project/README.md`, which is the page a grader reads on the server:

1. Log in to the team account on the class server.
2. `cd ~/project`, then `./start.sh`. The first start can take a few minutes while the models load.
3. Stay logged in while exams run. The services stop when the account's last login ends.
4. `./stop.sh` to stop.

Going back to an earlier release (from source, not yet confirmed on the server: `controller/sfctl.py` usage line
38 and cmd_rollback near line 1374):

```text
~/.local/bin/sprintforge stop
~/.local/bin/sprintforge rollback --list
~/.local/bin/sprintforge rollback --to VERSION
~/.local/bin/sprintforge start
```

`--list` marks the running release with `*`. With no `--to`, rollback picks the newest older release. Data and venvs
are not changed. The overnight log of 10 to 11 November records the same form. A rehearsal of it: **TO CONFIRM**
(none is recorded in the repository; owner TO ASSIGN). Details: [deployment.md](handbook/deployment.md) section 7.

## 3. Accounts

- Professors sign in with a username and password. How accounts are added, disabled and reset is in
  `docs/professor-accounts.md`.
- That page also describes a public test account. **Turn it off before any real student data.**
- The team's own sign-in uses a one-time ticket printed on the server (`deploy/project/README.md`).
- Who holds the server account password after the semester: **TO CONFIRM** with the server administrator, who issues the team
  accounts (`deploy/ubuntu/CONTRACT.md` section 10e). The SSH keys authorized on the account, including the
  Courier Pi's, are listed by Pat in [admin-guide.md](handbook/admin-guide.md) section 9 (TO CONFIRM).

## 4. Where the data is, and backup

| Data | Where | Checked? |
|---|---|---|
| Database (professor accounts, the course list copy, and a mirror of checked-in exam attempts and their turns) | `$SF_DATA_DIR/sprintforge.db`, that is ~/sprintforge/data/sprintforge.db; never in git (`controller/db.py`, `db/README.md`) | From source, not yet confirmed on the server |
| Exam sessions: one JSON file and one Markdown transcript each | `$SF_DATA_DIR/sessions/` (`deploy/ubuntu/CONTRACT.md` sections 2 and 4, `controller/sf_paths.py`) | From source, not yet confirmed on the server |
| Answer recordings (audio) | `$SF_DATA_DIR/recordings/`, one WAV per answer named after the session and recording ids (`controller/recordings.py`, recording_root) | From source, not yet confirmed on the server |
| Question banks | `$SF_DATA_DIR/banks/`, seeded once from the release's samples (`controller/sf_paths.py`) | From source, not yet confirmed on the server |
| Class lists | `$SF_DATA_DIR/rosters/`, one JSON per course; every exam start per JAC card number is kept in `$SF_DATA_DIR/attempts/` (`controller/identity.py`) | From source, not yet confirmed on the server |
| Gateway logs (events and timings, no answer text) | `$SF_DATA_DIR/gateway-runs/`, a new folder per gateway start (`deploy/ubuntu/systemd/sf-gateway.service` line 26) | From source, not yet confirmed on the server |

Every file and field is described in [data-dictionary.md](handbook/data-dictionary.md).

Backup: a command exists since release 2026.11.10-6 (next section). It is run by hand; nothing runs it on a
schedule. From source, not yet confirmed on the server (`controller/sfctl.py`, backup section): the newest five
backup folders are kept and older ones are removed, and they sit in `$SF_HOME/backups/`, a folder only the team
account can open, on the same disk as the data. Still **TO CONFIRM**: how often it is run (the team's proposal is
before and after every recording session; owner TO ASSIGN), and, with the client, whether a copy may ever leave the
server. Student data must stay on the server unless the client says otherwise.

### Backup and restore

Added in release 2026.11.10-6 (`controller/sfctl.py`, tested in `controller/tests/test_backup.py` on a laptop with
invented files; **not yet run on the class server**).

Make a backup, on the server, as the team account. SprintForge must be stopped first: the command holds the start
lock for its whole run and refuses with a plain message while the services run.

```text
~/.local/bin/sprintforge stop
~/.local/bin/sprintforge backup
~/.local/bin/sprintforge start
```

It writes one new folder, `backups/<UTC time>/` under the SprintForge home folder (next to the data folder), with
two files:

| File | What it holds |
|---|---|
| sprintforge.db | The database, copied with SQLite's own backup method |
| data.tar.gz | Exam sessions (JSON and Markdown transcripts), class lists, attempt records, question banks, the course list and the saved exam setup |

**Not in a backup, because of their size:** answer recordings (audio), avatars, course materials, voice clips and
the speech cache. A restored session therefore has its transcript but its audio only if the recordings folder was
not lost.

It prints the folder, a file count and a size, never a student's name. The newest five backup folders are kept and
older ones are removed. A backup holds student data: it stays on the server, in a folder only the team account can
open.

Put a backup back:

```text
~/.local/bin/sprintforge stop
~/.local/bin/sprintforge backup --restore ~/sprintforge/backups/20261112T190000Z
~/.local/bin/sprintforge start
```

(Use the folder name the backup printed.) A restore holds the start lock for its whole run and is refused while
SprintForge is running, and refused for a folder that lacks either file. It replaces the database with the backup's
copy and writes every file of the backup back, overwriting files of the same name. **Database rows made after the
backup are lost**: a professor account added since then has to be added again.

A restore also refuses, and changes nothing, when session or attempt files exist that are newer than the backup,
because they would stay active against an account list that no longer has their owner (a later account could reuse
that account number and see them). To go ahead, add `--quarantine-newer`: those files are first moved, with their
folder names, into `backups/quarantine/<UTC time>/` and are no longer active. Their audio recordings stay where
they are. Then `~/.local/bin/sprintforge db-backfill` copies the session files into the database again.

**Demo day:** run `~/.local/bin/sprintforge backup` once before the recording session and once after it.

Settings files are also written whole since this release: the saved setup, question banks, session files, class
lists, attempt records and avatar settings are written to a temporary file and then swapped in, so a crash or a
full disk leaves the old file instead of half a new one (`controller/sf_paths.py`, atomic_write_text).

Deleting a student's data on request (from source, not yet confirmed on the server):

- **Delete session** in the Sessions tab (`InterviewEngine.delete_session` in `controller/interview.py`) removes
  that session's JSON file, its Markdown transcript, its answer recordings, and its database rows
  (`store.remove_attempt`). When it was that student's last session, the student's name and JAC card number go
  from the database too.
- **Not removed by it:** the attempt registry in `$SF_DATA_DIR/attempts/` keeps the start (JAC card number and
  session id) on purpose, so a deleted session still counts as an attempt; the class list in
  `$SF_DATA_DIR/rosters/` keeps the student until a class list without them is uploaded or the course's class list
  is deleted; and every backup made earlier still holds the data until it is rotated out (five are kept).
- A full removal therefore needs: delete each session, upload a class list without the student, remove the
  student's entry from the attempts file by hand, and wait for (or delete) the older backups. Who approves a
  request and who carries it out: **TO CONFIRM** with the client (owner TO ASSIGN).

## 5. Known gaps on the day this was written

- Exam attempts are saved as files, not database rows, in release 2026.11.10-5 (`docs/sprint3-goal-evidence.md`).
  From 2026.11.10-6 a copy of each class list attempt with consent is also written to the database; the files
  stay the record and `sprintforge db-backfill` rebuilds the copy (`db/README.md`).
- The database is SQLite and there are no containers; the Sprint 3 goal card says PostgreSQL and Docker.
- No screen reader or contrast testing has been done (`docs/accessibility.md`).
- The avatar comparison the spike card asks for is not finished (`docs/avatar-spike.md`).
- University sign-in is not connected; a student's name and card number are typed, and can be checked only against
  an uploaded class list.
- Consent wording is a development draft (the student page says so).

## 6. Before handover

- [ ] Every **TO CONFIRM** row above is confirmed by a named person, and every row marked from source is checked
      once on the server.
- [ ] A teammate who did not write this page follows sections 2 and 3 from a cold server and reaches a finished
      exam and its report.
- [ ] Decide whether the Duke test account stays on; it is ON by the owner's decision of 2026-11-11 (KI-33) and
      must be turned off before any real student data. The client has their own account.
- [ ] `THIRD-PARTY-NOTICES.md` has been read by a person, including the MuseTalk model card.
