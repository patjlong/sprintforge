# The consent notice

Written 2026-11-11 for release 2026.11.10-6. This page says where the notice a student reads comes from, how the
team replaces it with an approved form, and what each exam session records about it. Code:
`controller/consent.py` (the notice and the check), `controller/gateway.py` (the route that serves it),
`upstream/web/src/sprintforge/StudentView.vue` (where the student reads and accepts it) and
`upstream/web/src/sprintforge/SetupTab.vue` (where a professor can read it).

## What it is today

**The wording is a prototype. It is not a university-approved consent form and it makes no claim of FERPA
compliance.** The notice says so itself. Use invented names and answers until the instructor approves a form.

A student cannot start an exam without two steps: opening and agreeing to the notice (with a typed name and an
age statement), and then confirming the start. The server checks both again when the exam starts and refuses a
start without them, or with a notice version other than the current one.

## Where the text comes from

1. `controller/consent.py` holds a built-in copy of the notice (version, title and text).
2. When the gateway starts, it reads one JSON file and lets it replace those fields: the file named by the
   environment variable `SF_CONSENT_CONFIG`, or `config/consent.sample.json` when that variable is not set.
3. The file is read **once, at start**. A change to it takes effect at the next restart of the gateway.
4. The gateway computes the SHA-256 of the text and serves the notice, with its version and that fingerprint, at
   `/gw/interview/consent`. The student page and the professor's Setup tab both read it from there, so they
   always show the same notice.

The JSON file has these fields: `version` (any text; change it whenever the wording changes), `title`, `text`
(plain text; blank lines separate paragraphs), and optionally `ui` with three short strings the student page shows
(`alternative_button`, `alternative_note`, `exam_banner`).

## Where a professor sees it

Setup, the card "Consent notice students see": the version, the first 12 characters of the text's SHA-256, and the
full text in a scrolling box. It is read only. A professor cannot edit the notice in the app: replacing it is a
task for the team (below), because the wording has to be the approved one for every exam on the server.

## How an approved form replaces it

When the instructor approves a form:

1. Put the approved wording in a JSON file with the fields above, with a new `version` (for example
   `approved-2026-12-01`). Keep the file outside the release folder so that an update does not overwrite it, for
   example in the data folder on the server.
2. Set `SF_CONSENT_CONFIG` to that file's path in the service environment file, and restart SprintForge
   (`~/.local/bin/sprintforge restart`).
3. Open Setup as a professor and check that the card shows the new version, then open the student page and check
   that it shows the same version.
4. Students who had the page open see "The privacy information has changed" when they try to start, and read the
   new notice first.

Not done yet, and needed before real student data: the approval itself, a retention schedule, university sign-in,
and a way to send a student a copy. The notice lists these limits in its own text.

## What each session records

When an exam starts, the session file saves the consent record: the notice's version, title, full text and
SHA-256 as shown to that student, the typed name, the age statement, the time of each of the two steps, and what
is saved (text and audio, no video). So a session always shows exactly which wording its student agreed to, also
after the notice changes. When the attempt is copied into the database (`db/README.md`, Status), `Session_T`
keeps the notice version and the confirmation time.

Deleting a session in the Sessions tab removes its consent record with it, from the session file and from the
database. When it was that student's last session, the database copy of the student's name and JAC card number is
removed as well (`db/README.md`, Deleting a session). A backup made before the delete still holds them: delete old
backups by hand when a student's records must go.
