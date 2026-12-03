# Professor accounts

Written 2026-11-10 for the class server (Room 2011 box). Code: `controller/prof_accounts.py` (the accounts),
`controller/edge.py` (sign-in and the cookie), `controller/ownership.py` and `controller/gateway.py` (who sees which
records), `upstream/web/src/sprintforge/ProfessorSignIn.vue` (the form). Schema: `db/migrations/004_professor_accounts.sql`.

## What a professor does

1. Join the lab Wi-Fi and open the one link the team gives out: `https://192.0.2.254:8600/`.
2. Pick **Professor** on the chooser.
3. Type the username and password, press **Sign in**. Professor View opens.
4. The top of Professor View shows who is signed in. **Sign out** ends the sign-in in this browser.

A signed-in professor sees only the courses, exams, question banks, materials, class lists and exam sessions of their
own account (see "What is scoped" below).

**Before typing a password on a laptop**, the laptop should trust the room's certificate authority, so the browser
shows no certificate warning. The server's certificate is self-signed by the room CA. On a laptop that does not trust
it, the browser warns, and anyone on the network who can pretend to be the server could read the password. Run
`sfopen room trust` (the **SprintForge Trust (Room 2011)** shortcut, `docs/launcher.md`) on that laptop first. If a
certificate warning appears on the sign-in page of a laptop that already trusts the room CA, stop and tell the team.

## The test account: Duke / Dog

Pat asked for a base account to test with. When the accounts table is empty, the first use of it creates:

| Username | Password | Display name | Test account | State |
|---|---|---|---|---|
| `Duke` | `Dog` | Professor Duke (test account) | yes | **on** (the owner's decision for this project) |

**This is a public test credential.** It is written in this file, in the code and in the chat that asked for it.
Anyone on the lab network who reads it can sign in as Duke, and the lab network is shared with other teams. The
owner decided on 2026-11-11 that **Duke stays on for this prototype and the rest of the project**, so use it with
invented data only.

- A new database creates Duke **enabled**. No release or start turns it off, unless `SF_SEED_TEST_ACCOUNT=0` is set (then an enabled Duke that still has the public password is turned off once).
- It is created **once**: only when the table is empty and no test account was ever created in that database. A
  disabled Duke, or a Duke with a changed password, is never created again or reset.
- Duke also owns every record saved before accounts existed (the sample course, its bank, old sessions) and the
  Demo exams course. See below.
- While it is on, `sprintforge start` and `sprintforge status` print this line:

  ```text
  Test professor account Duke is ON. Turn it off before real student data: sprintforge prof-disable Duke
  ```

- Professor View shows a **Test account** badge next to the name while Duke is signed in.
- The team's own ways in are not affected: the Professor shortcut and the one-time ticket (`docs/launcher.md`)
  sign in as the operator whether Duke is on or off.
- If the team ever wants it off: `~/.local/bin/sprintforge prof-disable Duke` (and `prof-enable Duke` to turn it
  back on). To make a new database create it disabled, set `SF_SEED_TEST_ACCOUNT=0` in the service environment
  file and restart.

`prof-passwd Duke` gives Duke a new password and ends its current sign-ins, but Duke **stays a test account**: the
ON line above, and the Test account badge, stay until `prof-disable Duke`. (`prof-list` then says
"password changed" instead of "public password".) For a real professor, add a real account with `prof-add`.

## Demo day

Duke is on. Open `https://192.0.2.254:8600/` (the server address the team gives out), choose **Professor sign in**, and sign in as Duke with the test
password in the table above.

If a sign-in as Duke fails: check the password first. Five wrong tries in a row lock the account for 30 seconds,
then longer; 20 failed sign-ins from one laptop with no 15 minute pause between two of them make that laptop wait
(30 seconds at first). Wait, or use the Professor shortcut. If someone turned Duke off,
`~/.local/bin/sprintforge prof-enable Duke` turns it back on.

## Commands

Run them on the server, in the team's SSH login. Passwords are read without echo (asked twice), or from one line of
standard input with `--password-stdin`. A password is never taken from the command line and never printed.

```text
sprintforge prof-add USERNAME [--name "Display name"] [--password-stdin]   add an account
sprintforge prof-passwd USERNAME [--password-stdin]                       new password; its sign-ins end
sprintforge prof-disable USERNAME                                         no more sign-ins; current ones end
sprintforge prof-enable USERNAME                                          allow sign-ins again
sprintforge prof-list                                                     the accounts (no passwords, no hashes)
```

Example: `sprintforge prof-add ada.sample --name "Dr. Ada Sample"`.

- A username is 1 to 32 letters, digits, dots, dashes or underscores, starting with a letter or digit. Usernames
  ignore case: `Duke`, `duke` and `DUKE` are one account.
- A new password is 8 to 256 characters on one line. (Only the seeded test account has a shorter one.)
- There is no delete command: disable an account instead, so the records it owns keep their owner.

## Create account on the page

Since 2026-11-11 a professor can also make their own account. The start page is for students (one large Student
button) and has only a small **Professor sign in** link at the bottom. That link opens the professor sign-in page, and
under its form **New here? Create account** opens a short form (its **Already have an account? Sign in** link goes
back): username, password, password again. The rules are the ones `prof-add`
uses (the same code checks them). When the account is made the browser is signed in at once and Professor View
opens with an empty space of its own: no course, no exam, no class list, no session. Code: `controller/edge.py`
(`POST /prof/signup`), `controller/prof_accounts.py` (`add` with `web=True`),
`upstream/web/src/sprintforge/ProfessorSignUp.vue` and `upstream/web/src/sprintforge/signUp.js`.

The lab network is shared with other teams, so what a stranger can do with this form is bounded:

- **Off switch.** Add `SF_WEB_SIGNUP=0` to `~/sprintforge/env` and restart (`./stop.sh`, `./start.sh`). The button
  disappears (the page asks `GET /__sf/prof/status`, which carries `"signup": true` only while it is on) and the
  route answers 403 "Creating an account on this page is turned off on this server." It is **on** by default.
- **Limits.** One network address creates at most 5 accounts an hour (`SF_WEB_SIGNUP_PER_HOUR`) and may send at most
  20 sign-ups an hour, taken names included. The server holds at most 50 accounts in all, however they were made
  (`SF_WEB_SIGNUP_MAX_ACCOUNTS`); past that the form says so and `prof-add` still works. The per address counts
  live in the edge's memory and start again when the edge restarts.
- **A new account owns nothing.** It never becomes the owner of the records saved before accounts existed, the
  sample course or anything the team made: those stay with Duke and the operator. Its id is always above the legacy
  owner's and above every earlier web account's, also in a table somebody emptied by hand.
- **Names.** "That name is taken." is said only on this form. The sign-in form still answers a taken and a free name
  the same way. When the server is full, the form says that first and confirms no name.
- **The team can see and end them.** `sprintforge prof-list` marks each such account `created on the web page` with
  its date, and `sprintforge prof-disable USERNAME` ends its sign-ins at once and keeps its records.

Not done here: no email, no approval step and no password reset on the page (`prof-passwd USERNAME` on the server).
Anyone who can open the page can make an account while the switch is on, and then run the shared student station
(see "Not scoped yet"). Turn it off when that is not wanted.

## How sign-in works

- **The form.** `ProfessorSignIn.vue` sends `POST /prof/login` with `{"username": ..., "password": ...}` as JSON, with
  `fetch` and the `X-SprintForge: 1` header every POST carries. The edge refuses a POST without that header, so a
  form on another site cannot sign a browser in. The body is capped at 4 KB and must arrive within 3 seconds; it is
  read before a hashing slot is taken, so slow or idle clients cannot block other sign-ins.
- **Failures say nothing about who exists.** A wrong password, an unknown username, a disabled account and a
  malformed name all get the same `401 Wrong username or password.`, after the same scrypt work.
- **Throttle.** After 5 failures in a row for one username (known or not), that username is locked: 30 seconds, then
  60, 120 and so on, at most 15 minutes. One client address is locked after 20 failures (a room shares one network
  address). A locked sign-in gets `429` with `Retry-After`, and the form counts down. A success clears the username's
  count. The account's own count is also kept in the database, so it survives an edge restart.
- **Passwords.** `hashlib.scrypt` with n = 2^14, r = 8, p = 1, a random 16-byte salt and a 32-byte key. The stored
  text carries its parameters (`scrypt$n$r$p$salt$key`). The check is constant time. Hashing runs in a worker thread,
  never on the edge's event loop, and at most 4 sign-ins hash at once.
- **The cookie.** A successful sign-in sets `sf_prof` to
  `v2.<account id>.<password version>.<issued>.<session id>.<mac>`. The session id is 128 fresh random bits, so every
  sign-in has its own cookie, even two for one account in the same second. The mac is an HMAC-SHA256 of the other
  fields and of a value the edge makes new each time it starts, keyed from the per-launch professor token. The cookie
  is HttpOnly, SameSite=Strict and Secure (except on the box's own plain-HTTP kiosk listener, as before). It ends:
  - at every new launch and at `sprintforge prof-revoke` (a new token),
  - when the edge service restarts on its own (since 2026.11.10-4): sign in again,
  - when that account's password changes or it is disabled (the password version moves),
  - after 12 hours,
  - at **Sign out** (`POST /prof/logout`): the browser drops it, and the edge remembers that one sign-in (by its
    session id) as signed out. A restart of the edge cannot bring it back, because the restart ends every account
    cookie signed before it. Only a genuine, unexpired cookie is remembered, so made-up cookies cannot crowd the list.
    If the list ever fills (10000 sign-outs in one launch), the account with the most sign-outs in it has its oldest
    sign-ins refused instead of forgotten. No other account is signed out by that. If the
    sign-out request does not reach the server, Professor View says so and stays signed in: try again, or close the
    browser.
- **No database, no sign-in.** If `sprintforge.db` cannot be opened, `POST /prof/login` answers 503 ("Professor sign-in
  is unavailable") and account cookies stop working. Nobody is let in by mistake. Ticket and kiosk sign-ins still work.
- **The access log** keeps method, route, status and milliseconds only. Never a username, a password or a cookie.

The accounts live in `sprintforge.db` in `SF_DATA_DIR` (`runtime/` on a laptop), the file the gateway already
migrates (`controller/db.py`). Table `ProfessorAccount_T`: id, username (unique, any case), display name, password
hash, password version, test flag, created and disabled times, failed-attempt and lockout fields, and an optional
`InstructorID` link to `Instructor_T`.

## Operator sign-ins (the team)

The older sign-ins still work and are **operator** sign-ins:

- the **SprintForge Professor (Room 2011)** shortcut and `sprintforge prof-ticket` (one-time tickets, `docs/launcher.md`),
- the box's own **SprintForge Professor** shortcut and app window (`/prof?token=` on the kiosk listener only).

The team already has SSH to every file on the server, so an operator sees and changes every professor's records.
Professor View says **Operator (all professors)**. Old professor cookies from before this change count as operator
too, until the next launch. Courses and banks an operator creates get no owner, so they appear for Duke.

## What is scoped

The edge tells the gateway who is asking with `X-SF-Professor`: `account:<id>`, `operator`, or `none` on student
routes. It drops any `X-SF-Professor` a client sends. The gateway trusts it only on the box profiles, where every
request already passed the internal secret check. A request that holds the internal secret and has no
`X-SF-Professor` comes from the team's own tools and counts as operator. On the laptop profile (a single-user
development copy) every request is the operator, exactly as before.

An account sees and changes only what it owns. Another account's record answers 404, the same as a missing one.

| Records | Owner | Routes |
|---|---|---|
| Courses and their exams | the account that created the course | `/catalog/courses`, `/catalog/course`, `/catalog/exam` |
| Question banks | the course's owner (set when the exam is made), or the account that created the bank | `/interview/banks`, `/interview/bank` (read and save), question list uploads |
| Course materials and drafts | the course's owner | `/catalog/materials` and everything under it, material uploads |
| Class lists (rosters) | the course's owner | `/catalog/roster`, roster upload and delete |
| Exam sessions: transcripts, recordings, exam reports, exports, notes, attainment, retakes, delete | the owner of the exam's course when the session started | `/interview/sessions`, `/interview/session`, `/interview/recording`, `/interview/report*`, `/interview/export`, `/interview/attempts`, `/interview/notes`, `/interview/attainment`, `/interview/allow_retake`, `/interview/delete`, `/interview/professor_end` (End exam on the Sessions and Live tabs) |
| Live monitoring | the same as sessions (the Live tab reads them) | `/interview/sessions`, `/interview/session` |
| The station's active setup | shared, see below | `/interview/config` |

Records **without an owner** (the sample data, and everything saved before this change) belong to the Duke test
account. The operator sees them too.

Two accounts may use the same course title. A course id comes from its title (`CS 101` is `cs-101`); when that id
already belongs to another professor, **Add course** gives the new course a free id instead (`cs-101-2`, `cs-101-3`,
...), so nobody is refused and nobody learns that the other course exists. A new standalone question bank whose id
another professor already uses gets a free id the same way. Only a request that names an explicit id of another
professor's course answers 404, like a missing course.

The student routes and the student exam flow are unchanged. A new exam session only records the owner of the course
it belongs to.

### Not scoped yet

These stay shared between every signed-in professor in this change:

- **The station's active setup** (`/interview/config`). There is one student station, so there is one active exam. An
  account sees which course and exam is active, and may change the station settings, only while that exam is its
  own. It can always switch the station to one of its own exams. While another professor's exam is active it sees
  the timing and avatar settings, but not which course or exam.
- **Avatars and exam backgrounds** (`/catalog/avatars`, `/catalog/avatar*`, `/catalog/backgrounds`,
  `/catalog/background*`). Any signed-in professor can list, create, rebuild and delete the custom ones. They are
  appearance, not student data, and the student station uses them all.
- **Voice previews and the mode list** (`/tts`, `/tts/voices`, `/catalog/modes`): no saved data.
- **The relational copy in `sprintforge.db`** (`Course_T`, `Session_T`, `SessionTurn_T`, the
  `ProfessorAttemptTranscript` view). No professor route reads it, it has no owner column, and `InstructorID` on an
  account is stored but not used for scoping yet.
- **Tester feedback** (`POST /__sf/feedback`) and **Save to USB** are edge-local and not tied to an account. Anyone
  who can reach the page can send feedback, as before.
- **Recording files on disk** are reached only through the scoped session routes; the folder itself is shared, like
  every file the team can read over SSH.

## Threat notes

- **Self-signed certificate.** The password crosses the network inside HTTPS with the room CA's certificate. On a
  laptop that does not trust the room CA, a certificate warning is the only sign of an impostor, and many people click
  through it. Trust the room CA first (`sfopen room trust`), or sign in only on a laptop that already does.
- **The test account is public.** Duke / Dog lets anyone on the lab network in. It stays on for this project by
  the owner's decision, so keep it to invented data, and turn it off before any real student data.
- **Shared station setup.** One account can switch the student station to its own exam while another professor's
  exam is the active one. Agree on who runs the station during a class.
- **Lockouts can be triggered by others.** Anyone can lock a username for a while by guessing wrong 5 times. The lock
  grows but never lasts more than 15 minutes, and a ticket sign-in (operator) always still works.
- **The operator sees everything.** That is the team, which already holds SSH to the server and every file.
- **Signing out** ends the sign-in in that browser. To end every professor sign-in at once, run
  `sprintforge prof-revoke`. To end one account's sign-ins, change its password or disable it.

## Checks

```powershell
py -3.12 -m unittest discover -s controller/tests -p "test_prof_accounts.py"
py -3.12 -m unittest discover -s controller/tests -p "test_prof_login.py"
py -3.12 -m unittest discover -s controller/tests -p "test_gateway_scoping.py"
py -3.12 -m unittest discover -s controller/tests -p "test_edge.py"
py -3.12 -m unittest discover -s controller/tests -p "test_prof_signup.py"
node --test upstream/web/src/sprintforge/roleChoice.test.js
node --test upstream/web/src/sprintforge/signUp.test.js
```

Not verified yet: the real Room 2011 server, a professor laptop on the lab Wi-Fi typing a password, and a release
package that carries migration 004 (the box applies it at the next gateway start or the first sign-in).
